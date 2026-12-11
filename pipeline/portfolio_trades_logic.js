// Real returns: what someone actually made, worked out from the trades they log. Plain functions
// with no page or network access, so tests/node/portfolio_trades.test.mjs runs the same source the
// page uses.
//
// A trade is { id, t, side: 'buy' | 'sell', d: 'YYYY-MM-DD', sh: shares, amt: total dollars }.
// "amt" is what the trade cost or brought in, fees included if the person typed them in.
//
// The holdings list says what someone owns now. Trades say what they put in and took out, and
// when, so only trades can answer "how have I actually done?". The rules here:
//   - Cost of what's still held uses the average cost of the shares bought before each sale.
//   - The yearly rate is money-weighted (the rate that turns each amount put in and taken out,
//     on its own date, into what is held now), the same way a broker's "personal rate of return"
//     works. It is only given once the first trade is a year old: a few weeks' gain as a yearly
//     rate is misleading.
//   - The same money in the S&P 500 buys and sells the SPY fund for the same amounts at the
//     month-end close before each trade. SPY's prices are adjusted for dividends, so that side
//     includes them; the person's own side counts only the trades they typed in.
const PortfolioTrades = (() => {
  const TICKER = /^[A-Z][A-Z0-9]{0,5}(?:-[A-Z]{1,2})?$/;
  const DAY = /^(19|20)\d{2}-(0[1-9]|1[0-2])-(0[1-9]|[12]\d|3[01])$/;
  const ID = /^[A-Za-z0-9_-]{1,24}$/;
  const MAX_TRADES = 2000;
  const MIN_YEARS_FOR_RATE = 1;
  const DAY_MS = 86400000;

  function usable(n) {
    return typeof n === 'number' && Number.isFinite(n) && n > 0 && n < 1e12;
  }

  function dayNumber(iso) {
    const [y, m, d] = iso.split('-').map(Number);
    return Date.UTC(y, m - 1, d) / DAY_MS;
  }

  // A real calendar day, no later than tomorrow (time zones ahead of the browser's clock).
  function realDay(text, today) {
    if (typeof text !== 'string' || !DAY.test(text)) return false;
    const [y, m, d] = text.split('-').map(Number);
    const back = new Date(Date.UTC(y, m - 1, d));
    if (back.getUTCFullYear() !== y || back.getUTCMonth() !== m - 1 || back.getUTCDate() !== d) return false;
    return !today || dayNumber(text) <= dayNumber(today) + 1;
  }

  function newId() {
    const bytes = new Uint8Array(12);
    (globalThis.crypto || { getRandomValues: a => a.map(() => Math.floor(Math.random() * 256)) }).getRandomValues(bytes);
    return Array.from(bytes, b => 'abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_'[b % 64]).join('');
  }

  function cleanTrade(raw, today) {
    if (!raw || typeof raw !== 'object') return null;
    if (typeof raw.id !== 'string' || !ID.test(raw.id)) return null;
    if (typeof raw.t !== 'string' || !TICKER.test(raw.t)) return null;
    if (raw.side !== 'buy' && raw.side !== 'sell') return null;
    if (!realDay(raw.d, today) || !usable(raw.sh) || !usable(raw.amt)) return null;
    return { id: raw.id, t: raw.t, side: raw.side, d: raw.d, sh: raw.sh, amt: raw.amt };
  }

  // Oldest first; same day buys before sells, so a same-day round trip has shares to sell.
  function sorted(trades) {
    return trades.slice().sort((a, b) => (a.d < b.d ? -1 : a.d > b.d ? 1 : a.side === b.side ? 0 : a.side === 'buy' ? -1 : 1));
  }

  function clean(list, today) {
    const trades = [];
    const seen = new Set();
    let dropped = 0;
    for (const item of (Array.isArray(list) ? list : []).slice(0, MAX_TRADES * 2)) {
      const t = cleanTrade(item, today);
      if (!t || seen.has(t.id) || trades.length >= MAX_TRADES) { dropped += 1; continue; }
      seen.add(t.id);
      trades.push(t);
    }
    return { trades: sorted(trades), dropped };
  }

  function readStored(text, today) {
    let raw = null;
    try { raw = JSON.parse(text || 'null'); } catch (e) { raw = null; }
    return clean(raw && Array.isArray(raw.trades) ? raw.trades : [], today);
  }

  function toStored(trades) {
    return JSON.stringify({ v: 1, trades: trades.slice(0, MAX_TRADES) });
  }

  // ---- Reading a broker's history file ----------------------------------------------------------

  const COLUMNS = {
    date: ['date', 'tradedate', 'activitydate', 'transactiondate', 'rundate', 'processdate', 'transdate', 'settlementdate'],
    ticker: ['symbol', 'ticker', 'tickersymbol', 'instrument', 'security', 'securitysymbol'],
    action: ['transcode', 'transactiontype', 'action', 'activitytype', 'transactioncode', 'type'],
    shares: ['quantity', 'qty', 'shares', 'units'],
    amount: ['amount', 'netamount', 'principalamount', 'amountusd', 'total'],
    price: ['price', 'shareprice', 'tradeprice', 'priceusd'],
  };
  const BUY = /\b(buy|bought|purchase|reinvest\w*|bto)\b/i;
  const SELL = /\b(sell|sold|sale|stc)\b/i;

  function key(cell) {
    return String(cell || '').split('(')[0].toLowerCase().replace(/[^a-z]/g, '');
  }

  function findColumns(cells) {
    const keys = cells.map(c => [String(c || '').toLowerCase().replace(/[^a-z]/g, ''), key(c)]);
    const found = {};
    Object.keys(COLUMNS).forEach(name => {
      // "settlementdate" only if there is no trade date.
      const at = keys.findIndex(k => k.some(x => COLUMNS[name].includes(x)) && !(name === 'date' && k[0] === 'settlementdate'));
      const fallback = keys.findIndex(k => k.some(x => COLUMNS[name].includes(x)));
      if (at >= 0) found[name] = at; else if (fallback >= 0) found[name] = fallback;
    });
    return found;
  }

  // 2024-05-15, 05/15/2024 or 5/15/24 (month first, as US brokers write it; a first number above
  // 12 can only be a day). Anything else isn't read.
  function readDay(text, today) {
    const s = String(text || '').trim().split(/[ T]/)[0];
    let y; let m; let d;
    let match = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
    if (match) { y = +match[1]; m = +match[2]; d = +match[3]; } else {
      match = s.match(/^(\d{1,2})\/(\d{1,2})\/(\d{2}|\d{4})$/);
      if (!match) return '';
      m = +match[1]; d = +match[2]; y = +match[3];
      if (y < 100) y += 2000;
      if (m > 12 && d <= 12) { const swap = m; m = d; d = swap; }
    }
    const iso = `${y}-${String(m).padStart(2, '0')}-${String(d).padStart(2, '0')}`;
    return realDay(iso, today) ? iso : '';
  }

  function readNumber(text) {
    const s = String(text || '').replace(/[$,\s]/g, '').replace(/^\((.*)\)$/, '-$1');
    if (!/^[-+]?\d*\.?\d+$/.test(s)) return NaN;
    return Math.abs(parseFloat(s));
  }

  // table: rows of cells (PortfolioInput.parseCsv). normalizeTicker: PortfolioInput.normalizeTicker.
  // Returns { trades, unread: [{ text, reason }], skipped: rows that aren't buys or sells, error }.
  function fromTable(table, normalizeTicker, today) {
    let headerAt = -1;
    let columns = null;
    for (let i = 0; i < Math.min(table.length, 15); i += 1) {
      const found = findColumns(table[i]);
      if (found.date !== undefined && found.ticker !== undefined && found.action !== undefined && found.shares !== undefined) {
        headerAt = i; columns = found; break;
      }
    }
    if (!columns) {
      return { trades: [], unread: [], skipped: 0, error: 'Couldn’t find columns for the date, the ticker, buy or sell, and the number of shares.' };
    }
    const trades = [];
    const unread = [];
    let skipped = 0;
    for (let i = headerAt + 1; i < table.length; i += 1) {
      const cells = table[i];
      if (cells.filter(c => String(c).trim()).length < 2) continue;
      const cell = name => (columns[name] === undefined ? '' : String(cells[columns[name]] || '').trim());
      const action = cell('action');
      const side = SELL.test(action) ? 'sell' : BUY.test(action) ? 'buy' : '';
      if (!side) { skipped += 1; continue; }
      const text = cells.join(', ').trim().slice(0, 200);
      const t = normalizeTicker(cell('ticker'));
      const d = readDay(cell('date'), today);
      const sh = readNumber(cell('shares'));
      let amt = readNumber(cell('amount'));
      if (!usable(amt)) amt = Math.round(readNumber(cell('price')) * sh * 100) / 100;
      if (!t) { unread.push({ text, reason: 'no ticker' }); continue; }
      if (!d) { unread.push({ text, reason: 'no date we could read' }); continue; }
      if (!usable(sh)) { unread.push({ text, reason: 'no number of shares' }); continue; }
      if (!usable(amt)) { unread.push({ text, reason: 'no dollar amount or price' }); continue; }
      trades.push({ id: newId(), t, side, d, sh, amt });
    }
    return { trades: sorted(trades), unread, skipped };
  }

  // ---- The sums -----------------------------------------------------------------------------------

  // Shares and cost still held per ticker, and what sales made over their average cost.
  function positions(trades) {
    const by = new Map();
    sorted(trades).forEach(tr => {
      if (!by.has(tr.t)) by.set(tr.t, { t: tr.t, shares: 0, cost: 0, realized: 0, putIn: 0, takenOut: 0, oversold: 0, first: tr.d });
      const p = by.get(tr.t);
      if (tr.side === 'buy') {
        p.shares += tr.sh;
        p.cost += tr.amt;
        p.putIn += tr.amt;
      } else {
        p.takenOut += tr.amt;
        const sold = Math.min(tr.sh, p.shares);
        if (tr.sh > p.shares + 1e-9) p.oversold += 1;
        if (p.shares > 0) {
          const costOfSold = p.cost * (sold / p.shares);
          // The part of a sale beyond what was held has no known cost, so it isn't counted as gain.
          p.realized += tr.amt * (sold / tr.sh) - costOfSold;
          p.cost -= costOfSold;
          p.shares -= sold;
        }
      }
      if (p.shares < 1e-9) { p.shares = 0; p.cost = 0; }
    });
    return [...by.values()].map(p => Object.assign(p, {
      shares: Math.round(p.shares * 1e6) / 1e6,
      cost: Math.round(p.cost * 100) / 100,
    }));
  }

  // The yearly rate r where the flows, grown at r to the end day, add up to zero.
  // flows: [{ day: 'YYYY-MM-DD', amount }], money in negative, money out (and what's held) positive.
  function yearlyRate(flows, endDay) {
    if (!flows.length || !flows.some(f => f.amount < 0) || !flows.some(f => f.amount > 0)) return null;
    const end = dayNumber(endDay);
    const worth = rate => flows.reduce((s, f) => s + f.amount * Math.pow(1 + rate, (end - dayNumber(f.day)) / 365.25), 0);
    let low = -0.9999;
    let high = 10;
    // worth() falls as the rate rises when money went in before it came out.
    if (worth(low) < 0 || worth(high) > 0) return null;
    for (let i = 0; i < 200; i += 1) {
      const mid = (low + high) / 2;
      if (worth(mid) > 0) low = mid; else high = mid;
    }
    return (low + high) / 2;
  }

  function monthBefore(day) {
    const y = Number(day.slice(0, 4));
    const m = Number(day.slice(5, 7));
    return m === 1 ? `${y - 1}-12` : `${y}-${String(m - 1).padStart(2, '0')}`;
  }

  function closeBefore(months, day) {
    const month = monthBefore(day);
    let found = null;
    for (const pair of months || []) {
      if (pair[0] > month) break;
      found = pair;
    }
    return found;
  }

  // The same amounts, on the same days, in and out of the S&P 500 fund.
  //   spy: { months: [[month, adjusted close]], price: { value, date } }
  function sameInSpy(trades, spy, endDay) {
    if (!spy || !Array.isArray(spy.months) || !spy.months.length || !spy.price || !usable(spy.price.value)) return { error: 'noPrices' };
    let units = 0;
    for (const tr of sorted(trades)) {
      const pair = closeBefore(spy.months, tr.d);
      if (!pair || !usable(pair[1])) return { error: 'tooEarly', first: spy.months[0][0] };
      units += (tr.side === 'buy' ? 1 : -1) * tr.amt / pair[1];
      // Took out more than the fund would have been worth: there's no fair way to carry on.
      if (units < -1e-9) return { error: 'outgrew' };
    }
    const worth = units * spy.price.value;
    const flows = trades.map(tr => ({ day: tr.d, amount: tr.side === 'buy' ? -tr.amt : tr.amt }));
    return { worth, rate: yearlyRate(flows.concat([{ day: endDay, amount: worth }]), endDay) };
  }

  // Everything the Returns tab shows.
  //   prices: ticker -> { value, date } (latest real close) for whatever is still held.
  //   spy: as sameInSpy. today: 'YYYY-MM-DD'.
  function summarize(trades, prices, spy, today) {
    const list = sorted(trades);
    if (!list.length) return { empty: true };
    const rows = positions(list).map(p => {
      const price = p.shares > 0 ? prices[p.t] : null;
      const value = p.shares > 0 && price && usable(price.value) ? p.shares * price.value : (p.shares > 0 ? null : 0);
      return Object.assign(p, {
        price: price && usable(price.value) ? price : null,
        value,
        unrealized: value === null ? null : value - p.cost,
        gain: value === null ? null : value + p.takenOut - p.putIn,
      });
    });
    const missing = rows.filter(r => r.value === null).map(r => r.t);
    const putIn = rows.reduce((s, r) => s + r.putIn, 0);
    const takenOut = rows.reduce((s, r) => s + r.takenOut, 0);
    const worth = rows.reduce((s, r) => s + (r.value || 0), 0);
    const dates = rows.filter(r => r.price).map(r => r.price.date).sort();
    // Valued as of the oldest price used, so no part of the sum is from a later day than another.
    const endDay = dates.length ? dates[0] : today;
    const first = list[0].d;
    const years = (dayNumber(endDay) - dayNumber(first)) / 365.25;
    const complete = missing.length === 0;
    const gain = complete ? worth + takenOut - putIn : null;
    const flows = list.map(tr => ({ day: tr.d, amount: tr.side === 'buy' ? -tr.amt : tr.amt }));
    const rate = complete && years >= MIN_YEARS_FOR_RATE ? yearlyRate(flows.concat([{ day: endDay, amount: worth }]), endDay) : null;
    let spyResult = complete ? sameInSpy(list, spy, endDay) : { error: 'missing' };
    if (spyResult.worth !== undefined) {
      spyResult = Object.assign(spyResult, {
        gain: spyResult.worth + takenOut - putIn,
        rate: years >= MIN_YEARS_FOR_RATE ? spyResult.rate : null,
      });
    }
    return {
      empty: false, first, endDay, years, putIn, takenOut, worth, gain,
      pct: gain !== null && putIn > 0 ? gain / putIn : null,
      rate, spy: spyResult, missing,
      rows: rows.sort((a, b) => (b.value || 0) - (a.value || 0) || a.t.localeCompare(b.t)),
      oversold: rows.filter(r => r.oversold).map(r => r.t),
      realized: rows.reduce((s, r) => s + r.realized, 0),
    };
  }

  // What the trades say is held now, in the shape of the holdings list. The month of the first buy
  // of what's still held becomes "Bought"; what's left of the cost becomes "Paid".
  function holdingsFromTrades(trades) {
    return positions(trades).filter(p => p.shares > 0).map(p => (
      { t: p.t, sh: p.shares, paid: p.cost > 0 ? p.cost : null, bought: startOfHolding(trades, p.t), sector: null, usd: null }
    ));
  }

  // The month the current run of holding a ticker began: the first buy after it was last sold out.
  function startOfHolding(trades, ticker) {
    let shares = 0;
    let start = null;
    sorted(trades).filter(tr => tr.t === ticker).forEach(tr => {
      if (tr.side === 'buy') {
        if (shares <= 1e-9) start = tr.d.slice(0, 7);
        shares += tr.sh;
      } else shares = Math.max(0, shares - tr.sh);
    });
    return shares > 1e-9 ? start : null;
  }

  // Whether the holdings list and the trades disagree about how many shares of anything are held.
  function differences(trades, holdings) {
    const fromTrades = new Map(positions(trades).filter(p => p.shares > 0).map(p => [p.t, p.shares]));
    const fromList = new Map(holdings.filter(h => h.sh !== null).map(h => [h.t, h.sh]));
    const out = [];
    new Set([...fromTrades.keys(), ...fromList.keys()]).forEach(t => {
      const a = fromTrades.get(t) || 0;
      const b = fromList.get(t) || 0;
      if (Math.abs(a - b) > 1e-6) out.push({ t, trades: a, holdings: b });
    });
    return out.sort((x, y) => x.t.localeCompare(y.t));
  }

  // Realized gains for each calendar year in which something was sold, worked out with average
  // cost: what was paid for every share of a stock held at the time, divided by the shares. That is
  // how Canada's adjusted cost base works for identical shares, and the "average cost" choice at most
  // brokers. Amounts are in whatever currency the trades were entered in; nothing is converted.
  // Returns [{ year, proceeds, cost, gain, sales: [{ t, d, sh, proceeds, cost, gain, partial }] }],
  // newest year first. partial marks a sale of more shares than the trades show being held: only the
  // part that was held is counted, since the rest has no known cost.
  function gainsByYear(trades) {
    const held = new Map();
    const years = new Map();
    const cents = n => Math.round(n * 100) / 100;
    sorted(trades).forEach(tr => {
      const p = held.get(tr.t) || { shares: 0, cost: 0 };
      held.set(tr.t, p);
      if (tr.side === 'buy') {
        p.shares += tr.sh;
        p.cost += tr.amt;
        return;
      }
      const sold = Math.min(tr.sh, p.shares);
      if (sold <= 1e-9) return;
      const cost = p.cost * (sold / p.shares);
      const proceeds = tr.amt * (sold / tr.sh);
      p.cost -= cost;
      p.shares -= sold;
      if (p.shares < 1e-9) { p.shares = 0; p.cost = 0; }
      const year = Number(tr.d.slice(0, 4));
      if (!years.has(year)) years.set(year, { year, proceeds: 0, cost: 0, gain: 0, sales: [] });
      const y = years.get(year);
      y.sales.push({ t: tr.t, d: tr.d, sh: Math.round(sold * 1e6) / 1e6, proceeds: cents(proceeds), cost: cents(cost),
        gain: cents(proceeds - cost), partial: tr.sh > sold + 1e-9 });
      y.proceeds += proceeds;
      y.cost += cost;
    });
    return [...years.values()]
      .map(y => Object.assign(y, { proceeds: cents(y.proceeds), cost: cents(y.cost), gain: cents(y.proceeds - y.cost) }))
      .sort((a, b) => b.year - a.year);
  }

  // A CSV of one year's sales, for a spreadsheet or an accountant. Cells that a spreadsheet would
  // read as a formula are quoted with a leading apostrophe, so opening the file can't run anything.
  function gainsCsv(year) {
    const cell = v => {
      let text = String(v);
      if (/^[=+\-@\t\r]/.test(text) && !/^-?\d+(\.\d+)?$/.test(text)) text = "'" + text;
      return /[",\n\r]/.test(text) ? '"' + text.replace(/"/g, '""') + '"' : text;
    };
    const rows = [['Date sold', 'Ticker', 'Shares', 'Proceeds', 'Average cost of shares sold', 'Gain or loss', 'Note']];
    year.sales.forEach(s => rows.push([s.d, s.t, s.sh, s.proceeds.toFixed(2), s.cost.toFixed(2), s.gain.toFixed(2),
      s.partial ? 'Sold more than the trades show held; only the shares held are counted' : '']));
    rows.push(['Total', '', '', year.proceeds.toFixed(2), year.cost.toFixed(2), year.gain.toFixed(2), '']);
    return rows.map(r => r.map(cell).join(',')).join('\r\n') + '\r\n';
  }

  return { cleanTrade, clean, readStored, toStored, newId, realDay, readDay, fromTable, positions, yearlyRate,
    sameInSpy, summarize, holdingsFromTrades, differences, gainsByYear, gainsCsv, MAX_TRADES };
})();
