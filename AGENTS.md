# cpg-market-pulse-agent

Minimal CPG/retail news & public signal digest agent.

## Guardrails
- Public or synthetic data only; never use proprietary/PII data.
- Never hardcode API keys or secrets; use environment variables.
- Never run `git` commands.
- Keep edits localized, minimal, and token-efficient.
- Prefer fixtures/offline tests (`tests/fixtures/sample_feed.xml`) before live network calls.

## Communication
- End coding replies with a 2-line **Topic Spotlight** covering one of Topics 1–4 (using an Excel/BI analogy).
