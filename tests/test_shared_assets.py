"""Every page loads the shared styles and script from two cached files instead of carrying them inline."""

import base64
import hashlib
import re

import pytest

from pipeline.db import init_db
from pipeline.render import SHARED_CSS, _move_script_to_file, _use_shared_files, render_dashboard

LINKED = re.compile(r'(?:src|href)="(/assets/[^"]+)" integrity="(sha384-[^"]+)" crossorigin="anonymous"')


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("assets")
    db = str(tmp / "t.db")
    init_db(db)
    render_dashboard(output_path=str(tmp / "site" / "index.html"), db_path=db, performance_data={})
    return tmp / "site"


def test_every_page_links_the_same_shared_files_pinned_by_their_hash(site):
    pages = sorted(site.glob("*.html"))
    assert len(pages) > 100, "the company pages are there too"
    shared = None
    for page in pages:
        html = page.read_text(encoding="utf-8")
        links = dict(LINKED.findall(html))
        common = {url: sri for url, sri in links.items() if not url.startswith("/assets/portfolio.")}
        assert sorted(re.sub(r"\.[0-9a-f]{16}\.", ".", u) for u in common) == ["/assets/app.js", "/assets/site.css"], page.name
        shared = shared or common
        assert common == shared, f"{page.name} links other copies"
        # None of the shared stylesheet is still in the page itself.
        assert SHARED_CSS[:2000] not in html, page.name
    for url, sri in shared.items():
        data = (site / url.lstrip("/")).read_bytes()
        assert sri == "sha384-" + base64.b64encode(hashlib.sha384(data).digest()).decode()
        assert url.split(".")[-2] == hashlib.sha256(data).hexdigest()[:16], "the name changes with the contents"


def test_pages_are_far_smaller(site):
    # Each company page used to carry about 220 KB of shared styles and script.
    assert max((site / name).stat().st_size for name in ("about.html", "news.html", "company-nvda.html")) < 60_000
    assert (site / "portfolio.html").stat().st_size < 150_000


def test_the_shared_files_are_cached_for_good_and_pages_are_not(site):
    headers = (site / "_headers").read_text(encoding="utf-8")
    assert "/assets/*\n  Cache-Control: public, max-age=31536000, immutable\n" in headers
    assert "/sw.js\n  Cache-Control: no-cache\n" in headers


def test_a_new_render_clears_the_old_files(tmp_path):
    db = str(tmp_path / "t.db")
    init_db(db)
    out = tmp_path / "site" / "index.html"
    (tmp_path / "site" / "assets").mkdir(parents=True)
    old = tmp_path / "site" / "assets" / "app.0000000000000000.js"
    old.write_text("old", encoding="utf-8")
    render_dashboard(output_path=str(out), db_path=db, performance_data={})
    names = sorted(p.name for p in (tmp_path / "site" / "assets").iterdir())
    assert old.name not in names
    assert [re.sub(r"\.[0-9a-f]{16}\.", ".", n) for n in names] == ["app.js", "portfolio.js", "site.css"]


def test_a_page_without_the_shared_text_is_left_as_it_is():
    page = "<style>\nbody{}\n</style><script>\nother()\n</script>"
    assert _use_shared_files(page, "x{}", "/assets/site.css", "shared()", "/assets/app.js") == page
    twice = "<script>shared()</script><script>shared()</script>"
    assert _use_shared_files(twice, "", "/assets/site.css", "shared()", "/assets/app.js") == twice
    assert _move_script_to_file(twice, "shared()", "/assets/x.js") == twice
    assert _move_script_to_file(page, "", "/assets/x.js") == page


def test_scripts_keep_running_in_the_same_order():
    page = "<script>\n    shared();\n    mine();\n  </script>"
    out = _use_shared_files(page, "", "/assets/site.css", "shared();", "/assets/app.js")
    assert out.index('src="/assets/app.js"') < out.index("mine();")
    assert re.search(r'<script src="/assets/app.js" integrity="sha384-[^"]+" crossorigin="anonymous"></script>\s*<script>\s*mine\(\);\s*</script>', out)
    split = _move_script_to_file("<script>\n  const DATA = 1;\n  big();\n</script>", "big();", "/assets/big.js")
    assert split.index("const DATA = 1;") < split.index('src="/assets/big.js"')
    assert "<script>\n\n</script>" not in split and not re.search(r"<script>\s*</script>", split)
