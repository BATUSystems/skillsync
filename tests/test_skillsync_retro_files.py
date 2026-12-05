"""KNOWPRUNE P5: warning of `checkpoint --final` about missing retrospective files (K12) and the advice of `test-run` about the adapter of `node` (K15)."""
import argparse
import contextlib
import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_skillsync_test_run import Base  # noqa: E402
from test_skillsync_workflow import WorkflowFixture  # noqa: E402
from tests import tmp_paths  # noqa: E402
from skillsync_workflow.testing import test_events as ev, test_run  # noqa: E402

MISSING = 'retro-files-missing:'
FACTS = '## procedure\n\n- [review-rounds] two rounds (source: step P1; target: none)\n'
REVIEW = 'Retro: sygnały 2, propozycje 1\n'
NONE = 'Retro: sygnały 0, propozycje 0\n'


class RetroFilesWarning(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.write('tracked.txt', 'baseline')
        self.init_git()
        self.write('.skillsync/evidence/result.log', 'Ran 1 test\nOK\n')

    def checkpoint(self, step, evidence='.skillsync/evidence/result.log', *extra, run='task'):
        return self.report('checkpoint', '--run-id', run, '--step', step, '--status', 'PASS', '--next', 'n',
                           '--evidence', evidence, *extra)

    def final(self, run='task'):
        report = self.checkpoint('closing', '.skillsync/evidence/result.log', '--final', run=run)
        self.assertEqual(report['status'], 'PASS')
        stored = json.loads(tmp_paths.descend(self.root, f'.skillsync/runs/{run}.json').read_text(encoding='utf-8'))
        self.assertTrue(stored['checkpoints'][-1]['final'])
        return [w for w in report.get('warnings', []) if w.startswith(MISSING)]

    def run_file(self, name, text='{}', run='task'):
        self.write(f'.skillsync/runs/{run}/{name}', text)
        return f'.skillsync/runs/{run}/{name}'

    def test_review_as_evidence_without_the_files_warns_and_names_both(self):
        for name in ('retro-review.md', 'retro-review-2.md'):
            with self.subTest(name):
                run = name[:-3]
                self.checkpoint('retro-quality', self.run_file(name, REVIEW, run=run), run=run)
                [warning] = self.final(run)
                self.assertIn(f'.skillsync/runs/{run}/', warning)
                self.assertIn('retro-signals.json', warning)
                self.assertIn('retro-decisions.json', warning)

    def test_facts_with_a_group_heading_warn(self):
        for index, text in enumerate((FACTS, '﻿## correction\r\n\r\n- x\r\n', 'intro\n## docs\n', '## question  \n')):
            with self.subTest(index):
                run = f'facts{index}'
                self.checkpoint('retro-quality', self.run_file('retro-facts.md', text, run=run), run=run)
                self.assertEqual(len(self.final(run)), 1)

    def test_one_missing_file_is_named_alone(self):
        for present, absent in (('retro-signals.json', 'retro-decisions.json'), ('retro-decisions.json', 'retro-signals.json')):
            with self.subTest(present):
                run = present[6:-5]
                self.checkpoint('retro-quality', self.run_file('retro-review.md', REVIEW, run=run), run=run)
                self.run_file(present, run=run)
                [warning] = self.final(run)
                self.assertIn(absent, warning)
                self.assertNotIn(present, warning)

    def test_both_files_present_give_no_warning(self):
        self.checkpoint('retro-quality', self.run_file('retro-review.md', REVIEW))
        self.run_file('retro-facts.md', FACTS)
        self.run_file('retro-signals.json')
        self.run_file('retro-decisions.json')
        self.assertEqual(self.final(), [])

    def test_no_signals_give_no_warning(self):
        self.checkpoint('retro-quality', self.run_file('retro-facts.md', 'Brak sygnałów\n'))
        self.run_file('retro-facts-2.md', '## other\n### docs\ntext ## docs\n')
        self.assertEqual(self.final(), [])

    def test_undecidable_cases_give_no_warning(self):
        # no retrospective file at all, no run directory
        self.assertEqual(self.final('none'), [])
        # a review without the count in its header says nothing
        self.checkpoint('verify', self.run_file('retro-review.md', run='other'), run='other')
        self.assertEqual(self.final('other'), [])
        # the facts of another run are not read
        self.run_file('retro-facts.md', FACTS, run='neighbour')
        self.assertEqual(self.final('closed'), [])

    def test_unreadable_facts_do_not_raise_and_give_no_warning(self):
        (self.root / '.skillsync/runs/task/retro-facts.md').mkdir(parents=True)   # not a regular file
        self.run_file('retro-facts-2.md', '')
        (self.root / '.skillsync/runs/task/retro-facts-3.md').write_bytes(b'\xff\xfe\x00 not text')
        self.assertEqual(self.final(), [])

    def test_a_read_error_does_not_raise(self):
        from skillsync_workflow import runs
        self.run_file('retro-facts.md', FACTS)
        path = self.root / '.skillsync/runs/task.json'
        with mock.patch.object(runs, 'open', side_effect=PermissionError, create=True):
            self.assertEqual(runs._retro_file_warnings(path, 'task'), [])
        self.assertEqual(len(runs._retro_file_warnings(path, 'task')), 1)   # positive control


class RetroSignalCount(WorkflowFixture):
    """The number of signals decides, from `retro-signals.json` or the header of the review."""

    def warned(self, **files):
        from skillsync_workflow import runs
        self.counter = getattr(self, 'counter', 0) + 1
        run = f'case{self.counter}'
        for name, text in files.items():
            stem, suffix = name.rsplit('_', 1)
            self.write(f'.skillsync/runs/{run}/{stem.replace("_", "-")}.{suffix}', text)
        return runs._retro_file_warnings(tmp_paths.descend(self.root, f'.skillsync/runs/{run}.json'), run)

    def test_a_review_with_no_signals_gives_no_warning(self):
        for text in (NONE, '# Retro: signals 0, proposals 0\n', 'intro\n\n**Retro: sygnały 00, propozycje 0**\n'):
            with self.subTest(text=text):
                self.assertEqual(self.warned(retro_review_md=text), [])
                self.assertEqual(self.warned(retro_review_md=text, retro_facts_md=FACTS), [])

    def test_a_review_with_signals_warns_in_both_languages(self):
        for text in (REVIEW, '## Retro: signals 1, proposals 0\r\n', '\ufeffRetro: sygnały 10, propozycje 2\n'):
            with self.subTest(text=text):
                self.assertEqual(len(self.warned(retro_review_md=text)), 1)
        self.assertEqual(len(self.warned(retro_review_md=NONE, retro_review_2_md=REVIEW)), 1)

    def test_a_review_without_the_count_leaves_the_facts(self):
        self.assertEqual(self.warned(retro_review_md='# Retrospective\n'), [])
        self.assertEqual(len(self.warned(retro_review_md='# Retrospective\n', retro_facts_md=FACTS)), 1)

    def test_the_signals_file_decides_first(self):
        self.assertEqual(self.warned(retro_signals_json='{"signals": []}', retro_review_md=REVIEW, retro_facts_md=FACTS), [])
        [warning] = self.warned(retro_signals_json='{"signals": [{"id": "S1"}]}', retro_review_md=NONE)
        self.assertIn('retro-decisions.json', warning)
        for broken in ('not json', '[]', '{"signals": 0}', '[' * 100000):
            with self.subTest(broken=broken[:20]):
                self.assertEqual(len(self.warned(retro_signals_json=broken, retro_review_md=REVIEW)), 1)

    def test_a_linked_run_directory_is_not_read(self):
        from skillsync_workflow import runs
        self.assertEqual(len(self.warned(retro_review_md=REVIEW)), 1)   # positive control
        with mock.patch.object(runs.os.path, 'islink', lambda path: Path(path).name == 'case1'):
            self.assertEqual(runs._retro_file_warnings(self.root / '.skillsync' / 'runs' / 'case1.json', 'case1'), [])


class NodeAdvice(Base):
    """K15. The command is `node …` for the choice of the adapter, while the process that starts is Python (no Node and no shebang needed)."""

    def run_node(self, *command, script='pass', flags=()):
        argv = ['test-run', str(self.root), '--step', 'F1.1', *flags]
        parser = argparse.ArgumentParser()
        test_run.register(parser.add_subparsers())
        args = parser.parse_args(argv)
        args.command = list(command)
        self.runs = getattr(self, 'runs', 0) + 1
        out = io.StringIO()
        with mock.patch.dict('os.environ', self.env), \
                mock.patch.object(test_run, 'resolve_executable', return_value=[sys.executable, '-c', script]), \
                contextlib.redirect_stderr(out), contextlib.redirect_stdout(io.StringIO()):
            code = test_run._command(args)
        state = ev.read_attempt(tmp_paths.descend(self.root, f'.skillsync/runs/R1/tests/F1.1/{self.runs}.jsonl'))
        return code, state.end

    def blocked(self, *command, **kwargs):
        code, end = self.run_node(*command, **kwargs)
        self.assertEqual((code, end['status']), (2, 'BLOCKED'), end)
        self.assertTrue(end['reason'].startswith('Test count unknown; configure success_pattern for this runner'), end)
        return end['reason']

    def test_a_bare_script_gets_the_format_flags(self):
        reason = self.blocked('node', 'x.js')
        self.assertIn('--format tap', reason)
        self.assertIn('--format node-test', reason)

    def test_an_unsupported_reporter_gets_the_advice_to_replace_it(self):
        reason = self.blocked('node', '--test', '--test-reporter=dot')
        self.assertIn('replace the reporter with --test-reporter=spec or tap', reason)
        self.assertNotIn('--format', reason)

    def test_several_streams_get_the_advice_of_a_single_reporter(self):
        reason = self.blocked('node', '--test', '--test-reporter=spec', '--test-reporter=dot')
        self.assertIn('give a single --test-reporter=spec or tap', reason)

    def test_the_reason_is_unchanged_with_a_format_flag_or_a_chosen_adapter_or_another_tool(self):
        plain = 'Test count unknown; configure success_pattern for this runner'
        self.assertEqual(self.blocked('node', 'x.js', flags=('--format', 'none')), plain)
        self.assertEqual(self.blocked('node', 'x.js', flags=('--format', 'tap')), plain)
        self.assertEqual(self.blocked('node', '--test'), plain)   # node-test is chosen automatically
        self.assertEqual(self.blocked('make', 'check'), plain)

    def test_status_and_codes_of_other_results_are_unchanged(self):
        code, end = self.run_node('node', 'x.js', script='raise SystemExit(1)')
        self.assertEqual((code, end['status'], end.get('reason')), (1, 'FAIL', None))
        code, end = self.run_node('node', 'x.js', script="print('Ran 2 tests in 0.01s'); print('OK')")
        self.assertEqual((code, end['status'], end.get('reason')), (0, 'PASS', None))
        code, end = self.run_node('node', 'x.js', flags=('--allow-no-count', 'a build script'))
        self.assertEqual((code, end['status'], end.get('reason')), (0, 'PASS', None))


if __name__ == '__main__':
    unittest.main()
