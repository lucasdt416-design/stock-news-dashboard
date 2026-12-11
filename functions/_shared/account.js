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
 * Only a SHA-256 hash of its token is stored. Anything that changes data also needs an Origin
 * header from this site.
 */

import { isAllowedOrigin, json } from "./guard.js";

export const SESSION_COOKIE = "__Host-sp_session";
export const STATE_COOKIE = "__Host-sp_oauth";
export const SESSION_DAYS = 30;
export const STATE_MINUTES = 10;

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

/**
 * A request that changes something has to come from this site's own pages. Browsers send Origin
 * with every PUT, POST and DELETE made by fetch, so a missing one is refused too.
 */
export function refuseForeignWrite(context) {
  const origin = context.request.headers.get("Origin");
  if (!origin || !isAllowedOrigin(origin, context)) {
    return json({ error: "Origin not allowed." }, 403, context);
  }
  if (context.request.headers.get("Sec-Fetch-Site") === "cross-site") {
    return json({ error: "Origin not allowed." }, 403, context);
  }
  return null;
}

/** The signed-in user for this request, or null. Expired sessions are treated as signed out. */
export async function currentUser(context, now = Date.now()) {
  const token = readCookie(context.request, SESSION_COOKIE);
  if (!token || token.length > 100) return null;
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

/** Starts a session for a user and returns the Set-Cookie header for it. */
export async function startSession(db, userId, now = Date.now()) {
  const token = randomToken();
  const hash = await sha256(token);
  await db.prepare("INSERT INTO sessions (token_hash, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)")
    .bind(hash, userId, nowIso(now), nowIso(now + SESSION_DAYS * 86400000)).run();
  return setCookie(SESSION_COOKIE, token, SESSION_DAYS * 86400);
}

/** Finds the user for a Google account, or adds one. Email and name are refreshed each sign-in. */
export async function findOrCreateUser(db, profile, now = Date.now()) {
  const existing = await db.prepare("SELECT id FROM users WHERE google_sub = ?").bind(profile.sub).first();
  if (existing) {
    await db.prepare("UPDATE users SET email = ?, name = ? WHERE id = ?")
      .bind(profile.email, profile.name, existing.id).run();
    return existing.id;
  }
  const id = randomToken(16);
  await db.prepare("INSERT INTO users (id, google_sub, email, name, created_at) VALUES (?, ?, ?, ?, ?)")
    .bind(id, profile.sub, profile.email, profile.name, nowIso(now)).run();
  return id;
}

/** Removes a user and everything kept for them. */
export async function deleteUser(db, userId) {
  await db.batch([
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
