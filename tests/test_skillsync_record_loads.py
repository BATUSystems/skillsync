"""`scripts/record_loads.py`: which product modules every test module loads, recorded by a real run and merged into the runtime map.

Everything runs on a small synthetic repository: `run` for real (its own venv, subprocesses), `merge` mostly on recordings written by hand."""
import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'scripts'))
from tmp_paths import descend  # noqa: E402
import record_loads  # noqa: E402

SCRIPT = ROOT / 'scripts' / 'record_loads.py'


def case(body):
    return 'import unittest\n\n\nclass T(unittest.TestCase):\n    def test_it(self):\n' + ''.join(f'        {line}\n' for line in body.split('\n'))


FILES = {
    'skillsync_workflow/__init__.py': '',
    'skillsync_workflow/alpha.py': 'from . import beta\n',
    'skillsync_workflow/beta.py': '',
    'skillsync_workflow/gamma.py': 'def late():\n    from . import beta\n',
    'skillsync_workflow/delta.py': '',
    'skillsync_workflow/epsilon.py': '',
    'tests/__init__.py': '',
    'tests/support.py': 'import deeper\n',
    'tests/deeper.py': '',
    'tests/test_skillsync_inproc.py': 'import support\nfrom skillsync_workflow import alpha\n' + case('self.assertTrue(alpha)'),
    'tests/test_skillsync_sub.py': 'import shutil\nimport subprocess\nimport sys\n' + case(
        "subprocess.run([sys.executable, '-c', 'import skillsync_workflow.gamma'], check=True)\n"
        "subprocess.run([sys.executable, '-m', 'skillsync_workflow.delta'], check=True)\n"
        "subprocess.run([shutil.which('python'), '-c', 'import skillsync_workflow.epsilon'], check=True)"),
    'tests/test_skillsync_fail.py': 'from skillsync_workflow import beta\n' + case("self.fail('on purpose')"),
}


def git(repo, *args):
    done = subprocess.run(['git', '-C', str(repo), '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', '-c', 'commit.gpgsign=false',
                           '-c', 'core.autocrlf=false', *args], check=True, capture_output=True, text=True, timeout=60)
    return done.stdout.strip()


class Fixture(unittest.TestCase):
    def setUp(self):
        base = Path(tempfile.mkdtemp(prefix='skillsync-recloads-')).resolve()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        self.base = base
        self.repo = descend(base, 'repo')
        self.repo.mkdir()
        git(self.repo, 'init', '-q')
        self.write(FILES)
        self.commit = self.save()

    def write(self, files):
        for name, text in files.items():
            path = descend(self.repo, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(text.encode('utf-8'))

    def save(self):
        git(self.repo, 'add', '-A')
        git(self.repo, 'commit', '-q', '-m', 'c')
        return git(self.repo, 'rev-parse', 'HEAD')

    def script(self, *args):
        return subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=300)

    def record(self, name, *args):
        out = descend(self.base, name)
        return out, self.script('run', '--repo', str(self.repo), '--out', str(out), *args)

    def merged(self, *directories):
        target = descend(self.base, 'map.json')
        done = self.script('merge', '--repo', str(self.repo), '--output', str(target), *map(str, directories))
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(target.read_text(encoding='utf-8'))

    def results(self, out):
        return [json.loads(line) for line in descend(out, 'results.jsonl').read_text(encoding='utf-8').splitlines()]

    def recording(self, name, system, results, loads=None, commit=None, planned=None):
        """A recording written by hand: `results` = `{test: rc}` (None = timed out)."""
        out = descend(self.base, name)
        descend(out, 'trace').mkdir(parents=True)
        run = {'commit': commit or self.commit, 'platform': system, 'recordedAt': '2026-01-02',
               'modules': ['tests.' + test for test in (planned or results)]}
        descend(out, 'run.json').write_text(json.dumps(run), encoding='utf-8')
        lines = [json.dumps({'module': 'tests.' + test, 'rc': code, 'timedOut': code is None}) for test, code in results.items()]
        descend(out, 'results.jsonl').write_text(''.join(line + '\n' for line in lines), encoding='utf-8')
        for test in results:   # `run` makes the directory of every module it starts
            descend(out, 'trace/' + test).mkdir()
        for test, names in (loads or {}).items():
            folder = descend(out, 'trace/' + test)
            descend(folder, '1-a.txt').write_text(''.join(value + '\n' for value in names), encoding='utf-8')
        return out


class RunTests(Fixture):
    def test_records_loads_of_the_process_and_of_subprocesses_and_leaves_failing_modules_out(self):
        out, done = self.record('rec')
        self.assertEqual(done.returncode, 0, done.stderr)
        codes = {item['module']: item['rc'] for item in self.results(out)}
        log = descend(out, 'logs/test_skillsync_sub.log').read_text(encoding='utf-8', errors='replace')
        self.assertEqual(codes['tests.test_skillsync_sub'], 0, log)
        self.assertEqual(codes['tests.test_skillsync_fail'], 1)
        self.assertGreaterEqual(len(list(descend(out, 'trace/test_skillsync_sub').glob('*.txt'))), 3, 'one file per process')
        self.assertEqual(git(self.repo, 'status', '--porcelain'), '')

        result = self.merged(out)
        self.assertEqual(sorted(result['tests']), ['tests.test_skillsync_inproc', 'tests.test_skillsync_sub'])
        inproc, sub = result['tests']['tests.test_skillsync_inproc'], result['tests']['tests.test_skillsync_sub']
        self.assertEqual(inproc['loads'], ['skillsync_workflow.alpha', 'skillsync_workflow.beta'])
        self.assertEqual(sub['loads'], ['skillsync_workflow.delta', 'skillsync_workflow.epsilon', 'skillsync_workflow.gamma'])
        self.assertEqual(sorted(inproc['helpers']), ['tests/deeper.py', 'tests/support.py'])
        self.assertEqual(sub['helpers'], {})
        self.assertEqual(result['commit'], self.commit)
        self.assertEqual(result['systems'], [record_loads.merge_modules.system_name()])
        self.assertIn('skillsync_workflow.beta', result['edges']['skillsync_workflow.alpha'])
        self.assertIn('skillsync_workflow.beta', result['edges']['skillsync_workflow.gamma'])  # an import inside a function
        text = descend(self.base, 'map.json').read_bytes()
        self.assertNotIn(b'\r', text)
        self.assertNotIn(self.base.name.encode('utf-8'), text)

    def test_resume_skips_finished_modules_and_refuses_another_commit(self):
        out, done = self.record('rec', 'test_skillsync_inproc')
        self.assertEqual(done.returncode, 0, done.stderr)
        out, done = self.record('rec', 'tests.test_skillsync_inproc', 'tests/test_skillsync_fail.py')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('1 already finished', done.stdout)
        self.assertEqual([item['module'] for item in self.results(out)], ['tests.test_skillsync_inproc', 'tests.test_skillsync_fail'])
        self.write({'skillsync_workflow/beta.py': 'X = 1\n'})
        self.save()
        out, done = self.record('rec')
        self.assertEqual(done.returncode, 2, done.stdout)
        self.assertIn('commit', done.stderr)
        self.assertEqual(len(self.results(out)), 2)

    def test_resume_after_a_torn_result_line_runs_that_module_again(self):
        out, done = self.record('rec', 'test_skillsync_inproc')
        self.assertEqual(done.returncode, 0, done.stderr)
        with descend(out, 'results.jsonl').open('ab') as handle:
            handle.write(b'{"module": "tests.test_skillsync_fail", "rc"')   # the run was interrupted in the middle of the line
        descend(out, 'trace/test_skillsync_fail.lost').write_bytes(b'')
        out, done = self.record('rec', 'test_skillsync_inproc', 'test_skillsync_fail')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn('1 already finished', done.stdout)
        found = record_loads.read_results(out)
        self.assertEqual([item['module'] for item in found], ['tests.test_skillsync_inproc', 'tests.test_skillsync_fail'])
        self.assertFalse(descend(out, 'trace/test_skillsync_fail.lost').exists(), 'the marker of the interrupted attempt is gone')

    def test_a_load_that_cannot_be_written_leaves_a_marker_and_never_raises(self):
        for failure in ('raise OSError("full")', 'return 1'):
            with self.subTest(failure):
                out = descend(self.base, 'hook' + str(len(failure)))
                descend(out, 'trace/mod').mkdir(parents=True)
                descend(out, 'label').write_bytes(b'mod')
                hook = record_loads.HOOK.format(trace=str(descend(out, 'trace')), label=str(descend(out, 'label')),
                                                package='skillsync_workflow', lost=record_loads.LOST)
                code = f'import os\ndef broken(*args):\n    {failure}\nos.write = broken\nexec({hook!r}, {{}})\nimport skillsync_workflow.alpha\n'
                done = subprocess.run([sys.executable, '-c', code], cwd=self.repo, capture_output=True, text=True, timeout=60)
                self.assertEqual(done.returncode, 0, done.stderr)
                self.assertTrue(list(descend(out, 'trace/mod').glob('*' + record_loads.LOST)))

    def test_shards_split_the_modules_and_merge_back(self):
        first, done = self.record('first', '--shard', '1/2')
        self.assertEqual(done.returncode, 0, done.stderr)
        second, done = self.record('second', '--shard', '2/2')
        self.assertEqual(done.returncode, 0, done.stderr)
        one, two = ([item['module'] for item in self.results(out)] for out in (first, second))
        self.assertEqual(sorted(one + two), ['tests.test_skillsync_fail', 'tests.test_skillsync_inproc', 'tests.test_skillsync_sub'])
        self.assertEqual(sorted(self.merged(first, second)['tests']), ['tests.test_skillsync_inproc', 'tests.test_skillsync_sub'])

    def test_a_timeout_kills_the_whole_process_tree(self):
        beat = descend(self.base, 'beat')
        child = f"import time\nwhile True:\n    open({str(beat)!r}, 'a').write('.')\n    time.sleep(0.05)\n"
        self.write({'tests/test_skillsync_hang.py': 'import subprocess\nimport sys\n' + case(f"subprocess.run([sys.executable, '-c', {child!r}])")})
        self.commit = self.save()
        out, done = self.record('rec', '--timeout', '8', 'test_skillsync_hang')
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual([(item['rc'], item['timedOut']) for item in self.results(out)], [(None, True)])
        size = beat.stat().st_size
        time.sleep(0.7)
        self.assertEqual(beat.stat().st_size, size, 'the grandchild is still writing')
        self.assertEqual(self.merged(out)['tests'], {})

    def test_refuses_an_unusable_input(self):
        done = self.script('run', '--repo', str(self.repo), '--out', str(descend(self.repo, 'inside')))
        self.assertEqual(done.returncode, 2)
        _, done = self.record('rec', 'test_skillsync_missing')
        self.assertEqual(done.returncode, 2)
        _, done = self.record('rec', '--shard', '3/2')
        self.assertEqual(done.returncode, 2)
        self.write({'skillsync_workflow/beta.py': 'X = 1\n'})
        _, done = self.record('rec')
        self.assertEqual(done.returncode, 2)
        self.assertIn('uncommitted', done.stderr)


class MergeTests(Fixture):
    def test_unions_loads_of_two_systems_and_keeps_only_existing_product_modules(self):
        linux = self.recording('linux', 'linux', {'test_skillsync_inproc': 0, 'test_skillsync_sub': 0, 'test_skillsync_fail': 0},
                               {'test_skillsync_inproc': ['skillsync_workflow', 'skillsync_workflow.alpha', 'skillsync_workflow.gone', 'skillsync_wor']})
        windows = self.recording('windows', 'windows', {'test_skillsync_inproc': 0, 'test_skillsync_sub': None, 'test_skillsync_fail': 1},
                                 {'test_skillsync_inproc': ['skillsync_workflow.delta']})
        result = self.merged(linux, windows)
        self.assertEqual(result['systems'], ['linux', 'windows'])
        self.assertEqual(sorted(result['tests']), ['tests.test_skillsync_inproc'])
        self.assertEqual(result['tests']['tests.test_skillsync_inproc']['loads'], ['skillsync_workflow.alpha', 'skillsync_workflow.delta'])
        self.assertEqual((result['version'], result['recordedAt']), (1, '2026-01-02'))

    def test_a_missing_result_gives_no_entry(self):
        full = self.recording('linux', 'linux', {'test_skillsync_inproc': 0, 'test_skillsync_sub': 0})
        interrupted = self.recording('darwin', 'darwin', {'test_skillsync_inproc': 0}, planned=['test_skillsync_inproc', 'test_skillsync_sub'])
        self.assertEqual(sorted(self.merged(full, interrupted)['tests']), ['tests.test_skillsync_inproc'])
        never_planned = self.recording('windows', 'windows', {'test_skillsync_sub': 0})
        self.assertEqual(self.merged(full, never_planned)['tests'].keys(), {'tests.test_skillsync_sub'})

    def test_refuses_different_commits_another_checkout_and_unreadable_input(self):
        old = self.recording('old', 'linux', {'test_skillsync_inproc': 0})
        self.write({'skillsync_workflow/beta.py': 'X = 1\n'})
        self.commit = self.save()
        new = self.recording('new', 'windows', {'test_skillsync_inproc': 0})
        target = descend(self.base, 'map.json')
        for directories, message in (((old, new), 'different commits'), ((old,), 'checkout'), ((descend(self.base, 'absent'),), 'run.json')):
            done = self.script('merge', '--repo', str(self.repo), '--output', str(target), *map(str, directories))
            self.assertEqual(done.returncode, 2, done.stdout)
            self.assertIn(message, done.stderr)
            self.assertFalse(target.exists())

    def test_a_missing_trace_directory_or_a_lost_load_gives_no_entry(self):
        for how in ('no directory', 'marker inside', 'marker beside'):
            with self.subTest(how):
                out = self.recording(how.replace(' ', '-'), 'linux', {'test_skillsync_inproc': 0, 'test_skillsync_sub': 0})
                if how == 'no directory':
                    descend(out, 'trace/test_skillsync_sub').rmdir()
                else:
                    name = 'trace/test_skillsync_sub/7.lost' if how == 'marker inside' else 'trace/test_skillsync_sub.lost'
                    descend(out, name).write_bytes(b'')
                self.assertEqual(sorted(self.merged(out)['tests']), ['tests.test_skillsync_inproc'])

    def test_hashes_ignore_crlf(self):
        text = FILES['tests/test_skillsync_inproc.py']
        self.write({'tests/test_skillsync_inproc.py': text.replace('\n', '\r\n'), 'tests/support.py': 'import deeper\r\n'})
        self.commit = self.save()
        entry = self.merged(self.recording('rec', 'windows', {'test_skillsync_inproc': 0}))['tests']['tests.test_skillsync_inproc']
        self.assertEqual(entry['sha'], hashlib.sha256(text.encode('utf-8')).hexdigest())
        self.assertEqual(entry['helpers']['tests/support.py'], hashlib.sha256(b'import deeper\n').hexdigest())


if __name__ == '__main__':
    unittest.main()
