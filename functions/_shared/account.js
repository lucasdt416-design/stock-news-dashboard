/**
 * Accounts for Your portfolio: sign-in with Google, sessions and the checks every account
 * endpoint shares. Used by /api/auth/*, /api/account and /api/portfolio.
 *
 * Accounts are optional. They are switched on only when the Pages project has all three of:
 *   DB                    a Cloudflare D1 database (migrations/0001_accounts.sql)
 *   GOOGLE_CLIENT_ID      from the Google Cloud console
 *   GOOGLE_CLIENT_SECRET  from the Google Cloud console
 * Without them every account endpoint answers { available: false } and the site works as before,
 * with holdings kept in the browser only. docs/accounts-setup.md has the steps.
 *
 * The session cookie is HttpOnly, Secure, SameSite=Lax and __Host- prefixed, so page scripts can't
 * read it, it never goes over plain http, and other sites can't send it with a form or fetch.
 * Only a SHA-256 hash of its token is stored. Each sign-in starts a new session and ends any the
 * browser already had; one person keeps at most MAX_SESSIONS. Anything that changes data needs an
 * Origin header that is exactly this site's own address (ALLOWED_ORIGINS doesn't count here).
 */

import { json, ownOrigin } from "./guard.js";

export const SESSION_COOKIE = "__Host-sp_session";
export const STATE_COOKIE = "__Host-sp_oauth";
export const SESSION_DAYS = 30;
export const STATE_MINUTES = 10;
export const MAX_SESSIONS = 10;
export const TOKEN_SHAPE = /^[A-Za-z0-9_-]{43}$/;

export function accountsEnabled(env) {
  return Boolean(env && env.DB && env.GOOGLE_CLIENT_ID && env.GOOGLE_CLIENT_SECRET);
}

export function notAvailable(context) {
  return json({ available: false, error: "Accounts aren't switched on for this site." }, 503, context);
}

export function nowIso(now = Date.now()) {
  return new Date(now).toISOString();
}

/** base64url without padding, from bytes. */
export function base64url(bytes) {
  let text = "";
  for (const b of new Uint8Array(bytes)) text += String.fromCharCode(b);
  return btoa(text).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** A random token: 32 bytes, so it can't be guessed. */
export function randomToken(bytes = 32) {
  const buf = new Uint8Array(bytes);
  crypto.getRandomValues(buf);
  return base64url(buf);
}

export async function sha256(text) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  return base64url(digest);
}

export function readCookie(request, name) {
  const header = request.headers.get("Cookie") || "";
  for (const part of header.split(";")) {
    const at = part.indexOf("=");
    if (at < 0) continue;
    if (part.slice(0, at).trim() === name) return part.slice(at + 1).trim();
  }
  return "";
}

export function setCookie(name, value, maxAgeSeconds) {
  return `${name}=${value}; Path=/; Max-Age=${maxAgeSeconds}; HttpOnly; Secure; SameSite=Lax`;
}

export function clearCookie(name) {
  return `${name}=; Path=/; Max-Age=0; HttpOnly; Secure; SameSite=Lax`;
}

/** Compares two strings in time that doesn't depend on where they first differ. */
export function sameText(a, b) {
  const x = new TextEncoder().encode(String(a));
  const y = new TextEncoder().encode(String(b));
  let diff = x.length ^ y.length;
  for (let i = 0; i < Math.max(x.length, y.length); i += 1) diff |= (x[i] || 0) ^ (y[i] || 0);
  return diff === 0;
}

/**
 * A request that changes something has to come from this site's own pages. Browsers send Origin
 * with every PUT, POST and DELETE made by fetch, so a missing one is refused too. Only this exact
 * site counts: not ALLOWED_ORIGINS, not a sibling subdomain. Where the browser says where the
 * request came from (Sec-Fetch-Site), it has to say same-origin.
 */
export function refuseForeignWrite(context) {
  const origin = context.request.headers.get("Origin");
  if (!origin || origin !== ownOrigin(context)) {
    return json({ error: "Origin not allowed." }, 403, context);
  }
  const site = context.request.headers.get("Sec-Fetch-Site");
  if (site && site !== "same-origin") {
    return json({ error: "Origin not allowed." }, 403, context);
  }
  return null;
}

/** The session token in this request's cookie, if it has the shape ours have; "" otherwise. */
export function sessionToken(request) {
  const token = readCookie(request, SESSION_COOKIE);
  return TOKEN_SHAPE.test(token) ? token : "";
}

/**
 * The request body as JSON, read no further than maxBytes. { tooBig } when it's larger (even if
 * Content-Length lies), { bad } when it isn't JSON.
 */
export async function readJson(request, maxBytes) {
  const declared = Number(request.headers.get("Content-Length"));
  if (Number.isFinite(declared) && declared > maxBytes) return { tooBig: true };
  if (!request.body) return { bad: true };
  const reader = request.body.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > maxBytes) {
      try { await reader.cancel(); } catch { /* already closed */ }
      return { tooBig: true };
    }
    chunks.push(value);
  }
  const bytes = new Uint8Array(size);
  let at = 0;
  for (const c of chunks) { bytes.set(c, at); at += c.byteLength; }
  try {
    return { value: JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)) };
  } catch {
    return { bad: true };
  }
}

/**
 * Runs a handler and turns anything it throws (a database hiccup, say) into a plain answer that
 * says nothing about why, instead of Cloudflare's error page.
 */
export async function safely(context, handler, fallback) {
  try {
    return await handler(context);
  } catch {
    return fallback ? fallback() : json({ error: "Something went wrong. Try again in a little while." }, 500, context);
  }
}

/** The signed-in user for this request, or null. Expired sessions are treated as signed out. */
export async function currentUser(context, now = Date.now()) {
  const token = sessionToken(context.request);
  if (!token) return null;
  const hash = await sha256(token);
  const row = await context.env.DB.prepare(
    "SELECT users.id AS id, users.email AS email, users.name AS name, sessions.expires_at AS expires_at " +
    "FROM sessions JOIN users ON users.id = sessions.user_id WHERE sessions.token_hash = ?",
  ).bind(hash).first();
  if (!row) return null;
  if (String(row.expires_at) <= nowIso(now)) {
    await context.env.DB.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(hash).run();
    return null;
  }
  return { id: row.id, email: row.email, name: row.name, tokenHash: hash };
}

/**
 * Starts a fresh session for a user and returns the Set-Cookie header for it. Any session the
 * browser already had is ended first (so a token someone planted before sign-in is worthless after
 * it), the user's expired sessions are cleared, and only their MAX_SESSIONS newest are kept.
 */
export async function startSession(db, userId, now = Date.now(), previousToken = "") {
  const token = randomToken();
  const hash = await sha256(token);
  const steps = [];
  if (previousToken) steps.push(db.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(await sha256(previousToken)));
  steps.push(
    db.prepare("DELETE FROM sessions WHERE user_id = ? AND expires_at <= ?").bind(userId, nowIso(now)),
    db.prepare("INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)")
      .bind(hash, userId, nowIso(now), nowIso(now + SESSION_DAYS * 86400000)),
    db.prepare(
      "DELETE FROM sessions WHERE user_id = ? AND token_hash NOT IN " +
      "(SELECT token_hash FROM sessions WHERE user_id = ? ORDER BY created_at DESC, rowid DESC LIMIT ?)",
    ).bind(userId, userId, MAX_SESSIONS),
  );
  await db.batch(steps);
  return setCookie(SESSION_COOKIE, token, SESSION_DAYS * 86400);
}

/**
 * Finds the user for a Google account, or adds one. Email and name are refreshed each sign-in.
 * Safe when the same new person finishes signing in twice at once: the second insert is ignored.
 */
export async function findOrCreateUser(db, profile, now = Date.now()) {
  await db.prepare("INSERT OR IGNORE INTO users (id, google_sub, email, name, created_at) VALUES (?, ?, ?, ?, ?)")
    .bind(randomToken(16), profile.sub, profile.email, profile.name, nowIso(now)).run();
  const row = await db.prepare("SELECT id FROM users WHERE google_sub = ?").bind(profile.sub).first();
  await db.prepare("UPDATE users SET email = ?, name = ? WHERE id = ?").bind(profile.email, profile.name, row.id).run();
  return row.id;
}

/** Removes a user and everything kept for them. */
export async function deleteUser(db, userId) {
  // Today's daily article is kept under a hash of the Google account id (see api/article.js):
  // clear its text now, but keep the row so a new sign-up doesn't get a second one that day.
  // Done on its own so deleting an account still works on a database without that table yet.
  const row = await db.prepare("SELECT google_sub FROM users WHERE id = ?").bind(userId).first();
  const articleWho = await sha256(`article:${row ? row.google_sub : userId}`);
  try {
    await db.prepare("UPDATE daily_articles SET headline = NULL, body = NULL, tickers = NULL WHERE who = ?").bind(articleWho).run();
  } catch {
    // No daily_articles table: there's no article to clear.
  }
  await db.batch([
    db.prepare("DELETE FROM calendar_feeds WHERE user_id = ?").bind(userId),
    db.prepare("DELETE FROM portfolios WHERE user_id = ?").bind(userId),
    db.prepare("DELETE FROM sessions WHERE user_id = ?").bind(userId),
    db.prepare("DELETE FROM users WHERE id = ?").bind(userId),
  ]);
}

/** Answers that also clear a cookie, or redirect. */
export function redirect(location, cookies = []) {
  const headers = new Headers({ Location: location, "Cache-Control": "no-store", "Referrer-Policy": "no-referrer" });
  cookies.forEach((c) => headers.append("Set-Cookie", c));
  return new Response(null, { status: 302, headers });
}

export function withCookies(response, cookies) {
  const headers = new Headers(response.headers);
  cookies.forEach((c) => headers.append("Set-Cookie", c));
  return new Response(response.body, { status: response.status, headers });
}
