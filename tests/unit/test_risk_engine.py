import pytest
from quantbot.risk.position_sizer import PositionSizer
from quantbot.risk.drawdown_tracker import DrawdownTracker
from quantbot.risk.circuit_breaker import CircuitBreaker, CircuitBreakerStatus
from quantbot.risk.risk_engine import RiskEngine

def test_position_sizer():
    sizer = PositionSizer(risk_per_trade=0.01)
    
    # Test blended vol floor
    vol_low = sizer.compute_blended_volatility(rv_1h=0.05, rv_4h=0.10)
    assert vol_low == 0.20  # Should hit the 20% floor
    
    # Test blended vol high
    vol_high = sizer.compute_blended_volatility(rv_1h=0.40, rv_4h=0.50)
    assert vol_high == pytest.approx((0.7 * 0.50) + (0.3 * 0.40)) # 0.47
    
    # Test calculate target size
    # Equity = 10,000, Risk = 1% = 100
    # Features vol = 0.5 (so 100 / 0.5 = 200 notional)
    # Price = 50.0 -> Size = 200 / 50 = 4.0
    features = {"rv_1h": 0.50, "rv_4h": 0.50}
    size = sizer.calculate_target_size(equity=10000.0, price=50.0, features=features, signal_strength=1.0)
    assert size == pytest.approx(4.0)
    
    # Test with partial signal strength
    size_partial = sizer.calculate_target_size(equity=10000.0, price=50.0, features=features, signal_strength=0.5)
    assert size_partial == pytest.approx(2.0)

def test_drawdown_tracker():
    tracker = DrawdownTracker(10000.0)
    
    dd1 = tracker.update(10500.0)
    assert dd1 == 0.0
    assert tracker.high_water_mark == 10500.0
    
    dd2 = tracker.update(9450.0)
    # 10500 - 9450 = 1050. 1050 / 10500 = 10%
    assert dd2 == pytest.approx(0.10)
    assert tracker.max_drawdown_observed == pytest.approx(0.10)

def test_circuit_breaker():
    cb = CircuitBreaker(warning_dd=0.05, reduce_only_dd=0.10, hard_stop_dd=0.15)
    
    assert cb.evaluate(0.0) == CircuitBreakerStatus.NORMAL
    assert cb.evaluate(0.06) == CircuitBreakerStatus.WARNING
    assert cb.evaluate(0.11) == CircuitBreakerStatus.REDUCE_ONLY
    assert cb.evaluate(0.16) == CircuitBreakerStatus.HARD_STOP
    
    # Cannot recover from hard stop
    assert cb.evaluate(0.0) == CircuitBreakerStatus.HARD_STOP

def test_risk_engine():
    engine = RiskEngine(initial_equity=10000.0)
    
    # Happy path
    features = {"rv_1h": 0.5, "rv_4h": 0.5, "spread_bps": 10.0}
    is_appr, size, positionSide, reason = engine.evaluate_trade(
        symbol="BTCUSDT",
        side=1,
        price=50.0,
        equity=10000.0,
        features=features,
        signal_strength=1.0,
        current_position_size=0.0,
        open_orders_count=0,
        total_gross_exposure=0.0,
        timestamp_ns=1000,
        current_time_ns=1000
    )
    assert is_appr is True
    assert size == pytest.approx(4.0)
    
    # Test Spread Too Wide
    features_wide = {"rv_1h": 0.5, "rv_4h": 0.5, "spread_bps": 60.0}
    is_appr, _, _, reason = engine.evaluate_trade(
        symbol="BTCUSDT", side=1, price=50.0, equity=10000.0,
        features=features_wide, signal_strength=1.0, current_position_size=0.0,
        open_orders_count=0, total_gross_exposure=0.0, timestamp_ns=1000, current_time_ns=1000
    )
    assert is_appr is False
    assert reason == "spread_too_wide"
    
    # Test Stale Data
    is_appr, _, _, reason = engine.evaluate_trade(
        symbol="BTCUSDT", side=1, price=50.0, equity=10000.0,
        features=features, signal_strength=1.0, current_position_size=0.0,
        open_orders_count=0, total_gross_exposure=0.0, 
        timestamp_ns=1000, current_time_ns=1000 + 200_000_001
    )
    assert is_appr is False
    assert reason == "stale_signal_data"
    
    # Test Reduce Only Circuit Breaker
    engine.drawdown_tracker.update(20000.0) # High water mark 20k
    # Drop equity to 17500 -> 12.5% drawdown -> REDUCE_ONLY
    is_appr, _, _, reason = engine.evaluate_trade(
        symbol="BTCUSDT", side=1, price=50.0, equity=17500.0,
        features=features, signal_strength=1.0, 
        current_position_size=0.0, # Attempting to open a new position (increase exposure)
        open_orders_count=0, total_gross_exposure=0.0, timestamp_ns=1000, current_time_ns=1000
    )
    assert is_appr is False
    assert reason == "circuit_breaker_reduce_only_active"
    
    # But if reducing position (side=-1 while current position > 0), it should be allowed
    is_appr, _, _, reason = engine.evaluate_trade(
        symbol="BTCUSDT", side=-1, price=50.0, equity=17500.0,
        features=features, signal_strength=1.0, 
        current_position_size=10.0, # Attempting to close/reduce a long position
        open_orders_count=0, total_gross_exposure=0.0, timestamp_ns=1000, current_time_ns=1000
    )
    assert is_appr is True
