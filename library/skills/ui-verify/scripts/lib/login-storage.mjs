// Session handoff after a login (a11y and capture). Under load a browser can give a single new page a localStorage cut off from
// the rest of the context for its whole life: the page does not see what the login stored, and what it stores never reaches the
// pages opened later (measured 16.12.2026 with Chrome 159: about 1 in 100 pages with six parallel runs). The login page leaves the
// names of its localStorage keys (never their values); a page of the same origin that does not see them is opened again in a new tab.
// The login page itself can be the cut-off one: then the snapshot holds keys only it sees (an application that does not see its
// session may store a key of its own). Keys that the first page with missing keys does not see in two tabs in a row are taken for
// such keys and left out of the snapshot for the rest of the run (one warning), so later pages are not opened again for them.

export const LOGIN_STORAGE_ATTEMPTS = 3;
export const LOGIN_STORAGE_CODE = 'login-storage-isolated';
export const LOGIN_SNAPSHOT_CODE = 'login-storage-snapshot';
const MAX_KEYS = 200;

// Fixed page function (no configuration data is spliced into it). `snapshot`: origin, protocol and key names of localStorage.
// `missing`: the keys of the snapshot this page does not see (names stay in the process, never in a report); null on another origin (file: pages share the opaque origin
// "null", so the protocol decides) or without a readable localStorage.
export function storageScript(args) {
  try {
    if (args.op === 'snapshot') {
      const keys = [];
      for (let i = 0; i < localStorage.length; i++) keys.push(localStorage.key(i));
      return { origin: location.origin, protocol: location.protocol, keys };
    }
    if (args.op === 'missing') {
      const s = args.snapshot;
      if (location.protocol !== s.protocol || (s.protocol !== 'file:' && location.origin !== s.origin)) return null;
      return s.keys.filter((k) => localStorage.getItem(k) === null);
    }
  } catch {
    return null;
  }
  return null;
}

// The snapshot of the login page, or null (no keys, no readable localStorage, a closed page): then nothing is checked.
// `open`: the first page with missing keys has not been seen yet; `previous`: that page and the keys its first tab did not see.
export async function takeSnapshot(page) {
  let s;
  try {
    s = await page.evaluate(storageScript, { op: 'snapshot' });
  } catch {
    return null;
  }
  if (!s || typeof s !== 'object' || Array.isArray(s) || typeof s.origin !== 'string' || typeof s.protocol !== 'string') return null;
  if (!Array.isArray(s.keys) || s.keys.length === 0 || !s.keys.every((k) => typeof k === 'string')) return null;
  return { origin: s.origin, protocol: s.protocol, keys: s.keys.slice(0, MAX_KEYS), open: true, previous: null };
}

// The snapshot keys the page does not see; empty when it sees them all or when this cannot be told.
export async function missingKeys(page, snapshot) {
  let names;
  try {
    names = await page.evaluate(storageScript, { op: 'missing', snapshot: { origin: snapshot.origin, protocol: snapshot.protocol, keys: snapshot.keys } });
  } catch {
    return [];
  }
  if (!Array.isArray(names)) return [];
  return names.filter((k) => typeof k === 'string' && snapshot.keys.includes(k));
}

export function isolationWarning(pageId, attempt, missing, last) {
  const why = 'the browser did not share the login session with this page, or the page removed the keys itself';
  const message = last
    ? `page ${pageId}: attempt ${attempt}: ${missing} key(s) stored by the login are still not visible; the page is used as it is (${why})`
    : `page ${pageId}: attempt ${attempt}: ${missing} key(s) stored by the login are not visible in this page; opening it again in a new tab (${why})`;
  return { code: LOGIN_STORAGE_CODE, level: 'warning', message };
}

export function snapshotWarning(pageId, dropped) {
  const message = `page ${pageId}: ${dropped} key(s) stored by the login are not visible in two tabs in a row; they are left out of the check `
    + 'for the rest of the run (the login page itself may have been cut off from the browser session, or the page removed the keys itself)';
  return { code: LOGIN_SNAPSHOT_CODE, level: 'warning', message };
}

// One check of a freshly loaded page: the warning goes to `notes`; true = open the page again in a new tab.
// The second tab of the first page with missing keys decides: keys missing in both tabs leave the snapshot, and the warning of the
// first tab is replaced by one snapshot warning; the page goes on in this tab unless other keys are missing too.
export async function needsNewTab({ page, snapshot, pageId, attempt, notes }) {
  if (!snapshot || snapshot.keys.length === 0) return false;
  let missing = await missingKeys(page, snapshot);
  const previous = snapshot.previous;
  snapshot.previous = null;
  if (previous && previous.pageId === pageId && attempt === 2) {
    const both = missing.filter((k) => previous.keys.includes(k));
    if (both.length) {
      snapshot.keys = snapshot.keys.filter((k) => !both.includes(k));
      if (notes.length && notes[notes.length - 1].code === LOGIN_STORAGE_CODE) notes.pop();
      notes.push(snapshotWarning(pageId, both.length));
      missing = missing.filter((k) => !both.includes(k));
    }
  }
  if (missing.length === 0) return false;
  if (snapshot.open) {
    snapshot.open = false;
    snapshot.previous = { pageId, keys: missing };
  }
  const last = attempt >= LOGIN_STORAGE_ATTEMPTS;
  notes.push(isolationWarning(pageId, attempt, missing.length, last));
  return !last;
}
