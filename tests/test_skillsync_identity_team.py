"""Team certificates (CORE-NOPASS, step B1): `skillsync identity ca-init|init|sign|export` (`skillsync_workflow/dashboard/team.py`).

The tests run the real `openssl` (skipped when it is not installed) in directories created under the temporary directory; keys and
certificates exist only there and are removed in the cleanup. A terminal and the password prompt are test seams (`stdin`, `getpass`), so no
real terminal is needed. Every refusal has a control: the same call with the condition met passes.
Run: `PYTHONPATH=.:tests python3 -m unittest tests.test_skillsync_identity_team`.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _entry in (str(ROOT), str(HERE)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from openssl_helpers import SECRET_VARIABLE, make_csr, make_key, needs_openssl, openssl, supports_validity_dates, text_of  # noqa: E402
from skillsync_workflow.dashboard import team  # noqa: E402
from tmp_paths import child  # noqa: E402

CA_PASSWORD = '-'.join(('pw', 'zebra', '4821', 'quartz'))
P12_PASSWORD = '-'.join(('p12', 'lantern', '5530'))
POSIX = os.name != 'nt'
MEMBER_EMAIL = 'ala' + chr(64) + 'team.test'
needs_validity_dates = unittest.skipUnless(
    supports_validity_dates(), 'this openssl has no x509 -not_before/-not_after (LibreSSL, or OpenSSL older than 3.4): '
                               'an already expired certificate cannot be issued here')


class Terminal:
    def __init__(self, tty=True):
        self.tty = tty

    def isatty(self):
        return self.tty


class Passwords:
    """A `getpass` that returns the given answers in order and records the prompts."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.answers.pop(0)


class Spy:
    """Records every `subprocess.run` of the code under test and runs it for real."""

    def __init__(self):
        self.calls = []
        self.real = subprocess.run

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        return self.real(*args, **kwargs)


def der_digest(pem_path):
    der = openssl('x509', '-in', pem_path, '-outform', 'DER').stdout
    return hashlib.sha256(der).hexdigest()


@needs_openssl
class TeamCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix='skillsync-team-test-')).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ca_dir = self.tmp / 'ca'
        self.member_dir = self.tmp / 'member'

    def make_ca(self, directory=None, **overrides):
        options = {'permitted_dns': ['team.test'], 'permitted_ip': ['10.20.0.0/16'], 'permitted_email': ['team.test']}
        options.update(overrides)
        return team.ca_init_report('Team Test CA', directory=directory or self.ca_dir, stdin=Terminal(),
                                   getpass=Passwords(CA_PASSWORD, CA_PASSWORD), **options)

    def make_member(self, name='Ala Kowalska', email=None):
        return team.init_report(name, email=email, directory=self.member_dir)

    def sign(self, csr=None, password=CA_PASSWORD, tty=True, **options):
        return team.sign_report(csr or self.member_dir / team.MEMBER_CSR, ca_dir=self.ca_dir, stdin=Terminal(tty),
                                getpass=Passwords(password), **options)

    def ready_member(self, name='Ala Kowalska', email=None, **options):
        """A CA, a member with a request, the signed certificate; returns the sign report."""
        self.assertEqual(self.make_ca()['status'], 'PASS')
        self.assertEqual(self.make_member(name, email)['status'], 'PASS')
        report = self.sign(email=email, **options)
        self.assertEqual(report['status'], 'PASS', report)
        return report

    def issue_directly(self, name, extensions, days=30, extra=()):
        """A leaf issued straight with the CA key (the signing command would refuse some of these): returns the certificate path."""
        key, csr, cert, ext = (child(self.tmp, name + suffix) for suffix in ('.key', '.csr', '.pem', '.ext'))
        make_key(key)
        make_csr(key, csr, name)
        ext.write_text(extensions, encoding='ascii')
        openssl('x509', '-req', '-in', csr, '-CA', self.ca_dir / team.CA_CERT, '-CAkey', self.ca_dir / team.CA_KEY,
                '-passin', 'env:' + SECRET_VARIABLE, '-set_serial', '0x1234', '-extfile', ext, '-out', cert,
                *(['-days', str(days)] if days is not None else []), *extra, secret=CA_PASSWORD)
        return cert

    def verify(self, cert, purpose):
        return openssl('verify', '-CAfile', self.ca_dir / team.CA_CERT, '-purpose', purpose, cert, check=False)


class CaInit(TeamCase):
    def test_the_name_constraints_are_critical_and_cover_names_addresses_and_mail(self):
        report = self.make_ca()
        self.assertEqual(report['status'], 'PASS', report)
        text = text_of(self.ca_dir / team.CA_CERT)
        self.assertIn('X509v3 Name Constraints: critical', text)
        self.assertIn('DNS:team.test', text)
        self.assertIn('IP:10.20.0.0/255.255.0.0', text)
        self.assertIn('email:team.test', text)
        self.assertRegex(text, r'CA:TRUE, pathlen:\s*0')
        self.assertIn('Certificate Sign', text)
        self.assertEqual(report['fingerprint'], der_digest(self.ca_dir / team.CA_CERT))
        self.assertEqual(len(report['fingerprint']), 64)

    def test_the_ca_is_valid_for_ten_years_by_default(self):
        report = self.make_ca()
        self.assertRegex(report['notAfter'], r'^20(3\d)-')   # 2026 + 10 years: 2036 or a later year of the machine clock

    def test_the_key_is_encrypted_and_does_not_open_without_the_password(self):
        self.make_ca()
        key = self.ca_dir / team.CA_KEY
        body = key.read_bytes()
        self.assertIn(b'BEGIN ENCRYPTED PRIVATE KEY', body)
        self.assertNotIn(b'BEGIN PRIVATE KEY', body)
        self.assertNotEqual(openssl('pkey', '-in', key, '-noout', '-passin', 'pass:', check=False).returncode, 0)
        self.assertNotEqual(openssl('pkey', '-in', key, '-noout', '-passin', 'env:' + SECRET_VARIABLE, secret='wrong-' + CA_PASSWORD,
                                    check=False).returncode, 0)
        self.assertEqual(openssl('pkey', '-in', key, '-noout', '-passin', 'env:' + SECRET_VARIABLE, secret=CA_PASSWORD,
                                 check=False).returncode, 0)   # control: the right password opens it

    def test_the_report_names_the_directory_but_never_the_key_or_the_password(self):
        report = self.make_ca()
        text = json.dumps(report)
        self.assertEqual(report['directory'], self.ca_dir.as_posix())
        self.assertNotIn(team.CA_KEY, text)
        self.assertNotIn(CA_PASSWORD, text)
        self.assertEqual(report['certificateFile'], team.CA_CERT)
        self.assertIn('DNS:team.test', report['constraints'])
        self.assertTrue('\n'.join(team.render(report, 'en')))

    @unittest.skipUnless(POSIX, 'POSIX permission bits')
    def test_permissions_are_private(self):
        self.make_ca()
        self.assertEqual(stat.S_IMODE(os.stat(self.ca_dir).st_mode), 0o700)
        for name in (team.CA_KEY, team.CA_CERT):
            self.assertEqual(stat.S_IMODE(os.stat(self.ca_dir / name).st_mode), 0o600, name)

    def test_a_ca_without_name_constraints_is_refused_and_nothing_is_written(self):
        report = self.make_ca(permitted_dns=[], permitted_ip=[], permitted_email=[])
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'no-constraints'))
        self.assertFalse(self.ca_dir.exists())
        self.assertEqual(self.make_ca(permitted_dns=['team.test'], permitted_ip=[], permitted_email=[])['status'], 'PASS')   # control

    def test_a_dns_or_an_ip_list_is_enough_and_the_others_stay_unconstrained(self):
        report = self.make_ca(permitted_dns=[], permitted_email=[])   # IP only
        self.assertEqual(report['status'], 'PASS', report)
        text = text_of(self.ca_dir / team.CA_CERT)
        self.assertIn('IP:10.20.0.0/255.255.0.0', text)
        self.assertNotIn('DNS:team.test', text)
        shutil.rmtree(self.ca_dir)
        report = self.make_ca(permitted_ip=[], permitted_email=[])   # DNS only
        self.assertEqual(report['status'], 'PASS', report)
        self.assertNotIn('IP:10.20.0.0', text_of(self.ca_dir / team.CA_CERT))

    def test_an_email_list_alone_is_refused_and_nothing_is_written(self):
        report = self.make_ca(permitted_dns=[], permitted_ip=[])
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'no-constraints'))
        self.assertIn('--permitted-dns', report['reason'] if 'reason' in report else json.dumps(report))
        self.assertFalse(self.ca_dir.exists())
        self.assertEqual(self.make_ca(permitted_ip=[])['status'], 'PASS')   # control: the same e-mail list with a DNS list

    def test_invalid_constraint_values_are_refused(self):
        for options in ({'permitted_dns': ['bad name!']}, {'permitted_dns': ['a..b']}, {'permitted_ip': ['10.20.0.5/16']},
                        {'permitted_ip': ['not-an-address']}, {'permitted_email': ['x@y']}):
            with self.subTest(options=options):
                base = {'permitted_dns': [], 'permitted_ip': [], 'permitted_email': []}
                base.update(options)
                report = self.make_ca(**base)
                self.assertEqual((report['status'], report['code']), ('BLOCKED', 'bad-constraint'))
        self.assertFalse(self.ca_dir.exists())

    def test_an_ipv6_range_is_accepted(self):
        report = self.make_ca(permitted_dns=[], permitted_ip=['fd00:1234::/32'], permitted_email=[])
        self.assertEqual(report['status'], 'PASS', report)
        self.assertIn('IP:FD00:1234:0:0:0:0:0:0/FFFF:FFFF:0:0:0:0:0:0', text_of(self.ca_dir / team.CA_CERT).upper().replace('IP ADDRESS:', 'IP:'))

    def test_an_existing_ca_is_never_overwritten(self):
        self.make_ca()
        before = (self.ca_dir / team.CA_KEY).read_bytes()
        report = self.make_ca()
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'exists'))
        self.assertEqual((self.ca_dir / team.CA_KEY).read_bytes(), before)

    def test_a_terminal_is_required_and_the_password_is_not_asked_without_one(self):
        ask = Passwords()
        report = team.ca_init_report('X', ['team.test'], directory=self.ca_dir, stdin=Terminal(False), getpass=ask)
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'no-terminal'))
        self.assertEqual(ask.prompts, [])
        self.assertFalse(self.ca_dir.exists())
        self.assertEqual(self.make_ca()['status'], 'PASS')   # control: with a terminal it works

    def test_the_password_is_typed_twice_and_must_be_long_enough(self):
        mismatch = team.ca_init_report('X', ['team.test'], directory=self.ca_dir, stdin=Terminal(), getpass=Passwords(CA_PASSWORD, CA_PASSWORD + 'x'))
        self.assertEqual((mismatch['status'], mismatch['code']), ('BLOCKED', 'password-mismatch'))
        short = team.ca_init_report('X', ['team.test'], directory=self.ca_dir, stdin=Terminal(), getpass=Passwords('short', 'short'))
        self.assertEqual((short['status'], short['code']), ('BLOCKED', 'weak-password'))
        self.assertFalse((self.ca_dir / team.CA_KEY).exists())
        ask = Passwords(CA_PASSWORD, CA_PASSWORD)
        team.ca_init_report('X', ['team.test'], directory=self.ca_dir, stdin=Terminal(), getpass=ask)
        self.assertEqual(len(ask.prompts), 2)

    def test_a_wide_directory_is_refused(self):
        if not POSIX:
            self.skipTest('POSIX permission bits')
        self.ca_dir.mkdir(mode=0o755)
        os.chmod(self.ca_dir, 0o755)
        report = self.make_ca()
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'unsafe-directory'))
        os.chmod(self.ca_dir, 0o700)
        self.assertEqual(self.make_ca()['status'], 'PASS')


class PrivateDirectories(TeamCase):
    @unittest.skipUnless(POSIX, 'POSIX permission bits')
    def test_every_new_level_is_private_and_an_existing_ancestor_is_left_alone(self):
        os.chmod(self.tmp, 0o755)
        before = os.stat(self.tmp).st_mode
        old = os.umask(0o022)
        try:
            target = team._ensure_private_directory(self.tmp / 'a' / 'b' / 'c')
        finally:
            os.umask(old)
        for level in (self.tmp / 'a', self.tmp / 'a' / 'b', target):
            self.assertEqual(stat.S_IMODE(os.stat(level).st_mode), 0o700, level)
        self.assertEqual(os.stat(self.tmp).st_mode, before)   # control: the existing ancestor is not touched
        self.assertEqual(team._ensure_private_directory(self.tmp / 'a' / 'b' / 'c'), target)   # an existing private directory is accepted

    @unittest.skipUnless(POSIX, 'POSIX permission bits')
    def test_a_directory_made_meanwhile_by_somebody_else_gets_the_checks_of_an_existing_one(self):
        target = self.tmp / 'raced'
        real_mkdir = os.mkdir

        def somebody_first(path, mode=0o777):   # the directory appears between the look and the creation, with wide permissions
            if Path(path) == target:
                real_mkdir(path, 0o755)
                os.chmod(path, 0o755)
                raise FileExistsError(path)
            return real_mkdir(path, mode)

        with mock.patch.object(team.os, 'mkdir', somebody_first):
            with self.assertRaises(team.TeamError) as caught:
                team._ensure_private_directory(target)
        self.assertEqual(caught.exception.code, 'unsafe-directory')
        os.rmdir(target)

        def private_first(path, mode=0o777):   # control: the same race, the other one made it private
            if Path(path) == target:
                real_mkdir(path, 0o700)
                raise FileExistsError(path)
            return real_mkdir(path, mode)

        with mock.patch.object(team.os, 'mkdir', private_first):
            self.assertEqual(team._ensure_private_directory(target), target)


class Processes(TeamCase):
    def test_the_password_is_never_an_argument_but_reaches_the_child_environment(self):
        spy = Spy()
        with mock.patch.object(team.subprocess, 'run', spy):
            self.make_ca()
        self.assertGreaterEqual(len(spy.calls), 3)
        for args, kwargs in spy.calls:
            self.assertIsInstance(args[0], list)
            for part in args[0]:
                self.assertNotIn(CA_PASSWORD, part)
            self.assertIs(kwargs.get('shell', False), False)
            self.assertEqual(kwargs['timeout'], 30.0)
            self.assertLessEqual(set(kwargs['env']), {'PATH', 'SystemRoot', team.SECRET_VARIABLE})
        carried = [kwargs['env'].get(team.SECRET_VARIABLE) for _args, kwargs in spy.calls]
        self.assertIn(CA_PASSWORD, carried)   # control: it did travel, through the environment
        self.assertTrue(any('env:' + team.SECRET_VARIABLE in args[0] for args, _kwargs in spy.calls))

    def test_signing_and_exporting_keep_passwords_out_of_the_arguments_too(self):
        self.ready_member()
        spy = Spy()
        with mock.patch.object(team.subprocess, 'run', spy):
            self.assertEqual(self.sign(out=self.tmp / 'other.pem')['status'], 'PASS')
            shutil.copy(self.ca_dir / team.CA_CERT, self.member_dir / team.CA_CERT)
            report = team.export_report(self.tmp / 'other.pem', directory=self.member_dir,
                                        stdin=Terminal(), getpass=Passwords(P12_PASSWORD, P12_PASSWORD), out=self.tmp / 'out.p12')
        self.assertEqual(report['status'], 'PASS', report)
        for args, _kwargs in spy.calls:
            for part in args[0]:
                self.assertNotIn(CA_PASSWORD, part)
                self.assertNotIn(P12_PASSWORD, part)
        carried = {kwargs['env'].get(team.SECRET_VARIABLE) for _args, kwargs in spy.calls}
        self.assertTrue({CA_PASSWORD, P12_PASSWORD} <= carried)

    def test_a_missing_openssl_is_blocked_with_the_way_to_get_it(self):
        with mock.patch.object(team, 'openssl_path', return_value=None):
            reports = [
                team.ca_init_report('X', ['team.test'], directory=self.ca_dir, stdin=Terminal(), getpass=Passwords()),
                team.init_report('Ala', directory=self.member_dir),
                team.sign_report(self.tmp / 'x.csr', ca_dir=self.ca_dir, stdin=Terminal(), getpass=Passwords()),
                team.export_report(directory=self.member_dir, stdin=Terminal(), getpass=Passwords()),
            ]
        for report in reports:
            self.assertEqual((report['status'], report['code']), ('BLOCKED', 'no-openssl'))
            self.assertIn('Git for Windows', report['reason'])
        self.assertFalse(self.ca_dir.exists())
        self.assertFalse(self.member_dir.exists())
        self.assertEqual(self.make_ca()['status'], 'PASS')   # control: with openssl found the same call works


class MemberInit(TeamCase):
    def test_init_makes_a_private_key_and_a_request_and_reports_the_key_fingerprint(self):
        report = self.make_member()
        self.assertEqual(report['status'], 'PASS', report)
        key = self.member_dir / team.MEMBER_KEY
        self.assertIn(b'PRIVATE KEY', key.read_bytes())
        self.assertNotIn(b'ENCRYPTED', key.read_bytes())
        self.assertEqual(report['csr'], (self.member_dir / team.MEMBER_CSR).as_posix())
        public = openssl('pkey', '-in', key, '-pubout', '-outform', 'DER').stdout
        self.assertEqual(report['keyFingerprint'], hashlib.sha256(public).hexdigest()[:16])
        self.assertRegex(text_of(self.member_dir / team.MEMBER_CSR, 'req'), r'prime256v1|P-256')
        self.assertNotIn(team.MEMBER_KEY, json.dumps(report))
        self.assertTrue('\n'.join(team.render(report, 'en')))

    @unittest.skipUnless(POSIX, 'POSIX permission bits')
    def test_permissions_are_private(self):
        self.make_member()
        self.assertEqual(stat.S_IMODE(os.stat(self.member_dir).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(self.member_dir / team.MEMBER_KEY).st_mode), 0o600)

    def test_an_existing_key_is_never_overwritten(self):
        self.make_member()
        before = (self.member_dir / team.MEMBER_KEY).read_bytes()
        report = self.make_member('Bob')
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'exists'))
        self.assertEqual((self.member_dir / team.MEMBER_KEY).read_bytes(), before)
        (self.member_dir / team.MEMBER_CSR).unlink()   # the key alone is enough to refuse
        self.assertEqual(self.make_member('Bob')['code'], 'exists')
        self.assertEqual((self.member_dir / team.MEMBER_KEY).read_bytes(), before)

    def test_bad_names_and_addresses_are_refused(self):
        for name in ('', 'a/b', 'a"b', "o'brien", 'x' * 65, ' lead', 'two  spaces', 'a=b', 'new\nline'):
            with self.subTest(name=name):
                self.assertEqual(team.init_report(name, directory=self.member_dir)['code'], 'bad-name')
        self.assertEqual(team.init_report('Ala', email='not an address', directory=self.member_dir)['code'], 'bad-email')
        self.assertFalse(self.member_dir.exists())
        self.assertEqual(team.init_report('Ala-Maria J. Nowak', email=MEMBER_EMAIL, directory=self.member_dir)['status'], 'PASS')   # control


class Signing(TeamCase):
    def test_the_certificate_is_for_client_authentication_only_and_not_a_ca(self):
        report = self.ready_member()
        cert = Path(report['certificate'])
        self.assertEqual(cert, self.member_dir / 'ala-kowalska.pem')
        text = text_of(cert)
        self.assertIn('CA:FALSE', text)
        self.assertNotIn('CA:TRUE', text)
        self.assertIn('TLS Web Client Authentication', text)
        self.assertNotIn('TLS Web Server Authentication', text)
        self.assertNotIn('Code Signing', text)
        self.assertIn('Digital Signature', text)
        self.assertNotIn('Certificate Sign', text)
        self.assertIn('CN=Ala Kowalska', text.replace('CN = ', 'CN='))
        self.assertEqual(report['fingerprint'], der_digest(cert))
        self.assertEqual(len(report['fingerprint']), 64)
        self.assertEqual(report['days'], 365)

    def test_the_certificate_verifies_against_the_ca_for_client_use(self):
        report = self.ready_member()
        process = self.verify(report['certificate'], 'sslclient')
        self.assertEqual(process.returncode, 0, process.stderr)
        self.assertNotEqual(self.verify(report['certificate'], 'sslserver').returncode, 0)   # control: the purpose really is checked
        other = self.tmp / 'other-ca'
        self.assertEqual(self.make_ca(other)['status'], 'PASS')
        foreign = openssl('verify', '-CAfile', other / team.CA_CERT, '-purpose', 'sslclient', report['certificate'], check=False)
        self.assertNotEqual(foreign.returncode, 0)   # control: another CA does not vouch for it

    def test_extensions_asked_for_in_the_request_are_ignored(self):
        self.make_ca()
        key, csr = self.tmp / 'mal.key', self.tmp / 'mal.csr'
        make_key(key)
        make_csr(key, csr, 'Mal', extensions='basicConstraints = critical, CA:TRUE\nkeyUsage = keyCertSign, cRLSign\n'
                                              'extendedKeyUsage = serverAuth, codeSigning\nsubjectAltName = DNS:evil.example, IP:10.20.1.1')
        asked = text_of(csr, 'req')
        self.assertIn('CA:TRUE', asked)   # control: the request really asks for it
        self.assertIn('DNS:evil.example', asked)
        report = self.sign(csr)
        self.assertEqual(report['status'], 'PASS', report)
        text = text_of(report['certificate'])
        for forbidden in ('CA:TRUE', 'Server Authentication', 'Code Signing', 'Certificate Sign', 'evil.example', '10.20.1.1', 'DNS:'):
            self.assertNotIn(forbidden, text)
        self.assertIn('CA:FALSE', text)
        self.assertEqual(self.verify(report['certificate'], 'sslclient').returncode, 0)

    def test_the_email_must_be_inside_the_constraints_of_the_ca(self):
        self.make_ca()
        self.make_member('Ala', email=MEMBER_EMAIL)
        report = self.sign()   # the address comes from the request
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual(report['email'], MEMBER_EMAIL)
        self.assertRegex(text_of(report['certificate']), r'email:ala@team\.test')
        outside = self.sign(self.member_dir / team.MEMBER_CSR, email='ala@other.example', out=self.tmp / 'outside.pem')
        self.assertEqual((outside['status'], outside['code']), ('BLOCKED', 'outside-constraints'))
        self.assertFalse((self.tmp / 'outside.pem').exists())

    def test_the_name_comes_from_the_request_and_other_name_parts_are_refused(self):
        self.make_ca()
        key, csr = self.tmp / 'o.key', self.tmp / 'o.csr'
        make_key(key)
        make_csr(key, csr, 'Ala', subject_extra='O = Evil Corp\n')
        self.assertIn('Evil Corp', text_of(csr, 'req'))   # control
        report = self.sign(csr)
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'bad-csr'))
        make_csr(key, csr, 'Ala', subject_extra='')
        self.assertEqual(self.sign(csr, out=self.tmp / 'ok.pem')['status'], 'PASS')

    def test_a_polish_name_survives(self):
        self.make_ca()
        key, csr = self.tmp / 'p.key', self.tmp / 'p.csr'
        make_key(key)
        make_csr(key, csr, 'Żaneta Łukasik')
        report = self.sign(csr)
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual(report['name'], 'Żaneta Łukasik')
        self.assertEqual(Path(report['certificate']).name, 'zaneta-ukasik.pem')

    def test_the_key_type_is_read_from_the_key_not_from_a_name_that_says_p_256(self):
        self.make_ca()
        rsa, ec, csr = self.tmp / 'rsa.key', self.tmp / 'ec.key', self.tmp / 'named.csr'
        openssl('genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:2048', '-out', rsa)
        make_csr(rsa, csr, 'P-256 prime256v1')   # the name carries both spellings; the key is RSA
        self.assertIn('P-256', text_of(csr, 'req'))
        self.assertEqual(self.sign(csr)['code'], 'bad-csr')
        make_key(ec)
        make_csr(ec, csr, 'P-256 prime256v1')   # control: an EC P-256 key with the same name is signed
        self.assertEqual(self.sign(csr, out=self.tmp / 'named.pem')['status'], 'PASS')

    def test_a_request_with_another_key_type_or_a_bad_signature_is_refused(self):
        self.make_ca()
        rsa, csr = self.tmp / 'rsa.key', self.tmp / 'rsa.csr'
        openssl('genpkey', '-algorithm', 'RSA', '-pkeyopt', 'rsa_keygen_bits:2048', '-out', rsa)
        make_csr(rsa, csr, 'Rsa')
        self.assertEqual(self.sign(csr)['code'], 'bad-csr')
        self.make_member()
        good = self.member_dir / team.MEMBER_CSR
        lines = good.read_text().splitlines()
        lines[2] = lines[2][:-4] + ('AAAA' if lines[2][-4:] != 'AAAA' else 'BBBB')
        broken = self.tmp / 'broken.csr'
        broken.write_text('\n'.join(lines) + '\n')
        self.assertEqual(self.sign(broken)['status'], 'BLOCKED')
        self.assertEqual(self.sign(good)['status'], 'PASS')   # control: the untouched request is signed

    def test_a_wrong_password_signs_nothing(self):
        self.make_ca()
        self.make_member()
        report = self.sign(password='not-' + CA_PASSWORD)
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'wrong-password'))
        self.assertEqual(list(self.member_dir.glob('*.pem')), [])
        self.assertNotIn(CA_PASSWORD, json.dumps(report))
        self.assertEqual(self.sign()['status'], 'PASS')

    def test_a_terminal_is_required(self):
        self.make_ca()
        self.make_member()
        ask = Passwords(CA_PASSWORD)
        report = team.sign_report(self.member_dir / team.MEMBER_CSR, ca_dir=self.ca_dir, stdin=Terminal(False), getpass=ask)
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'no-terminal'))
        self.assertEqual(ask.prompts, [])
        self.assertEqual(self.sign()['status'], 'PASS')

    def test_the_validity_is_limited(self):
        self.make_ca()
        self.make_member()
        for days in (0, -1, 826):
            self.assertEqual(self.sign(days=days)['code'], 'bad-days', days)
        self.assertEqual(self.sign(days=825)['status'], 'PASS')

    def test_an_existing_certificate_is_not_overwritten_and_a_missing_ca_is_reported(self):
        self.ready_member()
        again = self.sign()
        self.assertEqual((again['status'], again['code']), ('BLOCKED', 'exists'))
        missing = team.sign_report(self.member_dir / team.MEMBER_CSR, ca_dir=self.tmp / 'nothing', stdin=Terminal(), getpass=Passwords(CA_PASSWORD))
        self.assertEqual(missing['code'], 'missing-ca')

    @unittest.skipUnless(POSIX, 'POSIX permission bits')
    def test_a_ca_key_with_wide_permissions_is_not_used(self):
        self.make_ca()
        self.make_member()
        os.chmod(self.ca_dir / team.CA_KEY, 0o644)
        self.assertEqual(self.sign()['code'], 'unsafe-file')
        os.chmod(self.ca_dir / team.CA_KEY, 0o600)
        self.assertEqual(self.sign()['status'], 'PASS')


class NameConstraintsAtVerification(TeamCase):
    """What the clients rely on: `openssl verify` (the same checks as the TLS stack) refuses names outside the constraints of the CA."""

    SERVER = 'basicConstraints = CA:FALSE\nkeyUsage = critical, digitalSignature\nextendedKeyUsage = serverAuth\nsubjectAltName = %s\n'

    def test_a_dns_name_outside_the_constraints_is_rejected_and_one_inside_is_accepted(self):
        self.make_ca()
        inside = self.issue_directly('inside', self.SERVER % 'DNS:board.team.test')
        outside = self.issue_directly('outside', self.SERVER % 'DNS:evil.example')
        self.assertEqual(self.verify(inside, 'sslserver').returncode, 0)
        refused = self.verify(outside, 'sslserver')
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(b'permitted subtree violation', refused.stderr)

    def test_an_address_outside_the_constraints_is_rejected_and_one_inside_is_accepted(self):
        self.make_ca()
        inside = self.issue_directly('ip-in', self.SERVER % 'IP:10.20.1.5')
        outside = self.issue_directly('ip-out', self.SERVER % 'IP:192.168.1.5')
        self.assertEqual(self.verify(inside, 'sslserver').returncode, 0)
        self.assertNotEqual(self.verify(outside, 'sslserver').returncode, 0)

    def test_a_ca_without_constraints_would_accept_the_same_name(self):
        self.make_ca()
        evil = self.issue_directly('evil', self.SERVER % 'DNS:evil.example')
        self.assertNotEqual(self.verify(evil, 'sslserver').returncode, 0)
        # control: the same leaf under a CA made without name constraints passes, so the refusal above comes from the constraints
        open_ca = self.tmp / 'open-ca'
        open_ca.mkdir()
        key, cert, config = open_ca / 'ca.key', open_ca / 'ca.pem', open_ca / 'ca.cnf'
        make_key(key)
        config.write_text('[req]\ndistinguished_name = dn\nx509_extensions = ext\nprompt = no\n[dn]\nCN = Open\n'
                          '[ext]\nbasicConstraints = critical, CA:TRUE\nkeyUsage = critical, keyCertSign\n')
        openssl('req', '-new', '-x509', '-key', key, '-config', config, '-days', '30', '-out', cert)
        csr, leaf, ext = self.tmp / 'evil.csr', self.tmp / 'evil-open.pem', self.tmp / 'evil.ext'
        ext.write_text(self.SERVER % 'DNS:evil.example')
        openssl('x509', '-req', '-in', csr, '-CA', cert, '-CAkey', key, '-set_serial', '0x77', '-extfile', ext, '-days', '30', '-out', leaf)
        self.assertEqual(openssl('verify', '-CAfile', cert, '-purpose', 'sslserver', leaf, check=False).returncode, 0)

    @needs_validity_dates
    def test_an_expired_certificate_is_rejected(self):
        self.make_ca()
        ext = 'basicConstraints = CA:FALSE\nkeyUsage = critical, digitalSignature\nextendedKeyUsage = clientAuth\n'
        old = self.issue_directly('old', ext, days=None, extra=['-not_before', '20250101000000Z', '-not_after', '20250102000000Z'])
        fresh = self.issue_directly('fresh', ext)
        refused = self.verify(old, 'sslclient')
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(b'expired', refused.stderr)
        self.assertEqual(self.verify(fresh, 'sslclient').returncode, 0)   # control


class Export(TeamCase):
    def export(self, password=P12_PASSWORD, again=None, tty=True, **options):
        return team.export_report(directory=self.member_dir, stdin=Terminal(tty),
                                  getpass=Passwords(password, password if again is None else again), **options)

    def prepare(self):
        report = self.ready_member()
        shutil.copy(self.ca_dir / team.CA_CERT, self.member_dir / team.CA_CERT)   # the owner hands the CA certificate to the member
        return report

    def test_the_p12_holds_the_key_the_certificate_and_the_ca(self):
        signed = self.prepare()
        report = self.export()
        self.assertEqual(report['status'], 'PASS', report)
        bundle = Path(report['file'])
        self.assertEqual(bundle, self.member_dir / 'ala-kowalska.p12')
        self.assertEqual(report['fingerprint'], signed['fingerprint'])
        self.assertNotIn(P12_PASSWORD, json.dumps(report))
        opened = openssl('pkcs12', '-in', bundle, '-passin', 'env:' + SECRET_VARIABLE, '-nodes', secret=P12_PASSWORD)
        listing = opened.stdout.decode('utf-8', 'replace')
        self.assertEqual(listing.count('BEGIN CERTIFICATE'), 2)   # the member and the CA
        self.assertIn('PRIVATE KEY', listing)
        self.assertNotEqual(openssl('pkcs12', '-in', bundle, '-passin', 'env:' + SECRET_VARIABLE, '-nodes', secret='wrong-' + P12_PASSWORD,
                                    check=False).returncode, 0)   # control: the password protects it

    def test_the_p12_uses_algorithms_that_keychain_accepts(self):
        """CORE-2111-P12-LEGACY (K1, K2): the key bag and the certificate bag are in pbeWithSHA1And3-KeyTripleDES-CBC and the MAC is SHA-1,
        not the OpenSSL 3+ default (PBES2 with AES-256, MAC SHA-256) that the macOS Keychain refuses, nor `-legacy` (RC2-40). The object
        identifiers are read from the bytes of the file (their algorithm identifiers are not encrypted), so the check does not depend on the
        text output of one openssl; the file is still read by this openssl without a legacy option (the test above)."""
        self.prepare()
        data = Path(self.export()['file']).read_bytes()
        triple_des = bytes.fromhex('060a2a864886f70d010c0103')   # 1.2.840.113549.1.12.1.3 pbeWithSHA1And3-KeyTripleDES-CBC
        sha1 = bytes.fromhex('06052b0e03021a')                    # 1.3.14.3.2.26 SHA-1 (the MAC digest)
        refused = {'PBES2': bytes.fromhex('06092a864886f70d01050d'),             # 1.2.840.113549.1.5.13
                   'SHA-256': bytes.fromhex('0609608648016503040201'),          # 2.16.840.1.101.3.4.2.1
                   'RC2-40': bytes.fromhex('060a2a864886f70d010c0106')}         # 1.2.840.113549.1.12.1.6
        self.assertEqual(data.count(triple_des), 2, 'the key bag and the certificate bag in 3DES')
        self.assertEqual(data.count(sha1), 1, 'the MAC digest is SHA-1')
        for name, oid in refused.items():
            with self.subTest(name):
                self.assertNotIn(oid, data)
        version = openssl('version').stdout.decode('ascii', 'replace')
        if version.startswith('OpenSSL ') and version.split()[1][:1].isdigit() and int(version.split()[1].split('.')[0]) >= 3:
            # control: the same check finds PBES2 and SHA-256 in a file of the OpenSSL 3+ default format (LibreSSL has another default)
            default = self.tmp / 'default.p12'
            cert = next(path for path in self.member_dir.glob('*.pem') if path.name != team.CA_CERT)
            openssl('pkcs12', '-export', '-inkey', self.member_dir / team.MEMBER_KEY, '-in', cert, '-out', default,
                    '-passout', 'env:' + SECRET_VARIABLE, secret=P12_PASSWORD)
            other = default.read_bytes()
            self.assertIn(refused['PBES2'], other)
            self.assertIn(refused['SHA-256'], other)
            self.assertNotIn(triple_des, other)

    @unittest.skipUnless(POSIX, 'POSIX permission bits')
    def test_the_file_is_private(self):
        self.prepare()
        self.assertEqual(stat.S_IMODE(os.stat(self.export()['file']).st_mode), 0o600)

    def test_refusals_leave_no_file(self):
        self.prepare()
        target = self.member_dir / 'ala-kowalska.p12'
        self.assertEqual(self.export(tty=False)['code'], 'no-terminal')
        self.assertEqual(self.export(again=P12_PASSWORD + 'x')['code'], 'password-mismatch')
        self.assertEqual(self.export(password='short')['code'], 'weak-password')
        self.assertFalse(target.exists())
        self.assertEqual(self.export()['status'], 'PASS')   # control
        self.assertEqual(self.export()['code'], 'exists')

    def test_a_certificate_of_another_key_is_refused(self):
        self.prepare()
        stranger = self.tmp / 'stranger'
        stranger.mkdir()
        key, csr = stranger / 'k.key', stranger / 'k.csr'
        make_key(key)
        make_csr(key, csr, 'Stranger')
        other = self.sign(csr)
        self.assertEqual(other['status'], 'PASS', other)
        report = self.export(cert=other['certificate'])
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'key-mismatch'))

    def test_the_ca_certificate_is_needed(self):
        self.ready_member()
        report = self.export()
        self.assertEqual((report['status'], report['code']), ('BLOCKED', 'missing-file'))
        explicit = self.export(ca_cert=self.ca_dir / team.CA_CERT)
        self.assertEqual(explicit['status'], 'PASS', explicit)


class Cli(unittest.TestCase):
    def run_cli(self, *arguments):
        env = {key: value for key, value in os.environ.items() if key != 'SKILLSYNC_CONFIG'}
        return subprocess.run([sys.executable, str(ROOT / 'skillsync'), 'identity', *arguments], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, env=env, timeout=60)

    def test_the_commands_that_need_a_terminal_are_blocked_with_exit_code_2_and_json(self):
        for arguments in (('ca-init', '--name', 'X', '--permitted-dns', 'team.test', '--json'), ('sign', 'x.csr', '--json'), ('export', '--json')):
            with self.subTest(arguments=arguments):
                done = self.run_cli(*arguments)
                self.assertEqual(done.returncode, 2, done.stderr)
                report = json.loads(done.stdout)
                self.assertEqual((report['schema'], report['status'], report['code']), (1, 'BLOCKED', 'no-terminal'))

    def test_the_new_commands_are_registered(self):
        for command in ('ca-init', 'init', 'sign', 'export'):
            done = self.run_cli(command, '--help')
            self.assertEqual(done.returncode, 0, command)
            self.assertIn('--json', done.stdout)


class Pure(unittest.TestCase):
    """No openssl needed."""

    def test_the_constraint_text_is_built_from_validated_values(self):
        text, shown = team._constraints(['Team.Test'], ['10.20.0.0/16'], ['team.test'])
        self.assertEqual(text, 'nameConstraints = critical, permitted;DNS:team.test, permitted;IP:10.20.0.0/255.255.0.0, permitted;email:team.test')
        self.assertEqual(shown, ['DNS:team.test', 'IP:10.20.0.0/16', 'email:team.test'])
        with self.assertRaises(team.TeamError):
            team._constraints([], [], [])

    def test_the_child_environment_is_minimal(self):
        with mock.patch.dict(os.environ, {'PATH': '/bin', 'HOME': '/'.join(('', 'home', 'x')), 'SKILLSYNC_TEAM_SECRET': 'leak', 'OPENSSL_CONF': '/x'}):
            env = team._child_env()
            self.assertNotIn('HOME', env)
            self.assertNotIn('OPENSSL_CONF', env)
            self.assertNotIn(team.SECRET_VARIABLE, env)
            self.assertEqual(team._child_env('abc')[team.SECRET_VARIABLE], 'abc')

    def test_the_name_rules(self):
        self.assertEqual(team._normalise_name('Ala Kowalska-Nowak Jr.'), 'Ala Kowalska-Nowak Jr.')
        for bad in ('', 'a/b', "a'b", 'a,b', 'a\\b', '-a', 'x' * 65):
            with self.assertRaises(team.TeamError):
                team._normalise_name(bad)

    def test_the_subject_of_a_request_is_a_single_common_name(self):
        for ok in ('CN=Ala', 'CN=Ala Kowalska', r'CN=\C5\BBaneta'):
            self.assertTrue(team._SUBJECT_RE.fullmatch(ok), ok)
        for bad in ('CN=Ala,O=Evil', 'CN=Ala+OU=x', r'CN=a\,b', 'O=Evil', 'CN=', 'CN=a\nb'):
            self.assertFalse(team._SUBJECT_RE.fullmatch(bad), bad)


if __name__ == '__main__':
    unittest.main()
