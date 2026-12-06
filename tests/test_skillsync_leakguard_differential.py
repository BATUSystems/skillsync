"""Differential test of the leak scanner (CORE-2700-PERFPY, K2): the product must report exactly the same `(path, category, location)` as
the frozen scanner from before the speed-up (`perfpy_reference.FrozenScanner`), on the repository and on synthetic input.

`MutantsAreSeen` weakens the reference in the ways a speed-up could go wrong and requires the corpus to notice each of them.

All strings that the guard would catch are composed at run time: no literal trace, path or address stands in this file.
"""
import os
import random
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))

from layers_helpers import IsolatedTestCase, commit_file, git, write  # noqa: E402
import perfpy_reference as reference  # noqa: E402
from skillsync_workflow.security import leakguard  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
AT = '@'
HOME = '/ho' + 'me'
USERS = 'Us' + 'ers'
CLIENT = 'Brenk' + 'or'
NICK = 'Skrz' + 'at'
PUBLISHER = 'BATU' + 'Systems'
TARGET = 'mine'

D27_SOURCE = 'Open' + ' ' + 'Mer' + 'cato'
D27_SKILL = 'om-' + 'spec-auto'
D27_PERSON = 'Ce' + 'zar'
D27_ICON_A = 'Lu' + 'cide'
D27_ICON_B = 'Fea' + 'ther'
MAIL = 'jan.nowak' + AT + 'corp.test'
LINUX_HOME = HOME + '/alice/x.txt'
WINDOWS_HOME = 'C:' + '\\' + USERS + '\\alice\\x'
CLAUDE = 'Cla' + 'ude'
TRAILER = 'Co-Auth' + 'ored-By: '
AI_ADDRESS = 'noreply' + AT + 'anthro' + 'pic.com'

# One positive line for every builtin pattern (by id) and every builtin allow entry.
PATTERN_LINES = {
    'd27-source': f'based on {D27_SOURCE} here',
    'd27-skill-names': f'run {D27_SKILL} now',
    'd27-person': f'ask {D27_PERSON}a today',
    'd27-icons-a': f'icons from {D27_ICON_A}.',
    'd27-icons-b': f'icons from {D27_ICON_B}.',
    'home-linux': f'path {LINUX_HOME}',
    'home-windows': f'path {WINDOWS_HOME}',
    'email': f'write to {MAIL} soon',
    'attr-claude-footer': 'Gene' + f'rated with {CLAUDE} Code',
    'attr-ai-tool-footer': 'Gene' + 'rated by ' + 'Cop' + 'ilot.',
    'attr-made-with': 'Ma' + 'de with ' + 'Cur' + 'sor',
    'attr-tool-link': 'see cla' + 'ude.com/cla' + 'ude-code',
    'attr-session-trailer': CLAUDE + '-Sess' + 'ion: abc123',
    'attr-coauthor-name': f'{TRAILER}{CLAUDE} Opus <x{AT}example.test>',
    'attr-coauthor-address': f'{TRAILER}Someone <{AI_ADDRESS}>',
}
ALLOW_LINES = {
    'home-placeholders': f'{HOME}/user/x and {LINUX_HOME}',
    'windows-home-placeholders': 'C:' + f'\\{USERS}\\runneradmin\\a and {WINDOWS_HOME}',
    'email-placeholders': f'a{AT}example.com and {MAIL}',
    'publisher-urls': f'github.com/{PUBLISHER}/skillsync/issues/1 and {PUBLISHER}',
    'publisher-license': f'Copyright (c) 2026 {PUBLISHER}',
}

# Project patterns: the corners a preselection of rules or a `search` gate could break.
PROJECT = {
    'schema': 1,
    'patterns': [
        {'id': 'p-empty-first', 'category': 'custom', 'regex': 'q*', 'paths': ['special/*']},
        {'id': 'p-anchor', 'category': 'custom', 'regex': r'^ANCHOR\d$'},
        {'id': 'p-end', 'category': 'custom', 'regex': r'TAILWORD(?!.)'},
        {'id': 'p-lookbehind', 'category': 'custom', 'regex': r'(?<![a-z])zqz\b'},
        {'id': 'p-multiline', 'category': 'custom', 'regex': r'^MMARK', 'flags': ['multiline']},
        {'id': 'p-many', 'category': 'custom', 'regex': 'vv'},
        {'id': 'p-docs-a', 'category': 'custom', 'regex': 'ONLYHERE', 'paths': ['docs/a*']},
        {'id': 'p-name-only', 'category': 'custom', 'regex': 'NAMEONLY', 'paths': ['LICENSE*']},
        {'id': 'p-commit', 'category': 'custom', 'regex': 'COMMITWORD', 'applies_to': ['commit']},
        {'id': 'p-filename', 'category': 'custom', 'regex': 'FILEWORD', 'applies_to': ['filename']},
        {'id': 'p-content', 'category': 'custom', 'regex': 'CONTENTWORD', 'applies_to': ['content']},
        {'id': 'p-attrib-class', 'category': 'custom', 'regex': 'CLASSWORD', 'path_classes': ['atrybucje']},
        {'id': 'p-inne-class', 'category': 'custom', 'regex': 'INNEWORD', 'path_classes': ['inne']},
    ],
    'allow': [
        {'id': 'a-anchor-zero', 'regex': r'^ANCHOR0$'},
        {'id': 'a-docs-only', 'regex': 'vvvv', 'paths': ['docs/*']},
    ],
}

PATHS = ['skills/x/SKILL.md', 'skills/notes.md', 'docs/a.md', 'docs/b.md', 'LICENSE', 'NOTICE', 'README.md', 'tests/data.txt',
         'tests/test_x.py', '.github/workflows/ci.yml', 'build.py', 'root.txt', 'special/s.txt', 'x/y/z.cfg']

# Content that is about line splitting (W1) and about hits that are not first or not at column 1 (W3).
TRICKY = [
    'first line\nANCHOR1\nlast',
    'first\r\nANCHOR2\r\nlast\r\n',
    'first\rANCHOR3\rlast',
    'a\x0bANCHOR4\x0cANCHOR5\x1cANCHOR6\x85ANCHOR7 ANCHOR8 ANCHOR9',
    'ANCHOR0\nxANCHOR1\nANCHOR1x',
    'one\ntwo TAILWORD\nthree TAILWORD and more\nTAILWORD',
    'one\nMMARK\n MMARK\nMMARK twice MMARK',
    'azqz zqz zqz.zqz',
    'vvvvv and vv, vv vvvv',
    'abc qqq def q',
    'no q at start: qq',
    '  indented CONTENTWORD FILEWORD COMMITWORD CLASSWORD INNEWORD NAMEONLY ONLYHERE',
    '\n\n\n' + PATTERN_LINES['email'] + '\n\n' + PATTERN_LINES['home-linux'],
    f'{MAIL} {MAIL} {LINUX_HOME} {D27_SOURCE} {D27_SOURCE}',
    f'{CLIENT} and {NICK} next to {MAIL}',
    f'github.com/{PUBLISHER}/skillsync and {PUBLISHER} alone',
]


def identity_terms():
    return [{'term': CLIENT, 'kind': 'org'}, {'term': NICK, 'kind': 'owner-nick'},
            {'term': PUBLISHER, 'kind': 'publisher'}]


def prepared_for(root, terms=None, trailer_allow=(), project=True, target_kind='org'):
    """`leakguard.Prepared` for the target `mine` with one foreign identity layer and the project patterns."""
    identity = Path(root) / 'identity.yaml'
    identity.write_text(yaml.safe_dump({'schema': 1, 'layer': 'other', 'terms': terms or identity_terms()}), encoding='utf-8')
    prepared = leakguard.prepare(target=TARGET, targets={TARGET: {'scope': 'org-private', 'kind': target_kind}, 'other': {'scope': 'private'}},
                                 identity_files=[identity], trailer_allow=trailer_allow)
    if project:
        prepared.patterns = prepared.patterns.merged(leakguard.parse_patterns(PROJECT, 'target'))
    return prepared


def scanner_of(factory, prepared):
    return factory(prepared.patterns, prepared.matcher, prepared.target, prepared.target_kind, prepared.trailer_allow)


def run(factory, prepared, operations, history=False):
    """Findings of ONE scanner over all `operations` in order (state kept between calls would show here)."""
    scanner = scanner_of(factory, prepared)
    if history:
        leakguard._ignore_legacy_attribution(scanner)
    for name, args, kwargs in operations:
        getattr(scanner, name)(*args, **kwargs)
    return scanner.findings


def op(name, *args, **kwargs):
    return (name, args, kwargs)


def commit_ops():
    lines = list(PATTERN_LINES.values()) + list(ALLOW_LINES.values()) + TRICKY
    ops = []
    for index, line in enumerate(lines):
        sha = f'{index:012x}' + '0' * 28   # the first 12 characters are the location
        fields = [('author-name', line, False), ('author-email', MAIL, True), ('committer-name', f'{CLIENT} Dev', False),
                  ('committer-email', f'dev{AT}{CLIENT.lower()}.org', True)]
        ops.append(op('commit', sha, fields, f'subject\n\n{line}\n{TRAILER}Bot <bot{AT}corp.test>\n', 'message'))
        ops.append(op('commit', sha, [('tagger-name', line, False), ('tagger-email', line, True)], line, 'message', kind='tag'))
        ops.append(op('line', line, 'filename', 'instrukcje', f'@tag:{sha[:12]}', f'@tag:{sha[:12]}', 'tag-name'))
        # the same line as the value of an e-mail header and as an ordinary value, in both orders
        ops.append(op('line', line, 'commit', 'atrybucje', f'p{index}', f'p{index}', 'plain'))
        ops.append(op('line', line, 'commit', 'atrybucje', f'p{index}', f'p{index}', 'header', header_email=True))
        ops.append(op('line', line, 'commit', 'atrybucje', f'p{index}', f'p{index}', 'plain-again'))
    return ops


def synthetic_ops():
    contents = list(PATTERN_LINES.values()) + list(ALLOW_LINES.values()) + TRICKY
    ops = []
    for rel in PATHS:
        ops.append(op('filename', rel, rel))
        for index, content in enumerate(contents):
            ops.append(op('text', content, rel, rel, f'{index}:', False))
        ops.append(op('text', '\n'.join(contents), rel, rel, 'all:', False))
        ops.append(op('text', '\n'.join(contents), rel, rel, 'exempt:', True))
    # a path that is itself a hit, as a file name and as content of that file, in both orders
    for rel in (f'docs/{MAIL}', f'skills/FILEWORD-CONTENTWORD-{CLIENT}.md', f'skills/{D27_ICON_A}.md', 'LICENSE-NAMEONLY', 'special/qq.txt'):
        ops += [op('filename', rel, rel), op('text', f'{rel}\nFILEWORD CONTENTWORD {rel}', rel, rel, 'a:', False),
                op('filename', rel, rel, 'staged:')]
    # same path class, different `paths`: alternate between the files
    for _ in range(2):
        for rel in ('docs/a.md', 'docs/b.md', 'LICENSE', 'NOTICE'):
            ops.append(op('text', f'ONLYHERE NAMEONLY vvvv {ALLOW_LINES["publisher-license"]}\n{ALLOW_LINES["publisher-license"]}',
                          rel, rel, 'p:', False))
    return ops + commit_ops()


def random_ops(seed=2700, files=250):
    rng = random.Random(seed)
    pieces = (list(PATTERN_LINES.values()) + list(ALLOW_LINES.values())
              + ['ANCHOR1', 'TAILWORD', 'zqz', 'MMARK', 'vv', 'q', 'qq', 'ONLYHERE', 'NAMEONLY', 'COMMITWORD', 'FILEWORD', 'CONTENTWORD',
                 'CLASSWORD', 'INNEWORD', CLIENT, CLIENT.lower() + 'owi', NICK, PUBLISHER, AT, '/', '\\', '.', '-', '_', 'git', 'zażółć',
                 'example.com', ' ', ' ', ' '])
    ends = ['\n', '\r\n', '\r', '\x0c', ' ']

    def line():
        return ''.join(rng.choice(pieces) + rng.choice(['', ' ', ' ']) for _ in range(rng.randrange(0, 6)))

    ops = []
    for number in range(files):
        rel = rng.choice(PATHS)
        content = ''.join(line() + rng.choice(ends) for _ in range(rng.randrange(1, 6)))
        ops.append(op('text', content, rel, rel, f'r{number}:', rng.random() < 0.1))
        if rng.random() < 0.3:
            name = rng.choice(PATHS) + line().replace('\\', '-')
            ops.append(op('filename', name, name))
        if rng.random() < 0.2:
            ops.append(op('commit', f'{number:012x}' + '0' * 28, [('author-name', line(), False), ('author-email', line(), True)], content, 'message'))
    return ops


def repository_files():
    """Tracked files of this checkout (a tree without git is walked)."""
    listed = subprocess.run(['git', 'ls-files', '-z'], cwd=str(ROOT), capture_output=True, check=False)
    if not listed.returncode and listed.stdout:
        return sorted(os.fsdecode(item) for item in listed.stdout.split(b'\0') if item)
    found = []
    for directory, dirs, names in os.walk(ROOT):
        dirs[:] = [name for name in dirs if name not in ('.git', '__pycache__', 'node_modules')]
        found += [Path(directory, name).relative_to(ROOT).as_posix() for name in names]
    return sorted(found)


def repository_ops(rels):
    ops = []
    for rel in rels:
        path = ROOT / rel
        ops.append(op('filename', rel, rel))
        if path.is_symlink() or not path.is_file():
            continue
        text = leakguard._decode(path.read_bytes())
        if text is not None:
            ops.append(op('text', text, rel, rel, '', leakguard._exempt_rel(rel, text, ROOT)))
    return ops


class DifferentialCase(IsolatedTestCase):
    def assert_same(self, prepared, operations, history=False, least=1):
        expected = run(reference.FrozenScanner, prepared, operations, history)
        actual = run(leakguard._Scanner, prepared, operations, history)
        self.assertGreaterEqual(len(expected), least, 'the corpus gives too few findings to compare anything')
        self.assertEqual(sorted(expected - actual), [], 'findings of the reference that the product lost')
        self.assertEqual(sorted(actual - expected), [], 'findings of the product that the reference does not have')
        return expected


class CorpusCoversTheRules(DifferentialCase):
    def test_every_builtin_pattern_and_allow_has_a_matching_line(self):
        builtin = leakguard.load_patterns()
        for rules, lines in ((builtin.patterns, PATTERN_LINES), (builtin.allow, ALLOW_LINES)):
            self.assertEqual(sorted(rule.id for rule in rules), sorted(lines), 'a builtin rule was added or removed: give it a line here')
            for rule in rules:
                self.assertTrue(any(m.end() > m.start() for m in rule.compiled.finditer(lines[rule.id])), rule.id)

    def test_every_project_pattern_finds_something_in_the_corpus(self):
        prepared = prepared_for(self.root)
        prepared.matcher = leakguard.TermMatcher([])
        project = leakguard.parse_patterns(PROJECT, 'target')
        operations = synthetic_ops()
        for rule in project.patterns:
            with self.subTest(rule=rule.id):
                prepared.patterns = leakguard.PatternSet([rule], project.allow)
                self.assertTrue(run(reference.FrozenScanner, prepared, operations))


class SyntheticCorpusTest(DifferentialCase):
    def test_synthetic_lines_for_every_surface(self):
        found = self.assert_same(prepared_for(self.root), synthetic_ops(), least=500)
        categories = {category for _, category, _ in found}
        self.assertEqual(categories, {'d27', 'owner-path', 'email', 'attribution', 'custom', 'identity-org', 'identity-owner-nick',
                                      'identity-publisher'})

    def test_reversed_order_of_the_same_calls(self):
        self.assert_same(prepared_for(self.root), synthetic_ops()[::-1], least=500)

    def test_other_target_kinds_and_an_allowed_trailer(self):
        for kind in ('core', 'personal'):
            with self.subTest(kind=kind):
                prepared = prepared_for(self.root, target_kind=kind, trailer_allow=(f'bot{AT}corp.test', AI_ADDRESS))
                self.assert_same(prepared, synthetic_ops(), least=500)

    def test_history_mode_scanner(self):
        self.assert_same(prepared_for(self.root), synthetic_ops(), history=True, least=500)

    def test_without_project_patterns_and_without_identities(self):
        prepared = prepared_for(self.root, project=False)
        prepared.matcher = leakguard.TermMatcher([])
        self.assert_same(prepared, synthetic_ops(), least=200)

    def test_random_corpus_with_a_fixed_seed(self):
        self.assert_same(prepared_for(self.root), random_ops(), least=500)

    def test_scan_texts_api(self):
        prepared = prepared_for(self.root)
        items = [(rel, '\n'.join(TRICKY + list(PATTERN_LINES.values()))) for rel in PATHS]
        for surface in ('content', 'filename'):
            with self.subTest(surface=surface):
                if surface == 'filename':
                    items = [(f'{rel}-{MAIL}', '') for rel in PATHS]
                actual = leakguard.scan_texts(items, prepared, surface)
                with mock.patch.object(leakguard, '_Scanner', reference.FrozenScanner):
                    self.assertIsInstance(prepared.scanner(), reference.FrozenScanner)
                    expected = leakguard.scan_texts(items, prepared, surface)
                self.assertTrue(expected['findings'])
                self.assertEqual(actual, expected)


# Patterns that do hit ordinary code and prose: the repository is clean for the builtin ones, so they alone would compare empty sets.
ORDINARY = {'schema': 1, 'patterns': [{'id': 'r-def', 'category': 'custom', 'regex': r'^def \w+'},
                                      {'id': 'r-open-colon', 'category': 'custom', 'regex': r'\):$'},
                                      {'id': 'r-word', 'category': 'custom', 'regex': r'\breturn\b', 'paths': ['*.py']}]}


class RepositoryCorpusTest(DifferentialCase):
    """The repository itself. `tests/` is more than half of it, so only every fourth file of it is read (the run time of the module)."""

    def test_the_files_of_the_repository(self):
        rels = repository_files()
        rels = [rel for rel in rels if not rel.startswith('tests/')] + [rel for rel in rels if rel.startswith('tests/')][::4]
        self.assertGreater(len(rels), 300)
        prepared = prepared_for(self.root, project=False)
        prepared.patterns = prepared.patterns.merged(leakguard.parse_patterns(ORDINARY, 'target'))
        prepared.matcher = leakguard.TermMatcher([])   # identities are compared on a sample below (their matcher is slow)
        self.assert_same(prepared, repository_ops(rels), least=200)

    def test_a_sample_of_the_repository_with_identities_and_project_patterns(self):
        terms = [{'term': 'skillsync', 'kind': 'org'}, {'term': 'manifest', 'kind': 'owner-nick'}, {'term': PUBLISHER, 'kind': 'publisher'}]
        prepared = prepared_for(self.root, terms=terms)
        prepared.patterns = prepared.patterns.merged(leakguard.parse_patterns(ORDINARY, 'target'))
        self.assert_same(prepared, repository_ops(repository_files()[::25]), least=100)


class LeakcheckModesTest(IsolatedTestCase):
    """The whole `leakcheck` report (worktree, staged, range with an annotated tag, history, text) with the product and the frozen scanner."""

    def build(self):
        repo = self.make_repo(email=f'dev{AT}corp.test', user='Dev Example')
        write(repo / '.leakguard' / 'patterns.yaml', yaml.safe_dump(PROJECT))
        git(repo, 'add', '.leakguard')
        base = commit_file(repo, 'root.txt', 'base\n', 'base commit')
        body = '\n'.join(list(PATTERN_LINES.values()) + TRICKY) + '\n'
        for number, rel in enumerate(('skills/x/SKILL.md', 'docs/a.md', 'docs/b.md', 'LICENSE', 'special/s.txt', 'tests/data.txt')):
            commit_file(repo, rel, body, f'step {number} COMMITWORD {CLIENT}\n\n{PATTERN_LINES["attr-coauthor-address"]}\n',
                        author=(f'{NICK} Author', MAIL), committer=(f'{CLIENT} Dev', f'c{AT}corp.test'))
        commit_file(repo, f'skills/FILEWORD-{CLIENT}.md', 'clean\n', PATTERN_LINES['attr-claude-footer'])
        git(repo, 'tag', '-a', f'v-{D27_ICON_A}', '-m', f'tag COMMITWORD {CLIENT}\n\n{PATTERN_LINES["email"]}')
        write(repo / 'staged.md', body)
        git(repo, 'add', 'staged.md')
        write(repo / 'untracked' / f'{CLIENT}.md', body)
        return repo, base

    def test_every_mode_gives_the_same_report(self):
        repo, base = self.build()
        identity = self.root / 'identity.yaml'
        identity.write_text(yaml.safe_dump({'schema': 1, 'layer': 'other', 'terms': identity_terms()}), encoding='utf-8')
        common = dict(target=TARGET, targets={TARGET: {'scope': 'org-private', 'kind': 'org', 'authors': [f'dev{AT}corp.test']},
                                              'other': {'scope': 'private'}}, identity_files=[identity])
        modes = {'worktree': {}, 'staged': {}, 'history': {}, 'range': {'rev_range': f'{base}..v-{D27_ICON_A}'},
                 'text': {'texts': [('description', '\n'.join(TRICKY + list(PATTERN_LINES.values())))]}}
        created = []

        class Counting(reference.FrozenScanner):
            def __init__(self, *args):
                created.append(self)
                super().__init__(*args)

        for mode, extra in modes.items():
            with self.subTest(mode=mode):
                actual = leakguard.leakcheck(repo, mode=mode, **common, **extra)
                before = len(created)
                with mock.patch.object(leakguard, '_Scanner', Counting):
                    expected = leakguard.leakcheck(repo, mode=mode, **common, **extra)
                self.assertEqual(len(created), before + 1, 'the reference scanner was not used')
                self.assertEqual(expected['status'], 'FAIL', expected.get('reason'))
                self.assertGreater(len(expected['findings']), 5)
                if mode == 'range':
                    self.assertTrue([f for f in expected['findings'] if f['path'].startswith('@tag:')])
                self.assertEqual(actual, expected)


class _Match(reference.FrozenScanner):
    """A gate with `match` instead of `search`."""

    def spans(self, rule, text):
        return super().spans(rule, text) if rule.compiled.match(text) else []


class _FirstOnly(reference.FrozenScanner):
    """The hit of `search` taken as the only hit."""

    def spans(self, rule, text):
        found = rule.compiled.search(text)
        return [found.span()] if found and found.end() > found.start() else []


class _EmptyFirst(reference.FrozenScanner):
    """A rule skipped when what `search` finds is empty, although `finditer` goes on to a nonempty match."""

    def spans(self, rule, text):
        found = rule.compiled.search(text)
        return super().spans(rule, text) if found and found.end() > found.start() else []


class _WholeContent(reference.FrozenScanner):
    """`search` over the content of the file instead of over each line."""

    content = None

    def text(self, content, rel, path, prefix, exempt):
        self.content = content
        super().text(content, rel, path, prefix, exempt)
        self.content = None

    def spans(self, rule, text):
        if self.content is not None and rule.compiled.search(self.content) is None:
            return []
        return super().spans(rule, text)


class _Cached(reference.FrozenScanner):
    """Rules chosen once per key; `key` is what a wrong preselection would forget about."""

    def __init__(self, *args):
        super().__init__(*args)
        self.cache = {}

    def selected(self, surface, cls, rel, header_email):
        found = self.cache.get(self.key(surface, cls, rel))
        if found is None:
            found = self.cache[self.key(surface, cls, rel)] = super().selected(surface, cls, rel, header_email)
        return found


class _CachedByClass(_Cached):
    def key(self, surface, cls, rel):
        return surface, cls


class _CachedWithoutSurface(_Cached):
    def key(self, surface, cls, rel):
        return cls, rel


class _CachedWithHeader(_Cached):
    """The `header_email` of the first call stays in the choice."""

    def key(self, surface, cls, rel):
        return surface, cls, rel


class _NoEmailRule(reference.FrozenScanner):
    def selected(self, surface, cls, rel, header_email):
        return [rule for rule in super().selected(surface, cls, rel, header_email) if rule.id != 'email']


class _ExemptSkipsIdentities(reference.FrozenScanner):
    def identity_hits(self, text, cls, exempt):
        return [] if exempt else super().identity_hits(text, cls, exempt)


class MutantsAreSeen(DifferentialCase):
    """Proof that the comparison can fail: every weakened scanner differs from the reference on the synthetic corpus."""

    def test_each_weakened_scanner_differs(self):
        prepared = prepared_for(self.root)
        operations = synthetic_ops()
        expected = run(reference.FrozenScanner, prepared, operations)
        for mutant in (_Match, _FirstOnly, _EmptyFirst, _WholeContent, _CachedByClass, _CachedWithoutSurface, _CachedWithHeader,
                       _NoEmailRule, _ExemptSkipsIdentities):
            with self.subTest(mutant=mutant.__name__):
                self.assertNotEqual(run(mutant, prepared, operations), expected)

    def test_a_cache_with_the_full_key_and_the_header_filtered_per_call_is_equal(self):
        """The control of the cache mutants: choosing once per `(surface, class, path)` itself changes nothing."""

        class Right(_Cached):
            def selected(self, surface, cls, rel, header_email):
                key = surface, cls, rel
                if key not in self.cache:
                    self.cache[key] = reference.FrozenScanner.selected(self, surface, cls, rel, False)
                return [rule for rule in self.cache[key] if not (header_email and rule.category == 'email')]

        prepared = prepared_for(self.root)
        self.assertEqual(run(Right, prepared, synthetic_ops()), run(reference.FrozenScanner, prepared, synthetic_ops()))

    def test_a_dropped_rule_in_the_product_input_is_reported_by_the_comparison(self):
        prepared = prepared_for(self.root)
        weak = prepared_for(self.root)
        weak.patterns = leakguard.PatternSet([r for r in weak.patterns.patterns if r.id != 'home-linux'], weak.patterns.allow)
        self.assertNotEqual(run(leakguard._Scanner, weak, synthetic_ops()), run(reference.FrozenScanner, prepared, synthetic_ops()))


if __name__ == '__main__':
    unittest.main()
