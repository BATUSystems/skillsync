"""Recognition of the command of a test run: the tool it runs and the command behind its wrappers (`data/test_tools.json`).

Used by `test-run` (`testing.test_run`), by the adapters `dotnet` and `node_test` and by `quality`. It imports no module of the package (standard
library only), so every layer may import it.
"""
from __future__ import annotations

import json
import os
import re
import shlex
from pathlib import Path

VSTEST_PROGRAM = 'vstest.console'


TOOLS_FILE = Path(__file__).resolve().parent / 'data' / 'test_tools.json'
_TABLE = None


def tool_table():
    """The table of the tools and of the wrappers (`data/test_tools.json`, schema 1), read once. A missing or broken file is a loud error (`ValueError`):
    there is no silent fallback, `test_skillsync_adapter_contract` and the packaging check keep the file in the package."""
    global _TABLE
    if _TABLE is None:
        try:
            table = json.loads(TOOLS_FILE.read_text(encoding='utf-8'))
            if table.get('schema') != 1:
                raise ValueError(f"schema {table.get('schema')!r}, expected 1")
            tools = tuple((str(item['word']), str(item['tool'])) for item in table['tools'])
            modules = {str(word): str(tool) for word, tool in table['module_words'].items()}
            wrappers = {str(item['word']): item for item in table['wrappers']}
            layers = int(table['max_layers'])
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            raise ValueError(f'the table of the test tools {TOOLS_FILE} is missing or broken: {error}') from error
        _TABLE = {'tools': tools, 'modules': modules, 'wrappers': wrappers, 'layers': layers}
    return _TABLE


def program_name(word):
    """The lower-case name of a command word without directories (both separators), quotes and `.exe|.cmd|.bat` (the same reading as `_base`, without the `@version`)."""
    name = str(word).strip('\'"').replace('\\', '/').rsplit('/', 1)[-1].lower()
    return re.sub(r'\.(exe|cmd|bat)$', '', name.strip('\'"'))


def expand_cmd(words):
    """`cmd /c "vstest.console.exe X.dll /Logger:trx"` (the whole command in ONE quoted word): the words of that third word are split in place, so the program is found as usual.
    Narrow on purpose: the first word is `cmd`, the second `/c` or `/k` (any case) and the third contains a space (and is not itself the path of `vstest.console`); anything else is returned unchanged. The inner text is split
    with POSIX quoting and a literal backslash (a Windows command); an open quote leaves the words as they were."""
    words = [str(w) for w in words]
    if len(words) >= 3 and program_name(words[0]) == 'cmd' and words[1].lower() in ('/c', '/k') and re.search(r'\s', words[2].strip()) and program_name(words[2]) != VSTEST_PROGRAM:
        lexer = shlex.shlex(words[2], posix=True)
        lexer.whitespace_split = True
        lexer.commenters = ''
        lexer.escape = ''
        try:
            return words[:2] + list(lexer) + words[3:]
        except ValueError:
            return words
    return words


def _base(word):
    """The lower-case name of a command word without directories (both separators, whatever the system), quotes, `.exe|.cmd|.bat` and `@version` (`jest@29`)."""
    name = str(word).strip('\'"').replace('\\', '/').rsplit('/', 1)[-1].lower()
    name = re.sub(r'\.(exe|cmd|bat)$', '', name.strip('\'"'))
    return re.sub(r'(?<=.)@[^@/]*$', '', name)


def _is_windows():
    return os.name == 'nt'


def _shell_words(text):
    """The words of a shell string with POSIX quoting rules on every system (`'A=1 cmd'`, `"a b"`, `-S'A=1 cmd'` are one word each), so a command is read the same on Windows
    and elsewhere. On Windows a backslash stays literal (`C:\\Program Files\\node.exe`): only quotes group words. Raises `ValueError` on an open quote."""
    lexer = shlex.shlex(text, posix=True)
    lexer.whitespace_split = True
    lexer.commenters = ''
    if _is_windows():
        lexer.escape = ''
    return list(lexer)


def _split(command):
    """The words of a command given as an argv list, a tuple or a shell string; a string that cannot be split (an open quote) gives no words, never an exception."""
    if isinstance(command, (list, tuple)):
        return [str(word) for word in command]
    if isinstance(command, str):
        try:
            return _shell_words(command)
        except ValueError:
            return []
    return []


def _skip_flags(words, boolean, valued, end_at_double_dash=True, stop=None, numeric=False):
    """Index of the first word after the flags of a wrapper, or None when a flag is not known (nothing is guessed)."""
    i = 0
    while i < len(words):
        word = words[i]
        if end_at_double_dash and word == '--':
            return i + 1
        if word == stop:
            return i
        if not word.startswith('-') or word == '-':
            return i
        name = word.split('=', 1)[0]
        if numeric and re.fullmatch(r'-\d+', word):
            i += 1
            continue
        if len(word) > 2 and word[0] == '-' and word[1] != '-' and word[:2] in valued and '=' not in word:
            i += 1   # a short flag with its value attached: `-n10`
            continue
        if name in valued:
            i += 1 if '=' in word else 2
        elif name in boolean and '=' not in word:
            i += 1
        else:
            return None
    return i


def _split_string(rest, spec, boolean, valued):
    """`env -S 'A=1 cmd'` (the optional `split_flags` of a wrapper): the words of `rest` with the value of the flag split like a shell line and the arguments behind
    it appended. `False` when `rest` has no such flag; `None` when the value cannot be split safely (`$` or an open quote): nothing is guessed."""
    flags = set(spec['split_flags'])
    for j, word in enumerate(rest):
        if word == '--':
            return False
        if word in flags:
            value, tail = (rest[j + 1], rest[j + 2:]) if j + 1 < len(rest) else (None, None)
        elif word.startswith('--') and word.split('=', 1)[0] in flags and '=' in word:
            value, tail = word.split('=', 1)[1], rest[j + 1:]
        elif not word.startswith('--') and len(word) > 2 and word[:2] in flags:
            value, tail = word[2:], rest[j + 1:]
        else:
            continue
        skip = _skip_flags(rest[:j], boolean, valued, end_at_double_dash=False)   # the options of the wrapper stand before its assignments and its command
        if skip is None:
            return None   # a flag in front that is not known
        if skip != j:
            return False   # an assignment or the command stands in front: this is a flag of the command, not of the wrapper
        if value is None or '$' in value:
            return None
        try:
            return _shell_words(value) + tail
        except ValueError:
            return None
    return False


def _unwrap_once(argv):
    """The command behind ONE wrapper of the table, or None when argv[0] is not a known wrapper or the wrapper is not understood. The syntax is DATA
    (`data/test_tools.json`); this is its interpreter."""
    table = tool_table()
    spec = table['wrappers'].get(_base(argv[0]))
    if spec is None:
        return None
    rest = [str(w) for w in argv[1:]]
    boolean, valued = spec.get('boolean') or (), spec.get('valued') or ()
    if spec.get('subcommands'):
        if rest[:1] and rest[0] in spec['subcommands']:
            rest = rest[1:]
        elif spec.get('tool_words') and rest and _base(rest[0]) in {word for word, _ in table['tools']}:
            return rest   # `yarn playwright test`: the first word is a tool, not a script
        else:
            return None
    if spec.get('module_flag'):
        skip = _skip_flags(rest, boolean, valued, end_at_double_dash=False, stop=spec['module_flag'])
        if skip is None or rest[skip:skip + 1] != [spec['module_flag']] or skip + 1 >= len(rest):
            return None
        return rest[skip + 1:]
    if spec.get('split_flags'):
        split = _split_string(rest, spec, boolean, valued)
        if split is None:
            return None
        if split is not False:
            while split and spec.get('assignments') and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', split[0]):
                split = split[1:]
            return split or None
    skip = _skip_flags(rest, boolean, valued, numeric=bool(spec.get('numeric_flag')))
    if skip is None:
        return None
    rest = rest[skip:][int(spec.get('positional') or 0):]
    if spec.get('assignments'):
        while rest and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*=.*', rest[0]):
            rest = rest[1:]
    return rest or None


def unwrap_command(command):
    """The argv of the command behind the wrappers of the table (`npx`, `npm exec`, `pnpm exec|dlx`, `yarn`, `timeout`, `env` (also `env -S 'A=1 cmd'`), `time`, `nice`, `systemd-run`,
    `uv|poetry|pdm|pipenv run`, `python -m`), at most `max_layers` of them. `command` is an argv list or a shell string. A wrapper or a flag that is not in the table stops the
    unwrapping (the words so far are returned), and more layers than the limit return the original argv: nothing is guessed."""
    argv = _split(command)
    current = argv
    for _ in range(tool_table()['layers']):
        if not current:
            return argv
        inner = _unwrap_once(current)
        if inner is None:
            return current
        current = inner
    return argv if current and _unwrap_once(current) is not None else current


def _is_host(word):
    """A program that runs `-m MODULE`: `python*`, `py`, `pypy*`, `coverage` (a name as `_base` gives it)."""
    return word.startswith(('python', 'pypy')) or word in ('py', 'coverage')


def detect_tool(command):
    """Name of the tool of a command (`argv` list or shell string), in this order: (1) the first word behind the known wrappers, as a module word, then as a tool
    (`pytest`, `npx playwright test` -> `playwright`, `timeout -k 5 100 cargo test` -> `cargo`); (2) the word after `-m` when a Python host (`python*`, `py`, `pypy*`,
    `coverage`) stands before it (`python -W error -m unittest`); (3) a tool of the table in the first three words; (4) a module word that is also a tool
    (`pytest`) anywhere; else `unknown`. A module that is no tool (`unittest`) matches nowhere else. Public and stable: the one table of the tools
    (`data/test_tools.json`) for every consumer (the adapters, the hook of tests outside test-run)."""
    table = tool_table()
    argv = expand_cmd(_split(command))   # `cmd /c "vstest.console.exe X.dll"`: the one quoted word is split (narrowly, Q4)
    words = [_base(word) for word in argv]
    core = expand_cmd(unwrap_command(argv))
    first = _base(core[0]) if core else None
    if first is not None:
        if first in table['modules']:
            return table['modules'][first]
        for name, tool in table['tools']:
            if first == name:
                return tool
    for i, word in enumerate(words[:-1]):
        if word == '-m' and words[i + 1] in table['modules'] and any(_is_host(before) for before in words[:i]):
            return table['modules'][words[i + 1]]
    for word in words[:3]:
        for name, tool in table['tools']:
            if word == name:
                return tool
    tool_names = {name for name, _ in table['tools']}
    for word in words:
        if word in table['modules'] and word in tool_names:
            return table['modules'][word]
    return 'unknown'
