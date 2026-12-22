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

from skillsync_workflow import dashboard_listen  # noqa: E402
from skillsync_workflow.dashboard import registry, team  # noqa: E402

COMMITTER = ('-c', 'user.name=Test Committer', '-c', 'user.email=committer' + chr(64) + 'registry.test', '-c', 'commit.gpgsign=false',
             '-c', 'core.hooksPath=' + os.devnull)
POSIX = os.name != 'nt'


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
        self.addCleanup(shutil.rmtree, self.temp, True)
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
        target.write_text(text, encoding='utf-8')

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
                shutil.rmtree(self.layer)
                self.layer.mkdir()
                self.refused('schema: 1\nmembers:\n  - name: Ala\n    fingerprint: "' + bad + '"\n    added: 2026-12-22\n', 'fingerprint')
        shutil.rmtree(self.layer)
        self.layer.mkdir()
        self.committed(document(('Ala', ALA)))   # control: the right length and hex pass
        self.assertEqual(self.read()['state'], 'approved')

    def test_a_member_named_by_cn_without_a_fingerprint_is_refused(self):
        self.refused('schema: 1\nmembers:\n  - name: Ala\n    cn: Ala\n    added: 2026-12-22\n', 'unknown key')
        shutil.rmtree(self.layer)
        self.layer.mkdir()
        self.refused('schema: 1\nmembers:\n  - name: Ala\n    fingerprint: Ala Kowalska\n    added: 2026-12-22\n', 'a name is not accepted')

    def test_a_missing_required_key_is_refused(self):
        self.refused('schema: 1\nmembers:\n  - name: Ala\n    fingerprint: ' + ALA + '\n', 'added is missing')

    def test_duplicate_fingerprints_and_names_are_refused(self):
        self.refused(document(('Ala', ALA), ('Bob', ALA.upper())), 'repeats')
        shutil.rmtree(self.layer)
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
                shutil.rmtree(self.layer)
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


if __name__ == '__main__':
    unittest.main()
