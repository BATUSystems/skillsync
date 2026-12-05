"""K12 and K21 (F4.3): `skillsync milestone tracker [--run]` black box, as a separate process, against an HTTP stub on the loopback.
Dane zmyślone, żadnego prawdziwego trackera ani prawdziwych poświadczeń.

The built-in drivers require HTTPS and two of them have fixed hosts. The CLI is therefore started through a small runner written to the
temporary directory: it replaces ONLY the opening of the socket of `http.client` (plain TCP to the stub instead of TLS to the real host),
notes the scheme, host and timeout the client asked for, and refuses every other connection and name lookup. `urllib`, the redirect
handling, the headers and the drivers are the production ones. Not covered here: TLS itself and the verification of certificates. A
Python without the `ssl` module gets a stand-in of `HTTPSConnection` from the runner (it has no HTTPS otherwise).

Dowód zdolności do porażki (mutacje na kopii drzewa, wyniki w raporcie F4.3): bez `NoRedirect` czerwienieje `Redirects`; `done_states` z
domyślnych warstwy albo z manifestu worktree czerwienią `Boundaries`; tekst błędu powtórzony w `_failure` albo brak maskowania poświadczeń
czerwienią `Secrets`; `leftFinal` bez zapisu czerwieni `Drift`; odczyt bez `--run` czerwieni `NoNetworkWithoutRun`.
"""
import base64
import json
import os
import subprocess
import sys
import threading
import unicodedata
import unittest
import unittest.mock
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow.common import workflow_config  # noqa: E402
from skillsync_workflow.project_context import load_layer_project  # noqa: E402
from layers_helpers import OS_CAN_SYMLINK, LayersCase, commit_file, git  # noqa: E402
from tmp_paths import descend  # noqa: E402
import test_skillsync_milestone_check as base  # noqa: E402

CLI = ROOT / 'skillsync'
TIMEOUT = 90   # of every child process

# credentials made up here, assembled at run time
GH = 'stub' + 'gh-' + 'zq7731-abcdefgh'
GH_SECOND = 'stub' + 'gh2-' + 'zq4412-ijklmnop'
JIRA_BEARER = 'stub' + 'jira-' + 'zq5523-qrstuvwx'
JIRA_USER = 'stub-' + 'bot-account'
JIRA_API = 'stub' + 'api-' + 'zq6634-yzabcdef'
AZ = 'stub' + 'az-' + 'zq8845-ghijklmn'
ENV_SECRET = 'stub' + 'env-' + 'zq9956-opqrstuv'
JIRA_HOST = 'jira.example.invalid'
CREDENTIALS = ('GH_TOKEN', 'GITHUB_TOKEN', 'JIRA_URL', 'JIRA_TOKEN', 'JIRA_USER', 'JIRA_API_TOKEN', 'AZURE_DEVOPS_EXT_PAT')

GITHUB = 'github:demo-org/demo-repo#7'
JIRA = 'jira:DEMO-3'
AZURE = 'azure:demo-org/demo project/31'
GITHUB_PATH = '/repos/demo-org/demo-repo/issues/7'
JIRA_PATH = '/rest/api/2/issue/DEMO-3'
AZURE_PATH = '/demo-org/demo%20project/_apis/wit/workitems/31?api-version=7.1'
RECEIVED = [('P1', '', '', base.RECEIVED)]
OPEN = [('P1', '', '', '')]
MANIFEST = 'project:\n  name: demo\n'


def done_manifest(states=('Done', 'closed')):
    return MANIFEST + f'workflow:\n  milestones:\n    tracker:\n      done_states: {json.dumps(list(states))}\n'


def basic(pair):
    return base64.b64encode(pair.encode()).decode()


# every form a credential could be shown in, and a piece of each
SECRETS = tuple(piece for value in (GH, GH_SECOND, JIRA_BEARER, JIRA_API, AZ, ENV_SECRET, basic(':' + AZ), basic(f'{JIRA_USER}:{JIRA_API}'))
                for piece in (value, value[:14])) + (JIRA_USER,)

RUNNER = r'''"""Written by the test: the sockets of `http.client` go to the stub on the loopback, every other connection is refused and noted."""
import http.client
import json
import os
import runpy
import socket
import sys

PORT = int(os.environ['STUB_PORT'])
LOG = os.environ['STUB_CONNECTIONS']
CAP = float(os.environ.get('STUB_TIMEOUT') or 30)
LOOPBACK = ('127.0.0.1', '::1', 'localhost')
_connect, _connect_ex, _lookup = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo


def note(*row):
    with open(LOG, 'a', encoding='utf-8') as handle:
        handle.write(json.dumps(row) + '\n')


def check(host):
    if host not in LOOPBACK:
        note('refused', str(host), None, None)
        raise OSError('refused by the test')


def connect(sock, address):
    check(address[0] if isinstance(address, tuple) else address)
    return _connect(sock, address)


def connect_ex(sock, address):
    check(address[0] if isinstance(address, tuple) else address)
    return _connect_ex(sock, address)


def lookup(host, *args, **kwargs):
    check(host.decode() if isinstance(host, bytes) else host)
    return _lookup(host, *args, **kwargs)


def to_stub(self):
    wanted = self.timeout if isinstance(self.timeout, (int, float)) else None
    note('https' if isinstance(self, http.client.HTTPSConnection) else 'http', self.host, self.port, wanted)
    self.sock = socket.create_connection(('127.0.0.1', PORT), min(wanted or CAP, CAP))


socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo = connect, connect_ex, lookup
if not hasattr(http.client, 'HTTPSConnection'):   # a Python without `ssl`: a stand-in, defined before `urllib.request` is imported
    class HTTPSConnection(http.client.HTTPConnection):
        default_port = 443

        def __init__(self, *args, context=None, check_hostname=None, **kwargs):
            super().__init__(*args, **kwargs)

    http.client.HTTPSConnection = HTTPSConnection
http.client.HTTPConnection.connect = to_stub
http.client.HTTPSConnection.connect = to_stub
cli = sys.argv[1]
sys.argv = sys.argv[1:]
sys.path[0] = os.path.dirname(cli)
runpy.run_path(cli, run_name='__main__')
'''


class Stub(ThreadingHTTPServer):
    """Records every request. `states[id]` is the state of a ticket (any JSON value) or a function `request -> reply`, a reply being a dict
    with `status`, `reason`, `headers`, `body`, or `raw` (the whole answer), `close` (no answer) or `hang` (seconds before the answer)."""

    daemon_threads = True
    block_on_close = False

    def __init__(self):
        super().__init__(('127.0.0.1', 0), Handler)
        self.requests, self.states, self.release = [], {}, threading.Event()

    def handle_error(self, request, client_address):   # the client hangs up on an oversized answer
        pass

    def reply(self, request):
        path = request['path'].split('?')[0]
        identity = path.rsplit('/', 1)[1]
        state = self.states.get(identity, 'open')
        if callable(state):
            return state(request)
        return {'body': json.dumps(ticket_body(request, state)).encode()}


def ticket_body(request, state):
    host, identity = request['headers'].get('host'), request['path'].split('?')[0].rsplit('/', 1)[1]
    if host == 'api.github.com':
        return {'number': int(identity), 'title': 'a title', 'state': state, 'html_url': 'u'}
    if host == 'dev.azure.com':
        return {'id': int(identity), 'fields': {'System.Title': 't', 'System.State': state}, '_links': {'html': {'href': 'u'}}}
    return {'key': identity, 'fields': {'summary': 't', 'status': {'name': state}}}


class Handler(BaseHTTPRequestHandler):
    timeout = 20

    def parse_request(self):   # every request of any method is recorded here
        if not super().parse_request():
            return False
        length = int(self.headers.get('content-length') or 0)
        self.record = {'method': self.command, 'path': self.path, 'headers': {key.lower(): value for key, value in self.headers.items()},
                       'body': self.rfile.read(length) if length else b''}
        self.server.requests.append(self.record)
        return True

    def answer(self):
        reply = self.server.reply(self.record)
        self.close_connection = True
        if reply.get('close'):
            return
        if 'hang' in reply:
            self.server.release.wait(reply['hang'])
        if 'raw' in reply:
            self.wfile.write(reply['raw'])
            return
        body = reply.get('body', b'')
        head = [f"HTTP/1.0 {reply.get('status', 200)} {reply.get('reason', 'OK')}"]
        headers = {'Content-Type': 'application/json', 'Content-Length': str(len(body)), **reply.get('headers', {})}
        head += [f'{key}: {value}' for key, value in headers.items()]
        self.wfile.write(('\r\n'.join(head) + '\r\n\r\n').encode('latin-1', 'replace') + body)

    do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = do_HEAD = do_OPTIONS = answer

    def log_message(self, *args):
        pass


class Case(LayersCase):
    def setUp(self):
        super().setUp()
        # the real credentials and proxies of this machine never reach a test
        cleaned = unittest.mock.patch.dict(os.environ)
        cleaned.start()
        self.addCleanup(cleaned.stop)
        for name in list(os.environ):
            if name.upper().startswith(('GH_', 'GITHUB_', 'JIRA_', 'AZURE_')) or name.lower().endswith('_proxy'):
                del os.environ[name]
        self.stub = Stub()
        thread = threading.Thread(target=self.stub.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 10)
        self.addCleanup(self.stub.server_close)
        self.addCleanup(self.stub.shutdown)
        self.addCleanup(self.stub.release.set)
        self.runner = self.work / 'runner' / 'tracker_runner.py'
        self.runner.parent.mkdir()
        self.runner.write_text(RUNNER, encoding='utf-8')
        self.connections_log = self.work / 'connections.jsonl'
        self.demo = self.work / 'demo'
        self.demo.mkdir()
        self.credentials = {'GH_TOKEN': GH, 'JIRA_URL': f'https://{JIRA_HOST}', 'JIRA_TOKEN': JIRA_BEARER, 'AZURE_DEVOPS_EXT_PAT': AZ}
        self.put('.github/.skillsync.yaml', done_manifest())

    # ---------------------------------------------------------------- files
    def put(self, rel, content, root=None):
        path = descend(root or self.demo, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            path.write_bytes(content)
        else:
            path.write_text(content, encoding='utf-8')
        return path

    def milestone(self, number=1, ticket=GITHUB, packages=OPEN, root=None):
        text = base.doc(number, status='in_progress', packages=packages)
        if ticket:
            text = text.replace('Source: brief', f'Source: brief\nTicket: {ticket}')
        self.put(f'docs/milestones/M{number}-demo.md', text, root)

    def three(self, packages=OPEN):
        for number, ticket in ((1, GITHUB), (2, JIRA), (3, AZURE)):
            self.milestone(number, ticket, packages)

    @property
    def cache(self):
        return self.demo / '.skillsync' / 'milestone-tracker.json'

    def stored(self, identity='M1'):
        return json.loads(self.cache.read_text(encoding='utf-8'))['milestones'][identity]

    def snapshot(self, root=None):
        root = root or self.demo
        return {path.relative_to(root).as_posix(): path.read_bytes() if path.is_file() else None
                for path in sorted(root.rglob('*')) if '.git' not in path.relative_to(root).parts}

    # ---------------------------------------------------------------- the CLI
    def skillsync(self, *args, env=None, cwd=None):
        full = dict(os.environ)
        full.update(self.credentials)
        full.update({'STUB_PORT': str(self.stub.server_address[1]), 'STUB_CONNECTIONS': str(self.connections_log),
                     'NO_PROXY': '*', 'PYTHONIOENCODING': 'utf-8', 'DEMO_TOKEN': ENV_SECRET})
        full.update(env or {})
        full = {key: value for key, value in full.items() if value is not None}
        return subprocess.run([sys.executable, str(self.runner), str(CLI), *args], capture_output=True, text=True, encoding='utf-8',
                              errors='replace', timeout=TIMEOUT, env=full, cwd=str(cwd or self.work))

    def tracker(self, *args, env=None, project=None):
        """`(exit code, JSON, whole output)` of `milestone tracker <project> ... --json`."""
        process = self.skillsync('milestone', 'tracker', str(project or self.demo), *args, '--json', env=env)
        self.assertNotIn('Traceback', process.stdout + process.stderr)
        try:
            data = json.loads(process.stdout)
        except ValueError:
            self.fail(f'not JSON (exit {process.returncode}): {process.stdout[-2000:]!r} {process.stderr[-2000:]!r}')
        return process.returncode, data, process.stdout + process.stderr

    def status(self, project=None):
        process = self.skillsync('status', str(project or self.demo))
        self.assertEqual(process.returncode, 0, process.stdout[-2000:] + process.stderr[-2000:])
        return json.loads(process.stdout), process.stdout + process.stderr

    def view(self, identity='M1', project=None):
        """`(tracker field of the milestone, codes `tracker-*`)` of `skillsync status`."""
        report, _out = self.status(project)
        row = next(row for row in report['milestones'] if row['id'] == identity)
        suffix = f'/{identity}-demo.md'
        return row['tracker'], sorted(item['code'] for item in report['milestoneFindings']
                                      if item['code'].startswith('tracker-') and item['path'].endswith(suffix))

    def connections(self):
        if not self.connections_log.exists():
            return []
        return [json.loads(line) for line in self.connections_log.read_text(encoding='utf-8').splitlines()]

    def forget(self):
        self.stub.requests.clear()
        self.connections_log.unlink(missing_ok=True)

    def assert_secretless(self, text, where):
        for piece in SECRETS:
            self.assertNotIn(piece, text, f'{where}: a secret is shown')

    def readers(self):
        """The outputs of every command that shows the cache."""
        project = str(self.demo)
        for args in (('status', project), ('dashboard', 'show', project), ('milestone', 'list', project),
                     ('milestone', 'list', project, '--json'), ('milestone', 'show', project, 'M1'),
                     ('milestone', 'show', project, 'M1', '--json'), ('milestone', 'check', project, '--json'),
                     ('milestone', 'graph', project), ('milestone', 'tracker', project)):
            process = self.skillsync(*args)
            self.assertNotIn('Traceback', process.stderr, args)
            self.assertIn(process.returncode, (0, 1), (args, process.stdout[-1000:], process.stderr[-1000:]))
            yield ' '.join(args[:2]), process.stdout + process.stderr


class Requests(Case):
    def test_run_sends_one_get_per_ticket_to_the_fixed_endpoint_with_its_own_credential_only(self):
        self.three()
        before = self.snapshot()
        code, data, out = self.tracker('--run')
        self.assertEqual((code, data['status']), (0, 'PASS'), out)
        seen = [(item['method'], item['headers']['host'], item['path'], item['headers'].get('authorization'), item['body'])
                for item in self.stub.requests]
        self.assertEqual(seen, [('GET', 'api.github.com', GITHUB_PATH, f'Bearer {GH}', b''),
                                ('GET', JIRA_HOST, JIRA_PATH, f'Bearer {JIRA_BEARER}', b''),
                                ('GET', 'dev.azure.com', AZURE_PATH, 'Basic ' + basic(':' + AZ), b'')])
        for item in self.stub.requests:
            self.assertNotIn('content-length', item['headers'])
            self.assertNotIn('cookie', item['headers'])
        self.assertEqual([row[:2] for row in self.connections()], [['https', 'api.github.com'], ['https', JIRA_HOST], ['https', 'dev.azure.com']])
        self.assertTrue(all(0 < row[3] <= 30 for row in self.connections()), self.connections())
        after = self.snapshot()
        self.assertEqual(sorted(set(after) - set(before)), ['.skillsync', '.skillsync/milestone-tracker.json'])
        self.assertEqual({key: after[key] for key in before}, before)
        self.assert_secretless(out + self.cache.read_text(encoding='utf-8'), 'a clean run')

    def test_text_output_of_a_run_and_exit_code_two_when_one_ticket_fails(self):
        self.three()
        self.stub.states['DEMO-3'] = lambda request: {'status': 404, 'reason': 'Not Found'}
        process = self.skillsync('milestone', 'tracker', str(self.demo), '--run')
        self.assertEqual(process.returncode, 2, process.stdout + process.stderr)
        self.assertIn('status: BLOCKED', process.stdout)
        self.assertIn(f'M2 {JIRA}: unverified (HTTP 404)', process.stdout)
        self.assertEqual([item['method'] for item in self.stub.requests], ['GET'] * 3)
        self.assertEqual(self.view('M1')[0]['state'], 'open')
        self.assertEqual(self.view('M2'), ({'key': JIRA, 'state': None, 'readAt': None, 'drift': None}, ['tracker-unverified']))

    def test_variants_of_the_credentials(self):
        self.three()
        cases = (
            ({'GH_TOKEN': None, 'GITHUB_TOKEN': GH_SECOND}, 0, f'Bearer {GH_SECOND}'),
            ({'GITHUB_TOKEN': GH_SECOND}, 0, f'Bearer {GH}'),
            ({'GH_TOKEN': None}, 0, None),
            ({'JIRA_TOKEN': None, 'JIRA_USER': JIRA_USER, 'JIRA_API_TOKEN': JIRA_API}, 1, 'Basic ' + basic(f'{JIRA_USER}:{JIRA_API}')),
        )
        for env, position, expected in cases:
            with self.subTest(env=sorted(env)):
                self.forget()
                code, data, out = self.tracker('--run', env=env)
                self.assertEqual(code, 0, out)
                self.assertEqual(self.stub.requests[position]['headers'].get('authorization'), expected)
                self.assert_secretless(out, 'variant')

    def test_a_context_path_of_jira_is_kept(self):
        self.milestone(1, JIRA)
        code, _data, out = self.tracker('--run', env={'JIRA_URL': f'https://{JIRA_HOST}/jira/'})
        self.assertEqual(code, 0, out)
        self.assertEqual([item['path'] for item in self.stub.requests], ['/jira' + JIRA_PATH])

    def test_a_jira_address_that_is_not_credential_free_https_sends_nothing(self):
        self.milestone(1, JIRA)
        for address in (f'http://{JIRA_HOST}', f'https://user:{ENV_SECRET}@{JIRA_HOST}', f'https://{JIRA_HOST}/?x={JIRA_BEARER}',
                        f'https://{JIRA_HOST}/#frag', f'ftp://{JIRA_HOST}', 'file:///etc', JIRA_HOST, '', None):
            with self.subTest(address=address):
                code, data, out = self.tracker('--run', env={'JIRA_URL': address})
                self.assertEqual((code, data['status'], data['tickets'][0]['state']), (2, 'BLOCKED', None), out)
                self.assertEqual((self.stub.requests, self.connections()), ([], []))
                self.assert_secretless(out + self.cache.read_text(encoding='utf-8'), 'jira address')

    def test_hostile_ticket_lines_never_leave_the_endpoint_of_their_provider(self):
        tickets = ('github:demo-org/demo-repo#7?x=1', 'github:demo-org/..#7', 'github:evil.example/demo-repo#7',
                   'github:demo-org/demo-repo/../../user#7', 'jira:DEMO-3/../../myself', 'jira:DEMO-3?expand=all',
                   'azure:../demo/31', 'azure:demo-org/demo?api-version=1/31', 'azure:demo-org/demo#x/31',
                   'azure:demo-org/a%2F..%2Fb/31', 'azure:demo-org@evil.example/demo/31', 'azure:demo-org/demo\\..\\x/31',
                   'https://evil.example/7', 'gitlab:demo-org/demo-repo#7', 'github:demo-org/demo-repo#7 update-title')
        for number, ticket in enumerate(tickets, 1):
            self.milestone(number, ticket)
        code, data, out = self.tracker('--run')
        self.assertEqual((code, data['status']), (2, 'BLOCKED'), out)
        self.assertEqual((self.stub.requests, self.connections()), ([], []), 'a hostile ticket line reached the network')
        self.assertEqual([row['state'] for row in data['tickets'] if row['state'] is not None], [])

    def test_the_documented_argument_order_and_the_other_orders(self):
        self.milestone(1)
        self.milestone(2, JIRA)
        project = str(self.demo)
        code, data, out = self.tracker('M1', '--run')
        self.assertEqual((code, [row['milestone'] for row in data['tickets']], len(self.stub.requests)), (0, ['M1'], 1), out)
        # not in the spec: another order is accepted with the same meaning, or refused as a usage error that reads nothing
        for args in ((project, '--run', 'M1'), (project, '--run', '--json', 'M1'), (project, '--json', 'M1', '--run'),
                     ('--run', project, 'M1'), (project, 'M1', '--json', '--run')):
            with self.subTest(args=args[1:]):
                self.forget()
                process = self.skillsync('milestone', 'tracker', *args)
                paths = [item['path'] for item in self.stub.requests]
                sys.stderr.write(f'\n[argument order] {sys.version_info[0]}.{sys.version_info[1]} {args[1:] if args[0] == project else args}: '
                                 f'exit {process.returncode}, {len(paths)} request(s)\n')
                if process.returncode == 0:
                    self.assertEqual(paths, [GITHUB_PATH], 'only the named milestone may be read')
                else:
                    self.assertEqual((process.returncode, paths), (2, []), process.stderr)
                    self.assertIn('usage:', process.stderr)


class NoNetworkWithoutRun(Case):
    def commands(self):
        project = str(self.demo)
        yield from (('milestone', 'tracker', project), ('milestone', 'tracker', project, '--json'), ('milestone', 'tracker', project, 'M1'),
                    ('milestone', 'tracker', '--help'), ('status', project), ('dashboard', 'show', project))
        for action in ('list', 'graph', 'check'):
            yield ('milestone', action, project)
            yield ('milestone', action, project, '--json')
        yield ('milestone', 'show', project, 'M1')

    def check_quiet(self, label):
        for args in self.commands():
            with self.subTest(cache=label, args=args[:2] + args[3:]):
                before = self.snapshot()
                process = self.skillsync(*args)
                self.assertEqual(process.returncode, 0, process.stdout[-1500:] + process.stderr[-1500:])
                self.assertEqual((self.stub.requests, self.connections()), ([], []))
                self.assertEqual(self.snapshot(), before, 'a command without --run wrote into the project')

    def test_no_request_and_no_write_with_and_without_a_cache(self):
        self.three(RECEIVED)
        self.check_quiet('absent')
        self.assertFalse((self.demo / '.skillsync').exists())
        self.assertEqual(self.tracker('--run')[0], 0)
        self.assertEqual(len(self.stub.requests), 3, 'positive control: the stub sees a run')
        self.forget()
        self.check_quiet('present')
        self.stub.states.update({'7': 'closed'})   # a newer state is not seen without --run
        self.assertEqual(self.view('M1'), ({'key': GITHUB, 'state': 'open', 'readAt': self.stored()['readAt'], 'drift': True},
                                           ['tracker-drift']))
        shown = json.loads(self.skillsync('dashboard', 'show', str(self.demo)).stdout)
        self.assertEqual([item['code'] for item in shown['milestoneFindings'] if item['code'].startswith('tracker-')], ['tracker-drift'] * 3)
        self.assertEqual(self.stub.requests, [])

    def test_a_run_for_an_unknown_or_malformed_id_reads_nothing(self):
        self.milestone(1)
        for identity in ('M9', 'm1', 'M0', 'M01', '../M1', 'M1,M2'):
            with self.subTest(identity=identity):
                code, data, out = self.tracker(identity, '--run')
                self.assertEqual((code, data['status']), (2, 'BLOCKED'), out)
        self.assertEqual((self.stub.requests, self.cache.exists()), ([], False))


class Boundaries(Case):
    def plant(self):
        """Adapters of the project and descriptors of a layer whose `argv` writes a marker, and defaults of the layer with `done_states`."""
        marker = self.work / 'executed.log'
        script = 'import sys; open(sys.argv[1], chr(97)).write(sys.argv[2]); print(chr(123) + chr(125))'

        def descriptor(origin):
            argv = json.dumps([sys.executable, '-c', script, str(marker), origin + ';'])
            return (f'version: 1\ncapabilities: [read]\noperations:\n  read:\n    effect: read\n    argv: {argv}\n'
                    '    required_params: []\n    result:\n      type: object\n      required: []\n')

        files = {f'workflow/trackers/{name}.yaml': descriptor('layer') for name in ('github', 'jira', 'azure')}
        files['workflow/defaults.yaml'] = 'version: 1\nmilestones:\n  tracker:\n    done_states: [open]\n'
        layer = self.layer_dir('core', 'core', files)
        self.write_config([('core', 'core', layer)], [(['**'], ['core'])])
        for name in ('github', 'jira', 'azure'):
            self.put(f'.skillsync/providers/{name}.yaml', descriptor('project'))
        self.put('.github/.skillsync.yaml', MANIFEST + 'workflow:\n  delivery:\n    provider: github\n    required_capabilities: [nothing]\n')
        return marker, layer

    def test_planted_adapters_and_layer_descriptors_are_not_executed(self):
        marker, _layer = self.plant()
        self.three(RECEIVED)
        code, data, out = self.tracker('--run')
        self.assertEqual((code, data['status']), (0, 'PASS'), out)
        self.assertFalse(marker.exists(), 'a descriptor was executed')
        self.assertEqual([item['method'] for item in self.stub.requests], ['GET'] * 3)
        self.assertEqual([item['headers']['host'] for item in self.stub.requests], ['api.github.com', JIRA_HOST, 'dev.azure.com'])
        # positive control: the generic command runs the very same files, so the marker is able to appear
        self.put('.github/.skillsync.yaml', MANIFEST + 'workflow:\n  delivery:\n    provider: github\n')
        generic = ('tracker', str(self.demo), '--operation', 'read', '--run')
        self.assertEqual(self.skillsync(*generic).returncode, 0)
        (self.demo / '.skillsync' / 'providers' / 'github.yaml').unlink()
        self.assertEqual(self.skillsync(*generic).returncode, 0)
        self.assertEqual(marker.read_text(encoding='utf-8'), 'project;layer;')

    def test_done_states_of_the_layer_defaults_are_ignored(self):
        _marker, _layer = self.plant()
        self.milestone(1, packages=RECEIVED)
        # positive control: the merged settings of this project do hold the list of the layer
        _root, manifest, layers = load_layer_project(self.demo)
        self.assertEqual(workflow_config(self.demo, manifest, layers)['milestones']['tracker']['done_states'], ['open'])
        self.stub.states['7'] = 'In Review'
        code, data, out = self.tracker('--run')
        self.assertEqual((code, data['doneStates'], data['tickets'][0]['drift']), (0, None, None), out)
        self.assertEqual(self.view(), ({'key': GITHUB, 'state': 'In Review', 'readAt': self.stored()['readAt'], 'drift': None}, []))

    def test_done_states_and_the_cache_belong_to_the_source_checkout_not_to_a_worktree(self):
        main = self.make_repo('main')
        self.demo = main
        self.milestone(1, packages=RECEIVED)
        commit_file(main, '.github/.skillsync.yaml', done_manifest(['Shipped']), 'manifest')
        git(main, 'add', '--', 'docs/milestones/M1-demo.md')
        git(main, 'commit', '-q', '--no-verify', '-m', 'milestone')
        side = self.work / 'side'
        git(main, 'worktree', 'add', '-q', '-b', 'side', str(side))
        self.put('.github/.skillsync.yaml', done_manifest(['open']), side)
        self.milestone(1, 'github:demo-org/demo-repo#8', OPEN, side)   # the copy of the worktree is not read
        before = self.snapshot(side)
        code, data, out = self.tracker('--run', project=side)
        self.assertEqual((code, data['doneStates']), (0, ['Shipped']), out)
        self.assertEqual([item['path'] for item in self.stub.requests], [GITHUB_PATH])
        self.assertEqual(data['tickets'][0]['driftReasons'], ['received-not-final'])
        self.assertEqual(self.snapshot(side), before)
        self.assertTrue((main / '.skillsync' / 'milestone-tracker.json').is_file())
        for project in (main, side):
            self.assertEqual(self.view(project=project)[1], ['tracker-drift'], project)


class Redirects(Case):
    def test_no_redirect_is_followed_and_no_credential_leaves_the_host(self):
        self.three()
        targets = ('https://evil.example.invalid/steal', 'http://evil.example.invalid/steal', '//evil.example.invalid/steal',
                   'http://api.github.com/steal', '/steal?' + ENV_SECRET)
        for status in (301, 302, 303, 307, 308):
            for target in targets if status == 302 else targets[:2]:
                with self.subTest(status=status, target=target.split('?')[0]):
                    self.forget()

                    def redirect(request, status=status, target=target):
                        return {'status': status, 'reason': 'Moved', 'headers': {'Location': target},
                                'body': json.dumps(ticket_body(request, 'done')).encode()}

                    self.stub.states.update({'7': redirect, 'DEMO-3': redirect, '31': redirect})
                    code, data, out = self.tracker('--run')
                    self.assertEqual((code, data['status']), (2, 'BLOCKED'), out)
                    self.assertEqual([(item['headers']['host'], item['path']) for item in self.stub.requests],
                                     [('api.github.com', GITHUB_PATH), (JIRA_HOST, JIRA_PATH), ('dev.azure.com', AZURE_PATH)])
                    self.assertEqual([row[:2] for row in self.connections()],
                                     [['https', 'api.github.com'], ['https', JIRA_HOST], ['https', 'dev.azure.com']])
                    self.assertEqual([row['error'] for row in data['tickets']], [f'HTTP {status}'] * 3)
                    self.assertEqual([row['state'] for row in data['tickets']], [None] * 3)
                    everything = out + self.cache.read_text(encoding='utf-8')
                    self.assertNotIn('evil.example', everything)
                    self.assertNotIn('steal', everything)
                    self.assert_secretless(everything, 'redirect')


class HostileAnswers(Case):
    def refused(self, label, reply, ticket_id='7', env=None, error=None):
        """The answer `reply` gives an unverified ticket, a short error and no crash."""
        self.stub.states[ticket_id] = reply
        code, data, out = self.tracker('--run', env=env)
        self.assertEqual((code, data['status']), (2, 'BLOCKED'), (label, out[-1500:]))
        row = data['tickets'][0]
        self.assertEqual((row['state'], row['readAt'], row['drift']), (None, None, None), label)
        self.assertTrue(row['error'] and len(row['error']) <= 200, (label, row['error']))
        if error:
            self.assertIn(error, row['error'], label)
        self.assert_secretless(out + self.cache.read_text(encoding='utf-8'), label)
        return row['error']

    def test_oversized_malformed_and_broken_answers(self):
        self.milestone(1, packages=RECEIVED)

        def body(data, **more):
            return lambda request: {'body': data, **more}

        good = json.dumps({'number': 7, 'title': 't', 'state': 'done', 'html_url': 'u'}).encode()
        limit = 2 * 1024 * 1024
        self.stub.states['7'] = body(good + b' ' * (limit - len(good)))
        code, data, out = self.tracker('--run')
        self.assertEqual((code, data['tickets'][0]['state']), (0, 'done'), ('exactly the size budget', out[-1500:]))
        self.refused('one byte over', body(good + b' ' * (limit - len(good) + 1)), error='exceeds size budget')
        self.refused('no Content-Length, endless', lambda request: {'raw': b'HTTP/1.0 200 OK\r\n\r\n' + good + b' ' * (3 * limit)},
                     error='exceeds size budget')
        cases = {'empty': b'', 'html': b'<html>' + ENV_SECRET.encode() + b'</html>', 'invalid utf-8': b'{"state": "\xff\xfe"}',
                 'cut json': good[:-5], 'list': b'[1, 2]', 'null': b'null', 'number': b'5', 'string': b'"done"', 'no fields': b'{}',
                 'state alone': b'{"state": "done"}', 'deep': b'[' * 200000, 'huge number': b'{"number": ' + b'9' * 20000 + b'}'}
        for label, data in cases.items():
            with self.subTest(label):
                self.refused(label, body(data))
        with self.subTest('truncated'):
            self.refused('truncated', body(good[:10], headers={'Content-Length': '500'}))
        with self.subTest('closed without an answer'):
            self.refused('closed', lambda request: {'close': True})
        with self.subTest('not HTTP'):
            self.refused('not HTTP', lambda request: {'raw': f'nonsense Bearer {GH}\r\n\r\n'.encode()}, error='BadStatusLine')
        with self.subTest('endless header'):
            self.refused('header', lambda request: {'raw': b'HTTP/1.0 200 OK\r\nX: ' + GH.encode() * 4000 + b'\r\n\r\n'})
        self.assertEqual({item['method'] for item in self.stub.requests}, {'GET'})
        self.assertEqual(self.view(), ({'key': GITHUB, 'state': None, 'readAt': None, 'drift': None}, ['tracker-unverified']))

    def test_a_silent_server_ends_as_timed_out(self):
        self.milestone(1)
        error = self.refused('hang', lambda request: {'hang': 20, 'body': b'{}'}, env={'STUB_TIMEOUT': '1'}, error='timed out')
        self.assertEqual(error, 'timed out')

    def test_a_state_that_is_no_text_is_no_state(self):
        for number, ticket in ((1, GITHUB), (2, JIRA), (3, AZURE)):
            self.milestone(1, ticket, RECEIVED)
            identity = {1: '7', 2: 'DEMO-3', 3: '31'}[number]
            for value in (None, 5, 1.5, True, [], ['done'], {'name': 'done'}, '', '   ', '\x00\x1b​', '\ud800'):
                with self.subTest(provider=ticket.split(':')[0], value=value):
                    self.refused(repr(value), value, identity, error='the answer has no state')

    def test_a_hostile_state_is_one_short_clean_line_on_every_surface(self):
        self.milestone(1, packages=RECEIVED)
        pair = 'pass' + 'word=' + 'Zmyslone' + '123'
        hostile = {
            'secrets': f'{ENV_SECRET} {pair} {GH} {AZ} {JIRA_BEARER}',
            'controls': 'open\x1b[31m\x00\x07\r\nstatus: PASS forged line‮​\x85end',
            'split': GH[:5] + '\x00' + GH[5:9] + '​' + GH[9:12] + '\x1b' + GH[12:],
            'surrogate': 'open \udcff\ud800 end',
            'long': 'x' * (1024 * 1024),
            'cut inside a secret': 'y' * 190 + GH,
            'cut inside an env secret': 'y' * 195 + ENV_SECRET,
        }
        for label, state in hostile.items():
            with self.subTest(label):
                self.stub.states['7'] = state
                process = self.skillsync('milestone', 'tracker', str(self.demo), '--run')
                self.assertEqual(process.returncode, 0, process.stdout[-1000:] + process.stderr[-1000:])
                code, data, out = self.tracker('--run')
                self.assertEqual(code, 0, out[-1000:])
                shown = data['tickets'][0]['state']
                self.assertLessEqual(len(shown), 200)
                self.assertEqual([char for char in shown if unicodedata.category(char) in ('Cc', 'Cf', 'Cs', 'Zl', 'Zp')], [])
                text = self.cache.read_text(encoding='utf-8')
                self.assertLess(len(text), 4000)
                for where, output in (('text', process.stdout + process.stderr), ('json', out), ('cache', text), *self.readers()):
                    self.assert_secretless(output, f'{label}: {where}')
                    self.assertNotIn('Zmyslone', output, f'{label}: {where}')
                    self.assertNotIn('\x1b', output, f'{label}: {where}')
                    self.assertNotIn('y' * 190 + GH[:6], output, f'{label}: {where}')
                # a state of the tracker never adds a line of its own to the report
                self.assertEqual([line for line in process.stdout.splitlines() if line.startswith('status:')],
                                 [process.stdout.splitlines()[-1]])


class Secrets(Case):
    def echo(self, request):
        return request['headers'].get('authorization', '')

    def test_a_credential_echoed_as_the_state_is_masked(self):
        self.three(RECEIVED)
        for env in ({}, {'JIRA_TOKEN': None, 'JIRA_USER': JIRA_USER, 'JIRA_API_TOKEN': JIRA_API}):
            for bare in (False, True):
                with self.subTest(basic_jira=bool(env), bare=bare):
                    def echo(request, bare=bare):
                        value = self.echo(request)
                        return {'body': json.dumps(ticket_body(request, value.split(' ', 1)[1] if bare else value)).encode()}

                    self.forget()
                    self.stub.states.update({'7': echo, 'DEMO-3': echo, '31': echo})
                    code, data, out = self.tracker('--run', env=env)
                    self.assertEqual(code, 0, out)
                    # positive control: the stub did receive the credentials that must not come back
                    self.assertEqual(sum(bool(item['headers'].get('authorization')) for item in self.stub.requests), 3)
                    self.assertTrue(all('[REDACTED]' in row['state'] for row in data['tickets']), data['tickets'])
                    self.assert_secretless(out + self.cache.read_text(encoding='utf-8'), 'echo')
                    for where, output in self.readers():
                        self.assert_secretless(output, where)

    def test_a_token_with_a_space_around_it_echoed_without_it_is_masked(self):
        """A server trims the value of a header: what comes back lacks the space that stands in the environment variable."""
        self.milestone(1)
        self.stub.states['7'] = GH
        code, _data, out = self.tracker('--run', env={'GH_TOKEN': GH + ' '})
        self.assertEqual(code, 0, out)
        self.assertEqual(self.stub.requests[0]['headers']['authorization'].strip(), f'Bearer {GH}')
        self.assert_secretless(out + self.cache.read_text(encoding='utf-8'), 'trailing space')

    def test_http_errors_that_echo_the_credential(self):
        self.three()
        for status in (400, 401, 403, 404, 429, 500, 502, 600):
            with self.subTest(status=status):
                def failing(request, status=status):
                    value = self.echo(request)
                    return {'status': status, 'reason': f'refused {value}', 'body': f'{value} {ENV_SECRET}'.encode(),
                            'headers': {'WWW-Authenticate': value, 'X-Echo': f'{value} {ENV_SECRET}', 'Retry-After': '0',
                                        'Location': f'https://evil.example.invalid/{value.split(" ", 1)[1]}'}}

                self.forget()
                self.stub.states.update({'7': failing, 'DEMO-3': failing, '31': failing})
                process = self.skillsync('milestone', 'tracker', str(self.demo), '--run')
                code, data, out = self.tracker('--run')
                self.assertEqual((process.returncode, code), (2, 2), out)
                self.assertEqual([row['error'] for row in data['tickets']], [f'HTTP {status}'] * 3)
                self.assertEqual(len(self.stub.requests), 6, 'one request per ticket and run, no retry')
                for where, output in (('text', process.stdout + process.stderr), ('json', out),
                                      ('cache', self.cache.read_text(encoding='utf-8')), ('status', self.status()[1])):
                    self.assert_secretless(output, where)

    def broken_tokens(self):
        head, tail = 'stubnl' + '-head-7741', 'stubnl' + '-tail-8852'
        for label, value in (('newline', f'{head}\n{tail}'), ('crlf', f'{head}\r\n{tail}'), ('trailing newline', f'{head}{tail}\n'),
                             ('carriage return', f'{head}\r{tail}'), ('outside latin-1', f'{head}ł{tail}')):
            yield label, value, (head, tail)

    def test_a_token_that_cannot_stand_in_a_header_is_not_repeated_by_milestone_tracker(self):
        self.milestone(1)
        self.milestone(2, JIRA)
        for label, value, pieces in self.broken_tokens():
            with self.subTest(label):
                env = {'GH_TOKEN': value, 'JIRA_TOKEN': value}
                process = self.skillsync('milestone', 'tracker', str(self.demo), '--run', env=env)
                code, data, out = self.tracker('--run', env=env)
                self.assertEqual((process.returncode, code), (2, 2), out)
                self.assertEqual([row['state'] for row in data['tickets']], [None, None])
                self.assertEqual(self.stub.requests, [])
                everything = process.stdout + process.stderr + out + self.cache.read_text(encoding='utf-8')
                everything += self.skillsync('status', str(self.demo), env=env).stdout
                for piece in pieces:
                    self.assertNotIn(piece, everything, label)

    def test_a_token_that_cannot_stand_in_a_header_is_not_repeated_by_the_generic_tracker(self):
        layer = ROOT / 'library'
        self.write_config([('core', 'core', layer)], [(['**'], ['core'])])
        params = {'github': {'repo': 'demo-org/demo-repo', 'id': '7'}, 'jira': {'id': 'DEMO-3'}}
        for provider, values in params.items():
            self.put('.github/.skillsync.yaml', MANIFEST + f'workflow:\n  delivery:\n    provider: {provider}\n    required_capabilities: []\n')
            command = ('tracker', str(self.demo), '--operation', 'read', '--params', json.dumps(values), '--run')
            self.forget()
            control = self.skillsync(*command)
            self.assertEqual((control.returncode, len(self.stub.requests)), (0, 1), control.stdout + control.stderr)
            for label, value, pieces in self.broken_tokens():
                with self.subTest(provider=provider, token=label):
                    self.forget()
                    process = self.skillsync(*command, env={'GH_TOKEN': value, 'JIRA_TOKEN': value})
                    self.assertEqual((process.returncode, self.stub.requests), (2, []), process.stdout + process.stderr)
                    for piece in pieces:
                        self.assertNotIn(piece, process.stdout + process.stderr, label)

    def test_a_ticket_line_that_holds_a_secret_is_not_requested(self):
        pair = 'pass' + 'word=' + 'Zmyslone' + '123'
        tickets = (f'azure:demo-org/{AZ}/31', f'azure:{GH}/demo/32', f'github:demo-org/{GH}#9', f'azure:demo-org/{ENV_SECRET}/33',
                   f'azure:demo-org/{pair}/34', f'azure:demo-org/{basic(":" + AZ)}/35')
        for number, ticket in enumerate(tickets, 1):
            self.milestone(number, ticket)
        self.milestone(7)
        process = self.skillsync('milestone', 'tracker', str(self.demo), '--run')
        code, data, out = self.tracker('--run')
        self.assertEqual((process.returncode, code), (2, 2), out)
        self.assertEqual([item['path'] for item in self.stub.requests], [GITHUB_PATH] * 2)
        # a masked line that lost the shape of a ticket (M3, M5) is `bad-ticket`; the others are listed and refused
        self.assertEqual([(row['milestone'], row['state']) for row in data['tickets']],
                         [('M1', None), ('M2', None), ('M4', None), ('M6', None), ('M7', 'open')])
        self.assertEqual([item['path'] for item in data['findings'] if item['code'] == 'bad-ticket'],
                         ['docs/milestones/M3-demo.md', 'docs/milestones/M5-demo.md'])
        for where, output in (('text', process.stdout + process.stderr), ('json', out), ('cache', self.cache.read_text(encoding='utf-8')),
                              *self.readers()):
            self.assert_secretless(output, where)
            self.assertNotIn('Zmyslone', output, where)


class Drift(Case):
    def read(self, state, *only):
        self.stub.states['7'] = state
        return self.tracker(*only, '--run')

    def failing(self, status=500):
        return lambda request: {'status': status, 'reason': 'down'}

    def expect(self, state, drift, reasons):
        code, data, out = self.read(state)
        self.assertEqual(code, 0, out)
        row = data['tickets'][0]
        self.assertEqual((row['state'], row['drift'], row['driftReasons']), (state, drift, reasons))
        view, codes = self.view()
        self.assertEqual((view['state'], view['drift'], codes), (state, drift, ['tracker-drift'] if drift else []))

    def lost(self, reply):
        code, _data, out = self.read(reply)
        self.assertEqual(code, 2, out)
        self.assertEqual(self.view(), ({'key': GITHUB, 'state': None, 'readAt': None, 'drift': None}, ['tracker-unverified']))

    def test_transitions_over_several_runs(self):
        self.milestone(1)
        self.expect('open', False, [])
        self.expect('Done', False, [])
        self.expect('open', True, ['left-final'])
        self.lost(self.failing())
        self.lost(self.failing(401))
        self.lost(lambda request: {'body': b'not json'})
        self.assertEqual(self.stored()['lastState'], 'open')
        self.expect('In Review', True, ['left-final'])
        self.milestone(1, packages=RECEIVED)
        self.assertEqual(self.view()[0]['drift'], True)
        self.expect('In Review', True, ['received-not-final', 'left-final'])
        self.expect('CLOSED', False, [])
        self.lost(self.failing())
        self.expect('done', False, [])
        self.expect('open', True, ['received-not-final', 'left-final'])
        self.expect('closed', False, [])
        self.milestone(1)
        self.expect('closed', False, [])

    def test_a_failure_right_after_a_final_state_does_not_forget_it(self):
        self.milestone(1)
        self.expect('closed', False, [])
        for _ in range(3):
            self.lost(self.failing())
        self.expect('open', True, ['left-final'])

    def test_received_packages_alone_drift_until_the_state_is_final(self):
        self.milestone(1, packages=RECEIVED)
        self.expect('open', True, ['received-not-final'])
        self.assertEqual(self.view()[1], ['tracker-drift'])
        self.expect('done', False, [])

    def test_another_ticket_starts_a_new_history(self):
        self.milestone(1)
        self.read('done')
        self.read('open')
        self.milestone(1, 'github:demo-org/demo-repo#8')
        self.assertEqual(self.view()[1], ['tracker-unverified'])
        self.stub.states['8'] = 'open'
        code, data, out = self.tracker('--run')
        self.assertEqual((code, data['tickets'][0]['drift'], data['tickets'][0]['previousState']), (0, False, None), out)

    def test_a_run_for_one_milestone_keeps_the_entries_of_the_others(self):
        self.milestone(1)
        self.milestone(2, JIRA)
        self.assertEqual(self.tracker('--run')[0], 0)
        self.read('done')
        self.read('open')
        kept = self.stored('M1')
        self.assertEqual(self.tracker('M2', '--run')[0], 0)
        self.assertEqual(self.stored('M1'), kept)
        self.assertEqual(self.view('M1')[1], ['tracker-drift'])

    def test_two_milestones_with_one_ticket_take_one_request_and_judge_alone(self):
        self.milestone(1, packages=RECEIVED)
        self.milestone(2)
        code, data, out = self.tracker('--run')
        self.assertEqual((code, len(self.stub.requests)), (0, 1), out)
        self.assertEqual([(row['milestone'], row['state'], row['drift']) for row in data['tickets']],
                         [('M1', 'open', True), ('M2', 'open', False)])
        self.assertEqual((self.view('M1')[1], self.view('M2')[1]), (['tracker-drift'], []))
        # a history of one milestone does not become the history of the other
        self.assertEqual(self.tracker('M2', '--run')[0], 0)
        self.stub.states['7'] = 'done'
        self.assertEqual(self.tracker('M1', '--run')[0], 0)
        self.stub.states['7'] = 'open'
        self.forget()
        code, data, out = self.tracker('--run')
        self.assertEqual((code, len(self.stub.requests)), (0, 1), out)
        self.assertEqual([row['driftReasons'] for row in data['tickets']], [['received-not-final', 'left-final'], []])
        self.stub.states['7'] = self.failing()
        self.forget()
        code, data, out = self.tracker('--run')
        self.assertEqual((code, len(self.stub.requests), [row['state'] for row in data['tickets']]), (2, 1, [None, None]), out)

    def test_leaving_a_final_state_is_seen_whatever_the_spaces_of_its_name(self):
        """`done_states` and the answer name the same state; the stored copy of it is a cleaned line."""
        names = {'one space': 'Gotowe do wydania', 'two spaces': 'Gotowe  do wydania', 'no-break space': 'Gotowe do wydania',
                 'zero-width space': 'Gotowe​do wydania', 'tab': 'Gotowe\tdo wydania', 'long': 'Gotowe ' + 'x' * 220}
        self.milestone(1)
        for label, name in names.items():
            with self.subTest(label):
                self.cache.unlink(missing_ok=True)
                self.put('.github/.skillsync.yaml', done_manifest([name]))
                code, data, out = self.read(name)
                self.assertEqual((code, data['tickets'][0]['drift']), (0, False), out)
                code, data, out = self.read('open')
                self.assertEqual((code, data['tickets'][0]['driftReasons']), (0, ['left-final']), (label, out))


class HostileCache(Case):
    def entry(self, **values):
        return {'key': GITHUB, 'state': 'PLANTED-STATE', 'readAt': '2026-01-02T10:00:00+00:00', 'drift': False, 'driftReasons': [],
                **values}

    def document(self, entry):
        return json.dumps({'schema': 1, 'milestones': {'M1': entry}})

    def refused(self, label):
        report, out = self.status()
        self.assertEqual(report['status'], 'PASS', label)
        self.assertNotIn('PLANTED-STATE', out, label)
        self.assertEqual(self.view(), ({'key': GITHUB, 'state': None, 'readAt': None, 'drift': None}, ['tracker-unverified']), label)
        for _where, output in self.readers():
            self.assertNotIn('PLANTED-STATE', output, label)
        code, data, out = self.tracker('--run')
        self.assertEqual((code, data['status']), (2, 'BLOCKED'), (label, out))
        self.assertEqual((self.stub.requests, self.connections()), ([], []), label)

    def test_a_cache_that_is_no_plain_readable_file_is_refused_and_left_alone(self):
        self.milestone(1)
        outside = self.work / 'outside.json'
        outside.write_text(self.document(self.entry()), encoding='utf-8')
        kinds = {'invalid utf-8': lambda: self.cache.write_bytes(self.document(self.entry()).encode() + b'\xff'),
                 'oversized': lambda: self.cache.write_text(self.document(self.entry()) + ' ' * (2 * 1024 * 1024), encoding='utf-8'),
                 'directory': self.cache.mkdir,
                 'entries are a list': lambda: self.cache.write_text('{"schema": 1, "milestones": [1]}', encoding='utf-8')}
        if OS_CAN_SYMLINK:
            kinds['link to a file outside'] = lambda: os.symlink(outside, self.cache)
            kinds['dangling link'] = lambda: os.symlink(self.work / 'nowhere.json', self.cache)
        if hasattr(os, 'mkfifo'):
            kinds['fifo'] = lambda: os.mkfifo(self.cache)
        for label, make in kinds.items():
            with self.subTest(label):
                self.cache.parent.mkdir(exist_ok=True)
                make()
                try:
                    original = self.cache.lstat()
                    self.refused(label)
                    self.assertEqual((self.cache.lstat().st_mode, self.cache.lstat().st_size, self.cache.lstat().st_mtime_ns),
                                     (original.st_mode, original.st_size, original.st_mtime_ns), label)
                    self.assertEqual(outside.read_text(encoding='utf-8'), self.document(self.entry()), label)
                    self.assertFalse((self.work / 'nowhere.json').exists(), label)
                finally:
                    if self.cache.is_dir() and not self.cache.is_symlink():
                        self.cache.rmdir()
                    else:
                        self.cache.unlink(missing_ok=True)

    def test_a_linked_lock_file_stores_nothing_and_touches_nothing_outside(self):
        self.milestone(1)
        outside = self.work / 'outside.lock'
        outside.write_text('keep', encoding='utf-8')
        lock = self.cache.parent / 'milestone-tracker.lock'
        lock.parent.mkdir()
        if OS_CAN_SYMLINK:
            os.symlink(outside, lock)
        else:
            lock.mkdir()   # no link on this host: another thing that is not a lock file
        code, data, out = self.tracker('--run')
        self.assertEqual((code, data['status'], self.cache.exists()), (2, 'BLOCKED', False), out)
        self.assertEqual(outside.read_text(encoding='utf-8'), 'keep')

    def test_planted_values_of_a_readable_cache_are_cleaned_everywhere(self):
        self.milestone(1)
        dirty = f'open\x1b[31m\r\nforged ‮{ENV_SECRET} {GH} ' + 'z' * 100000
        entry = self.entry(state=dirty, error=dirty, lastState=dirty, previousState=dirty, drift=True,
                           driftReasons=[dirty, 'left-final', {'a': 1}], readAt='2026-01-02T10:00:00+00:00')
        self.put('.skillsync/milestone-tracker.json', json.dumps(
            {'schema': 1, 'milestones': {'M1': entry, '../M2': entry, '__proto__': entry, f'M2\n{GH}': entry}}))
        view, codes = self.view()
        self.assertLessEqual(len(view['state']), 200)
        self.assertEqual(codes, ['tracker-drift'])
        for where, output in self.readers():
            self.assert_secretless(output, where)
            self.assertNotIn('\x1b', output, where)
            self.assertNotIn('z' * 201, output, where)
        self.assertEqual(self.tracker('--run')[0], 0)
        text = self.cache.read_text(encoding='utf-8')
        self.assertEqual(sorted(json.loads(text)['milestones']), ['M1'])
        self.assert_secretless(text, 'rewritten cache')
        self.assertLess(len(text), 4000)


if __name__ == '__main__':
    unittest.main()
