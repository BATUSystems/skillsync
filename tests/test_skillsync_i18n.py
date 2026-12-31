"""I18N-1: katalog tekstów interfejsu (`pl.json`/`en.json`), liczba mnoga i klucz manifestu `language`."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import tmp_paths  # noqa: E402
from skillsync_workflow import i18n  # noqa: E402
import layers_helpers  # noqa: E402,F401  (importing it gives the whole test process a default SKILLSYNC_CONFIG inside a temporary directory, P2)

ROOT = Path(__file__).resolve().parent.parent
CATALOG_DIR = ROOT / "skillsync_workflow" / "data" / "i18n"
POLISH = re.compile("[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]")
PARAM = re.compile(r"\{(\w+)\}")


def _load(lang):
    """The main file plus the fragments `<lang>.<namespace>.json`, as the loader merges them."""
    merged = json.loads((CATALOG_DIR / f"{lang}.json").read_text(encoding="utf-8"))
    for path in sorted(CATALOG_DIR.glob(f"{lang}.*.json")):
        merged.update(json.loads(path.read_text(encoding="utf-8")))
    return merged


def _texts(value):
    """Wszystkie napisy wartości katalogu (napis albo obiekt form liczby mnogiej)."""
    return list(value.values()) if isinstance(value, dict) else [value]


class ResolveLanguage(unittest.TestCase):
    def test_missing_key_is_polish_without_warning(self):
        self.assertEqual(i18n.resolve_language({}), ("pl", None))
        self.assertEqual(i18n.resolve_language({"language": None}), ("pl", None))
        self.assertEqual(i18n.resolve_language(None), ("pl", None))

    def test_supported_values(self):
        self.assertEqual(i18n.resolve_language({"language": "pl"}), ("pl", None))
        self.assertEqual(i18n.resolve_language({"language": "en"}), ("en", None))

    def test_unknown_or_malformed_value_warns_and_falls_back_to_polish(self):
        for value in ("de", "EN", "", " en", 1, True, ["en"], {"x": 1}):
            lang, warning = i18n.resolve_language({"language": value})
            self.assertEqual(lang, "pl", value)
            self.assertIsInstance(warning, str, value)
            self.assertIn("language", warning)

    def test_warning_does_not_echo_untrusted_value_unbounded(self):
        lang, warning = i18n.resolve_language({"language": "x" * 500 + "\n\x1b[31m"})
        self.assertEqual(lang, "pl")
        self.assertLess(len(warning), 200)
        self.assertNotIn("\x1b", warning)
        self.assertNotIn("\n", warning)


class Plurals(unittest.TestCase):
    def test_polish_categories(self):
        expected = {0: "many", 1: "one", 2: "few", 3: "few", 4: "few", 5: "many", 11: "many", 12: "many", 13: "many",
                    14: "many", 21: "many", 22: "few", 24: "few", 25: "many", 100: "many", 101: "many", 102: "few",
                    112: "many", 1000: "many"}
        for n, category in expected.items():
            self.assertEqual(i18n.plural_category("pl", n), category, n)

    def test_english_categories(self):
        for n, category in {0: "other", 1: "one", 2: "other", 5: "other", 21: "other", 101: "other"}.items():
            self.assertEqual(i18n.plural_category("en", n), category, n)

    def test_non_integers_and_negative_are_other(self):
        for lang in ("pl", "en"):
            for n in (1.5, -1, None, "3", True):
                self.assertEqual(i18n.plural_category(lang, n), "other", (lang, n))

    def test_plural_text_falls_back_to_other_then_many(self):
        forms = {"one": "{n} plik", "few": "{n} pliki", "other": "{n} plików"}
        self.assertEqual(i18n.pick_plural("pl", forms, 3), "{n} pliki")
        self.assertEqual(i18n.pick_plural("pl", forms, 5), "{n} plików")  # brak `many`: `other`
        self.assertEqual(i18n.pick_plural("en", {"one": "{n} file", "other": "{n} files"}, 1), "{n} file")


class Catalogs(unittest.TestCase):
    def test_same_keys_in_both_languages(self):
        pl, en = _load("pl"), _load("en")
        self.assertEqual(sorted(pl), sorted(en), "pl.json i en.json mają różne klucze")

    def test_same_parameters_in_both_languages(self):
        pl, en = _load("pl"), _load("en")
        for key in pl:
            self.assertEqual(self._params(pl[key]), self._params(en[key]), key)

    def test_plural_entries_have_the_forms_the_language_needs(self):
        for lang, needed in (("pl", {"one", "few", "many"}), ("en", {"one", "other"})):
            for key, value in _load(lang).items():
                if isinstance(value, dict):
                    self.assertTrue(needed <= set(value), (lang, key, set(value)))
                    self.assertTrue(set(value) <= {"one", "few", "many", "other"}, (lang, key))

    def test_english_catalog_has_no_polish_characters(self):
        for key, value in _load("en").items():
            for text in _texts(value):
                self.assertIsNone(POLISH.search(text), (key, text))

    def test_values_are_strings_or_plural_objects_of_strings(self):
        for lang in ("pl", "en"):
            for key, value in _load(lang).items():
                self.assertRegex(key, r"^[a-z][a-z0-9]*(\.[a-z0-9][a-zA-Z0-9]*)+$", key)
                for text in _texts(value):
                    self.assertIsInstance(text, str, (lang, key))

    def test_no_markup_in_catalog_values(self):
        for lang in ("pl", "en"):
            for key, value in _load(lang).items():
                for text in _texts(value):
                    self.assertNotRegex(text, r"[<>]", (lang, key))

    @staticmethod
    def _params(value):
        """Parametry wszystkich form wartości (pl ma trzy formy liczby mnogiej, en dwie: porównujemy zbiór parametrów klucza)."""
        return sorted({name for text in _texts(value) for name in PARAM.findall(text)})


class Fragments(unittest.TestCase):
    """`<lang>.<namespace>.json` fragments: separate files per package, merged by the loader (no merge conflicts in the main file)."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self._old = i18n.CATALOG_DIR
        i18n.CATALOG_DIR = self.dir
        i18n._load.cache_clear()
        self.addCleanup(self._restore)

    def _restore(self):
        i18n.CATALOG_DIR = self._old
        i18n._load.cache_clear()

    def _write(self, name, data):
        tmp_paths.child(self.dir, name).write_text(json.dumps(data), encoding="utf-8")

    def test_fragment_is_merged_and_selected_by_prefix(self):
        self._write("pl.json", {"ui.a": "A"})
        self._write("pl.proto.json", {"proto.b": "B", "proto.c": {"one": "{n} x", "few": "{n} y", "many": "{n} z"}})
        self.assertEqual(i18n.catalog("pl")["proto.b"], "B")
        self.assertEqual(sorted(i18n.catalog_for_prefix("pl", "proto.")), ["proto.b", "proto.c"])
        self.assertEqual(i18n.catalog_for_prefix("pl", "ui."), {"ui.a": "A"})
        self.assertEqual(i18n.t("pl", "proto.c", n=3), "3 y")

    def test_key_outside_the_namespace_or_duplicate_is_an_error(self):
        self._write("pl.json", {"ui.a": "A"})
        self._write("pl.proto.json", {"ui.b": "B"})
        with self.assertRaisesRegex(ValueError, "outside the namespace"):
            i18n.catalog("pl")
        i18n._load.cache_clear()
        self._write("pl.proto.json", {"proto.b": "B"})
        self._write("pl.json", {"ui.a": "A", "proto.b": "dup"})
        with self.assertRaisesRegex(ValueError, "duplicate key"):
            i18n.catalog("pl")

    def test_fragments_of_other_languages_are_not_mixed_in(self):
        self._write("pl.json", {"ui.a": "A"})
        self._write("en.json", {"ui.a": "A"})
        self._write("en.proto.json", {"proto.b": "B"})
        self.assertNotIn("proto.b", i18n.catalog("pl"))
        self.assertIn("proto.b", i18n.catalog("en"))


class Formatting(unittest.TestCase):
    def test_t_substitutes_parameters_and_leaves_unknown_braces_alone(self):
        self.assertEqual(i18n.fmt("{a} i {b}", a="x", b=2), "x i 2")
        self.assertEqual(i18n.fmt("{a} {zz}", a="x"), "x {zz}")
        self.assertEqual(i18n.fmt("bez parametrów"), "bez parametrów")

    def test_values_are_not_reinterpreted(self):
        self.assertEqual(i18n.fmt("{a} {b}", a="{b}", b="X"), "{b} X")

    def test_unknown_key_returns_key_not_exception(self):
        self.assertEqual(i18n.t("en", "no.such.key"), "no.such.key")

    def test_unsupported_language_uses_polish(self):
        self.assertEqual(i18n.catalog("de"), i18n.catalog("pl"))

    def test_catalog_is_the_whole_language_catalog(self):
        self.assertEqual(i18n.catalog("en"), _load("en"))
        self.assertEqual(i18n.catalog("pl"), _load("pl"))

    def test_catalog_for_client_is_the_ui_subset(self):
        for lang in ("pl", "en"):
            expected = {key: value for key, value in _load(lang).items() if key.startswith("ui.")}
            self.assertEqual(i18n.catalog_for_client(lang), expected)
        self.assertEqual(i18n.catalog_for_client("de"), i18n.catalog_for_client("pl"))



# --- CORE-2400-LANG F1: the language of the texts a human sees (flag > machine key > manifest > default) -------------------------

SECRET = "zzz-secret-not-to-echo"
LONG = "x" * 60 + SECRET   # K3: the echo of a value is bounded by `_safe`; what lies beyond the bound must not appear


class MachineConfigCase(unittest.TestCase):
    """A machine config file in a temporary directory; `config(text)` writes it and returns its path."""

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="skillsync-lang-")
        self.addCleanup(self.temp.cleanup)
        self.dir = Path(self.temp.name)

    def config(self, text, name="config.yaml"):
        path = tmp_paths.child(self.dir, name)
        path.write_text(text, encoding="utf-8")
        return path

    def lang(self, manifest=None, config=None, **kwargs):
        return i18n.effective_language(manifest, config_path=config or self.dir / "absent.yaml", **kwargs)


class EffectiveLanguageMatrix(MachineConfigCase):
    def test_in_a_project_the_default_is_polish(self):
        self.assertEqual(self.lang({}), ("pl", "default", []))
        self.assertEqual(self.lang(None), ("pl", "default", []))

    def test_manifest_beats_the_default(self):
        self.assertEqual(self.lang({"language": "en"}), ("en", "manifest", []))
        self.assertEqual(self.lang({"language": "pl"}), ("pl", "manifest", []))

    def test_machine_key_beats_the_manifest_in_both_directions(self):
        self.assertEqual(self.lang({"language": "pl"}, self.config("language: en\n")), ("en", "machine", []))
        self.assertEqual(self.lang({"language": "en"}, self.config("language: pl\n")), ("pl", "machine", []))
        self.assertEqual(self.lang({}, self.config("language: en\n")), ("en", "machine", []))

    def test_flag_beats_everything(self):
        config = self.config("language: en\n")
        self.assertEqual(self.lang({"language": "en"}, config, flag="pl"), ("pl", "flag", []))
        self.assertEqual(self.lang({"language": "pl"}, config, flag="en"), ("en", "flag", []))
        self.assertEqual(self.lang({}, config, flag="en", with_project=False), ("en", "flag", []))
        self.assertEqual(self.lang({}, config, flag="pl", with_project=False), ("pl", "flag", []))

    def test_outside_a_project_flag_then_machine_key_then_english(self):
        self.assertEqual(self.lang(None, with_project=False), ("en", "default", []))
        self.assertEqual(self.lang(None, self.config("language: pl\n"), with_project=False), ("pl", "machine", []))
        self.assertEqual(self.lang(None, self.config("language: en\n"), with_project=False), ("en", "machine", []))

    def test_outside_a_project_the_manifest_is_not_consulted(self):
        self.assertEqual(self.lang({"language": "pl"}, with_project=False), ("en", "default", []))

    def test_a_bad_flag_is_refused_for_the_caller_to_map_to_exit_2(self):
        for value in ("de", "EN", "", 1, ["en"]):
            with self.assertRaises(ValueError, msg=repr(value)):
                self.lang({}, flag=value)
            with self.assertRaises(ValueError, msg=repr(value)):
                i18n.parse_language_flag(value)
        self.assertEqual(i18n.parse_language_flag("pl"), "pl")
        self.assertEqual(i18n.parse_language_flag("en"), "en")

    def test_a_flag_wins_even_when_the_machine_config_is_broken(self):
        self.assertEqual(self.lang({}, self.config("language: [\n"), flag="en")[:2], ("en", "flag"))


class MachineKeyValidation(MachineConfigCase):
    def assert_ignored_with_warning(self, config, manifest=None, expected=("pl", "default"), **kwargs):
        language, source, warnings = self.lang(manifest, config, **kwargs)
        self.assertEqual((language, source), expected)
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn(config.name, warnings[0])
        self.assertNotIn(SECRET, warnings[0])
        self.assertLess(len(warnings[0]), 400)
        self.assertNotIn("\n", warnings[0])
        return warnings[0]

    def test_wrong_values_warn_and_the_manifest_decides(self):
        for value in ("EN", "de", "''", "7", "[en]", "{a: 1}", "true", "' en'"):
            config = self.config(f"language: {value}\n")
            self.assert_ignored_with_warning(config, {"language": "en"}, ("en", "manifest"))
            self.assert_ignored_with_warning(config, {}, ("pl", "default"))
            self.assert_ignored_with_warning(config, None, ("en", "default"), with_project=False)

    def test_wrong_value_is_not_echoed_unbounded(self):
        config = self.config(f"language: {LONG * 3}\n")
        warning = self.assert_ignored_with_warning(config)
        self.assertLess(len(warning), 400)

    def test_a_bad_manifest_value_under_a_good_machine_key_still_warns_about_the_manifest_only(self):
        language, source, warnings = self.lang({"language": "de"}, self.config("language: en\n"))
        self.assertEqual((language, source), ("en", "machine"))
        self.assertTrue(all("machine config" not in item for item in warnings), warnings)

    def test_missing_file_and_missing_or_null_key_are_silent(self):
        self.assertEqual(self.lang({"language": "en"}), ("en", "manifest", []))
        self.assertEqual(self.lang({}, self.config("layers: []\n")), ("pl", "default", []))
        self.assertEqual(self.lang({}, self.config("language:\n")), ("pl", "default", []))
        self.assertEqual(self.lang({}, self.config("")), ("pl", "default", []))
        self.assertEqual(self.lang({}, self.config("# only a comment\n")), ("pl", "default", []))

    def test_not_a_mapping_not_yaml_or_not_a_file_is_a_warning_naming_the_file(self):
        for name, text in (("list.yaml", f"- {SECRET}\n- b\n"), ("scalar.yaml", f"{SECRET}\n"), ("broken.yaml", f"language: [{SECRET}\n  : :\n")):
            config = self.config(text, name)
            warning = self.assert_ignored_with_warning(config, {"language": "en"}, ("en", "manifest"))
            self.assertIn("language", warning)
        directory = self.dir / "dir.yaml"
        directory.mkdir()
        language, source, warnings = self.lang({"language": "en"}, directory)
        self.assertEqual((language, source), ("en", "manifest"))   # a directory is not a config: no file, no key
        self.assertEqual(warnings, [])

    def test_unreadable_bytes_are_a_warning_not_an_exception(self):
        config = self.dir / "binary.yaml"
        config.write_bytes(b"language: \xff\xfe\x00en\n")
        language, source, warnings = self.lang({}, config)
        self.assertEqual((language, source), ("pl", "default"))
        self.assertEqual(len(warnings), 1)
        self.assertIn("binary.yaml", warnings[0])

    def test_machine_language_returns_the_key_and_its_warnings_separately(self):
        self.assertEqual(i18n.machine_language(self.config("language: en\n")), ("en", []))
        self.assertEqual(i18n.machine_language(self.dir / "none.yaml"), (None, []))
        value, warnings = i18n.machine_language(self.config("language: de\n", "bad.yaml"))
        self.assertIsNone(value)
        self.assertEqual(len(warnings), 1)

    def test_default_path_follows_skillsync_config(self):
        config = self.config("language: en\n")
        old = os.environ.get("SKILLSYNC_CONFIG")
        os.environ["SKILLSYNC_CONFIG"] = str(config)
        try:
            self.assertEqual(i18n.effective_language({}), ("en", "machine", []))
            self.assertEqual(i18n.effective_language(None, with_project=False)[:2], ("en", "machine"))
        finally:
            if old is None:
                os.environ.pop("SKILLSYNC_CONFIG", None)
            else:
                os.environ["SKILLSYNC_CONFIG"] = old

    def test_layers_machine_config_exposes_the_key_leniently(self):
        from skillsync_workflow import layers
        self.assertIn("language", layers.CONFIG_KEYS)
        for text, expected in (("language: en\nlayers: []\n", "en"), ("language: pl\n", "pl"), ("language: de\n", None), ("layers: []\n", None)):
            self.assertEqual(layers.load_machine_config(self.config(text)).language, expected, text)


class CommandsWithoutProject(unittest.TestCase):
    """The closed list of commands that run outside any project (spec: Q13/Q14) against the registered subcommands."""

    EXPECTED = {"setup", "completion", "servers", "layers list", "resources", "language"}
    PENDING = set()   # commands of the list that may still be unregistered; none

    @staticmethod
    def registered():
        """Names of all registered commands: top level, plus `<group> <action>` for the groups that have actions."""
        from skillsync_workflow.cli import register_subcommands
        parser = argparse.ArgumentParser(prog="skillsync")
        subparsers = parser.add_subparsers(dest="command")
        register_subcommands(subparsers)
        names = set(subparsers.choices)
        for name, sub in list(subparsers.choices.items()):
            for action in sub._actions:
                if isinstance(action, argparse._SubParsersAction):
                    names.update(f"{name} {item}" for item in action.choices)
        return names

    def test_the_list_is_the_closed_list_of_the_spec(self):
        self.assertEqual(set(i18n.COMMANDS_WITHOUT_PROJECT), self.EXPECTED)
        self.assertEqual(len(i18n.COMMANDS_WITHOUT_PROJECT), len(set(i18n.COMMANDS_WITHOUT_PROJECT)))

    def test_every_listed_command_is_registered_except_the_pending_one(self):
        registered = self.registered()
        missing = {name for name in i18n.COMMANDS_WITHOUT_PROJECT if name not in registered}
        self.assertEqual(missing - self.PENDING, set(), f"listed but not registered: {sorted(missing)}")

    def test_layers_list_is_a_subcommand_not_a_top_level_command(self):
        registered = self.registered()
        self.assertIn("layers list", registered)
        self.assertNotIn("list layers", registered)
        self.assertIn("layers", registered)
        self.assertNotIn("layers", i18n.COMMANDS_WITHOUT_PROJECT)   # `layers add`, `use`, `check` need a project or write rules: only `list` is on the list

    def test_commands_that_read_a_project_are_not_on_the_list(self):
        for name in ("status", "doctor", "plan", "spec", "dashboard", "prototype", "link", "route"):
            self.assertNotIn(name, i18n.COMMANDS_WITHOUT_PROJECT)


class MachineKeyWarningsInDoctorAndStatus(unittest.TestCase):
    """K3: a bad key `language` of the machine config is a warning in `doctor` and `status`; the manifest decides; never an error."""

    @classmethod
    def fixture(cls):
        from tests.test_skillsync_workflow import WorkflowFixture

        class Fixture(WorkflowFixture):
            def runTest(self):
                pass
        return Fixture

    def setUp(self):
        from skillsync_workflow import cli, contrib
        self.addCleanup(contrib.restore, contrib.snapshot())   # `quality.doctor` is called directly: register as `cli.main` does
        cli.register_providers()
        self.fx = self.fixture()()
        self.fx.setUp()
        self.addCleanup(self.fx.doCleanups)

    def machine_warnings(self, findings, name):
        return [item for item in findings if isinstance(item, str) and name in item]

    def test_doctor_warns_with_the_file_name_and_no_value_echo(self):
        from skillsync_workflow import quality
        for value in ("de", "EN", "7", "[en]"):
            self.fx.use_layers(language=LONG if value == "de" else value)
            findings = quality.doctor(self.fx.root, self.fx.manifest, self.fx.layerset())["findings"]
            mine = [f for f in findings if self.fx.machine_config.name in json.dumps(f)]
            self.assertTrue(mine, (value, findings))
            self.assertTrue(all(f["level"] == "warning" for f in mine), mine)
            self.assertNotIn(SECRET, json.dumps(mine))

    def test_doctor_is_silent_for_a_good_key_and_for_none(self):
        from skillsync_workflow import quality
        for extra in ({}, {"language": "en"}, {"language": "pl"}):
            self.fx.use_layers(**extra)
            findings = quality.doctor(self.fx.root, self.fx.manifest, self.fx.layerset())["findings"]
            self.assertFalse([f for f in findings if self.fx.machine_config.name in json.dumps(f)], (extra, findings))

    def test_doctor_and_status_survive_a_non_mapping_or_broken_config_of_the_key_reader(self):
        from skillsync_workflow import status
        self.fx.machine_config.write_text("language: [\n", encoding="utf-8")
        report = status.project_status(self.fx.root, self.fx.manifest)
        self.assertEqual(report["status"], "PASS")
        text = json.dumps(report["findings"])
        self.assertIn(self.fx.machine_config.name, text)
        self.assertNotIn("Traceback", text)

    def test_status_warns_but_stays_pass(self):
        from skillsync_workflow import status
        self.fx.use_layers(language=LONG)
        report = status.project_status(self.fx.root, self.fx.manifest)
        self.assertEqual(report["status"], "PASS")
        text = json.dumps(report["findings"])
        self.assertIn(self.fx.machine_config.name, text)
        self.assertNotIn(SECRET, text)

    def test_status_is_silent_for_a_good_key(self):
        from skillsync_workflow import status
        self.fx.use_layers(language="en")
        report = status.project_status(self.fx.root, self.fx.manifest)
        self.assertNotIn(self.fx.machine_config.name, json.dumps(report["findings"]))


class MachineConfigIsolation(unittest.TestCase):
    """P2: the tests never read the real machine config. A real HOME with `language: en` must not change the result of the modules."""

    ROOT = Path(__file__).resolve().parent.parent

    def test_the_guard_refuses_the_real_config_only_without_skillsync_config(self):
        from unittest import mock
        base = {key: value for key, value in os.environ.items() if key not in ("SKILLSYNC_CONFIG", "SKILLSYNC_FORBID_REAL_CONFIG")}
        with mock.patch.dict(os.environ, dict(base, SKILLSYNC_FORBID_REAL_CONFIG="1"), clear=True):
            with self.assertRaises(RuntimeError) as caught:
                i18n.machine_language()
            self.assertIn("SKILLSYNC_FORBID_REAL_CONFIG", str(caught.exception))
            self.assertNotIn(str(Path.home()), str(caught.exception))
        with tempfile.TemporaryDirectory(prefix="skillsync-cfg-") as tmp:
            config = Path(tmp) / "c.yaml"
            config.write_text("language: en\n", encoding="utf-8")
            with mock.patch.dict(os.environ, dict(base, SKILLSYNC_FORBID_REAL_CONFIG="1", SKILLSYNC_CONFIG=str(config)), clear=True):
                self.assertEqual(i18n.machine_language()[0], "en")

    def test_importing_the_test_helpers_gives_the_process_a_config_outside_the_home(self):
        configured = os.environ.get("SKILLSYNC_CONFIG")
        self.assertTrue(configured, "layers_helpers must set a default SKILLSYNC_CONFIG for the test process")
        real = Path.home().resolve() / ".config" / "skillsync"
        self.assertNotIn(real, Path(configured).resolve().parents)

    def test_a_home_with_language_en_does_not_change_the_effective_language_of_a_test_process(self):
        with tempfile.TemporaryDirectory(prefix="skillsync-home-") as base:
            home = Path(base) / "home"
            (home / ".config" / "skillsync").mkdir(parents=True)
            (home / ".config" / "skillsync" / "config.yaml").write_text("language: en\n", encoding="utf-8")
            env = {key: value for key, value in os.environ.items() if key != "SKILLSYNC_CONFIG"}
            env.update({"HOME": str(home), "USERPROFILE": str(home), "PYTHONPATH": os.pathsep.join([str(self.ROOT), str(self.ROOT / "tests")])})
            code = ("import layers_helpers\nfrom skillsync_workflow import i18n\n"
                    "language, source, warnings = i18n.effective_language({})\n"
                    "raise SystemExit(0 if (language, source, warnings) == ('pl', 'default', []) else 7)")
            result = subprocess.run([sys.executable, "-c", code], env=env, cwd=base, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_modules_of_f1_pass_with_a_real_home_holding_language_en(self):
        """P2: a bounded run (the doctor, the language catalogs, layer config) with `HOME` holding `language: en` and no SKILLSYNC_CONFIG
        gives rc 0; the full run is the runner's job (same variable set up)."""
        with tempfile.TemporaryDirectory(prefix="skillsync-home-") as base:
            home = Path(base) / "home"
            (home / ".config" / "skillsync").mkdir(parents=True)
            (home / ".config" / "skillsync" / "config.yaml").write_text("language: en\n", encoding="utf-8")
            env = {key: value for key, value in os.environ.items() if key != "SKILLSYNC_CONFIG"}
            env.update({"HOME": str(home), "USERPROFILE": str(home), "PYTHONPATH": os.pathsep.join([str(self.ROOT), str(self.ROOT / "tests")])})
            env.setdefault("SKILLSYNC_TEST_LIBRARY", str(self.ROOT / "library"))
            result = subprocess.run([sys.executable, "-m", "unittest", "tests.test_skillsync_claude_manifest", "tests.test_skillsync_dashboard_i18n"],
                                    env=env, cwd=self.ROOT, capture_output=True, text=True, timeout=300)
            self.assertEqual(result.returncode, 0, result.stderr[-3000:])

    def test_the_isolation_does_not_hide_the_key_from_a_test_that_sets_the_config_itself(self):
        with tempfile.TemporaryDirectory(prefix="skillsync-cfg-") as base:
            config = Path(base) / "c.yaml"
            config.write_text("language: en\n", encoding="utf-8")
            env = dict(os.environ, SKILLSYNC_CONFIG=str(config), PYTHONPATH=os.pathsep.join([str(self.ROOT), str(self.ROOT / "tests")]))
            code = ("import layers_helpers\nfrom skillsync_workflow import i18n\n"
                    "raise SystemExit(0 if i18n.effective_language({})[:2] == ('en', 'machine') else 7)")
            result = subprocess.run([sys.executable, "-c", code], env=env, cwd=base, capture_output=True, text=True, timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == "__main__":
    unittest.main()
