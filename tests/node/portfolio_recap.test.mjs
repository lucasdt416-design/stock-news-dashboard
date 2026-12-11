// Run with: node --test tests/node/portfolio_recap.test.mjs
// The morning recap's sums, against numbers worked out by hand (the working is in the comments).
import assert from "node:assert/strict";
import { test } from "node:test";

import { loadPageScript } from "./helpers.mjs";

const R = loadPageScript("portfolio_recap_logic.js", "PortfolioRecap");
const near = (actual, expected, label, tol = 1e-9) => assert.ok(Math.abs(actual - expected) < tol, `${label || ""} ${actual} vs ${expected}`);
const DAY = "2026-12-10"; // a Thursday
const info = (now, before, date = DAY) => ({ status: "ok", price: { value: now, date }, previous: before === null ? null : { value: before, date: "2026-12-09" } });

const ROWS = [
  { t: "AAA", sh: 10, info: info(110, 100) },   // +10%, +$100, worth $1,100
  { t: "BBB", sh: 5, info: info(190, 200) },    // −5%,  −$50,  worth $950
  { t: "CCC", sh: 2, info: info(50, 50) },      //  0%,    $0,  worth $100
  { t: "DDD", sh: 1, info: info(30, 20, "2026-12-01") }, // priced on an older day: not counted
  { t: "EEE", sh: null, info: info(10, 9) },    // only a dollar amount entered: not counted
  { t: "FFF", sh: 3, info: info(40, null) },    // no previous close: not counted
];
const MARKET = { spy: info(101, 100), qqq: info(99, 100) };

test("the day's move is worked out from shares and the two closes", () => {
  const r = R.build(ROWS, MARKET, null, "2026-12-11");
  assert.equal(r.date, DAY);
  assert.equal(r.counted, 3);
  assert.equal(r.stale, 1);
  assert.equal(r.unpriced, 2);
  // Worth 1100 + 950 + 100 = 2150 now; it moved +100 − 50 + 0 = +50, from 2100.
  near(r.value, 2150);
  near(r.change, 50);
  near(r.pct, 50 / 2100);
  near(r.spy.pct, 0.01);
  near(r.qqq.pct, -0.01);
  near(r.vsSpy, 50 / 2100 - 0.01);
  assert.deepEqual(r.up.map(m => m.t), ["AAA"]);
  assert.deepEqual(r.down.map(m => m.t), ["BBB"]);
  near(r.down[0].change, -50);
  assert.equal(R.headline(r), "Your stocks rose 2.4% on Thursday, 1.4 points better than the S&P 500.");
});

test("at most three up and three down, biggest first", () => {
  const rows = [3, 8, 1, 5, -2, -9, -4, -7].map((p, i) => ({ t: `T${i}`, sh: 1, info: info(100 + p, 100) }));
  const r = R.build(rows, {}, null, "2026-12-11");
  assert.deepEqual(r.up.map(m => m.t), ["T1", "T3", "T0"]);
  assert.deepEqual(r.down.map(m => m.t), ["T5", "T7", "T6"]);
  assert.equal(r.spy, null);
  assert.equal(r.vsSpy, null);
});

test("with no prices yet, the recap says so rather than showing a zero", () => {
  const r = R.build([{ t: "AAA", sh: 1, info: { status: "ok", price: { value: 10, date: DAY } } }], {}, null, "2026-12-11");
  assert.equal(r.counted, 0);
  assert.equal(r.pct, null);
  assert.match(R.headline(r), /haven’t updated/);
});

test("a fund priced on another day still shows, marked as another day, and isn't compared", () => {
  const r = R.build(ROWS, { spy: info(101, 100, "2026-12-09") }, null, "2026-12-11");
  assert.equal(r.spy.sameDay, false);
  assert.equal(r.vsSpy, null);
});

test("this week's events and the one story come from the briefing", () => {
  const brief = {
    coming: [
      { t: "AAA", d: "2026-12-11", k: "results", inDays: 0, est: false },
      { t: "BBB", d: "2026-12-15", k: "dividend", inDays: 4, est: true },
      { t: "CCC", d: "2026-12-30", k: "results", inDays: 19, est: false },
    ],
    first: [{ company: "AAA", why: "", story: { h: "AAA beats estimates", u: "https://example.com/a", d: "2026-12-10", x: "Revenue rose." } }],
  };
  const r = R.build(ROWS, MARKET, brief, "2026-12-11");
  assert.deepEqual(r.coming.map(e => e.t), ["AAA", "BBB"], "only the next seven days");
  assert.deepEqual(r.story, { t: "AAA", h: "AAA beats estimates", u: "https://example.com/a", d: "2026-12-10", why: "Revenue rose." });
});

test("the text to share has percentages and tickers, never dollar amounts", () => {
  const r = R.build(ROWS, MARKET, { coming: [{ t: "AAA", d: "2026-12-11", k: "results", inDays: 0 }], first: [] }, "2026-12-11");
  const text = R.asText(r);
  assert.match(text, /S&P 500 \(SPY\) \+1\.0%/);
  assert.match(text, /Nasdaq-100 \(QQQ\) −1\.0%/);
  assert.match(text, /Up: AAA \+10\.0%/);
  assert.match(text, /Down: BBB −5\.0%/);
  assert.match(text, /AAA earnings today/);
  assert.ok(!/\$|2150|2,150|1,100|950/.test(text), text);
});

test("signs read the way people write them", () => {
  assert.equal(R.signed(0.0123), "+1.2%");
  assert.equal(R.signed(-0.0123, 2), "−1.23%");
  assert.equal(R.signed(0.00001), "0.0%");
  assert.equal(R.signed(NaN), "");
});
