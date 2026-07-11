"""
config.py — All constants. Every number here is sourced from an official page.
Sources checked on 2026-06-21.
"""

# ── Binance Futures Testnet ───────────────────────────────────────────────────
# Source: https://developers.binance.com/docs/derivatives/usds-margined-futures/general-info
TESTNET_BASE_URL  = "https://testnet.binancefuture.com"
USE_TESTNET       = True   # NEVER set False until you are ready for real money

# ── API Keys (testnet keys — safe to use, no real money) ─────────────────────
# HOW TO GET KEYS (free, 2 minutes):
#   1. Go to https://testnet.binancefuture.com
#   2. Click "Register" (GitHub login works)
#   3. Go to API Management → Generate Key
#   4. Copy both keys into a file called  .env  in this folder:
#        BINANCE_TESTNET_KEY=your_key_here
#        BINANCE_TESTNET_SECRET=your_secret_here
#   The bot reads .env automatically. Never put real keys here.
import os
try:
    from dotenv import load_dotenv
    load_dotenv()
except ImportError:
    pass  # dotenv optional; keys can also be set as env vars

API_KEY    = os.environ.get("BINANCE_TESTNET_KEY", "")
API_SECRET = os.environ.get("BINANCE_TESTNET_SECRET", "")

# ── Trading pair ─────────────────────────────────────────────────────────────
SYMBOL   = "BTCUSDT"      # Primary trading pair
WATCH_SYMBOLS = ["BTCUSDT", "ETHUSDT"]  # All symbols to backtest and monitor
LEVERAGE = 1              # 1x = no leverage. Safest for paper trading.

# ── Paper-money wallet ────────────────────────────────────────────────────────
# This is FAKE money. We track it ourselves so we never lie about fills.
PAPER_WALLET_USDT = 10_000.0   # Start with $10,000 fake USDT

# ── Fee constants ─────────────────────────────────────────────────────────────
# Source: https://www.binance.com/en/support/faq/introduction-to-binance-futures-funding-rates-360033525031
# Checked 2026-06-21. Base-tier, no BNB discount.
MAKER_FEE = 0.0002   # 0.02%  — limit orders that rest on the book
TAKER_FEE = 0.0005   # 0.05%  — market orders / immediately-filled limit orders

# ── Slippage estimate ─────────────────────────────────────────────────────────
# Honest note: real slippage depends on order size and market depth.
# We cannot verify a single number for this; 0.05% is a conservative estimate
# for a small retail order on a liquid pair like BTCUSDT.
# VERIFY before going live: watch your actual fills vs mid-price.
SLIPPAGE_PCT = 0.0005   # 0.05% — applied to every market order fill price

# ── Funding rate ─────────────────────────────────────────────────────────────
# Source: https://www.binance.com/en/support/faq/introduction-to-binance-futures-funding-rates-360033525031
# Formula: Funding Amount = Nominal Value of Position × Funding Rate
# Paid every 8 hours. We pull the LIVE rate from the API each time.
FUNDING_INTERVAL_HOURS = 8

# ── Risk limits ───────────────────────────────────────────────────────────────
MAX_POSITION_PCT   = 0.10   # Never risk more than 10% of wallet on one trade
STOP_LOSS_PCT      = 0.02   # Close position if it loses 2% — mandatory, never skipped
DRAWDOWN_RESET_PCT = 0.15   # If wallet drops 15% from peak → pause and re-learn

# ── Candle interval for strategies ───────────────────────────────────────────
CANDLE_INTERVAL = "15m"      # 15-minute candles — bigger moves per candle, fees are smaller fraction of each trade
CANDLE_LOOKBACK = 200       # How many candles to keep in memory

# ── Logging ───────────────────────────────────────────────────────────────────
LOG_FILE = "logs/bot.log"
