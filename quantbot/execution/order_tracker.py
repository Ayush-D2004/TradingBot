import time
import structlog
from typing import Dict, Any, List
from dataclasses import dataclass, field

logger = structlog.get_logger(__name__)

@dataclass
class Order:
    order_id: str
    symbol: str
    side: int # 1 for BUY, -1 for SELL
    price: float
    quantity: float
    filled_quantity: float = 0.0
    status: str = "NEW" # NEW, PARTIALLY_FILLED, FILLED, CANCELED, EXPIRED
    creation_time_ns: int = field(default_factory=lambda: time.time_ns())

class OrderTracker:
    """
    Maintains the local state of all open and recently closed orders.
    """
    def __init__(self):
        self.open_orders: Dict[str, Order] = {}
        self.closed_orders: Dict[str, Order] = {}
        self.untracked_updates: Dict[str, Dict[str, Any]] = {}

    def register_order(self, order_id: str, symbol: str, side: int, price: float, quantity: float):
        order = Order(
            order_id=order_id,
            symbol=symbol,
            side=side,
            price=price,
            quantity=quantity
        )
        self.open_orders[order_id] = order
        logger.debug("order_registered", order_id=order_id, symbol=symbol, side=side)
        
        # Apply any cached untracked updates that arrived early due to race conditions
        if order_id in self.untracked_updates:
            update = self.untracked_updates.pop(order_id)
            logger.info("applying_cached_untracked_order_update", order_id=order_id, status=update["status"])
            self.update_order_status(order_id, update["status"], update["filled_qty"])

    def update_order_status(self, order_id: str, status: str, filled_qty: float = None):
        if order_id not in self.open_orders:
            # If already closed, ignore to prevent double processing
            if order_id in self.closed_orders:
                return

            # Otherwise, cache early update due to race condition (WS before REST response)
            self.untracked_updates[order_id] = {
                "status": status,
                "filled_qty": filled_qty,
                "timestamp": time.time_ns()
            }
            # Limit memory size of untracked cache to 1000 items
            if len(self.untracked_updates) > 1000:
                oldest_id = next(iter(self.untracked_updates))
                del self.untracked_updates[oldest_id]
                
            logger.debug("cached_untracked_order_update", order_id=order_id, status=status)
            return

        order = self.open_orders[order_id]
        order.status = status
        
        if filled_qty is not None:
            order.filled_quantity = filled_qty

        if status in ["FILLED", "CANCELED", "EXPIRED", "REJECTED"]:
            self.closed_orders[order_id] = order
            del self.open_orders[order_id]
            logger.debug("order_closed", order_id=order_id, status=status)
            
            # Prune closed_orders to keep memory bounded (L4 task)
            if len(self.closed_orders) > 1000:
                oldest_id = next(iter(self.closed_orders))
                del self.closed_orders[oldest_id]

    def get_open_orders(self) -> List[Order]:
        return list(self.open_orders.values())
        
    def get_open_orders_by_symbol(self, symbol: str) -> List[Order]:
        return [o for o in self.open_orders.values() if o.symbol == symbol]

    def get_open_orders_count(self, symbol: str) -> int:
        return len(self.get_open_orders_by_symbol(symbol))
