"""180-A: the events of a test run (`skillsync_workflow/test_events.py`): files, limits, mask, partial lines, parallel attempts."""
import json
import os
import re
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skillsync_workflow.testing import test_adapters, test_events as ev  # noqa: E402

FIXTURES = ROOT / 'tests' / 'fixtures' / 'test-runs'


def fake_secret():
    return '-'.join(['zq9x', 'wv8y', 'ut7s', 'rp6q'])


class WindowsProcessState(unittest.TestCase):
    """180-W: the liveness probe of Windows (`OpenProcess` + `GetExitCodeProcess`); the logic with a fake `kernel32` everywhere, the real calls on Windows."""

    class Kernel:
        def __init__(self, handle=1, error=0, code=ev.STILL_ACTIVE, ok=True):
            self.handle, self.error, self.code, self.ok, self.closed, self.opened = handle, error, code, ok, [], []

        def get_last_error(self):
            return self.error

        def new_dword(self):
            return mock.Mock(value=0)

        @staticmethod
        def byref(value):
            return value

        def OpenProcess(self, access, inherit, pid):
            self.opened.append((access, inherit, pid))
            return self.handle

        def GetExitCodeProcess(self, handle, reference):
            reference.value = self.code
            return self.ok

        def CloseHandle(self, handle):
            self.closed.append(handle)

    def state(self, **kwargs):
        kernel = self.Kernel(**kwargs)
        return ev.windows_process_state(4242, kernel), kernel

    def test_a_running_process_is_alive_and_the_handle_is_closed(self):
        result, kernel = self.state()
        self.assertIs(result, True)
        self.assertEqual((kernel.opened, kernel.closed), ([(ev.PROCESS_QUERY_LIMITED_INFORMATION, False, 4242)], [1]))

    def test_an_exited_process_is_not_alive_even_when_a_handle_is_still_open(self):
        result, kernel = self.state(code=0)
        self.assertIs(result, False)
        self.assertEqual(kernel.closed, [1])
        self.assertIs(self.state(code=-1073741510 & 0xFFFFFFFF)[0], False)   # killed by Ctrl+C

    def test_no_such_process_is_false_access_denied_is_alive_anything_else_is_unknown(self):
        self.assertIs(self.state(handle=0, error=ev.ERROR_INVALID_PARAMETER)[0], False)
        self.assertIs(self.state(handle=0, error=ev.ERROR_ACCESS_DENIED)[0], True)
        self.assertIsNone(self.state(handle=0, error=1234)[0])
        result, kernel = self.state(ok=False)
        self.assertIsNone(result)
        self.assertEqual(kernel.closed, [1])   # the handle is closed on every path

    def test_a_number_that_no_pid_can_be_is_false_without_a_call(self):
        kernel = self.Kernel()
        for pid in (0, -5, 2 ** 32, 10 ** 12, True.__class__, None, 1.5):
            with self.subTest(pid=pid):
                self.assertIs(ev.windows_process_state(pid, kernel), False)
        self.assertEqual(kernel.opened, [])

    def test_the_real_probe_of_this_system(self):
        import subprocess
        self.assertIs(ev.process_state(os.getpid()), True)
        self.assertIs(ev.process_state(10 ** 12), False)
        child = subprocess.Popen([sys.executable, '-c', 'pass'])
        child.wait()
        self.assertIs(ev.process_state(child.pid), False)   # exited (on Windows its handle may still be open here)
        if sys.platform == 'win32':   # the calls of this module itself, not only the generic entry point
            self.assertIs(ev.windows_process_state(os.getpid()), True)
            self.assertIs(ev.windows_process_state(10 ** 12), False)
            self.assertIs(ev.windows_process_state(child.pid), False)


class EventFiles(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='test-events-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def attempt(self, step='F1.1', mask=False):
        path, number = ev.new_attempt(self.root, 'run-1', step)
        return path, number, ev.EventWriter(path, mask=mask)

    def test_path_layout_and_validation(self):
        path, number, writer = self.attempt('F5.4')
        self.addCleanup(writer.close)
        self.assertEqual(path, self.root / '.skillsync/runs/run-1/tests/F5.4/1.jsonl')
        self.assertEqual(number, 1)
        self.assertEqual(ev.new_attempt(self.root, 'run-1', None)[0].parent.name, '_none')
        for bad in ('../x', 'a b', 'a/b', ''):
            with self.assertRaises(ValueError):
                ev.step_directory(self.root, 'run-1', bad)
        with self.assertRaises(ValueError):
            ev.step_directory(self.root, '../run', 'F1.1')

    def _refusing_open(self, refusals):
        real, left = os.open, [refusals]

        def fake(path, flags, *args, **kwargs):
            if str(path).endswith('.jsonl') and left[0] > 0:
                left[0] -= 1
                error = PermissionError(13, 'Access is denied')
                error.winerror = 5
                raise error
            return real(path, flags, *args, **kwargs)
        return fake, left

    def test_a_transient_permission_refusal_of_a_new_attempt_is_retried_on_windows(self):
        from skillsync_workflow import locks
        fake, left = self._refusing_open(3)
        with mock.patch.object(locks, '_WINDOWS', True), mock.patch.object(os, 'open', fake):
            path, number = ev.new_attempt(self.root, 'run-1', 'F1.1')
        self.assertEqual((left[0], number), (0, 1))
        self.assertTrue(path.is_file())

    def test_a_lasting_permission_refusal_of_a_new_attempt_is_raised(self):
        from skillsync_workflow import locks
        fake, _ = self._refusing_open(10 ** 6)
        with mock.patch.object(locks, '_WINDOWS', True), mock.patch.object(locks, 'TRANSIENT_RETRY_SECONDS', 0.05), \
                mock.patch.object(os, 'open', fake):
            with self.assertRaises(PermissionError):
                ev.new_attempt(self.root, 'run-1', 'F1.1')

    def test_an_existing_attempt_still_takes_the_next_number_on_windows(self):
        from skillsync_workflow import locks
        first, _ = ev.new_attempt(self.root, 'run-1', 'F1.1')
        real = ev._is_number
        with mock.patch.object(locks, '_WINDOWS', True), mock.patch.object(ev, '_is_number', lambda text: False):
            # the directory scan sees no files, so the loop starts at 1 and meets `1.jsonl`: `FileExistsError` is not retried, the number grows
            path, number = ev.new_attempt(self.root, 'run-1', 'F1.1')
        self.assertTrue(real('1'))
        self.assertEqual((first.name, path.name, number), ('1.jsonl', '2.jsonl', 2))

    def test_symlink_on_the_way_is_refused(self):
        real = self.root / 'elsewhere'
        real.mkdir()
        (self.root / '.skillsync').mkdir()
        os.symlink(real, self.root / '.skillsync/runs')
        with self.assertRaises(ValueError):
            ev.step_directory(self.root, 'run-1', 'F1.1')

    def test_parallel_attempts_get_different_numbers(self):
        numbers, errors = [], []

        def take():
            try:
                numbers.append(ev.new_attempt(self.root, 'run-1', 'F1.1')[1])
            except Exception as error:  # pragma: no cover
                errors.append(error)
        threads = [threading.Thread(target=take) for _ in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        self.assertEqual(sorted(numbers), list(range(1, 13)))
        self.assertEqual(len(ev.list_attempts(self.root, 'run-1', 'F1.1')), 12)

    def test_roundtrip_and_state(self):
        path, _, w = self.attempt()
        w.start(run='run-1', step='F1.1', command='python3 -m unittest', tool='unittest', pid=os.getpid())
        w.collected(3, ['t.a', 't.b', 't.c'])
        w.test('t.a', 't.a', 'passed', group='t', ms=3)
        w.test('t.b', 't.b', 'failed', group='t', msg='AssertionError: 1 != 2')
        w.test('t.c', 't.c', 'running')
        state = ev.read_attempt(path)
        self.assertEqual(state.state, 'running')
        self.assertEqual((state.counts['passed'], state.counts['failed'], state.counts['running'], state.counts['total']), (1, 1, 1, 3))
        w.test('t.c', 't.c', 'skipped')
        w.end('FAIL', 1, counts={'total': 3, 'passed': 1, 'failed': 1, 'skipped': 1})
        w.close()
        state = ev.read_attempt(path, state)   # continues from the offset
        self.assertEqual(state.state, 'failed')
        self.assertEqual(state.counts['skipped'], 1)
        self.assertEqual(state.tests['t.b']['msg'], 'AssertionError: 1 != 2')

    def test_partial_last_line_is_left_for_later_and_junk_is_skipped(self):
        path, _, w = self.attempt()
        w.test('a', 'a', 'passed')
        w.close()
        with open(path, 'ab') as handle:
            handle.write(b'not json\n{"v":1,"t":"test","id":"b","state":"pa')   # a write in progress
        events, offset, skipped = ev.read_events(path)
        self.assertEqual([e['id'] for e in events], ['a'])
        self.assertEqual(skipped, 1)
        with open(path, 'ab') as handle:
            handle.write(b'ssed","name":"b"}\n')
        events, offset2, _ = ev.read_events(path, offset)
        self.assertEqual([e['id'] for e in events], ['b'])
        self.assertGreater(offset2, offset)

    def test_a_line_separator_inside_a_message_does_not_cut_the_event(self):
        path, _, w = self.attempt()
        w.test('a', 'a', 'failed', msg='before after\x0bend')
        w.close()
        events, _, skipped = ev.read_events(path)
        self.assertEqual(skipped, 0)
        self.assertEqual(len(events), 1)
        self.assertIn('before', events[0]['msg'])

    def test_limits(self):
        path, _, w = self.attempt()
        with mock.patch.object(ev, 'MAX_TEST_EVENTS', 5):
            results = [w.test(f't{i}', f't{i}', 'passed') for i in range(8)]
        self.assertEqual(results, [True] * 5 + [False] * 3)
        self.assertTrue(w.truncated)
        w.end('PASS', 0, counts={'total': 8, 'passed': 8})
        w.close()
        state = ev.read_attempt(path)
        self.assertTrue(state.truncated)
        self.assertEqual(state.counts['passed'], 8)   # the counters of `end` stay true

    def test_byte_limit_keeps_the_end_event(self):
        path, _, w = self.attempt()
        with mock.patch.object(ev, 'MAX_BYTES', 400):
            for i in range(50):
                w.test(f't{i}', 'n' * 50, 'passed')
            w.end('PASS', 0, counts={'total': 50, 'passed': 50})
        w.close()
        self.assertTrue(path.stat().st_size < 1200)
        self.assertEqual(ev.read_attempt(path).state, 'passed')

    def test_text_is_cut_and_cleaned(self):
        path, _, w = self.attempt()
        w.test('a', 'n' * 500, 'failed', msg='x' * 5000 + '\x1b[31mred\x1b[0m')
        w.close()
        event = ev.read_events(path)[0][0]
        self.assertEqual(len(event['name']), ev.MAX_NAME)
        self.assertTrue(event['name'].endswith('…'))
        self.assertEqual(len(event['msg']), ev.MAX_MSG)

    def test_ansi_bidi_and_zero_width_are_removed_and_lines_of_a_message_stay(self):
        text = ev.mask_text('a\x1b[31mred\x1b[0m ‮bidi​ ok\nsecond\n\n\n\nthird', False, keep_newlines=True)
        self.assertEqual(text, 'ared bidi ok\nsecond\n\nthird')

    def test_mask_off_keeps_the_text_and_on_masks_before_cutting(self):
        secret = fake_secret()
        with mock.patch.dict(os.environ, {'DEPLOY_TOKEN': secret}):
            self.assertIn(secret, ev.mask_text('boom ' + secret, False))
            masked = ev.mask_text('b' * 1990 + ' ' + secret, True)
            self.assertNotIn('zq9x', masked)
            self.assertNotIn('rp6q', masked)
            self.assertNotIn('hunter2', ev.mask_text('password: ' + 'hunter2' * 3 + ' tail', True))

    def test_the_command_line_is_always_masked(self):
        secret = fake_secret()
        path, _, w = self.attempt(mask=False)
        with mock.patch.dict(os.environ, {'DEPLOY_TOKEN': secret}):
            w.start(command=f'tool --token={secret} password: hunter2hunter2')
        w.test('t', 'name ' + secret, 'failed', msg='msg ' + secret)
        w.close()
        events = ev.read_events(path)[0]
        self.assertNotIn(secret, events[0]['command'])
        self.assertNotIn('hunter2', events[0]['command'])
        self.assertIn(secret, events[1]['name'] + events[1]['msg'])   # mask off: the result is stored as it is

    def test_the_setting(self):
        self.assertFalse(ev.mask_setting({}))
        self.assertFalse(ev.mask_setting({'tests': {'command': 'x'}}))
        self.assertTrue(ev.mask_setting({'tests': {'mask': True}}))

    def test_unknown_state_is_refused(self):
        _, _, w = self.attempt()
        self.addCleanup(w.close)
        with self.assertRaises(ValueError):
            w.test('a', 'a', 'maybe')

    def test_blocked_attempt_and_stream_counts(self):
        path, _, w = self.attempt()
        w.start(command='ng test', pid=os.getpid())
        w.counts(passed=3, failed=1, running=0, total=10, force=True)
        w.end('BLOCKED', None, reason='no counts')
        w.close()
        state = ev.read_attempt(path)
        self.assertEqual(state.state, 'blocked')   # TESTLOG K1: BLOCKED is not "interrupted"
        self.assertEqual(state.end['reason'], 'no counts')
        self.assertEqual((state.counts['passed'], state.counts['failed'], state.counts['total']), (3, 1, 10))

    def test_an_unknown_or_missing_end_status_stays_interrupted(self):
        # TESTLOG K2: only a known BLOCKED is "blocked"; a status that is missing, unknown or not text is a run without a known end
        for status in (None, 'MAYBE', 'blocked', ['BLOCKED'], 7):
            state = ev.AttemptState(1)
            end = {'v': 1, 't': 'end', 'at': 'x', **({} if status is None else {'status': status})}
            state.feed([{'v': 1, 't': 'start', 'at': 'x'}, end])
            self.assertEqual(state.state, 'interrupted', status)
        state = ev.AttemptState(1)
        state.feed([{'v': 1, 't': 'start', 'at': 'x'}, {'v': 1, 't': 'test', 'id': 'a', 'state': 'failed'}, {'v': 1, 't': 'end', 'at': 'x', 'status': 'MAYBE'}])
        self.assertEqual(state.state, 'failed')   # an unknown status with a failed test is still "failed"

    def test_counts_are_rate_limited_and_the_last_one_is_flushed_by_end(self):
        path, _, w = self.attempt()
        w.counts(passed=1, force=True)
        self.assertFalse(w.counts(passed=2))
        self.assertFalse(w.counts(passed=3))
        w.end('PASS', 0)
        w.close()
        events = ev.read_events(path)[0]
        self.assertEqual([e['passed'] for e in events if e['t'] == 'counts'], [1, 3])

    def test_windows_unsafe_names_are_refused(self):
        for bad in ('CON', 'nul', 'COM1', 'lpt9', 'AUX.txt', 'F1.', 'F1.2.'):
            with self.assertRaises(ValueError, msg=bad):
                ev.step_directory(self.root, 'run-1', bad)
            with self.assertRaises(ValueError, msg=bad):
                ev.step_directory(self.root, bad, 'F1.1')
        ev.step_directory(self.root, 'run-1', 'F1.2')   # a normal id stays valid

    def test_a_backslash_in_a_test_id_never_becomes_a_path_and_is_the_same_on_both_systems(self):
        path, _, w = self.attempt()
        w.test('C:\\proj\\tests\\a.py::t', 'a', 'passed')
        w.close()
        self.assertEqual(ev.read_events(path)[0][0]['id'], 'C:/proj/tests/a.py::t')

    def test_collected_names_use_the_same_slash_as_the_ids(self):
        path, _, w = self.attempt()
        w.collected(2, names=['C:\\proj\\tests\\a.py::t', 'tests/b.py::u'])
        w.close()
        names = [n for event in ev.read_events(path)[0] for n in event.get('names', [])]
        self.assertEqual(names, ['C:/proj/tests/a.py::t', 'tests/b.py::u'])

    def test_a_test_without_a_result_is_not_running_after_the_end_of_the_run(self):
        path, _, w = self.attempt()
        w.start(run='run-1', step='F1.1', command='x')
        w.test('t1', 't1', 'running')
        w.test('t2', 't2', 'passed')
        w.close()
        running = ev.read_attempt(path)
        self.assertEqual((running.tests['t1']['state'], running.counts['running']), ('running', 1))
        w = ev.EventWriter(path)
        w.end('BLOCKED', 1)
        w.close()
        done = ev.read_attempt(path)
        self.assertEqual(done.tests['t1']['state'], 'waiting')
        self.assertEqual((done.counts['running'], done.counts['waiting'], done.counts['passed']), (0, 1, 1))

    def test_the_file_is_binary_with_explicit_line_feeds(self):
        path, _, w = self.attempt()
        w.test('a', 'a', 'failed', msg='x\ry\r\nz')
        w.close()
        data = path.read_bytes()
        self.assertNotIn(b'\r', data)   # a carriage return inside a message is escaped by JSON
        self.assertTrue(data.endswith(b'\n'))

    def test_writes_from_threads_do_not_interleave(self):
        path, _, w = self.attempt()
        def burst(prefix):
            for i in range(200):
                w.test(f'{prefix}{i}', f'{prefix}{i}', 'passed')
        threads = [threading.Thread(target=burst, args=(c,)) for c in 'abcd']
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        w.close()
        events, _, skipped = ev.read_events(path)
        self.assertEqual((len(events), skipped), (800, 0))

    def test_the_start_event_has_the_host_and_the_pid_of_another_host_says_nothing(self):
        path, _, w = self.attempt()
        w.start(command='x', pid=os.getpid())
        w.close()
        start = ev.read_events(path)[0][0]
        self.assertTrue(start['host'])
        self.assertTrue(ev.is_alive(2 ** 22 + 777, 'another-machine'))   # unknown: not declared dead
        if sys.platform != 'win32':
            self.assertFalse(ev.is_alive(2 ** 22 + 777, start['host']))

    def test_the_setting_fails_closed(self):
        for value in (True, 'on', 'yes', 'true', 1, ['x'], 'maybe'):
            self.assertTrue(ev.mask_setting({'tests': {'mask': value}}), value)
        for value in (False, None, 'off', 'false', 'no', 0, ''):
            self.assertFalse(ev.mask_setting({'tests': {'mask': value}}), value)
        self.assertFalse(ev.mask_setting({'tests': {}}))

    def test_a_malformed_event_does_not_break_the_fold(self):
        state = ev.AttemptState(1)
        state.feed([{'v': 1, 't': 'start', 'at': 'x'}, {'v': 1, 't': 'test', 'id': 'a', 'state': 'passed', 'group': ['not', 'a', 'string']},
                    {'v': 1, 't': 'test', 'id': 'b', 'state': 'failed', 'msg': {'x': 1}}, {'v': 1, 't': 'test', 'id': 'c', 'state': 'passed', 'name': 'c'},
                    {'v': 1, 't': 'end', 'status': ['PASS'], 'counts': 'nope'}])
        self.assertEqual(list(state.tests), ['c'])
        self.assertIn(state.state, ('failed', 'interrupted'))

    def test_a_trace_keeps_its_indentation(self):
        self.assertEqual(ev.mask_text('Traceback:\n  File "a.py", line 1\n    x = 1', False, keep_newlines=True), 'Traceback:\n  File "a.py", line 1\n    x = 1')



class EndChanged(unittest.TestCase):
    """CORE-TESTDEBT2 Q6: the optional `changed` field of the `end` event (at most five paths that differ between the tree at the start and at the end)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='test-events-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def written(self, **end):
        path, _ = ev.new_attempt(self.root, 'run-1', 'F1.1')
        writer = ev.EventWriter(path)
        writer.start(run='run-1', step='F1.1')
        writer.end('PASS', 0, **end)
        writer.close()
        return path

    def injected(self, changed):
        path, _ = ev.new_attempt(self.root, 'run-1', 'F1.2')
        lines = [{'v': 1, 't': 'start', 'at': '2026-11-21T10:00:00Z', 'run': 'run-1', 'step': 'F1.2'},
                 {'v': 1, 't': 'end', 'at': '2026-11-21T10:00:01Z', 'status': 'PASS', 'exit': 0, 'changed': changed}]
        path.write_text('\n'.join(json.dumps(line) for line in lines) + '\n', encoding='utf-8')
        return ev.read_attempt(path).end

    def test_the_writer_stores_at_most_five_masked_paths(self):
        secret = fake_secret()
        path = self.written(changed=[f'a{i}.txt' for i in range(8)] + [f'token-{secret}.txt'])
        end = ev.read_attempt(path).end
        self.assertEqual(end['changed'], [f'a{i}.txt' for i in range(5)])
        with mock.patch.dict(os.environ, {'SKILLSYNC_TEST_SECRET_TOKEN': secret}):
            path = self.written(changed=[f'KEY={secret}.txt'])
        self.assertNotIn(secret, path.read_text(encoding='utf-8'))

    def test_without_changes_the_field_is_absent(self):
        for value in (None, [], ()):
            self.assertNotIn('changed', ev.read_attempt(self.written(changed=value)).end)

    def test_the_reader_keeps_only_text_elements_up_to_five_of_at_most_300_characters(self):
        end = self.injected(['ok.txt', 7, None, {'a': 1}, ['x'], 'y' * 301, 'z' * 300, 'b.txt', 'c.txt', 'd.txt', 'e.txt', 'f.txt'])
        self.assertEqual(end['changed'], ['ok.txt', 'z' * 300, 'b.txt', 'c.txt', 'd.txt'])

    def test_the_reader_drops_a_field_that_is_not_a_list_and_cleans_control_characters(self):
        for junk in ('a.txt', 7, {'a': 'b'}, True, None):
            self.assertNotIn('changed', self.injected(junk), repr(junk))
        end = self.injected(['\x1b[31mred\x1b[0m.txt', 'tab\there.txt', 'zero\u200bwidth.txt'])
        self.assertEqual(end['changed'], ['red.txt', 'tab here.txt', 'zerowidth.txt'])

    def test_the_reader_masks_a_secret_in_a_path_of_a_file_it_did_not_write(self):
        secret = fake_secret()
        with mock.patch.dict(os.environ, {'SKILLSYNC_TEST_SECRET_TOKEN': secret}):
            end = self.injected([f'build/{secret}/out.txt', 'plain.txt'])
        self.assertNotIn(secret, json.dumps(end))
        self.assertEqual(end['changed'][1], 'plain.txt')

    def test_a_list_with_nothing_usable_leaves_no_field(self):
        self.assertNotIn('changed', self.injected([7, None, 'y' * 301]))


RESULT_LINE = re.compile('^  [✓✘-] +[0-9]+ ')


class UnknownTotal(unittest.TestCase):
    """CORE-2121 (K1-K4, K6): while a run is in progress the total is the collected number or `null`, never the number of tests seen so far."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix='test-events-')
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def attempt(self):
        path, _ = ev.new_attempt(self.root, 'run-1', 'F1.1')
        writer = ev.EventWriter(path)
        self.addCleanup(writer.close)
        writer.start(run='run-1', step='F1.1', pid=os.getpid())
        return path, writer

    def stream(self, writer, adapter_name, chunks, argv):
        """Feeds `chunks` to the real adapter writing through the real writer, line by line; returns `(adapter, ctx)` (`end` is not called)."""
        test_adapters.discover()
        adapter = test_adapters.resolve(adapter_name, argv, adapter_name)
        ctx = test_adapters.AdapterContext(argv, self.root, self.root, writer)
        adapter.begin(ctx)
        tails = {'out': '', 'err': ''}
        for chunk in chunks:
            fd = chunk['fd']
            lines = (tails[fd] + chunk['data']).split('\n')
            tails[fd] = lines.pop()
            for line in lines:
                adapter.feed(fd, line.rstrip('\r'), ctx)
            if tails[fd]:
                adapter.partial(fd, tails[fd], ctx)
        return adapter, ctx

    @staticmethod
    def done(counts):
        return counts['passed'] + counts['failed'] + counts['skipped']

    def three_results_and_one_running(self, writer):
        writer.test('t.a', 't.a', 'passed')
        writer.test('t.b', 't.b', 'failed')
        writer.test('t.c', 't.c', 'skipped')
        writer.test('t.d', 't.d', 'running')

    def test_a_run_in_progress_without_a_collected_number_has_no_total(self):
        path, writer = self.attempt()
        self.three_results_and_one_running(writer)
        state = ev.read_attempt(path)
        self.assertEqual(state.state, 'running')
        self.assertIsNone(state.counts['total'])
        self.assertEqual([state.counts[k] for k in ('passed', 'failed', 'skipped', 'running')], [1, 1, 1, 1])

    def test_after_the_end_without_counts_the_total_is_the_sum(self):
        path, writer = self.attempt()
        self.three_results_and_one_running(writer)
        state = ev.read_attempt(path)
        writer.end('FAIL', 1)
        state = ev.read_attempt(path, state)
        self.assertEqual((state.counts['total'], state.counts['waiting']), (4, 1))

    def test_a_collected_number_is_the_total_during_and_after_the_run(self):
        path, writer = self.attempt()
        writer.collected(9)
        self.three_results_and_one_running(writer)
        state = ev.read_attempt(path)
        self.assertEqual(state.counts['total'], 9)
        writer.end('FAIL', 1)
        self.assertEqual(ev.read_attempt(path, state).counts['total'], 9)

    def test_the_counts_of_the_end_win(self):
        path, writer = self.attempt()
        writer.collected(9)
        self.three_results_and_one_running(writer)
        writer.end('FAIL', 1, counts={'total': 6, 'passed': 4, 'failed': 1, 'skipped': 1})
        counts = ev.read_attempt(path).counts
        self.assertEqual((counts['total'], counts['passed']), (6, 4))

    def test_stream_counts_without_a_total_have_no_total(self):
        path, writer = self.attempt()
        writer.counts(passed=7, failed=0, running=0, force=True)
        counts = ev.read_attempt(path).counts
        self.assertEqual((counts['total'], counts['passed']), (None, 7))

    def test_a_unittest_stream_in_progress_has_no_total(self):
        rows = [json.loads(line) for line in (FIXTURES / 'unittest-v-green.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
        path, writer = self.attempt()
        self.stream(writer, 'unittest', rows[1:], rows[0]['meta']['command'])
        state = ev.read_attempt(path)
        self.assertGreater(self.done(state.counts), 0)
        self.assertIsNone(state.counts['total'])

    def test_a_playwright_stream_without_the_header_in_progress_has_no_total(self):
        text = '  ✓   1 f.js:1:1 › a (1ms)\n  ✓   2 f.js:2:1 › b (1ms)\n'
        path, writer = self.attempt()
        self.stream(writer, 'playwright', [{'t': 0, 'fd': 'out', 'data': text}], ['playwright', 'test'])
        counts = ev.read_attempt(path).counts
        self.assertEqual((counts['total'], counts['passed']), (None, 2))

    def test_fifty_of_112_tests(self):
        text = 'Running 112 tests using 4 workers\n\n' + ''.join(f'  ✓ {i} f.js:{i}:1 › test {i} (1ms)\n' for i in range(1, 51))
        path, writer = self.attempt()
        self.stream(writer, 'playwright', [{'t': 0, 'fd': 'out', 'data': text}], ['playwright', 'test'])
        counts = ev.read_attempt(path).counts
        self.assertEqual((counts['total'], counts['passed'], counts['waiting']), (112, 50, 0))

    def cut_recording(self, fixture, k):
        """`(meta, chunks, head)` of a recording: `head` is its output cut right after the k-th result line."""
        rows = [json.loads(line) for line in (FIXTURES / fixture).read_text(encoding='utf-8').splitlines() if line.strip()]
        text = ''.join(c['data'] for c in rows[1:] if c['fd'] == 'out')
        head, results = [], 0
        for line in text.split('\n'):
            head.append(line)
            results += bool(RESULT_LINE.match(line))
            if results == k:
                break
        self.assertEqual(results, k)
        return rows[0]['meta'], rows[1:], [{'t': 0, 'fd': 'out', 'data': '\n'.join(head) + '\n'}]

    def test_an_interrupted_recording_is_x_of_26_while_it_runs_and_after_the_end(self):
        for k in (5, 8):   # the recording has 8 results before it was killed
            with self.subTest(k=k):
                meta, chunks, head = self.cut_recording('playwright-list-interrupted.jsonl', k)
                path, writer = self.attempt()
                self.stream(writer, 'playwright', head, meta['command'])
                counts = ev.read_attempt(path).counts
                self.assertEqual((counts['total'], self.done(counts)), (26, k))

                path, writer = self.attempt()   # the whole recording, then the end of a run without a summary: no `end.counts`
                adapter, ctx = self.stream(writer, 'playwright', chunks, meta['command'])
                adapter.end(ctx, meta['exit'], '', [])
                writer.end('FAIL', meta['exit'])
                counts = ev.read_attempt(path).counts
                self.assertLess(self.done(counts), 26)
                self.assertEqual(counts['total'], 26)

    def test_retries_and_skips_of_a_recording_are_x_of_13(self):
        meta, chunks, head = self.cut_recording('playwright-list-retries2.jsonl', 6)   # the sixth result is the skipped test
        path, writer = self.attempt()
        self.stream(writer, 'playwright', head, meta['command'])
        counts = ev.read_attempt(path).counts
        self.assertEqual((counts['total'], self.done(counts), counts['skipped']), (13, 6, 1))

        path, writer = self.attempt()
        adapter, ctx = self.stream(writer, 'playwright', chunks, meta['command'])
        adapter.end(ctx, meta['exit'], '', [])
        writer.end('FAIL', meta['exit'])
        counts = ev.read_attempt(path).counts
        self.assertEqual([counts[k] for k in ('total', 'passed', 'failed', 'skipped')], [13, 9, 3, 1])


if __name__ == '__main__':
    unittest.main()
