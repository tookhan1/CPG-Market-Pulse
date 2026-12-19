"""Fetch RSS/Atom feeds and store deduplicated items in SQLite."""

import argparse
import calendar
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import sys

import feedparser

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT_DIR / "configs" / "feeds.json"
DEFAULT_DB = ROOT_DIR / "data" / "market_pulse.db"


def init_db(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS items (
            link TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            published_utc TEXT NOT NULL,
            source TEXT NOT NULL,
            summary TEXT NOT NULL
        )
        """
    )
    conn.commit()
    return conn


def _to_utc_iso(entry: dict) -> str:
    parsed = entry.get("published_parsed") or entry.get("updated_parsed")
    if parsed:
        ts = calendar.timegm(parsed)
        return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    return ""


def normalize_entry(entry: dict, source: str) -> dict | None:
    link = (entry.get("link") or "").strip()
    if not link:
        return None
    return {
        "link": link,
        "title": (entry.get("title") or "").strip(),
        "published_utc": _to_utc_iso(entry),
        "source": source,
        "summary": (entry.get("summary") or entry.get("description") or "").strip(),
    }


def load_config(config_path: Path) -> dict:
    with config_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def fetch_items(config: dict, offline: bool = False) -> list[dict]:
    items: list[dict] = []
    if offline:
        fallback = config.get("fallback_feed", "tests/fixtures/sample_feed.xml")
        fallback_path = Path(fallback)
        if not fallback_path.is_absolute():
            fallback_path = ROOT_DIR / fallback_path
        parsed = feedparser.parse(str(fallback_path))
        source = fallback_path.stem
        for entry in parsed.entries:
            norm = normalize_entry(entry, source)
            if norm:
                items.append(norm)
        return items

    for feed in config.get("feeds", []):
        url = feed.get("url", "").strip()
        source = (feed.get("name") or url).strip()
        if not url:
            continue
        parsed = feedparser.parse(url)
        if getattr(parsed, "bozo", False) and not parsed.entries:
            print(f"Warning: failed to parse {source}: {parsed.bozo_exception}", file=sys.stderr)
            continue
        for entry in parsed.entries:
            norm = normalize_entry(entry, source)
            if norm:
                items.append(norm)
    return items


def store_items(conn: sqlite3.Connection, items: list[dict]) -> tuple[int, int]:
    inserted = 0
    skipped = 0
    for item in items:
        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO items (link, title, published_utc, source, summary)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                item["link"],
                item["title"],
                item["published_utc"],
                item["source"],
                item["summary"],
            ),
        )
        if cursor.rowcount == 1:
            inserted += 1
        else:
            skipped += 1
    conn.commit()
    return inserted, skipped


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch RSS/Atom feeds into SQLite.")
    parser.add_argument("--offline", action="store_true", help="Load local fallback RSS fixture.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="Path to feeds.json.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to SQLite database.")
    args = parser.parse_args()

    config = load_config(args.config)
    items = fetch_items(config, offline=args.offline)
    conn = init_db(args.db)
    try:
        inserted, skipped_duplicates = store_items(conn, items)
    finally:
        conn.close()

    print(f"fetched: {len(items)}")
    print(f"inserted: {inserted}")
    print(f"skipped_duplicates: {skipped_duplicates}")


if __name__ == "__main__":
    main()
