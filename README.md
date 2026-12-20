# CPG-Market-Pulse-Agent

Automated CPG and retail market signal pipeline built with Python and SQLite. Ingests public retail/CPG RSS feeds, deduplicates syndicated stories, tags commercial themes and retailers, verifies every executive brief citation against SQLite, and outputs a self-contained dark-slate HTML dashboard alongside Markdown and CSV exports.

> Uses public RSS feeds or offline sample fixtures only. No API keys or proprietary data required.

## What It Does
- **Resilient multi-feed ingestion:** Pulls 4 public industry feeds (Retail Dive, Grocery Dive, Food Dive, Supply Chain Dive) with HTTP timeouts, per-feed error isolation, and health status logging in SQLite.
- **Canonical deduplication:** Strips `utm_*` tracking parameters and fragments plus normalizes title fingerprints to block syndicated duplicates across feeds.
- **Theme & retailer tagging:** Maps signals across 6 commercial buckets (`pricing`, `promo`, `private_label`, `supply_chain`, `consumer_demand`, `tariffs_trade`), 7 major retailers (Walmart, Target, Kroger, Costco, Aldi, Amazon, Dollar General), and deterministic signal flags (`risk_alert`, `positive`, `negative`, `neutral`).
- **Citation verifier gate:** Ensures every headline and link in the Top 3 Executive Intelligence Brief exists in the current SQLite dataset before publishing.
- **Zero-CDN interactive dashboard:** Generates a single-file dark-slate HTML dashboard with inline SVG charts, client-side search, and clickable filter pills (theme, retailer, source, risk alert), plus `daily_pulse.md` and `signals_latest.csv`.

## Architecture
```text
configs/feeds.json              src/fetch_feeds.py            data/market_pulse.db
(4 public RSS feeds,            (requests + feedparser,       (SQLite: canonical URL +
 retailers, 6 buckets)    -->    timeout + error isolation) -->title fingerprint dedup,
        |                                                      feed health status)
        v (--offline fallback)                                        |
tests/fixtures/sample_feed.xml                                        v
                                                              src/analyze_signals.py
                                                              (tagging, 7d vs prior 7d,
                                                               citation verifier)
                                                                      |
                                                                      v
                                                              src/build_digest.py
                                                        +-------------+-------------+
                                                        v             v             v
                                               daily_pulse.html  daily_pulse.md  signals_latest.csv









# CPG-Market-Pulse-Agent

Automated **CPG Market Intelligence & Signal Pipeline** that ingests 4 live public retail/CPG RSS feeds, normalizes and deduplicates syndicated articles in SQLite, tags commercial themes and retailers, scores sentiment and 7-day spike velocity, verifies every executive citation against the database, and publishes a self-contained dark-slate interactive dashboard to **GitHub Pages**.

> Public or synthetic data only. No proprietary/PII data and zero hardcoded API keys.

## Live Cloud Architecture

```text
  GitHub Actions (cron: 0 12 * * * / 7:00 AM EST + workflow_dispatch)
                                 |
        +------------------------+------------------------+
        v                                                 v
+--------------------+                         +--------------------+
| configs/feeds.json |                         | actions/cache      |
| 4 Dive RSS Feeds   |                         | history_snapshot   |
| + 6 Theme Buckets  |                         | (rolling 90d JSON) |
| + 7 Retailers      |                         +--------------------+
+--------------------+                                    |
        |                                                 v
        +------------------------+------------------------+
                                 v
                     +----------------------+
                     |  src/fetch_feeds.py  |
                     |  - timeout + UA hdr  |
                     |  - per-feed isolation|
                     |  - URL & title dedup |
                     |  - feed_health SQL   |
                     +----------------------+
                                 |
                                 v
                     +----------------------+
                     | src/analyze_signals  |
                     |  - retailer tagging  |
                     |  - sentiment/risk    |
                     |  - spike detection   |
                     |  - Gemini hook +     |
                     |    Citation Verifier |
                     +----------------------+
                                 |
                                 v
                     +----------------------+
                     |  src/build_digest.py |
                     +----------------------+
                       /         |         \
                      v          v          v
       outputs/daily_pulse.html  .md    signals_latest.csv
                      |
                      v (staged to pages/index.html)
               GitHub Pages Live Dashboard
```

## Feed Sources & Resilience

| Feed | URL | Category |
| :--- | :--- | :--- |
| **Retail Dive** | `https://www.retaildive.com/feeds/news/` | Retail |
| **Grocery Dive** | `https://www.grocerydive.com/feeds/news` | Grocery |
| **Food Dive** | `https://www.fooddive.com/feeds/news` | CPG / Food |
| **Supply Chain Dive** | `https://www.supplychaindive.com/feeds/news/` | Supply Chain |

- **Timeout & Error Isolation:** Every feed is fetched via `requests.get` with a standard `User-Agent` header and configurable timeout (`--timeout`, default 15s). If one feed fails or times out, the remaining feeds still ingest cleanly.
- **Health Tracking:** Each run records `status` (`ok` / `error`), `item_count`, `error_message`, and `fetched_at` in SQLite table `feed_health`.
- **Two-Layer Deduplication:**
  1. **Canonical URL normalization** strips `utm_*`, `fbclid`, `gclid`, fragments, and trailing slashes.
  2. **Normalized title fingerprinting** (SHA-256) blocks syndicated duplicates published across different feeds.

## Tracked Signal Taxonomy

- **Theme Buckets (6):** `pricing`, `promo`, `private_label`, `supply_chain`, `consumer_demand`, `tariffs_trade`
- **Retailer Entities (7):** Walmart, Target, Kroger, Costco, Aldi, Amazon, Dollar General (word-boundary matched to avoid false positives like `"targeted"`)
- **Sentiment / Risk Tags:** `risk_alert`, `negative`, `positive`, `neutral`
- **Spike Status Labels:** `SPIKE`, `ELEVATED`, `STEADY`, `BASELINE` (comparing Current 7d vs Prior 7d with Share of Voice %)
- **Citation Verifier Gate:** Every headline and URL in the Executive Intelligence Brief is checked against the SQLite dataset; unverified or hallucinated links are stripped automatically.

## Quick Start (Local)

### 1. Setup Environment
```powershell
python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. Offline Mode & Tests
```powershell
.venv\Scripts\pytest.exe -v
.venv\Scripts\python.exe src\fetch_feeds.py --offline
.venv\Scripts\python.exe src\build_digest.py
```

### 3. Live Mode
```powershell
.venv\Scripts\python.exe src\fetch_feeds.py
.venv\Scripts\python.exe src\build_digest.py
```

Optional AI executive brief (falls back cleanly to deterministic synthesis if `GEMINI_API_KEY` is unset):
```powershell
$env:GEMINI_API_KEY = "your-key-here"
.venv\Scripts\python.exe src\build_digest.py --mode gemini
```

Or run the local batch wrapper (logs output to `logs/pulse.log`):
```powershell
.\run_pulse.bat
```

## GitHub Pages Setup

1. Push this repository to GitHub on `main`.
2. Go to **Settings → Pages → Build and deployment → Source** and select **GitHub Actions**.
3. *(Optional)* Add `GEMINI_API_KEY` under **Settings → Secrets and variables → Actions** to enable live Gemini synthesis (zero impact if omitted—deterministic fallback runs automatically).
4. Trigger **Actions → Daily CPG Market Pulse → Run workflow** to publish immediately. After that, the pipeline runs automatically every day at **12:00 UTC (7:00 AM EST)**.

## Sample Signal Output (Offline Fixture)

| Bucket | Current 7d | Prior 7d | Delta | SOV % | Status |
| :--- | ---: | ---: | ---: | ---: | :--- |
| pricing | 1 | 0 | +1 | 33.3% | `ELEVATED` |
| promo | 1 | 0 | +1 | 33.3% | `ELEVATED` |
| private_label | 1 | 0 | +1 | 33.3% | `ELEVATED` |
| supply_chain | 1 | 0 | +1 | 33.3% | `ELEVATED` |
| consumer_demand | 1 | 0 | +1 | 33.3% | `ELEVATED` |
| tariffs_trade | 0 | 0 | 0 | 0.0% | `BASELINE` |

Generated artifacts:
- `outputs/daily_pulse.html` — self-contained dark-slate interactive dashboard (inline SVGs, search & filter pills, zero external CDN dependencies)
- `outputs/daily_pulse.md` — GitHub-readable Markdown executive brief
- `outputs/signals_latest.csv` — analysis-ready CSV export
