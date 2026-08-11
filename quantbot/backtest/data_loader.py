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
        return future.result(timeout=30)

async def _fetch_klines(symbol: str, interval: str, limit: int, base_url: str) -> list:
    url = f"{base_url}/fapi/v1/klines"
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    async with aiohttp.ClientSession() as session:
        async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=15)) as resp:
            resp.raise_for_status()
            return await resp.json()

async def _fetch_funding_rate(symbol: str, base_url: str) -> float:
    """Returns the latest funding rate for a symbol."""
    url = f"{base_url}/fapi/v1/premiumIndex"
    params = {"symbol": symbol}
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, params=params, timeout=aiohttp.ClientTimeout(total=10)) as resp:
                resp.raise_for_status()
                data = await resp.json()
                return float(data.get("lastFundingRate", 0.0))
    except Exception:
        return 0.0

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
    Loads real 1-minute OHLCV data from Binance Futures and derives all
    feature columns needed by the signal engine. Data is cached in DuckDB
    so subsequent runs skip the API call.

    Falls back to synthetic mock data only when the API is completely
    unreachable (e.g., no internet connection).
    """

    def __init__(self, db_path: str = ":memory:", testnet: bool = True):
        self.conn     = duckdb.connect(database=db_path)
        self.testnet  = testnet
        self.base_url = BINANCE_TESTNET_URL if testnet else BINANCE_LIVE_URL
        logger.info("historical_data_loader_initialized", db_path=db_path,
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
    def _has_cached_data(self, symbol: str) -> bool:
        count = self.conn.execute(
            "SELECT count(*) FROM features WHERE symbol = ?", (symbol,)
        ).fetchone()[0]
        return count > 0

    # ------------------------------------------------------------------
    def _fetch_and_cache(self, symbol: str, limit: int = 1000):
        logger.info("fetching_real_klines_from_binance",
                    symbol=symbol, limit=limit,
                    endpoint=self.base_url)
        try:
            raw = _run_async(
                _fetch_klines(symbol, "1m", limit, self.base_url)
            )
        except Exception as e:
            logger.warning("binance_api_unreachable_falling_back_to_mock",
                           error=str(e))
            self._populate_mock(symbol)
            return

        if not raw:
            logger.warning("binance_returned_empty_klines_falling_back_to_mock",
                           symbol=symbol)
            self._populate_mock(symbol)
            return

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

        # Try fetching funding rate to enrich data
        try:
            funding_rate = _run_async(
                _fetch_funding_rate(symbol, self.base_url)
            )
        except Exception:
            funding_rate = 0.0

        feat_df = _compute_features_from_ohlcv(ohlcv)
        feat_df["funding_rate"] = funding_rate

        # Compute simple funding_z: zscore of funding_rate over window (constant here, would need history)
        feat_df["funding_z"] = 0.0
        if abs(funding_rate) > 0:
            # Classify extreme funding: >0.01% is notable, >0.03% is extreme
            feat_df["funding_z"] = funding_rate / 0.0001  # normalise per 1bps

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

        rows = feat_df[insert_cols].values.tolist()

        self.conn.executemany(f"""
            INSERT OR IGNORE INTO features ({', '.join(insert_cols)})
            VALUES ({', '.join(['?'] * len(insert_cols))})
        """, rows)

        logger.info("real_klines_cached_to_duckdb",
                    symbol=symbol, rows=len(rows))

    # ------------------------------------------------------------------
    def _populate_mock(self, symbol: str):
        """Minimal synthetic fallback — only used when Binance is unreachable."""
        logger.warning("using_synthetic_mock_data_for_backtest", symbol=symbol)
        np.random.seed(42)
        base_price = 50000.0
        rows = []
        for i in range(1000):
            ts_ns = 1600000000000000000 + i * 60_000_000_000
            base_price += np.random.normal(5.0 if i < 400 else -5.0, 10.0)
            hurst  = 0.65 if i < 400 else 0.42
            mz4    = 1.4 if i < 400 else -0.1
            adx    = 30.0 if i < 400 else 12.0
            frate  = 0.00015 if i < 400 else 0.0
            fz     = 2.0 if i < 400 else 0.0
            liq    = 2_500_000.0 if i in [350, 450, 550] else 0.0
            rows.append((
                symbol, ts_ns,
                base_price, base_price+10, base_price-10, base_price, 100.0,
                0.20, 0.20, 1.0, 0.0, 0.0, 0.0,
                base_price, 2.0, hurst, adx,
                mz4, mz4, mz4, frate, fz, liq, 50.0, 0
            ))
        cols = [
            "symbol", "timestamp_ns", "open", "high", "low", "close", "volume",
            "rv_1h", "rv_4h", "vol_ratio", "ofi_1m", "ofi_5m", "queue_imbalance",
            "microprice", "spread_bps", "hurst", "adx_14",
            "mom_z_1h", "mom_z_4h", "mom_z_24h",
            "funding_rate", "funding_z", "liquidation_rate_5m",
            "spread_percentile", "next_funding_time_ms"
        ]
        self.conn.executemany(
            f"INSERT OR IGNORE INTO features ({', '.join(cols)}) "
            f"VALUES ({', '.join(['?'] * len(cols))})",
            rows
        )
        logger.info("mock_data_populated", rows=len(rows))

    # ------------------------------------------------------------------
    def load_historical_data(self, symbol: str,
                             start_time: int, end_time: int) -> pd.DataFrame:
        if not self._has_cached_data(symbol):
            self._fetch_and_cache(symbol, limit=1000)

        df = self.conn.execute(
            "SELECT * FROM features WHERE symbol = ? ORDER BY timestamp_ns ASC",
            (symbol,)
        ).df()

        if df.empty:
            logger.error("no_data_available_after_fetch", symbol=symbol)

        logger.info("historical_data_loaded",
                    symbol=symbol, rows=len(df),
                    source="duckdb_cache")
        return df

    # ------------------------------------------------------------------
    def stream_data(self, df: pd.DataFrame) -> Iterator[Dict[str, Any]]:
        for row in df.itertuples(index=False):
            yield row._asdict()
