// Owlstreet as an app: keeps a copy of the site so it opens without a connection, and shows its alerts and handles clicks on them.
// The newest version always comes first. The saved copy is only used when there is no connection, or a very slow one.
const C = 'owl-1', ROOT = new URL('./', location).pathname, HOME = new URL('./', location).href;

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
  if (u.origin !== location.origin || !u.pathname.startsWith(ROOT)) return;
  const f = u.pathname.slice(ROOT.length);
  if (r.mode === 'navigate') { if (!f || f === 'index.html') e.respondWith(page(e)); }
  else if (/^(data(-co|-news|-mkt)?\.js|earnings\.json|reports\.json|co\/[A-Z-]+\.json)$/.test(f)) e.respondWith(data(e, f));
  else if (/^(pics|app|logos|fonts)\/|^(logo\.svg|manifest\.webmanifest|world\.json)$/.test(f)) e.respondWith(rest(e));
});

// An alert from our server (push/ in the repository), also when the site is closed: {t: the moment, e: [[currency, title], ...]}, or
// {on: minutes, next: {t, e}} right after alerts were turned on. The text is written here, in the time zone and clock of Settings.
const saved = async c => { try { return await (await c.match('al/set')).json(); } catch { return {}; } };
async function alertIn(m) {
  const c = await caches.open(C), {tz, h12} = await saved(c), now = Date.now();
  const at = t => { const f = z => new Intl.DateTimeFormat('en-US', {timeZone:z, hour:'numeric', minute:'2-digit', hourCycle:h12 ? 'h12' : 'h23'}).format(t); try { return f(tz || undefined); } catch { return f(); } };
  const show = (title, body, tag) => registration.showNotification(title, {body, tag, icon:'app/icon-192.png', badge:'app/badge-96.png'});
  if (m?.on) return show('Alerts are on', `${m.on} min before high-impact events, also when Owlstreet is closed.${m.next ? ` Next: ${m.next.e[0].join(' ')}.` : ''}`, 'owl-on');
  if (!m?.t || !m.e?.length) return show('Owlstreet', 'A high-impact event is coming up. Open the calendar to see it.', 'owl-x');
  // Noted, so an open page doesn't send the same alert. Notes of past events are cleared.
  for (const k of await c.keys()) { const x = k.url.startsWith(HOME + 'al/') && +k.url.slice(HOME.length + 3); if (x && x < now - 864e5) await c.delete(k); }
  await c.put('al/' + m.t, new Response('1'));
  const left = Math.round((m.t - now) / 6e4), when = left > 0 ? `${at(m.t)}, in ${left} min` : at(m.t);
  return m.e.length === 1 ? show(m.e[0].join(' '), `High impact, at ${when}`, 'owl-' + m.t) : show(`${m.e.length} high-impact events at ${when}`, m.e.map(x => x.join(' ')).join('\n'), 'owl-' + m.t);
}
addEventListener('push', e => { let m = null; try { m = e.data.json(); } catch {} e.waitUntil(alertIn(m)); });
// The browser gave this site a new push address: tell the server, with the same choices.
addEventListener('pushsubscriptionchange', e => e.waitUntil((async () => {
  const {url, key, mins, cur} = await saved(await caches.open(C)); if (!url) return;
  const send = (p, o) => fetch(url + p, {method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(o)});
  const sub = e.newSubscription || await registration.pushManager.subscribe({userVisibleOnly:true, applicationServerKey:key});
  await send('/on', {sub:sub.toJSON(), mins, cur});
  if (e.oldSubscription && e.oldSubscription.endpoint !== sub.endpoint) await send('/off', {endpoint:e.oldSubscription.endpoint});
})()));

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
