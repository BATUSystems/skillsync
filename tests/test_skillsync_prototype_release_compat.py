"""Wersja 2.1.0 wobec `comments.json` z akceptacją słowem (`via: chat`) zapisaną bieżącym kodem (CORE-2101-ACCEPTWORD, AK9).

Kontrakt: docs/specs/2026-11-30-core-2101-acceptword.md, „Skutek Q6 dla starszych wersji” i AK9.  Kod 2.1.0 to zamrożona fikstura
`tests/fixtures/prototype/release-2.1.0/` (opis i sha w `SOURCE.md`): bajtowa kopia samodzielnego `prototype_server.py` z tagu v2.1.0
oraz wierne bloki `prototype.py`/`common.py` (ocena `gate`, sterownik scalania git) z klejem oznaczonym `glue:`.  Test nie używa
sieci ani tagów gita.  Plik z `via: chat` powstaje bieżącym CLI (`prototype accept --offer`, potem `--chat`); każdy scenariusz ma
kontrolę pozytywną: ta sama operacja z `via: cli` (albo `ui`) przechodzi w 2.1.0.
"""
import hashlib
import importlib.util
import json
import re
import shutil
import sys
import unittest
from argparse import Namespace
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from skillsync_workflow import prototype_server as ps  # noqa: E402
import tests.test_skillsync_prototype_chat_accept as chat_tests  # noqa: E402  (moduł, nie klasa: bez ponownego zbioru testów)
from tests.test_skillsync_prototype_server import setUpModule, tearDownModule  # noqa: E402,F401  (strażnik katalogu tymczasowego)

FIXTURE = Path(__file__).resolve().parent / 'fixtures' / 'prototype' / 'release-2.1.0'
SERVER_SHA256 = 'ae2547bbd08508d6ea7c26d13008880ef8c376a600e5de9d25144f7a468c72bd'
# (plik źródłowy w tagu v2.1.0, pierwsza linia, ostatnia linia) każdego bloku fragmentu; sha bloków są w znacznikach i w SOURCE.md
FRAGMENT_BLOCKS = [
    ('skillsync_workflow/prototype.py', 55, 55), ('skillsync_workflow/prototype.py', 99, 104),
    ('skillsync_workflow/prototype.py', 132, 133), ('skillsync_workflow/prototype.py', 989, 1015),
    ('skillsync_workflow/prototype.py', 1055, 1069), ('skillsync_workflow/prototype.py', 1631, 1631),
    ('skillsync_workflow/prototype.py', 3250, 3255), ('skillsync_workflow/prototype.py', 3270, 3271),
    ('skillsync_workflow/prototype.py', 3489, 3492), ('skillsync_workflow/prototype.py', 3726, 3852),
    ('skillsync_workflow/prototype.py', 4118, 4142), ('skillsync_workflow/prototype.py', 4177, 4192),
    ('skillsync_workflow/prototype.py', 5350, 5370), ('skillsync_workflow/common.py', 195, 196),
]
BLOCK_RE = re.compile(r'^# >>> v2\.1\.0 (\S+) L(\d+)-L(\d+) sha256=([0-9a-f]{64})\n(.*?)^# <<<\n', re.M | re.S)
ACCEPTOR = chat_tests.ACCEPTOR
DEVELOPER = 'dorota@example.com'
OTHER_ACCEPTOR = 'nowy@example.com'


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, str(path))
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def release_210():
    """`(server, fragment)` kodu 2.1.0 z fikstury; fragment widzi zamrożony serwer jako `server` (jak `prototype.py` 2.1.0)."""
    server = sys.modules.get('skillsync_release_210_prototype_server') or _load('skillsync_release_210_prototype_server',
                                                                               FIXTURE / 'prototype_server.py')
    fragment = sys.modules.get('skillsync_release_210_prototype_fragment') or _load('skillsync_release_210_prototype_fragment',
                                                                                   FIXTURE / 'prototype_fragment.py')
    fragment.server = server
    return server, fragment


class FrozenFixtureTests(unittest.TestCase):
    """Fikstura jest kopią 2.1.0, a nie bieżącego kodu: sha kopii serwera i bloków fragmentu zgadzają się z zapisanymi."""

    def test_the_server_copy_is_the_one_of_the_tag(self):
        data = (FIXTURE / 'prototype_server.py').read_bytes()
        self.assertEqual(hashlib.sha256(data).hexdigest(), SERVER_SHA256)
        self.assertIn(SERVER_SHA256, (FIXTURE / 'SOURCE.md').read_text(encoding='utf-8'))
        self.assertNotEqual(data, (ROOT / 'skillsync_workflow' / 'prototype_server.py').read_bytes(), 'the copy is older than the code')
        server, _ = release_210()
        self.assertEqual(server.ACCEPT_VIA, ('ui', 'cli'), 'the 2.1.0 schema knows no via chat')

    def test_every_fragment_block_keeps_its_sha_and_range(self):
        text = (FIXTURE / 'prototype_fragment.py').read_text(encoding='utf-8')
        blocks = BLOCK_RE.findall(text)
        self.assertEqual([(path, int(first), int(last)) for path, first, last, _, _ in blocks], FRAGMENT_BLOCKS)
        source = (FIXTURE / 'SOURCE.md').read_text(encoding='utf-8')
        for path, first, last, digest, body in blocks:
            with self.subTest(block=f'{path}:{first}-{last}'):
                self.assertEqual(body.count('\n'), int(last) - int(first) + 1, 'the block holds exactly the lines of its range')
                self.assertEqual(hashlib.sha256(body.encode('utf-8')).hexdigest(), digest)
                self.assertIn(digest, source)
        # outside the blocks only glue: every top-level definition of the glue is marked as glue (never a copy of the tag)
        glue = BLOCK_RE.sub('', text)
        for name in re.findall(r'^def (\w+)', glue, re.M):
            with self.subTest(glue=name):
                self.assertRegex(glue, r'def %s\([^)]*\):\n    """glue:' % name)


class ChatFileUnderRelease210(chat_tests.ChatProject):
    """Projekt z prototypem `alpha` zaakceptowanym słowem przez bieżące CLI; kopia katalogu prototypu dla odczytu kodem 2.1.0."""

    def setUp(self):
        super().setUp()
        self.server, self.fragment = release_210()
        self.ancestor = self.journal()   # comments.json after init, before the acceptance (the common ancestor of a merge)
        offer = self.offer('alpha')
        report = self.chat(offer['line'])
        self.assertEqual(report['status'], 'PASS', report)
        self.document = json.loads(self.journal().decode('utf-8'))
        (self.chat_op,) = [item for item in self.document['operations'] if item['type'] == 'accept']
        # precondition: the record is the one of 2.2.0 (via chat, who, quote, offerId) and valid for the current schema
        self.assertEqual(self.chat_op['by'], 'agent')
        self.assertEqual((self.chat_op['payload']['via'], self.chat_op['payload']['who'], self.chat_op['payload']['quote']),
                         ('chat', ACCEPTOR, offer['line']))
        self.assertEqual(self.chat_op['payload']['offerId'], offer['offerId'])
        ps.validate_operation(self.chat_op)
        self.old_project = self.base / 'v210-project'
        self.old_dir = self.old_project / 'docs' / 'prototypes' / 'alpha'
        shutil.copytree(self.proto_dir('alpha'), self.old_dir)
        self.manifest_210 = {'prototype': {'root': 'docs/prototypes'}}

    # -- control operations: the chat record with the smallest change that 2.1.0 knows -----------------------------------
    def control(self, via):
        """The chat record as `via: cli` (`who` kept, `by: agent`) or `via: ui` (`by` = the acceptor, no `who`), without `quote`/`offerId`."""
        operation = json.loads(json.dumps(self.chat_op))
        payload = operation['payload']
        payload.pop('quote')
        payload.pop('offerId')
        payload['via'] = via
        if via == 'ui':
            payload.pop('who')
            operation['by'] = ACCEPTOR
        ps.validate_operation(operation)   # valid for 2.2.0 as well
        return operation

    def with_other_id(self, operation):
        operation = json.loads(json.dumps(operation))
        operation['id'] = ps.new_operation_id(ps.parse_at(operation['at']) + 1)
        return operation

    def old_journal(self, operations):
        """Write `comments.json` of the 2.1.0 copy with `operations` (current serialization)."""
        (self.old_dir / 'comments.json').write_bytes(ps.serialize_document('alpha', operations).encode('utf-8'))

    def snapshot_210(self):
        return self.server.CommentsStore(str(self.old_dir), 'alpha').snapshot()

    def gate_210(self):
        return self.fragment.prototype_gate(self.old_project, self.manifest_210, slugs=['alpha'])

    def base_operations(self):
        return [item for item in self.document['operations'] if item['id'] != self.chat_op['id']]


class ReadTests(ChatFileUnderRelease210):
    def test_2_1_0_reads_the_file_and_folds_the_acceptance_with_agent_as_the_author(self):
        snapshot = self.snapshot_210()   # the file of the project as written by the current CLI (copied byte for byte)
        self.assertEqual(len(snapshot.operations), len(self.document['operations']))
        acceptance = snapshot.fold['acceptance']
        self.assertEqual(sorted(acceptance), ['s2', 's3'])
        for screen in ('s2', 's3'):
            with self.subTest(screen=screen):
                entry = acceptance[screen]
                self.assertEqual((entry['who'], entry['by'], entry['via'], entry['scope']), ('agent', 'agent', 'chat', 'all'))
                self.assertEqual(entry['hash'], self.hashes()[screen])
        self.assertEqual(self.server.accept_who_logins(snapshot.operations), [], 'the acceptor of a chat record is not a person of the page')
        # control: the same record as via cli has the acceptor as its author and as a person
        self.old_journal(self.base_operations() + [self.control('cli')])
        snapshot = self.snapshot_210()
        self.assertEqual(snapshot.fold['acceptance']['s2']['who'], ACCEPTOR)
        self.assertEqual(self.server.accept_who_logins(snapshot.operations), [ACCEPTOR])

    def test_the_2_1_0_schema_refuses_the_chat_record_and_accepts_the_control(self):
        with self.assertRaises(self.server.OperationError) as caught:
            self.server.validate_operation(self.chat_op)
        self.assertEqual(caught.exception.code, 'invalid_operation')
        self.assertIn('unknown fields: offerId, quote', caught.exception.message)
        without_extras = json.loads(json.dumps(self.chat_op))
        for key in ('quote', 'offerId'):
            without_extras['payload'].pop(key)
        with self.assertRaises(self.server.OperationError) as caught:
            self.server.validate_operation(without_extras)
        self.assertIn('payload.via must be one of', caught.exception.message)
        for via in ('cli', 'ui'):
            with self.subTest(control=via):
                self.server.validate_operation(self.control(via))


class GateTests(ChatFileUnderRelease210):
    def test_gate_of_2_1_0_takes_the_chat_acceptance_as_current_with_agent_as_who(self):
        self.old_journal(self.base_operations())
        report = self.gate_210()
        self.assertEqual(report['status'], 'FAIL', 'control: the fragment fails without an acceptance')
        self.assertEqual(sorted((item['screen'], item['reason']) for item in report['missing']), [('s2', 'brak'), ('s3', 'brak')])
        shutil.copyfile(self.proto_dir('alpha') / 'comments.json', self.old_dir / 'comments.json')
        report = self.gate_210()
        self.assertEqual((report['status'], report['missing']), ('PASS', []), report)
        self.assertEqual([(item['screen'], item['who'], item['via']) for item in report['acceptances']],
                         [('s2', 'agent', 'chat'), ('s3', 'agent', 'chat')])
        # the current gate on the same file names the acceptor
        self.assertEqual([item['who'] for item in self.gate()['acceptances']], [ACCEPTOR, ACCEPTOR])
        # control: via cli passes in 2.1.0 with the acceptor
        self.old_journal(self.base_operations() + [self.control('cli')])
        report = self.gate_210()
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual([item['who'] for item in report['acceptances']], [ACCEPTOR, ACCEPTOR])


class UnacceptTests(ChatFileUnderRelease210):
    def unaccept(self, login, role):
        body = {'cid': 'c-unaccept-1', 'type': 'unaccept', 'payload': {'screens': ['s2']}}
        return self.server.prepare_browser_operation(self.snapshot_210(), login, role, body,
                                                     current=lambda: self.server.screen_hashes(str(self.old_dir)))

    def test_the_acceptor_cannot_undo_a_chat_acceptance_in_2_1_0_only_a_developer_can(self):
        with self.assertRaises(self.server.OperationError) as caught:
            self.unaccept(ACCEPTOR, 'acceptor')
        self.assertEqual((caught.exception.status, caught.exception.code), (403, 'forbidden'))
        self.assertEqual(self.unaccept(DEVELOPER, 'developer')['payload'], {'screens': ['s2']})
        # control: the acceptor undoes the same acceptance written as via cli or via ui; another acceptor still may not
        for via in ('cli', 'ui'):
            with self.subTest(control=via):
                self.old_journal(self.base_operations() + [self.control(via)])
                self.assertEqual(self.unaccept(ACCEPTOR, 'acceptor')['payload'], {'screens': ['s2']})
                with self.assertRaises(self.server.OperationError) as caught:
                    self.unaccept(OTHER_ACCEPTOR, 'acceptor')
                self.assertEqual(caught.exception.code, 'forbidden')


class MergeTests(ChatFileUnderRelease210):
    def test_merge_operations_of_2_1_0_refuses_a_chat_record_coming_from_the_other_side(self):
        base = self.base_operations()
        with self.assertRaises(self.server.MergeConflict) as caught:
            self.server.merge_operations(base, self.document['operations'])
        self.assertEqual(caught.exception.code, 'merge_conflict')
        self.assertEqual(caught.exception.conflicts, [{'id': self.chat_op['id'],
                                                       'reason': 'invalid operation: payload has unknown fields: offerId, quote'}])
        self.assertEqual(ps.merge_operations(base, self.document['operations'])[1], [self.chat_op], 'the current code merges it')
        for via in ('cli', 'ui'):
            with self.subTest(control=via):
                merged, added = self.server.merge_operations(base, base + [self.control(via)])
                self.assertEqual(added, [self.control(via)])

    def test_merge_operations_of_2_1_0_passes_when_the_chat_record_is_already_on_its_own_side(self):
        """Observed edge: the schema is checked only for added operations, so a chat record in A (or in both A and B) merges."""
        other = self.with_other_id(self.control('cli'))
        merged, added = self.server.merge_operations(self.document['operations'], self.base_operations() + [other])
        self.assertEqual(added, [other])
        merged, added = self.server.merge_operations(self.document['operations'], self.document['operations'] + [other])
        self.assertEqual((added, merged[-1]), ([other], other))


class MergeDriverTests(ChatFileUnderRelease210):
    def run_driver(self, ours, theirs):
        """`skillsync prototype merge-comments --driver %O %A %B` of 2.1.0 (frozen handler): `(exit code, report, A after)`."""
        files = self.base / 'merge'
        files.mkdir(exist_ok=True)
        ancestor, current, other = files / 'O.json', files / 'A.json', files / 'B.json'
        ancestor.write_bytes(self.ancestor)
        current.write_bytes(ours)
        other.write_bytes(theirs)
        args = Namespace(driver=[str(ancestor), str(current), str(other)], path=None, slug=None, other=None)
        code = self.fragment._merge_comments_handler(args)
        return code, self.fragment.EMITTED[-1], current.read_bytes()

    def test_the_git_driver_of_2_1_0_exits_with_2_and_leaves_a_unchanged(self):
        ours = self.ancestor
        code, report, after = self.run_driver(ours, self.journal())
        self.assertEqual(code, 2, report)
        self.assertEqual((report['status'], report['error']), ('BLOCKED', 'merge_conflict'))
        self.assertEqual([item['id'] for item in report['conflicts']], [self.chat_op['id']])
        self.assertEqual(after, ours, 'A stays byte for byte')
        # control: B with the same record as via cli (or ui) merges, exit 0, A gets the operation
        for via in ('cli', 'ui'):
            with self.subTest(control=via):
                theirs = ps.serialize_document('alpha', self.base_operations() + [self.control(via)]).encode('utf-8')
                code, report, after = self.run_driver(ours, theirs)
                self.assertEqual((code, report['status'], report['added']), (0, 'PASS', 1), report)
                self.assertIn(self.control(via), json.loads(after.decode('utf-8'))['operations'])


if __name__ == '__main__':
    unittest.main()
