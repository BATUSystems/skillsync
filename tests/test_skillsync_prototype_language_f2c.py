"""CORE-2400 F2c: the language of `prototype serve` and of the commands of the prototype catalog (Z2, Q6 A, Q13/L1 A, O2 A, K4, K10, K19).

Priority of the language a human reads (stderr of `serve`, the live gallery, prompts): flag `--language` > key `language` of the machine config >
key of the manifest > `pl`. The JSON of every command stays English (`reason`, `errors`, `warnings`); the file of `prototype index` follows the
manifest only (L2 A, K10), so a machine `en` never changes a tracked file. The announcement line `Serwer prototypów: <url> (Ctrl+C kończy)` is read by
programs (port discovery) and is not translated at any setting.
Run: `python3 -m unittest tests.test_skillsync_prototype_language_f2c` (PYTHONPATH=.:tests, SKILLSYNC_CONFIG in a temporary directory).
"""
import http.client
import json
import os
import re
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import prototype as pt  # noqa: E402
from skillsync_workflow import prototype_server as ps  # noqa: E402
from tests.test_skillsync_prototype import CLI, PrototypeFixture  # noqa: E402
from tests.test_skillsync_prototype_accept import CliProject, SECRET_PW, make_project_users  # noqa: E402
import tests.test_skillsync_prototype_accept as accept_module  # noqa: E402  (a module, so that its test classes are not collected here)
from tests.test_skillsync_prototype_server import setUpModule, tearDownModule  # noqa: E402,F401  (strażnik katalogu)
from tests.test_skillsync_prototype_chat_accept import ChatProject  # noqa: E402
from tests.test_skillsync_prototype_question_cli import QA, QuestionCase  # noqa: E402

POLISH_LETTERS = re.compile('[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]')
ANNOUNCE = re.compile(r'^Serwer prototypów: (http://127\.0\.0\.1:(\d+)/) \(Ctrl\+C kończy\)$')
HINT = {'pl': 'Te same prototypy serwuje strona statusu', 'en': 'The status page serves the same prototypes'}
READONLY = {'pl': 'POKAZ tylko do odczytu', 'en': 'READ-ONLY SHOW'}


class LanguageSettings:
    """Machine language in the config of the fixture (the key is removed for `None`) and the manifest language."""

    def setting(self, machine, manifest):
        data = yaml.safe_load(self.machine_config.read_text(encoding='utf-8')) or {}
        data.pop('language', None)
        if machine:
            data['language'] = machine
        self.machine_config.write_text(yaml.safe_dump(data, sort_keys=False), encoding='utf-8')
        os.chmod(self.machine_config, 0o600)
        self.manifest.pop('language', None)
        if manifest:
            self.manifest['language'] = manifest
        self.save()


class ServeProcess(LanguageSettings):
    """A `prototype serve --port 0` child: its stderr lines up to the first line that ends the startup message, and its port."""

    def start(self, *args, until):
        argv = [sys.executable, str(CLI), 'prototype', 'serve', str(self.root), '--port', '0', *args]
        process = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=self.base, env=dict(os.environ))
        self.addCleanup(self.stop, process)
        lines = []

        def reader():
            for line in process.stderr:
                lines.append(line.rstrip('\n'))
                if until in line:
                    break
        thread = threading.Thread(target=reader, daemon=True)
        thread.start()
        thread.join(40)
        self.assertTrue(any(until in line for line in lines), f'no line with {until!r}: {lines}')
        announced = [ANNOUNCE.match(line) for line in lines if line.startswith('Serwer prototypów:')]
        self.assertEqual(len(announced), 1, lines)
        self.assertIsNotNone(announced[0], f'the announcement line changed: {lines}')
        return lines, int(announced[0].group(2))

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=20)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=20)
        for stream in (process.stdout, process.stderr):
            if stream:
                stream.close()

    @staticmethod
    def get(port, path='/'):
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=10)
        try:
            connection.request('GET', path)
            response = connection.getresponse()
            return response.status, response.read().decode('utf-8')
        finally:
            connection.close()


# (flag, machine, manifest, expected language): flag > machine > manifest > pl
SOURCES = (('en', 'pl', 'pl', 'en'), ('pl', 'en', 'en', 'pl'), (None, 'en', 'pl', 'en'), (None, 'pl', 'en', 'pl'),
           (None, None, 'en', 'en'), (None, None, 'pl', 'pl'), (None, None, None, 'pl'), (None, 'en', None, 'en'))


class ServeLanguageTests(ServeProcess, PrototypeFixture):
    def setUp(self):
        super().setUp()
        self.init('demo')
        make_project_users(self.root, [('dev@example.com', 'developer', SECRET_PW)])

    def serve(self, flag, machine, manifest, *args, until):
        self.setting(machine, manifest)
        return self.start(*(['--language', flag] if flag else []), *args, until=until)

    def test_the_startup_hint_and_the_live_gallery_follow_flag_machine_manifest_default(self):
        for flag, machine, manifest, language in SOURCES:
            with self.subTest(flag=flag, machine=machine, manifest=manifest):
                other = 'pl' if language == 'en' else 'en'
                lines, port = self.serve(flag, machine, manifest, until=HINT[language][:20])
                text = '\n'.join(lines)
                self.assertIn(HINT[language], text)
                self.assertNotIn(HINT[other], text)
                if language == 'en':   # the announcement line is the only Polish text of the startup message
                    self.assertNotRegex('\n'.join(line for line in lines if not line.startswith('Serwer prototypów:')), POLISH_LETTERS)
                status, page = self.get(port)
                self.assertEqual(status, 200)
                self.assertIn(f'<html lang="{language}">', page)
                self.assertNotIn(f'<html lang="{other}">', page)

    def test_demo_lines_follow_the_effective_language(self):
        for flag, machine, manifest, language in (('en', 'pl', 'pl', 'en'), (None, 'en', 'pl', 'en'), (None, 'pl', 'en', 'pl'), (None, None, None, 'pl')):
            with self.subTest(flag=flag, machine=machine, manifest=manifest):
                lines, _port = self.serve(flag, machine, manifest, '--demo', '--host', '127.0.0.1', until=READONLY[language])
                text = '\n'.join(lines)
                self.assertIn(READONLY[language], text)
                self.assertNotIn(READONLY['pl' if language == 'en' else 'en'], text)

    def test_the_file_of_index_follows_the_manifest_while_the_live_gallery_follows_the_machine(self):
        """L2 A, K10: `prototype index` writes the same bytes at every machine language (a tracked file); only the live gallery is the machine's."""
        written = {}
        for machine in (None, 'pl', 'en'):
            self.setting(machine, 'pl')
            self.proto('index')
            written[machine] = (self.protos / 'index.html').read_bytes()
        self.assertEqual(len(set(written.values())), 1, 'the generated file does not depend on the language of the machine')
        self.assertIn(b'<html lang="pl">', written['en'])
        lines, port = self.serve(None, 'en', 'pl', until=HINT['en'][:20])
        _status, page = self.get(port)
        self.assertIn('<html lang="en">', page)
        self.assertNotEqual(page.encode('utf-8'), written['en'])
        self.assertEqual((self.protos / 'index.html').read_bytes(), written['en'], 'serve does not touch the file')

    def test_the_announcement_line_is_the_same_bytes_at_every_language(self):
        """The line is read by programs (port discovery): `Serwer prototypów: <url> (Ctrl+C kończy)` at `pl` and at `en`."""
        for flag, machine, manifest, language in SOURCES:
            with self.subTest(flag=flag, machine=machine, manifest=manifest):
                lines, port = self.serve(flag, machine, manifest, until=HINT[language][:20])
                self.assertEqual([line for line in lines if line.startswith('Serwer prototypów:')],
                                 [f'Serwer prototypów: http://127.0.0.1:{port}/ (Ctrl+C kończy)'])
                at = lines.index(f'Serwer prototypów: http://127.0.0.1:{port}/ (Ctrl+C kończy)')
                self.assertEqual(lines[at + 1], f'skillsync:serve url=http://127.0.0.1:{port}/', lines)


class ServeBlockedTests(LanguageSettings, PrototypeFixture):
    """BLOCKED reports of `serve`: JSON, so English at every setting (K19); the human language only decides stderr."""

    def serve_report(self, *args, code=2):
        return self.proto('serve', *args, code=code)

    def test_a_bad_language_flag_is_blocked_with_an_english_reason_before_anything_starts(self):
        self.init('demo')
        make_project_users(self.root, [('dev@example.com', 'developer', SECRET_PW)])
        for machine, manifest in ((None, None), ('pl', 'pl'), ('en', 'pl')):
            for value in ('de', 'PL', '', 'en '):
                with self.subTest(machine=machine, manifest=manifest, value=value):
                    self.setting(machine, manifest)
                    report = self.serve_report('--port', '0', '--language', value)
                    self.assertEqual(report['status'], 'BLOCKED')
                    self.assertIn('--language must be one of pl, en', report['reason'])
                    self.assertNotRegex(report['reason'], POLISH_LETTERS)

    def test_a_good_flag_is_not_refused_by_the_flag_check(self):
        """Control of the test above: the same command with a supported value is refused for another reason (the missing users file), not the flag."""
        self.init('demo')
        for value in ('pl', 'en'):
            report = self.serve_report('--port', '0', '--language', value)
            self.assertEqual(report['status'], 'BLOCKED')
            self.assertNotIn('--language must be', report['reason'] + ' '.join(report.get('errors', [])))
            self.assertEqual(report['reason'], 'serve refused to start')

    def test_the_startup_errors_are_english_whatever_the_human_language_is(self):
        """`StartupError.errors` (here: the users file lies inside the served directory) are JSON text: English at `pl`, `en` and flag `pl`."""
        self.init('demo')
        reports = {}
        for flag, machine, manifest in ((None, None, None), (None, 'pl', 'pl'), (None, 'en', 'pl'), ('pl', 'en', 'en'), ('en', 'pl', 'pl')):
            with self.subTest(flag=flag, machine=machine, manifest=manifest):
                self.setting(machine, manifest)
                report = self.serve_report('--port', '0', '--users', 'docs/prototypes/u.json', *(['--language', flag] if flag else []))
                self.assertEqual(report['reason'], 'serve refused to start')
                text = ' '.join(report['errors'])
                self.assertIn('the users file is inside the served directory', text)
                self.assertNotRegex(text, POLISH_LETTERS)
                reports[(flag, machine, manifest)] = report
        self.assertEqual(len({json.dumps(report, sort_keys=True) for report in reports.values()}), 1, 'the JSON does not depend on the language')

    def test_demo_and_login_to_view_reason_is_english(self):
        self.init('demo')
        for machine, manifest in ((None, None), ('en', 'pl'), ('pl', 'en')):
            with self.subTest(machine=machine, manifest=manifest):
                self.setting(machine, manifest)
                report = self.serve_report('--demo', '--login-to-view', '--port', '0')
                self.assertIn('contradict each other', report['reason'])


@unittest.skipUnless(accept_module.POSIX, 'the TTY tests need a POSIX pseudo-terminal')
class ServerErrorReasonTests(LanguageSettings, CliProject):
    """`_server_blocked`: the `reason` of a `PrototypeServerError` is built from the catalog of the engine in the process language at the raise;
    the JSON text is English whatever the machine and the manifest say."""

    run_on_tty = accept_module.AcceptCliTests.run_on_tty   # a terminal is needed: the writing check comes only after the `tty_required` check

    def argv(self, *args):
        return [sys.executable, str(CLI), 'prototype', 'accept', str(self.root), *args, '--json']

    def env(self, machine_language=None):
        return dict(os.environ)   # the fixture points SKILLSYNC_CONFIG at its own machine config

    def setUp(self):
        super().setUp()
        make_project_users(self.root, [('celina@example.com', 'acceptor', SECRET_PW)])
        self.outputs = []

    def accept_report(self):
        ps.write_writing(str(self.proto_dir('alpha')), int(time.time() * 1000), 900, 'zz-writer')
        _code, report, _terminal = self.run_on_tty('alpha', '--all', '--by', 'celina@example.com')
        return report

    def test_the_reason_of_a_server_error_is_english_at_every_setting(self):
        for machine, manifest in ((None, None), ('pl', 'pl'), ('en', 'pl'), ('pl', 'en'), ('en', None)):
            with self.subTest(machine=machine, manifest=manifest):
                self.setting(machine, manifest)
                report = self.accept_report()
                self.assertEqual((report['status'], report['error']), ('BLOCKED', 'writing_in_progress'), report)
                self.assertTrue(report['reason'].startswith('writing_in_progress: The agent is still writing the screens'), report['reason'])
                self.assertNotRegex(report['reason'], POLISH_LETTERS)
                self.assertNotIn('zz-writer', json.dumps(report))


class JsonLanguageWrapperTests(unittest.TestCase):
    """`_json_language`: the engine runs in `en` for the command and gets its language back, also after an exception."""

    def setUp(self):
        self.before = ps.get_language()
        self.addCleanup(ps.set_language, self.before)

    def run_with(self, handler, start):
        ps.set_language(start)
        seen = []

        def inner(args):
            seen.append(ps.get_language())
            return handler(args)
        return seen, pt._json_language(inner)

    def test_the_engine_speaks_english_during_the_command_and_gets_its_language_back(self):
        for start in ('pl', 'en'):
            with self.subTest(start=start):
                seen, wrapped = self.run_with(lambda args: 7, start)
                self.assertEqual(wrapped(None), 7)
                self.assertEqual(seen, ['en'])
                self.assertEqual(ps.get_language(), start)

    def test_the_language_is_restored_after_an_exception(self):
        def fail(args):
            raise RuntimeError('boom')
        seen, wrapped = self.run_with(fail, 'pl')
        with self.assertRaises(RuntimeError):
            wrapped(None)
        self.assertEqual((seen, ps.get_language()), (['en'], 'pl'))


# O2 A (R3-5, K10, L2 A): what the author types or pastes (the `line` of the chat offer, `specLine`, `answerLine`) is in the effective language
# of the machine: key of the machine > key of the manifest > `pl`, without a flag. (machine, manifest) -> language of the typed text:
TYPED = tuple((machine, manifest, machine or manifest or 'pl') for machine in (None, 'pl', 'en') for manifest in (None, 'pl', 'en'))


class TypedLineLanguageTests(LanguageSettings, ChatProject):
    """The `line` of `accept --offer` and its check by `accept --chat`."""

    def test_the_offer_line_is_in_the_effective_language_of_the_machine(self):
        seen = set()
        for machine, manifest, language in TYPED:
            with self.subTest(machine=machine, manifest=manifest):
                self.setting(machine, manifest)
                line = self.offer('alpha')['line']
                words = line.split(' ')
                expected = ('AKCEPTUJĘ', 'wszystkie') if language == 'pl' else ('ACCEPT', 'all')
                self.assertEqual((words[0], words[-1]), expected, line)
                seen.add(words[0])
        self.assertEqual(seen, {'AKCEPTUJĘ', 'ACCEPT'}, 'control: the matrix really produces both languages')

    def test_the_offer_line_for_screens_starts_with_the_word_of_the_effective_language(self):
        seen = set()
        for machine, manifest, language in TYPED:
            with self.subTest(machine=machine, manifest=manifest):
                self.setting(machine, manifest)
                line = self.offer('alpha', 's3')['line']
                words = line.split(' ')
                self.assertEqual((words[0], words[-1]), ('AKCEPTUJĘ' if language == 'pl' else 'ACCEPT', 's3'), line)
                seen.add(words[0])
        self.assertEqual(seen, {'AKCEPTUJĘ', 'ACCEPT'}, 'control: the matrix really produces both languages')

    def test_the_line_in_either_language_is_accepted_whatever_the_machine_and_the_manifest_say(self):
        """The verifier reads both languages: the English line at manifest `pl` (machine `en`) is accepted, also after the machine changed."""
        self.setting('en', 'pl')
        english = self.offer('alpha')['line']
        self.assertTrue(english.startswith('ACCEPT '), english)
        self.setting('pl', 'pl')
        report = self.chat(english)
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual(len(self.accepts()), 1)
        # the other way round: a Polish line made at machine `pl`, checked at machine `en` with manifest `en`
        self.setting('pl', 'pl')
        polish = self.offer('beta')['line']
        self.assertTrue(polish.startswith('AKCEPTUJĘ '), polish)
        self.setting('en', 'en')
        report = self.chat(polish)
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual(len(self.accepts('beta')), 1)

    def test_a_wrong_code_is_refused_in_both_languages(self):
        """Control that the check can fail: the same line with a changed code is refused, so the PASS above is not vacuous."""
        for machine in ('pl', 'en'):
            with self.subTest(machine=machine):
                self.setting(machine, None)
                words = self.offer('alpha')['line'].split(' ')
                prefix, tag = words[3].split('-')
                words[3] = ('0' if not prefix.startswith('0') else '1') * len(prefix) + '-' + tag
                report = self.chat(' '.join(words))
                self.assertEqual(report['status'], 'BLOCKED', report)
                self.assertEqual(self.accepts(), [])


class TypedQuestionLinesTests(LanguageSettings, QuestionCase):
    """`specLine` (add, withdraw) and `answerLine` (show, wait) of `prototype question`."""

    TOKENS = {'pl': ('[ZAŁOŻENIE]', '[EKSPERT]', 'ekspert:'), 'en': ('[ASSUMPTION]', '[EXPERT]', 'expert:')}

    def test_spec_line_follows_the_effective_language(self):
        seen = set()
        for number, (machine, manifest, language) in enumerate(TYPED, 1):
            with self.subTest(machine=machine, manifest=manifest):
                self.setting(machine, manifest)
                qid = 'qn-%012x' % number
                line = self.add(qid=qid)['specLine']
                assumption, _expert, ref = self.TOKENS[language]
                self.assertIn(assumption, line)
                self.assertIn(f'({ref} {qid})', line)
                self.assertNotIn(self.TOKENS['en' if language == 'pl' else 'pl'][0], line)
                seen.add(language)
        self.assertEqual(seen, {'pl', 'en'})

    def test_answer_line_of_show_and_wait_follows_the_effective_language(self):
        self.users(('ewa.ekspert@example.com', ['expert'], None))
        self.add()
        self.answer()
        seen = set()
        for machine, manifest, language in TYPED:
            with self.subTest(machine=machine, manifest=manifest):
                self.setting(machine, manifest)
                _assumption, expert, ref = self.TOKENS[language]
                shown = self.q('show', QA)['answerLine']
                waited = self.q('wait', QA, '--timeout', '0', '--interval', '0.2')['answerLine']
                for line in (shown, waited):
                    self.assertIn(expert, line)
                    self.assertIn(f'({ref} {QA})', line)
                    self.assertNotIn(self.TOKENS['en' if language == 'pl' else 'pl'][1], line)
                self.assertEqual(shown, waited)
                seen.add(language)
        self.assertEqual(seen, {'pl', 'en'})

    def test_withdraw_spec_line_follows_the_effective_language(self):
        self.add()
        self.setting('en', 'pl')
        line = self.q('withdraw', QA)['specLine']
        self.assertIn('[ASSUMPTION]', line)
        self.assertNotIn('[ZAŁOŻENIE]', line)

    def test_the_english_row_is_read_back_by_the_record_check(self):
        """The reader takes both languages: a row of `answerLine` made at machine `en` and manifest `pl` passes `question record`."""
        self.users(('ewa.ekspert@example.com', ['expert'], None))
        self.add()
        self.answer()
        self.setting('en', 'pl')
        line = self.q('show', QA)['answerLine']
        self.assertIn('[EXPERT]', line)
        path = self.root / 'docs' / 'specs' / 'faktury.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(line + '\n', encoding='utf-8')
        self.assertEqual(self.q('record', QA, '--spec', 'docs/specs/faktury.md', '--line', 1)['status'], 'PASS')


class IndexFileIsLanguageIndependentTests(LanguageSettings, PrototypeFixture):
    """K10, L2 A: `prototype index` and its `<html lang>` follow the manifest only; the machine language does not move a byte."""

    def test_the_file_and_its_lang_follow_the_manifest_alone(self):
        self.init('demo')
        for manifest in (None, 'pl', 'en'):
            written = {}
            for machine in (None, 'pl', 'en'):
                self.setting(machine, manifest)
                self.proto('index')
                written[machine] = (self.protos / 'index.html').read_bytes()
            with self.subTest(manifest=manifest):
                self.assertEqual(len(set(written.values())), 1, 'the generated file does not depend on the language of the machine')
                self.assertIn(f'<html lang="{manifest or "pl"}">'.encode(), written['en'])
        # control: the manifest does change the file (the comparison above can fail)
        self.setting(None, 'pl')
        self.proto('index')
        polish = (self.protos / 'index.html').read_bytes()
        self.setting(None, 'en')
        self.proto('index')
        self.assertNotEqual(polish, (self.protos / 'index.html').read_bytes())


    def test_lang_of_a_new_prototype_is_the_language_of_the_machine(self):
        """K10, Q4 A: `<html lang>` of a new prototype is written once at create in the typed language (machine key, else the manifest, else `pl`);
        the gallery file (`prototype index`) stays the manifest's and is the same bytes at every machine setting."""
        seen = set()
        for machine, manifest, language in TYPED:
            slug = f'p-{machine or "x"}-{manifest or "x"}'
            with self.subTest(machine=machine, manifest=manifest):
                self.setting(machine, manifest)
                self.init(slug)
                html = (self.protos / slug / 'index.html').read_text(encoding='utf-8')
                self.assertIn(f'<html lang="{language}"', html)
                seen.add(language)
        self.assertEqual(seen, {'pl', 'en'}, 'control: the matrix really produces both languages')

    def test_prototype_index_stays_byte_for_byte_with_prototypes_created_at_any_machine_language(self):
        self.init('base')
        for manifest in (None, 'pl', 'en'):
            written = {}
            for machine in (None, 'pl', 'en'):
                self.setting(machine, manifest)
                self.init(f'q-{machine or "x"}-{manifest or "x"}')
            for machine in (None, 'pl', 'en'):
                self.setting(machine, manifest)
                self.proto('index')
                written[machine] = (self.protos / 'index.html').read_bytes()
            with self.subTest(manifest=manifest):
                self.assertEqual(len(set(written.values())), 1)
                self.assertIn(f'<html lang="{manifest or "pl"}">'.encode(), written['en'])


if __name__ == '__main__':
    unittest.main()
