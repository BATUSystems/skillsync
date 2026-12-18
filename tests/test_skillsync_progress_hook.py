"""CORE-2900-PROGRESS-HOOK: the reminder about `checkpoints.md` for a session without sub-agents (after `git commit` and at the start of a turn).

Contract (spec): `link` writes two more entries of the closure script `check-closure.py`, both marked with the argument `--progress`:
`PostToolUse` (matcher `Bash`, `if: Bash(git commit *)`, timeout 5) and `UserPromptSubmit` (matcher `''`, timeout 5), switched by the manifest key
`hooks.progress_nudge` (on by default where `hooks.plan_nudge` is, off with `false`; `plan_nudge: false` does not switch it off). The script, for these events,
says something only when `plan-fresh` reports `checkpoints-missing|unreadable|silent`, once per (session, code, plan) in a window of 35 minutes, as
`hookSpecificOutput.additionalContext`, never blocks, exit 0; a command that is not a commit leaves before `plan-fresh` is started.
"""
import json
import os
import shlex
import sys
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import test_skillsync_closure as base  # noqa: E402

COMMIT = {'hook_event_name': 'PostToolUse', 'tool_name': 'Bash', 'tool_input': {'command': 'git commit -m x'}, 'tool_response': {}, 'tool_use_id': 't1'}
PROMPT = {'hook_event_name': 'UserPromptSubmit', 'prompt': 'continue'}
WINDOW_SECONDS = 35 * 60


def record_json(run, moment):
    from datetime import datetime
    at = datetime.fromtimestamp(moment).astimezone().isoformat()
    return json.dumps({'schema_version': 1, 'run_id': run, 'checkpoints': [
        {'step': 'A-1', 'status': 'PASS', 'evidence': [{'path': 'docs/x.md', 'sha256': 'b' * 64}], 'next': 'n', 'recorded_at': at,
         'fingerprint': {'head': None, 'digest': 'a' * 64}, 'duration_seconds': None, 'cost': None, 'attempt': 1, 'cause': None,
         'provenance': 'operator-recorded'}]})


class ProgressCase(base.FreshnessCase):
    def setUp(self):
        super().setUp()
        self.marker = Path(self.tmp) / 'cli-called'
        self.probe = json.dumps([sys.executable, '-c', f'import pathlib, sys; pathlib.Path({str(self.marker)!r}).write_text("x"); sys.exit(3)'])

    def record(self, age=60):
        directory = self.root / '.skillsync' / 'runs'
        directory.mkdir(parents=True, exist_ok=True)
        (directory / f'{base.RUN_ID}.json').write_text(record_json(base.RUN_ID, time.time() - age), encoding='utf-8')

    def missing(self):
        """A record of the run and no `checkpoints.md`: `checkpoints-missing`."""
        self.record()

    def silent_log(self):
        """A readable log older than the window and an old record: `checkpoints-silent`."""
        self.checkpoint('- 10:00 w toku: A-1, A-2')
        old = time.time() - 3 * WINDOW_SECONDS
        os.utime(self.root / '.skillsync' / 'runs' / base.RUN_ID / 'checkpoints.md', (old, old))
        self.record(age=3 * WINDOW_SECONDS)

    def event(self, payload, session='s1', cli='default', extra=None):
        """Starts the hook as the generated entries do: with `--progress` after `--cli`."""
        import subprocess
        args = [sys.executable, str(self.hook)]
        if cli == 'default':
            args += ['--cli', self.cli_json]
        elif cli is not None:
            args += ['--cli', cli]
        args.append('--progress')
        raw = json.dumps({'cwd': str(self.root), 'session_id': session, **payload})
        result = subprocess.run(args, input=raw, capture_output=True, text=True, timeout=60, cwd=self.root,
                                env={**base.hook_env(), 'TMPDIR': self.tmp, 'TMP': self.tmp, 'TEMP': self.tmp, **(extra or {})})
        self.assertNotIn('Traceback', result.stderr, result.stderr)
        return result

    def context(self, result, event):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, '')
        data = json.loads(result.stdout)
        self.assertEqual(list(data), ['hookSpecificOutput'])
        self.assertEqual(data['hookSpecificOutput']['hookEventName'], event)
        return data['hookSpecificOutput']['additionalContext']

    def assertSilent(self, result):
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, '', ''))


@base.needs_hook
class ProgressHook(ProgressCase):
    def test_a_commit_without_a_log_reminds_the_model(self):
        self.missing()
        text = self.context(self.event(COMMIT), 'PostToolUse')
        self.assertIn('checkpoints-missing', text)
        self.assertIn('checkpoints.md', text)

    def test_the_start_of_a_turn_reminds_the_model(self):
        self.missing()
        text = self.context(self.event(PROMPT), 'UserPromptSubmit')
        self.assertIn('checkpoints-missing', text)

    def test_a_silent_log_is_reminded_too(self):
        self.silent_log()
        self.assertIn('checkpoints-silent', self.context(self.event(COMMIT), 'PostToolUse'))

    def test_a_healthy_log_costs_nothing(self):
        self.checkpoint('- 10:00 w toku: A-1, A-2')
        self.record(age=30)
        self.assertSilent(self.event(COMMIT))
        self.assertSilent(self.event(PROMPT))

    def test_other_findings_of_plan_fresh_are_not_this_hooks_business(self):
        self.stale()   # a step reported as done but unchecked in the plan: the business of the nudge and of Stop
        self.assertSilent(self.event(COMMIT))
        self.assertSilent(self.event(PROMPT))

    def test_a_command_that_is_not_a_commit_does_not_start_plan_fresh(self):
        self.missing()
        for command in ('git status', 'ls -la', 'echo git commit', 'git commit-tree HEAD^{tree}', 'git log --grep commit', 'gitk commit', 'git\ncommitx', 'echo gitcommit', ''):
            with self.subTest(command=command):
                self.marker.unlink(missing_ok=True)
                result = self.event({**COMMIT, 'tool_input': {'command': command}}, cli=self.probe, session=f's-{abs(hash(command))}')
                self.assertSilent(result)
                self.assertFalse(self.marker.exists(), 'plan-fresh was started for a command that is not a commit')

    def test_the_commit_forms_that_count(self):
        self.missing()
        for command in ('git commit -m "x"', 'git commit', 'git -C /tmp/x commit -m x', 'cd sub && git commit --amend', 'git add . && git commit -m m',
                        'git add -A; git commit -am m', '(git commit -m m)', 'git -c user.name=a commit -m m', 'git add -A\ngit commit -m x',
                        'git  commit -m x', 'git -C "my dir" commit -m x', 'git -c user.name="A B" commit -m x', 'git --git-dir x commit',
                        'if true; then git commit -m x; fi', 'GIT_AUTHOR_NAME=a git commit -m x', 'bash -c "git commit -m x"', 'env X=1 git commit'):
            with self.subTest(command=command):
                self.marker.unlink(missing_ok=True)
                self.event({**COMMIT, 'tool_input': {'command': command}}, cli=self.probe, session=f'c-{abs(hash(command))}')
                self.assertTrue(self.marker.exists(), 'plan-fresh was not started for a commit')

    def test_one_reminder_per_session_and_code_in_the_window(self):
        self.missing()
        self.assertIn('checkpoints-missing', self.context(self.event(COMMIT), 'PostToolUse'))
        self.assertSilent(self.event(COMMIT))
        self.assertSilent(self.event(PROMPT))   # the same code for the same plan: also across the two events
        self.assertIn('checkpoints-missing', self.context(self.event(COMMIT, session='s2'), 'PostToolUse'))

    def test_the_reminder_returns_after_the_window(self):
        self.missing()
        self.context(self.event(COMMIT), 'PostToolUse')
        self.assertSilent(self.event(COMMIT))
        markers = list((Path(self.tmp)).glob('skillsync-closure-*/*'))
        self.assertTrue(markers, 'the reminder leaves no marker in the temporary directory')
        old = time.time() - WINDOW_SECONDS - 60
        for marker in markers:
            os.utime(marker, (old, old))
        self.assertIn('checkpoints-missing', self.context(self.event(COMMIT), 'PostToolUse'))

    def test_the_markers_are_not_shared_with_the_nudge_or_stop(self):
        self.missing()
        self.context(self.event(COMMIT), 'PostToolUse')
        nudge = self.fire(payload=base.POST)   # the entry of the nudge (no `--progress`): its own markers
        self.assertIn('checkpoints-missing', self.context(nudge, 'PostToolUse'))

    def test_it_never_blocks_and_leaves_with_zero(self):
        self.missing()
        for payload in (COMMIT, PROMPT, {**COMMIT, 'stop_hook_active': True}, {**PROMPT, 'stop_hook_active': True}):
            result = self.event(payload, session=f'z-{id(payload)}-{payload.get("stop_hook_active")}')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stderr, '')

    def test_silent_in_a_subagent_without_a_cli_and_on_garbage(self):
        self.missing()
        self.assertSilent(self.event({**COMMIT, 'agent_id': 'a1', 'agent_type': 'implementer'}))
        self.assertSilent(self.event(COMMIT, cli=None, session='nocli'))
        for bad in ('{not json', '[]', json.dumps(['/no/such/program-skillsync']), json.dumps([sys.executable, '-c', 'print("not json")'])):
            self.assertSilent(self.event(COMMIT, cli=bad, session=f'bad-{abs(hash(bad))}'))
        raw = subprocess_run_hook(self, '{nie json')
        self.assertSilent(raw)

    def test_silent_without_a_plan(self):
        self.missing()
        (self.root / base.FRESH_PLAN).unlink()
        self.git('add', '-A')
        self.git('commit', '-qm', 'no plan')
        self.assertSilent(self.event(COMMIT))


STOP = {'hook_event_name': 'Stop', 'stop_hook_active': False}


@base.needs_hook
class StrictStop(ProgressCase):
    """`hooks.progress_nudge: strict`: the entry `Stop --progress` blocks once per (session, code, plan) with `decision: block`."""

    def block(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stderr, '')
        data = json.loads(result.stdout)
        self.assertEqual(data['decision'], 'block')
        return data['reason']

    def test_a_missing_log_blocks_once(self):
        self.missing()
        reason = self.block(self.event(STOP))
        self.assertIn('checkpoints-missing', reason)
        self.assertIn('checkpoints.md', reason)
        self.assertSilent(self.event(STOP))
        self.assertIn('checkpoints-missing', self.block(self.event(STOP, session='s2')))

    def test_stop_hook_active_never_blocks_again(self):
        self.missing()
        self.assertSilent(self.event({**STOP, 'stop_hook_active': True}))

    def test_a_silent_log_blocks(self):
        self.silent_log()
        self.assertIn('checkpoints-silent', self.block(self.event(STOP)))

    def test_a_healthy_log_and_a_subagent_are_silent(self):
        self.checkpoint('- 10:00 w toku: A-1, A-2')
        self.record(age=30)
        self.assertSilent(self.event(STOP))
        self.missing_after_healthy = None
        (self.root / '.skillsync' / 'runs' / base.RUN_ID / 'checkpoints.md').unlink()
        self.assertSilent(self.event({**STOP, 'agent_id': 'a1'}))

    def test_the_reminders_of_the_commit_do_not_use_up_the_block(self):
        self.missing()
        self.context(self.event(COMMIT), 'PostToolUse')
        self.assertIn('checkpoints-missing', self.block(self.event(STOP)))

    def test_without_the_progress_flag_the_stop_entry_of_the_closure_stays_as_before(self):
        self.missing()
        result = self.fire(payload=STOP)
        self.assertNotIn('"decision"', result.stdout)


def subprocess_run_hook(case, text):
    import subprocess
    return subprocess.run([sys.executable, str(case.hook), '--cli', case.cli_json, '--progress'], input=text, capture_output=True, text=True, timeout=30, cwd=case.root)


class ProgressLink(base.ClosureLink):
    """`link` writes and keeps the two entries of the progress reminder."""

    def progress(self, data=None, event='PostToolUse'):
        found = []
        for group in ((data or self.local()).get('hooks') or {}).get(event, []):
            for hook in group.get('hooks', []):
                if '--progress' in json.dumps(hook):
                    found.append((group, hook))
        return found

    def stop_progress(self):
        return [hook for _group, hook in self.progress(event='Stop')]

    def test_strict_adds_the_stop_entry_and_other_values_do_not(self):
        self.link()
        self.assertEqual(self.stop_progress(), [])
        self.manifest['hooks'] = {'progress_nudge': 'strict'}
        self.save()
        self.link()
        (group, hook), = self.progress(event='Stop')
        self.assertEqual(group.get('matcher'), '')
        self.assertEqual(hook.get('timeout'), 5)
        self.assertEqual(len(self.progress()), 1)
        self.assertEqual(len(self.progress(event='UserPromptSubmit')), 1)
        self.assertEqual(len(self.closure_commands(self.local())), 2)   # the closure and the strict entry share the script
        before = (self.root / self.LOCAL).read_bytes()
        self.link()
        self.assertEqual((self.root / self.LOCAL).read_bytes(), before)
        self.manifest['hooks'] = {'progress_nudge': True}
        self.save()
        self.link()
        self.assertEqual(self.stop_progress(), [])
        self.assertEqual(len(self.progress()), 1)
        self.assertEqual(len(self.closure_commands(self.local())), 1)

    def test_strict_switched_off_removes_every_progress_entry(self):
        self.manifest['hooks'] = {'progress_nudge': 'strict'}
        self.save()
        self.link()
        self.manifest['hooks'] = {'progress_nudge': False}
        self.save()
        self.link()
        for event in ('PostToolUse', 'UserPromptSubmit', 'Stop'):
            self.assertEqual(self.progress(event=event), [], event)
        self.assertEqual(len(self.closure_commands(self.local())), 1)

    def test_strict_keeps_the_script_while_it_is_the_only_entry(self):
        self.manifest['hooks'] = {'stop_closure': False, 'plan_nudge': False, 'progress_nudge': 'strict'}
        self.save()
        self.link()
        self.assertTrue((self.root / self.HOOK_PATH).is_file())
        self.assertEqual(len(self.stop_progress()), 1)
        self.manifest['hooks'] = {'stop_closure': False, 'plan_nudge': False, 'progress_nudge': False}
        self.save()
        self.link()
        self.assertFalse((self.root / self.HOOK_PATH).exists())

    def test_link_writes_both_entries(self):
        self.link()
        (post_group, post), = self.progress()
        self.assertEqual(post_group.get('matcher'), 'Bash')
        self.assertEqual(post.get('if'), 'Bash(git commit *)')
        self.assertEqual(post.get('timeout'), 5)
        self.assertIn('check-closure.py', post['command'])
        (prompt_group, prompt), = self.progress(event='UserPromptSubmit')
        self.assertEqual(prompt_group.get('matcher'), '')
        self.assertNotIn('if', prompt)
        self.assertEqual(prompt.get('timeout'), 5)
        parts = shlex.split(prompt['command'].rpartition('"$f" ')[2].rstrip().removesuffix('; fi'))
        self.assertEqual(parts[0], '--cli')
        self.assertTrue(Path(json.loads(parts[1])[1]).is_file())
        self.assertEqual(parts[-1], '--progress')

    def test_the_older_entries_are_not_disturbed(self):
        self.link()
        self.assertEqual(len(self.closure_commands(self.local())), 1)   # Stop
        nudge = [item for item in self.post_hooks() if '--progress' not in json.dumps(item[1])]
        self.assertEqual([matcher for matcher, _hook in nudge], ['Agent|Task'])

    def test_a_second_link_changes_nothing(self):
        self.link()
        before = (self.root / self.LOCAL).read_bytes()
        self.link()
        self.assertEqual((self.root / self.LOCAL).read_bytes(), before)

    def test_progress_nudge_false_removes_only_the_two_entries(self):
        self.link()
        self.manifest['hooks'] = {'progress_nudge': False}
        self.save()
        self.link()
        self.assertEqual(self.progress(), [])
        self.assertEqual(self.progress(event='UserPromptSubmit'), [])
        self.assertEqual(len(self.closure_commands(self.local())), 1)
        self.assertEqual(len(self.post_hooks()), 1)
        self.assertTrue((self.root / self.HOOK_PATH).is_file())

    def test_plan_nudge_false_does_not_switch_the_progress_reminder_off(self):
        self.manifest['hooks'] = {'plan_nudge': False}
        self.save()
        self.link()
        self.assertEqual(len(self.progress()), 1)
        self.assertEqual(len(self.progress(event='UserPromptSubmit')), 1)

    def test_the_script_stays_while_any_entry_needs_it(self):
        self.manifest['hooks'] = {'stop_closure': False, 'plan_nudge': False}
        self.save()
        self.link()
        self.assertTrue((self.root / self.HOOK_PATH).is_file())
        self.assertEqual(len(self.progress()), 1)
        self.manifest['hooks'] = {'stop_closure': False, 'plan_nudge': False, 'progress_nudge': False}
        self.save()
        self.link()
        self.assertFalse((self.root / self.HOOK_PATH).exists())
        self.assertEqual(self.progress(), [])

    def test_foreign_entries_survive_in_both_events(self):
        foreign_post = {'matcher': 'Bash', 'hooks': [{'type': 'command', 'command': 'echo obcy'}]}
        foreign_prompt = {'matcher': '', 'hooks': [{'type': 'command', 'command': 'echo obcy2'}]}
        (self.root / '.claude').mkdir(exist_ok=True)
        (self.root / self.LOCAL).write_text(json.dumps({'hooks': {'PostToolUse': [foreign_post], 'UserPromptSubmit': [foreign_prompt]}}), encoding='utf-8')
        self.link()
        data = self.local()
        self.assertIn(foreign_post, data['hooks']['PostToolUse'])
        self.assertIn(foreign_prompt, data['hooks']['UserPromptSubmit'])
        self.manifest['hooks'] = {'progress_nudge': False}
        self.save()
        self.link()
        data = self.local()
        self.assertIn(foreign_post, data['hooks']['PostToolUse'])
        self.assertEqual(data['hooks']['UserPromptSubmit'], [foreign_prompt])

    def test_a_changed_filter_is_repaired(self):
        self.link()
        data = self.local()
        for group in data['hooks']['PostToolUse']:
            for hook in group['hooks']:
                if '--progress' in json.dumps(hook):
                    hook['if'] = 'Bash(git *)'
        (self.root / self.LOCAL).write_text(json.dumps(data), encoding='utf-8')
        self.link()
        (_group, hook), = self.progress()
        self.assertEqual(hook.get('if'), 'Bash(git commit *)')

    def test_no_entries_without_the_feature_skill(self):
        self.manifest['skills'] = []
        self.save()
        self.link()
        if (self.root / self.LOCAL).exists():
            self.assertEqual(self.progress(), [])
            self.assertEqual(self.progress(event='UserPromptSubmit'), [])

    def test_claude_false_removes_them_with_the_rest(self):
        self.link()
        self.manifest['claude'] = False
        self.save()
        self.link()
        if (self.root / self.LOCAL).exists():
            self.assertEqual(self.progress(), [])
            self.assertEqual(self.progress(event='UserPromptSubmit'), [])


if __name__ == '__main__':
    unittest.main()
