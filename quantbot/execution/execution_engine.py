import structlog
from typing import Dict, Any, Tuple
from quantbot.data.rest_client import BinanceRestClient
from quantbot.execution.order_tracker import OrderTracker
from quantbot.execution.execution_strategy import ExecutionStrategyRouter
from quantbot.execution.tca_monitor import TCAMonitor

logger = structlog.get_logger(__name__)

class ExecutionEngine:
    def __init__(self, rest_client: BinanceRestClient, order_tracker: OrderTracker, tca_monitor: TCAMonitor):
        self.rest_client = rest_client
        self.order_tracker = order_tracker
        self.tca_monitor = tca_monitor
        self.strategy_router = ExecutionStrategyRouter()
        self.precisions = {}

    async def initialize(self):
        try:
            exchange_info = await self.rest_client.get_exchange_info()
            for sym_info in exchange_info.get("symbols", []):
                symbol = sym_info["symbol"]
                price_prec = int(sym_info.get("pricePrecision", 2))
                qty_prec = int(sym_info.get("quantityPrecision", 4))
                self.precisions[symbol] = {
                    "price": price_prec,
                    "qty": qty_prec
                }
            logger.info("exchange_precisions_initialized", cached_count=len(self.precisions))
        except Exception as e:
            logger.error("failed_to_initialize_precisions", error=str(e))

    async def execute_trade(
        self, 
        symbol: str, 
        side: int, 
        target_size: float, 
        current_price: float, 
        features: Dict[str, Any],
        positionSide: str = "BOTH"
    ) -> bool:
        try:
            # 1. Determine execution strategy
            order_type, limit_price, time_in_force, iceberg_qty = self.strategy_router.route_order(
                symbol=symbol, 
                side=side, 
                target_size=target_size, 
                current_price=current_price, 
                features=features
            )
            
            side_str = "BUY" if side == 1 else "SELL"
            
            logger.info("executing_trade", symbol=symbol, side=side_str, positionSide=positionSide, type=order_type, size=target_size, price=limit_price)
            
            # 2. Precision Formatting
            prec = self.precisions.get(symbol, {"price": 2, "qty": 4})
            price_prec = prec["price"]
            qty_prec = prec["qty"]
            
            qty_str = f"{round(target_size, qty_prec):.{qty_prec}f}"
            price_str = f"{round(limit_price, price_prec):.{price_prec}f}" if order_type == "LIMIT" else None
            
            # Binance limits icebergQty to some minimums. We only pass it if it's large enough (e.g. > 0).
            # For simplicity, we just pass the calculated icebergQty.
            iceberg_qty_str = f"{round(iceberg_qty, qty_prec):.{qty_prec}f}" if iceberg_qty > 0 else None
            
            kwargs = {}
            if iceberg_qty_str:
                kwargs["icebergQty"] = float(iceberg_qty_str)
                
            # 3. Place Order
            resp = await self.rest_client.place_order(
                symbol=symbol,
                side=side_str,
                type=order_type,
                quantity=float(qty_str),
                price=float(price_str) if price_str else None,
                timeInForce=time_in_force if order_type == "LIMIT" else None,
                positionSide=positionSide,
                **kwargs
            )
            
            order_id = str(resp.get("orderId"))
            status = resp.get("status", "NEW")
            
            # 4. Register with OrderTracker
            expected_price = limit_price if order_type == "LIMIT" else current_price
            
            self.order_tracker.register_order(
                order_id=order_id, 
                symbol=symbol, 
                side=side, 
                price=expected_price, 
                quantity=float(qty_str)
            )
            
            return True
            
        except Exception as e:
            logger.error("trade_execution_failed", symbol=symbol, side=side, positionSide=positionSide, error=str(e), exc_info=True)
            return False
