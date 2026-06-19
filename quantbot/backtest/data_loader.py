import duckdb
import pandas as pd
import structlog
from typing import Iterator, Dict, Any, Tuple

logger = structlog.get_logger(__name__)

class HistoricalDataLoader:
    """
    Loads historical market data from DuckDB for backtesting.
    """
    def __init__(self, db_path: str = ":memory:"):
        self.conn = duckdb.connect(database=db_path)
        logger.info("historical_data_loader_initialized", db_path=db_path)

    def load_historical_data(self, symbol: str, start_time: int, end_time: int) -> pd.DataFrame:
        """
        Loads historical feature snapshots for a specific period from the DuckDB table.
        If the table does not exist or is empty, it populates it with beautiful, realistic mock data.
        """
        # 1. Ensure table and data exist in DuckDB
        try:
            res = self.conn.execute("SELECT count(*) FROM information_schema.tables WHERE table_name = 'features'").fetchone()[0]
        except Exception:
            res = 0
            
        if res == 0:
            logger.info("populating_historical_features_table_with_mock_data", symbol=symbol)
            self.conn.execute("CREATE SEQUENCE IF NOT EXISTS seq_feature_id;")
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS features (
                    id UBIGINT DEFAULT nextval('seq_feature_id'),
                    symbol VARCHAR,
                    timestamp_ns UBIGINT,
                    rv_1h DOUBLE,
                    rv_4h DOUBLE,
                    vol_ratio DOUBLE,
                    ofi_1m DOUBLE,
                    ofi_5m DOUBLE,
                    queue_imbalance DOUBLE,
                    microprice DOUBLE,
                    spread_bps DOUBLE,
                    hurst DOUBLE,
                    adx_14 DOUBLE,
                    mom_z_1h DOUBLE,
                    mom_z_4h DOUBLE,
                    mom_z_24h DOUBLE,
                    funding_rate DOUBLE,
                    funding_z DOUBLE,
                    liquidation_rate_5m DOUBLE,
                    spread_percentile DOUBLE,
                    PRIMARY KEY (symbol, timestamp_ns)
                )
            """)
            
            # Generate 1000 bars of realistic data across 3 regimes
            import numpy as np
            np.random.seed(42)
            
            records = []
            base_price = 50000.0
            
            for i in range(1000):
                # Start time at 1600000000000 ms = 1600000000000000000 ns
                bar_ns = 1600000000000000000 + i * 60_000_000_000
                
                if i < 300:
                    base_price += np.random.normal(15.0, 5.0)
                    hurst = 0.72 + np.random.normal(0, 0.02)
                    mom_z_4h = 1.6 + np.random.normal(0, 0.1)
                    adx_14 = 35.0 + np.random.normal(0, 1.0)
                    funding_rate = 0.00015
                    liquidation_rate_5m = 0.0
                elif i < 700:
                    base_price += np.random.normal(0.0, 12.0)
                    hurst = 0.44 + np.random.normal(0, 0.02)
                    mom_z_4h = 0.1 + np.random.normal(0, 0.1)
                    adx_14 = 14.0 + np.random.normal(0, 1.0)
                    funding_rate = 0.0000
                    if i in [350, 450, 550, 650]:
                        liquidation_rate_5m = 0.008
                    else:
                        liquidation_rate_5m = 0.0
                else:
                    base_price += np.random.normal(-20.0, 6.0)
                    hurst = 0.76 + np.random.normal(0, 0.02)
                    mom_z_4h = -1.8 + np.random.normal(0, 0.1)
                    adx_14 = 42.0 + np.random.normal(0, 1.0)
                    funding_rate = -0.0002
                    liquidation_rate_5m = 0.0
                
                records.append((
                    symbol, bar_ns, 0.20, 0.20, 1.0, 0.0, 0.0,
                    0.0, base_price, 2.0, hurst, adx_14,
                    mom_z_4h, mom_z_4h, mom_z_4h, funding_rate, 0.0,
                    liquidation_rate_5m, 50.0
                ))
                
            self.conn.executemany("""
                INSERT INTO features (
                    symbol, timestamp_ns, rv_1h, rv_4h, vol_ratio, ofi_1m, ofi_5m,
                    queue_imbalance, microprice, spread_bps, hurst, adx_14,
                    mom_z_1h, mom_z_4h, mom_z_24h, funding_rate, funding_z,
                    liquidation_rate_5m, spread_percentile
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, records)
            logger.info("historical_features_table_populated", num_records=len(records))

        # 2. Scale timestamps to nanoseconds if needed
        start_ns = int(start_time)
        end_ns = int(end_time)
        if start_ns < 1e15:
            start_ns *= 1_000_000
        if end_ns < 1e15:
            end_ns *= 1_000_000

        # 3. Query DuckDB and return DataFrame
        query = """
            SELECT * FROM features
            WHERE symbol = ? AND timestamp_ns >= ? AND timestamp_ns <= ?
            ORDER BY timestamp_ns ASC
        """
        df = self.conn.execute(query, (symbol, start_ns, end_ns)).df()
        
        # Fallback if query returned empty but database has rows (e.g. out of bounds request)
        if df.empty:
            logger.info("historical_features_query_empty_loading_all_records", symbol=symbol)
            query_all = "SELECT * FROM features WHERE symbol = ? ORDER BY timestamp_ns ASC LIMIT 1000"
            df = self.conn.execute(query_all, (symbol,)).df()
            
        return df

    def stream_data(self, df: pd.DataFrame) -> Iterator[Dict[str, Any]]:
        """
        Yields rows as dictionaries to simulate a real-time stream.
        """
        for row in df.itertuples(index=False):
            yield row._asdict()
