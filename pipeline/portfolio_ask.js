// Your portfolio: "Ask about your stocks" (signed-in people only, when the site has it switched on).
// The question goes to this site's /api/ask, which asks Claude Haiku with the tickers saved to the
// account and StockPulse's own stories. 2 answers a day. A question that isn't about stocks only
// ever gets the site's fixed notice. Nothing here is kept in the browser.

const ASK = { tried: false, loaded: false, left: 0, limit: 2, resetsAt: '', busy: false };

function askBox() {
  return document.getElementById('pfAsk');
}

async function askLoad() {
  if (ASK.tried) return;
  ASK.tried = true;
  try {
    const { status, body } = await acCall('/api/ask');
    if (status === 200 && body && body.available === true) {
      askCount(body);
      ASK.loaded = true;
    }
  } catch (e) { /* stays hidden */ }
  if (ASK.loaded) askRender();
}

function askCount(body) {
  if (Number.isInteger(body.limit) && body.limit > 0) ASK.limit = body.limit;
  if (Number.isInteger(body.left) && body.left >= 0) ASK.left = Math.min(body.left, ASK.limit);
  if (typeof body.resetsAt === 'string') ASK.resetsAt = body.resetsAt;
}

// When new questions are allowed, in the visitor's own time: "7:00 PM".
function askResetTime() {
  const at = new Date(ASK.resetsAt);
  if (!ASK.resetsAt || Number.isNaN(at.getTime())) return 'tomorrow';
  return 'at ' + at.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' });
}

function askSay(message) {
  const say = document.getElementById('pfAskSay');
  say.textContent = message || '';
  say.hidden = !message;
}

function askShowAnswer(text) {
  const box = document.getElementById('pfAskAnswer');
  box.textContent = text || '';
  box.hidden = !text;
}

function askRender() {
  const box = askBox();
  if (!box) return;
  if (!ACCT.available || !ACCT.signedIn) {
    Object.assign(ASK, { tried: false, loaded: false, left: 0, busy: false });
    askShowAnswer('');
    askSay('');
    document.getElementById('pfAskInput').value = '';
    box.hidden = true;
    return;
  }
  if (!ASK.loaded) { box.hidden = true; askLoad(); return; }
  box.hidden = false;
  const input = document.getElementById('pfAskInput');
  const button = document.getElementById('pfAskGo');
  const none = ASK.left <= 0;
  input.disabled = ASK.busy || none;
  button.disabled = ASK.busy || none;
  button.textContent = ASK.busy ? 'Thinking…' : 'Ask';
  document.getElementById('pfAskLeft').textContent = none
    ? `You’ve used today’s ${ASK.limit} questions. You can ask more ${askResetTime()}.`
    : `${ASK.left} of ${ASK.limit} questions left today. Questions that aren’t about stocks don’t count.`;
}

async function askGo() {
  if (ASK.busy || ASK.left <= 0) return;
  const input = document.getElementById('pfAskInput');
  const question = input.value.replace(/\s+/g, ' ').trim();
  if (question.length < 3) { askSay('Type a question about a stock or the market first.'); return; }
  if (question.length > 400) { askSay('Keep it to 400 characters or fewer.'); return; }
  ASK.busy = true;
  askSay('');
  askShowAnswer('');
  askRender();
  const { status, body } = await acCall('/api/ask', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify({ question }),
  }).catch(() => ({ status: 0, body: null }));
  ASK.busy = false;
  if (body && typeof body === 'object') askCount(body);
  if (status === 200 && body && typeof body.answer === 'string') {
    askShowAnswer(body.answer);
    input.value = '';
  } else if (status === 200 && body && body.offTopic === true) {
    // The site's own words only: an off-topic question never shows anything from Claude.
    askSay('This only answers questions about stocks.');
  } else if (status === 401) {
    askSay('You’ve been signed out. Sign in again to ask.');
  } else if (status === 429 && body && typeof body.error === 'string') {
    askSay(body.error.slice(0, 200));
  } else {
    askSay('Couldn’t get an answer just now. It didn’t count; try again in a little while.');
  }
  askRender();
  if (status === 200) input.focus();
}

Object.assign(PAGE_ACTIONS.click, {
  askGo: () => askGo(),
});
