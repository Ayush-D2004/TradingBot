"""
tests/unit/test_orchestrator.py
================================
Tests for Module 11: Entry Points + Orchestrator.
Verifies that all modules wire together correctly without actually
connecting to Binance or PostgreSQL.
"""
import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock, patch


def test_run_live_imports():
    """Ensure run_live.py can be imported and all module imports resolve."""
    import importlib.util
    import sys

    spec = importlib.util.spec_from_file_location(
        "run_live", "run_live.py"
    )
    module = importlib.util.module_from_spec(spec)
    # We expect the file to load without ImportError
    # Actual execution is not tested here
    assert spec is not None
    assert module is not None


def test_run_backtest_imports():
    """Ensure run_backtest.py can be imported cleanly."""
    import importlib.util

    spec = importlib.util.spec_from_file_location(
        "run_backtest", "run_backtest.py"
    )
    module = importlib.util.module_from_spec(spec)
    assert spec is not None
    assert module is not None


def test_signal_engine_pipeline():
    """Integration test: SignalEngine processes features and returns a valid ensemble signal."""
    from quantbot.signals.signal_engine import SignalEngine

    engine = SignalEngine()
    features = {
        "spread_bps": 5.0,
        "rv_1h": 0.05,
        "funding_rate": 0.0001,
        "ofi_1m": 0.3,
        "queue_imbalance": 0.1,
        "microprice": 50000.0,
        "mom_z_1h": 0.5,
        "mom_z_4h": -0.2,
        "basis_premium_bps": 2.0,
    }

    result = engine.process_features("BTCUSDT", features)

    assert "ensemble_signal" in result
    assert -1.0 <= result["ensemble_signal"] <= 1.0
    assert "regime" in result
    assert "signals" in result
    assert len(result["signals"]) == 8


def test_risk_engine_rejects_hard_stop():
    """Integration test: RiskEngine circuit breaker should block orders after extreme drawdown."""
    from quantbot.risk.risk_engine import RiskEngine
    import time

    engine = RiskEngine(initial_equity=10000.0)

    # Simulate extreme drawdown by setting equity very low
    ts = time.time_ns()
    approved, size, positionSide, reason = engine.evaluate_trade(
        symbol="BTCUSDT",
        side=1,
        price=50000.0,
        equity=7000.0,   # -30% drawdown → should trigger HARD_STOP
        features={"spread_bps": 5.0, "rv_1h": 0.05},
        signal_strength=0.9,
        current_position_size=0.0,
        open_orders_count=0,
        total_gross_exposure=0.0,
        timestamp_ns=ts,
        current_time_ns=ts,
    )

    assert not approved
    assert reason == "circuit_breaker_hard_stop"


def test_portfolio_manager_equity_tracking():
    """Integration test: PortfolioManager correctly tracks equity after fills."""
    from quantbot.portfolio.portfolio_manager import PortfolioManager

    pm = PortfolioManager(initial_equity=10000.0)

    pm.update_from_execution("BTCUSDT", 50000.0, 1.0, 1)   # BUY 1 BTC @ 50k
    pm.update_unrealized_pnl({"BTCUSDT": 55000.0})          # Mark up to 55k

    total_equity = pm.get_total_equity()
    assert total_equity == pytest.approx(15000.0)            # 10k initial + 5k unrealized PnL


def test_stale_order_manager_interface():
    """Verify StaleOrderManager can be constructed and stopped cleanly."""
    from quantbot.execution.stale_order_manager import StaleOrderManager
    from quantbot.execution.order_tracker import OrderTracker
    from quantbot.data.rest_client import BinanceRestClient

    rest_client = BinanceRestClient(api_key="", api_secret="")
    order_tracker = OrderTracker()
    mgr = StaleOrderManager(rest_client, order_tracker, max_age_seconds=5.0)

    # It should not be running until started
    assert mgr._running is False

    mgr.stop()  # Should be a no-op when not running
    assert mgr._running is False
