"""Search and link-preview metadata for the built site.

Runs after render_dashboard() has written site/. It:

* gives each page a search-friendly <title> and description, a canonical URL, Open Graph and
  Twitter card tags (the preview shown when the link is pasted into Reddit, LinkedIn, Discord,
  iMessage and so on), and schema.org structured data;
* writes robots.txt and sitemap.xml, so Google finds every page, company pages included;
* copies the link-preview image and a plain 404 page.

Without a 404.html, Cloudflare Pages answers every unknown address (robots.txt and sitemap.xml
included) with the home page and a 200, which search engines read as duplicate pages.

The structured data is a <script type="application/ld+json"> data block. Browsers never run it,
so the per-page Content-Security-Policy hashes computed by render.py don't need to cover it.
"""

from __future__ import annotations

import datetime as _dt
import glob
import html
import json
import logging
import os
import re
import shutil
from typing import Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

SITE_URL = os.environ.get("SITE_URL", "https://stock-news-dashboard.pages.dev").rstrip("/")
SITE_NAME = "StockPulse"
REPO_URL = "https://github.com/lucasdt416-design/stock-news-dashboard"
OG_IMAGE = "og-image.png"
OG_IMAGE_ALT = "StockPulse: free, calm stock news, every number checked against its source."

# Paste the content="..." value of Google Search Console's "HTML tag" verification here
# (or set GOOGLE_SITE_VERIFICATION). It is not a secret: it only proves who owns the site.
GOOGLE_SITE_VERIFICATION = os.environ.get("GOOGLE_SITE_VERIFICATION", "")

TAGLINE = ("Free, calm stock news: SEC filings, results, press releases and news for large US "
           "companies, with every number checked against its source. No accounts, no ads, no tracking.")

# Search titles and descriptions for the fixed pages. None for a page means "leave out of search".
PAGE_META: Dict[str, Optional[Tuple[str, str]]] = {
    "index.html": (
        "StockPulse: free stock news, SEC filings and earnings, checked against the source",
        TAGLINE,
    ),
    "moves.html": (
        "Why stocks moved: biggest days against the S&P 500 and peers | StockPulse",
        "Each company's three months against the S&P 500 and its peers, its biggest days, and whether "
        "each was its own move, the market's or its peers', with what was published that day.",
    ),
    "news.html": (
        "Stock news feed ranked by importance | StockPulse",
        "Stories, SEC filings and press releases from the last 30 days, most important first, with "
        "one-line summaries whose numbers are checked against the source.",
    ),
    "company.html": (
        "Company directory: results, filings and news by sector | StockPulse",
        "Every company StockPulse follows, by sector, with three-month performance against the S&P 500.",
    ),
    "calendar.html": (
        "Earnings calendar, dividends and SEC filing deadlines | StockPulse",
        "Upcoming earnings calls, dividends, conferences and SEC deadlines for large US companies.",
    ),
    "economic.html": (
        "Economy dashboard: Fed rate, 10-year yield, inflation, oil | StockPulse",
        "The Fed rate, 10-year Treasury yield, inflation, oil and unemployment from FRED, and when the "
        "next releases are due.",
    ),
    "portfolio.html": (
        "Free portfolio checker: sectors, overlap and returns vs the S&P 500 | StockPulse",
        "Put in the stocks you own and see your sectors, concentration, shared bets and gain or loss "
        "against the S&P 500. No sign-up: your holdings stay in your browser.",
    ),
    "about.html": (
        "About StockPulse: open-source stock news with sourced numbers",
        "Why StockPulse exists, what it does and doesn't collect, and where every number comes from.",
    ),
    "analytics.html": (
        "Coverage and data health | StockPulse",
        "Coverage by company and category, peer performance, and the health of each data source.",
    ),
    # Personal settings that only mean something in your own browser.
    "settings.html": None,
}

# Most useful first: the sitemap lists them in this order.
SITEMAP_PRIORITY = {
    "index.html": "1.0", "moves.html": "0.9", "news.html": "0.9", "company.html": "0.8",
    "portfolio.html": "0.8", "calendar.html": "0.7", "economic.html": "0.7", "about.html": "0.6",
    "analytics.html": "0.3",
}

COMPANY_TITLE = re.compile(r"^(?P<name>.+) \((?P<symbol>[A-Z0-9.\-]+)\) [—-] StockPulse$")
TITLE_TAG = re.compile(r"<title>(.*?)</title>", re.S)
DESCRIPTION_TAG = re.compile(r'<meta name="description" content="([^"]*)">')

NOT_FOUND_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <meta name="robots" content="noindex">
  <title>Page not found | StockPulse</title>
  <style>
    body { font: 17px/1.5 -apple-system, BlinkMacSystemFont, "Segoe UI", Inter, sans-serif; margin: 0;
           min-height: 100vh; display: grid; place-items: center; background: #fafaf7; color: #1d1d1f; }
    main { max-width: 32rem; padding: 2rem; }
    a { color: #0071e3; }
    @media (prefers-color-scheme: dark) { body { background: #111113; color: #f2f2f2; } a { color: #4ea1ff; } }
  </style>
</head>
<body>
  <main>
    <h1>That page isn't here</h1>
    <p>It may have moved, or a company may have left the list.</p>
    <p><a href="/">Go to StockPulse</a> · <a href="/company">All companies</a> · <a href="/news">The feed</a></p>
  </main>
</body>
</html>
"""


def page_url(fname: str) -> str:
    """The address Cloudflare Pages serves a file at: / for index.html, /news for news.html."""
    if fname == "index.html":
        return SITE_URL + "/"
    return f"{SITE_URL}/{fname[:-len('.html')]}"


def _attr(value: str) -> str:
    return html.escape(value, quote=True)


def _json_ld(data: dict) -> str:
    # "</" can't appear inside a script block; < keeps the JSON identical once parsed.
    body = json.dumps(data, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    return f'<script type="application/ld+json">{body}</script>'


def _website_ld() -> dict:
    return {
        "@context": "https://schema.org",
        "@graph": [
            {
                "@type": "WebSite",
                "@id": SITE_URL + "/#website",
                "name": SITE_NAME,
                "alternateName": ["StockPulse stock news", "stock-news-dashboard"],
                "url": SITE_URL + "/",
                "description": TAGLINE,
                "inLanguage": "en",
            },
            {
                "@type": "WebApplication",
                "@id": SITE_URL + "/#app",
                "name": SITE_NAME,
                "url": SITE_URL + "/",
                "applicationCategory": "FinanceApplication",
                "operatingSystem": "Any (web browser)",
                "description": TAGLINE,
                "isAccessibleForFree": True,
                "offers": {"@type": "Offer", "price": "0", "priceCurrency": "USD"},
                "image": f"{SITE_URL}/{OG_IMAGE}",
                "sameAs": [REPO_URL],
            },
        ],
    }


def _company_ld(url: str, title: str, description: str, name: str, symbol: str) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "url": url,
        "name": title,
        "description": description,
        "isPartOf": {"@id": SITE_URL + "/#website"},
        "about": {"@type": "Corporation", "name": name, "tickerSymbol": symbol},
    }


def _page_ld(url: str, title: str, description: str) -> dict:
    return {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "url": url,
        "name": title,
        "description": description,
        "isPartOf": {"@id": SITE_URL + "/#website"},
    }


def head_tags(fname: str, title: str, description: str, indexable: bool = True,
              structured: Optional[dict] = None) -> str:
    """The tags added just before </head>."""
    url = page_url(fname)
    tags = []
    if not indexable:
        tags.append('<meta name="robots" content="noindex">')
    else:
        tags.append(f'<link rel="canonical" href="{_attr(url)}">')
    if fname == "index.html" and GOOGLE_SITE_VERIFICATION:
        tags.append(f'<meta name="google-site-verification" content="{_attr(GOOGLE_SITE_VERIFICATION)}">')
    image = f"{SITE_URL}/{OG_IMAGE}"
    tags += [
        f'<meta property="og:type" content="website">',
        f'<meta property="og:site_name" content="{SITE_NAME}">',
        f'<meta property="og:title" content="{_attr(title)}">',
        f'<meta property="og:description" content="{_attr(description)}">',
        f'<meta property="og:url" content="{_attr(url)}">',
        f'<meta property="og:image" content="{_attr(image)}">',
        '<meta property="og:image:width" content="1200">',
        '<meta property="og:image:height" content="630">',
        f'<meta property="og:image:alt" content="{_attr(OG_IMAGE_ALT)}">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{_attr(title)}">',
        f'<meta name="twitter:description" content="{_attr(description)}">',
        f'<meta name="twitter:image" content="{_attr(image)}">',
        '<meta name="theme-color" content="#1d1d1f">',
    ]
    if structured and indexable:
        tags.append(_json_ld(structured))
    return "\n  ".join(tags)


def _set_title_and_description(doc: str, title: str, description: str) -> str:
    doc = TITLE_TAG.sub(lambda _m: f"<title>{html.escape(title, quote=False)}</title>", doc, count=1)
    new_desc = f'<meta name="description" content="{_attr(description)}">'
    if DESCRIPTION_TAG.search(doc):
        return DESCRIPTION_TAG.sub(lambda _m: new_desc, doc, count=1)
    return doc.replace("</title>", "</title>\n  " + new_desc, 1)


def annotate_page(fname: str, doc: str) -> Tuple[str, bool]:
    """Returns the page with search metadata added, and whether it belongs in the sitemap."""
    if 'property="og:title"' in doc:  # already done (a second run over the same folder)
        return doc, fname in SITEMAP_PRIORITY or fname.startswith("company-")

    title_m = TITLE_TAG.search(doc)
    desc_m = DESCRIPTION_TAG.search(doc)
    title = html.unescape(title_m.group(1).strip()) if title_m else SITE_NAME
    description = html.unescape(desc_m.group(1)) if desc_m else TAGLINE
    indexable = True
    structured: Optional[dict] = None

    if fname.startswith("company-"):
        m = COMPANY_TITLE.match(title)
        if m:
            name, symbol = m.group("name"), m.group("symbol")
            title = f"{name} ({symbol}) stock: news, SEC filings, results and insider trades | StockPulse"
            description = (f"{name} ({symbol}): latest quarterly results read from its 10-Q and 10-K, "
                           f"press releases, news, insider trades, upcoming dates and three months "
                           f"against its peers and the S&P 500.")
            structured = _company_ld(page_url(fname), title, description, name, symbol)
    elif fname in PAGE_META:
        meta = PAGE_META[fname]
        if meta is None:
            indexable = False
        else:
            title, description = meta
            structured = _website_ld() if fname == "index.html" else _page_ld(page_url(fname), title, description)

    doc = _set_title_and_description(doc, title, description)
    doc = doc.replace("</head>", "  " + head_tags(fname, title, description, indexable, structured) + "\n</head>", 1)
    return doc, indexable


def robots_txt() -> str:
    return "\n".join([
        "User-agent: *",
        "Allow: /",
        "Disallow: /api/",
        "",
        f"Sitemap: {SITE_URL}/sitemap.xml",
        "",
    ])


def sitemap_xml(fnames: List[str], lastmod: str) -> str:
    def order(f: str):
        return (-float(SITEMAP_PRIORITY.get(f, "0.6")), f)

    rows = []
    for f in sorted(fnames, key=order):
        rows.append(
            "  <url>"
            f"<loc>{html.escape(page_url(f))}</loc>"
            f"<lastmod>{lastmod}</lastmod>"
            "<changefreq>daily</changefreq>"
            f"<priority>{SITEMAP_PRIORITY.get(f, '0.6')}</priority>"
            "</url>"
        )
    return ('<?xml version="1.0" encoding="UTF-8"?>\n'
            '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
            + "\n".join(rows) + "\n</urlset>\n")


def apply_seo(site_dir: str, today: Optional[_dt.date] = None) -> List[str]:
    """Adds search metadata to every page in site_dir and writes robots.txt, sitemap.xml, the
    preview image and 404.html. Returns the pages listed in the sitemap."""
    today = today or _dt.date.today()
    listed = []
    for path in sorted(glob.glob(os.path.join(site_dir, "*.html"))):
        fname = os.path.basename(path)
        if fname == "404.html":
            continue
        with open(path, encoding="utf-8") as f:
            doc = f.read()
        doc, indexable = annotate_page(fname, doc)
        with open(path, "w", encoding="utf-8") as f:
            f.write(doc)
        if indexable:
            listed.append(fname)

    with open(os.path.join(site_dir, "robots.txt"), "w", encoding="utf-8") as f:
        f.write(robots_txt())
    with open(os.path.join(site_dir, "sitemap.xml"), "w", encoding="utf-8") as f:
        f.write(sitemap_xml(listed, today.isoformat()))
    with open(os.path.join(site_dir, "404.html"), "w", encoding="utf-8") as f:
        f.write(NOT_FOUND_HTML)
    image = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "deploy", OG_IMAGE)
    if os.path.exists(image):
        shutil.copyfile(image, os.path.join(site_dir, OG_IMAGE))
    logger.info("Search metadata added; sitemap lists %d pages", len(listed))
    return listed
