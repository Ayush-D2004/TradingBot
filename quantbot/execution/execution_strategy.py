import structlog
from typing import Dict, Any, Tuple

logger = structlog.get_logger(__name__)

class ExecutionStrategyRouter:
    def __init__(self):
        # Could be configured via Config
        self.high_volatility_threshold = 0.05
        self.max_spread_bps_for_market = 12.0
        self.iceberg_slices = 4
        self.gtx_preferred = True

    def route_order(self, symbol: str, side: int, target_size: float, current_price: float, features: Dict[str, Any]) -> Tuple[str, float, str, float]:
        """
        Returns (order_type, limit_price, time_in_force, iceberg_qty).
        """
        rv_1h = features.get("rv_1h", 0.0)
        spread_bps = features.get("spread_bps", 0.0)
        
        # 1. Decide Aggressive (MARKET) vs Passive (LIMIT/GTX)
        is_aggressive = False
        
        if rv_1h > self.high_volatility_threshold:
            # High volatility: guarantee execution if spread is acceptable
            if spread_bps <= self.max_spread_bps_for_market:
                is_aggressive = True

        # Iceberg calculation
        iceberg_qty = 0.0
        if target_size > 0:
            iceberg_qty = target_size / self.iceberg_slices

        if is_aggressive:
            return "MARKET", 0.0, "GTC", iceberg_qty
            
        # 2. Passive execution
        # Capture spread: place slightly inside the mid-price based on side
        offset_bps = max(1.0, spread_bps * 0.20)  # spread_capture_pct = 0.20
        price_offset = current_price * (offset_bps / 10000.0)
        
        if side == 1: # BUY
            limit_price = current_price - price_offset
        else:         # SELL
            limit_price = current_price + price_offset
            
        time_in_force = "GTX" if self.gtx_preferred else "GTC"
        
        return "LIMIT", limit_price, time_in_force, iceberg_qty
