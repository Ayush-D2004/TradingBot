#pragma once

#include <cstdint>
#include <vector>
#include <cmath>

namespace quantbot {

struct TradeRecord {
    uint64_t timestamp_ns;
    double price;
    double quantity;
    int8_t side;
};

struct FeatureSnapshot {
    double rv_1h;
    double rv_4h;
    double vol_ratio;
    double ofi_1m;
    double ofi_5m;
    double queue_imbalance;
    double microprice;
    double spread_bps;
    double hurst;
    double adx_14;
    double mom_z_1h;
    double mom_z_4h;
    double mom_z_24h;
    double funding_rate;
    double funding_z;
    double liquidation_rate_5m;
    double spread_percentile;
};

class FeatureEngine {
private:
    std::vector<TradeRecord> trades_;
    size_t head_;
    size_t count_;
    size_t capacity_;

public:
    explicit FeatureEngine(size_t capacity = 100000);

    void push_trade(uint64_t ts_ns, double price, double qty, int8_t side);
    
    double compute_ofi(uint64_t window_ns, uint64_t as_of_ns) const;
    double compute_vpin(uint64_t window_ns, int n_buckets, uint64_t as_of_ns) const;
    
    // For these, data is usually passed from Python or kept updated via klines
    static double compute_realized_vol(const double* log_returns, int n);
    static double compute_hurst(const double* prices, int n);
    static double compute_adx(const double* high, const double* low, const double* close, int n, int period);

    // Python calls this with all the necessary external arrays to get the full snapshot
    FeatureSnapshot compute_all(
        uint64_t as_of_ns,
        const double* closes_1m, int n_closes,
        const double* high_1m, const double* low_1m,
        double queue_imbalance,
        double microprice,
        double spread_bps,
        double funding_rate,
        double funding_z,
        double liquidation_rate_5m,
        double spread_percentile
    ) const;
};

} // namespace quantbot
