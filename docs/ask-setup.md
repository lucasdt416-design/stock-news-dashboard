# Turning on "Ask about your stocks"

Signed-in people can ask StockPulse a question about stocks, on **Your portfolio → Briefing → Ask
about your stocks**. Claude Haiku (`claude-haiku-5-5`) answers it from the tickers saved to their
account and StockPulse's own recent stories, prices and dates for them. Until the steps below are
done, the box doesn't appear and nothing else changes.

It uses your own Anthropic API credits. What keeps the bill small:

- **Signed in only.** Strangers can't ask anything.
- **2 answers a day per person** (a UTC day, so it resets at 7 PM Toronto time in winter). The count is
  kept under a scrambled form of the person's Google account ID, so deleting the account and signing
  up again doesn't reset it.
- **Off-topic questions get no answer and don't count.** A free check on the server stops anything
  with no ticker, company name or market words before any call. Anything that passes gets a tiny
  yes-or-no call to Haiku that nobody sees; only a "yes" goes on to a real answer. An off-topic
  question only ever shows the site's own notice, "This only answers questions about stocks."
- **Limits for the whole site:** at most 300 answers and 1,000 topic checks a day across everyone
  (`SITE_DAILY_ANSWERS` and `SITE_DAILY_CHECKS` in `functions/_shared/ask.js`), and 10 topic checks a
  day per person.
- **A failed call doesn't count** against the person's 2.

Haiku costs $0.10 per million input tokens and $0.50 per million output tokens, and a question with
its context is a few thousand tokens, so 300 answers a day is a few cents.

## 1. The database

Accounts must be on ([accounts-setup.md](accounts-setup.md)). Then apply the new table:

```bash
npx wrangler d1 migrations apply stockpulse-accounts --remote
```

It adds `0004_ask_usage.sql`, which keeps only counts: never the questions or the answers.

## 2. An API key

1. In the [Claude Console](https://platform.claude.com), make a workspace just for StockPulse and an
   API key in it. Give the workspace a monthly spend limit (for example $5), so nothing can run up
   more than that whatever happens.
2. Don't paste the key into a chat, an issue or a file in this repository.

## 3. Add it to Cloudflare

In Cloudflare, **Workers & Pages → stock-news-dashboard → Settings → Variables and Secrets**, add
`ANTHROPIC_API_KEY` as a **Secret** for Production, with the key as its value. It takes effect on the
next deploy (the next morning's run, or **Run workflow** on the daily run in GitHub's Actions tab).

The key isn't needed in GitHub: only the site's server functions use it, so it stays in Cloudflare.
It goes in the header of calls to `https://api.anthropic.com/v1/messages` and nowhere else; it's never
in the page, in the site's files or in anything sent back to a browser (`tests/node/ask.test.mjs`
checks this).

## 4. Check it

1. Sign in on the live site and open **Your portfolio → Briefing**. "Ask about your stocks" should be
   there, with "2 of 2 questions left today".
2. Ask something about a stock you hold, like "Why did NVDA move this week?".
3. Ask something that isn't about stocks, like "What's a good pasta recipe?". You should see only
   "This only answers questions about stocks", and still have the same number left.

If the box doesn't show, open `/api/ask` while signed in: `{"available":false}` means the key (at
least 20 characters) or the database isn't seen yet.

## Turning it off

Delete the `ANTHROPIC_API_KEY` secret in Cloudflare (or the key in the Claude Console). The box
disappears on the next deploy, and nothing else changes.
