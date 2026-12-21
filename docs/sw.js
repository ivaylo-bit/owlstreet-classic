// Owlstreet as an app: keeps a copy of the site so it opens without a connection, and handles clicks on its alerts.
// The newest version always comes first. The saved copy is only used when there is no connection, or a very slow one.
const C = 'owl-1', ROOT = new URL('./', location).pathname, HOME = new URL('./', location).href;
const FONTS = ['fonts.googleapis.com', 'fonts.gstatic.com'];

addEventListener('install', e => {
  skipWaiting();
  e.waitUntil(caches.open(C).then(c => c.addAll([HOME, 'logo.svg', 'manifest.webmanifest', 'app/icon-192.png', 'app/badge-96.png'])));
});
addEventListener('activate', e => e.waitUntil((async () => {
  for (const k of await caches.keys()) if (k.startsWith('owl-') && k !== C) await caches.delete(k);
  await clients.claim();
})()));

// The page: from the site, or the saved copy if that takes more than 4 seconds or fails.
async function page(e) {
  const c = await caches.open(C), old = await c.match(HOME);
  const net = fetch(e.request).then(async r => { if (r.ok) await c.put(HOME, r.clone()); return r; });
  if (!old) return net;
  e.waitUntil(net.catch(() => {}));
  const r = await Promise.race([net.catch(() => null), new Promise(f => setTimeout(f, 4000))]);
  return r?.ok ? r : old;
}
// The data: its address has a version in it. Only the newest one is kept, for use with any saved page.
async function data(e, f) {
  const c = await caches.open(C), hit = await c.match(e.request);
  const net = fetch(e.request).then(async r => {
    if (r.ok) { await c.put(e.request, r.clone()); for (const k of await c.keys()) if (k.url.startsWith(HOME + f + '?') && k.url !== e.request.url) await c.delete(k); }
    return r;
  });
  if (hit) { e.waitUntil(net.catch(() => {})); return hit; }
  const old = await c.match(HOME + f, {ignoreSearch:true});
  return old ? net.then(r => r.ok ? r : old, () => old) : net;
}
// Pictures, icons and fonts: the saved copy at once, renewed in the background. The newest 200 news pictures are kept.
async function rest(e) {
  const c = await caches.open(C), hit = await c.match(e.request);
  const net = fetch(e.request).then(async r => {
    if (r.ok) {
      await c.put(e.request, r.clone());
      if (!hit && e.request.url.startsWith(HOME + 'pics/news/')) { const ks = (await c.keys()).filter(k => k.url.startsWith(HOME + 'pics/news/')); for (const k of ks.slice(0, -200)) await c.delete(k); }
    }
    return r;
  });
  if (hit) { e.waitUntil(net.catch(() => {})); return hit; }
  return net;
}
addEventListener('fetch', e => {
  const r = e.request, u = new URL(r.url);
  if (r.method !== 'GET') return;
  if (FONTS.includes(u.hostname)) return e.respondWith(rest(e));
  if (u.origin !== location.origin || !u.pathname.startsWith(ROOT)) return;
  const f = u.pathname.slice(ROOT.length);
  if (r.mode === 'navigate') { if (!f || f === 'index.html') e.respondWith(page(e)); }
  else if (/^(data\.js|earnings\.json|reports\.json|co\/[A-Z-]+\.json)$/.test(f)) e.respondWith(data(e, f));
  else if (/^(pics|app)\/|^(logo\.svg|manifest\.webmanifest|stocks\.json|world\.json|lightweight-charts\.js)$/.test(f)) e.respondWith(rest(e));
});

// A click on an alert opens the calendar, in the window that is already open if there is one.
addEventListener('notificationclick', e => {
  e.notification.close();
  e.waitUntil((async () => {
    const w = (await clients.matchAll({type:'window', includeUncontrolled:true})).find(c => c.url.startsWith(HOME));
    if (!w) return clients.openWindow(HOME + '#calendar');
    w.postMessage('calendar');
    await w.focus();
  })());
});
