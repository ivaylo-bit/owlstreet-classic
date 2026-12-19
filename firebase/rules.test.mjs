// Tests of firestore.rules, run by GitHub (.github/workflows/rules.yml) in a pretend database.
import {readFileSync} from 'node:fs';
import {test, before, after, beforeEach} from 'node:test';
import {initializeTestEnvironment as start, assertFails as no, assertSucceeds as yes} from '@firebase/rules-unit-testing';
import {doc, getDoc, setDoc, deleteDoc, updateDoc, writeBatch, serverTimestamp as now, increment, collection, query, where, orderBy, limit, getDocs, Timestamp} from 'firebase/firestore';
const MOD = 'uHscQdbSUwNk4a0q51aFFCmg2GV2';
let env; const who = (uid, g = 'g-' + uid) => env.authenticatedContext(uid, {firebase:{sign_in_provider:'google.com', identities:{'google.com':[g]}}}).firestore(), guest = () => env.unauthenticatedContext().firestore();
before(async () => { env = await start({projectId:'demo-owl', firestore:{rules:readFileSync(new URL('firestore.rules', import.meta.url), 'utf8')}}); });
after(() => env.cleanup()); beforeEach(() => env.clearFirestore());
const raw = f => env.withSecurityRulesDisabled(c => f(c.firestore())), ago = s => Timestamp.fromMillis(Date.now() - s * 1000);
const topic = (uid, x = {}) => ({uid, name:'Ana', pic:'', title:'Hello there', text:'First one', cat:'general', at:now(), last:now(), n:0, gone:0, ...x});
const reply = (uid, t, x = {}) => ({topic:t, uid, name:'Bo', pic:'ocean', text:'Nice', at:now(), gone:0, ...x});
const turn = (uid, post, w, x = {}) => ({at:now(), post, w, t0:now(), c:w, g:'g-' + uid, ...x});
const putTopic = (db, uid, id = 't1', x = {}, t = {}) => { const b = writeBatch(db); b.set(doc(db, 'topics', id), topic(uid, x)); b.set(doc(db, 'turns', uid), turn(uid, id, 5, t)); return b.commit(); };
const putReply = (db, uid, id = 'p1', t = 't1', n = 1, x = {}, tn = {}) => { const b = writeBatch(db); b.set(doc(db, 'posts', id), reply(uid, t, x)); b.update(doc(db, 'topics', t), {n, last:now()}); b.set(doc(db, 'turns', uid), turn(uid, id, 1, tn)); return b.commit(); };
const seed = () => raw(async d => { await setDoc(doc(d, 'topics/t1'), topic('ana', {at:ago(99), last:ago(99)})); await setDoc(doc(d, 'posts/p0'), reply('bo', 't1', {at:ago(90)})); });
const EMPTY = {uid:'', name:'', pic:'', text:''};

test('settings: only your own', async () => {
  const mine = {theme:'gold-ink', tz:'', h12:false, at:1}, a = who('ana');
  await yes(setDoc(doc(a, 'users/ana'), mine)); await yes(setDoc(doc(a, 'users/ana'), {...mine, name:'Ana', pic:'ocean'})); await yes(getDoc(doc(a, 'users/ana')));
  await no(getDoc(doc(who('bo'), 'users/ana'))); await no(setDoc(doc(who('bo'), 'users/ana'), mine)); await no(deleteDoc(doc(who('bo'), 'users/ana'))); await no(getDoc(doc(guest(), 'users/ana'))); await no(getDoc(doc(who(MOD), 'users/ana')));
  await no(getDocs(query(collection(a, 'users'), limit(5)))); await no(setDoc(doc(a, 'users/ana'), {...mine, more:1})); await no(setDoc(doc(a, 'users/ana'), {...mine, name:'x'.repeat(90)})); await yes(deleteDoc(doc(a, 'users/ana')));
});
test('everyone reads the forum, at most 50 at a time', async () => {
  await seed(); const g = guest(); await yes(getDoc(doc(g, 'topics/t1'))); await yes(getDocs(query(collection(g, 'topics'), where('gone', '==', 0), orderBy('last', 'desc'), limit(30))));
  await yes(getDocs(query(collection(g, 'posts'), where('topic', '==', 't1'), orderBy('at'), limit(50)))); await no(getDocs(collection(g, 'topics'))); await no(getDocs(query(collection(g, 'posts'), limit(51))));
});
test('a topic', async () => {
  await yes(putTopic(who('ana'), 'ana'));
  await no(putTopic(guest(), 'bo', 't2')); await no(putTopic(who('bo'), 'ana', 't2')); const b = who('bo');
  for (const x of [{title:'  a  '}, {title:'x'.repeat(101)}, {text:'   '}, {text:'x'.repeat(3001)}, {cat:'vip'}, {n:5}, {gone:1}, {name:''}, {name:'x'.repeat(61)}, {name:'OwlStreet team'}, {name:'The Moderator'}, {name:'admin'}, {at:ago(0)}, {last:ago(-9999)}, {owner:true}, {pic:5}, {title:5}]) await no(putTopic(b, 'bo', 't2', x), JSON.stringify(x));
  await no(setDoc(doc(b, 'topics/t2'), topic('bo')));  // without a turn
  await no(putTopic(b, 'bo', 't2', {}, {w:1, c:1})); await no(putTopic(b, 'bo', 't2', {}, {g:'someone'})); await no(putTopic(b, 'bo', 't2', {}, {c:0})); await no(putTopic(b, 'bo', 't2', {}, {post:'t9'}));
});
test('a reply', async () => {
  await seed(); const b = who('bo'); await yes(putReply(b, 'bo'));
  const c = who('cy'); await no(putReply(c, 'cy', 'p2', 't1', 5)); await no(putReply(c, 'cy', 'p2', 't1', 1)); await no(putReply(c, 'bo', 'p2', 't1', 2)); await no(putReply(c, 'cy', 'p2', 't1', 2, {text:' '})); await no(putReply(c, 'cy', 'p2', 'none', 1)); await no(putReply(guest(), 'cy', 'p2', 't1', 2));
  await no((async () => { const w = writeBatch(c); w.set(doc(c, 'posts/p2'), reply('cy', 't1')); w.set(doc(c, 'turns/cy'), turn('cy', 'p2', 1)); await w.commit(); })());  // not counted
  await no(updateDoc(doc(c, 'topics/t1'), {n:2, last:now()})); await no(updateDoc(doc(c, 'topics/t1'), {title:'Mine now'})); await yes(putReply(c, 'cy', 'p2', 't1', 2));
});
test('the pace', async () => {
  await seed(); const a = who('cy'); await yes(putReply(a, 'cy')); await no(putReply(a, 'cy', 'p2', 't1', 2)); await no(deleteDoc(doc(a, 'turns/cy')));
  const t = x => raw(d => setDoc(doc(d, 'turns/cy'), {at:ago(30), post:'p1', w:1, t0:ago(3600), c:10, g:'g-cy', ...x})), t0 = async () => (await getDoc(doc(a, 'turns/cy'))).data().t0;
  await t({}); await no(putReply(a, 'cy', 'p2', 't1', 2)); await no(putReply(a, 'cy', 'p2', 't1', 2, {}, {t0:await t0(), c:1})); await yes(putReply(a, 'cy', 'p2', 't1', 2, {}, {t0:await t0(), c:11}));
  await t({at:ago(15)}); await no(putReply(a, 'cy', 'p3', 't1', 3, {}, {t0:await t0(), c:11}));
  await t({c:60}); await no(putReply(a, 'cy', 'p3', 't1', 3, {}, {t0:await t0(), c:61})); await t({c:57}); await no(putTopic(a, 'cy', 't3', {}, {t0:await t0(), c:62}));
  await t({c:60, at:ago(4000), t0:ago(90000)}); await no(putReply(a, 'cy', 'p3', 't1', 3, {}, {t0:await t0(), c:61})); await yes(putReply(a, 'cy', 'p3', 't1', 3));
  await t({at:ago(90000), t0:ago(90000)}); await yes(deleteDoc(doc(a, 'turns/cy')));
  // two posts in one go
  const b = who('bo'), w = writeBatch(b); w.set(doc(b, 'topics/a1'), topic('bo')); w.set(doc(b, 'topics/a2'), topic('bo')); w.set(doc(b, 'turns/bo'), turn('bo', 'a1', 5)); await no(w.commit());
  await no(getDoc(doc(b, 'turns/cy'))); await no(getDocs(query(collection(b, 'turns'), limit(5)))); await yes(getDocs(query(collection(who(MOD), 'turns'), where('at', '<', ago(5)), limit(5))));
});
test('removing', async () => {
  await seed(); const a = who('ana'), b = who('bo'), m = who(MOD);
  await no(updateDoc(doc(b, 'topics/t1'), {...EMPTY, title:'', gone:1})); await no(updateDoc(doc(a, 'posts/p0'), {...EMPTY, gone:1})); await no(updateDoc(doc(b, 'posts/p0'), {text:'edited'})); await no(updateDoc(doc(b, 'posts/p0'), {...EMPTY, text:'x', gone:1})); await no(updateDoc(doc(b, 'posts/p0'), {...EMPTY, gone:2, why:'spam'})); await no(updateDoc(doc(guest(), 'posts/p0'), {...EMPTY, gone:1}));
  await no(updateDoc(doc(a, 'topics/t1'), {...EMPTY, gone:1})); await no(deleteDoc(doc(a, 'topics/t1'))); await no(deleteDoc(doc(b, 'posts/p0')));
  await yes(updateDoc(doc(b, 'posts/p0'), {...EMPTY, gone:1})); await no(updateDoc(doc(b, 'posts/p0'), {gone:0})); await yes(updateDoc(doc(a, 'topics/t1'), {...EMPTY, title:'', gone:1})); await no(putReply(b, 'bo'));
  await seed(); await no(updateDoc(doc(m, 'posts/p0'), {...EMPTY, gone:2})); await no(updateDoc(doc(m, 'posts/p0'), {text:'my words', gone:2, why:'spam'})); await yes(updateDoc(doc(m, 'posts/p0'), {...EMPTY, gone:2, why:'spam'})); await yes(updateDoc(doc(m, 'topics/t1'), {...EMPTY, title:'', gone:2, why:'illegal'})); await yes(deleteDoc(doc(m, 'posts/p0')));
});
test('reports', async () => {
  await seed(); const c = who('cy'), r = (uid, x = {}) => ({kind:'posts', doc:'p0', topic:'t1', why:'spam', note:'', uid, at:now(), ...x});
  await yes(setDoc(doc(c, 'reports/p0_cy'), r('cy'))); await no(setDoc(doc(c, 'reports/p0_cy'), r('cy'))); await no(setDoc(doc(c, 'reports/other'), r('cy'))); await no(setDoc(doc(c, 'reports/p9_cy'), r('cy', {doc:'p9'}))); await no(setDoc(doc(c, 'reports/p0_bo'), r('bo')));
  await no(setDoc(doc(c, 'reports/t1_cy'), r('cy', {kind:'users', doc:'t1'}))); await no(setDoc(doc(c, 'reports/t1_cy'), r('cy', {kind:'topics', doc:'t1', note:'x'.repeat(501)}))); await no(getDoc(doc(c, 'reports/p0_cy'))); await no(setDoc(doc(guest(), 'reports/p0_x'), r('x')));
  const m = who(MOD); await yes(getDocs(query(collection(m, 'reports'), orderBy('at'), limit(50)))); await yes(deleteDoc(doc(m, 'reports/p0_cy')));
});
test('blocking', async () => {
  await seed(); const m = who(MOD), c = who('cy'); await no(setDoc(doc(c, 'bans/g-bo'), {name:'Bo', at:now()})); await yes(setDoc(doc(m, 'bans/g-cy'), {name:'Cy', at:now()}));
  await no(putTopic(c, 'cy', 't5')); await no(putReply(c, 'cy')); await no(setDoc(doc(c, 'reports/p0_cy'), {kind:'posts', doc:'p0', topic:'t1', why:'spam', note:'', uid:'cy', at:now()})); await yes(getDoc(doc(c, 'bans/g-cy'))); await no(getDoc(doc(c, 'bans/g-bo'))); await no(deleteDoc(doc(c, 'bans/g-cy')));
  const again = who('cy2', 'g-cy'); await no(putTopic(again, 'cy2', 't5', {}, {g:'g-cy'}));  // a new account of the same person
  await yes(setDoc(doc(c, 'users/cy'), {theme:'gold-ink', tz:'', h12:false, at:1})); await yes(deleteDoc(doc(m, 'bans/g-cy'))); await yes(putTopic(c, 'cy', 't5'));
});
test('as the page writes it', async () => {
  const a = who('ana'), b = who('bo'), m = who(MOD); await yes(putTopic(m, MOD, 't7', {name:'Owlstreet'})); await yes(putTopic(a, 'ana', 't1', {name:'Vladminov'}));
  const w = writeBatch(b); w.set(doc(b, 'posts/p1'), reply('bo', 't1')); w.update(doc(b, 'topics/t1'), {n:increment(1), last:now()}); w.set(doc(b, 'turns/bo'), turn('bo', 'p1', 1)); await yes(w.commit());
  const g = (await getDoc(doc(m, 'turns/bo'))).data().g, x = writeBatch(m); x.update(doc(m, 'posts/p1'), {...EMPTY, gone:2, why:'scam'}); x.set(doc(m, 'bans', g), {name:'Bo', at:now()}); await yes(x.commit());
  // an account that is being deleted empties its posts
  const mine = await getDocs(query(collection(a, 'topics'), where('uid', '==', 'ana'), limit(50))), y = writeBatch(a); mine.docs.forEach(d => y.update(d.ref, {...EMPTY, title:'', gone:1})); await yes(y.commit());
});
test('nothing else', async () => { await no(getDoc(doc(who('ana'), 'other/x'))); await no(setDoc(doc(who(MOD), 'other/x'), {a:1})); });
