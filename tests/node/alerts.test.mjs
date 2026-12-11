// Run with: node --test tests/node/alerts.test.mjs
// Phone and browser alerts: what an alert says, turning alerts on and off, the test alert and the
// daily send, against the real migrations on a stand-in D1.
import assert from "node:assert/strict";
import crypto from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";

import { fakeD1 } from "./fake_d1.mjs";
import { copyFunctions } from "./helpers.mjs";
import { alertsFor, cleanTickers, messageFor } from "../../functions/_shared/push_alerts.js";

const ORIGIN = "https://stocks.example";
const RUN_SECRET = "r".repeat(40);
const tempDir = mkdtempSync(join(tmpdir(), "alerts-test-"));
let loads = 0;
after(() => rmSync(tempDir, { recursive: true, force: true }));

async function load() {
  loads += 1;
  const root = copyFunctions(tempDir, `copy-${loads}`);
  const get = async (path) => import(pathToFileURL(join(root, ...path.split("/"))).href);
  return { alerts: await get("api/alerts.js"), test: await get("api/alerts-test.js"), run: await get("api/alerts-run.js") };
}

const BRIEF = {
  v: 1,
  generated: "2026-12-11",
  stories: [
    { t: "NVDA", d: "2026-12-10", k: "filing", s: 8.2, h: "Form 8-K: NVIDIA names a new finance chief" },
    { t: "NVDA", d: "2026-12-10", k: "filing", s: 7.1, h: "Form 4: a director bought shares" },
    { t: "AAPL", d: "2026-12-10", k: "filing", s: 5, h: "A routine filing" },
    { t: "MSFT", d: "2026-12-10", k: "news", s: 9, h: "Not a filing" },
    { t: "AAPL", d: "2026-12-01", k: "filing", s: 9, h: "Too old" },
  ],
  days: [
    { t: "AAPL", d: "2026-12-10", m: -6.4, mk: -0.2, v: "own" },
    { t: "MSFT", d: "2026-12-10", m: 3.1, mk: 2.9, v: "market" },
  ],
  results: [
    { t: "NVDA", d: "2026-12-10", eps: 0.81, epsEst: 0.75, rev: 3.5e10, revEst: 3.4e10 },
    { t: "AAPL", d: "2026-12-09", eps: 1.2, epsEst: 1.2 },
  ],
};

function vapidEnv() {
  const pair = crypto.generateKeyPairSync("ec", { namedCurve: "P-256" });
  const jwk = pair.privateKey.export({ format: "jwk" });
  const raw = Buffer.concat([Buffer.from([4]), Buffer.from(jwk.x, "base64url"), Buffer.from(jwk.y, "base64url")]);
  return { VAPID_PUBLIC_KEY: raw.toString("base64url"), VAPID_PRIVATE_KEY: jwk.d, VAPID_SUBJECT: "mailto:alerts@example.com" };
}

function env(extra = {}) {
  const assets = {
    async fetch(request) {
      assert.equal(new URL(request.url).pathname, "/data/brief.json");
      return new Response(JSON.stringify(BRIEF), { headers: { "Content-Type": "application/json" } });
    },
  };
  return { DB: fakeD1(), ASSETS: assets, PUSH_RUN_SECRET: RUN_SECRET, ...vapidEnv(), ...extra };
}

function ctx(e, path, { method = "GET", origin = null, body, ip = "203.0.113.9", auth = "" } = {}) {
  const headers = new Headers();
  if (origin) headers.set("Origin", origin);
  if (auth) headers.set("Authorization", auth);
  headers.set("CF-Connecting-IP", ip);
  if (body !== undefined) headers.set("Content-Type", "application/json");
  const init = { method, headers };
  if (body !== undefined) init.body = typeof body === "string" ? body : JSON.stringify(body);
  return { request: new Request(ORIGIN + path, init), env: e, params: {}, waitUntil: () => {} };
}

function device(host = "fcm.googleapis.com") {
  const ecdh = crypto.createECDH("prime256v1");
  ecdh.generateKeys();
  return {
    endpoint: `https://${host}/fcm/send/${crypto.randomBytes(12).toString("hex")}`,
    keys: { p256dh: ecdh.getPublicKey().toString("base64url"), auth: crypto.randomBytes(16).toString("base64url") },
  };
}

/** Replaces fetch for the push service while fn runs; answers with the given status. */
async function withPushService(status, fn) {
  const real = globalThis.fetch;
  const sent = [];
  globalThis.fetch = async (url, init) => { sent.push({ url: String(url), init }); return new Response(null, { status: typeof status === "function" ? status(String(url)) : status }); };
  try { return { result: await fn(), sent }; } finally { globalThis.fetch = real; }
}

test("an alert names what happened, most important first, once per company and kind", () => {
  const items = alertsFor(BRIEF, ["NVDA", "AAPL", "MSFT"], "2026-12-09", "2026-12-11");
  assert.deepEqual(items.map(i => i.text), [
    "NVDA beat earnings estimates by 8%",
    "NVDA filed: Form 8-K: NVIDIA names a new finance chief",
    "AAPL fell 6.4% on its own",
    "MSFT rose 3.1% with the market",
  ]);
  // AAPL's results on the 9th were before the window; only tickers asked about count.
  assert.deepEqual(alertsFor(BRIEF, ["TSLA"], "2026-12-01", "2026-12-11"), []);
  const message = messageFor(items);
  assert.equal(message.title, "4 updates for your stocks");
  assert.deepEqual(message.body.split("\n"), [
    "NVDA beat earnings estimates by 8%",
    "NVDA filed: Form 8-K: NVIDIA names a new finance chief",
    "AAPL fell 6.4% on its own",
    "and 1 more in your briefing",
  ]);
  assert.equal(message.url, "/portfolio.html");
  const one = messageFor(alertsFor(BRIEF, ["AAPL"], "2026-12-08", "2026-12-11").slice(0, 1));
  assert.equal(one.title, "AAPL matched earnings estimates");
  assert.equal(messageFor([]), null);
});

test("tickers are cleaned and capped", () => {
  assert.deepEqual(cleanTickers(["nvda", " AAPL", "NVDA", "bad ticker!", 5, null]), ["AAPL", "NVDA"]);
  assert.equal(cleanTickers("NVDA"), null);
  assert.equal(cleanTickers(Array.from({ length: 101 }, (_, i) => `T${i}`)), null);
  assert.equal(cleanTickers(Array.from({ length: 100 }, (_, i) => `T${i}`)).length, 100);
});

test("with no VAPID keys or database, alerts are off: the page isn't offered them and nothing is stored", async () => {
  const m = await load();
  const e = { ASSETS: env().ASSETS };
  const get = await m.alerts.onRequestGet(ctx(e, "/api/alerts"));
  assert.deepEqual(await get.json(), { available: false });
  assert.equal((await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: ORIGIN, body: { ...device(), tickers: [] } }))).status, 503);
  assert.equal((await m.test.onRequestPost(ctx(e, "/api/alerts-test", { method: "POST", origin: ORIGIN, body: device() }))).status, 503);
  assert.equal((await m.run.onRequestPost(ctx(e, "/api/alerts-run", { method: "POST", auth: `Bearer ${RUN_SECRET}` }))).status, 404);
});

test("turning alerts on stores the device and its tickers, from this site only, and updates in place", async () => {
  const m = await load();
  const e = env();
  const get = await (await m.alerts.onRequestGet(ctx(e, "/api/alerts"))).json();
  assert.deepEqual(get, { available: true, key: e.VAPID_PUBLIC_KEY });

  const dev = device();
  const body = { ...dev, tickers: ["nvda", "AAPL"] };
  assert.equal((await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", body }))).status, 403, "no Origin");
  assert.equal((await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: "https://evil.example", body }))).status, 403);
  const ok = await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: ORIGIN, body }));
  assert.equal(ok.status, 200);
  assert.deepEqual(await ok.json(), { on: true, count: 2 });
  assert.equal(ok.headers.get("Cache-Control"), "no-store, private");

  const again = await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: ORIGIN, body: { ...dev, tickers: ["MSFT"] } }));
  assert.equal(again.status, 200);
  const rows = e.DB.raw.prepare("SELECT * FROM push_subscriptions").all();
  assert.equal(rows.length, 1);
  assert.equal(rows[0].tickers, '["MSFT"]');
  assert.equal(rows[0].endpoint, dev.endpoint);
  assert.notEqual(rows[0].id, dev.endpoint, "the row is keyed by a hash of the address");
  assert.match(rows[0].last_day, /^\d{4}-\d{2}-\d{2}$/);
});

test("a subscription that isn't at a real push service, or isn't well formed, is refused", async () => {
  const m = await load();
  const e = env();
  const post = (body, ip) => m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: ORIGIN, body, ip }));
  const dev = device();
  for (const [i, body] of [
    { ...device("evil.example"), tickers: [] },
    { ...dev, endpoint: "http://fcm.googleapis.com/fcm/send/x", tickers: [] },
    { ...dev, keys: { p256dh: dev.keys.p256dh, auth: "short" }, tickers: [] },
    { ...dev, tickers: "NVDA" },
    { ...dev, tickers: Array.from({ length: 101 }, (_, j) => `T${j}`) },
    "not json",
  ].entries()) assert.equal((await post(body, `198.51.100.${i}`)).status, 400, JSON.stringify(body).slice(0, 80));
  const huge = await post({ ...dev, tickers: [], pad: "x".repeat(9000) }, "198.51.100.99");
  assert.equal(huge.status, 413);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM push_subscriptions").get().n, 0);
});

test("one visitor can make at most 10 changes a minute", async () => {
  const m = await load();
  const e = env();
  const statuses = [];
  for (let i = 0; i < 12; i += 1) {
    statuses.push((await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: ORIGIN, body: { ...device(), tickers: [] } }))).status);
  }
  assert.deepEqual(statuses.slice(0, 10), Array(10).fill(200));
  assert.deepEqual(statuses.slice(10), [429, 429]);
});

test("only the device itself can turn its alerts off, and that deletes the row", async () => {
  const m = await load();
  const e = env();
  const dev = device();
  await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: ORIGIN, body: { ...dev, tickers: ["NVDA"] } }));
  const del = (body, origin = ORIGIN) => m.alerts.onRequestDelete(ctx(e, "/api/alerts", { method: "DELETE", origin, body, ip: "192.0.2.7" }));
  assert.equal((await del({ endpoint: dev.endpoint, keys: { auth: dev.keys.auth } }, "https://evil.example")).status, 403);
  // Knowing the address alone isn't enough.
  assert.equal((await del({ endpoint: dev.endpoint, keys: { auth: crypto.randomBytes(16).toString("base64url") } })).status, 200);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM push_subscriptions").get().n, 1);
  assert.equal((await del({ endpoint: dev.endpoint, keys: { auth: dev.keys.auth } })).status, 200);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM push_subscriptions").get().n, 0);
});

test("a test alert goes only to a device that's on, and a gone device is removed", async () => {
  const m = await load();
  const e = env();
  const dev = device();
  await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: ORIGIN, body: { ...dev, tickers: ["NVDA"] } }));
  const send = (body, ip = "192.0.2.10") => m.test.onRequestPost(ctx(e, "/api/alerts-test", { method: "POST", origin: ORIGIN, body, ip }));

  const ok = await withPushService(201, () => send({ endpoint: dev.endpoint, keys: { auth: dev.keys.auth } }));
  assert.deepEqual(await ok.result.json(), { sent: true });
  assert.equal(ok.sent.length, 1);
  assert.equal(ok.sent[0].url, dev.endpoint);

  const stranger = await withPushService(201, () => send({ endpoint: device().endpoint, keys: { auth: dev.keys.auth } }, "192.0.2.11"));
  assert.equal(stranger.result.status, 404);
  assert.equal(stranger.sent.length, 0);
  assert.equal((await m.test.onRequestPost(ctx(e, "/api/alerts-test", { method: "POST", body: dev, ip: "192.0.2.12" }))).status, 403);

  const gone = await withPushService(410, () => send({ endpoint: dev.endpoint, keys: { auth: dev.keys.auth } }, "192.0.2.13"));
  assert.deepEqual(await gone.result.json(), { sent: false, gone: true });
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM push_subscriptions").get().n, 0);
});

test("the daily send needs the run secret, works in batches and sends each device one alert a day", async () => {
  const m = await load();
  const e = env();
  const devices = Array.from({ length: 5 }, () => device());
  const tickers = [["NVDA"], ["AAPL"], ["TSLA"], ["NVDA", "MSFT"], ["MSFT"]];
  for (const [i, dev] of devices.entries()) {
    await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: ORIGIN, body: { ...dev, tickers: tickers[i] }, ip: `192.0.2.${20 + i}` }));
  }
  // As if they'd turned alerts on before the 10th's news.
  e.DB.raw.prepare("UPDATE push_subscriptions SET last_day = '2026-12-09'").run();
  const run = (query, auth = `Bearer ${RUN_SECRET}`) => m.run.onRequestPost(ctx(e, `/api/alerts-run${query}`, { method: "POST", auth }));

  assert.equal((await run("", "Bearer wrong")).status, 401);
  assert.equal((await run("", "")).status, 401);
  assert.equal((await m.run.onRequestPost({ ...ctx(e, "/api/alerts-run", { method: "POST", auth: `Bearer ${"s".repeat(10)}` }), env: { ...e, PUSH_RUN_SECRET: "s".repeat(10) } })).status, 404, "a short secret switches the route off");

  // The last device's address now says it's gone.
  const goneEndpoint = devices[4].endpoint;
  const totals = { checked: 0, sent: 0, removed: 0, failed: 0 };
  const { sent } = await withPushService(url => (url === goneEndpoint ? 410 : 201), async () => {
    let after = "";
    for (let i = 0; i < 10; i += 1) {
      const body = await (await run(`?after=${encodeURIComponent(after)}&limit=2`)).json();
      for (const k of Object.keys(totals)) totals[k] += body[k];
      if (!body.next) break;
      after = body.next;
    }
  });
  // TSLA had no news, so that device is checked but gets nothing.
  assert.deepEqual(totals, { checked: 5, sent: 3, removed: 1, failed: 0 });
  assert.equal(sent.length, 4);
  assert.ok(!sent.some(s => s.url === devices[2].endpoint));
  const rows = e.DB.raw.prepare("SELECT last_day FROM push_subscriptions").all();
  assert.equal(rows.length, 4);
  assert.ok(rows.every(r => r.last_day === "2026-12-11"));

  // Running again the same day sends nothing.
  const second = await withPushService(201, async () => (await run("?limit=20")).json());
  assert.equal(second.result.sent, 0);
  assert.equal(second.sent.length, 0);
});

test("a send that fails is tried again on the next run", async () => {
  const m = await load();
  const e = env();
  const dev = device();
  await m.alerts.onRequestPost(ctx(e, "/api/alerts", { method: "POST", origin: ORIGIN, body: { ...dev, tickers: ["NVDA"] } }));
  e.DB.raw.prepare("UPDATE push_subscriptions SET last_day = '2026-12-09'").run();
  const run = () => m.run.onRequestPost(ctx(e, "/api/alerts-run", { method: "POST", auth: `Bearer ${RUN_SECRET}` }));
  const down = await withPushService(503, async () => (await run()).json());
  assert.equal(down.result.failed, 1);
  assert.equal(e.DB.raw.prepare("SELECT last_day FROM push_subscriptions").get().last_day, "2026-12-09");
  const up = await withPushService(201, async () => (await run()).json());
  assert.equal(up.result.sent, 1);
});
