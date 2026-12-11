/**
 * Shared by /api/alerts, /api/alerts-test and /api/alerts-run: whether alerts are switched on, and
 * reading one device's subscription from a request body.
 *
 * Alerts need the D1 database (DB) and the site's VAPID keys (VAPID_PUBLIC_KEY, VAPID_PRIVATE_KEY,
 * VAPID_SUBJECT). Without them every alerts route answers 503 and the page doesn't offer alerts.
 * None of them is required for the site to build or run.
 */

import { json } from "./guard.js";
import { deviceKeysOk, pushEndpointOk, vapidFrom } from "./web_push.js";

export const MAX_SUBSCRIPTIONS = 20000;
export const PRIVATE = { "Cache-Control": "no-store, private" };

export function alertsEnabled(env) {
  return Boolean(env && env.DB && vapidFrom(env));
}

export function alertsOff(context) {
  return json({ available: false, error: "Alerts aren't switched on for this site." }, 503, context, PRIVATE);
}

/** { endpoint, p256dh, auth } from a body like the browser's PushSubscription.toJSON(), or null. */
export function deviceFrom(body) {
  if (!body || typeof body !== "object") return null;
  const endpoint = typeof body.endpoint === "string" ? body.endpoint : "";
  const keys = body.keys && typeof body.keys === "object" ? body.keys : {};
  const p256dh = typeof keys.p256dh === "string" ? keys.p256dh : "";
  const auth = typeof keys.auth === "string" ? keys.auth : "";
  if (!pushEndpointOk(endpoint) || !deviceKeysOk(p256dh, auth)) return null;
  return { endpoint, p256dh, auth };
}

/** The day before a date, as YYYY-MM-DD. */
export function dayBefore(iso) {
  const d = new Date(`${iso.slice(0, 10)}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() - 1);
  return d.toISOString().slice(0, 10);
}
