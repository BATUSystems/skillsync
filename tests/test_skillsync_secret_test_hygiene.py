"""MASK-TESTENV: the tests of the mask never print the secrets of the environment they run in.

A failed `assertIn(x, common._environment_secrets())` prints the whole list, with every secret of the machine (29.12: a key reached a
transcript that way). The guard reads the test modules that read the environment for the mask and reports, by file and line only:

- an assertion of `unittest` whose argument (also `msg`) is the result of `_environment_secrets`, `_environment_items` or `_windows_environment` (also through a
  name bound to such a call in the same function): use `assertTrue(x in found, 'a message without the value')` or compare counts;
- `patch.dict(os.environ, ...)` without `clear=True`: the test would read the real secrets of the machine. Allowed inside a clean environment: within
  a `with` that cleans it (a `patch.dict` with `clear=True` or a call of a function of the module that makes one, such as `secret_env.clean_environ`),
  in a class whose `setUp` cleans it, in a module whose `setUpModule` cleans it, or on a line marked `# secrets-guard: clean` (the caller cleans it).
"""
import ast
import os
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
READERS = frozenset({'_environment_secrets', '_environment_items', '_windows_environment'})
ASSERTS = frozenset({'assertTrue', 'assertFalse', 'assertIsNone', 'assertIsNotNone', 'assertGreater', 'assertLess', 'assertIn', 'assertNotIn', 'assertEqual', 'assertNotEqual', 'assertCountEqual', 'assertListEqual', 'assertSetEqual',
                     'assertTupleEqual', 'assertSequenceEqual', 'assertDictEqual', 'assertIs', 'assertIsNot'})
MARK = '# secrets-guard: clean'          # a patch of os.environ that runs inside an environment the caller cleaned
NO_VALUES = '# secrets-guard: no values'   # an assertion whose message holds names or counts only (say why on the line)
CLEANERS = frozenset({'clean_environ'})   # the helper of `tests/secret_env.py`


def in_scope(path, source):
    """A module that reads the environment for the mask: its name says so, or it calls a reader of the environment secrets."""
    name = path.name
    return ('os.environ' in source and ('redact' in name or 'secret' in name)) or any(reader in source for reader in READERS) or 'secrets_scope' in source


def _name(node):
    if isinstance(node, ast.Attribute):
        return node.attr
    if isinstance(node, ast.Name):
        return node.id
    return None


def _is_environ(node):
    return (isinstance(node, ast.Attribute) and node.attr == 'environ' and _name(node.value) == 'os') or \
        (isinstance(node, ast.Constant) and node.value == 'os.environ')


def _patch_dict(node):
    """`patch.dict(os.environ, ...)` / `mock.patch.dict('os.environ', ...)`: `(True, clears)`; anything else `(False, False)`."""
    if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'dict' and _name(node.func.value) == 'patch'):
        return False, False
    if not node.args or not _is_environ(node.args[0]):
        return False, False
    clears = any(keyword.arg == 'clear' and isinstance(keyword.value, ast.Constant) and keyword.value.value is True for keyword in node.keywords)
    return True, clears


def _cleaning_functions(tree):
    """The helpers that hand over a clean environment: a function that returns or yields a `patch.dict` with `clear=True` (a test that only uses one
    somewhere is no helper: its other patches are not clean)."""
    names = set(CLEANERS)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            inner_nodes = list(ast.walk(node))
            handed = any(isinstance(inner, (ast.Return, ast.Yield)) and inner.value is not None and
                         any(_patch_dict(part) == (True, True) for part in ast.walk(inner.value)) for inner in inner_nodes)
            # a context manager: `with patch.dict(os.environ, ..., clear=True): yield`
            yields_inside = any(isinstance(inner, (ast.With, ast.AsyncWith)) and any(_patch_dict(item.context_expr) == (True, True) for item in inner.items)
                                and any(isinstance(part, ast.Yield) for part in ast.walk(inner)) for inner in inner_nodes)
            if handed or yields_inside:
                names.add(node.name)
    return names


def _cleans(node, cleaners):
    """True when the expression makes a clean environment: a `patch.dict` with `clear=True` or a call of a cleaning function (also `x.start()`)."""
    for inner in ast.walk(node):
        if _patch_dict(inner) == (True, True):
            return True
        if isinstance(inner, ast.Call) and _name(inner.func) in cleaners:
            return True
    return False


TRANSPARENT = frozenset({'list', 'tuple', 'set', 'frozenset', 'sorted', 'dict', 'str', 'repr', 'reversed', 'iter', 'next'})   # keep the values
VALUE_FREE = frozenset({'len', 'bool', 'any', 'all', 'isinstance', 'sum', 'type', 'id', 'hash'})   # a result without the values


def _reads_secrets(node, bound):
    """True when the expression hands over the values read from the environment (the list of a reader, a name bound to it, a part or a copy of it).
    A comparison, `not`, `len(...)` and the like give no value; the result of any other function (`redact(text)`, `_mask_text(text, secrets)`) is
    a text of its own, not the list."""
    if isinstance(node, (ast.Compare, ast.BoolOp)) or (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not)):
        return False
    if isinstance(node, ast.Call):
        name = _name(node.func)
        if name in READERS:
            return True
        if name in VALUE_FREE or name not in TRANSPARENT:
            return False
        return any(_reads_secrets(argument, bound) for argument in node.args)
    if isinstance(node, ast.Name):
        return node.id in bound
    if isinstance(node, ast.Lambda):
        return False
    return any(_reads_secrets(child, bound) for child in ast.iter_child_nodes(node))


class _Visitor(ast.NodeVisitor):
    def __init__(self, lines, cleaners):
        self.lines, self.cleaners, self.found = lines, cleaners, []
        self.clean_depth, self.bound = 0, [set()]

    def visit_ClassDef(self, node):
        setup = next((item for item in node.body if isinstance(item, ast.FunctionDef) and item.name in ('setUp', 'setUpClass')), None)
        clean = setup is not None and _cleans(setup, self.cleaners)
        self.clean_depth += clean
        self.generic_visit(node)
        self.clean_depth -= clean

    def visit_FunctionDef(self, node):
        self.bound.append(set())
        self.generic_visit(node)
        self.bound.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def visit_Assign(self, node):
        if _reads_secrets(node.value, self.bound[-1]):
            for target in node.targets:
                for inner in ast.walk(target):
                    if isinstance(inner, ast.Name):
                        self.bound[-1].add(inner.id)
        self.generic_visit(node)

    def visit_With(self, node):
        # the items run in order: an item after a cleaning one is inside the clean environment
        clean = False
        for item in node.items:
            if not clean:
                self.visit(item.context_expr)
            else:
                self.clean_depth += 1
                self.visit(item.context_expr)
                self.clean_depth -= 1
            clean = clean or _cleans(item.context_expr, self.cleaners)
        self.clean_depth += clean
        for statement in node.body:
            self.visit(statement)
        self.clean_depth -= clean

    visit_AsyncWith = visit_With

    def visit_Call(self, node):
        line = self.lines[node.lineno - 1] if node.lineno <= len(self.lines) else ''
        environ, clears = _patch_dict(node)
        if environ and not clears and not self.clean_depth and MARK not in line:
            self.found.append((node.lineno, 'patch.dict(os.environ) without clear=True'))
        arguments = list(node.args) + [keyword.value for keyword in node.keywords]
        if _name(node.func) in ASSERTS and NO_VALUES not in line and any(_reads_secrets(argument, self.bound[-1]) for argument in arguments):
            self.found.append((node.lineno, f'{_name(node.func)} on the secrets of the environment (prints them when it fails)'))
        self.generic_visit(node)


def violations(source, path=Path('module.py')):
    """`[(line, rule)]` of `source`; empty for a module out of scope."""
    if not in_scope(path, source):
        return []
    tree = ast.parse(source)
    cleaners = _cleaning_functions(tree)
    visitor = _Visitor(source.splitlines(), cleaners)
    module_setup = next((node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'setUpModule'), None)
    visitor.clean_depth = int(module_setup is not None and _cleans(module_setup, cleaners))   # the whole module runs in a clean environment
    visitor.visit(tree)
    return sorted(visitor.found)


class TheTestsOfTheMask(unittest.TestCase):
    def test_no_test_prints_the_secrets_of_the_environment(self):
        found = []
        for path in sorted(TESTS.glob('test_*.py')):
            if path.name == Path(__file__).name:
                continue
            for line, rule in violations(path.read_text(encoding='utf-8'), path):
                found.append(f'{path.name}:{line}: {rule}')
        self.assertEqual(found, [], 'clean the environment (tests/secret_env.py) and assert without the value')


ENVIRON_SOURCE = 'import os\nfrom unittest import mock\nfrom skillsync_workflow import common\n'


class TheGuardSeesTheMutants(unittest.TestCase):
    def check(self, body):
        return [rule for _, rule in violations(ENVIRON_SOURCE + body, Path('test_x_redact.py'))]

    def test_an_assertion_on_the_list_of_secrets(self):
        for body in ("def t(self):\n    self.assertIn('x', common._environment_secrets())\n",
                     "def t(self):\n    self.assertNotIn('x', common._environment_secrets())\n",
                     "def t(self):\n    found = common._environment_secrets()\n    self.assertNotIn('x', found)\n",
                     "def t(self):\n    self.assertEqual(common._environment_items(), [])\n",
                     "def t(self):\n    self.assertCountEqual(list(common._environment_items()), [])\n"):
            with self.subTest(body=body):
                self.assertEqual(len(self.check(body)), 1)

    def test_an_assertion_that_prints_the_list_in_another_way(self):
        for body in ("def t(self):\n    self.assertFalse(common._environment_secrets())\n",
                     "def t(self):\n    found = common._environment_secrets()\n    self.assertTrue(found)\n",
                     "def t(self):\n    found = common._environment_secrets()\n    self.assertTrue('x' in found, f'not in {found}')\n",
                     "def t(self):\n    self.assertEqual(sorted(common._environment_secrets()), [])\n",
                     "def t(self):\n    found = common._environment_secrets()\n    first = found[0]\n    self.assertEqual(first, 'x')\n"):
            with self.subTest(body=body):
                self.assertEqual(len(self.check(body)), 1)

    def test_an_assertion_without_the_value_passes(self):
        for body in ("def t(self):\n    self.assertEqual(len(common._environment_secrets()), 1)\n",
                     "def t(self):\n    found = common._environment_secrets()\n    self.assertEqual(common._mask_text('t', found), 't')\n",
                     "def t(self):\n    names = common._environment_items()\n    self.assertEqual(names, [])   # secrets-guard: no values (names)\n","def t(self):\n    self.assertTrue('x' in common._environment_secrets(), 'the secret is listed')\n",
                     "def t(self):\n    self.assertTrue(len(common._environment_secrets()) == 1)\n"):
            with self.subTest(body=body):
                self.assertEqual(self.check(body), [])

    def test_a_patch_without_clear(self):
        self.assertEqual(len(self.check("def t(self):\n    with mock.patch.dict(os.environ, {'A_TOKEN': 'v'}):\n        pass\n")), 1)
        self.assertEqual(len(self.check("def t(self):\n    p = mock.patch.dict('os.environ', {'A': 'v'})\n")), 1)

    def test_a_patch_in_a_clean_environment_passes(self):
        for body in ("def t(self):\n    with mock.patch.dict(os.environ, {'A': 'v'}, clear=True):\n        pass\n",
                     "def t(self):\n    with mock.patch.dict(os.environ, {}, clear=True), mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n",
                     "def t(self):\n    with mock.patch.dict(os.environ, {}, clear=True):\n        with mock.patch.dict(os.environ, {'B': 'v'}):\n            pass\n",
                     "def t(self):\n    with clean_environ():\n        with mock.patch.dict(os.environ, {'B': 'v'}):\n            pass\n",
                     "def env():\n    return mock.patch.dict(os.environ, {}, clear=True)\n"
                     "def t(self):\n    with env(), mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n",
                     "def env():\n    with mock.patch.dict(os.environ, {}, clear=True) as patched:\n        yield patched\n"
                     "def t(self):\n    with env(), mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n",
                     "class T:\n    def setUp(self):\n        p = mock.patch.dict(os.environ, {}, clear=True)\n        p.start()\n"
                     "    def t(self):\n        with mock.patch.dict(os.environ, {'B': 'v'}):\n            pass\n",
                     "def t(self):\n    return mock.patch.dict(os.environ, {'B': 'v'})   # secrets-guard: clean\n",
                     "def setUpModule():\n    clean_environ().start()\n"
                     "def t(self):\n    with mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n"):
            with self.subTest(body=body):
                self.assertEqual(self.check(body), [])

    def test_a_patch_before_the_clean_one_is_not_clean(self):
        self.assertEqual(len(self.check(
            "def t(self):\n    with mock.patch.dict(os.environ, {'B': 'v'}), mock.patch.dict(os.environ, {}, clear=True):\n        pass\n")), 1)

    def test_a_module_setup_that_does_not_clean_is_not_clean(self):
        self.assertEqual(len(self.check("def setUpModule():\n    pass\n"
                                        "def t(self):\n    with mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n")), 1)

    def test_a_module_out_of_scope_is_not_read(self):
        self.assertEqual(violations("import os\nfrom unittest import mock\nmock.patch.dict(os.environ, {'A': 'v'})\n", Path('test_x_other.py')), [])


if __name__ == '__main__':
    unittest.main()
