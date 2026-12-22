"""Import budget of the CLI (LAZY-2100): a command imports only what it needs.

The module set is deterministic (a wall-time ceiling is not): each case runs the wrapper in a subprocess with
`sys.modules` read at exit and checks that the heavy modules were NOT loaded. The command table of
`skillsync_workflow.COMMAND_MODULES` is compared with what the modules really register, because a command missing from it
would silently load the whole tree. The error text of the lean tree equals the one of the full tree.
"""
import argparse
import ast
import importlib
import json
import os
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))

import skillsync_workflow  # noqa: E402
from package_sources import module_name, package_files  # noqa: E402

HEAVY = ("skillsync_workflow.prototype_server", "skillsync_workflow.dashboard.core", "skillsync_workflow.dashboard.tests",
         "skillsync_workflow.testing.test_run", "skillsync_workflow.testing.test_events", "skillsync_workflow.quality",
         "skillsync_workflow.prototype", "skillsync_workflow.runs", "http.server", "http.client")

PROBE = r'''
import json, sys
sys.argv = ["skillsync"] + json.loads(sys.argv[1])
sys.path.insert(0, %r)
import runpy
try:
    runpy.run_path(%r, run_name="__main__")
except SystemExit:
    pass
print("MODULES=" + json.dumps(sorted(sys.modules)))
''' % (str(ROOT), str(ROOT / "skillsync"))


def clean_env():
    env = {key: value for key, value in os.environ.items()
           if key != "PYTHONSTARTUP" and not key.startswith("SKILLSYNC_") and key != "PYTHONPATH"}
    env["PYTHONPATH"] = str(ROOT)
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def loaded_modules(argv):
    result = subprocess.run([sys.executable, "-c", PROBE, json.dumps(argv)], capture_output=True, text=True, encoding="utf-8", cwd=str(ROOT), timeout=120, env=clean_env())
    lines = [line for line in result.stdout.splitlines() if line.startswith("MODULES=")]
    if not lines:
        raise AssertionError(f"no module list for {argv}: {result.stderr[-500:]}")
    return set(json.loads(lines[-1][len("MODULES="):]))


class ImportBudgetTests(unittest.TestCase):
    def assert_not_loaded(self, argv, forbidden=HEAVY):
        loaded = loaded_modules(argv)
        self.assertEqual([name for name in forbidden if name in loaded], [], f"`skillsync {' '.join(argv)}` imported heavy modules")

    def test_version_imports_no_heavy_module(self):
        self.assert_not_loaded(["--version"])

    def test_own_commands_import_no_heavy_module(self):
        for argv in (["link", "--help"], ["skills", "list", "--help"], ["list", "--help"]):
            with self.subTest(argv=argv):
                self.assert_not_loaded(argv)

    def test_workflow_command_imports_only_its_module(self):
        loaded = loaded_modules(["agent-run", "--help"])
        for name in HEAVY:
            self.assertNotIn(name, loaded)
        self.assertNotIn("skillsync_workflow.security.leakguard", loaded)
        self.assertNotIn("skillsync_workflow.feedback", loaded)

    def test_validate_does_not_import_the_prototype_engine_or_http(self):
        self.assert_not_loaded(["route", "--help"], ("skillsync_workflow.prototype_server", "skillsync_workflow.prototype",
                                                      "skillsync_workflow.dashboard.core", "skillsync_workflow.testing.test_run", "http.server", "http.client"))
        self.assert_not_loaded(["test-run", "--help"], ("skillsync_workflow.prototype_server", "skillsync_workflow.dashboard.core",
                                                         "skillsync_workflow.prototype", "http.server"))

    def test_full_tree_still_registers_everything(self):
        loaded = loaded_modules(["--help"])
        for name, _commands in skillsync_workflow.COMMAND_MODULES:
            self.assertIn(f"skillsync_workflow.{name}", loaded)

    def test_setup_and_completion_get_the_full_tree(self):
        for argv in (["setup", "--help"], ["completion", "bash"]):
            with self.subTest(argv=argv):
                self.assertIn("skillsync_workflow.completion", loaded_modules(argv))

    def test_command_table_matches_the_registered_commands(self):
        for name, commands in skillsync_workflow.COMMAND_MODULES:
            parser = argparse.ArgumentParser()
            subparsers = parser.add_subparsers(dest="c")
            importlib.import_module(f"skillsync_workflow.{name}").register(subparsers)
            self.assertEqual(list(subparsers.choices), list(commands), name)

    def test_lazy_constants_equal_the_server_values(self):
        from skillsync_workflow import prototype, prototype_server
        self.assertEqual(prototype.MAX_COMMENTS_READ, 4 * prototype_server.MAX_FILE_BYTES)
        self.assertIn(prototype_server.WRITING_MARKER, prototype.GITIGNORE_LINES)
        self.assertEqual(prototype.WITHDRAW_REASON_MAX, prototype_server.MAX_QUESTION_WITHDRAW_REASON)

    def test_lazy_module_forwards_reads_and_writes(self):
        from unittest import mock
        from skillsync_workflow import prototype, prototype_server
        before = prototype_server.MAX_FILE_BYTES
        self.assertEqual(before, 20 * 1024 * 1024)
        with mock.patch.object(prototype.server, "MAX_FILE_BYTES", 7):
            self.assertEqual(prototype_server.MAX_FILE_BYTES, 7)
            self.assertEqual(prototype.server.MAX_FILE_BYTES, 7)
        self.assertEqual(prototype_server.MAX_FILE_BYTES, before)

    def test_error_text_of_the_lean_tree_equals_the_full_tree(self):
        def run(argv):
            return subprocess.run([sys.executable, str(ROOT / "skillsync"), *argv], capture_output=True, text=True, encoding="utf-8",
                                  cwd=str(ROOT), timeout=120, env=clean_env())

        def normal(text):
            return re.sub(r"^usage: \S+", "usage: skillsync", text, flags=re.M)
        for argv in (["link", "--bogus"], ["status", "--bogus"], ["leakcheck", "--bogus"]):
            with self.subTest(argv=argv):
                lean = run(argv)
                self.assertEqual(lean.returncode, 2)
                # an invalid command builds the full tree; its root usage line is the reference
                full = run(["nosuch-command"])
                lean_usage = normal(lean.stderr).split("skillsync: error", 1)[0]
                full_usage = normal(full.stderr).split("skillsync: error", 1)[0]
                self.assertEqual(lean_usage, full_usage)
                self.assertIn("unrecognized arguments: --bogus", lean.stderr)

    def test_every_module_with_register_is_in_the_table(self):
        known = {name for name, _commands in skillsync_workflow.COMMAND_MODULES}
        found = set()
        for path in package_files():
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in tree.body:
                if isinstance(node, ast.FunctionDef) and node.name == "register" and node.args.args and node.args.args[0].arg == "subparsers":
                    found.add(module_name(path))
        called_by_a_parent = set()   # modules whose register() is called by another module, not by the command table
        self.assertEqual(sorted(found - known - called_by_a_parent), [])
        self.assertEqual(sorted(known - found), [])



HEADER_PROBE = r'''
import json, sys
sys.path.insert(0, %r)
if sys.argv[1] == "cockpit":
    import skillsync_workflow.dashboard.core  # noqa: F401
from skillsync_workflow.plan_text import parse_header
docs = json.loads(sys.argv[2])
print("HEADERS=" + json.dumps({"parsed": [parse_header(text) for text in docs],
                               "cockpit": sorted(name for name in sys.modules if name.startswith("skillsync_workflow.dashboard"))}))
''' % str(ROOT)

HEADER_DOCS = (
    "# Plan\n\nRun: `2026-12-22-a` (note)\nDate: 2026-12-22\nPrototype: p.html\nHandoff: h.md\n\n## Progress\n",
    "# Plan\n\nPrzebieg: 2026-12-22-b\nData: 2026-12-22\n\n## Progress\n",
    "# Plan\n\nRun: A\nPrzebieg: B\n\n## Progress\n",
)


def parsed_headers(mode):
    result = subprocess.run([sys.executable, "-c", HEADER_PROBE, mode, json.dumps(HEADER_DOCS)], capture_output=True, text=True,
                            encoding="utf-8", cwd=str(ROOT), timeout=120, env=clean_env())
    lines = [line for line in result.stdout.splitlines() if line.startswith("HEADERS=")]
    if not lines:
        raise AssertionError(f"no header result ({mode}): {result.stderr[-500:]}")
    return json.loads(lines[-1][len("HEADERS="):])


class PlanHeaderWithoutCockpitTests(unittest.TestCase):
    """M3 review: `plan_text.parse_header` reads `Run:`/`Date:` as `Przebieg:`/`Data:` without importing the Cockpit, because the aliases
    stand next to the definition of `HEADER_ALIASES` and no module adds to them at import time."""

    def test_a_fresh_process_parses_like_one_with_the_cockpit_loaded(self):
        lean, cockpit = parsed_headers("lean"), parsed_headers("cockpit")
        self.assertEqual(lean["cockpit"], [], "plan_text alone loaded the Cockpit package")
        self.assertIn("skillsync_workflow.dashboard.core", cockpit["cockpit"])
        self.assertEqual(lean["parsed"], cockpit["parsed"])

    def test_english_header_keys_are_stored_under_the_polish_names(self):
        (_title, fields), _, _ = parsed_headers("lean")["parsed"]
        self.assertTrue(fields["przebieg"].startswith("`2026-12-22-a`"), fields)
        self.assertEqual(fields["data"], "2026-12-22")
        self.assertEqual([key for key in ("run", "date", "prototype", "handoff") if key in fields], [], fields)

    def test_the_first_run_line_wins_over_a_later_przebieg(self):
        _, _, (_title, fields) = parsed_headers("lean")["parsed"]
        self.assertEqual(fields["przebieg"], "A")


if __name__ == "__main__":
    unittest.main()
