import pytest
import asyncio
from unittest.mock import AsyncMock, MagicMock
from aioresponses import aioresponses
from quantbot.data.rest_client import BinanceRestClient
from quantbot.data.ws_manager import BinanceWSManager
from quantbot.data.book_manager import BookManager
from quantbot.data.market_state import MarketState
from quantbot.data.stream_router import StreamRouter
import json

@pytest.fixture
def rest_client():
    return BinanceRestClient(api_key="test_key", api_secret="test_secret")

@pytest.mark.asyncio
async def test_rest_client_signing(rest_client):
    with aioresponses() as m:
        m.get('https://fapi.binance.com/fapi/v1/time', payload={'serverTime': 123456789}, repeat=True)
        m.post('https://fapi.binance.com/fapi/v1/order?quantity=1.0&recvWindow=5000&side=BUY&signature=mock_sig&symbol=BTCUSDT&timestamp=123456789&type=MARKET', payload={'orderId': 123}, repeat=True)
        # We mock the generate signature to easily predict the url
        rest_client._generate_signature = MagicMock(return_value="mock_sig")
        
        # Override time to predict timestamp
        import time
        original_time = time.time
        original_time_ns = time.time_ns
        time.time = MagicMock(return_value=123456.789)
        time.time_ns = MagicMock(return_value=123456789000000)
        
        try:
            res = await rest_client.place_order(symbol="BTCUSDT", side="BUY", type="MARKET", quantity=1.0)
            assert res['orderId'] == 123
        finally:
            time.time = original_time
            time.time_ns = original_time_ns
            await rest_client.close()

@pytest.mark.asyncio
async def test_stream_router_and_market_state():
    mock_book_mgr = AsyncMock()
    state = MarketState(mock_book_mgr, ["BTCUSDT"])
    router = StreamRouter(mock_book_mgr, state)
    
    trade_msgs = []
    router.register_callback("trade", lambda e: trade_msgs.append(e))
    
    # Simulate a trade message
    router.route_message({
        "stream": "btcusdt@aggTrade",
        "data": {
            "e": "aggTrade",
            "s": "BTCUSDT",
            "p": "60000.50",
            "q": "1.5",
            "m": True,  # buyer is maker -> sell trade
            "E": 1600000000
        }
    })
    
    assert len(trade_msgs) == 1
    assert trade_msgs[0].price == 60000.50
    assert trade_msgs[0].side == -1
    
    # Simulate a mark price update
    router.route_message({
        "stream": "btcusdt@markPrice",
        "data": {
            "e": "markPriceUpdate",
            "s": "BTCUSDT",
            "p": "60001.00",
            "r": "0.0001"
        }
    })
    
    assert state.get_mark_price("BTCUSDT") == 60001.00
    assert state.funding_rates["BTCUSDT"] == 0.0001

@pytest.mark.asyncio
async def test_book_manager(rest_client):
    mgr = BookManager(rest_client, ["BTCUSDT"])
    
    with aioresponses() as m:
        m.get('https://fapi.binance.com/fapi/v1/depth?limit=1000&symbol=BTCUSDT', payload={
            "lastUpdateId": 100,
            "bids": [["59900.0", "1.0"]],
            "asks": [["60100.0", "1.0"]]
        })
        
        # Manually trigger sync and wait
        sync_task = asyncio.create_task(mgr._sync_book("BTCUSDT"))
        await sync_task
        
        assert mgr._is_synced["BTCUSDT"] is True
        
        book = mgr.get_book("BTCUSDT")
        assert book.is_valid()
        assert book.get_midprice() == 60000.0
        
        # Test delta application
        mgr.on_depth_message("BTCUSDT", {
            "e": "depthUpdate",
            "s": "BTCUSDT",
            "U": 101,
            "u": 105,
            "pu": 100,
            "b": [["59950.0", "2.0"]],
            "a": []
        })
        
        assert book.get_bid(0) == 59950.0
        
    await rest_client.close()


@pytest.mark.asyncio
async def test_user_data_ws_manager():
    import aiohttp
    from quantbot.data.ws_manager import BinanceUserDataWSManager
    
    mock_rest = AsyncMock()
    mock_rest.get_listen_key.return_value = "mocked_listen_key"
    mock_rest.keepalive_listen_key = AsyncMock()
    mock_rest.close_listen_key = AsyncMock()
    
    mock_msg = MagicMock()
    mock_msg.type = aiohttp.WSMsgType.TEXT
    mock_msg.data = json.dumps({
        "e": "ORDER_TRADE_UPDATE",
        "o": {
            "s": "BTCUSDT",
            "X": "FILLED",
            "i": 123456
        }
    })
    
    class MockWS:
        def __init__(self, msg):
            self.msg = msg
            self.closed = False
        async def __aenter__(self):
            return self
        async def __aexit__(self, exc_type, exc_val, exc_tb):
            pass
        def __aiter__(self):
            return self
        async def __anext__(self):
            if self.msg is None:
                raise StopAsyncIteration
            m = self.msg
            self.msg = None
            return m
        async def close(self):
            self.closed = True
            
    mock_ws = MockWS(mock_msg)
    
    mock_session = MagicMock()
    mock_session.ws_connect.return_value = mock_ws
    
    original_client_session = aiohttp.ClientSession
    aiohttp.ClientSession = MagicMock(return_value=mock_session)
    
    original_sleep = asyncio.sleep
    async def mock_sleep(delay):
        await original_sleep(0.001)
    asyncio.sleep = mock_sleep
    
    try:
        mgr = BinanceUserDataWSManager(mock_rest, testnet=True)
        
        events = []
        def handle_event(e):
            events.append(e)
            mgr._running = False  # Exit loop immediately!
            
        mgr.register_callback(handle_event)
        
        task = asyncio.create_task(mgr.connect())
        await original_sleep(0.1)  # Let context switch
        
        try:
            await asyncio.wait_for(task, timeout=1.0)
        except asyncio.TimeoutError:
            mgr._running = False
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            
        assert mock_rest.get_listen_key.called
        assert len(events) == 1
        assert events[0]["e"] == "ORDER_TRADE_UPDATE"
        assert events[0]["o"]["i"] == 123456
        
    finally:
        aiohttp.ClientSession = original_client_session
        asyncio.sleep = original_sleep

