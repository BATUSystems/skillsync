"""CORE-2700-DASH F3.8 (W9): the warning about a lagging progress log above the list of steps.

The data are the fields of rule Z5 of CORE-2700-PROGRESS: the `run` objects of `tests/fixtures/dashboard_progress/` are put into a status of the contract
fixtures and drawn in the shadow DOM of the renderer test, in Polish and in English. The page shows only the non-empty parts and computes nothing; without
parts, also for an older server without the fields, there is no warning.
"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from skillsync_workflow import i18n  # noqa: E402
from tests.test_skillsync_dashboard_renderer import HARNESS, NODE_MAJOR, RENDERER, fixture_files, ms  # noqa: E402
from tests.test_skillsync_dashboard_renderer_compat import run_with  # noqa: E402

SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")
SHAPES = ROOT / "tests" / "fixtures" / "dashboard_progress"
FIELDS = ("unloggedSteps", "unreadableLines", "staleMinutes")

_HEAD = HARNESS[:HARNESS.index("(async () => {\n  const out = { fixtures: {}")]
# one board per case, the statuses of a case are given to it one after another
_TAIL = r"""
const seen = (m) => {
  const el = m.root.querySelector('#staleWarn');
  const tips = [];
  walk(el, (n) => { if (n instanceof E) ['title', 'data-tip', 'data-desc', 'data-desc-extra', 'aria-label'].forEach((k) => { if (n.hasAttribute(k)) tips.push(k); }); });
  const siblings = [...el.parentNode.childNodes];
  return { hidden: el.hidden, role: el.getAttribute('role'), cls: el.getAttribute('class'), view: el.parentNode.getAttribute('id'),
    next: siblings[siblings.indexOf(el) + 1].getAttribute('id'), icons: el.querySelectorAll('svg').length, tips,
    title: text(el.querySelector('strong')), items: [...el.querySelectorAll('li')].map(text), text: text(el) };
};
const cases = {};
for (const c of input.cases) {
  const m = mount(c.steps[0], { now: c.now });
  const out = [seen(m)];
  let node = m.root.querySelector('#staleWarn strong');
  const kept = [];
  for (const json of c.steps.slice(1)) {
    m.board.update(json);
    out.push(seen(m));
    const next = m.root.querySelector('#staleWarn strong');
    kept.push(next === node);
    node = next;
  }
  cases[c.name] = { states: out, kept };
  m.board.destroy();
}
process.stdout.write(JSON.stringify({ cases, violations }));
"""


def shape(name: str) -> dict:
    return json.loads((SHAPES / f"{name}.json").read_text(encoding="utf-8"))["run"]


def status(run: dict, lang: str = "pl") -> dict:
    """A status of an `in_progress` plan whose `run` has the Z5 fields of `run` and no others (none for an older server)."""
    data = json.loads(json.dumps(fixture_files()["plan-in-progress"]))
    for field in FIELDS:
        data["run"].pop(field, None)
        if field in run:
            data["run"][field] = run[field]
    if lang == "en":
        data["lang"] = "en"
        data["texts"] = i18n.catalog_for_client("en")
    return data


def draw(cases: dict[str, list[dict]], renderer: Path = RENDERER) -> dict:
    items = [{"name": name, "steps": steps, "now": ms(steps[0]["generatedAt"])} for name, steps in cases.items()]
    out = run_with(renderer, _HEAD + _TAIL, {"cases": items})
    if out["violations"]:
        raise AssertionError(out["violations"])
    return out["cases"]


ALL = {"unloggedSteps": ["F1.2", "F1.1"], "unreadableLines": 5, "staleMinutes": 47}
# (language, run) -> the items of the warning, [] = no warning
EXPECTED = {
    ("pl", "empty"): [],
    ("pl", "old-server"): [],
    ("pl", "unlogged-steps"): ["Kroki odhaczone w planie bez wpisu „zrobione:” w checkpoints.md: S1, S2"],
    ("pl", "unreadable-lines"): ["2 linie checkpoints.md są nieczytane"],
    ("pl", "stale-minutes"): ["checkpoints.md jest o 47 min starszy niż najnowszy rekord przebiegu"],
    ("en", "empty"): [],
    ("en", "old-server"): [],
    ("en", "unlogged-steps"): ['Steps ticked in the plan with no "done:" entry in checkpoints.md: S1, S2'],
    ("en", "unreadable-lines"): ["2 lines of checkpoints.md are not read"],
    ("en", "stale-minutes"): ["checkpoints.md is 47 min older than the newest run record"],
}
TITLES = {"pl": "Postęp może być nieaktualny", "en": "The progress may be out of date"}


@SKIP
class TheWarningAboutALaggingLog(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cases = {f"{lang}|{name}": [status(shape(name), lang)] for lang, name in EXPECTED}
        for lang in ("pl", "en"):
            for count in (1, 5):
                cases[f"{lang}|lines-{count}"] = [status({"unreadableLines": count}, lang)]
            cases[f"{lang}|all"] = [status(ALL, lang)]
        # the server decides: a small number is shown as sent; a value of another type is no datum
        cases["small"] = [status({"staleMinutes": 1})]
        cases["junk"] = [status({"unloggedSteps": "S1", "unreadableLines": "2", "staleMinutes": True})]
        cases["junk-ids"] = [status({"unloggedSteps": [None, "", 7], "unreadableLines": -1, "staleMinutes": 0})]
        cases["updates"] = [status(ALL), status(ALL), status({"staleMinutes": 50}), status(shape("old-server")), status(ALL), status(ALL, "en")]
        cls.out = draw(cases)

    def one(self, name: str) -> dict:
        return self.out[name]["states"][0]

    def test_every_shape_of_the_server_in_both_languages(self):
        self.assertEqual(sorted({name for _, name in EXPECTED}), sorted(path.stem for path in SHAPES.glob("*.json")))
        for (lang, name), items in EXPECTED.items():
            with self.subTest(lang=lang, shape=name):
                got = self.one(f"{lang}|{name}")
                self.assertEqual(got["hidden"], not items)
                self.assertEqual(got["items"], items)
                self.assertEqual(got["title"], TITLES[lang] if items else None)
                if not items:
                    self.assertEqual(got["text"], "")

    def test_the_parts_together_keep_the_order_of_the_server(self):
        self.assertEqual(self.one("pl|all")["items"], [
            "Kroki odhaczone w planie bez wpisu „zrobione:” w checkpoints.md: F1.2, F1.1",
            "5 linii checkpoints.md jest nieczytanych",
            "checkpoints.md jest o 47 min starszy niż najnowszy rekord przebiegu"])
        self.assertEqual(len(self.one("en|all")["items"]), 3)

    def test_plural_forms_of_the_unread_lines(self):
        self.assertEqual(self.one("pl|lines-1")["items"], ["1 linia checkpoints.md jest nieczytana"])
        self.assertEqual(self.one("pl|lines-5")["items"], ["5 linii checkpoints.md jest nieczytanych"])
        self.assertEqual(self.one("en|lines-1")["items"], ["1 line of checkpoints.md is not read"])
        self.assertEqual(self.one("en|lines-5")["items"], ["5 lines of checkpoints.md are not read"])

    def test_the_page_computes_nothing_and_takes_only_data_of_the_contract_types(self):
        self.assertEqual(self.one("small")["items"], ["checkpoints.md jest o 1 min starszy niż najnowszy rekord przebiegu"])
        for name in ("junk", "junk-ids"):
            with self.subTest(name):
                self.assertTrue(self.one(name)["hidden"])

    def test_above_the_steps_readable_without_colour_hover_or_a_label(self):
        for name in ("pl|all", "en|all", "pl|old-server"):
            with self.subTest(name):
                got = self.one(name)
                self.assertEqual((got["view"], got["next"], got["cls"], got["role"]), ("view-progress", "phases", "stale-warn", "status"))
                self.assertEqual(got["tips"], [])
        got = self.one("pl|all")
        self.assertEqual(got["icons"], 1)
        self.assertTrue(got["title"], "a heading in words says what the colour of the bar means")

    def test_an_update_rebuilds_only_a_changed_warning(self):
        states, kept = self.out["updates"]["states"], self.out["updates"]["kept"]
        self.assertEqual([state["hidden"] for state in states], [False, False, False, True, False, False])
        self.assertTrue(kept[0], "the same data: the same nodes, so a screen reader is not told again")
        self.assertEqual(states[2]["items"], ["checkpoints.md jest o 50 min starszy niż najnowszy rekord przebiegu"])
        self.assertEqual(states[3]["text"], "")
        self.assertEqual(states[5]["title"], TITLES["en"])

    def test_negative_control_a_renderer_that_ignores_a_part_is_noticed(self):
        source = RENDERER.read_text(encoding="utf-8")
        old = 'unread ? tr("ui.staleWarn.unreadable", {}, unread) : null,'
        self.assertIn(old, source, "the planted change no longer finds its place in the renderer")
        with tempfile.TemporaryDirectory() as tmp:
            changed = Path(tmp) / "dashboard-render.js"
            changed.write_text(source.replace(old, "null,"), encoding="utf-8")
            got = draw({"c": [status(shape("unreadable-lines"))]}, changed)["c"]["states"][0]
        self.assertTrue(got["hidden"])
        self.assertNotEqual(got["items"], EXPECTED[("pl", "unreadable-lines")])

    def test_the_bar_wraps_in_a_narrow_column(self):
        css = (RENDERER.parent / "app.css").read_text(encoding="utf-8")
        rule = css[css.index(".stale-warn {"):]
        self.assertIn("overflow-wrap: anywhere", rule[:rule.index("}")])
        self.assertIn(".stale-warn-body { min-width: 0; }", css)
        self.assertIn(".stale-warn[hidden] { display: none; }", css)


if __name__ == "__main__":
    unittest.main()
