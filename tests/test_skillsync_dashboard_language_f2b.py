"""CORE-2400 F2b: język serwera dashboardu (flaga `--language`, klucz maszyny, manifest), niezależne testy.

Kryteria: K1 (macierz źródeł dla `dashboard show --json`, wyjątek O1 A), K2 (strona `pl` bajt w bajt), K4 i R3-2 (odpowiedź HTTP `error` w języku
serwera, nie manifestu), flaga `--language` w `serve --detach` (argv dziecka) i `invalid_language`, `ServerLanguage`/`server_language` (config czytany raz),
R6 (zgoda HTTP `Board.approve`: Status i `approvals.jsonl` bajt w bajt jak przy `pl`, `next` w języku serwera), parytet flag `attach`.
Każdy test negatywny ma kontrolę: ta sama asercja na podłożonym błędzie musi paść.
Uruchomienie: PYTHONPATH=.:tests SKILLSYNC_CONFIG=<tmp>/config.yaml SKILLSYNC_FORBID_REAL_CONFIG=1 python3 -m unittest tests.test_skillsync_dashboard_language_f2b
"""
from __future__ import annotations

import argparse
import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from layers_helpers import guard_real_state  # noqa: E402
import tmp_paths  # noqa: E402
from serve_start import bind_free, start_serve  # noqa: E402
from skillsync_workflow import i18n, status as status_core  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard, detach, http as srv, token as dashboard_token
from tests import test_skillsync_dashboard_detach as detach_tests  # noqa: E402  (moduł, nie klasy: bez dublowania testów)
from tests.test_skillsync_dashboard_server import ASSETS, DESCRIPTIONS, free_port, make_project  # noqa: E402

CLI = ROOT / 'skillsync'
POLISH = re.compile('[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]')
SPEC_REL = 'docs/specs/2026-01-10-widget.md'
RUN = 'R-1'
SPEC = '# Spec: Widget export\n\nStatus: draft (waiting for GO plan)\nDate: 2026-01-10\nRun: R-1\n'
CHECKPOINTS = 'RUN=2026-01-10T09:00:00Z\n- 09:05 spec ready; waiting: GO plan\n'
EN_SENTENCE = 'Read the spec and approve "GO plan" with the button or type it in the session.'


class Machine(unittest.TestCase):
    """Projekt tymczasowy, config maszyny w katalogu tymczasowym (SKILLSYNC_CONFIG), pomocnik ustawień: klucz maszyny i manifestu."""

    def setUp(self):
        guard_real_state(self)
        self.tmp = tempfile.TemporaryDirectory(prefix='skillsync-f2b-')
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name).resolve()
        self.config = self.base / 'config.yaml'
        self.config.write_text('{}\n', encoding='utf-8')
        os.chmod(self.config, 0o600)
        patcher = mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(self.config)})
        patcher.start()
        self.addCleanup(patcher.stop)
        self.root = self.project('proj')

    def project(self, name, manifest=None, machine=None, spec=SPEC):
        root = tmp_paths.child(self.base, name)
        (root / 'docs' / 'specs').mkdir(parents=True, exist_ok=True)
        (root / '.skillsync' / 'runs' / RUN).mkdir(parents=True, exist_ok=True)
        (root / '.github').mkdir(exist_ok=True)
        (root / SPEC_REL).write_text(spec, encoding='utf-8', newline='')
        (root / '.skillsync' / 'runs' / RUN / 'checkpoints.md').write_text(CHECKPOINTS, encoding='utf-8')
        self.set_languages(root, manifest, machine)
        return root

    def set_languages(self, root, manifest, machine):
        (root / '.github' / '.skillsync.yaml').write_text(f'language: {manifest}\n' if manifest else 'skills: []\n', encoding='utf-8')
        self.config.write_text(f'language: {machine}\n' if machine else '{}\n', encoding='utf-8')
        os.chmod(self.config, 0o600)


# ---------------------------------------------------------------------------------------------------------------------------- K1: show --json

# (flaga, klucz maszyny, manifest) -> oczekiwany język i źródło. Kolejność: flaga > klucz maszyny > manifest > domyślny `pl`.
SHOW_MATRIX = (
    ((None, None, None), 'pl', 'default'),
    ((None, None, 'pl'), 'pl', 'manifest'),
    ((None, None, 'en'), 'en', 'manifest'),
    ((None, 'pl', 'en'), 'pl', 'machine'),
    ((None, 'en', 'pl'), 'en', 'machine'),
    ((None, 'en', None), 'en', 'machine'),
    (('pl', 'en', 'en'), 'pl', 'flag'),
    (('en', 'pl', 'pl'), 'en', 'flag'),
    (('en', None, None), 'en', 'flag'),
    (('pl', None, 'en'), 'pl', 'flag'),
)


class ShowSourceMatrix(Machine):
    def show(self, flag, machine, manifest):
        self.set_languages(self.root, manifest, machine)
        command = [sys.executable, str(CLI), 'dashboard', 'show', str(self.root), *(['--language', flag] if flag else [])]
        done = subprocess.run(command, capture_output=True, text=True, encoding='utf-8', timeout=120,
                              env={**os.environ, 'SKILLSYNC_NO_COMPLETION': '1', 'SKILLSYNC_FORBID_REAL_CONFIG': '1'})
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def check(self, flag, machine, manifest, expected):
        data = self.show(flag, machine, manifest)
        self.assertEqual(data['lang'], expected)
        if expected == 'pl':
            self.assertNotIn('texts', data)   # strona `pl` nie dostaje katalogu (K2)
        else:
            self.assertEqual(data['texts'], i18n.catalog_for_client('en'))
        sentence = data['waiting'][0]['action']   # zdanie statusu (O1 A) w języku efektywnym
        self.assertEqual(sentence, i18n.t(expected, 'srv.wait.goPlan'))
        if expected == 'en':
            self.assertEqual(sentence, EN_SENTENCE)
            self.assertIsNone(POLISH.search(json.dumps({k: v for k, v in data.items() if k not in ('docs',)}, ensure_ascii=False)), 'polskie znaki w wyniku en')
        else:
            self.assertNotEqual(sentence, EN_SENTENCE)
        return data

    def test_every_source_gives_its_language_with_texts_and_status_sentences(self):
        for (flag, machine, manifest), expected, _source in SHOW_MATRIX:
            with self.subTest(flag=flag, machine=machine, manifest=manifest):
                self.check(flag, machine, manifest, expected)

    # Jawna lista wyjątków O1 A (ścieżki, `*` = dowolny indeks listy): język, katalog tekstów i zdania statusu dla człowieka. Reszta musi być równa.
    EXCEPTIONS = ('lang', 'texts', 'waiting/*/action', 'waiting/*/who/label', 'acts/*/name', 'acts/*/detail', 'acts/*/stages/*/label',
                  'acts/*/stages/*/tip', 'delivery/words/*/tip', 'docs/*/label')
    VOLATILE = ('generatedAt',)   # znacznik czasu budowy odpowiedzi (sekundy), nie zależy od języka, tylko od chwili dwóch uruchomień

    @classmethod
    def excepted(cls, path):
        parts = path.split('/')
        return any(len(pattern.split('/')) == len(parts) and all(w in ('*', p) for w, p in zip(pattern.split('/'), parts))
                   for pattern in cls.EXCEPTIONS + cls.VOLATILE)

    @classmethod
    def strip_exceptions(cls, value, path=''):
        """Kopia JSON bez pól z listy `EXCEPTIONS`."""
        if isinstance(value, dict):
            return {k: cls.strip_exceptions(v, f'{path}/{k}'.lstrip('/')) for k, v in value.items() if not cls.excepted(f'{path}/{k}'.lstrip('/'))}
        if isinstance(value, list):
            return [cls.strip_exceptions(v, f'{path}/*'.lstrip('/')) for v in value]
        return value

    @classmethod
    def differing(cls, a, b, path=''):
        """Ścieżki (z `*` za indeksy), pod którymi dwa JSON-y się różnią."""
        if isinstance(a, dict) and isinstance(b, dict):
            return {p for k in a.keys() | b.keys() for p in cls.differing(a.get(k), b.get(k), f'{path}/{k}'.lstrip('/'))}
        if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
            return {p for x, y in zip(a, b) for p in cls.differing(x, y, f'{path}/*'.lstrip('/'))}
        return set() if a == b else {path}

    def test_json_fields_other_than_the_exceptions_do_not_depend_on_the_language(self):
        """O1 A: po usunięciu jawnej listy wyjątków (`lang`, `texts`, zdania statusu) całe JSON-y `pl` i `en` są równe."""
        pl, en = self.show(None, None, None), self.show('en', None, None)
        self.assertEqual((pl['lang'], en['lang']), ('pl', 'en'))
        self.assertNotEqual(pl['waiting'][0]['action'], en['waiting'][0]['action'])   # wyjątek istnieje naprawdę
        self.assertEqual(self.strip_exceptions(pl), self.strip_exceptions(en))
        self.assertTrue(pl['approvals']['actions'])   # porównanie nie jest puste
        self.assertTrue(all(self.excepted(path) for path in self.differing(pl, en)), self.differing(pl, en))   # każda różnica jest na liście
        self.assertEqual({p for p in self.differing(pl, en) if not p.endswith(('label', 'tip', 'detail', 'name', 'action', 'generatedAt'))}, {'lang', 'texts'})

    def test_negative_control_a_field_that_depends_on_the_language_is_caught(self):
        pl, en = self.show(None, None, None), self.show('en', None, None)
        en['approvals']['actions'][0]['state'] = 'changed'   # podłożona różnica poza listą wyjątków
        with self.assertRaises(AssertionError):
            self.assertEqual(self.strip_exceptions(pl), self.strip_exceptions(en))

    def test_negative_control_a_wrong_expectation_fails(self):
        with self.assertRaises(AssertionError):
            self.check(None, 'en', 'pl', 'pl')   # maszyna `en` wygrywa z manifestem `pl`: oczekiwanie `pl` musi paść
        with self.assertRaises(AssertionError):
            self.check('pl', 'en', 'en', 'en')   # flaga `pl` wygrywa z maszyną

    def test_bad_flag_is_blocked_with_exit_2(self):
        for command in (['show', str(self.root), '--language', 'de'], ['show', str(self.root), '--language', 'EN']):
            done = subprocess.run([sys.executable, str(CLI), 'dashboard', *command], capture_output=True, text=True, encoding='utf-8', timeout=120,
                                  env={**os.environ, 'SKILLSYNC_NO_COMPLETION': '1'})
            with self.subTest(command=command):
                self.assertEqual(done.returncode, 2)
                self.assertEqual(json.loads(done.stdout)['status'], 'BLOCKED')


class InvalidLanguageIsBlocked(Machine):
    def run_cli(self, *argv):
        done = subprocess.run([sys.executable, str(CLI), 'dashboard', *argv], capture_output=True, text=True, encoding='utf-8', timeout=120,
                              env={**os.environ, 'SKILLSYNC_NO_COMPLETION': '1'})
        return done.returncode, done.stdout, done.stderr

    def test_detach_url_and_stop_report_invalid_language_in_english_json(self):
        for argv in (('serve', str(self.root), '--detach', '--language', 'de', '--json'), ('url', str(self.root), '--language', 'de', '--json'),
                     ('stop', str(self.root), '--language', 'de', '--json', '--dry-run')):
            with self.subTest(command=argv[0]):
                code, out, _err = self.run_cli(*argv)
                self.assertEqual(code, 2)
                report = json.loads(out)
                self.assertEqual((report['status'], report['code']), ('BLOCKED', 'invalid_language'))
                self.assertIsNone(POLISH.search(report['reason']))
                self.assertIn("'de'", report['reason'])

    def test_text_mode_names_the_code_on_stderr_and_starts_nothing(self):
        self.set_languages(self.root, 'pl', 'pl')   # nawet przy maszynie pl wiersz błędu flagi jest angielski (żaden język nie jest jeszcze ustalony)
        code, out, err = self.run_cli('serve', str(self.root), '--detach', '--language', 'de')
        self.assertEqual((code, out), (2, ''))
        self.assertIn('invalid_language', err)
        self.assertIsNone(POLISH.search(err))

    def test_foreground_serve_with_a_bad_flag_is_blocked_with_the_code_before_it_binds(self):
        """F2b-2/3: jak `url`/`stop`/`serve --detach`: BLOCKED, `schema`, `code: invalid_language`, powód po angielsku z nazwą flagi."""
        self.set_languages(self.root, 'pl', 'pl')   # nawet przy maszynie `pl` powód jest angielski
        code, out, err = self.run_cli('serve', str(self.root), '--language', 'de', '--json')
        self.assertEqual(code, 2)
        report = json.loads(out)
        self.assertEqual((report['schema'], report['status'], report['code']), (1, 'BLOCKED', 'invalid_language'))
        self.assertIn('--language', report['reason'])
        self.assertIn("'de'", report['reason'])
        self.assertIsNone(POLISH.search(report['reason']))
        code, out, err = self.run_cli('serve', str(self.root), '--language', 'de')   # bez --json: kod i angielski wiersz na stderr, stdout pusty
        self.assertEqual((code, out), (2, ''))
        self.assertIn('invalid_language', err)
        self.assertIn('--language', err)
        self.assertIsNone(POLISH.search(err))

    def test_negative_control_foreground_serve_with_a_good_flag_gets_no_invalid_language(self):
        missing = self.base / 'no-such-project'   # dobra flaga i brak projektu: BLOCKED z innego powodu, nic nie wiąże portu
        code, out, _err = self.run_cli('serve', str(missing), '--language', 'en', '--json')
        report = json.loads(out)
        self.assertEqual((code, report['status']), (2, 'BLOCKED'))
        self.assertNotEqual(report.get('code'), 'invalid_language', report)
        self.assertNotIn('--language', report['reason'])

    def test_negative_control_a_good_flag_is_not_blocked(self):
        code, out, _err = self.run_cli('url', str(self.root), '--language', 'en', '--json')
        report = json.loads(out)
        self.assertNotEqual(report.get('code'), 'invalid_language', report)   # brak serwera: BLOCKED z innego powodu albo PASS, nigdy `invalid_language`


# ---------------------------------------------------------------------------------------------------------------------------- argv dziecka (detach)

class FlagReachesTheDetachedChild(detach_tests.MachineCase):
    def parse(self, *argv):
        parser = argparse.ArgumentParser(prog='skillsync')
        dashboard.register(parser.add_subparsers(dest='command', required=True))
        return parser.parse_args(['dashboard', *argv])

    def started_command(self, *extra):
        commands = []

        def popen(command, **options):
            commands.append(list(command))
            raise OSError('stop here: the command is what is under test')

        code, out, _err = self.run_detached(*extra, popen=popen)
        self.assertEqual(code, 2, out)
        self.assertEqual(len(commands), 1, 'the child must have been started once')
        return commands[0]

    def test_the_flag_goes_to_the_server_through_argv_without_detach(self):
        for flag in ('en', 'pl'):
            with self.subTest(flag=flag):
                command = self.started_command('--language', flag)
                self.assertEqual(command[command.index('--language') + 1], flag)
                self.assertEqual(command.count('--language'), 1)
                self.assertNotIn('--detach', command)

    def test_the_child_command_keeps_language_and_order_of_other_flags(self):
        script = str(ROOT / 'skillsync')
        command = detach.child_command([script, 'dashboard', 'serve', 'dir', '--language', 'en', '--detach', '--port', '5171'], executable='PY')
        self.assertEqual(command, ['PY', script, 'dashboard', 'serve', 'dir', '--language', 'en', '--port', '5171'])

    def test_negative_control_without_the_flag_the_child_has_none(self):
        command = self.started_command()
        self.assertNotIn('--language', command)   # bez flagi dziecko ma klucz maszyny, nie podłożony język

    def test_a_bad_flag_starts_no_child(self):
        started = []
        out, err = io.StringIO(), io.StringIO()
        argv = ['dashboard', 'serve', str(self.project), '--language', 'de', '--json', '--detach']
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = detach.serve_detached(self.parse(*argv[1:]), argv=[str(CLI), *argv], popen=lambda *a, **k: started.append(a), timeout=1.0)
        self.assertEqual((code, started), (2, []))
        self.assertEqual(json.loads(out.getvalue())['code'], 'invalid_language')


class FlagParityWithAttach(unittest.TestCase):
    """Dodanie serwera do działającego (attach) zależy od `SETTING_FLAGS`: `--language` jest ustawieniem serwera (osobny serwer zamiast dopięcia zakładki, R8)."""

    def test_language_is_a_setting_flag_of_serve_and_given_only_when_set(self):
        self.assertIn(('--language', 'language'), dashboard_token.SETTING_FLAGS)
        self.assertEqual(dashboard_token.settings_flags(argparse.Namespace(language='en')), ['--language'])
        self.assertEqual(dashboard_token.settings_flags(argparse.Namespace(language=None)), [])   # kontrola: bez flagi brak ustawienia

    def test_the_commands_with_the_flag_are_show_serve_url_and_stop(self):
        for command in ('show', 'serve', 'url', 'stop'):
            with self.subTest(command=command):
                done = subprocess.run([sys.executable, str(CLI), 'dashboard', command, '--help'], capture_output=True, text=True, encoding='utf-8',
                                      timeout=60, env={**os.environ, 'SKILLSYNC_NO_COMPLETION': '1'})
                self.assertIn('--language', done.stdout)
        done = subprocess.run([sys.executable, str(CLI), 'dashboard', 'metrics', '--help'], capture_output=True, text=True, encoding='utf-8', timeout=60,
                              env={**os.environ, 'SKILLSYNC_NO_COMPLETION': '1'})
        self.assertNotIn('--language', done.stdout)   # kontrola: komenda spoza listy flagi nie ma


# ---------------------------------------------------------------------------------------------------------------------------- ServerLanguage

class CountingConfig:
    """Licznik odczytów configu maszyny (`i18n.machine_language`)."""

    def __init__(self, case):
        self.count = 0
        self.original = i18n.machine_language
        patcher = mock.patch.object(i18n, 'machine_language', self.read)
        patcher.start()
        case.addCleanup(patcher.stop)

    def read(self, *args, **kwargs):
        self.count += 1
        return self.original(*args, **kwargs)


class ServerLanguageUnit(Machine):
    def test_flag_beats_machine_key_and_never_touches_the_config(self):
        self.set_languages(self.root, None, 'en')
        counter = CountingConfig(self)
        language = i18n.server_language('pl')
        self.assertEqual((language.fixed, language.source, counter.count), ('pl', 'flag', 0))
        self.assertEqual(language.of({'language': 'en'}), 'pl')   # manifest nie przesłania flagi

    def test_machine_key_is_read_once_and_fixes_every_tab(self):
        self.set_languages(self.root, None, 'en')
        counter = CountingConfig(self)
        language = i18n.server_language()
        self.assertEqual((language.fixed, language.source, counter.count), ('en', 'machine', 1))
        for manifest in (None, {}, {'language': 'pl'}, {'language': 'de'}):
            self.assertEqual(language.of(manifest), 'en')
        self.set_languages(self.root, None, 'pl')   # config zmieniony po starcie: obiekt się nie zmienia
        self.assertEqual(language.of({'language': 'pl'}), 'en')
        self.assertEqual(counter.count, 1, 'config read again after the start')

    def test_without_flag_and_key_the_manifest_of_the_tab_decides_default_pl(self):
        counter = CountingConfig(self)
        language = i18n.server_language()
        self.assertIsNone(language.fixed)
        self.assertEqual((language.of(None), language.of({}), language.of({'language': 'en'}), language.of({'language': 'pl'})), ('pl', 'pl', 'en', 'pl'))
        self.assertEqual(language.resolve({'language': 'en'})[:2], ('en', 'manifest'))
        self.assertEqual(language.resolve({})[:2], ('pl', 'default'))
        self.assertEqual(counter.count, 1)

    def test_a_bad_flag_raises_value_error_and_a_bad_machine_key_is_a_warning(self):
        for flag in ('de', '', 'EN', 'en ', 5):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                i18n.server_language(flag)
        self.config.write_text('language: de\n', encoding='utf-8')
        language = i18n.server_language()
        self.assertIsNone(language.fixed)   # zły klucz maszyny: następne źródło (manifest)
        self.assertTrue(language.warnings)
        self.assertEqual(language.of({'language': 'en'}), 'en')
        self.assertNotIn('de\n', ' '.join(language.warnings).replace("'de'", ''))   # ostrzeżenie nie cytuje pliku

    def test_unknown_manifest_value_falls_back_to_pl_with_a_warning(self):
        language = i18n.ServerLanguage()
        resolved = language.resolve({'language': 'de'})
        self.assertEqual(resolved[:2], ('pl', 'default'))
        self.assertTrue(resolved[2])

    def test_negative_control_the_counter_notices_a_second_read(self):
        counter = CountingConfig(self)
        i18n.server_language()
        i18n.server_language()
        self.assertEqual(counter.count, 2)   # dowód, że licznik liczy; testy powyżej wymagają dokładnie 1


# ---------------------------------------------------------------------------------------------------------------------------- HTTP

class Served(Machine):
    """Serwer HTTP strony na pętli zwrotnej z `Board(language=...)`; nic nie czyta configu per żądanie."""

    def serve(self, language, root=None):
        board = srv.Board(root or self.root, poll=0.2, heartbeat=0.5, prototype_port=1, assets=ASSETS, descriptions=DESCRIPTIONS, language=language)
        board.prototype_acceptance = lambda slug: None
        server, port = bind_free(lambda p: srv.make_server(board, '127.0.0.1', p), free_port)
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()

        def close():
            board.stop.set()
            with board.cond:
                board.cond.notify_all()
            server.shutdown()
            server.server_close()

        self.addCleanup(close)
        return board, f'http://127.0.0.1:{port}'

    @staticmethod
    def fetch(base, path):
        try:
            with urllib.request.urlopen(base + path, timeout=10) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as error:
            return error.code, error.read()


class HttpErrorLanguage(Served):
    """K4/R3-2: `error` w odpowiedzi HTTP jest w języku serwera: flaga > klucz maszyny > manifest zakładki (nie język pól JSON)."""
    CASES = (
        # (flaga, maszyna, manifest) -> język odpowiedzi
        ((None, 'en', 'pl'), 'en'),
        ((None, 'pl', 'en'), 'pl'),
        (('pl', 'en', 'en'), 'pl'),
        (('en', 'pl', 'pl'), 'en'),
        ((None, None, 'en'), 'en'),
        ((None, None, 'pl'), 'pl'),
        ((None, None, None), 'pl'),
    )

    def error_of(self, flag, machine, manifest):
        self.set_languages(self.root, manifest, machine)
        language = i18n.server_language(flag)   # tak serwer ustala język raz, przy starcie
        _board, base = self.serve(language)
        code, body = self.fetch(base, '/nope')
        self.assertEqual(code, 404)
        return json.loads(body)['error']

    def assert_language(self, flag, machine, manifest, expected):
        self.assertEqual(self.error_of(flag, machine, manifest), i18n.t(expected, 'srv.http.noPage'))

    def test_error_follows_flag_then_machine_then_manifest_of_the_tab(self):
        for (flag, machine, manifest), expected in self.CASES:
            with self.subTest(flag=flag, machine=machine, manifest=manifest):
                self.assert_language(flag, machine, manifest, expected)

    def test_machine_en_with_manifest_pl_answers_in_english_not_in_the_manifest_language(self):
        error = self.error_of(None, 'en', 'pl')
        self.assertEqual(error, 'There is no such page.')
        self.assertIsNone(POLISH.search(error))

    def test_the_language_does_not_change_after_the_start(self):
        board, base = self.serve(i18n.server_language())   # brak klucza i flagi: język zakładki z manifestu
        self.assertEqual(json.loads(self.fetch(base, '/nope')[1])['error'], i18n.t('pl', 'srv.http.noPage'))
        board.language = i18n.ServerLanguage('en', 'machine')   # język serwera ustalony: zmiana configu i manifestu już nic nie zmienia
        self.set_languages(self.root, 'pl', 'pl')
        self.assertEqual(json.loads(self.fetch(base, '/nope')[1])['error'], 'There is no such page.')

    def test_no_per_request_read_of_the_machine_config(self):
        self.set_languages(self.root, 'pl', 'en')
        counter = CountingConfig(self)
        _board, base = self.serve(i18n.server_language())
        self.assertEqual(counter.count, 1)
        for path in ('/nope', '/api/status', '/nope', '/api/status', '/', '/nope'):
            self.fetch(base, path)
        self.assertEqual(counter.count, 1, 'the machine config was read by a request')
        self.set_languages(self.root, 'pl', 'pl')   # i zmiana pliku po starcie nie ma wpływu na odpowiedzi
        self.assertEqual(json.loads(self.fetch(base, '/nope')[1])['error'], 'There is no such page.')
        self.assertEqual(counter.count, 1)

    def test_status_route_follows_the_server_language_not_the_manifest(self):
        self.set_languages(self.root, 'pl', 'en')
        _board, base = self.serve(i18n.server_language())
        data = json.loads(self.fetch(base, '/api/status')[1])
        self.assertEqual(data['lang'], 'en')
        self.assertEqual(data['waiting'][0]['action'], EN_SENTENCE)

    def test_negative_control_a_server_in_the_wrong_language_fails_the_assertion(self):
        self.set_languages(self.root, 'pl', 'en')
        _board, base = self.serve(i18n.ServerLanguage('pl', 'flag'))   # podłożony błąd: serwer w `pl` przy maszynie `en`
        error = json.loads(self.fetch(base, '/nope')[1])['error']
        with self.assertRaises(AssertionError):
            self.assertEqual(error, i18n.t('en', 'srv.http.noPage'))
        self.assertEqual(error, i18n.t('pl', 'srv.http.noPage'))


class PageBytes(Served):
    """K2: strona `pl` to bajty zasobu `index.html` bez zmian, także gdy manifest jest `en` (flaga lub klucz maszyny `pl` wygrywa)."""

    def page(self, language):
        _board, base = self.serve(language)
        code, body = self.fetch(base, '/')
        self.assertEqual(code, 200)
        return body

    def test_pl_page_is_the_asset_byte_for_byte_at_every_source(self):
        asset = ASSETS['index.html'].read_bytes()
        self.assertIn(b'<html lang="pl">', asset)
        for flag, machine, manifest in ((None, None, None), (None, None, 'pl'), ('pl', 'en', 'en'), (None, 'pl', 'en')):
            with self.subTest(flag=flag, machine=machine, manifest=manifest):
                self.set_languages(self.root, manifest, machine)
                served = self.page(i18n.server_language(flag))
                self.assertEqual(served, asset)

    def test_en_page_differs_only_in_the_language_and_title(self):
        self.set_languages(self.root, 'pl', 'en')
        served = self.page(i18n.server_language())
        asset = ASSETS['index.html'].read_bytes()
        self.assertEqual(served, srv.page_with_language(asset, 'en'))
        self.assertIn(b'<html lang="en">', served)
        self.assertNotEqual(served, asset)

    def test_negative_control_the_comparison_catches_one_changed_byte(self):
        asset = ASSETS['index.html'].read_bytes()
        self.assertNotEqual(asset.replace(b'<html lang="pl">', b'<html lang="en">', 1), asset)
        self.set_languages(self.root, 'en', None)   # strona w `en` nie jest bajt w bajt zasobem: ta sama asercja musi paść
        served = self.page(i18n.server_language())
        with self.assertRaises(AssertionError):
            self.assertEqual(served, asset)


# ---------------------------------------------------------------------------------------------------------------------------- R6: zgoda HTTP

class FrozenDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls(2026, 1, 11, 9, 0, 0, tzinfo=timezone.utc).astimezone(tz) if tz else cls(2026, 1, 11, 9, 0, 0)


class ConsentOverHttpBoard(Machine):
    """R6: `Board.approve` (kontrakt HTTP zgody): przy maszynie `en` i manifeście `pl` plik Status i `approvals.jsonl` są bajt w bajt jak przy `pl`;
    odpowiedź ma `next` w języku serwera. Czas wpisu zamrożony (sekundy w `at`)."""

    def consent(self, flag, machine, manifest, name):
        root = self.project(name, manifest, machine)
        language = i18n.server_language(flag)
        board = srv.Board(root, prototype_port=1, language=language)
        board.prototype_acceptance = lambda slug: None
        offer = next(a for a in board.status()['approvals']['actions'] if a['kind'] == 'spec')
        self.assertEqual(offer['state'], 'waiting', offer)
        with mock.patch.object(status_core, 'datetime', FrozenDatetime):
            code, body = board.approve('spec', SPEC_REL, offer['sha'])
        self.assertEqual(code, 200, body)
        files = ((root / SPEC_REL).read_bytes(), (root / '.skillsync' / 'runs' / RUN / 'approvals.jsonl').read_bytes())
        return files, body, language.of(None) if language.fixed else i18n.resolve_language({'language': manifest} if manifest else {})[0]

    def test_consent_at_machine_en_and_manifest_pl_is_byte_for_byte_the_one_at_pl(self):
        baseline, base_body, _ = self.consent(None, None, None, 'baseline')
        self.assertIn(b'Status: approved', baseline[0])
        self.assertIn(b'"word": "GO plan"', baseline[1])
        self.assertIn(b'"source": "dashboard"', baseline[1])
        for index, (flag, machine, manifest) in enumerate(((None, 'en', 'pl'), (None, 'en', None), ('en', 'pl', 'pl'), (None, 'pl', 'en'), ('pl', 'en', 'en'))):
            with self.subTest(flag=flag, machine=machine, manifest=manifest):
                files, body, _lang = self.consent(flag, machine, manifest, f'case{index}')
                self.assertEqual(files[0].replace(b'\r\n', b'\n'), baseline[0].replace(b'\r\n', b'\n'))
                self.assertEqual(files, baseline)
                self.assertEqual({k: v for k, v in body.items() if k != 'next'}, {k: v for k, v in base_body.items() if k != 'next'})

    def test_next_hint_is_in_the_server_language(self):
        for (flag, machine, manifest), expected in (((None, 'en', 'pl'), 'en'), ((None, 'pl', 'en'), 'pl'), (('en', None, None), 'en'),
                                                    (('pl', 'en', 'en'), 'pl'), ((None, None, 'en'), 'en'), ((None, None, None), 'pl')):
            with self.subTest(flag=flag, machine=machine, manifest=manifest):
                _files, body, _lang = self.consent(flag, machine, manifest, f'next-{flag}-{machine}-{manifest}')
                self.assertEqual(body['next'], i18n.t(expected, 'srv.http.nextHint'))
        self.assertNotEqual(i18n.t('en', 'srv.http.nextHint'), i18n.t('pl', 'srv.http.nextHint'))

    def test_refusals_of_a_consent_are_in_the_server_language_too(self):
        root = self.project('refuse', 'pl', 'en')
        board = srv.Board(root, prototype_port=1, language=i18n.server_language())
        board.prototype_acceptance = lambda slug: None
        code, body = board.approve('bogus', SPEC_REL, 'x')
        self.assertEqual((code, body), (400, {'error': i18n.t('en', 'srv.http.badRequest'), 'code': 'badRequest'}))
        code, body = board.approve('spec', SPEC_REL, 'wrong-sha')
        self.assertEqual((code, body['code']), (409, 'fileChanged'))
        self.assertEqual(body['error'], i18n.t('en', 'srv.http.fileChanged'))

    def test_negative_control_a_language_dependent_writer_is_caught(self):
        """Podłożony błąd: zapis Status zależny od języka maszyny. Ta sama procedura porównania musi pokazać różnicę względem `pl`."""
        baseline, _body, _ = self.consent(None, None, None, 'control-base')
        original = status_core.set_doc_status

        def leaky(root, rel, action, folder, **kwargs):
            report = original(root, rel, action, folder, **kwargs)
            if i18n.machine_language()[0] == 'en':
                path = tmp_paths.descend(root, rel)
                path.write_bytes(path.read_bytes().replace(b'Status: approved', b'Status: zatwierdzony'))
            return report

        with mock.patch.object(status_core, 'set_doc_status', leaky):
            files, _b, _l = self.consent(None, 'en', 'pl', 'control-leak')
        self.assertNotEqual(files, baseline)
        with self.assertRaises(AssertionError):
            self.assertEqual(files, baseline)


# ---------------------------------------------------------------------------------------------------------------------------- F2b-1: podpięcie języka

class TwoTabServer(Machine):
    """F2b-1 (a): serwer z dwiema zakładkami (rejestr z `make_server`, druga zakładka z `TabRegistry._new_board`)."""

    def two_tabs(self, machine=None, manifest='pl', language=None):
        first = self.project('tab-one', manifest, machine)
        second = self.project('tab-two', manifest, machine)
        language = language or i18n.server_language()   # jak serwer: raz, przy starcie
        board = srv.Board(first, poll=0.2, heartbeat=0.5, prototype_port=1, assets=ASSETS, descriptions=DESCRIPTIONS, language=language)
        board.prototype_acceptance = lambda slug: None
        server, port = bind_free(lambda p: srv.make_server(board, '127.0.0.1', p), free_port)
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()
        registry = board._tabs
        self.addCleanup(registry.stop_all)

        def close():
            server.shutdown()
            server.server_close()

        self.addCleanup(close)
        path = srv.dashboard_worktrees.normalize_path(str(second))
        other = registry.register(srv.dashboard_worktrees.Entry(srv.dashboard_worktrees.tab_id(path), path, 'tab-two', 'worktree', False, False, None, None, None))
        self.assertNotEqual(other, registry.default_id)
        self.assertIsNot(registry.board(other), board)   # druga zakładka ma własny Board z `_new_board`
        return registry, f'http://127.0.0.1:{port}', (registry.default_id, other)

    def observed(self, registry, base, ids):
        """`(lang z /api/status, error z odmowy zgody)` każdej zakładki."""
        result = []
        for tab in ids:
            code, body = Served.fetch(base, f'/api/status?tab={tab}')
            self.assertEqual(code, 200, body)
            lang = json.loads(body)['lang']
            _code, refused = registry.board(tab).approve('bogus', SPEC_REL, 'x')
            result.append((lang, refused['error']))
        return result

    def test_machine_en_with_manifests_pl_makes_both_tabs_english(self):
        registry, base, ids = self.two_tabs('en', 'pl')
        self.assertEqual(self.observed(registry, base, ids), [('en', i18n.t('en', 'srv.http.badRequest'))] * 2)
        self.assertEqual({registry.board(tab).language.fixed for tab in ids}, {'en'})

    def test_without_the_machine_key_each_tab_follows_its_own_manifest(self):
        registry, base, ids = self.two_tabs(None, 'pl')   # brak klucza i flagi, manifesty `pl`
        self.assertEqual(self.observed(registry, base, ids), [('pl', i18n.t('pl', 'srv.http.badRequest'))] * 2)
        for tab in ids:   # manifesty zmienione na `en`: język zakładki idzie za manifestem (świeży odczyt)
            (registry.board(tab).root / '.github' / '.skillsync.yaml').write_text('language: en\n', encoding='utf-8')
        self.assertEqual(self.observed(registry, base, ids), [('en', i18n.t('en', 'srv.http.badRequest'))] * 2)

    def test_negative_control_without_the_language_of_the_server_the_second_tab_follows_its_manifest(self):
        """Wyzerowane `language` (jak po usunięciu `language=base.language` z `_new_board`) daje `pl`: ta sama obserwacja musi się różnić."""
        registry, base, ids = self.two_tabs('en', 'pl')
        for tab in ids:
            registry.board(tab).language = i18n.ServerLanguage()
        seen = self.observed(registry, base, ids)
        self.assertEqual(seen, [('pl', i18n.t('pl', 'srv.http.badRequest'))] * 2)
        with self.assertRaises(AssertionError):
            self.assertEqual(seen, [('en', i18n.t('en', 'srv.http.badRequest'))] * 2)

    def test_the_second_tab_inherits_exactly_the_language_object_of_the_server(self):
        language = i18n.ServerLanguage('en', 'flag')
        registry, _base, ids = self.two_tabs('pl', 'pl', language=language)
        self.assertTrue(all(registry.board(tab).language is language for tab in ids))


class PlanServeLanguage(Machine):
    """F2b-1 (b), F2b-4: `plan_serve` niesie język serwera i nie czyta configu drugi raz, gdy dostał obiekt."""

    def args(self, **extra):
        return argparse.Namespace(**{'path': str(self.root), 'language': None, 'layers': None, **extra})

    def test_plan_serve_takes_the_flag_into_language_and_lang(self):
        self.set_languages(self.root, 'pl', 'pl')
        plan = dashboard_token.plan_serve(self.args(language='en'))
        self.assertEqual((plan.language.fixed, plan.lang), ('en', 'en'))

    def test_negative_control_without_the_flag_the_plan_follows_the_machine_and_manifest(self):
        self.set_languages(self.root, 'pl', 'pl')
        plan = dashboard_token.plan_serve(self.args())
        self.assertEqual((plan.language.fixed, plan.lang), ('pl', 'pl'))
        with self.assertRaises(AssertionError):
            self.assertEqual((plan.language.fixed, plan.lang), ('en', 'en'))

    def test_a_given_language_object_is_used_and_the_config_is_not_read_again(self):
        self.set_languages(self.root, 'pl', 'pl')
        counter = CountingConfig(self)
        plan = dashboard_token.plan_serve(self.args(), language=i18n.ServerLanguage('en', 'machine'))
        self.assertEqual((plan.language.fixed, plan.lang, counter.count), ('en', 'en', 0))
        dashboard_token.plan_serve(self.args())
        self.assertEqual(counter.count, 1)   # kontrola: bez obiektu plan czyta config

    def test_serve_command_settles_the_language_once_and_hands_it_to_the_plan(self):
        self.set_languages(self.root, 'pl', 'en')
        seen = []

        class Stop(Exception):
            pass

        def spy(args, language=None):
            seen.append(language)
            raise Stop

        counter = CountingConfig(self)
        parser = argparse.ArgumentParser(prog='skillsync')
        dashboard.register(parser.add_subparsers(dest='command', required=True))
        args = parser.parse_args(['dashboard', 'serve', str(self.root), '--port', '5171'])
        with mock.patch.object(dashboard_token, 'plan_serve', spy), self.assertRaises(Stop):
            srv.serve_command(args)
        self.assertEqual(len(seen), 1)
        self.assertEqual((seen[0].fixed, counter.count), ('en', 1))   # język maszyny rozstrzygnięty raz i przekazany

    def test_detach_parent_hands_the_validated_language_to_the_plan(self):
        self.set_languages(self.root, 'pl', 'en')
        seen = []

        class Stop(Exception):
            pass

        def spy(args, language=None):
            seen.append(language)
            raise Stop

        parser = argparse.ArgumentParser(prog='skillsync')
        dashboard.register(parser.add_subparsers(dest='command', required=True))
        args = parser.parse_args(['dashboard', 'serve', str(self.root), '--detach', '--port', '5171'])
        with mock.patch.object(dashboard_token, 'plan_serve', spy), self.assertRaises(Stop):
            detach.serve_detached(args, argv=[str(CLI)], popen=lambda *a, **k: None, timeout=1.0)
        self.assertEqual([item.fixed for item in seen], ['en'])


class ServePortsGetsThePlanLanguage(Machine):
    """F2b-1 (a): `_serve_ports` zakłada `Board(language=serve_plan.language)`; sprawdzone na prawdziwym starcie dwóch portów w `RealServe`."""

    def test_board_of_the_two_port_mode_carries_the_language_of_the_plan(self):
        self.set_languages(self.root, 'pl', 'en')
        boards = []
        original = srv.Board

        def spy(*args, **kwargs):
            board = original(*args, **kwargs)
            boards.append(board)
            return board

        class Stop(Exception):
            pass

        def halt(board, *args, **kwargs):
            raise Stop

        parser = argparse.ArgumentParser(prog='skillsync')
        dashboard.register(parser.add_subparsers(dest='command', required=True))
        args = parser.parse_args(['dashboard', 'serve', str(self.root), '--layer', f'core={ROOT / "library"}'])
        mode = {'approvals': True, 'read': {'port': 5171}, 'approve': {'port': 5172}, 'page': None}
        plan = dashboard_token.plan_serve(args)
        with mock.patch.object(srv, 'Board', spy), mock.patch.object(srv, '_prepare_registry', halt), self.assertRaises(Stop):
            srv._serve_ports(args, mode, plan)
        self.assertEqual([b.language for b in boards], [plan.language])
        self.assertEqual(boards[0].language.fixed, 'en')


# ---------------------------------------------------------------------------------------------------------------------------- F2b-1 (c): prawdziwy start

class RealServe(Machine):
    """F2b-1 (c): prawdziwy `dashboard serve` (podproces, wzór tests/serve_start.py) przy maszynie `en` i manifeście `pl`."""

    def setUp(self):
        super().setUp()
        from layers_helpers import home_env
        self.env = {**os.environ, **home_env(self.base / 'data'), 'SKILLSYNC_FORBID_REAL_CONFIG': '1', 'SKILLSYNC_NO_COMPLETION': '1'}
        self.project_root = make_project(self.base / 'real')
        (self.project_root / srv.MANIFEST).parent.mkdir(parents=True, exist_ok=True)
        self.layer = ['--layer', f'core={ROOT / "library"}']

    def start(self, machine, manifest, *extra):
        (self.project_root / srv.MANIFEST).write_text('skills: [dashboard]\n' + (f'language: {manifest}\n' if manifest else ''), encoding='utf-8')
        self.config.write_text(f'language: {machine}\n' if machine else '{}\n', encoding='utf-8')
        os.chmod(self.config, 0o600)
        proc, port = start_serve(self, CLI, self.project_root, self.layer, self.env, free_port, *extra)
        return f'http://127.0.0.1:{port}'

    def error_and_lang(self, base):
        code, body = Served.fetch(base, '/nope')
        self.assertEqual(code, 404)
        status = json.loads(Served.fetch(base, '/api/status')[1])
        return json.loads(body)['error'], status['lang']

    def test_machine_en_with_manifest_pl_answers_in_english(self):
        base = self.start('en', 'pl')
        error, lang = self.error_and_lang(base)
        self.assertEqual((error, lang), ('There is no such page.', 'en'))

    def test_the_flag_beats_the_machine_key_in_the_started_server(self):
        base = self.start('en', 'en', '--language', 'pl')
        self.assertEqual(self.error_and_lang(base), (i18n.t('pl', 'srv.http.noPage'), 'pl'))

    def test_negative_control_machine_pl_answers_in_polish(self):
        base = self.start('pl', 'en')
        error, lang = self.error_and_lang(base)
        self.assertEqual((error, lang), (i18n.t('pl', 'srv.http.noPage'), 'pl'))
        with self.assertRaises(AssertionError):
            self.assertEqual(error, 'There is no such page.')


if __name__ == '__main__':
    unittest.main()
