"""CORE-2900-PLAN-READ-B, R1: the readers of run files, prototypes, git and drafts never read a file from outside the tree.

Contract (spec K1-K8): for each reader B1-B10 a link that is already there (S), a regular file replaced by a link right before it is opened (L)
and a file deleted right before it is opened (D) must not hand out the content of a file outside the project, and must not end in an unhandled
exception (except the ones the spec names). Every case has a positive control (K): the same content as a regular file inside the tree IS
visible, so a negative result proves something. The window is simulated by a hook that runs `change` once, right before the first open of the
target (through `open`, `Path.open/read_*` and `os.open`, so it also fires for the reader that walks the path by descriptors)."""
import builtins
import json
import os
import pathlib
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from layers_helpers import needs_os_symlinks  # noqa: E402
from tmp_paths import child  # noqa: E402
from skillsync_workflow import dashboard as engine  # noqa: E402
from skillsync_workflow import plan_docs  # noqa: E402
from skillsync_workflow import dashboard_agents as agents  # noqa: E402
from skillsync_workflow import feedback  # noqa: E402
from skillsync_workflow import runs as runs_mod  # noqa: E402
from skillsync_workflow.testing import test_events as tev  # noqa: E402
from skillsync_workflow.testing import test_gate  # noqa: E402
import test_skillsync_dashboard_server as kit  # noqa: E402

CANARY = 'CANARYOUTSIDE'
SHA = 'a' * 40
NOW = '2026-12-06T10:00:00+00:00'


class Window:
    """Runs `change` once, right before the first open of `target` (after the checks of the reader, before its read)."""

    def __init__(self, target, change):
        self.target, self.change, self.fired = str(target), change, False

    def hit(self, path, by_name=False):
        path = os.fspath(path)
        if not self.fired and (path == self.target or (by_name and path == os.path.basename(self.target))):
            self.fired = True
            self.change()

    def __enter__(self):
        self.saved = (builtins.open, pathlib.Path.read_text, pathlib.Path.read_bytes, pathlib.Path.open, os.open)
        me, (o_open, o_text, o_bytes, o_popen, o_osopen) = self, self.saved

        def op(file, *a, **k):
            if isinstance(file, (str, os.PathLike)):
                me.hit(file)
            return o_open(file, *a, **k)

        def rt(self_, *a, **k):
            me.hit(self_)
            return o_text(self_, *a, **k)

        def rb(self_, *a, **k):
            me.hit(self_)
            return o_bytes(self_, *a, **k)

        def po(self_, *a, **k):
            me.hit(self_)
            return o_popen(self_, *a, **k)

        def oo(path, flags, *a, **k):
            if isinstance(path, (str, os.PathLike)):
                me.hit(path, by_name=k.get('dir_fd') is not None)
            return o_osopen(path, flags, *a, **k)
        builtins.open, pathlib.Path.read_text, pathlib.Path.read_bytes, pathlib.Path.open, os.open = op, rt, rb, po, oo
        return self

    def __exit__(self, *_):
        builtins.open, pathlib.Path.read_text, pathlib.Path.read_bytes, pathlib.Path.open, os.open = self.saved


class Case(unittest.TestCase):
    """A project (the dashboard fixture) and a directory outside it, in one temporary directory."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='planread-b-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.root = kit.make_project(self.tmp)
        self.outside = self.tmp / 'outside'
        self.outside.mkdir()
        self.run = self.root / kit.RUN
        self.run_id = self.run.name
        if hasattr(engine, '_RECORD_CACHE'):
            engine._RECORD_CACHE.clear()

    def put(self, rel, body):
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body, encoding='utf-8')
        return path

    def out(self, name, body):
        path = child(self.outside, name)
        path.write_text(body, encoding='utf-8')
        return path

    def swap_for_link(self, target, outside):
        spare = child(self.tmp, f'spare-{abs(hash(str(target)))}')
        spare.unlink(missing_ok=True)
        spare.symlink_to(outside)
        os.replace(spare, target)

    def seen(self, call, marker=CANARY):
        """`(visible, error)`: whether `marker` is in the JSON of the result, and the exception the call raised, if any."""
        try:
            value = call()
        except Exception as error:   # noqa: BLE001
            return False, error
        return marker.lower() in json.dumps(value, ensure_ascii=False, default=str).lower(), None

    def triad(self, setup, call, *, marker=CANARY, allowed=(), deleted=None):
        """K, S, L, D of one reader. `setup()` -> `(target, outside_file)` where target holds harmless content; `allowed` are the exception types
        a refusal may raise (S and L); `deleted` the ones D may raise (default: none)."""
        target, outside = setup()
        target.write_bytes(outside.read_bytes())
        visible, error = self.seen(call, marker)
        self.assertIsNone(error, f'positive control raised {error!r}')
        self.assertTrue(visible, 'positive control: the content of a regular file in the tree must be visible')
        for name in ('S', 'L', 'D'):
            self.setUp()
            target, outside = setup()
            if name == 'S':
                target.unlink()
                target.symlink_to(outside)
                visible, error = self.seen(call, marker)
            elif name == 'L':
                with Window(target, lambda: self.swap_for_link(target, outside)) as window:
                    visible, error = self.seen(call, marker)
                self.assertTrue(window.fired, 'L: the swap did not happen, the case proves nothing')
            else:
                with Window(target, lambda: target.unlink(missing_ok=True)) as window:
                    visible, error = self.seen(call, marker)
                self.assertTrue(window.fired, 'D: the deletion did not happen, the case proves nothing')
            self.assertFalse(visible, f'{name}: the content of a file outside the tree is visible')
            if error is not None:
                self.assertIsInstance(error, tuple(deleted or ()) if name == 'D' else tuple(allowed) or (), f'{name}: unhandled {error!r}')


@needs_os_symlinks
class Readers(Case):
    def test_b1_prototype_title(self):
        def setup():
            target = self.put('docs/prototypes/p1/prototype.json', json.dumps({'title': 'plain', 'requirements': kit.SPEC}))
            return target, self.out('p.json', json.dumps({'title': f'{CANARY} title', 'requirements': kit.SPEC}))
        self.triad(setup, lambda: engine.prototype_title(self.root / 'docs/prototypes/p1'))

    def test_b2_find_prototype_does_not_follow_a_swapped_link(self):
        def setup():
            target = self.put('docs/prototypes/p1/prototype.json', json.dumps({'title': 'x', 'requirements': 'docs/specs/other.md'}))
            return target, self.out('p.json', json.dumps({'title': 'x', 'requirements': kit.SPEC}))
        self.triad(setup, lambda: {'found': (engine.find_prototype(self.root, kit.SPEC) or '').replace('docs/prototypes/p1', CANARY)})

    def test_b2_read_questions(self):
        ops = {'questionsFormat': 1, 'operations': [{'id': 'o1', 'at': NOW, 'questionId': f'{CANARY}-q', 'type': 'ask'}]}

        def setup():
            target = self.put('docs/prototypes/p1/questions.json', json.dumps({'questionsFormat': 1, 'operations': []}))
            return target, self.out('q.json', json.dumps(ops))

        def call():
            value = engine._read_questions(self.root / 'docs/prototypes/p1/questions.json')
            return None if value is None else {'asked': list(value[0]), 'closed': value[1]}
        self.triad(setup, call)

    def test_b3_run_approvals(self):
        def setup():
            target = self.put(f'{kit.RUN}/approvals.jsonl', json.dumps({'word': 'CP', 'at': NOW, 'sha': SHA, 'by': 'ok'}) + '\n')
            return target, self.out('a.jsonl', json.dumps({'word': 'CP', 'at': NOW, 'sha': 'd' * 40, 'by': CANARY}) + '\n')
        self.triad(setup, lambda: engine.run_approvals(self.root, self.run_id), marker='d' * 40)

    def test_b4_agents_tail(self):
        event = json.dumps({'v': 1, 'ev': 'start', 'agent': 'a-77', 't': NOW, 'role': 'implementer', 'kind': 'subagent', 'step': 'S1', 'report': f'{CANARY}.md'}) + '\n'

        def setup():
            return self.put(f'{kit.RUN}/agents.jsonl', ''), self.out('agents.jsonl', event)
        self.triad(setup, lambda: [line.decode() for line in (agents._tail(self.run / 'agents.jsonl') or [])])

    def test_b5_read_attempt(self):
        attempt = json.dumps({'v': 1, 't': 'collected', 'total': 1, 'names': [CANARY]}) + '\n'

        def setup():
            return self.put(f'{kit.RUN}/tests/1.jsonl', json.dumps({'v': 1, 't': 'start', 'at': NOW}) + '\n'), self.out('1.jsonl', attempt)
        self.triad(setup, lambda: {'state': repr(vars(tev.read_attempt(self.run / 'tests/1.jsonl'))), 'events': repr(tev.read_events(self.run / 'tests/1.jsonl'))})

    def test_b4_metrics_rows(self):
        event = json.dumps({'v': 1, 'ev': 'start', 'agent': 'a-77', 't': NOW, 'role': 'implementer', 'kind': 'run', 'step': CANARY}) + '\n'

        def setup():
            return self.put(f'{kit.RUN}/agents.jsonl', ''), self.out('agents.jsonl', event)
        self.triad(setup, lambda: agents.metrics_rows(self.run) or [])

    def record(self, **fields):
        base = {'step': 'S1', 'status': 'PASS', 'next': 'n', 'recorded_at': NOW, 'provenance': 'x', 'attempt': 1, 'cost': None, 'duration_seconds': 60,
                'fingerprint': {'digest': 'b' * 64, 'head': None}, 'evidence': [{'path': 'a.txt', 'sha256': 'c' * 64}]}
        return json.dumps({'schema_version': 1, 'checkpoints': [{**base, **fields}]})

    def test_b6_runs_read_a_link_is_refused_and_a_deleted_file_is_an_empty_record(self):
        path = f'.skillsync/runs/{self.run_id}.json'

        def setup():
            return self.put(path, json.dumps({'schema_version': 1, 'checkpoints': []})), self.out('r.json', self.record(next=f'{CANARY} next'))
        self.triad(setup, lambda: runs_mod._read(self.root.joinpath(path)), allowed=(ValueError,))
        self.setUp()
        target, _ = setup()
        with Window(target, target.unlink):
            self.assertEqual(runs_mod._read(self.root.joinpath(path)), {'schema_version': 1, 'checkpoints': []})   # D on a read = no file, as before the file existed

    def test_b6_record_file_and_its_cache_are_not_poisoned(self):
        path = f'.skillsync/runs/{self.run_id}.json'

        def setup():
            return self.put(path, json.dumps({'schema_version': 1, 'checkpoints': []})), self.out('r3.json', self.record(step='S2b', recorded_at='2030-01-01T00:00:00+00:00'))
        self.triad(setup, lambda: {str(k): v for k, v in engine._record_file(self.root.joinpath(path)).items()}, marker='s2b')
        self.setUp()   # K3: the replacement is swapped back, the next read must be of the regular file, not of the cache of the link
        target, outside = setup()
        target.write_text(self.record(step='S2b', recorded_at='2030-01-01T00:00:00+00:00'), encoding='utf-8')
        with Window(target, lambda: self.swap_for_link(target, outside)):
            engine._record_file(target)
        target.unlink()
        target.write_text(json.dumps({'schema_version': 1, 'checkpoints': []}), encoding='utf-8')
        self.assertEqual(engine._record_file(target), {})

    def test_b6_record_file_keeps_no_stamp_of_a_file_replaced_between_the_lstat_and_the_open(self):
        """The entry is looked up with the stamp of `lstat`; when the file read is not the one `lstat` saw, the entry has no stamp (never a hit)
        and the next call reads again and keeps the stamp of `lstat` of the file it read."""
        path = f'.skillsync/runs/{self.run_id}.json'
        target = self.put(path, json.dumps({'schema_version': 1, 'checkpoints': []}))
        other = self.out('other.json', self.record(step='S2b', recorded_at='2030-01-01T00:00:00+00:00'))
        engine._RECORD_CACHE.clear()
        saved = engine.DOC_SETTLE_NS
        engine.DOC_SETTLE_NS = plan_docs.DOC_SETTLE_NS = -10 ** 12   # M3: `plan_docs` reads its own name; negative: a file stamped a tick ahead of the clock (Windows) still counts as settled
        try:
            with Window(target, lambda: os.replace(other, target)) as window:   # another REGULAR file takes the place between the lstat and the open
                found = engine._record_file(target)
            self.assertTrue(window.fired)
            self.assertIn('S2b', {str(k) for k in found})
            self.assertIsNone(engine._RECORD_CACHE[str(target)][0], 'no stamp: the lstat saw another file than the one that was read')
            real, reads = runs_mod._read, []
            with mock.patch.object(runs_mod, '_read', lambda p, **kw: (reads.append(p.name), real(p, **kw))[1]):
                self.assertIn('S2b', {str(k) for k in engine._record_file(target)})
                self.assertEqual(engine._RECORD_CACHE[str(target)][0], engine._doc_stamp(target.lstat()), 'the stamp of lstat of the file read')
                self.assertIn('S2b', {str(k) for k in engine._record_file(target)})
            self.assertEqual(reads, [target.name], 'read again once, then answered from the cache')
        finally:
            engine.DOC_SETTLE_NS = plan_docs.DOC_SETTLE_NS = saved
            engine._RECORD_CACHE.clear()

    def test_b7_build_metrics_records(self):
        path = f'.skillsync/runs/{self.run_id}.json'

        def setup():
            return self.put(path, json.dumps({'schema_version': 1, 'checkpoints': []})), self.out('r.json', self.record(step='1.1', status='FAIL', cause_key=f'{CANARY.lower()}-cause'))
        self.triad(setup, lambda: engine.build_metrics(self.root, self.run_id), allowed=(engine.MetricsBlocked,), deleted=(engine.MetricsBlocked,))

    def test_b7_build_metrics_checkpoints_md_deleted_is_metrics_blocked(self):
        target = self.run / 'checkpoints.md'
        target.write_text('RUN=2026-12-06T09:00:00+00:00\n- 09:05 zrobione 1.1: plain\n', encoding='utf-8')
        with Window(target, target.unlink):
            try:
                engine.build_metrics(self.root, self.run_id)
            except engine.MetricsBlocked:
                pass   # K6: the named error, not a raw FileNotFoundError
            except FileNotFoundError as error:
                self.fail(f'raw {error!r}')

    def test_b8_read_git_head_and_config(self):
        def head():
            target = self.root / '.git/HEAD'
            return target, self.out('HEAD', f'ref: refs/heads/{CANARY}\n')
        self.triad(head, lambda: engine.read_git(self.root))
        self.setUp()

        def config():
            target = self.put('.git/config', '[remote "origin"]\n\turl = https://github.com/o/r\n')
            return target, self.out('config', f'[remote "origin"]\n\turl = https://github.com/{CANARY}/repo\n')
        self.triad(config, lambda: engine.read_git(self.root))

    def test_b9_feedback_read_json_file(self):
        def setup():
            store = self.root / '.skillsync/feedback'
            store.mkdir(parents=True, exist_ok=True)
            from test_skillsync_feedback_azure import DRAFT
            feedback.save_draft(str(store), DRAFT, 'F1')
            target = Path(feedback.preview_path(str(store), 'F1'))
            target.write_text(json.dumps({'sha': SHA, 'at': NOW, 'view': 'plain'}), encoding='utf-8')
            return target, self.out('prev.json', json.dumps({'sha': SHA, 'at': NOW, 'view': f'{CANARY} view'}))
        self.triad(setup, lambda: feedback.read_json_file(feedback.preview_path(str(self.root / '.skillsync/feedback'), 'F1')),
                   allowed=(feedback.FeedbackError,), deleted=(feedback.FeedbackError,))

    def test_b10_a_link_to_checkpoints_md_does_not_change_activity_or_the_chosen_run(self):
        target = self.run / 'checkpoints.md'
        before = [p['activity'] for p in engine.list_plans(self.root) if p['run'] == self.run_id]
        outside = self.out('c.md', 'x\n')
        os.utime(outside, (4_000_000_000, 4_000_000_000))
        target.unlink()
        target.symlink_to(outside)
        after = [p['activity'] for p in engine.list_plans(self.root) if p['run'] == self.run_id]
        self.assertNotEqual(after, [4_000_000_000.0], 'activity follows the mtime of a file outside the tree')
        self.assertTrue(all(value is None or value < 4_000_000_000 for value in after), after)
        self.assertIsNotNone(before)

    def test_b10_choose_run_act_skips_a_linked_checkpoints_md(self):
        directory = self.root / '.skillsync/runs/2026-12-01-orphan'
        directory.mkdir(parents=True)
        target = directory / 'checkpoints.md'
        target.write_text('x\n', encoding='utf-8')
        os.utime(target, (1.0, 1.0))
        outside = self.out('c2.md', 'x\n')
        os.utime(outside, (4_000_000_000, 4_000_000_000))
        base = engine.choose_run_act(self.root, [], [], {'mtime': 1_000_000.0})
        target.unlink()
        target.symlink_to(outside)
        self.assertEqual(engine.choose_run_act(self.root, [], [], {'mtime': 1_000_000.0}), base)


@needs_os_symlinks
class Page(Case):
    """K2: what the page (`build_status`) shows."""

    def status(self):
        return engine.build_status(self.root, manifest={}, lang='en')

    def test_prototype_title_head_and_config_as_links_show_nothing_from_outside(self):
        proto = self.put('docs/prototypes/p1/prototype.json', json.dumps({'title': 'plain', 'requirements': kit.SPEC}))
        proto.unlink()
        proto.symlink_to(self.out('p.json', json.dumps({'title': f'{CANARY} title', 'requirements': kit.SPEC})))
        head = self.root / '.git/HEAD'
        head.unlink()
        head.symlink_to(self.out('HEAD', f'ref: refs/heads/{CANARY}\n'))
        config = self.put('.git/config', '')
        config.unlink()
        config.symlink_to(self.out('config', f'[remote "origin"]\n\turl = https://github.com/{CANARY}/repo\n'))
        self.assertNotIn(CANARY.lower(), json.dumps(self.status(), default=str).lower())


class Gate(Case):
    """K4: the gate of the `[T]` steps does not take a proof from a file outside the tree."""

    @needs_os_symlinks
    def test_an_attempt_file_that_is_a_link_gives_no_state(self):
        attempt = json.dumps({'v': 1, 't': NOW, 'ev': 'start', 'id': 'x', 'name': 'x'}) + '\n'
        target = self.put(f'{kit.RUN}/tests/1.jsonl', attempt)
        target.unlink()
        target.symlink_to(self.out('1.jsonl', attempt))
        events, offset, _ = tev.read_events(target)
        self.assertEqual((events, offset), ([], 0), 'a link to a file outside the tree is not a proof')

    @needs_os_symlinks
    def test_gate_takes_no_proof_from_a_link(self):
        passing = [json.dumps({'v': 1, 't': 'start', 'at': NOW, 'run': self.run_id, 'step': 'S1'}),
                   json.dumps({'v': 1, 't': 'end', 'at': NOW, 'exit': 0, 'status': 'PASS'})]
        target = self.put(f'{kit.RUN}/tests/S1/1.jsonl', '\n'.join(passing) + '\n')
        self.assertEqual([n for n, _ in test_gate.passing_attempts(self.root, self.run_id, 'S1')], [1], 'positive control: the regular file is a proof')
        target.unlink()
        target.symlink_to(self.out('1.jsonl', '\n'.join(passing) + '\n'))
        self.assertEqual(test_gate.passing_attempts(self.root, self.run_id, 'S1'), [])
        problem = test_gate.evidence_problem(self.root, self.run_id, 'S1', [f'.skillsync/runs/{self.run_id}/tests/S1/1.jsonl'])
        self.assertIsNotNone(problem, 'a link to a file outside the tree must not satisfy the gate')


@needs_os_symlinks
class Writer(Case):
    """The writer of the record file (`checkpoint` under the lock) does not overwrite what it could not read."""

    def path(self):
        return f'.skillsync/runs/{self.run_id}.json'

    def setup(self):
        target = self.put(self.path(), json.dumps({'schema_version': 1, 'checkpoints': []}))
        return target, self.out('r.json', json.dumps({'schema_version': 1, 'checkpoints': []}))

    def test_a_vanished_file_is_an_error_for_a_writer(self):
        target, _ = self.setup()
        with Window(target, target.unlink):
            with self.assertRaises(FileNotFoundError):
                runs_mod._read(self.root.joinpath(self.path()), writing=True)

    def test_a_file_swapped_for_a_link_is_refused_for_a_writer(self):
        target, outside = self.setup()
        before = outside.read_bytes()
        with Window(target, lambda: self.swap_for_link(target, outside)):
            with self.assertRaises((ValueError, OSError)):
                runs_mod._read(self.root.joinpath(self.path()), writing=True)
        self.assertEqual(outside.read_bytes(), before, 'the file outside the tree is untouched')

    def test_checkpoint_error_is_readable(self):
        target, outside = self.setup()
        target.unlink()
        target.symlink_to(outside)
        with self.assertRaises(ValueError) as caught:
            runs_mod._read(self.root.joinpath(self.path()), writing=True)
        self.assertIn('symlink', str(caught.exception))


class Worktree(Case):
    """K8: a `.git` file with `gitdir:` (a legal redirection) still reads the branch, the head and the origin."""

    def test_git_file_redirects_to_a_git_directory_outside_the_project(self):
        git = self.tmp / 'gitdirs' / 'wt'
        (git / 'refs/heads').mkdir(parents=True)
        (git / 'HEAD').write_text('ref: refs/heads/feature-x\n', encoding='utf-8')
        (git / 'refs/heads/feature-x').write_text('b' * 40 + '\n', encoding='utf-8')
        (git / 'config').write_text('[remote "origin"]\n\turl = https://github.com/o/r\n', encoding='utf-8')
        shutil.rmtree(self.root / '.git', ignore_errors=True)
        (self.root / '.git').write_text(f'gitdir: {git}\n', encoding='utf-8')
        info = engine.read_git(self.root)
        self.assertEqual((info['branch'], info['head']), ('feature-x', 'b' * 12))
        self.assertEqual((info['remote'] or {}).get('repo'), 'https://github.com/o/r')


if __name__ == '__main__':
    unittest.main()
