import time
import hmac
import hashlib
import asyncio
import json
from typing import Dict, Any, Optional, List, Tuple
import aiohttp
import structlog
from urllib.parse import urlencode
from quantbot.core.exceptions import RateLimitError, BannedError, PermanentError, TransientError

logger = structlog.get_logger(__name__)

BINANCE_LIVE_URL = "https://fapi.binance.com"
BINANCE_TESTNET_URL = "https://testnet.binancefuture.com"

class TokenBucketRateLimiter:
    def __init__(self, max_weight: int = 1800, max_orders_10s: int = 250):
        self.max_weight = max_weight
        self.max_orders_10s = max_orders_10s
        self.used_weight = 0
        self.order_count_10s = 0
        
        self.last_weight_sync = time.monotonic()
        self.last_order_sync = time.monotonic()
        
        self._lock = asyncio.Lock()

    async def consume(self, weight: int = 1, is_order: bool = False):
        async with self._lock:
            # Simple simulation of bucket draining if we haven't synced
            now = time.monotonic()
            if now - self.last_weight_sync > 60:
                self.used_weight = 0
                self.last_weight_sync = now
            if now - self.last_order_sync > 10:
                self.order_count_10s = 0
                self.last_order_sync = now
                
            if self.used_weight + weight >= self.max_weight:
                sleep_time = 60.0 - (now - self.last_weight_sync)
                if sleep_time > 0:
                    logger.warning("rate_limiter_weight_limit", weight=self.used_weight, sleep=sleep_time)
                    await asyncio.sleep(sleep_time)
                    self.used_weight = 0
                    self.last_weight_sync = time.monotonic()

            if is_order and self.order_count_10s + 1 >= self.max_orders_10s:
                sleep_time = 10.0 - (now - self.last_order_sync)
                if sleep_time > 0:
                    logger.warning("rate_limiter_order_limit", count=self.order_count_10s, sleep=sleep_time)
                    await asyncio.sleep(sleep_time)
                    self.order_count_10s = 0
                    self.last_order_sync = time.monotonic()
                    
            self.used_weight += weight
            if is_order:
                self.order_count_10s += 1

    def sync_from_headers(self, headers):
        now = time.monotonic()
        weight_1m = headers.get('X-MBX-USED-WEIGHT-1M')
        if weight_1m is not None:
            self.used_weight = int(weight_1m)
            self.last_weight_sync = now
            
        order_10s = headers.get('X-MBX-ORDER-COUNT-10S')
        if order_10s is not None:
            self.order_count_10s = int(order_10s)
            self.last_order_sync = now


class ClockSynchronizer:
    def __init__(self):
        self.clock_offset_ms = 0
        self.last_sync = 0.0

    async def sync(self, session: aiohttp.ClientSession, base_url: str):
        url = f"{base_url}/fapi/v1/time"
        samples = []
        for _ in range(5):
            start = time.time_ns()
            async with session.get(url) as resp:
                data = await resp.json()
            end = time.time_ns()
            
            rtt_ms = (end - start) / 1e6
            server_time = data["serverTime"]
            local_time = start / 1e6 + rtt_ms / 2.0
            samples.append(server_time - local_time)
            
        samples.sort()
        median_offset = samples[len(samples) // 2]
        self.clock_offset_ms = int(median_offset)
        self.last_sync = time.monotonic()
        
        if abs(self.clock_offset_ms) > 3000:
            logger.error("clock_sync_offset_extreme", offset_ms=self.clock_offset_ms)
        elif abs(self.clock_offset_ms) > 1000:
            logger.warning("clock_sync_offset_high", offset_ms=self.clock_offset_ms)
        else:
            logger.info("clock_synced", offset_ms=self.clock_offset_ms)
            
    def get_timestamp(self) -> int:
        return int(time.time() * 1000) + self.clock_offset_ms
        
    def needs_sync(self) -> bool:
        return (time.monotonic() - self.last_sync) > 1800


class BinanceRestClient:
    def __init__(self, api_key: str, api_secret: str, testnet: bool = False, session: Optional[aiohttp.ClientSession] = None):
        self.api_key = api_key
        self.api_secret = api_secret.encode('utf-8')
        self.base_url = BINANCE_TESTNET_URL if testnet else BINANCE_LIVE_URL
        self.testnet = testnet
        self._session = session
        self._owns_session = False
        self.rate_limiter = TokenBucketRateLimiter()
        self.clock = ClockSynchronizer()

    async def get_session(self) -> aiohttp.ClientSession:
        if self._session is None or self._session.closed:
            self._session = aiohttp.ClientSession()
            self._owns_session = True
        return self._session

    async def close(self):
        if self._owns_session and self._session and not self._session.closed:
            await self._session.close()

    def _generate_signature(self, query_string: str) -> str:
        return hmac.HMAC(
            self.api_secret,
            query_string.encode('utf-8'),
            hashlib.sha256
        ).hexdigest()
        
    async def _handle_response(self, response: aiohttp.ClientResponse, method: str, endpoint: str):
        self.rate_limiter.sync_from_headers(response.headers)
        
        if response.status == 429:
            retry_after = int(response.headers.get('Retry-After', '60'))
            logger.warning("api_rate_limited", endpoint=endpoint, retry_after=retry_after)
            raise RateLimitError(retry_after=retry_after)
            
        if response.status == 418:
            logger.error("api_banned", endpoint=endpoint)
            raise BannedError("IP banned by Binance")
            
        try:
            data = await response.json()
        except Exception:
            data = await response.text()
            
        if response.status >= 500:
            raise TransientError(f"Server error {response.status}")
            
        if response.status >= 400:
            if isinstance(data, dict):
                code = data.get("code", 0)
                msg = data.get("msg", "")
                if code == -1003:
                    raise RateLimitError(retry_after=60)
                if code == -1008:
                    raise TransientError(f"Server overloaded (-1008)")
                raise PermanentError(f"API Error {code}: {msg}", code=code)
            raise PermanentError(f"HTTP Error {response.status}: {data}", code=response.status)
            
        return data

    async def request(self, method: str, endpoint: str, params: Optional[Dict[str, Any]] = None, signed: bool = False) -> Any:
        session = await self.get_session()
        
        if signed and self.clock.needs_sync():
            await self.clock.sync(session, self.base_url)
            
        params = params or {}
        headers = {}
        if self.api_key:
            headers['X-MBX-APIKEY'] = self.api_key

        weight = 1
        if "/depth" in endpoint:
            limit = params.get("limit", 100)
            if limit > 500: weight = 5
            elif limit > 100: weight = 2
        elif "/klines" in endpoint:
            limit = params.get("limit", 500)
            if limit > 500: weight = 5
            elif limit > 100: weight = 2
        elif "/positionRisk" in endpoint:
            weight = 5

        is_order = "/order" in endpoint and method in ("POST", "DELETE")
        await self.rate_limiter.consume(weight, is_order=is_order)

        if signed:
            params['timestamp'] = self.clock.get_timestamp()
            params.setdefault('recvWindow', 5000)
            params = {k: v for k, v in params.items() if v is not None}
            
            # Binance requires sorting parameters or at least standard url encoding
            query_string = urlencode(params)
            signature = self._generate_signature(query_string)
            params['signature'] = signature

        url = f"{self.base_url}{endpoint}"
        
        max_retries = 3
        attempt = 0
        while attempt < max_retries:
            try:
                async with session.request(method, url, params=params, headers=headers) as response:
                    return await self._handle_response(response, method, endpoint)
            except RateLimitError as e:
                await asyncio.sleep(e.retry_after)
                # DO NOT increment attempt for rate limits, we just wait
            except TransientError as e:
                attempt += 1
                if attempt >= max_retries:
                    raise
                backoff = min(2**attempt * 0.5, 30.0)
                await asyncio.sleep(backoff)
            except aiohttp.ClientError as e:
                attempt += 1
                if attempt >= max_retries:
                    raise TransientError(f"Network error: {str(e)}")
                backoff = min(2**attempt * 0.5, 30.0)
                await asyncio.sleep(backoff)

    # --- Market Data Endpoints (Public) ---
    async def get_exchange_info(self) -> Dict[str, Any]:
        return await self.request("GET", "/fapi/v1/exchangeInfo")

    async def get_order_book(self, symbol: str, limit: int = 1000) -> Dict[str, Any]:
        return await self.request("GET", "/fapi/v1/depth", params={"symbol": symbol, "limit": limit})

    async def get_klines(self, symbol: str, interval: str, limit: int = 500) -> list:
        return await self.request("GET", "/fapi/v1/klines", params={"symbol": symbol, "interval": interval, "limit": limit})

    async def get_premium_index(self, symbol: str) -> Dict[str, Any]:
        return await self.request("GET", "/fapi/v1/premiumIndex", params={"symbol": symbol})

    async def get_funding_rate_history(self, symbol: str, limit: int = 100) -> list:
        return await self.request("GET", "/fapi/v1/fundingRate", params={"symbol": symbol, "limit": limit})
        
    async def get_open_interest(self, symbol: str) -> Dict[str, Any]:
        return await self.request("GET", "/fapi/v1/openInterest", params={"symbol": symbol})

    # --- Account & Trading Endpoints (Signed) ---
    async def get_listen_key(self) -> str:
        res = await self.request("POST", "/fapi/v1/listenKey")
        return res.get("listenKey", "")
        
    async def keepalive_listen_key(self) -> None:
        await self.request("PUT", "/fapi/v1/listenKey")
        
    async def close_listen_key(self) -> None:
        await self.request("DELETE", "/fapi/v1/listenKey")

    async def get_account_info(self) -> Dict[str, Any]:
        return await self.request("GET", "/fapi/v2/account", signed=True)

    async def get_position_risk(self, symbol: Optional[str] = None) -> List[Dict[str, Any]]:
        params = {}
        if symbol:
            params["symbol"] = symbol
        return await self.request("GET", "/fapi/v2/positionRisk", params=params, signed=True)

    async def place_order(self, symbol: str, side: str, type: str, quantity: float, price: Optional[float] = None, positionSide: Optional[str] = None, **kwargs) -> Dict[str, Any]:
        params = {
            "symbol": symbol,
            "side": side,
            "type": type,
            "quantity": quantity
        }
        if price is not None:
            params["price"] = price
        if positionSide is not None:
            params["positionSide"] = positionSide
            
        params.update(kwargs)
        return await self.request("POST", "/fapi/v1/order", params=params, signed=True)

    async def cancel_order(self, symbol: str, order_id: int) -> Dict[str, Any]:
        return await self.request("DELETE", "/fapi/v1/order", params={"symbol": symbol, "orderId": order_id}, signed=True)
        
    async def cancel_all_orders(self, symbol: str) -> Dict[str, Any]:
        return await self.request("DELETE", "/fapi/v1/allOpenOrders", params={"symbol": symbol}, signed=True)
