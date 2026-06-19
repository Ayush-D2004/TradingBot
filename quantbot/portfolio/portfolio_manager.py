import structlog
from typing import Dict, List
from dataclasses import dataclass

logger = structlog.get_logger(__name__)

@dataclass
class SymbolPosition:
    symbol: str
    size: float = 0.0
    entry_price: float = 0.0
    realized_pnl: float = 0.0
    unrealized_pnl: float = 0.0

class PortfolioManager:
    """
    Maintains local state of all open positions, balances, and PnL.
    """
    def __init__(self, initial_equity: float):
        self.initial_equity = initial_equity
        self.realized_pnl = 0.0
        self.positions: Dict[str, SymbolPosition] = {}
        
    def get_position(self, symbol: str) -> SymbolPosition:
        if symbol not in self.positions:
            self.positions[symbol] = SymbolPosition(symbol=symbol)
        return self.positions[symbol]

    def update_from_execution(self, symbol: str, fill_price: float, fill_qty: float, side: int):
        """
        Updates position sizing, average entry price, and realized PnL upon trade execution.
        side: 1 for buy, -1 for sell
        """
        pos = self.get_position(symbol)
        trade_qty = fill_qty * side
        
        # If position is zero, simply open a new position
        if pos.size == 0.0:
            pos.size = trade_qty
            pos.entry_price = fill_price
            return

        # If increasing the position (same direction)
        if (pos.size > 0 and trade_qty > 0) or (pos.size < 0 and trade_qty < 0):
            total_cost = (abs(pos.size) * pos.entry_price) + (abs(trade_qty) * fill_price)
            pos.size += trade_qty
            if abs(pos.size) > 0:
                pos.entry_price = total_cost / abs(pos.size)
            return

        # If reducing or flipping position (opposite direction)
        # 1. Close existing position fully or partially
        closed_qty = min(abs(pos.size), abs(trade_qty))
        direction = 1 if pos.size > 0 else -1
        pnl = (fill_price - pos.entry_price) * closed_qty * direction
        pos.realized_pnl += pnl
        self.realized_pnl += pnl
        
        # Calculate remaining trade quantity after closing
        remaining_qty = abs(trade_qty) - closed_qty
        
        if remaining_qty > 0:
            # Position flipped! Open the new position with the remaining qty at fill price
            pos.size = remaining_qty * (-direction)
            pos.entry_price = fill_price
        else:
            # Position reduced (or fully closed)
            pos.size += trade_qty
            if abs(pos.size) < 1e-8:
                pos.size = 0.0
                pos.entry_price = 0.0

    def update_unrealized_pnl(self, mark_prices: Dict[str, float]):
        """
        Updates the unrealized PnL based on current mark prices.
        """
        for symbol, pos in self.positions.items():
            if abs(pos.size) > 0 and symbol in mark_prices:
                mark_price = mark_prices[symbol]
                direction = 1 if pos.size > 0 else -1
                pos.unrealized_pnl = (mark_price - pos.entry_price) * abs(pos.size) * direction
            else:
                pos.unrealized_pnl = 0.0

    def get_total_equity(self) -> float:
        """
        Calculates total equity including initial balance, realized, and unrealized PnL.
        """
        total_unrealized = sum(pos.unrealized_pnl for pos in self.positions.values())
        return self.initial_equity + self.realized_pnl + total_unrealized
        
    def get_total_gross_exposure(self, mark_prices: Dict[str, float]) -> float:
        """
        Calculates total absolute notional exposure across all symbols.
        """
        gross = 0.0
        for symbol, pos in self.positions.items():
            if abs(pos.size) > 0 and symbol in mark_prices:
                gross += abs(pos.size) * mark_prices[symbol]
        return gross
