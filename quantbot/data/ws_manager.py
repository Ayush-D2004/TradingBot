import asyncio
import json
import aiohttp
import structlog
from typing import List, Callable, Dict, Any, Optional

logger = structlog.get_logger(__name__)

class BinanceWSManager:
    """
    Asynchronous WebSocket Manager for Binance USDT-M Futures.
    Handles connection, automatic reconnection, subscriptions, and dispatching.
    Supports both live and testnet environments.
    """
    
    LIVE_BASE_URL = "wss://fstream.binance.com/ws"
    LIVE_COMBINED_URL = "wss://fstream.binance.com/stream"
    TESTNET_BASE_URL = "wss://stream.binancefuture.com/ws"
    TESTNET_COMBINED_URL = "wss://stream.binancefuture.com/stream"

    def __init__(self, streams: List[str] = None, testnet: bool = False):
        self.streams = streams or []
        self.testnet = testnet
        self._callbacks: List[Callable[[Dict[str, Any]], None]] = []
        self._session: Optional[aiohttp.ClientSession] = None
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._running = False
        self._reconnect_delay = 1.0
        self._max_reconnect_delay = 60.0

    def register_callback(self, callback: Callable[[Dict[str, Any]], None]):
        """Registers a callback function to handle incoming parsed JSON messages."""
        self._callbacks.append(callback)

    async def connect(self):
        self._running = True
        self._session = aiohttp.ClientSession()
        
        while self._running:
            try:
                combined_url = self.TESTNET_COMBINED_URL if self.testnet else self.LIVE_COMBINED_URL
                base_url = self.TESTNET_BASE_URL if self.testnet else self.LIVE_BASE_URL
                
                if self.streams:
                    stream_params = "/".join(self.streams)
                    url = f"{combined_url}?streams={stream_params}"
                else:
                    url = base_url
                
                logger.info("ws_connecting", url=url)
                
                async with self._session.ws_connect(url, heartbeat=20.0) as ws:
                    self._ws = ws
                    self._reconnect_delay = 1.0  # Reset on successful connect
                    logger.info("ws_connected")
                    
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                data = json.loads(msg.data)
                                for cb in self._callbacks:
                                    if asyncio.iscoroutinefunction(cb):
                                        asyncio.create_task(cb(data))
                                    else:
                                        cb(data)
                            except json.JSONDecodeError:
                                logger.error("ws_json_decode_error", data=msg.data)
                            except Exception as e:
                                logger.error("ws_callback_error", error=str(e))
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            logger.warning("ws_closed_or_error", msg_type=msg.type)
                            break
                            
            except aiohttp.ClientError as e:
                logger.error("ws_connection_error", error=str(e))
            except Exception as e:
                logger.error("ws_unexpected_error", error=str(e))
                
            if self._running:
                logger.info("ws_reconnecting", delay=self._reconnect_delay)
                await asyncio.sleep(self._reconnect_delay)
                self._reconnect_delay = min(self._reconnect_delay * 2, self._max_reconnect_delay)

    async def subscribe(self, streams: List[str]):
        """Dynamically subscribes to additional streams."""
        if not self._ws or self._ws.closed:
            self.streams.extend(streams)
            self.streams = list(set(self.streams))
            return
            
        req = {
            "method": "SUBSCRIBE",
            "params": streams,
            "id": 1
        }
        await self._ws.send_json(req)
        self.streams.extend(streams)
        self.streams = list(set(self.streams))

    async def unsubscribe(self, streams: List[str]):
        """Dynamically unsubscribes from streams."""
        if not self._ws or self._ws.closed:
            self.streams = [s for s in self.streams if s not in streams]
            return
            
        req = {
            "method": "UNSUBSCRIBE",
            "params": streams,
            "id": 2
        }
        await self._ws.send_json(req)
        self.streams = [s for s in self.streams if s not in streams]

    async def close(self):
        """Cleanly shuts down the websocket connection."""
        self._running = False
        if self._ws and not self._ws.closed:
            await self._ws.close()
        if self._session and not self._session.closed:
            await self._session.close()
        logger.info("ws_closed")


class BinanceUserDataWSManager:
    """
    Asynchronous User Data Stream Manager for Binance USDT-M Futures.
    Creates and keeps alive the listenKey, connects to the private WebSocket stream,
    and dispatches ORDER_TRADE_UPDATE fill confirmations to registered callbacks.
    """
    def __init__(self, rest_client, testnet: bool = False):
        self.rest_client = rest_client
        self.testnet = testnet
        self._callbacks: List[Callable[[Dict[str, Any]], None]] = []
        self._session: Optional[aiohttp.ClientSession] = None
        self._ws: Optional[aiohttp.ClientWebSocketResponse] = None
        self._running = False
        self._listen_key = ""
        self._keepalive_task: Optional[asyncio.Task] = None
        self._reconnect_delay = 1.0
        self._max_reconnect_delay = 60.0

    def register_callback(self, callback: Callable[[Dict[str, Any]], None]):
        """Registers a callback function to handle user data events."""
        self._callbacks.append(callback)

    async def _keepalive_loop(self):
        """Periodically extends the lifetime of the listenKey (every 30 minutes)."""
        while self._running:
            try:
                await asyncio.sleep(1800)  # 30 minutes
                if self._listen_key:
                    logger.info("user_data_stream_keepalive_ping")
                    await self.rest_client.keepalive_listen_key()
            except asyncio.CancelledError:
                break
            except Exception as e:
                logger.error("user_data_stream_keepalive_error", error=str(e))

    async def connect(self):
        self._running = True
        self._session = aiohttp.ClientSession()
        
        # Start keepalive loop in the background
        self._keepalive_task = asyncio.create_task(self._keepalive_loop())
        
        while self._running:
            try:
                # 1. Fetch listenKey
                logger.info("fetching_user_data_listen_key")
                self._listen_key = await self.rest_client.get_listen_key()
                if not self._listen_key:
                    logger.error("failed_to_retrieve_listen_key")
                    await asyncio.sleep(5)
                    continue
                
                # 2. Build connection URL
                base_url = (
                    "wss://stream.binancefuture.com/ws"
                    if self.testnet
                    else "wss://fstream.binance.com/ws"
                )
                url = f"{base_url}/{self._listen_key}"
                
                logger.info("user_data_stream_connecting", url=url)
                
                async with self._session.ws_connect(url, heartbeat=20.0) as ws:
                    self._ws = ws
                    self._reconnect_delay = 1.0  # Reset
                    logger.info("user_data_stream_connected")
                    
                    async for msg in ws:
                        if msg.type == aiohttp.WSMsgType.TEXT:
                            try:
                                data = json.loads(msg.data)
                                # Dispatch
                                for cb in self._callbacks:
                                    if asyncio.iscoroutinefunction(cb):
                                        asyncio.create_task(cb(data))
                                    else:
                                        cb(data)
                            except json.JSONDecodeError:
                                logger.error("user_data_stream_json_decode_error", data=msg.data)
                            except Exception as e:
                                logger.error("user_data_stream_callback_error", error=str(e))
                        elif msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                            logger.warning("user_data_stream_closed_or_error", msg_type=msg.type)
                            break
                            
            except aiohttp.ClientError as e:
                logger.error("user_data_stream_connection_error", error=str(e))
            except Exception as e:
                logger.error("user_data_stream_unexpected_error", error=str(e))
                
            if self._running:
                logger.info("user_data_stream_reconnecting", delay=self._reconnect_delay)
                await asyncio.sleep(self._reconnect_delay)
                self._reconnect_delay = min(self._reconnect_delay * 2, self._max_reconnect_delay)

    async def close(self):
        self._running = False
        if self._keepalive_task and not self._keepalive_task.done():
            self._keepalive_task.cancel()
            try:
                await self._keepalive_task
            except asyncio.CancelledError:
                pass
                
        if self._ws and not self._ws.closed:
            await self._ws.close()
            
        if self._listen_key:
            try:
                await self.rest_client.close_listen_key()
            except Exception as e:
                logger.error("user_data_stream_close_listen_key_error", error=str(e))
                
        if self._session and not self._session.closed:
            await self._session.close()
            
        logger.info("user_data_stream_closed")
