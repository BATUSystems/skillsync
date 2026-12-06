"""F6a (CORE-2400-LANG): writing the machine config without losing comments, with a safe temporary file and backup.

`layers.text_set_top_key` / `set_top_op` / `edit_config` and the three-state `winacl.is_owner_only`. Every path is in a
temporary directory; the real machine config is forbidden. The Windows ACL runs through the `winacl` seams on every system.
Also: the `layers` commands and `feedback trust` report the ACL warnings, and no report carries the text of the config.
Uruchamianie: `python3 -m unittest discover -s tests -p test_skillsync_config_write.py`."""
import json
import os
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

TESTS = Path(__file__).resolve().parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(TESTS.parent))

from layers_helpers import LayersCase, needs_os_symlinks  # noqa: E402
from skillsync_workflow import feedback, layers  # noqa: E402
from skillsync_workflow.security import winacl  # noqa: E402

USER = 'S-1-5-21-1-2-3-1001'
PRIVATE_ACL = [(0, 0, 0x1f01ff, USER)]
WIDE_ACL = [(0, 0, 0x1200a9, 'S-1-5-32-545')]
SECRET = 'not-a-' + 'real-password'
POSIX = os.name != 'nt'


class Backend(object):
    """Fake `winacl` backend: records for every `set_dacl` the path and the bytes it had at that moment."""

    def __init__(self, dacl=PRIVATE_ACL, codes=(), read_error=None):
        self.dacl, self.codes, self.read_error = dacl, list(codes), read_error
        self.sets, self.copies = [], []
        self.copy_codes, self.names = [], {}

    def copy_dacl(self, source, target):
        self.copies.append((os.path.basename(target), os.path.getsize(target)))
        return self.copy_codes.pop(0) if self.copy_codes else 0

    def account_name(self, sid):
        return self.names[sid]

    def user_sid(self):
        return USER

    def volume_has_acls(self, path):
        return True

    def set_dacl(self, path, sddl):
        self.sets.append((os.path.basename(path), os.path.getsize(path), stat.S_IMODE(os.stat(path).st_mode)))
        return self.codes.pop(0) if self.codes else 0

    def read_dacl(self, path):
        if self.read_error:
            raise self.read_error
        return list(self.dacl)


class FileBackend(Backend):
    """An ACL per file (by inode, which `os.replace` keeps): a file nobody restricted has the wide ACL that its directory
    hands down; `before` is the state of the old config."""

    def __init__(self, config, before):
        super().__init__()
        self.acls = {os.stat(config).st_ino: before}

    def set_dacl(self, path, sddl):
        code = super().set_dacl(path, sddl)
        if code == 0:
            self.acls[os.stat(path).st_ino] = PRIVATE_ACL
        return code

    def copy_dacl(self, source, target):
        code = super().copy_dacl(source, target)
        if code == 0:
            self.acls[os.stat(target).st_ino] = self.acls.get(os.stat(source).st_ino, WIDE_ACL)
        return code

    def account_name(self, sid):
        return 'BUILTIN\\Users'

    def read_dacl(self, path):
        acl = self.acls.get(os.stat(path).st_ino, WIDE_ACL)
        if isinstance(acl, Exception):
            raise acl
        return list(acl)


class ConfigCase(unittest.TestCase):
    def setUp(self):
        holder = tempfile.TemporaryDirectory(prefix='config-write-')
        self.addCleanup(holder.cleanup)
        self.dir = Path(os.path.realpath(holder.name))
        self.config = self.dir / 'config.yaml'
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(self.config), 'SKILLSYNC_FORBID_REAL_CONFIG': '1'})
        patcher.start()
        self.addCleanup(patcher.stop)

    def put(self, text, mode=0o600):
        self.config.write_bytes(text.encode('utf-8'))
        os.chmod(self.config, mode)

    def set_language(self, value='en', **kwargs):
        return layers.edit_config(self.config, [layers.set_top_op('language', value)], **kwargs)

    def text(self):
        return self.config.read_bytes().decode('utf-8')

    def backups(self):
        return sorted(item for item in os.listdir(self.dir) if '.bak-' in item)

    def names(self):
        return sorted(os.listdir(self.dir))


class SetTopKeyTests(ConfigCase):
    def check(self, before, after, rewritten=False):
        """Set `language: en` on `before`: the backup has the original bytes, the new file is `after` (None: not checked)."""
        self.put(before)
        result = self.set_language()
        self.assertEqual((result['changed'], result['rewritten']), (True, rewritten), result)
        self.assertEqual(Path(result['backup']).read_bytes(), before.encode('utf-8'))
        if after is not None:
            self.assertEqual(self.text(), after)
        self.assertEqual(yaml.safe_load(self.text())['language'], 'en')
        os.unlink(result['backup'])

    def test_comments_stay_and_only_the_value_changes(self):
        self.check('# head\nlanguage: pl   # mine\n# next\nother: 1 # one\n',
                   '# head\nlanguage: en   # mine\n# next\nother: 1 # one\n')

    def test_a_hash_inside_a_quoted_value_is_not_a_comment(self):
        self.check('language: "a # b" # c\n', 'language: en # c\n')

    def test_an_absent_key_is_appended(self):
        self.check('# head\nother: 1\n', '# head\nother: 1\nlanguage: en\n')

    def test_a_list_or_a_block_value_is_replaced_whole(self):
        for before in ('language:  # k\n- pl\n# inside\n- de\nother: 1\n', 'language:  # k\n  a: pl\n# inside\n  b: de\nother: 1\n'):
            with self.subTest(before=before):
                self.check(before, 'language: en  # k\n# inside\nother: 1\n')
        self.check('language: |\n  # text\nother: 1\n', 'language: en\nother: 1\n')

    def test_an_uncertain_layout_rewrites_the_file_with_a_backup_and_one_key(self):
        for before in ('"language": pl\nother: 1\n', "'language': pl\n", 'language : pl\n', '﻿language: pl\n',
                       '﻿other: 1\n', '{language: pl, other: 1}\n', '{other: 1}\n', 'language: pl\nlanguage: de\n'):
            with self.subTest(before=before):
                self.check(before, None, rewritten=True)
                self.assertEqual(self.text().count('language'), 1, self.text())

    def test_a_crlf_config_comes_out_with_lf_and_the_backup_keeps_the_original(self):
        self.check('# head\r\nlanguage: pl # c\r\nother: 1\r\n', '# head\nlanguage: en # c\nother: 1\n')

    def test_a_comment_that_cannot_be_carried_over_is_never_lost_silently(self):
        for before in ('language:\n  pl  # c\nother: 1\n', 'language:\n- pl # c\nother: 1\n', 'language: [pl, # c\n  de]\n',
                       'a: &x pl\nlanguage: *x # c\n', 'language: &x pl # c\nother: *x\n'):
            with self.subTest(before=before):
                self.put(before)
                result = self.set_language()
                self.assertEqual((result['changed'], result['rewritten']), (True, True), result)
                self.assertEqual(Path(result['backup']).read_bytes(), before.encode('utf-8'))
                self.assertEqual(yaml.safe_load(self.text())['language'], 'en')
                os.unlink(result['backup'])

    def test_an_anchor_without_a_user_keeps_the_comment(self):
        self.put('language: &x pl # c\n')
        self.assertFalse(self.set_language()['rewritten'])
        self.assertEqual(self.text(), 'language: en # c\n')

    def test_the_same_value_writes_nothing(self):
        for before in ('language: en # c', 'language: en\r\n', '﻿"language": en\n'):
            with self.subTest(before=before):
                self.put(before)
                result = self.set_language()
                self.assertEqual((result['changed'], result['rewritten'], result['backup']), (False, False, None), result)
                self.assertEqual((self.text(), self.backups()), (before, []))

    def test_a_new_config_and_a_dry_run(self):
        dry = self.set_language(apply=False)
        self.assertEqual((dry['preview'], self.names()), ('language: en\n', []))
        result = self.set_language()
        self.assertEqual((self.text(), result['backup'], 'acl_warnings' in result), ('language: en\n', None, False))
        if POSIX:
            self.assertEqual(stat.S_IMODE(os.stat(self.config).st_mode), 0o600)


class SafeFilesTests(ConfigCase):
    def test_the_mode_of_the_config_and_of_the_backup_stays(self):
        for mode in (0o600, 0o644):
            with self.subTest(mode=oct(mode)):
                self.put('language: pl\n', mode)
                backup = self.set_language()['backup']
                if POSIX:
                    self.assertEqual((stat.S_IMODE(os.stat(self.config).st_mode), stat.S_IMODE(os.stat(backup).st_mode)),
                                     (mode, mode))
                os.unlink(backup)

    def test_a_taken_backup_name_is_never_written_over(self):
        self.put('language: pl\n')
        with mock.patch.object(layers.time, 'strftime', return_value='S'):
            (self.dir / 'config.yaml.bak-S').write_text('old', encoding='utf-8')
            backup = self.set_language()['backup']
        self.assertEqual(Path(backup).name, 'config.yaml.bak-S-2')
        self.assertEqual((self.dir / 'config.yaml.bak-S').read_text(encoding='utf-8'), 'old')

    @needs_os_symlinks
    def test_a_symlinked_config_stays_a_link_and_the_backup_lies_next_to_it(self):
        real_dir = self.dir / 'dotfiles'
        real_dir.mkdir()
        real = real_dir / 'real.yaml'
        real.write_text('language: pl # c\n', encoding='utf-8')
        os.symlink(real, self.config)
        result = self.set_language()
        self.assertTrue(os.path.islink(self.config))
        self.assertEqual(real.read_text(encoding='utf-8'), 'language: en # c\n')
        self.assertEqual(Path(result['backup']).parent, self.dir)
        self.assertFalse(os.path.islink(result['backup']))
        self.assertEqual(os.listdir(real_dir), ['real.yaml'])

    def test_a_directory_is_an_error_and_nothing_is_written(self):
        self.config.mkdir()
        with self.assertRaises(layers.LayerError):
            self.set_language()
        self.assertEqual((self.names(), os.listdir(self.config)), (['config.yaml'], []))

    def test_errors_do_not_quote_the_content(self):
        for before in (f'layers: {SECRET}: [\n', f'- {SECRET}\n', f'when: 2020-13-45 # {SECRET}\n'):
            with self.subTest(before=before):
                self.put(before)
                with self.assertRaises(layers.LayerError) as caught:
                    self.set_language()
                self.assertNotIn(SECRET, str(caught.exception))
                self.assertEqual((self.text(), self.backups()), (before, []))
        absolute = json.dumps(str(self.dir / 'x'))   # absolute on every system (`/x` is not on Windows), quoted for YAML
        self.put(f'layers: [{{id: a, kind: core, path: {absolute}}}]\nlayer_rules: [{{match: ["*"], use: ["{SECRET}"]}}]\n')
        with self.assertRaises(layers.LayerError) as caught:
            self.set_language()
        self.assertIn(SECRET, str(caught.exception), 'control: without redaction the validator quotes the value')
        with self.assertRaises(layers.LayerError) as caught:
            self.set_language(redact_errors=True)
        self.assertNotIn(SECRET, str(caught.exception))
        self.assertIn('config.yaml', str(caught.exception))


class AclTests(ConfigCase):
    def setUp(self):
        super().setUp()
        for patch in (mock.patch.object(winacl, 'IS_WINDOWS', True), mock.patch.object(winacl, '_warned', set())):
            patch.start()
            self.addCleanup(patch.stop)
        # the comment is far larger than any write buffer: data written before the restriction would already be on disk
        self.before = f'language: pl\nprototype:\n  default_password: {SECRET}\n# {"x" * 100_000}\n'

    def use(self, backend=None, **kwargs):
        backend = backend or Backend(**kwargs)
        patch = mock.patch.object(winacl, '_backend', backend)
        patch.start()
        self.addCleanup(patch.stop)
        return backend

    def test_the_backup_and_then_the_temporary_file_are_restricted_before_any_data(self):
        self.put(self.before, 0o644)
        backend = self.use()
        self.set_language()
        self.assertEqual([size for _, size, _ in backend.sets], [0, 0], backend.sets)
        self.assertIn('.bak-', backend.sets[0][0])
        self.assertTrue(backend.sets[1][0].startswith('.config.yaml.'), backend.sets)
        if POSIX:
            self.assertEqual([mode for _, _, mode in backend.sets], [0o600, 0o600])
        self.assertEqual(yaml.safe_load(self.text())['language'], 'en')

    def test_an_unknown_state_counts_as_private_and_a_wide_file_keeps_its_access(self):
        self.put(self.before)
        backend = self.use(read_error=OSError(5, 'denied'))
        self.assertIsNone(winacl.is_owner_only(self.config))
        self.set_language()
        self.assertEqual(len(backend.sets), 2)
        backend = self.use(dacl=WIDE_ACL)
        self.assertIs(winacl.is_owner_only(self.config), False)
        self.set_language('pl')
        self.assertEqual(backend.sets, [], 'a wide config is not narrowed')
        self.assertEqual([size for _, size in backend.copies], [0, 0], backend.copies)   # before any data

    def test_the_warning_of_a_wide_config_names_the_accounts_and_the_command(self):
        extra = 'S-1-5-21-9-9-9-1002'
        self.put(self.before)
        backend = self.use(dacl=PRIVATE_ACL + WIDE_ACL + [(0, 0, 0x1200a9, extra)])
        backend.names = {'S-1-5-32-545': 'BUILTIN\\Users', extra: 'PC\\guest'}
        result = self.set_language()
        self.assertEqual((backend.sets, len(result['acl_warnings'])), ([], 1), result)
        warning = result['acl_warnings'][0]
        for phrase in ('BUILTIN\\Users, PC\\guest', result['backup'].rsplit('/', 1)[-1], "Get-Acl -LiteralPath '",
                       '$a.SetAccessRuleProtection($true,$false)', "Set-Acl -LiteralPath '",
                       *(f"SecurityIdentifier('{sid}')),'FullControl','Allow')" for sid in (USER, 'S-1-5-18', 'S-1-5-32-544')),
                       *(f"PurgeAccessRules((New-Object Security.Principal.SecurityIdentifier('{sid}')))"
                         for sid in ('S-1-5-32-545', extra))):
            self.assertIn(phrase, warning)
        self.assertNotIn(SECRET, warning)
        backend.names = {}                                    # the names cannot be read: the SIDs stand for them
        self.assertIn(f'S-1-5-32-545, {extra}', self.set_language('pl')['acl_warnings'][0])

    def test_the_language_command_shows_the_warning_in_json_and_text(self):
        from skillsync_workflow import language_cli
        self.put(self.before)
        self.use(dacl=WIDE_ACL).names = {'S-1-5-32-545': 'BUILTIN\\Users'}
        report = language_cli.redact(language_cli.set_report('en'))
        self.assertTrue(any('BUILTIN\\Users' in item and 'Set-Acl' in item for item in report['warnings']), report)
        self.assertIn('BUILTIN\\Users', '\n'.join(language_cli.render(report, 'en')))

    def test_a_failed_copy_of_the_access_list_restricts_instead_and_only_warns(self):
        self.put(self.before)
        backend = self.use(dacl=WIDE_ACL, codes=(5, 5))
        backend.copy_codes = [5, 5]
        result = self.set_language()
        self.assertEqual((len(backend.copies), len(backend.sets), len(result['acl_warnings'])), (2, 2, 2), result)
        # the report fields are posix, the warnings name the paths in the form of the system
        for warning, path in zip(result['acl_warnings'], (str(Path(result['backup'])), str(self.config))):
            self.assertIn(f'nor restrict access to, {path} (Windows ACL)', warning)
            self.assertIn('permissions its directory gives', warning)
            self.assertIn(f"Set-Acl -LiteralPath '{path}'", warning)
        self.assertEqual(yaml.safe_load(self.text())['language'], 'en')
        self.assertEqual(Path(result['backup']).read_bytes(), self.before.encode('utf-8'))

    def test_one_failed_copy_is_reported_per_file(self):
        for codes, wide_is_backup in (([0, 5], True), ([5, 0], False)):
            with self.subTest(copy_codes=codes):
                self.put(self.before)
                backend = self.use(FileBackend(self.config, WIDE_ACL))
                backend.copy_codes = list(codes)
                result = self.set_language()
                backup, config = str(Path(result['backup'])), str(self.config)   # as the warnings name them
                wide, narrow = (backup, config) if wide_is_backup else (config, backup)
                self.assertIs(winacl.is_owner_only(wide), False)
                self.assertIs(winacl.is_owner_only(narrow), True)
                self.assertEqual(len(result['acl_warnings']), 2, result)
                restricted, kept = result['acl_warnings']
                self.assertIn(f'on {narrow}; this file is restricted to you', restricted)
                self.assertNotIn('Set-Acl', restricted)
                self.assertIn('BUILTIN\\Users', kept)
                self.assertIn(f"Set-Acl -LiteralPath '{wide}'", kept)
                self.assertNotIn(f"Set-Acl -LiteralPath '{narrow}'", kept)
                self.assertEqual('the backup ' in kept, wide_is_backup, kept)
                self.assertEqual('on the machine config ' in kept, not wide_is_backup, kept)
                os.unlink(backup)

    def test_accounts_without_the_read_right_are_named_too(self):
        writer = 'S-1-5-21-9-9-9-1003'
        self.put(self.before)
        backend = self.use(dacl=PRIVATE_ACL + WIDE_ACL + [(0, 0, 0x40000, writer)])      # WRITE_DAC only
        backend.names = {'S-1-5-32-545': 'BUILTIN\\Users', writer: 'PC\\writer'}
        warning = self.set_language()['acl_warnings'][0]
        self.assertIn('can read it: BUILTIN\\Users;', warning)
        self.assertIn('no read right (e.g. write or change of permissions): PC\\writer.', warning)

    def test_the_config_and_the_backup_keep_the_privacy_they_had(self):
        for before, state in ((PRIVATE_ACL, True), (WIDE_ACL, False), (OSError(5, 'denied'), None)):
            with self.subTest(state=state):
                self.put(self.before)
                self.use(FileBackend(self.config, before))
                self.assertIs(winacl.is_owner_only(self.config), state, 'control: the state before the write')
                backup = self.set_language()['backup']
                expected = state is not False                     # unknown becomes private
                self.assertIs(winacl.is_owner_only(self.config), expected)
                self.assertIs(winacl.is_owner_only(backup), expected)
                os.unlink(backup)

    def test_a_failed_restriction_changes_nothing(self):
        for codes in ((5,), (0, 5)):       # the backup, then the temporary file
            with self.subTest(codes=codes):
                self.put(self.before)
                self.use(codes=codes)
                with self.assertRaises(layers.LayerError) as caught:
                    self.set_language()
                self.assertEqual(caught.exception.code, 'config-acl')
                self.assertNotIn(SECRET, str(caught.exception))
                self.assertEqual((self.text(), self.names()), (self.before, ['config.yaml']))

    def test_a_new_config_is_restricted_and_a_failure_is_a_warning(self):
        backend = self.use()
        self.assertNotIn('acl_warnings', self.set_language())
        self.assertEqual([size for _, size, _ in backend.sets], [0])
        os.unlink(self.config)
        self.use(codes=(5,))
        result = self.set_language()
        self.assertEqual(len(result['acl_warnings']), 1, result)
        self.assertIn('Windows ACL', result['acl_warnings'][0])
        self.assertEqual(self.text(), 'language: en\n')

    def test_other_writes_and_a_dry_run_touch_no_acl(self):
        backend = self.use()
        layers._write_atomic(self.dir / 'manifest.yaml', 'a: 1\n')
        self.put(self.before)
        self.set_language(apply=False)
        self.assertEqual(backend.sets, [])


class FailedWriteCleanupTests(ConfigCase):
    before = f'# mine\nlanguage: pl\n# {SECRET}\n'

    def test_a_failed_replace_leaves_no_temporary_file_and_no_backup(self):
        for error in (PermissionError(13, 'denied'), KeyboardInterrupt(), RuntimeError('other')):
            with self.subTest(error=type(error).__name__):
                self.put(self.before)
                with mock.patch.object(layers.os, 'replace', side_effect=error):
                    with self.assertRaises(type(error)):
                        self.set_language()
                self.assertEqual((self.text(), self.names()), (self.before, ['config.yaml']))

    def test_a_read_only_config_on_windows_leaves_no_files(self):
        """Windows seam: the copied read-only mode makes `unlink` of the temporary file and of the backup fail."""
        self.put(self.before, 0o400)
        self.addCleanup(os.chmod, self.config, 0o600)
        real_unlink = os.unlink

        def unlink(path, *args, **kwargs):
            if not os.stat(path).st_mode & stat.S_IWRITE:
                raise PermissionError(13, 'read-only')
            real_unlink(path, *args, **kwargs)

        with mock.patch.object(layers.os, 'replace', side_effect=PermissionError(13, 'read-only')), \
                mock.patch.object(layers.os, 'unlink', side_effect=unlink):
            with self.assertRaises(PermissionError):
                self.set_language()
        self.assertEqual((self.text(), self.names()), (self.before, ['config.yaml']))


class NotAMappingTests(ConfigCase):
    def test_a_config_that_is_not_a_mapping_is_refused_without_a_write(self):
        for before in ('[]\n', 'false\n', '0\n'):
            for redact in (False, True):
                with self.subTest(before=before, redact=redact):
                    self.put(before)
                    with self.assertRaises(layers.LayerError) as caught:
                        self.set_language(redact_errors=redact)
                    self.assertIn('must be a mapping', str(caught.exception))
                    self.assertIn('Fix the file', str(caught.exception))
                    self.assertEqual((self.text(), self.names()), (before, ['config.yaml']))

    def test_an_empty_or_null_config_is_still_written(self):
        for before in ('', 'null\n', '# only a comment\n'):
            with self.subTest(before=before):
                self.put(before)
                self.assertTrue(self.set_language()['changed'])
                self.assertEqual(yaml.safe_load(self.text()), {'language': 'en'})


class CommandReportTests(LayersCase):
    """The commands that write the machine config: ACL warnings are in `warnings`, the config text is in no report."""

    def setUp(self):
        super().setUp()
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_FORBID_REAL_CONFIG': '1'})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.core = self.layer_dir('core', 'core')

    def config_with(self, **extra):
        self.write_config([('core', 'core', self.core)], **extra)
        os.chmod(self.config_file, 0o644)

    def assert_warned(self, report):
        self.assertEqual(report['status'], 'PASS', report)
        self.assertIsNot(report.get('changed'), False, report)
        self.assertTrue(any('Windows ACL' in item for item in report.get('warnings', [])), report)
        self.assertNotIn('acl_warnings', report)

    def test_layers_commands_put_the_acl_warnings_into_warnings(self):
        bare, _ = self.source_repo('acme', 'acme', 'org')
        # a wide config whose ACL cannot be set: the write goes on with a warning
        with mock.patch.object(winacl, 'restrict_to_owner', return_value=False), \
                mock.patch.object(winacl, 'is_owner_only', return_value=False):
            self.config_with(legacy_library=str(self.work / 'gone'), isolation={'allowed_layers': ['core']})
            with self.subTest('ensure core rule'):
                self.assert_warned(layers.layers_ensure_core_rule())
            with self.subTest('migrate --finish'):
                self.assert_warned(layers.layers_migrate(finish=True, apply=True))
            with self.subTest('init'):
                self.assert_warned(layers.layers_init(self.work / 'mine', 'personal', 'me'))
            self.config_with()
            with self.subTest('add'):
                self.assert_warned(layers.layers_add('acme', 'org', str(bare)))
            with self.subTest('use, new rule and extended rule'):
                self.assert_warned(layers.layers_use('acme', ['/somewhere/**']))
            self.config_with()
            with self.subTest('migrate'):
                self.assert_warned(layers.layers_migrate(apply=True))

    def test_feedback_trust_reports_the_acl_warnings(self):
        session = mock.Mock()
        session.section.return_value = {'kind': 'azure-boards', 'organization': 'example-org', 'project': 'P', 'type': 'Task'}
        for edited, warnings in (({'changed': True, 'acl_warnings': ['W']}, ['W']), ({'changed': True}, None)):
            with self.subTest(edited=edited), mock.patch.object(feedback, '_Session', return_value=session), \
                    mock.patch.object(feedback, 'trust_target', return_value=edited), \
                    mock.patch.object(feedback.sys, 'stdin') as stdin, mock.patch.object(feedback.sys, 'stdout') as stdout, \
                    mock.patch('builtins.input', return_value='example-org'):
                stdin.isatty.return_value = stdout.isatty.return_value = True
                report = feedback.cmd_trust(mock.Mock(layer='org'))
            self.assertEqual((report['status'], report.get('warnings')), ('PASS', warnings), report)

    def test_a_migrate_dry_run_report_has_no_text_of_the_config(self):
        secret = {'prototype': {'default_password': SECRET}}
        for args, extra in ((('--finish',), {'legacy_library': str(self.work / 'gone'), 'isolation': {'allowed_layers': ['core']}}),
                            ((), {})):
            with self.subTest(args=args):
                self.config_with(**secret, **extra)
                self.assertIn(SECRET, self.config_file.read_text(encoding='utf-8'), 'control: the config holds the secret')
                before = self.config_file.read_bytes()
                code, report = self.cli_json('layers', 'migrate', *args)
                self.assertEqual((code, report['status'], report['dry_run']), (0, 'PASS', True), report)
                self.assertTrue(report['changed'] and report['changes'], 'control: a pending change makes a new text')
                self.assertNotIn('preview', report)
                text = self.cli('layers', 'migrate', *args)
                self.assertIn('would change', text.stdout)
                for output in (json.dumps(report), text.stdout, text.stderr):
                    self.assertNotIn(SECRET, output)
                self.assertEqual(self.config_file.read_bytes(), before)


if __name__ == '__main__':
    unittest.main()
