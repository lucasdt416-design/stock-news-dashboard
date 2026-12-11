// The earnings recap in the Briefing, and the watchlist: companies someone follows but doesn't
// hold. The watchlist is the same list as "Following" on the news pages (stockpulse_follow), so
// following a company anywhere on the site puts it here. Like the rest of the Briefing it reads
// data/brief.json, the same static file for everyone, and nothing about the list leaves this
// browser.
const WATCH = { adding: false };

function wlHeldCompanies() {
  return new Set(PF.holdings.map(h => pfCompany(h.t)).filter(Boolean));
}

function wlWatched() {
  return followState().symbols.filter(t => KNOWN_SYMBOLS.has(t));
}

function wlDayWords(iso) {
  const gap = PortfolioWatch.daysBetween(iso, brToday());
  if (gap === 0) return 'today';
  if (gap === 1) return 'yesterday';
  return `on ${pfDay(iso)}`;
}

function wlWhen(e) {
  const at = { bmo: ' before the open', amc: ' after the close', dmh: ' during the day' }[e.hr] || '';
  return `Reported ${wlDayWords(e.d)}${at}.`;
}

function wlEarningsRow(e) {
  const tone = e.epsVerdict === 'beat' ? 'pos' : e.epsVerdict === 'missed' ? 'neg' : '';
  const label = { beat: 'Beat', missed: 'Missed', matched: 'Matched' }[e.epsVerdict] || 'Reported';
  return pfEl('li', { class: 'br-result' }, [
    pfEl('p', { class: 'br-meta' }, [
      pfEl('a', { class: 'br-ticker', href: companyHref(e.t), text: e.t }),
      pfEl('span', { class: 'br-verdict ' + tone, text: label }),
      pfEl('span', { text: wlWhen(e) }),
    ]),
    pfEl('p', { class: 'br-why', text: [PortfolioWatch.earningsWords(e), PortfolioWatch.reactionWords(e, wlDayWords)].filter(Boolean).join(' ') }),
  ]);
}

// The Briefing's "Earnings results": reports from the past two weeks by companies held.
function wlRenderEarnings() {
  const wrap = document.getElementById('brResultsWrap');
  if (!wrap) return;
  const ok = BRIEF.status === 'ok' && PF.holdings.length > 0;
  const list = ok ? PortfolioWatch.earnings(BRIEF.data, wlHeldCompanies(), brToday()) : [];
  wrap.hidden = list.length === 0;
  document.getElementById('brResults').replaceChildren(...list.map(wlEarningsRow));
}

function wlCard(card) {
  const name = pfShortName(card.t);
  const lines = [];
  if (card.report) lines.push(pfEl('p', { class: 'wl-line' }, [
    pfEl('strong', { text: 'Results. ' }),
    `${wlWhen(card.report)} ${PortfolioWatch.earningsWords(card.report)} ${PortfolioWatch.reactionWords(card.report, wlDayWords)}`.trim(),
  ]));
  if (card.move) {
    const m = card.move;
    const verdict = BR_VERDICT[m.v] ? ` ${BR_VERDICT[m.v]}` : '';
    const href = brHttp(m.wu);
    lines.push(pfEl('p', { class: 'wl-line' }, [
      pfEl('strong', { text: 'Big day. ' }),
      pfEl('span', { class: m.m >= 0 ? 'pos' : 'neg', text: `${m.m >= 0 ? '+' : '−'}${Math.abs(m.m)}%` }),
      ` ${wlDayWords(m.d)}${verdict}.`,
      m.w ? ' Out that day: ' : '',
      m.w ? (href ? pfEl('a', { href, target: '_blank', rel: 'noopener noreferrer', text: m.w }) : m.w) : '',
    ]));
  }
  card.stories.forEach(s => {
    const href = brHttp(s.u);
    lines.push(pfEl('p', { class: 'wl-line' }, [
      pfEl('strong', { text: `${BR_KIND[s.k] || 'News'}, ${pfDay(s.d)}. ` }),
      href ? pfEl('a', { href, target: '_blank', rel: 'noopener noreferrer', text: s.h }) : s.h,
    ]));
  });
  if (card.next) {
    const when = card.next.inDays === 0 ? 'today' : card.next.inDays === 1 ? 'tomorrow' : pfDay(card.next.d);
    lines.push(pfEl('p', { class: 'wl-line wl-next', text: `Next: ${(BR_EVENT[card.next.k] || 'Event').toLowerCase()} ${when}${card.next.est ? ' (estimated)' : ''}.` }));
  }
  if (!lines.length) lines.push(pfEl('p', { class: 'wl-line wl-quiet', text: 'Nothing new this week.' }));
  return pfEl('li', { class: 'wl-card' }, [
    pfEl('div', { class: 'wl-head' }, [
      pfEl('a', { class: 'br-ticker', href: companyHref(card.t), text: card.t }),
      pfEl('span', { class: 'wl-name', text: name !== card.t ? name : '' }),
      pfEl('button', { type: 'button', class: 'pf-link wl-remove', 'data-click': 'wlRemove', 'data-ticker': card.t, 'aria-label': `Stop watching ${card.t}`, text: 'Remove' }),
    ]),
    ...lines,
  ]);
}

function wlRender() {
  const box = document.getElementById('pfWatch');
  if (!box) return;
  box.hidden = PF.holdings.length === 0;
  if (box.hidden) return;
  if (BRIEF.status === 'idle') brLoad();
  const held = wlHeldCompanies();
  const watched = wlWatched();
  const notHeld = watched.filter(t => !held.has(t));
  const lead = document.getElementById('pfWatchLead');
  const list = document.getElementById('pfWatchList');
  if (!notHeld.length) {
    lead.textContent = 'Add companies you don’t own yet to see their news, big days and results here, next to your own.';
    list.replaceChildren();
  } else if (BRIEF.status !== 'ok') {
    lead.textContent = BRIEF.status === 'failed' ? 'The watchlist’s news couldn’t be loaded just now.' : 'Reading the latest stories…';
    list.replaceChildren();
  } else {
    const cards = PortfolioWatch.watchCards(BRIEF.data, notHeld, held, brToday());
    const busy = cards.filter(c => c.busy > 0).length;
    lead.textContent = busy
      ? `${plural(busy, 'company', 'companies')} on your watchlist ${busy === 1 ? 'has' : 'have'} news, a big day or results this week.`
      : 'Nothing new this week for the companies you’re watching.';
    list.replaceChildren(...cards.map(wlCard));
  }
  const heldNote = watched.length - notHeld.length;
  document.getElementById('pfWatchNote').textContent = 'This is the same list as Following on the news pages. It stays in this browser.'
    + (heldNote ? ` ${plural(heldNote, 'company you follow is', 'companies you follow are')} already in your holdings, so ${heldNote === 1 ? 'it shows' : 'they show'} in the Briefing above.` : '');
}

function wlAdd() {
  const input = document.getElementById('pfWatchTicker');
  const typed = String(input.value || '').trim();
  if (!typed) { pfSay('Type a ticker or company name to watch.', 'bad'); return; }
  const upper = typed.toUpperCase();
  let symbol = KNOWN_SYMBOLS.has(upper) ? upper : '';
  if (!symbol) {
    const lower = typed.toLowerCase();
    const hits = Object.keys(COMPANY_NAMES).filter(t => KNOWN_SYMBOLS.has(t) && String(COMPANY_NAMES[t]).toLowerCase().includes(lower));
    if (hits.length === 1) symbol = hits[0];
  }
  if (!symbol) {
    pfSay(`StockPulse doesn’t follow ${typed} yet, so there’s no news to watch for it. Pick a company from the list.`, 'bad');
    return;
  }
  if (wlHeldCompanies().has(symbol)) {
    pfSay(`You already hold ${symbol}, so it’s in the Briefing above.`, 'good');
    input.value = '';
    return;
  }
  if (followState().symbols.includes(symbol)) {
    pfSay(`${symbol} is already on your watchlist.`, 'good');
    input.value = '';
    return;
  }
  updateFollowState({ symbols: [...followState().symbols, symbol] });
  input.value = '';
  pfSay(`Watching ${symbol}. It’s also followed in Your feed now.`, 'good');
}

function wlRemove(ticker) {
  if (!followState().symbols.includes(ticker)) return;
  updateFollowState({ symbols: followState().symbols.filter(t => t !== ticker) });
  pfSay(`Stopped watching ${ticker}. It’s no longer followed in Your feed either.`, 'good');
}

function wlRenderAll() {
  wlRenderEarnings();
  wlRender();
}

PF.listeners.push(wlRenderAll);
BRIEF.after = wlRenderAll;
document.addEventListener('followchange', () => wlRender());
Object.assign(PAGE_ACTIONS.click, {
  wlAdd: () => wlAdd(),
  wlRemove: el => wlRemove(el.dataset.ticker),
});
document.addEventListener('keydown', event => {
  if (event.key === 'Enter' && event.target && event.target.id === 'pfWatchTicker') {
    event.preventDefault();
    wlAdd();
  }
});
