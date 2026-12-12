# Turning on accounts (Google sign-in)

Accounts are optional. Until the three settings at the end of this page are in place, the site works exactly as before: the portfolio lives in the browser and the sign-in box doesn't show. Nothing here costs money on the free plans of Google Cloud and Cloudflare.

You need about 20 minutes, a Google account, and access to the Cloudflare account that hosts the site. The live address used below is `https://stock-news-dashboard.pages.dev`; if yours is different, use yours everywhere it appears.

## 1. Make the Google sign-in app

1. Open [console.cloud.google.com](https://console.cloud.google.com) and sign in.
2. At the top, open the project picker and choose **New project**. Name it `StockPulse` and press **Create**. Make sure it's selected afterwards.
3. In the menu, go to **APIs & Services → OAuth consent screen** (on newer screens this is **Google Auth Platform → Branding**). Press **Get started**.
   - **App name:** `StockPulse`
   - **User support email:** your email
   - **Audience:** **External**
   - **Contact email:** your email
   - Read Google's user data policy and agree to it yourself if you're happy with it, then press **Create**.
4. Under **Branding**, add `https://stock-news-dashboard.pages.dev` as the app's home page and `https://stock-news-dashboard.pages.dev/about.html` as the privacy policy link, and add `stock-news-dashboard.pages.dev` under **Authorized domains**. Save.
5. Under **Data access** (or **Scopes**), the app only needs the three basic ones: `openid`, `.../auth/userinfo.email` and `.../auth/userinfo.profile`. These don't need Google's review.
6. Under **Audience**, press **Publish app** so that anyone can sign in, not only test users you list. With only the basic scopes, Google doesn't ask for verification.
7. Go to **Clients** (or **APIs & Services → Credentials → Create credentials → OAuth client ID**).
   - **Application type:** **Web application**
   - **Name:** `StockPulse site`
   - **Authorized JavaScript origins:** leave empty.
   - **Authorized redirect URIs:** add exactly
     `https://stock-news-dashboard.pages.dev/api/auth/callback`
   - Press **Create**.
8. Google shows a **Client ID** and a **Client secret**. Copy both somewhere safe for step 3. Treat the secret like a password: don't paste it into the code, an issue or a chat.

They look like this (these are placeholders, not real values):

```
GOOGLE_CLIENT_ID=YOUR_CLIENT_ID.apps.googleusercontent.com
GOOGLE_CLIENT_SECRET=YOUR_CLIENT_SECRET
```

## 2. Make the database

Accounts are kept in Cloudflare D1, Cloudflare's free database. Run these from the repository folder on your computer (you need Node 22):

```bash
npx wrangler login
npx wrangler d1 create stockpulse-accounts
npx wrangler d1 migrations apply stockpulse-accounts --remote
```

The second command prints the new database's name and id. The third makes the tables from the files in [`migrations/`](../migrations/) (`0001_accounts.sql`, `0002_calendar_feeds.sql`, `0003_push_subscriptions.sql`, `0004_ask_usage.sql`, then `0005_daily_articles.sql`) and asks you to confirm. If you already ran it before, run the third command again: it applies only the new files.

The free plan allows 5 million rows read and 100,000 written a day and 5 GB in all, far more than the site will use.

## 3. Connect them to the site

In the Cloudflare dashboard, open **Workers & Pages → stock-news-dashboard → Settings**.

1. Under **Bindings**, press **Add → D1 database**. Set **Variable name** to `DB` and pick `stockpulse-accounts`. Do this for **Production** (and **Preview** if you want sign-in on preview copies too).
2. Under **Variables and Secrets**, add two of type **Secret** for Production:
   - `GOOGLE_CLIENT_ID`: the Client ID from step 1
   - `GOOGLE_CLIENT_SECRET`: the Client secret from step 1
3. Settings take effect on the next deploy. Run the **Daily Pipeline** workflow by hand from the Actions tab, or wait for tomorrow's run.

Keep these in the dashboard. Don't add a `wrangler.toml` for them: the daily deploy relies on the dashboard's settings.

## 4. Check it

1. Open `https://stock-news-dashboard.pages.dev/portfolio.html`. A box near the top should offer **Sign in with Google**.
2. Sign in. You should land back on the Holdings tab with "Signed in as …".
3. Add a holding, then open the same page on your phone and sign in there. The holding should be there.
4. On the Briefing tab, press **Make my calendar link**, copy it, and add it in Google Calendar (Other calendars, +, From URL). Upcoming earnings or dividend dates for your holdings should appear within a few hours; Google decides how often it checks.

If the box doesn't show, `https://stock-news-dashboard.pages.dev/api/account` tells you whether the site sees its settings: `{"available":false}` means one of the three (`DB`, `GOOGLE_CLIENT_ID`, `GOOGLE_CLIENT_SECRET`) is missing. If Google says **redirect_uri_mismatch**, the address in step 1.7 doesn't exactly match the site's address.

## What's stored, and how it's kept safe

- **Who you are:** Google's ID for the account, the email address (only if Google says it's verified) and the name. Nothing else from the Google account is asked for.
- **The portfolio:** holdings and logged trades, as one record per person, at most 200 holdings and 2,000 trades.
- **Sign-in sessions:** a random token in an HttpOnly, Secure cookie for 30 days. Only a SHA-256 hash of it is stored, so a copy of the database can't be used to sign in.
- Sign-in uses Google's code flow with PKCE, a one-time state and a nonce, each checked on the way back, and the token Google sends is checked for Google's signature, this site's client ID, expiry and the nonce. Each sign-in gets a fresh session and ends any old one in that browser. Saves only accept requests from the site's own pages, and each person can only read and write their own portfolio. Two devices saving at once don't overwrite each other: the second is asked which copy to keep.
- **The calendar link (optional):** a person can make a private link that Google Calendar, Apple Calendar or Outlook subscribes to, at `/api/ical/<secret>.ics`. It lists earnings, dividend and filing dates for the stocks they hold, from the site's own public event list, and nothing else: no share counts, prices or amounts. The secret is 32 random bytes, shown once, and only its SHA-256 is stored. Calendar apps can't sign in, so anyone with the link can see the tickers; making a new link or turning it off stops the old one at once.
- "Delete my account" removes the person, their sessions, their portfolio and their calendar link at once. D1's own backups (Time Travel) can keep deleted rows for up to 30 days before they're gone for good.
- Google's signature on every sign-in is checked against Google's published keys, so the site needs to reach `www.googleapis.com` as well as `oauth2.googleapis.com`. Cloudflare allows both by default.
