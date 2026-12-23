// Tests of firestore.rules, run by GitHub (.github/workflows/rules.yml) in a pretend database.
import {readFileSync} from 'node:fs';
import {test, before, after, beforeEach} from 'node:test';
import assert from 'node:assert';
import {initializeTestEnvironment as start, assertFails as no, assertSucceeds as yes} from '@firebase/rules-unit-testing';
import {doc, getDoc, setDoc, deleteDoc, updateDoc, writeBatch, increment, collection, query, limit, getDocs} from 'firebase/firestore';
let env; const who = uid => env.authenticatedContext(uid).firestore(), guest = () => env.unauthenticatedContext().firestore();
before(async () => { env = await start({projectId:'demo-owl', firestore:{rules:readFileSync(new URL('firestore.rules', import.meta.url), 'utf8')}}); });
after(() => env.cleanup()); beforeEach(() => env.clearFirestore());
// uid counts itself in cc, as the page does; by and to change what is added and where
const add = (db, uid, cc, by = 1, to = cc) => { const b = writeBatch(db); b.set(doc(db, 'counted', uid), {cc}); b.set(doc(db, 'counts/world'), {n:{[to]:increment(by)}}, {merge:true}); return b.commit(); };
const off = (db, uid, cc, by = -1) => { const b = writeBatch(db); b.delete(doc(db, 'counted', uid)); b.set(doc(db, 'counts/world'), {n:{[cc]:increment(by)}}, {merge:true}); return b.commit(); };
const total = async () => (await getDoc(doc(guest(), 'counts/world'))).data()?.n;

test('settings: only your own', async () => {
  const mine = {theme:'gold-ink', tz:'', h12:false, at:1}, a = who('ana'), b = who('bo');
  await yes(setDoc(doc(a, 'users/ana'), mine)); await yes(setDoc(doc(a, 'users/ana'), {...mine, name:'Ana', pic:'ocean'})); await yes(getDoc(doc(a, 'users/ana')));
  await no(getDoc(doc(b, 'users/ana'))); await no(setDoc(doc(b, 'users/ana'), mine)); await no(deleteDoc(doc(b, 'users/ana'))); await no(getDoc(doc(guest(), 'users/ana')));
  await no(getDocs(query(collection(a, 'users'), limit(5)))); await no(setDoc(doc(a, 'users/ana'), {...mine, more:1})); await yes(deleteDoc(doc(a, 'users/ana')));
});
test('each account counts once, in one country', async () => {
  const a = who('ana'), b = who('bo'); await yes(getDoc(doc(guest(), 'counts/world')));
  await yes(add(a, 'ana', 'BG')); await no(add(a, 'ana', 'BG')); await no(add(a, 'ana', 'DE')); await yes(add(b, 'bo', 'BG')); await yes(add(who('cy'), 'cy', 'ZZ'));
  assert.deepEqual(await total(), {BG:2, ZZ:1});
});
test('nothing else moves the totals', async () => {
  const a = who('ana'), b = who('bo'), w = db => doc(db, 'counts/world');
  await no(add(guest(), 'ana', 'BG')); await no(add(b, 'ana', 'BG')); await no(add(a, 'ana', 'BG', 2)); await no(add(a, 'ana', 'BG', 1, 'DE')); await no(add(a, 'ana', 'bg')); await no(add(a, 'ana', 'BGR'));
  await no(setDoc(doc(a, 'counted/ana'), {cc:'BG'})); await no(setDoc(w(a), {n:{BG:1}}));
  await yes(add(a, 'ana', 'BG'));
  await no(add(b, 'bo', 'BG', 5)); await no(add(b, 'bo', 'BG', -1)); await no(updateDoc(w(b), {'n.BG':increment(1)})); await no(updateDoc(w(a), {'n.BG':increment(1)})); await no(setDoc(w(b), {n:{}})); await no(deleteDoc(w(a)));
  const x = writeBatch(b); x.set(doc(b, 'counted/bo'), {cc:'DE'}); x.set(w(b), {n:{DE:1}}); await no(x.commit());  // would wipe the others
  const y = writeBatch(b); y.set(doc(b, 'counted/bo'), {cc:'DE'}); y.set(w(b), {n:{DE:increment(1)}, more:1}, {merge:true}); await no(y.commit());
  const z = writeBatch(b); z.set(doc(b, 'counted/bo'), {cc:'DE', more:1}); z.set(w(b), {n:{DE:increment(1)}}, {merge:true}); await no(z.commit());
  assert.deepEqual(await total(), {BG:1});
});
test('whose country it is stays private, and deleting the account takes it off', async () => {
  const a = who('ana'), b = who('bo'); await yes(add(a, 'ana', 'BG')); await yes(getDoc(doc(a, 'counted/ana')));
  await no(getDoc(doc(b, 'counted/ana'))); await no(getDoc(doc(guest(), 'counted/ana'))); await no(getDocs(query(collection(b, 'counted'), limit(5)))); await no(updateDoc(doc(a, 'counted/ana'), {cc:'DE'}));
  await no(deleteDoc(doc(a, 'counted/ana'))); await no(off(b, 'ana', 'BG')); await no(off(a, 'ana', 'BG', -2)); await no(off(a, 'ana', 'BG', 1)); await no(off(a, 'ana', 'DE'));
  await yes(off(a, 'ana', 'BG')); assert.deepEqual(await total(), {BG:0}); await no(off(a, 'ana', 'BG'));
});
test('the watchlist: your own, short names, at most 200', async () => {
  const mine = {theme:'gold-ink', tz:'', h12:false, at:1}, a = who('ana'), b = who('bo'), w = n => Array.from({length:n}, (_, i) => `K${i}`).join(',');
  await yes(setDoc(doc(a, 'users/ana'), {...mine, wm:'XAUUSD,EURUSD,BTCUSD,US-10Y-PRICE', wc:'AAPL,BRK.B,BF-B'}));
  await yes(setDoc(doc(a, 'users/ana'), {...mine, wm:'', wc:''})); await yes(setDoc(doc(a, 'users/ana'), {...mine, wm:w(200), wc:'A'.repeat(40)}));
  await no(setDoc(doc(b, 'users/ana'), {...mine, wm:'XAUUSD'})); await no(setDoc(doc(a, 'users/ana'), {...mine, wm:w(201)}));
  await no(setDoc(doc(a, 'users/ana'), {...mine, wc:'A'.repeat(41)})); await no(setDoc(doc(a, 'users/ana'), {...mine, wm:['XAUUSD']}));
  for (const bad of ['XAU USD', 'A,,B', ',A', 'A,', '<b>', 'A;B']) await no(setDoc(doc(a, 'users/ana'), {...mine, wc:bad}));
  await yes(deleteDoc(doc(a, 'users/ana'))); assert.equal((await getDoc(doc(a, 'users/ana'))).exists(), false);
});
