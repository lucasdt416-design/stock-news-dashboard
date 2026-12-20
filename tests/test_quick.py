"""Quick actions: the palette, shortcuts, Send to, Compare and the Home digest (pipeline/quick.py).

The logic is tested in Node (tests/node/quick.test.mjs) and in a real browser by
scripts/check_quick.py. These tests cover the data file, the Compare page and the rules every
page script keeps: nothing about a visitor leaves the browser, and nothing outside is loaded."""

import json
import re
from datetime import date

import pytest

from pipeline import quick
from pipeline.db import init_db
from pipeline.render import (
    COMPARE_TEMPLATE, SHARED_CSS, SHARED_MOBILE_JS, _event_kind, _latest_results, _safe_url, render_dashboard,
)
from site_pages import page_text

TODAY = date(2026, 12, 4)


def _series(n, last):
    return [{"date": f"2026-10-{(i % 28) + 1:02d}", "pct_change": round(last * i / (n - 1), 2), "close": 1} for i in range(n)]


def _story(uid, ticker, day, score, headline=None, url="https://example.com/x", **extra):
    return {"item_uid": uid, "ticker": ticker, "published_date": day, "score": score,
            "clean_headline": headline or f"{ticker} story {uid}", "url": url, "source": "news_media", **extra}


COMPANIES = [
    {"symbol": "NVDA", "name": "NVIDIA Corporation", "macro_sector": "Technology", "move_pct": -17.0912,
     "competitors": ["AMD", "INTC", "TSMC"]},
    {"symbol": "AMD", "name": "Advanced Micro Devices", "macro_sector": "Technology", "move_pct": None},
]
PERF = {"NVDA": {"target": {"latest_price": "157.22", "series": _series(60, -17.09)}, "alpha_vs_spy": -13.45,
                 "alpha_vs_peers": "-36.7", "benchmark": {"series": _series(60, -3.6)}}}
STORIES = {
    "NVDA": [
        _story("a", "NVDA", "2026-12-03", 9.0),
        _story("b", "NVDA", "2026-12-01", 5.0, url="javascript:alert(1)"),
        _story("c", "NVDA", "2026-10-01", 10.0),                 # older than the feed: not a top story
        _story("d", "AMD", "2026-12-02", 9.5),                  # mentions NVDA but is AMD's
        _story("e", "NVDA", "2026-11-20", 7.0),
        _story("f", "NVDA", "2026-11-19", 6.0),
    ],
}
EVENTS = [
    {"ticker": "NVDA", "event_date": "2026-12-01", "event_type": "Earnings Call"},     # past
    {"ticker": "NVDA", "event_date": "2026-12-20", "event_type": "Dividend"},
    {"ticker": "NVDA", "event_date": "2026-12-10", "event_type": "Earnings Call"},
    {"ticker": "NVDA", "event_date": "2027-01-10", "event_type": "SEC Deadline"},
    {"ticker": "ZZZ", "event_date": "2026-12-10", "event_type": "Earnings Call"},      # not listed
]


@pytest.fixture(scope="module")
def data():
    return quick.quick_data(COMPANIES, STORIES, EVENTS, PERF, _latest_results, _event_kind, _safe_url, today=TODAY)


def test_each_company_gets_its_facts(data):
    nvda = data["c"]["NVDA"]
    assert data["d"] == "2026-12-04"
    assert (nvda["s"], nvda["n"], nvda["sec"]) == ("NVDA", "NVIDIA Corporation", "Technology")
    assert nvda["px"] == 157.22 and nvda["m"] == -17.09 and nvda["vs"] == -13.45 and nvda["vp"] == -36.7
    assert nvda["wk"] == 3, "stories from the last 7 days, the company's own and ones that mention it"


def test_top_stories_are_its_own_recent_best_with_safe_links(data):
    top = data["c"]["NVDA"]["st"]
    assert [s[0] for s in top] == ["NVDA story a", "NVDA story e", "NVDA story f"]
    assert all(s[1] in ("", "https://example.com/x") for s in top)
    rendered = quick.quick_data(COMPANIES, {"NVDA": [STORIES["NVDA"][1]]}, [], PERF, _latest_results, _event_kind, _safe_url, today=TODAY)
    assert rendered["c"]["NVDA"]["st"][0][1] == "", "a javascript: link never reaches the file"


def test_next_dates_are_upcoming_only_soonest_first(data):
    assert data["c"]["NVDA"]["ev"] == [["Earnings call", "2026-12-10"], ["Dividend", "2026-12-20"]]
    assert data["c"]["AMD"]["ev"] == []


def test_peers_are_companies_the_site_lists(data):
    assert data["c"]["NVDA"]["pe"] == ["AMD"]


def test_chart_series_are_thinned_but_keep_the_ends(data):
    ser = data["c"]["NVDA"]["ser"]
    assert len(ser) == quick.SERIES_POINTS
    assert ser[0][1] == 0.0 and ser[-1][1] == -17.09
    assert len(data["spy"]) == quick.SERIES_POINTS and data["spy"][-1][1] == -3.6
    assert data["c"]["AMD"]["ser"] == [] and data["c"]["AMD"]["m"] is None and data["c"]["AMD"]["px"] is None


def test_results_come_from_the_filing_reader():
    filing = {"item_uid": "r", "ticker": "NVDA", "source": "sec_edgar", "form_or_type": "10-Q", "published_date": "2026-11-20",
              "summary": "Quarter ended Oct 26, 2026: revenue $57.0 billion, up 62%; net income $31.9 billion, up 65%.",
              "clean_headline": "NVIDIA files its quarterly report", "url": "https://sec.gov/x", "score": 8}
    d = quick.quick_data(COMPANIES, {"NVDA": [filing]}, [], {}, _latest_results, _event_kind, _safe_url, today=TODAY)
    res = d["c"]["NVDA"].get("res")
    expected = _latest_results("NVDA", [filing])
    if expected:
        assert res["p"] == expected["period"]
        assert res["f"][0][:2] == [expected["figures"][0]["label"], expected["figures"][0]["value"]]
    else:
        assert res is None


def test_the_file_is_the_same_for_everyone():
    """It is built only from public data: no field for anything a visitor did."""
    d = quick.quick_data(COMPANIES, STORIES, EVENTS, PERF, _latest_results, _event_kind, _safe_url, today=TODAY)
    keys = {k for rec in d["c"].values() for k in rec}
    assert keys <= {"s", "n", "sec", "px", "m", "vs", "vp", "wk", "ev", "st", "pe", "ser", "res"}


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("quick")
    db = str(tmp / "t.db")
    init_db(db)
    render_dashboard(output_path=str(tmp / "out" / "index.html"), db_path=db, performance_data={})
    return tmp / "out"


def test_compare_page_and_data_file_are_written(site):
    assert (site / "compare.html").exists()
    payload = json.loads((site / "data" / "quick.json").read_text(encoding="utf-8"))
    assert set(payload) == {"d", "c", "spy"} and len(payload["c"]) > 50
    headers = (site / "_headers").read_text(encoding="utf-8")
    assert "\n/compare\n" in headers and "\n/compare.html\n" in headers


def test_compare_page_has_its_controls_and_no_chart_library(site):
    html = (site / "compare.html").read_text(encoding="utf-8")
    for el in ('id="qcRoot"', 'id="qcAdd"', 'id="qcOptions"', 'id="qcSend"', 'id="qcCopy"', 'id="qcChart"', 'id="qcTable"'):
        assert el in html, el
    assert 'value="NVDA"' in html, "the add box suggests every listed company"
    assert "cdn.jsdelivr.net" not in html, "the chart is drawn as SVG, so the page needs no outside script"
    assert "const QuickCompare" in html and "const QuickCompare" not in (site / "index.html").read_text(encoding="utf-8")


@pytest.mark.parametrize("page", ["index", "news", "calendar", "company-nvda", "portfolio", "compare"])
def test_every_page_has_the_palette(site, page):
    html = page_text(site / f"{page}.html")
    assert "const QuickLogic" in html and "const Quick =" in html and ".qk-dialog" in html


def test_scripts_fetch_only_the_shared_file_and_name_no_outside_address():
    code = "".join(quick._script(n) for n in quick.QUICK_SCRIPTS + quick.COMPARE_SCRIPTS)
    assert re.findall(r"fetch\(\s*'([^']+)'", code) == ["data/quick.json"]
    assert "XMLHttpRequest" not in code and "sendBeacon" not in code and "WebSocket" not in code
    assert not re.search(r"https?://", code.replace("http://www.w3.org/2000/svg", ""))
    assert "eval(" not in code and "new Function" not in code
    # Markup the scripts build never carries inline handlers or style attributes (the CSP would block them).
    assert not re.search(r"\son[a-z]+=", code) and " style=" not in code


def test_scripts_cannot_end_their_blocks():
    for name in quick.QUICK_SCRIPTS + quick.COMPARE_SCRIPTS:
        quick._script(name)  # raises if a file could end the raw block or the <script> block
    assert SHARED_MOBILE_JS.count("{% raw %}") == SHARED_MOBILE_JS.count("{% endraw %}") >= 1
    assert "{% raw %}" in COMPARE_TEMPLATE


def test_the_old_shortcut_is_gone_and_the_palette_owns_it():
    assert "Single Universal" not in SHARED_MOBILE_JS
    assert SHARED_MOBILE_JS.count("e.key.toLowerCase() === 'k'") == 1


def test_styles_use_the_site_tokens():
    css = quick.QUICK_CSS
    assert css in SHARED_CSS
    # Colours come from the palette's custom properties, so light and dark both work.
    assert not re.search(r"#[0-9a-fA-F]{3,6}\b", css)
