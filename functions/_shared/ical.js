/**
 * Builds the private calendar (RFC 5545 iCalendar) for one person's holdings from the site's own
 * public event list (data/brief.json). Only tickers and dated events go in: no share counts,
 * prices, amounts or anything else from the portfolio.
 *
 * Every piece of text is stripped of control characters and escaped, so a headline can't add a
 * line, a property or another event. Lines are folded at 75 bytes as the standard asks.
 */

const KIND_LABEL = { results: "earnings", dividend: "dividend", filing: "filing", event: "event" };
const DAY = /^(\d{4})-(\d{2})-(\d{2})$/;
const TICKER = /^[A-Z][A-Z0-9]{0,5}(?:-[A-Z]{1,2})?$/;
const CONTROL = /[\u0000-\u001f\u007f\u0085\u2028\u2029]+/g;
const HAS_CONTROL = /[\u0000-\u001f\u007f\u0085\u2028\u2029]/;
export const MAX_EVENTS = 500;

/** One line of plain text: no control characters or line breaks, at most limit characters. */
export function plainText(value, limit = 300) {
  return Array.from(String(value ?? "").replace(CONTROL, " ").replace(/\s+/g, " ").trim()).slice(0, limit).join("");
}

/** Text for a TEXT value: plain text with backslash, semicolon and comma escaped. */
export function icsText(value, limit = 300) {
  return plainText(value, limit).replace(/\\/g, "\\\\").replace(/;/g, "\\;").replace(/,/g, "\\,");
}

/** Folds one content line into pieces of at most 75 bytes, never splitting a character. */
export function foldLine(line) {
  const encoder = new TextEncoder();
  const out = [];
  let piece = "";
  let bytes = 0;
  for (const ch of line) {
    const size = encoder.encode(ch).length;
    const room = out.length ? 74 : 75; // a continuation line starts with a space
    if (bytes + size > room) {
      out.push(piece);
      piece = "";
      bytes = 0;
    }
    piece += ch;
    bytes += size;
  }
  out.push(piece);
  return out.join("\r\n ");
}

/** An https address with no user name or password in it, or "". */
export function safeLink(value) {
  try {
    const url = new URL(String(value || ""));
    if (url.protocol !== "https:" || url.username || url.password) return "";
    return url.href.length <= 500 && !HAS_CONTROL.test(url.href) ? url.href : "";
  } catch {
    return "";
  }
}

function realDay(day) {
  const match = DAY.exec(String(day || ""));
  if (!match) return false;
  const date = new Date(Date.UTC(Number(match[1]), Number(match[2]) - 1, Number(match[3])));
  return date.toISOString().slice(0, 10) === day;
}

function nextDay(day) {
  const [, y, m, d] = DAY.exec(day);
  return new Date(Date.UTC(Number(y), Number(m) - 1, Number(d) + 1)).toISOString().slice(0, 10).replace(/-/g, "");
}

/** A short, stable id for an event, so calendar apps update it rather than add it twice. */
async function eventUid(parts) {
  const digest = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(parts.join("|")));
  const hex = [...new Uint8Array(digest)].slice(0, 12).map((b) => b.toString(16).padStart(2, "0")).join("");
  return `${hex}@stockpulse`;
}

/** The tickers someone holds: their holdings list, plus any stock their trades still leave them owning. */
export function heldTickers(doc) {
  const held = new Set();
  for (const h of (doc && doc.holdings) || []) if (TICKER.test(h.t)) held.add(h.t);
  const shares = new Map();
  for (const tr of (doc && doc.trades) || []) {
    if (!TICKER.test(tr.t)) continue;
    shares.set(tr.t, (shares.get(tr.t) || 0) + (tr.side === "sell" ? -tr.sh : tr.sh));
  }
  for (const [t, n] of shares) if (n > 1e-9) held.add(t);
  return held;
}

/** The whole calendar as text with CRLF line endings. events are brief.json's; now stamps it. */
export async function buildCalendar(events, tickers, now = Date.now()) {
  const stamp = new Date(now).toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "");
  const lines = [
    "BEGIN:VCALENDAR",
    "VERSION:2.0",
    "PRODID:-//StockPulse//Holdings calendar//EN",
    "CALSCALE:GREGORIAN",
    "METHOD:PUBLISH",
    "X-WR-CALNAME:StockPulse: your holdings",
    `X-WR-CALDESC:${icsText("Earnings, dividend and filing dates for the stocks in your StockPulse portfolio.")}`,
    "REFRESH-INTERVAL;VALUE=DURATION:PT6H",
    "X-PUBLISHED-TTL:PT6H",
  ];
  const seen = new Set();
  for (const ev of Array.isArray(events) ? events : []) {
    if (seen.size >= MAX_EVENTS) break;
    if (!ev || typeof ev !== "object" || typeof ev.t !== "string" || !tickers.has(ev.t) || !realDay(ev.d)) continue;
    const kind = Object.prototype.hasOwnProperty.call(KIND_LABEL, ev.k) ? ev.k : "event";
    const headline = plainText(ev.h, 200);
    const uid = await eventUid([ev.t, ev.d, kind, headline]);
    if (seen.has(uid)) continue;
    seen.add(uid);
    const expected = ev.est === true;
    const summary = kind === "event" && headline ? `${ev.t}: ${headline}` : `${ev.t} ${KIND_LABEL[kind]}${expected ? " (expected)" : ""}`;
    const notes = [];
    if (headline) notes.push(icsText(headline));
    if (expected) notes.push(icsText("Expected date from the company's usual pattern, not yet announced."));
    const link = safeLink(ev.u);
    lines.push(
      "BEGIN:VEVENT",
      `UID:${uid}`,
      `DTSTAMP:${stamp}`,
      `DTSTART;VALUE=DATE:${ev.d.replace(/-/g, "")}`,
      `DTEND;VALUE=DATE:${nextDay(ev.d)}`,
      `SUMMARY:${icsText(summary, 240)}`,
      "TRANSP:TRANSPARENT",
    );
    if (notes.length) lines.push(`DESCRIPTION:${notes.join("\\n")}`);
    if (link) lines.push(`URL:${link}`);
    lines.push("END:VEVENT");
  }
  lines.push("END:VCALENDAR");
  return lines.map(foldLine).join("\r\n") + "\r\n";
}
