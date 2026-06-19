from enum import Enum
import structlog

logger = structlog.get_logger(__name__)

class CircuitBreakerStatus(Enum):
    NORMAL = "NORMAL"
    WARNING = "WARNING"
    REDUCE_ONLY = "REDUCE_ONLY"
    HARD_STOP = "HARD_STOP"

class CircuitBreaker:
    """
    Tiered circuit breaker that alters trading permissions based on drawdown or sequential errors.
    """
    def __init__(self, warning_dd: float = 0.05, reduce_only_dd: float = 0.10, hard_stop_dd: float = 0.15):
        self.warning_dd = warning_dd
        self.reduce_only_dd = reduce_only_dd
        self.hard_stop_dd = hard_stop_dd
        self.status = CircuitBreakerStatus.NORMAL
        
        self.consecutive_errors = 0
        self.error_hard_stop_limit = 10

    def evaluate(self, current_drawdown: float) -> CircuitBreakerStatus:
        """
        Evaluates current conditions and returns the updated circuit breaker status.
        """
        if self.consecutive_errors >= self.error_hard_stop_limit:
            self._transition(CircuitBreakerStatus.HARD_STOP, "error_limit_exceeded")
            return self.status

        if current_drawdown >= self.hard_stop_dd:
            self._transition(CircuitBreakerStatus.HARD_STOP, "hard_stop_dd_exceeded")
        elif current_drawdown >= self.reduce_only_dd:
            self._transition(CircuitBreakerStatus.REDUCE_ONLY, "reduce_only_dd_exceeded")
        elif current_drawdown >= self.warning_dd:
            self._transition(CircuitBreakerStatus.WARNING, "warning_dd_exceeded")
        elif self.status != CircuitBreakerStatus.HARD_STOP:
            # We don't automatically recover from HARD_STOP without manual intervention, 
            # but we can recover from WARNING or REDUCE_ONLY
            if current_drawdown < self.warning_dd:
                self._transition(CircuitBreakerStatus.NORMAL, "drawdown_recovered")
                
        return self.status

    def manual_reset(self):
        """
        Manually resets the circuit breaker status to NORMAL and clears any consecutive errors.
        """
        logger.info("circuit_breaker_manual_reset_triggered", old_status=self.status.value)
        self.status = CircuitBreakerStatus.NORMAL
        self.consecutive_errors = 0

    def record_error(self):
        self.consecutive_errors += 1
        
    def clear_errors(self):
        self.consecutive_errors = 0

    def _transition(self, new_status: CircuitBreakerStatus, reason: str):
        if self.status != new_status:
            logger.warning("circuit_breaker_transition", old=self.status.value, new=new_status.value, reason=reason)
            self.status = new_status
