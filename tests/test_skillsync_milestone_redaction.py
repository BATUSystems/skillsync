"""K21 (F3): a secret written in a milestone file, in the release plan, in a file name or in a plan line never shows in `skillsync status`
(also `findings`), `dashboard show`, `milestone list|graph|show|check` (text and `--json`) or in a message of an error. Dane zmyślone.
(F4) Nor in the plan or the result of `milestone tracker`, in a message of a driver or in the cache file of the reads (class `Tracker`).

Secrets: one from the environment that has table separators in it (masked before the text is cut into cells, so no piece of it shows), one
from the environment that fits a file name (the path of every finding), and a `password=` pair (a pattern). They are built at run time.

Dowód zdolności do porażki: bez maskowania pól milestone'ów w `status` (`masked_report` z samym `redact` reszty) albo w komendach (`mask` jako
tożsamość) test `test_no_surface_shows_a_secret` czerwienieje.
"""
import argparse
import base64
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import milestone_cli, tracker_http  # noqa: E402
from layers_helpers import home_env  # noqa: E402
from secret_env import kept_items  # noqa: E402   MASK-TESTENV: no secrets of the machine in the clean environment of a test
from tmp_paths import descend  # noqa: E402
import test_skillsync_milestone_check as base  # noqa: E402

CLI = ROOT / 'skillsync'
NAME_SECRET = 'zq-env-' + 'secret-7731'                 # fits the slug of a file name
CELL_SECRET = 'tab|le,sep:' + 'arated-9911'             # table separators inside
PAIR_VALUE = 'Zmyslone' + '123'
PAIR = 'pass' + 'word=' + PAIR_VALUE
PIECES = (NAME_SECRET, CELL_SECRET, 'le,sep:arated-9911', 'arated-9911', PAIR_VALUE)


class Surfaces(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='milestone-redaction-'))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = self.base / 'demo'
        self.root.mkdir()
        self.env = {**kept_items(), 'TZ': 'UTC', 'SKILLSYNC_CONFIG': str(self.base / 'machine-config.yaml'), **home_env(self.base),
                    'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1', 'DEMO_TOKEN': NAME_SECRET, 'DEMO_SECRET_CELL': CELL_SECRET}
        self.put('.github/.skillsync.yaml', 'project:\n  name: demo\n')
        self.put('docs/releases.md', f'# Releases\n\n## Release 1.0.0\n\nStatus: planned\nDate: 2026-02-01 {NAME_SECRET}\n\n{PAIR}\n')
        first = base.doc(1, status='in_progress', releases='1.0.0',
                         packages=[('P1', '', '', ''), ('P2', '', 'P1', '')], requirements=[('W1', 'P1', f'evidence {NAME_SECRET}')],
                         gates=[('B1', 'P2', '')], decisions=['D1'])
        first = first.replace('# Milestone M1: Demo 1', f'# Milestone M1: Demo {NAME_SECRET}')
        first = first.replace('| pkg P1 |', f'| pkg {CELL_SECRET} |').replace('| "c" |', f'| "{PAIR}" |')
        first = first.replace(base.OPINION, f'- 2026-01-02: "{PAIR} {NAME_SECRET}" Effect: none.')
        self.put('docs/milestones/M1-demo.md', first)
        # a file named with the secret, with a broken status: its path stands in findings
        self.put(f'docs/milestones/M2-{NAME_SECRET}.md', base.doc(2, depends='M1').replace('Status: planned', f'Status: {PAIR}'))
        self.put(f'docs/plans/2026-01-01-{NAME_SECRET}.md', f'# Plan\n\nStatus: in_progress\nMilestone: M9/P1 {PAIR}\n\n## Progress\n\n- [ ] S1 x\n')
        self.put('docs/plans/2026-01-02-b.md', f'# Plan B\n\nStatus: draft\nMilestone: M1/P1 {NAME_SECRET}\n')

    def put(self, rel, content):
        path = descend(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')

    def run_cli(self, *args):
        result = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, timeout=120, env=self.env, cwd=self.base)
        return result.returncode, result.stdout + result.stderr

    def assert_clean(self, text, where):
        for piece in PIECES:
            self.assertNotIn(piece, text, f'{where}: {piece!r} is shown')

    def test_no_surface_shows_a_secret(self):
        project = str(self.root)
        surfaces = [('status', project), ('dashboard', 'show', project)]
        for action in ('list', 'graph', 'check'):
            surfaces += [('milestone', action, project), ('milestone', action, project, '--json')]
        surfaces += [('milestone', 'show', project, 'M1'), ('milestone', 'show', project, 'M1', '--json'),
                     ('milestone', 'show', project, 'M2', '--json'), ('milestone', 'show', project, 'M1', '--plan', f'docs/plans/2026-01-01-{NAME_SECRET}.md')]
        seen = {}
        for args in surfaces:
            with self.subTest(args=' '.join(args[:3])):
                code, out = self.run_cli(*args)
                self.assertIn(code, (0, 1), out[-2000:])
                self.assert_clean(out, ' '.join(args))
                seen[args] = out
        status = json.loads(seen[('status', project)])
        self.assertIn('milestones', status)
        self.assertTrue(any(line.startswith('milestone[unknown-status] docs/milestones/M2-[REDACTED].md') for line in status['findings']),
                        [line for line in status['findings'] if line.startswith('milestone[')])
        self.assertIn('[REDACTED]', status['milestones'][0]['title'])
        self.assertIn('[REDACTED]', status['milestones'][0]['packages'][0]['title'])
        self.assertTrue(any(item['code'] == 'unknown-plan-link' for item in status['milestoneFindings']))
        check = json.loads(seen[('milestone', 'check', project, '--json')])
        self.assertEqual(check['status'], 'FAIL')
        self.assertTrue(all('[REDACTED]' in item['path'] for item in check['findings'] if 'M2-' in item['path']))

    def test_errors_of_the_commands_are_masked(self):
        for args in (('milestone', 'list', str(self.root), '--release', NAME_SECRET, '--json'), ('milestone', 'list', str(self.root), '--release', NAME_SECRET),
                     ('milestone', 'show', str(self.root), 'M1', '--plan', f'/{NAME_SECRET}/{PAIR}', '--json'),
                     ('milestone', 'check', str(descend(self.base, NAME_SECRET)), '--json')):
            with self.subTest(args=args[1]):
                code, out = self.run_cli(*args)
                self.assertEqual(code, 2, out)
                self.assertIn('BLOCKED', out)
                self.assert_clean(out, ' '.join(args[:2]))


class Tracker(Surfaces):
    """`milestone tracker`: the plan (own process), the run on a stub of the driver, the cache file and what reads it. The credentials of the
    drivers stand in the tickets' answers and in the errors; they are built at run time."""

    TOKEN = 'gh-' + 'made-up-' + '6613'
    USER = 'demo-' + 'bot-user'
    API = 'ap' + '7q'                       # shorter than the floor of the general masking
    test_no_surface_shows_a_secret = None   # run by the base class
    test_errors_of_the_commands_are_masked = None

    def setUp(self):
        super().setUp()
        self.env.update({'GH_TOKEN': self.TOKEN, 'JIRA_USER': self.USER, 'JIRA_API_TOKEN': self.API,
                         'JIRA_URL': 'https://jira.example.invalid'})
        for number, ticket in ((1, 'github:demo-org/demo-repo#7'), (3, 'jira:DEMO-3'), (4, f'azure:demo-org/{NAME_SECRET}/4')):
            text = base.doc(number, packages=[('P1', '', '', '')]).replace('Source: brief', f'Source: brief\nTicket: {ticket}')
            self.put(f'docs/milestones/M{number}-demo.md', text)
        self.put('.github/.skillsync.yaml', 'project:\n  name: demo\nworkflow:\n  milestones:\n    tracker:\n      done_states: '
                                            f'["{NAME_SECRET}", "{PAIR}"]\n')
        patch = unittest.mock.patch.dict(os.environ, self.env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)

    def secrets(self):
        pair = base64.b64encode(f'{self.USER}:{self.API}'.encode()).decode()
        return (*PIECES, self.TOKEN, self.USER, self.API, pair)

    def assert_clean(self, text, where):
        for piece in self.secrets():
            self.assertNotIn(piece, text, f'{where}: {piece!r} is shown')

    def in_process(self, *args):
        parser = argparse.ArgumentParser()
        milestone_cli.register(parser.add_subparsers(dest='command'))
        parsed = parser.parse_args(['milestone', 'tracker', str(self.root), *args])
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = parsed.func(parsed)
        return code, out.getvalue()

    def test_plan_result_errors_and_cache_show_no_secret(self):
        for flags in ((), ('--json',)):
            code, out = self.run_cli('milestone', 'tracker', str(self.root), *flags)
            self.assertEqual(code, 0, out)
            self.assert_clean(out, 'plan')
        hostile = f'{CELL_SECRET} {NAME_SECRET} {PAIR} {" ".join(self.secrets()[-4:])}'
        split = self.TOKEN[:4] + '\x00' + self.TOKEN[4:8] + '\u200b' + self.TOKEN[8:]
        long_state = 'x' * 195 + NAME_SECRET   # the cut comes after the masking

        def answers(state):
            return lambda provider, operation, params: {'state': state}

        def raises(error):
            def call(provider, operation, params):
                raise error
            return call

        for name, driver in (('state', answers(hostile)), ('split', answers(split)), ('long', answers(long_state)),
                             ('value-error', raises(ValueError(hostile))), ('runtime-error', raises(RuntimeError(hostile))),
                             ('key-error', raises(KeyError(hostile)))):
            for flags in (('--run',), ('--run', '--json')):
                with self.subTest(driver=name, flags=flags), unittest.mock.patch.object(tracker_http, 'invoke', driver):
                    code, out = self.in_process(*flags)
                    self.assertEqual(code, 2, out)   # the Azure ticket holds a secret: it is never read
                    self.assert_clean(out, name)
                    cache = (self.root / '.skillsync' / 'milestone-tracker.json').read_text(encoding='utf-8')
                    self.assert_clean(cache, f'cache after {name}')
                    self.assertNotIn(self.TOKEN[:8], cache + out)
                    self.assertNotIn('x' * 195 + NAME_SECRET[:4], cache + out)
                    for args in (('status',), ('milestone', 'check'), ('milestone', 'list')):
                        self.assert_clean(self.run_cli(*args, str(self.root))[1], f'{args} after {name}')

    def test_a_secret_put_into_the_cache_by_hand_is_masked_by_the_readers(self):
        hostile = f'planted-state {CELL_SECRET} {self.USER} {self.API} end'
        entry = {'key': 'github:demo-org/demo-repo#7', 'state': hostile, 'readAt': '2026-01-02T10:00:00+00:00', 'error': hostile,
                 'drift': True, 'driftReasons': ['left-final']}   # drift: `check` shows the state in its finding
        self.put('.skillsync/milestone-tracker.json', json.dumps({'schema': 1, 'milestones': {'M1': entry}}))
        for args in (('status',), ('dashboard', 'show'), ('milestone', 'check'), ('milestone', 'show')):
            extra = ('M1', '--json') if args[-1] == 'show' and args[0] == 'milestone' else ()
            code, out = self.run_cli(*args, str(self.root), *extra)
            self.assertIn('planted-state [REDACTED] [REDACTED] [REDACTED] end', out, out[-500:])   # the cached state, masked
            self.assert_clean(out, ' '.join(args))

    def test_the_findings_name_the_cleaned_key_of_the_ticket(self):
        """A ticket line with the base64 form of the PAT and a short credential: neither is masked by the parser or by `redact`."""
        pat = 'az-' + 'made-up-7724'
        encoded = base64.b64encode(f':{pat}'.encode()).decode()
        short = 'q7' + 'zk'   # 4 characters: below the floor of the general masking
        self.env.update({'AZURE_DEVOPS_EXT_PAT': pat, 'GH_TOKEN': short})
        os.environ.update({'AZURE_DEVOPS_EXT_PAT': pat, 'GH_TOKEN': short})
        self.assertNotIn('/', encoded)
        text = base.doc(1, packages=[('P1', '', '', '')]).replace('Source: brief', f'Source: brief\nTicket: azure:{encoded}/{short}/5')
        self.put('docs/milestones/M1-demo.md', text)
        other = {'key': 'github:demo-org/demo-repo#7', 'state': 'open', 'readAt': '2026-01-02T10:00:00+00:00'}
        for cache in ('{', json.dumps({'schema': 1, 'milestones': {'M1': other}})):   # unreadable, and the read of another ticket
            self.put('.skillsync/milestone-tracker.json', cache)
            for args in (('status',), ('dashboard', 'show'), ('milestone', 'check')):
                with self.subTest(cache=cache[:1] + str(len(cache)), args=args):
                    code, out = self.run_cli(*args, str(self.root))
                    self.assertIn(code, (0, 1), out[-2000:])
                    self.assertIn('the ticket azure:[REDACTED]/[REDACTED]/5 is unverified', out)
                    for piece in (pat, encoded, f'/{short}/'):
                        self.assertNotIn(piece, out, f'{args}: {piece!r} is shown')


if __name__ == '__main__':
    unittest.main()
