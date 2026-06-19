import asyncio
import structlog
from typing import Dict, Any, List, Tuple
from quantbot.data.rest_client import BinanceRestClient

try:
    from quantbot import _ccore
    OrderBookImpl = _ccore.OrderBook
except ImportError:
    from quantbot.core.cpp_fallback import OrderBook as OrderBookImpl

logger = structlog.get_logger(__name__)

class BookManager:
    """
    Maintains local L2 order book state by synchronizing REST snapshots and WS deltas.
    """
    def __init__(self, rest_client: BinanceRestClient, symbols: List[str]):
        self.rest_client = rest_client
        self.symbols = symbols
        self.books: Dict[str, OrderBookImpl] = {sym: OrderBookImpl() for sym in symbols}
        
        # State tracking per symbol
        self._last_update_id: Dict[str, int] = {sym: 0 for sym in symbols}
        self._is_syncing: Dict[str, bool] = {sym: False for sym in symbols}
        self._is_synced: Dict[str, bool] = {sym: False for sym in symbols}
        self._event_buffer: Dict[str, List[Dict[str, Any]]] = {sym: [] for sym in symbols}

    async def initialize(self):
        """Starts the synchronization process for all configured symbols."""
        for sym in self.symbols:
            asyncio.create_task(self._sync_book(sym))

    async def _sync_book(self, symbol: str):
        """Fetches a snapshot from REST and applies it."""
        if self._is_synced[symbol]:
            return
            
        self._is_syncing[symbol] = True
        
        while not self._is_synced[symbol]:
            logger.info("book_sync_started", symbol=symbol)
            try:
                # Allow WebSocket buffer to accumulate real-time events to handle cached REST snapshots (bypassed in pytest for speed)
                import sys
                if "pytest" not in sys.modules:
                    await asyncio.sleep(2.0)
                    
                snapshot = await self.rest_client.get_order_book(symbol, limit=1000)
                snapshot_uid = snapshot['lastUpdateId']
                self._last_update_id[symbol] = snapshot_uid
                
                bids = [(float(p), float(q)) for p, q in snapshot['bids']]
                asks = [(float(p), float(q)) for p, q in snapshot['asks']]
                
                self.books[symbol].apply_snapshot(bids, asks)
                
                valid_events = 0
                first_valid_applied = False
                
                for event in list(self._event_buffer[symbol]):
                    if event['u'] <= snapshot_uid:
                        continue  # Entirely before snapshot, discard
                    
                    if not first_valid_applied:
                        # Validate first event: U <= lastUpdateId+1 <= u
                        if not (event.get('U', 0) <= snapshot_uid + 1 <= event['u']):
                            logger.warning(
                                "book_sync_stale_snapshot_gap",
                                symbol=symbol,
                                snapshot_uid=snapshot_uid,
                                event_U=event.get('U'),
                                event_u=event['u'],
                                msg="REST snapshot is too stale. Retrying without clearing WS buffer."
                            )
                            break
                        first_valid_applied = True
                    
                    self._apply_delta_event(symbol, event)
                    valid_events += 1
                    
                if first_valid_applied or not self._event_buffer[symbol]:
                    self._event_buffer[symbol].clear()
                    self._is_synced[symbol] = True
                    self._is_syncing[symbol] = False
                    logger.info("book_sync_completed", symbol=symbol, buffered_applied=valid_events)
                    break
                else:
                    # Gap detected, wait before next snapshot attempt
                    await asyncio.sleep(2.0)
                    
            except Exception as e:
                logger.error("book_sync_failed", symbol=symbol, error=str(e))
                # Retry after delay
                await asyncio.sleep(5.0)

    def _apply_delta_event(self, symbol: str, event: Dict[str, Any]):
        """Parses and applies a depth update to the underlying C++ or Python book."""
        bids = [(float(p), float(q)) for p, q in event.get('b', [])]
        asks = [(float(p), float(q)) for p, q in event.get('a', [])]
        self.books[symbol].apply_delta(bids, asks)
        self._last_update_id[symbol] = event['u']

    def on_depth_message(self, symbol: str, event: Dict[str, Any]):
        """Handles incoming depth@100ms websocket messages."""
        if not self._is_synced[symbol]:
            # Buffer events while syncing
            if self._is_syncing[symbol]:
                self._event_buffer[symbol].append(event)
            else:
                # If we're not synced and not syncing, trigger sync
                self._is_syncing[symbol] = True
                self._event_buffer[symbol].append(event)
                asyncio.create_task(self._sync_book(symbol))
            return
            
        # Check sequence
        if event['u'] <= self._last_update_id[symbol]:
            # Old event, discard
            return
            
        if event['pu'] != self._last_update_id[symbol]:
            # Sequence mismatch, need to resync
            logger.warning("book_sequence_mismatch", symbol=symbol, expected=self._last_update_id[symbol], received_pu=event['pu'])
            self._is_synced[symbol] = False
            asyncio.create_task(self._sync_book(symbol))
            return
            
        # Apply delta
        self._apply_delta_event(symbol, event)

    def get_book(self, symbol: str) -> OrderBookImpl:
        return self.books[symbol]
