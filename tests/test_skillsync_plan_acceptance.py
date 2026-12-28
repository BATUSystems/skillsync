"""`needsHuman: acceptance` of `skillsync status` (S33): a closed plan with the human acceptance step waits for the closing consent word
of its delivery mode (`READY` in `pr`, `CP` in `direct`), recorded in the run's `approvals.jsonl` (its sha is a commit where the plan is `done`). Every plan of an active run (its run directory exists)
waits on its own; the plan text never ends the wait.

CORE-CLOSURE-APPROVED (K1): an `approved` plan with every Progress item checked and a step other than act I/II needs `closure` or
`pull_request`."""
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skillsync_workflow import status  # noqa: E402
import sys as _sys_tmp_paths  # noqa: E402
from pathlib import Path as _Path_tmp_paths  # noqa: E402
_sys_tmp_paths.path.insert(0, str(_Path_tmp_paths(__file__).resolve().parent))  # noqa: E402
from tmp_paths import child  # noqa: E402

GIT_ENV = {'GIT_AUTHOR_NAME': 'T', 'GIT_AUTHOR_EMAIL': 't@example.test', 'GIT_COMMITTER_NAME': 'T',
           'GIT_COMMITTER_EMAIL': 't@example.test', 'GIT_CONFIG_GLOBAL': os.devnull, 'GIT_CONFIG_SYSTEM': os.devnull}


def plan(status_word='done', steps=None, run='ACC-1', extra=''):
    steps = steps if steps is not None else ['- [x] F1.1 Kod', '- [x] F4.3 Odbiór przez człowieka (lista kontrolna, pokrycie)', '- [x] F4.4 Zamknięcie przebiegu']
    return f'# Plan: demo\n\nStatus: {status_word}\nPrzebieg: {run}\n\n## Cel\nx\n{extra}\n## Progress\n' + '\n'.join(steps) + '\n'


class AcceptanceSignal(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'docs/plans').mkdir(parents=True)
        self.git('init', '-q', '-b', 'work')
        self.commit('first')

    def git(self, *args):
        result = subprocess.run(['git', *args], cwd=self.root, capture_output=True, text=True, env={**os.environ, **GIT_ENV})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def commit(self, name):
        (child(self.root, f'{name}.txt')).write_text(name, encoding='utf-8')
        self.git('add', '.')
        self.git('commit', '-q', '-m', name)
        return self.git('rev-parse', 'HEAD')

    def write_plan(self, text, name='2026-11-15-demo.md', run='ACC-1'):
        (child(self.root / 'docs/plans', name)).write_text(text, encoding='utf-8')
        if run:
            (child(self.root / '.skillsync/runs', run)).mkdir(parents=True, exist_ok=True)   # the run is active in this worktree
        self.git('add', 'docs')
        self.git('commit', '-q', '--allow-empty', '-m', f'plan {name}')   # an entry counts only for a commit that holds the plan as done

    def approve(self, word, sha, run='ACC-1'):
        directory = child(self.root / '.skillsync/runs', run)
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / 'approvals.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps({'schema': 1, 'at': '2026-11-15T16:00:00Z', 'word': word, 'sha': sha, 'by': 'x', 'source': 'cli'}) + '\n')

    def needs(self, mode=None):
        manifest = {'delivery': {'mode': mode, 'base': 'main'}} if mode else {}
        (record,) = status.project_status(self.root, manifest)['plans']
        return record['needsHuman']

    def test_a_closed_plan_with_the_acceptance_step_waits_for_the_closing_word_in_both_modes(self):
        self.write_plan(plan())
        for mode in ('pr', 'direct', None):   # no `delivery:` = `pr`
            with self.subTest(mode=mode):
                self.assertEqual(self.needs(mode), ['acceptance'])

    def test_only_the_closing_word_of_the_mode_ends_the_wait(self):
        self.write_plan(plan())
        head = self.git('rev-parse', 'HEAD')
        self.approve('CP', head)
        self.assertEqual(self.needs('pr'), ['acceptance'])       # CP is not the closing word of `pr`
        self.assertEqual(self.needs('direct'), [])
        self.approve('READY', head)
        self.assertEqual(self.needs('pr'), [])
        self.assertEqual(self.needs(), [])

    def test_a_new_head_does_not_light_a_finished_plan_again(self):
        self.write_plan(plan())
        self.approve('READY', self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.needs('pr'), [])
        self.commit('later')
        self.assertEqual(self.needs('pr'), [])

    def test_direct_cp_given_before_the_plan_was_closed_closes_nothing(self):
        self.write_plan(plan('in_progress', steps=['- [x] F1.1 Kod', '- [ ] F4.3 Odbiór', '- [ ] F4.4 Zamknięcie']))
        self.approve('CP', self.git('rev-parse', 'HEAD'))                  # CP is said many times during a run
        self.write_plan(plan())                                            # the plan is closed later
        self.assertEqual(self.needs('direct'), ['acceptance'])

    def test_direct_cp_on_the_commit_where_the_plan_is_done_closes_it_and_a_later_commit_does_not_light_it(self):
        self.write_plan(plan('in_progress', steps=['- [x] F1.1 Kod', '- [ ] F4.3 Odbiór', '- [ ] F4.4 Zamknięcie']))
        self.write_plan(plan())
        self.approve('CP', self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.needs('direct'), [])
        self.commit('later')
        self.assertEqual(self.needs('direct'), [])

    def test_a_plan_reopened_and_closed_again_after_the_word_waits_for_a_new_word(self):
        self.write_plan(plan())
        self.approve('CP', self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.needs('direct'), [])
        self.write_plan(plan('in_progress', steps=['- [x] F1.1 Kod', '- [ ] F4.3 Odbiór', '- [ ] F4.4 Zamknięcie']))   # notes from the acceptance
        self.write_plan(plan())                                                                                    # closed the second time
        self.assertEqual(self.needs('direct'), ['acceptance'])
        self.approve('CP', self.git('rev-parse', 'HEAD'))                                                           # a new word closes it again
        self.assertEqual(self.needs('direct'), [])

    def test_a_reopening_in_the_history_between_two_commits_is_noticed(self):
        self.write_plan(plan())
        self.approve('READY', self.git('rev-parse', 'HEAD'))
        self.write_plan(plan('in_progress'))
        self.write_plan(plan('done'))
        self.commit('later')
        self.assertEqual(self.needs('pr'), ['acceptance'])

    def test_the_word_status_in_the_body_and_an_edited_header_text_do_not_reopen_the_plan(self):
        self.write_plan(plan(extra='The status of the work is described below; status quo stays.\n'))
        self.approve('READY', self.git('rev-parse', 'HEAD'))
        self.write_plan(plan('done (edited note)', extra='The status of the work changed its wording; the header word stays done.\n'))
        self.write_plan(plan(extra='A third wording of the status paragraph.\n'))
        self.assertEqual(self.needs('pr'), [])

    def test_a_failing_history_check_closes_nothing(self):
        self.write_plan(plan())
        self.approve('READY', self.git('rev-parse', 'HEAD'))
        real = subprocess.run

        def fail_log(command, *args, **kwargs):
            if 'log' in command:
                raise OSError('git is gone')
            return real(command, *args, **kwargs)
        with mock.patch.object(status.subprocess, 'run', fail_log):
            self.assertEqual(self.needs('pr'), ['acceptance'])

    def test_at_most_two_git_calls_per_plan(self):
        self.write_plan(plan())
        self.approve('READY', self.git('rev-parse', 'HEAD'))
        real, calls = subprocess.run, []

        def counting(command, *args, **kwargs):
            calls.append(command)
            return real(command, *args, **kwargs)
        with mock.patch.object(status.subprocess, 'run', counting):
            self.assertEqual(self.needs('pr'), [])
        self.assertEqual(len([c for c in calls if c[0] == 'git']), 2)

    def test_a_status_line_in_the_body_never_reopens_the_plan(self):
        self.write_plan(plan())
        self.approve('READY', self.git('rev-parse', 'HEAD'))
        self.write_plan(plan(extra='\n' * 40 + 'Status: PASS\n- Status: BLOCKED\n> Status: draft\n'))
        self.assertEqual(self.needs('pr'), [])
        self.write_plan(plan(extra='\n' * 40))                                     # removing such lines is no reopening either
        self.assertEqual(self.needs('pr'), [])

    def test_other_header_forms_of_a_reopening_are_noticed(self):
        for reopened in ('**Status:** in_progress', '- Status: draft', '> Status: in_progress'):
            with self.subTest(reopened=reopened):
                self.write_plan(plan())
                self.approve('READY', self.git('rev-parse', 'HEAD'))
                self.write_plan(plan().replace('Status: done', reopened, 1))
                self.write_plan(plan())
                self.assertEqual(self.needs('pr'), ['acceptance'])
                self.write_plan(plan('draft'))     # leave the file reopened for the next form; the entry stays stale
                self.write_plan(plan())
                self.git('commit', '-q', '--allow-empty', '-m', 'x')

    def test_a_failing_git_log_with_a_nonzero_exit_closes_nothing(self):
        self.write_plan(plan())
        self.approve('READY', self.git('rev-parse', 'HEAD'))
        real = subprocess.run

        def broken(command, *args, **kwargs):
            if 'log' in command:
                return subprocess.CompletedProcess(command, 128, b'', b'fatal')
            return real(command, *args, **kwargs)
        with mock.patch.object(status.subprocess, 'run', broken):
            self.assertEqual(self.needs('pr'), ['acceptance'])

    def test_an_entry_on_a_commit_outside_the_history_of_head_closes_nothing(self):
        self.write_plan(plan('in_progress'))
        self.write_plan(plan())
        sha = self.git('rev-parse', 'HEAD')
        self.git('reset', '-q', '--hard', 'HEAD~1')
        self.commit('other')                                                       # another history (a rebuilt commit would get the same sha)
        self.write_plan(plan())                                                    # the same plan rebuilt on top of it
        self.approve('READY', sha)
        self.assertEqual(self.needs('pr'), ['acceptance'])

    def test_several_lines_of_the_same_word_in_the_run_still_cost_two_git_calls(self):
        self.write_plan(plan())
        sha = self.git('rev-parse', 'HEAD')
        for _ in range(5):
            self.approve('CP', sha)
        real, calls = subprocess.run, []

        def counting(command, *args, **kwargs):
            calls.append(command)
            return real(command, *args, **kwargs)
        with mock.patch.object(status.subprocess, 'run', counting):
            self.assertEqual(self.needs('direct'), [])
        self.assertEqual(len([c for c in calls if c[0] == 'git']), 2)

    def test_the_history_check_refuses_a_junk_sha_without_calling_git(self):
        self.write_plan(plan())
        with mock.patch.object(status.subprocess, 'run', side_effect=AssertionError('git must not run')):
            for sha in ('--help', '-p', '', 'not-a-sha', 'abc;rm', None, 123, 'HEAD', 'f' * 7 + '\n--output=x'):
                with self.subTest(sha=sha):
                    self.assertFalse(status._plan_status_kept_since(self.root, sha, 'docs/plans/2026-11-15-demo.md'))
        self.assertFalse(status._plan_status_kept_since(None, 'abcdef1', 'docs/plans/x.md'))

    def test_a_sha_outside_the_repo_or_junk_closes_nothing(self):
        self.write_plan(plan())
        for sha in ('f' * 40, 'abcdef1', 'not-a-sha', '', '--help'):
            with self.subTest(sha=sha):
                self.approve('READY', sha)
                self.assertEqual(self.needs('pr'), ['acceptance'])

    def test_pr_ready_on_the_done_commit_still_closes(self):
        self.write_plan(plan())
        self.approve('READY', self.git('rev-parse', 'HEAD'))
        self.assertEqual(self.needs('pr'), [])

    def test_an_entry_of_another_run_does_not_count(self):
        self.write_plan(plan())
        self.approve('READY', self.git('rev-parse', 'HEAD'), run='OTHER')
        self.assertEqual(self.needs('pr'), ['acceptance'])

    def test_the_checkbox_and_a_line_in_the_plan_never_end_the_wait(self):
        for steps in (['- [x] F4.3 Odbiór'], ['- [ ] F4.3 Odbiór']):
            with self.subTest(steps=steps):
                self.write_plan(plan(steps=steps, extra='\nODBIÓR OK\n- ODBIÓR OK\n'))
                self.assertEqual(self.needs('pr'), ['acceptance'])

    def test_plans_without_the_step_or_not_closed_have_no_signal(self):
        self.write_plan(plan(steps=['- [x] F1.1 Kod', '- [x] F1.2 Zamknięcie']))
        self.assertEqual(self.needs('pr'), [])                    # no acceptance step: as before (K12)
        for word in ('draft', 'approved', 'archived'):
            self.write_plan(plan(word))
            self.assertNotIn('acceptance', self.needs('pr'), word)
        self.write_plan(plan('in_progress'))
        self.assertEqual(self.needs('pr'), ['closure'])           # all steps checked, not closed: `closure`, never both

    def by_name(self, mode=None):
        manifest = {'delivery': {'mode': mode, 'base': 'main'}} if mode else {}
        return {Path(item['path']).name: item['needsHuman'] for item in status.project_status(self.root, manifest)['plans']}

    def test_every_plan_of_an_active_run_waits_on_its_own_even_with_the_same_date(self):
        self.write_plan(plan(run='A-1'), '2026-11-15-a.md', 'A-1')
        self.write_plan(plan(run='B-1'), '2026-11-15-b.md', 'B-1')
        self.assertEqual(self.by_name('pr'), {'2026-11-15-a.md': ['acceptance'], '2026-11-15-b.md': ['acceptance']})
        self.approve('READY', self.git('rev-parse', 'HEAD'), run='B-1')
        self.assertEqual(self.by_name('pr'), {'2026-11-15-a.md': ['acceptance'], '2026-11-15-b.md': []})

    def test_a_plan_without_a_date_in_the_name_is_judged_by_its_own_run(self):
        self.write_plan(plan(run='A-1'), 'bez-daty.md', 'A-1')
        self.write_plan(plan(run='B-1'), '2026-11-15-b.md', 'B-1')
        self.approve('READY', self.git('rev-parse', 'HEAD'), run='B-1')
        self.assertEqual(self.by_name('pr'), {'bez-daty.md': ['acceptance'], '2026-11-15-b.md': []})

    def test_an_older_finished_plan_stays_quiet_next_to_newer_work(self):
        self.write_plan(plan(run='OLD-1'), '2026-10-01-old.md', 'OLD-1')
        self.approve('READY', self.git('rev-parse', 'HEAD'), run='OLD-1')
        self.write_plan(plan('in_progress', steps=['- [x] F1.1 Kod', '- [ ] F1.2 Dalej'], run='NEW-1'), '2026-11-15-new.md', 'NEW-1')
        self.commit('new work')
        self.assertEqual(self.by_name('pr'), {'2026-10-01-old.md': [], '2026-11-15-new.md': []})
        self.write_plan(plan(steps=['- [x] F1.1 Kod', '- [x] F1.2 Zamknięcie'], run='NEW-1'), '2026-11-15-new.md', 'NEW-1')
        self.commit('new work 2')
        self.assertEqual(self.by_name('pr'), {'2026-10-01-old.md': [], '2026-11-15-new.md': []})   # no acceptance step: no signal

    def test_a_plan_whose_run_directory_is_gone_is_history(self):
        self.write_plan(plan(run='GONE-1'), '2026-10-01-gone.md', None)
        self.assertEqual(self.by_name('pr'), {'2026-10-01-gone.md': []})

    def test_an_archived_plan_has_no_signal(self):
        self.write_plan(plan('archived', run='ARC-1'), '2026-09-01-arc.md', 'ARC-1')
        self.assertEqual(self.by_name('pr'), {'2026-09-01-arc.md': []})

    def test_an_invalid_delivery_mode_or_a_missing_run_line_gives_no_signal(self):
        self.write_plan(plan())
        self.assertEqual(self.needs('nonsense'), [])
        self.write_plan(plan().replace('Przebieg: ACC-1\n', ''))
        self.assertEqual(self.needs('pr'), [])


class AcceptanceByPlanState(unittest.TestCase):
    """K13: in a repository that ignores docs/plans (`specs.tracked: false`) the git history says nothing, so the closing entry
    carries `planState: done`; with `tracked: true` git decides as before."""
    UNTRACKED = {'workflow': {'specs': {'tracked': False}}, 'delivery': {'mode': 'direct', 'base': 'main'}}
    TRACKED = {'workflow': {'specs': {'tracked': True}}, 'delivery': {'mode': 'direct', 'base': 'main'}}

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'docs/plans').mkdir(parents=True)
        self.git('init', '-q', '-b', 'work')
        (self.root / 'first.txt').write_text('first', encoding='utf-8')
        self.git('add', 'first.txt')
        self.git('commit', '-q', '-m', 'first')

    def git(self, *args):
        result = subprocess.run(['git', *args], cwd=self.root, capture_output=True, text=True, env={**os.environ, **GIT_ENV})
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def write_plan(self, text, name='2026-11-15-demo.md', run='ACC-1'):
        (child(self.root / 'docs/plans', name)).write_text(text, encoding='utf-8')   # not committed: the plan is outside git
        (child(self.root / '.skillsync/runs', run)).mkdir(parents=True, exist_ok=True)

    def approve_state(self, word='CP', state=None, sha=None, at='2026-11-15T16:00:00Z'):
        item = {'schema': 1, 'at': at, 'word': word, 'sha': sha or self.git('rev-parse', 'HEAD'), 'by': 'x', 'source': 'cli'}
        if state:
            item['planState'] = state
        with (self.root / '.skillsync/runs/ACC-1/approvals.jsonl').open('a', encoding='utf-8') as stream:
            stream.write(json.dumps(item) + '\n')

    def pending(self, manifest):
        (record,) = status.project_status(self.root, manifest)['plans']
        return record['needsHuman']

    def test_untracked_cp_in_progress_then_closing_without_a_commit_then_cp_closes_the_receipt(self):
        self.write_plan(plan('in_progress', steps=['- [x] F1.1 Kod', '- [ ] F4.3 Odbiór']))
        self.approve_state(state='in_progress')
        self.write_plan(plan())                                                      # closed, nothing committed
        self.assertEqual(self.pending(self.UNTRACKED), ['acceptance'])
        self.approve_state(state='done', at='2026-11-15T17:00:00Z')                    # the same HEAD, a new word
        self.assertEqual(self.pending(self.UNTRACKED), [])

    def test_untracked_a_cp_given_in_progress_does_not_close_the_receipt(self):
        self.write_plan(plan())
        self.approve_state(state='in_progress')
        self.assertEqual(self.pending(self.UNTRACKED), ['acceptance'])

    def test_untracked_an_entry_without_the_field_closes_nothing(self):
        self.write_plan(plan())
        self.approve_state()
        self.assertEqual(self.pending(self.UNTRACKED), ['acceptance'])

    def test_untracked_the_last_entry_per_run_and_word_decides(self):
        self.write_plan(plan())
        self.approve_state(state='done')
        self.assertEqual(self.pending(self.UNTRACKED), [])
        self.approve_state(state='in_progress', sha='d' * 40, at='2026-11-15T18:00:00Z')   # a later CP replaces the closing one
        self.assertEqual(self.pending(self.UNTRACKED), ['acceptance'])

    def test_untracked_a_changed_oddanie_line_does_not_open_the_receipt_again(self):
        self.write_plan(plan())
        self.approve_state(state='done')
        self.write_plan(plan(extra='Oddanie: main\n'))
        self.assertEqual(self.pending(self.UNTRACKED), [])

    def test_tracked_the_plan_state_alone_closes_nothing_git_decides(self):
        self.write_plan(plan())                                                      # outside git: `git show` finds no plan
        self.approve_state(state='done')
        self.assertEqual(self.pending(self.TRACKED), ['acceptance'])
        self.git('add', 'docs')
        self.git('commit', '-q', '-m', 'plan done')
        self.approve_state(state='done', sha=self.git('rev-parse', 'HEAD'), at='2026-11-15T17:00:00Z')
        self.assertEqual(self.pending(self.TRACKED), [])

    def test_untracked_end_to_end_cp_in_progress_closing_cp_duplicate_and_the_button(self):
        from skillsync_workflow.dashboard import core as dashboard
        self.write_plan(plan('in_progress', steps=['- [x] F1.1 Kod', '- [ ] F4.3 Odbiór']))
        head = self.git('rev-parse', 'HEAD')
        first = status.record_approval(self.root, 'CP', 'ACC-1', sha=head, by='u')
        self.assertEqual((first['status'], first['entry']['planState']), ('PASS', 'in_progress'))
        self.write_plan(plan())                                                      # closed without a commit: the same HEAD
        self.assertEqual(self.pending(self.UNTRACKED), ['acceptance'], 'negative: no new consent yet')
        words = [{'word': 'CP', 'active': True, 'tip': 't', 'target': 'main'}]

        def button():
            log = dashboard.run_approvals(self.root, 'ACC-1')
            return dashboard.consent_buttons({'exists': False}, {'status': 'done', 'statusText': '', 'path': 'p'}, [], words, log, head, True,
                                             status.plan_state_for_run(self.root, 'ACC-1'), False)[-1]['state']
        self.assertEqual(button(), 'waiting', 'the consent from before the closing does not block the new one')
        second = status.record_approval(self.root, 'CP', 'ACC-1', sha=head, by='u')
        self.assertEqual((second['status'], second['entry']['planState']), ('PASS', 'done'))
        self.assertEqual(self.pending(self.UNTRACKED), [])
        self.assertEqual(button(), 'after')
        self.assertEqual(status.record_approval(self.root, 'CP', 'ACC-1', sha=head, by='u')['status'], 'BLOCKED')
        self.assertEqual(button(), 'after')

    def test_untracked_an_entry_without_the_field_does_not_give_after_for_a_done_plan(self):
        from skillsync_workflow.dashboard import core as dashboard
        self.write_plan(plan())
        head = self.git('rev-parse', 'HEAD')
        self.approve_state(sha=head)
        words = [{'word': 'CP', 'active': True, 'tip': 't', 'target': 'main'}]
        log = dashboard.run_approvals(self.root, 'ACC-1')
        buttons = dashboard.consent_buttons({'exists': False}, {'status': 'done', 'statusText': '', 'path': 'p'}, [], words, log, head, True,
                                            'done', False)
        self.assertEqual(buttons[-1]['state'], 'waiting')

    PR = {'workflow': {'specs': {'tracked': False}}, 'delivery': {'mode': 'pr', 'base': 'main'}}

    def test_untracked_an_entry_with_a_sha_that_is_not_a_commit_closes_nothing(self):
        self.write_plan(plan())
        self.approve_state(state='done', sha='a' * 40)
        self.assertEqual(self.pending(self.UNTRACKED), ['acceptance'], 'negative: no such commit')
        self.approve_state(state='done', at='2026-11-15T17:00:00Z')                    # the real HEAD
        self.assertEqual(self.pending(self.UNTRACKED), [])

    def test_untracked_pr_mode_closes_with_ready_not_with_cp(self):
        self.write_plan(plan())
        self.approve_state(word='CP', state='done')
        self.assertEqual(self.pending(self.PR), ['acceptance'])
        self.approve_state(word='READY', state='done', at='2026-11-15T17:00:00Z')
        self.assertEqual(self.pending(self.PR), [])

    def test_an_entry_with_a_null_plan_state_closes_nothing(self):
        self.write_plan(plan())
        head = self.git('rev-parse', 'HEAD')
        line = {'schema': 1, 'at': '2026-11-15T16:00:00Z', 'word': 'CP', 'sha': head, 'by': 'x', 'source': 'cli', 'planState': None}
        (self.root / '.skillsync/runs/ACC-1/approvals.jsonl').write_text(json.dumps(line) + '\n', encoding='utf-8')
        self.assertEqual(self.pending(self.UNTRACKED), ['acceptance'])

    def test_tracked_none_is_decided_by_git_like_true(self):
        self.write_plan(plan())
        self.approve_state(state='done')
        text = (self.root / 'docs/plans/2026-11-15-demo.md').read_text(encoding='utf-8')
        context = {'mode': 'direct', 'approvals': status.read_approvals(self.root), 'runs': ['ACC-1'], 'root': self.root, 'tracked': None}
        self.assertTrue(status.acceptance_pending('done', text, context, 'docs/plans/2026-11-15-demo.md'), 'plan outside git, None = tracked')
        context['tracked'] = lambda: False
        self.assertFalse(status.acceptance_pending('done', text, context, 'docs/plans/2026-11-15-demo.md'))

    def test_several_runs_only_the_entry_of_the_plans_own_run_closes_it(self):
        self.write_plan(plan(run='ACC-1'), name='2026-11-15-a.md', run='ACC-1')
        self.write_plan(plan(run='ACC-2'), name='2026-11-16-b.md', run='ACC-2')
        self.approve_state(state='done')                                               # ACC-1 only
        records = {r['path']: r['needsHuman'] for r in status.project_status(self.root, self.UNTRACKED)['plans']}
        self.assertEqual(records, {'docs/plans/2026-11-15-a.md': [], 'docs/plans/2026-11-16-b.md': ['acceptance']})

    def test_a_plan_without_a_run_line_and_two_plans_of_one_run(self):
        (self.root / 'docs/plans/2026-11-17-norun.md').write_text(plan().replace('Przebieg: ACC-1\n', ''), encoding='utf-8')
        self.assertIsNone(status.plan_state_for_run(self.root, 'ACC-1'), 'no plan names the run')
        self.write_plan(plan('in_progress'), name='2026-11-15-a.md')
        self.write_plan(plan('done'), name='2026-11-16-b.md')
        self.assertEqual(status.plan_state_for_run(self.root, 'ACC-1'), 'in_progress', 'the first plan of the run by name decides')


# ---------------------------------------------------------------------------------------------------------------
# CORE-CLOSURE-APPROVED (K1): `approved` z kompletem kroków dostaje `closure` / `pull_request`
# ---------------------------------------------------------------------------------------------------------------
WORK = '- [x] C-1 praca'   # krok spoza aktów
TICKET = 'Ticket: ABC-1 (link: https://example.test/ABC-1)'
PULL = 'PR: #5 (link: https://example.test/pr/5)'


def sheet(*lines, status_word='approved', heading='## Progress', head='', before='', after='', eol='\n'):
    text = (f'# Plan: demo\n\nStatus: {status_word}\nPrzebieg: ACC-1\n{head}\n## Cel\nx\n{before}\n{heading}\n\n'
            + ''.join(f'{line}\n' for line in lines) + after)
    return text.replace('\n', eol)


class ApprovedPlanCase(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        (self.root / 'docs/plans').mkdir(parents=True)

    def record(self, text):
        child(self.root / 'docs/plans', '2026-11-15-demo.md').write_bytes(text.encode('utf-8'))
        (record,) = status.project_status(self.root, {})['plans']
        return record

    def check(self, text, expected):
        self.assertEqual(self.record(text)['needsHuman'], expected, repr(text))


class ApprovedContract(ApprovedPlanCase):
    def test_every_row_of_the_contract_table(self):
        done, mixed, acts = (WORK, '- [x] C-2 druga'), (WORK, '- [ ] C-2 druga'), ('- [x] A-I spec', '- [x] A-II plan')
        table = [
            ('draft-complete', sheet(*done, status_word='draft'), ['approval']),
            ('draft-open', sheet(*mixed, status_word='draft'), ['approval']),
            ('approved-no-section', '# Plan\n\nStatus: approved\n\n## Cel\nx\n', []),
            ('approved-no-items', sheet('Brak kroków.'), []),
            ('approved-one-open', sheet(*mixed), []),
            ('approved-acts-only', sheet(*acts), []),
            ('approved-complete', sheet(*done), ['closure']),
            ('approved-act-and-work', sheet(*acts, WORK), ['closure']),
            ('approved-act-and-open-work', sheet(*acts, '- [ ] C-1 praca'), []),
            ('approved-open-act-and-work', sheet('- [ ] A-I spec', WORK), []),
            ('approved-ticket', sheet(*done, head=TICKET + '\n'), ['pull_request']),
            ('approved-ticket-in-progress-section', sheet(TICKET, *done), ['pull_request']),
            ('approved-ticket-with-pr', sheet(*done, head=f'{TICKET}\n{PULL}\n'), ['closure']),
            ('approved-pr-without-ticket', sheet(*done, head=PULL + '\n'), ['closure']),
            ('approved-ticket-open', sheet(*mixed, head=TICKET + '\n'), []),
            ('approved-ticket-acts-only', sheet(*acts, head=TICKET + '\n'), []),
            ('in-progress-complete', sheet(*done, status_word='in_progress'), ['closure']),
            ('in-progress-ticket', sheet(*done, status_word='in_progress', head=TICKET + '\n'), ['pull_request']),
            ('in-progress-open', sheet(*mixed, status_word='in_progress'), []),
            ('done-complete', sheet(*done, status_word='done'), []),
            ('done-ticket', sheet(*done, status_word='done', head=TICKET + '\n'), []),
            ('archived-complete', sheet(*done, status_word='archived'), []),
        ]
        for label, text, expected in table:
            with self.subTest(label):
                self.check(text, expected)

    def test_a_note_after_the_status_word_does_not_change_the_rule(self):
        for word in ('approved (GO plan 29.11)', 'approved (GO implement)', 'approved (blocked)', 'approved (czeka na właściciela)',
                     'approved (blocked: czeka na „GO implement”)'):
            with self.subTest(word=word, case='complete'):
                self.check(sheet(WORK, status_word=word), ['closure'])
            with self.subTest(word=word, case='ticket'):
                self.check(sheet(WORK, status_word=word, head=TICKET + '\n'), ['pull_request'])
            with self.subTest(word=word, case='open'):
                self.check(sheet(WORK, '- [ ] C-2 druga', status_word=word), [])
            with self.subTest(word=word, case='acts'):
                self.check(sheet('- [x] akt I: spec', status_word=word), [])

    def test_in_progress_counts_its_steps_as_before(self):
        cases = [
            ('stars-only', sheet('* [x] C-1 praca', status_word='in_progress'), []),
            ('star-open-is-not-counted', sheet(WORK, '* [ ] C-2 druga', status_word='in_progress'), ['closure']),
            ('open-step-in-a-code-block-is-counted', sheet(WORK, '```', '- [ ] przykład', '```', status_word='in_progress'), []),
            ('acts-only', sheet('- [x] akt I', '- [x] A-II', status_word='in_progress'), ['closure']),
            ('kroki-fallback', sheet(WORK, heading='## Kroki', status_word='in_progress'), ['closure']),
        ]
        for label, text, expected in cases:
            with self.subTest(label):
                self.check(text, expected)

    def test_the_steps_field_does_not_change(self):
        table = '## Kroki\n\n| Id | Krok |\n|---|---|\n| C-1 | praca |\n'
        cases = [
            ('stars-only', sheet('* [x] C-1 praca'), None),
            ('code-block', sheet(WORK, '```', '- [ ] przykład', '```'), {'total': 2, 'done': 1}),
            ('mixed-markers', sheet(WORK, '* [x] C-2 druga', '1. [x] C-3 trzecia'), {'total': 1, 'done': 1}),
            ('table-in-kroki-first', sheet(WORK, before=table), {'total': 1, 'done': 1}),
        ]
        for label, text, steps in cases:
            record = self.record(text)
            with self.subTest(label, field='steps'):
                self.assertEqual(record['steps'], steps)
            with self.subTest(label, field='needsHuman'):
                self.assertEqual(record['needsHuman'], ['closure'])


class ActSteps(ApprovedPlanCase):
    """D2: plan, którego `Progress` ma wyłącznie kroki aktów, czeka na „GO implement”; każda inna treść to praca."""
    ACTS = (
        'akt I', 'akt II', 'act I', 'act II', 'Akt I', 'AKT II', 'ACT II (plan)', 'akt I: spec', 'akt I : spec', 'akt II (plan)', 'akt I(spec)',
        'F0.1 akt I', 'F0.1 akt I:', 'F0.1 akt I: spec i plan', '**F0.1** akt I', 'F0.1 — akt II: plan', 'F0.1 – akt I', 'F0.1 - akt I',
        'F0.1: akt I', 'F0.1. akt I', 'S2a akt I', 'A-1 akt II', 'AB12 akt I', 'ABC-1.2b akt I', '**akt I**', '**akt I:** spec',
        '**F0.1 akt I:** spec', 'A-I', 'A-II', '**A-I**', '**A-II**', 'A-I akt I: …', 'A-I: spec', 'A-II (plan)', 'A-I spec i plan', 'A-I\tspec', 'akt I ', 'akt II\t', '**akt I** ',
    )
    WORKS = (
        'akt III', 'act III', 'akt IV', 'akt I–III', 'akt I-III', 'akt I/II', 'akt I i III', 'akt I — spec', 'akt I.', 'akt i', 'akt ii', 'aktI',
        '[T] akt I', '[UI] akt I', '0.1 akt I', 'f0.1 akt I', 'ABCD1 akt I', 'F0.1 F0.2 akt I', 'A-III', 'A-IX', 'A-I.1', 'A-I-2', 'A-I,', 'a-i', 'a-I',
        'poprawki po akt I', 'Review: akt I', 'Akt I wdrożenia', 'C-1 testy', '',
    )

    def test_a_plan_of_act_steps_only_is_not_reported(self):
        for content in self.ACTS:
            item = f'- [x] {content}'
            with self.subTest(content=content, case='act-only'):
                self.check(sheet(item), [])
            with self.subTest(content=content, control='the same fixture with a work step'):
                self.check(sheet(item, WORK), ['closure'])
            with self.subTest(content=content, control='the same fixture in_progress'):
                self.check(sheet(item, status_word='in_progress'), ['closure'])

    def test_any_other_content_is_work(self):
        for content in self.WORKS:
            item = f'- [x] {content}'
            with self.subTest(content=content, case='alone'):
                self.check(sheet(item), ['closure'])
            with self.subTest(content=content, case='next-to-an-act'):
                self.check(sheet('- [x] A-I spec', item), ['closure'])

    def test_several_act_steps_are_still_only_acts(self):
        cases = {'two-core': ('- [x] A-I', '- [x] A-II'), 'two-words': ('- [x] akt I', '- [X] F0.1 akt II'),
                 'other-markers': ('* [x] A-I', '1. [x] akt I', '> - [x] akt II', '  + [X] **A-II**')}
        for label, lines in cases.items():
            with self.subTest(label, case='acts'):
                self.check(sheet(*lines), [])
            with self.subTest(label, control='with a work step'):
                self.check(sheet(*lines, WORK), ['closure'])


class ProgressItems(ApprovedPlanCase):
    FORMS = ('- [x] C-2 druga', '- [X] C-2 druga', '* [x] C-2 druga', '+ [x] C-2 druga', '1. [x] C-2 druga', '12) [x] C-2 druga',
             '  - [x] C-2 wcięta', '\t* [X] C-2 wcięta', '> - [x] C-2 cytat', '> > * [x] C-2 cytat', '>- [x] C-2 cytat', '> 1. [x] C-2 cytat',
             '- [x]', '* [X]')

    def test_every_form_of_a_checked_item_counts(self):
        for form in self.FORMS:
            with self.subTest(form=form, case='alone'):
                self.check(sheet(form), ['closure'])
            with self.subTest(form=form, case='open-next-to-a-checked-one'):
                self.check(sheet(WORK, re.sub(r'\[[xX]\]', '[ ]', form)), [])

    def test_any_other_mark_in_the_box_is_incomplete(self):
        for mark in (' ', '~', '-', '', '?', '>', '!', 'v', '/', '*'):
            for bullet in ('-', '*', '1.', '> -'):
                with self.subTest(mark=mark, bullet=bullet):
                    self.check(sheet(WORK, f'{bullet} [{mark}] C-2 druga'), [])
                with self.subTest(mark=mark, bullet=bullet, control='the same item checked'):
                    self.check(sheet(WORK, f'{bullet} [x] C-2 druga'), ['closure'])
        with self.subTest('an open item with no content'):
            self.check(sheet(WORK, '- [ ]'), [])

    def test_lines_that_are_not_items_do_not_count(self):
        others = ('- notatka bez pola', 'Tekst [ ] w zdaniu.', '- [dokument](notatka.md)', '| [ ] | tabela |')
        with self.subTest('alone'):
            self.check(sheet(*others), [])
        with self.subTest('beside a checked item'):
            self.check(sheet(WORK, *others), ['closure'])


class ProgressSection(ApprovedPlanCase):
    def test_only_the_progress_heading_is_read(self):
        open_progress = '\n## Progress\n\n- [ ] C-9 otwarta\n'
        checklist = '- [x] C-9 kroki\n'
        table = '## Kroki\n\n| Id | Krok |\n|---|---|\n| C-1 | praca |\n'
        cases = [
            ('trailing-spaces', sheet(WORK, heading='## Progress   '), ['closure']),
            ('suffix', sheet(WORK, heading='## Progress (stan)'), []),
            ('third-level', sheet(WORK, heading='### Progress'), []),
            ('kroki-only', sheet(WORK, heading='## Kroki'), []),
            ('steps-only', sheet(WORK, heading='## Steps'), []),
            ('empty-progress-no-fallback', sheet(after=f'\n## Kroki\n\n{checklist}'), []),
            ('suffix-complete-then-open-progress', sheet(WORK, heading='## Progress (stan)', after=open_progress), []),
            ('suffix-open-then-complete-progress', sheet(WORK, before='## Progress (stan)\n\n- [ ] C-9 stan\n'), ['closure']),
            ('kroki-table-first', sheet(WORK, before=table), ['closure']),
            ('kroki-open-first', sheet(WORK, before='## Kroki\n\n- [ ] C-9 kroki\n'), ['closure']),
            ('kroki-complete-before-open-progress', sheet('- [ ] C-1 praca', before=f'## Kroki\n\n{checklist}'), []),
            ('open-item-before-the-section', sheet(WORK, before='## Kryteria\n\n- [ ] K1\n'), ['closure']),
            ('open-item-in-the-next-section', sheet(WORK, after='\n## Dalej\n\n- [ ] C-9\n'), ['closure']),
            ('open-item-under-a-subheading', sheet(WORK, after='\n### Faza 2\n\n- [ ] C-9\n'), []),
        ]
        for label, text, expected in cases:
            with self.subTest(label):
                self.check(text, expected)

    def test_a_closed_code_block_is_an_example(self):
        for fence in ('```', '~~~'):
            def block(*lines):
                return (fence, *lines, fence)

            def above(*lines):
                return '\n'.join(block(*lines)) + '\n'
            cases = [
                ('open-item-inside', sheet(WORK, *block('- [ ] przykład')), ['closure']),
                ('open-item-outside', sheet(WORK, '- [ ] przykład'), []),
                ('checked-items-only-inside', sheet(*block(WORK)), []),
                ('heading-inside-then-open', sheet(WORK, *block('## Inne'), '- [ ] C-2'), []),
                ('heading-inside-then-work', sheet('- [x] A-I', *block('## Inne'), WORK), ['closure']),
                ('work-only-inside-next-to-an-act', sheet('- [x] A-I', *block(WORK)), []),
                ('example-section-complete-before-open', sheet('- [ ] C-1', before=above('## Progress', '', WORK)), []),
                ('example-section-open-before-complete', sheet(WORK, before=above('## Progress', '', '- [ ] C-9')), ['closure']),
                ('example-section-only', sheet(heading='## Inne', before=above('## Progress', '', WORK)), []),
            ]
            for label, text, expected in cases:
                with self.subTest(label, fence=fence):
                    self.check(text, expected)

    def test_an_unclosed_code_block_makes_the_plan_incomplete(self):
        tails = {'open': '\n```\nniezamknięty\n', 'tilde': '\n~~~\nx\n', 'closing-with-note': '\n```\nx\n``` koniec\n',
                 'shorter-closing': '\n````\nx\n```\n', 'other-mark': '\n```\nx\n~~~\n'}
        for label, tail in tails.items():
            with self.subTest(label, where='after-the-section'):
                self.check(sheet(WORK, after=f'\n## Dalej\n{tail}'), [])
            with self.subTest(label, where='inside-the-section'):
                self.check(sheet(WORK, after=tail), [])
        with self.subTest(where='before-the-section'):
            self.check(sheet(WORK, before='```\nniezamknięty\n'), [])
        with self.subTest(control='the closed block'):
            self.check(sheet(WORK, after='\n## Dalej\n\n```\nx\n```\n'), ['closure'])

    def test_windows_line_endings(self):
        cases = [
            ('complete', sheet(WORK, eol='\r\n'), ['closure']),
            ('empty-content', sheet('- [x]', eol='\r\n'), ['closure']),
            ('stars', sheet('* [x] C-1 praca', eol='\r\n'), ['closure']),
            ('open', sheet(WORK, '- [ ] C-2', eol='\r\n'), []),
            ('act-A-I', sheet('- [x] A-I', eol='\r\n'), []),
            ('act-bold', sheet('- [x] **A-II**', eol='\r\n'), []),
            ('act-word', sheet('- [x] akt I', eol='\r\n'), []),
            ('act-with-id-and-colon', sheet('- [x] F0.1 akt I:', eol='\r\n'), []),
            ('act-and-work', sheet('- [x] A-I', WORK, eol='\r\n'), ['closure']),
            ('code-block', sheet(WORK, '```', '- [ ] przykład', '```', eol='\r\n'), ['closure']),
            ('unclosed-block', sheet(WORK, '```', 'x', eol='\r\n'), []),
            ('heading-suffix', sheet(WORK, heading='## Progress (stan)', eol='\r\n'), []),
            ('ticket', sheet(WORK, head=TICKET + '\n', eol='\r\n'), ['pull_request']),
            ('ticket-with-pr', sheet(WORK, head=f'{TICKET}\n{PULL}\n', eol='\r\n'), ['closure']),
        ]
        for label, text, expected in cases:
            with self.subTest(label):
                self.check(text, expected)


if __name__ == '__main__':
    unittest.main()
