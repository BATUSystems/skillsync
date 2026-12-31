"""Local workflow commands for skillsync."""

import sys

# Generator version (SemVer, K12): `core_min` of layers is compared with it.
__version__ = "2.12.1"


# Modules that lay next to this file and moved to a subpackage: old name -> new name below this package. The old names of `testing` (moved in
# 2.6.0) work in all of 2.6.x and 2.7.x (removal in 2.8.0 at the earliest), those of `security` (moved in 2.8.0) in all of 2.8.x, 2.9.x,
# 2.10.x, 2.11.x and 2.12.x (removal in 2.13.0 at the earliest), those of the Cockpit (moved in 2.11.0 to `dashboard`, where they lost the
# `dashboard_` prefix) in all of 2.11.x and 2.12.x (removal in 2.13.0 at the earliest); each gives the SAME module object as the new name. The
# former module `dashboard` has no old name: `skillsync_workflow.dashboard` is the package now, its code is `dashboard.core`. A name in
# `_MOVED_PACKAGES` is a prefix: it covers every module below it, also one added later. `tests/test_skillsync_testing_aliases.py` pins the
# table and keeps the code of the repository off the old names.
_MOVED_TO = {"test_run": "testing.test_run", "test_gate": "testing.test_gate", "test_events": "testing.test_events",
             "test_reports": "testing.test_reports", "test_adapters": "testing.test_adapters",
             "attribution": "security.attribution", "leakguard": "security.leakguard", "winacl": "security.winacl",
             "dashboard_agents": "dashboard.agents", "dashboard_attach": "dashboard.attach", "dashboard_detach": "dashboard.detach",
             "dashboard_estimates": "dashboard.estimates", "dashboard_forecast": "dashboard.forecast", "dashboard_http": "dashboard.http",
             "dashboard_ports": "dashboard.ports", "dashboard_sessions": "dashboard.sessions", "dashboard_tests": "dashboard.tests",
             "dashboard_token": "dashboard.token", "identity": "dashboard.identity", "servers": "dashboard.servers"}
_MOVED_PACKAGES = ("test_adapters",)


class _OldNames:
    """Finder and loader of the old names: instead of a second copy, `sys.modules[old]` gets the module of the new name.

    It stands at the START of `sys.meta_path`: the path finder would load a module below an aliased package a second time (through its
    `__path__`), and would take a left over `test_adapters/__pycache__` directory for an empty package."""

    def new_name(self, fullname):
        """The new name of an old one, else None."""
        package, _, rest = fullname.partition(".")
        top = rest.partition(".")[0]
        if package != __name__ or top not in _MOVED_TO or (rest != top and top not in _MOVED_PACKAGES):
            return None
        return f"{__name__}.{_MOVED_TO[top]}{rest[len(top):]}"

    def find_spec(self, fullname, path=None, target=None):
        """The target loads here, before the empty module of the old name appears in `sys.modules`: a thread that imports while the
        target loads would take that one and miss its names. A missing target gives None, so the old name is missing like any other."""
        new = self.new_name(fullname)
        if new is None:
            return None
        from importlib import import_module
        from importlib.machinery import ModuleSpec
        try:
            module = import_module(new)
        except ModuleNotFoundError as error:
            if error.name != new:   # the module exists and one of ITS imports is missing
                raise
            return None
        return ModuleSpec(fullname, self, loader_state=module)

    def create_module(self, spec):
        return None   # an empty module of the old name, replaced below: returning the target here would overwrite its `__spec__`

    def exec_module(self, module):
        sys.modules[module.__name__] = module.__spec__.loader_state


sys.meta_path.insert(0, _OldNames())


# Module -> the top-level commands its `register` adds, in registration order (it fixes the order of `skillsync --help`).
# `tests/test_skillsync_import_budget.py` compares this table with what the modules really register.
COMMAND_MODULES = (
    ("quality", ("route", "doctor", "readiness", "validate", "review")),
    ("testing.test_run", ("test-run",)),
    ("selection", ("smart-test",)),
    ("runs", ("checkpoint", "resume", "metrics", "benchmark")),
    ("escalation", ("escalate",)),
    ("agent_runs", ("agent-run",)),
    ("review_rounds", ("review-round",)),
    ("resources", ("resources",)),
    ("dashboard.servers", ("servers",)),
    ("plan_fresh", ("plan-fresh",)),
    ("milestone_cli", ("milestone",)),
    ("backlog_cli", ("backlog",)),
    ("environment", ("env",)),
    ("e2e", ("e2e",)),
    ("delivery", ("tracker", "ci")),
    ("claims", ("claim",)),
    ("maintenance", ("profiles", "upgrade", "guard")),
    ("catalog", ("suggest",)),
    ("repomap", ("map",)),
    ("knowledge", ("knowledge",)),
    ("status", ("status", "approvals", "plan", "spec")),
    ("retro", ("retro", "retro-decide")),
    ("retro_scan", ("retro-scan",)),
    ("dispatch_state", ("dispatch",)),
    ("prototype", ("prototype",)),
    ("leakguard_cli", ("leakcheck", "leakguard")),
    ("layers", ("layers",)),
    ("language_cli", ("language",)),
    ("setup_wizard", ("setup",)),
    ("dashboard.core", ("dashboard",)),
    ("completion", ("completion",)),
    ("feedback", ("feedback",)),
)
# Commands that read the whole parser tree while they run: `completion` renders it, `setup` installs the completion in-process.
FULL_TREE_COMMANDS = ("completion", "setup")
COMMAND_MODULE = {command: module for module, commands in COMMAND_MODULES for command in commands}


def register_subcommands(subparsers, only=None, skip=None):
    """Register the workflow commands. `only` is a command name: just the module that provides it is imported (the rest of the
    tree is not needed to run one command); None registers everything (`--help`, `completion`, an unknown command). `skip` is a command
    whose module is already registered (completing the tree after an error)."""
    from importlib import import_module
    for name, _commands in COMMAND_MODULES:
        if skip is not None and COMMAND_MODULE.get(skip) == name:
            continue
        if only is None or COMMAND_MODULE.get(only) == name:
            import_module(f"{__name__}.{name}").register(subparsers)
