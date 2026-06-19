import math
from typing import Dict, Any
import structlog

logger = structlog.get_logger(__name__)

class PositionSizer:
    """
    Calculates target order sizes using a blended volatility metric.
    """
    def __init__(self, risk_per_trade: float = 0.01):
        # Risk per trade as a percentage of total equity (e.g., 0.01 = 1%)
        self.risk_per_trade = risk_per_trade

    def compute_blended_volatility(self, rv_1h: float, rv_4h: float) -> float:
        """
        Calculates the blended volatility for position sizing.
        Ensures a hard floor of 20% to prevent dangerously large position sizes
        during periods of extreme low volatility compression.
        """
        # Guard against NaN/None/Invalid values
        if rv_1h is None or not isinstance(rv_1h, (int, float)) or math.isnan(rv_1h):
            rv_1h = 0.0
        if rv_4h is None or not isinstance(rv_4h, (int, float)) or math.isnan(rv_4h):
            rv_4h = 0.0

        # Blend: 70% of 4h RV, 30% of 1h RV
        blended_vol = (0.7 * rv_4h) + (0.3 * rv_1h)

        if math.isnan(blended_vol) or blended_vol <= 0:
            return 0.20

        # Apply 20% floor
        vol_for_sizing = max(blended_vol, 0.20)
        return vol_for_sizing

    def calculate_target_size(self, equity: float, price: float, features: Any, signal_strength: float) -> float:
        """
        Calculates the optimal position size in base currency.
        """
        if equity <= 0 or price <= 0 or math.isnan(equity) or math.isnan(price):
            return 0.0

        if signal_strength is None or math.isnan(signal_strength):
            signal_strength = 0.0
            
        # Support dict-like features (e.g. from event features snapshot or dictionary)
        if hasattr(features, "get"):
            rv_1h = features.get("rv_1h", 0.0)
            rv_4h = features.get("rv_4h", 0.0)
        else:
            # Fallback to direct attribute lookup
            rv_1h = getattr(features, "rv_1h", 0.0)
            rv_4h = getattr(features, "rv_4h", 0.0)
        
        vol = self.compute_blended_volatility(rv_1h, rv_4h)
        
        # Dollar risk we are willing to take
        dollar_risk = equity * self.risk_per_trade
        
        # Assume stop loss distance is proportional to volatility
        # Using vol as a direct divisor for scaling position size
        target_notional = dollar_risk / vol
        
        # Scale by signal strength
        target_notional *= abs(signal_strength)
        
        target_base_size = target_notional / price
        
        if math.isnan(target_base_size) or target_base_size < 0:
            return 0.0
            
        return target_base_size
