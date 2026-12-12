// Your portfolio: "Your daily article" (signed-in people only, when the site has it switched on).
// A short article about the stocks saved to the account, written by Claude Haiku on this site's
// server from StockPulse's own stories and price moves. It's written only when the person asks for
// it, then kept for the day, so opening it again costs nothing. Shown as plain text only.

const ART = { tried: false, loaded: false, article: null, note: '', writing: false, busy: false, polls: 0, resetsAt: '' };

function artBox() {
  return document.getElementById('pfArticle');
}

function artTake(body) {
  if (!body || typeof body !== 'object') return;
  if (typeof body.resetsAt === 'string') ART.resetsAt = body.resetsAt;
  const a = body.article;
  if (a && typeof a.headline === 'string' && typeof a.body === 'string') {
    ART.article = {
      headline: a.headline.slice(0, 140),
      body: a.body.slice(0, 4100),
      tickers: Array.isArray(a.tickers) ? a.tickers.filter((t) => typeof t === 'string').slice(0, 60) : [],
      madeAt: typeof a.madeAt === 'string' ? a.madeAt : '',
    };
    ART.note = '';
  } else if (body.gaveUp === true && typeof body.error === 'string') {
    ART.note = body.error.slice(0, 200);
  }
  ART.writing = body.writing === true;
}

async function artLoad() {
  if (ART.tried) return;
  ART.tried = true;
  try {
    const { status, body } = await acCall('/api/article');
    if (status === 200 && body && body.available === true) {
      artTake(body);
      ART.loaded = true;
    }
  } catch (e) { /* stays hidden */ }
  if (ART.loaded) {
    artRender();
    if (ART.writing) artPoll();
  }
}

function artSay(message) {
  const say = document.getElementById('pfArticleSay');
  say.textContent = message || '';
  say.hidden = !message;
}

// "Written at 7:02 AM from what you held then: NVDA, AAPL."
function artMadeLine(a) {
  const at = new Date(a.madeAt);
  const when = a.madeAt && !Number.isNaN(at.getTime())
    ? 'at ' + at.toLocaleTimeString([], { hour: 'numeric', minute: '2-digit' }) : 'today';
  return `Written ${when} from what you held then: ${a.tickers.join(', ') || 'your holdings'}. A new one is ready to write tomorrow.`;
}

function artRender() {
  const box = artBox();
  if (!box) return;
  if (!ACCT.available || !ACCT.signedIn) {
    Object.assign(ART, { tried: false, loaded: false, article: null, note: '', writing: false, busy: false, polls: 0 });
    artSay('');
    box.hidden = true;
    return;
  }
  if (!ART.loaded) { box.hidden = true; artLoad(); return; }
  box.hidden = false;
  const a = ART.article;
  const read = document.getElementById('pfArticleRead');
  read.hidden = !a;
  if (a) {
    document.getElementById('pfArticleHeadline').textContent = a.headline;
    document.getElementById('pfArticleBody').textContent = a.body;
    document.getElementById('pfArticleMade').textContent = artMadeLine(a);
  }
  const button = document.getElementById('pfArticleGo');
  const waiting = ART.busy || ART.writing;
  button.hidden = Boolean(a) || Boolean(ART.note);
  button.disabled = waiting;
  button.textContent = waiting ? 'Writing your article…' : 'Write today’s article';
  if (ART.note) artSay(ART.note);
}

function artPoll() {
  if (ART.polls >= 8) {
    ART.writing = false;
    artSay('It’s taking longer than usual. Try again in a minute.');
    artRender();
    return;
  }
  ART.polls += 1;
  setTimeout(async () => {
    const { status, body } = await acCall('/api/article').catch(() => ({ status: 0, body: null }));
    if (status === 200) artTake(body);
    artRender();
    if (ART.writing) artPoll();
  }, 4000);
}

async function artGo() {
  if (ART.busy || ART.writing || ART.article) return;
  ART.busy = true;
  ART.polls = 0;
  artSay('');
  artRender();
  const { status, body } = await acCall('/api/article', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: '{}',
  }).catch(() => ({ status: 0, body: null }));
  ART.busy = false;
  if (status === 200 && body && body.empty === true) {
    artSay('Save at least one holding, and your article will be about it.');
  } else if (status === 200 || status === 202) {
    artTake(body);
    if (status === 202) ART.writing = true;
  } else if (status === 401) {
    artSay('You’ve been signed out. Sign in again to read your article.');
  } else if (status === 429 && body && typeof body.error === 'string') {
    artSay(body.error.slice(0, 200));
  } else {
    artSay('Couldn’t write it just now. Try again in a little while.');
  }
  artRender();
  if (ART.writing) artPoll();
}

Object.assign(PAGE_ACTIONS.click, {
  artGo: () => artGo(),
});
