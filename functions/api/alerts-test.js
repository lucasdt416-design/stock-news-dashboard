/**
 * Cloudflare Pages Function: /api/alerts-test
 *
 * POST { endpoint, keys: { auth } } sends one test alert to that device, so someone can see that
 * alerts reach their phone. Only to a device already turned on here, only from this site's own
 * pages, at most 3 a minute per visitor.
 */

import { createGuard, json } from "../_shared/guard.js";
import { readJson, refuseForeignWrite, safely, sha256 } from "../_shared/account.js";
import { PRIVATE, alertsEnabled, alertsOff } from "../_shared/alerts.js";
import { TEST_MESSAGE } from "../_shared/push_alerts.js";
import { sendPush, vapidFrom } from "../_shared/web_push.js";

const tests = createGuard({ header: "X-Alerts-Test", cacheSeconds: 1, maxPerVisitor: 3, maxUpstream: 100000 });

export async function onRequestPost(context) {
  if (!alertsEnabled(context.env)) return alertsOff(context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  if (!tests.allowVisitor(context.request.headers.get("CF-Connecting-IP") || "", Date.now())) {
    return json({ error: "Too many tests. Try again in a minute." }, 429, context, PRIVATE);
  }
  return safely(context, async () => {
    const body = await readJson(context.request, 4096);
    const value = body.value || {};
    const endpoint = typeof value.endpoint === "string" ? value.endpoint : "";
    const auth = value.keys && typeof value.keys.auth === "string" ? value.keys.auth : "";
    if (!endpoint || !auth) return json({ error: "Missing subscription." }, 400, context, PRIVATE);
    const db = context.env.DB;
    const id = await sha256(endpoint);
    const row = await db.prepare("SELECT endpoint, p256dh, auth FROM push_subscriptions WHERE id = ? AND auth = ?").bind(id, auth).first();
    if (!row) return json({ error: "Alerts aren't on for this device." }, 404, context, PRIVATE);
    const status = await sendPush(row, TEST_MESSAGE, vapidFrom(context.env), { ttl: 600 });
    if (status === 404 || status === 410) {
      await db.prepare("DELETE FROM push_subscriptions WHERE id = ?").bind(id).run();
      return json({ sent: false, gone: true }, 200, context, PRIVATE);
    }
    return json({ sent: status >= 200 && status < 300 }, 200, context, PRIVATE);
  });
}

export async function onRequest(context) {
  if (context.request.method === "POST") return onRequestPost(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "POST" });
}
