"""`skillsync status` for the session start hook, and as a one-shot command.

`--open-plan` (CORE-2700-PERFPY, K5/D4/D5) answers with the first open plan only: what the hook takes from it must equal what it takes from
the full report (differential cases), it starts no process outside `linkage`, reads no specs, FRD files or claims and one run record.
The hook falls back to the full `status` with an older CLI. Both forms read the environment secrets once per call
(`common.secrets_scope`) and close the scope also after an error. `dashboard show`, `dashboard tests` and `backlog show` do the same; a parser
never opens it (its caller is the command). The server opens the scope only to build the answer to one `/api/status` request
(`Handler._status_answer`), never around the server, a stream or a write to the socket."""
import argparse
import ast
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import common, plan_docs, status  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard
from skillsync_workflow.testing import test_gate  # noqa: E402
from layers_helpers import needs_os_symlinks  # noqa: E402
from tests.test_skillsync_dispatch import write_skill  # noqa: E402
from tests.test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402


sys.path.insert(0, str(Path(__file__).resolve().parent))   # tests/: secret_env
from secret_env import clean_environ  # noqa: E402


def setUpModule():
    """MASK-TESTENV: the module runs without the secrets of the machine (`tests/secret_env.py`); its own patches of `os.environ` add to that."""
    patcher = clean_environ()
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


HOOK = Path(__file__).resolve().parents[1] / 'library' / 'hooks' / 'session-context.py'


def load_hook():
    spec = importlib.util.spec_from_file_location('session_context_open_plan_test', str(HOOK))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run_status_command(*argv):
    """`(exit code, stdout)` of `status` through the real argument parser."""
    parser = argparse.ArgumentParser(prog='skillsync')
    status.register(parser.add_subparsers(dest='command'))
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        args = parser.parse_args(list(argv))
        code = args.func(args)
    return code, out.getvalue()


def plan(title='Plan', state='in_progress', progress=(' ',), head='', body=''):
    heading = f'# {title}\n\n' if title else ''
    steps = ''.join(f'- [{mark}] S{number} step\n' for number, mark in enumerate(progress, 1))
    return f'{heading}Status: {state}\n{head}\n## Progress\n\n{steps}{body}'


class Fixture(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.hook = load_hook()

    def plan_file(self, name, text):
        return self.write(f'docs/plans/{name}.md', text)

    def waive(self, run):
        self.write(f'.skillsync/runs/{run}.json',
                   json.dumps({'checkpoints': [{'step': 'S1', 'status': 'PASS', 'no_tests': 'documentation only'}]}))

    def report(self, *options):
        code, text = run_status_command('status', str(self.root), *options, '--json')
        return code, json.loads(text)


class OpenPlanEqualsTheFullReport(Fixture):
    def taken_by_the_hook(self, report):
        """Everything the hook reads from a report, and the text it builds from it."""
        chosen = self.hook.open_plan(report)
        fields = {key: chosen.get(key) for key in ('title', 'status', 'statusText', 'steps', 'needsHuman')} if chosen else None
        linked = self.hook.link_line(report, str(self.root))
        return {'project': report.get('project'), 'plan': fields, 'linkage': report.get('linkage'), 'linkageNote': report.get('linkageNote'),
                'text': self.hook.build(str(report.get('project')), 'direct', chosen, 'compact', 0, linked=linked)}

    def assert_same(self):
        """The narrow report gives the hook the same as the full one; returns `(what the hook takes, narrow report)`."""
        full_code, full = self.report()
        narrow_code, narrow = self.report('--open-plan')
        self.assertEqual((narrow_code, narrow['status'], narrow['schema']), (full_code, full['status'], full['schema']), narrow)
        self.assertLessEqual(set(narrow), {'schema', 'status', 'project', 'plans', 'linkage', 'linkageNote'})
        taken = self.taken_by_the_hook(narrow)
        self.assertEqual(taken, self.taken_by_the_hook(full))
        self.assertEqual(len(narrow['plans']), 0 if taken['plan'] is None else 1)
        return taken, narrow

    def chosen_title(self):
        taken, _narrow = self.assert_same()
        return taken['plan'] and taken['plan']['title']

    def test_no_plans_directory_an_empty_one_and_only_closed_plans(self):
        self.assertIsNone(self.chosen_title())
        (self.root / 'docs' / 'plans').mkdir(parents=True)
        self.assertIsNone(self.chosen_title())
        self.plan_file('2026-01-01-a', plan('Done', 'done', ('x',)))
        self.plan_file('2026-01-02-b', plan('Archived', 'archived', ('x',)))
        self.plan_file('2026-01-03-c', plan('Done with a note', '**done** (in 1.0)', ('x',)))
        self.assertIsNone(self.chosen_title())

    def test_the_newest_name_that_is_not_closed_wins(self):
        self.plan_file('2026-01-01-a', plan('Older open'))
        self.plan_file('2026-01-02-b', plan('Middle open', 'draft'))
        self.plan_file('2026-01-03-c', plan('Newest done', 'done', ('x',)))
        self.plan_file('2026-01-04-d', plan('Newest archived', 'Archived', ('x',)))
        self.assertEqual(self.chosen_title(), 'Middle open')

    def test_status_spellings_and_titles(self):
        base = plan('Spelling', 'STATE')
        cases = (base.replace('Status: STATE', '**Status:** in progress'), base.replace('Status: STATE', '---\nstatus: draft\n---'),
                 base.replace('STATE', 'w toku'), base.replace('Status: STATE', ''), plan(None, 'draft'), '#    \n\nStatus: draft\n',
                 plan('CRLF', 'approved').replace('\n', '\r\n'), '\ufeff' + plan('With a byte order mark', 'draft'),
                 plan('Wide ' + 'ż' * 300, 'in_progress (waits ' + 'x' * 200 + ')'), '')
        for text in cases:
            with self.subTest(text=text[:60]):
                self.plan_file('2026-01-01-a', text)
                self.assert_same()

    def test_skipped_files_do_not_hide_the_next_open_plan(self):
        self.plan_file('2026-01-01-a', plan('The open one'))
        self.plan_file('README', plan('Readme'))
        self.plan_file('2026-01-05-big', plan('Too big') + 'x' * status.MAX_PLAN_BYTES)
        # the broken byte is far behind the header: the whole file is decoded strictly
        self.plan_file('2026-01-04-bytes', '').write_bytes(b'# Broken\n\nStatus: draft\n' + b'x' * 20000 + b'\xff')
        (self.root / 'docs' / 'plans' / '2026-01-03-folder.md').mkdir()
        self.assertEqual(self.chosen_title(), 'The open one')

    @needs_os_symlinks
    def test_a_symlink_is_not_a_plan(self):
        self.plan_file('2026-01-01-a', plan('The open one'))
        target = self.write('elsewhere.md', plan('Linked'))
        os.symlink(target, self.root / 'docs' / 'plans' / '2026-01-02-link.md')
        self.assertEqual(self.chosen_title(), 'The open one')

    def test_the_limit_of_plans_cuts_the_newest_names_before_the_filters(self):
        self.plan_file('2026-01-01-a', plan('Beyond the limit'))
        self.plan_file('2026-01-02-b', plan('Done', 'done', ('x',)))
        self.plan_file('README', 'readme')
        with mock.patch.object(status, 'MAX_PLANS', 2):
            self.assertIsNone(self.chosen_title())
        with mock.patch.object(status, 'MAX_PLANS', 3):
            self.assertEqual(self.chosen_title(), 'Beyond the limit')

    def test_needs_human(self):
        ticket = 'Ticket: AB-1 (link: https://example.invalid/AB-1)\n'
        pull = 'PR: #3 (link: https://example.invalid/pr/3)\n'
        run = 'Przebieg: 2026-01-01-run\n'
        cases = (('draft', plan(state='draft'), ['approval']),
                 ('open steps', plan(progress=('x', ' ')), []),
                 ('all checked', plan(progress=('x', 'x')), ['closure']),
                 ('ticket without a PR', plan(progress=('x',), head=ticket), ['pull_request']),
                 ('ticket with a PR', plan(progress=('x',), head=ticket + pull), ['closure']),
                 ('approved and finished', plan(state='approved', progress=('x',)), ['closure']),
                 ('approved, the acceptance step open', plan(state='approved', progress=('x',), body='- [ ] Odbiór\n'), []),
                 ('waived tests', plan(head=run), ['tests']),
                 ('closure and waived tests', plan(progress=('x',), head=run), ['closure', 'tests']),
                 ('unknown status with a waiver', plan(state='paused', head=run), ['tests']),
                 ('a run line that is no run id', plan(head='Przebieg: ../x\n'), []))
        self.waive('2026-01-01-run')
        for label, text, needs in cases:
            with self.subTest(label):
                self.plan_file('2026-01-01-a', text)
                taken, _narrow = self.assert_same()
                self.assertEqual(taken['plan']['needsHuman'], needs)

    def test_a_done_plan_that_waits_for_acceptance_is_closed(self):
        run = '2026-01-01-run'
        (self.root / '.skillsync' / 'runs' / run).mkdir(parents=True)
        self.manifest['delivery'] = {'mode': 'direct'}
        self.save()
        self.plan_file('2026-01-02-b', plan('Waits', 'done', ('x',), head=f'Przebieg: {run}\n', body='- [ ] Odbiór\n'))
        self.assertEqual(self.report()[1]['plans'][0]['needsHuman'], ['acceptance'])
        self.assertIsNone(self.chosen_title())
        self.plan_file('2026-01-01-a', plan('Open'))
        self.assertEqual(self.chosen_title(), 'Open')

    def test_secrets_are_masked_the_same_way(self):
        # joined at run time: a literal secret-like value in a test file is a finding of the leak guard
        secret = '-'.join(('value', 'of', 'the', 'environment', 'secret'))
        with mock.patch.dict(os.environ, {'DEPLOY_TOKEN': secret}):
            self.plan_file('2026-01-01-a', plan(f'Title {secret}', f'draft ({secret})'))
            taken, narrow = self.assert_same()
        self.assertNotIn(secret, json.dumps(narrow))
        self.assertIn('[REDACTED]', taken['plan']['title'])

    def test_the_project_name(self):
        fallback = f'{self.root.resolve().parent.name}/{self.root.name}'
        for project, name in (({'name': 'acme/widgets'}, 'acme/widgets'), ({}, fallback), ('just a string', fallback), (None, fallback)):
            with self.subTest(project=project):
                self.manifest.pop('project', None)
                if project is not None:
                    self.manifest['project'] = project
                self.save()
                taken, _narrow = self.assert_same()
                self.assertEqual(taken['project'], name)

    def test_unlinked_skills(self):
        write_skill(self.library, 'alpha')
        self.manifest['skills'] = ['alpha']
        self.save()
        self.plan_file('2026-01-01-a', plan())
        taken, narrow = self.assert_same()
        self.assertEqual(narrow['linkage']['state'], 'unlinked')
        self.assertIn('Skills not linked for claude: 1 of 1', taken['text'])

    def test_a_project_without_a_manifest_is_blocked_the_same_way(self):
        (self.root / '.github' / '.skillsync.yaml').unlink()
        full_code, full = self.report()
        narrow_code, narrow = self.report('--open-plan')
        self.assertEqual((full_code, narrow_code), (2, 2))
        self.assertEqual(narrow, full)

    def test_the_full_report_keeps_every_plan_and_every_field(self):
        self.plan_file('2026-01-01-a', plan('One'))
        self.plan_file('2026-01-02-b', plan('Two', 'done', ('x',)))
        report = self.report()[1]
        self.assertEqual([item['title'] for item in report['plans']], ['Two', 'One'])
        self.assertLessEqual({'specs', 'frds', 'runs', 'claims', 'approvals', 'findings', 'root'}, set(report))
        self.assertLessEqual({'pr', 'ticket', 'spec', 'updated', 'preImplement', 'summary'}, set(report['plans'][0]))


class OpenPlanIsCheap(Fixture):
    def setUp(self):
        super().setUp()
        self.git('init', '-q')
        self.plan_file('2026-01-01-a', plan('Older', 'approved', head='Przebieg: 2026-01-01-older\n'))
        self.plan_file('2026-01-02-b', plan('Open', 'approved', head='Przebieg: 2026-01-02-open\nSpec: docs/specs/s.md\nSpec-sha: abcdef1\n'))
        self.plan_file('2026-01-03-c', plan('Done', 'done', ('x',), head='Przebieg: 2026-01-03-done\n', body='- [ ] Odbiór\n'))
        self.write('docs/specs/s.md', '# S\n\nStatus: approved\n\n## Contracts\n\nOne.\n')
        (self.root / '.skillsync' / 'runs' / '2026-01-03-done').mkdir(parents=True)
        self.write('.skillsync/runs/2026-01-03-done/approvals.jsonl',
                   json.dumps({'word': 'CP', 'sha': 'abcdef1', 'at': '2026-01-03T00:00:00Z'}) + '\n')
        for run in ('2026-01-01-older', '2026-01-02-open', '2026-01-03-done'):
            self.waive(run)
        self.manifest['delivery'] = {'mode': 'direct'}
        self.save()

    def git(self, *args):
        return subprocess.run(['git', *args], cwd=self.root, capture_output=True, check=True)

    def processes(self, call):
        """The argument lists of every process started by `call`."""
        with mock.patch.object(subprocess, 'Popen', wraps=subprocess.Popen) as spy:
            call()
        return [list(map(str, item.args[0])) for item in spy.call_args_list]

    def assert_only_the_processes_of_linkage(self):
        root, manifest = common.read_project(self.root)
        linkage = self.processes(lambda: status._linkage_fields(root, manifest))
        narrow = self.processes(lambda: self.report('--open-plan'))
        self.assertEqual(narrow, linkage)
        return narrow

    def test_no_process_besides_those_of_linkage(self):
        self.assert_only_the_processes_of_linkage()   # nothing declared
        write_skill(self.library, 'alpha')
        self.manifest['skills'] = ['alpha']
        self.save()
        self.assert_only_the_processes_of_linkage()   # not linked
        link = self.root / '.claude' / 'skills' / 'alpha'
        link.parent.mkdir(parents=True)
        link.write_bytes(b'../../somewhere/alpha')
        blob = self.git('hash-object', '-w', '--no-filters', str(link)).stdout.decode().strip()
        self.git('update-index', '--add', '--cacheinfo', f'120000,{blob},.claude/skills/alpha')
        calls = self.assert_only_the_processes_of_linkage()   # a link that git wrote as a text file: linkage has to ask git
        self.assertTrue(any('ls-files' in argv for argv in calls), calls)   # so the comparison above was not one of two empty lists

    def test_specs_frds_claims_runs_and_approvals_are_not_read(self):
        for name in ('_specs', '_frds', '_runs', '_claims', 'read_approvals', 'pre_implement_state', 'plan_record', 'project_status'):
            patcher = mock.patch.object(status, name, side_effect=AssertionError(name))
            patcher.start()
            self.addCleanup(patcher.stop)
        code, report = self.report('--open-plan')
        self.assertEqual((code, [item['title'] for item in report['plans']]), (0, ['Open']), report)

    def test_one_run_record_that_of_the_chosen_plan_and_no_older_plan_is_read(self):
        with mock.patch.object(test_gate, '_run_record', wraps=test_gate._run_record) as records, \
                mock.patch.object(status, 'decode_text', wraps=status.decode_text) as decoded:
            _code, report = self.report('--open-plan')
        self.assertEqual([call.args[1] for call in records.call_args_list], ['2026-01-02-open'])
        self.assertEqual(report['plans'][0]['needsHuman'], ['tests'])
        self.assertEqual(decoded.call_count, 2)   # the done plan and the chosen one

    def test_one_read_of_the_environment_secrets(self):
        with mock.patch.object(common, '_environment_secrets', wraps=common._environment_secrets) as spy:
            code, _report = self.report('--open-plan')
        self.assertEqual((code, spy.call_count), (0, 1))
        self.assertTrue(common._SECRETS_SCOPE.get() is None, "a scope is left open")


class ActStepsNeedNoCockpit(unittest.TestCase):
    def test_a_finished_plan_is_judged_without_loading_the_dashboard_module(self):
        code = ('import sys; from skillsync_workflow import status; '
                "done = status.finished_work('## Progress\\n- [x] F1 akt I: spec\\n- [x] F2 code\\n'); "
                "print(done, 'skillsync_workflow.dashboard.core' in sys.modules)")
        result = subprocess.run([sys.executable, '-c', code], cwd=str(CLI.parent), capture_output=True, text=True, timeout=60)
        self.assertEqual((result.returncode, result.stdout.split()), (0, ['True', 'False']), result.stderr)


class ClosedStatuses(unittest.TestCase):
    def test_the_command_and_the_hook_agree_on_the_closed_plan_statuses(self):
        self.assertEqual(set(status.CLOSED_PLAN_STATUSES), load_hook().CLOSED & set(status.PLAN_STATUSES))
        self.assertEqual(set(status.CLOSED_PLAN_STATUSES), {'done', 'archived'})


class HookWithAnOlderCli(Fixture):
    """`run_status` of the hook: `--open-plan` first; `status --json` only after exit 2 with nothing on stdout, in what is left of the budget."""
    FIRST = ['status', '--open-plan', '--json']
    SECOND = ['status', '--json']
    ANSWER = {'schema': 1, 'status': 'PASS', 'project': 'p', 'plans': []}

    def run_with(self, *results, budget=None, elapsed=0.0):
        """`run_status` over a faked `subprocess.run`: each item is `(exit code, stdout)` or an exception; `elapsed` is the time of one call.
        Returns the outcome and `(arguments, limit)` of every call."""
        calls, pending, clock = [], list(results), [100.0]

        def fake(argv, **kwargs):
            calls.append((argv[1:], kwargs['timeout']))
            clock[0] += elapsed
            item = pending.pop(0)
            if isinstance(item, BaseException):
                raise item
            return subprocess.CompletedProcess(argv, item[0], item[1].encode(), b'')
        with mock.patch.object(self.hook.subprocess, 'run', fake), mock.patch.object(self.hook.time, 'monotonic', lambda: clock[0]):
            outcome = self.hook.run_status(['cli'], str(self.root), 2.0, budget)
        return outcome, calls

    def test_a_current_cli_is_asked_once(self):
        outcome, calls = self.run_with((0, json.dumps(self.ANSWER)))
        self.assertEqual(outcome, (self.ANSWER, None))
        self.assertEqual([argv for argv, _limit in calls], [self.FIRST])

    def test_an_older_cli_is_asked_for_the_full_status_in_what_is_left(self):
        outcome, calls = self.run_with((2, ''), (0, json.dumps(self.ANSWER)), budget=2.7, elapsed=1.0)
        self.assertEqual(outcome, (self.ANSWER, None))
        self.assertEqual([argv for argv, _limit in calls], [self.FIRST, self.SECOND])
        self.assertAlmostEqual(calls[0][1], 2.0)
        self.assertAlmostEqual(calls[1][1], 1.7)

    def test_neither_call_gets_more_than_the_limit_of_one_call(self):
        _outcome, calls = self.run_with((2, ''), (0, json.dumps(self.ANSWER)), budget=60, elapsed=0.5)
        self.assertEqual([limit for _argv, limit in calls], [2.0, 2.0])

    def test_no_budget_left_means_the_notice_and_no_second_call(self):
        outcome, calls = self.run_with((2, ''), budget=2.0, elapsed=1.95)
        self.assertEqual((outcome, len(calls)), ((None, self.hook.TIMED_OUT), 1))

    def test_no_second_call_after_another_failure(self):
        for label, result, problem in (('a BLOCKED report', (2, '{"status": "BLOCKED"}'), self.hook.FAILED),
                                       ('another exit code', (1, ''), self.hook.FAILED),
                                       ('garbage', (0, 'x'), self.hook.FAILED),
                                       ('a timeout', subprocess.TimeoutExpired(['cli'], 2.0), self.hook.TIMED_OUT),
                                       ('no program', OSError('missing'), self.hook.FAILED)):
            with self.subTest(label):
                outcome, calls = self.run_with(result, budget=2.7)
                self.assertEqual((outcome, len(calls)), ((None, problem), 1))

    def test_the_second_call_that_fails_or_hangs(self):
        for second, problem in (((2, ''), self.hook.FAILED), (subprocess.TimeoutExpired(['cli'], 1.0), self.hook.TIMED_OUT)):
            with self.subTest(second=second):
                outcome, calls = self.run_with((2, ''), second, budget=2.7)
                self.assertEqual((outcome, len(calls)), ((None, problem), 2))

    def test_the_hook_gives_both_calls_more_than_the_limit_of_one(self):
        """`main` passes the rest of its budget as the budget of both calls, not as the limit of one."""
        hook, passed = self.hook, []
        payload = json.dumps({'cwd': str(self.root), 'source': 'startup'})
        with mock.patch.object(hook, 'run_status', lambda *args: passed.append(args) or (None, hook.FAILED)), \
                mock.patch.object(hook, 'read_stdin', lambda: payload), mock.patch.object(hook, 'git_root', lambda cwd, timeout: cwd), \
                mock.patch.object(hook.sys, 'argv', ['hook', '--cli', '["cli"]']), \
                mock.patch.object(hook.sys, 'stdout', SimpleNamespace(buffer=io.BytesIO())), \
                mock.patch.object(hook.time, 'monotonic', lambda: 100.0):
            hook.main()
        self.assertEqual(len(passed), 1)
        argv, root, timeout, budget = passed[0]
        self.assertEqual((argv, root, timeout), (['cli'], str(self.root), hook.CLI_TIMEOUT))
        self.assertAlmostEqual(budget, hook.TOTAL_BUDGET - hook.RESERVE)
        self.assertGreater(budget, hook.CLI_TIMEOUT)

    def test_an_unknown_option_of_the_real_cli_is_exit_2_with_an_empty_stdout(self):
        done = subprocess.run([sys.executable, str(CLI), 'status', '--no-such-option', '--json'], capture_output=True, cwd=self.root, timeout=60)
        self.assertEqual((done.returncode, done.stdout), (2, b''), done.stderr)

    def test_the_hook_reads_the_open_plan_from_the_real_cli(self):
        self.plan_file('2026-01-01-a', plan('Real open plan', progress=('x', ' ')))
        self.plan_file('2026-01-02-b', plan('Real archived plan', 'archived', ('x',)))
        data, problem = self.hook.run_status([sys.executable, str(CLI)], str(self.root), 60)
        self.assertIsNone(problem)
        self.assertNotIn('specs', data)   # the narrow answer, not the fallback
        chosen = self.hook.open_plan(data)
        self.assertEqual((chosen['title'], chosen['steps']), ('Real open plan', {'total': 2, 'done': 1}))


class StatusReadsTheEnvironmentSecretsOnce(WorkflowFixture):
    def setUp(self):
        super().setUp()
        # joined at run time: a literal secret-like value in a test file is a finding of the leak guard
        self.secret = '-'.join(('value', 'of', 'the', 'environment', 'secret'))
        environ = mock.patch.dict(os.environ, {'DEPLOY_TOKEN': self.secret})
        environ.start()
        self.addCleanup(environ.stop)
        for number in range(3):
            self.write(f'docs/plans/2026-01-0{number + 1}-x.md', f'# Plan {self.secret}\n\nStatus: draft\n')

    @contextlib.contextmanager
    def counted_reads(self):
        """A spy on the reader; only `common` holds its name (`OnlyTheKernelReadsTheEnvironmentSecrets`), so no read passes by it."""
        with mock.patch.object(common, '_environment_secrets', wraps=common._environment_secrets) as spy:
            yield spy

    def run_status(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = status._cmd_status(SimpleNamespace(path=str(self.root), json=True))
        return code, out.getvalue()

    def test_one_read_per_call_and_no_open_scope_after_the_return(self):
        with self.counted_reads() as spy:
            for call in (1, 2):
                code, text = self.run_status()
                self.assertEqual(code, 0, text)
                self.assertEqual(spy.call_count, call)
                self.assertTrue(common._SECRETS_SCOPE.get() is None, "a scope is left open")
        self.assertEqual(len(json.loads(text)['plans']), 3)
        self.assertNotIn(self.secret, text)

    def test_a_blocked_report_closes_the_scope(self):
        with self.counted_reads() as spy, mock.patch.object(status, 'project_status', side_effect=ValueError(self.secret)):
            code, text = self.run_status()
        self.assertEqual((code, json.loads(text)['status'], spy.call_count), (2, 'BLOCKED', 1), text)
        self.assertNotIn(self.secret, text)
        self.assertTrue(common._SECRETS_SCOPE.get() is None, "a scope is left open")

    def test_an_unexpected_error_closes_the_scope(self):
        with mock.patch.object(status, 'project_status', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.run_status()
        self.assertTrue(common._SECRETS_SCOPE.get() is None, "a scope is left open")


class DashboardShowReadsTheEnvironmentSecretsOnce(WorkflowFixture):
    """`dashboard show` is one command and opens the scope. The server opens it only to build the answer to one `/api/status` request
    (`Handler._status_answer`), never around the server, a stream or a write to the socket: a secret set while it runs is masked from the
    next request on."""

    def setUp(self):
        super().setUp()
        self.secret = '-'.join(('value', 'of', 'the', 'environment', 'secret'))
        environ = mock.patch.dict(os.environ, {'DEPLOY_TOKEN': self.secret})
        environ.start()
        self.addCleanup(environ.stop)
        self.write('docs/plans/2026-01-01-x.md', f'# Plan {self.secret}\n\nStatus: draft\n')

    counted_reads = StatusReadsTheEnvironmentSecretsOnce.counted_reads

    def show(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = dashboard._cmd_show(SimpleNamespace(path=str(self.root), plan=None, language=None))
        return code, out.getvalue()

    def test_one_read_per_call_and_no_open_scope_after_the_return(self):
        with self.counted_reads() as spy:
            for call in (1, 2):
                code, text = self.show()
                self.assertEqual(code, 0, text)
                self.assertEqual(spy.call_count, call)
                self.assertTrue(common._SECRETS_SCOPE.get() is None, "a scope is left open")
        self.assertIn('[REDACTED]', text)
        self.assertNotIn(self.secret, text)

    def test_one_read_also_when_the_rows_of_settled_documents_are_kept(self):
        for number in range(3):
            self.write(f'docs/plans/2026-01-0{number + 2}-p.md', f'# Plan {number}\n\nStatus: draft\n')
            self.write(f'docs/specs/2026-01-0{number + 2}-s.md', f'# Spec {number}\n\nStatus: draft\n')
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 0), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 0), mock.patch.dict(dashboard._DOC_CACHE, clear=True), \
                mock.patch.dict(dashboard._PLAN_CACHE, clear=True), mock.patch.dict(dashboard._SPEC_CACHE, clear=True), self.counted_reads() as spy:
            for call in (1, 2):
                self.assertEqual(self.show()[0], 0)
                self.assertEqual(spy.call_count, call)
            self.assertTrue(dashboard._DOC_CACHE and dashboard._PLAN_CACHE)

    def test_the_cache_mark_and_the_masking_use_one_list_inside_the_scope(self):
        later = '-'.join(('value', 'set', 'inside', 'the', 'scope'))
        outside = dashboard._secrets_mark()
        with common.secrets_scope():
            os.environ['LATER_TOKEN'] = later   # restored by the `patch.dict` of `setUp`
            self.assertEqual(dashboard._secrets_mark(), outside)
            self.assertFalse(later in common.masking_secrets(), 'a secret set inside the scope is not listed')
            self.assertEqual(common.redact(later), later)
            other = []
            thread = threading.Thread(target=lambda: other.append((dashboard._secrets_mark(), common.redact(later))))
            thread.start()
            thread.join(30)
            self.assertNotEqual(other[0][0], outside)   # the scope belongs to its thread
            self.assertEqual(other[0][1], '[REDACTED]')
        self.assertNotEqual(dashboard._secrets_mark(), outside)
        self.assertEqual(common.redact(later), '[REDACTED]')
        with self.assertRaises(RuntimeError):
            with common.secrets_scope():
                raise RuntimeError('boom')
        os.environ['THIRD_TOKEN'] = '-'.join(('value', 'set', 'after', 'the', 'error'))
        self.assertTrue(os.environ['THIRD_TOKEN'] in common.masking_secrets(), 'a secret set after the scope is listed')

    def test_a_blocked_report_and_an_unexpected_error_close_the_scope(self):
        with mock.patch.object(dashboard, 'build_status', side_effect=ValueError(self.secret)):
            code, text = self.show()
        self.assertEqual((code, json.loads(text)['status']), (2, 'BLOCKED'), text)
        self.assertNotIn(self.secret, text)
        self.assertTrue(common._SECRETS_SCOPE.get() is None, "a scope is left open")
        with mock.patch.object(dashboard, 'build_status', side_effect=RuntimeError('boom')):
            with self.assertRaises(RuntimeError):
                self.show()
        self.assertTrue(common._SECRETS_SCOPE.get() is None, "a scope is left open")

    def test_the_kept_row_of_a_document_follows_a_change_of_the_environment(self):
        later = '-'.join(('value', 'set', 'while', 'the', 'server', 'runs'))
        self.write('docs/plans/2026-01-02-y.md', f'# Plan {later}\n\nStatus: draft\n')
        with mock.patch.object(dashboard, 'DOC_SETTLE_NS', 0), mock.patch.object(plan_docs, 'DOC_SETTLE_NS', 0), mock.patch.dict(dashboard._DOC_CACHE, clear=True):
            self.assertEqual(self.show()[0], 0)   # a `show` earlier in the same process leaves no scope behind
            before = dashboard.doc_item(self.root, 'docs/plans/2026-01-02-y.md')
            self.assertIn(later, before['title'])
            self.assertTrue(dashboard._DOC_CACHE, 'the row is kept, so the second read has something to invalidate')
            mark = dashboard._secrets_mark()
            os.environ['LATER_TOKEN'] = later   # restored by the `patch.dict` of `setUp`
            self.assertNotEqual(dashboard._secrets_mark(), mark)
            after = dashboard.doc_item(self.root, 'docs/plans/2026-01-02-y.md')
        self.assertNotIn(later, after['title'])
        self.assertIn('[REDACTED]', after['title'])

    def test_only_the_one_shot_commands_and_one_server_request_open_the_scope(self):
        """The one-shot commands and the one function that builds the answer to one server request: never the server, a handler method
        around it or a `Board`. The whole package: a scope reached through any name (`engine.secrets_scope`, an import alias) is seen too.
        Each mention counts, so a second one is seen also inside the allowed function or in a function nested in it. No mention outside a
        function (a module, a class body): an assignment there would give the scope a name that the list does not see."""
        def mentions(node):
            return (isinstance(node, ast.Name) and node.id == 'secrets_scope') or (isinstance(node, ast.Attribute) and node.attr == 'secrets_scope')

        package = CLI.parent / 'skillsync_workflow'
        opened, aliases, outside = [], [], []
        for path in sorted(package.rglob('*.py')):
            tree = ast.parse(path.read_text(encoding='utf-8'))
            aliases.extend(path.name for node in ast.walk(tree)
                           if isinstance(node, ast.alias) and node.name == 'secrets_scope' and node.asname)
            functions = [node for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))]
            for function in functions:
                if function.name != 'secrets_scope':
                    opened.extend((path.relative_to(package).as_posix(), function.name) for node in ast.walk(function) if mentions(node))
            inside = {id(node) for function in functions for node in ast.walk(function)}
            outside.extend(f'{path.relative_to(package).as_posix()}:{node.lineno}' for node in ast.walk(tree)
                           if mentions(node) and id(node) not in inside)
        self.assertEqual(aliases, [])
        self.assertEqual(outside, [], '`secrets_scope` is named outside a function: an alias by assignment (`_scope = secrets_scope`) '
                                      'would open the scope past the list of functions below')
        self.assertEqual([item for item in opened if item[0] == 'dashboard/http.py'], [('dashboard/http.py', '_status_answer')],
                         'in `dashboard/http.py` only `_status_answer` opens the scope, once: it covers the build of one answer, never a '
                         'write to the socket, a stream or the server')
        self.assertEqual(sorted(opened), [('backlog_cli.py', 'cmd_show'), ('dashboard/core.py', '_cmd_show'), ('dashboard/core.py', '_cmd_tests'),
                                          ('dashboard/http.py', '_status_answer'), ('status.py', '_cmd_status')])

class OnlyTheKernelReadsTheEnvironmentSecrets(unittest.TestCase):
    def test_every_other_module_takes_them_from_masking_secrets(self):
        holders = []
        for path in sorted((CLI.parent / 'skillsync_workflow').rglob('*.py')):
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                name = getattr(node, 'attr', None) or getattr(node, 'id', None) or (node.name if isinstance(node, ast.alias) else None)
                if name == '_environment_secrets' and path.name != 'common.py':
                    holders.append(f'{path.name}:{node.lineno}')
        self.assertEqual(holders, [])


if __name__ == '__main__':
    unittest.main()
