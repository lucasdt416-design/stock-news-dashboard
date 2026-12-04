// Compare (site/compare.html): up to four companies side by side. Which ones sit in the link
// (compare.html?t=NVDA,AMD), so a comparison can be bookmarked or sent as it is.
const QuickCompare = (() => {
  const L = QuickLogic;
  const MAX = 4;
  const PAIRS = [['NVDA', 'AMD', 'INTC'], ['AAPL', 'MSFT', 'GOOGL'], ['KO', 'PEP'], ['JPM', 'BAC', 'WFC'], ['XOM', 'CVX'], ['AMZN', 'WMT', 'COST']];
  const root = document.getElementById('qcRoot');
  if (!root) return null;
  let data = { d: '', c: {}, spy: [] };
  let picked = [];

  function fromUrl() {
    const raw = new URLSearchParams(window.location.search).get('t') || '';
    return [...new Set(raw.split(',').map(s => s.trim().toUpperCase()).filter(s => KNOWN_SYMBOLS.has(s)))].slice(0, MAX);
  }
  function toUrl() {
    const q = picked.length ? '?t=' + picked.map(encodeURIComponent).join(',') : '';
    try { history.replaceState(null, '', window.location.pathname + q); } catch (e) { /* the link just won't update */ }
    document.title = picked.length ? `Compare ${picked.join(', ')} — StockPulse` : 'Compare — StockPulse';
  }
  const rec = s => Quick.record(data, s);

  function add(sym) {
    const s = String(sym || '').toUpperCase();
    if (!KNOWN_SYMBOLS.has(s)) return false;
    if (picked.includes(s)) { Quick.toast(`${s} is already here`); return false; }
    if (picked.length >= MAX) { Quick.toast(`Up to ${MAX} at a time. Remove one first.`); return false; }
    picked.push(s);
    paint();
    return true;
  }
  function remove(sym) {
    picked = picked.filter(s => s !== sym);
    paint();
  }

  function chips() {
    document.getElementById('qcChips').innerHTML = picked.map((s, i) => `
      <span class="qc-chip qc-s${i + 1}"><span class="qc-swatch" aria-hidden="true"></span><a href="${escapeHtml(companyHref(s))}">${escapeHtml(s)}</a>
      <button type="button" class="qc-remove" data-remove="${escapeHtml(s)}" aria-label="Remove ${escapeHtml(s)}">×</button></span>`).join('');
    const input = document.getElementById('qcAdd');
    input.disabled = picked.length >= MAX;
    input.placeholder = picked.length >= MAX ? `Up to ${MAX} at a time` : (picked.length ? 'Add another company' : 'Add a company: ticker or name');
  }

  function suggestions() {
    const box = document.getElementById('qcSuggest');
    let ideas = [];
    if (picked.length) {
      const pe = (rec(picked[0]).pe || []).filter(s => KNOWN_SYMBOLS.has(s) && !picked.includes(s));
      ideas = pe.slice(0, MAX - picked.length).map(s => ({ label: `+ ${s}`, sub: COMPANY_NAMES[s] || s, add: [s] }));
    } else {
      ideas = PAIRS.map(p => p.filter(s => KNOWN_SYMBOLS.has(s))).filter(p => p.length > 1)
        .slice(0, 4).map(p => ({ label: p.join(' vs '), sub: '', add: p }));
    }
    box.hidden = !ideas.length || picked.length >= MAX;
    box.innerHTML = ideas.length ? `<span class="qc-suggest-label">${picked.length ? 'Its peers:' : 'Try:'}</span>` + ideas.map((x, i) =>
      `<button type="button" class="chip qc-idea" data-idea="${i}"${x.sub ? ` title="${escapeHtml(x.sub)}"` : ''}>${escapeHtml(x.label)}</button>`).join('') : '';
    box.querySelectorAll('.qc-idea').forEach(btn => btn.addEventListener('click', () => {
      ideas[Number(btn.dataset.idea)].add.forEach(s => { if (!picked.includes(s) && picked.length < MAX) picked.push(s); });
      paint();
    }));
  }

  function chart() {
    const box = document.getElementById('qcChart');
    const series = picked.map(s => rec(s).ser || []);
    if (!series.some(s => s.length > 1)) { box.hidden = true; return; }
    box.hidden = false;
    const spy = data.spy && data.spy.length > 1 ? data.spy : null;
    // Drawn at the box's own width, so the labels stay the page's text size on any screen.
    const W = Math.max(300, Math.round(box.clientWidth || 640));
    const H = W < 520 ? 220 : 280;
    const geo = L.chartGeometry(spy ? [...series, spy] : series, W, H);
    const first = (series.find(s => s.length) || [])[0];
    const last = (series.find(s => s.length) || []).slice(-1)[0];
    const lines = geo.lines.map((ln, i) => {
      const isSpy = spy && i === geo.lines.length - 1;
      const cls = isSpy ? 'qc-line qc-line-spy' : `qc-line qc-s${i + 1}`;
      const name = isSpy ? 'S&P 500' : picked[i];
      return ln.points ? `<polyline class="${cls}" points="${ln.points}"><title>${escapeHtml(name)}: ${escapeHtml(L.pct(ln.last.v))}</title></polyline>` : '';
    }).join('');
    const ticks = geo.ticks.map(t => `<g class="qc-tick${t.zero ? ' is-zero' : ''}"><line x1="44" x2="${W - 8}" y1="${t.y.toFixed(1)}" y2="${t.y.toFixed(1)}"/><text x="38" y="${(t.y + 4).toFixed(1)}">${escapeHtml(t.label)}</text></g>`).join('');
    const legend = picked.map((s, i) => {
      const v = (series[i] || []).slice(-1)[0];
      return `<li class="qc-s${i + 1}"><span class="qc-swatch" aria-hidden="true"></span>${escapeHtml(s)} <strong class="${v && v[1] >= 0 ? 'tone-up' : 'tone-down'}">${v ? escapeHtml(L.pct(v[1])) : '—'}</strong></li>`;
    }).join('') + (spy ? `<li class="qc-spy"><span class="qc-swatch" aria-hidden="true"></span>S&amp;P 500 <strong>${escapeHtml(L.pct(spy[spy.length - 1][1]))}</strong></li>` : '');
    box.innerHTML = `
      <h2 class="fp-heading">3 months, from the same start</h2>
      <ul class="qc-legend">${legend}</ul>
      <svg class="qc-svg" viewBox="0 0 ${W} ${H}" role="img" aria-label="Percent change over 3 months for ${escapeHtml(picked.join(', '))}${spy ? ' and the S&P 500' : ''}. The table below has the figures.">
        ${ticks}${lines}
        ${first ? `<text class="qc-date" x="44" y="${H - 4}">${escapeHtml(L.shortDate(first[0]))}</text>` : ''}
        ${last ? `<text class="qc-date qc-date-end" x="${W - 8}" y="${H - 4}">${escapeHtml(L.shortDate(last[0]))}</text>` : ''}
      </svg>`;
  }

  function tone(text) {
    if (/^\+/.test(text) || /^up\b|\(up\b/i.test(text)) return 'tone-up';
    if (/^−/.test(text) || /^down\b|\(down\b/i.test(text)) return 'tone-down';
    return '';
  }

  function table() {
    const box = document.getElementById('qcTable');
    const cs = picked.map(rec);
    const rows = L.compareRows(cs);
    const head = cs.map((c, i) => `<th scope="col" class="qc-col qc-s${i + 1}"><a href="${escapeHtml(companyHref(c.s))}"><span class="qc-swatch" aria-hidden="true"></span>${escapeHtml(c.s)}</a><span class="qc-colname">${escapeHtml(c.n || '')}</span></th>`).join('');
    const body = rows.map(r => `<tr><th scope="row">${escapeHtml(r.label)}</th>${r.cells.map(v => `<td class="${tone(v)}">${escapeHtml(v)}</td>`).join('')}</tr>`).join('');
    const stories = `<tr><th scope="row">Top story</th>${cs.map(c => {
      const st = c.st && c.st[0];
      return `<td class="qc-story">${st ? `<a href="${safeHref(st[1])}" target="_blank" rel="noopener noreferrer">${escapeHtml(st[0])}</a><span class="qc-story-date">${escapeHtml(L.shortDate(st[2]))}</span>` : '—'}</td>`;
    }).join('')}</tr>`;
    box.innerHTML = `<div class="qc-table-wrap"><table class="qc-table"><thead><tr><th scope="col"><span class="qk-offscreen">Measure</span></th>${head}</tr></thead><tbody>${body}${stories}</tbody></table></div>`;
  }

  function paint() {
    toUrl();
    chips();
    suggestions();
    const any = picked.length > 0;
    document.getElementById('qcEmpty').hidden = any;
    document.getElementById('qcSend').disabled = !any;
    document.getElementById('qcCopy').disabled = !any;
    if (!any) {
      document.getElementById('qcChart').hidden = true;
      document.getElementById('qcTable').innerHTML = '';
      return;
    }
    chart();
    table();
  }

  function payload() {
    const url = window.location.href;
    const t = L.compareText(picked.map(rec), url, data.d);
    return { ...t, url, filename: `compare-${picked.join('-').toLowerCase()}.md` };
  }
  function send(straight) {
    if (!picked.length) { Quick.toast('Add a company first.'); return; }
    const last = (() => { try { return JSON.parse(localStorage.getItem(Quick.SEND_KEY)); } catch (e) { return ''; } })();
    if (straight && last) { Quick.deliver(last, payload()); return; }
    Quick.openSend(payload(), `this comparison`);
  }

  function wire() {
    const input = document.getElementById('qcAdd');
    const commit = () => {
      const value = input.value.trim();
      if (!value) return;
      const all = [...KNOWN_SYMBOLS].map(s => ({ symbol: s, name: COMPANY_NAMES[s] || s }));
      const listed = L.parseCompare(value, all);
      const hits = listed || L.rankCompanies(value, all, 1).map(c => c.symbol);
      if (!hits.length) { Quick.toast(`No company on the watchlist matches “${value}”`); return; }
      hits.forEach(s => add(s));
      input.value = '';
    };
    input.addEventListener('keydown', e => { if (e.key === 'Enter') { e.preventDefault(); commit(); } });
    input.addEventListener('change', () => { if (KNOWN_SYMBOLS.has(input.value.trim().toUpperCase())) commit(); });
    document.getElementById('qcChips').addEventListener('click', e => {
      const btn = e.target.closest('[data-remove]');
      if (btn) remove(btn.dataset.remove);
    });
    document.getElementById('qcSend').addEventListener('click', () => send());
    document.getElementById('qcCopy').addEventListener('click', () => Quick.copyText(window.location.href).then(ok => Quick.toast(ok ? 'Link copied. It opens this same comparison.' : 'Your browser blocked copying.')));
  }

  let resizeTimer = null;
  window.addEventListener('resize', () => {
    clearTimeout(resizeTimer);
    resizeTimer = setTimeout(() => { if (picked.length) chart(); }, 150);
  });

  picked = fromUrl();
  wire();
  paint();
  Quick.loadData().then(d => { data = d; paint(); });
  return { send, add, remove, picked: () => picked.slice() };
})();
window.QuickCompare = QuickCompare;
