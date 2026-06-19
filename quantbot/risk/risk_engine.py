import time
from typing import Dict, Any, Tuple
import structlog
from .position_sizer import PositionSizer
from .drawdown_tracker import DrawdownTracker
from .circuit_breaker import CircuitBreaker, CircuitBreakerStatus

logger = structlog.get_logger(__name__)

class RiskEngine:
    def __init__(self, initial_equity: float, max_notional_exposure: float = 1000000.0, hedge_mode: bool = True):
        self.position_sizer = PositionSizer(risk_per_trade=0.01)
        self.drawdown_tracker = DrawdownTracker(initial_equity=initial_equity)
        self.circuit_breaker = CircuitBreaker()
        
        self.max_notional_exposure = max_notional_exposure
        self.max_daily_loss = initial_equity * 0.05
        self.current_daily_loss = 0.0
        self.last_loss_reset_day = None
        self.hedge_mode = hedge_mode
        
        self.min_order_size = 0.001
        self.max_order_size = 100.0
        self.min_notional = 5.0
        self.max_open_orders_per_symbol = 10
        self.max_spread_bps = 50.0

    def update_realized_pnl(self, pnl: float, timestamp_ns: int):
        ns_per_day = 86_400 * 1_000_000_000
        event_day = timestamp_ns // ns_per_day
        if self.last_loss_reset_day is None:
            self.last_loss_reset_day = event_day
        elif event_day > self.last_loss_reset_day:
            self.current_daily_loss = 0.0
            self.last_loss_reset_day = event_day
            logger.info("daily_loss_reset", day=event_day, current_daily_loss=0.0)
            
        self.current_daily_loss = max(0.0, self.current_daily_loss - pnl)

    def evaluate_trade(
        self, 
        symbol: str, 
        side: int, 
        price: float, 
        equity: float,
        features: Dict[str, Any],
        signal_strength: float,
        current_position_size: float,
        open_orders_count: int,
        total_gross_exposure: float,
        timestamp_ns: int,
        current_time_ns: int
    ) -> Tuple[bool, float, str, str]:
        """
        Runs the 15-step risk check.
        Returns: (is_approved, target_size, positionSide, rejection_reason)
        """
        ns_per_day = 86_400 * 1_000_000_000
        event_day = timestamp_ns // ns_per_day
        if self.last_loss_reset_day is None:
            self.last_loss_reset_day = event_day
        elif event_day > self.last_loss_reset_day:
            self.current_daily_loss = 0.0
            self.last_loss_reset_day = event_day

        # 1. Circuit Breaker
        dd = self.drawdown_tracker.update(equity)
        cb_status = self.circuit_breaker.evaluate(dd)
        if cb_status == CircuitBreakerStatus.HARD_STOP:
            return False, 0.0, "", "circuit_breaker_hard_stop"
            
        is_reduce_only = (cb_status == CircuitBreakerStatus.REDUCE_ONLY)
        is_buy = (side == 1)
        is_increasing_position = (is_buy and current_position_size >= 0) or (not is_buy and current_position_size <= 0)
        
        # 2. Reduce Only Check
        if is_reduce_only and is_increasing_position:
            return False, 0.0, "", "circuit_breaker_reduce_only_active"
            
        # 3. Equity Sufficient
        if equity <= 0:
            return False, 0.0, "", "insufficient_equity"
            
        # 4. Calculate Target Size via Position Sizer
        target_size = self.position_sizer.calculate_target_size(equity, price, features, signal_strength)
        
        # 5. Cap Size Limit
        target_size = min(target_size, self.max_order_size)

        # 6. Max Open Orders Limit
        if open_orders_count >= self.max_open_orders_per_symbol:
            return False, 0.0, "", "max_open_orders_exceeded"
            
        # 7. Spread Tolerance
        spread_bps = features.get("spread_bps", 0.0)
        if spread_bps > self.max_spread_bps:
            return False, 0.0, "", "spread_too_wide"
            
        # 8. Order Size Min Check
        if target_size < self.min_order_size:
            return False, 0.0, "", "order_size_below_minimum"
            
        # 9. Notional Min Check
        target_notional = target_size * price
        if target_notional < self.min_notional:
            return False, 0.0, "", "notional_below_minimum"
            
        # 10. Daily Loss Limit
        if self.current_daily_loss >= self.max_daily_loss and is_increasing_position:
            return False, 0.0, "", "daily_loss_limit_exceeded"
                
        # 11. Gross Exposure Limit
        if total_gross_exposure + target_notional > self.max_notional_exposure and is_increasing_position:
            return False, 0.0, "", "gross_exposure_limit_exceeded"
                
        # 12. Stale Data Check (tolerance 200ms)
        if current_time_ns - timestamp_ns > 200_000_000:
            return False, 0.0, "", "stale_signal_data"

        # 13. Hedge Mode Validation and Position Side Assignment
        positionSide = "BOTH"
        if self.hedge_mode:
            # If we're buying to enter/add, it's LONG. If we're buying to close, it's SHORT.
            if is_buy:
                positionSide = "LONG" if current_position_size >= 0 else "SHORT"
            else:
                positionSide = "SHORT" if current_position_size <= 0 else "LONG"
                
        # 14. Regime Compatibility Check
        regime = features.get("regime")
        if regime == "HIGH_STRESS" and is_increasing_position:
             return False, 0.0, "", "increasing_position_in_high_stress"

        # 15. Max Leverage Verification
        current_leverage = total_gross_exposure / equity if equity > 0 else 0
        if current_leverage > 3.0 and is_increasing_position:
            return False, 0.0, "", "max_leverage_exceeded"

        return True, target_size, positionSide, ""
