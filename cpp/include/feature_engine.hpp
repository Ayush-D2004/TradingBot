#pragma once

#include <cstdint>
#include <vector>
#include <deque>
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
    double midprice;
    double spread_bps;
    double vpin;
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
    
    struct OFIEvent {
        uint64_t timestamp_ns;
        double e_n;
    };
    std::vector<OFIEvent> ofi_events_;
    size_t ofi_head_;
    size_t ofi_count_;
    double prev_bid_p_;
    double prev_bid_q_;
    double prev_ask_p_;
    double prev_ask_q_;

    size_t capacity_;


    struct VPINBucket {
        double buy_vol = 0.0;
        double sell_vol = 0.0;
        double total_vol = 0.0;
    };
    std::deque<VPINBucket> completed_vpin_buckets_;
    VPINBucket current_vpin_bucket_;
    double vpin_window_vol_ = 0.0;
    size_t vpin_tail_idx_ = 0;
    size_t vpin_head_idx_ = 0;
    
    double ema_rv_1h_480_ = 0.0;
    int last_n_closes_ = 0;

public:
    explicit FeatureEngine(size_t capacity = 100000);

    void push_trade(uint64_t ts_ns, double price, double qty, int8_t side);
    void push_quote(uint64_t ts_ns, double bid_p, double bid_q, double ask_p, double ask_q);
    
    double compute_ofi_l2(uint64_t window_ns, uint64_t as_of_ns) const;
    double compute_ofi(uint64_t window_ns, uint64_t as_of_ns) const;
    double compute_vpin(uint64_t window_ns, int n_buckets, uint64_t as_of_ns);
    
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
        double midprice,
        double spread_bps,
        double funding_rate,
        double funding_z,
        double liquidation_rate_5m,
        double spread_percentile
    );
};

} // namespace quantbot
