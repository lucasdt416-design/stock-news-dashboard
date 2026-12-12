# StockPulse

**A free, calm way to follow companies through what they actually publish:** their SEC filings, results, press releases and the news about them, with every number checked against its source.

[![Live site](https://img.shields.io/badge/live-stock--news--dashboard.pages.dev-0071e3)](https://stock-news-dashboard.pages.dev)
[![Daily build](https://github.com/lucasdt416-design/stock-news-dashboard/actions/workflows/daily-run.yml/badge.svg)](https://github.com/lucasdt416-design/stock-news-dashboard/actions/workflows/daily-run.yml)
[![Tests](https://github.com/lucasdt416-design/stock-news-dashboard/actions/workflows/ci.yml/badge.svg)](https://github.com/lucasdt416-design/stock-news-dashboard/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**Live site: [stock-news-dashboard.pages.dev](https://stock-news-dashboard.pages.dev)**. No ads, no tracking, and no account needed (signing in with Google is optional, to keep your portfolio on every device).

StockPulse is an open-source stock news dashboard and SEC filings tracker: earnings results read straight from 10-Q and 10-K filings, insider trades, press releases, an earnings calendar, an economy dashboard and a private portfolio checker, rebuilt every morning by a Python pipeline on GitHub Actions and served as a static site on Cloudflare Pages.

If it's useful to you, a ⭐ on the repo helps other people find it.

<p>
  <img src="docs/images/moves-desktop.png" alt="The Moves page on a desktop: NVIDIA's price over three months against the S&P 500, with its three biggest days numbered and explained." width="68%">
  <img src="docs/images/moves-phone.png" alt="A Moves card on a phone, in dark mode: AMD's biggest days, each set against the S&P 500 and its peers." width="28%">
</p>

## What it does

It follows the 300 largest companies in the S&P 500 and updates every morning.

- **Moves** shows one card per company, the ones that stood out from the market most first. Each card marks the company's biggest days and says whether each was **its own move, the market's, or its peers'**, with the numbers, then lists what was published that day. It never claims a story caused a move.
- **Feed** shows stories from the last 30 days, most important first. News that never names the company it's filed under, and stock-picking listicles, sink to the bottom.
- **Company pages** show results read straight from 10-Q and 10-K filings, insider trades, press releases, upcoming dates, customers, suppliers and competitors, and three months against peers and the S&P 500.
- **Calendar** lists earnings calls, dividends and filing deadlines.
- **Economy** shows the Fed rate, the 10-year yield, inflation, oil and unemployment from FRED, and when the next releases are due.
- **Your portfolio** is where you put in the stocks you own. It shows which sectors you're in, where the money is concentrated, bets your holdings share (the same customers, suppliers or themes), and gain or loss against the S&P 500. A calculator answers "what if I'd put $1,000 into this five years ago?". **Returns** takes your buys and sells (typed in, or your broker's history file) and shows what you've really made since your first trade, a yearly rate, and how the same money would have done in the S&P 500, plus gains and losses on your sales for each year (average cost, the method Canada's adjusted cost base uses) with a spreadsheet download. The **Briefing** tab opens with a morning recap: a few tap-through cards, like stories, on how your stocks moved on the last trading day next to the S&P 500 and Nasdaq-100, what's coming this week and one story worth reading, which you can share as a picture or text without any dollar amounts. Below it: **earnings results** for anything you hold or watch that reported in the past two weeks (beat or miss against Wall Street's estimate, and how the stock moved), and a **watchlist** of companies you don't own yet with their news, big days, results and next dates. The Overview's dividends section adds a month-by-month estimate of the next 12 months. StockPulse can be added to a phone's home screen like an app, and can send an alert (no account needed) when something you hold or watch reports, files something important or has a big day; turning that on is in [docs/alerts-setup.md](docs/alerts-setup.md). Signed in, you can ask Claude Haiku up to 2 questions a day about your stocks, answered from StockPulse's own stories, and get a short daily article about your holdings written from them (turning both on, with your own Anthropic API key, is in [docs/ask-setup.md](docs/ask-setup.md)), and make a private calendar link that shows earnings, dividend and filing dates for what you hold in Google Calendar, Apple Calendar or Outlook. Your holdings stay in your browser unless you sign in with Google, which keeps them in your account so they show on your phone and computer. Turning sign-in on is in [docs/accounts-setup.md](docs/accounts-setup.md).
- **For you** covers the companies and sectors you follow, and can learn from what you read. All of that stays in your browser.

## Where the data comes from

| What | Source |
|---|---|
| Filings, results figures, insider trades, company names | [SEC EDGAR](https://www.sec.gov/edgar) |
| Press releases | Each company's own newsroom feed |
| News, earnings dates, ticker lookup | [Finnhub](https://finnhub.io) (free plan) |
| Stock prices, and the monthly price history behind Your portfolio | Yahoo Finance |
| Economy figures | [FRED](https://fred.stlouisfed.org), Federal Reserve Bank of St. Louis |
| Economic release dates | Federal Reserve, Bureau of Labor Statistics, Energy Information Administration |
| One-line summaries | Google Gemini (free tier). A summary is thrown out if it has a number its source doesn't. |

A figure only appears if it was read from its source. When a source can't be reached, the site keeps the last real reading with its date, or shows nothing.

## How it works

A Python pipeline runs on GitHub Actions every morning:

1. **Collect** filings, press releases and news, and read the figures out of each filing.
2. **Clean up:** remove duplicates, classify and score each story, and link companies to their customers and suppliers.
3. **Summarise** the important stories with Gemini.
4. **Build** a static site with Jinja templates and deploy it to Cloudflare Pages.

There's no server, database host or build step. SQLite is carried between runs in the Actions cache, and the pages are plain HTML, CSS and JavaScript under a strict Content Security Policy.

## Run it yourself

```bash
git clone https://github.com/lucasdt416-design/stock-news-dashboard.git
cd stock-news-dashboard
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python scripts/run_local.py     # collect, score and build into site/
open site/index.html
```

It works without any keys, but some parts fill in only with a key:

| Variable | What it adds |
|---|---|
| `FINNHUB_API_KEY` | News articles, earnings dates and the live ticker lookup |
| `GEMINI_API_KEY` | One-line summaries. Optional: `GEMINI_MODEL` pins a model, and `GEMINI_MAX_BATCHES` (default 12) caps requests per run |
| `SEC_EDGAR_USER_AGENT` | Your contact string for SEC requests, which the SEC asks for |

`python scripts/build_demo.py` builds a demo site from made-up stories with no network or keys, which is handy for working on the design.

### Add companies

Names, SEC numbers and sectors come from the SEC's free lists:

```bash
python scripts/add_companies.py PEP NFLX LLY --dry-run   # look first
python scripts/add_companies.py PEP NFLX LLY             # then add to data/watchlist.yaml
```

Each company gets its own page, and Finnhub calls are paced to the free plan's limit.

### Deploy your own copy

Fork the repo, then add these repository secrets:
- `CLOUDFLARE_API_TOKEN`
- `CLOUDFLARE_ACCOUNT_ID`
- `CLOUDFLARE_PROJECT_NAME`
- optionally, the keys above

[`daily-run.yml`](.github/workflows/daily-run.yml) runs every day at 11:00 UTC and on demand.

If your copy lives at a different address, set `SITE_URL` (for example `https://my-copy.pages.dev`) so the canonical links, sitemap and link previews point at it. [`pipeline/seo.py`](pipeline/seo.py) writes those, plus `robots.txt`, after each build.

## Tests

```bash
pip install -r requirements-dev.txt
pytest                                   # about 450 tests
python scripts/check_following.py       # walks through the site in a real browser (Playwright)
python scripts/check_portfolio.py       # the same for Your portfolio, and checks what it sends
node --test tests/node/*.test.mjs       # the site's functions, sign-in and saving, and the portfolio page's sums
```

## Not investment advice

Everything here is for information only. Prices and figures can be late or wrong, so check the linked source before relying on anything.

## License

[MIT](LICENSE)
