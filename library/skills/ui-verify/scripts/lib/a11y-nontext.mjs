// Non-text contrast (WCAG 1.4.11): pixel regions of a component or an icon and the verdict from their colours.
// Pure logic: no browser, no files. Rectangles are [x, y, width, height] in document CSS pixels (screenshot scale 1).
// Findings of the measurement functions carry no selector (candidateFindings adds it); an UNVERIFIED one carries no
// `measured`, so its key names no kind.
// Anything that can not be measured reliably is UNVERIFIED, never PASS.
import { NON_TEXT_MIN_RATIO, SOLID_SPREAD, backgroundKindOf, contrastRatio, dominantColor, worstRatio } from './a11y-contrast.mjs';
import { LIMITS, NONTEXT_RULE, SchemaError } from './a11y-schema.mjs';
import { sameColor } from './color.mjs';

export const RING_PX = 2;
export const FILL_MARGIN_PX = 2;
export const MIN_REGION_PIXELS = 8;
export const MIN_RING_FRACTION = 0.5; // share of the outer ring that must be neither covered nor off the page
export const MIN_DOMINANT_SHARE = 0.25; // below it the "dominant colour" of a band, fill or glyph says nothing
export const MAX_REGION_POINTS = 4096;
export const INSET_BESIDE_PX = 2; // the strip beside an inset stripe that is its neighbour
export const PAINT_TOLERANCE = 4; // per channel: how far the seen colour of a shadow or parent paint may be from the computed one
export const MAX_OFF_PARENTS = 8;

const SIDES = Object.freeze(['top', 'right', 'bottom', 'left']);
const isNum = (v) => typeof v === 'number' && Number.isFinite(v);

// ---------- geometry ----------

// sides: { top: { width, style }, ... } from computed style. A side makes a band only when its style is visible and it
// is at least 1 px wide.
export function visibleBorderWidths(sides) {
  return Object.fromEntries(SIDES.map((s) => {
    const { width, style } = sides?.[s] || {};
    return [s, isNum(width) && width >= 1 && style !== 'none' && style !== 'hidden' ? width : 0];
  }));
}

const isBox = (b) => Boolean(b) && [b.x, b.y, b.width, b.height].every(isNum) && b.width > 0 && b.height > 0;
const degenerate = () => ({ ok: false, reason: 'shape-unknown' });

function ringAround({ x, y, width, height }) {
  const r = RING_PX;
  return [[x - r, y - r, width + 2 * r, r], [x - r, y + height, width + 2 * r, r], [x - r, y, r, height], [x + width, y, r, height]];
}

// box: border box { x, y, width, height }; borderWidths: visible widths per side (see visibleBorderWidths).
// band: strips of the border (null without a visible side); fill: the inside without the band and a 2 px margin;
// ring: 2 px outside the border box.
export function componentRegions({ box, borderWidths } = {}) {
  if (!isBox(box) || !borderWidths || !SIDES.every((s) => isNum(borderWidths[s]) && borderWidths[s] >= 0)) return degenerate();
  const { x, y, width, height } = box;
  const { top, right, bottom, left } = borderWidths;
  const m = FILL_MARGIN_PX;
  const fill = [x + left + m, y + top + m, width - left - right - 2 * m, height - top - bottom - 2 * m];
  if (!(fill[2] > 0 && fill[3] > 0)) return degenerate();
  const inner = height - top - bottom;
  const band = [[x, y, width, top], [x, y + height - bottom, width, bottom], [x, y + top, left, inner], [x + width - right, y + top, right, inner]]
    .filter((r) => r[2] > 0 && r[3] > 0);
  return { ok: true, band: band.length ? band : null, fill: [fill], ring: ringAround(box) };
}

// The band is made of rectangles. When the straight parts of the sides are less than half of the rectangle's perimeter
// (or the radius is unknown, null), those rectangles do not describe the outline.
function roundedForMeasurement({ width, height }, radius) {
  if (radius === null) return true;
  const r = Math.min(radius, width / 2, height / 2);
  return 2 * Math.max(0, width - 2 * r) + 2 * Math.max(0, height - 2 * r) < width + height;
}

export function iconRegions(box) {
  if (!isBox(box)) return degenerate();
  return { ok: true, icon: [[box.x, box.y, box.width, box.height]], ring: ringAround(box) };
}

// ---------- box-shadow ----------

const rectArea = (rects) => rects.reduce((n, r) => n + r[2] * r[3], 0);

// Rectangle a without rectangle b, as up to four strips.
function minus(a, [bx, by, bw, bh]) {
  const [ax, ay, aw, ah] = a;
  const x0 = Math.max(ax, bx);
  const y0 = Math.max(ay, by);
  const x1 = Math.min(ax + aw, bx + bw);
  const y1 = Math.min(ay + ah, by + bh);
  if (!(x1 > x0 && y1 > y0)) return aw > 0 && ah > 0 ? [a] : [];
  return [[ax, ay, aw, y0 - ay], [ax, y1, aw, ay + ah - y1], [ax, y0, x0 - ax, y1 - y0], [x1, y0, ax + aw - x1, y1 - y0]].filter((r) => r[2] > 0 && r[3] > 0);
}

const rectOf = ({ x, y, width, height }) => [x, y, width, height];

function paddingBox(box, borders) {
  const w = visibleBorderWidths(borders);
  return [box.x + w.left, box.y + w.top, Math.max(0, box.width - w.left - w.right), Math.max(0, box.height - w.top - w.bottom)];
}

// The strips of what an inset layer leaves unpainted (x0..x1, y0..y1) that run along its painted sides.
function stripsBeside({ x, y, spread }, [x0, y0, x1, y1]) {
  const w = Math.min(INSET_BESIDE_PX, x1 - x0);
  const h = Math.min(INSET_BESIDE_PX, y1 - y0);
  if (!(w > 0 && h > 0)) return null;
  const sides = [
    [x + spread, [x0, y0, w, y1 - y0]], [spread - x, [x1 - w, y0, w, y1 - y0]],
    [y + spread, [x0, y0, x1 - x0, h]], [spread - y, [x0, y1 - h, x1 - x0, h]],
  ];
  const painted = sides.filter(([thickness]) => thickness > 0).map(([, rect]) => rect);
  return painted.length ? painted : null;
}

// The painted area of one layer without blur: the band, and for an inset layer the strips beside it (null when the band
// leaves nothing unpainted).
function layerArea(layer, box, borders) {
  const { inset, x, y, spread } = layer;
  if (!inset) {
    const cast = [box.x + x - spread, box.y + y - spread, box.width + 2 * spread, box.height + 2 * spread];
    return { band: cast[2] > 0 && cast[3] > 0 ? minus(cast, rectOf(box)) : [], beside: null };
  }
  const pad = paddingBox(box, borders);
  const hole = [pad[0] + x + spread, pad[1] + y + spread, pad[2] - 2 * spread, pad[3] - 2 * spread];
  if (!(hole[2] > 0 && hole[3] > 0)) return { band: pad[2] > 0 && pad[3] > 0 ? [pad] : [], beside: null };
  const open = [Math.max(pad[0], hole[0]), Math.max(pad[1], hole[1]), Math.min(pad[0] + pad[2], hole[0] + hole[2]), Math.min(pad[1] + pad[3], hole[1] + hole[3])];
  return { band: minus(pad, hole), beside: stripsBeside(layer, open) };
}

// Layers that can put paint on the page (a transparent colour or an empty area without blur paints nothing).
const paintingLayers = (shadow, box, borders) => (shadow?.layers || []).filter((l) => l.colour.a > 0 && (l.blur > 0 || rectArea(layerArea(l, box, borders).band) > 0));

// The ring just outside the box, moved beyond the reach of its outer shadows (null reach: the plain ring).
function ringBeyond(box, reach) {
  if (!reach) return ringAround(box);
  return ringAround({ x: box.x - reach.left, y: box.y - reach.top, width: box.width + reach.left + reach.right, height: box.height + reach.top + reach.bottom });
}

// What the box-shadow of an element is for the measurement. kind "none": nothing painted; "band": the supported geometry
// (one painting layer, no blur, not scaled); "unsupported": anything else, also a value that can not be read. reach: how
// far the outer layers go beyond the border box (null: nowhere or unknown).
export function boxShadowShape(shadow, box, borders) {
  const none = { kind: 'none', reach: null };
  if (!shadow || !isBox(box)) return none;
  if (shadow.layers === null) return { kind: 'unsupported', reach: null };
  const layers = paintingLayers(shadow, box, borders);
  if (layers.length === 0) return none;
  const outer = layers.filter((l) => !l.inset);
  const far = (of) => Math.max(0, ...outer.map((l) => l.spread + l.blur + of(l)));
  const sides = { top: far((l) => -l.y), right: far((l) => l.x), bottom: far((l) => l.y), left: far((l) => -l.x) };
  const reach = Object.values(sides).some((v) => v > 0) ? sides : null;
  if (shadow.scaled || layers.length > 1 || layers[0].blur > 0) return { kind: 'unsupported', reach };
  return { kind: 'band', reach, inset: layers[0].inset, colour: layers[0].colour, ...layerArea(layers[0], box, borders) };
}

// The regions of a box-shadow shape: with an outer shadow the surroundings are read beyond its reach, not under it.
export function shadowRegions(shape, box) {
  return { ...shape, ring: shape.reach ? ringBeyond(box, shape.reach) : null };
}

// ---------- the marker on the direct parent ----------

const sameColourValue = (a, b) => ['r', 'g', 'b', 'a'].every((k) => a[k] === b[k]);
// The tolerance of the text re-check (a11y-page.mjs, `sameColour` of the page script): 1 per channel, alpha 0.01.
const sameShadowColour = (a, b) => sameColor(a, b, 1) && Math.abs(a.a - b.a) <= 0.01;
const drawnSide = (s) => s.width >= 1 && s.style !== 'none' && s.style !== 'hidden' && (s.colour === null || s.colour.a > 0);
// An unreadable paint of the other parent counts as the same: nothing is claimed to differ from it.
const sameSide = (mine, other) => drawnSide(other) && (other.colour === null || (other.width === mine.width && other.style === mine.style && sameColourValue(mine.colour, other.colour)));
const shadowKey = (holder) => JSON.stringify(paintingLayers(holder.shadow, holder.box, holder.borders));

function sideStrip({ x, y, width, height }, name, size) {
  if (name === 'top') return [x, y, width, size];
  if (name === 'bottom') return [x, y + height - size, width, size];
  return [name === 'left' ? x : x + width - size, y, size, height];
}

// The paints of `holder` that none of the "off" holders has: border sides, background colour, box-shadow. Each knows where
// it shows on any holder box (rects: the paint, near: what surrounds it), so the same places are read on the "off" ones.
function distinctPaints(holder, others) {
  const reachOf = (h) => boxShadowShape(h.shadow, h.box, h.borders).reach;
  const outside = (h) => ringBeyond(h.box, reachOf(h));
  const out = [];
  for (const name of SIDES) {
    const mine = holder.borders[name];
    if (!drawnSide(mine) || mine.colour === null || others.some((o) => sameSide(mine, o.borders[name]))) continue;
    out.push({ type: 'border', colour: mine.colour, at: (h) => ({ rects: [sideStrip(h.box, name, mine.width)], near: outside(h) }) });
  }
  const bg = holder.background;
  if (bg && bg.a > 0 && !holder.image && !others.some((o) => o.background === null || sameColourValue(bg, o.background))) {
    out.push({
      type: 'background',
      colour: bg,
      partial: true,
      at: (h, child) => {
        const pad = paddingBox(h.box, h.borders);
        const around = minus(pad, rectOf(child));
        return { rects: rectArea(around) >= MIN_REGION_PIXELS ? around : [pad], near: outside(h) };
      },
    });
  }
  const shape = boxShadowShape(holder.shadow, holder.box, holder.borders);
  if (shape.kind === 'band' && !others.some((o) => o.shadow?.layers === null || shadowKey(o) === shadowKey(holder))) {
    const [layer] = paintingLayers(holder.shadow, holder.box, holder.borders);
    out.push({
      type: 'box-shadow',
      colour: shape.colour,
      at: (h) => {
        const { band, beside } = layerArea(layer, h.box, h.borders);
        return beside ? { rects: band, beside } : { rects: band, near: ringBeyond(h.box, layer.inset ? null : shape.reach) };
      },
    });
  }
  return out;
}

const isOff = (name, value) => (name === 'current' ? value === null || OFF.includes(token(value)) : value !== null && token(value) === 'false');

// items: the candidates of the page. For the state element i: paints of its direct parent that could tell its state. The
// equivalents are elements of the same tag in the "off" state under a sibling of the parent (ul > li > a); an equivalent
// under the same parent means that the parent paint tells nothing. Returns [{ type, colour, partial, rects, near or
// beside (an inset shadow: one rectangle per painted side), offs: [{ index, rects }] }].
export function parentMarkers(items, i) {
  const me = items?.[i];
  if (!validCandidate(me) || me.holder === null) return [];
  // aria-expanded="false" is a state of its own and has no "off" counterpart
  const on = Object.entries(STATE_VALUES).filter(([k, v]) => me.states[k] !== null && v.on(token(me.states[k])) && !(k === 'expanded' && token(me.states[k]) === 'false')).map(([k]) => k);
  const tag = token(me.tag);
  const offs = items.map((o, index) => ({ o, index }))
    .filter(({ o, index }) => index !== i && validCandidate(o) && o.holder !== null && token(o.tag) === tag && on.some((k) => isOff(k, o.states[k])));
  if (offs.some(({ o }) => o.holder.key === me.holder.key)) return [];
  const peers = offs.filter(({ o }) => !o.hidden && o.opacity > 0 && me.holder.grand !== '' && o.holder.grand === me.holder.grand && o.holder.tag === me.holder.tag
    && isBox(o.holder.box) && isBox(o.box));
  if (peers.length === 0 || !isBox(me.holder.box) || !isBox(me.box)) return [];
  return distinctPaints(me.holder, peers.map(({ o }) => o.holder)).map(({ type, colour, partial = false, at }) => ({
    type,
    colour,
    partial,
    ...at(me.holder, me.box),
    offs: peers.slice(0, MAX_OFF_PARENTS).map(({ o, index }) => ({ index, rects: at(o.holder, o.box).rects })),
  }));
}

// Pixels whose centre lies in a rectangle: first index and count along one axis.
const span = (start, size) => {
  const first = Math.ceil(start - 0.5) + 0; // + 0: no negative zero
  return [first, Math.max(0, Math.ceil(start + size - 0.5) - first)];
};
const inside = (r, x, y) => x + 0.5 >= r[0] && x + 0.5 < r[0] + r[2] && y + 0.5 >= r[1] && y + 0.5 < r[1] + r[3];

// Sample points of a region, flat [x0, y0, x1, y1, ...] as gatherPixels expects. Large regions are thinned, mainly along
// the longer side, so thin strips are never skipped. total counts every sample; excluded those under an `exclude`
// rectangle (other components), outside those off the page (`bounds` { width, height }); points holds the rest.
export function regionPoints(rects, { exclude = [], bounds = null, cap = MAX_REGION_POINTS } = {}) {
  const spans = (rects || []).filter((r) => Array.isArray(r) && r.length === 4 && r.every(isNum) && r[2] > 0 && r[3] > 0)
    .map((r) => [span(r[0], r[2]), span(r[1], r[3]), r]).filter(([a, b]) => a[1] > 0 && b[1] > 0);
  const thin = Math.max(1, spans.reduce((n, [a, b]) => n + a[1] * b[1], 0) / cap);
  const out = { points: [], total: 0, excluded: 0, outside: 0 };
  for (const [[x0, nx], [y0, ny], rect] of spans) {
    // only the exclusions that reach this rectangle are tested per point (1 px of slack for rounding)
    const near = exclude.filter((e) => e[0] < rect[0] + rect[2] + 1 && e[0] + e[2] > rect[0] - 1 && e[1] < rect[1] + rect[3] + 1 && e[1] + e[3] > rect[1] - 1);
    const short = Math.max(1, Math.min(Math.floor(Math.sqrt(thin)), Math.floor(Math.min(nx, ny) / 16)));
    const long = Math.max(1, Math.ceil(thin / short));
    const [stepX, stepY] = nx >= ny ? [long, short] : [short, long];
    for (let y = y0; y < y0 + ny; y += stepY) {
      for (let x = x0; x < x0 + nx; x += stepX) {
        out.total++;
        if (x < 0 || y < 0 || (bounds && (x >= bounds.width || y >= bounds.height))) out.outside++;
        else if (near.some((r) => inside(r, x, y))) out.excluded++;
        else out.points.push(x, y);
      }
    }
  }
  return out;
}

// ---------- verdicts ----------

// A region sample is { pixels: [[r, g, b]], total, excluded, outside } (counts from regionPoints, pixels gathered from
// the screenshot). Returns the UNVERIFIED reason, or null when the sample can be trusted. Only the ring tolerates
// missing parts (covered or off the page), up to MIN_RING_FRACTION.
function sampleProblem(s, { ring = false } = {}) {
  if (!s || !Array.isArray(s.pixels) || ![s.total, s.excluded, s.outside].every((n) => Number.isInteger(n) && n >= 0)) return 'no-samples';
  if (s.total < MIN_REGION_PIXELS) return 'shape-unknown';
  const channel = (c) => isNum(c) && c >= 0 && c <= 255;
  if (s.pixels.length !== s.total - s.excluded - s.outside || !s.pixels.every((p) => Array.isArray(p) && p.length === 3 && p.every(channel))) return 'no-samples';
  const enough = s.pixels.length >= MIN_REGION_PIXELS && s.pixels.length >= s.total * (ring ? MIN_RING_FRACTION : 1);
  if (enough) return null;
  return s.outside > s.excluded ? 'clipped' : 'occluded';
}

function requiredRatio(thresholds) {
  const required = thresholds?.nonText ?? NON_TEXT_MIN_RATIO;
  if (!isNum(required) || required < 1 || required > 21) throw new SchemaError('thresholds.nonText: expected a number 1..21');
  return required;
}

const rgbOf = (p) => ({ r: p[0], g: p[1], b: p[2] });
const sameColour = (a, b) => a[0] === b.r && a[1] === b.g && a[2] === b.b;
const round3 = (n) => Math.round(n * 1000) / 1000;
const cssRgb = (c) => `rgb(${c.r},${c.g},${c.b})`;

// The dominant colour of a region and whether enough of the region has it.
function regionColour(pixels) {
  const colour = dominantColor(pixels);
  const share = pixels.filter((p) => sameColour(p, colour)).length / pixels.length;
  return { colour, reliable: share >= MIN_DOMINANT_SHARE };
}

// Surroundings of an element: dominant colour, kind and the deciding contrast of a colour against them.
function surroundings(pixels) {
  const colour = dominantColor(pixels);
  const kind = backgroundKindOf(pixels);
  const against = (c) => (kind === 'varying' ? worstRatio(pixels.map((p) => contrastRatio(c, rgbOf(p))), kind) : contrastRatio(c, colour));
  return { colour, kind, against };
}

const unverified = (reason, note) => ({ rule: NONTEXT_RULE, verdict: 'UNVERIFIED', reason, ...(note ? { note } : {}) });

function judged(passed, measured, required, notes) {
  return { rule: NONTEXT_RULE, verdict: passed ? 'PASS' : 'FAIL', measured, required, ...(notes.length ? { note: notes.join(', ') } : {}) };
}

// A component passes when its border band OR its fill reaches the threshold against the outer ring. band: null when the
// element has no visible border. Every region that applies must be measurable, even when another one would pass.
export function componentContrast({ band, fill, ring, thresholds, kind = 'boundary' } = {}) {
  const required = requiredRatio(thresholds);
  const regions = [...(band === null ? [] : [['border', band]]), ['fill', fill]];
  const problem = [...regions.map(([, s]) => sampleProblem(s)), sampleProblem(ring, { ring: true })].find(Boolean);
  if (problem) return unverified(problem);
  const around = surroundings(ring.pixels);
  const parts = regions.map(([name, s]) => {
    const { colour, reliable } = regionColour(s.pixels);
    return { name, colour, reliable, ratio: around.against(colour) };
  });
  const passed = parts.some((p) => p.reliable && p.ratio >= required);
  if (!passed && parts.some((p) => !p.reliable)) return unverified('media-background', 'the border or the fill has no dominant colour');
  const [border, inner] = band === null ? [null, parts[0]] : parts;
  const measured = {
    kind,
    border: border && round3(border.ratio),
    fill: round3(inner.ratio),
    borderFill: border && round3(contrastRatio(border.colour, inner.colour)), // information only
    outside: cssRgb(around.colour),
  };
  const notes = around.kind === 'varying' ? ['sampled'] : [];
  if (!passed) {
    const best = parts.reduce((a, b) => (b.ratio > a.ratio ? b : a));
    notes.push(`neither the border nor the fill reaches ${required}:1 against the surroundings; best: ${best.name} ${round3(best.ratio)}`);
  }
  return judged(passed, measured, required, notes);
}

const composed = (colour, under) => (k) => colour[k] * colour.a + under[k] * (1 - colour.a);
const asComputed = (seen, colour, under) => ['r', 'g', 'b'].every((k) => Math.abs(seen[k] - composed(colour, under)(k)) <= PAINT_TOLERANCE);

// A declared paint as seen in its region against its neighbours. near: the surroundings of an outer paint (deciding
// contrast of a varying one: the worst samples). beside: the strips next to an inset stripe, where the text of the element
// may be close: the dominant colour of each strip, the weakest one decides, and a strip without one decides nothing
// (unclear). painted: the dominant colour of the region is the computed colour (a translucent one composed with a
// neighbour), so a clipped or covered paint is never counted.
function seenPaint(region, { near, beside }, colour, { partial = false } = {}) {
  const sides = Array.isArray(beside) ? beside : null;
  const problem = sampleProblem(region, { ring: partial })
    || (sides ? sides.map((s) => sampleProblem(s, { ring: true })).find(Boolean) ?? (sides.length ? null : 'no-samples') : sampleProblem(near, { ring: true }));
  if (problem) return { problem };
  const seen = regionColour(region.pixels);
  if (!sides) {
    const around = surroundings(near.pixels);
    return { colour: seen.colour, reliable: seen.reliable, painted: asComputed(seen.colour, colour, around.colour), ratio: around.against(seen.colour) };
  }
  const strips = sides.map((s) => regionColour(s.pixels));
  const clear = strips.filter((s) => s.reliable);
  return {
    colour: seen.colour,
    reliable: seen.reliable,
    unclear: clear.length < strips.length,
    // an opaque paint needs no neighbour to be compared with
    painted: colour.a === 1 ? asComputed(seen.colour, colour, seen.colour) : clear.some((s) => asComputed(seen.colour, colour, s.colour)),
    ratio: Math.min(...clear.map((s) => contrastRatio(seen.colour, s.colour))),
  };
}

// A paint of the parent counts only when it is seen as computed, reaches the threshold against its neighbours and against
// the same place of every "off" parent. Returns "shown", "unclear" (all that but a neighbour without a dominant colour) or
// null.
function markerShows({ colour, partial, region, near, beside, offs }, required) {
  const mine = seenPaint(region, { near, beside }, colour, { partial });
  if (mine.problem || !mine.reliable) return null;
  const other = Array.isArray(offs) && offs.length > 0 && offs.every((s) => {
    if (sampleProblem(s, { ring: partial })) return false;
    const off = regionColour(s.pixels);
    return off.reliable && contrastRatio(mine.colour, off.colour) >= required;
  });
  // a neighbour below the threshold decides, whatever the other sides show
  if (!other || mine.ratio < required) return null;
  // a translucent paint can not be recognised when no neighbour tells what it was composed with
  if (mine.unclear && (mine.painted || colour.a < 1)) return 'unclear';
  return mine.painted ? 'shown' : null;
}

// What can still tell the state when neither the border nor the fill does: the own box-shadow, then the parent.
function beyondBox(result, { shadow, off, markers, required }) {
  const notes = result.note ? [result.note] : [];
  let open = null;
  let shared = null;
  if (shadow?.kind === 'band') {
    const seen = seenPaint(shadow.band, shadow, shadow.colour);
    if (seen.problem) open = unverified(seen.problem, 'the box-shadow can not be sampled');
    else if (!seen.reliable) open = unverified('media-background', 'the box-shadow has no dominant colour');
    else if (seen.unclear && seen.ratio >= required && (seen.painted || shadow.colour.a < 1)) open = unverified('media-background', 'beside the box-shadow there is no dominant colour');
    else if (!seen.painted) notes.push('the box-shadow is not painted as computed');
    else {
      result.measured.shadow = round3(seen.ratio);
      if (seen.ratio >= required) {
        const kept = result.note?.startsWith('sampled') ? ['sampled'] : [];
        // the very same shadow on the "off" counterpart does not tell the state
        if (!off || !sameShadowColour(off.colour, shadow.colour)) return judged(true, result.measured, required, kept);
        const twin = seenPaint(off.band, off, off.colour);
        if (twin.problem || !twin.reliable || (twin.unclear && (twin.painted || off.colour.a < 1))) return unverified('media-background', 'the box-shadow of the \u201coff\u201d counterpart can not be measured');
        if (!twin.painted || twin.ratio < required) return judged(true, result.measured, required, kept);
        // the shadow does not tell the state, but a paint of the parent may: that is for a human to confirm, as for a weak shadow
        shared = judged(false, { ...result.measured, shadow: round3(seen.ratio), offShadow: round3(twin.ratio) }, required,
          [...kept, 'the box-shadow is also on the \u201coff\u201d counterpart: it does not tell the state']);
      } else notes.push(`the box-shadow does not reach ${required}:1`);
    }
  } else if (shadow?.kind === 'unsupported') {
    return unverified('shape-unknown', 'box-shadow of an unsupported geometry (blur, several layers, scaled or unreadable)');
  }
  const shows = (Array.isArray(markers) ? markers : []).map((m) => ({ type: m.type, how: markerShows(m, required) }));
  const marker = shows.find((m) => m.how === 'shown');
  if (marker) return unverified('state-indicator-elsewhere', `the ${marker.type} of the parent element differs from that of the "off" ones; confirm it by hand`);
  if (shared) return shared;
  if (shows.some((m) => m.how === 'unclear')) open ??= unverified('media-background', 'beside the box-shadow of the parent element there is no dominant colour');
  return open ?? { ...result, ...(notes.length ? { note: notes.join(', ') } : {}) };
}

// A state indicator in its current state is judged like a component. When neither its border nor its fill reaches the
// threshold: shadow ({ kind: "band", colour, band, near or beside } with region samples, or { kind: "unsupported" }) and markers (the
// paints of the parent, see markerShows) may change the FAIL. offFill (optional sample of the fill of a sibling in the
// "off" state) only adds measured.offContrast: information, never part of the verdict. off ({ colour, band, near or beside }:
// the shadow colour of the "off" counterpart and its samples of the band of the OWN shadow laid on the counterpart): the
// same colour painted there as computed and reaching the threshold means the shadow does not tell the state (FAIL with
// measured.offShadow, UNVERIFIED media-background when that band can not be read, a marker of the parent still comes first).
export function stateContrast({ offFill, shadow, off, markers, ...input } = {}) {
  const result = componentContrast({ ...input, kind: 'state' });
  if (!result.measured) return result;
  if (!sampleProblem(offFill)) {
    const onFill = regionColour(input.fill.pixels);
    const offPaint = regionColour(offFill.pixels);
    if (onFill.reliable && offPaint.reliable) result.measured.offContrast = round3(contrastRatio(onFill.colour, offPaint.colour));
  }
  return result.verdict === 'FAIL' ? beyondBox(result, { shadow, off, markers, required: result.required }) : result;
}

// An icon or graphical object: the dominant colour of the pixels inside its box that differ from the local background
// (dominant colour of the ring), against the ring.
export function iconContrast({ icon, ring, thresholds } = {}) {
  const required = requiredRatio(thresholds);
  const problem = sampleProblem(icon) || sampleProblem(ring, { ring: true });
  if (problem) return unverified(problem);
  const around = surroundings(ring.pixels);
  const bg = [around.colour.r, around.colour.g, around.colour.b];
  const glyph = icon.pixels.filter((p) => p.some((c, i) => Math.abs(c - bg[i]) > SOLID_SPREAD));
  if (glyph.length < MIN_REGION_PIXELS) return unverified('no-samples', 'too few pixels differ from the surroundings to tell the graphic apart');
  const { colour, reliable } = regionColour(glyph);
  if (!reliable) return unverified('complex-graphic', 'the graphic has no dominant colour');
  const ratio = around.against(colour);
  const passed = ratio >= required;
  const notes = around.kind === 'varying' ? ['sampled'] : [];
  if (!passed) notes.push(`the graphic does not reach ${required}:1 against the surroundings`);
  return judged(passed, { kind: 'icon', icon: round3(ratio), colour: cssRgb(colour), outside: cssRgb(around.colour) }, required, notes);
}

// ---------- candidates ----------
//
// NonTextCandidate: one element the page script collects for the check "non-text". All data from the page is untrusted:
// EVERY field below is required (use null / false / '' where it does not apply). A missing or mistyped field, or an
// unknown value of a closed set (states, border style, hit), makes the whole record UNVERIFIED "no-samples" (no
// exception or confirmation settles it); it is never EXEMPT or PASS. Unknown extra keys are ignored.
//   selector        non-empty string, report selector (selectorOf), computed on the Node side
//   tag             non-empty string, element name (any case)
//   type            string: the `type` property of an input, '' otherwise
//   role            string: the `role` attribute, '' when absent (the first token counts)
//   states          { selected, pressed, checked, expanded, current }: the aria-* attribute values, null when absent;
//                   selected: true|false|undefined|'', pressed and checked: also mixed, expanded: true|false|undefined|'',
//                   current: any string ('' and false mean "not current")
//   hidden          boolean: not rendered (display, visibility, clipped to 1 px) or without a box
//   opacity         number 0..1: product over the element and its ancestors (0 = not rendered)
//   inactive        boolean: the element or its control is :disabled or under [aria-disabled="true"]
//   ariaHidden      boolean: the element or an ancestor has aria-hidden="true"
//   interactive     boolean: operable or focusable (native control, link with href, widget role, tabindex)
//   alt             string | null: the alt attribute (null when absent)
//   named           boolean: the element has a non-empty accessible name (alt, aria-label, aria-labelledby, svg title)
//   visibleText     boolean: the element itself shows text (visually hidden text does not count)
//   graphicContent  boolean: the element contains a graphic that is collected as a candidate of its own and names this
//                   element as its control
//   control         null | { hasVisibleText, soleContent, buttonOrLink }: for a graphic, the nearest interactive
//                   ancestor in the flat tree; soleContent = the graphic is all that the control shows (never together
//                   with hasVisibleText); buttonOrLink = that ancestor is a button or a link
//   userAgent       boolean: computed exactly as for targets (UA_CONTROL_TYPES, appearance, unstyled size)
//   appearance      string: computed appearance
//   pseudoControl   boolean, true only for an input: the input itself is visually hidden and the control may be drawn
//                   elsewhere: a VISIBLE pseudo-element with `content` near it, or, for a checkbox or radio, a visible
//                   label or a visible sibling that paints (false when the whole control is not shown)
//   graphic         null | { raster, gradient, filter, fills }: booleans and the number of distinct fill colours
//   focused         boolean: the element, an ancestor or a descendant of it had the focus while it was collected
//   box             { x, y, width >= 0, height >= 0 }: border box in document CSS pixels
//   borders         { top, right, bottom, left }, each { width >= 0, style: CSS border style }
//   borderRadius    number >= 0 | null: one corner radius in px for the four corners; null when a corner is elliptical
//                   or can not be read
//   flags           { filter, group, media: booleans, hit: null | 'occluded' | 'clipped' }, as in the text check;
//                   `media` means media under the element other than the candidate graphic itself
//   shadow          null (box-shadow: none) | { scaled: boolean, layers: null (unreadable) | [{ inset, x, y, blur,
//                   spread: px, colour: { r, g, b, a } }] }; scaled: the element or an ancestor is scaled, mirrored or zoomed
//   holder          null | the direct parent: { key, grand: key of its own parent or '', tag, box, borders: { top, ...:
//                   { width, style, colour | null } }, background: colour | null, image: boolean, shadow: as above }
//
// The page script collects only: form components, graphics, elements with a state attribute, and buttons and links.

export const UA_CONTROL_TYPES = Object.freeze(['checkbox', 'radio', 'range', 'color', 'file', 'date']);
const EXCLUDED_INPUT_TYPES = new Set(['hidden', 'submit', 'button', 'reset', 'image']);
const COMPONENT_ROLES = new Set(['textbox', 'combobox', 'searchbox', 'spinbutton', 'listbox', 'slider', 'switch', 'checkbox', 'radio']);
const GRAPHIC_TAGS = new Set(['svg', 'img', 'canvas']);
const RASTER_TAGS = new Set(['img', 'canvas']);
const DECORATIVE_ROLES = new Set(['presentation', 'none']);
const BORDER_STYLES = new Set(['none', 'hidden', 'dotted', 'dashed', 'solid', 'double', 'groove', 'ridge', 'inset', 'outset']);
export const MAX_ICON_FILLS = 6;
const OFF = ['false', 'undefined', ''];
// Per state attribute: the accepted values (null = any string) and those that make a state indicator.
const STATE_VALUES = Object.freeze({
  selected: { known: ['true', ...OFF], on: (v) => v === 'true' },
  pressed: { known: ['true', 'mixed', ...OFF], on: (v) => v === 'true' || v === 'mixed' },
  checked: { known: ['true', 'mixed', ...OFF], on: (v) => v === 'true' || v === 'mixed' },
  expanded: { known: ['true', ...OFF], on: (v) => v === 'true' || v === 'false' }, // both are states the user must see
  current: { known: null, on: (v) => !OFF.includes(v) }, // ARIA: an unknown token of aria-current means "true"
});

const isObj = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const isBool = (v) => typeof v === 'boolean';
const isStr = (v) => typeof v === 'string';
const isSize = (v) => isNum(v) && v >= 0;
const token = (v) => v.trim().toLowerCase();

const isColour = (c) => isObj(c) && ['r', 'g', 'b'].every((k) => isNum(c[k]) && c[k] >= 0 && c[k] <= 255) && isNum(c.a) && c.a >= 0 && c.a <= 1;
const isPlace = (b) => isObj(b) && isNum(b.x) && isNum(b.y) && isSize(b.width) && isSize(b.height);
const isLayer = (l) => isObj(l) && isBool(l.inset) && isNum(l.x) && isNum(l.y) && isSize(l.blur) && isNum(l.spread) && isColour(l.colour);
const isShadow = (v) => v === null || (isObj(v) && isBool(v.scaled) && (v.layers === null || (Array.isArray(v.layers) && v.layers.every(isLayer))));
const isHolder = (h) => h === null || (isObj(h) && isStr(h.key) && h.key !== '' && isStr(h.grand) && isStr(h.tag) && isPlace(h.box) && isObj(h.borders)
  && SIDES.every((s) => isObj(h.borders[s]) && isSize(h.borders[s].width) && BORDER_STYLES.has(h.borders[s].style) && (h.borders[s].colour === null || isColour(h.borders[s].colour)))
  && (h.background === null || isColour(h.background)) && isBool(h.image) && isShadow(h.shadow));

const FIELDS = Object.freeze({
  selector: (v) => isStr(v) && v !== '',
  tag: (v) => isStr(v) && v !== '',
  type: isStr,
  role: isStr,
  states: (v) => isObj(v) && Object.entries(STATE_VALUES).every(([k, { known }]) => v[k] === null || (isStr(v[k]) && (known === null || known.includes(token(v[k]))))),
  hidden: isBool,
  opacity: (v) => isNum(v) && v >= 0 && v <= 1,
  inactive: isBool,
  ariaHidden: isBool,
  interactive: isBool,
  alt: (v) => v === null || isStr(v),
  named: isBool,
  visibleText: isBool,
  graphicContent: isBool,
  control: (v) => v === null || (isObj(v) && [v.hasVisibleText, v.soleContent, v.buttonOrLink].every(isBool) && !(v.hasVisibleText && v.soleContent)),
  userAgent: isBool,
  appearance: isStr,
  pseudoControl: isBool,
  focused: isBool,
  graphic: (v) => v === null || (isObj(v) && [v.raster, v.gradient, v.filter].every(isBool) && Number.isInteger(v.fills) && v.fills >= 0),
  box: isPlace,
  shadow: isShadow,
  holder: isHolder,
  borders: (v) => isObj(v) && SIDES.every((s) => isObj(v[s]) && isSize(v[s].width) && BORDER_STYLES.has(v[s].style)),
  borderRadius: (v) => v === null || isSize(v),
  flags: (v) => isObj(v) && [v.filter, v.group, v.media].every(isBool) && [null, 'occluded', 'clipped'].includes(v.hit),
});

const validCandidate = (c) => isObj(c) && Object.entries(FIELDS).every(([k, ok]) => Object.hasOwn(c, k) && ok(c[k]))
  && (!c.pseudoControl || token(c.tag) === 'input');

const exempt = (reason) => ({ rule: NONTEXT_RULE, verdict: 'EXEMPT', reason });

// Decides everything that needs no pixels. Returns { findings, measure, regions }: findings already decided (without a
// selector), the kinds still to be measured and the rectangles to sample for them (componentRegions / iconRegions).
function decide(c) {
  const done = (...findings) => ({ findings, measure: [], regions: { component: null, icon: null } });
  if (!validCandidate(c)) return done(unverified('no-samples', 'incomplete or invalid candidate data from the page'));

  const tag = token(c.tag);
  const type = token(c.type);
  const role = token(c.role).split(/\s+/)[0];
  const excludedInput = tag === 'input' && EXCLUDED_INPUT_TYPES.has(type);
  const component = !excludedInput && (['input', 'textarea', 'select'].includes(tag) || COMPONENT_ROLES.has(role));
  const graphic = GRAPHIC_TAGS.has(tag) || role === 'img';
  const buttonLike = !component && (tag === 'button' || role === 'button' || role === 'link' || (tag === 'a' && c.interactive));
  const state = Object.entries(STATE_VALUES).some(([k, { on }]) => c.states[k] !== null && on(token(c.states[k])));
  // The graphic is what identifies its control: no attribute makes it decorative then.
  const identifying = graphic && c.control !== null && !c.control.hasVisibleText;
  const besideText = graphic && c.control !== null && c.control.hasVisibleText && c.control.buttonOrLink && !c.interactive;
  const hiddenFromAt = c.ariaHidden || DECORATIVE_ROLES.has(role) || (tag === 'img' && c.alt === '');
  const icon = graphic && (c.control !== null || c.interactive || (role === 'img' && c.named) || hiddenFromAt);

  // Not candidates by the specification: inputs that carry their own text or image, loose graphics without a role and name.
  if (!component && !state && !icon && (excludedInput || (graphic && !buttonLike))) return done();

  // EXEMPT, in the order of the specification.
  if (!c.pseudoControl && (c.hidden || c.opacity === 0)) return done(exempt('not-rendered'));
  if (c.inactive) return done(exempt('inactive'));
  // Interactive elements and form controls stay visible and operable whatever aria-hidden or role say.
  if (hiddenFromAt && !c.interactive && !component && !buttonLike && !identifying) return done(exempt('decorative'));
  const textExempt = besideText ? exempt(c.named ? 'text-identifies' : 'decorative') : null;
  const kinds = [];
  if (component) kinds.push('boundary');
  if (icon && !textExempt) kinds.push('icon');
  if (state) kinds.push('state'); // text never tells the state: a state indicator is measured in any case
  if (kinds.length === 0) {
    if (textExempt) return done(textExempt);
    if (buttonLike && c.visibleText) return done(exempt('text-identifies'));
    if (buttonLike && c.graphicContent) return done(); // judged on the record of the graphic
    // collected only for a state attribute that is off: not a state indicator, so not a candidate
    if (!buttonLike && !graphic && Object.values(c.states).some((v) => v !== null)) return done();
    return done(unverified('shape-unknown', 'nothing that identifies this element can be measured'));
  }
  if (component && c.userAgent && !c.pseudoControl && tag === 'input' && UA_CONTROL_TYPES.includes(type) && !['', 'none'].includes(token(c.appearance))) {
    return done(exempt('user-agent'));
  }

  // UNVERIFIED before measuring.
  if (c.pseudoControl) return done(unverified('pseudo-element-control'));
  const f = c.flags;
  const flagged = (f.filter && 'filter-or-blend') || (f.group && 'opacity-group-with-paint') || (f.media && 'media-background') || f.hit;
  if (flagged) return done(unverified(flagged));

  const plan = done();
  for (const kind of kinds) {
    let problem = null;
    if (kind === 'icon') {
      if (identifying && !c.control.soleContent) problem = unverified('shape-unknown', 'one of several graphics of a control without text');
      else if (RASTER_TAGS.has(tag) || c.graphic?.raster) problem = unverified('raster-graphic');
      else if (c.graphic === null) problem = unverified('no-samples', 'no data about the graphic');
      else if (c.graphic.gradient || c.graphic.filter || c.graphic.fills > MAX_ICON_FILLS) problem = unverified('complex-graphic');
      else plan.regions.icon = iconRegions(c.box);
    } else {
      plan.regions.component = componentRegions({ box: c.box, borderWidths: visibleBorderWidths(c.borders) });
    }
    const regions = kind === 'icon' ? plan.regions.icon : plan.regions.component;
    if (!problem && !regions.ok) problem = unverified(regions.reason);
    if (!problem && kind === 'state') {
      plan.regions.state = shadowRegions(boxShadowShape(c.shadow, c.box, c.borders), c.box);
    }
    if (!problem) plan.measure.push(kind);
    else plan.findings.push(problem);
  }
  return plan;
}

// One UNVERIFIED per reason: such findings of one element share their key.
const oncePerReason = (findings) => findings.filter((f, i) => f.verdict !== 'UNVERIFIED' || findings.findIndex((o) => o.verdict === f.verdict && o.reason === f.reason) === i);

const identified = (c, f) => (isObj(c) && FIELDS.selector(c.selector) ? { ...f, selector: c.selector } : { ...f, hashBasis: 'nontext-invalid' });

// What the page side needs before the screenshot is sampled: the decided findings (with the selector), the kinds to
// measure and their regions.
export function classifyCandidate(candidate) {
  const plan = decide(candidate);
  return { ...plan, findings: oncePerReason(plan.findings).map((f) => identified(candidate, f)) };
}

// samples: { component: { band, fill, ring, offFill? }, icon: { icon, ring }, state? }, each part a region sample (see
// sampleProblem) of the rectangles classifyCandidate returned; band is null when regions.component.band is null.
// state: { ring (when regions.state.ring), band and near (or beside: one sample per strip of regions.state.beside) of a
// shadow of kind "band", markers (from parentMarkers, with samples in place of the rectangles: { type, colour, partial,
// region, near or beside, offs: [sample] }) }.
export function candidateFindings(candidate, samples, { thresholds } = {}) {
  const { findings, measure, regions } = decide(candidate);
  const measureKind = (kind) => {
    if (kind === 'icon') return iconContrast({ icon: samples?.icon?.icon, ring: samples?.icon?.ring, thresholds });
    const s = samples?.component;
    // whether there is a border comes from the candidate, never from the samples
    const input = { band: regions.component.band === null ? null : s?.band ?? undefined, fill: s?.fill, ring: s?.ring, thresholds };
    if (kind !== 'state') return componentContrast(input);
    const shape = regions.state;
    const state = samples?.state;
    // strips beside an inset stripe are never replaced by other surroundings
    const next = shape.beside ? { beside: state?.beside ?? [] } : { near: state?.near };
    const shadow = shape.kind === 'band' ? { kind: 'band', colour: shape.colour, band: state?.band, ...next } : { kind: shape.kind };
    return stateContrast({ ...input, ring: shape.ring ? state?.ring : s?.ring, offFill: s?.offFill, shadow, off: state?.off, markers: state?.markers });
  };
  const measured = measure.map((kind) => {
    const result = measureKind(kind);
    // No state of the page is changed (no blur), so a focus indicator may be part of what was measured.
    if (candidate.focused && (result.verdict !== 'UNVERIFIED' || result.reason === 'state-indicator-elsewhere')) return unverified('shape-unknown', 'the element had focus while measured; the focus indicator may be in the sample');
    // A rectangular band can only prove a PASS of a rounded outline: its FAIL is unknown.
    const bordered = regions.component?.band != null;
    const shadowed = kind === 'state' && regions.state.kind === 'band';
    if (kind === 'icon' || result.verdict !== 'FAIL' || !(bordered || shadowed) || !roundedForMeasurement(candidate.box, candidate.borderRadius)) return result;
    return unverified('shape-unknown', `the rectangular ${bordered ? 'border' : 'shadow'} band does not describe the rounded outline`);
  });
  const noted = measured.map((f) => (candidate.ariaHidden ? { ...f, note: [f.note, 'aria-hidden on an element that is still judged'].filter(Boolean).join(', ') } : f));
  return oncePerReason([...findings, ...noted]).map((f) => identified(candidate, f));
}

// entries: [{ candidate, samples }] in page order. truncated: the page script's flag (anything but false or absent
// counts as truncated). The caller still applies settleNonText (buildReport does).
export function nonTextFindings(entries, { thresholds, truncated = false } = {}) {
  if (!Array.isArray(entries)) return [identified(null, unverified('no-samples', 'no list of non-text candidates'))];
  const out = entries.slice(0, LIMITS.nonText).flatMap((e) => candidateFindings(e?.candidate, e?.samples, { thresholds }));
  if (truncated !== false || entries.length > LIMITS.nonText) out.push(truncatedFinding());
  return out;
}

// ---------- page level ----------

// No vacuous PASS: a page with the check enabled and nothing but EXEMPT (or nothing at all) from it is UNVERIFIED.
export function settleNonText(findings) {
  if (findings.some((f) => f.rule === NONTEXT_RULE && f.verdict !== 'EXEMPT' && f.verdict !== 'INFO')) return [...findings];
  return [...findings, { ...unverified('no-samples'), hashBasis: 'no-nontext', message: 'no non-text component, icon or state indicator was measured' }];
}

// More candidates than LIMITS.nonText: a limit, so there is no exception or confirmation for it.
export function truncatedFinding(limit = LIMITS.nonText) {
  return { ...unverified('truncated'), hashBasis: 'nontext-truncated', message: `more than ${limit} non-text candidates; the rest was not measured` };
}
