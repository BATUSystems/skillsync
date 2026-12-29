"""CORE-2101-A9, step A-3 (spec K1-K3; "Kontrakty": manifest keys, host rules, block and merge, hook arguments, `doctor`): what the generator
writes to keep the host and the hook away from files with secrets.

Pinned contract:
 * manifest `hooks:`: `guard_secrets: deny|off` (also true/false; default and every unusable value: deny), `secret_files`, `secret_allow`
   (file name patterns with `*` and `?`; an unusable one is dropped with a problem and never weakens the blocking);
 * `link` writes a block of `permissions.deny` between two marker rules at position 0, in the order project, exempt, allow, home; rules outside the
   block, their order and other keys stay; a second `link` does not write;
 * `off` and `claude: false` remove only the block(s) between markers and the arguments of the hook, in one write of the settings file;
 * every write of `settings.local.json` is atomic (temporary file next to the target, `os.replace`), only after the temporary name is in
   `.claude/.gitignore` and git ignores it (outside a git work tree the condition does not apply; any other git error means no write);
 * the guard of commands gets `--secrets deny` and repeated `--secret-file`, `--secret-allow`; the data file is copied next to it;
 * `doctor` reports the state and every drift, also with `claude: false`.

Every test works on temporary directories with an isolated HOME and `SKILLSYNC_CONFIG`; no `link` on a real project. Marker strings and home paths
are plain data; there is no secret in this file."""
import contextlib
import io
import json
import os
import shlex
import stat
import subprocess
import sys
import sys as _sys_tmp_paths
import time
import unittest
from pathlib import Path
from pathlib import Path as _Path_tmp_paths
from unittest import mock

import yaml

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(HERE / 'fixtures' / 'hooksync'))
from layers_helpers import IsolatedTestCase, git, needs_mode_enforcement, needs_os_symlinks, needs_posix  # noqa: E402
_sys_tmp_paths.path.insert(0, str(_Path_tmp_paths(__file__).resolve().parent))  # noqa: E402
from tmp_paths import child, descend  # noqa: E402
import cases  # noqa: E402

from skillsync_workflow import boundary, guardhook, hooksync  # noqa: E402


sys.path.insert(0, str(Path(__file__).resolve().parent))   # tests/: secret_env
from secret_env import clean_environ  # noqa: E402


def setUpModule():
    """MASK-TESTENV: the module runs without the secrets of the machine (`tests/secret_env.py`); its own patches of `os.environ` add to that."""
    patcher = clean_environ()
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


LOCAL = cases.LOCAL
BACKUP = cases.BACKUP
DATA = REPO / 'skillsync_workflow' / 'data' / 'secret-files.json'
DATA_HOOK = '.claude/hooks/secret-files.json'
IGNORE = '.claude/.gitignore'
TMP_PREFIX = 'settings.local.json.skillsync-tmp'
TMP_LINE = TMP_PREFIX + '*'
B = 'Read(//skillsync-secrets/begin)'
E = 'Read(//skillsync-secrets/end)'

PROJECT = ['.envrc', '.env', '*.env', '.env.*', '.npmrc', '*.credentials.json', 'ConnectionString.config']
EXEMPT = ['*.example', '*.sample', '*.template']
HOME = ['~/.ssh/**', '~/.aws/**', '~/.azure/**', '~/.config/gh/**', '~/.config/gcloud/**', '~/.kube/config', '~/.docker/config.json', '~/.netrc',
        '~/.git-credentials', '~/.npmrc', '~/.pypirc', '~/.nuget/NuGet/NuGet.Config']


def block(files=(), allow=()):
    """The block the spec asks for, written out here (not taken from the code)."""
    rules = [f'Read(**/{item})' for item in [*PROJECT, *files]]
    rules += [f'Read(!**/{item})' for item in [*EXEMPT, *allow]]
    rules += [f'Read({item})' for item in HOME]
    unique = []
    for rule in rules:
        if rule not in unique:
            unique.append(rule)
    return [B, *unique, E]


def manifest(**hooks):
    claude = hooks.pop('claude', None)
    data = {'version': 1, 'project': {'name': 'Org/Secrets', 'type': 'local'}, 'skills': [], 'hooks': hooks}
    if claude is not None:
        data['claude'] = claude
    return data


class Base(IsolatedTestCase):
    def setUp(self):
        super().setUp()
        self.count = 0

    def project(self, local=None, name=None, repo=False):
        self.count += 1
        project = child(self.work, name or f'p{self.count}')
        project.mkdir()
        if repo:
            git(project, 'init', '-q')
        if local is not None:
            self.put(project, local)
        return project

    def put(self, project, data, rel=LOCAL):
        target = descend(project, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data if isinstance(data, bytes) else cases.json_bytes(data))
        return target

    def data(self, project, rel=LOCAL):
        return json.loads(descend(project, rel).read_bytes().decode('utf-8'))

    def deny(self, project):
        return self.data(project)['permissions']['deny']

    def sync(self, project, config=None, dry_run=False):
        """`hooksync.sync_secret_rules` inside the boundary of the project; returns `(printed text, the context)`."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), boundary.project(project) as ctx:
            with boundary.step():
                hooksync.sync_secret_rules(project, config if config is not None else manifest(), dry_run=dry_run)
        return out.getvalue(), ctx

    def stamp(self, project, rel=LOCAL):
        path = descend(project, rel)
        return path.read_bytes(), path.stat().st_mtime_ns

    def leftovers(self, directory):
        return sorted(entry.name for entry in Path(directory).iterdir() if entry.name.startswith(TMP_PREFIX)) if Path(directory).is_dir() else []

    def ignore_lines(self, project):
        path = descend(project, IGNORE)
        return path.read_text(encoding='utf-8').splitlines() if path.is_file() else []


# --------------------------------------------------------------------------------------------------------------
# manifest keys (K3)
# --------------------------------------------------------------------------------------------------------------
class ManifestKeys(unittest.TestCase):
    def test_default_is_deny_without_extras(self):
        self.assertEqual(guardhook.secret_settings({}), ('deny', [], [], []))
        self.assertEqual(guardhook.secret_settings({'hooks': 'broken'}), ('deny', [], [], []))

    def test_values_of_the_switch(self):
        for raw, mode in (('deny', 'deny'), (True, 'deny'), ('off', 'off'), (False, 'off')):
            with self.subTest(raw=raw):
                self.assertEqual(guardhook.secret_settings(manifest(guard_secrets=raw))[::3], (mode, []))

    def test_an_unusable_switch_stays_deny_with_a_problem(self):
        for raw in ('no', 'warn', '', 'OFF', 0, 1, 7, [], {}, ['off']):
            with self.subTest(raw=raw):
                mode, _, _, problems = guardhook.secret_settings(manifest(guard_secrets=raw))
                self.assertEqual(mode, 'deny')
                self.assertEqual(len(problems), 1)
                self.assertIn('hooks.guard_secrets', problems[0])

    def test_good_patterns_are_kept(self):
        good = ['appsettings*.json', 'Web.config', 'users.json', '??.key', 'a b.env', '*', 'x!y', 'a#b', 'a-b', 'a~b']
        mode, files, allow, problems = guardhook.secret_settings(manifest(secret_files=good, secret_allow=good))
        self.assertEqual((files, allow, problems), (good, good, []))

    BAD = ['', '.', '..', 'a/b', '/etc', 'a\\b', 'a)', 'x) Read(y', '**', 'a**b', 'a\nb', 'a\rb', 'a\0b', '!x', '#x', '-x', '~x', '~', 7, None, True, [], {},
           'a(b', '(', 'a[1].key', '[', 'a]', 'a{b,c}', '{', 'a}', 'C:x', 'a:b', ' a', 'a ', ' ', '\ta', 'a ']

    def test_a_dropped_pattern_of_secret_files_says_that_the_file_is_not_protected(self):
        files = guardhook.secret_settings(manifest(secret_files=['klucz[1].json']))[3]
        self.assertEqual(len(files), 1)
        self.assertIn('NOT protected', files[0])
        self.assertNotIn('klucz', files[0])
        allow = guardhook.secret_settings(manifest(secret_allow=['klucz[1].json']))[3]
        self.assertNotIn('NOT protected', allow[0], 'a dropped exception leaves the files protected')

    def test_an_exception_that_covers_a_built_in_pattern_warns_and_stays(self):
        for pattern in ('*', '*.*', '.env*', '.env', '.ENV', '*env', '?env', '*.env', '.env.*', '.envrc', '*rc', 'connectionstring.CONFIG', '*.json'):
            with self.subTest(pattern=pattern):
                config = manifest(secret_allow=['local.env', pattern])
                warnings = guardhook.secret_warnings(config)
                self.assertEqual(len(warnings), 1, warnings)
                self.assertRegex(warnings[0], r'hooks\.secret_allow: .*position 2 .*built-in')
                self.assertEqual(guardhook.secrets_config(config), {'files': [], 'allow': ['local.env', pattern]}, 'the behaviour does not change')

    def test_a_narrow_exception_gives_no_warning(self):
        for pattern in ('local.env', '.env.local', 'a*', '*.example', '*.key', '?.env', '.env.?', 'appsettings*.json', 'x.credentials.json', '.en?x', '.en', 'Connection'):
            with self.subTest(pattern=pattern):
                self.assertEqual(guardhook.secret_warnings(manifest(secret_allow=[pattern])), [])
        self.assertEqual(guardhook.secret_warnings(manifest(secret_files=['*'])), [], 'only an exception can lift a protection')

    def test_each_bad_pattern_is_dropped_with_a_problem_and_the_good_ones_stay(self):
        for key, index in (('secret_files', 1), ('secret_allow', 2)):
            for bad in self.BAD:
                with self.subTest(key=key, bad=bad):
                    result = guardhook.secret_settings(manifest(**{key: ['good.key', bad]}))
                    self.assertEqual(result[0], 'deny')
                    self.assertEqual(result[index], ['good.key'])
                    self.assertEqual(len(result[3]), 1)
                    self.assertIn(f'hooks.{key}', result[3][0])

    def test_a_value_that_is_not_a_list_gives_nothing_and_a_problem(self):
        for key in ('secret_files', 'secret_allow'):
            for bad in ('*.key', {'a': 1}, 5, False):
                with self.subTest(key=key, bad=bad):
                    mode, files, allow, problems = guardhook.secret_settings(manifest(**{key: bad}))
                    self.assertEqual((mode, files, allow), ('deny', [], []))
                    self.assertEqual(len(problems), 1)

    def test_a_problem_does_not_echo_the_value(self):
        problems = guardhook.secret_settings(manifest(guard_secrets='zmienna-warta', secret_files=['zla/sciezka']))[3]
        self.assertNotIn('zmienna-warta', ' '.join(problems))
        self.assertNotIn('zla/sciezka', ' '.join(problems))

    def test_config_of_the_hook(self):
        self.assertIsNone(guardhook.secrets_config(manifest(guard_secrets='off', secret_files=['a'])))
        self.assertEqual(guardhook.secrets_config({}), {'files': [], 'allow': []})
        self.assertEqual(guardhook.secrets_config(manifest(secret_files=['a', 'b', 'a'], secret_allow=['c', 'c'])), {'files': ['a', 'b'], 'allow': ['c']})


# --------------------------------------------------------------------------------------------------------------
# the rules of the host and the hook arguments
# --------------------------------------------------------------------------------------------------------------
class Rules(unittest.TestCase):
    def test_the_block_of_a_plain_manifest(self):
        rules = guardhook.secret_block({})
        self.assertEqual(rules, block())
        self.assertEqual((rules[0], rules[1], rules[-1]), (B, 'Read(**/.envrc)', E))

    def test_order_of_the_parts_with_extras(self):
        rules = guardhook.secret_block(manifest(secret_files=['users.json'], secret_allow=['local.env']))
        self.assertEqual(rules, block(['users.json'], ['local.env']))
        last_project = rules.index('Read(**/users.json)')
        first_negation = rules.index('Read(!**/*.example)')
        allowed = rules.index('Read(!**/local.env)')
        first_home = rules.index('Read(~/.ssh/**)')
        self.assertTrue(last_project < first_negation < allowed < first_home, rules)
        self.assertFalse([rule for rule in rules[first_home:] if rule.startswith('Read(!')], 'no negation stands behind a home rule (P6)')

    def test_repeated_patterns_go_in_once(self):
        rules = guardhook.secret_block(manifest(secret_files=['*.env', 'x', 'x'], secret_allow=['*.example', 'y', 'y']))
        self.assertEqual(len(rules), len(set(rules)))
        self.assertEqual(rules, block(['x'], ['y']))

    def test_allow_adds_no_home_exception(self):
        rules = guardhook.secret_block(manifest(secret_allow=['config']))
        self.assertIn('Read(~/.kube/config)', rules)
        self.assertGreater(rules.index('Read(~/.kube/config)'), rules.index('Read(!**/config)'))

    def test_the_block_does_not_depend_on_the_switch(self):
        self.assertEqual(guardhook.secret_block(manifest(guard_secrets='off')), block())

    def test_missing_or_broken_data_gives_none(self):
        for content in (None, '{nie json', '[]', '{"project": [".env"], "exempt": []}', '{"project": [], "exempt": [], "home": []}',
                        '{"project": [1], "exempt": [], "home": ["~/x"]}'):
            with self.subTest(content=content):
                with _temporary_data(self, content) as path, mock.patch.object(guardhook, 'SECRETS_DATA', path):
                    self.assertIsNone(guardhook.secret_block({}))

    def test_arguments_of_the_hook(self):
        command = guardhook.hook_command('python3', 'deny', [], secrets={'files': ['a b', 'x*.json'], 'allow': ['?.env']})
        words = shlex.split(command.split('"$f" ', 1)[1].rsplit('; fi', 1)[0])
        self.assertEqual(words[words.index('--secrets'):],
                         ['--secrets', 'deny', '--secret-file', 'a b', '--secret-file', 'x*.json', '--secret-allow', '?.env'])
        self.assertEqual(guardhook.command_secrets(command), {'files': ['a b', 'x*.json'], 'allow': ['?.env']})

    def test_the_arguments_are_read_from_the_call_of_the_script_whatever_the_values_hold(self):
        secrets = {'files': ['"$f" x'], 'allow': ['; then "$f" y']}
        command = guardhook.hook_command('python3', 'deny', ['dwie\nlinie'], secrets=secrets)
        self.assertEqual(guardhook.command_secrets(command), secrets)
        self.assertEqual(guardhook.command_args(command), ('deny', ['dwie\nlinie']))
        self.assertEqual(guardhook._script_args(command)[:2], ['--mode', 'deny'], 'nothing of the shell test before the call is read as an argument')

    def test_without_secrets_the_command_keeps_its_old_bytes(self):
        old = guardhook.hook_command('python3', 'deny', ['x'])
        self.assertEqual(guardhook.hook_command('python3', 'deny', ['x'], secrets=None), old)
        self.assertNotIn('--secret', old)
        self.assertIsNone(guardhook.command_secrets(old))

    def test_a_value_that_looks_like_a_flag_of_another_argument_is_not_read_as_ours(self):
        command = guardhook.hook_command('python3', 'deny', ['--secrets'])
        self.assertIsNone(guardhook.command_secrets(command))


@contextlib.contextmanager
def _temporary_data(case, content):
    import tempfile
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / 'secret-files.json'
        if content is not None:
            path.write_text(content, encoding='utf-8')
        yield path


# --------------------------------------------------------------------------------------------------------------
# "our block" (spec "Blok i scalanie")
# --------------------------------------------------------------------------------------------------------------
class OurBlock(unittest.TestCase):
    TABLE = {
        'empty': ([], None),
        'no markers': (['a', 'b'], None),
        'leading': ([B, 'a', E, 'u'], (0, 2)),
        'leading takes the first end': ([B, 'a', E, 'u', E], (0, 2)),
        'leading wins over a later pair': ([B, E, 'u', B, 'x', E], (0, 1)),
        'a second begin inside spoils the leading block': ([B, 'a', B, 'b', E], None),
        'a second begin inside, no clean pair': ([B, B, E], None),
        'clean pair further on': (['u', B, 'a', E, 'v'], (1, 3)),
        'two begins, one end, not leading': (['u', B, B, E], None),
        'two pairs, none leading': (['u', B, E, B, E], None),
        'end before begin': ([E, 'a', B], None),
        'end first, then a clean order is impossible': ([E, B, 'a'], None),
        'lone begin': ([B, 'a'], None),
        'lone end': (['a', E], None),
        'lone begin at 0 with two ends later': ([B, E, E], (0, 1)),
        'not leading, two ends': (['u', B, E, E], None),
    }

    def test_every_layout(self):
        for label, (deny, expected) in self.TABLE.items():
            with self.subTest(label):
                self.assertEqual(guardhook.find_secret_block(deny), expected)

    def test_what_the_generator_can_produce(self):
        for rule in ('Read(**/.env)', 'Read(!**/*.example)', 'Read(**/users.json)', 'Read(!**/x?.env)', 'Read(~/.netrc)', 'Read(~/.ssh/**)'):
            self.assertTrue(guardhook.is_generated_rule(rule), rule)
        for rule in ('Read(./.env)', 'Read(**/a/b)', 'Read(!**/a/b)', 'Read(~/notes)', 'Read(!~/.netrc)', 'Edit(**/.env)', 'Read(//x)', 'Read(**/**)',
                     'Read(**/)', 'Read(**/.env) ', B, E, 7, None, {}):
            self.assertFalse(guardhook.is_generated_rule(rule), repr(rule))


class Merge(Base):
    USER = 'Read(./moje)'
    SAME = 'Read(**/.env)'   # identical to a rule of ours

    def check_twice(self, project, config=None):
        """The first sync, then a second one that must not write (bytes and mtime)."""
        first, _ = self.sync(project, config)
        os.utime(descend(project, LOCAL), ns=(10**18, 10**18))
        before = self.stamp(project)
        second, _ = self.sync(project, config)
        self.assertEqual(self.stamp(project), before, second)
        self.assertNotIn('Updated:', second)
        return first, second

    def test_a_new_file_gets_only_the_block(self):
        project = self.project()
        out, _ = self.sync(project)
        self.assertEqual(self.data(project), {'permissions': {'deny': block()}})
        self.assertIn('Updated:', out)

    def test_foreign_rules_order_and_keys_stay_and_the_block_is_first(self):
        original = {'env': {'A': 'ą'}, 'permissions': {'allow': ['Bash(ls:*)'], 'deny': [self.USER, self.SAME, 'Read(!**/moj.env)'], 'ask': ['x']},
                    'other': [1]}
        project = self.project(original)
        out, _ = self.check_twice(project)
        data = self.data(project)
        self.assertEqual(data['permissions']['deny'], block() + [self.USER, self.SAME, 'Read(!**/moj.env)'])
        self.assertEqual(list(data), ['env', 'permissions', 'other'])
        self.assertEqual({k: v for k, v in data['permissions'].items() if k != 'deny'}, {'allow': ['Bash(ls:*)'], 'ask': ['x']})
        self.assertEqual(data['env'], original['env'])
        self.assertNotIn('[warn]', out)

    # label -> (deny before, deny after `deny`, a warning expected, deny after `off` applied to the result)
    @property
    def layouts(self):
        u, s, new = self.USER, self.SAME, block()
        stale = [B, 'Read(**/old.key)', E]
        return {
            'no block': ([u], new + [u], False, [u]),
            'current block': (new + [u], new + [u], False, [u]),
            'identical user rule behind the block': (new + [s], new + [s], False, [s]),
            'stale block replaced': (stale + [u], new + [u], False, [u]),
            'rule before the block ends up behind it': ([u, *stale, s], new + [u, s], False, [u, s]),
            'foreign entries inside move behind': ([B, u, 'Read(**/old.key)', 'Edit(x)', E, s], new + [u, 'Edit(x)', s], True, [u, 'Edit(x)', s]),
            'non-string inside is kept': ([B, 7, E], new + [7], True, [7]),
            'lone begin': ([B, u], new + [B, u], True, [B, u]),
            'lone end': ([u, E], new + [u, E], True, [u, E]),
            'end before begin': ([E, u, B], new + [E, u, B], True, [E, u, B]),
            'double begin': ([B, s, B, u, E], new + [B, s, B, u, E], True, [B, s, B, u, E]),
            'stray after our block': ([*new, u, E], new + [u, E], True, [u, E]),
            'second pair after our block goes only at off': ([*new, u, B, 'Read(**/x)', 'Edit(y)', E], new + [u, B, 'Read(**/x)', 'Edit(y)', E],
                                                             True, [u, 'Edit(y)']),
            'two stale pairs, not leading': ([u, B, E, B, E], new + [u, B, E, B, E], True, [u, B, E, B, E]),
            'markers only': ([B, E], new, False, None),
        }

    def test_every_layout_under_deny_then_off(self):
        for label, (before, after, warns, off) in self.layouts.items():
            with self.subTest(label):
                project = self.project({'permissions': {'allow': ['A'], 'deny': before}})
                first, second = self.check_twice(project)
                self.assertEqual(self.deny(project), after)
                self.assertEqual('[warn]' in first, warns, first)
                self.sync(project, manifest(guard_secrets='off'))
                self.assertEqual(self.data(project)['permissions'], {'allow': ['A'], 'deny': off} if off else {'allow': ['A']})
                self.check_twice(project, manifest(guard_secrets='off'))

    def test_off_removes_empty_containers(self):
        project = self.project({'env': {}, 'permissions': {'deny': block()}})
        self.sync(project, manifest(guard_secrets='off'))
        self.assertEqual(self.data(project), {'env': {}})

    def test_off_without_a_block_does_not_write_and_keeps_empty_containers(self):
        for original in ({'permissions': {}}, {'permissions': {'deny': []}}, {'permissions': {'deny': [self.SAME]}}, {}):
            with self.subTest(original=original):
                project = self.project(original)
                before = self.stamp(project)
                out, _ = self.sync(project, manifest(guard_secrets='off'))
                self.assertEqual((self.stamp(project), out), (before, ''))

    def test_off_without_a_file_creates_nothing(self):
        project = self.project()
        out, _ = self.sync(project, manifest(guard_secrets='off'))
        self.assertEqual((list(project.iterdir()), out), ([], ''))

    def test_claude_false_removes_the_block_only(self):
        for claude in (False, {'enabled': False}):
            with self.subTest(claude=claude):
                project = self.project({'permissions': {'deny': block() + [self.SAME]}})
                self.sync(project, manifest(claude=claude))
                self.assertEqual(self.deny(project), [self.SAME])
                self.check_twice(project, manifest(claude=claude))

    def test_a_negation_moved_out_of_the_block_is_named_as_lifting_it(self):
        project = self.project({'permissions': {'deny': [B, 'Read(!**/obcy/wzor)', 'Read(./moje)', E]}})
        out, _ = self.sync(project)
        self.assertEqual(self.deny(project), block() + ['Read(!**/obcy/wzor)', 'Read(./moje)'])
        self.assertIn('1 of them is a `!` rule', out)
        self.assertIn('lifts the protection of the block', out)
        self.assertNotIn('obcy', out, 'rules are not echoed')
        project = self.project({'permissions': {'deny': [B, 'Read(./moje)', E]}})
        out, _ = self.sync(project)
        self.assertIn('moved behind the block', out)
        self.assertNotIn('lifts', out)

    def test_the_block_follows_the_manifest(self):
        project = self.project({'permissions': {'deny': [self.USER]}})
        self.sync(project, manifest(secret_files=['users.json'], secret_allow=['local.env']))
        self.assertEqual(self.deny(project), block(['users.json'], ['local.env']) + [self.USER])
        out, _ = self.sync(project)
        self.assertEqual(self.deny(project), block() + [self.USER])
        self.assertNotIn('[warn]', out, 'rules of an older manifest are rules the generator produces')

    def test_bad_types_are_a_warning_and_nothing_is_written(self):
        for original in ({'permissions': 'x'}, {'permissions': []}, {'permissions': None}, {'permissions': {'deny': 'Read(x)'}},
                         {'permissions': {'deny': None}}, {'permissions': {'deny': {B: 1}}}):
            with self.subTest(original=original):
                project = self.project(original)
                before = self.stamp(project)
                out, _ = self.sync(project)
                self.assertEqual(self.stamp(project), before)
                self.assertIn('[warn]', out)
                self.assertFalse(self.leftovers(project / '.claude'))

    def test_an_unreadable_file_is_a_warning(self):
        project = self.project(b'{ nie json')
        before = self.stamp(project)
        out, _ = self.sync(project)
        self.assertEqual(self.stamp(project), before)
        self.assertIn('[warn]', out)
        out, _ = self.sync(project, manifest(guard_secrets='off'))
        self.assertEqual(out, '', 'off and no marker in the broken file: nothing of ours to report here')
        project = self.project(f'{{ "{B}"'.encode('utf-8'))
        out, _ = self.sync(project, manifest(guard_secrets='off'))
        self.assertIn('[warn]', out)

    def test_missing_data_keeps_the_existing_block(self):
        project = self.project({'permissions': {'deny': block()}})
        before = self.stamp(project)
        with mock.patch.object(guardhook, 'SECRETS_DATA', project / 'missing.json'):
            out, _ = self.sync(project)
        self.assertEqual(self.stamp(project), before)
        self.assertIn('[warn]', out)

    def test_a_tracked_file_is_not_written_and_gets_no_ignore_line(self):
        for original, config in (({'permissions': {'deny': [self.USER]}}, manifest()), ({'permissions': {'deny': block()}}, manifest(guard_secrets='off'))):
            with self.subTest(config=config['hooks']):
                project = self.project(original, repo=True)
                git(project, 'add', '-f', LOCAL)
                before = self.stamp(project)
                out, _ = self.sync(project, config)
                self.assertEqual(self.stamp(project), before)
                self.assertIn('tracked by git', out)
                self.assertFalse(descend(project, IGNORE).exists())
                self.assertFalse(descend(project, BACKUP).exists())

    def test_dry_run_writes_nothing(self):
        project = self.project({'permissions': {'deny': [self.USER]}})
        before = self.stamp(project)
        out, _ = self.sync(project, dry_run=True)
        self.assertEqual(self.stamp(project), before)
        self.assertEqual(sorted(entry.name for entry in (project / '.claude').iterdir()), ['settings.local.json'])
        self.assertIn('[dry-run] Would update', out)

    def test_the_earliest_backup_is_kept(self):
        original = cases.json_bytes({'permissions': {'deny': [self.USER]}})
        project = self.project(original)
        self.sync(project)
        self.assertEqual(descend(project, BACKUP).read_bytes(), original)
        self.sync(project, manifest(guard_secrets='off'))
        self.assertEqual(descend(project, BACKUP).read_bytes(), original)

    def test_the_line_ending_is_kept(self):
        project = self.project(cases.json_bytes({'permissions': {'deny': [self.USER]}}, eol='\r\n'))
        self.sync(project)
        raw = descend(project, LOCAL).read_bytes()
        self.assertIn(b'\r\n', raw)
        self.assertNotIn(b'\n', raw.replace(b'\r\n', b''))


# --------------------------------------------------------------------------------------------------------------
# the atomic write (spec "Zapis ustawień jest atomowy")
# --------------------------------------------------------------------------------------------------------------
class AtomicWrite(Base):
    ORIGINAL = {'env': {'A': '1'}, 'permissions': {'deny': ['Read(./moje)']}}

    def refused(self, project, rel=LOCAL):
        """A sync that must leave the settings as they are, without a backup and without a temporary file, with a warning."""
        before = self.stamp(project, rel)
        out, _ = self.sync(project)
        self.assertEqual(self.stamp(project, rel), before, out)
        self.assertIn('[warn]', out)
        self.assertNotIn('Updated:', out)
        self.assertEqual(self.leftovers(project / '.claude'), [])
        self.assertFalse(descend(project, BACKUP).exists())
        return out

    def test_a_directory_outside_git_is_written_and_gets_the_ignore_line(self):
        project = self.project(self.ORIGINAL)
        out, _ = self.sync(project)
        self.assertIn('Updated:', out, out)
        self.assertEqual(self.deny(project), block() + ['Read(./moje)'])
        self.assertEqual(self.ignore_lines(project).count(TMP_LINE), 1)
        self.assertEqual(self.leftovers(project / '.claude'), [])

    def test_a_repository_is_written_when_git_ignores_the_temporary_file(self):
        project = self.project(self.ORIGINAL, repo=True)
        self.sync(project)
        self.assertEqual(self.deny(project)[0], B)
        self.assertEqual(git(project, 'check-ignore', f'.claude/{TMP_PREFIX}-abc').stdout.strip(), f'.claude/{TMP_PREFIX}-abc')

    def test_a_repository_that_does_not_ignore_the_temporary_file_is_not_written(self):
        project = self.project(self.ORIGINAL, repo=True)
        self.put(project, f'{TMP_LINE}\n!{TMP_LINE}\n'.encode('utf-8'), IGNORE)   # the line is there, a later one takes it back
        out = self.refused(project)
        self.assertIn('ignor', out)

    def test_another_git_error_stops_the_write(self):
        project = self.project(self.ORIGINAL)
        (project / '.git').write_text('gitdir: nie-ma-takiego-katalogu\n', encoding='utf-8')
        self.refused(project)

    def test_a_git_that_cannot_run_stops_the_write(self):
        project = self.project(self.ORIGINAL)
        empty = child(self.work, 'empty-path')
        empty.mkdir()
        with mock.patch.dict(os.environ, {'PATH': str(empty)}):
            self.refused(project)

    def test_git_variables_of_the_caller_do_not_redirect_the_check(self):
        other = self.project(repo=True, name='other')
        project = self.project(self.ORIGINAL, repo=True)
        self.put(project, f'{TMP_LINE}\n!{TMP_LINE}\n'.encode('utf-8'), IGNORE)
        (other / '.gitignore').write_text('*\n', encoding='utf-8')
        with mock.patch.dict(os.environ, {'GIT_DIR': str(other / '.git'), 'GIT_WORK_TREE': str(other)}):
            self.refused(project)

    def test_a_failed_ignore_entry_stops_the_write(self):
        project = self.project(self.ORIGINAL)
        descend(project, IGNORE).mkdir()
        self.refused(project)

    @needs_os_symlinks
    def test_an_ignore_file_linked_outside_stops_the_write(self):
        project = self.project(self.ORIGINAL)
        outside = child(self.work, 'outside-ignore')
        outside.write_text('x\n', encoding='utf-8')
        os.symlink(outside, descend(project, IGNORE))
        before = self.stamp(project)
        out, ctx = self.sync(project)
        self.assertEqual(self.stamp(project), before)
        self.assertEqual(outside.read_text(encoding='utf-8'), 'x\n')
        self.assertTrue(ctx.failed)
        self.assertIn('[warn]', out)

    def test_a_failure_of_the_replace_keeps_the_original_and_removes_the_temporary_file(self):
        project = self.project(self.ORIGINAL)
        before = self.stamp(project)
        with mock.patch('os.replace', side_effect=OSError('no')):
            out, _ = self.sync(project)
        self.assertEqual(self.stamp(project), before)
        self.assertIn('[warn]', out)
        self.assertEqual(self.leftovers(project / '.claude'), [])

    def test_a_process_killed_before_the_replace_leaves_the_original_and_an_ignored_leftover(self):
        project = self.project(self.ORIGINAL, repo=True)
        before = self.stamp(project)
        script = ('import os, sys\nsys.path.insert(0, sys.argv[1])\nfrom skillsync_workflow import hooksync\nos.replace = lambda *a, **k: os._exit(9)\n'
                  'hooksync.sync_secret_rules(sys.argv[2], {})\n')
        done = subprocess.run([sys.executable, '-c', script, str(REPO), str(project)], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 9, done.stdout + done.stderr)
        self.assertEqual(self.stamp(project), before)
        left = self.leftovers(project / '.claude')
        self.assertEqual(len(left), 1, left)
        self.assertEqual(json.loads((project / '.claude' / left[0]).read_text(encoding='utf-8'))['env'], {'A': '1'}, 'a full copy of the settings')
        self.assertNotIn(left[0], git(project, 'status', '--porcelain', '--untracked-files=all').stdout)

    def test_a_leftover_older_than_a_minute_is_removed_by_the_next_link_and_a_fresh_one_stays(self):
        project = self.project(self.ORIGINAL)
        old = self.put(project, b'{}', f'.claude/{TMP_PREFIX}-old')
        fresh = self.put(project, b'{}', f'.claude/{TMP_PREFIX}-fresh')
        other = self.put(project, b'{}', '.claude/settings.local.json.skillsync-backup')
        past = time.time() - 120
        for path in (old, other, descend(project, LOCAL)):
            os.utime(path, (past, past))
        recent = time.time() - 20
        os.utime(fresh, (recent, recent))
        with contextlib.redirect_stdout(io.StringIO()), boundary.project(project):
            hooksync.clean_leftovers(project, dry_run=True)
            self.assertTrue(old.exists(), 'dry run removes nothing')
            hooksync.clean_leftovers(project)
        self.assertEqual((old.exists(), fresh.exists(), other.exists(), descend(project, LOCAL).exists()), (False, True, True, True))

    def test_a_directory_of_the_name_of_a_leftover_is_never_removed(self):
        project = self.project(self.ORIGINAL)
        inside = self.put(project, b'moje', f'.claude/{TMP_PREFIX}-katalog/plik')
        old = self.put(project, b'{}', f'.claude/{TMP_PREFIX}-old')
        for path in (inside, inside.parent, old):
            os.utime(path, (1, 1))
        with contextlib.redirect_stdout(io.StringIO()) as out, boundary.project(project):
            hooksync.clean_leftovers(project)
        self.assertTrue(inside.is_file(), out.getvalue())
        self.assertFalse(old.exists(), 'the control: a file of the same age goes')

    @needs_os_symlinks
    def test_a_leftover_link_goes_as_an_entry_and_its_target_stays(self):
        project = self.project(self.ORIGINAL)
        target = self.put(project, b'moje', 'moje.txt')
        link = project / '.claude' / f'{TMP_PREFIX}-link'
        os.symlink(target, link)
        later = time.time() + 120
        with contextlib.redirect_stdout(io.StringIO()), boundary.project(project), mock.patch('time.time', return_value=later):
            hooksync.clean_leftovers(project)
        self.assertEqual((os.path.lexists(link), target.read_bytes()), (False, b'moje'))

    def windows_replace(self, refusals):
        """`os.replace` that refuses the first `refusals` calls (None: all) like Windows does for a file in use; returns `(calls, patches)`."""
        from skillsync_workflow import locks
        calls, real = [], os.replace

        def replace(source, destination):
            calls.append(destination)
            if refusals is None or len(calls) <= refusals:
                raise PermissionError(13, 'in use')
            return real(source, destination)
        return calls, (mock.patch.object(locks, '_WINDOWS', True), mock.patch('os.replace', side_effect=replace))

    def test_on_windows_a_refused_replace_is_tried_again(self):
        project = self.project(self.ORIGINAL)
        calls, (windows, replace) = self.windows_replace(2)
        with windows, replace:
            out, _ = self.sync(project)
        self.assertEqual((len(calls), self.deny(project)[0]), (3, B), out)
        self.assertEqual(self.leftovers(project / '.claude'), [])

    def test_on_windows_a_lasting_refusal_ends_with_a_warning_and_the_original(self):
        project = self.project(self.ORIGINAL)
        before = self.stamp(project)
        calls, (windows, replace) = self.windows_replace(None)
        started = time.monotonic()
        with windows, replace:
            out, _ = self.sync(project)
        self.assertLess(time.monotonic() - started, 30)
        self.assertGreater(len(calls), 1)
        self.assertEqual(self.stamp(project), before)
        self.assertIn('[warn]', out)
        self.assertEqual(self.leftovers(project / '.claude'), [])

    def test_elsewhere_the_replace_is_tried_once(self):
        from skillsync_workflow import locks
        project = self.project(self.ORIGINAL)
        calls, (_, replace) = self.windows_replace(None)
        with mock.patch.object(locks, '_WINDOWS', False), replace:
            self.sync(project)
        self.assertEqual(len(calls), 1)

    @needs_mode_enforcement
    def test_a_read_only_file_is_not_waited_for(self):
        from skillsync_workflow import locks
        project = self.project(self.ORIGINAL)
        os.chmod(descend(project, LOCAL), 0o400)
        self.addCleanup(os.chmod, descend(project, LOCAL), 0o600)
        calls, (windows, replace) = self.windows_replace(None)
        # only the clock of the retry is replaced: `time.sleep` itself is also called by `subprocess` while it waits for git
        with windows, replace, mock.patch.object(locks, 'time') as clock:
            out, _ = self.sync(project)
        self.assertEqual((calls, clock.sleep.call_count), ([], 0))
        self.assertIn('[warn]', out)

    def test_the_answer_of_git_outside_a_repository_is_read_without_regard_to_case(self):
        for message in ('fatal: Not a git repository (or any of the parent directories): .git', 'fatal: NOT A GIT REPOSITORY (OR ANY parent up to /)'):
            done = subprocess.CompletedProcess([], 128, '', message)
            with self.subTest(message=message), mock.patch.object(hooksync.subprocess, 'run', return_value=done):
                self.assertIsNone(hooksync._ignore_problem(self.work / 'x'))

    def test_a_tracked_leftover_is_kept(self):
        project = self.project(self.ORIGINAL, repo=True)
        old = self.put(project, b'{}', f'.claude/{TMP_PREFIX}-old')
        git(project, 'add', '-f', f'.claude/{TMP_PREFIX}-old')
        os.utime(old, (1, 1))
        with contextlib.redirect_stdout(io.StringIO()), boundary.project(project):
            hooksync.clean_leftovers(project)
        self.assertTrue(old.exists())

    def watch_replace(self):
        """Records `(source, destination, mode of the source)` of every `os.replace` and lets it happen."""
        seen, real = [], os.replace

        def spy(source, destination):
            seen.append((Path(source), Path(destination), stat.S_IMODE(os.stat(source).st_mode)))
            return real(source, destination)
        return seen, mock.patch('os.replace', side_effect=spy)

    def test_the_temporary_file_sits_next_to_the_target_with_a_fresh_name_each_time(self):
        project = self.project(self.ORIGINAL)
        seen, patch = self.watch_replace()
        with patch:
            self.sync(project)
            self.sync(project, manifest(guard_secrets='off'))
        self.assertEqual(len(seen), 2)
        for source, destination, _ in seen:
            self.assertEqual(source.parent, destination.parent)
            self.assertEqual(destination.name, 'settings.local.json')
            self.assertRegex(source.name, r'^settings\.local\.json\.skillsync-tmp-[0-9a-f]{8,}$')
        self.assertNotEqual(seen[0][0].name, seen[1][0].name)

    def test_the_temporary_file_is_created_exclusively(self):
        project = self.project(self.ORIGINAL)
        taken = self.put(project, b'cudzy', f'.claude/{TMP_PREFIX}-0000')
        before = self.stamp(project)
        with mock.patch('secrets.token_hex', return_value='0000'):
            out, _ = self.sync(project)
        self.assertEqual(self.stamp(project), before)
        self.assertEqual(taken.read_bytes(), b'cudzy', 'a file of another run is neither overwritten nor removed')
        self.assertIn('[warn]', out)

    @needs_posix
    def test_the_permissions_of_the_original_are_kept(self):
        for mode in (0o600, 0o640, 0o664):
            with self.subTest(mode=oct(mode)):
                project = self.project(self.ORIGINAL)
                os.chmod(descend(project, LOCAL), mode)
                seen, patch = self.watch_replace()
                with patch:
                    self.sync(project)
                self.assertEqual(seen[0][2], mode)
                self.assertEqual(stat.S_IMODE(descend(project, LOCAL).stat().st_mode), mode)

    @needs_mode_enforcement
    def test_a_read_only_file_is_not_replaced(self):
        project = self.project(self.ORIGINAL)
        os.chmod(descend(project, LOCAL), 0o400)
        self.addCleanup(os.chmod, descend(project, LOCAL), 0o600)
        before = self.stamp(project)
        out, _ = self.sync(project)
        self.assertEqual(self.stamp(project), before)
        self.assertIn('[warn]', out)
        self.assertEqual(self.leftovers(project / '.claude'), [])

    @needs_os_symlinks
    def test_a_linked_settings_file_replaces_the_target_and_keeps_the_link(self):
        project = self.project()
        target = self.put(project, self.ORIGINAL, 'config/claude.json')
        (project / '.claude').mkdir()
        os.symlink(os.path.join('..', 'config', 'claude.json'), descend(project, LOCAL))
        seen, patch = self.watch_replace()
        with patch:
            out, ctx = self.sync(project)
        self.assertTrue(descend(project, LOCAL).is_symlink(), out)
        self.assertEqual(json.loads(target.read_text(encoding='utf-8'))['permissions']['deny'][0], B)
        self.assertEqual(seen[0][0].parent, Path(os.path.realpath(target)).parent, 'the temporary file is next to the target')
        self.assertFalse(ctx.failed)

    @needs_os_symlinks
    def test_a_linked_target_that_git_does_not_ignore_is_not_written(self):
        project = self.project(repo=True)
        target = self.put(project, self.ORIGINAL, 'config/claude.json')
        (project / '.claude').mkdir()
        os.symlink(os.path.join('..', 'config', 'claude.json'), descend(project, LOCAL))
        before = target.read_bytes()
        out, _ = self.sync(project)
        self.assertEqual(target.read_bytes(), before)
        self.assertIn('[warn]', out)
        self.assertEqual(self.leftovers(project / 'config'), [])

    @needs_os_symlinks
    def test_a_linked_target_that_is_tracked_is_not_written(self):
        project = self.project(repo=True)
        target = self.put(project, self.ORIGINAL, 'config/claude.json')
        (project / '.gitignore').write_text(f'{TMP_LINE}\n', encoding='utf-8')
        git(project, 'add', 'config/claude.json')
        (project / '.claude').mkdir()
        os.symlink(os.path.join('..', 'config', 'claude.json'), descend(project, LOCAL))
        before = target.read_bytes()
        out, _ = self.sync(project)
        self.assertEqual(target.read_bytes(), before)
        self.assertIn('tracked by git', out)

    @needs_os_symlinks
    def test_the_replacement_itself_checks_the_link_before_following_it(self):
        """`boundary.replace_file` on its own: a target outside the project is not covered by the boundary by its path, so the link is checked first."""
        project = self.project()
        target = child(self.work, 'outside.json')
        target.write_bytes(b'{}')
        (project / '.claude').mkdir()
        link = project / '.claude' / 'settings.local.json'   # `descend` refuses a path that leads out, which is what this one will do
        os.symlink(target, link)
        with contextlib.redirect_stdout(io.StringIO()), boundary.project(project) as ctx:
            boundary.replace_file(link, target.parent / f'{TMP_PREFIX}-x', b'{"zle": 1}')
        self.assertTrue(ctx.failed)
        self.assertEqual(target.read_bytes(), b'{}')
        self.assertEqual(self.leftovers(target.parent), [])

    @needs_os_symlinks
    def test_a_link_out_of_the_project_or_into_git_is_refused(self):
        for label, place in (('outside', None), ('into .git', '.git/claude.json')):
            with self.subTest(label):
                project = self.project(repo=True)
                target = child(self.work, f'outside-{self.count}.json') if place is None else descend(project, place)
                target.write_bytes(cases.json_bytes(self.ORIGINAL))
                (project / '.claude').mkdir()
                os.symlink(target, descend(project, LOCAL))
                before = target.read_bytes()
                out, ctx = self.sync(project)
                self.assertEqual(target.read_bytes(), before)
                self.assertTrue(ctx.failed, out)
                self.assertEqual(self.leftovers(target.parent), [])


# --------------------------------------------------------------------------------------------------------------
# `link` end to end (K1, K2)
# --------------------------------------------------------------------------------------------------------------
class LinkBase(Base):
    def setUp(self):
        super().setUp()
        cases.write_machine_config(self.env['SKILLSYNC_CONFIG'])

    def linked(self, config=None, local=None, repo=True):
        project = self.project(local, repo=repo)
        self.manifest(project, config if config is not None else manifest())
        return project

    def manifest(self, project, config):
        self.put(project, yaml.safe_dump(config, sort_keys=False).encode('utf-8'), '.github/.skillsync.yaml')

    def link(self, project, *args):
        return cases.run_link(project, *args)

    def command(self, project):
        found = guardhook.installed(descend(project, LOCAL))
        self.assertIsInstance(found, str)
        return found


class LinkEndToEnd(LinkBase):
    USER = {'env': {'A': '1'}, 'permissions': {'allow': ['Bash(ls:*)'], 'deny': ['Read(**/.env)', 'Read(./moje)']}}

    def test_link_writes_the_block_the_arguments_the_data_and_the_ignore_lines(self):
        project = self.linked(manifest(secret_files=['users.json'], secret_allow=['local.env']), self.USER)
        self.link(project)
        data = self.data(project)
        self.assertEqual(data['permissions']['deny'], block(['users.json'], ['local.env']) + self.USER['permissions']['deny'])
        self.assertEqual(data['permissions']['allow'], ['Bash(ls:*)'])
        self.assertEqual(data['env'], {'A': '1'})
        self.assertEqual(guardhook.command_secrets(self.command(project)), {'files': ['users.json'], 'allow': ['local.env']})
        self.assertEqual(descend(project, DATA_HOOK).read_bytes(), DATA.read_bytes())
        lines = self.ignore_lines(project)
        for line in (TMP_LINE, 'hooks/secret-files.json'):
            self.assertEqual(lines.count(line), 1, lines)
        self.assertEqual(self.leftovers(project / '.claude'), [])
        status = git(project, 'status', '--porcelain', '--untracked-files=all').stdout
        self.assertIn('.github', status, 'the listing is not empty')
        self.assertNotIn('secret-files.json', status)

    def test_the_deny_rules_of_the_user_survive_link(self):
        """K1: every rule of the user stays, in its order, behind our block, through two links."""
        own = ['Read(./moje)', 'Read(**/.env)', 'Edit(**/.env)', 'Read(!**/moj.env)', 'Bash(curl:*)', 'Read(./moje)']
        project = self.linked(local={'permissions': {'deny': own}})
        for _ in range(2):
            self.link(project)
            self.assertEqual(self.deny(project), block() + own)

    def test_link_warns_about_an_exception_that_covers_a_built_in_pattern(self):
        project = self.linked(manifest(secret_allow=['.env*']))
        result = self.link(project)
        self.assertEqual(len([line for line in result.stdout.splitlines() if line.startswith('[warn]') and 'built-in' in line]), 1, result.stdout)
        self.assertEqual(self.deny(project), block(allow=['.env*']))

    def test_the_second_link_does_not_write_the_settings(self):
        project = self.linked(local=self.USER)
        self.link(project)
        os.utime(descend(project, LOCAL), ns=(10**18, 10**18))
        before = self.stamp(project)
        result = self.link(project)
        self.assertEqual(self.stamp(project), before)
        self.assertEqual([line for line in result.stdout.splitlines() if line.startswith('Updated:') and 'settings.local.json' in line], [])

    def test_off_and_claude_false_remove_only_ours(self):
        for label, change in (('off', {'guard_secrets': 'off'}), ('false', {'guard_secrets': False}), ('claude false', {'claude': False})):
            with self.subTest(label):
                project = self.linked(local=self.USER)
                self.link(project)
                self.manifest(project, manifest(**change))
                self.link(project)
                data = self.data(project)
                self.assertEqual(data['permissions'], self.USER['permissions'])
                self.assertNotIn('--secret', descend(project, LOCAL).read_text(encoding='utf-8'))
                self.assertFalse(descend(project, DATA_HOOK).exists())
                os.utime(descend(project, LOCAL), ns=(10**18, 10**18))
                before = self.stamp(project)
                self.link(project)
                self.assertEqual(self.stamp(project), before)

    def writes(self, project):
        return [line for line in self.link(project).stdout.splitlines() if line.startswith('Updated:') and line.endswith('settings.local.json')]

    def test_the_block_and_the_arguments_change_in_one_write(self):
        """K2: switching off (and on again) is one write of the settings file in a project with only the guard of commands."""
        project = self.linked(local=self.USER)
        self.assertEqual(len(self.writes(project)), 1)
        self.manifest(project, manifest(guard_secrets='off'))
        self.assertEqual(len(self.writes(project)), 1)
        data = self.data(project)
        self.assertEqual(data['permissions'], self.USER['permissions'])
        self.manifest(project, manifest())
        self.assertEqual(len(self.writes(project)), 1)
        self.assertEqual(self.deny(project)[0], B)

    def test_a_fresh_plain_project_has_no_backup_of_a_file_that_did_not_exist(self):
        project = self.linked()
        self.link(project)
        self.assertEqual(self.deny(project), block())
        self.assertFalse(descend(project, BACKUP).exists())

    def test_foreign_entries_between_the_markers_are_reported_by_link_once(self):
        project = self.linked(local={'permissions': {'deny': [B, 'Read(./w-srodku)', E]}})
        first = self.link(project).stdout
        self.assertEqual(first.count('moved behind the block'), 1, first)
        self.assertEqual(self.deny(project), block() + ['Read(./w-srodku)'])
        self.assertNotIn('moved behind', self.link(project).stdout)

    def test_off_from_the_start_adds_nothing_of_the_blocking(self):
        project = self.linked(manifest(guard_secrets='off'))
        self.link(project)
        self.assertNotIn('permissions', self.data(project))
        self.assertNotIn('--secret', self.command(project))
        self.assertFalse(descend(project, DATA_HOOK).exists())
        self.assertNotIn('hooks/secret-files.json', self.ignore_lines(project))

    def test_off_does_not_even_copy_the_list_of_patterns(self):
        project = self.linked(manifest(guard_secrets='off'))
        result = self.link(project, '--dry-run')
        self.assertIn('attribution-patterns.json', result.stdout, 'the dry run names the data files it would write')
        self.assertNotIn('secret-files.json', result.stdout)

    def test_the_list_stays_while_the_installed_entry_still_asks_for_it(self):
        """A settings file that cannot be written keeps `--secrets deny` in its entry, so the data of the hook is not taken away from under it."""
        project = self.linked()
        self.link(project)
        git(project, 'add', '-f', LOCAL)
        self.manifest(project, manifest(guard_secrets='off'))
        self.link(project)
        self.assertIn('--secrets deny', self.command(project))
        self.assertTrue(descend(project, DATA_HOOK).is_file())

    def test_an_unusable_value_warns_and_keeps_the_blocking(self):
        project = self.linked(manifest(guard_secrets='nie', secret_files=['a/b', 'ok.key'], secret_allow='*'))
        result = self.link(project)
        warned = [line for line in result.stdout.splitlines() if line.startswith('[warn]')]
        for key in ('guard_secrets', 'secret_files', 'secret_allow'):
            self.assertEqual(len([line for line in warned if f'hooks.{key}' in line]), 1, result.stdout)
        self.assertEqual(self.deny(project), block(['ok.key']))
        self.assertEqual(guardhook.command_secrets(self.command(project)), {'files': ['ok.key'], 'allow': []})

    def test_a_library_without_the_hook_script_still_gets_the_block(self):
        library = child(self.work, 'library')
        (library / 'hooks').mkdir(parents=True)
        (library / 'layer.yaml').write_text((REPO / 'library' / 'layer.yaml').read_text(encoding='utf-8'), encoding='utf-8')
        from layers_helpers import transitional_config
        Path(self.env['SKILLSYNC_CONFIG']).write_text(yaml.safe_dump(transitional_config(library, legacy_key=False, tags={}), sort_keys=False),
                                                      encoding='utf-8')
        project = self.linked(local=self.USER)
        result = self.link(project)
        self.assertIn('Missing hook script', result.stdout)
        self.assertEqual(self.deny(project)[:len(block())], block())

    def test_dry_run_of_a_fresh_project_writes_nothing(self):
        project = self.linked()
        result = self.link(project, '--dry-run')
        self.assertFalse((project / '.claude').exists(), result.stdout)

    def test_tracked_settings_get_a_warning_and_keep_their_bytes(self):
        project = self.linked(local=self.USER)
        git(project, 'add', '-f', LOCAL)
        before = self.stamp(project)
        result = self.link(project)
        self.assertEqual(self.stamp(project), before)
        self.assertIn('tracked by git', result.stdout)
        self.assertNotIn(TMP_LINE, self.ignore_lines(project))

    def test_an_old_leftover_goes_with_the_next_link_also_with_claude_false(self):
        for config in (manifest(), manifest(claude=False)):
            with self.subTest(claude=config.get('claude', True)):
                project = self.linked(config)
                old = self.put(project, b'{}', f'.claude/{TMP_PREFIX}-old')
                os.utime(old, (1, 1))
                self.link(project)
                self.assertFalse(old.exists())

    @needs_posix
    def test_the_generated_command_runs_the_hook_on_a_payload(self):
        """The arguments the generator writes do not break the guard of commands: it reads the payload, passes a harmless command and still refuses a
        permanent removal (the blocking of the reads itself is step A-2)."""
        project = self.linked(manifest(guard_delete='deny', secret_files=['users.json'], secret_allow=['local.env']))
        self.link(project)
        for command, code in (('echo ok', 0), ('r' + 'm -rf /etc/skillsync-test-target', 2)):
            with self.subTest(command=command):
                payload = json.dumps({'tool_name': 'Bash', 'tool_input': {'command': command}, 'cwd': str(project)})
                env = {key: value for key, value in os.environ.items() if key != 'CLAUDE_PROJECT_DIR'}   # the project of a calling session
                done = subprocess.run(['/bin/sh', '-c', self.command(project)], input=payload, capture_output=True, text=True, timeout=60,
                                      cwd=str(project), env=env)
                self.assertEqual(done.returncode, code, done.stdout + done.stderr)


# --------------------------------------------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------------------------------------------
class Doctor(LinkBase):
    def findings(self, project, config=None, home=None):
        return guardhook.secret_findings(project, config if config is not None else manifest(), home=home or Path(self.env['HOME']))

    def problems(self, project, config=None):
        return [(level, path, reason) for level, path, reason in self.findings(project, config) if level != 'info']

    def state_line(self, project, config):
        lines = [reason for level, _, reason in guardhook.doctor_findings(project, config, []) if level == 'info' and 'Guard hook active' in reason]
        self.assertEqual(len(lines), 1)
        return lines[0]

    def installed(self, config=None, local=None):
        project = self.linked(config, local)
        self.link(project)
        return project

    def assert_reported(self, project, text, config=None, level='warning'):
        found = self.problems(project, config)
        self.assertTrue([item for item in found if item[0] == level and text in item[2]], f'{text!r} not reported: {found}')

    def test_a_linked_project_has_only_the_state(self):
        config = manifest(secret_files=['users.json'], secret_allow=['local.env'])
        project = self.installed(config)
        self.assertEqual(self.problems(project, config), [])
        self.assertIn('blocking on, 1 extra pattern(s), 1 exception(s)', self.state_line(project, config))

    def test_a_settings_file_with_only_our_block_is_no_trace_of_a_linked_project(self):
        """A layer without the hook script: `link` writes only the block, and a missing hook stays a hint (not a FAIL), as without the block."""
        project = self.project()
        self.put(project, {'permissions': {'deny': block()}})
        self.assertTrue(guardhook.never_linked(project))
        for label, data in (('a rule of the user behind', {'permissions': {'deny': block() + ['Read(./moje)']}}),
                            ('a rule before the block', {'permissions': {'deny': ['Read(./moje)'] + block()}}),
                            ('another permission', {'permissions': {'deny': block(), 'allow': []}}),
                            ('another key', {'permissions': {'deny': block()}, 'env': {}}),
                            ('no block', {'permissions': {'deny': []}}),
                            ('empty', {})):
            with self.subTest(label):
                self.put(project, data)
                self.assertFalse(guardhook.never_linked(project))
        self.put(project, {'permissions': {'deny': block()}})
        (project / '.claude' / 'hooks').mkdir()
        self.assertFalse(guardhook.never_linked(project))

    def test_off_is_reported_as_the_state(self):
        project = self.installed(manifest(guard_secrets='off'))
        self.assertEqual(self.problems(project, manifest(guard_secrets='off')), [])
        self.assertIn('files with secrets: blocking off', self.state_line(project, manifest(guard_secrets='off')))

    def test_missing_block(self):
        project = self.installed()
        data = self.data(project)
        del data['permissions']
        self.put(project, data)
        self.assert_reported(project, 'block of the secret rules is missing')

    def test_a_tracked_file_without_the_block(self):
        project = self.linked(local={'env': {}})
        git(project, 'add', '-f', LOCAL)
        self.link(project)
        self.assert_reported(project, 'block of the secret rules is missing')

    def test_drift_of_the_block(self):
        project = self.installed()
        for label, change in (('rule removed', lambda deny: deny.pop(2)), ('rule added', lambda deny: deny.insert(1, 'Read(./reczna)'))):
            with self.subTest(label):
                self.link(project)
                data = self.data(project)
                change(data['permissions']['deny'])
                self.put(project, data)
                self.assert_reported(project, 'differs from what `skillsync link` writes')

    def test_block_that_stays_after_off_and_claude_false(self):
        for config in (manifest(guard_secrets='off'), manifest(claude=False)):
            with self.subTest(config=config):
                project = self.installed()
                self.assert_reported(project, 'blocking is off', config)

    def test_stray_markers_also_with_claude_false(self):
        for config in (manifest(), manifest(claude=False)):
            with self.subTest(config=config):
                project = self.project({'permissions': {'deny': [E, B]}})
                if config.get('claude') is not False:
                    self.manifest(project, config)
                    self.link(project)
                self.assert_reported(project, 'stray marker', config)

    def test_a_rule_before_the_block(self):
        project = self.installed()
        data = self.data(project)
        data['permissions']['deny'].insert(0, 'Read(./przed)')
        self.put(project, data)
        self.assert_reported(project, 'before the block')
        self.assertNotIn('przed)', ' '.join(reason for _, _, reason in self.findings(project)), 'rules are not echoed')

    def test_negations_behind_the_block_and_in_other_settings(self):
        project = self.installed()
        data = self.data(project)
        data['permissions']['deny'].append('Read(!**/x.env)')
        self.put(project, data)
        self.assert_reported(project, 'behind the block')
        project = self.installed()
        self.put(project, {'permissions': {'deny': ['Read(!**/x.env)']}}, '.claude/settings.json')
        found = self.problems(project)
        self.assertEqual([(level, path) for level, path, reason in found if '`!`' in reason], [('warning', '.claude/settings.json')], found)
        project = self.installed()
        self.put(Path(self.env['HOME']), {'permissions': {'deny': ['Read(!**/x.env)']}}, '.claude/settings.json')
        found = self.problems(project)
        self.assertEqual([(level, path) for level, path, reason in found if '`!`' in reason], [('warning', '~/.claude/settings.json')], found)

    def test_user_settings_of_the_configuration_directory(self):
        project = self.installed()
        directory = child(self.work, 'config-dir')
        self.put(directory, {'permissions': {'deny': ['Read(!**/x.env)']}}, 'settings.json')
        with mock.patch.dict(os.environ, {'CLAUDE_CONFIG_DIR': str(directory)}):
            self.assertTrue([item for item in self.problems(project) if '`!`' in item[2]])

    def test_drift_of_the_hook_arguments(self):
        project = self.installed()
        config = manifest(secret_allow=['local.env'])
        self.assert_reported(project, 'arguments --secrets', config)
        project = self.installed(manifest(guard_secrets='off'))
        self.assert_reported(project, 'arguments --secrets', manifest())
        project = self.installed()
        self.assert_reported(project, 'arguments --secrets', manifest(guard_secrets='off'))

    def test_drift_of_the_hook_arguments_with_claude_false(self):
        project = self.installed()
        self.assert_reported(project, 'arguments --secrets', manifest(claude=False))
        self.manifest(project, manifest(claude=False))
        self.link(project)
        self.assertEqual(self.problems(project, manifest(claude=False)), [])

    def test_a_missing_or_broken_list_of_the_package_is_an_error(self):
        project = self.installed()
        broken = project / 'zla.json'
        broken.write_text('{nie json', encoding='utf-8')
        for path in (project / 'brak.json', broken):
            for config in (manifest(), manifest(claude=False), manifest(guard_secrets='off')):
                with self.subTest(path=path.name, config=config), mock.patch.object(guardhook, 'SECRETS_DATA', path):
                    self.assert_reported(project, 'in the package is missing or invalid', config, level='error')
        with mock.patch.object(guardhook, 'SECRETS_DATA', project / 'brak.json'):
            self.assertTrue([item for item in self.findings(self.linked()) if item[0] == 'error'], 'also before the first link')

    def test_an_exception_that_covers_a_built_in_pattern_is_reported(self):
        config = manifest(secret_allow=['*.*'])
        project = self.installed(config)
        self.assert_reported(project, 'built-in', config)

    def test_the_data_file_missing_broken_or_different(self):
        project = self.installed()
        path = descend(project, DATA_HOOK)
        path.unlink()
        self.assert_reported(project, 'missing', level='error')
        path.write_text('{nie json', encoding='utf-8')
        self.assert_reported(project, 'unreadable or invalid', level='error')
        weaker = json.loads(DATA.read_text(encoding='utf-8'))
        weaker['project'].remove('.env')
        path.write_text(json.dumps(weaker), encoding='utf-8')
        self.assert_reported(project, 'weaker', level='error')
        stronger = json.loads(DATA.read_text(encoding='utf-8'))
        stronger['project'].append('extra.key')
        path.write_text(json.dumps(stronger), encoding='utf-8')
        self.assert_reported(project, 'differs from the generator data')

    def test_a_project_in_a_subdirectory_of_the_repository(self):
        top = self.project(repo=True)
        project = child(top, 'sub')
        project.mkdir()
        self.manifest(project, manifest())
        self.link(project)
        self.assert_reported(project, 'subdirectory')

    def test_a_never_linked_project_is_quiet_about_the_files(self):
        project = self.linked()
        self.assertEqual(self.problems(project), [])

    def test_the_findings_reach_doctor(self):
        project = self.installed()
        data = self.data(project)
        del data['permissions']
        self.put(project, data)
        done = subprocess.run([sys.executable, str(cases.CLI), 'doctor', str(project), '--json'], capture_output=True, text=True, timeout=120)
        reasons = [item['reason'] for item in json.loads(done.stdout)['findings']]
        self.assertTrue([reason for reason in reasons if 'block of the secret rules is missing' in reason], reasons)
        self.manifest(project, manifest(claude=False))
        self.put(project, {'permissions': {'deny': block()}})
        done = subprocess.run([sys.executable, str(cases.CLI), 'doctor', str(project), '--json'], capture_output=True, text=True, timeout=120)
        reasons = [item['reason'] for item in json.loads(done.stdout)['findings']]
        self.assertTrue([reason for reason in reasons if 'blocking is off' in reason], reasons)


# --------------------------------------------------------------------------------------------------------------
# the wheel carries the list of patterns
# --------------------------------------------------------------------------------------------------------------
class Wheel(unittest.TestCase):
    def check(self, names):
        import tempfile
        import zipfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'skillsync-0.0.0-py3-none-any.whl'
            with zipfile.ZipFile(path, 'w') as archive:
                for name in names:
                    archive.writestr(name, 'x = 1\n')
            return subprocess.run([sys.executable, str(REPO / 'scripts' / 'check_wheel.py'), str(path)], capture_output=True, text=True, timeout=60)

    NAMES = ['skillsync_workflow/__init__.py', 'skillsync_workflow/cli.py', 'skillsync_workflow/__main__.py', 'skillsync_workflow/selfcmd.py',
             'skillsync_workflow/guardhook.py', 'skillsync_workflow/data/skills.yaml',
             'skillsync_workflow/security/__init__.py', 'skillsync_workflow/security/attribution.py',
             'skillsync_workflow/security/leakguard.py', 'skillsync_workflow/security/winacl.py',
             'skillsync_workflow/data/attribution-patterns.json', 'skillsync_workflow/data/leakguard-patterns.yaml',
             'skillsync_workflow/data/leakguard-suffixes-pl.txt']

    def test_the_data_file_of_the_patterns_is_required_with_the_generator(self):
        done = self.check(self.NAMES)
        self.assertEqual((done.returncode, done.stdout.split()), (1, ['missing:', 'skillsync_workflow/data/secret-files.json']), done.stderr)
        done = self.check(self.NAMES + ['skillsync_workflow/data/secret-files.json'])
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)


if __name__ == '__main__':
    unittest.main()
