import math
import numpy as np
from typing import Dict, Any
from .regime_classifier import Regime

def safe_float(val: Any, default: float = 0.0) -> float:
    if val is None or not isinstance(val, (int, float)) or math.isnan(val):
        return default
    return float(val)

class BaseSignal:
    def __init__(self, name: str):
        self.name = name

    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        raise NotImplementedError

# --- Tier A: Core Replacements ---

class OrderFlowImbalanceSignal(BaseSignal):
    def __init__(self):
        super().__init__("OrderFlowImbalance")
        import collections
        self.history = collections.defaultdict(lambda: collections.deque(maxlen=1000))
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        # Tends to work best in trending or high-stress regimes as a micro-structural push
        ofi_5m = safe_float(features.get("ofi_5m"), 0.0)
        
        hist = self.history[symbol]
        hist.append(ofi_5m)
        
        if len(hist) < 100:
            return 0.0
            
        # Normalize OFI using rolling Z-score
        mean = np.mean(hist)
        std = np.std(hist)
        
        if std == 0.0:
            return 0.0
            
        z_score = (ofi_5m - mean) / std
        # Map 3-sigma event to 1.0
        sig = z_score / 3.0 
        return max(-1.0, min(1.0, sig))

class QueueImbalanceMicropriceReversionSignal(BaseSignal):
    def __init__(self):
        super().__init__("QueueImbalanceMicropriceReversion")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        if regime not in (Regime.RANGING, Regime.HIGH_STRESS):
            return 0.0
            
        microprice = safe_float(features.get("microprice"), 0.0)
        midprice = safe_float(features.get("midprice"), 0.0)
        qi = safe_float(features.get("queue_imbalance"), 0.0)
        
        if microprice == 0.0 or midprice == 0.0:
            return 0.0
            
        if state_manager is not None:
            state = state_manager.get_state(symbol, self.name)
            prev_ema = state.get("ema_qi", qi)
            new_ema = prev_ema * 0.9 + qi * 0.1
            
            updated = state_manager.set_state(symbol, self.name, {"ema_qi": new_ema}, timestamp_ms)
            if not updated:
                return 0.0
            ema_qi = new_ema
        else:
            ema_qi = qi
            
        dev_bps = ((microprice - midprice) / midprice) * 10000.0
        
        if dev_bps > 1.0 and ema_qi < -0.3:
            return -0.5
        if dev_bps < -1.0 and ema_qi > 0.3:
            return 0.5
            
        return 0.0
            
        microprice = safe_float(features.get("microprice"), 0.0)
        midprice = safe_float(features.get("midprice"), 0.0)
        qi = safe_float(features.get("queue_imbalance"), 0.0)
        
        if microprice == 0.0 or midprice == 0.0:
            return 0.0
            
        # Update EMA of Queue Imbalance
        if symbol not in self.emas:
            self.emas[symbol] = qi
        else:
            self.emas[symbol] = self.emas[symbol] * 0.9 + qi * 0.1
            
        ema_qi = self.emas[symbol]
        
        # Deviation of microprice from mid
        dev_bps = ((microprice - midprice) / midprice) * 10000.0
        
        # If microprice is way above midprice but queue imbalance is deeply negative, 
        # it's a strong reversion signal downwards.
        if dev_bps > 1.0 and ema_qi < -0.3:
            return -0.5
        if dev_bps < -1.0 and ema_qi > 0.3:
            return 0.5
            
        return 0.0

class OUProcessMeanReversionSignal(BaseSignal):
    def __init__(self):
        super().__init__("OUProcessMeanReversion")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        if regime != Regime.RANGING:
            return 0.0
            
        # Simplified OU proxy: we use mom_z_1h as a proxy for mean reversion in ranging markets
        # A true OU process would track log-price half-life in a state dictionary.
        # If Z-score of 1h return is extreme in a ranging regime, revert.
        z = safe_float(features.get("mom_z_1h"), 0.0)
        
        if z > 1.5:
            return -min(1.0, (z - 1.5) / 1.5)
        elif z < -1.5:
            return min(1.0, (-z - 1.5) / 1.5)
            
        return 0.0

class VolScaledTSMOMSignal(BaseSignal):
    def __init__(self):
        super().__init__("VolScaledTSMOM")
        self.target_vol_annual = 0.40 # 40% annualized vol target
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        adx = safe_float(features.get("adx_14"), 0.0)
        if adx < 25.0:
            # Not trending strongly enough
            return 0.0
            
        mom_1h = safe_float(features.get("mom_z_1h"), 0.0)
        mom_4h = safe_float(features.get("mom_z_4h"), 0.0)
        rv_4h = safe_float(features.get("rv_4h"), 0.0)
        
        if rv_4h == 0.0:
            return 0.0
            
        # Blend signals
        raw_sig = np.sign(mom_4h) * 0.7 + np.sign(mom_1h) * 0.3
        
        # Volatility scaling: target / realized
        vol_scalar = min(1.5, self.target_vol_annual / rv_4h)
        
        return max(-1.0, min(1.0, raw_sig * vol_scalar))

# --- Tier B: Fixed Plumbing Signals ---

class PreFundingPressureSignal(BaseSignal):
    def __init__(self):
        super().__init__("PreFundingPressure")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        funding_rate = safe_float(features.get("funding_rate"), 0.0)
        funding_z = safe_float(features.get("funding_z"), 0.0)
        next_funding_time_ms = safe_float(features.get("next_funding_time_ms"), 0.0)
        
        if next_funding_time_ms == 0:
            return 0.0
            
        minutes_to_funding = (next_funding_time_ms - timestamp_ms) / 60000.0
        
        if minutes_to_funding < -15 or minutes_to_funding > 45:
            return 0.0
            
        if minutes_to_funding < 10:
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
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        net_liq = safe_float(features.get("net_liq_5m"), 0.0)
        spread_bps = safe_float(features.get("spread_bps"), 0.0)
        vol_ratio = safe_float(features.get("vol_ratio"), 1.0)
        current_price = safe_float(features.get("microprice"), 0.0)
        
        if vol_ratio > 2.5:
            return 0.0 
            
        if state_manager is not None:
            state = state_manager.get_state(symbol, self.name)
        else:
            state = {}

        if not state:
            state.update({
                "status": "IDLE", 
                "expiry": 0, 
                "target_price": 0.0, 
                "direction": 0.0,
                "prev_net_liq": 0.0,
                "decel_count": 0,
                "baseline_spread": spread_bps
            })
            
        sym_state = state.copy()
        
        prev_net_liq = sym_state.get("prev_net_liq", 0.0)
        
        if abs(net_liq) < abs(prev_net_liq) and abs(net_liq) > 100000:
            sym_state["decel_count"] = sym_state.get("decel_count", 0) + 1
        else:
            sym_state["decel_count"] = 0
            
        sym_state["baseline_spread"] = sym_state.get("baseline_spread", spread_bps) * 0.99 + spread_bps * 0.01
        sym_state["prev_net_liq"] = net_liq
        
        if sym_state["status"] == "IDLE":
            if abs(net_liq) > 2000000:
                sym_state["status"] = "CASCADE_DETECTED"
                sym_state["direction"] = -np.sign(net_liq) if net_liq != 0 else 0.0
                
        elif sym_state["status"] == "CASCADE_DETECTED":
            if sym_state["decel_count"] >= 2 and spread_bps < sym_state["baseline_spread"] * 1.5:
                sym_state["status"] = "SIGNALING"
                sym_state["expiry"] = timestamp_ms + 30 * 60 * 1000 
                sym_state["target_price"] = current_price * (1.0 + (sym_state["direction"] * 0.003))
            elif abs(net_liq) < 500000:
                sym_state["status"] = "IDLE"
                
        if state_manager is not None:
            updated = state_manager.set_state(symbol, self.name, sym_state, timestamp_ms)
            if not updated:
                return 0.0 
        
        if sym_state["status"] == "SIGNALING":
            if timestamp_ms > sym_state["expiry"]:
                sym_state["status"] = "IDLE"
                if state_manager is not None:
                    state_manager.set_state(symbol, self.name, sym_state, timestamp_ms)
                return 0.0
                
            if (sym_state["direction"] > 0 and current_price >= sym_state["target_price"]) or \
               (sym_state["direction"] < 0 and current_price <= sym_state["target_price"]):
                sym_state["status"] = "IDLE"
                if state_manager is not None:
                    state_manager.set_state(symbol, self.name, sym_state, timestamp_ms)
                return 0.0
                
            return sym_state["direction"] * 0.5
            
        return 0.0
            
        net_liq = safe_float(features.get("net_liq_5m"), 0.0)
        spread_bps = safe_float(features.get("spread_bps"), 0.0)
        vol_ratio = safe_float(features.get("vol_ratio"), 1.0)
        current_price = safe_float(features.get("microprice"), 0.0)
        
        if vol_ratio > 2.5:
            return 0.0 
            
        if symbol not in self.state:
            self.state[symbol] = {"status": "IDLE", "expiry": 0, "target_price": 0.0, "direction": 0.0}
            
        sym_state = self.state[symbol]
        
        if sym_state["status"] == "IDLE":
            if abs(net_liq) > 2000000 and spread_bps < 20.0:
                sym_state["status"] = "SIGNALING"
                sym_state["expiry"] = timestamp_ms + 30 * 60 * 1000 
                sym_state["direction"] = -np.sign(net_liq) if net_liq != 0 else 0.0
                sym_state["target_price"] = current_price * (1.0 + (sym_state["direction"] * 0.003))
                
        if sym_state["status"] == "SIGNALING":
            if timestamp_ms > sym_state["expiry"]:
                sym_state["status"] = "IDLE"
                return 0.0
                
            if (sym_state["direction"] > 0 and current_price >= sym_state["target_price"]) or \
               (sym_state["direction"] < 0 and current_price <= sym_state["target_price"]):
                sym_state["status"] = "IDLE"
                return 0.0
                
            return sym_state["direction"] * 0.5
            
        return 0.0

class OpenInterestDivergenceSignal(BaseSignal):
    def __init__(self):
        super().__init__("OpenInterestDivergence")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        oi_change = safe_float(features.get("oi_change_5m"), 0.0)
        price_change = safe_float(features.get("price_change_5m"), 0.0)
        
        if price_change > 0 and oi_change < 0:
            return -0.5
        if price_change < 0 and oi_change < 0:
            return 0.5
            
        return 0.0

class BasisPremiumSignal(BaseSignal):
    def __init__(self):
        super().__init__("BasisPremium")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        basis_z = safe_float(features.get("basis_z"), 0.0)
        if basis_z > 2.0:
            return -1.0
        elif basis_z < -2.0:
            return 1.0
        return 0.0

class CrossSectionalRelativeMomentumSignal(BaseSignal):
    def __init__(self):
        super().__init__("CrossSectionalRelativeMomentum")
        
    def compute(self, symbol: str, features: Dict[str, Any], regime: Regime, timestamp_ms: int, state_manager: Any = None) -> float:
        rank_percentile = safe_float(features.get("relative_mom_rank"), 0.5)
        sig = (rank_percentile - 0.5) * 2.0
        return max(-1.0, min(1.0, sig))
