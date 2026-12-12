// Run with: node --test tests/node/article.test.mjs
// "Your daily article": signed-in only, written once a person opens it and then kept (at most one
// call per person per day), a daily limit for the whole site, and the API key never reaching a browser.
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, afterEach, test } from "node:test";
import { pathToFileURL } from "node:url";

import { fakeD1 } from "./fake_d1.mjs";
import { copyFunctions } from "./helpers.mjs";

const ORIGIN = "https://stocks.example";
const KEY = "sk-ant-test-0123456789-abcdefghijklmnop";
const tempDir = mkdtempSync(join(tmpdir(), "article-test-"));
let loads = 0;
after(() => rmSync(tempDir, { recursive: true, force: true }));

const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });

async function load() {
  loads += 1;
  const root = copyFunctions(tempDir, `copy-${loads}`);
  const get = async (path) => import(pathToFileURL(join(root, ...path.split("/"))).href);
  return { api: await get("api/article.js"), lib: await get("_shared/article.js"), shared: await get("_shared/account.js"),
    account: await get("api/account.js") };
}

const BRIEF = {
  v: 1,
  stories: [
    { t: "NVDA", d: "2026-12-11", h: "Nvidia wins a new data-centre order", x: "A large cloud buyer signed on.", s: 9 },
    { t: "AAPL", d: "2026-12-11", h: "Apple story nobody here holds", s: 8 },
  ],
  days: [{ t: "NVDA", d: "2026-12-10", m: 4.2, mk: 0.8, v: "own", w: "Nvidia wins a new data-centre order" }],
  results: [],
  events: [{ t: "NVDA", d: "2026-12-20", k: "results", h: "Q4 results", est: false }],
};

const ARTICLE = "Nvidia leads your day after a new order\n\nNvidia rose 4.2% on 10 December, ahead of the S&P 500's 0.8%, " +
  "after StockPulse reported a new data-centre order from a large cloud buyer. Its fourth-quarter results are due on 20 December.\n\n" +
  "This isn't financial advice.";

function env(extra = {}) {
  const assets = {
    async fetch(request) {
      assert.equal(new URL(request.url).pathname, "/data/brief.json");
      return new Response(JSON.stringify(BRIEF), { headers: { "Content-Type": "application/json" } });
    },
  };
  return { DB: fakeD1(), GOOGLE_CLIENT_ID: "id.apps.googleusercontent.com", GOOGLE_CLIENT_SECRET: "not-a-real-secret",
    ANTHROPIC_API_KEY: KEY, ASSETS: assets, ...extra };
}

function ctx(e, { method = "GET", cookie = "", origin = ORIGIN, ip = "203.0.113.9", path = "/api/article" } = {}) {
  const headers = new Headers();
  if (cookie) headers.set("Cookie", cookie);
  if (origin) headers.set("Origin", origin);
  headers.set("CF-Connecting-IP", ip);
  const init = { method, headers };
  if (method === "POST") { headers.set("Content-Type", "application/json"); init.body = "{}"; }
  return { request: new Request(ORIGIN + path, init), env: e, params: {}, waitUntil: () => {} };
}

const NVDA_DOC = { v: 1, holdings: [{ t: "NVDA", sh: 12.5, paid: 98765.43, bought: "2023-05", sector: null, usd: null }], trades: [] };

async function person(m, e, sub = "google-sub-1", doc = NVDA_DOC) {
  const userId = await m.shared.findOrCreateUser(e.DB, { sub, email: `${sub}@example.com`, name: "" });
  const cookie = (await m.shared.startSession(e.DB, userId)).split(";")[0];
  if (doc) {
    e.DB.raw.prepare("INSERT OR REPLACE INTO portfolios (user_id, doc, rev, updated_at) VALUES (?, ?, 1, ?)")
      .run(userId, JSON.stringify(doc), new Date().toISOString());
  }
  return { userId, cookie };
}

/** A stand-in for the Claude API that records each call. gate, when given, holds the reply until released. */
function fakeClaude({ text = ARTICLE, status = 200, stop = "end_turn", gate = null } = {}) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    const body = JSON.parse(init.body);
    calls.push({ url: String(url), headers: init.headers, body });
    if (gate) await gate;
    if (status !== 200) return new Response(JSON.stringify({ type: "error", error: { message: `bad key ${init.headers["x-api-key"]}` } }), { status });
    return new Response(JSON.stringify({
      type: "message", role: "assistant", model: body.model, stop_reason: stop,
      content: stop === "refusal" ? [] : [{ type: "thinking", thinking: "", signature: "x" }, { type: "text", text }],
    }), { headers: { "Content-Type": "application/json" } });
  };
  return calls;
}

async function call(m, e, cookie, method = "POST", opts = {}) {
  const fn = method === "POST" ? m.api.onRequestPost : m.api.onRequestGet;
  const res = await fn(ctx(e, { method, cookie, ...opts }));
  const text = await res.text();
  return { status: res.status, text, body: JSON.parse(text), headers: res.headers };
}

function keyNotIn(res) {
  assert.ok(!res.text.includes(KEY), "the key is in a response body");
  assert.ok(!res.text.includes("sk-ant"), "something key-shaped is in a response body");
  for (const [, value] of res.headers) assert.ok(!value.includes(KEY), "the key is in a response header");
}

test("off without the API key: nothing works and nothing is called", async () => {
  const m = await load();
  const calls = fakeClaude();
  for (const e of [env({ ANTHROPIC_API_KEY: undefined }), env({ ANTHROPIC_API_KEY: "short" }), env({ DB: undefined })]) {
    assert.equal((await m.api.onRequestGet(ctx(e))).status, 503);
    const res = await m.api.onRequestPost(ctx(e, { method: "POST" }));
    assert.equal(res.status, 503);
    assert.equal((await res.json()).available, false);
  }
  assert.equal(calls.length, 0);
});

test("only signed-in people get an article, and only from this site's own pages", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  assert.equal((await call(m, e, "", "GET")).status, 401);
  assert.equal((await call(m, e, "")).status, 401);
  assert.equal((await call(m, e, "__Host-sp_session=" + "A".repeat(43))).status, 401);
  const { cookie } = await person(m, e);
  assert.equal((await call(m, e, cookie, "POST", { origin: "https://evil.example" })).status, 403);
  assert.equal((await call(m, e, cookie, "POST", { origin: null })).status, 403);
  assert.equal(calls.length, 0, "Claude is never called for a stranger or another site");
});

test("opening it writes it once, then it's kept: one call a day per person, and GET never calls", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e);
  const before = await call(m, e, cookie, "GET");
  assert.equal(before.status, 200);
  assert.equal(before.body.available, true);
  assert.equal(before.body.article, undefined);
  assert.equal(calls.length, 0, "just looking doesn't write one");

  const first = await call(m, e, cookie);
  assert.equal(first.status, 200);
  assert.equal(first.body.article.headline, "Nvidia leads your day after a new order");
  assert.match(first.body.article.body, /rose 4\.2%/);
  assert.deepEqual(first.body.article.tickers, ["NVDA"]);
  assert.match(first.body.resetsAt, /T00:00:00\.000Z$/);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].body.model, "claude-haiku-5-5");
  keyNotIn(first);

  for (let i = 0; i < 5; i += 1) {
    const again = await call(m, e, cookie);
    assert.equal(again.status, 200);
    assert.deepEqual(again.body.article, first.body.article);
  }
  const kept = await call(m, e, cookie, "GET");
  assert.deepEqual(kept.body.article, first.body.article);
  assert.equal(calls.length, 1, "a kept article is never written again the same day");
  assert.equal(e.DB.raw.prepare("SELECT made FROM article_site_usage").get().made, 1);
});

test("two opens at once: only one call, and the other is told it's being written", async () => {
  const m = await load();
  const e = env();
  let release;
  const gate = new Promise((resolve) => { release = resolve; });
  const calls = fakeClaude({ gate });
  const { cookie } = await person(m, e);
  const a = call(m, e, cookie);
  await new Promise((resolve) => setTimeout(resolve, 20));
  const b = await call(m, e, cookie);
  assert.equal(b.status, 202);
  assert.equal(b.body.writing, true);
  assert.equal((await call(m, e, cookie, "GET")).body.writing, true);
  release();
  assert.equal((await a).status, 200);
  assert.equal(calls.length, 1);
  assert.equal((await call(m, e, cookie)).body.article.headline, "Nvidia leads your day after a new order");
  assert.equal(calls.length, 1);
});

test("no saved holdings: nothing to write about, and no call", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e, "google-sub-empty", null);
  const res = await call(m, e, cookie);
  assert.equal(res.status, 200);
  assert.equal(res.body.empty, true);
  assert.equal(calls.length, 0);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM daily_articles").get().n, 0);
});

test("Claude can't be reached: one more try is allowed, then it stops for the day; the key never shows", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude({ status: 500 });
  const { cookie } = await person(m, e);
  const first = await call(m, e, cookie);
  assert.equal(first.status, 502);
  keyNotIn(first);
  const second = await call(m, e, cookie);
  assert.equal(second.status, 502);
  keyNotIn(second);
  const third = await call(m, e, cookie);
  assert.equal(third.status, 200);
  assert.equal(third.body.gaveUp, true);
  assert.equal(calls.length, 2, "at most two tries a day, and only because the first never reached Claude");
  assert.equal((await call(m, e, cookie, "GET")).body.gaveUp, true);
});

test("a refusal or an empty reply ends the day's tries at one call", async () => {
  for (const opts of [{ stop: "refusal" }, { text: "" }, { text: "Just a headline" }]) {
    const m = await load();
    const e = env();
    const calls = fakeClaude(opts);
    const { cookie } = await person(m, e);
    const first = await call(m, e, cookie);
    assert.equal(first.status, 200);
    assert.equal(first.body.gaveUp, true);
    assert.equal(first.body.article, undefined);
    await call(m, e, cookie);
    assert.equal(calls.length, 1);
  }
});

test("a stuck try is taken over after a minute, still within two tries", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e);
  const who = e.DB.raw.prepare("SELECT google_sub FROM users").get().google_sub;
  const hash = await m.shared.sha256(`article:${who}`);
  const day = new Date().toISOString().slice(0, 10);
  e.DB.raw.prepare("INSERT INTO daily_articles (who, day, state, tries, started_at) VALUES (?, ?, 'writing', 1, ?)")
    .run(hash, day, Date.now() - 10000);
  assert.equal((await call(m, e, cookie)).status, 202, "a recent try is left alone");
  e.DB.raw.prepare("UPDATE daily_articles SET started_at = ?").run(Date.now() - 120000);
  assert.equal((await call(m, e, cookie)).status, 200);
  assert.equal(calls.length, 1);
  assert.equal(e.DB.raw.prepare("SELECT tries FROM daily_articles").get().tries, 2);
});

test("the whole site has a daily limit, with a friendly note, and it costs the person nothing", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const day = new Date().toISOString().slice(0, 10);
  e.DB.raw.prepare("INSERT INTO article_site_usage (day, made) VALUES (?, ?)").run(day, m.lib.SITE_DAILY_ARTICLES - 1);
  const one = await person(m, e, "google-sub-1");
  const two = await person(m, e, "google-sub-2");
  assert.equal((await call(m, e, one.cookie)).status, 200);
  const full = await call(m, e, two.cookie);
  assert.equal(full.status, 429);
  assert.equal(full.body.usedUp, true);
  assert.match(full.body.error, /Today’s articles are used up/);
  assert.equal(calls.length, 1);
  // The limit lifts (say, the next day's room): the person who missed out still gets their article.
  e.DB.raw.prepare("UPDATE article_site_usage SET made = 0").run();
  assert.equal((await call(m, e, two.cookie)).status, 200);
  assert.equal(calls.length, 2);
});

test("Claude gets the tickers held and the site's stories about them, never shares or dollars", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e);
  await call(m, e, cookie);
  const sent = JSON.stringify(calls[0].body);
  assert.match(sent, /NVDA/);
  assert.match(sent, /new data-centre order/);
  assert.ok(!sent.includes("Apple story nobody here holds"), "stories about other stocks are left out");
  assert.ok(!sent.includes("12.5") && !sent.includes("98765"), "shares or money paid were sent");
  assert.equal(calls[0].url, "https://api.anthropic.com/v1/messages");
  assert.equal(calls[0].headers["x-api-key"], KEY);
  assert.ok(!sent.includes(KEY), "the key is only ever a header");
});

test("deleting the account clears the article's text, and signing up again doesn't write a second one", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie, userId } = await person(m, e);
  await call(m, e, cookie);
  await m.shared.deleteUser(e.DB, userId);
  const row = e.DB.raw.prepare("SELECT headline, body, tickers, state FROM daily_articles").get();
  assert.equal(row.headline, null);
  assert.equal(row.body, null);
  assert.equal(row.tickers, null);
  const back = await person(m, e);
  const res = await call(m, e, back.cookie);
  assert.equal(res.body.gaveUp, true);
  assert.match(res.body.error, /You’ve had today’s article/);
  assert.equal(calls.length, 1);
});

test("deleting an account still works on a database without the articles table", async () => {
  const m = await load();
  const e = env();
  e.DB.raw.exec("DROP TABLE daily_articles");
  const { userId } = await person(m, e);
  await m.shared.deleteUser(e.DB, userId);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM users").get().n, 0);
});

test("old articles are deleted as new days come in", async () => {
  const m = await load();
  const e = env();
  fakeClaude();
  e.DB.raw.prepare("INSERT INTO daily_articles (who, day, state, tries, started_at, body) VALUES ('x', '2020-01-01', 'done', 1, 0, 'old')").run();
  e.DB.raw.prepare("INSERT INTO article_site_usage (day, made) VALUES ('2020-01-01', 5)").run();
  const { cookie } = await person(m, e);
  await call(m, e, cookie);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM daily_articles WHERE day = '2020-01-01'").get().n, 0);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM article_site_usage WHERE day = '2020-01-01'").get().n, 0);
});

test("the article is read as a headline and a body", async () => {
  const m = await load();
  assert.deepEqual(m.lib.parseArticle("# **Nvidia day**\n\nNvidia rose 4.2% on 10 December after a new order was reported."),
    { headline: "Nvidia day", body: "Nvidia rose 4.2% on 10 December after a new order was reported." });
  assert.equal(m.lib.parseArticle("Only a headline"), null);
  assert.equal(m.lib.parseArticle(""), null);
  assert.equal(m.lib.parseArticle(null), null);
  const long = m.lib.parseArticle("Title\n\n" + "word ".repeat(2000));
  assert.ok(long.body.length <= m.lib.MAX_BODY + 1);
});
