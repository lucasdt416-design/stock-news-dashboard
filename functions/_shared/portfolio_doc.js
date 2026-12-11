/**
 * The one document an account keeps: holdings and trades. Checked field by field on the way in,
 * with the same rules the page uses for what it keeps in the browser (pipeline/portfolio_input.js
 * and pipeline/portfolio_trades_logic.js), so the server never stores anything the page wouldn't.
 * Anything that doesn't pass is dropped and counted, never guessed at.
 *
 *   { v: 1,
 *     holdings: [{ t, sh, paid, bought, sector, usd }],        at most 200
 *     trades:   [{ id, t, side: "buy"|"sell", d, sh, amt }] }  at most 2,000
 */

export const MAX_HOLDINGS = 200;
export const MAX_TRADES = 2000;
export const MAX_BODY_BYTES = 400 * 1024;

const TICKER = /^[A-Z][A-Z0-9]{0,5}(?:-[A-Z]{1,2})?$/;
const MONTH = /^(19|20)\d{2}-(0[1-9]|1[0-2])$/;
const DAY = /^(19|20)\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/;
const ID = /^[A-Za-z0-9_-]{1,24}$/;
const SECTOR = /^[A-Za-z &]{1,40}$/;

function usable(n) {
  return typeof n === "number" && Number.isFinite(n) && n > 0 && n < 1e12;
}

/** A real calendar day, no later than tomorrow (UTC), so a trade made late in the evening in Asia still counts. */
export function realDay(text, now = Date.now()) {
  if (typeof text !== "string" || !DAY.test(text)) return false;
  const [y, m, d] = text.split("-").map(Number);
  const at = Date.UTC(y, m - 1, d);
  const back = new Date(at);
  if (back.getUTCFullYear() !== y || back.getUTCMonth() !== m - 1 || back.getUTCDate() !== d) return false;
  return at <= now + 86400000;
}

export function cleanHolding(raw) {
  if (!raw || typeof raw !== "object" || typeof raw.t !== "string" || !TICKER.test(raw.t)) return null;
  const out = { t: raw.t, sh: null, paid: null, bought: null, sector: null, usd: null };
  if (usable(raw.sh)) out.sh = raw.sh;
  else if (usable(raw.usd)) out.usd = raw.usd;
  else return null;
  if (usable(raw.paid)) out.paid = raw.paid;
  if (typeof raw.bought === "string" && MONTH.test(raw.bought)) out.bought = raw.bought;
  if (typeof raw.sector === "string" && SECTOR.test(raw.sector)) out.sector = raw.sector;
  return out;
}

export function cleanTrade(raw, now = Date.now()) {
  if (!raw || typeof raw !== "object") return null;
  if (typeof raw.id !== "string" || !ID.test(raw.id)) return null;
  if (typeof raw.t !== "string" || !TICKER.test(raw.t)) return null;
  if (raw.side !== "buy" && raw.side !== "sell") return null;
  if (!realDay(raw.d, now) || !usable(raw.sh) || !usable(raw.amt)) return null;
  return { id: raw.id, t: raw.t, side: raw.side, d: raw.d, sh: raw.sh, amt: raw.amt };
}

/** { doc, dropped } for anything; never throws. */
export function cleanDoc(raw, now = Date.now()) {
  const holdingsIn = raw && Array.isArray(raw.holdings) ? raw.holdings : [];
  const tradesIn = raw && Array.isArray(raw.trades) ? raw.trades : [];
  const holdings = [];
  const trades = [];
  const seenTickers = new Set();
  const seenIds = new Set();
  let dropped = 0;
  for (const item of holdingsIn.slice(0, MAX_HOLDINGS * 2)) {
    const clean = cleanHolding(item);
    if (!clean || seenTickers.has(clean.t) || holdings.length >= MAX_HOLDINGS) { dropped += 1; continue; }
    seenTickers.add(clean.t);
    holdings.push(clean);
  }
  dropped += Math.max(0, holdingsIn.length - MAX_HOLDINGS * 2);
  for (const item of tradesIn.slice(0, MAX_TRADES * 2)) {
    const clean = cleanTrade(item, now);
    if (!clean || seenIds.has(clean.id) || trades.length >= MAX_TRADES) { dropped += 1; continue; }
    seenIds.add(clean.id);
    trades.push(clean);
  }
  dropped += Math.max(0, tradesIn.length - MAX_TRADES * 2);
  return { doc: { v: 1, holdings, trades }, dropped };
}
