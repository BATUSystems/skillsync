"""CORE-2700-DASH F3.2: the skeleton of the status page (`.dash-wrap` > header, session bar, `.layout` > `nav.side`, `main.layout-main`,
`aside.layout-panel`), the brand "Kokpit"/"Cockpit", the tabs by keyboard (both pairs of arrows), the side list of open plans, and that the choice and the
focus survive an update of the status."""
from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_skillsync_dashboard_renderer import NODE, NODE_MAJOR, RENDERER, fixture_files, ms
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, clone, ui_catalog

TAIL = r"""
(async () => {
  const out = {};
  const data = () => JSON.parse(JSON.stringify(input.data));
  const kids = (el) => el.childNodes.filter((n) => n instanceof E);
  const shape = (el) => kids(el).map((n) => n.localName + ((n.getAttribute('class') || '') ? '.' + n.getAttribute('class').split(' ')[0] : ''));
  const q = (m, s) => m.root.querySelector(s);
  const plans = (m) => m.root.querySelectorAll('.side-plan').__asArray().map((b) => [b.getAttribute('data-side-plan'), text(b.querySelector('.side-plan-name')), text(b.querySelector('.side-plan-state')), b.getAttribute('aria-current')]);

  const m = mount(data(), { now: input.now });
  const wrap = q(m, '.dash-wrap');
  out.shape = { wrap: shape(wrap), brand: shape(q(m, '.brand')), layout: shape(q(m, '.layout')), side: shape(q(m, 'nav.side')), mainFirst: kids(q(m, 'main.layout-main'))[0].getAttribute('id'),
    brandText: text(q(m, '.brand-name')), sideAria: q(m, 'nav.side').getAttribute('aria-label'), panelAria: q(m, 'aside.layout-panel').getAttribute('aria-label'),
    feedInPanel: q(m, 'aside.layout-panel #feed') !== null && q(m, 'aside.layout-panel #parseWarn') !== null, tablist: q(m, 'nav.side [role="tablist"]') !== null };
  out.plans = { rows: plans(m), group: text(q(m, '.side-group')), hidden: [q(m, '.side-group').hidden, q(m, '.side-plans').hidden] };

  const view = () => ({ view: m.board.state().view, panelHidden: q(m, '.layout-panel').hidden, layout: q(m, '.layout').getAttribute('class'),
    selected: m.root.querySelectorAll('[role="tab"]').__asArray().filter((t) => t.getAttribute('aria-selected') === 'true').map((t) => t.getAttribute('id')) });
  out.views = { start: view() };
  const key = (k, init) => { const at = q(m, '#tab-' + m.board.state().view); const e = new Ev('keydown', Object.assign({ key: k }, init || {})); at.dispatchEvent(e); return { prevented: e.defaultPrevented, view: m.board.state().view, focused: m.doc.focused && m.doc.focused.getAttribute('id') }; };
  out.keys = ['ArrowDown', 'ArrowRight', 'ArrowUp', 'ArrowLeft', 'ArrowUp', 'ArrowDown', 'End', 'Home'].map((k) => [k, key(k)]);
  out.modified = [key('ArrowDown', { altKey: true }), key('ArrowDown', { ctrlKey: true }), key('a')];
  m.board.setView('docs');
  const tabNode = q(m, '#tab-docs');
  out.views.docs = view();
  m.board.update(data());
  out.views.docsAfterUpdate = view();
  out.sameTab = q(m, '#tab-docs') === tabNode;
  m.board.setView('progress');
  out.views.back = view();

  // the side list: choosing, an unchanged update keeps the nodes, a changed one gives the focus back to the same plan
  const row = (path) => m.root.querySelectorAll('.side-plan').__asArray().find((b) => b.getAttribute('data-side-plan') === path);
  const other = 'docs/plans/b.md';
  row(other).click();
  out.chosen = { select: m.calls.selectPlan.slice(), storage: m.calls.storage.slice(-1)[0] };
  const kept = row(other);
  kept.dispatchEvent(new Ev('focusin'));
  m.doc.focused = null;
  m.board.update(data());
  out.unchanged = { same: row(other) === kept, refocused: m.doc.focused !== null };
  const changed = data(); changed.plans[0].status = 'approved';
  m.board.update(changed);
  out.changed = { same: row(other) === kept, focused: m.doc.focused === row(other) };
  m.doc.focused = null;
  row(other).dispatchEvent(new Ev('focusout'));
  changed.plans[0].status = 'draft';
  m.board.update(changed);
  out.blurred = { refocused: m.doc.focused !== null };

  const none = data(); none.plans = [{ path: 'docs/plans/z.md', title: 'Plan: Z', status: 'done' }];
  m.board.update(none);
  out.none = { rows: plans(m), hidden: [q(m, '.side-group').hidden, q(m, '.side-plans').hidden] };
  m.board.destroy();

  const en = data(); en.lang = 'en'; en.texts = input.en;
  const e = mount(en, { now: input.now });
  out.en = { brand: text(q(e, '.brand-name')), group: text(q(e, '.side-group')), side: q(e, 'nav.side').getAttribute('aria-label'), panel: q(e, '.layout-panel').getAttribute('aria-label') };
  e.board.destroy();
  out.violations = violations;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


@unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")
class Shell(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = clone(fixture_files()["plan-in-progress"])
        current = data["plan"]["path"]
        data["plans"] = [{"path": "docs/plans/a.md", "title": "Plan: A", "status": "draft"}, {"path": "docs/plans/b.md", "title": "Plan: B", "status": "approved"},
                         {"path": "docs/plans/done.md", "title": "Plan: Done", "status": "done"}, {"path": "docs/plans/old.md", "title": "Plan: Old", "status": "implemented"},
                         {"path": current, "title": "Plan: Current", "status": "in_progress"}]
        cls.current = current
        with tempfile.TemporaryDirectory() as tmp:
            harness, payload = Path(tmp) / "harness.cjs", Path(tmp) / "input.json"
            harness.write_text(HEAD + TAIL, encoding="utf-8")
            payload.write_text(json.dumps({"data": data, "now": ms(data["generatedAt"]), "en": ui_catalog("en"), "fixtures": {}}), encoding="utf-8")
            proc = subprocess.run([NODE, str(harness), str(RENDERER), str(payload)], capture_output=True, text=True, timeout=60, cwd=tmp)
        if proc.returncode != 0 or not proc.stdout.strip():
            raise AssertionError(f"node rc={proc.returncode}: {proc.stderr[-2000:]}")
        cls.out = json.loads(proc.stdout)
        if "fatal" in cls.out:
            raise AssertionError(cls.out["fatal"])

    def test_the_skeleton(self):
        shape = self.out["shape"]
        self.assertEqual(self.out["violations"], [])
        self.assertEqual(shape["wrap"], ["button.skip-link", "header.top", "div.session-bar", "div.layout", "footer.foot"])
        self.assertEqual(shape["brand"], ["strong.brand-name", "div.brand-text"])
        self.assertEqual(shape["layout"], ["nav.side", "main.layout-main", "aside.layout-panel"])
        self.assertEqual(shape["side"], ["div.tabs", "h2.side-group", "ul.side-plans", "button.side-more"])
        self.assertEqual(shape["mainFirst"], "waitBanner")
        self.assertTrue(shape["tablist"] and shape["feedInPanel"])
        self.assertEqual((shape["brandText"], shape["sideAria"], shape["panelAria"]), ("Kokpit", "Widoki i plany", "Szczegóły i zdarzenia"))
        self.assertEqual(self.out["en"], {"brand": "Cockpit", "group": "Open plans", "side": "Views and plans", "panel": "Details and events"})

    def test_the_panel_belongs_to_the_progress_view(self):
        views = self.out["views"]
        self.assertEqual(views["start"], {"view": "progress", "panelHidden": False, "layout": "layout", "selected": ["tab-progress"]})
        self.assertEqual(views["docs"], {"view": "docs", "panelHidden": True, "layout": "layout no-panel", "selected": ["tab-docs"]})
        self.assertEqual(views["docsAfterUpdate"], views["docs"], "the choice survives a new status")
        self.assertTrue(self.out["sameTab"], "the tabs are not rebuilt, so the focus stays")
        self.assertEqual(views["back"], views["start"])

    def test_both_pairs_of_arrows_move_between_the_tabs(self):
        # the fixture shows the tabs of progress, documents and questions or tests as the data says; the order of the walk is the order of the page
        got = [(k, r["view"]) for k, r in self.out["keys"]]
        views = dict(enumerate(v for _, v in got))
        self.assertEqual(views[0], "docs", "down from progress")
        self.assertNotEqual(views[1], "docs", "right goes on")
        self.assertEqual(views[2], "docs", "up goes back")
        self.assertEqual(views[3], "progress", "left goes back")
        self.assertNotEqual(views[4], "progress", "up from the first wraps to the last")
        self.assertEqual(views[5], "progress", "down from the last wraps to the first")
        self.assertEqual(views[6], views[4], "End = the last")
        self.assertEqual(views[7], "progress", "Home = the first")
        for key, result in self.out["keys"]:
            self.assertTrue(result["prevented"], key)
            self.assertEqual(result["focused"], "tab-" + result["view"], f"{key}: the focus follows the selection")
        for result in self.out["modified"]:
            self.assertEqual((result["prevented"], result["view"]), (False, "progress"))

    def test_open_plans(self):
        plans = self.out["plans"]
        self.assertEqual(plans["rows"], [[self.current, "Current", "w realizacji", "true"], ["docs/plans/b.md", "B", "zatwierdzony", None], ["docs/plans/a.md", "A", "szkic", None]])
        self.assertEqual((plans["group"], plans["hidden"]), ("Otwarte plany", [False, False]))
        self.assertEqual(self.out["chosen"], {"select": ["docs/plans/b.md"], "storage": ["plan", "docs/plans/b.md"]})
        self.assertEqual(self.out["none"], {"rows": [], "hidden": [True, True]})

    def test_the_focus_of_a_plan_survives_an_update(self):
        self.assertEqual(self.out["unchanged"], {"same": True, "refocused": False}, "an unchanged list is not rebuilt")
        self.assertEqual(self.out["changed"], {"same": False, "focused": True}, "a changed list gives the focus back to the same plan")
        self.assertEqual(self.out["blurred"], {"refocused": False}, "a blurred row does not take the focus")


if __name__ == "__main__":
    unittest.main()
