/**
 * Cloudflare Pages Function: /api/ical/<secret>.ics
 *
 * A private calendar feed for one person: earnings, dividend and filing dates for the stocks they
 * hold, from the site's own public event list. Calendar apps fetch it with no cookie, so the
 * secret in the address is the only key. It is 32 random bytes; only its hash is stored, and the
 * owner can replace or turn it off at any time from Your portfolio (/api/calendar).
 *
 * What it shows: tickers and dated events. Never share counts, prices, amounts or the email.
 * Anything wrong with the address, or a link that was turned off, is a plain 404 that says no more.
 */

import { createGuard } from "../../_shared/guard.js";
import { TOKEN_SHAPE, accountsEnabled, safely, sha256 } from "../../_shared/account.js";
import { cleanDoc } from "../../_shared/portfolio_doc.js";
import { buildCalendar, heldTickers } from "../../_shared/ical.js";

const visitors = createGuard({ header: "X-Ical-Visitor", cacheSeconds: 1, maxPerVisitor: 60, maxUpstream: 100000 });
const feeds = createGuard({ header: "X-Ical", cacheSeconds: 1, maxPerVisitor: 20, maxUpstream: 100000 });
const MAX_BRIEF_BYTES = 5 * 1024 * 1024;

const BASE = {
  "Cache-Control": "no-store, private",
  "X-Content-Type-Options": "nosniff",
  "Referrer-Policy": "no-referrer",
  "X-Robots-Tag": "noindex, nofollow",
};

function text(body, status, extra = {}) {
  return new Response(body, { status, headers: { ...BASE, "Content-Type": "text/plain; charset=utf-8", ...extra } });
}

/** The site's public event list, or [] if it can't be read. */
async function siteEvents(context) {
  const assets = context.env.ASSETS;
  if (!assets || typeof assets.fetch !== "function") return [];
  try {
    const res = await assets.fetch(new Request(new URL("/data/brief.json", context.request.url)));
    if (!res.ok) return [];
    const body = await res.text();
    if (body.length > MAX_BRIEF_BYTES) return [];
    const data = JSON.parse(body);
    return Array.isArray(data && data.events) ? data.events : [];
  } catch {
    return [];
  }
}

export async function onRequestGet(context) {
  const { env, request } = context;
  const now = Date.now();
  if (!accountsEnabled(env)) return text("Not found.\n", 404);
  if (!visitors.allowVisitor(request.headers.get("CF-Connecting-IP") || "", now)) {
    return text("Too many requests.\n", 429, { "Retry-After": visitors.visitorRetryAfter(request.headers.get("CF-Connecting-IP") || "", now) });
  }
  const secret = String((context.params && context.params.token) || "").replace(/\.ics$/, "");
  // Anything that isn't the shape of our links never reaches the database.
  if (!TOKEN_SHAPE.test(secret)) return text("Not found.\n", 404);
  return safely(context, async () => {
    const hash = await sha256(secret);
    const row = await env.DB.prepare(
      "SELECT calendar_feeds.user_id AS user_id, portfolios.doc AS doc FROM calendar_feeds " +
      "LEFT JOIN portfolios ON portfolios.user_id = calendar_feeds.user_id WHERE calendar_feeds.token_hash = ?",
    ).bind(hash).first();
    if (!row) return text("Not found.\n", 404);
    if (!feeds.allowVisitor(hash, now)) return text("Too many requests.\n", 429, { "Retry-After": feeds.visitorRetryAfter(hash, now) });
    let doc = null;
    try { doc = row.doc ? cleanDoc(JSON.parse(row.doc), now).doc : null; } catch { doc = null; }
    const body = await buildCalendar(await siteEvents(context), heldTickers(doc), now);
    return new Response(request.method === "HEAD" ? null : body, {
      status: 200,
      headers: { ...BASE, "Content-Type": "text/calendar; charset=utf-8", "Content-Disposition": 'inline; filename="stockpulse.ics"' },
    });
  }, () => text("Something went wrong. Try again later.\n", 503));
}

export async function onRequest(context) {
  const method = context.request.method;
  if (method === "GET" || method === "HEAD") return onRequestGet(context);
  return text("Method not allowed.\n", 405, { Allow: "GET, HEAD" });
}
