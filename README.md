# QuantBot: High-Performance Quantitative Trading Engine

## Executive Summary

QuantBot is an institutional-grade, low-latency quantitative trading and simulation engine engineered for high-frequency cryptocurrency derivative markets. The system cleanly separates compute-intensive microstructural calculations from asynchronous I/O and orchestration by pairing a compiled **C++17 core engine** with an asynchronous **Python 3.12 orchestration layer** via zero-copy **PyBind11** bridges.

---

## Table of Contents
1. [System Architecture](#1-system-architecture)
2. [Empirical Latency & Performance Benchmarks](#2-empirical-latency--performance-benchmarks)
3. [Quantitative Strategies & Alpha Generation](#3-quantitative-strategies--alpha-generation)
4. [Market Regime Classification Engine](#4-market-regime-classification-engine)
5. [Information Coefficient (IC) Meta-Learner](#5-information-coefficient-ic-meta-learner)
6. [Vectorized C++ Backtesting Engine](#6-vectorized-c-backtesting-engine)
7. [Pre-Trade Risk Management & Safety](#7-pre-trade-risk-management--safety)
8. [Data Architecture & Persistence](#8-data-architecture--persistence)
9. [Installation, Build & Reproduction](#10-installation-build--reproduction)

---

## 1. System Architecture

QuantBot's design philosophy guarantees that tick-level order book management, rolling mathematical features, and backtest matching loops execute natively in compiled C++17 with contiguous memory allocation, while Python handles network feeds, trade routing, and distributed state.

```mermaid
graph TB
    subgraph Ingestion & Networking [Async Python 3.12]
        WS[Binance Futures WebSockets] -->|Depth & Trade Feeds| Router[StreamRouter & MarketState]
        REST[Binance REST Client] -->|Exchange Info & Precisions| Exec[ExecutionEngine]
    end

    subgraph C++17 Core Engine [_ccore via PyBind11 Zero-Copy]
        Router -->|Raw Ticks & Deltas| OB[OrderBook: L2 Reconstruction]
        OB -->|Microprice, Spread & Queue Imbalance| FE[FeatureEngine: Ring-Buffer Trades]
        FE -->|Pre-computed Feature Vectors| Loop[Vectorized BacktestLoop]
    end

    subgraph Quantitative Signal & Meta-Learner Layer
        FE --> RC[RegimeClassifier: 5-State EMA + Hysteresis]
        RC --> SE[SignalEngine: Alpha Strategies]
        SE --> EC[EnsembleCombiner: Rolling IC-IR Weighted]
        EC --> RM[15-Step Pre-Trade Risk Engine]
    end

    subgraph Persistence & State Layer
        Router --> DUCK[(DuckDB Columnar Feature Cache)]
        RM --> PG[(PostgreSQL Trade Journal)]
        FE --> REDIS[(Redis In-Memory State Bus)]
    end

    RM -->|Approved Target Orders| Exec
    Exec -->|Signed REST Orders| REST
```

### Component Responsibilities

| Subsystem | Technology Stack | Core Role & Latency Profile |
| :--- | :--- | :--- |
| **C++ Core Engine** | `C++17`, `PyBind11`, `STL` | Lock-free L2 book reconstruction, VPIN/OFI extraction, ring-buffered tick storage. **(Sub-microsecond P50)** |
| **Asynchronous I/O** | `Python 3.12`, `asyncio`, `aiohttp` | Multi-stream WebSocket multiplexing, order lifecycle tracking, JSON-RPC parsing. |
| **Analytical OLAP** | `DuckDB` | High-throughput vectorized querying and historical feature caching over multi-GB datasets. |
| **State Bus & Ledger** | `Redis`, `PostgreSQL` (asyncpg) | Inter-process feature streaming, real-time portfolio tracking, and immutable audit logs. |

---

## 2. Empirical Latency & Performance Benchmarks

> **Hardware Profiling Note**: Benchmarks were measured using monotonic hardware timers (`time.perf_counter_ns` / `std::chrono::high_resolution_clock`) across hundreds of thousands of warm iterations using the compiled native C++ extension on 64-bit systems.

### Latency Percentile Distribution

| Pipeline Component | Operations Evaluated | Throughput | Mean | P50 (Median) | P90 | P95 | P99 | P99.9 |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| **C++ Tick Ingestion (`push_trade`)** | 500,000 ticks | **1,787,838 /s** | 559.34 ns | **500.00 ns** | 700.00 ns | 800.00 ns | **1.20 µs** | 2.90 µs |
| **C++ L2 OrderBook + Microprice** | 200,000 updates | **417,453 /s** | 2.40 µs | **2.10 µs** | 2.70 µs | 3.00 µs | **4.50 µs** | 172.90 µs |
| **Full Signal Engine (Alphas + Regime)** | 50,000 evaluations | **81,675 /s** | 12.24 µs | **10.40 µs** | 14.60 µs | 17.90 µs | **47.70 µs** | 113.80 µs |
| **C++ Full Feature Vector (`compute_all`)** | 50,000 snapshots | **10,958 /s** | 91.26 µs | **86.10 µs** | 110.80 µs | 120.70 µs | **152.00 µs** | 284.15 µs |

---

## 3. Quantitative Strategies & Alpha Generation

QuantBot deploys an ensemble of **specialized alpha streams** designed to capture microstructural imbalances, statistical dislocations, and market-structure anomalies:

```mermaid
graph LR
    subgraph Market Regimes
        RU[TREND_UP]
        RD[TREND_DOWN]
        RR[RANGING]
        RS[HIGH_STRESS]
    end

    subgraph Alpha Strategies
        S1[Order Flow Imbalance]
        S2[Queue Imbalance Microprice Reversion]
        S3[OU Process Mean Reversion]
        S4[Vol-Scaled TSMOM]
        S5[Pre-Funding Rate Pressure]
        S6[Post-Liquidation Snap-Back]
        S7[Open Interest Divergence]
        S8[Basis Premium Convergence]
        S9[Cross-Sectional Relative Momentum]
    end

    RU & RD --> S4
    RR --> S2
    RR --> S3
    RR --> S8
    RS -.->|Filter Out / Disarm| S6
    S1 & S2 & S3 & S4 & S5 & S6 & S7 & S8 & S9 --> Ensemble[IC-Weighted Ensemble Combiner]
```

### Strategy Mathematical Formulations

#### 1. Order Flow Imbalance (`OrderFlowImbalanceSignal`)
* **Category**: Microstructure / Flow Toxicity
* **Target Regime**: All regimes (regime-agnostic)
* **Mathematical Formulation**:
  Computes the rolling Z-score of 5-minute Order Flow Imbalance against a 1000-sample history:
  $$Z_{\text{OFI}} = \frac{\text{OFI}_{5m} - \mu_{\text{OFI}}}{\sigma_{\text{OFI}}}$$
  $$S = \text{clamp}\left(\frac{Z_{\text{OFI}}}{3.0}, -1.0, 1.0\right)$$
  Maps a 3-sigma OFI event to full signal strength (±1.0). Requires 100-sample warmup.

#### 2. Queue Imbalance Microprice Reversion (`QueueImbalanceMicropriceReversionSignal`)
* **Category**: Microstructure Mean Reversion
* **Target Regime**: `RANGING` and `HIGH_STRESS`
* **Mathematical Formulation**:
  Tracks EMA-smoothed queue imbalance ($\alpha=0.1$) against microprice-midprice deviation:
  $$\text{EMA}_{QI}^{(t)} = 0.9 \cdot \text{EMA}_{QI}^{(t-1)} + 0.1 \cdot QI_t$$
  $$\text{Dev (bps)} = \frac{P_{\text{micro}} - P_{\text{mid}}}{P_{\text{mid}}} \times 10000$$
  Signals reversion when microprice overshoots mid while queue imbalance diverges (e.g., $\text{Dev} > 1\text{ bps}$ and $\text{EMA}_{QI} < -0.3 \implies S = -0.5$).

#### 3. Ornstein-Uhlenbeck (OU) Mean Reversion (`OUProcessMeanReversionSignal`)
* **Category**: Statistical Arbitrage / Mean Reversion
* **Target Regime**: `RANGING` only
* **Mathematical Formulation**:
  Uses the 1-hour momentum Z-score as a proxy for OU-process deviation in ranging regimes:
  $$S = \begin{cases}
    -\min\left(1.0,\, \frac{Z_{1h} - 1.5}{1.5}\right) & \text{if } Z_{1h} > 1.5 \\
    \min\left(1.0,\, \frac{-Z_{1h} - 1.5}{1.5}\right) & \text{if } Z_{1h} < -1.5 \\
    0 & \text{otherwise}
  \end{cases}$$

#### 4. Volatility-Scaled Time-Series Momentum (`VolScaledTSMOMSignal`)
* **Category**: Trend Following
* **Target Regime**: Trending (ADX > 25)
* **Mathematical Formulation**:
  Engages only when $\text{ADX}_{14} > 25$. Blends 4-hour and 1-hour momentum direction with volatility scaling:
  $$S_{\text{raw}} = 0.7 \cdot \text{sign}(Z_{4h}) + 0.3 \cdot \text{sign}(Z_{1h})$$
  $$\text{Vol Scalar} = \min\left(1.5,\, \frac{\sigma_{\text{target}}}{\text{RV}_{4h}}\right), \quad \sigma_{\text{target}} = 40\%$$
  $$S = \text{clamp}\left(S_{\text{raw}} \times \text{Vol Scalar},\, -1.0,\, 1.0\right)$$

#### 5. Pre-Funding Rate Pressure (`PreFundingPressureSignal`)
* **Category**: Market Structure / Carry Decay
* **Target Regime**: All Regimes
* **Mathematical Formulation**:
  Exploits perpetual swap funding rate settlements over the window $t \in [-15\text{m}, +45\text{m}]$:
  $$\text{Decay Factor}(t) = \max\left(0, \frac{t_{\text{mins}} + 15}{25}\right) \quad \text{for } t_{\text{mins}} < 10$$
  Positions opposite to heavy funding payments ($|Z_{\text{funding}}| > 1.5$):
  $$S = \text{Direction} \times \min\left(\frac{|Z_{\text{funding}}|}{3.0},\, 1.0\right) \times \text{Decay}$$

#### 6. Post-Liquidation Snap-Back (`PostLiquidationSnapBackSignal`)
* **Category**: Microstructure Liquidity Shock / Mean Reversion
* **Target Regime**: Non-stress environments (Volatility Ratio < 2.5)
* **Mathematical Formulation**:
  Implements a 3-phase state machine (`IDLE → CASCADE_DETECTED → SIGNALING`):
  1. **CASCADE_DETECTED**: 5-min net liquidation volume exceeds \$2M
  2. **SIGNALING**: Deceleration confirmed (2 consecutive declines in |net\_liq|) and spread < 1.5× baseline
  $$\text{Target Price} = P_{\text{micro}} \cdot \left(1.0 + \text{Direction} \times 0.003\right)$$
  Fades the cascade with $S = \text{Direction} \times 0.5$ and a strict 30-minute expiry timeout.

#### 7. Open Interest (OI) Divergence (`OpenInterestDivergenceSignal`)
* **Category**: Positioning & Flow Dynamics
* **Mathematical Formulation**:
  Tracks 5-minute price deltas against 5-minute open interest deltas:
  $$\Delta P > 0 \land \Delta\text{OI} < 0 \implies S = -0.5 \quad \text{(Long Exhaustion / Liquidation)}$$
  $$\Delta P < 0 \land \Delta\text{OI} < 0 \implies S = +0.5 \quad \text{(Short Covering Squeeze)}$$

#### 8. Basis Premium Convergence (`BasisPremiumSignal`)
* **Category**: Cash & Carry / Spot-Futures Arbitrage
* **Target Regime**: All Regimes
* **Mathematical Formulation**:
  Measures the basis Z-score between perpetual futures and spot index:
  $$S = \begin{cases}
    -1.0 & \text{if } Z_{\text{basis}} > 2.0 \text{ (premium too rich, short)} \\
    +1.0 & \text{if } Z_{\text{basis}} < -2.0 \text{ (discount too deep, long)} \\
    0 & \text{otherwise}
  \end{cases}$$

#### 9. Cross-Sectional Relative Momentum (`CrossSectionalRelativeMomentumSignal`)
* **Category**: Market-Neutral Factor
* **Target Regime**: All Regimes (Universe-Wide)
* **Mathematical Formulation**:
  Ranks assets across the trading universe by rolling returns and maps them into percentile ranks:
  $$S_i = 2.0 \cdot (\text{Percentile}_i - 0.5) \in [-1.0, 1.0]$$
  Maintains market neutrality by longing the top quintile and shorting the bottom quintile.

---

## 4. Market Regime Classification Engine

To prevent false signals and avoid costly regime-switching whipsaws, the `RegimeClassifier` employs a continuous multi-factor scoring model coupled with **Exponential State Smoothing** and **Hysteresis Duration Gating**:

$$\text{Smoothed State}_t = (1 - \alpha) \cdot \text{Smoothed State}_{t-1} + \alpha \cdot \text{Raw Score}_t \quad (\alpha = \tfrac{2}{5+1} = 0.333)$$

```text
[ Raw Factors: Hurst, ADX-14, Mom Alignment, Vol Ratio, Liquidation Rate, VPIN ]
                                   │
                                   ▼
                    [ Deterministic Regime Scoring ]
                                   │
            ┌──────────────────────┼──────────────────────┐
            │ Stress Score > 0.65  │ Trend Score > 0.55   │ Ranging Score > 0.55
            ▼                      ▼                      ▼
       [HIGH_STRESS]          [TREND_UP/DOWN]         [RANGING]
            │                      │                      │
            └──────────────┬───────┘──────────────────────┘
                           ▼
                  [ 5-Period EMA Smoothing ]
                           │
                           ▼
               [ 3-Period Hysteresis Duration Gate ]
                           │
        ┌──────────────┬───┴───────────┬──────────────┐
        ▼              ▼               ▼              ▼
   [TREND_UP]    [TREND_DOWN]      [RANGING]    [HIGH_STRESS]
 (Mult: 1.0x)    (Mult: 1.0x)    (Mult: 0.5x)   (Mult: 0.1x)
```

### Regime Scoring Factors

| Regime | Key Factors | Thresholds |
| :--- | :--- | :--- |
| **`HIGH_STRESS`** | Vol Ratio, Liquidation Rate, Spread Percentile, Funding Z, VPIN | Combined stress score > 0.65. VPIN > 0.85 → 0.2× capital multiplier |
| **`TREND_UP/DOWN`** | ADX-14, Hurst Exponent, Multi-Horizon Momentum Alignment | ADX > 25, Hurst > 0.55, Alignment > 60%. Direction via OFI + Mom |
| **`RANGING`** | Hurst, ADX-14, Momentum Alignment, Vol Ratio | Hurst < 0.45, ADX < 18, Alignment < 30%, Vol Ratio < 0.80 |

---

## 5. Information Coefficient (IC) Meta-Learner

The `EnsembleCombiner` dynamically aggregates the alpha signals by tracking rolling Pearson Information Coefficients ($IC$) against forward returns:

$$IC_i = \text{Corr}\left(S_{i, t}, R_{t+1}\right), \quad w_i = \frac{\max(0, IC_i)}{\sum_j \max(0, IC_j)}$$

$$S_{\text{ensemble}} = \frac{\sum_{i} w_i \cdot S_i}{\sum_{i} w_i}$$

The `SignalICMonitor` periodically recomputes weights over a configurable rolling window (default: 100 bars). Event-driven signals (PostLiquidationSnapBack, BasisPremium) use Bayesian ramp-up weighting: $w_{\text{adj}} = w \times \frac{n}{n + 30}$ to prevent premature full-weight allocation before sufficient observations. Continuous signals require 200+ evaluation samples before entering the ensemble.

---

## 6. Vectorized C++ Backtesting Engine

The backtesting engine is implemented directly in C++17 (`BacktestLoop`), completely eliminating Python interpreter overhead during multi-million bar simulations:

```mermaid
graph LR
    A[NumPy Contiguous Arrays: OHLCV, Signals, Timestamps] -->|Zero-Copy Pointer Bridge| B[C++ BacktestLoop]
    B --> C[Intra-Bar Open-Price Fill Simulator]
    B --> D[Dynamic Taker Fee Accounting]
    B --> E[Granular Basis-Point Slippage Engine]
    B --> F[Equity Curve & Trade Records]
```

### Backtest Engine Throughput Benchmarks

| Metric | Measured Result | Benchmark Significance |
| :--- | :--- | :--- |
| **Simulation Throughput** | **12,118,521 to 29,412,820 bars/sec** | Sub-second simulation over multi-year datasets |
| **Stress Test Volume** | **10,000,000 1-minute bars** | Full memory-safe contiguous execution |
| **Execution Runtime** | **0.34 to 0.82 seconds** | Direct C++ array iteration |
| **Simulated Executed Trades** | **2,497,938 to 2,550,348 fills** | Bar-by-bar fill constraints |
| **Fee Accounting** | **Taker: 5.0 bps** | Exact exchange VIP fee structure |
| **Slippage Accounting** | **1.0 bps per executed fill** | Institutional execution cost modeling |

---

## 7. Pre-Trade Risk Management & Safety

The `RiskEngine` enforces a mandatory **15-step deterministic pre-trade evaluation pipeline** before any order reaches the execution adapter:

```text
[ Target Signal ] ──► [ 1. Hard Circuit Breaker Check ]
                  ──► [ 2. Reduce-Only Position Check ]
                  ──► [ 3. Equity Sufficiency Check ]
                  ──► [ 4. Volatility-Adjusted Position Sizing ]
                  ──► [ 5. Maximum Order Size Cap ]
                  ──► [ 6. Maximum Open Orders Per Symbol ]
                  ──► [ 7. Bid-Ask Spread Anomaly Gate (< 50 bps) ]
                  ──► [ 8. Minimum Order Size Check ]
                  ──► [ 9. Minimum Notional Check ]
                  ──► [ 10. Daily Loss Limit Check ]
                  ──► [ 11. Gross Portfolio Notional Ceiling ]
                  ──► [ 12. Stale Data / Signal Age Gate (200ms) ]
                  ──► [ 13. Hedge Mode Position Side Assignment ]
                  ──► [ 14. Regime Compatibility Check ]
                  ──► [ 15. Maximum Leverage Verification (3x) ]
                  ──► [ APPROVED ORDER ROUTING ]
```

### Risk Subsystems

| Subsystem | Description |
| :--- | :--- |
| **4-Tier Circuit Breaker** | Transitions dynamically across `NORMAL` → `WARNING` (5% DD) → `REDUCE_ONLY` (10% DD) → `HARD_STOP` (15% DD) based on high-water mark drawdown tracking. Also triggers on 10+ consecutive execution errors. |
| **Volatility-Adjusted Position Sizing** | Blended RV (70% 4h + 30% 1h) with 20% annualized floor. Dollar risk = 1% equity ÷ blended vol × |signal|. |
| **Stale Order Manager** | Independent asyncio task polling every 5s. Auto-cancels orders exceeding configurable TTL (default: 60s). |
| **Transaction Cost Analysis (TCA)** | Monitors expected vs. actual fill prices. Tracks cumulative slippage in USD and basis points. |

---

## 8. Data Architecture & Persistence

```text
┌────────────────────────────────────────────────────────────────────────┐
│                        DATA PERSISTENCE STACK                          │
├──────────────────────┬──────────────────────────┬──────────────────────┤
│       DuckDB         │          Redis           │      PostgreSQL      │
│  (Embedded OLAP)     │    (In-Memory Bus)       │  (Relational Ledger) │
├──────────────────────┼──────────────────────────┼──────────────────────┤
│ • Vectorized tick    │ • Sub-millisecond        │ • Immutable trade    │
│   aggregations       │   feature sharing        │   audit records      │
│ • Local multi-GB     │ • Live order book state  │ • Realized PnL       │
│   feature caching    │ • Inter-process signals  │ • Position snapshots │
└──────────────────────┴──────────────────────────┴──────────────────────┘
```

## 9. Installation, Build & Reproduction

### Prerequisites
* **Python**: `3.11` or higher
* **C++ Compiler**: `C++17` compliant compiler (`GCC 9+`, `Clang 10+`, or `MSVC 2019+`)
* **Databases** *(Optional for backtesting, required for live)*: `Redis` & `PostgreSQL`

### 1. Build Native C++ Extensions
```bash
# Clone the repository
git clone https://github.com/Ayush-D2004/TradingBot.git
cd TradingBot

# Create and activate virtual environment
python -m venv bot
# Windows:
bot\Scripts\activate
# Linux/macOS:
source bot/bin/activate

# Install dependencies and build C++ binaries in-place
pip install -e .
python setup.py build_ext --inplace
```

### 2. Run Latency & Performance Benchmarks
```bash
python benchmark.py
```

### 3. Run Historical Simulation
```bash
python run_backtest.py
```

### 4. Run Live Trading
```bash
# Copy and configure environment variables
cp config/.env.example .env
# Edit .env with your Binance API credentials

python run_live.py
```

### 5. Run PyTest Test Suite
```bash
pytest tests/ -v
```