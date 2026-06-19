import pytest
from unittest.mock import AsyncMock, MagicMock
from quantbot.persistence.database import DatabaseManager
from quantbot.persistence.trade_logger import TradeLogger
from quantbot.persistence.portfolio_logger import PortfolioStateLogger
from quantbot.portfolio.portfolio_manager import PortfolioManager

@pytest.fixture
def mock_db_manager():
    manager = DatabaseManager("postgresql://mock:mock@localhost/mock")
    # Mock the pool
    manager.pool = MagicMock()
    
    # Mock the transaction context manager
    mock_conn = AsyncMock()
    mock_conn.transaction = MagicMock()
    mock_tx = AsyncMock()
    
    mock_conn.transaction.return_value.__aenter__.return_value = mock_tx
    
    manager.pool.acquire.return_value.__aenter__.return_value = mock_conn
    return manager, mock_conn

@pytest.mark.asyncio
async def test_trade_logger(mock_db_manager):
    manager, mock_conn = mock_db_manager
    logger = TradeLogger(manager)
    
    await logger.log_trade("order123", "BTCUSDT", 1, 50000.0, 1.0, 500.0, "Signal1")
    
    mock_conn.execute.assert_called_once()
    args = mock_conn.execute.call_args[0]
    
    # Query is args[0]
    assert "INSERT INTO trades" in args[0]
    assert args[1] == "order123"
    assert args[2] == "BTCUSDT"
    assert args[3] == 1
    assert args[4] == 50000.0

@pytest.mark.asyncio
async def test_portfolio_state_logger_flat(mock_db_manager):
    manager, mock_conn = mock_db_manager
    pm = PortfolioManager(initial_equity=10000.0)
    
    logger = PortfolioStateLogger(manager, pm)
    await logger._snapshot_state()
    
    mock_conn.execute.assert_called_once()
    args = mock_conn.execute.call_args[0]
    assert "INSERT INTO portfolio_snapshots" in args[0]
    assert args[1] == "FLAT"
    assert args[5] == 10000.0 # total_equity

@pytest.mark.asyncio
async def test_portfolio_state_logger_with_position(mock_db_manager):
    manager, mock_conn = mock_db_manager
    pm = PortfolioManager(initial_equity=10000.0)
    
    pm.update_from_execution("BTCUSDT", 50000.0, 1.0, 1)
    pm.update_unrealized_pnl({"BTCUSDT": 55000.0})
    
    logger = PortfolioStateLogger(manager, pm)
    await logger._snapshot_state()
    
    mock_conn.execute.assert_called_once()
    args = mock_conn.execute.call_args[0]
    
    assert args[1] == "BTCUSDT"
    assert args[2] == 1.0
    assert args[3] == 50000.0
    assert args[4] == 5000.0 # unrealized pnl
    assert args[5] == 15000.0 # total equity
