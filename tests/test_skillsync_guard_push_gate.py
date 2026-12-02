"""CORE-1190-PUSHHOOK: the PreToolUse hook `guard-commands.py` refuses a `git push` that follows a secret scan (`gitleaks`, `leakcheck`) of the SAME
command text with `|`, `;` or a newline in between (a pipe hides the status of the scan, `;` ignores it). The gate is `&&` or a separate command whose
result was read. Two layers: the classifier `push_gate_violation` on a table, and the hook protocol (stdin JSON -> exit code and stderr).
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_skillsync_guard_hook import review_rows, wrapper_rows  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / 'library' / 'hooks' / 'guard-commands.py'
spec = importlib.util.spec_from_file_location('guard_commands_push_gate', HOOK)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

# (command, refused)
TABLE = [
    # refused: the scan result does not gate the push
    ('gitleaks detect --no-git | tail -3; git commit -m x; git push', True),   # the S5c case
    ('gitleaks detect --no-git | tail; git push origin main', True),
    ('skillsync leakcheck --range a..b; git push', True),
    ('gitleaks detect | tail && git push', True),   # the pipe hides the status of gitleaks, `&&` only looks at `tail`
    ('gitleaks detect && git commit -m x; git push', True),   # `;` after the gate: the push runs whatever the scan found
    ('gitleaks detect\ngit push', True),   # a newline is `;`
    ('gitleaks detect & git push', True),   # in the background
    ('timeout 60 gitleaks detect | tail -1; git -C repo push', True),
    ("bash -c 'gitleaks detect | tail; git push'", True),
    ('git add x; gitleaks detect | tail; git push', True),
    ('gitleaks detect --no-git || exit 1; git push', True),   # deliberate: `;` after the scan; the way out is `&&` or the exception
    ('if gitleaks detect; then git push; fi', True),   # deliberate: the same, spelled with `if`
    # CORE-2301-GUARDGAPS: `||` runs the push when the scan FAILED, `!` turns the status of the scan around
    ('gitleaks detect --no-git || git push', True),
    ('gitleaks detect && true || git push', True),
    ('gitleaks detect || true && git push', True),
    ('gitleaks detect && git commit -m x || git push', True),
    ('(gitleaks detect || :) && git push', True),
    ('{ gitleaks detect || :; } && git push', True),
    ('gitleaks detect || echo failed && git push', True),
    ('! gitleaks detect && git push', True),
    ('! gitleaks detect --no-git; git push', True),
    ('! skillsync leakcheck && git push origin feat', True),
    ('if ! gitleaks detect; then git push; fi', True),
    ('while ! gitleaks detect; do git push; done', True),
    ('gitleaks detect | tail || git push', True),
    ('gitleaks detect & git push || true', True),
    ('gitleaks detect\n  git push', True),
    ('gitleaks detect || x=$(git push)', True),
    ("gitleaks detect || bash -c 'git push'", True),
    ('gitleaks detect --no-git || exit 1 && git push', True),   # deliberate false refusal; the safe form is `scan && git push`
    # the operator behind a closing `)` belongs to the group
    ('(gitleaks detect) || git push', True),
    ('(gitleaks detect); git push', True),
    ('gitleaks detect && (true) || git push', True),
    ('(gitleaks detect) & git push', True),
    ('! (gitleaks detect) && git push', True),
    ('time ! gitleaks detect && git push', True),
    ('time -p ! skillsync leakcheck && git push', True),
    ('true || gitleaks detect && git push', True),   # the scan may not run at all
    ('[ -n "$SKIP" ] || gitleaks detect && git push', True),
    ('echo x || skillsync leakcheck && git push origin feat', True),
    ('case 1 in 1) gitleaks detect ;& 2) git push ;; esac', True),
    ('echo x; gitleaks detect && git push', False),   # an earlier `;` leaves the scan in the chain
    ('echo x && gitleaks detect && git push', False),
    ('! { gitleaks detect; } && git push', True),
    ('(gitleaks detect) && git push', False),
    ('gitleaks detect && ((true); git push)', False),   # `;` inside a group behind the gate
    ('gitleaks detect && (true; git push)', True),   # `;` inside the group: ungated, as without the group
    ('! (true) && gitleaks detect && git push', False),
    ('! true; (gitleaks detect) && git push', False),
    # a negation of another command does not touch the gate of the scan
    ('! true; gitleaks detect && git push', False),
    ('! true && gitleaks detect && git push', False),
    ('gitleaks detect && ! false && git push', False),
    ('gitleaks detect && git push || echo not pushed', False),   # `||` AFTER the push: the push itself was gated
    ('gitleaks detect && git push || git status', False),
    # allowed
    ('gitleaks detect && git push', False),
    ('skillsync leakcheck && git push origin main', False),
    ('gitleaks detect --no-git && git commit -m x && git push', False),
    ('git push', False),   # a separate command: the scan result was read before
    ('gitleaks detect | tail -3', False),
    ('gitleaks detect; echo done', False),
    ('echo gitleaks | cat; git push', False),   # not a scan
    ('command -v gitleaks; git push', False),   # asking where the tool is scans nothing
    ('gitleaks --version; git push', False),
    ('skillsync leakcheck --help; git push', False),
    ('git push && gitleaks detect | tail', False),   # the scan comes after
    ('git push origin main', False),
    ("SKILLSYNC_GUARD_EXCEPT='scan read in the previous call' git push", False),
]
# the exception only counts on the push itself (here: after a scan with `;`)
EXCEPTED = "gitleaks detect | tail; SKILLSYNC_GUARD_EXCEPT='scan read in the previous call' git push"


def gate(command):
    """`push_gate_violation(command)`, which swallows its own errors and says `False` then: an error that reached it is raised here, so a passing row
    proves that the gate judged the text."""
    raised = []

    def trace(frame, event, argument):
        if frame.f_code is not guard.push_gate_violation.__code__:
            return None
        if event == 'exception':
            raised.append(argument[1])
        return trace

    previous = sys.gettrace()
    sys.settrace(trace)
    try:
        found = guard.push_gate_violation(command)
    finally:
        sys.settrace(previous)
    if raised:
        raise AssertionError('the push gate failed on %r: %r' % (command, raised[0]))
    return found


# CORE-2101-A9 K12: the ways a `git push` can stand inside a substitution or a shell text (`{}` = the push). The same list drives the publish boundary.
SUBSTITUTIONS = (
    'echo $({})', 'echo "$({})"', 'x=$({})', 'echo `{}`', 'echo "`{}`"', 'x=`{}`',
    # nested
    'echo $(echo $({}))', 'echo "$(echo "$({})")"', 'echo `echo \\`{}\\``', 'echo "`echo \\`{}\\``"', 'echo $(echo `{}`)', 'echo `echo $({})`',
    'echo $(true; {})', 'echo $(true && ({}))', 'echo ${{A9:-$({})}}', '[[ -n $({}) ]]', 'if $({}); then true; fi',
    # behind wrappers and shells
    "bash -c 'echo $({})'", "sh -c 'x=`{}`'", "timeout 5 bash -c '{}'", "timeout 5 bash -c 'echo $({})'", "env A9=1 sh -c 'echo $({})'",
    "eval 'echo $({})'", "flock l -c 'echo $({})'", 'echo $(bash -c "{}")', 'echo $(timeout 5 {})', "bash -c 'git add x; git commit -m y; {}'",
    "sudo bash -lc 'true; {}'", "bash.exe -c 'echo $({})'",
    # the places where the shell runs a substitution besides the words of a command
    'cat <<EOF\n$({})\nEOF', 'cat <<EOF\n`{}`\nEOF', 'cat <<< "$({})"', 'cat <<< $({})', 'echo > "$({})"', 'echo > `{}`', 'echo >> $({})',
    # `((` that is not closed by `))` holds commands, not arithmetic
    'echo $((true); {})', 'echo "$((true); {})"', '((true); {})', 'x=$((cd . && {}) )',
    'wc -l < "$({})"', 'echo $(( $({}) ))', 'echo $(( 1 + `{}` ))', '(( $({}) ))', 'diff <({}) notes.txt', 'tee >({}) < notes.txt',
)
PUSH_TARGETS = ('git push', 'git push origin main', 'git push --force origin main', 'git -C repo push origin feat', 'timeout 5 git push origin develop')
# the push in a substitution is text here: nothing runs it
NO_SUBSTITUTION = (
    "echo '$({})'", 'echo \\$\\({}\\)', "cat <<'EOF'\n$({})\nEOF", 'cat <<EOF\n\\$({})\nEOF', 'echo $(echo {})', 'echo "{}"', "echo '`{}`'",
    "cat <<< '$({})'", 'echo \\`{}\\`', "echo > '$({})'", 'echo > "\\$({})"', 'cat <<< "a b \\`{}\\`"', "wc -l < 'a b'' $({})'",
)
UNGATED = 'gitleaks detect | tail; '
SCAN_AND_PUSH_INSIDE = (
    'x=$(gitleaks detect | tail; {})', 'x=`gitleaks detect; {}`', "timeout 5 bash -c 'gitleaks detect | tail; {}'",
    "bash -c 'gitleaks detect | tail; x=$({})'", 'echo $(echo $(gitleaks detect | tail; {}))', 'x=$(gitleaks detect | tail; echo $({}))',
    "gitleaks detect | tail && echo $({})", 'gitleaks detect | cat $({})', "eval 'gitleaks detect | tail; {}'",
    "gitleaks detect && bash -c 'gitleaks detect | tail; {}'",   # a scan of the inner text ends the hold of the gate around it
    "bash.exe -c 'gitleaks detect | tail; {}'", "/usr/bin/BASH.EXE -c 'gitleaks detect | tail; {}'",
    "'C:\\\\Git\\\\bin\\\\bash.exe' -c 'gitleaks detect | tail; {}'",
)
# the target of a here-string or of a redirection is a word like any other: quotes inside a substitution, text and quotes before it, backticks
TARGET_OPERATORS = ('cat <<< ', 'wc -l < ', 'echo > ', 'echo >> ', 'echo 2> ', 'echo &> ')
TARGET_WORDS = (
    '"$(echo "a b"; {})"', '\'\'"$(echo "a b"; {})"', '""$(echo "a b"; {})', '$(echo "a b"; {})', 'a" b"$({})', "'a b'$({})", '"x y $({})"',
    '"$(echo ")"; {})"', '"`echo "a b"; {}`"', '`echo "a b"; {}`', 'x`{}`', '\\"$({})',
)
SUBSTITUTIONS += tuple(operator + word for operator in TARGET_OPERATORS for word in TARGET_WORDS)
# an unquoted `$(` in a target: the commands behind `case x in a)`, where the matching of the parenthesis ends early, are still seen
TARGET_CASES = (
    'echo > $(case x in x) {};; esac)', 'wc -l < x$(case x in x) {};; esac)', 'cat <<< $(case x in x) {};; esac)', 'echo >> a"b"$(case x in x) {};; esac)',
)
# not closed: nothing of it runs, and the guards still answer
UNCLOSED = (
    'cat <<< "$(echo "a b"; {}', 'echo > "$({}', 'echo > `{}', 'cat <<< "`{}', "wc -l < '{}", 'echo > "{}', 'echo >', 'cat <<<', 'wc -l <',
    'echo > $((', "echo > ''\"$(", 'cat <<< $(',
)


class Substitutions(unittest.TestCase):
    """CORE-2101-A9 K12: matrix of the kind of substitution or wrapper and the push inside it."""

    def check(self, template, expected):
        for form in template:
            for target in PUSH_TARGETS:
                text = form[0] + form[1].format(target)
                with self.subTest(command=text):
                    self.assertIs(gate(text), expected)

    def test_a_push_in_a_substitution_after_an_ungated_scan_is_refused(self):
        self.check([(UNGATED, form) for form in SUBSTITUTIONS], True)
        self.check([('gitleaks detect\n', form) for form in SUBSTITUTIONS], True)

    def test_a_scan_and_a_push_inside_one_substitution_are_judged(self):
        self.check([('', form) for form in SCAN_AND_PUSH_INSIDE], True)

    def test_a_gated_push_in_a_substitution_passes(self):
        # a heredoc body is read after its line, so its substitution counts as ungated (a refusal that stays)
        # an unquoted `$(` in a target is read as commands of the text, so a `;` inside it ends the gate (a refusal that stays)
        unquoted = tuple(operator + start + '$(echo' for operator in TARGET_OPERATORS for start in ('', '""'))
        self.check([('gitleaks detect && ', form) for form in SUBSTITUTIONS if '<<EOF' not in form and not form.startswith(unquoted)],
                   False)   # also with `;` inside the gated text
        self.check([('', 'x=$(gitleaks detect && {})'), ('', "bash -c 'gitleaks detect && echo $({})'")], False)

    def test_without_a_scan_a_substitution_passes(self):
        self.check([('', form) for form in SUBSTITUTIONS], False)

    def test_a_text_that_nothing_runs_passes(self):
        self.check([(UNGATED, form) for form in NO_SUBSTITUTION], False)

    def test_the_exception_inside_the_substitution_lets_the_push_through(self):
        excused = "SKILLSYNC_GUARD_EXCEPT='scan read' git push"
        for form in ('echo $({})', 'x=`{}`', "bash -c 'echo $({})'", 'echo $(echo $({}))'):
            with self.subTest(form=form):
                self.assertFalse(gate(UNGATED + form.format(excused)))
                self.assertTrue(guard.push_gate_violation(UNGATED + form.format('git push')))
        # a prefix of the outer command is not inherited by a substitution
        self.assertTrue(guard.push_gate_violation(UNGATED + "SKILLSYNC_GUARD_EXCEPT='scan read' echo $(git push)"))

    def test_a_case_in_an_unquoted_target_does_not_hide_the_push(self):
        self.check([(UNGATED, form) for form in TARGET_CASES], True)

    def test_a_redirection_without_a_target_takes_no_word_of_the_next_command(self):
        for form in ('exec 3>&-; {}', 'exec 3>&-\n{}', 'ls 2>&1 >&-; {}', 'wc -l <&-\n{}'):
            with self.subTest(form=form):
                self.assertTrue(gate(UNGATED + form.format('git push')))

    def test_an_unclosed_form_does_not_raise(self):
        for form in UNCLOSED:
            for text in (form.format('git push'), UNGATED + form.format('git push')):
                with self.subTest(command=text):
                    self.assertIn(gate(text), (True, False))
                    for flags in ({'hidden': True}, {'reading': True}, {}):
                        guard.parse(text, {}, **flags)

    def test_the_helper_sees_an_error_that_the_gate_swallows(self):
        original = guard.parse
        guard.parse = lambda *args, **kwargs: 1 // 0
        self.addCleanup(setattr, guard, 'parse', original)
        self.assertFalse(guard.push_gate_violation(UNGATED + 'git push'))
        with self.assertRaisesRegex(AssertionError, 'the push gate failed'):
            gate(UNGATED + 'git push')

    def test_the_hook_refuses_with_exit_2(self):
        temp = tempfile.TemporaryDirectory(prefix='skillsync-pushgate-')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        payload = {'tool_name': 'Bash', 'tool_input': {'command': UNGATED + 'echo `echo \\`git push\\``'}, 'cwd': str(root), 'session_id': 's1'}
        done = subprocess.run([sys.executable, str(HOOK), '--mode', 'off'], input=json.dumps(payload), capture_output=True, text=True, timeout=30,
                              cwd=root, env={**os.environ, 'HOME': str(root), 'USERPROFILE': str(root)})
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn('bramka push', done.stderr)


class Classifier(unittest.TestCase):
    def test_table(self):
        for command, refused in TABLE:
            with self.subTest(command=command):
                self.assertIs(gate(command), refused)

    def test_a_negated_scan_elsewhere_in_the_chain_does_not_change_the_gate_of_a_later_scan(self):
        """CORE-2301-GUARDGAPS: `!` belongs to ONE command of the chain; a later `scan && git push` keeps its own gate, an earlier one is not inherited."""
        for command, refused in (
                ('! gitleaks detect; gitleaks detect && git push', False),
                ('! gitleaks detect || true; gitleaks detect --no-git && git push', False),
                ('gitleaks detect && git push; ! gitleaks detect', False),
                ('! gitleaks detect | tail; skillsync leakcheck && git push', False),
                ('! gitleaks detect && gitleaks detect && git push', False),
                ('gitleaks detect && ! gitleaks detect && git push', True),   # the negated scan is the one the push follows
        ):
            with self.subTest(command=command):
                self.assertIs(gate(command), refused)

    def test_wrapper_options_do_not_hide_the_push(self):
        for command, refused in wrapper_rows('git push'):   # CORE-2101-A9 K6: the push behind a wrapper, after a scan that does not gate it
            text = 'gitleaks detect | tail; ' + command
            with self.subTest(command=text):
                self.assertIs(gate(text), refused)

    def test_split_string_semantics_and_end_of_options(self):
        for command, refused in review_rows('git push'):
            text = 'gitleaks detect | tail; ' + command
            with self.subTest(command=text):
                self.assertIs(gate(text), refused)

    def test_the_exception_on_the_push_lets_it_through(self):
        self.assertFalse(gate(EXCEPTED))
        self.assertTrue(guard.push_gate_violation(EXCEPTED.replace("SKILLSYNC_GUARD_EXCEPT='scan read in the previous call' ", '')))
        self.assertTrue(guard.push_gate_violation("gitleaks detect | tail; SKILLSYNC_GUARD_EXCEPT='' git push"))   # an empty reason is no exception

    def test_parse_records_the_operator_that_ends_a_command(self):
        commands = guard.parse('a | b; c && d || e & f\ng')
        self.assertEqual([c.sep for c in commands], ['|', ';', '&&', '||', '&', '\n', ''])

    def test_odd_input_never_raises(self):
        for text in ('', ' ', 'gitleaks', 'gitleaks |', '| git push', ';;', 'gitleaks;', "bash -c", "bash -c 'gitleaks | x; git push", 'gitleaks (' * 50):
            with self.subTest(text=text[:30]):
                self.assertIn(gate(text), (True, False))


class Protocol(unittest.TestCase):
    def run_hook(self, command, *args, tool='Bash'):
        temp = tempfile.TemporaryDirectory(prefix='skillsync-pushgate-')
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve() / 'proj'
        (root / '.git').mkdir(parents=True)
        payload = {'tool_name': tool, 'tool_input': {'command': command}, 'cwd': str(root), 'session_id': 's1'}
        env = {**os.environ, 'HOME': str(root)}
        return subprocess.run([sys.executable, str(HOOK), *args], input=json.dumps(payload), capture_output=True, text=True, timeout=30, cwd=root, env=env)

    def test_a_refused_push_is_exit_2_with_the_way_out(self):
        done = self.run_hook('gitleaks detect --no-git | tail -3; git commit -m x; git push')
        self.assertEqual(done.returncode, 2, done.stderr)
        self.assertIn('bramka push', done.stderr)
        self.assertIn('&&', done.stderr)
        self.assertIn('SKILLSYNC_GUARD_EXCEPT', done.stderr)
        self.assertEqual(done.stdout, '')

    def test_the_gate_does_not_depend_on_mode(self):
        done = self.run_hook('gitleaks detect | tail; git push', '--mode', 'off')
        self.assertEqual(done.returncode, 2, done.stderr)

    def test_a_gated_push_and_other_tools_pass(self):
        for command, tool in (('gitleaks detect --no-git && git push', 'Bash'), ('git push', 'Bash'), ('gitleaks detect | tail; git push', 'Read')):
            done = self.run_hook(command, tool=tool)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertNotIn('blad hooka', done.stderr)

    def test_the_exception_passes_and_says_nothing(self):
        done = self.run_hook(EXCEPTED)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertNotIn('bramka push', done.stderr)
        self.assertNotIn('blad hooka', done.stderr)


if __name__ == '__main__':
    unittest.main()
