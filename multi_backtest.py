"""
multi_backtest.py — Runs backtests across all WATCH_SYMBOLS simultaneously.

Returns the best symbol+strategy combination — defined as the one with
the highest profit factor among all passing strategies across all symbols.

If BTC has 1 passing strategy (PF=1.4) and ETH has 1 passing strategy (PF=1.8),
the bot trades ETH with that strategy. This is honest selection: best verified
edge wins, not arbitrary preference.

If nothing passes on any symbol, returns empty — bot stays idle.
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from backtester.backtester import run_all_backtests
from strategies.strategies import ALL_STRATEGIES
import copy


def run_multi_backtest(symbols=None, interval=None):
    """
    Runs all strategies on all watched symbols.
    Returns dict: {
        "best_symbol":    "ETHUSDT" or None,
        "best_strategy":  <Strategy object> or None,
        "best_pf":        float,
        "all_results":    { "BTCUSDT": {...}, "ETHUSDT": {...} }
    }
    """
    symbols  = symbols  or config.WATCH_SYMBOLS
    interval = interval or config.CANDLE_INTERVAL

    all_results  = {}
    best_symbol  = None
    best_strat   = None
    best_pf      = 0.0
    all_passing  = []   # (symbol, strategy, profit_factor)

    for symbol in symbols:
        print(f"\n{'─'*50}")
        print(f"  Backtesting {symbol} on {interval} candles")
        print(f"{'─'*50}")

        # Deep-copy strategies so each symbol gets fresh state
        strats = copy.deepcopy(ALL_STRATEGIES)
        result = run_all_backtests(strats, symbol=symbol, interval=interval)
        all_results[symbol] = result

        for strat in result.get("passing", []):
            pf = result["results"][strat.name].get("profit_factor", 0)
            all_passing.append((symbol, strat, pf))
            if pf > best_pf:
                best_pf     = pf
                best_symbol = symbol
                best_strat  = strat

    print(f"\n{'='*50}")
    print(f"MULTI-SYMBOL SUMMARY")
    print(f"{'='*50}")
    if all_passing:
        print(f"Passing strategies across all symbols:")
        for sym, strat, pf in sorted(all_passing, key=lambda x: -x[2]):
            print(f"  {sym} | {strat.name} | profit_factor={pf:.3f}")
        print(f"\n→ BEST: {best_symbol} with {best_strat.name} (PF={best_pf:.3f})")
        print(f"  Bot will trade {best_symbol} using {best_strat.name}")
    else:
        print("No strategies passed on any symbol.")
        print("Bot stays idle. This is the correct outcome.")
    print(f"{'='*50}\n")

    # Save combined results for dashboard
    import json
    from datetime import datetime
    out = {
        "timestamp":   datetime.utcnow().isoformat(),
        "symbols":     symbols,
        "interval":    interval,
        "all_results": {
            sym: {
                "results": v.get("results", {}),
                "passing": [s.name for s in v.get("passing", [])]
            }
            for sym, v in all_results.items()
        },
        "best_symbol":   best_symbol,
        "best_strategy": best_strat.name if best_strat else None,
        "best_pf":       best_pf,
    }
    out_path = os.path.join(os.path.dirname(__file__), "data", "backtest_results.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        json.dump(out, f, indent=2)

    return {
        "best_symbol":  best_symbol,
        "best_strategy": best_strat,
        "best_pf":       best_pf,
        "all_passing":   all_passing,
        "all_results":   all_results,
    }
