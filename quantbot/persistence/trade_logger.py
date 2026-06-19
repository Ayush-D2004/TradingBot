import structlog
from quantbot.persistence.database import DatabaseManager

logger = structlog.get_logger(__name__)

class TradeLogger:
    """
    Asynchronously writes executed trades to the database for post-trade analysis
    and auditing.
    """
    def __init__(self, db_manager: DatabaseManager):
        self.db_manager = db_manager

    async def log_trade(self, order_id: str, symbol: str, side: int, price: float, quantity: float, realized_pnl: float = 0.0, signal_name: str = "Ensemble"):
        """
        Inserts a trade record into the database.
        """
        if not self.db_manager.pool:
            logger.warning("trade_logger_db_not_connected_skipping_log", order_id=order_id)
            return

        query = """
            INSERT INTO trades (order_id, symbol, side, price, quantity, realized_pnl, signal_name)
            VALUES ($1, $2, $3, $4, $5, $6, $7)
        """
        try:
            async with self.db_manager.pool.acquire() as conn:
                await conn.execute(query, order_id, symbol, side, price, quantity, realized_pnl, signal_name)
            logger.debug("trade_persisted_to_db", order_id=order_id)
        except Exception as e:
            logger.error("failed_to_persist_trade", order_id=order_id, error=str(e))
