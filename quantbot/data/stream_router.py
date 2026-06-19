import structlog
from typing import Dict, Any, Callable, List
from quantbot.data.book_manager import BookManager
from quantbot.data.market_state import MarketState
from quantbot.core.events import TradeEvent, KlineEvent

logger = structlog.get_logger(__name__)

class StreamRouter:
    """
    Parses raw JSON from Binance WebSocket and routes events to the appropriate managers.
    """
    def __init__(self, book_manager: BookManager, market_state: MarketState):
        self.book_manager = book_manager
        self.market_state = market_state
        self.callbacks: Dict[str, List[Callable]] = {
            "trade": [],
            "kline": []
        }

    def register_callback(self, event_type: str, callback: Callable):
        if event_type in self.callbacks:
            self.callbacks[event_type].append(callback)

    def route_message(self, msg: Dict[str, Any]):
        # Handle combined stream format
        if "stream" in msg and "data" in msg:
            stream_name = msg["stream"]
            data = msg["data"]
            self._process_event(stream_name, data)
        else:
            # Single stream format or error/response
            self._process_event("unknown", msg)

    def _process_event(self, stream_name: str, data: Dict[str, Any]):
        event_type = data.get("e")
        if not event_type:
            return

        symbol = data.get("s")
        if not symbol:
            return

        try:
            if event_type == "depthUpdate":
                self.book_manager.on_depth_message(symbol, data)
            
            elif event_type == "trade" or event_type == "aggTrade":
                # Binance aggregate trade 'aggTrade' uses slightly different keys (p, q, m)
                price = float(data.get("p", 0.0))
                qty = float(data.get("q", 0.0))
                # m: Is the buyer the market maker?
                is_buyer_maker = data.get("m", False) 
                side = -1 if is_buyer_maker else 1
                ts = int(data.get("E", 0)) * 1000000 # to ns
                
                self.market_state.update_last_trade(symbol, price, qty, side, ts)
                
                trade_evt = TradeEvent(
                    symbol=symbol,
                    timestamp_ns=ts,
                    price=price,
                    quantity=qty,
                    side=side
                )
                for cb in self.callbacks["trade"]:
                    cb(trade_evt)
                    
            elif event_type == "kline":
                k = data.get("k", {})
                is_closed = k.get("x", False)
                if is_closed:
                    kline_evt = KlineEvent(
                        symbol=symbol,
                        timestamp_ns=int(k.get("T", 0)) * 1000000,
                        open=float(k.get("o", 0.0)),
                        high=float(k.get("h", 0.0)),
                        low=float(k.get("l", 0.0)),
                        close=float(k.get("c", 0.0)),
                        volume=float(k.get("v", 0.0)),
                        is_closed=is_closed
                    )
                    for cb in self.callbacks["kline"]:
                        cb(kline_evt)
                        
            elif event_type == "markPriceUpdate":
                price = float(data.get("p", 0.0))
                funding = float(data.get("r", 0.0))
                self.market_state.update_mark_price(symbol, price, funding)
                
        except Exception as e:
            logger.error("stream_router_error", event_type=event_type, error=str(e), exc_info=True)
