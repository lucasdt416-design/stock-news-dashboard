// Run with: node --test tests/node/portfolio_trades.test.mjs
// Real returns from logged trades, against numbers worked out by hand (the working is in the comments).
import assert from "node:assert/strict";
import { test } from "node:test";

import { loadPageScript } from "./helpers.mjs";

const T = loadPageScript("portfolio_trades_logic.js", "PortfolioTrades");
const I = loadPageScript("portfolio_input.js", "PortfolioInput");
const near = (actual, expected, label, tol = 1e-6) => assert.ok(Math.abs(actual - expected) < tol, `${label || ""} ${actual} vs ${expected}`);
const TODAY = "2026-12-11";

const trade = (id, t, side, d, sh, amt) => ({ id, t, side, d, sh, amt });
// Buy 10 for $1,000, buy 10 more for $1,400, sell 5 for $900.
const TRADES = [
  trade("a", "NVDA", "buy", "2023-01-10", 10, 1000),
  trade("b", "NVDA", "buy", "2023-06-10", 10, 1400),
  trade("c", "NVDA", "sell", "2024-01-10", 5, 900),
];
const SPY = { months: [["2022-12", 100], ["2023-05", 110], ["2023-12", 120], ["2026-11", 140]], price: { value: 150, date: "2026-12-10" } };

test("average cost: a sale's gain is over the average cost of the shares held at the time", () => {
  const [p] = T.positions(TRADES);
  // Average cost 2,400 / 20 = 120 a share. Selling 5 costs 600 of it: 900 - 600 = 300 made.
  near(p.realized, 300);
  assert.equal(p.shares, 15);
  near(p.cost, 1800);   // 2,400 - 600
  near(p.putIn, 2400);
  near(p.takenOut, 900);
  assert.equal(p.oversold, 0);
});

test("what was made: what's held now plus what came out, less what went in", () => {
  const out = T.summarize(TRADES, { NVDA: { value: 150, date: "2026-12-10" } }, SPY, TODAY);
  // Worth 15 x 150 = 2,250. Gain 2,250 + 900 - 2,400 = 750, which is 750 / 2,400 = 31.25%.
  near(out.worth, 2250);
  near(out.gain, 750);
  near(out.pct, 0.3125);
  near(out.rows[0].unrealized, 450);   // 2,250 - 1,800
  assert.equal(out.first, "2023-01-10");
  assert.equal(out.endDay, "2026-12-10");
  assert.ok(out.rate > 0 && out.rate < 0.31, String(out.rate));
});

test("the same money in the S&P 500 is bought at the month-end close before each trade", () => {
  const out = T.summarize(TRADES, { NVDA: { value: 150, date: "2026-12-10" } }, SPY, TODAY);
  // Jan 10 buy at the Dec close 100: 10 units. Jun 10 buy at the May close 110: 1,400 / 110.
  // Jan 10 sale at the Dec close 120: 900 / 120 = 7.5 units out.
  const units = 10 + 1400 / 110 - 7.5;
  near(out.spy.worth, units * 150);
  near(out.spy.gain, units * 150 + 900 - 2400);
  assert.ok(out.spy.rate > 0);
});

test("money-weighted yearly rate: $1,000 that became $1,210 over two years is about 10% a year", () => {
  // 2020-01-01 to 2022-01-01 is 731 days, 2.0014 years: rate = 1.21^(365.25 / 731) - 1.
  const rate = T.yearlyRate([{ day: "2020-01-01", amount: -1000 }, { day: "2022-01-01", amount: 1210 }], "2022-01-01");
  near(rate, Math.pow(1.21, 365.25 / 731) - 1, "rate", 1e-9);
  // Two equal buys a year apart, worth exactly what went in: 0%.
  near(T.yearlyRate([{ day: "2020-01-01", amount: -100 }, { day: "2021-01-01", amount: -100 }, { day: "2022-01-01", amount: 200 }], "2022-01-01"), 0, "flat", 1e-9);
  assert.equal(T.yearlyRate([{ day: "2020-01-01", amount: -100 }], "2022-01-01"), null);
});

test("no yearly rate until the first trade is a year old, and no sums while a price is missing", () => {
  const young = [trade("a", "AAPL", "buy", "2026-09-01", 2, 400)];
  const out = T.summarize(young, { AAPL: { value: 220, date: "2026-12-10" } }, SPY, TODAY);
  near(out.gain, 40);
  assert.equal(out.rate, null);
  assert.equal(out.spy.rate, null);

  const missing = T.summarize(TRADES.concat([trade("d", "ZZZZ", "buy", "2024-02-01", 1, 50)]), { NVDA: { value: 150, date: "2026-12-10" } }, SPY, TODAY);
  assert.deepEqual(missing.missing, ["ZZZZ"]);
  assert.equal(missing.gain, null);
  assert.equal(missing.spy.error, "missing");

  // Fully sold: needs no price at all.
  const closed = T.summarize([trade("a", "AAPL", "buy", "2024-01-02", 2, 400), trade("b", "AAPL", "sell", "2025-01-02", 2, 500)], {}, SPY, TODAY);
  near(closed.gain, 100);
  assert.deepEqual(closed.missing, []);
});

test("selling more than was bought is flagged, and the extra isn't counted as profit", () => {
  const out = T.positions([trade("a", "AMD", "buy", "2024-01-02", 2, 200), trade("b", "AMD", "sell", "2024-02-02", 4, 600)]);
  // Only 2 of the 4 sold had a known cost: 600 x 2/4 = 300 against a cost of 200.
  near(out[0].realized, 100);
  assert.equal(out[0].oversold, 1);
  assert.equal(out[0].shares, 0);
});

test("taking out more than the S&P 500 money would be worth stops the comparison rather than going negative", () => {
  const trades = [trade("a", "NVDA", "buy", "2023-01-10", 1, 100), trade("b", "NVDA", "sell", "2024-01-10", 1, 500)];
  assert.equal(T.sameInSpy(trades, SPY, "2026-12-10").error, "outgrew");
  assert.equal(T.sameInSpy([trade("a", "X", "buy", "1990-01-02", 1, 1)], SPY, "2026-12-10").error, "tooEarly");
});

test("the trades say what's held now, ready to become the holdings list", () => {
  const out = T.holdingsFromTrades(TRADES.concat([
    trade("d", "AAPL", "buy", "2022-03-01", 3, 300), trade("e", "AAPL", "sell", "2022-04-01", 3, 330),
    trade("f", "AAPL", "buy", "2025-02-14", 1, 240),
  ]));
  assert.deepEqual(out, [
    // Sold out in April 2022, so today's AAPL dates from the 2025 buy.
    { t: "AAPL", sh: 1, paid: 240, bought: "2025-02", sector: null, usd: null },
    { t: "NVDA", sh: 15, paid: 1800, bought: "2023-01", sector: null, usd: null },
  ]);
  assert.deepEqual(T.differences(TRADES, [{ t: "NVDA", sh: 12 }, { t: "MSFT", sh: 3 }]), [
    { t: "MSFT", trades: 0, holdings: 3 }, { t: "NVDA", trades: 15, holdings: 12 },
  ]);
  assert.deepEqual(T.differences(TRADES, [{ t: "NVDA", sh: 15 }]), []);
});

test("stored trades are checked on the way in: bad ones are dropped and counted", () => {
  const stored = JSON.stringify({ v: 1, trades: [
    TRADES[2], TRADES[0],
    { id: "x", t: "nvda", side: "buy", d: "2024-01-01", sh: 1, amt: 1 },
    { id: "y", t: "NVDA", side: "buy", d: "2024-13-01", sh: 1, amt: 1 },
    { id: "z", t: "NVDA", side: "buy", d: "2027-01-01", sh: 1, amt: 1 },
    { id: "a", t: "NVDA", side: "buy", d: "2024-01-01", sh: 1, amt: 1 },
    { id: "w", t: "NVDA", side: "sell", d: "2024-01-01", sh: 0, amt: 1 },
  ] });
  const out = T.readStored(stored, TODAY);
  assert.deepEqual(out.trades.map((t) => t.id), ["a", "c"], "sorted oldest first");
  assert.equal(out.dropped, 5);
  assert.deepEqual(T.readStored("not json", TODAY), { trades: [], dropped: 0 });
  assert.equal(T.realDay("2026-12-12", TODAY), true);
  assert.equal(T.realDay("2026-12-13", TODAY), false);
});

test("a Robinhood activity file: buys and sells read, dividends left out", () => {
  const csv = [
    '"Activity Date","Process Date","Settle Date","Instrument","Description","Trans Code","Quantity","Price","Amount"',
    '"5/15/2023","5/15/2023","5/17/2023","NVDA","NVIDIA","Buy","10","$120.00","($1,200.00)"',
    '"6/1/2023","6/1/2023","6/1/2023","NVDA","Cash Div","CDIV","","","$1.60"',
    '"7/3/2023","7/3/2023","7/5/2023","NVDA","NVIDIA","Sell","4","$150.00","$600.00"',
    '"7/4/2023","7/4/2023","7/6/2023","","Card","ACH","","","$100.00"',
    '"7/5/2023","7/5/2023","7/7/2023","AAPL","Apple","Buy","2","$190.00",""',
    '"","","","","","","","",""',
  ].join("\n");
  const out = T.fromTable(I.parseCsv(csv, ","), I.normalizeTicker, TODAY);
  assert.equal(out.error, undefined);
  assert.deepEqual(out.trades.map(({ t, side, d, sh, amt }) => [t, side, d, sh, amt]), [
    ["NVDA", "buy", "2023-05-15", 10, 1200],
    ["NVDA", "sell", "2023-07-03", 4, 600],
    ["AAPL", "buy", "2023-07-05", 2, 380],   // no amount: 2 x 190
  ]);
  assert.equal(out.skipped, 2);
  assert.ok(out.trades.every((t) => /^[A-Za-z0-9_-]{12}$/.test(t.id)));
});

test("a Fidelity history file: long action words and a separate Type column", () => {
  const csv = [
    "Brokerage",
    "",
    "Run Date,Action,Symbol,Description,Type,Quantity,Price ($),Commission ($),Fees ($),Amount ($)",
    "05/15/2023,YOU BOUGHT NVIDIA CORPORATION (NVDA) (Cash),NVDA,NVIDIA CORPORATION,Cash,10,120,,,-1200.00",
    "06/30/2023,DIVIDEND RECEIVED NVIDIA CORPORATION (NVDA) (Cash),NVDA,NVIDIA CORPORATION,Cash,,,,,1.60",
    "07/03/2023,YOU SOLD NVIDIA CORPORATION (NVDA) (Cash),NVDA,NVIDIA CORPORATION,Cash,-4,150,,0.02,599.98",
    "13/07/2023,YOU BOUGHT APPLE INC (AAPL) (Cash),AAPL,APPLE INC,Cash,1,190,,,-190",
    "07/14/2023,YOU BOUGHT SOMETHING,,MYSTERY,Cash,1,10,,,-10",
  ].join("\n");
  const out = T.fromTable(I.parseCsv(csv, ","), I.normalizeTicker, TODAY);
  assert.deepEqual(out.trades.map(({ t, side, d, sh, amt }) => [t, side, d, sh, amt]), [
    ["NVDA", "buy", "2023-05-15", 10, 1200],
    ["NVDA", "sell", "2023-07-03", 4, 599.98],
    ["AAPL", "buy", "2023-07-13", 1, 190],   // 13/07 can only be the 13th of July
  ]);
  assert.equal(out.skipped, 1);
  assert.deepEqual(out.unread.map((u) => u.reason), ["no ticker"]);
  assert.match(T.fromTable(I.parseCsv("Symbol,Quantity\nNVDA,3", ","), I.normalizeTicker, TODAY).error, /date/);
});

test("gains by year use average cost, year by year, the way an adjusted cost base does", () => {
  const T = loadPageScript("portfolio_trades_logic.js", "PortfolioTrades");
  const trades = [
    { id: "1", t: "AAA", side: "buy", d: "2023-01-10", sh: 10, amt: 1000 },   // 10 at $100
    { id: "2", t: "AAA", side: "buy", d: "2023-06-01", sh: 10, amt: 2000 },   // 20 shares, $3,000, average $150
    { id: "3", t: "AAA", side: "sell", d: "2023-09-01", sh: 4, amt: 800 },    // cost 4 x 150 = 600, gain 200
    { id: "4", t: "AAA", side: "sell", d: "2024-03-01", sh: 6, amt: 600 },    // 16 left at $2,400; cost 900, loss 300
    { id: "5", t: "BBB", side: "buy", d: "2024-01-05", sh: 5, amt: 500 },
    { id: "6", t: "BBB", side: "sell", d: "2024-02-05", sh: 8, amt: 1600 },   // only 5 held: proceeds 1000, cost 500
  ];
  const years = T.gainsByYear(trades);
  assert.deepEqual(years.map((y) => y.year), [2024, 2023]);
  assert.deepEqual([years[1].proceeds, years[1].cost, years[1].gain], [800, 600, 200]);
  assert.deepEqual([years[0].proceeds, years[0].cost, years[0].gain], [1600, 1400, 200]);
  const bbb = years[0].sales.find((s) => s.t === "BBB");
  assert.deepEqual(bbb, { t: "BBB", d: "2024-02-05", sh: 5, proceeds: 1000, cost: 500, gain: 500, partial: true });
  assert.equal(years[0].sales.find((s) => s.t === "AAA").gain, -300);
  assert.deepEqual(T.gainsByYear([{ id: "x", t: "AAA", side: "buy", d: "2024-01-01", sh: 1, amt: 1 }]), []);
});

test("the gains CSV can't smuggle a spreadsheet formula", () => {
  const T = loadPageScript("portfolio_trades_logic.js", "PortfolioTrades");
  const year = { year: 2024, proceeds: 10, cost: 5, gain: 5, sales: [
    { t: "=HYPERLINK(\"x\")", d: "2024-01-02", sh: 1, proceeds: 10, cost: 5, gain: 5, partial: false },
  ] };
  const csv = T.gainsCsv(year);
  const lines = csv.trim().split("\r\n");
  assert.equal(lines[0], "Date sold,Ticker,Shares,Proceeds,Average cost of shares sold,Gain or loss,Note");
  assert.equal(lines[1], '2024-01-02,"\'=HYPERLINK(""x"")",1,10.00,5.00,5.00,');
  assert.equal(lines[2], "Total,,,10.00,5.00,5.00,");
  const loss = T.gainsCsv({ year: 2024, proceeds: 1, cost: 4, gain: -3, sales: [
    { t: "AAA", d: "2024-01-02", sh: 1, proceeds: 1, cost: 4, gain: -3, partial: false }] });
  assert.ok(loss.includes(",1.00,4.00,-3.00,"), "a loss stays a number");
  assert.ok(T.gainsCsv({ year: 2024, proceeds: 0, cost: 0, gain: 0, sales: [
    { t: "-2+3", d: "2024-01-02", sh: 1, proceeds: 0, cost: 0, gain: 0, partial: false }] }).includes(",'-2+3,"));
});
