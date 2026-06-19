import structlog
from typing import Dict, Any, List
from quantbot.data.book_manager import BookManager

logger = structlog.get_logger(__name__)

class MarketState:
    """
    Central repository for market data state.
    Provides thread-safe (or asyncio-safe) access to current prices, funding rates, etc.
    """
    def __init__(self, book_manager: BookManager, symbols: List[str]):
        self.book_manager = book_manager
        self.symbols = symbols
        
        self.mark_prices: Dict[str, float] = {sym: 0.0 for sym in symbols}
        self.funding_rates: Dict[str, float] = {sym: 0.0 for sym in symbols}
        self.open_interests: Dict[str, float] = {sym: 0.0 for sym in symbols}
        self.last_trades: Dict[str, Dict[str, Any]] = {sym: {} for sym in symbols}
        
    def update_mark_price(self, symbol: str, price: float, funding_rate: float = 0.0):
        self.mark_prices[symbol] = price
        if funding_rate != 0.0:
            self.funding_rates[symbol] = funding_rate
            
    def update_open_interest(self, symbol: str, oi: float):
        self.open_interests[symbol] = oi
        
    def update_last_trade(self, symbol: str, price: float, quantity: float, side: int, timestamp: int):
        self.last_trades[symbol] = {
            "price": price,
            "quantity": quantity,
            "side": side,
            "timestamp": timestamp
        }

    def get_midprice(self, symbol: str) -> float:
        book = self.book_manager.get_book(symbol)
        if book and book.is_valid():
            return book.get_midprice()
        # Fallback to mark price if book is invalid
        return self.mark_prices.get(symbol, 0.0)
        
    def get_mark_price(self, symbol: str) -> float:
        return self.mark_prices.get(symbol, 0.0)
