"""180-J1: the PreToolUse hook that refuses permanent deletion (`library/hooks/guard-commands.py`) and its generation.

Three layers: the command classifier on a table of commands (today's work included, with the expected verdict of each), the hook
protocol (stdin JSON -> exit code, stderr, the exception trail), and `link`/`doctor` (entry in the host settings, backup,
idempotence, removal, projects without the agent flow untouched). Every project here is a temporary one with isolated state.
"""
import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layers_helpers import needs_sh, transitional_config  # noqa: E402
from test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402
from time_scale import scaled  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / 'library' / 'hooks' / 'guard-commands.py'
spec = importlib.util.spec_from_file_location('guard_commands', HOOK)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

WORK = '/home/user/Repos/proj'
SCRATCH = '/tmp/session/scratchpad'
ENV = {'HOME': '/home/user', 'SCRATCH': SCRATCH, 'TMPDIR': '/tmp'}

# (command, verdict): True = refused, False = allowed, 'EXC' = refused but carries an approved one-time exception.
TABLE = [
    # today's work (the table of the spec)
    ('python3 -m unittest tests.test_ci_verdict tests.test_alert_sh tests.test_linux_run', False),
    ('cd tools && python3 -m unittest tests.a tests.b tests.c', False),
    ('python3 -m unittest discover -s tools/tests -p "test_*.py"', False),  # a wide test run is part (a), not this hook
    ('flock /var/lock/job.lock systemd-run --user --scope -p MemoryMax=4G python3 -m unittest discover -s tests', False),
    ("ssh remote-host 'python -m unittest discover'", False),
    ("ssh remote-host 'rm -rf C:/x'", False),
    ('command rm -f /tmp/mm.bak', False),
    ('rm -f $SCRATCH/x.py', False),
    ('command rm -rf ~/work/wt/FULL-copy-1', True),
    ('command rm -rf /home/user/work/wt/E2E-copy-2', True),
    ('git worktree remove ~/work/wt/F1', False),
    ('git worktree remove --force ~/work/wt/F1', True),
    ('git worktree remove -f ~/x/F', True),
    ('git clean -fd', True),
    ('git clean -n', False),
    ('git clean -fdx -e keep', True),
    ('git -C /tmp/worktree clean -fd', False),
    ('rm -rf node_modules', False),
    ('rm -rf src/__pycache__ dist build', False),
    ('rm -rf src', True),
    ('rm -rf *', True),
    ('rm -rf /tmp/a /srv/data/b', True),
    ('grep -rn "rm -rf" docs', False),
    ('echo "git clean -fd"', False),
    ("echo 'rm -rf /'", False),
    ('git commit -m "docs: git worktree remove --force and rm -rf x"', False),
    ("cat <<'EOF'\nrm -rf /\nEOF\ncat x", False),
    ('cat <<EOF > f.txt\nrm -rf /\nEOF', False),
    ('cat <<-EOF\n\trm -rf /\n\tEOF\nls', False),
    ('# rm -rf /\nls', False),
    ('python3 scripts/check_skips.py run.log', False),
    ('python3 -m py_compile skillsync_workflow/*.py', False),
    # forms that must be seen
    ("bash -c 'cd x && rm -rf y'", True),
    ('sh -c "rm -rf y"', True),
    ('eval "rm -rf y"', True),
    ('echo $(rm -rf zzz)', True),
    ('timeout 5 rm -rf src', True),
    ('timeout 5 rm -rf build', False),
    ('sudo rm -rf /var/lib/x', True),
    ('env X=1 rm -rf src', True),
    ('\\rm -rf src', True),
    ('/bin/rm -rf src', True),
    ('rm -R src', True),
    ('rm --recursive --force src', True),
    ('rm -rf -- src', True),
    ('ls && rm -rf src', True),
    ('ls | xargs rm -rf', True),
    ('find . -name "*.pyc" -delete', False),
    ('find . -type d -name __pycache__ -delete', False),
    ('find . -name "*.pyc" -name "*.pyo" -delete', False),
    ('find . -name "*.txt" -delete', True),
    ('find . -delete', True),
    ('find . -name "*.pyc" -o -name "*.txt" -delete', True),
    ('find . -name "*.pyc" -not -path "./keep/*" -delete', True),
    ('find . -name "*.pyc" -exec rm -rf {} +', True),
    ('find /tmp/q -delete', False),
    ('find . -type d -name x -exec rm -rf {} +', True),
    ('python3 -c \'import shutil; shutil.rmtree("x")\'', True),
    ('Remove-Item -Recurse -Force src', True),
    ('rd /s /q src', True),
    ('rm -rf src 2>&1 > /dev/null', True),
    # temporary paths and variables
    ('rm -rf /tmp/x', False),
    ('rm -rf $TMPDIR/x', False),
    ('rm -rf ' + SCRATCH + '/run', False),
    ('rm -rf $SCRATCH/run', False),
    ('d=$(mktemp -d); touch $d/a; rm -rf "$d"', False),
    ('rm -rf $(mktemp -d)', False),
    ('rm -rf $UNKNOWN_VARIABLE/x', True),
    ('rm -rf /tmp/../srv/data', True),
    # no recursion, other tools
    ('rm file.txt', False),
    ('rm -f a.txt b.txt', False),
    ('trash -- src', False),
    ('make test && echo done', False),
    # wrappers and option shapes (review of the first version)
    ('timeout -k 5 10 rm -rf src', True),
    ('timeout --signal KILL 10 rm -rf src', True),
    ('nice -n 5 rm -rf src', True),
    ('env -i rm -rf src', True),
    ('env --unset X rm -rf src', True),
    ("env -S 'rm -rf src'", True),
    ('sudo -u bob rm -rf src', True),
    ('sudo -nu bob rm -rf src', True),
    ('sudo --user bob rm -rf src', True),
    # CORE-2100-SEC S-8: every option of sudo that takes a value; its value is not the command
    ('sudo -D /x rm -rf src', True),
    ('sudo -nD /x rm -rf src', True),
    ('sudo -R /x rm -rf src', True),
    ('sudo -T 5 rm -rf src', True),
    ('sudo --chroot /x rm -rf src', True),
    ('sudo --command-timeout 5 rm -rf src', True),
    # an attached value ends the group of short options: the next word is the command
    ('sudo -uroot rm -rf src', True),
    ('sudo -nuroot rm -rf src', True),
    ('sudo -D/srv/project rm -rf src', True),
    ('sudo -unat rm -rf src', True),
    ('doas -ubob rm -rf src', True),
    ('sudo -uroot rm -rf node_modules', False),
    ('xargs --max-args 1 rm -rf', True),
    ('stdbuf -o L rm -rf src', True),
    ("flock -c 'rm -rf src' /var/lock/job.lock", True),
    ("flock /var/lock/job.lock -c 'rm -rf src'", True),
    ('flock /var/lock/job.lock rm -rf src', True),
    ('flock /var/lock/job.lock python3 -m unittest tests.a', False),
    ('time -p rm -rf src', True),
    ('command -p rm -rf src', True),
    ('rm --rec src', True),
    ('rm -fr src', True),
    ('git clean --force -d', True),
    ('git clean -ffdx', True),
    ('git clean -fd build/', False),
    ('git clean -fd src/', True),
    ('git -C /tmp/w clean -fdx', False),
    ('find -L . -delete', True),
    ('function f { rm -rf src; }', True),
    ('powershell -Command "Remove-Item -Recurse -Force src"', True),
    ('pwsh -c "Remove-Item -Rec src"', True),
    ('cmd /c "rd /s /q src"', True),
    # not deletions of untracked data / other tools
    ('git rm -r --cached x', False),
    ('docker rm -f c', False),
    ('kubectl delete pod x', False),
    ('npm rm left-pad', False),
    ('pip uninstall -y x', False),
    # heredocs, arithmetic and substitutions that must not hide later commands
    ('n=$((1<<4))\nrm -rf src', True),
    ('(( x << 2 ))\nrm -rf src', True),
    ('cat <<\\EOF\nrm -rf /\nEOF\nrm -rf src', True),
    ("git commit -m \"$(cat <<'EOF'\nfix rm -rf thing\nEOF\n)\"", False),
    ("git commit -m \"$(cat <<'EOF'\nfix\nEOF\n)\" && rm -rf src", True),
    # review S-2/3 M1: bash ends a heredoc also at the line `EOF)`; the commands after the substitution stay visible
    ("git commit -m \"$(cat <<'EOF'\nfix: don't\nEOF)\" && rm -rf src", True),
    ("git commit -m \"$(cat <<-EOF\n\tfix: x\n\tEOF)\" && rm -rf src", True),
    ("git commit -m \"$(cat <<'EOF'\nfix: don't\nEOF)\" && rm -rf node_modules", False),
    ('cat <<< "rm -rf /"', False),
    ('x=$(( 1 << 2\n))\nrm -rf src', True),
    ("x=$(echo a # it's\n) && rm -rf src", True),   # the apostrophe of a comment hides nothing (the `)` row below pins the comment skip)
    ('cd /tmp/x && v=$(echo # )\ncd /home/user/other) && rm -rf y', False),   # the `)` of a comment does not close the substitution
    ('echo "$(cat <<< "it\'s")" && rm -rf src', True),
    # temporary paths: variables, cd, the temp root itself, escapes
    ('export T=$(mktemp -d); rm -rf "$T"', False),
    ('local d=$(mktemp -d); rm -rf $d', False),
    ('d=/x; d=$(mktemp -d); rm -rf $d', False),
    ('cd /tmp/x && rm -rf y', False),
    ('cd /tmp/x && cd /home/user/other && rm -rf y', True),
    ('rm -rf /tmp/w.$$', False),
    ('rm -rf "$(pwd)/build"', False),
    ('rm -rf /tmp', True),
    ('rm -rf /tmp/foo-*', False),
    ('rm -rf /tmp/a*/cache', False),
    ('rm -rf build*', True),
    ('git clean -fdx -e build', True),
    ('git clean -fd -e keep', True),
    ('python3 tool.py --note rmtree', False),
    ('(cd /tmp/x); rm -rf y', False),  # known limit, see the hook header
    ('rm -rf /tmp/*', True),
    ('rm -rf $TMPDIR/*', True),
    ('rm -rf /tmp/{a,b}', False),
    ('rm -rf /tmp/{a,../srv/data/x}', True),
    ('rm -rf build/{x,../../src}', True),
    ('rm -rf /tmp/*/../../srv/data', True),
    ('rm -rf "$(mktemp -d)"/../..', True),
    ('rm -rf src/build/../../important', True),
    ('rm -rf build/../src', True),
    ('rm -rf /run/user/%d' % (os.getuid() if hasattr(os, 'getuid') else 1000), True),
    # one-time exception approved by the user
    ("SKILLSYNC_GUARD_EXCEPT='zgoda w oknie wyboru' rm -rf src", 'EXC'),
    ("SKILLSYNC_GUARD_EXCEPT='' rm -rf src", True),
]


# CORE-2101-A9 K6: options of the wrappers that hid the real command from the guards. One table for the four consumers of `strip_wrappers` (this module,
# the sub-agent boundary, the push gate, the publish boundary). `{}` is the place of the command that really runs. The arity of every option was checked
# on the real tools (systemd 262, coreutils 9.12, util-linux 2.42.4, findutils 4.11, bash 5, sudo 1.9.17p2); GNU `time` was not installed there, its
# rows follow the GNU time manual.
WRAPPER_OPTIONS = (
    # systemd-run: -G/--collect and -d/--same-dir take no value; --uid/--gid take one (separate or attached)
    'systemd-run --user --scope -G {}',
    'systemd-run --user --scope -d {}',
    'systemd-run --user --scope -qG {}',
    'systemd-run --user --scope --collect {}',
    'systemd-run --user --scope --same-dir {}',
    'systemd-run --scope --uid nobody {}',
    'systemd-run --scope --uid=nobody {}',
    'systemd-run --scope --gid nogroup {}',
    'systemd-run --scope --gid=nogroup {}',
    # env: grouped -C/-u take the next word or the rest of the group; -S/--split-string carry the command in their value
    'env -i {}',
    'env -iC /srv {}',
    'env -iC/srv {}',
    'env -iu HOME {}',
    'env -iuHOME {}',
    "env -S '{}'",
    "env -S'{}'",
    "env -iS '{}'",
    "env -iS'{}'",
    "env --split-string '{}'",
    "env --split-string='{}'",
    "env '--split-string=timeout 5' {}",
    # nice, ionice
    'nice --adjustment 5 {}',
    'nice --adjustment=5 {}',
    'ionice --class idle {}',
    'ionice --class=idle {}',
    'ionice -t --class 3 {}',
    # xargs: --max-lines/--eof (and -l/-e) take a value only attached
    'xargs --max-lines {}',
    'xargs --max-lines=1 {}',
    'xargs --eof {}',
    'xargs --eof=END {}',
    'xargs -l {}',
    'xargs -l1 {}',
    'xargs -e {}',
    'xargs -eEND {}',
    # the builtin `exec`: -c and -l take no value, -a takes one
    'exec -c {}',
    'exec -cl {}',
    'exec -a name {}',
    'exec -aname {}',
    'exec -cla name {}',
    'exec -claname {}',
    # GNU time
    '/usr/bin/time -v {}',
    '/usr/bin/time -p {}',
    '/usr/bin/time -o time.log {}',
    '/usr/bin/time -otime.log {}',
    '/usr/bin/time -vo time.log {}',
    '/usr/bin/time --output time.log {}',
    '/usr/bin/time --output=time.log {}',
    'command time -o time.log {}',
    # sudo: unambiguous abbreviations of the long options that take a value ...
    'sudo --us root {}',
    'sudo --us=root {}',
    'sudo --gr wheel {}',
    'sudo --gr=wheel {}',
    'sudo --ho box {}',
    'sudo --ho=box {}',
    'sudo --pro secret {}',
    'sudo --pro=secret {}',
    'sudo --chd /srv {}',
    'sudo --chd=/srv {}',
    'sudo --chr /srv {}',
    'sudo --chr=/srv {}',
    'sudo --com 5 {}',
    'sudo --com=5 {}',
    'sudo --ro staff_r {}',
    'sudo --ro=staff_r {}',
    'sudo --ty staff_t {}',
    'sudo --ty=staff_t {}',
    'sudo --clo 5 {}',
    'sudo --clo=5 {}',
    'sudo --oth nobody {}',
    'sudo --oth=nobody {}',
    # ... and of those without a value (`--preserve-env` takes one only attached)
    'sudo --non {}',
    'sudo --stdi {}',
    'sudo --preserve-g {}',
    'sudo --preserve-e {}',
    'sudo --preserve-e=HOME {}',
)
# The option does not take the next word: that word is the command which runs, and the text after it is only its arguments.
WRAPPER_VALUE_NOT_TAKEN = (
    'xargs --max-lines 1 {}',
    'xargs --eof END {}',
    'xargs -l 1 {}',
    'xargs -e END {}',
    'sudo --preserve-e HOME {}',
    'systemd-run --user --scope -G true {}',
    'systemd-run --user --scope -d true {}',
)


def wrapper_rows(command):
    """`[(text, refused)]` of the wrapper table for one guarded command. Every wrapper has a refused row (the command is seen behind it) and a passing
    one (`echo <command>`: a reader that skips one word too many drops `echo` and refuses it)."""
    rows = []
    for template in WRAPPER_OPTIONS:
        rows += [(template.format(command), True), (template.format('echo ' + command), False)]
    return rows + [(template.format(command), False) for template in WRAPPER_VALUE_NOT_TAKEN]


# CORE-2101-A9: the other options in the arity table of the hook, each with a form in which a wrong arity hides the command (or refuses its arguments).
# Checked on the same tools as above; `env -P` and `xargs -J` exist only in the BSD tools (macOS), GNU rejects them.
WRAPPER_OTHER_OPTIONS = (
    "/usr/bin/time -f'%es to' {}",   # the format ends with a letter of an option that takes a value
    'env -au {}',
    'env -amenu {}',
    'env -P/opt/gnu {}',
    'env --chdir /srv {}',
    'env -uSx {}',   # the `S` belongs to the name that `-u` removes
    'env -aSx {}',
    "env -S 'nice -n' 5 {}",   # the split string takes one word; the words after it follow its content
    'ionice -c 3 {}',
    'ionice -n 4 {}',
    'setsid -f {}',
    'xargs -I X {}',
    'xargs -n 1 {}',
    "xargs -d ',' {}",
    'xargs -P 2 {}',
    'xargs -L 1 {}',
    'xargs -s 99 {}',
    'xargs -E END {}',
    'xargs -a args.txt {}',
    'xargs --max-procs 2 {}',
    "xargs --delimiter ',' {}",
    'xargs --arg-file args.txt {}',
    'xargs --max-chars 99 {}',
    'xargs -iNAME {}',
    'xargs -eDONE {}',
    'xargs -JNAME {}',
    'systemd-run --user -u job {}',
    'systemd-run --user -E HOME {}',
    'systemd-run -Mdesktop {}',
    'systemd-run -Hdesktop {}',
    'systemd-run -Cdesktop {}',
    'systemd-run --user -p MemoryMax=4G {}',
    'systemd-run --user --property MemoryMax=4G {}',
    'systemd-run --user --unit job {}',
    'systemd-run --user --slice job.slice {}',
    'systemd-run --user --setenv HOME {}',
    'systemd-run --user --description job {}',
    'systemd-run --user --working-directory /srv {}',
)
TABLE += [row for template in WRAPPER_OTHER_OPTIONS
          for row in ((template.format('rm -rf src'), True), (template.format('echo rm -rf src'), False))]
TABLE += [
    # without `-S` a quoted text is the name of one program, not a command line
    ("env -i 'rm -rf src'", False),
    # the word after `-p` is a process id (`ionice` rejects this one and runs nothing)
    ('ionice -p rm -rf src', False),
    # a property of a unit is not an assignment of the command: it carries no exception
    ('systemd-run --scope -p SKILLSYNC_GUARD_EXCEPT=x rm -rf src', True),
    ('systemd-run --scope --property SKILLSYNC_GUARD_EXCEPT=x rm -rf src', True),
    # a few levels of `-S` inside `-S` are still read (see `Protocol.test_deeply_nested_split_strings_do_not_stall_the_hook`)
    ('env -S-S-Srm -rf src', True),
    ('env -S-S-S-S-Srm -rf src', True),
    ('env -S-S-S-S-Secho rm -rf src', False),
]


# CORE-2101-A9 review: how `env` reads the text of `-S` (checked on coreutils 9.12 with `echo`, `printf` and `printenv`). `(string, words after it,
# refused)`; `{}` is the guarded command, `{_}` the same command with `\_` between its words. `A9_UNSET` is a variable that is not set.
SPLIT_STRING_TEXTS = (
    ('# x', '{}', True),               # a word that starts with `#` ends the string: the words after it are the command
    ('-i # x', '{}', True),
    ('\\c x', '{}', True),             # `\c` ends the string
    ('-i\\c junk', '{}', True),
    ('{_}', '', True),                 # `\_` separates words
    ('${A9_UNSET} {}', '', True),      # a word that is only an unset variable disappears
    ('${A9_UNSET}', '{}', True),
    ('A9=a#b {}', '', True),           # `#` inside a word is a character of the word
    ('{} # keep', '', True),
    ('# {}', 'echo ok', False),
    ('echo # x', '{}', False),
    ('echo\\c x', '{}', False),
    ('echo\\_{_}', '', False),
    ('"{_}"', '', False),              # in double quotes `\_` is a space of one word: the name of a program, not a command line
    ('${A9_UNSET} echo {}', '', False),
)
SPLIT_STRING_FORMS = ('env -S{}', 'env -S {}', 'env --split-string={}')
# many empty `-S` strings cost nothing and hide nothing
EMPTY_SPLIT_STRINGS = tuple('env ' + "-S '' " * count for count in (13, 20)) + ('env ' + '--split-string= ' * 13,)
# after `--` the next word is the command, also when it starts with `-` (each wrapper then fails to run `-v`)
DASH_DASH_WRAPPERS = ('command', 'exec', 'setsid', 'time', 'nice', 'ionice', 'xargs', 'systemd-run --user --scope', 'env', 'sudo')


def string_rows(command):
    """`[(text, refused)]` of the quotes, escapes and blanks inside a `-S` string (checked on coreutils 9.12 with `printf` in place of the command)."""
    head, tail = command.split(' ', 1)
    read = ['${A9_UNSET}${A9_OTHER} ' + command]                    # a word of several unset variables disappears
    read += [command.replace(' ', blank) for blank in '\t\n\v\f\r']   # every blank separates words
    read += [' ' + command,                                            # a leading blank makes no empty word
             f'"{head}" {tail}', f"'{head}' {tail}",                   # quotes are removed
             'bash -c "%s"' % command.replace(' ', '\\_'),             # in double quotes `\_` is a space,
             'bash -c "%s"' % command.replace(' ', '\\t'),             # `\t` a tab
             'bash -c "true\\n%s"' % command,                          # and `\n` a new line of the script
             "bash -c '%s\\\\%s'" % (command[0], command[1:]),         # in single quotes `\\` is one backslash
             "bash -c '%s\\'\\'%s'" % (command[0], command[1:])]       # and `\'` a quote
    kept = [f'"{command}" -x',                                         # a quoted text is one word: the name of a program
            "bash -c '%s'" % command.replace(' ', '\\_')]              # single quotes keep `\_`: the shell reads one word
    rows = [('env -S ' + shlex.quote(text), True) for text in read] + [('env -S ' + shlex.quote(text), False) for text in kept]
    rows += [(form.format(shlex.quote(head + '\\c')) + ' ' + tail, True) for form in SPLIT_STRING_FORMS]   # `\c` right after a word
    # `#` after nothing but unset variables starts a comment; a set variable (`PATH`) makes the `#` a character of the word
    rows += [("env -S '${A9_UNSET}# x' " + command, True),
             ('env -S ' + shlex.quote('-u ${A9_UNSET}x#y ' + command), True),   # text after the variable: the `#` is no comment
             ("env -S '${PATH}# x' " + command, False), ("env -S '${PATH}${A9_UNSET}# x' " + command, False)]
    # without `-S` nothing is expanded: a word that only starts like a variable is the name of a program (no `S` in it: it would read as the option)
    return rows + [("env '${A9_NO}x' " + command, False)]


def review_rows(command):
    """`[(text, refused)]` of the findings of the A-1 review for one guarded command."""
    escaped = command.replace(' ', '\\_')

    def fill(text):
        return text.replace('{_}', escaped).replace('{}', command)

    rows = []
    for text, after, refused in SPLIT_STRING_TEXTS:
        for form in SPLIT_STRING_FORMS:
            rows.append(((form.format("'%s'" % fill(text)) + ' ' + fill(after)).strip(), refused))
    for prefix in EMPTY_SPLIT_STRINGS:
        rows += [(prefix + command, True), (prefix + "-S '%s'" % command, True), (prefix + 'echo ' + command, False)]
    for wrapper in DASH_DASH_WRAPPERS:
        rows += [(f'{wrapper} -- {command}', True), (f'{wrapper} -- -v {command}', False)]
    return rows + string_rows(command)


def verdict(command, allow=()):
    findings = guard.Guard(WORK, SCRATCH, list(allow), ENV).walk(command)
    if findings and all(item[4] for item in findings):
        return 'EXC'
    return bool(findings)


class Classifier(unittest.TestCase):
    def test_table(self):
        for command, expected in TABLE:
            with self.subTest(command=command):
                self.assertEqual(verdict(command), expected)

    def test_wrapper_options_do_not_hide_a_deletion(self):
        for command, expected in wrapper_rows('rm -rf src'):
            with self.subTest(command=command):
                self.assertEqual(verdict(command), expected)

    def test_split_string_semantics_and_end_of_options(self):
        for command, expected in review_rows('rm -rf src'):
            with self.subTest(command=command):
                self.assertEqual(verdict(command), expected)

    def test_project_allow_entries(self):
        self.assertEqual(verdict('rm -rf coverage'), True)
        self.assertEqual(verdict('rm -rf coverage', allow=['coverage']), False)
        self.assertEqual(verdict('rm -rf out/cache', allow=['out/cache']), False)
        self.assertEqual(verdict('rm -rf out/other', allow=['out/cache']), True)
        self.assertEqual(verdict('rm -rf /data/scratch/x', allow=['/data/scratch']), False)

    def test_allowed_names_only_count_inside_the_project(self):
        self.assertEqual(verdict('rm -rf /home/user/other/build'), True)
        self.assertEqual(verdict('rm -rf /home/user/Repos/proj/app/build'), False)

    def test_wrapped_remote_and_substituted_text_are_not_commands(self):
        self.assertEqual(verdict('echo "$(echo rm -rf x)"'), False)
        self.assertEqual(verdict('printf "%s" "rm -rf x" | cat'), False)

    def test_unterminated_and_odd_input_never_raises(self):
        for text in ('echo "unterminated', "echo 'x", 'rm -rf $(', 'rm -rf `x', 'cat <<EOF', 'cat <<', 'x=$((1', '((', '))', ')', '$(', '\\', 'rm -rf \\',
                     '', ' ', '\n\n', 'a' * 100000, 'rm -rf ' + 'x ' * 20000, "cat <<'" + 'A' * 5000, 'env -S', 'env -S "\'" rm -rf src', "env -S 'x \\' rm -rf src"):
            with self.subTest(text=text[:30]):
                guard.Guard(WORK, SCRATCH, [], ENV).walk(text)

    def test_random_text_never_raises(self):
        import random
        alphabet = list(' \n\t\'"`$()<>&|;\\{},*?#=-rmgit/.EOF')
        rng = random.Random(7)
        for _ in range(3000):
            text = ''.join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
            guard.Guard(WORK, SCRATCH, [], ENV).walk(text)

    def test_findings_name_the_kind(self):
        found = guard.Guard(WORK, SCRATCH, [], ENV).walk('git worktree remove --force /x/F; rm -rf src')
        self.assertEqual([item[0] for item in found], ['worktree-force', 'rm'])


def names(count, prefix='/tmp/a'):
    return ','.join('%s%d' % (prefix, k) for k in range(count))


class LongBraceLists(unittest.TestCase):
    """CORE-2301-GUARDGAPS: a list of more than 64 words is judged whole: the dangerous word at the end is not cut off, and a list that is too long
    is refused instead of let through."""

    def test_the_word_after_the_64th_is_judged(self):
        for count in (63, 64, 65, 200, 1000):
            with self.subTest(count=count):
                self.assertIs(verdict('rm -rf {%s,/etc/zlo}' % names(count)), True)
                self.assertIs(verdict('rm -rf {%s,/etc/zlo,/tmp/z}' % names(count)), True)
                self.assertIs(verdict('rm -rf {/etc/zlo,%s}' % names(count)), True)

    def test_a_long_list_of_allowed_words_is_allowed(self):
        for count in (65, 1000):
            with self.subTest(count=count):
                self.assertIs(verdict('rm -rf {%s}' % names(count)), False)

    def test_the_dangerous_word_inside_a_word_is_judged(self):
        self.assertIs(verdict('rm -rf /tmp/{%s,../etc/zlo}' % names(80, 'a')), True)
        self.assertIs(verdict('rm -rf {%s,/tmp/x}/zlo' % names(80, '/tmp/a')), False)
        self.assertIs(verdict('rm -rf {%s,/etc}/zlo' % names(80, '/tmp/a')), True)

    def test_many_groups_are_judged_per_group_or_refused(self):
        for count, refused in ((6, False), (8, False), (14, True), (20, True)):   # 2 ** count words
            with self.subTest(count=count):
                text = ''.join('{a,b}' for _ in range(count))
                self.assertIs(verdict('rm -rf /tmp/%s' % text), refused)
                self.assertIs(verdict('rm -rf {/tmp/a,/etc}%s' % text), True)   # one word of the first group leaves the allowed roots
                self.assertIs(verdict('rm -rf {/tmp/a,/tmp/b}%s' % text), refused)
        self.assertIs(verdict('rm -rf {,x}{/etc,y}'), True)   # a later group changes the root
        self.assertIs(verdict('rm -rf {%s}{/etc,y}' % names(80, '/tmp/a')), False)   # `/tmp/a0/etc`: inside the temporary root
        self.assertIs(verdict('rm -rf {%s,/etc}{/x,y}' % names(80, '/tmp/a')), True)

    def test_a_list_over_the_limit_is_refused_and_the_message_is_not_a_crash(self):
        self.assertIs(verdict('rm -rf {%s}' % names(guard.BRACE_TARGET_LIMIT + 10)), True)
        self.assertIs(verdict('rm -rf {%s}{x,y}' % names(guard.BRACE_TARGET_LIMIT // 2 + 10)), True)

    def test_nesting_deeper_than_the_stack_is_refused(self):
        deep = '{a,' * 1500 + '/etc' + '}' * 1500
        self.assertIs(verdict('rm -rf ' + deep), True)
        self.assertIn(guard.BRACE_OVERFLOW, guard.brace_targets(deep))

    def test_a_thousand_groups_are_refused_without_the_stack_or_the_clock(self):
        text = '/tmp/x' + '{a,b}' * 1000
        self.assertIs(verdict('rm -rf /etc ' + text), True)
        self.assertIn(guard.BRACE_OVERFLOW, guard.brace_targets(text))

    def test_many_groups_are_refused_in_time(self):
        """CORE-2301-GUARDGAPS: 100-700 groups `{a,b}` were minutes of work (growth with groups times length): refused before the expansion; the limit
        is generous (a hang is what it catches), not a measure of speed."""
        import time
        for count in (31, 32, 33, 100, 700):
            text = '/tmp/x' + '{a,b}' * count
            started = time.monotonic()
            self.assertIs(verdict('rm -rf ' + text), True)
            self.assertIs(verdict('rm -rf /etc ' + text), True)
            self.assertLess(time.monotonic() - started, scaled(60), count)

    def test_brace_targets_never_cut_the_list(self):
        words = guard.brace_targets('{%s,/etc/zlo}' % names(100))
        self.assertEqual(len(words), 101)
        self.assertIn('/etc/zlo', words)
        self.assertIn(guard.BRACE_OVERFLOW, guard.brace_targets('{%s}' % names(guard.BRACE_TARGET_LIMIT + 1)))


class Protocol(unittest.TestCase):
    def run_hook(self, payload, *args, raw=None, cwd=None):
        text = raw if raw is not None else json.dumps(payload)
        env = {**os.environ, 'HOME': str(cwd or '/'), 'SKILLSYNC_GUARD_TMP_ROOTS': str(self.tmp_root)}
        return subprocess.run([sys.executable, str(HOOK), *args], input=text, capture_output=True, text=True, timeout=30, cwd=cwd, env=env)

    def project(self):
        # the project is under the system temp dir, so the temporary roots are narrowed to <base>/tmproot
        temp = tempfile.TemporaryDirectory(prefix='skillsync-guard-')
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.tmp_root = base / 'tmproot'
        self.tmp_root.mkdir()
        root = base / 'proj'
        (root / '.git').mkdir(parents=True)
        return root

    def bash(self, command, root, **extra):
        return {'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(root), 'session_id': 's1', **extra}

    def test_refusal_is_exit_2_with_a_ready_replacement(self):
        root = self.project()
        done = self.run_hook(self.bash('rm -rf src docs', root), cwd=root)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn('trash -- src docs', done.stderr)
        self.assertIn('SKILLSYNC_GUARD_EXCEPT', done.stderr)
        self.assertIn('AskUserQuestion', done.stderr)
        self.assertEqual(done.stdout, '')
        self.assertNotIn('You are a subagent', done.stderr)

    def test_subagent_is_told_to_report_to_the_main_session(self):
        root = self.project()
        done = self.run_hook(self.bash('rm -rf src', root, agent_id='a1', agent_type='implementer'), cwd=root)
        self.assertEqual(done.returncode, 2)
        self.assertIn('You are a subagent', done.stderr)

    def test_glob_hint_stays_unquoted(self):
        root = self.project()
        done = self.run_hook(self.bash('rm -rf -- *', root), cwd=root)
        self.assertEqual(done.returncode, 2)
        self.assertIn('trash -- *', done.stderr)
        self.assertNotIn("trash -- '*'", done.stderr)
        done = self.run_hook(self.bash('rm -rf "my dir" out-*', root), cwd=root)
        self.assertIn("trash -- 'my dir' out-*", done.stderr)

    def test_worktree_and_clean_messages(self):
        root = self.project()
        done = self.run_hook(self.bash('git worktree remove --force ../F1', root), cwd=root)
        self.assertEqual(done.returncode, 2)
        self.assertIn('git worktree remove', done.stderr)
        self.assertIn('without --force', done.stderr)
        done = self.run_hook(self.bash('git clean -fd', root), cwd=root)
        self.assertIn('git clean -n', done.stderr)

    def test_the_hint_behind_a_changed_directory_asks_for_an_absolute_path(self):
        """CORE-2101-A9 review: the directory behind `env -C` and its kin is unknown to the hook, so `trash -- <relative path>` (or `git clean -n`) would
        send the user to the directory of the session."""
        root = self.project()
        for command in ('env -C sub rm -rf build', "sudo -D sub bash -c 'rm -rf build'", 'env -C sub git clean -fd', 'env -C sub find . -delete',
                        'env -C sub xargs rm -r build', 'env -C sub xargs rm -r',
                        'systemd-run --working-directory=sub rm -rf build', 'sudo --chdir sub rm -rf build'):
            with self.subTest(command=command):
                done = self.run_hook(self.bash(command, root), cwd=root)
                self.assertEqual(done.returncode, 2, done.stderr)
                for part in ('the directory behind the wrapper', 'give an absolute path', 'cd <directory> &&'):
                    self.assertIn(part, done.stderr)
                for part in ('trash -- build', 'git clean -n', 'trash -- <paths>', 'find . <'):
                    self.assertNotIn('Instead: ' + part, done.stderr)
        # the controls keep the ready replacement: no wrapper (also an unresolvable target, and the same words behind a wrapper later), an absolute target
        for command, hint in (('rm -rf src', 'trash -- src'), ('rm -rf "$A9_UNSET"', "trash -- '$A9_UNSET'"),
                              ('rm -rf src; env -C sub rm -rf src', 'trash -- src'), ('env -C sub rm -rf /srv/data', 'trash -- /srv/data')):
            with self.subTest(command=command):
                done = self.run_hook(self.bash(command, root), cwd=root)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn('Instead: ' + hint, done.stderr)
                self.assertNotIn('the directory behind the wrapper', done.stderr)

    def test_allowed_command_is_silent_exit_0(self):
        root = self.project()
        done = self.run_hook(self.bash(f'rm -rf {shlex.quote(str(self.tmp_root))}/x && ls', root), cwd=root)   # quoted: Bash eats the backslashes of a native path
        self.assertEqual((done.returncode, done.stdout, done.stderr), (0, '', ''))

    def test_exception_is_allowed_and_leaves_a_trail(self):
        root = self.project()
        done = self.run_hook(self.bash("SKILLSYNC_GUARD_EXCEPT='zgoda uzytkownika' rm -rf src", root, agent_id='a9'), cwd=root)
        self.assertEqual(done.returncode, 0, done.stderr)
        trail = (root / '.skillsync' / 'hook-exceptions.jsonl').read_text(encoding='utf-8').splitlines()
        self.assertEqual(len(trail), 1)
        record = json.loads(trail[0])
        self.assertEqual(record['reason'], 'zgoda uzytkownika')
        self.assertIn('rm -rf src', record['command'])
        self.assertEqual((record['agent_id'], record['session_id'], record['kind']), ('a9', 's1', ['rm']))
        long = self.run_hook(self.bash("SKILLSYNC_GUARD_EXCEPT='" + 'r' * 900 + "' rm -rf src " + 'x' * 900, root), cwd=root)
        self.assertEqual(long.returncode, 0)
        last = json.loads((root / '.skillsync' / 'hook-exceptions.jsonl').read_text(encoding='utf-8').splitlines()[-1])
        self.assertEqual((len(last['reason']), len(last['command'])), (300, 500))
        self.assertRegex(record['time'], r'^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[+-]\d{2}:\d{2}$')
        done = self.run_hook(self.bash("SKILLSYNC_GUARD_EXCEPT='drugi' rm -rf src", root), cwd=root)
        self.assertEqual(len((root / '.skillsync' / 'hook-exceptions.jsonl').read_text(encoding='utf-8').splitlines()), 3)

    def test_exception_only_covers_its_own_command(self):
        root = self.project()
        done = self.run_hook(self.bash("SKILLSYNC_GUARD_EXCEPT='x' rm -rf aaa; rm -rf bbb", root), cwd=root)
        self.assertEqual(done.returncode, 2)
        self.assertIn('rm -rf bbb', done.stderr)
        self.assertNotIn('rm -rf aaa', done.stderr)
        self.assertFalse((root / '.skillsync' / 'hook-exceptions.jsonl').exists())  # the command was refused as a whole: no exception was used

    def test_exception_trail_goes_to_the_project_root_from_a_subdirectory(self):
        root = self.project()
        sub = root / 'a' / 'b'
        sub.mkdir(parents=True)
        done = self.run_hook(self.bash("SKILLSYNC_GUARD_EXCEPT='z' rm -rf x", sub), cwd=sub)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((root / '.skillsync' / 'hook-exceptions.jsonl').is_file())
        self.assertFalse((sub / '.skillsync').exists())

    def test_hostile_input_is_fail_open(self):
        root = self.project()
        for command in ('rm -rf \x00x', 'echo "unterminated', 'a' * 200000):
            with self.subTest(command=command[:20]):
                done = self.run_hook(self.bash(command, root), cwd=root)
                self.assertIn(done.returncode, (0, 2))
                self.assertNotIn('Traceback', done.stderr)
        done = self.run_hook(None, raw='{"tool_name": "Bash", "tool_input": {"command": "rm -rf x"}, "cwd": "relative/dir"}', cwd=root)
        self.assertNotIn('Traceback', done.stderr)

    # CORE-2101-A9: the host gives the hook 10 s. The tests below do not fix the budget of the `-S` expansion: their inputs are far over any budget that
    # keeps the hook in time, or only have to be answered in time. The bounds leave room for a loaded machine.
    ENTRIES = (('--mode', 'deny'),
               ('--mode', 'off', '--publish-boundary', 'deny', '--delivery', 'direct'),
               ('--mode', 'deny', '--publish-boundary', 'deny', '--delivery', 'direct', '--subagent-commit', 'deny'))

    def timed(self, command, root, entry, bound):
        env = {**os.environ, 'HOME': str(root), 'SKILLSYNC_GUARD_TMP_ROOTS': str(self.tmp_root)}
        extra = {'agent_id': 'a1'} if '--subagent-commit' in entry else {}
        try:
            return subprocess.run([sys.executable, str(HOOK), *entry], input=json.dumps(self.bash(command, root, **extra)), capture_output=True,
                                  text=True, timeout=bound, cwd=root, env=env)
        except subprocess.TimeoutExpired:
            self.fail(f'no answer of the hook within {bound} s for a command of {len(command)} characters')

    def assert_warned(self, done):
        """Passed, and the model is told so: the warning of the hook (`additionalContext`), without a permission decision."""
        self.assertEqual(done.returncode, 0, done.stderr[:2000])
        self.assertNotIn('Traceback', done.stderr)
        self.assertTrue(done.stdout.strip(), 'the command passed in silence')
        output = json.loads(done.stdout)['hookSpecificOutput']
        self.assertEqual(set(output), {'hookEventName', 'additionalContext'})
        self.assertIn('guard-commands', output['additionalContext'])

    def test_a_command_over_the_expansion_budget_passes_with_a_warning(self):
        root = self.project()
        for entry in self.ENTRIES:
            for levels in (5000, 50000):   # about 10 000 and 100 000 characters of `-S` inside `-S`
                with self.subTest(entry=entry, levels=levels):
                    done = self.timed('env ' + '-S' * levels + 'git push --force origin feat:main', root, entry, 5)
                    self.assert_warned(done)
            with self.subTest(entry=entry, levels='control'):   # a command inside the budget passes without any word
                done = self.timed('env -S-S-Secho ok', root, entry, 5)
                self.assertEqual((done.returncode, done.stdout), (0, ''), done.stderr)

    def test_the_budget_does_not_hide_the_rest_of_the_command(self):
        root = self.project()
        done = self.timed('env ' + '-S' * 5000 + 'true; rm -rf src', root, self.ENTRIES[0], 5)
        self.assertEqual(done.returncode, 2, done.stderr[:2000])

    def test_a_few_levels_of_split_strings_are_still_refused(self):
        root = self.project()
        done = self.timed('env -S-S-S-S-Srm -rf src', root, self.ENTRIES[2], 5)
        self.assertEqual(done.returncode, 2, done.stderr[:2000])

    def test_very_long_split_strings_are_answered_in_time(self):
        """A long word that is expanded again and again: refused, or passed with the warning, but never late and never in silence."""
        root = self.project()
        nested = 'env ' + '-S' * 12 + 'A9=' + 'x' * 150000 + ' rm -rf src'
        repeated = 'env ' + ("-S 'A9=" + 'x' * 100000 + "' ") * 12 + 'rm -rf src'
        for name, command, bound in (('nested', nested, 5), ('repeated', repeated, 8)):   # reading the repeated one alone takes the hook over 1 s
            for entry in (self.ENTRIES[0], self.ENTRIES[2]):
                with self.subTest(case=name, entry=entry):
                    done = self.timed(command, root, entry, bound)
                    if done.returncode != 2:
                        self.assert_warned(done)

    def test_fail_open_on_garbage_and_other_tools(self):
        root = self.project()
        for raw in ('', 'not json', '[]', '{"tool_name": "Bash"}', '{"tool_name": "Bash", "tool_input": {"command": 5}}',
                    json.dumps({'tool_name': 'Edit', 'tool_input': {'command': 'rm -rf x'}})):
            with self.subTest(raw=raw):
                done = self.run_hook(None, raw=raw, cwd=root)
                self.assertEqual(done.returncode, 0, done.stderr)

    def test_internal_failure_is_fail_open_with_a_note(self):
        root = self.project()
        payload = self.bash('rm -rf src', root)
        payload['cwd'] = 5  # a type the guard cannot use: the hook must not block because of it
        done = self.run_hook(payload, cwd=root)
        self.assertEqual(done.returncode, 0)
        self.assertIn('hook error', done.stderr)

    def test_mode_off_does_nothing(self):
        root = self.project()
        self.assertEqual(self.run_hook(self.bash('rm -rf src', root), '--mode', 'off', cwd=root).returncode, 0)

    def test_chat_acceptance_of_a_subagent_is_refused_even_when_every_part_is_off(self):
        """CORE-2101-ACCEPTWORD D6 (AK6): the early exit of `main` (every other part off) does not skip the refusal of `prototype accept --chat` to a sub-agent;
        the main session (no `agent_id`) passes and the rest stays off (the deletion control below is not refused)."""
        root = self.project()
        command = 'cd sub && skillsync prototype accept . --chat "AKCEPTUJĘ demo v1 a1b2c3-x9y8 wszystkie"'
        off = ('--mode', 'off', '--attribution', 'off', '--tests', 'off', '--subagent-commit', 'off', '--publish-boundary', 'off')
        for args in (off, ('--mode', 'off'), ()):
            with self.subTest(args=args):
                done = self.run_hook(self.bash(command, root, agent_id='a1', agent_type='implementer'), *args, cwd=root)
                self.assertEqual(done.returncode, 2, done.stderr)
                self.assertIn('a subagent does not record the acceptance', done.stderr)
                main = self.run_hook(self.bash(command, root), *args, cwd=root)
                self.assertEqual((main.returncode, main.stdout), (0, ''), main.stderr)
                self.assertNotIn('acceptance', main.stderr)
        rest = self.run_hook(self.bash('rm -rf src', root, agent_id='a1'), *off, cwd=root)
        self.assertEqual((rest.returncode, rest.stdout, rest.stderr), (0, '', ''), 'every other part stays off: no refusal, no note')

    def test_allow_arguments(self):
        root = self.project()
        self.assertEqual(self.run_hook(self.bash('rm -rf coverage', root), cwd=root).returncode, 2)
        self.assertEqual(self.run_hook(self.bash('rm -rf coverage', root), '--allow', 'coverage', cwd=root).returncode, 0)

    def test_scratchpad_from_the_payload_is_allowed(self):
        root = self.project()
        scratch = root.parent / 'scratch'
        scratch.mkdir()
        quoted = shlex.quote(str(scratch))   # quoted: Bash eats the backslashes of a native Windows path
        self.assertEqual(self.run_hook(self.bash(f'rm -rf {quoted}/x', root), cwd=root).returncode, 2)
        self.assertEqual(self.run_hook(self.bash(f'rm -rf {quoted}/x', root, scratchpad_dir=str(scratch)), cwd=root).returncode, 0)

    def test_forms_of_a_path_to_a_temp_directory(self):
        """180-R: the hook reads the command as the Bash tool's shell does. Quoted native, forward-slash and (Windows) Git Bash forms of a path below a
        temporary root pass; an unquoted native path (its backslashes are eaten by the shell, the rest is a relative path), the `\\\\?\\` prefix and anything
        unresolvable stay refused (doubt = refusal). The same forms of a project path are refused in every spelling."""
        root = self.project()
        (root / 'src').mkdir()
        target, project_target = str(self.tmp_root / 'x'), str(root / 'src')
        forms = {'quoted': (shlex.quote(target), 0), 'double-quoted': ('"' + target + '"', 0),
                 'forward slashes': (target.replace('\\', '/'), 0)}
        if os.name == 'nt':
            drive, rest = target[0], target[2:].replace('\\', '/')
            forms.update({'git bash /c/...': (f'/{drive.lower()}{rest}', 0), 'git bash /C/...': (f'/{drive.upper()}{rest}', 0),
                          'cygdrive': (f'/cygdrive/{drive.lower()}{rest}', 0), 'unquoted native': (target, 2), 'verbatim prefix': (shlex.quote('\\\\?\\' + target), 2),
                          'lower-case drive': (shlex.quote(target[0].lower() + target[1:]), 0)})
        for name, (spelling, expected) in forms.items():
            with self.subTest(form=name):
                done = self.run_hook(self.bash(f'rm -rf {spelling}', root), cwd=root)
                self.assertEqual(done.returncode, expected, done.stderr)
        for name, spelling in (('quoted', shlex.quote(project_target)), ('forward slashes', project_target.replace('\\', '/'))) + (
                (('git bash', '/' + project_target[0].lower() + project_target[2:].replace('\\', '/')),) if os.name == 'nt' else ()):
            with self.subTest(project=name):
                self.assertEqual(self.run_hook(self.bash(f'rm -rf {spelling}', root), cwd=root).returncode, 2)

    @staticmethod
    def short_name(path):
        import ctypes
        buffer = ctypes.create_unicode_buffer(600)
        ctypes.windll.kernel32.GetShortPathNameW(str(path), buffer, 600)
        return buffer.value or str(path)

    def test_windows_extra_forms_glob_cd_and_escapes(self):
        """Windows only (nothing to assert elsewhere, and nothing is skipped: the body is the branch): the Git Bash form with a glob tail, after `cd`,
        in `git -C`, and the spellings that must stay refused (`..` out of the root, the drive root, another drive, case and 8.3 of the path pass)."""
        if os.name != 'nt':
            module = self.load_hook()
            self.assertEqual(module.msys_to_native('/c/x'), '/c/x')   # the default branch (no `windows=` argument): nothing is mapped off Windows
            root = self.project()
            (root / 'node_modules').mkdir()
            done = self.run_hook(self.bash('rm -rf /c/node_modules', root), cwd=root)   # a literal path outside the project: not a project artefact
            self.assertEqual(done.returncode, 2, done.stderr)
            return
        root = self.project()
        (root / 'src').mkdir()
        (self.tmp_root / 'x').mkdir()
        tmp = str(self.tmp_root)
        msys = '/' + tmp[0].lower() + tmp[2:].replace('\\', '/')
        cases = {f'rm -rf {msys}/foo*': 0, f'cd {msys} && rm -rf x': 0, f'rm -rf {msys}/../proj/src': 2, 'rm -rf /c/': 2, 'rm -rf /c': 2,
                 f'rm -rf /z/{tmp[3:].replace(chr(92), "/")}/x': 2, f"rm -rf '{tmp.upper()}/x'": 0, f"rm -rf '{self.short_name(self.tmp_root)}/x'": 0,
                 f'git -C {"/" + str(root)[0].lower() + str(root)[2:].replace(chr(92), "/")} clean -fd': 2}
        for command, expected in cases.items():
            with self.subTest(command=command):
                self.assertEqual(self.run_hook(self.bash(command, root), cwd=root).returncode, expected, command)

    def load_hook(self):
        spec = importlib.util.spec_from_file_location('guard_commands_under_test_2', HOOK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module

    def test_git_bash_drive_paths_map_to_the_drive_only_on_windows(self):
        spec = importlib.util.spec_from_file_location('guard_commands_under_test', HOOK)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        table = {'/c/work/x': 'C:/work/x', '/C/work/x': 'C:/work/x', '/cygdrive/d/a/b': 'D:/a/b', '/c': 'C:/', '/c/': 'C:/',
                 '/cc/x': '/cc/x', '/cygdrive': '/cygdrive', 'C:/x': 'C:/x', '//server/share': '//server/share', 'rel/c/x': 'rel/c/x', '': ''}
        for text, expected in table.items():
            with self.subTest(text=text):
                self.assertEqual(module.msys_to_native(text, windows=True), expected)
                self.assertEqual(module.msys_to_native(text, windows=False), text)

    def test_runs_fast(self):
        import time
        root = self.project()
        start = time.monotonic()
        self.run_hook(self.bash('ls && rm -rf src', root), cwd=root)
        self.assertLess(time.monotonic() - start, 5)


# ---------------------------------------------------------------------------------------------------------------
# link / doctor
# ---------------------------------------------------------------------------------------------------------------
class GuardBase(WorkflowFixture):
    HOOK_PATH = '.claude/hooks/guard-commands.py'
    LOCAL = '.claude/settings.local.json'

    def setUp(self):
        super().setUp()
        (self.library / 'hooks').mkdir()
        (self.library / 'hooks/guard-commands.py').write_bytes(HOOK.read_bytes())
        (self.library / 'hooks/guard-tests.py').write_bytes((HOOK.parent / 'guard-tests.py').read_bytes())
        for name in ('feature', 'dispatch', 'plain'):
            skill = self.library / 'skills' / name
            skill.mkdir(parents=True)
            (skill / 'SKILL.md').write_text(f'---\nname: {name}\ndescription: Fixture\n---\nSkill', encoding='utf-8')
        (self.library / 'instructions').mkdir()
        (self.library / 'instructions/_base.md').write_text('# Base\n', encoding='utf-8')
        self.home = self.base / 'home'
        self.home.mkdir()
        self.config = self.base / 'config.yaml'
        self.config.write_text(yaml.safe_dump(transitional_config(self.library, legacy_key=False, tags={})), encoding='utf-8')
        self.manifest['skills'] = ['feature']
        self.save()

    def link(self, *args, code=0):
        result = subprocess.run([sys.executable, str(CLI), 'link', str(self.root), *args], capture_output=True, text=True, timeout=30,
                                cwd=self.root, env={**os.environ, 'SKILLSYNC_CONFIG': str(self.config), 'HOME': str(self.home)})
        self.assertNotIn('Traceback', result.stderr, result.stderr)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result

    def local(self):
        return json.loads((self.root / self.LOCAL).read_text(encoding='utf-8'))

    def guard_entries(self, data):
        return [hook for group in (data.get('hooks') or {}).get('PreToolUse', []) for hook in group.get('hooks', []) if 'guard-commands.py' in json.dumps(hook)]

    def tree(self):
        result = {}
        for dirpath, dirnames, filenames in os.walk(self.root):
            for name in dirnames:
                result[os.path.relpath(os.path.join(dirpath, name), self.root)] = None
            for name in filenames:
                path = Path(dirpath, name)
                result[os.path.relpath(path, self.root)] = path.read_bytes() if not path.is_symlink() else 'link'
        return result

    def set_hooks(self, **values):
        self.manifest['hooks'] = values
        self.save()



class GuardLink(GuardBase):
    def test_feature_project_gets_script_and_entry(self):
        self.link()
        self.assertEqual((self.root / self.HOOK_PATH).read_bytes(), HOOK.read_bytes())
        entries = self.guard_entries(self.local())
        self.assertEqual(len(entries), 1)
        self.assertIn('--mode deny', entries[0]['command'])
        group = [g for g in self.local()['hooks']['PreToolUse'] if self.guard_entries({'hooks': {'PreToolUse': [g]}})][0]
        self.assertEqual(group['matcher'], 'Bash')
        self.assertEqual(entries[0]['timeout'], 10)
        self.assertIn('hooks/guard-commands.py', (self.root / '.claude/.gitignore').read_text(encoding='utf-8'))

    def test_dispatch_only_project_ignores_the_exception_trail_directory(self):
        self.manifest['skills'] = ['dispatch']
        self.save()
        self.link()
        self.assertIn('.skillsync/', (self.root / '.gitignore').read_text(encoding='utf-8'))

    def test_dispatch_only_project_gets_it(self):
        self.manifest['skills'] = ['dispatch']
        self.save()
        self.link()
        self.assertEqual(len(self.guard_entries(self.local())), 1)

    def test_project_without_the_agent_flow_gets_only_the_attribution_ban(self):
        self.manifest['skills'] = ['plain']
        self.save()
        self.link()
        self.assertTrue((self.root / self.HOOK_PATH).exists())
        entries = self.guard_entries(self.local())
        self.assertEqual(len(entries), 1)
        self.assertIn('--mode off', entries[0]['command'])   # the delete guard is off without the flow
        self.assertTrue((self.root / '.claude/hooks/attribution-patterns.json').exists())
        self.assertIn('guard-commands', (self.root / '.claude/.gitignore').read_text(encoding='utf-8'))

    def test_explicit_deny_installs_in_a_plain_project(self):
        self.manifest['skills'] = ['plain']
        self.set_hooks(guard_delete='deny')
        self.link()
        self.assertEqual(len(self.guard_entries(self.local())), 1)

    def test_foreign_entries_and_permissions_survive_and_backup_is_kept(self):
        existing = {'permissions': {'allow': ['Bash(git fetch *)']},
                    'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'foreign-pre'}]},
                                             {'matcher': 'Edit', 'hooks': [{'type': 'command', 'command': 'other'}]}],
                              'Stop': [{'matcher': '', 'hooks': [{'type': 'command', 'command': 'echo foreign'}]}]}}
        self.write(self.LOCAL, json.dumps(existing))
        self.link()
        data = self.local()
        from skillsync_workflow import guardhook
        self.assertEqual(data['permissions'].pop('deny'), guardhook.secret_block(self.manifest))
        self.assertEqual(data['permissions'], existing['permissions'])
        commands = json.dumps(data['hooks']['PreToolUse'])
        self.assertIn('foreign-pre', commands)
        self.assertIn('other', commands)
        self.assertEqual(len(self.guard_entries(data)), 1)
        self.assertIn('echo foreign', json.dumps(data['hooks']['Stop']))
        backup = self.root / (self.LOCAL + '.skillsync-backup')
        self.assertTrue(backup.is_file())
        self.assertEqual(json.loads(backup.read_text(encoding='utf-8')), existing)  # the pristine file, not the state after the closure hook

    def test_second_link_changes_nothing(self):
        self.link()
        before = self.tree()
        self.link()
        self.assertEqual(self.tree(), before)
        self.assertEqual(len(self.guard_entries(self.local())), 1)

    def test_off_keeps_the_attribution_ban_and_foreign_hooks(self):
        self.write(self.LOCAL, json.dumps({'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'foreign-pre'}]}]}}))
        self.link()
        self.assertTrue((self.root / self.HOOK_PATH).exists())
        self.set_hooks(guard_delete='off', guard_tests='off')
        self.link()
        self.assertTrue((self.root / self.HOOK_PATH).exists())
        data = self.local()
        entries = self.guard_entries(data)
        self.assertEqual(len(entries), 1)
        self.assertIn('--mode off', entries[0]['command'])
        self.assertIn('foreign-pre', json.dumps(data['hooks']['PreToolUse']))

    def test_off_in_a_never_linked_project_installs_only_the_attribution_ban(self):
        self.set_hooks(guard_delete='off', guard_tests='off')
        self.link()
        self.assertTrue((self.root / self.HOOK_PATH).exists())
        entries = self.guard_entries(self.local())
        self.assertEqual(len(entries), 1)
        self.assertIn('--mode off', entries[0]['command'])
        self.assertIn('--attribution on', entries[0]['command'])

    def test_boolean_values_and_odd_hooks_blocks(self):
        for value, expected in ((True, 1), (False, 0)):
            with self.subTest(value=value):
                self.manifest['skills'] = ['plain']
                self.manifest['hooks'] = {'guard_delete': value}
                self.save()
                (self.root / self.LOCAL).unlink(missing_ok=True)
                self.link()
                entries = self.guard_entries(self.local())
                self.assertEqual(len(entries), 1)   # the ban on AI attribution keeps the hook installed in every project
                self.assertIn('--mode ' + ('deny' if expected else 'off'), entries[0]['command'])
        for odd in ([], 'x', 5):
            with self.subTest(hooks=odd):
                self.manifest['hooks'] = odd
                self.save()
                result = subprocess.run([sys.executable, str(CLI), 'link', str(self.root)], capture_output=True, text=True, timeout=30, cwd=self.root,
                                        env={**os.environ, 'SKILLSYNC_CONFIG': str(self.config), 'HOME': str(self.home)})
                self.assertNotIn('guard-commands', result.stderr)

    def test_shared_group_keeps_foreign_hook_when_switched_off(self):
        self.write(self.LOCAL, json.dumps({'hooks': {'PreToolUse': [{'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'foreign-pre'}]}]}}))
        self.link()
        data = self.local()
        group = data['hooks']['PreToolUse'][0]
        group['hooks'].append(self.guard_entries(data)[0])  # a user merged our hook into their group
        data['hooks']['PreToolUse'] = [group]
        (self.root / self.LOCAL).write_text(json.dumps(data), encoding='utf-8')
        self.set_hooks(guard_delete='off', guard_tests='off')
        self.link()
        entries = self.guard_entries(self.local())   # our entry is rewritten (mode off), the user's hook in the group stays
        self.assertEqual(len(entries), 1)
        self.assertIn('--mode off', entries[0]['command'])
        self.assertIn('foreign-pre', json.dumps(self.local()['hooks']['PreToolUse']))

    def test_delete_allow_goes_into_the_entry_and_changes_update_it(self):
        self.set_hooks(delete_allow=['coverage', 'out/cache'])
        self.link()
        command = self.guard_entries(self.local())[0]['command']
        self.assertIn('--allow coverage', command)
        self.assertIn('--allow out/cache', command)
        self.set_hooks(delete_allow=['coverage'])
        self.link()
        entries = self.guard_entries(self.local())
        self.assertEqual(len(entries), 1)
        self.assertNotIn('out/cache', entries[0]['command'])

    def test_invalid_settings_warn_and_do_not_switch_the_hook_on(self):
        self.manifest['skills'] = ['plain']
        self.set_hooks(guard_delete='sometimes', delete_allow='x')
        result = self.link()
        self.assertIn('[warn] hooks.guard_delete', result.stdout)
        self.assertIn('[warn] hooks.delete_allow', result.stdout)
        entries = self.guard_entries(self.local())   # the delete guard stays off, the attribution ban stays on
        self.assertEqual(len(entries), 1)
        self.assertIn('--mode off', entries[0]['command'])

    def test_dry_run_shows_what_it_would_add_and_writes_nothing(self):
        before = self.tree()
        result = self.link('--dry-run')
        self.assertIn('Would write', result.stdout)
        self.assertIn('guard-commands.py', result.stdout)
        self.assertIn('Would update', result.stdout)
        self.assertEqual(self.tree(), before)

    def test_invalid_json_in_settings_is_left_alone_with_a_warning(self):
        self.write(self.LOCAL, '{broken')
        result = self.link()
        self.assertIn('[warn]', result.stdout)
        self.assertEqual((self.root / self.LOCAL).read_text(encoding='utf-8'), '{broken')

    def test_tracked_settings_file_is_not_written(self):
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        self.write(self.LOCAL, '{}')
        subprocess.run(['git', 'add', '-f', self.LOCAL], cwd=self.root, check=True)
        result = self.link()
        self.assertIn('tracked by git', result.stdout)
        self.assertEqual(self.guard_entries(self.local()), [])

    def test_python_command_with_spaces_is_quoted(self):
        from skillsync_workflow import guardhook
        command = guardhook.hook_command('C:/Program Files/py.exe', 'deny', ['a b'])
        self.assertIn("'C:/Program Files/py.exe'", command)
        self.assertIn("--allow 'a b'", command)

    @needs_sh
    def test_generated_command_blocks_in_the_linked_project(self):
        self.link()
        command = self.guard_entries(self.local())[0]['command']
        payload = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'rm -rf src'}, 'cwd': str(self.root)})
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        env = {**os.environ, 'CLAUDE_PROJECT_DIR': str(self.root), 'SKILLSYNC_GUARD_TMP_ROOTS': str(self.base / 'tmproot')}
        done = subprocess.run(['sh', '-c', command], input=payload, capture_output=True, text=True, cwd=self.root, env=env, timeout=30)
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn('trash --', done.stderr)
        done = subprocess.run(['sh', '-c', command], input=json.dumps({'tool_name': 'Bash', 'tool_input': {'command': 'ls'}, 'cwd': str(self.root)}),
                              capture_output=True, text=True, cwd=self.root, env=env, timeout=30)
        self.assertEqual(done.returncode, 0)

    @needs_sh
    def test_missing_script_means_exit_0(self):
        self.link()
        command = self.guard_entries(self.local())[0]['command']
        (self.root / self.HOOK_PATH).unlink()
        subprocess.run(['git', 'init', '-q'], cwd=self.root, check=True)
        env = {**os.environ, 'CLAUDE_PROJECT_DIR': str(self.root)}
        done = subprocess.run(['sh', '-c', command], input='{}', capture_output=True, text=True, cwd=self.root, env=env, timeout=30)
        self.assertEqual(done.returncode, 0)


class GuardDoctor(GuardBase):
    def doctor(self):
        # the fixture project has unrelated doctor errors (no adapters); only the guard findings matter here
        result = self.cli('doctor')
        self.assertNotIn('Traceback', result.stderr, result.stderr)
        return json.loads(result.stdout)

    def guard_findings(self):
        report = self.doctor()
        return [f for f in report['findings'] if f['path'] == self.LOCAL and 'host setting' not in f['reason']], report

    def test_not_installed_warns_installed_reports_info(self):
        found, report = self.guard_findings()
        self.assertEqual([f['level'] for f in found], ['warning'])   # never linked: a hint
        self.assertIn('not installed', found[0]['reason'])
        self.link()
        found, report = self.guard_findings()
        self.assertEqual([f['level'] for f in found], ['info'])
        self.assertIn('mode deny', found[0]['reason'])
        (self.root / self.HOOK_PATH).unlink()   # linked before, the hook is gone: the ban on AI attribution is not optional
        found, report = self.guard_findings()
        self.assertEqual([f['level'] for f in found], ['error'])

    def test_drift_and_switched_off_but_installed(self):
        self.link()
        self.set_hooks(delete_allow=['coverage'])
        found, _ = self.guard_findings()
        self.assertEqual([f['level'] for f in found], ['warning'])
        self.assertIn('differs', found[0]['reason'])
        self.set_hooks(guard_delete='off', guard_tests='off')
        found, _ = self.guard_findings()
        self.assertIn('differs', found[0]['reason'])
        self.link()
        found, _ = self.guard_findings()
        self.assertEqual([f['level'] for f in found], ['info'])
        self.assertIn('mode off', found[0]['reason'])

    def test_project_without_the_flow_needs_the_attribution_ban_only(self):
        self.manifest['skills'] = ['plain']
        self.save()
        found, _ = self.guard_findings()
        self.assertEqual([f['level'] for f in found], ['warning'])
        self.link()
        found, _ = self.guard_findings()
        self.assertEqual([f['level'] for f in found], ['info'])
        self.assertIn('attribution ban on', found[0]['reason'])

    def test_invalid_manifest_values_are_reported_never_an_error(self):
        self.set_hooks(guard_delete='sometimes')
        report = self.doctor()
        self.assertTrue(any('hooks.guard_delete' in f['reason'] for f in report['findings']))


if __name__ == '__main__':
    unittest.main()
