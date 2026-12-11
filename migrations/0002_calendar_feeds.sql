-- Private calendar links: one per person at most. A calendar app (Google, Apple, Outlook) polls
-- the link to show earnings, dividend and filing dates for what that person holds.
-- Apply with: npx wrangler d1 migrations apply stockpulse-accounts --remote
-- Only a SHA-256 hash of the link's secret is stored, so a copy of this table can't be used to
-- read anyone's calendar. Making a new link replaces the old one, which stops working at once.
CREATE TABLE IF NOT EXISTS calendar_feeds (
  user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  created_at TEXT NOT NULL
);
