"""A machine config that does not parse never leaks its values (CORE-2400-LANG, security).

PyYAML raises not only YAMLError: `!!bool x` is a KeyError, `!!int x` and a bad date are ValueError, and their messages
quote the value. Every reader of the machine config answers with a controlled error: no value in stdout, stderr, the
message or the printed exception chain. The secret is a fake composed at run time.
"""
import sys
import traceback
import unittest
import uuid
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from layers_helpers import LayersCase  # noqa: E402
from skillsync_workflow import common, dashboard_listen, layers, retro  # noqa: E402


class ConfigParseErrorTest(LayersCase):
    def setUp(self):
        super().setUp()
        self.set_git_identity('dev@example.test')
        self.secret = 'fake' + uuid.uuid4().hex   # lower case: the KeyError of `!!bool` carries the lowered value

    def cases(self):
        s = self.secret
        return {'bool tag': f'password: !!bool {s}\n', 'int tag': f'password: !!int {s}\n',
                'float tag': f'password: !!float {s}\n', 'bad date': f'password: {s}\nwhen: 2026-13-45\n',
                'timestamp tag': f'password: !!timestamp {s}\n', 'unknown tag': f'password: !{s} x\n',
                'unknown alias': f'password: *{s}\n', 'syntax': f'password: [{s}\n  : :\n',
                'deep nesting': f'password: {s}\nx: ' + '[' * 5000 + ']' * 5000 + '\n'}

    def put(self, text):
        self.config_file.write_text(text, encoding='utf-8')
        self.config_file.chmod(0o600)
        self.assertIn(self.secret, self.config_file.read_text(encoding='utf-8'))   # control of the negative assertions

    def test_commands_never_print_the_value(self):
        project = self.project('projects/p', 'p')
        commands = (('setup', '--yes'), ('setup', '--yes', '--json'), ('language',), ('language', '--json'),
                    ('language', 'set', 'en'), ('doctor', str(project)), ('layers', 'list'),
                    ('layers', 'list', '--json'), ('layers', 'migrate'), ('layers', 'migrate', '--manifests'),
                    ('link', str(project), '--dry-run'), ('list',))
        for name, text in self.cases().items():
            self.put(text)
            for command in commands:
                with self.subTest(case=name, command=command):
                    process = self.cli(*command, cwd=project)
                    output = process.stdout + process.stderr
                    self.assertNotIn(self.secret, output)
                    self.assertNotIn('Traceback', output)
                    self.assertIn(process.returncode, (0, 1, 2), output)
                    if command[0] != 'language':   # `language` only warns
                        self.assertNotEqual(process.returncode, 0, output)

    def test_the_raw_parser_does_print_the_value(self):
        # control of the negative assertions: without the guard the exception of PyYAML carries the secret
        import yaml
        for name in ('bool tag', 'int tag', 'float tag'):
            with self.subTest(name):
                with self.assertRaises(Exception) as caught:
                    yaml.safe_load(self.cases()[name])
                shown = ''.join(traceback.format_exception(type(caught.exception), caught.exception,
                                                           caught.exception.__traceback__))
                self.assertIn(self.secret, shown.lower())

    def assert_controlled(self, call, error):
        with self.assertRaises(error) as caught:
            call()
        shown = ''.join(traceback.format_exception(type(caught.exception), caught.exception,
                                                   caught.exception.__traceback__))
        self.assertNotIn(self.secret, shown)
        self.assertIn(self.config_file.name, str(caught.exception))

    def test_readers_raise_a_controlled_error_without_the_value_in_the_chain(self):
        for name, text in self.cases().items():
            with self.subTest(name):
                self.put(text)
                self.assert_controlled(layers.load_machine_config, layers.LayerError)
                self.assert_controlled(lambda: common.read_machine_config_yaml(self.config_file), layers.LayerError)
                self.assert_controlled(dashboard_listen.machine_section, ValueError)
                with mock.patch.dict('os.environ', {'SKILLSYNC_CONFIG': str(self.config_file)}):
                    with self.assertRaises(ValueError) as caught:
                        retro._machine_config()
                self.assertNotIn(self.secret, ''.join(traceback.format_exception(
                    type(caught.exception), caught.exception, caught.exception.__traceback__)))


if __name__ == '__main__':
    unittest.main()
