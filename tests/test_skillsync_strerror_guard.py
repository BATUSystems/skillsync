"""CORE-2500 LANG, K11: no new read of `strerror` in the package.

`strerror` is the text of the operating system in its own language, so it must not reach a JSON field or an HTTP answer. `oserrors.describe`
(and its stand-alone fallback `os_error_text` of `prototype_server.py`) builds the text instead. Every other read is listed below with a
reason and the number of reads, so a further read in an allowed function fails too. The guard sees only `.strerror` and `getattr(…, 'strerror')`; `str(error)` is covered by the behaviour tests of `test_skillsync_oserrors`.
"""
import ast
import unittest
from collections import Counter
from pathlib import Path

PACKAGE = Path(__file__).resolve().parents[1] / 'skillsync_workflow'

# the whole path from the root of the repository: by it `merge_modules` selects this guard for a change of the file
# CORE-2900-M2-LAYEREDGE: the command layer of the leak guard (with `_read_text_input`) moved from `security/leakguard.py` to `leakguard_cli.py`
LEAKGUARD = 'skillsync_workflow/leakguard_cli.py'.partition('/')[2]

# (file, enclosing function) -> why this read is allowed
ALLOWED = {
    ('oserrors.py', 'describe'): 'the formatter itself: only a marked own message is returned',
    ('prototype_server.py', 'os_error_text'): 'stand-alone fallback of the formatter: only a marked own message is returned',
    ('prototype_server.py', 'activate_listening'): '`ListenRefused` keeps the original fields; its text is built by `describe`',
    (LEAKGUARD, '_read_text_input'): 'outside the scope of 2.5.0 (spec Q1), listed for the roadmap',
}

# the exact number of reads of every allowed function
READS = {
    ('oserrors.py', 'describe'): 2,
    ('prototype_server.py', 'os_error_text'): 2,
    ('prototype_server.py', 'activate_listening'): 1,
    (LEAKGUARD, '_read_text_input'): 1,
}


def reads(source):
    """`(function, line)` of every `x.strerror` and `getattr(x, 'strerror', …)` of `source`."""
    found = []

    def walk(node, function):
        for child in ast.iter_child_nodes(node):
            inside = child.name if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else function
            if isinstance(child, ast.Attribute) and child.attr == 'strerror':
                found.append((inside, child.lineno))
            elif (isinstance(child, ast.Call) and isinstance(child.func, ast.Name) and child.func.id == 'getattr' and len(child.args) > 1
                  and isinstance(child.args[1], ast.Constant) and child.args[1].value == 'strerror'):
                found.append((inside, child.lineno))
            walk(child, inside)

    walk(ast.parse(source), '<module>')
    return found


def package_reads():
    return [(path.relative_to(PACKAGE).as_posix(), function, line)
            for path in sorted(PACKAGE.rglob('*.py')) for function, line in reads(path.read_text(encoding='utf-8'))]


class StrerrorGuard(unittest.TestCase):
    def test_every_read_is_allowed_with_a_reason(self):
        bad = ['%s:%d (%s)' % (name, line, function) for name, function, line in package_reads() if (name, function) not in ALLOWED]
        self.assertEqual(bad, [], 'use oserrors.describe(error) instead of error.strerror')

    def test_no_stale_exception(self):
        used = {(name, function) for name, function, _line in package_reads()}
        self.assertEqual(sorted(set(ALLOWED) - used), [])

    def test_no_further_read_in_an_allowed_function(self):
        counted = Counter((name, function) for name, function, _line in package_reads())
        self.assertEqual({key: counted[key] for key in ALLOWED}, READS)

    def test_the_guard_can_fail(self):
        sample = "def f(error):\n    return error.strerror\n\n\ndef g(error):\n    return getattr(error, 'strerror', None)\n"
        self.assertEqual(reads(sample), [('f', 2), ('g', 6)])
        self.assertEqual(reads('def f(error):\n    return describe(error)\n'), [])


if __name__ == '__main__':
    unittest.main()
