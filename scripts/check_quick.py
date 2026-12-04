"""Browser check for the quick actions: command palette, shortcuts, Send to, Compare, Home digest, resume.

Usage: python scripts/check_quick.py [--site .capture/site] [--out .capture/quick]
Prints each step, saves screenshots, and exits 1 if any check fails or a page logs an error
(a Content-Security-Policy violation shows up as one).
"""

import argparse
import asyncio
import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from capture_site import serve  # noqa: E402
from playwright.async_api import async_playwright  # noqa: E402

failures = []


def check(ok, label):
    print(("ok   " if ok else "FAIL ") + label)
    if not ok:
        failures.append(label)


async def run(site, out, dark):
    os.makedirs(out, exist_ok=True)
    httpd = serve(os.path.abspath(site))
    base = f"http://127.0.0.1:{httpd.server_address[1]}/"
    errors = []
    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(channel="chrome")
            ctx = await browser.new_context(viewport={"width": 1440, "height": 960}, accept_downloads=True, reduced_motion="reduce",
                                            color_scheme="dark" if dark else "light")
            await ctx.grant_permissions(["clipboard-read", "clipboard-write"], origin=base.rstrip("/"))
            if dark:
                await ctx.add_init_script("localStorage.setItem('stockpulse_theme', 'dark')")
            pg = await ctx.new_page()
            pg.on("console", lambda m: errors.append(m.text) if m.type == "error" else None)
            pg.on("pageerror", lambda e: errors.append(str(e)))
            mod = "Meta" if sys.platform == "darwin" else "Control"

            # Palette from a page with no search box of its own.
            await pg.goto(base + "calendar.html")
            await pg.wait_for_timeout(400)
            check(await pg.is_visible("#quickLauncher"), "the sidebar has a Search or jump to button")
            await pg.keyboard.press(f"{mod}+k")
            await pg.wait_for_selector(".qk-palette")
            check(await pg.evaluate("document.activeElement.classList.contains('qp-input')"), "Cmd/Ctrl+K opens the palette with the cursor in it")
            groups = await pg.locator(".qp-group").all_inner_texts()
            check("Go to" in [g.strip().title() for g in groups] or any("go to" in g.lower() for g in groups), "an empty palette offers pages")
            await pg.wait_for_timeout(300)
            await pg.screenshot(path=f"{out}/palette-empty.png")
            await pg.keyboard.type("nvid")
            await pg.wait_for_timeout(100)
            first = await pg.locator(".qp-item[aria-selected=true] .qp-label").inner_text()
            check(first == "NVDA", f"typing 'nvid' puts NVDA first (got {first})")
            await pg.wait_for_timeout(300)
            await pg.screenshot(path=f"{out}/palette-search.png")
            await pg.keyboard.press("Escape")
            check(await pg.locator(".qk-palette").count() == 0, "Escape closes it")

            await pg.keyboard.press("/")
            await pg.keyboard.type("nvda vs amd")
            await pg.wait_for_timeout(100)
            label = await pg.locator(".qp-item[aria-selected=true] .qp-label").inner_text()
            check(label == "Compare NVDA, AMD", f"'nvda vs amd' offers the comparison first (got {label})")
            await pg.wait_for_timeout(300)
            await pg.screenshot(path=f"{out}/palette-compare.png")
            await pg.keyboard.press("Enter")
            await pg.wait_for_url("**/compare.html?t=NVDA,AMD")
            await pg.wait_for_selector(".qc-table")
            await pg.wait_for_timeout(300)
            check(await pg.locator(".qc-line").count() >= 2, "Compare draws a line per company")
            check(await pg.locator(".qc-table thead th").count() == 3, "Compare has a column per company")
            await pg.click(".qc-idea >> nth=0")
            await pg.wait_for_timeout(200)
            check("NVDA,AMD," in pg.url, "a suggested peer is added to the link")
            await pg.screenshot(path=f"{out}/compare.png", full_page=True)
            await pg.keyboard.press("s")
            await pg.wait_for_selector(".qk-send")
            await pg.wait_for_timeout(300)
            await pg.screenshot(path=f"{out}/compare-send.png")
            await pg.keyboard.press("Escape")

            # Company page: buttons, shortcuts, Send to.
            await pg.goto(base + "company-nvda.html")
            await pg.wait_for_timeout(500)
            check(await pg.is_visible(".qa-send") and await pg.is_visible(".qa-compare"), "the company header has Send to and Compare")
            await pg.keyboard.press("s")
            await pg.wait_for_selector(".qk-send")
            names = await pg.locator(".qs-name").all_inner_texts()
            check(any(n.startswith("Email") for n in names) and any(n.startswith("Copy") for n in names), "Send to offers copy and email")
            await pg.click(".qs-preview summary")
            preview = await pg.inner_text(".qs-text")
            check("NVIDIA Corporation (NVDA)" in preview and "company-nvda.html" in preview, "the summary names the company and links back")
            await pg.wait_for_timeout(300)
            await pg.screenshot(path=f"{out}/send.png")
            await pg.keyboard.press("1")
            await pg.wait_for_timeout(300)
            clip = await pg.evaluate("navigator.clipboard.readText()")
            check("NVIDIA Corporation (NVDA)" in clip, "pressing 1 copies it")
            check(await pg.is_visible(".qk-toast.is-on"), "a toast says it was copied")
            await pg.keyboard.press("s")
            await pg.wait_for_selector(".qk-send")
            check("Last used" in await pg.locator(".qs-target").first.inner_text(), "the destination used last comes first")
            await pg.keyboard.press("Escape")
            await pg.keyboard.press("f")
            await pg.wait_for_timeout(150)
            check(await pg.get_attribute(".company-hero-title-row .follow-btn", "aria-pressed") == "true", "f follows the company")
            await pg.keyboard.press("j")
            await pg.wait_for_timeout(300)
            check(await pg.locator(".qk-current").count() == 1, "j highlights a story")
            await pg.keyboard.press("?")
            await pg.wait_for_selector(".qk-keys")
            await pg.wait_for_timeout(300)
            await pg.screenshot(path=f"{out}/shortcuts.png")
            await pg.keyboard.press("Escape")
            filings = pg.locator('.company-tab[data-tab="filings"]')
            if await filings.count() and not await filings.is_disabled():
                await filings.click()
            await pg.evaluate("window.scrollTo(0, 600)")
            await pg.wait_for_timeout(200)

            # Follow a few more, then Home shows the digest and the way back.
            await pg.goto(base + "company-amd.html")
            await pg.wait_for_timeout(300)
            check(await pg.get_attribute('.company-tab[data-tab="filings"]', "aria-selected") in ("true", None)
                  or await pg.locator('.company-tab[data-tab="filings"]').is_disabled(), "the next company opens on the tab used last")
            await pg.keyboard.press("f")
            await pg.goto(base + "company-aapl.html")
            await pg.wait_for_timeout(300)
            await pg.keyboard.press("f")
            await pg.evaluate("window.scrollTo(0, 500)")
            await pg.goto(base + "index.html")
            await pg.wait_for_selector("#quickDigest .qd-row")
            check(await pg.locator("#quickDigest .qd-row").count() == 3, "Home's digest lists the 3 followed companies")
            check("Apple" in await pg.inner_text(".qd-resume"), "Home offers to pick up where you left off")
            await pg.locator("#quickDigest").scroll_into_view_if_needed()
            await pg.screenshot(path=f"{out}/home-digest.png")
            await pg.click('[data-qa="sendDigest"]')
            await pg.wait_for_selector(".qk-send")
            await pg.click(".qs-preview summary")
            check("Your watchlist" in await pg.inner_text(".qs-text") or "your watchlist" in await pg.inner_text(".qs-text"), "the digest has a heading")
            await pg.keyboard.press("Escape")
            await pg.click(".qd-resume")
            await pg.wait_for_url("**/company-aapl.html")
            await pg.wait_for_timeout(900)
            check(await pg.evaluate("window.scrollY") > 200, "picking up returns to the same spot on the page")

            # Phone: the header's search button opens the palette.
            phone = await browser.new_context(viewport={"width": 390, "height": 844}, is_mobile=True, has_touch=True,
                                              color_scheme="dark" if dark else "light")
            if dark:
                await phone.add_init_script("localStorage.setItem('stockpulse_theme', 'dark')")
            mp = await phone.new_page()
            mp.on("pageerror", lambda e: errors.append(str(e)))
            await mp.goto(base + "news.html")
            await mp.wait_for_timeout(400)
            await mp.click(".mobile-action-btn")
            await mp.wait_for_selector(".qk-palette")
            await mp.keyboard.type("app")
            await mp.wait_for_timeout(100)
            await mp.wait_for_timeout(300)
            await mp.screenshot(path=f"{out}/phone-palette.png")
            check(await mp.locator(".qp-item").count() > 0, "the phone's search button opens the palette")
            await mp.goto(base + "compare.html?t=JPM,BAC,WFC")
            await mp.wait_for_selector(".qc-table")
            await mp.wait_for_timeout(300)
            await mp.screenshot(path=f"{out}/phone-compare.png", full_page=True)
            overflow = await mp.evaluate("document.documentElement.scrollWidth - window.innerWidth")
            check(overflow <= 1, f"Compare fits a phone screen (overflow {overflow}px)")
            await mp.goto(base + "company-nvda.html")
            await mp.wait_for_timeout(300)
            await mp.click(".qa-send")
            await mp.wait_for_selector(".qk-send")
            await mp.wait_for_timeout(300)
            await mp.screenshot(path=f"{out}/phone-send.png")
            await browser.close()
    finally:
        httpd.shutdown()
    # The chart library still comes from a CDN, which a sandbox without internet can't reach.
    offline = ("ERR_TUNNEL_CONNECTION_FAILED", "ERR_NAME_NOT_RESOLVED", "ERR_INTERNET_DISCONNECTED", "Chart is not defined")
    real = [e for e in errors if "favicon" not in e and not any(o in e for o in offline)]
    check(not real, "no console errors or CSP violations" + (f": {real[:3]}" if real else ""))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default=".capture/site")
    ap.add_argument("--out", default=".capture/quick")
    ap.add_argument("--dark", action="store_true")
    args = ap.parse_args()
    asyncio.run(run(args.site, args.out, args.dark))
    print(f"\n{len(failures)} failed" if failures else "\nall passed")
    sys.exit(1 if failures else 0)


if __name__ == "__main__":
    main()
