"""`scripts/ci_run_modules.py`: modules by name load like `unittest discover` (a module-level SkipTest is a skipped test, an import error a failed one)."""
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RUNNER = ROOT / 'scripts' / 'ci_run_modules.py'
MODULES = {
    'test_skillsync_ok.py': 'import unittest\n\n\nclass T(unittest.TestCase):\n    def test_one(self):\n        pass\n\n    def test_skipped(self):\n        self.skipTest("a reason")\n',
    'test_skillsync_modskip.py': "import sys\nimport unittest\nraise unittest.SkipTest('module-level reason')\n",
    'test_skillsync_noimport.py': 'import module_that_does_not_exist_anywhere\n',
    'test_skillsync_boom.py': "raise RuntimeError('raised while importing')\n",
    'test_skillsync_syntax.py': 'def broken(:\n',
}
RESULT_LINE = re.compile(r'^(?P<id>.+?) \.\.\. (?P<outcome>ok|ERROR|FAIL|skipped .*)$')


def result_lines(output):
    """The per-test result lines and the summary of a `-v` log, without timing and tracebacks."""
    found = []
    for line in output.splitlines():
        match = RESULT_LINE.match(line)
        if match:
            found.append((match['id'], match['outcome']))
        elif re.match(r'^(Ran \d+ tests?|OK|FAILED)', line):
            found.append((re.sub(r' in [\d.]+s', '', line), ''))
    return sorted(found)


class RunnerTests(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix='skillsync-runmods-')   # the runner puts the parent of --tests-dir on sys.path: never the shared temp directory
        self.addCleanup(__import__('shutil').rmtree, self.root, ignore_errors=True)
        self.directory = os.path.join(self.root, 'tests')
        os.mkdir(self.directory)
        for name, text in MODULES.items():
            with open(os.path.join(self.directory, name), 'w', encoding='utf-8') as handle:
                handle.write(text)

    def run_command(self, *command):
        env = dict(os.environ, PYTHONPATH=self.directory)
        done = subprocess.run([sys.executable, *command], capture_output=True, text=True, timeout=120, env=env, cwd=self.directory)
        return done.returncode, done.stdout + done.stderr

    def names(self, *selected):
        return [name[:-3] for name in sorted(MODULES) if not selected or name[:-3] in selected]

    def test_a_module_level_skip_is_one_skipped_test_not_a_crash(self):
        code, output = self.run_command(str(RUNNER), '--tests-dir', self.directory, 'test_skillsync_ok', 'test_skillsync_modskip')
        self.assertEqual(code, 0, output)
        self.assertIn('unittest.loader.ModuleSkipped.test_skillsync_modskip', output)
        self.assertIn("skipped 'module-level reason'", output)
        self.assertRegex(output, r'OK \(skipped=2\)')

    def test_an_import_error_is_a_failed_test_and_the_exit_code_is_one(self):
        code, output = self.run_command(str(RUNNER), '--tests-dir', self.directory, 'test_skillsync_ok', 'test_skillsync_noimport')
        self.assertEqual(code, 1, output)
        self.assertIn('unittest.loader._FailedTest.test_skillsync_noimport', output)
        self.assertIn('module_that_does_not_exist_anywhere', output)

    def test_every_substitution_and_the_summary_equal_those_of_discover_on_the_same_directory(self):
        names = self.names()
        discover_code, discover = self.run_command('-m', 'unittest', 'discover', '-s', self.directory, '-p', 'test_skillsync*.py', '-v')
        runner_code, runner = self.run_command(str(RUNNER), '--tests-dir', self.directory, *names)
        self.assertEqual(runner_code, discover_code, runner)
        self.assertEqual(discover_code, 1)
        self.assertEqual(result_lines(runner), result_lines(discover))
        self.assertGreaterEqual(len(result_lines(runner)), 8)       # the ok and skipped tests, the three substitutes and the summary

    def test_check_skips_reads_the_log_like_the_one_of_discover(self):
        # the id of a module-level skip is the one of the baseline (`unittest.loader.ModuleSkipped.<module>`) in both logs
        _, runner = self.run_command(str(RUNNER), '--tests-dir', self.directory, 'test_skillsync_modskip')
        sys.path.insert(0, str(ROOT / 'scripts'))
        try:
            import check_skips
        finally:
            sys.path.pop(0)
        skips, ran, summary = check_skips.parse_skips(runner)
        self.assertEqual(skips, [('unittest.loader.ModuleSkipped.test_skillsync_modskip', 'module-level reason')])
        self.assertEqual((ran, summary), (1, 1))

    def test_the_parent_of_the_tests_directory_is_importable_after_it_without_pythonpath(self):
        # as in `python -m unittest discover -s tests` from the root: packages of the root import, a module of tests/ wins over its namesake in the root
        package = os.path.join(self.root, 'pkgx_runner_root')
        elsewhere = os.path.join(self.root, 'elsewhere')
        os.mkdir(package)
        os.mkdir(elsewhere)
        files = {
            os.path.join(package, '__init__.py'): 'VALUE = 1\n',
            os.path.join(self.root, 'helper_runner_twice.py'): "WHERE = 'root'\n",
            os.path.join(self.directory, 'helper_runner_twice.py'): "WHERE = 'tests'\n",
            os.path.join(self.directory, 'test_skillsync_rootimport.py'): (
                'import os\nimport sys\nimport unittest\n\nimport helper_runner_twice\nimport pkgx_runner_root\n\n\n'
                'class T(unittest.TestCase):\n    def test_paths(self):\n'
                "        self.assertEqual((pkgx_runner_root.VALUE, helper_runner_twice.WHERE), (1, 'tests'))\n"
                '        tests = os.path.dirname(os.path.abspath(__file__))\n'
                '        self.assertEqual(sys.path.count(os.path.dirname(tests)), 1)\n'
                '        self.assertLess(sys.path.index(tests), sys.path.index(os.path.dirname(tests)))\n'),
        }
        for path, text in files.items():
            with open(path, 'w', encoding='utf-8') as handle:
                handle.write(text)
        clean = {key: value for key, value in os.environ.items() if key != 'PYTHONPATH'}
        for label, env in (('no PYTHONPATH', clean), ('root already in PYTHONPATH', dict(clean, PYTHONPATH=os.path.realpath(self.root)))):
            with self.subTest(label):
                directory = os.path.join(os.path.realpath(self.root), 'tests')
                done = subprocess.run([sys.executable, str(RUNNER), '--tests-dir', directory, 'test_skillsync_rootimport'],
                                      capture_output=True, text=True, timeout=120, env=env, cwd=elsewhere)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_durations_are_printed_on_new_pythons_and_accepted_on_old_ones(self):
        # no skip on an old Python: a new skip would be outside tests/skip-baseline.json and fail the skips check of the CI job
        code, output = self.run_command(str(RUNNER), '--tests-dir', self.directory, '--durations', '5', 'test_skillsync_ok')
        self.assertEqual(code, 0, output)
        self.assertEqual('slowest test durations' in output.lower(), sys.version_info >= (3, 12), output)


if __name__ == '__main__':
    unittest.main()
