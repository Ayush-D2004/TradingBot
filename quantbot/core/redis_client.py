import json
import math
import structlog
from typing import Any, Dict, Optional

logger = structlog.get_logger(__name__)

class RedisClient:
    """
    Asynchronous and synchronous wrapper around redis-py.
    Provides pub/sub channels for ingestion feeds, signal routers, and execution managers.
    Includes a graceful offline fallback if Redis is not running or fails to connect.
    """
    def __init__(self, host: str = "localhost", port: int = 6379, db: int = 0, password: Optional[str] = None):
        self.host = host
        self.port = port
        self.db = db
        self.password = password
        self.client = None
        self.async_client = None
        self.connected = False
        self._init_connection()

    def _init_connection(self):
        """Attempts to initialize standard synchronous Redis connection."""
        try:
            import redis
            self.client = redis.Redis(
                host=self.host,
                port=self.port,
                db=self.db,
                password=self.password,
                socket_connect_timeout=1.0,
                decode_responses=True
            )
            # Test connection
            self.client.ping()
            self.connected = True
            logger.info("redis_connected_successfully", host=self.host, port=self.port)
        except Exception as e:
            self.connected = False
            logger.warning("redis_offline_mode_activated", error=str(e), host=self.host, port=self.port)

    async def init_async_connection(self):
        """Attempts to initialize asynchronous Redis connection for live event loop."""
        try:
            import redis.asyncio as aioredis
            self.async_client = aioredis.Redis(
                host=self.host,
                port=self.port,
                db=self.db,
                password=self.password,
                socket_timeout=1.0,
                decode_responses=True
            )
            await self.async_client.ping()
            self.connected = True
            logger.info("redis_async_connected_successfully", host=self.host, port=self.port)
        except Exception as e:
            self.connected = False
            logger.warning("redis_async_offline_mode_activated", error=str(e), host=self.host, port=self.port)

    def publish(self, channel: str, message: Any) -> bool:
        """Publishes a message synchronously to a channel with JSON serialization."""
        if not self.connected or not self.client:
            return False
        try:
            payload = json.dumps(message, default=self._json_default)
            self.client.publish(channel, payload)
            return True
        except Exception as e:
            logger.debug("redis_publish_error", channel=channel, error=str(e))
            return False

    async def publish_async(self, channel: str, message: Any) -> bool:
        """Publishes a message asynchronously to a channel with JSON serialization."""
        if not self.connected or not self.async_client:
            # Fallback synchronously in case async client is not initialized but sync is
            if self.connected and self.client:
                return self.publish(channel, message)
            return False
        try:
            payload = json.dumps(message, default=self._json_default)
            await self.async_client.publish(channel, payload)
            return True
        except Exception as e:
            logger.debug("redis_async_publish_error", channel=channel, error=str(e))
            return False

    @staticmethod
    def _json_default(obj: Any) -> Any:
        """Helper to serialize types that are not standard JSON, such as float('nan')."""
        if isinstance(obj, float) and (math.isnan(obj) or math.isinf(obj)):
            return None
        if hasattr(obj, "__dict__"):
            return obj.__dict__
        if hasattr(obj, "__slots__"):
            return {slot: getattr(obj, slot, None) for slot in obj.__slots__}
        return str(obj)

    def close(self):
        """Closes any open Redis connections."""
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
        if self.async_client:
            try:
                # Note: for proper async cleanup, use close_async() instead.
                # This sync close is a best-effort fallback for shutdown scenarios.
                import asyncio
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    loop.create_task(self.async_client.aclose())
                else:
                    loop.run_until_complete(self.async_client.aclose())
            except Exception:
                pass
        self.connected = False
        logger.info("redis_client_closed")

    async def close_async(self):
        """Async-safe close for use within the event loop."""
        if self.async_client:
            try:
                await self.async_client.aclose()
            except Exception:
                pass
        if self.client:
            try:
                self.client.close()
            except Exception:
                pass
        self.connected = False
        logger.info("redis_client_closed")
