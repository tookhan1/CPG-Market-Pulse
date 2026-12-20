"""Offline tests for resilient ingestion, deduplication, signal intelligence, verification, and outputs."""

import csv
from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys
from unittest.mock import MagicMock, patch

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

    # Verify dark-slate self-contained dashboard with inline SVGs and interactive JS
    assert "<svg" in html_text
    assert "OFFLINE FIXTURE" in html_text
    assert "Bucket Volume (Current 7d vs Prior 7d)" in html_text
    assert "Retailer Mentions Leaderboard" in html_text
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
