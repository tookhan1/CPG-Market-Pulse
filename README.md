# CPG-Market-Pulse-Agent

Automated CPG and retail market signal pipeline built with Python and SQLite. Ingests public retail/CPG RSS feeds, deduplicates syndicated stories, tags commercial themes and retailers, verifies every executive brief citation against SQLite, and outputs a self-contained store-shelf HTML dashboard alongside Markdown and CSV exports.

**Live dashboard:** https://tookhan1.github.io/CPG-Market-Pulse-Agent/

> Uses public RSS feeds or offline sample fixtures only. No API keys or proprietary data required.

## What It Does
- **Resilient multi-feed ingestion:** Pulls 4 public industry feeds (Retail Dive, Grocery Dive, Food Dive, Supply Chain Dive) with HTTP timeouts, per-feed error isolation, and health status logging in SQLite.
- **Canonical deduplication:** Strips `utm_*` tracking parameters and fragments plus normalizes title fingerprints to block syndicated duplicates across feeds.
- **Theme & retailer tagging:** Maps signals across 6 commercial buckets (`pricing`, `promo`, `private_label`, `supply_chain`, `consumer_demand`, `tariffs_trade`), 7 major retailers (Walmart, Target, Kroger, Costco, Aldi, Amazon, Dollar General), and deterministic signal flags (`risk_alert`, `positive`, `negative`, `neutral`).
- **Citation verifier gate:** Ensures every headline and link in the Top 3 Executive Intelligence Brief exists in the current SQLite dataset before publishing.
- **Zero-CDN interactive dashboard:** Generates a single-file HTML dashboard that shows the week as a store shelf: one block per story, one price tag per theme. Search and the theme, retailer, tone, and source filters combine, and a dark mode button remembers your choice. Also writes `daily_pulse.md` and `signals_latest.csv`.

## Architecture
```text
configs/feeds.json       src/fetch_feeds.py         data/market_pulse.db
(4 RSS feeds, retailers, (requests + feedparser,    (SQLite: canonical URL
 6 theme buckets)    -->  timeouts + isolation) -->  + title dedup, health)
        |                                                    |
        v (--offline)                                        v
tests/fixtures/                                     src/analyze_signals.py
sample_feed.xml                                     (tagging, 7d vs prior,
                                                     citation verifier)
                                                             |
                                                             v
                                                    src/build_digest.py
                                                 +-----------+-----------+
                                                 v           v           v
                                         daily_pulse   daily_pulse  signals_latest
                                             .html         .md          .csv
```

## Quick Start

### 1. Setup Environment
```powershell
python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. Offline Mode (Deterministic Test Run)
Uses `tests/fixtures/sample_feed.xml` with zero network calls:
```powershell
.venv\Scripts\python.exe src\fetch_feeds.py --offline
.venv\Scripts\python.exe src\build_digest.py
.venv\Scripts\pytest.exe -v
```

### 3. Live Mode
Ingests all 4 live public feeds and rebuilds the dashboard, brief, and CSV export:
```powershell
.venv\Scripts\python.exe src\fetch_feeds.py
.venv\Scripts\python.exe src\build_digest.py
```

Or run the bundled batch wrapper (logs output to `logs/pulse.log`):
```powershell
.\run_pulse.bat
```

Optional AI executive summary hook: set `GEMINI_API_KEY` and pass `--mode gemini` to use live synthesis with deterministic fallback and the same citation verifier gate.

## Sample Live Snapshot (4/4 Feeds OK, 39 Signals)

| Bucket | Current 7d | Prior 7d | Delta | Share of Voice %* |
| :--- | :---: | :---: | :---: | :---: |
| Supply Chain | 8 | 0 | +8 | 20.5% |
| Consumer Demand | 3 | 0 | +3 | 7.7% |
| Promo | 3 | 0 | +3 | 7.7% |
| Tariffs & Trade | 3 | 0 | +3 | 7.7% |
| Pricing | 2 | 0 | +2 | 5.1% |
| Private Label | 0 | 0 | 0 | 0.0% |

*Share of voice % is computed over total Current 7d signals (39). Total bucket hits (19, or 48.7%) differ from 39 because articles may match multiple buckets or none.*

### Summary Modes: Deterministic Fallback vs. Optional Gemini API
- **Default (Deterministic Fallback — Active):** Runs with zero API keys and zero cost. Uses rule-based Python logic to select and summarize the Top 3 signals, producing identical, 100% reproducible outputs every time on the same input data.
- **Optional (Live Gemini Synthesis):** Uses the Google AI Studio free tier (`GEMINI_API_KEY`, no credit card required) to generate richer prose summaries for the Executive Intelligence Brief while enforcing the same citation gate (shown on the page as `3 of 3 links match a stored story`). To enable it in GitHub Actions:
  1. Generate a free key in Google AI Studio.
  2. In this repo, go to **Settings → Secrets and variables → Actions → New repository secret**.
  3. Set Name to `GEMINI_API_KEY`, paste your key, and save.
  4. Trigger **Actions → Daily CPG Market Pulse → Run workflow**.

## Outputs
- `outputs/daily_pulse.html` - Self-contained store-shelf dashboard (story blocks by theme, search, combinable filters, dark mode)
- `outputs/daily_pulse.md` - GitHub-readable Markdown briefing
- `outputs/signals_latest.csv` - Analysis-ready flat export

## Daily Automation (Optional)
- **GitHub Actions + Pages:** Uses `.github/workflows/daily_pulse.yml` with `pages: write` and `id-token: write`. Enable **Settings -> Pages -> Source: GitHub Actions**, then trigger the first publish via **Actions -> Daily CPG Market Pulse -> Run workflow**. Publishes on every push to `main` and daily on schedule (`0 12 * * *` UTC).
- **Local Windows Task Scheduler (7:00 AM daily):**
```powershell
schtasks /Create /SC DAILY /TN "CPGMarketPulseAgent" /TR "C:\projects\market-pulse\run_pulse.bat" /ST 07:00 /F
```
To remove the local task later:
```powershell
schtasks /Delete /TN "CPGMarketPulseAgent" /F
```
