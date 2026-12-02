"""Local workflow commands for skillsync."""

# Generator version (SemVer, K12): `core_min` of layers is compared with it.
__version__ = "2.4.0"


# Module -> the top-level commands its `register` adds, in registration order (it fixes the order of `skillsync --help`).
# `tests/test_skillsync_import_budget.py` compares this table with what the modules really register.
COMMAND_MODULES = (
    ("quality", ("route", "doctor", "readiness", "validate", "review")),
    ("test_run", ("test-run",)),
    ("selection", ("smart-test",)),
    ("runs", ("checkpoint", "resume", "metrics", "benchmark")),
    ("agent_runs", ("agent-run",)),
    ("review_rounds", ("review-round",)),
    ("resources", ("resources",)),
    ("servers", ("servers",)),
    ("plan_fresh", ("plan-fresh",)),
    ("milestone_cli", ("milestone",)),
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
    ("leakguard", ("leakcheck", "leakguard")),
    ("layers", ("layers",)),
    ("language_cli", ("language",)),
    ("setup_wizard", ("setup",)),
    ("dashboard", ("dashboard",)),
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
