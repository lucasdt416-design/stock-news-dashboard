// Your portfolio: a private calendar link (signed-in people only). Calendar apps subscribe to it
// and show earnings, dividend and filing dates for the stocks saved to the account. The link's
// secret is shown once, right after it's made, and is never stored in the browser.

const CAL = { loaded: false, tried: false, on: false, since: '', url: '', busy: false };

function calBox() {
  return document.getElementById('pfCal');
}

// Asks once per sign-in. If that fails, the box stays hidden until the page is loaded again.
async function calLoad() {
  if (CAL.tried) return;
  CAL.tried = true;
  try {
    const { status, body } = await acCall('/api/calendar');
    if (status === 200 && body) {
      CAL.on = body.on === true;
      CAL.since = typeof body.since === 'string' ? body.since : '';
      CAL.loaded = true;
    }
  } catch (e) { /* stays hidden */ }
  if (CAL.loaded) calRender();
}

function calDay(iso) {
  const day = String(iso || '').slice(0, 10);
  return /^\d{4}-\d{2}-\d{2}$/.test(day) ? pfDay(day) : 'earlier';
}

function calSay(message) {
  const say = document.getElementById('pfCalSay');
  say.textContent = message || '';
  say.hidden = !message;
}

function calRender(message) {
  const box = calBox();
  if (!box) return;
  // The link is a secret: it's on the page only while it's being shown.
  if (!CAL.url) document.getElementById('pfCalUrl').value = '';
  if (!ACCT.available || !ACCT.signedIn) {
    Object.assign(CAL, { loaded: false, tried: false, on: false, since: '', url: '' });
    document.getElementById('pfCalUrl').value = '';
    box.hidden = true;
    return;
  }
  if (!CAL.loaded) { box.hidden = true; calLoad(); return; }
  box.hidden = false;
  const text = document.getElementById('pfCalText');
  const actions = document.getElementById('pfCalActions');
  const linkRow = document.getElementById('pfCalLinkRow');
  const button = (click, label, cls) => pfEl('button', { type: 'button', class: cls || 'pf-link', data: { click }, text: label, disabled: CAL.busy });
  if (CAL.url) {
    text.textContent = 'Your calendar link is ready. Copy it into your calendar app now: for your safety it’s only shown this once.';
    document.getElementById('pfCalUrl').value = CAL.url;
    document.getElementById('pfCalWebcal').setAttribute('href', CAL.url.replace(/^https:/, 'webcal:'));
    linkRow.hidden = false;
    actions.replaceChildren(button('calCreate', 'Make a new link'), button('calOff', 'Turn off', 'pf-link pf-danger'));
  } else if (CAL.on) {
    text.textContent = `Your calendar link is on, made ${calDay(CAL.since)}. It was shown once when you made it. If you need it again, make a new one; the old one stops working.`;
    linkRow.hidden = true;
    actions.replaceChildren(button('calCreate', 'Make a new link'), button('calOff', 'Turn off', 'pf-link pf-danger'));
  } else {
    text.textContent = 'See earnings, dividend and filing dates for the stocks you hold in Google Calendar, Apple Calendar or Outlook. The calendar keeps itself up to date as your holdings change.';
    linkRow.hidden = true;
    actions.replaceChildren(button('calCreate', 'Make my calendar link', 'setup-yes'));
  }
  if (message !== undefined) calSay(message);
}

async function calCreate() {
  if (CAL.busy) return;
  if ((CAL.on || CAL.url) && !window.confirm('Make a new calendar link? The old one stops working, so any calendar using it stops updating until you add the new one.')) return;
  CAL.busy = true;
  calRender();
  const { status, body } = await acCall('/api/calendar', { method: 'POST' }).catch(() => ({ status: 0, body: null }));
  CAL.busy = false;
  const ok = status === 200 && body && typeof body.url === 'string' && body.url.startsWith(location.origin + '/api/ical/');
  if (!ok) { calRender(status === 429 ? 'Too many tries. Wait a minute, then try again.' : 'Couldn’t make a link just now. Nothing changed; try again in a little while.'); return; }
  Object.assign(CAL, { on: true, since: body.since || '', url: body.url });
  calRender('');
  document.getElementById('pfCalUrl').focus();
  document.getElementById('pfCalUrl').select();
}

async function calOff() {
  if (CAL.busy) return;
  if (!window.confirm('Turn off your calendar link? Calendars using it stop updating, and the dates already there stay until you remove the calendar.')) return;
  CAL.busy = true;
  calRender();
  const { status } = await acCall('/api/calendar', { method: 'DELETE' }).catch(() => ({ status: 0 }));
  CAL.busy = false;
  if (status !== 200) { calRender('Couldn’t turn it off just now. The link still works; try again in a little while.'); return; }
  Object.assign(CAL, { on: false, since: '', url: '' });
  calRender('Turned off. The old link no longer works.');
}

async function calCopy() {
  const input = document.getElementById('pfCalUrl');
  try {
    await navigator.clipboard.writeText(input.value);
    calSay('Copied.');
  } catch (e) {
    input.focus();
    input.select();
    calSay('Press Ctrl+C (or ⌘C) to copy the selected link.');
  }
}

Object.assign(PAGE_ACTIONS.click, {
  calCreate: () => calCreate(),
  calOff: () => calOff(),
  calCopy: () => calCopy(),
});
