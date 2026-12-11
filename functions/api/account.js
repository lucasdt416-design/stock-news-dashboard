/**
 * Cloudflare Pages Function: /api/account
 *
 * GET     whether accounts are switched on here, and who is signed in:
 *         { available: false } | { available: true, signedIn: false } |
 *         { available: true, signedIn: true, email, name }
 * DELETE  deletes the signed-in account, its holdings and trades and every session, at once and
 *         for good. Only this site's own pages can call it.
 */

import { json } from "../_shared/guard.js";
import {
  SESSION_COOKIE, accountsEnabled, clearCookie, currentUser, deleteUser, refuseForeignWrite, withCookies,
} from "../_shared/account.js";

const PRIVATE = { "Cache-Control": "no-store, private" };

export async function onRequestGet(context) {
  if (!accountsEnabled(context.env)) return json({ available: false }, 200, context, PRIVATE);
  const user = await currentUser(context);
  if (!user) return json({ available: true, signedIn: false }, 200, context, PRIVATE);
  return json({ available: true, signedIn: true, email: user.email, name: user.name }, 200, context, PRIVATE);
}

export async function onRequestDelete(context) {
  if (!accountsEnabled(context.env)) return json({ available: false }, 503, context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  const user = await currentUser(context);
  if (!user) return json({ error: "Not signed in." }, 401, context);
  await deleteUser(context.env.DB, user.id);
  return withCookies(json({ deleted: true }, 200, context), [clearCookie(SESSION_COOKIE)]);
}

export async function onRequest(context) {
  const method = context.request.method;
  if (method === "GET") return onRequestGet(context);
  if (method === "DELETE") return onRequestDelete(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "GET, DELETE" });
}
