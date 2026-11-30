#!/usr/bin/env python3
"""PreToolUse hook (Bash): refuses permanent deletion that was probably a mistake.

Guardrail against a slip, not a security boundary: it reads the text of the command, so it does not see what hides in
scripts, variables it cannot resolve or deeper nesting. It never blocks because of its own failure (fail-open).

Also refused, whatever `--mode` (like the attribution ban): a `git push` after a secret scan (`gitleaks`, `leakcheck`) of the same command text with `|`, `;`, `&`
or a newline in between (the scan result would not gate the push; `&&` or a separate command whose result was read does), unless `SKILLSYNC_GUARD_EXCEPT='<reason>'` stands right before the push (this exception is not written to the exception log; a prefix of an outer `bash -c` is not inherited).

Also refused, whatever `--mode`: a writing `glab` command whose text has a line starting with `/word` (a GitLab quick action, run by the server).

Refused (exit 2, the reason and a ready replacement go to stderr, which the model reads):
  rm -r/-R/--recursive (also `command rm`, `\\rm`, `/bin/rm`, `sudo rm`), git clean -f, git worktree remove --force,
  find ... -delete or -exec rm -r, `rmtree` in python -c, PowerShell Remove-Item -Recurse and rd/rmdir /s,
unless every target is under a temporary directory (/tmp, $TMPDIR, $XDG_RUNTIME_DIR, /run/user/<uid>, the session scratchpad;
$SKILLSYNC_GUARD_TMP_ROOTS, a list separated like PATH, replaces them all except the scratchpad; the temp root itself is never deletable, only what is below it),
under a regenerable directory of the project (node_modules, .venv, __pycache__, dist, build, plus --allow entries), or the
command carries a one-time exception that the user approved: `SKILLSYNC_GUARD_EXCEPT='<reason>' <command>`; every exception
is appended to <project>/.skillsync/hook-exceptions.jsonl (time, command, reason, agent).

Windows: the command is read as the Bash tool's shell (Git Bash) reads it: an UNQUOTED backslash path (`rm -rf C:\\work\\x`) loses its backslashes there (it
really removes `C:workx` relative to the cwd), so the hook sees the same relative path and refuses; quote it (`'C:\\work\\x'`) or use `C:/work/x` or
`/c/work/x` (also `/cygdrive/c/...`; mapped to the drive; this assumes Git Bash, whose default mounts make `/c` the drive C:, not WSL or a custom fstab). Doubt means refusal: `\\\\?\\C:\\...`, UNC paths and anything else unresolvable stay refused.

Test commands (180-J2, a second part of the same hook; it only WARNS, never blocks): with `--tests warn` a wide run of the tests of a project outside
`skillsync test-run` (or another wrapper) adds a warning to the context of the model. The classifier is `guard-tests.py` and the table of the tools is
`test-tools.json`, both next to this script (copies written by `skillsync link`); a missing or broken file, an error of the classifier, or anything unexpected
silences ONLY this part: it can never switch the refusal of deletion off (that part runs first and does not depend on it). The text reaches the model together
with the result of the command, i.e. AFTER it ran (documented behaviour of `additionalContext`; whether it arrives is NOT_VERIFIED until measured on a live session).
On Windows the command is read as Git Bash reads it, like for the deletion part. One-time exception: the same `SKILLSYNC_GUARD_EXCEPT='<reason>'` prefix.

Usage (set by `skillsync link`): guard-commands.py [--mode deny|off] [--allow <name-or-path> ...] [--tests warn|off] [--wide-modules N] [--wrapper <prefix> ...] [--subagent-commit warn|deny|off]
[--publish-boundary deny|off] [--delivery pr|direct] [--base <branch>]; stdin = the hook JSON.
Publish boundary (CORE-2100-SEC D2, `--publish-boundary deny`; an entry without it works as before): refused for the main session and for sub-agents, whatever `--mode`,
a forced push on a protected branch (main, master, develop, `--base`) or with --all/--branches/`:`/`*`, --mirror, --prune, deleting a protected branch, pushing tags,
merge (`gh pr merge`, `glab mr merge|accept`, `az repos pr update --status completed|--auto-complete`, merge endpoints of `gh api`/`glab api`, GraphQL mergePullRequest,
`-o merge_request.*`), writes to protected refs (`az repos ref`, contents/commits/files endpoints), release and refs; with `--delivery pr` (also a missing or unknown value)
also a plain push on a protected branch. A target that cannot be resolved (state changed earlier in the command, `push.default=matching`, `remote.<r>.push` or `mirror`,
`-c`/GIT_* that the queries cannot follow, a slow or failing git) is refused in every delivery: an explicit `source:target` resolves it. git is asked only read-only
questions (`config --list`, `for-each-ref`), with one budget of 5 s. The main session may pass with `SKILLSYNC_GUARD_EXCEPT='<reason>'` (logged); the reason of a merge must
quote the command of the user („…” or "…"). The prefix does not help a sub-agent. Its own failure is fail-open, with a message on stderr and in the context of the model.
Commit boundary of a sub-agent (K6, `--subagent-commit`, default off = the behaviour of old entries): a call whose payload has a non-empty string `agent_id` is a sub-agent (the main
session, a falsy or non-string `agent_id` and a lone `agent_type` are not touched; a whitespace-only string is a sub-agent). `deny` refuses (exit 2, "podumysły nie commitują ... zgłoś zmiany orkiestratorowi") git commit|push|tag|merge|rebase|reset|
stash (not `stash list|show`)|restore|clean|cherry-pick|revert|`checkout --`|`checkout .`|`add -A|--all|.`, `gh pr create|merge|edit|close|ready` and every `glab mr` subcommand except `view|show|list|ls|diff`; `warn` only adds `additionalContext`. It does not
depend on `--mode`, `--tests`, `--attribution`, and `SKILLSYNC_GUARD_EXCEPT` does not lift it for a sub-agent.
Known limits of the boundary: scripts (`sh run.sh`), a pipe into a shell, aliases and variables (`$CMD`) hide the command: it is a guardrail against a slip, not a security boundary.
Known limit: `cd` is applied to the commands that follow it even inside `( ... )` groups and after `|`/`&`/`||` (a refusal-safe error only in one direction: such a `cd` may make a later relative path look temporary).
`find ... -delete` whose every -name is a regenerable artifact (*.pyc, *.pyo, __pycache__, .pytest_cache, .mypy_cache, .ruff_cache, .DS_Store, Thumbs.db) and has no -o/!/-not/groups passes.
Always refused when seen (no target check; use the exception): rmtree in `python -c`, xargs rm -r, PowerShell and rd forms.
The wrapper list is open (timeout, nice, env, sudo, xargs, flock, systemd-run, stdbuf ...): an unknown wrapper hides the command.
An exception prefix on `bash -c '...'`/`eval` covers the whole inner text.
Parsing: quotes, heredoc bodies, comments, redirections, `$(...)`/backticks, one level of `bash -c '...'` and `eval`,
wrappers (timeout, nice, env, sudo, xargs, flock, systemd-run ...). Text in arguments (`grep "rm -rf"`, `git commit -m ...`) is not a command.
`env -S` strings are expanded within a work budget (a multiple of the length of the command): a command whose strings are nested in each other beyond it
is NOT read and passes (fail-open), with a warning in the context of the model.
A wrapper that changes the directory (`env -C`, `sudo -D`/`--chd...`, `systemd-run --working-directory`) makes the directory of its command unknown, also
inside `bash -c`: relative targets of a deletion and push targets that need the directory are refused.
"""
import datetime
import json
import os
import re
import shlex
import sys
import tempfile

EXCEPT_VAR = 'SKILLSYNC_GUARD_EXCEPT'
DEFAULT_NAMES = ('node_modules', '.venv', '__pycache__', 'dist', 'build')
MAX_DEPTH = 4
UNKNOWN_DIRECTORY = os.path.join(os.sep, '?unknown-directory')   # behind `env -C` and its kin: no relative target resolves there
KEYWORDS = {'{', '}', '!', 'if', 'then', 'else', 'elif', 'do', 'while', 'until', 'fi', 'done'}
SHELLS = {'bash', 'sh', 'zsh', 'dash', 'ksh'}
RECOVERABLE = {'*.pyc', '*.pyo', '__pycache__', '.pytest_cache', '.mypy_cache', '.ruff_cache', '.DS_Store', 'Thumbs.db'}
SUBST = '\x01'  # placeholder of a command substitution inside a word
ASSIGN = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*=')
GLOB = re.compile(r'[*?\[]')



MSYS_DRIVE = re.compile(r'^/(?:cygdrive/)?([A-Za-z])(?:/|$)')


def msys_to_native(path, windows=None):
    """Git Bash / MSYS form of a Windows drive (`/c/work/x`, `/cygdrive/c/x`) as the drive path the shell means (`C:/work/x`).
    Only on Windows (`windows=None`: `os.name == 'nt'`); every other text, also on other systems, comes back unchanged."""
    if not (os.name == 'nt' if windows is None else windows):
        return path
    match = MSYS_DRIVE.match(path)
    return path if not match else match.group(1).upper() + ':/' + path[match.end():]


def isabs(path):
    """`os.path.isabs` with the meaning of Python <= 3.12 on Windows (the same as `skillsync_workflow.fsutil.isabs`, repeated here
    because the hook is a standalone script): a path rooted with `/` or `\\` but without a drive is absolute, it is the root of the
    current drive (Git Bash may mean its own MSYS root by it: write `C:/...` or `/c/...` in `hooks.delete_allow`). Python 3.13 stopped taking it for absolute, which made the three callers below treat `/data/x` as relative.
    POSIX: no change."""
    if os.path.isabs(path):
        return True
    return os.name == 'nt' and path[:1] in ('/', '\\')


class Cmd:
    def __init__(self, words, assigns, subs):
        self.words = words
        self.assigns = assigns  # [(name, raw value)]
        self.subs = subs  # texts of `$(...)` / backticks found in the words
        self.sep = ''  # the operator that ends the command (`;`, `|`, `&&`, `||`, `&`, newline); '' for the last command and for groups
        self.keyword = False  # a keyword (`then`, `do`, `{` ...) stood before the command: it runs only under a condition or in a group


def _read_word(text, j):
    """A shell word starting at j (after blanks), quotes removed, for redirection targets and heredoc delimiters: `(word, new index)`."""
    n = len(text)
    while j < n and text[j] in ' \t':
        j += 1
    k, out, quote = j, [], None
    while k < n:
        ch = text[k]
        if quote:
            if ch == quote:
                quote = None
            else:
                out.append(ch)
        elif ch == '\\' and k + 1 < n:
            out.append(text[k + 1])
            k += 2
            continue
        elif ch in '\'"':
            quote = ch
        elif ch in ' \t\n;&|()<>':
            break
        else:
            out.append(ch)
        k += 1
    return ''.join(out), k


def _skip_heredocs(text, i, pending):
    """Index after the heredoc bodies that start at line start i (`pending`: `[(delimiter, strip tabs)]`, emptied). Like bash, a line
    `<delimiter>)` also ends the body inside `$(...)`: the index is then that `)`, which closes the substitution."""
    n = len(text)
    while pending:
        delimiter, strip = pending.pop(0)
        while i < n:
            j = text.find('\n', i)
            line = text[i:j if j >= 0 else n]
            body = line.lstrip('\t') if strip else line
            if body == delimiter:
                i = (j + 1) if j >= 0 else n
                break
            if body.startswith(delimiter + ')'):
                pending.clear()
                return i + (len(line) - len(body)) + len(delimiter)
            i = (j + 1) if j >= 0 else n
    return i


def _match_paren(text, i, arith=False):
    """Index of the `)` closing the `(` before position i (text[i-1] == '('); `len(text)` when it is not closed. Quotes, comments, nested
    `$((...))` and heredoc bodies (`<<`, `<<-`, quoted or bare delimiter, several in one line; not `<<<`, not inside arithmetic) are skipped, so a
    quote in a heredoc body does not swallow the rest of the text."""
    depth, n = 1, len(text)
    pending = []
    while i < n:
        c = text[i]
        if c == '\\':
            i += 2
            continue
        if c == '\n':
            i = _skip_heredocs(text, i + 1, pending)
            continue
        if not arith and c == '#' and (i == 0 or text[i - 1] in ' \t\n;&|('):
            j = text.find('\n', i)
            i = j if j >= 0 else n
            continue
        if not arith and text.startswith('<<', i):
            if text.startswith('<<<', i):
                i += 3
                continue
            j = i + 2
            strip = text[j:j + 1] == '-'
            j += 1 if strip else 0
            delimiter, j = _read_word(text, j)
            if delimiter:
                pending.append((delimiter, strip))
            i = j
            continue
        if text.startswith('$((', i) or text.startswith('((', i):
            first = i + 1 if c == '$' else i   # the outer `(` of the arithmetic; its `)` ends it
            i = _match_paren(text, first + 1, True) + 1
            continue
        if c == "'":
            j = text.find("'", i + 1)
            i = (j if j >= 0 else n) + 1
            continue
        if c == '"':
            i += 1
            while i < n and text[i] != '"':
                i += 2 if text[i] == '\\' else 1
            i += 1
            continue
        if c == '(':
            depth += 1
        elif c == ')':
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return n


def parse(text, info=None):
    """Commands of a shell text: `[Cmd]` (words after quote removal; redirections and heredoc bodies dropped). `info` (a dict, optional) gets
    `group: True` when the text has a subshell `( ... )` of its own (not a `(` in quotes, in a heredoc body or in `$(...)`)."""
    commands, words, subs = [], [], []
    cur = None
    pending = []  # heredoc delimiters waiting for their body
    i, n = 0, len(text)

    def end_word():
        nonlocal cur
        if cur is not None:
            words.append(''.join(cur))
            cur = None

    def end_cmd():
        nonlocal words, subs
        end_word()
        if words or subs:
            assigns = []
            while words and ASSIGN.match(words[0]) and not words[0].startswith('='):
                name, _, value = words.pop(0).partition('=')
                assigns.append((name, value))
            popped = []
            while words and words[0] in KEYWORDS:
                popped.append(words.pop(0))
            if words and words[0] == 'function' and '{' in words:
                words = words[words.index('{') + 1:]
                popped.append('{')
            commands.append(Cmd(words, assigns, subs))
            commands[-1].keyword = bool(popped)
            commands[-1].keywords = popped
        words, subs = [], []

    def add(chunk):
        nonlocal cur
        if cur is None:
            cur = []
        cur.append(chunk)

    def read_word_after(j):
        """A word starting at j (for redirection targets and heredoc delimiters); returns (word, new index)."""
        while j < n and text[j] in ' \t':
            j += 1
        k, out, quote = j, [], None
        while k < n:
            ch = text[k]
            if quote:
                if ch == quote:
                    quote = None
                else:
                    out.append(ch)
            elif ch == '\\' and k + 1 < n:
                out.append(text[k + 1])
                k += 2
                continue
            elif ch in '\'"':
                quote = ch
            elif ch in ' \t\n;&|()<>':
                break
            else:
                out.append(ch)
            k += 1
        return ''.join(out), k

    while i < n:
        c = text[i]
        if c in ' \t':
            end_word()
        elif c == '\n':
            before = len(commands)
            end_cmd()
            if len(commands) > before:
                commands[-1].sep = '\n'
            i += 1
            while pending:  # skip the heredoc bodies that start after this line
                delimiter, strip = pending.pop(0)
                while i < n:
                    j = text.find('\n', i)
                    line = text[i:j if j >= 0 else n]
                    i = (j + 1) if j >= 0 else n
                    if (line.lstrip('\t') if strip else line) == delimiter:
                        break
            continue
        elif c == '#' and cur is None:
            j = text.find('\n', i)
            i = j if j >= 0 else n
            continue
        elif c == '\\':
            if i + 1 < n and text[i + 1] == '\n':
                i += 2
                continue
            add(text[i + 1] if i + 1 < n else '')
            i += 2
            continue
        elif c == "'":
            j = text.find("'", i + 1)
            j = j if j >= 0 else n
            add(text[i + 1:j])
            i = j + 1
            continue
        elif c == '"':
            i += 1
            add('')
            while i < n and text[i] != '"':
                ch = text[i]
                if ch == '\\' and i + 1 < n:
                    nxt = text[i + 1]
                    add(nxt if nxt in '"\\$`' else '\\' + nxt)
                    i += 2
                elif ch == '$' and text[i + 1:i + 2] == '(' and text[i + 1:i + 3] != '((':
                    end = _match_paren(text, i + 2)
                    if end >= n and info is not None:
                        info['unclosed'] = True
                    subs.append(text[i + 2:end])
                    add(SUBST + text[i + 2:end].strip() + SUBST)
                    i = end + 1
                elif ch == '`':
                    j = text.find('`', i + 1)
                    j = j if j >= 0 else n
                    subs.append(text[i + 1:j])
                    add(SUBST + text[i + 1:j].strip() + SUBST)
                    i = j + 1
                else:
                    add(ch)
                    i += 1
            i += 1
            continue
        elif c == '$' and text[i + 1:i + 3] == '((':
            end = _match_paren(text, i + 2, True)
            add(text[i:end + 1])
            i = end + 1
            continue
        elif c == '$' and text[i + 1:i + 2] == '(' and text[i + 1:i + 3] != '((':
            end = _match_paren(text, i + 2)
            if end >= n and info is not None:
                info['unclosed'] = True
            subs.append(text[i + 2:end])
            add(SUBST + text[i + 2:end].strip() + SUBST)
            i = end + 1
            continue
        elif c == '`':
            j = text.find('`', i + 1)
            j = j if j >= 0 else n
            subs.append(text[i + 1:j])
            add(SUBST + text[i + 1:j].strip() + SUBST)
            i = j + 1
            continue
        elif c in '<>' or (c == '&' and text[i + 1:i + 2] == '>'):
            # a redirection: `>`, `>>`, `2>`, `&>`, `>&2`, `<`, `<<EOF`, `<<<`; the target is not an argument
            if cur is not None and ''.join(cur).isdigit():
                cur = None
            else:
                end_word()
            j = i
            while j < n and text[j] in '<>&|':
                j += 1
            operator = text[i:j]
            if operator.startswith('<<') and operator != '<<<':
                strip = operator == '<<' and text[j:j + 1] == '-'
                if strip:
                    j += 1
                delimiter, j = read_word_after(j)
                pending.append((delimiter, strip))
            else:
                if text[j:j + 1] == '-' and operator.endswith('&'):
                    j += 1
                _, j = read_word_after(j)
            i = j
            continue
        elif c in ';&|':
            before = len(commands)
            end_cmd()
            start = i
            while i < n and text[i] in ';&|':
                i += 1
            if len(commands) > before:
                commands[-1].sep = text[start:i]
            continue
        elif c == '(' and text[i + 1:i + 2] == '(' and cur is None and not words:
            i = _match_paren(text, i + 1, True) + 1  # an arithmetic command ((...)): its `<<` is not a heredoc
            continue
        elif c in '()':
            end_cmd()
            if info is not None:
                info['group'] = True
        else:
            add(c)
        i += 1
    end_cmd()
    return commands


# `-C dir` / `-D dir` of env and sudo, also attached (`-C../x`) and after flags without a value (`-nD`)
CHDIR_OPTION = re.compile(r'-[ABbEHikKnNPSsv0]*[CD]')


# short options of sudo and doas that take a value
SUDO_VALUE_OPTIONS = 'aCcDgpRrTtUuh'


# the long options of sudo that take a value; sudo accepts every unambiguous abbreviation of them (an ambiguous one makes it run nothing)
SUDO_VALUE_LONG = ('--user', '--group', '--host', '--prompt', '--chdir', '--chroot', '--command-timeout', '--role', '--type', '--close-from', '--other-user')

# The work of reading `env -S` strings of one command, in multiples of the length of its words. Separate strings never add up to more than that length;
# strings nested in each other are read again on every level (quadratic time), so over the budget the command stays unread (fail-open, with a warning).
SPLIT_BUDGET_FACTOR = 8
UNREAD = []   # not empty: a command of this hook call was over the budget
# the pieces of a `-S` string: an escape, a `${NAME}`, a separator, `#`, a quote, a run of other characters, a backslash at the end
ENV_PIECE = re.compile(r'\\.|\$\{[A-Za-z_][A-Za-z0-9_]*\}|[ \t\n\v\f\r#\'"]|[^\\ \t\n\v\f\r#\'"]+|\\', re.DOTALL)
ENV_SEPARATORS = {' ', '\t', '\n', '\v', '\f', '\r', '\\_'}
# every other escaped character stands for itself (`\f`, `\r`, `\v` do not separate the words of a shell, so their letters change no verdict)
ENV_ESCAPES = {'_': ' ', 'n': '\n', 't': '\t'}
# a word made of `${NAME}` only: where the command would start it is skipped (unset, it disappears; set, its value is unknown to the hook anyway)
VARIABLE_WORD = re.compile(r'(?:\$\{[A-Za-z_][A-Za-z0-9_]*\})+')

# The options of the other wrappers by arity, `name: (value, attached, long)`:
#   value    - short letters whose value is the rest of the word, or the next word when the letter ends the word
#   attached - short letters whose value can only be the rest of the word; also the value letters outside the supported list (a documented limit: their
#              separate value is not skipped), so that the text attached to them is never read as further letters
#   long     - long options that take the next word (`--name=value` is one word)
# Every other option is one word without a value.
OPTION_ARITY = {
    'exec': ('a', '', ()),
    'time': ('o', 'f', ('--output',)),
    'env': ('uC', 'aP', ('--unset', '--chdir')),
    'nice': ('n', '', ('--adjustment',)),
    'ionice': ('cnp', 'Pu', ('--class',)),
    'xargs': ('IndPLsEa', 'ileJRS', ('--max-args', '--max-procs', '--delimiter', '--arg-file', '--max-chars')),
    'systemd-run': ('puE', 'MHC', ('--property', '--unit', '--slice', '--setenv', '--description', '--working-directory', '--uid', '--gid')),
}


def _takes_next_word(token, with_value, attached=''):
    """True when the group of short options `token` (`-nu`) takes the next word: the first option that takes a value ends the group, and
    what follows it in the same word is that value (`-uroot`, `-D/srv`). A letter of `attached` ends the group without taking a word."""
    for k, flag in enumerate(token[1:], 1):
        if flag in with_value:
            return k == len(token) - 1
        if flag in attached:
            break
    return False


def _option_words(token, name):
    """How many words (1 or 2) the option `token` of the wrapper `name` takes."""
    value, attached, long = OPTION_ARITY.get(name, ('', '', ()))
    if token.startswith('--'):
        return 2 if token in long else 1
    return 2 if _takes_next_word(token, value, attached) else 1


def _skip_options(words, name):
    """`words` after the leading options of the wrapper `name` (`--` ends them)."""
    while words and words[0].startswith('-'):
        if words[0] == '--':
            return words[1:]
        words = words[_option_words(words[0], name):]
    return words


def _changes_directory(wrapper):
    """True when the words taken off in front of a command change its directory: `env -C dir`, `sudo -D dir` (also `--chd`, sudo's shortest `--chdir`),
    `systemd-run --working-directory=dir`."""
    return any(CHDIR_OPTION.match(word) or word.startswith(('--chd', '--working-directory')) for word in wrapper)


def _split_string(token, following):
    """`(text, words used)` when the option `token` of `env` is `-S`/`--split-string` and its text is there (attached or in `following`), else None."""
    if token.startswith('--'):
        key, equals, text = token.partition('=')
        if key != '--split-string':
            return None
        if equals:
            return text, 1
    else:
        value, attached, _ = OPTION_ARITY['env']
        for k, flag in enumerate(token[1:], 1):
            if flag == 'S':
                break
            if flag in value or flag in attached:   # `-uS`: the S is the value of -u
                return None
        else:
            return None
        if k < len(token) - 1:
            return token[k + 1:], 1
    return (following[0], 2) if following else None


def _env_words(text):
    """The words of a `-S` string as `env` reads it: `#` starting a word (also after unset variables only, which add nothing) and `\\c` end the string,
    `\\_` separates words (in double quotes: a space), single quotes keep every escape but `\\'` and `\\\\`. `${NAME}` stays as it is (see
    `VARIABLE_WORD`)."""
    words, word, quote = [], None, ''
    bare = True   # the current word holds nothing but unset variables: `env` has not started it yet
    for piece in ENV_PIECE.findall(text):
        if not quote:
            if piece == '\\c' or (piece == '#' and bare):
                break
            if piece in ENV_SEPARATORS:
                if word is not None:
                    words.append(''.join(word))
                word, bare = None, True
                continue
            word = [] if word is None else word
            bare = bare and piece.startswith('${') and piece[2:-1] not in os.environ
            if piece in ('\'', '"'):
                quote = piece
                continue
        elif piece == quote:
            quote = ''
            continue
        if len(piece) == 2 and piece[0] == '\\' and (quote != "'" or piece[1] in "\\'"):
            piece = ENV_ESCAPES.get(piece[1], piece[1])
        word.append(piece)
    if word is not None:
        words.append(''.join(word))
    return words


def strip_wrappers(words, assigns, stripped=None):
    """`(argv, assigns, from_stdin)` after the transparent wrappers; argv[0] is the command that really runs. `stripped` (a list, optional) gets the
    words taken off in front of it, also those that came out of an `env -S` string."""
    assigns = list(assigns)
    stripped = [] if stripped is None else stripped
    from_stdin = False
    budget = SPLIT_BUDGET_FACTOR * sum(map(len, words))   # characters of `env -S` strings still to be read
    for _ in range(12):
        while words and ASSIGN.match(words[0]):
            name, _, value = words.pop(0).partition('=')
            assigns.append((name, value))
        if not words:
            break
        name = os.path.basename(words[0])
        rest = words[1:]
        before = words   # what a branch takes off is the front of this list
        if name in ('command', 'builtin', 'exec', 'nohup', 'setsid', 'time', 'noglob'):
            words = _skip_options(rest, name) if name in ('command', 'exec', 'setsid', 'time') else rest
        elif name in ('sudo', 'doas'):
            words = rest
            while words and words[0].startswith('-') and words[0] != '--':
                token = words[0]
                if token.startswith('--'):
                    takes = any(option.startswith(token) for option in SUDO_VALUE_LONG)   # never true for `--name=value`
                else:
                    takes = _takes_next_word(token, SUDO_VALUE_OPTIONS)
                words = words[2:] if takes else words[1:]
            if words[:1] == ['--']:
                words = words[1:]
        elif name == 'env':
            words = rest
            while words and (words[0].startswith('-') or ASSIGN.match(words[0]) or VARIABLE_WORD.fullmatch(words[0])):
                token = words[0]
                if ASSIGN.match(token):
                    key, _, value = token.partition('=')
                    assigns.append((key, value))
                    words = words[1:]
                elif VARIABLE_WORD.fullmatch(token):
                    words = words[1:]
                elif token == '--':
                    words = words[1:]
                    break
                else:
                    split = _split_string(token, words[1:2])
                    if split is None:
                        words = words[_option_words(token, name):]
                        continue
                    text, used = split
                    budget -= len(text)
                    if budget < 0:
                        UNREAD.append(True)
                        return [], assigns, from_stdin
                    stripped += before[:len(before) - len(words)]
                    words = before = _env_words(text) + words[used:]   # `env` reads options and assignments in the split string as well
        elif name in ('nice', 'ionice'):
            words = _skip_options(rest, name)
        elif name == 'timeout':
            words = rest
            while words and words[0].startswith('-'):
                words = words[2:] if words[0] in ('-s', '-k', '--signal', '--kill-after') else words[1:]
            words = words[1:]  # the duration
        elif name == 'stdbuf':
            words = rest
            while words and words[0].startswith('-'):
                words = words[2:] if words[0] in ('-i', '-o', '-e', '--input', '--output', '--error') else words[1:]
        elif name == 'xargs':
            from_stdin = True
            words = _skip_options(rest, name)
        elif name == 'flock':
            words, command = rest, None
            while words and words[0].startswith('-'):
                if words[0] in ('-c', '--command') and len(words) > 1:
                    command, words = words[1], words[2:]
                else:
                    words = words[2:] if words[0] in ('-w', '-E', '--timeout', '--wait', '--conflict-exit-code') else words[1:]
            words = words[1:]  # the lock file
            while words and words[0] in ('-c', '--command') and len(words) > 1:
                command, words = words[1], words[2:]
            if command is not None:
                return ['sh', '-c', command], assigns, from_stdin
        elif name == 'systemd-run':
            words = _skip_options(rest, name)
        else:
            break
        stripped += before[:len(before) - len(words)]
    return words, assigns, from_stdin


def _flags(args):
    """`(short flag letters, long flags, operands)` of an argv tail (stops flag parsing at `--`)."""
    shorts, longs, operands, flags_over = set(), set(), [], False
    for arg in args:
        if flags_over or not arg.startswith('-') or arg == '-':
            operands.append(arg)
        elif arg == '--':
            flags_over = True
        elif arg.startswith('--'):
            longs.add(arg.split('=', 1)[0])
        else:
            shorts.update(arg[1:])
    return shorts, longs, operands


def brace_expand(word, limit=64):
    """`a{b,c}d` -> [abd, acd] (nested, bounded); a word without a top-level `{x,y}` is returned as it is."""
    depth, start, commas = 0, -1, []
    for index, ch in enumerate(word):
        if ch == '{':
            if depth == 0:
                start, commas = index, []
            depth += 1
        elif ch == ',' and depth == 1:
            commas.append(index)
        elif ch == '}' and depth > 0:
            depth -= 1
            if depth == 0 and commas:
                pieces, last = [], start + 1
                for comma in commas + [index]:
                    pieces.append(word[last:comma])
                    last = comma + 1
                out = []
                for piece in pieces:
                    out += brace_expand(word[:start] + piece + word[index + 1:], limit)
                    if len(out) > limit:
                        return out[:limit]
                return out
    return [word]


class Guard:
    def __init__(self, cwd, scratchpad, allow, environ):
        self.cwd = os.path.realpath(cwd or os.getcwd())
        self.env = dict(environ)
        self.vars = {}
        self.safe = set()  # variables assigned from mktemp
        self.moved = set()  # ids of the words of findings with a target that an unknown directory leaves unresolved
        self.root = self.project_root(self.cwd)
        if self.env.get('SKILLSYNC_GUARD_TMP_ROOTS'):  # override of the default temporary roots (tests, unusual machines)
            roots = self.env['SKILLSYNC_GUARD_TMP_ROOTS'].split(os.pathsep)
        else:
            roots = ['/tmp', '/var/tmp', tempfile.gettempdir(), self.env.get('TMPDIR'), self.env.get('XDG_RUNTIME_DIR')]
            if hasattr(os, 'getuid'):
                roots.append('/run/user/%d' % os.getuid())
        # (root, exact): the temp roots themselves are not deletable; the scratchpad and absolute allow entries are
        self.tmp_roots = [(os.path.realpath(msys_to_native(r)), False) for r in roots if r]
        if scratchpad and isinstance(scratchpad, str):
            self.tmp_roots.append((os.path.realpath(msys_to_native(scratchpad)), True))
        self.names, self.paths = set(DEFAULT_NAMES), []
        for entry in allow:
            if isabs(msys_to_native(entry)):
                self.tmp_roots.append((os.path.realpath(msys_to_native(entry)), True))
            elif '/' in entry.strip('/'):
                self.paths.append(entry.strip('/'))
            else:
                self.names.add(entry.strip('/'))

    @staticmethod
    def project_root(start):
        path = start
        while True:
            if os.path.exists(os.path.join(path, '.git')):
                return path
            parent = os.path.dirname(path)
            if parent == path:
                return start
            path = parent

    def expand(self, word, base=None):
        """The path a word stands for, or None when it cannot be resolved (variable, substitution)."""
        if SUBST in word:
            inner = word.split(SUBST)
            # `$(mktemp ...)` (optionally followed by a suffix) is a fresh temporary path
            if len(inner) == 3 and inner[0] == '' and inner[1].split()[:1] == ['mktemp']:
                if '..' in inner[2].split('/'):
                    return None
                return os.path.join(tempfile.gettempdir(), 'mktemp-' + (inner[2] or '').lstrip('/'))
            if len(inner) == 3 and inner[1] == 'pwd':
                return self.cwd + inner[2]
            return None
        if word.startswith('~'):
            home = self.env.get('HOME') or os.path.expanduser('~')
            word = home + word[1:] if word == '~' or word.startswith('~/') else None
            if word is None:
                return None

        def var(match):
            name = match.group(1) or match.group(2)
            if name in self.vars:
                return self.vars[name]
            if name in self.safe:
                return os.path.join(tempfile.gettempdir(), 'mktemp-var')
            return self.env.get(name) if name in self.env else '\x02'
        word = word.replace('$$', '1')
        word = re.sub(r'\$\{([A-Za-z_][A-Za-z0-9_]*)\}|\$([A-Za-z_][A-Za-z0-9_]*)', var, word)
        if '\x02' in word or '$' in word:
            return None
        return word

    def resolve(self, word, base=None):
        """Absolute normalised path of a target (glob tails cut), or None when unresolvable."""
        path = self.expand(word)
        if path is None:
            return None
        path = msys_to_native(path)
        match = GLOB.search(path)
        if match:
            if '..' in path[match.start():].split('/'):
                return None  # a glob followed by `..` can reach anything
            path = path[:match.start()]
            path = path if path.endswith('/') or not path else os.path.dirname(path) or '.'
        path = path or '.'
        if not isabs(path):
            if (base or self.cwd) == UNKNOWN_DIRECTORY:
                return None
            path = os.path.join(base or self.cwd, path)
        return os.path.realpath(path)

    def target_ok(self, word):
        """A target is fine when its (glob-cut) path is allowed, or when the part before a glob inside a name (`/tmp/foo-*`)
        is a strict child of a temporary root (for project directories the cut path decides: `build*` is not `build`)."""
        path = self.resolve(word)
        if self.allowed(path):
            return True
        expanded = self.expand(word)
        match = GLOB.search(expanded) if expanded else None
        if path is None or not match or '..' in expanded[match.start():].split('/'):
            return False
        prefix = msys_to_native(expanded[:match.start()])
        if not prefix or prefix.endswith('/'):
            return False
        full = os.path.realpath(prefix if isabs(prefix) else os.path.join(self.cwd, prefix))
        return any(self.under(full, root, exact) for root, exact in self.tmp_roots)

    def allowed(self, path):
        if path is None:
            return False
        for root, exact in self.tmp_roots:
            if self.under(path, root, exact):
                return True
        if not self.under(path, self.root, False):
            return False
        relative = os.path.relpath(path, self.root).split(os.sep)
        if any(part in self.names for part in relative):
            return True
        joined = '/'.join(relative)
        return any(joined == p or joined.startswith(p + '/') for p in self.paths)

    @staticmethod
    def under(path, root, exact):
        try:
            if os.path.commonpath([path, root]) != root:
                return False
        except ValueError:  # another drive (Windows) or a mix of absolute and relative
            return False
        return exact or path != root

    def note_assignments(self, cmd, assigns):
        """Remember `NAME=value` of an assignment-only command (also `NAME=$(mktemp ...)`)."""
        for name, value in assigns:
            expanded = self.expand(value)
            if expanded is not None and SUBST not in value:
                self.vars[name] = expanded
                self.safe.discard(name)
            elif SUBST in value and value.split(SUBST)[1].split()[:1] == ['mktemp']:
                self.safe.add(name)
                self.vars.pop(name, None)
            else:
                self.vars.pop(name, None)
                self.safe.discard(name)

    @staticmethod
    def expand_targets(targets):
        out = []
        for target in targets:
            out += brace_expand(target)
        return out

    def classify(self, cmd, depth=0):
        """Findings of one parsed command: `[(kind, words, targets, hint)]` plus the exception reason (or None)."""
        found = []
        wrapper = []
        words, assigns, from_stdin = strip_wrappers(list(cmd.words), cmd.assigns, wrapper)
        if _changes_directory(wrapper):
            self.cwd = UNKNOWN_DIRECTORY   # for this command only: `walk` puts the directory back
        if not words:
            self.note_assignments(cmd, assigns)
            return found, None
        name = os.path.basename(words[0])
        low = name.lower()
        args = words[1:]
        reason = None
        for key, value in assigns:
            if key == EXCEPT_VAR and value.strip():
                reason = value.strip()
        if name == 'cd':
            target = self.resolve(args[0]) if args and args[0] != '-' else None
            if target:
                self.cwd = target
            return found, None
        if name in ('export', 'local', 'declare', 'readonly', 'typeset'):
            self.note_assignments(cmd, [tuple(a.partition('=')[::2]) for a in args if ASSIGN.match(a)])
            return found, None
        low_name = name.lower()
        if low_name in ('powershell', 'pwsh', 'powershell.exe', 'pwsh.exe') and depth < MAX_DEPTH:
            for k, arg in enumerate(args):
                if arg.lower() in ('-c', '-command') and k + 1 < len(args):
                    return self.walk(' '.join(args[k + 1:]), depth + 1, reason), reason
        if low_name in ('cmd', 'cmd.exe') and depth < MAX_DEPTH:
            for k, arg in enumerate(args):
                if arg.lower() in ('/c', '/k') and k + 1 < len(args):
                    return self.walk(' '.join(args[k + 1:]), depth + 1, reason), reason
        if name in SHELLS and depth < MAX_DEPTH:
            for k, arg in enumerate(args):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg[1:] and k + 1 < len(args):
                    saved, self.cwd = self.cwd, self.cwd
                    inner = self.walk(args[k + 1], depth + 1, reason)
                    self.cwd = saved
                    return inner, reason
        if name == 'eval' and depth < MAX_DEPTH:
            return self.walk(' '.join(args), depth + 1, reason), reason
        if name == 'rm':
            shorts, longs, operands = _flags(args)
            if shorts & {'r', 'R'} or any(flag.startswith('--rec') for flag in longs):
                found.append(('rm', words, operands, from_stdin))
        elif name == 'git':
            found += self.git(words, args)
        elif name == 'find':
            found += self.find(words, args)
        elif name in ('python', 'python3', 'py') or re.fullmatch(r'python3(\.\d+)?', name):
            if args[:1] == ['-c'] and len(args) > 1 and 'rmtree' in args[1]:
                found.append(('rmtree', words, [], False))
        elif low in ('remove-item', 'ri'):
            if any(a.lower() == '-r' or (len(a) >= 4 and '-recurse'.startswith(a.lower())) for a in args):
                found.append(('powershell', words, [a for a in args if not a.startswith('-')], False))
        elif low in ('rd', 'rmdir'):
            if any(a.lower() == '/s' for a in args):
                found.append(('windows-rd', words, [a for a in args if not a.startswith('/')], False))
        # judge the targets: only what is NOT allowed is a finding
        bad = []
        for kind, fwords, targets, stdin in found:
            if kind in ('rmtree', 'powershell', 'windows-rd') or stdin:
                bad.append((kind, fwords, targets, stdin))
            elif targets and any(not self.target_ok(t) for t in self.expand_targets(targets)):
                bad.append((kind, fwords, targets, stdin))
        if self.cwd == UNKNOWN_DIRECTORY:   # text only, no resolving: nothing here may fail and so open the hook
            self.moved.update(id(fwords) for _, fwords, targets, stdin in bad if stdin or any(t == UNKNOWN_DIRECTORY or not isabs(t) for t in targets))
        return bad, reason

    def git(self, words, args):
        base = self.cwd
        i = 0
        while i < len(args):
            a = args[i]
            if a == '-C' and i + 1 < len(args):
                base = self.resolve(args[i + 1]) or base
                i += 2
            elif a in ('-c', '--git-dir', '--work-tree', '--namespace') and i + 1 < len(args):
                i += 2
            elif a.startswith('-'):
                i += 1
            else:
                break
        rest = args[i:]
        if not rest:
            return []
        sub, tail = rest[0], rest[1:]
        kept, skip = [], False
        for token in tail:  # the value of -e/--exclude is a pattern, not a target
            if skip:
                skip = False
            elif token in ('-e', '--exclude'):
                skip = True
            else:
                kept.append(token)
        shorts, longs, operands = _flags(kept)
        if sub == 'clean' and ('f' in shorts or '--force' in longs) and not ('n' in shorts or '--dry-run' in longs):
            where = [self.resolve(o, base) or o for o in operands] or [base]
            return [('git-clean', words, where, False)]
        if sub == 'worktree' and tail[:1] == ['remove']:
            shorts, longs, operands = _flags(tail[1:])
            if 'f' in shorts or '--force' in longs:
                return [('worktree-force', words, [self.resolve(o, base) or o for o in operands], False)]
        return []

    def find(self, words, args):
        while args and (args[0] in ('-H', '-L', '-P') or args[0].startswith('-O')):
            args = args[1:]
        if args[:1] == ['-D']:
            args = args[2:]
        roots = []
        for a in args:
            if a.startswith('-') or a in ('(', ')', '!'):
                break
            roots.append(a)
        text = ' '.join(args)
        deleting = '-delete' in args
        if '-exec' in args or '-execdir' in args:
            for k, a in enumerate(args):
                if a in ('-exec', '-execdir') and os.path.basename(args[k + 1:k + 2][0] if args[k + 1:k + 2] else '') == 'rm':
                    shorts, longs, _ = _flags(args[k + 2:])
                    deleting = deleting or bool(shorts & {'r', 'R'}) or '--recursive' in longs
        if deleting and not ('-exec' in args or '-execdir' in args) and self.only_artifacts(args):
            return []  # the everyday cleanup of regenerable files (`find . -name '*.pyc' -delete`)
        if deleting:
            return [('find-delete', words, roots or ['.'], False)]
        return []

    @staticmethod
    def only_artifacts(args):
        """True when every name test of a `find ... -delete` is a regenerable artifact and nothing can widen the match."""
        if any(a in ('-o', '-or', '!', '-not', '(', ')') for a in args):
            return False
        names = [args[k + 1] for k, a in enumerate(args[:-1]) if a in ('-name', '-iname')]
        return bool(names) and all(name in RECOVERABLE for name in names)

    def walk(self, text, depth=0, inherited=None):
        """`[(kind, words, targets, from_stdin, exception reason or None)]`: the exception of a command covers only that command."""
        findings = []
        for cmd in parse(text):
            for sub in cmd.subs:
                if depth < MAX_DEPTH:
                    saved = self.cwd  # a `cd` inside a substitution does not change the directory of the rest
                    findings += self.walk(sub, depth + 1, inherited)
                    self.cwd = saved
            here = self.cwd
            found, own = self.classify(cmd, depth)
            if self.cwd == UNKNOWN_DIRECTORY:
                self.cwd = here
            findings += [item if len(item) == 5 else item + (own or inherited,) for item in found]
        return findings


HINTS = {
    'rm': 'trash -- {targets}',
    'git-clean': 'git clean -n  (podglad; potem usun do kosza konkretne pliki: trash -- <sciezki>)',
    'worktree-force': 'git worktree remove {targets}  (bez --force; gdy brudny, zglos uzytkownikowi)',
    'find-delete': 'find {targets} <te same warunki> -print  (podglad; potem trash -- <sciezki>)',
    'rmtree': 'trash -- <sciezka>  (zamiast rmtree w python -c)',
    'powershell': 'usun do kosza (SendToRecycleBin), nie Remove-Item -Recurse',
    'windows-rd': 'usun do kosza (SendToRecycleBin), nie rd /s',
}


def message(findings, agent, moved=False):
    kind, words, targets, from_stdin = findings[0][:4]
    shown = (shlex.join(words) if all(isinstance(w, str) for w in words) else ' '.join(map(str, words))).replace(SUBST, '`')
    # a glob stays unquoted (quotes would switch the expansion off); the other targets are quoted for the shell
    quoted = ' '.join(t if (GLOB.search(t) and re.fullmatch(r'[\w@%+=:,./*?\[\]-]+', t)) else shlex.quote(t) for t in targets) if targets else '<sciezki>'
    hint = HINTS.get(kind, 'trash -- <sciezki>').format(targets=quoted)
    if moved:   # a ready replacement with a relative path would act in another directory
        hint = ('katalog za opakowaniem (env -C, sudo -D, --working-directory) jest dla haka nieznany: podaj sciezke bezwzgledna albo uzyj '
                '`cd <katalog> && <komenda>` bez tej opcji opakowania.')
    lines = [
        'Zablokowano trwale usuniecie (skillsync guard-commands): ' + shown[:300],
        'Zamiast tego: ' + hint,
        'Wyjatek: tylko za zgoda uzytkownika w oknie wyboru (AskUserQuestion). Po zgodzie powtorz komende z prefiksem '
        + EXCEPT_VAR + "='<powod>' <komenda>; slad trafia do .skillsync/hook-exceptions.jsonl.",
    ]
    if agent:
        lines.append('Jestes podumyslem: nie ponawiaj, zglos to sesji glownej (ona pyta uzytkownika).')
    if len(findings) > 1:
        lines.append('Wiecej niz jedno trafienie w tej komendzie (%d); pierwsze pokazano.' % len(findings))
    return '\n'.join(lines)


def command_words(text, depth=0, inherited=None):
    """`[(words, exception reason or None)]` of every command of the text, also of `$(...)` and one level of `bash -c '...'`/`eval` (the same parser as the deletion
    part). The words are the RAW words of a command (the wrappers are for the classifier to read: `flock ... systemd-run ...` must stay a wrapper)."""
    out = []
    for cmd in parse(text):
        for sub in cmd.subs:
            if depth < MAX_DEPTH:
                out += command_words(sub, depth + 1, inherited)
        words = list(cmd.words)
        reason = inherited
        for key, value in cmd.assigns:
            if key == EXCEPT_VAR and value.strip():
                reason = value.strip()
        if not words:
            continue
        name = os.path.basename(words[0])
        if name in SHELLS and depth < MAX_DEPTH:
            inner = [k for k, arg in enumerate(words[1:], 1) if arg.startswith('-') and not arg.startswith('--') and 'c' in arg[1:] and k + 1 < len(words)]
            if inner:
                out += command_words(words[inner[0] + 1], depth + 1, reason)
                continue
        if name == 'eval' and depth < MAX_DEPTH:
            out += command_words(' '.join(words[1:]), depth + 1, reason)
            continue
        low = name.lower()
        if low in ('powershell', 'pwsh', 'powershell.exe', 'pwsh.exe') and depth < MAX_DEPTH:
            inner = [k for k, arg in enumerate(words[1:], 1) if arg.lower() in ('-c', '-command') and k + 1 < len(words)]
            if inner:
                out += command_words(' '.join(words[inner[0] + 1:]), depth + 1, reason)
                continue
        if low in ('cmd', 'cmd.exe') and depth < MAX_DEPTH:
            inner = [k for k, arg in enumerate(words[1:], 1) if arg.lower() in ('/c', '/k') and k + 1 < len(words)]
            if inner:
                out += command_words(' '.join(words[inner[0] + 1:]), depth + 1, reason)
                continue
        out.append((words, reason))
    return out


def load_test_part(wide_modules, wrappers):
    """`(classifier module, table)` of the test commands part, or `None` when its files are missing or unusable: this part then stays silent."""
    import importlib.util
    here = os.path.dirname(os.path.abspath(__file__))
    saved = sys.dont_write_bytecode
    sys.dont_write_bytecode = True   # the hook directory must not collect a __pycache__ (it is not ignored in every project)
    try:
        spec = importlib.util.spec_from_file_location('guard_tests', os.path.join(here, 'guard-tests.py'))
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        table = module.load_table(os.path.join(here, 'test-tools.json'))
    except BaseException:  # noqa: BLE001 - any failure of the classifier files (even a SystemExit) silences the test part only
        return None
    finally:
        sys.dont_write_bytecode = saved
    return (module, table) if table else None


def test_warning(command, payload, wide_modules, wrappers):
    """`(text or None, [(reason)] exceptions used)`: the warning for the wide test runs of a command, or None. Never raises."""
    try:
        loaded = load_test_part(wide_modules, wrappers)
        if loaded is None:
            return None, []
        module, table = loaded
        known = [word for word, _ in table['tools']] + list(table['modules']) + ['make', 'pnpm', 'yarn']
        if not any(word in command for word in known):
            return None, []   # no word of any tool anywhere in the text: nothing to classify (the cheap filter of the spec)
        extra = []
        for item in wrappers:
            try:
                extra.append(tuple(shlex.split(item)))
            except ValueError:
                extra.append(tuple(item.split()))   # an open quote in a prefix: its words as they stand, the rest of the part keeps working
        warned, excused = [], []
        for words, reason in command_words(command):
            verdict = module.classify(words, table, wide_modules, extra)
            if verdict['verdict'] != 'wide':
                continue
            if reason:
                excused.append(reason)
                continue
            warned.append((' '.join(str(w) for w in words)[:300], verdict))
        if not warned:
            return None, excused
        root = Guard.project_root(os.path.realpath(payload.get('cwd') or os.getcwd()))
        text = module.warning_text(warned[0][0], warned[0][1], root.replace('\\', '/'))
        if len(warned) > 1:
            text += ' The command holds %d wide test runs; the first is shown.' % len(warned)
        if payload.get('agent_id'):
            text += ' This message concerns a sub-agent: the main session reports an exception.'
        return text, excused
    except Exception:  # noqa: BLE001 - the test part never takes the hook down
        return None, []


def emit_warning(text, strategy='context'):
    """THE ONE PLACE where the strategy of delivering the warning is chosen. `context`: `hookSpecificOutput.additionalContext` on stdout, exit 0, no
    `permissionDecision` and no `updatedInput` (documented: added to the context of the model next to the result of the tool; whether the model sees it without a
    permission decision is NOT_VERIFIED). Another strategy (after the live measurement) is one more branch here, the classifier does not change."""
    if strategy == 'context':
        print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'additionalContext': text[:9000]}}))
        return True
    return False


def log_exception(root, payload, command, reason, findings):
    path = os.path.join(root, '.skillsync', 'hook-exceptions.jsonl')
    record = {'time': datetime.datetime.now().astimezone().isoformat(timespec='seconds'), 'command': command[:500], 'reason': reason[:300],
              'kind': [f[0] for f in findings], 'agent_id': payload.get('agent_id'), 'session_id': payload.get('session_id'),
              'cwd': payload.get('cwd')}
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, 'a', encoding='utf-8', newline='\n') as handle:
            handle.write(json.dumps(record) + '\n')
    except Exception as error:
        print('guard-commands: nie udalo sie zapisac sladu wyjatku: %s' % error, file=sys.stderr)


ATTRIBUTION_DATA = 'attribution-patterns.json'
WRITER_TOOLS = {'gh', 'glab', 'az', 'tea', 'hub', 'acli', 'jira'}
WRITER_VERBS = {'create', 'edit', 'update', 'comment', 'review', 'add', 'new', 'set', 'post', 'reply', 'merge', 'accept', 'close', 'reopen', 'submit', 'note', 'transition', 'assign'}
GIT_WRITERS = {'commit', 'tag', 'merge', 'notes', 'revert', 'cherry-pick'}
GIT_VALUE_FLAGS = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--super-prefix'}
API_FIELD_FLAGS = {'-f', '-F', '--field', '--raw-field', '--input', '-d', '--data'}
FILE_FLAGS = {'-F', '--file', '--body-file', '--description-file', '-f', '--input'}
FILE_LIMIT = 65536
HERESTRING = re.compile(r"<<<[ \t]*(\"(?:[^\"\\\\]|\\\\.)*\"|'[^']*'|[^\s;&|)]+)")
ASSIGN_VALUE = re.compile(r"(?:^|[\s;&|(])[A-Za-z_][A-Za-z0-9_]*=(\"(?:[^\"\\\\]|\\\\.)*\"|'[^']*')")
PROCESS_SUBST = re.compile(r"<\((.*?)\)", re.DOTALL)
READERS = {'cat', 'tac', 'type', 'head', 'tail', 'less', 'more'}
PRINTERS = {'echo', 'printf'}
HEREDOC = re.compile(r"<<-?[ \t]*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def load_attribution(script_dir=None):
    """`[(id, class, compiled)]` of the enforced patterns of `attribution-patterns.json` next to this script; `[]` when the file is missing or
    unusable (fail-open: only this part goes silent, `skillsync doctor` reports the missing file)."""
    path = os.path.join(script_dir or os.path.dirname(os.path.abspath(__file__)), ATTRIBUTION_DATA)
    try:
        with open(path, encoding='utf-8') as handle:
            data = json.load(handle)
        flags = {'ignorecase': re.IGNORECASE, 'multiline': re.MULTILINE}
        rules = []
        for entry in data.get('patterns') or []:
            if entry.get('class') in (data.get('enforce') or []):
                bits = 0
                for flag in entry.get('flags') or []:
                    bits |= flags.get(flag, 0)
                rules.append((entry['id'], entry['class'], re.compile(entry['regex'], bits)))
        return rules
    except Exception:  # noqa: BLE001 - fail-open
        return []


def heredoc_bodies(text):
    """Bodies of the here-documents of a shell text (the parser drops them)."""
    bodies, lines, i = [], text.split('\n'), 0
    while i < len(lines):
        for match in HEREDOC.finditer(lines[i]):
            delim, body = match.group(2), []
            j = i + 1
            while j < len(lines) and lines[j].strip() != delim:
                body.append(lines[j])
                j += 1
            bodies.append('\n'.join(body))
        i += 1
    return bodies


def writer_words(words):
    """The words of a command that WRITES text somewhere visible (commit, tag, PR/issue/work item create/edit/comment ...), else `None`.
    Reading commands (`git log --grep`, `gh pr list --search`) are not writers: they may quote a phrase."""
    for index, word in enumerate(words[:8]):
        name = os.path.basename(word).lower()
        if name.endswith('.exe'):
            name = name[:-4]
        rest = words[index + 1:]
        if name == 'git':
            k = 0
            while k < len(rest) and rest[k].startswith('-'):
                k += 2 if rest[k] in GIT_VALUE_FLAGS else 1
            if k < len(rest) and rest[k] in GIT_WRITERS:
                return rest[k:]
            return None
        if name in WRITER_TOOLS:
            if name == 'gh' and rest[:1] == ['api']:
                return rest if any(arg in API_FIELD_FLAGS or arg.split('=')[0] in API_FIELD_FLAGS for arg in rest) else None
            return rest if any(arg in WRITER_VERBS for arg in rest[:5]) else None
    return None


def word_variants(word):
    """The text forms of one argument that a rule anchored at a line start must see: the word, its `\\n` read as a line break (`$'a\\nb'`), the part after
    `--option=` and the text glued to `-m` (`-mTEXT`)."""
    forms = [word]
    if word.startswith('-') and '=' in word:
        forms.append(word.split('=', 1)[1])
    if word.startswith('-') and not word.startswith('--') and len(word) > 2 and not word[2:3].isspace():
        forms.append(word[2:])
    return forms + [form.replace('\\n', '\n') for form in forms if '\\n' in form]


def _join_dir(base, target):
    if os.name == 'nt':
        target = msys_to_native(target)
    if target.startswith('~'):
        target = os.path.expanduser(target)
    return target if isabs(target) else os.path.join(base, target)


def attribution_findings(command, cwd, rules):
    """`[(pattern id, class, line)]` found in the text that the command writes: the words of its writer commands (also `--option=TEXT`, `-mTEXT`, `$'..\\n..'`),
    the files named by `-F`/`--file`/`--body-file` (read from the directory that `cd` and `git -C` give, MSYS paths mapped on Windows; up to 64 KiB) and,
    when some writer is present, the here-document bodies of the command. A writer that reads its text from the standard input (`-F -`, `--body-file -`)
    also scans the words of the other commands of the text (`printf ... | git commit -F -`). Text built in variables is not visible."""
    found, texts, writers, files = [], [], 0, []
    stdin_reader, others = False, []
    here = cwd or os.getcwd()
    for words, _ in command_words(command):
        if words and os.path.basename(words[0]) == 'cd' and len(words) > 1:
            here = _join_dir(here, words[1])
            continue
        rest = writer_words(words)
        if rest is None:
            others.append(words)
            continue
        writers += 1
        base = here
        for k, arg in enumerate(words[:-1]):
            if arg == '-C' and 'git' in [os.path.basename(w) for w in words[:k + 1]]:
                base = _join_dir(base, words[k + 1])
        for word in rest:
            texts.extend(word_variants(word))
            if word.startswith('@') and len(word) > 1:   # `az ... --description @file`
                files.append(_join_dir(base, word[1:]))
        for arg in rest:   # `gh api -F body=@file`
            if '=@' in arg:
                files.append(_join_dir(base, arg.split('=@', 1)[1]))
        for k, arg in enumerate(rest):
            target = rest[k + 1] if k + 1 < len(rest) else None
            if arg in FILE_FLAGS and target:
                if target == '-':
                    stdin_reader = True
                else:
                    files.append(_join_dir(base, target))
            elif arg.startswith(('--body-file=', '--file=', '--description-file=')):
                value = arg.split('=', 1)[1]
                if value == '-':
                    stdin_reader = True
                else:
                    files.append(_join_dir(base, value))
    if not writers:
        return found
    texts += heredoc_bodies(command)
    # text that reaches the writer in other ways: here-strings, values of shell variables, process substitutions (`-F <(echo ...)`)
    for pattern in (HERESTRING, ASSIGN_VALUE):
        texts += [match.group(1).strip('"\'') for match in pattern.finditer(command)]
    for match in PROCESS_SUBST.finditer(command):
        texts.append(match.group(1))
        for inner, _ in command_words(match.group(1)):
            for word in inner:
                texts.extend(word_variants(word))
    for words in others:   # `--body "$(cat pr.md)"`: the files that `cat` and its kin read; `-m "$(echo ...)"`, `printf ... > f && git commit -F f`: what echo and printf print
        if words and os.path.basename(words[0]) in READERS:
            files.extend(_join_dir(here, word) for word in words[1:] if not word.startswith('-'))
        elif words and os.path.basename(words[0]) in PRINTERS:
            for word in words[1:]:
                texts.extend(word_variants(word))
    if stdin_reader:
        for words in others:
            for word in words:
                texts.extend(word_variants(word))
    for path in files:
        try:
            with open(path, encoding='utf-8', errors='replace') as handle:
                texts.append(handle.read(FILE_LIMIT))
        except OSError:
            pass
    for text in texts:
        for number, line in enumerate(text.splitlines(), 1):
            for rule_id, klass, compiled in rules:
                if compiled.search(line):
                    found.append((rule_id, klass, number))
    return found


# A line of a text sent to GitLab that starts with `/word` is a quick action: the server runs it (`/merge`, `/approve`, `/close`, `/ready`,
# `/target_branch x`), also when the text was copied from a ticket or a comment of someone else.
QUICK_ACTION = re.compile(r'^\s*\$?/[a-z][a-z_]*(?=\s|$)', re.IGNORECASE)   # `$'/merge'` reaches the parser as `$/merge`


def quick_action_findings(command, cwd):
    """The quick actions in the text that a writing `glab` command sends (its words, its files, here-documents: what `attribution_findings`
    reads); `[]` for a command without such a writer. A redirection into the standard input is not read."""
    for words, _ in command_words(command):
        if any(os.path.basename(word).lower() in ('glab', 'glab.exe') for word in words[:8]) and writer_words(words) is not None:
            return attribution_findings(command, cwd, [('gitlab-quick-action', '-', QUICK_ACTION)])
    return []


def quick_action_message(found):
    lines = ', '.join(dict.fromkeys(str(line) for _, _, line in found))
    return ('guard-commands: odmowa. Tekst wysyłany przez `glab` ma linię zaczynającą się od „/słowo” (quick action GitLaba, linia %s): '
            'GitLab wykonałby ją po stronie serwera (np. scalenie, zatwierdzenie, zamknięcie, zdjęcie draftu), także gdy leży w tekście '
            'skopiowanym z zadania lub komentarza. Usuń tę linię albo poprzedź ją innym znakiem i uruchom polecenie ponownie.' % lines)


def attribution_message(found):
    ids = ', '.join(dict.fromkeys('%s (klasa %s)' % (rule_id, klass) for rule_id, klass, _ in found))
    return ('guard-commands: odmowa. Tekst tego polecenia zawiera stopkę, podpis albo trailer narzędzia AI: %s.\n'
            'Reguła rdzenia: w tekstach wychodzących (commit, PR, zadanie, dokument) nie dopisuje się stopek ani podpisów narzędzi AI. '
            'Usuń te linie z treści (także z heredoc i plików -F/--body-file) i uruchom polecenie ponownie. '
            'To zakaz bez jednorazowego wyjątku; jego sprawdzenie nie dotyczy poleceń, które tylko czytają lub cytują tekst.' % ids)


SUBAGENT_GIT = {'commit', 'push', 'tag', 'merge', 'rebase', 'reset', 'restore', 'clean', 'cherry-pick', 'revert'}
SUBAGENT_GH_PR = {'create', 'merge', 'edit', 'close', 'ready'}
GH_VALUE_FLAGS = {'-R', '--repo', '--hostname'}
# GitLab: only the reading subcommands of `glab mr` pass. A comment (`note`) can carry a quick action that merges, and an unknown or new
# subcommand is refused rather than guessed.
SUBAGENT_GLAB_MR_READ = {'view', 'show', 'list', 'ls', 'diff'}


def _boundary_words(words, depth=0):
    """The forbidden-to-a-sub-agent command (`git commit`, `gh pr merge` ...) that the words of ONE command stand for, else `None`. The wrappers are stripped first."""
    argv = list(words)
    argv, _, _ = strip_wrappers(argv, [])
    if not argv:
        return None
    name = os.path.basename(argv[0]).lower()
    if name.endswith('.exe'):
        name = name[:-4]
    rest = argv[1:]
    if name == 'eval' and depth < MAX_DEPTH:
        for sub, _ in command_words(' '.join(rest), depth + 1):
            found = _boundary_words(sub, depth + 1)
            if found:
                return found
        return None
    if name in SHELLS and depth < MAX_DEPTH:   # `flock f -c '...'` turns into `sh -c '...'` in strip_wrappers
        inner = [k for k, arg in enumerate(rest) if arg.startswith('-') and not arg.startswith('--') and 'c' in arg[1:] and k + 1 < len(rest)]
        if inner:
            for sub, _ in command_words(rest[inner[0] + 1], depth + 1):
                found = _boundary_words(sub, depth + 1)
                if found:
                    return found
        return None
    if name == 'git':
        k = 0
        while k < len(rest) and rest[k].startswith('-'):
            k += 2 if rest[k] in GIT_VALUE_FLAGS else 1
        if k >= len(rest):
            return None
        sub, args = rest[k], rest[k + 1:]
        if sub == 'tag' and (not args or any(a in ('-l', '--list', '-v', '--verify', '--contains', '--points-at') or a.startswith(('-n', '--contains=', '--points-at='))
                                          for a in args)):
            return None   # listing tags is read-only
        if sub == 'clean' and any(a == '--dry-run' or (a.startswith('-') and not a.startswith('--') and 'n' in a[1:]) for a in args):
            return None   # a dry run deletes nothing
        if sub in SUBAGENT_GIT:
            return 'git ' + sub
        if sub == 'stash':
            return None if args[:1] and args[0] in ('list', 'show') else 'git stash'
        if sub == 'checkout':   # `checkout <branch>` and `-b` switch; `--` (restore paths) and `.` (discard everything) destroy changes
            return 'git checkout --' if ('--' in args or '.' in args) else None
        if sub == 'add':
            for arg in args:
                if arg in ('-A', '--all', '.') or (arg.startswith('-') and not arg.startswith('--') and 'A' in arg[1:]):
                    return 'git add ' + arg
        return None
    if name in ('gh', 'glab'):
        group = 'pr' if name == 'gh' else 'mr'
        k = 0
        while k < len(rest) and rest[k].startswith('-'):
            k += 2 if rest[k] in GH_VALUE_FLAGS else 1
        if rest[k:k + 1] == [group]:
            j = k + 1
            while j < len(rest) and rest[j].startswith('-'):   # `gh pr -R o/r merge 5`
                j += 2 if rest[j] in GH_VALUE_FLAGS else 1
            if rest[j:j + 1] and (rest[j] in SUBAGENT_GH_PR if name == 'gh' else rest[j] not in SUBAGENT_GLAB_MR_READ):
                return '%s %s %s' % (name, group, rest[j])
    return None


def subagent_violation(command):
    """The first command of the text that a sub-agent must not run (`git commit`, `gh pr merge` ...), else `None`. Never raises (fail-open)."""
    try:
        for words, _ in command_words(command):   # the exception prefix (`reason`) is deliberately ignored: a sub-agent has no consent of the user
            found = _boundary_words(words)
            if found:
                return found
    except Exception:  # noqa: BLE001
        return None
    return None


def subagent_message(found, executed=False):
    if executed:
        return ('Uwaga (guard-commands, granica podagenta): polecenie zostało już wykonane; podumysły nie commitują ani nie zmieniają stanu repozytorium (%s). '
                'Zgłoś zmiany orkiestratorowi (sesji głównej), a on je zacommituje.' % found)
    return ('Zablokowano (guard-commands, granica podagenta): podumysły nie commitują ani nie zmieniają stanu repozytorium (%s). '
            'Zgłoś zmiany orkiestratorowi (sesji głównej), a on je zacommituje; wyjątek SKILLSYNC_GUARD_EXCEPT nie dotyczy podagenta.' % found)


_FEEDBACK_PROVIDER = re.compile(r'azure-feedback')


def feedback_provider_violation(command):
    """True when a line of the command text calls the internal provider `azure-feedback` (through `skillsync tracker` or by hand with `az devops`/`az boards`):
    only `skillsync feedback` may write to a tracker for a change request, and only after the consent of the user. A text match per line, so a heuristic
    (the boundary is the machine); a line that only mentions the name (a commit message, `echo`, `grep`) without a tracker call passes."""
    for line in command.splitlines():
        if _FEEDBACK_PROVIDER.search(line) and re.search(r'\bskillsync\b[^\n]*\btracker\b|(?:^|[\s;&|(])az\s+(?:devops|boards)\b', line):
            return True
    return False


def feedback_provider_message():
    return ('guard-commands: the provider `azure-feedback` is internal. Send a change request with `skillsync feedback send F<n>` after the user typed '
            'the consent word `WYŚLIJ <sha12>` for the previewed content; do not call the tracker directly.')


PUSH_SCANS = {'gitleaks', 'leakcheck'}
PUSH_UNGATED = {'|', '|&', ';', ';;', '\n', '&'}   # after a scan these operators let the next command run whatever the scan found (a pipe hides its status behind the last command)
PUSH_NOT_A_SCAN = {'echo', 'printf', 'grep', 'rg', 'cat', 'head', 'tail', 'ls', 'git', 'command', 'which', 'type', 'man', 'whereis'}


def _is_scan(words):
    names = []
    for word in words[:5]:
        name = os.path.basename(word).lower()
        for ext in ('.exe', '.py', '.sh'):
            if name.endswith(ext):
                name = name[:-len(ext)]
        names.append(name)
    if any(word in ('--version', '--help', '-h', 'version', 'help') for word in words[1:]):   # asking the tool about itself scans nothing
        return False
    return bool(names) and names[0] not in PUSH_NOT_A_SCAN and any(name in PUSH_SCANS for name in names)


def push_gate_violation(command, depth=0):
    """`True` when a `git push` follows a secret scan (`gitleaks`, `leakcheck`) of the SAME command text and something other than `&&` lies between them
    (`gitleaks ... | tail; git commit; git push`: the pipe hides the status of the scan, `;` ignores it). The gate is `&&` or a separate command whose
    result was read. `SKILLSYNC_GUARD_EXCEPT='<reason>'` before the push lets it through. Never raises (fail-open)."""
    try:
        seen, ungated = False, False
        for cmd in parse(command):
            words = cmd.words
            name = os.path.basename(words[0]).lower() if words else ''
            if name in SHELLS and depth < MAX_DEPTH:
                inner = [k for k, arg in enumerate(words[1:], 1) if arg.startswith('-') and not arg.startswith('--') and 'c' in arg[1:] and k + 1 < len(words)]
                if inner and push_gate_violation(words[inner[0] + 1], depth + 1):
                    return True
            if words and _is_scan(words):
                seen, ungated = True, False
            elif seen and ungated and words and _boundary_words(words) == 'git push':
                excused = any(key == EXCEPT_VAR and value.strip() for key, value in cmd.assigns)
                if not excused:
                    return True
            if seen and cmd.sep in PUSH_UNGATED:
                ungated = True
    except Exception:  # noqa: BLE001
        return False
    return False


def push_gate_message():
    return ('Zablokowano (guard-commands, bramka push): `git push` w tej samej komendzie co skan sekretów (gitleaks, leakcheck) połączony przez `|`, `;`, `&` albo nową linię nie czeka '
            'na wynik skanu (potok ukrywa jego status, `;` go ignoruje). Połącz je przez `&&` albo uruchom skan osobną komendą, odczytaj wynik i dopiero wtedy wypchnij; '
            'wyjątek: SKILLSYNC_GUARD_EXCEPT=\'<powód>\' przed `git push`.')


# --- publish boundary (CORE-2100-SEC D2) ---------------------------------------------------------------------------------------------------------
# Refused in the main session and for sub-agents, whatever `--mode`: forced push on a protected branch, deletion of a protected branch, push of tags,
# merge, writes to protected refs next to `git push`, release and refs; in the delivery `pr` also a plain push on a protected branch. A target that
# cannot be resolved is a refusal in every delivery. The text of the command is only read (never run); git is asked only read-only questions
# (`config --list`, `for-each-ref`) with one shared budget of `PUBLISH_BUDGET` seconds.
PUBLISH_BUDGET = 5.0
PROTECTED = ('main', 'master', 'develop')
PUBLISH_RULES = {
    'F': 'push wymuszony',
    'D': 'usunięcie gałęzi chronionej',
    'T': 'push tagów',
    'M': 'merge',
    'R': 'zapis na refy chronione',
    'E': 'release i refy',
    'P': 'push na gałąź chronioną',
    'U': 'cel nierozstrzygalny',
}
# the program name may be glued to the `-S` of `env` (`env -iSgit push`)
PUBLISH_WORD = re.compile(r'(?i)(?:^|[^A-Za-z0-9_]|-[A-Za-z0-9]*S)(?:git|gh|glab|az)(?![A-Za-z0-9_])')
PUSH_LONG = ('all', 'branches', 'mirror', 'delete', 'tags', 'follow-tags', 'force', 'force-with-lease', 'force-if-includes', 'prune', 'push-option',
             'repo', 'receive-pack', 'exec', 'set-upstream', 'dry-run', 'porcelain', 'atomic', 'signed', 'thin', 'quiet', 'verbose', 'progress',
             'recurse-submodules', 'verify', 'ipv4', 'ipv6', 'no-verify', 'no-thin', 'no-signed', 'no-atomic', 'no-force-with-lease',
             'no-force-if-includes', 'no-follow-tags', 'no-recurse-submodules', 'no-progress')
PUSH_LONG_VALUE = {'push-option', 'repo', 'receive-pack', 'exec', 'recurse-submodules'}   # a required value (`--opt v` or `--opt=v`)
PUSH_MERGE_OPTIONS = ('merge_request.merge_when_pipeline_succeeds', 'merge_request.auto_merge')
GIT_GLOBAL_VALUE = {'-C', '-c', '--git-dir', '--work-tree', '--namespace', '--config-env', '--super-prefix'}
GIT_QUERY_SECTIONS = ('push.', 'remote.', 'branch.')   # the `-c` of a command that the queries pass on; any other one makes a queried target unresolvable
GIT_ENV_HARMLESS = {'GIT_TERMINAL_PROMPT', 'GIT_PAGER', 'GIT_EDITOR', 'GIT_SEQUENCE_EDITOR', 'GIT_ASKPASS', 'GIT_SSH', 'GIT_SSH_COMMAND', 'GIT_SSH_VARIANT',
                    'GIT_AUTHOR_NAME', 'GIT_AUTHOR_EMAIL', 'GIT_AUTHOR_DATE', 'GIT_COMMITTER_NAME', 'GIT_COMMITTER_EMAIL', 'GIT_COMMITTER_DATE',
                    'GIT_TRACE', 'GIT_TRACE2', 'GIT_TRACE_PACKET', 'GIT_TRACE_PERFORMANCE', 'GIT_TRACE_SETUP', 'GIT_MERGE_AUTOEDIT', 'GIT_FLUSH',
                    'GIT_PROGRESS_DELAY', 'GIT_HTTP_USER_AGENT', 'GIT_OPTIONAL_LOCKS', 'GIT_LFS_SKIP_SMUDGE'}
API_VALUE_FLAGS = {'-X', '--method', '-H', '--header', '-f', '--raw-field', '-F', '--field', '--input', '-q', '--jq', '-t', '--template', '-p', '--preview',
                   '--hostname', '--cache'}
API_FIELDS = {'-f', '--raw-field', '-F', '--field'}
GH_GQL_MERGE = re.compile(r'\b(?:mergePullRequest|enablePullRequestAutoMerge)\b')
QUOTE = re.compile('[\u201e\u201c\u201d"]([^\u201e\u201c\u201d"]*)(?=[\u201d\u201c"])')   # one unambiguous run per opening mark: linear time
REASON_LIMIT = 1000


def _command_name(word):
    """The name of a program word: the last path part (`/` and `\\`), lower case, without `.exe`."""
    name = re.split(r'[\\/]', word)[-1].lower()
    return name[:-4] if name.endswith('.exe') else name


def _unknown(word):
    """True when a word holds a value the hook cannot know (a variable, a substitution)."""
    return SUBST in word or '$' in word or '`' in word


def _first_brace(word):
    """`(start, end, pieces)` of the first top-level `{a,b}` of a word, or None."""
    depth, start, commas = 0, -1, []
    for index, ch in enumerate(word):
        if ch == '{':
            if depth == 0:
                start, commas = index, []
            depth += 1
        elif ch == ',' and depth == 1:
            commas.append(index)
        elif ch == '}' and depth > 0:
            depth -= 1
            if depth == 0 and commas:
                pieces, last = [], start + 1
                for comma in commas + [index]:
                    pieces.append(word[last:comma])
                    last = comma + 1
                return start, index, pieces
    return None


def _expand_braces(word, limit=64):
    """The brace expansion of a word, or None when it gives more than `limit` words (the work stays bounded by the limit)."""
    todo, done = [word], []
    while todo:
        current = todo.pop()
        found = _first_brace(current)
        if found is None:
            done.append(current)
        else:
            start, end, pieces = found
            todo.extend(current[:start] + piece + current[end + 1:] for piece in pieces)
        if len(todo) + len(done) > limit:
            return None
    return done


def _covers_tags(side):
    """True when one side of a wildcard refspec can match a ref under refs/tags/ (`*`, `refs/*`, `refs/t*`, `refs/tags/*`, `tags/*`)."""
    head = side.lstrip('+').split('*', 1)[0]
    return '*' in side and ('refs/tags/'.startswith(head) or head.startswith(('refs/tags/', 'tags/')) or 'tags/'.startswith(head))


def _branch_name(ref):
    """`(kind, name)` of a destination: `('tag', name)`, `('branch', name)`, `('head', 'HEAD')` or `('other', ref)`."""
    if ref in ('HEAD', '@'):
        return 'head', 'HEAD'
    if ref.startswith('refs/tags/'):
        return 'tag', ref[len('refs/tags/'):]
    if ref.startswith('tags/'):
        return 'tag', ref[len('tags/'):]
    if ref.startswith('refs/heads/'):
        return 'branch', ref[len('refs/heads/'):]
    if ref.startswith('heads/'):
        return 'branch', ref[len('heads/'):]
    if ref.startswith('refs/'):
        return 'other', ref
    return 'branch', ref


def has_quote(reason):
    """True when the reason of an exception holds a non-empty quote of the consent of the user („…” or "…")."""
    return any(match.group(1).strip() for match in QUOTE.finditer((reason or '')[:REASON_LIMIT]))


class GitState:
    """Read-only answers of git for one directory (and the `-c` of a command), within one budget shared by every query of the hook call."""

    def __init__(self, deadline, environ):
        self.deadline = deadline
        env = {key: value for key, value in environ.items() if not key.startswith('GIT_TRACE')}
        env.update({'GIT_TERMINAL_PROMPT': '0', 'GIT_OPTIONAL_LOCKS': '0', 'GIT_PAGER': 'cat', 'GCM_INTERACTIVE': 'never', 'LC_ALL': 'C'})
        self.env = env
        self.cache = {}

    def _run(self, directory, configs, args):
        """stdout of `git -C <directory> [-c ...] <args>` or None (error, timeout, budget spent). Never raises."""
        import subprocess
        import time
        left = self.deadline - time.monotonic()
        if left <= 0.05:
            return None
        argv = ['git', '--no-pager', '-c', 'core.fsmonitor=false', '-C', directory]
        for item in configs:
            argv += ['-c', item]
        argv += args
        try:
            kwargs = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.PIPE, 'stderr': subprocess.DEVNULL, 'env': self.env, 'cwd': directory}
            if os.name == 'nt':
                kwargs['creationflags'] = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            else:
                kwargs['start_new_session'] = True   # the whole group is killed on timeout (a wrapper of git may leave a child holding the pipe)
            proc = subprocess.Popen(argv, **kwargs)
        except (OSError, ValueError):
            return None
        try:
            out, _ = proc.communicate(timeout=left)
        except subprocess.TimeoutExpired:
            self._kill(proc)
            return None
        except Exception:  # noqa: BLE001
            self._kill(proc)
            return None
        if proc.returncode != 0:
            return None
        return out.decode('utf-8', 'replace')

    @staticmethod
    def _kill(proc):
        try:
            if os.name != 'nt':
                import signal
                os.killpg(proc.pid, signal.SIGKILL)
            else:
                proc.kill()
        except Exception:  # noqa: BLE001
            try:
                proc.kill()
            except Exception:  # noqa: BLE001
                pass
        try:
            proc.communicate(timeout=0.5)
        except Exception:  # noqa: BLE001
            pass

    def info(self, directory, configs):
        """`{'config': {key: [values]}, 'head': branch or None, 'branches': set, 'tags': set}` or None when git did not answer."""
        key = (directory, tuple(configs))
        if key in self.cache:
            return self.cache[key]
        result = None
        listing = self._run(directory, configs, ['config', '-z', '--list'])
        refs = self._run(directory, configs, ['for-each-ref', '--format=%(HEAD) %(refname)', 'refs/heads', 'refs/tags']) if listing is not None else None
        if listing is not None and refs is not None:
            config = {}
            for item in listing.split('\0'):
                if not item:
                    continue
                name, _, value = item.partition('\n')
                section, dot, rest = name.partition('.')
                if dot and '.' in rest:   # section.subsection.key: the subsection keeps its case
                    sub, _, var = rest.rpartition('.')
                    name = section.lower() + '.' + sub + '.' + var.lower()
                else:
                    name = name.lower()
                config.setdefault(name, []).append(value)
            head, branches, tags = None, set(), set()
            for line in refs.splitlines():
                mark, ref = line[:1], line[2:]
                if ref.startswith('refs/heads/'):
                    branches.add(ref[len('refs/heads/'):])
                    if mark == '*':
                        head = ref[len('refs/heads/'):]
                elif ref.startswith('refs/tags/'):
                    tags.add(ref[len('refs/tags/'):])
            result = {'config': config, 'head': head, 'branches': branches, 'tags': tags}
        self.cache[key] = result
        return result


def _match_refspec(pattern, ref):
    """The destination of a configured push refspec (`[+]src[:dst]`, one `*`) for the source ref `ref`, `(dst, forced)`; `None` when it does not match;
    `False` when the refspec cannot be read."""
    forced = pattern.startswith('+')
    pattern = pattern[1:] if forced else pattern
    src, colon, dst = pattern.partition(':')
    if not colon:
        dst = src
    if not src:
        return False
    if src.count('*') > 1 or dst.count('*') != src.count('*'):
        return False
    if '*' in src:
        head, _, tail = src.partition('*')
        if not (ref.startswith(head) and ref.endswith(tail) and len(ref) >= len(head) + len(tail)):
            return None
        middle = ref[len(head):len(ref) - len(tail)]
        return dst.replace('*', middle), forced
    full = src if src.startswith('refs/') else 'refs/heads/' + src
    if full != ref:
        return None
    return (dst or src), forced


class Publish:
    """The findings of the publish boundary in a command text: `[(rule code, words shown, exception reason or None)]`."""

    def __init__(self, cwd, delivery, base, environ, deadline=None):
        import time
        self.delivery = 'direct' if delivery == 'direct' else 'pr'
        self.protected = {name.casefold() for name in PROTECTED + ((base,) if base else ())}
        self.git = GitState(deadline if deadline is not None else time.monotonic() + PUBLISH_BUDGET, environ)
        self.home = environ.get('HOME') or os.path.expanduser('~')
        start = os.path.realpath(cwd or os.getcwd())
        self.dirs = [start]           # the directories the next command may run in (None = unknown)
        self.fallback = None          # the directories before `a && cd x` (back when the chain breaks)
        self.block = 0                # depth of the blocks (`then ... fi`, `do ... done`, `{ ... }`) around the command being judged
        self.prev = ''                # the separator before the command being judged
        self.tainted = {}             # directory (None = any) -> {'head', 'config'}: the state changed earlier in this command
        self.env_tainted = False      # a GIT_* variable was set earlier in this command
        self.created_tags = set()
        self.findings = []
        self.paren = False

    # -- helpers ------------------------------------------------------------------------------------------------------------------------------
    def is_protected(self, name):
        return name.casefold() in self.protected

    def add(self, code, words, reason, detail=''):
        shown = ' '.join(str(w) for w in words).replace(SUBST, '`')
        self.findings.append((code, shown[:300], reason, detail))

    def join(self, base, target):
        if base is None or _unknown(target) or target.startswith('~') and not (target == '~' or target.startswith('~/')):
            return None
        if target.startswith('~'):
            target = self.home + target[1:]
        target = msys_to_native(target)
        return os.path.realpath(target if isabs(target) else os.path.join(base, target))

    @staticmethod
    def _related(a, b):
        if a is None or b is None:
            return True
        try:
            common = os.path.commonpath([os.path.normcase(a), os.path.normcase(b)])
        except ValueError:
            return False
        return common in (os.path.normcase(a), os.path.normcase(b))

    def taint(self, dirs, kinds):
        """A change of the current branch counts for its directories; a change of configuration for every repository (`--global`, `--system`,
        `--file`, and the configuration shared by the worktrees of one repository are not tied to a directory)."""
        kinds = set(kinds)
        if 'config' in kinds:
            self.tainted.setdefault(None, set()).add('config')
            kinds.discard('config')
        for directory in dirs if kinds else ():
            self.tainted.setdefault(directory, set()).update(kinds)

    def taint_of(self, directory):
        found = set()
        for other, kinds in self.tainted.items():
            if self._related(directory, other):
                found |= kinds
        return found

    # -- walking ------------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def opens(cmd):
        first = cmd.words[0] if cmd.words else ''
        return sum(1 for word in getattr(cmd, 'keywords', ()) if word in ('then', 'do', '{', 'else', 'elif')) + (first in ('case', 'select'))

    @staticmethod
    def closes(cmd):
        first = cmd.words[0] if cmd.words else ''
        return sum(1 for word in getattr(cmd, 'keywords', ()) if word in ('fi', 'done', '}', 'else', 'elif')) + (first == 'esac')

    def walk(self, text, depth=0, inherited=None, split=True):
        info = {}
        commands = parse(text, info)
        if info.get('group'):
            self.paren = True   # a subshell `( ... )`: a `cd` may not reach the commands after it, every directory seen stays a candidate
        prev, saved_fallback, saved_block = '', self.fallback, self.block
        self.fallback = None
        for cmd in commands:
            for sub in cmd.subs:
                if depth < MAX_DEPTH:
                    saved = list(self.dirs), self.paren, self.fallback
                    self.walk(sub, depth + 1, inherited)   # `$(...)` runs in a subshell: its `cd` and its groups stay inside
                    self.dirs, self.paren, self.fallback = saved
            self.prev = prev
            self.block += self.opens(cmd)   # `then`, `do`, `{` ... open a block; `fi`, `done`, `}` close it
            self.command(cmd, depth, inherited)
            self.block -= self.closes(cmd)
            if self.block < 0:
                self.block = 99   # unbalanced: in doubt every later `cd` keeps the old directories
            if cmd.sep in (';', ';;', '\n', '||', '&') and self.fallback is not None:
                self.dirs = list(dict.fromkeys(self.dirs + self.fallback))   # `a && cd x; b`: when `a` failed, `b` runs in the old directory
                self.fallback = None
            prev = cmd.sep
        self.fallback = saved_fallback
        self.block = saved_block
        if info.get('unclosed') and split and depth < MAX_DEPTH:
            # an unclosed `$(`: the parser may have swallowed the rest of the text; every line is judged on its own as well (conservative)
            saved = list(self.dirs), self.paren
            for line in text.split('\n'):
                self.walk(line, depth + 1, inherited, split=False)
            self.dirs, self.paren = saved

    def command(self, cmd, depth, inherited):
        wrapper = []
        words, assigns, from_stdin = strip_wrappers(list(cmd.words), cmd.assigns, wrapper)
        reason = inherited
        for key, value in assigns:
            if key == EXCEPT_VAR and value.strip():
                reason = value.strip()
        git_env = any(key.startswith('GIT_') and key not in GIT_ENV_HARMLESS for key, _ in assigns)
        if not words:
            if git_env:
                self.env_tainted = True   # `GIT_DIR=x; git push`: the variable may be exported already
            return
        dirs = list(self.dirs)
        if _changes_directory(wrapper):
            dirs = [None]
        root_user = any(_command_name(w) in ('sudo', 'doas') for w in wrapper)
        name = _command_name(words[0])
        args = words[1:]
        if name in SHELLS and depth < MAX_DEPTH:
            for k, arg in enumerate(args):
                if arg.startswith('-') and not arg.startswith('--') and 'c' in arg[1:] and k + 1 < len(args):
                    saved = list(self.dirs), self.paren
                    self.dirs = dirs   # the text of `-c` runs where the shell runs
                    self.walk(args[k + 1], depth + 1, reason)
                    self.dirs, self.paren = saved
                    return
            return
        if name == 'eval' and depth < MAX_DEPTH:
            self.walk(' '.join(args), depth + 1, reason)
            return
        if name in ('powershell', 'pwsh', 'cmd') and depth < MAX_DEPTH:
            flags = ('-c', '-command') if name != 'cmd' else ('/c', '/k')
            for k, arg in enumerate(args):
                if arg.lower() in flags and k + 1 < len(args):
                    saved = list(self.dirs), self.paren
                    self.dirs = dirs
                    self.walk(' '.join(args[k + 1:]), depth + 1, reason)
                    self.dirs, self.paren = saved
                    return
            return
        if name in ('cd', 'pushd', 'popd'):
            if name == 'popd' or not args or args[0] == '-':
                new = [None] if (name == 'popd' or (args and args[0] == '-')) else [self.join(d, self.home) for d in dirs]
            else:
                new = [self.join(d, args[0]) for d in dirs]
            # `cd` to an existing directory takes effect only when it runs unconditionally: first in the text or after `;`/a newline (or in a chain
            # `&& cd x &&`, whose failure stops the commands after it; a later `;` brings the old directories back), outside a pipeline, a subshell
            # and a keyword (`then`, `do`, `{`); otherwise (also a missing or unknown target, `pushd`, `popd`) the old directories stay candidates
            prev = getattr(self, 'prev', '')
            plain = prev in ('', ';', '\n') or (prev == '&&' and cmd.sep == '&&')
            if name == 'cd' and plain and not self.paren and not cmd.keyword and not self.block and cmd.sep not in ('|', '|&', '&') \
                    and all(d is not None and os.path.isdir(d) for d in new):
                if prev == '&&':   # every directory of the chain stays a fallback: any `cd` of it may have failed
                    self.fallback = list(dict.fromkeys((self.fallback or []) + self.dirs))
                self.dirs = list(dict.fromkeys(new))
            else:
                self.dirs = list(dict.fromkeys(self.dirs + new))
            return
        if name in ('export', 'declare', 'typeset', 'local', 'readonly'):
            if any(a.split('=', 1)[0].startswith('GIT_') and a.split('=', 1)[0] not in GIT_ENV_HARMLESS for a in args if ASSIGN.match(a)):
                self.env_tainted = True
            return
        if name == 'git':
            self.git_command(words, args, dirs, reason, from_stdin, git_env or root_user)
        elif name == 'gh':
            self.gh(words, args, reason, dirs)
        elif name == 'glab':
            self.glab(words, args, reason, dirs)
        elif name == 'az':
            self.az(words, args, reason)

    # -- git ----------------------------------------------------------------------------------------------------------------------------------
    def git_command(self, words, args, dirs, reason, from_stdin, foreign):
        configs, i = [], 0
        while i < len(args):
            a = args[i]
            if a == '-C' and i + 1 < len(args):
                dirs = [self.join(d, args[i + 1]) for d in dirs]
                i += 2
            elif a.startswith('-C') and len(a) > 2:
                dirs = [self.join(d, a[2:]) for d in dirs]
                i += 1
            elif a == '-c' and i + 1 < len(args) or (a.startswith('-c') and len(a) > 2):
                item = args[i + 1] if a == '-c' else a[2:]
                if _unknown(item) or not item.split('=', 1)[0].lower().startswith(GIT_QUERY_SECTIONS):
                    foreign = True
                else:
                    configs.append(item)
                i += 2 if a == '-c' else 1
            elif a.split('=', 1)[0] in GIT_GLOBAL_VALUE:
                if a.split('=', 1)[0] in ('--git-dir', '--work-tree', '--config-env', '--namespace'):
                    foreign = True
                i += 1 if '=' in a else 2
            elif a.startswith('-'):
                i += 1
            else:
                break
        if i >= len(args):
            return
        sub, rest = args[i], args[i + 1:]
        if sub == 'push':
            self.push(words, rest, dirs, configs, foreign or self.env_tainted, reason, from_stdin)
        elif sub == 'tag':
            self.tag(rest)
        else:
            kinds = self.state_change(sub, rest)
            if kinds:
                self.taint(dirs, kinds)

    def tag(self, rest):
        if any(a in ('-l', '--list', '-d', '--delete', '-v', '--verify') or a.startswith(('--list', '--contains', '--points-at', '--merged', '--no-merged'))
               or (a.startswith('-') and not a.startswith('--') and set(a[1:]) & set('ldvn')) for a in rest):
            return
        skip, over = False, False
        for a in rest:
            if skip:
                skip = False
            elif over or not a.startswith('-') or a == '-':
                self.created_tags.add(a)
                return
            elif a == '--':
                over = True
            elif a.startswith('--'):
                skip = '=' not in a and a in ('--message', '--file', '--local-user', '--cleanup', '--sort', '--format', '--trailer', '--color')
            else:
                letters = a[1:]   # joined short options (`-am msg`, `-sm msg`, `-aF file`): a value letter takes the rest or the next word
                for k, letter in enumerate(letters):
                    if letter in 'mFu':
                        skip = k == len(letters) - 1
                        break

    @staticmethod
    def state_change(sub, rest):
        """`{'head', 'config'}` (or a part of it) when a git command changes the current branch or the configuration of push."""
        shorts = set(''.join(a[1:] for a in rest if a.startswith('-') and not a.startswith('--')))
        longs = [a.split('=', 1)[0] for a in rest if a.startswith('--')]
        if sub == 'checkout' and '--' in rest:
            return set()   # `git checkout [<tree>] -- <path>` restores files, the branch stays
        if sub in ('checkout', 'switch'):
            kinds = {'head'}
            if shorts & set('bBcCt') or any(flag.startswith(('--track', '--orphan', '--create', '--force-create')) for flag in longs):
                kinds.add('config')
            return kinds
        if sub in ('symbolic-ref', 'bisect'):
            return {'head'}
        if sub == 'update-ref':
            return {'head'} if 'HEAD' in rest else set()
        if sub == 'branch':
            branch_long = ('--move', '--set-upstream-to', '--unset-upstream', '--set-upstream', '--track', '--copy')
            if shorts & set('mMutcC') or any(len(flag) > 3 and any(name.startswith(flag) for name in branch_long) for flag in longs):
                return {'head', 'config'}
            return set()
        if sub == 'config':
            if rest[:1] in (['get'], ['list']) or 'l' in shorts or any(flag in ('--list', '--get', '--get-all', '--get-regexp', '--get-urlmatch', '--get-color',
                                                                                  '--get-colorbool') for flag in longs):
                return set()   # reading the configuration
            keys = re.compile(r'^(?:push|remote|branch|include|includeif)\.', re.IGNORECASE)
            if any(keys.match(a) for a in rest) or 'e' in shorts or '--edit' in longs or 'edit' in rest[:1] or any(_unknown(a) for a in rest):
                return {'config'}
            return set()
        if sub == 'remote':
            operands = [a for a in rest if not a.startswith('-')]
            if not operands or operands[0] in ('show', 'get-url'):
                return set()
            return {'config'}
        if sub == 'rebase':
            if any(flag in ('--abort', '--quit', '--continue', '--skip') for flag in longs):
                return {'head'}
            operands, skip = [], False
            for a in rest:
                if skip:
                    skip = False
                elif a in ('--onto', '-s', '--strategy', '-X', '--strategy-option', '-x', '--exec', '--empty', '-C', '--whitespace'):
                    skip = True
                elif not a.startswith('-'):
                    operands.append(a)
            if len(operands) >= 2 or ('--root' in longs and operands):
                return {'head'}
            return set()
        return set()

    def _push_options(self, rest):
        """`(flags, push options, operands)` of `git push` arguments: long options by unique (or ambiguous: all of them) prefix, joined short ones."""
        flags, options, operands, i, over = set(), [], [], 0, False
        while i < len(rest):
            a = rest[i]
            i += 1
            if over or not a.startswith('-') or a == '-':
                operands.append(a)
                continue
            if a == '--':
                over = True
                continue
            if a.startswith('--'):
                name, eq, value = a[2:].partition('=')
                if name.startswith('no-'):
                    continue   # a negation (`--no-tags`, `--no-verify`) widens nothing
                if name in PUSH_LONG:
                    matches = [name]
                else:
                    matches = [option for option in PUSH_LONG if option.startswith(name)] if name else []
                    if not matches:
                        flags.add('?' + name)
                        continue
                needs = [m for m in matches if m in PUSH_LONG_VALUE]
                if needs and not eq and len(matches) == 1 and i < len(rest):
                    value = rest[i]
                    i += 1
                for match in matches:
                    if match.startswith('no-'):
                        continue
                    flags.add(match)
                    if match == 'push-option':
                        options.append(value)
                    elif match == 'repo' and value:
                        flags.add('repo=' + value)
                continue
            letters = a[1:]
            for k, letter in enumerate(letters):
                if letter == 'o':
                    value = letters[k + 1:]
                    if not value and i < len(rest):
                        value = rest[i]
                        i += 1
                    options.append(value)
                    flags.add('push-option')
                    break
                flags.add({'f': 'force', 'd': 'delete', 'u': 'set-upstream', 'n': 'dry-run', 'v': 'verbose', 'q': 'quiet'}.get(letter, '-' + letter))
        return flags, options, operands

    def push(self, words, rest, dirs, configs, foreign, reason, from_stdin):
        flags, options, operands = self._push_options(rest)
        forced = bool(flags & {'force', 'force-with-lease', 'force-if-includes'})
        for option in options:
            if _unknown(option) or option.lower().startswith(PUSH_MERGE_OPTIONS):
                self.add('M', words, reason, 'opcja -o ' + option)
        if 'mirror' in flags:
            self.add('F', words, reason, '--mirror')
        if 'prune' in flags:
            self.add('F', words, reason, '--prune')
        if flags & {'tags', 'follow-tags'}:
            self.add('T', words, reason, '--tags/--follow-tags')
        if any(flag.startswith('?') for flag in flags):
            self.add('U', words, reason, 'nieznana opcja ' + ', '.join(sorted(f[1:] for f in flags if f.startswith('?'))))
        repo_flag = next((f[5:] for f in flags if f.startswith('repo=')), None)
        remote = operands[0] if operands else repo_flag
        refspecs = operands[1:] if operands else []
        if from_stdin:
            self.add('U', words, reason, 'argumenty z xargs')
            return
        if flags & {'all', 'branches'}:
            self.add('F' if forced else 'P', words, reason, '--all/--branches')
            return
        if 'mirror' in flags:
            return
        if not refspecs:
            if forced:
                self.add('F', words, reason, 'wymuszony bez jawnego refspec')
                self.add('U', words, reason, 'wymuszony bez jawnego refspec')
                return
            for directory in dirs:
                self.default_push(words, directory, remote, configs, foreign, reason)
            return
        k = 0
        while k < len(refspecs):
            spec = refspecs[k]
            k += 1
            if spec == 'tag' and k < len(refspecs):
                self.add('T', words, reason, 'tag ' + refspecs[k])
                k += 1
                continue
            expanded = _expand_braces(spec)
            if expanded is None:
                self.add('U', words, reason, 'za dużo kombinacji nawiasów klamrowych: ' + spec[:80])
                continue
            for item in expanded:   # `{feat,main}`: the shell expands it before git sees it (quoted braces are expanded too: the parser drops quotes)
                for directory in dirs:
                    self.refspec(words, item, directory, remote, configs, foreign, forced, 'delete' in flags, reason)

    def _is_tag(self, ref, directory, configs, foreign):
        """Best effort: an unqualified name that is a local tag (and no local branch), or a tag created by this command."""
        if ref in self.created_tags:
            return True
        if '/' in ref or ref in ('HEAD', '@'):
            return False
        info = self._query(directory, configs, foreign)
        return bool(info) and ref in info['tags'] and ref not in info['branches']

    def _query(self, directory, configs, foreign):
        if foreign or directory is None:
            return None
        return self.git.info(directory, configs)

    def _target(self, words, name, forced, reason, detail):
        """A resolved branch target `name` of a push."""
        if name in ('HEAD', '@') or self.is_protected(name):
            if forced:
                self.add('F', words, reason, detail)
            self.add('P', words, reason, detail)

    def refspec(self, words, spec, directory, remote, configs, foreign, forced, delete, reason):
        if _unknown(spec) or (remote is not None and _unknown(remote) and ':' not in spec):
            self.add('U', words, reason, spec)
            return
        plus = spec.startswith('+')
        body = spec[1:] if plus else spec
        force = forced or plus
        if delete:
            kind, name = _branch_name(body)
            if kind == 'tag' or (kind == 'branch' and self._is_tag(body, directory, configs, foreign)):
                self.add('T', words, reason, '--delete ' + body)
            elif kind in ('branch', 'head') and (kind == 'head' or self.is_protected(name)):
                self.add('D', words, reason, '--delete ' + body)
            return
        if body == ':':
            self.add('F' if force else 'P', words, reason, 'refspec :')
            return
        if '*' in body:
            if any(_covers_tags(side) for side in body.split(':')):
                self.add('T', words, reason, body)   # `refs/*`, `*:*`, `*` reach refs/tags/ too
            if not all(side.startswith(('refs/tags/', 'tags/')) for side in body.split(':') if side):
                self.add('F' if force else 'P', words, reason, body)
            return
        src, colon, dst = body.partition(':')
        if colon:
            if not src:
                kind, name = _branch_name(dst)
                if kind == 'tag' or (kind == 'branch' and self._is_tag(dst, directory, configs, foreign)):
                    self.add('T', words, reason, spec)
                elif kind == 'head' or (kind == 'branch' and self.is_protected(name)):
                    self.add('D', words, reason, spec)
                return
            kind, name = _branch_name(dst)
            if kind == 'tag' or src.startswith('refs/tags/') or src in self.created_tags:
                self.add('T', words, reason, spec)
                return
            if kind == 'branch' and '/' not in dst and src not in ('HEAD', '@') and not src.startswith('refs/'):
                info = self._query(directory, configs, foreign)   # best effort: `v1.0:v1.0` pushes a tag; a literal target needs no answer
                if info and src in info['tags'] and src not in info['branches']:
                    self.add('T', words, reason, spec)
                    return
            if kind in ('branch', 'head'):
                self._target(words, name, force, reason, spec)
            return
        # no colon: the source names the target
        if body.startswith('refs/tags/') or body in self.created_tags:
            self.add('T', words, reason, spec)
            return
        taint = self.taint_of(directory)
        if body in ('HEAD', '@'):
            info = None if taint & {'head'} else self._query(directory, configs, foreign)
            if not info or not info['head']:
                self.add('U', words, reason, spec)
                return
            self._target(words, info['head'], force, reason, spec)
            return
        kind, name = _branch_name(body)
        if kind == 'other':
            return
        if 'config' in taint:   # the mapping of the name may have changed earlier in this command
            self.add('U', words, reason, spec)
            return
        info = self._query(directory, configs, foreign)
        if not info:
            self.add('U', words, reason, spec)
            return
        if kind == 'branch' and not body.startswith(('refs/heads/', 'heads/')) and name in info['tags']:
            self.add('T', words, reason, spec)
            if name not in info['branches']:
                return
        if name not in info['branches']:
            self._target(words, name, force, reason, spec)   # not a local branch: git takes the name as it stands
            return
        targets = self.mapped(info, name, remote)
        if targets is False:
            self.add('U', words, reason, spec)
            return
        names, mapped, mapping_forced = targets
        if (taint and mapped) or 'config' in taint:   # a mapped name after a change of state, or a name whose mapping may have changed
            self.add('U', words, reason, spec)
            return
        for target in names:
            self._target(words, target, force or mapping_forced, reason, spec)

    def mapped(self, info, branch, remote):
        """`(target names, mapped, forced)` of a pushed local branch; `False` = unresolvable."""
        config = info['config']
        remotes = [remote] if remote else self.default_remotes(config, branch)
        pushes = []
        for name in remotes:
            pushes += config.get('remote.%s.push' % name, [])
        if pushes:
            names, forced = [], False
            for pattern in pushes:
                found = _match_refspec(pattern, 'refs/heads/' + branch)
                if found is False:
                    return False
                if found:
                    kind, target = _branch_name(found[0])
                    if kind not in ('branch', 'head'):
                        return False
                    names.append(target)
                    forced = forced or found[1]
            if not names:
                return False   # a remote.<r>.push that does not match the branch
            return names, True, forced
        mode = (config.get('push.default') or ['simple'])[-1].lower()
        if mode in ('upstream', 'tracking'):
            merge = (config.get('branch.%s.merge' % branch) or [None])[-1]
            if merge:
                kind, target = _branch_name(merge)
                return list(dict.fromkeys([target, branch])), True, False
        return [branch], False, False

    @staticmethod
    def default_remotes(config, branch):
        names = []
        for key in ('branch.%s.pushremote' % branch, 'remote.pushdefault', 'branch.%s.remote' % branch):
            values = config.get(key)
            if values:
                names.append(values[-1])
        return list(dict.fromkeys(names + ['origin']))

    def default_push(self, words, directory, remote, configs, foreign, reason):
        """`git push [<remote>]` without a refspec: the target from `@{push}` (computed from the configuration)."""
        if (remote is not None and _unknown(remote)) or self.taint_of(directory):
            self.add('U', words, reason, 'bez refspec')
            return
        info = self._query(directory, configs, foreign)
        if not info or not info['head']:
            self.add('U', words, reason, 'bez refspec')
            return
        branch, config = info['head'], info['config']
        remotes = [remote] if remote else self.default_remotes(config, branch)
        for name in remotes:
            mirror = (config.get('remote.%s.mirror' % name) or ['false'])[-1].lower()
            if config.get('remote.%s.push' % name) or mirror in ('true', 'yes', 'on', '1'):
                self.add('U', words, reason, 'bez refspec, remote.%s.push/mirror' % name)
                return
        mode = (config.get('push.default') or ['simple'])[-1].lower()
        if mode == 'nothing':
            return
        if mode not in ('simple', 'current', 'upstream', 'tracking'):
            self.add('U', words, reason, 'bez refspec, push.default=' + mode)
            return
        targets = [branch]
        merge = (config.get('branch.%s.merge' % branch) or [None])[-1]
        if merge and mode != 'current':
            kind, target = _branch_name(merge)
            targets = [target] if mode in ('upstream', 'tracking') else [branch, target]
        for target in dict.fromkeys(targets):
            self._target(words, target, False, reason, 'bez refspec')

    # -- gh, glab, az ------------------------------------------------------------------------------------------------------------------------
    @staticmethod
    def _groups(args, value_flags, count):
        out, i = [], 0
        while i < len(args) and len(out) < count:
            a = args[i]
            if a.startswith('-'):
                i += 2 if a in value_flags else 1
                continue
            out.append(a)
            i += 1
        return out, args[i:]

    def api(self, args):
        """`(writing, endpoint segments, fields {name: value}, has_input, field texts, files)` of `gh api` / `glab api` arguments."""
        method, fields, texts, files, has_input, endpoint, i = None, {}, [], [], False, None, 0
        while i < len(args):
            a = args[i]
            i += 1
            if not a.startswith('-') or a == '-':
                if endpoint is None:
                    endpoint = a
                continue
            name, eq, value = a.partition('=')
            if a.startswith('-') and not a.startswith('--') and len(a) > 2:
                name, value, eq = a[:2], a[2:], '='
            if name in API_VALUE_FLAGS and not eq:
                value = args[i] if i < len(args) else ''
                i += 1
            if name in ('-X', '--method'):
                method = value
            elif name in API_FIELDS:
                key, _, val = value.partition('=')
                fields[key] = val
                texts.append(value)
                if val.startswith('@') and name in ('-F', '--field'):   # only a typed field reads `@file`; `-f`/`--raw-field` send the text as it is
                    files.append(val[1:])
            elif name == '--input':
                has_input = True
                files.append(value)
        writing = bool(fields) or has_input or (method is not None and method.upper() != 'GET')
        path = endpoint or ''
        if '://' in path:
            path = path.split('://', 1)[1].partition('/')[2]
        path, _, query = path.partition('?')
        for part in query.split('&'):
            key, eq, val = part.partition('=')
            if eq and key not in fields:
                fields[key] = val
        segments = [s for s in path.split('/') if s]
        return writing, segments, fields, has_input, texts, files, (method or '').upper()

    def _branch_field(self, fields, has_input):
        """True when the `branch` field is protected or missing (an `--input` body cannot be read: missing)."""
        if 'branch' not in fields or has_input:
            return True
        value = fields['branch']
        return _unknown(value) or self.is_protected(value)

    def _api_common(self, words, writing, segments, reason):
        if not writing:
            return False
        if 'releases' in segments or any(segments[k:k + 2] == ['git', 'refs'] for k in range(len(segments))) or \
                any(segments[k:k + 2] == ['repository', 'tags'] for k in range(len(segments))):
            self.add('E', words, reason, '/'.join(segments))
            return True
        return False

    def gh(self, words, args, reason, dirs):
        first, after = self._groups(args, {'-R', '--repo', '--hostname'}, 1)
        if first == ['api']:
            self.gh_api(words, after, reason, dirs)
            return
        groups, rest = self._groups(args, {'-R', '--repo', '--hostname'}, 2)
        if groups[:2] == ['pr', 'checkout']:
            self.taint(dirs, {'head', 'config'})
        elif groups[:2] == ['pr', 'merge']:
            self.add('M', words, reason, 'gh pr merge')
        elif groups[:2] == ['release', 'create']:
            self.add('E', words, reason, 'gh release create')
        elif groups[:2] == ['release', 'edit']:
            if any(re.fullmatch(r'--draft=(?:false|f|0)', a, re.IGNORECASE) for a in rest):
                self.add('E', words, reason, 'gh release edit --draft=false')

    def gh_api(self, words, args, reason, dirs):
        writing, segments, fields, has_input, texts, files, _ = self.api(args)
        if segments[:1] == ['graphql']:
            read = [self._read(name, directory) for name in files for directory in dirs]
            bodies = list(texts) + [body for body in read if body]
            if any(GH_GQL_MERGE.search(body) for body in bodies) or any(body is None for body in read):
                self.add('M', words, reason, 'gh api graphql')   # a body from the standard input cannot be read: refused
            return
        if writing and segments and segments[-1] in ('merge', 'merges'):
            self.add('M', words, reason, '/'.join(segments))
            return
        if self._api_common(words, writing, segments, reason):
            return
        if writing and 'contents' in segments and self._branch_field(fields, has_input):
            self.add('R', words, reason, '/'.join(segments))

    def _read(self, name, directory):
        """The text of a body file (up to 64 KiB) relative to `directory`, or `None` when it cannot be read safely: the standard input, a variable,
        a missing or unreadable file, a FIFO, a device or a directory (never opened: opening a FIFO without a writer hangs)."""
        if not name or name == '-' or _unknown(name):
            return None
        path = self.join(directory, name)
        if path is None:
            return None
        try:
            import stat
            if not stat.S_ISREG(os.stat(path).st_mode):
                return None
            with open(path, encoding='utf-8', errors='replace') as handle:
                return handle.read(FILE_LIMIT)
        except (OSError, TypeError, ValueError):
            return None

    def glab(self, words, args, reason, dirs):
        first, after = self._groups(args, {'-R', '--repo', '--hostname'}, 1)
        if first == ['api']:
            self.glab_api(words, after, reason)
            return
        groups, rest = self._groups(args, {'-R', '--repo', '--hostname'}, 2)
        if groups[:2] == ['mr', 'checkout']:
            self.taint(dirs, {'head', 'config'})
        elif groups[:1] == ['mr'] and groups[1:2] and groups[1] in ('merge', 'accept'):
            self.add('M', words, reason, 'glab mr ' + groups[1])
        elif groups[:2] == ['release', 'create']:
            self.add('E', words, reason, 'glab release create')

    def glab_api(self, words, args, reason):
        writing, segments, fields, has_input, _, _, method = self.api(args)
        if writing and segments and segments[-1] == 'merge':
            self.add('M', words, reason, '/'.join(segments))
            return
        if self._api_common(words, writing, segments, reason):
            return
        for k in range(len(segments)):
            if segments[k:k + 2] == ['repository', 'branches'] and method == 'DELETE':
                from urllib.parse import unquote
                branch = unquote('/'.join(segments[k + 2:]))
                if not branch or _unknown(branch) or self.is_protected(branch):
                    self.add('R', words, reason, '/'.join(segments))
                return
            if segments[k:k + 2] == ['repository', 'commits'] and writing:
                tail = segments[k + 2:]
                if (not tail or (len(tail) == 2 and tail[1] in ('cherry_pick', 'revert'))) and self._branch_field(fields, has_input):
                    self.add('R', words, reason, '/'.join(segments))
                return
            if segments[k:k + 2] == ['repository', 'files'] and writing:
                if self._branch_field(fields, has_input):
                    self.add('R', words, reason, '/'.join(segments))
                return

    def az(self, words, args, reason):
        groups, rest = self._groups(args, {'-o', '--output', '--query', '--subscription'}, 3)
        if groups[:1] != ['repos'] or len(groups) < 3:
            return
        if groups[1] == 'ref' and groups[2] in ('delete', 'update'):
            self.add('R', words, reason, 'az repos ref ' + groups[2])
            return
        if groups[1] != 'pr' or groups[2] not in ('update', 'create'):
            return
        tail = rest
        for k, a in enumerate(tail):
            name, eq, value = a.partition('=')
            if len(name) >= 4 and '--auto-complete'.startswith(name):
                self.add('M', words, reason, 'az repos pr %s --auto-complete' % groups[2])
                return
            if groups[2] == 'update' and len(name) >= 4 and '--status'.startswith(name):
                value = value if eq else (tail[k + 1] if k + 1 < len(tail) else '')
                if value.lower() == 'completed' or _unknown(value):
                    self.add('M', words, reason, 'az repos pr update --status completed')
                    return


def publish_findings(command, cwd, delivery, base, environ=None):
    """`[(rule code, shown command, exception reason or None, detail)]` of the publish boundary; `[]` fast (no process) for a text without git/gh/glab/az."""
    # two readings: the one of the shell (`g\it` is `git`) and the one of an `env -S` string, where `\_`, `\c`, `\n` and `\t` end the word before them
    readings = (command, re.sub(r'\\[_cnt]', ' ', command))
    if not any(PUBLISH_WORD.search(re.sub(r'[\\\'"]', '', text)) for text in readings):   # quotes and backslashes go first: `gi""t` is `git`
        return []
    checker = Publish(cwd, delivery, base, os.environ if environ is None else environ)
    checker.walk(command)
    return checker.findings


def publish_message(found, agent, missing_quote=False):
    rules = list(dict.fromkeys(PUBLISH_RULES[code] for code, _, _, _ in found))
    code, shown, _, detail = found[0]
    lines = ['Zablokowano (guard-commands, granica publikacji): ' + ', '.join(rules) + ' (' + detail + '): ' + shown]
    if any(item[0] == 'U' for item in found):
        lines.append('Cel pusha nierozstrzygalny: podaj jawny refspec źródło:cel (np. `git push origin feat:feat`), bez zmiany gałęzi lub konfiguracji pusha w tej samej komendzie.')
    if any(item[0] == 'P' for item in found):
        lines.append('W dostawie pr zmiany trafiają na gałąź chronioną przez PR, nie pushem.')
    if agent:
        lines.append('Jesteś podumysłem: wyjątek SKILLSYNC_GUARD_EXCEPT nie dotyczy podumysłów; zgłoś to sesji głównej.')
    else:
        lines.append('Wyjątek wolno dodać tylko po jawnym poleceniu użytkownika: ' + EXCEPT_VAR + "='<powód>' <komenda>; ślad trafia do .skillsync/hook-exceptions.jsonl. "
                     'Dla merge powód musi zawierać cytat polecenia użytkownika w cudzysłowie („…” albo "…").')
        if missing_quote:
            lines.append('Powód wyjątku nie zawiera cytatu polecenia użytkownika (niepusty fragment w „…” albo "…"): merge odmówiony.')
    return '\n'.join(lines)


def publish_verdict(command, payload, delivery, base):
    """`(message or None, [exception reasons used])`: the refusal of the publish boundary for a hook call, or the exceptions that let it through."""
    agent = payload.get('agent_id')
    agent = isinstance(agent, str) and bool(agent)
    found = publish_findings(command, payload.get('cwd'), delivery, base)
    found = [item for item in found if item[0] != 'P' or delivery != 'direct']
    if not found:
        return None, []
    if agent:
        return publish_message(found, True), []
    refused = [item for item in found if not item[2] or (item[0] == 'M' and not has_quote(item[2]))]
    if refused:
        missing = any(item[0] == 'M' and item[2] and not has_quote(item[2]) for item in refused)
        return publish_message(refused, False, missing), []
    return None, list(dict.fromkeys(item[2] for item in found))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    mode, allow = 'deny', []
    tests_mode, wide_modules, wrappers = 'off', 25, []
    attribution_mode = 'on'
    sub_mode = 'off'
    publish, delivery, base = 'off', 'pr', None   # an entry without `--publish-boundary` (written before 2.1.0) works as before
    i = 0
    while i < len(argv):
        if argv[i] == '--publish-boundary' and i + 1 < len(argv) and not argv[i + 1].startswith('--'):
            publish = 'off' if argv[i + 1] == 'off' else 'deny'   # an unknown value is the stricter one
            i += 2
        elif argv[i] == '--delivery' and i + 1 < len(argv) and not argv[i + 1].startswith('--'):
            delivery = 'direct' if argv[i + 1] == 'direct' else 'pr'
            i += 2
        elif argv[i] == '--base' and i + 1 < len(argv) and not argv[i + 1].startswith('-'):
            base = argv[i + 1].strip() or None
            i += 2
        elif argv[i] == '--mode' and i + 1 < len(argv):
            mode = argv[i + 1]
            i += 2
        elif argv[i] == '--allow' and i + 1 < len(argv):
            allow.append(argv[i + 1])
            i += 2
        elif argv[i] == '--tests' and i + 1 < len(argv):
            tests_mode = argv[i + 1]
            i += 2
        elif argv[i] == '--wide-modules' and i + 1 < len(argv):
            try:
                wide_modules = int(argv[i + 1]) if int(argv[i + 1]) >= 2 else 25
            except ValueError:
                wide_modules = 25
            i += 2
        elif argv[i] == '--attribution' and i + 1 < len(argv):
            attribution_mode = argv[i + 1]
            i += 2
        elif argv[i] == '--subagent-commit' and i + 1 < len(argv) and not argv[i + 1].startswith('--'):
            sub_mode = argv[i + 1] if argv[i + 1] in ('warn', 'deny') else 'off'
            i += 2
        elif argv[i] == '--wrapper' and i + 1 < len(argv):
            wrappers.append(argv[i + 1])
            i += 2
        else:
            i += 1
    if mode != 'deny' and tests_mode != 'warn' and attribution_mode != 'on' and sub_mode == 'off' and publish != 'deny':
        return 0
    boundary = None
    published = []          # the exception reasons that let the publish boundary through (logged only when the command is not refused later)
    publish_error = None
    try:
        payload = json.loads(sys.stdin.buffer.read().decode('utf-8', 'replace'))
        if not isinstance(payload, dict) or payload.get('tool_name') != 'Bash':
            return 0
        tool_input = payload.get('tool_input') or {}
        command = tool_input.get('command') if isinstance(tool_input, dict) else None
        if not isinstance(command, str) or not command.strip():
            return 0
        agent = payload.get('agent_id')
        boundary = subagent_violation(command) if sub_mode != 'off' and isinstance(agent, str) and agent else None   # a non-string `agent_id` is not a sub-agent
        if attribution_mode == 'on':   # the ban on AI attribution does not depend on `--mode`, takes no exception and never takes the rest down
            try:
                rules = load_attribution()
                hits = attribution_findings(command, payload.get('cwd'), rules) if rules else []
            except Exception:  # noqa: BLE001 - fail-open
                hits = []
            if hits:
                print(attribution_message(hits), file=sys.stderr)
                if boundary and sub_mode == 'deny':
                    print(subagent_message(boundary), file=sys.stderr)
                return 2
        try:
            quick = quick_action_findings(command, payload.get('cwd'))
        except Exception:  # noqa: BLE001 - fail-open
            quick = []
        if quick:
            print(quick_action_message(quick), file=sys.stderr)
            if boundary and sub_mode == 'deny':
                print(subagent_message(boundary), file=sys.stderr)
            return 2
        if push_gate_violation(command):   # like the attribution ban and the feedback gate: does not depend on `--mode`
            print(push_gate_message(), file=sys.stderr)
            return 2
        if feedback_provider_violation(command):   # does not depend on `--mode`: a request to a foreign tracker needs the consent of the user
            print(feedback_provider_message(), file=sys.stderr)
            return 2
        if publish == 'deny':   # the publish boundary (D2): main session and sub-agents, whatever `--mode`; its own failure is fail-open, but never silent
            try:
                refusal, published = publish_verdict(command, payload, delivery, base)
            except Exception as error:  # noqa: BLE001
                refusal, published = None, []
                publish_error = 'guard-commands: blad granicy publikacji, komenda przepuszczona bez jej sprawdzenia (%s: %s)' % (type(error).__name__, error)
                print(publish_error, file=sys.stderr)
            if refusal:
                print(refusal, file=sys.stderr)
                if boundary and sub_mode == 'deny':
                    print(subagent_message(boundary), file=sys.stderr)
                return 2
        findings = []
        if mode == 'deny':
            guard = Guard(payload.get('cwd'), payload.get('scratchpad_dir'), allow, os.environ)
            findings = guard.walk(command)
    except Exception as error:  # fail-open: the hook's own failure never blocks the work
        if boundary and sub_mode == 'deny':   # the boundary was already found: fail-open only where nothing was detected
            print(subagent_message(boundary), file=sys.stderr)
            return 2
        print('guard-commands: blad hooka, komenda przepuszczona (%s: %s)' % (type(error).__name__, error), file=sys.stderr)
        return 0
    if findings:
        refused = [item for item in findings if not item[4]]
        if refused:
            print(message(refused, payload.get('agent_id'), id(refused[0][1]) in guard.moved), file=sys.stderr)
            return 2   # the refusal of deletion comes first and does not depend on the test part
        if boundary and sub_mode == 'deny':   # the boundary comes before the exception log: a refused command must not leave an entry
            print(subagent_message(boundary), file=sys.stderr)
            return 2
        log_exception(guard.root, payload, command, '; '.join(dict.fromkeys(item[4] for item in findings)), findings)
    if boundary and sub_mode == 'deny':
        print(subagent_message(boundary), file=sys.stderr)
        return 2
    if published:
        log_exception(Guard.project_root(os.path.realpath(payload.get('cwd') or os.getcwd())), payload, command, '; '.join(published), [('publish',)])
    text = subagent_message(boundary, executed=True) if boundary else None   # sub_mode == 'warn'
    if publish_error:   # the model sees that the boundary did not check this command
        text = text + ' ' + publish_error if text else publish_error
    if tests_mode == 'warn':
        tests_text, excused = test_warning(command, payload, wide_modules, wrappers)
        try:
            if excused:
                log_exception(Guard.project_root(os.path.realpath(payload.get('cwd') or os.getcwd())), payload, command, '; '.join(dict.fromkeys(excused)), [('tests',)])
        except Exception:  # noqa: BLE001 - the test part never takes the hook down
            pass
        if tests_text:
            text = text + ' ' + tests_text if text else tests_text   # ONE output: two JSON documents on stdout would not parse
    if UNREAD:
        unread = ('Uwaga (guard-commands): napisy `env -S` zagnieżdżone ponad budżet rozbioru; tej komendy hak nie przeczytał i przepuścił ją bez sprawdzenia.')
        text = text + ' ' + unread if text else unread
    try:
        if text:
            emit_warning(text)
    except Exception:  # noqa: BLE001 - the warning never takes the hook down
        pass
    return 0


def utf8_streams():
    """UTF-8 on stdout and stderr whatever the code page of a redirected stream (Windows: cp1250, cp852); never fails. Standalone copy of `fsutil.ensure_utf8_streams` (library scripts do not import the package)."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding='utf-8', errors='replace')
        except (AttributeError, ValueError, OSError):
            pass


if __name__ == '__main__':
    utf8_streams()
    sys.exit(main())
