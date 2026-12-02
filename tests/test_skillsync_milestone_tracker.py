"""K12 (F4): `skillsync milestone tracker [--run]`, the cache of the reads and the drift. Dane zmyślone, żadnego prawdziwego trackera.

Atrapa HTTP: `tracker_http.build_opener` zastąpiony obiektem, który zapisuje metodę i adres każdego żądania i odpowiada z tabeli; każdy
inny dostęp do sieci (`socket.connect`) kończy test błędem. Komenda biegnie w tym procesie (`milestone_cli`), `status` przez
`status.project_status`.

Dowód zdolności do porażki: bez zapisu `leftFinal` test `test_leaving_a_final_state_stays_over_reads_and_failures` czerwienieje; z odczytem
`done_states` ze scalonych ustawień albo deskryptora dostawcy czerwienieją testy `Boundaries`.
"""
import contextlib
import io
import json
import os
import shutil
import socket
import sys
import tempfile
import time
import unittest
import unittest.mock
from pathlib import Path
from urllib.error import HTTPError

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import milestone_cli, milestone_tracker as mt, status, tracker_http  # noqa: E402
from skillsync_workflow.common import read_project  # noqa: E402
from tmp_paths import descend  # noqa: E402
import test_skillsync_milestone_check as base  # noqa: E402

NAMES = ('GH_TOKEN', 'GITHUB_TOKEN', 'JIRA_URL', 'JIRA_TOKEN', 'JIRA_USER', 'JIRA_API_TOKEN', 'AZURE_DEVOPS_EXT_PAT')
ENV = {'JIRA_URL': 'https://jira.example.invalid', 'JIRA_TOKEN': 'jira-' + 'made-up-4471', 'AZURE_DEVOPS_EXT_PAT': 'az-' + 'made-up-5582'}
MANIFEST = 'project:\n  name: demo\n'
DONE = MANIFEST + 'workflow:\n  milestones:\n    tracker:\n      done_states: [Done, closed]\n'
GITHUB = 'github:demo-org/demo-repo#7'
RECEIVED = [('P1', '', '', base.RECEIVED)]
OPEN = [('P1', '', '', '')]


class Response(io.BytesIO):
    pass


class Stub:
    """The answers of the trackers by the number or key of the ticket: a state, or an exception to raise."""

    def __init__(self):
        self.states, self.requests = {}, []

    def open(self, request, timeout=None):
        self.requests.append((request.get_method(), request.full_url))
        identity = request.full_url.split('?')[0].rsplit('/', 1)[1]
        state = self.states[identity]
        if isinstance(state, BaseException):
            raise state
        if 'api.github.com' in request.full_url:
            body = {'number': int(identity), 'title': 't', 'state': state, 'html_url': 'u'}
        elif 'dev.azure.com' in request.full_url:
            body = {'id': int(identity), 'fields': {'System.Title': 't', 'System.State': state}, '_links': {'html': {'href': 'u'}}}
        else:
            body = {'key': identity, 'fields': {'summary': 't', 'status': {'name': state}}}
        return Response(json.dumps(body).encode())


class Tree(unittest.TestCase):
    def setUp(self):
        self.base = Path(tempfile.mkdtemp(prefix='milestone-tracker-'))
        self.addCleanup(shutil.rmtree, self.base, True)
        self.root = self.base / 'demo'
        self.root.mkdir()
        self.put('.github/.skillsync.yaml', DONE)
        environment = {name: value for name, value in os.environ.items() if name not in NAMES}
        patch = unittest.mock.patch.dict(os.environ, {**environment, **ENV}, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.stub = Stub()
        for target, name, value in ((tracker_http, 'build_opener', lambda *handlers: self.stub),
                                    (socket.socket, 'connect', unittest.mock.Mock(side_effect=AssertionError('network')))):
            patch = unittest.mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)

    def put(self, rel, content):
        path = descend(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding='utf-8')
        return path

    def milestone(self, number=1, ticket=GITHUB, packages=OPEN, status_word='in_progress'):
        text = base.doc(number, status=status_word, packages=packages)
        if ticket:
            text = text.replace('Source: brief', f'Source: brief\nTicket: {ticket}')
            self.assertIn(f'Ticket: {ticket}', text)
        self.put(f'docs/milestones/M{number}-demo.md', text)

    def command(self, *args):
        """`(exit code, JSON)` of `milestone tracker <root> ...`."""
        import argparse
        parser = argparse.ArgumentParser()
        milestone_cli.register(parser.add_subparsers(dest='command'))
        parsed = parser.parse_args(['milestone', 'tracker', str(self.root), *args, '--json'])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            code = parsed.func(parsed)
        return code, json.loads(out.getvalue())

    def status(self):
        root, manifest = read_project(self.root)
        return status.project_status(root, manifest)

    def tracker(self, identity='M1'):
        report = self.status()
        self.assertEqual(report['status'], 'PASS')
        row = next(row for row in report['milestones'] if row['id'] == identity)
        codes = sorted(item['code'] for item in report['milestoneFindings'] if item['code'].startswith('tracker-'))
        return row['tracker'], codes

    @property
    def cache(self):
        return self.root / '.skillsync' / 'milestone-tracker.json'


class PlanAndRead(Tree):
    def test_plan_uses_no_network_and_writes_nothing(self):
        self.milestone(1)
        self.milestone(2, 'jira:DEMO-2')
        os.environ.pop('JIRA_TOKEN')
        code, data = self.command()
        self.assertEqual((code, data['status'], data['run']), (0, 'NOT_RUN', False))
        self.assertEqual([row['key'] for row in data['tickets']], [GITHUB, 'jira:DEMO-2'])
        self.assertEqual(data['tickets'][1]['configuration']['missing'], ['JIRA_TOKEN|JIRA_USER+JIRA_API_TOKEN'])
        self.assertEqual(self.stub.requests, [])
        self.assertFalse((self.root / '.skillsync').exists())

    def test_run_reads_the_three_providers_with_get_only_and_status_reads_the_cache(self):
        self.milestone(1)
        self.milestone(2, 'jira:DEMO-2', RECEIVED)
        self.milestone(3, 'azure:demo-org/demo project/31', RECEIVED)
        self.milestone(4, ticket=None)
        self.stub.states = {'7': 'open', 'DEMO-2': 'In Review', '31': 'CLOSED'}
        code, data = self.command('--run')
        self.assertEqual((code, data['status']), (0, 'PASS'), data)
        self.assertEqual([method for method, _url in self.stub.requests], ['GET'] * 3)
        before, count = self.cache.read_bytes(), len(self.stub.requests)
        tracker, codes = self.tracker('M2')
        self.assertEqual((tracker['key'], tracker['state'], tracker['drift']), ('jira:DEMO-2', 'In Review', True))
        self.assertTrue(tracker['readAt'])
        self.assertEqual(sorted(tracker), ['drift', 'key', 'readAt', 'state'])
        self.assertEqual(codes, ['tracker-drift'])
        self.assertFalse(self.tracker('M1')[0]['drift'])   # a package is not received
        self.assertFalse(self.tracker('M3')[0]['drift'])   # final, compared without case
        self.assertIsNone(self.tracker('M4')[0])
        self.assertEqual((self.cache.read_bytes(), len(self.stub.requests)), (before, count))

    def test_one_milestone_and_an_unknown_one(self):
        self.milestone(1)
        self.milestone(2, 'jira:DEMO-2')
        self.stub.states = {'DEMO-2': 'Open'}
        self.assertEqual(self.command('M2', '--run')[0], 0)
        self.assertEqual(len(self.stub.requests), 1)
        code, data = self.command('M9', '--run')
        self.assertEqual((code, data['status']), (2, 'BLOCKED'))

    def test_failed_read_is_unverified_and_blocked(self):
        self.milestone(1)
        self.milestone(2, 'jira:DEMO-2')
        self.stub.states = {'7': HTTPError('https://api.github.com/x', 404, 'server text', {}, None), 'DEMO-2': 'Open'}
        code, data = self.command('--run')
        self.assertEqual((code, data['status']), (2, 'BLOCKED'))
        self.assertEqual(data['tickets'][0]['error'], 'HTTP 404')
        self.assertEqual(data['tickets'][1]['state'], 'Open')
        tracker, codes = self.tracker('M1')
        self.assertEqual((tracker['state'], tracker['readAt'], tracker['drift']), (None, None, None))
        self.assertEqual(codes, ['tracker-unverified'])

    def test_never_read_has_no_state_and_no_warning_and_another_ticket_is_unverified(self):
        self.milestone(1)
        self.assertEqual(self.tracker(), ({'key': GITHUB, 'state': None, 'readAt': None, 'drift': None}, []))
        self.stub.states = {'7': 'open', '8': 'open'}
        self.command('--run')
        self.assertEqual(self.tracker()[1], [])
        self.milestone(1, 'github:demo-org/demo-repo#8')
        self.assertEqual(self.tracker()[1], ['tracker-unverified'])

    def test_azure_name_refused_by_the_driver_and_missing_configuration(self):
        self.milestone(1, 'azure:demo-org/Zażółć/31')
        self.milestone(2, 'jira:DEMO-2')
        os.environ.pop('JIRA_TOKEN')
        code, data = self.command('--run')
        self.assertEqual(code, 2)
        self.assertEqual([row['state'] for row in data['tickets']], [None, None])
        self.assertIn('Invalid tracker path segment', data['tickets'][0]['error'])
        self.assertIn('Configure Jira authentication', data['tickets'][1]['error'])
        self.assertEqual(self.stub.requests, [])

    def test_bad_ticket_line_blocks_a_run(self):
        self.put('docs/milestones/M1-demo.md', base.doc(1).replace('Source: brief', 'Source: brief\nTicket: jira:nope'))
        code, data = self.command('--run')
        self.assertEqual((code, data['status']), (2, 'BLOCKED'))
        self.assertEqual([item['code'] for item in data['findings']], ['bad-ticket'])

    def test_project_without_a_ticket_needs_nothing(self):
        self.milestone(1, ticket=None)
        self.put('.github/.skillsync.yaml', MANIFEST)
        self.assertEqual(self.command('--run')[0], 0)
        self.assertEqual(self.tracker(), (None, []))
        self.assertFalse((self.root / '.skillsync').exists())


class Drift(Tree):
    def read(self, state):
        self.stub.states = {'7': state}
        self.command('--run')
        return self.tracker()[0]['drift']

    def test_leaving_a_final_state_stays_over_reads_and_failures(self):
        self.milestone(1)
        self.assertFalse(self.read('open'))
        self.assertFalse(self.read('done'))
        self.assertTrue(self.read('open'))
        self.assertTrue(self.read('blocked'))
        self.assertIsNone(self.read(OSError('down')))
        self.assertTrue(self.read('open'))
        self.assertEqual(json.loads(self.cache.read_text(encoding='utf-8'))['milestones']['M1']['driftReasons'], ['left-final'])
        self.assertFalse(self.read('Done'))
        self.assertEqual(self.tracker()[1], [])

    def test_a_failure_between_final_and_open_keeps_the_history(self):
        self.milestone(1)
        self.read('closed')
        self.read(OSError('down'))
        self.assertTrue(self.read('open'))

    def test_without_the_list_the_state_is_shown_without_a_judgement(self):
        self.put('.github/.skillsync.yaml', MANIFEST)
        self.milestone(1, packages=RECEIVED)
        self.assertIsNone(self.read('open'))
        self.assertEqual(self.tracker()[0]['state'], 'open')
        self.assertEqual(self.tracker()[1], [])

    def test_bad_values_give_a_warning(self):
        self.milestone(1, packages=RECEIVED)
        for value in ('Done', '[]', '[1]', "['']", 'null', '{a: b}', '["\\u200B"]', '[Done, "\\x01\\x02"]'):
            with self.subTest(value=value):
                self.put('.github/.skillsync.yaml', MANIFEST + f'workflow:\n  milestones:\n    tracker:\n      done_states: {value}\n')
                self.assertIsNone(self.read('open'))
                report = self.status()
                found = [item for item in report['milestoneFindings'] if item['code'] == 'bad-config']
                self.assertEqual([(item['severity'], item['path']) for item in found], [('warning', '.github/.skillsync.yaml')])
                code, data = self.command()
                self.assertEqual((code, data['doneStates'], [item['code'] for item in data['findings']]), (0, None, ['bad-config']))
                self.assertIn('not configured', '\n'.join(mt.render_lines(data)))
        self.put('.github/.skillsync.yaml', MANIFEST + 'workflow:\n  milestones: nope\n')
        self.assertEqual([item.code for item in mt.config_problems(self.root)], ['bad-config'])


class Masking(Tree):
    def test_a_short_user_name_does_not_mask_or_refuse_an_ordinary_key(self):
        os.environ.update({'JIRA_USER': 'demo', 'JIRA_API_TOKEN': 'api-' + 'made-up-3316'})
        self.milestone(1)
        self.stub.states = {'7': 'demo review'}
        code, data = self.command('--run')
        self.assertEqual((code, data['status']), (0, 'PASS'), data)
        self.assertEqual((data['tickets'][0]['key'], data['tickets'][0]['state']), (GITHUB, 'demo review'))
        self.assertEqual(len(self.stub.requests), 1)
        tracker, codes = self.tracker()
        self.assertEqual((tracker['key'], tracker['state'], codes), (GITHUB, 'demo review', []))

    def test_a_credential_shorter_than_the_minimum_masks_nothing(self):
        short = 'e' * (mt.CREDENTIAL_MIN - 1)
        os.environ.update({'GH_TOKEN': short, 'JIRA_TOKEN': short})
        self.milestone(1, 'github:demo-org/tree-repo#7')
        self.stub.states = {'7': f'{short} open'}
        code, data = self.command('--run')
        self.assertEqual((code, data['status']), (0, 'PASS'), data)
        self.assertEqual((data['tickets'][0]['key'], data['tickets'][0]['state']),
                         ('github:demo-org/tree-repo#7', f'{short} open'))
        self.assertNotIn('[REDACTED]', self.cache.read_text(encoding='utf-8') + json.dumps(self.status()['milestones']))


class CacheRead(Tree):
    ENTRY = {'key': GITHUB, 'state': 'open', 'readAt': '2026-01-02T10:00:00+00:00'}

    def plant(self, identities):
        self.put('.skillsync/milestone-tracker.json', json.dumps({'schema': 1, 'milestones': {name: self.ENTRY for name in identities}}))

    def test_only_the_needed_entries_are_cleaned_and_a_rewrite_keeps_a_bounded_number(self):
        self.plant([f'x{n}' for n in range(5)] + [f'M{n}' for n in range(2, 12)] + ['M1'])
        with unittest.mock.patch.object(mt, '_entry', wraps=mt._entry) as entry, \
                unittest.mock.patch.object(mt, '_credentials', wraps=mt._credentials) as credentials:
            entries, problem = mt.read_cache(self.root, {'M1'}, others=False)
        self.assertEqual((sorted(entries), problem, entry.call_count, credentials.call_count), (['M1'], None, 1, 1))
        with unittest.mock.patch.object(mt, 'ENTRY_LIMIT', 3):
            self.assertEqual(sorted(mt.read_cache(self.root, {'M1'})[0]), ['M1', 'M2', 'M3', 'M4'])
            self.milestone(1)
            self.stub.states = {'7': 'open'}
            self.assertEqual(self.command('--run')[0], 0)
        stored = json.loads(self.cache.read_text(encoding='utf-8'))['milestones']
        self.assertEqual(sorted(stored), ['M1', 'M2', 'M3', 'M4'])
        self.assertEqual(stored['M1']['previousState'], None)
        self.assertEqual(stored['M1']['lastState'], 'open')

    def test_a_refusal_of_windows_during_a_replace_is_retried_and_a_lasting_one_is_reported(self):
        from skillsync_workflow import prototype_server
        self.plant(['M1'])
        real, calls = mt.read_json, []

        def once(path):
            calls.append(path)
            if len(calls) < 3:
                raise PermissionError('replaced right now')
            return real(path)

        with unittest.mock.patch.object(prototype_server, '_WINDOWS', True):
            with unittest.mock.patch.object(mt, 'read_json', once):
                entries, problem = mt.read_cache(self.root, {'M1'})
            self.assertEqual((sorted(entries), problem, len(calls)), (['M1'], None, 3))
            started = time.monotonic()
            with unittest.mock.patch.object(mt, 'read_json', side_effect=PermissionError('denied')):
                entries, problem = mt.read_cache(self.root, {'M1'})
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(entries, {})
        self.assertIn('PermissionError', problem)


class Boundaries(Tree):
    def test_defaults_of_a_layer_and_descriptors_are_not_used(self):
        self.put('.github/.skillsync.yaml', MANIFEST)
        self.milestone(1, packages=RECEIVED)
        marker = self.base / 'executed'
        script = f'argv: [{json.dumps(sys.executable)}, -c, {json.dumps(f"open({str(marker)!r}, chr(119))")}]\n'
        descriptor = 'version: 1\ncapabilities:\n  read:\n    effect: read\n    ' + script
        layer = self.base / 'layer'
        for path, text in ((self.root / '.skillsync' / 'providers' / 'github.yaml', descriptor),
                           (layer / 'workflow' / 'trackers' / 'github.yaml', descriptor),
                           (layer / 'workflow' / 'defaults.yaml', 'version: 1\nmilestones:\n  tracker:\n    done_states: [Done]\n')):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        config = self.base / 'machine-config.yaml'
        config.write_text(json.dumps({'layers': [{'id': 'core', 'path': str(layer)}]}), encoding='utf-8')
        os.environ['SKILLSYNC_CONFIG'] = str(config)
        self.stub.states = {'7': 'open'}
        real, calls = tracker_http.invoke, []

        def invoke(*args, **kwargs):
            calls.append((args, kwargs))
            return real(*args, **kwargs)

        with unittest.mock.patch.object(tracker_http, 'invoke', invoke):
            code, data = self.command('--run')
        self.assertEqual((code, data['doneStates']), (0, None))
        self.assertEqual(calls, [(('github', 'read', {'repo': 'demo-org/demo-repo', 'id': '7'}), {})])
        self.assertFalse(marker.exists())
        self.assertIsNone(self.tracker()[0]['drift'])

    def test_status_and_the_other_commands_never_reach_the_driver(self):
        self.milestone(1)
        with unittest.mock.patch.object(tracker_http, 'invoke', return_value={'state': 'open'}) as driver:
            self.status()
            for action in ('list', 'show', 'graph', 'check'):
                data = milestone_cli.run(action, str(self.root), identity='M1' if action == 'show' else None)
                self.assertEqual(data['status'], 'PASS')
            self.command()
        self.assertEqual(driver.call_count, 0)   # a failure raised by the driver would be caught by the read: the calls are counted
        self.assertFalse((self.root / '.skillsync').exists())

    def test_a_broken_cache_is_not_overwritten_and_nothing_is_read(self):
        self.milestone(1)
        for content in ('{', '[]', '{"schema": 2, "milestones": {}}', '[' * 100000):
            with self.subTest(content=content[:20]):
                self.put('.skillsync/milestone-tracker.json', content)
                self.assertEqual(self.tracker()[1], ['tracker-unverified'])
                self.assertEqual(self.command('--run')[0], 2)
                self.assertEqual(self.cache.read_text(encoding='utf-8'), content)
        self.assertEqual(self.stub.requests, [])

    def test_forged_cache_values_are_checked(self):
        self.milestone(1)
        entry = {'key': GITHUB, 'state': ['x'], 'readAt': 'yesterday', 'drift': 'yes'}
        self.put('.skillsync/milestone-tracker.json', json.dumps({'schema': 1, 'milestones': {'M1': entry, 'M2': 5}}))
        self.assertEqual(self.tracker(), ({'key': GITHUB, 'state': None, 'readAt': None, 'drift': None}, ['tracker-unverified']))

    @unittest.skipIf(os.name == 'nt', 'symlinks need a privilege on Windows')
    def test_a_linked_state_directory_is_refused(self):
        self.milestone(1)
        outside = self.base / 'outside'
        outside.mkdir()
        os.symlink(outside, self.root / '.skillsync', target_is_directory=True)
        self.assertEqual(self.command('--run')[0], 2)
        self.assertEqual((list(outside.iterdir()), self.stub.requests), ([], []))


if __name__ == '__main__':
    unittest.main()
