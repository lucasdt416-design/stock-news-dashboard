// Run with: node --test tests/node/quick.test.mjs
// Quick actions: matching what's typed, reading "compare", and the text Send to hands over.
import assert from "node:assert/strict";
import { test } from "node:test";

import { loadPageScript } from "./helpers.mjs";

const Q = loadPageScript("quick_logic.js", "QuickLogic");
const COMPANIES = [
  { symbol: "AMD", name: "Advanced Micro Devices, Inc." },
  { symbol: "NVDA", name: "NVIDIA Corporation" },
  { symbol: "JPM", name: "JPMorgan Chase & Co." },
  { symbol: "AAPL", name: "Apple Inc." },
  { symbol: "MA", name: "Mastercard Incorporated" },
  { symbol: "MAR", name: "Marriott International" },
  { symbol: "META", name: "Meta Platforms, Inc." },
];
const top = q => Q.rankCompanies(q, COMPANIES, 5).map(c => c.symbol);

test("a ticker typed exactly comes first, even when it starts other tickers", () => {
  assert.equal(top("ma")[0], "MA");
  assert.equal(top("MA")[0], "MA");
  assert.equal(top("$nvda")[0], "NVDA");
});

test("names match from the start of any word, and loosely when the letters are in order", () => {
  assert.equal(top("nvid")[0], "NVDA");
  assert.equal(top("apple")[0], "AAPL");
  assert.equal(top("chase")[0], "JPM");
  assert.equal(top("jpmc")[0], "JPM");
  assert.equal(top("platforms")[0], "META");
});

test("nothing matches nonsense, and an empty query matches nothing", () => {
  assert.deepEqual(top("zzzz"), []);
  assert.deepEqual(top(""), []);
});

test("commands match their label or another word for the same thing", () => {
  const cmds = [{ label: "Feed", words: ["news", "stories"] }, { label: "Economy", words: ["inflation", "fed"] }, { label: "Calendar", words: ["earnings"] }];
  assert.equal(Q.rankCommands("news", cmds)[0].label, "Feed");
  assert.equal(Q.rankCommands("earn", cmds)[0].label, "Calendar");
  assert.equal(Q.rankCommands("feed", cmds)[0].label, "Feed", "the label beats another page's synonym");
  assert.equal(Q.rankCommands("", cmds).length, 3);
});

test("compare is read from several ways of asking", () => {
  assert.deepEqual(Q.parseCompare("nvda vs amd", COMPANIES), ["NVDA", "AMD"]);
  assert.deepEqual(Q.parseCompare("compare NVDA AMD", COMPANIES), ["NVDA", "AMD"]);
  assert.deepEqual(Q.parseCompare("NVDA, AMD and JPM", COMPANIES), ["NVDA", "AMD", "JPM"]);
  assert.deepEqual(Q.parseCompare("apple versus nvidia", COMPANIES), ["AAPL", "NVDA"]);
  assert.deepEqual(Q.parseCompare("compare nvda with nvda", COMPANIES), ["NVDA"], "each once");
  assert.equal(Q.parseCompare("nvda", COMPANIES), null, "a plain search isn't a comparison");
  assert.equal(Q.parseCompare("compare zzz qqq", COMPANIES), null);
  assert.equal(Q.parseCompare("a, b, AMD, NVDA, JPM, AAPL, MA", COMPANIES).length, 4, "four at most");
});

const NVDA = {
  s: "NVDA", n: "NVIDIA Corporation", sec: "Technology", px: 157.22, m: -17.09, vs: -13.45, vp: -36.7, wk: 3,
  ev: [["Earnings call", "2026-12-10"]],
  res: { p: "Quarter ended Oct 26, 2026", f: [["Revenue", "$57.0 billion", "up 62%"], ["Net income", "$31.9 billion", ""]] },
  st: [["NVIDIA outlines capacity plans", "https://example.com/a", "2026-12-03"]],
};

test("a company's summary has the figures, the dates, the stories and a link back", () => {
  const b = Q.companyBrief(NVDA, "https://site.example/company-nvda.html", "2026-12-04");
  assert.equal(b.title, "NVIDIA Corporation (NVDA)");
  for (const part of ["$157.22", "−17.1% over 3 months", "−13.4% against the S&P 500", "Revenue $57.0 billion (up 62%)",
    "Earnings call, Dec 10", "3 new stories this week", "NVIDIA outlines capacity plans", "https://example.com/a",
    "https://site.example/company-nvda.html"]) {
    assert.ok(b.text.includes(part), part);
  }
  assert.ok(b.markdown.startsWith("## NVIDIA Corporation (NVDA)"));
  assert.ok(b.markdown.includes("[NVIDIA outlines capacity plans](https://example.com/a)"));
});

test("a company with nothing but a name still makes a summary", () => {
  const b = Q.companyBrief({ s: "XYZ", n: "XYZ Corp" }, "", "");
  assert.equal(b.text, "XYZ Corp (XYZ)\n\nFrom StockPulse");
});

test("the digest gives one line per company with its top story", () => {
  const d = Q.digest([NVDA, { s: "KO", n: "Coca-Cola", wk: 0 }], "Your watchlist", "https://site.example/", "2026-12-04");
  assert.ok(d.text.includes("NVDA (NVIDIA Corporation): −17.1% over 3 months · 3 new stories this week · next: earnings call Dec 10"));
  assert.ok(d.text.includes("KO (Coca-Cola): 0 new stories this week"));
  assert.ok(d.text.includes("Top story: NVIDIA outlines capacity plans https://example.com/a"));
  assert.ok(d.markdown.includes("- **NVDA**"));
});

test("compare rows line up across companies and skip what nobody has", () => {
  const rows = Q.compareRows([NVDA, { s: "AMD", n: "AMD", px: 123.18, m: 16, wk: 0 }]);
  const labels = rows.map(r => r.label);
  assert.ok(labels.includes("Revenue") && labels.includes("Next date"));
  assert.deepEqual(rows.find(r => r.label === "Revenue").cells, ["$57.0 billion (up 62%)", "—"]);
  const bare = Q.compareRows([{ s: "A", n: "A" }, { s: "B", n: "B" }]).map(r => r.label);
  assert.deepEqual(bare, ["Price", "3 months"], "empty rows are dropped, the basics stay");
  const md = Q.compareText([NVDA, { s: "AMD", n: "AMD", m: 16 }], "https://x/compare.html?t=NVDA,AMD", "").markdown;
  assert.ok(md.includes("| | NVDA | AMD |"));
});

test("the chart puts every line on one scale, with round ticks that include zero", () => {
  const g = Q.chartGeometry([[["d1", 0], ["d2", 10]], [["d1", 0], ["d2", -5]]], 600, 200);
  assert.equal(g.lines.length, 2);
  assert.ok(g.min <= -5 && g.max >= 10);
  assert.ok(g.ticks.some(t => t.zero));
  const [x0, y0] = g.lines[0].points.split(" ")[0].split(",").map(Number);
  const [, y1] = g.lines[1].points.split(" ")[0].split(",").map(Number);
  assert.equal(y0, y1, "both lines start at the same height");
  assert.equal(x0, 44);
  assert.equal(Q.chartGeometry([[]], 600, 200).ticks.length, 0);
});

test("times read like a person would say them", () => {
  const now = Date.UTC(2026, 11, 4, 12);
  assert.equal(Q.timeAgo(now - 20000, now), "just now");
  assert.equal(Q.timeAgo(now - 5 * 60000, now), "5 min ago");
  assert.equal(Q.timeAgo(now - 3 * 3600000, now), "3 hours ago");
  assert.equal(Q.timeAgo(now - 30 * 3600000, now), "yesterday");
  assert.equal(Q.pct(0), "0.0%");
  assert.equal(Q.pct(2.345), "+2.3%");
});
