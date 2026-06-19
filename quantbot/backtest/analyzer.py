import numpy as np
import pandas as pd
from typing import Dict, Any

class PerformanceAnalyzer:
    """
    Computes standard trading metrics given an equity curve or series of returns.
    """
    def __init__(self, risk_free_rate: float = 0.0):
        self.risk_free_rate = risk_free_rate

    def analyze(self, equity_curve: pd.Series) -> Dict[str, Any]:
        """
        equity_curve: pd.Series of total portfolio equity over time, indexed by datetime.
        Returns a dictionary of computed metrics.
        """
        if equity_curve.empty or len(equity_curve) < 2:
            return {}

        returns = equity_curve.pct_change().dropna()
        
        total_return = (equity_curve.iloc[-1] / equity_curve.iloc[0]) - 1.0
        
        # Annualization factor assumes 1-minute data for this example
        # Minutes in a year = 60 * 24 * 365 = 525600
        ann_factor = 525600
        
        mean_return = returns.mean()
        std_dev = returns.std()
        
        # Sharpe Ratio
        if std_dev > 0:
            sharpe_ratio = ((mean_return * ann_factor) - self.risk_free_rate) / (std_dev * np.sqrt(ann_factor))
        else:
            sharpe_ratio = 0.0
            
        # Sortino Ratio
        negative_returns = returns[returns < 0]
        downside_std = negative_returns.std()
        if downside_std > 0:
            sortino_ratio = ((mean_return * ann_factor) - self.risk_free_rate) / (downside_std * np.sqrt(ann_factor))
        else:
            sortino_ratio = 0.0
            
        # Max Drawdown
        rolling_max = equity_curve.cummax()
        drawdown = (equity_curve - rolling_max) / rolling_max
        max_drawdown = drawdown.min()
        
        return {
            "Total Return": total_return,
            "Annualized Return": mean_return * ann_factor,
            "Annualized Volatility": std_dev * np.sqrt(ann_factor),
            "Sharpe Ratio": sharpe_ratio,
            "Sortino Ratio": sortino_ratio,
            "Max Drawdown": max_drawdown
        }
