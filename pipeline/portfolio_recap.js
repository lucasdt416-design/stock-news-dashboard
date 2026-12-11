// Your portfolio: the morning recap. A few tap-through cards, like stories, on how your stocks did on
// the last trading day, the S&P 500 and Nasdaq-100, what's coming this week and one thing worth
// reading. Worked out here from prices the page already has; nothing about the holdings is sent.
// It can be shared as a picture or as text, and both leave dollar amounts out.
const RECAP_SEEN_KEY = 'stockpulse_recap_seen';
const RC = { cards: [], at: 0, paused: false, recap: null, opener: null, marketAsked: false };

function rcSeen() {
  try {
    const value = localStorage.getItem(RECAP_SEEN_KEY) || '';
    return /^\d{4}-\d{2}-\d{2}$/.test(value) ? value : '';
  } catch (e) { return ''; }
}

function rcBuild() {
  const rows = PF.holdings.map(h => ({ t: h.t, sh: h.sh, info: PF.info.get(h.t) }))
    .filter(r => r.info && r.info.status === 'ok');
  const unpricedExtra = PF.holdings.length - rows.length;
  const brief = typeof BRIEF !== 'undefined' && BRIEF.status === 'ok' && BRIEF.data
    ? PortfolioBrief.build(BRIEF.data, brHoldings(), '', brToday()) : null;
  const market = { spy: PF.info.get('SPY'), qqq: PF.info.get('QQQ') };
  const ok = info => (info && info.status === 'ok' ? info : null);
  const recap = PortfolioRecap.build(rows, { spy: ok(market.spy), qqq: ok(market.qqq) }, brief, brToday());
  recap.unpriced += unpricedExtra;
  return recap;
}

// The S&P 500 and Nasdaq-100 funds, asked for once. They're tickers, not holdings.
function rcAskMarket() {
  if (RC.marketAsked) return;
  RC.marketAsked = true;
  Promise.all(['SPY', 'QQQ'].map(t => pfInfo(t).catch(() => null))).then(() => rcRenderEntry());
}

function rcTone(x) {
  return !Number.isFinite(x) || Math.abs(x) < 0.0005 ? '' : x > 0 ? 'pos' : 'neg';
}

function rcMoney(x) {
  if (!Number.isFinite(x)) return '';
  return `${x > 0 ? '+' : x < 0 ? '−' : ''}${pfMoney(Math.abs(x))}`;
}

function rcEventWord(e) {
  const what = { results: 'earnings', dividend: 'dividend', filing: 'filing due', event: 'event' }[e.k] || 'event';
  return `${e.t} ${what}${e.est ? ' (expected)' : ''}`;
}

function rcWhen(e) {
  return e.inDays === 0 ? 'Today' : e.inDays === 1 ? 'Tomorrow' : PortfolioRecap.weekday(e.d);
}

// ---- The entry point on the Briefing tab -------------------------------------------------------

function rcRenderEntry() {
  const entry = document.getElementById('rcEntry');
  if (!entry) return;
  entry.hidden = PF.holdings.length === 0;
  if (entry.hidden) return;
  rcAskMarket();
  const recap = rcBuild();
  const fresh = recap.date && recap.date > rcSeen();
  document.getElementById('rcRing').classList.toggle('rc-new', Boolean(fresh));
  const sub = document.getElementById('rcOpenSub');
  sub.textContent = recap.counted
    ? `${PortfolioRecap.weekday(recap.date)} in a few taps${fresh ? ' · new' : ''}`
    : 'Waiting for prices…';
}

// ---- The cards ---------------------------------------------------------------------------------

function rcCards(recap) {
  const S = PortfolioRecap.signed;
  const cards = [];
  const big = (text, tone) => pfEl('p', { class: `rc-big ${tone || ''}`.trim(), text });
  const kicker = text => pfEl('p', { class: 'rc-kicker', text });
  const line = text => pfEl('p', { class: 'rc-line', text });

  if (recap.counted && recap.pct !== null) {
    const notes = [];
    if (recap.stale) notes.push(`${plural(recap.stale, 'holding', 'holdings')} had no price for that day.`);
    if (recap.unpriced) notes.push(`${plural(recap.unpriced, 'holding', 'holdings')} without a share count or price ${recap.unpriced === 1 ? 'isn’t' : 'aren’t'} counted.`);
    cards.push([
      kicker(`Your ${PortfolioRecap.weekday(recap.date)}`),
      big(S(recap.pct, 2), rcTone(recap.pct)),
      pfEl('p', { class: `rc-mid ${rcTone(recap.change)}`.trim(), text: `${rcMoney(recap.change)} on ${pfMoney(recap.value)}` }),
      line(PortfolioRecap.headline(recap)),
      notes.length ? pfEl('p', { class: 'rc-note', text: notes.join(' ') }) : null,
    ]);
  } else {
    cards.push([kicker('Your morning recap'), line('Your prices haven’t come in yet. The recap fills in once they do.')]);
  }

  if (recap.spy || recap.qqq) {
    const row = (name, fund, m) => pfEl('div', { class: 'rc-row' }, [
      pfEl('span', { class: 'rc-name' }, [name, pfEl('span', { class: 'rc-small', text: ` ${fund}` })]),
      pfEl('span', { class: `rc-pct ${rcTone(m.pct)}`.trim(), text: S(m.pct) }),
    ]);
    const other = [recap.spy, recap.qqq].filter(m => m && !m.sameDay && recap.date);
    cards.push([
      kicker('The market'),
      recap.spy ? row('S&P 500', 'SPY', recap.spy) : null,
      recap.qqq ? row('Nasdaq-100', 'QQQ', recap.qqq) : null,
      recap.vsSpy !== null ? line(recap.vsSpy >= 0.0005 ? `You beat the S&P 500 by ${(recap.vsSpy * 100).toFixed(1)} points.`
        : recap.vsSpy <= -0.0005 ? `You trailed the S&P 500 by ${(Math.abs(recap.vsSpy) * 100).toFixed(1)} points.` : 'You moved with the S&P 500.') : null,
      pfEl('p', { class: 'rc-note', text: `Measured by the SPY and QQQ funds, which track the two indexes.${other.length ? ' One of them was last priced on a different day.' : ''}` }),
    ]);
  }

  if (recap.up.length || recap.down.length) {
    const row = m => pfEl('div', { class: 'rc-row' }, [
      pfEl('span', { class: 'rc-name', text: m.t }),
      pfEl('span', { class: `rc-small ${rcTone(m.change)}`.trim(), text: rcMoney(m.change) }),
      pfEl('span', { class: `rc-pct ${rcTone(m.pct)}`.trim(), text: S(m.pct) }),
    ]);
    cards.push([
      kicker('What moved'),
      recap.up.length ? pfEl('p', { class: 'rc-label', text: 'Up' }) : null,
      ...recap.up.map(row),
      recap.down.length ? pfEl('p', { class: 'rc-label', text: 'Down' }) : null,
      ...recap.down.map(row),
    ]);
  }

  if (recap.coming.length) {
    cards.push([
      kicker('This week'),
      ...recap.coming.map(e => pfEl('div', { class: 'rc-row' }, [
        pfEl('span', { class: 'rc-when', text: rcWhen(e) }),
        pfEl('span', { class: 'rc-name', text: rcEventWord(e) }),
      ])),
    ]);
  }

  if (recap.story) {
    const href = brHttp(recap.story.u);
    cards.push([
      kicker(`Worth reading · ${recap.story.t}`),
      pfEl('p', { class: 'rc-headline', text: recap.story.h }),
      recap.story.why ? line(recap.story.why.length > 200 ? recap.story.why.slice(0, 199) + '…' : recap.story.why) : null,
      href ? pfEl('a', { class: 'rc-action', href, target: '_blank', rel: 'noopener noreferrer', text: 'Read it' }) : null,
    ]);
  }

  cards.push([
    kicker('That’s your morning'),
    line('It updates each morning with the latest closing prices.'),
    pfEl('div', { class: 'rc-actions' }, [
      pfEl('button', { type: 'button', class: 'rc-action', data: { click: 'rcShareImage' }, text: 'Share as image' }),
      pfEl('button', { type: 'button', class: 'rc-action rc-quiet', data: { click: 'rcCopy' }, text: 'Copy as text' }),
      pfEl('button', { type: 'button', class: 'rc-action rc-quiet', data: { click: 'rcClose' }, text: 'Done' }),
    ]),
    pfEl('p', { class: 'rc-note', text: 'The image and text show percentages and tickers, never dollar amounts.' }),
  ]);
  return cards;
}

// ---- The viewer --------------------------------------------------------------------------------

function rcShow() {
  const card = document.getElementById('rcCard');
  card.replaceChildren(...RC.cards[RC.at].filter(Boolean));
  const bars = document.getElementById('rcBars');
  bars.replaceChildren(...RC.cards.map((_, i) => pfEl('span', {
    class: 'rc-bar' + (i < RC.at ? ' rc-done' : i === RC.at ? ' rc-live' : ''),
  }, [pfEl('i')])));
  document.getElementById('rcCount').textContent = `${RC.at + 1} of ${RC.cards.length}`;
  rcSay('');
  document.getElementById('rcPrev').disabled = RC.at === 0;
  document.getElementById('rcNext').disabled = RC.at === RC.cards.length - 1;
}

function rcGo(step) {
  const next = RC.at + step;
  if (next < 0 || next >= RC.cards.length) return;
  RC.at = next;
  rcShow();
}

function rcSetPaused(paused) {
  RC.paused = paused;
  document.getElementById('rcView').classList.toggle('rc-paused', paused);
  const button = document.getElementById('rcPause');
  button.textContent = paused ? 'Play' : 'Pause';
  button.setAttribute('aria-pressed', String(paused));
}

function rcOpen() {
  RC.recap = rcBuild();
  RC.cards = rcCards(RC.recap);
  RC.at = 0;
  RC.opener = document.activeElement;
  const view = document.getElementById('rcView');
  view.hidden = false;
  document.documentElement.classList.add('rc-lock');
  rcSetPaused(false);
  rcShow();
  document.getElementById('rcClose').focus();
  if (RC.recap.date) {
    try { localStorage.setItem(RECAP_SEEN_KEY, RC.recap.date); } catch (e) { /* only the "new" dot is lost */ }
  }
  rcRenderEntry();
}

function rcClose() {
  const view = document.getElementById('rcView');
  if (view.hidden) return;
  view.hidden = true;
  document.documentElement.classList.remove('rc-lock');
  document.getElementById('rcCard').replaceChildren();
  if (RC.opener && typeof RC.opener.focus === 'function') RC.opener.focus();
}

function rcSay(text) {
  const say = document.getElementById('rcSay');
  say.textContent = text;
  say.hidden = !text;
}

async function rcCopy() {
  try {
    await navigator.clipboard.writeText(PortfolioRecap.asText(RC.recap));
    rcSay('Copied. It has percentages and tickers, no dollar amounts.');
  } catch (e) {
    rcSay('Your browser wouldn’t let the page copy. Nothing was copied.');
  }
}

// ---- Share as image: a 1080 x 1920 picture, the size of a phone story ----------------------------

function rcDraw(recap) {
  const canvas = document.createElement('canvas');
  canvas.width = 1080;
  canvas.height = 1920;
  const g = canvas.getContext && canvas.getContext('2d');
  if (!g) return null;
  const S = PortfolioRecap.signed;
  const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
  const GREEN = '#34c759';
  const RED = '#ff5a52';
  const color = x => (rcTone(x) === 'pos' ? GREEN : rcTone(x) === 'neg' ? RED : '#e5e7eb');
  const bg = g.createLinearGradient(0, 0, 0, 1920);
  bg.addColorStop(0, '#0b1220');
  bg.addColorStop(1, '#1f2a44');
  g.fillStyle = bg;
  g.fillRect(0, 0, 1080, 1920);
  g.textBaseline = 'alphabetic';
  const text = (s, x, y, size, weight, fill, align) => {
    g.font = `${weight} ${size}px ${FONT}`;
    g.fillStyle = fill;
    g.textAlign = align || 'left';
    g.fillText(s, x, y, 1080 - 2 * 96);
  };
  text('StockPulse', 96, 180, 44, 700, '#93c5fd');
  text(`Morning recap · ${recap.date ? PortfolioRecap.weekday(recap.date) : ''}`, 96, 240, 36, 500, '#cbd5e1');
  let y = 560;
  if (recap.counted && recap.pct !== null) {
    text('My stocks', 96, y - 150, 44, 600, '#cbd5e1');
    text(S(recap.pct, 2), 96, y, 200, 800, color(recap.pct));
  } else {
    text('Prices not in yet', 96, y, 80, 700, '#e5e7eb');
  }
  y += 160;
  [['S&P 500', recap.spy], ['Nasdaq-100', recap.qqq]].forEach(([name, m]) => {
    if (!m) return;
    text(name, 96, y, 56, 600, '#e5e7eb');
    text(S(m.pct), 984, y, 56, 700, color(m.pct), 'right');
    y += 96;
  });
  y += 60;
  const movers = recap.up.concat(recap.down).slice(0, 6);
  if (movers.length) {
    text('What moved', 96, y, 40, 600, '#94a3b8');
    y += 90;
    movers.forEach(m => {
      text(m.t, 96, y, 64, 700, '#f8fafc');
      text(S(m.pct), 984, y, 64, 700, color(m.pct), 'right');
      y += 104;
    });
  }
  text('Percentages only. Not investment advice.', 96, 1800, 30, 400, '#94a3b8');
  return canvas;
}

async function rcShareImage() {
  const canvas = rcDraw(RC.recap);
  if (!canvas) { rcSay('Your browser can’t make the picture. “Copy as text” still works.'); return; }
  const blob = await new Promise(resolve => canvas.toBlob(resolve, 'image/png'));
  if (!blob) { rcSay('Your browser can’t make the picture. “Copy as text” still works.'); return; }
  const name = `stockpulse-recap-${RC.recap.date || brToday()}.png`;
  try {
    const file = new File([blob], name, { type: 'image/png' });
    if (navigator.canShare && navigator.canShare({ files: [file] })) {
      await navigator.share({ files: [file], title: 'My morning recap' });
      rcSay('Shared.');
      return;
    }
  } catch (e) {
    if (e && e.name === 'AbortError') { rcSay('Not shared.'); return; }
  }
  const link = pfEl('a', { href: URL.createObjectURL(blob), download: name });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  rcSay('Saved the picture. Post it to a story from your photos.');
}

// ---- Wiring ------------------------------------------------------------------------------------

Object.assign(PAGE_ACTIONS.click, {
  rcOpen: () => rcOpen(),
  rcClose: () => rcClose(),
  rcNext: () => rcGo(1),
  rcPrev: () => rcGo(-1),
  rcPause: () => rcSetPaused(!RC.paused),
  rcCopy: () => rcCopy(),
  rcShareImage: () => rcShareImage(),
});

// The live bar's fill animation ending moves to the next card. With reduced motion there is no
// animation, so nothing moves on its own.
document.addEventListener('animationend', event => {
  if (!event.target.closest || !event.target.closest('#rcBars .rc-live')) return;
  if (!RC.paused && RC.at < RC.cards.length - 1) rcGo(1);
});

document.addEventListener('keydown', event => {
  const view = document.getElementById('rcView');
  if (!view || view.hidden) return;
  if (event.key === 'Escape') { event.preventDefault(); rcClose(); }
  else if (event.key === 'ArrowRight') { event.preventDefault(); rcGo(1); }
  else if (event.key === 'ArrowLeft') { event.preventDefault(); rcGo(-1); }
  else if (event.key === 'Tab') {
    // Keep focus inside the recap while it's open.
    const items = [...view.querySelectorAll('button:not([disabled]), a[href]')];
    if (!items.length) return;
    const first = items[0];
    const last = items[items.length - 1];
    if (event.shiftKey && document.activeElement === first) { event.preventDefault(); last.focus(); }
    else if (!event.shiftKey && document.activeElement === last) { event.preventDefault(); first.focus(); }
    else if (!view.contains(document.activeElement)) { event.preventDefault(); first.focus(); }
  }
});

document.addEventListener('visibilitychange', () => {
  const view = document.getElementById('rcView');
  if (view && !view.hidden && document.hidden) rcSetPaused(true);
});

PF.listeners.push(rcRenderEntry);
