// Your portfolio: the morning recap's sums. No page, no fetching: the page hands it what it already
// has (holdings with their latest and previous close, the S&P 500 and Nasdaq-100 funds, and the
// briefing it worked out) and gets back the few facts the recap shows. Runs in the browser only.
const PortfolioRecap = (() => {
  const ISO = /^\d{4}-\d{2}-\d{2}$/;
  const MOVERS = 3;
  const COMING_DAYS = 7;

  function dayMove(info) {
    if (!info || !info.price || !info.previous) return null;
    const now = Number(info.price.value);
    const before = Number(info.previous.value);
    if (!(now > 0) || !(before > 0) || !ISO.test(String(info.price.date || ''))) return null;
    return { date: info.price.date, pct: now / before - 1, perShare: now - before };
  }

  // The day most of the money was last priced on: the recap is about that day.
  function recapDay(moves) {
    const weight = new Map();
    moves.forEach(m => weight.set(m.date, (weight.get(m.date) || 0) + Math.max(m.value, 1e-9)));
    let best = '';
    weight.forEach((w, day) => { if (!best || w > weight.get(best) || (w === weight.get(best) && day > best)) best = day; });
    return best;
  }

  // rows: [{ t, sh, info }] for the holdings (sh null when only a dollar amount was entered).
  // market: { spy: info, qqq: info }. brief: PortfolioBrief.build's result, or null. today: 'YYYY-MM-DD'.
  function build(rows, market, brief, today) {
    const moves = [];
    let unpriced = 0;
    (rows || []).forEach(r => {
      const move = dayMove(r.info);
      if (!move || !(Number(r.sh) > 0)) { unpriced += 1; return; }
      moves.push({ t: r.t, date: move.date, pct: move.pct, change: r.sh * move.perShare, value: r.sh * r.info.price.value });
    });
    const date = recapDay(moves);
    const today_ = moves.filter(m => m.date === date);
    const stale = moves.length - today_.length;
    const value = today_.reduce((s, m) => s + m.value, 0);
    const change = today_.reduce((s, m) => s + m.change, 0);
    const before = value - change;
    const pct = before > 0 ? change / before : null;

    const fund = info => {
      const move = dayMove(info);
      return move ? { pct: move.pct, date: move.date, sameDay: move.date === date } : null;
    };
    const spy = fund(market && market.spy);
    const qqq = fund(market && market.qqq);
    const vsSpy = pct !== null && spy && spy.sameDay ? pct - spy.pct : null;

    const byPct = today_.slice().sort((a, b) => b.pct - a.pct || a.t.localeCompare(b.t));
    const up = byPct.filter(m => m.pct > 0).slice(0, MOVERS);
    const down = byPct.filter(m => m.pct < 0).reverse().slice(0, MOVERS);

    const coming = ((brief && brief.coming) || [])
      .filter(e => Number.isFinite(e.inDays) && e.inDays >= 0 && e.inDays <= COMING_DAYS)
      .slice(0, 4)
      .map(e => ({ t: e.t, d: e.d, k: e.k, inDays: e.inDays, est: e.est === true }));
    const top = brief && brief.first && brief.first[0];
    const story = top && top.story && top.story.h
      ? { t: top.company, h: String(top.story.h), u: String(top.story.u || ''), d: top.story.d, why: String(top.why || top.story.x || '') }
      : null;

    return {
      today: ISO.test(String(today || '')) ? today : '',
      date,
      counted: today_.length,
      stale,
      unpriced,
      value,
      change,
      pct,
      spy,
      qqq,
      vsSpy,
      up,
      down,
      coming,
      story,
    };
  }

  function signed(fraction, digits = 1) {
    if (!Number.isFinite(fraction)) return '';
    const n = Math.abs(fraction * 100);
    const text = n.toFixed(digits);
    if (Number(text) === 0) return `0.${'0'.repeat(digits)}%`;
    return `${fraction > 0 ? '+' : '−'}${text}%`;
  }

  function points(diff) {
    const n = Math.abs(diff * 100);
    return `${n.toFixed(1)} ${n.toFixed(1) === '1.0' ? 'point' : 'points'}`;
  }

  function weekday(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(String(iso || ''));
    return m ? new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).toLocaleDateString('en-US', { weekday: 'long' }) : '';
  }

  // One sentence for the top of the recap, in percentages only.
  function headline(recap) {
    if (!recap.counted || recap.pct === null) return 'Your prices haven’t updated yet, so there’s no move to show.';
    const day = weekday(recap.date);
    const dir = Math.abs(recap.pct) < 0.0005 ? 'were flat' : recap.pct > 0 ? `rose ${signed(recap.pct).slice(1)}` : `fell ${signed(recap.pct).slice(1)}`;
    let tail = '';
    if (recap.vsSpy !== null) {
      tail = Math.abs(recap.vsSpy) < 0.0005 ? ', in line with the S&P 500'
        : recap.vsSpy > 0 ? `, ${points(recap.vsSpy)} better than the S&P 500` : `, ${points(recap.vsSpy)} behind the S&P 500`;
    }
    return `Your stocks ${dir} on ${day}${tail}.`;
  }

  // The recap as plain text to paste or share: percentages and tickers, never amounts.
  function asText(recap) {
    const lines = [`StockPulse morning recap${recap.date ? ` for ${weekday(recap.date)} ${recap.date}` : ''}`, headline(recap)];
    const market = [];
    if (recap.spy) market.push(`S&P 500 (SPY) ${signed(recap.spy.pct)}`);
    if (recap.qqq) market.push(`Nasdaq-100 (QQQ) ${signed(recap.qqq.pct)}`);
    if (market.length) lines.push(`Market: ${market.join(', ')}`);
    if (recap.up.length) lines.push(`Up: ${recap.up.map(m => `${m.t} ${signed(m.pct)}`).join(', ')}`);
    if (recap.down.length) lines.push(`Down: ${recap.down.map(m => `${m.t} ${signed(m.pct)}`).join(', ')}`);
    if (recap.coming.length) lines.push(`Coming up: ${recap.coming.map(e => `${e.t} ${e.k === 'results' ? 'earnings' : e.k} ${e.inDays === 0 ? 'today' : e.inDays === 1 ? 'tomorrow' : weekday(e.d)}`).join(', ')}`);
    return lines.join('\n');
  }

  return { build, headline, asText, signed, weekday, MOVERS, COMING_DAYS };
})();
