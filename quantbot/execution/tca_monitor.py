import structlog
from typing import Dict
from dataclasses import dataclass

logger = structlog.get_logger(__name__)

@dataclass
class TradeCost:
    symbol: str
    expected_price: float
    actual_price: float
    quantity: float
    side: int
    slippage_bps: float

class TCAMonitor:
    """
    Transaction Cost Analysis Monitor.
    Tracks expected execution price versus actual fill price to measure slippage and algorithm performance.
    """
    def __init__(self):
        from collections import deque
        self.trade_history = deque(maxlen=10000)
        self.cumulative_slippage_usd = 0.0

    def record_execution(self, symbol: str, expected_price: float, actual_price: float, quantity: float, side: int):
        """
        Records the execution and computes slippage.
        side: 1 for BUY, -1 for SELL
        For BUY: slippage > 0 if actual_price > expected_price (bad)
        For SELL: slippage > 0 if actual_price < expected_price (bad)
        """
        if expected_price <= 0:
            return

        # Direction-adjusted difference
        diff = (actual_price - expected_price) * side
        
        slippage_bps = (diff / expected_price) * 10000.0
        slippage_usd = diff * quantity

        self.cumulative_slippage_usd += slippage_usd

        tc = TradeCost(
            symbol=symbol,
            expected_price=expected_price,
            actual_price=actual_price,
            quantity=quantity,
            side=side,
            slippage_bps=slippage_bps
        )
        self.trade_history.append(tc)

        logger.info(
            "tca_execution_recorded",
            symbol=symbol,
            side=side,
            expected=expected_price,
            actual=actual_price,
            slippage_bps=round(slippage_bps, 2),
            slippage_usd=round(slippage_usd, 4),
            cumulative_slippage_usd=round(self.cumulative_slippage_usd, 4)
        )

    def get_average_slippage_bps(self) -> float:
        if not self.trade_history:
            return 0.0
        total_bps = sum(tc.slippage_bps for tc in self.trade_history)
        return total_bps / len(self.trade_history)
