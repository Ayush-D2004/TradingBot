import pytest
import pandas as pd
import numpy as np
from quantbot.backtest.data_loader import HistoricalDataLoader
from quantbot.backtest.analyzer import PerformanceAnalyzer
from quantbot.backtest.walk_forward import WalkForwardAnalyzer
from quantbot.backtest.engine import BacktestEngine

def test_historical_data_loader():
    loader = HistoricalDataLoader()
    df = loader.load_historical_data("BTCUSDT", 1000, 2000)
    assert isinstance(df, pd.DataFrame)
    
def test_performance_analyzer():
    analyzer = PerformanceAnalyzer(risk_free_rate=0.0)
    
    # Create a dummy equity curve
    # 100 -> 101 -> 102 -> 101 -> 105
    dates = pd.date_range("2023-01-01", periods=5, freq="1min")
    equity = pd.Series([100.0, 101.0, 102.0, 101.0, 105.0], index=dates)
    
    metrics = analyzer.analyze(equity)
    
    assert "Total Return" in metrics
    assert "Sharpe Ratio" in metrics
    assert "Max Drawdown" in metrics
    assert metrics["Total Return"] == pytest.approx(0.05) # (105 / 100) - 1

def test_walk_forward_analyzer():
    # 10 days of data in ns
    day_ns = 24 * 3600 * 1_000_000_000
    start = 0
    end = 10 * day_ns
    
    # Train 2 days, Test 1 day
    wf = WalkForwardAnalyzer(data_start=start, data_end=end, train_days=2, test_days=1)
    periods = wf.generate_periods()
    
    # Expected periods:
    # 1. Train [0, 2], Test [2, 3]
    # 2. Train [1, 3], Test [3, 4]
    # 3. Train [2, 4], Test [4, 5]
    # ... up to Test [9, 10]
    
    assert len(periods) == 8
    
    p0 = periods[0]
    assert p0.train_start == 0
    assert p0.train_end == 2 * day_ns
    assert p0.test_start == 2 * day_ns
    assert p0.test_end == 3 * day_ns
    
def test_backtest_engine():
    loader = HistoricalDataLoader()
    analyzer = PerformanceAnalyzer()
    engine = BacktestEngine(loader, analyzer)
    
    # Run the dummy data backtest
    metrics = engine.run_backtest("BTCUSDT", 1600000000000, 1600000060000)
    
    assert "Final Equity" in metrics
    # In our dummy scaffold, no trades actually change the initial 10000 equity 
    # because signals aren't fully wired into the mock.
    assert metrics["Final Equity"] == 10000.0
