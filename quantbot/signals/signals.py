import math
import time
from typing import Dict, Any, Optional
from .regime_classifier import Regime

def safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or not isinstance(val, (int, float)) or math.isnan(val):
        return default
    return float(val)

class BaseSignal:
    def __init__(self, name: str):
        self.name = name

    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int) -> float:
        raise NotImplementedError

class PreFundingPressureSignal(BaseSignal):
    def __init__(self):
        super().__init__("PreFundingPressure")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int) -> float:
        funding_rate = safe_float(features.get("funding_rate"), 0.0)
        funding_z = safe_float(features.get("funding_z"), 0.0)
        next_funding_time_ms = safe_float(features.get("next_funding_time_ms"), 0.0)
        
        if next_funding_time_ms == 0:
            return 0.0
            
        minutes_to_funding = (next_funding_time_ms - timestamp_ms) / 60000.0
        
        if minutes_to_funding < -15 or minutes_to_funding > 45:
            return 0.0
            
        # Post-settlement decay (-10min to +15min)
        if minutes_to_funding < 10:
            # Linear decay to 0 over 25 minutes
            decay_factor = max(0.0, (minutes_to_funding + 15) / 25.0)
        else:
            decay_factor = 1.0

        if abs(funding_z) > 1.5:
            direction = -1.0 if funding_rate > 0 else 1.0
            strength = min(abs(funding_z) / 3.0, 1.0)
            return direction * strength * decay_factor
            
        return 0.0

class PostLiquidationSnapBackSignal(BaseSignal):
    def __init__(self):
        super().__init__("PostLiquidationSnapBack")
        # Internal state per symbol
        self.state = {}
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int) -> float:
        if regime == Regime.HIGH_STRESS:
            return 0.0
            
        liq_rate = safe_float(features.get("liquidation_rate_5m"), 0.0)
        spread_bps = safe_float(features.get("spread_bps"), 0.0)
        vol_ratio = safe_float(features.get("vol_ratio"), 1.0)
        current_price = safe_float(features.get("microprice"), 0.0)
        
        if vol_ratio > 2.5:
            return 0.0  # Cascade ongoing
            
        if symbol not in self.state:
            self.state[symbol] = {"status": "IDLE", "expiry": 0, "target_price": 0.0, "direction": 0.0}
            
        sym_state = self.state[symbol]
        
        # simplified state machine triggered by large liquidation
        if sym_state["status"] == "IDLE":
            if abs(liq_rate) > 2000000 and spread_bps < 20.0:
                sym_state["status"] = "SIGNALING"
                sym_state["expiry"] = timestamp_ms + 30 * 60 * 1000  # 30 mins
                # opposite direction of liquidation
                sym_state["direction"] = 1.0 if liq_rate > 0 else -1.0
                sym_state["target_price"] = current_price * (1.0 + (sym_state["direction"] * 0.003))
                
        if sym_state["status"] == "SIGNALING":
            if timestamp_ms > sym_state["expiry"]:
                sym_state["status"] = "IDLE"
                return 0.0
                
            # Check if price reverted 0.3%
            if (sym_state["direction"] > 0 and current_price >= sym_state["target_price"]) or \
               (sym_state["direction"] < 0 and current_price <= sym_state["target_price"]):
                sym_state["status"] = "IDLE"
                return 0.0
                
            return sym_state["direction"] * 0.5
            
        return 0.0

class CrossAssetMacroDivergenceSignal(BaseSignal):
    def __init__(self):
        super().__init__("CrossAssetMacroDivergence")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int) -> float:
        # Requires external data. If unavailable, safely return 0.0.
        div = safe_float(features.get("macro_divergence"), 0.0)
        return max(-1.0, min(1.0, div))

class RegimeFilteredMomentumSignal(BaseSignal):
    def __init__(self):
        super().__init__("RegimeFilteredMomentum")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int) -> float:
        if regime not in (Regime.TREND_UP, Regime.TREND_DOWN):
            return 0.0
            
        hurst = safe_float(features.get("hurst"), 0.5)
        if hurst <= 0.60:
            return 0.0
            
        mom_z = safe_float(features.get("mom_z_4h"), 0.0)
        sig = mom_z / 3.0  # Scale 3 stdev to 1.0
        return max(-1.0, min(1.0, sig))

class OpenInterestDivergenceSignal(BaseSignal):
    def __init__(self):
        super().__init__("OpenInterestDivergence")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int) -> float:
        oi_change = safe_float(features.get("oi_change_5m"), 0.0)
        price_change = safe_float(features.get("price_change_5m"), 0.0)
        
        # Exhaustion (Bullish move rejected)
        if price_change > 0 and oi_change < 0:
            return -0.5
        # Squeeze building / short covering
        if price_change < 0 and oi_change < 0:
            return 0.5
            
        return 0.0

class VWAPDeviationMeanReversionSignal(BaseSignal):
    def __init__(self):
        super().__init__("VWAPDeviationMeanReversion")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int) -> float:
        if regime != Regime.RANGING:
            return 0.0
            
        vwap_dev = safe_float(features.get("vwap_dev_z"), 0.0)
        if abs(vwap_dev) > 1.5:
            sig = - (vwap_dev / 3.0)
            return max(-1.0, min(1.0, sig))
        return 0.0

class BasisPremiumSignal(BaseSignal):
    def __init__(self):
        super().__init__("BasisPremium")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int) -> float:
        basis_z = safe_float(features.get("basis_z"), 0.0)
        if basis_z > 2.0:
            return -1.0
        elif basis_z < -2.0:
            return 1.0
        return 0.0

class CrossSectionalRelativeMomentumSignal(BaseSignal):
    def __init__(self):
        super().__init__("CrossSectionalRelativeMomentum")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int) -> float:
        rank_percentile = safe_float(features.get("relative_mom_rank"), 0.5)
        sig = (rank_percentile - 0.5) * 2.0
        return max(-1.0, min(1.0, sig))
