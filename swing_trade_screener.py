"""
Swing Trade Stock Screener - Kite Connect API
Screens NSE stocks based on: Liquidity, ATR%, RSI, Trend (vs 20/50 DMA),
Relative Strength vs Nifty, 52W High proximity, and Volume surge.

Output: HTML report saved to swing_trade_report.html
Config:  kite_config.json (same as box theory scripts)
"""

import json
import os
import csv
import time
import math
import datetime
import webbrowser
from kiteconnect import KiteConnect

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
CONFIG_FILE = "kite_config.json"

SCREENER_PARAMS = {
    # ── Price / liquidity
    "min_close_price":        50,
    "max_close_price":        999999,     # no upper cap
    "min_daily_value_cr":     50,        # Min ₹50 Cr daily traded value

    # ── ATR%: 3-6% is the proven sweet spot (below 3% = too slow, above 6% = too wild)
    "atr_pct_min":            3.0,       # was 1.0
    "atr_pct_max":            6.0,       # was 7.0

    # ── RSI: 60-75 golden zone (70-75 gave best median move)
    "rsi_min":                60,        # was 45
    "rsi_max":                75,        # was 78

    # ── Trend: price above both MAs
    "price_above_20dma":      True,
    "price_above_50dma":      True,

    # ── Golden zone: price 5-15% above 20 DMA (not too close, not too extended)
    "price_vs_20dma_min":     5.0,       # NEW
    "price_vs_20dma_max":     15.0,      # NEW

    # ── Golden zone: 20 DMA must be 2-10% above 50 DMA (strongest 300%+ differentiator)
    "dma_spread_min":         2.0,       # NEW
    "dma_spread_max":         10.0,      # NEW

    # ── 52W high proximity
    "within_pct_of_52w_high": 30,        # relaxed — early breakouts not always near 52W high

    # ── Volume surge: 2-5x is the sweet spot from analysis
    "volume_surge_factor":    2.0,       # was 1.2

    # ── Relative strength vs Nifty
    "rs_vs_nifty_min":        -2,

    # ── Lookback: needs 120 calendar days for 50 DMA + buffer
    "lookback_days":          120,
    "atr_period":             14,
    "rsi_period":             14,
    "api_delay_ms":           350,
}

# ─────────────────────────────────────────────
# WATCHLIST — loaded from CSV
# ─────────────────────────────────────────────
WATCHLIST_CSV = "top_2000_indian_market_cap.csv"

def load_watchlist(csv_path):
    """
    Load NSE symbols from a CSV file.
    Auto-detects the symbol column by looking for headers containing
    'symbol', 'ticker', 'nse', or 'scrip' (case-insensitive).
    Falls back to the first column if none matched.
    """
    if not os.path.exists(csv_path):
        raise FileNotFoundError(
            f"Watchlist CSV not found: {csv_path}\n"
            f"Place it in the same folder as this script."
        )

    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []

        # Find the symbol column
        symbol_col = None
        for h in headers:
            if any(k in h.lower() for k in ["symbol", "ticker", "nse", "scrip"]):
                symbol_col = h
                break
        if symbol_col is None:
            symbol_col = headers[0] if headers else None

        if symbol_col is None:
            raise ValueError(f"Could not detect symbol column in {csv_path}. Headers: {headers}")

        print(f"Reading symbols from column: '{symbol_col}'")
        symbols = []
        for row in reader:
            sym = row[symbol_col].strip().upper()
            if sym:
                symbols.append(sym)

    print(f"Loaded {len(symbols)} symbols from {csv_path}")
    return symbols

# ─────────────────────────────────────────────
# HELPERS
# ─────────────────────────────────────────────

def load_config():
    with open(CONFIG_FILE) as f:
        return json.load(f)

def get_kite(cfg):
    kite = KiteConnect(api_key=cfg["api_key"])
    kite.set_access_token(cfg["access_token"])
    return kite

_token_cache = {}

# Nifty 50 index token is fixed on Kite Connect
NIFTY50_TOKEN = 256265

def preload_tokens(kite, symbols):
    """Load all NSE stock tokens in one API call. Returns set of valid symbols."""
    print("Loading instrument tokens...")
    instruments = kite.instruments("NSE")
    sym_set = set(symbols)
    for inst in instruments:
        if inst["tradingsymbol"] in sym_set:
            _token_cache[inst["tradingsymbol"]] = inst["instrument_token"]
    missing = [s for s in sym_set if s not in _token_cache]
    valid   = [s for s in symbols if s in _token_cache]  # preserve CSV order
    if missing:
        print(f"  Skipping {len(missing)} symbols with no Kite token "
              f"(BSE-only or delisted): {missing[:10]}{'...' if len(missing)>10 else ''}")
    print(f"  {len(valid)} symbols ready to scan")
    return valid

def get_token(kite, symbol):
    """Return cached token; fallback to individual lookup."""
    if symbol not in _token_cache:
        instruments = kite.instruments("NSE")
        for inst in instruments:
            if inst["tradingsymbol"] == symbol:
                _token_cache[symbol] = inst["instrument_token"]
                break
    return _token_cache.get(symbol)

def fetch_ohlcv(kite, symbol, days=65, token=None):
    """Fetch daily OHLCV candles. Pass token directly to bypass symbol lookup."""
    to_date   = datetime.date.today()
    from_date = to_date - datetime.timedelta(days=days)
    try:
        instrument_token = token if token is not None else get_token(kite, symbol)
        if instrument_token is None:
            return None
        data = kite.historical_data(
            instrument_token=instrument_token,
            from_date=str(from_date),
            to_date=str(to_date),
            interval="day"
        )
        return data
    except Exception as e:
        print(f"    [fetch error: {e}]", end=" ")
        return None

# ─────────────────────────────────────────────
# INDICATORS
# ─────────────────────────────────────────────

def calc_sma(closes, period):
    if len(closes) < period:
        return None
    return sum(closes[-period:]) / period

def calc_atr(candles, period=14):
    if len(candles) < period + 1:
        return None
    trs = []
    for i in range(1, len(candles)):
        high  = candles[i]["high"]
        low   = candles[i]["low"]
        prev_close = candles[i-1]["close"]
        tr = max(high - low, abs(high - prev_close), abs(low - prev_close))
        trs.append(tr)
    return sum(trs[-period:]) / period

def calc_rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        diff = closes[i] - closes[i-1]
        gains.append(max(diff, 0))
        losses.append(max(-diff, 0))
    # Use simple average for initial, then Wilder smoothing
    avg_gain = sum(gains[:period]) / period
    avg_loss = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        avg_gain = (avg_gain * (period - 1) + gains[i]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i]) / period
    if avg_loss == 0:
        return 100
    rs = avg_gain / avg_loss
    return 100 - (100 / (1 + rs))

def calc_52w_high(candles):
    highs = [c["high"] for c in candles[-252:]]
    return max(highs) if highs else None

def calc_avg_volume(candles, period=20):
    vols = [c["volume"] for c in candles[-period:]]
    return sum(vols) / len(vols) if vols else None

def calc_return_pct(candles, period=20):
    """% return over last N days."""
    if len(candles) < period + 1:
        return None
    old = candles[-(period+1)]["close"]
    new = candles[-1]["close"]
    return ((new - old) / old) * 100

# ─────────────────────────────────────────────
# SCREENER LOGIC
# ─────────────────────────────────────────────

def screen_stock(symbol, candles, nifty_return, p):
    result = {"symbol": symbol, "pass": False, "reason": [], "metrics": {}}

    if not candles or len(candles) < 30:
        result["reason"].append("Insufficient data")
        return result

    closes  = [c["close"] for c in candles]
    close   = closes[-1]
    volume  = candles[-1]["volume"]

    # ── Price filter
    if not (p["min_close_price"] <= close <= p["max_close_price"]):
        result["reason"].append(f"Price ₹{close:.0f} out of range")
        return result

    # ── Liquidity: daily traded value
    daily_value_cr = (close * volume) / 1e7
    if daily_value_cr < p["min_daily_value_cr"]:
        result["reason"].append(f"Low liquidity ₹{daily_value_cr:.1f} Cr")
        return result

    # ── ATR%
    atr = calc_atr(candles, p["atr_period"])
    atr_pct = (atr / close * 100) if atr else None
    if atr_pct is None or not (p["atr_pct_min"] <= atr_pct <= p["atr_pct_max"]):
        result["reason"].append(f"ATR% {atr_pct:.2f}% out of range" if atr_pct else "ATR calc error")
        return result

    # ── RSI
    rsi = calc_rsi(closes, p["rsi_period"])
    if rsi is None or not (p["rsi_min"] <= rsi <= p["rsi_max"]):
        result["reason"].append(f"RSI {rsi:.1f} out of range" if rsi else "RSI calc error")
        return result

    # ── Trend: above 20 DMA
    sma20 = calc_sma(closes, 20)
    if sma20 is None or close < sma20:
        result["reason"].append(f"Below 20 DMA ({sma20:.0f})" if sma20 else "20 DMA error")
        return result

    # ── Trend: above 50 DMA
    sma50 = calc_sma(closes, 50)
    if sma50 is None or close < sma50:
        result["reason"].append(f"Below 50 DMA ({sma50:.0f})" if sma50 else "50 DMA error")
        return result

    # ── Golden zone: price 5-15% above 20 DMA
    price_vs_20 = (close - sma20) / sma20 * 100
    if not (p["price_vs_20dma_min"] <= price_vs_20 <= p["price_vs_20dma_max"]):
        result["reason"].append(f"Price {price_vs_20:.1f}% above 20DMA (need {p['price_vs_20dma_min']}-{p['price_vs_20dma_max']}%)")
        return result

    # ── Golden zone: 20 DMA must be 2-10% above 50 DMA
    dma_spread = (sma20 - sma50) / sma50 * 100
    if not (p["dma_spread_min"] <= dma_spread <= p["dma_spread_max"]):
        result["reason"].append(f"DMA spread {dma_spread:.1f}% (need {p['dma_spread_min']}-{p['dma_spread_max']}%)")
        return result

    # ── 52W High proximity
    high_52w = calc_52w_high(candles)
    pct_from_high = ((high_52w - close) / high_52w * 100) if high_52w else None
    if pct_from_high is None or pct_from_high > p["within_pct_of_52w_high"]:
        result["reason"].append(f"{pct_from_high:.1f}% below 52W high" if pct_from_high else "52W high error")
        return result

    # ── Volume surge
    avg_vol = calc_avg_volume(candles, 20)
    vol_ratio = (volume / avg_vol) if avg_vol else None
    if vol_ratio is None or vol_ratio < p["volume_surge_factor"]:
        result["reason"].append(f"Volume ratio {vol_ratio:.2f}x (need {p['volume_surge_factor']}x)" if vol_ratio else "Volume error")
        return result

    # ── Relative Strength vs Nifty
    stock_return = calc_return_pct(candles, 20)
    rs_vs_nifty  = (stock_return - nifty_return) if (stock_return and nifty_return) else None
    if rs_vs_nifty is None or rs_vs_nifty < p["rs_vs_nifty_min"]:
        result["reason"].append(f"RS vs Nifty: {rs_vs_nifty:.1f}%" if rs_vs_nifty else "RS error")
        return result

    # ── ALL PASSED
    result["pass"] = True
    result["metrics"] = {
        "Close":            f"₹{close:.2f}",
        "Daily Value":      f"₹{daily_value_cr:.1f} Cr",
        "ATR%":             f"{atr_pct:.2f}%",
        "RSI":              f"{rsi:.1f}",
        "20 DMA":           f"₹{sma20:.2f}",
        "50 DMA":           f"₹{sma50:.2f}",
        "Price vs 20DMA":   f"{price_vs_20:.1f}%",
        "DMA Spread":       f"{dma_spread:.1f}%",
        "52W High":         f"₹{high_52w:.2f}",
        "% from 52W H":     f"{pct_from_high:.1f}%",
        "Vol Ratio":        f"{vol_ratio:.2f}x",
        "RS vs Nifty":      f"+{rs_vs_nifty:.1f}%" if rs_vs_nifty >= 0 else f"{rs_vs_nifty:.1f}%",
    }
    return result

# ─────────────────────────────────────────────
# HTML REPORT
# ─────────────────────────────────────────────

def generate_html(passed, failed, params, scan_time):
    metric_keys = ["Close", "Daily Value", "ATR%", "RSI",
                   "20 DMA", "50 DMA", "Price vs 20DMA", "DMA Spread",
                   "52W High", "% from 52W H", "Vol Ratio", "RS vs Nifty"]

    def rows(stocks):
        html = ""
        for s in stocks:
            m = s["metrics"]
            rsi_val = float(m["RSI"]) if "RSI" in m else 0
            rsi_color = "#22c55e" if rsi_val >= 55 else "#f59e0b"
            rs_color  = "#22c55e" if "+" in m.get("RS vs Nifty", "") else "#ef4444"
            html += f"<tr><td class='sym'>{s['symbol']}</td>"
            for k in metric_keys:
                v = m.get(k, "-")
                style = ""
                if k == "RSI":     style = f"color:{rsi_color};font-weight:600"
                if k == "RS vs Nifty": style = f"color:{rs_color};font-weight:600"
                html += f"<td style='{style}'>{v}</td>"
            html += "</tr>"
        return html

    def fail_rows(stocks):
        html = ""
        for s in stocks:
            reason = "; ".join(s["reason"])
            html += f"<tr><td class='sym'>{s['symbol']}</td><td class='reason'>{reason}</td></tr>"
        return html

    param_html = "".join(
        f"<span class='tag'>{k}: <b>{v}</b></span>"
        for k, v in params.items()
    )

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset='utf-8'>
<meta http-equiv='Content-Type' content='text/html; charset=utf-8'>
<title>Swing Trade Screener</title>
<style>
  * {{ box-sizing: border-box; margin: 0; padding: 0; }}
  body {{ font-family: 'Segoe UI', sans-serif; background: #0f172a; color: #e2e8f0; padding: 24px; }}
  h1 {{ font-size: 1.6rem; color: #38bdf8; margin-bottom: 4px; }}
  .meta {{ color: #64748b; font-size: 0.85rem; margin-bottom: 20px; }}
  .section {{ margin-bottom: 32px; }}
  h2 {{ font-size: 1.1rem; margin-bottom: 12px; padding-bottom: 6px; border-bottom: 1px solid #1e293b; }}
  h2.pass {{ color: #22c55e; }} h2.fail {{ color: #94a3b8; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 0.82rem; }}
  th {{ background: #1e293b; color: #94a3b8; padding: 8px 10px; text-align: left; position: sticky; top: 0; }}
  td {{ padding: 7px 10px; border-bottom: 1px solid #1e293b; }}
  tr:hover td {{ background: #1e293b55; }}
  .sym {{ font-weight: 700; color: #38bdf8; font-size: 0.88rem; }}
  .reason {{ color: #94a3b8; font-size: 0.8rem; }}
  .badge {{ display: inline-block; background: #22c55e22; color: #22c55e;
            border: 1px solid #22c55e55; border-radius: 20px;
            padding: 2px 10px; font-size: 0.78rem; font-weight: 600; margin-bottom: 12px; }}
  .params {{ display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 20px; }}
  .tag {{ background: #1e293b; border-radius: 6px; padding: 4px 10px;
          font-size: 0.78rem; color: #94a3b8; }}
  .tag b {{ color: #e2e8f0; }}
</style>
</head>
<body>
<h1>📈 Swing Trade Screener — NSE</h1>
<div class='meta'>Scanned: {scan_time} &nbsp;|&nbsp; Universe: {len(passed)+len(failed)} stocks</div>

<div class='params'>{param_html}</div>

<div class='section'>
  <h2 class='pass'>✅ Passed — {len(passed)} stock{'s' if len(passed) != 1 else ''}</h2>
  {'<span class="badge">No stocks passed all filters today</span>' if not passed else ''}
  {'<table><thead><tr><th>Symbol</th>' + ''.join(f'<th>{k}</th>' for k in metric_keys) + '</tr></thead><tbody>' + rows(passed) + '</tbody></table>' if passed else ''}
</div>

<div class='section'>
  <h2 class='fail'>❌ Filtered Out — {len(failed)} stocks</h2>
  <table><thead><tr><th>Symbol</th><th>Reason</th></tr></thead>
  <tbody>{fail_rows(failed)}</tbody></table>
</div>
</body></html>"""

# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def safe_path(filepath):
    """Return filepath as-is, or a timestamped alternative if the file is locked."""
    if not os.path.exists(filepath):
        return filepath
    try:
        with open(filepath, "a"):
            return filepath
    except PermissionError:
        base, ext = os.path.splitext(filepath)
        ts  = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        alt = f"{base}_{ts}{ext}"
        print(f"  WARNING: '{filepath}' is locked (open in Excel/browser?).")
        print(f"  Saving to '{alt}' instead.")
        return alt


def main():
    print("=" * 55)
    print("  Swing Trade Screener — Kite Connect")
    print("=" * 55)

    cfg      = load_config()
    kite     = get_kite(cfg)
    p        = SCREENER_PARAMS
    watchlist = load_watchlist(WATCHLIST_CSV)

    # Pre-load all stock tokens — returns only symbols found on Kite/NSE
    watchlist = preload_tokens(kite, watchlist)

    # Fetch Nifty 50 using its fixed index token (256265) — not via symbol lookup
    print("Fetching Nifty 50 data...")
    nifty_candles = fetch_ohlcv(kite, "NIFTY50", days=p["lookback_days"], token=NIFTY50_TOKEN)
    nifty_return  = calc_return_pct(nifty_candles, 20) if nifty_candles else 0
    print(f"Nifty 20-day return: {nifty_return:.2f}%")

    delay_s  = p["api_delay_ms"] / 1000
    total    = len(watchlist)
    est_mins = (total * delay_s) / 60
    print(f"\nScanning {total} stocks (~{est_mins:.0f} min estimated)...\n")

    passed, failed = [], []
    scan_start = time.time()

    for i, symbol in enumerate(watchlist, 1):
        # ETA calculation
        elapsed   = time.time() - scan_start
        avg_s     = elapsed / i
        remaining = (total - i) * avg_s
        eta_str   = f"ETA {int(remaining//60)}m{int(remaining%60):02d}s" if i > 1 else "calculating..."

        print(f"[{i:>4}/{total}] {eta_str:<18} {symbol}...", end=" ")
        candles = fetch_ohlcv(kite, symbol, days=p["lookback_days"])
        result  = screen_stock(symbol, candles, nifty_return, p)
        time.sleep(delay_s)

        if result["pass"]:
            passed.append(result)
            print(f"✅  RSI={result['metrics']['RSI']}  ATR%={result['metrics']['ATR%']}")
        else:
            failed.append(result)
            print(f"✗  {result['reason'][0]}")

    # ── Summary
    print("\n" + "=" * 55)
    print(f"  Passed : {len(passed)}")
    print(f"  Filtered: {len(failed)}")
    print("=" * 55)

    if passed:
        print("\n🚀 Swing Trade Candidates:")
        for s in passed:
            m = s["metrics"]
            print(f"  {s['symbol']:<18} Close={m['Close']:<10} RSI={m['RSI']:<7} "
                  f"ATR%={m['ATR%']:<7} RS={m['RS vs Nifty']}")

    # ── HTML Report
    scan_time = datetime.datetime.now().strftime("%d %b %Y, %H:%M")
    display_params = {
        "Min Daily Value":   f"₹{p['min_daily_value_cr']} Cr",
        "ATR%":              f"{p['atr_pct_min']}–{p['atr_pct_max']}%",
        "RSI":               f"{p['rsi_min']}–{p['rsi_max']}",
        "Price vs 20DMA":    f"{p['price_vs_20dma_min']}–{p['price_vs_20dma_max']}%",
        "DMA Spread":        f"{p['dma_spread_min']}–{p['dma_spread_max']}%",
        "52W High within":   f"{p['within_pct_of_52w_high']}%",
        "Volume Surge":      f"{p['volume_surge_factor']}x avg",
        "RS vs Nifty":       f">{p['rs_vs_nifty_min']}%",
    }

    html = generate_html(passed, failed, display_params, scan_time)
    report_path = safe_path("swing_trade_report.html")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(html)

    print(f"\n📄 Report saved: {report_path}")
    try:
        webbrowser.open(f"file://{os.path.abspath(report_path)}")
    except:
        pass

if __name__ == "__main__":
    main()