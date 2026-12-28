"""Team registry (CORE-NOPASS, step B2): `skillsync_workflow/dashboard/registry.py`, `identity team list|check` and `dashboard_listen.team_enabled`.

The registry counts only as committed in the layer repository. The tests make real git repositories in the temporary directory (the identity
of the committer goes in through `-c`, HOME points to the temporary directory so no global config or hook is read); fingerprints are digests
of throw-away strings, the e-mail of the committer is assembled at run time. Every refusal has a control: the same call with the condition met
(a commit, a valid file, a fingerprint in the file) passes.
Run: `PYTHONPATH=.:tests python3 -m unittest tests.test_skillsync_identity_registry`.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _entry in (str(ROOT), str(HERE)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from tmp_paths import child  # noqa: E402
from skillsync_workflow import dashboard_listen  # noqa: E402
from skillsync_workflow import layers  # noqa: E402
from skillsync_workflow.dashboard import http as dashboard_http  # noqa: E402
from skillsync_workflow.dashboard import registry, team  # noqa: E402
from skillsync_workflow.dashboard import tls as dashboard_tls  # noqa: E402

COMMITTER = ('-c', 'user.name=Test Committer', '-c', 'user.email=committer' + chr(64) + 'registry.test', '-c', 'commit.gpgsign=false',
             '-c', 'core.hooksPath=' + os.devnull)
POSIX = os.name != 'nt'


def drop_tree(path):
    """Remove a tree with a git repository: Git for Windows writes its objects read-only, and `shutil.rmtree` stops at the first one."""
    def writable(function, name, _error):
        os.chmod(name, stat.S_IWRITE)
        function(name)
    shutil.rmtree(path, **({'onexc': writable} if sys.version_info >= (3, 12) else {'onerror': writable}))


def print_of(word):
    return hashlib.sha256(('registry-test-' + word).encode()).hexdigest()


ALA, BOB, STRANGER = print_of('ala'), print_of('bob'), print_of('stranger')


def document(*members, extra=''):
    lines = ['schema: 1', 'members:'] if members else ['schema: 1', 'members: []']
    for name, fingerprint in members:
        lines += ['  - name: ' + name, '    fingerprint: ' + fingerprint, '    added: 2026-12-22']
    return '\n'.join(lines) + '\n' + extra


class RegistryCase(unittest.TestCase):
    def setUp(self):
        self.temp = Path(tempfile.mkdtemp(prefix='registry-test-'))
        self.addCleanup(drop_tree, self.temp)
        home = self.temp / 'home'
        home.mkdir()
        patcher = mock.patch.dict(os.environ, {'HOME': str(home), 'USERPROFILE': str(home), 'GIT_CONFIG_GLOBAL': os.devnull,
                                               'GIT_CONFIG_NOSYSTEM': '1'})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.layer = self.temp / 'org'
        self.layer.mkdir()

    def git(self, *arguments, cwd=None):
        process = subprocess.run(['git', *COMMITTER, *arguments], cwd=str(cwd or self.layer), capture_output=True, text=True, timeout=60)
        self.assertEqual(process.returncode, 0, process.stderr)
        return process.stdout

    def init(self, directory=None):
        self.git('init', '-q', cwd=directory or self.layer)

    def write(self, text, relative='identity/team.yaml', base=None):
        target = (base or self.layer) / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.encode('utf-8'))   # LF on every system: `write_text` would write CRLF on Windows

    def commit(self, message='registry', base=None):
        self.git('add', '-A', cwd=base)
        self.git('commit', '-q', '-m', message, cwd=base)

    def committed(self, text):
        self.init()
        self.write(text)
        self.commit()

    def read(self):
        return registry.read_registry(self.layer)


class ApprovedRegistryTest(RegistryCase):
    def test_a_fingerprint_in_the_committed_registry_is_a_member_and_one_outside_is_not(self):
        self.committed(document(('Ala Kowalska', ALA), ('Bob Nowak', BOB)))
        result = self.read()
        self.assertEqual(result['state'], 'approved', result)
        self.assertEqual([member['name'] for member in result['members']], ['Ala Kowalska', 'Bob Nowak'])
        self.assertEqual(registry.find_member(result, ALA)['name'], 'Ala Kowalska')
        self.assertIsNone(registry.find_member(result, STRANGER))
        self.assertIsNone(registry.find_member(result, ALA[:-1]))   # control: a prefix is not the fingerprint

    def test_a_working_tree_with_crlf_line_endings_holds_the_committed_text(self):
        # Git for Windows (`core.autocrlf`) commits LF and checks out CRLF: the line ending alone is no edit, a changed member is
        text = document(('Ala Kowalska', ALA))
        self.committed(text)
        (self.layer / 'identity' / 'team.yaml').write_bytes(text.replace('\n', '\r\n').encode('utf-8'))
        self.assertEqual(self.read()['state'], 'approved')
        (self.layer / 'identity' / 'team.yaml').write_bytes(document(('Ala Kowalska', ALA), ('Bob Nowak', BOB)).replace('\n', '\r\n').encode('utf-8'))
        result = self.read()
        self.assertEqual((result['state'], result['reason']), ('dirty', 'differs-from-commit'))   # control: a real change is still refused

    def test_only_a_line_ending_is_forgiven_every_other_difference_of_the_tree_is_dirty(self):
        # the comparison forgives `\r\n` against `\n` and nothing else: the members come from the COMMITTED bytes, the tree is only asked "is it the same text"
        text = document(('Ala Kowalska', ALA))
        self.committed(text)
        target = self.layer / 'identity' / 'team.yaml'
        base = text.encode('utf-8')
        variants = {
            'a lone CR inside a value': base.replace(b'Kowalska', b'Kowal\rska'),
            'a CR before the CRLF of a line': base.replace(b'\n', b'\r\r\n', 1),
            'a CR at the end of the file': base + b'\r',
            'a byte order mark': b'\xef\xbb\xbf' + base,
            'a trailing space': base.replace(b'schema: 1\n', b'schema: 1 \n', 1),
            'a tab': base.replace(b'  - name', b'\t- name', 1),
            'an extra empty line': base + b'\n',
            'another member': base + b'  - name: Bob\n    fingerprint: ' + BOB.encode() + b'\n    added: 2026-12-22\n',
            'another fingerprint behind CRLF': base.replace(ALA.encode(), STRANGER.encode()).replace(b'\n', b'\r\n'),
        }
        for name, content in variants.items():
            with self.subTest(name):
                target.write_bytes(content)
                result = self.read()
                self.assertEqual((result['state'], result['reason']), ('dirty', 'differs-from-commit'), name)
                self.assertEqual(result['members'], [], name)   # nobody is let in by a dirty tree
                self.assertIsNone(registry.find_member(result, ALA), name)
        for name, content in {'CRLF': base.replace(b'\n', b'\r\n'), 'mixed line endings': base.replace(b'\n', b'\r\n', 2)}.items():
            with self.subTest(name):   # control: the same text with other line endings is the committed registry
                target.write_bytes(content)
                result = self.read()
                self.assertEqual(result['state'], 'approved', name)
                self.assertEqual([member['name'] for member in result['members']], ['Ala Kowalska'])   # the members of the commit

    def test_a_commit_with_crlf_against_a_tree_with_lf_is_the_same_registry(self):
        # the other direction (`core.autocrlf=input`, `eol=lf`): the blob keeps CRLF, the tree holds LF
        self.init()
        text = document(('Ala Kowalska', ALA))
        target = self.layer / 'identity' / 'team.yaml'
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(text.replace('\n', '\r\n').encode('utf-8'))
        self.git('-c', 'core.autocrlf=false', 'add', '-A')
        self.git('-c', 'core.autocrlf=false', 'commit', '-q', '-m', 'registry')
        (self.layer / 'identity' / 'team.yaml').write_bytes(text.encode('utf-8'))
        self.assertEqual(self.read()['state'], 'approved')

    def test_the_members_come_from_the_commit_not_from_the_tree_even_with_crlf(self):
        self.committed(document(('Ala Kowalska', ALA)))
        (self.layer / 'identity' / 'team.yaml').write_bytes(document(('Ala Kowalska', ALA)).replace('\n', '\r\n').encode('utf-8'))
        with mock.patch.object(registry, 'parse_registry', wraps=registry.parse_registry) as parse:
            result = self.read()
        parse.assert_called_once()
        self.assertNotIn(b'\r', parse.call_args[0][0])   # the parser got the committed (LF) bytes, not the tree
        self.assertEqual(result['state'], 'approved')
        self.assertIsNotNone(registry.find_member(result, ALA))
        self.assertIsNone(registry.find_member(result, STRANGER))

    def test_the_letter_case_of_a_fingerprint_is_normalised_in_the_file_and_in_the_question(self):
        self.committed(document(('Ala Kowalska', ALA.upper())))
        result = self.read()
        self.assertEqual(result['members'][0]['fingerprint'], ALA)
        self.assertIsNotNone(registry.find_member(result, ALA.upper()))
        self.assertIsNotNone(registry.find_member(result, ALA))

    def test_optional_fields_and_the_ca_fingerprint_are_read(self):
        self.committed('schema: 1\nca_fingerprint: ' + BOB.upper() + '\nmembers:\n  - name: Ala\n    fingerprint: ' + ALA
                       + '\n    added: "2026-12-01"\n    account: ala.k\n    roles: [developer, approver]\n')
        result = self.read()
        self.assertEqual(result['state'], 'approved', result)
        self.assertEqual(result['caFingerprint'], BOB)
        self.assertEqual((result['members'][0]['account'], result['members'][0]['roles'], result['members'][0]['added']),
                         ('ala.k', ['developer', 'approver'], '2026-12-01'))

    def test_the_layer_in_a_subdirectory_of_its_repository_is_read_with_the_checkout(self):
        self.init()
        self.write(document(('Ala', ALA)), 'sub/identity/team.yaml')
        self.commit()
        inside = self.layer / 'sub'
        self.assertEqual(registry.read_registry(inside, self.layer)['state'], 'approved')
        self.assertEqual(registry.read_registry(inside)['state'], 'no-git')   # control: without the checkout the layer is not "of its own"


class UncommittedRegistryTest(RegistryCase):
    def test_a_registry_edited_in_the_working_tree_is_not_accepted_until_it_is_committed(self):
        self.committed(document(('Ala', ALA)))
        self.write(document(('Ala', ALA), ('Mallory', STRANGER)))
        dirty = self.read()
        self.assertEqual((dirty['state'], dirty['members']), ('dirty', []), dirty)
        self.assertIsNone(registry.find_member(dirty, ALA))     # the whole registry is out, not only the new line
        self.assertIsNone(registry.find_member(dirty, STRANGER))
        self.commit('add a member')
        clean = self.read()
        self.assertEqual(clean['state'], 'approved')
        self.assertIsNotNone(registry.find_member(clean, STRANGER))   # positive control

    def test_a_staged_but_uncommitted_registry_is_not_accepted(self):
        self.committed(document(('Ala', ALA)))
        self.write(document(('Ala', ALA), ('Mallory', STRANGER)))
        self.git('add', 'identity/team.yaml')
        self.assertEqual(self.read()['state'], 'dirty')

    def test_a_new_registry_that_was_never_committed_is_missing(self):
        self.init()
        self.write('x: 1\n', 'README.md')
        self.commit()
        self.write(document(('Ala', ALA)))
        result = self.read()
        self.assertEqual((result['state'], result['reason']), ('missing', 'not-committed'))
        self.git('add', '-A')
        self.assertEqual(self.read()['state'], 'missing')   # staged only: still not committed
        self.commit()
        self.assertEqual(self.read()['state'], 'approved')

    def test_a_registry_deleted_in_the_working_tree_is_dirty_and_deleted_in_head_is_missing(self):
        self.committed(document(('Ala', ALA)))
        (self.layer / 'identity' / 'team.yaml').unlink()
        self.assertEqual(self.read()['reason'], 'deleted-in-tree')
        self.commit('remove the registry')
        removed = self.read()
        self.assertEqual((removed['state'], removed['members']), ('missing', []))

    def test_a_repository_without_a_commit_has_no_registry(self):
        self.init()
        self.write(document(('Ala', ALA)))
        self.assertEqual(self.read()['state'], 'missing')


class NoGitTest(RegistryCase):
    def test_a_layer_without_git_has_no_registry(self):
        self.write(document(('Ala', ALA)))
        result = self.read()
        self.assertEqual((result['state'], result['members']), ('no-git', []))

    def test_a_layer_inside_another_repository_does_not_use_that_repository(self):
        outer = self.temp / 'outer'
        inner = outer / 'layer'
        inner.mkdir(parents=True)
        self.init(outer)
        self.write(document(('Ala', ALA)), base=inner)
        self.commit(base=outer)
        self.assertEqual(registry.read_registry(inner)['state'], 'no-git')
        self.assertEqual(registry.read_registry(inner, outer)['state'], 'approved')   # control: the same file is read with its own checkout

    def test_a_missing_directory_and_a_missing_git_do_not_raise(self):
        self.assertEqual(registry.read_registry(self.temp / 'nothing')['state'], 'missing')
        self.committed(document(('Ala', ALA)))
        with mock.patch.object(registry.subprocess, 'run', side_effect=FileNotFoundError):
            self.assertEqual(self.read()['state'], 'no-git')
        self.assertEqual(self.read()['state'], 'approved')


class RefusedRegistryTest(RegistryCase):
    def refused(self, text, fragment=None):
        self.committed(text)
        result = self.read()
        self.assertEqual((result['state'], result['members']), ('invalid', []), result)
        if fragment:
            self.assertIn(fragment, result['message'])
        return result

    def test_a_damaged_yaml_and_a_wrong_shape_are_refused(self):
        self.refused('schema: 1\nmembers: [\n', 'not valid YAML')

    def test_a_list_instead_of_a_mapping_is_refused(self):
        self.refused('- a\n- b\n', 'mapping')

    def test_an_unknown_key_is_refused_at_both_levels(self):
        self.refused(document(('Ala', ALA), extra='owner: x\n'), 'unknown top-level key')

    def test_an_unknown_member_key_is_refused(self):
        self.refused('schema: 1\nmembers:\n  - name: Ala\n    fingerprint: ' + ALA + '\n    added: 2026-12-22\n    cn: Ala\n', 'unknown key')

    def test_a_wrong_fingerprint_is_refused(self):
        for bad in (ALA[:-1], ALA + '0', 'g' * 64, ALA[:32] + ':' + ALA[33:], ''):
            with self.subTest(bad=bad):
                drop_tree(self.layer)
                self.layer.mkdir()
                self.refused('schema: 1\nmembers:\n  - name: Ala\n    fingerprint: "' + bad + '"\n    added: 2026-12-22\n', 'fingerprint')
        drop_tree(self.layer)
        self.layer.mkdir()
        self.committed(document(('Ala', ALA)))   # control: the right length and hex pass
        self.assertEqual(self.read()['state'], 'approved')

    def test_a_member_named_by_cn_without_a_fingerprint_is_refused(self):
        self.refused('schema: 1\nmembers:\n  - name: Ala\n    cn: Ala\n    added: 2026-12-22\n', 'unknown key')
        drop_tree(self.layer)
        self.layer.mkdir()
        self.refused('schema: 1\nmembers:\n  - name: Ala\n    fingerprint: Ala Kowalska\n    added: 2026-12-22\n', 'a name is not accepted')

    def test_a_missing_required_key_is_refused(self):
        self.refused('schema: 1\nmembers:\n  - name: Ala\n    fingerprint: ' + ALA + '\n', 'added is missing')

    def test_duplicate_fingerprints_and_names_are_refused(self):
        self.refused(document(('Ala', ALA), ('Bob', ALA.upper())), 'repeats')
        drop_tree(self.layer)
        self.layer.mkdir()
        self.refused(document(('Ala', ALA), ('ALA', BOB)), 'repeats')

    def test_more_members_than_the_limit_are_refused_and_the_limit_itself_passes(self):
        def many(count):
            return document(*[('Member %d' % number, print_of(str(number))) for number in range(count)])
        self.committed(many(registry.MAX_MEMBERS))
        self.assertEqual(len(self.read()['members']), registry.MAX_MEMBERS)
        self.write(many(registry.MAX_MEMBERS + 1))
        self.commit('too many')
        self.assertIn('more than', self.read()['message'])
        self.assertEqual(self.read()['state'], 'invalid')

    def test_a_file_over_the_size_limit_is_refused(self):
        self.refused(document(('Ala', ALA)) + '#' * (registry.MAX_BYTES + 1), 'larger')

    def test_a_bad_role_a_bad_date_and_a_bad_account_are_refused(self):
        base = 'schema: 1\nmembers:\n  - name: Ala\n    fingerprint: ' + ALA + '\n'
        for extra in ('    added: 2026-12-22\n    roles: [admin]\n', '    added: soon\n', '    added: 2026-12-22\n    account: "A B"\n',
                      '    added: 2026-13-45\n'):
            with self.subTest(extra=extra):
                drop_tree(self.layer)
                self.layer.mkdir()
                self.refused(base + extra)

    def test_a_wrong_schema_is_refused(self):
        self.refused('schema: 2\nmembers: []\n', 'schema')

    def test_a_yaml_tag_is_not_executed(self):
        self.refused('schema: 1\nmembers: !!python/object/apply:os.system ["echo x"]\n')

    @unittest.skipUnless(POSIX, 'symlinks need privilege on Windows')
    def test_a_symlink_in_place_of_the_file_is_refused_in_the_tree_and_in_the_commit(self):
        self.committed(document(('Ala', ALA)))
        real = self.layer / 'identity' / 'real.yaml'
        (self.layer / 'identity' / 'team.yaml').rename(real)
        os.symlink('real.yaml', self.layer / 'identity' / 'team.yaml')
        self.assertEqual(self.read()['state'], 'dirty')   # the tree holds a link: not the file of HEAD
        self.commit('link')
        committed_link = self.read()
        self.assertEqual((committed_link['state'], committed_link['reason']), ('invalid', 'not-a-regular-file'))
        self.assertEqual(committed_link['members'], [])


class EnablingTest(unittest.TestCase):
    def sections(self, manifest, machine):
        return {'dashboard': {'identity': {'team': True}} if manifest else {}}, ({'identity': {'team': True}} if machine else {})

    def test_the_team_identity_needs_both_the_manifest_and_the_machine_config(self):
        expected = {(True, True): (True, None), (True, False): (False, 'machine-off'), (False, True): (False, 'manifest-off'),
                    (False, False): (False, 'both-off')}
        for (manifest, machine), outcome in expected.items():
            with self.subTest(manifest=manifest, machine=machine):
                manifest_data, machine_data = self.sections(manifest, machine)
                self.assertEqual(dashboard_listen.team_enabled(manifest_data, machine_data), outcome)

    def test_a_false_value_and_an_absent_section_count_as_off(self):
        self.assertEqual(dashboard_listen.team_enabled({'dashboard': {'identity': {'team': False}}}, {'identity': {'team': True}}),
                         (False, 'manifest-off'))
        self.assertEqual(dashboard_listen.team_enabled({}, {'identity': {'team': True}}), (False, 'manifest-off'))
        self.assertEqual(dashboard_listen.team_enabled({'dashboard': {'identity': {'team': True}}}, {}), (False, 'machine-off'))

    def test_a_bad_value_or_unknown_key_is_invalid_config_not_on(self):
        good = {'identity': {'team': True}}
        for bad in ({'identity': {'team': 'yes'}}, {'identity': {'team': True, 'tls': 1}}, {'identity': True}):
            with self.subTest(bad=bad):
                self.assertEqual(dashboard_listen.team_enabled({'dashboard': bad}, good), (False, 'invalid-config'))
                self.assertEqual(dashboard_listen.team_enabled({'dashboard': good}, bad), (False, 'invalid-config'))
        self.assertEqual(dashboard_listen.team_enabled({'dashboard': good}, good), (True, None))   # control

    def test_the_machine_config_is_read_from_the_file_when_not_given(self):
        temp = Path(tempfile.mkdtemp(prefix='registry-config-'))
        self.addCleanup(shutil.rmtree, temp, True)
        config = temp / 'config.yaml'
        manifest = {'dashboard': {'identity': {'team': True}}}
        with mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(config)}):
            self.assertEqual(dashboard_listen.team_enabled(manifest), (False, 'machine-off'))
            config.write_text('dashboard:\n  identity:\n    team: true\n', encoding='utf-8')
            self.assertEqual(dashboard_listen.team_enabled(manifest), (True, None))
            config.write_text('dashboard: [\n', encoding='utf-8')
            self.assertEqual(dashboard_listen.team_enabled(manifest), (False, 'invalid-config'))

    def test_validate_dashboard_reports_the_identity_keys_by_name_only(self):
        errors, warnings = dashboard_listen.validate_dashboard({'identity': {'team': 'x', 'tls': 1}}, 'dashboard', narrow_only=True)
        self.assertEqual(len(errors), 2, errors)
        self.assertEqual(warnings, [])
        self.assertEqual(dashboard_listen.validate_dashboard({'identity': {'team': True}}, 'dashboard', narrow_only=True), ([], []))


class CommandTest(RegistryCase):
    def layer_object(self):
        return SimpleNamespace(id='org', root=self.layer, path=self.layer)

    def run_cli(self, *arguments):
        stdout, stderr = io.StringIO(), io.StringIO()
        args = SimpleNamespace(team_command=arguments[0], subject=arguments[1] if len(arguments) > 1 else None, json=True, layers=None)
        with mock.patch.object(registry, '_org_layer', return_value=(self.layer_object(), None)), redirect_stdout(stdout), redirect_stderr(stderr):
            code = registry.cmd_team(args)
        return code, json.loads(stdout.getvalue() or stderr.getvalue() or 'null') if args.json else None

    def test_list_shows_members_of_the_approved_registry_and_the_state_when_dirty(self):
        self.committed(document(('Ala', ALA)))
        code, report = self.run_cli('list')
        self.assertEqual((code, report['status'], report['registry']['state'], report['registry']['count']), (0, 'PASS', 'approved', 1))
        self.assertEqual(report['registry']['members'][0]['fingerprint'], ALA)
        self.write(document(('Ala', ALA), ('Bob', BOB)))
        code, report = self.run_cli('list')
        self.assertEqual((code, report['registry']['state'], report['registry']['members']), (0, 'dirty', []))

    def test_check_gives_0_for_a_member_1_for_a_stranger_and_2_without_an_approved_registry(self):
        self.committed(document(('Ala', ALA)))
        self.assertEqual(self.run_cli('check', ALA.upper())[0], 0)
        code, report = self.run_cli('check', STRANGER)
        self.assertEqual((code, report['status']), (1, 'FAIL'))
        self.assertEqual(self.run_cli('check', 'not-a-fingerprint')[0], 2)
        self.write(document(('Ala', ALA), ('Bob', BOB)))
        code, report = self.run_cli('check', BOB)
        self.assertEqual((code, report['code']), (2, 'registry-dirty'))
        self.assertEqual(self.run_cli('check', ALA)[0], 2)   # even the old member: a dirty registry vouches for nobody

    def test_check_accepts_a_certificate_file(self):
        from openssl_helpers import openssl
        if team.openssl_path() is None:
            self.skipTest('openssl is not installed')
        key, cert = self.temp / 'k.pem', self.temp / 'c.pem'
        openssl('req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:P-256', '-nodes', '-keyout', str(key), '-out', str(cert),
                '-subj', '/CN=Ala', '-days', '2')
        fingerprint = team.certificate_fingerprint(cert.read_bytes())
        self.committed(document(('Ala', fingerprint)))
        self.assertEqual(self.run_cli('check', str(cert))[0], 0)
        self.assertEqual(self.run_cli('check', ALA)[0], 1)

    def test_the_text_output_is_localised_and_names_the_state(self):
        self.committed(document(('Ala', ALA)))
        stdout = io.StringIO()
        with mock.patch.object(registry, '_org_layer', return_value=(self.layer_object(), None)), redirect_stdout(stdout):
            registry.cmd_team(SimpleNamespace(team_command='list', subject=None, json=False, layers=None))
        self.assertIn(ALA, stdout.getvalue())
        self.assertIn('Ala', stdout.getvalue())

    def test_no_organisation_layer_is_blocked(self):
        fake = SimpleNamespace(layers=[SimpleNamespace(kind='core', present=True, synthetic=None, is_translation=False, id='core')])
        with mock.patch.object(registry.layers, 'resolve_layers', return_value=fake), mock.patch.object(registry.layers, 'load_machine_config'):
            layer, problem = registry._org_layer(None)
        self.assertIsNone(layer)
        self.assertEqual((problem['status'], problem['code']), ('BLOCKED', 'no-org-layer'))
        fake.layers.append(SimpleNamespace(kind='org', present=True, synthetic=None, is_translation=False, id='acme'))
        with mock.patch.object(registry.layers, 'resolve_layers', return_value=fake), mock.patch.object(registry.layers, 'load_machine_config'):
            layer, problem = registry._org_layer(None)
        self.assertEqual((layer.id, problem), ('acme', None))


class AccountsOfMembersTest(RegistryCase):
    """The login of a session is `id:<slug>` of the account (or the name): `owner` is the owner of the computer, a repeated slug would share a login."""

    def refused(self, text, fragment):
        self.committed(text)
        result = self.read()
        self.assertEqual((result['state'], result['members']), ('invalid', []), result)
        self.assertIn(fragment, result['message'])

    def test_the_account_owner_in_any_letter_case_is_refused_by_name_and_by_account(self):
        self.committed(document(('Ala', ALA)))
        self.assertEqual(self.read()['state'], 'approved')   # control: an ordinary member
        for label, text in (('name', document(('Owner', ALA))), ('name upper', document(('OWNER', ALA))),
                            ('account', 'schema: 1\nmembers:\n  - name: Ala\n    fingerprint: ' + ALA + '\n    added: 2026-12-22\n    account: owner\n')):
            with self.subTest(label):
                self.write(text)
                self.commit(label)
                result = self.read()
                self.assertEqual((result['state'], result['members']), ('invalid', []), result)
                self.assertIn('owner', result['message'])

    def test_two_members_with_the_same_login_after_slugging_and_cutting_are_refused(self):
        self.refused(document(('Ala Kowalska', ALA), ('Ala-Kowalska', BOB)), 'login of the member')   # a space and a hyphen give one slug
        drop_tree(self.layer)
        self.layer.mkdir()
        long_a, long_b = 'x' * 32 + ' one', 'x' * 32 + ' two'   # the same first 32 characters
        self.refused(document((long_a, ALA), (long_b, BOB)), 'login of the member')
        drop_tree(self.layer)
        self.layer.mkdir()
        self.committed(document(('Ala Kowalska', ALA), ('Bob Nowak', BOB)))   # control: different logins
        self.assertEqual(self.read()['state'], 'approved')


class GitEnvironmentTest(RegistryCase):
    def test_the_environment_of_git_takes_no_replace_objects_and_no_system_config(self):
        env = registry._git_env()
        self.assertEqual((env['GIT_NO_REPLACE_OBJECTS'], env['GIT_CONFIG_NOSYSTEM']), ('1', '1'))
        for name in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY', 'GIT_ALTERNATE_OBJECT_DIRECTORIES'):
            self.assertNotIn(name, env)

    def test_every_git_call_of_the_request_path_gets_the_short_limit_and_that_environment(self):
        self.committed(document(('Ala', ALA)))
        calls = []
        real = subprocess.run

        def spy(arguments, **options):
            calls.append((arguments[:2], options.get('timeout'), options.get('env', {}).get('GIT_NO_REPLACE_OBJECTS')))
            return real(arguments, **options)

        with mock.patch.object(registry.subprocess, 'run', side_effect=spy):
            result = registry.read_registry(self.layer, timeout=registry.REQUEST_GIT_TIMEOUT)
        self.assertEqual(result['state'], 'approved')
        self.assertTrue(calls)
        self.assertEqual({timeout for _args, timeout, _flag in calls}, {registry.REQUEST_GIT_TIMEOUT})
        self.assertEqual({flag for _args, _timeout, flag in calls}, {'1'})
        self.assertLessEqual(registry.REQUEST_GIT_TIMEOUT, 5.0)


class OrganisationLayerOfTheProjectTest(RegistryCase):
    """THE organisation layer of the SERVED project, through the production path of the handler (`_team_registry` -> `_org_layer`), no provider."""

    def make_org(self, name, text):
        directory = child(self.temp, name)
        directory.mkdir()
        self.git('init', '-q', cwd=directory)
        self.write(text, base=directory)
        self.commit(name, base=directory)
        return directory

    def config(self, *rules, **organisations):
        raw = {'layers': [{'id': key, 'kind': 'org', 'path': str(path)} for key, path in organisations.items()],
               'layer_rules': [{'match': [str(project)], 'use': use} for project, use in rules]}
        return layers.parse_machine_config(raw, self.temp / 'machine.yaml', exists=False)

    def handler_for(self, project, **server):
        return SimpleNamespace(server=SimpleNamespace(**server), board=SimpleNamespace(root=project))

    def test_the_registry_of_the_served_project_counts_not_the_one_of_the_working_directory(self):
        org_a, org_b = self.make_org('org-a-dir', document(('Ala', ALA))), self.make_org('org-b-dir', document(('Bob', BOB)))
        project_a, project_b = self.temp / 'project-a', self.temp / 'project-b'
        project_a.mkdir()
        project_b.mkdir()
        config = self.config((project_a, ['org-a']), (project_b, ['org-b']), **{'org-a': org_a, 'org-b': org_b})
        previous = os.getcwd()
        os.chdir(project_a)   # the process stands in the project A, the served project is B
        self.addCleanup(os.chdir, previous)
        with mock.patch.object(registry.layers, 'load_machine_config', return_value=config):
            served_b = dashboard_http.Handler._team_registry(self.handler_for(project_b))
            served_a = dashboard_http.Handler._team_registry(self.handler_for(project_a))   # control: the project A reads its own registry
        self.assertEqual(served_b['state'], 'approved', served_b)
        self.assertIsNone(registry.find_member(served_b, ALA), 'the registry of the project A must not vouch in the project B')
        self.assertEqual(registry.find_member(served_b, BOB)['name'], 'Bob')
        self.assertEqual(registry.find_member(served_a, ALA)['name'], 'Ala')
        self.assertIsNone(registry.find_member(served_a, BOB))

    def test_two_organisation_layers_are_ambiguous_and_give_no_registry(self):
        org_a, org_b = self.make_org('org-a-dir', document(('Ala', ALA))), self.make_org('org-b-dir', document(('Bob', BOB)))
        project = self.temp / 'project'
        project.mkdir()
        config = self.config((project, ['org-a', 'org-b']), **{'org-a': org_a, 'org-b': org_b})
        with mock.patch.object(registry.layers, 'load_machine_config', return_value=config):
            found = dashboard_http.Handler._team_registry(self.handler_for(project))
            layer, problem = registry._org_layer(None, project=project)
        self.assertEqual((found['state'], found['reason'], found['members']), ('missing', 'ambiguous-org', []))
        self.assertIsNone(layer)
        self.assertEqual((problem['status'], problem['code']), ('BLOCKED', 'ambiguous-org'))
        single = self.config((project, ['org-b']), **{'org-a': org_a, 'org-b': org_b})   # control: one layer
        with mock.patch.object(registry.layers, 'load_machine_config', return_value=single):
            self.assertEqual(dashboard_http.Handler._team_registry(self.handler_for(project))['state'], 'approved')

    def test_the_layers_resolved_by_the_server_at_its_start_are_used_when_it_has_them(self):
        org_a = self.make_org('org-a-dir', document(('Ala', ALA)))
        project = self.temp / 'project'
        project.mkdir()
        layer_set = self.config((project, ['org-a']), **{'org-a': org_a})
        resolved = layers.resolve_layers(project, config=layer_set)
        with mock.patch.object(registry.layers, 'load_machine_config', side_effect=AssertionError('the machine config is not read again')):
            found = dashboard_http.Handler._team_registry(self.handler_for(project, layer_set=resolved))
        self.assertEqual(registry.find_member(found, ALA)['name'], 'Ala')

    def test_a_missing_layer_directory_is_no_organisation_layer(self):
        project = self.temp / 'project'
        project.mkdir()
        config = self.config((project, ['gone']), gone=self.temp / 'not-there')
        with mock.patch.object(registry.layers, 'load_machine_config', return_value=config):
            found = dashboard_http.Handler._team_registry(self.handler_for(project))
        self.assertEqual((found['state'], found['reason']), ('missing', 'no-org-layer'))


class CaFingerprintOfTheRegistryTest(RegistryCase):
    """`ca_fingerprint` of the registry is compared with the CA file of the machine when the listener starts."""

    def ca_file(self, body):
        import base64
        path = self.temp / 'ca.pem'
        path.write_text('-----BEGIN CERTIFICATE-----\n' + base64.b64encode(body).decode('ascii') + '\n-----END CERTIFICATE-----\n', encoding='ascii')
        return path, hashlib.sha256(body).hexdigest()

    def layer_set(self):
        return SimpleNamespace(layers=[SimpleNamespace(kind='org', present=True, synthetic=None, is_translation=False, id='acme', root=self.layer,
                                                        path=self.layer)])

    def test_a_ca_that_is_not_the_named_one_blocks_the_start_and_the_named_one_passes(self):
        path, actual = self.ca_file(b'ca-of-the-machine')
        self.committed('schema: 1\nca_fingerprint: ' + print_of('another-ca') + '\nmembers: []\n')
        problem = dashboard_tls.ca_problem({'ca': str(path)}, self.layer_set())
        self.assertIn('ca_fingerprint', problem)
        self.assertNotIn(actual, problem)
        self.write('schema: 1\nca_fingerprint: ' + actual.upper() + '\nmembers: []\n')
        self.commit('the right CA')
        self.assertIsNone(dashboard_tls.ca_problem({'ca': str(path)}, self.layer_set()))   # control

    def test_no_declared_ca_or_no_approved_registry_does_not_block(self):
        path, _actual = self.ca_file(b'ca-of-the-machine')
        self.committed(document(('Ala', ALA)))   # no ca_fingerprint
        self.assertIsNone(dashboard_tls.ca_problem({'ca': str(path)}, self.layer_set()))
        self.write('schema: 1\nca_fingerprint: ' + print_of('another-ca') + '\nmembers: []\n')   # dirty: not approved, declares nothing
        self.assertIsNone(dashboard_tls.ca_problem({'ca': str(path)}, self.layer_set()))

    def test_a_ca_file_that_cannot_be_read_is_a_problem_text_not_an_exception(self):
        path, actual = self.ca_file(b'ca-of-the-machine')
        self.committed('schema: 1\nca_fingerprint: ' + actual + '\nmembers: []\n')
        self.assertIsNone(dashboard_tls.ca_problem({'ca': str(path)}, self.layer_set()), 'control')
        problem = dashboard_tls.ca_problem({'ca': str(self.temp / 'missing.pem')}, self.layer_set())
        self.assertIn('TLS listener', problem)

    def test_the_layers_of_the_served_project_are_required(self):
        path, _actual = self.ca_file(b'ca-of-the-machine')
        with self.assertRaises(ValueError):
            dashboard_tls.ca_problem({'ca': str(path)}, None)


if __name__ == '__main__':
    unittest.main()
