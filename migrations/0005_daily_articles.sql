-- "Your daily article" (functions/api/article.js): one short article a day about each signed-in
-- person's holdings, written by Claude Haiku the first time they open it that day and then kept, so
-- it costs at most one call per person per day. Apply with:
--   npx wrangler d1 migrations apply stockpulse-accounts --remote
-- A row is keyed by a hash of the person's Google account id, so deleting the account and signing up
-- again doesn't give a second article that day; deleting the account clears the article's text at
-- once. Rows more than two days old are deleted as new ones come in.
CREATE TABLE IF NOT EXISTS daily_articles (
  who TEXT NOT NULL,              -- SHA-256 of "article:" + the Google account id, base64url
  day TEXT NOT NULL,              -- UTC day, YYYY-MM-DD
  state TEXT NOT NULL,            -- writing, done, retry (Claude couldn't be reached) or gave_up
  tries INTEGER NOT NULL DEFAULT 1,     -- calls started today (at most 2: one more only if the first never reached Claude)
  started_at INTEGER NOT NULL,          -- when the latest try started, in ms, so a stuck one can be taken over
  headline TEXT,
  body TEXT,
  tickers TEXT,                   -- the tickers it was written from, comma-separated
  made_at TEXT,                   -- when it was written, ISO time
  PRIMARY KEY (who, day)
);

-- How many articles the whole site started today, so a rush of new accounts can't use up the credits.
CREATE TABLE IF NOT EXISTS article_site_usage (
  day TEXT PRIMARY KEY,           -- UTC day, YYYY-MM-DD
  made INTEGER NOT NULL DEFAULT 0
);
