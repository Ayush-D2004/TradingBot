import os
from typing import List, Dict, Any, Optional
import yaml
from pydantic import BaseModel, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class SystemConfig(BaseModel):
    environment: str = "paper"  # paper | live
    log_level: str = "INFO"
    metrics_port: int = 9090


class ExchangeConfig(BaseModel):
    market_type: str = "futures"  # futures | spot
    testnet: bool = False
    recv_window_ms: int = 5000
    max_weight_per_minute: int = 1800
    clock_sync_interval_s: int = 1800


class TradingConfig(BaseModel):
    symbols: List[str] = ["BTCUSDT", "ETHUSDT"]
    hedge_mode: bool = True
    max_open_positions: int = 4


class RiskConfig(BaseModel):
    target_annual_vol: float = 0.08
    max_position_pct_equity: float = 0.15
    max_portfolio_notional_pct: float = 0.50
    daily_loss_limit_pct: float = 0.02
    drawdown_halt_pct: float = 0.10
    max_leverage: float = 3.0
    min_signal_threshold: float = 0.35
    stale_order_timeout_seconds: int = 120


class FeaturesConfig(BaseModel):
    warmup_bars_required: int = 300
    hurst_window: int = 120
    adx_period: int = 14
    ofi_windows_seconds: List[int] = [60, 300]
    funding_z_lookback_periods: int = 90


class StructuralFlowSignalsConfig(BaseModel):
    pre_funding_window_minutes: int = 45
    min_funding_z_to_activate: float = 1.5
    post_liquidation_min_notional: float = 2000000.0
    post_liquidation_decel_window_s: int = 120


class CrossAssetSignalsConfig(BaseModel):
    momentum_horizon_hours: int = 6
    divergence_threshold_z: float = 1.8
    rebalance_interval_hours: int = 4


class SignalsConfig(BaseModel):
    ic_lookback_periods: int = 60
    min_ic_ir_for_trading: float = 0.8
    structural_flow: StructuralFlowSignalsConfig = Field(default_factory=StructuralFlowSignalsConfig)
    cross_asset: CrossAssetSignalsConfig = Field(default_factory=CrossAssetSignalsConfig)


class ExecutionConfig(BaseModel):
    max_passive_wait_seconds: int = 45
    stale_passive_cancel_seconds: int = 90
    spread_capture_pct: float = 0.20
    max_spread_to_cross_bps: float = 12.0
    iceberg_slices: int = 4
    signal_max_age_seconds: int = 240
    gtx_preferred: bool = True


class BacktestConfig(BaseModel):
    maker_fee_rate: float = 0.0002
    taker_fee_rate: float = 0.0005
    conservative_slippage_multiplier: float = 1.5
    min_required_ic: float = 0.09
    walk_forward_train_days: int = 180
    walk_forward_test_days: int = 30
    walk_forward_embargo_days: int = 5


class UiConfig(BaseModel):
    host: str = "127.0.0.1"
    port: int = 8080


class DatabaseConfig(BaseModel):
    redis_url: str = "redis://localhost:6379/0"
    duckdb_path: str = "data/features.duckdb"
    
class RedisConfig(BaseModel):
    host: str = "localhost"
    port: int = 6379
    db: int = 0
    password: Optional[str] = None


class AppConfig(BaseSettings):
    system: SystemConfig = Field(default_factory=SystemConfig)
    exchange: ExchangeConfig = Field(default_factory=ExchangeConfig)
    trading: TradingConfig = Field(default_factory=TradingConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    features: FeaturesConfig = Field(default_factory=FeaturesConfig)
    signals: SignalsConfig = Field(default_factory=SignalsConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    backtest: BacktestConfig = Field(default_factory=BacktestConfig)
    ui: UiConfig = Field(default_factory=UiConfig)
    database: DatabaseConfig = Field(default_factory=DatabaseConfig)

    redis: RedisConfig = Field(default_factory=RedisConfig) # Keeping for backward compatibility with live orchestrator

    binance_api_key: str = ""
    binance_api_secret: str = ""
    postgres_dsn: str = ""
    ui_auth_token: str = ""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore"
    )

    @classmethod
    def load(cls, config_path: str = "config/base.yaml") -> "AppConfig":
        """Loads configuration from YAML file and overrides with environment variables."""
        yaml_config: Dict[str, Any] = {}
        if os.path.exists(config_path):
            with open(config_path, 'r') as f:
                yaml_config = yaml.safe_load(f) or {}

        return cls(**yaml_config)

_INSTANCE = None

def get_config(config_path: str = "config/base.yaml") -> AppConfig:
    global _INSTANCE
    if _INSTANCE is None:
        _INSTANCE = AppConfig.load(config_path)
    return _INSTANCE
