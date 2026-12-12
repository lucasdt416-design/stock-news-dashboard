/**
 * Cloudflare Pages Function: /api/article
 *
 * "Your daily article": a short article about the stocks a signed-in person holds, written by Claude
 * Haiku from StockPulse's own stories and price moves. It's written only when they ask for it (the
 * first time they open it that day) and then kept, so it's at most one article per person per day.
 *
 * GET   { available: true, article?, writing?, gaveUp?, resetsAt }: today's article if it's written.
 *       Never calls Claude.
 * POST  {} -> one of
 *         200 { article: { headline, body, tickers, madeAt }, resetsAt }   today's article (written now or kept)
 *         200 { empty: true }            no saved holdings, so nothing to write about (no call made)
 *         200 { gaveUp: true, error }    Claude answered but couldn't write one today
 *         202 { writing: true }          it's being written; ask again in a few seconds
 *         429 { usedUp: true, error }    the whole site's articles for today are used up
 *         502 { error }                  Claude couldn't be reached; one more try is allowed today
 *
 * Off unless the ANTHROPIC_API_KEY secret and accounts are set up (503 { available: false }).
 * 401 when not signed in. POST only from this site's own pages, with rate limits per visitor and per
 * person. Today's article is kept until the day after tomorrow, and its text is cleared at once if
 * the account is deleted.
 */

import { createGuard, json } from "../_shared/guard.js";
import { currentUser, refuseForeignWrite, safely, sha256 } from "../_shared/account.js";
import { askEnabled, contextFor, readBrief, savedTickers, utcDay } from "../_shared/ask.js";
import { MAX_TRIES, SITE_DAILY_ARTICLES, STUCK_MS, writeArticle } from "../_shared/article.js";

const PRIVATE = { "Cache-Control": "no-store, private" };
const TOO_MANY = { error: "Too many requests. Try again in a minute." };
const visitors = createGuard({ header: "X-Article-Visitor", cacheSeconds: 1, maxPerVisitor: 30, maxUpstream: 100000 });
const people = createGuard({ header: "X-Article", cacheSeconds: 1, maxPerVisitor: 12, maxUpstream: 100000 });

function off(context) {
  return json({ available: false, error: "Daily articles aren't switched on for this site." }, 503, context, PRIVATE);
}

function busyVisitor(context) {
  return !visitors.allowVisitor(context.request.headers.get("CF-Connecting-IP") || "", Date.now());
}

/** The key the day's article is kept under: a hash of the Google account id. */
async function whoFor(db, user) {
  const row = await db.prepare("SELECT google_sub FROM users WHERE id = ?").bind(user.id).first();
  return sha256(`article:${row ? row.google_sub : user.id}`);
}

async function todays(db, who, day) {
  return db.prepare("SELECT state, tries, started_at, headline, body, tickers, made_at FROM daily_articles WHERE who = ? AND day = ?")
    .bind(who, day).first();
}

function shown(row) {
  return {
    headline: row.headline,
    body: row.body,
    tickers: String(row.tickers || "").split(",").filter(Boolean),
    madeAt: row.made_at,
  };
}

const GAVE_UP = "Today’s article couldn’t be written. A new one comes tomorrow.";
const CLEARED = "You’ve had today’s article. A new one comes tomorrow.";

/** What a kept row says, or null when there isn't one to show yet. */
function fromRow(row, resetsAt) {
  if (!row) return null;
  if (row.state === "done") {
    return row.body ? { article: shown(row), resetsAt } : { gaveUp: true, error: CLEARED, resetsAt };
  }
  if (row.state === "gave_up") return { gaveUp: true, error: GAVE_UP, resetsAt };
  return null;
}

/**
 * Makes this request the one writing today's article. True for a new row, a retry after Claude
 * couldn't be reached, or a try that got stuck. One statement each, so two requests can't both win.
 */
async function claim(db, who, day, now) {
  const fresh = await db.prepare("INSERT OR IGNORE INTO daily_articles (who, day, state, tries, started_at) VALUES (?, ?, 'writing', 1, ?)")
    .bind(who, day, now).run();
  if (fresh && fresh.meta && fresh.meta.changes === 1) return true;
  const again = await db.prepare(
    "UPDATE daily_articles SET state = 'writing', tries = tries + 1, started_at = ? " +
    "WHERE who = ? AND day = ? AND tries < ? AND (state = 'retry' OR (state = 'writing' AND started_at < ?))",
  ).bind(now, who, day, MAX_TRIES, now - STUCK_MS).run();
  return Boolean(again && again.meta && again.meta.changes === 1);
}

/** Adds one to the site's count for today if it's under the limit; true when it did. */
async function takeSite(db, day) {
  await db.prepare("INSERT OR IGNORE INTO article_site_usage (day, made) VALUES (?, 0)").bind(day).run();
  const result = await db.prepare("UPDATE article_site_usage SET made = made + 1 WHERE day = ? AND made < ?")
    .bind(day, SITE_DAILY_ARTICLES).run();
  return Boolean(result && result.meta && result.meta.changes === 1);
}

export async function onRequestGet(context) {
  if (!askEnabled(context.env)) return off(context);
  if (busyVisitor(context)) return json(TOO_MANY, 429, context, PRIVATE);
  return safely(context, async () => {
    const db = context.env.DB;
    const user = await currentUser(context);
    if (!user) return json({ error: "Not signed in." }, 401, context, PRIVATE);
    const { day, resetsAt } = utcDay();
    const row = await todays(db, await whoFor(db, user), day);
    const kept = fromRow(row, resetsAt);
    const writing = Boolean(row && row.state === "writing" && Number(row.started_at) >= Date.now() - STUCK_MS);
    return json({ available: true, ...(kept || {}), ...(writing ? { writing: true } : {}), resetsAt }, 200, context, PRIVATE);
  });
}

export async function onRequestPost(context) {
  if (!askEnabled(context.env)) return off(context);
  const refused = refuseForeignWrite(context);
  if (refused) return refused;
  if (busyVisitor(context)) return json(TOO_MANY, 429, context, PRIVATE);
  return safely(context, async () => {
    const db = context.env.DB;
    const user = await currentUser(context);
    if (!user) return json({ error: "Not signed in." }, 401, context, PRIVATE);
    if (!people.allowVisitor(user.id, Date.now())) return json(TOO_MANY, 429, context, PRIVATE);

    const now = Date.now();
    const { day, resetsAt } = utcDay(now);
    const who = await whoFor(db, user);
    const old = utcDay(now - 2 * 86400000).day;
    await db.prepare("DELETE FROM daily_articles WHERE day < ?").bind(old).run();
    await db.prepare("DELETE FROM article_site_usage WHERE day < ?").bind(old).run();
    const reply = (body, status = 200) => json({ ...body, resetsAt }, status, context, PRIVATE);

    const kept = fromRow(await todays(db, who, day), resetsAt);
    if (kept) return reply(kept);

    const held = await savedTickers(db, user.id);
    if (!held.size) return reply({ empty: true });

    if (!(await claim(db, who, day, now))) {
      const row = await todays(db, who, day);
      const shownNow = fromRow(row, resetsAt);
      if (shownNow) return reply(shownNow);
      if (row && row.state === "writing") return reply({ writing: true }, 202);
      return reply({ error: "Couldn’t write it just now. Try again tomorrow." }, 502);
    }

    const release = async (state, undoTry = false) => db.prepare(
      `UPDATE daily_articles SET state = ?, tries = MAX(tries - ?, 0) WHERE who = ? AND day = ?`,
    ).bind(state, undoTry ? 1 : 0, who, day).run();

    if (!(await takeSite(db, day))) {
      await release("retry", true);
      return reply({ usedUp: true, error: "Today’s articles are used up. Yours will be ready to write tomorrow." }, 429);
    }

    const brief = await readBrief(context);
    const written = await writeArticle(context.env, contextFor(brief, held), day);
    if (!written) {
      const row = await todays(db, who, day);
      await release(row && Number(row.tries) >= MAX_TRIES ? "gave_up" : "retry");
      return reply({ error: "Couldn’t write it just now. Try again in a little while." }, 502);
    }
    if (written.final) {
      await release("gave_up");
      return reply({ gaveUp: true, error: GAVE_UP });
    }
    const tickers = [...held].sort().join(",");
    const madeAt = new Date().toISOString();
    await db.prepare("UPDATE daily_articles SET state = 'done', headline = ?, body = ?, tickers = ?, made_at = ? WHERE who = ? AND day = ?")
      .bind(written.headline, written.body, tickers, madeAt, who, day).run();
    return reply({ article: { headline: written.headline, body: written.body, tickers: tickers.split(","), madeAt } });
  });
}

export async function onRequest(context) {
  const method = context.request.method;
  if (method === "GET") return onRequestGet(context);
  if (method === "POST") return onRequestPost(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "GET, POST" });
}
