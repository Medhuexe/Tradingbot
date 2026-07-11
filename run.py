"""
run.py — Multi-position trading bot entry point.

Runs one strategy per symbol simultaneously.
BTC and ETH can both have open positions at the same time.
Each uses its own verified strategy. Wallet is shared.
"""

import sys, os, time, threading
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import config
from engine.engine     import HonestEngine
from engine.sizer      import fractional_kelly, DrawdownResetManager
from multi_backtest    import run_multi_backtest
from strategies.strategies import ALL_STRATEGIES
from dashboard.dashboard   import start_dashboard
import copy

TICK_SECONDS      = 30
REBACKTEST_TRADES = 50
IDLE_RECHECK_SEC  = 120


# ── Startup checks ────────────────────────────────────────────────────────────

def check_keys():
    if not config.API_KEY or not config.API_SECRET:
        print("\n" + "="*60)
        print("ERROR: API keys not set.")
        print("Create .env in this folder:")
        print("  BINANCE_TESTNET_KEY=your_key")
        print("  BINANCE_TESTNET_SECRET=your_secret")
        print("Get free keys: https://testnet.binancefuture.com")
        print("="*60 + "\n")
        sys.exit(1)
    print("✅ API keys loaded.")


def check_connection():
    import requests
    for url, label in [
        (config.TESTNET_BASE_URL + "/fapi/v1/time", "testnet"),
        ("https://fapi.binance.com/fapi/v1/time",   "production"),
    ]:
        try:
            if requests.get(url, timeout=5).status_code == 200:
                print(f"✅ Connected to Binance {label}.")
                return
        except Exception:
            continue
    print("ERROR: Cannot reach Binance. Check internet connection.")
    sys.exit(1)


# ── Multi-symbol trading loop ─────────────────────────────────────────────────

def trading_loop(engine: HonestEngine,
                 symbol_strategy_map: dict,
                 reset_mgr: DrawdownResetManager):
    """
    symbol_strategy_map: { "BTCUSDT": <Strategy>, "ETHUSDT": <Strategy> }

    Each tick:
      1. Apply funding to all open positions
      2. Check stop-loss on all open positions
      3. For each symbol: fetch candles, get signal, act on it
      4. Every REBACKTEST_TRADES closed trades: re-run backtests,
         update symbol_strategy_map with freshest edges
    """
    print(f"\n{'='*55}")
    print(f"  MULTI-POSITION TRADING ACTIVE")
    for sym, strat in symbol_strategy_map.items():
        print(f"  {sym}: {strat.name}")
    print(f"  Candles: {config.CANDLE_INTERVAL} | Tick: {TICK_SECONDS}s")
    print(f"{'='*55}")
    print("  Dashboard: http://localhost:5000")
    print(f"{'='*55}\n")

    last_retest_count = 0
    active_map        = dict(symbol_strategy_map)  # mutable copy

    while True:
        try:
            # 1. Funding on all positions
            engine.apply_funding_if_due()

            # 2. Stop-loss on all positions
            engine.check_stop_loss()

            # 3. Drawdown reset
            reset_mgr.check_and_trigger(engine)
            if engine.is_paused:
                if reset_mgr.can_resume():
                    print("\nCooldown done. Re-running multi-symbol backtests...")
                    bt = run_multi_backtest()
                    new_map = _build_symbol_map(bt)
                    if new_map and reset_mgr.resume(engine, list(new_map.values())):
                        active_map = new_map
                        print(f"Resumed. Trading: {list(active_map.keys())}")
                else:
                    rem = int(DrawdownResetManager.COOLDOWN_SECONDS -
                              (time.time() - (reset_mgr.reset_time or time.time())))
                    print(f"  [paused] cooldown: {rem}s remaining")
                time.sleep(TICK_SECONDS)
                continue

            # 4. Per-symbol tick
            for symbol, strategy in list(active_map.items()):
                try:
                    candles = engine.feed.get_klines(
                        symbol, config.CANDLE_INTERVAL, limit=config.CANDLE_LOOKBACK)
                except Exception as e:
                    print(f"  [tick] {symbol} price fetch failed: {e}")
                    continue

                sig = strategy.signal(candles)
                if sig is None:
                    print(f"  [tick] {symbol} | {strategy.name} | no signal")
                    continue

                print(f"  [tick] {symbol} | {strategy.name} | signal={sig}")

                # Kelly sizing — symbol-specific trade history
                sym_trades = [t for t in engine.trade_log if t.get("symbol") == symbol]
                kelly_pct  = fractional_kelly(sym_trades) if sym_trades else config.MAX_POSITION_PCT
                risk_pct   = kelly_pct * reset_mgr.size_multiplier()

                if risk_pct <= 0:
                    print(f"  [tick] {symbol} Kelly=0 — no edge, skipping.")
                    continue

                if sig == "CLOSE":
                    if symbol in engine.positions:
                        result = engine.close_position(symbol, "strategy_signal")
                        if result:
                            reset_mgr.on_trade_closed()

                elif sig in ("LONG", "SHORT"):
                    # Flip if opposite position open
                    if symbol in engine.positions:
                        if engine.positions[symbol].side != sig:
                            engine.close_position(symbol, "strategy_flip")
                            reset_mgr.on_trade_closed()

                    if symbol not in engine.positions:
                        engine.open_position(symbol, sig, strategy.name, risk_pct=risk_pct)

            # 5. Re-learn every N closed trades
            count = len(engine.trade_log)
            if (count - last_retest_count) >= REBACKTEST_TRADES:
                print(f"\n[re-learn] {count} trades closed. Re-running backtests...")
                bt      = run_multi_backtest()
                new_map = _build_symbol_map(bt)
                if new_map:
                    active_map = new_map
                    print(f"[re-learn] Updated: {list(active_map.keys())}")
                else:
                    print("[re-learn] No passing strategies. Keeping current map.")
                last_retest_count = count

        except KeyboardInterrupt:
            raise
        except Exception as e:
            print(f"  [tick] unexpected error: {e}")

        time.sleep(TICK_SECONDS)


def _build_symbol_map(bt_result: dict) -> dict:
    """
    Builds a symbol → strategy map from backtest results.
    Includes ALL passing strategies across ALL symbols,
    not just the single best one. This enables true multi-position trading.
    Returns {} if nothing passes.
    """
    symbol_map = {}
    for symbol, strat, pf in bt_result.get("all_passing", []):
        if symbol not in symbol_map:
            # First passing strategy per symbol (sorted by PF descending in multi_backtest)
            symbol_map[symbol] = strat
            print(f"  → {symbol}: {strat.name} (PF={pf:.3f})")
    return symbol_map


# ── Entry point ───────────────────────────────────────────────────────────────

def main():
    print("\n" + "="*60)
    print("  AI TRADING BOT — PAPER MODE (MULTI-POSITION)")
    print(f"  Watching: {config.WATCH_SYMBOLS}")
    print(f"  Candles:  {config.CANDLE_INTERVAL}")
    print("  Fake money. Real prices. Honest math.")
    print("="*60 + "\n")

    check_keys()
    check_connection()

    print(f"\nBacktesting all {len(ALL_STRATEGIES)} strategies on {config.WATCH_SYMBOLS}...\n")
    bt          = run_multi_backtest()
    active_map  = _build_symbol_map(bt)

    if active_map:
        print(f"\n✅ {len(active_map)} symbol(s) with verified edge:")
        for sym, strat in active_map.items():
            print(f"   {sym} → {strat.name}")
    else:
        print("\nNo strategies passed on any symbol. Bot will idle.")
        print("Re-checking every 2 minutes.")

    engine    = HonestEngine()
    reset_mgr = DrawdownResetManager()

    # Dashboard
    dash_thread = threading.Thread(
        target=start_dashboard,
        args=(engine, fractional_kelly, reset_mgr),
        daemon=True
    )
    dash_thread.start()
    time.sleep(1)

    try:
        if active_map:
            trading_loop(engine, active_map, reset_mgr)
        else:
            print("\nIdle. Re-running backtests every 2 minutes...\n")
            while True:
                time.sleep(IDLE_RECHECK_SEC)
                bt         = run_multi_backtest()
                active_map = _build_symbol_map(bt)
                if active_map:
                    print(f"Strategies found. Starting multi-position loop.")
                    trading_loop(engine, active_map, reset_mgr)
                    break

    except KeyboardInterrupt:
        s = engine.status()
        print(f"\n\nStopped. Final status:")
        print(f"  Wallet:        ${s['wallet']:,.2f}")
        print(f"  Total P&L:     ${s['total_pnl']:+,.2f} ({s['total_pnl_pct']:+.3f}%)")
        print(f"  Total trades:  {s['total_trades']}")
        print(f"  Win rate:      {s['win_rate']}%")
        print(f"  Fees paid:     ${s['total_fees_paid']:.4f}")
        print(f"  Open positions at shutdown: {list(engine.positions.keys()) or 'none'}")
        print(f"\n  All paper trades. No real money used.")
        sys.exit(0)


if __name__ == "__main__":
    main()
