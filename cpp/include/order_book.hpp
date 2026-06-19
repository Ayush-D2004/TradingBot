#pragma once

#include <map>
#include <vector>
#include <shared_mutex>
#include <mutex>
#include <cstdint>

namespace quantbot {

class OrderBook {
private:
    std::map<double, double, std::greater<double>> bids_;
    std::map<double, double> asks_;
    mutable std::shared_mutex mutex_;
    uint64_t last_update_ns_;

public:
    OrderBook();

    void apply_snapshot(const std::vector<std::pair<double, double>>& bids, 
                        const std::vector<std::pair<double, double>>& asks);
    
    void apply_delta(const std::vector<std::pair<double, double>>& bids, 
                     const std::vector<std::pair<double, double>>& asks);

    double get_bid(int level = 0) const;
    double get_ask(int level = 0) const;
    
    double get_bid_size(int level = 0) const;
    double get_ask_size(int level = 0) const;

    double get_midprice() const;
    double get_microprice(int levels = 5) const;
    double get_queue_imbalance(int levels = 5) const;
    double get_spread_bps() const;
    
    uint64_t get_last_update_ns() const;
    bool is_valid() const;
};

} // namespace quantbot
