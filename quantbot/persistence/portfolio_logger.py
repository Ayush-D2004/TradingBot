import asyncio
import structlog
from quantbot.persistence.database import DatabaseManager
from quantbot.portfolio.portfolio_manager import PortfolioManager

logger = structlog.get_logger(__name__)

class PortfolioStateLogger:
    """
    Independent asyncio task that takes snapshots of the PortfolioManager state
    and persists them to the database every N minutes (default 5).
    """
    def __init__(self, db_manager: DatabaseManager, portfolio_manager: PortfolioManager, interval_seconds: int = 300):
        self.db_manager = db_manager
        self.portfolio_manager = portfolio_manager
        self.interval_seconds = interval_seconds
        self._running = False

    async def start(self):
        self._running = True
        logger.info("portfolio_state_logger_started", interval=self.interval_seconds)
        
        while self._running:
            try:
                await asyncio.sleep(self.interval_seconds)
                await self._snapshot_state()
            except asyncio.CancelledError:
                self._running = False
                break
            except Exception as e:
                logger.error("portfolio_state_logger_loop_error", error=str(e), exc_info=True)

    def stop(self):
        self._running = False

    async def _snapshot_state(self):
        if not self.db_manager.pool:
            return

        total_equity = self.portfolio_manager.get_total_equity()
        
        query = """
            INSERT INTO portfolio_snapshots (symbol, size, entry_price, unrealized_pnl, total_equity)
            VALUES ($1, $2, $3, $4, $5)
        """
        
        try:
            async with self.db_manager.pool.acquire() as conn:
                async with conn.transaction():
                    # If flat, log a generic snapshot
                    if not self.portfolio_manager.positions:
                        await conn.execute(query, "FLAT", 0.0, 0.0, 0.0, total_equity)
                    else:
                        for symbol, pos in self.portfolio_manager.positions.items():
                            if abs(pos.size) > 1e-8:
                                await conn.execute(
                                    query, 
                                    symbol, 
                                    pos.size, 
                                    pos.entry_price, 
                                    pos.unrealized_pnl, 
                                    total_equity
                                )
            logger.debug("portfolio_snapshot_persisted", total_equity=total_equity)
        except Exception as e:
            logger.error("failed_to_persist_portfolio_snapshot", error=str(e))
