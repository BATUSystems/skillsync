"""CORE-2900-M2-LAYEREDGE (K2, K6): the command layer of the leak guard lives in `skillsync_workflow/leakguard_cli.py` (package `generator`), the API
module `security/leakguard.py` imports nothing above the kernel, and the user-visible texts did not change.

The help texts and the hook blocks below are the bytes of the base before the change (`golden-before.json` of the run, 80 columns); a difference is a
change of the contract (K6), not of the layout. All names in the tests are synthetic.
"""
import ast
import importlib
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

TESTS = Path(__file__).resolve().parent
ROOT = TESTS.parent
sys.path.insert(0, str(TESTS))
sys.path.insert(0, str(ROOT))

import skillsync_workflow  # noqa: E402
from cli_inprocess import skillsync_cli  # noqa: E402

PACKAGE = ROOT / 'skillsync_workflow'
GUARD = PACKAGE / 'security' / 'leakguard.py'

HELP_LEAKCHECK = (
    'usage: skillsync leakcheck [-h]\n'
    '                           [--worktree | --staged | --range A..B | --history | --text FILE | --stdin]\n'
    '                           [--target TARGET] [--require {full}] [--no-config]\n'
    '                           [--json]\n'
    '                           [path]\n'
    '\n'
    'Scan content, file names and commits for leaks (secrets, identities, blocked\n'
    'names). Read-only; the mode is one of --worktree (default), --staged, --range,\n'
    '--history, --text, --stdin.\n'
    '\n'
    'positional arguments:\n'
    '  path              Repository or directory to scan (default: .)\n'
    '\n'
    'options:\n'
    '  -h, --help        show this help message and exit\n'
    '  --worktree        Files in the working tree (default)\n'
    '  --staged          Staged files\n'
    '  --range A..B      Commits in a range (a single revision = its whole history)\n'
    '  --history         Whole history of HEAD\n'
    '  --text FILE       A text outside git (a PR or release description written to\n'
    '                    a file); never pass the text itself\n'
    '  --stdin           Scan the text read from standard input (a PR or release\n'
    '                    description)\n'
    '  --target TARGET   Target id (default: the remote matched against\n'
    '                    leakguard.targets)\n'
    '  --require {full}  BLOCKED unless coverage is full\n'
    '  --no-config       Do not read identities/targets from the machine config\n'
    '                    (generic patterns only)\n'
    '  --json            Print the report as JSON instead of text\n'
    '\n'
    'Exit codes: 0 PASS or NOT_RUN, 1 FAIL, 2 BLOCKED (invalid arguments or\n'
    'environment).\n'
)

HELP_LEAKGUARD = (
    'usage: skillsync leakguard [-h] {patterns,install-hook} ...\n'
    '\n'
    'Leak guard tools: print the merged patterns, or install and remove the git\n'
    'hooks that run the leak check.\n'
    '\n'
    'positional arguments:\n'
    '  {patterns,install-hook}\n'
    '    patterns            Merged builtin and target patterns as JSON\n'
    '    install-hook        Managed block in local pre-commit and pre-push hooks\n'
    '\n'
    'options:\n'
    '  -h, --help            show this help message and exit\n'
)

HELP_PATTERNS = (
    'usage: skillsync leakguard patterns [-h] [--target TARGET] [--json]\n'
    '\n'
    'Print the merged builtin and target patterns as JSON. Read-only.\n'
    '\n'
    'options:\n'
    '  -h, --help       show this help message and exit\n'
    '  --target TARGET  Target id: merge its additions (.leakguard/patterns.yaml of\n'
    '                   the layer checkout)\n'
    '  --json           JSON output (the only format)\n'
    '\n'
    'Exit codes: 0 PASS or NOT_RUN, 2 BLOCKED (invalid arguments or environment);\n'
    'never FAIL.\n'
)

HELP_INSTALL_HOOK = (
    'usage: skillsync leakguard install-hook [-h] [--remove] [--target TARGET]\n'
    '                                        [--json]\n'
    '                                        repo\n'
    '\n'
    'Install (or with --remove delete) a managed block in the local pre-commit and\n'
    'pre-push hooks of a repository. Writes the hook files.\n'
    '\n'
    'positional arguments:\n'
    '  repo             Path of the git repository\n'
    '\n'
    'options:\n'
    '  -h, --help       show this help message and exit\n'
    '  --remove         Remove the managed block\n'
    '  --target TARGET  Target id (default: the remote matched against\n'
    '                   leakguard.targets)\n'
    '  --json           Print the report as JSON instead of text\n'
    '\n'
    'Exit codes: 0 PASS or NOT_RUN, 2 BLOCKED (invalid arguments or environment);\n'
    'never FAIL.\n'
)

PRE_PUSH_BLOCK = (
    '#!/bin/sh\n'
    '# >>> skillsync leakguard (managed block, do not edit) >>>\n'
    '_sl_tmp=$(mktemp 2>/dev/null) || _sl_tmp="${TMPDIR:-/tmp}/skillsync-pre-push.$$"\n'
    'if ! cat > "$_sl_tmp"; then\n'
    '  echo "skillsync leakguard: cannot buffer pre-push input in $_sl_tmp" >&2\n'
    '  rm -f "$_sl_tmp" 2>/dev/null\n'
    '  exit 1\n'
    'fi\n'
    'if [ ! -f "$_sl_tmp" ] || [ ! -r "$_sl_tmp" ]; then\n'
    '  echo "skillsync leakguard: cannot read buffered pre-push input $_sl_tmp" >&2\n'
    '  rm -f "$_sl_tmp" 2>/dev/null\n'
    '  exit 1\n'
    'fi\n'
    '_sl_rc=0\n'
    'while read -r _sl_lref _sl_lsha _sl_rref _sl_rsha; do\n'
    '  [ -n "$_sl_lsha" ] || continue\n'
    '  case "$_sl_lsha" in *[!0]*) ;; *) continue ;; esac\n'
    '  _sl_range=\n'
    '  case "$_sl_rsha" in *[!0]*) git cat-file -e "$_sl_rsha^{commit}" 2>/dev/null && _sl_range="$_sl_rsha..$_sl_lsha" ;; esac\n'
    '  if [ -z "$_sl_range" ]; then\n'
    '    _sl_def=$(git symbolic-ref -q "refs/remotes/$1/HEAD" 2>/dev/null) || _sl_def=\n'
    '    _sl_base=\n'
    '    if [ -n "$_sl_def" ]; then\n'
    '      _sl_base=$(git merge-base "$_sl_def" "$_sl_lsha" 2>/dev/null) || _sl_base=\n'
    '    fi\n'
    '    if [ -n "$_sl_base" ]; then _sl_range="$_sl_base..$_sl_lsha"; else _sl_range="$_sl_lsha"; fi\n'
    '  fi\n'
    '  {command} leakcheck "$(git rev-parse --show-toplevel)" --range "$_sl_range" || _sl_rc=$?\n'
    'done < "$_sl_tmp" || {\n'
    '  echo "skillsync leakguard: cannot read buffered pre-push input $_sl_tmp" >&2\n'
    '  rm -f "$_sl_tmp" 2>/dev/null\n'
    '  exit 1\n'
    '}\n'
    'exec < "$_sl_tmp" || {\n'
    '  echo "skillsync leakguard: cannot restore pre-push input from $_sl_tmp" >&2\n'
    '  rm -f "$_sl_tmp" 2>/dev/null\n'
    '  exit 1\n'
    '}\n'
    'rm -f "$_sl_tmp" 2>/dev/null\n'
    '[ "$_sl_rc" -eq 0 ] || exit "$_sl_rc"\n'
    '# <<< skillsync leakguard (managed block) <<<\n'
)


NO_SUBCOMMAND_STDERR = ('usage: skillsync leakguard [-h] {patterns,install-hook} ...\n'
                        'skillsync leakguard: error: the following arguments are required: leakguard_command\n')
HOOK_HEAD = '#!/bin/sh\n# >>> skillsync leakguard (managed block, do not edit) >>>\n'
HOOK_TAIL = '# <<< skillsync leakguard (managed block) <<<\n'
# names that were the command layer of the guard (spec Z4); the API module keeps none of them
MOVED = ('register', '_cmd_leakcheck', '_cmd_patterns', '_cmd_install_hook', '_add_inputs', '_print', '_targets_from', '_explicit_inputs',
         'config_inputs', '_read_text_input', 'target_patterns_report')


def clean_environment(home):
    env = {key: value for key, value in os.environ.items() if not key.upper().startswith(('SKILLSYNC', 'XDG_', 'CLAUDE', 'CODEX', 'GIT_'))}
    env.update({'HOME': str(home), 'USERPROFILE': str(home), 'SKILLSYNC_CONFIG': str(Path(home) / 'missing-config.yaml'), 'SKILLSYNC_NO_COMPLETION': '1',
                'PYTHONUTF8': '1', 'GIT_CONFIG_GLOBAL': str(Path(home) / '.gitconfig'), 'GIT_CONFIG_NOSYSTEM': '1'})
    return env


class CommandLayerTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix='skillsync-lgcli-')
        self.addCleanup(directory.cleanup)
        self.home = Path(directory.name).resolve()
        (self.home / '.gitconfig').write_text('[user]\n\tname = Test\n\temail = test@example.invalid\n[init]\n\tdefaultBranch = main\n', encoding='utf-8')
        self.env = clean_environment(self.home)

    def run_cli(self, *argv):
        return skillsync_cli(list(argv), env=self.env, cwd=self.home, subprocess_only=True)

    def test_the_help_of_the_four_commands_is_the_one_of_the_base(self):
        """The words and their order are the ones of the base (a golden of Python 3.11). The wrapping of the usage line is the business of
        `argparse` and differs between Python versions (3.14 wraps `usage:` differently), so the lines are compared with the white space collapsed."""
        for argv, expected in ((('leakcheck', '--help'), HELP_LEAKCHECK), (('leakguard', '--help'), HELP_LEAKGUARD),
                               (('leakguard', 'patterns', '--help'), HELP_PATTERNS), (('leakguard', 'install-hook', '--help'), HELP_INSTALL_HOOK)):
            with self.subTest(argv=' '.join(argv)):
                done = self.run_cli(*argv)
                self.assertEqual((done.returncode, done.stderr), (0, ''))
                self.assertEqual(' '.join(done.stdout.split()), ' '.join(expected.split()))

    def test_leakguard_without_a_subcommand_is_refused_as_before(self):
        done = self.run_cli('leakguard')
        self.assertEqual((done.returncode, done.stdout, done.stderr), (2, '', NO_SUBCOMMAND_STDERR))

    def test_the_commands_are_registered_from_the_new_module(self):
        modules = dict(skillsync_workflow.COMMAND_MODULES)
        self.assertEqual(sorted(command for name, commands in skillsync_workflow.COMMAND_MODULES for command in commands if name == 'leakguard_cli'),
                         ['leakcheck', 'leakguard'])
        self.assertNotIn('security.leakguard', modules)
        guard_cli = importlib.import_module('skillsync_workflow.leakguard_cli')
        self.assertTrue(callable(guard_cli.register))
        for name in ('_cmd_leakcheck', '_cmd_patterns', '_cmd_install_hook', 'config_inputs', 'target_patterns_report', '_read_text_input'):
            with self.subTest(name=name):
                self.assertTrue(callable(getattr(guard_cli, name)))

    def test_the_api_module_has_no_command_layer_left(self):
        guard = importlib.import_module('skillsync_workflow.security.leakguard')
        self.assertEqual([name for name in MOVED if hasattr(guard, name)], [])
        for name in ('leakcheck', 'prepare', 'scan_texts', 'install_hook', 'hook_state', 'hook_block', 'select_target', 'git_root', 'patterns_report'):
            with self.subTest(name=name):
                self.assertTrue(callable(getattr(guard, name)))                       # the API stays where the callers import it from
        tree = ast.parse(GUARD.read_text(encoding='utf-8'))
        defined = {node.name for node in ast.walk(tree) if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assertEqual(sorted(defined & set(MOVED)), [])

    def test_the_hook_blocks_are_the_text_of_the_base(self):
        """`install-hook` through the new module writes the same blocks; only the command of this checkout differs."""
        repo = self.home / 'hookrepo'
        repo.mkdir()
        subprocess.run(['git', '-C', str(repo), 'init', '-q'], check=True, env=self.env, capture_output=True)
        done = self.run_cli('leakguard', 'install-hook', str(repo), '--json')
        self.assertEqual(done.returncode, 0, done.stderr)
        precommit = (repo / '.git' / 'hooks' / 'pre-commit').read_text(encoding='utf-8')
        prepush = (repo / '.git' / 'hooks' / 'pre-push').read_text(encoding='utf-8')
        found = re.fullmatch(re.escape(HOOK_HEAD) + r'(?P<command>.+?) leakcheck "\$\(git rev-parse --show-toplevel\)" --staged \|\| exit \$\?\n'
                             + re.escape(HOOK_TAIL), precommit)
        self.assertIsNotNone(found, precommit)
        command = found.group('command')
        self.assertTrue(command.endswith('skillsync'), command)
        self.assertEqual(prepush, PRE_PUSH_BLOCK.replace('{command}', command))
        guard = importlib.import_module('skillsync_workflow.security.leakguard')
        self.assertEqual(guard.hook_block('pre-commit'), precommit[len('#!/bin/sh\n'):])
        self.assertEqual(guard.hook_block('pre-push'), prepush[len('#!/bin/sh\n'):])


# ====================================================================== the guard imports only the kernel (K2, CORE-2900-M2-LAYEREDGE)

def kernel_modules():
    data = yaml.safe_load((ROOT / 'scripts' / 'packages.yaml').read_text(encoding='utf-8'))
    kernel = next(item for item in data['packages'] if item['id'] == 'kernel')
    return {name for name in kernel['modules'] if '*' not in name}


def foreign_imports(source, in_security=True):
    """Every `import` of `source` (module level, in a function, in a `try`) that is no standard library, `yaml`, module of `security` or of the kernel.

    Also the string of a `lazy_module(...)`/`import_module(...)` call. A relative import of the level 2 names a module of the package
    (`from ..x import y`, `from .. import x`); the level 1 is the package `security`."""
    kernel = kernel_modules()
    allowed_top = set(sys.stdlib_module_names) | {'yaml'}
    found = []
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Import):
            found += [(alias.name, node.lineno) for alias in node.names if alias.name.partition('.')[0] not in allowed_top]
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                if (node.module or '').partition('.')[0] not in allowed_top:
                    found.append((node.module, node.lineno))
            elif node.level == 1:
                pass                                                                  # a sibling of `security`
            elif node.level == 2:
                names = [node.module.partition('.')[0]] if node.module else [alias.name for alias in node.names]
                found += [(f'..{name}', node.lineno) for name in names if name not in kernel]
            else:
                found.append(('.' * node.level + (node.module or ''), node.lineno))
        elif isinstance(node, ast.Call) and getattr(node.func, 'id', getattr(node.func, 'attr', '')) in ('lazy_module', 'import_module', '__import__'):
            for argument in node.args[:1]:
                if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                    top = argument.value.lstrip('.').partition('.')[0]
                    if argument.value.startswith('.') and top not in kernel and top != 'security':
                        found.append((argument.value, node.lineno))
                    elif not argument.value.startswith('.') and top not in allowed_top:
                        found.append((argument.value, node.lineno))
    return found


class SecurityImportsTest(unittest.TestCase):
    def test_the_guard_imports_only_the_standard_library_yaml_security_and_the_kernel(self):
        self.assertEqual(foreign_imports(GUARD.read_text(encoding='utf-8')), [])

    def test_the_checker_can_fail(self):
        """The negative assertion above is worth something only when the checker sees every form."""
        cases = {'top': 'from .. import layers\n', 'top from': 'from ..layers import _clean\n',
                 'function': 'def f():\n    from ..layers import path_case_key, is_link\n',
                 'nested in try': 'try:\n    from .. import layers\nexcept ImportError:\n    pass\n',
                 'plain import': 'import skillsync_workflow.layers\n', 'lazy': "layers = lazy_module('..layers')\n",
                 'generator module': 'def f():\n    from ..boundary import is_link\n', 'level 3': 'from ...x import y\n'}
        for label, source in cases.items():
            with self.subTest(label=label):
                self.assertNotEqual(foreign_imports(source), [])
        for source in ('import os\nfrom pathlib import Path\nimport yaml\n', 'from . import attribution\n', 'from .attribution import x\n',
                       'from ..fsutil import path_case_key, is_link, clean_path\n', 'def f():\n    from ..machine_config import LayerError\n',
                       'from .. import limits, pathfmt\n'):
            with self.subTest(source=source):
                self.assertEqual(foreign_imports(source), [])

    def test_the_kernel_owns_the_modules_the_guard_takes_its_helpers_from(self):
        self.assertLessEqual({'fsutil', 'machine_config', 'common', 'pathfmt', 'selfcmd'}, kernel_modules())

    def test_the_guard_takes_the_path_helpers_and_the_error_from_the_kernel(self):
        """The helpers come from `fsutil` and `LayerError` from `machine_config`: the same objects as the ones `layers` shows under its old names."""
        from skillsync_workflow import layers, machine_config
        self.assertIs(layers.LayerError, machine_config.LayerError)
        sources = GUARD.read_text(encoding='utf-8')
        self.assertNotRegex(sources, r'(?m)^\s*from\s+\.\.\s*layers\b|\bfrom\s+\.\.layers\b|\bimport\s+layers\b')
        self.assertRegex(sources, r'\.\.fsutil')


if __name__ == '__main__':
    unittest.main()
