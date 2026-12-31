"""Old names of the kernel after names moved down (CORE-2600-M0B, K4): the same objects as in their new place, one delegate.

`layers.config_path` is the one name that is NOT the same object: it delegates, so that a patch of `machine_config.config_path`
(a guard of the tests) covers every reader of the machine config. K6: a closed list of old names that no test may patch any more.
"""
import argparse
import ast
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skillsync_workflow import cli, common, i18n, layers, limits, machine_config, maintenance  # noqa: E402


class MachineConfigNames(unittest.TestCase):
    def test_the_error_and_the_flag_are_the_same_objects(self):
        self.assertIs(layers.LayerError, machine_config.LayerError)
        self.assertIs(layers.add_layer_argument, machine_config.add_layer_argument)

    def test_the_error_keeps_its_name_base_and_fields(self):
        error = machine_config.LayerError('message')
        self.assertIsInstance(error, ValueError)
        self.assertEqual((type(error).__name__, str(error), error.code, error.status), ('LayerError', 'message', 'layer-error', 'BLOCKED'))
        other = machine_config.LayerError('m', 'code', 'FAIL')
        self.assertEqual((other.code, other.status), ('code', 'FAIL'))

    def test_the_layer_flag_is_repeatable(self):
        parser = argparse.ArgumentParser()
        machine_config.add_layer_argument(parser)
        self.assertEqual(parser.parse_args([]).layers, [])
        self.assertEqual(parser.parse_args(['--layer', 'a=1', '--layer', 'b=2']).layers, ['a=1', 'b=2'])

    def test_config_path_follows_the_environment(self):
        named = ROOT / 'named-config.yaml'
        with mock.patch.dict(os.environ, {'SKILLSYNC_CONFIG': str(named)}):
            self.assertEqual(machine_config.config_path(), named)
            self.assertEqual(layers.config_path(), named)

    def test_the_guard_refuses_the_real_machine_config(self):
        with mock.patch.dict(os.environ, {'SKILLSYNC_FORBID_REAL_CONFIG': '1', 'SKILLSYNC_CONFIG': ''}):
            for read in (machine_config.config_path, layers.config_path):
                with self.assertRaisesRegex(RuntimeError, 'SKILLSYNC_FORBID_REAL_CONFIG'):
                    read()

    def test_a_patch_of_machine_config_reaches_every_reader(self):
        """`layers.config_path` is a delegate (another object); `layers`, `i18n` and `limits` all end in `machine_config`."""
        self.assertIsNot(layers.config_path, machine_config.config_path)
        other = ROOT / 'patched-config.yaml'
        with mock.patch.object(machine_config, 'config_path', return_value=other):
            for read in (layers.config_path, i18n._machine_config_path, limits._config_file):
                with self.subTest(read=f'{read.__module__}.{read.__name__}'):
                    self.assertEqual(read(), other)


class LayerSetMarker(unittest.TestCase):
    def test_a_layerset_and_a_subclass_of_it_pass(self):
        class Derived(layers.LayerSet):
            pass

        for kind in (layers.LayerSet, Derived):
            with self.subTest(kind=kind.__name__):
                layerset = kind((), None, 'override')
                self.assertIs(common.require_layerset(layerset), layerset)

    def test_the_marker_is_a_class_attribute_and_not_a_field(self):
        self.assertIs(getattr(layers.LayerSet, common.LAYERSET_MARKER, None), True)
        self.assertNotIn(common.LAYERSET_MARKER, layers.LayerSet.__dataclass_fields__)

    def test_anything_without_the_marker_on_its_class_is_a_type_error(self):
        class Truthy:
            pass

        setattr(Truthy, common.LAYERSET_MARKER, 1)

        class OnInstance:
            def __init__(self):
                setattr(self, common.LAYERSET_MARKER, True)

        cases = {'path': ROOT, 'none': None, 'mock': mock.MagicMock(), 'mock with the spec': mock.MagicMock(spec=layers.LayerSet),
                 'truthy but not True': Truthy(), 'on the instance only': OnInstance()}
        for label, value in cases.items():
            with self.subTest(label):
                with self.assertRaisesRegex(TypeError, 'probe needs a LayerSet'):
                    common.require_layerset(value, 'probe')


class ProfileSkills(unittest.TestCase):
    def test_maintenance_has_the_same_objects_as_common(self):
        self.assertIs(maintenance.resolve_profile_skills, common.resolve_profile_skills)
        self.assertIs(maintenance._name, common._name)

    def test_the_identifier_check_is_unchanged(self):
        self.assertEqual(maintenance._name('a.b-c_1'), 'a.b-c_1')
        for value in ('', '-a', 'a..b', 'a/b', 'a' * 81, None):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, 'Expected a safe profile/rule/revision identifier'):
                    maintenance._name(value)

class ProjectContextNames(unittest.TestCase):
    def test_the_old_names_are_gone_from_common(self):
        from skillsync_workflow import project_context
        for name in ('load_layer_project', 'as_layerset'):
            with self.subTest(name=name):
                self.assertEqual(getattr(project_context, name).__module__, 'skillsync_workflow.project_context')
                with self.assertRaisesRegex(AttributeError, f"module 'skillsync_workflow.common' has no attribute '{name}'"):
                    getattr(common, name)
                with self.assertRaisesRegex(ImportError, name):
                    exec(f'from skillsync_workflow.common import {name}', {})
        self.assertNotIn('__getattr__', vars(common))

    def test_read_project_did_not_move(self):
        from skillsync_workflow import project_context
        self.assertEqual(common.read_project.__module__, 'skillsync_workflow.common')
        self.assertIn('read_project', vars(common))
        self.assertFalse(hasattr(project_context, 'read_project'))

    def test_another_missing_name_is_still_an_attribute_error(self):
        with self.assertRaisesRegex(AttributeError, "module 'skillsync_workflow.common' has no attribute 'no_such_name'"):
            common.no_such_name

    def test_importing_common_loads_neither_layers_nor_project_context(self):
        """A fresh process: this one has both loaded. The second half shows that the probe sees them once they are imported."""
        code = ('import sys\n'
                'sys.path.insert(0, sys.argv[1])\n'
                'import skillsync_workflow.common as common\n'
                "names = ('skillsync_workflow.layers', 'skillsync_workflow.project_context')\n"
                'print([name in sys.modules for name in names])\n'
                'import skillsync_workflow.project_context\n'
                'print([name in sys.modules for name in names])\n')
        done = subprocess.run([sys.executable, '-I', '-c', code, str(ROOT)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.splitlines(), ['[False, False]', '[True, True]'])

    def test_skill_expansion_of_a_path_works_without_project_context(self):
        """`cli.expand_skills` without the module (a missing module is tolerated, not an error) reads the directory names only."""
        with tempfile.TemporaryDirectory(prefix='skillsync-compat-') as directory:
            skills = Path(directory) / 'skills'
            (skills / 'alpha').mkdir(parents=True)
            with mock.patch.dict(sys.modules, {'skillsync_workflow.project_context': None}):
                self.assertEqual(cli.expand_skills(['al*'], skills, {}), ['alpha'])
                with self.assertRaisesRegex(ValueError, 'Skill profiles require the skillsync_workflow package'):
                    cli.expand_skills([], skills, {}, {'workflow': {'skill_profiles': {'selected': ['x']}}})


# ── Locks: `locks` is the source, `prototype_server` keeps six old names ─────

LOCK_NAMES = ('PrototypeServerError', 'LockTimeout', 'LockUnavailable', 'FileLock', 'retry_transient', 'LOCK_TIMEOUT')
# Read only by the moved `FileLock` and `retry_transient`: not re-exported, so a patch of the old place fails loudly.
LOCK_PRIVATE_NAMES = ('_WINDOWS', 'TRANSIENT_RETRY_SECONDS', '_try_lock_fd', '_unlock_fd', '_process_lock', '_discard_fd',
                      '_PROCESS_LOCKS', '_PROCESS_LOCKS_GUARD', '_LOCK_UNSUPPORTED_ERRNOS', '_LOCK_MAYBE_UNSUPPORTED_ERRNOS')
LOCK_RECEIVERS = ('boundary', 'layers', 'feedback', 'milestone_tracker', 'status', 'testing/test_events')


def _locks():
    import importlib
    return importlib.import_module('skillsync_workflow.locks')


class LockNames(unittest.TestCase):
    def test_the_old_names_of_the_server_are_the_objects_of_locks(self):
        from skillsync_workflow import prototype_server
        from skillsync_workflow.prototype_server import FileLock, LockTimeout, retry_transient
        locks = _locks()
        for name in LOCK_NAMES:
            with self.subTest(name=name):
                self.assertIs(getattr(prototype_server, name), getattr(locks, name))
        self.assertIs(FileLock, locks.FileLock)
        self.assertIs(LockTimeout, locks.LockTimeout)
        self.assertIs(retry_transient, locks.retry_transient)

    def test_the_classes_keep_their_names_hierarchy_and_values(self):
        from skillsync_workflow import prototype_server
        locks = _locks()
        for name in ('PrototypeServerError', 'LockTimeout', 'LockUnavailable', 'FileLock'):
            with self.subTest(name=name):
                kind = getattr(locks, name)
                self.assertEqual((kind.__name__, kind.__module__), (name, 'skillsync_workflow.locks'))
        self.assertTrue(issubclass(locks.LockUnavailable, locks.LockTimeout))
        self.assertTrue(issubclass(locks.LockTimeout, locks.PrototypeServerError))
        self.assertTrue(issubclass(prototype_server.OperationError, locks.PrototypeServerError), 'the errors of the server keep their base')
        error = locks.LockUnavailable()
        self.assertEqual((error.status, error.code, error.headers), (503, 'lock_unsupported', {'Retry-After': '1'}))
        self.assertEqual((locks.LOCK_TIMEOUT, locks.TRANSIENT_RETRY_SECONDS), (5.0, 0.5))

    def test_the_private_helpers_are_absent_from_the_package_server_so_an_old_patch_fails(self):
        from skillsync_workflow import prototype_server
        locks = _locks()
        for name in LOCK_PRIVATE_NAMES:
            with self.subTest(name=name):
                self.assertIn(name, vars(locks))
                self.assertNotIn(name, vars(prototype_server))
                with self.assertRaises(AttributeError):
                    with mock.patch.object(prototype_server, name, None):
                        pass

    def test_the_lock_module_of_status_is_locks(self):
        from skillsync_workflow import status
        self.assertIs(status._lock_module(), _locks())

    def test_the_six_receivers_import_locks_and_not_the_server(self):
        for name in LOCK_RECEIVERS:
            with self.subTest(module=name):
                tree = ast.parse((ROOT / 'skillsync_workflow' / f'{name}.py').read_text(encoding='utf-8'))
                sources = set()
                for node in ast.walk(tree):
                    if isinstance(node, ast.ImportFrom) and node.level:   # a module of a subpackage uses `..`
                        sources.update([node.module] if node.module else [alias.name for alias in node.names])
                self.assertNotIn('prototype_server', sources)
                self.assertIn('locks', sources)

    def test_importing_locks_loads_no_other_module_of_the_package(self):
        code = ('import sys\n'
                'sys.path.insert(0, sys.argv[1])\n'
                'import skillsync_workflow.locks\n'
                "print(sorted(name for name in sys.modules if name.split('.')[0] == 'skillsync_workflow'))\n")
        done = subprocess.run([sys.executable, '-I', '-c', code, str(ROOT)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(done.stdout.strip(), "['skillsync_workflow', 'skillsync_workflow.locks']")


# ── K6: no test patches a name the code no longer reads (closed list) ────────

# (module, name) -> the module the code reads it from now.
STALE_NAMES = {
    ('prototype_server', '_WINDOWS'): 'locks',
    ('prototype_server', 'TRANSIENT_RETRY_SECONDS'): 'locks',
    ('prototype_server', '_try_lock_fd'): 'locks',
    ('prototype_server', '_unlock_fd'): 'locks',
    ('prototype_server', '_process_lock'): 'locks',
    ('prototype_server', '_discard_fd'): 'locks',
    ('prototype_server', '_LOCK_UNSUPPORTED_ERRNOS'): 'locks',
    ('prototype_server', '_LOCK_MAYBE_UNSUPPORTED_ERRNOS'): 'locks',
    ('layers', 'config_path'): 'machine_config',
    ('common', 'load_layer_project'): 'project_context',
    ('common', 'as_layerset'): 'project_context',
    ('maintenance', 'resolve_profile_skills'): 'common',
    # CORE-2120-M4: `cli` keeps these as aliases but reads none of them, so a patch on `cli` reaches no code.
    ('cli', 'config_path'): 'projectcfg',
    ('cli', 'expand_skills'): 'projectcfg',
    ('cli', 'SAFE_SKILL_NAME'): 'projectcfg',
    ('cli', 'WORKFLOW_SKILL'): 'projectcfg',
    ('cli', 'LEGACY_WORKFLOW_SKILL'): 'projectcfg',
    ('cli', 'WORKFLOW_COMPANIONS'): 'projectcfg',
    ('cli', 'REMOVED_SKILL_ALIASES'): 'projectcfg',
    ('cli', 'PROGRESS_FLAG'): 'hooksync',
    ('cli', '_closure_script_hook'): 'hooksync',
    # not even aliases: `cli` no longer imports them.
    ('cli', 'conditional_skill_alias'): 'projectcfg',
    ('cli', 'CONDITIONAL_SKILL_ALIASES'): 'common',
    # CORE-2130 A2.3 (D13): the recognition of a test command moved to `tool_detect`; `test_run` no longer holds these names.
    ('testing.test_run', '_is_windows'): 'tool_detect',
    ('testing.test_run', '_TABLE'): 'tool_detect',
    ('testing.test_run', 'TOOLS_FILE'): 'tool_detect',
    ('testing.test_run', '_split'): 'tool_detect',
}
# A plain read is stale too where the name is gone from the module; the names of `maintenance` and the delegate stay readable.
STALE_READS = {key for key in STALE_NAMES if key[0] in ('common', 'prototype_server')}
PATCH_CALLS = ('object', 'setattr', 'delattr')
# Other ways the tests bind `skillsync_workflow.cli`: the module object re-exported by two helpers, and a fresh copy of it.
CLI_REEXPORTS = ('cli_module', 'tests.cli_module', 'test_skillsync', 'tests.test_skillsync')
CLI_LOADERS = ('fresh_cli', 'load_generator')


def _self_attribute(node):
    """`'self.<attribute>'` for that expression, else None."""
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'self':
        return f'self.{node.attr}'
    return None


def _is_submodule(dotted):
    """Whether `dotted` (as in `testing.test_run`) is a module or a package of `skillsync_workflow`."""
    path = ROOT.joinpath('skillsync_workflow', *dotted.split('.'))
    return path.with_suffix('.py').is_file() or (path / '__init__.py').is_file()


def _module_aliases(tree):
    """`{local name: module of skillsync_workflow}` bound by the imports of a test file, a module of a subpackage with its dots
    (`testing.test_run`); a copy of `cli` kept in `self.<attribute>` is named so (for the whole file, not per class)."""
    aliases = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.module == 'skillsync_workflow':
            for alias in node.names:
                aliases[alias.asname or alias.name] = alias.name
        elif isinstance(node, ast.ImportFrom) and (node.module or '').startswith('skillsync_workflow.'):
            package = node.module.partition('.')[2]
            for alias in node.names:
                if _is_submodule(f'{package}.{alias.name}'):   # not a function or a class that shares its name with an alias
                    aliases[alias.asname or alias.name] = f'{package}.{alias.name}'
        elif isinstance(node, ast.ImportFrom) and node.module in CLI_REEXPORTS:
            for alias in node.names:
                if alias.name == 'skillsync':
                    aliases[alias.asname or alias.name] = 'cli'
        elif (isinstance(node, ast.Assign) and isinstance(node.value, ast.Call) and isinstance(node.value.func, ast.Name)
              and node.value.func.id in CLI_LOADERS):
            names = [target.id if isinstance(target, ast.Name) else _self_attribute(target) for target in node.targets]
            aliases.update({name: 'cli' for name in names if name})
        elif isinstance(node, ast.Import):
            for alias in node.names:
                parts = alias.name.split('.')
                if len(parts) >= 2 and parts[0] == 'skillsync_workflow' and alias.asname:
                    aliases[alias.asname] = '.'.join(parts[1:])
    return aliases


def _module_of(node, aliases):
    if isinstance(node, ast.Name):
        return aliases.get(node.id)
    if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == 'skillsync_workflow':
        return node.attr
    if isinstance(node, ast.Attribute):   # `testing.test_run` or `skillsync_workflow.testing.test_run` written out
        parent = _module_of(node.value, aliases)
        if parent and _is_submodule(f'{parent}.{node.attr}'):
            return f'{parent}.{node.attr}'
    return aliases.get(_self_attribute(node))


def _attribute_targets(target):
    """The attributes written by an assignment or `del` target, those inside tuples, lists and `*rest` included."""
    if isinstance(target, ast.Attribute):
        yield target
    elif isinstance(target, (ast.Tuple, ast.List)):
        for item in target.elts:
            yield from _attribute_targets(item)
    elif isinstance(target, ast.Starred):
        yield from _attribute_targets(target.value)


def stale_patches(source):
    """`[(line, 'module.name', what)]`: patches (`mock.patch.object`, `mock.patch('…')`, `setattr`, `delattr`, also handed to
    `addCleanup`, an assignment or `del`) of a name of `STALE_NAMES`, and plain reads of the names of `STALE_READS`. Names built at
    run time are not seen."""
    tree = ast.parse(source)
    aliases = _module_aliases(tree)
    found = []

    def report(node, module, name, what):
        if (module, name) in STALE_NAMES and (what != 'read' or (module, name) in STALE_READS):
            found.append((node.lineno, f'{module}.{name}', what))

    written = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            func, args = node.func, node.args
            called = func.attr if isinstance(func, ast.Attribute) else func.id if isinstance(func, ast.Name) else None
            if called == 'addCleanup' and args and isinstance(args[0], ast.Name) and args[0].id in ('setattr', 'delattr'):
                called, args = args[0].id, args[1:]
            if called in PATCH_CALLS and len(args) >= 2 and isinstance(args[1], ast.Constant) and isinstance(args[1].value, str):
                module = _module_of(args[0], aliases)
                if module:
                    report(node, module, args[1].value, 'patch')
            elif called == 'patch' and args and isinstance(args[0], ast.Constant) and isinstance(args[0].value, str):
                parts = args[0].value.split('.')
                if len(parts) >= 3 and parts[0] == 'skillsync_workflow':
                    report(node, '.'.join(parts[1:-1]), parts[-1], 'patch')
        elif isinstance(node, (ast.Assign, ast.AugAssign, ast.Delete)):
            for target in (node.targets if isinstance(node, (ast.Assign, ast.Delete)) else [node.target]):
                for attribute in _attribute_targets(target):
                    module = _module_of(attribute.value, aliases)
                    if module:
                        written.add(id(attribute))
                        report(attribute, module, attribute.attr, 'patch')
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and id(node) not in written:
            module = _module_of(node.value, aliases)
            if module:
                report(node, module, node.attr, 'read')
    return sorted(found)


class StalePatches(unittest.TestCase):
    def test_no_test_patches_or_reads_a_name_the_code_no_longer_reads(self):
        found = {}
        for path in sorted((ROOT / 'tests').rglob('*.py')):
            if 'fixtures' in path.relative_to(ROOT / 'tests').parts:
                continue
            hits = stale_patches(path.read_text(encoding='utf-8'))
            if hits:
                found[path.relative_to(ROOT).as_posix()] = hits
        moved = ', '.join(f'{module}.{name} -> {new}' for (module, name), new in sorted(STALE_NAMES.items()))
        self.assertEqual(found, {}, 'patch the new place: ' + moved)

    def test_the_scanner_finds_every_form_and_keeps_the_allowed_ones(self):
        stale = ('from skillsync_workflow import prototype_server as ps, common, maintenance\n'
                 'import skillsync_workflow.layers as lay\n'
                 'import skillsync_workflow\n'
                 "mock.patch.object(ps, '_WINDOWS', True)\n"
                 "mock.patch.object(\n    ps,\n    'TRANSIENT_RETRY_SECONDS',\n    0.05)\n"
                 "mock.patch('skillsync_workflow.prototype_server._try_lock_fd')\n"
                 "setattr(ps, '_process_lock', None)\n"
                 'ps._unlock_fd = None\n'
                 'value = ps._discard_fd\n'
                 'value = skillsync_workflow.prototype_server._LOCK_UNSUPPORTED_ERRNOS\n'
                 "mock.patch.object(lay, 'config_path')\n"
                 "mock.patch.object(common, 'load_layer_project')\n"
                 "mock.patch('skillsync_workflow.common.as_layerset')\n"
                 "mock.patch.object(maintenance, 'resolve_profile_skills')\n"
                 'del ps._LOCK_MAYBE_UNSUPPORTED_ERRNOS\n'
                 'value = common.load_layer_project\n')
        self.assertEqual([(line, name) for line, name, _what in stale_patches(stale)],
                         [(4, 'prototype_server._WINDOWS'), (5, 'prototype_server.TRANSIENT_RETRY_SECONDS'),
                          (9, 'prototype_server._try_lock_fd'), (10, 'prototype_server._process_lock'),
                          (11, 'prototype_server._unlock_fd'), (12, 'prototype_server._discard_fd'),
                          (13, 'prototype_server._LOCK_UNSUPPORTED_ERRNOS'), (14, 'layers.config_path'),
                          (15, 'common.load_layer_project'), (16, 'common.as_layerset'), (17, 'maintenance.resolve_profile_skills'),
                          (18, 'prototype_server._LOCK_MAYBE_UNSUPPORTED_ERRNOS'), (19, 'common.load_layer_project')])
        allowed = ('from skillsync_workflow import locks, prototype_server as ps, common, machine_config, layers\n'
                   "mock.patch.object(locks, '_WINDOWS', True)\n"
                   "mock.patch.object(ps, 'FileLock', None)\n"
                   "mock.patch.object(machine_config, 'config_path')\n"
                   'value = common.read_project\n'
                   'value = layers.config_path()\n'
                   "mock.patch.object(other, '_WINDOWS', True)\n")
        self.assertEqual(stale_patches(allowed), [])

    def test_the_scanner_sees_every_alias_of_cli(self):
        stale = ('from cli_module import skillsync\n'
                 'from tests.cli_module import skillsync as skillsync_cli\n'
                 'from tests.test_skillsync import TempProjectMixin, skillsync as shared\n'
                 'from test_skillsync import skillsync as bare\n'
                 'from skillsync_workflow import cli\n'
                 'generator = load_generator()\n'
                 'copy = fresh_cli()\n'
                 "mock.patch.object(skillsync, 'config_path')\n"
                 "mock.patch.object(skillsync_cli, 'expand_skills')\n"
                 "mock.patch.object(shared, 'WORKFLOW_SKILL', 'x')\n"
                 "bare.WORKFLOW_COMPANIONS = ()\n"
                 "mock.patch.object(cli, 'SAFE_SKILL_NAME', None)\n"
                 "mock.patch.object(generator, 'LEGACY_WORKFLOW_SKILL', 'x')\n"
                 "setattr(copy, 'REMOVED_SKILL_ALIASES', {})\n"
                 "mock.patch('skillsync_workflow.cli.PROGRESS_FLAG', '')\n"
                 "mock.patch.object(cli, '_closure_script_hook')\n"
                 'self.gen = fresh_cli()\n'
                 'self.generator = load_generator()\n'
                 "mock.patch.object(self.gen, 'config_path')\n"
                 "mock.patch.object(self.generator, 'conditional_skill_alias')\n"
                 'self.generator.CONDITIONAL_SKILL_ALIASES = {}\n')
        self.assertEqual([(line, name) for line, name, _what in stale_patches(stale)],
                         [(8, 'cli.config_path'), (9, 'cli.expand_skills'), (10, 'cli.WORKFLOW_SKILL'), (11, 'cli.WORKFLOW_COMPANIONS'),
                          (12, 'cli.SAFE_SKILL_NAME'), (13, 'cli.LEGACY_WORKFLOW_SKILL'), (14, 'cli.REMOVED_SKILL_ALIASES'),
                          (15, 'cli.PROGRESS_FLAG'), (16, 'cli._closure_script_hook'),
                          (19, 'cli.config_path'), (20, 'cli.conditional_skill_alias'), (21, 'cli.CONDITIONAL_SKILL_ALIASES')])
        # an alias stays readable, and a name `cli` still reads is patched there
        allowed = ('from tests.test_skillsync import skillsync\n'
                   'value = skillsync.expand_skills([], None, {})\n'
                   'value = skillsync.WORKFLOW_SKILL\n'
                   "mock.patch.object(skillsync, 'load_config', return_value={})\n"
                   "mock.patch.object(skillsync, 'project_skills', return_value=[])\n"
                   'from skillsync_workflow import projectcfg\n'
                   "mock.patch.object(projectcfg, 'config_path')\n")
        self.assertEqual(stale_patches(allowed), [])


# ── CORE-2130 A2: the package root imports no other module (K3), the command list keeps its order ──

def imports_of_the_package(source):
    """`[line]` of the imports of a module of `skillsync_workflow` in `source`, a computed name of `import_module` included. The body of
    the finder `_OldNames` is left out: it imports a new module only when an old name is asked for."""
    found = []

    def visit(node):
        if isinstance(node, ast.ClassDef) and node.name == '_OldNames':
            return
        if isinstance(node, ast.ImportFrom):
            if node.level or (node.module or '').split('.')[0] == 'skillsync_workflow':
                found.append(node.lineno)
        elif isinstance(node, ast.Import):
            if any(alias.name.split('.')[0] == 'skillsync_workflow' for alias in node.names):
                found.append(node.lineno)
        elif isinstance(node, ast.Call):
            called = getattr(node.func, 'attr', None) or getattr(node.func, 'id', None)
            if called in ('import_module', '__import__', 'lazy_module'):
                name = node.args[0] if node.args else None
                if not (isinstance(name, ast.Constant) and isinstance(name.value, str)
                        and not name.value.startswith(('.', 'skillsync_workflow'))):
                    found.append(node.lineno)
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(ast.parse(source))
    return sorted(found)


class PackageRootImports(unittest.TestCase):
    INIT = ROOT / 'skillsync_workflow' / '__init__.py'

    def test_the_scanner_sees_static_and_computed_imports_and_skips_the_finder(self):
        source = ('import sys\n'
                  'from . import cli\n'
                  'from skillsync_workflow import layers\n'
                  'import skillsync_workflow.quality\n'
                  'def use(name):\n'
                  '    import_module(f"{__name__}.{name}")\n'
                  "    importlib.import_module('.cli', __package__)\n"
                  "    importlib.import_module('json')\n"
                  'class _OldNames:\n'
                  '    def find_spec(self, new):\n'
                  '        import_module(new)\n')
        self.assertEqual(imports_of_the_package(source), [2, 3, 4, 6, 7])

    def test_the_package_root_imports_no_module_of_the_package(self):
        self.assertEqual(imports_of_the_package(self.INIT.read_text(encoding='utf-8')), [])

    def test_the_command_table_stays_a_literal_of_the_package_root(self):
        tree = ast.parse(self.INIT.read_text(encoding='utf-8'))
        assigned = {target.id: node.value for node in tree.body if isinstance(node, ast.Assign) for target in node.targets
                    if isinstance(target, ast.Name)}
        self.assertIn('COMMAND_MODULES', assigned)
        self.assertTrue(ast.literal_eval(assigned['COMMAND_MODULES']))

    def test_register_subcommands_lives_in_cli_and_registers_the_table_in_order(self):
        import skillsync_workflow
        register = getattr(cli, 'register_subcommands', None)
        self.assertIsNotNone(register, 'skillsync_workflow.cli has no register_subcommands')
        self.assertEqual(register.__module__, 'skillsync_workflow.cli')
        tree = ast.parse(self.INIT.read_text(encoding='utf-8'))
        self.assertEqual([node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'register_subcommands'], [])
        for only, expected in ((None, [command for _module, commands in skillsync_workflow.COMMAND_MODULES for command in commands]),
                               ('doctor', ['route', 'doctor', 'readiness', 'validate', 'review'])):
            with self.subTest(only=only):
                subparsers = argparse.ArgumentParser().add_subparsers(dest='command')
                register(subparsers, only=only)
                self.assertEqual(list(subparsers.choices), expected)


class HelpCommandList(unittest.TestCase):
    def test_help_lists_the_commands_of_the_table_in_its_order(self):
        import skillsync_workflow
        table = [command for _module, commands in skillsync_workflow.COMMAND_MODULES for command in commands]
        with tempfile.TemporaryDirectory(prefix='skillsync-help-') as home:
            environment = {**os.environ, 'HOME': home, 'USERPROFILE': home, 'SKILLSYNC_CONFIG': str(Path(home) / 'config.yaml'),
                           'PYTHONIOENCODING': 'utf-8', 'COLUMNS': '100'}
            done = subprocess.run([sys.executable, str(ROOT / 'skillsync'), '--help'], capture_output=True, text=True, encoding='utf-8',
                                  timeout=60, env=environment, cwd=home)
        self.assertEqual(done.returncode, 0, done.stderr)
        choices = re.search(r'\{([a-z0-9,-]+)\}', done.stdout).group(1).split(',')
        self.assertEqual(choices[-len(table):], table)
        self.assertEqual(len(choices), len(set(choices)))
        listed = [name for name in re.findall(r'(?m)^    ([a-z][a-z0-9-]*)(?=\s|$)', done.stdout)]
        self.assertEqual(listed, choices)   # the lines under the usage follow the same order


# ── CORE-2130 A2, D13: the scanner of old patches sees the modules of subpackages and every way of writing an attribute ──

class StalePatchesOfSubmodules(unittest.TestCase):
    """Each form is shown with a name put on the list for the test only, and with the same source while the name is not on it."""
    NAME = ('testing.test_run', '_is_windows')

    def assert_found(self, source, line, key=NAME):
        with mock.patch.dict(STALE_NAMES, {key: 'elsewhere'}):
            self.assertEqual(stale_patches(source), [(line, '.'.join(key), 'patch')])
        without = {name: new for name, new in STALE_NAMES.items() if name != key}
        with mock.patch.dict(STALE_NAMES, without, clear=True):
            self.assertEqual(stale_patches(source), [])

    def test_a_form_already_seen_is_reported_only_while_the_name_is_on_the_list(self):
        self.assert_found('from skillsync_workflow import layers\n'
                          'layers.config_path = None\n', 2, ('layers', 'config_path'))

    def test_patch_object_of_a_submodule_imported_from_its_package(self):
        self.assert_found('from skillsync_workflow.testing import test_run\n'
                          "mock.patch.object(test_run, '_is_windows', None)\n", 2)

    def test_patch_object_of_a_submodule_imported_under_another_name(self):
        self.assert_found('import skillsync_workflow.testing.test_run as runner\n'
                          "mock.patch.object(runner, '_is_windows', None)\n", 2)

    def test_an_assignment_to_an_attribute_of_a_submodule(self):
        self.assert_found('from skillsync_workflow.testing import test_run\n'
                          'test_run._is_windows = None\n', 2)

    def test_an_attribute_in_a_tuple_target(self):
        self.assert_found('from skillsync_workflow.testing import test_run\n'
                          'test_run._is_windows, other = None, 1\n', 2)

    def test_an_attribute_of_a_top_module_in_a_tuple_target(self):
        self.assert_found('from skillsync_workflow import layers\n'
                          'other, layers.config_path = 1, None\n', 2, ('layers', 'config_path'))

    def test_add_cleanup_with_setattr_of_a_submodule(self):
        self.assert_found('from skillsync_workflow.testing import test_run\n'
                          "self.addCleanup(setattr, test_run, '_is_windows', original)\n", 2)

    def test_add_cleanup_with_setattr_of_a_top_module(self):
        self.assert_found('from skillsync_workflow import layers\n'
                          "self.addCleanup(setattr, layers, 'config_path', original)\n", 2, ('layers', 'config_path'))

    def test_an_attribute_of_a_submodule_written_out_through_its_packages(self):
        self.assert_found('import skillsync_workflow.testing.test_run\n'
                          'skillsync_workflow.testing.test_run._is_windows = None\n', 2)
        self.assert_found('from skillsync_workflow import testing\n'
                          "mock.patch.object(testing.test_run, '_is_windows', None)\n", 2)

    def test_patch_of_a_dotted_name_with_more_than_three_parts(self):
        self.assert_found("mock.patch('skillsync_workflow.testing.test_run._is_windows')\n", 1)


if __name__ == '__main__':
    unittest.main()
