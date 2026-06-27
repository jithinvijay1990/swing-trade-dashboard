"""
Swing Trade 100%+ Move Finder — Kite Connect API
=================================================
Scans 4 years of daily data for each stock.
For every day where swing entry conditions are met,
it looks FORWARD to find the maximum move achieved
before the stock broke down or reversed.

Reports only trades where max forward move >= MIN_MOVE_PCT.

This answers: "Which stocks, when my screener fired,
went on to make 100%+ moves from that entry?"

Output : swing_100x_report.html  +  swing_100x.csv
Config : kite_config.json  +  top_2000_indian_market_cap.csv
"""

import json, os, csv, time, datetime, webbrowser
from kiteconnect import KiteConnect

# ─────────────────────────────────────────────
# CONFIG
# ─────────────────────────────────────────────
CONFIG_FILE   = "kite_config.json"
WATCHLIST_CSV = "top_2000_indian_market_cap.csv"

PARAMS = {
    # ── Target: only show moves >= this
    "min_move_pct":           100,    # 100% = multibagger from entry

    # ── Entry conditions — tuned from 296-signal analysis
    # Golden zone: RSI 60-75, ATR 3-6%, Vol 2-5x,
    #              price 5-15% above 20DMA, 20DMA above 50DMA by 2-10%
    "min_close_price":        50,
    "max_close_price":        999999,     # no upper cap
    "min_daily_value_cr":     20,     # relaxed for historical data

    # ATR: 4-6% gave highest median (186%), sweet spot confirmed
    "atr_pct_min":            3.0,    # was 1.0 — tightened: below 3% too slow
    "atr_pct_max":            6.0,    # was 10.0 — tightened: above 6% adds risk without reward

    # RSI: 70-75 gave best median (186%), 60-75 is the confirmed zone
    "rsi_min":                60,     # was 45 — tightened: below 60 underperformed
    "rsi_max":                75,     # was 78 — tightened: overbought above 75

    # Trend: price must be above both MAs
    "price_above_20dma":      True,
    "price_above_50dma":      True,

    # Price vs 20 DMA: 5-15% above gave best results (not too close, not extended)
    "price_vs_20dma_min":     5.0,    # NEW: at least 5% above 20 DMA
    "price_vs_20dma_max":     15.0,   # NEW: not more than 15% extended above 20 DMA

    # 20 DMA vs 50 DMA spread: 5-10% = strongest differentiator for 300%+ moves
    "dma_spread_min":         2.0,    # NEW: 20DMA must be at least 2% above 50DMA
    "dma_spread_max":         10.0,   # NEW: above 10% spread = overextended trend

    # 52W high proximity — relaxed, early breakouts not always near 52W high
    "within_pct_of_52w_high": 30,

    # Volume: 3-5x gave best median (181%); 2-5x is the practical range
    "volume_surge_factor":    2.0,    # was 1.2 — tightened: 2-5x is the sweet spot

    # RS vs Nifty — relaxed, some best movers lagged index initially
    "rs_vs_nifty_min":        -5,

    # ── Forward scan window: how many days ahead to find the peak
    "forward_days":           504,    # ~2 years — analysis showed 12m+ peaks are biggest

    # ── Exit / peak detection
    "peak_drawdown_pct":      25,     # peak confirmed when price drops 25% from it
    "stop_loss_pct":          15,     # wider stop — multibaggers need room to breathe

    # ── Capital
    "capital_per_trade":      50000,

    # ── Indicator periods
    "atr_period":   14,
    "rsi_period":   14,
    "lookback":     60,

    # ── Backtest window
    "years_back":   4,

    # ── API
    "api_delay_ms": 300,
}

# ─────────────────────────────────────────────
# KITE SETUP
# ─────────────────────────────────────────────

def load_config():
    with open(CONFIG_FILE) as f:
        return json.load(f)

def get_kite(cfg):
    kite = KiteConnect(api_key=cfg["api_key"])
    kite.set_access_token(cfg["access_token"])
    return kite

# ─────────────────────────────────────────────
# CSV LOADER
# ─────────────────────────────────────────────

def load_watchlist(csv_path):
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"CSV not found: {csv_path}")
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        symbol_col = next(
            (h for h in headers if any(k in h.lower() for k in ["symbol","ticker","nse","scrip"])),
            headers[0] if headers else None
        )
        if not symbol_col:
            raise ValueError(f"Cannot find symbol column. Headers: {headers}")
        symbols = [row[symbol_col].strip().upper() for row in reader if row[symbol_col].strip()]
    print(f"Loaded {len(symbols)} symbols from '{symbol_col}' column")
    return symbols

# ─────────────────────────────────────────────
# TOKEN CACHE
# ─────────────────────────────────────────────

_token_cache  = {}
NIFTY50_TOKEN = 256265

def preload_tokens(kite, symbols):
    print("Loading instrument tokens...")
    instruments = kite.instruments("NSE")
    sym_set = set(symbols)
    for inst in instruments:
        if inst["tradingsymbol"] in sym_set:
            _token_cache[inst["tradingsymbol"]] = inst["instrument_token"]
    valid   = [s for s in symbols if s in _token_cache]
    skipped = len(symbols) - len(valid)
    print(f"  {len(valid)} valid  |  {skipped} skipped (BSE-only/delisted)")
    return valid

def fetch_ohlcv(kite, symbol, from_date, to_date, token=None):
    try:
        tok = token or _token_cache.get(symbol)
        if tok is None:
            return None
        return kite.historical_data(
            instrument_token=tok,
            from_date=str(from_date),
            to_date=str(to_date),
            interval="day"
        )
    except Exception:
        return None

# ─────────────────────────────────────────────
# INDICATORS
# ─────────────────────────────────────────────

def sma(closes, period):
    return sum(closes[-period:]) / period if len(closes) >= period else None

def atr(candles, period=14):
    if len(candles) < period + 1:
        return None
    trs = [max(c["high"]-c["low"],
               abs(c["high"]-candles[i-1]["close"]),
               abs(c["low"] -candles[i-1]["close"]))
           for i, c in enumerate(candles) if i > 0]
    return sum(trs[-period:]) / period

def rsi(closes, period=14):
    if len(closes) < period + 1:
        return None
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i-1]
        gains.append(max(d, 0))
        losses.append(max(-d, 0))
    ag = sum(gains[:period]) / period
    al = sum(losses[:period]) / period
    for i in range(period, len(gains)):
        ag = (ag * (period-1) + gains[i]) / period
        al = (al * (period-1) + losses[i]) / period
    if al == 0:
        return 100
    return 100 - 100 / (1 + ag/al)

def avg_volume(candles, period=20):
    vols = [c["volume"] for c in candles[-period:]]
    return sum(vols) / len(vols) if vols else None

def high_52w(candles):
    return max(c["high"] for c in candles[-252:]) if len(candles) >= 1 else None

def pct_return(closes, period=20):
    if len(closes) < period + 1:
        return None
    return (closes[-1] - closes[-(period+1)]) / closes[-(period+1)] * 100

# ─────────────────────────────────────────────
# ENTRY SIGNAL
# ─────────────────────────────────────────────

def entry_signal(candles, nifty_ret, p):
    if len(candles) < p["lookback"]:
        return False

    closes = [c["close"] for c in candles]
    close  = closes[-1]
    vol    = candles[-1]["volume"]

    if not (p["min_close_price"] <= close <= p["max_close_price"]):
        return False
    if (close * vol) / 1e7 < p["min_daily_value_cr"]:
        return False

    atr_val = atr(candles, p["atr_period"])
    if atr_val is None:
        return False
    atr_pct = atr_val / close * 100
    if not (p["atr_pct_min"] <= atr_pct <= p["atr_pct_max"]):
        return False

    rsi_val = rsi(closes, p["rsi_period"])
    if rsi_val is None or not (p["rsi_min"] <= rsi_val <= p["rsi_max"]):
        return False

    sma20 = sma(closes, 20)
    if sma20 is None or close < sma20:
        return False

    sma50 = sma(closes, 50)
    if sma50 is None or close < sma50:
        return False

    # Price vs 20 DMA: must be 5-15% above (not too close, not too extended)
    price_vs_20 = (close - sma20) / sma20 * 100
    if not (p["price_vs_20dma_min"] <= price_vs_20 <= p["price_vs_20dma_max"]):
        return False

    # 20 DMA vs 50 DMA spread: strongest differentiator for 300%+ moves
    dma_spread = (sma20 - sma50) / sma50 * 100
    if not (p["dma_spread_min"] <= dma_spread <= p["dma_spread_max"]):
        return False

    h52 = high_52w(candles)
    if h52 and (h52 - close) / h52 * 100 > p["within_pct_of_52w_high"]:
        return False

    avg_vol = avg_volume(candles, 20)
    if avg_vol and (vol / avg_vol) < p["volume_surge_factor"]:
        return False

    rs = pct_return(closes, 20)
    if rs is not None and nifty_ret is not None and (rs - nifty_ret) < p["rs_vs_nifty_min"]:
        return False

    return True

# ─────────────────────────────────────────────
# FORWARD SCAN — find peak move from entry
# ─────────────────────────────────────────────

def find_peak_move(candles, entry_idx, entry_price, p):
    """
    From entry_idx, scan forward up to forward_days candles.
    Track the highest close reached (peak).
    The trade is considered 'over' when price drops peak_drawdown_pct% from peak,
    or stop_loss_pct% from entry is hit.
    Returns dict with peak price, peak date, max move%, days to peak, exit info.
    """
    peak_price    = entry_price
    peak_date     = candles[entry_idx]["date"]
    stop_price    = entry_price * (1 - p["stop_loss_pct"] / 100)
    end_idx       = min(entry_idx + p["forward_days"], len(candles) - 1)
    exit_price    = candles[end_idx]["close"]
    exit_date     = candles[end_idx]["date"]
    exit_reason   = "Window end"
    days_to_peak  = 0

    for j in range(entry_idx, end_idx + 1):
        c = candles[j]
        close = c["close"]

        # Track peak
        if close > peak_price:
            peak_price = close
            peak_date  = c["date"]
            days_to_peak = j - entry_idx

        # Stop loss hit
        if close <= stop_price:
            exit_price  = close
            exit_date   = c["date"]
            exit_reason = f"Stop loss -{p['stop_loss_pct']}%"
            break

        # Peak drawdown — trade considered closed
        if peak_price > entry_price:
            drawdown_from_peak = (peak_price - close) / peak_price * 100
            if drawdown_from_peak >= p["peak_drawdown_pct"]:
                exit_price  = close
                exit_date   = c["date"]
                exit_reason = f"Peak drawdown -{p['peak_drawdown_pct']}%"
                break

    max_move_pct  = (peak_price - entry_price) / entry_price * 100
    final_move_pct = (exit_price - entry_price) / entry_price * 100

    # Format dates
    if hasattr(peak_date,  "date"): peak_date  = peak_date.date()
    if hasattr(exit_date,  "date"): exit_date  = exit_date.date()

    return {
        "peak_price":      round(peak_price,    2),
        "peak_date":       str(peak_date),
        "max_move_pct":    round(max_move_pct,  2),
        "exit_price":      round(exit_price,    2),
        "exit_date":       str(exit_date),
        "final_move_pct":  round(final_move_pct,2),
        "days_to_peak":    days_to_peak,
        "exit_reason":     exit_reason,
    }

# ─────────────────────────────────────────────
# SCAN ONE STOCK
# ─────────────────────────────────────────────

def scan_stock(symbol, candles, nifty_candles, p):
    """
    Walk forward. At each entry signal, scan forward for peak move.
    Only record if max_move_pct >= min_move_pct.
    Skip overlapping signals (don't re-enter while previous trade still running).
    """
    results = []
    n       = len(candles)
    lb      = p["lookback"]
    min_mv  = p["min_move_pct"]
    next_entry_idx = 0   # skip forward to avoid overlapping trades

    nifty_by_date = {}
    if nifty_candles:
        for c in nifty_candles:
            d = c["date"].date() if hasattr(c["date"], "date") else c["date"]
            nifty_by_date[d] = c["close"]

    def nifty_ret_at(idx):
        if idx < 20: return None
        d1 = candles[idx]["date"];    d1 = d1.date() if hasattr(d1,"date") else d1
        d2 = candles[idx-20]["date"]; d2 = d2.date() if hasattr(d2,"date") else d2
        n1 = nifty_by_date.get(d1); n2 = nifty_by_date.get(d2)
        if n1 and n2 and n2 > 0:
            return (n1 - n2) / n2 * 100
        return None

    i = lb
    while i < n - 10:
        if i < next_entry_idx:
            i += 1
            continue

        window = candles[max(0, i-300):i+1]

        if not entry_signal(window, nifty_ret_at(i), p):
            i += 1
            continue

        # Entry at next day's open
        if i + 1 >= n:
            break
        next_c      = candles[i + 1]
        entry_price = next_c["open"]
        entry_date  = next_c["date"]
        if hasattr(entry_date, "date"):
            entry_date = entry_date.date()
        entry_idx   = i + 1

        if entry_price <= 0:
            i += 1
            continue

        # Scan forward for peak
        fwd = find_peak_move(candles, entry_idx, entry_price, p)

        if fwd["max_move_pct"] >= min_mv:
            # Indicator values at entry signal
            closes       = [c["close"] for c in window]
            rsi_val      = rsi(closes, p["rsi_period"])
            atr_val      = atr(window, p["atr_period"])
            sma20        = sma(closes, 20)
            sma50        = sma(closes, 50)
            vol          = window[-1]["volume"]
            avg_vol      = avg_volume(window, 20)
            close_price  = closes[-1]
            price_vs_20  = round((close_price - sma20) / sma20 * 100, 2) if sma20 else ""
            dma_spread   = round((sma20 - sma50) / sma50 * 100, 2) if (sma20 and sma50) else ""

            shares   = int(p["capital_per_trade"] / entry_price)
            invested = round(shares * entry_price, 2)
            peak_pnl = round(shares * (fwd["peak_price"] - entry_price), 2)
            exit_pnl = round(shares * (fwd["exit_price"] - entry_price), 2)

            results.append({
                "symbol":           symbol,
                "signal_date":      str(candles[i]["date"].date() if hasattr(candles[i]["date"],"date") else candles[i]["date"]),
                "entry_date":       str(entry_date),
                "entry_price":      round(entry_price, 2),
                # Entry indicator snapshot
                "rsi_at_entry":     round(rsi_val, 1) if rsi_val else "",
                "atr_pct_entry":    round(atr_val/entry_price*100, 2) if atr_val else "",
                "sma20_at_entry":   round(sma20, 2) if sma20 else "",
                "sma50_at_entry":   round(sma50, 2) if sma50 else "",
                "price_vs_20dma":   price_vs_20,   # NEW: % above 20 DMA
                "dma_spread":       dma_spread,     # NEW: 20 DMA % above 50 DMA
                "vol_ratio":        round(vol/avg_vol, 2) if avg_vol else "",
                # Peak
                "peak_price":       fwd["peak_price"],
                "peak_date":        fwd["peak_date"],
                "max_move_pct":     fwd["max_move_pct"],
                "days_to_peak":     fwd["days_to_peak"],
                # Exit
                "exit_price":       fwd["exit_price"],
                "exit_date":        fwd["exit_date"],
                "final_move_pct":   fwd["final_move_pct"],
                "exit_reason":      fwd["exit_reason"],
                # Capital
                "shares":           shares,
                "invested":         invested,
                "peak_pnl":         peak_pnl,
                "exit_pnl":         exit_pnl,
            })

        # Skip forward past the forward scan window to avoid overlapping
        next_entry_idx = entry_idx + p["forward_days"]
        i = next_entry_idx

    return results

# ─────────────────────────────────────────────
# HTML REPORT
# ─────────────────────────────────────────────

def generate_html(all_results, params, scan_time):
    min_mv   = params["min_move_pct"]
    capital  = params["capital_per_trade"]

    # Sort by max_move_pct desc
    sorted_r = sorted(all_results, key=lambda x: x["max_move_pct"], reverse=True)

    # Per-symbol best
    sym_map = {}
    for r in all_results:
        s = r["symbol"]
        if s not in sym_map:
            sym_map[s] = []
        sym_map[s].append(r)

    sym_summary = []
    for sym, rows in sym_map.items():
        best    = max(rows, key=lambda x: x["max_move_pct"])
        total_peak_pnl = sum(r["peak_pnl"] for r in rows)
        sym_summary.append({
            "symbol":      sym,
            "signals":     len(rows),
            "best_move":   best["max_move_pct"],
            "best_entry":  best["entry_date"],
            "best_peak":   best["peak_price"],
            "avg_move":    round(sum(r["max_move_pct"] for r in rows) / len(rows), 1),
            "total_peak_pnl": total_peak_pnl,
        })
    sym_summary.sort(key=lambda x: x["best_move"], reverse=True)

    def fmt_inr(val):
        sign = "+" if val >= 0 else "-"
        val  = abs(val)
        if val >= 1e7:  return f"{sign}₹{val/1e7:.2f} Cr"
        if val >= 1e5:  return f"{sign}₹{val/1e5:.2f} L"
        return f"{sign}₹{val:,.0f}"

    def move_color(pct):
        if pct >= 200: return "#a855f7"
        if pct >= 100: return "#22c55e"
        if pct >= 50:  return "#f59e0b"
        return "#ef4444"

    def trade_rows():
        html = ""
        for r in sorted_r[:1000]:
            mc  = move_color(r["max_move_pct"])
            fmc = "#22c55e" if r["final_move_pct"] > 0 else "#ef4444"
            pmc = "#22c55e" if r["peak_pnl"] > 0 else "#ef4444"
            html += f"""<tr>
              <td class='sym'>{r['symbol']}</td>
              <td>{r['entry_date']}</td>
              <td>₹{r['entry_price']}</td>
              <td>{r['rsi_at_entry']}</td>
              <td>{r['atr_pct_entry']}%</td>
              <td>{r['price_vs_20dma']}%</td>
              <td>{r['dma_spread']}%</td>
              <td>{r['vol_ratio']}x</td>
              <td style='color:{mc};font-weight:800;font-size:1rem'>{r['max_move_pct']:+.1f}%</td>
              <td>₹{r['peak_price']}</td>
              <td>{r['peak_date']}</td>
              <td>{r['days_to_peak']}d</td>
              <td style='color:{fmc};font-weight:600'>{r['final_move_pct']:+.1f}%</td>
              <td style='color:{pmc};font-weight:600'>{fmt_inr(r['peak_pnl'])}</td>
              <td style='font-size:0.77rem;color:#64748b'>{r['exit_reason']}</td>
            </tr>"""
        return html

    def sym_rows():
        html = ""
        for s in sym_summary[:200]:
            mc  = move_color(s["best_move"])
            pmc = "#22c55e" if s["total_peak_pnl"] > 0 else "#ef4444"
            html += f"""<tr>
              <td class='sym'>{s['symbol']}</td>
              <td>{s['signals']}</td>
              <td style='color:{mc};font-weight:800;font-size:1rem'>{s['best_move']:+.1f}%</td>
              <td>{s['best_entry']}</td>
              <td>₹{s['best_peak']}</td>
              <td>{s['avg_move']:+.1f}%</td>
              <td style='color:{pmc};font-weight:600'>{fmt_inr(s['total_peak_pnl'])}</td>
            </tr>"""
        return html

    total_peak_pnl = sum(r["peak_pnl"] for r in all_results)
    over200  = sum(1 for r in all_results if r["max_move_pct"] >= 200)
    over500  = sum(1 for r in all_results if r["max_move_pct"] >= 500)
    best     = sorted_r[0] if sorted_r else {}

    return f"""<!DOCTYPE html>
<html>
<head>
<meta charset='utf-8'>
<meta http-equiv='Content-Type' content='text/html; charset=utf-8'>
<title>Swing 100%+ Move Finder</title>
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{font-family:'Segoe UI',sans-serif;background:#0f172a;color:#e2e8f0;padding:24px}}
  h1{{font-size:1.5rem;color:#38bdf8;margin-bottom:4px}}
  h2{{font-size:1rem;margin:24px 0 10px;padding-bottom:6px;border-bottom:1px solid #1e293b;color:#64748b}}
  .meta{{color:#64748b;font-size:0.82rem;margin-bottom:20px}}
  .banner{{display:flex;flex-wrap:wrap;gap:16px;margin-bottom:24px}}
  .card{{background:#1e293b;border-radius:12px;padding:16px 20px;min-width:160px}}
  .card-val{{font-size:1.7rem;font-weight:800}}
  .card-lbl{{font-size:0.74rem;color:#64748b;margin-top:3px}}
  .green{{color:#22c55e}} .red{{color:#ef4444}}
  .purple{{color:#a855f7}} .blue{{color:#38bdf8}}
  .legend{{display:flex;gap:16px;margin-bottom:14px;font-size:0.8rem}}
  .dot{{width:10px;height:10px;border-radius:50%;display:inline-block;margin-right:5px}}
  table{{width:100%;border-collapse:collapse;font-size:0.8rem}}
  th{{background:#1e293b;color:#64748b;padding:8px 10px;text-align:left;position:sticky;top:0;z-index:1}}
  td{{padding:6px 10px;border-bottom:1px solid #1e293b66}}
  tr:hover td{{background:#1e293b55}}
  .sym{{font-weight:700;color:#38bdf8}}
  .tabs{{display:flex;gap:8px;margin-bottom:14px}}
  .tab{{background:#1e293b;border:none;color:#94a3b8;padding:7px 16px;border-radius:6px;cursor:pointer;font-size:0.84rem}}
  .tab.active{{background:#38bdf8;color:#0f172a;font-weight:700}}
  .pane{{display:none}} .pane.active{{display:block}}
  .wrap{{overflow-x:auto}}
</style>
</head>
<body>
<h1>🚀 Swing Trade 100%+ Move Finder — 4 Years</h1>
<div class='meta'>Generated: {scan_time} &nbsp;|&nbsp;
Capital: ₹{capital:,}/trade &nbsp;|&nbsp;
Min move: {min_mv}%+ &nbsp;|&nbsp;
RSI {params['rsi_min']}–{params['rsi_max']} &nbsp;|&nbsp;
ATR {params['atr_pct_min']}–{params['atr_pct_max']}% &nbsp;|&nbsp;
Vol {params['volume_surge_factor']}–5x &nbsp;|&nbsp;
Price {params['price_vs_20dma_min']}–{params['price_vs_20dma_max']}% above 20DMA &nbsp;|&nbsp;
DMA spread {params['dma_spread_min']}–{params['dma_spread_max']}% &nbsp;|&nbsp;
SL -{params['stop_loss_pct']}% / Peak drawdown -{params['peak_drawdown_pct']}%
</div>

<div class='banner'>
  <div class='card'><div class='card-val blue'>{len(all_results)}</div><div class='card-lbl'>Signals with {min_mv}%+ move</div></div>
  <div class='card'><div class='card-val green'>{over200}</div><div class='card-lbl'>Signals with 200%+ move</div></div>
  <div class='card'><div class='card-val purple'>{over500}</div><div class='card-lbl'>Signals with 500%+ move</div></div>
  <div class='card'><div class='card-val green'>{fmt_inr(total_peak_pnl)}</div><div class='card-lbl'>Total peak P&amp;L (₹{capital:,}/trade)</div></div>
  <div class='card'><div class='card-val purple'>{best.get("max_move_pct","—"):+.1f}% if all_results else "—"</div><div class='card-lbl'>Best single move ({best.get("symbol","—")})</div></div>
</div>

<div class='legend'>
  <span><span class='dot' style='background:#a855f7'></span>500%+</span>
  <span><span class='dot' style='background:#22c55e'></span>100–500%</span>
  <span><span class='dot' style='background:#f59e0b'></span>50–100%</span>
</div>

<div class='tabs'>
  <button class='tab active' onclick="sw('all',this)">All Signals</button>
  <button class='tab' onclick="sw('sym',this)">By Symbol</button>
</div>

<div id='all' class='pane active'>
  <h2>All {min_mv}%+ Signals — sorted by Max Move (top 1000 shown)</h2>
  <div class='wrap'><table>
    <thead><tr>
      <th>Symbol</th><th>Entry Date</th><th>Entry ₹</th>
      <th>RSI</th><th>ATR%</th><th>Price vs 20DMA</th><th>DMA Spread</th><th>Vol Ratio</th>
      <th>Max Move</th><th>Peak ₹</th><th>Peak Date</th><th>Days to Peak</th>
      <th>Final Move</th><th>Peak P&amp;L</th><th>Exit Reason</th>
    </tr></thead>
    <tbody>{trade_rows()}</tbody>
  </table></div>
</div>

<div id='sym' class='pane'>
  <h2>By Symbol — best signal per stock (top 200)</h2>
  <div class='wrap'><table>
    <thead><tr>
      <th>Symbol</th><th>Signals</th><th>Best Move</th>
      <th>Best Entry</th><th>Peak ₹</th><th>Avg Move</th><th>Total Peak P&amp;L</th>
    </tr></thead>
    <tbody>{sym_rows()}</tbody>
  </table></div>
</div>

<script>
function sw(id,btn){{
  document.querySelectorAll('.pane').forEach(p=>p.classList.remove('active'));
  document.querySelectorAll('.tab').forEach(b=>b.classList.remove('active'));
  document.getElementById(id).classList.add('active');
  btn.classList.add('active');
}}
</script>
</body></html>"""

# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def safe_path(filepath):
    """
    Check if a file is locked (open in Excel/another process).
    If locked, return a timestamped alternative filename.
    """
    if not os.path.exists(filepath):
        return filepath
    try:
        with open(filepath, "a"):
            return filepath
    except PermissionError:
        base, ext = os.path.splitext(filepath)
        ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
        alt = f"{base}_{ts}{ext}"
        print(f"  WARNING: '{filepath}' is locked (open in Excel?).")
        print(f"  Saving to '{alt}' instead.")
        return alt


def main():
    print("=" * 62)
    print("  Swing Trade 100%+ Move Finder — Kite Connect")
    print("=" * 62)

    cfg  = load_config()
    kite = get_kite(cfg)
    p    = PARAMS

    watchlist = load_watchlist(WATCHLIST_CSV)
    watchlist = preload_tokens(kite, watchlist)

    to_date   = datetime.date.today()
    from_date = to_date - datetime.timedelta(days=365 * p["years_back"] + 120)
    print(f"\nBacktest window : {from_date} → {to_date}  ({p['years_back']} years)")
    print(f"Min move filter : {p['min_move_pct']}%+")
    print(f"Forward window  : {p['forward_days']} trading days (~2 years)\n")

    print("Fetching Nifty 50 history...")
    nifty_candles = fetch_ohlcv(kite, "NIFTY50", from_date, to_date, token=NIFTY50_TOKEN)
    print(f"  Nifty candles : {len(nifty_candles) if nifty_candles else 0}\n")

    all_results = []
    total       = len(watchlist)
    delay_s     = p["api_delay_ms"] / 1000
    est_mins    = (total * delay_s) / 60
    print(f"Scanning {total} stocks (~{est_mins:.0f} min)...\n")

    scan_start = time.time()
    for i, symbol in enumerate(watchlist, 1):
        elapsed   = time.time() - scan_start
        avg_s     = elapsed / i
        remaining = (total - i) * avg_s
        eta       = f"ETA {int(remaining//60)}m{int(remaining%60):02d}s" if i > 1 else "calculating..."

        print(f"[{i:>4}/{total}] {eta:<18} {symbol}...", end=" ")

        candles = fetch_ohlcv(kite, symbol, from_date, to_date)
        time.sleep(delay_s)

        if not candles or len(candles) < p["lookback"] + 10:
            print("skip")
            continue

        results = scan_stock(symbol, candles, nifty_candles, p)

        if results:
            best_mv = max(r["max_move_pct"] for r in results)
            print(f"{len(results)} signal(s) | best {best_mv:+.1f}%")
            all_results.extend(results)
        else:
            print("no 100%+ signals")

    # ── Summary
    print("\n" + "=" * 62)
    print(f"  Stocks scanned   : {total}")
    print(f"  100%+ signals    : {len(all_results)}")
    print(f"  200%+ signals    : {sum(1 for r in all_results if r['max_move_pct']>=200)}")
    print(f"  500%+ signals    : {sum(1 for r in all_results if r['max_move_pct']>=500)}")
    if all_results:
        best = max(all_results, key=lambda x: x["max_move_pct"])
        total_pnl = sum(r["peak_pnl"] for r in all_results)
        print(f"  Best move        : {best['max_move_pct']:+.1f}% ({best['symbol']} entry {best['entry_date']})")
        print(f"  Total peak P&L   : ₹{total_pnl:,.0f}")
    print("=" * 62)

    if not all_results:
        print("\nNo signals found. Try relaxing the entry conditions or min_move_pct.")
        return

    # ── Save CSV
    csv_path = safe_path("swing_100x.csv")
    keys = ["symbol","signal_date","entry_date","entry_price",
            "rsi_at_entry","atr_pct_entry","sma20_at_entry","sma50_at_entry",
            "price_vs_20dma","dma_spread","vol_ratio",
            "peak_price","peak_date","max_move_pct","days_to_peak",
            "exit_price","exit_date","final_move_pct","exit_reason",
            "shares","invested","peak_pnl","exit_pnl"]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=keys)
        w.writeheader()
        w.writerows(sorted(all_results, key=lambda x: x["max_move_pct"], reverse=True))
    print(f"\nCSV saved  : {csv_path}")

    # ── Save HTML
    scan_time   = datetime.datetime.now().strftime("%d %b %Y, %H:%M")
    html        = generate_html(all_results, p, scan_time)
    report_path = safe_path("swing_100x_report.html")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"HTML saved : {report_path}")

    try:
        webbrowser.open(f"file://{os.path.abspath(report_path)}")
    except:
        pass

if __name__ == "__main__":
    main()