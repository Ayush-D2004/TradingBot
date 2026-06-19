import duckdb
import structlog
from typing import Dict, Any, List
import pandas as pd
import os

logger = structlog.get_logger(__name__)

class FeatureStore:
    """
    Persists feature snapshots using DuckDB for historical analysis and backtesting.
    Also used by the FeaturePipeline for fast retrieval of the latest features.
    """
    def __init__(self, db_path: str = "data/features.duckdb"):
        if db_path != ":memory:":
            os.makedirs(os.path.dirname(db_path), exist_ok=True)
        self.db_path = db_path
        self.conn = duckdb.connect(db_path)
        self._init_schema()

    def _init_schema(self):
        """Creates the feature table if it doesn't exist."""
        self.conn.execute("""
            CREATE SEQUENCE IF NOT EXISTS seq_feature_id;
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

    def insert_snapshot(self, symbol: str, timestamp_ns: int, features: Any):
        """Inserts a single feature snapshot."""
        # features is a FeatureSnapshot object from C++ or Python fallback
        query = """
            INSERT OR REPLACE INTO features (
                symbol, timestamp_ns, rv_1h, rv_4h, vol_ratio, ofi_1m, ofi_5m, 
                queue_imbalance, microprice, spread_bps, hurst, adx_14, 
                mom_z_1h, mom_z_4h, mom_z_24h, funding_rate, funding_z, 
                liquidation_rate_5m, spread_percentile
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """
        try:
            self.conn.execute(query, (
                symbol, timestamp_ns, features.rv_1h, features.rv_4h, features.vol_ratio,
                features.ofi_1m, features.ofi_5m, features.queue_imbalance, features.microprice,
                features.spread_bps, features.hurst, features.adx_14, features.mom_z_1h,
                features.mom_z_4h, features.mom_z_24h, features.funding_rate, features.funding_z,
                features.liquidation_rate_5m, features.spread_percentile
            ))
        except Exception as e:
            logger.error("feature_store_insert_error", symbol=symbol, error=str(e))

    def insert_batch(self, df: pd.DataFrame):
        """Bulk inserts features using a pandas DataFrame."""
        if df.empty:
            return
        try:
            self.conn.register('df_view', df)
            self.conn.execute("INSERT OR REPLACE INTO features SELECT * FROM df_view")
        except Exception as e:
            logger.error("feature_store_batch_insert_error", error=str(e))
        finally:
            self.conn.unregister('df_view')

    def get_latest_snapshot(self, symbol: str) -> Dict[str, Any]:
        """Retrieves the most recent feature snapshot for a symbol."""
        query = "SELECT * FROM features WHERE symbol = ? ORDER BY timestamp_ns DESC LIMIT 1"
        try:
            df = self.conn.execute(query, (symbol,)).df()
            if not df.empty:
                return df.iloc[0].to_dict()
        except Exception as e:
            logger.error("feature_store_query_error", error=str(e))
        return {}

    def get_historical_features(self, symbol: str, start_ns: int, end_ns: int) -> pd.DataFrame:
        """Retrieves historical features for backtesting or model training."""
        query = """
            SELECT * FROM features 
            WHERE symbol = ? AND timestamp_ns >= ? AND timestamp_ns <= ?
            ORDER BY timestamp_ns ASC
        """
        try:
            return self.conn.execute(query, (symbol, start_ns, end_ns)).df()
        except Exception as e:
            logger.error("feature_store_query_error", error=str(e))
            return pd.DataFrame()

    def close(self):
        self.conn.close()
