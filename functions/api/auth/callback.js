/**
 * Cloudflare Pages Function: /api/auth/callback
 *
 * Where Google sends the browser back after "Sign in with Google". Checks the state against the
 * cookie set by /api/auth/google, swaps the one-time code for Google's ID token (with the client
 * secret and the PKCE verifier, server to server), checks the token, then signs the browser in
 * and sends it to Your portfolio.
 *
 * The ID token comes straight from Google's token endpoint over HTTPS in answer to a request that
 * carried the client secret, so, as OpenID Connect allows (Core 1.0, section 3.1.3.7), its issuer,
 * audience, expiry and nonce are checked rather than its signature.
 *
 * Whatever goes wrong, the browser lands on the portfolio page with ?signin=failed and nothing
 * about why: no codes, tokens or Google error text ever reach the page or a log.
 */

import { json } from "../../_shared/guard.js";
import {
  STATE_COOKIE, STATE_MINUTES, accountsEnabled, clearCookie, findOrCreateUser, notAvailable, nowIso, readCookie,
  redirect, startSession,
} from "../../_shared/account.js";
import { callbackUrl } from "./google.js";

export const GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token";
const ISSUERS = new Set(["accounts.google.com", "https://accounts.google.com"]);
const UPSTREAM_TIMEOUT_MS = 8000;
const SAFE_STATE = /^[A-Za-z0-9_-]{20,100}$/;

function done(outcome, cookies = []) {
  return redirect(`/portfolio.html?signin=${outcome}#holdings`, [clearCookie(STATE_COOKIE), ...cookies]);
}

/** The middle part of a JWT, as an object, or null. */
export function jwtPayload(token) {
  const parts = String(token || "").split(".");
  if (parts.length !== 3) return null;
  try {
    const text = atob(parts[1].replace(/-/g, "+").replace(/_/g, "/"));
    const bytes = Uint8Array.from(text, (c) => c.charCodeAt(0));
    const body = JSON.parse(new TextDecoder().decode(bytes));
    return body && typeof body === "object" ? body : null;
  } catch {
    return null;
  }
}

/** The Google account an ID token is for, or null if any check fails. */
export function checkIdToken(payload, { clientId, nonce, now = Date.now() }) {
  if (!payload) return null;
  if (!ISSUERS.has(payload.iss)) return null;
  const aud = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
  if (!aud.includes(clientId)) return null;
  if (payload.azp && payload.azp !== clientId) return null;
  if (!(Number(payload.exp) * 1000 > now)) return null;
  if (payload.nonce !== nonce) return null;
  if (typeof payload.sub !== "string" || !/^[0-9]{1,64}$/.test(payload.sub)) return null;
  const email = payload.email_verified === true || payload.email_verified === "true" ? String(payload.email || "") : "";
  return {
    sub: payload.sub,
    email: email.slice(0, 254),
    name: String(payload.name || "").replace(/[\u0000-\u001f\u007f]+/g, " ").trim().slice(0, 100),
  };
}

async function exchangeCode(env, code, verifier, redirectUri) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), UPSTREAM_TIMEOUT_MS);
  try {
    const res = await fetch(GOOGLE_TOKEN_URL, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded", Accept: "application/json" },
      body: new URLSearchParams({
        code,
        client_id: env.GOOGLE_CLIENT_ID,
        client_secret: env.GOOGLE_CLIENT_SECRET,
        redirect_uri: redirectUri,
        grant_type: "authorization_code",
        code_verifier: verifier,
      }).toString(),
      signal: controller.signal,
    });
    if (!res.ok) return null;
    const body = await res.json();
    return body && typeof body.id_token === "string" ? body.id_token : null;
  } catch {
    return null;
  } finally {
    clearTimeout(timer);
  }
}

export async function onRequestGet(context) {
  const { env, request } = context;
  if (!accountsEnabled(env)) return notAvailable(context);
  const url = new URL(request.url);
  if (url.searchParams.get("error")) return done("cancelled");
  const state = url.searchParams.get("state") || "";
  const code = url.searchParams.get("code") || "";
  const cookieState = readCookie(request, STATE_COOKIE);
  if (!SAFE_STATE.test(state) || state !== cookieState || !code || code.length > 2048) return done("failed");

  const now = Date.now();
  const row = await env.DB.prepare("SELECT verifier, nonce, created_at FROM oauth_states WHERE state = ?").bind(state).first();
  // Each state works once.
  await env.DB.prepare("DELETE FROM oauth_states WHERE state = ?").bind(state).run();
  if (!row || String(row.created_at) < nowIso(now - STATE_MINUTES * 60000)) return done("failed");

  const idToken = await exchangeCode(env, code, row.verifier, callbackUrl(context));
  const profile = checkIdToken(jwtPayload(idToken), { clientId: env.GOOGLE_CLIENT_ID, nonce: row.nonce, now });
  if (!profile) return done("failed");

  const userId = await findOrCreateUser(env.DB, profile, now);
  const session = await startSession(env.DB, userId, now);
  return done("ok", [session]);
}

export async function onRequest(context) {
  if (context.request.method === "GET") return onRequestGet(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "GET" });
}
