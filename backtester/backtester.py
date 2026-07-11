"""
backtester/backtester.py

Runs every strategy on real historical OHLCV data and scores it honestly.
A strategy PASSES only if it clears ALL three bars:
  1. Positive net P&L after real fees (0.05% taker both sides).
  2. Win rate >= 40% (losing more than 60% of trades is not a strategy, it's noise).
  3. Profit factor >= 1.2 (total wins must be 20% larger than total losses).

Glossary:
  Profit factor — total gross profit ÷ total gross loss. 1.0 = break even.
                  Anything below 1.0 means you lose more than you win in dollar terms.
  Sharpe ratio  — average return ÷ standard deviation of returns. Measures how
                  much profit you earn per unit of risk. Higher is better.
                  Below 0 = strategy loses money on a risk-adjusted basis.
  Max drawdown  — the largest peak-to-trough drop in your paper wallet during
                  the test. If this is larger than you can stomach, the strategy
                  is too risky for you even if it's profitable overall.
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import requests
import numpy as np
import json
from datetime import datetime, timezone
import config
from strategies.strategies import Strategy


# ── Minimum pass thresholds ───────────────────────────────────────────────────
MIN_WIN_RATE      = 0.40   # 40% of trades must be winners
MIN_PROFIT_FACTOR = 1.20   # total wins must be 20% bigger than total losses
MIN_NET_PNL       = 0.0    # must be profitable after fees


def fetch_historical_candles(symbol: str, interval: str, limit: int = 1000) -> list:
    """
    Fetches real historical candles from Binance Futures public API.
    No API key needed for historical market data.
    Endpoint: GET /fapi/v1/klines
    Source: https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data
    Tries testnet first, falls back to production endpoint.
    """
    urls_to_try = [
        f"{config.TESTNET_BASE_URL}/fapi/v1/klines",
        "https://fapi.binance.com/fapi/v1/klines",
    ]
    params = {"symbol": symbol, "interval": interval, "limit": limit}

    for url in urls_to_try:
        try:
            resp = requests.get(url, params=params, timeout=10)
            if resp.status_code == 200:
                raw = resp.json()
                candles = []
                for c in raw:
                    candles.append({
                        "open_time":  int(c[0]),
                        "open":       float(c[1]),
                        "high":       float(c[2]),
                        "low":        float(c[3]),
                        "close":      float(c[4]),
                        "volume":     float(c[5]),
                        "close_time": int(c[6]),
                    })
                return candles
        except Exception:
            continue

    raise ConnectionError(
        "Could not reach Binance API for historical data.\n"
        "Make sure you are connected to the internet and Binance is accessible."
    )


def _simulate_trade(side: str, entry_price: float, exit_price: float, qty: float) -> dict:
    """
    Simulates one trade with real fees. No fake fills.
    Both entry and exit pay taker fee (0.05%) because backtesting assumes
    market orders. This is the conservative and honest choice.
    Source: https://www.binance.com/en/support/faq/introduction-to-binance-futures-funding-rates-360033525031
    """
    entry_notional = qty * entry_price
    exit_notional  = qty * exit_price

    entry_fee = entry_notional * config.TAKER_FEE
    exit_fee  = exit_notional  * config.TAKER_FEE

    if side == "LONG":
        gross_pnl = (exit_price - entry_price) * qty
    else:
        gross_pnl = (entry_price - exit_price) * qty

    net_pnl = gross_pnl - entry_fee - exit_fee
    return {
        "side":        side,
        "entry_price": entry_price,
        "exit_price":  exit_price,
        "gross_pnl":   round(gross_pnl, 6),
        "fees":        round(entry_fee + exit_fee, 6),
        "net_pnl":     round(net_pnl, 6),
    }


def _score(trades: list, starting_capital: float) -> dict:
    """
    Scores a list of trades. Every number here is calculated honestly.
    Returns a dict of metrics AND a pass/fail verdict with reason.
    """
    if not trades:
        return {"passed": False, "reason": "zero trades generated", "trades": 0}

    net_pnls = [t["net_pnl"] for t in trades]
    wins     = [p for p in net_pnls if p > 0]
    losses   = [p for p in net_pnls if p <= 0]

    total_pnl     = sum(net_pnls)
    total_wins    = sum(wins)
    total_losses  = abs(sum(losses))
    win_rate      = len(wins) / len(trades)
    profit_factor = total_wins / total_losses if total_losses > 0 else float("inf")

    # Equity curve for drawdown and Sharpe
    equity = starting_capital
    peak   = equity
    max_dd = 0.0
    equity_curve = [equity]
    for p in net_pnls:
        equity += p
        if equity > peak:
            peak = equity
        dd = (peak - equity) / peak
        if dd > max_dd:
            max_dd = dd
        equity_curve.append(equity)

    returns = np.diff(equity_curve) / np.array(equity_curve[:-1])
    sharpe  = float(np.mean(returns) / np.std(returns) * np.sqrt(252 * 3)) if np.std(returns) > 0 else 0.0
    # × sqrt(252*3) annualises 8h-bar returns; 3 bars per day × 252 trading days

    # Verdict
    failed_reasons = []
    if total_pnl <= MIN_NET_PNL:
        failed_reasons.append(f"net P&L ${total_pnl:.2f} ≤ 0")
    if win_rate < MIN_WIN_RATE:
        failed_reasons.append(f"win rate {win_rate*100:.1f}% < {MIN_WIN_RATE*100:.0f}%")
    if profit_factor < MIN_PROFIT_FACTOR:
        failed_reasons.append(f"profit factor {profit_factor:.2f} < {MIN_PROFIT_FACTOR}")

    passed = len(failed_reasons) == 0

    return {
        "passed":         passed,
        "reason":         "OK" if passed else " | ".join(failed_reasons),
        "trades":         len(trades),
        "win_rate":       round(win_rate * 100, 1),
        "profit_factor":  round(profit_factor, 3),
        "net_pnl_usdt":   round(total_pnl, 4),
        "net_pnl_pct":    round(total_pnl / starting_capital * 100, 3),
        "total_fees":     round(sum(t["fees"] for t in trades), 4),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "sharpe_ratio":   round(sharpe, 3),
        "final_equity":   round(starting_capital + total_pnl, 2),
    }


def run_backtest(strategy: Strategy, candles: list, starting_capital: float = 10_000.0) -> dict:
    """
    Walks forward through candles one at a time, asks the strategy for a signal,
    and simulates the trade honestly.

    Key rules:
      - Strategy only sees candles up to the current bar (no future peeking).
      - Position sizing: config.MAX_POSITION_PCT of current equity.
      - Stop loss: config.STOP_LOSS_PCT applied to every trade.
      - All fees: config.TAKER_FEE on both entry and exit.
      - We never move on to the next trade until the current one is closed.
    """
    if len(candles) < 50:
        return {"passed": False, "reason": "not enough candles (need 50+)", "trades": 0}

    trades      = []
    equity      = starting_capital
    position    = None   # None or {"side", "entry_price", "qty"}

    for i in range(50, len(candles)):
        window        = candles[:i + 1]
        current_close = candles[i]["close"]
        current_high  = candles[i]["high"]
        current_low   = candles[i]["low"]

        # ── Check stop loss first ───────────────────────────────────────────
        if position is not None:
            sl_price = None
            if position["side"] == "LONG":
                sl_price = position["entry_price"] * (1 - config.STOP_LOSS_PCT)
                if current_low <= sl_price:
                    trade = _simulate_trade("LONG", position["entry_price"], sl_price, position["qty"])
                    trade["exit_reason"] = "stop_loss"
                    trades.append(trade)
                    equity += trade["net_pnl"]
                    position = None
                    continue
            else:  # SHORT
                sl_price = position["entry_price"] * (1 + config.STOP_LOSS_PCT)
                if current_high >= sl_price:
                    trade = _simulate_trade("SHORT", position["entry_price"], sl_price, position["qty"])
                    trade["exit_reason"] = "stop_loss"
                    trades.append(trade)
                    equity += trade["net_pnl"]
                    position = None
                    continue

        # ── Get strategy signal ─────────────────────────────────────────────
        sig = strategy.signal(window)

        # ── Handle signal ───────────────────────────────────────────────────
        if sig == "CLOSE" and position is not None:
            trade = _simulate_trade(position["side"], position["entry_price"], current_close, position["qty"])
            trade["exit_reason"] = "signal_close"
            trades.append(trade)
            equity   += trade["net_pnl"]
            position  = None

        elif sig in ("LONG", "SHORT"):
            # Close opposite position first
            if position is not None and position["side"] != sig:
                trade = _simulate_trade(position["side"], position["entry_price"], current_close, position["qty"])
                trade["exit_reason"] = "signal_flip"
                trades.append(trade)
                equity   += trade["net_pnl"]
                position  = None

            if position is None:
                usdt_to_risk  = equity * config.MAX_POSITION_PCT
                entry_price   = current_close * (1 + config.SLIPPAGE_PCT if sig == "LONG" else 1 - config.SLIPPAGE_PCT)
                qty           = round(usdt_to_risk / entry_price, 4)
                if qty > 0:
                    position = {"side": sig, "entry_price": entry_price, "qty": qty}

    # Close any open position at the last candle
    if position is not None:
        last_close = candles[-1]["close"]
        trade = _simulate_trade(position["side"], position["entry_price"], last_close, position["qty"])
        trade["exit_reason"] = "end_of_data"
        trades.append(trade)
        equity += trade["net_pnl"]

    return _score(trades, starting_capital)


def run_all_backtests(strategies: list, symbol: str = None, interval: str = None) -> dict:
    """
    Runs all strategies, prints honest results, returns only the passing ones.
    """
    symbol   = symbol   or config.SYMBOL
    interval = interval or config.CANDLE_INTERVAL

    print(f"\n{'='*60}")
    print(f"BACKTESTER — {symbol} {interval} candles")
    print(f"Fetching 1000 historical candles from Binance...")
    print(f"{'='*60}")

    try:
        candles = fetch_historical_candles(symbol, interval, limit=1000)
        print(f"Got {len(candles)} candles. "
              f"From {datetime.fromtimestamp(candles[0]['open_time']/1000, tz=timezone.utc).strftime('%Y-%m-%d')} "
              f"to {datetime.fromtimestamp(candles[-1]['open_time']/1000, tz=timezone.utc).strftime('%Y-%m-%d')}\n")
    except ConnectionError as e:
        print(f"ERROR: {e}")
        return {}

    results     = {}
    passing     = []

    for strat in strategies:
        print(f"Testing: {strat.name} ...", end=" ", flush=True)
        result = run_backtest(strat, candles)
        results[strat.name] = result
        status = "✅ PASS" if result["passed"] else "❌ FAIL"
        print(status)
        print(f"  Trades:         {result.get('trades', 0)}")
        print(f"  Win rate:       {result.get('win_rate', 0):.1f}%")
        print(f"  Profit factor:  {result.get('profit_factor', 0):.3f}")
        print(f"  Net P&L:        ${result.get('net_pnl_usdt', 0):+.2f} ({result.get('net_pnl_pct', 0):+.3f}%)")
        print(f"  Max drawdown:   {result.get('max_drawdown_pct', 0):.2f}%")
        print(f"  Sharpe ratio:   {result.get('sharpe_ratio', 0):.3f}")
        print(f"  Total fees:     ${result.get('total_fees', 0):.4f}")
        if not result["passed"]:
            print(f"  Fail reason:    {result.get('reason', '')}")
        print()
        if result["passed"]:
            passing.append(strat)

    print(f"{'='*60}")
    print(f"RESULT: {len(passing)}/{len(strategies)} strategies passed.")
    if passing:
        print(f"Passing: {[s.name for s in passing]}")
    else:
        print("NO strategies passed. Bot will not trade until at least one passes.")
        print("This is the correct and honest outcome. Do not override it.")
    print(f"{'='*60}\n")

    # Save results to file for the dashboard to read
    out_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "backtest_results.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        json.dump({
            "timestamp": datetime.utcnow().isoformat(),
            "symbol":    symbol,
            "interval":  interval,
            "results":   results,
            "passing":   [s.name for s in passing],
        }, f, indent=2)

    return {"results": results, "passing": passing}
