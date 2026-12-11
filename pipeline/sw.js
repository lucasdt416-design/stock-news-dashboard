// StockPulse's service worker, served at /sw.js. It does two things: shows an alert that the daily
// run sends to this device, and opens StockPulse when the alert is tapped. It caches nothing and
// never sees a page's requests, so the site works exactly as it does without it.
'use strict';

const HOME = '/portfolio.html';

// Only ever opens a page on this site, whatever an alert's data says.
function onThisSite(url) {
  try {
    const target = new URL(String(url || HOME), self.location.origin);
    return target.origin === self.location.origin ? target.href : null;
  } catch (e) {
    return null;
  }
}

function text(value, limit) {
  return String(value || '').replace(/[\u0000-\u0009\u000b-\u001f\u007f]+/g, ' ').slice(0, limit);
}

self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()));

self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) { data = {}; }
  if (!data || typeof data !== 'object') data = {};
  const url = onThisSite(data.url) || new URL(HOME, self.location.origin).href;
  event.waitUntil(self.registration.showNotification(text(data.title, 120) || 'StockPulse', {
    body: text(data.body, 400),
    tag: text(data.tag, 40) || 'stockpulse',
    icon: '/icons/icon-192.png',
    data: { url },
  }));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = onThisSite(event.notification.data && event.notification.data.url) || new URL(HOME, self.location.origin).href;
  event.waitUntil((async () => {
    const open = await self.clients.matchAll({ type: 'window', includeUncontrolled: true });
    const same = open.find(c => c.url === url && 'focus' in c);
    if (same) return same.focus();
    return self.clients.openWindow(url);
  })());
});
