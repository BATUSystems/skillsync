"""What says which identity mode is active (CORE-NOPASS A3, K7): `identity.mode_notes` (the start of a status page), `identity.doctor_findings`
and `skillsync doctor`. Without the owner identity on the machine neither says anything about it (K6).

Run: `PYTHONPATH=.:tests SKILLSYNC_TEST_DASHBOARD_PORTS=<pool> python3 -m unittest tests.test_skillsync_identity_messages`.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT), str(ROOT / "tests")):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from skillsync_workflow.dashboard import http as srv  # noqa: E402
from skillsync_workflow.dashboard import token as dashboard_token  # noqa: E402
from skillsync_workflow import cli, contrib, i18n, quality  # noqa: E402
from skillsync_workflow.dashboard import identity
from tests.test_skillsync_identity_pairing import PairingCase  # noqa: E402
from tests.test_skillsync_workflow import WorkflowFixture  # noqa: E402

KEYS = ('damaged', 'unsafe', 'network', 'paired', 'proxy', 'singleOrigin', 'unpaired', 'serverNoIpv6', 'serverNetwork', 'serverOff')


def page(port=5140, ipv6=True, bind='127.0.0.1'):
    return {'port': port, 'identityIpv6': ipv6, 'bind': bind}


class StoreCase(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory(prefix='skillsync-identity-messages-')
        self.addCleanup(folder.cleanup)
        self.store = identity.IdentityStore(Path(folder.name) / 'identity')

    def keys(self, **options) -> list:
        return [(level, key.removeprefix('identity.mode.')) for level, key, _params in identity.mode_notes(self.store, **options)]


class ModeNotes(StoreCase):
    def test_nothing_on_a_machine_without_the_identity(self):
        for options in ({}, {'single_origin': True}, {'trust_proxy': True}, {'network': True}):
            with self.subTest(options=options):
                self.assertEqual(self.keys(**options), [])
        self.assertFalse(os.path.lexists(self.store.directory), 'looking creates nothing')

    def test_turned_on_and_not_paired(self):
        self.store.enable()
        self.assertEqual(self.keys(), [('info', 'unpaired')])

    def test_paired_and_the_network_is_information(self):
        self.store.add_pairing()
        self.assertEqual(identity.mode_notes(self.store), [('info', 'identity.mode.paired', {'n': 1})])
        self.assertEqual(self.keys(network=True), [('info', 'paired'), ('info', 'network')])

    def test_single_origin_and_proxy_turn_it_off(self):
        self.store.add_pairing()
        self.assertEqual(self.keys(single_origin=True, network=True), [('info', 'singleOrigin')])
        self.assertEqual(self.keys(trust_proxy=True, network=True), [('info', 'proxy')])

    def test_without_ipv6_no_line_says_it_is_on(self):
        self.store.add_pairing()
        self.assertEqual(self.keys(held=False), [])

    def test_a_damaged_store_is_a_warning(self):
        self.store.add_pairing()
        Path(self.store.path).write_bytes(b'{')
        self.assertEqual(self.keys(), [('warning', 'damaged')])

    @unittest.skipIf(os.name == 'nt', 'POSIX mode bits')
    def test_an_unsafe_store_is_a_warning(self):
        self.store.add_pairing()
        os.chmod(self.store.directory, 0o755)
        self.assertEqual(self.keys(single_origin=True), [('warning', 'unsafe')])

    def test_every_text_exists_in_both_languages(self):
        for lang in ('pl', 'en'):
            for name in KEYS:
                with self.subTest(lang=lang, key=name):
                    text = i18n.t(lang, 'identity.mode.' + name, n=2, port=5140, path='/x')
                    self.assertNotEqual(text, 'identity.mode.' + name)
                    self.assertNotIn('{', text)


class DoctorFindings(StoreCase):
    def found(self, *servers) -> list:
        return [(level, reason) for level, _path, reason in identity.doctor_findings('en', self.store, lambda: list(servers))]

    def text(self, key, **params) -> str:
        return i18n.t('en', 'identity.mode.' + key, **params)

    def test_no_server_is_looked_for_without_the_identity(self):
        def refuse():
            raise AssertionError('a server was looked for')
        self.assertEqual(identity.doctor_findings('en', self.store, refuse), [])

    def test_the_running_pages_say_what_weakens_the_identity(self):
        self.store.add_pairing()
        found = self.found(page(5140, False), page(5150, None), page(5160, True, '0.0.0.0'), page(5170))
        self.assertEqual(found, [('info', self.text('paired', n=1)),
                                 ('warning', self.text('serverNoIpv6', port=5140)),
                                 ('info', self.text('serverOff', port=5150)),
                                 ('info', self.text('serverNetwork', port=5160))])

    def test_a_damaged_store_is_one_warning(self):
        self.store.add_pairing()
        Path(self.store.path).write_bytes(b'{')
        self.assertEqual([level for level, _reason in self.found(page(ipv6=False))], ['warning'])


class DoctorReadsOnly(unittest.TestCase):
    @unittest.skipIf(os.name == 'nt', 'the state file of a dead server is removed by its pid on POSIX only')
    def test_looking_for_pages_keeps_the_state_file_of_a_dead_server(self):
        with tempfile.TemporaryDirectory(prefix='skillsync-identity-state-') as folder:
            state = Path(folder) / 'dead.json'
            state.write_text(json.dumps({'schema': dashboard_token.SCHEMA_TABS, 'port': 5140, 'pid': 1, 'approvals': True}), encoding='utf-8')
            with mock.patch.object(dashboard_token, 'state_dir', return_value=Path(folder)), \
                    mock.patch.object(dashboard_token, '_pid_alive', return_value=False):
                self.assertEqual(identity._running_pages(), [])
                self.assertTrue(state.exists(), 'doctor only reads')
                self.assertEqual(identity._pairable_servers(), [])
                self.assertFalse(state.exists(), 'pairing tidies up as before')


class Doctor(WorkflowFixture):
    """`skillsync doctor` on the isolated machine of the fixture: the identity store lies beside its machine config."""

    def setUp(self):
        super().setUp()
        self.addCleanup(contrib.restore, contrib.snapshot())   # `quality.doctor` is called directly: register as `cli.main` does
        cli.register_providers()

    def identity_findings(self) -> list:
        report = quality.doctor(self.root, self.manifest, self.layerset())
        directory = (self.base / 'identity').as_posix()
        return [(item['level'], item['reason']) for item in report['findings'] if item['path'] == directory]

    def layerset(self):
        from skillsync_workflow.quality import load_layer_project
        return load_layer_project(str(self.root), [])[2]

    def test_nothing_without_the_identity_and_one_line_with_it(self):
        with mock.patch.object(identity, '_running_pages', return_value=[]):
            self.assertEqual(self.identity_findings(), [])
            self.assertFalse((self.base / 'identity').exists())
            identity.IdentityStore(self.base / 'identity').add_pairing()
            found = self.identity_findings()
        self.assertEqual([level for level, _reason in found], ['info'])
        self.assertIn('Safari', found[0][1])


class DoctorPositiveControl(WorkflowFixture):
    """CORE-2130 A2, K4: an empty list of identity lines must mean "nothing to say", not "nobody was asked"."""
    identity_findings = Doctor.identity_findings
    layerset = Doctor.layerset

    def setUp(self):
        super().setUp()
        self.addCleanup(contrib.restore, contrib.snapshot())
        cli.register_providers()

    def test_the_same_helper_sees_a_line_that_is_there(self):
        identity.IdentityStore(self.base / 'identity').enable()
        with mock.patch.object(identity, '_running_pages', return_value=[]):
            found = self.identity_findings()
        language = i18n.effective_language(self.manifest, config_path=self.machine_config)[0]
        self.assertEqual(found, [('info', i18n.t(language, 'identity.mode.unpaired'))])

    def test_without_the_identity_the_report_has_no_missing_provider_either(self):
        report = quality.doctor(self.root, self.manifest, self.layerset())
        self.assertEqual([item for item in report['findings'] if 'gate_provider_missing' in item['reason']], [])


class StartLine(StoreCase):
    def lines(self, wanted=True, held=True, binds=('127.0.0.1',), **flags) -> list:
        app = SimpleNamespace(identity_ipv6=held)
        with mock.patch.object(identity, 'default_store', return_value=self.store), mock.patch.object(srv, 'log') as said:
            srv._log_identity_mode(SimpleNamespace(**flags), app, wanted, list(binds), 'en')
        return [call.args[0] for call in said.call_args_list]

    def test_the_lines_of_a_start(self):
        self.assertEqual(self.lines(wanted=False), [])
        self.store.add_pairing()
        paired = i18n.t('en', 'identity.mode.paired', n=1)
        self.assertEqual(self.lines(), [paired])
        self.assertEqual(self.lines(binds=['0.0.0.0']), [paired, i18n.t('en', 'identity.mode.network')])
        self.assertEqual(self.lines(wanted=False, single_origin=True), [i18n.t('en', 'identity.mode.singleOrigin')])
        self.assertEqual(self.lines(wanted=False, trust_proxy=True), [i18n.t('en', 'identity.mode.proxy')])
        self.assertEqual(self.lines(held=False), [], '[::1] has its own warning')
        Path(self.store.path).write_bytes(b'{')
        self.assertTrue(self.lines(wanted=False)[0].startswith('WARNING: '))


class RealStart(PairingCase):
    def said(self, log: str, key: str, **params) -> bool:
        return any(i18n.t(lang, key, **params) in log for lang in ('pl', 'en'))

    def test_a_page_of_a_paired_machine_says_that_the_identity_is_on(self):
        self.store.add_pairing()
        server, _port, _server_id = self.start()
        self.assertTrue(self.said(server.log(), 'identity.mode.paired', n=1), server.log())

    def test_two_ports_say_it_too(self):
        self.store.add_pairing()
        server = self.serve(mode='two')
        self.assertTrue(self.said(server.log(), 'identity.mode.paired', n=1), server.log())
        with mock.patch.dict(os.environ, self.env, clear=True):
            states = [json.loads(path.read_text(encoding='utf-8')) for path in dashboard_token.state_dir().glob('*.json')]
        binds = {state['role']: state.get('bind') for state in states if state.get('role') in ('read', 'approve')}
        self.assertEqual(sorted(binds), ['approve', 'read'], states)
        self.assertTrue(all(binds.values()), 'doctor reads the listening address of both sockets')

    def test_a_page_of_a_machine_without_the_identity_says_nothing(self):
        self.store.unpair()
        server, _port, _server_id = self.start()
        log = server.log()
        for lang in ('pl', 'en'):
            for key in ('identity.mode.paired', 'identity.mode.unpaired'):
                self.assertNotIn(i18n.t(lang, key, n=1)[:20], log)


if __name__ == '__main__':
    unittest.main()
