/**
 * Cloudflare Pages Function: /api/ask
 *
 * "Ask about your stocks": a signed-in person asks a question about stocks and Claude Haiku answers,
 * using the tickers saved to their account and StockPulse's own recent stories about them.
 *
 * GET   { available: true, limit, left, resetsAt }: how many answers are left today (UTC day).
 * POST  { question } -> one of
 *         200 { answer, left, resetsAt }                    an answer, which used one of today's 2
 *         200 { offTopic: true, notice, left, resetsAt }    not about stocks: only the site's fixed
 *                                                           notice, and it doesn't count
 *         429 { error, left, resetsAt }                     today's limit is used up
 *         502 { error, left, resetsAt }                     Claude couldn't answer; it doesn't count
 *
 * Off unless the ANTHROPIC_API_KEY secret and accounts are set up (503 { available: false }).
 * 401 when not signed in. POST only from this site's own pages, with rate limits per visitor and
 * per person, a daily limit per person and a daily limit for the whole site. Questions and answers
 * are never stored; only today's counts are. See ../_shared/ask.js for the three gates a question
 * goes through.
 */

import { createGuard, json } from "../_shared/guard.js";
import { currentUser, readJson, refuseForeignWrite, safely, sha256 } from "../_shared/account.js";
import { heldTickers } from "../_shared/ical.js";
import {
  DAILY_ANSWERS, DAILY_CHECKS, OFF_TOPIC_NOTICE, SITE_DAILY_ANSWERS, SITE_DAILY_CHECKS, SITE_ROW,
  answerQuestion, askEnabled, cleanQuestion, contextFor, isAboutStocks, looksAboutStocks, utcDay,
} from "../_shared/ask.js";

const PRIVATE = { "Cache-Control": "no-store, private" };
const MAX_BODY_BYTES = 4096;
const TOO_MANY = { error: "Too many requests. Try again in a minute." };
const visitors = createGuard({ header: "X-Ask-Visitor", cacheSeconds: 1, maxPerVisitor: 30, maxUpstream: 100000 });
const people = createGuard({ header: "X-Ask", cacheSeconds: 1, maxPerVisitor: 6, maxUpstream: 100000 });

function off(context) {
  return json({ available: false, error: "Questions aren't switched on for this site." }, 503, context, PRIVATE);
}

function busyVisitor(context) {
  return !visitors.allowVisitor(context.request.headers.get("CF-Connecting-IP") || "", Date.now());
}

/** The key today's counts are kept under: a hash of the Google account id, so they survive deleting the account. */
async function whoFor(db, user) {
  const row = await db.prepare("SELECT google_sub FROM users WHERE id = ?").bind(user.id).first();
  return sha256(`ask:${row ? row.google_sub : user.id}`);
}

async function usedToday(db, who, day) {
  const row = await db.prepare("SELECT answers, checks FROM ask_usage WHERE who = ? AND day = ?").bind(who, day).first();
  return { answers: row ? Number(row.answers) : 0, checks: row ? Number(row.checks) : 0 };
}

// column is only ever one of these two names, never anything from a request.
const COLUMNS = new Set(["answers", "checks"]);

/** Adds one to who's count for today if it's under limit; true when it did. One statement, so two requests can't both slip under. */
async function takeOne(db, who, day, column, limit) {
  if (!COLUMNS.has(column)) throw new Error("bad column");
  await db.prepare("INSERT OR IGNORE INTO ask_usage (who, day, answers, checks) VALUES (?, ?, 0, 0)").bind(who, day).run();
  const result = await db.prepare(`UPDATE ask_usage SET ${column} = ${column} + 1 WHERE who = ? AND day = ? AND ${column} < ?`)
    .bind(who, day, limit).run();
  return Boolean(result && result.meta && result.meta.changes === 1);
}

async function giveBack(db, who, day, column) {
  if (!COLUMNS.has(column)) throw new Error("bad column");
  await db.prepare(`UPDATE ask_usage SET ${column} = MAX(${column} - 1, 0) WHERE who = ? AND day = ?`).bind(who, day).run();
}

/** Takes one from the person and one from the whole site, or neither. Returns "ok", "person" or "site". */
async function take(db, who, day, column) {
  const mine = column === "answers" ? DAILY_ANSWERS : DAILY_CHECKS;
  const site = column === "answers" ? SITE_DAILY_ANSWERS : SITE_DAILY_CHECKS;
  if (!(await takeOne(db, who, day, column, mine))) return "person";
  if (!(await takeOne(db, SITE_ROW, day, column, site))) {
    await giveBack(db, who, day, column);
    return "site";
  }
  return "ok";
}

async function giveBackBoth(db, who, day, column) {
  await giveBack(db, who, day, column);
  await giveBack(db, SITE_ROW, day, column);
}

/** brief.json from this site's own files, or null. */
async function readBrief(context) {
  try {
    const res = await context.env.ASSETS.fetch(new Request(new URL("/data/brief.json", context.request.url)));
    if (!res.ok) return null;
    const brief = await res.json();
    return brief && typeof brief === "object" ? brief : null;
  } catch {
    return null;
  }
}

async function savedTickers(db, userId) {
  const row = await db.prepare("SELECT doc FROM portfolios WHERE user_id = ?").bind(userId).first();
  if (!row) return new Set();
  try {
    return heldTickers(JSON.parse(row.doc));
  } catch {
    return new Set();
  }
}

/** Every ticker and company name the site knows about, for the free check. */
function knownTo(brief, held) {
  const tickers = new Set(held);
  const names = {};
  if (brief) {
    for (const key of ["stories", "events", "days", "results"]) {
      for (const item of Array.isArray(brief[key]) ? brief[key] : []) {
        if (item && typeof item.t === "string") tickers.add(item.t);
      }
    }
    if (brief.names && typeof brief.names === "object") {
      for (const [t, name] of Object.entries(brief.names)) {
        if (typeof name === "string") { tickers.add(t); names[t] = name; }
      }
    }
  }
  return { tickers, names };
}

export async function onRequestGet(context) {
  if (!askEnabled(context.env)) return off(context);
  if (busyVisitor(context)) return json(TOO_MANY, 429, context, PRIVATE);
  return safely(context, async () => {
    const user = await currentUser(context);
    if (!user) return json({ error: "Not signed in." }, 401, context, PRIVATE);
    const { day, resetsAt } = utcDay();
    const used = await usedToday(context.env.DB, await whoFor(context.env.DB, user), day);
    return json({ available: true, limit: DAILY_ANSWERS, left: Math.max(0, DAILY_ANSWERS - used.answers), resetsAt },
      200, context, PRIVATE);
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

    const read = await readJson(context.request, MAX_BODY_BYTES);
    if (read.tooBig) return json({ error: "That question is too long." }, 413, context, PRIVATE);
    const question = read.value && typeof read.value === "object" ? cleanQuestion(read.value.question) : null;
    if (!question) return json({ error: "Ask a question of up to 400 characters." }, 400, context, PRIVATE);

    const { day, resetsAt } = utcDay();
    const who = await whoFor(db, user);
    await db.prepare("DELETE FROM ask_usage WHERE day < ?").bind(utcDay(Date.now() - 2 * 86400000).day).run();
    const left = async () => Math.max(0, DAILY_ANSWERS - (await usedToday(db, who, day)).answers);
    const reply = async (body, status = 200) => json({ ...body, left: await left(), resetsAt }, status, context, PRIVATE);
    const offTopic = () => reply({ offTopic: true, notice: OFF_TOPIC_NOTICE });
    const usedUp = (kind) => reply({
      error: kind === "site"
        ? "StockPulse has answered as many questions as it can today. Try again tomorrow."
        : "You've asked your 2 questions for today. You can ask more tomorrow.",
    }, 429);
    const failed = () => reply({ error: "Couldn't get an answer just now. It didn't count; try again in a little while." }, 502);

    if ((await usedToday(db, who, day)).answers >= DAILY_ANSWERS) return usedUp("person");

    // Gate 1: free, on this server.
    const held = await savedTickers(db, user.id);
    const brief = await readBrief(context);
    const known = knownTo(brief, held);
    if (!looksAboutStocks(question, known.tickers, known.names)) return offTopic();

    // Gate 2: a yes-or-no call that nobody sees. Bounded per person and for the site.
    const checked = await take(db, who, day, "checks");
    if (checked !== "ok") return usedUp(checked);
    const about = await isAboutStocks(context.env, question);
    if (about === null) return failed();
    if (!about) return offTopic();

    // Gate 3: the answer, which is what counts toward the 2 a day.
    const taken = await take(db, who, day, "answers");
    if (taken !== "ok") return usedUp(taken);
    const result = await answerQuestion(context.env, question, contextFor(brief, held), day);
    if (!result || result.offTopic) {
      await giveBackBoth(db, who, day, "answers");
      return result ? offTopic() : failed();
    }
    return reply({ answer: result.answer });
  });
}

export async function onRequest(context) {
  const method = context.request.method;
  if (method === "GET") return onRequestGet(context);
  if (method === "POST") return onRequestPost(context);
  return json({ error: "Method not allowed." }, 405, context, { Allow: "GET, POST" });
}
