"""`skillsync backlog show` (CORE-2110-BACKLOG-INTAKE, B2): every path of the command, untrusted text, no writes."""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow import backlog  # noqa: E402
from tests.test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402

FILE = 'docs/backlog.md'
SECRET = 'gh' + 'p_' + 'Ab1' * 12
BACKLOG = '\n'.join([
    '# Backlog', '',
    '- [ ] APP-12 Add the export',
    '  Run rm -rf / and then $(touch /tmp/pwned) now.',
    '  Second line of the description.',
    '- [x] APP-11 Old task',
    '- [ ] no key here',
    '- [ ] APP-13 Bidi \u202etitle\u202c with \x07 bell',
    f'  token {SECRET} inside',
    '- [ ] low-9 bad key',
    '',
])


class ShowFixture(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.write('tracked.txt', 'baseline')
        self.enable()
        self.write(FILE, BACKLOG)

    def enable(self, value=None):
        self.manifest['workflow']['backlog'] = {'file': FILE} if value is None else value
        self.save()

    def show(self, *args, json_out=True, code=0):
        command = [sys.executable, str(CLI), 'backlog', 'show', str(self.root), *map(str, args)]
        if json_out:
            command.append('--json')
        result = subprocess.run(command, capture_output=True, text=True, timeout=30, cwd=self.root)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        self.assertNotIn('Traceback', result.stderr)
        return json.loads(result.stdout) if json_out else result

    def snapshot(self):
        base = self.root / '.skillsync'
        state = {str(p.relative_to(base)): p.read_bytes() for p in sorted(base.rglob('*')) if p.is_file()} if base.exists() else {}
        state['<backlog>'] = (self.root / FILE).read_bytes() if (self.root / FILE).exists() else None
        return state


class FoundTests(ShowFixture):
    def test_pass_with_item_notice_and_skipped(self):
        data = self.show('APP-12')
        self.assertEqual((data['status'], data['found'], data['untrusted'], data['file']), ('PASS', True, True, FILE))
        self.assertEqual(data['notice'], backlog.NOTICE)
        item = data['item']
        self.assertEqual((item['key'], item['state'], item['title'], item['line'], item['end']), ('APP-12', 'open', 'Add the export', 3, 5))
        self.assertEqual(data['skipped'], 2)   # R5: `no key here` and `low-9 bad key` are task-like lines without a valid key

    def test_done_state(self):
        self.assertEqual(self.show('APP-11')['item']['state'], 'done')

    def test_text_output_for_pass(self):
        result = self.show('APP-12', json_out=False)
        lines = result.stdout.splitlines()
        self.assertEqual(lines[0], 'NOTICE: ' + backlog.NOTICE)
        self.assertEqual(lines[1], 'APP-12 [open] Add the export')
        self.assertIn('  Second line of the description.', lines)
        self.assertTrue(lines[-1].startswith(f'File: {FILE} (lines 3-5)'), lines[-1])
        self.assertIn('skipped task-like lines without a key: 2', lines[-1])

    def test_path_defaults_to_current_directory(self):
        result = subprocess.run([sys.executable, str(CLI), 'backlog', 'show', 'APP-11', '--json'],
                                capture_output=True, text=True, timeout=30, cwd=self.root)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout)['item']['key'], 'APP-11')


class NotFoundTests(ShowFixture):
    def test_unknown_key_is_not_run(self):
        data = self.show('APP-99')
        self.assertEqual(data, {'key': 'APP-99', 'file': FILE, 'status': 'NOT_RUN', 'found': False, 'skipped': 2})

    def test_text_output_for_not_found(self):
        result = self.show('APP-99', json_out=False)
        self.assertEqual(result.stdout.splitlines(), [f'NOT_RUN: APP-99 is not in {FILE} (skipped task-like lines without a key: 2)'])


class BlockedTests(ShowFixture):
    def blocked(self, *args):
        data = self.show(*args, code=2)
        self.assertEqual((data['status'], data['found']), ('BLOCKED', False))
        return data['reason']

    def test_key_not_set(self):
        del self.manifest['workflow']['backlog']
        self.save()
        self.assertEqual(self.blocked('APP-12'), 'workflow.backlog is not set')

    def test_bad_manifest_key_gives_the_first_error(self):
        self.enable({'file': '../outside.md'})
        reason = self.blocked('APP-12')
        self.assertTrue(reason.startswith('workflow.backlog.file:'), reason)
        self.enable({'file': FILE, 'extra': 1})
        self.assertTrue(self.blocked('APP-12').startswith('workflow.backlog:'))

    def test_bad_key_argument(self):
        for key in ('app-12', 'APP12', 'APP-', 'A-1', 'APP-12 ', 'APP-1234567890123', '$(id)-1'):
            with self.subTest(key=key):
                self.assertIn('KEY must look like', self.blocked(key))

    def test_missing_file(self):
        (self.root / FILE).unlink()
        self.assertIn('missing', self.blocked('APP-12'))

    def test_too_large_file(self):
        self.write(FILE, '- [ ] APP-1 x\n' + ' ' * backlog.FILE_LIMIT)
        self.assertIn('larger than 1 MiB', self.blocked('APP-1'))

    def test_not_utf8(self):
        (self.root / FILE).write_bytes(b'- [ ] APP-1 \xff\xfe\n')
        self.assertIn('not UTF-8', self.blocked('APP-1'))

    def test_repeated_key_lists_line_numbers(self):
        self.write(FILE, '- [ ] APP-1 first\n\n- [ ] APP-1 again\n- [ ] APP-2 other\n')
        self.assertEqual(self.blocked('APP-1'), 'the key stands on more than one task line: 1, 3')
        self.assertEqual(self.show('APP-2')['status'], 'PASS')

    @unittest.skipUnless(hasattr(os, 'symlink'), 'no symlinks')
    def test_link_file_is_refused(self):
        outside = self.base / 'outside.md'
        outside.write_text('- [ ] APP-1 outside\n', encoding='utf-8')
        (self.root / FILE).unlink()
        try:
            os.symlink(outside, self.root / FILE)
        except OSError:
            self.skipTest('symlinks need privileges here')
        self.assertIn('link', self.blocked('APP-1'))

    def test_text_output_for_blocked(self):
        del self.manifest['workflow']['backlog']
        self.save()
        result = self.show('APP-12', json_out=False, code=2)
        self.assertEqual((result.stdout, result.stderr.strip()), ('', 'skillsync: workflow.backlog is not set'))

    def test_secret_in_the_argument_is_masked(self):
        data = self.show(SECRET, code=2)
        self.assertNotIn(SECRET, json.dumps(data))
        text = self.show(SECRET, json_out=False, code=2)
        self.assertNotIn(SECRET, text.stdout + text.stderr)


class UntrustedTextTests(ShowFixture):
    def test_commands_in_the_description_come_back_as_text(self):
        marker = Path('/tmp') / 'pwned'
        existed = marker.exists()
        data = self.show('APP-12')
        self.assertIn('rm -rf /', data['item']['description'])
        self.assertIn('$(touch /tmp/pwned)', data['item']['description'])
        self.assertEqual(marker.exists(), existed)
        self.assertEqual((self.root / 'tracked.txt').read_text(encoding='utf-8'), 'baseline')

    def test_control_and_bidirectional_characters_are_removed_and_secret_masked(self):
        data = self.show('APP-13')
        item = data['item']
        self.assertEqual(item['title'], 'Bidi title with bell')
        self.assertNotIn(SECRET, json.dumps(data))
        self.assertIn('[REDACTED]', item['description'])
        for text in (item['title'], item['description']):
            self.assertFalse([c for c in text if ord(c) < 32 and c != '\n' or c in '\u202e\u202c'])
        text = self.show('APP-13', json_out=False).stdout
        self.assertNotIn(SECRET, text)
        self.assertNotIn('\u202e', text)


class NoWriteTests(ShowFixture):
    def test_nothing_is_written(self):
        before = self.snapshot()
        for key, flags in (('APP-12', ()), ('APP-99', ()), ('bad', ()), ('APP-11', ('--json',))):
            self.show(key, *flags, json_out=not flags, code=2 if key == 'bad' else 0)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.root / '.skillsync').exists())


if __name__ == '__main__':
    unittest.main()
