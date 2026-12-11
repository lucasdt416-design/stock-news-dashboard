// The earnings recap and the watchlist: plain functions with no page or network access, so
// tests/node/portfolio_watch.test.mjs runs the same source the page uses.
//
// Both read data/brief.json, the same file for every visitor. They say what was reported, what
// was expected and how the stock moved; they never say what to do.
const PortfolioWatch = (() => {
  const ISO = /^\d{4}-\d{2}-\d{2}$/;
  const RECENT_DAYS = 14;      // how long a report stays in the recap
  const STORY_DAYS = 7;        // how far back a watchlist card's stories reach
  const STORIES_PER_CARD = 2;
  const EPS_SAME = 0.005;      // half a cent: earnings per share are given to the cent
  const REVENUE_SAME = 0.001;  // a tenth of a percent

  function dayNumber(iso) {
    if (!ISO.test(String(iso || ''))) return NaN;
    const [y, m, d] = iso.split('-').map(Number);
    return Date.UTC(y, m - 1, d) / 86400000;
  }

  function daysBetween(from, to) {
    return dayNumber(to) - dayNumber(from);
  }

  function finite(value) {
    return typeof value === 'number' && Number.isFinite(value) ? value : null;
  }

  // Actual against expected: 'beat', 'missed' or 'matched', and by how much as a fraction of the
  // estimate. Without both figures there's no verdict, rather than a guessed one.
  function versus(actual, estimate, same) {
    const a = finite(actual), e = finite(estimate);
    if (a === null || e === null) return { verdict: null, by: null };
    const gap = a - e;
    const verdict = Math.abs(gap) < same ? 'matched' : gap > 0 ? 'beat' : 'missed';
    return { verdict, by: e !== 0 ? gap / Math.abs(e) : null };
  }

  function revenueVersus(actual, estimate) {
    const a = finite(actual), e = finite(estimate);
    if (a === null || e === null || e <= 0) return { verdict: null, by: null };
    const by = (a - e) / e;
    return { verdict: Math.abs(by) < REVENUE_SAME ? 'matched' : by > 0 ? 'beat' : 'missed', by };
  }

  // Reports from the past two weeks for the companies given, newest first, one per company.
  //   companies: a Set of watchlist symbols (held or watched)
  function earnings(data, companies, today) {
    const results = Array.isArray(data && data.results) ? data.results : [];
    const seen = new Set();
    return results
      .filter(r => r && companies.has(r.t) && ISO.test(String(r.d || '')) && r.d <= today
        && daysBetween(r.d, today) <= RECENT_DAYS && finite(r.eps) !== null)
      .sort((a, b) => (a.d < b.d ? 1 : a.d > b.d ? -1 : a.t.localeCompare(b.t)))
      .filter(r => (seen.has(r.t) ? false : seen.add(r.t)))
      .map(r => {
        const eps = versus(r.eps, r.epsEst, EPS_SAME);
        const rev = revenueVersus(r.rev, r.revEst);
        const re = r.re && ISO.test(String(r.re.d || '')) && finite(r.re.m) !== null
          ? { d: r.re.d, m: r.re.m, mk: finite(r.re.mk) } : null;
        return {
          t: r.t, d: r.d, hr: r.hr || '', q: r.q || null, y: r.y || null,
          eps: r.eps, epsEst: finite(r.epsEst), epsVerdict: eps.verdict, epsBy: eps.by,
          rev: finite(r.rev), revEst: finite(r.revEst), revVerdict: rev.verdict, revBy: rev.by,
          reaction: re,
          ago: daysBetween(r.d, today),
        };
      });
  }

  // One line on a report, in words, for the page and the alerts. Amounts are the company's, not
  // the reader's, so nothing about what they hold is in it.
  function earningsWords(e) {
    const bits = [];
    const period = e.q && e.y ? `Q${e.q} ${e.y} ` : '';
    const money = v => `$${Math.abs(v).toFixed(2)}`;
    const sign = v => (v < 0 ? '−' : '');
    const pct = by => `${(Math.abs(by) * 100).toFixed(Math.abs(by) < 0.1 ? 1 : 0)}%`;
    if (e.epsVerdict) {
      const by = e.epsBy === null || e.epsVerdict === 'matched' ? '' : ` by ${pct(e.epsBy)}`;
      bits.push(`${period}earnings of ${sign(e.eps)}${money(e.eps)} a share ${e.epsVerdict}`
        + ` the ${sign(e.epsEst)}${money(e.epsEst)} expected${by}.`);
    } else {
      bits.push(`${period}earnings of ${sign(e.eps)}${money(e.eps)} a share. No estimate to compare with.`);
    }
    if (e.revVerdict) {
      bits.push(`Revenue ${e.revVerdict} expectations${e.revVerdict === 'matched' ? '' : ` by ${pct(e.revBy)}`}.`);
    }
    return bits.join(' ');
  }

  function reactionWords(e, dayLabel) {
    if (!e.reaction) {
      return e.hr === 'amc' && e.ago <= 1 ? 'The stock hasn’t traded since the report yet.' : '';
    }
    const r = e.reaction;
    const move = r.m === 0 ? 'was flat' : `${r.m > 0 ? 'rose' : 'fell'} ${Math.abs(r.m)}%`;
    const market = r.mk === null ? '' : r.mk === 0 ? ', while the S&P 500 was flat' : `, while the S&P 500 ${r.mk > 0 ? 'rose' : 'fell'} ${Math.abs(r.mk)}%`;
    return `The stock ${move} ${dayLabel(r.d)}${market}.`;
  }

  // The watchlist: companies followed but not held, each with what's new, its latest big day
  // and what was out then, its next date and a recent report.
  //   watched: symbols in the order they were added; held: a Set of watchlist symbols held
  function watchCards(data, watched, held, today) {
    const stories = Array.isArray(data && data.stories) ? data.stories : [];
    const events = Array.isArray(data && data.events) ? data.events : [];
    const days = Array.isArray(data && data.days) ? data.days : [];
    const list = [...new Set(watched || [])].filter(t => !held.has(t));
    const reports = new Map(earnings(data, new Set(list), today).map(e => [e.t, e]));
    return list.map((t, order) => {
      const own = stories
        .filter(s => s && s.t === t && ISO.test(String(s.d || '')) && s.d <= today && daysBetween(s.d, today) <= STORY_DAYS)
        .sort((a, b) => (Number(b.s) || 0) - (Number(a.s) || 0) || (a.d < b.d ? 1 : -1))
        .slice(0, STORIES_PER_CARD);
      const move = days.filter(d => d && d.t === t && ISO.test(String(d.d || '')) && d.d <= today && finite(d.m) !== null)
        .sort((a, b) => (a.d < b.d ? 1 : -1))[0] || null;
      const next = events.filter(e => e && e.t === t && ISO.test(String(e.d || '')) && e.d >= today)
        .sort((a, b) => (a.d < b.d ? -1 : 1))[0] || null;
      const report = reports.get(t) || null;
      const busy = own.length + (move ? 1 : 0) + (report ? 1 : 0);
      return { t, order, stories: own, move, next: next && Object.assign({ inDays: daysBetween(today, next.d) }, next), report, busy };
    }).sort((a, b) => (b.busy > 0) - (a.busy > 0) || a.order - b.order);
  }

  return { earnings, earningsWords, reactionWords, watchCards, versus, revenueVersus, daysBetween, RECENT_DAYS };
})();
