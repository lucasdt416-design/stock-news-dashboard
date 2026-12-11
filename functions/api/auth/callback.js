/**
 * Cloudflare Pages Function: /api/auth/callback
 *
 * Where Google sends the browser back after "Sign in with Google". Checks the state against the
 * cookie set by /api/auth/google, swaps the one-time code for Google's ID token (with the client
 * secret and the PKCE verifier, server to server), checks the token's signature and claims
 * (_shared/google_id_token.js), then signs the browser in with a fresh session and sends it to
 * Your portfolio.
 *
 * Whatever goes wrong, the browser lands on the portfolio page with ?signin=failed and nothing
 * about why: no codes, tokens or Google error text ever reach the page or a log.
 */

import { createGuard, json } from "../../_shared/guard.js";
import {
  STATE_COOKIE, STATE_MINUTES, accountsEnabled, clearCookie, findOrCreateUser, notAvailable, nowIso, readCookie,
  redirect, safely, sameText, sessionToken, startSession,
} from "../../_shared/account.js";
import { verifyIdToken } from "../../_shared/google_id_token.js";
import { callbackUrl } from "./google.js";

export const GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token";
const UPSTREAM_TIMEOUT_MS = 8000;
const SAFE_STATE = /^[A-Za-z0-9_-]{43}$/;
const guard = createGuard({ header: "X-Auth-Back", cacheSeconds: 1, maxPerVisitor: 20, maxUpstream: 600 });

function done(outcome, cookies = []) {
  return redirect(`/portfolio.html?signin=${outcome}#holdings`, [clearCookie(STATE_COOKIE), ...cookies]);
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
      redirect: "error",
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

async function signIn(context) {
  const { env, request } = context;
  const now = Date.now();
  if (!guard.allowVisitor(request.headers.get("CF-Connecting-IP") || "", now)) return done("failed");
  const url = new URL(request.url);
  if (url.searchParams.get("error")) return done("cancelled");
  const state = url.searchParams.get("state") || "";
  const code = url.searchParams.get("code") || "";
  const cookieState = readCookie(request, STATE_COOKIE);
  if (!SAFE_STATE.test(state) || !sameText(state, cookieState) || !code || code.length > 2048) return done("failed");

  const row = await env.DB.prepare("SELECT verifier, nonce, created_at FROM oauth_states WHERE state = ?").bind(state).first();
  // Each state works once.
  await env.DB.prepare("DELETE FROM oauth_states WHERE state = ?").bind(state).run();
  if (!row || String(row.created_at) < nowIso(now - STATE_MINUTES * 60000)) return done("failed");

  const idToken = await exchangeCode(env, code, row.verifier, callbackUrl(context));
  const profile = await verifyIdToken(idToken, { clientId: env.GOOGLE_CLIENT_ID, nonce: row.nonce, now });
  if (!profile) return done("failed");

  const userId = await findOrCreateUser(env.DB, profile, now);
  const session = await startSession(env.DB, userId, now, sessionToken(request));
  return done("ok", [session]);
}

export async function onRequestGet(context) {
  if (!accountsEnabled(context.env)) return notAvailable(context);
  return safely(context, signIn, () => done("failed"));
}

export async function onRequest(context) {
  if (context.request.method === "GET") return onRequestGet(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "GET" });
}
