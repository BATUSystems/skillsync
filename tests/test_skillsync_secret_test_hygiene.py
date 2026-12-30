"""MASK-TESTENV: the tests never print the secrets of the environment they run in.

A failed `assertIn(x, common._environment_secrets())` prints the whole list, with every secret of the machine (29.12: a key reached a
transcript that way). The guard reads the test modules and reports, by file and line only:

- in every test module: an assertion (any `self.assert*`, `self.fail`, `self.subTest`, a bare `assert`, `print`) that hands over the whole `os.environ`;
- in a module that reads the environment for the mask (`in_scope`): an assertion that hands over the values read by `_environment_secrets`,
  `masking_secrets`, `_environment_items` or `_windows_environment`, or kept by `_SECRETS_MEMO` / `_ENVIRONMENT_BLOCK` / `_SECRETS_SCOPE` (the list and
  the memory of `secrets_scope`), also through a name bound to them in the same function, a loop over them, a copy, a part, a method, `','.join(...)`
  of them or `Context.run(<reader or memory>)`; a comparison, `len(...)` and the like are fine:
  use `assertTrue(x in found, 'a message without the value')` or compare counts;
- in such a module: `patch.dict(os.environ, ...)` without `clear=True`, or with `clear=True` but values that spread `os.environ`: the test would read the real
  secrets of the machine. Allowed inside a clean environment: within a `with` that cleans it (a `patch.dict` with `clear=True` or a function of the module
  that returns or yields one, such as `secret_env.clean_environ`), in a class whose `setUp` STARTS one (`p.start()`, `self.enterContext(...)`), in a module
  whose `setUpModule` starts one, or on a line marked `# secrets-guard: clean (<why>)`.
An assertion that prints names, counts or the fixtures of the test only may be marked `# secrets-guard: no values (<why>)` on its first line.
"""
import ast
import re
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
READERS = frozenset({'_environment_secrets', 'masking_secrets', '_environment_items', '_windows_environment'})
MEMORIES = frozenset({'_SECRETS_MEMO', '_ENVIRONMENT_BLOCK', '_SECRETS_SCOPE'})
ASSERTING = frozenset({'fail', 'subTest'})   # plus every method whose name starts with `assert`
MARK = re.compile(r'# secrets-guard: clean \([^)\s][^)]*\)')          # a patch of os.environ that runs inside an environment the caller cleaned
NO_VALUES = re.compile(r'# secrets-guard: no values \([^)\s][^)]*\)')  # an assertion whose message holds names or counts only
CLEANERS = frozenset({'clean_environ'})   # the helper of `tests/secret_env.py`
TRANSPARENT = frozenset({'list', 'tuple', 'set', 'frozenset', 'sorted', 'dict', 'str', 'repr', 'reversed', 'iter', 'next', 'format', 'vars'})
GROWING = frozenset({'append', 'extend', 'add', 'update', 'insert', 'appendleft', 'extendleft', 'setdefault'})   # `acc.extend(found)` puts the values in `acc`
VALUE_FREE = frozenset({'len', 'bool', 'any', 'all', 'isinstance', 'sum', 'type', 'id', 'hash', 'callable'})   # a result without the values


def in_scope(path, source):
    """A module that reads the environment for the mask: its name says so, or it calls a reader of the environment secrets."""
    name = path.name
    return ('environ' in source and ('redact' in name or 'secret' in name)) or any(word in source for word in READERS | MEMORIES) \
        or 'secrets_scope' in source


class _EnvironAliases(ast.NodeTransformer):
    """Rewrites `environ` of `from os import environ [as e]` and `o.environ` of `import os as o` to `os.environ`, so the rules see one form."""

    def __init__(self, tree):
        self.names, self.modules = set(), {'os'}
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.module == 'os':
                self.names.update(alias.asname or alias.name for alias in node.names if alias.name == 'environ')
            elif isinstance(node, ast.Import):
                self.modules.update(alias.asname for alias in node.names if alias.name == 'os' and alias.asname)

    def environ(self, node):
        return ast.copy_location(ast.Attribute(value=ast.copy_location(ast.Name(id='os', ctx=ast.Load()), node), attr='environ', ctx=ast.Load()), node)

    def visit_Name(self, node):
        return self.environ(node) if node.id in self.names else node

    def visit_Attribute(self, node):
        if node.attr == 'environ' and isinstance(node.value, ast.Name) and node.value.id in self.modules:
            return self.environ(node)
        return self.generic_visit(node)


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


def _spreads_environ(node, assigned):
    """True when the values of a patch take the whole `os.environ` (`{**os.environ, ...}`, `dict(os.environ)`, `os.environ.copy()`), also through a name or
    an attribute assigned in the same function (`self.env = {**os.environ}`)."""
    if node is None:
        return False
    return any(_is_environ(inner) for value in [node] + assigned.get(ast.unparse(node), []) for inner in ast.walk(value))


def _clean_patch(node, assigned):
    environ, clears = _patch_dict(node)
    values = node.args[1] if environ and len(node.args) > 1 else next((k.value for k in getattr(node, 'keywords', []) if k.arg == 'values'), None)
    return environ and clears and not _spreads_environ(values, assigned)


def _assignments(node):
    """`{source of a target: [values]}` of the assignments in `node` (`=`, `x: T = ...`, `:=`; one level, enough for `self.env = {...}` then
    `patch.dict(os.environ, self.env, ...)`)."""
    found = {}
    for inner in ast.walk(node):
        if isinstance(inner, ast.Assign):
            targets = inner.targets
        elif isinstance(inner, (ast.AnnAssign, ast.NamedExpr)) and inner.value is not None:
            targets = [inner.target]
        else:
            continue
        for target in targets:
            found.setdefault(ast.unparse(target), []).append(inner.value)
    return found


def _attributes(tree):
    """The assignments to `self.<name>` anywhere in the module: a value set in one method (or class) and patched in another."""
    return {key: values for key, values in _assignments(tree).items() if key.startswith('self.')}


def _scope(function, attributes):
    """The assignments a function sees: its own and those to `self.<name>` in the module."""
    merged = {key: list(values) for key, values in attributes.items()}
    for key, values in _assignments(function).items():
        if not key.startswith('self.'):
            merged.setdefault(key, []).extend(values)
    return merged


def _cleaning_functions(tree, attributes):
    """The helpers that hand over a clean environment: a function that returns or yields a clean `patch.dict`, or yields inside a `with` of one (a test
    that only uses one somewhere is no helper: its other patches are not clean)."""
    names = set(CLEANERS)
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            assigned = _scope(node, attributes)
            inner_nodes = list(ast.walk(node))
            handed = any(isinstance(inner, (ast.Return, ast.Yield)) and inner.value is not None and
                         any(_clean_patch(part, assigned) for part in ast.walk(inner.value)) for inner in inner_nodes)
            yields_inside = any(isinstance(inner, (ast.With, ast.AsyncWith)) and any(_clean_patch(item.context_expr, assigned) for item in inner.items)
                                and any(isinstance(part, ast.Yield) for part in ast.walk(inner)) for inner in inner_nodes)
            if handed or yields_inside:
                names.add(node.name)
    return names


def _makes_clean(node, cleaners, assigned):
    """True when the expression is (or holds) a clean patch or a call of a cleaning helper."""
    return any(_clean_patch(inner, assigned) or (isinstance(inner, ast.Call) and _name(inner.func) in cleaners) for inner in ast.walk(node))


def _starts_clean(function, cleaners, attributes):
    """True when `setUp` / `setUpModule` STARTS a clean environment: `<clean>.start()`, `p.start()` of a name bound to one, `self.enterContext(<clean>)`,
    `unittest.enterModuleContext(<clean>)`. Making a patch without starting it is no cleaning."""
    assigned = _scope(function, attributes)
    for inner in ast.walk(function):
        if not isinstance(inner, ast.Call) or not isinstance(inner.func, ast.Attribute):
            continue
        if inner.func.attr == 'start':
            target = inner.func.value
            if any(_makes_clean(source, cleaners, assigned) for source in [target] + assigned.get(ast.unparse(target), [])):
                return True
        if inner.func.attr in ('enterContext', 'enterModuleContext', 'enterClassContext') and inner.args and _makes_clean(inner.args[0], cleaners, assigned):
            return True
    return False


def _reads(node, bound):
    """True when the expression hands over values read from the environment: the result of a reader, a memory of the mask, a name bound to one, a part,
    a copy, a method or a join of them. A comparison, `not`, `len(...)` and the like give no value; the result of a function of a module
    (`redact(text)`, `common._mask_text(text, secrets)`) is a text of its own, not the list."""
    if isinstance(node, (ast.Compare, ast.BoolOp)) or (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not)):
        return False
    if isinstance(node, ast.Attribute) and node.attr in MEMORIES:
        return True
    if isinstance(node, ast.Call):
        name = _name(node.func)
        if name in READERS:
            return True
        if isinstance(node.func, ast.Attribute):
            receiver = node.func.value
            if _reads(receiver, bound):   # found.copy(), found.pop(), found[0].strip()
                return True
            if node.func.attr == 'run' and node.args and (_reads(node.args[0], bound) or _name(node.args[0]) in READERS):
                return True   # context.run(common._SECRETS_SCOPE.get), context.run(common.masking_secrets): what the callable returns
            if isinstance(receiver, ast.Constant):   # ','.join(found), '{}'.format(found)
                return any(_reads(argument, bound) for argument in node.args)
            return False
        if name in VALUE_FREE or name not in TRANSPARENT:
            return False
        return any(_reads(argument, bound) for argument in node.args)
    if isinstance(node, ast.Name):
        return node.id in bound
    if isinstance(node, ast.Lambda):
        return False
    return any(_reads(child, bound) for child in ast.iter_child_nodes(node))


def _whole_environ(node):
    """True when the expression hands over the whole `os.environ` (not one variable of it: `os.environ['X']`, `os.environ.get('X')`)."""
    if isinstance(node, (ast.Compare, ast.BoolOp)) or (isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not)):
        return False
    if _is_environ(node) and isinstance(node, ast.Attribute):
        return True
    if isinstance(node, ast.Subscript) and _is_environ(node.value):
        return False
    if isinstance(node, ast.Call):
        if isinstance(node.func, ast.Attribute) and _is_environ(node.func.value):
            return node.func.attr in ('copy', 'items', 'values', '__repr__', '__str__')
        if _name(node.func) in VALUE_FREE:
            return False
    return any(_whole_environ(child) for child in ast.iter_child_nodes(node))


def _asserting_name(name):
    return name is not None and (name.startswith('assert') or name in ASSERTING)


def _asserting(node, aliases=frozenset()):
    """A call that prints its arguments when it fails: `self.assert*`, `fail`, `subTest`, `print`, or a name bound to one (`eq = self.assertEqual`)."""
    if not isinstance(node, ast.Call):
        return False
    if isinstance(node.func, ast.Attribute):
        return _asserting_name(node.func.attr)
    return isinstance(node.func, ast.Name) and (node.func.id == 'print' or node.func.id in aliases)


class _Visitor(ast.NodeVisitor):
    def __init__(self, lines, cleaners, scoped, attributes):
        self.lines, self.cleaners, self.scoped, self.attributes, self.found = lines, cleaners, scoped, attributes, []
        self.clean_depth, self.bound, self.assigned, self.aliases = 0, [set()], [dict(attributes)], [set()]

    def line(self, node):
        return self.lines[node.lineno - 1] if node.lineno <= len(self.lines) else ''

    def visit_ClassDef(self, node):
        setup = [item for item in node.body if isinstance(item, ast.FunctionDef) and item.name in ('setUp', 'setUpClass')]
        clean = any(_starts_clean(item, self.cleaners, self.attributes) for item in setup)
        self.clean_depth += clean
        self.generic_visit(node)
        self.clean_depth -= clean

    def visit_FunctionDef(self, node):
        self.bound.append(set())
        self.aliases.append(set())
        self.assigned.append(_scope(node, self.attributes))
        self.generic_visit(node)
        self.assigned.pop()
        self.aliases.pop()
        self.bound.pop()

    visit_AsyncFunctionDef = visit_FunctionDef

    def bind(self, target):
        for inner in ast.walk(target):
            if isinstance(inner, ast.Name):
                self.bound[-1].add(inner.id)

    def visit_Assign(self, node):
        if self.scoped and _reads(node.value, self.bound[-1]):
            for target in node.targets:
                self.bind(target)
        value = node.value
        if (isinstance(value, ast.Attribute) and _asserting_name(value.attr)) or (isinstance(value, ast.Name) and value.id in self.aliases[-1] | {'print'}):
            self.aliases[-1].update(target.id for target in node.targets if isinstance(target, ast.Name))   # eq = self.assertEqual
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if self.scoped and node.value is not None and _reads(node.value, self.bound[-1]):
            self.bind(node.target)
        self.generic_visit(node)

    def visit_NamedExpr(self, node):
        if self.scoped and _reads(node.value, self.bound[-1]):
            self.bind(node.target)
        self.generic_visit(node)

    def visit_For(self, node):
        if self.scoped and _reads(node.iter, self.bound[-1]):
            self.bind(node.target)
        self.generic_visit(node)

    def visit_comprehension(self, node):
        if self.scoped and _reads(node.iter, self.bound[-1]):
            self.bind(node.target)
        self.generic_visit(node)

    def visit_With(self, node):
        # the items run in order: an item after a cleaning one is inside the clean environment
        clean = False
        for item in node.items:
            self.clean_depth += clean
            self.visit(item.context_expr)
            self.clean_depth -= clean
            clean = clean or _makes_clean(item.context_expr, self.cleaners, self.assigned[-1])
        self.clean_depth += clean
        for statement in node.body:
            self.visit(statement)
        self.clean_depth -= clean

    visit_AsyncWith = visit_With

    def check_values(self, node, arguments, label):
        if NO_VALUES.search(self.line(node)):
            return
        if any(_whole_environ(argument) for argument in arguments):
            self.found.append((node.lineno, f'{label} on the whole os.environ (prints the environment when it fails)'))
        elif self.scoped and any(_reads(argument, self.bound[-1]) for argument in arguments):
            self.found.append((node.lineno, f'{label} on the secrets of the environment (prints them when it fails)'))

    def visit_Assert(self, node):
        self.check_values(node, [node.test] + ([node.msg] if node.msg is not None else []), 'assert')
        self.generic_visit(node)

    def visit_Call(self, node):
        if self.scoped:
            environ, clears = _patch_dict(node)
            if environ and not MARK.search(self.line(node)):
                if not clears and not self.clean_depth:
                    self.found.append((node.lineno, 'patch.dict(os.environ) without clear=True'))
                elif clears and not _clean_patch(node, self.assigned[-1]):
                    self.found.append((node.lineno, 'patch.dict(os.environ, clear=True) with the values of os.environ'))
        if self.scoped and isinstance(node.func, ast.Attribute) and node.func.attr in GROWING and isinstance(node.func.value, ast.Name) \
                and any(_reads(argument, self.bound[-1]) for argument in node.args):
            self.bound[-1].add(node.func.value.id)   # acc.extend(common._environment_secrets())
        if _asserting(node, self.aliases[-1]):
            self.check_values(node, list(node.args) + [keyword.value for keyword in node.keywords], _name(node.func))
        self.generic_visit(node)


def violations(source, path=Path('module.py')):
    """`[(line, rule)]` of `source`: the whole `os.environ` in an assertion anywhere; the other rules in a module in scope."""
    tree = ast.parse(source)
    tree = _EnvironAliases(tree).visit(tree)
    scoped = in_scope(path, source)
    attributes = _attributes(tree)
    cleaners = _cleaning_functions(tree, attributes)
    visitor = _Visitor(source.splitlines(), cleaners, scoped, attributes)
    module_setup = next((node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'setUpModule'), None)
    visitor.clean_depth = int(module_setup is not None and _starts_clean(module_setup, cleaners, attributes))   # the whole module runs in a clean environment
    visitor.visit(tree)
    return sorted(visitor.found)


class TheTestsOfTheRepository(unittest.TestCase):
    def test_no_test_prints_the_secrets_of_the_environment(self):
        found, scoped = [], 0
        for path in sorted(TESTS.glob('test_*.py')):
            if path.name == Path(__file__).name:
                continue
            source = path.read_text(encoding='utf-8')
            scoped += in_scope(path, source)
            for line, rule in violations(source, path):
                found.append(f'{path.name}:{line}: {rule}')
        self.assertGreater(scoped, 10, 'the guard read the modules of the mask')
        self.assertEqual(found, [], 'clean the environment (tests/secret_env.py) and assert without the value')


ENVIRON_SOURCE = 'import os\nimport unittest\nfrom unittest import mock\nfrom skillsync_workflow import common\n'


class TheGuardSeesTheMutants(unittest.TestCase):
    def check(self, body, name='test_x_redact.py'):
        return [rule for _, rule in violations(ENVIRON_SOURCE + body, Path(name))]

    def assert_found(self, bodies, count=1):
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(len(self.check(body)), count)

    def assert_clean(self, bodies):
        for body in bodies:
            with self.subTest(body=body):
                self.assertEqual(self.check(body), [])

    def test_an_assertion_on_the_list_of_secrets(self):
        self.assert_found(["def t(self):\n    self.assertIn('x', common._environment_secrets())\n",
                           "def t(self):\n    self.assertNotIn('x', common.masking_secrets())\n",
                           "def t(self):\n    found = common._environment_secrets()\n    self.assertNotIn('x', found)\n",
                           "def t(self):\n    self.assertEqual(common._environment_items(), [])\n",
                           "def t(self):\n    self.assertEqual(common._windows_environment(), [])\n",
                           "def t(self):\n    self.assertCountEqual(list(common._environment_items()), [])\n",
                           "def t(self):\n    self.assertEqual(common._SECRETS_MEMO, [])\n",
                           "def t(self):\n    self.assertIsInstance(common._ENVIRONMENT_BLOCK[0], tuple)\n",
                           "def t(self):\n    self.assertIsNone(common._SECRETS_SCOPE.get())\n",
                           "def t(self):\n    scope = common._SECRETS_SCOPE.get()\n    self.assertEqual(scope[1:], [None, None])\n",
                           "def t(self):\n    scope = context.run(common._SECRETS_SCOPE.get)\n    self.assertIsNone(scope[1])\n",
                           "def t(self):\n    self.assertEqual(context.run(common.masking_secrets), ())\n",
                           "def t(self):\n    found = context.run(common._environment_secrets)\n    self.assertEqual(found, [])\n"])

    def test_an_assertion_that_prints_the_list_in_another_way(self):
        self.assert_found(["def t(self):\n    self.assertFalse(common._environment_secrets())\n",
                           "def t(self):\n    found = common._environment_secrets()\n    self.assertTrue(found)\n",
                           "def t(self):\n    found = common._environment_secrets()\n    self.assertTrue('x' in found, f'not in {found}')\n",
                           "def t(self):\n    self.assertEqual(sorted(common._environment_secrets()), [])\n",
                           "def t(self):\n    found = common._environment_secrets()\n    first = found[0]\n    self.assertEqual(first, 'x')\n",
                           "def t(self):\n    for secret in common._environment_secrets():\n        self.assertNotIn(secret, 'out')\n",
                           "def t(self):\n    found = common._environment_secrets()\n    self.assertEqual(','.join(found), '')\n",
                           "def t(self):\n    found = common._environment_secrets()\n    self.assertEqual(found.copy(), [])\n",
                           "def t(self):\n    found = common._environment_secrets()\n    self.fail(f'{found}')\n",
                           "def t(self):\n    found = common._environment_secrets()\n    with self.subTest(found=found):\n        pass\n",
                           "def t(self):\n    found = common._environment_secrets()\n    print(found)\n",
                           "def t(self):\n    found = common._environment_secrets()\n    assert 'x' in found, found\n",
                           "def t(self):\n    self.assertRegex(' '.join(common._environment_secrets()), 'x')\n",
                           "def t(self):\n    eq = self.assertEqual\n    eq(common._environment_secrets(), [])\n",
                           "def t(self):\n    found: list = common._environment_secrets()\n    self.assertEqual(found, [])\n",
                           "def t(self):\n    if (found := common._environment_secrets()):\n        self.assertEqual(found, [])\n",
                           "def t(self):\n    acc = []\n    acc.extend(common._environment_secrets())\n    self.assertEqual(acc, [])\n"])

    def test_an_assertion_without_the_value_passes(self):
        self.assert_clean(["def t(self):\n    self.assertEqual(len(common._environment_secrets()), 1)\n",
                           "def t(self):\n    found = common._environment_secrets()\n    self.assertEqual(common._mask_text('t', found), 't')\n",
                           "def t(self):\n    names = common._environment_items()\n    self.assertEqual(names, [])   # secrets-guard: no values (names)\n",
                           "def t(self):\n    self.assertTrue('x' in common._environment_secrets(), 'the secret is listed')\n",
                           "def t(self):\n    self.assertTrue(len(common._environment_secrets()) == 1)\n",
                           "def t(self):\n    self.assertTrue(common._SECRETS_SCOPE.get() is None, 'no scope is open')\n",
                           "def t(self):\n    scope = common._SECRETS_SCOPE.get()\n    self.assertTrue(scope[1] is None and scope[2] is None, 'dropped')\n",
                           "def t(self):\n    self.assertEqual(context.run(reads_of, common.masking_secrets)[0], 1)\n",
                           "def t(self):\n    self.assertEqual(os.environ['A'], 'v')\n",
                           "def t(self):\n    self.assertFalse('A' in os.environ, 'A is not set')\n"])

    def test_a_marker_needs_a_reason(self):
        self.assert_found(["def t(self):\n    names = common._environment_items()\n    self.assertEqual(names, [])   # secrets-guard: no values\n",
                           "def t(self):\n    names = common._environment_items()\n    self.assertEqual(names, [])   # secrets-guard: no values ()\n",
                           "def t(self):\n    return mock.patch.dict(os.environ, {'B': 'v'})   # secrets-guard: clean ( )\n"])

    def test_the_whole_environment_in_an_assertion_anywhere(self):
        for body in ("def t(self):\n    self.assertNotIn('A9_UNSET', os.environ)\n",
                     "def t(self):\n    self.assertEqual(dict(os.environ), {})\n",
                     "def t(self):\n    self.assertEqual(os.environ.copy(), {})\n",
                     "from os import environ\ndef t(self):\n    self.assertNotIn('A9_UNSET', environ)\n",
                     "import os as o\ndef t(self):\n    self.assertEqual(dict(o.environ), {})\n"):
            with self.subTest(body=body):
                self.assertEqual(len(self.check(body, name='test_x_other.py')), 1)   # also out of the scope of the mask

    def test_a_patch_without_clear(self):
        self.assert_found(["def t(self):\n    with mock.patch.dict(os.environ, {'A_TOKEN': 'v'}):\n        pass\n",
                           "def t(self):\n    p = mock.patch.dict('os.environ', {'A': 'v'})\n",
                           "def t(self):\n    with mock.patch.dict(os.environ, {**os.environ, 'A': 'v'}, clear=True):\n        pass\n",
                           "class T:\n    def setUp(self):\n        self.env = {**os.environ, 'A': 'v'}\n"
                           "        p = mock.patch.dict(os.environ, self.env, clear=True)\n        p.start()\n",
                           "class S:\n    def setUp(self):\n        self.env = {**os.environ, 'A': 'v'}\n"
                           "class T(S):\n    def setUp(self):\n        super().setUp()\n        p = mock.patch.dict(os.environ, self.env, clear=True)\n        p.start()\n",
                           "from os import environ\ndef t(self):\n    with mock.patch.dict(environ, {'A_TOKEN': 'v'}):\n        pass\n"])

    def test_a_cleaning_that_does_not_run_is_not_clean(self):
        self.assert_found(["class T:\n    def setUp(self):\n        p = mock.patch.dict(os.environ, {}, clear=True)\n"
                           "    def t(self):\n        with mock.patch.dict(os.environ, {'B': 'v'}):\n            pass\n",
                           "def setUpModule():\n    patcher = clean_environ()\n"
                           "def t(self):\n    with mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n",
                           "def setUpModule():\n    pass\n"
                           "def t(self):\n    with mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n",
                           "def helper():\n    with mock.patch.dict(os.environ, {}, clear=True):\n        pass\n"
                           "def t(self):\n    with helper(), mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n"])

    def test_a_patch_in_a_clean_environment_passes(self):
        self.assert_clean(["def t(self):\n    with mock.patch.dict(os.environ, {'A': 'v'}, clear=True):\n        pass\n",
                           "def t(self):\n    with mock.patch.dict(os.environ, {}, clear=True), mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n",
                           "def t(self):\n    with mock.patch.dict(os.environ, {}, clear=True):\n        with mock.patch.dict(os.environ, {'B': 'v'}):\n            pass\n",
                           "def t(self):\n    with clean_environ():\n        with mock.patch.dict(os.environ, {'B': 'v'}):\n            pass\n",
                           "def env():\n    return mock.patch.dict(os.environ, {}, clear=True)\n"
                           "def t(self):\n    with env(), mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n",
                           "def env():\n    with mock.patch.dict(os.environ, {}, clear=True) as patched:\n        yield patched\n"
                           "def t(self):\n    with env(), mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n",
                           "class T:\n    def setUp(self):\n        p = mock.patch.dict(os.environ, {}, clear=True)\n        p.start()\n"
                           "    def t(self):\n        with mock.patch.dict(os.environ, {'B': 'v'}):\n            pass\n",
                           "class T:\n    def setUp(self):\n        self.enterContext(clean_environ())\n"
                           "    def t(self):\n        with mock.patch.dict(os.environ, {'B': 'v'}):\n            pass\n",
                           "def t(self):\n    return mock.patch.dict(os.environ, {'B': 'v'})   # secrets-guard: clean (the caller cleans)\n",
                           "def setUpModule():\n    patcher = clean_environ()\n    patcher.start()\n    unittest.addModuleCleanup(patcher.stop)\n"
                           "def t(self):\n    with mock.patch.dict(os.environ, {'B': 'v'}):\n        pass\n"])

    def test_a_patch_before_the_clean_one_is_not_clean(self):
        self.assert_found(["def t(self):\n    with mock.patch.dict(os.environ, {'B': 'v'}), mock.patch.dict(os.environ, {}, clear=True):\n        pass\n"])

    def test_a_module_out_of_scope_is_read_for_the_whole_environment_only(self):
        self.assertEqual(violations("import os\nfrom unittest import mock\nmock.patch.dict(os.environ, {'A': 'v'})\n", Path('test_x_other.py')), [])


class TheCleanEnvironment(unittest.TestCase):
    """`tests/secret_env.py` keeps what a process needs and drops what may hold a secret."""

    def test_the_kept_variables(self):
        import sys
        sys.path.insert(0, str(TESTS))
        from secret_env import kept_items
        environ = {'PATH': '/bin', 'HOME': '/h', 'SKILLSYNC_PATH': '/a', 'SKILLSYNC_PATCH_MODE': '1', 'SKILLSYNC_INSTALL_SPEC': 'git+https://h/r',
                   'SKILLSYNC_ADO_PAT': 'x', 'SKILLSYNC_DB_PWD': 'x', 'SKILLSYNC_TOKEN_X': 'x', 'SKILLSYNC_PROXY': 'http://u:p@h:3128',
                   'SKILLSYNC_MIRROR': 'https://u:a/b@h/r', 'SKILLSYNC_FEED': 'https://h/r?x=1&access_token=v',
                   'GH_TOKEN': 'x', 'AWS_SECRET_ACCESS_KEY': 'x'}
        self.assertEqual(sorted(kept_items(environ)), ['HOME', 'PATH', 'SKILLSYNC_INSTALL_SPEC', 'SKILLSYNC_PATCH_MODE', 'SKILLSYNC_PATH'])


if __name__ == '__main__':
    unittest.main()
