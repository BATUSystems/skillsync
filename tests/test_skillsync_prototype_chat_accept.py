"""Akceptacja prototypu słowem w czacie sesji (CORE-2101-ACCEPTWORD, faza F1).

Kontrakt: docs/specs/2026-11-30-core-2101-acceptword.md, p. 1-8 i doprecyzowania z rundy 3 (D1-D5 planu).  Testy obserwują raporty
CLI (`prototype accept --offer`, `prototype accept --chat`), pliki `comments.json`, plik oferty i `prototype gate`.  Każdy warunek
odmowy ma przypadek kontrolny, który przechodzi.  Wszystko działa na katalogu tymczasowym z własnym `SKILLSYNC_CONFIG` i `HOME`.
"""
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unicodedata
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import protocol_tokens as pt  # noqa: E402
from skillsync_workflow import prototype as engine  # noqa: E402
from skillsync_workflow import prototype_server as ps  # noqa: E402
from skillsync_workflow.common import read_project  # noqa: E402
from tests.test_skillsync_prototype import CLI, PrototypeFixture  # noqa: E402
import tests.test_skillsync_prototype_accept as accept_tests  # noqa: E402  (moduł, nie klasa: bez ponownego zbioru testów)
from tests.test_skillsync_prototype_server import setUpModule, tearDownModule  # noqa: E402,F401  (strażnik katalogu tymczasowego)
from tests.test_skillsync_prototype_server import (  # noqa: E402
    DEFAULT_PW, ITER, R_HEAD, R_S1, R_S2_V1, R_S2_V2, R_S3, R_S3_V2, R_TAIL, r_page)

POSIX = os.name != 'nt'
ROOTLESS = POSIX and hasattr(os, 'geteuid') and os.geteuid() != 0
SECRET_PW = ''.join(('Tajne-H', 'aslo-Ce', 'liny-7741'))   # fake password, composed so that no secret scanner reads one literal
ACCEPTOR = 'celina@example.com'
V1_LOG = 'window.__SKILLSYNC_PROTOTYPE_COMMENTS__ = {"format":"skillsync-prototype-comments","version":1,"operations":[]};\n'
HASH = 'a' * 64
OFFER_ID = '0123456789abcdef0123456789abcdef'


def page_for(slug, s2=R_S2_V1, s3=R_S3):
    return r_page(s2, s3).replace('data-prototype-id="demo"', 'data-prototype-id="%s"' % slug)


def make_users(root, accounts):
    """Plik kont `<root>/.skillsync/prototype/users.json` (0600, niska liczba iteracji PBKDF2); `accounts` = [(login, rola, hasło | None)]."""
    path = Path(root) / '.skillsync' / 'prototype' / 'users.json'
    path.parent.mkdir(parents=True, exist_ok=True)
    users = ps.UsersFile(str(path), iterations=ITER)
    for login, role, password in accounts:
        if password is None:
            ps.add_user(users, login, role=role, default_password=DEFAULT_PW)
        else:
            ps.add_user(users, login, role=role, password=password)
    return path


ACCOUNTS = [(ACCEPTOR, 'acceptor', SECRET_PW), ('dorota@example.com', 'developer', SECRET_PW),
            ('ala@example.com', 'commenter', SECRET_PW), ('nowy@example.com', 'acceptor', None)]


def rewrite(path, text):
    """Replace a file git may have marked hidden (a worktree `.git` link on Windows): mode `w` on a hidden file is refused."""
    path.unlink()
    path.write_text(text, encoding='utf-8')


class ChatProject(PrototypeFixture):
    """Projekt z prototypami alpha i beta (v2, ekrany s2 i s3 oraz przykład s1), empty (bez ekranów) i old (v1); konta w projekcie;
    `prototype.chat_acceptor` w configu maszyny fiksury (0600)."""

    def setUp(self):
        super().setUp()
        for slug in ('alpha', 'beta', 'empty', 'old'):
            self.init(slug)
        for slug in ('alpha', 'beta'):
            self.page(slug)
        (self.proto_dir('empty') / 'index.html').write_text(
            (R_HEAD + R_S1 + R_TAIL).replace('data-prototype-id="demo"', 'data-prototype-id="empty"'), encoding='utf-8')
        self.set_comments('old', V1_LOG)
        self.home = self.base / 'home'
        self.home.mkdir()
        self.users_path = make_users(self.root, ACCOUNTS)
        self.set_acceptor(ACCEPTOR)

    # -- fixture ---------------------------------------------------------
    def page(self, slug, s2=R_S2_V1, s3=R_S3, html=None):
        text = html if html is not None else page_for(slug, s2, s3)
        (self.proto_dir(slug) / 'index.html').write_text(text, encoding='utf-8')

    def set_acceptor(self, value, mode=0o600, path=None, raw=None):
        path = Path(path or self.machine_config)
        data = yaml.safe_load(self.machine_config.read_text(encoding='utf-8')) if self.machine_config.exists() else {}
        data = data if isinstance(data, dict) else {}
        section = dict(data.get('prototype') or {})
        if value is None:
            section.pop('chat_acceptor', None)
        else:
            section['chat_acceptor'] = value
        data['prototype'] = section
        path.write_text(raw if raw is not None else yaml.safe_dump(data, sort_keys=False), encoding='utf-8')
        if POSIX:
            os.chmod(path, mode)
        return path

    def hashes(self, slug='alpha'):
        return ps.screen_hashes(str(self.proto_dir(slug)))['screens']

    def code(self, slug='alpha', screens=None):
        hashes = self.hashes(slug)
        chosen = {screen: hashes[screen] for screen in (screens or hashes)}
        return ps.prototype_version(chosen)[:8]

    def journal(self, slug='alpha'):
        path = self.proto_dir(slug) / 'comments.json'
        return path.read_bytes() if path.exists() else None

    def accepts(self, slug='alpha'):
        data = self.journal(slug)
        if data is None:
            return []
        return [item for item in json.loads(data.decode('utf-8'))['operations'] if item['type'] == 'accept']

    def offer_path(self, slug='alpha', root=None):
        return Path(root or self.root) / '.skillsync' / 'prototype' / 'chat-offers' / f'{slug}.json'

    def env(self, machine_language=None, **extra):
        """Child environment. `machine_language` (as in `accept_tests.AcceptCliTests.env`, which `run_on_tty` calls) puts the key `language`
        into a private copy of the machine config of the fixture; the offer and the prompts read the language of the machine (O2 A)."""
        environ = {key: value for key, value in os.environ.items() if key != engine.NOW_ENV}
        if machine_language:
            folder = tempfile.mkdtemp(prefix='chat-config-')
            self.addCleanup(shutil.rmtree, folder, True)
            copy = Path(folder) / 'config.yaml'
            data = yaml.safe_load(self.machine_config.read_text(encoding='utf-8')) if self.machine_config.exists() else {}
            data = dict(data) if isinstance(data, dict) else {}
            data['language'] = machine_language
            copy.write_text(yaml.safe_dump(data, sort_keys=False), encoding='utf-8')
            if POSIX:
                os.chmod(copy, 0o600)
            environ['SKILLSYNC_CONFIG'] = str(copy)
        environ['HOME'] = str(self.home)
        if os.name == 'nt':
            environ['USERPROFILE'] = str(self.home)   # `Path.home()` on Windows reads USERPROFILE, not HOME
        environ.update(extra)
        return {key: value for key, value in environ.items() if value is not None}

    def run_accept(self, *args, root=None, env=None):
        argv = [sys.executable, str(CLI), 'prototype', 'accept', str(root or self.root), *map(str, args), '--json']
        result = subprocess.run(argv, capture_output=True, text=True, timeout=60, cwd=self.base, env=env or self.env(),
                                stdin=subprocess.DEVNULL, start_new_session=True)
        self.assertNotIn('Traceback', result.stderr, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(result.returncode, {'PASS': 0, 'BLOCKED': 2}[report['status']], result.stdout)
        self.assertNotIn(SECRET_PW, result.stdout + result.stderr)
        return report

    def offer(self, slug='alpha', *screens, root=None, expect='PASS', env=None):
        args = [slug, '--offer'] + [item for screen in screens for item in ('--screen', screen)]
        report = self.run_accept(*args, root=root, env=env)
        self.assertEqual(report['status'], expect, report)
        return report

    def chat(self, line, *extra, root=None, env=None):
        return self.run_accept('--chat', line, *extra, root=root, env=env)

    def refused(self, report, code):
        self.assertEqual((report['status'], report.get('error')), ('BLOCKED', code), report)
        self.assertTrue(report['reason'].startswith(code + ':'), report)

    def tag(self, slug='alpha', root=None):
        """Znacznik bieżącej oferty `slug` (pierwsze 6 znaków `offerId` z pliku oferty)."""
        return json.loads(self.offer_path(slug, root).read_text(encoding='utf-8'))['offerId'][:6]

    def word(self, slug='alpha', iteration=1, code=None, screens=None, language='pl', tag='abcdef'):
        tail = ' '.join(screens) if screens else ('wszystkie' if language == 'pl' else 'all')
        head = 'AKCEPTUJĘ' if language == 'pl' else 'ACCEPT'
        return f'{head} {slug} v{iteration} {code or self.code(slug, screens)}-{tag} {tail}'

    def gate(self, slug='alpha'):
        argv = [sys.executable, str(CLI), 'prototype', 'gate', str(self.root), slug, '--json']
        result = subprocess.run(argv, capture_output=True, text=True, timeout=60, cwd=self.base, env=self.env())
        return json.loads(result.stdout)


# ═════════════════════════════════════════════════════════════════════════════
# 1. Gramatyka linii (kontrakt p. 3), bez procesu
# ═════════════════════════════════════════════════════════════════════════════

class WordGrammarTests(unittest.TestCase):
    def parse(self, text):
        return pt.parse_accept_word(text)

    def test_polish_and_english_lines(self):
        self.assertEqual(self.parse('AKCEPTUJĘ alpha v2 0123abcd-a1b2c3 wszystkie'),
                         {'language': 'pl', 'slug': 'alpha', 'iteration': 2, 'code': '0123abcd', 'tag': 'a1b2c3', 'all': True, 'screens': []})
        self.assertEqual(self.parse('ACCEPT alpha v2 0123abcd-a1b2c3 all'),
                         {'language': 'en', 'slug': 'alpha', 'iteration': 2, 'code': '0123abcd', 'tag': 'a1b2c3', 'all': True, 'screens': []})
        self.assertEqual(self.parse('AKCEPTUJĘ my-proto v13 0123abcd-a1b2c3 s1 s3')['screens'], ['s1', 's3'])
        self.assertEqual(self.parse('ACCEPT my-proto v1 0123abcd-a1b2c3 s3 s1')['screens'], ['s3', 's1'])

    def test_normalisation_nfc_spaces_and_case(self):
        nfd = unicodedata.normalize('NFD', 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 wszystkie')
        self.assertNotEqual(nfd, unicodedata.normalize('NFC', nfd))
        variants = [nfd, '  AKCEPTUJĘ   alpha  v1 0123abcd-a1b2c3   wszystkie  ', 'akceptuję ALPHA V1 0123ABCD-A1B2C3 WSZYSTKIE',
                    'AKCEPTUJE alpha v1 0123abcd-a1b2c3 wszystkie', 'akceptuje alpha v1 0123abcd-a1b2c3 Wszystkie']
        for text in variants:
            with self.subTest(text=text):
                self.assertEqual(self.parse(text), {'language': 'pl', 'slug': 'alpha', 'iteration': 1, 'code': '0123abcd', 'tag': 'a1b2c3',
                                                    'all': True, 'screens': []})
        self.assertEqual(self.parse('accept Alpha v1 0123abcd-a1b2c3 ALL')['all'], True)

    def test_not_consent(self):
        good = 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 wszystkie'
        self.assertIsNotNone(self.parse(good), 'control')
        bad = {
            'trailing dot': good + '.',
            'dot after a screen': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 s1.',
            'mixed pl word + all': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 all',
            'mixed en word + wszystkie': 'ACCEPT alpha v1 0123abcd-a1b2c3 wszystkie',
            'extra word after wszystkie': good + ' dzięki',
            'extra text before': 'ok ' + good,
            'polish word in the screen list': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 s1 proszę',
            'wszystkie with screens': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 wszystkie s1',
            'second line': good + '\nAKCEPTUJĘ beta v1 0123abcd-a1b2c3 wszystkie',
            'trailing newline': good + '\n',
            'carriage return': good + '\r',
            'line separator': good.replace(' alpha', ' alpha'),
            'too long': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 ' + ' '.join(['s%d' % n for n in range(1, 200)]),
            'empty screen list': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3',
            'repeated screen': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 s1 s1',
            'repeated screen, other case': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 s1 S1',
            'no v': 'AKCEPTUJĘ alpha 1 0123abcd-a1b2c3 wszystkie',
            'v0': 'AKCEPTUJĘ alpha v0 0123abcd-a1b2c3 wszystkie',
            'leading zero': 'AKCEPTUJĘ alpha v01 0123abcd-a1b2c3 wszystkie',
            'short code': 'AKCEPTUJĘ alpha v1 0123abc-a1b2c3 wszystkie',
            'long code': 'AKCEPTUJĘ alpha v1 0123abcde-a1b2c3 wszystkie',
            'non-hex code': 'AKCEPTUJĘ alpha v1 0123abcz-a1b2c3 wszystkie',
            'bad slug': 'AKCEPTUJĘ al_pha v1 0123abcd-a1b2c3 wszystkie',
            'other word': 'AKCEPTUJEMY alpha v1 0123abcd-a1b2c3 wszystkie',
            'GO': 'GO alpha v1 0123abcd-a1b2c3 wszystkie',
            'empty': '', 'spaces': '   ', 'not a string': None,
            'quoted': '"AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 wszystkie"',
            'nbsp separator': good.replace(' alpha', ' alpha'),
        }
        self.assertGreater(len(bad['too long']), 500)
        for name, text in bad.items():
            with self.subTest(name):
                self.assertIsNone(self.parse(text))

    def test_q9_the_offer_tag_is_part_of_the_line(self):
        """Kontrakt p. 3 (Q9): `<kod>-<znacznik>`, znacznik = dokładnie 6 znaków hex; brak albo zły format = nie zgoda (`chat_word_invalid`)."""
        self.assertEqual(self.parse('AKCEPTUJĘ alpha v1 0123abcd-FF00aa s2')['tag'], 'ff00aa', 'control: the tag in any case')
        bad = {
            'no tag': 'AKCEPTUJĘ alpha v1 0123abcd wszystkie',
            'no tag, english': 'ACCEPT alpha v1 0123abcd all',
            'empty tag': 'AKCEPTUJĘ alpha v1 0123abcd- wszystkie',
            'short tag': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c wszystkie',
            'long tag': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3d wszystkie',
            'non-hex tag': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2cg wszystkie',
            'tag only': 'AKCEPTUJĘ alpha v1 a1b2c3 wszystkie',
            'tag before the code': 'AKCEPTUJĘ alpha v1 a1b2c3-0123abcd wszystkie',
            'two dashes': 'AKCEPTUJĘ alpha v1 0123abcd--a1b2c3 wszystkie',
            'second tag': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3-a1b2c3 wszystkie',
            'other separator': 'AKCEPTUJĘ alpha v1 0123abcd_a1b2c3 wszystkie',
            'en dash': 'AKCEPTUJĘ alpha v1 0123abcd–a1b2c3 wszystkie',
            'tag as a separate word': 'AKCEPTUJĘ alpha v1 0123abcd a1b2c3 wszystkie',
            'whole offerId': 'AKCEPTUJĘ alpha v1 0123abcd-' + OFFER_ID + ' wszystkie',
        }
        for name, text in bad.items():
            with self.subTest(name):
                self.assertIsNone(self.parse(text))

    def test_only_spaces_separate_the_words(self):
        """Kontrakt p. 3: separator to spacja; tab i inne białe znaki (także na brzegach) nie są zgodą, końcowy znak nowej linii też nie."""
        good = 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 s2 s3'
        self.assertIsNotNone(self.parse('  ' + good.replace(' ', '   ') + '  '), 'control: spaces only')
        for name, char in (('tab', '\t'), ('nbsp', '\u00a0'), ('em space', '\u2003'), ('ideographic space', '\u3000'),
                           ('narrow nbsp', '\u202f'), ('vertical tab', '\x0b'), ('form feed', '\x0c'), ('newline', '\n')):
            for where, text in (('between the words', good.replace(' alpha', char + 'alpha')),
                                ('between the screens', good.replace(' s3', char + 's3')),
                                ('next to a space', good.replace(' alpha', ' ' + char + 'alpha')),
                                ('leading', char + good), ('trailing', good + char)):
                with self.subTest(name=name, where=where):
                    self.assertIsNone(self.parse(text))

    def test_length_limit_is_500_characters(self):
        head = 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 '
        screens = []
        while len(head + ' '.join(screens + ['s%d' % (len(screens) + 1)])) <= 500:
            screens.append('s%d' % (len(screens) + 1))
        line = head + ' '.join(screens)
        self.assertLessEqual(len(line), 500)
        self.assertIsNotNone(self.parse(line), 'control: at most 500 characters')
        self.assertIsNone(self.parse(line + ' ' * (501 - len(line)) + 'x'))
        self.assertIsNone(self.parse(' ' * 480 + 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 wszystkie'), 'over 500 before the spaces are cut')

    def test_tokens_come_from_the_table(self):
        self.assertEqual(pt.names('accept_word'), ('AKCEPTUJĘ', 'ACCEPT'))
        self.assertEqual(pt.names('accept_all'), ('wszystkie', 'all'))
        self.assertEqual(pt.accept_word_line('pl', 'alpha', 3, '0123abcd', 'a1b2c3', None), 'AKCEPTUJĘ alpha v3 0123abcd-a1b2c3 wszystkie')
        self.assertEqual(pt.accept_word_line('en', 'alpha', 3, '0123abcd', 'a1b2c3', ['s2', 's3']), 'ACCEPT alpha v3 0123abcd-a1b2c3 s2 s3')
        for language in ('pl', 'en'):
            for screens in (None, ['s2']):
                line = pt.accept_word_line(language, 'alpha', 3, '0123abcd', 'a1b2c3', screens)
                parsed = self.parse(line)
                self.assertEqual((parsed['language'], parsed['all'], parsed['screens']), (language, screens is None, screens or []))


# ═════════════════════════════════════════════════════════════════════════════
# 2. Schemat rekordu, fold i scalanie w Pythonie (kontrakt p. 6)
# ═════════════════════════════════════════════════════════════════════════════

def chat_operation(**payload_changes):
    payload = {'scope': 'all', 'screens': {'s2': HASH}, 'iteration': 1, 'via': 'chat', 'who': ACCEPTOR,
               'quote': 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 wszystkie', 'offerId': OFFER_ID}
    for key, value in payload_changes.items():
        if value is ...:
            payload.pop(key, None)
        else:
            payload[key] = value
    return {'id': 'op-01', 'type': 'accept', 'at': '2026-11-30T10:00:00.000Z', 'by': 'agent', 'payload': payload}


class ChatSchemaTests(unittest.TestCase):
    def valid(self, operation, origin='file'):
        try:
            ps.validate_operation(operation, origin=origin)
        except ps.OperationError as error:
            return error.message
        return None

    def test_chat_needs_who_quote_and_offer_id(self):
        self.assertIsNone(self.valid(chat_operation()), 'control: a complete chat record')
        self.assertIsNone(self.valid(chat_operation(scope='screen', screens={'s2': HASH, 's3': HASH})))
        for key in ('who', 'quote', 'offerId'):
            with self.subTest(missing=key):
                self.assertIsNotNone(self.valid(chat_operation(**{key: ...})))
        for key, value in (('quote', ''), ('quote', 'x' * 501), ('quote', 5), ('offerId', 'xyz'), ('offerId', OFFER_ID.upper()),
                           ('who', ''), ('scope', 'project'), ('quote', 'AKCEPTUJĘ\nalpha')):
            with self.subTest(**{key: value}):
                self.assertIsNotNone(self.valid(chat_operation(**{key: value})))

    def test_quote_and_offer_id_only_with_chat(self):
        for via in ('ui', 'cli'):
            base = chat_operation(via=via, quote=..., offerId=...)
            self.assertIsNone(self.valid(base), 'control: %s without the chat fields' % via)
            for key, value in (('quote', 'AKCEPTUJĘ alpha v1 0123abcd-a1b2c3 wszystkie'), ('offerId', OFFER_ID)):
                with self.subTest(via=via, key=key):
                    operation = chat_operation(via=via, quote=..., offerId=...)
                    operation['payload'][key] = value
                    self.assertIsNotNone(self.valid(operation))

    def test_fold_takes_who_of_a_chat_record_as_the_author(self):
        entry = ps.fold_operations([chat_operation()])['acceptance']['s2']
        self.assertEqual((entry['who'], entry['by'], entry['via'], entry['scope']), (ACCEPTOR, 'agent', 'chat', 'all'))
        ui = ps.fold_operations([chat_operation(via='ui', quote=..., offerId=...)])['acceptance']['s2']
        self.assertEqual(ui['who'], 'agent', 'control: ui keeps by as the author')
        self.assertEqual(ps.accept_who_logins([chat_operation()]), [ACCEPTOR])
        self.assertEqual(ps.accept_who_logins([chat_operation(via='ui', quote=..., offerId=...)]), [])
        state = ps.acceptance_state(ps.fold_operations([chat_operation()]), {'s2': HASH})
        self.assertEqual(state['s2'], {'valid': True, 'who': ACCEPTOR, 'at': '2026-11-30T10:00:00.000Z', 'iteration': 1, 'via': 'chat'})

    def test_merge_takes_a_chat_record_and_refuses_a_broken_one(self):
        merged, added = ps.merge_operations([], [chat_operation()])
        self.assertEqual([item['id'] for item in added], ['op-01'])
        with self.assertRaises(ps.MergeConflict):
            ps.merge_operations([], [chat_operation(quote=...)])
        with self.assertRaises(ps.MergeConflict):
            ps.merge_operations([], [chat_operation(via='cli', offerId=...)])

    def test_chat_code_is_the_prefix_of_the_version(self):
        screens = {'s2': HASH, 's3': 'b' * 64}
        self.assertEqual(ps.chat_code(screens), ps.prototype_version(screens)[:8])
        self.assertRegex(ps.chat_code(screens), r'^[0-9a-f]{8}$')
        self.assertNotEqual(ps.chat_code({'s2': HASH}), ps.chat_code(screens))


class ManifestKeyTests(unittest.TestCase):
    def test_chat_accept_is_a_known_bool_key_true_by_default(self):
        self.assertIn('chat_accept', engine.KNOWN_KEYS)
        settings = engine.resolve_prototype_settings({}, Path('.'))
        self.assertIs(settings['chat_accept'], True)
        for value in (True, False):
            settings = engine.resolve_prototype_settings({'chat_accept': value}, Path('.'))
            self.assertEqual((settings['errors'], settings['warnings'], settings['chat_accept']), ([], [], value))
        for value in ('yes', 1, 0, None, 'false', []):
            with self.subTest(value=value):
                errors = engine.resolve_prototype_settings({'chat_accept': value}, Path('.'))['errors']
                self.assertTrue(any(error.startswith('prototype.chat_accept:') for error in errors), errors)


# ═════════════════════════════════════════════════════════════════════════════
# 3. Oferta (kontrakt p. 1 i 2)
# ═════════════════════════════════════════════════════════════════════════════

class OfferTests(ChatProject):
    def test_offer_of_every_screen_writes_the_file_and_prints_the_polish_line(self):
        before = self.journal()
        report = self.offer('alpha')
        code, tag = self.code(), self.tag()
        self.assertEqual(report['line'], f'AKCEPTUJĘ alpha v1 {code}-{tag} wszystkie')
        self.assertEqual((report['slug'], report['iteration'], report['code'], report['screens']), ('alpha', 1, code, ['s2', 's3']))
        self.assertEqual(report['tag'], report['offerId'][:6])
        self.assertIn(report['line'], report['message'])
        self.assertEqual(self.journal(), before, 'the offer writes nothing into comments.json')
        data = json.loads(self.offer_path().read_text(encoding='utf-8'))
        self.assertEqual((data['slug'], data['iteration'], data['code'], data['mode']), ('alpha', 1, code, 'all'))
        self.assertEqual(data['screens'], self.hashes())
        self.assertRegex(data['offerId'], r'^[0-9a-f]{32}$')
        self.assertEqual(report['offerId'], data['offerId'])
        created = datetime.strptime(data['createdAt'], '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc)
        expires = datetime.strptime(data['expiresAt'], '%Y-%m-%dT%H:%M:%S.%fZ').replace(tzinfo=timezone.utc)
        self.assertEqual(expires - created, timedelta(hours=24))
        self.assertEqual(report['expiresAt'], data['expiresAt'])

    def test_offer_of_chosen_screens_and_the_english_line(self):
        report = self.offer('alpha', 's3')
        self.assertEqual(report['line'], f'AKCEPTUJĘ alpha v1 {self.code(screens=["s3"])}-{self.tag()} s3')
        data = json.loads(self.offer_path().read_text(encoding='utf-8'))
        self.assertEqual((data['mode'], list(data['screens'])), ('screens', ['s3']))
        self.manifest['language'] = 'en'
        self.save()
        report = self.offer('alpha', 's3', 's2')
        self.assertEqual(report['line'], f'ACCEPT alpha v1 {self.code(screens=["s2", "s3"])}-{self.tag()} s2 s3')
        self.assertEqual(self.offer('beta')['line'], f'ACCEPT beta v1 {self.code("beta")}-{self.tag("beta")} all')

    def test_a_new_offer_replaces_the_previous_one(self):
        first = self.offer('alpha')
        second = self.offer('alpha', 's2')
        self.assertNotEqual(first['offerId'], second['offerId'])
        self.assertNotEqual(first['tag'], second['tag'])
        data = json.loads(self.offer_path().read_text(encoding='utf-8'))
        self.assertEqual((data['offerId'], data['mode']), (second['offerId'], 'screens'))
        self.assertEqual(sorted(path.name for path in self.offer_path().parent.iterdir()), ['alpha.json'])

    def test_offer_flags_conflict(self):
        for extra in (['--by', ACCEPTOR], ['--users', '.skillsync/prototype/users.json'], ['--all'], ['--project']):
            with self.subTest(extra=extra):
                self.refused(self.run_accept('alpha', '--offer', *extra), 'chat_flags_conflict')
        self.refused(self.run_accept('--offer', '--project'), 'chat_flags_conflict')
        self.assertFalse(self.offer_path().exists())
        self.offer('alpha')   # control

    def test_offer_refused_when_the_chat_path_is_off(self):
        self.set_prototype({'chat_accept': False})
        self.refused(self.run_accept('alpha', '--offer'), 'chat_accept_disabled')
        self.assertFalse(self.offer_path().exists())
        self.set_prototype({'chat_accept': True})
        self.offer('alpha')   # control

    def test_offer_bad_manifest_value_is_a_validation_error_before_the_list(self):
        self.set_prototype({'chat_accept': 'yes'})
        for args in (('alpha', '--offer'), ('alpha', '--offer', '--by', ACCEPTOR)):
            report = self.run_accept(*args)
            self.assertEqual(report['status'], 'BLOCKED')
            self.assertNotIn('error', report)
            self.assertIn('prototype.chat_accept', json.dumps(report['errors']))
        self.assertFalse(self.offer_path().exists())

    def test_offer_unknown_prototype_and_v1(self):
        for slug in ('nope', 'Bad_Slug'):
            with self.subTest(slug=slug):
                self.refused(self.run_accept(slug, '--offer'), 'unknown_prototype')
        self.refused(self.run_accept('old', '--offer'), 'needs_migration')
        self.assertFalse(self.offer_path('old').exists())
        self.offer('alpha')   # control

    def test_offer_unknown_and_ambiguous_screens(self):
        self.refused(self.run_accept('alpha', '--offer', '--screen', 's9'), 'unknown_screen')
        self.refused(self.run_accept('alpha', '--offer', '--screen', 's1'), 'unknown_screen')   # an example is not a screen to accept
        self.refused(self.run_accept('empty', '--offer'), 'unknown_screen')
        self.page('alpha', html=(R_HEAD + R_S1 + R_S2_V1 + R_S3 + R_S3_V2 + R_TAIL).replace('"demo"', '"alpha"'))
        self.refused(self.run_accept('alpha', '--offer', '--screen', 's3'), 'ambiguous_screen')
        self.assertFalse(self.offer_path().exists())
        report = self.offer('alpha')   # control: without --screen the ambiguous screen is left out and listed
        self.assertEqual(report['screens'], ['s2'])
        self.assertEqual(report['skippedScreens'], [{'slug': 'alpha', 'screen': 's3', 'reason': 'duplicate_id'}])
        self.assertTrue(report['line'].endswith(' wszystkie'))

    def test_offer_refused_while_the_agent_is_writing(self):
        self.proto('writing', 'alpha', 'start')
        self.refused(self.run_accept('alpha', '--offer'), 'writing_in_progress')
        self.assertFalse(self.offer_path().exists())
        self.proto('writing', 'alpha', 'done')
        self.offer('alpha')   # control

    def test_offer_write_failure_is_write_failed(self):
        target = self.offer_path().parent
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text('not a directory', encoding='utf-8')
        self.refused(self.run_accept('alpha', '--offer'), 'write_failed')
        target.unlink()
        self.offer('alpha')   # control

    def test_offer_os_error_is_blocked_not_a_traceback(self):
        """m3: OSError przy odczycie ekranów, blokadzie albo stanie prototypu = BLOCKED z kodem, bez oferty i bez wyjątku."""
        root, manifest = read_project(self.root)
        failures = (('screens', mock.patch.object(ps, 'screen_hashes', side_effect=PermissionError(13, 'Permission denied'))),
                    ('lock', mock.patch.object(ps.CommentsStore, 'lock', side_effect=PermissionError(13, 'Permission denied'))),
                    ('state', mock.patch.object(ps.CommentsStore, 'state', side_effect=OSError(5, 'I/O error'))))
        for name, patch in failures:
            with self.subTest(name), patch:
                report = engine.accept_prototype(root, manifest, slug='alpha', offer=True)
                self.assertEqual((report['status'], report.get('error')), ('BLOCKED', 'write_failed'), report)
                self.assertTrue(report['reason'].startswith('write_failed:'), report)
                self.assertFalse(self.offer_path().exists())
        self.offer('alpha')   # control

    @unittest.skipUnless(ROOTLESS, 'a directory without the right to write needs POSIX and a user other than root')
    def test_offer_without_the_right_to_write_the_lock_is_blocked(self):
        directory = self.proto_dir('alpha')
        lock = directory / 'comments.json.lock'
        if lock.exists():
            lock.unlink()
        os.chmod(directory, 0o500)
        try:
            report = self.run_accept('alpha', '--offer')
        finally:
            os.chmod(directory, 0o700)
        self.refused(report, 'write_failed')
        self.assertFalse(self.offer_path().exists())
        self.offer('alpha')   # control

    # -- Q9: znacznik oferty (kontrakt p. 1) -------------------------------
    def offer_in_process(self, slug='alpha'):
        root, manifest = read_project(self.root)
        return engine.accept_prototype(root, manifest, slug=slug, offer=True)

    def test_q9_the_offer_id_comes_from_the_cryptographic_generator(self):
        with mock.patch.object(engine.secrets, 'token_hex', return_value='9' * 32) as token:
            report = self.offer_in_process()
        token.assert_called_with(16)
        self.assertEqual((report['offerId'], report['tag']), ('9' * 32, '999999'))
        self.assertIn(f"{report['code']}-999999 ", report['line'])

    def test_q9_a_tag_repeating_the_previous_offer_is_drawn_again(self):
        ids = iter(['abcdef' + '0' * 26, 'abcdef' + '1' * 26, '123456' + '2' * 26])
        with mock.patch.object(engine, '_new_chat_offer_id', side_effect=lambda: next(ids)):
            first = self.offer_in_process()
            second = self.offer_in_process()
        self.assertEqual((first['offerId'], first['tag']), ('abcdef' + '0' * 26, 'abcdef'))
        self.assertEqual((second['offerId'], second['tag']), ('123456' + '2' * 26, '123456'), 'the repeated tag is drawn again')
        self.assertIn('-123456 ', second['line'])
        self.assertEqual(json.loads(self.offer_path().read_text(encoding='utf-8'))['offerId'], second['offerId'])

    def test_q9_a_tag_repeating_an_offer_of_the_journal_is_drawn_again(self):
        ids = iter(['abcdef' + '0' * 26, 'abcdef' + '3' * 26, '654321' + '4' * 26])
        with mock.patch.object(engine, '_new_chat_offer_id', side_effect=lambda: next(ids)):
            first = self.offer_in_process()
            self.assertEqual(self.chat(first['line'])['status'], 'PASS')
            self.assertFalse(self.offer_path().exists(), 'control: no previous offer, only the record in the journal')
            second = self.offer_in_process()
        self.assertEqual(second['tag'], '654321')
        self.assertEqual(self.chat(second['line'])['status'], 'PASS')   # control

    def test_q9_no_fresh_tag_is_write_failed_and_keeps_the_previous_offer(self):
        first = self.offer_in_process()
        saved = self.offer_path().read_bytes()
        same = first['tag'] + 'f' * 26
        with mock.patch.object(engine, '_new_chat_offer_id', return_value=same) as draw:
            report = self.offer_in_process()
        self.assertEqual((report['status'], report.get('error')), ('BLOCKED', 'write_failed'), report)
        self.assertGreater(draw.call_count, 1, 'the tag is drawn again before giving up')
        self.assertEqual(self.offer_path().read_bytes(), saved)
        with mock.patch.object(engine, '_new_chat_offer_id', side_effect=['not hex', 'A' * 32, '7' * 32]):
            report = self.offer_in_process()   # a value that is not 32 lower-case hex digits is drawn again
        self.assertEqual(report['offerId'], '7' * 32)

    def test_q9_outside_git_the_offer_adds_the_ignore_entry(self):
        ignore = self.root / '.gitignore'
        self.assertFalse(ignore.exists())
        report = self.offer('alpha')
        self.assertEqual(ignore.read_text(encoding='utf-8'), '.skillsync/\n')
        self.assertEqual(report['gitignore'], '.gitignore')
        ignore.write_bytes(b'node_modules/\r\n.skillsync/\r\nbuild/')
        report = self.offer('alpha')
        self.assertEqual(ignore.read_bytes(), b'node_modules/\r\n.skillsync/\r\nbuild/', 'an existing entry: the file stays byte for byte')
        self.assertNotIn('gitignore', report)

    def test_q9_an_ignore_file_that_cannot_be_written_is_a_warning(self):
        (self.root / '.gitignore').mkdir()
        report = self.offer('alpha')
        self.assertTrue(any('.gitignore' in item and '.skillsync/' in item for item in report.get('warnings', [])), report)
        self.assertTrue(self.offer_path().exists(), 'the offer is made anyway')

    def test_offer_needs_no_terminal_no_password_and_no_acceptor(self):
        self.set_acceptor(None)
        self.users_path.unlink()
        self.offer('alpha')


# ═════════════════════════════════════════════════════════════════════════════
# 4. Zapis słowem (kontrakt p. 4-7): sukces
# ═════════════════════════════════════════════════════════════════════════════

class ChatAcceptTests(ChatProject):
    def test_ak1_the_line_after_an_offer_records_the_acceptance_and_gate_passes(self):
        self.assertEqual(self.gate()['status'], 'FAIL', 'control: nothing accepted yet')
        offer = self.offer('alpha')
        report = self.chat(offer['line'])
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual((report['who'], report['via'], report['quote'], report['offerId']), (ACCEPTOR, 'chat', offer['line'], offer['offerId']))
        self.assertEqual(report['accepted'], [{'slug': 'alpha', 'screens': ['s2', 's3']}])
        self.assertEqual(report['machineConfig'], str(self.machine_config))
        (operation,) = self.accepts()
        self.assertEqual(operation['by'], 'agent')
        self.assertEqual(operation['payload'], {'scope': 'all', 'screens': self.hashes(), 'iteration': 1, 'via': 'chat', 'who': ACCEPTOR,
                                                'quote': offer['line'], 'offerId': offer['offerId']})
        self.assertFalse(self.offer_path().exists(), 'the offer is used up')
        self.assertEqual(self.gate()['status'], 'PASS')

    def test_a_list_of_screens_records_scope_screen(self):
        offer = self.offer('alpha', 's2', 's3')
        line = offer['line'].replace(' s2 s3', ' s3 s2')
        report = self.chat(line)
        self.assertEqual(report['status'], 'PASS', report)
        (operation,) = self.accepts()
        self.assertEqual((operation['payload']['scope'], operation['payload']['quote']), ('screen', line))
        offer = self.offer('beta', 's2')
        self.assertEqual(self.chat(offer['line'])['accepted'], [{'slug': 'beta', 'screens': ['s2']}])
        self.assertEqual(self.accepts('beta')[0]['payload']['screens'], {'s2': self.hashes('beta')['s2']})

    def test_ak13_english_line_passes_with_a_polish_manifest_and_the_quote_is_verbatim(self):
        offer = self.offer('alpha')
        line = '  accept   ALPHA v1 %s-%s ALL ' % (offer['code'].upper(), offer['tag'].upper())
        report = self.chat(line)
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual(self.accepts()[0]['payload']['quote'], line)

    def test_normalised_variants_pass(self):
        for variant in ('AKCEPTUJE alpha v1 {code} wszystkie', unicodedata.normalize('NFD', 'akceptuję alpha v1 {code} WSZYSTKIE')):
            with self.subTest(variant=variant):
                offer = self.offer('alpha')
                self.assertEqual(self.chat(variant.format(code=offer['code'] + '-' + offer['tag']))['status'], 'PASS')

    def test_ak3_a_change_after_the_record_makes_the_acceptance_stale(self):
        self.chat(self.offer('alpha')['line'])
        self.assertEqual(self.gate()['status'], 'PASS')
        self.page('alpha', s2=R_S2_V2)
        gate = self.gate()
        self.assertEqual(gate['status'], 'FAIL')
        self.assertIn({'slug': 'alpha', 'screen': 's2', 'reason': 'nieaktualna'},
                      [{key: item[key] for key in ('slug', 'screen', 'reason')} for item in gate['missing']])

    def test_ak13_config_from_skillsync_config_is_named_and_warned_about(self):
        report = self.chat(self.offer('alpha')['line'])
        self.assertEqual(report['machineConfig'], str(self.machine_config))
        self.assertTrue(any('SKILLSYNC_CONFIG' in item for item in report.get('warnings', [])), report)
        # control: the default config under HOME gives no such warning
        default = self.home / '.config' / 'skillsync' / 'config.yaml'
        default.parent.mkdir(parents=True)
        shutil.copyfile(self.machine_config, default)
        if POSIX:
            os.chmod(default, 0o600)
        # the offer reads the machine config: with the guard on and no SKILLSYNC_CONFIG it would be BLOCKED, so the guard is off only in this env (HOME is isolated)
        env = self.env(SKILLSYNC_CONFIG=None, SKILLSYNC_FORBID_REAL_CONFIG=None)
        report = self.chat(self.offer('beta', env=env)['line'], env=env)
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual(report['machineConfig'], str(default))
        self.assertFalse(any('SKILLSYNC_CONFIG' in item for item in report.get('warnings', [])), report)

    @unittest.skipUnless(POSIX, 'the TTY case needs a POSIX pseudo-terminal')
    def test_the_password_path_on_a_tty_without_by_is_refused_before_the_prompt(self):
        """m4: z terminalem i bez `--by` droga hasłowa odmawia jak przed zmianą (exit 2, nazwa `--by`), zanim zapyta o hasło."""
        self.outputs = []
        code, report, terminal = accept_tests.AcceptCliTests.run_on_tty(self, 'alpha', '--all', password=SECRET_PW)
        self.assertEqual((code, report['status']), (2, 'BLOCKED'), report)
        self.assertIn('--by', report['reason'])
        self.assertNotIn('Has', terminal, 'no password prompt without --by')
        self.assertEqual(self.accepts(), [])
        for text in self.outputs:
            self.assertNotIn(SECRET_PW, text)
        code, report, _ = accept_tests.AcceptCliTests.run_on_tty(self, 'alpha', '--all', '--by', ACCEPTOR, password=SECRET_PW)
        self.assertEqual((code, report['status']), (0, 'PASS'), report)   # control: with --by the password path accepts

    def argv(self, *args):
        return [sys.executable, str(CLI), 'prototype', 'accept', str(self.root), *args, '--json']

    def test_the_password_path_still_needs_by(self):
        report = self.run_accept('alpha', '--all')
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertIn(report.get('error'), ('tty_required', None))
        self.assertEqual(self.accepts(), [])


# ═════════════════════════════════════════════════════════════════════════════
# 5. Zapis słowem: każdy warunek z p. 4 w kolejności speca (AK2)
# ═════════════════════════════════════════════════════════════════════════════

class ChatRefusalTests(ChatProject):
    def assert_refused(self, line, code, *extra, slug='alpha', root=None):
        before = self.journal(slug)
        report = self.chat(line, *extra, root=root)
        self.refused(report, code)
        self.assertEqual(self.journal(slug), before, 'comments.json must not change')
        return report

    def control(self, slug='alpha', *screens, root=None):
        offer = self.offer(slug, *screens, root=root)
        report = self.chat(offer['line'], root=root)
        self.assertEqual(report['status'], 'PASS', report)
        return report

    # -- chat_flags_conflict --------------------------------------------
    def test_flags_conflict(self):
        line = self.offer('alpha')['line']
        for extra in (['--by', ACCEPTOR], ['--users', '.skillsync/prototype/users.json'], ['--screen', 's2'], ['--all'],
                      ['--project'], ['--offer'], ['alpha']):
            with self.subTest(extra=extra):
                self.assert_refused(line, 'chat_flags_conflict', *extra)
        self.assertTrue(self.offer_path().exists(), 'a refusal keeps the offer')
        self.assertEqual(self.chat(line)['status'], 'PASS')   # control

    # -- manifest -------------------------------------------------------
    def test_bad_manifest_value_comes_before_the_list(self):
        line = self.offer('alpha')['line']
        self.set_prototype({'chat_accept': 'yes'})
        for extra in ([], ['--by', ACCEPTOR]):
            report = self.chat(line, *extra)
            self.assertEqual(report['status'], 'BLOCKED')
            self.assertNotIn('error', report)
            self.assertIn('prototype.chat_accept', json.dumps(report['errors']))
        self.assertEqual(self.accepts(), [])
        self.set_prototype({})
        self.assertEqual(self.chat(line)['status'], 'PASS')   # control: the key is optional

    # -- chat_accept_disabled -------------------------------------------
    def test_ak5_disabled(self):
        line = self.offer('alpha')['line']
        self.set_prototype({'chat_accept': False})
        self.assert_refused(line, 'chat_accept_disabled')
        self.assert_refused('not a word', 'chat_accept_disabled')   # before the grammar
        self.set_prototype({'chat_accept': True})
        self.assertEqual(self.chat(line)['status'], 'PASS')   # control

    # -- chat_word_invalid ----------------------------------------------
    def test_ak4_word_invalid(self):
        line = self.offer('alpha')['line']
        code = f'{self.code()}-{self.tag()}'
        for bad in (line + '.', line + ' dzięki', 'Proszę: ' + line, line + '\n' + line, line.replace('wszystkie', 'all'),
                    f'AKCEPTUJĘ alpha v1 {code}', f'AKCEPTUJĘ alpha v1 {code} s2 s2', line + ' ' + 'x' * 500, ''):
            with self.subTest(bad=bad[:60]):
                self.assert_refused(bad, 'chat_word_invalid')
        self.set_acceptor(None)
        self.assert_refused(line + '.', 'chat_word_invalid')   # before the machine config
        self.set_acceptor(ACCEPTOR)
        self.assertEqual(self.chat(line)['status'], 'PASS')   # control

    # -- unknown_prototype, needs_migration -----------------------------
    def test_unknown_prototype_and_v1(self):
        line = self.offer('alpha')['line']
        self.assert_refused(line.replace(' alpha ', ' nope '), 'unknown_prototype')
        self.set_acceptor(None)
        self.assert_refused(line.replace(' alpha ', ' nope '), 'unknown_prototype')   # before the machine config
        self.set_acceptor(ACCEPTOR)
        self.assert_refused(line.replace(' alpha ', ' old '), 'needs_migration', slug='old')
        self.assertEqual(self.chat(line)['status'], 'PASS')   # control

    # -- machine config -------------------------------------------------
    def test_machine_config_unreadable(self):
        line = self.offer('alpha')['line']
        saved = self.machine_config.read_bytes()
        cases = {'missing': None, 'invalid yaml': 'prototype: [\n', 'a list': '- a\n- b\n', 'binary': '\udcff'}
        for name, text in cases.items():
            with self.subTest(name):
                if text is None:
                    self.machine_config.unlink()
                else:
                    self.machine_config.write_bytes(text.encode('utf-8', 'surrogateescape'))
                    if POSIX:
                        os.chmod(self.machine_config, 0o600)
                report = self.assert_refused(line, 'machine_config_unreadable')
                self.assertIn(str(self.machine_config), report['reason'])
                self.machine_config.write_bytes(saved)
                if POSIX:
                    os.chmod(self.machine_config, 0o600)
        self.assertEqual(self.chat(line)['status'], 'PASS')   # control

    @unittest.skipUnless(POSIX, 'the mode bits of the machine config are checked on POSIX (Windows: the ACL)')
    def test_ak2_machine_config_not_private(self):
        line = self.offer('alpha')['line']
        for mode in (0o644, 0o640, 0o604, 0o660):
            with self.subTest(mode=oct(mode)):
                os.chmod(self.machine_config, mode)
                report = self.assert_refused(line, 'machine_config_not_private')
                self.assertIn('chmod 600', report['reason'])
        os.chmod(self.machine_config, 0o644)
        self.users_path.unlink()
        self.assert_refused(line, 'machine_config_not_private')   # before the users file
        make_users(self.root, ACCOUNTS)
        os.chmod(self.machine_config, 0o600)
        self.assertEqual(self.chat(line)['status'], 'PASS')   # control

    # -- chat_acceptor_unset --------------------------------------------
    def test_chat_acceptor_unset(self):
        line = self.offer('alpha')['line']
        for value in (None, '', '   ', 5, ['celina@example.com'], {'login': ACCEPTOR}):
            with self.subTest(value=value):
                if value is None:
                    self.set_acceptor(None)
                else:
                    self.set_acceptor(value)
                report = self.assert_refused(line, 'chat_acceptor_unset')
                self.assertIn('prototype.chat_acceptor', report['reason'])
        self.set_acceptor(None)
        self.users_path.unlink()
        self.assert_refused(line, 'chat_acceptor_unset')   # before the users file
        make_users(self.root, ACCOUNTS)
        self.set_acceptor('  Celina@Example.com ')
        report = self.chat(line)
        self.assertEqual((report['status'], report['who']), ('PASS', ACCEPTOR))   # control: the login is normalised

    # -- users_unreadable, forbidden, password_change_required ----------
    def test_users_unreadable(self):
        line = self.offer('alpha')['line']
        saved = self.users_path.read_bytes()
        self.users_path.unlink()
        self.assert_refused(line, 'users_unreadable')
        self.users_path.write_text('{not json', encoding='utf-8')
        if POSIX:
            os.chmod(self.users_path, 0o600)
        self.assert_refused(line, 'users_unreadable')
        self.users_path.write_bytes(saved)
        if POSIX:
            os.chmod(self.users_path, 0o644)
            report = self.assert_refused(line, 'users_unreadable')   # too wide
            self.assertIn('chmod 600', report['reason'])
            os.chmod(self.users_path, 0o600)
        self.assertEqual(self.chat(line)['status'], 'PASS')   # control

    def test_forbidden_and_password_change_required(self):
        line = self.offer('alpha')['line']
        for login in ('ala@example.com', 'nikt@example.com'):
            with self.subTest(login=login):
                self.set_acceptor(login)
                self.assert_refused(line, 'forbidden')
        self.set_acceptor('nowy@example.com')
        self.assert_refused(line, 'password_change_required')
        self.proto('writing', 'alpha', 'start')
        self.set_acceptor('ala@example.com')
        self.assert_refused(line, 'forbidden')   # before writing_in_progress
        self.proto('writing', 'alpha', 'done')
        self.set_acceptor('dorota@example.com')
        report = self.chat(line)
        self.assertEqual((report['status'], report['who']), ('PASS', 'dorota@example.com'))   # control: developer may accept

    # -- writing_in_progress --------------------------------------------
    def test_writing_in_progress(self):
        line = self.offer('alpha')['line']
        self.proto('writing', 'alpha', 'start')
        self.assert_refused(line, 'writing_in_progress')
        self.offer_path().unlink()
        self.assert_refused(line, 'writing_in_progress')   # before the offer
        self.proto('writing', 'alpha', 'done')
        self.assert_refused(line, 'chat_offer_missing')
        self.control('alpha')

    # -- chat_offer_missing, chat_offer_expired -------------------------
    def test_ak10_offer_missing_used_or_broken(self):
        line = self.word()
        self.assert_refused(line, 'chat_offer_missing')   # no offer at all
        offer = self.offer('alpha')
        saved = self.offer_path().read_bytes()
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')
        self.assert_refused(offer['line'], 'chat_offer_missing')   # the same line again
        self.offer_path().write_bytes(saved)   # D5: the used offer file brought back
        report = self.assert_refused(offer['line'], 'chat_offer_missing')
        self.assertIn(offer['offerId'], report['reason'])
        self.assertEqual(len(self.accepts()), 1)
        for broken in (b'{', b'[]', b'{"slug": "alpha"}', saved.replace(b'"mode": "all"', b'"mode": "x"')):
            with self.subTest(broken=broken[:20]):
                self.offer_path().write_bytes(broken)
                self.assert_refused(offer['line'], 'chat_offer_missing')
        self.offer_path().unlink()
        self.offer_path().mkdir()
        self.assert_refused(offer['line'], 'chat_offer_missing')
        self.offer_path().rmdir()
        self.control('beta')

    def expire(self, slug='alpha', hours=25):
        data = json.loads(self.offer_path(slug).read_text(encoding='utf-8'))
        past = datetime.now(timezone.utc) - timedelta(hours=hours)
        data['createdAt'] = past.strftime('%Y-%m-%dT%H:%M:%S.') + '000Z'
        self.offer_path(slug).write_text(json.dumps(data), encoding='utf-8')

    def unaccept(self, slug='alpha', screens=('s2', 's3')):
        store = ps.CommentsStore(str(self.proto_dir(slug)), slug)
        store.transaction(lambda snapshot: {'type': 'unaccept', 'by': ACCEPTOR, 'payload': {'screens': list(screens)}})

    def assert_same_offer(self, first, second):
        """Ta sama treść, iteracja i tryb; inny `offerId` i znacznik (kontrakt p. 1)."""
        self.assertEqual((first['code'], first['iteration'], first['screens']), (second['code'], second['iteration'], second['screens']))
        self.assertNotEqual((first['offerId'], first['tag']), (second['offerId'], second['tag']))
        self.assertNotEqual(first['line'], second['line'])

    def test_ak10_q9_an_identical_new_offer_refuses_the_old_line(self):
        first = self.offer('alpha')
        second = self.offer('alpha')
        self.assert_same_offer(first, second)
        report = self.assert_refused(first['line'], 'chat_offer_missing')
        self.assertIn('tag', report['reason'])
        self.assertTrue(self.offer_path().exists(), 'a refused line keeps the current offer')
        self.assertEqual(self.chat(second['line'])['status'], 'PASS')   # control: the line of the new offer
        self.assert_refused(second['line'], 'chat_offer_missing')   # the same line again after the record
        self.assert_refused(first['line'], 'chat_offer_missing')
        self.assertEqual(len(self.accepts()), 1)

    def test_ak10_q9_after_expiry_a_new_offer_refuses_the_old_line(self):
        first = self.offer('alpha')
        self.expire()
        self.assert_refused(first['line'], 'chat_offer_expired')
        second = self.offer('alpha')
        self.assert_same_offer(first, second)
        self.assert_refused(first['line'], 'chat_offer_missing')
        self.assertEqual(self.chat(second['line'])['status'], 'PASS')   # control
        self.assertEqual(self.accepts()[0]['payload']['offerId'], second['offerId'])

    def test_ak10_q9_after_unaccept_a_new_offer_refuses_the_old_line(self):
        first = self.offer('alpha')
        self.assertEqual(self.chat(first['line'])['status'], 'PASS')
        self.assertEqual(self.gate()['status'], 'PASS')
        self.unaccept()
        self.assertEqual(self.gate()['status'], 'FAIL', 'control: unaccept removed the acceptance')
        self.assert_refused(first['line'], 'chat_offer_missing')   # no offer
        second = self.offer('alpha')
        self.assert_same_offer(first, second)
        self.assert_refused(first['line'], 'chat_offer_missing')   # the old line against the new offer
        self.assertEqual(self.gate()['status'], 'FAIL')
        self.assertEqual(self.chat(second['line'])['status'], 'PASS')   # control
        self.assertEqual(self.gate()['status'], 'PASS')
        self.assertEqual([item['payload']['offerId'] for item in self.accepts()], [first['offerId'], second['offerId']])

    def test_q9_the_tag_is_checked_with_the_offer_before_its_age(self):
        """Kontrakt p. 4: inny znacznik = `chat_offer_missing` na pozycji tego kodu (przed `chat_offer_expired` i dalszymi)."""
        offer = self.offer('alpha', 's2')
        other = 'ffffff' if offer['tag'] != 'ffffff' else '000000'
        wrong = offer['line'].replace('-' + offer['tag'], '-' + other)
        self.assert_refused(wrong, 'chat_offer_missing')
        self.assert_refused(wrong.replace(' s2', ' s3').replace(' v1 ', ' v2 '), 'chat_offer_missing')   # other screens and iteration too
        self.proto('writing', 'alpha', 'start')
        self.assert_refused(wrong, 'writing_in_progress')   # after writing_in_progress
        self.proto('writing', 'alpha', 'done')
        self.set_acceptor(None)
        self.assert_refused(wrong, 'chat_acceptor_unset')
        self.set_acceptor(ACCEPTOR)
        self.expire()
        self.assert_refused(wrong, 'chat_offer_missing')   # before chat_offer_expired
        self.assert_refused(offer['line'], 'chat_offer_expired')   # control: the right tag reaches the age

    def test_q9_a_line_without_a_tag_or_with_a_broken_one_is_word_invalid(self):
        offer = self.offer('alpha')
        code, tag = offer['code'], offer['tag']
        for bad in (offer['line'].replace(f'{code}-{tag}', code), offer['line'].replace(f'-{tag}', f'-{tag[:5]}'),
                    offer['line'].replace(f'-{tag}', f'-{tag}0'), offer['line'].replace(f'-{tag}', '-zzzzzz'),
                    offer['line'].replace(f'-{tag}', f' {tag}'), offer['line'].replace(f'-{tag}', f'-{offer["offerId"]}')):
            with self.subTest(bad=bad):
                self.assert_refused(bad, 'chat_word_invalid')
        self.set_acceptor(None)
        self.assert_refused(offer['line'].replace(f'{code}-{tag}', code), 'chat_word_invalid')   # before the machine config
        self.set_acceptor(ACCEPTOR)
        self.assertTrue(self.offer_path().exists())
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')   # control

    def test_ak4_slug_other_than_the_offer(self):
        offer = self.offer('alpha')
        self.assert_refused(offer['line'].replace(' alpha ', ' beta '), 'chat_offer_missing', slug='beta')
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')   # control

    def test_ak3_expired_offer(self):
        offer = self.offer('alpha')
        data = json.loads(self.offer_path().read_text(encoding='utf-8'))
        past = datetime.now(timezone.utc) - timedelta(hours=24, seconds=5)
        data['createdAt'] = past.strftime('%Y-%m-%dT%H:%M:%S.') + '000Z'
        self.offer_path().write_text(json.dumps(data), encoding='utf-8')
        self.assert_refused(offer['line'], 'chat_offer_expired')
        data['expiresAt'] = '2999-01-01T00:00:00.000Z'   # the expiry comes from createdAt, not from the stored expiresAt
        self.offer_path().write_text(json.dumps(data), encoding='utf-8')
        self.assert_refused(offer['line'], 'chat_offer_expired')
        recent = datetime.now(timezone.utc) - timedelta(hours=23, minutes=59)
        data['createdAt'] = recent.strftime('%Y-%m-%dT%H:%M:%S.') + '000Z'
        self.offer_path().write_text(json.dumps(data), encoding='utf-8')
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')   # control: younger than 24 h

    # -- screens_changed ------------------------------------------------
    def test_d2_screens_changed_by_mode_and_list(self):
        code_all, code_s2 = self.code(), self.code(screens=['s2'])
        tag = self.offer('alpha')['tag']
        self.assert_refused(f'AKCEPTUJĘ alpha v1 {code_all}-{tag} s2 s3', 'screens_changed')   # every screen offered, a list typed
        tag = self.offer('alpha', 's2', 's3')['tag']
        self.assert_refused(f'AKCEPTUJĘ alpha v1 {code_all}-{tag} wszystkie', 'screens_changed')   # a list offered, wszystkie typed
        tag = self.offer('alpha', 's2')['tag']
        self.assert_refused(f'AKCEPTUJĘ alpha v1 {code_s2}-{tag} s3', 'screens_changed')
        self.assert_refused(f'AKCEPTUJĘ alpha v1 {code_s2}-{tag} s2 s3', 'screens_changed')
        self.assert_refused(f'AKCEPTUJĘ alpha v1 {code_s2}-{tag} s9', 'screens_changed')
        self.assertEqual(self.chat(f'AKCEPTUJĘ alpha v1 {code_s2}-{tag} S2')['status'], 'PASS')   # control: the same list, any case

    def test_ak10_replaced_offer_line_is_refused(self):
        first = self.offer('alpha')
        second = self.offer('alpha', 's2')
        self.assert_refused(first['line'], 'chat_offer_missing')   # Q9: the tag of the replaced offer
        tagged = first['line'].replace('-' + first['tag'], '-' + second['tag'])
        self.assert_refused(tagged, 'screens_changed')   # control: with the current tag the next condition decides
        self.assertEqual(self.chat(second['line'])['status'], 'PASS')

    def test_screen_of_the_offer_vanished(self):
        offer = self.offer('alpha')
        self.page('alpha', html=(R_HEAD + R_S1 + R_S2_V1 + R_TAIL).replace('"demo"', '"alpha"'))
        self.assert_refused(offer['line'], 'screens_changed')
        offer = self.offer('alpha', 's2')
        self.page('alpha', html=(R_HEAD + R_S1 + R_S2_V1 + R_S2_V2 + R_TAIL).replace('"demo"', '"alpha"'))   # s2 became ambiguous
        self.assert_refused(offer['line'], 'screens_changed')
        self.page('alpha')
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')   # control

    # -- iteration_changed ----------------------------------------------
    def test_iteration_changed(self):
        offer = self.offer('alpha')
        self.assert_refused(offer['line'].replace(' v1 ', ' v2 '), 'iteration_changed')
        self.proto('iterate', 'alpha')
        self.assert_refused(offer['line'], 'iteration_changed')
        offer = self.offer('alpha')
        self.assertIn(' v2 ', offer['line'])
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')   # control
        self.assertEqual(self.accepts()[-1]['payload']['iteration'], 2)

    # -- code_mismatch --------------------------------------------------
    def test_ak3_code_mismatch_after_a_change_and_an_old_line_after_a_new_offer(self):
        old = self.offer('alpha')
        self.assert_refused(old['line'].replace(old['code'], 'ffffffff' if old['code'] != 'ffffffff' else '00000000'), 'code_mismatch')
        self.page('alpha', s2=R_S2_V2)
        self.assert_refused(old['line'], 'code_mismatch')   # the screen changed after the offer
        new = self.offer('alpha')
        self.assertNotEqual(new['code'], old['code'])
        self.assert_refused(old['line'], 'chat_offer_missing')   # AK3: the old line after a new offer on the changed content (other tag)
        self.assert_refused(old['line'].replace('-' + old['tag'], '-' + new['tag']), 'code_mismatch')   # AK3: the current tag, the old content
        self.assertEqual(self.chat(new['line'])['status'], 'PASS')   # control
        self.assertEqual(self.accepts()[0]['payload']['screens'], self.hashes())

    def test_code_mismatch_with_a_tampered_offer(self):
        offer = self.offer('alpha')
        data = json.loads(self.offer_path().read_text(encoding='utf-8'))
        forged = '0' * 8 if offer['code'] != '0' * 8 else '1' * 8
        data['code'] = forged
        self.offer_path().write_text(json.dumps(data), encoding='utf-8')
        self.assert_refused(offer['line'].replace(offer['code'], forged), 'code_mismatch')
        self.assert_refused(offer['line'], 'code_mismatch')
        data['code'] = offer['code']
        data['screens'] = dict(data['screens'], s2=HASH)   # a hash of the offer other than the current one
        data['code'] = ps.chat_code(data['screens'])
        self.offer_path().write_text(json.dumps(data), encoding='utf-8')
        self.assert_refused(offer['line'].replace(offer['code'], data['code']), 'code_mismatch')
        self.control('alpha')

    def test_ak13_migrate_between_the_offer_and_the_word(self):
        stale = self.proto_dir('alpha') / 'components.css'
        stale.write_text(stale.read_text(encoding='utf-8') + '\n/* older copy */\n', encoding='utf-8')
        offer = self.offer('alpha')
        before = self.hashes()
        self.proto('migrate', 'alpha', '--assets', self.assets)
        self.assertNotEqual(self.hashes(), before, 'migrate refreshed an asset of the hash')
        self.assert_refused(offer['line'], 'code_mismatch')
        self.control('alpha')

    def test_expired_comes_before_screens_changed_and_iteration_changed(self):
        """m4: wygasła oferta daje `chat_offer_expired`, choć linia ma też inne ekrany i iteracja się zmieniła."""
        offer = self.offer('alpha', 's2')
        data = json.loads(self.offer_path().read_text(encoding='utf-8'))
        fresh = dict(data)
        past = datetime.now(timezone.utc) - timedelta(hours=25)
        data['createdAt'] = past.strftime('%Y-%m-%dT%H:%M:%S.') + '000Z'
        self.offer_path().write_text(json.dumps(data), encoding='utf-8')
        self.proto('iterate', 'alpha')
        both = offer['line'].replace(' s2', ' s3').replace(' v1 ', ' v2 ')
        self.assert_refused(both, 'chat_offer_expired')                                  # screens and iteration differ too
        self.assert_refused(offer['line'].replace(' s2', ' s3'), 'chat_offer_expired')   # screens differ
        self.assert_refused(offer['line'], 'chat_offer_expired')                         # iteration differs
        self.offer_path().write_text(json.dumps(fresh), encoding='utf-8')
        self.assert_refused(offer['line'].replace(' s2', ' s3'), 'screens_changed')      # control: not expired, the next condition
        self.assert_refused(offer['line'], 'iteration_changed')

    def test_manifest_chat_acceptor_is_ignored(self):
        """m4, kontrakt p. 7: `prototype.chat_acceptor` liczy się tylko w configu maszyny; w manifeście nie zastępuje braku."""
        line = self.offer('alpha')['line']
        self.set_acceptor(None)
        self.set_prototype({'chat_acceptor': ACCEPTOR})
        report = self.assert_refused(line, 'chat_acceptor_unset')
        self.assertIn(str(self.machine_config), report['reason'])
        self.set_acceptor('dorota@example.com')
        report = self.chat(line)
        self.assertEqual((report['status'], report['who']), ('PASS', 'dorota@example.com'), report)   # the machine config wins
        self.assertEqual(self.accepts()[-1]['payload']['who'], 'dorota@example.com')

    # -- order of the list ----------------------------------------------
    def test_order_of_the_conditions(self):
        line = self.offer('alpha')['line']
        self.set_prototype({'chat_accept': False})
        self.assert_refused(line + '.', 'chat_flags_conflict', '--by', ACCEPTOR)
        self.assert_refused(line + '.', 'chat_accept_disabled')
        self.set_prototype({})
        saved = self.machine_config.read_bytes()
        self.machine_config.unlink()
        self.assert_refused(line.replace(' alpha ', ' old '), 'needs_migration', slug='old')
        self.assert_refused(line, 'machine_config_unreadable')
        self.machine_config.write_bytes(saved)
        self.set_acceptor(None)
        self.users_path.unlink()
        self.assert_refused(line, 'chat_acceptor_unset')
        self.set_acceptor(ACCEPTOR)
        self.assert_refused(line, 'users_unreadable')
        make_users(self.root, ACCOUNTS)
        self.offer_path().unlink()
        self.proto('iterate', 'alpha')
        self.assert_refused(line, 'chat_offer_missing')
        offer = self.offer('alpha', 's2')
        self.proto('iterate', 'alpha')
        self.page('alpha', s2=R_S2_V2)
        self.assert_refused(offer['line'].replace(' s2', ' wszystkie'), 'screens_changed')
        self.assert_refused(offer['line'], 'iteration_changed')
        offer = self.offer('alpha', 's2')
        self.page('alpha')
        self.assert_refused(offer['line'], 'code_mismatch')


# ═════════════════════════════════════════════════════════════════════════════
# 6. Transakcja: zużycie oferty i błędy zapisu (D1, D4), w procesie
# ═════════════════════════════════════════════════════════════════════════════

class ChatTransactionTests(ChatProject):
    def accept(self, **kwargs):
        root, manifest = read_project(self.root)
        return engine.accept_prototype(root, manifest, **kwargs)

    def test_d1_write_failure_of_the_journal_after_the_offer_is_used(self):
        offer = self.offer('alpha')
        before = self.journal()
        with mock.patch.object(ps, 'atomic_write_bytes', side_effect=OSError('disk full')):
            report = self.accept(chat=offer['line'])
        self.assertEqual((report['status'], report['error']), ('BLOCKED', 'write_failed'), report)
        self.assertEqual(self.journal(), before)
        self.assertFalse(self.offer_path().exists(), 'the offer is used up before the record is written')
        self.refused(self.chat(offer['line']), 'chat_offer_missing')

    def test_d1_size_limit_keeps_the_offer(self):
        """m1: `comments.json` na limicie rozmiaru = `write_failed` przed zużyciem oferty; oferta zostaje, linia przechodzi później."""
        offer = self.offer('alpha')
        before = self.journal()
        size = len(before or b'')
        real_store = engine._store
        with mock.patch.object(engine, '_store', lambda directory, slug: ps.CommentsStore(str(directory), slug, max_bytes=size)):
            report = self.accept(chat=offer['line'])
        self.assertEqual((report['status'], report['error']), ('BLOCKED', 'write_failed'), report)
        self.assertEqual(self.journal(), before)
        self.assertTrue(self.offer_path().exists(), 'a refused write must not use the offer up')
        self.assertIs(engine._store, real_store)
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')   # control

    def test_d1_invalid_operation_keeps_the_offer(self):
        """m1: operacja odrzucona przez schemat = `write_failed` przed zużyciem oferty."""
        offer = self.offer('alpha')
        before = self.journal()
        with mock.patch.object(ps, 'validate_operation', side_effect=ps.OperationError(400, 'invalid_request', 'payload.who is too long')):
            report = self.accept(chat=offer['line'])
        self.assertEqual((report['status'], report['error']), ('BLOCKED', 'write_failed'), report)
        self.assertIn('payload.who is too long', report['reason'])
        self.assertEqual(self.journal(), before)
        self.assertTrue(self.offer_path().exists(), 'a refused write must not use the offer up')
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')   # control

    @unittest.skipUnless(ROOTLESS, 'a read-only directory needs POSIX and a user other than root')
    def test_d1_removal_failure_of_the_offer_is_write_failed_without_an_acceptance(self):
        offer = self.offer('alpha')
        before = self.journal()
        directory = self.offer_path().parent
        os.chmod(directory, 0o500)
        try:
            report = self.chat(offer['line'])
        finally:
            os.chmod(directory, 0o700)
        self.refused(report, 'write_failed')
        self.assertEqual(self.journal(), before)
        self.assertTrue(self.offer_path().exists())
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')   # control

    def test_d4_offer_and_use_hold_the_prototype_lock(self):
        offer = self.offer('alpha')
        state = {'held': False, 'slugs': [], 'unlink': [], 'write': []}
        original = ps.CommentsStore.lock

        class Tracked(object):
            def __init__(self, inner):
                self.inner = inner

            def __enter__(self):
                value = self.inner.__enter__()
                state['held'] = True
                return value

            def __exit__(self, *details):
                state['held'] = False
                return self.inner.__exit__(*details)

        def spy(store):
            state['slugs'].append(store.slug)
            return Tracked(original(store))

        real_unlink, real_write = os.unlink, engine.atomic_write

        def watch_unlink(path, *args, **kwargs):
            if str(path).endswith(os.path.join('chat-offers', 'alpha.json')):
                state['unlink'].append(state['held'])
            return real_unlink(path, *args, **kwargs)

        def watch_write(path, content):
            if str(path).endswith(os.path.join('chat-offers', 'alpha.json')):
                state['write'].append(state['held'])
            return real_write(path, content)

        with mock.patch.object(ps.CommentsStore, 'lock', spy), mock.patch.object(engine.os, 'unlink', watch_unlink):
            report = self.accept(chat=offer['line'])
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual((state['slugs'], state['unlink']), (['alpha'], [True]), 'the offer is removed under the lock of comments.json')
        state['slugs'].clear()
        with mock.patch.object(ps.CommentsStore, 'lock', spy), mock.patch.object(engine, 'atomic_write', watch_write):
            report = self.accept(slug='alpha', offer=True)
        self.assertEqual((report['status'], state['slugs'], state['write']), ('PASS', ['alpha'], [True]))


# ═════════════════════════════════════════════════════════════════════════════
# 7. Konta z głównego checkoutu (kontrakt p. 7, D3, AK11)
# ═════════════════════════════════════════════════════════════════════════════

def git(cwd, *args):
    env = {key: value for key, value in os.environ.items() if not key.startswith('GIT_')}
    env.update({'GIT_CONFIG_NOSYSTEM': '1', 'GIT_CONFIG_GLOBAL': os.devnull})
    result = subprocess.run(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.com', '-c', 'init.defaultBranch=main',
                             '-c', 'commit.gpgsign=false', *args], cwd=str(cwd), capture_output=True, text=True, timeout=60, env=env)
    if result.returncode != 0:
        raise AssertionError(result.stdout + result.stderr)
    return result


@unittest.skipUnless(shutil.which('git'), 'git is needed for the worktree cases')
class MainCheckoutAccountsTests(ChatProject):
    def commit_project(self, top):
        (Path(top) / '.gitignore').write_text('.skillsync/\nproject/.skillsync/\n', encoding='utf-8')
        git(top, 'init', '-q')
        git(top, 'add', '-A')
        git(top, 'commit', '-q', '-m', 'init')

    def test_a_worktree_reads_the_accounts_of_the_main_checkout(self):
        self.commit_project(self.root)
        worktree = self.base / 'wt'
        git(self.root, 'worktree', 'add', '-q', '-b', 'side', str(worktree))
        self.assertFalse((worktree / '.skillsync' / 'prototype' / 'users.json').exists())
        make_users(worktree, [(ACCEPTOR, 'commenter', SECRET_PW)])   # its own file is not read
        offer = self.offer('alpha', root=worktree)
        self.assertTrue(self.offer_path(root=worktree).exists(), 'the offer lives in the project of the command')
        self.assertFalse(self.offer_path().exists())
        report = self.chat(offer['line'], root=worktree)
        self.assertEqual((report['status'], report['who']), ('PASS', ACCEPTOR), report)
        self.assertEqual(self.accepts(), [], 'the main checkout keeps its own journal')
        saved = self.users_path.read_bytes()
        self.users_path.unlink()
        offer = self.offer('beta', root=worktree)
        report = self.chat(offer['line'], root=worktree)
        self.refused(report, 'users_unreadable')
        self.users_path.write_bytes(saved)
        if POSIX:
            os.chmod(self.users_path, 0o600)
        self.assertEqual(self.chat(offer['line'], root=worktree)['status'], 'PASS')   # control

    def test_d3_project_in_a_subdirectory_of_the_repository(self):
        self.commit_project(self.base)
        worktree = self.base / 'wt2'
        git(self.base, 'worktree', 'add', '-q', '-b', 'side', str(worktree))
        project = worktree / 'project'
        self.assertTrue((project / '.github' / '.skillsync.yaml').exists())
        offer = self.offer('alpha', root=project)
        report = self.chat(offer['line'], root=project)
        self.assertEqual((report['status'], report['who']), ('PASS', ACCEPTOR), report)
        offer = self.offer('beta')   # control: the main checkout itself, from the project subdirectory
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')

    def test_d3_damaged_link_and_bare_repository_are_users_unreadable(self):
        self.commit_project(self.root)
        worktree = self.base / 'wt'
        git(self.root, 'worktree', 'add', '-q', '-b', 'side', str(worktree))
        make_users(worktree, ACCOUNTS)
        offer = self.offer('alpha', root=worktree)
        link = (worktree / '.git').read_text(encoding='utf-8')
        rewrite(worktree / '.git', 'gitdir: ' + str(self.base / 'gone' / 'worktrees' / 'wt') + '\n')
        self.refused(self.chat(offer['line'], root=worktree), 'users_unreadable')
        rewrite(worktree / '.git', 'not a link\n')
        self.refused(self.chat(offer['line'], root=worktree), 'users_unreadable')
        rewrite(worktree / '.git', link)
        self.assertEqual(self.chat(offer['line'], root=worktree)['status'], 'PASS')   # control
        bare = self.base / 'bare.git'
        git(self.base, 'clone', '-q', '--bare', str(self.root), str(bare))
        from_bare = self.base / 'from-bare'
        git(bare, 'worktree', 'add', '-q', '-b', 'other', str(from_bare))
        make_users(from_bare, ACCOUNTS)
        offer = self.offer('alpha', root=from_bare)
        report = self.chat(offer['line'], root=from_bare)
        self.refused(report, 'users_unreadable')

    def test_q9_in_git_the_offer_adds_the_ignore_entry_when_missing(self):
        """Kontrakt p. 1: `chat-offers/` poza gitem; brak reguły = komenda dopisuje `.skillsync/` (wpis `link`) do `.gitignore` projektu."""
        ignore = self.root / '.gitignore'
        ignore.write_text('node_modules/\n', encoding='utf-8')
        git(self.root, 'init', '-q')
        report = self.offer('alpha')
        self.assertEqual(report['gitignore'], '.gitignore')
        self.assertEqual(ignore.read_text(encoding='utf-8'), 'node_modules/\n.skillsync/\n')
        git(self.root, 'check-ignore', '-q', '--', '.skillsync/prototype/chat-offers/alpha.json')
        status = git(self.root, 'status', '--porcelain', '--untracked-files=all').stdout
        self.assertNotIn('chat-offers', status)
        self.assertNotIn('gitignore', self.offer('alpha'), 'control: the entry is there now')

    def test_q9_an_ignore_rule_of_the_repository_leaves_the_files_alone(self):
        self.commit_project(self.base)   # base/.gitignore ignores project/.skillsync/
        before = (self.base / '.gitignore').read_bytes()
        self.assertFalse((self.root / '.gitignore').exists())
        report = self.offer('alpha')
        self.assertNotIn('gitignore', report)
        self.assertFalse((self.root / '.gitignore').exists(), 'no ignore file in the project when a rule already covers the offer')
        self.assertEqual((self.base / '.gitignore').read_bytes(), before)
        self.assertEqual(self.chat(report['line'])['status'], 'PASS')   # control

    def test_outside_git_the_project_file_is_read(self):
        self.assertFalse(any((parent / '.git').exists() for parent in [self.root, *self.root.parents]))
        self.assertEqual(self.chat(self.offer('alpha')['line'])['status'], 'PASS')


if __name__ == '__main__':
    unittest.main()
