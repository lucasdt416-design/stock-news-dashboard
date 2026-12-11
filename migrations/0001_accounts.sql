-- Accounts for Your portfolio. Cloudflare D1 (SQLite), bound to the Pages project as DB.
-- Apply with: npx wrangler d1 migrations apply stockpulse-accounts --remote
-- See docs/accounts-setup.md.

-- One row per person who has signed in with Google. google_sub is Google's own id for the
-- account, which never changes; the email is kept only to show who is signed in.
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  google_sub TEXT NOT NULL UNIQUE,
  email TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL DEFAULT '',
  created_at TEXT NOT NULL
);

-- A signed-in browser. Only a SHA-256 hash of the cookie's token is stored, so a copy of this
-- table can't be used to sign in.
CREATE TABLE IF NOT EXISTS sessions (
  token_hash TEXT PRIMARY KEY,
  user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at TEXT NOT NULL,
  expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS sessions_user ON sessions(user_id);

-- A sign-in that has started but not come back from Google yet. Lives ten minutes at most.
CREATE TABLE IF NOT EXISTS oauth_states (
  state TEXT PRIMARY KEY,
  verifier TEXT NOT NULL,
  nonce TEXT NOT NULL,
  created_at TEXT NOT NULL
);

-- Holdings and trades: one checked JSON document per person, with a revision number so two
-- devices saving at once can't silently overwrite each other.
CREATE TABLE IF NOT EXISTS portfolios (
  user_id TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
  doc TEXT NOT NULL,
  rev INTEGER NOT NULL,
  updated_at TEXT NOT NULL
);
