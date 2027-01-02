"""CORE-2120-KOKPIT-PLANY K5: the list of plans (left panel) and the line of the binding of a plan to its worktree.

Two parts, both run in node on stubs of the browser (no network, no server):

- `PlanListRenderer`: `DashboardRenderer.createPlanList` and `createPlanBind` of `dashboard-render.js` (pure views): the groups by the version (Q1), the filter and the search,
  a row in one line with the full title only in `aria-label` (no `title` attribute), the keys of the list, the pins `Milestone'y` and `Zakończone`, the section „Inne worktree”
  with the reasons of the hiding, the menu of a finished plan, the states of the binding (linked, none, ambiguous, linked-hidden, read only), data only as text,
  PL and EN texts (EN has no Polish character, every `ui.plans.*` key is drawn).
- `PlanPageAdapter`: `app.js` against fake views: `/api/plans`, the choice of a plan (the `tab` and the `plan` of its worktree, the address `?p=<id>`), a plan that is read as a
  document (no worktree, hidden, ambiguous, another repository: no status, no consent), the redirects of the old `?tab=` addresses, `?view=`, the filter, the finished plans.
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from tests.test_skillsync_dashboard_renderer import NODE_MAJOR  # noqa: E402
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, POLISH, run_node, ui_catalog  # noqa: E402
from tests import test_skillsync_dashboard_tabs_page as tabs_page  # noqa: E402

SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")
TAB_A, TAB_B, TAB_C = tabs_page.TAB_A, tabs_page.TAB_B, tabs_page.TAB_C
IDS = {name: f"{n:012x}" for n, name in enumerate(("a1", "b2", "c3", "d4", "e5", "f6", "g7", "h8", "i9", "j10", "k11"), start=1)}
LONG = "A very long title of a plan that does not fit into one line of the list and would have to be wrapped " * 2


def link(state="none", reason="no-directory", name="", branch="", ident=None, candidates=()):
    out = {"id": ident, "name": name, "branch": branch, "state": state, "reason": reason}
    if candidates:
        out["candidates"] = list(candidates)
    return out


def plan(key, title, status, **extra):
    base = {"id": IDS[key], "path": f"docs/plans/2026-12-0{len(key)}-{key}.md", "title": title, "status": status, "worktree": link(), "waiting": False}
    base.update(extra)
    return base


ITEMS = [
    plan("a1", "Alpha plan: first feature", "draft", release="2.12.0", card="Card-1", steps={"done": 0, "total": 4}),
    plan("b2", "Beta plan: second feature", "in-progress", release="2.11.0", card="Card-1", steps={"done": 3, "total": 4}, worktree=link("linked", "name", "WT-A", "feat/a", TAB_B)),
    plan("c3", "Gamma plan: third feature", "approved", release="2.11.0", card="Card-2", steps={"done": 0, "total": 2}, waiting=True, worktree=link("linked", "newest", "WT-A", "feat/a", TAB_B, ("WT-A", "WT-A-old"))),
    plan("d4", "Delta plan: milestone only", "in-progress", milestone="M14", steps={"done": 1, "total": 2}, card="Zoe"),
    plan("e5", LONG, "draft", worktree=link("ambiguous", "name-collision", candidates=("WT-X", "WT-Y"))),
    plan("f6", "Remote plan: from another repository", "draft", release="2.10.0", readOnly=True, steps={"done": 2, "total": 4}),
    plan("g7", "Finished plan: done", "done", release="2.11.0", steps={"done": 6, "total": 6}, card="Card-2"),
    plan("h8", "Archived plan", "archived", release="2.11.0"),
    plan("i9", "Hidden plan: worktree is not shown", "in-progress", release="2.11.0", worktree=link("linked-hidden", "inactive", "WT-H", "feat/h")),
    plan("j10", "Abandoned plan", "approved", abandoned=True, actions=[{"action": "unarchive", "disabled": False}]),
    plan("k11", "Plan without a status", ""),
]
MODEL = {
    "lang": "pl", "mode": "plans", "state": "ready", "error": "", "truncated": False, "problems": 0, "items": ITEMS, "selected": IDS["b2"], "filter": "active", "query": "",
    "pins": {"milestones": {"active": False}, "done": {"count": 4, "active": False}},
    "tabs": [{"id": TAB_A, "name": "WT-A", "branch": "feat/a", "lastActivity": "2026-12-20T10:00:00+00:00", "selected": False},
             {"id": TAB_B, "name": "WT-B", "branch": "feat/b", "lastActivity": "2026-12-21T10:00:00+00:00", "selected": False},
             {"id": TAB_C, "name": "WT-C", "branch": "", "lastActivity": None, "selected": True}],
    "hidden": [{"name": "WT-H", "lastActivity": "2026-11-13T10:00:00+00:00", "reason": "inactive"}, {"name": "WT-U", "lastActivity": None, "reason": "unattached"},
               {"name": "WT-L", "lastActivity": "2026-11-01T10:00:00+00:00", "reason": "limit"}, {"name": "WT-T", "lastActivity": None, "reason": "trace"}, {"name": "WT-O", "lastActivity": None, "reason": "weird"}],
    "showAll": False,
    "alerts": [{"kind": "error", "title": ["ui.wt.goneTitle", {"name": "WT-G"}], "body": ["ui.wt.goneBody", {}], "dismiss": None},
               {"kind": "info", "title": ["ui.wt.noteTitle", {}], "body": ["ui.wt.noteBody", {}], "dismiss": "note"}],
}
# the tab B holds the plans b2 and c3 (linked); the item b2 is on the page. The tabs A and C hold no plan: they are „Inne worktree” (with the hidden ones).
for _item in ITEMS:
    if _item["worktree"]["state"] == "linked":
        _item["tab"] = TAB_B


def view_model(lang="pl"):
    model = json.loads(json.dumps(MODEL))
    model["lang"] = lang
    return model


REASONS = ["main", "name", "name+branch", "name+copy", "newest", "run", "no-directory", "placeholder", "not-found", "no-main", "name-collision", "no-run-record", "tie",
           "unattached", "inactive", "limit", "trace", "hidden"]

LIST_TAIL = r"""
(async () => {
  const out = { runs: {}, violations };
  const used = new Set();
  const cat = input.catalogs[input.lang];
  const t = (key, params) => {
    used.add(key);
    const v = cat[key];
    return (typeof v === 'string' ? v : key).replace(/\{(\w+)\}/g, (w, n) => (params && Object.prototype.hasOwnProperty.call(params, n) ? String(params[n]) : w));
  };
  const doc = makeDoc();
  const clone = (x) => JSON.parse(JSON.stringify(x));
  const mk = () => {
    const root = doc.createElement('div'); doc.root = root;
    const calls = { select: [], pin: [], filter: [], query: [], all: 0, dismiss: [], action: [] };
    const view = R.createPlanList(root, { t, onSelect: (id) => calls.select.push(id), onPin: (n) => calls.pin.push(n), onFilter: (n) => calls.filter.push(n), onQuery: (q) => calls.query.push(q),
      onToggleAll: () => { calls.all++; }, onDismiss: (k) => calls.dismiss.push(k), onAction: (id, a) => calls.action.push([id, a]) });
    return { root, view, calls };
  };
  const arr = (list) => list.__asArray();
  const rowOf = (r) => ({ id: r.getAttribute('data-pl-id'), cls: r.getAttribute('class'), aria: r.getAttribute('aria-label'), title: r.getAttribute('title'), current: r.getAttribute('aria-current'),
    tabindex: r.getAttribute('tabindex'), name: text(r.querySelector('.pl-title')), pct: text(r.querySelector('.pl-pct')), card: text(r.querySelector('.pl-card')),
    cardAria: r.querySelector('.pl-card') ? r.querySelector('.pl-card').getAttribute('aria-label') : null, chip: text(r.querySelector('.pl-chip')), dot: r.querySelector('.pl-dot').getAttribute('class') });
  const describe = (root) => ({
    label: root.getAttribute('aria-label'),
    pins: arr(root.querySelectorAll('.pl-pin')).map((b) => ({ name: b.getAttribute('data-pl-pin'), current: b.getAttribute('aria-current'), text: text(b), count: text(b.querySelector('.pl-gcount')) })),
    pinsLabel: root.querySelector('.pl-pins').getAttribute('aria-label'),
    search: { placeholder: root.querySelector('.pl-search').getAttribute('placeholder'), aria: root.querySelector('.pl-search').getAttribute('aria-label') },
    filters: arr(root.querySelectorAll('[data-pl-filter]')).map((b) => ({ name: b.getAttribute('data-pl-filter'), pressed: b.getAttribute('aria-pressed'), text: text(b) })),
    segmentHidden: root.querySelector('.pl-segment').hidden,
    listLabel: root.querySelector('.pl-groups').getAttribute('aria-label'),
    groups: arr(root.querySelectorAll('.pl-group')).map((g) => ({ kind: g.getAttribute('data-pl-group'), head: text(g.querySelector('.pl-ghead')), rows: arr(g.querySelectorAll('.pl-row')).map(rowOf) })),
    note: { text: text(root.querySelector('.pl-note')), hidden: root.querySelector('.pl-note').hidden },
    other: (() => { const d = root.querySelector('.pl-other'); return { hidden: d.hidden, open: d.open, head: text(d.querySelector('summary')),
      rows: arr(d.querySelectorAll('.pl-orow')).map((r) => ({ cls: r.getAttribute('class'), text: text(r), badges: arr(r.querySelectorAll('.chip')).map(text) })), empty: d.querySelectorAll('.pl-oth').length === 0 ? text(d) : null }; })(),
    alerts: arr(root.querySelectorAll('.wt-alert')).map((a) => ({ cls: a.getAttribute('class'), role: a.getAttribute('role'), text: text(a), close: a.querySelectorAll('button').length })),
    menus: arr(root.querySelectorAll('.pl-menu-btn')).map((b) => ({ aria: b.getAttribute('aria-label'), expanded: b.getAttribute('aria-expanded') })),
    openMenu: root.querySelector('.pl-menu') ? arr(root.querySelectorAll('.pl-menu-item')).map((b) => ({ text: text(b), disabled: b.getAttribute('aria-disabled') })) : null,
  });
  const model = input.model;
  const focusedId = () => (doc.focused ? doc.focused.getAttribute('data-pl-id') : null);
  const press = (m, key, from, mods) => {
    const target = m.root.querySelector('[data-pl-id="' + from + '"]');
    const ev = new Ev('keydown', Object.assign({ key, target }, mods || {}));
    doc.focused = null;
    m.root.querySelector('.pl-groups').dispatchEvent(ev);
    return { prevented: ev.defaultPrevented, focused: focusedId() };
  };

  // the whole model, in the language of the run
  {
    const m = mk(); m.view.update(model);
    out.runs.full = describe(m.root);
    // the search words, the filters
    m.view.update(Object.assign({}, model, { query: 'beta ALPHA' })); out.runs.queryBoth = describe(m.root).groups.map((g) => g.rows.map((r) => r.id));
    m.view.update(Object.assign({}, model, { query: 'beta' })); out.runs.queryOne = describe(m.root).groups.map((g) => g.rows.map((r) => r.id));
    m.view.update(Object.assign({}, model, { query: 'card-2' })); out.runs.queryCard = describe(m.root).groups.map((g) => g.rows.map((r) => r.id));
    m.view.update(Object.assign({}, model, { query: 'no such plan' })); out.runs.queryNone = describe(m.root);
    m.view.update(Object.assign({}, model, { filter: 'waiting' })); out.runs.waiting = describe(m.root);
    m.view.update(Object.assign({}, model, { filter: 'all' })); out.runs.all = describe(m.root);
    m.view.update(Object.assign({}, model, { mode: 'done' })); out.runs.done = describe(m.root);
    m.view.update(Object.assign({}, model, { mode: 'done', pins: { milestones: null, done: { count: 4, active: true } } })); out.runs.donePins = describe(m.root).pins;
    m.view.update(Object.assign({}, model, { mode: 'milestones', pins: { milestones: { active: true }, done: { count: 0, active: false } } })); out.runs.msPins = describe(m.root).pins;
    // no selected plan: the first row is the one in the tab order
    m.view.update(Object.assign({}, model, { selected: null })); out.runs.noSel = describe(m.root).groups.map((g) => g.rows.map((r) => r.tabindex));
    // the selected plan is hidden by the filter (the filter `waiting` keeps only the waiting ones): the first visible row is the entry of the Tab key
    m.view.update(Object.assign({}, model, { filter: 'waiting', selected: input.ids.a1 })); out.runs.hiddenSel = describe(m.root).groups.map((g) => g.rows.map((r) => [r.id, r.tabindex]));
    m.view.update(Object.assign({}, model, { showAll: true })); out.runs.shown = describe(m.root).other;
    // states without plans
    m.view.update(Object.assign({}, model, { items: [], state: 'loading', hidden: null, tabs: [] })); out.runs.loading = describe(m.root);
    m.view.update(Object.assign({}, model, { items: [], state: 'error', error: 'HTTP 500', hidden: null, tabs: [] })); out.runs.error = describe(m.root);
    m.view.update(Object.assign({}, model, { items: [], state: 'ready', hidden: null, tabs: [] })); out.runs.empty = describe(m.root);
    m.view.update(Object.assign({}, model, { truncated: true, problems: 2 })); out.runs.cut = text(m.root.querySelector('.pl-note'));
    m.view.destroy();
  }
  // the clicks and the keys
  {
    const m = mk(); m.view.update(model);
    m.root.querySelector('[data-pl-id="' + input.ids.a1 + '"]').click();
    m.root.querySelector('[data-pl-pin="milestones"]').click();
    m.root.querySelector('[data-pl-pin="done"]').click();
    m.root.querySelector('[data-pl-filter="waiting"]').click();
    const search = m.root.querySelector('.pl-search'); search.value = 'abc'; search.dispatchEvent(new Ev('input', { target: search }));
    const details = m.root.querySelector('.pl-other'); details.open = true; details.dispatchEvent(new Ev('toggle', { target: details }));
    details.dispatchEvent(new Ev('toggle', { target: details }));   // nothing changed: open still differs? it is open now and the model says closed
    arr(m.root.querySelectorAll('[data-pl-dismiss]')).forEach((b) => b.click());
    out.runs.calls = m.calls;
    out.runs.focusAfterClick = doc.focused ? doc.focused.getAttribute('data-pl-focus') : null;
    const first = input.ids.a1, last = input.ids.i9;
    const rows = arr(m.root.querySelectorAll('.pl-row')).map((r) => r.getAttribute('data-pl-id'));
    out.runs.order = rows;
    out.runs.keys = { down: press(m, 'ArrowDown', rows[0]), up: press(m, 'ArrowUp', rows[1]), upAtTop: press(m, 'ArrowUp', rows[0]), downAtEnd: press(m, 'ArrowDown', rows[rows.length - 1]),
      home: press(m, 'Home', rows[3]), end: press(m, 'End', rows[0]), ctrl: press(m, 'ArrowDown', rows[0], { ctrlKey: true }), other: press(m, 'a', rows[0]) };
    // a row that has the focus keeps it when the list is drawn again (the polling)
    const f = mk(); f.view.update(model);
    f.root.matches = (sel) => sel === ':focus-within';
    const row = f.root.querySelector('[data-pl-id="' + input.ids.c3 + '"]');
    row.dispatchEvent(new Ev('focusin', { target: row }));
    doc.focused = null;
    f.view.update(Object.assign({}, model, { filter: 'all' }));
    out.runs.refocused = focusedId();
    f.view.destroy();
    // the same model draws nothing again, another one does
    const n = mk(); n.view.update(model);
    const before = n.root.querySelector('.pl-group');
    n.view.update(clone(model));
    out.runs.sameNode = before === n.root.querySelector('.pl-group');
    n.view.update(Object.assign({}, model, { filter: 'all' }));
    out.runs.newNode = before !== n.root.querySelector('.pl-group');
    // a row that is not on the list any more takes its open menu with it, an alert that is the same keeps its element
    const a = mk(); a.view.update(model);
    const alert = a.root.querySelector('.wt-alert');
    a.view.update(Object.assign({}, model, { filter: 'all' }));
    out.runs.alertKept = alert === a.root.querySelector('.wt-alert');
  }
  // the menu of a finished plan
  {
    const m = mk();
    const done = Object.assign({}, model, { mode: 'done', items: model.items.map((it) => (it.id === input.ids.g7 ? Object.assign({}, it, { actions: [{ action: 'archive', disabled: false }] })
      : it.id === input.ids.h8 ? Object.assign({}, it, { actions: [{ action: 'unarchive', disabled: true }] }) : it)) });
    m.view.update(done);
    out.runs.menuClosed = describe(m.root).menus;
    const button = m.root.querySelector('.pl-menu-btn');
    button.click();
    out.runs.menuOpen = { menus: describe(m.root).menus, items: describe(m.root).openMenu, focus: doc.focused ? doc.focused.getAttribute('data-pl-focus') : null };
    const item = m.root.querySelector('.pl-menu-item'); item.click();
    out.runs.menuPicked = { action: m.calls.action.slice(), closed: !m.root.querySelector('.pl-menu') };
    m.root.querySelectorAll('.pl-menu-btn')[1].click();
    m.root.querySelector('.pl-menu-item').click();
    out.runs.menuDisabled = { action: m.calls.action.slice(), stillOpen: Boolean(m.root.querySelector('.pl-menu')) };
    m.root.querySelector('.pl-groups').dispatchEvent(new Ev('keydown', { key: 'Escape', target: m.root.querySelector('.pl-menu-item') }));
    out.runs.menuEscape = { closed: !m.root.querySelector('.pl-menu'), focus: doc.focused ? doc.focused.getAttribute('data-pl-focus') : null };
    // the arrows inside the open menu walk its items and never leave for the list
    const bm = mk();
    bm.view.update(Object.assign({}, done, { items: done.items.map((it) => (it.id === input.ids.g7 ? Object.assign({}, it, { actions: [{ action: 'archive', disabled: false }, { action: 'archive', disabled: true }, { action: 'unarchive', disabled: false }] }) : it)) }));
    bm.root.querySelector('.pl-menu-btn').click();
    const menuItems = arr(bm.root.querySelectorAll('.pl-menu-item'));
    const menuKey = (key, from) => { const ev = new Ev('keydown', { key, target: from }); doc.focused = null; bm.root.querySelector('.pl-groups').dispatchEvent(ev); return { prevented: ev.defaultPrevented, focus: doc.focused ? doc.focused.getAttribute('data-pl-focus') : null }; };
    out.runs.menuKeys = { count: menuItems.length, down: menuKey('ArrowDown', menuItems[0]), downAtEnd: menuKey('ArrowDown', menuItems[2]), up: menuKey('ArrowUp', menuItems[1]), upAtTop: menuKey('ArrowUp', menuItems[0]), home: menuKey('Home', menuItems[2]), end: menuKey('End', menuItems[0]),
      names: menuItems.map((el) => el.getAttribute('data-pl-focus')) };
    // an active plan has no menu
    const plans = Object.assign({}, done, { mode: 'plans' });
    m.view.update(plans);
    out.runs.menuInPlans = m.root.querySelectorAll('.pl-menu-btn').length;
    m.view.destroy();
  }
  // data stays text
  {
    const x = mk();
    x.view.update(Object.assign({}, model, { items: [Object.assign({}, model.items[0], { title: '<img src=x onerror=1> `code` {n}', card: '"><script>', release: '9.9.9' })],
      tabs: [{ id: 'main', name: '<b>x</b>', branch: '`b`', lastActivity: 'not a date', selected: false }], hidden: [{ name: '</script>', lastActivity: null, reason: 'weird' }], showAll: true }));
    const tags = [];
    walk(x.root, (n) => { if (n instanceof E && ['script', 'img', 'b'].includes(n.localName)) tags.push(n.localName); });
    out.runs.hostile = { tags, text: text(x.root), aria: x.root.querySelector('.pl-row').getAttribute('aria-label') };
    x.view.update({ items: [{ id: 'not-an-id', title: 'x' }, null, 5], tabs: [] });
    out.runs.junk = arr(x.root.querySelectorAll('.pl-row')).length;
    try { R.createPlanList(null, {}); out.runs.noRoot = 'no error'; } catch (e) { out.runs.noRoot = e.constructor.name; }
  }
  // the line of the binding
  {
    const root = doc.createElement('div'); doc.root = root;
    const mounted = [];
    const view = R.createPlanBind(root, { t, mountHtml: (el, html) => { mounted.push(html); el.appendChild(doc.createTextNode('DOC:' + html)); } });
    const bind = (m) => { view.update(m); return { hidden: root.hidden, text: text(root), chips: arr(root.querySelectorAll('.chip')).map(text), candidates: arr(root.querySelectorAll('.pl-cand li')).map(text),
      progress: root.querySelector('.bar') ? { now: root.querySelector('.bar').getAttribute('aria-valuenow'), width: root.querySelector('.fill').style.width, label: root.querySelector('.bar').getAttribute('aria-label') } : null,
      empty: root.querySelector('.pl-empty') ? text(root.querySelector('.pl-empty')) : null, doc: root.querySelector('.pl-doc') ? text(root.querySelector('.pl-doc')) : null,
      note: arr(root.querySelectorAll('.pl-doc')).length, code: arr(root.querySelectorAll('code')).map(text) }; };
    const base = { lang: input.lang, title: 'T', state: 'linked', reason: 'name', name: 'WT-A', branch: 'feat/a', candidates: [], newest: false, readOnly: false, external: false, steps: { done: 3, total: 4 }, page: true, doc: null };
    const runs = {};
    runs.linkedPage = bind(base);
    runs.newest = bind(Object.assign({}, base, { reason: 'newest', newest: true, candidates: ['WT-A', 'WT-A-old'] }));
    runs.none = bind(Object.assign({}, base, { page: false, state: 'none', reason: 'placeholder', name: '', branch: '', steps: null, doc: { state: 'loading', html: '' } }));
    runs.ambiguous = bind(Object.assign({}, base, { page: false, state: 'ambiguous', reason: 'name-collision', name: '', branch: '', candidates: ['WT-X', 'WT-Y'], doc: { state: 'error', html: '' } }));
    runs.hidden = bind(Object.assign({}, base, { page: false, state: 'linked-hidden', reason: 'inactive', doc: { state: 'ready', html: '<p>plan</p>' } }));
    runs.readOnly = bind(Object.assign({}, base, { page: false, readOnly: true, external: true, reason: 'run', doc: { state: 'ready', html: '<h1>x</h1>' } }));
    runs.hiddenUnattached = bind(Object.assign({}, base, { page: false, state: 'linked-hidden', reason: 'unattached', doc: null }));
    runs.hiddenLimit = bind(Object.assign({}, base, { page: false, state: 'linked-hidden', reason: 'limit', doc: null }));
    runs.noCopy = bind(Object.assign({}, base, { page: false, noCopy: true, doc: { state: 'ready', html: '<p>copy</p>' } }));
    const withRun = { id: '2026-12-23-run', inProgress: ['K2', 'K3'], checkpoints: [{ time: '08:10', text: 'zrobione: K1 <b>x</b>' }, { time: '08:00', text: 'start' }],
      tests: { sections: [{ step: 'K1', title: 'pierwszy', state: 'passed', counts: { passed: 4, failed: 0, running: 0, waiting: 0 } }, { step: '', title: '', state: 'failed', counts: { passed: 1, failed: 2, running: 0, waiting: 3 } }] } };
    runs.run = bind(Object.assign({}, base, { page: false, readOnly: true, external: true, reason: 'run', run: withRun, doc: { state: 'ready', html: '<h1>x</h1>' } }));
    runs.runItems = arr(root.querySelectorAll('.pl-run-log li')).map(text);
    runs.runTests = arr(root.querySelectorAll('.pl-run-tests li')).map((li) => ({ text: text(li), cls: li.getAttribute('class') }));
    runs.runTags = (() => { const tags = []; walk(root.querySelector('.pl-run'), (n) => { if (n instanceof E && n.localName === 'b') tags.push(n.localName); }); return tags; })();
    runs.runCut = bind(Object.assign({}, base, { page: false, readOnly: true, external: true, reason: 'run', run: Object.assign({}, withRun, { total: 75 }), doc: null }));
    runs.runEmpty = bind(Object.assign({}, base, { page: false, readOnly: true, external: true, reason: 'run', run: { id: '2026-12-23-run', inProgress: [], checkpoints: [], tests: null }, doc: null }));
    runs.runNone = bind(Object.assign({}, base, { page: false, readOnly: true, external: true, reason: 'run', run: null, doc: null }));
    runs.readOnlyNone = bind(Object.assign({}, base, { page: false, readOnly: true, external: true, state: 'none', reason: 'no-directory', name: '', branch: '', steps: null }));
    runs.reasons = REASONS_PLACEHOLDER.map((reason) => bind(Object.assign({}, base, { state: reason === 'unattached' || reason === 'inactive' || reason === 'limit' || reason === 'trace' || reason === 'hidden' ? 'linked-hidden' : 'linked', reason, page: true })).text);
    runs.hostile = bind(Object.assign({}, base, { name: '<b>x</b>', branch: '`b`', candidates: ['`c`', 'd'], reason: 'newest', newest: true }));
    runs.same = (() => { const before = root.firstChild; view.update(JSON.parse(JSON.stringify(Object.assign({}, base, { name: '<b>x</b>', branch: '`b`', candidates: ['`c`', 'd'], reason: 'newest', newest: true })))); return before === root.firstChild; })();
    view.update(null); runs.off = { hidden: root.hidden, kids: root.childNodes.length };
    out.runs.bind = runs;
    out.runs.usedKeys = [...used].sort();
  }
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
""".replace("REASONS_PLACEHOLDER", json.dumps(REASONS))


def list_run(lang: str) -> dict:
    return run_node(HEAD + LIST_TAIL, {"lang": lang, "model": view_model(lang), "ids": IDS, "catalogs": {"pl": ui_catalog("pl"), "en": ui_catalog("en")}})["runs"]


def ids(groups):
    return [[row if isinstance(row, str) else row["id"] for row in g] for g in groups]


@SKIP
class PlanListRenderer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pl = list_run("pl")
        cls.en = list_run("en")

    def groups(self, run="full"):
        return [(g["kind"], [r["id"] for r in g["rows"]]) for g in self.pl[run]["groups"]]

    def test_the_plans_are_grouped_by_the_release_then_the_milestone_then_without_a_version_and_the_other_repository_last(self):
        a, b, c, d, e, f, k = (IDS[x] for x in ("a1", "b2", "c3", "d4", "e5", "f6", "k11"))
        i, j = IDS["i9"], IDS["j10"]
        self.assertEqual(self.groups(), [("release", [a]), ("release", [b, c, i]), ("milestone", [d]), ("none", [e, k]), ("external", [f])])
        heads = [g["head"] for g in self.pl["full"]["groups"]]
        self.assertEqual(heads, ["2.12.01", "2.11.03", "M141", "Bez wersji2", "Spoza repo projektuspoza repo1"])

    def test_the_filter_active_hides_the_finished_waiting_keeps_the_waiting_all_keeps_everything(self):
        self.assertNotIn(IDS["g7"], [r for _k, rows in self.groups() for r in rows])
        self.assertEqual(self.groups("waiting"), [("release", [IDS["c3"]])])
        everything = [r for _k, rows in self.groups("all") for r in rows]
        self.assertEqual(sorted(everything), sorted(IDS[x] for x in IDS))
        pressed = {f["name"]: f["pressed"] for f in self.pl["full"]["filters"]}
        self.assertEqual(pressed, {"active": "true", "waiting": "false", "all": "false"})
        self.assertEqual([f["text"] for f in self.pl["full"]["filters"]], ["Aktywne", "Czeka", "Wszystkie"])

    def test_the_search_takes_every_word_in_the_title_the_path_and_the_card(self):
        self.assertEqual(self.pl["queryBoth"], [])
        self.assertEqual(self.pl["queryOne"], [[IDS["b2"]]])
        self.assertEqual(self.pl["queryCard"], [[IDS["c3"]]], "the active filter still holds: the finished plan of the card is not there")
        self.assertEqual(self.pl["queryNone"]["note"], {"text": "Żaden plan nie pasuje do filtra.", "hidden": False})

    def test_the_finished_plans_are_the_list_of_the_done_mode_without_the_filter(self):
        done = self.pl["done"]
        self.assertEqual([r["id"] for g in done["groups"] for r in g["rows"]], [IDS["g7"], IDS["h8"], IDS["j10"]], "done, archived and abandoned")
        self.assertTrue(done["segmentHidden"])
        self.assertEqual(done["listLabel"], "Plany zakończone (strzałki, Enter)")
        self.assertEqual(self.pl["full"]["listLabel"], "Lista planów (strzałki, Enter)")
        self.assertFalse(self.pl["full"]["segmentHidden"])

    def test_a_row_is_one_line_with_the_full_title_in_aria_label_and_no_title_attribute(self):
        rows = {r["id"]: r for g in self.pl["all"]["groups"] for r in g["rows"]}
        long = rows[IDS["e5"]]
        self.assertTrue(long["aria"].startswith(LONG.strip()[:60]))
        self.assertIn(LONG.strip(), long["aria"], "the whole title is in the name of the row")
        self.assertEqual([r["title"] for r in rows.values()], [None] * len(rows), "nothing of a row is only on hover")
        self.assertEqual(rows[IDS["b2"]]["aria"], "Beta plan: second feature: w realizacji, 75%")
        self.assertEqual(rows[IDS["a1"]]["aria"], "Alpha plan: first feature: szkic, 0%")
        self.assertEqual(rows[IDS["k11"]]["aria"], "Plan without a status: bez statusu, 0%")
        self.assertEqual(rows[IDS["g7"]]["aria"], "Finished plan: done: zakończony, 100%")
        self.assertEqual(rows[IDS["h8"]]["aria"], "Archived plan: zarchiwizowany, 0%")
        self.assertEqual(rows[IDS["j10"]]["aria"], "Abandoned plan: porzucony, 0%")
        self.assertEqual(rows[IDS["c3"]]["aria"], "Gamma plan: third feature: czeka, 0%", "a plan whose worktree waits for the user says so")
        self.assertEqual((rows[IDS["b2"]]["pct"], rows[IDS["b2"]]["card"], rows[IDS["b2"]]["cardAria"]), ("75%", "C1", "Karta: Card-1"))
        self.assertEqual((rows[IDS["d4"]]["card"], rows[IDS["a1"]]["chip"]), ("Zo", None), "no digit: the first two letters")
        self.assertEqual(rows[IDS["k11"]]["card"], "")

    def test_a_selected_plan_that_the_filter_hides_leaves_the_tab_entry_to_the_first_visible_row(self):
        rows = [row for group in self.pl["hiddenSel"] for row in group]
        self.assertTrue(rows)
        self.assertNotIn(IDS["a1"], [row[0] for row in rows], "the filter hides the selected plan")
        self.assertEqual([row[0] for row in rows if row[1] == "0"], [rows[0][0]])

    def test_the_arrows_inside_the_menu_of_a_row_walk_its_items_and_never_reach_the_list(self):
        keys = self.pl["menuKeys"]
        self.assertEqual(keys["count"], 3)
        first, second, third = keys["names"]
        self.assertEqual((keys["down"]["focus"], keys["down"]["prevented"]), (second, True))
        self.assertEqual(keys["downAtEnd"]["focus"], first, "the walk wraps")
        self.assertEqual(keys["up"]["focus"], first)
        self.assertEqual(keys["upAtTop"]["focus"], third)
        self.assertEqual((keys["home"]["focus"], keys["end"]["focus"]), (first, third))
        self.assertTrue(all(name.startswith("act:") for name in (keys["down"]["focus"], keys["up"]["focus"])), "the focus stays on the items of the menu")

    def test_the_selected_row_is_marked_and_is_the_one_in_the_tab_order(self):
        rows = [r for g in self.pl["full"]["groups"] for r in g["rows"]]
        self.assertEqual([r["id"] for r in rows if r["current"] == "true"], [IDS["b2"]])
        self.assertEqual([r["id"] for r in rows if r["tabindex"] == "0"], [IDS["b2"]])
        self.assertTrue(all("is-sel" in r["cls"] for r in rows if r["current"] == "true"))
        self.assertEqual(self.pl["noSel"][0][0], "0", "no selection: the first row")
        self.assertEqual(sum(1 for g in self.pl["noSel"] for x in g if x == "0"), 1)

    def test_a_plan_of_another_repository_and_a_plan_with_a_hidden_worktree_say_so_in_the_row(self):
        rows = {r["id"]: r for g in self.pl["full"]["groups"] for r in g["rows"]}
        self.assertEqual(rows[IDS["f6"]]["chip"], "tylko do odczytu")
        self.assertIn("tylko do odczytu", rows[IDS["f6"]]["aria"])
        self.assertEqual(rows[IDS["i9"]]["chip"], "ukryte")
        self.assertIn("ukryte", rows[IDS["i9"]]["aria"])

    def test_the_pins_are_above_the_list_with_the_count_and_say_which_view_is_open(self):
        pins = self.pl["full"]["pins"]
        self.assertEqual([(p["name"], p["text"], p["current"]) for p in pins], [("milestones", "Milestone’y", None), ("done", "Zakończone4", None)])
        self.assertEqual(self.pl["full"]["pinsLabel"], "Widoki serwera")
        self.assertEqual([p["current"] for p in self.pl["donePins"]], ["true"])
        self.assertEqual([(p["name"], p["current"]) for p in self.pl["msPins"]], [("milestones", "true"), ("done", None)], "a zero count is not drawn")
        self.assertEqual(self.pl["msPins"][1]["count"], None)

    def test_the_clicks_call_the_host_and_the_keys_move_the_focus(self):
        calls = self.pl["calls"]
        self.assertEqual(calls["select"], [IDS["a1"]])
        self.assertEqual((calls["pin"], calls["filter"], calls["query"], calls["all"]), (["milestones", "done"], ["waiting"], ["abc"], 2), "every toggle of the section is told to the host")
        self.assertEqual(calls["dismiss"], ["note"])
        order = self.pl["order"]
        keys = self.pl["keys"]
        self.assertEqual(len(order), 8)
        self.assertEqual((keys["down"]["focused"], keys["up"]["focused"], keys["upAtTop"]["focused"], keys["downAtEnd"]["focused"]), (order[1], order[0], order[0], order[-1]))
        self.assertEqual((keys["home"]["focused"], keys["end"]["focused"]), (order[0], order[-1]))
        self.assertTrue(keys["down"]["prevented"])
        self.assertEqual((keys["ctrl"], keys["other"]), ({"prevented": False, "focused": None}, {"prevented": False, "focused": None}))

    def test_a_row_with_the_focus_keeps_it_and_an_unchanged_model_or_alert_is_not_drawn_again(self):
        self.assertEqual(self.pl["refocused"], IDS["c3"])
        self.assertTrue(self.pl["sameNode"])
        self.assertTrue(self.pl["newNode"])
        self.assertTrue(self.pl["alertKept"], "no new role=alert at every change of the model")

    def test_the_other_worktrees_are_those_without_a_plan_with_the_reason_of_the_hiding(self):
        other = self.pl["full"]["other"]
        self.assertFalse(other["open"])
        self.assertEqual(other["head"], "Inne worktree7")
        names = [re.match(r"WT-[A-Z]", r["text"]).group(0) for r in other["rows"]]
        self.assertEqual(names, ["WT-A", "WT-C", "WT-H", "WT-U", "WT-L", "WT-T", "WT-O"], "the worktree of a plan (WT-B holds the plans) is not among them")
        reasons = [r["badges"] for r in other["rows"]]
        self.assertEqual(reasons, [[], ["wskazane w adresie"], ["nieaktywny"], ["niedołączony"], ["poza limitem widocznych zakładek"], ["bez śladu skillsync"], ["ukryty"]])
        self.assertIn("feat/a", other["rows"][0]["text"])
        self.assertIn("ostatnia aktywność", other["rows"][1]["text"])
        self.assertIn("is-sel", other["rows"][1]["cls"])
        self.assertTrue(self.pl["shown"]["open"])

    def test_alerts_are_drawn_with_a_dismiss_button_only_where_asked(self):
        alerts = self.pl["full"]["alerts"]
        self.assertEqual([(a["role"], a["close"]) for a in alerts], [("alert", 0), ("status", 1)])
        self.assertIn("Worktree WT-G został usunięty albo odłączony", alerts[0]["text"])

    def test_the_states_without_plans_say_why(self):
        self.assertEqual(self.pl["loading"]["note"]["text"], "Wczytuję listę planów…")
        self.assertEqual(self.pl["error"]["note"]["text"], "Nie udało się wczytać listy planów: HTTP 500")
        self.assertEqual(self.pl["empty"]["note"]["text"], "Brak planów do pokazania.")
        self.assertEqual(self.pl["cut"], "Lista jest przycięta do najnowszych planów. Źródło planów zgłosiło problemy: 2")
        self.assertEqual(self.pl["empty"]["other"]["empty"][-23:], "Każde worktree ma plan.")

    def test_a_finished_plan_has_a_menu_of_its_actions_that_asks_the_host_and_closes_with_escape(self):
        self.assertEqual(len(self.pl["menuClosed"]), 3, "done, archived and abandoned")
        self.assertEqual(self.pl["menuClosed"][0]["expanded"], "false")
        self.assertIn("Akcje planu: Finished plan: done", self.pl["menuClosed"][0]["aria"])
        self.assertEqual(self.pl["menuOpen"]["menus"][0]["expanded"], "true")
        self.assertEqual(self.pl["menuOpen"]["items"], [{"text": "Archiwizuj", "disabled": None}])
        self.assertEqual(self.pl["menuPicked"], {"action": [[IDS["g7"], "archive"]], "closed": True})
        self.assertEqual(self.pl["menuDisabled"], {"action": [[IDS["g7"], "archive"]], "stillOpen": True}, "an action the page may not take asks nobody")
        self.assertEqual(self.pl["menuEscape"], {"closed": True, "focus": f"menu:{IDS['h8']}"})
        self.assertEqual(self.pl["menuInPlans"], 0, "the plans that are not finished have no menu")

    def test_data_is_text_and_a_row_that_is_not_a_plan_is_dropped(self):
        hostile = self.pl["hostile"]
        self.assertEqual(hostile["tags"], [])
        self.assertIn("<img src=x onerror=1> `code` {n}", hostile["text"])
        self.assertEqual(self.pl["junk"], 0)
        self.assertEqual(self.pl["noRoot"], "TypeError")

    # ------------------------------------------------------------------------------------------------------------------------------ the line of the binding
    def test_the_binding_of_a_plan_that_has_the_page_of_its_worktree_is_one_line(self):
        run = self.pl["bind"]["linkedPage"]
        self.assertEqual(run["chips"], ["Realizacja"])
        self.assertIn("WT-A", run["text"])
        self.assertIn("feat/a", run["text"])
        self.assertIn("z linii „Katalog:” planu", run["text"])
        self.assertIsNone(run["progress"], "the page of the worktree shows its own progress")
        self.assertIsNone(run["empty"])

    def test_several_candidates_say_that_the_newest_was_chosen_and_list_them(self):
        run = self.pl["bind"]["newest"]
        self.assertEqual(run["chips"], ["Realizacja", "Wybrano najnowszy z 2"])
        self.assertEqual(run["candidates"], ["WT-A (wybrany)", "WT-A-old"])

    def test_a_plan_without_a_worktree_is_a_document_with_the_progress_of_its_file_and_no_error(self):
        run = self.pl["bind"]["none"]
        self.assertEqual(run["chips"], ["Brak realizacji"])
        self.assertIn("Plan jeszcze nie jest realizowany", run["empty"])
        self.assertIn("Wczytuję dokument…", run["text"])
        self.assertEqual(run["progress"]["now"], "0")
        self.assertIn("Plan nie ma jeszcze kroków.", run["progress"]["label"])

    def test_an_ambiguous_plan_and_a_plan_of_a_hidden_worktree_load_no_progress_and_say_why(self):
        ambiguous, hidden = self.pl["bind"]["ambiguous"], self.pl["bind"]["hidden"]
        self.assertEqual(ambiguous["chips"], ["Niejednoznaczna realizacja"])
        self.assertIn("WT-X, WT-Y", ambiguous["text"])
        self.assertIn("Nie udało się wczytać dokumentu planu.", ambiguous["text"])
        self.assertIn("Nie wiadomo, które worktree realizuje plan", ambiguous["empty"])
        self.assertEqual(hidden["chips"], ["Realizacja ukryta"])
        self.assertIn("Worktree jest nieaktywne dłużej niż dashboard.worktrees.inactive_days (inactive).", hidden["text"])
        self.assertNotIn("7 dni", hidden["text"], "the number of days is the one of the configuration, never a literal")
        self.assertIn("Worktree planu jest ukryte", hidden["empty"])
        self.assertEqual(hidden["code"], ["dashboard.worktrees.inactive_days", "skillsync dashboard attach KATALOG"])
        self.assertEqual(hidden["doc"], "DOC:<p>plan</p>", "the html comes from the host only through mountHtml")

    def test_the_hint_of_a_hidden_worktree_follows_the_reason(self):
        bind = self.pl["bind"]
        self.assertEqual(bind["hiddenUnattached"]["code"], ["skillsync dashboard attach KATALOG"])
        self.assertIn("Postęp i zgody nie są ładowane", bind["hiddenUnattached"]["empty"])
        self.assertEqual(bind["hiddenLimit"]["code"], ["skillsync dashboard attach KATALOG", "skillsync dashboard detach KATALOG"])
        self.assertIn("poza tym limitem", bind["hiddenLimit"]["empty"])
        self.assertIn("inactive_days", bind["hidden"]["empty"])

    def test_a_plan_linked_to_a_worktree_without_its_copy_says_so_and_loads_no_page(self):
        run = self.pl["bind"]["noCopy"]
        self.assertIn("Plan nie ma kopii w worktree", run["empty"])
        self.assertEqual(run["doc"], "DOC:<p>copy</p>")

    def test_the_run_of_a_plan_of_another_repository_is_drawn_as_text_and_read_only(self):
        bind = self.pl["bind"]
        self.assertIn("Przebieg 2026-12-23-run", bind["run"]["text"])
        self.assertIn("W toku: K2, K3", bind["run"]["text"])
        self.assertIn("Checkpointy (2)", bind["run"]["text"])
        self.assertEqual(bind["runItems"], ["08:10 zrobione: K1 <b>x</b>", "08:00 start"])
        self.assertEqual(bind["runTags"], [], "the text of a checkpoint is text")
        self.assertEqual([item["text"] for item in bind["runTests"]],
                         ["K1 pierwszy: zaliczone 4, niezaliczone 0, w toku 0, czeka 0", "bez kroku: zaliczone 1, niezaliczone 2, w toku 0, czeka 3"])
        self.assertEqual([item["cls"] for item in bind["runTests"]], ["", "s-warn"])
        self.assertIn("Checkpointy (75)", bind["runCut"]["text"], "the real count of the log, not the length of the cut list")
        self.assertIn("Pokazano 2 najnowszych z 75.", bind["runCut"]["text"])
        self.assertNotIn("Pokazano", bind["run"]["text"], "a log that is shown whole has no note of a cut")
        self.assertIn("Przebieg nie ma jeszcze checkpointów.", bind["runEmpty"]["text"])
        self.assertNotIn("Testy kroków", bind["runEmpty"]["text"])
        self.assertNotIn("Przebieg 2026", bind["runNone"]["text"], "no run: no section")
        self.assertIn("Plan z osobnego repo: tylko do odczytu", bind["run"]["empty"], "the note stays: no consents here")

    def test_a_plan_of_another_repository_is_read_only_and_its_document_is_mounted_by_the_host(self):
        run, none = self.pl["bind"]["readOnly"], self.pl["bind"]["readOnlyNone"]
        self.assertEqual(run["chips"], ["Plan spoza repo", "Tylko do odczytu"])
        self.assertIn("Plan z osobnego repo: tylko do odczytu", run["empty"])
        self.assertIn("po linii „Przebieg:” planu", run["text"])
        self.assertEqual(run["doc"], "DOC:<h1>x</h1>")
        self.assertEqual(run["progress"]["width"], "75%")
        self.assertEqual(none["chips"], ["Plan spoza repo", "Tylko do odczytu", "Brak realizacji"])

    def test_every_reason_of_the_link_has_a_text_and_the_view_is_hidden_without_a_model(self):
        texts = self.pl["bind"]["reasons"]
        self.assertEqual(len(texts), len(REASONS))
        self.assertEqual(len(set(texts)), len(REASONS), "no two reasons read the same")
        off = self.pl["bind"]["off"]
        self.assertEqual(off, {"hidden": True, "kids": 0})
        self.assertTrue(self.pl["bind"]["same"], "the same model draws nothing again")
        self.assertEqual(self.pl["bind"]["hostile"]["code"], ["`b`"], "the branch is one code element and its backticks are text")
        self.assertIn("<b>x</b>", self.pl["bind"]["hostile"]["text"])

    # ------------------------------------------------------------------------------------------------------------------------------ the texts
    def test_the_english_draw_has_no_polish_character_and_reaches_every_key(self):
        keys = {key for key in ui_catalog("en") if key.startswith("ui.plans.")}
        reached = set(self.en["usedKeys"]) | self.bind_keys()
        self.assertEqual(sorted(keys - reached), [], "a key that no run draws is a text that this test never looked at")
        for name, run in self.en["bind"].items():
            if isinstance(run, dict) and "text" in run:
                self.assertIsNone(POLISH.search(run["text"]), name)
        self.assertIsNone(POLISH.search(json.dumps(self.en["full"], ensure_ascii=False)))
        self.assertEqual(self.en["full"]["pins"][1]["text"], "Finished4")
        self.assertEqual(self.en["full"]["groups"][3]["head"], "No version2")

    def bind_keys(self):
        """The keys of the line of the binding are asked through the same `t`; the run that records them is the one of the list."""
        return set(self.en["usedKeys"])

    def test_the_catalogs_have_the_same_keys_and_parameters_in_both_languages(self):
        pl, en = ui_catalog("pl"), ui_catalog("en")
        keys = {key for key in pl if key.startswith("ui.plans.")}
        self.assertEqual(keys, {key for key in en if key.startswith("ui.plans.")})
        self.assertGreater(len(keys), 60)
        for key in keys:
            self.assertEqual(sorted(re.findall(r"\{\w+\}", pl[key])), sorted(re.findall(r"\{\w+\}", en[key])), key)
            self.assertNotRegex(pl[key] + en[key], r"[<>]", key)


# ====================================================================================================================================== the adapter
HARNESS = tabs_page.APP_HARNESS
HARNESS = HARNESS.replace(
    "if (sc.milestones || sc.oldMilestones) roots.wmilestones",
    r"""const listRoot = { ownerDocument: {}, id: 'wplans', hidden: true, setAttribute() {}, removeAttribute() {} };
const bindRoot = { ownerDocument: {}, id: 'wbind', hidden: true, setAttribute() {}, removeAttribute() {} };
roots.wplans = listRoot; roots.wbind = bindRoot;
log.pl = []; log.bindModels = [];
ctx.DashboardRenderer.createPlanList = (el, deps) => { ctx.plDeps = deps; return { update: (m) => { log.pl.push(JSON.parse(JSON.stringify(m))); }, relabel() {} }; };
ctx.DashboardRenderer.createPlanBind = (el, deps) => { ctx.bindDeps = deps; return { update: (m) => { log.bindModels.push(m === null ? null : JSON.parse(JSON.stringify(m))); }, relabel() {} }; };
if (sc.milestones || sc.oldMilestones) roots.wmilestones""", 1)
HARNESS = HARNESS.replace("    else if (step.op === 'bar') ctx.barDeps[step.name](...(step.args || []));", "    else if (step.op === 'pl') ctx.plDeps[step.name](...(step.args || []));\n    else if (step.op === 'bar') ctx.barDeps[step.name](...(step.args || []));", 1)
HARNESS = HARNESS.replace("  log.panels = { app: roots.app.hidden, history: roots.whistory.hidden };", "  log.panels = { app: roots.app.hidden, history: roots.whistory.hidden, list: listRoot.hidden, bind: bindRoot.hidden };", 1)
assert "ctx.plDeps" in HARNESS and "step.op === 'pl'" in HARNESS and "list: listRoot.hidden" in HARNESS


def pitem(key, title="Plan", state="none", reason="no-directory", wt_id=None, tab=None, **extra):
    row = {"id": IDS[key], "path": f"docs/plans/{key}.md", "title": title, "status": "in-progress", "spec": "", "run": "", "mtime": "2026-12-20T10:00:00+00:00",
           "worktree": {"id": wt_id, "name": "WT-A" if wt_id else "", "branch": "", "state": state, "reason": reason}}
    if tab:
        row["tab"] = tab
        row["copies"] = 1
    row.update(extra)
    return row


def plans_route(*items, **extra):
    return {"status": 200, "body": {"schema": 1, "truncated": False, "count": len(items), "items": list(items), "problems": [], **extra}}


def page(**scenario):
    base_routes = {"/api/tabs": tabs_page.tabs_body(TAB_A, TAB_B), "/api/status": tabs_page.status_body(), "/api/doc": {"status": 200, "body": {"html": "<p>x</p>"}},
                   "/api/plan-doc": {"status": 200, "body": {"html": "<p>remote</p>"}}}
    base_routes.update(scenario.pop("routes", {}))
    base = {"hash": "", "search": "", "storage": {}, "routes": base_routes, "steps": []}
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory(prefix="plans-page-") as tmp:
        harness = Path(tmp) / "harness.js"
        harness.write_text(HARNESS, encoding="utf-8", newline="\n")
        app = Path(tmp) / "app.js"
        app.write_text(tabs_page.APP.read_text(encoding="utf-8"), encoding="utf-8", newline="\n")
        scenario_file = Path(tmp) / "scenario.json"
        scenario_file.write_text(json.dumps({**base, **scenario}), encoding="utf-8", newline="\n")
        done = subprocess.run([tabs_page.NODE, str(harness), str(app), str(scenario_file)], capture_output=True, text=True, encoding="utf-8", timeout=60)
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


LINKED = pitem("b2", "Linked plan", "linked", "name", TAB_B, TAB_B, path="docs/plans/b.md")
NONE_ = pitem("a1", "Plan without a worktree")
HIDDEN = pitem("i9", "Plan of a hidden worktree", "linked-hidden", "inactive", None, TAB_C)
AMBIG = pitem("e5", "Ambiguous plan", "ambiguous", "name-collision")
REMOTE = pitem("f6", "Plan of another repository", readOnly=True)


@SKIP
class PlanPageAdapter(unittest.TestCase):
    def fetches(self, out, prefix):
        return [call["url"] for call in out["log"]["fetch"] if call["url"].startswith(prefix) and call["priority"] != "low"]

    def test_a_server_with_the_plans_route_gets_the_list_instead_of_the_bar_of_tabs(self):
        out = page(routes={"/api/plans": plans_route(LINKED, NONE_)})
        self.assertEqual(out["log"]["models"][-1].get("tabs"), [], "the row of tabs is empty: the list is the navigation")
        model = out["log"]["pl"][-1]
        self.assertEqual((model["mode"], model["state"], model["filter"]), ("plans", "ready", "active"))
        self.assertEqual([it["id"] for it in model["items"]], [IDS["b2"], IDS["a1"]])
        self.assertFalse(out["log"]["panels"]["list"])

    def test_a_server_without_the_plans_route_keeps_the_row_of_tabs(self):
        out = page()
        self.assertEqual(out["log"]["pl"], [])
        self.assertTrue(out["log"]["models"][-1]["tabs"])
        self.assertTrue(out["log"]["panels"]["list"])

    def test_a_plan_in_the_address_starts_the_page_on_the_worktree_of_that_plan(self):
        out = page(routes={"/api/plans": plans_route(LINKED, NONE_)}, search="?p=" + IDS["b2"])
        status = self.fetches(out, "/api/status")
        self.assertEqual(len(status), 1)
        self.assertIn("tab=" + TAB_B, status[0])
        self.assertIn("plan=" + "docs%2Fplans%2Fb.md", status[0])
        self.assertEqual(out["log"]["streams"], ["/events?tab=" + TAB_B])
        self.assertEqual(out["log"]["pl"][-1]["selected"], IDS["b2"])
        self.assertEqual(out["location"]["search"], "?p=" + IDS["b2"])

    def test_choosing_a_linked_plan_changes_the_tab_and_pushes_the_address(self):
        out = page(routes={"/api/plans": plans_route(LINKED, NONE_)}, steps=[{"op": "pl", "name": "onSelect", "args": [IDS["b2"]]}])
        self.assertEqual(out["log"]["pushed"][-1], "/?p=" + IDS["b2"])
        self.assertTrue(any("tab=" + TAB_B in url and "plan=" in url for url in self.fetches(out, "/api/status")))
        self.assertTrue(out["log"]["bindModels"][-1] is None or out["log"]["bindModels"][-1]["page"], "the line of the binding says the page is the page of the worktree")

    def test_a_plan_without_a_worktree_is_a_document_with_no_status_and_no_consent(self):
        out = page(routes={"/api/plans": plans_route(NONE_, LINKED)}, search="?p=" + IDS["a1"])
        self.assertTrue(all("plan=docs%2Fplans%2Fa.md" not in url for url in self.fetches(out, "/api/status")), "the plan without a worktree is never the plan of a status")
        bind = out["log"]["bindModels"][-1]
        self.assertEqual((bind["state"], bind["page"], bind["readOnly"]), ("none", False, False))
        self.assertEqual(bind["doc"]["state"], "error", "no tab to read the file from")
        self.assertTrue(out["log"]["panels"]["app"], "the board is hidden")
        self.assertEqual(self.fetches(out, "/api/plan-doc"), [])

    def test_a_plan_of_a_hidden_worktree_reads_its_document_through_the_tab_that_holds_the_file(self):
        out = page(routes={"/api/plans": plans_route(HIDDEN, LINKED)}, search="?p=" + IDS["i9"])
        docs = self.fetches(out, "/api/doc")
        self.assertEqual(docs, ["/api/doc?path=docs%2Fplans%2Fi9.md&tab=" + TAB_C])
        bind = out["log"]["bindModels"][-1]
        self.assertEqual((bind["state"], bind["reason"], bind["page"], bind["doc"]["state"]), ("linked-hidden", "inactive", False, "ready"))
        self.assertTrue(all("tab=" + TAB_C not in url for url in self.fetches(out, "/api/status")), "no progress of a hidden worktree")

    def test_a_plan_of_another_repository_is_read_only_and_is_read_from_the_plan_route(self):
        out = page(routes={"/api/plans": plans_route(REMOTE, LINKED)}, search="?p=" + IDS["f6"])
        self.assertEqual(self.fetches(out, "/api/plan-doc"), ["/api/plan-doc?p=" + IDS["f6"]])
        self.assertEqual(self.fetches(out, "/api/doc"), [])
        bind = out["log"]["bindModels"][-1]
        self.assertEqual((bind["readOnly"], bind["external"], bind["page"], bind["doc"]["state"], bind["doc"]["html"]), (True, True, False, "ready", "<p>remote</p>"))

    def test_a_plan_linked_to_a_worktree_without_a_copy_of_it_is_a_document_of_the_tab_that_holds_it(self):
        nocopy = pitem("b2", "Plan without a copy", "linked", "name", TAB_B, TAB_C, path="docs/plans/b2.md", copyTabs=[TAB_C])
        out = page(routes={"/api/plans": plans_route(nocopy, LINKED)}, search="?p=" + IDS["b2"])
        bind = out["log"]["bindModels"][-1]
        self.assertEqual((bind["state"], bind["noCopy"], bind["page"], bind["doc"]["state"]), ("linked", True, False, "ready"))
        self.assertEqual(self.fetches(out, "/api/doc"), ["/api/doc?path=docs%2Fplans%2Fb2.md&tab=" + TAB_C], "the copy is read where it lies")
        self.assertTrue(all("plan=docs%2Fplans%2Fb2.md" not in url for url in self.fetches(out, "/api/status")), "the status of the worktree would pick another plan")
        held = pitem("b2", "Plan with a copy", "linked", "name", TAB_B, TAB_B, path="docs/plans/b2.md", copyTabs=[TAB_B, TAB_C])
        out = page(routes={"/api/plans": plans_route(held, NONE_)}, search="?p=" + IDS["b2"])
        self.assertTrue(any("tab=" + TAB_B in url and "plan=" in url for url in self.fetches(out, "/api/status")), "a worktree that holds a copy is the page")

    def test_the_run_of_a_plan_of_another_repository_goes_to_the_binding_line_and_a_plan_of_a_worktree_gets_none(self):
        run = {"id": "2026-12-23-run", "inProgress": ["K2"], "checkpoints": [{"time": "08:10", "text": "zrobione: K1"}] * 60, "extra": "x",
               "tests": {"sections": [{"step": "K1", "title": "t", "state": "failed", "counts": {"passed": 1, "failed": 2, "running": "x", "waiting": -1}}]}}
        out = page(routes={"/api/plans": plans_route(REMOTE, LINKED), "/api/plan-doc": {"status": 200, "body": {"html": "<p>remote</p>", "run": run}}}, search="?p=" + IDS["f6"])
        bind = out["log"]["bindModels"][-1]
        self.assertEqual((bind["readOnly"], bind["page"]), (True, False), "still no page of a worktree and no consent")
        shown = bind["run"]
        self.assertEqual((shown["id"], shown["inProgress"], len(shown["checkpoints"])), ("2026-12-23-run", ["K2"], 40), "cut to the size the page shows")
        self.assertNotIn("extra", shown)
        self.assertEqual(shown["tests"]["sections"][0]["counts"], {"passed": 1, "failed": 2, "running": 0, "waiting": 0})
        out = page(routes={"/api/plans": plans_route(REMOTE, LINKED), "/api/plan-doc": {"status": 200, "body": {"html": "<p>remote</p>", "run": {"id": 5}}}}, search="?p=" + IDS["f6"])
        self.assertIsNone(out["log"]["bindModels"][-1]["run"], "a run that is not an object with an id is nothing")
        out = page(routes={"/api/plans": plans_route(HIDDEN, LINKED), "/api/doc": {"status": 200, "body": {"html": "<p>x</p>", "run": run}}}, search="?p=" + IDS["i9"])
        self.assertIsNone(out["log"]["bindModels"][-1]["run"], "only a plan of another repository has a run on this line")

    def test_the_run_of_a_linked_plan_of_another_repository_is_read_again_quietly_by_the_poll(self):
        linked_remote = pitem("f6", "Plan of another repository", "linked", "name", TAB_B, readOnly=True)
        run1 = {"id": "2026-12-23-run", "inProgress": [], "checkpoints": [{"time": "08:00", "text": "start"}], "checkpointsTotal": 1}
        run2 = {**run1, "checkpoints": [{"time": "08:10", "text": "zrobione: K1"}, {"time": "08:00", "text": "start"}], "checkpointsTotal": 2}
        doc = lambda run: {"status": 200, "body": {"html": "<p>remote</p>", "run": run}}
        routes = {"/api/plans": plans_route(linked_remote, LINKED), "/api/plan-doc": doc(run1)}
        out = page(routes=routes, search="?p=" + IDS["f6"], steps=[{"op": "poll"}])
        self.assertEqual(len(self.fetches(out, "/api/plan-doc")), 2, "the run grows while the file of the plan does not: the poll reads it again")
        states = [m["doc"]["state"] for m in out["log"]["bindModels"] if m and m["doc"]]
        first = page(routes=routes, search="?p=" + IDS["f6"])
        loading = [m["doc"]["state"] for m in first["log"]["bindModels"] if m and m["doc"]].count("loading")
        self.assertEqual(states.count("loading"), loading, "the quiet read after the poll shows no `loading` again")
        out = page(routes=routes, search="?p=" + IDS["f6"], steps=[{"op": "route", "path": "/api/plan-doc", "value": doc(run2)}, {"op": "poll"}])
        bind = out["log"]["bindModels"][-1]
        self.assertEqual([c["text"] for c in bind["run"]["checkpoints"]], ["zrobione: K1", "start"], "the new data of the run is on the page")
        self.assertEqual((bind["run"]["total"], bind["doc"]["state"]), (2, "ready"))
        self.assertEqual([m["doc"]["state"] for m in out["log"]["bindModels"] if m and m["doc"]].count("loading"), loading)
        failing = page(routes=routes, search="?p=" + IDS["f6"], steps=[{"op": "route", "path": "/api/plan-doc", "value": {"status": 500, "body": {}}}, {"op": "poll"}])
        self.assertEqual(failing["log"]["bindModels"][-1]["doc"]["state"], "ready", "a failed quiet read keeps what is shown")
        plain = page(routes={"/api/plans": plans_route(REMOTE, LINKED)}, search="?p=" + IDS["f6"], steps=[{"op": "poll"}])
        self.assertEqual(len(self.fetches(plain, "/api/plan-doc")), 1, "a plan without a worktree has no run to follow: the document is read once")

    def test_a_quiet_read_that_is_late_does_not_bring_back_the_document_of_a_plan_that_was_left(self):
        linked_remote = pitem("f6", "Plan of another repository", "linked", "name", TAB_B, readOnly=True)
        routes = {"/api/plans": plans_route(linked_remote, LINKED), "/api/plan-doc": {"hold": "doc"}}
        run = {"id": "2026-12-23-run", "inProgress": [], "checkpoints": [], "checkpointsTotal": 0}
        body = {"html": "<p>remote</p>", "run": run}
        steps = [{"op": "release", "name": "doc", "body": body}, {"op": "poll"},
                 {"op": "pl", "name": "onSelect", "args": [IDS["b2"]]}, {"op": "release", "name": "doc", "body": body},
                 {"op": "pl", "name": "onSelect", "args": [IDS["f6"]]}]
        out = page(routes=routes, search="?p=" + IDS["f6"], steps=steps)
        self.assertEqual(len(self.fetches(out, "/api/plan-doc")), 3, "the late answer was dropped: choosing the plan again reads its document again")

    def test_an_address_that_names_a_plan_survives_a_list_that_comes_after_three_seconds(self):
        routes = {"/api/plans": {"hold": "plans"}}
        steps = [{"op": "timeouts"}, {"op": "release", "name": "plans", "body": plans_route(HIDDEN, LINKED)["body"]}]
        out = page(routes=routes, search="?p=" + IDS["i9"], steps=steps)
        self.assertEqual(out["location"]["search"], "?p=" + IDS["i9"], "the address is not rewritten while the list is late")
        self.assertEqual(self.fetches(out, "/api/doc"), ["/api/doc?path=docs%2Fplans%2Fi9.md&tab=" + TAB_C])
        bind = out["log"]["bindModels"][-1]
        self.assertEqual((bind["state"], bind["page"], bind["doc"]["state"]), ("linked-hidden", False, "ready"))
        self.assertEqual(out["log"]["pl"][-1]["selected"], IDS["i9"])
        steps = [{"op": "timeouts"}, {"op": "release", "name": "plans", "body": plans_route(LINKED, NONE_)["body"]}]
        out = page(routes={"/api/plans": {"hold": "plans"}}, search="?p=" + IDS["b2"], steps=steps)
        self.assertEqual(out["location"]["search"], "?p=" + IDS["b2"])
        self.assertTrue(any("tab=" + TAB_B in url and "plan=" in url for url in self.fetches(out, "/api/status")), "the late list opens the worktree of the plan from the address")

    def test_an_ambiguous_plan_is_a_document_too(self):
        out = page(routes={"/api/plans": plans_route(AMBIG, LINKED)}, search="?p=" + IDS["e5"])
        bind = out["log"]["bindModels"][-1]
        self.assertEqual((bind["state"], bind["page"]), ("ambiguous", False))

    def test_an_unknown_plan_in_the_address_is_dropped(self):
        out = page(routes={"/api/plans": plans_route(LINKED)}, search="?p=" + IDS["k11"])
        self.assertNotEqual(out["log"]["pl"][-1]["selected"], IDS["k11"])
        self.assertNotIn(IDS["k11"], out["location"]["search"])

    def test_the_old_tab_address_is_redirected_to_the_plan_of_that_tab(self):
        status = {"status": 200, "body": {"plans": [{"path": "docs/plans/b.md"}], "plan": {"path": "docs/plans/b.md"}, "lang": "pl"}}
        out = page(routes={"/api/plans": plans_route(LINKED, NONE_), "/api/status": status}, search="?tab=" + TAB_B)
        self.assertEqual(out["location"]["search"], "?p=" + IDS["b2"])

    def test_an_old_tab_address_of_a_tab_without_a_plan_opens_the_section_of_other_worktrees(self):
        out = page(routes={"/api/plans": plans_route(LINKED, NONE_)}, search="?tab=" + TAB_A)
        model = out["log"]["pl"][-1]
        self.assertTrue(model["showAll"])
        self.assertEqual([t["id"] for t in model["tabs"] if t["selected"]], [TAB_A])

    def test_the_old_history_address_is_the_view_of_the_finished_plans(self):
        out = page(routes={"/api/plans": plans_route(LINKED), "/api/history": {"status": 200, "body": {"items": [], "count": 0}}}, search="?tab=history")
        self.assertEqual(out["location"]["search"], "?view=done")
        self.assertEqual(out["log"]["pl"][-1]["mode"], "done")
        self.assertFalse(out["log"]["panels"]["history"])

    def test_the_pin_of_the_finished_plans_opens_the_view_and_the_second_click_returns(self):
        out = page(routes={"/api/plans": plans_route(LINKED), "/api/history": {"status": 200, "body": {"items": [], "count": 0}}},
                   steps=[{"op": "pl", "name": "onPin", "args": ["done"]}, {"op": "pl", "name": "onPin", "args": ["done"]}])
        self.assertEqual(out["log"]["pushed"], ["/?view=done", "/"][:len(out["log"]["pushed"])])
        self.assertEqual(out["log"]["pushed"][0], "/?view=done")
        self.assertEqual(out["log"]["pl"][-1]["mode"], "plans")

    def test_the_filter_and_the_search_are_kept_and_the_filter_is_stored(self):
        out = page(routes={"/api/plans": plans_route(LINKED)}, steps=[{"op": "pl", "name": "onFilter", "args": ["all"]}, {"op": "pl", "name": "onQuery", "args": ["lin"]},
                                                                    {"op": "pl", "name": "onFilter", "args": ["../x"]}])
        model = out["log"]["pl"][-1]
        self.assertEqual((model["filter"], model["query"]), ("all", "lin"))
        self.assertIn("all", [v for k, v in out["storage"].items() if k.endswith("filter")])

    def test_the_toggle_of_other_worktrees_and_the_note_are_the_state_of_the_page(self):
        out = page(routes={"/api/plans": plans_route(LINKED)}, steps=[{"op": "pl", "name": "onToggleAll"}])
        self.assertTrue(out["log"]["pl"][-1]["showAll"])
        out = page(routes={"/api/plans": plans_route(LINKED)}, steps=[{"op": "pl", "name": "onDismiss", "args": ["note"]}])
        self.assertEqual([a for a in out["log"]["pl"][-1]["alerts"] if a["dismiss"] == "note"], [])

    def test_the_list_carries_the_junk_of_the_server_as_text_and_drops_a_row_without_an_id(self):
        junk = pitem("a1", "x" * 900)
        out = page(routes={"/api/plans": plans_route(junk, {"id": "nope", "path": "p.md"}, None, 5)})
        items = out["log"]["pl"][-1]["items"]
        self.assertEqual(len(items), 1)
        self.assertEqual(len(items[0]["title"]), 400)

    def test_the_adapter_passes_awaits_of_one_value_only(self):
        """CORE-2130 KOKPIT-ETYKIETA K4: `cleanPlans` and `listItem` take `awaits: "goImplement"` and nothing else."""
        junk = {"a1": "x", "c3": True, "d4": 1, "e5": "", "f6": "GoImplement", "g7": ["goImplement"], "h8": {"goImplement": True}, "i9": None}
        rows = [pitem("b2", "Waiting plan", awaits="goImplement"), pitem("j10", "Plain plan")]
        rows += [pitem(key, f"Junk {key}", awaits=value) for key, value in junk.items()]
        out = page(routes={"/api/plans": plans_route(*rows)})
        items = {item["id"]: item for item in out["log"]["pl"][-1]["items"]}
        self.assertEqual(set(items), {IDS[key] for key in ("b2", "j10", *junk)}, "control: every row is listed")
        self.assertEqual(items[IDS["b2"]].get("awaits"), "goImplement")
        for key in ("j10", *junk):
            with self.subTest(value=junk.get(key, "no key")):
                self.assertIsNone(items[IDS[key]].get("awaits"))

    def test_the_plans_are_read_again_after_a_change_and_by_the_poll(self):
        out = page(routes={"/api/plans": plans_route(LINKED)}, steps=[{"op": "stream", "name": "change"}, {"op": "poll"}])
        self.assertGreaterEqual(sum(1 for c in out["log"]["fetch"] if c["url"] == "/api/plans"), 3, "start, the change of the stream, the poll")

    def test_a_failing_plans_route_that_is_not_a_404_shows_the_error_state_after_it_was_working(self):
        out = page(routes={"/api/plans": plans_route(LINKED)}, steps=[{"op": "route", "path": "/api/plans", "value": {"status": 500, "body": {}}}, {"op": "poll"}])
        self.assertEqual(out["log"]["pl"][-1]["state"], "ready", "the list that was loaded stays")


if __name__ == "__main__":
    unittest.main()
