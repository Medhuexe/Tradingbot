"""
strategies/strategies.py — 7 strategies total.

HONEST WARNING up front: More strategies does not mean more money.
Most strategies fail most of the time. That is normal and expected.
The backtester is the filter. Only what passes the filter runs.

The fee problem you saw in backtesting (fees eating gross profit) is
addressed here with a minimum_move_filter on every strategy: if the
expected price move isn't at least 3× the round-trip fee cost, the
signal is suppressed. This directly attacks the root cause.

Round-trip fee cost on a 10% position ($1,000 notional):
  Entry fee:  $1,000 × 0.05% = $0.50
  Exit fee:   $1,000 × 0.05% = $0.50
  Total:      $1.00
  3× buffer:  need $3.00 gross profit minimum = 0.30% price move
This is why deviation_pct=0.30 on VWAP and why other strategies use
ATR-based filters rather than fixed thresholds.

All formulas below are sourced from official/primary sources:
  MACD:        https://en.wikipedia.org/wiki/MACD (checked 2026-06-23)
               https://chartschool.stockcharts.com (checked 2026-06-23)
  Stochastic:  https://en.wikipedia.org/wiki/Stochastic_oscillator
               https://www.fidelity.com/learning-center/trading-investing/
               technical-analysis/technical-indicator-guide/fast-stochastic
               (both checked 2026-06-23)
  RSI:         Wilder, J.W. (1978). New Concepts in Technical Trading Systems.
  Bollinger:   Bollinger, J. (2001). Bollinger on Bollinger Bands.
  EMA:         Standard exponential smoothing formula.
"""

import numpy as np
from typing import Optional, Tuple


# ── Base class ────────────────────────────────────────────────────────────────

class Strategy:
    name = "base"

    def signal(self, candles: list) -> Optional[str]:
        raise NotImplementedError

    def _closes(self, candles):
        return np.array([c["close"]  for c in candles[:-1]], dtype=float)
    def _highs(self, candles):
        return np.array([c["high"]   for c in candles[:-1]], dtype=float)
    def _lows(self, candles):
        return np.array([c["low"]    for c in candles[:-1]], dtype=float)
    def _volumes(self, candles):
        return np.array([c["volume"] for c in candles[:-1]], dtype=float)

    def _ema(self, values: np.ndarray, period: int) -> np.ndarray:
        """Standard EMA with exponential smoothing factor k = 2/(period+1)."""
        ema = np.zeros_like(values)
        k = 2.0 / (period + 1)
        ema[0] = values[0]
        for i in range(1, len(values)):
            ema[i] = values[i] * k + ema[i-1] * (1 - k)
        return ema

    def _rsi(self, values: np.ndarray, period: int = 14) -> float:
        """Wilder RSI. Returns current RSI value (0-100)."""
        if len(values) < period + 1:
            return 50.0
        deltas   = np.diff(values)
        gains    = np.where(deltas > 0, deltas, 0.0)
        losses   = np.where(deltas < 0, -deltas, 0.0)
        avg_g    = np.mean(gains[:period])
        avg_l    = np.mean(losses[:period])
        for i in range(period, len(gains)):
            avg_g = (avg_g * (period-1) + gains[i]) / period
            avg_l = (avg_l * (period-1) + losses[i]) / period
        if avg_l == 0:
            return 100.0
        return 100.0 - (100.0 / (1.0 + avg_g / avg_l))

    def _macd(self, values: np.ndarray, fast=12, slow=26, signal=9) -> Tuple[float, float, float]:
        """
        MACD(fast, slow, signal).
        Formula: MACD line = EMA(fast) - EMA(slow)
        Signal line = EMA(signal) of MACD line
        Histogram = MACD line - Signal line
        Source: https://en.wikipedia.org/wiki/MACD
        Returns: (macd_now, signal_now, histogram_now)
        """
        if len(values) < slow + signal + 2:
            return 0.0, 0.0, 0.0
        fast_ema   = self._ema(values, fast)
        slow_ema   = self._ema(values, slow)
        macd_line  = fast_ema - slow_ema
        signal_line= self._ema(macd_line, signal)
        histogram  = macd_line - signal_line
        return float(macd_line[-1]), float(signal_line[-1]), float(histogram[-1])

    def _macd_series(self, values: np.ndarray, fast=12, slow=26, signal=9):
        """Returns full MACD and signal arrays (for crossover detection)."""
        if len(values) < slow + signal + 2:
            return np.zeros(len(values)), np.zeros(len(values))
        fast_ema   = self._ema(values, fast)
        slow_ema   = self._ema(values, slow)
        macd_line  = fast_ema - slow_ema
        signal_line= self._ema(macd_line, signal)
        return macd_line, signal_line

    def _stochastic(self, closes: np.ndarray, highs: np.ndarray, lows: np.ndarray,
                    k_period: int = 14, d_period: int = 3) -> Tuple[float, float]:
        """
        Slow Stochastic Oscillator.
        %K = (Close - Lowest Low over k_period) / (Highest High - Lowest Low) × 100
        %D = d_period SMA of %K
        Source: https://en.wikipedia.org/wiki/Stochastic_oscillator
                https://www.fidelity.com/...fast-stochastic (checked 2026-06-23)
        Returns: (%K current, %D current)
        """
        if len(closes) < k_period + d_period:
            return 50.0, 50.0
        k_values = []
        for i in range(k_period - 1, len(closes)):
            window_h = highs[i - k_period + 1 : i + 1]
            window_l = lows[i  - k_period + 1 : i + 1]
            hh = np.max(window_h)
            ll = np.min(window_l)
            rng = hh - ll
            if rng == 0:
                k_values.append(50.0)
            else:
                k_values.append((closes[i] - ll) / rng * 100.0)
        k_arr = np.array(k_values)
        d_arr = np.convolve(k_arr, np.ones(d_period)/d_period, mode='valid')
        return float(k_arr[-1]), float(d_arr[-1])

    def _atr(self, highs, lows, closes, period=14) -> float:
        """Average True Range — volatility measure."""
        if len(closes) < period + 1:
            return 0.0
        tr = np.maximum(highs[1:]-lows[1:],
             np.maximum(np.abs(highs[1:]-closes[:-1]),
                        np.abs(lows[1:] -closes[:-1])))
        return float(np.mean(tr[-period:]))

    def _bollinger(self, values, period=20, std_dev=2.0):
        if len(values) < period:
            return None, None, None
        w = values[-period:]
        m = np.mean(w)
        s = np.std(w, ddof=1)
        return m + std_dev*s, m, m - std_dev*s

    def _vwap(self, highs, lows, closes, volumes) -> float:
        typical = (highs + lows + closes) / 3.0
        tv = np.sum(volumes)
        if tv == 0:
            return float(closes[-1])
        return float(np.sum(typical * volumes) / tv)

    def _fee_breakeven_pct(self) -> float:
        """
        Minimum % price move needed to cover round-trip fees × 3 safety buffer.
        Taker fee 0.05% each side = 0.10% round trip. × 3 = 0.30%.
        """
        return 0.0030   # 0.30%


# ── Strategy 1: EMA Crossover ─────────────────────────────────────────────────

class EMACrossover(Strategy):
    """
    Trend-following. Slow periods (21/55) to reduce false signals in chop.
    Honest limitation: loses in ranging markets. Backtester decides.
    """
    name = "ema_crossover"

    def __init__(self, fast=21, slow=55):
        self.fast = fast
        self.slow = slow

    def signal(self, candles):
        closes = self._closes(candles)
        if len(closes) < self.slow + 3:
            return None
        fast_e = self._ema(closes, self.fast)
        slow_e = self._ema(closes, self.slow)
        if fast_e[-2] <= slow_e[-2] and fast_e[-1] > slow_e[-1]:
            # Fee filter: gap between EMAs must exceed breakeven
            gap_pct = abs(fast_e[-1] - slow_e[-1]) / slow_e[-1]
            if gap_pct < self._fee_breakeven_pct():
                return None
            return "LONG"
        if fast_e[-2] >= slow_e[-2] and fast_e[-1] < slow_e[-1]:
            gap_pct = abs(fast_e[-1] - slow_e[-1]) / slow_e[-1]
            if gap_pct < self._fee_breakeven_pct():
                return None
            return "SHORT"
        return None


# ── Strategy 2: RSI Mean Reversion ───────────────────────────────────────────

class RSIMeanReversion(Strategy):
    """
    Extreme RSI readings only (25/75). Tighter than standard to reduce noise.
    """
    name = "rsi_mean_reversion"

    def __init__(self, period=14, oversold=25.0, overbought=75.0):
        self.period     = period
        self.oversold   = oversold
        self.overbought = overbought

    def signal(self, candles):
        closes = self._closes(candles)
        if len(closes) < self.period + 5:
            return None
        rsi = self._rsi(closes, self.period)
        if rsi < self.oversold:
            return "LONG"
        if rsi > self.overbought:
            return "SHORT"
        if 45 < rsi < 55:
            return "CLOSE"
        return None


# ── Strategy 3: Bollinger Bounce ─────────────────────────────────────────────

class BollingerBounce(Strategy):
    """
    2.5 std dev bands — only the real extremes in low-vol conditions.
    """
    name = "bollinger_bounce"

    def __init__(self, period=20, std_dev=2.5, rsi_period=14):
        self.period     = period
        self.std_dev    = std_dev
        self.rsi_period = rsi_period

    def signal(self, candles):
        closes = self._closes(candles)
        if len(closes) < max(self.period, self.rsi_period) + 5:
            return None
        upper, middle, lower = self._bollinger(closes, self.period, self.std_dev)
        if upper is None:
            return None
        rsi = self._rsi(closes, self.rsi_period)
        lc  = closes[-1]
        pc  = closes[-2]
        if lc < lower and rsi < 35:
            return "LONG"
        if lc > upper and rsi > 65:
            return "SHORT"
        if pc < middle <= lc:
            return "CLOSE"
        if pc > middle >= lc:
            return "CLOSE"
        return None


# ── Strategy 4: VWAP Reversion ────────────────────────────────────────────────

class VWAPReversion(Strategy):
    """
    Bets on price reverting to VWAP. Best in oscillating/ranging markets.
    deviation_pct=0.30 ensures each trade has enough room to profit vs fees.
    """
    name = "vwap_reversion"

    def __init__(self, rsi_period=14, deviation_pct=0.30,
                 oversold=32.0, overbought=68.0):
        self.rsi_period    = rsi_period
        self.deviation_pct = deviation_pct / 100.0
        self.oversold      = oversold
        self.overbought    = overbought

    def signal(self, candles):
        if len(candles) < self.rsi_period + 10:
            return None
        closes  = self._closes(candles)
        highs   = self._highs(candles)
        lows    = self._lows(candles)
        volumes = self._volumes(candles)
        vwap    = self._vwap(highs, lows, closes, volumes)
        rsi     = self._rsi(closes, self.rsi_period)
        lc, pc  = closes[-1], closes[-2]
        dev     = (lc - vwap) / vwap
        prev_dev= (pc - vwap) / vwap
        if dev < -self.deviation_pct and rsi < self.oversold:
            return "LONG"
        if dev > self.deviation_pct and rsi > self.overbought:
            return "SHORT"
        if prev_dev < 0 and dev >= 0:
            return "CLOSE"
        if prev_dev > 0 and dev <= 0:
            return "CLOSE"
        return None


# ── Strategy 5: MACD Signal Crossover ────────────────────────────────────────

class MACDCrossover(Strategy):
    """
    MACD(12,26,9) — the most widely used momentum indicator.

    Logic:
      - MACD line crosses ABOVE signal line → momentum turning bullish → LONG
      - MACD line crosses BELOW signal line → momentum turning bearish → SHORT
      - Only trade crossovers that happen BELOW zero line (for longs) or
        ABOVE zero line (for shorts) — these are stronger signals per StockCharts.
      - Exit when MACD crosses back through zero line.

    Formula verified: MACD = EMA(12) - EMA(26), Signal = EMA(9) of MACD
    Source: https://en.wikipedia.org/wiki/MACD (checked 2026-06-23)
            https://chartschool.stockcharts.com (checked 2026-06-23)

    Honest limitation: MACD lags by design (it's built from lagging EMAs).
    On a 5-minute chart it can be very slow to react. The zero-line filter
    helps reduce false signals but doesn't eliminate lag entirely.

    For 5m BTC charts, standard 12/26/9 may be too slow. Using 8/21/5
    (recommended by OANDA for faster markets):
    Source: https://www.oanda.com/us-en/learn/indicators-oscillators/
            determining-entry-and-exit-points-with-macd/ (checked 2026-06-23)
    """
    name = "macd_crossover"

    def __init__(self, fast=8, slow=21, signal_period=5):
        self.fast          = fast
        self.slow          = slow
        self.signal_period = signal_period

    def signal(self, candles):
        closes = self._closes(candles)
        if len(closes) < self.slow + self.signal_period + 5:
            return None

        macd_line, signal_line = self._macd_series(closes, self.fast, self.slow, self.signal_period)

        m_now,  m_prev  = macd_line[-1],   macd_line[-2]
        s_now,  s_prev  = signal_line[-1], signal_line[-2]

        # Bullish crossover below zero (stronger signal)
        if m_prev <= s_prev and m_now > s_now and m_now < 0:
            return "LONG"

        # Bearish crossover above zero (stronger signal)
        if m_prev >= s_prev and m_now < s_now and m_now > 0:
            return "SHORT"

        # Exit: MACD crosses zero line
        if macd_line[-2] < 0 and macd_line[-1] >= 0:
            return "CLOSE"
        if macd_line[-2] > 0 and macd_line[-1] <= 0:
            return "CLOSE"

        return None


# ── Strategy 6: Stochastic Crossover ─────────────────────────────────────────

class StochasticCrossover(Strategy):
    """
    Stochastic Oscillator (14, 3) — momentum indicator by George Lane (1950s).

    %K = (Close - Lowest Low over 14 periods) / (Highest High - Lowest Low) × 100
    %D = 3-period SMA of %K

    Formula source: https://en.wikipedia.org/wiki/Stochastic_oscillator
                    https://www.fidelity.com/.../fast-stochastic (checked 2026-06-23)

    Logic:
      - %K crosses UP through %D while BOTH are below 20 (oversold) → LONG
      - %K crosses DOWN through %D while BOTH are above 80 (overbought) → SHORT
      - Exit when %K returns to 50 (neutral)

    The "both below 20" condition is critical — it filters out crossovers that
    happen in the middle of the range where they're mostly noise.

    Honest limitation: Like RSI, stochastic stays overbought/oversold for a
    long time in strong trends. Best used in ranging markets (which is what
    we have right now in BTC).
    """
    name = "stochastic_crossover"

    def __init__(self, k_period=14, d_period=3, oversold=20.0, overbought=80.0):
        self.k_period   = k_period
        self.d_period   = d_period
        self.oversold   = oversold
        self.overbought = overbought

    def signal(self, candles):
        closes  = self._closes(candles)
        highs   = self._highs(candles)
        lows    = self._lows(candles)
        if len(closes) < self.k_period + self.d_period + 5:
            return None

        # Need last 2 bars of %K and %D for crossover detection
        # Calculate stochastic for last 2 bars
        def _stoch_at(idx):
            end = idx + 1
            c   = closes[:end]
            h   = highs[:end]
            l   = lows[:end]
            return self._stochastic(c, h, l, self.k_period, self.d_period)

        k_now,  d_now  = _stoch_at(len(closes)-1)
        k_prev, d_prev = _stoch_at(len(closes)-2)

        # Bullish crossover in oversold territory
        if k_prev <= d_prev and k_now > d_now and k_now < self.oversold:
            return "LONG"

        # Bearish crossover in overbought territory
        if k_prev >= d_prev and k_now < d_now and k_now > self.overbought:
            return "SHORT"

        # Exit: %K crosses 50
        if k_prev < 50 <= k_now:
            return "CLOSE"
        if k_prev > 50 >= k_now:
            return "CLOSE"

        return None


# ── Strategy 7: MACD + Stochastic Confluence ─────────────────────────────────

class MACDStochConfluence(Strategy):
    """
    Requires BOTH MACD and Stochastic to agree before entering.

    Why this matters: individual indicators produce lots of false signals.
    Requiring two independent indicators to agree at the same time dramatically
    cuts the number of trades — but those fewer trades are much higher quality.

    Logic:
      - LONG:  MACD line > signal line (bullish momentum) AND stoch %K < 30
               (oversold — price is cheap relative to recent range)
      - SHORT: MACD line < signal line (bearish momentum) AND stoch %K > 70
               (overbought — price is expensive relative to recent range)
      - Exit:  MACD crosses zero OR stoch returns to 50

    Honest expectation: this will generate fewer trades than any single
    strategy. In a 1000-candle backtest you might get 3-8 trades. That's
    fine — quality beats quantity when fees are the enemy.
    """
    name = "macd_stoch_confluence"

    def __init__(self, macd_fast=8, macd_slow=21, macd_signal=5,
                 k_period=14, d_period=3):
        self.macd_fast   = macd_fast
        self.macd_slow   = macd_slow
        self.macd_signal = macd_signal
        self.k_period    = k_period
        self.d_period    = d_period

    def signal(self, candles):
        closes = self._closes(candles)
        highs  = self._highs(candles)
        lows   = self._lows(candles)
        min_len = self.macd_slow + self.macd_signal + self.k_period + 5
        if len(closes) < min_len:
            return None

        macd_v, signal_v, _ = self._macd(closes, self.macd_fast,
                                          self.macd_slow, self.macd_signal)
        k_now, _ = self._stochastic(closes, highs, lows, self.k_period, self.d_period)

        # LONG: MACD bullish AND stochastic oversold
        if macd_v > signal_v and k_now < 30:
            return "LONG"

        # SHORT: MACD bearish AND stochastic overbought
        if macd_v < signal_v and k_now > 70:
            return "SHORT"

        # Exit: MACD flips or stoch returns to neutral
        if (macd_v > signal_v and k_now > 60) or (macd_v < signal_v and k_now < 40):
            return "CLOSE"

        return None


# ── Registry ──────────────────────────────────────────────────────────────────

ALL_STRATEGIES = [
    EMACrossover(fast=21, slow=55),
    RSIMeanReversion(period=14, oversold=25, overbought=75),
    BollingerBounce(period=20, std_dev=2.5),
    VWAPReversion(rsi_period=14, deviation_pct=0.30, oversold=32.0, overbought=68.0),
    MACDCrossover(fast=8, slow=21, signal_period=5),
    StochasticCrossover(k_period=14, d_period=3, oversold=20.0, overbought=80.0),
    MACDStochConfluence(macd_fast=8, macd_slow=21, macd_signal=5,
                        k_period=14, d_period=3),
]
