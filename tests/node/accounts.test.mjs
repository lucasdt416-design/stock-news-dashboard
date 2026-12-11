// Run with: node --test tests/node/accounts.test.mjs
// Sign in with Google, sessions, and the saved portfolio, against a real SQLite with the real migration.
import assert from "node:assert/strict";
import { createHash, webcrypto } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { after, beforeEach, test } from "node:test";
import { pathToFileURL } from "node:url";

import { fakeD1 } from "./fake_d1.mjs";
import { copyFunctions } from "./helpers.mjs";

const ORIGIN = "https://stocks.example";
const CLIENT_ID = "test-client.apps.googleusercontent.com";
const CLIENT_SECRET = "not-a-real-secret-0123456789";
const tempDir = mkdtempSync(join(tmpdir(), "accounts-test-"));
const realFetch = globalThis.fetch;
let loads = 0;
let calls = [];
let tokenAnswer = null;
let certsAnswer = null;

// Google's signing key, made fresh for this run, and a second key nobody should trust.
const KID = "test-key-1";
const algo = { name: "RSASSA-PKCS1-v1_5", modulusLength: 2048, publicExponent: new Uint8Array([1, 0, 1]), hash: "SHA-256" };
const googleKey = await webcrypto.subtle.generateKey(algo, true, ["sign", "verify"]);
const strangerKey = await webcrypto.subtle.generateKey(algo, true, ["sign", "verify"]);
const googleJwk = { ...(await webcrypto.subtle.exportKey("jwk", googleKey.publicKey)), kid: KID, alg: "RS256", use: "sig" };

after(() => {
  rmSync(tempDir, { recursive: true, force: true });
  globalThis.fetch = realFetch;
});

async function load() {
  loads += 1;
  const root = copyFunctions(tempDir, `copy-${loads}`);
  const get = async (path) => import(pathToFileURL(join(root, ...path.split("/"))).href);
  return {
    start: await get("api/auth/google.js"),
    callback: await get("api/auth/callback.js"),
    logout: await get("api/auth/logout.js"),
    account: await get("api/account.js"),
    portfolio: await get("api/portfolio.js"),
    doc: await get("_shared/portfolio_doc.js"),
  };
}

function b64url(text) {
  return Buffer.from(text).toString("base64").replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

/** A Google-style ID token, signed with Google's test key unless told otherwise. */
async function idToken(claims, { header = { alg: "RS256", kid: KID, typ: "JWT" }, key = googleKey.privateKey } = {}) {
  const signed = `${b64url(JSON.stringify(header))}.${b64url(JSON.stringify(claims))}`;
  const sig = await webcrypto.subtle.sign("RSASSA-PKCS1-v1_5", key, new TextEncoder().encode(signed));
  return `${signed}.${Buffer.from(sig).toString("base64url")}`;
}

function goodClaims(nonce, extra = {}) {
  const now = Math.floor(Date.now() / 1000);
  return {
    iss: "https://accounts.google.com", aud: CLIENT_ID, azp: CLIENT_ID, sub: "1234567890",
    email: "pat@example.com", email_verified: true, name: "Pat Lee", iat: now - 5, exp: now + 600, nonce, ...extra,
  };
}

function env(extra = {}) {
  return { DB: fakeD1(), GOOGLE_CLIENT_ID: CLIENT_ID, GOOGLE_CLIENT_SECRET: CLIENT_SECRET, ...extra };
}

function ctx(e, path, { method = "GET", cookie = "", origin = null, body, type, site } = {}) {
  const headers = new Headers();
  if (cookie) headers.set("Cookie", cookie);
  if (origin) headers.set("Origin", origin);
  if (type) headers.set("Content-Type", type);
  if (site) headers.set("Sec-Fetch-Site", site);
  headers.set("CF-Connecting-IP", "203.0.113.9");
  return { request: new Request(ORIGIN + path, { method, headers, body }), env: e, waitUntil: () => {} };
}

function cookiesOf(res) {
  return res.headers.getSetCookie();
}

function cookieValue(res, name) {
  const line = cookiesOf(res).find((c) => c.startsWith(name + "="));
  return line ? line.slice(name.length + 1).split(";")[0] : null;
}

beforeEach(() => {
  calls = [];
  tokenAnswer = null;
  certsAnswer = null;
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url: String(url), options });
    if (String(url) === "https://www.googleapis.com/oauth2/v3/certs") {
      const { status = 200, body = { keys: [googleJwk] } } = certsAnswer || {};
      return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json", "Cache-Control": "public, max-age=20000" } });
    }
    if (String(url).startsWith("https://oauth2.googleapis.com/token")) {
      const { status = 200, body } = tokenAnswer || {};
      return new Response(JSON.stringify(body || {}), { status, headers: { "Content-Type": "application/json" } });
    }
    throw new Error("unexpected fetch " + url);
  };
});

/** Runs the start step and returns what Google would be sent, plus the state cookie. */
async function begin(m, e) {
  const res = await m.start.onRequestGet(ctx(e, "/api/auth/google"));
  assert.equal(res.status, 302);
  const to = new URL(res.headers.get("Location"));
  return { res, to, state: to.searchParams.get("state"), stateCookie: `__Host-sp_oauth=${cookieValue(res, "__Host-sp_oauth")}` };
}

/** A whole sign-in; returns the session cookie. claims change the token; tokenFor builds it another way. */
async function signIn(m, e, claims = {}, { tokenFor, cookie = "" } = {}) {
  const { to, state, stateCookie } = await begin(m, e);
  const nonce = to.searchParams.get("nonce");
  tokenAnswer = { body: { id_token: tokenFor ? await tokenFor(nonce) : await idToken(goodClaims(nonce, claims)) } };
  const both = cookie ? `${stateCookie}; ${cookie}` : stateCookie;
  const res = await m.callback.onRequestGet(ctx(e, `/api/auth/callback?code=4%2Fabc&state=${state}`, { cookie: both }));
  const token = cookieValue(res, "__Host-sp_session");
  return { res, cookie: token ? `__Host-sp_session=${token}` : "", token };
}

test("with no database or Google keys, accounts are simply off and say so", async () => {
  const m = await load();
  for (const e of [{}, { DB: fakeD1() }, { DB: fakeD1(), GOOGLE_CLIENT_ID: CLIENT_ID }]) {
    const res = await m.account.onRequestGet(ctx(e, "/api/account"));
    assert.equal(res.status, 200);
    assert.deepEqual(await res.json(), { available: false });
    assert.equal((await m.start.onRequestGet(ctx(e, "/api/auth/google"))).status, 503);
    assert.equal((await m.portfolio.onRequestGet(ctx(e, "/api/portfolio"))).status, 503);
  }
  assert.equal(calls.length, 0);
});

test("starting sign-in sends the browser to Google with state, nonce and a PKCE challenge", async () => {
  const m = await load();
  const e = env();
  const { res, to, state } = await begin(m, e);
  assert.equal(to.origin + to.pathname, "https://accounts.google.com/o/oauth2/v2/auth");
  assert.equal(to.searchParams.get("client_id"), CLIENT_ID);
  assert.equal(to.searchParams.get("redirect_uri"), ORIGIN + "/api/auth/callback");
  assert.equal(to.searchParams.get("response_type"), "code");
  assert.equal(to.searchParams.get("scope"), "openid email profile");
  assert.equal(to.searchParams.get("code_challenge_method"), "S256");
  assert.ok(!to.toString().includes(CLIENT_SECRET));
  const row = e.DB.raw.prepare("SELECT * FROM oauth_states WHERE state = ?").get(state);
  assert.ok(row, "the state is kept for the way back");
  const expected = createHash("sha256").update(row.verifier).digest("base64url");
  assert.equal(to.searchParams.get("code_challenge"), expected);
  assert.equal(to.searchParams.get("nonce"), row.nonce);
  const cookie = cookiesOf(res).find((c) => c.startsWith("__Host-sp_oauth="));
  for (const part of ["HttpOnly", "Secure", "SameSite=Lax", "Path=/"]) assert.ok(cookie.includes(part), part);
  assert.equal(calls.length, 0, "nothing is asked of Google until it sends the browser back");
});

test("a full sign-in sets a session cookie, keeps only its hash and finds the same person next time", async () => {
  const m = await load();
  const e = env();
  const { res, cookie, token } = await signIn(m, e);
  assert.equal(res.status, 302);
  assert.equal(res.headers.get("Location"), "/portfolio.html?signin=ok#holdings");
  const line = cookiesOf(res).find((c) => c.startsWith("__Host-sp_session="));
  for (const part of ["HttpOnly", "Secure", "SameSite=Lax", "Path=/"]) assert.ok(line.includes(part), part);
  assert.ok(token.length >= 40);

  const exchange = calls.find((c) => c.url.startsWith("https://oauth2.googleapis.com/token"));
  const sent = new URLSearchParams(exchange.options.body);
  assert.equal(sent.get("code"), "4/abc");
  assert.equal(sent.get("client_secret"), CLIENT_SECRET);
  assert.equal(sent.get("grant_type"), "authorization_code");
  assert.equal(sent.get("redirect_uri"), ORIGIN + "/api/auth/callback");
  assert.ok(sent.get("code_verifier").length >= 43);

  const sessions = e.DB.raw.prepare("SELECT token_hash FROM sessions").all();
  assert.equal(sessions.length, 1);
  assert.notEqual(sessions[0].token_hash, token, "the token itself is never stored");
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM oauth_states").get().n, 0, "each state works once");

  const me = await (await m.account.onRequestGet(ctx(e, "/api/account", { cookie }))).json();
  assert.deepEqual(me, { available: true, signedIn: true, email: "pat@example.com", name: "Pat Lee" });

  await signIn(m, e, { email: "pat.new@example.com" });
  const users = e.DB.raw.prepare("SELECT email FROM users").all();
  assert.deepEqual(users.map((u) => u.email), ["pat.new@example.com"], "one Google account is one user");
});

test("the way back is refused when anything doesn't match, and never says why", async () => {
  const m = await load();
  const claimsThatFail = [
    { aud: "someone-else.apps.googleusercontent.com" },
    { azp: "someone-else.apps.googleusercontent.com" },
    { iss: "https://evil.example" },
    { nonce: "not-the-nonce" },
    { exp: Math.floor(Date.now() / 1000) - 5 },
    { sub: "not a number" },
    { iat: Math.floor(Date.now() / 1000) + 3600 },
    { iat: undefined },
    { aud: [CLIENT_ID, "someone-else.apps.googleusercontent.com"] },
  ];
  for (const claims of claimsThatFail) {
    const e = env();
    const { res, cookie } = await signIn(m, e, claims);
    assert.equal(res.headers.get("Location"), "/portfolio.html?signin=failed#holdings", JSON.stringify(claims));
    assert.equal(cookie, "");
    assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM users").get().n, 0);
  }

  // State in the address that isn't the one in this browser's cookie: nothing is asked of Google.
  const e = env();
  const { state } = await begin(m, e);
  calls = [];
  let res = await m.callback.onRequestGet(ctx(e, `/api/auth/callback?code=x&state=${state}`, { cookie: "__Host-sp_oauth=" + "b".repeat(43) }));
  assert.equal(res.headers.get("Location"), "/portfolio.html?signin=failed#holdings");
  res = await m.callback.onRequestGet(ctx(e, `/api/auth/callback?code=x&state=${state}`));
  assert.equal(res.headers.get("Location"), "/portfolio.html?signin=failed#holdings");
  assert.equal(calls.length, 0);

  // Used once already.
  const second = await begin(m, e);
  e.DB.raw.prepare("DELETE FROM oauth_states").run();
  res = await m.callback.onRequestGet(ctx(e, `/api/auth/callback?code=x&state=${second.state}`, { cookie: second.stateCookie }));
  assert.equal(res.headers.get("Location"), "/portfolio.html?signin=failed#holdings");

  // Too old.
  const third = await begin(m, e);
  e.DB.raw.prepare("UPDATE oauth_states SET created_at = ?").run(new Date(Date.now() - 11 * 60000).toISOString());
  res = await m.callback.onRequestGet(ctx(e, `/api/auth/callback?code=x&state=${third.state}`, { cookie: third.stateCookie }));
  assert.equal(res.headers.get("Location"), "/portfolio.html?signin=failed#holdings");

  // Google says no, or can't be reached.
  const fourth = await begin(m, e);
  tokenAnswer = { status: 400, body: { error: "invalid_grant", error_description: "Bad code " + CLIENT_SECRET } };
  res = await m.callback.onRequestGet(ctx(e, `/api/auth/callback?code=x&state=${fourth.state}`, { cookie: fourth.stateCookie }));
  assert.equal(res.headers.get("Location"), "/portfolio.html?signin=failed#holdings");
  assert.equal(await res.text(), "");

  // The person pressed Cancel on Google's page.
  res = await m.callback.onRequestGet(ctx(e, "/api/auth/callback?error=access_denied"));
  assert.equal(res.headers.get("Location"), "/portfolio.html?signin=cancelled#holdings");
});

test("an expired session counts as signed out and is cleared away", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await signIn(m, e);
  e.DB.raw.prepare("UPDATE sessions SET expires_at = ?").run(new Date(Date.now() - 1000).toISOString());
  const me = await (await m.account.onRequestGet(ctx(e, "/api/account", { cookie }))).json();
  assert.deepEqual(me, { available: true, signedIn: false });
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM sessions").get().n, 0);
});

const DOC = {
  v: 1,
  holdings: [{ t: "NVDA", sh: 10, paid: 1200, bought: "2023-05", sector: null, usd: null }],
  trades: [{ id: "a1", t: "NVDA", side: "buy", d: "2023-05-15", sh: 10, amt: 1200 }],
};

function put(e, cookie, body, extra = {}) {
  return ctx(e, "/api/portfolio", { method: "PUT", cookie, origin: ORIGIN, type: "application/json", body: JSON.stringify(body), ...extra });
}

test("the saved portfolio round-trips, and a second device can't silently overwrite the first", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await signIn(m, e);

  let res = await m.portfolio.onRequestGet(ctx(e, "/api/portfolio", { cookie }));
  assert.equal(res.status, 200);
  assert.match(res.headers.get("Cache-Control"), /no-store/);
  assert.deepEqual(await res.json(), { doc: null, rev: 0 });

  res = await m.portfolio.onRequestPut(put(e, cookie, { doc: DOC, rev: 0 }));
  assert.equal(res.status, 200);
  assert.deepEqual(await res.json(), { rev: 1, dropped: 0 });
  assert.deepEqual(await (await m.portfolio.onRequestGet(ctx(e, "/api/portfolio", { cookie }))).json(), { doc: DOC, rev: 1 });

  // Phone saves at rev 1, then the laptop (which also saw rev 1) tries to.
  const phone = { ...DOC, holdings: [...DOC.holdings, { t: "AAPL", sh: 5, paid: null, bought: null, sector: null, usd: null }] };
  assert.equal((await m.portfolio.onRequestPut(put(e, cookie, { doc: phone, rev: 1 }))).status, 200);
  res = await m.portfolio.onRequestPut(put(e, cookie, { doc: DOC, rev: 1 }));
  assert.equal(res.status, 409);
  const conflict = await res.json();
  assert.equal(conflict.rev, 2);
  assert.deepEqual(conflict.doc.holdings.map((h) => h.t), ["NVDA", "AAPL"]);

  // A second "first save" is a conflict too, not a second row.
  res = await m.portfolio.onRequestPut(put(e, cookie, { doc: DOC, rev: 0 }));
  assert.equal(res.status, 409);
});

test("rows that fail the checks are dropped and counted, never stored", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await signIn(m, e);
  const messy = {
    holdings: [
      DOC.holdings[0],
      { t: "<script>", sh: 1 },
      { t: "AAPL", sh: -3 },
      { t: "NVDA", sh: 2 },                         // second NVDA
      { t: "MSFT", sh: 4, extra: "dropped field", sector: "Technology" },
    ],
    trades: [
      DOC.trades[0],
      { id: "b2", t: "AAPL", side: "short", d: "2024-01-02", sh: 1, amt: 100 },
      { id: "b3", t: "AAPL", side: "buy", d: "2024-02-30", sh: 1, amt: 100 },
      { id: "b4", t: "AAPL", side: "buy", d: "2999-01-01", sh: 1, amt: 100 },
      { id: "a1", t: "AAPL", side: "buy", d: "2024-01-02", sh: 1, amt: 100 },   // same id twice
    ],
  };
  const res = await m.portfolio.onRequestPut(put(e, cookie, { doc: messy, rev: 0 }));
  assert.deepEqual(await res.json(), { rev: 1, dropped: 7 });   // 3 holdings, 4 trades
  const saved = (await (await m.portfolio.onRequestGet(ctx(e, "/api/portfolio", { cookie }))).json()).doc;
  assert.deepEqual(saved.holdings.map((h) => h.t), ["NVDA", "MSFT"]);
  assert.deepEqual(saved.holdings[1], { t: "MSFT", sh: 4, paid: null, bought: null, sector: "Technology", usd: null });
  assert.deepEqual(saved.trades.map((t) => t.id), ["a1"]);
});

test("writes need this site's Origin, JSON, a session and a sane size", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await signIn(m, e);
  const body = JSON.stringify({ doc: DOC, rev: 0 });
  const cases = [
    [{ origin: null }, 403],
    [{ origin: "https://evil.example" }, 403],
    [{ site: "cross-site" }, 403],
    [{ type: "text/plain" }, 415],
    [{ cookie: "" }, 401],
    [{ cookie: "__Host-sp_session=made-up-token" }, 401],
  ];
  for (const [change, status] of cases) {
    const c = ctx(e, "/api/portfolio", { method: "PUT", cookie, origin: ORIGIN, type: "application/json", body, ...change });
    assert.equal((await m.portfolio.onRequestPut(c)).status, status, JSON.stringify(change));
  }
  for (const [change, status] of [[{ origin: "https://friend.example", site: "same-site" }, 403], [{ site: "same-site" }, 403], [{ site: "same-origin" }, 200]]) {
    const e2 = env({ ALLOWED_ORIGINS: "https://friend.example" });
    const who = await signIn(m, e2);
    const c = ctx(e2, "/api/portfolio", { method: "PUT", cookie: who.cookie, origin: ORIGIN, type: "application/json", body, ...change });
    assert.equal((await m.portfolio.onRequestPut(c)).status, status, "only this exact site may write: " + JSON.stringify(change));
  }
  const huge = JSON.stringify({ doc: { holdings: [], trades: [], pad: "x".repeat(500 * 1024) }, rev: 0 });
  assert.equal((await m.portfolio.onRequestPut(ctx(e, "/api/portfolio", { method: "PUT", cookie, origin: ORIGIN, type: "application/json", body: huge }))).status, 413);
  assert.equal((await m.portfolio.onRequestPut(ctx(e, "/api/portfolio", { method: "PUT", cookie, origin: ORIGIN, type: "application/json", body: "{" }))).status, 400);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM portfolios").get().n, 0);
  assert.equal((await m.portfolio.onRequest(ctx(e, "/api/portfolio", { method: "POST", cookie, origin: ORIGIN }))).status, 405);
});

test("one person never sees another's portfolio", async () => {
  const m = await load();
  const e = env();
  const pat = await signIn(m, e);
  await m.portfolio.onRequestPut(put(e, pat.cookie, { doc: DOC, rev: 0 }));
  const sam = await signIn(m, e, { sub: "999", email: "sam@example.com" });
  assert.deepEqual(await (await m.portfolio.onRequestGet(ctx(e, "/api/portfolio", { cookie: sam.cookie }))).json(), { doc: null, rev: 0 });
});

test("signing out ends this browser's session only; deleting the account removes everything", async () => {
  const m = await load();
  const e = env();
  const laptop = await signIn(m, e);
  const phone = await signIn(m, e);
  await m.portfolio.onRequestPut(put(e, laptop.cookie, { doc: DOC, rev: 0 }));

  assert.equal((await m.logout.onRequestPost(ctx(e, "/api/auth/logout", { method: "POST", cookie: laptop.cookie }))).status, 403, "needs Origin");
  let res = await m.logout.onRequestPost(ctx(e, "/api/auth/logout", { method: "POST", cookie: laptop.cookie, origin: ORIGIN }));
  assert.equal(res.status, 200);
  assert.ok(cookiesOf(res).some((c) => c.startsWith("__Host-sp_session=;") && c.includes("Max-Age=0")));
  assert.equal((await (await m.account.onRequestGet(ctx(e, "/api/account", { cookie: laptop.cookie }))).json()).signedIn, false);
  assert.equal((await (await m.account.onRequestGet(ctx(e, "/api/account", { cookie: phone.cookie }))).json()).signedIn, true);

  assert.equal((await m.account.onRequestDelete(ctx(e, "/api/account", { method: "DELETE", cookie: phone.cookie, origin: "https://evil.example" }))).status, 403);
  res = await m.account.onRequestDelete(ctx(e, "/api/account", { method: "DELETE", cookie: phone.cookie, origin: ORIGIN }));
  assert.equal(res.status, 200);
  for (const table of ["users", "sessions", "portfolios"]) {
    assert.equal(e.DB.raw.prepare(`SELECT COUNT(*) AS n FROM ${table}`).get().n, 0, table);
  }
});

test("the document checks match the page's own: tickers, days and limits", async () => {
  const { doc } = await load();
  const now = Date.UTC(2026, 11, 11);
  assert.equal(doc.realDay("2024-02-29", now), true);
  assert.equal(doc.realDay("2023-02-29", now), false);
  assert.equal(doc.realDay("2026-12-12", now), true, "tomorrow, for time zones ahead of UTC");
  assert.equal(doc.realDay("2026-12-13", now), false);
  const many = { holdings: Array.from({ length: 250 }, (_, i) => ({ t: "A" + String.fromCharCode(65 + (i % 26)) + String.fromCharCode(65 + Math.floor(i / 26)), sh: 1 })) };
  const out = doc.cleanDoc(many, now);
  assert.equal(out.doc.holdings.length, 200);
  assert.equal(out.dropped, 50);
  assert.deepEqual(doc.cleanDoc(null, now), { doc: { v: 1, holdings: [], trades: [] }, dropped: 0 });
  assert.equal(doc.cleanHolding({ t: "BRK-B", usd: 500 }).usd, 500);
});

// ---- Hardening: each test below is one way someone could try to get in, or one way it could break.

test("a token Google didn't sign is refused: wrong key, edited after signing, no algorithm, or a made-up key", async () => {
  const m = await load();
  const attempts = {
    "signed by someone else's key": (nonce) => idToken(goodClaims(nonce), { key: strangerKey.privateKey }),
    "edited after signing": async (nonce) => {
      const [h, , sig] = (await idToken(goodClaims(nonce))).split(".");
      return `${h}.${b64url(JSON.stringify(goodClaims(nonce, { sub: "999999" })))}.${sig}`;
    },
    "alg none": async (nonce) => `${b64url('{"alg":"none","kid":"test-key-1"}')}.${b64url(JSON.stringify(goodClaims(nonce)))}.`,
    "alg HS256 with the public key": async (nonce) => {
      const signed = `${b64url('{"alg":"HS256","kid":"test-key-1"}')}.${b64url(JSON.stringify(goodClaims(nonce)))}`;
      const key = await webcrypto.subtle.importKey("raw", new TextEncoder().encode(JSON.stringify(googleJwk)), { name: "HMAC", hash: "SHA-256" }, false, ["sign"]);
      return `${signed}.${Buffer.from(await webcrypto.subtle.sign("HMAC", key, new TextEncoder().encode(signed))).toString("base64url")}`;
    },
    "a key ID Google doesn't have": (nonce) => idToken(goodClaims(nonce), { header: { alg: "RS256", kid: "made-up" }, key: strangerKey.privateKey }),
    "its own key inside the token": async (nonce) => {
      const jwk = await webcrypto.subtle.exportKey("jwk", strangerKey.publicKey);
      return idToken(goodClaims(nonce), { header: { alg: "RS256", kid: KID, jwk }, key: strangerKey.privateKey });
    },
    "not a token at all": async () => "not.a.token",
  };
  for (const [name, tokenFor] of Object.entries(attempts)) {
    const e = env();
    const { res, cookie } = await signIn(m, e, {}, { tokenFor });
    assert.equal(res.headers.get("Location"), "/portfolio.html?signin=failed#holdings", name);
    assert.equal(cookie, "", name);
    assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM users").get().n, 0, name);
  }
  // A made-up key ID makes us ask Google for its keys again, but not more than once a minute.
  const certs = calls.filter((c) => c.url.includes("/oauth2/v3/certs")).length;
  assert.ok(certs <= 2, `Google's keys were fetched ${certs} times`);
});

test("if Google's keys can't be fetched, nobody is signed in", async () => {
  const m = await load();
  const e = env();
  certsAnswer = { status: 500, body: {} };
  const { res, cookie } = await signIn(m, e);
  assert.equal(res.headers.get("Location"), "/portfolio.html?signin=failed#holdings");
  assert.equal(cookie, "");
});

test("the email is kept only when Google says it's verified", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await signIn(m, e, { email_verified: false, email: "someone-elses@example.com" });
  const me = await (await m.account.onRequestGet(ctx(e, "/api/account", { cookie }))).json();
  assert.equal(me.signedIn, true);
  assert.equal(me.email, "");
});

test("signing in ends the session the browser already had, even one someone planted", async () => {
  const m = await load();
  const e = env();
  const sam = await signIn(m, e, { sub: "555", email: "sam@example.com" });
  // Pat signs in on a browser that still carries Sam's cookie (or one an attacker set).
  const pat = await signIn(m, e, {}, { cookie: sam.cookie });
  assert.notEqual(pat.token, sam.token, "a fresh token every time");
  assert.equal((await (await m.account.onRequestGet(ctx(e, "/api/account", { cookie: sam.cookie }))).json()).signedIn, false);
  const me = await (await m.account.onRequestGet(ctx(e, "/api/account", { cookie: pat.cookie }))).json();
  assert.equal(me.email, "pat@example.com");
});

test("one person keeps at most 10 sessions, oldest dropped first", async () => {
  const m = await load();
  const e = env();
  const first = await signIn(m, e);
  for (let i = 0; i < 11; i += 1) await signIn(m, e);
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM sessions").get().n, 10);
  assert.equal((await (await m.account.onRequestGet(ctx(e, "/api/account", { cookie: first.cookie }))).json()).signedIn, false);
});

test("a cookie that isn't the shape of ours never reaches the database", async () => {
  const m = await load();
  const e = env();
  let asked = 0;
  const real = e.DB.prepare.bind(e.DB);
  e.DB.prepare = (sql) => { asked += 1; return real(sql); };
  for (const value of ["x", "' OR 1=1 --", "a".repeat(44), "a".repeat(42) + "!", "a".repeat(5000)]) {
    const me = await (await m.account.onRequestGet(ctx(e, "/api/account", { cookie: `__Host-sp_session=${value}` }))).json();
    assert.deepEqual(me, { available: true, signedIn: false });
  }
  assert.equal(asked, 0);
});

test("the same new person finishing sign-in twice at once makes one account, not an error", async () => {
  const m = await load();
  const e = env();
  const a = await begin(m, e);
  const b = await begin(m, e);
  const answers = { a: await idToken(goodClaims(a.to.searchParams.get("nonce"))), b: await idToken(goodClaims(b.to.searchParams.get("nonce"))) };
  globalThis.fetch = (prev => async (url, options) => {
    if (String(url).startsWith("https://oauth2.googleapis.com/token")) {
      const code = new URLSearchParams(options.body).get("code");
      return new Response(JSON.stringify({ id_token: answers[code] }), { status: 200, headers: { "Content-Type": "application/json" } });
    }
    return prev(url, options);
  })(globalThis.fetch);
  const results = await Promise.all([["a", a], ["b", b]].map(([code, one]) => m.callback.onRequestGet(
    ctx(e, `/api/auth/callback?code=${code}&state=${one.state}`, { cookie: one.stateCookie }))));
  for (const res of results) assert.equal(res.headers.get("Location"), "/portfolio.html?signin=ok#holdings");
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM users").get().n, 1);
});

test("nobody can read or change another person's portfolio, whatever ids they send", async () => {
  const m = await load();
  const e = env();
  const pat = await signIn(m, e);
  await m.portfolio.onRequestPut(put(e, pat.cookie, { doc: DOC, rev: 0 }));
  const patId = e.DB.raw.prepare("SELECT id FROM users").get().id;
  const sam = await signIn(m, e, { sub: "777", email: "sam@example.com" });

  // Sam asks with Pat's id in the address, and saves with Pat's id and revision in the body.
  let res = await m.portfolio.onRequestGet(ctx(e, `/api/portfolio?user_id=${patId}&id=${patId}`, { cookie: sam.cookie }));
  assert.deepEqual(await res.json(), { doc: null, rev: 0 });
  res = await m.portfolio.onRequestPut(put(e, sam.cookie, { doc: { ...DOC, holdings: [] }, rev: 1, user_id: patId, userId: patId }));
  assert.equal(res.status, 409, "Sam has nothing saved at revision 1, so nothing is written");
  assert.deepEqual(await (await m.portfolio.onRequestGet(ctx(e, "/api/portfolio", { cookie: pat.cookie }))).json(), { doc: DOC, rev: 1 });

  // Sam deleting their account leaves Pat's alone.
  await m.account.onRequestDelete(ctx(e, "/api/account", { method: "DELETE", cookie: sam.cookie, origin: ORIGIN }));
  assert.deepEqual(await (await m.portfolio.onRequestGet(ctx(e, "/api/portfolio", { cookie: pat.cookie }))).json(), { doc: DOC, rev: 1 });
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM users").get().n, 1);
});

test("an upload bigger than the limit is refused while it's read, even if it lies about its size", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await signIn(m, e);
  const big = JSON.stringify({ doc: { holdings: [], trades: [], pad: "x".repeat(500 * 1024) }, rev: 0 });
  const lying = ctx(e, "/api/portfolio", { method: "PUT", cookie, origin: ORIGIN, type: "application/json", body: big });
  Object.defineProperty(lying.request, "headers", { value: new Headers([...lying.request.headers, ["Content-Length", "10"]]) });
  assert.equal((await m.portfolio.onRequestPut(lying)).status, 413);
  const says = ctx(e, "/api/portfolio", { method: "PUT", cookie, origin: ORIGIN, type: "application/json", body: "{}" });
  Object.defineProperty(says.request, "headers", { value: new Headers([...says.request.headers, ["Content-Length", "99999999"]]) });
  assert.equal((await m.portfolio.onRequestPut(says)).status, 413);
  for (const odd of ['{"doc":[],"rev":0}', '{"doc":{},"rev":1.5}', '{"doc":{},"rev":-1}', "[]", "null", '"text"']) {
    const c = ctx(e, "/api/portfolio", { method: "PUT", cookie, origin: ORIGIN, type: "application/json", body: odd });
    assert.equal((await m.portfolio.onRequestPut(c)).status, 400, odd);
  }
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM portfolios").get().n, 0);
});

test("a database error gives a plain answer that says nothing about why", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await signIn(m, e);
  e.DB.prepare = () => { throw new Error("D1_ERROR: secret table detail"); };
  for (const res of [
    await m.account.onRequestGet(ctx(e, "/api/account", { cookie })),
    await m.portfolio.onRequestGet(ctx(e, "/api/portfolio", { cookie })),
    await m.portfolio.onRequestPut(put(e, cookie, { doc: DOC, rev: 0 })),
    await m.account.onRequestDelete(ctx(e, "/api/account", { method: "DELETE", cookie, origin: ORIGIN })),
  ]) {
    assert.equal(res.status, 500);
    assert.ok(!(await res.text()).includes("D1_ERROR"));
  }
  const start = await m.start.onRequestGet(ctx(e, "/api/auth/google"));
  assert.equal(start.headers.get("Location"), "/portfolio.html?signin=failed#holdings");
});

test("signing out ends the session in the database even if it had already expired", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await signIn(m, e);
  e.DB.raw.prepare("UPDATE sessions SET expires_at = ?").run(new Date(Date.now() - 1000).toISOString());
  await m.logout.onRequestPost(ctx(e, "/api/auth/logout", { method: "POST", cookie, origin: ORIGIN }));
  assert.equal(e.DB.raw.prepare("SELECT COUNT(*) AS n FROM sessions").get().n, 0);
});

test("too many requests from one address are turned away before the database is asked", async () => {
  const m = await load();
  const e = env();
  const { cookie } = await signIn(m, e);
  let last;
  for (let i = 0; i < 61; i += 1) last = await m.account.onRequestGet(ctx(e, "/api/account", { cookie }));
  assert.equal(last.status, 429);
  for (let i = 0; i < 21; i += 1) last = await m.callback.onRequestGet(ctx(e, "/api/auth/callback?code=x&state=y"));
  assert.equal(last.headers.get("Location"), "/portfolio.html?signin=failed#holdings");
});
