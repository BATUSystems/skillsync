"""CORE-2700-DASH F3.5: the list of phases and steps and the details of the chosen step.

- the button of a row stands beside the title (which may hold a link) and the tests button, never around them;
- the card of the right panel (and the copy under the row, shown by a narrow host) says as visible text what the tooltip of the step and the row know;
- the choice of a step and the keyboard focus survive an update of the status and the tick of the clock, also the focus on a consent button;
- sub-mind runs and „Wynik” are folded sections of the panel, so they do not push the steps down;
- „Wyloguj” stays on the History and milestone views (S3)."""
from __future__ import annotations

import json
import re
import unittest
from pathlib import Path

from tests.test_skillsync_dashboard_consents import action, status
from tests.test_skillsync_dashboard_renderer import NODE_MAJOR, fixture_files, ms
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, clone, run_node, ui_catalog
from tests.test_skillsync_dashboard_tabs_page import TAB_A, TAB_B, run_page, session_route, status_body, tabs_body

CSS = (Path(__file__).resolve().parents[1] / "library" / "skills" / "dashboard" / "assets" / "app.css").read_text(encoding="utf-8")
SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")

TAIL = r"""
(async () => {
  const out = {};
  const copy = (v) => JSON.parse(JSON.stringify(v));
  const q = (m, s) => m.root.querySelector(s);
  const all = (m, s) => m.root.querySelectorAll(s).__asArray();
  const kids = (el) => el.childNodes.filter((n) => n instanceof E);
  const row = (m, id) => q(m, `.step-btn[data-step="${id}"]`);
  const card = (m) => q(m, '#stepDetail');
  const facts = (el) => Object.fromEntries(el.querySelectorAll('dd').__asArray().map((dd) => [dd.getAttribute('data-fact'), text(dd)]));
  const chosen = (m) => ({ current: all(m, '.step-btn[aria-current="true"]').map((b) => b.getAttribute('data-step')),
    selected: all(m, '#phases li.is-selected').map((li) => text(li.querySelector('.sid'))), inline: all(m, '#phases .step-detail.is-inline').map((n) => text(n.querySelector('h2'))),
    card: card(m).hidden ? null : text(card(m).querySelector('h2')) });
  const focus = (m, el) => { el.dispatchEvent(new Ev('focusin')); m.doc.focused = null; };
  const now = input.now;

  {
    const m = mount(copy(input.data), { now });
    out.start = chosen(m);
    out.facts = {};
    for (const id of input.ids) { row(m, id).click(); out.facts[id] = facts(card(m)); }
    row(m, 'F2.1').click();
    const li = all(m, '#phases li.step').find((n) => text(n.querySelector('.sid')) === 'F2.1');
    const nested = [];
    for (const b of all(m, '.step-btn')) nested.push(b.querySelectorAll('button, a, .tt, .stbar, .step-rounds, .step-detail, [tabindex]').length);
    out.shape = { li: kids(li).map((n) => n.getAttribute('class')), row: kids(li.querySelector('.step-row')).map((n) => n.localName + '.' + n.getAttribute('class').split(' ')[0]),
      nested: [...new Set(nested)], label: row(m, 'F2.1').getAttribute('aria-label'), tolinkRows: all(m, '.step-row .tolink').length, tolinks: all(m, '.step-extra .tolink').length,
      ids: card(m).querySelectorAll('[id]').length + all(m, '.step-detail.is-inline [id]').length, live: card(m).getAttribute('aria-live'),
      sameText: text(li.querySelector('.step-detail.is-inline')) === text(card(m)),
      progress: kids(q(m, '#view-progress')).map((n) => n.getAttribute('id')), panel: kids(q(m, 'aside.layout-panel')).map((n) => n.getAttribute('id') || n.getAttribute('class')),
      resultOpen: q(m, '#resultFold').hasAttribute('open'), resultSummary: text(q(m, '#resultFold summary')), agentsOpen: q(m, '#agentsBox details').hasAttribute('open') };
    m.board.destroy();
  }
  // the choice: a click changes only the mark, the copy and the card; an update keeps it; another plan or a step that is gone goes back to the current one
  {
    const m = mount(copy(input.data), { now });
    const button = row(m, 'F1.1'), list = q(m, '#phases .steps');
    button.click();
    out.click = Object.assign(chosen(m), { sameButton: row(m, 'F1.1') === button, sameList: q(m, '#phases .steps') === list });
    const heading = card(m).querySelector('h2');
    m.board.update(copy(input.data));
    out.update = Object.assign(chosen(m), { cardKept: card(m).querySelector('h2') === heading });
    const changed = copy(input.data); changed.progress.phases[0].steps[0].sha = 'feed123';
    m.board.update(changed);
    out.changed = { cardKept: card(m).querySelector('h2') === heading, commit: facts(card(m)).commit };
    const other = copy(input.data); other.plan.path = 'docs/plans/other.md';
    m.board.update(other);
    out.otherPlan = chosen(m);
    row(m, 'F1.1').click();
    const gone = copy(other); gone.progress.phases[0].steps = gone.progress.phases[0].steps.filter((s) => s.id !== 'F1.1');
    m.board.update(gone);
    out.stepGone = chosen(m);
    const empty = copy(other); empty.progress.phases = [];
    m.board.update(empty);
    out.noSteps = chosen(m);
    m.board.destroy();
  }
  // the whole row chooses the step: its text and its free space too, not a link in the title and not the end of a drag that marks text
  {
    const m = mount(copy(input.data), { now });
    const rowOf = () => q(m, '.step-btn[data-step="F1.1"]').parentNode;
    const at = (el, type, init) => el.dispatchEvent(new Ev(type, init));
    const picked = () => chosen(m).current.join(',');
    out.row = {};
    row(m, 'F2.1').click();
    at(rowOf().querySelector('.tt'), 'click', { detail: 1 });
    out.row.title = picked();
    row(m, 'F2.1').click();
    const link = rowOf().appendChild(m.doc.createElement('a'));
    at(link, 'click', { detail: 1 });
    out.row.link = picked();
    at(rowOf(), 'mousedown', { clientX: 10, clientY: 10 });
    at(rowOf(), 'click', { detail: 1, clientX: 90, clientY: 10 });
    out.row.drag = picked();
    at(rowOf(), 'click', { detail: 1, shiftKey: true });
    out.row.shift = picked();
    at(rowOf(), 'mousedown', { clientX: 10, clientY: 10 });
    at(rowOf(), 'click', { detail: 1, clientX: 12, clientY: 11 });
    out.row.press = picked();
    row(m, 'F2.1').click();
    at(rowOf(), 'mousedown', { clientX: 10, clientY: 10 });
    at(rowOf().querySelector('.step-btn'), 'click', { detail: 0, clientX: 0, clientY: 0 });
    out.row.keyboard = picked();
    m.board.destroy();
  }
  // the keyboard focus: kept by a rebuild (update, tick of a sub-mind run), given to the same control only; the control without it takes nothing
  {
    const targets = { row: '.step-btn[data-step="F1.1"]', tests: 'button.tolink[data-test-step="F1.1"]', phase: '[data-phase-toggle]', agents: '#agentsBox summary' };
    out.focus = {};
    for (const [name, sel] of Object.entries(targets)) {
      const m = mount(copy(input.data), { now });
      const before = q(m, sel);
      focus(m, before);
      m.board.update(copy(input.data));
      const after = q(m, sel);
      out.focus[name] = { rebuilt: before !== after, given: m.doc.focused === after };
      after.dispatchEvent(new Ev('focusout'));
      m.doc.focused = null;
      m.board.update(copy(input.data));
      out.focus[name].afterBlur = m.doc.focused === null;
      m.board.destroy();
    }
  }
  // the tick: the minutes of silence change once a minute and rebuild the block of attention; the focus stays on the consent button (also on an armed one)
  {
    let t = input.silentNow;
    const m = mount(copy(input.silent), { now: () => t });
    m.board.tick();
    const sel = '#waitBanner button[data-approve="cp"]';
    const before = q(m, sel), words = text(q(m, '#attentionItems'));
    focus(m, before);
    t += 60000; m.board.tick();
    out.tick = { rebuilt: before !== q(m, sel), minutesChanged: words !== text(q(m, '#attentionItems')), given: m.doc.focused === q(m, sel) };
    q(m, sel).dispatchEvent(new Ev('focusout'));
    m.doc.focused = null;
    t += 60000; m.board.tick();
    out.tick.afterBlur = m.doc.focused === null;
    focus(m, q(m, sel));
    q(m, sel).click();
    out.tick.armed = { cls: q(m, sel).getAttribute('class'), given: m.doc.focused === q(m, sel), sent: m.calls.approve.length };
    const held = new Ev('keydown', { key: 'Enter', repeat: true }); q(m, sel).dispatchEvent(held);
    const pressed = new Ev('keydown', { key: 'Enter', repeat: false }); q(m, sel).dispatchEvent(pressed);
    out.tick.repeat = [held.defaultPrevented, pressed.defaultPrevented];
    m.board.destroy();
  }
  {
    const session = () => ({ state: 'user', name: 'a', roles: ['approver'], approver: true, mustChange: false, loginAllowed: true });
    const m = mount(copy(input.data), { now, deps: { session }, actions: { logout: () => Promise.resolve({ ok: true }) } });
    const sel = '#account button[data-session="logout"]';
    focus(m, q(m, sel));
    m.board.update(copy(input.data));
    out.logoutFocus = m.doc.focused === q(m, sel);
    m.board.destroy();
  }
  // the views that stand over the page of a tab show the account with „Wyloguj”
  {
    const doc = makeDoc();
    const t = (key) => (typeof input.pl[key] === 'string' ? input.pl[key] : key);
    out.views = {};
    for (const [name, make, model] of [['history', R.createArchiveView, input.archive], ['milestones', R.createMilestoneView, input.milestones]]) {
      const root = doc.createElement('div'); doc.root = root;
      let ok = false, calls = 0;
      const view = make(root, { t, onLogout: () => { calls++; return Promise.resolve({ ok }); } });
      view.update(model);
      const button = () => root.querySelector('button[data-session="logout"]');
      const anonymous = button() === null;
      view.update(Object.assign({ account: { name: 'Ola <b>x</b>' } }, model));
      const shown = { text: text(button()), name: text(root.querySelector('.view-account-name')), markup: root.querySelectorAll('b').length };
      button().click(); await tick(); await tick();
      const failed = text(root.querySelector('.view-account-error'));
      ok = true;
      button().click(); await tick(); await tick();
      out.views[name] = { anonymous, shown, failed, after: text(root.querySelector('.view-account-error')), calls };
      view.update(model);
      out.views[name].gone = button() === null;
    }
  }
  out.violations = violations;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


def page_data() -> dict:
    """The status of a plan in progress with every kind of datum a step can have: sha, note, time, estimate, rounds of review and tests."""
    data = clone(fixture_files()["plan-in-progress"])
    phase = data["progress"]["phases"][0]
    phase["state"], phase["total"] = "done", max(2, phase["total"])   # a folded phase: its header is a control
    steps = [s for p in data["progress"]["phases"] for s in p["steps"]]
    by_id = {s["id"]: s for s in steps}
    by_id["F1.1"].update({"sha": "abc1234", "note": None, "tests": {"state": "failed", "counts": {"total": 5, "passed": 3, "failed": 2}}})
    by_id["F2.1"].update({"sha": None, "note": "czeka na dane", "state": "reported"})
    data["tests"] = {"sections": [], "failedTotal": 2}
    data["substeps"] = [{"id": "F1.1", "title": "x", "phase": "Faza 1", "state": "done", "seconds": 754, "missingData": False},
                        {"id": "F2.1", "title": "y", "phase": "Faza 2", "state": "reported", "seconds": None, "missingData": True}]
    data["run"]["files"] = [".skillsync/runs/r/code-review-F2.1-1.md", ".skillsync/runs/r/code-review-F2.1-2.md"]
    data["eta"] = {"operation": "testy", "until": "12:00", "untilIso": None, "steps": ["F2.1"], "shiftSeconds": 1800}
    data["estimates"] = [{"steps": ["F2.1"], "operation": "a", "state": "late", "estimatedSeconds": 1200, "actualSeconds": 2100, "userWaitSeconds": 300}]
    data["result"] = {"text": "Wynik planu", "path": data["plan"]["path"]}
    data["agents"] = {"running": [{"agent": "a-1", "role": "reviewer", "kind": "review", "profile": "code", "startedAt": data["generatedAt"]}], "recent": [], "omitted": {}}
    return data


@SKIP
class Steps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = page_data()
        cls.ids = [s["id"] for p in data["progress"]["phases"] for s in p["steps"]]
        cls.current = data["progress"]["current"]["id"]
        silent = status([action("cp", "waiting", "2 commity")])
        silent["silence"] = {"since": silent["generatedAt"], "thresholdMin": 35}
        silent["run"].pop("lastReportAt", None)
        view = {"lang": "pl", "state": "ready", "error": "", "stale": "", "refreshing": False, "groups": [], "count": 0, "truncated": False, "more": 0, "preview": None, "confirm": None, "notice": None}
        cls.out = run_node(HEAD + TAIL, {"data": data, "ids": cls.ids, "now": ms(data["generatedAt"]), "silent": silent, "silentNow": ms(silent["generatedAt"]) + 40 * 60000,
                                         "fixtures": {}, "pl": ui_catalog("pl"), "archive": view, "milestones": {"lang": "pl", "milestones": [], "releases": [], "findings": [], "tabs": []}})
        if "fatal" in cls.out:
            raise AssertionError(cls.out["fatal"])

    def test_the_row_button_stands_beside_the_links_and_the_tests_button(self):
        shape = self.out["shape"]
        self.assertEqual(self.out["violations"], [])
        self.assertEqual(shape["li"], ["step-row", "step-extra", "step-detail is-inline"])
        self.assertEqual(shape["row"], ["button.step-btn", "span.tt", "span.step-tag", "span.step-time"])
        self.assertEqual(shape["nested"], [0], "no control and no text inside the button of a row")
        self.assertEqual((shape["tolinkRows"], shape["tolinks"]), (0, 1))
        self.assertRegex(shape["label"], r"^F2\.1 .+ — zgłoszony jako zrobiony w checkpoints\.md albo rekordzie przebiegu \(niezaznaczony w planie\)$")

    def test_the_card_says_what_the_page_knows_about_the_step(self):
        first, second = self.out["facts"]["F1.1"], self.out["facts"]["F2.1"]
        self.assertEqual((first["state"], first["commit"], first["time"], first["tests"]), ("zrobiony", "abc1234", "12:34", "3 z 5 testów przeszło, 2 czerwone"))
        self.assertNotIn("note", first)
        self.assertNotIn("eta", first)
        self.assertEqual((second["note"], second["time"], second["review"]), ("czeka na dane", "brak danych", "2 rundy review kroku"))
        self.assertIn("koniec ok. 12:00", second["eta"])
        self.assertIn("30 min", second["eta"], "the move of the deadline, before only a tooltip")
        self.assertIn("szacunek", second["estimate"].lower())
        self.assertNotIn("commit", second)
        for step in self.ids:
            self.assertTrue(self.out["facts"][step]["phase"], step)
        self.assertTrue(self.out["shape"]["sameText"], "the copy under the row says the same")
        self.assertEqual((self.out["shape"]["ids"], self.out["shape"]["live"]), (0, "polite"))

    def test_nothing_big_stands_between_the_stages_and_the_steps(self):
        shape = self.out["shape"]
        progress = shape["progress"]
        # W9: only the warning about a lagging progress log stands between them (without its data it is hidden: `test_skillsync_dashboard_stale_warn`)
        self.assertEqual(progress[progress.index("acts") + 1:progress.index("phases") + 1], ["staleWarn", "phases"])
        self.assertEqual(shape["panel"], ["stepDetail", "feed-box", "agentsBox", "resultFold"])
        self.assertEqual((shape["resultOpen"], shape["resultSummary"], shape["agentsOpen"]), (False, "Wynik", False))

    def test_the_current_step_is_chosen_until_the_user_chooses(self):
        current, title = [self.current], "Krok " + self.current
        self.assertEqual(self.out["start"], {"current": current, "selected": current, "inline": [title], "card": title})
        click = self.out["click"]
        self.assertEqual((click["current"], click["selected"], click["inline"], click["card"]), (["F1.1"], ["F1.1"], ["Krok F1.1"], "Krok F1.1"))
        self.assertTrue(click["sameButton"] and click["sameList"], "a click rebuilds nothing, so the focus stays")
        self.assertEqual(self.out["update"]["current"], ["F1.1"])
        self.assertTrue(self.out["update"]["cardKept"], "the live region is not drawn again without a change")
        self.assertEqual(self.out["changed"], {"cardKept": False, "commit": "feed123"})
        self.assertEqual(self.out["otherPlan"]["current"], current)
        self.assertEqual(self.out["stepGone"]["current"], current)
        self.assertEqual(self.out["noSteps"], {"current": [], "selected": [], "inline": [], "card": None})

    def test_the_whole_row_chooses_the_step_but_not_a_link_or_a_drag(self):
        self.assertEqual(self.out["row"], {"title": "F1.1", "link": "F2.1", "drag": "F2.1", "shift": "F2.1", "press": "F1.1", "keyboard": "F1.1"})

    def test_the_focus_survives_a_rebuild(self):
        for name, got in self.out["focus"].items():
            with self.subTest(control=name):
                self.assertEqual(got, {"rebuilt": True, "given": True, "afterBlur": True})
        self.assertTrue(self.out["logoutFocus"])

    def test_the_tick_of_the_silence_keeps_the_focus_on_the_consent_button(self):
        got = self.out["tick"]
        self.assertTrue(got["rebuilt"] and got["minutesChanged"], "the control of the test: the tick really rebuilt the block")
        self.assertTrue(got["given"])
        self.assertTrue(got["afterBlur"])
        self.assertIn("is-armed", got["armed"]["cls"].split())
        self.assertEqual((got["armed"]["given"], got["armed"]["sent"]), (True, 0))
        self.assertEqual(got["repeat"], [True, False], "a held Enter does not click again")

    def test_the_account_and_logout_stay_on_history_and_milestones(self):
        for name, got in self.out["views"].items():
            with self.subTest(view=name):
                self.assertTrue(got["anonymous"] and got["gone"])
                self.assertEqual(got["shown"], {"text": "Wyloguj", "name": "Ola <b>x</b>", "markup": 0})
                self.assertEqual(got["failed"], ui_catalog("pl")["ui.session.logoutFailed"])
                self.assertEqual((got["after"], got["calls"]), ("", 2))


@SKIP
class ViewAccountOfThePage(unittest.TestCase):
    """`app.js` hands the signed-in account to the History and the milestone view, and their `onLogout` signs out."""

    def page(self, user: bool, **scenario):
        routes = {"/api/tabs": tabs_body(TAB_A, TAB_B), "/api/status": status_body(milestones=[], releases=[]), "/_api/v1/session": session_route(user=user),
                  "/api/history": {"status": 200, "body": {"tabs": [], "items": [], "count": 0}}, "/_api/v1/logout": {"status": 204, "body": None}}
        return run_page(routes=routes, milestones=True, **scenario)

    def test_the_models_carry_the_account_only_for_a_signed_in_user(self):
        steps = [{"op": "select", "id": "history"}, {"op": "select", "id": "milestones"}]
        out = self.page(True, steps=steps)
        self.assertEqual(out["log"]["archive"][-1]["account"], {"name": "Ola"})
        self.assertEqual(out["log"]["ms"][-1]["account"], {"name": "Ola"})
        out = self.page(False, steps=steps)
        self.assertNotIn("account", out["log"]["archive"][-1])
        self.assertNotIn("account", out["log"]["ms"][-1])

    def test_logout_from_the_view_signs_out(self):
        for view, op in (("history", "arch"), ("milestones", "ms")):
            with self.subTest(view=view):
                out = self.page(True, steps=[{"op": "select", "id": view}, {"op": "route", "path": "/_api/v1/session", "value": session_route(user=False)}, {"op": op, "name": "onLogout"}])
                self.assertEqual(len([f for f in out["log"]["fetch"] if "/_api/v1/logout" in json.dumps(f)]), 1)
                self.assertEqual(out["session"]["state"], "anonymous")
                self.assertNotIn("account", out["log"]["archive" if view == "history" else "ms"][-1])


class StepsCss(unittest.TestCase):
    def wide(self) -> str:
        return re.search(r"@container dash \(min-width: 1101px\) \{(.*?)\n\}", CSS, re.S).group(1)

    def test_the_card_for_a_wide_host_and_the_copy_for_a_narrow_one(self):
        base = CSS.split("\n@container", 1)[0]
        self.assertIn(".layout-panel .step-detail { display: none; }", base)
        self.assertIn(".layout-panel .step-detail { display: block; }", self.wide())
        self.assertIn(".step-detail.is-inline { display: none; }", self.wide())
        self.assertNotRegex(base, r"\.step-detail\.is-inline \{[^}]*display: none")

    def test_the_text_of_a_step_wraps_and_the_whole_row_clicks(self):
        self.assertRegex(CSS, r"\.step \.tt \{[^}]*overflow-wrap: anywhere")
        self.assertNotRegex(CSS, r"\.step(-row)? \.tt \{[^}]*(nowrap|ellipsis)")
        self.assertNotRegex(CSS, r"\.step-(btn|row)[^{,]*::(before|after)")   # nothing lies over the text of the row
        self.assertRegex(CSS, r"\.step-row \{[^}]*cursor: pointer")
        self.assertRegex(CSS, r"\.step-btn:focus-visible \{ outline: 2px solid var\(--accent\)")   # also without :has
        self.assertNotRegex(re.sub(r"@supports selector\(:has\(\*\)\) \{.*?\n\}", "", CSS, flags=re.S), r"\.step-btn:focus-visible \{ outline: none")
        self.assertRegex(CSS, r"\.step-row:has\(> \.step-btn:focus-visible\) \{ outline: 2px solid var\(--accent\)")


if __name__ == "__main__":
    unittest.main()
