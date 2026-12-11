// Your portfolio: StockPulse on your phone. Adding the site to the home screen, and alerts on this
// device when a stock you hold or watch reports, files something important or has a big day.
//
// Alerts are opt in and per device. Turning them on asks the browser for a push address and sends it
// to /api/alerts with the tickers you hold or watch (never amounts). The daily run uses them to send
// at most one alert a day. Turning off deletes them. The tickers last sent are kept in this browser
// (stockpulse_alerts) so they're only sent again when they change.

const ALERTS_KEY = 'stockpulse_alerts';
const AL = { available: false, key: '', on: false, busy: false, installEvent: null, checked: false };

function alSupported() {
  return 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window && window.isSecureContext;
}

function alInstalled() {
  return (window.matchMedia && window.matchMedia('(display-mode: standalone)').matches) || navigator.standalone === true;
}

function alApple() {
  return /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1);
}

// Held companies StockPulse covers, plus the watchlist: the only tickers alerts can be about.
function alTickers() {
  const held = PF.holdings.map(h => pfCompany(h.t)).filter(Boolean);
  const watched = typeof wlWatched === 'function' ? wlWatched() : [];
  return [...new Set([...held, ...watched])].filter(t => KNOWN_SYMBOLS.has(t)).sort().slice(0, 100);
}

function alKeyBytes(key) {
  const text = String(key).replace(/-/g, '+').replace(/_/g, '/');
  const raw = atob(text + '='.repeat((4 - (text.length % 4)) % 4));
  return Uint8Array.from(raw, c => c.charCodeAt(0));
}

function alSameKey(sub) {
  const have = sub && sub.options && sub.options.applicationServerKey;
  if (!have) return true;
  const a = new Uint8Array(have), b = alKeyBytes(AL.key);
  return a.length === b.length && a.every((x, i) => x === b[i]);
}

function alSent() {
  try { return localStorage.getItem(ALERTS_KEY) || ''; } catch (e) { return ''; }
}

function alRemember(tickers) {
  try {
    if (tickers === null) localStorage.removeItem(ALERTS_KEY);
    else localStorage.setItem(ALERTS_KEY, JSON.stringify(tickers));
  } catch (e) { /* sent again next time */ }
}

async function alRegistration() {
  if (!alSupported()) return null;
  try { return (await navigator.serviceWorker.getRegistration('/')) || null; } catch (e) { return null; }
}

function alSay(message) {
  const say = document.getElementById('pfAlertsSay');
  if (!say) return;
  say.textContent = message || '';
  say.hidden = !message;
}

function alRender(message) {
  const box = document.getElementById('pfAlerts');
  if (!box) return;
  box.hidden = false;
  const install = document.getElementById('pfAlertsInstall');
  const text = document.getElementById('pfAlertsText');
  const actions = document.getElementById('pfAlertsActions');
  const note = document.getElementById('pfAlertsNote');
  const button = (click, label, cls) => pfEl('button', { type: 'button', class: cls || 'pf-link', data: { click }, text: label, disabled: AL.busy });

  const installed = alInstalled();
  if (installed) {
    install.textContent = 'StockPulse is on your home screen.';
  } else if (AL.installEvent) {
    install.replaceChildren(document.createTextNode('Open StockPulse like an app, from your home screen or dock. '),
      button('alInstall', 'Add StockPulse', 'setup-yes'));
  } else if (alApple()) {
    install.textContent = 'On iPhone or iPad: open this page in Safari, tap Share, then Add to Home Screen. Open StockPulse from the home screen to turn on alerts.';
  } else {
    install.textContent = 'To open StockPulse like an app, use your browser’s menu and choose Install or Add to Home screen.';
  }

  const needsHomeScreen = alApple() && !installed;
  note.hidden = !AL.available || (!alSupported() && !needsHomeScreen);
  if (!AL.available) {
    text.textContent = '';
    actions.replaceChildren();
  } else if (needsHomeScreen) {
    text.textContent = 'On iPhone and iPad, alerts work once StockPulse is on your home screen (iOS 16.4 or later).';
    actions.replaceChildren();
  } else if (!alSupported()) {
    text.textContent = 'This browser can’t show alerts from websites. Chrome, Edge, Firefox and Safari can.';
    actions.replaceChildren();
  } else if (AL.on) {
    const count = alTickers().length;
    text.textContent = count
      ? `Alerts are on for this device, for ${count === 1 ? 'the 1 stock' : `the ${count} stocks`} you hold or watch.`
      : 'Alerts are on for this device. Add a holding or watch a stock to get alerts about it.';
    actions.replaceChildren(button('alTest', 'Send a test alert'), button('alOff', 'Turn off', 'pf-link pf-danger'));
  } else {
    text.textContent = 'Get an alert when a stock you hold or watch reports earnings, files something important or has a big day. At most one a day, after the morning update.';
    actions.replaceChildren(button('alOn', 'Turn on alerts', 'setup-yes'));
  }
  if (message !== undefined) alSay(message);
}

async function alPost(path, method, payload) {
  return acCall(path, {
    method,
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(payload),
  }).catch(() => ({ status: 0, body: null }));
}

// Sends this device's tickers when they've changed since they were last sent.
async function alSync(sub, force) {
  const tickers = alTickers();
  if (!force && alSent() === JSON.stringify(tickers)) return true;
  const { status } = await alPost('/api/alerts', 'POST', Object.assign(sub.toJSON(), { tickers }));
  if (status !== 200) return false;
  alRemember(tickers);
  return true;
}

let alTimer = 0;
function alChanged() {
  if (!AL.on) return;
  clearTimeout(alTimer);
  alTimer = setTimeout(async () => {
    const reg = await alRegistration();
    const sub = reg && await reg.pushManager.getSubscription().catch(() => null);
    if (sub) await alSync(sub, false);
    alRender();
  }, 800);
}

async function alOn() {
  if (AL.busy) return;
  AL.busy = true;
  alRender('');
  try {
    const permission = await Notification.requestPermission();
    if (permission !== 'granted') {
      AL.busy = false;
      alRender(permission === 'denied'
        ? 'Your browser is blocking notifications from StockPulse. Allow them in the browser’s site settings, then try again.'
        : 'Alerts stay off.');
      return;
    }
    const reg = await navigator.serviceWorker.register('/sw.js', { scope: '/' });
    await navigator.serviceWorker.ready;
    let sub = await reg.pushManager.getSubscription();
    if (sub && !alSameKey(sub)) { await sub.unsubscribe(); sub = null; }
    if (!sub) sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: alKeyBytes(AL.key) });
    const ok = await alSync(sub, true);
    AL.busy = false;
    if (!ok) { alRender('Couldn’t turn alerts on just now. Try again in a little while.'); return; }
    AL.on = true;
    alRender('Alerts are on. Send a test to see one arrive.');
  } catch (e) {
    AL.busy = false;
    alRender('This browser couldn’t turn alerts on. Check that notifications are allowed for StockPulse, then try again.');
  }
}

async function alOff() {
  if (AL.busy) return;
  AL.busy = true;
  alRender('');
  const reg = await alRegistration();
  const sub = reg && await reg.pushManager.getSubscription().catch(() => null);
  let ok = true;
  if (sub) {
    const device = sub.toJSON();
    const { status } = await alPost('/api/alerts', 'DELETE', { endpoint: device.endpoint, keys: { auth: device.keys && device.keys.auth } });
    ok = status === 200;
    if (ok) await sub.unsubscribe().catch(() => {});
  }
  AL.busy = false;
  if (!ok) { alRender('Couldn’t turn alerts off just now. Try again in a little while.'); return; }
  AL.on = false;
  alRemember(null);
  alRender('Alerts are off, and this device’s alert details are deleted from StockPulse.');
}

async function alTest() {
  if (AL.busy) return;
  AL.busy = true;
  alRender('');
  const reg = await alRegistration();
  const sub = reg && await reg.pushManager.getSubscription().catch(() => null);
  if (!sub) { AL.busy = false; AL.on = false; alRemember(null); alRender('Alerts are off on this device. Turn them on again to get them.'); return; }
  const device = sub.toJSON();
  const { status, body } = await alPost('/api/alerts-test', 'POST', { endpoint: device.endpoint, keys: { auth: device.keys && device.keys.auth } });
  AL.busy = false;
  if (status === 404 || (body && body.gone)) {
    AL.on = false;
    alRemember(null);
    alRender('This device’s alerts had stopped working. Turn them on again to get them.');
  } else if (status === 429) {
    alRender('Too many tests. Wait a minute, then try again.');
  } else {
    alRender(status === 200 && body && body.sent ? 'Test sent. It should arrive in a few seconds.' : 'The test didn’t go through just now. Try again in a little while.');
  }
}

async function alInstall() {
  const prompt = AL.installEvent;
  if (!prompt) return;
  AL.installEvent = null;
  try { await prompt.prompt(); } catch (e) { /* the browser said no */ }
  alRender();
}

async function alInit() {
  if (AL.checked) return;
  AL.checked = true;
  try {
    const { status, body } = await acCall('/api/alerts');
    if (status === 200 && body && body.available === true && typeof body.key === 'string' && /^[A-Za-z0-9_-]{80,100}$/.test(body.key)) {
      AL.available = true;
      AL.key = body.key;
    }
  } catch (e) { /* alerts aren't offered */ }
  if (AL.available && alSupported() && Notification.permission === 'granted') {
    const reg = await alRegistration();
    const sub = reg && await reg.pushManager.getSubscription().catch(() => null);
    AL.on = Boolean(sub);
    if (sub) await alSync(sub, false);
  }
  alRender();
}

window.addEventListener('beforeinstallprompt', event => {
  event.preventDefault();
  AL.installEvent = event;
  alRender();
});
window.addEventListener('appinstalled', () => { AL.installEvent = null; alRender(); });
PF.listeners.push(alChanged);
document.addEventListener('followchange', alChanged);
Object.assign(PAGE_ACTIONS.click, {
  alOn: () => alOn(),
  alOff: () => alOff(),
  alTest: () => alTest(),
  alInstall: () => alInstall(),
});
alInit();
