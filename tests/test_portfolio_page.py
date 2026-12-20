"""The Your portfolio page: built from plain script files with no build step, under the same rules as every page."""

import json
import re

import pytest

from pipeline import portfolio_page
from pipeline.db import init_db
from pipeline.portfolio_page import PORTFOLIO_SCRIPTS, portfolio_data, portfolio_scripts
from pipeline.render import SECTOR_METADATA, render_dashboard


@pytest.fixture(scope="module")
def site_dir(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("portfolio")
    db = str(tmp / "t.db")
    init_db(db)
    render_dashboard(output_path=str(tmp / "site" / "index.html"), db_path=db, performance_data={})
    return tmp / "site"


@pytest.fixture(scope="module")
def page(site_dir):
    return (site_dir / "portfolio.html").read_text(encoding="utf-8")


def test_the_page_loads_its_scripts_from_this_site_only(page, site_dir):
    assert "<title>StockPulse — Your portfolio</title>" in page
    # The theme script and the page's data are inline; the shared script and the portfolio's own
    # code are two files on this site, each pinned by its hash.
    loaded = re.findall(r'<script src="([^"]+)" integrity="sha384-[^"]+" crossorigin="anonymous"></script>', page)
    assert [re.sub(r"\.[0-9a-f]{16}\.", ".", u) for u in loaded] == ["/assets/app.js", "/assets/portfolio.js"]
    assert page.count(" src=") == 2 and page.count("<script") == 4
    code = (site_dir / loaded[1].lstrip("/")).read_text(encoding="utf-8")
    assert code == portfolio_scripts()
    for name in PORTFOLIO_SCRIPTS:
        first_line = open(f"pipeline/{name}", encoding="utf-8").readline().strip()
        assert first_line in code and first_line not in page, name
    assert page.index("const PF_DATA") < page.index(loaded[1]), "the data is there before the code runs"
    assert "{% raw %}" not in page and "{%" not in page


def test_page_data_names_the_site_sectors_and_other_share_classes(page):
    data = json.loads(re.search(r"const PF_DATA = (\{.*?\});\n", page).group(1))
    assert data["sectors"] == list(SECTOR_METADATA)
    assert data["other"] == {"GOOG": "GOOGL"}
    nvda = data["companies"]["NVDA"]
    assert "data_center_spending" in nvda["th"] and "datacenter_capex" not in nvda["th"] and "MSFT" in nvda["cu"] and "TSMC" in nvda["su"] and "AMD" in nvda["co"]
    assert len(data["companies"]) >= 100, "every followed company has an entry, even an empty one"


def test_other_tickers_never_shadow_a_listed_company():
    companies = [{"symbol": "AAA", "other_tickers": ["bbb", "CCC", ""]}, {"symbol": "CCC"}, {"symbol": "DDD", "other_tickers": None}]
    data = portfolio_data(companies, ["X"])
    assert data["sectors"] == ["X"] and data["other"] == {"BBB": "AAA"}


def test_only_what_the_watchlist_says_reaches_the_page():
    companies = [
        {"symbol": "AAA", "themes": ["oil"], "macro_sensitivities": ["not used"], "economic_sensitivities": ["inflation"],
         "key_customers": ["bbb", "Outside Co", 7, ""], "key_suppliers": None, "competitors": ["BBB", "ZZZ"]},
        {"symbol": "BBB"},
    ]
    assert portfolio_data(companies, [])["companies"] == {
        "AAA": {"th": ["oil"], "ec": ["inflation"], "cu": ["BBB", "Outside Co"], "co": ["BBB"]},
        "BBB": {},
    }


def test_every_watchlist_company_can_be_picked_and_names_are_escaped(page):
    options = re.findall(r'<option value="([^"]+)">', page)
    assert "NVDA" in options and "BRK-B" in options and len(options) >= 100
    assert "Johnson &amp; Johnson" in page


@pytest.mark.parametrize("banned", ["{% endraw %}", "</script>", "<!-- x"])
def test_a_script_that_could_end_its_block_is_refused(tmp_path, monkeypatch, banned):
    (tmp_path / "bad.js").write_text(f"const x = '{banned}';", encoding="utf-8")
    monkeypatch.setattr(portfolio_page, "_HERE", str(tmp_path))
    with pytest.raises(ValueError):
        portfolio_page._script("bad.js")


def test_the_scripts_build_the_page_without_innerhtml():
    script = portfolio_scripts()
    for unsafe in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
        assert unsafe not in script, unsafe
    assert "textContent" in script


def test_the_page_is_in_the_menu_the_phone_tab_bar_and_on_home(tmp_path):
    from pipeline.render import INDEX_TEMPLATE, NAVIGATION_LAYOUT_HTML
    side = NAVIGATION_LAYOUT_HTML[NAVIGATION_LAYOUT_HTML.index('class="sidebar-nav"'):NAVIGATION_LAYOUT_HTML.index('class="sidebar-footer"')]
    links = re.findall(r'<a href="([a-z]+\.html)" class="nav-link', side)
    assert links[:2] == ["index.html", "portfolio.html"], "second in the menu, after Home"
    assert "calendar.html" in links, "Calendar stays in the menu"
    bottom = NAVIGATION_LAYOUT_HTML[NAVIGATION_LAYOUT_HTML.index('class="mobile-bottom-nav"'):]
    tabs = re.findall(r'<a href="([a-z]+\.html)" class="mobile-tab-link', bottom)
    assert tabs == ["index.html", "portfolio.html", "moves.html", "company.html", "news.html"], "five tabs fit a phone"
    assert 'href="portfolio.html"' in INDEX_TEMPLATE[INDEX_TEMPLATE.index('class="hero-copy"'):INDEX_TEMPLATE.index('id="heroOrbitStage"')]


def test_the_menu_marks_the_page_as_open(page):
    assert re.search(r'<a href="portfolio\.html" class="nav-link[a-z -]* active"', page)
    assert re.search(r'<a href="portfolio\.html" class="mobile-tab-link active"', page)


def test_following_from_the_page_shares_companies_not_amounts():
    script = portfolio_scripts()
    body = script[script.index("function pfFollowHeld()"):script.index("function pfEditOne(")]
    assert "updateFollowState({ symbols:" in body
    for field in (".sh", ".usd", ".paid", ".bought"):
        assert field not in body, field


def test_every_theme_is_shared_and_has_plain_words():
    import yaml
    companies = yaml.safe_load(open("data/watchlist.yaml", encoding="utf-8"))["tickers"]
    holders = {}
    for co in companies:
        themes = co.get("themes") or []
        assert len(themes) == len(set(themes)), co["symbol"]
        for theme in themes:
            holders.setdefault(theme, []).append(co["symbol"])
    source = open("pipeline/portfolio_xray.js", encoding="utf-8").read()
    block = re.search(r"const THEME_WORDS = \{(.*?)\n\};", source, re.S).group(1)
    words = dict(re.findall(r"^\s*(\w+): '([^']+)',$", block, re.M))
    assert set(holders) == set(words), "a theme without plain words, or words for a theme nobody has"
    for theme, symbols in holders.items():
        assert len(symbols) >= 2, f"{theme} is on one company only, so it can never be a shared bet"
    assert sum(1 for co in companies if co.get("themes")) >= 80


def test_every_element_the_returns_and_account_scripts_use_is_on_the_page(page):
    for name in ("portfolio_trades.js", "portfolio_account.js"):
        code = open(f"pipeline/{name}", encoding="utf-8").read()
        for element_id in set(re.findall(r"getElementById\('([A-Za-z]+)'\)", code)):
            assert f'id="{element_id}"' in page, (name, element_id)
    assert 'data-view="returns" aria-pressed="false">Returns<' in page and len(re.findall(r'<section[^>]* data-in="returns"', page)) == 3


def test_sign_in_is_a_plain_link_and_the_account_box_starts_hidden(page):
    # The page can't post a form (form-action 'none'), so signing in is a link to the site's own route,
    # and nothing about accounts shows until the site says they're turned on.
    assert '<div class="pf-account" id="pfAccount" hidden>' in page
    assert "href: '/api/auth/google'" in portfolio_scripts()
    assert "accounts.google.com" not in portfolio_scripts()
