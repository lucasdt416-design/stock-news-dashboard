"""Keyboard and screen-reader basics on every page: a skip link, one main landmark, headings in order."""

import re

import pytest

from pipeline.db import init_db
from pipeline.render import render_dashboard


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("keys")
    db = str(tmp / "t.db")
    init_db(db)
    render_dashboard(output_path=str(tmp / "site" / "index.html"), db_path=db, performance_data={})
    return tmp / "site"


@pytest.mark.parametrize("page", ["index", "news", "moves", "calendar", "economic", "company", "analytics", "settings",
                                  "portfolio", "about", "compare", "company-nvda"])
def test_a_skip_link_leads_to_the_page(site, page):
    html = (site / f"{page}.html").read_text(encoding="utf-8")
    body = html[html.index("<body"):]
    first_link = re.search(r"<a\b[^>]*>", body).group(0)
    assert 'class="skip-link" href="#main"' in first_link, "the first thing a keyboard reaches"
    assert html.count('id="main"') == 1 and '<main class="app-main" id="main" tabindex="-1">' in html


@pytest.mark.parametrize("page", ["company-nvda", "company-aapl", "analytics", "economic"])
def test_headings_never_skip_a_level(site, page):
    html = (site / f"{page}.html").read_text(encoding="utf-8")
    levels = [int(n) for n in re.findall(r"<h([1-6])\b", html)]
    assert levels.count(1) == 1, page
    assert all(b <= a + 1 for a, b in zip(levels, levels[1:])), (page, levels)
