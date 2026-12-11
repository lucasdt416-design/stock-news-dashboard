/**
 * Cloudflare Pages Function: /api/calendar
 *
 * The signed-in person's private calendar link, which a calendar app (Google, Apple, Outlook) can
 * subscribe to for earnings, dividend and filing dates of the stocks they hold. The feed itself is
 * served by /api/ical/<secret>.ics.
 *
 * GET     { on: false } | { on: true, since }. The link itself is never shown again after it's
 *         made, because only a hash of its secret is kept.
 * POST    makes a new link and returns { on: true, since, url } once. Any older link stops
 *         working at once.
 * DELETE  turns the link off: { on: false }.
 *
 * 401 when not signed in. POST and DELETE only from this site's own pages, at most 10 a minute per
 * person.
 */

import { createGuard, json } from "../_shared/guard.js";
import {
  accountsEnabled, currentUser, notAvailable, nowIso, randomToken, refuseForeignWrite, safely, sha256,
} from "../_shared/account.js";

const PRIVATE = { "Cache-Control": "no-store, private" };
const TOO_MANY = { error: "Too many requests. Try again in a minute." };
const writes = createGuard({ header: "X-Calendar", cacheSeconds: 1, maxPerVisitor: 10, maxUpstream: 100000 });
const visitors = createGuard({ header: "X-Calendar-Visitor", cacheSeconds: 1, maxPerVisitor: 60, maxUpstream: 100000 });

function busyVisitor(context) {
  return !visitors.allowVisitor(context.request.headers.get("CF-Connecting-IP") || "", Date.now());
}

export async function onRequestGet(context) {
  if (!accountsEnabled(context.env)) return notAvailable(context);
  if (busyVisitor(context)) return json(TOO_MANY, 429, context, PRIVATE);
  return safely(context, async () => {
    const user = await currentUser(context);
    if (!user) return json({ error: "Not signed in." }, 401, context, PRIVATE);
    const row = await context.env.DB.prepare("SELECT created_at FROM calendar_feeds WHERE user_id = ?").bind(user.id).first();
    return json(row ? { on: true, since: row.created_at } : { on: false }, 200, context, PRIVATE);
  });
}

/** Checks shared by POST and DELETE; returns the user, or a Response to send instead. */
async function writer(context) {
  const user = await currentUser(context);
  if (!user) return json({ error: "Not signed in." }, 401, context, PRIVATE);
  if (!writes.allowVisitor(user.id, Date.now())) return json(TOO_MANY, 429, context, PRIVATE);
  return user;
}

export async function onRequestPost(context) {
  if (!accountsEnabled(context.env)) return notAvailable(context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  if (busyVisitor(context)) return json(TOO_MANY, 429, context, PRIVATE);
  return safely(context, async () => {
    const user = await writer(context);
    if (user instanceof Response) return user;
    const token = randomToken();
    const since = nowIso();
    await context.env.DB.prepare(
      "INSERT INTO calendar_feeds (user_id, token_hash, created_at) VALUES (?, ?, ?) " +
      "ON CONFLICT(user_id) DO UPDATE SET token_hash = excluded.token_hash, created_at = excluded.created_at",
    ).bind(user.id, await sha256(token), since).run();
    const url = `${new URL(context.request.url).origin}/api/ical/${token}.ics`;
    return json({ on: true, since, url }, 200, context, PRIVATE);
  });
}

export async function onRequestDelete(context) {
  if (!accountsEnabled(context.env)) return notAvailable(context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  if (busyVisitor(context)) return json(TOO_MANY, 429, context, PRIVATE);
  return safely(context, async () => {
    const user = await writer(context);
    if (user instanceof Response) return user;
    await context.env.DB.prepare("DELETE FROM calendar_feeds WHERE user_id = ?").bind(user.id).run();
    return json({ on: false }, 200, context, PRIVATE);
  });
}

export async function onRequest(context) {
  const method = context.request.method;
  if (method === "GET") return onRequestGet(context);
  if (method === "POST") return onRequestPost(context);
  if (method === "DELETE") return onRequestDelete(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "GET, POST, DELETE" });
}
