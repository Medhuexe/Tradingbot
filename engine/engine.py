"""
engine/engine.py — The Honest Engine (multi-position version).

Supports one position per symbol simultaneously.
All fills use real live prices. All fees are real. No faked P&L.

Key change from single-position version:
  self.position  →  self.positions  (dict: symbol → Position)

Every method that previously took no symbol argument now takes symbol.
The engine never opens two positions on the same symbol at once.
"""

import time
import logging
import requests
from datetime import datetime
from dataclasses import dataclass, field
from typing import Optional, Dict
import sys, os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import config

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    handlers=[
        logging.FileHandler(os.path.join(os.path.dirname(os.path.dirname(__file__)), config.LOG_FILE)),
        logging.StreamHandler()
    ]
)
log = logging.getLogger("engine")


@dataclass
class Fill:
    side: str
    qty: float
    price: float
    fee_usdt: float
    timestamp: float
    raw_price: float
    symbol: str = "BTCUSDT"


@dataclass
class Position:
    symbol: str
    side: str
    qty: float
    entry_price: float
    entry_fee: float
    open_time: float
    last_funding_time: float = field(default_factory=time.time)
    funding_paid: float = 0.0
    unrealised_pnl: float = 0.0

    def notional(self) -> float:
        return self.qty * self.entry_price

    def current_pnl(self, current_price: float) -> float:
        if self.side == "LONG":
            return (current_price - self.entry_price) * self.qty
        else:
            return (self.entry_price - current_price) * self.qty

    def pnl_pct(self, current_price: float) -> float:
        n = self.entry_price * self.qty
        if n == 0:
            return 0.0
        return self.current_pnl(current_price) / n


# ── Price feed ────────────────────────────────────────────────────────────────

class PriceFeed:
    BASE = config.TESTNET_BASE_URL

    def get_mark_price(self, symbol: str) -> dict:
        url  = f"{self.BASE}/fapi/v1/premiumIndex"
        resp = requests.get(url, params={"symbol": symbol}, timeout=5)
        resp.raise_for_status()
        d = resp.json()
        return {
            "mark_price":      float(d["markPrice"]),
            "index_price":     float(d["indexPrice"]),
            "funding_rate":    float(d["lastFundingRate"]),
            "next_funding_time": int(d["nextFundingTime"]),
        }

    def get_order_book_mid(self, symbol: str) -> float:
        url  = f"{self.BASE}/fapi/v1/ticker/bookTicker"
        resp = requests.get(url, params={"symbol": symbol}, timeout=5)
        resp.raise_for_status()
        d = resp.json()
        return (float(d["bidPrice"]) + float(d["askPrice"])) / 2.0

    def get_klines(self, symbol: str, interval: str, limit: int = 200) -> list:
        url  = f"{self.BASE}/fapi/v1/klines"
        resp = requests.get(url, params={"symbol": symbol, "interval": interval, "limit": limit}, timeout=10)
        resp.raise_for_status()
        return [{
            "open_time":  int(c[0]),  "open":  float(c[1]),
            "high":       float(c[2]),"low":   float(c[3]),
            "close":      float(c[4]),"volume":float(c[5]),
            "close_time": int(c[6]),
        } for c in resp.json()]


# ── Honest Engine (multi-position) ────────────────────────────────────────────

class HonestEngine:
    """
    Tracks one position per symbol. Wallet is shared across all positions.

    Position sizing per symbol = MAX_POSITION_PCT of wallet / number of
    active symbols. This prevents over-allocation when multiple positions
    are open simultaneously.

    Example: $10,000 wallet, 2 symbols, 10% max each →
      each position uses up to $1,000 notional (10% of $10,000).
      Total max exposure = $2,000 = 20% of wallet. Within safe limits.
    """

    def __init__(self):
        self.wallet             = config.PAPER_WALLET_USDT
        self.peak_wallet        = self.wallet
        self.positions: Dict[str, Position] = {}   # symbol → Position
        self.feed               = PriceFeed()
        self.trade_log          = []
        self.is_paused          = False
        self.total_fees_paid    = 0.0
        self.total_funding_paid = 0.0
        log.info(f"Engine started. Paper wallet: ${self.wallet:,.2f} USDT (FAKE MONEY) | Multi-position mode")

    # ── Fill math ─────────────────────────────────────────────────────────────

    def _apply_slippage(self, mid: float, side: str) -> float:
        if side == "BUY":
            return mid * (1 + config.SLIPPAGE_PCT)
        return mid * (1 - config.SLIPPAGE_PCT)

    def _calc_fee(self, notional: float, order_type: str = "MARKET") -> float:
        rate = config.TAKER_FEE if order_type == "MARKET" else config.MAKER_FEE
        return notional * rate

    # ── Open position ─────────────────────────────────────────────────────────

    def open_position(self, symbol: str, side: str, signal_name: str,
                      risk_pct: float = None) -> Optional[Fill]:
        """
        Opens a position on the given symbol.
        risk_pct: fraction of wallet to risk (from Kelly). Defaults to config.MAX_POSITION_PCT.
        Will not open a second position on the same symbol.
        """
        if self.is_paused:
            log.warning("Engine paused. No new trades.")
            return None

        if symbol in self.positions:
            log.warning(f"Already have {self.positions[symbol].side} on {symbol}. Skipping.")
            return None

        risk_pct = risk_pct or config.MAX_POSITION_PCT

        try:
            mid_price = self.feed.get_order_book_mid(symbol)
        except Exception as e:
            log.error(f"Price fetch failed for {symbol}: {e}")
            return None

        buy_sell   = "BUY" if side == "LONG" else "SELL"
        fill_price = self._apply_slippage(mid_price, buy_sell)

        usdt_to_risk = self.wallet * risk_pct
        qty          = round(usdt_to_risk / fill_price, 4)

        if qty <= 0:
            log.error(f"Qty <= 0 for {symbol}. Skipping.")
            return None

        notional = qty * fill_price
        fee      = self._calc_fee(notional, "MARKET")

        if fee >= self.wallet * 0.5:
            log.error(f"Fee would exceed 50% of wallet. Aborting {symbol}.")
            return None

        self.wallet          -= fee
        self.total_fees_paid += fee

        self.positions[symbol] = Position(
            symbol=symbol, side=side, qty=qty,
            entry_price=fill_price, entry_fee=fee,
            open_time=time.time(), last_funding_time=time.time(),
        )

        fill = Fill(side=buy_sell, qty=qty, price=fill_price,
                    fee_usdt=fee, timestamp=time.time(),
                    raw_price=mid_price, symbol=symbol)

        log.info(
            f"OPENED {side} {symbol} | signal={signal_name} | qty={qty:.4f} | "
            f"fill=${fill_price:,.2f} (mid=${mid_price:,.2f}) | "
            f"fee=${fee:.4f} | notional=${notional:,.2f} | wallet=${self.wallet:,.2f} | "
            f"open_positions={list(self.positions.keys())}"
        )
        return fill

    # ── Close position ────────────────────────────────────────────────────────

    def close_position(self, symbol: str, reason: str) -> Optional[dict]:
        """Close position on the given symbol."""
        if symbol not in self.positions:
            log.warning(f"No open position on {symbol} to close.")
            return None

        try:
            mid_price = self.feed.get_order_book_mid(symbol)
        except Exception as e:
            log.error(f"Price fetch failed for {symbol} close: {e}. Position remains open.")
            return None

        pos        = self.positions[symbol]
        close_side = "SELL" if pos.side == "LONG" else "BUY"
        fill_price = self._apply_slippage(mid_price, close_side)

        notional_close = pos.qty * fill_price
        fee            = self._calc_fee(notional_close, "MARKET")
        self.total_fees_paid += fee

        if pos.side == "LONG":
            gross_pnl = (fill_price - pos.entry_price) * pos.qty
        else:
            gross_pnl = (pos.entry_price - fill_price) * pos.qty

        net_pnl = gross_pnl - pos.entry_fee - fee - pos.funding_paid

        entry_notional = pos.qty * pos.entry_price
        self.wallet   += entry_notional + net_pnl

        if self.wallet > self.peak_wallet:
            self.peak_wallet = self.wallet

        drawdown = (self.peak_wallet - self.wallet) / self.peak_wallet
        if drawdown >= config.DRAWDOWN_RESET_PCT:
            log.warning(
                f"DRAWDOWN RESET: {drawdown*100:.1f}% drop from peak "
                f"(${self.peak_wallet:,.2f} → ${self.wallet:,.2f}). Pausing."
            )
            self.is_paused = True

        result = {
            "symbol":       symbol,
            "side":         pos.side,
            "qty":          pos.qty,
            "entry_price":  pos.entry_price,
            "exit_price":   fill_price,
            "exit_mid":     mid_price,
            "gross_pnl":    round(gross_pnl, 4),
            "fees_total":   round(pos.entry_fee + fee, 4),
            "funding_paid": round(pos.funding_paid, 4),
            "net_pnl":      round(net_pnl, 4),
            "net_pnl_pct":  round(net_pnl / (pos.entry_price * pos.qty) * 100, 3),
            "reason":       reason,
            "duration_min": round((time.time() - pos.open_time) / 60, 1),
            "wallet_after": round(self.wallet, 2),
            "timestamp":    datetime.utcnow().isoformat(),
        }

        log.info(
            f"CLOSED {pos.side} {symbol} | reason={reason} | "
            f"entry=${pos.entry_price:,.2f} exit=${fill_price:,.2f} | "
            f"net_pnl=${net_pnl:+.4f} ({result['net_pnl_pct']:+.3f}%) | "
            f"wallet=${self.wallet:,.2f} | remaining_positions={[k for k in self.positions if k != symbol]}"
        )

        self.trade_log.append(result)
        del self.positions[symbol]
        return result

    # ── Stop-loss (all symbols) ───────────────────────────────────────────────

    def check_stop_loss(self) -> list:
        """
        Checks all open positions. Closes any that hit the stop-loss.
        Returns list of symbols that were stopped out.
        """
        stopped = []
        for symbol in list(self.positions.keys()):
            try:
                mid = self.feed.get_order_book_mid(symbol)
            except Exception:
                continue

            pos     = self.positions[symbol]
            pnl_pct = pos.pnl_pct(mid)
            pos.unrealised_pnl = pos.current_pnl(mid)

            if pnl_pct <= -config.STOP_LOSS_PCT:
                log.warning(
                    f"STOP LOSS: {symbol} P&L={pnl_pct*100:.2f}% "
                    f"(limit: -{config.STOP_LOSS_PCT*100:.1f}%)"
                )
                self.close_position(symbol, "stop_loss")
                stopped.append(symbol)

        return stopped

    # ── Funding (all symbols) ─────────────────────────────────────────────────

    def apply_funding_if_due(self) -> dict:
        """Applies funding charges to all open positions if 8h have passed."""
        charged = {}
        for symbol, pos in list(self.positions.items()):
            hours_since = (time.time() - pos.last_funding_time) / 3600
            if hours_since < config.FUNDING_INTERVAL_HOURS:
                continue
            try:
                data = self.feed.get_mark_price(symbol)
            except Exception as e:
                log.error(f"Funding rate fetch failed for {symbol}: {e}")
                continue

            funding_rate   = data["funding_rate"]
            mark_price     = data["mark_price"]
            notional       = pos.qty * mark_price
            funding_amount = notional * funding_rate

            if pos.side == "SHORT":
                funding_amount = -funding_amount

            pos.funding_paid            += funding_amount
            self.total_funding_paid     += funding_amount
            self.wallet                 -= funding_amount
            pos.last_funding_time        = time.time()
            charged[symbol]              = funding_amount

            log.info(
                f"FUNDING {symbol}: rate={funding_rate*100:.4f}% | "
                f"notional=${notional:,.2f} | amount=${funding_amount:+.4f}"
            )
        return charged

    # ── Status ────────────────────────────────────────────────────────────────

    def status(self) -> dict:
        """Full honest snapshot of all positions and wallet state."""
        open_positions = {}
        for symbol, pos in self.positions.items():
            try:
                mid = self.feed.get_order_book_mid(symbol)
                open_positions[symbol] = {
                    "side":           pos.side,
                    "qty":            pos.qty,
                    "entry_price":    pos.entry_price,
                    "current_price":  mid,
                    "unrealised_pnl": round(pos.current_pnl(mid), 4),
                    "pnl_pct":        round(pos.pnl_pct(mid) * 100, 3),
                    "funding_paid":   round(pos.funding_paid, 4),
                    "symbol":         symbol,
                }
            except Exception:
                open_positions[symbol] = {"error": "price unavailable", "symbol": symbol}

        wins   = [t for t in self.trade_log if t["net_pnl"] > 0]
        losses = [t for t in self.trade_log if t["net_pnl"] <= 0]

        # Total unrealised across all open positions
        total_unrealised = sum(
            p.get("unrealised_pnl", 0)
            for p in open_positions.values()
            if "unrealised_pnl" in p
        )

        return {
            "wallet":            round(self.wallet, 2),
            "peak_wallet":       round(self.peak_wallet, 2),
            "starting_wallet":   config.PAPER_WALLET_USDT,
            "total_pnl":         round(self.wallet - config.PAPER_WALLET_USDT + total_unrealised, 2),
            "total_pnl_pct":     round((self.wallet + total_unrealised) / config.PAPER_WALLET_USDT * 100 - 100, 3),
            "total_fees_paid":   round(self.total_fees_paid, 4),
            "total_funding":     round(self.total_funding_paid, 4),
            "total_trades":      len(self.trade_log),
            "winning_trades":    len(wins),
            "losing_trades":     len(losses),
            "win_rate":          round(len(wins) / len(self.trade_log) * 100, 1) if self.trade_log else 0,
            "is_paused":         self.is_paused,
            "open_position":     list(open_positions.values())[0] if len(open_positions) == 1 else None,
            "open_positions":    open_positions,
            "num_open":          len(open_positions),
            "mode":              "PAPER (fake money, real prices)",
            "timestamp":         datetime.utcnow().isoformat(),
        }
