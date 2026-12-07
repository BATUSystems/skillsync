// Hiding the text paint under a page CSP (CORE-2800-UI-VERIFY-A11Y, Z4/K4): a constructed style sheet in the document,
// open shadow roots and same-origin frames, a check of the effect, removal before anything else looks at the page.
// Fake Playwright objects and a fake DOM; no browser.
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import { HIDE_TEXT_CSS, HOLD_TRANSITIONS_CSS, PAGE_SCRIPT, createA11yRunner, pageScript } from '../../library/skills/ui-verify/scripts/lib/a11y-page.mjs';
import { CONFIRMABLE_REASONS, LIMIT_REASONS } from '../../library/skills/ui-verify/scripts/lib/a11y-schema.mjs';
import { validateA11yConfig } from '../../library/skills/ui-verify/scripts/lib/a11y-config.mjs';

const CONFIG_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'uv-a11y-hide-'));
after(() => fs.rmSync(CONFIG_DIR, { recursive: true, force: true }));
const plain = (v) => JSON.parse(JSON.stringify(v));

test('Z4 text-not-hidden to limit: bez wyjatku i bez potwierdzenia', () => {
  assert.ok(LIMIT_REASONS.includes('text-not-hidden') && !CONFIRMABLE_REASONS.includes('text-not-hidden'));
});

test('Z4 arkusz: bez przejsc, znacznik pseudoelementow; arkusz zdejmowania tylko wylacza przejscia', () => {
  assert.match(HIDE_TEXT_CSS, /transition: none !important/);
  assert.match(HIDE_TEXT_CSS, /::first-letter, ::first-line, ::placeholder \{ --uv-a11y-hide: 1 \}/);
  assert.match(HOLD_TRANSITIONS_CSS, /\{ transition: none !important \}$/);
  assert.ok(!/color|stroke|shadow|--uv/.test(HOLD_TRANSITIONS_CSS));
});

// ---------- orchestration ----------

const FakePNG = { sync: { read: (buf) => { const { w, h, fill } = JSON.parse(buf.toString()); return { width: w, height: h, data: new Uint8Array(w * h * 4).fill(fill) }; } } };
const imaging = { PNG: FakePNG, pixelmatch: () => {} };
const item = (id, over = {}) => ({ kind: 'text', id, idUnique: true, chain: [], fontSizePx: 16, fontWeight: 400, color: { r: 0, g: 0, b: 0, a: 1 }, opacity: 1, hidden: false, inactive: false, flags: {}, rects: [[0, 0, 4, 2]], ...over });

async function run({ ops = {}, items = [item('a'), item('b')], checks = ['contrast'], size = { width: 10, height: 10 }, screenshot } = {}) {
  const v = validateA11yConfig({ version: 1, pages: [{ id: 'p', url: 'page.html', assert: { selector: 'main' }, checks }] }, { configDir: CONFIG_DIR });
  assert.ok(v.ok, v.errors && v.errors.join('; '));
  const calls = [];
  const all = {
    validate: () => [true],
    settle: () => size,
    collect: () => ({ frames: 0, dir: 'ltr', contrast: { truncated: false, items } }),
    hideText: () => ({ roots: 1, failed: 0 }),
    textHidden: (a) => a.indexes,
    showText: () => 1,
    recheck: (a) => (a.set === 'nonText' ? { ...size, shifted: 0 } : { height: size.height, shifted: 0 }),
    nonText: () => ({ truncated: false, items: [] }),
    resetFocus: () => true,
    active: () => ({ kind: 'body' }),
    ...ops,
  };
  const page = {
    on() {},
    url: () => '',
    async goto() {},
    async evaluate(_fn, args) { calls.push([`op:${args.op}`, args]); if (!all[args.op]) throw new Error(`no fake for ${args.op}`); return all[args.op](args); },
    async waitForFunction() {},
    keyboard: { async press() { calls.push(['press']); } },
    async screenshot(opts) {
      calls.push(['screenshot', opts]);
      if (screenshot) screenshot(opts);
      return Buffer.from(JSON.stringify({ w: size.width, h: size.height, fill: 255 }));
    },
    async close() {},
  };
  const context = { setDefaultTimeout() {}, async route() {}, async newPage() { return page; }, pages: () => [page], async close() {} };
  const runner = createA11yRunner({ browser: { newContext: async () => context }, imaging, config: v.config, configDir: CONFIG_DIR });
  const out = { calls, names: () => calls.map((c) => c[0]) };
  try {
    out.result = await runner.auditPage(v.config.pages[0]);
  } catch (e) {
    out.error = e;
  }
  return out;
}
const rows = (r) => r.result.findings.filter((f) => f.rule === 'contrast').map((f) => [f.selector ?? null, f.verdict, f.reason ?? null]);
const ORDER = ['op:hideText', 'screenshot', 'op:textHidden', 'op:showText', 'op:recheck'];

test('Z4 kolejnosc: arkusz, zrzut, sprawdzenie, zdjecie, recheck; zrzut bez opcji style; css jako argument', async () => {
  const r = await run();
  assert.deepEqual(r.names().filter((n) => ORDER.includes(n)), ORDER);
  assert.ok(r.calls.filter((c) => c[0] === 'screenshot').every((c) => !('style' in c[1])));
  assert.equal(r.calls.find((c) => c[0] === 'op:hideText')[1].css, HIDE_TEXT_CSS);
  assert.equal(r.calls.find((c) => c[0] === 'op:showText')[1].css, HOLD_TRANSITIONS_CSS);
  assert.deepEqual(r.calls.find((c) => c[0] === 'op:textHidden')[1].indexes, [0, 1]);
  assert.deepEqual(rows(r).map((x) => x[1]), ['PASS', 'PASS']); // black text on white fake pixels: measured
});

test('Z4/B3: arkusz zdjety przed zrzutem non-text i przed faza Tab', async () => {
  const r = await run({ checks: ['contrast', 'non-text', 'focus'], ops: { nonText: () => ({ truncated: false, items: [] }) } });
  const names = r.names();
  const off = names.indexOf('op:showText');
  assert.ok(off > 0, names.join());
  for (const later of ['op:nonText', 'op:resetFocus', 'press']) assert.ok(names.indexOf(later) > off, `${later}: ${names.join()}`);
  assert.equal(names.filter((n) => n === 'op:hideText').length, 1);
});

test('Z4 tekst nieukryty: UNVERIFIED text-not-hidden, nigdy PASS ani FAIL; ukryty obok jest mierzony', async () => {
  const white = { color: { r: 255, g: 255, b: 255, a: 1 } }; // would be FAIL on the white fake pixels
  const r = await run({ items: [item('seen', white), item('gone')], ops: { textHidden: () => [1] } });
  assert.deepEqual(rows(r), [['#seen', 'UNVERIFIED', 'text-not-hidden'], ['#gone', 'PASS', null]]);
});

test('Z4 odpowiedz sprawdzenia nieczytelna albo pusta: nic nie jest mierzone', async () => {
  for (const reply of [undefined, null, {}, true, [], ['0', '1']]) {
    const r = await run({ ops: { textHidden: () => reply } });
    assert.deepEqual(rows(r), [['#a', 'UNVERIFIED', 'text-not-hidden'], ['#b', 'UNVERIFIED', 'text-not-hidden']], JSON.stringify(reply));
  }
});

test('Z4 arkusz zdejmowany takze po wyjatku: hideText, zrzut, sprawdzenie; blad pierwotny zostaje', async () => {
  const boom = () => { throw new Error('boom'); };
  const cases = [{ ops: { hideText: boom } }, { screenshot: boom }, { ops: { textHidden: boom } }, { screenshot: boom, ops: { showText: () => { throw new Error('second'); } } }];
  for (const c of cases) {
    const r = await run(c);
    assert.equal(r.error?.message, 'boom');
    assert.equal(r.names().filter((n) => n === 'op:showText').length, 1, r.names().join());
    assert.equal(r.names().at(-1), 'op:showText');
  }
});

test('Z4 nieudane zdjecie arkusza konczy bieg strony: dalsze fazy nie mierza ukrytego tekstu', async () => {
  const r = await run({ checks: ['contrast', 'focus'], ops: { showText: () => { throw new Error('cannot remove'); } } });
  assert.equal(r.error?.message, 'cannot remove');
  assert.ok(!r.names().includes('press'));
});

test('Z4 bez zrzutu nie ma arkusza: strona za duza albo nic do zmierzenia', async () => {
  for (const c of [{ size: { width: 800, height: 70000 } }, { items: [item('h', { hidden: true })] }]) {
    const r = await run(c);
    assert.ok(!r.names().some((n) => ['op:hideText', 'op:textHidden', 'op:showText'].includes(n)), r.names().join());
    assert.ok(!rows(r).some((x) => x[2] === 'text-not-hidden'));
  }
});

test('Z4 przesuniecie ukladu ma pierwszenstwo przed text-not-hidden', async () => {
  const r = await run({ ops: { textHidden: () => [], recheck: () => ({ height: 10, shifted: 1 }) } });
  assert.deepEqual(rows(r), [[null, 'UNVERIFIED', 'layout-shift']]);
});

// ---------- the page script on a fake DOM ----------

const CLEAR = 'rgba(0, 0, 0, 0)';
const RED = 'rgb(255, 0, 0)';
// Computed style of a text the sheet has hidden; keys are CSS property names, plus the few camelCase ones the script reads.
const HIDDEN = Object.freeze({
  '-webkit-text-fill-color': CLEAR, '-webkit-text-stroke-width': '0px', '-webkit-text-stroke-color': CLEAR, 'text-shadow': 'none',
  'text-decoration-line': 'none', 'text-decoration-color': CLEAR, 'text-emphasis-style': 'none', 'text-emphasis-color': CLEAR, 'caret-color': CLEAR,
  color: CLEAR, display: 'block', visibility: 'visible', content: 'none',
});
const css = (over = {}) => {
  const s = { ...HIDDEN, ...over };
  return { ...s, getPropertyValue: (n) => s[n] ?? '' };
};
const marked = (over) => css({ '--uv-a11y-hide': '1', ...over });

const textNode = (data) => ({ nodeType: 3, data });
// pseudo: { '::before': overrides } (null = the browser does not support it: the style of the element comes back).
function el(tag, { style = {}, pseudo = {}, rect = [0, 0, 40, 10], value, type, attrs = {} } = {}, ...children) {
  const box = { left: rect[0], top: rect[1], width: rect[2], height: rect[3], right: rect[0] + rect[2], bottom: rect[1] + rect[3] };
  const node = {
    nodeType: 1, tagName: tag.toUpperCase(), isConnected: true, parentElement: null, assignedSlot: null, shadowRoot: null, attrs,
    childNodes: children.map((c) => (typeof c === 'string' ? textNode(c) : c)),
    style_: css(style), pseudo_: pseudo, ...(value !== undefined ? { value } : {}), ...(type !== undefined ? { type } : {}),
    getAttribute: (n) => attrs[n] ?? null,
    getBoundingClientRect: () => box,
    getClientRects: () => (rect[2] > 0 && rect[3] > 0 ? [box] : []),
    getRootNode() { return this.root; },
  };
  for (const c of node.childNodes) if (c.nodeType === 1) c.parentElement = node;
  return node;
}
const flatten = (nodes) => nodes.flatMap((n) => (n.nodeType === 1 ? [n, ...flatten(n.childNodes)] : []));

class FakeSheet {
  constructor() { this.text = ''; this.log = []; }
  replaceSync(text) { this.text = text; this.log.push(text); }
}
function fakeRoot(nodeType, top, { adopted = [], win } = {}) {
  const root = { nodeType, adoptedStyleSheets: adopted, querySelectorAll: () => flatten(top) };
  for (const n of flatten(top)) n.root = root;
  if (win) root.defaultView = win;
  return root;
}
const fakeWindow = () => ({ CSSStyleSheet: class extends FakeSheet {} });

function fakeCanvas() {
  let fill = '#000000';
  return { getContext: () => ({
    get fillStyle() { return fill; },
    set fillStyle(v) {
      if (/^#[0-9a-f]{6}$/i.test(v) || /^rgba\(\d+, \d+, \d+, [0-9.]+\)$/.test(v)) { fill = v; return; }
      const m = /^rgb\((\d+), (\d+), (\d+)\)$/.exec(v);
      if (m) fill = `#${m.slice(1).map((n) => Number(n).toString(16).padStart(2, '0')).join('')}`;
    },
    clearRect() {}, fillRect() {}, getImageData: () => ({ data: [0, 0, 0, 0] }),
  }) };
}

function sandboxFor(document, store) {
  const sandbox = {
    document,
    scrollX: 0, scrollY: 0,
    getComputedStyle: (n, pseudo) => {
      if (!pseudo) return n.style_;
      const own = n.pseudo_[pseudo];
      if (own === null) return n.style_;
      return pseudo === '::before' || pseudo === '::after' ? css(own || {}) : marked(own || {});
    },
  };
  const context = vm.createContext(sandbox);
  vm.runInContext('', context);
  if (store) context[Symbol.for('ui-verify-a11y-store')] = { ids: new WeakMap(), count: 0, last: null, ...store };
  const fn = vm.runInContext(`(${PAGE_SCRIPT})`, context);
  return (args) => fn(args).then(plain);
}

// A document with the body's children; `elements` are what collectContrast would have stored, in that order.
function textPage(children, elements, kinds = []) {
  const body = el('body', { rect: [0, 0, 400, 400] }, ...children);
  const document = fakeRoot(9, [body], { win: fakeWindow() });
  document.documentElement = { offsetHeight: 1 };
  document.createElement = () => fakeCanvas();
  document.createRange = () => {
    let node = null;
    return {
      selectNodeContents(n) { node = n; },
      getClientRects: () => {
        const owner = flatten([body]).find((e) => e.childNodes.includes(node)) || flatten([body]).flatMap((e) => (e.shadowRoot ? e.shadowRoot.querySelectorAll() : [])).find((e) => e.childNodes.includes(node));
        return owner ? owner.getClientRects() : [];
      },
    };
  };
  const call = sandboxFor(document, { contrast: elements.map((e, i) => ({ el: e, kind: kinds[i] || 'text', rect: null })) });
  return (indexes = elements.map((_, i) => i)) => call({ op: 'textHidden', indexes });
}
// one paragraph per case, far apart from each other
const para = (i, over = {}, ...children) => el('p', { rect: [0, i * 20, 40, 10], ...over }, ...(children.length ? children : ['text']));
const verified = (...cases) => textPage(cases, cases)();

test('Z4 sprawdzenie: przezroczyste wypelnienie to ukryty tekst; sam color wymuszony przez strone nie ma znaczenia', async () => {
  assert.deepEqual(await verified(para(0), para(1, { style: { color: RED } })), [0, 1]);
});

test('Z4 sprawdzenie: kazda wlasciwosc malujaca z arkusza, wymuszona przez strone, to nieukryty tekst', async () => {
  const painted = [
    { '-webkit-text-fill-color': RED },
    { '-webkit-text-fill-color': '' },
    { '-webkit-text-fill-color': 'rgba(0, 0, 0, 0.2)' },
    { 'text-shadow': 'rgb(0, 0, 0) 1px 1px 0px' },
    { '-webkit-text-stroke-width': '1px', '-webkit-text-stroke-color': RED },
    { 'text-decoration-line': 'underline', 'text-decoration-color': RED },
    { 'text-emphasis-style': 'filled dot', 'text-emphasis-color': RED },
  ];
  const cases = painted.map((style, i) => para(i, { style }));
  assert.deepEqual(await verified(...cases), []);
  // the same properties where they paint nothing
  const silent = [
    { '-webkit-text-stroke-width': '1px', '-webkit-text-stroke-color': CLEAR },
    { '-webkit-text-stroke-width': '0px', '-webkit-text-stroke-color': RED },
    { 'text-decoration-line': 'underline', 'text-decoration-color': CLEAR },
    { 'text-decoration-line': 'none', 'text-decoration-color': RED },
    { 'text-emphasis-style': 'none', 'text-emphasis-color': RED },
  ];
  assert.deepEqual(await verified(...silent.map((style, i) => para(i, { style }))), [0, 1, 2, 3, 4]);
});

test('Z4 sprawdzenie: ::before i ::after z trescia, ::first-line i ::first-letter, takze u przodka', async () => {
  const forced = { '-webkit-text-fill-color': RED };
  const cases = [
    para(0, { pseudo: { '::before': { content: '"x"', ...forced } } }),
    para(1, { pseudo: { '::after': { content: '"x"', ...forced } } }),
    para(2, { pseudo: { '::first-line': forced } }),
    para(3, { pseudo: { '::first-letter': forced } }),
    para(4, { pseudo: { '::before': { content: 'none', ...forced }, '::after': { content: '""', ...forced } } }),
    para(5, { pseudo: { '::before': { content: '"x"' } } }),
  ];
  assert.deepEqual(await verified(...cases), [4, 5]);
  const inner = el('span', { rect: [0, 0, 40, 10], style: { display: 'inline' } }, 'x');
  const block = el('div', { pseudo: { '::first-line': forced } }, inner);
  assert.deepEqual(await textPage([block], [inner])(), []);
  const underlined = el('span', { rect: [0, 0, 40, 10], style: { display: 'inline' } }, 'x');
  const above = el('div', { style: { 'text-decoration-line': 'underline', 'text-decoration-color': RED } }, underlined);
  assert.deepEqual(await textPage([above], [underlined])(), []);
});

test('Z4 sprawdzenie: pseudoelement, ktorego przegladarka nie odczytuje, nie jest uznany za ukryty', async () => {
  const input = el('input', { type: 'text', value: '', attrs: { placeholder: 'name' }, pseudo: { '::placeholder': null }, style: { display: 'inline-block' } });
  assert.deepEqual(await textPage([input], [input], ['placeholder'])(), []);
  const block = para(0, { pseudo: { '::first-line': null } });
  assert.deepEqual(await verified(block), []);
});

test('Z4 sprawdzenie: pola formularza (wartosc, placeholder, kursor)', async () => {
  const field = (i, over) => el('input', { type: 'text', rect: [0, i * 20, 40, 10], ...over, style: { display: 'inline-block', ...(over.style || {}) } });
  const forced = { '-webkit-text-fill-color': RED };
  const cases = [
    field(0, { value: 'v' }),
    field(1, { value: 'v', style: forced }),
    field(2, { value: '', attrs: { placeholder: 'p' } }),
    field(3, { value: '', attrs: { placeholder: 'p' }, pseudo: { '::placeholder': forced } }),
    field(4, { value: 'v', style: { 'caret-color': RED } }),
  ];
  assert.deepEqual(await textPage(cases, cases, ['value', 'value', 'placeholder', 'placeholder', 'value'])(), [0, 2]);
});

test('Z4 sprawdzenie: nieukryty element zachodzacy na probkowany prostokat psuje probke, odlegly nie', async () => {
  const forced = { '-webkit-text-fill-color': RED };
  const under = el('p', { rect: [0, 0, 100, 20] }, 'under');
  const over = el('b', { rect: [50, 5, 10, 10], style: forced }, 'over');
  const far = el('p', { rect: [0, 200, 100, 20] }, 'far');
  assert.deepEqual(await textPage([under, over, far], [under, far])(), [1]);
  const lined = el('b', { rect: [50, 5, 10, 10], style: { 'text-decoration-line': 'line-through', 'text-decoration-color': RED } }, 'x');
  assert.deepEqual(await textPage([under, lined], [under])(), []);
  const invisible = el('b', { rect: [50, 5, 10, 10], style: { ...forced, visibility: 'hidden' } }, 'x');
  const empty = el('b', { rect: [50, 5, 10, 10], style: forced });
  assert.deepEqual(await textPage([under, invisible, empty], [under])(), [0]);
});

test('Z4 sprawdzenie: wezel odlaczony, brak zapisu i element w shadow root', async () => {
  const gone = para(0);
  gone.isConnected = false;
  assert.deepEqual(await verified(gone), []);
  const call = textPage([para(0)], []);
  assert.deepEqual(await call([0]), [], 'an index without a stored element is not verified');
  // its own paint counts also when it has no rectangle at the moment of the check
  assert.deepEqual(await verified(para(0, { rect: [0, 0, 0, 0], style: { '-webkit-text-fill-color': RED } })), []);
  const forced = para(1, { style: { '-webkit-text-fill-color': RED } });
  const good = para(2);
  const host = el('div', { rect: [0, 0, 400, 100] });
  host.shadowRoot = fakeRoot(11, [forced, good]);
  forced.getRootNode = good.getRootNode = () => ({ host });
  assert.deepEqual(await textPage([host], [forced, good])(), [1]);
});

const SVG_NS = 'http://www.w3.org/2000/svg';
const inSvg = (node) => Object.assign(node, { namespaceURI: SVG_NS });

test('Z4 sprawdzenie: tekst SVG (fill i stroke poza arkuszem) nie jest nigdy uznany za ukryty i psuje probke pod soba', async () => {
  const svg = inSvg(el('text', { rect: [0, 0, 40, 10] }, 'label'));
  const under = el('p', { rect: [0, 0, 100, 20] }, 'under');
  const far = el('p', { rect: [0, 200, 100, 20] }, 'far');
  assert.deepEqual(await textPage([svg, under, far], [svg, under, far])(), [2]);
  // also without a rectangle at the moment of the check
  const flat = inSvg(el('text', { rect: [0, 0, 0, 0] }, 'label'));
  assert.deepEqual(await verified(flat), []);
  // HTML inside <foreignObject> is HTML: measured as any other text
  const html = Object.assign(el('p', { rect: [0, 100, 40, 10] }, 'in foreignObject'), { namespaceURI: 'http://www.w3.org/1999/xhtml' });
  const holder = inSvg(el('foreignObject', { rect: [0, 100, 40, 10] }, html));
  assert.deepEqual(await textPage([holder], [html])(), [0]);
});

test('Z4 arkusz: glify ukrywa wypelnienie; color tylko dla markerow, select i MathML, inaczej gasna tla i obramowania currentColor', () => {
  const rules = [...HIDE_TEXT_CSS.matchAll(/([^{}]+)\{([^}]*)\}/g)].map((m) => ({ selectors: m[1].split(',').map((s) => s.trim()), body: m[2] }));
  const withColor = rules.filter((r) => /(^|;)\s*color\s*:/.test(r.body));
  assert.ok(withColor.length > 0 && withColor.every((r) => r.selectors.every((s) => s.endsWith('::marker') || s === 'select' || s === 'math' || s === 'math *')), JSON.stringify(withColor));
  assert.ok(withColor.some((r) => r.selectors.includes('math *') && /color: transparent !important/.test(r.body)), 'MathML paints bars and stretched brackets in color');
  assert.ok(withColor.some((r) => r.selectors.includes('select')), 'the arrow of a select is drawn in color');
  assert.ok(withColor.some((r) => r.selectors.includes('::marker') && /color: transparent !important/.test(r.body)));
  const general = rules.find((r) => r.selectors.includes('*'));
  assert.match(general.body, /-webkit-text-fill-color: transparent !important/);
});

// hideText / showText: document, open shadow root, same-origin frame (with its own shadow root), foreign frame.
function framedPage() {
  const pageSheet = new FakeSheet();
  const innerHost = el('div');
  const innerShadow = fakeRoot(11, [el('p')]);
  innerHost.shadowRoot = innerShadow;
  const frameWin = fakeWindow();
  const frameDoc = fakeRoot(9, [innerHost], { win: frameWin });
  frameDoc.documentElement = { offsetHeight: 1 };
  innerShadow.ownerDocument = frameDoc;
  const shadowHost = el('div');
  const shadowRoot = fakeRoot(11, [el('p')], { adopted: [pageSheet] });
  shadowHost.shadowRoot = shadowRoot;
  const frame = el('iframe');
  frame.contentDocument = frameDoc;
  const foreign = el('iframe');
  Object.defineProperty(foreign, 'contentDocument', { get: () => { throw new Error('cross-origin'); } });
  const nulled = el('frame');
  nulled.contentDocument = null;
  const win = fakeWindow();
  const document = fakeRoot(9, [el('body', {}, shadowHost, frame, foreign, nulled)], { adopted: [pageSheet], win });
  document.documentElement = { offsetHeight: 1 };
  shadowRoot.ownerDocument = document;
  return { document, shadowRoot, frameDoc, innerShadow, pageSheet, win, frameWin, call: sandboxFor(document) };
}

test('Z4 hideText: dokument, shadow root i ramka; arkusz z okna wlasciwego dokumentu, arkusze strony zostaja', async () => {
  const p = framedPage();
  assert.deepEqual(await p.call({ op: 'hideText', css: 'HIDE' }), { roots: 4, failed: 0 });
  for (const [root, win, kept] of [[p.document, p.win, 1], [p.shadowRoot, p.win, 1], [p.frameDoc, p.frameWin, 0], [p.innerShadow, p.frameWin, 0]]) {
    assert.equal(root.adoptedStyleSheets.length, kept + 1);
    if (kept) assert.equal(root.adoptedStyleSheets[0], p.pageSheet);
    const ours = root.adoptedStyleSheets.at(-1);
    assert.ok(ours instanceof win.CSSStyleSheet);
    assert.equal(ours.text, 'HIDE');
  }
  assert.equal(p.pageSheet.text, '', 'the page sheet is not rewritten');
});

test('Z4 showText: najpierw arkusz bez przejsc i przeliczenie stylow, potem usuniecie tylko naszych arkuszy', async () => {
  const p = framedPage();
  await p.call({ op: 'hideText', css: 'HIDE' });
  const ours = p.document.adoptedStyleSheets.at(-1);
  const late = new FakeSheet(); // added by the page after ours
  p.document.adoptedStyleSheets = [...p.document.adoptedStyleSheets, late];
  const flushed = [];
  for (const [name, doc] of [['top', p.document], ['frame', p.frameDoc]]) {
    doc.documentElement = { get offsetHeight() { flushed.push([name, ours.text, doc.adoptedStyleSheets.length]); return 1; } };
  }
  assert.equal(await p.call({ op: 'showText', css: 'STILL' }), 4);
  assert.deepEqual(flushed, [['top', 'STILL', 3], ['frame', 'STILL', 1]], 'flushed with the transitions still off');
  assert.deepEqual(Array.from(p.document.adoptedStyleSheets, (s) => s === p.pageSheet || s === late), [true, true]);
  assert.equal(p.shadowRoot.adoptedStyleSheets.length, 1);
  assert.equal(p.frameDoc.adoptedStyleSheets.length, 0);
  assert.equal(p.innerShadow.adoptedStyleSheets.length, 0);
  assert.equal(await p.call({ op: 'showText', css: 'STILL' }), 0, 'nothing is removed twice');
});

test('Z4 hideText: korzen, ktory nie przyjmuje arkusza, nie zatrzymuje reszty i jest liczony', async () => {
  const p = framedPage();
  Object.defineProperty(p.shadowRoot, 'adoptedStyleSheets', { get: () => [], set: () => { throw new Error('refused'); } });
  assert.deepEqual(await p.call({ op: 'hideText', css: 'HIDE' }), { roots: 3, failed: 1 });
});

test('Z4 skrypt strony nadal jest jednym stalym tekstem bez css w srodku', () => {
  assert.equal(PAGE_SCRIPT, String(pageScript));
  assert.ok(!PAGE_SCRIPT.includes('transparent !important'));
});
