"""Server certificate of the team CA (CORE-NOPASS, step B3a): `skillsync identity server-cert` and `server_credentials_ok`
(`skillsync_workflow/dashboard/team.py`).

The tests run the real `openssl` (skipped when it is not installed) in directories created under the temporary directory; keys and
certificates exist only there. A terminal and the password prompt are test seams (`stdin`, `getpass`). Every refusal has a control: the
same call with the condition met passes. Run: `PYTHONPATH=.:tests python3 -m unittest tests.test_skillsync_identity_server_cert`.
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import re
import shutil
import stat
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _entry in (str(ROOT), str(HERE)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from tmp_paths import child  # noqa: E402
from openssl_helpers import SECRET_VARIABLE, make_csr, make_key, needs_openssl, openssl, supports_validity_dates, text_of  # noqa: E402
from skillsync_workflow.dashboard import team  # noqa: E402
from test_skillsync_identity_team import CA_PASSWORD, POSIX, Passwords, Spy, Terminal, der_digest  # noqa: E402

needs_validity_dates = unittest.skipUnless(
    supports_validity_dates(), 'this openssl has no x509 -not_before/-not_after (LibreSSL, or OpenSSL older than 3.4): '
                               'an already expired certificate cannot be issued here')
HOST = 'board.team.test'
ADDRESS = '10.20.1.5'


@needs_openssl
class ServerCertCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='skillsync-server-test-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ca_dir = self.tmp / 'ca'
        self.out = self.tmp / 'out' / 'server'

    def make_ca(self, **overrides):
        options = {'permitted_dns': ['team.test'], 'permitted_ip': ['10.20.0.0/16'], 'permitted_email': ['team.test']}
        options.update(overrides)
        report = team.ca_init_report('Team Test CA', directory=self.ca_dir, stdin=Terminal(), getpass=Passwords(CA_PASSWORD, CA_PASSWORD), **options)
        self.assertEqual(report['status'], 'PASS', report)

    def issue(self, hosts=(HOST,), ips=(ADDRESS,), password=CA_PASSWORD, tty=True, **options):
        options.setdefault('out_dir', self.out)
        return team.server_cert_report(hosts, ips, ca_dir=self.ca_dir, stdin=Terminal(tty), getpass=Passwords(password), **options)

    def ready(self, **options):
        self.make_ca()
        report = self.issue(**options)
        self.assertEqual(report['status'], 'PASS', report)
        return report

    def verify(self, cert, purpose='sslserver'):
        return openssl('verify', '-CAfile', self.ca_dir / team.CA_CERT, '-purpose', purpose, cert, check=False)

    def issue_directly(self, name, extensions, key_mode=0o600, extra=(), days=30):
        """A leaf issued straight with the CA key (the command would never make these): returns (certificate, key)."""
        key, csr, cert, ext = (child(self.tmp, name + suffix) for suffix in ('.key', '.csr', '.pem', '.ext'))
        make_key(key)
        os.chmod(key, key_mode)
        make_csr(key, csr, name)
        ext.write_text(extensions, encoding='ascii')
        openssl('x509', '-req', '-in', csr, '-CA', self.ca_dir / team.CA_CERT, '-CAkey', self.ca_dir / team.CA_KEY,
                '-passin', 'env:' + SECRET_VARIABLE, '-set_serial', '0x4321', '-extfile', ext, '-out', cert,
                *(['-days', str(days)] if days is not None else []), *extra, secret=CA_PASSWORD)
        return cert, key


SERVER_EXT = 'basicConstraints = CA:FALSE\nkeyUsage = critical, digitalSignature\nextendedKeyUsage = serverAuth\nsubjectAltName = DNS:%s\n' % HOST


class IssueTests(ServerCertCase):
    def test_the_certificate_verifies_under_the_ca_for_a_server(self):
        report = self.ready()
        cert = Path(report['certificate'])
        self.assertEqual(cert, self.out / team.SERVER_CERT)
        self.assertEqual(self.verify(cert).returncode, 0)
        self.assertNotEqual(self.verify(cert, 'sslclient').returncode, 0)   # the purpose check can fail: a server cert is not a client cert

    def test_the_extensions_are_those_of_a_server_leaf(self):
        cert = self.ready()['certificate']
        text = text_of(cert)
        self.assertIn('CA:FALSE', text)
        self.assertNotIn('CA:TRUE', text)
        self.assertIn('TLS Web Server Authentication', text)
        self.assertNotIn('TLS Web Client Authentication', text)
        self.assertRegex(text, r'Key Usage: critical\s+Digital Signature\s*\n')
        self.assertIn('DNS:' + HOST, text)
        self.assertIn('IP Address:' + ADDRESS, text)
        self.assertNotIn('nameConstraints', text)

    def test_the_file_holds_the_leaf_then_the_ca(self):
        cert = self.ready()['certificate']
        data = Path(cert).read_text()
        self.assertEqual(data.count('BEGIN CERTIFICATE'), 2)
        first, second = [block + '-----END CERTIFICATE-----\n' for block in data.split('-----END CERTIFICATE-----\n')[:2]]
        self.assertIn('DNS:' + HOST, openssl('x509', '-noout', '-text', data=first.encode()).stdout.decode())
        self.assertEqual(second.strip(), (self.ca_dir / team.CA_CERT).read_text().strip())

    def test_the_key_is_not_encrypted_and_private(self):
        report = self.ready()
        key = Path(report['key'])
        self.assertNotIn(b'ENCRYPTED', key.read_bytes())
        self.assertEqual(openssl('pkey', '-in', key, '-noout', check=False).returncode, 0)   # opens without any password
        if POSIX:
            self.assertEqual(stat.S_IMODE(os.stat(key).st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(os.stat(self.out).st_mode), 0o700)

    def test_the_key_belongs_to_the_certificate(self):
        report = self.ready()
        mine = openssl('pkey', '-in', report['key'], '-pubout').stdout
        theirs = openssl('x509', '-in', report['certificate'], '-noout', '-pubkey').stdout
        self.assertEqual(mine, theirs)

    def test_the_report_names_the_files_the_fingerprint_the_names_and_the_dates(self):
        report = self.ready(days=90)
        self.assertEqual(report['fingerprint'], der_digest(report['certificate']))
        self.assertEqual(len(report['fingerprint']), 64)
        self.assertEqual(report['san'], ['DNS:' + HOST, 'IP:' + ADDRESS])
        self.assertEqual(report['days'], 90)
        self.assertRegex(report['notBefore'], r'^\d{4}-\d\d-\d\dT')
        self.assertLess(report['notBefore'], report['notAfter'])
        lines = '\n'.join(team.render(report, 'en'))
        for needed in (report['certificate'], report['key'], report['fingerprint'], 'DNS:' + HOST, report['notAfter']):
            self.assertIn(needed, lines)

    def test_the_serial_is_random_and_no_srl_file_appears(self):
        first = self.ready()
        second = self.issue(out_dir=self.tmp / 'second')
        serial = lambda cert: openssl('x509', '-in', cert, '-noout', '-serial').stdout.decode().strip()
        self.assertNotEqual(serial(first['certificate']), serial(second['certificate']))
        self.assertEqual([p for p in self.tmp.rglob('*.srl')], [])

    def test_the_validity_is_applied(self):
        cert = self.ready(days=30)['certificate']
        self.assertEqual(openssl('x509', '-in', cert, '-noout', '-checkend', str(29 * 86400), check=False).returncode, 0)
        self.assertNotEqual(openssl('x509', '-in', cert, '-noout', '-checkend', str(31 * 86400), check=False).returncode, 0)

    def test_a_wildcard_and_several_names_are_accepted_inside_the_constraints(self):
        report = self.ready(hosts=('*.team.test', 'a.team.test', 'A.Team.Test'), ips=('10.20.0.9',))
        self.assertEqual(report['san'], ['DNS:*.team.test', 'DNS:a.team.test', 'IP:10.20.0.9'])   # lower-cased, no duplicate
        self.assertEqual(self.verify(report['certificate']).returncode, 0)

    def test_only_an_address_is_enough(self):
        report = self.ready(hosts=(), ips=(ADDRESS,))
        self.assertEqual(report['san'], ['IP:' + ADDRESS])
        # the common name is no address: OpenSSL 3.x reads a common name that looks like a DNS name (an IPv4 address does) against the DNS constraints of the CA,
        # and this CA permits `team.test` only (the runner refused the certificate with `outside-constraints`; OpenSSL 4 does not read the common name at all)
        subject = openssl('x509', '-in', report['certificate'], '-noout', '-subject', '-nameopt', 'RFC2253').stdout
        self.assertNotIn(ADDRESS, subject.decode() if isinstance(subject, bytes) else subject)

    def subject_of(self, report):
        out = openssl('x509', '-in', report['certificate'], '-noout', '-subject', '-nameopt', 'RFC2253').stdout
        return (out.decode() if isinstance(out, bytes) else out).strip()

    def test_the_common_name_is_the_first_dns_name(self):
        self.assertIn('CN=a.team.test', self.subject_of(self.ready(hosts=('a.team.test',), ips=())))

    def test_the_common_name_is_a_fixed_label_for_an_address_and_for_a_name_too_long(self):
        self.assertIn('CN=skillsync-server', self.subject_of(self.ready(hosts=(), ips=(ADDRESS,))))

    def test_a_dns_name_over_the_common_name_limit_gets_the_fixed_label(self):
        self.assertIn('CN=skillsync-server', self.subject_of(self.ready(hosts=('a' * 60 + '.team.test',), ips=())))

    def test_localhost_and_loopback_are_accepted_when_the_ca_permits_them(self):
        self.make_ca(permitted_dns=['localhost'], permitted_ip=['127.0.0.0/8'])
        report = self.issue(hosts=('localhost',), ips=('127.0.0.1',))
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual(self.verify(report['certificate']).returncode, 0)

    def test_localhost_is_refused_when_the_ca_does_not_permit_it(self):
        self.make_ca()
        report = self.issue(hosts=('localhost',), ips=())
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'outside-constraints'))


class ConstraintTests(ServerCertCase):
    def assert_nothing_written(self):
        self.assertFalse((self.tmp / 'out').exists())
        self.assertEqual(list(self.tmp.rglob('server.*')), [])

    def test_a_dns_name_outside_the_constraints_is_refused_and_nothing_is_written(self):
        self.make_ca()
        report = self.issue(hosts=('evil.example',), ips=())
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'outside-constraints'))
        self.assert_nothing_written()
        self.assertEqual(self.issue(hosts=('ok.team.test',), ips=())['status'], 'PASS')   # control: the same call inside the scope passes

    def test_an_address_outside_the_constraints_is_refused_and_nothing_is_written(self):
        self.make_ca()
        report = self.issue(hosts=(), ips=('192.168.1.5',))
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'outside-constraints'))
        self.assert_nothing_written()
        self.assertEqual(self.issue(hosts=(), ips=('10.20.200.1',))['status'], 'PASS')   # control

    def test_one_bad_name_among_good_ones_refuses_the_whole_certificate(self):
        self.make_ca()
        report = self.issue(hosts=(HOST, 'evil.example'), ips=(ADDRESS,))
        self.assertEqual(report['code'], 'outside-constraints')
        self.assert_nothing_written()


class RefusalTests(ServerCertCase):
    def test_no_terminal_is_blocked(self):
        self.make_ca()
        report = self.issue(tty=False)
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'no-terminal'))
        self.assertFalse((self.tmp / 'out').exists())
        self.assertEqual(self.issue()['status'], 'PASS')   # control

    def test_no_openssl_is_blocked(self):
        self.make_ca()
        with mock.patch.object(team, 'openssl_path', return_value=None):
            report = self.issue()
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'no-openssl'))
        self.assertFalse((self.tmp / 'out').exists())

    def test_a_bad_host_is_blocked_before_the_password_is_asked(self):
        self.make_ca()
        for bad in ('bad host', 'a_b.team.test', 'team.*.test', '*team.test', '*.', '-x.team.test', 'x..team.test', '10.20.1.5', 'a/b', ''):
            asker = Passwords(CA_PASSWORD)
            report = team.server_cert_report((bad,), (), ca_dir=self.ca_dir, out_dir=self.out, stdin=Terminal(), getpass=asker)
            self.assertEqual((report['status'], report['code']), ('BLOCKED', 'bad-host'), bad)
            self.assertEqual(asker.prompts, [], bad)
        self.assertEqual(self.issue()['status'], 'PASS')   # control

    def test_a_bad_address_is_blocked(self):
        self.make_ca()
        for bad in ('10.20.1', 'x', '0.0.0.0', '224.0.0.1', '10.20.1.5/24'):
            report = self.issue(hosts=(), ips=(bad,))
            self.assertEqual((report['status'], report['code']), ('BLOCKED', 'bad-ip'), bad)

    def test_no_name_is_blocked(self):
        self.make_ca()
        self.assertEqual(self.issue(hosts=(), ips=())['code'], 'no-names')

    def test_days_are_limited(self):
        self.make_ca()
        for bad in (0, -1, team.CERT_MAX_DAYS + 1):
            self.assertEqual(self.issue(days=bad)['code'], 'bad-days')
        self.assertEqual(self.issue(days=team.CERT_MAX_DAYS)['status'], 'PASS')   # control: the maximum is accepted

    def test_a_missing_ca_is_blocked(self):
        report = self.issue()
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'missing-ca'))

    def test_a_wrong_password_is_blocked_and_nothing_is_written(self):
        self.make_ca()
        report = self.issue(password='x' * 14)
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'wrong-password'))
        self.assertFalse((self.tmp / 'out').exists())

    def test_existing_files_are_never_overwritten(self):
        report = self.ready()
        before = {name: Path(report[name]).read_bytes() for name in ('certificate', 'key')}
        again = self.issue()
        self.assertEqual((again['status'], again['code']), ('BLOCKED', 'exists'))
        self.assertEqual(before, {name: Path(report[name]).read_bytes() for name in ('certificate', 'key')})
        os.unlink(report['certificate'])
        self.assertEqual(self.issue()['code'], 'exists')   # the key alone also blocks
        os.unlink(report['key'])
        self.assertEqual(self.issue()['status'], 'PASS')   # control

    @unittest.skipUnless(POSIX, 'POSIX modes')
    def test_an_open_output_directory_is_refused(self):
        self.make_ca()
        self.out.mkdir(parents=True)
        os.chmod(self.out, 0o755)
        self.assertEqual(self.issue()['code'], 'unsafe-directory')
        os.chmod(self.out, 0o700)
        self.assertEqual(self.issue()['status'], 'PASS')


class PasswordTests(ServerCertCase):
    def test_the_password_is_in_the_environment_of_the_child_and_never_in_an_argument(self):
        self.make_ca()
        spy = Spy()
        with mock.patch.object(team.subprocess, 'run', spy):
            report = self.issue()
        self.assertEqual(report['status'], 'PASS')
        self.assertTrue(spy.calls)
        for args, kwargs in spy.calls:
            self.assertNotIn(CA_PASSWORD, ' '.join(map(str, args[0])))
            self.assertNotIn(CA_PASSWORD, str(kwargs.get('input', b'')))
        carried = [kwargs for _args, kwargs in spy.calls if kwargs['env'].get(team.SECRET_VARIABLE) == CA_PASSWORD]
        self.assertTrue(carried)
        self.assertNotIn(CA_PASSWORD, json.dumps(report))
        self.assertNotIn(CA_PASSWORD, '\n'.join(team.render(report, 'en')))

    def test_a_refusal_does_not_leak_the_password_or_the_key(self):
        self.make_ca()
        report = self.issue(hosts=('evil.example',), ips=())
        self.assertNotIn(CA_PASSWORD, json.dumps(report))
        self.assertNotIn('PRIVATE KEY', json.dumps(report))


class CliTests(ServerCertCase):
    def test_the_leaf_is_wired_and_prints_a_json_report(self):
        self.make_ca()
        args = Namespace(host=[HOST], ip=[ADDRESS], days=365, ca_dir=str(self.ca_dir), out_dir=str(self.out), json=True)
        out = io.StringIO()
        with contextlib.redirect_stdout(out), mock.patch.object(team.sys, 'stdin', Terminal()), \
                mock.patch.object(team.identity, '_is_console', return_value=True), \
                mock.patch.object(team.getpass_module, 'getpass', Passwords(CA_PASSWORD)):
            code = team.cmd_server_cert(args)
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out.getvalue())['action'], 'server-cert')
        self.assertTrue((self.out / team.SERVER_KEY).is_file())

    def test_the_parser_knows_the_leaf(self):
        from skillsync_workflow import cli, cli_help
        self.assertEqual(cli_help.EXIT_CLASS[('identity', 'server-cert')], 'standard')
        self.assertTrue(callable(cli.cmd_identity_server_cert))


class CredentialsTests(ServerCertCase):
    def test_a_fresh_pair_is_accepted(self):
        report = self.ready()
        self.assertEqual(team.server_credentials_ok(report['certificate'], report['key']), (True, 'ok'))

    def test_a_key_that_does_not_belong_is_refused(self):
        report = self.ready()
        other = self.issue(out_dir=self.tmp / 'other')
        ok, why = team.server_credentials_ok(report['certificate'], other['key'])
        self.assertFalse(ok)
        self.assertIn('does not belong', why)
        self.assertTrue(team.server_credentials_ok(other['certificate'], other['key'])[0])   # control

    def test_a_client_certificate_is_refused(self):
        self.make_ca()
        cert, key = self.issue_directly('client', 'basicConstraints = CA:FALSE\nkeyUsage = critical, digitalSignature\nextendedKeyUsage = clientAuth\n')
        ok, why = team.server_credentials_ok(cert, key)
        self.assertFalse(ok)
        self.assertIn('serverAuth', why)
        cert, key = self.issue_directly('server', SERVER_EXT)
        self.assertEqual(team.server_credentials_ok(cert, key), (True, 'ok'))   # control: the same pair with serverAuth

    def test_a_certificate_without_extended_key_usage_is_refused(self):
        self.make_ca()
        cert, key = self.issue_directly('plain', 'basicConstraints = CA:FALSE\nkeyUsage = critical, digitalSignature\n')
        self.assertFalse(team.server_credentials_ok(cert, key)[0])

    def test_the_ca_certificate_is_refused(self):
        self.make_ca()
        key = self.tmp / 'any.key'
        make_key(key)
        os.chmod(key, 0o600)
        self.assertFalse(team.server_credentials_ok(self.ca_dir / team.CA_CERT, key)[0])

    @needs_validity_dates
    def test_an_expired_certificate_is_refused(self):
        self.make_ca()
        cert, key = self.issue_directly('old', SERVER_EXT, days=None, extra=['-not_before', '20250101000000Z', '-not_after', '20250102000000Z'])
        ok, why = team.server_credentials_ok(cert, key)
        self.assertFalse(ok)
        self.assertIn('expired', why)
        fresh, fresh_key = self.issue_directly('fresh', SERVER_EXT)
        self.assertTrue(team.server_credentials_ok(fresh, fresh_key)[0])   # control

    @needs_validity_dates
    def test_a_certificate_not_yet_valid_is_refused(self):
        self.make_ca()
        cert, key = self.issue_directly('future', SERVER_EXT, days=None, extra=['-not_before', '20990101000000Z', '-not_after', '20990201000000Z'])
        ok, why = team.server_credentials_ok(cert, key)
        self.assertFalse(ok)
        self.assertIn('not valid yet', why)

    @unittest.skipUnless(POSIX, 'POSIX modes')
    def test_a_key_with_wide_permissions_is_refused(self):
        report = self.ready()
        for mode in (0o640, 0o644, 0o604):
            os.chmod(report['key'], mode)
            ok, why = team.server_credentials_ok(report['certificate'], report['key'])
            self.assertFalse(ok, oct(mode))
            self.assertIn('mode 600', why)
        os.chmod(report['key'], 0o600)
        self.assertTrue(team.server_credentials_ok(report['certificate'], report['key'])[0])   # control

    @unittest.skipUnless(POSIX, 'symlinks and hard links')
    def test_a_symlinked_or_shared_key_is_refused(self):
        report = self.ready()
        link = self.tmp / 'link.key'
        os.symlink(report['key'], link)
        self.assertFalse(team.server_credentials_ok(report['certificate'], link)[0])
        os.unlink(link)
        os.link(report['key'], link)
        self.assertFalse(team.server_credentials_ok(report['certificate'], report['key'])[0])

    def test_an_encrypted_key_is_refused_without_a_prompt(self):
        report = self.ready()
        encrypted = self.tmp / 'enc.key'
        encrypted.write_bytes(openssl('pkcs8', '-topk8', '-v2', 'aes-256-cbc', '-passout', 'env:' + SECRET_VARIABLE, secret=CA_PASSWORD,
                                      data=Path(report['key']).read_bytes()).stdout)
        os.chmod(encrypted, 0o600)
        ok, why = team.server_credentials_ok(report['certificate'], encrypted)
        self.assertFalse(ok)
        self.assertIn('encrypted', why)

    def test_missing_files_and_no_openssl_are_refused(self):
        report = self.ready()
        self.assertFalse(team.server_credentials_ok(self.tmp / 'nope.pem', report['key'])[0])
        self.assertFalse(team.server_credentials_ok(report['certificate'], self.tmp / 'nope.key')[0])
        with mock.patch.object(team, 'openssl_path', return_value=None):
            self.assertFalse(team.server_credentials_ok(report['certificate'], report['key'])[0])

    def test_a_garbage_certificate_is_refused(self):
        report = self.ready()
        junk = self.tmp / 'junk.pem'
        junk.write_text('not a certificate')
        self.assertFalse(team.server_credentials_ok(junk, report['key'])[0])


if __name__ == '__main__':
    unittest.main()
