#include "order_book.hpp"
#include <cmath>
#include <chrono>

namespace quantbot {

OrderBook::OrderBook() : last_update_ns_(0) {}

void OrderBook::apply_snapshot(const std::vector<std::pair<double, double>>& bids, 
                               const std::vector<std::pair<double, double>>& asks) {
    std::unique_lock<std::shared_mutex> lock(mutex_);
    bids_.clear();
    asks_.clear();
    
    for (const auto& bid : bids) {
        if (bid.second > 0) bids_[bid.first] = bid.second;
    }
    for (const auto& ask : asks) {
        if (ask.second > 0) asks_[ask.first] = ask.second;
    }
    
    last_update_ns_ = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
}

void OrderBook::apply_delta(const std::vector<std::pair<double, double>>& bids, 
                            const std::vector<std::pair<double, double>>& asks) {
    std::unique_lock<std::shared_mutex> lock(mutex_);
    
    for (const auto& bid : bids) {
        if (bid.second == 0) {
            bids_.erase(bid.first);
        } else {
            bids_[bid.first] = bid.second;
        }
    }
    for (const auto& ask : asks) {
        if (ask.second == 0) {
            asks_.erase(ask.first);
        } else {
            asks_[ask.first] = ask.second;
        }
    }
    
    last_update_ns_ = std::chrono::duration_cast<std::chrono::nanoseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();
}

double OrderBook::get_bid(int level) const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    if (bids_.size() <= static_cast<size_t>(level)) return std::nan("");
    auto it = bids_.begin();
    std::advance(it, level);
    return it->first;
}

double OrderBook::get_ask(int level) const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    if (asks_.size() <= static_cast<size_t>(level)) return std::nan("");
    auto it = asks_.begin();
    std::advance(it, level);
    return it->first;
}

double OrderBook::get_bid_size(int level) const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    if (bids_.size() <= static_cast<size_t>(level)) return std::nan("");
    auto it = bids_.begin();
    std::advance(it, level);
    return it->second;
}

double OrderBook::get_ask_size(int level) const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    if (asks_.size() <= static_cast<size_t>(level)) return std::nan("");
    auto it = asks_.begin();
    std::advance(it, level);
    return it->second;
}

double OrderBook::get_midprice() const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    if (bids_.empty() || asks_.empty()) return std::nan("");
    return (bids_.begin()->first + asks_.begin()->first) / 2.0;
}

double OrderBook::get_microprice(int levels) const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    if (bids_.empty() || asks_.empty()) return std::nan("");
    
    double num = 0.0;
    double den = 0.0;
    
    auto it_bid = bids_.begin();
    auto it_ask = asks_.begin();
    
    for (int i = 0; i < levels; ++i) {
        if (it_bid != bids_.end() && it_ask != asks_.end()) {
            // microprice per level = (bid_price * ask_size + ask_price * bid_size) / (bid_size + ask_size)
            // generalized for multiple levels
            double bid_p = it_bid->first;
            double bid_s = it_bid->second;
            double ask_p = it_ask->first;
            double ask_s = it_ask->second;
            
            num += (bid_p * ask_s + ask_p * bid_s);
            den += (bid_s + ask_s);
            
            ++it_bid;
            ++it_ask;
        } else {
            break;
        }
    }
    
    if (den == 0.0) return std::nan("");
    return num / den;
}

double OrderBook::get_queue_imbalance(int levels) const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    double bid_vol = 0.0;
    double ask_vol = 0.0;
    
    auto it_bid = bids_.begin();
    for (int i = 0; i < levels && it_bid != bids_.end(); ++i, ++it_bid) {
        bid_vol += it_bid->second;
    }
    
    auto it_ask = asks_.begin();
    for (int i = 0; i < levels && it_ask != asks_.end(); ++i, ++it_ask) {
        ask_vol += it_ask->second;
    }
    
    if (bid_vol + ask_vol == 0.0) return std::nan("");
    return (bid_vol - ask_vol) / (bid_vol + ask_vol);
}

double OrderBook::get_spread_bps() const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    if (bids_.empty() || asks_.empty()) return std::nan("");
    double bid = bids_.begin()->first;
    double ask = asks_.begin()->first;
    double mid = (bid + ask) / 2.0;
    if (mid == 0.0) return std::nan("");
    return ((ask - bid) / mid) * 10000.0;
}

uint64_t OrderBook::get_last_update_ns() const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    return last_update_ns_;
}

bool OrderBook::is_valid() const {
    std::shared_lock<std::shared_mutex> lock(mutex_);
    if (bids_.empty() || asks_.empty()) return false;
    return bids_.begin()->first < asks_.begin()->first;
}

} // namespace quantbot
