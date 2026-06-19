import asyncpg
import structlog

logger = structlog.get_logger(__name__)

class DatabaseManager:
    """
    Manages the PostgreSQL connection pool using asyncpg.
    Initializes database schemas on startup.
    """
    def __init__(self, dsn: str):
        self.dsn = dsn
        self.pool = None

    async def connect(self):
        try:
            self.pool = await asyncpg.create_pool(dsn=self.dsn, min_size=1, max_size=10)
            logger.info("database_connected")
            await self._initialize_schemas()
        except Exception as e:
            logger.error("database_connection_failed", error=str(e))
            raise

    async def disconnect(self):
        if self.pool:
            await self.pool.close()
            logger.info("database_disconnected")

    async def _initialize_schemas(self):
        """
        Creates required tables if they do not exist.
        """
        schemas = """
        CREATE TABLE IF NOT EXISTS trades (
            id SERIAL PRIMARY KEY,
            order_id VARCHAR(255) NOT NULL,
            symbol VARCHAR(50) NOT NULL,
            side INT NOT NULL,
            price DOUBLE PRECISION NOT NULL,
            quantity DOUBLE PRECISION NOT NULL,
            realized_pnl DOUBLE PRECISION,
            signal_name VARCHAR(100),
            executed_at TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP
        );

        CREATE TABLE IF NOT EXISTS portfolio_snapshots (
            id SERIAL PRIMARY KEY,
            snapshot_time TIMESTAMP WITH TIME ZONE DEFAULT CURRENT_TIMESTAMP,
            symbol VARCHAR(50) NOT NULL,
            size DOUBLE PRECISION NOT NULL,
            entry_price DOUBLE PRECISION NOT NULL,
            unrealized_pnl DOUBLE PRECISION NOT NULL,
            total_equity DOUBLE PRECISION NOT NULL
        );
        """
        try:
            async with self.pool.acquire() as conn:
                await conn.execute(schemas)
            logger.info("database_schemas_initialized")
        except Exception as e:
            logger.error("database_schema_initialization_failed", error=str(e))
            raise
