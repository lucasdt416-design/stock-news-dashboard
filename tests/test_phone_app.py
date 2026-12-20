"""StockPulse on a phone: the manifest, icons and service worker, the page policy that allows them,
and the script that sends the daily alerts."""

import io
import json
import re
import struct
from pathlib import Path

import pytest

from pipeline.db import init_db
from pipeline.render import render_dashboard
from scripts import send_alerts
from site_pages import page_text

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def site(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("phone")
    db = str(tmp / "t.db")
    init_db(db)
    out = tmp / "site" / "index.html"
    render_dashboard(output_path=str(out), db_path=db, performance_data={})
    return out.parent


def test_every_page_can_be_added_to_a_home_screen(site):
    pages = sorted(site.glob("*.html"))
    assert len(pages) > 5
    for page in pages:
        html = page.read_text(encoding="utf-8")
        head = html[:html.index("</head>")]
        assert '<link rel="manifest" href="/manifest.webmanifest">' in head, page.name
        assert '<link rel="apple-touch-icon" href="/icons/apple-touch-icon.png">' in head, page.name
        assert '<meta name="theme-color"' in head, page.name


def test_the_manifest_and_icons(site):
    manifest = json.loads((site / "manifest.webmanifest").read_text(encoding="utf-8"))
    assert manifest["name"] == "StockPulse" and manifest["display"] == "standalone"
    assert manifest["start_url"] == "/portfolio.html"
    sizes = {}
    for icon in manifest["icons"] + [{"src": "/icons/apple-touch-icon.png", "sizes": "180x180", "type": "image/png"}]:
        data = (site / icon["src"].lstrip("/")).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        width, height = struct.unpack(">II", data[16:24])
        assert f"{width}x{height}" == icon["sizes"], icon["src"]
        sizes[icon["src"]] = width
    assert any(icon.get("purpose") == "maskable" for icon in manifest["icons"])


def test_the_page_policy_allows_the_manifest_and_service_worker_from_this_site_only(site):
    headers = (site / "_headers").read_text(encoding="utf-8")
    policies = re.findall(r"Content-Security-Policy: (.+)", headers)
    assert policies
    for policy in policies:
        assert "manifest-src 'self'" in policy and "worker-src 'self'" in policy
        assert "default-src 'none'" in policy
    rule = headers[headers.index("\n/sw.js\n"):]
    assert rule.split("\n")[2].strip() == "Cache-Control: no-cache"


def test_the_service_worker_only_shows_alerts_and_only_opens_this_site():
    sw = (ROOT / "pipeline" / "sw.js").read_text(encoding="utf-8")
    events = set(re.findall(r"addEventListener\('(\w+)'", sw))
    assert events == {"install", "activate", "push", "notificationclick"}
    # It caches nothing and fetches nothing, so it can never serve an old page or a stale price.
    assert "caches." not in sw and "caches.open" not in sw and "fetch(" not in sw and "importScripts" not in sw
    assert "target.origin === self.location.origin" in sw
    assert sw.count("onThisSite(") == 3


def test_the_alerts_section_is_on_the_portfolio_page(site):
    page = page_text(site / "portfolio.html")
    assert 'id="pfAlerts"' in page
    assert "function alOn" in page and "navigator.serviceWorker.register('/sw.js'" in page


class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


def test_the_daily_send_works_through_every_batch():
    pages = [{"checked": 8, "sent": 5, "removed": 1, "failed": 0, "next": "abc"},
             {"checked": 3, "sent": 2, "removed": 0, "failed": 1, "next": None}]
    seen = []

    def opener(request, timeout):
        seen.append(request)
        return _Response(json.dumps(pages[len(seen) - 1]).encode())

    totals = send_alerts.run("https://stocks.example/anything", "s" * 40, opener=opener, pause=0)
    assert totals == {"checked": 11, "sent": 7, "removed": 1, "failed": 1}
    assert [r.full_url for r in seen] == ["https://stocks.example/api/alerts-run?after=&limit=8",
                                         "https://stocks.example/api/alerts-run?after=abc&limit=8"]
    assert all(r.get_method() == "POST" and r.get_header("Authorization") == "Bearer " + "s" * 40 for r in seen)


def test_the_daily_send_does_nothing_until_it_is_set_up(monkeypatch, capsys):
    with pytest.raises(ValueError):
        send_alerts.run("http://stocks.example", "s" * 40, opener=lambda *a, **k: None)
    monkeypatch.delenv("SITE_URL", raising=False)
    monkeypatch.setenv("PUSH_RUN_SECRET", "s" * 40)
    monkeypatch.setattr(send_alerts, "run", lambda *a, **k: pytest.fail("nothing should be sent"))
    assert send_alerts.main() == 0
    assert "aren't set up" in capsys.readouterr().out
