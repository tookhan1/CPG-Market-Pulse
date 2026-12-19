# cpg-market-pulse-agent

Modular **CPG Market Signal & Automated Briefing** prototype that ingests public retail/CPG RSS & Atom feeds, deduplicates articles incrementally in SQLite, tags commercial themes (`pricing`, `promo`, `private_label`, `supply_chain`, `consumer_demand`), and outputs executive-ready Markdown and HTML daily digests.

> Uses public or synthetic data only. No API keys or proprietary data required.

## Architecture

```text
+--------------------+     +--------------------+     +------------------------+
| configs/feeds.json | --> | src/fetch_feeds.py | --> |  data/market_pulse.db  |
| (RSS + keywords)   |     | (feedparser + UTC) |     |  (SQLite, PK = link)   |
+--------------------+     +--------------------+     +------------------------+
         |                                                         |
         v (fallback / --offline)                                  v
+-------------------------------+                     +------------------------+
| tests/fixtures/sample_feed.xml|                     |  src/build_digest.py   |
+-------------------------------+                     | (tag + 7d vs prior 7d) |
                                                      +------------------------+
                                                                   |
                                                      +------------+-----------+
                                                      v                        v
                                           outputs/daily_pulse.md   outputs/daily_pulse.html
```

## Quick Start

### 1. Setup Environment
```powershell
python -m venv .venv
.venv\Scripts\pip.exe install -r requirements.txt
```

### 2. Offline Mode (Recommended First Run)
Ingests `tests/fixtures/sample_feed.xml`, builds digests, and runs the test suite with zero network calls:
```powershell
.venv\Scripts\python.exe src\fetch_feeds.py --offline
.venv\Scripts\python.exe src\build_digest.py
.venv\Scripts\pytest.exe -v
```

### 3. Live Mode
Replace the placeholder URLs in `configs/feeds.json` with live public retail/CPG RSS or Atom feeds, then run:
```powershell
.venv\Scripts\python.exe src\fetch_feeds.py
.venv\Scripts\python.exe src\build_digest.py
```

Or run the bundled batch wrapper (logs timestamps and output to `logs/pulse.log`):
```powershell
.\run_pulse.bat
```

## Sample Digest Output

| Bucket | Current 7d | Prior 7d | Delta |
| :--- | ---: | ---: | ---: |
| pricing | 1 | 0 | +1 |
| promo | 1 | 0 | +1 |
| private_label | 1 | 0 | +1 |
| supply_chain | 1 | 0 | +1 |
| consumer_demand | 1 | 0 | +1 |

Outputs are generated at:
- `outputs/daily_pulse.md` — concise Markdown briefing
- `outputs/daily_pulse.html` — styled executive HTML digest

## Windows Task Scheduler (7:00 AM Daily)

Run this command once in PowerShell/CMD to register the daily job manually (not registered automatically by this repo):

```powershell
schtasks /Create /SC DAILY /TN "CPGMarketPulseAgent" /TR "C:\projects\market-pulse\run_pulse.bat" /ST 07:00 /F
```

To remove it later:
```powershell
schtasks /Delete /TN "CPGMarketPulseAgent" /F
```
