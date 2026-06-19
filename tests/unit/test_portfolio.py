import pytest
import asyncio
from unittest.mock import AsyncMock
from quantbot.portfolio.portfolio_manager import PortfolioManager
from quantbot.portfolio.reconciler import Reconciler
from quantbot.portfolio.pnl_attributor import PnLAttributor

def test_portfolio_manager():
    pm = PortfolioManager(initial_equity=10000.0)
    
    # Buy 1 BTC at 50,000
    pm.update_from_execution("BTCUSDT", fill_price=50000.0, fill_qty=1.0, side=1)
    
    pos = pm.get_position("BTCUSDT")
    assert pos.size == 1.0
    assert pos.entry_price == 50000.0
    
    # Mark price goes up to 55,000
    pm.update_unrealized_pnl({"BTCUSDT": 55000.0})
    assert pos.unrealized_pnl == 5000.0
    assert pm.get_total_equity() == 15000.0
    
    # Sell 0.5 BTC at 55,000 (Take partial profit)
    pm.update_from_execution("BTCUSDT", fill_price=55000.0, fill_qty=0.5, side=-1)
    
    assert pos.size == 0.5
    assert pos.entry_price == 50000.0  # entry doesn't change on partial close
    assert pos.realized_pnl == 2500.0
    assert pm.realized_pnl == 2500.0
    
    # Mark price stays 55,000, unrealized is now on remaining 0.5 size
    pm.update_unrealized_pnl({"BTCUSDT": 55000.0})
    assert pos.unrealized_pnl == 2500.0
    assert pm.get_total_equity() == 15000.0
    
    # Gross exposure
    assert pm.get_total_gross_exposure({"BTCUSDT": 55000.0}) == 27500.0
    
    # Flip to short: Sell 1.0 BTC at 50,000
    pm.update_from_execution("BTCUSDT", fill_price=50000.0, fill_qty=1.0, side=-1)
    assert pos.size == -0.5
    assert pos.entry_price == 50000.0
    assert pos.realized_pnl == 2500.0 + 0.0 # closed 0.5 at 50k (entry was 50k), pnl = 0
    assert pm.realized_pnl == 2500.0

@pytest.mark.asyncio
async def test_reconciler():
    pm = PortfolioManager(initial_equity=10000.0)
    pm.update_from_execution("BTCUSDT", 50000.0, 1.0, 1)
    
    mock_rest = AsyncMock()
    # Mock binance API response
    mock_rest.get_position_risk.return_value = [
        {"symbol": "BTCUSDT", "positionAmt": "1.0", "entryPrice": "50000.0"},
        {"symbol": "ETHUSDT", "positionAmt": "10.0", "entryPrice": "2000.0"} # untracked position
    ]
    
    reconciler = Reconciler(mock_rest, pm, interval_seconds=10)
    await reconciler.reconcile()
    
    # Ensure it picked up the untracked ETH position
    eth_pos = pm.get_position("ETHUSDT")
    assert eth_pos.size == 10.0
    assert eth_pos.entry_price == 2000.0
    
    # Ensure BTC remains unchanged
    btc_pos = pm.get_position("BTCUSDT")
    assert btc_pos.size == 1.0

def test_pnl_attributor():
    attributor = PnLAttributor()
    
    attributor.record_trade_pnl("BTCUSDT", 500.0, "RegimeFilteredMomentum")
    attributor.record_trade_pnl("BTCUSDT", -100.0, "RegimeFilteredMomentum")
    attributor.record_trade_pnl("ETHUSDT", 300.0, "BasisPremium")
    
    sym_pnl = attributor.get_symbol_performance()
    assert sym_pnl["BTCUSDT"] == 400.0
    assert sym_pnl["ETHUSDT"] == 300.0
    
    sig_pnl = attributor.get_signal_performance()
    assert sig_pnl["RegimeFilteredMomentum"] == 400.0
    assert sig_pnl["BasisPremium"] == 300.0
