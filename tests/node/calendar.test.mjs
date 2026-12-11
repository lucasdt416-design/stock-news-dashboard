// Run with: node --test tests/node/calendar.test.mjs
// The private calendar link: making, replacing and turning it off, and the feed a calendar app reads.
import assert from "node:assert/strict";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, test } from "node:test";
import { pathToFileURL } from "node:url";

import { fakeD1 } from "./fake_d1.mjs";
import { copyFunctions } from "./helpers.mjs";

const ORIGIN = "https://stocks.example";
const tempDir = mkdtempSync(join(tmpdir(), "calendar-test-"));
let loads = 0;
after(() => rmSync(tempDir, { recursive: true, force: true }));

async function load() {
  loads += 1;
  const root = copyFunctions(tempDir, `copy-${loads}`);
  const get = async (path) => import(pathToFileURL(join(root, ...path.split("/"))).href);
  return {
    calendar: await get("api/calendar.js"),
    feed: await get("api/ical/[token].js"),
    account: await get("api/account.js"),
    shared: await get("_shared/account.js"),
    ical: await get("_shared/ical.js"),
  };
}

// The site's public event list, as data/brief.json carries it.
const EVENTS = [
  { t: "NVDA", d: "2026-12-20", k: "results", h: "NVIDIA Q4 results", u: "https://investor.nvidia.com/q4", est: false },
  { t: "NVDA", d: "2026-12-28", k: "dividend", h: "", u: "", est: true },
  { t: "AAPL", d: "2026-12-21", k: "results", h: "Apple results", u: "https://apple.example/ir", est: false },
  { t: "MSFT", d: "2026-12-22", k: "filing", h: "Annual report", u: "https://sec.example/10k", est: false },
  // Text that tries to break out of its line and add its own event and attendee.
  { t: "NVDA", d: "2026-12-23", k: "event", h: "Investor day, Q&A; more\r\nEND:VEVENT\r\nBEGIN:VEVENT\r\nATTENDEE:mailto:x@evil.example", u: "javascript:alert(1)", est: false },
  { t: "NVDA", d: "2026-02-30", k: "results", h: "not a real day", u: "", est: false },
  { t: "NVDA", d: "2026-12-24", k: "event", h: "Long " + "é".repeat(120), u: "http://not-https.example", est: false },
];

function env(extra = {}) {
  const assets = {
    calls: 0,
    async fetch(request) {
      this.calls += 1;
      assert.equal(new URL(request.url).pathname, "/data/brief.json");
      return new Response(JSON.stringify({ v: 1, events: EVENTS }), { headers: { "Content-Type": "application/json" } });
    },
  };
  return { DB: fakeD1(), GOOGLE_CLIENT_ID: "id.apps.googleusercontent.com", GOOGLE_CLIENT_SECRET: "not-a-real-secret", ASSETS: assets, ...extra };
}

function ctx(e, path, { method = "GET", cookie = "", origin = null, ip = "203.0.113.9", params } = {}) {
  const headers = new Headers();
  if (cookie) headers.set("Cookie", cookie);
  if (origin) headers.set("Origin", origin);
  headers.set("CF-Connecting-IP", ip);
  return { request: new Request(ORIGIN + path, { method, headers }), env: e, params: params || {}, waitUntil: () => {} };
}

/** A signed-in person with a saved portfolio, made with the site's own account code. */
async function person(m, e, sub, doc) {
  const userId = await m.shared.findOrCreateUser(e.DB, { sub, email: `${sub}@example.com`, name: "" });
  const setCookie = await m.shared.startSession(e.DB, userId);
  const cookie = setCookie.split(";")[0];
  if (doc) {
    e.DB.raw.prepare("INSERT INTO portfolios (user_id, doc, rev, updated_at) VALUES (?, ?, 1, ?)")
      .run(userId, JSON.stringify(doc), new Date().toISOString());
  }
  return { userId, cookie };
}

const PAT_DOC = {
  v: 1,
  holdings: [{ t: "NVDA", sh: 12.5, paid: 98765.43, bought: "2023-05", sector: null, usd: null }],
  // MSFT is still owned by the trades; AAPL was bought and all sold again.
  trades: [
    { id: "a1", t: "MSFT", side: "buy", d: "2024-01-02", sh: 3, amt: 1111.11 },
    { id: "a2", t: "AAPL", side: "buy", d: "2024-01-02", sh: 2, amt: 300 },
    { id: "a3", t: "AAPL", side: "sell", d: "2024-06-02", sh: 2, amt: 400 },
  ],
};

async function makeLink(m, e, cookie) {
  const res = await m.calendar.onRequestPost(ctx(e, "/api/calendar", { method: "POST", cookie, origin: ORIGIN }));
  assert.equal(res.status, 200);
  const body = await res.json();
  const match = new RegExp(`^${ORIGIN}/api/ical/([A-Za-z0-9_-]{43})\\.ics$`).exec(body.url);
  assert.ok(match, body.url);
  return { ...body, secret: match[1] };
}

function readFeed(m, e, secret, opts = {}) {
  const token = `${secret}.ics`;
  return m.feed.onRequestGet(ctx(e, `/api/ical/${token}`, { params: { token }, ...opts }));
}

/** Unfolds the calendar's lines the way a calendar app does. */
function unfold(body) {
  return body.replace(/\r\n /g, "").split("\r\n");
}

test("with accounts off, the link can't be made and every feed address is a plain 404", async () => {
  const m = await load();
  const e = { ASSETS: env().ASSETS };
  assert.equal((await m.calendar.onRequestGet(ctx(e, "/api/calendar"))).status, 503);
  assert.equal((await m.calendar.onRequestPost(ctx(e, "/api/calendar", { method: "POST", origin: ORIGIN }))).status, 503);
  assert.equal((await readFeed(m, e, "A".repeat(43))).status, 404);
});

test("making the link needs a session and this site's Origin, and the secret is shown once and stored only as a hash", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await person(m, e, "1001", PAT_DOC);

  assert.equal((await m.calendar.onRequestGet(ctx(e, "/api/calendar"))).status, 401);
  assert.equal((await m.calendar.onRequestPost(ctx(e, "/api/calendar", { method: "POST", origin: ORIGIN }))).status, 401);
  assert.equal((await m.calendar.onRequestPost(ctx(e, "/api/calendar", { method: "POST", cookie }))).status, 403, "no Origin");
  assert.equal((await m.calendar.onRequestPost(ctx(e, "/api/calendar", { method: "POST", cookie, origin: "https://evil.example" }))).status, 403);
  assert.equal((await m.calendar.onRequest(ctx(e, "/api/calendar", { method: "PUT", cookie, origin: ORIGIN }))).status, 405);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM calendar_feeds").get().n, 0);

  assert.deepEqual(await (await m.calendar.onRequestGet(ctx(e, "/api/calendar", { cookie }))).json(), { on: false });
  const link = await makeLink(m, e, cookie);
  assert.equal(link.on, true);
  const stored = e.DB.raw.prepare("SELECT * FROM calendar_feeds").all();
  assert.equal(stored.length, 1);
  assert.notEqual(stored[0].token_hash, link.secret);
  assert.ok(!JSON.stringify(stored).includes(link.secret), "the secret itself is never stored");
  const status = await (await m.calendar.onRequestGet(ctx(e, "/api/calendar", { cookie }))).json();
  assert.deepEqual(Object.keys(status).sort(), ["on", "since"], "the link is never shown again");
});

test("the feed lists only what the person holds, with no amounts, and text can't add lines or events", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await person(m, e, "1002", PAT_DOC);
  const { secret } = await makeLink(m, e, cookie);

  const res = await readFeed(m, e, secret);
  assert.equal(res.status, 200);
  assert.equal(res.headers.get("Content-Type"), "text/calendar; charset=utf-8");
  assert.match(res.headers.get("Cache-Control"), /no-store/);
  assert.equal(res.headers.get("Referrer-Policy"), "no-referrer");
  assert.equal(res.headers.get("Set-Cookie"), null);
  const body = await res.text();

  // Lines end in CRLF, none longer than 75 bytes, and no bare CR or LF anywhere.
  assert.ok(body.endsWith("\r\n"));
  for (const line of body.split("\r\n")) {
    assert.ok(Buffer.byteLength(line) <= 75, line);
    assert.ok(!/[\r\n]/.test(line));
  }
  const lines = unfold(body);
  assert.equal(lines.filter((l) => l === "BEGIN:VEVENT").length, 5, "NVDA x4 and MSFT; not AAPL, not the impossible day");
  assert.equal(lines.filter((l) => l === "BEGIN:VEVENT").length, lines.filter((l) => l === "END:VEVENT").length);
  assert.ok(!lines.some((l) => l.startsWith("ATTENDEE")), "a headline can't add a property");
  assert.ok(lines.includes("SUMMARY:NVDA: Investor day\\, Q&A\\; more END:VEVENT BEGIN:VEVENT ATTENDEE:mailto:x@evil.example"));
  assert.ok(!body.includes("AAPL"), "AAPL was all sold");
  assert.ok(lines.includes("SUMMARY:MSFT filing"));
  assert.ok(lines.includes("SUMMARY:NVDA dividend (expected)"));
  assert.ok(lines.includes("DTSTART;VALUE=DATE:20261220") && lines.includes("DTEND;VALUE=DATE:20261221"));
  assert.ok(lines.includes("URL:https://investor.nvidia.com/q4"));
  assert.ok(!body.includes("javascript:") && !body.includes("http://not-https"), "only https links");
  for (const secretThing of ["12.5", "98765", "1111", "1002@example.com"]) assert.ok(!body.includes(secretThing), secretThing);

  // The same event keeps the same id, so calendar apps update it rather than add it twice.
  const again = unfold(await (await readFeed(m, e, secret)).text()).filter((l) => l.startsWith("UID:"));
  assert.deepEqual(again, lines.filter((l) => l.startsWith("UID:")));
});

test("a new link stops the old one at once; turning it off stops it; nothing else opens anyone's feed", async () => {
  const m = await load();
  const e = env();
  const pat = await person(m, e, "1003", PAT_DOC);
  const sam = await person(m, e, "1004", { v: 1, holdings: [{ t: "AAPL", sh: 1, paid: null, bought: null, sector: null, usd: null }], trades: [] });
  const first = await makeLink(m, e, pat.cookie);
  const second = await makeLink(m, e, pat.cookie);
  assert.equal((await readFeed(m, e, first.secret)).status, 404);
  assert.equal((await readFeed(m, e, second.secret)).status, 200);

  const samLink = await makeLink(m, e, sam.cookie);
  const samFeed = await (await readFeed(m, e, samLink.secret)).text();
  assert.ok(samFeed.includes("AAPL") && !samFeed.includes("NVDA"), "each link shows only its owner's stocks");

  // Sam can't turn off Pat's link: DELETE only ever touches the caller's own.
  assert.equal((await m.calendar.onRequestDelete(ctx(e, "/api/calendar", { method: "DELETE", cookie: sam.cookie, origin: ORIGIN }))).status, 200);
  assert.equal((await readFeed(m, e, second.secret)).status, 200);
  assert.equal((await readFeed(m, e, samLink.secret)).status, 404);

  assert.equal((await m.calendar.onRequestDelete(ctx(e, "/api/calendar", { method: "DELETE", cookie: pat.cookie }))).status, 403, "no Origin");
  assert.equal((await m.calendar.onRequestDelete(ctx(e, "/api/calendar", { method: "DELETE", cookie: pat.cookie, origin: ORIGIN }))).status, 200);
  assert.equal((await readFeed(m, e, second.secret)).status, 404);

  // A made-up secret of the right shape, or the stored hash itself, finds nothing.
  const fresh = await makeLink(m, e, pat.cookie);
  const hash = e.DB.raw.prepare("SELECT token_hash FROM calendar_feeds WHERE user_id = ?").get(pat.userId).token_hash;
  assert.equal((await readFeed(m, e, "B".repeat(43))).status, 404);
  assert.equal((await readFeed(m, e, hash)).status, 404);
  assert.equal((await readFeed(m, e, fresh.secret)).status, 200);
});

test("an address that isn't the shape of our links never reaches the database, and answers say nothing", async () => {
  const m = await load();
  const e = env();
  let asked = 0;
  const realPrepare = e.DB.prepare.bind(e.DB);
  e.DB.prepare = (sql) => { asked += 1; return realPrepare(sql); };
  for (const token of ["", "short.ics", "A".repeat(42) + ".ics", "A".repeat(44), "A".repeat(42) + "=.ics", "../../etc/passwd", "A".repeat(43) + ".ics.ics"]) {
    const res = await m.feed.onRequestGet(ctx(e, "/api/ical/x", { params: { token } }));
    assert.equal(res.status, 404, token);
    assert.equal(await res.text(), "Not found.\n");
  }
  assert.equal(asked, 0);
  assert.equal((await m.feed.onRequest(ctx(e, "/api/ical/x", { method: "POST", params: { token: "A".repeat(43) } }))).status, 405);
});

test("deleting the account removes the calendar link with everything else", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await person(m, e, "1005", PAT_DOC);
  const { secret } = await makeLink(m, e, cookie);
  const res = await m.account.onRequestDelete(ctx(e, "/api/account", { method: "DELETE", cookie, origin: ORIGIN }));
  assert.equal(res.status, 200);
  for (const table of ["users", "sessions", "portfolios", "calendar_feeds"]) {
    assert.equal(e.DB.raw.prepare(`SELECT COUNT(*) AS n FROM ${table}`).get().n, 0, table);
  }
  assert.equal((await readFeed(m, e, secret)).status, 404);
});

test("too many reads are turned away, per address and per link", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await person(m, e, "1006", PAT_DOC);
  const { secret } = await makeLink(m, e, cookie);
  let last;
  for (let i = 0; i < 21; i += 1) last = await readFeed(m, e, secret, { ip: `198.51.100.${i}` });
  assert.equal(last.status, 429, "one link read from many addresses");
  for (let i = 0; i < 61; i += 1) last = await readFeed(m, e, "C".repeat(43), { ip: "192.0.2.1" });
  assert.equal(last.status, 429, "one address guessing many links");
});

test("a broken or missing event list gives an empty calendar, and a database error says nothing", async () => {
  const m = await load();
  const e = env({ ASSETS: { fetch: async () => new Response("not json") } });
  const { cookie } = await person(m, e, "1007", PAT_DOC);
  const { secret } = await makeLink(m, e, cookie);
  const body = await (await readFeed(m, e, secret)).text();
  assert.ok(body.startsWith("BEGIN:VCALENDAR\r\n") && body.endsWith("END:VCALENDAR\r\n") && !body.includes("VEVENT"));

  e.DB.prepare = () => { throw new Error("D1_ERROR: secret detail"); };
  const res = await readFeed(m, e, secret);
  assert.equal(res.status, 503);
  assert.ok(!(await res.text()).includes("D1"));
});

test("the calendar text helpers escape, fold and filter as the standard asks", async () => {
  const { ical } = await load();
  assert.equal(ical.icsText("a\\b;c,d\ne f"), "a\\\\b\\;c\\,d e f");
  const folded = ical.foldLine("SUMMARY:" + "€".repeat(60));
  for (const piece of folded.split("\r\n")) assert.ok(Buffer.byteLength(piece) <= 75);
  assert.equal(folded.replace(/\r\n /g, ""), "SUMMARY:" + "€".repeat(60), "no character is split");
  assert.equal(ical.safeLink("https://user:pw@example.com/"), "");
  assert.equal(ical.safeLink("data:text/html,hi"), "");
  assert.deepEqual([...ical.heldTickers(PAT_DOC)].sort(), ["MSFT", "NVDA"]);
  assert.deepEqual([...ical.heldTickers(null)], []);
});
