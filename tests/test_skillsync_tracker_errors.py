"""A broken answer of a tracker server never carries the token or the answer into a report, an output or a traceback."""
import argparse
import contextlib
import http.client
import io
import json
import os
import socket
import sys
import threading
import traceback
import unittest
from unittest import mock
from urllib.error import HTTPError, URLError

import yaml

from tests.test_skillsync_workflow import CLI, WorkflowFixture

sys.path.insert(0, str(CLI.parent))
from skillsync_workflow import delivery, feedback, tracker_http  # noqa: E402

TOKEN = 'tok' + '-' + 'Qz7' * 8          # assembled at run time: a literal token blocks the secret scan
MARKER = 'server' + '-' + 'text' * 3      # stands for the content of the answer
LINE = 'nonsense Bearer ' + TOKEN + ' ' + MARKER
PARAMS = {'repo': 'owner/repo', 'id': '1'}


class Response:
    def __init__(self, body):
        self.body = body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def read(self, limit=-1):
        if isinstance(self.body, BaseException):
            raise self.body
        return self.body


class Opener:
    def __init__(self, error=None, body=None):
        self.error, self.body = error, body

    def open(self, request, timeout=None):
        if self.error is not None:
            raise self.error
        return Response(self.body)


CASES = {
    'bad status line': {'error': http.client.BadStatusLine(LINE)},
    'unknown protocol': {'error': http.client.UnknownProtocol(LINE)},
    'invalid url': {'error': http.client.InvalidURL(LINE)},
    'line too long': {'error': http.client.LineTooLong(LINE)},
    'remote disconnected': {'error': http.client.RemoteDisconnected(LINE)},
    'os error': {'error': OSError(LINE)},
    'http error': {'error': HTTPError('https://api.github.com/' + MARKER, 401, LINE, {}, None)},
    'url error': {'error': URLError(LINE)},
    'value error': {'error': ValueError('Invalid header value ' + LINE)},
    'incomplete read': {'body': http.client.IncompleteRead(LINE.encode())},
    'not json': {'body': LINE.encode()},
    'deep json': {'body': b'[' * 1_000_000},
}


class TrackerErrors(WorkflowFixture):
    def setUp(self):
        super().setUp()
        environ = mock.patch.dict(os.environ, {'GH_TOKEN': TOKEN})
        environ.start()
        self.addCleanup(environ.stop)
        read = {'effect': 'read', 'builtin': 'github', 'required_params': ['repo', 'id'],
                'result': {'type': 'object', 'required': ['id', 'title']}}
        for name, extra in (('github', {}), (feedback.PROVIDER, {'internal': True})):
            path = self.library / f'workflow/trackers/{name}.yaml'
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(yaml.safe_dump(dict({'version': 1, 'capabilities': ['read'], 'operations': {'read': read}}, **extra)), encoding='utf-8')

    def transport(self, case):
        return mock.patch.object(tracker_http, 'build_opener', lambda *handlers: Opener(**case))

    def assert_clean(self, *texts):
        for text in texts:
            self.assertNotIn(TOKEN, text)
            self.assertNotIn(MARKER, text)
            self.assertNotIn('[' * 50, text)

    def command(self):
        """`skillsync tracker --run` in process: `(exit code, report, stdout + stderr)`."""
        args = argparse.Namespace(path=str(self.root), layers=None, command='tracker', operation='read', params=json.dumps(PARAMS), run=True,
                                  allow_write=False, provider='github', json=True)
        out, err = io.StringIO(), io.StringIO()
        project = (self.root, self.manifest, self.layerset())
        with mock.patch.object(delivery, 'load_layer_project', lambda *a: project), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = delivery._cmd(args)
        return code, json.loads(out.getvalue()), out.getvalue() + err.getvalue()

    def test_the_driver_raises_one_constant_error_without_a_chain(self):
        for name, case in CASES.items():
            with self.subTest(name), self.transport(case):
                try:
                    tracker_http.invoke('github', 'read', PARAMS)
                except tracker_http.TrackerError as error:
                    cause = type(case.get('error') or case['body']).__name__
                    expected = {'not json': 'JSONDecodeError', 'deep json': 'RecursionError'}.get(name, cause)
                    self.assertEqual(str(error), f'tracker request failed ({expected})')
                    self.assertIsNone(error.__cause__)
                    self.assertTrue(error.__suppress_context__)
                    self.assert_clean(str(error), repr(error), ''.join(traceback.format_exception(error)))
                else:
                    self.fail('no error')

    def test_the_error_keeps_a_summary_without_data_of_the_server(self):
        url = 'https://api.github.com/' + MARKER
        for expected, case in (
                ('HTTP 401', {'error': HTTPError(url, 401, LINE, {}, None)}),
                ('timed out', {'error': TimeoutError(LINE)}),
                ('timed out', {'error': URLError(TimeoutError(LINE))}),
                ('network error (ConnectionRefusedError)', {'error': URLError(ConnectionRefusedError(LINE))}),
                ('network error (str)', {'error': URLError(LINE)}),
                ('the read failed (BadStatusLine)', {'error': http.client.BadStatusLine(LINE)}),
                ('the driver refused: Tracker response exceeds size budget', {'body': b' ' * (2 * 1024 * 1024 + 1)})):
            with self.subTest(expected), self.transport(case):
                with self.assertRaises(tracker_http.TrackerError) as caught:
                    tracker_http.invoke('github', 'read', PARAMS)
                self.assertEqual(caught.exception.summary, expected)
                self.assert_clean(caught.exception.summary)

    def test_the_command_reports_blocked(self):
        for name, case in CASES.items():
            with self.subTest(name), self.transport(case):
                code, report, output = self.command()
                self.assertEqual(code, 2)
                self.assertEqual(report['status'], 'BLOCKED')
                self.assert_clean(json.dumps(report), output)

    def test_feedback_reports_blocked(self):
        # defence in depth: the shipped `azure-feedback` descriptor has command adapters only, this one is a built-in descriptor of the fixture
        context = feedback.Context(self.root, self.manifest, self.layerset())
        for name, case in CASES.items():
            with self.subTest(name), self.transport(case):
                result = feedback._call(context, 'read', PARAMS)
                self.assertEqual(result['status'], 'BLOCKED')
                with self.assertRaises(feedback.FeedbackError) as caught:
                    feedback._data(result, 'read')
                self.assert_clean(json.dumps(result), ''.join(traceback.format_exception(caught.exception)))

    def test_an_error_that_leaves_the_driver_unwrapped_is_still_blocked(self):
        for error in (http.client.BadStatusLine(LINE), RecursionError(LINE)):
            with self.subTest(type(error).__name__), mock.patch.object(tracker_http, 'invoke', side_effect=error):
                code, report, output = self.command()
                self.assertEqual((code, report['status']), (2, 'BLOCKED'))
                self.assert_clean(json.dumps(report), output)

    def test_a_deeply_nested_value_of_a_readable_answer_is_blocked(self):
        nested = 'leaf'
        for _ in range(100_000):
            nested = [nested]
        answer = {'id': '1', 'title': nested}
        with mock.patch.object(tracker_http, 'invoke', return_value=answer) as invoke:
            code, report, output = self.command()
        invoke.assert_called_once()
        self.assertEqual((code, report['status']), (2, 'BLOCKED'))
        self.assert_clean(json.dumps(report), output)

    def test_the_size_budget_keeps_its_own_message(self):
        with self.transport({'body': b' ' * (2 * 1024 * 1024 + 1)}), self.assertRaisesRegex(tracker_http.TrackerError, 'size budget'):
            tracker_http.invoke('github', 'read', PARAMS)

    @unittest.skipUnless(hasattr(http.client, 'HTTPSConnection'), 'interpreter without ssl: no HTTPS handler')
    def test_a_real_server_that_echoes_the_authorization_header(self):
        server = socket.create_server(('127.0.0.1', 0))
        self.addCleanup(server.close)
        server.settimeout(10)
        seen = []

        def answer():
            client = server.accept()[0]
            with client:
                client.settimeout(10)
                data = b''
                while b'\r\n\r\n' not in data:
                    chunk = client.recv(4096)
                    if not chunk:
                        break
                    data += chunk
                header = next(line for line in data.split(b'\r\n') if line.lower().startswith(b'authorization:'))
                seen.append(header)
                client.sendall(b'nonsense ' + header.split(b':', 1)[1].strip() + b'\r\n\r\n')

        def connect(connection):   # plain socket to the local server: the real parser of `http.client` runs, no certificate is needed
            connection.sock = socket.create_connection(server.getsockname()[:2], 10)

        thread = threading.Thread(target=answer, daemon=True)
        thread.start()
        with mock.patch.object(http.client.HTTPSConnection, 'connect', connect), mock.patch.dict(os.environ, {'no_proxy': '*', 'NO_PROXY': '*'}):
            code, report, output = self.command()
        thread.join(10)
        self.assertEqual(seen, [b'Authorization: Bearer ' + TOKEN.encode()])
        self.assertEqual((code, report['status']), (2, 'BLOCKED'))
        self.assert_clean(json.dumps(report), output)


if __name__ == '__main__':
    unittest.main()
