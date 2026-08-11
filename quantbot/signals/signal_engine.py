import structlog
from typing import Dict, Any, List
from .regime_classifier import RegimeClassifier, Regime
from .signals import (
    BaseSignal,
    PreFundingPressureSignal,
    PostLiquidationSnapBackSignal,
    CrossAssetMacroDivergenceSignal,
    RegimeFilteredMomentumSignal,
    OpenInterestDivergenceSignal,
    VWAPDeviationMeanReversionSignal,
    BasisPremiumSignal,
    CrossSectionalRelativeMomentumSignal
)

logger = structlog.get_logger(__name__)

class EnsembleCombiner:
    """
    Combines individual signal outputs using Information Coefficient (IC) weighting.
    """
    def __init__(self, signals: List[BaseSignal]):
        self.signals = signals
        # Initialize uniform weights, would dynamically update via Backtest Engine tracking in production
        self.weights: Dict[str, float] = {s.name: 1.0 / len(signals) for s in signals}

    def combine(self, symbol: str, signal_values: Dict[str, float]) -> float:
        import math
        active = {}
        for name, val in signal_values.items():
            if val is not None and not math.isnan(val) and abs(val) > 1e-9:
                weight = self.weights.get(name, 0.0)
                if weight is not None and not math.isnan(weight) and weight > 0:
                    active[name] = (val, weight)

        if not active:
            return 0.0

        total_weight = sum(w for _, w in active.values())
        if total_weight == 0:
            return 0.0

        ensemble_sig = sum(val * w for val, w in active.values()) / total_weight
        if math.isnan(ensemble_sig):
            return 0.0

        return max(-1.0, min(1.0, ensemble_sig))
        
    def update_weights(self, new_weights: Dict[str, float]):
        """Called periodically by Portfolio Manager / Backtest Engine to adjust to rolling IC-IR."""
        self.weights.update(new_weights)

class SignalEngine:
    """
    Executes the regime classifier and all 8 signals, returning an ensemble signal prediction.
    """
    def __init__(self):
        self.regime_classifier = RegimeClassifier()
        self.signals = [
            PreFundingPressureSignal(),
            PostLiquidationSnapBackSignal(),
            CrossAssetMacroDivergenceSignal(),
            RegimeFilteredMomentumSignal(),
            OpenInterestDivergenceSignal(),
            VWAPDeviationMeanReversionSignal(),
            BasisPremiumSignal(),
            CrossSectionalRelativeMomentumSignal()
        ]
        self.combiner = EnsembleCombiner(self.signals)

    def process_features(self, symbol: str, features: Dict[str, Any]) -> Dict[str, Any]:
        """
        Takes a raw feature snapshot and produces the regime and ensemble signal.
        """
        regime = self.regime_classifier.classify(features)
        
        signal_values = {}
        for sig in self.signals:
            try:
                ts_ms = features.get("timestamp_ns", 0) // 1000000
                val = sig.compute(symbol, features, regime, ts_ms)
                signal_values[sig.name] = val
            except Exception as e:
                logger.error("signal_compute_error", signal=sig.name, symbol=symbol, error=str(e))
                signal_values[sig.name] = 0.0
                
        ensemble_value = self.combiner.combine(symbol, signal_values)
        
        return {
            "symbol": symbol,
            "regime": regime.value,
            "signals": signal_values,
            "ensemble_signal": ensemble_value
        }
