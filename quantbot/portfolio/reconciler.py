import asyncio
import structlog
from typing import Dict, Any
from quantbot.data.rest_client import BinanceRestClient
from quantbot.portfolio.portfolio_manager import PortfolioManager

logger = structlog.get_logger(__name__)

class Reconciler:
    """
    Periodically synchronizes local PortfolioManager state with actual Binance exchange state.
    Detects and corrects position discrepancies, adjusting PnL attribution when corrections occur.
    """
    def __init__(self, rest_client: BinanceRestClient, portfolio_manager: PortfolioManager, interval_seconds: int = 300):
        self.rest_client = rest_client
        self.portfolio_manager = portfolio_manager
        self.interval_seconds = interval_seconds
        self._running = False

    async def start(self):
        self._running = True
        logger.info("reconciler_started", interval=self.interval_seconds)
        
        # Reconcile immediately on startup before entering the periodic loop
        try:
            await self.reconcile()
        except Exception as e:
            logger.error("reconciler_initial_run_error", error=str(e), exc_info=True)
        
        while self._running:
            try:
                await asyncio.sleep(self.interval_seconds)
                await self.reconcile()
            except asyncio.CancelledError:
                self._running = False
                break
            except Exception as e:
                logger.error("reconciler_loop_error", error=str(e), exc_info=True)

    def stop(self):
        self._running = False

    async def reconcile(self):
        """
        Fetches current position risk from Binance and compares it to the local portfolio state.
        Corrects local state and logs CRITICAL errors if discrepancies are found.
        When correcting position size, computes the implied PnL delta to keep equity tracking accurate.
        """
        logger.info("reconciliation_initiated")
        try:
            positions_data = await self.rest_client.get_position_risk()
            
            # Filter to only symbols we have positions in or are tracking
            # Binance returns all symbols by default
            actual_positions: Dict[str, float] = {}
            actual_entry_prices: Dict[str, float] = {}
            
            for pos in positions_data:
                amt = float(pos.get("positionAmt", 0.0))
                if abs(amt) > 0:
                    symbol = pos["symbol"]
                    actual_positions[symbol] = amt
                    actual_entry_prices[symbol] = float(pos.get("entryPrice", 0.0))

            discrepancy_found = False
            
            # Check local against actual
            for symbol, local_pos in list(self.portfolio_manager.positions.items()):
                local_amt = local_pos.size
                actual_amt = actual_positions.get(symbol, 0.0)
                
                # Use a small tolerance for floating point comparisons
                if abs(local_amt - actual_amt) > 1e-6:
                    discrepancy_found = True
                    logger.critical(
                        "position_discrepancy_detected", 
                        symbol=symbol, 
                        local_size=local_amt, 
                        actual_size=actual_amt
                    )
                    
                    # Compute implied PnL delta before correcting position
                    # If we locally thought we had a position but exchange says it's closed/different,
                    # the difference is realized PnL we missed tracking.
                    if abs(local_amt) > 1e-8 and local_pos.entry_price > 0:
                        actual_entry = actual_entry_prices.get(symbol, local_pos.entry_price)
                        # Size that was "closed" without our knowledge
                        closed_qty = abs(local_amt) - abs(actual_amt) if abs(local_amt) > abs(actual_amt) else 0.0
                        if closed_qty > 0:
                            direction = 1 if local_amt > 0 else -1
                            # Estimate PnL using midpoint of local and actual entry as approximate exit
                            implied_pnl = (actual_entry - local_pos.entry_price) * closed_qty * direction
                            local_pos.realized_pnl += implied_pnl
                            self.portfolio_manager.realized_pnl += implied_pnl
                            logger.warning(
                                "reconciler_pnl_adjustment",
                                symbol=symbol,
                                implied_pnl=implied_pnl,
                                closed_qty=closed_qty
                            )
                    
                    # Correct local state to match exchange truth
                    local_pos.size = actual_amt
                    if symbol in actual_entry_prices:
                        local_pos.entry_price = actual_entry_prices[symbol]
                    
                    # If position is fully closed on exchange, zero everything out
                    if abs(actual_amt) < 1e-8:
                        local_pos.size = 0.0
                        local_pos.entry_price = 0.0
                        local_pos.unrealized_pnl = 0.0

            # Check actual against local (in case we completely missed opening a position)
            for symbol, actual_amt in actual_positions.items():
                if symbol not in self.portfolio_manager.positions or abs(self.portfolio_manager.positions[symbol].size) < 1e-6:
                    discrepancy_found = True
                    logger.critical(
                        "untracked_position_detected", 
                        symbol=symbol, 
                        actual_size=actual_amt
                    )
                    pos = self.portfolio_manager.get_position(symbol)
                    pos.size = actual_amt
                    pos.entry_price = actual_entry_prices[symbol]

            if not discrepancy_found:
                logger.info("reconciliation_successful_no_discrepancies")
                
        except Exception as e:
            logger.error("reconciliation_failed", error=str(e), exc_info=True)
