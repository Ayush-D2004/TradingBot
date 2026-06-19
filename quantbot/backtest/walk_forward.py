import structlog
from typing import List, Tuple
from dataclasses import dataclass

logger = structlog.get_logger(__name__)

@dataclass
class WalkForwardPeriod:
    train_start: int
    train_end: int
    test_start: int
    test_end: int

class WalkForwardAnalyzer:
    """
    Splits historical data periods into Training/Tuning and Testing (Out-of-sample)
    windows for robust backtesting.
    """
    def __init__(self, data_start: int, data_end: int, train_days: int = 30, test_days: int = 7):
        self.data_start = data_start
        self.data_end = data_end
        self.train_ns = train_days * 24 * 3600 * 1_000_000_000
        self.test_ns = test_days * 24 * 3600 * 1_000_000_000

    def generate_periods(self) -> List[WalkForwardPeriod]:
        """
        Generates sliding windows of train/test periods.
        """
        periods = []
        current_train_start = self.data_start
        
        while True:
            current_train_end = current_train_start + self.train_ns
            current_test_start = current_train_end
            current_test_end = current_test_start + self.test_ns
            
            if current_test_end > self.data_end:
                break
                
            periods.append(WalkForwardPeriod(
                train_start=current_train_start,
                train_end=current_train_end,
                test_start=current_test_start,
                test_end=current_test_end
            ))
            
            # Slide window forward by the test period length
            current_train_start += self.test_ns
            
        logger.info("walk_forward_periods_generated", num_periods=len(periods))
        return periods
