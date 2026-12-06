"""Hook PreToolUse (Bash) odmawiający trwałego usunięcia: konfiguracja, wpis w ustawieniach hosta i raport `doctor`.

Test commands (180-J2): the same hook also WARNS (never blocks) about a wide test run outside `skillsync test-run`: `hooks.guard_tests: warn | off`
(default `warn` in agent-flow projects, `off` elsewhere), `hooks.test_wrappers` (command prefixes that count as a wrapper) and `hooks.wide_modules`. The classifier is
`library/hooks/guard-tests.py` and the table of the tools is `test-tools.json`, both copied next to the hook. `TESTS_HOOK_READY` keeps the whole part dormant until
`guard-commands.py` understands the arguments (it is on since 180-J2).

Files with secrets (CORE-2101-A9): `hooks.guard_secrets: deny | off` (default `deny` in every project with Claude, also for an unusable value),
`hooks.secret_files` and `hooks.secret_allow` (file name patterns). From them come the block of `permissions.deny` rules between two marker rules
(written by `hooksync.sync_secret_rules`) and the arguments `--secrets deny`, `--secret-file`, `--secret-allow` of the guard; the list of patterns is
`data/secret-files.json`, copied next to the hook.

Skrypt hooka to `library/hooks/guard-commands.py` (kopiowany do `.claude/hooks/`). Wpis trafia do `.claude/settings.local.json`
obok hooka zamknięcia; generator zarządza wyłącznie własnym wpisem. Tryb: `hooks.guard_delete: deny | off`; brak klucza = `deny`
w projektach z przepływem agentowym (skill `feature` albo `dispatch`) i `off` w pozostałych. `hooks.delete_allow`: dodatkowe nazwy
katalogów odtwarzalnych albo ścieżki (bezwzględne = jak katalogi tymczasowe, względne = od korzenia projektu).
"""
import json
import re
import shlex
from pathlib import Path
from . import claude_manifest

GUARD_HOOK = '.claude/hooks/guard-commands.py'
TESTS_HOOK = '.claude/hooks/guard-tests.py'
TOOLS_HOOK = '.claude/hooks/test-tools.json'
ATTRIBUTION_HOOK = '.claude/hooks/attribution-patterns.json'   # copy of data/attribution-patterns.json
TEST_MODES = ('warn', 'off')
DEFAULT_WIDE_MODULES = 25
TESTS_HOOK_READY = True   # guard-commands.py reads --tests (180-J2); False would keep the whole test part dormant (nothing written, no argument)
SETTINGS = '.claude/settings.local.json'
SHARED_SETTINGS = '.claude/settings.json'
# Host setting that switches off the attribution of Claude Code: the object form with empty `commit` and `pr` (the single value `false` needs a newer
# host and is not used; `sessionUrl` concerns cloud sessions only and is left alone). Written by `link`, always the same value.
ATTRIBUTION_SETTING = {'commit': '', 'pr': ''}
FLOW_SKILLS = ('feature', 'agentflow', 'dispatch')
MODES = ('deny', 'off')
PUBLISH_MODES = ('deny', 'off')
PUBLISH_FLAGS = ('--publish-boundary', '--delivery', '--base')
SECRETS_DATA = Path(__file__).resolve().parent / 'data' / 'secret-files.json'
SECRETS_HOOK = '.claude/hooks/secret-files.json'   # copy of SECRETS_DATA
SECRET_MODES = ('deny', 'off')
# The two marker rules around our block (paths that do not exist): the ownership of the block lives in the settings file itself.
SECRET_BEGIN = 'Read(//skillsync-secrets/begin)'
SECRET_END = 'Read(//skillsync-secrets/end)'


def hook_settings(manifest):
    """`(mode or None when invalid, allow list, problems)` read from the manifest `hooks:` block."""
    hooks = manifest.get('hooks') if isinstance(manifest.get('hooks'), dict) else {}
    problems = []
    mode = hooks.get('guard_delete')
    if mode is False:
        mode = 'off'
    elif mode is True:
        mode = 'deny'
    if mode is not None and mode not in MODES:
        problems.append(f'hooks.guard_delete must be one of {", ".join(MODES)}: {mode!r}')
        mode = None
    allow = hooks.get('delete_allow', [])
    if not isinstance(allow, list) or any(not isinstance(item, str) or not item.strip() or '\0' in item for item in allow):
        problems.append('hooks.delete_allow must be a list of nonempty strings')
        allow = []
    return mode, [item.strip() for item in allow], problems


def test_settings(manifest):
    """`(mode or None, wrappers, wide_modules, problems)` of the test part of the `hooks:` block: `guard_tests` (`warn`|`off`, a bool too), `test_wrappers` (a list of
    nonempty command prefixes) and `wide_modules` (an integer of at least 2)."""
    hooks = manifest.get('hooks') if isinstance(manifest.get('hooks'), dict) else {}
    problems = []
    mode = hooks.get('guard_tests')
    if mode is False:
        mode = 'off'
    elif mode is True:
        mode = 'warn'
    if mode is not None and mode not in TEST_MODES:
        problems.append(f'hooks.guard_tests must be one of {", ".join(TEST_MODES)}: {mode!r}')
        mode = None
    wrappers = hooks.get('test_wrappers', [])
    if not isinstance(wrappers, list) or any(not isinstance(item, str) or not item.strip() or '\0' in item for item in wrappers):
        problems.append('hooks.test_wrappers must be a list of nonempty strings (command prefixes)')
        wrappers = []
    else:
        for item in wrappers:
            try:
                shlex.split(item)
            except ValueError:
                problems.append(f'hooks.test_wrappers: not a valid command prefix (an open quote?): {item!r}')
                wrappers = [w for w in wrappers if w != item]
    wide = hooks.get('wide_modules', DEFAULT_WIDE_MODULES)
    if isinstance(wide, bool) or not isinstance(wide, int) or wide < 2:
        problems.append('hooks.wide_modules must be an integer of at least 2')
        wide = DEFAULT_WIDE_MODULES
    return mode, [item.strip() for item in wrappers], wide, problems


def effective_test_mode(manifest, skills):
    """`warn` or `off`: an explicit value wins; otherwise `warn` only for agent-flow projects. An unusable value never switches the hook on."""
    mode, _, _, problems = test_settings(manifest)
    if problems and mode is None and 'guard_tests' in (manifest.get('hooks') or {}):
        return 'off'
    if mode is not None:
        return mode
    return 'warn' if agent_flow(skills) else 'off'


def tests_active(manifest, skills):
    """The test part is written into the hook only when the script can read it (`TESTS_HOOK_READY`) and the mode is `warn`."""
    return TESTS_HOOK_READY and effective_test_mode(manifest, skills) == 'warn'


def agent_flow(skills):
    return any(name in skills for name in FLOW_SKILLS)


def effective_mode(manifest, skills):
    """`deny` or `off`: explicit value wins; otherwise `deny` only for agent-flow projects."""
    mode, _, problems = hook_settings(manifest)
    if problems and mode is None and 'guard_delete' in (manifest.get('hooks') or {}):
        return 'off'  # an unusable value never switches the hook on
    if mode is not None:
        return mode
    return 'deny' if agent_flow(skills) else 'off'


def publish_settings(manifest):
    """`(mode, problems)` of `hooks.publish_boundary` (CORE-2100-SEC D2): `deny` (default, also for an unusable value, with a problem) or `off`
    (also YAML `false`). Independent of the delete guard (`guard_delete`) and of the agent flow: on in every project with Claude."""
    hooks = manifest.get('hooks') if isinstance(manifest.get('hooks'), dict) else {}
    raw = hooks.get('publish_boundary')
    if raw is None:
        return 'deny', []
    if raw is False:
        return 'off', []
    if isinstance(raw, str) and raw in PUBLISH_MODES:
        return raw, []
    return 'deny', [f'hooks.publish_boundary must be one of {", ".join(PUBLISH_MODES)} (false = off): {raw!r}; the boundary stays deny']


def pattern_usable(pattern):
    """A file name pattern with `*` and `?` that means the same in a host rule and in the hook: no separators, none of `( ) [ ] { } :` (the host or
    `fnmatch` could read them as syntax), no `**`, no control character (also a line end), no space at an end, not `.` or `..`, not starting with
    `!`, `#`, `-` or `~`."""
    if not isinstance(pattern, str) or pattern in ('', '.', '..') or pattern != pattern.strip() or pattern[0] in '!#-~':
        return False
    if '**' in pattern or any(char in '/\\()[]{}:' or ord(char) < 32 or char in '\x7f\x85\u2028\u2029' for char in pattern):
        return False
    try:
        pattern.encode('utf-8')
    except UnicodeError:
        return False
    return True


def secret_settings(manifest):
    """`(mode, files, allow, problems)` of `hooks.guard_secrets` (`deny`, also true and every unusable value, with a problem; `off`, also false),
    `hooks.secret_files` and `hooks.secret_allow`. An unusable pattern is dropped with a problem (never a weaker blocking); problems do not echo values."""
    hooks = manifest.get('hooks') if isinstance(manifest.get('hooks'), dict) else {}
    problems = []
    raw = hooks.get('guard_secrets')
    if raw is None or raw is True or (isinstance(raw, str) and raw == 'deny'):
        mode = 'deny'
    elif raw is False or (isinstance(raw, str) and raw == 'off'):
        mode = 'off'
    else:
        mode = 'deny'
        problems.append(f'hooks.guard_secrets must be one of {", ".join(SECRET_MODES)} (false = off); the blocking stays deny')
    lists = []
    for key in ('secret_files', 'secret_allow'):
        value = hooks.get(key)
        unprotected = '; the files meant there are NOT protected' if key == 'secret_files' else ''
        if value is not None and not isinstance(value, list):
            problems.append(f'hooks.{key} must be a list of file name patterns; the value is ignored{unprotected}')
            value = None
        kept, bad = [], []
        for number, item in enumerate(value or [], 1):
            if pattern_usable(item):
                kept.append(item)
            else:
                bad.append(str(number))
        if bad:
            problems.append(f'hooks.{key}: unusable pattern(s) at position {", ".join(bad)} ignored{unprotected} (a file name with `*` and `?`: no '
                            'slash, backslash, `( ) [ ] { } :`, `**`, line end or space at an end, not `.` or `..`, not starting with `!`, `#`, `-` '
                            'or `~`)')
        lists.append(kept)
    return mode, lists[0], lists[1], problems


def secrets_config(manifest):
    """The `secrets` argument of `hook_entry`: `None` when `hooks.guard_secrets: off`, else `{'files': [...], 'allow': [...]}` without repetitions."""
    mode, files, allow, _ = secret_settings(manifest)
    if mode == 'off':
        return None
    return {'files': list(dict.fromkeys(files)), 'allow': list(dict.fromkeys(allow))}


def load_secret_data(path=None):
    """`{'project': [...], 'exempt': [...], 'home': [...]}` of a list of patterns, `None` when it is missing or unusable."""
    try:
        data = json.loads(Path(path or SECRETS_DATA).read_text(encoding='utf-8'))
        lists = {key: data[key] for key in ('project', 'exempt', 'home')}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if any(not isinstance(value, list) or not value or any(not isinstance(item, str) or not item for item in value) for value in lists.values()):
        return None
    return lists


def secret_block(manifest):
    """The block of `permissions.deny` rules with its markers (independent of the switch), `None` when the list of patterns is unusable. Order:
    project patterns and `secret_files`, then the exceptions (`!`: exempt names and `secret_allow`), the home rules last, so no exception lifts them."""
    data = load_secret_data()
    if data is None:
        return None
    _, files, allow, _ = secret_settings(manifest)
    rules = [f'Read(**/{item})' for item in data['project'] + files]
    rules += [f'Read(!**/{item})' for item in data['exempt'] + allow]
    rules += [f'Read({item})' for item in data['home']]
    return [SECRET_BEGIN, *dict.fromkeys(rules), SECRET_END]


def pattern_covers(wide, narrow):
    """True when the pattern `wide` matches every name that `narrow` matches (both with `*` and `?`, letter case ignored). A `*` of `narrow` is
    covered only by a `*` of `wide`; enough for the short built-in patterns."""
    wide, narrow = wide.lower(), narrow.lower()
    reach = {0}   # how much of `narrow` the part of `wide` read so far can cover
    for token in wide:
        if token == '*':
            reach = set(range(min(reach), len(narrow) + 1)) if reach else set()
        else:
            reach = {at + 1 for at in reach if at < len(narrow) and (narrow[at] == token or (token == '?' and narrow[at] != '*'))}
    return len(narrow) in reach


def secret_warnings(manifest):
    """Warnings about usable values that weaken the blocking: an exception of `secret_allow` that covers a whole built-in pattern (kept as written).
    Positions only, no echo of the values."""
    hooks = manifest.get('hooks') if isinstance(manifest.get('hooks'), dict) else {}
    allow = hooks.get('secret_allow')
    data = load_secret_data()
    if data is None or not isinstance(allow, list):
        return []
    wide = [str(number) for number, item in enumerate(allow, 1)
            if pattern_usable(item) and any(pattern_covers(item, built_in) for built_in in data['project'])]
    if not wide:
        return []
    return [f'hooks.secret_allow: pattern(s) at position {", ".join(wide)} cover a built-in pattern: the exception lifts that protection of the '
            'files with secrets']


def find_secret_block(deny):
    """`(begin, end)` of our block in a `permissions.deny` list, else None: (1) the leading block: the begin marker at position 0 and the first end
    marker after it, with no other marker between; (2) else the only clean pair (exactly one begin and one end, in this order). Every other marker is
    stray and never delimits anything that is removed."""
    begins = [index for index, rule in enumerate(deny) if rule == SECRET_BEGIN]
    ends = [index for index, rule in enumerate(deny) if rule == SECRET_END]
    if begins and begins[0] == 0 and ends and not any(0 < index < ends[0] for index in begins):
        return 0, ends[0]
    if len(begins) == 1 and len(ends) == 1 and begins[0] < ends[0]:
        return begins[0], ends[0]
    return None


def is_generated_rule(rule):
    """True for a rule the generator can produce (any manifest): `Read(**/<pattern>)`, `Read(!**/<pattern>)` or one of the home rules."""
    if not isinstance(rule, str) or not rule.startswith('Read(') or not rule.endswith(')'):
        return False
    inner = rule[len('Read('):-1]
    for prefix in ('**/', '!**/'):
        if inner.startswith(prefix):
            return pattern_usable(inner[len(prefix):])
    data = load_secret_data()
    return data is not None and inner in data['home']


def origin_head(root):
    """The branch of `origin/HEAD` of the repository that holds `root`, also when the project is a subdirectory of it (git looks upward; `None`:
    no repository, no `origin/HEAD`, git missing or slow). Read-only."""
    import os
    import subprocess
    from .delivery_mode import _base_problem
    root = Path(root)
    if not root.is_dir():
        return None
    env = {**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GIT_OPTIONAL_LOCKS': '0'}
    try:
        done = subprocess.run(['git', '-C', str(root), 'symbolic-ref', '-q', '--short', 'refs/remotes/origin/HEAD'], capture_output=True, text=True,
                              timeout=5, stdin=subprocess.DEVNULL, env=env)
    except (OSError, subprocess.SubprocessError, ValueError):
        return None
    name = done.stdout.strip() if done.returncode == 0 else ''
    if not name.startswith('origin/'):
        return None
    name = name[len('origin/'):]
    return name if _base_problem(name) is None else None


def publish_config(manifest, root):
    """The `publish` argument of `hook_entry`: `None` when `hooks.publish_boundary: off`, else `{'delivery': 'pr'|'direct', 'base': str or None}`
    (the base from `delivery.base`, else from `origin/HEAD`, else none: the hook then protects only main, master and develop)."""
    from .delivery_mode import hook_delivery
    if publish_settings(manifest)[0] == 'off':
        return None
    delivery, base = hook_delivery(manifest)
    return {'delivery': delivery, 'base': base or origin_head(root)}


def hook_command(python_command, mode, allow, tests=None, subagent_commit=None, publish=None, secrets=None):
    # root from git: $CLAUDE_PROJECT_DIR is the start directory of the session, often a subdirectory; a missing script is exit 0
    args = ['--mode', mode, '--attribution', 'on']   # the ban on AI attribution is always on (no manifest switch)
    for item in allow:
        args += ['--allow', item]
    if tests:   # `{'wide': int, 'wrappers': [str]}`: the test part of the same hook (warns, never blocks)
        args += ['--tests', 'warn', '--wide-modules', str(tests['wide'])]
        for item in tests.get('wrappers', []):
            args += ['--wrapper', item]
    if subagent_commit and subagent_commit != 'off':   # commit boundary of a sub-agent (CLAUDE-3 K6); left out when off, so old entries keep their bytes
        args += ['--subagent-commit', subagent_commit]
    if publish:   # publish boundary (CORE-2100-SEC D2); left out when off, so the entry keeps the bytes of the old code
        args += ['--publish-boundary', 'deny', '--delivery', publish['delivery']] + (['--base', publish['base']] if publish.get('base') else [])
    if secrets is not None:   # files with secrets (CORE-2101-A9); left out when off: the entry keeps the bytes of the old code
        args += ['--secrets', 'deny']
        for flag, key in (('--secret-file', 'files'), ('--secret-allow', 'allow')):
            for item in secrets[key]:
                args += [flag, item]
    python = shlex.quote(python_command)
    return (f'f="$(git -C "${{CLAUDE_PROJECT_DIR:-.}}" rev-parse --show-toplevel 2>/dev/null)/{GUARD_HOOK}"; '
            f'if [ -f "$f" ]; then {python} "$f" {shlex.join(args)}; fi')


def hook_entry(python_command, mode, allow, tests=None, subagent_commit=None, publish=None, secrets=None):
    command = hook_command(python_command, mode, allow, tests, subagent_commit, publish, secrets)
    return {'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': command, 'timeout': 10}]}


def is_guard_hook(hook):
    return isinstance(hook, dict) and hook.get('type') == 'command' and GUARD_HOOK in str(hook.get('command', ''))


def installed(settings_path):
    """The guard hook command found in a settings file, `None` when absent, `False` when the file is unusable."""
    try:
        data = json.loads(Path(settings_path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return False
    pre = (data.get('hooks') or {}).get('PreToolUse') if isinstance(data, dict) and isinstance(data.get('hooks'), dict) else None
    if not isinstance(pre, list):
        return None
    for group in pre:
        for hook in group.get('hooks', []) if isinstance(group, dict) and isinstance(group.get('hooks'), list) else []:
            if is_guard_hook(hook):
                return str(hook.get('command', ''))
    return None


def _script_args(command):
    """The arguments of the call of the script in `...; if [ -f "$f" ]; then <python> "$f" <args>; fi`, `[]` for another shape. The cut is at the first
    `"$f" ` after `; then `, so no value of an argument can move it."""
    _, then, call = command.partition('; then ')
    _, _, tail = (call if then else command).partition('"$f" ')
    tail = tail.rstrip()
    if not tail.endswith('; fi'):
        return []
    try:
        return shlex.split(tail[:-4])
    except ValueError:
        return []


def command_args(command):
    """`(mode, allow)` read back from an installed command string (`... "$f" <args>; fi`)."""
    args = _script_args(command)
    mode, allow = None, []
    for index, item in enumerate(args):
        if item == '--mode' and index + 1 < len(args):
            mode = args[index + 1]
        elif item == '--allow' and index + 1 < len(args):
            allow.append(args[index + 1])
    return mode, allow


def command_tests(command):
    """`{'wide': int, 'wrappers': [...]}` of the test part read back from an installed command, `None` when the command has none."""
    args = _script_args(command)
    if '--tests' not in args:
        return None
    wide, wrappers = DEFAULT_WIDE_MODULES, []
    for index, item in enumerate(args):
        if item == '--wide-modules' and index + 1 < len(args) and args[index + 1].isdigit():
            wide = int(args[index + 1])
        elif item == '--wrapper' and index + 1 < len(args):
            wrappers.append(args[index + 1])
    return {'wide': wide, 'wrappers': wrappers}


def command_publish(command):
    """`{'delivery': ..., 'base': ...}` of the publish boundary read back from an installed command, `None` when the command has none (or `off`)."""
    args = _script_args(command)
    values = {}
    for index, item in enumerate(args):
        if item in PUBLISH_FLAGS and index + 1 < len(args):
            values[item] = args[index + 1]
    if values.get('--publish-boundary', 'off') == 'off':
        return None
    return {'delivery': values.get('--delivery', 'pr'), 'base': values.get('--base')}


def command_secrets(command):
    """`{'files': [...], 'allow': [...]}` read back from an installed command, `None` when it has no `--secrets deny`. Every flag of the guard takes one
    value, so the arguments are read in pairs: a value that looks like one of our flags (e.g. of `--allow`) is not read as a flag."""
    args = _script_args(command)
    mode, files, allow = None, [], []
    for flag, value in zip(args[::2], args[1::2]):
        if flag == '--secrets':
            mode = value
        elif flag == '--secret-file':
            files.append(value)
        elif flag == '--secret-allow':
            allow.append(value)
    return {'files': files, 'allow': allow} if mode == 'deny' else None


def tests_config(manifest, skills):
    """The `tests` argument of `hook_entry`: `None` when the test part is not active."""
    if not tests_active(manifest, skills):
        return None
    _, wrappers, wide, _ = test_settings(manifest)
    return {'wide': wide, 'wrappers': wrappers}


def _read_settings(path):
    """`(data or None when absent, readable)` of a settings file."""
    try:
        data = json.loads(Path(path).read_text(encoding='utf-8'))
    except FileNotFoundError:
        return None, True
    except (OSError, ValueError):
        return None, False
    return (data if isinstance(data, dict) else None), isinstance(data, dict)


def attribution_state(value):
    """`True` when the value of a settings `attribution` key hides all attribution (commit and pr empty, or `false`), else `False`."""
    if value is False:
        return True
    return isinstance(value, dict) and value.get('commit') == '' and value.get('pr') == ''


LINK_TRACES = ('.claude/hooks', '.claude/settings.local.json')


def never_linked(root):
    """True when the project shows no trace of `skillsync link` for Claude Code: a missing hook is then only a hint, not a FAIL.
    A settings file holding nothing but our block of secret rules is no trace: the block depends on the manifest only, so `link` writes it also
    when the layers have no hook script."""
    return not any((Path(root) / rel).exists() and not (rel == SETTINGS and _only_secret_block(Path(root) / rel)) for rel in LINK_TRACES)


def _only_secret_block(path):
    """True when the settings file is exactly `{"permissions": {"deny": [<our block>]}}`."""
    data = _read_settings(path)[0]
    if not data or set(data) != {'permissions'} or not isinstance(data['permissions'], dict) or set(data['permissions']) != {'deny'}:
        return False
    deny = data['permissions']['deny']
    return isinstance(deny, list) and find_secret_block(deny) == (0, len(deny) - 1)


def attribution_findings(root, home=None):
    """`[(level, path, reason)]`: the host setting that switches the attribution off. The project-local file (the highest file the generator writes)
    must carry it (`error`); a shared or user file with attribution on is a `warning` (the local file wins over them, a clone without `link` does not)."""
    root = Path(root)
    found = []
    data, readable = _read_settings(root / SETTINGS)
    if not readable:
        return [('error', SETTINGS, 'Unreadable settings: the host setting that switches AI attribution off cannot be checked')]
    if data is None or not attribution_state(data.get('attribution')):
        found.append(('warning' if never_linked(root) else 'error', SETTINGS, 'The host setting `attribution` (empty commit and pr) is missing or switched on: Claude Code would add its footer and trailer; run `skillsync link`'))
    shared, ok = _read_settings(root / SHARED_SETTINGS)
    if ok and shared is not None:
        value = shared.get('attribution')
        if (value is not None and not attribution_state(value)) or shared.get('includeCoAuthoredBy') is True:
            found.append(('warning', SHARED_SETTINGS, 'Shared project settings switch AI attribution on; the local settings written by `link` win over them'))
    user, ok = _read_settings(Path(home or Path.home()) / '.claude' / 'settings.json')
    if ok and user is not None:
        value = user.get('attribution')
        if (value is not None and not attribution_state(value)) or user.get('includeCoAuthoredBy') is True:
            found.append(('warning', '~/.claude/settings.json', 'User settings switch AI attribution on; project settings win, but other projects are not covered: run `skillsync attribution --user`'))
    return found


INSTRUCTION_FILES = ('AGENTS.md', 'CLAUDE.md', '.github/copilot-instructions.md', '.codex/skillsync-instructions.md')


def instruction_text_findings(root):
    """`error` for a generated instruction file of the project that contains text of the banned AI attribution (a layer or the project
    instructions tell the agent to add it): the file, the line and the pattern id, never the text."""
    from .security import attribution
    found = []
    try:
        rules = attribution.enforced()
    except attribution.AttributionError:
        return found
    for rel in INSTRUCTION_FILES:
        path = Path(root) / rel
        try:
            text = path.read_text(encoding='utf-8', errors='replace') if path.is_file() else ''
        except OSError:
            continue
        for number, line in enumerate(text.splitlines(), 1):
            for rule in rules:
                if rule['compiled'].search(line):
                    found.append(('error', rel, f'Line {number} contains text of the banned AI attribution (pattern {rule["id"]}): a layer or the project instructions '
                                                'tell the agent to add a footer or signature of an AI tool; remove it at the source and run `skillsync link`'))
                    break   # one finding per line
    return found


_NEGATION = re.compile(r'^\s*(?:[A-Za-z]+\(\s*)?!')


def _deny_list(data):
    """The `permissions.deny` list of settings, `[]` when absent or of another type."""
    permissions = data.get('permissions') if isinstance(data, dict) else None
    deny = permissions.get('deny') if isinstance(permissions, dict) else None
    return deny if isinstance(deny, list) else []


def _negations(rules):
    return sum(1 for rule in rules if isinstance(rule, str) and _NEGATION.match(rule))


def _subdirectory(root):
    """True when `root` is a directory inside a git work tree but not its top (the hook looks for its script at the top)."""
    import os
    import subprocess
    env = {key: value for key, value in os.environ.items() if key not in ('GIT_DIR', 'GIT_WORK_TREE')}
    try:
        done = subprocess.run(['git', '-C', str(root), 'rev-parse', '--show-prefix'], capture_output=True, text=True, timeout=5,
                              stdin=subprocess.DEVNULL, env=env)
    except (OSError, subprocess.SubprocessError, ValueError):
        return False
    return done.returncode == 0 and bool(done.stdout.strip())


def _hook_secret_findings(root, command, secrets):
    """The arguments of the installed guard and the copy of the list of patterns against the manifest."""
    found = []
    if command_secrets(command) != secrets:
        found.append(('warning', SETTINGS, 'The files with secrets part of the guard hook (hooks.guard_secrets, secret_files, secret_allow; arguments --secrets, '
                                           '--secret-file, --secret-allow) differs from the manifest; run `skillsync link`'))
    if secrets is None:
        return found
    copy = root / SECRETS_HOOK
    if not copy.is_file():
        return found + [('error', SECRETS_HOOK, 'The list of files with secrets is missing next to the guard hook: it lets every read through; run `skillsync link`')]
    have = load_secret_data(copy)
    if have is None:
        return found + [('error', SECRETS_HOOK, 'The list of files with secrets next to the guard hook is unreadable or invalid: it lets every read through; run `skillsync link`')]
    want = load_secret_data()
    if want is not None and have != want:
        weaker = any(set(want[key]) - set(have[key]) for key in ('project', 'home')) or bool(set(have['exempt']) - set(want['exempt']))
        found.append(('error' if weaker else 'warning', SECRETS_HOOK, 'The list of files with secrets next to the guard hook ' + (
            'misses patterns that are in force (weaker blocking)' if weaker else 'differs from the generator data') + '; run `skillsync link`'))
    return found


def secret_state(manifest):
    """The state of the blocking for the report of `doctor`: on with the number of extra patterns and exceptions of the project, or off."""
    config = secrets_config(manifest)
    if config is None:
        return 'files with secrets: blocking off (hooks.guard_secrets)'
    return f'files with secrets: blocking on, {len(config["files"])} extra pattern(s), {len(config["allow"])} exception(s)'


def secret_findings(root, manifest, home=None):
    """`[(level, path, reason)]` of the blocking of files with secrets (its state is part of the line of the active guard hook, `secret_state`): an
    unusable list of patterns in the package (error), an exception that covers a built-in pattern, a
    missing or different block of rules, stray markers, rules that stand before the block, `!` rules that could lift it (behind it, in the shared and in
    the user settings), a project in a subdirectory of its repository, and the arguments and the data file of the installed guard. Block drift and stray
    markers and arguments left in the guard hook are reported also with `claude: false`. Rules of the settings are never echoed."""
    from . import hooksync   # hooksync imports this module
    root = Path(root)
    mode, _, _, problems = secret_settings(manifest)
    found = [('warning', '.github/.skillsync.yaml', reason) for reason in problems + secret_warnings(manifest)]
    if load_secret_data() is None:
        found.append(('error', 'skillsync_workflow/data/secret-files.json', 'The list of files with secrets in the package is missing or invalid: `link` '
                                                                          'cannot write the rules or the data of the guard hook; reinstall skillsync'))
    claude = claude_manifest.enabled(manifest)
    wanted = claude and mode == 'deny'
    if wanted and _subdirectory(root):
        found.append(('warning', SETTINGS, 'The project is a subdirectory of its git repository: the guard hook looks for its script at the top of the repository, '
                                           'so it does not check reads here'))
    if never_linked(root):
        return found
    data, readable = _read_settings(root / SETTINGS)
    if readable:
        deny = _deny_list(data)
        span = find_secret_block(deny)
        rest = deny if span is None else deny[:span[0]] + deny[span[1] + 1:]
        if wanted:
            if span is None:
                found.append(('warning', SETTINGS, 'The blocking of files with secrets is on but the block of the secret rules is missing in `permissions.deny` '
                                                   '(a settings file tracked by git or a wrong type of `permissions` is never written); run `skillsync link`'))
            else:
                expected = secret_block(manifest)
                if expected is not None and deny[span[0]:span[1] + 1] != expected:
                    found.append(('warning', SETTINGS, 'The block of the secret rules differs from what `skillsync link` writes (a manual change or an older '
                                                       'manifest); run `skillsync link`: rules of the shape of ours between the markers are removed'))
                if span[0] > 0:
                    found.append(('warning', SETTINGS, f'{span[0]} rule(s) stand before the block of the secret rules: our `!` exceptions can lift them; '
                                                       'run `skillsync link`'))
                negations = _negations(deny[span[1] + 1:])
                if negations:
                    found.append(('warning', SETTINGS, f'{negations} `!` rule(s) behind the block of the secret rules in the same list weaken it'))
        elif span is not None:
            found.append(('warning', SETTINGS, 'The block of the secret rules is in `permissions.deny` but the blocking is off in the manifest; run `skillsync link`'))
        if SECRET_BEGIN in rest or SECRET_END in rest:
            found.append(('warning', SETTINGS, 'A stray marker of the secret rules stands in `permissions.deny` outside our block: `link` does not remove what '
                                               'it delimits; remove the marker by hand'))
    command = installed(root / SETTINGS)
    if isinstance(command, str) and (not claude or (root / GUARD_HOOK).is_file()):   # `claude: false`: an entry that is left must not ask for it
        found.extend(_hook_secret_findings(root, command, secrets_config(manifest) if claude else None))
    if not wanted:
        return found
    others = [(SHARED_SETTINGS, root / SHARED_SETTINGS)] + [(entry[0][0], entry[1]) for entry in hooksync._user_files(home)]
    for label, path in others:
        shared, ok = _read_settings(path)
        negations = _negations(_deny_list(shared)) if ok else 0
        if negations:
            found.append(('warning', label, f'{negations} `!` rule(s) in `permissions.deny` of this file: check that they are not meant to open files with secrets '
                                            '(the host tried for this release does not let them lift the block of the project)'))
    return found


def doctor_findings(root, manifest, skills):
    """The findings of the guard hook (`_guard_findings`), then those of the blocking of files with secrets (`secret_findings`)."""
    return _guard_findings(root, manifest, skills) + secret_findings(root, manifest)


def _guard_findings(root, manifest, skills):
    """`[(level, path, reason)]`: the state of the hook against what `link` would write. A missing hook or attribution data is an `error` (the ban on AI
    attribution is not optional); drift of the delete or test settings stays a warning."""
    _, allow, problems = hook_settings(manifest)
    problems = problems + test_settings(manifest)[3] + publish_settings(manifest)[1]
    found = [('warning', '.github/.skillsync.yaml', reason) for reason in problems]
    found.extend(instruction_text_findings(root))
    if not claude_manifest.enabled(manifest):
        return found
    mode = effective_mode(manifest, skills)
    tests = tests_config(manifest, skills)
    root = Path(root)
    found.extend(attribution_findings(root))
    script = root / GUARD_HOOK
    command = installed(root / SETTINGS)
    if command is False:
        return found + [('warning', SETTINGS, 'Unreadable settings: the delete guard hook state is unknown')]
    if not script.is_file() or command is None:
        found.append(('warning' if never_linked(root) else 'error', SETTINGS, 'The guard hook (PreToolUse: ban on AI attribution in commit and PR text, delete guard) is not installed; run `skillsync link`'))
        return found
    copy = root / ATTRIBUTION_HOOK
    if not copy.is_file():
        found.append(('error', ATTRIBUTION_HOOK, 'The attribution patterns of the guard hook are missing: the ban stays silent; run `skillsync link`'))
        return found
    from .security import attribution
    try:
        attribution.load(copy)
    except attribution.AttributionError:
        found.append(('error', ATTRIBUTION_HOOK, 'The attribution patterns of the guard hook are unreadable or invalid: the hook ignores them and the ban stays silent; run `skillsync link`'))
        return found
    try:
        if copy.read_bytes() != attribution.DATA.read_bytes():
            have = {rule['id'] for rule in attribution.enforced(copy)}
            weaker = {rule['id'] for rule in attribution.enforced()} - have   # patterns in force at the generator that the copy lacks
            found.append(('error' if weaker else 'warning', ATTRIBUTION_HOOK, 'The attribution patterns of the guard hook ' + (
                'miss patterns that are in force (weaker ban)' if weaker else 'differ from the generator data (outdated copy)') + '; run `skillsync link`'))
    except OSError:
        pass
    if '--attribution' not in command:
        found.append(('error', SETTINGS, 'The installed guard hook entry predates the ban on AI attribution; run `skillsync link`'))
        return found
    publish = publish_config(manifest, root)
    if command_publish(command) != publish:
        found.append(('warning', SETTINGS, 'The publish boundary of the guard hook (hooks.publish_boundary, arguments --publish-boundary, --delivery, --base) differs '
                                           'from the manifest (delivery.mode, delivery.base, origin/HEAD); run `skillsync link`'))
    installed_mode, installed_allow = command_args(command)
    if installed_mode != mode or installed_allow != allow or command_tests(command) != tests:
        found.append(('warning', SETTINGS, 'Guard hook differs from the manifest (mode, hooks.delete_allow or the hooks.guard_tests settings); run `skillsync link`'))
        return found
    if tests is not None and not ((root / TESTS_HOOK).is_file() and (root / TOOLS_HOOK).is_file()):
        found.append(('warning', TOOLS_HOOK, 'The test commands part of the guard hook is on but its files (guard-tests.py, test-tools.json) are missing: the part stays silent; run `skillsync link`'))
        return found
    parts = f'attribution ban on, delete guard mode {mode}, {len(allow)} extra allowed path(s)' + (
        f', publish boundary deny (delivery {publish["delivery"]}' + (f', base {publish["base"]}' if publish['base'] else '') + ')' if publish else ', publish boundary off') + (f'; test commands: warn (wide run from {tests["wide"]} modules, {len(tests["wrappers"])} extra wrapper(s))' if tests else '')
    found.append(('info', SETTINGS, f'Guard hook active: {parts}; {secret_state(manifest)}'))
    return found
