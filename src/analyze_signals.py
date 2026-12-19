"""Signal intelligence: theme & retailer tagging, sentiment, spike detection, and citation verification."""

from collections import Counter
from datetime import datetime, timedelta, timezone
import json
import os
import re
from typing import Any

import requests

from fetch_feeds import canonicalize_url, normalize_title

RISK_ALERT_KEYWORDS = (
    "recall",
    "shortage",
    "disruption",
    "port delay",
    "delays",
    "bankrupt",
    "bankruptcy",
    "chapter 11",
    "layoff",
    "layoffs",
    "closure",
    "closures",
    "shutdown",
    "strike",
    "outage",
    "cyber",
    "ransomware",
    "breach",
    "lawsuit",
    "probe",
    "investigation",
    "tariff",
    "tariffs",
    "sanction",
    "embargo",
    "warning",
    "plunge",
    "slump",
    "crisis",
    "contaminated",
    "listeria",
    "salmonella",
)

NEGATIVE_KEYWORDS = (
    "decline",
    "declines",
    "declining",
    "drop",
    "drops",
    "dropped",
    "fall",
    "falls",
    "fell",
    "loss",
    "losses",
    "cut",
    "cuts",
    "cutting",
    "pressure",
    "pressures",
    "inflation",
    "higher cost",
    "higher freight",
    "cost increase",
    "squeeze",
    "headwind",
    "headwinds",
    "weak",
    "weaker",
    "miss",
    "misses",
    "tighter",
    "slowdown",
    "slows",
    "struggle",
    "struggles",
    "loss-making",
    "shrink",
    "shrinkage",
    "theft",
    "delay",
    "expense",
    "expenses",
)

POSITIVE_KEYWORDS = (
    "growth",
    "grows",
    "grow",
    "gain",
    "gains",
    "gaining",
    "surge",
    "surges",
    "boost",
    "boosts",
    "expand",
    "expands",
    "expansion",
    "launch",
    "launches",
    "record",
    "strong",
    "stronger",
    "beat",
    "beats",
    "lift",
    "lifts",
    "profit",
    "profitable",
    "recovery",
    "rebound",
    "innovation",
    "upgrade",
    "investment",
    "invests",
    "opening",
    "opens",
    "partnership",
    "efficiency",
    "savings",
    "loyalty",
)


def parse_utc(ts_str: str) -> datetime | None:
    if not ts_str:
        return None
    try:
        dt = datetime.fromisoformat(ts_str.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        return None


def _compile_word_pattern(phrase: str) -> re.Pattern[str]:
    escaped = re.escape(phrase.strip().lower())
    return re.compile(rf"(?<!\w){escaped}(?!\w)", re.IGNORECASE)


def tag_buckets(
    title: str,
    summary: str,
    keyword_buckets: dict[str, list[str]],
) -> list[str]:
    """Tag an article with matching commercial theme buckets."""
    text = f"{title} {summary}".lower()
    tags: list[str] = []
    for bucket, keywords in keyword_buckets.items():
        for kw in keywords:
            if len(kw) <= 4:
                if _compile_word_pattern(kw).search(text):
                    tags.append(bucket)
                    break
            elif kw.lower() in text:
                tags.append(bucket)
                break
    return sorted(tags)


def tag_retailers(
    title: str,
    summary: str,
    retailer_entities: dict[str, list[str]],
) -> list[str]:
    """Match configured retailer entities using word boundaries to avoid false positives."""
    text = f"{title} {summary}"
    matched: list[str] = []
    for retailer, aliases in retailer_entities.items():
        for alias in aliases:
            if _compile_word_pattern(alias).search(text):
                matched.append(retailer)
                break
    return sorted(matched)


def classify_sentiment(title: str, summary: str) -> str:
    """Deterministic sentiment / signal classification: risk_alert, negative, positive, neutral."""
    text = f"{title} {summary}".lower()
    if any(_compile_word_pattern(kw).search(text) for kw in RISK_ALERT_KEYWORDS):
        return "risk_alert"

    pos_hits = sum(1 for kw in POSITIVE_KEYWORDS if _compile_word_pattern(kw).search(text))
    neg_hits = sum(1 for kw in NEGATIVE_KEYWORDS if _compile_word_pattern(kw).search(text))

    if neg_hits > pos_hits and neg_hits > 0:
        return "negative"
    if pos_hits > neg_hits and pos_hits > 0:
        return "positive"
    return "neutral"


def spike_status(current_7d: int, prior_7d: int) -> str:
    """Classify rolling 7-day bucket velocity vs prior 7-day baseline."""
    if current_7d == 0:
        return "BASELINE"
    delta = current_7d - prior_7d
    if prior_7d == 0:
        return "SPIKE" if current_7d >= 3 else "ELEVATED"
    if current_7d >= prior_7d * 1.5 and delta >= 2:
        return "SPIKE"
    if delta > 0:
        return "ELEVATED"
    return "STEADY"


def _score_signal(item: dict) -> float:
    """Rank articles for Top 3 Signals to Watch deterministic synthesis."""
    score = 0.0
    if item.get("window") == "current_7d":
        score += 10.0
    elif item.get("window") == "prior_7d":
        score += 3.0
    sentiment = item.get("sentiment", "neutral")
    if sentiment == "risk_alert":
        score += 4.5
    elif sentiment == "negative":
        score += 2.0
    elif sentiment == "positive":
        score += 1.5
    score += min(len(item.get("tags", [])), 3) * 1.8
    score += min(len(item.get("retailers", [])), 2) * 2.2
    return score


def deterministic_executive_brief(tagged_items: list[dict], top_n: int = 3) -> list[dict]:
    """Select and summarize the top N highest-signal items deterministically."""
    ranked = sorted(
        tagged_items,
        key=lambda x: (_score_signal(x), x.get("published_utc", ""), x.get("title", "")),
        reverse=True,
    )
    selected = ranked[:top_n]
    brief: list[dict] = []
    for item in selected:
        tags = item.get("tags") or ["general"]
        retailers = item.get("retailers") or []
        summary = (item.get("summary") or "").strip()
        if len(summary) > 190:
            summary = summary[:187].rsplit(" ", 1)[0] + "..."
        if not summary:
            summary = f"Tracked under {', '.join(tags)} from {item.get('source', 'feed')}."
        brief.append(
            {
                "headline": item["title"],
                "url": item["link"],
                "source": item.get("source", ""),
                "published_utc": item.get("published_utc", ""),
                "primary_theme": tags[0],
                "themes": tags,
                "retailers": retailers,
                "sentiment": item.get("sentiment", "neutral"),
                "insight": summary,
            }
        )
    return brief


def generate_gemini_brief(tagged_items: list[dict], api_key: str, top_n: int = 3) -> list[dict]:
    """Call Gemini REST API to draft Top 3 executive signals strictly grounded in provided items."""
    model = os.environ.get("GEMINI_MODEL", "gemini-2.5-flash")
    endpoint = (
        f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
    )
    candidates = [
        {
            "headline": it["title"],
            "url": it["link"],
            "source": it["source"],
            "published_utc": it["published_utc"],
            "themes": it["tags"],
            "retailers": it["retailers"],
            "sentiment": it["sentiment"],
            "summary": it["summary"][:280],
        }
        for it in sorted(
            tagged_items,
            key=lambda x: (_score_signal(x), x.get("published_utc", "")),
            reverse=True,
        )[:25]
    ]

    prompt = (
        f"You are a CPG retail market intelligence analyst. "
        f"From the JSON articles below, select exactly {top_n} highest-impact signals to watch. "
        f"CRITICAL: Use the exact verbatim `headline` and `url` from the input JSON; never invent or modify URLs. "
        f"Return a JSON array where each element has keys: headline, url, insight (1-2 concise executive sentences), "
        f"primary_theme, sentiment.\n\n"
        f"ARTICLES:\n{json.dumps(candidates, ensure_ascii=False)}"
    )

    resp = requests.post(
        endpoint,
        headers={
            "Content-Type": "application/json",
            "x-goog-api-key": api_key,
        },
        json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": 0.2,
                "responseMimeType": "application/json",
            },
        },
        timeout=25,
    )
    resp.raise_for_status()
    payload = resp.json()
    text = (
        payload.get("candidates", [{}])[0]
        .get("content", {})
        .get("parts", [{}])[0]
        .get("text", "[]")
    )
    parsed = json.loads(text)
    if not isinstance(parsed, list):
        raise ValueError("Gemini output was not a JSON array")

    # Enrich with known metadata placeholders; verifier will still validate strictly.
    by_url = {canonicalize_url(it["link"]): it for it in tagged_items}
    results: list[dict] = []
    for entry in parsed[:top_n]:
        if not isinstance(entry, dict):
            continue
        url = str(entry.get("url") or "").strip()
        src_item = by_url.get(canonicalize_url(url))
        results.append(
            {
                "headline": str(entry.get("headline") or "").strip(),
                "url": url,
                "insight": str(entry.get("insight") or "").strip(),
                "primary_theme": str(entry.get("primary_theme") or (src_item["tags"][0] if src_item and src_item.get("tags") else "general")),
                "themes": src_item.get("tags", []) if src_item else [],
                "retailers": src_item.get("retailers", []) if src_item else [],
                "sentiment": str(entry.get("sentiment") or (src_item.get("sentiment", "neutral") if src_item else "neutral")),
                "source": src_item.get("source", "") if src_item else "",
                "published_utc": src_item.get("published_utc", "") if src_item else "",
            }
        )
    return results


def verify_citations(
    brief_items: list[dict[str, Any]],
    dataset_items: list[dict[str, Any]],
) -> dict[str, Any]:
    """Verify every headline and URL in the executive brief exists in the SQLite dataset.

    Strips any unverified or mismatched citations so zero hallucinated links reach outputs.
    """
    by_canonical_url: dict[str, dict[str, Any]] = {}
    for item in dataset_items:
        canon = canonicalize_url(item.get("link", ""))
        if canon:
            by_canonical_url[canon] = item
        raw = canonicalize_url(item.get("raw_url", ""))
        if raw and raw not in by_canonical_url:
            by_canonical_url[raw] = item

    verified: list[dict[str, Any]] = []
    rejected: list[dict[str, Any]] = []

    for entry in brief_items:
        url = str(entry.get("url") or "").strip()
        headline = str(entry.get("headline") or "").strip()
        canon_url = canonicalize_url(url)

        if not canon_url or canon_url not in by_canonical_url:
            rejected.append({**entry, "reason": "url_not_in_dataset"})
            continue

        matched = by_canonical_url[canon_url]
        norm_entry_title = normalize_title(headline)
        norm_db_title = normalize_title(matched.get("title", ""))
        if not norm_entry_title or norm_entry_title != norm_db_title:
            rejected.append({**entry, "reason": "headline_mismatch"})
            continue

        verified.append(
            {
                **entry,
                "headline": matched["title"],
                "url": matched["link"],
                "source": matched.get("source", entry.get("source", "")),
                "published_utc": matched.get("published_utc", entry.get("published_utc", "")),
                "verified": True,
            }
        )

    return {
        "verified": verified,
        "rejected": rejected,
        "checked_count": len(brief_items),
        "verified_count": len(verified),
        "stripped_count": len(rejected),
        "all_verified": len(rejected) == 0,
    }


def analyze_dataset(
    items: list[dict],
    config: dict,
    feed_health: list[dict] | None = None,
    as_of: datetime | None = None,
    mode: str = "deterministic",
) -> dict:
    """Run full tagging, sentiment, spike detection, executive brief, and citation verification."""
    now = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cur_start = now - timedelta(days=7)
    prior_start = now - timedelta(days=14)

    keyword_buckets: dict[str, list[str]] = config.get("keyword_buckets", {})
    retailer_entities: dict[str, list[str]] = config.get("retailer_entities", {})

    bucket_names = list(keyword_buckets.keys())
    bucket_cur = {b: 0 for b in bucket_names}
    bucket_prior = {b: 0 for b in bucket_names}
    bucket_total = {b: 0 for b in bucket_names}

    retailer_counts: Counter[str] = Counter()
    retailer_cur_counts: Counter[str] = Counter()
    sentiment_counts: Counter[str] = Counter()
    source_counts: Counter[str] = Counter()

    cur_total = 0
    prior_total = 0
    tagged_items: list[dict] = []

    for item in items:
        tags = tag_buckets(item["title"], item.get("summary", ""), keyword_buckets)
        retailers = tag_retailers(item["title"], item.get("summary", ""), retailer_entities)
        sentiment = classify_sentiment(item["title"], item.get("summary", ""))
        dt = parse_utc(item.get("published_utc", ""))

        window = "older"
        if dt is not None:
            if cur_start <= dt <= now:
                window = "current_7d"
                cur_total += 1
                for t in tags:
                    bucket_cur[t] += 1
                for r in retailers:
                    retailer_cur_counts[r] += 1
            elif prior_start <= dt < cur_start:
                window = "prior_7d"
                prior_total += 1
                for t in tags:
                    bucket_prior[t] += 1

        for t in tags:
            bucket_total[t] += 1
        for r in retailers:
            retailer_counts[r] += 1
        sentiment_counts[sentiment] += 1
        source_counts[item.get("source", "unknown")] += 1

        tagged_items.append(
            {
                **item,
                "tags": tags,
                "retailers": retailers,
                "sentiment": sentiment,
                "window": window,
            }
        )

    buckets = []
    spike_buckets = 0
    elevated_buckets = 0
    for b in bucket_names:
        cur = bucket_cur[b]
        prior = bucket_prior[b]
        delta = cur - prior
        sov = round((cur / cur_total) * 100.0, 1) if cur_total > 0 else 0.0
        status = spike_status(cur, prior)
        if status == "SPIKE":
            spike_buckets += 1
        elif status == "ELEVATED":
            elevated_buckets += 1
        buckets.append(
            {
                "name": b,
                "current_7d": cur,
                "prior_7d": prior,
                "total": bucket_total[b],
                "delta": delta,
                "share_of_voice_pct": sov,
                "status": status,
            }
        )

    # Order retailer leaderboard by total mentions descending, including zero-mention entities for transparency
    retailer_leaderboard = [
        {
            "name": name,
            "mentions": retailer_counts.get(name, 0),
            "current_7d": retailer_cur_counts.get(name, 0),
        }
        for name in retailer_entities.keys()
    ]
    retailer_leaderboard.sort(key=lambda r: (-r["mentions"], -r["current_7d"], r["name"]))
    top_retailer = (
        retailer_leaderboard[0]
        if retailer_leaderboard and retailer_leaderboard[0]["mentions"] > 0
        else {"name": "None", "mentions": 0, "current_7d": 0}
    )

    # Executive brief synthesis with optional live Gemini hook
    synthesis_mode = "deterministic"
    synthesis_note = "Deterministic signal-scored synthesis (offline safe)."
    raw_brief: list[dict] = []

    if mode == "gemini":
        api_key = os.environ.get("GEMINI_API_KEY", "").strip()
        if api_key and tagged_items:
            try:
                raw_brief = generate_gemini_brief(tagged_items, api_key=api_key, top_n=3)
                synthesis_mode = "gemini"
                synthesis_note = "Gemini AI synthesis verified against SQLite dataset."
            except Exception as exc:
                raw_brief = deterministic_executive_brief(tagged_items, top_n=3)
                synthesis_mode = "deterministic_fallback"
                synthesis_note = f"Gemini unavailable ({type(exc).__name__}); used deterministic fallback."
        else:
            raw_brief = deterministic_executive_brief(tagged_items, top_n=3)
            synthesis_mode = "deterministic_fallback"
            synthesis_note = "GEMINI_API_KEY not set; used deterministic fallback."
    else:
        raw_brief = deterministic_executive_brief(tagged_items, top_n=3)

    verification = verify_citations(raw_brief, tagged_items)
    verified_brief = verification["verified"]

    # If Gemini had every citation stripped, fall back to verified deterministic signals
    if synthesis_mode == "gemini" and not verified_brief and tagged_items:
        fallback_brief = deterministic_executive_brief(tagged_items, top_n=3)
        fallback_verification = verify_citations(fallback_brief, tagged_items)
        verified_brief = fallback_verification["verified"]
        synthesis_mode = "deterministic_fallback"
        synthesis_note = (
            f"All Gemini citations failed verification ({verification['stripped_count']} stripped); "
            "restored verified deterministic signals."
        )

    # Determine run mode and feed health summary
    health_list = list(feed_health or [])
    configured_feed_count = len(config.get("feeds", []))
    if health_list:
        modes = {h.get("mode", "live") for h in health_list}
        run_mode = "OFFLINE FIXTURE" if modes == {"offline"} else "LIVE"
        feeds_ok = sum(1 for h in health_list if h.get("status") == "ok")
        feeds_total = len(health_list)
    else:
        sources = {it.get("source", "") for it in tagged_items}
        run_mode = "OFFLINE FIXTURE" if sources == {"sample_feed"} else "LIVE"
        feeds_ok = len(sources)
        feeds_total = max(configured_feed_count, len(sources)) if run_mode == "LIVE" else max(len(sources), 1)

    return {
        "as_of": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "run_mode": run_mode,
        "feeds_ok": feeds_ok,
        "feeds_total": feeds_total,
        "feed_health": health_list,
        "total_items": len(tagged_items),
        "current_7d": cur_total,
        "prior_7d": prior_total,
        "delta": cur_total - prior_total,
        "spike_buckets": spike_buckets,
        "elevated_buckets": elevated_buckets,
        "top_retailer": top_retailer,
        "buckets": buckets,
        "retailers": retailer_leaderboard,
        "sentiments": {
            "risk_alert": sentiment_counts.get("risk_alert", 0),
            "negative": sentiment_counts.get("negative", 0),
            "positive": sentiment_counts.get("positive", 0),
            "neutral": sentiment_counts.get("neutral", 0),
        },
        "sources": sorted(source_counts.keys()),
        "executive_brief": verified_brief,
        "citation_verification": {
            "checked_count": verification["checked_count"],
            "verified_count": verification["verified_count"],
            "stripped_count": verification["stripped_count"],
            "all_verified": verification["all_verified"],
        },
        "synthesis_mode": synthesis_mode,
        "synthesis_note": synthesis_note,
        "items": tagged_items,
    }
