"""Offline tests for feed ingestion, deduplication, keyword tagging, and digest output."""

from datetime import datetime, timezone
from pathlib import Path
import sqlite3
import subprocess
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR / "src"))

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
    assert _count_rows(db_path) == 3


def test_sqlite_duplicate_blocking(tmp_path: Path) -> None:
    db_path = tmp_path / "market_pulse.db"
    first = _run_fetch_offline(db_path)
    second = _run_fetch_offline(db_path)

    assert "inserted: 3" in first.stdout
    assert "fetched: 3" in second.stdout
    assert "inserted: 0" in second.stdout
    assert "skipped_duplicates: 3" in second.stdout
    assert _count_rows(db_path) == 3


def test_keyword_tagging() -> None:
    config = fetch_feeds.load_config(ROOT_DIR / "configs" / "feeds.json")
    buckets = config["keyword_buckets"]

    tags_1 = build_digest.tag_item(
        "Major Grocer Expands Private Label Line",
        "Store brand snacks gain share amid list price inflation.",
        buckets,
    )
    assert "private_label" in tags_1
    assert "pricing" in tags_1

    tags_2 = build_digest.tag_item(
        "Beverage Maker Increases Promo Frequency",
        "Targeted discount and coupon campaigns lift consumer demand and freight remains tight.",
        buckets,
    )
    assert "promo" in tags_2
    assert "consumer_demand" in tags_2
    assert "supply_chain" in tags_2


def test_build_digest_outputs(tmp_path: Path) -> None:
    db_path = tmp_path / "market_pulse.db"
    out_dir = tmp_path / "outputs"
    _run_fetch_offline(db_path)

    as_of = datetime(2026, 12, 19, 16, 0, 0, tzinfo=timezone.utc)
    md_path, html_path = build_digest.write_digest(
        config_path=ROOT_DIR / "configs" / "feeds.json",
        db_path=db_path,
        out_dir=out_dir,
        as_of=as_of,
    )

    assert md_path.exists()
    assert html_path.exists()

    md_text = md_path.read_text(encoding="utf-8")
    html_text = html_path.read_text(encoding="utf-8")

    assert len(md_text.strip()) > 0
    assert len(html_text.strip()) > 0
    assert "## 7-Day Volume Comparison" in md_text
    assert "| Total Signals | 3 | 0 | +3 |" in md_text
    assert "Keyword Bucket Signals" in html_text
    assert "private_label" in html_text
