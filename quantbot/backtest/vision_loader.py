import os
import aiohttp
import asyncio
import zipfile
import pandas as pd
import structlog
from io import BytesIO
from typing import Optional, List
from datetime import datetime, timedelta

logger = structlog.get_logger(__name__)

BINANCE_VISION_FUTURES_URL = "https://data.binance.vision/data/futures/um"

class VisionDataLoader:
    """
    Downloads and caches historical L2 book_ticker (BBA) and aggTrades from Binance Vision.
    This provides tick-level real data for accurate OFI and VPIN backtesting without faking it.
    """
    def __init__(self, cache_dir: str = ".data_cache"):
        self.cache_dir = cache_dir
        os.makedirs(cache_dir, exist_ok=True)
        
    async def _download_and_extract(self, session: aiohttp.ClientSession, url: str, extract_to: str) -> Optional[str]:
        """Downloads a zip file into memory and extracts the CSV."""
        logger.info("downloading_vision_data", url=url)
        try:
            async with session.get(url, timeout=30) as resp:
                if resp.status == 404:
                    logger.warning("vision_data_not_found", url=url)
                    return None
                resp.raise_for_status()
                content = await resp.read()
                
                with zipfile.ZipFile(BytesIO(content)) as z:
                    csv_name = z.namelist()[0]
                    target_path = os.path.join(extract_to, csv_name)
                    if not os.path.exists(target_path):
                        z.extract(csv_name, extract_to)
                    return target_path
        except Exception as e:
            logger.error("vision_data_download_error", url=url, error=str(e))
            return None

    async def get_daily_data(self, symbol: str, date: datetime) -> tuple[Optional[str], Optional[str]]:
        """
        Fetches bookTicker (L2) and aggTrades (tape) for a specific date.
        Returns paths to the downloaded CSVs.
        """
        date_str = date.strftime("%Y-%m-%d")
        
        # URLs
        book_url = f"{BINANCE_VISION_FUTURES_URL}/daily/bookTicker/{symbol}/{symbol}-bookTicker-{date_str}.zip"
        trade_url = f"{BINANCE_VISION_FUTURES_URL}/daily/aggTrades/{symbol}/{symbol}-aggTrades-{date_str}.zip"
        
        # Expected CSV names
        book_csv = os.path.join(self.cache_dir, f"{symbol}-bookTicker-{date_str}.csv")
        trade_csv = os.path.join(self.cache_dir, f"{symbol}-aggTrades-{date_str}.csv")
        
        async with aiohttp.ClientSession() as session:
            tasks = []
            if not os.path.exists(book_csv):
                tasks.append(self._download_and_extract(session, book_url, self.cache_dir))
            
            if not os.path.exists(trade_csv):
                tasks.append(self._download_and_extract(session, trade_url, self.cache_dir))
                
            if tasks:
                await asyncio.gather(*tasks)
                
        return (
            book_csv if os.path.exists(book_csv) else None,
            trade_csv if os.path.exists(trade_csv) else None
        )
