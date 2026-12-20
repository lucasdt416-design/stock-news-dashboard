"""Quick actions: the command palette, keyboard shortcuts, Send to, Compare and the watchlist digest.

They are built to stay out of the way of the rest of the site. Every page gets QUICK_CSS and
QUICK_JS added to its shared style and script blocks, and the scripts add their own buttons, so no
page template changes. The data they need is one file, site/data/quick.json, the same for everyone
and fetched only when something asks for it. Like portfolio_page.py, the scripts are plain .js
files so Node can test the same source the pages run (tests/node/quick.test.mjs).
"""

import json
import os
from datetime import date, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional

_HERE = os.path.dirname(__file__)

QUICK_SCRIPTS = ("quick_logic.js", "quick_ui.js")
COMPARE_SCRIPTS = ("quick_compare.js",)

TOP_STORIES = 3        # stories per company in quick.json
EVENTS_AHEAD = 2       # upcoming dates per company
SERIES_POINTS = 32     # chart points per company, enough for a 3-month line
HEADLINE_CHARS = 140
STORY_DAYS = 30        # how far back a top story may be, like the feed


def _script(name: str) -> str:
    with open(os.path.join(_HERE, name), "r", encoding="utf-8") as f:
        source = f.read()
    # Each file goes into a Jinja raw block and then a <script> block; neither may end early.
    for banned in ("{% endraw %}", "{%", "</script", "<!--"):
        if banned in source:
            raise ValueError(f"{name} contains {banned!r}")
    return source


def _raw(names: Iterable[str]) -> str:
    return "\n{% raw %}\n" + "\n".join(_script(n) for n in names) + "\n{% endraw %}\n"


QUICK_JS = _raw(QUICK_SCRIPTS)
COMPARE_JS = _raw(COMPARE_SCRIPTS)


QUICK_CSS = """
    /* ---- Quick actions: palette, Send to, shortcuts, digest, compare (pipeline/quick.py) ---- */
    .qk-offscreen { position: absolute; left: -9999px; width: 1px; height: 1px; overflow: hidden; }
    body.qk-open { overflow: hidden; }
    .qk-backdrop {
      position: fixed; inset: 0; z-index: 1000; background: var(--scrim);
      display: flex; align-items: flex-start; justify-content: center; padding: 12vh 1rem 1rem;
      animation: qk-fade 0.12s ease-out;
    }
    @keyframes qk-fade { from { opacity: 0; } to { opacity: 1; } }
    @keyframes qk-rise { from { opacity: 0; transform: translateY(6px) scale(0.99); } to { opacity: 1; transform: none; } }
    .qk-dialog {
      width: min(640px, 100%); max-height: 76vh; display: flex; flex-direction: column;
      background: var(--bg-surface); color: var(--text-primary); border: 1px solid var(--border-card);
      border-radius: var(--radius-2xl); box-shadow: var(--shadow-modal); overflow: hidden;
      animation: qk-rise 0.16s cubic-bezier(0.2, 0.7, 0.2, 1);
    }
    .qk-dialog kbd, .qp-launch kbd, .qd kbd {
      font: 600 0.68rem/1 var(--font-sans); padding: 0.22rem 0.36rem; border-radius: var(--radius-xs);
      border: 1px solid var(--border-card); background: var(--bg-surface-elevated); color: var(--text-muted);
      min-width: 1.3rem; text-align: center; display: inline-block;
    }
    .qp-field { display: flex; align-items: center; gap: 0.7rem; padding: 0.95rem 1.1rem; border-bottom: 1px solid var(--border-subtle); color: var(--text-muted); }
    .qp-input { flex: 1; min-width: 0; border: 0; outline: 0; background: transparent; font: 400 1.08rem/1.3 var(--font-sans); color: var(--text-primary); }
    .qp-input::placeholder { color: var(--text-muted); }
    .qp-list { list-style: none; margin: 0; padding: 0.35rem 0.45rem 0.6rem; overflow-y: auto; overscroll-behavior: contain; }
    .qp-group { padding: 0.7rem 0.7rem 0.3rem; font-size: 0.72rem; font-weight: 600; letter-spacing: 0.02em; color: var(--text-muted); text-transform: uppercase; }
    .qp-item {
      display: grid; grid-template-columns: auto 1fr auto; align-items: baseline; gap: 0 0.75rem;
      padding: 0.55rem 0.7rem; border-radius: var(--radius-md); cursor: pointer;
    }
    .qp-item[aria-selected="true"] { background: var(--accent-soft); }
    .qp-item[aria-selected="true"] .qp-label { color: var(--accent); }
    .qp-label { font-weight: 600; font-size: 0.95rem; white-space: nowrap; }
    .qp-item.is-company .qp-label { min-width: 3.4rem; font-variant-numeric: tabular-nums; }
    .qp-sub { color: var(--text-muted); font-size: 0.86rem; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .qp-hint { color: var(--text-muted); font-size: 0.74rem; font-weight: 600; letter-spacing: 0.03em; white-space: nowrap; }
    .qp-empty { padding: 1.4rem 0.8rem; color: var(--text-muted); text-align: center; }
    .qp-foot { display: flex; flex-wrap: wrap; gap: 0.35rem 1rem; padding: 0.6rem 1.1rem; border-top: 1px solid var(--border-subtle); font-size: 0.74rem; color: var(--text-muted); }
    .qp-foot span { display: inline-flex; align-items: center; gap: 0.25rem; }
    .qp-foot-tip { margin-left: auto; }
    .qp-launch {
      display: flex; align-items: center; gap: 0.55rem; width: 100%; margin: 0 0 1rem; padding: 0.55rem 0.7rem;
      border: 1px solid var(--border-card); border-radius: var(--radius-lg); background: var(--bg-surface-elevated);
      color: var(--text-muted); font: 400 0.86rem/1.2 var(--font-sans); cursor: pointer; text-align: left;
    }
    .qp-launch:hover { border-color: var(--text-muted); color: var(--text-secondary); }
    .qp-launch-text { flex: 1; }
    .qs-head { display: flex; align-items: center; justify-content: space-between; padding: 1.1rem 1.2rem 0.2rem; }
    .qs-title { font-size: 1.15rem; font-weight: 700; letter-spacing: -0.01em; margin: 0; }
    .qs-close { border: 0; background: transparent; font-size: 1.5rem; line-height: 1; color: var(--text-muted); cursor: pointer; padding: 0.2rem 0.4rem; border-radius: var(--radius-sm); }
    .qs-close:hover { background: var(--bg-hover); color: var(--text-primary); }
    .qs-sub { margin: 0 1.2rem 0.9rem; color: var(--text-muted); font-size: 0.88rem; }
    .qs-targets { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 0.5rem; padding: 0 1.2rem 1rem; }
    .qs-target {
      position: relative; display: grid; grid-template-columns: auto 1fr; grid-template-rows: auto auto; gap: 0.1rem 0.7rem;
      align-items: center; text-align: left; padding: 0.8rem 0.9rem; border: 1px solid var(--border-card);
      border-radius: var(--radius-xl); background: var(--bg-surface); color: var(--text-primary); cursor: pointer; font: inherit;
    }
    .qs-target svg { grid-row: span 2; color: var(--accent); }
    .qs-target:hover, .qs-target:focus-visible { border-color: var(--accent); background: var(--accent-soft); outline: none; }
    .qs-target.is-last { border-color: var(--accent); }
    .qs-name { font-weight: 600; font-size: 0.93rem; }
    .qs-desc { color: var(--text-muted); font-size: 0.8rem; line-height: 1.3; }
    .qs-key { position: absolute; top: 0.55rem; right: 0.6rem; }
    .qs-badge { margin-left: 0.35rem; font-size: 0.68rem; font-weight: 600; color: var(--accent); }
    .qs-preview { margin: 0 1.2rem 1.1rem; font-size: 0.85rem; color: var(--text-muted); }
    .qs-preview summary { cursor: pointer; }
    .qs-text { margin: 0.5rem 0 0; padding: 0.8rem; max-height: 30vh; overflow: auto; white-space: pre-wrap; background: var(--bg-surface-elevated); border-radius: var(--radius-md); font: 0.8rem/1.45 ui-monospace, SFMono-Regular, Menlo, monospace; color: var(--text-secondary); }
    .qx-cols { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 1.2rem; padding: 0.6rem 1.2rem 1.3rem; overflow-y: auto; }
    .qx-h { font-size: 0.74rem; text-transform: uppercase; letter-spacing: 0.03em; color: var(--text-muted); margin: 0.4rem 0 0.5rem; }
    .qx-list { list-style: none; padding: 0; margin: 0; display: grid; gap: 0.45rem; font-size: 0.86rem; }
    .qx-list li { display: flex; align-items: center; gap: 0.6rem; }
    .qx-keys { display: inline-flex; gap: 0.2rem; min-width: 3.6rem; }
    .qk-toast {
      position: fixed; left: 50%; bottom: 1.5rem; z-index: 1100; transform: translate(-50%, 1rem); opacity: 0; pointer-events: none;
      padding: 0.65rem 1rem; border-radius: var(--radius-full); background: var(--text-primary); color: var(--bg-base);
      font-size: 0.88rem; font-weight: 500; box-shadow: var(--shadow-dropdown); transition: opacity 0.18s, transform 0.18s; max-width: calc(100% - 2rem);
    }
    .qk-toast.is-on { opacity: 1; transform: translate(-50%, 0); }
    .qk-current { outline: 2px solid var(--accent); outline-offset: 4px; border-radius: var(--radius-md); }
    .qa-btn {
      display: inline-flex; align-items: center; gap: 0.35rem; padding: 0.42rem 0.85rem; border-radius: var(--radius-full);
      border: 1px solid var(--border-card); background: var(--bg-surface); color: var(--text-primary);
      font: 600 0.82rem/1.1 var(--font-sans); cursor: pointer;
    }
    .qa-btn:hover { border-color: var(--accent); color: var(--accent); }
    .company-hero-title-row { flex-wrap: wrap; }

    /* Home: the watchlist at a glance and the way back */
    .qd { max-width: 1040px; margin: 0 auto 2.5rem; padding: 0 1.5rem; }
    .qd-resume {
      display: inline-flex; flex-wrap: wrap; align-items: baseline; gap: 0.3rem 0.5rem; margin: 0 0 1.2rem; padding: 0.55rem 0.95rem;
      border: 1px solid var(--border-card); border-radius: var(--radius-full); background: var(--bg-surface); color: var(--text-secondary);
      font: 400 0.88rem/1.3 var(--font-sans); cursor: pointer; text-align: left;
    }
    .qd-resume:hover { border-color: var(--accent); }
    .qd-resume strong { color: var(--text-primary); }
    .qd-resume-label { color: var(--accent); font-weight: 600; }
    .qd-resume-when { color: var(--text-muted); }
    .qd-head { display: flex; flex-wrap: wrap; align-items: flex-end; justify-content: space-between; gap: 0.8rem; border-bottom: 1px solid var(--border-subtle); padding-bottom: 0.7rem; }
    .qd-title { margin: 0; font-size: 1.4rem; font-weight: 700; letter-spacing: -0.02em; color: var(--text-primary); }
    .qd-sub { margin: 0.2rem 0 0; color: var(--text-muted); font-size: 0.88rem; }
    .qd-actions { display: flex; gap: 0.5rem; }
    .qd-btn { padding: 0.45rem 0.9rem; border-radius: var(--radius-full); border: 1px solid var(--border-card); background: var(--bg-surface); color: var(--text-primary); font: 600 0.82rem/1.1 var(--font-sans); cursor: pointer; }
    .qd-btn:hover { border-color: var(--accent); color: var(--accent); }
    .qd-list { list-style: none; margin: 0; padding: 0; }
    .qd-row {
      display: grid; grid-template-columns: minmax(10rem, 1.4fr) 4.8rem 8.5rem minmax(9rem, 1.2fr); align-items: baseline;
      gap: 0.25rem 1rem; padding: 0.75rem 0; border-bottom: 1px solid var(--border-subtle); font-size: 0.9rem;
    }
    .qd-co { display: flex; align-items: baseline; gap: 0.6rem; min-width: 0; color: inherit; text-decoration: none; }
    .qd-co:hover .qd-name { color: var(--accent); }
    .qd-ticker { font-weight: 700; min-width: 3.2rem; }
    .qd-name { color: var(--text-secondary); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
    .qd-move { font-weight: 600; font-variant-numeric: tabular-nums; text-align: right; }
    .qd-new, .qd-next { color: var(--text-muted); }
    .qd-top { grid-column: 1 / -1; color: var(--text-secondary); font-size: 0.84rem; text-decoration: none; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; padding-left: 3.8rem; }
    .qd-top:hover { color: var(--accent); text-decoration: underline; }
    .qd-more { display: inline-block; margin-top: 0.7rem; font-size: 0.86rem; }
    @media (max-width: 720px) {
      .qd { padding: 0 1rem; }
      .qd-row { grid-template-columns: 1fr auto; }
      .qd-new, .qd-next { grid-column: 1 / -1; padding-left: 3.8rem; font-size: 0.82rem; }
      .qs-targets, .qx-cols { grid-template-columns: 1fr; }
      .qk-backdrop { padding-top: 6vh; }
      .qp-foot { display: none; }
    }

    /* Compare */
    .qc-head { margin-bottom: 1.2rem; }
    .qc-sub { color: var(--text-muted); margin: 0; max-width: 44rem; }
    .qc-bar { display: flex; flex-wrap: wrap; align-items: center; gap: 0.6rem; padding: 0.9rem 0; border-top: 1px solid var(--border-subtle); border-bottom: 1px solid var(--border-subtle); }
    .qc-chips { display: flex; flex-wrap: wrap; gap: 0.45rem; }
    .qc-chip { display: inline-flex; align-items: center; gap: 0.4rem; padding: 0.3rem 0.3rem 0.3rem 0.7rem; border: 1px solid var(--border-card); border-radius: var(--radius-full); font-weight: 600; font-size: 0.88rem; }
    .qc-chip a { color: var(--text-primary); text-decoration: none; }
    .qc-remove { border: 0; background: transparent; color: var(--text-muted); font-size: 1.05rem; line-height: 1; padding: 0.1rem 0.4rem; border-radius: var(--radius-full); cursor: pointer; }
    .qc-remove:hover { background: var(--bg-hover); color: var(--text-primary); }
    .qc-add { flex: 1 1 14rem; min-width: 12rem; padding: 0.55rem 0.8rem; border: 1px solid var(--border-card); border-radius: var(--radius-lg); background: var(--bg-surface); color: var(--text-primary); font: 400 0.92rem/1.2 var(--font-sans); }
    .qc-tools { display: flex; gap: 0.5rem; margin-left: auto; }
    .qc-tools .qa-btn:disabled { opacity: 0.45; cursor: default; }
    .qc-suggest { display: flex; flex-wrap: wrap; align-items: center; gap: 0.45rem; margin: 0.8rem 0 0; }
    .qc-suggest-label { color: var(--text-muted); font-size: 0.86rem; }
    .qc-empty { color: var(--text-muted); margin: 2rem 0; }
    .qc-chart { margin: 1.8rem 0 0.4rem; }
    .qc-legend { list-style: none; display: flex; flex-wrap: wrap; gap: 0.4rem 1.2rem; margin: 0.4rem 0 0.6rem; padding: 0; font-size: 0.88rem; }
    .qc-legend li { display: inline-flex; align-items: center; gap: 0.4rem; }
    .qc-svg { width: 100%; height: auto; display: block; overflow: visible; }
    .qc-chart { min-width: 0; }
    .qc-tick line { stroke: var(--border-subtle); stroke-width: 1; }
    .qc-tick.is-zero line { stroke: var(--border-card); }
    .qc-tick text, .qc-date { fill: var(--text-muted); font: 12px var(--font-sans); text-anchor: end; }
    .qc-date { text-anchor: start; }
    .qc-date-end { text-anchor: end; }
    .qc-line { fill: none; stroke-width: 2.2; stroke-linejoin: round; stroke-linecap: round; }
    .qc-line-spy { stroke: var(--series-other); stroke-dasharray: 4 4; stroke-width: 1.6; }
    .qc-swatch { width: 0.7rem; height: 0.7rem; border-radius: 3px; display: inline-block; background: var(--series-other); flex: none; }
    .qc-s1 .qc-swatch, .qc-swatch.qc-s1 { background: var(--series-1); } .qc-line.qc-s1 { stroke: var(--series-1); }
    .qc-s2 .qc-swatch { background: var(--series-2); } .qc-line.qc-s2 { stroke: var(--series-2); }
    .qc-s3 .qc-swatch { background: var(--series-3); } .qc-line.qc-s3 { stroke: var(--series-3); }
    .qc-s4 .qc-swatch { background: var(--series-4); } .qc-line.qc-s4 { stroke: var(--series-4); }
    .qc-table-wrap { overflow-x: auto; margin-top: 1.4rem; -webkit-overflow-scrolling: touch; }
    .qc-table { width: 100%; border-collapse: collapse; font-size: 0.9rem; min-width: 32rem; table-layout: fixed; }
    .qc-table th, .qc-table td { padding: 0.7rem 0.8rem 0.7rem 0; border-bottom: 1px solid var(--border-subtle); text-align: left; vertical-align: top; }
    .qc-table tbody th { color: var(--text-muted); font-weight: 500; }
    .qc-table thead th:first-child { width: 11rem; }
    @media (max-width: 720px) { .qc-table thead th:first-child { width: 7.5rem; } .qc-table { min-width: 0; font-size: 0.84rem; } }
    .qc-table td { font-variant-numeric: tabular-nums; }
    .qc-col a { display: inline-flex; align-items: center; gap: 0.4rem; font-weight: 700; font-size: 1rem; color: var(--text-primary); text-decoration: none; }
    .qc-colname { display: block; font-weight: 400; color: var(--text-muted); font-size: 0.8rem; margin-top: 0.15rem; }
    .qc-story a { color: var(--text-primary); text-decoration: none; display: block; line-height: 1.35; }
    .qc-story a:hover { color: var(--accent); text-decoration: underline; }
    .qc-story-date { display: block; color: var(--text-muted); font-size: 0.78rem; margin-top: 0.2rem; }
"""


COMPARE_BODY = """
    <main class="app-main" id="main" tabindex="-1">
      <section class="qc" id="qcRoot" aria-labelledby="qcTitle">
        <header class="qc-head">
          <h1 class="page-title" id="qcTitle">Compare</h1>
          <p class="qc-sub">Up to four companies side by side: how the price moved, their latest results, what's coming up and what's being said. The link keeps the comparison, so you can bookmark it or send it.</p>
        </header>
        <div class="qc-bar">
          <div class="qc-chips" id="qcChips"></div>
          <input class="qc-add" id="qcAdd" type="text" list="qcOptions" aria-label="Add a company to compare" placeholder="Add a company: ticker or name" autocomplete="off" spellcheck="false">
          <datalist id="qcOptions">
            {% for co in watchlist_companies %}<option value="{{ co.symbol }}">{{ co.name }}</option>{% endfor %}
          </datalist>
          <div class="qc-tools">
            <button class="qa-btn" id="qcSend" type="button" title="Send to… (S)">Send to…</button>
            <button class="qa-btn" id="qcCopy" type="button">Copy link</button>
          </div>
        </div>
        <div class="qc-suggest" id="qcSuggest" hidden></div>
        <p class="qc-empty" id="qcEmpty">Pick two or more companies to see them side by side. On any company page, press C to compare it with its peers.</p>
        <section class="qc-chart" id="qcChart" aria-label="Price over 3 months" hidden></section>
        <section id="qcTable" aria-label="Side by side"></section>
      </section>
    </main>
"""


def build_compare_template(shared_css: str, navigation_html: str, shared_js: str, theme_boot_js: str) -> str:
    """compare.html as one Jinja template, from the site's shared pieces (which already carry QUICK_*)."""
    return (
        """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0, maximum-scale=5.0">
  <meta name="description" content="Compare up to four companies side by side: price, results, upcoming dates and top stories.">
  <title>Compare — StockPulse</title>
  <link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E%3Crect width='32' height='32' rx='8' fill='%231d1d1f'/%3E%3Cpath d='M6 19h6l3-9 3 13 2-4h6' fill='none' stroke='%23ffffff' stroke-width='2'/%3E%3C/svg%3E">
  <link rel="manifest" href="/manifest.webmanifest">
  <link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">
  <meta name="theme-color" content="#1d1d1f">
  <script>""" + theme_boot_js + """</script>
  <style>
""" + shared_css + """
  </style>
</head>
<body class="page-compare">
  <div class="app-layout">
    """ + navigation_html + """
""" + COMPARE_BODY + """
  </div>

  <script>
    """ + shared_js + COMPARE_JS + """
  </script>
</body>
</html>
"""
    )


# ---- site/data/quick.json -------------------------------------------------------------------------

def _num(value: Any) -> Optional[float]:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return round(out, 2) if out == out and abs(out) != float("inf") else None


def _series(target: Dict[str, Any], points: int = SERIES_POINTS) -> List[List[Any]]:
    """[[date, percent change]], thinned to about `points` while keeping the first and last day."""
    raw = target.get("series") if isinstance(target, dict) else None
    rows = []
    for pt in raw or []:
        if not isinstance(pt, dict):
            continue
        pct = _num(pt.get("pct_change"))
        if pct is not None and pt.get("date"):
            rows.append([str(pt["date"])[:10], pct])
    if len(rows) <= points:
        return rows
    step = (len(rows) - 1) / (points - 1)
    return [rows[round(i * step)] for i in range(points)]


def quick_data(
    companies: List[Dict[str, Any]],
    stories_by_company: Dict[str, List[Dict[str, Any]]],
    events: List[Dict[str, Any]],
    perf_companies: Dict[str, Any],
    latest_results: Callable[[str, List[Dict[str, Any]]], Optional[Dict[str, Any]]],
    event_kind: Callable[[str], str],
    safe_url: Callable[[Any, str], str],
    today: Optional[date] = None,
) -> Dict[str, Any]:
    """Each company's price, results, next dates and top stories: what the palette, Send to,
    Compare and the digest need. The same for everyone, so nothing about a visitor is in it."""
    today = today or date.today()
    week_ago = (today - timedelta(days=7)).isoformat()
    month_ago = (today - timedelta(days=STORY_DAYS)).isoformat()
    known = {c["symbol"] for c in companies}

    upcoming: Dict[str, List[Dict[str, Any]]] = {}
    for ev in sorted(events or [], key=lambda e: str(e.get("event_date") or "")):
        sym = ev.get("ticker")
        when = str(ev.get("event_date") or "")[:10]
        if sym in known and when >= today.isoformat():
            upcoming.setdefault(sym, []).append(ev)

    out: Dict[str, Any] = {}
    spy: List[List[Any]] = []
    for co in companies:
        sym = co["symbol"]
        perf = perf_companies.get(sym) or {}
        target = perf.get("target") or {}
        if not spy and perf.get("benchmark"):
            spy = _series(perf["benchmark"])
        stories = stories_by_company.get(sym, [])
        own = [it for it in stories if it.get("ticker") == sym and str(it.get("published_date") or "") >= month_ago]
        ranked = sorted(own, key=lambda it: (it.get("score") or 0, str(it.get("published_date") or "")), reverse=True)
        results = latest_results(sym, stories)
        rec: Dict[str, Any] = {
            "s": sym,
            "n": co.get("name") or sym,
            "sec": co.get("macro_sector") or "",
            "px": _num(target.get("latest_price")),
            "m": co.get("move_pct") if isinstance(co.get("move_pct"), (int, float)) else None,
            "vs": _num(perf.get("alpha_vs_spy")) if perf else None,
            "vp": _num(perf.get("alpha_vs_peers")) if perf else None,
            "wk": sum(1 for it in stories if str(it.get("published_date") or "") >= week_ago),
            "ev": [[event_kind(str(ev.get("event_type") or "")), str(ev.get("event_date"))[:10]] for ev in upcoming.get(sym, [])[:EVENTS_AHEAD]],
            "st": [[str(it.get("clean_headline") or it.get("headline") or "")[:HEADLINE_CHARS], safe_url(it.get("url"), ""),
                    str(it.get("published_date") or "")[:10]] for it in ranked[:TOP_STORIES]],
            "pe": [s for s in [str(x).upper() for x in (co.get("competitors") or [])] if s in known and s != sym][:3],
            "ser": _series(target),
        }
        if isinstance(rec["m"], float):
            rec["m"] = round(rec["m"], 2)
        if results:
            rec["res"] = {"p": results["period"], "f": [[f["label"], f["value"], f["change"]] for f in results["figures"]]}
        out[sym] = rec
    return {"d": today.isoformat(), "c": out, "spy": spy}


def write_quick_data(site_dir: str, payload: Dict[str, Any]) -> str:
    path = os.path.join(site_dir, "data", "quick.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))
    return path
