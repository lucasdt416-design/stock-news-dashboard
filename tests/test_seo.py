"""Search metadata, robots.txt and sitemap.xml added to the built site by pipeline/seo.py."""

import datetime as dt
import json
import re
import xml.etree.ElementTree as ET

from pipeline import seo

PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="description" content="{desc}">
  <title>{title}</title>
  <script>var x = 1;</script>
</head>
<body><a href="news.html">Feed</a></body>
</html>
"""


def _write(site, fname, title, desc="A page."):
    (site / fname).write_text(PAGE.format(title=title, desc=desc), encoding="utf-8")


def _build(tmp_path):
    site = tmp_path / "site"
    site.mkdir()
    _write(site, "index.html", "StockPulse: keeping you informed")
    _write(site, "news.html", "StockPulse — The feed")
    _write(site, "settings.html", "StockPulse — Your feed")
    _write(site, "company-brk-b.html", "Berkshire Hathaway &amp; Co (BRK.B) — StockPulse")
    listed = seo.apply_seo(str(site), today=dt.date(2026, 12, 4))
    return site, listed


def _json_ld(doc):
    m = re.search(r'<script type="application/ld\+json">(.*?)</script>', doc, re.S)
    return json.loads(m.group(1)) if m else None


def test_pages_get_canonical_open_graph_and_twitter_tags(tmp_path):
    site, _ = _build(tmp_path)
    doc = (site / "news.html").read_text(encoding="utf-8")
    assert '<link rel="canonical" href="https://stock-news-dashboard.pages.dev/news">' in doc
    assert '<meta property="og:image" content="https://stock-news-dashboard.pages.dev/og-image.png">' in doc
    assert '<meta name="twitter:card" content="summary_large_image">' in doc
    assert "<title>Stock news feed ranked by importance | StockPulse</title>" in doc
    assert doc.count("<title>") == 1 and doc.count('name="description"') == 1
    # Everything lands inside <head>.
    head = doc.split("</head>")[0]
    assert 'property="og:title"' in head and 'rel="canonical"' in head


def test_home_has_website_structured_data(tmp_path):
    site, _ = _build(tmp_path)
    data = _json_ld((site / "index.html").read_text(encoding="utf-8"))
    types = {node["@type"] for node in data["@graph"]}
    assert types == {"WebSite", "WebApplication"}
    assert 'href="https://stock-news-dashboard.pages.dev/"' in (site / "index.html").read_text(encoding="utf-8")


def test_company_page_names_the_company_and_ticker(tmp_path):
    site, _ = _build(tmp_path)
    doc = (site / "company-brk-b.html").read_text(encoding="utf-8")
    data = _json_ld(doc)
    assert data["about"] == {"@type": "Corporation", "name": "Berkshire Hathaway & Co", "tickerSymbol": "BRK.B"}
    assert "<title>Berkshire Hathaway &amp; Co (BRK.B) stock:" in doc
    assert "https://stock-news-dashboard.pages.dev/company-brk-b" in doc


def test_settings_is_kept_out_of_search(tmp_path):
    site, listed = _build(tmp_path)
    doc = (site / "settings.html").read_text(encoding="utf-8")
    assert '<meta name="robots" content="noindex">' in doc
    assert 'rel="canonical"' not in doc and _json_ld(doc) is None
    assert "settings.html" not in listed


def test_robots_and_sitemap(tmp_path):
    site, listed = _build(tmp_path)
    robots = (site / "robots.txt").read_text(encoding="utf-8")
    assert "Sitemap: https://stock-news-dashboard.pages.dev/sitemap.xml" in robots
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    root = ET.fromstring((site / "sitemap.xml").read_text(encoding="utf-8"))
    locs = [u.find("s:loc", ns).text for u in root.findall("s:url", ns)]
    assert locs[0] == "https://stock-news-dashboard.pages.dev/"
    assert "https://stock-news-dashboard.pages.dev/company-brk-b" in locs
    assert not any("settings" in loc for loc in locs)
    assert len(locs) == len(listed) == 3


def test_404_page_and_preview_image_are_written(tmp_path):
    site, _ = _build(tmp_path)
    assert "noindex" in (site / "404.html").read_text(encoding="utf-8")
    assert (site / "og-image.png").read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"


def test_running_twice_does_not_duplicate_tags(tmp_path):
    site, _ = _build(tmp_path)
    seo.apply_seo(str(site), today=dt.date(2026, 12, 4))
    doc = (site / "index.html").read_text(encoding="utf-8")
    assert doc.count('property="og:title"') == 1


def test_structured_data_cannot_close_its_script_block():
    out = seo._json_ld({"name": "</script><script>alert(1)</script>"})
    assert out.count("</script>") == 1
    assert json.loads(out[len('<script type="application/ld+json">'):-len("</script>")])["name"].startswith("</script>")
