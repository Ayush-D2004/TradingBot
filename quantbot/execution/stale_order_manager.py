import asyncio
import time
import aiohttp
import structlog
from quantbot.data.rest_client import BinanceRestClient
from quantbot.execution.order_tracker import OrderTracker

logger = structlog.get_logger(__name__)

class StaleOrderManager:
    """
    Independent asyncio task that continuously polls the OrderTracker.
    Cancels orders that have been open for too long to free up margin and reduce risk.
    """
    def __init__(self, rest_client: BinanceRestClient, order_tracker: OrderTracker, max_age_seconds: float = 60.0, check_interval_seconds: float = 5.0):
        self.rest_client = rest_client
        self.order_tracker = order_tracker
        self.max_age_ns = max_age_seconds * 1_000_000_000
        self.check_interval = check_interval_seconds
        self._running = False

    async def start(self):
        self._running = True
        logger.info("stale_order_manager_started", check_interval=self.check_interval, max_age_s=self.max_age_ns / 1e9)
        
        while self._running:
            try:
                await self._check_stale_orders()
                await asyncio.sleep(self.check_interval)
            except asyncio.CancelledError:
                self._running = False
                break
            except Exception as e:
                logger.critical("stale_order_manager_crashed_restarting", error=str(e), exc_info=True)
                # Restart immediately
                await asyncio.sleep(1.0)

    def stop(self):
        self._running = False

    async def _check_stale_orders(self):
        current_time_ns = time.time_ns()
        open_orders = self.order_tracker.get_open_orders()
        
        for order in open_orders:
            age_ns = current_time_ns - order.creation_time_ns
            if age_ns > self.max_age_ns:
                logger.warning("stale_order_detected_canceling", order_id=order.order_id, symbol=order.symbol, age_s=age_ns / 1e9)
                try:
                    await self.rest_client.cancel_order(symbol=order.symbol, order_id=int(order.order_id))
                    # Optimistically update tracker, though ws user data stream should confirm it
                    self.order_tracker.update_order_status(order.order_id, "CANCELED")
                except aiohttp.ClientResponseError as e:
                    if e.status == 400 and "Unknown order" in str(e.message):
                        # Order was already filled or canceled by exchange
                        logger.info("stale_order_already_gone", order_id=order.order_id, symbol=order.symbol)
                        self.order_tracker.update_order_status(order.order_id, "EXPIRED")
                    else:
                        logger.error("failed_to_cancel_stale_order", order_id=order.order_id, symbol=order.symbol, error=str(e))
                except Exception as e:
                    logger.error("failed_to_cancel_stale_order", order_id=order.order_id, symbol=order.symbol, error=str(e))
