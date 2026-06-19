#include "feature_engine.hpp"
#include <algorithm>
#include <numeric>
#include <stdexcept>

namespace quantbot {

FeatureEngine::FeatureEngine(size_t capacity) 
    : head_(0), count_(0), capacity_(capacity) {
    trades_.resize(capacity_);
}

void FeatureEngine::push_trade(uint64_t ts_ns, double price, double qty, int8_t side) {
    trades_[head_] = {ts_ns, price, qty, side};
    head_ = (head_ + 1) % capacity_;
    if (count_ < capacity_) {
        count_++;
    }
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

double FeatureEngine::compute_vpin(uint64_t window_ns, int n_buckets, uint64_t as_of_ns) const {
    // Simplified VPIN
    if (count_ == 0 || n_buckets <= 0) return std::nan("");
    
    double total_vol = 0.0;
    
    size_t start_idx = (head_ == 0) ? capacity_ - 1 : head_ - 1;
    size_t curr_idx = start_idx;
    
    std::vector<TradeRecord> window_trades;
    
    for (size_t i = 0; i < count_; ++i) {
        const auto& trade = trades_[curr_idx];
        if (as_of_ns > trade.timestamp_ns && (as_of_ns - trade.timestamp_ns) > window_ns) {
            break;
        }
        window_trades.push_back(trade);
        total_vol += trade.quantity;
        
        if (curr_idx == 0) curr_idx = capacity_ - 1;
        else curr_idx--;
    }
    
    if (window_trades.empty() || total_vol == 0.0) return std::nan("");
    
    // Reverse to chronological order
    std::reverse(window_trades.begin(), window_trades.end());
    
    double bucket_vol = total_vol / n_buckets;
    double current_bucket_buy = 0.0;
    double current_bucket_sell = 0.0;
    double current_bucket_total = 0.0;
    
    double imbalance_sum = 0.0;
    int completed_buckets = 0;
    
    for (const auto& trade : window_trades) {
        double rem = trade.quantity;
        while (rem > 0) {
            double fill = std::min(rem, bucket_vol - current_bucket_total);
            if (trade.side > 0) current_bucket_buy += fill;
            else current_bucket_sell += fill;
            
            current_bucket_total += fill;
            rem -= fill;
            
            if (current_bucket_total >= bucket_vol - 1e-9) {
                imbalance_sum += std::abs(current_bucket_buy - current_bucket_sell);
                completed_buckets++;
                current_bucket_buy = 0.0;
                current_bucket_sell = 0.0;
                current_bucket_total = 0.0;
            }
        }
    }
    
    if (completed_buckets == 0) return std::nan("");
    return imbalance_sum / (completed_buckets * bucket_vol);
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
    if (n < 100) return std::nan("");
    
    // Calculate log returns
    std::vector<double> log_ret(n - 1);
    double mean = 0.0;
    for (int i = 0; i < n - 1; ++i) {
        log_ret[i] = std::log(prices[i + 1] / prices[i]);
        mean += log_ret[i];
    }
    mean /= (n - 1);
    
    // Calculate mean adjusted series and cumulative deviate series
    std::vector<double> y(n - 1);
    std::vector<double> z(n - 1);
    double sum_y = 0.0;
    double sum_sq_dev = 0.0;
    
    for (int i = 0; i < n - 1; ++i) {
        y[i] = log_ret[i] - mean;
        sum_y += y[i];
        z[i] = sum_y;
        sum_sq_dev += y[i] * y[i];
    }
    
    // Range
    double max_z = *std::max_element(z.begin(), z.end());
    double min_z = *std::min_element(z.begin(), z.end());
    double R = max_z - min_z;
    
    // Standard deviation
    double S = std::sqrt(sum_sq_dev / (n - 1));
    
    if (S == 0.0) return std::nan("");
    
    // Hurst exponent
    return std::log(R / S) / std::log((n - 1) / 2.0);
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
    double spread_bps,
    double funding_rate,
    double funding_z,
    double liquidation_rate_5m,
    double spread_percentile
) const {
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
        double ema = 0.0;
        double alpha = 2.0 / (480.0 + 1.0);
        for(int i = n_closes - 480 - 60; i < n_closes - 60; ++i) {
            double rv = compute_realized_vol(log_ret.data() + i, 60);
            if (ema == 0.0) ema = rv;
            else ema = (rv - ema) * alpha + ema;
        }
        snap.vol_ratio = snap.rv_1h / ema;
    } else {
        snap.vol_ratio = std::nan("");
    }

    snap.ofi_1m = compute_ofi(60ULL * 1000000000ULL, as_of_ns);
    snap.ofi_5m = compute_ofi(300ULL * 1000000000ULL, as_of_ns);
    snap.queue_imbalance = queue_imbalance;
    snap.microprice = microprice;
    snap.spread_bps = spread_bps;
    
    snap.hurst = (n_closes >= 100) ? compute_hurst(closes_1m + n_closes - 120, std::min(n_closes, 120)) : std::nan("");
    snap.adx_14 = (n_closes >= 30) ? compute_adx(high_1m + n_closes - 30, low_1m + n_closes - 30, closes_1m + n_closes - 30, std::min(n_closes, 30), 14) : std::nan("");
    
    if (n_closes > 60 && !std::isnan(snap.rv_1h) && snap.rv_1h > 0) {
        snap.mom_z_1h = std::log(closes_1m[n_closes - 1] / closes_1m[n_closes - 61]) / snap.rv_1h;
    } else { snap.mom_z_1h = std::nan(""); }
    
    if (n_closes > 240 && !std::isnan(snap.rv_4h) && snap.rv_4h > 0) {
        snap.mom_z_4h = std::log(closes_1m[n_closes - 1] / closes_1m[n_closes - 241]) / snap.rv_4h;
    } else { snap.mom_z_4h = std::nan(""); }
    
    if (n_closes > 1440 && !std::isnan(snap.rv_4h) && snap.rv_4h > 0) {
        snap.mom_z_24h = std::log(closes_1m[n_closes - 1] / closes_1m[n_closes - 1441]) / (snap.rv_4h * std::sqrt(6.0));
    } else { snap.mom_z_24h = std::nan(""); }

    snap.funding_rate = funding_rate;
    snap.funding_z = funding_z;
    snap.liquidation_rate_5m = liquidation_rate_5m;
    snap.spread_percentile = spread_percentile;

    return snap;
}

} // namespace quantbot
