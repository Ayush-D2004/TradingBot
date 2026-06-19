import os
import pytest
from quantbot.core.config import AppConfig

def test_load_config():
    with open("tests/unit/temp_config.yaml", "w") as f:
        f.write("system:\n  environment: test\nrisk:\n  max_leverage: 2\n")

    config = AppConfig.load("tests/unit/temp_config.yaml")
    
    assert config.system.environment == "test"
    assert config.risk.max_leverage == 2
    assert config.backtest.maker_fee_rate == 0.0002
    
    os.remove("tests/unit/temp_config.yaml")

def test_env_override(monkeypatch):
    monkeypatch.setenv("RISK__MAX_LEVERAGE", "5")
    config = AppConfig.load("tests/unit/temp_config.yaml")
    assert config.risk.max_leverage == 5
