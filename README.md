# Swing Trade Dashboard — Deployment Guide

## Files needed in this folder
```
app.py
swing_trade_screener.py
swing_100x_backtest.py
liquid_filter.py
liquid_stocks.csv          ← upload this manually after first run
requirements.txt
Procfile
.gitignore
```

## Deploy to Railway (recommended — free tier)

### Step 1 — Create a GitHub repo
1. Go to https://github.com/new
2. Create a private repo called `swing-trade-dashboard`
3. Upload all files in this folder to the repo

### Step 2 — Deploy on Railway
1. Go to https://railway.app and sign in with GitHub
2. Click **New Project → Deploy from GitHub repo**
3. Select your `swing-trade-dashboard` repo
4. Railway auto-detects the Procfile and deploys

### Step 3 — Set environment variables
In Railway dashboard → your project → **Variables** tab, add:
```
KITE_API_KEY      = your_zerodha_api_key
KITE_ACCESS_TOKEN = your_current_access_token
```

### Step 4 — Upload your CSV
Railway doesn't persist files between deploys. Two options:

**Option A (simplest):** Include `liquid_stocks.csv` directly in the GitHub repo.
Since it has no credentials, it's safe to commit.

**Option B:** Run `liquid_filter.py` locally first, then commit the output CSV.

### Step 5 — Get your URL
Railway gives you a URL like:
`https://swing-trade-dashboard-production.up.railway.app`

Open it from anywhere — phone, laptop, anywhere.

---

## IMPORTANT: Access token refresh

Zerodha access tokens expire daily. You need to update the env var each day:

1. Generate new token via Kite login
2. Go to Railway → Variables → update `KITE_ACCESS_TOKEN`
3. Railway redeploys automatically (takes ~30 seconds)

Or automate this with a small script using the Kite Connect login flow.

---

## Alternative: Render.com (also free)

1. Go to https://render.com
2. New → Web Service → connect GitHub repo
3. Build command: `pip install -r requirements.txt`
4. Start command: `gunicorn app:app --bind 0.0.0.0:$PORT --timeout 600 --workers 1 --threads 4`
5. Add same environment variables

---

## Local run (no cloud)
```bash
pip install -r requirements.txt
python app.py
# open http://localhost:5000
```
