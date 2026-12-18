// Tests of the session handoff check after a login (login-storage.mjs): the fixed page function and the pure helpers.
// A browser can give a single new page a localStorage cut off from the rest of the context; the check finds such a page by the
// key names the login left (never their values).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  LOGIN_SNAPSHOT_CODE, LOGIN_STORAGE_ATTEMPTS, LOGIN_STORAGE_CODE, isolationWarning, missingKeys, needsNewTab, snapshotWarning, storageScript,
  takeSnapshot,
} from '../../library/skills/ui-verify/scripts/lib/login-storage.mjs';

function withPage({ protocol = 'file:', origin = 'null', items = {}, throws = false }, fn) {
  const saved = ['location', 'localStorage'].map((k) => [k, Object.getOwnPropertyDescriptor(globalThis, k)]);
  const storage = {
    get length() { if (throws) throw new Error('SecurityError'); return Object.keys(items).length; },
    key: (i) => Object.keys(items)[i] ?? null,
    getItem: (k) => { if (throws) throw new Error('SecurityError'); return Object.hasOwn(items, k) ? items[k] : null; },
  };
  Object.defineProperty(globalThis, 'location', { value: { protocol, origin }, configurable: true });
  Object.defineProperty(globalThis, 'localStorage', { get() { if (throws) throw new Error('SecurityError'); return storage; }, configurable: true });
  try {
    return fn();
  } finally {
    for (const [k, d] of saved) {
      if (d) Object.defineProperty(globalThis, k, d);
      else delete globalThis[k];
    }
  }
}

test('storageScript snapshot: origin, protokol i nazwy kluczy, bez wartosci', () => {
  const s = withPage({ items: { session: 'secret-token-1', theme: 'dark' } }, () => storageScript({ op: 'snapshot' }));
  assert.deepEqual(s, { origin: 'null', protocol: 'file:', keys: ['session', 'theme'] });
  assert.ok(!JSON.stringify(s).includes('secret-token-1'));
});

test('storageScript missing: klucze migawki niewidoczne na stronie; inny origin albo brak pamieci to null', () => {
  const snapshot = { origin: 'http://127.0.0.1:5000', protocol: 'http:', keys: ['session', 'theme'] };
  assert.deepEqual(withPage({ protocol: 'http:', origin: 'http://127.0.0.1:5000', items: { session: 'x', theme: 'y' } }, () => storageScript({ op: 'missing', snapshot })), []);
  assert.deepEqual(withPage({ protocol: 'http:', origin: 'http://127.0.0.1:5000', items: { theme: 'y' } }, () => storageScript({ op: 'missing', snapshot })), ['session']);
  assert.equal(withPage({ protocol: 'http:', origin: 'http://127.0.0.1:5001', items: {} }, () => storageScript({ op: 'missing', snapshot })), null);
  assert.equal(withPage({ protocol: 'http:', origin: 'http://127.0.0.1:5000', throws: true }, () => storageScript({ op: 'missing', snapshot })), null);
  // file: pages have the opaque origin "null" in the browser: the protocol decides
  const file = { origin: 'null', protocol: 'file:', keys: ['session'] };
  assert.deepEqual(withPage({ items: {} }, () => storageScript({ op: 'missing', snapshot: file })), ['session']);
  assert.equal(withPage({ protocol: 'http:', origin: 'http://localhost', items: {} }, () => storageScript({ op: 'missing', snapshot: file })), null);
  assert.equal(withPage({}, () => storageScript({ op: 'other' })), null);
});

test('takeSnapshot: tylko poprawny ksztalt z kluczami; blad strony, pusta pamiec i obcy wynik to brak migawki', async () => {
  const page = (value) => ({ async evaluate(fn, args) { assert.equal(fn, storageScript); assert.deepEqual(args, { op: 'snapshot' }); if (value instanceof Error) throw value; return value; } });
  assert.deepEqual(await takeSnapshot(page({ origin: 'null', protocol: 'file:', keys: ['a'] })), { origin: 'null', protocol: 'file:', keys: ['a'], open: true, previous: null });
  for (const bad of [null, [0, 0], { origin: 'null', protocol: 'file:', keys: [] }, { origin: 'null', protocol: 'file:', keys: [1] }, { keys: ['a'] }, new Error('closed')]) {
    assert.equal(await takeSnapshot(page(bad)), null, JSON.stringify(bad));
  }
  const many = Array.from({ length: 500 }, (_, i) => `k${i}`);
  assert.equal((await takeSnapshot(page({ origin: 'null', protocol: 'file:', keys: many }))).keys.length, 200);
});

test('missingKeys: nazwy z funkcji strony, tylko klucze migawki; blad, null i obcy wynik to brak', async () => {
  const snapshot = { origin: 'null', protocol: 'file:', keys: ['a', 'b'], open: true, previous: null };
  const sent = { origin: 'null', protocol: 'file:', keys: ['a', 'b'] };
  const page = (value) => ({ async evaluate(fn, args) { assert.equal(fn, storageScript); assert.deepEqual(args, { op: 'missing', snapshot: sent }); if (value instanceof Error) throw value; return value; } });
  assert.deepEqual(await missingKeys(page(['b']), snapshot), ['b']);
  assert.deepEqual(await missingKeys(page(['b', 'zz', 3]), snapshot), ['b'], 'only names of the snapshot');
  for (const v of [0, null, 'x', 2, new Error('closed')]) assert.deepEqual(await missingKeys(page(v), snapshot), [], String(v));
});

// needsNewTab over a sequence of checks: each entry is what one tab does not see. Returns the answers, the notes and the snapshot.
async function checks(keys, steps) {
  const snapshot = { origin: 'null', protocol: 'file:', keys, open: true, previous: null };
  const notes = {};
  const answers = [];
  let evaluated = 0;
  for (const [pageId, attempt, missing] of steps) {
    notes[pageId] ||= [];
    const page = { async evaluate() { evaluated += 1; return missing; } };
    answers.push(await needsNewTab({ page, snapshot, pageId, attempt, notes: notes[pageId] }));
  }
  const codes = Object.fromEntries(Object.entries(notes).map(([id, n]) => [id, n.map((w) => `${w.code === LOGIN_STORAGE_CODE ? 'iso' : 'snap'}:${w.message.match(/attempt (\d)/)?.[1] ?? ''}`)]));
  return { answers, notes, codes, snapshot, evaluated: () => evaluated };
}

test('needsNewTab: prawdziwe odciecie (druga karta widzi klucze) zostawia migawke; nastepna strona ma pelne 3 proby', async () => {
  const r = await checks(['a'], [['p1', 1, ['a']], ['p1', 2, []], ['p2', 1, ['a']], ['p2', 2, ['a']], ['p2', 3, ['a']]]);
  assert.deepEqual(r.answers, [true, false, true, true, false]);
  assert.deepEqual(r.codes, { p1: ['iso:1'], p2: ['iso:1', 'iso:2', 'iso:3'] }, 'only the first page with missing keys can correct the snapshot');
  assert.deepEqual(r.snapshot.keys, ['a']);
  assert.match(r.notes.p2[2].message, /still not visible; the page is used as it is/);
});

test('needsNewTab: te same klucze niewidoczne w dwoch kartach pierwszej strony wypadaja z migawki z jednym ostrzezeniem', async () => {
  const r = await checks(['a', 'b'], [['p1', 1, ['a']], ['p1', 2, ['a']], ['p2', 1, ['a']]]);
  assert.deepEqual(r.answers, [true, false, false], 'the page goes on in its second tab, the next page is not opened again');
  assert.deepEqual(r.codes, { p1: ['snap:'], p2: [] });
  assert.deepEqual(r.snapshot.keys, ['b']);
  assert.equal(r.notes.p1[0].code, LOGIN_SNAPSHOT_CODE);
  assert.equal(r.notes.p1[0].level, 'warning');
  assert.match(r.notes.p1[0].message, /^page p1: 1 key\(s\) stored by the login are not visible in two tabs in a row; they are left out of the check for the rest of the run/);
  const all = await checks(['a'], [['p1', 1, ['a']], ['p1', 2, ['a']], ['p2', 1, ['a']]]);
  assert.deepEqual([all.answers, all.snapshot.keys, all.evaluated()], [[true, false, false], [], 2], 'an empty snapshot is not checked any more');
});

test('needsNewTab: inne brakujace klucze w drugiej karcie to dalej odciecie; stan pierwszej strony nie przechodzi na inna', async () => {
  const r = await checks(['a', 'b'], [['p1', 1, ['a']], ['p1', 2, ['a', 'b']], ['p1', 3, ['b']]]);
  assert.deepEqual(r.answers, [true, true, false]);
  assert.deepEqual(r.codes, { p1: ['snap:', 'iso:2', 'iso:3'] });
  assert.deepEqual(r.snapshot.keys, ['b']);
  // a page that ended with an error after its first tab: the next page starts afresh and nothing leaves the snapshot
  const other = await checks(['a'], [['p1', 1, ['a']], ['p2', 1, ['a']], ['p2', 2, ['a']]]);
  assert.deepEqual(other.codes, { p1: ['iso:1'], p2: ['iso:1', 'iso:2'] });
  assert.deepEqual(other.snapshot.keys, ['a']);
});

test('snapshotWarning: kod, poziom i liczba kluczy, bez nazw', () => {
  const w = snapshotWarning('home', 2);
  assert.deepEqual([w.code, w.level], ['login-storage-snapshot', 'warning']);
  assert.match(w.message, /^page home: 2 key\(s\) stored by the login are not visible in two tabs in a row; .*\(the login page itself may have been cut off from the browser session, or the page removed the keys itself\)$/);
});

test('isolationWarning: kod, poziom, id strony i proba; bez nazw kluczy; ostatnia proba mowi, ze audyt idzie dalej', () => {
  assert.equal(LOGIN_STORAGE_ATTEMPTS, 3);
  const again = isolationWarning('app', 1, 2, false);
  assert.deepEqual([again.code, again.level], [LOGIN_STORAGE_CODE, 'warning']);
  assert.equal(LOGIN_STORAGE_CODE, 'login-storage-isolated');
  assert.match(again.message, /^page app: attempt 1: 2 key\(s\) stored by the login are not visible in this page; opening it again in a new tab/);
  const last = isolationWarning('app', 3, 1, true);
  assert.match(last.message, /^page app: attempt 3: 1 key\(s\) stored by the login are still not visible; the page is used as it is/);
  for (const w of [again, last]) assert.match(w.message, /the browser did not share the login session with this page, or the page removed the keys itself/);
});
