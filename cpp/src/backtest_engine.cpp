#include "backtest_engine.hpp"
#include <cmath>
#include <algorithm>

namespace quantbot {

BacktestLoop::BacktestLoop() {}

BacktestResult BacktestLoop::run(
    const double* open,
    const double* high,
    const double* low,
    const double* close,
    const double* volume,
    const uint64_t* timestamps,
    const double* signals,
    size_t n_bars,
    double initial_capital,
    double maker_fee,
    double taker_fee,
    double slippage_bps
) {
    BacktestResult result;
    result.equity_curve.reserve(n_bars);
    result.total_fees = 0.0;
    result.total_slippage = 0.0;
    
    double equity = initial_capital;
    int current_position = 0; // 0: flat, 1: long, -1: short
    double entry_price = 0.0;
    uint64_t entry_time = 0;
    double current_quantity = 0.0;
    
    for (size_t i = 0; i < n_bars; ++i) {
        double current_close = close[i];
        // Execute on open[i] using the signal generated at the end of bar i-1
        double current_signal = (i > 0) ? signals[i - 1] : 0.0;
        
        // Simple logic: if signal > 0.5 go long, < -0.5 go short, else hold/exit
        int desired_position = 0;
        if (current_signal > 0.3) desired_position = 1;
        else if (current_signal < -0.3) desired_position = -1;
        else desired_position = 0;
        
        if (current_position != desired_position) {
            // Close existing position
            if (current_position != 0) {
                double exit_price = open[i]; // Execute at open of next bar (simplified, assuming we look at previous bar close signal)
                if (i > 0) exit_price = open[i]; 
                
                // Slippage and fee on exit (taker)
                double slip = exit_price * (slippage_bps / 10000.0);
                exit_price = current_position == 1 ? exit_price - slip : exit_price + slip;
                
                double notional = current_quantity * exit_price;
                double fee = notional * taker_fee;
                
                double pnl = (exit_price - entry_price) * current_quantity * current_position;
                equity += (pnl - fee);
                
                result.total_fees += fee;
                result.total_slippage += (slip * current_quantity);
                
                BacktestTrade trade;
                trade.open_time = entry_time;
                trade.close_time = timestamps[i];
                trade.entry_price = entry_price;
                trade.exit_price = exit_price;
                trade.side = current_position;
                trade.pnl = pnl;
                trade.fees = fee; // Note: simplified, should include entry fee too
                
                result.trades.push_back(trade);
                
                current_position = 0;
                current_quantity = 0.0;
            }
            
            // Open new position
            if (desired_position != 0) {
                double fill_price = open[i];
                double slip = fill_price * (slippage_bps / 10000.0);
                fill_price = desired_position == 1 ? fill_price + slip : fill_price - slip;
                
                // Risk 10% of equity per trade for simplicity in this loop
                double notional = equity * 0.10;
                double qty = notional / fill_price;
                
                double fee = notional * taker_fee;
                equity -= fee;
                
                result.total_fees += fee;
                result.total_slippage += (slip * qty);
                
                current_position = desired_position;
                entry_price = fill_price;
                current_quantity = qty;
                entry_time = timestamps[i];
            }
        }
        
        // MTM equity
        double mtm_pnl = 0.0;
        if (current_position != 0) {
            mtm_pnl = (current_close - entry_price) * current_quantity * current_position;
        }
        result.equity_curve.push_back(equity + mtm_pnl);
    }
    
    // Close at end if open
    if (current_position != 0) {
        double exit_price = close[n_bars - 1];
        double slip = exit_price * (slippage_bps / 10000.0);
        exit_price = current_position == 1 ? exit_price - slip : exit_price + slip;
        
        double notional = current_quantity * exit_price;
        double fee = notional * taker_fee;
        
        double pnl = (exit_price - entry_price) * current_quantity * current_position;
        equity += (pnl - fee);
        
        BacktestTrade trade;
        trade.open_time = entry_time;
        trade.close_time = timestamps[n_bars - 1];
        trade.entry_price = entry_price;
        trade.exit_price = exit_price;
        trade.side = current_position;
        trade.pnl = pnl;
        trade.fees = fee;
        
        result.trades.push_back(trade);
    }
    
    return result;
}

} // namespace quantbot
