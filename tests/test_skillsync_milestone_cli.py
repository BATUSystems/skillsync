"""`skillsync milestone list|graph|show|check`, the milestone fields of `skillsync status` and `dashboard show` (`milestone_cli.py`). Dane zmyślone.

Dowód zdolności do porażki (mutacje, które muszą zaczerwienić testy):
- `graph` bez `file-skipped` na liście błędów grafu -> `Commands.test_graph_fails_for_a_skipped_milestone_file`;
- pole `milestones` w `status` także bez plików milestone'ów -> `StatusFields.test_without_files_and_lines_nothing_is_added`;
- `show --plan` bez wyłączenia `has-plan` -> `Commands.test_show_with_the_own_plan_drops_only_its_has_plan`;
- osłona `status` usunięta -> `StatusFields.test_an_exception_of_the_milestones_never_breaks_status`;
- `mask` różny od `redact` -> `Masking.test_mask_equals_redact`.
"""
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from layers_helpers import home_env  # noqa: E402
from time_scale import scaled  # noqa: E402
from tmp_paths import descend  # noqa: E402
from skillsync_workflow import milestone_check as mc, milestone_cli, milestones as ms, status  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard
from skillsync_workflow.common import redact  # noqa: E402
import test_skillsync_milestone_check as base  # noqa: E402

CLI = ROOT / 'skillsync'
EXAMPLE = ROOT / 'tests' / 'fixtures' / 'milestone' / 'example'
PLAN = 'docs/plans/2026-01-01-widok.md'
ROW_KEYS = {'id', 'path', 'title', 'status', 'dependsOn', 'ready', 'blockedBy', 'progress', 'packages', 'releases', 'gates', 'decisions',
            'opinions', 'tracker', 'issues'}
FINDING_KEYS = {'code', 'severity', 'path', 'line', 'message'}
ISSUE_KEYS = {'code', 'severity', 'line'}


def plan_text(link='M2/P3', status_word='in_progress'):
    return f'# Plan widoku\n\nStatus: {status_word}\nMilestone: {link}\n\n## Progress\n\n- [ ] S1 Widok\n'


class Tree(unittest.TestCase):
    """A temporary project with a manifest; the CLI runs in an environment without the machine state of the user."""

    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='milestone-cli-'))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = self.base / 'demo'
        self.root.mkdir()
        self.put('.github/.skillsync.yaml', 'project:\n  name: demo\n')
        self.env = {**os.environ, 'TZ': 'UTC', 'SKILLSYNC_CONFIG': str(self.base / 'machine-config.yaml'), **home_env(self.base),
                    'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_NOSYSTEM': '1'}

    def put(self, rel, content):
        path = descend(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content if isinstance(content, bytes) else content.encode('utf-8'))
        return path

    def example(self):
        shutil.copytree(EXAMPLE / 'docs', self.root / 'docs', dirs_exist_ok=True)

    def files(self, *docs, releases=None):
        for text in docs:
            number = text.split(':', 1)[0].rsplit('M', 1)[1]
            self.put(f'docs/milestones/M{number}-demo.md', text)
        if releases is not None:
            self.put('docs/releases.md', releases)

    def cli(self, *args, env=None):
        result = subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, timeout=120, env=env or self.env, cwd=self.base)
        return result.returncode, result.stdout, result.stderr

    def json(self, *args, env=None):
        code, out, err = self.cli(*args, env=env)
        self.assertTrue(out.strip(), err)
        return code, json.loads(out)

    def milestone(self, action, *args, env=None):
        if action == 'show':
            return self.json('milestone', 'show', str(self.root), *args, '--json', env=env)
        return self.json('milestone', action, str(self.root), *args, '--json', env=env)

    def row(self, data, identity):
        found = [row for row in data['milestones'] if row['id'] == identity]
        self.assertEqual(len(found), 1, identity)
        return found[0]

    def package(self, row, identity):
        return next(package for package in row['packages'] if package['id'] == identity)

    def snapshot(self):
        return sorted((path.relative_to(self.root).as_posix(), path.stat().st_mtime_ns, path.read_bytes() if path.is_file() else None)
                      for path in self.root.rglob('*'))


class Commands(Tree):
    def test_check_passes_on_the_example_and_every_command_has_its_shape(self):
        self.example()
        code, data = self.milestone('check')
        self.assertEqual((code, data['status'], data['findings']), (0, 'PASS', []))
        self.assertEqual(set(data), {'schema', 'status', 'findings', 'milestoneSource'})
        code, data = self.milestone('list')
        self.assertEqual((code, set(data)), (0, {'schema', 'status', 'findings', 'milestones', 'releases', 'milestoneSource'}))
        self.assertEqual(data['schema'], 1)
        for row in data['milestones']:
            self.assertEqual(set(row), ROW_KEYS | {'layer'})
        for row in data['releases']:
            self.assertEqual(set(row), {'version', 'status', 'date', 'milestones', 'issues'})
        code, data = self.milestone('graph')
        self.assertEqual((code, set(data)), (0, {'schema', 'status', 'findings', 'layers', 'edges', 'milestoneSource'}))
        code, data = self.milestone('show', 'M2')
        self.assertEqual(code, 0)
        self.assertEqual(len(data['milestones']), 1)
        self.assertLessEqual(ROW_KEYS | {'requirements'}, set(data['milestones'][0]))

    def test_graph_layers_parallel_milestones_and_readiness(self):
        """K3: layers, edges from a dependency to its dependent, parallel milestones, the start marker."""
        self.example()
        _code, graph = self.milestone('graph')
        self.assertEqual(graph['layers'], [['M1', 'M4'], ['M2'], ['M3']])
        self.assertEqual(graph['edges'], [{'from': 'M1', 'to': 'M2'}, {'from': 'M2', 'to': 'M3'}])
        _code, data = self.milestone('list')
        self.assertEqual({row['id']: row['ready'] for row in data['milestones']}, {'M1': False, 'M2': False, 'M3': False, 'M4': True})
        self.assertEqual({row['id']: row['layer'] for row in data['milestones']}, {'M1': 0, 'M2': 1, 'M3': 2, 'M4': 0})
        code, text, _err = self.cli('milestone', 'graph', str(self.root))
        self.assertEqual(code, 0)
        self.assertIn('layer 0 (parallel): M1, M4', text)
        self.assertIn('M1 -> M2', text)
        code, text, _err = self.cli('milestone', 'list', str(self.root))
        self.assertIn('ready to start: yes', text)

    def test_progress_of_the_whole_and_of_each_release(self):
        """K14: the example of the spec; the earlier slice is complete while the milestone is `in_progress`."""
        self.example()
        _code, data = self.milestone('list')
        row = self.row(data, 'M2')
        self.assertEqual(row['status'], 'in_progress')
        self.assertEqual(row['progress'], {'packages': {'done': 2, 'total': 4}, 'requirements': {'covered': 2, 'total': 5}})
        slices = {part['version']: (part['state'], part['packages'], part['requirements']) for part in row['releases']}
        self.assertEqual(slices['2.1.0'], ('complete', {'done': 2, 'total': 2}, {'covered': 2, 'total': 2}))
        self.assertEqual(slices['2.2.0'], ('open', {'done': 0, 'total': 2}, {'covered': 0, 'total': 2}))
        code, data = self.milestone('list', '--release', '2.1.0')
        self.assertEqual(code, 0)
        self.assertEqual([row['id'] for row in data['milestones']], ['M2'])
        self.assertEqual(data['milestones'][0]['progress'], {'packages': {'done': 2, 'total': 2}, 'requirements': {'covered': 2, 'total': 2}})
        self.assertEqual([row['version'] for row in data['releases']], ['2.1.0'])
        self.assertEqual(data['releases'][0]['milestones'], [{'id': 'M2', 'state': 'complete', 'packages': {'done': 2, 'total': 2},
                                                             'requirements': {'covered': 2, 'total': 2}}])

    def test_show_with_the_own_plan_drops_only_its_has_plan(self):
        self.example()
        self.put(PLAN, plan_text())
        _code, data = self.milestone('show', 'M2')
        package = self.package(data['milestones'][0], 'P3')
        self.assertEqual((package['ready'], package['blockedBy']), (False, [{'code': 'has-plan', 'ref': 'P3', 'path': PLAN}]))
        _code, data = self.milestone('show', 'M2', '--plan', PLAN)
        self.assertEqual(self.package(data['milestones'][0], 'P3')['ready'], True)
        _code, data = self.milestone('show', 'M2', '--plan', './' + PLAN)
        self.assertEqual(self.package(data['milestones'][0], 'P3')['ready'], True)
        _code, data = self.milestone('show', 'M2', '--plan', 'docs/plans/other.md')
        self.assertEqual(self.package(data['milestones'][0], 'P3')['blockedBy'][0]['code'], 'has-plan')

    def test_data_errors_fail_check_and_show_in_list_and_show(self):
        """K2, K19: a cycle gives FAIL (1) in `check` and `graph`; `list` and `show` give 0 with the same findings as `check`; a broken gate row
        never gives a ready package."""
        gate_broken = base.doc(3, packages=[('P1', '', '', '')], gates=[('B1', 'P9', '')])
        self.files(base.doc(1, depends='M2', packages=[('P1', '', '', '')]), base.doc(2, depends='M1', packages=[('P1', '', '', '')]), gate_broken)
        code, check = self.milestone('check')
        self.assertEqual((code, check['status']), (1, 'FAIL'))
        self.assertIn('cycle', {item['code'] for item in check['findings']})
        for item in check['findings']:
            self.assertEqual(set(item), FINDING_KEYS)
        code, graph = self.milestone('graph')
        self.assertEqual((code, graph['status']), (1, 'FAIL'))
        self.assertEqual(graph['layers'], [['M3']])
        for action, extra in (('list', ()), ('show', ('M3',))):
            code, data = self.milestone(action, *extra)
            self.assertEqual((code, data['status']), (0, 'PASS'), action)
            self.assertEqual(data['findings'], check['findings'], action)
        _code, data = self.milestone('show', 'M3')
        package = self.package(data['milestones'][0], 'P1')
        self.assertFalse(package['ready'])
        self.assertIn({'code': 'data-error', 'ref': 'unknown-package', 'path': 'docs/milestones/M3-demo.md'}, package['blockedBy'])
        code, text, _err = self.cli('milestone', 'check', str(self.root))
        self.assertEqual(code, 1)
        self.assertIn('error cycle docs/milestones/M1-demo.md:4:', text)
        self.assertIn('status: FAIL', text)

    def test_graph_fails_for_a_skipped_milestone_file(self):
        self.files(base.doc(1), base.doc(2, depends='M1'))
        self.put('docs/milestones/M3-big.md', base.doc(3) + '\n' + 'x' * ms.MAX_FILE_BYTES)
        code, graph = self.milestone('graph')
        self.assertEqual((code, graph['status']), (1, 'FAIL'))
        self.assertIn('file-skipped', {item['code'] for item in graph['findings']})
        code, data = self.milestone('list')
        self.assertEqual(code, 0)
        self.assertFalse(self.row(data, 'M3')['ready'])

    def test_graph_fails_for_a_cycle_hidden_behind_fifty_findings(self):
        # M1 depends on itself; 49 broken items of `Depends on:` (line 4) and the name of the file (`id-mismatch`, no line) give 50 findings
        # that sort before `cycle`, so the cycle is left out of the 50 shown ones and only `too-many-findings` stands for it
        depends = ', '.join(['x'] * 49 + ['M1'])
        self.put('docs/milestones/M1-Demo.md', base.doc(1, depends=depends))
        code, graph = self.milestone('graph')
        shown = [item['code'] for item in graph['findings']]
        self.assertNotIn('cycle', shown)
        self.assertEqual(shown[-1], 'too-many-findings')
        self.assertEqual(len(shown), mc.MAX_FINDINGS_PER_FILE + 1)
        self.assertEqual((code, graph['status']), (1, 'FAIL'))
        code, check = self.milestone('check')
        self.assertEqual((code, check['status']), (1, 'FAIL'))

    def test_a_skipped_release_plan_does_not_fail_the_graph(self):
        self.files(base.doc(1))
        self.put('docs/releases.md', b'\xff\xfe broken')
        code, graph = self.milestone('graph')
        self.assertEqual((code, graph['status']), (0, 'PASS'))
        code, check = self.milestone('check')
        self.assertEqual(code, 1)

    def test_bad_input_is_blocked(self):
        self.example()
        for args in (('show', 'M02'), ('show', 'M9'), ('show', 'P1'), ('list', '--release', '9.9.9'), ('show', 'M2', '--plan', '/abs/plan.md'),
                     ('show', 'M2', '--plan', '../x.md')):
            with self.subTest(args=args):
                code, data = self.milestone(*args)
                self.assertEqual((code, data['status']), (2, 'BLOCKED'))
                self.assertTrue(data['reason'])
        code, out, _err = self.cli('milestone', 'check', str(self.base / 'missing'), '--json')
        self.assertEqual((code, json.loads(out)['status']), (2, 'BLOCKED'))
        self.put('docs/x.md', 'x')
        (self.root / '.github' / '.skillsync.yaml').unlink()
        code, out, _err = self.cli('milestone', 'list', str(self.root))
        self.assertEqual(code, 2)
        self.assertIn('status: BLOCKED', out)
        code, _out, _err = self.cli('milestone', 'show', str(self.root))
        self.assertEqual(code, 2)   # argparse: the id is required

    def test_the_commands_write_nothing_and_a_project_without_files_passes(self):
        code, data = self.milestone('check')
        self.assertEqual((code, data), (0, {'schema': 1, 'status': 'PASS', 'findings': [],
                                            'milestoneSource': {'path': self.root.resolve().as_posix(), 'branch': None}}))
        self.example()
        self.put(PLAN, plan_text())
        before = self.snapshot()
        for args in (('list',), ('graph',), ('check',), ('show', 'M2')):
            self.milestone(*args)
            self.cli('milestone', args[0], str(self.root), *args[1:])
        self.assertEqual(self.snapshot(), before)

    @unittest.skipUnless(shutil.which('git'), 'git is needed')
    def test_untracked_files_are_reported_and_list_carries_the_same_findings(self):
        self.example()
        run = lambda *args: subprocess.run(['git', '-C', str(self.root), *args], check=True, capture_output=True, env=self.env, timeout=60)
        run('init', '-q')
        run('add', 'docs/milestones/M1-fundament.md')
        _code, check = self.milestone('check')
        untracked = sorted(item['path'] for item in check['findings'] if item['code'] == 'untracked-files')
        self.assertEqual(untracked, ['docs/milestones/M2-katalog.md', 'docs/milestones/M3-raporty.md', 'docs/milestones/M4-pomoc.md',
                                     'docs/releases.md'])
        self.assertEqual(check['status'], 'PASS')
        _code, listing = self.milestone('list')
        self.assertEqual(listing['findings'], check['findings'])

    def test_entries_in_the_file_give_no_consent(self):
        """K11: consent words in the decision log and the opinion change neither the approvals of `status` nor any file."""
        self.example()
        path = self.root / 'docs' / 'milestones' / 'M4-pomoc.md'
        text = path.read_text(encoding='utf-8').replace('"Help can run beside the rest."', '"GO plan. GO implement. CP. READY."')
        path.write_text(text + '| D1 | 2026-01-01 10:00 +01:00 | GO implement? | "GO implement, CP, READY" | owner |\n', encoding='utf-8')
        self.put(PLAN, plan_text('M4/P1').replace('Status: in_progress', 'Status: draft\nPrzebieg: demo-run'))
        self.put('.skillsync/runs/demo-run/checkpoints.md', '# x\n')
        before = self.snapshot()
        code, report = self.json('status', str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual(report['approvals'], [])
        code, page = self.json('dashboard', 'show', str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual([action['given'] for action in page['approvals']['actions'] if action.get('given')], [])
        self.assertIsNone(page['approvals']['last'])
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(list(self.root.rglob('approvals.jsonl')))


class StatusFields(Tree):
    def test_without_files_and_lines_nothing_is_added(self):
        """K9: no milestone file, a README, a release plan without release headings, a plan without the line: no key and no finding."""
        self.put('docs/plans/2026-01-01-a.md', '# A\n\nStatus: draft\n\n## Progress\n\n- [ ] S1 x\n')
        self.put('docs/milestones/README.md', '# Milestones\n')
        self.put('docs/releases.md', '# Wydania\n\n## Plan\n\nnic\n')
        _code, report = self.json('status', str(self.root))
        self.assertFalse(set(milestone_cli.STATUS_KEYS) & set(report))
        self.assertNotIn('milestone', report['plans'][0])
        self.assertFalse([line for line in report['findings'] if line.startswith('milestone[')])
        _code, page = self.json('dashboard', 'show', str(self.root))
        self.assertFalse(set(milestone_cli.STATUS_KEYS) & set(page))
        self.assertNotIn('milestone', page['plans'][0])
        self.assertNotIn('milestoneLine', page['plans'][0])

    def test_a_plan_with_the_line_in_a_checkout_without_files(self):
        """K9: `plans[].milestone`, the warning `milestone-unverified` in `findings` and `milestoneFindings`, no `milestones`; a stray file
        that enables nothing (`m1.md`, a release plan without release headings) adds no finding."""
        self.put(PLAN, plan_text())
        self.put('docs/milestones/m1.md', '# x\n')
        self.put('docs/releases.md', '# Wydania\n\n## Plan\n\nnic\n')
        _code, report = self.json('status', str(self.root))
        self.assertEqual(report['plans'][0]['milestone'], 'M2/P3')
        self.assertNotIn('milestones', report)
        self.assertNotIn('releases', report)
        self.assertEqual([item['code'] for item in report['milestoneFindings']], ['milestone-unverified'])
        self.assertTrue(any(line.startswith(f'milestone[milestone-unverified] {PLAN}:4: ') for line in report['findings']), report['findings'])
        _code, page = self.json('dashboard', 'show', str(self.root))
        self.assertEqual(page['plans'][0]['milestone'], 'M2/P3')
        self.assertEqual([item['code'] for item in page['milestoneFindings']], ['milestone-unverified'])
        self.assertNotIn('milestones', page)

    def test_fields_of_status_and_dashboard_show(self):
        self.example()
        self.put(PLAN, plan_text())
        code, report = self.json('status', str(self.root))
        self.assertEqual((code, report['status'], report['schema']), (0, 'PASS', 1))
        self.assertEqual(report['plans'][0]['milestone'], 'M2/P3')
        self.assertEqual([row['id'] for row in report['milestones']], ['M1', 'M2', 'M3', 'M4'])
        for row in report['milestones']:
            self.assertEqual(set(row), ROW_KEYS)
            for issue in row['issues']:
                self.assertEqual(set(issue), ISSUE_KEYS)
        self.assertEqual([row['version'] for row in report['releases']], ['2.0.0', '2.1.0', '2.2.0'])
        self.assertEqual(report['milestoneFindings'], [])
        package = self.package(self.row(report, 'M2'), 'P3')
        self.assertEqual(package['blockedBy'], [{'code': 'has-plan', 'ref': 'P3', 'path': PLAN}])
        code, page = self.json('dashboard', 'show', str(self.root))
        self.assertEqual(code, 0)
        self.assertEqual(page['milestones'], report['milestones'])
        self.assertEqual(page['releases'], report['releases'])
        self.assertEqual(page['plans'][0]['milestone'], 'M2/P3')
        self.assertNotIn('milestoneLine', page['plans'][0])

    def test_unknown_and_repeated_plan_links_warn_in_status(self):
        """K4."""
        self.example()
        self.put('docs/plans/2026-01-01-a.md', plan_text('M2/P4'))
        self.put('docs/plans/2026-01-02-b.md', plan_text('M2/P4'))
        self.put('docs/plans/2026-01-03-c.md', plan_text('M9/P1'))
        self.put('docs/plans/2026-01-04-d.md', plan_text('M2/P77'))
        self.put('docs/plans/2026-01-05-e.md', plan_text('M2/P4', 'archived'))
        _code, report = self.json('status', str(self.root))
        codes = sorted((item['code'], item['path']) for item in report['milestoneFindings'])
        self.assertEqual(codes, [('duplicate-plan-link', 'docs/plans/2026-01-01-a.md'), ('duplicate-plan-link', 'docs/plans/2026-01-02-b.md'),
                                 ('unknown-plan-link', 'docs/plans/2026-01-03-c.md'), ('unknown-plan-link', 'docs/plans/2026-01-04-d.md')])
        self.assertEqual(report['status'], 'PASS')
        prefixed = [line for line in report['findings'] if line.startswith('milestone[')]
        self.assertEqual(len(prefixed), 4)
        self.assertTrue(all(line.split('] ', 1)[1].split(':')[0].startswith('docs/plans/') for line in prefixed))

    def test_an_error_in_a_milestone_file_is_a_finding_and_status_passes(self):
        self.files(base.doc(1).replace('Status: planned', 'Status: someday'))
        code, report = self.json('status', str(self.root))
        self.assertEqual((code, report['status']), (0, 'PASS'))
        self.assertIn('unknown-status', {item['code'] for item in report['milestoneFindings']})
        self.assertTrue(any(line.startswith('milestone[unknown-status] docs/milestones/M1-demo.md:3: ') for line in report['findings']))
        self.assertEqual(report['milestones'][0]['ready'], False)

    def test_an_exception_of_the_milestones_never_breaks_status(self):
        self.example()
        self.put(PLAN, plan_text())
        with unittest.mock.patch.object(milestone_cli, 'collect', side_effect=RuntimeError('boom')):
            report = status.project_status(self.root, {})
            page = dashboard.build_status(self.root, manifest={})
        self.assertEqual(report['status'], 'PASS')
        self.assertFalse(set(milestone_cli.STATUS_KEYS) & set(report))
        self.assertEqual([line for line in report['findings'] if 'Milestones unreadable' in line],
                         ['Milestones unreadable (RuntimeError): the milestone fields are left out'])
        self.assertEqual(report['plans'][0]['milestone'], 'M2/P3')
        self.assertFalse(set(milestone_cli.STATUS_KEYS) & set(page))
        with unittest.mock.patch.object(milestone_cli, 'plan_link', side_effect=RuntimeError('boom')):
            report = status.project_status(self.root, {})
        self.assertEqual(report['status'], 'PASS')
        self.assertNotIn('milestone', report['plans'][0])

    def test_status_runs_no_git_and_reads_no_frd(self):
        self.example()
        self.put('docs/frd/a.md', 'FRD\n')
        path = self.root / 'docs' / 'milestones' / 'M4-pomoc.md'
        path.write_text(path.read_text(encoding='utf-8').replace('Source: brief', 'Source: FRD docs/frd/a.md @ ' + 'ab' * 20), encoding='utf-8')
        opened = []
        real = ms.read_project_file

        def reading(root, relative, *args, **kwargs):
            opened.append(relative)
            return real(root, relative, *args, **kwargs)

        with unittest.mock.patch.object(subprocess, 'Popen', side_effect=AssertionError('git in status')), \
                unittest.mock.patch.object(ms, 'read_project_file', side_effect=reading):
            fields, lines = milestone_cli.status_fields(self.root, [])
        self.assertEqual(len(fields['milestones']), 4)
        self.assertNotIn('docs/frd/a.md', opened)
        self.assertFalse([line for line in lines if 'source-' in line])
        _code, check = self.milestone('check')
        self.assertIn('source-changed', {item['code'] for item in check['findings']})

    def test_the_total_limit_applies_to_status_and_not_to_the_commands(self):
        self.example()
        with unittest.mock.patch.object(ms, 'STATUS_TOTAL_BYTES', 1500):
            fields, _lines = milestone_cli.status_fields(self.root, [])
        skipped = {item['path'] for item in fields['milestoneFindings'] if item['code'] == 'file-skipped'}
        self.assertTrue(skipped)
        _code, check = self.milestone('check')
        self.assertNotIn('file-skipped', {item['code'] for item in check['findings']})


class Masking(unittest.TestCase):
    def test_mask_equals_redact(self):
        secret = 'env-' + 'masked-value-' + '42'
        value = {'a': [secret, 'pass' + 'word=Zmyslone1', {'titleHtml': f'<p>{secret}</p>', secret: ('x', secret)}], 'n': 1, 'none': None}
        with unittest.mock.patch.dict(os.environ, {'DEMO_TOKEN': secret}):
            self.assertEqual(milestone_cli.mask(value), redact(value))
            self.assertNotIn(secret, json.dumps(milestone_cli.mask(value)))

    def test_link_target_and_plan_link(self):
        self.assertEqual(milestone_cli.link_target('`M2/P3` (widok)'), 'M2/P3')
        self.assertIsNone(milestone_cli.link_target('M2'))
        self.assertEqual(milestone_cli.plan_link('# P\n\nMilestone: M1/P2\n\n## A\nMilestone: M3/P4\n'), ('M1/P2', 3))
        self.assertIsNone(milestone_cli.plan_link('# P\n\n## A\nMilestone: M3/P4\n'))
        self.assertIsNone(milestone_cli.plan_link('# P\n\n```\nMilestone: M3/P4\n```\n'))


class Timing(Tree):
    """Spec (`skillsync status` i strona statusu): on a fixture at the total limit the milestone part takes under 1.0 s and the whole
    `skillsync status` under 2.0 s (both multiplied by `time_scale.scaled`: 1.0-3.0 from a measurement of the machine). Both thresholds are asserted on a Linux station (no `CI`), only the whole `status` in CI on Linux; other
    systems print the times without an assertion. The fixture: 200 files, 4 MiB together, mostly prose with tables, and 16 worktrees with 20
    plans each (generated here)."""
    PART, WHOLE = 1.0, 2.0
    WORKTREES, PLANS = 16, 20

    def worktrees(self):
        """A main checkout and 16 worktrees written as git writes them, each with the same 20 plans of packages."""
        self.put('.git/HEAD', 'ref: refs/heads/main\n')
        self.put('.git/config', '[core]\n\tbare = false\n')
        directories = [self.root]
        for number in range(self.WORKTREES):
            name = f'tree-{number:02d}'
            target, entry = descend(self.base, name), descend(self.root, f'.git/worktrees/{name}')
            target.mkdir()
            self.put(f'.git/worktrees/{name}/gitdir', f'{target / ".git"}\n')
            self.put(f'.git/worktrees/{name}/commondir', '../..\n')
            (target / '.git').write_text(f'gitdir: {entry}\n', encoding='utf-8')
            directories.append(target)
        for directory in directories:
            descend(directory, 'docs/plans').mkdir(parents=True, exist_ok=True)
            for number in range(1, self.PLANS + 1):
                descend(directory, f'docs/plans/2026-01-01-p{number:02d}.md').write_text(
                    plan_text(f'M{number}/P2').replace('Status: in_progress', f'Status: in_progress\nPrzebieg: run-{number}'), encoding='utf-8')

    def fixture(self):
        self.worktrees()
        names = [f'1.{number}' for number in range(30)]
        self.put('docs/releases.md', '# R\n' + ''.join(f'## Release {version}\nStatus: planned\n\nOpis {version}.\n' for version in names))
        texts = {}
        for number in range(1, 200):
            packages = [(f'P{k}', names[number % 30], f'P{k - 1}' if k > 1 else '', base.RECEIVED if k % 2 else '') for k in range(1, 9)]
            texts[number] = base.doc(number, status='in_progress' if number == 1 else 'planned', depends=f'M{number - 1}' if number > 1 else '-',
                                     releases=names[number % 30], packages=packages, requirements=[(f'W{k}', f'P{k}', 't') for k in range(1, 9)],
                                     gates=[(f'B{k}', f'P{k}', 'D1') for k in range(1, 5)], decisions=[f'D{k}' for k in range(1, 11)])
        used = sum(len(text.encode('utf-8')) for text in texts.values()) + (self.root / 'docs' / 'releases.md').stat().st_size
        pad = (ms.STATUS_TOTAL_BYTES - 1024 - used) // len(texts)
        for number, text in texts.items():
            self.put(f'docs/milestones/M{number}-demo.md', text + '\n## Ryzyki\n\n' + ('Lorem ipsum dolor sit amet. ' * (pad // 28)))
        total = sum(path.stat().st_size for path in (self.root / 'docs').rglob('*.md') if path.parent.name != 'plans')
        self.assertGreater(total, ms.STATUS_TOTAL_BYTES - 64 * 1024)
        self.assertLessEqual(total, ms.STATUS_TOTAL_BYTES)

    def test_time_at_the_total_limit(self):
        self.fixture()
        started = time.monotonic()
        fields, _lines = milestone_cli.status_fields(self.root, [])
        milestone_cli.mask(fields)
        part = time.monotonic() - started
        self.assertEqual(len(fields['milestones']), 199)
        self.assertFalse([item for item in fields['milestoneFindings'] if item['code'] == 'file-skipped'])
        blocked = self.package(next(row for row in fields['milestones'] if row['id'] == 'M1'), 'P2')['blockedBy']
        self.assertIn('has-plan', [item['code'] for item in blocked])
        started = time.monotonic()
        code, out, err = self.cli('status', str(self.root))
        whole = time.monotonic() - started
        self.assertEqual(code, 0, err)
        self.assertIn('milestones', json.loads(out))
        sys.stderr.write(f'\n[milestone timing] part {part:.3f} s, whole status {whole:.3f} s ({platform.system()}, CI={bool(os.environ.get("CI"))})\n')
        if platform.system() == 'Linux':   # the time limits only; the content of the status is checked above on every system
            self.assertLess(whole, scaled(self.WHOLE), 'the whole `skillsync status`')
            if not os.environ.get('CI'):
                self.assertLess(part, scaled(self.PART), 'the milestone part of `status`')


if __name__ == '__main__':
    unittest.main()
