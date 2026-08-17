import asyncio
import math
import time
import concurrent.futures
import duckdb
import numpy as np
import pandas as pd
import aiohttp
import structlog
from typing import Iterator, Dict, Any

logger = structlog.get_logger(__name__)

BINANCE_LIVE_URL    = "https://fapi.binance.com"
BINANCE_TESTNET_URL = "https://testnet.binancefuture.com"

def _run_async(coro):
    """Run an async coroutine safely regardless of whether a loop is already running."""
    def _target():
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()
    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as ex:
        future = ex.submit(_target)
        return future.result(timeout=1800)

async def _fetch_klines(symbol: str, interval: str, limit: int, base_url: str, start_time: int = None, end_time: int = None) -> list:
    url = f"{base_url}/fapi/v1/klines"
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    if start_time: params["startTime"] = start_time
    if end_time: params["endTime"] = end_time
    async with aiohttp.ClientSession() as session:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            resp.raise_for_status()
            return await resp.json()

async def _fetch_funding_rate_history(symbol: str, limit: int, base_url: str) -> list:
    url = f"{base_url}/fapi/v1/fundingRate"
    params = {"symbol": symbol, "limit": limit}
    async with aiohttp.ClientSession() as session:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            resp.raise_for_status()
            return await resp.json()

async def _fetch_open_interest_history(symbol: str, period: str, limit: int, base_url: str) -> list:
    url = f"{base_url}/futures/data/openInterestHist"
    params = {"symbol": symbol, "period": period, "limit": limit}
    async with aiohttp.ClientSession() as session:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            if resp.status != 200:
                return []
            return await resp.json()

# ---------------------------------------------------------------------------
# Feature derivation from raw OHLCV
# ---------------------------------------------------------------------------

def _compute_features_from_ohlcv(df: pd.DataFrame) -> pd.DataFrame:
    """
    Given a raw OHLCV DataFrame with columns:
        timestamp_ms, open, high, low, close, volume
    Compute all feature columns expected by the signal engine.
    """
    closes = df["close"].values
    highs  = df["high"].values
    lows   = df["low"].values
    n = len(closes)

    # Log returns
    log_ret = np.zeros(n)
    log_ret[1:] = np.log(closes[1:] / np.where(closes[:-1] > 0, closes[:-1], 1))

    # --- Realized volatility (annualized, 1-min bars) ---
    ann = 525600.0  # minutes in a year
    rv_1h  = np.full(n, np.nan)
    rv_4h  = np.full(n, np.nan)
    for i in range(60, n):
        rv_1h[i]  = math.sqrt(np.sum(log_ret[i-60:i]**2) * ann / 60)
    for i in range(240, n):
        rv_4h[i]  = math.sqrt(np.sum(log_ret[i-240:i]**2) * ann / 240)

    # --- Vol ratio (rv_1h / 480-bar EMA of rv_1h) ---
    vol_ratio = np.full(n, 1.0)
    alpha = 2.0 / 481.0
    ema = np.nan
    for i in range(n):
        if not math.isnan(rv_1h[i]):
            if math.isnan(ema):
                ema = rv_1h[i]
            else:
                ema = (rv_1h[i] - ema) * alpha + ema
            if not math.isnan(ema) and ema > 0:
                vol_ratio[i] = rv_1h[i] / ema

    # --- Hurst exponent (120-bar rolling, R/S) ---
    hurst = np.full(n, np.nan)
    for i in range(120, n):
        window = closes[i-120:i]
        lr = np.log(window[1:] / np.where(window[:-1] > 0, window[:-1], 1))
        m = lr.mean()
        y = lr - m
        z = np.cumsum(y)
        R = z.max() - z.min()
        S = lr.std()
        if S > 0 and (len(lr)/2) > 1:
            hurst[i] = math.log(R / S) / math.log(len(lr) / 2)

    # --- ADX (14-period) ---
    adx_14 = np.full(n, np.nan)
    period = 14
    if n >= period * 2:
        tr   = np.maximum(highs[1:] - lows[1:],
               np.maximum(np.abs(highs[1:] - closes[:-1]),
                          np.abs(lows[1:]  - closes[:-1])))
        up   = highs[1:] - highs[:-1]
        dn   = lows[:-1] - lows[1:]
        pdm  = np.where((up > dn) & (up > 0), up, 0.0)
        ndm  = np.where((dn > up) & (dn > 0), dn, 0.0)

        atr_val   = np.mean(tr[:period])
        s_pdm     = np.mean(pdm[:period])
        s_ndm     = np.mean(ndm[:period])
        dx_vals   = []
        for k in range(period, len(tr)):
            atr_val = (atr_val * (period - 1) + tr[k])   / period
            s_pdm   = (s_pdm   * (period - 1) + pdm[k])  / period
            s_ndm   = (s_ndm   * (period - 1) + ndm[k])  / period
            if atr_val > 0:
                pdi = 100 * s_pdm / atr_val
                ndi = 100 * s_ndm / atr_val
                di_sum = pdi + ndi
                dx_vals.append(100 * abs(pdi - ndi) / di_sum if di_sum > 0 else 0.0)
            else:
                dx_vals.append(0.0)
        if len(dx_vals) >= period:
            adx_v = np.mean(dx_vals[:period])
            for k in range(period, len(dx_vals)):
                adx_v = (adx_v * (period - 1) + dx_vals[k]) / period
            # Align: tr starts at index 1, dx_vals starts at index period+1 relative to tr
            start_idx = 1 + period + period  # in original array terms
            if start_idx < n:
                adx_14[start_idx:] = adx_v  # simplified: use last computed ADX

    # --- Momentum Z-scores ---
    mom_z_1h  = np.full(n, np.nan)
    mom_z_4h  = np.full(n, np.nan)
    mom_z_24h = np.full(n, np.nan)
    for i in range(61, n):
        if not math.isnan(rv_1h[i]) and rv_1h[i] > 0:
            mom_z_1h[i] = math.log(closes[i] / closes[i-60]) / rv_1h[i]
    for i in range(241, n):
        if not math.isnan(rv_4h[i]) and rv_4h[i] > 0:
            mom_z_4h[i] = math.log(closes[i] / closes[i-240]) / rv_4h[i]
    for i in range(1441, n):
        if not math.isnan(rv_4h[i]) and rv_4h[i] > 0:
            mom_z_24h[i] = math.log(closes[i] / closes[i-1440]) / (rv_4h[i] * math.sqrt(6.0))

    # --- OFI proxy from volume imbalance (no tick data in klines) ---
    # Use candle body direction as a proxy: green candle => buy pressure
    body = closes - df["open"].values
    ofi = np.where(body > 0, 1.0, np.where(body < 0, -1.0, 0.0))
    # Smooth over 1m and 5m
    ofi_1m = pd.Series(ofi).rolling(1).mean().values
    ofi_5m = pd.Series(ofi).rolling(5).mean().values

    # --- Spread proxy (assume 1 tick = 0.1 USDT on BTC perp) ---
    spread_bps = (0.1 / closes) * 10_000

    # --- Assemble result ---
    out = df.copy()
    out["timestamp_ns"]        = (df["timestamp_ms"].values * 1_000_000).astype(np.uint64)
    out["rv_1h"]               = rv_1h
    out["rv_4h"]               = rv_4h
    out["vol_ratio"]           = vol_ratio
    out["ofi_1m"]              = ofi_1m
    out["ofi_5m"]              = ofi_5m
    out["queue_imbalance"]     = ofi_1m          # proxy
    out["microprice"]          = closes
    out["spread_bps"]          = spread_bps
    out["hurst"]               = hurst
    out["adx_14"]              = adx_14
    out["mom_z_1h"]            = mom_z_1h
    out["mom_z_4h"]            = mom_z_4h
    out["mom_z_24h"]           = mom_z_24h
    out["funding_rate"]        = 0.0             # filled below if available
    out["funding_z"]           = 0.0
    out["liquidation_rate_5m"] = 0.0
    out["spread_percentile"]   = 0.5
    out["next_funding_time_ms"]= 0
    return out


# ---------------------------------------------------------------------------
# HistoricalDataLoader
# ---------------------------------------------------------------------------

class HistoricalDataLoader:
    """
    Fetches real 1-minute OHLCV data from Binance Futures public API endpoints
    and derives all feature columns required by the signal engine.

    Every call fetches fresh live market data — no stale caches.
    DuckDB is used as an in-memory session store for vectorized querying.
    Raises RuntimeError if the Binance API is unreachable.
    """

    def __init__(self, testnet: bool = True):
        self.conn     = duckdb.connect(database=":memory:")
        self.testnet  = testnet
        self.base_url = BINANCE_TESTNET_URL if testnet else BINANCE_LIVE_URL
        logger.info("historical_data_loader_initialized",
                    source="binance_testnet" if testnet else "binance_live")
        self._ensure_table()

    # ------------------------------------------------------------------
    def _ensure_table(self):
        self.conn.execute("""
            CREATE TABLE IF NOT EXISTS features (
                symbol              VARCHAR,
                timestamp_ns        UBIGINT,
                open                DOUBLE,
                high                DOUBLE,
                low                 DOUBLE,
                close               DOUBLE,
                volume              DOUBLE,
                rv_1h               DOUBLE,
                rv_4h               DOUBLE,
                vol_ratio           DOUBLE,
                ofi_1m              DOUBLE,
                ofi_5m              DOUBLE,
                queue_imbalance     DOUBLE,
                microprice          DOUBLE,
                spread_bps          DOUBLE,
                hurst               DOUBLE,
                adx_14              DOUBLE,
                mom_z_1h            DOUBLE,
                mom_z_4h            DOUBLE,
                mom_z_24h           DOUBLE,
                funding_rate        DOUBLE,
                funding_z           DOUBLE,
                liquidation_rate_5m DOUBLE,
                spread_percentile   DOUBLE,
                next_funding_time_ms UBIGINT,
                PRIMARY KEY (symbol, timestamp_ns)
            )
        """)



    # ------------------------------------------------------------------
    def _fetch_and_cache(self, symbol: str, start_time: int, end_time: int):
        logger.info("fetching_real_klines_from_binance_paginated",
                    symbol=symbol, start=start_time, end=end_time,
                    endpoint=self.base_url)
        
        async def fetch_all_klines():
            tasks = []
            curr_start = start_time
            while curr_start < end_time:
                curr_end = min(curr_start + 1500 * 60 * 1000 - 1, end_time)
                tasks.append(_fetch_klines(symbol, "1m", 1500, self.base_url, curr_start, curr_end))
                curr_start = curr_end + 1
            
            # Fetch all concurrently
            results = await asyncio.gather(*tasks, return_exceptions=True)
            
            all_klines = []
            for res in results:
                if isinstance(res, Exception):
                    logger.error("Error fetching chunk", error=str(res))
                    continue
                if res:
                    all_klines.extend(res)
            
            # Sort by open_time (index 0) to ensure order
            all_klines.sort(key=lambda x: x[0])
            return all_klines

        try:
            raw = _run_async(fetch_all_klines())
        except Exception as e:
            raise RuntimeError(
                f"Binance API unreachable for {symbol}. Cannot fetch historical data. "
                f"Check internet connection or try again later. Error: {e}"
            )

        if not raw:
            raise RuntimeError(
                f"Binance returned empty kline response for {symbol}. "
                f"Verify the symbol exists on Binance Futures."
            )

        # Binance kline columns:
        # 0: open_time, 1: open, 2: high, 3: low, 4: close, 5: volume, ...
        ohlcv = pd.DataFrame(raw, columns=[
            "timestamp_ms", "open", "high", "low", "close", "volume",
            "close_time", "quote_vol", "num_trades",
            "taker_buy_base", "taker_buy_quote", "ignore"
        ])
        for col in ["timestamp_ms", "close_time"]:
            ohlcv[col] = ohlcv[col].astype(np.int64)
        for col in ["open", "high", "low", "close", "volume"]:
            ohlcv[col] = ohlcv[col].astype(float)

        # Try fetching funding rate history
        try:
            funding_hist = _run_async(
                _fetch_funding_rate_history(symbol, 2, self.base_url)
            )
            if funding_hist:
                last_funding = float(funding_hist[-1].get("fundingRate", 0.0))
            else:
                last_funding = 0.0
        except Exception:
            last_funding = 0.0
            
        try:
            oi_hist = _run_async(
                _fetch_open_interest_history(symbol, "5m", 2, self.base_url)
            )
            # OI delta over last 5m
            oi_change_5m = 0.0
            if oi_hist and len(oi_hist) > 1:
                oi_change_5m = float(oi_hist[-1].get("sumOpenInterestValue", 0)) - float(oi_hist[-2].get("sumOpenInterestValue", 0))
        except Exception:
            oi_change_5m = 0.0

        feat_df = _compute_features_from_ohlcv(ohlcv)
        feat_df["funding_rate"] = last_funding
        feat_df["oi_change_5m"] = oi_change_5m
        feat_df["price_change_5m"] = feat_df["close"].diff(5).fillna(0.0)
        
        # Compute simple funding_z: zscore of funding_rate over window (constant here, would need history)
        feat_df["funding_z"] = 0.0
        if abs(last_funding) > 0:
            feat_df["funding_z"] = last_funding / 0.0001

        records = feat_df[[
            "symbol" if "symbol" in feat_df.columns else None,
            "timestamp_ns", "open", "high", "low", "close", "volume",
            "rv_1h", "rv_4h", "vol_ratio",
            "ofi_1m", "ofi_5m", "queue_imbalance",
            "microprice", "spread_bps",
            "hurst", "adx_14",
            "mom_z_1h", "mom_z_4h", "mom_z_24h",
            "funding_rate", "funding_z",
            "liquidation_rate_5m", "spread_percentile",
            "next_funding_time_ms"
        ]] if "symbol" in feat_df.columns else feat_df

        # Add symbol column
        feat_df["symbol"] = symbol

        insert_cols = [
            "symbol", "timestamp_ns", "open", "high", "low", "close", "volume",
            "rv_1h", "rv_4h", "vol_ratio",
            "ofi_1m", "ofi_5m", "queue_imbalance",
            "microprice", "spread_bps",
            "hurst", "adx_14",
            "mom_z_1h", "mom_z_4h", "mom_z_24h",
            "funding_rate", "funding_z",
            "liquidation_rate_5m", "spread_percentile",
            "next_funding_time_ms"
        ]

        df_insert = feat_df[insert_cols]

        self.conn.execute(f"INSERT OR IGNORE INTO features SELECT * FROM df_insert")

        logger.info("cached_real_klines",
                    symbol=symbol, rows=len(df_insert))

    # ------------------------------------------------------------------
    def load_historical_data(self, symbol: str,
                             start_time: int, end_time: int) -> pd.DataFrame:
        """
        Fetches fresh real-time 1-minute klines from Binance Futures API,
        computes all features, and returns a DataFrame ready for signal generation.
        """
        # Always fetch fresh data from the live API
        self._fetch_and_cache(symbol, start_time, end_time)

        df = self.conn.execute(
            "SELECT * FROM features WHERE symbol = ? ORDER BY timestamp_ns ASC",
            (symbol,)
        ).df()

        if df.empty:
            raise RuntimeError(
                f"No data available for {symbol} after fetching from Binance. "
                f"Verify the symbol exists on Binance Futures."
            )

        logger.info("historical_data_loaded",
                    symbol=symbol, rows=len(df),
                    source="binance_live" if not self.testnet else "binance_testnet")
        return df

    # ------------------------------------------------------------------
    def stream_data(self, df: pd.DataFrame) -> Iterator[Dict[str, Any]]:
        for row in df.itertuples(index=False):
            yield row._asdict()
