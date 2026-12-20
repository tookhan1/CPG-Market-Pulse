"""Build dark-slate interactive HTML dashboard, Markdown brief, and CSV export from SQLite."""

import argparse
import csv
from datetime import datetime
import html
import json
from pathlib import Path
import sqlite3
import sys

ROOT_DIR = Path(__file__).resolve().parent.parent
SRC_DIR = Path(__file__).resolve().parent
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from analyze_signals import analyze_dataset, parse_utc, tag_buckets  # noqa: E402

DEFAULT_CONFIG = ROOT_DIR / "configs" / "feeds.json"
DEFAULT_DB = ROOT_DIR / "data" / "market_pulse.db"
DEFAULT_OUT_DIR = ROOT_DIR / "outputs"

# Backwards-compatible alias
tag_item = tag_buckets


def load_config(config_path: Path) -> dict:
    with config_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}


def load_items(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        cols = _table_columns(conn, "items")
        select_cols = ["link", "title", "published_utc", "source", "summary"]
        for opt in ("title_fingerprint", "raw_url", "fetched_at"):
            if opt in cols:
                select_cols.append(opt)
        sql = f"""
            SELECT {', '.join(select_cols)}
            FROM items
            ORDER BY published_utc DESC, title ASC
        """
        rows = conn.execute(sql).fetchall()
    finally:
        conn.close()
    return [dict(r) for r in rows]


def load_feed_health(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        exists = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='feed_health'"
        ).fetchone()
        if not exists:
            return []
        rows = conn.execute(
            """
            SELECT feed_name, feed_url, status, item_count, error_message, fetched_at, mode
            FROM feed_health
            ORDER BY feed_name ASC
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
    """Compatibility helper wrapping analyze_dataset."""
    return analyze_dataset(
        items=items,
        config={"keyword_buckets": keyword_buckets, "retailer_entities": {}},
        as_of=as_of,
    )


def _fmt_delta(delta: int) -> str:
    if delta > 0:
        return f"+{delta}"
    return str(delta)


def _pretty_label(slug: str) -> str:
    return slug.replace("_", " ").title()


def _fmt_human_utc(ts_str: str) -> str:
    """Format an ISO-8601 UTC timestamp cleanly for display headers (e.g. Dec 19, 2026 · 21:35 UTC)."""
    dt = parse_utc(ts_str)
    if dt is None:
        return ts_str
    return f"{dt.strftime('%b')} {dt.day}, {dt.year} · {dt.strftime('%H:%M')} UTC"


def _safe_href(url: str) -> str:
    val = (url or "").strip()
    if val.startswith("https://") or val.startswith("http://"):
        return html.escape(val, quote=True)
    return "#"


def render_bucket_svg(buckets: list[dict]) -> str:
    """Render inline SVG horizontal grouped bar chart: Current 7d vs Prior 7d."""
    if not buckets:
        return '<svg viewBox="0 0 560 120" width="100%" role="img" aria-label="No bucket data"><text x="20" y="60" fill="#94a3b8" font-size="13">No bucket data available</text></svg>'

    width = 560
    label_w = 132
    right_pad = 72
    chart_w = width - label_w - right_pad
    row_h = 44
    top_pad = 36
    bottom_pad = 24
    height = top_pad + len(buckets) * row_h + bottom_pad

    max_val = max([1, *(b["current_7d"] for b in buckets), *(b["prior_7d"] for b in buckets)])

    rows_svg = []
    for idx, b in enumerate(buckets):
        y = top_pad + idx * row_h
        cur_w = max(0, (b["current_7d"] / max_val) * chart_w)
        pri_w = max(0, (b["prior_7d"] / max_val) * chart_w)
        status = b.get("status", "BASELINE")
        status_color = {
            "SPIKE": "#f59e0b",
            "ELEVATED": "#38bdf8",
            "STEADY": "#34d399",
            "BASELINE": "#64748b",
            "NO HITS": "#475569",
        }.get(status, "#64748b")

        rows_svg.append(
            f"""
      <g>
        <text x="{label_w - 10}" y="{y + 15}" text-anchor="end" fill="#e2e8f0" font-size="12" font-weight="500">{html.escape(_pretty_label(b['name']))}</text>
        <rect x="{label_w}" y="{y + 3}" width="{chart_w}" height="11" rx="3" fill="#1e293b"/>
        <rect x="{label_w}" y="{y + 3}" width="{cur_w:.1f}" height="11" rx="3" fill="#38bdf8"/>
        <text x="{label_w + cur_w + 6:.1f}" y="{y + 12}" fill="#e2e8f0" font-size="10.5" font-weight="600">{b['current_7d']}</text>
        <rect x="{label_w}" y="{y + 18}" width="{chart_w}" height="9" rx="3" fill="#1e293b"/>
        <rect x="{label_w}" y="{y + 18}" width="{pri_w:.1f}" height="9" rx="3" fill="#475569"/>
        <text x="{label_w + pri_w + 6:.1f}" y="{y + 26}" fill="#94a3b8" font-size="10">{b['prior_7d']}</text>
        <text x="{width - 6}" y="{y + 17}" text-anchor="end" fill="{status_color}" font-size="10" font-weight="700" letter-spacing="0.04em">{html.escape(status)}</text>
      </g>"""
        )

    grid_lines = []
    for tick in (0, 0.5, 1.0):
        gx = label_w + chart_w * tick
        gval = int(round(max_val * tick))
        grid_lines.append(
            f'<line x1="{gx:.1f}" y1="{top_pad - 6}" x2="{gx:.1f}" y2="{height - bottom_pad}" stroke="#1e293b" stroke-dasharray="3 3"/>'
            f'<text x="{gx:.1f}" y="{height - 7}" text-anchor="middle" fill="#64748b" font-size="10">{gval}</text>'
        )

    return f"""<svg class="chart-svg" viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="Theme Bucket Volume: Current 7d vs Prior 7d">
      <g transform="translate({label_w}, 12)">
        <rect x="0" y="0" width="12" height="8" rx="2" fill="#38bdf8"/>
        <text x="17" y="8" fill="#cbd5e1" font-size="11">Current 7d</text>
        <rect x="92" y="0" width="12" height="8" rx="2" fill="#475569"/>
        <text x="109" y="8" fill="#94a3b8" font-size="11">Prior 7d</text>
      </g>
      {''.join(grid_lines)}
      {''.join(rows_svg)}
    </svg>"""


def render_retailer_svg(retailers: list[dict]) -> str:
    """Render inline SVG horizontal leaderboard bar chart for retailer mentions."""
    if not retailers:
        return '<svg viewBox="0 0 560 120" width="100%" role="img" aria-label="No retailer data"><text x="20" y="60" fill="#94a3b8" font-size="13">No retailer entities configured</text></svg>'

    width = 560
    label_w = 132
    right_pad = 64
    chart_w = width - label_w - right_pad
    row_h = 36
    top_pad = 36
    bottom_pad = 24
    height = top_pad + len(retailers) * row_h + bottom_pad

    max_val = max([1, *(r["mentions"] for r in retailers)])

    rows_svg = []
    for idx, r in enumerate(retailers):
        y = top_pad + idx * row_h
        bar_w = max(0, (r["mentions"] / max_val) * chart_w)
        fill = "#10b981" if idx == 0 and r["mentions"] > 0 else "#2dd4bf"
        if r["mentions"] == 0:
            fill = "#334155"
        rows_svg.append(
            f"""
      <g>
        <text x="{label_w - 10}" y="{y + 15}" text-anchor="end" fill="#e2e8f0" font-size="12" font-weight="500">{html.escape(r['name'])}</text>
        <rect x="{label_w}" y="{y + 4}" width="{chart_w}" height="15" rx="4" fill="#1e293b"/>
        <rect x="{label_w}" y="{y + 4}" width="{bar_w:.1f}" height="15" rx="4" fill="{fill}"/>
        <text x="{width - 6}" y="{y + 16}" text-anchor="end" fill="#e2e8f0" font-size="11.5" font-weight="600">{r['mentions']}</text>
      </g>"""
        )

    return f"""<svg class="chart-svg" viewBox="0 0 {width} {height}" width="100%" role="img" aria-label="Retailer Mentions Leaderboard">
      <text x="{label_w}" y="19" fill="#94a3b8" font-size="11">Total mentions across deduplicated archive</text>
      <text x="{width - 6}" y="19" text-anchor="end" fill="#94a3b8" font-size="11">Mentions</text>
      {''.join(rows_svg)}
    </svg>"""


def render_markdown(digest: dict) -> str:
    human_ts = _fmt_human_utc(digest["as_of"])
    is_cold_start = bool(digest.get("is_cold_start"))
    spike_detail = (
        "Cold-start baseline (awaiting prior 7d history)"
        if is_cold_start
        else f"{digest['elevated_buckets']} elevated"
    )
    top_retailer_detail = digest["top_retailer"].get(
        "subtitle", f"{digest['top_retailer']['mentions']} mentions"
    )
    untagged_count = digest.get("untagged_count", 0)
    bucket_hit_total = digest.get("bucket_hit_total", sum(b["current_7d"] for b in digest["buckets"]))

    if digest["feed_health"]:
        health_rows_html = "\n".join(
            f"""
        <tr>
          <td>{html.escape(_pretty_label(h['feed_name']))}</td>
          <td><a class="health-url" href="{_safe_href(h['feed_url'])}" target="_blank" rel="noopener noreferrer">{html.escape(h['feed_url'])}</a></td>
          <td><span class="status {'status-steady' if h['status'] == 'ok' else 'status-error'}">{'OK' if h['status'] == 'ok' else 'ERROR'}</span></td>
          <td class="num">{h['item_count']}</td>
          <td class="num">{html.escape(_fmt_human_utc(h['fetched_at']))}</td>
        </tr>"""
            for h in digest["feed_health"]
        )
        feed_health_panel_body = f"""
      <div style="overflow-x:auto;">
        <table class="health-table">
          <thead>
            <tr>
              <th>Feed</th>
              <th>RSS URL</th>
              <th>Status</th>
              <th class="num">Items</th>
              <th class="num">Last Fetched (UTC)</th>
            </tr>
          </thead>
          <tbody>{health_rows_html}
          </tbody>
        </table>
      </div>"""
    else:
        feed_health_panel_body = '<p class="empty-note">No feed health telemetry recorded for this run.</p>'

    lines = [
        "# CPG Market Pulse — Executive Intelligence Brief",
        "",
        f"**Mode:** `{digest['run_mode']}` | **Feed Health:** `{digest['feeds_ok']}/{digest['feeds_total']} OK` | **Updated:** `{human_ts}`",
        "",
        "## KPI Scorecard",
        "",
        "| Metric | Value | Detail |",
        "| :--- | ---: | :--- |",
        f"| Current Weekly Signals (7d) | {digest['current_7d']} | {_fmt_delta(digest['delta'])} vs Prior week ({digest['prior_7d']}) |",
        f"| Active Spike Buckets | {digest['spike_buckets']} | {spike_detail} |",
        f"| Top Mentioned Retailer | {digest['top_retailer']['name']} | {top_retailer_detail} |",
        f"| Total Deduplicated Archive | {digest['total_items']} | {digest['sentiments']['risk_alert']} risk alerts · {untagged_count} untagged |",
        "",
        "## 7-Day Volume Comparison",
        "",
        "| Metric | Current 7d | Prior 7d | Delta |",
        "| :--- | ---: | ---: | ---: |",
        f"| Total Signals | {digest['current_7d']} | {digest['prior_7d']} | {_fmt_delta(digest['delta'])} |",
        "",
        "## Theme Bucket Signals",
        "",
        "| Bucket | Current 7d | Prior 7d | Delta | SOV % | Status |",
        "| :--- | ---: | ---: | ---: | ---: | :--- |",
    ]
    for b in digest["buckets"]:
        lines.append(
            f"| {b['name']} | {b['current_7d']} | {b['prior_7d']} | {_fmt_delta(b['delta'])} | "
            f"{b['share_of_voice_pct']:.1f}% | `{b['status']}` |"
        )

    lines.extend(
        [
            "",
            f"_Note: Share of Voice % is computed over total Current 7d signals ({digest['current_7d']}). "
            f"Total bucket hits ({bucket_hit_total}) may exceed or fall below 100% because articles can match "
            f"multiple themes (multi-tagging) or zero themes ({untagged_count} untagged general stories in archive)._",
        ]
    )

    lines.extend(
        [
            "",
            "## Retailer Mentions Leaderboard",
            "",
            "| Retailer | Total Mentions | Current 7d |",
            "| :--- | ---: | ---: |",
        ]
    )
    for r in digest["retailers"]:
        lines.append(f"| {r['name']} | {r['mentions']} | {r['current_7d']} |")

    ver = digest["citation_verification"]
    lines.extend(
        [
            "",
            f"## Top 3 Signals to Watch ({ver['verified_count']}/{ver['checked_count']} Citations Verified)",
            "",
            f"_{digest['synthesis_note']}_",
            "",
        ]
    )
    if not digest["executive_brief"]:
        lines.append("_No verified signals available._")
    else:
        for idx, sig in enumerate(digest["executive_brief"], start=1):
            date_str = sig["published_utc"][:10] if sig["published_utc"] else "n/a"
            lines.append(
                f"{idx}. **[{sig['headline']}]({sig['url']})** "
                f"(`{sig['sentiment']}` · `{sig['primary_theme']}` · {date_str})"
            )
            lines.append(f"   - {sig['insight']}")

    if digest["feed_health"]:
        lines.extend(
            [
                "",
                "## Feed Health",
                "",
                "| Feed | Status | Items | Fetched (UTC) |",
                "| :--- | :--- | ---: | :--- |",
            ]
        )
        for h in digest["feed_health"]:
            lines.append(
                f"| `{h['feed_name']}` | `{h['status']}` | {h['item_count']} | {h['fetched_at']} |"
            )

    lines.extend(["", f"## Signal Feed ({digest['total_items']} stored)", ""])
    if not digest["items"]:
        lines.append("_No items found in database._")
    else:
        for item in digest["items"]:
            tag_str = ", ".join(item["tags"]) if item["tags"] else "untagged"
            ret_str = ", ".join(item["retailers"]) if item["retailers"] else "none"
            date_str = item["published_utc"][:10] if item["published_utc"] else "n/a"
            lines.append(
                f"- **[{item['title']}]({item['link']})** ({date_str}, `{item['source']}`)"
            )
            lines.append(
                f"  - Sentiment: `{item['sentiment']}` | Themes: `{tag_str}` | Retailers: `{ret_str}` | Window: `{item['window']}`"
            )
            if item["summary"]:
                lines.append(f"  - {item['summary']}")
    lines.append("")
    return "\n".join(lines)


def write_csv(digest: dict, csv_path: Path) -> Path:
    csv_path.parent.mkdir(parents=True, exist_ok=True)
    fieldnames = [
        "published_utc",
        "source",
        "title",
        "link",
        "window",
        "sentiment",
        "themes",
        "retailers",
        "summary",
    ]
    with csv_path.open("w", encoding="utf-8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for item in digest["items"]:
            writer.writerow(
                {
                    "published_utc": item.get("published_utc", ""),
                    "source": item.get("source", ""),
                    "title": item.get("title", ""),
                    "link": item.get("link", ""),
                    "window": item.get("window", ""),
                    "sentiment": item.get("sentiment", "neutral"),
                    "themes": "|".join(item.get("tags", [])),
                    "retailers": "|".join(item.get("retailers", [])),
                    "summary": item.get("summary", ""),
                }
            )
    return csv_path


def render_html(digest: dict) -> str:
    mode_class = "badge-live" if digest["run_mode"] == "LIVE" else "badge-offline"
    health_ok = digest["feeds_ok"] == digest["feeds_total"] and digest["feeds_total"] > 0
    health_class = "pill-ok" if health_ok else ("pill-warn" if digest["feeds_ok"] > 0 else "pill-err")

    bucket_svg = render_bucket_svg(digest["buckets"])
    retailer_svg = render_retailer_svg(digest["retailers"])

    human_ts = _fmt_human_utc(digest["as_of"])
    is_cold_start = bool(digest.get("is_cold_start"))
    spike_sub = (
        "Cold-start baseline (awaiting prior 7d history)"
        if is_cold_start
        else f"{digest['elevated_buckets']} elevated theme bucket(s)"
    )
    top_retailer_sub = digest["top_retailer"].get(
        "subtitle",
        f"{digest['top_retailer']['mentions']} total mentions ({digest['top_retailer']['current_7d']} in 7d)",
    )
    untagged_count = digest.get("untagged_count", 0)
    bucket_hit_total = digest.get("bucket_hit_total", sum(b["current_7d"] for b in digest["buckets"]))

    if digest["feed_health"]:
        health_rows_html = "\n".join(
            f"""
        <tr>
          <td>{html.escape(_pretty_label(h['feed_name']))}</td>
          <td><a class="health-url" href="{_safe_href(h['feed_url'])}" target="_blank" rel="noopener noreferrer">{html.escape(h['feed_url'])}</a></td>
          <td><span class="status {'status-steady' if h['status'] == 'ok' else 'status-error'}">{'OK' if h['status'] == 'ok' else 'ERROR'}</span></td>
          <td class="num">{h['item_count']}</td>
          <td class="num">{html.escape(_fmt_human_utc(h['fetched_at']))}</td>
        </tr>"""
            for h in digest["feed_health"]
        )
        feed_health_panel_body = f"""
      <div style="overflow-x:auto;">
        <table class="health-table">
          <thead>
            <tr>
              <th>Feed</th>
              <th>RSS URL</th>
              <th>Status</th>
              <th class="num">Items</th>
              <th class="num">Last Fetched (UTC)</th>
            </tr>
          </thead>
          <tbody>{health_rows_html}
          </tbody>
        </table>
      </div>"""
    else:
        feed_health_panel_body = '<p class="empty-note">No feed health telemetry recorded for this run.</p>'

    bucket_rows = "\n".join(
        f"""
        <tr>
          <td>{html.escape(_pretty_label(b['name']))}</td>
          <td class="num">{b['current_7d']}</td>
          <td class="num">{b['prior_7d']}</td>
          <td class="num delta-{('pos' if b['delta'] > 0 else ('neg' if b['delta'] < 0 else 'flat'))}">{html.escape(_fmt_delta(b['delta']))}</td>
          <td class="num">{b['share_of_voice_pct']:.1f}%</td>
          <td><span class="status status-{html.escape(b['status'].lower().replace(' ', '_'))}">{html.escape(b['status'])}</span></td>
        </tr>"""
        for b in digest["buckets"]
    )

    ver = digest["citation_verification"]
    if digest["executive_brief"]:
        brief_cards = "\n".join(
            f"""
        <article class="brief-card">
          <div class="brief-top">
            <span class="brief-rank">0{idx}</span>
            <span class="sentiment sentiment-{html.escape(sig['sentiment'])}">{html.escape(_pretty_label(sig['sentiment']))}</span>
            <span class="chip-theme">{html.escape(_pretty_label(sig['primary_theme']))}</span>
            <span class="brief-date">{html.escape(sig['published_utc'][:10] if sig['published_utc'] else 'n/a')}</span>
          </div>
          <h3><a href="{_safe_href(sig['url'])}" target="_blank" rel="noopener noreferrer">{html.escape(sig['headline'])}</a></h3>
          <p>{html.escape(sig['insight'])}</p>
          <div class="brief-foot">
            <span class="source-label">{html.escape(_pretty_label(sig['source']))}</span>
            <span class="verified-mark">&#10003; Verified Source</span>
          </div>
        </article>"""
            for idx, sig in enumerate(digest["executive_brief"], start=1)
        )
    else:
        brief_cards = '<p class="empty-note">No verified signals available.</p>'

    # Interactive filter pills
    theme_pills = "".join(
        f'<button type="button" class="filter-pill" data-filter-type="theme" data-filter-val="{html.escape(b["name"])}">{html.escape(_pretty_label(b["name"]))}</button>'
        for b in digest["buckets"]
    )
    retailer_pills = "".join(
        f'<button type="button" class="filter-pill pill-retailer" data-filter-type="retailer" data-filter-val="{html.escape(r["name"].lower())}">{html.escape(r["name"])}</button>'
        for r in digest["retailers"]
        if r["mentions"] > 0
    )
    source_pills = "".join(
        f'<button type="button" class="filter-pill pill-source" data-filter-type="source" data-filter-val="{html.escape(s)}">{html.escape(_pretty_label(s))}</button>'
        for s in digest["sources"]
    )

    if digest["items"]:
        feed_cards = []
        for item in digest["items"]:
            themes_attr = ",".join(item["tags"])
            retailers_attr = ",".join(r.lower() for r in item["retailers"])
            search_blob = f"{item['title']} {item['summary']} {item['source']} {' '.join(item['tags'])} {' '.join(item['retailers'])} {item['sentiment']}".lower()

            theme_badges = " ".join(
                f'<span class="tag tag-theme">{html.escape(_pretty_label(t))}</span>'
                for t in item["tags"]
            )
            ret_badges = " ".join(
                f'<span class="tag tag-retailer">{html.escape(r)}</span>'
                for r in item["retailers"]
            )
            date_str = item["published_utc"][:10] if item["published_utc"] else "n/a"
            feed_cards.append(
                f"""
        <article class="signal-card"
          data-themes="{html.escape(themes_attr)}"
          data-retailers="{html.escape(retailers_attr)}"
          data-source="{html.escape(item['source'])}"
          data-sentiment="{html.escape(item['sentiment'])}"
          data-search="{html.escape(search_blob)}">
          <div class="signal-head">
            <span class="sentiment sentiment-{html.escape(item['sentiment'])}">{html.escape(_pretty_label(item['sentiment']))}</span>
            <span class="signal-meta">{html.escape(date_str)} &middot; {html.escape(_pretty_label(item['source']))} &middot; {html.escape(_pretty_label(item['window']))}</span>
          </div>
          <h3><a href="{_safe_href(item['link'])}" target="_blank" rel="noopener noreferrer">{html.escape(item['title'])}</a></h3>
          <p class="signal-summary">{html.escape(item['summary'])}</p>
          <div class="signal-tags">{theme_badges} {ret_badges}</div>
        </article>"""
            )
        feed_html = "\n".join(feed_cards)
    else:
        feed_html = '<p class="empty-note">No items found in database.</p>'

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>CPG Market Pulse &mdash; Executive Signal Dashboard</title>
  <style>
    :root {{
      --bg: #070d1a;
      --surface: #0f172a;
      --surface-elevated: #141f35;
      --border: #1e293b;
      --border-strong: #334155;
      --text: #f1f5f9;
      --text-muted: #94a3b8;
      --text-dim: #64748b;
      --accent: #38bdf8;
      --accent-soft: rgba(56, 189, 248, 0.14);
      --teal: #2dd4bf;
      --green: #34d399;
      --amber: #f59e0b;
      --red: #f87171;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 28px 20px 56px;
      background: radial-gradient(circle at top right, #10203a 0%, var(--bg) 48%);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
      line-height: 1.5;
      min-height: 100vh;
    }}
    .wrap {{ max-width: 1180px; margin: 0 auto; }}
    header.topbar {{
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      align-items: flex-start;
      gap: 16px;
      padding-bottom: 20px;
      border-bottom: 1px solid var(--border);
      margin-bottom: 24px;
    }}
    .brand h1 {{
      font-size: 1.65rem;
      margin: 0 0 4px;
      letter-spacing: -0.02em;
      font-weight: 700;
    }}
    .brand p {{
      margin: 0;
      color: var(--text-muted);
      font-size: 0.92rem;
    }}
    .status-strip {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px;
      margin-top: 4px;
    }}
    .badge, .pill {{
      display: inline-flex;
      align-items: center;
      gap: 6px;
      padding: 5px 11px;
      border-radius: 999px;
      font-size: 0.74rem;
      font-weight: 700;
      letter-spacing: 0.05em;
      text-transform: uppercase;
      border: 1px solid transparent;
    }}
    .badge-live {{ background: rgba(16, 185, 129, 0.14); color: var(--green); border-color: rgba(16, 185, 129, 0.35); }}
    .badge-offline {{ background: rgba(245, 158, 11, 0.14); color: var(--amber); border-color: rgba(245, 158, 11, 0.35); }}
    .pill-ok {{ background: var(--accent-soft); color: var(--accent); border-color: rgba(56, 189, 248, 0.35); }}
    .pill-warn {{ background: rgba(245, 158, 11, 0.14); color: var(--amber); border-color: rgba(245, 158, 11, 0.35); }}
    .pill-err {{ background: rgba(248, 113, 113, 0.14); color: var(--red); border-color: rgba(248, 113, 113, 0.35); }}
    .pill-btn {{
      font-family: inherit;
      cursor: pointer;
      transition: filter 0.15s ease, transform 0.1s ease;
    }}
    .pill-btn:hover {{ filter: brightness(1.15); }}
    .pill-btn:focus-visible {{ outline: 2px solid var(--accent); outline-offset: 2px; }}
    .health-panel {{
      background: var(--surface-elevated);
      border: 1px solid var(--border-strong);
      border-radius: 12px;
      padding: 14px 18px;
      margin: -12px 0 22px;
      box-shadow: 0 12px 28px rgba(0, 0, 0, 0.32);
    }}
    .health-panel[hidden] {{ display: none; }}
    .health-panel-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      margin-bottom: 10px;
    }}
    .health-panel-head h2 {{ font-size: 0.92rem; }}
    .health-table td, .health-table th {{ padding: 7px 10px; font-size: 0.8rem; }}
    .health-url {{ color: var(--accent); text-decoration: none; word-break: break-all; }}
    .health-url:hover {{ text-decoration: underline; }}
    .status-error {{ background: rgba(248, 113, 113, 0.18); color: var(--red); }}
    .timestamp {{
      font-size: 0.78rem;
      color: var(--text-muted);
      background: var(--surface);
      border: 1px solid var(--border);
      padding: 5px 10px;
      border-radius: 8px;
      font-variant-numeric: tabular-nums;
    }}
    .kpis {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 14px;
      margin-bottom: 24px;
    }}
    .kpi {{
      background: linear-gradient(180deg, var(--surface-elevated) 0%, var(--surface) 100%);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 16px 18px;
      box-shadow: 0 8px 24px rgba(0, 0, 0, 0.22);
    }}
    .kpi .label {{
      font-size: 0.74rem;
      color: var(--text-muted);
      text-transform: uppercase;
      letter-spacing: 0.06em;
      font-weight: 600;
    }}
    .kpi .val {{
      font-size: 1.9rem;
      font-weight: 700;
      margin: 6px 0 2px;
      font-variant-numeric: tabular-nums;
      letter-spacing: -0.02em;
      color: #ffffff;
    }}
    .kpi .sub {{ font-size: 0.8rem; color: var(--text-dim); }}
    .kpi-accent {{ color: var(--accent) !important; }}
    .kpi-amber {{ color: var(--amber) !important; }}
    .kpi-teal {{ color: var(--teal) !important; }}
    .charts-grid {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 16px;
      margin-bottom: 26px;
    }}
    .panel {{
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: 12px;
      padding: 18px 20px;
      margin-bottom: 24px;
    }}
    .charts-grid .panel {{ margin-bottom: 0; }}
    .panel-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px;
      margin-bottom: 14px;
    }}
    h2 {{
      font-size: 1.05rem;
      margin: 0;
      letter-spacing: -0.01em;
      color: #f8fafc;
    }}
    .panel-sub {{ font-size: 0.8rem; color: var(--text-muted); }}
    .chart-svg {{ display: block; height: auto; }}
    .brief-grid {{
      display: grid;
      grid-template-columns: repeat(3, minmax(0, 1fr));
      gap: 14px;
    }}
    .brief-card {{
      background: var(--surface-elevated);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 16px;
      display: flex;
      flex-direction: column;
      gap: 8px;
    }}
    .brief-top {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 6px;
    }}
    .brief-rank {{
      font-size: 0.72rem;
      font-weight: 800;
      color: var(--accent);
      background: var(--accent-soft);
      padding: 2px 7px;
      border-radius: 6px;
      font-variant-numeric: tabular-nums;
    }}
    .brief-date {{ margin-left: auto; font-size: 0.74rem; color: var(--text-dim); font-variant-numeric: tabular-nums; }}
    .brief-card h3 {{ margin: 0; font-size: 0.96rem; line-height: 1.38; }}
    .brief-card a {{ color: #f8fafc; text-decoration: none; }}
    .brief-card a:hover {{ color: var(--accent); text-decoration: underline; }}
    .brief-card p {{ margin: 0; font-size: 0.84rem; color: var(--text-muted); flex: 1; }}
    .brief-foot {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      font-size: 0.74rem;
      padding-top: 8px;
      border-top: 1px solid var(--border);
    }}
    .source-label {{ color: var(--text-dim); font-weight: 600; }}
    .verified-mark {{ color: var(--green); font-weight: 600; }}
    .chip-theme {{
      font-size: 0.7rem;
      padding: 2px 7px;
      border-radius: 999px;
      background: rgba(56, 189, 248, 0.12);
      color: var(--accent);
      font-weight: 600;
    }}
    table {{ width: 100%; border-collapse: collapse; }}
    th, td {{
      padding: 10px 12px;
      border-bottom: 1px solid var(--border);
      text-align: left;
      font-size: 0.88rem;
    }}
    th {{
      color: var(--text-muted);
      font-size: 0.74rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      font-weight: 600;
    }}
    tbody tr:last-child td {{ border-bottom: none; }}
    .num {{ text-align: right; font-variant-numeric: tabular-nums; }}
    .delta-pos {{ color: var(--green); font-weight: 600; }}
    .delta-neg {{ color: var(--red); font-weight: 600; }}
    .delta-flat {{ color: var(--text-dim); }}
    .status {{
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 0.7rem;
      font-weight: 700;
      letter-spacing: 0.05em;
    }}
    .status-spike {{ background: rgba(245, 158, 11, 0.18); color: var(--amber); }}
    .status-elevated {{ background: rgba(56, 189, 248, 0.18); color: var(--accent); }}
    .status-steady {{ background: rgba(52, 211, 153, 0.16); color: var(--green); }}
    .status-baseline {{ background: rgba(100, 116, 139, 0.2); color: #94a3b8; }}
    .status-no_hits {{ background: rgba(71, 85, 105, 0.22); color: #64748b; }}
    .chart-note {{
      margin: 10px 0 0;
      font-size: 0.76rem;
      color: var(--text-dim);
      line-height: 1.45;
    }}
    .sentiment {{
      display: inline-block;
      padding: 2px 8px;
      border-radius: 999px;
      font-size: 0.7rem;
      font-weight: 700;
      letter-spacing: 0.03em;
    }}
    .sentiment-risk_alert {{ background: rgba(248, 113, 113, 0.18); color: var(--red); }}
    .sentiment-negative {{ background: rgba(251, 146, 60, 0.18); color: #fb923c; }}
    .sentiment-positive {{ background: rgba(52, 211, 153, 0.16); color: var(--green); }}
    .sentiment-neutral {{ background: rgba(148, 163, 184, 0.16); color: #cbd5e1; }}
    .controls {{
      display: flex;
      flex-direction: column;
      gap: 10px;
      margin-bottom: 16px;
    }}
    .search-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 10px;
      align-items: center;
    }}
    #signal-search {{
      flex: 1;
      min-width: 240px;
      background: var(--bg);
      color: var(--text);
      border: 1px solid var(--border-strong);
      border-radius: 8px;
      padding: 9px 13px;
      font-size: 0.9rem;
      outline: none;
    }}
    #signal-search:focus {{ border-color: var(--accent); box-shadow: 0 0 0 2px rgba(56, 189, 248, 0.2); }}
    .count-badge {{
      font-size: 0.8rem;
      color: var(--text-muted);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
    }}
    .pill-row {{
      display: flex;
      flex-wrap: wrap;
      gap: 6px;
      align-items: center;
    }}
    .pill-group-label {{
      font-size: 0.72rem;
      text-transform: uppercase;
      letter-spacing: 0.05em;
      color: var(--text-dim);
      margin-right: 4px;
      font-weight: 600;
    }}
    .filter-pill {{
      background: var(--surface-elevated);
      color: var(--text-muted);
      border: 1px solid var(--border-strong);
      border-radius: 999px;
      padding: 4px 11px;
      font-size: 0.76rem;
      cursor: pointer;
      transition: all 0.15s ease;
    }}
    .filter-pill:hover {{ border-color: var(--accent); color: var(--text); }}
    .filter-pill.active {{
      background: var(--accent);
      color: #061322;
      border-color: var(--accent);
      font-weight: 700;
    }}
    .filter-pill.pill-risk.active {{
      background: var(--red);
      color: #250808;
      border-color: var(--red);
    }}
    .signal-list {{
      display: grid;
      grid-template-columns: repeat(2, minmax(0, 1fr));
      gap: 12px;
    }}
    .signal-card {{
      background: var(--surface-elevated);
      border: 1px solid var(--border);
      border-radius: 10px;
      padding: 14px 16px;
      display: flex;
      flex-direction: column;
      gap: 7px;
    }}
    .signal-card.hidden {{ display: none; }}
    .signal-head {{
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px;
    }}
    .signal-meta {{ font-size: 0.75rem; color: var(--text-dim); }}
    .signal-card h3 {{ margin: 0; font-size: 0.96rem; line-height: 1.35; }}
    .signal-card a {{ color: #f8fafc; text-decoration: none; }}
    .signal-card a:hover {{ color: var(--accent); text-decoration: underline; }}
    .signal-summary {{ margin: 0; font-size: 0.84rem; color: var(--text-muted); }}
    .signal-tags {{ display: flex; flex-wrap: wrap; gap: 5px; margin-top: auto; }}
    .tag {{
      font-size: 0.7rem;
      padding: 2px 8px;
      border-radius: 999px;
      font-weight: 600;
    }}
    .tag-theme {{ background: rgba(56, 189, 248, 0.12); color: #7dd3fc; }}
    .tag-retailer {{ background: rgba(45, 212, 191, 0.14); color: var(--teal); }}
    .empty-note {{ color: var(--text-muted); font-style: italic; margin: 0; }}
    footer {{
      margin-top: 28px;
      text-align: center;
      font-size: 0.78rem;
      color: var(--text-dim);
    }}
    @media (max-width: 960px) {{
      .kpis {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .charts-grid, .brief-grid, .signal-list {{ grid-template-columns: 1fr; }}
    }}
    @media (max-width: 520px) {{
      .kpis {{ grid-template-columns: 1fr; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <div class="brand">
        <h1>CPG Market Pulse</h1>
        <p>Automated retail &amp; CPG signal intelligence &mdash; public feeds only, citation-verified</p>
      </div>
      <div class="status-strip">
        <span class="badge {mode_class}">{html.escape(digest['run_mode'])}</span>
        <button type="button" id="feed-health-toggle" class="pill pill-btn {health_class}" aria-expanded="false" aria-controls="feed-health-panel">{digest['feeds_ok']}/{digest['feeds_total']} Feeds OK</button>
        <span class="timestamp">Updated {html.escape(human_ts)}</span>
      </div>
    </header>

    <section id="feed-health-panel" class="health-panel" aria-label="Feed Health Details" hidden>
      <div class="health-panel-head">
        <h2>Feed Health Details ({digest['feeds_ok']}/{digest['feeds_total']} OK)</h2>
        <span class="panel-sub">Click pill again or press Esc to close</span>
      </div>
      {feed_health_panel_body}
    </section>

    <section class="kpis" aria-label="Key Performance Indicators">
      <div class="kpi">
        <div class="label">Current Weekly Signals (7d)</div>
        <div class="val kpi-accent">{digest['current_7d']}</div>
        <div class="sub">{html.escape(_fmt_delta(digest['delta']))} vs Prior week ({digest['prior_7d']})</div>
      </div>
      <div class="kpi">
        <div class="label">Active Spike Buckets</div>
        <div class="val kpi-amber">{digest['spike_buckets']}</div>
        <div class="sub">{html.escape(spike_sub)}</div>
      </div>
      <div class="kpi">
        <div class="label">Top Mentioned Retailer</div>
        <div class="val kpi-teal">{html.escape(digest['top_retailer']['name'])}</div>
        <div class="sub">{html.escape(top_retailer_sub)}</div>
      </div>
      <div class="kpi">
        <div class="label">Total Deduplicated Archive</div>
        <div class="val">{digest['total_items']}</div>
        <div class="sub">{digest['sentiments']['risk_alert']} risk alerts &middot; {untagged_count} untagged</div>
      </div>
    </section>

    <section class="charts-grid">
      <div class="panel">
        <div class="panel-head">
          <h2>Bucket Volume (Current 7d vs Prior 7d)</h2>
          <span class="panel-sub">Inline SVG &middot; Velocity status</span>
        </div>
        {bucket_svg}
        <p class="chart-note">Share of Voice % is computed over total Current 7d signals ({digest['current_7d']}). Total bucket hits ({bucket_hit_total}) may exceed or fall below 100% due to multi-tagging or untagged general stories ({untagged_count} in archive).</p>
      </div>
      <div class="panel">
        <div class="panel-head">
          <h2>Retailer Mentions Leaderboard</h2>
          <span class="panel-sub">Word-boundary matched entities</span>
        </div>
        {retailer_svg}
        <p class="chart-note">Tracking 7 major U.S. grocery, mass, club, and value retailers (Walmart, Amazon, Costco, Kroger, Target, Aldi, Dollar General). A value of 0 indicates no headline/summary mentions matched this period, not missing tracking.</p>
      </div>
    </section>

    <section class="panel" aria-label="Executive Intelligence Brief">
      <div class="panel-head">
        <h2>Executive Intelligence Brief &mdash; Top 3 Signals to Watch</h2>
        <span class="pill pill-ok">{ver['verified_count']}/{ver['checked_count']} Verified</span>
      </div>
      <p class="panel-sub" style="margin: 0 0 12px;">{html.escape(digest['synthesis_note'])}</p>
      <div class="brief-grid">
        {brief_cards}
      </div>
    </section>

    <section class="panel" aria-label="Theme Bucket Table">
      <div class="panel-head">
        <h2>Theme Bucket Velocity Breakdown</h2>
        <span class="panel-sub">Share of voice % computed over Current 7d signals</span>
      </div>
      <div style="overflow-x:auto;">
        <table>
          <thead>
            <tr>
              <th>Bucket</th>
              <th class="num">Current 7d</th>
              <th class="num">Prior 7d</th>
              <th class="num">Delta</th>
              <th class="num">SOV %</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>{bucket_rows}
          </tbody>
        </table>
      </div>
      <p class="chart-note">Share of Voice % is computed over total Current 7d signals ({digest['current_7d']}). Total bucket hits ({bucket_hit_total}) may exceed or fall below 100% due to multi-tagging or untagged general stories ({untagged_count} in archive).</p>
    </section>

    <section class="panel" aria-label="Interactive Signal Feed">
      <div class="panel-head">
        <h2>Interactive Signal Feed</h2>
        <span class="count-badge" id="result-count">{digest['total_items']} of {digest['total_items']} shown</span>
      </div>
      <div class="controls">
        <div class="search-row">
          <input type="search" id="signal-search" placeholder="Search headlines, summaries, retailers, or themes..." aria-label="Search signals">
          <button type="button" class="filter-pill active" id="reset-filters" data-filter-type="all" data-filter-val="all">All Signals</button>
          <button type="button" class="filter-pill pill-risk" data-filter-type="sentiment" data-filter-val="risk_alert">Risk Alert ({digest['sentiments']['risk_alert']})</button>
          <button type="button" class="filter-pill" data-filter-type="untagged" data-filter-val="untagged">Untagged / General ({untagged_count})</button>
        </div>
        <div class="pill-row">
          <span class="pill-group-label">Themes:</span>
          {theme_pills}
        </div>
        {f'<div class="pill-row"><span class="pill-group-label">Retailers:</span>{retailer_pills}</div>' if retailer_pills else ''}
        <div class="pill-row">
          <span class="pill-group-label">Sources:</span>
          {source_pills}
        </div>
      </div>
      <div class="signal-list" id="signal-list">
        {feed_html}
      </div>
    </section>

    <footer>
      CPG Market Pulse &middot; Self-contained offline-ready report (zero external CDN dependencies) &middot; Public RSS data only
    </footer>
  </div>

  <script>
    (function () {{
      var searchInput = document.getElementById("signal-search");
      var pills = Array.prototype.slice.call(document.querySelectorAll(".filter-pill"));
      var cards = Array.prototype.slice.call(document.querySelectorAll(".signal-card"));
      var countEl = document.getElementById("result-count");
      var activeType = "all";
      var activeVal = "all";

      function applyFilters() {{
        var q = (searchInput.value || "").trim().toLowerCase();
        var shown = 0;
        cards.forEach(function (card) {{
          var matchFilter = true;
          if (activeType === "theme") {{
            var themes = (card.getAttribute("data-themes") || "").split(",");
            matchFilter = themes.indexOf(activeVal) !== -1;
          }} else if (activeType === "retailer") {{
            var rets = (card.getAttribute("data-retailers") || "").split(",");
            matchFilter = rets.indexOf(activeVal) !== -1;
          }} else if (activeType === "source") {{
            matchFilter = (card.getAttribute("data-source") || "") === activeVal;
          }} else if (activeType === "sentiment") {{
            matchFilter = (card.getAttribute("data-sentiment") || "") === activeVal;
          }} else if (activeType === "untagged") {{
            matchFilter = !(card.getAttribute("data-themes") || "").trim();
          }}
          var matchSearch = !q || (card.getAttribute("data-search") || "").indexOf(q) !== -1;
          if (matchFilter && matchSearch) {{
            card.classList.remove("hidden");
            shown += 1;
          }} else {{
            card.classList.add("hidden");
          }}
        }});
        if (countEl) {{
          countEl.textContent = shown + " of " + cards.length + " shown";
        }}
      }}

      pills.forEach(function (pill) {{
        pill.addEventListener("click", function () {{
          pills.forEach(function (p) {{ p.classList.remove("active"); }});
          pill.classList.add("active");
          activeType = pill.getAttribute("data-filter-type") || "all";
          activeVal = pill.getAttribute("data-filter-val") || "all";
          applyFilters();
        }});
      }});

      if (searchInput) {{
        searchInput.addEventListener("input", applyFilters);
      }}

      var healthToggle = document.getElementById("feed-health-toggle");
      var healthPanel = document.getElementById("feed-health-panel");
      if (healthToggle && healthPanel) {{
        function setHealthOpen(open) {{
          healthPanel.hidden = !open;
          healthToggle.setAttribute("aria-expanded", open ? "true" : "false");
        }}
        healthToggle.addEventListener("click", function () {{
          setHealthOpen(healthPanel.hidden);
        }});
        document.addEventListener("keydown", function (ev) {{
          if (ev.key === "Escape" && !healthPanel.hidden) {{
            setHealthOpen(false);
            healthToggle.focus();
          }}
        }});
      }}
    }})();
  </script>
</body>
</html>
"""


def write_digest(
    config_path: Path = DEFAULT_CONFIG,
    db_path: Path = DEFAULT_DB,
    out_dir: Path = DEFAULT_OUT_DIR,
    as_of: datetime | None = None,
    mode: str = "deterministic",
) -> tuple[Path, Path, Path]:
    config = load_config(config_path)
    items = load_items(db_path)
    feed_health = load_feed_health(db_path)
    digest = analyze_dataset(
        items=items,
        config=config,
        feed_health=feed_health,
        as_of=as_of,
        mode=mode,
    )

    out_dir.mkdir(parents=True, exist_ok=True)
    md_path = out_dir / "daily_pulse.md"
    html_path = out_dir / "daily_pulse.html"
    csv_path = out_dir / "signals_latest.csv"

    md_path.write_text(render_markdown(digest), encoding="utf-8")
    html_path.write_text(render_html(digest), encoding="utf-8")
    write_csv(digest, csv_path)
    return md_path, html_path, csv_path


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate daily CPG Market Pulse digests.")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG, help="Path to feeds.json.")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB, help="Path to SQLite database.")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="Output directory.")
    parser.add_argument("--as-of", type=str, default="", help="Optional ISO-8601 UTC timestamp.")
    parser.add_argument(
        "--mode",
        choices=("deterministic", "gemini"),
        default="deterministic",
        help="Executive summary synthesis mode (gemini falls back cleanly if GEMINI_API_KEY unset).",
    )
    args = parser.parse_args()

    as_of = parse_utc(args.as_of) if args.as_of else None
    md_path, html_path, csv_path = write_digest(
        config_path=args.config,
        db_path=args.db,
        out_dir=args.out_dir,
        as_of=as_of,
        mode=args.mode,
    )
    print(f"wrote: {md_path}")
    print(f"wrote: {html_path}")
    print(f"wrote: {csv_path}")


if __name__ == "__main__":
    main()
