import pytest
import asyncio
import pandas as pd
import numpy as np
import os
from unittest.mock import AsyncMock, MagicMock
from quantbot.features.feature_store import FeatureStore
from quantbot.features.warmup_manager import WarmupManager
from quantbot.features.feature_pipeline import FeaturePipeline
from quantbot.core.events import TradeEvent, KlineEvent

@pytest.fixture
def feature_store():
    # Use memory database for tests
    store = FeatureStore(db_path=":memory:")
    yield store
    store.close()

@pytest.mark.asyncio
async def test_warmup_manager():
    mock_rest = AsyncMock()
    # Mock return 1500 rows of kline data
    # [open_time, open, high, low, close, volume, close_time, ...]
    mock_rest.get_klines.return_value = [
        [i * 60000, "100.0", "101.0", "99.0", "100.5", "10.0", i * 60000 + 59999, "1000.0", 100, "5.0", "500.0", "0"]
        for i in range(1500)
    ]
    
    manager = WarmupManager(mock_rest, ["BTCUSDT"])
    res = await manager.warmup()
    
    assert res is True
    assert manager.is_warmed_up is True
    
    df = manager.get_klines("BTCUSDT")
    assert not df.empty
    assert len(df) == 1500
    assert df.iloc[-1]["close"] == 100.5

def test_feature_store(feature_store):
    # Mock a snapshot
    class DummySnapshot:
        rv_1h = 0.5
        rv_4h = 0.6
        vol_ratio = 1.2
        ofi_1m = 0.1
        ofi_5m = 0.2
        queue_imbalance = 0.3
        microprice = 60000.5
        spread_bps = 1.5
        hurst = 0.65
        adx_14 = 25.0
        mom_z_1h = 1.0
        mom_z_4h = 1.5
        mom_z_24h = 2.0
        funding_rate = 0.0001
        funding_z = 0.5
        liquidation_rate_5m = 0.01
        spread_percentile = 0.8
        
    snap = DummySnapshot()
    
    feature_store.insert_snapshot("BTCUSDT", 1000000000, snap)
    
    latest = feature_store.get_latest_snapshot("BTCUSDT")
    assert latest["symbol"] == "BTCUSDT"
    assert latest["timestamp_ns"] == 1000000000
    assert latest["rv_1h"] == 0.5
    
    df = feature_store.get_historical_features("BTCUSDT", 0, 2000000000)
    assert len(df) == 1

def test_feature_pipeline(feature_store):
    mock_market_state = MagicMock()
    mock_book = MagicMock()
    mock_book.is_valid.return_value = True
    mock_book.get_queue_imbalance.return_value = 0.1
    mock_book.get_microprice.return_value = 100.5
    mock_book.get_spread_bps.return_value = 2.0
    mock_market_state.book_manager.get_book.return_value = mock_book
    mock_market_state.funding_rates = {"BTCUSDT": 0.0001}
    
    pipeline = FeaturePipeline(["BTCUSDT"], mock_market_state, feature_store)
    
    events = []
    pipeline.register_callback(lambda e: events.append(e))
    
    # 1. Provide Warmup Data
    mock_warmup = MagicMock()
    df = pd.DataFrame({
        "open": [100.0] * 100,
        "high": [101.0] * 100,
        "low": [99.0] * 100,
        "close": [100.5] * 100
    })
    mock_warmup.get_klines.return_value = df
    
    pipeline.initialize_with_warmup(mock_warmup)
    assert len(pipeline.states["BTCUSDT"].closes) == 100
    
    # 2. Push Trade
    pipeline.on_trade(TradeEvent("BTCUSDT", 2000000000, 100.5, 1.0, 1))
    
    # 3. Push Kline
    pipeline.on_kline(KlineEvent("BTCUSDT", 3000000000, 100.0, 101.0, 99.0, 102.0, 10.0, True))
    
    assert len(pipeline.states["BTCUSDT"].closes) == 101
    assert len(events) == 1
    assert events[0].symbol == "BTCUSDT"
    assert events[0].features.funding_rate == 0.0001
    
    # Check if duckdb store has the data
    latest = feature_store.get_latest_snapshot("BTCUSDT")
    assert latest["timestamp_ns"] == 3000000000
    assert latest["funding_rate"] == 0.0001
