// Quick actions on every page: the command palette (Cmd/Ctrl+K or /), keyboard shortcuts,
// Send to (copy, email, notes, a file), the watchlist digest on Home, and picking up where you
// left off. Runs after the shared page script, so it uses escapeHtml, followState and the rest.
// Everything it remembers stays in this browser (localStorage), like the rest of the site.
const Quick = (() => {
  const L = QuickLogic;
  const RECENT_KEY = 'stockpulse_recently_viewed';
  const RESUME_KEY = 'stockpulse_resume';
  const RESTORE_KEY = 'stockpulse_restore';
  const SEND_KEY = 'stockpulse_send_last';
  const TAB_KEY = 'stockpulse_company_tab';
  const RESUME_DAYS = 7;
  const TAB_HOURS = 12;
  const IS_MAC = /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent || '');
  const MOD = IS_MAC ? '⌘' : 'Ctrl';

  const PAGES = [
    { file: 'index.html', label: 'Home', key: 'h', words: ['start', 'front page'] },
    { file: 'portfolio.html', label: 'Your portfolio', key: 'p', words: ['portfolio', 'holdings', 'my stocks', 'investments'] },
    { file: 'moves.html', label: 'Moves', key: 'm', words: ['biggest days', 'movers', 'price moves'] },
    { file: 'company.html', label: 'All companies', key: 'c', words: ['companies', 'directory', 'watchlist'] },
    { file: 'news.html', label: 'Feed', key: 'f', words: ['news', 'stories', 'headlines'] },
    { file: 'calendar.html', label: 'Calendar', key: 'l', words: ['earnings', 'dividends', 'dates', 'events'] },
    { file: 'economic.html', label: 'Economy', key: 'e', words: ['macro', 'fed', 'rates', 'inflation', 'jobs'] },
    { file: 'analytics.html', label: 'Analytics', key: 'a', words: ['charts', 'sectors', 'stats'] },
    { file: 'compare.html', label: 'Compare', key: 'v', words: ['versus', 'side by side', 'vs'] },
    { file: 'settings.html', label: 'Your feed', key: 's', words: ['settings', 'follow', 'preferences', 'for you'] },
    { file: 'about.html', label: 'About', key: 'i', words: ['privacy', 'sources', 'how it works', 'help'] },
  ];

  // ---- Small helpers --------------------------------------------------------------------------
  function read(key, fallback) {
    try {
      const v = JSON.parse(localStorage.getItem(key));
      return v === null || v === undefined ? fallback : v;
    } catch (e) { return fallback; }
  }
  function write(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* blocked storage: forget it */ }
  }
  function pageFile() {
    const last = window.location.pathname.split('/').pop() || 'index.html';
    return /\.html$/.test(last) ? last : (last === '' ? 'index.html' : last + '.html');
  }
  function absolute(href) {
    try { return new URL(href, window.location.href).href; } catch (e) { return href; }
  }
  function companies() {
    return [...KNOWN_SYMBOLS].map(s => ({ symbol: s, name: COMPANY_NAMES[s] || s }));
  }
  function currentCompany() {
    const el = document.querySelector('.company-profile-container[data-ticker]');
    return el && KNOWN_SYMBOLS.has(el.dataset.ticker) ? el.dataset.ticker : '';
  }
  function recentSymbols() {
    const stored = read(RECENT_KEY, []);
    return (Array.isArray(stored) ? stored : [])
      .map(it => String(typeof it === 'string' ? it : (it && it.symbol) || '').toUpperCase())
      .filter(s => KNOWN_SYMBOLS.has(s));
  }
  function isTyping(el) {
    if (!el) return false;
    const tag = el.tagName;
    return el.isContentEditable || tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
  }

  // quick.json: each company's price, results, dates and top stories. The same file for everyone,
  // fetched once and only when something needs it.
  let dataPromise = null;
  function loadData() {
    if (!dataPromise) {
      dataPromise = fetch('data/quick.json', { credentials: 'same-origin' })
        .then(r => (r.ok ? r.json() : null))
        .catch(() => null)
        .then(d => (d && d.c ? d : { d: '', c: {}, spy: [] }));
    }
    return dataPromise;
  }
  function record(data, sym) {
    return (data.c && data.c[sym]) || { s: sym, n: COMPANY_NAMES[sym] || sym };
  }

  // ---- Toast: one line that says what just happened --------------------------------------------
  let toastTimer = null;
  function toast(message) {
    let el = document.getElementById('quickToast');
    if (!el) {
      el = document.createElement('div');
      el.id = 'quickToast';
      el.className = 'qk-toast';
      el.setAttribute('role', 'status');
      el.setAttribute('aria-live', 'polite');
      document.body.append(el);
    }
    el.textContent = message;
    el.classList.add('is-on');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('is-on'), 2600);
  }

  // ---- Copying, with a fallback for browsers without the clipboard API -----------------------
  function copyText(text) {
    if (navigator.clipboard && window.isSecureContext) {
      return navigator.clipboard.writeText(text).then(() => true, () => legacyCopy(text));
    }
    return Promise.resolve(legacyCopy(text));
  }
  function legacyCopy(text) {
    const area = document.createElement('textarea');
    area.value = text;
    area.setAttribute('readonly', '');
    area.className = 'qk-offscreen';
    document.body.append(area);
    area.select();
    let ok = false;
    try { ok = document.execCommand('copy'); } catch (e) { ok = false; }
    area.remove();
    return ok;
  }

  // ---- One layer at a time: the palette, Send to, or the shortcuts sheet ------------------------
  let layer = null;
  function openLayer(kind, label) {
    closeLayer();
    const backdrop = document.createElement('div');
    backdrop.className = `qk-backdrop qk-${kind}-backdrop`;
    const dialog = document.createElement('div');
    dialog.className = `qk-dialog qk-${kind}`;
    dialog.setAttribute('role', 'dialog');
    dialog.setAttribute('aria-modal', 'true');
    dialog.setAttribute('aria-label', label);
    backdrop.append(dialog);
    const opener = document.activeElement;
    backdrop.addEventListener('mousedown', e => { if (e.target === backdrop) closeLayer(); });
    document.body.append(backdrop);
    document.body.classList.add('qk-open');
    layer = { kind, backdrop, dialog, opener, onKey: null };
    return layer;
  }
  function closeLayer() {
    if (!layer) return;
    const { backdrop, opener } = layer;
    layer = null;
    backdrop.remove();
    document.body.classList.remove('qk-open');
    if (opener && typeof opener.focus === 'function' && document.contains(opener)) opener.focus();
  }
  function trapTab(e) {
    if (!layer || e.key !== 'Tab') return;
    const focusable = [...layer.dialog.querySelectorAll('button, a[href], input, summary')].filter(el => !el.disabled && el.offsetParent !== null);
    if (!focusable.length) return;
    const first = focusable[0];
    const last = focusable[focusable.length - 1];
    if (e.shiftKey && document.activeElement === first) { e.preventDefault(); last.focus(); }
    else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
  }

  // ---- Command palette ------------------------------------------------------------------------
  function go(href) { window.location.href = href; }

  function compareHref(symbols) {
    return 'compare.html?t=' + symbols.map(encodeURIComponent).join(',');
  }

  async function peersOf(sym) {
    const data = await loadData();
    const pe = (record(data, sym).pe || []).filter(s => KNOWN_SYMBOLS.has(s));
    return pe.slice(0, 3);
  }

  function lastSendLabel() {
    const t = SEND_TARGETS.find(x => x.id === read(SEND_KEY, ''));
    return t ? t.name : '';
  }

  function actionCommands() {
    const sym = currentCompany();
    const name = sym ? (COMPANY_NAMES[sym] || sym) : '';
    const list = [];
    if (sym) {
      const followed = followState().symbols.includes(sym);
      list.push(
        { label: `Send ${name} to…`, sub: 'Copy, email, notes or a file', hint: 'S', words: ['share', 'send', 'copy', 'email', 'export', 'notes', 'summary'], run: () => sendCompany(sym) },
        { label: `Compare ${sym} with its peers`, sub: 'Side by side, with a chart', hint: 'C', words: ['compare', 'vs', 'peers', 'competitors'], run: () => comparePeers(sym) },
        { label: `${followed ? 'Unfollow' : 'Follow'} ${sym}`, sub: followed ? 'Stop gathering its stories under For you' : 'Gather its stories under For you', hint: 'F', words: ['follow', 'unfollow', 'watch'], run: () => { toggleFollow(sym); toast(followed ? `Unfollowed ${sym}` : `Following ${sym}`); } },
      );
    }
    if (document.getElementById('qcRoot')) {
      list.push({ label: 'Send this comparison to…', sub: 'Copy, email, notes or a file', hint: 'S', words: ['share', 'send', 'export', 'copy'], run: () => window.QuickCompare && window.QuickCompare.send() });
    }
    list.push(
      { label: 'Send my watchlist digest…', sub: 'What changed for the companies you follow', words: ['digest', 'summary', 'email', 'share', 'brief', 'watchlist'], run: () => sendDigest() },
      { label: 'Compare companies', sub: 'Up to four, side by side', hint: 'G V', words: ['compare', 'versus', 'vs'], run: () => go(sym ? compareHref([sym]) : 'compare.html') },
    );
    const resume = resumeTarget();
    if (resume) list.push({ label: `Pick up where you left off: ${resume.l}`, sub: L.timeAgo(resume.t), words: ['resume', 'continue', 'back', 'last'], run: () => resumeNow(resume) });
    list.push(
      { label: currentTheme() === 'light' ? 'Dark mode' : 'Light mode', sub: 'Remembered on this device', words: ['theme', 'dark', 'light', 'appearance'], run: () => cycleTheme() },
      { label: 'Copy a setup link for another device', sub: 'Brings what you follow to your phone or another browser', words: ['sync', 'phone', 'device', 'setup', 'link', 'share follows'], run: () => copyText(setupLinkUrl()).then(() => toast('Setup link copied. Open it on the other device.')) },
      { label: 'Keyboard shortcuts', sub: 'Every key this site knows', hint: '?', words: ['help', 'keys', 'hotkeys', 'shortcuts'], run: () => openShortcuts() },
    );
    return list;
  }

  function pageCommands() {
    const here = pageFile();
    return PAGES.filter(p => p.file !== here).map(p => ({
      label: p.label, sub: 'Go to page', hint: `G ${p.key.toUpperCase()}`, words: p.words, run: () => go(p.file),
    }));
  }

  function companyItem(c, why) {
    const followed = followedSet().has(c.symbol);
    return {
      kind: 'company', symbol: c.symbol, label: c.symbol, sub: c.name,
      hint: why || (followed ? 'Following' : ''),
      run: shift => {
        if (shift) {
          toggleFollow(c.symbol);
          toast(followState().symbols.includes(c.symbol) ? `Following ${c.symbol}` : `Unfollowed ${c.symbol}`);
          return 'stay';
        }
        go(companyHref(c.symbol));
      },
      alt: () => {
        const here = currentCompany();
        go(compareHref(here && here !== c.symbol ? [here, c.symbol] : [c.symbol]));
      },
    };
  }

  function paletteGroups(query) {
    const q = query.trim();
    const groups = [];
    if (!q) {
      const resume = resumeTarget();
      if (resume) groups.push({ heading: 'Pick up where you left off', items: [{ label: resume.l, sub: L.timeAgo(resume.t), hint: '↵', run: () => resumeNow(resume) }] });
      const seen = new Set();
      const recent = recentSymbols().filter(s => s !== currentCompany()).slice(0, 4);
      recent.forEach(s => seen.add(s));
      const follows = [...followState().symbols].filter(s => !seen.has(s) && s !== currentCompany()).slice(0, 4);
      const people = [...recent.map(s => companyItem({ symbol: s, name: COMPANY_NAMES[s] || s }, 'Recent')),
        ...follows.map(s => companyItem({ symbol: s, name: COMPANY_NAMES[s] || s }, 'Following'))];
      if (people.length) groups.push({ heading: 'Your companies', items: people });
      groups.push({ heading: 'Actions', items: actionCommands().slice(0, currentCompany() ? 5 : 4) });
      groups.push({ heading: 'Go to', items: pageCommands() });
      return groups;
    }
    const all = companies();
    const cmp = L.parseCompare(q, all);
    if (cmp) {
      const label = cmp.length > 1 ? `Compare ${cmp.join(', ')}` : `Compare ${cmp[0]} with…`;
      groups.push({ heading: 'Compare', items: [{ label, sub: cmp.map(s => COMPANY_NAMES[s] || s).join(' · '), hint: '↵', run: () => go(compareHref(cmp)) }] });
    }
    const hits = L.rankCompanies(q, all, 6).map(c => companyItem(c));
    if (hits.length) groups.push({ heading: 'Companies', items: hits });
    const acts = L.rankCommands(q, actionCommands(), 4);
    if (acts.length) groups.push({ heading: 'Actions', items: acts });
    const pages = L.rankCommands(q, pageCommands(), 4);
    if (pages.length) groups.push({ heading: 'Go to', items: pages });
    if (!hits.length && /^\$?[A-Za-z][A-Za-z.\-]{0,6}$/.test(q)) {
      const sym = q.replace(/^\$/, '').toUpperCase();
      groups.push({ heading: 'Not on the watchlist', items: [{ label: `Look up ${sym}`, sub: 'Latest price and headlines, from Home', run: () => lookUpElsewhere(sym) }] });
    }
    return groups;
  }

  // A ticker the site doesn't follow: Home's search can still look it up live.
  function lookUpElsewhere(sym) {
    try { sessionStorage.setItem('stockpulse_lookup', sym); } catch (e) { /* the search box just starts empty */ }
    if (pageFile() === 'index.html') { closeLayer(); runPendingLookup(); } else go('index.html');
  }
  function runPendingLookup() {
    let sym = '';
    try { sym = sessionStorage.getItem('stockpulse_lookup') || ''; sessionStorage.removeItem('stockpulse_lookup'); } catch (e) { sym = ''; }
    const input = document.getElementById('globalSearchInput');
    if (!sym || !input) return;
    input.value = sym;
    input.focus();
    input.dispatchEvent(new Event('input', { bubbles: true }));
  }

  function openPalette(initial) {
    const { dialog } = openLayer('palette', 'Search or jump to');
    dialog.innerHTML = `
      <div class="qp-field">
        <svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg>
        <input class="qp-input" type="text" role="combobox" aria-expanded="true" aria-controls="qpList" aria-autocomplete="list" aria-label="Search companies, pages and actions" placeholder="Search companies, pages and actions" autocomplete="off" spellcheck="false">
        <kbd class="qp-esc">esc</kbd>
      </div>
      <ul class="qp-list" id="qpList" role="listbox" aria-label="Results"></ul>
      <div class="qp-foot" aria-hidden="true">
        <span><kbd>↑</kbd><kbd>↓</kbd> move</span>
        <span><kbd>↵</kbd> open</span>
        <span><kbd>⇧↵</kbd> follow</span>
        <span><kbd>${MOD}↵</kbd> compare</span>
        <span class="qp-foot-tip">Try “nvda vs amd”</span>
      </div>`;
    const input = dialog.querySelector('.qp-input');
    const list = dialog.querySelector('.qp-list');
    let items = [];
    let active = 0;

    function paint() {
      const groups = paletteGroups(input.value);
      items = [];
      list.innerHTML = '';
      groups.forEach(g => {
        const head = document.createElement('li');
        head.className = 'qp-group';
        head.setAttribute('role', 'presentation');
        head.textContent = g.heading;
        list.append(head);
        g.items.forEach(item => {
          const i = items.length;
          items.push(item);
          const li = document.createElement('li');
          li.className = 'qp-item' + (item.kind === 'company' ? ' is-company' : '');
          li.id = `qp-opt-${i}`;
          li.setAttribute('role', 'option');
          li.dataset.index = String(i);
          li.innerHTML = `<span class="qp-label">${escapeHtml(item.label)}</span>${item.sub ? `<span class="qp-sub">${escapeHtml(item.sub)}</span>` : ''}${item.hint ? `<span class="qp-hint">${escapeHtml(item.hint)}</span>` : ''}`;
          list.append(li);
        });
      });
      if (!items.length) {
        const empty = document.createElement('li');
        empty.className = 'qp-empty';
        empty.setAttribute('role', 'presentation');
        empty.textContent = 'Nothing matches. Try a ticker, a company name or a page.';
        list.append(empty);
      }
      active = Math.min(active, Math.max(items.length - 1, 0));
      mark();
    }
    function mark() {
      list.querySelectorAll('.qp-item').forEach(li => {
        const on = Number(li.dataset.index) === active;
        li.setAttribute('aria-selected', String(on));
        if (on) li.scrollIntoView({ block: 'nearest' });
      });
      if (items.length) input.setAttribute('aria-activedescendant', `qp-opt-${active}`);
      else input.removeAttribute('aria-activedescendant');
    }
    function run(i, e) {
      const item = items[i];
      if (!item) return;
      if (e && (e.metaKey || e.ctrlKey) && item.alt) { closeLayer(); item.alt(); return; }
      const shift = !!(e && e.shiftKey);
      if (shift && item.kind !== 'company') return;
      if (shift) { item.run(true); paint(); return; }
      closeLayer();
      item.run(false);
    }

    input.addEventListener('input', () => { active = 0; paint(); });
    input.addEventListener('keydown', e => {
      if (e.key === 'ArrowDown' || (e.ctrlKey && e.key === 'n')) { e.preventDefault(); active = (active + 1) % Math.max(items.length, 1); mark(); }
      else if (e.key === 'ArrowUp' || (e.ctrlKey && e.key === 'p')) { e.preventDefault(); active = (active - 1 + items.length) % Math.max(items.length, 1); mark(); }
      else if (e.key === 'Enter') { e.preventDefault(); run(active, e); }
      else if (e.key === 'Escape') { e.preventDefault(); closeLayer(); }
      else if (e.key === 'Tab') { e.preventDefault(); }
    });
    list.addEventListener('mousemove', e => {
      const li = e.target.closest('.qp-item');
      if (li && Number(li.dataset.index) !== active) { active = Number(li.dataset.index); mark(); }
    });
    list.addEventListener('click', e => {
      const li = e.target.closest('.qp-item');
      if (li) run(Number(li.dataset.index), e);
    });
    input.value = initial || '';
    paint();
    input.focus();
    loadData();  // warm up for Send to and Compare
  }

  // ---- Send to --------------------------------------------------------------------------------
  // payload: { title, text, markdown, url, filename }. The destination used last comes first,
  // and Shift+S sends there straight away.
  const SEND_TARGETS = [
    { id: 'copy', name: 'Copy', sub: 'Plain text for Notes, Messages or Slack', icon: '<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16 8V6a2 2 0 0 0-2-2H6a2 2 0 0 0-2 2v8a2 2 0 0 0 2 2h2"/>' },
    { id: 'email', name: 'Email', sub: 'A new email, already filled in', icon: '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="m3 7 9 6 9-6"/>' },
    { id: 'share', name: 'Share…', sub: 'Notes, Messages, AirDrop or another app', icon: '<path d="M12 3v12"/><path d="m7 8 5-5 5 5"/><path d="M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6"/>', needs: () => typeof navigator.share === 'function' },
    { id: 'markdown', name: 'Copy as Markdown', sub: 'Keeps headings and links for Notion, Obsidian or Docs', icon: '<path d="M4 6h16v12H4z"/><path d="M7 15V9l2.5 3L12 9v6"/><path d="M15 12l2 3 2-3"/><path d="M17 9v6"/>' },
    { id: 'file', name: 'Save as a file', sub: 'A .md file any notes app opens', icon: '<path d="M14 3H6a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V9z"/><path d="M14 3v6h6"/><path d="M12 12v6"/><path d="m9 15 3 3 3-3"/>' },
    { id: 'link', name: 'Copy link', sub: 'Just the link to this', icon: '<path d="M10 13a5 5 0 0 0 7.5.5l3-3a5 5 0 0 0-7-7l-1.7 1.7"/><path d="M14 11a5 5 0 0 0-7.5-.5l-3 3a5 5 0 0 0 7 7l1.7-1.7"/>' },
  ];

  function deliver(id, payload) {
    write(SEND_KEY, id);
    if (id === 'copy') return copyText(payload.text).then(ok => toast(ok ? 'Copied. Paste it anywhere.' : 'Your browser blocked copying.'));
    if (id === 'markdown') return copyText(payload.markdown).then(ok => toast(ok ? 'Copied as Markdown.' : 'Your browser blocked copying.'));
    if (id === 'link') return copyText(payload.url).then(ok => toast(ok ? 'Link copied.' : 'Your browser blocked copying.'));
    if (id === 'email') {
      // Mail apps cut very long links short, so the body keeps to the first 1,800 characters.
      const body = payload.text.length > 1800 ? payload.text.slice(0, 1800) + '…\n\n' + payload.url : payload.text;
      window.location.href = `mailto:?subject=${encodeURIComponent(payload.title)}&body=${encodeURIComponent(body)}`;
      toast('Opening your email app…');
      return Promise.resolve();
    }
    if (id === 'share' && typeof navigator.share === 'function') {
      return navigator.share({ title: payload.title, text: payload.text, url: payload.url }).catch(() => {});
    }
    if (id === 'file') {
      const blob = new Blob([payload.markdown + '\n'], { type: 'text/markdown;charset=utf-8' });
      const a = document.createElement('a');
      a.href = URL.createObjectURL(blob);
      a.download = payload.filename || 'stockpulse.md';
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(a.href), 4000);
      toast(`Saved ${a.download}`);
    }
    return Promise.resolve();
  }

  function openSend(payload, what) {
    const { dialog } = openLayer('send', `Send ${what}`);
    const last = read(SEND_KEY, '');
    const targets = SEND_TARGETS.filter(t => !t.needs || t.needs());
    targets.sort((a, b) => (b.id === last) - (a.id === last));
    dialog.innerHTML = `
      <div class="qs-head">
        <h2 class="qs-title" id="qsTitle">Send ${escapeHtml(what)}</h2>
        <button class="qs-close" type="button" aria-label="Close">×</button>
      </div>
      <p class="qs-sub">It goes with the figures, dates and links back here, ready to paste.</p>
      <div class="qs-targets" role="group" aria-labelledby="qsTitle">
        ${targets.map((t, i) => `<button class="qs-target${t.id === last ? ' is-last' : ''}" type="button" data-target="${t.id}">
          <svg viewBox="0 0 24 24" width="20" height="20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${t.icon}</svg>
          <span class="qs-name">${escapeHtml(t.name)}${t.id === last ? ' <span class="qs-badge">Last used</span>' : ''}</span>
          <span class="qs-desc">${escapeHtml(t.sub)}</span>
          <kbd class="qs-key" aria-hidden="true">${i + 1}</kbd>
        </button>`).join('')}
      </div>
      <details class="qs-preview"><summary>Preview</summary><pre class="qs-text"></pre></details>`;
    dialog.querySelector('.qs-text').textContent = payload.text;
    const fire = id => { closeLayer(); deliver(id, payload); };
    dialog.querySelector('.qs-close').addEventListener('click', closeLayer);
    dialog.querySelectorAll('.qs-target').forEach(btn => btn.addEventListener('click', () => fire(btn.dataset.target)));
    layer.onKey = e => {
      const n = Number(e.key);
      if (n >= 1 && n <= targets.length && !e.metaKey && !e.ctrlKey && !e.altKey) { e.preventDefault(); fire(targets[n - 1].id); }
    };
    dialog.querySelector('.qs-target').focus();
  }

  function slug(text) {
    return String(text).toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-|-$/g, '').slice(0, 60) || 'stockpulse';
  }

  async function companyPayload(sym) {
    const data = await loadData();
    const url = absolute(companyHref(sym));
    const brief = L.companyBrief(record(data, sym), url, data.d);
    return { ...brief, url, filename: `${slug(sym + ' ' + (data.d || ''))}.md` };
  }
  async function sendCompany(sym, straight) {
    const payload = await companyPayload(sym);
    const last = read(SEND_KEY, '');
    if (straight && last && SEND_TARGETS.some(t => t.id === last && (!t.needs || t.needs()))) return deliver(last, payload);
    openSend(payload, COMPANY_NAMES[sym] || sym);
  }

  // The companies the digest covers: followed ones, or else the ones looked at lately.
  function digestSymbols() {
    const follows = [...followedSet()];
    if (follows.length) return { symbols: follows, heading: 'Your watchlist', why: 'follow' };
    const recent = recentSymbols().slice(0, 6);
    if (recent.length) return { symbols: recent, heading: 'Companies you looked at', why: 'recent' };
    return { symbols: [], heading: '', why: '' };
  }

  // Soonest date first, then the busiest.
  function digestOrder(cs) {
    const soon = c => (c.ev && c.ev[0] ? c.ev[0][1] : '9999');
    return cs.slice().sort((a, b) => soon(a).localeCompare(soon(b)) || ((b.wk || 0) - (a.wk || 0)) || a.s.localeCompare(b.s));
  }

  async function sendDigest() {
    const { symbols, heading } = digestSymbols();
    if (!symbols.length) { toast('Follow a few companies first, then the digest has something to say.'); return; }
    const data = await loadData();
    const cs = digestOrder(symbols.map(s => record(data, s)));
    const url = absolute('index.html');
    const d = L.digest(cs, `StockPulse: ${heading.toLowerCase()}`, url, data.d);
    openSend({ ...d, url, filename: `stockpulse-digest-${data.d || 'today'}.md` }, 'your digest');
  }

  async function comparePeers(sym) {
    const peers = await peersOf(sym);
    go(compareHref([sym, ...peers]));
  }

  // ---- Keyboard shortcuts --------------------------------------------------------------------
  function openShortcuts() {
    const { dialog } = openLayer('keys', 'Keyboard shortcuts');
    const row = (keys, what) => `<li><span class="qx-keys">${keys.map(k => `<kbd>${escapeHtml(k)}</kbd>`).join(' ')}</span><span>${escapeHtml(what)}</span></li>`;
    dialog.innerHTML = `
      <div class="qs-head"><h2 class="qs-title">Keyboard shortcuts</h2><button class="qs-close" type="button" aria-label="Close">×</button></div>
      <div class="qx-cols">
        <section><h3 class="qx-h">Anywhere</h3><ul class="qx-list">
          ${row([MOD, 'K'], 'Search, jump or act')}
          ${row(['/'], 'Search, jump or act')}
          ${row(['?'], 'This list')}
          ${row(['j', 'k'], 'Next or previous story')}
          ${row(['o'], 'Open the highlighted story')}
          ${row(['⇧', 'S'], 'Send again to where you sent last')}
        </ul></section>
        <section><h3 class="qx-h">On a company</h3><ul class="qx-list">
          ${row(['s'], 'Send it to…')}
          ${row(['c'], 'Compare with its peers')}
          ${row(['f'], 'Follow or unfollow')}
        </ul></section>
        <section><h3 class="qx-h">Go to</h3><ul class="qx-list">
          ${PAGES.map(p => row(['g', p.key], p.label)).join('')}
        </ul></section>
      </div>`;
    dialog.querySelector('.qs-close').addEventListener('click', closeLayer);
    dialog.querySelector('.qs-close').focus();
  }

  // j and k walk through whatever list of stories or companies the page shows.
  // (Moves has its own j and k, card by card, so it's left to that.)
  const WALKABLE = '.news-row, .top-row, .company-news-item, .trend-item, .qd-row';
  let walkAt = null;
  function walk(step) {
    const rows = [...document.querySelectorAll(WALKABLE)].filter(el => !el.hidden && el.offsetParent !== null);
    if (!rows.length) return;
    let i = walkAt ? rows.indexOf(walkAt) : -1;
    if (i < 0) {
      // Start from the first row on screen rather than the top of the page.
      const firstVisible = rows.findIndex(r => r.getBoundingClientRect().bottom > 80);
      i = step > 0 ? Math.max(firstVisible, 0) - 1 : Math.max(firstVisible, 0) + 1;
    }
    i = Math.min(rows.length - 1, Math.max(0, i + step));
    if (walkAt) walkAt.classList.remove('qk-current');
    walkAt = rows[i];
    walkAt.classList.add('qk-current');
    walkAt.scrollIntoView({ block: 'center', behavior: 'smooth' });
  }
  function openWalked() {
    if (!walkAt || !document.contains(walkAt)) return false;
    const link = walkAt.querySelector('a[href^="http"]') || walkAt.querySelector('a[href]');
    if (!link) return false;
    if (/^https?:/i.test(link.getAttribute('href'))) {
      link.click();  // keeps target=_blank, rel=noopener and the reading memory
    } else {
      go(link.getAttribute('href'));
    }
    return true;
  }

  let pendingG = 0;
  function onKey(e) {
    if (layer) {
      if (e.key === 'Escape') { e.preventDefault(); closeLayer(); return; }
      trapTab(e);
      if (layer && layer.onKey) layer.onKey(e);
      return;
    }
    if ((e.metaKey || e.ctrlKey) && !e.altKey && e.key.toLowerCase() === 'k') {
      e.preventDefault();
      openPalette();
      return;
    }
    if (e.defaultPrevented || e.metaKey || e.ctrlKey || e.altKey || isTyping(e.target)) return;
    if (pendingG && Date.now() - pendingG < 1500) {
      pendingG = 0;
      const page = PAGES.find(p => p.key === e.key.toLowerCase());
      if (page) { e.preventDefault(); go(page.file); }
      return;
    }
    pendingG = 0;
    const sym = currentCompany();
    switch (e.key) {
      case '/': e.preventDefault(); openPalette(); break;
      case '?': e.preventDefault(); openShortcuts(); break;
      case 'g': pendingG = Date.now(); break;
      case 'j': if (pageFile() !== 'moves.html') { e.preventDefault(); walk(1); } break;
      case 'k': if (pageFile() !== 'moves.html') { e.preventDefault(); walk(-1); } break;
      case 'o': if (openWalked()) e.preventDefault(); break;
      case 'Enter': if (walkAt && openWalked()) e.preventDefault(); break;
      case 's': if (sym) { e.preventDefault(); sendCompany(sym); } else if (window.QuickCompare) { e.preventDefault(); window.QuickCompare.send(); } break;
      case 'S': if (sym) { e.preventDefault(); sendCompany(sym, true); } else if (window.QuickCompare) { e.preventDefault(); window.QuickCompare.send(true); } break;
      case 'c': if (sym) { e.preventDefault(); comparePeers(sym); } break;
      case 'f': if (sym) { e.preventDefault(); toggleFollow(sym); toast(followState().symbols.includes(sym) ? `Following ${sym}` : `Unfollowed ${sym}`); } break;
      default: break;
    }
  }

  // ---- Pick up where you left off --------------------------------------------------------------
  function pageLabel() {
    const sym = currentCompany();
    if (sym) return COMPANY_NAMES[sym] || sym;
    const file = pageFile();
    if (file === 'compare.html') {
      const t = new URLSearchParams(window.location.search).get('t');
      return t ? `Compare ${t.split(',').slice(0, 4).join(', ')}` : 'Compare';
    }
    const page = PAGES.find(p => p.file === file);
    return page ? page.label : document.title.split(/\s[—:-]\s/)[0];
  }
  function saveResume() {
    const file = pageFile();
    if (file === 'index.html') return;
    write(RESUME_KEY, { p: file + window.location.search, l: pageLabel(), y: Math.round(window.scrollY), t: Date.now() });
  }
  function resumeTarget() {
    const r = read(RESUME_KEY, null);
    if (!r || typeof r.p !== 'string' || !/^[a-z0-9-]+\.html(\?[A-Za-z0-9=,%.&-]*)?$/.test(r.p)) return null;
    if (Date.now() - Number(r.t) > RESUME_DAYS * 86400000) return null;
    if (r.p.split('?')[0] === pageFile()) return null;
    return { p: r.p, l: String(r.l || r.p).slice(0, 80), y: Number(r.y) || 0, t: Number(r.t) };
  }
  function resumeNow(r) {
    try { sessionStorage.setItem(RESTORE_KEY, JSON.stringify({ p: r.p, y: r.y })); } catch (e) { /* lands at the top */ }
    go(r.p);
  }
  function restoreScroll() {
    let r = null;
    try { r = JSON.parse(sessionStorage.getItem(RESTORE_KEY) || 'null'); sessionStorage.removeItem(RESTORE_KEY); } catch (e) { r = null; }
    if (!r || r.p.split('?')[0] !== pageFile() || !(r.y > 0)) return;
    // Lists on some pages are drawn by script after load, so wait a moment before scrolling.
    window.addEventListener('load', () => setTimeout(() => window.scrollTo({ top: r.y, behavior: 'smooth' }), 120), { once: true });
  }

  // The company page opens on the tab used last (News, Filings or Insider trades) for a few hours.
  function rememberCompanyTab(e) {
    const btn = e.target.closest && e.target.closest('[data-click="setCompanyTab"]');
    if (btn && !btn.disabled) write(TAB_KEY, { tab: btn.dataset.tab, t: Date.now() });
  }
  function reopenCompanyTab() {
    const saved = read(TAB_KEY, null);
    if (!saved || Date.now() - Number(saved.t) > TAB_HOURS * 3600000) return;
    const btn = document.querySelector(`.company-tab[data-tab="${CSS.escape(String(saved.tab))}"]`);
    if (btn && !btn.disabled && !btn.classList.contains('active')) btn.click();
  }

  // ---- Home: the watchlist digest and the way back ---------------------------------------------
  function digestRow(c) {
    const ev = c.ev && c.ev[0];
    const move = typeof c.m === 'number'
      ? `<span class="qd-move ${c.m >= 0 ? 'tone-up' : 'tone-down'}">${escapeHtml(L.pct(c.m))}</span>` : '<span class="qd-move"></span>';
    const top = c.st && c.st[0];
    return `<li class="qd-row" data-symbol="${escapeHtml(c.s)}">
      <a class="qd-co" href="${escapeHtml(companyHref(c.s))}"><span class="qd-ticker">${escapeHtml(c.s)}</span><span class="qd-name">${escapeHtml(c.n || '')}</span></a>
      ${move}
      <span class="qd-new">${typeof c.wk === 'number' ? escapeHtml(c.wk ? `${c.wk} new this week` : 'Quiet this week') : ''}</span>
      <span class="qd-next">${ev ? `${escapeHtml(ev[0])} · <span data-rel-date="${escapeHtml(ev[1])}">${escapeHtml(relativeDay(ev[1]) || L.shortDate(ev[1]))}</span>` : ''}</span>
      ${top ? `<a class="qd-top" href="${safeHref(top[1])}" target="_blank" rel="noopener noreferrer">${escapeHtml(top[0])}</a>` : ''}
    </li>`;
  }

  async function renderHome() {
    if (pageFile() !== 'index.html') return;
    const main = document.querySelector('.app-main');
    if (!main) return;
    let box = document.getElementById('quickDigest');
    if (!box) {
      box = document.createElement('section');
      box.id = 'quickDigest';
      box.className = 'qd';
      box.setAttribute('aria-labelledby', 'qdHeading');
      const hero = document.getElementById('orbitHero');
      if (hero) hero.after(box); else main.prepend(box);
    }
    const resume = resumeTarget();
    const { symbols, heading, why } = digestSymbols();
    if (!symbols.length && !resume) { box.hidden = true; return; }
    box.hidden = false;
    const resumeHtml = resume
      ? `<button class="qd-resume" type="button" data-qa="resume"><span class="qd-resume-label">Pick up where you left off</span> <strong>${escapeHtml(resume.l)}</strong> <span class="qd-resume-when">${escapeHtml(L.timeAgo(resume.t))}</span></button>`
      : '';
    if (!symbols.length) { box.innerHTML = resumeHtml; wireHome(box, resume, []); return; }
    const data = await loadData();
    const cs = digestOrder(symbols.map(s => record(data, s)));
    const shown = cs.slice(0, 6);
    const sub = why === 'follow'
      ? `${plural(cs.length, 'company', 'companies')} you follow, soonest date first.`
      : 'Follow a few to keep them here for good.';
    box.innerHTML = `${resumeHtml}
      <div class="qd-head">
        <div><h2 class="qd-title" id="qdHeading">${escapeHtml(heading)} at a glance</h2><p class="qd-sub">${escapeHtml(sub)}</p></div>
        <div class="qd-actions">
          <button class="qd-btn" type="button" data-qa="sendDigest">Send digest</button>
          ${cs.length > 1 ? '<button class="qd-btn" type="button" data-qa="compareDigest">Compare</button>' : ''}
        </div>
      </div>
      <ul class="qd-list">${shown.map(digestRow).join('')}</ul>
      ${cs.length > shown.length ? `<a class="qd-more" href="settings.html">${cs.length - shown.length} more in Your feed</a>` : ''}`;
    wireHome(box, resume, cs);
  }
  function wireHome(box, resume, cs) {
    box.querySelector('[data-qa="resume"]')?.addEventListener('click', () => resumeNow(resume));
    box.querySelector('[data-qa="sendDigest"]')?.addEventListener('click', () => sendDigest());
    box.querySelector('[data-qa="compareDigest"]')?.addEventListener('click', () => go(compareHref(cs.slice(0, 4).map(c => c.s))));
  }

  // ---- The launcher in the sidebar and the phone's search button -------------------------------
  function addLauncher() {
    const nav = document.querySelector('#appSidebar .sidebar-nav');
    if (!nav || document.getElementById('quickLauncher')) return;
    const btn = document.createElement('button');
    btn.type = 'button';
    btn.id = 'quickLauncher';
    btn.className = 'qp-launch';
    btn.setAttribute('aria-label', 'Search or jump to');
    btn.innerHTML = `<svg width="15" height="15" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="11" cy="11" r="8"/><path d="m21 21-4.3-4.3"/></svg><span class="qp-launch-text">Search</span><kbd>${MOD === 'Ctrl' ? 'Ctrl K' : '⌘K'}</kbd>`;
    btn.addEventListener('click', () => { if (typeof closeMobileNav === 'function') closeMobileNav(); openPalette(); });
    nav.before(btn);
  }

  // Quick-action buttons in page markup (data-qa) and on the company page header.
  function addCompanyButtons() {
    const sym = currentCompany();
    const row = document.querySelector('.company-hero-title-row');
    if (!sym || !row || row.querySelector('.qa-send')) return;
    const send = document.createElement('button');
    send.type = 'button';
    send.className = 'qa-btn qa-send';
    send.innerHTML = '<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 3v12"/><path d="m7 8 5-5 5 5"/><path d="M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6"/></svg>Send to…';
    send.title = 'Send to… (S)';
    send.addEventListener('click', () => sendCompany(sym));
    const cmp = document.createElement('button');
    cmp.type = 'button';
    cmp.className = 'qa-btn qa-compare';
    cmp.textContent = 'Compare';
    cmp.title = 'Compare with its peers (C)';
    cmp.addEventListener('click', () => comparePeers(sym));
    row.append(send, cmp);
  }

  // The header's search button on phones opens the palette too.
  if (typeof PAGE_ACTIONS === 'object' && PAGE_ACTIONS.click) PAGE_ACTIONS.click.focusMobileSearch = () => openPalette();

  document.addEventListener('keydown', onKey);
  document.addEventListener('click', rememberCompanyTab, true);
  window.addEventListener('pagehide', saveResume);
  document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') saveResume(); });
  document.addEventListener('followchange', () => renderHome());
  document.addEventListener('DOMContentLoaded', () => {
    addLauncher();
    addCompanyButtons();
    reopenCompanyTab();
    restoreScroll();
    renderHome();
    runPendingLookup();
  });

  return { openPalette, openSend, openShortcuts, loadData, record, toast, copyText, deliver, compareHref, SEND_KEY, closeLayer };
})();
