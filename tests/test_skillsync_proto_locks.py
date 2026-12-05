"""File locks of the kernel (`skillsync_workflow/locks.py`) and their generated copy in the standalone prototype server (CORE-2600-M0B, K5).

`locks.py` is the source; `prototype_server.py` imports it inside the package and carries the same code in a generated block for a copy
without the package (`scripts/sync_proto_locks.py`). Here: the source is stdlib-only Python 3.8, the block equals the source (the check
fails after a change of either side), and the server copied alone runs with `-I`, locks a file and retries a refused operation.
"""
import ast
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
from tests.test_skillsync_prototype_server import forbidden_imports, scan_forbidden  # noqa: E402

LOCKS = ROOT / 'skillsync_workflow' / 'locks.py'
SERVER = ROOT / 'skillsync_workflow' / 'prototype_server.py'
STDLIB = {'errno', 'os', 'stat', 'threading', 'time', 'fcntl', 'msvcrt'}
MOVED = ('PrototypeServerError', 'LockTimeout', 'LockUnavailable', 'FileLock', 'retry_transient', 'LOCK_TIMEOUT')


def load_sync():
    spec = importlib.util.spec_from_file_location('sync_proto_locks', ROOT / 'scripts' / 'sync_proto_locks.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def imported_roots(source):
    roots = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split('.')[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            roots.add('.' * node.level + (node.module or '').split('.')[0])
    return roots


class SourceOfTheLocks(unittest.TestCase):
    def test_locks_is_python_38_and_imports_the_standard_library_only(self):
        source = LOCKS.read_text(encoding='utf-8')
        ast.parse(source, feature_version=(3, 8))
        self.assertEqual(scan_forbidden(source), [])
        self.assertEqual(forbidden_imports(source), [])
        self.assertLessEqual(imported_roots(source), STDLIB)
        if hasattr(sys, 'stdlib_module_names'):   # 3.10+
            self.assertLessEqual(imported_roots(source), set(sys.stdlib_module_names))

    def test_the_import_check_can_fail(self):
        self.assertFalse(imported_roots('import yaml\nfrom . import common\n') <= STDLIB)


class ServerLayout(unittest.TestCase):
    """`if __package__:` takes the six names from `locks` (no `except`: a failed import is an error); `else:` holds the block."""

    def branch(self):
        tree = ast.parse(SERVER.read_text(encoding='utf-8'))
        found = [node for node in tree.body if isinstance(node, ast.If) and isinstance(node.test, ast.Name) and node.test.id == '__package__']
        self.assertEqual(len(found), 1, 'one top-level `if __package__:`')
        return tree, found[0]

    def test_the_package_branch_binds_exactly_the_six_names_from_locks(self):
        _tree, branch = self.branch()
        bound = [target.id for node in branch.body if isinstance(node, ast.Assign) for target in node.targets if isinstance(target, ast.Name)]
        self.assertEqual(sorted(set(bound) - {'_locks'}), sorted(MOVED))
        package = ast.Module(body=branch.body, type_ignores=[])   # the `else:` branch is the generated block (its `FileLock` has a `try`)
        self.assertFalse(any(isinstance(node, ast.Try) for node in ast.walk(package)), 'no fallback on a failed import')
        loads = [node for node in ast.walk(package) if isinstance(node, ast.Call)
                 and isinstance(node.func, ast.Attribute) and node.func.attr == 'import_module']
        self.assertEqual([ast.literal_eval(call.args[0]) for call in loads], ['.locks'])

    def test_the_branch_stands_before_the_first_error_of_the_server(self):
        tree, branch = self.branch()
        classes = {node.name: node.lineno for node in tree.body if isinstance(node, ast.ClassDef)}
        self.assertLess(branch.lineno, classes['OperationError'])
        self.assertNotIn('PrototypeServerError', classes, 'defined only in the branches')
        defined = {node.name for node in branch.orelse if isinstance(node, (ast.ClassDef, ast.FunctionDef))}
        self.assertLessEqual({'PrototypeServerError', 'LockTimeout', 'LockUnavailable', 'FileLock', 'retry_transient'}, defined)


class GeneratedBlock(unittest.TestCase):
    def setUp(self):
        self.sync = load_sync()
        self.temp = Path(tempfile.mkdtemp(prefix='proto-locks-'))
        self.addCleanup(shutil.rmtree, str(self.temp), True)
        self.locks = self.temp / 'locks.py'
        self.server = self.temp / 'prototype_server.py'
        shutil.copy(str(LOCKS), str(self.locks))
        shutil.copy(str(SERVER), str(self.server))
        for name, value in (('SOURCE', self.locks), ('SERVER', self.server)):
            patcher = mock.patch.object(self.sync, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_block_of_the_server_equals_the_source(self):
        with mock.patch.object(self.sync, 'SOURCE', LOCKS), mock.patch.object(self.sync, 'SERVER', SERVER):
            self.assertEqual(self.sync.main(['--check']), 0, 'run scripts/sync_proto_locks.py')
        wanted = self.sync.block(LOCKS.read_text(encoding='utf-8'))
        self.assertIn(wanted, SERVER.read_text(encoding='utf-8'))

    def test_a_change_of_the_source_makes_the_check_fail_and_the_script_repairs_it(self):
        text = self.locks.read_text(encoding='utf-8')
        self.assertIn('LOCK_TIMEOUT = 5.0', text)
        self.locks.write_text(text.replace('LOCK_TIMEOUT = 5.0', 'LOCK_TIMEOUT = 6.0', 1), encoding='utf-8', newline='\n')
        self.assertEqual(self.sync.main(['--check']), 1)
        self.assertEqual(self.sync.main([]), 0)
        self.assertEqual(self.sync.main(['--check']), 0)
        self.assertIn('\n    LOCK_TIMEOUT = 6.0\n', self.server.read_text(encoding='utf-8'))

    def test_a_change_of_the_block_makes_the_check_fail(self):
        text = self.server.read_text(encoding='utf-8')
        self.assertIn('\n    LOCK_TIMEOUT = 5.0\n', text)
        self.server.write_text(text.replace('\n    LOCK_TIMEOUT = 5.0\n', '\n    LOCK_TIMEOUT = 5.5\n', 1), encoding='utf-8', newline='\n')
        self.assertEqual(self.sync.main(['--check']), 1)
        self.assertEqual(self.sync.main([]), 0)
        self.assertEqual(self.server.read_text(encoding='utf-8'), text)

    def test_an_import_the_block_needs_must_exist_in_the_server(self):
        text = self.server.read_text(encoding='utf-8')
        self.assertIn('\nimport stat\n', text)
        self.server.write_text(text.replace('\nimport stat\n', '\n', 1), encoding='utf-8', newline='\n')
        self.assertEqual(self.sync.main(['--check']), 2)
        self.assertEqual(self.sync.main([]), 2)

    def test_missing_or_doubled_markers_are_an_error(self):
        text = self.server.read_text(encoding='utf-8')
        self.server.write_text(text.replace(self.sync.END, '', 1), encoding='utf-8', newline='\n')
        self.assertEqual(self.sync.main(['--check']), 2)
        source = self.locks.read_text(encoding='utf-8')
        self.locks.write_text(source + '\n' + self.sync.SHARED_BEGIN + '\n', encoding='utf-8', newline='\n')
        self.server.write_text(text, encoding='utf-8', newline='\n')
        self.assertEqual(self.sync.main(['--check']), 2)


STANDALONE = r'''
import errno, importlib.util, json, os, sys, threading
spec = importlib.util.spec_from_file_location('prototype_server', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
path = os.path.join(os.path.dirname(sys.argv[1]), 'x.lock')
found = {'package': module.__package__, 'loaded': sorted(name for name in sys.modules if name.split('.')[0] in ('skillsync_workflow', 'locks')),
         'private': all(hasattr(module, name) for name in ('_WINDOWS', 'TRANSIENT_RETRY_SECONDS', '_try_lock_fd', '_process_lock')),
         'base': issubclass(module.OperationError, module.PrototypeServerError)}
with module.FileLock(path, 1, 0o600):
    other = os.open(path, os.O_RDWR)
    try:
        module._try_lock_fd(other)
        found['system_lock'] = 'free'
    except OSError:
        found['system_lock'] = 'held'
    finally:
        os.close(other)
    try:
        with module.FileLock(path, 0.1, 0o600):
            found['second'] = 'entered'
    except module.LockTimeout as error:
        found['second'] = [error.status, error.code]
found['after'] = 'free'
with module.FileLock(path, 1, 0o600):
    pass
module._WINDOWS = True
calls = []
def flaky():
    calls.append(1)
    if len(calls) < 3:
        raise PermissionError(errno.EACCES, 'Access is denied')
    return 'ok'
found['retry'] = [module.retry_transient(flaky), len(calls)]
real, refused = os.open, []
def refuse_twice(name, *args, **kwargs):
    if name == path and len(refused) < 2:
        refused.append(name)
        raise PermissionError(errno.EACCES, 'Access is denied', name)
    return real(name, *args, **kwargs)
os.open = refuse_twice
with module.FileLock(path, 2, 0o600, unlink=True):
    found['lock_after_refusals'] = len(refused)
os.open = real
found['unlinked'] = not os.path.exists(path)
print(json.dumps(found))
'''


class StandaloneCopy(unittest.TestCase):
    def test_the_server_copied_alone_locks_a_file_and_retries_a_refusal(self):
        with tempfile.TemporaryDirectory(prefix='proto-locks-alone-') as directory:
            target = os.path.join(directory, 'prototype_server.py')
            shutil.copy(str(SERVER), target)
            env = dict(os.environ, PYTHONPATH='')
            run = subprocess.run([sys.executable, '-I', '-c', STANDALONE, target], cwd=directory, env=env,
                                 stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr.decode('utf-8', 'replace'))
        found = json.loads(run.stdout)
        self.assertEqual(found, {'package': '', 'loaded': [], 'private': True, 'base': True, 'system_lock': 'held',
                                 'second': [503, 'lock_timeout'], 'after': 'free', 'retry': ['ok', 3],
                                 'lock_after_refusals': 2, 'unlinked': True})


if __name__ == '__main__':
    unittest.main()
