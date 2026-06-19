from dataclasses import dataclass
from typing import List, Tuple, Optional

@dataclass
class TradeEvent:
    symbol: str
    timestamp_ns: int
    price: float
    quantity: float
    side: int  # 1 for buy, -1 for sell

@dataclass
class OrderBookSnapshotEvent:
    symbol: str
    timestamp_ns: int
    bids: List[Tuple[float, float]]
    asks: List[Tuple[float, float]]

@dataclass
class OrderBookDeltaEvent:
    symbol: str
    timestamp_ns: int
    bids: List[Tuple[float, float]]
    asks: List[Tuple[float, float]]

@dataclass
class KlineEvent:
    symbol: str
    timestamp_ns: int
    open: float
    high: float
    low: float
    close: float
    volume: float
    is_closed: bool

import math

@dataclass
class FeatureSnapshot:
    rv_1h: float = float('nan')
    rv_4h: float = float('nan')
    vol_ratio: float = float('nan')
    ofi_1m: float = float('nan')
    ofi_5m: float = float('nan')
    queue_imbalance: float = float('nan')
    microprice: float = float('nan')
    spread_bps: float = float('nan')
    hurst: float = float('nan')
    adx_14: float = float('nan')
    mom_z_1h: float = float('nan')
    mom_z_4h: float = float('nan')
    mom_z_24h: float = float('nan')
    funding_rate: float = 0.0
    funding_z: float = float('nan')
    liquidation_rate_5m: float = 0.0
    spread_percentile: float = float('nan')

    def get(self, name: str, default: float = 0.0) -> float:
        """Helper to ease transition from dict and support dynamic features/signals."""
        val = getattr(self, name, default)
        if val is None or (isinstance(val, float) and math.isnan(val)):
            return default
        return val

@dataclass
class FeatureSnapshotEvent:
    symbol: str
    timestamp_ns: int
    features: FeatureSnapshot

@dataclass
class SignalEvent:
    symbol: str
    timestamp_ns: int
    signal_value: float

@dataclass
class OrderExecutionEvent:
    symbol: str
    order_id: str
    timestamp_ns: int
    filled_qty: float
    filled_price: float
    status: str
