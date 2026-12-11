"""Sends today's phone and browser alerts, after the daily run has deployed the new site.

Calls the site's /api/alerts-run a few devices at a time until every subscription has been
checked. Does nothing (and succeeds) unless both settings are there:

    SITE_URL          the site's address, e.g. https://stock-news-dashboard.pages.dev
    PUSH_RUN_SECRET   the same long random value set as a Cloudflare Pages secret

Run by .github/workflows/daily-run.yml; you can also run it by hand.
"""

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BATCH = 8
MAX_CALLS = 3000  # 24,000 devices, more than /api/alerts will store


def run(site_url: str, secret: str, opener=urllib.request.urlopen, pause: float = 0.2) -> dict:
    parsed = urllib.parse.urlparse(site_url)
    if parsed.scheme != "https" or not parsed.hostname:
        raise ValueError("SITE_URL must be an https address")
    base = f"https://{parsed.netloc}/api/alerts-run"
    totals = {"checked": 0, "sent": 0, "removed": 0, "failed": 0}
    after = ""
    for _ in range(MAX_CALLS):
        query = urllib.parse.urlencode({"after": after, "limit": BATCH})
        request = urllib.request.Request(f"{base}?{query}", method="POST", data=b"",
                                         headers={"Authorization": f"Bearer {secret}", "User-Agent": "StockPulse-daily-run"})
        with opener(request, timeout=60) as response:
            body = json.loads(response.read().decode("utf-8"))
        for key in totals:
            totals[key] += int(body.get(key) or 0)
        after = body.get("next")
        if not after:
            break
        time.sleep(pause)
    return totals


def main() -> int:
    site_url = os.environ.get("SITE_URL", "").strip()
    secret = os.environ.get("PUSH_RUN_SECRET", "").strip()
    if not site_url or len(secret) < 32:
        print("Alerts aren't set up (SITE_URL and PUSH_RUN_SECRET), so none were sent.")
        return 0
    try:
        totals = run(site_url, secret)
    except (urllib.error.URLError, ValueError, json.JSONDecodeError) as e:
        print(f"Sending alerts stopped: {e}")
        return 1
    print("Alerts: {checked} devices checked, {sent} sent, {removed} gone and removed, {failed} to retry tomorrow.".format(**totals))
    return 0


if __name__ == "__main__":
    sys.exit(main())
