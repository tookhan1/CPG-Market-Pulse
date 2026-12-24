"""Build store-shelf interactive HTML dashboard, Markdown brief, and CSV export from SQLite."""

import argparse
from collections import Counter
import csv
from datetime import datetime
import html
from itertools import groupby
import json
from pathlib import Path
import sqlite3
import sys
from urllib.parse import quote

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


THEME_LABELS = {"tariffs_trade": "Tariffs and trade", "none": "No theme"}
# Tone key -> (label, glyph). Order is severity: risk alerts sit closest to the price tag.
TONES = {
    "risk_alert": ("Risk alert", "!"),
    "negative": ("Negative", "\u2212"),
    "positive": ("Positive", "+"),
    "neutral": ("Neutral", ""),
}
TONE_ORDER = list(TONES)


def _esc(value: object) -> str:
    return html.escape(str(value), quote=True)


def _theme_label(slug: str) -> str:
    return THEME_LABELS.get(slug, slug.replace("_", " ").capitalize())


def _tone(value: str) -> str:
    """Clamp to a known tone; Gemini output can contain anything."""
    return value if value in TONES else "neutral"


def _join(names: list[str]) -> str:
    return " and ".join([", ".join(names[:-1]), names[-1]] if len(names) > 1 else names)


def _stories(count: int) -> str:
    return f"{count} {'story' if count == 1 else 'stories'}"


def _day_label(ts_str: str, fmt: str) -> str:
    dt = parse_utc(ts_str)
    return f"{dt.strftime(fmt)} {dt.day}" if dt else "Undated"


def _tone_mark(tone: str, attrs: str = 'aria-hidden="true"') -> str:
    return f'<i class="f t-{tone}" {attrs}>{TONES[tone][1]}</i>'


def _facings(items: list[dict]) -> str:
    """One block per story, like product facings on a shelf."""
    items = sorted(items, key=lambda i: TONE_ORDER.index(_tone(i["sentiment"])))
    counts = Counter(TONES[_tone(i["sentiment"])][0].lower() for i in items)
    label = f"{_stories(len(items))}: " + ", ".join(f"{n} {tone}" for tone, n in counts.items())
    blocks = "".join(
        _tone_mark(
            _tone(i["sentiment"]),
            f'data-id="{i["id"]}" data-tip="{_esc(i["title"])}" '
            f'data-sub="{TONES[_tone(i["sentiment"])][0]}, {_esc(_pretty_label(i["source"]))}"',
        )
        for i in items
    )
    return f'<div class="stack" role="img" aria-label="{_esc(label)}">{blocks}</div>'


def render_shelf(digest: dict, current: list[dict]) -> str:
    """Render current-week stories as a store shelf: one bay per theme, price tag below."""

    def bay(key: str, items: list[dict], note: str, spike: bool = False) -> str:
        share = 100 * len(items) / max(1, len(current))
        body = _facings(items) if items else '<p class="gap">No stories<br>this week</p>'
        flag = '<span class="flag">Spike</span>' if spike else ""
        label = _esc(_theme_label(key))
        return f"""
      <div class="bay{' back' if key == 'none' else ''}">
        {body}
        <button type="button" class="tag" data-k="theme" data-v="{_esc(key)}" data-n="{label}" aria-pressed="false">
          <span class="tag-name">{label}</span>
          <span class="tag-row"><b>{len(items)}</b><span class="tag-unit">{share:.0f}% of<br>stories</span></span>
          <span class="tag-was">{_esc(note)}</span>{flag}
        </button>
      </div>"""

    bays = [
        bay(
            b["name"],
            [i for i in current if b["name"] in i["tags"]],
            f"Was {b['prior_7d']} last week" if digest["prior_7d"] else "No prior week yet",
            b["status"] == "SPIKE",
        )
        for b in sorted(digest["buckets"], key=lambda b: (-b["current_7d"], b["name"]))
    ]
    bays.append(bay("none", [i for i in current if not i["tags"]], "Matched no theme"))
    return f'<div class="shelf" style="--bays:{len(digest["buckets"])}">{"".join(bays)}\n      </div>'


def _headline(digest: dict) -> tuple[str, str, str]:
    """Plain-language summary of the week: (lead sentence, gap sentence, context)."""
    total, prior = digest["current_7d"], digest["prior_7d"]
    ranked = sorted(digest["buckets"], key=lambda b: (-b["current_7d"], b["name"]))
    top = ranked[0]["current_7d"] if ranked else 0

    def names(buckets: list[dict]) -> str:
        text = _join([_theme_label(b["name"]).lower() for b in buckets])
        return text[:1].upper() + text[1:]

    gap = ""
    if not total:
        lead = "No stories in the last 7 days."
    elif not top:
        lead = f"{_stories(total)} this week, none on a tracked theme."
    else:
        leaders = [b for b in ranked if b["current_7d"] == top]
        empty = [b for b in ranked if not b["current_7d"]]
        verb, each = ("leads", "") if len(leaders) == 1 else ("lead", " each")
        lead = f"{names(leaders)} {verb} this week with {top} of {_stories(total)}{each}."
        if len(empty) > 2:
            gap = f"{len(empty)} themes have none."
        elif empty:
            gap = f"{names(empty)} {'has' if len(empty) == 1 else 'have'} none."

    if not prior:
        context = (
            "This is the first week on file, so these are starting counts. "
            "Week-over-week change appears once there is a prior week to compare."
        )
    elif digest["delta"]:
        direction = "up" if digest["delta"] > 0 else "down"
        context = f"{_stories(total)} this week, {direction} {abs(digest['delta'])} from {prior} last week."
    else:
        context = f"{_stories(total)} this week, the same as last week."
    return lead, gap, context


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


# Browser tab icon: story blocks on a shelf, on price-tag yellow. Embedded so the page stays one file.
PAGE_ICON = "data:image/svg+xml," + quote(
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
    '<rect width="16" height="16" rx="3" fill="#FFD92E"/>'
    '<g fill="#12372A"><rect x="2" y="2" width="5" height="4" rx=".5"/>'
    '<rect x="2" y="7" width="5" height="4" rx=".5"/><rect x="2" y="12" width="12" height="2"/></g>'
    '<rect x="9" y="7" width="5" height="4" rx=".5" fill="#D23240"/></svg>'
)

PAGE_CSS = """
:root{--floor:#EDF1F0;--ink:#12372A;--ink2:#48635A;--rail:#B9C5C1;--rail-d:#8C9D97;--line:#D2DBD8;--tag:#FFD92E;--white:#fff;--hover:#DFE6E4;--press:#12372A;--press-ink:#fff;--focus:#1B6FA8;--warn:#B3122A;color-scheme:light;
--risk:#B3122A;--neg:#D9780F;--pos:#1B6FA8;--neu:#A3B1AC;
--face:Bahnschrift,"DIN Alternate","Avenir Next",Roboto,"Segoe UI",sans-serif;
--cond:"Bahnschrift Condensed",Bahnschrift,"DIN Condensed","Avenir Next Condensed","Roboto Condensed","Arial Narrow",sans-serif}
:root[data-mode=dark]{--floor:#14261F;--ink:#E6EFEB;--ink2:#A9BDB5;--rail:#3A5047;--rail-d:#6A8479;--line:#2A4037;--white:#20382E;--hover:#20382E;--press:#E6EFEB;--press-ink:#12372A;--focus:#8CC4EE;--warn:#FF9A9F;color-scheme:dark;
--risk:#D23240;--neg:#D98526;--pos:#3F8CC9;--neu:#5F776C}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{margin:0;background:var(--floor);color:var(--ink);font:400 16px/1.5 var(--face)}
.wrap{max-width:1180px;margin:0 auto;padding:0 24px 96px}
a{color:inherit;text-decoration-thickness:1px;text-underline-offset:3px}
button{font:inherit;color:inherit;cursor:pointer;background:none;border:0;padding:0;text-align:left}
:focus-visible{outline:3px solid var(--focus);outline-offset:2px}
h1,h2,h3,h4,p,ul,ol{margin:0;padding:0}
ul,ol{list-style:none}
.bar{display:flex;flex-wrap:wrap;gap:4px 24px;align-items:baseline;padding:20px 0;font-size:15px;color:var(--ink2)}
.bar strong{font-size:18px;color:var(--ink);margin-right:auto}
.bar button{text-decoration:underline;text-decoration-thickness:1px;text-underline-offset:3px}
#feed-health-panel{background:var(--white);padding:12px 20px;margin-bottom:12px;overflow-x:auto;font-size:14px}
#feed-health-panel table{border-collapse:collapse;width:100%}
#feed-health-panel th,#feed-health-panel td{text-align:left;padding:7px 16px 7px 0;white-space:nowrap}
#feed-health-panel th{font-weight:600}
#feed-health-panel .num{text-align:right}
.bar #mode-toggle{text-decoration:none;border:1px solid var(--rail-d);border-radius:3px;padding:3px 10px;color:var(--ink)}
.bar #mode-toggle:hover{background:var(--hover)}
.bar .warn{color:var(--warn);font-weight:600}
.lead{padding:28px 0 36px}
h1{font-size:clamp(27px,3.4vw,40px);line-height:1.12;font-weight:600;letter-spacing:-.015em;max-width:52ch}
.lead p{margin-top:14px;max-width:66ch;color:var(--ink2)}
h2{font-size:24px;line-height:1.2;font-weight:600;letter-spacing:-.01em}

.f{display:inline-flex;align-items:center;justify-content:center;flex:none;width:18px;height:22px;border-radius:2px;background:var(--neu);color:#fff;font:700 15px/1 var(--face);font-style:normal}
.t-risk_alert{background:var(--risk)}
.t-negative{background:var(--neg);color:#1d1000}
.t-positive{background:var(--pos)}
.keys{display:flex;flex-wrap:wrap;gap:6px 22px;margin-bottom:22px;font-size:15px}
.key{display:inline-flex;align-items:center;gap:8px;padding:4px 0;border-bottom:2px solid transparent}
.key:hover{border-color:var(--rail-d)}
.key[aria-pressed=true]{border-color:var(--ink)}

.shelf{display:grid;grid-template-columns:repeat(var(--bays),minmax(0,1fr)) minmax(0,1.7fr)}
.bay{display:grid;grid-row:span 2;grid-template-rows:subgrid;grid-template-columns:minmax(0,1fr);row-gap:0;min-width:0}
.bay .stack{align-self:end;display:flex;flex-wrap:wrap-reverse;gap:3px;padding:0 6px;min-height:44px}
.bay .stack .f{width:calc((100% - 6px)/3);height:44px;font-size:20px;cursor:pointer;transition:opacity .15s}
.bay.back .stack .f{width:calc((100% - 12.1px)/5)}
.f.dim{opacity:.16}
.stack .f:not(.dim):hover{outline:3px solid var(--ink);outline-offset:-3px}
.gap{align-self:end;margin:0 6px;height:91px;display:flex;align-items:center;justify-content:center;text-align:center;border:2px dashed var(--rail-d);border-bottom:0;font-size:14px;line-height:1.3;color:var(--ink2)}
.tag{position:relative;display:flex;flex-direction:column;align-items:stretch;justify-content:flex-start;padding:20px 6px 0;isolation:isolate}
.tag:before{content:"";position:absolute;z-index:-1;left:0;right:0;top:0;height:30px;background:var(--rail);border-top:4px solid var(--rail-d)}
.tag .tag-name,.tag .tag-row,.tag .tag-was{display:block;background:var(--tag);padding:0 8px;white-space:nowrap}
.tag .tag-name{padding-top:8px;border-radius:3px 3px 0 0;font:600 16px/1.2 var(--cond);font-stretch:75%;white-space:nowrap}
.tag .tag-row{display:flex;align-items:center;gap:8px}
.tag b{font:700 46px/1.05 var(--cond);font-stretch:75%;letter-spacing:-.02em}
.tag-unit{font:400 13px/1.15 var(--cond);font-stretch:75%}
.tag .tag-was{padding-bottom:8px;border-radius:0 0 3px 3px;font:400 14px/1.2 var(--cond);font-stretch:75%}
.tag,.story.hit{--ink:#12372A;--ink2:#48635A;color:var(--ink)}
.back .tag{color:inherit}
.back .tag>span:not(.flag){background:var(--white)}
.tag:hover>span:not(.flag){filter:brightness(.95)}
.tag[aria-pressed=true]>span:not(.flag){background:var(--press);color:var(--press-ink)}
.flag{position:absolute;right:3px;top:9px;background:var(--risk);color:#fff;border-radius:2px;padding:1px 7px;font:600 14px/1.4 var(--cond);font-stretch:75%}
.note{font-size:14px;color:var(--ink2);max-width:72ch}
.shelf+.note{margin-top:18px}

.two{display:grid;grid-template-columns:minmax(0,1.9fr) minmax(0,1fr);gap:64px;margin:68px 0}
.watch{margin-top:20px}
.watch li{display:flex;gap:16px;padding:0 0 26px}
.watch .f{margin-top:3px;width:22px;height:27px;font-size:17px}
.watch h3{font-size:21px;line-height:1.25;font-weight:600;letter-spacing:-.005em;text-wrap:balance}
.watch a,.story a{text-decoration-line:none}
.watch a:hover,.story a:hover{text-decoration-line:underline}
.watch p{margin-top:6px;max-width:64ch}
.watch .why{font-size:14px;color:var(--ink2)}
.rets{margin:16px 0 14px}
.ret{display:grid;grid-template-columns:112px 1fr auto;align-items:center;width:100%;padding:7px 8px;margin:0 -8px;border-radius:3px}
.ret:hover{background:var(--hover)}
.ret[aria-pressed=true]{background:var(--press);color:var(--press-ink)}
.ret .stack{display:flex;flex-wrap:wrap;gap:3px}

.tools{position:sticky;top:0;z-index:2;background:var(--floor);display:flex;flex-wrap:wrap;gap:12px 16px;align-items:center;padding:14px 0;border-bottom:4px solid var(--rail-d)}
.tools h2{margin-right:auto}
.tools input,.tools select{font:inherit;font-size:15px;color:var(--ink);background:var(--white);border:1px solid var(--rail-d);border-radius:3px;padding:8px 10px;height:40px}
.tools input{width:260px}
.tools input::placeholder{color:var(--ink2);opacity:1}
#status{font-size:15px;padding:14px 0 0;min-height:38px;color:var(--ink2)}
#status button,#pop button{text-decoration:underline;text-underline-offset:3px;margin-left:10px}
.day{padding-top:20px}
.day>h3{font-size:16px;font-weight:600;padding-bottom:4px}
.story{display:grid;grid-template-columns:112px minmax(0,1fr) 180px;gap:20px;padding:13px 0;border-bottom:1px solid var(--line);scroll-margin-top:90px}
.story.hit{background:var(--tag);box-shadow:0 0 0 10px var(--tag)}
.tone{display:flex;gap:9px;align-items:center;align-self:start;font-size:14px;color:var(--ink2)}
.story h4{font-size:17px;line-height:1.3;font-weight:600}
.story p{font-size:15px;color:var(--ink2);margin-top:3px;max-width:74ch}
.meta{font-size:14px;color:var(--ink2);line-height:1.4}
.meta b{font-weight:400;color:var(--ink)}
[hidden]{display:none!important}
#tip{position:fixed;z-index:9;pointer-events:none;max-width:290px;background:var(--press);color:var(--press-ink);border-radius:3px;padding:9px 12px;font-size:14px;line-height:1.35}
#tip span{display:block;opacity:.8;margin-top:3px}
#pop{position:fixed;z-index:5;left:50%;bottom:22px;transform:translateX(-50%);background:var(--press);color:var(--press-ink);border-radius:3px;padding:12px 18px;font-size:15px;max-width:calc(100vw - 32px)}
footer{margin-top:44px}
@media(max-width:1120px){.shelf{grid-template-columns:repeat(3,minmax(0,1fr))}
.bay .stack,.gap{margin-top:28px}
.back{grid-column:1/-1}
.bay .stack .f{width:44px!important}}
@media(max-width:900px){.two{grid-template-columns:1fr;gap:44px}
.story{grid-template-columns:minmax(0,1fr) 150px}
.tone{grid-column:1/-1;margin-bottom:-14px}}
@media(max-width:560px){.wrap{padding:0 16px 96px}
.shelf{grid-template-columns:repeat(2,minmax(0,1fr))}
.story{grid-template-columns:1fr;gap:8px}
.tone{margin:0}
.tools{position:static}
.tools h2{width:100%}
.tools input{flex:1;width:auto;min-width:0}
.bar strong{width:100%}}
@media(prefers-reduced-motion:reduce){html{scroll-behavior:auto}
*{transition:none!important}}
"""

PAGE_JS = """
(function(){
var $=function(s){return Array.prototype.slice.call(document.querySelectorAll(s))},id=function(x){return document.getElementById(x)};
var f={theme:'',retailer:'',tone:'',source:'',q:''},stories=$('.story'),btns=$('[data-k]'),list=id('list'),seen=false;
function has(v,x){return v.split('|').indexOf(x)>-1}
function apply(){
  var ok={},n=0;
  stories.forEach(function(s){var d=s.dataset;
    var m=(!f.theme||has(d.theme,f.theme))&&(!f.retailer||has(d.retailer,f.retailer))&&(!f.tone||d.tone===f.tone)&&(!f.source||d.source===f.source)&&(!f.q||d.q.indexOf(f.q)>-1);
    s.hidden=!m;ok[s.id]=m;if(m)n++;});
  $('.day').forEach(function(d){d.hidden=!d.querySelector('.story:not([hidden])')});
  $('.stack .f').forEach(function(x){x.classList.toggle('dim',!ok[x.dataset.id])});
  btns.forEach(function(b){b.setAttribute('aria-pressed',f[b.dataset.k]===b.dataset.v)});
  var names=btns.filter(function(b){return f[b.dataset.k]===b.dataset.v}).map(function(b){return b.dataset.n});
  if(f.source)names.push(id('source').selectedOptions[0].text);if(f.q)names.push('\\u201c'+f.q+'\\u201d');
  var on=names.length>0,t=on?n+' of '+stories.length+(n===1?' stories matches ':' stories match ')+names.join(' + '):'All '+stories.length+' stories, newest first';
  if(on&&!n)t='No stories match '+names.join(' + ')+'. Clear a filter to see more.';
  id('count').textContent=t;id('pop-text').textContent=t;id('clear').hidden=!on;id('pop').hidden=!on||seen;
}
btns.forEach(function(b){b.addEventListener('click',function(){var k=b.dataset.k;f[k]=f[k]===b.dataset.v?'':b.dataset.v;apply()})});
id('signal-search').addEventListener('input',function(){f.q=this.value.trim().toLowerCase();apply()});
id('source').addEventListener('change',function(){f.source=this.value;apply()});
function clear(){f={theme:'',retailer:'',tone:'',source:'',q:''};id('signal-search').value='';id('source').value='';apply()}
id('clear').addEventListener('click',clear);id('pop-clear').addEventListener('click',clear);
id('pop-see').addEventListener('click',function(){list.scrollIntoView()});
new IntersectionObserver(function(x){seen=x[0].isIntersecting;apply()},{rootMargin:'0px 0px -25% 0px'}).observe(list);
var tip=id('tip');
$('.stack .f').forEach(function(x){
  x.addEventListener('mousemove',function(ev){tip.innerHTML='';tip.append(x.dataset.tip);var s=document.createElement('span');s.textContent=x.dataset.sub;tip.append(s);tip.hidden=false;
    tip.style.left=Math.max(8,Math.min(ev.clientX+14,innerWidth-tip.offsetWidth-8))+'px';tip.style.top=Math.max(8,ev.clientY-tip.offsetHeight-14)+'px'});
  x.addEventListener('mouseleave',function(){tip.hidden=true});
  if(x.closest('.bay'))x.addEventListener('click',function(){var s=id(x.dataset.id);if(s.hidden)clear();tip.hidden=true;s.scrollIntoView({block:'center'});s.focus({preventScroll:true});s.classList.add('hit');setTimeout(function(){s.classList.remove('hit')},1800)});
});
var root=document.documentElement,mb=id('mode-toggle');
function mode(dark){if(dark)root.dataset.mode='dark';else delete root.dataset.mode;mb.textContent=dark?'Light mode':'Dark mode'}
mode(root.dataset.mode==='dark');
mb.addEventListener('click',function(){var dark=root.dataset.mode!=='dark';mode(dark);try{localStorage.setItem('market-pulse-mode',dark?'dark':'light')}catch(e){}});
var fb=id('feed-health-toggle'),fp=id('feed-health-panel');
function open(o){fp.hidden=!o;fb.setAttribute('aria-expanded',o)}
fb.addEventListener('click',function(){open(fp.hidden)});
document.addEventListener('keydown',function(ev){if(ev.key==='Escape'&&!fp.hidden){open(false);fb.focus()}});
apply();
})();
"""


def render_html(digest: dict) -> str:
    items = [{**item, "id": f"s{n}"} for n, item in enumerate(digest["items"])]
    current = [i for i in items if i["window"] == "current_7d"]
    lead, gap, context = _headline(digest)
    feeds_ok = digest["feeds_ok"] == digest["feeds_total"] and digest["feeds_total"] > 0
    mode = "Live feeds" if digest["run_mode"] == "LIVE" else "Offline sample"
    updated = _fmt_human_utc(digest["as_of"]).replace(" · ", ", ")

    health_rows = "".join(
        f"""
          <tr><td>{_esc(_pretty_label(h['feed_name']))}</td><td>{'OK' if h['status'] == 'ok' else 'Failed'}</td>
          <td class="num">{h['item_count']}</td><td>{_esc(_fmt_human_utc(h['fetched_at']).replace(' · ', ', '))}</td>
          <td><a href="{_safe_href(h['feed_url'])}" target="_blank" rel="noopener noreferrer">{_esc(h['feed_url'])}</a></td></tr>"""
        for h in digest["feed_health"]
    )
    health_body = (
        f"""<table>
          <thead><tr><th>Feed</th><th>Status</th><th class="num">Stories</th><th>Last fetched</th><th>Address</th></tr></thead>
          <tbody>{health_rows}
          </tbody>
        </table>"""
        if health_rows
        else "<p>No feed status was recorded for this run.</p>"
    )

    tone_counts = Counter(_tone(i["sentiment"]) for i in current)
    tone_keys = "".join(
        f'<button type="button" class="key" data-k="tone" data-v="{key}" data-n="{label}" aria-pressed="false">'
        f"{_tone_mark(key)}{label} <b>{tone_counts[key]}</b></button>"
        for key, (label, _) in TONES.items()
    )

    watch = []
    for sig in digest["executive_brief"]:
        tone = _tone(sig["sentiment"])
        why = [TONES[tone][0]]
        if sig.get("retailers"):
            why.append("names " + _join(sig["retailers"]))
        themes = [_theme_label(t).lower() for t in sig.get("themes", []) if t != "general"]
        if themes:
            why.append("covers " + _join(themes))
        watch.append(
            f"""
          <li>{_tone_mark(tone)}<div>
            <h3><a href="{_safe_href(sig['url'])}" target="_blank" rel="noopener noreferrer">{_esc(sig['headline'])}</a></h3>
            <p>{_esc(sig['insight'])}</p>
            <p class="why">{_esc(', '.join(why))}. {_esc(_pretty_label(sig['source']))}, {_day_label(sig['published_utc'], '%b')}.</p>
          </div></li>"""
        )
    watch_html = "".join(watch) or "<li>No stories to rank yet. Run the feed fetch to add some.</li>"
    ver = digest["citation_verification"]
    if digest["synthesis_mode"] == "gemini":
        method = "Picked and summarized by Gemini."
    else:
        method = "Ranked by recency, tone, themes and retailers named."
        if digest["synthesis_mode"] == "deterministic_fallback":
            method += " Gemini was not used for this run."

    retailer_rows = "".join(
        f"""
          <li><button type="button" class="ret" data-k="retailer" data-v="{_esc(r['name'])}" data-n="{_esc(r['name'])}" aria-pressed="false">
            <span>{_esc(r['name'])}</span>{_facings([i for i in current if r['name'] in i['retailers']])}<b>{r['current_7d']}</b></button></li>"""
        for r in sorted(digest["retailers"], key=lambda r: (-r["current_7d"], r["name"]))
        if r["current_7d"]
    )
    unnamed = [r["name"] for r in digest["retailers"] if not r["current_7d"]]
    unnamed_note = (
        f'<p class="note">Tracked but not named this week: {_esc(_join(unnamed))}.</p>' if unnamed else ""
    )

    days = []
    for day, group in groupby(items, key=lambda i: _day_label(i["published_utc"], "%A, %B")):
        rows = []
        for i in group:
            tone = _tone(i["sentiment"])
            labels = [_theme_label(t) for t in i["tags"]] + i["retailers"]
            source = _pretty_label(i["source"])
            search = " ".join([i["title"], i["summary"], source, TONES[tone][0], *labels]).lower()
            rows.append(
                f"""
          <li class="story" id="{i['id']}" tabindex="-1" data-theme="{_esc('|'.join(i['tags']) or 'none')}" data-retailer="{_esc('|'.join(i['retailers']))}" data-tone="{tone}" data-source="{_esc(i['source'])}" data-q="{_esc(search)}">
            <span class="tone">{_tone_mark(tone)}{TONES[tone][0]}</span>
            <div><h4><a href="{_safe_href(i['link'])}" target="_blank" rel="noopener noreferrer">{_esc(i['title'])}</a></h4><p>{_esc(i['summary'])}</p></div>
            <span class="meta">{_esc(source)}{f'<br><b>{_esc(", ".join(labels))}</b>' if labels else ''}</span>
          </li>"""
            )
        days.append(f'\n        <section class="day"><h3>{day}</h3><ul>{"".join(rows)}\n        </ul></section>')
    source_options = "".join(
        f'<option value="{_esc(s)}">{_esc(_pretty_label(s))}</option>' for s in digest["sources"]
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>CPG Market Pulse</title>
  <link rel="icon" type="image/svg+xml" href="{PAGE_ICON}">
  <script>try{{if(localStorage.getItem('market-pulse-mode')==='dark')document.documentElement.dataset.mode='dark'}}catch(e){{}}</script>
  <style>{PAGE_CSS}</style>
</head>
<body>
  <div class="wrap">
    <header class="bar">
      <strong>CPG Market Pulse</strong>
      <button type="button" id="mode-toggle">Dark mode</button>
      <span>{mode}, updated {_esc(updated)}</span>
      <button type="button" id="feed-health-toggle"{'' if feeds_ok else ' class="warn"'} aria-expanded="false" aria-controls="feed-health-panel">{digest['feeds_ok']} of {digest['feeds_total']} feeds working</button>
    </header>
    <section id="feed-health-panel" aria-label="Feed status" hidden>
        {health_body}
    </section>
    <main>
      <div class="lead">
        <h1>{_esc(lead)}{f'<br>{_esc(gap)}' if gap else ''}</h1>
        <p>{_esc(context)}</p>
      </div>
      <section aria-label="Stories by theme, last 7 days">
      <div class="keys" role="group" aria-label="Filter by tone">{tone_keys}</div>
      {render_shelf(digest, current)}
      <p class="note">Each block is one story from the last 7 days. Select a block to read it, or a price tag to filter the page. A story that covers two themes sits on both shelves, so shelf counts can add up to more than the total.</p>
      </section>
      <div class="two">
        <section>
          <h2>Three to watch</h2>
          <ol class="watch">{watch_html}
          </ol>
          <p class="note">{method} {ver['verified_count']} of {ver['checked_count']} links match a stored story.</p>
        </section>
        <section>
          <h2>Retailers in the news</h2>
          <ul class="rets">{retailer_rows}
          </ul>
          {unnamed_note}
        </section>
      </div>
      <section id="list">
        <div class="tools">
          <h2>All stories</h2>
          <input type="search" id="signal-search" placeholder="Search stories" aria-label="Search stories">
          <select id="source" aria-label="Source"><option value="">Every source</option>{source_options}</select>
        </div>
        <p id="status"><span id="count" aria-live="polite"></span><button type="button" id="clear" hidden>Clear filters</button></p>{''.join(days)}
      </section>
    </main>
    <footer class="note">Built from public RSS feeds only. This page works offline.</footer>
  </div>
  <div id="tip" role="tooltip" hidden></div>
  <div id="pop" hidden><span id="pop-text"></span><button type="button" id="pop-see">See them</button><button type="button" id="pop-clear">Clear</button></div>
  <script>{PAGE_JS}</script>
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
