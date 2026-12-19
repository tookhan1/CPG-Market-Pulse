"""Fetch RSS/Atom feeds with resilient error isolation, canonical dedup, and SQLite storage."""

import argparse
import calendar
from datetime import datetime, timedelta, timezone
import hashlib
import html
import json
from pathlib import Path
import re
import sqlite3
import sys
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import feedparser
import requests

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT_DIR / "configs" / "feeds.json"
DEFAULT_DB = ROOT_DIR / "data" / "market_pulse.db"
DEFAULT_TIMEOUT = 15
DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (compatible; CPGMarketPulse/2.0; +https://github.com/public-rss-reader)"
)
TRACKING_PARAMS = {"fbclid", "gclid", "mc_cid", "mc_eid", "ref", "ref_src", "igshid"}
HTML_TAG_RE = re.compile(r"<[^>]+>")
NON_ALNUM_RE = re.compile(r"[^a-z0-9\s]+")
WHITESPACE_RE = re.compile(r"\s+")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def clean_text(raw: str) -> str:
    """Strip HTML markup and normalize whitespace."""
    if not raw:
        return ""
    text = HTML_TAG_RE.sub(" ", raw)
    text = html.unescape(text)
    return WHITESPACE_RE.sub(" ", text).strip()


def canonicalize_url(url: str) -> str:
    """Normalize URL by stripping utm_* tracking params, fragments, and trailing slashes."""
    raw = (url or "").strip()
    if not raw:
        return ""
    parts = urlsplit(raw)
    scheme = (parts.scheme or "https").lower()
    netloc = parts.netloc.lower()
    path = parts.path or "/"
    if len(path) > 1:
        path = path.rstrip("/")

    kept_params = []
    for key, val in parse_qsl(parts.query, keep_blank_values=False):
        low = key.lower()
        if low.startswith("utm_") or low in TRACKING_PARAMS:
            continue
        kept_params.append((key, val))
    kept_params.sort()
    query = urlencode(kept_params, doseq=True)
    return urlunsplit((scheme, netloc, path, query, ""))


def normalize_title(title: str) -> str:
    """Lowercase title and remove punctuation for syndicated duplicate matching."""
    cleaned = clean_text(title).lower()
    cleaned = NON_ALNUM_RE.sub(" ", cleaned)
    return WHITESPACE_RE.sub(" ", cleaned).strip()


def title_fingerprint(title: str) -> str:
    """Return deterministic SHA-256 fingerprint for a normalized headline."""
    norm = normalize_title(title)
    if not norm:
        return ""
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()[:24]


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
            summary TEXT NOT NULL,
            title_fingerprint TEXT NOT NULL DEFAULT '',
            raw_url TEXT NOT NULL DEFAULT '',
            fetched_at TEXT NOT NULL DEFAULT ''
        )
        """
    )

    # Graceful migration for existing v1 databases
    existing_cols = {
        row[1] for row in conn.execute("PRAGMA table_info(items)").fetchall()
    }
    if "title_fingerprint" not in existing_cols:
        conn.execute("ALTER TABLE items ADD COLUMN title_fingerprint TEXT NOT NULL DEFAULT ''")
    if "raw_url" not in existing_cols:
        conn.execute("ALTER TABLE items ADD COLUMN raw_url TEXT NOT NULL DEFAULT ''")
    if "fetched_at" not in existing_cols:
        conn.execute("ALTER TABLE items ADD COLUMN fetched_at TEXT NOT NULL DEFAULT ''")

    # Backfill fingerprints for legacy rows if blank
    legacy_rows = conn.execute(
        "SELECT link, title FROM items WHERE title_fingerprint = ''"
    ).fetchall()
    for link, title in legacy_rows:
        fp = title_fingerprint(title)
        if fp:
            conn.execute(
                "UPDATE items SET title_fingerprint = ? WHERE link = ?",
                (fp, link),
            )

    # Index for fast syndicated duplicate lookup (non-unique if legacy duplicates exist)
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_items_title_fp ON items (title_fingerprint)"
    )

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS feed_health (
            feed_name TEXT PRIMARY KEY,
            feed_url TEXT NOT NULL,
            status TEXT NOT NULL,
            item_count INTEGER NOT NULL DEFAULT 0,
            error_message TEXT NOT NULL DEFAULT '',
            fetched_at TEXT NOT NULL,
            mode TEXT NOT NULL DEFAULT 'live'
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


def normalize_entry(entry: dict, source: str, fetched_at: str = "") -> dict | None:
    raw_link = (entry.get("link") or "").strip()
    link = canonicalize_url(raw_link)
    if not link:
        return None
    title = clean_text(entry.get("title") or "")
    if not title:
        return None
    summary = clean_text(entry.get("summary") or entry.get("description") or "")
    return {
        "link": link,
        "raw_url": raw_link,
        "title": title,
        "title_fingerprint": title_fingerprint(title),
        "published_utc": _to_utc_iso(entry),
        "source": source,
        "summary": summary,
        "fetched_at": fetched_at or utc_now_iso(),
    }


def load_config(config_path: Path) -> dict:
    with config_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def fetch_feed_url(url: str, timeout: int = DEFAULT_TIMEOUT) -> feedparser.FeedParserDict:
    """Fetch raw feed bytes via requests with timeout and UA header, then parse."""
    resp = requests.get(
        url,
        timeout=timeout,
        headers={
            "User-Agent": DEFAULT_USER_AGENT,
            "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.8",
        },
    )
    resp.raise_for_status()
    return feedparser.parse(resp.content)


def fetch_items(
    config: dict,
    offline: bool = False,
    timeout: int = DEFAULT_TIMEOUT,
) -> tuple[list[dict], list[dict]]:
    """Return (normalized_items, feed_health_records)."""
    items: list[dict] = []
    health: list[dict] = []
    now_iso = utc_now_iso()

    if offline:
        fallback = config.get("fallback_feed", "tests/fixtures/sample_feed.xml")
        fallback_path = Path(fallback)
        if not fallback_path.is_absolute():
            fallback_path = ROOT_DIR / fallback_path
        source = fallback_path.stem
        try:
            parsed = feedparser.parse(str(fallback_path))
            feed_items = []
            for entry in parsed.entries:
                norm = normalize_entry(entry, source, fetched_at=now_iso)
                if norm:
                    feed_items.append(norm)
            items.extend(feed_items)
            health.append(
                {
                    "feed_name": source,
                    "feed_url": str(fallback),
                    "status": "ok",
                    "item_count": len(feed_items),
                    "error_message": "",
                    "fetched_at": now_iso,
                    "mode": "offline",
                }
            )
        except Exception as exc:
            health.append(
                {
                    "feed_name": source,
                    "feed_url": str(fallback),
                    "status": "error",
                    "item_count": 0,
                    "error_message": str(exc)[:300],
                    "fetched_at": now_iso,
                    "mode": "offline",
                }
            )
        return items, health

    for feed in config.get("feeds", []):
        url = (feed.get("url") or "").strip()
        source = (feed.get("name") or url).strip()
        if not url:
            continue
        try:
            parsed = fetch_feed_url(url, timeout=timeout)
            if getattr(parsed, "bozo", False) and not parsed.entries:
                raise ValueError(f"Parse error: {parsed.bozo_exception}")
            feed_items = []
            for entry in parsed.entries:
                norm = normalize_entry(entry, source, fetched_at=now_iso)
                if norm:
                    feed_items.append(norm)
            items.extend(feed_items)
            health.append(
                {
                    "feed_name": source,
                    "feed_url": url,
                    "status": "ok",
                    "item_count": len(feed_items),
                    "error_message": "",
                    "fetched_at": now_iso,
                    "mode": "live",
                }
            )
        except Exception as exc:
            print(f"Warning: failed to fetch {source} ({url}): {exc}", file=sys.stderr)
            health.append(
                {
                    "feed_name": source,
                    "feed_url": url,
                    "status": "error",
                    "item_count": 0,
                    "error_message": str(exc)[:300],
                    "fetched_at": now_iso,
                    "mode": "live",
                }
            )
    return items, health


def store_items(conn: sqlite3.Connection, items: list[dict]) -> tuple[int, int]:
    """Insert items while blocking both canonical URL and title-fingerprint duplicates."""
    existing_links = {
        row[0] for row in conn.execute("SELECT link FROM items").fetchall()
    }
    existing_fps = {
        row[0]
        for row in conn.execute(
            "SELECT title_fingerprint FROM items WHERE title_fingerprint != ''"
        ).fetchall()
    }

    inserted = 0
    skipped = 0
    for item in items:
        link = item["link"]
        fp = item.get("title_fingerprint") or title_fingerprint(item["title"])

        if link in existing_links or (fp and fp in existing_fps):
            skipped += 1
            continue

        cursor = conn.execute(
            """
            INSERT OR IGNORE INTO items (
                link, title, published_utc, source, summary, title_fingerprint, raw_url, fetched_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                link,
                item["title"],
                item["published_utc"],
                item["source"],
                item["summary"],
                fp,
                item.get("raw_url", link),
                item.get("fetched_at", utc_now_iso()),
            ),
        )
        if cursor.rowcount == 1:
            inserted += 1
            existing_links.add(link)
            if fp:
                existing_fps.add(fp)
        else:
            skipped += 1

    conn.commit()
    return inserted, skipped


def record_feed_health(conn: sqlite3.Connection, health_records: list[dict], replace_mode: bool = True) -> None:
    if replace_mode and health_records:
        modes = {r["mode"] for r in health_records}
        for mode in modes:
            conn.execute("DELETE FROM feed_health WHERE mode = ?", (mode,))
    for rec in health_records:
        conn.execute(
            """
            INSERT INTO feed_health (feed_name, feed_url, status, item_count, error_message, fetched_at, mode)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(feed_name) DO UPDATE SET
                feed_url = excluded.feed_url,
                status = excluded.status,
                item_count = excluded.item_count,
                error_message = excluded.error_message,
                fetched_at = excluded.fetched_at,
                mode = excluded.mode
            """,
            (
                rec["feed_name"],
                rec["feed_url"],
                rec["status"],
                rec["item_count"],
                rec["error_message"],
                rec["fetched_at"],
                rec["mode"],
            ),
        )
    conn.commit()


def import_snapshot(conn: sqlite3.Connection, snapshot_path: Path) -> int:
    """Restore previously archived items from a lightweight JSON snapshot."""
    if not snapshot_path.exists():
        return 0
    try:
        data = json.loads(snapshot_path.read_text(encoding="utf-8"))
    except Exception as exc:
        print(f"Warning: could not read snapshot {snapshot_path}: {exc}", file=sys.stderr)
        return 0
    snapshot_items = data.get("items", []) if isinstance(data, dict) else []
    normalized = []
    for raw in snapshot_items:
        link = canonicalize_url(raw.get("link", ""))
        title = clean_text(raw.get("title", ""))
        if not link or not title:
            continue
        normalized.append(
            {
                "link": link,
                "raw_url": raw.get("raw_url", link),
                "title": title,
                "title_fingerprint": raw.get("title_fingerprint") or title_fingerprint(title),
                "published_utc": raw.get("published_utc", ""),
                "source": raw.get("source", "archive"),
                "summary": clean_text(raw.get("summary", "")),
                "fetched_at": raw.get("fetched_at", ""),
            }
        )
    inserted, _ = store_items(conn, normalized)
    return inserted


def export_snapshot(conn: sqlite3.Connection, snapshot_path: Path, max_days: int = 90, max_items: int = 1000) -> int:
    """Persist rolling window of deduplicated items as JSON for CI cache continuity."""
    cutoff = (datetime.now(timezone.utc) - timedelta(days=max_days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = conn.execute(
        """
        SELECT link, raw_url, title, title_fingerprint, published_utc, source, summary, fetched_at
        FROM items
        WHERE published_utc = '' OR published_utc >= ?
        ORDER BY published_utc DESC, title ASC
        LIMIT ?
        """,
        (cutoff, max_items),
    ).fetchall()
    payload = {
        "updated_at": utc_now_iso(),
        "item_count": len(rows),
        "items": [
            {
                "link": r[0],
                "raw_url": r[1],
                "title": r[2],
                "title_fingerprint": r[3],
                "published_utc": r[4],
                "source": r[5],
                "summary": r[6],
                "fetched_at": r[7],
            }
            for r in rows
        ],
    }
    snapshot_path.parent.mkdir(parents=True, exist_ok=True)
    snapshot_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return len(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description="Fetch RSS/Atom feeds into SQLite.")
    parser.add_argument("--offline", action="store_true", help="Load local fallback RSS fixture.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="Path to feeds.json.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to SQLite database.")
    parser.add_argument("--timeout", type=int, default=DEFAULT_TIMEOUT, help="HTTP timeout in seconds.")
    parser.add_argument(
        "--snapshot",
        type=Path,
        default=None,
        help="Optional JSON snapshot path to restore before ingest and save after.",
    )
    args = parser.parse_args()

    config = load_config(args.config)
    conn = init_db(args.db)
    try:
        restored = import_snapshot(conn, args.snapshot) if args.snapshot else 0
        items, health = fetch_items(config, offline=args.offline, timeout=args.timeout)
        inserted, skipped_duplicates = store_items(conn, items)
        record_feed_health(conn, health)
        archived = export_snapshot(conn, args.snapshot) if args.snapshot else 0
    finally:
        conn.close()

    ok_count = sum(1 for h in health if h["status"] == "ok")
    total_feeds = len(health)
    if args.snapshot:
        print(f"snapshot_restored: {restored}")
        print(f"snapshot_saved: {archived}")
    print(f"feeds_ok: {ok_count}/{total_feeds}")
    for h in health:
        detail = f" ({h['error_message']})" if h["error_message"] else ""
        print(f"feed[{h['feed_name']}]: {h['status']} items={h['item_count']}{detail}")
    print(f"fetched: {len(items)}")
    print(f"inserted: {inserted}")
    print(f"skipped_duplicates: {skipped_duplicates}")


if __name__ == "__main__":
    main()
