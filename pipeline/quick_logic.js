// Quick actions: the parts with no page in them, so Node can test them (tests/node/quick.test.mjs).
// Matching what someone types to companies and pages, reading "compare nvda amd", and writing the
// plain text that Send to hands to email, notes or the clipboard.
const QuickLogic = (() => {
  const norm = s => String(s || '').toLowerCase().normalize('NFKD').replace(/[̀-ͯ]/g, '').trim();

  // Every letter of the query, in order, somewhere in the text ("nvda" in "nvidia corporation"
  // doesn't need it, but "jpmc" in "jpmorgan chase" does). Fewer gaps score higher; -1 is no match.
  function subsequence(q, text) {
    let at = -1;
    let gaps = 0;
    for (const ch of q) {
      const next = text.indexOf(ch, at + 1);
      if (next < 0) return -1;
      if (at >= 0) gaps += next - at - 1;
      at = next;
    }
    return gaps;
  }

  // How well a query fits one company. Higher is better; 0 means leave it out.
  // A ticker typed exactly always wins, then a ticker it starts, then a word of the name it starts.
  function matchScore(query, symbol, name) {
    const q = norm(query).replace(/^\$/, '');
    if (!q) return 0;
    const sym = norm(symbol);
    const nm = norm(name);
    if (q === sym) return 1000;
    if (sym.startsWith(q)) return 800 - (sym.length - q.length);
    if (nm.startsWith(q)) return 700 - Math.min(nm.length, 60) / 10;
    const words = nm.split(/[^a-z0-9]+/).filter(Boolean);
    if (words.some(w => w.startsWith(q))) return 600 - Math.min(nm.length, 60) / 10;
    if (q.length >= 3 && nm.includes(q)) return 400;
    if (q.length >= 2) {
      const gaps = subsequence(q, nm);
      if (gaps >= 0 && gaps <= q.length * 3 && nm[0] === q[0]) return 200 - gaps;
    }
    return 0;
  }

  // companies: [{ symbol, name }]. The best few, best first; ties keep the list's order.
  function rankCompanies(query, companies, limit) {
    return companies
      .map((c, i) => ({ c, i, score: matchScore(query, c.symbol, c.name) }))
      .filter(r => r.score > 0)
      .sort((a, b) => (b.score - a.score) || (a.i - b.i))
      .slice(0, limit || 8)
      .map(r => r.c);
  }

  // Pages and actions match on their label and a few other words for the same thing.
  function rankCommands(query, commands, limit) {
    const q = norm(query);
    if (!q) return commands.slice(0, limit || commands.length);
    return commands
      .map((cmd, i) => {
        const hay = [cmd.label, ...(cmd.words || [])].map(norm);
        let score = 0;
        hay.forEach((h, k) => {
          const weight = k === 0 ? 1 : 0.8;
          if (h === q) score = Math.max(score, 900 * weight);
          else if (h.startsWith(q)) score = Math.max(score, 700 * weight);
          else if (h.split(/\s+/).some(w => w.startsWith(q))) score = Math.max(score, 500 * weight);
          else if (q.length >= 3 && h.includes(q)) score = Math.max(score, 300 * weight);
        });
        return { cmd, i, score };
      })
      .filter(r => r.score > 0)
      .sort((a, b) => (b.score - a.score) || (a.i - b.i))
      .slice(0, limit || 8)
      .map(r => r.cmd);
  }

  // "compare nvda amd", "nvda vs amd", "NVDA, AMD and INTC": the known tickers it names, or null
  // when it isn't asking for a comparison. Names work too when they match one company outright.
  function parseCompare(query, companies) {
    const text = String(query || '').trim();
    const asked = /^(compare|cmp)\b/i.test(text) || /\s(vs\.?|versus)\s/i.test(text) || /,/.test(text);
    if (!asked) return null;
    const known = new Map(companies.map(c => [c.symbol.toUpperCase(), c]));
    const parts = text.replace(/^(compare|cmp)\b/i, '').split(/\s*(?:,|\bvs\.?|\bversus\b|\band\b|\bwith\b|\bto\b|\s)\s*/i).filter(Boolean);
    const picked = [];
    parts.forEach(p => {
      const sym = p.toUpperCase().replace(/^\$/, '');
      let hit = known.get(sym);
      if (!hit && p.length >= 3) {
        const ranked = rankCompanies(p, companies, 2);
        if (ranked.length === 1 || (ranked.length > 1 && matchScore(p, ranked[0].symbol, ranked[0].name) >= 600)) hit = ranked[0];
      }
      if (hit && !picked.includes(hit.symbol)) picked.push(hit.symbol);
    });
    return picked.length ? picked.slice(0, 4) : null;
  }

  function pct(value, digits) {
    if (typeof value !== 'number' || !Number.isFinite(value)) return '';
    const fixed = Math.abs(value).toFixed(digits === undefined ? 1 : digits);
    return (value > 0 ? '+' : value < 0 ? '−' : '') + fixed + '%';
  }

  function money(value) {
    return typeof value === 'number' && Number.isFinite(value) ? '$' + value.toFixed(2) : '';
  }

  function shortDate(iso) {
    const m = /^(\d{4})-(\d{2})-(\d{2})/.exec(String(iso || ''));
    if (!m) return String(iso || '');
    return new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3])).toLocaleDateString('en-US', { month: 'short', day: 'numeric' });
  }

  // "2 hours ago", from milliseconds.
  function timeAgo(then, now) {
    const mins = Math.max(0, Math.round(((now === undefined ? Date.now() : now) - then) / 60000));
    if (mins < 1) return 'just now';
    if (mins < 60) return `${mins} min ago`;
    const hours = Math.round(mins / 60);
    if (hours < 24) return `${hours} ${hours === 1 ? 'hour' : 'hours'} ago`;
    const days = Math.round(hours / 24);
    return days === 1 ? 'yesterday' : `${days} days ago`;
  }

  // One company as text someone can paste anywhere. c is a quick.json company record.
  // Returns { title, text, markdown }: the same facts, plain and as Markdown.
  function companyBrief(c, pageUrl, today) {
    const title = `${c.n} (${c.s})`;
    const plain = [title + (c.sec ? ` · ${c.sec}` : '')];
    const md = [`## ${title}`];
    const move = [money(c.px), c.m !== null && c.m !== undefined ? `${pct(c.m)} over 3 months` : '', c.vs !== null && c.vs !== undefined ? `${pct(c.vs)} against the S&P 500` : '']
      .filter(Boolean).join(', ');
    if (move) { plain.push(move); md.push(move); }
    if (c.res && c.res.f && c.res.f.length) {
      const figs = c.res.f.map(f => `${f[0]} ${f[1]}${f[2] ? ` (${f[2]})` : ''}`).join('; ');
      plain.push(`Latest results, ${c.res.p}: ${figs}`);
      md.push(`**Latest results, ${c.res.p}:** ${figs}`);
    }
    if (c.ev && c.ev.length) {
      const next = c.ev.map(e => `${e[0]}, ${shortDate(e[1])}`).join('; ');
      plain.push(`Coming up: ${next}`);
      md.push(`**Coming up:** ${next}`);
    }
    if (typeof c.wk === 'number') {
      const line = `${c.wk} new ${c.wk === 1 ? 'story' : 'stories'} this week`;
      plain.push(line);
      md.push(line);
    }
    if (c.st && c.st.length) {
      plain.push('', 'Top stories:');
      md.push('', '**Top stories**');
      c.st.forEach(st => {
        plain.push(`- ${st[0]} (${shortDate(st[2])})${st[1] ? `\n  ${st[1]}` : ''}`);
        md.push(st[1] ? `- [${st[0]}](${st[1]}) · ${shortDate(st[2])}` : `- ${st[0]} · ${shortDate(st[2])}`);
      });
    }
    const footer = `From StockPulse${today ? `, ${shortDate(today)}` : ''}${pageUrl ? `: ${pageUrl}` : ''}`;
    plain.push('', footer);
    md.push('', pageUrl ? `_From [StockPulse](${pageUrl})${today ? `, ${shortDate(today)}` : ''}_` : `_${footer}_`);
    return { title, text: plain.join('\n'), markdown: md.join('\n') };
  }

  // Several companies, one line each, as in the watchlist digest and Compare.
  function oneLine(c) {
    const bits = [];
    if (c.m !== null && c.m !== undefined) bits.push(`${pct(c.m)} over 3 months`);
    if (typeof c.wk === 'number') bits.push(`${c.wk} new ${c.wk === 1 ? 'story' : 'stories'} this week`);
    if (c.ev && c.ev.length) bits.push(`next: ${c.ev[0][0].toLowerCase()} ${shortDate(c.ev[0][1])}`);
    return `${c.s} (${c.n}): ${bits.join(' · ') || 'nothing new'}`;
  }

  function digest(companies, heading, pageUrl, today) {
    const title = `${heading}${today ? `, ${shortDate(today)}` : ''}`;
    const plain = [title, ''];
    const md = [`## ${title}`, ''];
    companies.forEach(c => {
      plain.push('- ' + oneLine(c));
      md.push('- ' + oneLine(c).replace(/^(\S+)/, '**$1**'));
      const top = c.st && c.st[0];
      if (top) {
        plain.push(`  Top story: ${top[0]}${top[1] ? ` ${top[1]}` : ''}`);
        md.push(top[1] ? `  - [${top[0]}](${top[1]})` : `  - ${top[0]}`);
      }
    });
    plain.push('', `From StockPulse${pageUrl ? `: ${pageUrl}` : ''}`);
    md.push('', pageUrl ? `_From [StockPulse](${pageUrl})_` : '_From StockPulse_');
    return { title, text: plain.join('\n'), markdown: md.join('\n') };
  }

  // The rows of the Compare table, shared by the page and by what Send to sends from it.
  function compareRows(cs) {
    const rows = [
      ['Price', c => money(c.px)],
      ['3 months', c => pct(c.m)],
      ['Against the S&P 500', c => pct(c.vs)],
      ['Against its peers', c => pct(c.vp)],
      ['Sector', c => c.sec || ''],
    ];
    const labels = [];
    cs.forEach(c => ((c.res && c.res.f) || []).forEach(f => { if (!labels.includes(f[0])) labels.push(f[0]); }));
    labels.forEach(label => rows.push([label, c => {
      const f = ((c.res && c.res.f) || []).find(x => x[0] === label);
      return f ? `${f[1]}${f[2] ? ` (${f[2]})` : ''}` : '';
    }]));
    rows.push(['Results period', c => (c.res && c.res.p) || '']);
    rows.push(['Next date', c => (c.ev && c.ev[0] ? `${c.ev[0][0]}, ${shortDate(c.ev[0][1])}` : '')]);
    rows.push(['Stories this week', c => (typeof c.wk === 'number' ? String(c.wk) : '')]);
    // A row nobody has a value for (no results filed yet, nothing scheduled) is left out.
    const keep = new Set(['Price', '3 months']);
    return rows
      .map(([label, get]) => ({ label, values: cs.map(c => get(c) || '') }))
      .filter(r => keep.has(r.label) || r.values.some(Boolean))
      .map(r => ({ label: r.label, cells: r.values.map(v => v || '—') }));
  }

  function compareText(cs, pageUrl, today) {
    const title = `Compare ${cs.map(c => c.s).join(', ')}${today ? `, ${shortDate(today)}` : ''}`;
    const rows = compareRows(cs);
    const plain = [title, ''];
    rows.forEach(r => plain.push(`${r.label}: ${cs.map((c, i) => `${c.s} ${r.cells[i]}`).join(' | ')}`));
    const md = [`## ${title}`, '', `| | ${cs.map(c => c.s).join(' | ')} |`, `|---|${cs.map(() => '---').join('|')}|`];
    rows.forEach(r => md.push(`| ${r.label} | ${r.cells.map(v => v.replace(/\|/g, '/')).join(' | ')} |`));
    plain.push('', `From StockPulse${pageUrl ? `: ${pageUrl}` : ''}`);
    md.push('', pageUrl ? `_From [StockPulse](${pageUrl})_` : '_From StockPulse_');
    return { title, text: plain.join('\n'), markdown: md.join('\n') };
  }

  // Chart lines: each series is [[iso date, percent change]], all on one scale.
  // Returns { lines: [{ points }], ticks: [{ y, label }], min, max } for an SVG of width w, height h.
  function chartGeometry(seriesList, w, h, pad) {
    const p = pad || { l: 44, r: 8, t: 8, b: 22 };
    const all = seriesList.flat().map(pt => pt[1]).filter(v => Number.isFinite(v));
    if (!all.length) return { lines: seriesList.map(() => ({ points: '' })), ticks: [], min: 0, max: 0 };
    let min = Math.min(0, ...all);
    let max = Math.max(0, ...all);
    if (max - min < 2) { max += 1; min -= 1; }
    const span = max - min;
    const raw = span / 4;
    const mag = Math.pow(10, Math.floor(Math.log10(raw)));
    const step = [1, 2, 2.5, 5, 10].map(m => m * mag).find(s => s >= raw) || 10 * mag;
    min = Math.floor(min / step) * step;
    max = Math.ceil(max / step) * step;
    const longest = Math.max(...seriesList.map(s => s.length), 2);
    const x = i => p.l + (i / (longest - 1)) * (w - p.l - p.r);
    const y = v => p.t + (1 - (v - min) / (max - min)) * (h - p.t - p.b);
    const lines = seriesList.map(s => ({
      points: s.map((pt, i) => `${x(i).toFixed(1)},${y(pt[1]).toFixed(1)}`).join(' '),
      last: s.length ? { x: x(s.length - 1), y: y(s[s.length - 1][1]), v: s[s.length - 1][1] } : null,
    }));
    const ticks = [];
    for (let v = min; v <= max + step / 2; v += step) ticks.push({ y: y(v), label: pct(Math.round(v * 10) / 10, v % 1 ? 1 : 0), zero: Math.abs(v) < step / 1000 });
    return { lines, ticks, min, max };
  }

  return { matchScore, rankCompanies, rankCommands, parseCompare, pct, money, shortDate, timeAgo, companyBrief, digest, compareRows, compareText, chartGeometry };
})();
