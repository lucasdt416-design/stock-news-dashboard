-- Phone and browser alerts (functions/api/alerts.js). Nothing here is tied to an account: a row is
-- one device that turned alerts on, the keys its browser gave for encrypting messages to it, and
-- the tickers it asked about (no amounts). "Turn off" on the page deletes the row, and the daily
-- run deletes it when the browser's push service says the device has gone.
CREATE TABLE IF NOT EXISTS push_subscriptions (
  id TEXT PRIMARY KEY,            -- SHA-256 of the endpoint, base64url
  endpoint TEXT NOT NULL,         -- the browser push service's address for this device
  p256dh TEXT NOT NULL,           -- the device's public key, for encrypting messages to it
  auth TEXT NOT NULL,             -- the device's auth secret, for the same
  tickers TEXT NOT NULL,          -- JSON list of tickers, at most 100
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL,
  last_day TEXT NOT NULL          -- the briefing day alerts were last worked out for
);
