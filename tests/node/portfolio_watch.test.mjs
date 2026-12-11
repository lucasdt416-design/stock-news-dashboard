// Run with: node --test tests/node/portfolio_watch.test.mjs
// The earnings recap, the watchlist cards and the dividend forecast, against figures worked out
// by hand (the working is in the comments).
import assert from "node:assert/strict";
import { test } from "node:test";

import { loadPageScript } from "./helpers.mjs";

const W = loadPageScript("portfolio_watch_logic.js", "PortfolioWatch");
const M = loadPageScript("portfolio_math.js", "PortfolioMath");
const near = (actual, expected, label, tol = 1e-9) => assert.ok(Math.abs(actual - expected) < tol, `${label || ""} ${actual} vs ${expected}`);
const TODAY = "2026-12-11";

const report = (t, d, extra = {}) => Object.assign({ t, d, hr: "amc", q: 4, y: 2026, eps: 1.5, epsEst: 1.4, rev: 10.2e9, revEst: 10e9 }, extra);

test("a report is judged against its estimate, and a missing estimate gives no verdict", () => {
  const data = { results: [
    report("AAPL", "2026-12-09", { re: { d: "2026-12-10", m: -5, mk: 2 } }),
    report("MSFT", "2026-12-10", { eps: 2.0, epsEst: 2.004, rev: 9.95e9 }),   // within half a cent: matched; revenue −0.5%
    report("NVDA", "2026-12-08", { eps: -0.2, epsEst: -0.1, rev: null }),     // a bigger loss than expected: missed
    report("AMZN", "2026-12-07", { epsEst: null }),
    report("META", "2026-11-20"),                                             // too old
    report("GOOGL", "2026-12-09"),                                            // not held or watched
    report("AAPL", "2026-12-01"),                                             // an older report of the same company
  ] };
  const out = W.earnings(data, new Set(["AAPL", "MSFT", "NVDA", "AMZN", "META"]), TODAY);
  assert.deepEqual(out.map(e => e.t), ["MSFT", "AAPL", "NVDA", "AMZN"]);
  const [msft, aapl, nvda, amzn] = out;

  // (1.5 − 1.4) / 1.4 = 7.14% beat; revenue (10.2 − 10) / 10 = 2% beat.
  assert.equal(aapl.epsVerdict, "beat");
  near(aapl.epsBy, 0.1 / 1.4, "eps by");
  assert.equal(aapl.revVerdict, "beat");
  near(aapl.revBy, 0.02, "rev by");
  assert.equal(W.earningsWords(aapl), "Q4 2026 earnings of $1.50 a share beat the $1.40 expected by 7.1%. Revenue beat expectations by 2.0%.");
  assert.equal(W.reactionWords(aapl, d => `on ${d}`), "The stock fell 5% on 2026-12-10, while the S&P 500 rose 2%.");

  assert.equal(msft.epsVerdict, "matched");
  assert.equal(msft.revVerdict, "missed");
  assert.equal(W.earningsWords(msft), "Q4 2026 earnings of $2.00 a share matched the $2.00 expected. Revenue missed expectations by 0.5%.");
  // Reported after yesterday's close: today's trading hasn't happened yet.
  assert.equal(W.reactionWords(msft, d => d), "The stock hasn’t traded since the report yet.");

  // −0.2 against −0.1: 0.1 worse, which is 100% of the estimate's size.
  assert.equal(nvda.epsVerdict, "missed");
  near(nvda.epsBy, -1, "loss by");
  assert.equal(nvda.revVerdict, null);
  assert.equal(W.earningsWords(nvda), "Q4 2026 earnings of −$0.20 a share missed the −$0.10 expected by 100%.");

  assert.equal(amzn.epsVerdict, null);
  assert.equal(W.earningsWords(amzn), "Q4 2026 earnings of $1.50 a share. No estimate to compare with. Revenue beat expectations by 2.0%.");
  assert.equal(W.reactionWords(amzn, d => d), "");
});

test("bad entries in the file are skipped, not shown", () => {
  const data = { results: [null, { t: "AAPL" }, report("AAPL", "2026-12-20"), report("AAPL", "bad"), report("AAPL", "2026-12-09", { eps: "1.5" })] };
  assert.deepEqual(W.earnings(data, new Set(["AAPL"]), TODAY), []);
  assert.deepEqual(W.earnings(null, new Set(["AAPL"]), TODAY), []);
});

test("watchlist cards skip what's held, and put the busy ones first", () => {
  const data = {
    stories: [
      { t: "AMD", d: "2026-12-10", h: "Low score", s: 3, k: "news", u: "https://a" },
      { t: "AMD", d: "2026-12-09", h: "High score", s: 8, k: "filing", u: "https://b" },
      { t: "AMD", d: "2026-12-08", h: "Middle", s: 5, k: "news", u: "https://c" },
      { t: "AMD", d: "2026-11-30", h: "Too old", s: 9, k: "news" },
      { t: "AMD", d: "2026-12-12", h: "Future", s: 9, k: "news" },
    ],
    days: [
      { t: "AMD", d: "2026-12-04", m: 4.2, mk: 0.1, v: "own" },
      { t: "AMD", d: "2026-12-09", m: -6.1, mk: -0.2, v: "own", w: "AMD cuts outlook", wu: "https://d" },
    ],
    events: [
      { t: "INTC", d: "2026-12-30", k: "results", est: false },
      { t: "INTC", d: "2026-12-20", k: "dividend", est: false },
      { t: "AMD", d: "2026-12-01", k: "results" },
    ],
    results: [report("TSLA", "2026-12-08")],
  };
  const cards = W.watchCards(data, ["INTC", "AMD", "NVDA", "TSLA", "AMD"], new Set(["NVDA"]), TODAY);
  assert.deepEqual(cards.map(c => c.t), ["AMD", "TSLA", "INTC"]);
  const [amd, tsla, intc] = cards;
  assert.deepEqual(amd.stories.map(s => s.h), ["High score", "Middle"]);
  assert.equal(amd.move.d, "2026-12-09");
  assert.equal(amd.move.w, "AMD cuts outlook");
  assert.equal(amd.next, null);
  assert.equal(tsla.report.epsVerdict, "beat");
  assert.equal(intc.busy, 0);
  assert.equal(intc.next.d, "2026-12-20");
  assert.equal(intc.next.inDays, 9);
});

test("the dividend forecast moves each past payment a year on and groups it by month", () => {
  // KO paid 0.51 four times; 100 shares. MSFT paid 0.83 twice in the past year; 10 shares.
  // XYZ paid nothing; UNK's dividends aren't known.
  const items = [
    { t: "KO", sh: 100, from: "2026-12-10", dividends: [["2026-03-13", 0.51], ["2026-06-12", 0.51], ["2026-09-15", 0.51], ["2026-12-01", 0.51]] },
    { t: "MSFT", sh: 10, from: "2026-12-10", dividends: [["2026-02-19", 0.83], ["2026-08-20", 0.83]] },
    { t: "XYZ", sh: 5, from: "2026-12-10", dividends: [] },
    { t: "UNK", sh: 5, dividends: null },
    // Priced two days behind: its payment on 2025-12-11 still counts, landing on 2026-12-11.
    { t: "LAG", sh: 2, from: "2026-12-09", dividends: [["2025-12-11", 1.0]] },
  ];
  const f = M.dividendForecast(items, TODAY);
  // 4 × 51 + 2 × 8.30 + 2 = 204 + 16.6 + 2 = 222.6, the same as the past 12 months.
  near(f.total, 222.6, "total", 1e-9);
  const byMonth = Object.fromEntries(f.months.map(m => [m.month, m.amount]));
  near(byMonth["2026-12"], 2, "Dec 2026: LAG");
  near(byMonth["2027-02"], 8.3, "Feb: MSFT");
  near(byMonth["2027-03"], 51, "Mar: KO");
  near(byMonth["2027-12"], 51, "Dec 2027: KO's Dec 1");
  assert.equal(byMonth["2027-01"], 0);
  assert.equal(f.months[0].month, "2026-12");
  assert.equal(f.months[f.months.length - 1].month, "2027-12");
  assert.equal(f.busiest.month, "2027-03");   // the first of the 51-dollar months
  assert.deepEqual(f.none, ["XYZ"]);
  assert.deepEqual(f.unknown, ["UNK"]);
  assert.equal(M.dividendForecast([{ t: "UNK", sh: 1, dividends: null }], TODAY), null);
  assert.equal(M.dividendForecast(items, "not a day"), null);
});

test("a 29 February payment lands on 28 February the next year", () => {
  const f = M.dividendForecast([{ t: "LEAP", sh: 1, from: "2028-12-01", dividends: [["2028-02-29", 1]] }], "2028-12-01");
  // 2029-02-28 is after 2028-12-01 and within a year of it.
  assert.equal(f.months.find(m => m.amount > 0).parts[0].day, "2029-02-28");
});
