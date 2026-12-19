// CORE-2800-UI-VERIFY-A11Y F3 (Z6, K7): a state indicator drawn by `box-shadow` of the element or painted by its direct
// parent. Runner phase with a scripted page and synthetic screenshots, the page operation on a fake DOM, and the pure
// verdicts. No browser, no clock, no network.
import test, { after } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import vm from 'node:vm';
import { assembleReport } from '../../library/skills/ui-verify/scripts/a11y.mjs';
import { validateA11yConfig } from '../../library/skills/ui-verify/scripts/lib/a11y-config.mjs';
import { PAGE_SCRIPT, createA11yRunner } from '../../library/skills/ui-verify/scripts/lib/a11y-page.mjs';
import { CONFIRMABLE_REASONS, LIMIT_REASONS } from '../../library/skills/ui-verify/scripts/lib/a11y-schema.mjs';

const CONFIG_DIR = fs.mkdtempSync(path.join(os.tmpdir(), 'uv-a11y-state-'));
after(() => fs.rmSync(CONFIG_DIR, { recursive: true, force: true }));

// ---------- fake screenshot: white with the painted rectangles [x, y, w, h, grey] ----------

const FakePNG = { sync: { read: (buf) => {
  const { x, y, w, h, paint } = JSON.parse(buf.toString());
  const data = new Uint8Array(w * h * 4).fill(255);
  for (const [px, py, pw, ph, v] of paint) {
    for (let j = Math.max(py, y); j < Math.min(py + ph, y + h); j++) {
      for (let i = Math.max(px, x); i < Math.min(px + pw, x + w); i++) data.fill(v, ((j - y) * w + (i - x)) * 4, ((j - y) * w + (i - x)) * 4 + 3);
    }
  }
  return { width: w, height: h, data };
} } };

const grey = (v, a = 1) => ({ r: v, g: v, b: v, a });
const CLEAR = { r: 0, g: 0, b: 0, a: 0 };
const noBorder = () => ({ width: 0, style: 'none' });
const noBorders = () => ({ top: noBorder(), right: noBorder(), bottom: noBorder(), left: noBorder() });
const noStates = () => ({ selected: null, pressed: null, checked: null, expanded: null, current: null });
const layer = (over = {}) => ({ inset: false, x: 0, y: 0, blur: 0, spread: 0, colour: grey(0), ...over });
const shadow = (...layers) => ({ scaled: false, layers: layers.map(layer) });

const base = (id, over = {}) => ({
  id, idUnique: true, chain: [], key: id, parent: 'p0', within: [],
  tag: 'div', type: '', role: 'tab', states: { ...noStates(), selected: 'true' },
  hidden: false, opacity: 1, inactive: false, ariaHidden: false, interactive: true, alt: null, named: false, visibleText: true, graphicContent: false,
  control: null, userAgent: false, appearance: 'auto', pseudoControl: false, graphic: null, focused: false,
  box: { x: 20, y: 20, width: 40, height: 20 }, borders: noBorders(), borderRadius: 0,
  flags: { filter: false, group: false, media: false, hit: null }, shadow: null, holder: null, ...over,
});

async function audit({ items, paint = [], doc = { width: 200, height: 80 }, confirmations = [], shifted = 0 }) {
  const cfg = { version: 1, pages: [{ id: 'p', url: 'a.html', checks: ['non-text'], assert: { selector: 'main' } }] };
  const v = validateA11yConfig(cfg, { configDir: CONFIG_DIR });
  assert.ok(v.ok, v.errors.join('; '));
  const ops = {
    validate: (a) => a.selectors.map(() => true), settle: () => doc, collect: () => ({ frames: 0, dir: 'ltr' }),
    nonText: () => ({ truncated: false, items }), recheck: () => ({ ...doc, shifted }),
  };
  const page = {
    on() {}, url: () => 'x', async goto() {}, async waitForFunction() {},
    async evaluate(fn, args) { assert.ok(ops[args.op], `unexpected page operation ${args.op}`); return ops[args.op](args); },
    keyboard: { async press() {} },
    async screenshot() { return Buffer.from(JSON.stringify({ x: 0, y: 0, w: doc.width, h: doc.height, paint })); },
    async close() {},
  };
  const context = { setDefaultTimeout() {}, async route() {}, async newPage() { return page; }, pages: () => [page], async close() {} };
  const runner = createA11yRunner({ browser: { newContext: async () => context }, imaging: { PNG: FakePNG, pixelmatch: () => {} }, config: v.config, configDir: CONFIG_DIR });
  const result = await runner.auditPage(v.config.pages[0]);
  await runner.close();
  const report = assembleReport({ pages: [result], config: v.config, exceptionsData: { exceptions: [], confirmations }, now: '2026-12-06', digest: 'x', masker: null });
  const findings = report.pages[0].findings.filter((f) => f.rule === 'non-text-contrast');
  const of = (id) => {
    const found = findings.filter((f) => f.selector === `#${id}`);
    assert.equal(found.length, 1, `#${id}: ${JSON.stringify(findings)}`);
    return found[0];
  };
  return { report, findings, of };
}
const view = (f) => [f.verdict, f.reason ?? f.measured?.kind ?? null];
const only = async (item, paint) => (await audit({ items: [item], paint })).of(item.id);

// UIV-PAINT K3(a): the re-check of the non-text phase also runs when nothing was measured and there is no screenshot.
test('K3(a) non-text: kandydat EXEMPT (ukryty) bez zrzutu, ktory sie pokazuje, to UNVERIFIED layout-shift; bez zmiany zwykly wynik', async () => {
  const items = [base('h', { hidden: true })];
  const quiet = await audit({ items });
  assert.deepEqual(view(quiet.of('h')), ['EXEMPT', 'not-rendered']);
  assert.equal(quiet.findings.some((f) => f.reason === 'layout-shift'), false);
  const shifted = await audit({ items, shifted: 1 });
  assert.deepEqual(shifted.findings.map((f) => [f.selector ?? null, f.verdict, f.reason ?? null]), [['#h', 'EXEMPT', 'not-rendered'], [null, 'UNVERIFIED', 'layout-shift']]);
  assert.equal(shifted.report.exit, 3);
});

// ---------- the element's own box-shadow ----------

// The element: [20, 20, 40, 20], white, no border. Outer ring of 3 px, inset stripe of 4 px on the left, underline 3 px.
const SHAPES = [
  ['pierscien zewnetrzny', { spread: 3 }, (v) => [[17, 17, 46, 26, v], [20, 20, 40, 20, 255]]],
  ['pasek wewnetrzny', { inset: true, x: 4 }, (v) => [[20, 20, 4, 20, v]]],
  ['podkreslenie przesuniete', { y: 3 }, (v) => [[20, 40, 40, 3, v]]],
  ['pierscien wewnetrzny', { inset: true, spread: 2 }, (v) => [[20, 20, 40, 20, v], [22, 22, 36, 16, 255]]],
];
for (const [name, geometry, paint] of SHAPES) {
  test(`K7 cien, ${name}: >= 3:1 PASS z pasa cienia, ponizej FAIL`, async () => {
    const dark = await only(base('on', { shadow: shadow({ ...geometry, colour: grey(0) }) }), paint(0));
    assert.deepEqual(view(dark), ['PASS', 'state']);
    assert.equal(dark.measured.shadow, 21);
    // 150 na bialym to 2,96:1, 148 to 3,03:1
    const weak = await only(base('on', { shadow: shadow({ ...geometry, colour: grey(150) }) }), paint(150));
    assert.deepEqual(view(weak), ['FAIL', 'state']);
    assert.ok(weak.measured.shadow > 2.9 && weak.measured.shadow < 3, String(weak.measured.shadow));
    const enough = await only(base('on', { shadow: shadow({ ...geometry, colour: grey(148) }) }), paint(148));
    assert.deepEqual(view(enough), ['PASS', 'state']);
  });
}

test('K7 cien zewnetrzny: tlo probkowane poza zasiegiem cienia (wypelnienie nie wygrywa z wlasnym cieniem)', async () => {
  const f = await only(base('on', { shadow: shadow({ spread: 3 }) }), SHAPES[0][2](0));
  assert.equal(f.measured.fill, 1);
  assert.equal(f.measured.outside, 'rgb(255,255,255)');
});

test('K7 cien niemalowany (albo malowany innym kolorem niz w stylu) zostawia FAIL', async () => {
  for (const [, geometry, paint] of SHAPES) {
    const item = () => base('on', { shadow: shadow({ ...geometry, colour: grey(0) }) });
    assert.deepEqual(view(await only(item(), [])), ['FAIL', 'state'], JSON.stringify(geometry));
    assert.deepEqual(view(await only(item(), paint(100))), ['FAIL', 'state'], JSON.stringify(geometry));
  }
});

test('K7 cien polprzezroczysty: porownanie z kolorem po zlozeniu z tlem', async () => {
  // czarny 0.6 na bialym = 102
  const f = await only(base('on', { shadow: shadow({ spread: 3, colour: grey(0, 0.6) }) }), SHAPES[0][2](102));
  assert.deepEqual(view(f), ['PASS', 'state']);
});

test('K7 cien o nieobslugiwanej geometrii to UNVERIFIED shape-unknown, nie PASS ani FAIL', async () => {
  const cases = {
    rozmycie: shadow({ blur: 4 }),
    'dwie warstwy': shadow({ spread: 2 }, { y: 3 }),
    nieczytelny: { scaled: false, layers: null },
    skalowany: { scaled: true, layers: [layer({ spread: 3 })] },
  };
  for (const [name, s] of Object.entries(cases)) {
    // nieczytelny cien nie ma znanego zasiegu: pierscien zostaje przy elemencie, wiec nic tu nie jest namalowane
    const f = await only(base('on', { shadow: s }), s.layers === null ? [] : SHAPES[0][2](0));
    assert.deepEqual(view(f), ['UNVERIFIED', 'shape-unknown'], name);
  }
});

test('K7 warstwy, ktore nic nie maluja, nie licza sie: przezroczyste i zerowe obok jednej malujacej; same - FAIL', async () => {
  const one = shadow({ colour: CLEAR }, { colour: grey(0) }, { spread: 3 });
  assert.deepEqual(view(await only(base('on', { shadow: one }), SHAPES[0][2](0))), ['PASS', 'state']);
  const none = shadow({ colour: CLEAR, spread: 3, blur: 5 }, { colour: grey(0) });
  assert.deepEqual(view(await only(base('on', { shadow: none }), [])), ['FAIL', 'state']);
});

test('K7 PASS z wypelnienia albo obramowania ma pierwszenstwo przed shape-unknown od cienia ozdobnego', async () => {
  const filled = await only(base('on', { shadow: shadow({ y: 1, blur: 3, colour: grey(0, 0.2) }) }), [[20, 20, 40, 20, 0]]);
  assert.deepEqual(view(filled), ['PASS', 'state']);
  const side = { width: 2, style: 'solid' };
  const framed = await only(base('on', { shadow: { scaled: false, layers: null }, borders: { top: side, right: side, bottom: side, left: side } }),
    [[20, 20, 40, 20, 0], [22, 22, 36, 16, 255]]);
  assert.deepEqual(view(framed), ['PASS', 'state']);
});

test('K7 zaokraglony element ze slabym cieniem: prostokatny pas nie dowodzi FAIL (shape-unknown)', async () => {
  const f = await only(base('on', { shadow: shadow({ spread: 3, colour: grey(221) }), borderRadius: 10 }), SHAPES[0][2](221));
  assert.deepEqual(view(f), ['UNVERIFIED', 'shape-unknown']);
});

test('K7 cien komponentu bez stanu (boundary) nie zmienia dotychczasowego pomiaru', async () => {
  const field = base('f', { tag: 'input', type: 'text', role: '', states: noStates(), visibleText: false, shadow: shadow({ spread: 3 }) });
  const f = await only(field, SHAPES[0][2](0));
  assert.deepEqual(view(f), ['PASS', 'boundary']);
  assert.equal(f.measured.fill, 21);
  assert.equal(f.measured.shadow, undefined);
});

// ---------- inset shadow: the neighbour is the strip right beside the stripe ----------

// Element [20, 20, 40, 20], stripe of 4 px on the left: its neighbour is x 24..26.
const stripe = () => base('on', { shadow: shadow({ inset: true, x: 4 }) });
const STRIPE = [20, 20, 4, 20, 0];
const glyphs = [[30, 25, 2, 10, 0], [36, 25, 2, 10, 0], [42, 25, 2, 10, 0]];
const manyGreys = (x, y, rows) => Array.from({ length: rows }, (_, i) => [x, y + i, 2, 1, 100 + 3 * i]);

test('inset: litery w kolorze paska we wnetrzu nie psuja pomiaru (PASS)', async () => {
  const f = await only(stripe(), [STRIPE, ...glyphs]);
  assert.deepEqual(view(f), ['PASS', 'state']);
  assert.equal(f.measured.shadow, 21);
});

test('inset: ciemny blok przylegajacy do paska przy jasnej reszcie wnetrza to nie PASS', async () => {
  const f = await only(stripe(), [STRIPE, [24, 20, 8, 20, 0]]);
  assert.deepEqual(view(f), ['FAIL', 'state']);
  assert.equal(f.measured.shadow, 1);
});

test('inset: pas obok paska bez koloru dominujacego to UNVERIFIED', async () => {
  assert.deepEqual(view(await only(stripe(), [STRIPE, ...manyGreys(24, 20, 20)])), ['UNVERIFIED', 'media-background']);
});

test('inset z kilku bokow: kazdy bok osobno, rozstrzyga najslabszy', async () => {
  // pierscien 2 px: ciemny blok tylko przy prawym boku, pozostale trzy jasne
  const ring = () => base('on', { shadow: shadow({ inset: true, spread: 2 }) });
  const paint = [[20, 20, 40, 20, 0], [22, 22, 36, 16, 255]];
  assert.deepEqual(view(await only(ring(), paint)), ['PASS', 'state']);
  assert.deepEqual(view(await only(ring(), [...paint, [52, 22, 6, 16, 0]])), ['FAIL', 'state']);
  // po jednym boku dla przesuniec w kazda strone
  for (const [geometry, band, beside] of [
    [{ x: -4 }, [56, 20, 4, 20], [54, 20, 2, 20]], [{ y: 4 }, [20, 20, 40, 4], [20, 24, 40, 2]], [{ y: -4 }, [20, 36, 40, 4], [20, 34, 40, 2]],
  ]) {
    const item = () => base('on', { shadow: shadow({ inset: true, ...geometry }) });
    assert.deepEqual(view(await only(item(), [[...band, 0]])), ['PASS', 'state'], JSON.stringify(geometry));
    assert.deepEqual(view(await only(item(), [[...band, 0], [...beside, 0]])), ['FAIL', 'state'], JSON.stringify(geometry));
  }
});

test('inset z kilku bokow: bok ponizej progu to FAIL takze wtedy, gdy inny nie ma dominanty; sam niejasny bok to UNVERIFIED', async () => {
  const ring = () => base('on', { shadow: shadow({ inset: true, spread: 2 }) });
  const paint = [[20, 20, 40, 20, 0], [22, 22, 36, 16, 255]];
  const noisy = manyGreys(56, 22, 16); // prawy pas: 16 roznych szarosci
  assert.deepEqual(view(await only(ring(), [...paint, ...noisy])), ['UNVERIFIED', 'media-background']);
  assert.deepEqual(view(await only(ring(), [...paint, ...noisy, [22, 22, 2, 16, 0]])), ['FAIL', 'state']);
});

// ---------- CORE-2900-UIV-PAINT P1/K1/K2: the same box-shadow on the "off" equivalent ----------

// The element "on" at x = 20 and its equivalent "off" (the same tag, aria-selected="false", the same parent) at x = 100; both
// boxes are 40 x 20. Painters give the shadow of an element at x: the band of the geometry in grey v.
const PAIR = {
  'pierscien zewnetrzny': { layer: { spread: 3 }, paint: (x, v) => [[x - 3, 17, 46, 26, v], [x, 20, 40, 20, 255]] },
  'inset jednostronny': { layer: { inset: true, x: 4 }, paint: (x, v) => [[x, 20, 4, 20, v]] },
  'cien pod spodem': { layer: { y: 3 }, paint: (x, v) => [[x, 40, 40, 3, v]] },
};
const offStates = () => ({ ...noStates(), selected: 'false' });
const offTab = (over = {}) => base('off', { states: offStates(), box: { x: 100, y: 20, width: 40, height: 20 }, ...over });
const grey0 = (layerGeometry, over = {}) => shadow({ ...layerGeometry, colour: grey(0), ...over });
const pairAudit = async (geometry, { on = grey0(geometry.layer), offs = [offTab({ shadow: grey0(geometry.layer) })], paint = [...geometry.paint(20, 0), ...geometry.paint(100, 0)], doc } = {}) => {
  const run = await audit({ items: [base('on', { shadow: on }), ...offs], paint, ...(doc ? { doc } : {}) });
  return run.of('on');
};

for (const [name, geometry] of Object.entries(PAIR)) {
  test(`K1/K2 ${name}: ten sam cien u odpowiednika off to FAIL z offShadow rownym shadow; bez cienia u odpowiednika PASS`, async () => {
    const shared = await pairAudit(geometry);
    assert.deepEqual(view(shared), ['FAIL', 'state']);
    assert.equal(shared.measured.shadow, 21);
    assert.ok(Math.abs(shared.measured.offShadow - shared.measured.shadow) <= 0.001, String(shared.measured.offShadow));
    assert.match(String(shared.note), /off|equivalent|counterpart|sibling/);
    // kontrola dodatnia: cien tylko u elementu "on" odroznia stan
    const distinct = await pairAudit(geometry, { offs: [offTab()], paint: geometry.paint(20, 0) });
    assert.deepEqual(view(distinct), ['PASS', 'state']);
    assert.equal(distinct.measured.shadow, 21);
    assert.equal(Object.hasOwn(distinct.measured, 'offShadow'), false);
  });

  test(`K2 ${name}: odpowiednik z innym kolorem cienia, cieniem niemalowanym albo bez odpowiednika to PASS jak dzis`, async () => {
    const other = { shadow: grey0(geometry.layer, { colour: grey(89) }) };
    assert.deepEqual(view(await pairAudit(geometry, { offs: [offTab(other)], paint: [...geometry.paint(20, 0), ...geometry.paint(100, 89)] })), ['PASS', 'state']);
    const unpainted = await pairAudit(geometry, { paint: geometry.paint(20, 0) });
    assert.deepEqual(view(unpainted), ['PASS', 'state']);
    assert.equal(Object.hasOwn(unpainted.measured, 'offShadow'), false);
    assert.deepEqual(view(await pairAudit(geometry, { offs: [], paint: geometry.paint(20, 0) })), ['PASS', 'state']);
  });

  test(`K2 ${name}: odpowiednik to ten sam wybor co dla offFill: ukryty, inny rodzic, inny tag albo stan "on" nie liczy sie`, async () => {
    const same = () => ({ shadow: grey0(geometry.layer) });
    const notEquivalent = {
      'ukryty': offTab({ ...same(), hidden: true }),
      'przezroczysty': offTab({ ...same(), opacity: 0 }),
      'inny rodzic': offTab({ ...same(), parent: 'p1' }),
      'inny tag': offTab({ ...same(), tag: 'button' }),
      'tez "on"': offTab({ ...same(), states: { ...noStates(), selected: 'true' } }),
    };
    for (const [label, off] of Object.entries(notEquivalent)) {
      assert.deepEqual(view(await pairAudit(geometry, { offs: [off] })), ['PASS', 'state'], label);
    }
    // the first equivalent decides (as for offFill): one without the shadow comes first
    const second = offTab({ id: 'off2', ...same(), box: { x: 160, y: 20, width: 40, height: 20 } });
    const wide = { width: 240, height: 80 };
    const found = await pairAudit(geometry, { offs: [offTab(), second], paint: [...geometry.paint(20, 0), ...geometry.paint(160, 0)], doc: wide });
    assert.deepEqual(view(found), ['PASS', 'state'], 'the first equivalent has no shadow');
  });

  test(`K2 ${name}: pas odpowiednika poza strona to UNVERIFIED media-background, nie PASS`, async () => {
    // the equivalent at x = 198: part of its band leaves the 200 px page
    const at = (x) => offTab({ shadow: grey0(geometry.layer), box: { x, y: 20, width: 40, height: 20 } });
    const f = await pairAudit(geometry, { offs: [at(198)], paint: [...geometry.paint(20, 0), ...geometry.paint(198, 0)] });
    assert.deepEqual(view(f), ['UNVERIFIED', 'media-background']);
  });
}

// M1: the band of the shadow of the equivalent is read where the OWN shadow would be on its box: the same colour in another
// geometry is not painted there, so it is not "the same shadow".
const frame1 = (x) => [[x, 20, 40, 1, 0], [x, 39, 40, 1, 0], [x, 20, 1, 20, 0], [x + 39, 20, 1, 20, 0]];
test('M1 ten sam kolor cienia, inna geometria odpowiednika (3 px a 1 px, pierscien a inset 1 px): PASS bez offShadow; ta sama geometria: FAIL', async () => {
  const cases = {
    'inset od dolu 3 px a 1 px': {
      on: grey0({ inset: true, y: -3 }), off: grey0({ inset: true, y: -1 }),
      paintOn: [[20, 37, 40, 3, 0]], paintOff: [[100, 39, 40, 1, 0]], paintSame: [[100, 37, 40, 3, 0]], same: { inset: true, y: -3 },
    },
    'pierscien zewnetrzny a inset 1 px': {
      on: grey0({ spread: 3 }), off: grey0({ inset: true, spread: 1 }),
      paintOn: PAIR['pierscien zewnetrzny'].paint(20, 0), paintOff: frame1(100), paintSame: PAIR['pierscien zewnetrzny'].paint(100, 0), same: { spread: 3 },
    },
  };
  for (const [name, c] of Object.entries(cases)) {
    const other = await pairAudit(PAIR['pierscien zewnetrzny'], { on: c.on, offs: [offTab({ shadow: c.off })], paint: [...c.paintOn, ...c.paintOff] });
    assert.deepEqual(view(other), ['PASS', 'state'], name);
    assert.equal(Object.hasOwn(other.measured, 'offShadow'), false, name);
    // positive control: the equivalent with the same geometry painted the same way
    const same = await pairAudit(PAIR['pierscien zewnetrzny'], { on: c.on, offs: [offTab({ shadow: grey0(c.same) })], paint: [...c.paintOn, ...c.paintSame] });
    assert.deepEqual(view(same), ['FAIL', 'state'], `${name}: the same geometry`);
    assert.ok(Math.abs(same.measured.offShadow - same.measured.shadow) <= 0.001, name);
  }
});

// ---------- the marker on the direct parent (ul > li > a) ----------

const holderOf = (key, x, over = {}) => ({ key, grand: 'ul', tag: 'li', box: { x, y: 16, width: 52, height: 28 }, borders: Object.fromEntries(['top', 'right', 'bottom', 'left'].map((s) => [s, { width: 0, style: 'none', colour: grey(0) }])), background: CLEAR, image: false, shadow: null, ...over });
const link = (id, current, x, holder) => base(id, { tag: 'a', role: '', states: { ...noStates(), current: current ? 'page' : null }, box: { x, y: 20, width: 40, height: 20 }, holder });
// li at x 14 and 94; the link inside at x 20 and 100.
const pair = (on = {}, off = {}) => [link('on', true, 20, holderOf('li1', 14, on)), link('off', false, 100, holderOf('li2', 94, off))];
const side = (colour, width = 3) => ({ width, style: 'solid', colour });
const sides = (over) => ({ ...holderOf('x', 0).borders, ...over });
const MARKERS = {
  tlo: { over: (v) => ({ background: grey(v) }), paint: (v) => [[14, 16, 52, 28, v]] },
  obramowanie: { over: (v) => ({ borders: sides({ bottom: side(grey(v)) }) }), paint: (v) => [[14, 41, 52, 3, v]] },
  'cien wewnetrzny': { over: (v) => ({ shadow: shadow({ inset: true, x: 4, colour: grey(v) }) }), paint: (v) => [[14, 16, 4, 28, v]] },
  'cien zewnetrzny': { over: (v) => ({ shadow: shadow({ spread: 3, colour: grey(v) }) }), paint: (v) => [[11, 13, 58, 34, v], [14, 16, 52, 28, 255]] },
};

// UIV-PAINT M2: the equivalent is also found in a list `ul > li > a` with `aria-current`, where the element and its equivalent have
// different parents (`li`) under the same list. The links are at x = 20 and 100, their `li` at 14 and 94.
const NAV_STATES = { on: { ...noStates(), current: 'page' }, off: noStates() };
const navItem = (id, x, key, over = {}) => base(id, {
  tag: 'a', role: '', states: NAV_STATES[id], parent: key, box: { x, y: 20, width: 40, height: 20 }, holder: holderOf(key, x - 6), ...over,
});
const navAudit = async (geometry, { on = {}, off = {}, shadowOff = grey0(geometry.layer), paint = [...geometry.paint(20, 0), ...geometry.paint(100, 0)] } = {}) => {
  const items = [navItem('on', 20, 'li1', { shadow: grey0(geometry.layer), ...on }), navItem('off', 100, 'li2', { shadow: shadowOff, ...off })];
  return (await audit({ items, paint })).of('on');
};

for (const [name, geometry] of Object.entries(PAIR)) {
  test(`M2 ${name}: ten sam cien u odpowiednika w innym li tej samej listy (aria-current) to FAIL z offShadow; bez cienia u odpowiednika PASS`, async () => {
    const shared = await navAudit(geometry);
    assert.deepEqual(view(shared), ['FAIL', 'state']);
    assert.equal(shared.measured.shadow, 21);
    assert.ok(Math.abs(shared.measured.offShadow - shared.measured.shadow) <= 0.001, String(shared.measured.offShadow));
    // positive control: an equivalent without the shadow leaves the shadow telling the state
    const distinct = await navAudit(geometry, { shadowOff: null, paint: geometry.paint(20, 0) });
    assert.deepEqual(view(distinct), ['PASS', 'state']);
    assert.equal(Object.hasOwn(distinct.measured, 'offShadow'), false);
  });

  test(`M2 ${name}: poza ul > li > a z aria-current odpowiednik z innego rodzica nadal nie jest znajdowany`, async () => {
    const cases = {
      'inna lista (inny dziadek)': { off: { holder: { ...holderOf('li2', 94), grand: 'other' } } },
      'rodzic nie jest li': { off: { holder: { ...holderOf('li2', 94), tag: 'div' } } },
      'odpowiednik ukryty': { off: { hidden: true } },
      'odpowiednik tez aktualny': { off: { states: NAV_STATES.on } },
      'inny tag': { off: { tag: 'button' } },
      'oba to button, nie a': { on: { tag: 'button' }, off: { tag: 'button' } },
      'stan inny niz aria-current': { on: { states: { ...noStates(), selected: 'true' } }, off: { states: { ...noStates(), selected: 'false' } } },
    };
    for (const [label, over] of Object.entries(cases)) assert.deepEqual(view(await navAudit(geometry, over)), ['PASS', 'state'], label);
  });
}

for (const [name, m] of Object.entries(MARKERS)) {
  test(`K7 znacznik na rodzicu, ${name}: >= 3:1 to UNVERIFIED state-indicator-elsewhere; slaby i niemalowany to FAIL`, async () => {
    const strong = await audit({ items: pair(m.over(0)), paint: m.paint(0) });
    assert.deepEqual(view(strong.of('on')), ['UNVERIFIED', 'state-indicator-elsewhere']);
    assert.equal(strong.report.exit, 3);
    const weak = await audit({ items: pair(m.over(150)), paint: m.paint(150) });
    assert.deepEqual(view(weak.of('on')), ['FAIL', 'state']);
    assert.equal(weak.report.exit, 1);
    const unpainted = await audit({ items: pair(m.over(0)), paint: [] });
    assert.deepEqual(view(unpainted.of('on')), ['FAIL', 'state']);
  });

  test(`K7 znacznik na rodzicu, ${name}: taki sam na rodzicu w stanie wylaczonym niczego nie wyroznia (FAIL)`, async () => {
    const shifted = m.paint(0).map(([x, y, w, h, v]) => [x + 80, y, w, h, v]);
    const run = await audit({ items: pair(m.over(0), m.over(0)), paint: [...m.paint(0), ...shifted] });
    assert.deepEqual(view(run.of('on')), ['FAIL', 'state']);
  });
}

test('K7 rodzic wylaczony z taka sama deklaracja niczego nie wyroznia, takze gdy jego farby nie widac na zrzucie', async () => {
  for (const [name, m] of Object.entries(MARKERS)) {
    const run = await audit({ items: pair(m.over(0), m.over(0)), paint: m.paint(0) });
    assert.deepEqual(view(run.of('on')), ['FAIL', 'state'], name);
  }
});

// li [14, 16, 52, 28] with a stripe of 4 px: its neighbour is x 18..20, the text of the link starts at 20.
test('inset na rodzicu: litery linku obok nie psuja znacznika; blok przy pasku to FAIL; pas bez dominanty to UNVERIFIED', async () => {
  const m = MARKERS['cien wewnetrzny'];
  const run = async (extra, v = 0) => view((await audit({ items: pair(m.over(v)), paint: [...m.paint(v), ...extra] })).of('on'));
  assert.deepEqual(await run([[22, 24, 2, 10, 0], [28, 24, 2, 10, 0], [34, 24, 2, 10, 0]]), ['UNVERIFIED', 'state-indicator-elsewhere']);
  assert.deepEqual(await run([[18, 16, 6, 28, 0]]), ['FAIL', 'state']);
  assert.deepEqual(await run(manyGreys(18, 16, 28)), ['UNVERIFIED', 'media-background']);
  // znacznik niemalowany albo slaby wobec rodzica wylaczonego: pas bez dominanty niczego nie zmienia, FAIL zostaje
  assert.deepEqual(view((await audit({ items: pair(m.over(0)), paint: manyGreys(18, 16, 28) })).of('on')), ['FAIL', 'state']);
  const alike = await audit({ items: pair(m.over(0)), paint: [...m.paint(0), ...manyGreys(18, 16, 28), [94, 16, 4, 28, 0]] });
  assert.deepEqual(view(alike.of('on')), ['FAIL', 'state']);
});

test('K7 brak znacznika: FAIL zostaje', async () => {
  assert.deepEqual(view((await audit({ items: pair() })).of('on')), ['FAIL', 'state']);
});

test('K7 wspolny rodzic odpowiednikow (div > a): jego malowanie niczego nie wyroznia, FAIL', async () => {
  const shared = holderOf('li1', 14, MARKERS.tlo.over(0));
  const wide = { ...shared, box: { x: 14, y: 16, width: 132, height: 28 } };
  const items = [link('on', true, 20, wide), link('off', false, 100, wide)];
  assert.deepEqual(view((await audit({ items, paint: [[14, 16, 132, 28, 0]] })).of('on')), ['FAIL', 'state']);
  // jeden odpowiednik pod tym samym rodzicem wystarcza, nawet gdy inny jest pod rodzenstwem
  const mixed = [...pair(MARKERS.tlo.over(0)), link('near', false, 150, holderOf('li1', 14, MARKERS.tlo.over(0)))];
  assert.deepEqual(view((await audit({ items: mixed, paint: MARKERS.tlo.paint(0) })).of('on')), ['FAIL', 'state']);
  // takze ukryty odpowiednik pod tym samym rodzicem
  const hidden = [...pair(MARKERS.tlo.over(0)), { ...mixed[2], hidden: true }];
  assert.deepEqual(view((await audit({ items: hidden, paint: MARKERS.tlo.paint(0) })).of('on')), ['FAIL', 'state']);
});

test('K7 bez odpowiednika w stanie wylaczonym pod rodzenstwem rodzica: FAIL', async () => {
  const paint = MARKERS.tlo.paint(0);
  const [on, off] = pair(MARKERS.tlo.over(0));
  const cases = {
    'sam element': [on],
    'inny znacznik elementu': [on, { ...off, tag: 'button' }],
    'inny znacznik rodzica': [on, { ...off, holder: { ...off.holder, tag: 'div' } }],
    'inny dziadek': [on, { ...off, holder: { ...off.holder, grand: 'other' } }],
    'odpowiednik tez wlaczony': [on, { ...off, states: { ...noStates(), current: 'page' } }],
    'odpowiednik ukryty': [on, { ...off, hidden: true }],
  };
  for (const [name, items] of Object.entries(cases)) {
    assert.deepEqual(view((await audit({ items, paint })).of('on')), ['FAIL', 'state'], name);
  }
});

test('K7 znacznik musi sie roznic od tego, co widac u rodzica wylaczonego, i od otoczenia', async () => {
  // rodzic wylaczony deklaruje przezroczyste tlo, ale w tym miejscu widac to samo (np. pas pod lista)
  const same = await audit({ items: pair(MARKERS.tlo.over(0)), paint: [...MARKERS.tlo.paint(0), [94, 16, 52, 28, 0]] });
  assert.deepEqual(view(same.of('on')), ['FAIL', 'state']);
  // rozni sie od wylaczonego, ale zlewa z otoczeniem rodzica
  const blends = await audit({ items: pair(MARKERS.tlo.over(0)), paint: [[0, 0, 80, 80, 0], ...MARKERS.tlo.paint(0)] });
  assert.deepEqual(view(blends.of('on')), ['FAIL', 'state']);
});

test('K7 tlo-obraz rodzica i cien rodzica o nieobslugiwanej geometrii nie sa dowodem: FAIL', async () => {
  const image = await audit({ items: pair({ background: grey(0), image: true }), paint: MARKERS.tlo.paint(0) });
  assert.deepEqual(view(image.of('on')), ['FAIL', 'state']);
  const blurred = await audit({ items: pair({ shadow: shadow({ inset: true, x: 4, blur: 2 }) }), paint: MARKERS['cien wewnetrzny'].paint(0) });
  assert.deepEqual(view(blurred.of('on')), ['FAIL', 'state']);
});

test('K7 wlasny PASS elementu ma pierwszenstwo przed znacznikiem na rodzicu', async () => {
  const [on, off] = pair(MARKERS.tlo.over(0));
  const run = await audit({ items: [on, off], paint: [...MARKERS.tlo.paint(0), [20, 20, 40, 20, 255]] });
  assert.deepEqual(view(run.of('on')), ['PASS', 'state']);
});

test('K7 znacznik na rodzicu dla aria-selected i aria-pressed; aria-expanded="false" nie ma odpowiednika', async () => {
  for (const [key, on, off] of [['selected', 'true', 'false'], ['pressed', 'mixed', 'false'], ['expanded', 'true', 'false']]) {
    const [a, b] = pair(MARKERS.tlo.over(0));
    const items = [{ ...a, states: { ...noStates(), [key]: on } }, { ...b, states: { ...noStates(), [key]: off } }];
    assert.deepEqual(view((await audit({ items, paint: MARKERS.tlo.paint(0) })).of('on')), ['UNVERIFIED', 'state-indicator-elsewhere'], key);
  }
  const [a, b] = pair(MARKERS.tlo.over(0));
  const items = [{ ...a, states: { ...noStates(), expanded: 'false' } }, { ...b, states: { ...noStates(), expanded: 'false' } }];
  const run = await audit({ items, paint: MARKERS.tlo.paint(0) });
  assert.deepEqual(view(run.of('on')), ['FAIL', 'state']);
});

test('K7 element z fokusem i znacznikiem na rodzicu: shape-unknown z powodu fokusu', async () => {
  const [on, off] = pair(MARKERS.tlo.over(0));
  const f = (await audit({ items: [{ ...on, focused: true }, off], paint: MARKERS.tlo.paint(0) })).of('on');
  assert.deepEqual(view(f), ['UNVERIFIED', 'shape-unknown']);
  assert.match(f.note, /focus/);
});

test('K7 state-indicator-elsewhere jest przyczyna potwierdzalna', async () => {
  assert.ok(CONFIRMABLE_REASONS.includes('state-indicator-elsewhere'));
  assert.ok(!LIMIT_REASONS.includes('state-indicator-elsewhere'));
  const confirmation = { rule: 'non-text-contrast', page: 'p', selector: '#on', result: 'PASS', checkedBy: 'AB', reason: 'the list item is highlighted', expires: '2027-06-30' };
  const run = await audit({ items: pair(MARKERS.tlo.over(0)), paint: MARKERS.tlo.paint(0), confirmations: [confirmation] });
  assert.equal(run.of('on').verdict, 'CONFIRMED');
});

test('K7 rekord bez pola shadow albo holder, albo z blednym, to no-samples, nigdy PASS', async () => {
  const bad = {
    'brak shadow': (c) => { delete c.shadow; },
    'brak holder': (c) => { delete c.holder; },
    'shadow napis': (c) => { c.shadow = 'none'; },
    'warstwa bez koloru': (c) => { c.shadow = { scaled: false, layers: [{ inset: false, x: 0, y: 0, blur: 0, spread: 3 }] }; },
    'holder bez box': (c) => { c.holder = { ...holderOf('li1', 14), box: null }; },
  };
  for (const [name, spoil] of Object.entries(bad)) {
    const item = base('on');
    spoil(item);
    const f = await only(item, [[20, 20, 40, 20, 0]]);
    assert.deepEqual(view(f), ['UNVERIFIED', 'no-samples'], name);
  }
});

// ---------- page operation: what is read about shadows and the parent ----------

const BASE_STYLE = {
  display: 'block', visibility: 'visible', opacity: '1', filter: 'none', mixBlendMode: 'normal', backgroundImage: 'none', boxShadow: 'none', transform: 'none', zoom: '1',
  backgroundColor: 'rgba(0, 0, 0, 0)', color: 'rgb(0, 0, 0)', overflowX: 'visible', overflowY: 'visible', clip: 'auto', clipPath: 'none', position: 'static',
  ...Object.fromEntries(['Top', 'Right', 'Bottom', 'Left'].flatMap((s) => [[`border${s}Width`, '0px'], [`border${s}Style`, 'none'], [`border${s}Color`, 'rgb(0, 0, 0)']])),
};
function h(tag, { attrs = {}, style = {}, rect = [10, 10, 40, 20] } = {}, ...children) {
  const el = {
    nodeType: 1, tagName: tag.toUpperCase(), attrs, style_: { ...BASE_STYLE, ...style }, childNodes: children, parentElement: null, shadowRoot: null, id: attrs.id || '',
    getAttribute(n) { return Object.hasOwn(this.attrs, n) ? this.attrs[n] : null; },
    hasAttribute(n) { return Object.hasOwn(this.attrs, n); },
    matches: () => false, closest: () => null,
    contains(o) { for (let n = o; n; n = n.parentElement) if (n === this) return true; return false; },
    getBoundingClientRect() { const [x, y, w, hh] = rect; return { left: x, top: y, width: w, height: hh, right: x + w, bottom: y + hh }; },
    getClientRects() { return [this.getBoundingClientRect()]; },
    getRootNode() { return this.doc; },
    get children() { return this.childNodes.filter((c) => c.nodeType === 1); },
    get previousElementSibling() { const s = this.parentElement ? this.parentElement.children : []; return s[s.indexOf(this) - 1] || null; },
    get nextElementSibling() { const s = this.parentElement ? this.parentElement.children : []; return s[s.indexOf(this) + 1] || null; },
  };
  for (const c of children) c.parentElement = el;
  return el;
}
async function collect(...children) {
  const body = h('body', { rect: [0, 0, 400, 300] }, ...children);
  const all = [];
  const walk = (e) => { all.push(e); e.children.forEach(walk); };
  walk(body);
  let fill = '#000000';
  const canvas = { getContext: () => ({
    get fillStyle() { return fill; },
    set fillStyle(v) {
      if (/^#[0-9a-f]{6}$/i.test(v)) { fill = v; return; }
      const m = /^rgba?\((\d+), (\d+), (\d+)(?:, ([0-9.]+))?\)$/.exec(v);
      if (!m) return;
      fill = m[4] !== undefined && Number(m[4]) < 1 ? `rgba(${m[1]}, ${m[2]}, ${m[3]}, ${m[4]})` : `#${[m[1], m[2], m[3]].map((n) => Number(n).toString(16).padStart(2, '0')).join('')}`;
    },
  }) };
  const document = {
    body, documentElement: { scrollWidth: 400, scrollHeight: 300 }, activeElement: body,
    querySelectorAll: (sel) => (sel === '[id]' ? all.filter((e) => e.id) : all),
    createElement: (tag) => (tag === 'canvas' ? canvas : { style: {}, parentNode: null, attachShadow: () => ({ appendChild() {} }) }),
    createRange: () => ({ selectNodeContents() {}, getClientRects: () => [] }),
    elementFromPoint: () => null, elementsFromPoint: () => [],
  };
  body.appendChild = () => {};
  Object.assign(body, { scrollWidth: 400, scrollHeight: 300 });
  for (const e of all) { e.doc = document; e.ownerDocument = { defaultView: null }; }
  const sandbox = { document, scrollX: 0, scrollY: 0, innerWidth: 400, innerHeight: 300, scrollTo() {}, getComputedStyle: (e, p) => (p ? { ...BASE_STYLE, content: 'none' } : e.style_) };
  const fn = vm.runInNewContext(`(${PAGE_SCRIPT})`, sandbox);
  return JSON.parse(JSON.stringify(await fn({ op: 'nonText', limit: 100 }))).items;
}
const current = (id, style = {}) => h('a', { attrs: { id, href: '#', 'aria-current': 'page' }, style });
const shadowOf = async (style) => (await collect(current('a', style)))[0].shadow;

test('operacja: box-shadow jako warstwy z kolorem; przecinki w kolorze nie dziela warstw', async () => {
  assert.equal(await shadowOf({}), null);
  assert.deepEqual(await shadowOf({ boxShadow: 'rgb(0, 0, 255) 3px 0px 0px 0px inset' }), { scaled: false, layers: [{ inset: true, x: 3, y: 0, blur: 0, spread: 0, colour: { r: 0, g: 0, b: 255, a: 1 } }] });
  assert.deepEqual(await shadowOf({ boxShadow: 'rgba(0, 0, 0, 0) 0px 0px 0px 0px, rgb(1, 2, 3) -1.5px 2px 4px -2px' }), { scaled: false, layers: [
    { inset: false, x: 0, y: 0, blur: 0, spread: 0, colour: { r: 0, g: 0, b: 0, a: 0 } },
    { inset: false, x: -1.5, y: 2, blur: 4, spread: -2, colour: { r: 1, g: 2, b: 3, a: 1 } },
  ] });
});

test('operacja: nieczytelny cien to layers null; skala na elemencie lub przodku to scaled', async () => {
  for (const boxShadow of ['dziwnycolor 1px 1px 0px 0px', 'rgb(0, 0, 0) 1em 0px', 'rgb(0, 0, 0)', Array(12).fill('rgb(0, 0, 0) 1px 1px 0px 0px').join(', ')]) {
    assert.deepEqual(await shadowOf({ boxShadow }), { scaled: false, layers: null }, boxShadow);
  }
  const boxShadow = 'rgb(0, 0, 0) 0px 0px 0px 3px';
  for (const style of [{ transform: 'matrix(2, 0, 0, 2, 0, 0)' }, { transform: 'matrix(-1, 0, 0, 1, 0, 0)' }, { zoom: '1.5' }, { scale: '2' }]) {
    assert.equal((await shadowOf({ boxShadow, ...style })).scaled, true, JSON.stringify(style));
    assert.equal((await collect(h('div', { style }, current('a', { boxShadow })))).find((i) => i.id === 'a').shadow.scaled, true, JSON.stringify(style));
  }
  assert.equal((await shadowOf({ boxShadow, transform: 'matrix(1, 0, 0, 1, 10, 5)' })).scaled, false);
});

test('operacja: holder to bezposredni rodzic z pudelkiem, obramowaniem, tlem, cieniem i kluczem dziadka', async () => {
  const li = (id, style = {}) => h('li', { style, rect: [6, 8, 48, 24] }, current(id));
  const items = await collect(h('ul', {}, li('a', { backgroundColor: 'rgb(51, 51, 51)', borderBottomWidth: '3px', borderBottomStyle: 'solid', borderBottomColor: 'rgb(1, 1, 1)', boxShadow: 'rgb(0, 0, 0) 0px 0px 0px 1px' }), li('b', { backgroundImage: 'linear-gradient(red, blue)' })));
  const [a, b] = ['a', 'b'].map((id) => items.find((i) => i.id === id).holder);
  assert.equal(a.tag, 'li');
  assert.deepEqual(a.box, { x: 6, y: 8, width: 48, height: 24 });
  assert.deepEqual(a.borders.bottom, { width: 3, style: 'solid', colour: { r: 1, g: 1, b: 1, a: 1 } });
  assert.deepEqual(a.background, { r: 51, g: 51, b: 51, a: 1 });
  assert.deepEqual([a.image, b.image], [false, true]);
  assert.equal(a.shadow.layers[0].spread, 1);
  assert.equal(b.shadow, null);
  assert.notEqual(a.key, b.key);
  assert.equal(a.grand, b.grand);
  assert.notEqual(a.grand, '');
  assert.equal(items.find((i) => i.id === 'a').parent, a.key);
});
