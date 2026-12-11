/**
 * What one device's morning alert says, from data/brief.json (the same file the Briefing reads) and
 * the tickers that device asked about. Plain functions, so tests/node/alerts.test.mjs runs them.
 *
 * An alert says what happened: a company reported, filed something important, or had a big day.
 * It never says what to do, and it carries no amounts of the person's own.
 */

const ISO = /^\d{4}-\d{2}-\d{2}$/;
export const TICKER = /^[A-Z][A-Z0-9.-]{0,9}$/;
export const MAX_TICKERS = 100;
export const FILING_SCORE = 7;     // the Briefing's own score; 7 and up is a filing worth a look
const LINES = 3;
const HEADLINE = 90;

/** The tickers a device sent, cleaned: upper case, well formed, each once, at most 100. */
export function cleanTickers(value) {
  if (!Array.isArray(value)) return null;
  const out = [];
  for (const raw of value) {
    const t = String(raw || "").trim().toUpperCase();
    if (TICKER.test(t) && !out.includes(t)) out.push(t);
    if (out.length > MAX_TICKERS) return null;
  }
  return out.sort();
}

function short(text, limit) {
  const clean = String(text || "").replace(/[\u0000-\u001f\u007f]+/g, " ").replace(/\s+/g, " ").trim();
  return clean.length > limit ? `${clean.slice(0, limit - 1).trimEnd()}…` : clean;
}

function finite(v) {
  return typeof v === "number" && Number.isFinite(v) ? v : null;
}

function resultWords(r) {
  const eps = finite(r.eps), est = finite(r.epsEst);
  if (eps === null) return null;
  if (est === null) return `${r.t} reported earnings`;
  const gap = eps - est;
  if (Math.abs(gap) < 0.005) return `${r.t} matched earnings estimates`;
  const pct = Math.abs(gap / est) * 100;
  const by = est !== 0 ? ` by ${pct < 10 ? Math.round(pct * 10) / 10 : Math.round(pct)}%` : "";
  return `${r.t} ${gap > 0 ? "beat" : "missed"} earnings estimates${by}`;
}

function moveWords(d) {
  const m = finite(d.m);
  if (m === null) return null;
  const how = { own: " on its own", market: " with the market", peers: " with its peers" }[d.v] || "";
  return `${d.t} ${m >= 0 ? "rose" : "fell"} ${Math.abs(m)}%${how}`;
}

/**
 * Everything new for these tickers after `since` and up to `until` (both YYYY-MM-DD), most
 * important first: results, then filings, then big days.
 */
export function alertsFor(brief, tickers, since, until) {
  const want = new Set(tickers || []);
  const inWindow = d => ISO.test(String(d || "")) && d > since && d <= until;
  const items = [];
  for (const r of (brief && Array.isArray(brief.results)) ? brief.results : []) {
    if (!r || !want.has(r.t) || !inWindow(r.d)) continue;
    const text = resultWords(r);
    if (text) items.push({ rank: 3, t: r.t, d: r.d, text });
  }
  for (const s of (brief && Array.isArray(brief.stories)) ? brief.stories : []) {
    if (!s || !want.has(s.t) || !inWindow(s.d) || s.k !== "filing" || !(Number(s.s) >= FILING_SCORE)) continue;
    items.push({ rank: 2, t: s.t, d: s.d, text: `${s.t} filed: ${short(s.h, HEADLINE)}`, size: Number(s.s) });
  }
  for (const d of (brief && Array.isArray(brief.days)) ? brief.days : []) {
    if (!d || !want.has(d.t) || !inWindow(d.d)) continue;
    const text = moveWords(d);
    if (text) items.push({ rank: 1, t: d.t, d: d.d, text, size: Math.abs(d.m) });
  }
  // One line per company and kind: a company with two filings gets the higher-scored one.
  const seen = new Set();
  return items
    .sort((a, b) => b.rank - a.rank || (b.size || 0) - (a.size || 0) || b.d.localeCompare(a.d) || a.t.localeCompare(b.t))
    .filter(i => { const key = `${i.rank}:${i.t}`; if (seen.has(key)) return false; seen.add(key); return true; });
}

/** The notification for a list of items, or null when there's nothing to say. */
export function messageFor(items) {
  if (!items || !items.length) return null;
  const url = "/portfolio.html";
  if (items.length === 1) {
    return { title: items[0].text, body: "Open your StockPulse briefing for the details.", url, tag: "stockpulse-daily" };
  }
  const lines = items.slice(0, LINES).map(i => i.text);
  if (items.length > LINES) lines.push(`and ${items.length - LINES} more in your briefing`);
  return { title: `${items.length} updates for your stocks`, body: lines.join("\n"), url, tag: "stockpulse-daily" };
}

export const TEST_MESSAGE = {
  title: "StockPulse alerts are on",
  body: "This is a test. You'll get an alert like this when a stock you hold or watch reports, files something important or has a big day.",
  url: "/portfolio.html",
  tag: "stockpulse-test",
};
