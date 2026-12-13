"""REPLACE-RETRY-2: every `os.replace`/`os.rename` of `skillsync_workflow` goes through `retry_transient` or has a reason here.

python3 -m unittest discover -s tests -p test_skillsync_replace_guard.py

On Windows a replace or rename of a file another thread has open (the status page, the prototype server) is refused with `PermissionError`
for an instant; `locks.retry_transient(lambda: os.replace(...))` retries it briefly (lesson
`docs/lessons/windows-odczyt-pliku-podmienianego-atomowo.md`). A new bare call fails this test until it is wrapped or listed in `BARE` with
the number of its bare calls and the reason why no running server reads the file (a key is `(file, innermost enclosing function)`); a key
whose number of bare calls differs fails too (a second bare call in a listed function, or a call wrapped since), so the list stays true. `ELSEWHERE`: the writers FLAKE-UPS wraps on its own branch; they may be bare or wrapped until both branches
are merged, then the set is removed."""
import ast
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / 'skillsync_workflow'

BARE = {
    ('cli.py', '_write_registry'): (1, 'composed skill registry of `link`; no server reads it'),
    ('completion_install.py', 'write_file'): (1, 'shell completion files outside the project; no server reads them'),
    ('completion_install.py', '_make_backup'): (1, 'backup of a shell completion file; no server reads it'),
    ('maintenance.py', '_replace'): (1, 'workflow files of `upgrade`; no server reads them, an interrupted upgrade is rolled back from its backup'),
    ('prototype.py', 'init_prototype'): (1, 'renames a new staging directory to a name that does not exist yet'),
    ('prototype_server.py', 'freeze_iteration'): (1, 'renames a new staging directory to a new iteration directory'),
    ('prototype_server.py', 'link_issue'): (1, 'a new token record under a unique name nobody reads yet'),
    ('prototype_server.py', '_link_audit_rotate'): (1, 'audit rotation under its lock; a refused rotation is deferred by design (docstring)'),
    ('prototype_server.py', '_link_audit_shift'): (2, 'older audit files moved up under the audit lock; nobody else opens them'),
    ('repomap.py', '_cmd'): (1, '`.skillsync/map.md` is read by agents, not by a server'),
    ('retro.py', '_write_atomic'): (1, 'retro decisions (`docs/retro/decisions.yaml`, `retro-decisions.json`); the servers do not read them'),
    ('security/leakguard.py', '_write_atomic'): (1, 'state of the leak guard; no server reads it'),
    ('spec_snapshot.py', '_atomic_write'): (1, 'spec snapshots; no server reads them'),
    ('storage.py', 'write_json'): (1, 'claims, environments, e2e and upgrade state; the one file a server reads (milestone cache) is wrapped by its caller'),
}
ELSEWHERE = {   # remove once fix/core-flake-ups and this branch are both merged (then the three calls are wrapped)
    ('status.py', '_set_doc_status'),
    ('plan_closure.py', '_stamp_file'),
    ('runs.py', '_write'),
}


def bare_calls(source):
    """`[(enclosing function, line)]` of the `os.replace`/`os.rename` calls (also `from os import replace [as x]`) that are not
    `retry_transient(lambda: <call>)`."""
    tree = ast.parse(source)
    parents = {child: node for node in ast.walk(tree) for child in ast.iter_child_nodes(node)}
    aliases = {alias.asname or alias.name for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module == 'os'
               for alias in node.names if alias.name in ('replace', 'rename')}
    found = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        if not ((isinstance(func, ast.Attribute) and func.attr in ('replace', 'rename') and isinstance(func.value, ast.Name)
                 and func.value.id == 'os') or (isinstance(func, ast.Name) and func.id in aliases)):
            continue
        holder = parents.get(node)
        if isinstance(holder, ast.Lambda) and isinstance(parents.get(holder), ast.Call):
            outer = parents[holder].func
            if (outer.attr if isinstance(outer, ast.Attribute) else getattr(outer, 'id', '')) == 'retry_transient':
                continue
        names, current = [], node
        while current in parents:
            current = parents[current]
            if isinstance(current, (ast.FunctionDef, ast.AsyncFunctionDef)):
                names.append(current.name)
        found.append((names[0] if names else '<module>', node.lineno))
    return found


def package_bare_calls():
    calls = {}
    for path in sorted(PACKAGE.rglob('*.py')):
        rel = path.relative_to(PACKAGE).as_posix()
        for function, line in bare_calls(path.read_text(encoding='utf-8')):
            calls.setdefault((rel, function), []).append(line)
    return calls


class DetectorTests(unittest.TestCase):
    def test_a_bare_call_is_found_and_a_wrapped_one_is_not(self):
        source = ('import os\n'
                  'def bare(a, b):\n    os.replace(a, b)\n'
                  'def renamed(a, b):\n    os.rename(a, b)\n'
                  'def wrapped(a, b):\n    retry_transient(lambda: os.replace(a, b))\n'
                  'def through_module(a, b):\n    server.retry_transient(lambda: os.rename(a, b))\n'
                  'def other(a, b):\n    retry_once(lambda: os.replace(a, b))\n'
                  'def text(a):\n    return a.replace("x", "y")\n')
        self.assertEqual(bare_calls(source), [('bare', 3), ('renamed', 5), ('other', 11)])

    def test_a_name_imported_from_os_is_found(self):
        source = 'from os import replace as swap\ndef f(a, b):\n    swap(a, b)\n'
        self.assertEqual(bare_calls(source), [('f', 3)])


class PackageGuard(unittest.TestCase):
    def setUp(self):
        self.calls = package_bare_calls()

    def test_every_bare_replace_has_a_reason(self):
        unknown = {f'{rel}:{function} (lines {lines})' for (rel, function), lines in self.calls.items()
                   if (rel, function) not in BARE and (rel, function) not in ELSEWHERE}
        self.assertEqual(unknown, set(), 'wrap the call in `retry_transient(lambda: ...)` (lazy `from .locks import retry_transient`) '
                                         'or add the key to BARE with the reason why no running server reads the file')

    def test_every_listed_writer_has_its_number_of_bare_calls(self):
        differ = {f'{rel}:{function} listed {count}, found {len(self.calls.get((rel, function), []))}'
                  for (rel, function), (count, _reason) in BARE.items() if len(self.calls.get((rel, function), [])) != count}
        self.assertEqual(differ, set(), 'a call was wrapped, removed or added: wrap the new one, or correct the number (and the reason) in BARE')

    def test_every_reason_is_written(self):
        self.assertEqual([key for key, (_count, reason) in BARE.items() if len(reason.strip()) < 20], [])
        self.assertEqual(set(BARE) & ELSEWHERE, set())

    def test_every_function_of_elsewhere_exists(self):
        missing = []
        for rel, function in ELSEWHERE:
            tree = ast.parse(PACKAGE.joinpath(*rel.split('/')).read_text(encoding='utf-8'))
            if not any(isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == function for node in ast.walk(tree)):
                missing.append(f'{rel}:{function}')
        self.assertEqual(missing, [], 'remove the key from ELSEWHERE')

    def test_every_listed_file_exists(self):
        self.assertEqual([rel for rel, _ in set(BARE) | ELSEWHERE if not PACKAGE.joinpath(*rel.split('/')).is_file()], [])


if __name__ == '__main__':
    unittest.main()
