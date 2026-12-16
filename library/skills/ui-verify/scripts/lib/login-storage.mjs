// Session handoff after a login (a11y and capture). Under load a browser can give a single new page a localStorage cut off from
// the rest of the context for its whole life: the page does not see what the login stored, and what it stores never reaches the
// pages opened later (measured 16.12.2026 with Chrome 159: about 1 in 100 pages with six parallel runs). The login page leaves the
// names of its localStorage keys (never their values); a page of the same origin that does not see them is opened again in a new tab.

export const LOGIN_STORAGE_ATTEMPTS = 3;
export const LOGIN_STORAGE_CODE = 'login-storage-isolated';
const MAX_KEYS = 200;

// Fixed page function (no configuration data is spliced into it). `snapshot`: origin, protocol and key names of localStorage.
// `missing`: how many keys of the snapshot this page does not see; null on another origin (file: pages share the opaque origin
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
      return s.keys.filter((k) => localStorage.getItem(k) === null).length;
    }
  } catch {
    return null;
  }
  return null;
}

// The snapshot of the login page, or null (no keys, no readable localStorage, a closed page): then nothing is checked.
export async function takeSnapshot(page) {
  let s;
  try {
    s = await page.evaluate(storageScript, { op: 'snapshot' });
  } catch {
    return null;
  }
  if (!s || typeof s !== 'object' || Array.isArray(s) || typeof s.origin !== 'string' || typeof s.protocol !== 'string') return null;
  if (!Array.isArray(s.keys) || s.keys.length === 0 || !s.keys.every((k) => typeof k === 'string')) return null;
  return { origin: s.origin, protocol: s.protocol, keys: s.keys.slice(0, MAX_KEYS) };
}

// Number of snapshot keys the page does not see; 0 when it sees them all or when this cannot be told.
export async function missingKeys(page, snapshot) {
  let n;
  try {
    n = await page.evaluate(storageScript, { op: 'missing', snapshot });
  } catch {
    return 0;
  }
  return Number.isInteger(n) && n > 0 ? n : 0;
}

export function isolationWarning(pageId, attempt, missing, last) {
  const why = 'the browser did not share the login session with this page, or the page removed the keys itself';
  const message = last
    ? `page ${pageId}: attempt ${attempt}: ${missing} key(s) stored by the login are still not visible; the page is used as it is (${why})`
    : `page ${pageId}: attempt ${attempt}: ${missing} key(s) stored by the login are not visible in this page; opening it again in a new tab (${why})`;
  return { code: LOGIN_STORAGE_CODE, level: 'warning', message };
}

// One check of a freshly loaded page: the warning goes to `notes`; true = open the page again in a new tab.
export async function needsNewTab({ page, snapshot, pageId, attempt, notes }) {
  if (!snapshot) return false;
  const missing = await missingKeys(page, snapshot);
  if (!missing) return false;
  const last = attempt >= LOGIN_STORAGE_ATTEMPTS;
  notes.push(isolationWarning(pageId, attempt, missing, last));
  return !last;
}
