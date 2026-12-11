/**
 * Cloudflare Pages Function: /api/alerts
 *
 * Phone and browser alerts for the stocks someone holds or watches. No account is needed: the page
 * asks the browser for a push subscription and sends it here with the tickers to watch.
 *
 * GET     { available: false } | { available: true, key } — the site's public VAPID key, which the
 *         browser needs before it can subscribe.
 * POST    { endpoint, keys: { p256dh, auth }, tickers: [...] } turns alerts on for that device, or
 *         updates its tickers: { on: true, count }.
 * DELETE  { endpoint, keys: { auth } } turns them off and deletes what was stored: { on: false }.
 *
 * Only from this site's own pages, at most 10 changes a minute per visitor. Endpoints must be at a
 * browser's own push service, so the daily run never sends anything anywhere else.
 */

import { createGuard, json } from "../_shared/guard.js";
import { nowIso, readJson, refuseForeignWrite, safely, sha256 } from "../_shared/account.js";
import { MAX_SUBSCRIPTIONS, PRIVATE, alertsEnabled, alertsOff, dayBefore, deviceFrom } from "../_shared/alerts.js";
import { cleanTickers } from "../_shared/push_alerts.js";
import { vapidFrom } from "../_shared/web_push.js";

const MAX_BODY = 8192;
const TOO_MANY = { error: "Too many requests. Try again in a minute." };
const writes = createGuard({ header: "X-Alerts", cacheSeconds: 1, maxPerVisitor: 10, maxUpstream: 100000 });

function busy(context) {
  return !writes.allowVisitor(context.request.headers.get("CF-Connecting-IP") || "", Date.now());
}

export async function onRequestGet(context) {
  if (!alertsEnabled(context.env)) return json({ available: false }, 200, context, PRIVATE);
  return json({ available: true, key: vapidFrom(context.env).publicKey }, 200, context, PRIVATE);
}

export async function onRequestPost(context) {
  if (!alertsEnabled(context.env)) return alertsOff(context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  if (busy(context)) return json(TOO_MANY, 429, context, PRIVATE);
  return safely(context, async () => {
    const body = await readJson(context.request, MAX_BODY);
    if (body.tooBig) return json({ error: "Too much data." }, 413, context, PRIVATE);
    const device = body.value && deviceFrom(body.value);
    const tickers = body.value && cleanTickers(body.value.tickers);
    if (!device || !tickers) return json({ error: "That isn't a subscription this site can use." }, 400, context, PRIVATE);
    const db = context.env.DB;
    const id = await sha256(device.endpoint);
    const known = await db.prepare("SELECT id FROM push_subscriptions WHERE id = ?").bind(id).first();
    if (!known) {
      const row = await db.prepare("SELECT COUNT(*) AS n FROM push_subscriptions").first();
      if (row && row.n >= MAX_SUBSCRIPTIONS) return json({ error: "Alerts are full right now. Try again later." }, 503, context, PRIVATE);
    }
    const now = nowIso();
    await db.prepare(
      "INSERT INTO push_subscriptions (id, endpoint, p256dh, auth, tickers, created_at, updated_at, last_day) " +
      "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET p256dh = excluded.p256dh, " +
      "auth = excluded.auth, tickers = excluded.tickers, updated_at = excluded.updated_at",
    ).bind(id, device.endpoint, device.p256dh, device.auth, JSON.stringify(tickers), now, now, dayBefore(now)).run();
    return json({ on: true, count: tickers.length }, 200, context, PRIVATE);
  });
}

export async function onRequestDelete(context) {
  if (!alertsEnabled(context.env)) return alertsOff(context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  if (busy(context)) return json(TOO_MANY, 429, context, PRIVATE);
  return safely(context, async () => {
    const body = await readJson(context.request, MAX_BODY);
    if (body.tooBig) return json({ error: "Too much data." }, 413, context, PRIVATE);
    const value = body.value || {};
    const endpoint = typeof value.endpoint === "string" ? value.endpoint : "";
    const auth = value.keys && typeof value.keys.auth === "string" ? value.keys.auth : "";
    if (!endpoint || !auth) return json({ error: "Missing subscription." }, 400, context, PRIVATE);
    // Only the device that holds the auth secret can turn its own alerts off.
    await context.env.DB.prepare("DELETE FROM push_subscriptions WHERE id = ? AND auth = ?")
      .bind(await sha256(endpoint), auth).run();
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
