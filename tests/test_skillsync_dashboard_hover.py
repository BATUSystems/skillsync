"""CORE-2700-DASH F3.6 (W1): nothing on the status page is available only on hover.

Every view of the renderer is drawn on the DOM of the renderer tests and the whole tree, hidden parts included, is searched for what makes a bubble: the
attributes `data-tip`, `data-desc`, `data-desc-extra`, a `title` attribute (an `iframe` keeps its `title`, the accessible name of the frame), an SVG
`<title>`, `role="tooltip"` and the elements of the removed bubble and glossary. The page is searched at every state its scenarios go through.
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
from tests import test_skillsync_dashboard_history_page as history  # noqa: E402
from tests import test_skillsync_dashboard_plans_page as plans_page  # noqa: E402
from tests import test_skillsync_dashboard_tabs_page as tabs  # noqa: E402
from tests import test_skillsync_milestone_page as milestones  # noqa: E402
from tests.test_skillsync_dashboard_renderer import NODE_MAJOR, RENDERER  # noqa: E402
from tests.test_skillsync_dashboard_renderer_compat import RUNS_TAIL, run_with  # noqa: E402
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, milestone_scenarios, scenarios, ui_catalog  # noqa: E402

SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")
ASSETS = RENDERER.parent

# `frames` counts the iframes that keep their title, `elements` proves the search really walked a page
SCAN_JS = r"""
  const found = { elements: 0, frames: 0 };
  const scan = (root) => {
    const bad = [];
    walk(root, (n) => {
      if (!(n instanceof E)) return;
      found.elements++;
      const where = n.localName + '#' + (n.getAttribute('id') || '') + '.' + (n.getAttribute('class') || '');
      for (const k of ['data-tip', 'data-desc', 'data-desc-extra']) if (n.attrs.has(k)) bad.push(k + ' on ' + where);
      if (n.attrs.has('title')) { if (n.localName === 'iframe') found.frames++; else bad.push('title on ' + where); }
      if (n.localName === 'title') bad.push('svg title in ' + where);
      if (n.getAttribute('role') === 'tooltip') bad.push('role=tooltip on ' + where);
      if (/(^|\s)(desc-tip|glossary)(\s|$)/.test(n.getAttribute('class') || '')) bad.push('bubble or glossary ' + where);
      if (['descTip', 'glossaryBox'].includes(n.getAttribute('id'))) bad.push('bubble or glossary ' + where);
      // an icon button has no bubble to explain it, so it carries its name (an empty button that is hidden until it gets its text is not on the page)
      if (n.localName === 'button' && !n.hidden && !text(n).trim() && !n.getAttribute('aria-label') && !n.getAttribute('aria-labelledby')) bad.push('button without a name ' + where);
    });
    return bad;
  };
"""

_DUMP = RUNS_TAIL[RUNS_TAIL.index("  const SHOW = "):RUNS_TAIL.index("  const deps0 = ")]
PAGE_TAIL = RUNS_TAIL.replace(_DUMP, SCAN_JS + "  const dump = (root) => scan(root).map((line) => '\\u0002' + line).join('\\n');\n").replace(
    "JSON.stringify({ runs: out.runs, violations })", "JSON.stringify({ runs: out.runs, found, violations })")
assert "const SHOW" not in PAGE_TAIL and "runs: out.runs, found" in PAGE_TAIL

VIEWS_TAIL = r"""
(async () => {
""" + SCAN_JS + r"""
  const cat = input.catalog;
  const t = (key, params) => { const v = cat[key]; return (typeof v === 'string' ? v : key).replace(/\{(\w+)\}/g, (w, n) => (params && Object.prototype.hasOwnProperty.call(params, n) ? String(params[n]) : w)); };
  const doc = makeDoc();
  const mk = () => { const root = doc.createElement('div'); doc.root = root; return root; };
  const runs = {}, text_ = {};
  const keep = (name, root) => { runs[name] = scan(root); text_[name] = text(root); };
  {
    const root = mk();
    const bar = R.createTabBar(root, { t, panelId: 'app', panel: doc.createElement('div'), onSelect() {}, onToggleAll() {}, onDismiss() {} });
    bar.update(input.tabs); keep('tabs', root);
    bar.update(Object.assign({}, input.tabs, { showAll: true })); keep('tabsAll', root);
    bar.destroy();
  }
  {
    const root = mk();
    const view = R.createArchiveView(root, { t, mountHtml() {}, onSelect() {}, onAction() {}, onConfirm() {}, onCancel() {}, onMore() {}, onRetryPreview() {}, onReload() {}, onDismiss() {} });
    view.update(input.history); keep('history', root);
    for (const [i, g] of input.history.groups.entries()) for (const [j, it] of g.items.entries()) {
      view.update(Object.assign({}, input.history, { preview: { state: 'ready', item: it, html: '', error: '', truncated: false },
        confirm: { action: 'archive', title: it.title, tab: g.name, sha: 'abcdef0123456789', busy: false, copyNames: it.copyNames } }));
      keep('historyPreview' + i + j, root);
    }
    view.destroy();
  }
  {
    const root = mk();
    const view = R.createMilestoneView(root, { t, onOpenTab() {}, onOpenDoc() {}, onOpened() {} });
    view.update(input.milestones); keep('milestones', root);
  }
  {
    const root = mk();
    const view = R.createPlanList(root, { t, onSelect() {}, onPin() {}, onFilter() {}, onQuery() {}, onToggleAll() {}, onDismiss() {}, onAction() {} });
    view.update(input.plans); keep('plans', root);
    view.update(Object.assign({}, input.plans, { showAll: true, filter: 'all' })); keep('plansAll', root);
    const done = Object.assign({}, input.plans, { mode: 'done', items: input.plans.items.map((it, i) => Object.assign({}, it, { actions: [{ action: i ? 'unarchive' : 'archive', disabled: false }] })) });
    view.update(done);
    const button = root.querySelector('.pl-menu-btn'); if (button) button.click();
    keep('plansDone', root);
    view.destroy();
    const bindRoot = mk();
    const bind = R.createPlanBind(bindRoot, { t, mountHtml() {} });
    const base = { lang: 'pl', title: 'T', state: 'linked', reason: 'newest', name: 'WT-A', branch: 'feat/a', candidates: ['WT-A', 'WT-B'], newest: true, readOnly: false, external: false, steps: { done: 1, total: 2 }, page: true, doc: null };
    bind.update(base); keep('bindLinked', bindRoot);
    bind.update(Object.assign({}, base, { page: false, state: 'linked-hidden', reason: 'inactive', doc: { state: 'ready', html: '' } })); keep('bindHidden', bindRoot);
    bind.update(Object.assign({}, base, { page: false, readOnly: true, external: true, state: 'none', reason: 'no-directory' })); keep('bindReadOnly', bindRoot);
  }
  if (input.plant) {
    const root = mk(), add = (tag, attrs) => { const e = doc.createElement(tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); const box = mk(); box.appendChild(e); return scan(box).length; };
    runs.plant = input.plant.map(([tag, attrs]) => add(tag, attrs));
  }
  process.stdout.write(JSON.stringify({ runs, texts: text_, found, violations }));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""

PLANTED = [("button", {"class": "icon-only"}), ("p", {"data-tip": "x"}), ("p", {"data-desc": "x"}), ("p", {"data-desc-extra": "x"}), ("button", {"title": "x", "aria-label": "x"}), ("title", {}),
           ("div", {"role": "tooltip"}), ("div", {"class": "desc-tip"}), ("section", {"class": "glossary"}), ("div", {"id": "descTip"})]


@SKIP
class NothingOnlyOnHover(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        catalogs = {"en": ui_catalog("en"), "pl": ui_catalog("pl")}
        cls.items = scenarios() + milestone_scenarios()
        cls.page = run_with(RENDERER, HEAD + PAGE_TAIL, {"fixtures": {}, "now": {}, "scenarios": cls.items, "mutate": None, "withCurrentOnly": True, "catalogs": catalogs})
        history_model = json.loads(json.dumps(history.view_model()))
        cls.views = run_with(RENDERER, HEAD + VIEWS_TAIL, {"catalog": ui_catalog("pl"), "tabs": dict(tabs.MODEL, lang="pl"), "history": history_model,
                                                          "milestones": milestones.view_model(), "plans": plans_page.view_model(), "plant": [[t, a] for t, a in PLANTED]})

    def test_no_state_of_the_page_holds_a_bubble(self):
        self.assertEqual(self.page["violations"], [])
        self.assertEqual(sorted(self.page["runs"]), sorted(item["name"] for item in self.items))
        bubbles = {name: sorted(set(re.findall("\x02(.*)", snap))) for name, snap in self.page["runs"].items()}
        self.assertEqual({name: bad for name, bad in bubbles.items() if bad}, {})
        self.assertGreater(self.page["found"]["elements"], 10000, "the search walked real pages")
        self.assertGreater(self.page["found"]["frames"], 0, "a scenario draws the frame of a prototype, so the exception is exercised")

    def test_the_tab_bar_the_plan_list_the_history_and_the_milestones_hold_no_bubble(self):
        self.assertEqual(self.views["violations"], [])
        runs = {name: bad for name, bad in self.views["runs"].items() if name != "plant"}
        self.assertEqual({name: bad for name, bad in runs.items() if bad}, {})
        for name in ("tabs", "tabsAll", "history", "historyPreview00", "milestones", "plans", "plansAll", "plansDone", "bindLinked", "bindHidden", "bindReadOnly"):
            self.assertGreater(len(self.views["texts"][name]), 50, name)

    def test_the_search_reports_every_kind_of_bubble(self):
        """The negative control: each planted element is found."""
        self.assertEqual(self.views["runs"]["plant"], [1] * len(PLANTED))

    def test_the_sources_of_the_page_have_no_bubble_left(self):
        # the catalog keys `ui.glossary.*` stay for the older renderers of the hosts; `ui.title` is the heading of the page and `document.title` the name of the browser tab
        forbidden = re.compile(r"data-tip|data-desc|desc-tip|descTip|glossaryBox|(?<!ui)\.glossary|[\"' ]glossary[\"' ]|(?<!ui)(?<!document)\.title\s*=(?!=)")
        for name in ("dashboard-render.js", "app.js", "app.css", "index.html"):
            self.assertEqual(forbidden.findall((ASSETS / name).read_text(encoding="utf-8")), [], name)


if __name__ == "__main__":
    unittest.main()
