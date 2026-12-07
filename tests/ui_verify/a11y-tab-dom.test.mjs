// Tab walk and DOM changes (CORE-2800-UI-VERIFY-A11Y, F2): a walk repeated when nodes disappear (Z1, K1), content hidden
// by a closed <details> (Z2, K2) and a walk that starts at the beginning of the document (Z3, K3). Pure logic, the page
// script on a fake DOM and the runner with a scripted page. No browser (the browser cases are in a11y-e2e.test.mjs).
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import { PAGE_SCRIPT, createA11yRunner } from '../../library/skills/ui-verify/scripts/lib/a11y-page.mjs';
import { analyzeTab } from '../../library/skills/ui-verify/scripts/lib/a11y-tab.mjs';
import { CONFIRMABLE_REASONS, LIMIT_REASONS } from '../../library/skills/ui-verify/scripts/lib/a11y-schema.mjs';
import { validateA11yConfig } from '../../library/skills/ui-verify/scripts/lib/a11y-config.mjs';

const CONFIG_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'uv-a11y-tab-dom-'));
after(() => fs.rmSync(CONFIG_DIR, { recursive: true, force: true }));

// ---------- pure logic ----------

const step = (key, x = 0, y = 0, extra = {}) => ({ key, selector: `#${key}`, tabindex: null, box: { x, y, width: 50, height: 20 }, inDocument: true, inModal: false, kind: 'element', ...extra });
const BODY = { key: 'body', selector: 'body', kind: 'body' };
const cand = (key) => ({ key, selector: `#${key}`, tabindex: null });
const rows = (findings) => findings.map((f) => [f.rule, f.verdict, f.reason ?? null, f.selector ?? null]);

test('schemat: dom-changed to limit (bez potwierdzenia)', () => {
  assert.ok(LIMIT_REASONS.includes('dom-changed') && !CONFIRMABLE_REASONS.includes('dom-changed'));
});

test('analiza: po drugiej zmianie DOM tab-unreachable, tab-trap i tab-order-visual to UNVERIFIED dom-changed; tabindex dodatni zostaje FAIL', () => {
  const options = { order: { mode: 'fail' } };
  const cut = { raw: [step('a', 0, 200, { tabindex: 2 }), step('b', 0, 0), BODY], candidates: [cand('a'), cand('b'), cand('c')] };
  assert.deepEqual(rows(analyzeTab({ ...cut, options }).findings), [
    ['tab-positive-tabindex', 'FAIL', null, '#a'], ['tab-unreachable', 'FAIL', null, '#c'], ['tab-order-visual', 'FAIL', null, null],
  ], 'without a DOM change every one stays FAIL');
  const changed = analyzeTab({ ...cut, options: { ...options, domChanged: true } });
  assert.deepEqual(rows(changed.findings), [
    ['tab-positive-tabindex', 'FAIL', null, '#a'], ['tab-unreachable', 'UNVERIFIED', 'dom-changed', '#c'], ['tab-order-visual', 'UNVERIFIED', 'dom-changed', null],
  ]);
  assert.equal(changed.findings[2].hashBasis, '#a>#b');
  const trap = { raw: [step('a'), step('b', 60), step('b', 60), step('b', 60)], candidates: [cand('a'), cand('b'), cand('c')] };
  assert.deepEqual(rows(analyzeTab(trap).findings), [['tab-trap', 'FAIL', null, null]]);
  assert.deepEqual(rows(analyzeTab({ ...trap, options: { domChanged: true } }).findings), [['tab-trap', 'UNVERIFIED', 'dom-changed', null]]);
});

// ---------- runner with a scripted page ----------

const FakePNG = { sync: { read: (buf) => { const { w, h, fill } = JSON.parse(buf.toString()); return { width: w, height: h, data: new Uint8Array(w * h * 4).fill(fill) }; } } };
const fakePixelmatch = (a, b, out) => {
  for (let i = 0; i < a.length; i += 4) if (a[i] !== b[i]) { out[i] = 255; out[i + 1] = 0; out[i + 2] = 0; out[i + 3] = 255; }
};
const el = (key, over = {}) => ({ kind: 'element', key, id: key, idUnique: true, chain: [], tabindex: null, box: { x: 20, y: 20, width: 30, height: 30 }, vr: { x: 20, y: 20, width: 30, height: 30 }, inDocument: true, inModal: false, focusVisible: true, signals: {}, ...over });
const target = (key, over = {}) => ({ key, id: key, idUnique: true, chain: [], box: { x: 10, y: 10, width: 100, height: 40 }, display: 'block', parentHasText: false, userAgent: false, labelBox: null, tabindex: null, disabled: false, inert: false, inModal: false, radioGroup: null, radioChecked: false, ...over });

// A browser model of sequential focus navigation. `passes[i]` describes the DOM during the i-th walk: `order` (elements in
// Tab order, null = the document end), `start` (index Tab begins after; -1 = beginning of the document), `next(at)` (a page
// handler that overrides the browser), `lost` (keys whose focusin drops the focus to body), `changed` (answer of tabChanged).
async function audit(passes, { checks = ['focus', 'tab-order'] } = {}) {
  const v = validateA11yConfig({ version: 1, pages: [{ id: 'p', url: 'a.html', checks, assert: { selector: 'main' } }] }, { configDir: CONFIG_DIR });
  assert.ok(v.ok, v.errors.join('; '));
  const state = { walk: -1, collects: 0, at: -1, focused: null, blurred: false, presses: 0, ops: [] };
  const pass = () => passes[Math.min(Math.max(state.walk, 0), passes.length - 1)];
  const ops = {
    validate: (a) => a.selectors.map(() => true),
    settle: () => ({ width: 10, height: 10 }),
    collect: () => {
      const p = passes[Math.min(state.collects, passes.length - 1)];
      state.collects += 1;
      return { frames: 0, dir: 'ltr', targets: { truncated: false, items: p.targets || p.order.map((s) => target(s.key, { tabindex: s.tabindex })) } };
    },
    resetFocus: () => {
      state.walk += 1;
      state.focused = null;
      // blur keeps the starting point of sequential navigation (autofocus, focus() on load, the end of the previous walk)
      if (pass().start !== undefined) state.at = pass().start;
      return true;
    },
    tabChanged: () => ({ changed: pass().changed === true }),
    active: () => state.focused || { kind: 'body' },
    blur: () => { state.blurred = true; return true; },
    refocus: () => { state.blurred = false; return true; },
  };
  const page = {
    on() {}, url: () => 'x', async goto() {}, async waitForFunction() {},
    async evaluate(fn, args) { state.ops.push(args.op); assert.ok(ops[args.op], `unexpected page operation ${args.op}`); return ops[args.op](args); },
    keyboard: {
      async press() {
        state.presses += 1;
        assert.ok(state.presses < 200, 'the walk does not end');
        const p = pass();
        let at;
        if (p.next) at = p.next(state.at, state.focused);
        else at = state.at + 1 >= p.order.length ? -1 : state.at + 1;
        state.at = at;
        const found = at < 0 ? null : p.order[at];
        state.focused = found && !(p.lost || []).includes(found.key) ? found : null;
      },
    },
    async screenshot({ clip }) { return Buffer.from(JSON.stringify({ w: clip.width, h: clip.height, fill: state.blurred || state.focused?.flat ? 255 : 0 })); },
    async close() {},
  };
  const context = { setDefaultTimeout() {}, async route() {}, async newPage() { return page; }, pages: () => [page], async close() {} };
  const runner = createA11yRunner({ browser: { newContext: async () => context }, imaging: { PNG: FakePNG, pixelmatch: fakePixelmatch }, config: v.config, configDir: CONFIG_DIR });
  const result = await runner.auditPage(v.config.pages[0]);
  await runner.close();
  const of = (rule) => result.findings.filter((f) => f.rule === rule).map((f) => [f.selector ?? null, f.verdict, f.reason ?? null]);
  return { result, of, state, focus: of('focus-keyboard-indicator'), tab: of('tab-unreachable') };
}

const abc = [el('a'), el('b'), el('c')];
const ALL_PASS = [['#a', 'PASS', null], ['#b', 'PASS', null], ['#c', 'PASS', null]];

test('Z1 jedna podmiana: zbieranie celow i przejscie powtorzone raz, wyniki Tab i focus-* z drugiego przejscia (PASS)', async () => {
  const old = [el('old-a'), el('old-b'), el('old-c')];
  const run = await audit([{ order: old, lost: ['old-b', 'old-c'], changed: true }, { order: abc, start: -1 }]);
  assert.deepEqual(run.tab, [[null, 'PASS', null]]);
  assert.deepEqual(run.focus, ALL_PASS, 'nothing of the first walk is left, nothing is doubled');
  assert.deepEqual(run.result.sequence, ['#a', '#b', '#c']);
  assert.equal(run.state.collects, 2);
  assert.equal(run.state.walk, 1);
  assert.equal(run.result.warnings.filter((w) => w.code === 'tab-end').length, 1, 'warnings of the second walk only');
});

test('Z1 podmiana przy kazdym przejsciu, fokus spada na body i ucina sekwencje: UNVERIFIED dom-changed, focus-* i tabindex dodatni zostaja', async () => {
  const order = [el('a', { tabindex: 1 }), el('b'), el('c')];
  const churn = { order, lost: ['b'], next: (at, focused) => (at === 0 ? 1 : at === 1 ? -1 : focused ? 1 : 0), start: -1, changed: true };
  const run = await audit([churn, churn]);
  assert.deepEqual(run.tab, [['#b', 'UNVERIFIED', 'dom-changed'], ['#c', 'UNVERIFIED', 'dom-changed']]);
  assert.deepEqual(run.focus, [['#a', 'PASS', null]]);
  assert.deepEqual(run.of('tab-positive-tabindex'), [['#a', 'FAIL', null]]);
  assert.equal(run.state.walk, 1, 'repeated once, not until it is quiet');
});

test('Z1 podmiana przy kazdym przejsciu i nic nie zmierzone: focus i tab-unreachable nie daja prozniowego PASS', async () => {
  const gone = { order: [el('a')], lost: ['a'], start: -1, changed: true, targets: [] };
  const run = await audit([gone, gone]);
  assert.deepEqual(run.focus, [[null, 'UNVERIFIED', 'dom-changed']]);
  assert.deepEqual(run.tab, [[null, 'UNVERIFIED', 'dom-changed']]);
});

test('Z1 sama kontrola focus: podmiana tez powtarza przejscie', async () => {
  const run = await audit([{ order: [el('old')], changed: true }, { order: abc, start: -1 }], { checks: ['focus'] });
  assert.deepEqual(run.focus, ALL_PASS);
  assert.equal(run.state.walk, 1);
  assert.deepEqual(run.state.ops.filter((o) => o === 'collect'), ['collect'], 'the targets are collected again (the page compares them)');
});

test('Z1 negatywny: bez zmian DOM cel nieosiagalny to FAIL, jedno przejscie, focus-* bez powtorzen', async () => {
  const run = await audit([{ order: abc, next: (at) => (at < 0 ? 0 : at === 0 ? 2 : -1), start: -1 }]);
  assert.deepEqual(run.tab, [['#b', 'FAIL', null]]);
  assert.deepEqual(run.focus, [['#a', 'PASS', null], ['#c', 'PASS', null]]);
  assert.equal(run.state.walk, 0);
  assert.equal(run.state.collects, 1);
});

test('Z1 negatywny: bez zmian DOM sekwencja ucieta przez body dalej daje FAIL (dalsze przystanki po ucieciu jej nie zaslaniaja)', async () => {
  // #b drops the focus; the next Tab goes on from #b, so what follows the cut is not the whole document
  const abcd = [...abc, el('d')];
  const run = await audit([{ order: abcd, lost: ['b'], start: -1 }]);
  assert.deepEqual(run.tab, [['#b', 'FAIL', null], ['#c', 'FAIL', null], ['#d', 'FAIL', null]]);
  assert.deepEqual(run.focus, [['#a', 'PASS', null], ['#c', 'PASS', null], ['#d', 'PASS', null]], 'what the rejected lap measured stays');
  assert.deepEqual(run.result.sequence, ['#a']);
});

test('Z1 negatywny: bez zmian DOM pulapka fokusu to FAIL tab-trap', async () => {
  const run = await audit([{ order: abc, next: (at) => (at < 0 ? 0 : 1), start: -1 }]);
  assert.deepEqual(run.of('tab-trap'), [[null, 'FAIL', null]]);
  assert.equal(run.state.walk, 0);
});

// ---------- Z3: the walk starts at the beginning of the document ----------

const five = [el('first'), el('second'), el('middle'), el('fourth'), el('last')];
const NAMES = ['#first', '#second', '#middle', '#fourth', '#last'];

test('Z3 start w srodku strony (autofocus, focus()): wszystkie cele odwiedzone, takze wczesniejsze; sekwencja od poczatku', async () => {
  const run = await audit([{ order: five, start: 2 }]);
  assert.deepEqual(run.tab, [[null, 'PASS', null]]);
  assert.deepEqual(run.result.sequence, NAMES);
  assert.deepEqual(run.focus.map((f) => f[0]).sort(), [...NAMES].sort(), 'each element measured once');
});

test('Z3 autofocus na ostatnim elemencie (pierwszy Tab daje body): przejscie od poczatku', async () => {
  const run = await audit([{ order: five, start: 4 }]);
  assert.deepEqual(run.tab, [[null, 'PASS', null]]);
  assert.deepEqual(run.result.sequence, NAMES);
});

test('Z3 strona bez autofocus: jedno dodatkowe nacisniecie Tab, wyniki bez zmian', async () => {
  const run = await audit([{ order: five, start: -1 }]);
  assert.deepEqual(run.result.sequence, NAMES);
  assert.equal(run.state.presses, 7, 'five stops, body, one probe');
  assert.equal(run.focus.length, 5);
});

test('Z3 pulapka przed miejscem startu zostaje wykryta', async () => {
  // from #middle the walk reaches the end; from the beginning #second keeps the focus
  const run = await audit([{ order: five, start: 2, next: (at) => (at === 1 ? 1 : at + 1 >= five.length ? -1 : at + 1) }]);
  assert.deepEqual(run.of('tab-trap'), [[null, 'FAIL', null]]);
  assert.deepEqual(run.result.sequence, ['#first', '#second', '#second'], 'a trap is cut on the third press on one element');
});

test('Z3 modal z pulapka fokusu: przejscie nie dochodzi do body, wiec jest dokladnie jak dzis (bez dodatkowych nacisniec)', async () => {
  const modal = ['m1', 'm2', 'm3'].map((k) => el(k, { inModal: true }));
  const targets = [target('behind'), ...modal.map((s) => target(s.key, { inModal: true }))];
  const run = await audit([{ order: modal, targets, start: -1, next: (at) => (at + 1) % 3 }]);
  assert.deepEqual(run.result.sequence, ['#m1', '#m2', '#m3']);
  assert.deepEqual(run.tab, [[null, 'PASS', null]]);
  assert.equal(run.state.presses, 4, 'm1, m2, m3 and the wrap');
});

test('Z3 odrzucone drugie okrazenie: zmierzony FAIL fokusu nie znika', async () => {
  const run = await audit([{ order: [...abc, el('d', { flat: true })], lost: ['b'], start: -1 }]);
  assert.deepEqual(run.focus, [['#a', 'PASS', null], ['#c', 'PASS', null], ['#d', 'FAIL', null]]);
  assert.deepEqual(run.result.sequence, ['#a'], 'the sequence is still the one of the first lap');
});

test('Z3 odrzucone drugie okrazenie: ten sam selektor, regula i wynik raz; inny wynik tego samego selektora zostaje', async () => {
  const order = [el('a'), el('b'), el('c', { id: 'a' }), el('d', { id: 'a', flat: true })];
  const run = await audit([{ order, lost: ['b'], start: -1 }]);
  assert.deepEqual(run.focus, [['#a', 'PASS', null], ['#a', 'FAIL', null]]);
});

// ---------- the page script on a fake DOM ----------

const STYLE = {
  display: 'block', visibility: 'visible', opacity: '1', filter: 'none', mixBlendMode: 'normal', backgroundImage: 'none', boxShadow: 'none',
  backgroundColor: 'rgba(0, 0, 0, 0)', color: 'rgb(0, 0, 0)', overflowX: 'visible', overflowY: 'visible', clip: 'auto', clipPath: 'none',
  position: 'static', transform: 'none', pointerEvents: 'auto', appearance: 'auto', content: 'none', getPropertyValue: () => '',
};
const text = (data) => ({ nodeType: 3, data, parentElement: null, isConnected: true });

function h(tag, over = {}, ...children) {
  const { attrs = {}, type, style = {} } = over;
  const node = {
    nodeType: 1, tagName: tag.toUpperCase(), attrs: { ...attrs }, id: attrs.id || '', childNodes: children.map((c) => (typeof c === 'string' ? text(c) : c)),
    parentElement: null, shadowRoot: null, isConnected: true, style_: { ...STYLE, ...style }, style: { getPropertyPriority: () => '' }, labels: [],
    ...(type !== undefined ? { type } : {}),
    getAttribute(n) { return Object.hasOwn(this.attrs, n) ? this.attrs[n] : null; },
    hasAttribute(n) { return Object.hasOwn(this.attrs, n); },
    matches() { return false; },
    closest(sel) {
      for (let n = this; n; n = n.parentElement) if (matches(n, sel)) return n;
      return null;
    },
    contains(o) { for (let n = o; n; n = n.parentElement) if (n === this) return true; return false; },
    getBoundingClientRect: () => ({ left: 10, top: 10, width: 40, height: 20, right: 50, bottom: 30 }),
    getClientRects() { return [this.getBoundingClientRect()]; },
    getRootNode() { return this.root; },
    get children() { return this.childNodes.filter((c) => c.nodeType === 1); },
    get previousElementSibling() { const s = this.parentElement ? this.parentElement.children : []; return s[s.indexOf(this) - 1] || null; },
    get nextElementSibling() { const s = this.parentElement ? this.parentElement.children : []; return s[s.indexOf(this) + 1] || null; },
    focus() {}, blur() {},
  };
  for (const c of node.childNodes) c.parentElement = node;
  return node;
}

// `tag`, `tag[attr]`, `[attr="v"]`, `:not([type="hidden"])` and `details:not([open])`: what the page script asks for.
function matches(node, selector) {
  return selector.split(',').some((part) => {
    let s = part.trim();
    if (s === '*') return true;
    for (const m of s.matchAll(/:not\(\[([a-z-]+)(?:="([^"]*)")?\]\)/g)) {
      const have = m[1] === 'type' ? node.type : node.getAttribute(m[1]);
      if (m[2] === undefined ? have !== null : have === m[2]) return false;
    }
    s = s.replace(/:not\([^)]*\)/g, '');
    const tag = /^[a-z]+/.exec(s);
    if (tag && node.tagName !== tag[0].toUpperCase()) return false;
    return [...s.matchAll(/\[([a-z-]+)(?:="([^"]*)")?\]/g)].every((m) => node.hasAttribute(m[1]) && (m[2] === undefined || node.getAttribute(m[1]) === m[2]));
  });
}

// An open shadow root; `slot(...)` marks the light nodes assigned to a <slot>.
function shadow(host, ...nodes) {
  host.shadowRoot = { host, childNodes: nodes, activeElement: null, getElementById: () => null };
  return host;
}
function slot(...assigned) {
  const node = h('slot', { style: { display: 'contents' } });
  for (const a of assigned) a.assignedSlot = node;
  return node;
}

// Only `rgb(r, g, b)` and `#rrggbb` are colours here; other values are ignored, as a canvas ignores what it can not read.
function fakeCanvas() {
  let fill = '#000000';
  return { getContext: () => ({
    get fillStyle() { return fill; },
    set fillStyle(v) {
      const m = /^rgb\((\d+), (\d+), (\d+)\)$/.exec(v);
      if (m) fill = `#${m.slice(1).map((n) => Number(n).toString(16).padStart(2, '0')).join('')}`;
      else if (/^#[0-9a-f]{6}$/i.test(v)) fill = v;
    },
    clearRect() {}, fillRect() {}, getImageData: () => ({ data: [0, 0, 0, 0] }),
  }) };
}

function page(...children) {
  return pageIn({}, ...children);
}

// `supports`: what CSS.supports answers (undefined or null: no CSS object). `node.content_`: computed style of ::details-content.
// `reads`: that style of the untouched <details> the script probes with.
function pageIn({ supports, reads }, ...children) {
  const body = h('body', {}, ...children);
  body.appendChild = () => {}; // the probe <details> of the script
  const html = h('html', {}, body);
  const elements = (root) => {
    const out = [];
    const walk = (n) => { for (const c of n.childNodes) if (c.nodeType === 1) { out.push(c); walk(c); } };
    walk(root);
    return out;
  };
  const document = {
    body, documentElement: Object.assign(html, { scrollWidth: 400, scrollHeight: 300 }), activeElement: body,
    querySelectorAll: (sel) => [html, ...elements(html)].filter((n) => matches(n, sel)),
    createElement: (tag) => {
      if (tag === 'canvas') return fakeCanvas();
      if (reads && tag === 'details') return { content_: reads };
      return reads && tag === 'div' ? { style: {}, attachShadow: () => ({ appendChild() {} }) } : {};
    },
    createRange: () => { let node = null; return { selectNodeContents(n) { node = n; }, getClientRects: () => (node.parentElement || node.assignedSlot ? [{ left: 10, top: 10, width: 40, height: 10 }] : []) }; },
    createTreeWalker: (root) => {
      const list = [];
      const walk = (n) => { for (const c of n.childNodes) { if (c.nodeType === 3) list.push(c); else walk(c); } };
      walk(root);
      let i = 0;
      return { nextNode: () => list[i++] || null };
    },
    elementFromPoint: () => null,
    elementsFromPoint: () => [],
  };
  const root = (r, rootNode) => {
    for (const n of elements(r)) {
      n.root = rootNode;
      if (n.shadowRoot) {
        const s = n.shadowRoot;
        s.querySelectorAll = (sel) => elements(s).filter((x) => matches(x, sel));
        for (const c of s.childNodes) c.parentElement = null;
        for (const c of s.childNodes) { c.root = s; if (c.shadowRoot) root({ childNodes: [c] }, s); }
        root(s, s);
      }
    }
  };
  html.root = document;
  root(html, document);
  const sandbox = { document, scrollX: 0, scrollY: 0, innerWidth: 400, innerHeight: 300, scrollTo() {}, NodeFilter: { SHOW_TEXT: 4 }, getComputedStyle: (n, p) => (p === '::details-content' && n.content_ ? n.content_ : p ? { ...STYLE } : n.style_) };
  if (supports !== undefined && supports !== null) sandbox.CSS = { supports: (q) => supports && q === 'selector(::details-content)' };
  const fn = vm.runInNewContext(`(${PAGE_SCRIPT})`, sandbox);
  return { document, call: (args) => fn(args).then((v) => JSON.parse(JSON.stringify(v))) };
}

const id = (value, extra = {}) => ({ attrs: { id: value, ...extra } });
const button = (value, label = value) => h('button', id(value), label);

function detailsTree() {
  const slottedButton = button('slotted');
  const slottedText = text('slotted words');
  const inShadow = button('in-shadow');
  const slotHost = shadow(h('div', id('slot-host'), slottedButton, slottedText), h('details', {}, h('summary', id('shadow-summary'), 'open me'), slot(slottedButton, slottedText)));
  const outsideLabel = h('label', id('outside-label'), 'Outside');
  const box = h('input', { ...id('box'), type: 'checkbox' });
  box.labels = [outsideLabel];
  return [
    h('details', id('outer'),
      h('summary', id('top-summary'), h('span', id('summary-span'), 'in summary'), h('a', { attrs: { id: 'summary-link', href: '#' } }, 'link')),
      'direct words',
      h('div', {},
        button('hidden-button'),
        h('details', id('inner'), h('summary', id('inner-summary'), 'inner'), button('inner-button')),
        h('details', { attrs: { id: 'inner-open', open: '' } }, h('summary', id('open-summary'), 'open inside'), button('open-button')),
        shadow(h('div', id('deep-host')), button('deep-shadow-button')),
        box)),
    h('details', { attrs: { open: '' } }, h('summary', id('shown-summary'), 'shown'), button('shown-button')),
    h('details', {}, h('summary', id('first-summary'), 'first'), h('summary', id('second-summary'), 'second')),
    slotHost,
    shadow(h('div', id('own-details')), h('details', {}, h('summary', id('own-summary'), 'own'), inShadow)),
    outsideLabel,
  ];
}

const SHOWN = ['first-summary', 'own-summary', 'shadow-summary', 'shown-button', 'shown-summary', 'summary-link', 'top-summary'];
const HIDDEN_BUTTONS = ['deep-shadow-button', 'hidden-button', 'in-shadow', 'inner-button', 'open-button', 'slotted'];
const HIDDEN_SUMMARIES = ['inner-summary', 'open-summary', 'second-summary'];

test('Z2 cele: nic ukrytego zamknietym details (takze zagniezdzonym i przez shadow root); pierwszy summary i potomkowie sa', async () => {
  const out = await page(...detailsTree()).call({ op: 'collect', want: { targets: true }, limits: { targets: 100 } });
  assert.deepEqual(out.targets.items.map((i) => i.id).filter((i) => i !== 'outside-label').sort(), SHOWN);
});

test('Z2 tekst: ukryty zamknietym details jest hidden (EXEMPT), w summary i w otwartym details nie', async () => {
  const out = await page(...detailsTree()).call({ op: 'collect', want: { contrast: true }, limits: { contrast: 100 } });
  const hidden = Object.fromEntries(out.contrast.items.map((i) => [i.id, i.hidden]));
  // #top-summary has no text of its own, so it is not a contrast item
  for (const i of ['summary-span', 'summary-link', 'first-summary', 'own-summary', 'shadow-summary', 'shown-summary', 'shown-button', 'outside-label']) {
    assert.equal(hidden[i], false, `shown: ${i}`);
  }
  for (const i of [...HIDDEN_BUTTONS.filter((x) => x !== 'slotted'), ...HIDDEN_SUMMARIES]) assert.equal(hidden[i], true, `hidden: ${i}`);
  assert.equal(hidden.slotted, true, 'slotted into a closed details');
  assert.equal(hidden.outer, true, 'a text node directly in a closed details');
  assert.equal(hidden['slot-host'], true, 'a text node slotted into a closed details');
});

test('Z2 non-text: ukryte kandydaty (takze zagniezdzone summary) sa hidden, ukryty checkbox nie udaje pseudo-elementu', async () => {
  const out = await page(...detailsTree()).call({ op: 'nonText', limit: 100 });
  // non-text does not collect <summary>: only summaries that carry a role would be candidates, so buttons and links decide
  const hidden = Object.fromEntries(out.items.map((i) => [i.id, i.hidden]));
  for (const i of ['summary-link', 'shown-button']) assert.equal(hidden[i], false, `shown: ${i}`);
  for (const i of [...HIDDEN_BUTTONS, 'box']) assert.equal(hidden[i], true, `hidden: ${i}`);
  assert.equal(out.items.find((i) => i.id === 'box').pseudoControl, false);
});

test('Z2 non-text: summary z rola w zamknietym zewnetrznym details jest hidden, w otwartym lancuchu nie', async () => {
  const dom = page(
    h('details', {}, h('summary', {}, 'o'), h('details', {}, h('summary', { attrs: { id: 'deep', role: 'button' } }, 'x'))),
    h('details', {}, h('summary', { attrs: { id: 'top', role: 'button' } }, h('button', id('in-top'), 'y'))),
  );
  const out = await dom.call({ op: 'nonText', limit: 100 });
  assert.deepEqual(out.items.map((i) => [i.id, i.hidden]), [['deep', true], ['top', false], ['in-top', false]]);
});

// ---------- Z1: the page notices that nodes disappeared ----------

const COLLECT = { op: 'collect', want: { targets: true }, limits: { targets: 100 } };

test('Z1 skrypt strony: zniknal wezel celu po zebraniu albo w trakcie przejscia; bez zmian to false', async () => {
  const [a, b] = [button('a'), button('b')];
  const dom = page(a, b);
  await dom.call(COLLECT);
  await dom.call({ op: 'resetFocus' });
  assert.deepEqual(await dom.call({ op: 'tabChanged' }), { changed: false });
  b.isConnected = false;
  assert.deepEqual(await dom.call({ op: 'tabChanged' }), { changed: true });
  // replaced between collecting the targets and the walk
  const late = page(button('c'));
  const old = late.document.querySelectorAll('button')[0];
  await late.call(COLLECT);
  old.isConnected = false;
  old.parentElement.childNodes.splice(0, 1);
  await late.call({ op: 'resetFocus' });
  assert.deepEqual(await late.call({ op: 'tabChanged' }), { changed: true });
});

test('Z1 skrypt strony: bez zbierania celow liczy sie migawka z resetFocus i wezly, ktore mialy fokus', async () => {
  const [a, extra] = [button('a'), h('div', { attrs: { tabindex: '0' } })];
  const dom = page(a, extra);
  await dom.call({ op: 'resetFocus' });
  extra.isConnected = false;
  assert.deepEqual(await dom.call({ op: 'tabChanged' }), { changed: true });

  const stable = page(button('a'));
  await stable.call({ op: 'resetFocus' });
  const added = button('late');
  added.root = stable.document;
  added.parentElement = stable.document.body;
  stable.document.activeElement = added;
  await stable.call({ op: 'active' });
  assert.deepEqual(await stable.call({ op: 'tabChanged' }), { changed: false });
  added.isConnected = false;
  assert.deepEqual(await stable.call({ op: 'tabChanged' }), { changed: true });
});

test('Z1 skrypt strony: znikajacy element, ktory nie jest przystankiem (tabindex -1, disabled, etykieta, ukryty), to nie zmiana', async () => {
  const quiet = [
    h('div', { attrs: { tabindex: '-1' } }), h('button', { attrs: { 'aria-disabled': 'true' } }, 'off'),
    h('label', {}, 'name'), h('button', { style: { display: 'none' } }, 'none'),
  ];
  quiet[2].control = {};
  const dom = page(...quiet);
  await dom.call(COLLECT);
  await dom.call({ op: 'resetFocus' });
  for (const n of quiet) n.isConnected = false;
  assert.deepEqual(await dom.call({ op: 'tabChanged' }), { changed: false });
});

test('Z1 skrypt strony: brak migawki (nowy dokument po nawigacji) to zmiana', async () => {
  assert.deepEqual(await page(button('a')).call({ op: 'tabChanged' }), { changed: true });
});

// ---------- Z2: closed details whose content the page shows through ::details-content ----------

const SHOWS = { contentVisibility: 'visible', display: 'block' };
const HIDES = { contentVisibility: 'hidden', display: 'block' };
// a closed details with a direct text, a button, text in a nested closed details and the same inside a shadow root
function shown(content, inner = content, { supports = true, reads = HIDES, drawn } = {}) {
  const nested = h('details', {}, h('summary', {}, 'n'), button('nested-button'));
  const shadowed = h('details', {}, h('summary', {}, 's'), button('shadow-button'));
  const outer = h('details', id('outer'), h('summary', id('sum'), 'o'), 'direct words', button('plain-button'), nested, shadow(h('div', {}), shadowed));
  outer.content_ = content;
  shadowed.content_ = content;
  nested.content_ = inner;
  // `drawn`: what checkVisibility answers for the elements in the content
  if (drawn !== undefined) for (const d of [outer, nested, shadowed]) for (const c of d.children.slice(1)) c.checkVisibility = () => drawn;
  return pageIn({ supports, reads }, outer);
}
async function seen(dom) {
  const out = await dom.call({ op: 'collect', want: { targets: true, contrast: true }, limits: { targets: 100, contrast: 100 } });
  const nonText = await dom.call({ op: 'nonText', limit: 100 });
  const buttons = ['plain-button', 'nested-button', 'shadow-button'];
  return {
    targets: out.targets.items.map((i) => i.id).filter((i) => buttons.includes(i)).sort(),
    text: out.contrast.items.filter((i) => ['outer', ...buttons].includes(i.id) && !i.hidden).map((i) => i.id).sort(),
    nonText: nonText.items.filter((i) => !i.hidden).map((i) => i.id).sort(),
  };
}
const ALL = ['nested-button', 'plain-button', 'shadow-button'];
const NOTHING = { targets: [], text: [], nonText: [] };

test('Z2 ::details-content widoczne: tresc zamknietego details (zagniezdzonego, w shadow root, tekst wprost) jest mierzona i jest celem', async () => {
  assert.deepEqual(await seen(shown(SHOWS)), { targets: ALL, text: ['nested-button', 'outer', 'plain-button', 'shadow-button'], nonText: ALL });
  const inner = await seen(shown(SHOWS, HIDES));
  assert.deepEqual(inner.targets, ['plain-button', 'shadow-button'], 'the nested one keeps its content hidden');
  assert.deepEqual(inner.nonText, ['plain-button', 'shadow-button']);
  assert.deepEqual(await seen(shown(HIDES, SHOWS)), NOTHING, 'an outer hidden content hides what the inner one shows');
});

test('Z2 ::details-content ukryte (content-visibility albo display), takze zwykly zamkniety details: tresc dalej ukryta', async () => {
  for (const content of [HIDES, { contentVisibility: 'visible', display: 'none' }]) assert.deepEqual(await seen(shown(content)), NOTHING, JSON.stringify(content));
});

test('Z2 przegladarka obslugujaca pseudoelement, ale bez odczytu stylu: ukrycie niepotwierdzone, wiec nie EXEMPT', async () => {
  assert.deepEqual((await seen(shown({}))).targets, ALL);
});

test('Z2 styl pseudoelementu nieczytelny (styl elementu albo pusto) w przegladarce, ktora go zna: rozstrzyga checkVisibility, bez niego nie EXEMPT', async () => {
  for (const reads of [{ contentVisibility: 'visible' }, {}]) {
    const options = (drawn) => ({ reads, drawn });
    assert.deepEqual((await seen(shown(reads, reads, options(true)))).targets, ALL);
    assert.deepEqual((await seen(shown(reads, reads, options(undefined)))).targets, ALL, 'nothing confirms that it is hidden');
    const hidden = await seen(shown(reads, reads, options(false)));
    assert.deepEqual([hidden.targets, hidden.nonText], [[], []]);
  }
});

test('Z2 przegladarka bez ::details-content (zwraca styl elementu albo pusto): zamkniety details ukrywa jak dotad', async () => {
  for (const content of [SHOWS, { contentVisibility: '', display: '' }, {}]) {
    for (const supports of [false, null]) assert.deepEqual(await seen(shown(content, content, { supports })), NOTHING, `${JSON.stringify(content)} ${supports}`);
  }
});
