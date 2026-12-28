"""CORE-2120-SPEC-DRAFT-DOCTOR: `doctor` and `checkpoint --final` warn about a plan whose spec (its `Spec:` line) is not `implemented`.

`plan_text.spec_status_findings(plan_root, label, text, closing=False)` is the one check: a `done` plan whose spec is neither `implemented` nor
`superseded` gives `spec-not-implemented`; with `closing=True` (the closing of the run, the plan is usually still `in_progress`) a spec that is still
`draft` gives it. A spec path from the document that is rejected (absolute, with `..`, outside `docs/specs`, a link on the way) or a spec that cannot be
read or has no status gives `spec-unreadable`, never an exception. A plan without a `Spec:` line gives nothing. Read only: no file is written.
"""
import hashlib
import os
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import plan_text, quality  # noqa: E402
from test_skillsync_workflow import WorkflowFixture  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

SPEC_NAME = 'docs/specs/2026-12-24-x.md'
PLAN_NAME = '2026-12-24-x.md'


def plan(status='done', spec=SPEC_NAME, run='R1'):
    spec_line = f'Spec: {spec}\n' if spec is not None else ''
    return (f'# Plan: x\n\nStatus: {status}\nData: 2026-12-24\nPrzebieg: {run}\n{spec_line}\n'
            '## Progress\n\n- [x] S1 Step\n')


def spec(status='draft'):
    return f'# Spec: x\n\nStatus: {status}\nData: 2026-12-24\n\n## Problem\n\nText.\n'


def keys(reasons):
    return ' '.join(reasons)


class Check(unittest.TestCase):
    """The function alone, on a temporary plan repository."""

    def setUp(self):
        import tempfile
        self.temp = tempfile.TemporaryDirectory(prefix='skillsync-spec-draft-')
        self.addCleanup(self.temp.cleanup)
        self.repo = Path(self.temp.name) / 'repo'
        (self.repo / 'docs' / 'specs').mkdir(parents=True)
        (self.repo / 'docs' / 'plans').mkdir(parents=True)

    def put_spec(self, status='draft', name=SPEC_NAME):
        path = descend(self.repo, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(spec(status), encoding='utf-8')
        return path

    def check(self, text, closing=False):
        return plan_text.spec_status_findings(self.repo, f'docs/plans/{PLAN_NAME}', text, closing=closing)

    def test_a_done_plan_warns_for_a_spec_that_is_not_implemented(self):
        """K2."""
        for status in ('draft', 'approved'):
            with self.subTest(status):
                self.put_spec(status)
                found = self.check(plan('done'))
                self.assertEqual(len(found), 1, found)
                self.assertIn('spec-not-implemented', found[0])
                self.assertIn(SPEC_NAME, found[0])
                self.assertIn(status, found[0])

    def test_no_warning_for_an_implemented_or_superseded_spec_a_plan_without_spec_or_not_done(self):
        """K2."""
        for status in ('implemented', 'superseded'):
            with self.subTest(status):
                self.put_spec(status)
                self.assertEqual(self.check(plan('done')), [])
        self.put_spec('draft')
        self.assertEqual(self.check(plan('done', spec=None)), [])
        for status in ('draft', 'approved', 'in_progress', 'archived'):
            with self.subTest(plan=status):
                self.assertEqual(self.check(plan(status)), [])

    def test_the_closing_warns_for_a_draft_spec_only(self):
        """K3 (Q1): at the closing the plan is still in progress; only a spec that never left `draft` is said."""
        self.put_spec('draft')
        found = self.check(plan('in_progress'), closing=True)
        self.assertEqual(len(found), 1, found)
        self.assertIn('spec-not-implemented', found[0])
        self.assertIn('draft', found[0])
        for status in ('approved', 'implemented', 'superseded'):
            with self.subTest(status):
                self.put_spec(status)
                self.assertEqual(self.check(plan('in_progress'), closing=True), [])

    def test_a_rejected_path_is_never_read_and_says_spec_unreadable(self):
        """K4: absolute, `..`, outside `docs/specs`, not `.md`; the value of the line is not echoed."""
        outside = Path(self.temp.name) / 'outside.md'
        outside.write_text(spec('draft'), encoding='utf-8')
        (self.repo / 'docs' / 'other').mkdir()
        (self.repo / 'docs' / 'other' / 'x.md').write_text(spec('draft'), encoding='utf-8')
        cases = {'absolute': outside.as_posix(),
                 'dot-dot': 'docs/specs/../../../outside.md',
                 'outside docs/specs': 'docs/other/x.md',
                 'not markdown': 'docs/specs/x.txt',
                 'backslash': 'docs\\specs\\x.md',
                 'two words': 'docs/specs/x.md extra',
                 'drive colon': 'docs/specs/C:x.md',
                 'readme': 'docs/specs/README.md'}
        for written in ('x.txt', 'x.md', 'README.md'):   # files that would be read if the path were not rejected (a name with a colon cannot be made portably)
            child(self.repo / 'docs' / 'specs', written).write_text(spec('draft'), encoding='utf-8')
        for name, value in cases.items():
            with self.subTest(name):
                found = self.check(plan('done', spec=value))
                self.assertEqual(len(found), 1, found)
                self.assertIn('is not one docs/specs/<file>.md path', found[0])
                self.assertIn('spec-unreadable', found[0])
                self.assertNotIn(value, found[0])
                self.assertNotIn('outside.md', found[0])

    def test_a_spec_over_the_byte_limit_is_not_read(self):
        """K4: the read stops at `SPEC_MAX_BYTES`; a larger spec says spec-unreadable, not a status."""
        path = self.put_spec('draft')
        with path.open('a', encoding='utf-8') as handle:
            handle.write('x' * (plan_text.SPEC_MAX_BYTES + 1))
        found = self.check(plan('done'))
        self.assertEqual(len(found), 1, found)
        self.assertIn('larger than', found[0])
        self.assertIn('spec-unreadable', found[0])

    def test_one_definition_of_the_spec_status_words(self):
        """The words of `doctor` are the words of `status` (one definition, in `plan_text`)."""
        from skillsync_workflow import status
        self.assertIs(status.SPEC_STATUSES, plan_text.SPEC_STATUSES)
        self.assertIs(status.SPEC_LINE, plan_text.SPEC_LINE)
        self.assertIs(status.SPEC_FULL, plan_text.SPEC_FULL)

    def test_a_missing_or_statusless_spec_says_spec_unreadable(self):
        """Q3."""
        found = self.check(plan('done'))
        self.assertEqual(len(found), 1, found)
        self.assertIn('spec-unreadable', found[0])
        descend(self.repo, SPEC_NAME).write_text('# Spec without a status line\n', encoding='utf-8')
        found = self.check(plan('done'))
        self.assertEqual(len(found), 1, found)
        self.assertIn('spec-unreadable', found[0])

    def test_two_spec_lines_say_spec_unreadable(self):
        self.put_spec('draft')
        text = plan('done').replace(f'Spec: {SPEC_NAME}\n', f'Spec: {SPEC_NAME}\nSpec: {SPEC_NAME}\n')
        found = self.check(text)
        self.assertEqual(len(found), 1, found)
        self.assertIn('spec-unreadable', found[0])

    def test_a_linked_spec_file_is_not_read(self):
        """K4: a symlink in place of the spec file."""
        target = Path(self.temp.name) / 'target.md'
        target.write_text(spec('draft'), encoding='utf-8')
        try:
            descend(self.repo, SPEC_NAME).symlink_to(target)
        except (OSError, NotImplementedError):
            self.skipTest('symlinks unavailable')
        found = self.check(plan('done'))
        self.assertEqual(len(found), 1, found)
        self.assertIn('spec-unreadable', found[0])

    def test_a_linked_specs_directory_is_not_read(self):
        """K4: a directory symlink (a junction on Windows) in place of `docs/specs`."""
        target = Path(self.temp.name) / 'elsewhere'
        target.mkdir()
        child(target, Path(SPEC_NAME).name).write_text(spec('draft'), encoding='utf-8')
        specs = self.repo / 'docs' / 'specs'
        specs.rmdir()
        if os.name == 'nt':
            import _winapi
            _winapi.CreateJunction(str(target), str(specs))
            self.addCleanup(os.rmdir, specs)
        else:
            try:
                os.symlink(target, specs, target_is_directory=True)
            except (OSError, NotImplementedError):
                self.skipTest('symlinks unavailable')
        found = self.check(plan('done'))
        self.assertEqual(len(found), 1, found)
        self.assertIn('spec-unreadable', found[0])


class Doctor(WorkflowFixture):
    """`doctor` (through `quality.plan_closure_findings`) for a plan of `docs/plans` and for one registered outside the project."""

    def setUp(self):
        super().setUp()
        self.write('.gitignore', '.skillsync/\n')
        self.write('proof.txt', 'x\n')
        self.init_git()

    def spec_findings(self, found):
        return [(label, reason) for label, reason in found if 'spec-not-implemented' in reason or 'spec-unreadable' in reason]

    def test_a_done_plan_of_the_project_with_a_draft_spec(self):
        """K1, K2."""
        self.write(f'docs/plans/{PLAN_NAME}', plan('done'))
        self.write(SPEC_NAME, spec('draft'))
        found = self.spec_findings(quality.plan_closure_findings(self.root))
        self.assertEqual([label for label, _ in found], [f'docs/plans/{PLAN_NAME}'], found)
        self.assertIn('spec-not-implemented', found[0][1])
        report = self.report('doctor')
        messages = [f.get('reason', '') for f in report['findings'] if f['level'] == 'warning']
        self.assertTrue(any('spec-not-implemented' in m for m in messages), report['findings'])
        self.write(SPEC_NAME, spec('implemented'))
        self.assertEqual(self.spec_findings(quality.plan_closure_findings(self.root)), [])

    def test_a_done_plan_registered_outside_the_project(self):
        """K1, K2: the spec is read below the plan repository (the directory above `docs/plans`), never below the project."""
        ops = self.base / 'ops'
        external = ops / 'docs' / 'plans' / PLAN_NAME
        external.parent.mkdir(parents=True)
        external.write_text(plan('in_progress'), encoding='utf-8')
        (ops / 'docs' / 'specs').mkdir(parents=True)
        descend(ops, SPEC_NAME).write_text(spec('draft'), encoding='utf-8')
        self.write(SPEC_NAME, spec('implemented'))   # a spec of the same name in the project must not be the one read
        self.report('checkpoint', '--run-id', 'R1', '--step', 'S1', '--status', 'PASS', '--next', 'n', '--evidence', 'proof.txt',
                    '--plan', str(external))
        external.write_text(plan('done'), encoding='utf-8')
        found = self.spec_findings(quality.plan_closure_findings(self.root))
        self.assertEqual([label for label, _ in found], [f'external:{PLAN_NAME}'], found)
        self.assertIn('spec-not-implemented', found[0][1])
        descend(ops, SPEC_NAME).write_text(spec('implemented'), encoding='utf-8')
        self.assertEqual(self.spec_findings(quality.plan_closure_findings(self.root)), [])

    def test_a_registered_plan_next_to_project_plans(self):
        """The project has its own `docs/plans`: the registered plan is still read."""
        self.write('docs/plans/2026-12-01-other.md', plan('done', spec=None, run='R0'))
        ops = self.base / 'ops'
        external = ops / 'docs' / 'plans' / PLAN_NAME
        external.parent.mkdir(parents=True)
        external.write_text(plan('in_progress'), encoding='utf-8')
        (ops / 'docs' / 'specs').mkdir(parents=True)
        descend(ops, SPEC_NAME).write_text(spec('approved'), encoding='utf-8')
        self.report('checkpoint', '--run-id', 'R1', '--step', 'S1', '--status', 'PASS', '--next', 'n', '--evidence', 'proof.txt',
                    '--plan', str(external))
        external.write_text(plan('done'), encoding='utf-8')
        found = self.spec_findings(quality.plan_closure_findings(self.root))
        self.assertEqual([label for label, _ in found], [f'external:{PLAN_NAME}'], found)


    def register(self, external, run):
        self.report('checkpoint', '--run-id', run, '--step', 'S1', '--status', 'PASS', '--next', 'n', '--evidence', 'proof.txt',
                    '--plan', str(external))

    def test_a_plan_of_the_project_registered_with_plan_warns_once(self):
        """A run that registers a file of `docs/plans` of the project: that plan is read once, as a plan of the project."""
        own = self.write(f'docs/plans/{PLAN_NAME}', plan('in_progress'))
        self.write(SPEC_NAME, spec('draft'))
        self.register(own, 'R1')
        own.write_text(plan('done'), encoding='utf-8')
        found = self.spec_findings(quality.plan_closure_findings(self.root))
        self.assertEqual([label for label, _ in found], [f'docs/plans/{PLAN_NAME}'], found)

    def test_one_external_plan_registered_by_two_runs_warns_once(self):
        """The plan names one run in its `Przebieg:` line, so only that run keeps it (`external_plan_of_run`): one warning, not two."""
        ops = self.base / 'ops'
        external = ops / 'docs' / 'plans' / PLAN_NAME
        external.parent.mkdir(parents=True)
        (ops / 'docs' / 'specs').mkdir(parents=True)
        descend(ops, SPEC_NAME).write_text(spec('draft'), encoding='utf-8')
        for run in ('R1', 'R2'):
            external.write_text(plan('in_progress', run=run), encoding='utf-8')
            self.register(external, run)
        external.write_text(plan('done', run='R2'), encoding='utf-8')
        found = self.spec_findings(quality.plan_closure_findings(self.root))
        self.assertEqual([label for label, _ in found], [f'external:{PLAN_NAME}'], found)

    def test_a_link_in_docs_plans_does_not_hide_the_registered_plan(self):
        """A symlink in `docs/plans` to the registered plan is not read as a plan of the project, so the registered one is still checked."""
        ops = self.base / 'ops'
        external = ops / 'docs' / 'plans' / PLAN_NAME
        external.parent.mkdir(parents=True)
        external.write_text(plan('in_progress'), encoding='utf-8')
        (ops / 'docs' / 'specs').mkdir(parents=True)
        descend(ops, SPEC_NAME).write_text(spec('draft'), encoding='utf-8')
        self.register(external, 'R1')
        external.write_text(plan('done'), encoding='utf-8')
        link = self.root / 'docs' / 'plans' / PLAN_NAME
        link.parent.mkdir(parents=True, exist_ok=True)
        try:
            link.symlink_to(external)
        except (OSError, NotImplementedError):
            self.skipTest('symlinks unavailable')
        found = self.spec_findings(quality.plan_closure_findings(self.root))
        self.assertEqual([label for label, _ in found], [f'external:{PLAN_NAME}'], found)


class Closing(WorkflowFixture):
    """`checkpoint --final`: the warning is in `warnings`, the exit code and the `final` record do not change, no file is written (K3)."""

    def setUp(self):
        super().setUp()
        self.write('.gitignore', '.skillsync/\n')
        self.write('proof.txt', 'x\n')
        self.init_git()

    def final(self):
        return self.report('checkpoint', '--run-id', 'R1', '--step', 'final', '--status', 'PASS', '--next', 'n', '--evidence', 'proof.txt', '--final')

    def test_the_closing_of_a_plan_of_the_project_says_the_draft_spec(self):
        self.write(f'docs/plans/{PLAN_NAME}', plan('in_progress'))
        spec_path = self.write(SPEC_NAME, spec('draft'))
        before = hashlib.sha256(spec_path.read_bytes()).hexdigest()
        result = self.final()
        self.assertEqual(result['status'], 'PASS')
        self.assertTrue(result['record'].get('final'))
        self.assertTrue(any('spec-not-implemented' in w for w in result.get('warnings', [])), result.get('warnings'))
        self.assertEqual(hashlib.sha256(spec_path.read_bytes()).hexdigest(), before)

    def test_the_closing_of_a_registered_plan_says_the_draft_spec(self):
        ops = self.base / 'ops'
        external = ops / 'docs' / 'plans' / PLAN_NAME
        external.parent.mkdir(parents=True)
        external.write_text(plan('in_progress'), encoding='utf-8')
        (ops / 'docs' / 'specs').mkdir(parents=True)
        descend(ops, SPEC_NAME).write_text(spec('draft'), encoding='utf-8')
        self.report('checkpoint', '--run-id', 'R1', '--step', 'S1', '--status', 'PASS', '--next', 'n', '--evidence', 'proof.txt',
                    '--plan', str(external))
        result = self.final()
        self.assertTrue(any('spec-not-implemented' in w for w in result.get('warnings', [])), result.get('warnings'))

    def test_no_warning_for_an_approved_spec_at_the_closing(self):
        self.write(f'docs/plans/{PLAN_NAME}', plan('in_progress'))
        self.write(SPEC_NAME, spec('approved'))
        result = self.final()
        self.assertFalse(any('spec-not-implemented' in w or 'spec-unreadable' in w for w in result.get('warnings', [])), result.get('warnings'))


if __name__ == '__main__':
    unittest.main()
