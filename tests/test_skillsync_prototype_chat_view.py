"""Akceptacja słowem w czacie: widok i źródło (CORE-2101-ACCEPTWORD, faza F2).

Kontrakt: docs/specs/2026-11-30-core-2101-acceptword.md, p. 2, 6 i 10; AK7, AK11, AK12; D7 planu.  Testy obserwują odpowiedź
`GET …/operations` prawdziwego serwera prototypów (127.0.0.1, port z puli testów), raporty `prototype gate`, `prototype comments`,
`skillsync doctor`, `prototype accept --offer` oraz widok szczegółu prototypu strony statusu.  Ofertę i zapis robi CLI fazy F1.
Wszystko na katalogu tymczasowym z własnym `SKILLSYNC_CONFIG` i `HOME`.
"""
import io
import json
import os
import subprocess
import sys
import threading
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow.dashboard import http as dashboard_http  # noqa: E402
from skillsync_workflow import prototype as engine  # noqa: E402
from skillsync_workflow import prototype_server as ps  # noqa: E402
from tests.serve_start import bind_free  # noqa: E402
from tests.test_skillsync_dashboard_server import free_port  # noqa: E402
from tests.test_skillsync_prototype import CLI  # noqa: E402
from tests.test_skillsync_prototype_chat_accept import ACCEPTOR, SECRET_PW, ChatProject, git  # noqa: E402
from tests.test_skillsync_prototype_server import ITER, Client  # noqa: E402
from tests.test_skillsync_prototype_server import setUpModule, tearDownModule  # noqa: E402,F401  (strażnik katalogu tymczasowego)
from tests.test_skillsync_prototype_server import R_S3_V2, raw_at, raw_id, write_journal  # noqa: E402
from tests.test_skillsync_prototype_chat_accept import page_for  # noqa: E402
from tests.test_skillsync_prototype_engine import engine_v2_js, find_node  # noqa: E402  (functions only: no test class is collected twice)
from skillsync_workflow import protocol_tokens  # noqa: E402

COMMENTER = 'ala@example.com'
ENGINE = ROOT / 'tests' / 'fixtures' / 'prototype' / 'engine-v2' / 'prototype.js'   # = the engine of the library (its freshness test)
DAY_S = 24 * 3600


def mutated_server(source):
    """A copy of the stand-alone server module from `source` (a mutant of a test): it imports nothing of the package, so it runs alone."""
    module = types.ModuleType('prototype_server_mutant')
    exec(compile(source, 'prototype_server_mutant.py', 'exec'), module.__dict__)
    return module


class ServedChatProject(ChatProject):
    """`ChatProject` z serwerem prototypów w wątku: katalog prototypów projektu, konta projektu, katalog ofert projektu."""

    def setUp(self):
        super().setUp()
        self._servers = []
        self.addCleanup(self.stop_servers)

    def stop_servers(self):
        for server, thread in reversed(self._servers):
            server.shutdown()
            server.server_close()
            thread.join(10)
        self._servers = []

    def serve(self, offers=True, redact=False, shift_s=0):
        """Serwer na 127.0.0.1; `offers` False = bez katalogu ofert (np. inny host), `shift_s` przesuwa jego zegar względem czasu ofert."""
        values = dict(host='127.0.0.1', clock=lambda: time.time() + shift_s, pbkdf2_iterations=ITER, log=None, git_checks=False,
                      source_writes=False, redact_anonymous=redact)
        if offers:
            values['chat_offers'] = str(self.root / '.skillsync' / 'prototype' / 'chat-offers')
        server, _port = bind_free(lambda port: ps.make_server(ps.ServerConfig(str(self.protos), str(self.users_path), port=port, **values)),
                                  free_port)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        self._servers.append((server, thread))
        return server

    def read(self, server, slug='alpha', login=None):
        client = Client(server)
        if login is not None:
            response = client.login(login, SECRET_PW)
            self.assertEqual(response.status, 200, response.text)
        response = client.operations(slug)
        self.assertEqual(response.status, 200, response.text)
        return response.json


# ═════════════════════════════════════════════════════════════════════════════
# 1. `chatCode` i oferta na stronie (p. 2, AK11, AK12)
# ═════════════════════════════════════════════════════════════════════════════

class ChatCodeTests(ServedChatProject):
    def test_ak11_the_code_of_the_page_is_the_code_of_the_cli(self):
        server = self.serve()
        offer = self.offer('alpha')
        body = self.read(server, login=COMMENTER)
        self.assertEqual(body['chatCode'], offer['code'])
        self.assertEqual(body['chatCode'], ps.chat_code(self.hashes()))
        self.assertEqual(body['chatCode'], body['version'][:8], 'the code is the prefix of the version of all screens')
        chosen = self.offer('alpha', 's3')
        body = self.read(server, login=COMMENTER)
        self.assertEqual(body['chatCode'], offer['code'], 'chatCode is always the code of all screens')
        self.assertNotEqual(chosen['code'], body['chatCode'], 'control: the code of one screen is another')
        self.assertEqual(body['chatOffer']['code'], chosen['code'])

    def test_every_reader_gets_the_code(self):
        server = self.serve(redact=True)
        self.assertEqual(self.read(server)['chatCode'], ps.chat_code(self.hashes()))


class ChatOfferViewTests(ServedChatProject):
    def test_ak12_the_page_shows_the_current_offer_of_the_slug(self):
        server = self.serve()
        self.assertIsNone(self.read(server, login=COMMENTER)['chatOffer'], 'control: no offer yet')
        offer = self.offer('alpha')
        shown = self.read(server, login=COMMENTER)['chatOffer']
        self.assertEqual(shown, {'slug': 'alpha', 'iteration': 1, 'mode': 'all', 'screens': ['s2', 's3'], 'code': offer['code'],
                                 'tag': offer['tag'], 'createdAt': shown['createdAt'], 'expiresAt': offer['expiresAt'],
                                 'line': offer['line'], 'current': True})
        self.assertNotIn('offerId', shown, 'the page needs the tag, not the whole offerId')
        self.assertIsNone(self.read(server, 'beta', login=COMMENTER)['chatOffer'], 'an offer of another slug is not shown')

    def test_ak12_a_replaced_offer_is_not_shown(self):
        server = self.serve()
        first = self.offer('alpha')
        second = self.offer('alpha', 's3')
        shown = self.read(server, login=COMMENTER)['chatOffer']
        self.assertEqual((shown['tag'], shown['mode'], shown['screens'], shown['line']), (second['tag'], 'screens', ['s3'], second['line']))
        self.assertNotEqual(shown['tag'], first['tag'])

    def test_ak12_a_used_offer_is_not_shown_even_when_its_file_comes_back(self):
        server = self.serve()
        offer = self.offer('alpha')
        saved = self.offer_path().read_bytes()
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')
        self.assertIsNone(self.read(server, login=COMMENTER)['chatOffer'])
        self.offer_path().write_bytes(saved)   # the file of an offer whose offerId is already in the journal
        self.assertIsNone(self.read(server, login=COMMENTER)['chatOffer'])
        self.offer('alpha')
        self.assertIsNotNone(self.read(server, login=COMMENTER)['chatOffer'], 'control: a new offer is shown')

    def test_ak12_an_expired_offer_is_not_shown(self):
        self.offer('alpha')
        late = self.serve(shift_s=DAY_S + 60)
        self.assertIsNone(self.read(late, login=COMMENTER)['chatOffer'])
        early = self.serve(shift_s=DAY_S - 3600)
        self.assertIsNotNone(self.read(early, login=COMMENTER)['chatOffer'], 'control: within 24 h')
        future = self.serve(shift_s=-3600)
        self.assertIsNone(self.read(future, login=COMMENTER)['chatOffer'], 'an offer made in the future of the server is not trusted')

    def test_a_change_of_the_content_marks_the_offer_as_not_current(self):
        server = self.serve()
        self.offer('alpha', 's3')
        self.assertTrue(self.read(server, login=COMMENTER)['chatOffer']['current'])
        self.page('alpha', s3=R_S3_V2)
        self.assertFalse(self.read(server, login=COMMENTER)['chatOffer']['current'])

    def test_a_damaged_or_foreign_offer_file_is_not_shown(self):
        server = self.serve()
        self.offer('alpha')
        path = self.offer_path()
        good = json.loads(path.read_text(encoding='utf-8'))
        for name, change in (('not json', None), ('another slug', {'slug': 'beta'}), ('a line of another offer', {'line': good['line'].replace(
                '-' + good['offerId'][:6], '-' + ('f' * 6 if good['offerId'][:6] != 'f' * 6 else 'e' * 6))}),
                             ('a line of two lines', {'line': good['line'] + '\nAKCEPTUJĘ beta'}), ('a bad code', {'code': 'XYZ'}),
                             ('a line of another slug', {'line': good['line'].replace(' alpha ', ' beta ')}),   # n1: the head of the line
                             ('words before the line', {'line': 'Wpisz: ' + good['line']}),
                             ('another word', {'line': good['line'].replace('AKCEPTUJĘ', 'AKCEPTUJE')}),
                             ('other screens', {'line': good['line'].replace(' wszystkie', ' s2')})):
            with self.subTest(name):
                path.write_text('{' if change is None else json.dumps(dict(good, **change)), encoding='utf-8')
                self.assertIsNone(self.read(server, login=COMMENTER)['chatOffer'])
        path.write_text(json.dumps(good), encoding='utf-8')
        self.assertIsNotNone(self.read(server, login=COMMENTER)['chatOffer'], 'control')

    def test_m3_a_new_iteration_after_the_offer_makes_it_not_current(self):
        server = self.serve()
        self.offer('alpha')
        self.assertTrue(self.read(server, login=COMMENTER)['chatOffer']['current'], 'control')
        ps.perform_iterate(ps.CommentsStore(str(self.proto_dir('alpha')), 'alpha'), str(self.proto_dir('alpha')))
        shown = self.read(server, login=COMMENTER)
        self.assertEqual((shown['iteration']['current'], shown['chatOffer']['iteration']), (2, 1))
        self.assertFalse(shown['chatOffer']['current'])

    def test_m3_a_removed_screen_of_the_offer_makes_it_not_current(self):
        server = self.serve()
        self.offer('alpha', 's3')
        self.assertTrue(self.read(server, login=COMMENTER)['chatOffer']['current'], 'control')
        self.page('alpha', html=page_for('alpha', s3=''))
        shown = self.read(server, login=COMMENTER)
        self.assertNotIn('s3', shown['screens'])
        self.assertFalse(shown['chatOffer']['current'])

    def test_m3_the_rule_of_current_is_what_the_tests_watch(self):
        """Mutation: a copy of the server module whose `current` ignores the iteration and the screens would pass the offer as current."""
        self.offer('alpha', 's3')
        source = Path(ps.__file__).read_text(encoding='utf-8')
        rule = "    current = (data['iteration'] == iteration and all(hashes.get(screen) == data['screens'][screen] for screen in offered)"
        self.assertEqual(source.count(rule), 1)
        mutant = mutated_server(source.replace(rule, "    current = True or (data['iteration'] == iteration"))
        offers = str(self.root / '.skillsync' / 'prototype' / 'chat-offers')
        now = int(time.time() * 1000)
        for name, hashes, iteration in (('new iteration', self.hashes(), 2), ('removed screen', {'s2': self.hashes()['s2']}, 1)):
            with self.subTest(name):
                self.assertFalse(ps.chat_offer_view(offers, 'alpha', [], hashes, iteration, now)['current'])
                self.assertTrue(mutant.chat_offer_view(offers, 'alpha', [], hashes, iteration, now)['current'], 'the mutant is caught')

    def test_n1_the_words_of_the_line_are_the_protocol_tokens(self):
        """The stand-alone server keeps its own copy of the two words of the line (it imports nothing of the package)."""
        words, alls = protocol_tokens.names('accept_word'), protocol_tokens.names('accept_all')
        self.assertEqual(ps.CHAT_ACCEPT_WORDS, ((words[0], alls[0]), (words[1], alls[1])))

    def test_a_server_without_the_directory_of_the_offers_shows_none(self):
        self.offer('alpha')
        self.assertIsNone(self.read(self.serve(offers=False), login=COMMENTER).get('chatOffer'))


# ═════════════════════════════════════════════════════════════════════════════
# 2. Redakcja anonima (p. 10, AK7, D7)
# ═════════════════════════════════════════════════════════════════════════════

class ChatRedactionTests(ServedChatProject):
    def accepted_by_chat(self):
        offer = self.offer('alpha')
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')
        return offer

    def test_d7_ak7_an_anonymous_reader_of_the_redacted_view_gets_no_quote_login_or_offer(self):
        used = self.accepted_by_chat()
        self.offer('alpha', 's3')
        server = self.serve(redact=True)
        body = self.read(server)
        self.assertNotIn('chatOffer', body, 'no offer, not even the key')
        text = json.dumps(body, ensure_ascii=False)
        for secret in (used['line'], used['offerId'], ACCEPTOR, 'quote', 'offerId'):   # the pseudonym (`celina`) is today's redaction
            self.assertNotIn(secret, text)
        (accept,) = [operation for operation in body['operations'] if operation['type'] == 'accept']
        self.assertEqual(accept['payload']['via'], 'chat', 'the source stays: via is not a person')
        self.assertNotEqual(accept['payload']['who'], ACCEPTOR)
        self.assertEqual(body['acceptance']['s2']['via'], 'chat')
        signed = self.read(server, login=COMMENTER)   # control: a session of the same server sees the quote and the offer
        self.assertIsNotNone(signed['chatOffer'])
        (accept,) = [operation for operation in signed['operations'] if operation['type'] == 'accept']
        self.assertEqual((accept['payload']['quote'], accept['payload']['who']), (used['line'], ACCEPTOR))

    def test_the_stand_alone_server_without_login_to_view_gives_whole_operations(self):
        """`security.md`: bez `--login-to-view` (i bez redakcji) czytelnik bez sesji dostaje całe operacje, jak dziś."""
        used = self.accepted_by_chat()
        body = self.read(self.serve())
        (accept,) = [operation for operation in body['operations'] if operation['type'] == 'accept']
        self.assertEqual((accept['payload']['quote'], accept['payload']['who']), (used['line'], ACCEPTOR))


# ═════════════════════════════════════════════════════════════════════════════
# 3. Źródło „(czat)” w gate, comments i na stronie statusu (p. 6 i 10, AK7)
# ═════════════════════════════════════════════════════════════════════════════

class ChatSourceTests(ChatProject):
    def accepted(self, slug='alpha'):
        offer = self.offer(slug)
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')
        return offer

    def run_cli(self, *args):
        argv = [sys.executable, str(CLI), 'prototype', *args, '--json']
        result = subprocess.run(argv, capture_output=True, text=True, timeout=60, cwd=self.base, env=self.env())
        self.assertNotIn('Traceback', result.stderr, result.stderr)
        return json.loads(result.stdout)

    def test_ak7_gate_names_the_chat_and_the_person(self):
        self.accepted()
        report = self.gate()
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual({(item['screen'], item['via'], item['who']) for item in report['acceptances']},
                         {('s2', 'chat', ACCEPTOR), ('s3', 'chat', ACCEPTOR)})

    def test_ak7_comments_name_the_source_of_each_acceptance(self):
        self.accepted()
        report = self.run_cli('comments', str(self.root), 'alpha')
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual([(item['screen'], item['via'], item['who'], item['valid']) for item in report['acceptances']],
                         [('s2', 'chat', ACCEPTOR, True), ('s3', 'chat', ACCEPTOR, True)])
        self.assertNotIn('quote', json.dumps(report['acceptances']))
        empty = self.run_cli('comments', str(self.root), 'beta')
        self.assertEqual(empty['acceptances'], [], 'control: nothing accepted')

    def test_ak7_the_status_page_names_the_person_and_the_chat(self):
        self.accepted()
        settings = engine._settings(self.root, self.manifest)
        app = ps.PrototypeApp(ps.ServerConfig(str(settings['root']), str(self.users_path), pbkdf2_iterations=ITER, log=None, git_checks=False,
                                              source_writes=False, origin_kind='page', redact_anonymous=True))
        pseudonyms = ps.Pseudonyms(app.users.users())
        view = dashboard_http._prototype_detail_view(app, str(settings['root']), False, 'alpha', COMMENTER, 'commenter', pseudonyms)
        rows = {row['id']: row for row in view['screens']}
        self.assertEqual(rows['s2']['acceptedVia'], 'chat')
        self.assertEqual(rows['s2']['acceptedBy'], pseudonyms.of(ACCEPTOR), 'the person of the chat, not the agent')
        self.assertNotEqual(rows['s2']['acceptedBy'], 'agent')
        self.assertNotIn(ACCEPTOR, json.dumps(view))
        other = dashboard_http._prototype_detail_view(app, str(settings['root']), False, 'beta', COMMENTER, 'commenter', pseudonyms)
        self.assertEqual({row['acceptedVia'] for row in other['screens']}, {None}, 'control: nothing accepted')


class CliAuthorTests(ChatProject):
    def test_m1_the_status_page_names_the_person_of_a_cli_acceptance(self):
        """m1: an acceptance of the password path in the terminal (`via: cli`, `by: agent`) names its person on the status page, not the agent."""
        hashes = self.hashes()
        write_journal(str(self.proto_dir('alpha')), 'alpha', [
            {'id': raw_id(1), 'type': 'accept', 'at': raw_at(1), 'by': 'agent',
             'payload': {'scope': 'screen', 'screens': {'s2': hashes['s2']}, 'iteration': 1, 'via': 'cli', 'who': ACCEPTOR}},
            {'id': raw_id(2), 'type': 'accept', 'at': raw_at(2), 'by': COMMENTER,
             'payload': {'scope': 'screen', 'screens': {'s3': hashes['s3']}, 'iteration': 1, 'via': 'ui'}}])
        settings = engine._settings(self.root, self.manifest)
        app = ps.PrototypeApp(ps.ServerConfig(str(settings['root']), str(self.users_path), pbkdf2_iterations=ITER, log=None, git_checks=False,
                                              source_writes=False, origin_kind='page', redact_anonymous=True))
        pseudonyms = ps.Pseudonyms(app.users.users())
        rows = {row['id']: row for row in dashboard_http._prototype_detail_view(app, str(settings['root']), False, 'alpha', COMMENTER, 'commenter',
                                                                                pseudonyms)['screens']}
        self.assertEqual((rows['s2']['acceptedBy'], rows['s2']['acceptedVia']), (pseudonyms.of(ACCEPTOR), 'cli'))
        self.assertEqual((rows['s3']['acceptedBy'], rows['s3']['acceptedVia']), (pseudonyms.of(COMMENTER), 'ui'), 'control: the person of the UI')


class HostsPassTheOffersTests(ServedChatProject):
    """M1: both hosts of the page of a prototype give it the directory of the offers of their project: `prototype serve` and the status page
    (`dashboard serve`, `build_proto_app`); the show (`serve --demo`) gives none.  The host builds the configuration; a real server on
    127.0.0.1 serves it."""

    def served(self, config):
        def bound(port):
            config.host, config.port = '127.0.0.1', port
            return ps.make_server(config)
        server, _port = bind_free(bound, free_port)
        thread = threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.05}, daemon=True)
        thread.start()
        self._servers.append((server, thread))
        return server

    def serve_config(self, demo=False):
        captured = []

        def capture(config, *args, **kwargs):
            captured.append(config)
            raise OSError('the test takes the configuration only')
        args = SimpleNamespace(port=None, demo=demo, login_to_view=False, host=None, no_source_writes=True, secure_cookies=False, trust_proxy=False,
                               allow_plain_login=False, local_only=False, proxy_address=None, users=None)
        with mock.patch.object(engine.server, 'make_server', side_effect=capture):
            report = engine.serve_prototypes(self.root, self.manifest, args, err=io.StringIO())
        self.assertEqual(report['status'], 'BLOCKED', report)
        (config,) = captured
        return config

    def test_m1_prototype_serve_gives_the_offer_to_a_session(self):
        offer = self.offer('alpha')
        config = self.serve_config()
        self.assertEqual(Path(config.chat_offers), (self.root / '.skillsync' / 'prototype' / 'chat-offers').resolve())
        shown = self.read(self.served(config), login=COMMENTER)['chatOffer']
        self.assertEqual((shown['tag'], shown['line']), (offer['tag'], offer['line']))

    def test_m1_the_show_of_serve_demo_gives_no_offer(self):
        self.offer('alpha')
        config = self.serve_config(demo=True)
        self.assertIsNone(config.chat_offers)
        response = Client(self.served(config)).operations('alpha')
        if response.status == 200:
            self.assertIsNone(response.json.get('chatOffer'))
        self.assertNotIn(json.loads(self.offer_path().read_text(encoding='utf-8'))['line'], response.text)

    def test_m1_the_status_page_gives_the_offer_to_a_session_and_not_to_an_anonymous_reader(self):
        offer = self.offer('alpha')
        app = dashboard_http.build_proto_app(self.root, self.manifest, SimpleNamespace(lang=lambda: 'pl'), SimpleNamespace())
        self.assertEqual(Path(app.config.chat_offers), (self.root / '.skillsync' / 'prototype' / 'chat-offers').resolve())
        server = self.served(app.config)
        self.assertEqual(self.read(server, login=COMMENTER)['chatOffer']['line'], offer['line'])
        self.assertNotIn('chatOffer', self.read(server), 'the page of the status page redacts an anonymous reader')


# ═════════════════════════════════════════════════════════════════════════════
# 3b. Baner oferty w silniku: describe → render → element (M1, AK12)
# ═════════════════════════════════════════════════════════════════════════════

BANNER_HARNESS = r"""
const vm = require('vm');
const [takeSrc, noteSrc, bannersSrc, casesJson] = process.argv.slice(1);
class N {
  constructor(tag) { this.tag = tag; this.attrs = {}; this.children = []; this.text = ''; }
  set textContent(value) { this.children = []; this.text = value; }
  get textContent() { return this.text; }
  appendChild(kid) { this.children.push(kid); return kid; }
  addEventListener() {}
}
const make = (tag, props, kids) => {
  const node = new N(tag);
  Object.keys(props || {}).forEach((name) => {
    const value = props[name];
    if (value === null || value === undefined || value === false) return;
    if (name === 'text') node.text = value; else if (name === 'class') node.className = value; else node.attrs[name] = value === true ? '' : String(value);
  });
  (kids || []).forEach((kid) => node.appendChild(typeof kid === 'string' ? Object.assign(new N('#text'), { text: kid }) : kid));
  return node;
};
const isObject = (v) => !!v && typeof v === 'object' && !Array.isArray(v);
const isStr = (v) => typeof v === 'string' && v.length > 0;
const isIntegral = (v) => typeof v === 'number' && isFinite(v) && Math.floor(v) === v;
const helpers = { isObject, isStr, isInt: (v, min) => isIntegral(v) && v >= (min === undefined ? 1 : min), oneOf: (list, v) => list.indexOf(v) >= 0,
  strOr: (v, f) => (typeof v === 'string' ? v : f), asArray: (v) => (Array.isArray(v) ? v : []), emptyMap: () => Object.create(null),
  RESTORE_ROLES: ['acceptor', 'developer'] };
const results = JSON.parse(casesJson).map((c) => {
  const host = new N('div');
  const state = { mode: c.mode, ops: [], total: 0, prefix: '', people: {}, iteration: 1, version: null, screens: {}, acceptance: null,
    iterations: null, baseVersion: null, baseScreens: {}, stale: false, writing: null, chatOffer: null, chatCode: null, loaded: false,
    queueCount: 0, rejectedTotal: 0, pollProblem: null, conn: 'ok', user: null, server: null };
  const ctx = Object.assign({}, helpers, { state, frozen: () => false, Bus: { emit() {}, on() {} }, Date, JSON,
    Remote: { state, slug: () => 'alpha', poll() {}, postJson: async () => ({}), retryNow() {}, queueOf: () => [], login: () => null },
    PageState: { embedded: c.embedded === true }, IterUi: { frozenInfo: () => (c.frozen ? { number: 1, currentHref: '#' } : null) },
    Model: { formatTime: (at) => 'T:' + at }, ToolbarUi: { refs: { banners: host } }, Dom: { make }, V1Ui: { state: { ops: [] } },
    RejectedUi: { open() {} }, downloadJson() {}, location: { reload() {} } });
  vm.createContext(ctx);
  vm.runInContext(takeSrc + '\nconst Acceptance = (() => {\n' + noteSrc + '\nreturn { chatOfferNote: chatOfferNote };\n})();\n' + bannersSrc +
    '\nglobalThis.out = { take: take, banners: BannersUi };', ctx);
  return c.bodies.map((body) => {
    ctx.out.take(body, true);
    ctx.out.banners.render();
    return host.children.map((node) => {
      const code = node.children.find((kid) => kid.tag === 'code');
      return { key: node.attrs['data-banner'], text: node.children[0].text, code: code ? code.text : null,
        marked: code ? Object.prototype.hasOwnProperty.call(code.attrs, 'data-proto-chat-offer') : false };
    });
  });
});
process.stdout.write(JSON.stringify(results));
"""


def block_of(source, head, end):
    start = source.index(head)
    return source[start:source.index(end, start) + len(end)]


class OfferBannerTests(ServedChatProject):
    """The banner of the offer as the engine draws it from the answers of a real server: `take` (the answer into the state), `chatOfferNote` and
    `BannersUi` (`describe` -> `render` -> elements) run alone in node on a stub DOM, as `EngineV2PasswordElsewhereTests` does."""

    RETURN = 'return Object.freeze({ start: start });'

    def setUp(self):
        super().setUp()
        self.node, reason = find_node()
        if not self.node:
            self.skipTest(reason)
        self.source = engine_v2_js().read_text(encoding='utf-8')

    def parts(self, source):
        take = block_of(source, '    const take = (json, replace) => {', '\n    };\n')
        note = block_of(source, '    const chatOfferNote = ', '\n    };\n')
        banners = block_of(source, '  const BannersUi = (() => {', '\n  })();\n')
        self.assertEqual(banners.count(self.RETURN), 1)
        return take, note, banners.replace(self.RETURN, 'return { render: render };')

    def draw(self, cases, source=None):
        take, note, banners = self.parts(source or self.source)
        done = subprocess.run([self.node, '-e', BANNER_HARNESS, take, note, banners, json.dumps(cases)], capture_output=True, text=True,
                              encoding='utf-8', timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def offers(self, frames):
        return [[row for row in frame if row['key'] == 'chat-offer'] for frame in frames]

    def bodies(self):
        offer = self.offer('alpha')
        server, redacted = self.serve(), self.serve(redact=True)
        session, anonymous = self.read(server, login=COMMENTER), self.read(redacted)
        self.page('alpha', s3=R_S3_V2)
        stale = self.read(server, login=COMMENTER)
        self.page('alpha')   # the content of the offer again: the line passes
        self.assertEqual(self.chat(offer['line'])['status'], 'PASS')
        used = self.read(server, login=COMMENTER)
        return offer, session, anonymous, stale, used

    def cases(self, session, anonymous, stale, used):
        return [{'name': 'session', 'mode': 'full', 'bodies': [session]},
                {'name': 'anonymous of the redacted view', 'mode': 'anon', 'bodies': [anonymous]},
                {'name': 'stale', 'mode': 'full', 'bodies': [stale]},
                {'name': 'used after it was shown', 'mode': 'full', 'bodies': [session, used]},
                {'name': 'embedded', 'mode': 'full', 'embedded': True, 'bodies': [session]},
                {'name': 'file', 'mode': 'file', 'bodies': [session]},
                {'name': 'frozen', 'mode': 'full', 'frozen': True, 'bodies': [session]}]

    def test_m1_ak12_the_page_draws_and_hides_the_offer(self):
        offer, session, anonymous, stale, used = self.bodies()
        self.assertIn('chatOffer', session)
        self.assertNotIn('chatOffer', anonymous)
        out = dict((case['name'], self.offers(frames)) for case, frames in zip(self.cases(session, anonymous, stale, used),
                                                                                self.draw(self.cases(session, anonymous, stale, used))))
        (shown,), = out['session']
        self.assertEqual((shown['code'], shown['marked']), (offer['line'], True), 'the ready line, as text, in the marked element')
        for part in ('wszystkie ekrany (s2, s3)', 'iteracja 1', offer['code'] + '-' + offer['tag'], 'T:' + offer['expiresAt']):
            self.assertIn(part, shown['text'])
        self.assertEqual(out['anonymous of the redacted view'], [[]])
        (changed,), = out['stale']
        self.assertIsNone(changed['code'], 'a line that would be refused is not offered')
        self.assertIn('nową ofertę', changed['text'])
        self.assertEqual([len(frame) for frame in out['used after it was shown']], [1, 0], 'shown, then gone after use')
        for name in ('embedded', 'file', 'frozen'):
            self.assertEqual(out[name], [[]], name)

    def test_m1_the_banner_test_catches_its_mutants(self):
        """Each removed piece of the engine fails the test above: the row, the element of the line, the embedded check, the overwrite in `take`."""
        _offer, session, anonymous, stale, used = self.bodies()
        mutants = {
            'no row': ("      if (offer) rows.push({ key: 'chat-offer',", "      if (false) rows.push({ key: 'chat-offer',"),
            'no line element': ("        if (isStr(row.code)) node.appendChild(", "        if (false) node.appendChild("),
            'shown embedded': ("      const offer = !frozenInfo && s.mode !== 'file' && !PageState.embedded ?", "      const offer = !frozenInfo && s.mode !== 'file' ?"),
            'kept after use': ("      state.chatOffer = isObject(json.chatOffer) ? json.chatOffer : null;",
                               "      state.chatOffer = isObject(json.chatOffer) ? json.chatOffer : state.chatOffer;"),
        }
        cases = self.cases(session, anonymous, stale, used)
        good = self.draw(cases)
        for name, (before, after) in mutants.items():
            with self.subTest(name):
                self.assertEqual(self.source.count(before), 1, before)
                self.assertNotEqual(self.draw(cases, self.source.replace(before, after)), good, 'the mutant is caught')


# ═════════════════════════════════════════════════════════════════════════════
# 4. doctor: stan drogi i stara kopia silnika (p. 10, AK11)
# ═════════════════════════════════════════════════════════════════════════════

class DoctorChatTests(ChatProject):
    def doctor(self):
        result = subprocess.run([sys.executable, str(CLI), 'doctor', str(self.root), '--json'], capture_output=True, text=True, timeout=60,
                                cwd=self.base, env=self.env())
        self.assertNotIn('Traceback', result.stderr, result.stderr)
        return json.loads(result.stdout)['findings']

    def chat_lines(self):
        return [(item['level'], item['reason']) for item in self.doctor() if item['reason'].startswith('prototype.chat_accept')]

    def test_ak11_doctor_names_the_state_of_the_chat_path(self):
        (ready,) = self.chat_lines()
        self.assertEqual(ready[0], 'info')
        self.assertIn('ready', ready[1])
        self.assertIn(str(self.machine_config), ready[1])
        self.assertNotIn(ACCEPTOR, ready[1], 'the login stays in the machine config')
        self.assertIn('SKILLSYNC_CONFIG', ready[1], 'the config comes from SKILLSYNC_CONFIG: said')
        self.set_acceptor(None)
        (unset,) = self.chat_lines()
        self.assertIn('chat_acceptor_unset', unset[1])
        self.assertIn('SKILLSYNC_CONFIG', unset[1], 'm4: also when the path refuses')
        if os.name != 'nt':
            self.set_acceptor(ACCEPTOR, mode=0o644)
            (wide,) = self.chat_lines()
            self.assertIn('machine_config_not_private', wide[1])
            self.assertIn('SKILLSYNC_CONFIG', wide[1], 'm4: also when the config is not private')
        self.set_acceptor(ACCEPTOR)
        self.manifest['prototype'] = {'chat_accept': False}
        self.save()
        (off,) = self.chat_lines()
        self.assertEqual(off[0], 'info')
        self.assertIn('off', off[1])

    def test_ak11_doctor_warns_about_an_engine_copy_older_than_2_2_0(self):
        source = ENGINE.read_text(encoding='utf-8')   # the fixture assets carry a stub engine: every prototype gets the engine of 2.2.0
        self.assertIn(engine.CHAT_ENGINE_MARKER, source, 'control: the engine of the library knows the chat')
        for slug in ('alpha', 'beta', 'empty', 'old'):
            (self.proto_dir(slug) / 'prototype.js').write_text(source, encoding='utf-8')
        self.assertEqual([item for item in self.doctor() if '2.2.0' in item['reason']], [], 'control: current copies')
        (self.proto_dir('alpha') / 'prototype.js').write_text(source.replace(engine.CHAT_ENGINE_MARKER, 'data-proto-old'), encoding='utf-8')
        warnings = [item['reason'] for item in self.doctor() if item['level'] == 'warning' and '2.2.0' in item['reason']]
        self.assertEqual(len(warnings), 1, warnings)
        self.assertIn('alpha', warnings[0])
        self.assertIn('skillsync prototype migrate', warnings[0])

    def test_a_project_without_prototypes_has_no_chat_line(self):
        for slug in ('alpha', 'beta', 'empty', 'old'):
            for path in sorted(self.proto_dir(slug).rglob('*'), reverse=True):
                path.unlink() if path.is_file() else path.rmdir()
            self.proto_dir(slug).rmdir()
        self.assertEqual(self.chat_lines(), [])


# ═════════════════════════════════════════════════════════════════════════════
# 5. Wpis ignorujący istnieje, a git nie ignoruje ofert (review F1, minor)
# ═════════════════════════════════════════════════════════════════════════════

class IgnoreEntryWarningTests(ChatProject):
    def test_an_entry_that_git_does_not_honour_is_a_warning(self):
        ignore = self.root / '.gitignore'
        ignore.write_text('.skillsync/\n!.skillsync/\n', encoding='utf-8')
        git(self.root, 'init', '-q')
        report = self.offer('alpha')
        self.assertNotIn('gitignore', report, 'nothing is added: the entry is there')
        self.assertEqual(ignore.read_text(encoding='utf-8'), '.skillsync/\n!.skillsync/\n')
        self.assertEqual(len(report.get('warnings', [])), 1, report)
        self.assertIn('git check-ignore', report['warnings'][0])
        self.assertIn('chat-offers', report['warnings'][0])
        ignore.write_text('.skillsync/\n', encoding='utf-8')
        self.assertNotIn('warnings', self.offer('alpha'), 'control: an honoured entry')


if __name__ == '__main__':
    unittest.main()
