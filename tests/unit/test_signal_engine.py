import pytest
from quantbot.signals.regime_classifier import RegimeClassifier, Regime
from quantbot.signals.signal_engine import SignalEngine

def test_regime_classifier():
    classifier = RegimeClassifier()
    
    # Needs a few iterations to pass smoothing and duration checks
    # HIGH_STRESS
    for _ in range(5):
        reg = classifier.classify({"vol_ratio": 2.5, "liquidation_rate_5m": 6000000, "spread_percentile": 0.95})
    assert reg == Regime.HIGH_STRESS
    
def test_signal_engine():
    engine = SignalEngine()
    features = {
        "rv_4h": 0.03,
        "hurst": 0.65,
        "adx_14": 40.0,
        "mom_z_1h": 2.0,
        "mom_z_4h": 2.0,
        "mom_z_24h": 2.0,
        "funding_rate": 0.0005,
        "funding_z": 2.0,
        "next_funding_time_ms": 1600000000000,
        "timestamp_ns": (1600000000000 - 30*60*1000) * 1000000, # 30 mins to funding
        "liquidation_rate_5m": 0.0,
        "macro_divergence": 0.5,
        "oi_change_5m": 1000.0,
        "price_change_5m": 100.0,
        "vwap_dev_z": 2.0,
        "basis_z": 0.5,
        "relative_mom_rank": 0.9
    }
    
    # Warm up regime classifier inside engine
    for _ in range(5):
        result = engine.process_features("BTCUSDT", features)
    
    assert result["symbol"] == "BTCUSDT"
    
    sigs = result["signals"]
    assert "PreFundingPressure" in sigs
    assert "CrossAssetMacroDivergence" in sigs
