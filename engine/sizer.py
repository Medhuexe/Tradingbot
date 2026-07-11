"""
engine/sizer.py — Fractional Kelly Criterion position sizing.

Plain English:
  The Kelly Criterion answers: "What fraction of my bankroll should I bet
  on this trade to grow my money as fast as possible without going broke?"

  Full Kelly is mathematically optimal but feels terrifying in practice —
  a few bad trades in a row can wipe you out. We use HALF Kelly, which
  cuts the recommended size in half. This sacrifices some growth speed
  in exchange for much better survival odds.

  Formula (for binary win/loss bets):
    f* = (win_rate × avg_win - loss_rate × avg_loss) / avg_win

  f* is the Kelly fraction. We multiply it by 0.5 (half Kelly).
  We then clamp to [0, MAX_POSITION_PCT] as a hard safety cap.

  If there's not enough trade history, we fall back to a flat 5% of wallet.

Source for Kelly formula:
  Kelly, J.L. (1956). "A New Interpretation of Information Rate."
  Bell System Technical Journal, 35(4), pp.917–926.
  (This is a mathematical paper — the formula itself is in the public domain.)
"""

import sys
import os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config


MIN_TRADES_FOR_KELLY = 10   # need at least 10 trades before trusting the formula
KELLY_FRACTION       = 0.5  # half Kelly = safer, slower growth
FALLBACK_RISK_PCT    = 0.05 # 5% of wallet when not enough history


def fractional_kelly(trade_log: list) -> float:
    """
    Takes the bot's real trade history and returns the recommended
    fraction of wallet to risk on the next trade.

    Returns a value between 0 and config.MAX_POSITION_PCT.
    Never returns a negative number (Kelly can go negative when a
    strategy has no edge — we interpret that as "don't trade").
    """
    if len(trade_log) < MIN_TRADES_FOR_KELLY:
        return FALLBACK_RISK_PCT

    net_pnls = [t["net_pnl"] for t in trade_log]
    wins     = [p for p in net_pnls if p > 0]
    losses   = [abs(p) for p in net_pnls if p <= 0]

    if not wins or not losses:
        return FALLBACK_RISK_PCT

    win_rate  = len(wins) / len(net_pnls)
    loss_rate = 1 - win_rate
    avg_win   = sum(wins)  / len(wins)
    avg_loss  = sum(losses)/ len(losses)

    if avg_win == 0:
        return 0.0

    # Kelly formula
    kelly_f = (win_rate * avg_win - loss_rate * avg_loss) / avg_win
    half_kelly = kelly_f * KELLY_FRACTION

    if half_kelly <= 0:
        # Negative Kelly = strategy has no edge right now. Don't trade.
        return 0.0

    # Hard cap: never exceed MAX_POSITION_PCT regardless of Kelly
    clamped = min(half_kelly, config.MAX_POSITION_PCT)
    return round(clamped, 4)


def kelly_summary(trade_log: list) -> dict:
    """Returns a human-readable breakdown of the Kelly calculation."""
    if len(trade_log) < MIN_TRADES_FOR_KELLY:
        return {
            "status":         "insufficient_data",
            "trades_needed":  MIN_TRADES_FOR_KELLY - len(trade_log),
            "using_fallback": True,
            "risk_pct":       FALLBACK_RISK_PCT * 100,
        }

    net_pnls = [t["net_pnl"] for t in trade_log]
    wins     = [p for p in net_pnls if p > 0]
    losses   = [abs(p) for p in net_pnls if p <= 0]
    win_rate = len(wins) / len(net_pnls) if net_pnls else 0

    avg_win  = sum(wins)  / len(wins)  if wins   else 0
    avg_loss = sum(losses)/ len(losses) if losses else 0

    if avg_win > 0:
        raw_kelly = (win_rate * avg_win - (1 - win_rate) * avg_loss) / avg_win
    else:
        raw_kelly = 0.0

    half_kelly = raw_kelly * KELLY_FRACTION
    final      = max(0.0, min(half_kelly, config.MAX_POSITION_PCT))

    return {
        "status":        "active",
        "trades_used":   len(trade_log),
        "win_rate_pct":  round(win_rate * 100, 1),
        "avg_win_usdt":  round(avg_win, 4),
        "avg_loss_usdt": round(avg_loss, 4),
        "raw_kelly_pct": round(raw_kelly * 100, 2),
        "half_kelly_pct":round(half_kelly * 100, 2),
        "final_risk_pct":round(final * 100, 2),
        "capped_at":     config.MAX_POSITION_PCT * 100,
        "has_edge":      raw_kelly > 0,
    }


# ── Drawdown Reset Logic ──────────────────────────────────────────────────────

class DrawdownResetManager:
    """
    When the bot loses too much, it pauses, reviews what went wrong,
    then resumes with reduced size.

    "Reset and learn" means:
      1. Stop trading immediately when wallet drops 15% from its peak.
      2. Wait for the cooldown period.
      3. Re-run the backtester to check if strategies still pass.
      4. If they do, resume with half normal size for 5 trades.
      5. If they don't, stay paused and alert the user.

    This prevents the classic spiral: bot loses → bets bigger to recover → loses more.
    """

    COOLDOWN_SECONDS   = 3600   # 1 hour pause after drawdown trigger
    RECOVERY_TRADES    = 5      # trade with half size for this many trades after reset
    RECOVERY_SIZE_MULT = 0.5    # use 50% of normal Kelly size during recovery

    def __init__(self):
        self.in_reset        = False
        self.reset_time      = None
        self.recovery_trades_left = 0

    def check_and_trigger(self, engine) -> bool:
        """
        Pass the engine object. Returns True if we just triggered a reset.
        """
        if engine.is_paused and not self.in_reset:
            self.in_reset = True
            self.reset_time = __import__("time").time()
            self.recovery_trades_left = self.RECOVERY_TRADES
            return True
        return False

    def can_resume(self) -> bool:
        """Returns True if cooldown has passed."""
        if not self.in_reset:
            return True
        elapsed = __import__("time").time() - (self.reset_time or 0)
        return elapsed >= self.COOLDOWN_SECONDS

    def resume(self, engine, passing_strategies: list) -> bool:
        """
        Resumes the bot after verifying strategies still pass.
        Returns True if resumed, False if strategies no longer pass.
        """
        if not passing_strategies:
            print("DRAWDOWN RESET: No passing strategies. Staying paused.")
            return False

        engine.is_paused = False
        self.in_reset = False
        print(f"DRAWDOWN RESET: Resuming with {self.recovery_trades_left} "
              f"recovery trades at {self.RECOVERY_SIZE_MULT*100:.0f}% size.")
        return True

    def size_multiplier(self) -> float:
        """Returns the position size multiplier (1.0 normally, 0.5 in recovery)."""
        if self.recovery_trades_left > 0:
            return self.RECOVERY_SIZE_MULT
        return 1.0

    def on_trade_closed(self):
        """Call after each trade closes during recovery."""
        if self.recovery_trades_left > 0:
            self.recovery_trades_left -= 1
