// Accounts: optional "Sign in with Google", so the same holdings and trades show on every device.
//
// Signed out (or on a copy of the site without accounts switched on) nothing changes: everything
// stays in this browser. Signed in, the holdings and trades are also saved to the person's own
// account through /api/portfolio, and nowhere else. The sign-in cookie is HttpOnly, so no script
// here can read it.
//
// Sync, in short: this browser remembers the account revision it last matched (stockpulse_sync)
// and whether it has changes the account hasn't seen yet. On each visit it compares that with the
// account's revision. When both sides changed, or a browser with its own portfolio signs in to an
// account that has a different one, the person picks which to keep; nothing is merged by guessing.
const SYNC_KEY = 'stockpulse_sync';
const ACCT = { available: false, signedIn: false, email: '', rev: 0, dirty: false, adopting: false, timer: null, busy: false };
const ACCT_SAVE_DELAY_MS = 1200;

function acReadSync() {
  try {
    const raw = JSON.parse(localStorage.getItem(SYNC_KEY) || 'null');
    if (raw && Number.isInteger(raw.rev) && raw.rev >= 0) return { rev: raw.rev, dirty: raw.dirty === true };
  } catch (e) { /* nothing remembered */ }
  return null;
}

function acWriteSync() {
  try { localStorage.setItem(SYNC_KEY, JSON.stringify({ rev: ACCT.rev, dirty: ACCT.dirty })); } catch (e) { /* remembered for this visit only */ }
}

function acForgetSync() {
  try { localStorage.removeItem(SYNC_KEY); } catch (e) { /* nothing stored */ }
}

function acDoc() {
  return { v: 1, holdings: PF.holdings, trades: RT.trades };
}

function acSame(a, b) {
  const pick = doc => JSON.stringify({ h: (doc && doc.holdings) || [], t: (doc && doc.trades) || [] });
  return pick(a) === pick(b);
}

function acCount(doc) {
  const h = (doc && doc.holdings ? doc.holdings.length : 0);
  const t = (doc && doc.trades ? doc.trades.length : 0);
  return `${plural(h, 'holding', 'holdings')} and ${plural(t, 'trade', 'trades')}`;
}

// Shows the account's copy here, replacing this browser's.
function acAdopt(doc) {
  ACCT.adopting = true;
  try {
    PF.holdings = PortfolioInput.readStored(JSON.stringify(doc || {}), SECTOR_NAMES).holdings;
    RT.trades = PortfolioTrades.clean((doc && doc.trades) || [], rtToday()).trades;
    pfSave();
    rtSave();
  } finally {
    ACCT.adopting = false;
  }
  pfRender();
  pfPriceAll();
}

async function acCall(path, options) {
  const res = await fetch(path, Object.assign({ credentials: 'same-origin', headers: { Accept: 'application/json' } }, options || {}));
  let body = null;
  try { body = await res.json(); } catch (e) { body = null; }
  return { status: res.status, body };
}

// Sends this browser's portfolio to the account. A 409 means another device saved first.
async function acPush() {
  if (!ACCT.signedIn || ACCT.busy) return;
  ACCT.busy = true;
  try {
    const { status, body } = await acCall('/api/portfolio', {
      method: 'PUT',
      headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
      body: JSON.stringify({ doc: acDoc(), rev: ACCT.rev }),
    });
    if (status === 200 && body && Number.isInteger(body.rev)) {
      ACCT.rev = body.rev;
      ACCT.dirty = false;
      acWriteSync();
      acShow();
    } else if (status === 409 && body) {
      ACCT.rev = Number(body.rev) || 0;
      acWriteSync();
      acOfferChoice(body.doc, 'Your portfolio was also changed on another device.');
    } else if (status === 401) {
      ACCT.signedIn = false;
      acShow('You’ve been signed out, so this change is only in this browser.');
    } else {
      acShow('Couldn’t save to your account just now. It’s saved in this browser and will be sent next time.');
    }
  } catch (e) {
    acShow('Couldn’t reach your account just now. It’s saved in this browser and will be sent next time.');
  } finally {
    ACCT.busy = false;
    // Changes made while this save was on its way go next.
    if (ACCT.dirty && ACCT.signedIn && !acChoosing()) acQueue();
  }
}

function acChoosing() {
  const box = document.getElementById('pfAccountChoice');
  return Boolean(box && !box.hidden);
}

function acQueue() {
  clearTimeout(ACCT.timer);
  ACCT.timer = setTimeout(acPush, ACCT_SAVE_DELAY_MS);
}

// Called after every save of holdings or trades in this browser.
function acChanged() {
  if (!ACCT.signedIn || ACCT.adopting) return;
  ACCT.dirty = true;
  acWriteSync();
  if (!acChoosing()) acQueue();
}

// Both sides have something different: the person picks. Nothing is sent until they do.
function acOfferChoice(accountDoc, why) {
  ACCT.pendingDoc = accountDoc || { holdings: [], trades: [] };
  const box = document.getElementById('pfAccountChoice');
  box.hidden = false;
  box.replaceChildren(
    pfEl('p', { class: 'pf-lead', text: why }),
    pfEl('p', { class: 'pf-note', text: `Your account has ${acCount(ACCT.pendingDoc)}. This browser has ${acCount(acDoc())}. Which should both keep?` }),
    pfEl('div', { class: 'pf-more-ways' }, [
      pfEl('button', { type: 'button', class: 'setup-yes', data: { click: 'acUseAccount' }, text: 'Use my account’s' }),
      pfEl('button', { type: 'button', class: 'pf-link', data: { click: 'acUseBrowser' }, text: 'Keep this browser’s' }),
    ]),
  );
}

function acCloseChoice() {
  const box = document.getElementById('pfAccountChoice');
  box.hidden = true;
  box.replaceChildren();
  ACCT.pendingDoc = null;
}

function acUseAccount() {
  const doc = ACCT.pendingDoc;
  acCloseChoice();
  ACCT.dirty = false;
  acWriteSync();
  acAdopt(doc);
  acShow('Showing the portfolio saved in your account.');
}

function acUseBrowser() {
  acCloseChoice();
  ACCT.dirty = true;
  acWriteSync();
  acPush();
}

// First look at the account on this visit.
async function acSyncOnLoad() {
  const { status, body } = await acCall('/api/portfolio');
  if (status !== 200 || !body) { acShow('Couldn’t reach your account just now. Showing what’s in this browser.'); return; }
  const remembered = acReadSync();
  const local = acDoc();
  const localEmpty = !local.holdings.length && !local.trades.length;
  const server = body.doc;
  const serverEmpty = !server || (!server.holdings.length && !server.trades.length);
  if (!remembered) {
    // This browser hasn't matched this account before.
    ACCT.rev = body.rev;
    if (serverEmpty && localEmpty) { acWriteSync(); return; }
    if (serverEmpty || acSame(server, local)) {
      ACCT.dirty = !acSame(server, local);
      acWriteSync();
      if (ACCT.dirty) acPush();
      return;
    }
    if (localEmpty) { acWriteSync(); acAdopt(server); return; }
    acOfferChoice(server, 'This browser and your account each have a portfolio.');
    return;
  }
  ACCT.dirty = remembered.dirty;
  if (body.rev === remembered.rev) {
    ACCT.rev = body.rev;
    if (ACCT.dirty) acPush();
    return;
  }
  ACCT.rev = body.rev;
  if (!ACCT.dirty || acSame(server, local)) {
    ACCT.dirty = false;
    acWriteSync();
    if (!acSame(server, local)) acAdopt(server);
    return;
  }
  acWriteSync();
  acOfferChoice(server, 'Your portfolio was changed on another device while this browser had changes of its own.');
}

async function acSignOut() {
  try { await acCall('/api/auth/logout', { method: 'POST' }); } catch (e) { /* signed out here anyway */ }
  ACCT.signedIn = false;
  acForgetSync();
  // A shared computer shouldn't keep someone's portfolio after they sign out.
  acAdopt({ holdings: [], trades: [] });
  try { localStorage.removeItem(PRICES_KEY); localStorage.removeItem('stockpulse_brief_seen'); } catch (e) { /* nothing stored */ }
  acShow('Signed out. Your portfolio is still in your account, and was removed from this browser.');
}

async function acDelete() {
  if (!window.confirm('Delete your StockPulse account and everything saved in it? This can’t be undone. What’s in this browser stays until you remove it.')) return;
  const { status } = await acCall('/api/account', { method: 'DELETE' }).catch(() => ({ status: 0 }));
  if (status !== 200) { acShow('Couldn’t delete your account just now. Nothing was removed; try again in a little while.'); return; }
  ACCT.signedIn = false;
  acForgetSync();
  acShow('Your account and everything saved in it were deleted. This browser still has its own copy; “Remove everything” clears it.');
}

// The account line at the top of the page.
function acShow(message) {
  const box = document.getElementById('pfAccount');
  if (!box) return;
  box.hidden = !ACCT.available;
  if (!ACCT.available) return;
  const text = document.getElementById('pfAccountText');
  const actions = document.getElementById('pfAccountActions');
  if (ACCT.signedIn) {
    text.textContent = ACCT.dirty && !acChoosing()
      ? `Signed in as ${ACCT.email}. Saving…`
      : `Signed in as ${ACCT.email}. Your portfolio is saved to your account and shows on any device you sign in on.`;
    actions.replaceChildren(
      pfEl('button', { type: 'button', class: 'pf-link', data: { click: 'acSignOut' }, text: 'Sign out' }),
      pfEl('button', { type: 'button', class: 'pf-link pf-danger', data: { click: 'acDelete' }, text: 'Delete my account' }),
    );
  } else {
    text.textContent = 'Sign in to keep your portfolio in your account and see it on your phone and computer. Signing in is optional; without it, everything stays in this browser.';
    actions.replaceChildren(pfEl('a', { class: 'setup-yes pf-google', href: '/api/auth/google', text: 'Sign in with Google' }));
  }
  const say = document.getElementById('pfAccountSay');
  say.textContent = message || '';
  say.hidden = !message;
  if (typeof calRender === 'function') calRender();
  if (typeof askRender === 'function') askRender();
  if (typeof artRender === 'function') artRender();
}

// What came back from Google, from the address (?signin=ok|failed|cancelled).
function acSignInResult() {
  const match = /[?&]signin=(ok|failed|cancelled)\b/.exec(location.search);
  if (!match) return '';
  try {
    const params = new URLSearchParams(location.search);
    params.delete('signin');
    const rest = params.toString();
    history.replaceState(null, '', location.pathname + (rest ? '?' + rest : '') + location.hash);
  } catch (e) { /* the address just keeps it */ }
  return { ok: '', failed: 'Signing in didn’t work. Nothing changed; try again.', cancelled: 'Sign-in was cancelled. Nothing changed.' }[match[1]];
}

PF.onSave.push(acChanged);

Object.assign(PAGE_ACTIONS.click, {
  acSignOut: () => acSignOut(),
  acDelete: () => acDelete(),
  acUseAccount: () => acUseAccount(),
  acUseBrowser: () => acUseBrowser(),
});

document.addEventListener('DOMContentLoaded', async () => {
  const message = acSignInResult();
  let status = 0;
  let body = null;
  try { ({ status, body } = await acCall('/api/account')); } catch (e) { status = 0; }
  // A copy of the site without accounts, or no functions at all (a local preview): nothing to show.
  if (status !== 200 || !body || body.available !== true) return;
  ACCT.available = true;
  ACCT.signedIn = body.signedIn === true;
  ACCT.email = String(body.email || '').slice(0, 254);
  if (!ACCT.signedIn) acForgetSync();
  acShow(message);
  if (ACCT.signedIn) await acSyncOnLoad();
  acShow(message);
});
