"""Hooki Claude Code w ignorowanym `settings.local.json`: scalanie wpisu, specyfikacje nowych hookow, instalacja i `doctor`.

 * `merge_entry`: wspolne scalanie wpisu (cala grupa {matcher, hooks} buduje wolajacy); cudze hooki, uprawnienia i inne klucze zostaja,
   blad pliku to [warn] (nigdy wyjatek), plik sledzony przez git nie jest zapisywany;
 * every write of the settings file goes through `write_settings`: atomic, and only when git ignores the temporary file (a full copy of the settings);
   `clean_leftovers` removes the temporary files an interrupted run left;
 * `sync_secret_rules`: the block of `permissions.deny` rules for files with secrets (CORE-2101-A9), between its two marker rules;
 * `merge_setting`: ten sam kontrakt dla jednego klucza najwyzszego poziomu (pasek statusu `statusLine`); cudzej wartosci klucza nie nadpisuje;
 * the closure and progress hooks of `check-closure.py`: the progress switches (`progress_wanted`, `progress_strict`), the entries `link` writes (`build_closure_hook_entry`, `build_progress_hook_entries`) and their recognisers;
 * `sync_statusline`, `statusline_findings`: opcjonalny pasek statusu (`claude.statusline: true`), jego kopia skryptu, sprawdzenie cudzego paska
   i `disableAllHooks` w trzech plikach ustawien;
 * `SPECS`, `resolve`, `build_entry`, `spec_same`: nowe hooki (kontekst sesji, straznik plikow generowanych, raport podagentow) i granica
   commitow podagentow (`subagent_commit` to argument straznika polecen); porownanie wpisu pomija argv CLI, chyba ze wskazuje nieistniejaca sciezke;
 * `sync_hooks`, `remove_ours`: instalacja i usuniecie (`claude: false`) wpisow i skryptow; pliki sledzone przez git zostaja;
 * `doctor_findings`: stan hookow wzgledem tego, co zapisalby `link` (info/warning, nigdy `error`, bez ech wartosci z manifestu), w tym wpisy `--progress` skryptu check-closure."""
import datetime
import json
import os
import re
import shlex
import secrets
import shutil
import stat
import subprocess
import sys
import time
from collections import namedtuple
from pathlib import Path

from . import boundary, claude_manifest, fsutil, guardhook, projectcfg


def load_settings(settings_path: Path):
    """Zwraca (existing, ok); przy bledzie drukuje [warn] jak scalacze i zwraca (None, False)."""
    existing = {}
    try:
        if settings_path.exists():
            existing = json.loads(settings_path.read_text(encoding="utf-8"))
    except ValueError:
        print(f"[warn] Invalid JSON in {settings_path}, skipping merge")
        return None, False
    except OSError as error:
        print(f"[warn] Could not read {settings_path}: {error}")
        return None, False
    if not isinstance(existing, dict) or not isinstance(existing.get("hooks", {}), dict):
        print(f"[warn] Invalid hook settings structure: {settings_path}")
        return None, False
    return existing, True


def peek_settings(settings_path: Path):
    """Cichy odczyt: slownik ustawien albo None (brak pliku, blad, zla struktura)."""
    try:
        existing = json.loads(settings_path.read_text(encoding="utf-8")) if settings_path.exists() else {}
    except (ValueError, OSError):
        return None
    if not isinstance(existing, dict) or not isinstance(existing.get("hooks", {}), dict):
        return None
    return existing


def groups_valid(groups) -> bool:
    return isinstance(groups, list) and all(isinstance(group, dict) and isinstance(group.get("hooks", []), list) for group in groups)


def _check_targets(settings_path, backup) -> None:
    """D1 K1: the settings file and the backup that the write would make, checked before the write (also with --dry-run)."""
    boundary.check(settings_path)
    if settings_path.exists():
        backup_path = settings_path.with_name(settings_path.name + ".skillsync-backup")
        if backup != "earliest" or not backup_path.exists():
            boundary.check(backup_path)


TMP_PREFIX = "settings.local.json.skillsync-tmp"
TMP_IGNORE = TMP_PREFIX + "*"
LEFTOVER_AGE = 60   # seconds: a younger temporary file may belong to a `link` that is running now
_GIT_REDIRECTS = ("GIT_DIR", "GIT_WORK_TREE", "GIT_COMMON_DIR", "GIT_INDEX_FILE")


def _ignore_problem(temporary):
    """None when `temporary` (a path that does not exist yet) may be created: git ignores it, or its directory is in no git work tree. Else the reason;
    every other failure of git is a reason (the file would be a full copy of the settings, also of `env`)."""
    directory = os.path.realpath(temporary.parent)   # git refuses a path beyond a link
    env = {key: value for key, value in os.environ.items() if key not in _GIT_REDIRECTS}
    env.update(LC_ALL="C", LANGUAGE="", GIT_OPTIONAL_LOCKS="0")

    def git(*args):
        return subprocess.run(["git", "-C", directory, *args], capture_output=True, text=True, errors="replace", timeout=10, stdin=subprocess.DEVNULL, env=env)

    try:
        inside = git("rev-parse", "--is-inside-work-tree")
        if inside.returncode != 0:
            if "not a git repository (or any" in inside.stderr.lower():
                return None
            return f"git failed (exit {inside.returncode}): {inside.stderr.strip()[:200]}"
        if inside.stdout.strip() != "true":
            return None
        ignored = git("check-ignore", "-q", "--", temporary.name)
    except (OSError, subprocess.SubprocessError) as error:
        return f"git could not run ({type(error).__name__})"
    if ignored.returncode == 0:
        return None
    if ignored.returncode == 1:
        return f"git does not ignore the temporary file {temporary.name}"
    return f"git check-ignore failed (exit {ignored.returncode}): {ignored.stderr.strip()[:200]}"


def write_settings(settings_path, data, backup) -> bool:
    """The one writer of `settings.local.json`: True when written; False after a [warn] with nothing written (a boundary refusal of the file or of its
    link raises). Order: the checks, the line of the temporary file in the `.gitignore` next to the settings, the question to git, the backup, the
    atomic replacement. A link is written through only to a target that passes the boundary, is not tracked and has an ignored temporary file."""
    _check_targets(settings_path, backup)
    target = boundary.link_target(settings_path)
    if target != settings_path and projectcfg.is_tracked(target):
        print(f"[warn] {target} is tracked by git, skipping write")
        return False
    try:
        previous = projectcfg.read_user_text(settings_path) if settings_path.exists() else None
        content = projectcfg.json_file_text(data, previous or "").encode("utf-8")
        try:
            projectcfg.add_gitignore_entries(settings_path.parent / ".gitignore", [TMP_IGNORE])
        except boundary.BoundaryError:
            print(f"[warn] {settings_path}: nothing written, the line {TMP_IGNORE} could not be added to {settings_path.parent / '.gitignore'}")
            return False
        boundary.make_dirs(target.parent)
        temporary = target.parent / f"{TMP_PREFIX}-{secrets.token_hex(8)}"
        problem = _ignore_problem(temporary)
        if problem:
            print(f"[warn] {settings_path}: nothing written: {problem}")
            return False
        if previous is not None:
            backup_path = settings_path.with_name(settings_path.name + ".skillsync-backup")
            if backup != "earliest" or not backup_path.exists():
                boundary.write_text(backup_path, previous)
        boundary.replace_file(settings_path, temporary, content)
    except (OSError, ValueError) as error:
        print(f"[warn] Could not write {settings_path}: {error}")
        return False
    print(f"Updated: {settings_path}")
    return True


def clean_leftovers(project_dir, dry_run=False) -> None:
    """Removes the temporary files (regular files and links, never a directory) of the settings write that are older than a minute (left by an interrupted run), next to the settings file and, when
    it is a link inside the project, next to its target. Tracked files stay."""
    settings_path = Path(project_dir) / SETTINGS
    directories = [settings_path.parent]
    if boundary.is_link(settings_path) and boundary.refusal(project_dir, settings_path) is None:
        directories.append(boundary.link_target(settings_path).parent)
    for directory in {os.path.realpath(item): item for item in directories}.values():   # each real directory once
        for path in sorted(directory.glob(TMP_PREFIX + "*")):
            try:
                info = path.lstat()
                if not (stat.S_ISREG(info.st_mode) or boundary.is_link(path)) or time.time() - info.st_mtime <= LEFTOVER_AGE:
                    continue   # never a directory: only a file of the writer or a link of that name
            except OSError:
                continue
            if projectcfg.is_tracked(path):
                print(f"[warn] {path} is tracked by git, skipping removal")
                continue
            boundary.check_entry(path)
            if dry_run:
                print(f"[dry-run] Would remove: {path}")
                continue
            try:
                boundary.remove(path)
            except OSError as error:
                print(f"[warn] Could not remove {path}: {error}")


def secrets_wanted(manifest) -> bool:
    return claude_manifest.enabled(manifest) and guardhook.secret_settings(manifest)[0] == "deny"


def apply_secret_rules(settings, manifest):
    """`(new settings, the foreign entries moved behind the block)`: the block of the secret rules in `permissions.deny` as the manifest wants it
    (spec "Blok i scalanie"). The same object comes back when nothing has to change, also for a wrong type of `permissions`/`deny` and for an unusable
    list of patterns. With the blocking on, our block is replaced or inserted at position 0 (entries between the markers that the generator cannot
    produce move behind it); off (and `claude: false`) every block of ours is removed and nothing else, with emptied containers."""
    permissions = settings.get("permissions", {})
    deny = permissions.get("deny", []) if isinstance(permissions, dict) else None
    if not isinstance(deny, list):
        return settings, []

    def foreign(rules, span):
        return [rule for rule in rules[span[0] + 1:span[1]] if not guardhook.is_generated_rule(rule)]

    moved = []
    if secrets_wanted(manifest):
        block = guardhook.secret_block(manifest)
        if block is None:
            return settings, []
        span = guardhook.find_secret_block(deny)
        rest = list(deny)
        if span is not None:
            moved = foreign(deny, span)
            rest = deny[:span[0]] + moved + deny[span[1] + 1:]
        new = block + rest
    else:
        new = list(deny)
        while (span := guardhook.find_secret_block(new)) is not None:
            new = new[:span[0]] + foreign(new, span) + new[span[1] + 1:]
    if new == deny:
        return settings, []
    updated = dict(settings)
    section = dict(permissions)
    if new:
        section["deny"] = new
    else:
        section.pop("deny", None)
    if section:
        updated["permissions"] = section
    else:
        updated.pop("permissions", None)
    return updated, moved


def _moved_text(settings_path, moved):
    text = f"[warn] {settings_path}: {len(moved)} entry(ies) between the markers of the secret rules are not ours; moved behind the block"
    negations = guardhook._negations(moved)
    if negations:
        which = "is a `!` rule" if negations == 1 else "are `!` rules"
        text += f"; {negations} of them {which}: such a rule behind the block lifts the protection of the block (remove it by hand if that is not meant)"
    return text


def sync_secret_rules(project_dir, manifest, dry_run=False) -> None:
    """Writes `apply_secret_rules` to the settings file: one write, none when nothing changes (the entry of the guard of commands usually carries the
    same change in its own write; this step covers every other case: no hook script, `claude: false`). Wrong types, a tracked file and stray markers
    (which never delimit anything) get a warning."""
    settings_path = Path(project_dir) / SETTINGS
    want = secrets_wanted(manifest)
    if not want and not settings_path.exists():
        return
    # Without a wish for a block an unreadable file or a wrong type matters only when it names a marker (something of ours may be inside).
    try:
        marked = b"skillsync-secrets/" in settings_path.read_bytes()
    except OSError:
        marked = False
    if not want and not marked and peek_settings(settings_path) is None:
        return
    existing, ok = load_settings(settings_path)
    if not ok:
        return
    permissions = existing.get("permissions", {})
    if not isinstance(permissions, dict) or not isinstance(permissions.get("deny", []), list):
        if want or marked:
            print(f"[warn] {settings_path}: `permissions`/`permissions.deny` has a wrong type, the rules for files with secrets are not touched")
        return
    if want and guardhook.secret_block(manifest) is None:
        print("[warn] Missing or invalid list of files with secrets in the package (data/secret-files.json): the rules are not touched")
        return
    updated, moved = apply_secret_rules(existing, manifest)
    deny = updated.get("permissions", {}).get("deny", [])
    span = guardhook.find_secret_block(deny) if want else None
    rest = deny if span is None else deny[span[1] + 1:]
    if guardhook.SECRET_BEGIN in rest or guardhook.SECRET_END in rest:
        print(f"[warn] {settings_path}: a stray marker of the secret rules outside our block; nothing it delimits is removed (remove the marker by hand)")
    if updated == existing:
        return
    if settings_path.exists() and projectcfg.is_tracked(settings_path):
        print(f"[warn] {settings_path} is tracked by git, skipping write")
        return
    if moved:
        print(_moved_text(settings_path, moved))
    _check_targets(settings_path, "earliest")
    if dry_run:
        print(f"[dry-run] Would update: {settings_path}")
        return
    write_settings(settings_path, updated, "earliest")


def merge_entry(settings_path, event, entry, ours, want, dry_run, backup="overwrite", extra=None, same=None, drop=None, secret_rules=None) -> bool:
    """Dopisuje (`want`) albo usuwa nasz wpis zdarzenia `event`; True, gdy po wywolaniu nie zostaje w pliku nasz wpis.

    `ours(hook)` rozpoznaje nasz hook (slownik); `backup`: `overwrite` nadpisuje kopie
    `settings.local.json.skillsync-backup`, `earliest` zachowuje najwczesniejsza. `extra` (slownik kluczy najwyzszego
    poziomu) jest stosowane tylko przy `want` w tym samym odczycie i zapisie; inna wartosc sama wymusza zapis.
    `same(groups)` (domyslnie: nasze hooki rowne `entry["hooks"]`) rozstrzyga, czy wpis jest aktualny (np. takze matcher);
    `drop` (slownik) usuwa przy `not want` klucze najwyzszego poziomu o dokladnie tych wartosciach (nasze `attribution`). `secret_rules` (manifest): blok
    regul sekretow (`apply_secret_rules`) trafia do tego samego zapisu co wpis, wiec argumenty haka i blok zmieniaja sie razem."""
    settings_path = Path(settings_path)
    if not want and not settings_path.exists():
        return True
    existing, ok = load_settings(settings_path)
    if not ok:
        return False
    updated = dict(existing)
    hooks_section = dict(updated.get("hooks") or {})
    groups = hooks_section.get(event, [])
    if not groups_valid(groups):
        print(f"[warn] Invalid {event} settings structure: {settings_path}")
        return False
    present = [hook for group in groups for hook in group.get("hooks", []) if ours(hook)]
    extra = extra or {}
    current = want and (same(groups) if same is not None else present == entry["hooks"])
    if current and all(key in existing and existing[key] == value for key, value in extra.items()):
        return False  # wpis (i dodatkowe klucze) aktualny; nie przestawiamy ani nie nadpisujemy pliku
    if want:
        for key, value in extra.items():
            updated[key] = json.loads(json.dumps(value))
    else:
        for key, value in (drop or {}).items():
            if key in updated and updated[key] == value:
                del updated[key]
    kept = []
    for group in groups:
        if "hooks" not in group:
            kept.append(group)
            continue
        remaining = [hook for hook in group["hooks"] if not ours(hook)]
        if remaining or not group["hooks"]:
            kept.append({**group, "hooks": remaining})
    if want:
        kept.append(entry)
    if kept:
        hooks_section[event] = kept
    else:
        hooks_section.pop(event, None)
    if hooks_section or "hooks" in existing:
        updated["hooks"] = hooks_section
    moved = []
    if secret_rules is not None:
        updated, moved = apply_secret_rules(updated, secret_rules)

    if updated == existing:
        return not want
    if settings_path.exists() and projectcfg.is_tracked(settings_path):
        print(f"[warn] {settings_path} is tracked by git, skipping write")
        return False
    if moved:
        print(_moved_text(settings_path, moved))
    _check_targets(settings_path, backup)
    if dry_run:
        print(f"[dry-run] Would update: {settings_path}")
        return not want
    return write_settings(settings_path, updated, backup) and not want


def merge_setting(settings_path, key, value, is_ours, want, dry_run, backup="earliest") -> bool:
    """Ustawia (`want`) albo usuwa klucz najwyzszego poziomu `key`; True, gdy po wywolaniu nie zostaje w pliku nasza wartosc (kontrakt `merge_entry`).

    `is_ours(wartosc)` rozpoznaje nasza wartosc klucza. Cudza wartosc nigdy nie jest nadpisana ani usuwana: przy `want` to [warn] z nazwa pliku i False.
    Sekcja `hooks` i inne klucze zostaja; plik sledzony przez git nie jest zapisywany; `backup`: jak w `merge_entry`."""
    settings_path = Path(settings_path)
    if not want and not settings_path.exists():
        return True
    existing, ok = load_settings(settings_path)
    if not ok:
        return False
    if key in existing:
        current = existing[key]
        if not is_ours(current):
            if want:
                print(f"[warn] {settings_path}: key {key} has a foreign value, not overwriting it")
                return False
            return True
        if want and current == value:
            return False
    elif not want:
        return True
    updated = dict(existing)
    if want:
        updated[key] = json.loads(json.dumps(value))
    else:
        del updated[key]
    if settings_path.exists() and projectcfg.is_tracked(settings_path):
        print(f"[warn] {settings_path} is tracked by git, skipping write")
        return False
    _check_targets(settings_path, backup)
    if dry_run:
        print(f"[dry-run] Would update: {settings_path}")
        return not want
    return write_settings(settings_path, updated, backup) and not want


# --------------------------------------------------------------------------------------------------------------------------
# The closure and progress hooks of check-closure.py (K17): the progress switches, the entries `link` writes and their recognisers.
# --------------------------------------------------------------------------------------------------------------------------
CLOSURE_HOOK = ".claude/hooks/check-closure.py"
PROGRESS_FLAG = "--progress"


def progress_wanted(manifest: dict, config: dict) -> bool:
    """Przypomnienie o `checkpoints.md` (PostToolUse `git commit` i UserPromptSubmit): projekty z `feature`, wylaczane przez `hooks.progress_nudge: false`.
    Niezalezne od `hooks.plan_nudge`."""
    hooks_config = manifest.get("hooks")
    disabled = isinstance(hooks_config, dict) and hooks_config.get("progress_nudge") is False
    return projectcfg.claude_enabled(manifest) and projectcfg.has_feature(manifest, config) and not disabled


def progress_strict(manifest: dict, config: dict) -> bool:
    """`hooks.progress_nudge: strict`: dodatkowy wpis `Stop --progress` (jednorazowa blokada); domyslnie wylaczony."""
    hooks_config = manifest.get("hooks")
    return progress_wanted(manifest, config) and isinstance(hooks_config, dict) and hooks_config.get("progress_nudge") == "strict"


def build_closure_hook_entry(config: dict, extra_args: tuple = ()) -> dict:
    # Korzen z git: $CLAUDE_PROJECT_DIR to katalog startu sesji, czesto podkatalog; brak skryptu konczy sie exit 0.
    python_command = shlex.quote(config.get("python_command", "python3"))
    # `--cli`: argv tego skillsync (jak w session-context), zeby hook wolal `plan-fresh` bez zgadywania PATH.
    from .selfcmd import hook_argv_json
    cli_args = shlex.join(["--cli", hook_argv_json(), *extra_args])
    command = (f'f="$(git -C "${{CLAUDE_PROJECT_DIR:-.}}" rev-parse --show-toplevel 2>/dev/null)/{CLOSURE_HOOK}"; '
               f'if [ -f "$f" ]; then {python_command} "$f" {cli_args}; fi')
    return {"matcher": "", "hooks": [{"type": "command", "command": command, "timeout": 10}]}


def build_progress_hook_entries(config: dict) -> dict:
    """Wpisy przypomnienia o postepie, oznaczone argumentem `--progress`: PostToolUse (`Bash`, filtr `git commit *`), UserPromptSubmit
    i (tylko `strict`) Stop."""
    command = build_closure_hook_entry(config, (PROGRESS_FLAG,))["hooks"][0]["command"]
    hook = {"type": "command", "command": command, "timeout": 5}
    return {"PostToolUse": {"matcher": "Bash", "hooks": [{**hook, "if": "Bash(git commit *)"}]},
            "UserPromptSubmit": {"matcher": "", "hooks": [hook]},
            "Stop": {"matcher": "", "hooks": [hook]}}


def _closure_script_hook(hook: dict) -> bool:
    return (isinstance(hook, dict) and hook.get("type") == "command"
            and CLOSURE_HOOK in str(hook.get("command", "")))


def is_progress_hook(hook: dict) -> bool:
    """Wpis przypomnienia o postepie: ten sam skrypt z argumentem `--progress`."""
    return _closure_script_hook(hook) and re.search(rf"\s{PROGRESS_FLAG}(?:;|\s|$)", str(hook.get("command", ""))) is not None


def is_closure_hook(hook: dict) -> bool:
    """Wpis Stop albo PostToolUse `Agent|Task` tego skryptu; wpisy `--progress` maja osobny rozpoznawacz."""
    return _closure_script_hook(hook) and not is_progress_hook(hook)


# --------------------------------------------------------------------------------------------------------------------------
# The hooks of CLAUDE-3 (spec K7, K9, K10): session context, guard of generated files, report of sub-agents, commit boundary.
# --------------------------------------------------------------------------------------------------------------------------
HOOKS_DIR = ".claude/hooks"
SETTINGS = guardhook.SETTINGS
Spec = namedtuple("Spec", "key script event matcher timeout default values")
# Order = order of the merges: guard of generated files after the guard of commands (same event), then SessionStart, then SubagentStop.
SPECS = (
    Spec("guard_generated", "guard-generated.py", "PreToolUse", "Write|Edit|NotebookEdit", 10, "warn", ("warn", "deny", "off")),
    Spec("session_context", "session-context.py", "SessionStart", "startup|resume|clear|compact", 3, True, None),
    Spec("subagent_report", "check-subagent-report.py", "SubagentStop", "", 10, "warn", ("warn", "off")),
)
COMMIT_KEY = "subagent_commit"
COMMIT_MODES = ("warn", "deny", "off")
COMMIT_DEFAULT = "deny"
STATUSLINE_KEY = "statusLine"
STATUSLINE_SCRIPT = "statusline.py"
STATUSLINE_REFRESH = 15   # seconds (`refreshInterval` needs Claude Code 2.1.97; an older one ignores it)
OWN_FILES = (("check-closure.py", "guard-commands.py", "guard-tests.py", "attribution-patterns.json", "test-tools.json", "secret-files.json")
             + tuple(spec.script for spec in SPECS))
EVENT_DAYS = 14   # the window and the parser of `session-context.py`
EVENT_LINES = 500
EVENT_TAIL_BYTES = 512 * 1024
EVENTS_FILE = ".skillsync/hook-events.jsonl"


def is_on(value) -> bool:
    return value not in (False, "off")


def _parse(raw, values):
    """The normalised value of a manifest entry, `KeyError` when unusable (a bool is a switch only for `session_context`)."""
    if values is None:
        if isinstance(raw, bool):
            return raw
    elif raw is False:
        return "off"
    elif isinstance(raw, str) and raw in values:
        return raw
    raise KeyError(raw)


def resolve(manifest, skills):
    """`(values, problems)`: the effective value of every key (`session_context`, `guard_generated`, `subagent_report`, `subagent_commit`) and the list of keys
    whose manifest value is unusable (the hook is then off). Absent key: the default of an agent-flow project, off elsewhere."""
    hooks = manifest.get("hooks") if isinstance(manifest.get("hooks"), dict) else {}
    flow = guardhook.agent_flow(skills)
    values, problems = {}, []
    table = [(spec.key, spec.default, spec.values) for spec in SPECS] + [(COMMIT_KEY, COMMIT_DEFAULT, COMMIT_MODES)]
    for key, default, allowed in table:
        off = False if allowed is None else "off"
        raw = hooks.get(key)
        if raw is None:
            values[key] = default if flow else off
            continue
        try:
            values[key] = _parse(raw, allowed)
        except KeyError:
            values[key] = off
            problems.append(key)
    return values, problems


def problem_text(key):
    return f"hooks.{key}: unusable value, the hook stays off"


def effective_values(manifest, config) -> dict:
    """The effective values of the hook keys of a manifest read with the skills of `config`."""
    return resolve(manifest, projectcfg.project_skills(manifest, config))[0]


def commit_mode(manifest, skills):
    """`warn` | `deny` | `off`: the argument `--subagent-commit` of the guard of commands."""
    return resolve(manifest, skills)[0][COMMIT_KEY]


def wanted(manifest, config) -> bool:
    """True when `link` installs at least one of the hooks of this module or the commit boundary (so `.skillsync/` has to be ignored)."""
    if not projectcfg.claude_enabled(manifest):
        return False
    values = effective_values(manifest, config)
    return any(is_on(value) for value in values.values())


def gitignore_entries(manifest, config) -> list:
    if not projectcfg.claude_enabled(manifest):
        return []
    values = effective_values(manifest, config)
    entries = [f"hooks/{spec.script}" for spec in SPECS if is_on(values[spec.key])]
    return entries + ["settings.local.json", "settings.local.json.skillsync-backup"] if entries else []


def build_command(python_command, script, args) -> str:
    python = shlex.quote(python_command)
    return (f'f="$(git -C "${{CLAUDE_PROJECT_DIR:-.}}" rev-parse --show-toplevel 2>/dev/null)/{HOOKS_DIR}/{script}"; '
            f'if [ -f "$f" ]; then {python} "$f" {shlex.join(args)}; fi')


def spec_args(spec, value):
    if spec.key == "session_context":
        from .selfcmd import hook_argv_json
        return ["--cli", hook_argv_json()]
    return ["--mode", value]


def build_entry(spec, python_command, value) -> dict:
    command = build_command(python_command, spec.script, spec_args(spec, value))
    return {"matcher": spec.matcher, "hooks": [{"type": "command", "command": command, "timeout": spec.timeout}]}


def is_ours(spec):
    needle = f"{HOOKS_DIR}/{spec.script}"
    return lambda hook: isinstance(hook, dict) and hook.get("type") == "command" and needle in str(hook.get("command", ""))


def split_command(command):
    """`(head, args)` of a command `f=...; if [ -f "$f" ]; then <python> "$f" <args>; fi`, `None` when it has another shape."""
    head, sep, tail = str(command).rpartition('"$f" ')
    tail = tail.rstrip()
    if not sep or not tail.endswith("; fi"):
        return None
    try:
        return head, shlex.split(tail[:-4])
    except ValueError:
        return None


def without_cli(args):
    """The argv of the CLI (`--cli <json>`) differs between checkouts and is not part of the comparison."""
    out, skip = [], False
    for item in args:
        if skip:
            skip = False
        elif item == "--cli":
            skip = True
        else:
            out.append(item)
    return out


def stale_cli(hook) -> bool:
    """True when the argv of the CLI saved in a command of `session-context.py` holds an absolute path that no longer exists (e.g. a removed worktree).
    Paths that exist are never compared: `link` from different checkouts must not flip the entry."""
    parts = split_command(hook.get("command", "")) if isinstance(hook, dict) else None
    if parts is None or "--cli" not in parts[1] or parts[1].index("--cli") + 1 >= len(parts[1]):
        return False
    try:
        argv = json.loads(parts[1][parts[1].index("--cli") + 1])
    except ValueError:
        return False
    if not isinstance(argv, list):
        return False
    if any(isinstance(item, str) and re.match(r"^(?:[A-Za-z]:\\|\\\\)", item) for item in argv):
        return True   # the old form: a Windows path with backslashes, which Git bash loses on the way to the hook (see `selfcmd.hook_argv_json`)
    return any(isinstance(item, str) and fsutil.isabs(item) and not os.path.exists(item) for item in argv)


def fixed_command(command):
    parts = split_command(command)
    return str(command) if parts is None else json.dumps([parts[0], without_cli(parts[1])])


def group_same(entry, ours, normalize=None):
    """`same` of `merge_entry`: every group with a hook of ours has the matcher of `entry` and together our hooks equal `entry["hooks"]`."""
    norm = normalize or (lambda hook: hook)
    wanted_hooks = [norm(hook) for hook in entry["hooks"]]

    def same(groups):
        found, matchers = [], []
        for group in groups:
            mine = [hook for hook in group.get("hooks", []) if ours(hook)]
            if mine:
                found += [norm(hook) for hook in mine]
                matchers.append(group.get("matcher"))
        return bool(found) and found == wanted_hooks and all(matcher == entry.get("matcher") for matcher in matchers)
    return same


def has_cli(hook) -> bool:
    """True when the command of the hook has a non-empty `--cli <value>` argument."""
    parts = split_command(hook.get("command", "")) if isinstance(hook, dict) else None
    return parts is not None and "--cli" in parts[1] and parts[1].index("--cli") + 1 < len(parts[1])


def _fixed_hook(hook):
    return {**hook, "command": fixed_command(hook.get("command", ""))}


def closure_same(entry, ours):
    """`same` for the closure hook (Stop): our hooks equal `entry["hooks"]` apart from the value of `--cli`, which must be present
    (an entry of the older form without it is replaced) and must not point to a path that no longer exists."""
    wanted = [_fixed_hook(hook) for hook in entry["hooks"]]

    def same(groups):
        mine = [hook for group in groups for hook in group.get("hooks", []) if ours(hook)]
        return [_fixed_hook(hook) for hook in mine] == wanted and all(has_cli(hook) and not stale_cli(hook) for hook in mine)
    return same


def spec_same(spec, entry):
    """`same` for one of the new hooks: the matcher, the hook (script, modes, timeout) and, for the guard of generated files, its place after the guard of commands.
    The argv of the CLI of `session-context.py` is not compared."""
    base = group_same(entry, is_ours(spec), _fixed_hook if spec.key == "session_context" else None)
    mine = is_ours(spec)

    def same(groups):
        if not base(groups):
            return False
        if spec.key == "session_context" and any(stale_cli(hook) for group in groups for hook in group.get("hooks", []) if mine(hook)):
            return False
        if spec.event != "PreToolUse":
            return True
        last = max(index for index, group in enumerate(groups) if any(mine(hook) for hook in group.get("hooks", [])))
        return not any(guardhook.is_guard_hook(hook) for group in groups[last + 1:] for hook in group.get("hooks", []))
    return same


def guard_same(entry):
    """`same` for the guard of commands: also the matcher counts (the hook entry itself is compared as before)."""
    return group_same(entry, guardhook.is_guard_hook)


def copy_script(project_dir, config, name, dry_run=False) -> bool:
    """Copies a hook from the library (core layer); True when the script is (in dry-run: would be) in place."""
    found = projectcfg.config_layers(config).resolve(f"hooks/{name}")
    if found is None:
        print(f"[warn] Missing hook script in library: hooks/{name} (core layer)")
        return False
    dest = Path(project_dir) / HOOKS_DIR / name
    boundary.check(dest)   # D1 K1: a link out of the project (also dangling) or into its `.git` is refused (exit 1)
    if dest.is_symlink():
        print(f"[warn] {dest} is a symbolic link, not overwriting its target")
        return False
    try:
        if dest.is_file() and os.access(dest, os.X_OK) and dest.read_bytes() == Path(found[1]).read_bytes():
            return True
        if dry_run:
            print(f"[dry-run] Would write: {dest}")
            return True
        boundary.install_file(found[1], dest, executable=True)
    except OSError as error:
        print(f"[warn] Could not write {dest}: {error}")
        return False
    return True


def remove_script(project_dir, name, dry_run=False) -> None:
    dest = Path(project_dir) / HOOKS_DIR / name
    if dest.is_file() and not dest.is_symlink():
        if projectcfg.is_tracked(dest):
            print(f"[warn] {dest} is tracked by git, skipping removal")
            return
        boundary.check(dest, "removal")
        if dry_run:
            print(f"[dry-run] Would remove: {dest}")
            return
        try:
            boundary.remove(dest)
        except OSError as error:
            print(f"[warn] Could not remove {dest}: {error}")


def _has_entry(settings_path, spec) -> bool:
    return bool(_our_hooks(peek_settings(settings_path) or {}, spec.event, is_ours(spec)))


def sync_hooks(project_dir, manifest, config, dry_run=False) -> None:
    """Installs or removes the new hooks: the entry only with its script, the script goes after its entry is removed. The entries are merged with the
    earliest backup policy; an off hook that has no entry and no script is not touched at all (a broken settings file stays silent)."""
    if not projectcfg.claude_enabled(manifest):
        return
    project_dir = Path(project_dir)
    values, problems = resolve(manifest, projectcfg.project_skills(manifest, config))
    for key in problems:
        print(f"[warn] {problem_text(key)}")
    settings_path = project_dir / SETTINGS
    python_command = config.get("python_command", "python3")
    for spec in SPECS:
        value = values[spec.key]
        ours = is_ours(spec)
        with boundary.step():   # D1 K1: a refused script (no entry without it) does not stop the other hooks
            if is_on(value):
                copied = copy_script(project_dir, config, spec.script, dry_run)
                entry = build_entry(spec, python_command, value)
                merge_entry(settings_path, spec.event, entry, ours, copied, dry_run, backup="earliest", same=spec_same(spec, entry))
            elif (project_dir / HOOKS_DIR / spec.script).is_file() or _has_entry(settings_path, spec):
                if merge_entry(settings_path, spec.event, None, ours, False, dry_run, backup="earliest"):
                    remove_script(project_dir, spec.script, dry_run)
    with boundary.step():
        sync_statusline(project_dir, manifest, config, dry_run)


def remove_ours(project_dir, dry_run=False, config=None) -> None:
    """`claude: false` (K10): removes every entry of ours (closure, guards, the new hooks, the status line), the host setting `attribution` when it is ours, and then our scripts.
    Foreign entries, keys and files stay (a status line script is removed only by the rule of `_remove_bar`); a tracked or unreadable settings file is not written
    and the scripts then stay (no dangling entry)."""
    project_dir = Path(project_dir)
    settings_path = project_dir / SETTINGS
    attribution = {"attribution": dict(guardhook.ATTRIBUTION_SETTING)}
    targets = [("Stop", is_closure_hook, None), ("PostToolUse", is_closure_hook, None), ("PostToolUse", is_progress_hook, None),
               ("UserPromptSubmit", is_progress_hook, None), ("Stop", is_progress_hook, None), ("PreToolUse", guardhook.is_guard_hook, attribution)] + [(spec.event, is_ours(spec), None) for spec in SPECS]
    if settings_path.exists():
        for event, ours, drop in targets:
            if not merge_entry(settings_path, event, None, ours, False, dry_run, backup="earliest", drop=drop):
                return
    for name in OWN_FILES:
        remove_script(project_dir, name, dry_run)
    _remove_bar(project_dir, config, settings_path, dry_run)


# --------------------------------------------------------------------------------------------------------------------------
# The status line (CLAUDE-7, opt-in `claude.statusline: true`): the entry `statusLine` of `settings.local.json` and the copy of the script.
# --------------------------------------------------------------------------------------------------------------------------
BAR_FILES = (
    (".claude/settings.local.json", 1, "the highest of the settings files"),
    (".claude/settings.json", 2, "overridden by the local file"),
    ("~/.claude/settings.json", 3, "the user level, overridden by both project files"),
    ("$CLAUDE_CONFIG_DIR/settings.json", 3, "the user level of the configuration directory, overridden by both project files"),
)
BAR_SUFFIX = f"/{HOOKS_DIR}/{STATUSLINE_SCRIPT}"
BAR_VERSION_NOTE = ("refreshInterval of the status line needs Claude Code >= 2.1.97 (an older one ignores it); showing the status line in the "
                    "VS Code extension is not confirmed (optional feature); the command assumes a POSIX shell (Git Bash, cmd; PowerShell fails to parse `\"py\" \"script\"`)")


def _quote(argument) -> str:
    return f'"{argument}"' if os.name == "nt" else shlex.quote(str(argument))


def _tokens(command, posix=None) -> list:
    """Words of a command; on Windows the backslashes stay (non-POSIX split) and a word wrapped in double or single quotes loses them (`shlex.quote`
    writes a Windows path in single quotes, which Git Bash accepts)."""
    try:
        parts = shlex.split(str(command), posix=os.name != "nt" if posix is None else posix)
    except ValueError:
        parts = str(command).split()
    return [part[1:-1] if len(part) > 1 and part[0] == part[-1] and part[0] in "\"'" else part for part in parts]


def bar_script(project_dir) -> Path:
    return Path(project_dir) / HOOKS_DIR / STATUSLINE_SCRIPT


def bar_command(project_dir) -> str:
    """The interpreter of this generator and the absolute path of the copy of the script: no shell, no `git`."""
    return f"{_quote(sys.executable)} {_quote(os.path.abspath(bar_script(project_dir)))}"


def bar_value(project_dir) -> dict:
    return {"type": "command", "command": bar_command(project_dir), "refreshInterval": STATUSLINE_REFRESH}


def _real(path) -> str:
    return os.path.normcase(os.path.realpath(path))


def _script_token(value):
    """The absolute path of a script `.claude/hooks/statusline.py` named by a command value, else None."""
    if isinstance(value, dict) and value.get("type") == "command":
        for token in _tokens(value.get("command", "")):
            if token.replace("\\", "/").endswith(BAR_SUFFIX) and fsutil.isabs(token):
                return token
    return None


def bar_is_ours(project_dir):
    """Our `statusLine` value: the command names EXACTLY the script `<project>/.claude/hooks/statusline.py` (after `realpath`). The interpreter and other
    arguments do not count. A script of the same name elsewhere (the global one of the user, a moved or removed checkout) is foreign."""
    mine = _real(bar_script(project_dir))

    def ours(value) -> bool:
        token = _script_token(value)
        return token is not None and _real(token) == mine
    return ours


def bar_current(project_dir, value) -> bool:
    """Our entry is up to date: the same type, script and `refreshInterval`; the interpreter (and anything else) is not compared."""
    return bar_is_ours(project_dir)(value) and value.get("refreshInterval") == STATUSLINE_REFRESH


def _read_json(path):
    """`(data, problem)`: `problem` is None for a missing file or a mapping, else the reason."""
    try:
        if not path.exists():
            return {}, None
        data = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError) as error:
        return None, type(error).__name__
    return (data, None) if isinstance(data, dict) else (None, "not a JSON object")


def _user_files(home=None) -> list:
    """The user level settings files: `~/.claude/settings.json` and, when `CLAUDE_CONFIG_DIR` is an absolute path, its `settings.json`
    (a service without that variable does not see the second one)."""
    files = [(BAR_FILES[2], Path(home) / ".claude" / "settings.json" if home is not None else Path.home() / ".claude" / "settings.json")]
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR", "")
    if config_dir and fsutil.isabs(config_dir):
        other = Path(config_dir) / "settings.json"
        if _real(other) != _real(files[0][1]):
            files.append((BAR_FILES[3], other))
    return files


def bar_blockers(project_dir, home=None) -> list:
    """`[(label, text)]` of what stops the installation: a foreign `statusLine` or `disableAllHooks: true` in any of the settings files (project, user,
    `CLAUDE_CONFIG_DIR`), or a file that cannot be read (a collision cannot be excluded). Empty = free."""
    project_dir = Path(project_dir)
    files = [(BAR_FILES[0], project_dir / SETTINGS), (BAR_FILES[1], project_dir / ".claude" / "settings.json")] + _user_files(home)
    ours = bar_is_ours(project_dir)
    found = []
    for (label, rank, note), path in files:
        data, problem = _read_json(path)
        prefix = f"{label} (priority {rank}/3, {note})"
        if data is None:
            found.append((label, f"statusLine: {prefix} is unreadable ({problem}); a collision cannot be excluded"))
            continue
        if STATUSLINE_KEY in data and not (rank == 1 and ours(data[STATUSLINE_KEY])):
            hint = ""
            if _script_token(data[STATUSLINE_KEY]) is not None:
                hint = f"; it names a script {BAR_SUFFIX[1:]} of another path: remove the entry by hand if this is a moved project"
            found.append((label, f"statusLine: another status line is set in {prefix}{hint}"))
        if data.get("disableAllHooks") is True:
            found.append((label, f"disableAllHooks: hooks (and the status line) are disabled in {prefix}"))
    return found


def _library_copy(config, name):
    found = projectcfg.config_layers(config).resolve(f"hooks/{name}") if config is not None else None
    return Path(found[1]) if found else None


SIGNATURE = b"skillsync-managed: hooks/statusline.py"
SIGNATURE_BYTES = 2048


def _script_is_ours(project_dir, config, name) -> bool:
    """A regular file that is a copy of the library or carries our signature near the top (an older version of our script); the path alone says nothing."""
    dest = Path(project_dir) / HOOKS_DIR / name
    source = _library_copy(config, name)
    try:
        if not dest.is_file() or dest.is_symlink():
            return False
        data = dest.read_bytes()
        return SIGNATURE in data[:SIGNATURE_BYTES] or (source is not None and data == source.read_bytes())
    except OSError:
        return False


def _entry_has_our_shape(project_dir, value) -> bool:
    """The entry is what `link` writes (the interpreter is not compared): `type`, `command` and `refreshInterval` only, the command being an interpreter
    and the absolute path of the script of this project."""
    if not isinstance(value, dict) or set(value) != {"type", "command", "refreshInterval"} or value["refreshInterval"] != STATUSLINE_REFRESH:
        return False
    tokens = _tokens(value["command"])
    return len(tokens) == 2 and bar_is_ours(project_dir)(value)


def _remove_bar(project_dir, config, settings_path, dry_run) -> bool:
    """Removal by CONTENT, never by the path alone. Our entry: it names the script of this project AND (the script is ours: a copy of the library or with the
    signature, or the entry has exactly the shape that `link` writes). The script goes only when it is ours (signature or the bytes of the library); an
    edited copy without the signature stays (with a warning when we have just removed our entry). A foreign entry and a foreign file stay untouched, silently.
    True when our entry was removed. Unreadable settings: nothing is removed (no dangling entry)."""
    ours = bar_is_ours(project_dir)
    data = peek_settings(settings_path)
    script_ours = _script_is_ours(project_dir, config, STATUSLINE_SCRIPT)
    if data is None and settings_path.exists():
        if script_ours:
            merge_setting(settings_path, STATUSLINE_KEY, None, ours, False, dry_run, backup="earliest")   # the warning of the unusable file
        return False
    entry = (data or {}).get(STATUSLINE_KEY)
    had = ours(entry) and (script_ours or _entry_has_our_shape(project_dir, entry))
    removed = had and merge_setting(settings_path, STATUSLINE_KEY, None, lambda value: value == entry, False, dry_run, backup="earliest")
    if had and not removed:
        return False
    if script_ours:
        remove_script(project_dir, STATUSLINE_SCRIPT, dry_run)
    elif removed and bar_script(project_dir).is_file():
        print(f"[warn] {bar_script(project_dir)}: the script of the status line looks edited (no skillsync-managed signature) and was kept; only our entry was removed")
    return removed


def sync_statusline(project_dir, manifest, config, dry_run=False) -> None:
    """`claude.statusline: true`: the copy of the script and the entry (never over a foreign one); otherwise our entry and then our copy are removed.
    A foreign status line or `disableAllHooks` that shows up later removes our entry (the copy by the rule of `_remove_bar`) with a warning.
    An off bar without an entry and without a script of ours is not touched (and the user files are not even read)."""
    project_dir = Path(project_dir)
    settings_path = project_dir / SETTINGS
    if not claude_manifest.statusline(manifest):
        _remove_bar(project_dir, config, settings_path, dry_run)
        return
    blockers = bar_blockers(project_dir)
    if blockers:
        removed = _remove_bar(project_dir, config, settings_path, dry_run)
        for _label, text in blockers:
            print(f"[warn] {text}; " + ("removed the skillsync status line entry" if removed else "the status line of skillsync is not installed"))
        return
    script = bar_script(project_dir)
    if script.is_file() and not script.is_symlink() and not _script_is_ours(project_dir, config, STATUSLINE_SCRIPT):
        print(f"[warn] {script}: a foreign script of that name exists and was not overwritten; the status line of skillsync is not installed")
        return
    value = bar_value(project_dir)
    existing, ok = load_settings(settings_path)   # refuses an unusable file before anything is copied (no orphaned script)
    if not ok:
        return
    current = existing.get(STATUSLINE_KEY)
    if bar_current(project_dir, current):
        value = current   # up to date: the interpreter does not count, the file stays byte for byte
    elif settings_path.exists() and projectcfg.is_tracked(settings_path):
        print(f"[warn] {settings_path} is tracked by git, skipping write")
        return
    copied = copy_script(project_dir, config, STATUSLINE_SCRIPT, dry_run)
    merge_setting(settings_path, STATUSLINE_KEY, value, bar_is_ours(project_dir), copied, dry_run, backup="earliest")
    if copied:
        projectcfg.ensure_claude_gitignore(project_dir / ".claude", [f"hooks/{STATUSLINE_SCRIPT}", "settings.local.json", "settings.local.json.skillsync-backup"], dry_run=dry_run)


def statusline_findings(root, manifest, layerset=None, home=None):
    """`[(level, path, reason)]` for `claude.statusline: true`: a warning for a foreign bar, `disableAllHooks` or an unreadable file (the file and its
    priority), for our entry whose script is missing and for a copy that differs from the library. Nothing when the bar is off (K8)."""
    if not claude_manifest.statusline(manifest):
        return []
    root = Path(root)
    found = [("warning", label, text) for label, text in bar_blockers(root, home)]
    copy = root / HOOKS_DIR / STATUSLINE_SCRIPT
    rel = f"{HOOKS_DIR}/{STATUSLINE_SCRIPT}"
    if bar_is_ours(root)((peek_settings(root / SETTINGS) or {}).get(STATUSLINE_KEY)):
        if not copy.is_file():
            found.append(("warning", rel, "The entry statusLine exists but its script is missing: the status line shows nothing; run `skillsync link`"))
        elif _source_differs(layerset, STATUSLINE_SCRIPT, copy):
            found.append(("warning", rel, "The copy of the status line script differs from the library (outdated or edited copy); run `skillsync link`"))
    command = (peek_settings(root / SETTINGS) or {}).get(STATUSLINE_KEY)
    tokens = _tokens(command.get("command", "")) if isinstance(command, dict) else []
    if tokens and bar_is_ours(root)(command) and not (os.path.isfile(tokens[0]) or shutil.which(tokens[0])):
        found.append(("info", rel, f"the interpreter of the status line command was not found: {tokens[0]}"))
    found.append(("info", rel, BAR_VERSION_NOTE))
    return found


# --------------------------------------------------------------------------------------------------------------------------
# doctor
# --------------------------------------------------------------------------------------------------------------------------
def count_recent_events(root) -> int:
    """`subagent-report` events of the last 14 days among the last 500 lines of the events file (the parser of `session-context.py`)."""
    try:
        with open(Path(root) / EVENTS_FILE, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - EVENT_TAIL_BYTES))
            raw = handle.read()
    except OSError:
        return 0
    now = datetime.datetime.now().astimezone()
    count = 0
    for line in raw.decode("utf-8", "replace").splitlines()[-EVENT_LINES:]:
        try:
            event = json.loads(line)
            if not isinstance(event, dict) or event.get("hook") != "subagent-report":
                continue
            stamp = datetime.datetime.fromisoformat(str(event.get("time")))
            if stamp.tzinfo is None:
                stamp = stamp.astimezone()
            if 0 <= (now - stamp).total_seconds() <= EVENT_DAYS * 86400:
                count += 1
        except (ValueError, TypeError, OverflowError):
            continue
    return count


def _our_hooks(data, event, ours):
    groups = (data.get("hooks") or {}).get(event, [])
    if not groups_valid(groups):
        return []
    return [(group, hook) for group in groups for hook in group.get("hooks", []) if ours(hook)]


def _source_differs(layerset, script, copy) -> bool:
    if layerset is None:
        return False
    try:
        found = layerset.resolve(f"hooks/{script}")
        return found is not None and Path(found[1]).read_bytes() != copy.read_bytes()
    except Exception:   # a layer problem is reported by the layer checks; here only the comparison is skipped
        return False


def _python_command(python_command):
    if python_command is not None:
        return python_command
    try:
        return projectcfg.load_config(optional=True).get("python_command", "python3")
    except Exception:   # no readable machine config: the default of `link`
        return "python3"


def progress_findings(data, manifest, config, python_command):
    """Warnings about the progress reminder entries (`check-closure.py --progress`: PostToolUse `git commit`, UserPromptSubmit and, in `strict`, Stop):
    a missing entry, a drift from what `link` writes (the generator's own function; the argv of the CLI is not compared) and an entry left after
    the manifest switched it off."""
    entries = build_progress_hook_entries({**config, "python_command": python_command})
    wanted = progress_wanted(manifest, config)
    wanted_events = {"PostToolUse", "UserPromptSubmit"} | ({"Stop"} if progress_strict(manifest, config) else set())
    found = []
    for event in ("PostToolUse", "UserPromptSubmit", "Stop"):
        installed = _our_hooks(data, event, is_progress_hook)
        if not (wanted and event in wanted_events):
            if installed:
                found.append(("warning", f"{HOOKS_DIR}/check-closure.py", f"The {event} progress entry (check-closure.py --progress) is off in the manifest (hooks.progress_nudge or no feature skill) but still installed; run `skillsync link`"))
            continue
        if not installed:
            found.append(("warning", f"{HOOKS_DIR}/check-closure.py", f"The {event} progress entry (check-closure.py --progress) is on (hooks.progress_nudge) but not installed in {SETTINGS}; run `skillsync link`"))
            continue
        entry = entries[event]
        groups = data["hooks"][event]
        same = closure_same(entry, is_progress_hook)(groups) and all(
            group.get("matcher") == entry["matcher"] for group in groups if any(is_progress_hook(hook) for hook in group.get("hooks", [])))
        if not same or len(installed) != 1:
            found.append(("warning", f"{HOOKS_DIR}/check-closure.py", f"The {event} progress entry (check-closure.py --progress) differs from what `skillsync link` writes (matcher, filter, timeout, interpreter or a path that no longer exists); run `skillsync link`"))
    return found


def doctor_findings(root, manifest, skills, layerset=None, python_command=None):
    """`[(level, path, reason)]` of the new hooks: info with the mode of an installed hook, warning for an outdated copy of a script, a missing script,
    a drift of the fixed part of the entry (matcher, modes, timeout, the interpreter; the argv of the CLI only when it names a path that no longer exists), an unusable manifest value and an installed hook that is off;
    info with the number of sub-agent reports missing in the last 14 days. Never an `error`; nothing for `claude: false`."""
    if not claude_manifest.enabled(manifest):
        return []
    values, problems = resolve(manifest, skills)
    found = [("warning", ".github/.skillsync.yaml", problem_text(key)) for key in problems]
    root = Path(root)
    python_command = _python_command(python_command)
    if guardhook.never_linked(root):
        return found   # the guard hook finding already says: run `skillsync link`
    data = peek_settings(root / SETTINGS)
    if data is None:
        return found   # unreadable settings are reported by the guard hook findings
    for spec in SPECS:
        value = values[spec.key]
        rel = f"{HOOKS_DIR}/{spec.script}"
        installed = _our_hooks(data, spec.event, is_ours(spec))
        copy = root / rel
        if not is_on(value):
            if installed or copy.is_file():
                found.append(("warning", rel, f"The hook is off in the manifest (hooks.{spec.key}) but still installed; run `skillsync link`"))
            continue
        if not installed:
            found.append(("warning", rel, f"The hook is on (hooks.{spec.key}) but not installed in {SETTINGS}; run `skillsync link`"))
            continue
        if not copy.is_file():
            found.append(("warning", rel, "The entry of the hook exists but its script is missing: the hook does nothing; run `skillsync link`"))
            continue
        if _source_differs(layerset, spec.script, copy):
            found.append(("warning", rel, "The copy of the hook script differs from the library (outdated or edited copy); run `skillsync link`"))
            continue
        expected = build_entry(spec, python_command, value)
        wanted_fixed = (spec.matcher, spec.timeout, *split_command(expected["hooks"][0]["command"]))
        drift = len(installed) != 1
        for group, hook in installed:
            parts = split_command(hook.get("command", ""))
            drift = drift or parts is None or stale_cli(hook) or (group.get("matcher"), hook.get("timeout"), parts[0], without_cli(parts[1])) != (
                wanted_fixed[0], wanted_fixed[1], wanted_fixed[2], without_cli(wanted_fixed[3]))
        if drift:
            found.append(("warning", rel, "The entry of the hook differs from what `skillsync link` writes (matcher, mode, timeout, interpreter or a path that no longer exists); run `skillsync link`"))
            continue
        shown = "on" if spec.key == "session_context" else f"mode {value}"
        found.append(("info", rel, f"Hook {spec.event} active ({spec.key}): {shown}"))
    try:
        config = projectcfg.load_config(optional=True)
    except Exception:   # no readable machine config: what `link` would write is not known, and other findings report the config
        config = None
    if config is not None:
        found.extend(progress_findings(data, manifest, config, python_command))
    command = guardhook.installed(root / SETTINGS)
    if isinstance(command, str):
        parts = split_command(command)
        args = parts[1] if parts else []
        have = args[args.index("--subagent-commit") + 1] if "--subagent-commit" in args and args.index("--subagent-commit") + 1 < len(args) else "off"
        want = values[COMMIT_KEY]
        if have != want:
            found.append(("warning", guardhook.GUARD_HOOK, "The commit boundary of sub-agents (hooks.subagent_commit, argument --subagent-commit of the guard of commands) differs from the manifest; run `skillsync link`"))
        elif is_on(want):
            found.append(("info", guardhook.GUARD_HOOK, f"Commit boundary of sub-agents (hooks.subagent_commit, guard-commands.py --subagent-commit): mode {want}"))
    if is_on(values["subagent_report"]):
        count = count_recent_events(root)
        if count:
            found.append(("info", EVENTS_FILE, f"subagent-report: {count} writing sub-agent(s) ended without a report in the last {EVENT_DAYS} days"))
    return found
