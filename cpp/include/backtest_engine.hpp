#pragma once

#include <vector>
#include <cstdint>
#include <string>

namespace quantbot {

struct BacktestTrade {
    uint64_t open_time;
    uint64_t close_time;
    double entry_price;
    double exit_price;
    int side; // 1 for LONG, -1 for SHORT
    double pnl;
    double fees;
};

struct BacktestResult {
    std::vector<double> equity_curve;
    std::vector<BacktestTrade> trades;
    double total_fees;
    double total_slippage;
};

class BacktestLoop {
public:
    BacktestLoop();

    // Runs backtest using pre-computed signals array
    BacktestResult run(
        const double* open,
        const double* high,
        const double* low,
        const double* close,
        const double* volume,
        const uint64_t* timestamps,
        const double* signals, // pre-computed signals [-1.0 to 1.0]
        size_t n_bars,
        double initial_capital,
        double maker_fee,
        double taker_fee,
        double slippage_bps
    );
};

} // namespace quantbot
