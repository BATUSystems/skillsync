"""Stop hook `library/hooks/check-tests.py`: when it refuses the end of a turn and what the refusal says (CORE-2400-LANG-TEXTS K2, R5).

The hook runs as a real child process in a temporary git repository; the test command is a small Python script.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HOOK = Path(__file__).resolve().parents[1] / 'library' / 'hooks' / 'check-tests.py'


class CheckTestsRefusalTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix='check-tests-')
        self.addCleanup(tmp.cleanup)
        base = os.path.realpath(tmp.name)
        self.root = os.path.join(base, 'repo')
        os.mkdir(self.root)
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True, capture_output=True)
        self.script = os.path.join(base, 'run_tests.py')   # outside the repository: it is no pending change by itself

    def command(self, lines, code):
        with open(self.script, 'w', encoding='utf-8') as handle:
            handle.write('import sys\nfor number in range(%d):\n    print("line-%%02d" %% number)\nsys.exit(%d)\n' % (lines, code))
        return '"%s" "%s"' % (sys.executable, self.script)

    def change(self):
        with open(os.path.join(self.root, 'changed.txt'), 'w', encoding='utf-8') as handle:
            handle.write('x\n')

    def run_hook(self, *argv, **payload):
        return subprocess.run([sys.executable, str(HOOK), *argv], input=json.dumps({'cwd': self.root, **payload}), capture_output=True,
                              text=True, encoding='utf-8', cwd=self.root, timeout=60)

    def test_failing_tests_are_refused_with_the_command_the_code_and_the_tail(self):
        self.change()
        command = self.command(45, 3)
        done = self.run_hook(command)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertEqual(done.stdout, '')
        lines = done.stderr.splitlines()
        self.assertEqual(lines[0], f'Tests are failing (`{command}`, exit 3). Last 40 lines:')
        self.assertEqual(lines[1:41], ['line-%02d' % number for number in range(5, 45)])
        self.assertNotIn('line-04', done.stderr)

    def test_a_short_output_is_counted_as_it_is(self):
        self.change()
        done = self.run_hook(self.command(2, 1))
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn('exit 1). Last 2 lines:\nline-00\nline-01\n', done.stderr)

    def test_the_turn_is_not_refused_without_a_reason(self):
        failing = self.command(1, 1)
        clean = self.run_hook(failing)
        self.assertEqual((clean.returncode, clean.stdout, clean.stderr), (0, '', ''), 'no pending change: the tests are not run')
        self.change()
        self.assertEqual(self.run_hook(failing).returncode, 2, 'control: the same command with a pending change is refused')
        again = self.run_hook(failing, stop_hook_active=True)
        self.assertEqual((again.returncode, again.stdout, again.stderr), (0, '', ''))
        for argv in ((), ('  ',)):
            done = self.run_hook(*argv)
            self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''), argv)
        passed = self.run_hook(self.command(1, 0))
        self.assertEqual((passed.returncode, passed.stdout, passed.stderr), (0, '', ''))


if __name__ == '__main__':
    unittest.main()
