"""CORE-2130 KOKPIT-ETYKIETA K1: the additive field `awaits` of a plan row, `plan_docs.plan_awaits` and the two readers of the status line
(`plan_sketch`, `plan_go_implement_signal`). Contract: a `draft` plan that is not a sketch gets `awaits: "goImplement"` when (a) it has a `Spec:`
line and that spec is `approved` at the time of the read, or (b) it has no `Spec:` line and its `statusText` (80 characters) says it waits for
GO implement. Otherwise there is no key at all."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

from skillsync_workflow import plan_docs  # noqa: E402
from tmp_paths import child  # noqa: E402

WAITS = "goImplement"
PL = "draft (czeka na GO implement)"
EN = "draft (waiting for GO implement)"

# (name, plan status word, statusText, status of the spec: None = no `Spec:` line, "missing" = a line and no file, expected)
CASES = (
    ("draft, spec approved, no signal", "draft", "draft", "approved", WAITS),
    ("draft, spec approved, after review", "draft", "draft (po review r2)", "approved", WAITS),
    ("draft, spec approved, no statusText", "draft", None, "approved", WAITS),
    ("draft, no spec, signal pl", "draft", PL, None, WAITS),
    ("draft, no spec, signal en", "draft", EN, None, WAITS),
    ("draft, no spec, signal in capitals", "draft", "draft (CZEKA NA GO IMPLEMENT)", None, WAITS),
    ("sketch pl, spec approved", "draft", "draft (szkic)", "approved", None),
    ("sketch en, spec approved", "draft", "draft (Sketch)", "approved", None),
    ("waits for the spec pl, spec approved", "draft", "draft (czeka na spec)", "approved", None),
    ("waits for the spec en, spec approved", "draft", "draft (waiting for spec)", "approved", None),
    ("sketch wins over the signal without a spec", "draft", "draft (szkic, czeka na GO implement)", None, None),
    ("spec draft", "draft", "draft", "draft", None),
    ("spec draft, signal in the status", "draft", PL, "draft", None),
    ("spec implemented", "draft", "draft", "implemented", None),
    ("spec implemented, signal in the status", "draft", PL, "implemented", None),
    ("spec in progress", "draft", "draft", "in_progress", None),
    ("spec done", "draft", "draft", "done", None),
    ("spec archived", "draft", "draft", "archived", None),
    ("spec line without a file, signal in the status", "draft", PL, "missing", None),
    ("no spec, no signal", "draft", "draft", None, None),
    ("no spec, no statusText", "draft", None, None, None),
    ("no spec, waits for GO plan only", "draft", "draft (czeka na GO plan)", None, None),
    ("approved plan", "approved", "approved (czeka na GO implement)", "approved", None),
    ("plan in progress", "in_progress", "in_progress (czeka na GO implement)", "approved", None),
    ("done plan", "done", "done (czeka na GO implement)", "approved", None),
    ("approved plan without a spec", "approved", "approved (czeka na GO implement)", None, None),
)


class PureFunction(unittest.TestCase):
    def test_the_table_of_cases(self):
        for name, status, status_text, spec_status, expected in CASES:
            with self.subTest(case=name):
                self.assertEqual(plan_docs.plan_awaits(status, status_text, spec_status), expected)

    def test_the_sketch_words_in_both_languages_and_any_case(self):
        for text in ("draft (szkic)", "draft (SZKIC)", "draft (sketch)", "Draft (Sketch)", "draft (czeka na spec)", "draft (Czeka Na Spec)",
                     "draft (waiting for spec)", "draft (WAITING FOR SPEC)"):
            with self.subTest(text=text):
                self.assertIs(plan_docs.plan_sketch(text), True)
        for text in ("", "draft", PL, EN, "draft (spec approved)", "draft (po review)"):
            with self.subTest(text=text):
                self.assertIs(plan_docs.plan_sketch(text), False)

    def test_the_signal_of_go_implement_in_both_languages_and_any_case(self):
        for text in (PL, EN, "draft (Czeka na GO Implement)", "draft (WAITING FOR GO IMPLEMENT)"):
            with self.subTest(text=text):
                self.assertIs(plan_docs.plan_go_implement_signal(text), True)
        for text in ("", "draft", "draft (czeka na GO plan)", "draft (waiting for GO plan)", "draft (GO implement)", "draft (szkic)"):
            with self.subTest(text=text):
                self.assertIs(plan_docs.plan_go_implement_signal(text), False)


class ConsentButtonsShareTheReading(unittest.TestCase):
    """K5: the consent button of GO implement reads the sketch and the signal of the status line as `plan_awaits` does (one rule, two readers).
    Without a spec: the button waits for GO implement exactly when the row gets `awaits`; a sketch has no button of the plan at all."""

    def plan_button(self, status, status_text):
        from skillsync_workflow.dashboard import core as dashboard
        plan = {'path': 'docs/plans/x.md', 'status': status, 'statusText': status_text, 'fileSha': 'a' * 40}
        buttons = dashboard.consent_buttons({'exists': False}, plan, [], [], [], 'c' * 40, True)
        return next((button for button in buttons if button['kind'] == 'plan'), None)

    def test_the_draft_cases_without_a_spec(self):
        for name, status, status_text, spec_status, expected in CASES:
            if status != 'draft' or spec_status is not None or status_text is None:
                continue
            with self.subTest(case=name):
                button = self.plan_button(status, status_text)
                if plan_docs.plan_sketch(status_text):
                    self.assertIsNone(button, 'a sketch has no consent button of the plan')
                else:
                    self.assertEqual(button['state'] == 'waiting', expected == WAITS)

    def test_every_sketch_word_hides_the_button(self):
        for text in ("draft (szkic)", "draft (Sketch)", "draft (czeka na spec)", "draft (WAITING FOR SPEC)"):
            with self.subTest(text=text):
                self.assertIsNone(self.plan_button('draft', text))


class PlanRows(unittest.TestCase):
    """The same rules through `list_plans` on a project on disk."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="plan-awaits-")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "proj"
        (self.root / "docs" / "plans").mkdir(parents=True)
        (self.root / "docs" / "specs").mkdir(parents=True)

    def write_plan(self, name, status_line, spec=None):
        path = child(self.root / "docs" / "plans", f"{name}.md")
        spec_line = f"Spec: {spec}\n" if spec else ""
        path.write_text(f"# Plan: {name}\n\nStatus: {status_line}\n{spec_line}\n## Progress\n\n- [ ] S1 krok\n", encoding="utf-8")
        return path

    def write_spec(self, name, status):
        path = child(self.root / "docs" / "specs", f"{name}.md")
        path.write_text(f"# Spec: {name}\n\nStatus: {status}\n", encoding="utf-8")
        return path

    def rows(self):
        return {Path(row["path"]).stem: row for row in plan_docs.list_plans(self.root)}

    def assert_awaits(self, row, expected):
        if expected is None:
            self.assertNotIn("awaits", row, "no key at all, not `None`")
        else:
            self.assertEqual(row.get("awaits"), expected)

    def test_the_table_of_cases_on_files(self):
        expected = {}
        for index, (name, status, status_text, spec_status, awaits) in enumerate(CASES):
            key = f"2026-01-{index + 1:02d}-case"
            if status_text is None:
                continue   # a plan file with a status always has a statusText
            spec = None
            if spec_status is not None:
                spec = f"docs/specs/{key}.md"
                if spec_status != "missing":
                    self.write_spec(key, spec_status)
            self.write_plan(key, status_text, spec)
            expected[key] = (name, status, awaits)
        rows = self.rows()
        self.assertEqual(set(rows), set(expected), "control: every case is listed")
        for key, (name, status, awaits) in expected.items():
            with self.subTest(case=name):
                self.assertEqual(rows[key]["status"], status, "control: the status of the document stays")
                self.assert_awaits(rows[key], awaits)

    def test_only_the_first_80_characters_of_the_status_line_count(self):
        signal = "czeka na GO implement"
        inside = "draft (" + "x" * (80 - len("draft (") - len(signal) - 1) + " " + signal + ")"
        after = "draft (" + "x" * 90 + " " + signal + ")"
        straddling = "draft (" + "x" * (80 - len("draft (") - 10) + " " + signal + ")"
        sketch_after = "draft (" + "x" * 90 + " szkic)"
        self.assertEqual(inside[:80].count(signal), 1, "control: the signal ends inside the cut")
        self.assertNotIn(signal, straddling[:80], "control: the signal is cut in half")
        self.write_plan("2026-02-01-inside", inside)
        self.write_plan("2026-02-02-after", after)
        self.write_plan("2026-02-03-straddling", straddling)
        self.write_spec("late-sketch", "approved")
        self.write_plan("2026-02-04-sketch-after", sketch_after, "docs/specs/late-sketch.md")
        rows = self.rows()
        self.assert_awaits(rows["2026-02-01-inside"], WAITS)
        self.assert_awaits(rows["2026-02-02-after"], None)
        self.assert_awaits(rows["2026-02-03-straddling"], None)
        self.assert_awaits(rows["2026-02-04-sketch-after"], WAITS)

    def test_a_spec_outside_the_project_is_a_spec_without_a_file(self):
        outside = self.root.parent / "outside.md"
        outside.write_text("# Spec: outside\n\nStatus: approved\n", encoding="utf-8")
        self.write_spec("inside", "approved")
        self.write_plan("2026-03-01-escape", PL, "docs/specs/../../../outside.md")
        self.write_plan("2026-03-02-absolute", PL, str(outside))
        self.write_plan("2026-03-03-inside", "draft", "docs/specs/inside.md")
        rows = self.rows()
        self.assert_awaits(rows["2026-03-01-escape"], None)
        self.assert_awaits(rows["2026-03-02-absolute"], None)
        self.assert_awaits(rows["2026-03-03-inside"], WAITS)

    def test_a_spec_without_a_status_line_is_a_spec_in_another_state(self):
        """The spec is there but has no `Status:` line: not `approved`, and the signal of the status line is not read (no "no `Spec:` line")."""
        path = child(self.root / "docs" / "specs", "no-status.md")
        path.write_text("# Spec: no status\n\nData: 2026-05-01\n", encoding="utf-8")
        self.write_plan("2026-05-01-no-status", PL, "docs/specs/no-status.md")
        self.write_plan("2026-05-02-no-status-plain", "draft", "docs/specs/no-status.md")
        rows = self.rows()
        self.assert_awaits(rows["2026-05-01-no-status"], None)
        self.assert_awaits(rows["2026-05-02-no-status-plain"], None)

    def test_the_status_of_the_spec_is_read_at_every_call_and_not_kept_with_the_plan(self):
        """GO plan changes the spec only: the plan file stays as it was and its parsed content stays in the cache of plans."""
        spec = self.write_spec("moving", "draft")
        plan = self.write_plan("2026-04-01-moving", "draft", "docs/specs/moving.md")
        before = plan.stat().st_mtime_ns
        with mock.patch.object(plan_docs, "DOC_SETTLE_NS", -10**12):   # a file written a moment ago is kept too
            self.assert_awaits(self.rows()["2026-04-01-moving"], None)
            self.assertIsNotNone(plan_docs._PLAN_CACHE[str(plan)][0], "control: the plan is answered from the cache from now on")
            spec.write_text("# Spec: moving\n\nStatus: approved\n", encoding="utf-8")
            self.assert_awaits(self.rows()["2026-04-01-moving"], WAITS)
            spec.write_text("# Spec: moving\n\nStatus: implemented\n", encoding="utf-8")
            self.assert_awaits(self.rows()["2026-04-01-moving"], None)
            spec.write_text("# Spec: moving\n\nStatus: approved\n", encoding="utf-8")
            self.assert_awaits(self.rows()["2026-04-01-moving"], WAITS)
            spec.unlink()
            self.assert_awaits(self.rows()["2026-04-01-moving"], None)
        self.assertEqual(plan.stat().st_mtime_ns, before, "control: the plan was never written again")


if __name__ == "__main__":
    unittest.main()
