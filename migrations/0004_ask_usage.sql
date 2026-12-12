-- "Ask about your stocks" (functions/api/ask.js): how many questions each person asked today, so
-- the daily limit holds. Apply with: npx wrangler d1 migrations apply stockpulse-accounts --remote
-- Only counts are kept, never the questions or the answers. A row is keyed by a hash of the
-- person's Google account id, not their StockPulse id, so deleting the account and signing up
-- again doesn't reset the day's limit. Rows more than two days old are deleted as new ones come in.
CREATE TABLE IF NOT EXISTS ask_usage (
  who TEXT NOT NULL,              -- SHA-256 of "ask:" + the Google account id, base64url
  day TEXT NOT NULL,              -- UTC day, YYYY-MM-DD
  answers INTEGER NOT NULL DEFAULT 0,  -- answers given today (the limit is 2)
  checks INTEGER NOT NULL DEFAULT 0,   -- topic checks made today (bounded too, as each costs a small call)
  PRIMARY KEY (who, day)
);
