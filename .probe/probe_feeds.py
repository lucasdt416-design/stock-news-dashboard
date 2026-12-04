"""Find each company's press-release feed: read its investor and news pages for feed links, try the
paths the common investor-site platforms use, and keep only feeds that parse with recent dated items."""
import concurrent.futures as cf, re, sys, time, urllib.request, urllib.parse, json
from datetime import datetime, timezone, timedelta
import feedparser

UA = "Mozilla/5.0 (compatible; StockPulse feed check; +https://stock-news-dashboard.pages.dev)"
HOSTS = ["investor.{d}", "investors.{d}", "ir.{d}", "newsroom.{d}", "news.{d}", "media.{d}", "www.{d}", "{d}"]
PAGES = ["/", "/news", "/newsroom", "/press-releases", "/news-releases", "/news-events/press-releases", "/media"]
PATHS = ["/rss/pressrelease.aspx", "/rss/news-releases.xml", "/news-releases/rss", "/press-releases/rss",
         "/news-events/press-releases/rss", "/rss", "/feed", "/feed/", "/rss.xml", "/news/rss", "/newsroom/rss",
         "/press-releases?pagetemplate=rss", "/news-releases?pagetemplate=rss", "/index.php?s=2429&pagetemplate=rss",
         "/rss/news-releases", "/feeds/press-releases.xml", "/news/feed/", "/newsroom/feed/"]
CUTOFF = datetime.now(timezone.utc) - timedelta(days=120)

def get(url, n=600000):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    with urllib.request.urlopen(req, timeout=8) as r:
        return r.geturl(), r.read(n)

def check_feed(url):
    try:
        final, body = get(url)
    except Exception:
        return None
    if b"<rss" not in body[:3000] and b"<feed" not in body[:3000] and b"<rdf" not in body[:3000].lower():
        return None
    p = feedparser.parse(body)
    dated = [e for e in p.entries if e.get("published_parsed") or e.get("updated_parsed")]
    recent = [e for e in dated if datetime(*(e.get("published_parsed") or e.get("updated_parsed"))[:6], tzinfo=timezone.utc) >= CUTOFF]
    if len(p.entries) < 3 or len(recent) < 2:
        return None
    titles = [e.get("title", "")[:70] for e in p.entries[:2]]
    return {"url": url, "final": final, "items": len(p.entries), "recent": len(recent), "titles": titles,
            "feed_title": p.feed.get("title", "")[:60]}

def page_links(url):
    try:
        final, body = get(url, 400000)
    except Exception:
        return None, []
    html = body.decode("utf-8", "ignore")
    links = re.findall(r'<link[^>]+type=["\']application/(?:rss|atom)\+xml["\'][^>]*>', html, re.I)
    hrefs = [re.search(r'href=["\']([^"\']+)', l) for l in links]
    hrefs += [re.search(r'href=["\']([^"\']*(?:rss|feed)[^"\']*)["\']', m.group(0), re.I)
              for m in re.finditer(r'<a [^>]*href=["\'][^"\']*(?:/rss|rss\.xml|pressrelease\.aspx|/feed/?["\'])[^>]*>', html, re.I)]
    return final, [urllib.parse.urljoin(final, h.group(1)) for h in hrefs if h]

def probe(sym, dom):
    found, seen, live = [], set(), []
    for h in HOSTS:
        host = h.format(d=dom)
        final, links = page_links(f"https://{host}/")
        if final is None:
            continue
        live.append(final)
        cands = links + [f"https://{host}{p}" for p in PATHS]
        for pg in PAGES[1:]:
            _, more = page_links(f"https://{host}{pg}")
            cands += more
        for c in cands:
            if c in seen or "comment" in c.lower():
                continue
            seen.add(c)
            r = check_feed(c)
            if r:
                found.append(r)
        if found:
            break
    return sym, dom, found, live[:3]

pairs = [l.split() for l in open(sys.argv[1]) if l.strip()]
t0 = time.time()
with cf.ThreadPoolExecutor(24) as ex:
    for sym, dom, found, live in ex.map(lambda p: probe(*p), pairs):
        print("RESULT " + json.dumps({"sym": sym, "dom": dom, "found": found[:4], "live": live}), flush=True)
print(f"done in {time.time()-t0:.0f}s", flush=True)
