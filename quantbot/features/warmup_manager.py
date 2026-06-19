import asyncio
import structlog
from typing import Dict, List, Any
import pandas as pd
from quantbot.data.rest_client import BinanceRestClient

logger = structlog.get_logger(__name__)

class WarmupManager:
    """
    Bootstraps the FeatureEngine with historical 1-minute klines on startup.
    Requires at least 1440 bars (24h) to compute mom_z_24h.
    """
    def __init__(self, rest_client: BinanceRestClient, symbols: List[str]):
        self.rest_client = rest_client
        self.symbols = symbols
        self.historical_klines: Dict[str, pd.DataFrame] = {}
        self.is_warmed_up = False

    async def warmup(self) -> bool:
        """Fetches up to 1500 1-minute bars for all symbols concurrently."""
        logger.info("warmup_started")
        try:
            tasks = [self._fetch_symbol_history(sym) for sym in self.symbols]
            results = await asyncio.gather(*tasks, return_exceptions=True)
            
            for sym, res in zip(self.symbols, results):
                if isinstance(res, Exception):
                    logger.error("warmup_symbol_failed", symbol=sym, error=str(res))
                    return False
                self.historical_klines[sym] = res
                
            self.is_warmed_up = True
            logger.info("warmup_completed")
            return True
        except Exception as e:
            logger.error("warmup_failed", error=str(e))
            return False

    async def _fetch_symbol_history(self, symbol: str) -> pd.DataFrame:
        """Fetches max allowed 1500 bars from Binance."""
        # Binance fapi allows up to 1500 limit for klines
        klines = await self.rest_client.get_klines(symbol, interval="1m", limit=1500)
        
        # Structure: [Open time, Open, High, Low, Close, Volume, Close time, ...]
        df = pd.DataFrame(klines, columns=[
            "open_time", "open", "high", "low", "close", "volume", 
            "close_time", "quote_asset_volume", "number_of_trades", 
            "taker_buy_base_asset_volume", "taker_buy_quote_asset_volume", "ignore"
        ])
        
        # Convert types
        df["open_time"] = df["open_time"].astype(int) * 1000000 # Convert ms to ns
        df["close_time"] = df["close_time"].astype(int) * 1000000
        for col in ["open", "high", "low", "close", "volume"]:
            df[col] = df[col].astype(float)
            
        return df

    def get_klines(self, symbol: str) -> pd.DataFrame:
        """Returns the fetched historical klines dataframe."""
        return self.historical_klines.get(symbol, pd.DataFrame())
