/**
 * Cloudflare Pages Function: /api/auth/logout
 *
 * POST signs this browser out: its session is deleted and its cookie cleared. Other devices stay
 * signed in. Only this site's own pages can call it.
 */

import { createGuard, json } from "../../_shared/guard.js";
import {
  SESSION_COOKIE, accountsEnabled, clearCookie, notAvailable, refuseForeignWrite, safely, sessionToken, sha256,
  withCookies,
} from "../../_shared/account.js";

const guard = createGuard({ header: "X-Logout", cacheSeconds: 1, maxPerVisitor: 30, maxUpstream: 100000 });

export async function onRequestPost(context) {
  if (!accountsEnabled(context.env)) return notAvailable(context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  if (!guard.allowVisitor(context.request.headers.get("CF-Connecting-IP") || "", Date.now())) {
    return json({ error: "Too many requests. Try again in a minute." }, 429, context);
  }
  return safely(context, async () => {
    // The session is ended whether or not it has expired, and the cookie is cleared either way.
    const token = sessionToken(context.request);
    if (token) await context.env.DB.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(await sha256(token)).run();
    return withCookies(json({ signedIn: false }, 200, context), [clearCookie(SESSION_COOKIE)]);
  });
}

export async function onRequest(context) {
  if (context.request.method === "POST") return onRequestPost(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "POST" });
}
