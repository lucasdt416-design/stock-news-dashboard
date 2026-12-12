"""'Ask about your stocks': the API key stays on the server, and the page and data carry what they should."""
import json
import re
from pathlib import Path

from pipeline.portfolio_page import PORTFOLIO_BODY, brief_data, portfolio_scripts

ROOT = Path(__file__).resolve().parent.parent


def test_the_key_is_only_ever_read_on_the_server():
    # Only the shared ask code reads the secret, and only to put it in the request header.
    readers = [p for p in (ROOT / "functions").rglob("*.js") if "env.ANTHROPIC_API_KEY" in p.read_text(encoding="utf-8")]
    assert readers == [ROOT / "functions" / "_shared" / "ask.js"], readers
    code = readers[0].read_text(encoding="utf-8")
    assert code.count("env.ANTHROPIC_API_KEY") == 3  # two checks that it's set, and the header
    assert '"x-api-key": env.ANTHROPIC_API_KEY' in code
    # Nothing in the browser's code, the page or the repository's files names the key or holds one.
    for text in (portfolio_scripts(), PORTFOLIO_BODY):
        assert "ANTHROPIC" not in text and "anthropic.com" not in text
    for path in ROOT.rglob("*"):
        if path.is_file() and ".git" not in path.parts and path.suffix in {".js", ".py", ".html", ".json", ".yml", ".yaml", ".toml", ".md", ".mjs"}:
            text = path.read_text(encoding="utf-8", errors="ignore")
            assert not re.search(r"sk-ant-(?:api|admin)\d", text), path
    # The daily run doesn't handle it: it lives only in Cloudflare.
    workflow = (ROOT / ".github" / "workflows" / "daily-run.yml").read_text(encoding="utf-8")
    assert "ANTHROPIC" not in workflow


def test_the_rendered_site_never_carries_the_key(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-should-never-appear-0123456789")
    from pipeline.render import render_dashboard
    out = tmp_path / "site" / "index.html"
    render_dashboard(output_path=str(out), db_path=str(tmp_path / "t.db"), performance_data={})
    for path in (tmp_path / "site").rglob("*"):
        if path.is_file():
            data = path.read_bytes()
            assert b"sk-ant" not in data and b"ANTHROPIC_API_KEY" not in data, path
    page = (tmp_path / "site" / "portfolio.html").read_text(encoding="utf-8")
    assert page.count('id="pfAsk"') == 1 and page.count('id="pfArticle"') == 1


def test_brief_carries_company_names_for_the_topic_check():
    brief = brief_data([], [], None, "2026-12-12", names={"NVDA": "NVIDIA Corporation", "KO": "Coca-Cola", "": "x"})
    assert brief["names"] == {"KO": "Coca-Cola", "NVDA": "NVIDIA Corporation"}
    assert "names" not in brief_data([], [], None, "2026-12-12")
    json.dumps(brief)


def test_the_box_says_what_is_sent_and_that_it_is_not_advice():
    box = PORTFOLIO_BODY[PORTFOLIO_BODY.index('id="pfAsk"'):]
    box = box[:box.index("</section>")]
    for words in ("Claude, an AI from Anthropic", "can be wrong", "aren’t financial advice",
                  "not how many or what you paid", "doesn’t keep your questions", 'maxlength="400"'):
        assert words in box, words


def test_the_daily_article_calls_claude_only_through_the_shared_ask_code():
    code = (ROOT / "functions" / "_shared" / "article.js").read_text(encoding="utf-8")
    assert 'import { callClaude, replyText } from "./ask.js";' in code
    assert "fetch(" not in code.replace("fetchImpl = fetch", "") and "env.ANTHROPIC" not in code
