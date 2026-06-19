"""
run_live.py — QuantBot Live Trading Orchestrator
=================================================
Wires up all modules and runs the live trading event loop.
Usage:
    BINANCE_API_KEY=<key> BINANCE_API_SECRET=<secret> python run_live.py

Environment Variables:
    BINANCE_API_KEY      - Binance API Key
    BINANCE_API_SECRET   - Binance API Secret
    BINANCE_TESTNET      - Set to "1" to use testnet (default: "1")
    SYMBOLS              - Comma-separated symbols (default: "BTCUSDT,ETHUSDT")
    INITIAL_EQUITY       - Starting equity in USDT (default: "10000.0")
    POSTGRES_DSN         - PostgreSQL connection string
"""
from dotenv import load_dotenv
load_dotenv()

import asyncio
import signal
import time
import structlog
import os
from quantbot.core.logging_setup import setup_logging
from quantbot.data.ws_manager import BinanceWSManager, BinanceUserDataWSManager
from quantbot.data.rest_client import BinanceRestClient
from quantbot.data.book_manager import BookManager
from quantbot.data.market_state import MarketState
from quantbot.data.stream_router import StreamRouter
from quantbot.features.warmup_manager import WarmupManager
from quantbot.features.feature_store import FeatureStore
from quantbot.features.feature_pipeline import FeaturePipeline
from quantbot.signals.signal_engine import SignalEngine
from quantbot.risk.risk_engine import RiskEngine
from quantbot.portfolio.portfolio_manager import PortfolioManager
from quantbot.execution.execution_engine import ExecutionEngine
from quantbot.execution.order_tracker import OrderTracker
from quantbot.execution.tca_monitor import TCAMonitor
from quantbot.execution.stale_order_manager import StaleOrderManager
from quantbot.persistence.database import DatabaseManager
from quantbot.persistence.trade_logger import TradeLogger
from quantbot.persistence.portfolio_logger import PortfolioStateLogger
from quantbot.portfolio.reconciler import Reconciler
from quantbot.core.config import AppConfig
from quantbot.core.redis_client import RedisClient

# Initialize structured logging
setup_logging()
logger = structlog.get_logger(__name__)


def build_stream_names(symbols: list[str]) -> list[str]:
    """
    Constructs proper Binance USDT-M Futures WebSocket stream names from symbol list.
    Each symbol subscribes to: depth@100ms, aggTrade, kline_1m, markPrice@1s
    """
    streams = []
    for sym in symbols:
        s = sym.lower()
        streams.extend([
            f"{s}@depth@100ms",     # L2 order book deltas
            f"{s}@aggTrade",        # Aggregate trades
            f"{s}@kline_1m",        # 1-minute klines
            f"{s}@markPrice@1s",    # Mark price + funding rate
        ])
    return streams


async def run_live():
    logger.info("starting_quantbot_live_orchestrator")

    # Load configuration and initialize Redis Client
    config = AppConfig.load()
    redis_client = RedisClient(
        host=config.redis.host,
        port=config.redis.port,
        db=config.redis.db,
        password=config.redis.password
    )
    await redis_client.init_async_connection()

    # ------------------------------------------------------------------ #
    # 0. Environment Configuration
    # ------------------------------------------------------------------ #
    use_testnet = os.getenv("BINANCE_TESTNET", "1") == "1"
    if use_testnet:
        logger.info("running_in_testnet_mode")
    else:
        logger.warning("running_in_live_mode")

    # ------------------------------------------------------------------ #
    # 1. Persistence Layer
    # ------------------------------------------------------------------ #
    db_url = os.getenv("POSTGRES_DSN", "postgresql://user:pass@localhost:5432/quantbot")
    db_manager = DatabaseManager(db_url)
    try:
        await db_manager.connect()
        logger.info("db_connected")
    except Exception as e:
        logger.warning("db_connection_failed", error=str(e), msg="Running without persistence")

    trade_logger = TradeLogger(db_manager)

    # ------------------------------------------------------------------ #
    # 2. Portfolio & State Management
    # ------------------------------------------------------------------ #
    initial_equity = float(os.getenv("INITIAL_EQUITY", "10000.0"))
    portfolio_manager = PortfolioManager(initial_equity=initial_equity)
    portfolio_logger = PortfolioStateLogger(
        db_manager, portfolio_manager, interval_seconds=300
    )

    # ------------------------------------------------------------------ #
    # 3. Risk Engine
    # ------------------------------------------------------------------ #
    risk_engine = RiskEngine(initial_equity=initial_equity)

    # ------------------------------------------------------------------ #
    # 4. Execution Layer
    # ------------------------------------------------------------------ #
    api_key = os.getenv("BINANCE_API_KEY", "")
    api_secret = os.getenv("BINANCE_API_SECRET", "")
    rest_client = BinanceRestClient(api_key=api_key, api_secret=api_secret, testnet=use_testnet)
    order_tracker = OrderTracker()
    tca_monitor = TCAMonitor()
    execution_engine = ExecutionEngine(rest_client, order_tracker, tca_monitor)
    await execution_engine.initialize()
    stale_order_manager = StaleOrderManager(rest_client, order_tracker, max_age_seconds=10.0)

    # ------------------------------------------------------------------ #
    # 5. Signal Engine (Regime Classifier + 8-Signal Library + Combiner)
    # ------------------------------------------------------------------ #
    signal_engine = SignalEngine()

    # ------------------------------------------------------------------ #
    # 6. Data & Feature Pipeline Setup
    # ------------------------------------------------------------------ #
    symbols = os.getenv("SYMBOLS", "BTCUSDT,ETHUSDT").split(",")
    
    book_manager = BookManager(rest_client=rest_client, symbols=symbols)
    market_state = MarketState(book_manager, symbols=symbols)
    stream_router = StreamRouter(book_manager, market_state)
    
    feature_store = FeatureStore(db_path="data/features.duckdb")
    feature_pipeline = FeaturePipeline(symbols=symbols, market_state=market_state, feature_store=feature_store)

    # ------------------------------------------------------------------ #
    # 7. Historical Feature Warmup
    # ------------------------------------------------------------------ #
    logger.info("starting_historical_feature_warmup", symbols=symbols)
    warmup_manager = WarmupManager(rest_client, symbols)
    warmup_success = await warmup_manager.warmup()
    if warmup_success:
        feature_pipeline.initialize_with_warmup(warmup_manager)
    else:
        logger.warning("warmup_manager_failed", msg="Starting feature pipeline without historical warmup")

    # ------------------------------------------------------------------ #
    # 8. Signal processing callback triggered on every 1-minute close feature snapshot
    # ------------------------------------------------------------------ #
    async def on_feature_snapshot(snapshot_event):
        symbol = snapshot_event.symbol
        features = snapshot_event.features
        
        # Run Signal Engine
        result = signal_engine.process_features(symbol, features)
        signal_strength = result["ensemble_signal"]
        
        logger.info(
            "received_feature_snapshot_evaluating_signals",
            symbol=symbol,
            signal_strength=signal_strength,
            regime=str(result.get("regime")),
            actionable=abs(signal_strength) > 0.5
        )
        
        # Publish calculated features and signals to Redis Pub/Sub channels
        await redis_client.publish_async(f"quantbot:features:{symbol}", {
            "symbol": symbol,
            "timestamp_ns": snapshot_event.timestamp_ns,
            "features": features
        })
        await redis_client.publish_async(f"quantbot:signals:{symbol}", {
            "symbol": symbol,
            "timestamp_ns": snapshot_event.timestamp_ns,
            "ensemble_signal": signal_strength,
            "regime": result.get("regime")
        })

        if abs(signal_strength) <= 0.5:
            return  # No actionable signal
            
        side_int = 1 if signal_strength > 0 else -1
        side_str = "BUY" if side_int == 1 else "SELL"
        current_time = time.time_ns()
        
        # Gather live portfolio parameters
        pos = portfolio_manager.get_position(symbol)
        
        book = book_manager.get_book(symbol)
        mid_price = book.get_midprice() if (book and book.is_valid()) else 0.0
        if mid_price <= 0:
            return
            
        # Update unrealized PnL with latest price
        portfolio_manager.update_unrealized_pnl({symbol: mid_price})
        total_exposure = portfolio_manager.get_total_gross_exposure({symbol: mid_price})
        
        is_approved, target_size, positionSide, reason = risk_engine.evaluate_trade(
            symbol=symbol,
            side=side_int,
            price=mid_price,
            equity=portfolio_manager.get_total_equity(),
            features=features,
            signal_strength=signal_strength,
            current_position_size=pos.size,
            open_orders_count=order_tracker.get_open_orders_count(symbol),
            total_gross_exposure=total_exposure,
            timestamp_ns=snapshot_event.timestamp_ns,
            current_time_ns=current_time,
        )
        
        if is_approved:
            logger.info(
                "trade_approved",
                symbol=symbol,
                side=side_str,
                size=target_size,
                price=mid_price,
                signal=signal_strength,
            )
            success = await execution_engine.execute_trade(
                symbol=symbol,
                side=side_int,
                target_size=target_size,
                current_price=mid_price,
                features=features,
                positionSide=positionSide
            )
            if success:
                risk_engine.circuit_breaker.clear_errors()
            else:
                risk_engine.circuit_breaker.record_error()
        else:
            logger.debug("trade_rejected", symbol=symbol, reason=reason)
            
    # Register the snapshot callback in FeaturePipeline
    feature_pipeline.register_callback(on_feature_snapshot)

    # Register stream router callbacks for trade and kline updates
    stream_router.register_callback("trade", feature_pipeline.on_trade)
    stream_router.register_callback("kline", feature_pipeline.on_kline)

    # ------------------------------------------------------------------ #
    # 9. Data Layer — WebSocket feed from Binance
    # ------------------------------------------------------------------ #
    streams = build_stream_names(symbols)
    ws_manager = BinanceWSManager(streams=streams, testnet=use_testnet)
    logger.info("configured_streams", symbols=symbols, stream_count=len(streams))

    async def on_market_data(raw_msg: dict):
        """
        Handles a raw WS message from Binance.
        Routes all messages to stream router, which parses them and dispatches to book_manager,
        market_state, or feature_pipeline callbacks.
        """
        # Fire-and-forget Redis publish — don't block the data pipeline
        asyncio.create_task(redis_client.publish_async(f"quantbot:feeds:{raw_msg.get('stream', '')}", raw_msg))
        stream_router.route_message(raw_msg)

    ws_manager.register_callback(on_market_data)

    # ------------------------------------------------------------------ #
    # 9b. Private User Data Stream — Account and Execution update WS feed
    # ------------------------------------------------------------------ #
    user_ws_manager = BinanceUserDataWSManager(rest_client, testnet=use_testnet)

    async def on_user_data(event: dict):
        if event.get("e") == "ORDER_TRADE_UPDATE":
            order_data = event.get("o", {})
            order_id = str(order_data.get("i"))
            symbol = order_data.get("s")
            status = order_data.get("X")
            accumulated_qty = float(order_data.get("z", 0.0))
            
            # Publish real-time execution/order updates to Redis Pub/Sub
            await redis_client.publish_async(f"quantbot:executions:{symbol}", event)

            logger.info("received_order_trade_update", order_id=order_id, symbol=symbol, status=status)
            order_tracker.update_order_status(order_id, status, accumulated_qty)
            
            # Check for individual trade execution fills
            if order_data.get("x") == "TRADE":
                last_qty = float(order_data.get("l", 0.0))
                last_price = float(order_data.get("L", 0.0))
                side_str = order_data.get("S")
                side = 1 if side_str == "BUY" else -1
                realized_pnl = float(order_data.get("rp", 0.0))
                
                if last_qty > 0:
                    portfolio_manager.update_from_execution(symbol, last_price, last_qty, side)
                    
                    # Update daily loss tracking in risk engine (C7 fix)
                    if realized_pnl != 0.0:
                        risk_engine.update_realized_pnl(realized_pnl, int(time.time_ns()))
                    
                    # Retrieve expected price from order tracker if available, fallback to fill price
                    order = order_tracker.closed_orders.get(order_id) or order_tracker.open_orders.get(order_id)
                    expected_price = order.price if order else last_price
                    tca_monitor.record_execution(symbol, expected_price, last_price, last_qty, side)
                    
                    # Persist execution audit record
                    await trade_logger.log_trade(
                        order_id=order_id,
                        symbol=symbol,
                        side=side,
                        price=last_price,
                        quantity=last_qty,
                        realized_pnl=realized_pnl
                    )

    user_ws_manager.register_callback(on_user_data)

    # ------------------------------------------------------------------ #
    # 10. Reconciler — periodic exchange state verification
    # ------------------------------------------------------------------ #
    reconciler = Reconciler(rest_client, portfolio_manager, interval_seconds=300)

    # ------------------------------------------------------------------ #
    # 11. Periodic unrealized PnL updater (every 1 second instead of per-tick)
    # ------------------------------------------------------------------ #
    async def periodic_pnl_updater():
        while True:
            try:
                mark_prices = {}
                for sym in symbols:
                    book = book_manager.get_book(sym)
                    if book and book.is_valid():
                        mark_prices[sym] = book.get_midprice()
                if mark_prices:
                    portfolio_manager.update_unrealized_pnl(mark_prices)
                await asyncio.sleep(1.0)
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("pnl_updater_error", error=str(e))
                await asyncio.sleep(1.0)

    # ------------------------------------------------------------------ #
    # Orchestrate concurrent tasks
    # ------------------------------------------------------------------ #
    tasks = [
        asyncio.create_task(ws_manager.connect(), name="ws_feed"),
        asyncio.create_task(user_ws_manager.connect(), name="user_data_feed"),
        asyncio.create_task(portfolio_logger.start(), name="portfolio_logger"),
        asyncio.create_task(stale_order_manager.start(), name="stale_order_watcher"),
        asyncio.create_task(reconciler.start(), name="reconciler"),
        asyncio.create_task(periodic_pnl_updater(), name="pnl_updater"),
    ]

    logger.info("system_fully_initialized_and_running", symbols=symbols, testnet=use_testnet)

    # ------------------------------------------------------------------ #
    # Graceful Shutdown
    # ------------------------------------------------------------------ #
    shutdown_event = asyncio.Event()

    def _signal_handler():
        logger.info("shutdown_signal_received")
        shutdown_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _signal_handler)
        except NotImplementedError:
            # Windows doesn't support add_signal_handler for SIGTERM
            pass

    try:
        # Wait for either all tasks to complete or shutdown signal
        done, pending = await asyncio.wait(
            [asyncio.create_task(shutdown_event.wait(), name="shutdown_listener")] + tasks,
            return_when=asyncio.FIRST_COMPLETED,
        )
    except asyncio.CancelledError:
        pass
    finally:
        logger.info("shutting_down_gracefully")
        # Cancel all running tasks
        for task in tasks:
            if not task.done():
                task.cancel()
        # Wait for tasks to finish cancellation
        await asyncio.gather(*tasks, return_exceptions=True)

        # Cleanup resources
        portfolio_logger.stop()
        stale_order_manager.stop()
        reconciler.stop()
        await ws_manager.close()
        await user_ws_manager.close()
        await rest_client.close()
        await redis_client.close_async()
        feature_store.close()
        if db_manager.pool:
            await db_manager.disconnect()
        logger.info("shutdown_complete")


if __name__ == "__main__":
    try:
        asyncio.run(run_live())
    except KeyboardInterrupt:
        print("\nProcess interrupted by user. Exiting cleanly.")
