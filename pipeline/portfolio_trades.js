// The Returns tab: the trades someone logs, and what they actually made from them.
// The sums are in portfolio_trades_logic.js. Trades are kept in this browser (stockpulse_trades)
// and, for someone signed in, in their account along with the holdings (portfolio_account.js).
// Prices come from the same place as the holdings' prices; a trade's amounts are never sent anywhere
// but the signed-in person's own account.
const TRADES_KEY = 'stockpulse_trades';
const RT = { trades: [], dropped: 0, side: 'buy', showAll: false, saved: true, pending: null, gainsYear: 0 };
const RT_FIRST_ROWS = 8;

function rtToday() {
  const d = new Date();
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function rtLoad() {
  let text = null;
  try { text = localStorage.getItem(TRADES_KEY); } catch (e) { text = null; }
  const stored = PortfolioTrades.readStored(text, rtToday());
  RT.trades = stored.trades;
  RT.dropped = stored.dropped;
}

function rtSave() {
  try {
    if (RT.trades.length) localStorage.setItem(TRADES_KEY, PortfolioTrades.toStored(RT.trades));
    else localStorage.removeItem(TRADES_KEY);
    RT.saved = true;
  } catch (e) {
    RT.saved = false;
  }
  PF.onSave.forEach(fn => { try { fn(); } catch (e) { /* saving to the account is best effort */ } });
}

function rtSay(text, tone) {
  const box = document.getElementById('rtStatus');
  if (!box) return;
  box.textContent = text || '';
  box.className = 'pf-status' + (tone ? ` pf-status-${tone}` : '');
}

function rtSigned(amount) {
  if (!Number.isFinite(amount)) return '';
  return (amount > 0 ? '+' : amount < 0 ? '−' : '') + pfMoney(Math.abs(amount));
}

function rtTone(amount) {
  return amount > 0 ? 'pos' : amount < 0 ? 'neg' : '';
}

function rtPercent(fraction) {
  if (!Number.isFinite(fraction)) return '';
  const pct = Math.abs(fraction * 100);
  return (fraction > 0 ? '+' : fraction < 0 ? '−' : '') + pct.toFixed(pct < 10 ? 1 : 0) + '%';
}

// ---- Adding and removing trades -----------------------------------------------------------------

function rtSetSide(side) {
  RT.side = side === 'sell' ? 'sell' : 'buy';
  document.querySelectorAll('[data-click="rtSetSide"]').forEach(b => b.setAttribute('aria-pressed', String(b.dataset.side === RT.side)));
  document.getElementById('rtAmount').placeholder = RT.side === 'buy' ? 'Total paid, $' : 'Total received, $';
}

async function rtAddOne() {
  const tickerBox = document.getElementById('rtTicker');
  const dateBox = document.getElementById('rtDate');
  const sharesBox = document.getElementById('rtShares');
  const amountBox = document.getElementById('rtAmount');
  const found = await pfResolve(tickerBox.value);
  if (found.error) { rtSay(found.error, 'bad'); tickerBox.focus(); return; }
  const d = dateBox.value;
  if (!PortfolioTrades.realDay(d, rtToday())) { rtSay('Pick the day of the trade.', 'bad'); dateBox.focus(); return; }
  const sh = PortfolioInput.parseAmount(sharesBox.value);
  if (!(sh > 0) || sh >= 1e12) { rtSay('Shares has to be a number above zero.', 'bad'); sharesBox.focus(); return; }
  const amt = PortfolioInput.parseAmount(amountBox.value);
  if (!(amt > 0) || amt >= 1e12) {
    rtSay(RT.side === 'buy' ? 'Put in the total you paid, in dollars.' : 'Put in the total you got, in dollars.', 'bad');
    amountBox.focus();
    return;
  }
  if (RT.trades.length >= PortfolioTrades.MAX_TRADES) { rtSay(`The limit is ${PortfolioTrades.MAX_TRADES.toLocaleString('en-US')} trades.`, 'bad'); return; }
  const trade = PortfolioTrades.cleanTrade({ id: PortfolioTrades.newId(), t: found.ticker, side: RT.side, d, sh, amt }, rtToday());
  if (!trade) { rtSay('That trade couldn’t be read.', 'bad'); return; }
  RT.trades = PortfolioTrades.clean(RT.trades.concat([trade]), rtToday()).trades;
  rtSave();
  tickerBox.value = '';
  sharesBox.value = '';
  amountBox.value = '';
  rtSay(`Added: ${RT.side === 'buy' ? 'bought' : 'sold'} ${pfShares(sh)} ${trade.t} on ${pfDay(d)}.`, 'good');
  rtRender();
  tickerBox.focus();
}

function rtRemoveOne(id) {
  const gone = RT.trades.find(t => t.id === id);
  RT.trades = RT.trades.filter(t => t.id !== id);
  rtSave();
  if (gone) rtSay(`Removed the ${gone.t} ${gone.side} on ${pfDay(gone.d)}.`, 'good');
  rtRender();
}

function rtRemoveAll() {
  if (!RT.trades.length) return;
  if (!window.confirm(`Remove all ${RT.trades.length} trades? Your holdings stay as they are.`)) return;
  RT.trades = [];
  rtSave();
  rtSay('All trades were removed.', 'good');
  rtRender();
}

function rtReadFile(input) {
  const file = input.files && input.files[0];
  input.value = '';
  if (!file) return;
  if (file.size > 1024 * 1024) { rtSay('That file is too big. The limit is 1 MB.', 'bad'); return; }
  const reader = new FileReader();
  reader.onload = () => {
    const text = String(reader.result || '');
    const delimiter = text.split('\n').slice(0, 15).join('\n').split('\t').length > text.split('\n').slice(0, 15).join('\n').split(',').length ? '\t' : ',';
    const out = PortfolioTrades.fromTable(PortfolioInput.parseCsv(text, delimiter), PortfolioInput.normalizeTicker, rtToday());
    if (out.error) { rtSay(out.error, 'bad'); return; }
    RT.pending = out;
    rtRenderPreview();
  };
  reader.onerror = () => rtSay('That file couldn’t be read.', 'bad');
  reader.readAsText(file);
}

function rtRenderPreview() {
  const box = document.getElementById('rtPreview');
  const p = RT.pending;
  box.hidden = !p;
  box.replaceChildren();
  if (!p) return;
  const buys = p.trades.filter(t => t.side === 'buy').length;
  const sells = p.trades.length - buys;
  const parts = [`Found ${plural(buys, 'buy', 'buys')} and ${plural(sells, 'sale', 'sales')}`];
  if (p.trades.length) parts.push(`from ${pfDay(p.trades[0].d)} to ${pfDay(p.trades[p.trades.length - 1].d)}`);
  box.append(pfEl('p', { class: 'pf-lead', text: parts.join(' ') + '.' }));
  const notes = [];
  if (p.skipped) notes.push(`${plural(p.skipped, 'row', 'rows')} that weren’t buys or sales (dividends, deposits, fees) were left out.`);
  if (p.unread.length) notes.push(`${plural(p.unread.length, 'line', 'lines')} couldn’t be read:`);
  if (notes.length) box.append(pfEl('p', { class: 'pf-note', text: notes.join(' ') }));
  if (p.unread.length) {
    box.append(pfEl('ul', { class: 'pf-preview-unread' }, p.unread.slice(0, 20).map(u => pfEl('li', { class: 'pf-note', text: `${u.text} (${u.reason})` }))));
  }
  if (RT.trades.length) box.append(pfEl('p', { class: 'pf-note', text: `These replace the ${plural(RT.trades.length, 'trade', 'trades')} already here.` }));
  box.append(pfEl('div', { class: 'pf-more-ways' }, [
    p.trades.length ? pfEl('button', { type: 'button', class: 'setup-yes', data: { click: 'rtAcceptPreview' }, text: `Use these ${plural(p.trades.length, 'trade', 'trades')}` }) : null,
    pfEl('button', { type: 'button', class: 'pf-link', data: { click: 'rtCancelPreview' }, text: 'Cancel' }),
  ]));
}

function rtAcceptPreview() {
  if (!RT.pending) return;
  RT.trades = PortfolioTrades.clean(RT.pending.trades, rtToday()).trades;
  RT.pending = null;
  rtSave();
  rtRenderPreview();
  rtSay(`Imported ${plural(RT.trades.length, 'trade', 'trades')}.`, 'good');
  rtRender();
}

// The holdings list becomes what the trades say is held. Hand-set sectors are kept.
function rtUseAsHoldings() {
  const next = PortfolioTrades.holdingsFromTrades(RT.trades);
  if (!window.confirm(`Replace your holdings list with the ${plural(next.length, 'holding', 'holdings')} your trades add up to?`)) return;
  const sectors = new Map(PF.holdings.filter(h => h.sector).map(h => [h.t, h.sector]));
  PF.holdings = next.slice(0, PortfolioInput.MAX_HOLDINGS).map(h => Object.assign(h, { sector: sectors.get(h.t) || null }));
  pfChanged();
  pfPriceAll();
  rtSay('Your holdings now match your trades.', 'good');
}

// ---- Drawing ------------------------------------------------------------------------------------

function rtTile(label, value, tone, detail) {
  return pfEl('div', { class: 'pf-tile' }, [
    pfEl('dt', { class: 'pf-tile-label', text: label }),
    pfEl('dd', { class: 'pf-tile-value' + (tone ? ' ' + tone : ''), text: value }),
    detail ? pfEl('dd', { class: 'pf-tile-detail', text: detail }) : null,
  ]);
}

function rtPrices() {
  const prices = {};
  let loading = false;
  PortfolioTrades.positions(RT.trades).filter(p => p.shares > 0).forEach(p => {
    const info = PF.info.get(p.t);
    if (!info) { loading = true; pfInfo(p.t).then(() => rtRender()); return; }
    if (info.status === 'loading') { loading = true; return; }
    if (info.status === 'ok' && info.price) prices[p.t] = info.price;
  });
  return { prices, loading };
}

function rtSpy() {
  const info = PF.info.get(PF_SPY);
  if (info && info.status === 'ok' && info.months) return info;
  if (!info || info.status !== 'failed') pfInfo(PF_SPY, true).then(() => rtRender());
  return null;
}

function rtRenderResult() {
  const result = document.getElementById('rtResult');
  const lead = document.getElementById('rtLead');
  if (!RT.trades.length) { result.hidden = true; lead.hidden = false; return; }
  lead.hidden = true;
  const { prices, loading } = rtPrices();
  const spy = rtSpy();
  const s = PortfolioTrades.summarize(RT.trades, prices, spy, rtToday());
  result.hidden = false;

  const label = document.getElementById('rtLabel');
  const value = document.getElementById('rtValue');
  const rate = document.getElementById('rtRate');
  const spyLine = document.getElementById('rtSpy');
  label.textContent = `Since your first trade on ${pfDay(s.first)}, you’ve made`;
  if (s.gain === null) {
    value.textContent = loading ? '…' : '—';
    value.className = 'pf-hero-value';
    rate.textContent = loading ? 'Getting prices…' : `Couldn’t get a price for ${s.missing.join(', ')}, so there’s no total yet.`;
  } else {
    value.textContent = rtSigned(s.gain);
    value.className = 'pf-hero-value ' + rtTone(s.gain);
    const bits = [`${rtPercent(s.pct)} on ${pfMoney(s.putIn)} put in`];
    if (s.rate !== null) bits.push(`${rtPercent(s.rate)} a year`);
    rate.textContent = bits.join(', which is ') + '.';
  }
  spyLine.replaceChildren();
  spyLine.hidden = false;
  if (s.spy && s.spy.worth !== undefined) {
    const diff = s.gain - s.spy.gain;
    spyLine.append(`The same money in the S&P 500 would have made ${rtSigned(s.spy.gain)}${s.spy.rate !== null ? ` (${rtPercent(s.spy.rate)} a year)` : ''}. `,
      pfEl('span', { class: rtTone(diff), text: Math.abs(diff) < 0.5 ? 'About the same as yours.' : `You’re ${pfMoney(Math.abs(diff))} ${diff > 0 ? 'ahead' : 'behind'}.` }));
  } else if (s.spy && s.spy.error === 'outgrew') {
    spyLine.textContent = 'You’ve taken out more than the same money in the S&P 500 would have been worth, so there’s no fair comparison.';
  } else if (s.spy && s.spy.error === 'tooEarly') {
    spyLine.textContent = 'Your first trade is older than the S&P 500 prices we have, so there’s no comparison.';
  } else spyLine.hidden = true;

  const tiles = document.getElementById('rtTiles');
  tiles.replaceChildren(
    rtTile('Put in', pfMoney(s.putIn), '', plural(RT.trades.filter(t => t.side === 'buy').length, 'buy', 'buys')),
    rtTile('Taken out', pfMoney(s.takenOut), '', plural(RT.trades.filter(t => t.side === 'sell').length, 'sale', 'sales')),
    rtTile('Worth now', s.gain === null ? '—' : pfMoney(s.worth), '', s.endDay ? `Prices from ${pfDay(s.endDay)}` : ''),
    rtTile('Made on sales', rtSigned(s.realized), rtTone(s.realized), 'Against average cost'),
  );

  const rows = document.getElementById('rtRows');
  rows.replaceChildren();
  if (s.rows.length) {
    rows.append(pfEl('table', { class: 'wi-table pf-gain-table' }, [
      pfEl('thead', {}, [pfEl('tr', {}, ['Stock', 'Shares now', 'Worth now', 'Made so far'].map(h => pfEl('th', { scope: 'col', text: h })))]),
      pfEl('tbody', {}, s.rows.map(r => pfEl('tr', {}, [
        pfEl('th', { scope: 'row', text: r.t }),
        pfEl('td', { text: r.shares > 0 ? pfShares(r.shares) : 'Sold' }),
        pfEl('td', { text: r.value === null ? '—' : r.shares > 0 ? pfMoney(r.value) : '' }),
        pfEl('td', { class: r.gain === null ? '' : 'pf-gain ' + rtTone(r.gain), text: r.gain === null ? '—' : rtSigned(r.gain) }),
      ]))),
    ]));
  }

  const notes = [];
  if (s.oversold.length) notes.push(`Your trades sell more ${s.oversold.join(', ')} than they buy. Add the missing buys; until then the extra shares aren’t counted.`);
  notes.push('“Made” counts what you hold now and what you took out, less what you put in. The yearly rate weighs each amount by how long it was invested, and shows once your first trade is a year old.');
  notes.push('The S&P 500 side buys and sells the SPY fund for the same amounts at the month-end close before each trade, with dividends reinvested; your side counts only the trades you logged.');
  document.getElementById('rtNote').textContent = notes.join(' ');
}

function rtRenderMatch() {
  const box = document.getElementById('rtMatch');
  const diff = RT.trades.length ? PortfolioTrades.differences(RT.trades, PF.holdings) : [];
  box.hidden = diff.length === 0;
  if (!diff.length) return;
  const words = diff.slice(0, 3).map(d => `${d.t} (${pfShares(d.trades)} from trades, ${pfShares(d.holdings)} in holdings)`);
  document.getElementById('rtMatchNote').textContent =
    `Your trades and your holdings list don’t match for ${words.join(', ')}${diff.length > 3 ? ` and ${diff.length - 3} more` : ''}.`;
}

function rtRenderList() {
  const list = document.getElementById('rtList');
  const newest = RT.trades.slice().reverse();
  const shown = RT.showAll || newest.length <= RT_FIRST_ROWS + 1 ? newest : newest.slice(0, RT_FIRST_ROWS);
  list.replaceChildren(...shown.map(t => pfEl('li', { class: 'rt-row' }, [
    pfEl('span', { class: 'rt-day', text: pfDay(t.d) }),
    pfEl('span', { class: 'rt-what' }, [pfEl('strong', { text: t.side === 'buy' ? 'Bought ' : 'Sold ' }), `${pfShares(t.sh)} ${t.t}`]),
    pfEl('span', { class: 'rt-amount', text: (t.side === 'buy' ? '−' : '+') + pfMoney(t.amt) }),
    pfEl('button', { type: 'button', class: 'pf-link', data: { click: 'rtRemoveOne', id: t.id }, 'aria-label': `Remove the ${t.t} ${t.side} on ${pfDay(t.d)}`, text: 'Remove' }),
  ])));
  const more = document.getElementById('rtShowAll');
  more.hidden = newest.length <= RT_FIRST_ROWS + 1;
  more.textContent = RT.showAll ? 'Show fewer' : `Show all ${newest.length}`;
  document.getElementById('rtRemoveAll').hidden = !RT.trades.length;
  const dropped = document.getElementById('rtDropped');
  dropped.hidden = !RT.dropped;
  dropped.textContent = RT.dropped ? `${plural(RT.dropped, 'saved trade', 'saved trades')} couldn’t be read and ${RT.dropped === 1 ? 'was' : 'were'} left out.` : '';
}

// ---- Gains and losses by year -------------------------------------------------------------------

function rtRenderGains() {
  const box = document.getElementById('rtGains');
  if (!box) return;
  const years = PortfolioTrades.gainsByYear(RT.trades);
  box.hidden = !years.length;
  if (!years.length) return;
  if (!years.some(y => y.year === RT.gainsYear)) RT.gainsYear = years[0].year;
  const year = years.find(y => y.year === RT.gainsYear);
  document.getElementById('rtGainsYears').replaceChildren(...years.map(y => pfEl('button', {
    type: 'button', 'aria-pressed': String(y.year === year.year), data: { click: 'rtGainsYear', year: String(y.year) }, text: String(y.year),
  })));
  document.getElementById('rtGainsLead').textContent =
    `In ${year.year} you made ${plural(year.sales.length, 'sale', 'sales')} for ${pfMoney(year.proceeds)}. ` +
    (year.gain >= 0 ? `That’s a gain of ${pfMoney(year.gain)}` : `That’s a loss of ${pfMoney(-year.gain)}`) +
    ` on an average cost of ${pfMoney(year.cost)}.`;
  document.getElementById('rtGainsRows').replaceChildren(...year.sales.slice().reverse().map(sale => pfEl('li', { class: 'rt-row' }, [
    pfEl('span', { class: 'rt-day', text: pfDay(sale.d) }),
    pfEl('span', { class: 'rt-what' }, [pfEl('strong', { text: sale.t }), ` ${pfShares(sale.sh)} ${sale.sh === 1 ? 'share' : 'shares'} sold for ${pfMoney(sale.proceeds)}, average cost ${pfMoney(sale.cost)}`,
      sale.partial ? pfEl('span', { class: 'rt-day', text: ' (more than the trades show held; only those are counted)' }) : null]),
    pfEl('span', { class: `rt-amount ${rtTone(sale.gain)}`, text: rtSigned(sale.gain) }),
  ])));
}

function rtDownloadGains() {
  const year = PortfolioTrades.gainsByYear(RT.trades).find(y => y.year === RT.gainsYear);
  if (!year) return;
  const blob = new Blob([PortfolioTrades.gainsCsv(year)], { type: 'text/csv;charset=utf-8' });
  const link = pfEl('a', { href: URL.createObjectURL(blob), download: `stockpulse-gains-${year.year}.csv` });
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(link.href), 1000);
}

function rtRender() {
  if (!document.getElementById('rtResult')) return;
  rtRenderResult();
  rtRenderMatch();
  rtRenderList();
  rtRenderGains();
}

Object.assign(PAGE_ACTIONS.click, {
  rtSetSide: el => rtSetSide(el.dataset.side),
  rtAddOne: () => rtAddOne(),
  rtRemoveOne: el => rtRemoveOne(el.dataset.id),
  rtRemoveAll: () => rtRemoveAll(),
  rtPickFile: () => document.getElementById('rtFile').click(),
  rtAcceptPreview: () => rtAcceptPreview(),
  rtCancelPreview: () => { RT.pending = null; rtRenderPreview(); },
  rtUseAsHoldings: () => rtUseAsHoldings(),
  rtShowAll: () => { RT.showAll = !RT.showAll; rtRenderList(); },
  rtGainsYear: el => { RT.gainsYear = Number(el.dataset.year); rtRenderGains(); },
  rtDownloadGains: () => rtDownloadGains(),
});
Object.assign(PAGE_ACTIONS.change, { rtReadFile: el => rtReadFile(el) });

document.addEventListener('keydown', event => {
  if (event.key === 'Enter' && event.target.closest && event.target.closest('#rtAddRow')) { event.preventDefault(); rtAddOne(); }
});

window.addEventListener('storage', event => {
  if (event.key !== TRADES_KEY) return;
  rtLoad();
  rtRender();
});

PF.listeners.push(rtRender);

document.addEventListener('DOMContentLoaded', () => {
  rtLoad();
  const date = document.getElementById('rtDate');
  if (date) date.max = rtToday();
  rtSetSide('buy');
  rtRender();
});
