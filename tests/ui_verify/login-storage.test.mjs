// Tests of the session handoff check after a login (login-storage.mjs): the fixed page function and the pure helpers.
// A browser can give a single new page a localStorage cut off from the rest of the context; the check finds such a page by the
// key names the login left (never their values).
import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  LOGIN_STORAGE_ATTEMPTS, LOGIN_STORAGE_CODE, isolationWarning, missingKeys, storageScript, takeSnapshot,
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

test('storageScript missing: liczy klucze migawki niewidoczne na stronie; inny origin albo brak pamieci to null', () => {
  const snapshot = { origin: 'http://127.0.0.1:5000', protocol: 'http:', keys: ['session', 'theme'] };
  assert.equal(withPage({ protocol: 'http:', origin: 'http://127.0.0.1:5000', items: { session: 'x', theme: 'y' } }, () => storageScript({ op: 'missing', snapshot })), 0);
  assert.equal(withPage({ protocol: 'http:', origin: 'http://127.0.0.1:5000', items: { theme: 'y' } }, () => storageScript({ op: 'missing', snapshot })), 1);
  assert.equal(withPage({ protocol: 'http:', origin: 'http://127.0.0.1:5001', items: {} }, () => storageScript({ op: 'missing', snapshot })), null);
  assert.equal(withPage({ protocol: 'http:', origin: 'http://127.0.0.1:5000', throws: true }, () => storageScript({ op: 'missing', snapshot })), null);
  // file: pages have the opaque origin "null" in the browser: the protocol decides
  const file = { origin: 'null', protocol: 'file:', keys: ['session'] };
  assert.equal(withPage({ items: {} }, () => storageScript({ op: 'missing', snapshot: file })), 1);
  assert.equal(withPage({ protocol: 'http:', origin: 'http://localhost', items: {} }, () => storageScript({ op: 'missing', snapshot: file })), null);
  assert.equal(withPage({}, () => storageScript({ op: 'other' })), null);
});

test('takeSnapshot: tylko poprawny ksztalt z kluczami; blad strony, pusta pamiec i obcy wynik to brak migawki', async () => {
  const page = (value) => ({ async evaluate(fn, args) { assert.equal(fn, storageScript); assert.deepEqual(args, { op: 'snapshot' }); if (value instanceof Error) throw value; return value; } });
  assert.deepEqual(await takeSnapshot(page({ origin: 'null', protocol: 'file:', keys: ['a'] })), { origin: 'null', protocol: 'file:', keys: ['a'] });
  for (const bad of [null, [0, 0], { origin: 'null', protocol: 'file:', keys: [] }, { origin: 'null', protocol: 'file:', keys: [1] }, { keys: ['a'] }, new Error('closed')]) {
    assert.equal(await takeSnapshot(page(bad)), null, JSON.stringify(bad));
  }
  const many = Array.from({ length: 500 }, (_, i) => `k${i}`);
  assert.equal((await takeSnapshot(page({ origin: 'null', protocol: 'file:', keys: many }))).keys.length, 200);
});

test('missingKeys: liczba z funkcji strony; blad, null i obcy wynik to 0', async () => {
  const snapshot = { origin: 'null', protocol: 'file:', keys: ['a'] };
  const page = (value) => ({ async evaluate(fn, args) { assert.equal(fn, storageScript); assert.deepEqual(args, { op: 'missing', snapshot }); if (value instanceof Error) throw value; return value; } });
  assert.equal(await missingKeys(page(2), snapshot), 2);
  for (const v of [0, null, 'x', -1, 1.5, new Error('closed')]) assert.equal(await missingKeys(page(v), snapshot), 0, String(v));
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
