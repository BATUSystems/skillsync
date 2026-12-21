"""I18N-1 (zgodność wstecz renderera): zamrożone renderery 1.5.0 / 1.11.0 / 1.12.0 i polska strona bieżącego renderera.

- K4: każdy stary renderer rysuje scenariusze testu `renderer_i18n` z polami `lang` + `texts` dokładnie tak samo jak bez nich.
- Zgodność danych ze stroną sprawdza `test_skillsync_dashboard_renderer_parity`, a zapis wzorcowy strony `test_skillsync_dashboard_page_golden`; tu zostają pytania ze speca,
  chip trybu dostarczania, pole `agents` i `lang: pl` na wszystkich scenariuszach (`tests/fixtures/dashboard/*/expected*.json` i dodatkowe stany).
- K2 na realnej stronie: zwinięte opisy z prawdziwym `descriptions.en.json` są po angielsku, z `descriptions.json` po polsku.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from tests.test_skillsync_dashboard_renderer import HARNESS, NODE, NODE_MAJOR, RENDERER, fixture_files, ms  # noqa: E402
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, JS_TAIL, POLISH, clone, scenarios, ui_catalog  # noqa: E402
from tests.test_skillsync_dashboard_questions_render import assert_tab_matches_data, probe_cases  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures"
OLD = {version: FIXTURES / f"renderer-{version}" / "dashboard-render.js" for version in ("1.5.0", "1.11.0", "1.12.0")}
DESCRIPTIONS = RENDERER.parents[1] / "descriptions.json"
DESCRIPTIONS_EN = RENDERER.parents[1] / "descriptions.en.json"
RUN_LIMIT_SECONDS = 8   # one run of all scenarios takes ~0.5 s; a leaked toast timer (10 s ok, 30 s error) pushes it past this, with a 15x margin for slow runners
SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")
# the part of the scenario harness that draws the scenarios; the plural parity and injection probes need the catalog of the new renderer
# `board.t` is new (an old renderer has no catalog): the probe of the live texts asks for it only when it exists
RUNS_TAIL = JS_TAIL.replace("m.board.t('ui.httpError', { status: 502 })", "(m.board.t ? m.board.t('ui.httpError', { status: 502 }) : '')")
assert "m.board.t ?" in RUNS_TAIL
RUNS_TAIL = RUNS_TAIL[:RUNS_TAIL.index("  // plural parity")] + "  process.stdout.write(JSON.stringify({ runs: out.runs, violations }));\n})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });\n"


def run_with(renderer: Path, source: str, payload: dict, timeout: int = 300) -> dict:
    with tempfile.TemporaryDirectory() as tmp:
        harness, data = Path(tmp) / "harness.cjs", Path(tmp) / "input.json"
        harness.write_text(source, encoding="utf-8")
        data.write_text(json.dumps(payload), encoding="utf-8")
        started = time.monotonic()
        proc = subprocess.run([NODE, str(harness), str(renderer), str(data)], capture_output=True, text=True, timeout=timeout, cwd=tmp)
        elapsed = time.monotonic() - started
    # a mount that is not destroyed leaves a real toast timer (10 s / 30 s) and Node waits for it before it exits; that once made one run last 30 s
    if elapsed > RUN_LIMIT_SECONDS:
        raise AssertionError(f"a node run took {elapsed:.0f} s (> {RUN_LIMIT_SECONDS} s): a mount without `board.destroy()` keeps a timer alive")
    if proc.returncode != 0 or not proc.stdout.strip():
        raise AssertionError(f"node rc={proc.returncode}: {proc.stderr[-2000:]}")
    out = json.loads(proc.stdout)
    if "fatal" in out:
        raise AssertionError(out["fatal"])
    return out


def scenario_run(renderer: Path, items: list[dict]) -> dict:
    return run_with(renderer, HEAD + RUNS_TAIL, {"fixtures": {}, "now": {}, "scenarios": items, "catalogs": {"en": ui_catalog("en"), "pl": ui_catalog("pl")}})


# `deps.texts` as a function `(lang) => object` (the new bridge): every scenario gets one; `textsMode: "strip"` drops `deps.texts` instead
_DEPS_LINE = "const deps = Object.assign({}, deps0, sc.deps);"
assert _DEPS_LINE in RUNS_TAIL
TEXTS_TAIL = RUNS_TAIL.replace(_DEPS_LINE, _DEPS_LINE + """
    if (input.textsMode === 'fn') { const own = deps.texts || {}; deps.texts = () => own; }
    if (input.textsMode === 'strip') delete deps.texts;""")


def texts_run(renderer: Path, items: list[dict], mode: str) -> dict:
    return run_with(renderer, HEAD + TEXTS_TAIL, {"fixtures": {}, "now": {}, "scenarios": items, "textsMode": mode,
                                                  "catalogs": {"en": ui_catalog("en"), "pl": ui_catalog("pl")}})


def has_spec_questions(item: dict) -> bool:
    data = item["json"]
    spec = any(isinstance(data.get(field), dict) and data[field].get("items") for field in ("blockingQuestions", "assumptions"))
    return spec or isinstance((data.get("expertQuestions") or {}).get("current"), dict)


# CORE-1170-MODE: the header of the page has a chip of the delivery mode (new in the catalog renderer; the frozen 1.12.0 draws nothing of the kind). It adds two lines of text to every
# status with a `delivery.mode`: the tip and the label. The expected wording is computed here from the INPUT of the scenario (not read back from the renderer); `strip_mode_chip` finds exactly
# those two lines on the page of the new renderer (it asserts they are there, in this order).
BAD_MODE_TIP = "Nieprawidłowy tryb dostarczania w manifeście (delivery.mode albo delivery.base): nie zakładaj »pr«, zapytaj użytkownika"


def mode_chip_lines(delivery) -> tuple[str, str] | None:
    """(label, detail): the chip of the mode and the line beside it for the `delivery` of a status, None when it must not be drawn (no object, no non-empty text `mode`)."""
    if not isinstance(delivery, dict):
        return None
    mode = delivery.get("mode")
    if mode == "invalid" or delivery.get("source") == "invalid":
        return "tryb dostarczania: błąd", BAD_MODE_TIP
    if not isinstance(mode, str) or not mode:
        return None
    base = delivery.get("base") if isinstance(delivery.get("base"), str) and delivery.get("base") else ""
    source = "domyślny (brak delivery.mode w manifeście)" if delivery.get("source") == "default" else "z manifestu"
    return f"tryb: {mode}, baza: {base}" if base else f"tryb: {mode}", f"Tryb dostarczania: {mode}; baza: {base or 'brak'}; źródło: {source}"


def strip_mode_chip(snap: str, delivery) -> str:
    """The page text of the NEW renderer without the two lines of the mode chip. The chip must be there when the input has a mode (and only then)."""
    lines = snap.split("\n")
    expected = mode_chip_lines(delivery)
    if expected is None:
        assert not any(line.startswith(("Tryb dostarczania:", "tryb: ", "tryb dostarczania:")) for line in lines), "a chip of the mode drawn without a mode in the status"
        return snap
    # a scenario with actions dumps the page several times (one dump per state): the chip is in every dump, so the pair is removed wherever it stands, at least once
    out, found, i = [], 0, 0
    while i < len(lines):
        if i + 1 < len(lines) and (lines[i], lines[i + 1]) == expected:
            found += 1
            i += 2
        else:
            out.append(lines[i])
            i += 1
    assert found >= 1, f"the chip of the mode {expected} is not in the page text"
    return "\n".join(out)


def plain(items):
    out = clone(items)
    for item in out:
        item["json"].pop("lang", None)
        item["json"].pop("texts", None)
    return out


def with_english(items):
    out = clone(items)
    for item in out:
        item["json"]["lang"] = "en"
        item["json"]["texts"] = "@en"
    return out


@SKIP
class OldRenderersIgnoreLangAndTexts(unittest.TestCase):
    """K4 on every frozen renderer: the same scenarios with `lang`+`texts` draw the same text as without them."""

    @classmethod
    def setUpClass(cls):
        cls.items = scenarios()

    def check(self, version):
        renderer = OLD[version]
        self.assertTrue(renderer.is_file(), renderer)
        bare = scenario_run(renderer, plain(self.items))
        dressed = scenario_run(renderer, with_english(self.items))
        self.assertEqual(bare["violations"], [])
        self.assertEqual(dressed["violations"], [])
        self.assertEqual(sorted(bare["runs"]), sorted(item["name"] for item in self.items))
        self.assertEqual(sorted(dressed["runs"]), sorted(bare["runs"]))
        for name, snap in bare["runs"].items():
            with self.subTest(renderer=version, scenario=name):
                self.assertGreater(len(snap), 50)
                self.assertEqual(dressed["runs"][name], snap)

    def test_renderer_1_5_0(self):
        self.check("1.5.0")

    def test_renderer_1_11_0(self):
        self.check("1.11.0")

    def test_renderer_1_12_0(self):
        self.check("1.12.0")


@SKIP
class OldRenderersDrawABlockedRun(unittest.TestCase):
    """TESTLOG K3: the frozen renderers with a tests tab (1.11.0, 1.12.0) do not know the attempt state `blocked`: they still draw the section, without a label
    (Breaking: None), and the current renderer labels it "zablokowany"."""

    def test_blocked_section_is_drawn_by_every_frozen_renderer_with_a_tests_tab(self):
        items = plain([item for item in scenarios() if item["name"] == "tests-tab"])
        self.assertEqual(len(items), 1)
        self.assertIn("blocked", [section["state"] for section in items[0]["json"]["tests"]["sections"]])
        for version in ("1.11.0", "1.12.0"):
            with self.subTest(renderer=version):
                out = scenario_run(OLD[version], items)
                self.assertEqual(out["violations"], [])
                self.assertIn("Blocked", out["runs"]["tests-tab"])   # the title of the blocked step: the section is there
                self.assertNotIn("zablokowany", out["runs"]["tests-tab"])
        current = scenario_run(RENDERER, items)
        self.assertEqual(current["violations"], [])
        self.assertIn("zablokowany", current["runs"]["tests-tab"])


@SKIP
class TextsFunctionBridge(unittest.TestCase):
    """`deps.texts` may be a function `(lang) => object`. An old renderer reads `texts.live` of the function (undefined) and keeps its own texts;
    the new renderer with a function returning the static object draws what it draws with the static object."""

    @classmethod
    def setUpClass(cls):
        cls.items = scenarios()

    def check_old(self, version):
        renderer = OLD[version]
        as_function = texts_run(renderer, self.items, "fn")
        without = texts_run(renderer, self.items, "strip")
        self.assertEqual(as_function["violations"], [])
        self.assertEqual(sorted(as_function["runs"]), sorted(without["runs"]))
        for name, snap in without["runs"].items():
            with self.subTest(renderer=version, scenario=name):
                self.assertEqual(as_function["runs"][name], snap)

    def test_renderer_1_5_0(self):
        self.check_old("1.5.0")

    def test_renderer_1_11_0(self):
        self.check_old("1.11.0")

    def test_renderer_1_12_0(self):
        self.check_old("1.12.0")

    def test_new_renderer_function_equals_static_object(self):
        static = scenario_run(RENDERER, self.items)
        as_function = texts_run(RENDERER, self.items, "fn")
        self.assertEqual(as_function["violations"], [])
        self.assertEqual(sorted(as_function["runs"]), sorted(static["runs"]))
        for name, snap in static["runs"].items():
            with self.subTest(scenario=name):
                self.assertEqual(as_function["runs"][name], snap)


@SKIP
class PolishPageOfTheCurrentRenderer(unittest.TestCase):
    """The Polish page (a status without `lang` and `texts`): the parts that differ from or must ignore what the renderer of 1.12.0 (`ccc01eb`) knew."""

    def test_scenarios_with_spec_questions_draw_both_groups(self):
        """CORE-QTAB: every scenario with spec questions (or a `current`), also the `agents-*`/`eta` ones that have them,
        is drawn by the new renderer with both groups, the counters and the marks the spec asks for (K1, K3, K6, K7, K8), computed from the same input."""
        items = [item for item in plain(scenarios()) if has_spec_questions(item)]
        names = {item["name"] for item in items}
        self.assertGreaterEqual(len(names), 40, "the scenarios with spec questions: a drop means the filter lost them")
        self.assertTrue({"fixture:plan-in-progress", "fixture:questions", "fixture:spec-act", "questions-tab", "questions-realize-overflow", "questions-no-realize", "eta-prototype-stage-over",
                         "agents-live-round", "prototype-writing-waiting"} <= names, sorted(names))
        got = probe_cases([{"name": item["name"], "json": item["json"], "now": item["now"], "deps": item["deps"]} for item in items])
        self.assertEqual(sorted(got), sorted(names))
        for item in items:
            with self.subTest(scenario=item["name"]):
                assert_tab_matches_data(self, item["json"], got[item["name"]])   # rows, text/title, `+N więcej`, counters, tip, marks
        self.assertEqual(got["questions-realize-overflow"]["groups"][0]["more"], ["+31 więcej"], "the overflow scenario shows the note")

    def test_delivery_mode_chip_wording_follows_the_input_of_every_scenario(self):
        """CORE-1170-MODE: the chip of the mode is new in the header, so it is proven here for EVERY scenario:
        with a mode in the input the new page has the label and the line beside it (wording computed from the input), the frozen 1.12.0 has neither; without it neither has them."""
        items = plain(scenarios())
        extra = []
        for name, delivery in (("no-field", "@drop"), ("not-object", "direct"), ("numeric-mode", {"mode": 5, "base": "main"}), ("empty-mode", {"mode": "", "base": "main"}),
                               ("source-invalid", {"mode": None, "base": None, "source": "invalid"}), ("hostile-base", {"mode": "direct", "base": "<img src=x onerror=alert(1)>", "source": "manifest"})):
            item = clone([next(i for i in items if i["name"] == "fixture:plan-in-progress")])[0]
            item["name"] = "mode-" + name
            if delivery == "@drop":
                item["json"].pop("delivery")
            else:
                item["json"]["delivery"] = delivery
            extra.append(item)
        items += extra
        new, old = scenario_run(RENDERER, items), scenario_run(OLD["1.12.0"], items)
        self.assertEqual((new["violations"], old["violations"]), ([], []))
        with_chip = without = 0
        for item in items:
            name, lines = item["name"], new["runs"][item["name"]].split("\n")
            expected = mode_chip_lines(item["json"].get("delivery"))
            with self.subTest(scenario=name):
                if expected is None:
                    without += 1
                    self.assertFalse([line for line in lines if line.startswith(("Tryb dostarczania:", "tryb: ", "tryb dostarczania:"))])
                else:
                    with_chip += 1
                    self.assertGreaterEqual(sum(1 for i in range(len(lines) - 1) if (lines[i], lines[i + 1]) == expected), 1, expected)
                    self.assertNotIn(expected[0], old["runs"][name].split("\n"))
                    self.assertNotIn(expected[1], old["runs"][name].split("\n"))
        self.assertGreaterEqual(with_chip, 60)
        self.assertGreaterEqual(without, 3)
        self.assertEqual(new["runs"]["mode-hostile-base"].count("<img src=x onerror=alert(1)>"), 2, "the base is text (label and the line beside it, a single dump)")
        self.assertEqual(mode_chip_lines({"mode": "invalid", "base": "x", "source": "manifest"})[0], "tryb dostarczania: błąd")
        # the normaliser itself can fail: a page without the chip, or with a different one, is refused
        page = new["runs"]["fixture:plan-in-progress"]
        with self.assertRaises(AssertionError):
            strip_mode_chip(page, {"mode": "pr", "base": "other", "source": "manifest"})
        with self.assertRaises(AssertionError):
            strip_mode_chip(page, None)

    def test_the_frozen_renderer_ignores_the_agents_field(self):
        items = [item for item in plain(scenarios()) if item["name"].startswith("agents-")]
        self.assertEqual(len(items), 3)
        bare = clone(items)
        for item in bare:
            item["json"].pop("agents")
        shown, without = scenario_run(OLD["1.12.0"], items), scenario_run(OLD["1.12.0"], bare)
        self.assertEqual(shown["violations"], [])
        self.assertEqual(shown["runs"], without["runs"])

    def test_status_with_lang_pl_and_foreign_texts_is_the_same_page(self):
        """`lang: pl` keeps the built-in text even when a (misbehaving) server sends `texts` of another language."""
        items = plain(scenarios())
        dressed = clone(items)
        for item in dressed:
            item["json"]["lang"] = "pl"
            item["json"]["texts"] = "@en"
        self.assertEqual(scenario_run(RENDERER, dressed)["runs"], scenario_run(RENDERER, items)["runs"])


DESCRIBED_TAIL = r"""
(async () => {
  const out = { runs: {} };
  for (const [lang, desc] of Object.entries(input.descriptions)) {
    const j = JSON.parse(JSON.stringify(input.data));
    if (lang === 'en') { j.lang = 'en'; j.texts = input.en; }
    const m = mount(j, { now: input.now });
    m.board.setDescriptions(desc);
    out.runs[lang] = m.root.querySelectorAll('details.about').__asArray().filter((x) => !x.classList.contains('forecast-about') && !x.classList.contains('tlevel-about'))
      .map((x) => ({ key: x.getAttribute('data-about'), title: x.querySelector('summary').textContent, text: x.querySelector('p').textContent }));
    m.board.destroy();
  }
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


class DescriptionFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pl = json.loads(DESCRIPTIONS.read_text(encoding="utf-8"))
        cls.en = json.loads(DESCRIPTIONS_EN.read_text(encoding="utf-8"))

    def test_the_same_keys_and_structure(self):
        self.assertEqual(list(self.en), list(self.pl))
        self.assertEqual(len(self.pl), 40)
        for key, item in self.pl.items():
            with self.subTest(key=key):
                self.assertEqual(sorted(self.en[key]), sorted(item))
                self.assertEqual(sorted(self.en[key]), ["text", "title"])
                self.assertTrue(all(isinstance(self.en[key][part], str) and self.en[key][part].strip() for part in ("title", "text")))
                # the same number of lines (the folded description keeps its paragraphs)
                self.assertEqual(self.en[key]["text"].count("\n"), item["text"].count("\n"))

    def test_english_has_no_polish_character_and_no_angle_bracket(self):
        for key, item in self.en.items():
            for part, value in item.items():
                with self.subTest(key=key, part=part):
                    self.assertIsNone(POLISH.search(value))
                    self.assertNotRegex(value, r"[<>]")

    def test_english_is_a_translation_not_a_copy(self):
        same = [key for key, item in self.en.items() if item["text"] == self.pl[key]["text"]]
        self.assertEqual(same, [])

    def test_protocol_tokens_of_the_polish_text_stay_in_code_spans(self):
        """A token the parsers read (`czeka:`, `Przebieg:` ...) stays Polish inside backticks in the English text."""
        for key, item in self.pl.items():
            for token in re.findall(r"`(czeka:|Przebieg:|Oddanie:)", item["text"]):
                with self.subTest(key=key, token=token):
                    self.assertIn("`" + token, self.en[key]["text"])


@SKIP
class DescriptionsFollowTheLanguageOfThePage(unittest.TestCase):
    """K2 on the real page: the folded descriptions show what the page was given, the English file in an English page (no Polish text left)."""

    def test_folded_descriptions_with_the_real_description_files(self):
        data = clone(fixture_files()["plan-in-progress"])
        pl = json.loads(DESCRIPTIONS.read_text(encoding="utf-8"))
        en = json.loads(DESCRIPTIONS_EN.read_text(encoding="utf-8"))
        out = run_with(RENDERER, HEAD + DESCRIBED_TAIL, {"data": data, "now": ms(data["generatedAt"]), "en": ui_catalog("en"), "descriptions": {"pl": pl, "en": en}})
        self.assertEqual([item["key"] for item in out["runs"]["en"]], [item["key"] for item in out["runs"]["pl"]])
        for lang, source in (("pl", pl), ("en", en)):
            got = out["runs"][lang]
            with self.subTest(lang=lang):
                self.assertGreaterEqual(len({item["key"] for item in got}), 6, [item["key"] for item in got])
                self.assertEqual([(item["title"], item["text"]) for item in got], [(source[item["key"]]["title"], source[item["key"]]["text"]) for item in got])
        shown = " ".join(item["title"] + " " + re.sub(r"`[^`]*`", "", item["text"]) for item in out["runs"]["en"])
        self.assertIsNone(POLISH.search(shown))


if __name__ == "__main__":
    unittest.main()
