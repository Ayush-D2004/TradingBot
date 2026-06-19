import pytest
import numpy as np

try:
    from quantbot import _ccore
except ImportError:
    pytest.skip("C++ extension not built yet", allow_module_level=True)

def test_order_book():
    ob = _ccore.OrderBook()
    assert not ob.is_valid()
    
    bids = [(100.0, 1.0), (99.0, 2.0)]
    asks = [(101.0, 1.5), (102.0, 3.0)]
    
    ob.apply_snapshot(bids, asks)
    assert ob.is_valid()
    assert ob.get_bid(0) == 100.0
    assert ob.get_ask(0) == 101.0
    assert ob.get_midprice() == 100.5
    
    ob.apply_delta([(100.0, 0.0), (99.5, 5.0)], [(101.0, 0.0), (100.8, 2.0)])
    assert ob.get_bid(0) == 99.5
    assert ob.get_ask(0) == 100.8
    assert ob.get_midprice() == 100.15

def test_feature_engine():
    fe = _ccore.FeatureEngine(1000)
    # push some trades
    fe.push_trade(1000000000, 100.0, 1.0, 1)
    fe.push_trade(2000000000, 100.5, 2.0, 1)
    fe.push_trade(3000000000, 100.2, 0.5, -1)
    
    ofi = fe.compute_ofi(5000000000, 4000000000)
    assert ofi > 0 # Buy volume > sell volume
    
    closes = np.array([100.0] * 61, dtype=np.float64)
    closes[-1] = 101.0
    highs = np.array([101.0] * 61, dtype=np.float64)
    lows = np.array([99.0] * 61, dtype=np.float64)
    
    snap = fe.compute_all(4000000000, closes, highs, lows, 0.1, 100.5, 2.0, 0.0001, 0.5, 1000.0, 0.8)
    assert not np.isnan(snap.rv_1h)

def test_backtest_loop():
    engine = _ccore.BacktestLoop()
    n_bars = 100
    
    open_p = np.full(n_bars, 100.0, dtype=np.float64)
    high_p = np.full(n_bars, 101.0, dtype=np.float64)
    low_p = np.full(n_bars, 99.0, dtype=np.float64)
    close_p = np.full(n_bars, 100.5, dtype=np.float64)
    volume = np.full(n_bars, 1000.0, dtype=np.float64)
    timestamps = np.arange(0, n_bars * 60000, 60000, dtype=np.uint64)
    signals = np.zeros(n_bars, dtype=np.float64)
    signals[10] = 1.0 # Long
    signals[20] = -1.0 # Short
    signals[30] = 0.0 # Flat
    
    res = engine.run(open_p, high_p, low_p, close_p, volume, timestamps, signals, 10000.0, 0.0002, 0.0005, 1.0)
    
    assert len(res.equity_curve) == n_bars
    assert len(res.trades) > 0
