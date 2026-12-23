"""G6 contract: `skillsync knowledge init` skeleton and the doctor warning for a missing lessons index."""
import json
import subprocess
import sys
import unittest

import yaml

from skillsync_workflow.dashboard import core as dashboard
from tests.test_skillsync_workflow import CLI, WorkflowFixture
import sys as _sys_tmp_paths  # noqa: E402
from pathlib import Path as _Path_tmp_paths  # noqa: E402
_sys_tmp_paths.path.insert(0, str(_Path_tmp_paths(__file__).resolve().parent))  # noqa: E402
from tmp_paths import descend  # noqa: E402

FILES = ("docs/domain/index.yaml", "docs/lessons/index.yaml", "docs/README.md")
ARCHIVED = ("docs/archive/old.md", "docs/archive/domain/old.md", "docs/archive/lessons/old.md")


class KnowledgeInit(WorkflowFixture):
    def run_init(self, *args, code=0):
        result = subprocess.run([sys.executable, str(CLI), "knowledge", "init", str(self.root), *args, "--json"],
                                capture_output=True, text=True, timeout=20, cwd=self.root)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return json.loads(result.stdout)

    def test_creates_three_missing_files_with_valid_yaml(self):
        report = self.run_init()
        self.assertIn("created", report)
        self.assertIn("existing", report)
        self.assertEqual(len(report["created"]), 3, report)
        self.assertEqual(report["existing"], [])
        for name in FILES:
            self.assertTrue((self.root / name).is_file(), name)
        self.assertEqual(yaml.safe_load((descend(self.root, FILES[0])).read_text(encoding="utf-8")),
                         {"version": 1, "entries": []})
        self.assertEqual(yaml.safe_load((descend(self.root, FILES[1])).read_text(encoding="utf-8")),
                         {"version": 1, "lessons": []})
        self.assertTrue((descend(self.root, FILES[2])).read_text(encoding="utf-8").strip())

    def machine_language(self, language):
        data = yaml.safe_load(self.machine_config.read_text(encoding="utf-8"))
        data["language"] = language
        self.machine_config.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    def readme_of(self, manifest_language, machine_language):
        """The README of a fresh skeleton; the manifest language decides, the machine one is set to the opposite."""
        if manifest_language is not None:
            self.manifest["language"] = manifest_language
            self.save()
        self.machine_language(machine_language)
        self.run_init()
        return descend(self.root, FILES[2]).read_text(encoding="utf-8")

    def assert_polish_readme(self, text):
        self.assertTrue(text.startswith("# Dokumentacja projektu\n"), text)
        self.assertIn("## Wiedza projektu", text)
        self.assertIn("_(brak innych plików; dopisz je tutaj, gdy powstaną)_", text)
        self.assertNotIn("Project documentation", text)
        self.assertIn("- `archive/<rodzaj>/` (np. `archive/domain/`, `archive/lessons/`)", text)
        self.assertIn("nie ma wpisu w indeksie", text)

    def test_readme_is_polish_for_a_manifest_without_language(self):
        self.assert_polish_readme(self.readme_of(None, "en"))

    def test_readme_is_polish_for_manifest_language_pl(self):
        self.assert_polish_readme(self.readme_of("pl", "en"))

    def test_readme_is_english_for_manifest_language_en(self):
        text = self.readme_of("en", "pl")
        self.assertTrue(text.startswith("# Project documentation\n"), text)
        self.assertIn("## Project knowledge", text)
        self.assertIn("_(no other files; add them here when they appear)_", text)
        self.assertNotIn("Dokumentacja projektu", text)
        self.assertIn("- `archive/<kind>/` (e.g. `archive/domain/`, `archive/lessons/`)", text)
        self.assertIn("has no index entry", text)

    def test_second_run_overwrites_nothing(self):
        self.run_init()
        readme = self.root / "docs/README.md"
        readme.write_bytes("# Moje README\nzmienione ręcznie ąę\n".encode("utf-8"))
        before = {name: (self.root / name).read_bytes() for name in FILES}
        report = self.run_init()
        self.assertEqual(report["created"], [])
        self.assertEqual(len(report["existing"]), 3, report)
        self.assertTrue(any(str(item).endswith("docs/README.md") for item in report["existing"]), report)
        self.assertEqual({name: (self.root / name).read_bytes() for name in FILES}, before)

    def test_dry_run_creates_nothing(self):
        report = self.run_init("--dry-run")
        self.assertIn("created", report)
        self.assertFalse((self.root / "docs").exists())

    def test_respects_parent_domain_setting(self):
        self.manifest["workflow"]["knowledge"] = {"domain": "../docs/domain"}
        self.save()
        report = self.run_init()
        self.assertEqual(len(report["created"]), 3, report)
        self.assertEqual(yaml.safe_load((self.base / "docs/domain/index.yaml").read_text(encoding="utf-8")),
                         {"version": 1, "entries": []})
        self.assertTrue((self.base / "docs/lessons/index.yaml").is_file())
        self.assertTrue((self.base / "docs/README.md").is_file())
        self.assertFalse((self.root / "docs/domain/index.yaml").exists())
        self.assertFalse((self.root / "docs/lessons/index.yaml").exists())

    def test_doctor_warns_about_missing_lessons_index_until_init(self):
        self.manifest["skills"] = ["feature"]
        self.save()

        def findings():
            result = self.cli("doctor")
            self.assertNotIn("Traceback", result.stderr)
            return [f for f in json.loads(result.stdout)["findings"] if "Missing lessons index" in f["reason"]]

        found = findings()  # exit code ignored: unlinked fixture has unrelated errors
        self.assertEqual([f["level"] for f in found], ["warning"])
        self.run_init()
        self.assertEqual(findings(), [])


class KnowledgeEscapeAndRoute(WorkflowFixture):
    def listing(self):
        return sorted(str(p.relative_to(self.base)) for p in self.base.rglob("*"))

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, timeout=20, cwd=self.root)

    def test_escaping_paths_fail_without_creating_files(self):
        # Project two levels below the fixture's own temp dir: `../../x` resolves to `self.base / "x"`, so the
        # test checks only a directory it created (never the shared parent of the temp dir).
        self.root = self.base / "nest" / "project"
        self.root.mkdir(parents=True)
        escape = self.base / "x"
        for key, value in (("domain", "../../x/docs/domain"), ("lessons", "../../x/docs/lessons")):
            with self.subTest(key=key):
                self.manifest["workflow"]["knowledge"] = {key: value}
                self.save()
                before = self.listing()
                result = self.run_cli("knowledge", "init", str(self.root), "--json")
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertNotIn("Traceback", result.stderr)
                report = json.loads(result.stdout)
                self.assertEqual(report["status"], "BLOCKED")
                label = "Domain knowledge" if key == "domain" else "Lessons"
                self.assertIn(f"{label} path escapes the project parent", report["reason"])
                self.assertEqual(self.listing(), before)
                self.assertFalse(escape.exists())

    def test_route_reads_lessons_from_configured_location(self):
        self.manifest["workflow"]["knowledge"] = {"lessons": "../docs/lessons"}
        self.save()
        shared_lessons = self.base / "docs/lessons"  # self.root is base/project, so this is the old root/../docs/lessons
        shared_lessons.mkdir(parents=True, exist_ok=True)
        (shared_lessons / "index.yaml").write_text(yaml.safe_dump({"version": 1, "lessons": [
            {"path": "one.md", "title": "Lekcja jeden", "tags": ["topic-x"]}]}), encoding="utf-8", newline="")
        (shared_lessons / "one.md").write_text("tresc\n", encoding="utf-8", newline="")
        result = self.run_cli("route", str(self.root), "--topic", "topic-x", "--json")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        lessons = json.loads(result.stdout)["lessons"]
        self.assertEqual([item["title"] for item in lessons], ["Lekcja jeden"])
        self.assertTrue(lessons[0]["path"].endswith("docs/lessons/one.md"))
        self.assertEqual(self.root.parent / "docs/lessons/one.md", self.base / "docs/lessons/one.md")


class KnowledgeArchive(WorkflowFixture):
    """`docs/archive/` is history: neither `route` nor the status page offers it. Control: the `docs/domain` record is offered."""

    def setUp(self):
        super().setUp()
        for name in ("docs/domain/state.md", "docs/lessons/pitfall.md", *ARCHIVED):
            path = descend(self.root, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Title\n\ntext\n", encoding="utf-8", newline="")
        for name, key, record in (("docs/domain/index.yaml", "entries", "state.md"),
                                  ("docs/lessons/index.yaml", "lessons", "pitfall.md")):
            descend(self.root, name).write_text(yaml.safe_dump({"version": 1, key: [
                {"path": record, "title": record, "tags": ["topic-x"], "paths": ["docs/*"]}]}), encoding="utf-8", newline="")

    def test_route_does_not_return_archived_files(self):
        files = [argument for name in ARCHIVED for argument in ("--files", name)]
        result = subprocess.run([sys.executable, str(CLI), "route", str(self.root), "--topic", "topic-x", "--topic", "domain",
                                 *files, "--json"], capture_output=True, text=True, timeout=20, cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        report = json.loads(result.stdout)
        offered = [item["path"] for key in ("domain", "lessons", "lessons_omitted") for item in report[key]]
        self.assertTrue(any(path.endswith("docs/domain/state.md") for path in offered), offered)
        self.assertTrue(any(path.endswith("docs/lessons/pitfall.md") for path in offered), offered)
        self.assertEqual([path for path in offered if "docs/archive/" in path], [])

    def test_status_page_neither_lists_nor_serves_archived_files(self):
        status = dashboard.build_status(self.root, manifest=self.manifest, prototype_port=1, acceptance=lambda slug: None,
                                        writing=lambda slug: None, ahead=lambda *args: {})
        listed = [item["path"] for group in status["docs"] for item in group["items"]]
        self.assertIn("docs/domain/state.md", listed)
        self.assertEqual([path for path in listed if path.startswith("docs/archive/")], [])
        self.assertIsNotNone(dashboard.resolve_doc(self.root, "docs/domain/state.md"))
        for name in ARCHIVED:
            with self.subTest(name=name):
                self.assertIsNone(dashboard.resolve_doc(self.root, name))


if __name__ == "__main__":
    unittest.main()
