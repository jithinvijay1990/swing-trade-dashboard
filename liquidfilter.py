"""
Liquid Stock Pre-Filter
=======================
Reads top_2000_indian_market_cap.csv, fetches the latest
day's OHLCV for each stock, and keeps only stocks that pass:

  1. Price between min_price and max_price
  2. Daily traded value >= min_daily_value_cr (₹ Cr)

Saves result to liquid_stocks.csv  — use this as input
for swing_trade_screener.py and swing_100x_backtest.py
by changing WATCHLIST_CSV = "liquid_stocks.csv"

Config : kite_config.json
Input  : top_2000_indian_market_cap.csv
Output : liquid_stocks.csv
"""

import json, os, csv, time, datetime
from kiteconnect import KiteConnect

# ─────────────────────────────────────────────
# FILTER CRITERIA — edit these
# ─────────────────────────────────────────────
FILTER = {
    "min_price":          50,       # ₹ minimum close price
    "max_price":          999999,   # ₹ maximum close price (999999 = no cap)
    "min_daily_value_cr": 50,       # minimum ₹ Cr daily traded value
    "api_delay_ms":       300,      # ms between API calls
}

INPUT_CSV  = "top_2000_indian_market_cap.csv"
OUTPUT_CSV = "liquid_stocks.csv"
CONFIG     = "kite_config.json"

# ─────────────────────────────────────────────
# NIFTY 50 index token (not in NSE instruments)
# ─────────────────────────────────────────────
NIFTY50_TOKEN = 256265

# ─────────────────────────────────────────────
# SETUP
# ─────────────────────────────────────────────

def load_config():
    with open(CONFIG) as f:
        return json.load(f)

def get_kite(cfg):
    kite = KiteConnect(api_key=cfg["api_key"])
    kite.set_access_token(cfg["access_token"])
    return kite

def load_symbols(csv_path):
    if not os.path.exists(csv_path):
        raise FileNotFoundError(f"Not found: {csv_path}")
    with open(csv_path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        headers = reader.fieldnames or []
        sym_col = next(
            (h for h in headers if any(k in h.lower() for k in ["symbol","ticker","nse","scrip"])),
            headers[0] if headers else None
        )
        rows = list(reader)

    # also try to grab Company Name column for the output
    name_col = next(
        (h for h in headers if any(k in h.lower() for k in ["company","name"])),
        None
    )
    symbols = []
    for row in rows:
        sym  = row[sym_col].strip().upper()
        name = row[name_col].strip() if name_col else ""
        if sym:
            symbols.append((sym, name))

    print(f"Loaded {len(symbols)} symbols from '{sym_col}' column")
    return symbols

# ─────────────────────────────────────────────
# TOKEN CACHE
# ─────────────────────────────────────────────

_token_cache = {}

def preload_tokens(kite, symbols):
    print("Loading instrument tokens...")
    instruments = kite.instruments("NSE")
    sym_set = {s for s, _ in symbols}
    for inst in instruments:
        if inst["tradingsymbol"] in sym_set:
            _token_cache[inst["tradingsymbol"]] = inst["instrument_token"]
    valid   = [(s, n) for s, n in symbols if s in _token_cache]
    skipped = len(symbols) - len(valid)
    print(f"  {len(valid)} valid  |  {skipped} skipped (BSE-only/delisted/renamed)")
    return valid

def fetch_last_candle(kite, symbol):
    """Fetch yesterday's (or latest available) daily candle."""
    to_date   = datetime.date.today()
    from_date = to_date - datetime.timedelta(days=7)   # go back a week to handle weekends
    try:
        tok = _token_cache.get(symbol)
        if tok is None:
            return None
        data = kite.historical_data(
            instrument_token=tok,
            from_date=str(from_date),
            to_date=str(to_date),
            interval="day"
        )
        return data[-1] if data else None
    except Exception:
        return None

# ─────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────

def main():
    print("=" * 55)
    print("  Liquid Stock Pre-Filter")
    print("=" * 55)
    print(f"  Price range    : ₹{FILTER['min_price']} – ₹{FILTER['max_price']}")
    print(f"  Min daily value: ₹{FILTER['min_daily_value_cr']} Cr")
    print()

    cfg  = load_config()
    kite = get_kite(cfg)

    symbols = load_symbols(INPUT_CSV)
    symbols = preload_tokens(kite, symbols)

    total     = len(symbols)
    delay_s   = FILTER["api_delay_ms"] / 1000
    est_mins  = (total * delay_s) / 60
    print(f"\nFetching latest candle for {total} stocks (~{est_mins:.0f} min)...\n")

    passed = []   # (symbol, name, close, daily_value_cr)
    failed_price     = 0
    failed_liquidity = 0
    failed_nodata    = 0

    scan_start = time.time()
    for i, (symbol, name) in enumerate(symbols, 1):
        elapsed   = time.time() - scan_start
        avg_s     = elapsed / i
        remaining = (total - i) * avg_s
        eta       = f"ETA {int(remaining//60)}m{int(remaining%60):02d}s" if i > 1 else "calculating..."

        print(f"[{i:>4}/{total}] {eta:<16} {symbol:<18}", end=" ")

        candle = fetch_last_candle(kite, symbol)
        time.sleep(delay_s)

        if candle is None:
            print("✗  no data")
            failed_nodata += 1
            continue

        close     = candle["close"]
        volume    = candle["volume"]
        daily_val = (close * volume) / 1e7   # in Cr

        # ── Price check
        if not (FILTER["min_price"] <= close <= FILTER["max_price"]):
            print(f"✗  price ₹{close:.0f} out of range")
            failed_price += 1
            continue

        # ── Liquidity check
        if daily_val < FILTER["min_daily_value_cr"]:
            print(f"✗  liquidity ₹{daily_val:.1f} Cr (need ₹{FILTER['min_daily_value_cr']} Cr)")
            failed_liquidity += 1
            continue

        passed.append({
            "Symbol":          symbol,
            "Company Name":    name,
            "Close":           round(close, 2),
            "Daily Value Cr":  round(daily_val, 1),
        })
        print(f"✅  ₹{close:.0f}  |  ₹{daily_val:.1f} Cr/day")

    # ── Summary
    print("\n" + "=" * 55)
    print(f"  Total scanned      : {total}")
    print(f"  Passed             : {len(passed)}")
    print(f"  Removed (price)    : {failed_price}")
    print(f"  Removed (liquidity): {failed_liquidity}")
    print(f"  Removed (no data)  : {failed_nodata}")
    print("=" * 55)

    if not passed:
        print("\nNo stocks passed. Try relaxing the filters.")
        return

    # ── Save CSV
    out_path = OUTPUT_CSV
    if os.path.exists(out_path):
        try:
            with open(out_path, "a"):
                pass
        except PermissionError:
            ts       = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
            out_path = f"liquid_stocks_{ts}.csv"
            print(f"  WARNING: '{OUTPUT_CSV}' locked — saving to '{out_path}'")

    with open(out_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["Symbol","Company Name","Close","Daily Value Cr"])
        writer.writeheader()
        writer.writerows(passed)

    print(f"\nSaved {len(passed)} liquid stocks → {out_path}")
    print(f"\nNext step: set WATCHLIST_CSV = \"{out_path}\"")
    print("in swing_trade_screener.py and swing_100x_backtest.py")

if __name__ == "__main__":
    main()