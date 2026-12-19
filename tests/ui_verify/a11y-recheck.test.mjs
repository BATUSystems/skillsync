// The layout re-check of the contrast phase and the contrast counter (CORE-2800-UI-VERIFY-A11Y, Z5/K5): a text that had
// and still has no rectangle is not a shift, a text that appears, disappears or moves still is; the report says how much
// of the painted text was measured. The page script runs on a fake DOM, the runner on fake Playwright objects; no browser.
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import { PAGE_SCRIPT, createA11yRunner } from '../../library/skills/ui-verify/scripts/lib/a11y-page.mjs';
import { buildReport, renderMarkdown } from '../../library/skills/ui-verify/scripts/lib/a11y-report.mjs';
import { validateA11yConfig } from '../../library/skills/ui-verify/scripts/lib/a11y-config.mjs';

const CONFIG_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'uv-a11y-recheck-'));
after(() => fs.rmSync(CONFIG_DIR, { recursive: true, force: true }));
const plain = (v) => JSON.parse(JSON.stringify(v));

// ---------- a fake DOM whose elements have one rectangle or none ----------

const STYLE = {
  display: 'block', visibility: 'visible', opacity: '1', filter: 'none', backdropFilter: 'none', mixBlendMode: 'normal', maskImage: 'none',
  backgroundClip: 'border-box', backgroundImage: 'none', boxShadow: 'none', backgroundColor: 'rgba(0, 0, 0, 0)', color: 'rgb(0, 0, 0)',
  overflowX: 'visible', overflowY: 'visible', clip: 'auto', clipPath: 'none', pointerEvents: 'auto', fontSize: '16px', fontWeight: '400',
  getPropertyValue: () => '',
};

// `box`: [x, y, width, height] in document pixels, or null for an element that is not rendered. `lines`: the rectangles of
// its text when there is more than the box itself (a wrapped text).
function h(tag, { id = '', box = [0, 0, 40, 10], lines = null, style = {}, value, type, attrs = {} } = {}, ...children) {
  const node = {
    nodeType: 1, tagName: tag.toUpperCase(), id, box, lines, attrs: id ? { id, ...attrs } : { ...attrs }, isConnected: true, parentElement: null, shadowRoot: null,
    style_: { ...STYLE, ...style }, style: { getPropertyPriority: () => '' }, value, type,
    childNodes: children.map((c) => (typeof c === 'string' ? { nodeType: 3, data: c, parentElement: null } : c)),
    get children() { return this.childNodes.filter((c) => c.nodeType === 1); },
    get previousElementSibling() { const s = this.parentElement ? this.parentElement.children : []; return s[s.indexOf(this) - 1] || null; },
    getAttribute(n) { return Object.hasOwn(this.attrs, n) ? this.attrs[n] : null; },
    hasAttribute(n) { return Object.hasOwn(this.attrs, n); },
    matches: () => false,
    closest: () => null,
    contains(o) { for (let n = o; n; n = n.parentElement) if (n === this) return true; return false; },
    getBoundingClientRect() {
      const [x, y, width, height] = this.box || [0, 0, 0, 0];
      return { left: x, top: y, width, height, right: x + width, bottom: y + height };
    },
    getRootNode() { return this.root; },
  };
  for (const c of node.childNodes) c.parentElement = node;
  return node;
}

function dom(...children) {
  const body = Object.assign(h('body', { box: [0, 0, 400, 300] }, ...children), { scrollWidth: 400, scrollHeight: 300 });
  const html = Object.assign(h('html', { box: [0, 0, 400, 300] }, body), { scrollWidth: 400, scrollHeight: 300 });
  const flat = (n) => [n, ...n.childNodes.filter((c) => c.nodeType === 1).flatMap(flat)];
  const all = flat(html);
  const canvas = () => {
    let fill = '#000000';
    return { getContext: () => ({
      get fillStyle() { return fill; },
      set fillStyle(v) {
        const m = /^rgb\((\d+), (\d+), (\d+)\)$/.exec(v);
        if (m) fill = `#${m.slice(1).map((n) => Number(n).toString(16).padStart(2, '0')).join('')}`;
        else if (/^#[0-9a-f]{6}$/i.test(v)) fill = v;
      },
    }) };
  };
  const document = {
    body, documentElement: html, activeElement: body,
    querySelectorAll: (sel) => {
      if (sel === '*') return all;
      if (sel === '[id]') return all.filter((n) => n.id);
      const tags = sel.split(',').map((s) => s.trim().toUpperCase());
      return all.filter((n) => tags.includes(n.tagName));
    },
    createElement: canvas,
    getAnimations: () => fakeAnimations,
    // like a browser: a text of an element that is not rendered has no rectangles
    createRange: () => { let node = null; return { selectNodeContents(n) { node = n; }, getClientRects: () => {
      const { box, lines } = node.parentElement;
      return box ? (lines || [box]).map(([x, y, width, height]) => ({ left: x, top: y, width, height })) : [];
    } }; },
    createTreeWalker: (root) => {
      const list = flat(root).flatMap((n) => n.childNodes.filter((c) => c.nodeType === 3));
      let i = 0;
      return { nextNode: () => list[i++] || null };
    },
    elementFromPoint: (x, y) => all.filter((n) => n.box && x >= n.box[0] && y >= n.box[1] && x < n.box[0] + n.box[2] && y < n.box[1] + n.box[3]).at(-1) || null,
    elementsFromPoint: () => [],
  };
  for (const n of all) n.root = document;
  const sandbox = { document, scrollX: 0, scrollY: 0, innerWidth: 400, innerHeight: 300, scrollTo() {}, NodeFilter: { SHOW_TEXT: 4 }, getComputedStyle: (n) => n.style_ };
  const fn = vm.runInNewContext(`(${PAGE_SCRIPT})`, sandbox);
  const add = (node, parent = body) => {
    node.parentElement = parent;
    for (const n of flat(node)) n.root = document;
    parent.childNodes.push(node);
    all.push(...flat(node));
  };
  return { call: (args) => fn(args).then(plain), add };
}

// The animations that `document.getAnimations()` of the fake page returns (set by a test before it makes the page).
let fakeAnimations = [];

const detach = (node) => { node.isConnected = false; node.box = null; };

// Two visible texts and one that is not rendered.
function three() {
  const ok = h('p', { id: 'ok', box: [0, 0, 40, 10] }, 'good');
  const low = h('p', { id: 'low', box: [0, 20, 40, 10] }, 'pale');
  const gone = h('p', { id: 'gone', box: null, style: { display: 'none' } }, 'never painted');
  return { ok, low, gone, page: dom(ok, low, gone) };
}
async function shiftedAfter(change, make = three) {
  const t = make();
  await t.page.call({ op: 'collect', want: { contrast: true }, limits: { contrast: 100 } });
  change(t);
  return (await t.page.call({ op: 'recheck' })).shifted;
}

test('Z5 skrypt strony: tekst, ktory nie mial i nie ma prostokata, nie jest przesunieciem', async () => {
  assert.equal(await shiftedAfter(() => {}), 0);
});

test('Z5 skrypt strony: element bez prostokata, ktory zniknal z DOM, nie jest przesunieciem', async () => {
  assert.equal(await shiftedAfter(({ gone }) => detach(gone)), 0);
});

test('Z5 skrypt strony: tekst, ktory znika, przesuwa sie, zmienia rozmiar albo sie pojawia, dalej jest przesunieciem', async () => {
  const changes = {
    'hidden by style': ({ ok }) => { ok.box = null; },
    'removed from the document': ({ ok }) => detach(ok),
    // a detached node that still answers with its old rectangle is gone all the same
    'detached, stale rectangle': ({ ok }) => { ok.isConnected = false; },
    'text removed': ({ ok }) => { ok.childNodes = []; },
    'moved down': ({ ok }) => { ok.box = [0, 2, 40, 10]; },
    'moved right': ({ ok }) => { ok.box = [2, 0, 40, 10]; },
    'wider': ({ ok }) => { ok.box = [0, 0, 60, 10]; },
    'taller': ({ ok }) => { ok.box = [0, 0, 40, 14]; },
    appeared: ({ gone }) => { gone.box = [0, 40, 40, 10]; },
  };
  for (const [name, change] of Object.entries(changes)) assert.equal(await shiftedAfter(change), 1, name);
  assert.equal(await shiftedAfter(({ ok, low }) => { ok.box = null; low.box = [0, 30, 40, 10]; }), 2, 'each text counts');
  assert.equal(await shiftedAfter(({ ok }) => { ok.box = [0.5, 0, 40, 10]; }), 0, 'within the tolerance of 1 px');
});

test('Z5 skrypt strony: pole z wartoscia i z podpowiedzia bez prostokata tak samo', async () => {
  const fields = () => {
    const value = h('input', { id: 'v', type: 'text', value: 'x', box: null, style: { display: 'none' } });
    const hint = h('input', { id: 'h', type: 'text', value: '', attrs: { placeholder: 'hint' }, box: null, style: { display: 'none' } });
    const shown = h('input', { id: 's', type: 'text', value: 'y', box: [0, 40, 80, 20] });
    return { value, hint, shown, page: dom(value, hint, shown) };
  };
  assert.equal(await shiftedAfter(() => {}, fields), 0);
  assert.equal(await shiftedAfter(({ value, hint }) => { detach(value); detach(hint); }, fields), 0);
  assert.equal(await shiftedAfter(({ value }) => { value.box = [0, 0, 80, 20]; }, fields), 1);
  assert.equal(await shiftedAfter(({ hint }) => { hint.box = [0, 0, 80, 20]; }, fields), 1);
  assert.equal(await shiftedAfter(({ shown }) => { shown.box = null; }, fields), 1);
  assert.equal(await shiftedAfter(({ shown }) => detach(shown), fields), 1);
});

// A text in two lines; the first one stays where it is in every change below.
const TWO = [[0, 0, 40, 10], [0, 12, 30, 10]];
function wrapped(lines = TWO) {
  const ok = h('p', { id: 'ok', box: [0, 0, 40, 24], lines }, 'good, in two lines');
  return { ok, page: dom(ok) };
}
// `count` lines of 1 px below one another.
const stack = (count) => Array.from({ length: count }, (_, i) => [0, i * 3, 40, 2]);
const shiftedLines = (before, after) => shiftedAfter(({ ok }) => { ok.lines = after; }, () => wrapped(before));

test('Z5 skrypt strony: przesunieta, zmieniona, dopisana albo usunieta dalsza linia jest przesunieciem', async () => {
  const [first, second] = TWO;
  const changes = {
    'second line moved down': [first, [0, 18, 30, 10]],
    'second line moved right': [first, [5, 12, 30, 10]],
    'second line wider': [first, [0, 12, 38, 10]],
    'second line taller': [first, [0, 12, 30, 14]],
    'line appended': [first, second, [0, 24, 20, 10]],
    'line removed': [first],
  };
  for (const [name, after] of Object.entries(changes)) assert.equal(await shiftedLines(TWO, after), 1, name);
  assert.equal(await shiftedLines(TWO, TWO), 0);
  assert.equal(await shiftedLines(TWO, [first, [0.5, 12.5, 30, 10]]), 0, 'within the tolerance of 1 px');
  assert.equal(await shiftedLines(TWO, [first, [0, 18, 36, 10]]), 1, 'one element counts once');
});

test('Z5 skrypt strony: ponad limit 40 prostokatow liczba dalej sie liczy, polozenie tylko do limitu', async () => {
  const moved = (lines, i) => lines.map((r, k) => (k === i ? [r[0] + 5, r[1], r[2], r[3]] : r));
  assert.equal(await shiftedLines(stack(45), stack(45)), 0);
  assert.equal(await shiftedLines(stack(45), stack(46)), 1, 'appended past the limit');
  assert.equal(await shiftedLines(stack(45), stack(40)), 1, 'cut back to the limit');
  assert.equal(await shiftedLines(stack(40), stack(41)), 1, 'grown past the limit');
  assert.equal(await shiftedLines(stack(45), moved(stack(45), 39)), 1, 'the last sampled rectangle');
  // rectangles past the limit are not sampled: where they are does not change what was measured
  assert.equal(await shiftedLines(stack(45), moved(stack(45), 40)), 0);
});

const late = (over = {}) => h('p', { id: 'late', box: [0, 60, 40, 10], ...over }, 'late');

test('Z5 skrypt strony: nowy wezel z narysowanym tekstem po zebraniu jest przesunieciem, nienarysowany nie', async () => {
  const added = (...nodes) => shiftedAfter(({ page }) => nodes.forEach((n) => page.add(n)));
  assert.equal(await added(late()), 1);
  assert.equal(await added(late(), late({ id: 'more' })), 2, 'each text counts');
  assert.equal(await added(h('input', { type: 'text', value: 'x', box: [0, 60, 80, 20] })), 1, 'a new field with a value');
  assert.equal(await added(late({ box: null, style: { display: 'none' } })), 0, 'not rendered');
  assert.equal(await added(late({ style: { display: 'none' } })), 0, 'display none');
  assert.equal(await added(late({ style: { visibility: 'hidden' } })), 0, 'visibility hidden');
  assert.equal(await added(late({ style: { opacity: '0' } })), 0, 'opacity 0');
  assert.equal(await added(h('p', { box: [0, 60, 40, 10] }), h('script', { box: [0, 60, 40, 10] }, 'x'), h('input', { type: 'text', value: '', box: [0, 80, 80, 20] })), 0, 'no text');
  // inserted in the place of a hidden text
  assert.equal(await shiftedAfter(({ gone, page }) => { detach(gone); page.add(late()); }), 1);
  // an element without text at collection gets one
  const empty = h('p', { box: [0, 60, 40, 10] });
  const filled = () => ({ page: dom(h('p', { box: [0, 0, 40, 10] }, 'good'), empty) });
  assert.equal(await shiftedAfter(() => { empty.childNodes.push({ nodeType: 3, data: 'now', parentElement: empty }); }, filled), 1);
});

test('Z5 skrypt strony: elementy ponad limitem zbierania nie sa nowe; nowy wezel na ucietej liscie dalej jest przesunieciem', async () => {
  const t = three();
  assert.equal((await t.page.call({ op: 'collect', want: { contrast: true }, limits: { contrast: 1 } })).contrast.truncated, true);
  assert.equal((await t.page.call({ op: 'recheck' })).shifted, 0);
  t.page.add(late());
  assert.equal((await t.page.call({ op: 'recheck' })).shifted, 1);
});

test('Z5 skrypt strony: nowy tekst w otwartym shadow root jest przesunieciem', async () => {
  const host = h('div', { box: [0, 60, 40, 10] });
  const inside = h('div', { box: [0, 60, 40, 10] });
  host.shadowRoot = { nodeType: 11, tagName: '', childNodes: [inside], querySelectorAll: () => [inside] };
  const t = { page: dom(host) };
  await t.page.call({ op: 'collect', want: { contrast: true }, limits: { contrast: 10 } });
  const added = late();
  added.parentElement = inside;
  added.root = inside.root = host.shadowRoot;
  inside.childNodes.push(added);
  assert.equal((await t.page.call({ op: 'recheck' })).shifted, 1);
});

// ---------- CORE-2900-UIV-PAINT P2/K3/K5: a change of the look between the collection and the re-check ----------

// The look of a text (visibility, effective opacity, colour) is read when the texts are collected and again at the re-check:
// a difference counts like a moved rectangle, one per element. The page script reads getComputedStyle on the fake nodes, so a
// test changes `style_` between the two calls (no clock, no animation).
const LOOKS = {
  'visibility hidden': ({ ok }) => { ok.style_.visibility = 'hidden'; },
  'opacity 0.5': ({ ok }) => { ok.style_.opacity = '0.5'; },
  'opacity 0': ({ ok }) => { ok.style_.opacity = '0'; },
  'color white': ({ ok }) => { ok.style_.color = 'rgb(255, 255, 255)'; },
  'color a little': ({ ok }) => { ok.style_.color = 'rgb(0, 0, 2)'; },
};

test('P2 skrypt strony: zmiana visibility, opacity albo color tekstu miedzy zebraniem a recheck to przesuniecie, jedno na element', async () => {
  for (const [name, change] of Object.entries(LOOKS)) assert.equal(await shiftedAfter(change), 1, name);
  assert.equal(await shiftedAfter((t) => { LOOKS['visibility hidden'](t); t.low.style_.color = 'rgb(255, 255, 255)'; }), 2, 'each text counts once');
});

test('P2 skrypt strony: kontrola dodatnia, geometria dalej liczy sie tym samym licznikiem', async () => {
  assert.equal(await shiftedAfter(({ ok }) => { ok.box = [0, 2, 40, 10]; }), 1);
});

test('P2 skrypt strony: ta sama wartosc, zapis o innej postaci i kolor w tolerancji 1 w kanale to nie przesuniecie', async () => {
  assert.equal(await shiftedAfter(() => {}), 0);
  assert.equal(await shiftedAfter(({ ok }) => { ok.style_.opacity = '1.0'; }), 0, 'the same opacity written differently');
  assert.equal(await shiftedAfter(({ ok }) => { ok.style_.visibility = 'visible'; }), 0);
  assert.equal(await shiftedAfter(({ ok }) => { ok.style_.color = 'rgb(0, 0, 1)'; }), 0, 'within one level per channel');
  assert.equal(await shiftedAfter(({ ok }) => { ok.style_.color = 'rgb(1, 1, 1)'; }), 0, 'within one level per channel');
  assert.equal(await shiftedAfter(({ ok }) => { ok.style_.color = 'rgb(0, 0, 0)'; }), 0);
});

test('P2 skrypt strony: przezroczystosc przodka zmienia efektywna opacity tekstu', async () => {
  const nested = () => {
    const text = h('p', { id: 'ok', box: [0, 0, 40, 10] }, 'good');
    const wrap = h('div', { id: 'wrap', box: [0, 0, 40, 10] }, text);
    return { ok: text, wrap, page: dom(wrap) };
  };
  assert.equal(await shiftedAfter(() => {}, nested), 0);
  assert.equal(await shiftedAfter(({ wrap }) => { wrap.style_.opacity = '0.5'; }, nested), 1, 'the effective opacity of the text changed');
  assert.equal(await shiftedAfter(({ wrap }) => { wrap.style_.opacity = '0'; }, nested), 1);
});

test('K5 skrypt strony: tekst EXEMPT not-rendered przy zebraniu, a narysowany przy recheck, to przesuniecie; ukryty dalej, to nie', async () => {
  const hiddenBy = (style) => () => {
    const ok = h('p', { id: 'ok', box: [0, 0, 40, 10] }, 'good');
    const vh = h('p', { id: 'vh', box: [0, 20, 40, 10], style }, 'not painted at the collection');
    return { ok, vh, page: dom(ok, vh) };
  };
  for (const [name, style, show] of [
    ['visibility', { visibility: 'hidden' }, (t) => { t.vh.style_.visibility = 'visible'; }],
    ['opacity', { opacity: '0' }, (t) => { t.vh.style_.opacity = '1'; }],
  ]) {
    assert.equal(await shiftedAfter(() => {}, hiddenBy(style)), 0, `${name}: still hidden`);
    assert.equal(await shiftedAfter(show, hiddenBy(style)), 1, `${name}: drawn at the re-check`);
  }
});

// ---------- the runner ----------

const FakePNG = { sync: { read: (buf) => { const { w, h: height, fill } = JSON.parse(buf.toString()); return { width: w, height, data: new Uint8Array(w * height * 4).fill(fill) }; } } };
const imaging = { PNG: FakePNG, pixelmatch: () => {} };
const item = (id, over = {}) => ({ kind: 'text', id, idUnique: true, chain: [], fontSizePx: 16, fontWeight: 400, color: { r: 0, g: 0, b: 0, a: 1 }, opacity: 1, hidden: false, inactive: false, flags: {}, rects: [[0, 0, 4, 2]], ...over });

// `real`: the page script of a fake DOM answers `collect` and `recheck`. `shot` runs at the screenshot, between the two.
async function run({ real = null, items = [], ops = {}, checks = ['contrast'], size = { width: 400, height: 300 }, truncated = false, shot = null, assertion = true } = {}) {
  const v = validateA11yConfig({ version: 1, pages: [{ id: 'p', url: 'page.html', assert: { selector: 'main' }, checks }] }, { configDir: CONFIG_DIR });
  assert.ok(v.ok, v.errors && v.errors.join('; '));
  const all = {
    validate: () => [true],
    settle: () => size,
    collect: real ? (a) => real.call(a) : () => ({ frames: 0, dir: 'ltr', contrast: { truncated, items } }),
    recheck: real ? (a) => real.call(a) : () => ({ height: size.height, shifted: 0 }),
    hideText: () => ({ roots: 1, failed: 0 }),
    textHidden: (a) => a.indexes,
    showText: () => 1,
    ...ops,
  };
  const page = {
    on() {},
    url: () => '',
    async goto() {},
    async evaluate(_fn, args) { assert.ok(all[args.op], `no fake for ${args.op}`); return all[args.op](args); },
    async waitForFunction() { if (!assertion) throw new Error('timeout'); },
    async screenshot() {
      if (shot) shot();
      return Buffer.from(JSON.stringify({ w: size.width, h: size.height, fill: 255 }));
    },
    keyboard: { async press() {} },
    async close() {},
  };
  const context = { setDefaultTimeout() {}, async route() {}, async newPage() { return page; }, pages: () => [page], async close() {} };
  const result = await createA11yRunner({ browser: { newContext: async () => context }, imaging, config: v.config, configDir: CONFIG_DIR }).auditPage(v.config.pages[0]);
  const report = buildReport({ pages: [result], warnings: result.warnings });
  return {
    result,
    report,
    counter: report.pages[0].contrast,
    rows: result.findings.filter((f) => f.rule === 'contrast').map((f) => [f.selector ?? null, f.verdict, f.reason ?? null]),
    nothing: result.warnings.filter((w) => w.code === 'contrast-nothing-measured'),
    codes: result.warnings.map((w) => w.code),
  };
}

const GREY = { color: 'rgb(187, 187, 187)' };
function mixed() {
  const ok = h('p', { id: 'ok', box: [0, 0, 40, 10] }, 'good');
  const low = h('p', { id: 'low', box: [0, 20, 40, 10], style: GREY }, 'pale');
  const gone = h('p', { id: 'gone', box: null, style: { display: 'none' } }, 'never painted');
  return { ok, low, gone, page: dom(ok, low, gone) };
}

test('K5 ukryty i widoczny tekst: widoczny ma PASS i FAIL, bez layout-shift; licznik 2 z 2', async () => {
  const t = mixed();
  const r = await run({ real: t.page, shot: () => detach(t.gone) });
  assert.deepEqual(r.rows, [['#ok', 'PASS', null], ['#low', 'FAIL', null], ['#gone', 'EXEMPT', 'not-rendered']]);
  assert.deepEqual(r.counter, { drawn: 2, measured: 2, unverified: {} });
  assert.deepEqual(r.codes, []);
  assert.deepEqual([r.report.result, r.report.exit], ['FAIL', 1]);
});

test('K5 tekst znika, przesuwa sie albo pojawia miedzy pomiarami: layout-shift, licznik 0 i ostrzezenie, nigdy PASS', async () => {
  const changes = {
    vanishes: (t) => { t.ok.box = null; },
    removed: (t) => detach(t.ok),
    moves: (t) => { t.low.box = [30, 20, 40, 10]; },
    appears: (t) => { t.gone.box = [0, 40, 40, 10]; },
  };
  for (const [name, change] of Object.entries(changes)) {
    const t = mixed();
    const r = await run({ real: t.page, shot: () => change(t) });
    assert.deepEqual(r.rows, [['#gone', 'EXEMPT', 'not-rendered'], [null, 'UNVERIFIED', 'layout-shift']], name);
    assert.deepEqual(r.counter, { drawn: 2, measured: 0, unverified: { 'layout-shift': 2 } }, name);
    assert.deepEqual(r.codes, ['layout-shift', 'contrast-nothing-measured'], name);
    assert.deepEqual([r.report.result, r.report.exit], ['UNVERIFIED', 3], name);
  }
});

test('K5 nowy tekst narysowany miedzy pomiarami: layout-shift, zaden PASS', async () => {
  const t = mixed();
  const r = await run({ real: t.page, shot: () => t.page.add(h('p', { id: 'late', box: [0, 40, 40, 10] }, 'late')) });
  assert.deepEqual(r.rows, [['#gone', 'EXEMPT', 'not-rendered'], [null, 'UNVERIFIED', 'layout-shift']]);
  assert.deepEqual([r.report.result, r.report.exit], ['UNVERIFIED', 3]);
});

test('K5 przesunieta albo dopisana druga linia miedzy pomiarami: layout-shift; bez zmiany PASS', async () => {
  const still = await run({ real: wrapped().page });
  assert.deepEqual(still.rows, [['#ok', 'PASS', null]]);
  for (const after of [[TWO[0], [0, 18, 30, 10]], [...TWO, [0, 24, 20, 10]]]) {
    const t = wrapped();
    const r = await run({ real: t.page, shot: () => { t.ok.lines = after; } });
    assert.deepEqual(r.rows, [[null, 'UNVERIFIED', 'layout-shift']]);
    assert.deepEqual(r.counter, { drawn: 1, measured: 0, unverified: { 'layout-shift': 1 } });
  }
});

test('licznik przy layout-shift i page-too-tall: elementy z wlasna przyczyna ja zachowuja, drawn = measured + suma', async () => {
  const items = [item('a'), item('b'), item('o', { flags: { hit: 'occluded' } }), item('h', { hidden: true }), item('d', { inactive: true })];
  const shifted = await run({ items, ops: { recheck: () => ({ height: 300, shifted: 1 }) } });
  assert.deepEqual(shifted.counter, { drawn: 3, measured: 0, unverified: { 'layout-shift': 2, occluded: 1 } });
  assert.equal(shifted.nothing.length, 1);
  assert.equal(shifted.nothing[0].level, 'warning');
  assert.equal(shifted.nothing[0].message, 'page p: 3 drawn text element(s), contrast of none was measured (layout-shift 2, occluded 1)');
  const tall = await run({ items, size: { width: 800, height: 70000 } });
  assert.deepEqual(tall.counter, { drawn: 3, measured: 0, unverified: { occluded: 1, 'page-too-tall': 2 } });
  assert.deepEqual(tall.codes, ['page-too-tall', 'contrast-nothing-measured']);
});

test('ostrzezenie contrast-nothing-measured: takze bez zrzutu, przy text-not-hidden i bez probek; nie, gdy cos zmierzono albo nic nie narysowano', async () => {
  const occluded = await run({ items: [item('o', { flags: { hit: 'clipped' } })] });
  assert.deepEqual([occluded.counter, occluded.nothing.length], [{ drawn: 1, measured: 0, unverified: { clipped: 1 } }, 1]);
  const visible = await run({ items: [item('a'), item('b')], ops: { textHidden: () => [] } });
  assert.deepEqual([visible.counter, visible.nothing.length], [{ drawn: 2, measured: 0, unverified: { 'text-not-hidden': 2 } }, 1]);
  const outside = await run({ items: [item('far', { rects: [[900, 900, 4, 2]] })] });
  assert.deepEqual([outside.counter, outside.nothing.length], [{ drawn: 1, measured: 0, unverified: { 'no-samples': 1 } }, 1]);
  const one = await run({ items: [item('a'), item('o', { flags: { hit: 'occluded' } })] });
  assert.deepEqual([one.counter, one.nothing], [{ drawn: 2, measured: 1, unverified: { occluded: 1 } }, []]);
  for (const items of [[], [item('h', { hidden: true }), item('d', { inactive: true }), item('z', { opacity: 0 })]]) {
    const none = await run({ items });
    assert.deepEqual([none.counter, none.nothing], [{ drawn: 0, measured: 0, unverified: {} }, []]);
  }
});

test('licznik przy ucietej liscie obejmuje tylko zebrane elementy', async () => {
  const r = await run({ items: [item('a')], truncated: true });
  assert.deepEqual(r.counter, { drawn: 1, measured: 1, unverified: {} });
  assert.deepEqual(r.codes, ['contrast-truncated']);
});

test('licznik tylko dla strony, na ktorej kontrast byl mierzony', async () => {
  const other = await run({ checks: ['console'] });
  const failed = await run({ items: [item('a')], assertion: false });
  for (const r of [other, failed]) {
    assert.ok(!('contrast' in r.result) && !('contrast' in r.report.pages[0]));
    assert.ok(!renderMarkdown(r.report).includes('Contrast coverage'));
  }
});

test('raport: licznik przepisany do pages[].contrast, nie do summary; wyjatki i potwierdzenia go nie zmieniaja; linia w Markdown', () => {
  const counter = { drawn: 5, measured: 2, unverified: { occluded: 1, 'layout-shift': 2 } };
  const findings = [{ rule: 'contrast', verdict: 'EXCEPTED', selector: '#a' }, { rule: 'contrast', verdict: 'CONFIRMED', selector: '#b' }];
  const report = buildReport({ pages: [{ id: 'p', url: 'x', assertion: 'PASS', checks: ['contrast'], contrast: counter, findings }, { id: 'q', url: 'y', assertion: 'PASS', checks: ['console'], findings: [] }] });
  assert.deepEqual(report.pages[0].contrast, counter);
  assert.ok(!('contrast' in report.pages[1]));
  assert.ok(!('contrast' in report.summary));
  const md = renderMarkdown(report);
  assert.match(md, /## Contrast coverage\n\n- page p: drawn text elements 5, measured 2, unverified 3 \(layout-shift 2, occluded 1\)\n\n/);
  assert.equal(md.match(/- page /g).length, 1);
  const clean = renderMarkdown(buildReport({ pages: [{ id: 'p', url: 'x', assertion: 'PASS', checks: ['contrast'], contrast: { drawn: 1, measured: 1, unverified: {} }, findings: [] }] }));
  assert.match(clean, /- page p: drawn text elements 1, measured 1, unverified 0\n/);
});

// ---------- K3: the four variants of the measurement (geo, vis, opa, col), the change injected between the phases ----------

// A text that passes on its own (#767676 on white is 4.54:1 is what the real fixture has; here the fake page gives the verdict from
// the pixels of the fake screenshot, white), changed by `shot` at the screenshot: after the collection, before the re-check.
const VARIANTS = {
  geo: (t) => { t.ok.box = [0, 2, 40, 10]; },
  vis: (t) => { t.ok.style_.visibility = 'hidden'; },
  opa: (t) => { t.ok.style_.opacity = '0'; },
  col: (t) => { t.ok.style_.color = 'rgb(255, 255, 255)'; },
};

test('K3 runner: bez zmiany miedzy zebraniem a recheck zwykle werdykty (kontrola)', async () => {
  const still = await run({ real: mixed().page });
  assert.deepEqual(still.rows, [['#ok', 'PASS', null], ['#low', 'FAIL', null], ['#gone', 'EXEMPT', 'not-rendered']]);
  assert.deepEqual(still.codes, []);
});

for (const [name, change] of Object.entries(VARIANTS)) {
  test(`K3 runner ${name}${name === 'geo' ? ' (kontrola dodatnia)' : ''}: zmiana miedzy zebraniem a recheck to UNVERIFIED layout-shift, nigdy PASS, FAIL ani EXEMPT tekstu`, async () => {
    const t = mixed();
    const r = await run({ real: t.page, shot: () => change(t) });
    assert.deepEqual(r.rows, [['#gone', 'EXEMPT', 'not-rendered'], [null, 'UNVERIFIED', 'layout-shift']]);
    assert.deepEqual(r.counter, { drawn: 2, measured: 0, unverified: { 'layout-shift': 2 } });
    assert.deepEqual(r.codes, ['layout-shift', 'contrast-nothing-measured']);
    assert.deepEqual([r.report.result, r.report.exit], ['UNVERIFIED', 3]);
  });
}

test('K3 runner: zmiana przed zebraniem (obie fazy widza to samo) daje zwykly werdykt, bez layout-shift', async () => {
  for (const [name, change] of Object.entries(VARIANTS)) {
    const t = mixed();
    change(t);
    const r = await run({ real: t.page });
    assert.ok(!r.codes.includes('layout-shift'), `${name}: ${JSON.stringify(r.rows)}`);
    assert.ok(!r.rows.some(([, , reason]) => reason === 'layout-shift'), name);
  }
});

test('K5 runner: tekst EXEMPT not-rendered przy zebraniu i narysowany przy zrzucie to layout-shift, nie EXEMPT', async () => {
  const make = (style) => {
    const ok = h('p', { id: 'ok', box: [0, 0, 40, 10] }, 'good');
    const vh = h('p', { id: 'vh', box: [0, 20, 40, 10], style }, 'hidden at the collection');
    return { ok, vh, page: dom(ok, vh) };
  };
  for (const [name, style, show] of [
    ['visibility', { visibility: 'hidden' }, (t) => { t.vh.style_.visibility = 'visible'; }],
    ['opacity', { opacity: '0' }, (t) => { t.vh.style_.opacity = '1'; }],
  ]) {
    const quiet = make(style);
    const before = await run({ real: quiet.page });
    assert.ok(before.rows.some(([sel, verdict, reason]) => sel === '#vh' && verdict === 'EXEMPT' && reason === 'not-rendered'), `${name}: ${JSON.stringify(before.rows)}`);
    assert.ok(!before.codes.includes('layout-shift'), name);
    const t = make(style);
    const r = await run({ real: t.page, shot: () => show(t) });
    assert.ok(r.rows.some(([sel, verdict, reason]) => sel === null && verdict === 'UNVERIFIED' && reason === 'layout-shift'), `${name}: ${JSON.stringify(r.rows)}`);
    assert.ok(!r.rows.some(([sel, verdict]) => sel === '#ok' && verdict === 'PASS'), `${name}: no PASS from the inconsistent phases`);
    assert.deepEqual([r.report.result, r.report.exit], ['UNVERIFIED', 3], name);
  }
});

// ---------- CORE-2900-MERGE-2900 D2, K3(a): the re-check also on a page without a screenshot ----------

test('K3(a) runner: caly tekst EXEMPT przy zebraniu, narysowany przy recheck, bez zrzutu: layout-shift, nie EXEMPT ani no-samples', async () => {
  const make = (style) => { const vh = h('p', { id: 'vh', box: [0, 20, 40, 10], style }, 'hidden at the collection'); return { vh, page: dom(vh) }; };
  for (const [name, style, show] of [
    ['visibility', { visibility: 'hidden' }, (t) => { t.vh.style_.visibility = 'visible'; }],
    ['opacity', { opacity: '0' }, (t) => { t.vh.style_.opacity = '1'; }],
  ]) {
    // positive control: nothing changes, the re-check runs (once) and the page stays "nothing measured"
    const still = make(style);
    let rechecks = 0;
    const quiet = await run({ real: still.page, ops: { recheck: (a) => { rechecks += 1; return still.page.call(a); } } });
    assert.equal(rechecks, 1, `${name}: the re-check runs without a screenshot`);
    assert.deepEqual(quiet.rows, [['#vh', 'EXEMPT', 'not-rendered'], [null, 'UNVERIFIED', 'no-samples']], name);
    assert.ok(!quiet.codes.includes('layout-shift'), name);
    // the text shows between the collection and the re-check
    const t = make(style);
    const r = await run({ real: t.page, ops: { recheck: (a) => { show(t); return t.page.call(a); } } });
    assert.deepEqual(r.rows, [['#vh', 'EXEMPT', 'not-rendered'], [null, 'UNVERIFIED', 'layout-shift']], name);
    assert.ok(r.codes.includes('layout-shift'), name);
    assert.deepEqual([r.report.result, r.report.exit], ['UNVERIFIED', 3], name);
  }
});

// ---------- CORE-2900-MERGE-2900 D2, m2: infinite animations are cancelled from the collection to the last re-check ----------

// A fake Animation: the calls it got are in `log`.
const anim = (endTime, over = {}) => {
  const a = {
    effect: { getComputedTiming: () => ({ endTime }) }, playState: 'running', currentTime: 120, log: [],
    cancel() { this.log.push('cancel'); this.playState = 'idle'; this.currentTime = null; },
    play() { this.log.push('play'); this.playState = 'running'; this.currentTime = 0; },
    pause() { this.log.push('pause'); this.playState = 'paused'; this.currentTime = 0; },
    ...over,
  };
  return a;
};

test('m2 skrypt strony: collect anuluje tylko animacje nieskonczone i podaje ich liczbe; finished i skonczone zostaja', async () => {
  const running = anim(Infinity);
  const paused = anim(Infinity, { playState: 'paused', currentTime: 345 });
  const finite = anim(700);
  const noEffect = anim(Infinity, { effect: null });
  fakeAnimations = [running, paused, finite, noEffect];
  try {
    const t = three();
    const out = await t.page.call({ op: 'collect', hold: true, want: { contrast: true }, limits: { contrast: 100 } });
    assert.equal(out.held, 2);
    assert.deepEqual([running.log, paused.log, finite.log, noEffect.log], [['cancel'], ['cancel'], [], []]);
  } finally { fakeAnimations = []; }
});

test('m2 skrypt strony: releaseAnimations wznawia te, ktore biegly, a wstrzymane przez strone wstrzymuje w dawnym czasie; drugi raz nic', async () => {
  const running = anim(Infinity);
  const paused = anim(Infinity, { playState: 'paused', currentTime: 345 });
  const finite = anim(700);
  fakeAnimations = [running, paused, finite];
  try {
    const t = three();
    await t.page.call({ op: 'collect', hold: true, want: { contrast: true }, limits: { contrast: 100 } });
    assert.equal(await t.page.call({ op: 'releaseAnimations' }), 2);
    assert.deepEqual(running.log, ['cancel', 'play']);
    assert.deepEqual(paused.log, ['cancel', 'pause']);
    assert.equal(paused.currentTime, 345);
    assert.equal(paused.playState, 'paused');
    assert.deepEqual(finite.log, []);
    assert.equal(await t.page.call({ op: 'releaseAnimations' }), 0);
    assert.deepEqual(running.log, ['cancel', 'play']);
  } finally { fakeAnimations = []; }
});

test('m2 skrypt strony: wyjatek w collect po anulowaniu przywraca animacje; animacja, ktorej nie da sie ruszyc, nie przerywa reszty', async () => {
  const running = anim(Infinity);
  const broken = anim(Infinity, { cancel() { throw new Error('gone'); } });
  fakeAnimations = [broken, running];
  try {
    const t = three();
    await assert.rejects(t.page.call({ op: 'collect', hold: true, want: null, limits: {} }));
    assert.deepEqual(running.log, ['cancel', 'play']);
    assert.equal(await t.page.call({ op: 'releaseAnimations' }), 0);
  } finally { fakeAnimations = []; }
});

test('m2 runner: animacje sa przywracane po fazach takze po wyjatku; bez animacji nieskonczonych nie ma operacji przywracania', async () => {
  const items = [item('a')];
  const collect = (held) => () => ({ held, frames: 0, dir: 'ltr', contrast: { truncated: false, items } });
  let released = 0;
  const ops = { releaseAnimations: () => { released += 1; return 2; } };
  const ok = await run({ ops: { ...ops, collect: collect(2) } });
  assert.deepEqual([released, ok.rows], [1, [['#a', 'PASS', null]]]);
  released = 0;
  await assert.rejects(run({ ops: { ...ops, collect: collect(2), recheck: () => { throw new Error('boom'); } } }));
  assert.equal(released, 1, 'restored after the error');
  released = 0;
  await run({ ops: { collect: collect(0) } }); // no `releaseAnimations` fake: calling it would fail the run
  assert.equal(released, 0);
});

test('m2 skrypt strony: animacja bez skonczonego konca, ktory nie jest Infinity (NaN, obiekt osi przewijania), zostaje', async () => {
  const odd = [anim(NaN), anim({ value: 100, unit: 'percent' }), anim(undefined)];
  fakeAnimations = odd;
  try {
    const out = await three().page.call({ op: 'collect', hold: true, want: { contrast: true }, limits: { contrast: 100 } });
    assert.equal(out.held, 0);
    assert.deepEqual(odd.map((a) => a.log), [[], [], []]);
  } finally { fakeAnimations = []; }
});

test('m2 skrypt strony: collect bez hold (drugie zebranie w fazie Tab) nie rusza animacji', async () => {
  const running = anim(Infinity);
  fakeAnimations = [running];
  try {
    await three().page.call({ op: 'collect', want: { contrast: true }, limits: { contrast: 100 } });
    assert.deepEqual(running.log, []);
  } finally { fakeAnimations = []; }
});

test('m2 runner: tylko pierwsze collect wstrzymuje animacje; strona przerysowana w fazie Tab jest zbierana bez wstrzymania', async () => {
  const log = [];
  const walk = {
    collect: (a) => { log.push(`collect hold=${a.hold === true}`); return { held: a.hold ? 1 : 0, frames: 0, dir: 'ltr', contrast: { truncated: false, items: [item('a')] }, targets: { truncated: false, items: [] } }; },
    releaseAnimations: () => { log.push('release'); return 1; },
    resetFocus: () => { log.push('tab'); return true; },
    active: () => ({ kind: 'body' }),
    tabChanged: () => ({ changed: log.filter((x) => x === 'tab').length === 1 }),
  };
  await run({ ops: walk, checks: ['contrast', 'tab-order'] });
  assert.deepEqual(log, ['collect hold=true', 'release', 'tab', 'collect hold=false', 'tab']);
});

test('m2 runner: bez kontroli porownujacych zrzut (contrast, non-text) animacje nie sa wstrzymywane', async () => {
  const holds = [];
  await run({ ops: { collect: (a) => { holds.push(a.hold === true); return { held: 0, frames: 0, dir: 'ltr', targets: { truncated: false, items: [] } }; } }, checks: ['target-size'] });
  assert.deepEqual(holds, [false]);
});

test('m2 runner: collect odrzucone po stronie narzedzia (wynik nie dotarl) tez przywraca animacje', async () => {
  let released = 0;
  await assert.rejects(run({ ops: { collect: () => { throw new Error('lost'); }, releaseAnimations: () => { released += 1; return 1; } } }));
  assert.equal(released, 1);
});
