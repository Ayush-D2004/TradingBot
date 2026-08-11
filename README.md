# QuantBot: High-Performance Quantitative Trading Engine

## Executive Summary

QuantBot is an institutional-grade, low-latency quantitative trading and simulation engine engineered for high-frequency cryptocurrency derivative markets. The system cleanly separates compute-intensive microstructural calculations from asynchronous I/O and orchestration by pairing a compiled **C++17 core engine** with an asynchronous **Python 3.11 orchestration layer** via zero-copy **PyBind11** bridges.

---

## Table of Contents
1. [System Architecture](#system-architecture)
2. [Empirical Latency & Performance Benchmarks](#empirical-latency--performance-benchmarks)
3. [Quantitative Strategies & Alpha Generation](#quantitative-strategies--alpha-generation)
4. [Market Regime Classification Engine](#market-regime-classification-engine)
5. [Information Coefficient (IC) Meta-Learner](#information-coefficient-ic-meta-learner)
6. [Vectorized C++ Backtesting Engine](#vectorized-c-backtesting-engine)
7. [Pre-Trade Risk Management & Safety](#pre-trade-risk-management--safety)
8. [Data Architecture & Persistence](#data-architecture--persistence)
9. [Project Directory Structure](#project-directory-structure)
10. [Installation, Build & Reproduction](#installation-build--reproduction)

---

## 1. System Architecture

QuantBot's design philosophy guarantees that tick-level order book management, rolling mathematical features, and backtest matching loops execute natively in compiled C++17 with contiguous memory allocation, while Python handles network feeds, trade routing, and distributed state.

```mermaid
graph TB
    subgraph Ingestion & Networking [Async Python 3.11]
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
        RC --> SE[SignalEngine: 8 Alpha Strategies]
        SE --> EC[EnsembleCombiner: Rolling IC-IR Weighted]
        EC --> RM[15-Step Pre-Trade Risk Engine]
    end

    subgraph Persistence & State Layer
        Router --> DUCK[(DuckDB Columnar Tick Cache)]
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
| **Asynchronous I/O** | `Python 3.11`, `asyncio`, `aiohttp` | Multi-stream WebSocket multiplexing, order lifecycle tracking, JSON-RPC parsing. |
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
| **Full Signal Engine (8 Alphas + Regime)** | 50,000 evaluations | **81,675 /s** | 12.24 µs | **10.40 µs** | 14.60 µs | 17.90 µs | **47.70 µs** | 113.80 µs |
| **C++ Full Feature Vector (`compute_all`)** | 50,000 snapshots | **10,958 /s** | 91.26 µs | **86.10 µs** | 110.80 µs | 120.70 µs | **152.00 µs** | 284.15 µs |

---

## 3. Quantitative Strategies & Alpha Generation

QuantBot deploys an ensemble of **8 specialized alpha streams** designed to capture microstructural imbalances, statistical dislocations, and market-structure anomalies:

```mermaid
graph LR
    subgraph Market Regimes
        RU[TREND_UP]
        RD[TREND_DOWN]
        RR[RANGING]
        RS[HIGH_STRESS]
    end

    subgraph 8 Alpha Strategies
        S1[Post-Liquidation Snap-Back]
        S2[VWAP Deviation Reversion]
        S3[Regime-Filtered Momentum]
        S4[Cross-Sectional Relative Mom]
        S5[Pre-Funding Rate Pressure]
        S6[Basis Premium Convergence]
        S7[Open Interest Divergence]
        S8[Macro Cross-Asset Divergence]
    end

    RU & RD --> S3
    RU & RD --> S4
    RR --> S2
    RR --> S6
    RS -.->|Filter Out / Disarm| S1
    S1 & S2 & S3 & S4 & S5 & S6 & S7 & S8 --> Ensemble[IC-Weighted Ensemble Combiner]
```

### Strategy Mathematical Formulations

#### 1. Post-Liquidation Snap-Back (`PostLiquidationSnapBackSignal`)
* **Category**: Microstructure Liquidity Shock / Mean Reversion
* **Target Regime**: Non-stress environments (`RANGING`, `TREND`)
* **Mathematical Formulation**:
  Identifies cascade overshoots when 5-minute liquidation volume exceeds $\$2\text{M}$ while bid-ask spread remains tight ($\text{spread} < 20\text{ bps}$) and volatility ratio $\text{VR} < 2.5$:
  $$\text{Target Price} = P_{\text{micro}} \cdot \left(1.0 + \text{Direction} \times 0.003\right)$$
  Fades the cascade with a $+30\text{ bps}$ target and a strict 30-minute expiry timeout.

#### 2. VWAP Deviation Mean Reversion (`VWAPDeviationMeanReversionSignal`)
* **Category**: Statistical Arbitrage
* **Target Regime**: Active strictly during `RANGING` regimes
* **Mathematical Formulation**:
  Computes the normalized Z-score of microprice deviation from Volume-Weighted Average Price:
  $$Z_{\text{VWAP}} = \frac{P_t - \text{VWAP}_t}{\sigma_{\text{VWAP}}}$$
  $$S = -\text{clamp}\left(\frac{Z_{\text{VWAP}}}{3.0}, -1.0, 1.0\right) \quad \text{for } |Z_{\text{VWAP}}| > 1.5$$

#### 3. Regime-Filtered Momentum (`RegimeFilteredMomentumSignal`)
* **Category**: Trend Following
* **Target Regime**: `TREND_UP` / `TREND_DOWN`
* **Mathematical Formulation**:
  Engages only when the Hurst Exponent $H > 0.60$ (confirming persistent long-memory dynamics). Normalizes 4-hour momentum by realized volatility:
  $$Z_{\text{mom}} = \frac{\ln(P_t / P_{t-240})}{\text{RV}_{4h}}, \quad S = \text{clamp}\left(\frac{Z_{\text{mom}}}{3.0}, -1.0, 1.0\right)$$

#### 4. Cross-Sectional Relative Momentum (`CrossSectionalRelativeMomentumSignal`)
* **Category**: Market-Neutral Factor
* **Target Regime**: All Regimes (Universe-Wide)
* **Mathematical Formulation**:
  Ranks assets across the trading universe by rolling returns and maps them into percentile ranks:
  $$S_i = 2.0 \cdot (\text{Percentile}_i - 0.5) \in [-1.0, 1.0]$$
  Maintains market neutrality by longing the top quintile and shorting the bottom quintile.

#### 5. Pre-Funding Rate Pressure (`PreFundingPressureSignal`)
* **Category**: Market Structure / Carry Decay
* **Target Regime**: All Regimes (Excl. High Stress)
* **Mathematical Formulation**:
  Exploits perpetual swap funding rate settlements over the window $t \in [-15\text{m}, +45\text{m}]$:
  $$\text{Decay Factor}(t) = \max\left(0, \frac{t_{\text{mins}} + 15}{25}\right) \quad \text{for } t_{\text{mins}} < 10$$
  Positions opposite to heavy funding payments ($|Z_{\text{funding}}| > 1.5$) to capture settlement pressure.

#### 6. Basis Premium Convergence (`BasisPremiumSignal`)
* **Category**: Cash & Carry / Spot-Futures Arbitrage
* **Target Regime**: `RANGING`
* **Mathematical Formulation**:
  Measures the annualized basis spread between perpetual futures and spot index:
  $$\text{Basis Z-Score} = \frac{\text{Basis}_t - \mu_{\text{basis}}}{\sigma_{\text{basis}}}$$
  Generates mean-reverting convergence orders when $|Z_{\text{basis}}| > 2.0$.

#### 7. Open Interest (OI) Divergence (`OpenInterestDivergenceSignal`)
* **Category**: Positioning & Flow Dynamics
* **Mathematical Formulation**:
  Tracks 5-minute price deltas against 5-minute open interest deltas:
  $$\Delta P > 0 \land \Delta\text{OI} < 0 \implies S = -0.5 \quad \text{(Long Exhaustion / Liquidation)}$$
  $$\Delta P < 0 \land \Delta\text{OI} < 0 \implies S = +0.5 \quad \text{(Short Covering Squeeze)}$$

#### 8. Cross-Asset Macro Divergence (`CrossAssetMacroDivergenceSignal`)
* **Category**: Systemic Risk Overlay
* **Mathematical Formulation**:
  Ingests external macro risk indices and rate expectations to dynamically scale or hedge directional exposure:
  $$S = \text{clamp}(\text{Macro Divergence}, -1.0, 1.0)$$

---

## 4. Market Regime Classification Engine

To prevent false signals and avoid costly regime-switching whipsaws, the `RegimeClassifier` employs a continuous multi-factor scoring model coupled with **Exponential State Smoothing** and **Hysteresis Duration Gating**:

$$\text{Smoothed State}_t = (1 - \alpha) \cdot \text{Smoothed State}_{t-1} + \alpha \cdot \text{Raw Score}_t \quad (\alpha = \tfrac{2}{5+1} = 0.333)$$

```text
[ Raw Factors: Hurst, ADX-14, Mom Alignment, Vol Ratio, Liquidation Rate ]
                                   │
                                   ▼
                    [ Deterministic Regime Scoring ]
                                   │
                                   ▼
                      [ 5-Period EMA Smoothing ]
                                   │
                                   ▼
                 [ 3-Period Hysteresis Duration Gate ]
                                   │
        ┌──────────────┬───────────┴───────────┬──────────────┐
        ▼              ▼                       ▼              ▼
   [TREND_UP]    [TREND_DOWN]              [RANGING]    [HIGH_STRESS]
 (Mult: 1.0x)    (Mult: 1.0x)            (Mult: 0.5x)   (Mult: 0.1x)
```

* **`HIGH_STRESS`**: Volatility ratio $> 2.0$, 5-minute liquidations $> \$5\text{M}$, or spread percentile $> 90\%$. Disarms aggressive strategies and scales capital to $0.1\times$.
* **`TREND_UP` / `TREND_DOWN`**: $\text{ADX}_{14} > 25$, Hurst $H > 0.55$, and multi-horizon momentum alignment $> 80\%$. Direction resolved via Order Flow Imbalance ($\text{OFI}_{5m}$).
* **`RANGING`**: Hurst $H < 0.45$, $\text{ADX}_{14} < 18$, and Volatility Ratio $< 0.80$.

---

## 5. Information Coefficient (IC) Meta-Learner

The `EnsembleCombiner` dynamically aggregates the 8 alpha signals by tracking rolling Pearson Information Coefficients ($IC$) and Information Ratios ($IR$) against forward returns:

$$IC_i = \text{Corr}\left(S_{i, t}, R_{t+1}\right), \quad w_i = \frac{\max(0, IC_i)}{\sum_j \max(0, IC_j)}$$

$$S_{\text{ensemble}} = \frac{\sum_{i} w_i \cdot S_i}{\sum_{i} w_i}$$

Decayed or anti-correlated signals are clamped to zero weight, ensuring capital dynamically concentrates in currently predictive alpha streams.

---

## 6. Vectorized C++ Backtesting Engine

The backtesting engine is implemented directly in C++17 (`BacktestLoop`), completely eliminating Python interpreter overhead during multi-million bar simulations:

```mermaid
graph LR
    A[NumPy Contiguous Arrays: OHLCV, Signals, Timestamps] -->|Zero-Copy Pointer Bridge| B[C++ BacktestLoop]
    B --> C[Intra-Bar High/Low Bid-Ask Fill Simulator]
    B --> D[Dynamic Maker/Taker Fee Accounting]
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
| **Fee Accounting** | **Maker (-1.0 bps) / Taker (+4.0 bps)** | Exact exchange VIP fee structure |
| **Slippage Accounting** | **1.0 bps per executed fill** | Institutional execution cost modeling |

---

## 7. Pre-Trade Risk Management & Safety

The `RiskEngine` enforces a mandatory **15-step deterministic pre-trade evaluation pipeline** before any order reaches the execution adapter:

```text
[ Target Signal ] ──► [ 1. Hard Circuit Breaker Check ]
                  ──► [ 2. Daily Drawdown Ceiling Check ]
                  ──► [ 3. Symbol Maximum Open Orders Cap ]
                  ──► [ 4. Gross Portfolio Notional Ceiling ]
                  ──► [ 5. Bid-Ask Spread Anomaly Gate (< 50 bps) ]
                  ──► [ 6. Realized Volatility / ATR Position Sizing ]
                  ──► [ 7. Minimum / Maximum Order Size Bounds ]
                  ──► [ 8. Stale Order Manager Auto-Sweep ]
                  ──► [ APPROVED ORDER ROUTING ]
```

* **4-Tier Circuit Breaker**: Transitions dynamically across `NORMAL` $\to$ `WARNING` $\to$ `REDUCE_ONLY` $\to$ `HARD_STOP` based on high-water mark drawdown tracking.
* **Volatility-Adjusted Position Sizing**: Scales order sizing inversely with rolling realized volatility using fractional Kelly sizing.
* **Stale Order Management & TCA**: Automatically sweeps expired limit orders exceeding time-in-force thresholds and logs Transaction Cost Analysis (TCA) against arrival prices.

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

---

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

### 4. Run PyTest Test Suite
```bash
pytest tests/ -v
```