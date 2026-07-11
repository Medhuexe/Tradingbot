# AI Trading Bot — Paper Mode

Fake money. Real prices from Binance. Honest math throughout.

---

## What this bot does

- Connects to **Binance Futures Testnet** (real live prices, zero real money)
- Runs three simple strategies (EMA Crossover, RSI Mean Reversion, Bollinger Bounce)
- **Backtests every strategy first** — if it doesn't show a real edge, it doesn't trade
- Applies **real fees** (0.02% maker / 0.05% taker) to every trade
- Applies **real funding charges** every 8 hours
- Applies **slippage** to every fill (0.05%)
- Uses **fractional Kelly criterion** to size positions
- Forces a **mandatory stop-loss** at 2% loss per trade
- **Pauses and resets** if the wallet drops 15% from peak
- Serves a **live dashboard** at http://localhost:5000

---

## Setup (5 minutes)

### 1. Get a free Binance Futures Testnet account

1. Go to **https://testnet.binancefuture.com**
2. Click **Register** (GitHub login works — no ID needed)
3. Go to **API Management** → click **Generate**
4. Copy the **API Key** and **Secret Key** (save them — the secret shows once)

### 2. Install Python dependencies

```bash
pip install -r requirements.txt
```

Python 3.9 or newer required.

### 3. Create your `.env` file

In the `tradingbot/` folder, create a file named `.env`:

```
BINANCE_TESTNET_KEY=paste_your_api_key_here
BINANCE_TESTNET_SECRET=paste_your_secret_here
```

⚠️ Never commit `.env` to git. Never share these keys.
(They're testnet-only keys with fake money, but still — good habit.)

### 4. Run the bot

```bash
python3 run.py
```

### 5. Open the dashboard

Go to **http://localhost:5000** in your browser.

---

## What you'll see on startup

```
AI TRADING BOT — PAPER MODE
Fake money. Real prices. Honest math.

✅ API keys loaded.
✅ Connected to Binance testnet.

Running backtests before trading anything...

BACKTESTER — BTCUSDT 5m candles
Fetching 1000 historical candles from Binance...
Got 1000 candles. From 2026-05-01 to 2026-06-21

Testing: ema_crossover ...   ✅ PASS  (or ❌ FAIL with reason)
Testing: rsi_mean_reversion ... ❌ FAIL
Testing: bollinger_bounce ...   ✅ PASS

RESULT: 2/3 strategies passed.

Trading loop started.
Open http://localhost:5000 to see the dashboard.
Press Ctrl+C to stop.
```

---

## Fee sources (verified 2026-06-21)

| Fee | Value | Source |
|-----|-------|--------|
| Taker fee | 0.05% | https://www.binance.com/en/support/faq/introduction-to-binance-futures-funding-rates-360033525031 |
| Maker fee | 0.02% | Same source |
| Funding interval | 8 hours | Same source |
| Funding formula | Notional × Rate | Same source |
| Testnet base URL | https://testnet.binancefuture.com | https://developers.binance.com/docs/derivatives/usds-margined-futures/general-info |

---

## Key risk settings (edit in `config.py`)

| Setting | Default | Meaning |
|---------|---------|---------|
| STOP_LOSS_PCT | 2% | Forced close if trade loses this much |
| MAX_POSITION_PCT | 10% | Hard cap on position size |
| DRAWDOWN_RESET_PCT | 15% | Pause bot if wallet drops this much from peak |
| LEVERAGE | 1 | No leverage. Change with extreme care. |

---

## Before touching real money — read this

The bot runs on fake money. To switch to real money, you would need to:

1. Set `USE_TESTNET = False` in `config.py`
2. Replace testnet API keys with real Binance keys
3. Add proper error handling for network outages
4. Add a kill switch (manual override to close all positions)
5. Understand that **past backtest performance does not guarantee future results**
6. Understand that **all three strategies can and do lose money in certain market conditions**
7. Start with the smallest amount you can afford to lose entirely

**There is no safe amount of leverage for a beginner.**
**There is no strategy that wins all the time.**
**Fees eat small profits. A 0.05% round-trip fee means you need the price to move 0.1% just to break even.**

---

## File structure

```
tradingbot/
├── run.py                    ← Start here
├── config.py                 ← All settings
├── requirements.txt          ← pip dependencies
├── .env                      ← Your API keys (create this yourself)
├── engine/
│   ├── engine.py             ← Honest engine (prices, fees, funding, P&L)
│   └── sizer.py              ← Kelly criterion + drawdown reset
├── strategies/
│   └── strategies.py         ← EMA, RSI, Bollinger strategies
├── backtester/
│   └── backtester.py         ← Historical test + pass/fail scoring
├── dashboard/
│   └── dashboard.py          ← Flask web UI
├── data/
│   └── backtest_results.json ← Written after each backtest run
└── logs/
    └── bot.log               ← All events logged here
```
