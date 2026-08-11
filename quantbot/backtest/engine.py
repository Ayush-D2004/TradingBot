import structlog
import numpy as np
import pandas as pd
from typing import Dict, Any, List
from quantbot.backtest.data_loader import HistoricalDataLoader
from quantbot.backtest.analyzer import PerformanceAnalyzer
from quantbot.core.cpp_fallback import BacktestLoop

logger = structlog.get_logger(__name__)

class BacktestEngine:
    """
    Orchestrates the entire backtesting process.
    Injects historical data into the BacktestLoop (C++ or Python Fallback).
    """
    def __init__(self, data_loader: HistoricalDataLoader, analyzer: PerformanceAnalyzer):
        self.data_loader = data_loader
        self.analyzer = analyzer
        self.loop = BacktestLoop()
        self.initial_capital = 10000.0

    def run_backtest(self, symbol: str, start_time: int, end_time: int) -> Dict[str, Any]:
        """
        Runs a single backtest over a specified time period.
        """
        logger.info("starting_backtest", symbol=symbol, start=start_time, end=end_time)
        
        # 1. Load Data
        df = self.data_loader.load_historical_data(symbol, start_time, end_time)
        
        # 2. Prepare inputs and calculate signals historically
        from quantbot.signals.signal_engine import SignalEngine
        signal_engine = SignalEngine()
        
        n_rows = len(df)
        signals = np.zeros(n_rows)
        
        # Map columns dynamically depending on source
        price_col = 'microprice' if 'microprice' in df.columns else ('price' if 'price' in df.columns else 'close')
        close_p = df[price_col].values if price_col in df.columns else np.array([50000.0] * n_rows)
        
        # Convert to dictionary and compute signals for each step
        non_zero_signals = 0
        for i, row in enumerate(df.itertuples(index=False)):
            feat_dict = row._asdict()
            res_sig = signal_engine.process_features(symbol, feat_dict)
            signals[i] = res_sig["ensemble_signal"]
            if abs(signals[i]) > 0.01:
                non_zero_signals += 1
        
        logger.info("signal_generation_complete",
                    total_bars=n_rows,
                    non_zero_signal_bars=non_zero_signals,
                    signal_hit_rate_pct=round(non_zero_signals / n_rows * 100, 1))
            
        open_p = close_p
        # Simulate OHLC from microprice with realistic intrabar variance
        noise = np.random.normal(0, close_p.std() * 0.3, n_rows) if close_p.std() > 0 else np.zeros(n_rows)
        high_p = close_p + np.abs(noise)
        low_p  = close_p - np.abs(noise)
        vol = df['vol_ratio'].values if 'vol_ratio' in df.columns else np.ones(n_rows)
        
        # Timestamps in ms (from timestamp_ns in nanoseconds or timestamp in ms)
        if 'timestamp_ns' in df.columns:
            ts = (df['timestamp_ns'].values // 1_000_000).astype(np.uint64)
        else:
            ts = df['timestamp'].values.astype(np.uint64)
            
        # Run trade emulation loop
        res = self.loop.run(
            open_p, high_p, low_p, close_p, vol, ts, signals, 
            init_cap=self.initial_capital, maker=0.0002, taker=0.0005, slip_bps=1.0
        )
        
        equity_curve_data = [{"timestamp": t, "equity": e} for t, e in zip(ts, res.equity_curve)]

        # 3. Analyze Results
        if equity_curve_data:
            eq_df = pd.DataFrame(equity_curve_data)
            # Set datetime index for the analyzer
            eq_df['datetime'] = pd.to_datetime(eq_df['timestamp'], unit='ms')
            eq_df.set_index('datetime', inplace=True)
            
            metrics = self.analyzer.analyze(eq_df['equity'])
            metrics["Final Equity"] = res.equity_curve[-1] if res.equity_curve else self.initial_capital
            
            logger.info("backtest_completed", metrics=metrics)
            return metrics
            
        return {}
