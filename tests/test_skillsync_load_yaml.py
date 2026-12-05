"""`common.load_yaml` against `yaml.safe_load`: the same value (types too) or an error of the same base class (PERF-PY K1).

Everything that could end the interpreter (deep nesting read by libyaml) runs in a subprocess.
"""
import ast
import io
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skillsync_workflow import common  # noqa: E402
from skillsync_workflow.common import YAML_C_DEPTH_LIMIT, _yaml_depth_bound, load_yaml  # noqa: E402

HAS_LIBYAML = hasattr(yaml, 'CSafeLoader')
SKIPPED_DIRS = {'.git', '.skillsync', 'node_modules', '__pycache__', '.venv'}
# Files that still call `yaml.safe_load` themselves: they are converted after the dashboard branch is merged.
NOT_YET_CONVERTED = ('dashboard_listen.py',)


def canon(value, seen):
    """A comparable form that keeps the types, the order of mappings and the sharing (anchors, recursive aliases)."""
    if isinstance(value, (list, dict, set, tuple)):
        if id(value) in seen:
            return ('ref', seen[id(value)])
        seen[id(value)] = len(seen)
        kind = type(value).__name__
        if isinstance(value, dict):
            return (kind, [(canon(key, seen), canon(item, seen)) for key, item in value.items()])
        if isinstance(value, set):
            return (kind, sorted(repr(item) for item in value))
        return (kind, [canon(item, seen) for item in value])
    if isinstance(value, float) and math.isnan(value):
        return ('float', 'nan')
    return (type(value).__name__, repr(value))


def outcome(load, source):
    """`(('value', canonical) | ('error', base class), exception or None)`."""
    try:
        return ('value', canon(load(source), {})), None
    except yaml.YAMLError as exc:
        return ('error', 'YAMLError'), exc
    except Exception as exc:  # noqa: BLE001 - a constructor raises ValueError, KeyError… too
        return ('error', type(exc).__name__), exc


def mark_line(exc):
    mark = getattr(exc, 'problem_mark', None) or getattr(exc, 'context_mark', None)
    return None if mark is None else (mark.name, mark.line)


def repository_documents():
    for folder, names, files in os.walk(ROOT):
        names[:] = sorted(name for name in names if name not in SKIPPED_DIRS)
        for name in sorted(files):
            path = Path(folder) / name
            if path.suffix not in ('.yaml', '.yml', '.md') or path.is_symlink():
                continue
            text = path.read_text(encoding='utf-8', errors='replace')
            if path.suffix == '.md':
                if not text.startswith('---\n') or len(text.split('---', 2)) != 3:
                    continue
                text = text.split('---', 2)[1]
            yield path.relative_to(ROOT).as_posix(), text


EDGE_CASES = [
    '', '\n', '# comment\n', '---\n', '...\n', '--- 1\n--- 2\n',
    'a: 1\na: 2\n', 'a: &x [1]\nb: *x\n', 'a: *x\n', 'a: &a [*a]\n', '&m {self: *m}\n',
    'a: &x {k: 1}\nb: {<<: *x, j: 2}\n', 'x: &x {k: 1}\ny: &y {j: 2}\nz: {<<: [*x, *y]}\n', '<<: 1\n', 'a: <<\n', 'a: =\n', '=: 1\n',
    'a0: &a0 [x]\n' + ''.join(f'a{i}: &a{i} [*a{i - 1}, *a{i - 1}]\n' for i in range(1, 30)),
    'd: 2001-01-01\n', 'd: 2001-13-45\n', 't: 2001-12-14t21:59:43.10-05:00\n', 't: 2001-12-14 21:59:43 Z\n',
    'a: 010\nb: 0x1F\nc: 0b11\nd: 1:30:00\ne: yes\nf: off\ng: ~\nh: .inf\ni: .NaN\nj: 1_000\nk: 1.0e+3\nl: "010"\nm: 0o17\nn: y\no: -1:30.5\n',
    'a: ' + '9' * 100 + '\n', 'a: ' + '9' * 5000 + '\n',
    '\ufeffa: 1\n', 'a: 1\x85b: 2\n', 'a: 1\u2028b: 2\n', 'a: x\u2029  y\n', 'a: 1\rb: 2\r', 'a: >\r\n  x\r\n  y\r\n', 'a: |\n\tx\n',
    'a: \x00\n', 'a: \x07\n', 'a: \x7f\n', 'a: \ufffe\n', 'a: ą \U0001F600\n', 'a: "\\/\\x41\\u0105\\U0001F600\\N\\_\\L\\P"\n',
    '\ta: 1', 'a: 1\n\tb: 2', 'a:\n\t- x\n', 'a: 1\n\n\t\n',
    'a: !foo b\n', '!x [1]\n', 'a: !!python/name:os.system\n', 'a: !!python/object/apply:os.system [x]\n', 'a: !!python/tuple [1]\n',
    'a: !!str 1\n', 'a: !!int x\n', 'a: !!bool x\n', 'a: !!float x\n', 'a: !!timestamp x\n', 'a: !!binary "###"\n', 'a: !!binary aGVq\n',
    'a: !!set {x: null}\n', 'a: !!omap [x: 1]\n', 'a: !!pairs [x: 1, x: 2]\n', 'a: ! 12\n',
    '[1, 2\n', '{b: 1\n', 'a: "x\n', "a: 'x\n", 'a: b: c\n', 'a:\n - b\n- c\n', '@x\n', '`x\n', 'a: 1\n  b: 2\n', 'a: - b\n',
    'a: 1\nb: [\n', '? [1]\n: 2\n', '? {a: 1}\n: 2\n', '? - a\n: - b\n', '? a\n: - - x\n', '[a:b]\n', '{a:1}\n', '{"a":1}\n', '[? a: b]\n',
    '[a, ]\n', '- - - x\n', 'a' * 1100 + ': 1\n', 'a: >2\n   x\n', 'a: &a.b 1\n',
    '%YAML 1.1\n---\na: 1\n', '%YAML 1.2\n---\na: 1\n', '%YAML 2.0\n---\n', '%TAG ! !foo-\n---\na: !x 1\n',
]
BYTES_CASES = [b'a: 1\n', b'\xef\xbb\xbfa: 1\n', b'\xff\xfea\x00', b'a: \xff\n', b'a: \xc3\x28\n', b'a: "\x00"\n', b'']
# Inputs on which the libyaml loader and the pure loader differ (PyYAML 6.0.2, libyaml 0.2.5): `load_yaml` must read them as the pure one.
DIVERGENT_CASES = [
    'a:\tb', 'a: b\t\n', 'a: b\t# c\n', '- a\t\n', 'a: "b"\t\n', 'a: [1,\t2]\n',  # pure: ScannerError, libyaml: a value
    'a: |#\n', 'a: >#\n',                                                        # pure: ScannerError, libyaml: ''
    'a: !\n',                                                                    # pure: None, libyaml: ''
    '\n\ufeff', '\n\ufeff:', '\ufeff\ufeff',                                     # a BOM after the first character
    '[a?b]\n', 'url: [http://x/y?z=1]\n', '{a?}',                             # pure: YAMLError, libyaml: a value (`?` in a flow plain scalar)
    '[a:]\n',                                                                   # pure: a value, libyaml: YAMLError
    '[?]\n', 'a: "\\ud800"\n',                                                   # pure: a value, libyaml: YAMLError
    '\ud800',                                                                    # pure: ReaderError, libyaml: UnicodeEncodeError
    '[!!str, a]', '{k: !!null, j: 1}', 'a: !!str%00x b',                          # pure: YAMLError, libyaml: a value (the end of a tag)
    'a: !<!>',                                                                    # pure: None, libyaml: ''
    '%YAML 1.1#\n--- a\n',                                                        # pure: ScannerError, libyaml: 'a'
]

# Pieces of the random documents: indicators, tags, block headers, line breaks, BOM, tabs, control characters, surrogates and plain words.
FUZZ_PIECES = [
    'a', 'b', '1', ' ', ' ', ' ', '\n', '\n', ':', ': ', '- ', '-', '?', '? ', '[', ']', '{', '}', ',', '&', '*', '!', '!!', '|', '>', '"', "'",
    '#', '%', '@', '`', '\\', '.', '---', '...', '<<', '~', '=', '+', '_', '0x', 'e', '\r\n', '\r', '\x85', '\u2028', '\u2029', '\ufeff', '\x00',
    '\x07', '\x7f', '\ud800', '\ufffe', '\xa0', 'ą', '<', 'str', 'YAML', 'TAG', '1.2', 'null', '2001-01-01', ';', '/', '\t', 'xxx', '\\u', '\\x',
    'd800', '"a": ', 'a: ', '  - ', '&a ', '*a ', '!!str ', '!!str,', '!<!>', '!!null', '%YAML', '%TAG ! ', '%YAML 1.1\n', '--- ', '|-\n  ', '>+2\n', '0', '9' * 30, '^', '$', '(',
]
FUZZ_SEED, FUZZ_DOCUMENTS = 20261205, 40000

DEEP_PROBE = r'''
import json, sys, threading, yaml
sys.path.insert(0, sys.argv[1])
from skillsync_workflow.common import load_yaml
n = 100000
forms = {
    'flow-seq': '[' * n, 'flow-seq-closed': '[' * n + ']' * n, 'flow-map': '{' * n, 'flow-pair': '[a: ' * n + ']' * n,
    'dash': '- ' * n + 'x', 'dash-tab': '-\t' * n + 'x', 'question': '? ' * n + 'x', 'mixed': '- ? ' * n + 'x',
    'explicit-value': '? a\n: ' + '- ' * n + 'x', 'bom-line': 'a:\n\ufeff' + '- ' * n + 'x',
    'breaks': 'a: 1\x85' + '- ' * n + 'x', 'anchored': '&a [' * n, 'tagged': '!!seq [' * n,
}
results = {}
for name, text in forms.items():
    for label, load in (('product', load_yaml), ('pure', yaml.safe_load)):
        if label == 'pure' and name not in ('flow-seq', 'dash'):
            continue  # the pure scanner needs quadratic time for some of these
        try:
            load(text)
            results[name + ':' + label] = 'value'
        except BaseException as exc:
            results[name + ':' + label] = 'YAMLError' if isinstance(exc, yaml.YAMLError) else type(exc).__name__
print(json.dumps(results))
'''

# For every nesting form: the largest depth the gate still gives to libyaml (read on a thread with the given stack) and the next one.
BOUNDARY_PROBE = r'''
import json, sys, threading, yaml
sys.path.insert(0, sys.argv[1])
from skillsync_workflow.common import YAML_C_DEPTH_LIMIT as LIMIT, _yaml_depth_bound as bound, load_yaml
forms = {
    'flow-seq': lambda n: '[' * n + ']' * n,
    'flow-map': lambda n: '{a: ' * n + 'x' + '}' * n,
    'flow-pair': lambda n: '[a: ' * n + 'x' + ']' * n,
    'dash': lambda n: '- ' * n + 'x',
    'question': lambda n: '? ' * n + 'x',
    'explicit-value': lambda n: '? a\n: ' + '- ' * n + 'x',
    'indented-maps': lambda n: ''.join(' ' * i + 'a:\n' for i in range(n)),
    'indentless-sequences': lambda n: ''.join(' ' * i + 'a:\n' + ' ' * i + '-\n' for i in range(n)),
    'indented-explicit': lambda n: ''.join(' ' * i + '?\n' for i in range(n)),
    'anchor-lines': lambda n: ''.join(' ' * i + f'&a{i} k:\n' for i in range(n)),
}
def depth(text):
    level = top = 0
    for event in yaml.parse(text, Loader=yaml.SafeLoader):
        if isinstance(event, (yaml.MappingStartEvent, yaml.SequenceStartEvent)):
            level += 1
            top = max(top, level)
        elif isinstance(event, (yaml.MappingEndEvent, yaml.SequenceEndEvent)):
            level -= 1
    return top
real = yaml.load
results = {}
for name, form in forms.items():
    low, high = 1, 2000
    while low < high:
        middle = (low + high + 1) // 2
        low, high = (middle, high) if bound(form(middle)) <= LIMIT else (low, middle - 1)
    entry = results[name] = {'n': low}
    for label, n in (('under', low), ('over', low + 1)):
        text = form(n)
        used = []
        def spy(stream, Loader):
            used.append(Loader.__name__)
            return real(stream, Loader=Loader)
        status = []
        def run():
            yaml.load = spy
            try:
                load_yaml(text)
                status.append('value')
            except BaseException as exc:
                status.append('YAMLError' if isinstance(exc, yaml.YAMLError) else type(exc).__name__)
            finally:
                yaml.load = real
        threading.stack_size(int(sys.argv[2]) * 1024)
        thread = threading.Thread(target=run)
        thread.start()
        thread.join()
        entry[label] = {'loader': used[0], 'status': status[0], 'bound': bound(text), 'depth': depth(text)}
print(json.dumps(results))
'''


def run_probe(code, *args):
    done = subprocess.run([sys.executable, '-c', code, str(ROOT), *args], capture_output=True, text=True, encoding='utf-8', timeout=600,
                          env={**os.environ, 'PYTHONIOENCODING': 'utf-8', 'PYTHONDONTWRITEBYTECODE': '1', 'SKILLSYNC_YAML_PURE': ''})
    if done.returncode != 0:
        raise AssertionError(f'the probe process ended with {done.returncode}: {done.stderr[-2000:]}')
    return json.loads(done.stdout.splitlines()[-1])


class LoadYamlDifferentialTests(unittest.TestCase):
    def setUp(self):
        patched = mock.patch.dict(os.environ, {'SKILLSYNC_YAML_PURE': ''})  # else the pure loader would be compared with itself
        patched.start()
        self.addCleanup(patched.stop)

    def assert_same(self, source):
        expected, expected_exc = outcome(yaml.safe_load, source)
        actual, actual_exc = outcome(load_yaml, source)
        self.assertEqual(actual, expected)
        if mark_line(expected_exc) is not None:
            self.assertEqual(mark_line(actual_exc), mark_line(expected_exc))

    def test_every_yaml_file_and_front_matter_of_the_repository(self):
        names, by_libyaml = [], []
        real = yaml.load
        for name, text in repository_documents():
            names.append(name)
            used = []

            def spy(stream, Loader):
                used.append(Loader.__name__)
                return real(stream, Loader=Loader)
            with self.subTest(file=name):
                expected = outcome(yaml.safe_load, text)[0]
                with mock.patch.object(common.yaml, 'load', spy):
                    actual = outcome(load_yaml, text)[0]
                self.assertEqual(actual, expected)
            if used == ['CSafeLoader']:
                by_libyaml.append(name)
        self.assertGreater(len(names), 200)
        self.assertGreater(len([name for name in names if name.startswith('library/')]), 20)
        if HAS_LIBYAML:  # else the comparison above is the pure loader against itself
            self.assertGreater(len(by_libyaml), 0.8 * len(names), f'{len(by_libyaml)} of {len(names)} documents read by libyaml')
            self.assertIn('library/tools/index.yaml', by_libyaml)
            self.assertIn('docs/domain/index.yaml', by_libyaml)

    def test_edge_and_error_cases(self):
        for text in EDGE_CASES:
            with self.subTest(text=text[:80]):
                self.assert_same(text)

    def test_bytes(self):
        for data in BYTES_CASES:
            with self.subTest(data=data):
                self.assert_same(data)

    def test_inputs_on_which_the_loaders_differ(self):
        for text in DIVERGENT_CASES:
            with self.subTest(text=text):
                self.assert_same(text)

    def test_random_documents_with_a_fixed_seed(self):
        source = random.Random(FUZZ_SEED)
        different = []
        for _ in range(FUZZ_DOCUMENTS):
            text = ''.join(source.choice(FUZZ_PIECES) for _ in range(source.randint(1, source.choice((4, 6, 9, 14, 25)))))
            expected, actual = outcome(yaml.safe_load, text)[0], outcome(load_yaml, text)[0]
            if actual != expected:
                different.append((ascii(text), expected, actual))
        self.assertEqual(different[:10], [], f'{len(different)} different documents')

    def test_file_objects(self):
        with tempfile.TemporaryDirectory(prefix='skillsync-yaml-') as folder:
            for index, text in enumerate(('a: [1, 2]\n', '', 'a: 1\nb: [\n', 'a: 1\nb: c: d\n', 'a: \x07\n')):
                path = Path(folder) / f'{index}.yaml'
                path.write_text(text, encoding='utf-8')
                for mode, options in (('r', {'encoding': 'utf-8'}), ('rb', {})):
                    with self.subTest(text=text, mode=mode):
                        with open(path, mode, **options) as handle:
                            expected, expected_exc = outcome(yaml.safe_load, handle)
                        with open(path, mode, **options) as handle:
                            actual, actual_exc = outcome(load_yaml, handle)
                        self.assertEqual(actual, expected)
                        if mark_line(expected_exc) is not None:
                            self.assertEqual(mark_line(actual_exc), mark_line(expected_exc))
                            self.assertEqual(mark_line(actual_exc)[0], str(path))

    def test_a_stream_without_a_name(self):
        for stream in (io.StringIO('a: [\n'), io.BytesIO(b'a: [\n')):
            with self.assertRaises(yaml.YAMLError) as caught:
                load_yaml(stream)
            self.assertEqual(mark_line(caught.exception), ('<file>', 1))

    def test_errors_name_the_line(self):
        for text in ('a: 1\nb: c: d\n', 'a: 1\nb: [1\n', 'a: 1\nb: *missing\n', 'a: 1\nb: !x 2\n'):
            with self.subTest(text=text):
                with self.assertRaises(yaml.YAMLError) as caught:
                    load_yaml(text)
                self.assertRegex(str(caught.exception), r'line [23]\b')


class LoaderChoiceTests(unittest.TestCase):
    def setUp(self):
        patched = mock.patch.dict(os.environ, {'SKILLSYNC_YAML_PURE': ''})
        patched.start()
        self.addCleanup(patched.stop)

    def loader_of(self, source):
        used = []
        real = yaml.load

        def spy(stream, Loader):
            used.append(Loader)
            return real(stream, Loader=Loader)
        with mock.patch.object(common.yaml, 'load', spy):
            outcome(load_yaml, source)
        return used[0]

    @unittest.skipUnless(HAS_LIBYAML, 'PyYAML without libyaml')
    def test_libyaml_reads_ordinary_text_and_the_pure_loader_reads_bytes(self):
        self.assertIs(self.loader_of('a: [1]\n'), yaml.CSafeLoader)
        self.assertIs(self.loader_of(io.StringIO('a: 1\n')), yaml.CSafeLoader)
        self.assertIs(self.loader_of(b'a: 1\n'), yaml.SafeLoader)
        self.assertIs(self.loader_of(io.BytesIO(b'a: 1\n')), yaml.SafeLoader)

    def loaders_of(self, source):
        used = []
        real = yaml.load

        def spy(stream, Loader):
            used.append(Loader.__name__)
            return real(stream, Loader=Loader)
        with mock.patch.object(common.yaml, 'load', spy):
            outcome(load_yaml, source)
        return used

    @unittest.skipUnless(HAS_LIBYAML, 'PyYAML without libyaml')
    def test_what_libyaml_reads_differently_goes_to_the_pure_loader_only(self):
        for text in ('a:\tb', 'a: 1\n\ufeffb: 2\n', 'a: |#\n', 'a: >2-#\n', 'a: !\n', 'a: [!]\n', 'a: !', 'a: [x]\nb: why?\n', 'a: {}\nb: ?\n',
                     '[!!str, a]', 'a: !<!>', 'a: !x%20y b', '%YAML 1.1\n--- a\n'):
            with self.subTest(text=text):
                self.assertEqual(self.loaders_of(text), ['SafeLoader'])
        for text in ('\ufeffa: 1\n', 'a: why?\n', 'a: [x]\n', 'a: "CP!x"\n', 'a: !!str 1\n', 'a: | # c\n  x\n'):
            with self.subTest(text=text):
                self.assertEqual(self.loaders_of(text), ['CSafeLoader'])

    @unittest.skipUnless(HAS_LIBYAML, 'PyYAML without libyaml')
    def test_whatever_libyaml_raises_the_pure_loader_reads_again(self):
        for text in ('a: [\n', 'a: [b:]\n', 'a: "\\ud800"\n', '\ud800', 'd: 2001-13-45\n'):
            with self.subTest(text=ascii(text)):
                self.assertEqual(self.loaders_of(text), ['CSafeLoader', 'SafeLoader'])
        real = yaml.load
        for error in (UnicodeEncodeError('utf-8', 'x', 0, 1, 'x'), RecursionError(), MemoryError(), KeyError('x')):
            def fail_in_libyaml(stream, Loader, error=error):
                if Loader is yaml.CSafeLoader:
                    raise error
                return real(stream, Loader=Loader)
            with self.subTest(error=type(error).__name__), mock.patch.object(common.yaml, 'load', fail_in_libyaml):
                self.assertEqual(load_yaml('a: 1\n'), {'a': 1})
                stream = io.StringIO('a: 2\n')
                self.assertEqual(load_yaml(stream), {'a': 2})

    def test_the_error_of_libyaml_is_not_chained_to_the_error_raised(self):
        with self.assertRaises(yaml.YAMLError) as caught:
            load_yaml('a: [\n')
        self.assertIsNone(caught.exception.__context__)
        with self.assertRaises(yaml.YAMLError) as pure:
            yaml.safe_load('a: [\n')
        self.assertEqual(str(caught.exception), str(pure.exception))

    def test_without_libyaml_the_pure_loader_gives_the_same(self):
        with mock.patch.object(common.yaml, 'CSafeLoader', None, create=True):
            self.assertIs(self.loader_of('a: 1\n'), yaml.SafeLoader)
            for source in [*EDGE_CASES, *DIVERGENT_CASES, *BYTES_CASES]:
                with self.subTest(source=source[:80]):
                    self.assertEqual(outcome(load_yaml, source)[0], outcome(yaml.safe_load, source)[0])

    def test_the_environment_variable_forces_the_pure_loader(self):
        for value in ('1', 'yes', 'false'):
            with self.subTest(value=value), mock.patch.dict(os.environ, {'SKILLSYNC_YAML_PURE': value}):
                self.assertEqual(self.loaders_of('a: [1]\n'), ['SafeLoader'])
                self.assertEqual(self.loaders_of(io.StringIO('a: 1\n')), ['SafeLoader'])
        for value in ('', '0'):
            with self.subTest(value=value), mock.patch.dict(os.environ, {'SKILLSYNC_YAML_PURE': value}):
                self.assertEqual(self.loaders_of('a: [1]\n'), ['CSafeLoader' if HAS_LIBYAML else 'SafeLoader'])

    def test_global_yaml_is_not_patched(self):
        before = (yaml.safe_load, yaml.SafeLoader, yaml.load)
        load_yaml('a: 1\n')
        self.assertEqual((yaml.safe_load, yaml.SafeLoader, yaml.load), before)
        if HAS_LIBYAML:
            self.assertIsNot(yaml.SafeLoader, yaml.CSafeLoader)

    def test_the_bound_counts_brackets_indentation_and_indicators(self):
        self.assertEqual(_yaml_depth_bound(''), 2)
        self.assertEqual(_yaml_depth_bound('[[]] {}'), 2 * 2 + 1 + 0 + 2)
        self.assertEqual(_yaml_depth_bound('a:\n   b: 1\n'), 2 * 3 + 1 + 2)
        self.assertEqual(_yaml_depth_bound('? a\n: - &x - !t ? b\n'), 4 + 2)
        self.assertEqual(_yaml_depth_bound('a: 1\x85\ufeff  - - x'), 2 * 3 + 2 + 2)
        self.assertEqual(_yaml_depth_bound('url: http://x-y?z\n'), 1 + 2)

    @unittest.skipUnless(HAS_LIBYAML, 'PyYAML without libyaml')
    def test_the_repository_is_read_by_libyaml_where_it_is_small(self):
        deep = [name for name, text in repository_documents() if _yaml_depth_bound(text) > YAML_C_DEPTH_LIMIT]
        self.assertEqual(deep, [])


class DeepNestingTests(unittest.TestCase):
    def test_deep_nesting_raises_and_does_not_end_the_process(self):
        results = run_probe(DEEP_PROBE)
        for name in ('flow-seq', 'flow-seq-closed', 'flow-map', 'flow-pair', 'dash', 'dash-tab', 'question', 'mixed',
                     'explicit-value', 'anchored', 'tagged'):
            with self.subTest(form=name):
                self.assertIn(results[name + ':product'], ('RecursionError', 'YAMLError'))
        for name in ('flow-seq', 'dash'):
            self.assertEqual(results[name + ':product'], results[name + ':pure'])
        self.assertEqual(results['dash:product'], 'RecursionError')

    def test_just_under_and_over_the_limit_on_a_small_stack(self):
        # 512 KiB: the default of a macOS secondary thread, the smallest of the supported systems
        results = run_probe(BOUNDARY_PROBE, '512')
        for name, entry in results.items():
            with self.subTest(form=name):
                for label in ('under', 'over'):
                    self.assertLessEqual(entry[label]['depth'], entry[label]['bound'])
                self.assertLessEqual(entry['under']['bound'], YAML_C_DEPTH_LIMIT)
                self.assertGreater(entry['over']['bound'], YAML_C_DEPTH_LIMIT)
                self.assertEqual(entry['over']['loader'], 'SafeLoader')
                if HAS_LIBYAML:
                    self.assertEqual(entry['under']['loader'], 'CSafeLoader')


class OneReaderTests(unittest.TestCase):
    def test_no_product_module_calls_safe_load_itself(self):
        found = []
        for path in sorted((ROOT / 'skillsync_workflow').rglob('*.py')):
            if any(path.match(pattern) for pattern in NOT_YET_CONVERTED):
                continue
            for node in ast.walk(ast.parse(path.read_text(encoding='utf-8'))):
                name = node.attr if isinstance(node, ast.Attribute) else node.id if isinstance(node, ast.Name) else None
                imported = [alias.name for alias in node.names] if isinstance(node, ast.ImportFrom) and node.module == 'yaml' else []
                direct = (isinstance(node, ast.Attribute) and node.attr in ('load', 'load_all') and isinstance(node.value, ast.Name)
                          and node.value.id == 'yaml' and path.name != 'common.py')   # `common.load_yaml` itself
                if name in ('safe_load', 'safe_load_all') or imported or direct:
                    found.append(f'{path.relative_to(ROOT).as_posix()}:{node.lineno}')
        self.assertEqual(found, [], 'read YAML with common.load_yaml')


if __name__ == '__main__':
    unittest.main()
