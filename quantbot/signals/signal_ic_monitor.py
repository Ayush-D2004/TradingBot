import structlog
from typing import Dict, List, Deque
from collections import deque
import numpy as np
from .signal_engine import EnsembleCombiner

logger = structlog.get_logger(__name__)

class SignalICMonitor:
    """
    Monitors the rolling Information Coefficient (IC) of each signal.
    Updates the EnsembleCombiner weights based on historical IC-IR.
    """
    def __init__(self, combiner: EnsembleCombiner, window_size: int = 100):
        self.combiner = combiner
        self.window_size = window_size
        
        # Track historical signal values and corresponding forward returns
        self.signal_history: Dict[str, Deque[float]] = {name: deque(maxlen=window_size) for name in combiner.weights.keys()}
        self.forward_returns: Deque[float] = deque(maxlen=window_size)

    def record_step(self, signal_values: Dict[str, float], forward_return: float):
        """
        Records the past signals and the subsequent forward return.
        """
        self.forward_returns.append(forward_return)
        for name in self.signal_history.keys():
            val = signal_values.get(name, 0.0)
            self.signal_history[name].append(val)
                
    def recompute_weights(self):
        """
        Recomputes ICs and updates the ensemble weights.
        """
        if len(self.forward_returns) < max(10, self.window_size // 10):
            # Not enough data
            return
            
        returns_array = np.array(self.forward_returns)
        new_weights = {}
        total_ic = 0.0
        
        for name, history in self.signal_history.items():
            if len(history) != len(returns_array):
                continue
                
            sig_array = np.array(history)
            
            # Prevent division by zero if std is 0
            if np.std(sig_array) == 0 or np.std(returns_array) == 0:
                ic = 0.0
            else:
                # Calculate Pearson correlation
                ic = np.corrcoef(sig_array, returns_array)[0, 1]
                if np.isnan(ic):
                    ic = 0.0
                    
            # We want positive correlation. 
            # If a signal is anti-correlated, we could flip it, but for now we clamp at 0
            weight = max(0.0, ic)
            new_weights[name] = weight
            total_ic += weight
            
        if total_ic > 0:
            # Normalize
            for name in new_weights:
                new_weights[name] /= total_ic
            self.combiner.update_weights(new_weights)
            logger.info("ensemble_weights_updated", new_weights=new_weights)
        else:
            logger.warning("all_signals_zero_ic")
