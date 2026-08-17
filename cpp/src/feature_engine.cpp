#include "feature_engine.hpp"
#include <algorithm>
#include <numeric>
#include <stdexcept>

namespace quantbot {

FeatureEngine::FeatureEngine(size_t capacity) 
    : head_(0), count_(0), capacity_(capacity),
      ofi_head_(0), ofi_count_(0),
      prev_bid_p_(0), prev_bid_q_(0), prev_ask_p_(0), prev_ask_q_(0),
      vpin_window_vol_(0), vpin_tail_idx_(0), vpin_head_idx_(0), ema_rv_1h_480_(0), last_n_closes_(0) {
    trades_.resize(capacity_);
    ofi_events_.resize(capacity_);
}

void FeatureEngine::push_trade(uint64_t ts_ns, double price, double qty, int8_t side) {
    if (count_ == capacity_) {
        if (vpin_tail_idx_ == head_) {
            vpin_window_vol_ -= trades_[head_].quantity;
            vpin_tail_idx_ = (vpin_tail_idx_ + 1) % capacity_;
        }
        if (vpin_head_idx_ == head_) {
            vpin_head_idx_ = (vpin_head_idx_ + 1) % capacity_;
        }
    }
    trades_[head_] = {ts_ns, price, qty, side};
    vpin_window_vol_ += qty;
    head_ = (head_ + 1) % capacity_;
    if (count_ < capacity_) {
        count_++;
    }
}

void FeatureEngine::push_quote(uint64_t ts_ns, double bid_p, double bid_q, double ask_p, double ask_q) {
    if (prev_bid_p_ > 0.0 && prev_ask_p_ > 0.0) {
        double e_n = 0.0;
        if (bid_p >= prev_bid_p_) e_n += bid_q;
        if (bid_p <= prev_bid_p_) e_n -= prev_bid_q_;
        if (ask_p <= prev_ask_p_) e_n -= ask_q;
        if (ask_p >= prev_ask_p_) e_n += prev_ask_q_;
        
        ofi_events_[ofi_head_] = {ts_ns, e_n};
        ofi_head_ = (ofi_head_ + 1) % capacity_;
        if (ofi_count_ < capacity_) ofi_count_++;
    }
    prev_bid_p_ = bid_p;
    prev_bid_q_ = bid_q;
    prev_ask_p_ = ask_p;
    prev_ask_q_ = ask_q;
}

double FeatureEngine::compute_ofi(uint64_t window_ns, uint64_t as_of_ns) const {
    if (count_ == 0) return std::nan("");
    
    double buy_vol = 0.0;
    double sell_vol = 0.0;
    
    // Iterate backwards
    size_t start_idx = (head_ == 0) ? capacity_ - 1 : head_ - 1;
    size_t curr_idx = start_idx;
    
    for (size_t i = 0; i < count_; ++i) {
        const auto& trade = trades_[curr_idx];
        if (as_of_ns > trade.timestamp_ns && (as_of_ns - trade.timestamp_ns) > window_ns) {
            break; // Gone past the window
        }
        
        if (trade.side > 0) buy_vol += trade.quantity;
        else if (trade.side < 0) sell_vol += trade.quantity;
        
        if (curr_idx == 0) curr_idx = capacity_ - 1;
        else curr_idx--;
    }
    
    double total_vol = buy_vol + sell_vol;
    if (total_vol == 0.0) return std::nan("");
    
    return (buy_vol - sell_vol) / total_vol;
}

double FeatureEngine::compute_ofi_l2(uint64_t window_ns, uint64_t as_of_ns) const {
    if (ofi_count_ == 0) return std::nan("");
    double sum_e = 0.0;
    
    size_t curr_idx = (ofi_head_ == 0) ? capacity_ - 1 : ofi_head_ - 1;
    for (size_t i = 0; i < ofi_count_; ++i) {
        const auto& evt = ofi_events_[curr_idx];
        if (as_of_ns > evt.timestamp_ns && (as_of_ns - evt.timestamp_ns) > window_ns) {
            break;
        }
        sum_e += evt.e_n;
        if (curr_idx == 0) curr_idx = capacity_ - 1;
        else curr_idx--;
    }
    return sum_e;
}

double FeatureEngine::compute_vpin(uint64_t window_ns, int n_buckets, uint64_t as_of_ns) {
    if (count_ == 0 || n_buckets <= 0) return std::nan("");
    
    while (vpin_tail_idx_ != head_) {
        const auto& trade = trades_[vpin_tail_idx_];
        if (as_of_ns > trade.timestamp_ns && (as_of_ns - trade.timestamp_ns) > window_ns) {
            vpin_window_vol_ -= trade.quantity;
            vpin_tail_idx_ = (vpin_tail_idx_ + 1) % capacity_;
        } else {
            break;
        }
    }
    
    double bucket_vol = (vpin_window_vol_ > 0) ? (vpin_window_vol_ / n_buckets) : 1e-9;
    
    while (vpin_head_idx_ != head_) {
        const auto& trade = trades_[vpin_head_idx_];
        
        double rem = trade.quantity;
        while (rem > 0) {
            double fill = std::min(rem, bucket_vol - current_vpin_bucket_.total_vol);
            if (trade.side > 0) current_vpin_bucket_.buy_vol += fill;
            else current_vpin_bucket_.sell_vol += fill;
            
            current_vpin_bucket_.total_vol += fill;
            rem -= fill;
            
            if (current_vpin_bucket_.total_vol >= bucket_vol - 1e-9) {
                completed_vpin_buckets_.push_back(current_vpin_bucket_);
                if (completed_vpin_buckets_.size() > (size_t)n_buckets) {
                    completed_vpin_buckets_.pop_front();
                }
                current_vpin_bucket_ = VPINBucket();
            }
        }
        vpin_head_idx_ = (vpin_head_idx_ + 1) % capacity_;
    }
    
    if (completed_vpin_buckets_.empty()) return std::nan("");
    
    double imbalance_sum = 0.0;
    double total_bucket_vol = 0.0;
    for (const auto& b : completed_vpin_buckets_) {
        imbalance_sum += std::abs(b.buy_vol - b.sell_vol);
        total_bucket_vol += b.total_vol;
    }
    
    return imbalance_sum / total_bucket_vol;
}

double FeatureEngine::compute_realized_vol(const double* log_returns, int n) {
    if (n < 2) return std::nan("");
    double sum_sq = 0.0;
    for (int i = 0; i < n; ++i) {
        sum_sq += log_returns[i] * log_returns[i];
    }
    // Annualization assuming 1-min bars: 365 * 24 * 60 = 525600
    return std::sqrt(sum_sq * 525600.0 / n);
}

double FeatureEngine::compute_hurst(const double* prices, int n) {
    if (n < 60) return std::nan("");
    
    int N = n - 1;
    std::vector<double> log_ret(N);
    for (int i = 0; i < N; ++i) {
        log_ret[i] = std::log(prices[i + 1] / prices[i]);
    }
    
    auto calc_rs = [&](int start, int length) -> double {
        double mean = 0.0;
        for (int i = start; i < start + length; ++i) {
            mean += log_ret[i];
        }
        mean /= length;
        
        double sum_y = 0.0, sum_sq_dev = 0.0;
        double max_z = 0.0, min_z = 0.0;
        
        for (int i = start; i < start + length; ++i) {
            double y = log_ret[i] - mean;
            sum_y += y;
            if (sum_y > max_z) max_z = sum_y;
            if (sum_y < min_z) min_z = sum_y;
            sum_sq_dev += y * y;
        }
        
        double R = max_z - min_z;
        double S = std::sqrt(sum_sq_dev / length);
        if (S == 0.0) return 0.0;
        return R / S;
    };
    
    // Scale 1: Full N
    double rs_full = calc_rs(0, N);
    
    // Scale 2: N/2
    int half_N = N / 2;
    double rs_half1 = calc_rs(0, half_N);
    double rs_half2 = calc_rs(half_N, half_N);
    double rs_half = (rs_half1 + rs_half2) / 2.0;
    
    if (rs_full <= 0.0 || rs_half <= 0.0) return std::nan("");
    
    // H = (log(RS_N) - log(RS_{N/2})) / (log(N) - log(N/2))
    return (std::log(rs_full) - std::log(rs_half)) / std::log(2.0);
}

double FeatureEngine::compute_adx(const double* high, const double* low, const double* close, int n, int period) {
    if (n < period * 2) return std::nan("");
    
    std::vector<double> tr(n), p_dm(n), n_dm(n);
    tr[0] = high[0] - low[0];
    p_dm[0] = 0;
    n_dm[0] = 0;
    
    for (int i = 1; i < n; ++i) {
        double hl = high[i] - low[i];
        double hc = std::abs(high[i] - close[i - 1]);
        double lc = std::abs(low[i] - close[i - 1]);
        tr[i] = std::max({hl, hc, lc});
        
        double up_move = high[i] - high[i - 1];
        double down_move = low[i - 1] - low[i];
        
        if (up_move > down_move && up_move > 0) p_dm[i] = up_move;
        else p_dm[i] = 0;
        
        if (down_move > up_move && down_move > 0) n_dm[i] = down_move;
        else n_dm[i] = 0;
    }
    
    auto smoothed_tr = tr[period];
    auto smoothed_pdm = p_dm[period];
    auto smoothed_ndm = n_dm[period];
    
    double atr = std::accumulate(tr.begin() + 1, tr.begin() + period + 1, 0.0) / period;
    double smoothed_pdm_sum = std::accumulate(p_dm.begin() + 1, p_dm.begin() + period + 1, 0.0) / period;
    double smoothed_ndm_sum = std::accumulate(n_dm.begin() + 1, n_dm.begin() + period + 1, 0.0) / period;
    
    std::vector<double> dx(n, 0.0);
    
    for (int i = period + 1; i < n; ++i) {
        atr = (atr * (period - 1) + tr[i]) / period;
        smoothed_pdm_sum = (smoothed_pdm_sum * (period - 1) + p_dm[i]) / period;
        smoothed_ndm_sum = (smoothed_ndm_sum * (period - 1) + n_dm[i]) / period;
        
        double pdi = 100 * (smoothed_pdm_sum / atr);
        double ndi = 100 * (smoothed_ndm_sum / atr);
        double di_diff = std::abs(pdi - ndi);
        double di_sum = pdi + ndi;
        
        if (di_sum > 0) {
            dx[i] = 100 * (di_diff / di_sum);
        }
    }
    
    double adx = std::accumulate(dx.begin() + period + 1, dx.begin() + 2 * period + 1, 0.0) / period;
    for (int i = 2 * period + 1; i < n; ++i) {
        adx = (adx * (period - 1) + dx[i]) / period;
    }
    
    return adx;
}

FeatureSnapshot FeatureEngine::compute_all(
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
) {
    FeatureSnapshot snap;
    
    // Log returns up to n_closes
    std::vector<double> log_ret;
    if (n_closes > 1) {
        log_ret.reserve(n_closes - 1);
        for (int i = 0; i < n_closes - 1; ++i) {
            log_ret.push_back(std::log(closes_1m[i + 1] / closes_1m[i]));
        }
    }

    snap.rv_1h = (n_closes >= 61) ? compute_realized_vol(log_ret.data() + log_ret.size() - 60, 60) : std::nan("");
    snap.rv_4h = (n_closes >= 241) ? compute_realized_vol(log_ret.data() + log_ret.size() - 240, 240) : std::nan("");
    
    // EMA(rv_1h, 480) requires doing a rolling EMA. To keep compute_all pure, we just use a simplified approximation 
    // or rely on Python to maintain the EMA and pass it in. For now, assuming Python does EMA. 
    // Actually, spec: vol_ratio = rv_1h / EMA(rv_1h, 480 bars). If we want to do it in C++, we need 480+ history of rv_1h.
    // We will just leave vol_ratio as NaN and let Python fill it, or compute it if n_closes > 480 + 60.
    if (n_closes > 480 + 60) {
        if (ema_rv_1h_480_ == 0.0) {
            double ema = 0.0;
            double alpha = 2.0 / (480.0 + 1.0);
            for(int i = n_closes - 480 - 60; i < n_closes - 60; ++i) {
                double rv = compute_realized_vol(log_ret.data() + i, 60);
                if (ema == 0.0) ema = rv;
                else ema = (rv - ema) * alpha + ema;
            }
            ema_rv_1h_480_ = ema;
            last_n_closes_ = n_closes;
        } else if (n_closes > last_n_closes_) {
            double alpha = 2.0 / (480.0 + 1.0);
            for(int i = last_n_closes_ - 60; i < n_closes - 60; ++i) {
                double rv = compute_realized_vol(log_ret.data() + i, 60);
                ema_rv_1h_480_ = (rv - ema_rv_1h_480_) * alpha + ema_rv_1h_480_;
            }
            last_n_closes_ = n_closes;
        }
        snap.vol_ratio = snap.rv_1h / ema_rv_1h_480_;
    } else {
        snap.vol_ratio = std::nan("");
    }

    snap.ofi_1m = compute_ofi_l2(60ULL * 1000000000ULL, as_of_ns);
    snap.ofi_5m = compute_ofi_l2(300ULL * 1000000000ULL, as_of_ns);
    snap.queue_imbalance = queue_imbalance;
    snap.microprice = microprice;
    snap.midprice = midprice;
    snap.spread_bps = spread_bps;
    
    // 60-min window, 10 buckets for VPIN
    snap.vpin = compute_vpin(60ULL * 60ULL * 1000000000ULL, 10, as_of_ns);
    
    snap.hurst = (n_closes >= 100) ? compute_hurst(closes_1m + n_closes - 120, std::min(n_closes, 120)) : std::nan("");
    snap.adx_14 = (n_closes >= 30) ? compute_adx(high_1m + n_closes - 30, low_1m + n_closes - 30, closes_1m + n_closes - 30, std::min(n_closes, 30), 14) : std::nan("");
    
    if (n_closes > 60 && !std::isnan(snap.rv_1h) && snap.rv_1h > 0) {
        double sigma_1h = snap.rv_1h / std::sqrt(525600.0 / 60.0);
        snap.mom_z_1h = std::log(closes_1m[n_closes - 1] / closes_1m[n_closes - 61]) / sigma_1h;
    } else { snap.mom_z_1h = std::nan(""); }
    
    if (n_closes > 240 && !std::isnan(snap.rv_4h) && snap.rv_4h > 0) {
        double sigma_4h = snap.rv_4h / std::sqrt(525600.0 / 240.0);
        snap.mom_z_4h = std::log(closes_1m[n_closes - 1] / closes_1m[n_closes - 241]) / sigma_4h;
    } else { snap.mom_z_4h = std::nan(""); }
    
    if (n_closes > 1440 && !std::isnan(snap.rv_4h) && snap.rv_4h > 0) {
        double sigma_24h = snap.rv_4h / std::sqrt(525600.0 / 1440.0);
        snap.mom_z_24h = std::log(closes_1m[n_closes - 1] / closes_1m[n_closes - 1441]) / sigma_24h;
    } else { snap.mom_z_24h = std::nan(""); }

    snap.funding_rate = funding_rate;
    snap.funding_z = funding_z;
    snap.liquidation_rate_5m = liquidation_rate_5m;
    snap.spread_percentile = spread_percentile;

    return snap;
}

} // namespace quantbot
