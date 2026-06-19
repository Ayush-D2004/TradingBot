import pytest
import asyncio
import time
from unittest.mock import AsyncMock, MagicMock
from quantbot.execution.order_tracker import OrderTracker
from quantbot.execution.execution_strategy import ExecutionStrategyRouter
from quantbot.execution.tca_monitor import TCAMonitor
from quantbot.execution.stale_order_manager import StaleOrderManager
from quantbot.execution.execution_engine import ExecutionEngine

def test_order_tracker():
    tracker = OrderTracker()
    tracker.register_order("123", "BTCUSDT", 1, 50000.0, 1.0)
    
    assert tracker.get_open_orders_count("BTCUSDT") == 1
    assert "123" in tracker.open_orders
    
    tracker.update_order_status("123", "FILLED", 1.0)
    assert tracker.get_open_orders_count("BTCUSDT") == 0
    assert "123" in tracker.closed_orders
    assert tracker.closed_orders["123"].status == "FILLED"
    assert tracker.closed_orders["123"].filled_quantity == 1.0

def test_execution_strategy_router():
    router = ExecutionStrategyRouter()
    
    # High vol -> MARKET
    otype, price, tif, iceberg_qty = router.route_order("BTCUSDT", 1, 1.0, 50000.0, {"rv_1h": 0.06})
    assert otype == "MARKET"
    assert tif == "GTC"
    
    # Low vol -> LIMIT, spread=10bps -> offset = 2bps -> 10.0 absolute.
    # For BUY (1), limit price = 50,000 - 10 = 49990.0
    otype, price, tif, iceberg_qty = router.route_order("BTCUSDT", 1, 1.0, 50000.0, {"rv_1h": 0.02, "spread_bps": 10.0})
    assert otype == "LIMIT"
    assert price == 49990.0
    assert tif == "GTX"
    
    # For SELL (-1), limit price = 50,000 + 10 = 50010.0
    otype, price, tif, iceberg_qty = router.route_order("BTCUSDT", -1, 1.0, 50000.0, {"rv_1h": 0.02, "spread_bps": 10.0})
    assert otype == "LIMIT"
    assert price == 50010.0
    assert tif == "GTX"

def test_tca_monitor():
    tca = TCAMonitor()
    
    # BUY: Expected 50k, Actual 50,010 -> Bad slippage (+10) -> 10/50k = 2 bps
    tca.record_execution("BTCUSDT", 50000.0, 50010.0, 1.0, 1)
    assert tca.trade_history[0].slippage_bps == pytest.approx(2.0)
    assert tca.cumulative_slippage_usd == pytest.approx(10.0)
    
    # SELL: Expected 50k, Actual 49,990 -> Bad slippage (-10 * -1 = +10) -> 2 bps
    tca.record_execution("BTCUSDT", 50000.0, 49990.0, 1.0, -1)
    assert tca.trade_history[1].slippage_bps == pytest.approx(2.0)
    assert tca.cumulative_slippage_usd == pytest.approx(20.0)

@pytest.mark.asyncio
async def test_stale_order_manager():
    tracker = OrderTracker()
    tracker.register_order("1", "BTCUSDT", 1, 50000.0, 1.0)
    tracker.open_orders["1"].creation_time_ns = time.time_ns() - 100_000_000_000 # 100 seconds ago
    
    mock_rest = AsyncMock()
    manager = StaleOrderManager(mock_rest, tracker, max_age_seconds=60.0)
    
    await manager._check_stale_orders()
    
    mock_rest.cancel_order.assert_called_once_with(symbol="BTCUSDT", order_id=1)
    assert tracker.get_open_orders_count("BTCUSDT") == 0

@pytest.mark.asyncio
async def test_execution_engine():
    mock_rest = AsyncMock()
    mock_rest.place_order.return_value = {"orderId": 456, "status": "NEW"}
    
    tracker = OrderTracker()
    tca = TCAMonitor()
    
    engine = ExecutionEngine(mock_rest, tracker, tca)
    
    success = await engine.execute_trade("BTCUSDT", 1, 1.0, 50000.0, {"rv_1h": 0.02})
    assert success is True
    
    assert tracker.get_open_orders_count("BTCUSDT") == 1
    mock_rest.place_order.assert_called_once()
