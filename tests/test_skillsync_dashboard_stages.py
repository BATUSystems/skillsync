"""CORE-2700-DASH F3.4: the stage bar (one line of buttons: Spec, Plan, implementation; no "Akt" and no roman numerals), the checklist of a stage that its
button opens (the current one open, finished ones folded), the progress row with the forecast beside the bar, the choice and the keyboard focus across an update
of the status; and what F6 left to the page: the password minimum of the server (1 character) in a grammatical text, "Wyloguj" in sight in a narrow host."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

from tests.test_skillsync_dashboard_renderer import NODE, NODE_MAJOR, RENDERER, fixture_files, ms
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, clone, ui_catalog

CSS = RENDERER.parent / "app.css"

TAIL = r"""
(async () => {
  const out = {};
  const copy = (x) => JSON.parse(JSON.stringify(x));
  const data = () => copy(input.data);
  const q = (m, s) => m.root.querySelector(s);
  const all = (m, s) => m.root.querySelectorAll(s).__asArray();
  const kids = (el) => el.childNodes.filter((n) => n instanceof E);
  const button = (m, key) => q(m, `#stageBar button[data-stage="${key}"]`);
  const panels = (m) => all(m, '#acts .act').map((p) => [p.getAttribute('data-key'), p.getAttribute('id'), p.hidden]);
  const expanded = (m) => all(m, '#stageBar button').map((b) => [b.getAttribute('data-stage'), b.getAttribute('aria-expanded'), b.getAttribute('aria-controls')]);
  const state = (m) => ({ panels: panels(m), expanded: expanded(m) });

  const m = mount(data(), { now: input.now });
  out.order = kids(q(m, '#view-progress')).slice(0, 4).map((n) => n.getAttribute('id'));
  out.bar = { items: kids(q(m, '#stageBar')).map((li) => [li.getAttribute('class'), text(li.querySelector('.stagebar-name')), text(li.querySelector('.sr-only'))]),
    hidden: q(m, '#stageBar').hidden, aria: q(m, '#stageBar').getAttribute('aria-label'), tags: all(m, '#stageBar button').map((b) => b.getAttribute('type')) };
  out.start = state(m);
  const bare = data(); bare.progress.phases = [];   // with no list of steps the checklist is the content of the stage
  const b = mount(bare, { now: input.now }); out.startWithoutSteps = panels(b).filter((p) => !p[2]).map((p) => p[0]); b.board.destroy();
  const row = q(m, '#acts .progress-row');
  out.row = { kids: kids(row).map((n) => n.getAttribute('class').split(' ')[0]), count: text(row.querySelector('.progress-count')), forecast: text(row.querySelector('[data-forecast]')),
    last: kids(q(m, '#acts')).slice(-1)[0].getAttribute('class'), inPanels: all(m, '#acts .act .bar').filter((b) => !/stage-bar/.test(b.getAttribute('class'))).length };
  out.page = text(q(m, '#view-progress'));
  out.title = m.calls.titles.slice(-1)[0];

  // a click opens and folds in place; the choice and the very button survive an update
  const specButton = button(m, 'spec');
  specButton.click(); button(m, 'real').click();
  out.toggled = state(m);
  m.board.update(data());
  out.afterUpdate = Object.assign(state(m), { sameButton: button(m, 'spec') === specButton });
  specButton.click();
  out.foldedAgain = state(m).panels[0];

  // the focus inside the checklist comes back to the same control after the rebuild
  button(m, 'spec').click();
  const docButton = () => q(m, '#stage-spec [data-open-doc]');
  const first = docButton();
  q(m, '#acts').dispatchEvent(Object.assign(new Ev('focusin'), { target: first }));
  m.doc.focused = null;
  m.board.update(data());
  out.focus = { rebuilt: docButton() !== first, back: m.doc.focused === docButton() };
  q(m, '#acts').dispatchEvent(Object.assign(new Ev('focusout'), { target: docButton() }));
  m.doc.focused = null;
  m.board.update(data());
  out.focus.afterBlur = m.doc.focused;

  // the open lists inside a panel survive too
  q(m, '#acts details.substeps').setAttribute('open', ''); q(m, '#acts details.substeps').dispatchEvent(new Ev('toggle'));
  m.board.update(data());
  out.substepsOpen = q(m, '#acts details.substeps').hasAttribute('open');

  // another plan forgets the choice
  const other = data(); other.plan.path = 'docs/plans/other.md';
  m.board.update(other);
  out.otherPlan = state(m);
  m.board.destroy();

  const shown = (d) => { const mm = mount(d, { now: input.now }); const r = { panels: panels(mm).filter((p) => !p[2]).map((p) => p[0]) };
    r.warn = all(mm, '#acts [data-act-warn]').map((n) => [n.getAttribute('data-act-warn'), text(n), Boolean(n.closest('.act'))]); mm.board.destroy(); return r; };
  const states = (spec, plan, real) => { const d = data(); [spec, plan, real].forEach((s, i) => { d.acts[i].state = s; d.acts[i].stages.forEach((x) => { delete x.state; }); }); return d; };
  out.defaults = { spec: shown(states('active', 'planned', 'planned')).panels, waiting: shown(states('done', 'planned', 'planned')).panels,
    done: shown(states('done', 'done', 'done')).panels, none: shown(states('planned', 'planned', 'planned')).panels };
  const warned = data(); warned.acts[0].warning = 'brak pre-implement';
  out.warned = shown(warned).warn;
  const live = states('done', 'done', 'active');
  live.agents = { running: [{ agent: 'a', role: 'reviewer', kind: 'review', profile: 'spec', round: 1, startedAt: new Date(input.now - 60000).toISOString() }], recent: [] };
  out.liveRound = shown(live).panels;

  const en = data(); en.lang = 'en'; en.texts = input.en;
  const e = mount(en, { now: input.now });
  out.en = { aria: q(e, '#stageBar').getAttribute('aria-label'), page: text(q(e, '#view-progress')) };
  e.board.destroy();

  // F6: the password window uses the minimum of the server (1 without one) and a grammatical text
  const account = (extra) => Object.assign({ state: 'user', name: 'ann', roles: ['approver'], approver: true }, extra);
  const password = async (extra, lang) => {
    const d = data(); if (lang === 'en') { d.lang = 'en'; d.texts = input.en; }
    const sent = [];
    const p = mount(d, { now: input.now, deps: { session: () => account(extra) }, actions: { logout: () => Promise.resolve({ ok: true }), changePassword: (x) => { sent.push(x.next); return Promise.resolve({ ok: false, code: 'weak_password' }); } } });
    const logout = q(p, '#account button[data-session="logout"]');
    q(p, '#account button[data-session="password"]').click();
    const label = text(q(p, 'label[for="pw-next"]'));
    const set = (n, v) => { q(p, `input[data-pw="${n}"]`).value = v; };
    const save = async (current, next) => { set('current', current); set('next', next); set('repeat', next); q(p, '[data-pw-save]').click(); await tick(); await tick(); return text(q(p, '[data-pw-error]')); };
    const empty = await save('old', '');
    const sentEmpty = sent.length;
    const refused = await save('old', 'x');
    p.board.destroy();
    return { label, empty, sentEmpty, refused, sent, logout: logout ? text(logout) : null };
  };
  out.password = { one: await password({}), server1: await password({ passwordMin: 1 }), en: await password({}, 'en'), two: await password({ passwordMin: 2 }), five: await password({ passwordMin: 5 }) };
  out.violations = violations;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


@unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")
class Stages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = clone(fixture_files()["plan-in-progress"])
        data["forecast"] = {"scope": "plan", "lowSeconds": 600, "medianSeconds": 900, "highSeconds": 4000, "remaining": 3, "samples": 4, "paused": False}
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

    def test_one_bar_of_stages_without_acts(self):
        self.assertEqual(self.out["violations"], [])
        self.assertEqual(self.out["order"], ["msWarn", "stageBar", "consentLine", "acts"])
        bar = self.out["bar"]
        self.assertEqual(bar["items"], [["is-done", "Spec", "zrealizowany"], ["is-done", "Plan", "zrealizowany"], ["is-now", "Realizacja", "w trakcie"]])
        self.assertEqual((bar["hidden"], bar["aria"], bar["tags"]), (False, "Etapy przebiegu", ["button"] * 3))
        self.assertEqual(self.out["en"]["aria"], "Stages of the run")
        for page, word in ((self.out["page"], r"\bAkt\b|\bI{1,3}\b"), (self.out["en"]["page"], r"\bAct\b|\bI{2,3}\b"), (self.out["title"], r"\bAkt\b")):
            self.assertIsNone(re.search(word, page), page)
        css = CSS.read_text(encoding="utf-8")
        for gone in (".roman", ".act-icon"):
            self.assertNotIn(gone, css)

    def test_the_current_stage_is_open_and_the_finished_ones_are_folded(self):
        # The implementation with a list of steps on the page is the exception: the list is its content, so the checklist starts folded.
        self.assertEqual(self.out["start"], {"panels": [["spec", "stage-spec", True], ["plan", "stage-plan", True], ["real", "stage-real", True]],
                                             "expanded": [["spec", "false", "stage-spec"], ["plan", "false", "stage-plan"], ["real", "false", "stage-real"]]})
        self.assertEqual(self.out["startWithoutSteps"], ["real"])
        self.assertEqual(self.out["defaults"], {"spec": ["spec"], "waiting": ["plan"], "done": [], "none": ["spec"]})
        self.assertEqual(self.out["liveRound"], ["spec"], "a live round of review opens its finished stage")
        self.assertRegex(CSS.read_text(encoding="utf-8"), r"\.act\[hidden\][^{]*\{ display: none; \}")

    def test_the_choice_survives_an_update_and_belongs_to_the_plan(self):
        want = [["spec", "stage-spec", False], ["plan", "stage-plan", True], ["real", "stage-real", False]]
        self.assertEqual(self.out["toggled"]["panels"], want)
        self.assertEqual([e[1] for e in self.out["toggled"]["expanded"]], ["true", "false", "true"])
        self.assertEqual((self.out["afterUpdate"]["panels"], self.out["afterUpdate"]["expanded"]), (want, self.out["toggled"]["expanded"]))
        self.assertTrue(self.out["afterUpdate"]["sameButton"], "the buttons of the bar are not rebuilt, so the focus stays on them")
        self.assertEqual(self.out["foldedAgain"], ["spec", "stage-spec", True])
        self.assertEqual(self.out["otherPlan"], self.out["start"])

    def test_the_focus_and_the_open_lists_inside_a_checklist_survive_an_update(self):
        self.assertEqual(self.out["focus"], {"rebuilt": True, "back": True, "afterBlur": None})
        self.assertTrue(self.out["substepsOpen"])

    def test_a_warning_stays_in_sight_when_its_stage_is_folded(self):
        self.assertEqual(self.out["warned"], [["spec", "⚠ brak pre-implement", False]])

    def test_the_progress_row_has_the_count_the_bar_and_the_forecast(self):
        row = self.out["row"]
        self.assertEqual(row["kids"], ["progress-count", "bar", "forecast"])
        self.assertTrue(row["count"].startswith("40%"), row["count"])
        self.assertIn("2 z 5 kroków zrobionych", row["count"])
        self.assertRegex(row["forecast"], r"w tym tempie koniec ok\. \d\d:\d\d–\d\d:\d\d \(rząd wielkości, nie obietnica\)\. ?Jak liczona jest prognoza")  # the sentence, then only the folded method
        self.assertEqual((row["last"], row["inPanels"]), ("progress-block", 0))

    def test_the_password_minimum_is_the_one_of_the_server_and_the_text_is_grammatical(self):
        got = self.out["password"]
        for name in ("one", "server1"):
            self.assertEqual(got[name]["label"], "Nowe hasło (co najmniej 1 znak)", name)
            self.assertEqual(got[name]["empty"], "Nowe hasło jest za krótkie (co najmniej 1 znak).", name)
            self.assertEqual((got[name]["sentEmpty"], got[name]["sent"]), (0, ["x"]), "an empty password is not sent, one character is")
            self.assertEqual(got[name]["refused"], "Nowe hasło jest za krótkie (co najmniej 1 znak).", "the refusal of the server")
        self.assertEqual(got["en"]["label"], "New password (at least 1 character)")
        self.assertEqual(got["en"]["empty"], "The new password is too short (at least 1 character).")
        self.assertEqual(got["two"]["label"], "Nowe hasło (co najmniej 2 znaki)")
        self.assertEqual(got["five"]["label"], "Nowe hasło (co najmniej 5 znaków)")
        self.assertEqual((got["five"]["sentEmpty"], got["five"]["sent"]), (0, []), "a higher minimum of the server is still checked")

    def test_the_sign_out_button_stays_in_sight_in_a_narrow_host(self):
        self.assertEqual(self.out["password"]["one"]["logout"], "Wyloguj")
        css = CSS.read_text(encoding="utf-8")
        narrow = css[css.index("@container dash (max-width: 420px)"):]
        self.assertRegex(narrow, r"\.account \{ flex: 1 1 100%;")
        self.assertRegex(narrow, r"\.account \[data-session\] \{ flex: none; \}")
        self.assertRegex(css, r"@container dash \(max-width: 1100px\) \{[^@]*\.top-right \{[^}]*flex-wrap: wrap")
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css):
            if re.search(r"display:\s*none|visibility:\s*hidden", body):
                self.assertNotRegex(selector, r"data-session=.logout|\.account(?![\w\[-])(?!\[hidden\])", selector)


if __name__ == "__main__":
    unittest.main()
