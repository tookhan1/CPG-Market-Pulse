"""Offline tests for resilient ingestion, deduplication, signal intelligence, verification, and outputs."""

import csv
from datetime import datetime, timezone
from pathlib import Path
import re
import sqlite3
import subprocess
import sys
from unittest.mock import MagicMock, patch
from urllib.parse import unquote
from xml.etree import ElementTree

import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

import analyze_signals  # noqa: E402
import build_digest  # noqa: E402
import fetch_feeds  # noqa: E402


def _run_fetch_offline(db_path: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [
            sys.executable,
            str(ROOT_DIR / "src" / "fetch_feeds.py"),
            "--offline",
            "--db",
            str(db_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )


def _count_rows(db_path: Path) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute("SELECT COUNT(*) FROM items").fetchone()[0]
    finally:
        conn.close()


def test_offline_ingestion(tmp_path: Path) -> None:
    db_path = tmp_path / "market_pulse.db"
    result = _run_fetch_offline(db_path)
    assert "fetched: 3" in result.stdout
    assert "inserted: 3" in result.stdout
    assert "skipped_duplicates: 0" in result.stdout
    assert "feeds_ok: 1/1" in result.stdout
    assert _count_rows(db_path) == 3

    conn = sqlite3.connect(db_path)
    try:
        health = conn.execute(
            "SELECT feed_name, status, item_count, mode FROM feed_health"
        ).fetchall()
    finally:
        conn.close()
    assert health == [("sample_feed", "ok", 3, "offline")]


def test_sqlite_duplicate_blocking(tmp_path: Path) -> None:
    db_path = tmp_path / "market_pulse.db"
    first = _run_fetch_offline(db_path)
    second = _run_fetch_offline(db_path)

    assert "inserted: 3" in first.stdout
    assert "fetched: 3" in second.stdout
    assert "inserted: 0" in second.stdout
    assert "skipped_duplicates: 3" in second.stdout
    assert _count_rows(db_path) == 3


def test_canonical_url_normalization() -> None:
    raw = (
        "HTTPS://www.RetailDive.com/news/example-story/"
        "?utm_source=newsletter&utm_medium=email&id=42&fbclid=abc#section-2"
    )
    assert (
        fetch_feeds.canonicalize_url(raw)
        == "https://www.retaildive.com/news/example-story?id=42"
    )


def test_title_fingerprint_dedup(tmp_path: Path) -> None:
    db_path = tmp_path / "market_pulse.db"
    conn = fetch_feeds.init_db(db_path)
    try:
        items = [
            {
                "link": "https://www.retaildive.com/news/walmart-value-push",
                "raw_url": "https://www.retaildive.com/news/walmart-value-push",
                "title": "Walmart Expands Private-Label Line Amid Inflation!",
                "title_fingerprint": fetch_feeds.title_fingerprint(
                    "Walmart Expands Private-Label Line Amid Inflation!"
                ),
                "published_utc": "2026-12-18T10:00:00Z",
                "source": "retail_dive",
                "summary": "First feed version.",
                "fetched_at": "2026-12-19T12:00:00Z",
            },
            {
                "link": "https://www.grocerydive.com/news/walmart-value-push-syndicated",
                "raw_url": "https://www.grocerydive.com/news/walmart-value-push-syndicated?utm_source=rss",
                "title": "walmart expands private label line amid inflation",
                "title_fingerprint": fetch_feeds.title_fingerprint(
                    "walmart expands private label line amid inflation"
                ),
                "published_utc": "2026-12-18T11:00:00Z",
                "source": "grocery_dive",
                "summary": "Syndicated duplicate across feeds.",
                "fetched_at": "2026-12-19T12:00:00Z",
            },
        ]
        inserted, skipped = fetch_feeds.store_items(conn, items)
    finally:
        conn.close()

    assert inserted == 1
    assert skipped == 1
    assert _count_rows(db_path) == 1


def test_single_feed_failure_isolation(tmp_path: Path) -> None:
    sample_xml = (ROOT_DIR / "tests" / "fixtures" / "sample_feed.xml").read_bytes()
    config = {
        "feeds": [
            {"name": "timeout_feed", "url": "https://example.com/slow.rss"},
            {"name": "healthy_feed", "url": "https://example.com/good.rss"},
        ]
    }

    ok_response = MagicMock()
    ok_response.content = sample_xml
    ok_response.raise_for_status.return_value = None

    def _side_effect(url: str, timeout: int = 15, headers: dict | None = None):
        if "slow.rss" in url:
            raise requests.Timeout("timed out after 15s")
        return ok_response

    with patch("fetch_feeds.requests.get", side_effect=_side_effect):
        items, health = fetch_feeds.fetch_items(config, offline=False, timeout=5)

    assert len(items) == 3
    by_name = {h["feed_name"]: h for h in health}
    assert by_name["timeout_feed"]["status"] == "error"
    assert by_name["timeout_feed"]["item_count"] == 0
    assert by_name["healthy_feed"]["status"] == "ok"
    assert by_name["healthy_feed"]["item_count"] == 3

    db_path = tmp_path / "isolation.db"
    conn = fetch_feeds.init_db(db_path)
    try:
        inserted, _ = fetch_feeds.store_items(conn, items)
        fetch_feeds.record_feed_health(conn, health)
        stored_health = dict(
            conn.execute("SELECT feed_name, status FROM feed_health").fetchall()
        )
    finally:
        conn.close()
    assert inserted == 3
    assert stored_health == {"timeout_feed": "error", "healthy_feed": "ok"}


def test_keyword_and_retailer_tagging_no_publix() -> None:
    config_text = (ROOT_DIR / "configs" / "feeds.json").read_text(encoding="utf-8")
    assert "publix" not in config_text.lower()

    config = fetch_feeds.load_config(ROOT_DIR / "configs" / "feeds.json")
    buckets = config["keyword_buckets"]
    retailers = config["retailer_entities"]

    assert set(buckets.keys()) == {
        "pricing",
        "promo",
        "private_label",
        "supply_chain",
        "consumer_demand",
        "tariffs_trade",
    }
    assert "publix" not in {r.lower() for r in retailers.keys()}

    tags_1 = analyze_signals.tag_buckets(
        "Major Grocer Expands Private Label Line",
        "Store brand snacks gain share amid list price inflation and new import tariffs.",
        buckets,
    )
    assert "private_label" in tags_1
    assert "pricing" in tags_1
    assert "tariffs_trade" in tags_1

    # Word boundary check: "targeted" must NOT match retailer "Target"
    matched_false_positive = analyze_signals.tag_retailers(
        "Beverage Maker Increases Promo Frequency",
        "Targeted discount campaigns lift basket volume at Walmart and Aldi.",
        retailers,
    )
    assert matched_false_positive == ["Aldi", "Walmart"]
    assert "Target" not in matched_false_positive


def test_sentiment_and_spike_detection() -> None:
    assert (
        analyze_signals.classify_sentiment(
            "Retailer Issues Food Recall After Port Delays",
            "Contaminated shipment triggers shortage.",
        )
        == "risk_alert"
    )
    assert (
        analyze_signals.classify_sentiment(
            "Grocer Expands Store Brand Growth",
            "Strong sales boost profit and margin recovery.",
        )
        == "positive"
    )
    assert (
        analyze_signals.classify_sentiment(
            "Traffic Declines Amid Weaker Spending",
            "Higher cost pressure hurts quarterly margin.",
        )
        == "negative"
    )
    assert analyze_signals.spike_status(5, 2) == "SPIKE"
    assert analyze_signals.spike_status(3, 0) == "SPIKE"
    assert analyze_signals.spike_status(2, 1) == "ELEVATED"
    assert analyze_signals.spike_status(2, 2) == "STEADY"
    assert analyze_signals.spike_status(0, 3) == "BASELINE"


def test_citation_verifier_catches_fake_url() -> None:
    dataset = [
        {
            "title": "Walmart Expands Private Label Line",
            "link": "https://www.retaildive.com/news/walmart-private-label",
            "source": "retail_dive",
            "published_utc": "2026-12-18T10:00:00Z",
        }
    ]
    brief = [
        {
            "headline": "Walmart Expands Private Label Line",
            "url": "https://www.retaildive.com/news/walmart-private-label?utm_source=email",
            "insight": "Verified real signal.",
        },
        {
            "headline": "Hallucinated Merger Rumor",
            "url": "https://www.example-fake.com/made-up-story",
            "insight": "Should be stripped by citation verifier.",
        },
    ]

    result = analyze_signals.verify_citations(brief, dataset)
    assert result["checked_count"] == 2
    assert result["verified_count"] == 1
    assert result["stripped_count"] == 1
    assert result["all_verified"] is False
    assert result["verified"][0]["url"] == "https://www.retaildive.com/news/walmart-private-label"
    assert all("example-fake.com" not in x["url"] for x in result["verified"])


def test_build_digest_outputs(tmp_path: Path) -> None:
    db_path = tmp_path / "market_pulse.db"
    out_dir = tmp_path / "outputs"
    _run_fetch_offline(db_path)

    as_of = datetime(2026, 12, 19, 16, 0, 0, tzinfo=timezone.utc)
    md_path, html_path, csv_path = build_digest.write_digest(
        config_path=ROOT_DIR / "configs" / "feeds.json",
        db_path=db_path,
        out_dir=out_dir,
        as_of=as_of,
    )

    assert md_path.exists()
    assert html_path.exists()
    assert csv_path.exists()

    md_text = md_path.read_text(encoding="utf-8")
    html_text = html_path.read_text(encoding="utf-8")

    assert "## 7-Day Volume Comparison" in md_text
    assert "| Total Signals | 3 | 0 | +3 |" in md_text
    assert "## Retailer Mentions Leaderboard" in md_text
    assert "Top 3 Signals to Watch" in md_text

    # Verify self-contained store-shelf dashboard with interactive JS
    assert 'class="shelf"' in html_text
    assert "Offline sample" in html_text
    assert "Three to watch" in html_text
    assert "Retailers in the news" in html_text
    assert "signal-search" in html_text
    assert "https://cdn." not in html_text.lower()
    assert "publix" not in html_text.lower()

    # Verify CSV export structure
    with csv_path.open("r", encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    assert len(rows) == 3
    assert set(rows[0].keys()) == {
        "published_utc",
        "source",
        "title",
        "link",
        "window",
        "sentiment",
        "themes",
        "retailers",
        "summary",
    }


def test_retailer_tie_break_and_display() -> None:
    config = {
        "keyword_buckets": {"pricing": ["price"]},
        "retailer_entities": {
            "Amazon": ["amazon"],
            "Kroger": ["kroger"],
            "Walmart": ["walmart"],
            "Aldi": ["aldi"],
        },
    }
    as_of = datetime(2026, 12, 19, 21, 35, 0, tzinfo=timezone.utc)
    items = [
        {
            "title": "Amazon adjusts price",
            "summary": "",
            "link": "https://example.com/1",
            "source": "retail_dive",
            "published_utc": "2026-12-18T10:00:00Z",
        },
        {
            "title": "Kroger adjusts price",
            "summary": "",
            "link": "https://example.com/2",
            "source": "grocery_dive",
            "published_utc": "2026-12-18T11:00:00Z",
        },
        {
            "title": "Walmart adjusts price",
            "summary": "",
            "link": "https://example.com/3",
            "source": "retail_dive",
            "published_utc": "2026-12-18T12:00:00Z",
        },
    ]
    digest = analyze_signals.analyze_dataset(items=items, config=config, as_of=as_of)
    assert digest["top_retailer"]["name"] == "3-way tie (1)"
    assert digest["top_retailer"]["is_tie"] is True
    assert digest["top_retailer"]["subtitle"] == "Amazon, Kroger, Walmart · 1 mentions each"

    html_out = build_digest.render_html(digest)
    md_out = build_digest.render_markdown(digest)
    for name in ("Amazon", "Kroger", "Walmart"):
        assert f'data-k="retailer" data-v="{name}"' in html_out
    assert "Tracked but not named this week: Aldi." in html_out
    assert "3-way tie (1)" in md_out
    assert "Amazon, Kroger, Walmart" in md_out


def test_cold_start_baseline_rule() -> None:
    config = {
        "keyword_buckets": {"pricing": ["price"], "promo": ["coupon"]},
        "retailer_entities": {"Walmart": ["walmart"]},
    }
    as_of = datetime(2026, 12, 19, 21, 35, 0, tzinfo=timezone.utc)
    # 4 current-7d items matching pricing, 0 matching promo, 0 prior-7d items
    items = [
        {
            "title": f"Walmart updates price tier {i}",
            "summary": "",
            "link": f"https://example.com/p-{i}",
            "source": "retail_dive",
            "published_utc": "2026-12-18T10:00:00Z",
        }
        for i in range(4)
    ]
    digest = analyze_signals.analyze_dataset(items=items, config=config, as_of=as_of)
    assert digest["is_cold_start"] is True
    assert digest["spike_buckets"] == 0
    assert digest["elevated_buckets"] == 0
    by_name = {b["name"]: b["status"] for b in digest["buckets"]}
    assert by_name["pricing"] == "BASELINE"
    assert by_name["promo"] == "NO HITS"
    assert "SPIKE" not in by_name.values()

    html_out = build_digest.render_html(digest)
    assert "This is the first week on file" in html_out
    assert "No prior week yet" in html_out
    assert ">Spike<" not in html_out
    assert "Pricing leads this week with 4 of 4 stories.<br>Promo has none." in html_out


def test_sentiment_tightening_and_private_label_expansion() -> None:
    config = fetch_feeds.load_config(ROOT_DIR / "configs" / "feeds.json")
    buckets = config["keyword_buckets"]

    # Routine executive hire must not be classified negative even with cost-cutting context in summary
    assert (
        analyze_signals.classify_sentiment(
            "Major Grocer Taps Veteran to Serve as Chief Supply Chain Officer",
            "Executive previously oversaw cost cuts and network delays.",
        )
        == "neutral"
    )
    # Regulatory ban must not flip positive from promo/expansion terms
    assert (
        analyze_signals.classify_sentiment(
            "Surveillance Pricing Ban Takes Effect Next Month",
            "Retailers launch new loyalty discounts to boost growth.",
        )
        != "positive"
    )
    # Cautious question headline must not be falsely tagged positive
    assert (
        analyze_signals.classify_sentiment(
            "Where are the holiday mall shoppers?",
            "Analysts watch traffic recovery and potential store growth.",
        )
        != "positive"
    )
    # Layoff + blowback headline with capital spending must not be positive or mislabeled as consumer_demand
    assert (
        analyze_signals.classify_sentiment(
            "Retailer touts store investments as it faces blowback over layoffs",
            "Capital spending on store projects continues amid restructuring.",
        )
        == "risk_alert"
    )
    assert "consumer_demand" not in analyze_signals.tag_buckets(
        "Retailer touts store investments as it faces blowback over layoffs",
        "Capital spending on store projects continues amid restructuring.",
        buckets,
    )
    # Expanded private_label terms
    assert "private_label" in analyze_signals.tag_buckets(
        "Shoppers Turn to Store Brand Staples", "Kirkland items lead basket share.", buckets
    )
    assert "private_label" in analyze_signals.tag_buckets(
        "New Great Value and Good & Gather Launches", "", buckets
    )
    assert "private_label" in analyze_signals.tag_buckets(
        "Member's Mark and Signature Select Expand", "Alongside Simply Nature and Up & Up.", buckets
    )


def test_human_utc_timestamp_formatting() -> None:
    assert build_digest._fmt_human_utc("2026-12-19T21:35:42Z") == "Dec 19, 2026 · 21:35 UTC"


def test_untagged_count_and_no_publix_references() -> None:
    config = fetch_feeds.load_config(ROOT_DIR / "configs" / "feeds.json")
    as_of = datetime(2026, 12, 19, 21, 35, 0, tzinfo=timezone.utc)
    items = [
        {
            "title": "Retailer opens new headquarters office",
            "summary": "General corporate announcement with no tracked theme keywords.",
            "link": "https://example.com/general-1",
            "source": "retail_dive",
            "published_utc": "2026-12-18T10:00:00Z",
        },
        {
            "title": "Company updates annual sustainability report",
            "summary": "Board approves recycling goals.",
            "link": "https://example.com/general-2",
            "source": "food_dive",
            "published_utc": "2026-12-18T12:00:00Z",
        },
        {
            "title": "Walmart expands store brand line amid inflation",
            "summary": "Lower prices boost private label volume.",
            "link": "https://example.com/tagged-1",
            "source": "grocery_dive",
            "published_utc": "2026-12-18T14:00:00Z",
        },
    ]
    digest = analyze_signals.analyze_dataset(items=items, config=config, as_of=as_of)
    assert digest["untagged_count"] == 2
    assert digest["bucket_hit_total"] > 0

    html_out = build_digest.render_html(digest)
    md_out = build_digest.render_markdown(digest)
    assert 'data-v="none" data-n="No theme"' in html_out
    assert html_out.count('data-theme="none"') == 2
    assert "sits on both shelves" in html_out
    assert "multi-tagging" in md_out.lower()

    for rel in ("configs/feeds.json", "src/analyze_signals.py", "src/build_digest.py"):
        content = (ROOT_DIR / rel).read_text(encoding="utf-8").lower()
        assert "publix" not in content


def test_ux_clarifications_feed_health_panel_and_copy() -> None:
    config = fetch_feeds.load_config(ROOT_DIR / "configs" / "feeds.json")
    as_of = datetime(2026, 12, 19, 21, 35, 0, tzinfo=timezone.utc)
    feed_health = [
        {
            "feed_name": "retail_dive",
            "feed_url": "https://www.retaildive.com/feeds/news/",
            "status": "ok",
            "item_count": 10,
            "error_message": "",
            "fetched_at": "2026-12-19T21:30:00Z",
            "mode": "live",
        },
        {
            "feed_name": "food_dive",
            "feed_url": "https://www.fooddive.com/feeds/news",
            "status": "error",
            "item_count": 0,
            "error_message": "timeout",
            "fetched_at": "2026-12-19T21:30:00Z",
            "mode": "live",
        },
    ]
    items = [
        {
            "title": "Walmart cuts prices on pantry staples",
            "summary": "Value push accelerates.",
            "link": "https://www.retaildive.com/news/walmart-value",
            "source": "retail_dive",
            "published_utc": "2026-12-18T10:00:00Z",
        }
    ]
    with patch.dict("os.environ", {"GEMINI_API_KEY": ""}, clear=False):
        digest = analyze_signals.analyze_dataset(
            items=items,
            config=config,
            feed_health=feed_health,
            as_of=as_of,
            mode="gemini",
        )

    assert (
        digest["synthesis_note"]
        == "Synthesis: Deterministic rules (optional GEMINI_API_KEY not configured)"
    )

    html_out = build_digest.render_html(digest)
    md_out = build_digest.render_markdown(digest)

    # 1. Clickable feed-health toggle + panel with URL, status, item count, friendly UTC, Esc handler
    assert "1 of 2 feeds working" in html_out
    assert 'id="feed-health-toggle"' in html_out
    assert 'id="feed-health-panel"' in html_out
    assert "https://www.retaildive.com/feeds/news/" in html_out
    assert "Dec 19, 2026, 21:30 UTC" in html_out
    assert ">OK<" in html_out
    assert ">Failed<" in html_out
    assert "Escape" in html_out

    # 2. Clearer KPI & synthesis wording
    assert "Current Weekly Signals (7d)" in md_out
    assert "+1 vs Prior week (0)" in md_out
    assert "Synthesis: Deterministic rules (optional GEMINI_API_KEY not configured)" in md_out
    assert "Gemini was not used for this run." in html_out

    # 3. Retailers with no mentions are listed as tracked, not silently dropped
    assert "Tracked but not named this week:" in html_out
    assert "Dollar General" in html_out
    assert "https://cdn." not in html_out.lower()
    assert "publix" not in html_out.lower()


def _digest(items: list[dict], as_of: datetime, **config) -> dict:
    base = {"keyword_buckets": {"pricing": ["price"], "promo": ["coupon"]}, "retailer_entities": {}}
    return analyze_signals.analyze_dataset(items=items, config={**base, **config}, as_of=as_of)


def _item(n: int, title: str, published: str) -> dict:
    return {
        "title": title,
        "summary": "",
        "link": f"https://example.com/{n}",
        "source": "retail_dive",
        "published_utc": published,
    }


def test_dashboard_shows_prior_week_and_spike() -> None:
    as_of = datetime(2026, 12, 19, tzinfo=timezone.utc)
    items = [_item(i, f"Price move {i}", "2026-12-18T10:00:00Z") for i in range(4)]
    items.append(_item(9, "Price move earlier", "2026-12-08T10:00:00Z"))
    html_out = build_digest.render_html(_digest(items, as_of))
    assert "Was 1 last week" in html_out
    assert html_out.count(">Spike<") == 1
    assert "4 stories this week, up 3 from 1 last week." in html_out
    # Prior-week stories are listed but never placed on this week's shelf
    assert html_out.count('class="story"') == 5
    assert html_out.count("data-tip=") == 4


def test_dashboard_has_embedded_tab_icon() -> None:
    html_out = build_digest.render_html(_digest([], datetime(2026, 12, 19, tzinfo=timezone.utc)))
    match = re.search(r'<link rel="icon" type="image/svg\+xml" href="data:image/svg\+xml,([^"]+)">', html_out)
    assert match, "icon must be embedded so the page stays a single file"
    # A malformed SVG or an unescaped '#' silently shows no icon
    assert "#" not in match.group(1)
    assert ElementTree.fromstring(unquote(match.group(1))).tag.endswith("svg")


def test_dashboard_dark_mode_toggle() -> None:
    html_out = build_digest.render_html(_digest([], datetime(2026, 12, 19, tzinfo=timezone.utc)))
    # Button sits just before the feed status text
    assert html_out.index('id="mode-toggle"') < html_out.index(", updated Dec 19, 2026")
    assert ":root[data-mode=dark]" in html_out
    # Saved choice is applied before the styles paint, so the page does not flash light
    assert html_out.index("localStorage.getItem('market-pulse-mode')") < html_out.index("<style>")


def test_dashboard_handles_empty_and_undated_data() -> None:
    as_of = datetime(2026, 12, 19, tzinfo=timezone.utc)
    empty = build_digest.render_html(_digest([], as_of))
    assert "No stories in the last 7 days." in empty
    assert "No stories to rank yet." in empty

    undated = build_digest.render_html(_digest([_item(1, "Price move", "")], as_of))
    assert "Undated" in undated


def test_dashboard_escapes_and_tolerates_unknown_tone() -> None:
    as_of = datetime(2026, 12, 19, tzinfo=timezone.utc)
    digest = _digest([_item(1, '<script>x</script> "price"', "2026-12-18T10:00:00Z")], as_of)
    # Gemini may return a tone outside the known set
    digest["executive_brief"][0]["sentiment"] = 'mixed" onload="x'
    html_out = build_digest.render_html(digest)
    assert "<script>x" not in html_out
    assert "onload=" not in html_out
