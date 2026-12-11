/**
 * Cloudflare Pages Function: /api/auth/logout
 *
 * POST signs this browser out: its session is deleted and its cookie cleared. Other devices stay
 * signed in. Only this site's own pages can call it.
 */

import { json } from "../../_shared/guard.js";
import {
  SESSION_COOKIE, accountsEnabled, clearCookie, currentUser, notAvailable, refuseForeignWrite, withCookies,
} from "../../_shared/account.js";

export async function onRequestPost(context) {
  if (!accountsEnabled(context.env)) return notAvailable(context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  const user = await currentUser(context);
  if (user) await context.env.DB.prepare("DELETE FROM sessions WHERE token_hash = ?").bind(user.tokenHash).run();
  return withCookies(json({ signedIn: false }, 200, context), [clearCookie(SESSION_COOKIE)]);
}

export async function onRequest(context) {
  if (context.request.method === "POST") return onRequestPost(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "POST" });
}
