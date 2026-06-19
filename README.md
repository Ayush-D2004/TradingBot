# QuantBot: High-Performance Quantitative Trading Engine

## Executive Summary

QuantBot is an institutional-grade, low-latency quantitative trading system tailored for high-frequency cryptocurrency markets. By strictly separating high-level strategy orchestration from performance-critical computation, the system achieves maximum throughput and minimal execution latency. 

The architecture pairs a highly optimized **C++17 core engine** (handling tick-by-tick order book reconstruction and statistical computations) with an asynchronous **Python 3.11 orchestration layer** (managing I/O, data ingestion, and API execution).

---

## Table of Contents
1. [System Architecture](#system-architecture)
2. [Quantitative & Statistical Features](#quantitative--statistical-features)
3. [Vectorized Backtesting Engine](#vectorized-backtesting-engine)
4. [Data Management & Persistence](#data-management--persistence)
5. [Project Structure](#project-structure)
6. [Installation & Setup](#installation--setup)

---

## System Architecture

The core philosophy of QuantBot is to route all computationally intensive tasks—such as feature engineering and backtest simulations—into compiled C++ code, while retaining Python's rich ecosystem for data orchestration and API management.

```mermaid
graph TD
    subgraph Python Orchestration Layer
        A[WebSocket Data Feed] --> B(Async Ingestion Pipeline)
        B --> C{Orchestrator}
        C --> D[FastAPI / Trade Execution]
    end

    subgraph C++ Core Engine
        C <-->|PyBind11| E(Order Book Management)
        E --> F(Feature Engine)
        E --> G(Vectorized Backtester)
    end

    subgraph Data Layer
        C --> H[(DuckDB Analytics)]
        C --> I[(Redis Cache)]
        C --> J[(PostgreSQL)]
    end
```

### Component Responsibilities

| Component | Technology | Primary Role |
| :--- | :--- | :--- |
| **Computation Engine** | `C++17`, `PyBind11` | Mathematical derivations, feature generation, backtest loops. |
| **Asynchronous I/O** | `Python`, `asyncio` | Concurrent exchange connectivity, order routing, feed handlers. |
| **Persistent Storage** | `DuckDB`, `PostgreSQL` | Local tick-data querying and distributed state persistence. |
| **State Management** | `Redis` | In-memory cache for live trading state and feature sharing. |

---

## Quantitative & Statistical Features

At the core of the system is the `FeatureEngine`, which strictly computes complex microstructural and statistical signals in real-time.

*   **Microstructure Dynamics**: 
    *   **Order Flow Imbalance (OFI)**: Calculates instantaneous buying and selling pressure across multiple time windows.
    *   **Queue Imbalance & Microprice**: Evaluates liquidity depth and computes fair price deviations.
*   **Order Flow Toxicity**:
    *   **Volume-Synchronized Probability of Informed Trading (VPIN)**: Detects informed trading anomalies by dynamically grouping trades into volume-defined buckets rather than chronological time.
*   **Volatility & Trend Analysis**:
    *   **Realized Volatility**: Rolling 1-hour and 4-hour mathematical volatility derivations.
    *   **Hurst Exponent**: Quantifies the relative tendency of a time series either to regress strongly to the mean or to cluster in a direction.
    *   **Momentum Z-Scores**: Standardized momentum indicators scaling across micro-horizons to macroeconomic trends.

---

## Trading Strategies & Signal Generation

QuantBot utilizes an ensemble approach to signal generation, managed by a dynamic `RegimeClassifier`. The classifier continuously evaluates the market state (Trend Up, Trend Down, Ranging, High Stress) utilizing smoothed metrics like the Hurst Exponent, ADX, and liquidation volumes to filter and size strategy signals appropriately.

### Mean Reversion & Market Making
*   **Post-Liquidation Snap-Back**: Triggers exclusively outside of `HIGH_STRESS` cascades. Identifies extreme liquidation events coupled with relatively tight spreads, fading the cascade to capture immediate snap-back targets.
*   **VWAP Deviation Mean Reversion**: Active strictly during `RANGING` regimes. Fades extreme statistical deviations (Z-Scores > 1.5) from the Volume-Weighted Average Price.

### Momentum & Trend Following
*   **Regime-Filtered Momentum**: Engages only when a strong directional regime is confirmed (`TREND_UP` or `TREND_DOWN` with Hurst > 0.60). Scales position sizes dynamically using normalized 4-hour Momentum Z-Scores.
*   **Cross-Sectional Relative Momentum**: Evaluates relative strength across multiple assets concurrently, maintaining a market-neutral posture by buying top percentiles and shorting bottom percentiles.

### Market Structure & Arbitrage
*   **Pre-Funding Pressure**: Anticipates funding rate settlements in perpetual swaps. Scales into positions opposite to heavy funding payments just before the settlement window to capture funding decay.
*   **Basis Premium Convergence**: Captures anomalies between spot and futures markets when the basis Z-score exceeds extreme predefined thresholds.

### Divergence Detection
*   **Open Interest Divergence**: Detects market exhaustion or squeeze conditions by tracking discrepancies between short-term price action and Open Interest changes (e.g., price dropping while Open Interest drops indicates long capitulation).
*   **Cross-Asset Macro Divergence**: Incorporates external macroeconomic factors to act as an overriding overlay signal, safeguarding against systemic market shifts.

---

## Vectorized Backtesting Engine

The repository includes a custom-built, fully C++ driven `BacktestEngine`. Designed for absolute simulation integrity, the engine completely bypasses standard Python looping overhead.

> **Simulation Integrity Mechanisms**: 
> *   **Bar-by-Bar Precision**: Meticulous simulation of trade fills using historical bid/ask constraints.
> *   **Dynamic Cost Accounting**: Calculates granular taker/maker fees alongside mathematically simulated slippage (measured in basis points).
> *   **Risk-Adjusted Evaluations**: Outputs institutional-grade metrics, including Annualized Sharpe Ratio, Maximum Drawdown, and Gross/Net Returns.

---

## Data Management & Persistence

Handling high-frequency tick data requires robust, scalable data ingestion.

*   **DuckDB**: Utilized for its vectorized execution engine, allowing blazingly fast aggregations on local multi-gigabyte tick datasets.
*   **Redis**: Provides a low-latency bus for passing derived features between the ingestion services and the execution modules.
*   **PostgreSQL (asyncpg)**: Maintains the source-of-truth for executed trades, portfolio state, and historical system configurations.

---

## Project Structure

```text
quantbot/
├── cpp/
│   ├── include/          # C++ header definitions
│   ├── src/              # C++ implementation (Order Book, Feature Engine)
│   └── bindings/         # PyBind11 Python wrappers
├── quantbot/
│   ├── api/              # FastAPI endpoints
│   ├── backtest/         # Historical simulation orchestrators
│   ├── core/             # Base configurations and types
│   ├── data/             # Feed handlers and data normalizers
│   ├── execution/        # Trade execution and routing logic
│   ├── features/         # Python interfaces for C++ features
│   ├── persistence/      # DuckDB, Redis, and AsyncPG adapters
│   ├── risk/             # Pre-trade risk validations
│   └── strategy/         # Strategy implementation and signal generation
├── tests/                # PyTest suite
├── run_backtest.py       # Entry point for strategy simulation
├── run_live.py           # Entry point for live trading execution
└── setup.py              # Compilation and packaging instructions
```

---

## Installation & Setup

### Prerequisites

*   **Python**: Version 3.11 or higher.
*   **Compiler**: C++17 compatible compiler (e.g., GCC, Clang, or MSVC/MinGW on Windows).
*   **Databases**: Local installations of Redis and PostgreSQL are required for live execution.

### Compilation

Clone the repository and compile the C++ extensions using `setuptools` and `pybind11`:

```bash
# Clone the repository
git clone https://github.com/Ayush-D2004/TradingBot.git
cd TradingBot

# Install dependencies and build C++ binaries
pip install -e .
```

### Execution

To run a historical simulation utilizing mock data:

```bash
python run_backtest.py
```

To initialize the live trading engine:

```bash
python run_live.py
```

---

*Note: This software is intended for research and educational purposes. Trading cryptocurrency involves significant risk.*
