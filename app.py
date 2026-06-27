"""
Swing Trade Web Dashboard — Flask Backend
==========================================
Local : python app.py  →  http://localhost:5000
Cloud : deploy to Railway / Render / Fly.io

Environment variables required (set in Railway dashboard):
  KITE_API_KEY      — your Zerodha API key
  KITE_ACCESS_TOKEN — your Zerodha access token (refresh daily)

Place in same folder as:
  swing_trade_screener.py
  swing_100x_backtest.py
  liquid_filter.py
  liquid_stocks.csv  (or top_2000_indian_market_cap.csv)
"""

import subprocess
import sys
import os
import json
import datetime
from flask import Flask, Response, render_template_string, stream_with_context

app = Flask(__name__)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SCREENER = os.path.join(BASE_DIR, "swing_trade_screener.py")
BACKTEST = os.path.join(BASE_DIR, "swing_100x_backtest.py")
LIQUID   = os.path.join(BASE_DIR, "liquid_filter.py")
PYTHON   = sys.executable

# ─────────────────────────────────────────────
# CONFIG — write kite_config.json from env vars
# so the scripts can read it as usual
# ─────────────────────────────────────────────

def write_kite_config():
    """
    On cloud, read credentials from environment variables and
    write kite_config.json so the existing scripts work unchanged.
    Locally, kite_config.json is read directly if it exists.
    """
    config_path = os.path.join(BASE_DIR, "kite_config.json")

    api_key      = os.environ.get("KITE_API_KEY")
    access_token = os.environ.get("KITE_ACCESS_TOKEN")

    if api_key and access_token:
        with open(config_path, "w") as f:
            json.dump({"api_key": api_key, "access_token": access_token}, f)
        print("kite_config.json written from environment variables.")
    elif not os.path.exists(config_path):
        print("WARNING: kite_config.json not found and env vars not set.")

write_kite_config()

# ─────────────────────────────────────────────
# HTML TEMPLATE
# ─────────────────────────────────────────────

HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>Swing Trade Dashboard</title>
<style>
  *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

  body {
    font-family: 'Segoe UI', system-ui, sans-serif;
    background: #0f172a;
    color: #e2e8f0;
    min-height: 100vh;
    padding: 24px;
  }

  h1 {
    font-size: 1.4rem;
    font-weight: 600;
    color: #38bdf8;
    margin-bottom: 4px;
  }

  .subtitle {
    font-size: 0.82rem;
    color: #475569;
    margin-bottom: 24px;
  }

  .btn-row {
    display: flex;
    flex-wrap: wrap;
    gap: 12px;
    margin-bottom: 24px;
  }

  .btn {
    display: flex;
    align-items: center;
    gap: 8px;
    padding: 11px 22px;
    border-radius: 8px;
    border: none;
    font-size: 0.88rem;
    font-weight: 600;
    cursor: pointer;
    transition: opacity 0.15s, transform 0.1s;
  }
  .btn:active { transform: scale(0.97); }
  .btn:disabled { opacity: 0.45; cursor: not-allowed; }

  .btn-screener  { background: #0ea5e9; color: #fff; }
  .btn-backtest  { background: #8b5cf6; color: #fff; }
  .btn-liquid    { background: #10b981; color: #fff; }
  .btn-stop      { background: #ef4444; color: #fff; }
  .btn-clear     { background: #1e293b; color: #94a3b8; border: 1px solid #334155; }

  .status-bar {
    display: flex;
    align-items: center;
    gap: 10px;
    background: #1e293b;
    border-radius: 8px;
    padding: 10px 16px;
    margin-bottom: 16px;
    font-size: 0.83rem;
  }

  .dot {
    width: 8px; height: 8px;
    border-radius: 50%;
    background: #475569;
    flex-shrink: 0;
  }
  .dot.running { background: #22c55e; animation: pulse 1s infinite; }
  .dot.done    { background: #38bdf8; animation: none; }
  .dot.error   { background: #ef4444; animation: none; }

  @keyframes pulse {
    0%, 100% { opacity: 1; }
    50%       { opacity: 0.3; }
  }

  #status-text { color: #94a3b8; flex: 1; }
  #elapsed     { color: #475569; font-size: 0.78rem; }

  #terminal {
    background: #020817;
    border: 1px solid #1e293b;
    border-radius: 10px;
    padding: 16px;
    height: 520px;
    overflow-y: auto;
    font-family: 'Cascadia Code', 'Fira Code', 'Consolas', monospace;
    font-size: 0.8rem;
    line-height: 1.6;
    white-space: pre-wrap;
    word-break: break-all;
  }

  .line-default { color: #cbd5e1; }
  .line-pass    { color: #22c55e; }
  .line-fail    { color: #64748b; }
  .line-head    { color: #38bdf8; font-weight: bold; }
  .line-warn    { color: #f59e0b; }
  .line-error   { color: #ef4444; }
  .line-pnl     { color: #a78bfa; font-weight: bold; }

  .results-panel {
    margin-top: 20px;
    display: none;
  }

  .results-panel.visible { display: block; }

  .results-header {
    font-size: 0.85rem;
    font-weight: 600;
    color: #94a3b8;
    margin-bottom: 12px;
    text-transform: uppercase;
    letter-spacing: 0.05em;
  }

  .card-grid {
    display: grid;
    grid-template-columns: repeat(auto-fill, minmax(160px, 1fr));
    gap: 10px;
    margin-bottom: 20px;
  }

  .stat-card {
    background: #1e293b;
    border-radius: 8px;
    padding: 12px 14px;
  }

  .stat-val {
    font-size: 1.5rem;
    font-weight: 700;
  }

  .stat-val.green  { color: #22c55e; }
  .stat-val.blue   { color: #38bdf8; }
  .stat-val.purple { color: #a78bfa; }
  .stat-val.amber  { color: #f59e0b; }

  .stat-lbl {
    font-size: 0.73rem;
    color: #475569;
    margin-top: 3px;
  }

  table {
    width: 100%;
    border-collapse: collapse;
    font-size: 0.8rem;
  }

  th {
    background: #1e293b;
    color: #64748b;
    padding: 8px 10px;
    text-align: left;
    position: sticky;
    top: 0;
    z-index: 1;
  }

  td {
    padding: 7px 10px;
    border-bottom: 1px solid #1e293b;
  }

  tr:hover td { background: #1e293b44; }

  .sym { font-weight: 700; color: #38bdf8; }

  .table-wrap {
    max-height: 400px;
    overflow-y: auto;
    border-radius: 8px;
    border: 1px solid #1e293b;
  }

  .badge {
    display: inline-block;
    padding: 2px 8px;
    border-radius: 4px;
    font-size: 0.72rem;
    font-weight: 600;
  }

  .badge-green  { background: #14532d; color: #22c55e; }
  .badge-purple { background: #2e1065; color: #a78bfa; }
  .badge-amber  { background: #451a03; color: #f59e0b; }

  .open-report {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    margin-top: 12px;
    padding: 8px 16px;
    background: #1e293b;
    color: #38bdf8;
    border-radius: 6px;
    text-decoration: none;
    font-size: 0.82rem;
    border: 1px solid #334155;
  }

  .open-report:hover { background: #334155; }

  .tab-row { display: flex; gap: 8px; margin-bottom: 14px; }
  .tab-btn {
    background: #1e293b;
    border: none;
    color: #64748b;
    padding: 6px 14px;
    border-radius: 6px;
    font-size: 0.8rem;
    cursor: pointer;
  }
  .tab-btn.active { background: #38bdf8; color: #0f172a; font-weight: 700; }
  .tab-pane { display: none; }
  .tab-pane.active { display: block; }

  @media (max-width: 600px) {
    .btn-row { flex-direction: column; }
    .btn { width: 100%; justify-content: center; }
  }
</style>
</head>
<body>

<h1>📈 Swing Trade Dashboard</h1>
<p class="subtitle">Golden zone screener — RSI 60–75 · ATR 3–6% · DMA spread 2–10% · Vol 2x</p>

<div class="btn-row">
  <button class="btn btn-screener" id="btn-screener" onclick="runScript('screener')">
    ▶ Live Screener
  </button>
  <button class="btn btn-backtest" id="btn-backtest" onclick="runScript('backtest')">
    ▶ Backtest (4yr)
  </button>
  <button class="btn btn-liquid" id="btn-liquid" onclick="runScript('liquid')">
    ▶ Refresh Liquid List
  </button>
  <button class="btn btn-stop" id="btn-stop" onclick="stopScript()" disabled>
    ■ Stop
  </button>
  <button class="btn btn-clear" onclick="clearTerminal()">
    ✕ Clear
  </button>
</div>

<div class="status-bar">
  <div class="dot" id="status-dot"></div>
  <span id="status-text">Ready</span>
  <span id="elapsed"></span>
</div>

<div id="terminal"></div>

<div class="results-panel" id="results-panel">
  <div class="results-header">Results</div>
  <div class="card-grid" id="stat-cards"></div>
  <div class="tab-row" id="tab-row" style="display:none"></div>
  <div id="tab-content"></div>
  <a class="open-report" id="open-report" href="#" target="_blank" style="display:none">
    ↗ Open Full HTML Report
  </a>
</div>

<script>
let evtSource = null;
let startTime = null;
let elapsedTimer = null;
let allLines = [];
let currentScript = null;

const terminal   = document.getElementById('terminal');
const statusDot  = document.getElementById('status-dot');
const statusText = document.getElementById('status-text');
const elapsedEl  = document.getElementById('elapsed');
const resultsPanel = document.getElementById('results-panel');

function colorLine(line) {
  if (line.includes('✅') || line.includes('passed') || line.includes('WIN'))
    return `<span class="line-pass">${esc(line)}</span>`;
  if (line.includes('✗') || line.includes('skip') || line.includes('LOSS'))
    return `<span class="line-fail">${esc(line)}</span>`;
  if (line.startsWith('===') || line.startsWith('---') || line.startsWith('  Swing'))
    return `<span class="line-head">${esc(line)}</span>`;
  if (line.includes('WARNING') || line.includes('Warning') || line.includes('ETA'))
    return `<span class="line-warn">${esc(line)}</span>`;
  if (line.includes('Error') || line.includes('Traceback') || line.includes('✗  '))
    return `<span class="line-error">${esc(line)}</span>`;
  if (line.includes('P&L') || line.includes('profit') || line.includes('₹') && line.includes('+'))
    return `<span class="line-pnl">${esc(line)}</span>`;
  return `<span class="line-default">${esc(line)}</span>`;
}

function esc(s) {
  return s.replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function appendLine(line) {
  allLines.push(line);
  terminal.innerHTML += colorLine(line) + '\\n';
  terminal.scrollTop = terminal.scrollHeight;
}

function clearTerminal() {
  terminal.innerHTML = '';
  allLines = [];
  resultsPanel.classList.remove('visible');
  document.getElementById('stat-cards').innerHTML = '';
  document.getElementById('tab-content').innerHTML = '';
  document.getElementById('tab-row').style.display = 'none';
  document.getElementById('open-report').style.display = 'none';
}

function setRunning(script) {
  currentScript = script;
  statusDot.className = 'dot running';
  statusText.textContent = script === 'screener' ? 'Running live screener...'
                         : script === 'backtest' ? 'Running 4-year backtest...'
                         : 'Refreshing liquid stock list...';
  ['btn-screener','btn-backtest','btn-liquid'].forEach(id => {
    document.getElementById(id).disabled = true;
  });
  document.getElementById('btn-stop').disabled = false;
  startTime = Date.now();
  elapsedTimer = setInterval(() => {
    const s = Math.floor((Date.now() - startTime) / 1000);
    elapsedEl.textContent = `${Math.floor(s/60)}m ${s%60}s`;
  }, 1000);
}

function setIdle(success) {
  statusDot.className = 'dot ' + (success ? 'done' : 'error');
  statusText.textContent = success ? 'Completed' : 'Stopped / error';
  ['btn-screener','btn-backtest','btn-liquid'].forEach(id => {
    document.getElementById(id).disabled = false;
  });
  document.getElementById('btn-stop').disabled = true;
  clearInterval(elapsedTimer);
}

function stopScript() {
  if (evtSource) { evtSource.close(); evtSource = null; }
  fetch('/stop', { method: 'POST' });
  setIdle(false);
  appendLine('\\n[ Stopped by user ]');
}

function parseResults(lines, script) {
  const cards = document.getElementById('stat-cards');
  const tabRow = document.getElementById('tab-row');
  const tabContent = document.getElementById('tab-content');
  const openReport = document.getElementById('open-report');

  cards.innerHTML = '';
  tabRow.innerHTML = '';
  tabContent.innerHTML = '';
  tabRow.style.display = 'none';
  openReport.style.display = 'none';

  if (script === 'screener') {
    // Parse passed candidates from terminal
    const passed = [];
    let inCandidates = false;
    for (const line of lines) {
      if (line.includes('Swing Trade Candidates')) { inCandidates = true; continue; }
      if (inCandidates && line.includes('===')) { inCandidates = false; continue; }
      if (inCandidates && line.trim()) {
        const m = line.match(/\\s*(\\S+)\\s+Close=(₹[\\d.]+)\\s+RSI=([\\d.]+)\\s+ATR%=([\\d.]+)%\\s+RS=([\\S]+)/);
        if (m) passed.push({ sym: m[1], close: m[2], rsi: m[3], atr: m[4], rs: m[5] });
      }
    }

    // Stat cards
    const passedLine = lines.find(l => l.includes('Passed :'));
    const filteredLine = lines.find(l => l.includes('Filtered:'));
    const passedCount  = passedLine  ? passedLine.match(/\\d+/)?.[0] : '?';
    const filteredCount = filteredLine ? filteredLine.match(/\\d+/)?.[0] : '?';

    cards.innerHTML = `
      <div class="stat-card"><div class="stat-val green">${passedCount}</div><div class="stat-lbl">Stocks passed</div></div>
      <div class="stat-card"><div class="stat-val blue">${filteredCount}</div><div class="stat-lbl">Filtered out</div></div>
    `;

    if (passed.length > 0) {
      tabRow.style.display = 'flex';
      tabRow.innerHTML = '<button class="tab-btn active" onclick="showTab(0,this)">Candidates</button>';
      let rows = passed.map(p => {
        const rsColor = p.rs.startsWith('+') ? '#22c55e' : '#ef4444';
        return `<tr>
          <td class="sym">${p.sym}</td>
          <td>${p.close}</td>
          <td>${p.rsi}</td>
          <td>${p.atr}%</td>
          <td style="color:${rsColor};font-weight:600">${p.rs}</td>
        </tr>`;
      }).join('');
      tabContent.innerHTML = `<div class="tab-pane active" id="tab-0">
        <div class="table-wrap"><table>
          <thead><tr><th>Symbol</th><th>Close</th><th>RSI</th><th>ATR%</th><th>RS vs Nifty</th></tr></thead>
          <tbody>${rows}</tbody>
        </table></div></div>`;
    }

    openReport.href = '/report/screener';
    openReport.style.display = 'inline-flex';

  } else if (script === 'backtest') {
    // Parse backtest summary
    const get = (key) => {
      const l = lines.find(ln => ln.includes(key));
      return l ? l.split(':').slice(1).join(':').trim() : '—';
    };

    const signals  = get('100%+ signals');
    const sig200   = get('200%+ signals');
    const sig500   = get('500%+ signals');
    const best     = get('Best move');
    const pnl      = get('Total peak P&L');

    cards.innerHTML = `
      <div class="stat-card"><div class="stat-val blue">${signals}</div><div class="stat-lbl">100%+ signals</div></div>
      <div class="stat-card"><div class="stat-val green">${sig200}</div><div class="stat-lbl">200%+ signals</div></div>
      <div class="stat-card"><div class="stat-val purple">${sig500}</div><div class="stat-lbl">500%+ signals</div></div>
      <div class="stat-card"><div class="stat-val amber">${pnl}</div><div class="stat-lbl">Total peak P&L</div></div>
    `;

    if (best && best !== '—') {
      const bestCard = document.createElement('div');
      bestCard.className = 'stat-card';
      bestCard.innerHTML = `<div class="stat-val purple" style="font-size:1.1rem">${best}</div><div class="stat-lbl">Best single move</div>`;
      cards.appendChild(bestCard);
    }

    openReport.href = '/report/backtest';
    openReport.style.display = 'inline-flex';

  } else if (script === 'liquid') {
    const savedLine = lines.find(l => l.includes('liquid stocks →'));
    const count = savedLine ? savedLine.match(/\\d+/)?.[0] : '?';
    cards.innerHTML = `
      <div class="stat-card"><div class="stat-val green">${count}</div><div class="stat-lbl">Liquid stocks saved</div></div>
    `;
  }

  resultsPanel.classList.add('visible');
}

window.showTab = function(idx, btn) {
  document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
  document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
  document.getElementById('tab-' + idx).classList.add('active');
  btn.classList.add('active');
};

function runScript(script) {
  clearTerminal();
  setRunning(script);
  resultsPanel.classList.remove('visible');

  evtSource = new EventSource('/run/' + script);

  evtSource.onmessage = (e) => {
    const data = JSON.parse(e.data);
    if (data.line !== undefined) {
      appendLine(data.line);
    }
    if (data.done) {
      evtSource.close();
      evtSource = null;
      setIdle(data.success);
      parseResults(allLines, script);
    }
  };

  evtSource.onerror = () => {
    evtSource.close();
    evtSource = null;
    setIdle(false);
    appendLine('\\n[ Connection lost ]');
  };
}
</script>
</body>
</html>"""

# ─────────────────────────────────────────────
# PROCESS MANAGEMENT
# ─────────────────────────────────────────────

_current_proc = None

@app.route("/")
def index():
    return render_template_string(HTML)

@app.route("/run/<script>")
def run_script(script):
    global _current_proc

    scripts = {
        "screener": SCREENER,
        "backtest": BACKTEST,
        "liquid":   LIQUID,
    }

    if script not in scripts:
        return "Unknown script", 400

    path = scripts[script]
    if not os.path.exists(path):
        def err():
            yield f'data: {json.dumps({"line": f"ERROR: {path} not found"})}\n\n'
            yield f'data: {json.dumps({"done": True, "success": False})}\n\n'
        return Response(stream_with_context(err()), mimetype="text/event-stream")

    def generate():
        global _current_proc
        try:
            _current_proc = subprocess.Popen(
                [PYTHON, path],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1,
                cwd=BASE_DIR,
            )

            for line in iter(_current_proc.stdout.readline, ""):
                line = line.rstrip("\n")
                yield f'data: {json.dumps({"line": line})}\n\n'

            _current_proc.wait()
            success = _current_proc.returncode == 0
            yield f'data: {json.dumps({"done": True, "success": success})}\n\n'

        except Exception as e:
            yield f'data: {json.dumps({"line": f"ERROR: {e}"})}\n\n'
            yield f'data: {json.dumps({"done": True, "success": False})}\n\n'
        finally:
            _current_proc = None

    return Response(
        stream_with_context(generate()),
        mimetype="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "X-Accel-Buffering": "no",
        }
    )

@app.route("/stop", methods=["POST"])
def stop():
    global _current_proc
    if _current_proc:
        _current_proc.terminate()
        _current_proc = None
    return "ok"

@app.route("/report/<kind>")
def report(kind):
    paths = {
        "screener": os.path.join(BASE_DIR, "swing_trade_report.html"),
        "backtest": os.path.join(BASE_DIR, "swing_100x_report.html"),
    }
    path = paths.get(kind)
    if not path or not os.path.exists(path):
        return f"Report not found. Run the {'screener' if kind == 'screener' else 'backtest'} first.", 404
    with open(path, encoding="utf-8") as f:
        return f.read()

# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    print("=" * 50)
    print(f"  Swing Trade Dashboard")
    print(f"  http://localhost:{port}")
    print("=" * 50)
    app.run(debug=False, host="0.0.0.0", port=port, threaded=True)
