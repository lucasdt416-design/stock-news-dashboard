"""The About page: why the site exists, not advice, and a privacy note that matches what the code does."""

import re
from urllib.parse import urlparse

from pipeline.db import init_db
from pipeline.render import ABOUT_TEMPLATE, NAVIGATION_LAYOUT_HTML, SHARED_MOBILE_JS, render_dashboard


def _templates():
    from pipeline import render
    return {name: value for name, value in vars(render).items() if name.endswith("_TEMPLATE") and isinstance(value, str)}


def test_linked_once_from_the_menu_not_a_footer_on_every_page():
    assert NAVIGATION_LAYOUT_HTML.count('href="about.html"') == 1
    assert 'href="about.html"' in NAVIGATION_LAYOUT_HTML[NAVIGATION_LAYOUT_HTML.index('class="sidebar-footer"'):]
    bottom = NAVIGATION_LAYOUT_HTML[NAVIGATION_LAYOUT_HTML.index('class="mobile-bottom-nav"'):]
    assert "about.html" not in bottom
    for name, template in _templates().items():
        assert "<footer" not in template, name


def test_it_says_it_is_not_advice():
    assert "Not investment advice" in ABOUT_TEMPLATE
    assert "It doesn't claim the story caused the move." in ABOUT_TEMPLATE


def test_the_privacy_note_matches_the_code():
    code = "".join(_templates().values()) + SHARED_MOBILE_JS
    assert "document.cookie" not in code, "the page says there are no cookies"
    for tracker in ("googletagmanager", "google-analytics", "plausible", "segment.com", "facebook.net"):
        assert tracker not in code, tracker
    # Every outside host a page can load from is named on the About page.
    hosts = {urlparse(u).netloc for u in re.findall(r'src="(https://[^"]+)"', code)}
    named = {"cdn.jsdelivr.net": "jsDelivr"}
    for host in hosts:
        assert named.get(host) and named[host] in ABOUT_TEMPLATE, host
    # What is kept in the browser is what the page lists.
    keys = set(re.findall(r"stockpulse_[a-z_]+", code))
    assert keys <= {"stockpulse_follow", "stockpulse_reading", "stockpulse_theme", "stockpulse_recently_viewed",
                    "stockpulse_last_visit", "stockpulse_prev_visit", "stockpulse_probe",
                    "stockpulse_portfolio", "stockpulse_prices", "stockpulse_brief_seen",
                    # Returns and the optional account (pipeline/portfolio_trades.js, portfolio_account.js)
                    "stockpulse_trades", "stockpulse_sync",
                    # The morning recap: only the day it was last opened (pipeline/portfolio_recap.js)
                    "stockpulse_recap_seen",
                    # Phone and browser alerts: the tickers last sent (pipeline/portfolio_alerts.js)
                    "stockpulse_alerts",
                    # Quick actions (pipeline/quick_ui.js)
                    "stockpulse_resume", "stockpulse_restore", "stockpulse_company_tab", "stockpulse_send_last",
                    "stockpulse_lookup"}, keys - {"x"}
    for words in ("companies you follow", "what you've read", "your theme", "viewed recently",
                  "stocks you hold", "prices fetched for them", "last marked the Briefing read",
                  "the page you were last on", "the tab you last opened", "where you last used Send to",
                  "The trades you log", "keep this browser in step with an account", "The morning recap",
                  "If you turn on phone or browser alerts", "the tickers it last sent",
                  "Ask about your stocks", "sent to Anthropic", "We don’t keep your questions",
                  "Your daily article", "deleting your account clears it"):
        assert words in ABOUT_TEMPLATE, words


def test_the_portfolio_note_says_what_is_and_is_not_sent():
    from pipeline.portfolio_page import PORTFOLIO_BODY, portfolio_scripts
    # The page and the About page tell the same story: holdings stay put, a ticker we don't list is sent.
    for text in (ABOUT_TEMPLATE, PORTFOLIO_BODY):
        assert "not how much you hold" in text
    assert "Unless you sign in, your holdings and trades are kept in this browser and never sent to us" in PORTFOLIO_BODY
    assert "not advice" in PORTFOLIO_BODY
    # The only requests the page makes are to this site: its price files, its two lookup functions
    # and, for someone who signs in, the account functions.
    script = portfolio_scripts()
    targets = set(re.findall(r"fetch\(\s*'([^']+)'", script))
    assert targets == {"data/prices/index.json", "data/prices/", "data/brief.json", "/api/history?ticker=", "/api/lookup?q="}, targets
    account = set(re.findall(r"acCall\(\s*'([^']+)'", script))
    assert account == {"/api/account", "/api/portfolio", "/api/auth/logout", "/api/calendar", "/api/alerts", "/api/ask", "/api/article"}, account
    # The calendar link carries no holdings: it's made and turned off with empty requests.
    for call in re.findall(r"acCall\('/api/calendar'[^)]*\)", script):
        assert "body" not in call, call
    assert script.count("fetch(") == len(re.findall(r"fetch\(\s*'", script)) + 1, "the one other fetch is acCall's"
    # (The SVG namespace is a name for drawing the charts, not an address anything is fetched from.)
    assert not re.search(r"https?://", script.replace("http://www.w3.org/2000/svg", "")), "the page's scripts name no outside address"
    # Only the ticker goes into a request: no shares, dollars, dates or costs.
    for call in re.findall(r"fetch\(([^;]+);", script):
        assert not re.search(r"\.(sh|usd|paid|bought)\b|holdings", call), call


def test_holdings_only_leave_the_browser_for_a_signed_in_save():
    from pipeline.portfolio_page import portfolio_scripts
    script = portfolio_scripts()
    # The one request that carries holdings or trades is the save to your own account,
    # and it is only made after the account says you are signed in.
    sends = re.findall(r"acCall\('/api/portfolio', \{[^}]*method: 'PUT'", script)
    assert len(sends) == 1, sends
    push = script[script.index("async function acPush"):]
    push = push[:push.index("\n}\n")]
    assert "ACCT.signedIn" in push, "nothing is sent unless you're signed in"
    about = ABOUT_TEMPLATE
    assert "If you sign in with Google" in about and "optional" in about
    assert "Delete my account" in about and "Delete my account" in script
    assert "anyone with the link can see which stocks you hold" in about
    assert "The morning recap is worked out in your browser" in about
    assert "the calendar link included" in about


def test_alerts_send_only_tickers_and_the_device_address():
    from pipeline.portfolio_page import PORTFOLIO_BODY, portfolio_scripts
    script = portfolio_scripts()
    alerts = script[script.index("const ALERTS_KEY"):]
    # Every request alerts make goes through alPost or acCall, to the two alerts functions only.
    assert set(re.findall(r"alPost\('([^']+)'", alerts)) == {"/api/alerts", "/api/alerts-test"}
    assert "fetch(" not in alerts
    # What's sent: the browser's subscription and the tickers, which are company tickers only.
    sync = alerts[alerts.index("async function alSync"):]
    sync = sync[:sync.index("\n}\n")]
    assert "Object.assign(sub.toJSON(), { tickers })" in sync
    picked = alerts[alerts.index("function alTickers"):]
    picked = picked[:picked.index("\n}\n")]
    assert not re.search(r"\.(sh|usd|paid|bought)\b", picked), picked
    # Turning off and testing send only the address and the device's auth secret.
    for name in ("async function alOff", "async function alTest"):
        part = alerts[alerts.index(name):]
        part = part[:part.index("\n}\n")]
        assert "keys: { auth:" in part and "tickers" not in part, name
    for text in (ABOUT_TEMPLATE, PORTFOLIO_BODY):
        assert "push service" in text
    assert "never how many shares or what you paid" in PORTFOLIO_BODY


def test_asking_sends_only_the_question():
    from pipeline.portfolio_page import PORTFOLIO_BODY, portfolio_scripts
    script = portfolio_scripts()
    ask = script[script.index("const ASK = "):]
    if "const ART = " in ask:
        ask = ask[:ask.index("const ART = ")]
    # One request with a body: the question, to this site's own /api/ask. Holdings aren't in it;
    # the server reads the saved tickers itself.
    assert set(re.findall(r"acCall\('([^']+)'", ask)) == {"/api/ask"}
    assert "fetch(" not in ask
    assert ask.count("JSON.stringify(") == 1 and "JSON.stringify({ question })" in ask
    assert not re.search(r"\.(sh|usd|paid|bought)\b|holdings|PF\.", ask)
    # Answers are shown as text, never as HTML, and nothing about asking is kept in the browser.
    assert "innerHTML" not in ask and "localStorage" not in ask
    # An off-topic question only ever shows the site's own fixed words.
    assert "askSay('This only answers questions about stocks.')" in ask
    for text in (ABOUT_TEMPLATE, PORTFOLIO_BODY):
        assert "Anthropic" in text and "not how many or what you paid" in text


def test_the_shared_recap_never_carries_dollar_amounts():
    from pipeline.portfolio_page import portfolio_scripts
    script = portfolio_scripts()
    # What can leave the page when someone shares: the picture and the text.
    draw = script[script.index("function rcDraw"):]
    draw = draw[:draw.index("\n}\n")]
    text = script[script.index("  function asText(recap)"):]
    text = text[:text.index("\n  }\n")]
    for part in (draw, text):
        assert not re.search(r"\.change\b|\.value\b|pfMoney|rcMoney", part), part[:80]
    # The recap sends nothing: it reads prices the page already fetches, plus the two index funds by ticker.
    recap = script[script.index("const RECAP_SEEN_KEY"):script.index("const ALERTS_KEY")]
    assert "fetch(" not in recap and "acCall(" not in recap


def test_every_source_is_credited():
    for source in ("EDGAR", "Finnhub", "Yahoo Finance", "FRED", "Bureau of Labor Statistics",
                   "Energy Information Administration", "Gemini", "newsroom feed"):
        assert source in ABOUT_TEMPLATE, source


def test_the_about_page_renders(tmp_path):
    db = str(tmp_path / "t.db")
    init_db(db)
    out = tmp_path / "site" / "index.html"
    render_dashboard(output_path=str(out), db_path=db, performance_data={})
    about = (out.parent / "about.html").read_text(encoding="utf-8")
    assert '<a class="sidebar-about active" href="about.html"' in about
    assert '<a class="sidebar-about" href="about.html"' in out.read_text(encoding="utf-8")


def test_the_daily_article_sends_nothing_but_asks_to_write_it():
    from pipeline.portfolio_page import PORTFOLIO_BODY, portfolio_scripts
    script = portfolio_scripts()
    art = script[script.index("const ART = "):]
    # Only this site's /api/article, with an empty body: the server reads the saved tickers itself.
    assert set(re.findall(r"acCall\('([^']+)'", art)) == {"/api/article"}
    assert "fetch(" not in art and "JSON.stringify(" not in art and "body: '{}'" in art
    assert not re.search(r"\.(sh|usd|paid|bought|holdings)\b|PF\.", art)
    # Shown as text, never as HTML, and nothing about it is kept in the browser.
    assert "innerHTML" not in art and "localStorage" not in art
    box = PORTFOLIO_BODY[PORTFOLIO_BODY.index('id="pfArticle"'):]
    box = box[:box.index("</section>")]
    for words in ("Claude, an AI from Anthropic", "can be wrong", "isn’t financial advice",
                  "not how many or what you paid", "deleting your account clears it"):
        assert words in box, words
