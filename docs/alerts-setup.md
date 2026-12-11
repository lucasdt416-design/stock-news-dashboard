# Turning on phone and browser alerts

StockPulse can send an alert to someone's phone or computer when a stock they hold or watch reports
earnings, files something important with the SEC, or has a big day. People turn alerts on themselves
on **Your portfolio → Briefing → StockPulse on your phone**. No account is needed, and the site works
the same without any of this: until it's set up, the page only shows how to add StockPulse to a
home screen.

Alerts are free. They go through each browser's own push service (Google for Chrome and Android,
Apple for Safari and iPhone, Mozilla for Firefox, Microsoft for Edge on Windows), which charge
nothing. They need the same Cloudflare D1 database as accounts.

## 1. The database

If you set up accounts ([accounts-setup.md](accounts-setup.md)), apply the new table:

```bash
npx wrangler d1 migrations apply stockpulse-accounts --remote
```

It adds `0003_push_subscriptions.sql`. If you haven't set up accounts, follow step 2 and the `DB`
binding in step 3 of that guide; Google sign-in itself isn't needed for alerts.

## 2. Make the keys

On your own computer, from the repository folder (Node 22):

```bash
node scripts/make_vapid_keys.mjs
```

It prints `VAPID_PUBLIC_KEY=…` and `VAPID_PRIVATE_KEY=…`. Make a long random run secret too, for
example with `openssl rand -base64 48`. Keep all of them out of the repository.

## 3. Add them to Cloudflare and GitHub

In Cloudflare, **Workers & Pages → stock-news-dashboard → Settings → Variables and Secrets**, add these
as **Secret** for Production:

- `VAPID_PUBLIC_KEY` and `VAPID_PRIVATE_KEY`: from step 2
- `VAPID_SUBJECT`: how a push service can reach the site's owner, as `mailto:you@example.com` or the
  site's `https://` address
- `PUSH_RUN_SECRET`: the run secret (at least 32 characters)

In GitHub, **Settings → Secrets and variables → Actions**, add:

- `PUSH_RUN_SECRET`: the same run secret
- `SITE_URL`: the site's address, for example `https://stock-news-dashboard.pages.dev`

Settings take effect on the next deploy. After that, each morning's run deploys the new briefing and
then calls `/api/alerts-run` (with `scripts/send_alerts.py`), which sends each device at most one
alert for what's new since its last one.

Making a new key pair turns off everyone's alerts: their browsers have to turn them on again. Changing
the run secret only needs the two copies to match.

## 4. Check it

1. Open `/api/alerts` on the live site. `{"available":true,…}` means the keys and database are seen;
   `{"available":false}` means one of `DB`, `VAPID_PUBLIC_KEY`, `VAPID_PRIVATE_KEY` or `VAPID_SUBJECT`
   is missing or not in the right form.
2. On an Android phone in Chrome, open Your portfolio, go to Briefing, press **Turn on alerts**, allow
   notifications, then **Send a test alert**. It should arrive within seconds.
3. On an iPhone (iOS 16.4 or later): in Safari, Share → **Add to Home Screen**, open StockPulse from the
   home screen, then do the same. Apple only allows alerts for sites added to the home screen.
4. Run the **Daily Pipeline** workflow by hand; its last step prints how many devices were checked and
   sent to.
