import structlog
import numpy as np
from typing import Dict, List, Callable
from collections import deque
from quantbot.core.events import TradeEvent, KlineEvent, FeatureSnapshotEvent, FeatureSnapshot
from quantbot.data.market_state import MarketState
from quantbot.features.warmup_manager import WarmupManager
from quantbot.features.feature_store import FeatureStore


try:
    from quantbot import _ccore
    FeatureEngineImpl = _ccore.FeatureEngine
except ImportError:
    from quantbot.core.cpp_fallback import FeatureEngine as FeatureEngineImpl

logger = structlog.get_logger(__name__)

class SymbolFeatureState:
    """Maintains contiguous rolling arrays of OHLC data for C++ ingestion."""
    def __init__(self, capacity: int = 1500):
        self.capacity = capacity
        self.engine = FeatureEngineImpl(capacity=100000)
        self.closes = deque(maxlen=capacity)
        self.highs = deque(maxlen=capacity)
        self.lows = deque(maxlen=capacity)

    def append_kline(self, high: float, low: float, close: float):
        self.highs.append(high)
        self.lows.append(low)
        self.closes.append(close)
        
    def get_arrays(self):
        # We convert to numpy arrays to pass contiguous memory to C++ via pybind11 buffer protocol
        c = np.array(self.closes, dtype=np.float64)
        h = np.array(self.highs, dtype=np.float64)
        l = np.array(self.lows, dtype=np.float64)
        return c, h, l

class FeaturePipeline:
    """
    Drives the FeatureEngine by pushing trades and generating snapshots on 1-minute kline closes.
    """
    def __init__(self, symbols: List[str], market_state: MarketState, feature_store: FeatureStore):
        self.symbols = symbols
        self.market_state = market_state
        self.feature_store = feature_store
        
        self.states: Dict[str, SymbolFeatureState] = {sym: SymbolFeatureState() for sym in symbols}
        self.callbacks: List[Callable[[FeatureSnapshotEvent], None]] = []

    def register_callback(self, callback: Callable[[FeatureSnapshotEvent], None]):
        self.callbacks.append(callback)

    @staticmethod
    def _handle_callback_exception(task):
        """Logs exceptions from fire-and-forget async callbacks instead of silently dropping them."""
        if task.cancelled():
            return
        exc = task.exception()
        if exc:
            logger.error("async_callback_exception", error=str(exc), exc_info=exc)

    def initialize_with_warmup(self, warmup_manager: WarmupManager):
        """Seeds the rolling arrays with historical data."""
        for symbol in self.symbols:
            df = warmup_manager.get_klines(symbol)
            if df.empty:
                logger.warning("no_warmup_data_for_symbol", symbol=symbol)
                continue
                
            state = self.states[symbol]
            for _, row in df.iterrows():
                state.append_kline(row["high"], row["low"], row["close"])
                
        logger.info("feature_pipeline_initialized_with_warmup")

    def on_trade(self, event: TradeEvent):
        """Pushes a trade into the circular buffer of the FeatureEngine."""
        if event.symbol in self.states:
            self.states[event.symbol].engine.push_trade(
                event.timestamp_ns,
                event.price,
                event.quantity,
                event.side
            )

    def on_kline(self, event: KlineEvent):
        """On 1m bar close, trigger a snapshot computation."""
        if not event.is_closed or event.symbol not in self.states:
            return
            
        state = self.states[event.symbol]
        state.append_kline(event.high, event.low, event.close)
        
        c, h, l = state.get_arrays()
        
        # Gather market state data
        book = self.market_state.book_manager.get_book(event.symbol)
        queue_imbalance = book.get_queue_imbalance(5) if book.is_valid() else np.nan
        microprice = book.get_microprice(5) if book.is_valid() else np.nan
        spread_bps = book.get_spread_bps() if book.is_valid() else np.nan
        
        funding_rate = self.market_state.funding_rates.get(event.symbol, 0.0)
        
        # Provide defaults for calculated rolling states (funding_z, liquidation_rate, spread_percentile)
        # These would ideally be managed historically or fetched differently.
        # For this pipeline, we pass current approximations or NaN if unknown.
        funding_z = np.nan
        liquidation_rate_5m = np.nan
        spread_percentile = np.nan
        
        # Compute features
        try:
            snapshot = state.engine.compute_all(
                event.timestamp_ns,
                c, h, l,
                queue_imbalance, microprice, spread_bps,
                funding_rate, funding_z, liquidation_rate_5m, spread_percentile
            )
            
            # Persist to DuckDB
            self.feature_store.insert_snapshot(event.symbol, event.timestamp_ns, snapshot)
            
            # Emit Event
            # Ensure we convert the snapshot POD into a dictionary for the event
            feat_obj = FeatureSnapshot(
                rv_1h=snapshot.rv_1h,
                rv_4h=snapshot.rv_4h,
                vol_ratio=snapshot.vol_ratio,
                ofi_1m=snapshot.ofi_1m,
                ofi_5m=snapshot.ofi_5m,
                queue_imbalance=snapshot.queue_imbalance,
                microprice=snapshot.microprice,
                spread_bps=snapshot.spread_bps,
                hurst=snapshot.hurst,
                adx_14=snapshot.adx_14,
                mom_z_1h=snapshot.mom_z_1h,
                mom_z_4h=snapshot.mom_z_4h,
                mom_z_24h=snapshot.mom_z_24h,
                funding_rate=snapshot.funding_rate,
                funding_z=snapshot.funding_z,
                liquidation_rate_5m=snapshot.liquidation_rate_5m,
                spread_percentile=snapshot.spread_percentile
            )
            
            snapshot_event = FeatureSnapshotEvent(
                symbol=event.symbol,
                timestamp_ns=event.timestamp_ns,
                features=feat_obj
            )
            
            import asyncio
            for cb in self.callbacks:
                if asyncio.iscoroutinefunction(cb):
                    task = asyncio.create_task(cb(snapshot_event))
                    task.add_done_callback(self._handle_callback_exception)
                else:
                    try:
                        cb(snapshot_event)
                    except Exception as cb_err:
                        logger.error("sync_callback_error", error=str(cb_err), exc_info=True)
                
        except Exception as e:
            logger.error("feature_compute_error", symbol=event.symbol, error=str(e), exc_info=True)
