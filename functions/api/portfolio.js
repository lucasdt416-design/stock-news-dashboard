/**
 * Cloudflare Pages Function: /api/portfolio
 *
 * The signed-in person's holdings and trades, so the same portfolio shows on every device.
 *
 * GET  { doc, rev }: doc is null before anything has been saved, and rev is then 0.
 * PUT  body { doc, rev }: rev is the revision the page last saw. If another device has saved
 *      since, nothing is written and the answer is 409 with the newer { doc, rev }, so the page
 *      can show that instead of overwriting it. Otherwise { rev } with the new revision, and
 *      dropped: how many rows failed the checks and weren't kept.
 *
 * 401 when not signed in. Writes only from this site's own pages, at most 30 a minute per person.
 * Nothing in the document is logged.
 */

import { createGuard, json } from "../_shared/guard.js";
import {
  accountsEnabled, currentUser, notAvailable, nowIso, readJson, refuseForeignWrite, safely,
} from "../_shared/account.js";
import { MAX_BODY_BYTES, cleanDoc } from "../_shared/portfolio_doc.js";

const PRIVATE = { "Cache-Control": "no-store, private" };
const writes = createGuard({ header: "X-Portfolio", cacheSeconds: 1, maxPerVisitor: 30, maxUpstream: 100000 });
const reads = createGuard({ header: "X-Portfolio-Read", cacheSeconds: 1, maxPerVisitor: 60, maxUpstream: 100000 });
const visitors = createGuard({ header: "X-Portfolio-Visitor", cacheSeconds: 1, maxPerVisitor: 120, maxUpstream: 100000 });

function busyVisitor(context) {
  return !visitors.allowVisitor(context.request.headers.get("CF-Connecting-IP") || "", Date.now());
}

async function readSaved(db, userId) {
  const row = await db.prepare("SELECT doc, rev FROM portfolios WHERE user_id = ?").bind(userId).first();
  if (!row) return { doc: null, rev: 0 };
  let doc = null;
  try { doc = cleanDoc(JSON.parse(row.doc)).doc; } catch { doc = null; }
  return { doc, rev: Number(row.rev) || 0 };
}

export async function onRequestGet(context) {
  if (!accountsEnabled(context.env)) return notAvailable(context);
  if (busyVisitor(context)) return json({ error: "Too many requests. Try again in a minute." }, 429, context, PRIVATE);
  return safely(context, async () => {
    const user = await currentUser(context);
    if (!user) return json({ error: "Not signed in." }, 401, context, PRIVATE);
    if (!reads.allowVisitor(user.id, Date.now())) return json({ error: "Too many requests. Try again in a minute." }, 429, context, PRIVATE);
    return json(await readSaved(context.env.DB, user.id), 200, context, PRIVATE);
  });
}

export async function onRequestPut(context) {
  const { env, request } = context;
  if (!accountsEnabled(env)) return notAvailable(context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  if (!/^application\/json\s*(;|$)/i.test(request.headers.get("Content-Type") || "")) {
    return json({ error: "Send JSON." }, 415, context);
  }
  if (busyVisitor(context)) return json({ error: "Too many requests. Try again in a minute." }, 429, context);
  return safely(context, save);
}

async function save(context) {
  const { env, request } = context;
  const user = await currentUser(context);
  if (!user) return json({ error: "Not signed in." }, 401, context);
  const now = Date.now();
  if (!writes.allowVisitor(user.id, now)) {
    return json({ error: "Too many saves. Try again in a minute." }, 429, context, { "Retry-After": writes.visitorRetryAfter(user.id, now) });
  }
  const read = await readJson(request, MAX_BODY_BYTES);
  if (read.tooBig) return json({ error: "That portfolio is too big to save." }, 413, context);
  const body = read.bad ? null : read.value;
  const baseRev = body && typeof body === "object" && Number.isSafeInteger(body.rev) && body.rev >= 0 ? body.rev : -1;
  if (!body || baseRev < 0 || !body.doc || typeof body.doc !== "object" || Array.isArray(body.doc)) {
    return json({ error: "Expected { doc, rev }." }, 400, context);
  }
  const { doc, dropped } = cleanDoc(body.doc, now);
  const stored = JSON.stringify(doc);
  const db = env.DB;
  let result;
  if (baseRev === 0) {
    result = await db.prepare("INSERT OR IGNORE INTO portfolios (user_id, doc, rev, updated_at) VALUES (?, ?, 1, ?)")
      .bind(user.id, stored, nowIso(now)).run();
  } else {
    result = await db.prepare("UPDATE portfolios SET doc = ?, rev = rev + 1, updated_at = ? WHERE user_id = ? AND rev = ?")
      .bind(stored, nowIso(now), user.id, baseRev).run();
  }
  if (!result || !result.meta || result.meta.changes !== 1) {
    return json({ conflict: true, ...(await readSaved(db, user.id)) }, 409, context, PRIVATE);
  }
  return json({ rev: baseRev + 1, dropped }, 200, context, PRIVATE);
}

export async function onRequest(context) {
  const method = context.request.method;
  if (method === "GET") return onRequestGet(context);
  if (method === "PUT") return onRequestPut(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "GET, PUT" });
}
