// Browser adapter of the accessibility audit. Three parts: (1) the fixed page script (page.evaluate, data only as arguments),
// (2) pure helpers that turn raw page data into contrast samples, targets, Tab steps and findings, (3) the Playwright
// orchestration of one page. The page script is a function WITHOUT closures: Playwright sends its source text to the page.
import nodeFs from 'node:fs';
import { fileURLToPath, pathToFileURL } from 'node:url';
import { assertRealInside, checkOrigin } from './policy.mjs';
import { decodePng, ImageLimitError, makePixelmatchFlagger } from './runtime.mjs';
import { LIMITS, capSelector, cleanText, reportSelector } from './a11y-schema.mjs';
import { measureSample } from './a11y-contrast.mjs';
import { evaluateTargets } from './a11y-target.mjs';
import { boxShadowShape, classifyCandidate, componentRegions, nonTextFindings, parentMarkers, regionPoints, shadowRegions, truncatedFinding, visibleBorderWidths } from './a11y-nontext.mjs';
import { classifyFocusRules, classifyKeyboard, classifyMouse, focusGeometry, focusRuleModes } from './a11y-focus.mjs';
import { focusMetrics } from './a11y-focus-contrast.mjs';
import { analyzeTab, sequenceEnd } from './a11y-tab.mjs';
import { runLoginSteps } from './a11y-login.mjs';
import { needsNewTab, takeSnapshot } from './login-storage.mjs';

export class A11yPageError extends Error {
  constructor(message) {
    super(message);
    this.name = 'A11yPageError';
  }
}

export const NAV_TIMEOUT_MS = 60000;
export const ACTION_TIMEOUT_MS = 10000;
const RECHECK_TIMEOUT_MS = 2000;
const SHOT_TIMEOUT_MS = 60000;
export const MAX_POINTS_PER_ELEMENT = 2000;
export const FOCUS_PAD_PX = 8;
export const CHUNK_PX = 4000;
export const SINGLE_SHOT_MAX_PX = 16000;
export const MAX_PAGE_PX = 64000;
export const MAX_PAGE_PIXELS = 40000000;
export const MAX_PAGE_WIDTH_PX = 4000;
export const PIXEL_THRESHOLD = 0.1;

// The text is hidden for the contrast screenshot by a constructed style sheet (adoptedStyleSheets of the document, open
// shadow roots and same-origin frames): a page CSP blocks the screenshot `style` option, not this. Glyphs are hidden by
// the text fill, not by `color`: backgrounds, borders and graphics built on currentColor are what is behind the text and
// stay. `color` is set only where the fill does not reach: list markers, `select` (its arrow is drawn in `color` inside
// the sampled content box) and MathML (stretched brackets, radicals and fraction bars are painted in `color`).
// Transitions are off, or a colour transition of the page would keep the text
// visible. The last rule marks the pseudo-elements whose computed style the check reads. Each marker selector has a rule
// of its own: a selector the browser rejects drops the whole rule.
const PAINTED = '*, *::before, *::after, ::first-letter, ::first-line, ::marker, ::placeholder, ::file-selector-button';
export const HIDE_TEXT_CSS = `${PAINTED} { -webkit-text-fill-color: transparent !important; -webkit-text-stroke: 0 !important; text-shadow: none !important; text-decoration-color: transparent !important; text-emphasis-color: transparent !important; caret-color: transparent !important; transition: none !important } ::marker { color: transparent !important } ::before::marker, ::after::marker { color: transparent !important } select { color: transparent !important } math, math * { color: transparent !important } ::first-letter, ::first-line, ::placeholder { --uv-a11y-hide: 1 }`;
// What the sheet holds while it is taken away: without it the page's own transitions would start from transparent text.
export const HOLD_TRANSITIONS_CSS = `${PAINTED} { transition: none !important }`;

// ---------------------------------------------------------------------------------------------------------------
// Part 1: the page script. Operations (args.op): validate, settle, recheck, collect, nonText, resetFocus,
// active, tabChanged, blur, refocus, reveal, hideText, textHidden, showText. Everything that leaves the page is data (numbers, short strings); DOM nodes never do.
// ---------------------------------------------------------------------------------------------------------------
// The two waits (`visible`, `assertOk`) have a script of their own and it must stay synchronous: `waitForFunction` polls it,
// and a returned promise is truthy, so the wait would end at once whatever the page shows.
export function waitScript(args) {
  let list;
  try { list = Array.from(document.querySelectorAll(args.selector)); } catch { return false; }
  if (args.op === 'assertOk') {
    if (typeof args.text !== 'string') return list.length > 0;
    return list.some((e) => (e.textContent || '').includes(args.text));
  }
  const el = list[0];
  if (!el) return false;
  const r = el.getBoundingClientRect();
  return r.width > 0 && r.height > 0 && getComputedStyle(el).visibility === 'visible';
}

export async function pageScript(args) {
  const STORE = Symbol.for('ui-verify-a11y-store');
  const store = globalThis[STORE] || (globalThis[STORE] = { ids: new WeakMap(), count: 0, last: null });
  const q2 = (n) => Math.round(n * 100) / 100;
  const num = (v, d) => { const n = parseFloat(v); return Number.isFinite(n) ? n : d; };
  const cut = (v, n) => String(v === undefined || v === null ? '' : v).slice(0, n);
  const scrollNow = () => [globalThis.scrollX, globalThis.scrollY];
  const jump = (x, y) => globalThis.scrollTo({ left: x, top: y, behavior: 'instant' });
  const upper = (el) => el.tagName.toUpperCase();
  const keyOf = (el) => {
    let k = store.ids.get(el);
    if (!k) { store.count += 1; k = `k${store.count}`; store.ids.set(el, k); }
    return k;
  };
  const trySelector = (sel) => {
    try { return { list: Array.from(document.querySelectorAll(sel)) }; } catch { return null; }
  };

  // Flat-tree parent: the parent element, or the host of a shadow root, or the frame element of a frame document.
  const up = (n) => {
    if (n.parentElement) return n.parentElement;
    const root = n.getRootNode ? n.getRootNode() : null;
    if (root && root.host) return root.host;
    try { return n.ownerDocument.defaultView.frameElement || null; } catch { return null; }
  };
  // Parent in the flat tree (what is rendered): a slotted node sits in its slot. up() stays as it is for the other checks.
  const flatUp = (n) => n.assignedSlot || up(n);
  // A page can show the content of a closed <details> through ::details-content. Whether the browser reads the style of
  // that pseudo-element (and not nothing, or the style of the element) is asked once, on a closed <details> in a closed
  // shadow root: page style sheets do not reach it, so a browser that reads it answers `hidden`.
  const readsDetailsContent = () => {
    if (store.readsDetailsContent !== undefined) return store.readsDetailsContent;
    let reads = false;
    let host = null;
    try {
      host = document.createElement('div');
      host.style.cssText = 'all:initial;position:absolute;left:-99999px;top:0;visibility:hidden';
      const root = host.attachShadow({ mode: 'closed' });
      const probe = document.createElement('details');
      root.appendChild(probe);
      document.body.appendChild(host);
      reads = getComputedStyle(probe, '::details-content').contentVisibility === 'hidden';
    } catch { reads = false; }
    if (host && host.parentNode) host.parentNode.removeChild(host);
    store.readsDetailsContent = reads;
    return reads;
  };
  // Is the content of this closed <details> really not drawn? Not confirmed means no.
  const hidesContent = (details) => {
    let known = false;
    try { known = CSS.supports('selector(::details-content)'); } catch { known = false; }
    if (!known) return true; // no page style can show it
    if (readsDetailsContent()) {
      const s = getComputedStyle(details, '::details-content');
      return s.contentVisibility === 'hidden' || s.display === 'none';
    }
    // the style can not be read: ask the rendering of the elements in the content
    const first = Array.from(details.children).find((c) => upper(c) === 'SUMMARY');
    const boxed = Array.from(details.children).filter((c) => c !== first && !['contents', 'none'].includes(getComputedStyle(c).display));
    return boxed.length > 0 && boxed.every((c) => typeof c.checkVisibility === 'function' && !c.checkVisibility());
  };
  // What a closed <details> hides: everything below it in the flat tree (any ancestor, through shadow roots and slots)
  // except its first <summary> child and what is in it. Such content can still have rectangles.
  const inClosedDetails = (node) => {
    for (let n = node, p = flatUp(node), i = 0; p && i < 500; n = p, p = flatUp(p), i++) {
      if (p.nodeType === 1 && upper(p) === 'DETAILS' && !p.hasAttribute('open') && n !== Array.from(p.children).find((c) => upper(c) === 'SUMMARY') && hidesContent(p)) return true;
    }
    return false;
  };
  const isRelated = (hit, el) => {
    if (el.contains(hit)) return true;
    for (let n = el, i = 0; n && i < 200; n = up(n), i++) if (n === hit) return true;
    return false;
  };
  // Open shadow roots (depth up to 10, no loops) and a count of custom elements that may hide a closed shadow root.
  const rootsInfo = { roots: null, closedGuess: 0 };
  const deepRoots = () => {
    if (rootsInfo.roots) return rootsInfo.roots;
    const roots = [document];
    const depth = new Map([[document, 0]]);
    for (let i = 0; i < roots.length && roots.length < 2000; i++) {
      for (const e of roots[i].querySelectorAll('*')) {
        if (e.shadowRoot) {
          if (!depth.has(e.shadowRoot) && depth.get(roots[i]) < 10) { depth.set(e.shadowRoot, depth.get(roots[i]) + 1); roots.push(e.shadowRoot); }
        } else if (e.tagName.includes('-') && e.childNodes.length === 0) rootsInfo.closedGuess += 1;
      }
    }
    rootsInfo.roots = roots;
    return roots;
  };
  // Infinite animations (the end time is Infinity; an animation driven by scrolling has another kind of time) have no state that a screenshot and a later read could share: the screenshot
  // cancels them and plays them again from the start. They are cancelled from the collection to the last re-check (open shadow roots
  // included, frames not) and restored after it: those that ran run again, those that the page had paused are paused at their time.
  const holdAnimations = () => {
    if (store.held) return store.held.length;
    const found = new Set();
    for (const root of deepRoots()) {
      try { for (const a of root.getAnimations()) found.add(a); } catch { /* unreadable root */ }
    }
    const held = [];
    for (const a of found) {
      try {
        if (!a.effect || a.effect.getComputedTiming().endTime !== Infinity) continue;
        const running = a.playState === 'running';
        held.push({ a, running, time: running ? null : a.currentTime });
        a.cancel();
      } catch { /* left as it is */ }
    }
    store.held = held;
    return held.length;
  };
  const releaseAnimations = () => {
    let back = 0;
    for (const h of store.held || []) {
      try {
        if (h.running) h.a.play();
        else { h.a.pause(); h.a.currentTime = h.time; }
        back += 1;
      } catch { /* gone with its element */ }
    }
    store.held = null;
    return back;
  };
  const documentSize = () => {
    const el = document.documentElement;
    const body = document.body;
    return { width: Math.max(el.scrollWidth, body ? body.scrollWidth : 0, globalThis.innerWidth), height: Math.max(el.scrollHeight, body ? body.scrollHeight : 0, globalThis.innerHeight) };
  };
  const deepAll = (sel) => deepRoots().flatMap((r) => Array.from(r.querySelectorAll(sel)));
  // Rectangle of an element in the viewport of the top window (frames add the offset of their frame element).
  const absRect = (el) => {
    const r = el.getBoundingClientRect();
    let x = r.left;
    let y = r.top;
    try {
      for (let w = el.ownerDocument.defaultView; w && w !== globalThis && w.frameElement; w = w.parent) {
        const f = w.frameElement;
        const fr = f.getBoundingClientRect();
        const fs = getComputedStyle(f);
        x += fr.left + f.clientLeft + num(fs.paddingLeft, 0);
        y += fr.top + f.clientTop + num(fs.paddingTop, 0);
      }
    } catch { /* cross-origin frame */ }
    return { left: x, top: y, width: r.width, height: r.height, right: x + r.width, bottom: y + r.height };
  };

  // Selector parts for the report (built by the caller): the id (when unique) and the tag/nth-of-type chain.
  let idCounts = null;
  const idUnique = (id) => {
    if (idCounts === null) {
      idCounts = new Map();
      for (const n of document.querySelectorAll('[id]')) idCounts.set(n.id, (idCounts.get(n.id) || 0) + 1);
    }
    return idCounts.get(id) === 1;
  };
  const describe = (el) => {
    const chain = [];
    for (let n = el; n && n.nodeType === 1 && chain.length < 500; n = up(n)) {
      let nth = 1;
      for (let s = n.previousElementSibling; s; s = s.previousElementSibling) if (s.tagName === n.tagName) nth += 1;
      chain.unshift({ tag: cut(n.tagName.toLowerCase(), 200), nth });
    }
    const id = typeof el.id === 'string' && el.id.length <= 200 ? el.id : '';
    return { id, idUnique: id !== '' && el.getRootNode() === document && idUnique(id), chain };
  };

  // Colour to sRGB through a canvas 2D context; null when the value cannot be converted.
  const colorCache = new Map();
  let canvasCtx;
  const ctx2d = () => {
    if (canvasCtx === undefined) {
      try { canvasCtx = document.createElement('canvas').getContext('2d', { willReadFrequently: true }); } catch { canvasCtx = null; }
    }
    return canvasCtx;
  };
  const convertColor = (value) => {
    const c = ctx2d();
    if (!c || typeof value !== 'string' || value === '') return null;
    const probe = (seed) => { c.fillStyle = seed; c.fillStyle = value; return String(c.fillStyle); };
    const a = probe('#010203');
    if (a !== probe('#040506')) return null; // value ignored by the canvas: not a colour it understands
    let m = /^#([0-9a-f]{6})$/i.exec(a);
    if (m) return { r: parseInt(m[1].slice(0, 2), 16), g: parseInt(m[1].slice(2, 4), 16), b: parseInt(m[1].slice(4, 6), 16), a: 1 };
    m = /^rgba\((\d+), (\d+), (\d+), ([0-9.]+)\)$/.exec(a);
    if (m) return { r: Number(m[1]), g: Number(m[2]), b: Number(m[3]), a: Number(m[4]) };
    c.clearRect(0, 0, 1, 1);
    c.fillStyle = value;
    c.fillRect(0, 0, 1, 1);
    const d = c.getImageData(0, 0, 1, 1).data;
    return { r: d[0], g: d[1], b: d[2], a: d[3] / 255 };
  };
  const toRgba = (value) => {
    if (!colorCache.has(value)) colorCache.set(value, convertColor(value));
    return colorCache.get(value);
  };

  // Own paint of one element (background, image, border, shadow); an unreadable colour counts as paint.
  const ownPaint = (s) => {
    const bg = toRgba(s.backgroundColor);
    if (bg === null || bg.a > 0) return true;
    if (s.backgroundImage !== 'none' || s.boxShadow !== 'none') return true;
    return ['Top', 'Right', 'Bottom', 'Left'].some((side) => num(s[`border${side}Width`], 0) > 0 && s[`border${side}Style`] !== 'none' && s[`border${side}Style`] !== 'hidden');
  };

  // One pass up the ancestors: not rendered, opacity product, opacity group with own paint, filter and similar, background-clip: text.
  const walkUp = (el, own) => {
    const out = { opacity: 1, group: false, filter: false, clipText: false, hidden: own.visibility !== 'visible' || inClosedDetails(el) };
    const path = [];
    for (let n = el; n && n.nodeType === 1; n = up(n)) {
      const s = n === el ? own : getComputedStyle(n);
      path.push(s);
      if (s.display === 'none') out.hidden = true;
      if (s.display !== 'contents' && n !== document.documentElement && n !== document.body) {
        const r = n.getBoundingClientRect();
        if (r.width <= 1 && r.height <= 1 && (s.clip !== 'auto' || s.clipPath !== 'none' || s.overflowX === 'hidden' || s.overflowY === 'hidden')) out.hidden = true;
      }
      const o = num(s.opacity, 1);
      if (o < 1) {
        out.opacity *= o;
        if (path.some(ownPaint)) out.group = true;
      }
      if (s.filter !== 'none' || (s.backdropFilter || s.webkitBackdropFilter || 'none') !== 'none' || s.mixBlendMode !== 'normal' || (s.maskImage || s.webkitMaskImage || 'none') !== 'none') out.filter = true;
      if (s.backgroundClip === 'text' || s.webkitBackgroundClip === 'text') out.clipText = true;
    }
    return out;
  };

  const inactiveOf = (el) => {
    try { if (el.matches(':disabled')) return true; } catch { /* selector unsupported */ }
    return el.closest('[aria-disabled="true"]') !== null;
  };
  const autofillOf = (el) => {
    for (const sel of [':autofill', ':-webkit-autofill']) {
      try { if (el.matches(sel)) return true; } catch { /* selector unsupported */ }
    }
    return false;
  };
  const docRects = (list) => {
    const [sx, sy] = scrollNow();
    return list.slice(0, 40).map((r) => [q2(r.left + sx), q2(r.top + sy), q2(r.width), q2(r.height)]);
  };
  const textRects = (el) => {
    const out = [];
    for (const n of el.childNodes) {
      if (n.nodeType !== 3 || n.data.trim() === '') continue;
      const range = document.createRange();
      range.selectNodeContents(n);
      for (const r of range.getClientRects()) if (r.width > 0 && r.height > 0) out.push(r);
    }
    return out;
  };
  const contentBox = (el, s) => {
    const r = el.getBoundingClientRect();
    const l = num(s.borderLeftWidth, 0) + num(s.paddingLeft, 0);
    const t = num(s.borderTopWidth, 0) + num(s.paddingTop, 0);
    const w = r.width - l - num(s.borderRightWidth, 0) - num(s.paddingRight, 0);
    const h = r.height - t - num(s.borderBottomWidth, 0) - num(s.paddingBottom, 0);
    return w > 0 && h > 0 ? [{ left: r.left + l, top: r.top + t, width: w, height: h }] : [];
  };

  const SKIP_TEXT = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'OPTION', 'OPTGROUP', 'TEXTAREA', 'TITLE']);
  const NO_TEXT_INPUT = new Set(['hidden', 'checkbox', 'radio', 'file', 'range', 'color', 'image']);
  const MEDIA = new Set(['VIDEO', 'CANVAS', 'IFRAME', 'SVG']);

  const ownTextClosed = (el) => {
    const texts = Array.from(el.childNodes).filter((n) => n.nodeType === 3 && n.data.trim() !== '');
    return texts.length > 0 && texts.every(inClosedDetails);
  };
  const contrastItem = (el, kind) => {
    const elCs = getComputedStyle(el);
    const textCs = kind === 'placeholder' ? getComputedStyle(el, '::placeholder') : elCs;
    const rects = kind === 'text' ? textRects(el) : contentBox(el, elCs);
    const up = walkUp(el, elCs);
    const fill = textCs.getPropertyValue('-webkit-text-fill-color') || textCs.color;
    const important = el.hasAttribute('style') && ['color', '-webkit-text-fill-color'].some((p) => el.style.getPropertyPriority(p) === 'important');
    return {
      el,
      kind,
      ...describe(el),
      fontSizePx: num(textCs.fontSize, 16),
      fontWeight: num(textCs.fontWeight, 400),
      color: toRgba(fill),
      opacity: Math.round(up.opacity * (kind === 'placeholder' ? num(textCs.opacity, 1) : 1) * 10000) / 10000,
      hidden: up.hidden || (kind === 'text' && ownTextClosed(el)),
      inactive: inactiveOf(el),
      flags: { filter: up.filter, clipText: up.clipText, group: up.group, important, autofill: autofillOf(el), media: false, hit: null },
      rects: docRects(rects),
      rectsCut: rects.length > 40,
      rectCount: rects.length,
    };
  };

  // Text under a hit test: the point must hit the element, an ancestor or a descendant; otherwise it is covered or clipped.
  const allowHits = (el) => {
    if (getComputedStyle(el).pointerEvents !== 'none') return () => {};
    const prev = el.style.getPropertyValue('pointer-events');
    const pri = el.style.getPropertyPriority('pointer-events');
    el.style.setProperty('pointer-events', 'auto', 'important');
    return () => { if (prev) el.style.setProperty('pointer-events', prev, pri); else el.style.removeProperty('pointer-events'); };
  };
  const clippedByAncestor = (el, r, sx, sy) => {
    for (let n = up(el); n && n !== document.body && n !== document.documentElement; n = up(n)) {
      const s = getComputedStyle(n);
      if (s.overflowX === 'visible' && s.overflowY === 'visible') continue;
      const b = n.getBoundingClientRect();
      if (r[0] < b.left + sx - 0.5 || r[1] < b.top + sy - 0.5 || r[0] + r[2] > b.right + sx + 0.5 || r[1] + r[3] > b.bottom + sy + 0.5) return true;
    }
    return false;
  };
  const probeRect = (g, sx, sy, vw, vh) => {
    const { it, r } = g;
    const inset = Math.min(1, r[2] / 4, r[3] / 4);
    const pts = [[r[0] + inset, r[1] + inset], [r[0] + r[2] - inset, r[1] + inset], [r[0] + inset, r[1] + r[3] - inset], [r[0] + r[2] - inset, r[1] + r[3] - inset], [g.cx, g.cy]];
    const at = (x, y) => [Math.min(Math.max(x - sx, 0), vw - 1), Math.min(Math.max(y - sy, 0), vh - 1)];
    const restore = allowHits(it.el);
    try {
      for (const [x, y] of pts) {
        const hit = document.elementFromPoint(...at(x, y));
        if (!hit) { it.flags.hit = it.flags.hit || 'clipped'; continue; }
        if (hit !== it.el && !isRelated(hit, it.el) && !hit.contains(it.el)) it.flags.hit = it.flags.hit || (clippedByAncestor(it.el, r, sx, sy) ? 'clipped' : 'occluded');
      }
      if (document.elementsFromPoint(...at(g.cx, g.cy)).some((e) => MEDIA.has(upper(e)))) it.flags.media = true;
    } finally {
      restore();
    }
  };
  const hitPass = (items) => {
    const vw = globalThis.innerWidth;
    const vh = globalThis.innerHeight;
    const docW = Math.max(document.documentElement.scrollWidth, document.body ? document.body.scrollWidth : 0, vw);
    const docH = Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0, vh);
    const cells = new Map();
    for (const it of items) {
      if (it.hidden || it.inactive || it.rects.length === 0) continue;
      const n = it.rects.length;
      for (const k of new Set([0, Math.floor((n - 1) / 2), n - 1])) {
        const r = it.rects[k];
        const cx = r[0] + r[2] / 2;
        const cy = r[1] + r[3] / 2;
        if (cx < 0 || cy < 0 || cx > docW || cy > docH) { it.flags.hit = it.flags.hit || 'clipped'; continue; }
        const key = `${Math.floor(cx / vw)},${Math.floor(cy / vh)}`;
        if (!cells.has(key)) cells.set(key, { x: Math.floor(cx / vw) * vw, y: Math.floor(cy / vh) * vh, list: [] });
        cells.get(key).list.push({ it, r, cx, cy });
      }
    }
    for (const cell of cells.values()) {
      jump(cell.x, cell.y);
      const [sx, sy] = scrollNow();
      for (const g of cell.list) probeRect(g, sx, sy, vw, vh);
    }
    jump(0, 0);
  };

  // Elements that carry text: owners of a text node, and fields with a value or a placeholder.
  const textElements = () => {
    const owners = new Set();
    for (const root of deepRoots()) {
      const walker = document.createTreeWalker(root === document ? (document.body || document.documentElement) : root, NodeFilter.SHOW_TEXT);
      for (let n = walker.nextNode(); n; n = walker.nextNode()) {
        const p = n.parentElement;
        if (p && n.data.trim() !== '' && !SKIP_TEXT.has(upper(p))) owners.add(p);
      }
    }
    const list = Array.from(owners, (el) => ({ el, kind: 'text' }));
    for (const f of deepAll('input, textarea, select')) {
      const tag = upper(f);
      if (tag === 'INPUT' && NO_TEXT_INPUT.has((f.type || '').toLowerCase())) continue;
      const hasValue = tag === 'SELECT' ? Boolean(f.selectedOptions[0] && f.selectedOptions[0].text.trim() !== '') : f.value !== '';
      if (hasValue) list.push({ el: f, kind: 'value' });
      else if (tag !== 'SELECT' && (f.getAttribute('placeholder') || '').trim() !== '') list.push({ el: f, kind: 'placeholder' });
    }
    return list;
  };
  const textBoxes = (el, kind) => (kind === 'text' ? textRects(el) : contentBox(el, getComputedStyle(el)));
  const textDrawn = (el, kind) => {
    if (textBoxes(el, kind).length === 0) return false;
    const w = walkUp(el, getComputedStyle(el));
    return !w.hidden && w.opacity > 0 && !(kind === 'text' && ownTextClosed(el));
  };
  // How an element looks, for the re-check: a change between collecting and re-checking means the pixels may not match.
  // Colours differ at more than 1 per channel, opacity numerically; text keeps its fill, non-text its background and shadow.
  const lookOf = (el, kind) => {
    const cs = getComputedStyle(el);
    const w = walkUp(el, cs);
    const base = { vis: cs.visibility, hidden: w.hidden, op: w.opacity };
    if (kind === 'nonText') return { ...base, bg: toRgba(cs.backgroundColor), shadow: String(cs.boxShadow) };
    const textCs = kind === 'placeholder' ? getComputedStyle(el, '::placeholder') : cs;
    return { ...base, fill: toRgba(textCs.getPropertyValue('-webkit-text-fill-color') || textCs.color) };
  };
  const sameColour = (a, b) => (a === null || b === null ? a === b : ['r', 'g', 'b', 'a'].every((k) => Math.abs(a[k] - b[k]) <= (k === 'a' ? 0.01 : 1)));
  const looksAlike = (a, b) => a.vis === b.vis && a.hidden === b.hidden && Math.abs(a.op - b.op) <= 0.0001
    && ('shadow' in a ? a.shadow === b.shadow && sameColour(a.bg, b.bg) : sameColour(a.fill, b.fill));
  const collectContrast = (limit) => {
    const list = textElements();
    // all of them, also past the limit: only what was not there at all is new at the re-check
    store.contrastSeen = new WeakSet(list.map((x) => x.el));
    const items = list.slice(0, limit).map((x) => contrastItem(x.el, x.kind));
    hitPass(items);
    // for the re-check: the sampled rectangles and how many there were before the cut
    store.contrast = items.map((it) => ({ el: it.el, kind: it.kind, rects: it.rects, count: it.rectCount, look: lookOf(it.el, it.kind) }));
    return { truncated: list.length > limit, items: items.map(({ el, rectCount, ...rest }) => rest) };
  };

  const TARGET_SELECTOR = 'a[href], button, input:not([type="hidden"]), select, textarea, summary, label, [role="button"], [role="link"], [role="checkbox"], [role="radio"], [role="tab"], [role="menuitem"], [role="menuitemcheckbox"], [role="menuitemradio"], [role="switch"], [role="option"], [role="slider"], [role="combobox"], [role="treeitem"]';
  const UA_TYPES = new Set(['checkbox', 'radio', 'range', 'color', 'file', 'date']);
  const uaSizes = new Map();
  // Size of an unstyled native control: measured inside a closed shadow root, so page style sheets do not reach it.
  const uaSize = (type) => {
    if (uaSizes.has(type)) return uaSizes.get(type);
    let size = null;
    let host = null;
    try {
      host = document.createElement('div');
      host.style.cssText = 'all:initial;position:absolute;left:-99999px;top:0;visibility:hidden';
      const root = host.attachShadow({ mode: 'closed' });
      const input = document.createElement('input');
      input.type = type;
      root.appendChild(input);
      document.body.appendChild(host);
      const r = input.getBoundingClientRect();
      size = { width: r.width, height: r.height };
    } catch { size = null; }
    if (host && host.parentNode) host.parentNode.removeChild(host);
    uaSizes.set(type, size);
    return size;
  };
  const boxOf = (el) => {
    const r = absRect(el);
    const [sx, sy] = scrollNow();
    return { x: q2(r.left + sx), y: q2(r.top + sy), width: q2(r.width), height: q2(r.height) };
  };
  // A native control with its own appearance whose size equals the unstyled control.
  const userAgentOf = (type, cs, box) => {
    if (!UA_TYPES.has(type) || (cs.appearance || cs.webkitAppearance) === 'none') return false;
    const ua = uaSize(type);
    return ua !== null && Math.abs(ua.width - box.width) <= 0.5 && Math.abs(ua.height - box.height) <= 0.5;
  };
  const targetItem = (el, cs) => {
    const tag = upper(el);
    const type = tag === 'INPUT' ? (el.type || '').toLowerCase() : '';
    const box = boxOf(el);
    const labels = el.labels ? Array.from(el.labels) : [];
    const control = tag === 'LABEL' ? el.control : null;
    const shown = labels.find((l) => { const r = l.getBoundingClientRect(); return r.width > 0 && r.height > 0; });
    const labelBox = ['checkbox', 'radio', 'file'].includes(type) && shown ? { width: q2(shown.getBoundingClientRect().width), height: q2(shown.getBoundingClientRect().height) } : null;
    const userAgent = userAgentOf(type, cs, box);
    const raw = el.getAttribute('tabindex');
    const ti = raw === null ? NaN : parseInt(raw, 10);
    return {
      key: keyOf(el),
      ...describe(el),
      focusable: tag !== 'LABEL',
      box,
      display: cs.display,
      parentHasText: Array.from(el.parentNode ? el.parentNode.childNodes : []).some((n) => n.nodeType === 3 && n.data.trim() !== ''),
      userAgent,
      labelBox,
      pair: control ? keyOf(control) : (labels.length ? keyOf(el) : undefined),
      tabindex: Number.isFinite(ti) ? ti : null,
      disabled: inactiveOf(el),
      inert: el.closest('[inert]') !== null,
      inModal: el.closest('[role="dialog"][aria-modal="true"], dialog[open]') !== null,
      radioGroup: type === 'radio' && el.name ? `${el.form ? keyOf(el.form) : 'doc'}|${cut(el.name, 200)}` : null,
      radioChecked: type === 'radio' && el.checked === true,
    };
  };
  const collectTargets = (limit) => {
    const items = [];
    const nodes = [];
    let truncated = false;
    for (const el of deepAll(TARGET_SELECTOR)) {
      if (upper(el) === 'LABEL' && !el.control) continue;
      const cs = getComputedStyle(el);
      const r = el.getBoundingClientRect();
      if (r.width === 0 || r.height === 0 || walkUp(el, cs).hidden) continue;
      if (items.length >= limit) { truncated = true; break; }
      items.push(targetItem(el, cs));
      nodes.push(el);
    }
    store.targets = nodes.filter(isTabNode);
    return { truncated, items };
  };

  // A node whose disappearance changes what Tab can reach: not a label, not disabled, inert or taken out of the order.
  const isTabNode = (el) => upper(el) !== 'LABEL' && !(parseInt(el.getAttribute('tabindex'), 10) < 0) && !inactiveOf(el) && el.closest('[inert]') === null;
  // The snapshot of a walk: the targets and focusable elements rendered when it starts (also without a target collection).
  const tabNodes = () => deepAll(`${TARGET_SELECTOR}, [tabindex], [contenteditable]`).filter((el) => {
    if (!isTabNode(el)) return false;
    const r = el.getBoundingClientRect();
    return r.width > 0 && r.height > 0 && !walkUp(el, getComputedStyle(el)).hidden;
  }).slice(0, 5000);

  // ----- non-text contrast (check "non-text"): candidates in the shape NonTextCandidate of a11y-nontext.mjs. Read only:
  // no attribute, style or value is written, and the content of form fields is never read. -----
  const NT_SELECTOR = 'input, textarea, select, button, a[href], a[tabindex], svg, img, canvas, [role], [aria-selected], [aria-pressed], [aria-checked], [aria-current], [aria-expanded]';
  const NT_COMPONENT_ROLES = new Set(['textbox', 'combobox', 'searchbox', 'spinbutton', 'listbox', 'slider', 'switch', 'checkbox', 'radio']);
  const NT_WIDGET_ROLES = new Set([...NT_COMPONENT_ROLES, 'button', 'link', 'tab', 'menuitem', 'menuitemcheckbox', 'menuitemradio', 'option', 'treeitem']);
  // A tabindex on one of these makes a focus target (scroll area, skip link target), not a control that a graphic identifies.
  const NT_CONTAINERS = new Set(['HTML', 'BODY', 'MAIN', 'SECTION', 'ARTICLE', 'NAV', 'ASIDE', 'DIALOG', 'FORM', 'TABLE', 'UL', 'OL']);
  const NT_CONTAINER_ROLES = new Set(['region', 'main', 'group', 'document', 'application', 'tabpanel', 'dialog', 'alertdialog', 'article', 'navigation', 'form', 'table', 'grid', 'list', 'feed', 'log']);
  const NT_STATES = ['selected', 'pressed', 'checked', 'expanded', 'current'];
  const NT_SHAPES = new Set(['path', 'rect', 'circle', 'ellipse', 'line', 'polyline', 'polygon', 'text', 'tspan', 'textPath', 'use']);
  const NT_MAX_NODES = 2000;
  const NT_PSEUDO = ['::before', '::after'];
  const tagOf = (el) => upper(el);
  const roleOf = (el) => String(el.getAttribute('role') || '').trim().toLowerCase().split(/\s+/)[0];
  const isGraphic = (el) => ['SVG', 'IMG', 'CANVAS'].includes(tagOf(el)) || roleOf(el) === 'img';
  const isCandidate = (el) => {
    for (let n = up(el); n; n = up(n)) if (tagOf(n) === 'SVG') return false; // parts of a graphic are not candidates
    const tag = tagOf(el);
    if (tag === 'INPUT') return String(el.type || '').toLowerCase() !== 'hidden';
    if (tag === 'TEXTAREA' || tag === 'SELECT' || tag === 'BUTTON' || isGraphic(el)) return true;
    if (tag === 'A' && (el.getAttribute('href') !== null || el.getAttribute('tabindex') !== null)) return true;
    const role = roleOf(el);
    return NT_COMPONENT_ROLES.has(role) || role === 'button' || role === 'link' || NT_STATES.some((k) => el.getAttribute(`aria-${k}`) !== null);
  };
  const inactiveFlat = (el) => {
    if (inactiveOf(el)) return true;
    for (let n = flatUp(el), i = 0; n && n.nodeType === 1 && i < 500; n = flatUp(n), i++) if (n.getAttribute('aria-disabled') === 'true') return true;
    return false;
  };
  const buttonOrLink = (el) => tagOf(el) === 'BUTTON' || ['button', 'link'].includes(roleOf(el))
    || (tagOf(el) === 'A' && ['href', 'xlink:href', 'tabindex'].some((a) => el.getAttribute(a) !== null));
  // The innermost focused element (through open shadow roots), or null when nothing but the page has the focus.
  const focusedNode = () => {
    let a = document.activeElement;
    if (!a || a === document.body || a === document.documentElement) return null;
    for (let i = 0; i < 10 && a.shadowRoot && a.shadowRoot.activeElement; i++) a = a.shadowRoot.activeElement;
    return a;
  };
  const tabIndexOf = (el) => { const raw = el.getAttribute('tabindex'); return raw === null ? NaN : parseInt(raw, 10); };
  const nativeControl = (el) => {
    const tag = tagOf(el);
    if (tag === 'INPUT') return String(el.type || '').toLowerCase() !== 'hidden';
    if (['BUTTON', 'SELECT', 'TEXTAREA', 'SUMMARY'].includes(tag)) return true;
    return (tag === 'A' || tag === 'AREA') && (el.getAttribute('href') !== null || el.getAttribute('xlink:href') !== null);
  };
  const interactiveOf = (el) => nativeControl(el) || NT_WIDGET_ROLES.has(roleOf(el)) || Number.isFinite(tabIndexOf(el));
  const controlOf = (el) => {
    for (let n = flatUp(el); n && n.nodeType === 1; n = flatUp(n)) {
      if (nativeControl(n) || NT_WIDGET_ROLES.has(roleOf(n)) || (tagOf(n) === 'A' && n.getAttribute('tabindex') !== null)) return n;
      if (tabIndexOf(n) >= 0 && !NT_CONTAINERS.has(tagOf(n)) && !NT_CONTAINER_ROLES.has(roleOf(n))) return n;
    }
    return null;
  };
  const renderedOf = (el, cs) => {
    const r = el.getBoundingClientRect();
    if (!(r.width > 0 && r.height > 0)) return false;
    const w = walkUp(el, cs);
    return !w.hidden && w.opacity > 0;
  };
  const pseudoDraws = (host) => NT_PSEUDO.some((p) => {
    const s = getComputedStyle(host, p);
    if (!s.content || s.content === 'none' || s.content === 'normal') return false;
    if (s.display === 'none' || s.visibility === 'hidden' || !(num(s.opacity, 1) > 0)) return false;
    return (s.content !== '""' && s.content !== "''") || ownPaint(s); // an empty box without paint (clearfix) draws nothing
  });
  // Text a sighted user sees: painted, inside the document and not clipped away. Private-use glyphs (icon fonts) are no text.
  const textShown = (node) => {
    if (node.data.replace(/[\s\p{Co}\p{Cf}]/gu, '') === '') return false;
    const parent = node.parentElement;
    if (!parent || inClosedDetails(node)) return false;
    const s = getComputedStyle(parent);
    const w = walkUp(parent, s);
    if (w.hidden || !(w.opacity > 0)) return false;
    const colour = toRgba(s.webkitTextFillColor || s.color);
    if (colour !== null && colour.a === 0) return false;
    const range = document.createRange();
    range.selectNodeContents(node);
    const [sx, sy] = scrollNow();
    return Array.from(range.getClientRects()).some((r) => {
      let [left, top, right, bottom] = [Math.max(r.left, -sx), Math.max(r.top, -sy), r.left + r.width, r.top + r.height];
      for (let n = parent; n && n !== document.body && n !== document.documentElement; n = up(n)) {
        const ns = getComputedStyle(n);
        if ((ns.clipPath && ns.clipPath !== 'none') || (ns.clip && ns.clip !== 'auto')) return false;
        if (ns.overflowX === 'visible' && ns.overflowY === 'visible') continue;
        const b = n.getBoundingClientRect();
        [left, top, right, bottom] = [Math.max(left, b.left), Math.max(top, b.top), Math.min(right, b.right), Math.min(bottom, b.bottom)];
      }
      return right - left > 1 && bottom - top > 1;
    });
  };
  const childrenOf = (n) => {
    if (n.shadowRoot) return Array.from(n.shadowRoot.childNodes);
    if (n.nodeType === 1 && tagOf(n) === 'SLOT' && n.assignedNodes && n.assignedNodes().length) return Array.from(n.assignedNodes());
    return Array.from(n.childNodes || []);
  };
  // What an element shows: text, rendered graphics and anything else that paints. `full` is false when the walk was cut
  // short: then nothing is claimed about the content.
  const contentCache = new Map();
  const contentOf = (root) => {
    if (contentCache.has(root)) return contentCache.get(root);
    const imageOf = (s) => /url\(/.test(String(s.backgroundImage)); // a gradient is decoration, an image is content
    const out = { text: false, graphics: [], other: pseudoDraws(root) || imageOf(getComputedStyle(root)), full: true };
    const queue = childrenOf(root);
    for (let i = 0; i < queue.length; i++) {
      if (i >= NT_MAX_NODES || queue.length > NT_MAX_NODES * 4) { out.full = false; break; }
      const n = queue[i];
      if (n.nodeType === 3) { if (!out.text && textShown(n)) out.text = true; continue; }
      if (n.nodeType !== 1 || ['SCRIPT', 'STYLE', 'TEMPLATE', 'NOSCRIPT'].includes(tagOf(n))) continue;
      const s = getComputedStyle(n);
      if (isGraphic(n)) { if (renderedOf(n, s)) out.graphics.push(n); continue; }
      const kids = tagOf(n) === 'TEXTAREA' ? [] : childrenOf(n); // field content is never read
      if (renderedOf(n, s)) {
        if (pseudoDraws(n) || imageOf(s) || ['VIDEO', 'IFRAME', 'INPUT', 'SELECT', 'TEXTAREA'].includes(tagOf(n)) || (kids.length === 0 && ownPaint(s))) out.other = true;
      }
      for (const k of kids) queue.push(k);
    }
    contentCache.set(root, out);
    return out;
  };
  const filled = (v) => String(v || '').trim() !== '';
  const namedOf = (el) => {
    if (filled(el.getAttribute('aria-label')) || (tagOf(el) === 'IMG' && filled(el.getAttribute('alt')))) return true;
    const ids = String(el.getAttribute('aria-labelledby') || '').trim().split(/\s+/).filter(Boolean);
    const root = el.getRootNode();
    if (ids.some((id) => { const t = root.getElementById ? root.getElementById(id) : null; return t !== null && filled(t.textContent); })) return true;
    return tagOf(el) === 'SVG' && Array.from(el.children || []).some((c) => tagOf(c) === 'TITLE' && filled(c.textContent));
  };
  const visibleColour = (value) => { if (!value || value === 'none') return null; const c = toRgba(value); return c !== null && c.a === 0 ? null : value; };
  // What can be told about the colours of a graphic. A reference that can not be followed counts as a gradient (complex).
  const graphicOf = (el) => {
    const out = { raster: ['IMG', 'CANVAS'].includes(tagOf(el)), gradient: false, filter: false, fills: 0 };
    const colours = new Set();
    const queue = [el];
    const seen = new Set();
    for (let i = 0; i < queue.length; i++) {
      if (i >= NT_MAX_NODES) { out.gradient = true; break; }
      const n = queue[i];
      const tag = tagOf(n);
      if (['DEFS', 'SYMBOL', 'CLIPPATH', 'MASK', 'TITLE', 'DESC', 'STYLE', 'SCRIPT', 'METADATA'].includes(tag) && !seen.has(n)) continue;
      const s = getComputedStyle(n);
      if (s.display === 'none' && !seen.has(n)) continue; // a referenced definition is painted through its <use>
      if (['IMG', 'CANVAS', 'VIDEO', 'IMAGE', 'FOREIGNOBJECT', 'IFRAME'].includes(tag) || /url\(/.test(String(s.backgroundImage))) out.raster = true;
      if (/gradient\(/.test(String(s.backgroundImage))) out.gradient = true;
      if ((s.filter && s.filter !== 'none') || (s.mixBlendMode && s.mixBlendMode !== 'normal') || (s.maskImage && s.maskImage !== 'none')) out.filter = true;
      if (NT_SHAPES.has(n.tagName)) {
        for (const paint of [s.fill, num(s.strokeWidth, 0) > 0 ? s.stroke : 'none']) {
          if (/url\(/.test(String(paint))) out.gradient = true;
          else if (visibleColour(paint) !== null) colours.add(paint);
        }
      } else if (childrenOf(n).some((c) => c.nodeType === 3 && c.data.trim() !== '') && visibleColour(s.color) !== null) colours.add(s.color);
      if (tag === 'USE') {
        const href = n.getAttribute('href') || n.getAttribute('xlink:href') || '';
        const root = n.getRootNode();
        const target = href.startsWith('#') && root.getElementById ? root.getElementById(href.slice(1)) : null;
        if (!target) out.gradient = true;
        else if (!seen.has(target)) { seen.add(target); queue.push(target); }
      }
      for (const c of childrenOf(n)) if (c.nodeType === 1) queue.push(c);
    }
    out.fills = colours.size;
    return out;
  };
  // Seen by a sighted user: rendered, inside the document and larger than the 1 px of a visually hidden box.
  const shownBox = (el) => {
    if (!renderedOf(el, getComputedStyle(el))) return false;
    const r = el.getBoundingClientRect();
    const [sx, sy] = scrollNow();
    return r.width > 1 && r.height > 1 && r.right + sx > 0 && r.bottom + sy > 0;
  };
  // Only whether a label is seen: its text never leaves the page.
  const labelShown = (el) => {
    const root = el.getRootNode();
    const ids = String(el.getAttribute('aria-labelledby') || '').trim().split(/\s+/).filter(Boolean);
    const named = ids.map((id) => (root.getElementById ? root.getElementById(id) : null)).filter(Boolean);
    return [...Array.from(el.labels || []), ...named].some((l) => shownBox(l) || contentOf(l).text);
  };
  const paints = (el) => shownBox(el) && (ownPaint(getComputedStyle(el)) || pseudoDraws(el) || isGraphic(el));
  // A visible neighbour that draws the box of the control: not another form control and not the label of another one.
  const siblingDraws = (el) => [el.previousElementSibling, el.nextElementSibling].some((s) => {
    if (!s || ['INPUT', 'SELECT', 'TEXTAREA', 'BUTTON'].includes(tagOf(s)) || (s.control && s.control !== el)) return false;
    return paints(s) || (shownBox(s) && Array.from(s.children || []).slice(0, 20).some(paints));
  });
  const pseudoControlOf = (el, cs) => {
    if (tagOf(el) !== 'INPUT' || String(el.type || '').toLowerCase() === 'hidden') return false;
    if (inClosedDetails(el)) return false; // not styled away: nothing draws it somewhere else
    const r = el.getBoundingClientRect();
    const [sx, sy] = scrollNow();
    const w = walkUp(el, cs);
    const unseen = w.hidden || !(w.opacity > 0) || r.width <= 1 || r.height <= 1 || r.right + sx <= 0 || r.bottom + sy <= 0 || (cs.clipPath && cs.clipPath !== 'none');
    if (!unseen) return false;
    if (['checkbox', 'radio'].includes(String(el.type || '').toLowerCase()) && (labelShown(el) || siblingDraws(el))) return true;
    const near = [...Array.from(el.labels || []), el.nextElementSibling, el.parentElement && tagOf(el.parentElement) === 'LABEL' ? el.parentElement : null,
      el.parentElement && tagOf(el.parentElement) !== 'LABEL' ? Array.from(el.parentElement.children).find((c) => tagOf(c) === 'LABEL') : null].filter(Boolean);
    const hosts = near.flatMap((h) => [h, ...Array.from(h.children || []).slice(0, 20)]);
    return hosts.some((h) => {
      if (h === el) return false;
      const s = getComputedStyle(h);
      const hw = walkUp(h, s);
      return !hw.hidden && hw.opacity > 0 && pseudoDraws(h);
    });
  };
  // Shapes whose bounding box says nothing about what is painted where: wrapped inline boxes and rotated or skewed ones.
  const unshaped = (el) => {
    if (el.getClientRects().length > 1) return true;
    for (let n = el; n && n.nodeType === 1; n = up(n)) {
      const s = getComputedStyle(n);
      if (s.rotate && s.rotate !== 'none') return true;
      const m = /^matrix(3d)?\(([^)]*)\)$/.exec(String(s.transform || 'none'));
      if (!m) continue;
      const v = m[2].split(',').map(Number);
      const [a, b, c, d] = m[1] ? [v[0], v[1], v[4], v[5]] : v;
      const zero = (x) => Math.abs(x) < 1e-6;
      if (!((zero(b) && zero(c)) || (zero(a) && zero(d)))) return true;
    }
    return false;
  };
  // Fixed and sticky boxes move in a full-page screenshot of a document taller than the viewport.
  const pinned = (el) => {
    for (let n = el; n && n.nodeType === 1; n = up(n)) if (['fixed', 'sticky'].includes(getComputedStyle(n).position)) return true;
    return false;
  };
  const clipPathAbove = (el) => {
    for (let n = up(el); n && n.nodeType === 1; n = up(n)) { const s = getComputedStyle(n); if (s.clipPath && s.clipPath !== 'none') return true; }
    return false;
  };
  const inFlatTree = (node, root) => {
    for (let n = node, i = 0; n && i < 500; n = flatUp(n), i++) if (n === root) return true;
    return false;
  };
  const deepHit = (x, y) => {
    let hit = document.elementFromPoint(x, y);
    for (let i = 0; hit && hit.shadowRoot && hit.shadowRoot.elementFromPoint && i < 10; i++) {
      const inner = hit.shadowRoot.elementFromPoint(x, y);
      if (!inner || inner === hit) break;
      hit = inner;
    }
    return hit;
  };
  // Hit test of one candidate: its own subtree is never "media under it" nor a cover. The centre must hit the element or
  // its content (an ancestor there means it is not painted on top); the inset corners and edge points may also hit an
  // ancestor (rounded corners). An element with pointer-events: none can not be hit, so an ancestor is accepted for it.
  const ntHit = (el, cs, flags) => {
    const vw = globalThis.innerWidth;
    const vh = globalThis.innerHeight;
    const docW = Math.max(document.documentElement.scrollWidth, document.body ? document.body.scrollWidth : 0, vw);
    const docH = Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0, vh);
    if (docH > vh && pinned(el)) { flags.hit = 'clipped'; return; }
    const box = boxOf(el);
    const r = [box.x, box.y, box.width, box.height];
    const cx = r[0] + r[2] / 2;
    const cy = r[1] + r[3] / 2;
    if (cx < 0 || cy < 0 || cx >= docW || cy >= docH) { flags.hit = 'clipped'; return; }
    const ix = Math.min(1, r[2] / 4);
    const iy = Math.min(1, r[3] / 4);
    const xs = [r[0] + ix, cx, r[0] + r[2] - ix];
    const ys = [r[1] + iy, cy, r[1] + r[3] - iy];
    const points = [[cx, cy], ...ys.flatMap((y) => xs.map((x) => [x, y])).filter(([x, y]) => x !== cx || y !== cy)];
    const clamp = (v, max) => Math.min(Math.max(v, 0), max - 1);
    const passThrough = cs.pointerEvents === 'none';
    for (let k = 0; k < points.length; k++) {
      const [x, y] = points[k];
      let [sx, sy] = scrollNow();
      if (x < sx || y < sy || x >= sx + vw || y >= sy + vh) {
        jump(Math.floor(x / vw) * vw, Math.floor(y / vh) * vh);
        [sx, sy] = scrollNow();
      }
      if (k === 0) {
        if (clippedByAncestor(el, r, sx, sy) || clipPathAbove(el)) { flags.hit = 'clipped'; return; }
        flags.media = document.elementsFromPoint(clamp(x - sx, vw), clamp(y - sy, vh)).some((e) => MEDIA.has(upper(e)) && !inFlatTree(e, el));
      }
      const hit = deepHit(clamp(x - sx, vw), clamp(y - sy, vh));
      if (!hit) { flags.hit = 'clipped'; return; }
      if (inFlatTree(hit, el)) continue;
      if ((k > 0 || passThrough) && inFlatTree(el, hit)) continue;
      flags.hit = 'occluded';
      return;
    }
  };
  // Split at the separator outside parentheses (a colour function has commas and spaces of its own).
  const splitOutside = (value, separator) => {
    const out = [''];
    let depth = 0;
    for (const ch of value) {
      if (ch === '(') depth += 1;
      else if (ch === ')') depth -= 1;
      if (depth === 0 && separator.test(ch)) out.push('');
      else out[out.length - 1] += ch;
    }
    return out.map((s) => s.trim()).filter(Boolean);
  };
  // Layers of a computed box-shadow; null when any of them can not be read.
  const shadowLayers = (value) => {
    const parts = value.length > 2000 ? [] : splitOutside(value, /,/);
    if (parts.length === 0 || parts.length > 10) return null;
    const layers = parts.map((part) => {
      const words = splitOutside(part, /\s/);
      const rest = words.filter((w) => w !== 'inset');
      const isLength = (w) => /^-?(\d+|\d*\.\d+)(e[+-]?\d+)?px$/i.test(w);
      const lengths = rest.filter(isLength).map(parseFloat);
      const colours = rest.filter((w) => !isLength(w));
      const colour = colours.length === 1 ? toRgba(colours[0]) : null;
      if (colour === null || lengths.length < 2 || lengths.length > 4) return null;
      const [x, y, blur = 0, spread = 0] = lengths;
      return { inset: words.includes('inset'), x, y, blur, spread, colour };
    });
    return layers.includes(null) ? null : layers;
  };
  // Scaled, mirrored or zoomed: the lengths of a shadow are then not the lengths on the screenshot.
  const scaledAbove = (el) => {
    for (let n = el; n && n.nodeType === 1; n = up(n)) {
      const s = getComputedStyle(n);
      if ((s.scale && s.scale !== 'none') || (s.zoom && num(s.zoom, 1) !== 1)) return true;
      const m = /^matrix(3d)?\(([^)]*)\)$/.exec(String(s.transform || 'none'));
      if (!m) continue;
      const v = m[2].split(',').map(Number);
      const [a, b, c, d] = m[1] ? [v[0], v[1], v[4], v[5]] : v;
      if ([a - 1, b, c, d - 1].some((x) => Math.abs(x) > 1e-6)) return true;
    }
    return false;
  };
  const shadowOf = (el, s) => (!s.boxShadow || s.boxShadow === 'none' ? null : { scaled: scaledAbove(el), layers: shadowLayers(String(s.boxShadow)) });
  const bordersOf = (s, withColour) => Object.fromEntries(['Top', 'Right', 'Bottom', 'Left'].map((side) => [side.toLowerCase(), {
    width: Math.max(0, num(s[`border${side}Width`], 0)), style: cut(s[`border${side}Style`] || 'none', 20), ...(withColour ? { colour: toRgba(s[`border${side}Color`]) } : {}),
  }]));
  // The direct parent: what it paints may be what shows the state of its child.
  const holderOf = (el) => {
    const parent = up(el);
    if (!parent || parent.nodeType !== 1) return null;
    const s = getComputedStyle(parent);
    const grand = up(parent);
    return {
      key: keyOf(parent), grand: grand ? keyOf(grand) : '', tag: cut(parent.tagName.toLowerCase(), 200), box: boxOf(parent), borders: bordersOf(s, true),
      background: toRgba(s.backgroundColor), image: Boolean(s.backgroundImage) && s.backgroundImage !== 'none', shadow: shadowOf(parent, s),
    };
  };
  const nonTextItem = (el, active) => {
    jump(0, 0); // every box in the same scroll position as the screenshot (fixed and sticky boxes depend on it)
    const cs = getComputedStyle(el);
    const tag = tagOf(el);
    const type = tag === 'INPUT' ? String(el.type || '').toLowerCase() : '';
    const graphic = isGraphic(el);
    const walked = walkUp(el, cs);
    const rect = el.getBoundingClientRect();
    const box = boxOf(el);
    const shadow = shadowOf(el, cs);
    const holder = holderOf(el); // before the hit test scrolls: the same scroll position as box and the screenshot
    const hidden = walked.hidden || !(rect.width > 0 && rect.height > 0);
    const control = graphic ? controlOf(el) : null;
    let ariaHidden = false;
    for (let n = el; n && n.nodeType === 1; n = flatUp(n)) if (n.getAttribute('aria-hidden') === 'true') ariaHidden = true;
    let controlInfo = null;
    if (control) {
      const c = contentOf(control);
      const hasVisibleText = c.full && c.text;
      controlInfo = { hasVisibleText, soleContent: !hasVisibleText && c.full && !c.other && c.graphics.length === 1 && c.graphics[0] === el, buttonOrLink: buttonOrLink(control) };
    }
    const content = graphic || ['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) ? null : contentOf(el); // field content is never read
    const alt = tag === 'IMG' ? el.getAttribute('alt') : null;
    const inactive = inactiveFlat(el) || (control !== null && inactiveFlat(control));
    const pseudoControl = pseudoControlOf(el, cs);
    const flags = { filter: walked.filter, group: walked.group, media: false, hit: null };
    if (!hidden && walked.opacity > 0 && !inactive && !pseudoControl) ntHit(el, cs, flags);
    return {
      ...describe(el),
      tag: cut(el.tagName.toLowerCase(), 200),
      type: cut(type, 40),
      role: cut(el.getAttribute('role') || '', 200),
      states: Object.fromEntries(NT_STATES.map((k) => { const v = el.getAttribute(`aria-${k}`); return [k, v === null ? null : cut(v, 40)]; })),
      hidden,
      opacity: Math.min(1, Math.max(0, Math.round(walked.opacity * 10000) / 10000)),
      inactive,
      ariaHidden,
      interactive: interactiveOf(el),
      alt: alt === null ? null : (alt === '' ? '' : 'set'), // only "empty or not" matters
      named: namedOf(el),
      visibleText: content !== null && content.full && content.text,
      graphicContent: content !== null && content.graphics.length > 0,
      control: controlInfo,
      userAgent: userAgentOf(type, cs, box),
      appearance: cut(cs.appearance || cs.webkitAppearance || '', 40),
      pseudoControl,
      graphic: graphic ? graphicOf(el) : null,
      // the element, an ancestor or a descendant of it has the focus: its indicator may be painted into the samples
      focused: active !== null && (inFlatTree(active, el) || inFlatTree(el, active)),
      // zero size: the shape can not be measured (reported as shape-unknown)
      box: unshaped(el) ? { x: box.x, y: box.y, width: 0, height: 0 } : box,
      borders: bordersOf(cs, false),
      shadow,
      holder,
      borderRadius: cornerRadius(cs, rect.width, rect.height),
      flags,
    };
  };
  const collectNonText = (limit) => {
    jump(0, 0);
    const list = deepAll(NT_SELECTOR).filter(isCandidate);
    const taken = list.slice(0, limit);
    const index = new Map(taken.map((el, i) => [el, i]));
    const active = focusedNode();
    // controls that a collected graphic names as its own: only such a control may leave the verdict to the graphic
    const judged = new Set(taken.filter(isGraphic).map(controlOf));
    const items = taken.map((el) => {
      const within = [];
      for (let n = flatUp(el); n && n.nodeType === 1; n = flatUp(n)) if (index.has(n)) within.push(index.get(n));
      const parent = up(el);
      const item = nonTextItem(el, active);
      return { ...item, graphicContent: item.graphicContent && judged.has(el), within, parent: parent ? keyOf(parent) : '' };
    });
    jump(0, 0);
    store.nonText = taken.map((el) => ({ el, box: boxOf(el), look: lookOf(el, 'nonText') }));
    return { truncated: list.length > taken.length, items };
  };

  // One number for the four corner radii of a computed style: the smallest, cut to half of the shorter side; percentages
  // are resolved against the box; null when a corner is elliptical or cannot be read.
  const cornerRadius = (s, width, height) => {
    let min = Math.min(width, height) / 2;
    for (const corner of ['TopLeft', 'TopRight', 'BottomRight', 'BottomLeft']) {
      const parts = String(s[`border${corner}Radius`] || '').trim().split(/\s+/);
      if (parts.length > 2) return null;
      const [x, y] = [[parts[0], width], [parts.length > 1 ? parts[1] : parts[0], height]].map(([text, side]) => {
        const m = /^(\d*\.?\d+(?:e[+-]?\d+)?)(px|%)$/i.exec(text);
        if (!m) return NaN;
        return m[2] === '%' ? (Number(m[1]) * side) / 100 : Number(m[1]);
      });
      if (!(Math.abs(x - y) <= 0.5)) return null;
      min = Math.min(min, x, y);
    }
    return q2(min);
  };

  const activeInfo = () => {
    let a = document.activeElement;
    if (!a || a === document.body || a === document.documentElement) return { kind: 'body' };
    // Descend into open shadow roots and same-origin frames: the innermost focused element is the Tab stop.
    for (let depth = 0; depth < 10; depth++) {
      if (a.shadowRoot && a.shadowRoot.activeElement) { a = a.shadowRoot.activeElement; continue; }
      if (['IFRAME', 'FRAME'].includes(upper(a))) {
        let inner = null;
        try { inner = a.contentDocument && a.contentDocument.activeElement; } catch { inner = null; }
        if (inner === null && !a.contentDocument) return { kind: 'outside' };
        if (inner && inner !== inner.ownerDocument.body && inner !== inner.ownerDocument.documentElement) { a = inner; continue; }
      }
      break;
    }
    if (store.walk) store.walk.focused.add(a);
    const r = absRect(a);
    const s = getComputedStyle(a);
    const raw = a.getAttribute('tabindex');
    const ti = raw === null ? NaN : parseInt(raw, 10);
    let focusVisible = false;
    try { focusVisible = a.matches(':focus-visible'); } catch { focusVisible = false; }
    const [sx, sy] = scrollNow();
    return {
      kind: 'element',
      key: keyOf(a),
      ...describe(a),
      tabindex: Number.isFinite(ti) ? ti : null,
      box: boxOf(a),
      vr: { x: r.left, y: r.top, width: r.width, height: r.height },
      outlineOffset: num(s.outlineOffset, null),
      outlineWidth: num(s.outlineWidth, null),
      borderRadius: cornerRadius(s, r.width, r.height),
      getClientRects: a.getClientRects().length,
      inDocument: r.right + sx > 0 && r.bottom + sy > 0,
      inModal: a.closest('[role="dialog"][aria-modal="true"], dialog[open]') !== null,
      focusVisible,
      signals: {
        outlineStyle: cut(s.outlineStyle, 40), outlineWidth: cut(s.outlineWidth, 40), outlineColor: cut(s.outlineColor, 80), boxShadow: cut(s.boxShadow, 80),
        borderColor: cut(s.borderTopColor, 80), backgroundColor: cut(s.backgroundColor, 80), textDecoration: cut(s.textDecorationLine, 40), color: cut(s.color, 80),
      },
    };
  };

  // ----- hiding the text paint for the contrast screenshot -----
  // The document and every open shadow root, also of same-origin frames. Closed shadow roots and frames of another
  // origin can not be reached.
  const paintRoots = () => {
    const roots = [document];
    const seen = new Set(roots);
    const add = (root) => { if (root && !seen.has(root)) { seen.add(root); roots.push(root); } };
    for (let i = 0; i < roots.length && roots.length < 2000; i++) {
      for (const e of roots[i].querySelectorAll('*')) {
        add(e.shadowRoot);
        if (upper(e) !== 'IFRAME' && upper(e) !== 'FRAME') continue;
        try { add(e.contentDocument); } catch { /* frame of another origin */ }
      }
    }
    return roots;
  };
  const docOf = (root) => root.ownerDocument || root;
  // A constructed sheet is accepted only by the document whose window made it. The sheets of the page are not touched.
  const hideText = (text) => {
    store.hiding = store.hiding || [];
    let failed = 0;
    for (const root of paintRoots()) {
      try {
        const Sheet = docOf(root).defaultView.CSSStyleSheet;
        const sheet = new Sheet();
        sheet.replaceSync(text);
        root.adoptedStyleSheets = [...root.adoptedStyleSheets, sheet];
        store.hiding.push({ root, sheet });
      } catch { failed += 1; }
    }
    return { roots: store.hiding.length, failed };
  };
  // First only the transitions stay off and styles are computed again, then the sheet goes: nothing fades back in.
  const showText = (still) => {
    const list = store.hiding || [];
    for (const { sheet } of list) sheet.replaceSync(still);
    for (const doc of new Set(list.map((x) => docOf(x.root)))) if (doc.documentElement) void doc.documentElement.offsetHeight;
    for (const { root, sheet } of list) root.adoptedStyleSheets = Array.from(root.adoptedStyleSheets).filter((s) => s !== sheet);
    store.hiding = [];
    return list.length;
  };

  // The effect is checked in computed styles. `color` is not read: the text fill colour wins over it. A value that can
  // not be read counts as paint.
  const valueOf = (s, name) => String(s.getPropertyValue(name) || '').trim();
  const clearPaint = (s, name) => { const c = toRgba(valueOf(s, name)); return c !== null && c.a === 0; };
  const decorates = (s) => !['', 'none'].includes(valueOf(s, 'text-decoration-line')) && !clearPaint(s, 'text-decoration-color');
  const paintsGlyphs = (s) => !clearPaint(s, '-webkit-text-fill-color')
    || valueOf(s, 'text-shadow') !== 'none'
    || (num(valueOf(s, '-webkit-text-stroke-width'), 1) > 0 && !clearPaint(s, '-webkit-text-stroke-color'))
    || (!['', 'none'].includes(valueOf(s, 'text-emphasis-style')) && !clearPaint(s, 'text-emphasis-color'))
    || decorates(s);
  // For a pseudo-element it does not support, a browser returns nothing or the style of the element: without the marker
  // of the hiding sheet the answer says nothing about the pseudo-element.
  const pseudoPaints = (el, pseudo) => {
    const s = getComputedStyle(el, pseudo);
    return valueOf(s, '--uv-a11y-hide') !== '1' || paintsGlyphs(s);
  };
  const isField = (el) => upper(el) === 'SELECT' || upper(el) === 'TEXTAREA' || (upper(el) === 'INPUT' && !NO_TEXT_INPUT.has((el.type || '').toLowerCase()));
  // SVG text is painted by `fill` and `stroke`, which the sheet does not change. HTML in <foreignObject> is not SVG.
  const isSvg = (el) => el.namespaceURI === 'http://www.w3.org/2000/svg';
  const hasText = (el) => Array.from(el.childNodes).some((n) => n.nodeType === 3 && n.data.trim() !== '');
  // Text of the element itself (own text, field value or placeholder, generated content) that is still painted.
  const stillPaints = (el) => {
    for (const pseudo of ['::before', '::after']) {
      const s = getComputedStyle(el, pseudo);
      if (!['', 'none', 'normal', '""'].includes(s.content) && s.display !== 'none' && paintsGlyphs(s)) return true;
    }
    const s = getComputedStyle(el);
    if (s.visibility !== 'visible') return false;
    if (isField(el)) {
      const filled = upper(el) === 'SELECT' || el.value !== '';
      if (!filled && (el.getAttribute('placeholder') || '').trim() === '') return false;
      return !clearPaint(s, 'caret-color') || (filled ? paintsGlyphs(s) : pseudoPaints(el, '::placeholder'));
    }
    return hasText(el) && (isSvg(el) || paintsGlyphs(s));
  };
  // What reaches into the text from the element and its ancestors: decorations, the first line and the first letter.
  const FIRST_PSEUDO_DISPLAY = new Set(['block', 'inline-block', 'list-item', 'table-cell', 'table-caption', 'flow-root']);
  const paintsAround = (n) => {
    const s = getComputedStyle(n);
    return decorates(s) || (!isField(n) && FIRST_PSEUDO_DISPLAY.has(s.display) && (pseudoPaints(n, '::first-line') || pseudoPaints(n, '::first-letter')));
  };
  const above = new Map(); // answered once per element: many texts share their ancestors
  const paintedFromAbove = (n, depth = 0) => {
    if (!n || n.nodeType !== 1 || depth >= 500) return false;
    if (!above.has(n)) above.set(n, paintsAround(n) || paintedFromAbove(flatUp(n), depth + 1));
    return above.get(n);
  };
  const NO_PAINT = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEMPLATE', 'TITLE']);
  const overlap = (a, b) => a.left < b.left + b.width - 0.5 && b.left < a.left + a.width - 0.5 && a.top < b.top + b.height - 0.5 && b.top < a.top + a.height - 0.5;
  // Indexes (of the collected texts) whose text is verified hidden: neither the element, nor what it inherits from
  // above, nor anything still painted over its rectangles. Everything not listed is not measured.
  const textHidden = (indexes) => {
    const painting = new Set();
    for (const root of deepRoots()) {
      for (const el of root.querySelectorAll('*')) if (!NO_PAINT.has(upper(el)) && stillPaints(el)) painting.add(el);
    }
    const boxes = Array.from(painting).flatMap((el) => [...el.getClientRects(), ...textRects(el)]);
    return indexes.filter((i) => {
      const it = (store.contrast || [])[i];
      if (!it || !it.el.isConnected || isSvg(it.el) || painting.has(it.el) || paintedFromAbove(it.el)) return false;
      const rects = it.kind === 'text' ? textRects(it.el) : contentBox(it.el, getComputedStyle(it.el));
      return !rects.some((r) => boxes.some((b) => overlap(r, b)));
    });
  };

  switch (args.op) {
    case 'hideText':
      return hideText(args.css);
    case 'showText':
      return showText(args.css);
    case 'textHidden':
      return textHidden(args.indexes);
    case 'validate':
      return args.selectors.map((s) => typeof s === 'string' && trySelector(s) !== null);
    case 'settle': {
      // Fonts, then one pass over the whole document (lazy images load when they come into view), then every image decoded.
      if (document.fonts && document.fonts.ready) await document.fonts.ready;
      const vw = globalThis.innerWidth;
      const vh = globalThis.innerHeight;
      const docH = () => Math.max(document.documentElement.scrollHeight, document.body ? document.body.scrollHeight : 0, vh);
      const pause = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
      for (let y = 0, steps = 0; y < docH() && steps < 200; y += vh, steps++) {
        jump(0, y);
        await pause(30);
      }
      jump(0, 0);
      // A lazy image whose load did not start during the pass (the browser decides it asynchronously) is not loaded when decode() is
      // asked: decode() then rejects at once and the screenshot misses the image. Such an image is made eager and awaited by `load`/`error`.
      const images = Array.from(document.images);
      for (const i of images) if (!i.complete && i.loading === 'lazy') i.loading = 'eager';
      const loaded = images.map((i) => (i.complete ? undefined : new Promise((resolve) => {
        i.addEventListener('load', resolve, { once: true });
        i.addEventListener('error', resolve, { once: true });
      })));
      const within = (work, ms) => { let id; return Promise.race([work, new Promise((resolve) => { id = setTimeout(resolve, ms); })]).then(() => clearTimeout(id)); };
      await within(Promise.all(loaded), 5000);
      // an image that is still not loaded after the wait would only make decode() wait again (up to 5 s more), so it is not decoded
      await within(Promise.all(images.filter((i) => i.complete).map((i) => (i.decode ? i.decode().catch(() => undefined) : undefined))), 5000);
      return documentSize();
    }
    case 'recheck': {
      // After the screenshot: did the document or a sampled rectangle move (late content, scripts)?
      let shifted = 0;
      if (args.set === 'nonText') {
        for (const it of store.nonText || []) {
          const now = it.el.isConnected ? boxOf(it.el) : null;
          if (!now || ['x', 'y', 'width', 'height'].some((k) => Math.abs(now[k] - it.box[k]) > 0.01) || !looksAlike(it.look, lookOf(it.el, 'nonText'))) shifted += 1;
        }
        return { ...documentSize(), shifted };
      }
      for (const it of store.contrast || []) {
        // a node that left the document has no rectangle
        const rs = !it.el.isConnected ? [] : textBoxes(it.el, it.kind);
        // Their number and every sampled one (docRects cuts both lists alike). Not painted then and not now: no shift.
        if (rs.length !== it.count || docRects(rs).some((r, i) => r.some((v, k) => Math.abs(v - it.rects[i][k]) > 1))
          || (it.el.isConnected && !looksAlike(it.look, lookOf(it.el, it.kind)))) shifted += 1;
      }
      // a drawn text that was not there when the texts were collected appeared in between
      if (store.contrastSeen) for (const { el, kind } of textElements()) if (!store.contrastSeen.has(el) && textDrawn(el, kind)) shifted += 1;
      return { height: documentSize().height, shifted };
    }
    case 'collect': {
      jump(0, 0);
      const held = args.hold === true ? holdAnimations() : 0;
      try {
        const out = { held, frames: document.querySelectorAll('iframe, frame').length, dir: getComputedStyle(document.body || document.documentElement).direction };
        if (args.want.targets) out.targets = collectTargets(args.limits.targets);
        if (args.want.contrast) out.contrast = collectContrast(args.limits.contrast);
        deepRoots();
        out.closedShadowGuess = rootsInfo.closedGuess;
        out.openShadowRoots = rootsInfo.roots.length - 1;
        // a cancelled animation may have stretched the document: the size that `settle` read is not the size that will be compared
        if (held > 0) out.docSize = documentSize();
        return out;
      } catch (e) {
        releaseAnimations();
        throw e;
      }
    }
    case 'releaseAnimations':
      return releaseAnimations();
    case 'nonText':
      return collectNonText(args.limit);
    case 'resetFocus':
      if (document.activeElement && document.activeElement.blur) document.activeElement.blur();
      jump(0, 0);
      store.walk = { nodes: tabNodes(), focused: new Set() };
      return true;
    case 'active':
      return activeInfo();
    case 'tabChanged': {
      // Did a node of the collected targets, of the walk's snapshot or one that had the focus leave the document?
      // Without a snapshot the document itself was replaced.
      const gone = (n) => !n.isConnected || Boolean(n.ownerDocument && n.ownerDocument.defaultView === null);
      const walk = store.walk;
      return { changed: !walk || [...(store.targets || []), ...walk.nodes, ...walk.focused].some(gone) };
    }
    case 'blur':
      store.last = document.activeElement;
      if (store.last && store.last.blur) store.last.blur();
      return true;
    case 'refocus':
      if (store.last && store.last.isConnected && store.last.focus) store.last.focus({ preventScroll: true });
      store.last = null;
      return true;
    case 'reveal': {
      const found = typeof args.selector === 'string' ? trySelector(args.selector) : null;
      const el = found && found.list[0];
      if (!el) return { found: false };
      el.scrollIntoView({ block: 'center', inline: 'center', behavior: 'instant' });
      const r = el.getBoundingClientRect();
      const hit = document.elementFromPoint(Math.min(Math.max(r.left + r.width / 2, 0), globalThis.innerWidth - 1), Math.min(Math.max(r.top + r.height / 2, 0), globalThis.innerHeight - 1));
      return { found: true, ...describe(el), covered: !hit || !isRelated(hit, el), vr: { x: r.left, y: r.top, width: r.width, height: r.height } };
    }
    default:
      throw new Error('unknown page operation');
  }
}

// The fixed text of the page script (what Playwright sends); used by tests to check that no configuration data is spliced in.
export const PAGE_SCRIPT = String(pageScript);

const callPage = (page, args) => page.evaluate(pageScript, args);

// ---------------------------------------------------------------------------------------------------------------
// Part 2: pure helpers (no browser)
// ---------------------------------------------------------------------------------------------------------------

export function selectorOf(raw, suffix = '') {
  return capSelector(cleanText(`${reportSelector(raw)}${suffix}`, 1000000));
}

// Path shown in the report: a file URL below the configuration directory becomes "<config-dir>/...".
export function displayUrl(url, configDir) {
  const base = pathToFileURL(configDir).href.replace(/\/+$/, '');
  const text = String(url);
  return text === base || text.startsWith(`${base}/`) ? `<config-dir>${text.slice(base.length)}` : text;
}

// ----- contrast -----

// Precedence: EXEMPT (not rendered, inactive), then UNVERIFIED reasons. Returns {} when the element can be measured.
export function classifyContrastRaw(raw) {
  if (raw.hidden === true || !Array.isArray(raw.rects) || raw.rects.length === 0) return { exempt: 'not-rendered' };
  if (raw.opacity === 0) return { exempt: 'not-rendered' }; // effective alpha 0: nothing is painted
  if (raw.inactive === true) return { exempt: 'inactive' };
  const f = raw.flags || {};
  if (f.filter) return { unverified: 'filter-or-blend' };
  if (f.clipText) return { unverified: 'background-clip-text' };
  if (f.group) return { unverified: 'opacity-group-with-paint' };
  if (f.media) return { unverified: 'media-background' };
  if (raw.color === null || raw.color === undefined) return { unverified: 'color-unconvertible' };
  if (f.important) return { unverified: 'inline-important-color' };
  if (f.autofill) return { unverified: 'autofill' };
  if (f.hit === 'occluded' || f.hit === 'clipped') return { unverified: f.hit };
  return {};
}

const clamp01 = (n) => (Number.isFinite(n) ? Math.min(1, Math.max(0, n)) : 1);

export function toContrastSample(raw, decision, pixels) {
  const sample = {
    selector: selectorOf(raw, raw.kind === 'placeholder' ? '::placeholder' : ''),
    fontSizePx: Number.isFinite(raw.fontSizePx) && raw.fontSizePx > 0 ? raw.fontSizePx : 16,
    fontWeight: Number.isFinite(raw.fontWeight) && raw.fontWeight >= 1 && raw.fontWeight <= 1000 ? raw.fontWeight : 400,
    opacity: clamp01(raw.opacity),
  };
  if (decision.exempt) return { ...sample, exempt: decision.exempt };
  if (decision.unverified) return { ...sample, unverified: decision.unverified };
  const c = raw.color;
  return { ...sample, foreground: { r: c.r, g: c.g, b: c.b, a: clamp01(c.a) }, pixels: pixels || [] };
}

export function contrastFinding(r) {
  const base = { rule: 'contrast', selector: r.selector, verdict: r.verdict };
  if (r.verdict === 'EXEMPT') return { ...base, reason: r.reason };
  if (r.verdict === 'UNVERIFIED') return { ...base, reason: r.reason };
  return {
    ...base,
    measured: { ratio: r.ratio, fontSizePx: r.fontSizePx, bold: r.bold, large: r.large, backgroundKind: r.backgroundKind, foreground: r.foreground, effectiveBackground: r.effectiveBackground },
    required: r.required,
    ...(r.notes && r.notes.length ? { note: r.notes.join(', ') } : {}),
  };
}

// Sample points inside the text rectangles ([x, y, w, h] in document pixels): a regular grid of at most `cap` points,
// flat [x0, y0, x1, y1, ...]; every rectangle gets at least its centre.
export function gridPoints(rects, cap = MAX_POINTS_PER_ELEMENT) {
  const list = (rects || []).filter((r) => r[2] > 0 && r[3] > 0);
  const area = list.reduce((s, r) => s + r[2] * r[3], 0);
  const step = Math.max(1, Math.ceil(Math.sqrt(area / Math.max(1, cap))));
  const out = [];
  for (const r of list) {
    const x1 = r[0] + r[2];
    const y1 = r[1] + r[3];
    let any = false;
    for (let y = Math.floor(r[1]); y < y1 && out.length < cap * 2; y += step) {
      for (let x = Math.floor(r[0]); x < x1 && out.length < cap * 2; x += step) {
        out.push(x, y);
        any = true;
      }
    }
    if (!any && out.length < cap * 2) out.push(Math.floor(r[0] + r[2] / 2), Math.floor(r[1] + r[3] / 2));
  }
  return out;
}

// Whole-page screenshot plan. Up to 16000 px high: one shot; above: clips of 4000 px; beyond the limits: not measurable.
export function planClips({ width, height }) {
  if (!(width > 0) || !(height > 0)) return { ok: false, reason: 'page-too-tall' };
  if (height > MAX_PAGE_PX || width > MAX_PAGE_WIDTH_PX || width * height > MAX_PAGE_PIXELS) return { ok: false, reason: 'page-too-tall' };
  const w = Math.ceil(width);
  const h = Math.ceil(height);
  if (h <= SINGLE_SHOT_MAX_PX) return { ok: true, chunked: false, clips: [{ x: 0, y: 0, width: w, height: h }] };
  const clips = [];
  for (let y = 0; y < h; y += CHUNK_PX) clips.push({ x: 0, y, width: w, height: Math.min(CHUNK_PX, h - y) });
  return { ok: true, chunked: true, clips };
}

// img: { width, height, data } decoded PNG whose top-left corner is the document point (clip.x, clip.y).
export function gatherPixels(img, clip, points, out) {
  for (let k = 0; k + 1 < points.length; k += 2) {
    const x = points[k] - clip.x;
    const y = points[k + 1] - clip.y;
    if (x < 0 || y < 0 || x >= img.width || y >= img.height) continue;
    const o = (y * img.width + x) * 4;
    out.push([img.data[o], img.data[o + 1], img.data[o + 2]]);
  }
}

// ----- targets -----

export function toTargetItem(raw) {
  return {
    selector: selectorOf(raw),
    uid: raw.key,
    box: raw.box,
    rendered: true,
    display: raw.display,
    parentHasText: raw.parentHasText === true,
    userAgent: raw.userAgent === true,
    labelBox: raw.labelBox || null,
    ...(raw.pair !== undefined && raw.pair !== null ? { pair: raw.pair } : {}),
  };
}

export function targetFinding(r) {
  const base = { rule: 'target-size', selector: r.selector, verdict: r.verdict, measured: { widthPx: r.widthPx, heightPx: r.heightPx } };
  if (r.verdict === 'EXEMPT') return { ...base, reason: r.reason };
  if (r.verdict === 'FAIL') return { ...base, required: r.required };
  return r.exception ? { ...base, exception: r.exception, note: r.note } : base;
}

// Selectors that identify more than one DIFFERENT element (by the page-assigned key).
export function selectorCollisions(raws) {
  const owner = new Map();
  const bad = new Set();
  for (const raw of raws || []) {
    const sel = selectorOf(raw);
    if (owner.has(sel) && owner.get(sel) !== raw.key) bad.add(sel);
    else owner.set(sel, raw.key);
  }
  return [...bad];
}

export function targetFindings(raws) {
  return evaluateTargets((raws || []).map(toTargetItem)).map(targetFinding);
}

export function toCandidate(raw) {
  return {
    key: raw.key, selector: selectorOf(raw), tabindex: raw.tabindex ?? null, disabled: raw.disabled === true, inert: raw.inert === true,
    inClosedDetails: raw.inClosedDetails === true, hidden: raw.focusable === false, inModal: raw.inModal === true, radioGroup: raw.radioGroup || null, radioChecked: raw.radioChecked === true,
  };
}

// ----- Tab sequence and focus -----

export function toTabStep(info) {
  if (info.kind === 'body' || info.kind === 'outside') return { key: info.kind, kind: info.kind, selector: info.kind };
  return { key: info.key, kind: 'element', selector: selectorOf(info), tabindex: info.tabindex ?? null, box: info.box || null, inDocument: info.inDocument !== false, inModal: info.inModal === true };
}

// The recording stops when the pure analysis finds an end (wrap, body, outside, trap, cycle) or the stop limit.
export function tabRecordingDone(raw, maxStops) {
  const s = sequenceEnd(raw, { maxStops });
  return s.end !== 'limit' || s.steps.length >= maxStops;
}

// Clip of the element rectangle (viewport pixels) grown by `pad`, clamped to the viewport; null when nothing is left.
export function focusClip(vr, viewport, pad = FOCUS_PAD_PX) {
  if (!vr) return null;
  const x0 = Math.max(0, Math.floor(vr.x - pad));
  const y0 = Math.max(0, Math.floor(vr.y - pad));
  const x1 = Math.min(viewport.width, Math.ceil(vr.x + vr.width + pad));
  const y1 = Math.min(viewport.height, Math.ceil(vr.y + vr.height + pad));
  return x1 > x0 && y1 > y0 ? { x: x0, y: y0, width: x1 - x0, height: y1 - y0 } : null;
}

// A pointer position in the viewport corner farthest from the clip.
export function parkPoint(clip, viewport) {
  return { x: clip.x + clip.width / 2 > viewport.width / 2 ? 1 : viewport.width - 1, y: clip.y + clip.height / 2 > viewport.height / 2 ? 1 : viewport.height - 1 };
}

// Number of different pixels between two decoded images of the same size; null when the sizes differ.
export function diffPixels(flagger, a, b) {
  if (a.width !== b.width || a.height !== b.height) return null;
  let n = 0;
  for (const f of flagger(a, b)) n += f ? 1 : 0;
  return n;
}

export function keyboardFinding(info, diffPx, minDiffPx) {
  const selector = selectorOf(info);
  if (diffPx === null) return { rule: 'focus-keyboard-indicator', verdict: 'UNVERIFIED', reason: 'clipped', selector, message: 'focus area could not be captured' };
  const r = classifyKeyboard({ diffPx, minDiffPx });
  return { ...r, selector, measured: { ...r.measured, focusVisible: info.focusVisible === true, signals: info.signals || {} } };
}

// ----- console, requests and origins -----

const MAX_MESSAGE_SOURCE = 2000;
export const stripQuery = (url) => String(url).split(/[?#]/)[0];
export const isFavicon = (url) => /^[a-z][a-z0-9+.-]*:\/\/[^/]*\/favicon\.ico$/i.test(stripQuery(url));

// A query string or fragment of a URL inside a message can carry a token: it is replaced.
export function redactUrlQueries(text) {
  return String(text).slice(0, MAX_MESSAGE_SOURCE).replace(/(\b(?:https?|file|wss?):\/\/[^\s?#'"]*)[?#][^\s'"]*/gi, '$1?<redacted>');
}

// A file: URL must stay inside the configuration directory also after resolving symlinks.
function fileInside(url, configDir) {
  if (!/^file:/i.test(String(url))) return true;
  try {
    assertRealInside(configDir, fileURLToPath(url), nodeFs);
    return true;
  } catch {
    return false;
  }
}

// Requests to other origins are aborted; data:, blob: and about: carry no network access.
export function routeDecision(url, { configDir, allowOrigins = [] } = {}) {
  if (/^(?:data|blob|about):/i.test(String(url))) return { allow: true };
  if (checkOrigin(url, { configDir, allow: allowOrigins }).ok && fileInside(url, configDir)) return { allow: true };
  let host = 'unknown';
  try {
    host = new URL(String(url)).hostname || String(url).split(':')[0];
  } catch { /* unparsable URL */ }
  return { allow: false, host };
}

export function createBlockedTracker() {
  let count = 0;
  let hosts = new Set();
  let keys = new Set();
  return {
    // `key` (the URL) makes the same request counted once even when both the route handler and the request event see it.
    add(host, key) {
      if (key !== undefined) {
        if (keys.has(key)) return;
        keys.add(key);
      }
      count += 1;
      hosts.add(host);
    },
    reset() { count = 0; hosts = new Set(); keys = new Set(); },
    take(pageId) {
      if (count === 0) return null;
      const list = [...hosts].slice(0, 5).join(', ');
      return { code: 'blocked-origin', level: 'warning', message: `page ${pageId}: blocked ${count} request(s) to origins outside the allowed list (${list}${hosts.size > 5 ? ', ...' : ''})` };
    },
  };
}

// Collects console errors, page errors, failed requests and 4xx/5xx responses (allowed origins only: the others are aborted).
export function createConsoleCollector({ maxMessages = LIMITS.messages } = {}) {
  const seen = new Map();
  const list = [];
  let truncated = false;
  const add = (level, text) => {
    const message = redactUrlQueries(String(text).slice(0, MAX_MESSAGE_SOURCE));
    const k = `${level}|${message}`;
    if (seen.has(k)) { seen.get(k).count += 1; return; }
    if (list.length >= maxMessages) { truncated = true; return; }
    const entry = { level, message, count: 1 };
    seen.set(k, entry);
    list.push(entry);
  };
  const locationUrl = (msg) => {
    try { return msg.location().url || ''; } catch { return ''; }
  };
  return {
    onConsole(msg) {
      const type = msg.type();
      if (type !== 'error' && type !== 'warning') return;
      const text = String(msg.text());
      if (/^Failed to load resource: (?:the server responded with a status of|net::ERR_)/i.test(text) || isFavicon(locationUrl(msg))) return; // network failures are reported by the request events
      add(type === 'error' ? 'error' : 'warning', `console.${type}: ${text}`);
    },
    onPageError(err) { add('error', `pageerror: ${err && err.message ? err.message : String(err)}`); },
    onRequestFailed(req) {
      const f = req.failure();
      const reason = f && f.errorText ? f.errorText : 'failed';
      if (/ERR_BLOCKED_BY_CLIENT|ERR_ABORTED/.test(reason)) return; // our own abort or a navigation that replaced the request
      if (req.method() === 'GET' && isFavicon(req.url())) return;
      add('error', `requestfailed: ${req.method()} ${stripQuery(req.url())} (${reason})`);
    },
    onResponse(res) {
      const status = res.status();
      if (status < 400) return;
      const req = res.request();
      if (req.method() === 'GET' && isFavicon(res.url())) return;
      add('error', `http ${status}: ${req.method()} ${stripQuery(res.url())}`);
    },
    result() { return { list, truncated }; },
  };
}

export function consoleFindings({ list, truncated }) {
  const out = list.map((e) => ({
    rule: 'console', verdict: e.level === 'error' ? 'FAIL' : 'INFO', message: e.message, basis: 'best-practice', ...(e.count > 1 ? { measured: { count: e.count } } : {}),
  }));
  if (truncated) out.push({ rule: 'console', verdict: 'UNVERIFIED', reason: 'truncated', hashBasis: 'console-truncated', message: `more than ${LIMITS.messages} different messages; the rest was dropped` });
  else if (!list.some((e) => e.level === 'error')) out.push({ rule: 'console', verdict: 'PASS', hashBasis: 'console-ok', message: 'no console errors', basis: 'best-practice' });
  return out;
}

export function makeRouteHandler({ configDir, allowOrigins = [], blocked }) {
  return async (route) => {
    const d = routeDecision(route.request().url(), { configDir, allowOrigins });
    try {
      if (d.allow) await route.continue();
      else {
        blocked.add(d.host, route.request().url());
        await route.abort('blockedbyclient');
      }
    } catch { /* the page may already be closed */ }
  };
}

// With `policy` ({ configDir, allowOrigins, blocked }) every request event is also checked: a redirect hop that the route
// handler did not see still counts as blocked-origin (and its failure is not reported as a page error).
export function attachCollector(page, collector, policy = null) {
  if (policy) {
    page.on('request', (r) => {
      const d = routeDecision(r.url(), policy);
      if (!d.allow) policy.blocked.add(d.host, r.url());
    });
  }
  page.on('console', (m) => collector.onConsole(m));
  page.on('pageerror', (e) => collector.onPageError(e));
  page.on('requestfailed', (r) => {
    if (policy && !routeDecision(r.url(), policy).allow) return;
    collector.onRequestFailed(r);
  });
  page.on('response', (r) => collector.onResponse(r));
  page.on('dialog', (d) => { Promise.resolve(d.dismiss()).catch(() => {}); });
}

// ---------------------------------------------------------------------------------------------------------------
// Part 3: orchestration (Playwright)
// ---------------------------------------------------------------------------------------------------------------

async function validateSelectors(page, spec, config) {
  const list = [];
  if (spec.assert) list.push(['assert', spec.assert.selector]);
  if (spec.waitFor) list.push(['waitFor', spec.waitFor]);
  if (config.focus.mouse && spec.checks.includes('focus')) config.focus.mouse.selectors.forEach((s, i) => list.push([`focus.mouse.selectors[${i}]`, s]));
  if (list.length === 0) return;
  const ok = await callPage(page, { op: 'validate', selectors: list.map((x) => x[1]) });
  const bad = list.findIndex((_, i) => !Array.isArray(ok) || ok[i] !== true);
  if (bad >= 0) throw new A11yPageError(`page "${spec.id}": invalid selector in ${list[bad][0]}`);
}

// A failed wait leaves in `warnings` whether the condition holds right after it, then the reason: the limit or an error. The state
// comes first so that the length limit of a message cuts the reason only. The verdict does not depend on either. The re-read has its
// own limit, because `page.evaluate` has none and the page may be stuck.
async function runAssertion(page, spec, warnings) {
  if (!spec.assert) return 'NONE';
  const args = { op: 'assertOk', selector: spec.assert.selector, text: spec.assert.text };
  try {
    await page.waitForFunction(waitScript, args, { timeout: ACTION_TIMEOUT_MS });
    return 'PASS';
  } catch (e) {
    const reason = e && e.name === 'TimeoutError' ? `timed out after ${ACTION_TIMEOUT_MS} ms` : `failed: ${redactUrlQueries(String((e && e.message) || e).split('\n')[0])}`;
    let timer;
    const limit = new Promise((resolve) => { timer = setTimeout(resolve, RECHECK_TIMEOUT_MS); });
    const now = await Promise.race([Promise.resolve().then(() => page.evaluate(waitScript, args)).catch(() => undefined), limit]);
    clearTimeout(timer);
    const state = now === true ? 'met' : now === false ? 'not met' : 'not readable';
    warnings.push({ code: 'assertion-wait', level: 'warning', message: `page ${spec.id}: assertion wait, condition right after it: ${state}; the wait ${reason}` });
    return 'FAIL';
  }
}

async function phaseContrast(env, raw, warnings) {
  const items = raw.items;
  const decisions = items.map(classifyContrastRaw);
  const todo = items.map((_, i) => i).filter((i) => !decisions[i].exempt && !decisions[i].unverified);
  const pixels = new Map(todo.map((i) => [i, []]));
  const findings = [];
  let tooTall = false;
  if (todo.length > 0) {
    const plan = planClips(env.docSize);
    tooTall = !plan.ok;
    if (plan.ok) {
      const hidden = await sampleHidden(env, plan, items, todo, pixels);
      // pixels of a text that was not verified hidden may show the text itself: never judged
      for (const i of todo) if (!hidden.has(i)) decisions[i] = { unverified: 'text-not-hidden' };
    }
  }
  let blocked = tooTall ? 'page-too-tall' : null;
  if (!blocked) {
    // also without a screenshot (all texts EXEMPT, none at all): a text that was not there to measure may appear
    const after = await callPage(env.page, { op: 'recheck' });
    if (after.height !== env.docSize.height || after.shifted > 0) blocked = 'layout-shift';
  }
  // How much of the painted (not EXEMPT) text got a contrast value; drawn = measured + the sum of unverified.
  const counter = { drawn: 0, measured: 0, unverified: {} };
  const missed = (reason) => { counter.unverified[reason] = (counter.unverified[reason] || 0) + 1; };
  items.forEach((it, i) => {
    if (blocked && todo.includes(i)) {
      counter.drawn += 1;
      missed(blocked);
      return;
    }
    const f = contrastFinding(measureSample(toContrastSample(it, decisions[i], pixels.get(i)), env.config.thresholds));
    if (it.rectsCut && (f.verdict === 'PASS' || f.verdict === 'FAIL')) f.note = [f.note, 'sampled'].filter(Boolean).join(', ');
    findings.push(f);
    if (f.verdict === 'EXEMPT') return;
    counter.drawn += 1;
    if (f.verdict === 'UNVERIFIED') missed(f.reason);
    else counter.measured += 1;
  });
  if (blocked === 'page-too-tall') {
    findings.push({ rule: 'contrast', verdict: 'UNVERIFIED', reason: 'page-too-tall', hashBasis: 'page-too-tall', message: 'page is too large to capture; contrast not measured' });
    warnings.push({ code: 'page-too-tall', level: 'warning', message: `page ${env.spec.id}: too large for the contrast screenshot (limits ${MAX_PAGE_PX} px height, ${MAX_PAGE_WIDTH_PX} px width, ${MAX_PAGE_PIXELS} pixels)` });
  } else if (blocked === 'layout-shift') {
    findings.push({ rule: 'contrast', verdict: 'UNVERIFIED', reason: 'layout-shift', hashBasis: 'layout-shift', message: 'the page layout changed while it was measured; contrast not trusted' });
    warnings.push({ code: 'layout-shift', level: 'warning', message: `page ${env.spec.id}: document height or text rectangles changed between measuring and the screenshot` });
  }
  if (raw.truncated) {
    findings.push({ rule: 'contrast', verdict: 'UNVERIFIED', reason: 'truncated', hashBasis: 'contrast-truncated', message: `more than ${LIMITS.contrastElements} text elements; the rest was not measured` });
    warnings.push({ code: 'contrast-truncated', level: 'warning', message: `page ${env.spec.id}: only the first ${LIMITS.contrastElements} text elements were measured` });
  } else if (!findings.some((f) => ['PASS', 'FAIL', 'UNVERIFIED'].includes(f.verdict))) {
    // nothing measured: no text at all, or only EXEMPT text (hidden, inactive, opacity 0)
    findings.push({ rule: 'contrast', verdict: 'UNVERIFIED', reason: 'no-samples', hashBasis: 'no-text', message: items.length === 0 ? 'no text elements found' : 'every text element is exempt; nothing was measured' });
  }
  if (counter.drawn > 0 && counter.measured === 0) {
    const why = Object.entries(counter.unverified).map(([reason, n]) => `${reason} ${n}`).join(', ');
    warnings.push({ code: 'contrast-nothing-measured', level: 'warning', message: `page ${env.spec.id}: ${counter.drawn} drawn text element(s), contrast of none was measured (${why})` });
  }
  return { findings, counter };
}

// The hiding sheet is in the page only for the screenshot and the check of its effect: it is removed even after an
// error, before the layout re-check (::first-letter splits text rectangles) and before every later phase. A failed
// removal ends the page, so nothing later is measured on hidden text. Returns the indexes verified hidden.
async function sampleHidden(env, plan, items, todo, pixels) {
  let failed = false;
  try {
    await callPage(env.page, { op: 'hideText', css: HIDE_TEXT_CSS });
    await sampleClips(env, plan, items, todo, pixels);
    const seen = await callPage(env.page, { op: 'textHidden', indexes: todo });
    return new Set(Array.isArray(seen) ? seen : []);
  } catch (e) {
    failed = true;
    throw e;
  } finally {
    try {
      await callPage(env.page, { op: 'showText', css: HOLD_TRANSITIONS_CSS });
    } catch (e) {
      if (!failed) throw e; // the first error is the one to report
    }
  }
}

async function sampleClips(env, plan, items, todo, pixels) {
  const points = new Map(todo.map((i) => [i, gridPoints(items[i].rects)]));
  for (const clip of plan.clips) {
    const opts = { type: 'png', fullPage: true, animations: 'disabled', scale: 'css', timeout: SHOT_TIMEOUT_MS };
    if (plan.chunked) opts.clip = clip;
    const img = decodePng(env.imaging.PNG, await env.page.screenshot(opts));
    for (const [i, list] of points) gatherPixels(img, clip, list, pixels.get(i));
  }
}

function phaseTargets(env, raw, warnings) {
  const findings = targetFindings(raw.items);
  const clash = selectorCollisions(raw.items);
  if (clash.length > 0) warnings.push({ code: 'selector-collision', level: 'warning', message: `page ${env.spec.id}: ${clash.length} selector(s) identify more than one element; all of them were kept (exceptions by selector match every one)` });
  if (raw.truncated) {
    findings.push({ rule: 'target-size', verdict: 'UNVERIFIED', reason: 'truncated', hashBasis: 'targets-truncated', message: `more than ${LIMITS.targets} targets; the rest was not measured` });
    warnings.push({ code: 'targets-truncated', level: 'warning', message: `page ${env.spec.id}: only the first ${LIMITS.targets} targets were measured` });
  } else if (findings.length === 0) {
    findings.push({ rule: 'target-size', verdict: 'PASS', vacuous: true, hashBasis: 'no-targets', message: 'no interactive targets found' });
  }
  return findings;
}

// ----- non-text contrast (check "non-text") -----

const isRecord = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
// Page record to the candidate of the pure logic; a bad record stays bad (it becomes UNVERIFIED there).
const toNonTextCandidate = (raw) => (isRecord(raw) ? { ...raw, selector: selectorOf(raw) } : raw);
const isRect = (b) => isRecord(b) && [b.x, b.y, b.width, b.height].every(Number.isFinite) && b.width > 0 && b.height > 0;
const holds = (a, b) => a.x <= b.x && a.y <= b.y && a.x + a.width >= b.x + b.width && a.y + a.height >= b.y + b.height;

// Rectangles of OTHER components that cover parts of element i: its DOM ancestors and descendants and every box that
// contains it (a container) are not "other".
function otherRects(items, i) {
  const me = items[i];
  const out = [];
  items.forEach((other, j) => {
    if (j === i || !isRecord(other) || other.hidden !== false || !(other.opacity > 0) || !isRect(other.box)) return;
    if ((Array.isArray(me.within) && me.within.includes(j)) || (Array.isArray(other.within) && other.within.includes(i))) return;
    if (isRect(me.box) && holds(other.box, me.box)) return;
    out.push([other.box.x, other.box.y, other.box.width, other.box.height]);
  });
  return out;
}

// A sibling of a state element that is in the "off" state of the same attribute: its fill is information only. With `across`, a
// link of a list `ul > li > a` that is the current one (`aria-current` other than "false") also has its equivalent, without
// `aria-current`, under another `li` of the same list (a grandparent of its own).
function offSibling(items, i, { across = false } = {}) {
  const me = items[i];
  if (!me.parent || !isRecord(me.states)) return null;
  const on = Object.keys(me.states).filter((k) => ['true', 'mixed'].includes(me.states[k]));
  const current = across && me.tag === 'a' && typeof me.states.current === 'string' && !['', 'false'].includes(me.states.current) && isRecord(me.holder) && me.holder.tag === 'li';
  const sameList = (o) => isRecord(o.holder) && o.holder.tag === 'li' && o.holder.grand !== '' && o.holder.grand === me.holder.grand && o.holder.key !== me.holder.key;
  return items.find((o) => isRecord(o) && o !== me && o.tag === me.tag && o.hidden === false && o.opacity > 0
    && isRecord(o.flags) && !o.flags.hit && !o.flags.filter && !o.flags.media && isRecord(o.states)
    && ((o.parent === me.parent && on.some((k) => o.states[k] === 'false' || (k === 'current' && o.states[k] === null)))
      || (current && sameList(o) && (o.states.current === null || o.states.current === 'false')))) || null;
}

// Components that cover parts of a box which is not a candidate itself (the parent of element `child`): everything
// rendered except that element and what contains the box.
const covering = (items, box, child) => items.filter((o, j) => j !== child && isRecord(o) && o.hidden === false && o.opacity > 0 && isRect(o.box) && !holds(o.box, box))
  .map((o) => [o.box.x, o.box.y, o.box.width, o.box.height]);

// Pixel samples of the regions of element i. Points of one region are gathered from every clip into one sample.
function nonTextSamples(items, candidates, i, regions, shots, bounds) {
  const exclude = otherRects(items, i);
  const sample = (rects, covered = exclude) => {
    if (!rects) return null;
    const { points, total, excluded, outside } = regionPoints(rects, { exclude: covered, bounds });
    const pixels = [];
    for (const { img, clip } of shots) gatherPixels(img, clip, points, pixels);
    return { pixels, total, excluded, outside };
  };
  const out = {};
  const { component, icon } = regions;
  if (component && component.ok) {
    out.component = { band: sample(component.band), fill: sample(component.fill), ring: sample(component.ring) };
    const off = offSibling(items, i);
    const offRegions = off ? componentRegions({ box: off.box, borderWidths: visibleBorderWidths(off.borders) }) : null;
    if (offRegions && offRegions.ok) out.component.offFill = sample(offRegions.fill, otherRects(items, items.indexOf(off)));
  }
  if (icon && icon.ok) out.icon = { icon: sample(icon.icon), ring: sample(icon.ring) };
  if (regions.state) {
    const { state } = regions;
    const strips = (rects, covered) => rects?.map((r) => sample([r], covered));
    const markers = parentMarkers(candidates, i).map(({ type, colour, partial, rects, near, beside, offs }) => {
      const mine = covering(items, items[i].holder.box, i);
      return {
        type, colour, partial, region: sample(rects, mine), near: sample(near, mine), beside: strips(beside, mine),
        offs: offs.map((o) => sample(o.rects, covering(items, items[o.index].holder.box, o.index))),
      };
    });
    out.state = { ring: sample(state.ring), band: sample(state.band), near: sample(state.ring ?? regions.component.ring), beside: strips(state.beside), markers };
    // the same band of the "off" counterpart, when it has a shadow of the same kind: the band of the OWN shadow laid on the box
    // of the counterpart, so a shadow of the same colour but another geometry is not painted there and does not count as the same
    const twin = state.kind === 'band' ? offSibling(items, i, { across: true }) : null;
    const twinShape = twin && isRecord(twin.shadow) ? boxShadowShape(twin.shadow, twin.box, twin.borders) : null;
    if (twinShape && twinShape.kind === 'band') {
      const at = items.indexOf(twin);
      const mine = otherRects(items, at);
      const there = shadowRegions(boxShadowShape(items[i].shadow, twin.box, twin.borders), twin.box);
      const ringed = there.ring ?? componentRegions({ box: twin.box, borderWidths: visibleBorderWidths(twin.borders) }).ring;
      out.state.off = { colour: twinShape.colour, band: sample(there.band, mine), ...(there.beside ? { beside: strips(there.beside, mine) } : { near: sample(ringed, mine) }) };
    }
  }
  return out;
}

const NONTEXT_BLOCKED = Object.freeze({
  'page-too-tall': 'page is too large to capture; non-text contrast not measured',
  'layout-shift': 'the page layout changed while it was measured; non-text contrast not trusted',
});

// A second screenshot of the whole page WITH the text paint (icons often use currentColor), by the same clip plan and
// decoder limits as the text check. A page without candidates yields nothing here: the report adds no-samples.
async function measureNonText(env, warnings) {
  const raw = await callPage(env.page, { op: 'nonText', limit: LIMITS.nonText });
  if (!isRecord(raw) || !Array.isArray(raw.items)) throw new A11yPageError('non-text candidates could not be read');
  const items = raw.items.slice(0, LIMITS.nonText);
  const truncated = raw.truncated !== false || raw.items.length > items.length;
  const entries = items.map((item) => {
    const candidate = toNonTextCandidate(item);
    return { candidate, plan: classifyCandidate(candidate) };
  });
  const todo = entries.filter((e) => e.plan.measure.length > 0);
  const shots = [];
  let blocked = null;
  if (todo.length > 0) {
    const plan = planClips(env.docSize);
    if (!plan.ok) blocked = 'page-too-tall';
    else {
      for (const clip of plan.clips) {
        const opts = { type: 'png', fullPage: true, caret: 'hide', animations: 'disabled', scale: 'css', timeout: SHOT_TIMEOUT_MS };
        if (plan.chunked) opts.clip = clip;
        shots.push({ clip, img: decodePng(env.imaging.PNG, await env.page.screenshot(opts)) });
      }
    }
  }
  // also without a screenshot (everything was decided without pixels): what was not there to measure may appear
  if (!blocked) {
    const after = await callPage(env.page, { op: 'recheck', set: 'nonText' });
    if (!isRecord(after) || after.width !== env.docSize.width || after.height !== env.docSize.height || after.shifted !== 0) blocked = 'layout-shift';
  }
  let findings;
  if (blocked) {
    // what was decided without pixels stays; nothing measured from this screenshot is reported
    findings = entries.flatMap((e) => e.plan.findings);
    findings.push({ rule: 'non-text-contrast', verdict: 'UNVERIFIED', reason: blocked, hashBasis: `nontext-${blocked}`, message: NONTEXT_BLOCKED[blocked] });
    if (truncated) findings.push(truncatedFinding());
    warnings.push({ code: blocked, level: 'warning', message: `page ${env.spec.id}: ${NONTEXT_BLOCKED[blocked]}` });
  } else {
    // samples are read one element at a time, so only one element's pixels are held
    const candidates = entries.map((e) => e.candidate);
    const lazy = entries.map((e, i) => ({ candidate: e.candidate, get samples() { return e.plan.measure.length ? nonTextSamples(items, candidates, i, e.plan.regions, shots, env.docSize) : undefined; } }));
    findings = nonTextFindings(lazy, { thresholds: env.config.thresholds, truncated });
  }
  if (truncated) warnings.push({ code: 'nontext-truncated', level: 'warning', message: `page ${env.spec.id}: only the first ${LIMITS.nonText} non-text candidates were measured` });
  return findings;
}

// A failure of this opt-in phase is UNVERIFIED, never silence; a refusal of the PNG decoder stays an error of the run.
async function phaseNonText(env, warnings) {
  try {
    return await measureNonText(env, warnings);
  } catch (e) {
    if (e instanceof ImageLimitError) throw e;
    warnings.push({ code: 'nontext-failed', level: 'warning', message: `page ${env.spec.id}: the non-text contrast measurement failed` });
    return [{ rule: 'non-text-contrast', verdict: 'UNVERIFIED', reason: 'no-samples', hashBasis: 'nontext-failed', message: 'non-text contrast could not be measured' }];
  }
}

// Screenshots of the element area in the same scroll position: "after" with focus first, then "before", which is the
// state after blur of the same element, not the state before it got focus (blur handlers and later changes show in it).
// diffPx is null without a visible clip or when the sizes differ; images (decoded) is null only without a clip.
export async function measureFocusStep(env, info) {
  const clip = focusClip(info.vr, env.config.viewport);
  if (!clip) return { diffPx: null, images: null };
  const shot = async () => decodePng(env.imaging.PNG, await env.page.screenshot({ type: 'png', clip, caret: 'hide', animations: 'disabled', scale: 'css' }));
  const after = await shot();
  await callPage(env.page, { op: 'blur' });
  const before = await shot();
  await callPage(env.page, { op: 'refocus' });
  return { diffPx: diffPixels(env.flagger, before, after), images: { before, after } };
}

// Opt-in rules focus.contrast and focus.appearance, from the screenshots already taken for the keyboard indicator rule;
// no further page operation. Size and corner radius are those of the focused element.
function focusRuleFindings(env, info, { diffPx, images }) {
  const modes = focusRuleModes(env.config.focus);
  if (modes.contrast === 'off' && modes.appearance === 'off') return [];
  const geometry = focusGeometry(info, env.config.viewport, FOCUS_PAD_PX);
  const metrics = images && !geometry.clipped
    ? focusMetrics({ flaggerStrict: env.flagger, flaggerAA: env.flaggerAA }, images.before, images.after, geometry.box)
    : null;
  const selector = selectorOf(info);
  return classifyFocusRules({ diffPx, minDiffPx: env.config.focus.minDiffPx, modes, geometry, metrics }).map((f) => ({ ...f, selector }));
}

// One lap of Tab presses from where the focus is, until the sequence ends. `probe`: the key the previous lap started
// with; when the first press lands on it, the previous lap started at the beginning of the document (null).
async function tabLap(env, measureFocus, measured, focus, probe) {
  const maxStops = env.config.tab.maxStops;
  const raw = [];
  for (let i = 0; i < maxStops * 3; i++) {
    await env.page.keyboard.press('Tab');
    const info = await callPage(env.page, { op: 'active' });
    if (probe !== undefined && raw.length === 0 && info.key === probe) return null;
    raw.push(toTabStep(info));
    if (measureFocus && info.kind === 'element' && !measured.has(info.key)) {
      measured.add(info.key);
      const step = await measureFocusStep(env, info);
      focus.push(keyboardFinding(info, step.diffPx, env.config.focus.minDiffPx), ...focusRuleFindings(env, info, step));
    }
    if (tabRecordingDone(raw, maxStops)) break;
  }
  return raw;
}

// Focus findings of a lap whose sequence is not used still stand; a row that repeats one of the first lap is not added.
const focusRow = (f) => JSON.stringify([f.rule, f.selector, f.verdict, f.reason]);
const withNewRows = (kept, more) => {
  const have = new Set(kept.map(focusRow));
  return [...kept, ...more.filter((f) => !have.has(focusRow(f)))];
};

// The walk starts at the beginning of the document. A blur keeps the starting point of the browser (autofocus, focus() on
// load), so a lap that reaches the end of the document is followed by a second one, which starts at its beginning. The
// second lap replaces the first unless it reaches the end again without the stops of the first (then the "end" was a
// handler that dropped the focus). A lap that does not reach the end (modal, trap) is kept as it is.
async function recordTabs(env, measureFocus) {
  const maxStops = env.config.tab.maxStops;
  await callPage(env.page, { op: 'resetFocus' });
  const measured = new Set();
  const focus = [];
  const first = await tabLap(env, measureFocus, measured, focus);
  const lap = sequenceEnd(first, { maxStops });
  if (lap.end !== 'body') return { raw: first, focus };
  const more = [];
  const second = await tabLap(env, measureFocus, measured, more, lap.steps[0]?.key);
  if (second === null) return { raw: first, focus };
  const full = sequenceEnd(second, { maxStops });
  const reached = new Set(full.steps.map((s) => s.key));
  if ((full.end === 'body' || full.end === 'wrapped') && !lap.steps.every((s) => reached.has(s.key))) return { raw: first, focus: withNewRows(focus, more) };
  return { raw: second, focus: [...focus, ...more] };
}

async function domChanged(env) {
  const r = await callPage(env.page, { op: 'tabChanged' });
  return Boolean(r && r.changed === true);
}

// Nodes of targets or of the focus that disappear during the walk (a redraw) make the targets and the whole walk be taken
// once more; when that happens again, the rules that depend on the walk can not fail (UNVERIFIED dom-changed).
async function phaseKeyboard(env, targets, dir, want, warnings) {
  let candidates = targets;
  let direction = dir;
  let walk = await recordTabs(env, want.focus);
  let changed = await domChanged(env);
  if (changed) {
    const again = await callPage(env.page, { op: 'collect', want: { targets: true }, limits: { targets: LIMITS.targets } });
    candidates = again.targets.items;
    direction = again.dir;
    walk = await recordTabs(env, want.focus);
    changed = await domChanged(env);
  }
  const { raw, focus } = walk;
  const findings = [...focus];
  const result = { findings, sequence: undefined };
  const unsettled = (rule, message) => ({ rule, verdict: 'UNVERIFIED', reason: 'dom-changed', hashBasis: 'dom-changed', message });
  if (want.focus && focus.length === 0) {
    findings.push(changed
      ? unsettled('focus-keyboard-indicator', 'the page kept replacing elements during the Tab walk; no focus indicator was measured')
      : { rule: 'focus-keyboard-indicator', verdict: 'PASS', vacuous: true, hashBasis: 'no-focusable', message: 'no focusable elements reached by Tab' });
  }
  if (want.tabOrder) {
    const a = analyzeTab({ raw, candidates: candidates.map(toCandidate), options: { maxStops: env.config.tab.maxStops, positiveTabindex: env.config.tab.positiveTabindex, order: env.config.order, dir: direction, domChanged: changed } });
    findings.push(...a.findings);
    warnings.push(...a.warnings.map((w) => ({ ...w, message: `page ${env.spec.id}: ${w.message}` })));
    warnings.push({ code: 'tab-end', level: 'info', message: `page ${env.spec.id}: Tab sequence ended by ${a.end} after ${a.sequence.length} stop(s)` });
    if (!a.findings.some((f) => f.rule === 'tab-trap' || f.rule === 'tab-unreachable')) {
      findings.push(changed && a.sequence.length === 0
        ? unsettled('tab-unreachable', 'the page kept replacing elements during the Tab walk; reachability not verified')
        : { rule: 'tab-unreachable', verdict: 'PASS', vacuous: a.sequence.length === 0, hashBasis: 'tab-ok', message: `all expected targets reached by Tab (${a.sequence.length} stop(s))`, basis: 'best-practice' });
    }
    result.sequence = a.sequence;
  }
  return result;
}

// Mouse focus (opt-in, explicit selectors): scroll to the element, screenshot, click, screenshot; the page is reloaded after each click.
async function phaseMouse(env, warnings) {
  const { mode, selectors } = env.config.focus.mouse;
  const findings = [];
  for (const selector of selectors) {
    await gotoPage(env.page, env.spec);
    const info = await callPage(env.page, { op: 'reveal', selector });
    if (!info || info.found !== true) {
      findings.push({ rule: 'focus-mouse-ring', verdict: 'UNVERIFIED', reason: 'no-samples', hashBasis: `mouse-missing:${selector}`, message: 'configured mouse selector matched no element' });
      continue;
    }
    if (info.covered === true) {
      warnings.push({ code: 'mouse-occluded', level: 'warning', message: `page ${env.spec.id}: a configured mouse target is covered by another element and was not clicked` });
      findings.push({ rule: 'focus-mouse-ring', verdict: 'UNVERIFIED', reason: 'occluded', selector: selectorOf(info), message: 'mouse target covered by another element; not clicked' });
      continue;
    }
    const clip = focusClip(info.vr, env.config.viewport);
    const urlBefore = env.page.url();
    let diffPx = null;
    let failed = false;
    if (clip) {
      // A click can start a navigation that is aborted (error page): then no screenshot is possible. That is not an error
      // of the run: the selector is reported as UNVERIFIED (mouse-capture-failed) and the page is reloaded for the next one.
      try {
        const shot = async () => decodePng(env.imaging.PNG, await env.page.screenshot({ type: 'png', clip, caret: 'hide', animations: 'disabled', scale: 'css' }));
        const before = await shot();
        await env.page.mouse.click(info.vr.x + info.vr.width / 2, info.vr.y + info.vr.height / 2);
        for (const p of env.context.pages()) if (p !== env.page && p !== env.loginPage) await p.close(); // popups of the click
        const park = parkPoint(clip, env.config.viewport);
        await env.page.mouse.move(park.x, park.y); // move the pointer away so :hover does not distort the "after" shot
        if (env.page.url() === urlBefore) diffPx = diffPixels(env.flagger, before, await shot());
      } catch (e) {
        if (e instanceof ImageLimitError) throw e; // odmowa dekodera PNG to kod 2, nie UNVERIFIED mouse-capture-failed
        failed = true;
      }
    }
    const sel = selectorOf(info);
    if (diffPx === null) findings.push({ rule: 'focus-mouse-ring', verdict: 'UNVERIFIED', reason: failed ? 'mouse-capture-failed' : 'clipped', selector: sel, message: failed ? 'the page could not be captured after the click (navigation blocked or failed)' : 'mouse focus ring could not be measured (no visible area or the click navigated)' });
    else findings.push({ ...classifyMouse({ mode, diffPx, minDiffPx: env.config.focus.minDiffPx }), selector: sel });
  }
  return findings;
}

// `loaded` runs after the navigation and before the wait: a syntax error of a selector is reported as such, not as a timeout.
// When `loaded` returns true the page is left without the wait and gotoPage returns true (the caller abandons the tab).
async function gotoPage(page, spec, loaded = null) {
  try {
    await page.goto(spec.url, { waitUntil: 'load', timeout: NAV_TIMEOUT_MS });
  } catch {
    throw new A11yPageError(`page "${spec.id}": navigation failed or timed out`);
  }
  if (loaded && await loaded()) return true;
  if (spec.waitFor) {
    try {
      await page.waitForFunction(waitScript, { op: 'visible', selector: spec.waitFor }, { timeout: ACTION_TIMEOUT_MS });
    } catch {
      throw new A11yPageError(`page "${spec.id}": waitFor element not visible in time`);
    }
  }
}

// A "measured" content check means at least one PASS or FAIL finding of contrast, non-text, target-size, focus or tab-order that is not
// vacuous (a check that found nothing to measure). Console alone does NOT count: with default checks a page where no content
// check measured anything is UNVERIFIED, so an empty or fully exempt page never gets a PASS from the console check.
// Vacuous findings stay PASS (with a note) only when some content check measured something; otherwise they become no-samples.
export function settleVacuous(findings) {
  const measured = findings.some((f) => !f.vacuous && (f.verdict === 'PASS' || f.verdict === 'FAIL'));
  return findings.map(({ vacuous, ...f }) => (vacuous && !measured ? { ...f, verdict: 'UNVERIFIED', reason: 'no-samples' } : f));
}

// runPage result when the page does not see the login session: the caller opens it again in a new tab.
const NEW_TAB = Symbol('new tab');

async function runPage(env) {
  const { page, spec, config } = env;
  const has = (c) => spec.checks.includes(c);
  const warnings = [];
  // the login keys are checked before the waitFor: in a tab that does not see the login the signed-in view never shows
  const abandoned = await gotoPage(page, spec, async () => {
    await validateSelectors(page, spec, config);
    return Boolean(env.storageCheck && await env.storageCheck());
  });
  if (abandoned) return NEW_TAB;
  const result = { id: spec.id, url: displayUrl(spec.url, env.configDir), assertion: await runAssertion(page, spec, warnings), checks: spec.checks, findings: [], warnings };
  if (result.assertion === 'FAIL') return result;
  const want = { contrast: has('contrast'), targets: has('target-size') || has('tab-order') };
  const nonText = has('non-text');
  const measures = want.contrast || want.targets || nonText;
  if (measures) env.docSize = await callPage(page, { op: 'settle' });
  // From the collection to the last re-check the infinite animations of the page are cancelled (the screenshot cancels them anyway,
  // so this is the state it shows): `collect` does it when a phase compares a screenshot (`hold`) and reports how many (`held`).
  // They are restored at the end, also after an error or when the answer of `collect` was lost; the Tab and focus phases see the
  // page running, so the `collect` of a redrawn page there does not hold them again.
  const hold = want.contrast || nonText;
  let raw = null; // stays null when the answer of `collect` was lost
  try {
    raw = measures ? await callPage(page, { op: 'collect', hold, want, limits: { contrast: LIMITS.contrastElements, targets: LIMITS.targets } }) : {};
    if (raw.docSize) env.docSize = raw.docSize;
    if (raw.frames > 0) warnings.push({ code: 'frames-not-audited', level: 'warning', message: `page ${spec.id}: ${raw.frames} frame(s): their content is not measured for contrast and target size (Tab does go through same-origin frames)` });
    if (raw.closedShadowGuess > 0) warnings.push({ code: 'shadow-not-audited', level: 'warning', message: `page ${spec.id}: ${raw.closedShadowGuess} custom element(s) without readable content (closed shadow DOM is not audited; ${raw.openShadowRoots || 0} open shadow root(s) were)` });
    if (want.contrast) {
      const contrast = await phaseContrast(env, raw.contrast, warnings);
      result.findings.push(...contrast.findings);
      result.contrast = contrast.counter;
    }
    if (has('target-size')) result.findings.push(...phaseTargets(env, raw.targets, warnings));
    if (nonText) result.findings.push(...await phaseNonText(env, warnings)); // before the keyboard phase moves the focus
  } finally {
    if (hold && (raw === null || raw.held > 0)) await callPage(page, { op: 'releaseAnimations' }).catch(() => undefined);
  }
  if (has('focus') || has('tab-order')) {
    const k = await phaseKeyboard(env, raw.targets ? raw.targets.items : [], raw.dir, { focus: has('focus'), tabOrder: has('tab-order') }, warnings);
    result.findings.push(...k.findings);
    if (k.sequence) result.sequence = k.sequence;
  }
  if (has('focus') && config.focus.mouse) result.findings.push(...await phaseMouse(env, warnings));
  result.findings = settleVacuous(result.findings);
  if (has('console')) result.findings.push(...consoleFindings(env.collector.result()));
  const blocked = env.blocked.take(spec.id);
  if (blocked) warnings.push(blocked);
  return result;
}

// One browser context per run (login once, cookies shared by the pages); every request is checked against the origin policy.
export function createA11yRunner({ browser, imaging, config, configDir, allowOrigins = [], env = {} }) {
  const blocked = createBlockedTracker();
  const flagger = makePixelmatchFlagger(imaging.pixelmatch, { threshold: PIXEL_THRESHOLD });
  // Counts antialiased pixels too; for the focus indicator area.
  const flaggerAA = makePixelmatchFlagger(imaging.pixelmatch, { threshold: PIXEL_THRESHOLD, includeAA: true });
  let context = null;
  let loginPage = null;
  let loginStorage = null; // key names the login left in localStorage (login-storage.mjs)
  const gate = (url) => {
    const v = checkOrigin(url, { configDir, allow: allowOrigins });
    if (!v.ok || !fileInside(url, configDir)) throw new A11yPageError(`origin not allowed: ${v.ok ? 'file URL outside config directory' : v.reason}`);
  };
  const ensureContext = async () => {
    if (context) return context;
    const { width, height } = config.viewport;
    context = await browser.newContext({ viewport: { width, height }, deviceScaleFactor: 1, reducedMotion: 'reduce', colorScheme: 'light', serviceWorkers: 'block', acceptDownloads: false });
    context.setDefaultTimeout(ACTION_TIMEOUT_MS);
    await context.route(/.*/, makeRouteHandler({ configDir, allowOrigins, blocked }));
    return context;
  };
  return {
    async login() {
      if (!config.login) return;
      gate(config.login.url);
      const page = await (await ensureContext()).newPage();
      // The login page stays open until the context closes: closing it right after the last step ends its renderer, and what the
      // application just stored (localStorage) or still sends may never reach the pages that follow.
      try {
        await page.goto(config.login.url, { waitUntil: 'load', timeout: NAV_TIMEOUT_MS });
      } catch {
        throw new A11yPageError('login page: navigation failed or timed out');
      }
      await runLoginSteps({ page, login: config.login, env, actionTimeoutMs: ACTION_TIMEOUT_MS, loadTimeoutMs: ACTION_TIMEOUT_MS });
      // From here on the page only lives: its requests stay under the origin policy, but are not warnings of an audited page.
      // A route of a page takes precedence over the route of the context.
      await page.route(/.*/, makeRouteHandler({ configDir, allowOrigins, blocked: { add() {} } }));
      loginPage = page;
      loginStorage = await takeSnapshot(page);
    },
    async auditPage(spec) {
      gate(spec.url);
      const ctx = await ensureContext();
      // A page that does not see the login session is opened again in a new tab (login-storage.mjs); its console and blocked
      // requests are dropped with it.
      const notes = [];
      for (let attempt = 1; ; attempt += 1) {
        const page = await ctx.newPage();
        const collector = createConsoleCollector();
        blocked.reset();
        attachCollector(page, collector, { configDir, allowOrigins, blocked });
        const storageCheck = loginStorage ? () => needsNewTab({ page, snapshot: loginStorage, pageId: spec.id, attempt, notes }) : null;
        try {
          const result = await runPage({ page, context: ctx, loginPage, spec, config, configDir, imaging, flagger, flaggerAA, collector, blocked, storageCheck });
          if (result === NEW_TAB) continue;
          result.warnings.unshift(...notes);
          return result;
        } catch (e) {
          // the error says why the page may have failed (no key names: the warnings of the page are lost with the error)
          if (e instanceof A11yPageError && notes.length) {
            throw new A11yPageError(`${e.message} (the page did not see some keys stored by the login)`);
          }
          throw e;
        } finally {
          await page.close();
        }
      }
    },
    async close() {
      if (!context) return;
      const c = context;
      context = null;
      loginPage = null;
      loginStorage = null;
      await c.close();
    },
  };
}
