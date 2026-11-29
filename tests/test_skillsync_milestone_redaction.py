"""K21 (F3): a secret written in a milestone file, in the release plan, in a file name or in a plan line never shows in `skillsync status`
(also `findings`), `dashboard show`, `milestone list|graph|show|check` (text and `--json`) or in a message of an error. Dane zmyślone.

Secrets: one from the environment that has table separators in it (masked before the text is cut into cells, so no piece of it shows), one
from the environment that fits a file name (the path of every finding), and a `password=` pair (a pattern). They are built at run time.

Dowód zdolności do porażki: bez maskowania pól milestone'ów w `status` (`masked_report` z samym `redact` reszty) albo w komendach (`mask` jako
tożsamość) test `test_no_surface_shows_a_secret` czerwienieje.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from layers_helpers import home_env  # noqa: E402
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
        self.env = {**os.environ, 'TZ': 'UTC', 'SKILLSYNC_CONFIG': str(self.base / 'machine-config.yaml'), **home_env(self.base),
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


if __name__ == '__main__':
    unittest.main()
