// Owlstreet's alert server. Browsers that turn alerts on are kept here, and get a push message 5, 15 or 30 minutes before
// high-impact events, also when the site is closed. The calendar is read from the site's own data.js.
// Kept for each browser: its push address and the two keys that go with it, the minutes and the currencies. No name, account or IP address.
import {DurableObject} from 'cloudflare:workers';
import {newKeys, vapid, encrypt, unb64} from './webpush.js';

const LEADS = [5, 15, 30], MIN = 6e4;
const BATCH = 40;      // messages per run: the free plan allows 50 outside requests in one, and some are sent twice
const MOST = 50000;    // browsers kept at most
// Only the browser makers' own push services, so nobody can make this server call another address.
const HOSTS = /^(fcm\.googleapis\.com|([a-z0-9-]+\.)*push\.services\.mozilla\.com|([a-z0-9-]+\.)*push\.apple\.com|([a-z0-9-]+\.)*notify\.windows\.com)$/;

const hub = env => (env.LOCAL ? env.HUB : env.HUB.jurisdiction('eu')).getByName('hub');  // stored in the EU

export default {
  async fetch(req, env) {
    const origin = req.headers.get('Origin') || '', path = new URL(req.url).pathname;
    const head = {'Access-Control-Allow-Origin':env.SITE, 'Vary':'Origin', 'Cache-Control':'no-store'};
    const say = (o, status = 200) => Response.json(o, {status, headers:head});
    if (req.method === 'OPTIONS') return new Response(null, {status:204, headers:{...head, 'Access-Control-Allow-Methods':'GET, POST', 'Access-Control-Allow-Headers':'Content-Type', 'Access-Control-Max-Age':'86400'}});
    if (req.method === 'GET' && path === '/') return say(await hub(env).health());
    if (req.method === 'GET' && path === '/key') return say({key:await hub(env).key()});
    if (req.method !== 'POST' || path !== '/on' && path !== '/off') return say({error:'not found'}, 404);
    if (origin !== env.SITE) return say({error:'origin'}, 403);
    const text = await req.text(); if (text.length > 4000) return say({error:'too long'}, 413);
    let b; try { b = JSON.parse(text); } catch { return say({error:'json'}, 400); }
    const r = path === '/on' ? await hub(env).on(b, req.headers.get('CF-Connecting-IP') || '') : await hub(env).off(b?.endpoint);
    return say(r, r.error ? r.status : 200);
  },
  async scheduled(_, env) { await hub(env).tick(); },
};

const bytes = (s, n) => { try { return typeof s === 'string' && unb64(s).length === n; } catch { return false; } };
function pushUrl(s, local) {
  try { const u = new URL(s); return s.length < 1500 && (local && u.hostname === '127.0.0.1' || u.protocol === 'https:' && !u.port && !u.username && HOSTS.test(u.hostname)) ? u : null; } catch { return null; }
}

export class Hub extends DurableObject {
  constructor(ctx, env) {
    super(ctx, env);
    this.sql = ctx.storage.sql; this.kv = ctx.storage.kv; this.seen = new Map(); this.signed = new Map();
    this.sql.exec(`CREATE TABLE IF NOT EXISTS subs(id INTEGER PRIMARY KEY AUTOINCREMENT, endpoint TEXT UNIQUE NOT NULL, p256dh TEXT NOT NULL, auth TEXT NOT NULL, mins INTEGER NOT NULL, cur TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS by_mins ON subs(mins, id);
      CREATE TABLE IF NOT EXISTS jobs(t INTEGER NOT NULL, mins INTEGER NOT NULL, upto INTEGER NOT NULL, done INTEGER NOT NULL, PRIMARY KEY(t, mins));`);
  }
  // Our signing keys are made here on the first use and never leave this object, so there is no secret to keep anywhere else.
  async keys() {
    return this.k ||= await this.ctx.blockConcurrencyWhile(async () => { let k = this.kv.get('keys'); if (!k) this.kv.put('keys', k = await newKeys()); return k; });
  }
  async key() { return (await this.keys()).pub; }
  health() {
    const ev = this.kv.get('events') || [], n = ev.find(e => e.t > Date.now());
    return {ok:!!n && Date.now() - (this.kv.get('read') || 0) < 60 * MIN, read:new Date(this.kv.get('read') || 0).toISOString(), next:n ? {at:new Date(n.t).toISOString(), events:n.e.map(x => x.join(' '))} : null};
  }

  // Turning alerts on, or changing them. A new browser gets a first message right away, which also proves that its address works.
  async on(b, ip) {
    if (this.busy(ip)) return {error:'too many requests', status:429};
    const s = b?.sub, u = pushUrl(s?.endpoint, this.env.LOCAL), cur = Array.isArray(b?.cur) ? [...new Set(b.cur)].sort() : null;
    if (!u || !bytes(s.keys?.p256dh, 65) || !bytes(s.keys?.auth, 16) || !LEADS.includes(b.mins) || !cur || cur.length > 40 || !cur.every(c => typeof c === 'string' && /^[A-Z]{3}$/.test(c))) return {error:'bad request', status:400};
    const old = this.sql.exec('SELECT id FROM subs WHERE endpoint = ?', s.endpoint).toArray()[0];
    if (!old && this.sql.exec('SELECT COUNT(*) n FROM subs').one().n >= MOST) return {error:'full', status:503};
    if (!this.kv.get('events')) await this.tick();
    if (b.hello) {
      const r = await this.send({endpoint:s.endpoint, p256dh:s.keys.p256dh, auth:s.keys.auth}, JSON.stringify({on:b.mins, next:this.next(cur)}), 300);
      if (r !== 'ok') return {error:'push service said no', status:502};
    }
    this.sql.exec('INSERT INTO subs(endpoint, p256dh, auth, mins, cur) VALUES(?, ?, ?, ?, ?) ON CONFLICT(endpoint) DO UPDATE SET p256dh = excluded.p256dh, auth = excluded.auth, mins = excluded.mins, cur = excluded.cur',
      s.endpoint, s.keys.p256dh, s.keys.auth, b.mins, cur.join(','));
    await this.plan();
    return {ok:true};
  }
  off(endpoint) { if (typeof endpoint === 'string') this.sql.exec('DELETE FROM subs WHERE endpoint = ?', endpoint); return {ok:true}; }
  // At most 20 changes a minute from one connection. Only in memory, forgotten after that minute.
  busy(ip) {
    const m = Math.floor(Date.now() / MIN); if (this.minute !== m) { this.minute = m; this.seen.clear(); }
    const n = (this.seen.get(ip) || 0) + 1; this.seen.set(ip, n); return n > 20;
  }
  next(cur) { const n = (this.kv.get('events') || []).find(e => e.t > Date.now() && pick(e, cur).length); return n ? {t:n.t, e:pick(n, cur)} : null; }

  // Every 5 minutes: the calendar again, at most every 10 minutes. If it can't be read, the last one stays in use.
  async tick() {
    if (Date.now() - (this.kv.get('read') || 0) > 9.5 * MIN) try {
      const r = await fetch(`${this.env.DATA || this.env.SITE}/data.js?alerts=${Math.floor(Date.now() / MIN)}`, {signal:AbortSignal.timeout(20000)});
      if (!r.ok) throw new Error('data.js ' + r.status);
      const s = await r.text(), cal = JSON.parse(s.slice(s.indexOf('{'), s.lastIndexOf('}') + 1)).calendar, by = new Map(), now = Date.now();
      if (!Array.isArray(cal) || !cal.length) throw new Error('no calendar');
      for (const e of cal) {
        const t = Date.parse(e.t); if (e.impact !== 'High' || !(t > now && t < now + 45 * 864e5)) continue;
        by.set(t, [...(by.get(t) || []), [String(e.cur).slice(0, 3), String(e.title).slice(0, 120)]]);
      }
      this.kv.put('events', [...by].sort((a, b) => a[0] - b[0]).map(([t, e]) => ({t, e})));
      this.kv.put('read', now);
    } catch (e) { console.error('calendar not read:', e.message); }
    this.sql.exec('DELETE FROM jobs WHERE t < ?', Date.now() - 2 * 864e5);
    await this.plan();
  }
  // The alerts still to send, the earliest first: one for each moment with events and each of 5, 15 and 30 minutes.
  jobs() {
    const now = Date.now(), done = new Set(this.sql.exec('SELECT t, mins FROM jobs WHERE done = 1').toArray().map(j => j.t + ':' + j.mins)), out = [];
    for (const e of this.kv.get('events') || []) for (const mins of LEADS) if (e.t - now > MIN && !done.has(e.t + ':' + mins)) out.push({...e, mins, due:e.t - mins * MIN});
    return out.sort((a, b) => a.due - b.due);
  }
  async plan() {
    const j = this.jobs()[0];
    if (j) await this.ctx.storage.setAlarm(Math.max(j.due, Date.now())); else await this.ctx.storage.deleteAlarm();
  }
  // One run sends up to 40 messages, then the next run goes on where it stopped.
  async alarm() {
    const j = this.jobs()[0];
    if (j && j.due <= Date.now() + 500) {
      const from = this.sql.exec('SELECT upto FROM jobs WHERE t = ? AND mins = ?', j.t, j.mins).toArray()[0]?.upto || 0;
      const rows = this.sql.exec('SELECT * FROM subs WHERE mins = ? AND id > ? ORDER BY id LIMIT 200', j.mins, from).toArray(), go = [];
      let upto = from, all = rows.length < 200;
      for (const s of rows) {
        const e = pick(j, s.cur ? s.cur.split(',') : []);
        if (e.length) { if (go.length === BATCH) { all = false; break; } go.push([s, JSON.stringify({t:j.t, e})]); }
        upto = s.id;
      }
      const ttl = Math.max(60, Math.floor((j.t - Date.now()) / 1000)), again = [];  // not delivered after the event itself
      const one = async ([s, text], last) => { const r = await this.send(s, text, ttl); if (r === 'gone') this.off(s.endpoint); else if (r === 'later' && !last) again.push([s, text]); };
      await Promise.all(go.map(x => one(x)));
      if (again.length) { await new Promise(f => setTimeout(f, 2000)); await Promise.all(again.slice(0, 8).map(x => one(x, true))); }
      this.sql.exec('INSERT INTO jobs(t, mins, upto, done) VALUES(?, ?, ?, ?) ON CONFLICT(t, mins) DO UPDATE SET upto = excluded.upto, done = excluded.done', j.t, j.mins, upto, all ? 1 : 0);
    }
    await this.plan();
  }
  // 'ok', 'gone' (the browser took its permission back), 'later' (busy or no answer) or 'no'.
  async send(s, text, ttl) {
    try {
      const o = new URL(s.endpoint).origin; let v = this.signed.get(o);
      if (!v || v.at < Date.now() - 6 * 36e5) this.signed.set(o, v = {at:Date.now(), h:await vapid(await this.keys(), o, this.env.SITE)});
      const r = await fetch(s.endpoint, {method:'POST', redirect:'manual', signal:AbortSignal.timeout(10000), body:await encrypt(text, s.p256dh, s.auth),
        headers:{Authorization:v.h, TTL:String(ttl), Urgency:'high', 'Content-Encoding':'aes128gcm', 'Content-Type':'application/octet-stream'}});
      await r.body?.cancel();
      return r.ok ? 'ok' : r.status === 404 || r.status === 410 ? 'gone' : r.status === 429 || r.status >= 500 ? 'later' : 'no';
    } catch { return 'later'; }
  }
}
// The events of one moment that this browser wants: all of them, or only its currencies.
const pick = (e, cur) => cur.length ? e.e.filter(x => cur.includes(x[0])) : e.e;
