import structlog
from typing import Dict, Any, List
from .regime_classifier import RegimeClassifier, Regime
from .signals import (
    BaseSignal,
    OrderFlowImbalanceSignal,
    QueueImbalanceMicropriceReversionSignal,
    OUProcessMeanReversionSignal,
    VolScaledTSMOMSignal,
    PreFundingPressureSignal,
    PostLiquidationSnapBackSignal,
    OpenInterestDivergenceSignal,
    BasisPremiumSignal,
    CrossSectionalRelativeMomentumSignal
)

logger = structlog.get_logger(__name__)

class SignalStateManager:
    def __init__(self):
        # Nested dict: symbol -> signal_name -> dict(state)
        import collections
        self._states = collections.defaultdict(lambda: collections.defaultdict(dict))
        self._last_ts = collections.defaultdict(lambda: collections.defaultdict(int))

    def get_state(self, symbol: str, signal_name: str) -> Dict[str, Any]:
        return self._states[symbol][signal_name]

    def set_state(self, symbol: str, signal_name: str, state: Dict[str, Any], timestamp_ms: int) -> bool:
        """
        Sets state and enforces timestamp monotonicity.
        Returns True if state was updated, False if discarded due to old timestamp.
        """
        if timestamp_ms <= self._last_ts[symbol][signal_name] and timestamp_ms != 0:
            return False # Discard outdated event
        self._states[symbol][signal_name] = state
        self._last_ts[symbol][signal_name] = timestamp_ms
        return True

class EnsembleCombiner:
    """
    Combines individual signal outputs using Information Coefficient (IC) weighting.
    """
    def __init__(self, signals: List[BaseSignal], min_samples_required: int = 200):
        self.signals = signals
        self.min_samples_required = min_samples_required
        self.weights: Dict[str, float] = {s.name: 1.0 / len(signals) for s in signals}
        self.sample_counts: Dict[str, int] = {s.name: 0 for s in signals}
        self.event_driven = {"PostLiquidationSnapBack", "BasisPremium"}

    def combine(self, symbol: str, signal_values: Dict[str, float]) -> float:
        import math
        active = {}
        for name, val in signal_values.items():
            if val is not None and not math.isnan(val):
                # 2B: Increment on every evaluation, not just non-zero outputs
                self.sample_counts[name] = self.sample_counts.get(name, 0) + 1
                
                if abs(val) > 1e-9:
                    weight = self.weights.get(name, 0.0)
                    if weight is not None and not math.isnan(weight) and weight > 0:
                        if name in self.event_driven:
                            n_i = self.sample_counts[name]
                            adjusted_weight = weight * (n_i / (n_i + 30.0))
                            active[name] = (val, adjusted_weight)
                        else:
                            if self.sample_counts[name] < self.min_samples_required:
                                continue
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
        self.state_manager = SignalStateManager()
        self.signals = [
            OrderFlowImbalanceSignal(),
            QueueImbalanceMicropriceReversionSignal(),
            OUProcessMeanReversionSignal(),
            VolScaledTSMOMSignal(),
            PreFundingPressureSignal(),
            PostLiquidationSnapBackSignal(),
            OpenInterestDivergenceSignal(),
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
                val = sig.compute(symbol, features, regime, ts_ms, self.state_manager)
                signal_values[sig.name] = val
            except Exception as e:
                logger.error("signal_compute_error", signal=sig.name, symbol=symbol, error=str(e))
                signal_values[sig.name] = 0.0
                
        ensemble_value = self.combiner.combine(symbol, signal_values)
        
        return {
            "symbol": symbol,
            "regime": regime.value,
            "position_multiplier": self.regime_classifier.get_position_multiplier(features),
            "signals": signal_values,
            "ensemble_signal": ensemble_value
        }
