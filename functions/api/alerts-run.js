/**
 * Cloudflare Pages Function: /api/alerts-run
 *
 * The daily send, called by the GitHub workflow right after the new site is deployed:
 *   POST /api/alerts-run?after=<id>&limit=<n>   Authorization: Bearer <PUSH_RUN_SECRET>
 *
 * Works through the subscriptions a few at a time (so each call stays well inside Cloudflare's
 * free-plan limits), sends each device what's new for its tickers since it was last checked, and
 * answers { checked, sent, removed, failed, next }. Call again with after=next until next is null.
 *
 * Without PUSH_RUN_SECRET (at least 32 characters) this route doesn't exist (404). A wrong secret
 * gets 401. Each device gets at most one alert per briefing day.
 */

import { json } from "../_shared/guard.js";
import { safely, sameText } from "../_shared/account.js";
import { PRIVATE, alertsEnabled } from "../_shared/alerts.js";
import { alertsFor, cleanTickers, messageFor } from "../_shared/push_alerts.js";
import { sendPush, vapidFrom } from "../_shared/web_push.js";

const DEFAULT_LIMIT = 8;
const MAX_LIMIT = 20;
const ISO = /^\d{4}-\d{2}-\d{2}$/;

function secretOk(context) {
  const secret = String(context.env.PUSH_RUN_SECRET || "");
  if (secret.length < 32) return null;
  const header = context.request.headers.get("Authorization") || "";
  const given = header.startsWith("Bearer ") ? header.slice(7) : "";
  return sameText(given, secret);
}

async function readBrief(context) {
  const res = await context.env.ASSETS.fetch(new Request(new URL("/data/brief.json", context.request.url)));
  if (!res.ok) return null;
  const brief = await res.json();
  return brief && ISO.test(String(brief.generated || "")) ? brief : null;
}

export async function onRequestPost(context, { fetchImpl = fetch, now = Date.now() } = {}) {
  const ok = alertsEnabled(context.env) ? secretOk(context) : null;
  if (ok === null) return json({ error: "Not found." }, 404, context, PRIVATE);
  if (!ok) return json({ error: "Not allowed." }, 401, context, PRIVATE);
  return safely(context, async () => {
    const brief = await readBrief(context);
    if (!brief) return json({ error: "The briefing couldn't be read." }, 503, context, PRIVATE);
    const params = new URL(context.request.url).searchParams;
    const after = String(params.get("after") || "").slice(0, 64);
    const limit = Math.min(MAX_LIMIT, Math.max(1, Number.parseInt(params.get("limit"), 10) || DEFAULT_LIMIT));
    const db = context.env.DB;
    const vapid = vapidFrom(context.env);
    const { results: rows = [] } = await db.prepare(
      "SELECT id, endpoint, p256dh, auth, tickers, last_day FROM push_subscriptions WHERE id > ? ORDER BY id LIMIT ?",
    ).bind(after, limit).all();
    const until = brief.generated;
    const tally = { checked: 0, sent: 0, removed: 0, failed: 0 };
    for (const row of rows) {
      tally.checked += 1;
      if (String(row.last_day) >= until) continue;
      let tickers = null;
      try { tickers = cleanTickers(JSON.parse(row.tickers)); } catch { tickers = null; }
      const message = messageFor(alertsFor(brief, tickers || [], String(row.last_day), until));
      let done = true;
      if (message) {
        let status = 0;
        try { status = await sendPush(row, message, vapid, { fetchImpl, now }); } catch { status = 0; }
        if (status === 404 || status === 410) {
          await db.prepare("DELETE FROM push_subscriptions WHERE id = ?").bind(row.id).run();
          tally.removed += 1;
          continue;
        }
        done = status >= 200 && status < 300;
        tally[done ? "sent" : "failed"] += 1;
      }
      // A failed send is tried again on the next run; a sent or empty day is marked done.
      if (done) await db.prepare("UPDATE push_subscriptions SET last_day = ? WHERE id = ?").bind(until, row.id).run();
    }
    const next = rows.length === limit ? rows[rows.length - 1].id : null;
    return json({ ...tally, next }, 200, context, PRIVATE);
  });
}

export async function onRequest(context) {
  if (context.request.method === "POST") return onRequestPost(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "POST" });
}
