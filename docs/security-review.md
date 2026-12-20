# StockPulse security review

Reviewed 2026-11-03. The repo is public. The site is static, plus one Cloudflare Pages Function and a
daily GitHub Actions pipeline, with no logins or accounts. So the real risks are leaked keys, abuse
of the lookup endpoint, injected content and unsafe deployment settings.

**Branches.** `security/01-hardening` is cut from `main` and merges on its own. `security/02-csp` sits
on top of the redesign stack, because it depends on the new render code.

**What was and wasn't tested.** Everything here ran locally, with mocks for the lookup function and a
real Chrome for the pages, and the Actions YAML was parsed by tests. Nothing has run on real Cloudflare or against the real Finnhub API. See "Not verified".

No secret values appear in this document, in the code, or in the pull requests.

## Summary

| ID | Severity | Finding | Status |
|----|----------|---------|--------|
| 1 | None | No committed secrets found | Nothing to rotate |
| 2 | High | Lookup endpoint open to any site, with no abuse protection | Fixed |
| 3 | Medium | Lookup errors could expose the API key | Fixed |
| 4 | Medium | Every workflow step could read every secret | Fixed |
| 5 | Medium | Deploy ran an unpinned `npx wrangler` holding the Cloudflare token | Fixed |
| 6 | Medium | Third-party actions pinned only to movable tags | Fixed |
| 7 | Medium | `main` has no branch protection | **Owner action** |
| 8 | Low | Workflow granted `id-token: write` it never used | Fixed |
| 9 | Low | Pipeline sends API keys in URLs, and Actions logs are public | **Open, recommended** |
| 10 | Low | No security headers on the site | Fixed (basic here, full CSP in 02) |
| 11 | Low | Lookup accepted any method and any input | Fixed |
| 12 | Low | Upstream text and links passed through unchecked | Fixed |
| 13 | Low | No tests ran on pull requests | Fixed |
| 14 | None | SQL is parameterized | Confirmed, now tested |
| 15 | None | Deployed files are as intended, no debug routes | Confirmed, now tested |
| 16 | None | No known vulnerable dependencies | Confirmed on 2026-11-03 |
| 17 | Medium | Calendar links accepted `javascript:` URLs from data | Fixed in `security/02-csp` |
| 18 | Medium | Stored XSS through `innerHTML` and inline handlers on `main` | Fixed in redesign PR #2, now blocked twice |
| 19 | Low | Weak `startswith('http')` link check | Fixed in `security/02-csp` |
| 20 | Low | Page data could break out of a script block with `<!--<script>` | Fixed in `security/02-csp` |
| 21 | Low | URL parameters and stored data trusted too readily | Fixed in the stack and `security/02-csp` |
| 22 | Low | No script or style restrictions, no integrity check on Chart.js | Fixed in `security/02-csp` |
| 23 | Low | Search crashed on first-run data | Fixed in `security/02-csp` |
| 24 | Low | New price history endpoint spends an upstream quota for anonymous visitors | Built with lookup's protection |

## Findings

### 1. Secrets (None)
- **What:** scanned all 96 commits on all refs, including every line ever added, for Google, GitHub,
  AWS, OpenAI and Slack key formats, private keys, and any `key`, `token` or `secret` assignment with a
  long value, including Finnhub, Gemini, FRED and Cloudflare names. Also checked every filename ever
  added for `.env`, `.pem`, `.key`, `.log`, `.db` and backups.
- **Result:** three matches, none real: two function names, and the `your-gemini-api-key` placeholder in
  `README.md`. No sensitive files were ever committed. **Nothing needs rotating because of this scan.**
- **Limit:** this used custom patterns, because `gitleaks` and `trufflehog` were not installed. GitHub
  secret scanning is also on (confirmed through the API).

### 2. Lookup endpoint open to abuse (High)
- **What:** `Access-Control-Allow-Origin: *`, no rate limit, and no server-side cache. Any website or
  script could spend the Finnhub free-tier quota and take live lookup down for real visitors.
- **Where:** `functions/api/lookup.js`.
- **Fix:** CORS only for the site's own origin (optional extras through an `ALLOWED_ORIGINS` setting),
  403 for other origins, a 60-second cache per query (in memory and at the edge), 30 requests a minute
  per visitor, and 15 upstream lookups a minute overall. Over the limit returns 429 with `Retry-After`.
- **Limit:** the limits are per Cloudflare isolate, so they are best effort, and `Origin` can be forged
  by a script outside a browser. The WAF rule under "Owner actions" is the hard limit.

### 3. Lookup errors could expose the key (Medium)
- **What:** errors returned `err.message` to the visitor while the key was in the request URL, so a
  network error containing that URL would have exposed it. Another error named `FINNHUB_API_KEY`.
- **Where:** `functions/api/lookup.js`.
- **Fix:** the key now goes in the `X-Finnhub-Token` header. Errors are fixed generic messages. A bad
  key and a network failure look the same from outside. A missing key is a plain 503.

### 4. Secrets visible to every step (Medium)
- **What:** all secrets, including the Cloudflare token, were job-level environment variables, so
  tests, `pip install` and every third-party action could read them.
- **Where:** `.github/workflows/daily-run.yml`.
- **Fix:** each secret is now only on the step that needs it. Pipeline keys are on the pipeline step.
  The Cloudflare token is on the deploy step, plus one step that only checks whether it is set.

### 5. Unpinned deploy tool (Medium)
- **What:** `npx wrangler` downloaded whatever was newest at deploy time, with the Cloudflare token in
  its environment. A bad release would have run with that token.
- **Fix:** pinned to `wrangler@4.151.2`, chosen because it had been public for two weeks. Node goes from
  20 to 22 because current wrangler declares `node >=22`.
- **Check on first deploy:** this is the one change I could not run. See "Not verified".

### 6. Actions pinned to movable tags (Medium)
- **What:** `@v4` tags can be moved to new code by whoever controls the action.
- **Fix:** every action is pinned to a full commit SHA, with the version in a comment. A new
  `.github/dependabot.yml` proposes updates, so the pins do not go stale.

### 7. `main` is unprotected (Medium)
- **What:** the API reports "Branch not protected", so a compromised account or a mistaken push goes
  straight to production, because a push to `main` deploys.
- **Fix:** repository setting, see "Owner actions".

### 8. Unused OIDC permission (Low)
- **What:** `id-token: write` was granted, though nothing uses it.
- **Fix:** removed. Both workflows now default to `permissions: {}`, and each job states what it needs.
  `actions/checkout` no longer leaves the token on disk (`persist-credentials: false`).

### 9. API keys in pipeline URLs (Low, open)
- **What:** these place keys in query strings, and logs from a public repo are public:
  `collectors/earnings_calendar.py:65`, `collectors/finnhub_news.py:44`, `pipeline/lookup.py:85,104,137`,
  `pipeline/economic.py:337` (FRED). Gemini no longer: since the Gemini fix, `pipeline/summarize.py` and
  `pipeline/economic.py` send the key only in the `x-goog-api-key` header.
- **Risk:** I found no line that logs these URLs, and normal `urllib` HTTP and network errors do not
  include them. Other exceptions can: `collectors/earnings_calendar.py:65` does not encode `symbol`, and
  an invalid URL error quotes the URL, which that file logs. Today the symbols come from your own
  watchlist. GitHub also masks registered secrets in logs. So the risk is small, not zero.
- **Why open:** the brief excludes collector and pipeline logic changes.
- **Recommended fix:** use `X-Finnhub-Token` for Finnhub and `x-goog-api-key` for Gemini. FRED only
  accepts the key in the URL, so log around it. Encode `symbol`.

### 10. Security headers (Low)
- **What:** no headers were set. The site could be framed by another page, and browsers could sniff
  content types.
- **Fix:** `deploy/_headers` is copied into `site/` at deploy time, with `nosniff`, `X-Frame-Options`,
  `Referrer-Policy`, `Permissions-Policy` and a CSP covering framing, `base-uri`, `object-src` and
  `form-action`. It leaves out `script-src` because `main` still relies on inline handlers.
  `security/02-csp` writes the full policy instead.

### 11. Lookup method and input checks (Low)
- **What:** any method was processed, and any string was forwarded upstream.
- **Fix:** GET and OPTIONS only (others get 405). Input must match an allow-list: a ticker of up to 10
  characters, or a company name of up to 60 with letters, digits, spaces and `. , & ' -`. Anything else
  gets 400 before any upstream call. Upstream parameters are URL-encoded. Company-name search still
  works through `?ticker=`, because the current page sends names that way.

### 12. Upstream content (Low)
- **What:** Finnhub text and links were forwarded as received.
- **Fix:** only `http` and `https` links are passed on, text is length-limited with control characters
  removed, and search results with odd-looking symbols are ignored. The page still escapes everything.

### 13. No tests on pull requests (Low)
- **Fix:** new `.github/workflows/ci.yml` runs Python and lookup tests on Python 3.11 and Node 22 for
  pull requests, with no secrets and read-only access. It uses `pull_request`, never
  `pull_request_target`, so fork code cannot reach secrets. This also gives branch protection a required
  check to point at.

### 14. SQL (None)
Every statement is parameterized. The three that use string building only add literals: `select_cols`
in `pipeline/persist.py:366,446`, and `query` plus `conditions`, whose values are bound separately.
`tests/test_security_hardening.py` now fails if data is ever interpolated, and stores a hostile
`'); DROP TABLE` string to confirm that it comes back as plain text.

### 15. Deployment exposure (None)
`site/` holds only the rendered pages, and `.db`, `.env`, source maps, logs and backups are not there.
`functions/` has only `api/lookup.js` (and, since finding 24, `api/history.js` and the shared
`_shared/guard.js`; since finding 25, the account routes), with no debug routes. Both are now tested. `.gitignore` also now
covers `*.log`, `*.bak`, `*.map` and `.env.*`.

### 16. Dependencies (None)
`pip-audit` on `requirements.txt`: no known vulnerabilities on 2026-11-03. Runtime dependencies were
already pinned, and `pytest` is now pinned in workflows. `requirements.txt` also lists `flake8` and its
helpers, which the pipeline does not need at run time; they moved to `requirements-dev.txt` on 2026-11-08.

### 17. `javascript:` links on the calendar (Medium)
- **What:** `{{ ev.source_url }}` went into an `href` unchecked, so a `javascript:` value in the data
  would run when clicked. Present on `main` and in the redesign stack.
- **Where:** the calendar template in `pipeline/render.py`.
- **Fix:** every template link now goes through `_safe_url`, which allows only absolute `http(s)` URLs.
  A test fails if any template adds an unchecked `href`.

### 18. Stored XSS on `main` (Medium)
- **What:** headlines and other scraped text reached `innerHTML` and inline `onclick` handlers.
- **Fix:** escaped in redesign PR #2. The CSP now blocks injected scripts as a second layer.
- **Until the stack merges, `main` is still exposed to this.**

### 19. Weak link check (Low)
`startswith('http')` also accepted `httpx://` and `http-evil:`. Replaced by `_safe_url` (finding 17).

### 20. Script block breakout (Low)
`_script_json` escaped `</` but not `<!--<script>`, which can stop a script block from closing and break
the page. Now escaped, along with U+2028 and U+2029.

### 21. URL parameters and localStorage (Low)
- `company.html?ticker=` must match a strict pattern and an existing watchlist profile. Anything else is
  treated as a ticker we don't cover.
- `news.html?ticker=` only filters by a company in the picker. `?q=` only fills an input's value.
- Recently viewed entries are checked against the watchlist before use (redesign PR #4).
- Every external link has `rel="noopener noreferrer"`, tested in the rendered pages and the browser.
- Nothing sensitive is in URLs or storage: `localStorage` holds only the theme and recently viewed tickers.

### 22. Content-Security-Policy and integrity (Low)
- **Handlers:** all 47 inline handlers replaced by one delegated listener and a fixed allow-list of actions.
- **Styles:** all 56 `style=` attributes replaced by classes, or by data attributes applied through the
  stylesheet API. No `'unsafe-inline'` is used anywhere.
- **Hashes:** `pipeline/render.py` hashes each page's inline script and style blocks at render time and
  writes `site/_headers`, one policy per page. `default-src 'none'`, and only the two chart pages may load
  from the CDN.
- **Chart.js:** has Subresource Integrity and `crossorigin="anonymous"`.
- **Fonts:** the site uses each device's own font and downloads none, so no font is requested from Google or anyone else.
- **Dependency pins:** `requirements-dev.txt` now pins `pytest` and `playwright`.

### 23. Search crash on first-run data (Low)
`relevant_tickers` can be a list when indicators are freshly seeded, which threw an error on every search.
Not a security issue, found by the hostile-data run.

### 24. The price history endpoint (added 2026-11-11)
`functions/api/history.js` returns long monthly prices for one ticker that isn't on the watchlist, for
the portfolio page. It is a second endpoint that spends someone else's quota for anonymous visitors, so
it has the same protection as lookup, from the same code:
- **Shared code:** the origin check, method check, rate limits and cache moved from `lookup.js` into
  `functions/_shared/guard.js`, and both endpoints use it. Each gets its own counters and cache, so one
  can't use up the other's allowance. Lookup's 15 tests pass unchanged. The pinned wrangler bundles the
  folder and routes only `/api/lookup` and `/api/history`; `_shared` answers nothing itself (tested).
- **Input:** a ticker of up to 10 characters only. No company names here.
- **Limits:** 60 requests a minute per visitor (a portfolio is priced one ticker at a time), 60 upstream
  price requests a minute overall, and 10 sector lookups a minute, because Finnhub's allowance is shared
  with lookup.
- **Cache:** 6 hours for a ticker that was found, 1 hour for one that wasn't or whose sector lookup failed.
- **Upstreams:** Yahoo Finance for prices, with no key. Finnhub's company profile for the sector, only
  when `FINNHUB_API_KEY` is set, with the key in a header. With no key the prices still come back and the
  sector is left empty.
- **Errors** are fixed messages that never name a provider, a URL or the key.
- **What it learns about a visitor:** the ticker, and their IP address held briefly in memory for the
  rate limit. Never how much of anything they hold: the page keeps shares, amounts, dates and costs in
  the browser. Nothing is logged; a test fails if either file gains a `console` call. A run of requests
  from one visitor does show the server which tickers they asked about, so the page says tickers are
  sent, and watchlist tickers never come here because their prices are static files.
- **Same limit as finding 2:** the counters are per Cloudflare isolate, and `Origin` can be forged
  outside a browser. The WAF rule in owner action 7 should cover `/api/history` as well as `/api/lookup`.

### 25. Optional accounts and the saved portfolio (added 2026-12-11, hardened the same day)
Five routes under `functions/api/` (`auth/google.js`, `auth/callback.js`, `auth/logout.js`, `account.js`,
`portfolio.js`) let a visitor sign in with Google and keep their portfolio in Cloudflare D1. They are off
until the owner sets the `DB` binding and both Google secrets; until then each answers
`{"available":false}` and the page shows no sign-in. Setup is in `docs/accounts-setup.md`.
- **Sign-in:** Google's authorization code flow with PKCE (S256), a random `state` kept in D1 and in a
  10-minute `__Host-` cookie that must match (compared in constant time), and a `nonce`. Each state
  works once and expires. Google is asked only for `openid email profile` and no refresh token.
- **The ID token** (`_shared/google_id_token.js`) is checked fully even though it comes straight from
  Google's token endpoint: the RS256 signature against Google's published keys (any other algorithm,
  an unknown key ID, or a key or key URL inside the token is refused), `iss`, a single `aud` equal to
  the client ID, `azp`, `exp`, `iat` not in the future, `nonce`, and a numeric `sub`. The account is
  keyed on `sub`, never the email, and the email is kept only when Google marks it verified. Keys are
  cached for as long as Google's Cache-Control says (at most a day); an unknown key ID refetches them at
  most once a minute, and sign-ins that arrive together share one fetch. If the keys can't be fetched,
  nobody is signed in.
- **Sessions:** 32 random bytes in a `__Host-sp_session` cookie, HttpOnly, Secure, SameSite=Lax, 30 days.
  D1 holds only its SHA-256, so a leaked database can't sign anyone in. A cookie that isn't the exact
  shape of ours never reaches the database. Each sign-in issues a new token and ends any session the
  browser already had, so a planted cookie is worthless afterwards. A person keeps at most 10 sessions;
  expired ones are cleared. Sign-out deletes the row (expired or not); deleting the account deletes the
  person, their sessions and their portfolio in one transaction.
- **Writes:** sign-out, save and delete need an `Origin` header that is exactly the site's own address
  (`ALLOWED_ORIGINS` doesn't count for these) and, where the browser sends `Sec-Fetch-Site`, it must
  be `same-origin`. This is on top of SameSite. Saves must be `application/json`, are read no further
  than 400 KB even when `Content-Length` lies, are limited to 30 a minute per person, and every holding
  and trade is checked and trimmed on the server (200 holdings, 2,000 trades, real dates). A save
  carries the revision it was based on, so two devices can't silently overwrite each other (409).
- **Isolation:** every query is parameterised and filtered by the signed-in person's id, which comes
  only from the session; ids in the address or body are ignored. Tests sign in two people and check
  neither can read, change or delete the other's portfolio.
- **Failures:** any database error becomes a plain message or `?signin=failed`, never Cloudflare's error
  page or the error text. Two sign-ins for the same new person at once make one account.
- **Rate limits:** per address on sign-in start and return (20 a minute), account (60) and portfolio
  (120) routes, plus per person on reads and saves.
- **Privacy:** the page sends holdings or trades only in the one save to `/api/portfolio`, only when
  signed in (tested). Signing out removes the portfolio from that browser too, for shared computers.
  The About page says what is kept, and that D1's backups can hold deleted rows for up to 30 days.
- **Limits that remain:** rate limits are per isolate (finding 2); the owner's WAF rule should cover
  `/api/auth/*`, `/api/account`, `/api/portfolio`, `/api/calendar` and `/api/ical/*` too. The sign-in has been tested against a stand-in
  for Google and D1, not the real ones, and the page hasn't been driven in a real browser here.

### 26. Calendar link and capital gains (added 2026-12-11)
Two routes were added, both off with the rest of accounts: `api/calendar.js` (GET status, POST to make
or replace the link, DELETE to turn it off) and `api/ical/[token].js` (the feed calendar apps read).
- **The secret:** 32 random bytes from `crypto.getRandomValues`, returned once by POST and never again;
  D1 holds only its SHA-256 (`migrations/0002_calendar_feeds.sql`), one row per person, so making a new
  link replaces the old hash and the old link stops working at once. A path that isn't exactly 43
  base64url characters (plus an optional `.ics`) is a 404 before the database is asked; a wrong or
  turned-off secret is the same plain 404.
- **Writes:** POST and DELETE need a session and the same exact-Origin and `Sec-Fetch-Site` check as the
  other writes, take no body, and are limited to 10 a minute per person and 60 per address. DELETE only
  ever touches the caller's own row (tested with two people).
- **What the feed shows:** tickers the person holds (their holdings, plus anything their trades still
  leave them owning) and dated events from the site's public `data/brief.json`. No share counts,
  prices, amounts, email or name (tested). Every text value has control characters removed and `\`,
  `;` and `,` escaped, lines are folded at 75 bytes without splitting a character, and links are kept
  only when they are `https` with no user name or password. A headline with CR/LF and `END:VEVENT`
  can't add a line, property or event (tested).
- **Exposure:** calendar apps can't send a cookie, so the secret in the address is the only key, the
  same model as Google Calendar's own secret address. Anyone with the link sees the tickers; the page
  and the About page say so, and the link can be replaced or turned off at any time. The address can
  appear in Cloudflare's request logs and in the calendar provider's systems. Responses are
  `no-store, private`, `Referrer-Policy: no-referrer` and `noindex`.
- **Rate limits:** 60 a minute per address before the database is asked, and 20 a minute per link.
- **Account deletion** removes the link in the same transaction as everything else (tested).
- **Capital gains by year** runs only in the browser on the trades already there. Its CSV download puts
  an apostrophe before any cell that starts with `=`, `+`, `-`, `@`, a tab or a carriage return (unless
  it's a plain number), so a ticker or note can't run as a spreadsheet formula (tested).

### 27. Morning recap (added 2026-12-11)
The Briefing tab's recap is worked out in the browser from prices the page already loads, plus the
SPY and QQQ funds, now collected with the daily price files (QQQ is new to `collect_price_history`).
It makes no request of its own and stores only the day last viewed (`stockpulse_recap_seen`).
- The cards are built with `textContent` only; the one link (a story) goes through the same `http(s)`
  check as the Briefing and opens with `noopener noreferrer`.
- "Share as image" draws on a canvas in the browser and either hands the file to the device's share
  menu or downloads it; "Copy as text" copies plain text. Both carry tickers and percentages and never
  dollar amounts or share counts (tested against the source of both). Sharing still shows which
  stocks someone holds, which is their choice to make; the card says what's in it.
- The viewer is a modal with focus kept inside, Escape to close, arrow keys, a pause button, and no
  automatic advance when the browser asks for reduced motion.

### 28. Watchlist, earnings recap and dividend forecast (added 2026-12-11)
- The watchlist is the existing Following list (`stockpulse_follow`), read and written through the
  same `followState`/`updateFollowState` functions, so it adds no storage key and sends nothing. Only
  symbols on the site's watchlist are accepted; anything else is refused with a message.
- The earnings recap reads `results` in `data/brief.json`, built by the pipeline from one request to
  Finnhub's free earnings calendar (`collect_recent_results`). Every figure is type-checked in Python
  and again in the browser; a missing estimate gives no verdict rather than a guessed one. The stock's
  reaction comes from the daily closes the pipeline already has, and is left out when the time of day
  of the report isn't known or the next trading day hasn't happened.
- Big days now carry the top story published around them (`w`, `wu`). The URL is kept only when it is
  `http(s)` in Python, and the page checks it again (`brHttp`) before making a link; text is set with
  `textContent`.
- The dividend forecast is worked out in the browser from the past year's dividends already in the
  price files and states its assumption (each company pays again what it paid) where it's shown.

### 29. Phone app and alerts (added 2026-12-11)
- Alerts are optional and off until the site has VAPID keys and the database; every alerts route then
  answers 503 (or 404 for the run) and the page doesn't offer them. No new required secret.
- What's stored per device: the push address, its two public encryption values and the tickers (at
  most 100, cleaned to ticker shape). No amounts, no account, no IP. The row is keyed by a SHA-256 of
  the address. Turning off needs the device's `auth` secret as well as the address, so knowing an
  address isn't enough to switch someone off; the test alert has the same check.
- Server-side request forgery: the daily run only ever posts to an address that passed
  `pushEndpointOk` when stored and again when sent: https, default port, no user info, at most 1,000
  characters, and a host at Google's, Mozilla's, Apple's or Microsoft's push service. Redirects aren't
  followed.
- Writes come only from this site's own pages (`refuseForeignWrite`), are capped at 8 KB, 10 changes and
  3 tests a minute per visitor, and 20,000 devices in all.
- The run needs `Authorization: Bearer PUSH_RUN_SECRET` (compared in constant time, at least 32
  characters, otherwise the route is a 404), handles at most 20 devices a call to stay inside
  Cloudflare's free-plan limits, and marks a device done for the day only after a send was accepted, so
  a failed one is retried next morning and a sent one isn't repeated. A device the push service calls
  gone (404 or 410) is deleted.
- Messages are encrypted to each device (RFC 8291, aes128gcm) and signed (VAPID, RFC 8292) with
  WebCrypto. Tests decrypt with Node's own crypto, following the RFC step by step, and verify the
  signature; during development the output was also decrypted with Mozilla's `http_ece` library.
- An alert says what happened, from the public briefing, and never what to do. The service worker shows
  it with `showNotification` (text only), opens only pages on this site when tapped, caches nothing and
  handles no requests. Pages allow it with `worker-src 'self'` and the manifest with
  `manifest-src 'self'`; `/sw.js` is served `no-cache` so a fix reaches everyone.

`scripts/check_security.py` builds a database of hostile text and URLs (`<img onerror>`, `"><script>`,
`</script>`, `<!--<script>`, `javascript:` in mixed case, `data:`, 20,000-character strings, control
characters), loads every page in Chrome under the generated headers, attacks search, a mocked hostile
lookup answer, URL parameters and `localStorage`, and fails on any executed script, CSP violation, unsafe
link or inline handler. Result: 0 problems. To confirm the check can fail, I disabled `_safe_url` once and
it reported 97 problems. `scripts/capture_site.py` also serves `_headers` locally, so every capture ran
under the real policy: 7 pages at 3 widths in both themes, 0 problems.

## Not verified
- **Yahoo answering from Cloudflare.** `/api/history` was run in Cloudflare's local runtime (workerd,
  through `wrangler pages dev`) against the real Yahoo, from a home connection: VOO, NVDA, BRK.B, PLTR and
  RDDT came back, and a made-up ticker was a 404. Yahoo may still refuse Cloudflare's own addresses. If it
  does, the endpoint returns its plain 502 and the portfolio page says it couldn't get prices for that
  ticker; watchlist tickers are unaffected because they are static files. Check after the first deploy:
  open `/api/history?ticker=VOO` on the live site.
- **Finnhub's industry words.** The table in `history.js` that turns them into the site's sector names
  was written without a key to test against. An industry that isn't in it shows as not known, never as a
  guess, so a wrong or missing row costs a blank, not a wrong sector.
- **The CSP on real Cloudflare.** Tested with a local server that applies `_headers`. Anything that rewrites
  HTML at the edge would break the hashes. See owner action 10.
- **Deploy with `wrangler@4.151.2` on Node 22.** Not run. Watch the first deploy after merging. If it
  fails, the workflow's `WRANGLER` setting is the one line to change.
- **The edge cache on real Cloudflare.** Tested against a stand-in. Cloudflare's Cache API may not work on
  every hostname, so an in-memory cache is there as well.
- **CI on Python 3.11.** Local runs used 3.9.6. The first run of `ci.yml` on this pull request will be
  the first real check.

## Owner actions

Only you can do these, in GitHub or Cloudflare settings.

**GitHub**
1. **Protect `main`** (Settings, Branches): require a pull request and the `Tests` check. Currently off.
   Do this after `ci.yml` has run once, because the check only becomes selectable then.
2. **Turn on Dependabot alerts and security updates** (Settings, Code security). Security updates are
   currently off; I could not confirm the state of alerts.
3. **Secret scanning and push protection:** already on, confirmed through the API. Nothing to do.
4. **Enable 2FA** on your GitHub account, if it isn't already. I can't check this.
5. **Require approval for fork pull request workflows** (Settings, Actions, General): "Require approval
   for all outside collaborators".

**Cloudflare**
6. **Scope the API token** to Cloudflare Pages: Edit on this account only, with an expiry date.
7. **Add a rate-limiting rule** (Security, WAF) for `/api/lookup`, `/api/history`, `/api/auth/*`, `/api/account` and `/api/portfolio`, for example 60
   requests a minute per IP. This is the hard limit behind finding 2. It requires a custom domain on the zone; a `pages.dev`
   address alone can't have one.
8. **Enable 2FA** on your Cloudflare account, if it isn't already.
9. **If the site uses more than one hostname** and lookups are called across them, set `ALLOWED_ORIGINS`
   as a comma-separated list. Same-origin use needs nothing.

10. **Keep Cloudflare from rewriting pages.** Leave Rocket Loader, Email Address Obfuscation, and automatic
    Web Analytics injection off for this site. They inject or change scripts, which the strict CSP will
    block. After the first deploy with `security/02-csp`, open the browser console on Home and check for
    "Content-Security-Policy" errors.

**Keys**
11. **Nothing needs rotating** based on this review. Rotate if you ever pasted a key somewhere else.

### 30. Ask about your stocks (added 2026-12-12)
- Off unless the site has `ANTHROPIC_API_KEY` (a Cloudflare secret, at least 20 characters) and accounts;
  `/api/ask` then answers 503 and the page doesn't show the box. The key is read only in
  `functions/_shared/ask.js`, sent only in the `x-api-key` header to `https://api.anthropic.com/v1/messages`,
  and never put in a response: failures return fixed words, and tests check that bodies and headers
  never contain the key, even when the upstream error or a thrown error includes it.
- Signed in only (401 otherwise), writes only from this site's own pages, 4 KB bodies, questions of 3 to
  400 characters with control and direction-override characters removed, 30 requests a minute per IP
  and 6 per person.
- Spending is bounded three ways: 2 answers per person per UTC day, 10 topic checks per person per day,
  and 300 answers and 1,000 checks a day for the whole site. Each count goes up in one conditional
  `UPDATE … WHERE n < limit`, so two requests at once can't both get past it. Counts are keyed by a hash
  of the Google account id, so deleting the account doesn't reset them. A failed or off-topic answer is
  given back.
- Off-topic questions never show model output: a free server-side check, then a yes-or-no call whose
  reply is only compared with "yes", then the answer, which can still come back as `OFF_TOPIC`. Every
  off-topic path returns only the fixed notice.
- Prompt injection: the question, tickers and stories go in the user turn inside tags, and the system
  prompt says they're data. The worst a crafted question can do is get an on-topic-looking answer to
  itself, shown only to the person who asked, as plain text (`textContent`); Claude has no tools and
  nothing it says is acted on.
- What's sent to Anthropic: the question, the held tickers (no amounts) and the site's public stories
  for them. Nothing about who's asking. Questions and answers aren't stored or logged. The About page
  says so.

### 31. Your daily article (added 2026-12-12)
- Off unless the same `ANTHROPIC_API_KEY` secret and accounts are there (503 otherwise). Claude is called
  only through `callClaude()` in `functions/_shared/ask.js`, so the key is still read in one place.
- Signed in only, writes only from this site's own pages, 30 requests a minute per IP and 12 per person.
  GET never calls Claude; only POST (the person pressing "Write today's article") can.
- At most one call per person per UTC day: the first POST claims the day's row with `INSERT OR IGNORE`,
  so two at once can't both write (the other gets 202 "writing"). A second try is allowed only after a
  call that never reached Claude, or one stuck for over a minute, and never more than 2 tries. A refusal
  or empty reply ends the day. At most 300 articles a day for the whole site, counted with a conditional
  `UPDATE … WHERE made < limit`; hitting it gives the person's try back.
- Rows are keyed by a hash of the Google account id, so deleting the account and signing up again
  doesn't write a second one. Deleting the account clears the article's text at once (in its own
  statement, so deleting still works if migration 0005 isn't applied). Rows over two days old are deleted.
- What's sent to Anthropic: the held tickers (no amounts) and the site's public stories and moves for
  them, with the prompt saying they're data. The article is shown as plain text (`textContent`).

### 32. Shared styles and script as cached files (added 2026-12-20)
- Every page used to carry the same 107 KB stylesheet and 95 KB script inline, so each of the 311 pages
  was about 220 KB. They're now two files under `/assets/`, named after a hash of their contents and
  served with `Cache-Control: public, max-age=31536000, immutable`. The portfolio page's own 265 KB of
  code is a third file. A company page is now about 22 KB, and a browser downloads the shared parts once.
- Each `<script src>` and the stylesheet `<link>` carries Subresource Integrity (`sha384`), so the
  browser runs or applies a file only if it's byte for byte what the page was rendered with.
- The policy now has `'self'` in `script-src` and `style-src` on every page (before, only the chart pages
  had it in `script-src`). Everything else this site serves is JSON or images, sent with
  `X-Content-Type-Options: nosniff`, which stops a browser from running it as a script, and the page's own
  inline blocks are still allowed only by their hashes.
- The swap is done after each page is rendered and only where the shared text appears exactly once in its
  usual place, so a page can only lose inline code, never be broken by it. `tests/test_shared_assets.py`
  checks the links, the hashes, the cache rule and the order scripts run in.
