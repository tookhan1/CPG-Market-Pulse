"""Build Markdown and HTML executive digests from data/market_pulse.db."""

import argparse
from datetime import datetime, timedelta, timezone
import html
import json
from pathlib import Path
import sqlite3

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG = ROOT_DIR / "configs" / "feeds.json"
DEFAULT_DB = ROOT_DIR / "data" / "market_pulse.db"
DEFAULT_OUT_DIR = ROOT_DIR / "outputs"


def load_config(config_path: Path) -> dict:
    with config_path.open("r", encoding="utf-8") as f:
        return json.load(f)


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


def tag_item(title: str, summary: str, keyword_buckets: dict[str, list[str]]) -> list[str]:
    text = f"{title} {summary}".lower()
    tags: list[str] = []
    for bucket, keywords in keyword_buckets.items():
        if any(kw.lower() in text for kw in keywords):
            tags.append(bucket)
    return sorted(tags)


def load_items(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """
            SELECT link, title, published_utc, source, summary
            FROM items
            ORDER BY published_utc DESC, title ASC
            """
        ).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def build_summary(
    items: list[dict],
    keyword_buckets: dict[str, list[str]],
    as_of: datetime | None = None,
) -> dict:
    now = (as_of or datetime.now(timezone.utc)).astimezone(timezone.utc)
    cur_start = now - timedelta(days=7)
    prior_start = now - timedelta(days=14)

    bucket_names = list(keyword_buckets.keys())
    bucket_cur = {b: 0 for b in bucket_names}
    bucket_prior = {b: 0 for b in bucket_names}
    cur_total = 0
    prior_total = 0

    tagged_items: list[dict] = []
    for item in items:
        tags = tag_item(item["title"], item["summary"], keyword_buckets)
        dt = parse_utc(item["published_utc"])
        window = "older"
        if dt is not None:
            if cur_start <= dt <= now:
                window = "current_7d"
                cur_total += 1
                for t in tags:
                    bucket_cur[t] += 1
            elif prior_start <= dt < cur_start:
                window = "prior_7d"
                prior_total += 1
                for t in tags:
                    bucket_prior[t] += 1
        tagged_items.append({**item, "tags": tags, "window": window})

    buckets = [
        {
            "name": b,
            "current_7d": bucket_cur[b],
            "prior_7d": bucket_prior[b],
            "delta": bucket_cur[b] - bucket_prior[b],
        }
        for b in bucket_names
    ]

    return {
        "as_of": now.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "total_items": len(tagged_items),
        "current_7d": cur_total,
        "prior_7d": prior_total,
        "delta": cur_total - prior_total,
        "buckets": buckets,
        "items": tagged_items,
    }


def _fmt_delta(delta: int) -> str:
    if delta > 0:
        return f"+{delta}"
    return str(delta)


def render_markdown(digest: dict) -> str:
    lines = [
        "# CPG Market Pulse — Daily Executive Digest",
        "",
        f"**As of (UTC):** {digest['as_of']}",
        "",
        "## 7-Day Volume Comparison",
        "",
        "| Metric | Current 7d | Prior 7d | Delta |",
        "| :--- | ---: | ---: | ---: |",
        f"| Total Signals | {digest['current_7d']} | {digest['prior_7d']} | {_fmt_delta(digest['delta'])} |",
        "",
        "## Keyword Bucket Signals",
        "",
        "| Bucket | Current 7d | Prior 7d | Delta |",
        "| :--- | ---: | ---: | ---: |",
    ]
    for b in digest["buckets"]:
        lines.append(
            f"| {b['name']} | {b['current_7d']} | {b['prior_7d']} | {_fmt_delta(b['delta'])} |"
        )

    lines.extend(["", f"## Signal Feed ({digest['total_items']} stored)", ""])
    if not digest["items"]:
        lines.append("_No items found in database._")
    else:
        for item in digest["items"]:
            tag_str = ", ".join(item["tags"]) if item["tags"] else "untagged"
            date_str = item["published_utc"][:10] if item["published_utc"] else "n/a"
            lines.append(f"- **[{item['title']}]({item['link']})** ({date_str}, `{item['source']}`)")
            lines.append(f"  - Tags: `{tag_str}` | Window: `{item['window']}`")
            if item["summary"]:
                lines.append(f"  - {item['summary']}")
    lines.append("")
    return "\n".join(lines)


def render_html(digest: dict) -> str:
    bucket_rows = "\n".join(
        f"""
        <tr>
          <td>{html.escape(b['name'])}</td>
          <td class="num">{b['current_7d']}</td>
          <td class="num">{b['prior_7d']}</td>
          <td class="num">{html.escape(_fmt_delta(b['delta']))}</td>
        </tr>"""
        for b in digest["buckets"]
    )

    if digest["items"]:
        item_cards = "\n".join(
            f"""
        <article class="card">
          <h3><a href="{html.escape(item['link'])}" target="_blank" rel="noopener">{html.escape(item['title'])}</a></h3>
          <p class="meta">{html.escape(item['published_utc'][:10] if item['published_utc'] else 'n/a')} &middot; {html.escape(item['source'])} &middot; {html.escape(item['window'])}</p>
          <p class="tags">{' '.join(f'<span class="tag">{html.escape(t)}</span>' for t in (item['tags'] or ['untagged']))}</p>
          <p class="summary">{html.escape(item['summary'])}</p>
        </article>"""
            for item in digest["items"]
        )
    else:
        item_cards = "<p><em>No items found in database.</em></p>"

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>CPG Market Pulse — Daily Executive Digest</title>
  <style>
    body {{ font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif; color: #1f2937; background: #f8fafc; margin: 0; padding: 24px; line-height: 1.5; }}
    .wrap {{ max-width: 900px; margin: 0 auto; }}
    header {{ margin-bottom: 20px; }}
    h1 {{ font-size: 1.6rem; margin: 0 0 4px; color: #0f172a; }}
    h2 {{ font-size: 1.15rem; margin: 24px 0 10px; color: #0f172a; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; }}
    .as-of {{ color: #64748b; font-size: 0.9rem; margin: 0; }}
    .kpis {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 12px; margin: 16px 0; }}
    .kpi {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 12px 14px; }}
    .kpi .label {{ font-size: 0.78rem; color: #64748b; text-transform: uppercase; letter-spacing: 0.04em; }}
    .kpi .val {{ font-size: 1.5rem; font-weight: 600; color: #0f172a; margin-top: 4px; }}
    table {{ width: 100%; border-collapse: collapse; background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; overflow: hidden; }}
    th, td {{ padding: 8px 12px; border-bottom: 1px solid #e2e8f0; text-align: left; font-size: 0.92rem; }}
    th {{ background: #f1f5f9; font-weight: 600; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .card {{ background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px; padding: 14px 16px; margin-bottom: 12px; }}
    .card h3 {{ margin: 0 0 4px; font-size: 1.02rem; }}
    .card a {{ color: #1d4ed8; text-decoration: none; }}
    .card a:hover {{ text-decoration: underline; }}
    .meta {{ margin: 0 0 8px; font-size: 0.82rem; color: #64748b; }}
    .tags {{ margin: 0 0 8px; }}
    .tag {{ display: inline-block; background: #e0f2fe; color: #0369a1; font-size: 0.75rem; padding: 2px 8px; border-radius: 999px; margin-right: 4px; }}
    .summary {{ margin: 0; font-size: 0.92rem; color: #334155; }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <h1>CPG Market Pulse &mdash; Daily Executive Digest</h1>
      <p class="as-of">As of (UTC): {html.escape(digest['as_of'])}</p>
    </header>
    <section class="kpis">
      <div class="kpi"><div class="label">Current 7d</div><div class="val">{digest['current_7d']}</div></div>
      <div class="kpi"><div class="label">Prior 7d</div><div class="val">{digest['prior_7d']}</div></div>
      <div class="kpi"><div class="label">Delta</div><div class="val">{html.escape(_fmt_delta(digest['delta']))}</div></div>
      <div class="kpi"><div class="label">Total Stored</div><div class="val">{digest['total_items']}</div></div>
    </section>
    <h2>Keyword Bucket Signals</h2>
    <table>
      <thead>
        <tr><th>Bucket</th><th class="num">Current 7d</th><th class="num">Prior 7d</th><th class="num">Delta</th></tr>
      </thead>
      <tbody>{bucket_rows}
      </tbody>
    </table>
    <h2>Signal Feed</h2>
    {item_cards}
  </div>
</body>
</html>
"""


def write_digest(
    config_path: Path = DEFAULT_CONFIG,
    db_path: Path = DEFAULT_DB,
    out_dir: Path = DEFAULT_OUT_DIR,
    as_of: datetime | None = None,
) -> tuple[Path, Path]:
    config = load_config(config_path)
    items = load_items(db_path)
    digest = build_summary(items, config.get("keyword_buckets", {}), as_of=as_of)

    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "daily_pulse.md"
    html_path = out_dir / "daily_pulse.html"
    md_path.write_text(render_markdown(digest), encoding="utf-8")
    html_path.write_text(render_html(digest), encoding="utf-8")
    return md_path, html_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate daily CPG Market Pulse digests.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="Path to feeds.json.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to SQLite database.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory.")
    parser.add_argument("--as-of", type=str, default="", help="Optional ISO-8601 UTC timestamp.")
    args = parser.parse_args()

    as_of = parse_utc(args.as_of) if args.as_of else None
    md_path, html_path = write_digest(
        config_path=args.config,
        db_path=args.db,
        out_dir=args.out_dir,
        as_of=as_of,
    )
    print(f"wrote: {md_path}")
    print(f"wrote: {html_path}")


if __name__ == "__main__":
    main()
