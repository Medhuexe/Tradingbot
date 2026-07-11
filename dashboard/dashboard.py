"""
dashboard/dashboard.py

Flask web server that serves the live trading dashboard.
Open http://localhost:5000 in your browser after starting run.py.

The dashboard auto-refreshes every 5 seconds.
It reads live state from the shared bot object — no separate process needed.
"""

from flask import Flask, jsonify, render_template_string
import json
import os
import sys
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

app = Flask(__name__)

# These are set by run.py when the bot starts
_engine_ref    = None
_sizer_ref     = None
_reset_mgr_ref = None


def init_dashboard(engine, sizer_fn, reset_mgr):
    global _engine_ref, _sizer_ref, _reset_mgr_ref
    _engine_ref    = engine
    _sizer_ref     = sizer_fn
    _reset_mgr_ref = reset_mgr


DASHBOARD_HTML = """
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta http-equiv="refresh" content="5">
  <title>TradingBot Dashboard</title>
  <style>
    * { box-sizing: border-box; margin: 0; padding: 0; }
    body { background: #0d1117; color: #e6edf3; font-family: 'Courier New', monospace; padding: 20px; }
    h1 { color: #58a6ff; margin-bottom: 4px; font-size: 22px; }
    .subtitle { color: #8b949e; font-size: 12px; margin-bottom: 20px; }
    .grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(280px, 1fr)); gap: 16px; margin-bottom: 20px; }
    .card { background: #161b22; border: 1px solid #30363d; border-radius: 8px; padding: 16px; }
    .card h2 { color: #58a6ff; font-size: 13px; text-transform: uppercase; margin-bottom: 12px; letter-spacing: 1px; }
    .metric { display: flex; justify-content: space-between; margin-bottom: 8px; font-size: 13px; }
    .metric .label { color: #8b949e; }
    .metric .value { color: #e6edf3; font-weight: bold; }
    .value.pos { color: #3fb950; }
    .value.neg { color: #f85149; }
    .value.warn{ color: #d29922; }
    .badge { display: inline-block; padding: 2px 8px; border-radius: 4px; font-size: 11px; font-weight: bold; }
    .badge.paper   { background: #1f3a5f; color: #58a6ff; }
    .badge.paused  { background: #3d1f1f; color: #f85149; }
    .badge.running { background: #1f3d1f; color: #3fb950; }
    .badge.long    { background: #1f3d1f; color: #3fb950; }
    .badge.short   { background: #3d1f1f; color: #f85149; }
    table { width: 100%; border-collapse: collapse; font-size: 12px; }
    th { text-align: left; color: #8b949e; padding: 6px 8px; border-bottom: 1px solid #30363d; }
    td { padding: 6px 8px; border-bottom: 1px solid #21262d; }
    tr:hover td { background: #1c2128; }
    .pass { color: #3fb950; } .fail { color: #f85149; }
    .refresh { color: #8b949e; font-size: 11px; text-align: right; margin-top: 12px; }
    .no-data { color: #8b949e; font-size: 12px; padding: 12px 0; }
  </style>
</head>
<body>
  <h1>🤖 Trading Bot Dashboard</h1>
  <p class="subtitle">Auto-refreshes every 5 seconds &nbsp;|&nbsp; <span id="ts"></span></p>

  <div id="root">Loading...</div>

  <script>
  async function load() {
    const r = await fetch('/api/status');
    const d = await r.json();
    document.getElementById('ts').textContent = d.timestamp + ' UTC';

    const pnlClass = v => v > 0 ? 'pos' : v < 0 ? 'neg' : '';
    const fmt = (v, prefix='$') => prefix + parseFloat(v).toLocaleString('en', {minimumFractionDigits:2, maximumFractionDigits:2});
    const fmtPct = v => (v > 0 ? '+' : '') + parseFloat(v).toFixed(3) + '%';

    const modeBadge = d.is_paused
      ? '<span class="badge paused">⏸ PAUSED (DRAWDOWN RESET)</span>'
      : '<span class="badge running">▶ RUNNING</span>';

    const pos = d.open_position;
    const posHtml = pos && !pos.error ? `
      <div class="metric"><span class="label">Side</span><span class="badge ${pos.side.toLowerCase()}">${pos.side}</span></div>
      <div class="metric"><span class="label">Qty</span><span class="value">${pos.qty} BTC</span></div>
      <div class="metric"><span class="label">Entry</span><span class="value">${fmt(pos.entry_price)}</span></div>
      <div class="metric"><span class="label">Now</span><span class="value">${fmt(pos.current_price)}</span></div>
      <div class="metric"><span class="label">Unrealised P&L</span><span class="value ${pnlClass(pos.unrealised_pnl)}">${fmt(pos.unrealised_pnl)} (${fmtPct(pos.pnl_pct)})</span></div>
      <div class="metric"><span class="label">Funding paid</span><span class="value neg">${fmt(pos.funding_paid)}</span></div>
    ` : `<p class="no-data">No open position.</p>`;

    const kelly = d.kelly || {};
    const kellyHtml = kelly.status === 'active' ? `
      <div class="metric"><span class="label">Win rate</span><span class="value">${kelly.win_rate_pct}%</span></div>
      <div class="metric"><span class="label">Avg win</span><span class="value pos">${fmt(kelly.avg_win_usdt)}</span></div>
      <div class="metric"><span class="label">Avg loss</span><span class="value neg">${fmt(kelly.avg_loss_usdt)}</span></div>
      <div class="metric"><span class="label">Raw Kelly</span><span class="value">${kelly.raw_kelly_pct}%</span></div>
      <div class="metric"><span class="label">Half Kelly</span><span class="value">${kelly.half_kelly_pct}%</span></div>
      <div class="metric"><span class="label">Risk per trade</span><span class="value ${kelly.has_edge ? 'pos':'neg'}">${kelly.final_risk_pct}% ${kelly.has_edge ? '✅':'❌ no edge'}</span></div>
    ` : `<p class="no-data">Need ${kelly.trades_needed || 10} more trades. Using flat 5% for now.</p>`;

    let tradesHtml = '<p class="no-data">No trades yet.</p>';
    if (d.trade_log && d.trade_log.length > 0) {
      const rows = d.trade_log.slice().reverse().slice(0, 20).map(t => `
        <tr>
          <td>${t.timestamp ? t.timestamp.slice(0,19) : '-'}</td>
          <td>${t.side}</td>
          <td>${fmt(t.entry_price)}</td>
          <td>${fmt(t.exit_price)}</td>
          <td class="${t.net_pnl > 0 ? 'pass' : 'fail'}">${fmt(t.net_pnl)}</td>
          <td>${t.reason}</td>
        </tr>`).join('');
      tradesHtml = `
        <table>
          <tr><th>Time (UTC)</th><th>Side</th><th>Entry</th><th>Exit</th><th>Net P&L</th><th>Reason</th></tr>
          ${rows}
        </table>`;
    }

    let backtestHtml = '<p class="no-data">Not run yet.</p>';
    if (d.backtest) {
      const bt = d.backtest;
      // Multi-symbol format
      if (bt.all_results) {
        const bestLine = bt.best_symbol
          ? `<div class="metric" style="margin-bottom:10px"><span class="label">🏆 Best edge</span>
             <span class="value pos">${bt.best_symbol} | ${bt.best_strategy} | PF=${bt.best_pf?.toFixed(3)}</span></div>`
          : `<div class="metric"><span class="label">Best edge</span><span class="value neg">None passing</span></div>`;
        const symbolBlocks = Object.entries(bt.all_results).map(([sym, data]) => {
          const rows = Object.entries(data.results || {}).map(([name, r]) =>
            `<div class="metric" style="padding-left:12px">
               <span class="label">${name}</span>
               <span class="value ${r.passed ? 'pos':'neg'}">${r.passed ? '✅ PF='+r.profit_factor+' WR='+r.win_rate+'%' : '❌ '+r.reason}</span>
             </div>`).join('');
          return `<div style="margin-bottom:8px"><strong style="color:#58a6ff">${sym}</strong>${rows}</div>`;
        }).join('');
        backtestHtml = bestLine + symbolBlocks;
      } else {
        // Legacy single-symbol format
        backtestHtml = Object.entries(bt.results || {}).map(([name, r]) => `
          <div class="metric">
            <span class="label">${name}</span>
            <span class="value ${r.passed ? 'pos' : 'neg'}">${r.passed ? '✅ PASS' : '❌ '+r.reason}</span>
          </div>
          ${r.passed ? `<div class="metric" style="padding-left:12px"><span class="label">Win rate / PF / Net P&L</span>
            <span class="value">${r.win_rate}% / ${r.profit_factor} / ${fmt(r.net_pnl_usdt)}</span></div>` : ''}
        `).join('');
      }
    }

    document.getElementById('root').innerHTML = `
      <div class="grid">
        <div class="card">
          <h2>💰 Wallet</h2>
          <div class="metric"><span class="label">Mode</span><span class="badge paper">PAPER</span></div>
          <div class="metric"><span class="label">Status</span>${modeBadge}</div>
          <div class="metric"><span class="label">Balance</span><span class="value">${fmt(d.wallet)}</span></div>
          <div class="metric"><span class="label">Starting</span><span class="value">${fmt(d.starting_wallet)}</span></div>
          <div class="metric"><span class="label">Total P&L</span><span class="value ${pnlClass(d.total_pnl)}">${fmt(d.total_pnl)} (${fmtPct(d.total_pnl_pct)})</span></div>
          <div class="metric"><span class="label">Peak wallet</span><span class="value">${fmt(d.peak_wallet)}</span></div>
          <div class="metric"><span class="label">Total fees paid</span><span class="value neg">${fmt(d.total_fees_paid)}</span></div>
          <div class="metric"><span class="label">Total funding</span><span class="value neg">${fmt(d.total_funding)}</span></div>
        </div>

        <div class="card">
          <h2>📊 Trade Stats</h2>
          <div class="metric"><span class="label">Total trades</span><span class="value">${d.total_trades}</span></div>
          <div class="metric"><span class="label">Wins</span><span class="value pos">${d.winning_trades}</span></div>
          <div class="metric"><span class="label">Losses</span><span class="value neg">${d.losing_trades}</span></div>
          <div class="metric"><span class="label">Win rate</span><span class="value">${d.win_rate}%</span></div>
        </div>

        <div class="card">
          <h2>📍 Open Positions (${d.num_open || 0})</h2>
          ${posHtml}
        </div>

        <div class="card">
          <h2>⚖️ Kelly Sizing</h2>
          ${kellyHtml}
        </div>
      </div>

      <div class="card" style="margin-bottom:16px">
        <h2>🧪 Backtest Results</h2>
        ${backtestHtml}
      </div>

      <div class="card">
        <h2>📋 Recent Trades (last 20)</h2>
        ${tradesHtml}
      </div>

      <p class="refresh">Next refresh in 5 seconds</p>
    `;
  }
  load();
  </script>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(DASHBOARD_HTML)


@app.route("/api/status")
def api_status():
    if _engine_ref is None:
        return jsonify({"error": "engine not initialised"})

    status = _engine_ref.status()

    # Add Kelly info
    if _sizer_ref:
        from engine.sizer import kelly_summary
        status["kelly"] = kelly_summary(_engine_ref.trade_log)

    # Add trade log (last 50)
    status["trade_log"] = _engine_ref.trade_log[-50:]

    # Add backtest results if available
    bt_path = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data", "backtest_results.json")
    if os.path.exists(bt_path):
        with open(bt_path) as f:
            status["backtest"] = json.load(f)

    # Add reset manager state
    if _reset_mgr_ref:
        status["recovery_trades_left"] = _reset_mgr_ref.recovery_trades_left
        status["size_multiplier"]       = _reset_mgr_ref.size_multiplier()

    return jsonify(status)


def start_dashboard(engine, sizer_fn, reset_mgr, port=5000):
    init_dashboard(engine, sizer_fn, reset_mgr)
    print(f"\n{'='*50}")
    print(f"  Dashboard: http://localhost:{port}")
    print(f"{'='*50}\n")
    app.run(host="0.0.0.0", port=port, debug=False, use_reloader=False)
