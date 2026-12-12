// Run with: node --test tests/node/ask.test.mjs
// "Ask about your stocks": sign-in, the daily limit of 2, off-topic questions (which never show
// anything from Claude and never count), and the API key never reaching a browser.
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
const tempDir = mkdtempSync(join(tmpdir(), "ask-test-"));
let loads = 0;
after(() => rmSync(tempDir, { recursive: true, force: true }));

const realFetch = globalThis.fetch;
afterEach(() => { globalThis.fetch = realFetch; });

async function load() {
  loads += 1;
  const root = copyFunctions(tempDir, `copy-${loads}`);
  const get = async (path) => import(pathToFileURL(join(root, ...path.split("/"))).href);
  return { ask: await get("api/ask.js"), lib: await get("_shared/ask.js"), shared: await get("_shared/account.js") };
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
  names: { NVDA: "NVIDIA Corporation", AAPL: "Apple Inc.", KO: "Coca-Cola Company" },
};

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

function ctx(e, { method = "GET", cookie = "", origin = ORIGIN, ip = "203.0.113.9", body } = {}) {
  const headers = new Headers();
  if (cookie) headers.set("Cookie", cookie);
  if (origin) headers.set("Origin", origin);
  headers.set("CF-Connecting-IP", ip);
  const init = { method, headers };
  if (body !== undefined) {
    headers.set("Content-Type", "application/json");
    init.body = typeof body === "string" ? body : JSON.stringify(body);
  }
  return { request: new Request(ORIGIN + "/api/ask", init), env: e, params: {}, waitUntil: () => {} };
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

/**
 * A stand-in for the Claude API. check is what the yes-or-no call says; answer what the real
 * answer says. Records every call so tests can see what was sent and how often.
 */
function fakeClaude({ check = "yes", answer = "NVDA rose 4.2% on 10 December after a new data-centre order.", status = 200, checkStatus = status } = {}) {
  const calls = [];
  globalThis.fetch = async (url, init) => {
    const body = JSON.parse(init.body);
    const isCheck = body.system.startsWith("You sort questions");
    calls.push({ url: String(url), headers: init.headers, body, isCheck });
    const code = isCheck ? checkStatus : status;
    if (code !== 200) return new Response(JSON.stringify({ type: "error", error: { message: `bad key ${init.headers["x-api-key"]}` } }), { status: code });
    const text = isCheck ? check : answer;
    return new Response(JSON.stringify({
      type: "message", role: "assistant", model: body.model, stop_reason: "end_turn",
      content: [{ type: "thinking", thinking: "", signature: "x" }, { type: "text", text }],
    }), { headers: { "Content-Type": "application/json" } });
  };
  return calls;
}

async function ask(m, e, cookie, question, opts = {}) {
  const res = await m.ask.onRequestPost(ctx(e, { method: "POST", cookie, body: { question }, ...opts }));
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
    assert.equal((await m.ask.onRequestGet(ctx(e))).status, 503);
    const res = await m.ask.onRequestPost(ctx(e, { method: "POST", body: { question: "Why did NVDA move?" } }));
    assert.equal(res.status, 503);
    assert.equal((await res.json()).available, false);
  }
  assert.equal(calls.length, 0);
});

test("only signed-in people can ask, and only from this site's own pages", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  assert.equal((await m.ask.onRequestGet(ctx(e))).status, 401);
  assert.equal((await ask(m, e, "", "Why did NVDA move?")).status, 401);
  assert.equal((await ask(m, e, "__Host-sp_session=" + "A".repeat(43), "Why did NVDA move?")).status, 401);
  const { cookie } = await person(m, e);
  assert.equal((await ask(m, e, cookie, "Why did NVDA move?", { origin: "https://evil.example" })).status, 403);
  assert.equal((await ask(m, e, cookie, "Why did NVDA move?", { origin: null })).status, 403);
  assert.equal(calls.length, 0, "Claude is never called for a stranger or another site");
  const got = await m.ask.onRequestGet(ctx(e, { cookie }));
  assert.equal(got.status, 200);
  const body = await got.json();
  assert.equal(body.available, true);
  assert.equal(body.left, 2);
  assert.equal(body.limit, 2);
  assert.match(body.resetsAt, /T00:00:00\.000Z$/);
  assert.equal(got.headers.get("Cache-Control"), "no-store, private");
});

test("two answers a day, then no more, and no call is made for the third", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e);
  const first = await ask(m, e, cookie, "Why did NVDA move this week?");
  assert.equal(first.status, 200);
  assert.match(first.body.answer, /data-centre order/);
  assert.equal(first.body.left, 1);
  const second = await ask(m, e, cookie, "What's coming up for Nvidia?");
  assert.equal(second.body.left, 0);
  assert.equal(calls.length, 4, "a check and an answer each");
  const third = await ask(m, e, cookie, "And what about the S&P 500?");
  assert.equal(third.status, 429);
  assert.equal(third.body.left, 0);
  assert.match(third.body.error, /2 questions for today/);
  assert.equal(calls.length, 4, "nothing is spent once the limit is reached");
  assert.equal((await (await m.ask.onRequestGet(ctx(e, { cookie }))).json()).left, 0);
});

test("two questions at once with one left: only one answer", async () => {
  const m = await load();
  const e = env();
  fakeClaude();
  const { cookie } = await person(m, e);
  await ask(m, e, cookie, "Why did NVDA move?");
  const both = await Promise.all([
    ask(m, e, cookie, "Is NVDA expensive?", { ip: "203.0.113.10" }),
    ask(m, e, cookie, "What does NVDA sell?", { ip: "203.0.113.11" }),
  ]);
  assert.deepEqual(both.map((r) => r.status).sort(), [200, 429]);
  const row = e.DB.raw.prepare("SELECT answers FROM ask_usage WHERE who != 'site'").get();
  assert.equal(row.answers, 2);
});

test("a question with no stock words stops on the server: no call, no count, only the site's notice", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e);
  for (const q of ["What's a good pasta recipe?", "Write me a poem about the sea", "who won the game last night"]) {
    const res = await ask(m, e, cookie, q);
    assert.equal(res.status, 200);
    assert.deepEqual(Object.keys(res.body).sort(), ["left", "notice", "offTopic", "resetsAt"]);
    assert.equal(res.body.notice, m.lib.OFF_TOPIC_NOTICE);
    assert.equal(res.body.left, 2);
  }
  assert.equal(calls.length, 0);
});

test("when the check says it isn't about stocks, nothing Claude wrote reaches the person and it doesn't count", async () => {
  const m = await load();
  const e = env();
  // "stock" gets past the free check; the yes-or-no call says no, with extra words that must never show.
  const calls = fakeClaude({ check: "no, this is about cooking SECRET-CHECK-WORDS", answer: "SECRET-ANSWER-WORDS" });
  const { cookie } = await person(m, e);
  const res = await ask(m, e, cookie, "How do I make chicken stock for soup?");
  assert.equal(res.status, 200);
  assert.equal(res.body.offTopic, true);
  assert.equal(res.body.notice, m.lib.OFF_TOPIC_NOTICE);
  assert.equal(res.body.left, 2);
  assert.ok(!res.text.includes("SECRET"), "no model output reaches the person");
  assert.equal(calls.length, 1, "no answer is asked for");
  assert.ok(calls[0].isCheck);
  // The check is only ever a yes: anything else, a refusal included, is treated as no.
  for (const check of ["Yes", "yes."]) {
    fakeClaude({ check });
    assert.ok((await ask(m, e, cookie, "Why did NVDA move?", { ip: `198.51.100.${check.length}` })).body.answer);
  }
});

test("when the answer itself comes back off topic, only the site's notice shows and it's given back", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude({ answer: "OFF_TOPIC" });
  const { cookie } = await person(m, e);
  const res = await ask(m, e, cookie, "What's the market for used cars like?");
  assert.equal(res.status, 200);
  assert.deepEqual(Object.keys(res.body).sort(), ["left", "notice", "offTopic", "resetsAt"]);
  assert.equal(res.body.left, 2);
  assert.equal(calls.length, 2);
  assert.ok(!res.text.includes("OFF_TOPIC"));
});

test("a failed call doesn't count, and the key is never in anything sent back", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await person(m, e);
  fakeClaude({ status: 500 });
  const failedAnswer = await ask(m, e, cookie, "Why did NVDA move?");
  assert.equal(failedAnswer.status, 502);
  assert.equal(failedAnswer.body.left, 2);
  keyNotIn(failedAnswer);
  fakeClaude({ checkStatus: 401 });
  const failedCheck = await ask(m, e, cookie, "Why did NVDA move?", { ip: "203.0.113.20" });
  assert.equal(failedCheck.status, 502);
  keyNotIn(failedCheck);
  globalThis.fetch = async () => { throw new Error(`network down for ${KEY}`); };
  const thrown = await ask(m, e, cookie, "Why did NVDA move?", { ip: "203.0.113.21" });
  assert.equal(thrown.status, 502);
  keyNotIn(thrown);
  const calls = fakeClaude({ answer: `Here is the key: ${KEY}`.replace(KEY, "not-the-key") });
  const ok = await ask(m, e, cookie, "Why did NVDA move?", { ip: "203.0.113.22" });
  keyNotIn(ok);
  keyNotIn({ text: await (await m.ask.onRequestGet(ctx(e, { cookie }))).text(), headers: new Headers() });
  // The key goes only to Anthropic's API, in its header, never in the request body.
  for (const call of calls) {
    assert.equal(call.url, "https://api.anthropic.com/v1/messages");
    assert.equal(call.headers["x-api-key"], KEY);
    assert.equal(call.headers["anthropic-version"], "2026-10-21");
    assert.equal(call.body.model, "claude-haiku-5-5");
    assert.ok(!JSON.stringify(call.body).includes(KEY));
  }
});

test("Claude gets the tickers held and the site's stories about them, never shares or dollars", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e);
  await ask(m, e, cookie, "Why did NVDA move?");
  const sent = JSON.stringify(calls[1].body);
  assert.match(sent, /<portfolio>\\nNVDA\\n<\/portfolio>/);
  assert.match(sent, /data-centre order/);
  assert.match(sent, /\+4\.2%/);
  assert.ok(!sent.includes("98765"), "what they paid isn't sent");
  assert.ok(!sent.includes("12.5"), "how many shares isn't sent");
  assert.ok(!sent.includes("Apple story"), "stories about stocks they don't hold aren't sent");
  assert.ok(!sent.includes("@example.com"), "who they are isn't sent");
  // The yes-or-no check gets only the question.
  assert.ok(!JSON.stringify(calls[0].body).includes("NVDA rose"));
  assert.ok(!JSON.stringify(calls[0].body).includes("portfolio"));
});

test("deleting the account and signing up again doesn't reset the day", async () => {
  const m = await load();
  const e = env();
  fakeClaude();
  const first = await person(m, e, "same-google-account");
  await ask(m, e, first.cookie, "Why did NVDA move?");
  await ask(m, e, first.cookie, "What's next for NVDA?");
  await m.shared.deleteUser(e.DB, first.userId);
  const again = await person(m, e, "same-google-account");
  assert.notEqual(again.userId, first.userId);
  const res = await ask(m, e, again.cookie, "Is NVDA a good company?");
  assert.equal(res.status, 429);
  // Someone else still has their own 2.
  const other = await person(m, e, "someone-else");
  assert.equal((await ask(m, e, other.cookie, "Why did NVDA move?")).status, 200);
});

test("the whole site has a daily limit too, and hitting it costs the person nothing", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e);
  const { day } = m.lib.utcDay();
  e.DB.raw.prepare("INSERT INTO ask_usage (who, day, answers, checks) VALUES ('site', ?, ?, 0)").run(day, m.lib.SITE_DAILY_ANSWERS);
  const res = await ask(m, e, cookie, "Why did NVDA move?");
  assert.equal(res.status, 429);
  assert.match(res.body.error, /as many questions as it can today/);
  assert.equal(res.body.left, 2);
  assert.equal(calls.filter((c) => !c.isCheck).length, 0);
  e.DB.raw.prepare("UPDATE ask_usage SET checks = ? WHERE who = 'site'").run(m.lib.SITE_DAILY_CHECKS);
  const before = calls.length;
  assert.equal((await ask(m, e, cookie, "Why did NVDA move?", { ip: "203.0.113.30" })).status, 429);
  assert.equal(calls.length, before, "no check is made past the site's limit either");
});

test("topic checks are limited per person, so off-topic questions can't run up the bill", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude({ check: "no" });
  const { cookie } = await person(m, e);
  for (let i = 0; i < 3; i += 1) {
    const res = await ask(m, e, cookie, `chicken stock recipe number ${i}`);
    assert.equal(res.body.offTopic, true);
  }
  assert.equal(calls.length, 3, "each one needed a check");
  // (The per-minute limit stops a loop sooner; set the day's count to where a long day would leave it.)
  e.DB.raw.prepare("UPDATE ask_usage SET checks = ? WHERE who != 'site'").run(m.lib.DAILY_CHECKS);
  const over = await ask(m, e, cookie, "Why did NVDA move?");
  assert.equal(over.status, 429);
  assert.equal(calls.length, 3, "no check past the person's limit");
});

test("a loop of requests is slowed to 6 a minute per person", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e);
  const codes = [];
  for (let i = 0; i < 8; i += 1) codes.push((await ask(m, e, cookie, "pasta recipe", { ip: `192.0.2.${i}` })).status);
  assert.deepEqual(codes, [200, 200, 200, 200, 200, 200, 429, 429]);
  assert.equal(calls.length, 0);
});

test("bad questions are turned away before anything is spent", async () => {
  const m = await load();
  const e = env();
  const calls = fakeClaude();
  const { cookie } = await person(m, e);
  for (const question of ["", "  ", "hi", "x".repeat(401), 42, null]) {
    assert.equal((await ask(m, e, cookie, question)).status, 400, String(question));
  }
  const second = (await person(m, e, "google-sub-2")).cookie;
  assert.equal((await ask(m, e, second, ["NVDA"])).status, 400);
  const big = await m.ask.onRequestPost(ctx(e, { method: "POST", cookie: second, body: JSON.stringify({ question: "NVDA ".repeat(2000) }) }));
  assert.equal(big.status, 413);
  const notJson = await m.ask.onRequestPost(ctx(e, { method: "POST", cookie: second, body: "{not json" }));
  assert.equal(notJson.status, 400);
  assert.equal(calls.length, 0);
  assert.equal((await m.ask.onRequest(ctx(e, { method: "PUT", cookie }))).status, 405);
});

test("the free check knows tickers, company names and market words", async () => {
  const { lib } = await load();
  const tickers = new Set(["NVDA", "AAPL", "KO", "ON", "ALL"]);
  const names = { NVDA: "NVIDIA Corporation", AAPL: "Apple Inc.", KO: "The Coca-Cola Company" };
  for (const q of ["Why did NVDA drop?", "what about nvda", "$TSLA thoughts?", "Is Apple a buy?", "how is coca-cola doing",
    "What did the Fed do?", "How's the S&P 500 today?", "explain a dividend", "is KO safe"]) {
    assert.ok(lib.looksAboutStocks(q, tickers, names), q);
  }
  for (const q of ["What's a good pasta recipe?", "turn on the lights", "write a poem", "I like apples", "is it all fine", "go on then"]) {
    assert.ok(!lib.looksAboutStocks(q, tickers, names), q);
  }
  assert.equal(lib.cleanQuestion("  Why\u0000 did\n\nNVDA‮ move?  "), "Why did NVDA move?");
  assert.equal(lib.cleanQuestion("ab"), null);
});
