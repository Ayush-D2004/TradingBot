"""
Python fallback implementations for the C++ core.
These are used when the _ccore extension is not compiled.

Fixes applied:
  - H4: Full feature computation (rv, hurst, adx, mom_z) ported from C++
  - H7: OrderBook uses sorted insertion instead of O(n log n) re-sort per access
"""
import math
import numpy as np
from sortedcontainers import SortedDict


class OrderBook:
    """
    L2 Order Book with O(log n) best-bid/ask access via SortedDict.
    Previously used O(n log n) sorted() on every get_bid/get_ask call.
    """

    def __init__(self):
        # SortedDict keeps keys in sorted order at all times
        self.bids = SortedDict()  # price -> qty (ascending; best bid = last key)
        self.asks = SortedDict()  # price -> qty (ascending; best ask = first key)
        self.last_update_ns = 0

    def apply_snapshot(self, bids, asks):
        self.bids = SortedDict({p: q for p, q in bids if q > 0})
        self.asks = SortedDict({p: q for p, q in asks if q > 0})

    def apply_delta(self, bids, asks):
        for p, q in bids:
            if q == 0:
                self.bids.pop(p, None)
            else:
                self.bids[p] = q
        for p, q in asks:
            if q == 0:
                self.asks.pop(p, None)
            else:
                self.asks[p] = q

    def get_bid(self, level=0):
        """O(1) best bid access via SortedDict.peekitem(-1)."""
        if not self.bids:
            return math.nan
        try:
            # peekitem(-1) returns the highest key (best bid)
            idx = len(self.bids) - 1 - level
            if idx < 0:
                return math.nan
            return self.bids.keys()[idx]
        except (IndexError, KeyError):
            return math.nan

    def get_ask(self, level=0):
        """O(1) best ask access via SortedDict index."""
        if not self.asks:
            return math.nan
        try:
            return self.asks.keys()[level]
        except (IndexError, KeyError):
            return math.nan

    def get_midprice(self):
        bid = self.get_bid(0)
        ask = self.get_ask(0)
        if math.isnan(bid) or math.isnan(ask):
            return math.nan
        return (bid + ask) / 2.0

    def get_spread_bps(self):
        bid = self.get_bid(0)
        ask = self.get_ask(0)
        if math.isnan(bid) or math.isnan(ask) or bid <= 0:
            return math.nan
        mid = (bid + ask) / 2.0
        return (ask - bid) / mid * 10_000

    def get_queue_imbalance(self, levels=5):
        """Queue imbalance across top N levels."""
        bid_vol = 0.0
        ask_vol = 0.0
        bid_keys = self.bids.keys()
        ask_keys = self.asks.keys()
        for i in range(min(levels, len(bid_keys))):
            idx = len(bid_keys) - 1 - i
            bid_vol += self.bids[bid_keys[idx]]
        for i in range(min(levels, len(ask_keys))):
            ask_vol += self.asks[ask_keys[i]]
        total = bid_vol + ask_vol
        if total == 0:
            return 0.0
        return (bid_vol - ask_vol) / total

    def get_microprice(self, levels=1):
        """Volume-weighted microprice."""
        bid = self.get_bid(0)
        ask = self.get_ask(0)
        if math.isnan(bid) or math.isnan(ask):
            return math.nan
        bid_qty = self.bids.get(bid, 0.0)
        ask_qty = self.asks.get(ask, 0.0)
        total = bid_qty + ask_qty
        if total == 0:
            return (bid + ask) / 2.0
        return (bid * ask_qty + ask * bid_qty) / total

    def is_valid(self):
        if not self.bids or not self.asks:
            return False
        return self.get_bid(0) < self.get_ask(0)


class FeatureSnapshot:
    """Typed container for all computed features."""

    __slots__ = [
        'rv_1h', 'rv_4h', 'vol_ratio', 'ofi_1m', 'ofi_5m',
        'queue_imbalance', 'microprice', 'spread_bps',
        'hurst', 'adx_14',
        'mom_z_1h', 'mom_z_4h', 'mom_z_24h',
        'funding_rate', 'funding_z',
        'liquidation_rate_5m', 'spread_percentile',
    ]

    def __init__(self):
        for attr in self.__slots__:
            setattr(self, attr, math.nan)


class FeatureEngine:
    """
    Python fallback for the C++ FeatureEngine.
    Now includes full computation of realized vol, Hurst, ADX, and momentum Z-scores
    (previously returned NaN for all of these, making all signals useless).
    """

    def __init__(self, capacity=100_000):
        self.capacity = capacity
        self.trades = []

    def push_trade(self, ts_ns, price, qty, side):
        self.trades.append({"ts": ts_ns, "p": price, "q": qty, "s": side})
        if len(self.trades) > self.capacity:
            self.trades.pop(0)

    def compute_ofi(self, window_ns, as_of_ns):
        buy_vol, sell_vol = 0.0, 0.0
        for t in reversed(self.trades):
            if as_of_ns - t["ts"] > window_ns:
                break
            if t["s"] > 0:
                buy_vol += t["q"]
            elif t["s"] < 0:
                sell_vol += t["q"]
        tot = buy_vol + sell_vol
        return (buy_vol - sell_vol) / tot if tot > 0 else math.nan

    # -------- H4: Ported from C++ --------

    @staticmethod
    def compute_realized_vol(log_returns, n):
        """Annualized realized volatility from log returns."""
        if n < 2:
            return math.nan
        sum_sq = sum(r * r for r in log_returns[:n])
        # Annualize assuming 1-min bars: 365 * 24 * 60 = 525600
        return math.sqrt(sum_sq * 525600.0 / n)

    @staticmethod
    def compute_hurst(prices, n):
        """Rescaled-range Hurst exponent estimate."""
        if n < 100:
            return math.nan
        # Log returns
        log_ret = [math.log(prices[i + 1] / prices[i]) for i in range(n - 1) if prices[i] > 0]
        if len(log_ret) < 50:
            return math.nan
        m = len(log_ret)
        mean = sum(log_ret) / m
        # Mean-adjusted cumulative deviate
        y = [r - mean for r in log_ret]
        z = []
        cum = 0.0
        sum_sq_dev = 0.0
        for yi in y:
            cum += yi
            z.append(cum)
            sum_sq_dev += yi * yi
        R = max(z) - min(z)
        S = math.sqrt(sum_sq_dev / m)
        if S == 0:
            return math.nan
        denom = math.log(m / 2.0)
        if denom == 0:
            return math.nan
        return math.log(R / S) / denom

    @staticmethod
    def compute_adx(high, low, close, n, period=14):
        """Average Directional Index."""
        if n < period * 2:
            return math.nan
        # True Range, +DM, -DM
        tr = [high[0] - low[0]]
        p_dm = [0.0]
        n_dm = [0.0]
        for i in range(1, n):
            hl = high[i] - low[i]
            hc = abs(high[i] - close[i - 1])
            lc = abs(low[i] - close[i - 1])
            tr.append(max(hl, hc, lc))
            up_move = high[i] - high[i - 1]
            down_move = low[i - 1] - low[i]
            p_dm.append(up_move if (up_move > down_move and up_move > 0) else 0.0)
            n_dm.append(down_move if (down_move > up_move and down_move > 0) else 0.0)

        # Initial smoothed sums
        atr = sum(tr[1:period + 1]) / period
        s_pdm = sum(p_dm[1:period + 1]) / period
        s_ndm = sum(n_dm[1:period + 1]) / period

        dx = [0.0] * n
        for i in range(period + 1, n):
            atr = (atr * (period - 1) + tr[i]) / period
            s_pdm = (s_pdm * (period - 1) + p_dm[i]) / period
            s_ndm = (s_ndm * (period - 1) + n_dm[i]) / period
            if atr > 0:
                pdi = 100 * (s_pdm / atr)
                ndi = 100 * (s_ndm / atr)
                di_sum = pdi + ndi
                if di_sum > 0:
                    dx[i] = 100 * abs(pdi - ndi) / di_sum

        if 2 * period + 1 > n:
            return math.nan
        adx = sum(dx[period + 1:2 * period + 1]) / period
        for i in range(2 * period + 1, n):
            adx = (adx * (period - 1) + dx[i]) / period
        return adx

    def compute_all(self, as_of_ns, closes_1m, high_1m, low_1m,
                    qi, micro, spread, f_rate, f_z, liq, sp_pct):
        """
        Compute all features — full Python port of the C++ compute_all.
        Previously only computed ofi_1m and passed through microstructure values.
        """
        snap = FeatureSnapshot()

        # Convert deques/arrays to list for indexing
        closes = list(closes_1m) if not isinstance(closes_1m, (list, np.ndarray)) else closes_1m
        highs = list(high_1m) if not isinstance(high_1m, (list, np.ndarray)) else high_1m
        lows = list(low_1m) if not isinstance(low_1m, (list, np.ndarray)) else low_1m
        n_closes = len(closes)

        # Log returns
        log_ret = []
        if n_closes > 1:
            for i in range(n_closes - 1):
                if closes[i] > 0 and closes[i + 1] > 0:
                    log_ret.append(math.log(closes[i + 1] / closes[i]))
                else:
                    log_ret.append(0.0)

        # Realized volatility
        if len(log_ret) >= 60:
            snap.rv_1h = self.compute_realized_vol(log_ret[-60:], 60)
        if len(log_ret) >= 240:
            snap.rv_4h = self.compute_realized_vol(log_ret[-240:], 240)

        # Vol ratio = rv_1h / EMA(rv_1h, 480)
        if n_closes > 480 + 60 and not math.isnan(snap.rv_1h):
            alpha = 2.0 / 481.0
            ema = 0.0
            for i in range(n_closes - 480 - 60, n_closes - 60):
                if i + 60 <= len(log_ret):
                    rv = self.compute_realized_vol(log_ret[i:i + 60], 60)
                    if math.isnan(rv):
                        continue
                    if ema == 0.0:
                        ema = rv
                    else:
                        ema = (rv - ema) * alpha + ema
            if ema > 0:
                snap.vol_ratio = snap.rv_1h / ema

        # OFI
        snap.ofi_1m = self.compute_ofi(60 * 10**9, as_of_ns)
        snap.ofi_5m = self.compute_ofi(300 * 10**9, as_of_ns)

        # Microstructure pass-through
        snap.queue_imbalance = qi
        snap.microprice = micro
        snap.spread_bps = spread

        # Hurst exponent
        if n_closes >= 100:
            window = min(n_closes, 120)
            snap.hurst = self.compute_hurst(closes[-window:], window)

        # ADX
        if n_closes >= 30:
            window = min(n_closes, 30)
            snap.adx_14 = self.compute_adx(highs[-window:], lows[-window:], closes[-window:], window, 14)

        # Momentum Z-scores
        if n_closes > 60 and not math.isnan(snap.rv_1h) and snap.rv_1h > 0:
            snap.mom_z_1h = math.log(closes[-1] / closes[-61]) / snap.rv_1h

        if n_closes > 240 and not math.isnan(snap.rv_4h) and snap.rv_4h > 0:
            snap.mom_z_4h = math.log(closes[-1] / closes[-241]) / snap.rv_4h

        if n_closes > 1440 and not math.isnan(snap.rv_4h) and snap.rv_4h > 0:
            snap.mom_z_24h = math.log(closes[-1] / closes[-1441]) / (snap.rv_4h * math.sqrt(6.0))

        # External features
        snap.funding_rate = f_rate
        snap.funding_z = f_z
        snap.liquidation_rate_5m = liq
        snap.spread_percentile = sp_pct

        return snap


class BacktestTrade:
    def __init__(self):
        self.open_time = 0
        self.close_time = 0
        self.entry_price = 0.0
        self.exit_price = 0.0
        self.side = 0
        self.pnl = 0.0
        self.fees = 0.0


class BacktestResult:
    def __init__(self):
        self.equity_curve = []
        self.trades = []
        self.total_fees = 0.0
        self.total_slippage = 0.0


class BacktestLoop:
    def run(self, open_p, high_p, low_p, close_p, vol, ts, signals, init_cap, maker, taker, slip_bps):
        res = BacktestResult()
        n_bars = len(close_p)
        res.total_fees = 0.0
        res.total_slippage = 0.0
        
        equity = init_cap
        current_position = 0 # 0: flat, 1: long, -1: short
        entry_price = 0.0
        entry_time = 0
        current_quantity = 0.0
        
        for i in range(n_bars):
            current_close = close_p[i]
            current_signal = signals[i]
            
            desired_position = 0
            if current_signal > 0.005:
                desired_position = 1
            elif current_signal < -0.005:
                desired_position = -1
            else:
                desired_position = 0
                
            if current_position != desired_position:
                # Close existing position
                if current_position != 0:
                    exit_price = open_p[i]
                    slip = exit_price * (slip_bps / 10000.0)
                    exit_price = exit_price - slip if current_position == 1 else exit_price + slip
                    
                    notional = current_quantity * exit_price
                    fee = notional * taker
                    pnl = (exit_price - entry_price) * current_quantity * current_position
                    equity += (pnl - fee)
                    
                    res.total_fees += fee
                    res.total_slippage += (slip * current_quantity)
                    
                    trade = BacktestTrade()
                    trade.open_time = int(entry_time)
                    trade.close_time = int(ts[i])
                    trade.entry_price = float(entry_price)
                    trade.exit_price = float(exit_price)
                    trade.side = int(current_position)
                    trade.pnl = float(pnl)
                    trade.fees = float(fee)
                    
                    res.trades.append(trade)
                    
                    current_position = 0
                    current_quantity = 0.0
                    
                # Open new position
                if desired_position != 0:
                    fill_price = open_p[i]
                    slip = fill_price * (slip_bps / 10000.0)
                    fill_price = fill_price + slip if desired_position == 1 else fill_price - slip
                    
                    notional = equity * 0.10
                    qty = notional / fill_price
                    fee = notional * taker
                    equity -= fee
                    
                    res.total_fees += fee
                    res.total_slippage += (slip * qty)
                    
                    current_position = desired_position
                    entry_price = fill_price
                    current_quantity = qty
                    entry_time = ts[i]
                    
            # MTM equity
            mtm_pnl = 0.0
            if current_position != 0:
                mtm_pnl = (current_close - entry_price) * current_quantity * current_position
            res.equity_curve.append(equity + mtm_pnl)
            
        # Close at end if open
        if current_position != 0:
            exit_price = close_p[-1]
            slip = exit_price * (slip_bps / 10000.0)
            exit_price = exit_price - slip if current_position == 1 else exit_price + slip
            
            notional = current_quantity * exit_price
            fee = notional * taker
            pnl = (exit_price - entry_price) * current_quantity * current_position
            equity += (pnl - fee)
            
            trade = BacktestTrade()
            trade.open_time = int(entry_time)
            trade.close_time = int(ts[-1])
            trade.entry_price = float(entry_price)
            trade.exit_price = float(exit_price)
            trade.side = int(current_position)
            trade.pnl = float(pnl)
            trade.fees = float(fee)
            
            res.trades.append(trade)
            
        return res
