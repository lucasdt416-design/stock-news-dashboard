/**
 * Cloudflare Pages Function: /api/auth/google
 *
 * Starts "Sign in with Google": sends the browser to Google's own sign-in page. Google sends it
 * back to /api/auth/callback with a one-time code.
 *
 * The request carries a random state (checked against a short-lived cookie when Google sends the
 * browser back, so another site can't finish a sign-in for you), a PKCE challenge and a nonce.
 * Only the "openid email profile" scopes are asked for: who you are, nothing else in your account.
 */

import { createGuard, json } from "../../_shared/guard.js";
import {
  STATE_COOKIE, STATE_MINUTES, accountsEnabled, notAvailable, nowIso, randomToken, redirect, safely, setCookie, sha256,
} from "../../_shared/account.js";

export const GOOGLE_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth";

const guard = createGuard({ header: "X-Auth", cacheSeconds: 1, maxPerVisitor: 20, maxUpstream: 600 });

export function callbackUrl(context) {
  return new URL("/api/auth/callback", context.request.url).toString();
}

export async function onRequestGet(context) {
  if (!accountsEnabled(context.env)) return notAvailable(context);
  return safely(context, start, () => redirect("/portfolio.html?signin=failed#holdings"));
}

async function start(context) {
  const { env, request } = context;
  const now = Date.now();
  if (!guard.allowVisitor(request.headers.get("CF-Connecting-IP") || "", now)) {
    return json({ error: "Too many sign-in attempts. Try again in a minute." }, 429, context);
  }
  const state = randomToken();
  const verifier = randomToken(48);
  const nonce = randomToken();
  const cutoff = nowIso(now - STATE_MINUTES * 60000);
  await env.DB.batch([
    env.DB.prepare("DELETE FROM oauth_states WHERE created_at < ?").bind(cutoff),
    env.DB.prepare("INSERT INTO oauth_states (state, verifier, nonce, created_at) VALUES (?, ?, ?, ?)")
      .bind(state, verifier, nonce, nowIso(now)),
  ]);
  const url = new URL(GOOGLE_AUTH_URL);
  url.searchParams.set("client_id", env.GOOGLE_CLIENT_ID);
  url.searchParams.set("redirect_uri", callbackUrl(context));
  url.searchParams.set("response_type", "code");
  url.searchParams.set("scope", "openid email profile");
  url.searchParams.set("state", state);
  url.searchParams.set("nonce", nonce);
  url.searchParams.set("code_challenge", await sha256(verifier));
  url.searchParams.set("code_challenge_method", "S256");
  url.searchParams.set("prompt", "select_account");
  return redirect(url.toString(), [setCookie(STATE_COOKIE, state, STATE_MINUTES * 60)]);
}

export async function onRequest(context) {
  if (context.request.method === "GET") return onRequestGet(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "GET" });
}
