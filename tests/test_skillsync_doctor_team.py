"""`skillsync doctor` notes about the team identity (CORE-NOPASS, step B4): `skillsync_workflow/dashboard/team_doctor.py`.

Certificates and keys are made by the real `openssl` (skipped when it is not installed) in directories under the temporary directory; the
registry is a real git repository there. Every note has a control: the same configuration with the fault repaired gives no note. The e-mail of
the committer is assembled at run time. Run: `PYTHONPATH=.:tests python3 -m unittest tests.test_skillsync_doctor_team`.
"""
from __future__ import annotations

import base64
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _entry in (str(ROOT), str(HERE)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from openssl_helpers import needs_openssl  # noqa: E402
from skillsync_workflow import dashboard_listen, i18n  # noqa: E402
from skillsync_workflow.dashboard import registry, team, team_doctor  # noqa: E402
from test_skillsync_identity_registry import print_of  # noqa: E402
from test_skillsync_layers_doctor import DoctorCase  # noqa: E402
from test_skillsync_identity_team import CA_PASSWORD, Passwords, Terminal  # noqa: E402

COMMITTER = ('-c', 'user.name=Test Committer', '-c', 'user.email=committer' + chr(64) + 'doctor.test', '-c', 'commit.gpgsign=false',
             '-c', 'core.hooksPath=' + os.devnull)
HOST = 'board.team.test'
ADDRESS = '10.20.1.5'
MANIFEST_ON = {'dashboard': {'identity': {'team': True}}}


def codes(notes):
    return [code for code, _where, _params in notes]


@needs_openssl
class DoctorTeamCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='skillsync-doctor-team-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        home = self.tmp / 'home'
        home.mkdir()
        patcher = mock.patch.dict(os.environ, {'HOME': str(home), 'USERPROFILE': str(home), 'GIT_CONFIG_GLOBAL': os.devnull,
                                               'GIT_CONFIG_NOSYSTEM': '1'})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.org = self.tmp / 'org'
        self.org.mkdir()
        self.ca_dir = self.tmp / 'ca'
        self.server_dir = self.tmp / 'server'

    # -- fixtures --

    def make_ca(self, days=None):
        options = {'permitted_dns': ['team.test'], 'permitted_ip': ['10.20.0.0/16'], 'permitted_email': ['team.test']}
        if days is not None:
            options['days'] = days
        report = team.ca_init_report('Team Test CA', directory=self.ca_dir, stdin=Terminal(), getpass=Passwords(CA_PASSWORD, CA_PASSWORD), **options)
        self.assertEqual(report['status'], 'PASS', report)

    def make_server(self, days=None):
        options = {'days': days} if days is not None else {}
        report = team.server_cert_report([HOST], [ADDRESS], ca_dir=self.ca_dir, out_dir=self.server_dir, stdin=Terminal(),
                                         getpass=Passwords(CA_PASSWORD), **options)
        self.assertEqual(report['status'], 'PASS', report)

    def ca_fingerprint(self):
        return team.certificate_fingerprint((self.ca_dir / team.CA_CERT).read_bytes())

    def git(self, *arguments):
        process = subprocess.run(['git', *COMMITTER, *arguments], cwd=str(self.org), capture_output=True, text=True, timeout=60)
        self.assertEqual(process.returncode, 0, process.stderr)

    def commit_registry(self, text=None):
        if text is None:
            text = 'schema: 1\nca_fingerprint: %s\nmembers:\n  - name: Ala\n    fingerprint: %s\n    added: 2026-12-22\n' % (
                self.ca_fingerprint(), print_of('ala'))
        if not (self.org / '.git').exists():
            self.git('init', '-q')
        (self.org / 'identity').mkdir(exist_ok=True)
        (self.org / 'identity' / 'team.yaml').write_text(text, encoding='utf-8')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'registry')

    def layer_set(self, count=1):
        return SimpleNamespace(layers=[SimpleNamespace(kind='org', present=True, synthetic=None, is_translation=False, id='acme%d' % index,
                                                        root=self.org, path=self.org) for index in range(count)])

    def machine(self, **overrides):
        tls = {'cert': str(self.server_dir / team.SERVER_CERT), 'key': str(self.server_dir / team.SERVER_KEY), 'ca': str(self.ca_dir / team.CA_CERT),
               'port': 5183, 'bind': '127.0.0.1'}
        tls.update(overrides)
        return {'identity': {'team': True, 'tls': tls}}

    def ready(self):
        """The whole configuration in order: CA, server certificate, an approved registry that names this CA."""
        self.make_ca()
        self.make_server()
        self.commit_registry()

    def check(self, machine=None, manifest=None, layer_set=None):
        return team_doctor.check(MANIFEST_ON if manifest is None else manifest, layer_set or self.layer_set(),
                                 machine=self.machine() if machine is None else machine)


class ConsistencyTest(DoctorTeamCase):
    def test_a_configuration_in_order_has_no_notes(self):
        self.ready()
        self.assertEqual(self.check(), [])

    def test_a_project_and_a_machine_that_do_not_ask_for_the_team_identity_have_no_notes(self):
        self.ready()
        self.assertEqual(team_doctor.check({}, self.layer_set(), machine={}), [])
        self.assertEqual(team_doctor.check({'dashboard': {'identity': {'team': False}}}, self.layer_set(), machine={'identity': {'team': False}}), [])
        self.assertIn('manifestOnly', codes(team_doctor.check(MANIFEST_ON, self.layer_set(), machine={})), 'control: the manifest asks for it')

    def test_the_manifest_on_and_the_machine_off_says_what_to_add_on_the_machine(self):
        self.ready()
        machine = self.machine()
        machine['identity']['team'] = False
        notes = self.check(machine=machine)
        self.assertIn('manifestOnly', codes(notes))
        text = [reason for _level, _path, reason in team_doctor.findings('en', MANIFEST_ON, self.layer_set(), 'machine.yaml', machine=machine)]
        self.assertTrue(any('team: true' in line and 'machine config' in line for line in text), text)

    def test_a_project_without_the_key_gets_no_notes_whatever_the_machine_says(self):
        self.ready()
        self.assertEqual(self.check(manifest={}), [], 'the machine asks for the team identity, the project does not')
        broken = self.machine(port=80)
        self.assertEqual(self.check(manifest={}, machine=broken), [], 'not even a fault of the machine section is the business of this project')
        self.assertEqual(team_doctor.findings('pl', {}, self.layer_set(1), 'machine.yaml', machine=self.machine()), [])
        self.assertEqual(team_doctor.findings('pl', {}, SimpleNamespace(layers=[]), 'machine.yaml', machine=self.machine()), [], 'no registryNoOrg either')
        self.assertIn('registryNoOrg', codes(self.check(layer_set=SimpleNamespace(layers=[]))), 'control: the project asks')
        self.assertIn('machineKeys', codes(self.check(machine=broken)), 'control: the project asks')

    def test_a_port_outside_the_range_of_the_dashboard_is_a_note_of_the_machine_keys(self):
        self.ready()
        for port in (80, 1024, 8443, 5200):
            with self.subTest(port=port):
                notes = [params['reason'] for code, _w, params in self.check(machine=self.machine(port=port)) if code == 'machineKeys']
                self.assertEqual(len(notes), 1, notes)
                self.assertIn('5100 to 5199', notes[0])
        self.assertNotIn('machineKeys', codes(self.check(machine=self.machine(port=5199))), 'control: the end of the range')

    def test_the_note_of_the_manifest_without_the_machine_says_when_it_matters(self):
        lines = team_doctor.findings('en', MANIFEST_ON, self.layer_set(), 'machine.yaml', machine={})
        self.assertTrue(any('to host the team Dashboard' in reason for _l, _p, reason in lines), lines)
        lines = team_doctor.findings('pl', MANIFEST_ON, self.layer_set(), 'machine.yaml', machine={})
        self.assertTrue(any('ma hostować Kokpit' in reason for _l, _p, reason in lines), lines)

    def test_both_on_without_a_tls_section_is_noted_and_with_it_is_not(self):
        self.ready()
        without = {'identity': {'team': True}}
        self.assertIn('tlsMissing', codes(self.check(machine=without)))
        self.assertNotIn('tlsMissing', codes(self.check()))

    def test_a_missing_openssl_is_a_warning_and_the_server_does_not_need_it(self):
        self.ready()
        with mock.patch.object(team, 'openssl_path', return_value=None):
            notes = self.check()
        self.assertIn('noOpenssl', codes(notes))
        self.assertNotIn('credentials', codes(notes), 'without openssl the credentials are not probed')
        self.assertNotIn('noOpenssl', codes(self.check()), 'control: openssl is on PATH')
        for level, _path, _reason in team_doctor.findings('en', MANIFEST_ON, self.layer_set(), 'm.yaml', machine=self.machine()):
            self.assertEqual(level, 'warning')

    def test_an_unknown_key_of_the_machine_section_is_reported_by_name_only(self):
        self.ready()
        machine = self.machine()
        machine['identity']['tls']['mystery'] = 'value-must-not-appear'
        notes = self.check(machine=machine)
        self.assertEqual(codes(notes).count('machineKeys'), 1)
        shown = [reason for _l, _p, reason in team_doctor.findings('en', MANIFEST_ON, self.layer_set(), 'm.yaml', machine=machine)]
        self.assertTrue(any('mystery' in line for line in shown), shown)
        self.assertFalse(any('value-must-not-appear' in line for line in shown))
        self.assertNotIn('machineKeys', codes(self.check()), 'control')


class CredentialsTest(DoctorTeamCase):
    def test_a_key_that_does_not_belong_to_the_certificate_is_noted(self):
        self.ready()
        other = self.tmp / 'other-server'
        team.server_cert_report(['other.team.test'], [], ca_dir=self.ca_dir, out_dir=other, stdin=Terminal(), getpass=Passwords(CA_PASSWORD))
        machine = self.machine(key=str(other / team.SERVER_KEY))
        reasons = [params['reason'] for code, _w, params in self.check(machine=machine) if code == 'credentials']
        self.assertEqual(reasons, [team.server_credentials_ok(self.server_dir / team.SERVER_CERT, other / team.SERVER_KEY)[1]])   # the text of the function
        self.assertIn('does not belong', reasons[0])
        shown = '\n'.join(reason for _l, _p, reason in team_doctor.findings('en', MANIFEST_ON, self.layer_set(), 'm.yaml', machine=machine))
        for path in (self.server_dir / team.SERVER_KEY, other / team.SERVER_KEY):
            body = [line for line in path.read_text(encoding='ascii').splitlines() if line and not line.startswith('-----')]
            self.assertTrue(body)
            self.assertFalse([line for line in body if line in shown], 'the content of a key is never printed')
        self.assertNotIn(CA_PASSWORD, shown)
        self.assertNotIn('credentials', codes(self.check()), 'control')


class CaFileTest(DoctorTeamCase):
    def test_a_file_with_two_certificates_is_not_a_single_ca(self):
        self.ready()
        bundle = self.tmp / 'bundle.pem'
        data = (self.ca_dir / team.CA_CERT).read_bytes()
        bundle.write_bytes(data + data)
        self.assertIn('caCount', codes(self.check(machine=self.machine(ca=str(bundle)))))
        self.assertNotIn('caCount', codes(self.check()), 'control: one certificate')

    def test_a_ca_file_that_is_missing_is_noted_with_its_reason(self):
        self.ready()
        notes = self.check(machine=self.machine(ca=str(self.tmp / 'gone.pem')))
        self.assertIn('caFile', codes(notes))
        self.assertNotIn('caFile', codes(self.check()), 'control')

    def test_a_ca_that_is_not_the_one_of_the_registry_is_noted(self):
        self.ready()
        other = self.tmp / 'other-ca'
        team.ca_init_report('Another CA', directory=other, stdin=Terminal(), getpass=Passwords(CA_PASSWORD, CA_PASSWORD), permitted_dns=['team.test'])
        notes = self.check(machine=self.machine(ca=str(other / team.CA_CERT)))
        self.assertIn('caMismatch', codes(notes))
        self.assertNotIn('caMismatch', codes(self.check()), 'control: the CA the registry names')

    def test_a_registry_without_ca_fingerprint_does_not_complain_about_the_ca(self):
        self.make_ca()
        self.make_server()
        self.commit_registry('schema: 1\nmembers: []\n')
        self.assertEqual(self.check(), [])


class RegistryStateTest(DoctorTeamCase):
    def test_a_registry_edited_after_the_commit_is_dirty_with_a_hint(self):
        self.ready()
        (self.org / 'identity' / 'team.yaml').write_text('schema: 1\nmembers: []\n', encoding='utf-8')
        self.assertIn('registryDirty', codes(self.check()))
        lines = team_doctor.findings('en', MANIFEST_ON, self.layer_set(), 'm.yaml', machine=self.machine())
        self.assertTrue(any('commit' in reason for _l, _p, reason in lines), lines)
        self.commit_registry('schema: 1\nca_fingerprint: %s\nmembers: []\n' % self.ca_fingerprint())
        self.assertNotIn('registryDirty', codes(self.check()), 'control: committed')

    def test_a_layer_without_the_registry_file_is_missing(self):
        self.make_ca()
        self.make_server()
        self.git('init', '-q')
        (self.org / 'README.md').write_text('x\n', encoding='utf-8')
        self.git('add', '-A')
        self.git('commit', '-q', '-m', 'readme')
        self.assertIn('registryMissing', codes(self.check()))
        self.commit_registry()
        self.assertNotIn('registryMissing', codes(self.check()), 'control')

    def test_a_committed_file_that_is_refused_is_invalid(self):
        self.make_ca()
        self.make_server()
        self.commit_registry('schema: 1\nmembers: [this is not a member]\n')
        self.assertIn('registryInvalid', codes(self.check()))
        self.commit_registry()
        self.assertNotIn('registryInvalid', codes(self.check()), 'control')

    def test_a_layer_that_is_not_a_git_checkout_is_noted(self):
        self.make_ca()
        self.make_server()
        (self.org / 'identity').mkdir()
        (self.org / 'identity' / 'team.yaml').write_text('schema: 1\nmembers: []\n', encoding='utf-8')
        self.assertIn('registryNoGit', codes(self.check()))

    def test_no_organisation_layer_and_two_of_them_are_told_apart(self):
        self.ready()
        self.assertIn('registryNoOrg', codes(self.check(layer_set=SimpleNamespace(layers=[]))))
        self.assertIn('registryAmbiguous', codes(self.check(layer_set=self.layer_set(2))))
        self.assertEqual(self.check(layer_set=self.layer_set(1)), [], 'control: exactly one')


class ExpiryTest(DoctorTeamCase):
    def test_a_server_certificate_that_expires_within_30_days_is_a_warning_with_the_days(self):
        self.make_ca()
        self.make_server(days=10)
        self.commit_registry()
        notes = self.check()
        found = [params for code, _w, params in notes if code == 'serverExpires']
        self.assertEqual(len(found), 1, notes)
        self.assertTrue(9 <= found[0]['days'] <= 11, found)
        self.assertNotIn('caExpires', codes(notes))

    def test_a_server_certificate_valid_for_a_year_has_no_expiry_note(self):
        self.ready()
        self.assertFalse([code for code in codes(self.check()) if code.endswith('xpires') or code.endswith('xpired')])

    def test_a_ca_that_expires_within_30_days_is_a_warning(self):
        self.make_ca(days=10)
        self.make_server()
        self.commit_registry()
        self.assertEqual([code for code in codes(self.check()) if 'xpire' in code], ['caExpires'])

    def test_an_expired_server_certificate_is_told_once(self):
        self.ready()
        later = team.certificate_validity((self.server_dir / team.SERVER_CERT).read_bytes())[1] + 3600
        notes = team_doctor.check(MANIFEST_ON, self.layer_set(), machine=self.machine(), now=later)
        self.assertEqual([code for code in codes(notes) if code in ('serverExpired', 'credentials')], ['serverExpired'])

    def test_a_certificate_in_the_past_is_expired_by_the_clock_given(self):
        self.ready()
        later = team.certificate_validity((self.server_dir / team.SERVER_CERT).read_bytes())[1] + 3600
        notes = team_doctor.check(MANIFEST_ON, self.layer_set(), machine=self.machine(), now=later)
        self.assertIn('serverExpired', codes(notes))
        self.assertNotIn('serverExpired', codes(self.check()), 'control: now')


class CertificateValidityTest(DoctorTeamCase):
    def test_the_dates_read_in_python_agree_with_openssl(self):
        self.make_ca(days=40)
        self.make_server(days=12)
        for path in (self.ca_dir / team.CA_CERT, self.server_dir / team.SERVER_CERT):
            before, after = team.certificate_validity(path.read_bytes())
            self.assertEqual(after, team._cert_date(path, 'notAfter'), path.name)
            self.assertEqual(before, team._cert_date(path, 'notBefore'), path.name)
        before, after = team.certificate_validity((self.server_dir / team.SERVER_CERT).read_bytes())   # the first block of the leaf + CA file
        self.assertAlmostEqual((after - before) / 86400, 12, delta=1.01)

    def test_a_damaged_certificate_is_a_team_error_and_not_a_crash(self):
        self.make_ca()
        pem = (self.ca_dir / team.CA_CERT).read_bytes()
        self.assertIsInstance(team.certificate_validity(pem), tuple)   # control
        lines = pem.splitlines()
        damaged = b'\n'.join([lines[0], lines[1], lines[-1]]) + b'\n'   # the first 48 bytes of the DER only: the lengths reach beyond the data
        with self.assertRaises(team.TeamError):
            team.certificate_validity(damaged)
        with self.assertRaises(team.TeamError):
            team.certificate_validity(b'not a certificate')

    def test_no_ssl_module_and_no_openssl_are_needed_for_the_dates(self):
        self.make_ca()
        pem = (self.ca_dir / team.CA_CERT).read_bytes()
        with mock.patch.object(team, 'openssl_path', return_value=None), mock.patch.object(subprocess, 'run', side_effect=AssertionError('no process')):
            self.assertEqual(len(team.certificate_validity(pem)), 2)


def _der(tag, body):
    size = len(body)
    head = bytes([size]) if size < 128 else (b'\x81' + bytes([size]) if size < 256 else b'\x82' + size.to_bytes(2, 'big'))
    return bytes([tag]) + head + body


def _pem_of_validity(not_before, not_after):
    """A certificate shaped as far as the reader of the dates looks (version, serial, algorithm, issuer, validity); never used by openssl."""
    def stamp(value):
        return _der(0x17 if len(value) == 13 else 0x18, value.encode('ascii'))
    tbs = _der(0xA0, _der(0x02, b'\x02')) + _der(0x02, b'\x01') + _der(0x30, b'') + _der(0x30, b'') + _der(0x30, stamp(not_before) + stamp(not_after))
    body = base64.b64encode(_der(0x30, _der(0x30, tbs))).decode('ascii')
    return ('-----BEGIN CERTIFICATE-----\n' + body + '\n-----END CERTIFICATE-----\n').encode('ascii')


class DatesOfTheReaderTest(unittest.TestCase):
    """The reader of the validity dates on certificates built by hand: dates that openssl would only give with a clock far in the future."""

    @staticmethod
    def stamp(text):
        return datetime.strptime(text, '%Y%m%d%H%M%S').replace(tzinfo=timezone.utc).timestamp()

    def test_generalized_time_from_2050_is_read(self):
        before, after = team.certificate_validity(_pem_of_validity('20261201000000Z', '20520301120000Z'))
        self.assertEqual(before, self.stamp('20261201000000'))   # a UTCTime would have no room for 2052: this is the other form
        self.assertEqual(after, self.stamp('20520301120000'))

    def test_the_two_digit_year_turns_at_50_in_utc(self):
        self.assertEqual(team._der_time(0x17, b'491231235959Z'), self.stamp('20491231235959'))
        self.assertEqual(team._der_time(0x17, b'500101000000Z'), self.stamp('19500101000000'))
        self.assertEqual(team._der_time(0x17, b'000101000000Z'), self.stamp('20000101000000'))
        for bad in (b'4912312359Z', b'491231235959+0100', b'4912312359590'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                team._der_time(0x17, bad)
        with self.assertRaises(ValueError):
            team._der_time(0x18, b'2050123123595Z')

    def test_a_certificate_that_is_not_valid_yet_has_its_start_in_the_future(self):
        before, after = team.certificate_validity(_pem_of_validity('20990101000000Z', '21000101000000Z'))
        now = datetime.now(timezone.utc).timestamp()
        self.assertGreater(before, now)
        self.assertGreater(after, before)
        self.assertEqual(team.certificate_validity(_pem_of_validity('250101000000Z', '260101000000Z'))[1], self.stamp('20260101000000'), 'control: UTCTime')

    def test_a_hostile_pem_is_refused_fast(self):
        for name, data in (('spaces', b'-----BEGIN CERTIFICATE-----' + b' ' * 65536),
                           ('body', b'-----BEGIN CERTIFICATE-----\n' + b'QUJD' * 16000),
                           ('markers', b'-----BEGIN CERTIFICATE-----' * 2500),
                           ('end first', b'-----END CERTIFICATE-----\n-----BEGIN CERTIFICATE-----\nQUJD\n')):
            with self.subTest(name=name):
                started = time.monotonic()
                with self.assertRaises(team.TeamError) as caught:
                    team.certificate_fingerprint(data)
                self.assertEqual(caught.exception.code, 'bad-file')
                self.assertLess(time.monotonic() - started, 1.0)
        self.assertEqual(len(team.certificate_fingerprint(_pem_of_validity('250101000000Z', '260101000000Z'))), 64, 'control')


class TextsTest(unittest.TestCase):
    CODES = ('noOpenssl', 'manifestOnly', 'tlsMissing', 'machineKeys', 'machineUnreadable', 'credentials', 'caFile', 'caCount',
             'caExpired', 'caExpires', 'serverExpired', 'serverExpires', 'caMismatch', 'registryNoOrg', 'registryAmbiguous', 'registryLayers',
             'registryDirty', 'registryMissing', 'registryInvalid', 'registryNoGit')

    def test_every_code_has_a_polish_and_an_english_text_with_its_placeholders_filled(self):
        params = {'reason': 'R', 'days': 7, 'path': 'identity/team.yaml', 'layer': 'acme'}
        for code in self.CODES:
            for lang in ('pl', 'en'):
                with self.subTest(code=code, lang=lang):
                    key = 'identity.doctor.' + code
                    self.assertIn(key, i18n.catalog(lang))
                    text = i18n.t(lang, key, **params)
                    self.assertNotEqual(text, key)
                    self.assertNotRegex(text, r'\{[a-z]+\}')
                    self.assertNotIn('<', text)
                    self.assertNotIn('>', text)
        self.assertEqual({key for key in i18n.catalog('pl') if key.startswith('identity.doctor.')},
                         {key for key in i18n.catalog('en') if key.startswith('identity.doctor.')})


class UnreadableMachineConfigTest(unittest.TestCase):
    def test_a_machine_config_that_cannot_be_read_is_a_note_not_an_exception(self):
        with mock.patch.object(dashboard_listen, 'machine_section', side_effect=ValueError('machine config x: not valid YAML')):
            notes = team_doctor.check(MANIFEST_ON, SimpleNamespace(layers=[]))
        self.assertEqual(codes(notes), ['machineUnreadable'])

    def test_team_requested_is_cheap_and_total(self):
        self.assertFalse(dashboard_listen.team_requested(None))
        self.assertFalse(dashboard_listen.team_requested({'dashboard': 'x'}))
        self.assertFalse(dashboard_listen.team_requested({'dashboard': {'identity': 5}}))
        self.assertTrue(dashboard_listen.team_requested(MANIFEST_ON))


class DoctorCommandTest(DoctorCase):
    """The wiring: `skillsync doctor` of a project prints the notes where the project asks for the team identity, and nothing where it does not."""

    def test_the_command_reports_the_manifest_asking_for_what_the_machine_does_not_have(self):
        self.layers(org=False)
        asking = self.new_project('asking', skills=['beta'], dashboard={'identity': {'team': True}})
        quiet = self.new_project('quiet', skills=['beta'])
        report = self.doctor(asking)
        found = [item for item in report['findings'] if 'dashboard.identity.team' in item['reason'] and item['path'].endswith('skillsync-config.yaml')]   # the language of the message does not matter
        self.assertEqual([item['level'] for item in found], ['warning'], report['findings'])
        self.assertEqual(self.found(self.doctor(quiet), 'dashboard.identity.team'), [], 'control: a project that does not ask')


if __name__ == '__main__':
    unittest.main()
