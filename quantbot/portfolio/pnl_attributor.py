import structlog
from typing import Dict

logger = structlog.get_logger(__name__)

class PnLAttributor:
    """
    Attributes Realized PnL to specific symbols and underlying signals.
    """
    def __init__(self):
        # symbol -> realized pnl
        self.symbol_pnl: Dict[str, float] = {}
        # signal_name -> realized pnl
        self.signal_pnl: Dict[str, float] = {}

    def record_trade_pnl(self, symbol: str, pnl: float, dominant_signal: str = "Ensemble"):
        """
        Records the realized PnL of a closed trade.
        """
        if symbol not in self.symbol_pnl:
            self.symbol_pnl[symbol] = 0.0
        self.symbol_pnl[symbol] += pnl
        
        if dominant_signal not in self.signal_pnl:
            self.signal_pnl[dominant_signal] = 0.0
        self.signal_pnl[dominant_signal] += pnl
        
        logger.info(
            "pnl_attributed", 
            symbol=symbol, 
            pnl=pnl, 
            signal=dominant_signal,
            total_symbol_pnl=self.symbol_pnl[symbol],
            total_signal_pnl=self.signal_pnl[dominant_signal]
        )

    def get_symbol_performance(self) -> Dict[str, float]:
        return self.symbol_pnl.copy()
        
    def get_signal_performance(self) -> Dict[str, float]:
        return self.signal_pnl.copy()
