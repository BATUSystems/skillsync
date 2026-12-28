"""The old names of the modules that moved to a subpackage (`skillsync_workflow.test_run`, `skillsync_workflow.leakguard`,
`skillsync_workflow.dashboard_http` and the others) and the guard that keeps the repository off them.

The modules live in `skillsync_workflow.testing` (old names for 2.6.x and 2.7.x), in `skillsync_workflow.security` (old names for 2.8.x
to 2.10.x) and in `skillsync_workflow.dashboard` (old names for 2.11.x and 2.12.x, without the `dashboard_` prefix); an old name gives the
SAME module object (`skillsync_workflow/__init__.py`). The former module `skillsync_workflow.dashboard` is the package now and has no old
name: its code is `dashboard.core`, and an attribute of the package fails with that name. Every identity case runs in a fresh interpreter, so that "old first" and "new first" are real orders.
The static tools (`merge_modules`, `import_graph`, the "not loaded" assertions) do not see the alias, so no other file of the product, the
scripts or the tests may use an old name: this file is the one exception. `merge_modules` translates old names only in the widening by the map of loaded
modules (rule `loads`); its table equals the one of the package.
"""
import ast
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT / 'scripts'))

import skillsync_workflow  # noqa: E402
import import_graph  # noqa: E402
from package_sources import package_files  # noqa: E402
from tmp_paths import descend  # noqa: E402
# static imports of the moved guards: they put this file into the selection of `merge_modules` for a change of each of them and of their data
from skillsync_workflow.security import attribution, leakguard, winacl  # noqa: E402

PACKAGE = 'skillsync_workflow'
MOVED_MODULES = ('test_run', 'test_gate', 'test_events', 'test_reports')
MOVED_PACKAGE = 'test_adapters'
SECURITY_MODULES = ('attribution', 'leakguard', 'winacl')
# the Cockpit (2.11.0): old name -> name in `dashboard`; the former module `dashboard` itself is `dashboard.core` and has no alias
DASHBOARD_MODULES = {**{f'dashboard_{name}': name for name in ('agents', 'attach', 'detach', 'estimates', 'forecast', 'http', 'ports',
                                                                'sessions', 'tests', 'token')},
                     'identity': 'identity', 'servers': 'servers'}
DASHBOARD_NEW = ('plan_run', 'registry', 'team', 'team_doctor', 'tls')   # born in the package (the team identity): they have no old name and no entry in `_MOVED_TO`
DASHBOARD_PARTS = ('core',) + tuple(DASHBOARD_MODULES.values()) + DASHBOARD_NEW   # every module of the package
OLD_TOPS = MOVED_MODULES + (MOVED_PACKAGE,) + SECURITY_MODULES + tuple(DASHBOARD_MODULES)
MOVED_TO = {**{name: f'testing.{name}' for name in MOVED_MODULES + (MOVED_PACKAGE,)}, **{name: f'security.{name}' for name in SECURITY_MODULES},
            **{old: f'dashboard.{new}' for old, new in DASHBOARD_MODULES.items()}}


def old_names():
    """Every old name of `testing` that exists today: the closed list and everything below the adapters."""
    adapters = sorted(path.stem for path in (ROOT / PACKAGE / 'testing' / MOVED_PACKAGE).glob('*.py') if path.stem != '__init__')
    return list(MOVED_MODULES) + [MOVED_PACKAGE] + [f'{MOVED_PACKAGE}.{name}' for name in adapters]


class Interpreter(unittest.TestCase):
    def run_code(self, code, root=ROOT, flags=()):
        env = {key: value for key, value in os.environ.items() if key != 'PYTHONSTARTUP'}
        env.update(PYTHONPATH=str(root), PYTHONIOENCODING='utf-8', PYTHONDONTWRITEBYTECODE='1')
        done = subprocess.run([sys.executable, *flags, '-c', code], cwd=str(root), env=env, capture_output=True, text=True, encoding='utf-8', timeout=120)
        self.assertEqual(done.returncode, 0, done.stderr)
        return done.stdout

    def copy_of_the_package(self, files):
        """A copy of the package in a temporary directory with the extra `{path with /: text}`."""
        directory = tempfile.TemporaryDirectory(prefix='testing-aliases-')
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        shutil.copytree(ROOT / PACKAGE, root / 'skillsync_workflow', ignore=shutil.ignore_patterns('__pycache__'))
        for name, text in files.items():
            path = descend(root, name)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding='utf-8')
        return root


def identity_code(name, old_first, subpackage='testing', new_name=None):
    old, new = f'{PACKAGE}.{name}', f'{PACKAGE}.{subpackage}.{new_name or name}'
    order = (old, new) if old_first else (new, old)
    return (f'import importlib, sys\n'
            f'first = importlib.import_module({order[0]!r})\n'
            f'second = importlib.import_module({order[1]!r})\n'
            f'assert first is second, (first, second)\n'
            f'assert sys.modules[{old!r}] is sys.modules[{new!r}]\n'
            f'assert first.__name__ == {new!r}, first.__name__\n'
            f'assert first.__spec__.name == {new!r}, first.__spec__.name\n'
            f'parent, _, leaf = {old!r}.rpartition(".")\n'
            f'assert getattr(sys.modules[parent], leaf) is first\n'
            f'copies = [key for key, module in sys.modules.items() if getattr(module, "__name__", "") == {old!r}]\n'
            f'assert copies == [], copies\n')


ADDED_ADAPTER = '''from . import Adapter, register


@register
class Added(Adapter):
    name = 'zz-added'
    tools = ()
'''


class SameModule(Interpreter):
    def test_the_lists_of_the_old_names_are_closed(self):
        self.assertEqual(skillsync_workflow._MOVED_TO, MOVED_TO)
        self.assertEqual(skillsync_workflow._MOVED_PACKAGES, (MOVED_PACKAGE,))
        self.assertIn(f'{MOVED_PACKAGE}.karma_line', old_names())

    def test_every_old_name_gives_the_module_of_the_new_name_in_both_orders(self):
        for name in old_names():
            for old_first in (True, False):
                with self.subTest(name=name, old_first=old_first):
                    self.run_code(identity_code(name, old_first))

    def test_the_from_form_and_the_attribute_chain(self):
        self.run_code('from skillsync_workflow import test_run, test_gate, test_events, test_reports, test_adapters\n'
                      'import skillsync_workflow.test_adapters.tap\n'
                      'from skillsync_workflow import testing\n'
                      'assert (test_run, test_gate, test_events, test_reports) == (testing.test_run, testing.test_gate, testing.test_events, testing.test_reports)\n'
                      'assert test_adapters is testing.test_adapters\n'
                      'assert skillsync_workflow.test_adapters.tap is testing.test_adapters.tap\n')

    def test_an_adapter_added_later_is_covered_by_the_prefix(self):
        root = self.copy_of_the_package({'skillsync_workflow/testing/test_adapters/zz_added.py': ADDED_ADAPTER})
        for old_first in (True, False):
            with self.subTest(old_first=old_first):
                self.run_code(identity_code(f'{MOVED_PACKAGE}.zz_added', old_first)
                              + 'from skillsync_workflow.testing import test_adapters\n'
                                'test_adapters.discover()\n'
                                'assert test_adapters.REGISTRY["zz-added"] is first.Added\n', root=root)

    def test_a_left_over_directory_of_the_old_package_changes_nothing(self):
        """`git mv` leaves `test_adapters/__pycache__` in a checkout: the path finder would take it for an empty (namespace) package."""
        root = self.copy_of_the_package({'skillsync_workflow/test_adapters/__pycache__/tap.cpython-311.pyc': ''})
        for name in (MOVED_PACKAGE, f'{MOVED_PACKAGE}.tap'):
            for old_first in (True, False):
                with self.subTest(name=name, old_first=old_first):
                    self.run_code(identity_code(name, old_first), root=root)

    def test_a_patch_through_the_old_name_is_seen_through_the_new_one(self):
        self.run_code('from unittest import mock\n'
                      'with mock.patch("skillsync_workflow.test_run.detect_tool", return_value="patched"):\n'
                      '    from skillsync_workflow.testing import test_run\n'
                      '    assert test_run.detect_tool("x") == "patched"\n'
                      'assert test_run.detect_tool("x") == "unknown"\n'
                      'with mock.patch("skillsync_workflow.test_adapters.karma.MAX_BROWSERS", 3):\n'
                      '    from skillsync_workflow.testing.test_adapters import karma\n'
                      '    assert karma.MAX_BROWSERS == 3\n'
                      'assert karma.MAX_BROWSERS != 3\n')

    def test_relative_imports_of_the_old_names_raise_no_deprecation_warning(self):
        root = self.copy_of_the_package({
            'skillsync_workflow/zz_caller.py': ('from . import test_run, test_gate\nfrom .test_events import MAX_NAME\n'
                                                'from .test_adapters import tap\nfrom .test_adapters.karma_line import read_output\n'),
            'skillsync_workflow/testing/test_adapters/zz_added.py': ADDED_ADAPTER})
        self.run_code('import skillsync_workflow.zz_caller as caller\n'
                      'from skillsync_workflow import testing\n'
                      'assert caller.test_run is testing.test_run and caller.tap is testing.test_adapters.tap\n'
                      'scope = {"__name__": "skillsync_workflow.test_adapters.probe", "__package__": "skillsync_workflow.test_adapters"}\n'
                      'exec("from . import tap, zz_added\\nfrom .tap import TapParser\\nfrom .. import common", scope)\n'
                      'assert scope["tap"] is testing.test_adapters.tap and scope["zz_added"] is testing.test_adapters.zz_added\n',
                      root=root, flags=('-W', 'error::DeprecationWarning'))

    def test_a_name_that_never_moved_stays_missing(self):
        self.run_code('import importlib\n'
                      'for name in ("test_nothing", "test_run_x", "test_adapters.nosuch", "test_run.nosuch"):\n'
                      '    try:\n'
                      '        importlib.import_module("skillsync_workflow." + name)\n'
                      '    except ModuleNotFoundError:\n'
                      '        continue\n'
                      '    raise AssertionError(name)\n')

    def test_a_lookup_of_a_missing_old_name_says_that_it_is_missing(self):
        self.run_code('import importlib.util\n'
                      'name = "skillsync_workflow.test_adapters.nosuch"\n'
                      'assert importlib.util.find_spec(name) is None\n'
                      'try:\n'
                      '    importlib.import_module(name)\n'
                      'except ModuleNotFoundError as error:\n'
                      '    assert error.name == name, error.name\n'
                      'else:\n'
                      '    raise AssertionError(name)\n')

    def test_a_missing_import_inside_a_moved_module_keeps_its_own_name(self):
        root = self.copy_of_the_package({'skillsync_workflow/testing/test_adapters/zz_broken.py': 'import zz_no_such_dependency\n'})
        self.run_code('try:\n'
                      '    import skillsync_workflow.test_adapters.zz_broken\n'
                      'except ModuleNotFoundError as error:\n'
                      '    assert error.name == "zz_no_such_dependency", error.name\n'
                      'else:\n'
                      '    raise AssertionError("imported")\n', root=root)

    def test_a_second_thread_does_not_see_the_empty_module_of_the_old_name(self):
        """The target loads before the old name appears in `sys.modules`: a thread that imports while it loads waits and gets the names."""
        root = self.copy_of_the_package({'skillsync_workflow/testing/test_adapters/zz_slow.py': 'import time\ntime.sleep(1)\nREADY = True\n'})
        self.run_code('import threading, time\n'
                      'import skillsync_workflow.testing.test_adapters\n'
                      'failed = []\n'
                      'def use():\n'
                      '    try:\n'
                      '        from skillsync_workflow.test_adapters.zz_slow import READY\n'
                      '    except Exception as error:\n'
                      '        failed.append(repr(error))\n'
                      'threads = [threading.Thread(target=use), threading.Thread(target=use)]\n'
                      'threads[0].start()\n'
                      'time.sleep(0.3)\n'
                      'threads[1].start()\n'
                      'for thread in threads:\n'
                      '    thread.join()\n'
                      'assert failed == [], failed\n', root=root)

    def test_importing_the_package_loads_nothing_of_testing(self):
        self.run_code('import sys\nimport skillsync_workflow\n'
                      'loaded = [name for name in sys.modules if name.startswith("skillsync_workflow.")]\n'
                      'assert loaded == [], loaded\n')


class SameSecurityModule(Interpreter):
    """The guards against leaks: an old name must give the very module, or a patch or a check through it would miss the code that runs."""

    def test_every_old_name_gives_the_module_of_the_new_name_in_both_orders(self):
        for name in SECURITY_MODULES:
            for old_first in (True, False):
                with self.subTest(name=name, old_first=old_first):
                    self.run_code(identity_code(name, old_first, 'security'), flags=('-W', 'error::DeprecationWarning'))

    def test_every_module_of_the_subpackage_has_its_old_name_and_no_other(self):
        found = sorted(path.stem for path in (ROOT / PACKAGE / 'security').glob('*.py') if path.stem != '__init__')
        self.assertEqual(found, sorted(SECURITY_MODULES))
        self.assertEqual([module.__name__ for module in (attribution, leakguard, winacl)], [f'{PACKAGE}.security.{name}' for name in SECURITY_MODULES])

    def test_the_from_form_and_the_attribute_chain(self):
        self.run_code('from skillsync_workflow import attribution, leakguard, winacl\n'
                      'import skillsync_workflow.leakguard\n'
                      'from skillsync_workflow import security\n'
                      'assert (attribution, leakguard, winacl) == (security.attribution, security.leakguard, security.winacl)\n'
                      'assert skillsync_workflow.leakguard is security.leakguard\n'
                      'assert leakguard.attribution is security.attribution\n')

    def test_a_patch_through_the_old_name_is_seen_through_the_new_one(self):
        for name, attribute in (('attribution', 'scan_text'), ('leakguard', 'hook_block'), ('winacl', 'restrict_to_owner')):
            with self.subTest(name=name):
                self.run_code('from unittest import mock\n'
                              f'with mock.patch("skillsync_workflow.{name}.{attribute}", "patched"):\n'
                              f'    from skillsync_workflow.security import {name}\n'
                              f'    assert {name}.{attribute} == "patched"\n'
                              f'assert callable({name}.{attribute})\n', flags=('-W', 'error::DeprecationWarning'))

    def test_relative_imports_of_the_old_names_raise_no_deprecation_warning(self):
        root = self.copy_of_the_package({'skillsync_workflow/zz_caller.py': ('from . import attribution, leakguard, winacl\n'
                                                                             'from .leakguard import hook_block\n')})
        self.run_code('import skillsync_workflow.zz_caller as caller\n'
                      'from skillsync_workflow import security\n'
                      'assert (caller.attribution, caller.leakguard, caller.winacl) == (security.attribution, security.leakguard, security.winacl)\n'
                      'assert caller.hook_block is security.leakguard.hook_block\n', root=root, flags=('-W', 'error::DeprecationWarning'))

    def test_a_name_that_never_moved_stays_missing(self):
        self.run_code('import importlib\n'
                      'for name in ("leakguard_x", "leakguard.nosuch", "winacl.nosuch", "attribution.DATA", "security.nosuch"):\n'
                      '    try:\n'
                      '        importlib.import_module("skillsync_workflow." + name)\n'
                      '    except ModuleNotFoundError:\n'
                      '        continue\n'
                      '    raise AssertionError(name)\n')

    def test_the_alias_gives_no_new_name_below_a_moved_module(self):
        """The import test above cannot see it: Python refuses a child of a module without `__path__` before it asks any finder."""
        self.run_code('import skillsync_workflow as package\n'
                      'finder = package._OldNames()\n'
                      'assert finder.new_name("skillsync_workflow.leakguard") == "skillsync_workflow.security.leakguard"\n'
                      'for name in ("leakguard_x", "leakguard.nosuch", "winacl.nosuch", "attribution.DATA", "security.nosuch", "test_run.nosuch"):\n'
                      '    assert finder.new_name("skillsync_workflow." + name) is None, name\n')

    def test_importing_the_package_loads_nothing_of_security(self):
        self.run_code('import sys\nimport skillsync_workflow.security\n'
                      'loaded = sorted(name for name in sys.modules if name.startswith("skillsync_workflow."))\n'
                      'assert loaded == ["skillsync_workflow.security"], loaded\n')


class SameDashboardModule(Interpreter):
    """The Cockpit (2.11.0): `dashboard_http` is `dashboard.http` and so on; the module `dashboard` became the package of that name, so its
    code is `dashboard.core` and the package forwards nothing (a forward would silently move the target of a `mock.patch`)."""

    def test_every_old_name_gives_the_module_of_the_new_name_in_both_orders(self):
        for old, new in DASHBOARD_MODULES.items():
            for old_first in (True, False):
                with self.subTest(name=old, old_first=old_first):
                    self.run_code(identity_code(old, old_first, 'dashboard', new), flags=('-W', 'error::DeprecationWarning'))

    def test_every_module_of_the_package_has_its_old_name_and_no_other(self):
        found = sorted(path.stem for path in (ROOT / PACKAGE / 'dashboard').glob('*.py') if path.stem != '__init__')
        self.assertEqual(found, sorted(DASHBOARD_PARTS))
        self.assertEqual({old: new for old, new in skillsync_workflow._MOVED_TO.items() if new.startswith('dashboard.')},
                         {old: f'dashboard.{new}' for old, new in DASHBOARD_MODULES.items()})

    def test_the_from_form_and_a_patch_through_the_old_name(self):
        self.run_code('from unittest import mock\n'
                      'from skillsync_workflow import dashboard_http, dashboard_ports, identity, servers\n'
                      'from skillsync_workflow.dashboard import http, ports\n'
                      'import skillsync_workflow.dashboard.identity as new_identity, skillsync_workflow.dashboard.servers as new_servers\n'
                      'assert (dashboard_http, dashboard_ports, identity, servers) == (http, ports, new_identity, new_servers)\n'
                      'with mock.patch("skillsync_workflow.dashboard_ports.port_taken", return_value="patched"):\n'
                      '    assert ports.port_taken("127.0.0.1", 1) == "patched"\n'
                      'assert ports.port_taken is not None and not isinstance(ports.port_taken, mock.Mock)\n',
                      flags=('-W', 'error::DeprecationWarning'))

    def test_relative_imports_of_the_old_names_raise_no_deprecation_warning(self):
        root = self.copy_of_the_package({'skillsync_workflow/zz_caller.py': ('from . import dashboard_token, identity, servers\n'
                                                                             'from .dashboard_http import Handler\n')})
        self.run_code('import skillsync_workflow.zz_caller as caller\n'
                      'from skillsync_workflow.dashboard import http, identity, servers, token\n'
                      'assert (caller.dashboard_token, caller.identity, caller.servers) == (token, identity, servers)\n'
                      'assert caller.Handler is http.Handler\n', root=root, flags=('-W', 'error::DeprecationWarning'))

    def test_an_attribute_of_the_former_module_fails_with_the_new_name(self):
        self.run_code('from skillsync_workflow import dashboard\n'
                      'from skillsync_workflow.dashboard import core\n'
                      'assert callable(core.build_status)\n'
                      'for name in ("build_status", "register", "_secrets_mark"):\n'
                      '    try:\n'
                      '        getattr(dashboard, name)\n'
                      '    except AttributeError as error:\n'
                      '        assert "skillsync_workflow.dashboard.core" in str(error), error\n'
                      '    else:\n'
                      '        raise AssertionError(name)\n'
                      'assert not hasattr(dashboard, "__wrapped__")\n')

    def test_a_from_import_of_a_name_of_the_former_module_fails_without_the_new_name(self):
        """Python turns the `AttributeError` of `__getattr__` into a plain `ImportError` for `from package import name`: the docs
        (`upgrading.md`, CHANGELOG) name the new module, the error cannot. Pinned so that the docs stay true if Python changes this."""
        self.run_code('for name in ("build_status", "register"):\n'
                      '    try:\n'
                      '        exec(f"from skillsync_workflow.dashboard import {name}")\n'
                      '    except ImportError as error:\n'
                      '        assert type(error) is ImportError, type(error)\n'
                      '        assert f"cannot import name {name!r}" in str(error), error\n'
                      '        assert "dashboard.core" not in str(error), error\n'
                      '    else:\n'
                      '        raise AssertionError(name)\n')

    def test_a_patch_of_an_attribute_of_the_former_module_fails(self):
        """A patch by the name of 2.10.x would have hit nothing before the move as now: it fails instead of patching the package."""
        self.run_code('from unittest import mock\n'
                      'try:\n'
                      '    with mock.patch("skillsync_workflow.dashboard.build_status"):\n'
                      '        pass\n'
                      'except AttributeError:\n'
                      '    pass\n'
                      'else:\n'
                      '    raise AssertionError("patched the package")\n')

    def test_the_package_and_the_light_modules_load_no_core(self):
        """`dashboard/__init__.py` stays empty: `servers`, `ports`, `token` and `identity` are loaded alone (`cli`, `prototype_server`)."""
        self.run_code('import sys\nimport skillsync_workflow.dashboard\n'
                      'loaded = sorted(name for name in sys.modules if name.startswith("skillsync_workflow."))\n'
                      'assert loaded == ["skillsync_workflow.dashboard"], loaded\n')
        for name in ('servers', 'ports', 'token', 'identity'):
            with self.subTest(name=name):
                self.run_code(f'import sys\nimport skillsync_workflow.dashboard.{name}\n'
                              'assert "skillsync_workflow.dashboard.core" not in sys.modules\n'
                              'assert "skillsync_workflow.dashboard.http" not in sys.modules\n')

    def test_a_name_that_never_moved_stays_missing(self):
        self.run_code('import importlib\n'
                      'for name in ("dashboard_core", "dashboard_http.nosuch", "identity_x", "servers.nosuch", "dashboard.nosuch",\n'
                      '             "dashboard_history_x"):\n'
                      '    try:\n'
                      '        importlib.import_module("skillsync_workflow." + name)\n'
                      '    except ModuleNotFoundError:\n'
                      '        continue\n'
                      '    raise AssertionError(name)\n'
                      'import skillsync_workflow as package\n'
                      'finder = package._OldNames()\n'
                      'assert finder.new_name("skillsync_workflow.dashboard_http") == "skillsync_workflow.dashboard.http"\n'
                      'for name in ("dashboard", "dashboard_core", "dashboard_http.x", "dashboard_history", "identity.x"):\n'
                      '    assert finder.new_name("skillsync_workflow." + name) is None, name\n')


# ── The guard: no other file uses an old name ────────────────────────────────

_NAMES = '|'.join(OLD_TOPS)
_PARTS = '|'.join(DASHBOARD_PARTS)
# an old name, or an attribute of the former module `dashboard` (a name below the package that is none of its modules)
IN_STRING = re.compile(rf'(?<![\w.-]){PACKAGE}\.(?:(?:{_NAMES})(?![\w-])|dashboard\.(?!(?:{_PARTS})(?![\w-]))\w)')
# the former module as a whole: a string that is its name, or code in a string that imports it
WHOLE_IN_STRING = re.compile(rf'^{PACKAGE}\.dashboard$|\bimport[ \t]+{PACKAGE}\.dashboard(?![\w.-])')
FROM_IN_STRING = re.compile(rf'\bfrom[ \t]+{PACKAGE}[ \t]+import[ \t]*(?:\([^)]*?|[\w \t,]*?)(?<![\w.])(?:{_NAMES}|dashboard)(?!\w)')
SCANNED = (PACKAGE, 'scripts', 'tests', 'tools', 'library', 'layers')


def is_old(name, whole=True):
    """An old name of a moved module; for the package `dashboard`, its own name counts only as a module that is imported as a `whole`
    (the former module), not as the package that a `from skillsync_workflow.dashboard import core` names."""
    parts = name.split('.')
    if len(parts) < 2 or parts[0] != PACKAGE:
        return False
    if parts[1] == 'dashboard':
        return whole if len(parts) == 2 else parts[2] not in DASHBOARD_PARTS
    return parts[1] in OLD_TOPS


def old_uses(source, relative):
    """`[(line, what)]` of the uses of an old name in a Python file at `relative` (a path with `/` from the root of the repository).

    Imports (absolute and relative), `skillsync_workflow.<old>` attribute chains, strings that give an old name as a module name (code in a
    string included) and names written out in `import_module` / `lazy_module` calls. Docstrings, comments and file names do not count."""
    tree = ast.parse(source, filename=relative)
    parts = relative[:-3].split('/') if relative.endswith('.py') else relative.split('/')
    module = '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)
    package = module if parts[-1] == '__init__' else module.rpartition('.')[0]
    dunders = {'__name__': module, '__package__': package, 'PACKAGE': PACKAGE}
    loaders = import_graph.loader_names(tree)
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body
                  and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    found = []
    for node in ast.walk(tree):
        names, parents = [], []   # `parents`: names of a package a statement imports from, not the module itself
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                if parts[0] != PACKAGE:
                    continue
                above = package.split('.')
                base = '.'.join(above[:len(above) - (node.level - 1)] + ([node.module] if node.module else []))
            parents = [base]
            names = [f'{base}.{alias.name}' for alias in node.names]
        elif isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id == PACKAGE:
            parents = [f'{PACKAGE}.{node.attr}']
        elif (isinstance(node, ast.Attribute) and isinstance(node.value, ast.Attribute) and node.value.attr == 'dashboard'
              and isinstance(node.value.value, ast.Name) and node.value.value.id == PACKAGE):
            names = [f'{PACKAGE}.dashboard.{node.attr}']
        elif isinstance(node, ast.Call) and import_graph.call_kind(node, loaders):
            written = import_graph.dynamic_name(node, import_graph.call_kind(node, loaders), dunders)
            names = [written] if written else []
        elif isinstance(node, ast.JoinedStr):
            written = import_graph.written_text(node, dunders)
            names = [written] if written else []
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings:
            if IN_STRING.search(node.value) or WHOLE_IN_STRING.search(node.value) or FROM_IN_STRING.search(node.value):
                found.append((node.lineno, node.value[:120]))
        found += [(node.lineno, name) for name in names if is_old(name)]
        found += [(node.lineno, name) for name in parents if is_old(name, whole=False)]
    return sorted(set(found))


def missing_imports(source, relative):
    """`[(line, name)]` of the imports of `testing` and `security` (static or by a name written in a call, absolute or relative) that name
    no module of the checkout."""
    tree = ast.parse(source, filename=relative)
    parts = relative[:-3].split('/') if relative.endswith('.py') else relative.split('/')
    module = '.'.join(parts[:-1] if parts[-1] == '__init__' else parts)
    package = module if parts[-1] == '__init__' else module.rpartition('.')[0]
    dunders = {'__name__': module, '__package__': package, 'PACKAGE': PACKAGE}
    loaders = import_graph.loader_names(tree)
    subpackages = tuple(f'{PACKAGE}.{name}' for name in sorted({new.partition('.')[0] for new in MOVED_TO.values()}))

    def exists(name):
        path = ROOT.joinpath(*name.split('.'))
        return path.with_suffix('.py').is_file() or (path / '__init__.py').is_file()

    found = []
    for node in ast.walk(tree):
        names = []
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                if parts[0] != PACKAGE:
                    continue
                above = package.split('.')
                base = '.'.join(above[:len(above) - (node.level - 1)] + ([node.module] if node.module else []))
            names = [base]
            if base in subpackages:   # these `__init__.py` define nothing: every imported name is a module
                names += [f'{base}.{alias.name}' for alias in node.names]
            elif base == PACKAGE:
                names += [f'{base}.{alias.name}' for alias in node.names if alias.name.startswith('sec')]
        elif isinstance(node, ast.Call) and import_graph.call_kind(node, loaders):
            written = import_graph.dynamic_name(node, import_graph.call_kind(node, loaders), dunders)
            names = [written] if written else []
        # a misspelt subpackage is a missing module of the package itself
        found += [(node.lineno, name) for name in names
                  if name.startswith(f'{PACKAGE}.sec') or any(name == sub or name.startswith(sub + '.') for sub in subpackages)
                  if not exists(name)]
    return sorted(set(found))


def scanned_files():
    files = [ROOT / 'skillsync']
    for top in SCANNED:
        files += sorted(path for path in (ROOT / top).rglob('*.py') if '__pycache__' not in path.parts)
    return [path for path in files if path != Path(__file__).resolve()]


class NoOldNameInTheRepository(unittest.TestCase):
    def test_every_file_of_the_package_the_scripts_and_the_tests_is_scanned(self):
        files = set(scanned_files())
        self.assertLessEqual(set(package_files()), files)
        for name in ('skillsync', 'scripts/windows_shim_check.py', 'tests/adapter_harness.py', f'{PACKAGE}/testing/test_run.py'):
            self.assertIn(ROOT / name, files)

    def test_no_file_uses_an_old_name(self):
        found = [f'{path.relative_to(ROOT).as_posix()}:{line}: {what}' for path in scanned_files()
                 for line, what in old_uses(path.read_text(encoding='utf-8-sig'), path.relative_to(ROOT).as_posix())]
        self.assertEqual(found, [], '\nuse `skillsync_workflow.<subpackage>.<name>`:\n' + '\n'.join(found))

    def test_the_command_table_names_no_old_module(self):
        self.assertEqual([name for name, _commands in skillsync_workflow.COMMAND_MODULES if name.partition('.')[0] in OLD_TOPS], [])

    def test_every_import_of_a_moved_module_names_one_that_exists(self):
        """An import inside `try … except ImportError` (the helper of `prototype_server`, the e2e environment) would turn a misspelt new
        name into a silently missing guard."""
        found = [f'{path.relative_to(ROOT).as_posix()}:{line}: {name}' for path in scanned_files()
                 for line, name in missing_imports(path.read_text(encoding='utf-8-sig'), path.relative_to(ROOT).as_posix())]
        self.assertEqual(found, [])

    def test_the_check_of_the_existing_modules_reports_each_form(self):
        forms = {
            'from the subpackage': ('tests/x.py', 'from skillsync_workflow.security import winacll\n'),
            'import': ('tests/x.py', 'import skillsync_workflow.security.winacll\n'),
            'from module': ('tests/x.py', 'from skillsync_workflow.securty.winacl import describe\n'),
            'relative': (f'{PACKAGE}/x.py', 'try:\n    from .security import winacll\nexcept ImportError:\n    pass\n'),
            'relative name of a call': (f'{PACKAGE}/x.py', "import importlib\nimportlib.import_module('.securty.winacl', __package__)\n"),
        }
        for form, (relative, source) in forms.items():
            with self.subTest(form=form):
                self.assertTrue(missing_imports(source, relative))
        good = ("import importlib\nfrom .security import winacl\nfrom .security.leakguard import hook_block\n"
                "importlib.import_module('.security.winacl', __package__)\n")
        self.assertEqual(missing_imports(good, f'{PACKAGE}/x.py'), [])

    def test_the_guard_reports_each_form(self):
        forms = {
            'import': ('tests/x.py', 'import skillsync_workflow.test_run\n'),
            'import below': ('tests/x.py', 'import skillsync_workflow.test_adapters.tap as tap\n'),
            'from module': ('scripts/x.py', 'from skillsync_workflow.test_events import MAX_NAME\n'),
            'from the package': ('tests/x.py', 'from skillsync_workflow import quality, test_gate\n'),
            'relative': (f'{PACKAGE}/x.py', 'def use():\n    from .test_run import detect_tool\n'),
            'relative from the package': (f'{PACKAGE}/x.py', 'from . import test_reports\n'),
            'relative from below': (f'{PACKAGE}/testing/x.py', 'from ..test_adapters import karma_line\n'),
            'attribute': ('tests/x.py', 'import skillsync_workflow\nskillsync_workflow.test_run.detect_tool([])\n'),
            'name in a string': ('tests/x.py', "from unittest import mock\nmock.patch('skillsync_workflow.test_run.detect_tool')\n"),
            'code in a string': ('tests/x.py', "CODE = 'import sys; from skillsync_workflow import quality, test_run'\n"),
            'f-string': (f'{PACKAGE}/x.py', "NAME = f'{__package__}.test_gate'\n"),
            'relative name of a call': (f'{PACKAGE}/x.py', "from importlib import import_module\nimport_module('.test_events', __package__)\n"),
            'security: import': ('tests/x.py', 'import skillsync_workflow.leakguard\n'),
            'security: from the package': ('tests/x.py', 'from skillsync_workflow import quality, winacl\n'),
            'security: relative': (f'{PACKAGE}/x.py', 'def use():\n    from . import attribution\n'),
            'security: relative from below': (f'{PACKAGE}/testing/x.py', 'from ..leakguard import hook_block\n'),
            'security: name in a string': ('tests/x.py', 'self.assertNotIn("skillsync_workflow.leakguard", loaded)\n'),
            'security: the helper of the server': (f'{PACKAGE}/x.py', "import importlib\nimportlib.import_module('.winacl', __package__)\n"),
            'cockpit: import': ('tests/x.py', 'import skillsync_workflow.dashboard_http\n'),
            'cockpit: from module': ('tests/x.py', 'from skillsync_workflow.dashboard_ports import port_taken\n'),
            'cockpit: from the package': ('tests/x.py', 'from skillsync_workflow import quality, identity\n'),
            'cockpit: relative': (f'{PACKAGE}/x.py', 'def use():\n    from . import servers\n'),
            'cockpit: relative from below': (f'{PACKAGE}/dashboard/x.py', 'from ..dashboard_token import url_command\n'),
            'cockpit: name in a string': ('tests/x.py', "from unittest import mock\nmock.patch('skillsync_workflow.dashboard_token.write_state')\n"),
            'cockpit: name of a call': (f'{PACKAGE}/x.py', "from importlib import import_module\nimport_module('.identity', __package__)\n"),
            'former module: from the package': ('tests/x.py', 'from skillsync_workflow import dashboard\n'),
            'former module: from the package with others': ('tests/x.py', 'from skillsync_workflow import status, dashboard as engine\n'),
            'former module: import': ('tests/x.py', 'import skillsync_workflow.dashboard as engine\n'),
            'former module: from module': ('scripts/x.py', 'from skillsync_workflow.dashboard import build_status\n'),
            'former module: relative': (f'{PACKAGE}/x.py', 'def use():\n    from . import dashboard\n'),
            'former module: relative from below': (f'{PACKAGE}/dashboard/x.py', 'from .. import dashboard\n'),
            'former module: relative attribute': (f'{PACKAGE}/x.py', 'from .dashboard import build_status\n'),
            'former module: attribute': ('tests/x.py', 'import skillsync_workflow.dashboard.core\nskillsync_workflow.dashboard.build_status()\n'),
            'former module: patch string': ('tests/x.py', "from unittest import mock\nmock.patch('skillsync_workflow.dashboard.build_status')\n"),
            'former module: its name': ('tests/x.py', "import sys\nassert 'skillsync_workflow.dashboard' not in sys.modules\n"),
            'former module: code in a string': ('tests/x.py', "CODE = 'import skillsync_workflow.dashboard; print(1)'\n"),
            'former module: from in a string': ('tests/x.py', "CODE = 'from skillsync_workflow import status, dashboard'\n"),
            'former module: name of a call': (f'{PACKAGE}/x.py', "from importlib import import_module\nimport_module('.dashboard', __package__)\n"),
        }
        for form, (relative, source) in forms.items():
            with self.subTest(form=form):
                self.assertTrue(old_uses(source, relative))

    def test_the_guard_lets_the_new_names_docstrings_and_file_names_through(self):
        source = ('"""Reads `skillsync_workflow.test_run`."""\n'
                  '# skillsync_workflow.test_gate\n'
                  'from skillsync_workflow.testing import test_run, test_adapters\n'
                  'import skillsync_workflow.testing.test_adapters.tap\n'
                  "PATHS = ('skillsync_workflow/testing/test_run.py', 'test_run', 'tests/test_skillsync_test_run.py', 'skillsync_workflow.test_run_x')\n")
        self.assertEqual(old_uses(source, 'tests/x.py'), [])
        self.assertEqual(old_uses('from . import test_events\nfrom .test_adapters import tap\n', f'{PACKAGE}/testing/x.py'), [])

    def test_the_guard_lets_the_new_names_of_the_cockpit_through(self):
        source = ('"""Reads `skillsync_workflow.dashboard_http` and `skillsync_workflow.dashboard`."""\n'
                  '# skillsync_workflow.identity\n'
                  'import sys\n'
                  'from unittest import mock\n'
                  'from skillsync_workflow.dashboard import core as dashboard, http as dashboard_http, identity, servers\n'
                  'from skillsync_workflow.dashboard.core import build_status\n'
                  'from skillsync_workflow import dashboard_history, dashboard_listen, dashboard_worktrees\n'
                  'import skillsync_workflow.dashboard.token\n'
                  'skillsync_workflow.dashboard.core.build_status\n'
                  "mock.patch('skillsync_workflow.dashboard.core.build_status')\n"
                  "assert 'skillsync_workflow.dashboard.core' not in sys.modules\n"
                  "ERROR = \"module 'skillsync_workflow.dashboard' has no attribute\"\n"
                  "PATHS = ('skillsync_workflow/dashboard/http.py', 'skillsync_workflow/dashboard_http.py', 'skillsync_workflow.dashboard_history')\n")
        self.assertEqual(old_uses(source, 'tests/x.py'), [])
        inside = ('from . import core as engine, ports, servers\nfrom .core import build_status\nfrom .. import dashboard_history, status\n'
                  'from ..dashboard import identity\n')
        self.assertEqual(old_uses(inside, f'{PACKAGE}/dashboard/x.py'), [])
        self.assertEqual(old_uses('def use():\n    from .dashboard import core, identity\n', f'{PACKAGE}/quality.py'), [])


if __name__ == '__main__':
    unittest.main()
