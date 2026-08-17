import math
from enum import Enum
import structlog
from typing import Dict, Any, Tuple

logger = structlog.get_logger(__name__)

class Regime(str, Enum):
    TREND_UP = "TREND_UP"
    TREND_DOWN = "TREND_DOWN"
    RANGING = "RANGING"
    HIGH_STRESS = "HIGH_STRESS"
    UNKNOWN = "UNKNOWN"

    @classmethod
    def to_numeric(cls, regime: "Regime") -> int:
        mapping = {
            cls.TREND_UP: 2,
            cls.TREND_DOWN: -2,
            cls.RANGING: 1,
            cls.UNKNOWN: 0,
            cls.HIGH_STRESS: 3
        }
        return mapping[regime]

    @classmethod
    def from_numeric(cls, val: float) -> "Regime":
        # Decode the smoothed numeric value back to a regime
        if val >= 2.5:
            return cls.HIGH_STRESS
        elif val >= 1.5:
            return cls.TREND_UP
        elif val <= -1.5:
            return cls.TREND_DOWN
        elif 0.5 <= val < 1.5:
            return cls.RANGING
        else:
            return cls.UNKNOWN

def safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or not isinstance(val, (int, float)) or math.isnan(val):
        return default
    return float(val)

class RegimeClassifier:
    """
    Classifies the market regime based on deterministic scoring and exponential smoothing.
    """
    def __init__(self):
        self.smoothed_state = None
        self.alpha = 2.0 / (5.0 + 1.0)  # 5-period EMA
        self.current_regime = Regime.UNKNOWN
        self.periods_in_regime = 0

    def get_position_multiplier(self, features: Dict[str, Any]) -> float:
        if self.current_regime in (Regime.TREND_UP, Regime.TREND_DOWN):
            base = 1.0
        elif self.current_regime == Regime.RANGING:
            base = 0.5
        elif self.current_regime == Regime.HIGH_STRESS:
            base = 0.1
        else:
            base = 0.1
            
        vpin = safe_float(features.get("vpin"), 0.0)
        if vpin > 0.85:
            base *= 0.2
        elif vpin > 0.70:
            base *= 0.5
            
        return base

    def _compute_raw_regime(self, features: Dict[str, Any]) -> Regime:
        vol_ratio = safe_float(features.get("vol_ratio"), 1.0)
        liquidation_rate = safe_float(features.get("liquidation_rate_5m"), 0.0)
        spread_percentile = safe_float(features.get("spread_percentile"), 0.5)
        funding_z = safe_float(features.get("funding_z"), 0.0)
        
        adx_14 = safe_float(features.get("adx_14"), 20.0)
        hurst = safe_float(features.get("hurst"), 0.5)
        
        mom_z_1h = safe_float(features.get("mom_z_1h"), 0.0)
        mom_z_4h = safe_float(features.get("mom_z_4h"), 0.0)
        mom_z_24h = safe_float(features.get("mom_z_24h"), 0.0)
        ofi_5m = safe_float(features.get("ofi_5m"), 0.0)

        # Compute mom alignment
        sum_abs = abs(mom_z_1h) + abs(mom_z_4h) + abs(mom_z_24h)
        if sum_abs > 0:
            mom_alignment = abs(mom_z_1h + mom_z_4h + mom_z_24h) / sum_abs
        else:
            mom_alignment = 0.0

        # STRESS check
        stress_score = 0.0
        if vol_ratio > 2.0: stress_score += 0.35
        elif vol_ratio > 1.5: stress_score += 0.15
        
        if liquidation_rate > 5_000_000: stress_score += 0.30
        elif liquidation_rate > 1_000_000: stress_score += 0.15
        
        if spread_percentile > 0.90: stress_score += 0.20
        if abs(funding_z) > 3.0: stress_score += 0.15
        
        vpin = safe_float(features.get("vpin"), 0.0)
        if vpin > 0.8: stress_score += 0.25

        if stress_score > 0.65:
            return Regime.HIGH_STRESS

        # TREND check
        trend_score = 0.0
        if adx_14 > 35: trend_score += 0.35
        elif adx_14 > 25: trend_score += 0.20
        
        if hurst > 0.60: trend_score += 0.30
        elif hurst > 0.55: trend_score += 0.15
        
        if mom_alignment > 0.8: trend_score += 0.25
        elif mom_alignment > 0.6: trend_score += 0.15

        # RANGING check
        ranging_score = 0.0
        if hurst < 0.45: ranging_score += 0.40
        elif hurst < 0.50: ranging_score += 0.20
        
        if adx_14 < 18: ranging_score += 0.30
        elif adx_14 < 24: ranging_score += 0.15
        
        if mom_alignment < 0.30: ranging_score += 0.20
        if vol_ratio < 0.80: ranging_score += 0.10

        is_trend = trend_score > 0.55
        is_ranging = ranging_score > 0.55

        if is_trend and is_ranging:
            return Regime.UNKNOWN
        elif is_trend:
            direction = 1 if (ofi_5m + mom_z_4h) > 0 else -1
            return Regime.TREND_UP if direction > 0 else Regime.TREND_DOWN
        elif is_ranging:
            return Regime.RANGING
            
        return Regime.UNKNOWN

    def classify(self, features: Dict[str, Any]) -> Regime:
        try:
            raw_regime = self._compute_raw_regime(features)
            raw_numeric = Regime.to_numeric(raw_regime)
            
            if self.smoothed_state is None:
                self.smoothed_state = float(raw_numeric)
            else:
                self.smoothed_state = (raw_numeric - self.smoothed_state) * self.alpha + self.smoothed_state
                
            proposed_regime = Regime.from_numeric(self.smoothed_state)
            
            # Minimum regime duration check
            if proposed_regime == self.current_regime:
                self.periods_in_regime += 1
            else:
                if self.periods_in_regime >= 3 or self.current_regime == Regime.UNKNOWN:
                    self.current_regime = proposed_regime
                    self.periods_in_regime = 1
                else:
                    self.periods_in_regime += 1
                    
            return self.current_regime
        except Exception as e:
            logger.error("regime_classification_error", error=str(e), exc_info=True)
            return self.current_regime
