// Web Push without a library: the message is encrypted for one browser (RFC 8291, aes128gcm) and signed as ours (VAPID, RFC 8292).
const te = new TextEncoder();
export const b64 = b => btoa(String.fromCharCode(...new Uint8Array(b))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
export const unb64 = s => Uint8Array.from(atob(s.replace(/-/g, '+').replace(/_/g, '/')), c => c.charCodeAt(0));
const cat = (...a) => { const o = new Uint8Array(a.reduce((n, x) => n + x.length, 0)); let i = 0; for (const x of a) { o.set(x, i); i += x.length; } return o; };
const EC = {name:'ECDH', namedCurve:'P-256'}, SIGN = {name:'ECDSA', namedCurve:'P-256'};

export async function newKeys() {
  const k = await crypto.subtle.generateKey(SIGN, true, ['sign', 'verify']);
  return {pub: b64(await crypto.subtle.exportKey('raw', k.publicKey)), jwk: await crypto.subtle.exportKey('jwk', k.privateKey)};
}
// The signature for one push service, good for 12 hours.
export async function vapid(keys, origin, subject) {
  const key = await crypto.subtle.importKey('jwk', keys.jwk, SIGN, false, ['sign']);
  const part = o => b64(te.encode(JSON.stringify(o)));
  const body = `${part({typ:'JWT', alg:'ES256'})}.${part({aud:origin, exp:Math.floor(Date.now() / 1000) + 12 * 3600, sub:subject})}`;
  return `vapid t=${body}.${b64(await crypto.subtle.sign({name:'ECDSA', hash:'SHA-256'}, key, te.encode(body)))}, k=${keys.pub}`;
}
async function hkdf(salt, ikm, info, len) {
  const k = await crypto.subtle.importKey('raw', ikm, 'HKDF', false, ['deriveBits']);
  return new Uint8Array(await crypto.subtle.deriveBits({name:'HKDF', hash:'SHA-256', salt, info}, k, len * 8));
}
export async function encrypt(text, p256dh, auth) {
  const theirs = unb64(p256dh), me = await crypto.subtle.generateKey(EC, true, ['deriveBits']);
  const mine = new Uint8Array(await crypto.subtle.exportKey('raw', me.publicKey));
  const pub = await crypto.subtle.importKey('raw', theirs, EC, false, []);
  const shared = new Uint8Array(await crypto.subtle.deriveBits({name:'ECDH', public:pub}, me.privateKey, 256));
  const ikm = await hkdf(unb64(auth), shared, cat(te.encode('WebPush: info\0'), theirs, mine), 32);
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const cek = await hkdf(salt, ikm, te.encode('Content-Encoding: aes128gcm\0'), 16);
  const iv = await hkdf(salt, ikm, te.encode('Content-Encoding: nonce\0'), 12);
  const key = await crypto.subtle.importKey('raw', cek, 'AES-GCM', false, ['encrypt']);
  const enc = new Uint8Array(await crypto.subtle.encrypt({name:'AES-GCM', iv}, key, cat(te.encode(text), new Uint8Array([2]))));
  return cat(salt, new Uint8Array([0, 0, 16, 0, mine.length]), mine, enc);  // salt, record size 4096, our key, the message
}
