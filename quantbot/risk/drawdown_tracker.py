class DrawdownTracker:
    """
    Tracks High-Water Mark and computes current drawdown to feed into the Circuit Breaker.
    """
    def __init__(self, initial_equity: float):
        self.high_water_mark = initial_equity
        self.current_equity = initial_equity
        self.max_drawdown_observed = 0.0

    def update(self, current_equity: float) -> float:
        """
        Updates the equity curve, returning the current drawdown percentage (positive float).
        """
        if current_equity > self.high_water_mark:
            self.high_water_mark = current_equity
            
        self.current_equity = current_equity
        
        if self.high_water_mark <= 0:
            return 0.0
            
        drawdown = (self.high_water_mark - self.current_equity) / self.high_water_mark
        
        if drawdown > self.max_drawdown_observed:
            self.max_drawdown_observed = drawdown
            
        return drawdown

    def get_current_drawdown(self) -> float:
        if self.high_water_mark <= 0:
            return 0.0
        return (self.high_water_mark - self.current_equity) / self.high_water_mark
