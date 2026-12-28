import argparse
import copy
import fnmatch
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import tomllib
from pathlib import Path

import yaml

from . import boundary, claude_manifest, filestate, guardhook, hooksync
from .fsutil import ensure_utf8_streams, isabs, rmtree_force
from .common import (CONDITIONAL_SKILL_ALIASES, append_missing_lines, checked_out_link, conditional_skill_alias, detect_eol, discover_excludes,
                     file_lines, is_excluded, redact_env_names)
from .common import load_yaml as parse_yaml

STATE_FILE = Path(".github") / ".skillsync-state.json"
BASE_PREAMBLE_END_MARKER = "<!-- SKILLSYNC:BASE-END -->"
CLAUDE_MD_HEADER = (
    "# CLAUDE.md\n\n"
    "This file provides guidance to Claude Code (claude.ai/code) when working "
    "with code in this repository.\n\n"
)
AGENTS_BEGIN = "<!-- SKILLSYNC:CODEX-BEGIN -->"
AGENTS_END = "<!-- SKILLSYNC:CODEX-END -->"
CODEX_NOTE_BEGIN = "<!-- SKILLSYNC:CODEX-NOTE-BEGIN -->"
CODEX_NOTE_END = "<!-- SKILLSYNC:CODEX-NOTE-END -->"
CLAUDE_IMPORT = "@AGENTS.md\n"
ENTRYPOINT_MODES = ("inline", "agents")
CODEX_NOTE = ("## Skillsync: Codex\n\n"
              "Codex only: for an implementation using `$feature`, read `.agents/skills/feature/SKILL.md`\n"
              "and its Codex adapter. Delegate the planned roles to native subagents from\n"
              "`.codex/agents/`; do not start this pipeline for questions or audits.\n"
              "Shared sources are in the skillsync library; do not edit generated TOML files.")
# A pinned version, never `@latest` (CORE-2100-SEC D4): `npx` would otherwise run whatever the registry serves that day.
DEFAULT_MCP_SERVERS = {
    "chrome-devtools": {
        "command": "npx",
        "args": ["-y", "chrome-devtools-mcp@1.14.0", "--browserUrl", "http://127.0.0.1:9222"],
    }
}
# Former defaults per name: an entry under that name equal to one of them is ours and gets the current default;
# any other entry stays. Append the previous value here whenever DEFAULT_MCP_SERVERS changes.
FORMER_DEFAULT_MCP_SERVERS = {
    "chrome-devtools": [
        {"command": "npx", "args": ["-y", "chrome-devtools-mcp@latest", "--browserUrl", "http://127.0.0.1:9222"]},
    ]
}
# Keys shared by VS Code's mcp.json and Claude Code's .mcp.json server entries.
MCP_SERVER_KEYS = ("type", "command", "args", "env", "url", "headers")
# Workflow skill: `feature` is canonical; `agentflow` is the deprecated name, accepted in manifests as an
# alias (and used as a transitional fallback while the library still ships `skills/agentflow`).
# Mirrored in skillsync_workflow/common.py (tests keep both copies identical).
WORKFLOW_SKILL = "feature"
LEGACY_WORKFLOW_SKILL = "agentflow"
WORKFLOW_COMPANIONS = ("workflow", "pre-implement", "smart-test", "bugfix", "codereview")
# Removed skills kept as manifest aliases: `go-jira` (removed from the library) resolves to `acli`.
# Mirrored in skillsync_workflow/common.py (tests keep both copies identical).
REMOVED_SKILL_ALIASES = {"go-jira": "acli"}
# Conditional renames (`status-board` -> `dashboard`): CONDITIONAL_SKILL_ALIASES and conditional_skill_alias
# are imported from skillsync_workflow/common.py (one source, no mirror to keep in sync).
# Renamed roles kept as manifest aliases for one release: `Explore` -> `explore` (lower case like the other roles).
RENAMED_ROLE_ALIASES = {"Explore": "explore"}


def write_text_lf(path: Path, content: str) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(content)


def load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        data = parse_yaml(handle) or {}
    return data


def save_yaml(path: Path, data: dict) -> None:
    """Inside an active `boundary.project` (the manifest of `add`, `import`, `skills remove`) the target is checked first (D1 K1)."""
    boundary.check(path)
    boundary.make_dirs(path.parent)
    with path.open("w", encoding="utf-8") as handle:
        yaml.safe_dump(data, handle, sort_keys=False, allow_unicode=False)


def config_path() -> Path:
    """Machine config path read from the environment at each call (`SKILLSYNC_CONFIG`, empty = default), never frozen at import."""
    return _layers_module().config_path()


def load_config(optional: bool = False) -> dict:
    """Machine config dict; `optional` (explicit `--layer` overrides): a missing file gives `{}`."""
    path = config_path()
    if not path.exists():
        if optional:
            return {}
        raise FileNotFoundError(f"Missing config: {path}")
    try:
        return load_yaml(path)
    except OSError:
        raise
    except Exception as exc:   # the parser message quotes the file, which holds secrets: the type only
        raise _layers_module().LayerError(f"Machine config is not valid YAML: {path} ({type(exc).__name__})") from None


def discover_manifests(config: dict) -> list[Path]:
    """Manifests under `discover_paths`, without projects equal to or under a `discover_exclude` path.

    A bad `discover_exclude` or a bad `redact.env` is a `ValueError` with a fixed message (`main` prints it, exit 2); `redact` itself never raises on the latter."""
    excludes = discover_excludes(config)
    redact_env_names(config)   # the entry of the sync commands without a path checks `redact.env` as it checks `discover_exclude`
    manifests = []
    for root in config.get("discover_paths", []):
        root_path = Path(root).expanduser()
        if not root_path.exists():
            continue
        for path in root_path.rglob(".github/.skillsync.yaml"):
            if excludes and is_excluded(path.parent.parent, excludes):
                continue
            manifests.append(path)
    return sorted(set(manifests))


def project_name_from_path(project_dir: Path) -> str:
    repos_root = Path.home() / "Repos"
    try:
        return str(project_dir.resolve().relative_to(repos_root))
    except ValueError:
        return project_dir.name


def slug_from_project_name(name: str) -> str:
    return name.replace("/", "-")


LAYERSET_KEY = "_layerset"      # LayerSet attached to the config dict by `with_layers` (link, instructions)
COMPOSITES_KEY = "_composites"  # {variant_key: {skill: hash}} of composites placed during one link (`variant_key`: K22)


def _layers_module():
    """`skillsync_workflow.layers`, imported on demand (the entry script must load without the package)."""
    try:
        from skillsync_workflow import layers
    except ModuleNotFoundError as error:
        if error.name != "skillsync_workflow":
            raise
        raise ValueError("Layers require the skillsync_workflow package next to the skillsync script") from None
    return layers


def machine_config(config: dict):
    """The machine config dict parsed and validated as `layers.MachineConfig` (raises LayerError)."""
    path = config_path()
    return _layers_module().parse_machine_config(
        {key: value for key, value in config.items() if not key.startswith("_")}, path, exists=path.exists())


def resolve_project_layers(project_dir: Path | None, config: dict, overrides: list | None = None, machine=None):
    """LayerSet for a project (`layer_rules` by its path) or, without a project, for the current directory;
    `overrides` (`--layer id=path`) replace the configured layers. Raises LayerError (BLOCKED)."""
    return _layers_module().resolve_layers(project_dir, layers=list(overrides or []) or None,
                                           config=machine if machine is not None else machine_config(config))


def layer_overrides(args) -> list:
    """`--layer` values of a command (callers may pass a bare Namespace without them)."""
    value = getattr(args, "layers", None)
    return list(value) if isinstance(value, (list, tuple)) else []


def add_layer_flag(parser: argparse.ArgumentParser) -> None:
    """Shared repeatable `--layer id=path` (same as `skillsync_workflow.layers.add_layer_argument`)."""
    parser.add_argument("--layer", dest="layers", action="append", default=[], metavar="ID=PATH",
                        help="Use this layer instead of the configured ones (repeatable, ascending precedence)")


class LayerGate:
    """K12 gate of `link`/`instructions`: `check_layers` without hooks and orphans; any `blocked`
    finding (core_min, requires, missing version/core_min, invalid layer.yaml, cycle...) refuses the
    project. Resolution notes (`layer-absent`...) and `error` findings (including
    the trust model: `override-without-consent`) are printed once as `[warn]` and never block."""

    def __init__(self):
        self.cache = {}
        self.printed = set()

    def findings(self, layerset) -> list:
        key = tuple((layer.id, str(layer.root)) for layer in layerset.layers)
        if key not in self.cache:
            found = _layers_module().check_layers(layerset, hooks=False, trust=True, orphans=False)
            self.cache[key] = found[len(layerset.notes):]
        return list(layerset.notes) + self.cache[key]

    def blocked(self, project_dir: Path, layerset, verb: str = "linked") -> bool:
        notes = layerset.notes
        refused = False
        for finding in self.findings(layerset):
            severity = finding.get("severity")
            if severity == "blocked":
                refused = True
                print(f"[blocked] {project_dir}: {finding['message']}; not {verb} (details: `skillsync layers check`)")
                continue
            if finding not in notes and severity != "error":
                continue
            line = f"[{'info' if severity == 'info' else 'warn'}] layers: {finding['message']}"
            if line not in self.printed:
                self.printed.add(line)
                print(line)
        return refused


def project_manifests(config: dict, path_arg) -> list[Path]:
    if path_arg:
        path = Path(path_arg).expanduser()
        if path.is_file() and path.name == ".skillsync.yaml":
            return [path]
        return [path / ".github" / ".skillsync.yaml"]
    return discover_manifests(config)


def gated_projects(args: argparse.Namespace):
    """(config, [(manifest, LayerSet)], status) for `link`/`instructions`: projects whose layers cannot be
    resolved (no `layer_rules` entry, legacy config...) or fail the K12 gate are reported as BLOCKED."""
    overrides = layer_overrides(args)
    config = load_config(optional=bool(overrides))
    machine = machine_config(config)
    if not overrides and not machine.layers:
        try:  # legacy `library:`-only config, no config or no layers: one BLOCKED line, nothing linked
            resolve_project_layers(None, config, machine=machine)
        except ValueError as exc:
            print(f"[blocked] {exc}")
            return config, [], 2
    gate = LayerGate()
    status, selected = 0, []
    for manifest in project_manifests(config, getattr(args, "path", None)):
        project_dir = manifest.parent.parent
        if not manifest.exists() and boundary.is_link(manifest.parent) and report_blocked(project_dir):
            status = 2   # D1 K1: `.github` (dangling or out of the project) without a manifest behind it: BLOCKED, not "missing manifest"
            continue
        if not manifest.exists():
            reason = boundary.refusal(project_dir, manifest) if os.path.lexists(manifest) else None
            if reason:   # D1 K1: a dangling manifest link out of the project (or into `.git`) is never read nor created
                print(f"[error] {manifest}: the manifest {reason}; not linked - replace the link with the file of the project")
                status = status_code(status, 1)
                continue
            print(f"[warn] Missing manifest: {manifest}")
            continue
        if report_blocked(project_dir):
            status = 2
            continue
        try:
            layerset = resolve_project_layers(project_dir, config, overrides, machine)
        except ValueError as exc:
            print(f"[blocked] {project_dir}: {exc}")
            status = 2
            continue
        if gate.blocked(project_dir, layerset):
            status = 2
            continue
        try:  # expansion errors (unsafe name, unknown profile...) block this project only, before any write
            project_skills(load_yaml(manifest), with_layers(config, layerset))
        except ValueError as exc:
            print(f"[blocked] {project_dir}: {exc}")
            status = 2
            continue
        selected.append((manifest, layerset))
    return config, selected, status


def report_blocked(project_dir: Path, out=None) -> bool:
    """D1 K1: True (the `[blocked]` lines printed) when a managed directory of the project leads out of it; checked before any write."""
    lines = boundary.blocked_messages(project_dir)
    for line in lines:
        print(line, file=out or sys.stdout)
    return bool(lines)


def with_layers(config: dict, layerset) -> dict:
    """Copy of `config` carrying the LayerSet used by every build_* function of one project; the caches that belong to another LayerSet
    or project (the sets of the generated files, their git state) are not carried over."""
    result = dict(config)
    result.pop(FILESET_KEY, None)
    result.pop(FILESTATE_KEY, None)
    result[LAYERSET_KEY] = layerset
    result[COMPOSITES_KEY] = {}
    return result


def config_layers(config: dict):
    """LayerSet attached by `with_layers`; otherwise resolved like a command without a project."""
    layerset = config.get(LAYERSET_KEY)
    if layerset is None:
        layerset = resolve_project_layers(None, config)
    return layerset


FILESTATE_KEY = "_filestate"   # `filestate.ProjectFileState` of one project, computed once before the first write (Z4)
FILESET_KEY = "_filesets"      # {(rel, local): FileSet} cache of the sets of the generated files of one project
GITHUB_IGNORE_ENTRIES = ["copilot-instructions.md", "skills/"]
CODEX_IGNORE_FILES = ["config.toml", "config.toml.skillsync-backup", "skillsync-instructions.md"]
TEXT_FILE_RELS = (".github/copilot-instructions.md", "CLAUDE.md", ".cursor/rules/base.mdc", ".cursor/rules/project.mdc",
                  ".codex/skillsync-instructions.md")


def manifest_language_key(manifest) -> str | None:
    """The manifest key `language` when it is `pl` or `en`, else None (no key or an unusable one: today's rules, L2)."""
    value = manifest.get("language") if isinstance(manifest, dict) else None
    return value if isinstance(value, str) and value in ("pl", "en") else None


class FileSet:
    """The set of layers a generated text file is built from (Z4): `layerset`; `project_set` is the set of the machine (what a local file
    gets); `state` is the git state of the file (`filestate`); `dropped` are the ids the manifest key took out of the rule's set."""

    def __init__(self, layerset, project_set, state, language, dropped=()):
        self.layerset, self.project_set, self.state, self.language, self.dropped = layerset, project_set, state, language, tuple(dropped)

    @property
    def to_git(self) -> bool:
        return self.state in filestate.TO_GIT


def with_file_layers(config: dict, layerset) -> dict:
    """Copy of `config` whose LayerSet is the set of one file. The composite usage (`COMPOSITES_KEY`) stays the very same dict, so
    `update_composites` sees the entries of every variant of the project."""
    result = dict(config)
    result[LAYERSET_KEY] = layerset
    return result


def file_variant(project_set, layerset):
    """`variant` argument of `skill_source`/adoption for the set of a file: `[]` (the set of the rule) or the ids of a derived set.
    The same ids give the same registry key (K22)."""
    ids = tuple(layerset.ids)
    return [] if ids == tuple(layer.id for layer in _layers_module().rule_layers(project_set)) else ids


def file_skill_source(project_dir: Path, manifest: dict, config: dict, rel: str, name: str, method: str, dry_run: bool = False):
    """`skill_source` of skill `name` for the installed copy or link `rel` (Z4): the set of that path (`file_set`), its composite in the
    registry of that set (`file_variant`, the same ids give the same key, K22)."""
    chosen = file_set(project_dir, manifest, config, rel)
    return skill_source(with_file_layers(config, chosen.layerset), name, method, dry_run, variant=file_variant(chosen.project_set, chosen.layerset))


def planned_gitignore(project_dir: Path, manifest: dict, config: dict, command: str = "link") -> list:
    """`(directory of the .gitignore, entry)` the command is about to write (W9), from the same lists the writers use."""
    planned = []

    def add(directory, entries):
        planned.extend((directory, entry) for entry in entries)

    if command == "link":
        add(".github", GITHUB_IGNORE_ENTRIES)
        if manifest.get("cursor"):
            add(".cursor/rules", ["*.mdc"])
    if claude_enabled(manifest):
        if not handwritten_claude_md(project_dir, manifest):
            add("", ["CLAUDE.md"])
        if command == "link":
            try:
                add(".claude", claude_gitignore_entries(manifest, config))
            except ValueError:
                pass
    try:
        if codex_enabled(manifest, config):
            add(".codex", CODEX_IGNORE_FILES)
            add(".codex", [f"agents/{name}" for name in codex_agent_filenames(manifest, config)])   # `build_codex` also runs in `instructions`
            add(".agents", [f"skills/{name}" for name in project_skills(manifest, config)])
    except ValueError:
        pass
    return planned


def codex_role_settings(manifest: dict, config: dict, source_name: str, defaults: dict | None = None) -> dict:
    """Codex settings of the role `source_name`: the defaults of `codex.yaml`, the overrides under an old name of the role, then its own."""
    defaults = codex_defaults(config) if defaults is None else defaults
    local = manifest.get("codex") if isinstance(manifest.get("codex"), dict) else {}
    overrides = local.get("agent_overrides", {})
    old_names = [old for old, new in RENAMED_ROLE_ALIASES.items() if new == source_name]
    return {**defaults.get("agents", {}).get(source_name, {}),
            **{k: v for old in old_names for k, v in overrides.get(old, {}).items()},
            **overrides.get(source_name, {})}


def codex_agent_filenames(manifest: dict, config: dict) -> list[str]:
    """`<name>.toml` of the Codex roles `link` writes (a role without a mapping or with an invalid name is left out; `build_codex` reports it)."""
    names = []
    roles = resolve_roles(manifest, config)
    defaults = codex_defaults(config) if roles else {}   # merged once for all the roles, as `build_codex` does
    for source_name in roles:
        try:
            name = codex_role_settings(manifest, config, source_name, defaults).get("name", "")
        except (AttributeError, TypeError):
            continue
        if isinstance(name, str) and re.fullmatch(r"[a-z][a-z0-9_]*", name) and name + ".toml" not in names:
            names.append(name + ".toml")
    return names


def generated_file_rels(project_dir: Path, manifest: dict, config: dict, command: str = "link") -> list[str]:
    """Paths (relative to the project) of the roles, Codex roles, skills (three hosts) and Cursor skill rules the command writes: their git state is
    asked once with the text files (F4b). `instructions` runs `build_codex` only (Codex skills and roles)."""
    rels = []
    try:
        skills = project_skills(manifest, config)
    except ValueError:
        skills = []
    if command == "link":
        rels += [f".github/skills/{name}" for name in skills]
        if claude_enabled(manifest):
            try:
                rels += [f".claude/agents/{role}.md" for role in resolve_roles(manifest, config)]
            except ValueError:
                pass   # a broken codex.yaml is reported by the writers, not by the read of the git state
            rels += [f".claude/skills/{name}" for name in skills]
    try:
        if codex_enabled(manifest, config):
            rels += [f".agents/skills/{name}" for name in skills]
            rels += [f".codex/agents/{filename}" for filename in codex_agent_filenames(manifest, config)]
    except ValueError:
        pass
    cursor = manifest.get("cursor")
    if command == "link" and cursor and (cursor.get("skills", True) if isinstance(cursor, dict) else True):
        rels += [f".cursor/rules/{name}.mdc" for name in skills]
    return rels


def layerset_of_language(config, language):
    """The set of a file "to git" for the manifest key `language`, one per language and run (`prepare_file_state` drops the cache): it is the
    same for every file of the project, so it is built (and its core-en checked) once for `state_independent` and `file_set`."""
    project_set = config_layers(config)
    cache = config.setdefault(FILESET_KEY, {}) if isinstance(config, dict) else {}
    chosen = cache.get(("layerset", language))
    if chosen is None:
        chosen, _found = _layers_module().file_layerset(project_set, language)
        cache[("layerset", language)] = chosen
    return chosen


def state_independent(manifest, config) -> bool:
    """True when a file "to git" gets the very same set as a local one (the set of the machine), so its git state cannot change the output."""
    derived = layerset_of_language(config, manifest_language_key(manifest))
    return tuple(derived.ids) == tuple(config_layers(config).ids)


def prepare_file_state(project_dir: Path, manifest: dict, config: dict, command: str = "link", warn: bool = True) -> None:
    """Git state of the generated text files, asked once before the first write of `link` or `instructions` (Z4, W9); warns when a
    manifest `en` cannot get its translation layer (K6, K16). `config` is the config of the project (`with_layers`)."""
    config.pop(FILESET_KEY, None)
    if state_independent(manifest, config):
        config.pop(FILESTATE_KEY, None)   # no file can depend on its git state, so git is not asked (F4A-8)
    else:
        state = filestate.ProjectFileState(project_dir, planned_gitignore(project_dir, manifest, config, command))
        state.prepare(list(TEXT_FILE_RELS) + generated_file_rels(project_dir, manifest, config, command))
        config[FILESTATE_KEY] = state
    if warn and manifest_language_key(manifest) == "en":
        from . import translations
        for item in translations.manifest_language_findings(config_layers(config), "en"):
            print(f"[warn] {project_dir}: {item['message']}")


def file_set(project_dir: Path, manifest: dict, config: dict, rel: str, local: bool = False) -> FileSet:
    """Set of layers of the generated text file `rel` (Z4, Q3 A, L2 A): a local file (ignored, outside git, or `local`) gets the set of the
    machine; a file "to git" (tracked, untracked, state unknown) gets the set of the rule shaped by the manifest key `language`
    (no key: the set of the rule, as before)."""
    cache = config.setdefault(FILESET_KEY, {}) if isinstance(config, dict) else {}
    found = cache.get((rel, local))
    if found is not None:
        return found
    project_set = config_layers(config)
    if local:
        state = filestate.IGNORED
    elif config.get(FILESTATE_KEY) is None and state_independent(manifest, config):
        state = filestate.UNKNOWN   # the output does not depend on the state: git is not asked (F4A-8)
    else:
        states = config.get(FILESTATE_KEY)
        if states is None or states.project_dir != Path(project_dir):
            states = filestate.ProjectFileState(project_dir)
            config[FILESTATE_KEY] = states
        state = states.state(rel)
    language = None
    if state in filestate.LOCAL:
        chosen, dropped = project_set, ()
    elif state_independent(manifest, config):
        chosen, dropped, language = project_set, (), manifest_language_key(manifest)
    else:
        language = manifest_language_key(manifest)
        chosen = layerset_of_language(config, language)
        dropped = [item for item in _layers_module().rule_layers(project_set) if item.id not in chosen.ids]
        dropped = [item.id for item in dropped]
    result = FileSet(chosen, project_set, state, language, dropped)
    cache[(rel, local)] = result
    return result


def generated_text(project_dir: Path, manifest: dict, config: dict, rel: str, render, header: str = "", local: bool = False, writable=None):
    """`(text, keep)` of the generated text file `rel`: `render(layerset, quiet)` returns its body (None = nothing to write). `keep` (R4): the
    file is not tracked, its state may flip between runs, and it is byte for byte the output of the other set (the machine's), so it is not
    rewritten. A tracked file that changes because the manifest key `pl` takes a translation layer out of its set changes once and is announced
    (O3 A)."""
    fs = file_set(project_dir, manifest, config, rel, local)
    body = render(fs.layerset, False)
    if body is None:
        return None, False
    text = header + body
    target = project_dir / rel
    try:
        current = _normalized_bytes(target.read_bytes()) if target.is_file() else None
    except OSError:
        current = None
    wanted = _normalized_bytes(text.encode("utf-8"))
    if current is None or current == wanted:
        return text, False
    if fs.state in (filestate.UNTRACKED, filestate.UNKNOWN) and fs.layerset is not fs.project_set:
        other = render(fs.project_set, True)
        if other is not None and current == _normalized_bytes((header + other).encode("utf-8")):
            return text, True
    if fs.to_git and fs.language == "pl" and fs.dropped:
        other = render(fs.project_set, True) if fs.layerset is not fs.project_set else None
        caused = other is not None and current == _normalized_bytes((header + other).encode("utf-8"))
        if caused and (writable is None or writable()):
            print(f"[warn] {target}: the file is in the shared repository, so it is generated for the manifest language 'pl' without the "
                  f"translation layer {', '.join(fs.dropped)}; it changes once now, check it with `git diff`")
    return text, False


SAFE_SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def safe_skill_name(name) -> bool:
    """Same rule as `skillsync_workflow/common.py:expand_project_skills` (parity)."""
    return isinstance(name, str) and bool(SAFE_SKILL_NAME.fullmatch(name)) and ".." not in name


def available_skills(source) -> list[str]:
    """Skills = directories with `SKILL.md` (as `common.expand_project_skills`): union across a LayerSet,
    or the entries of a `skills` directory (`Path`: `expand_skills` without the workflow package)."""
    if isinstance(source, (str, Path)):
        skills_root = Path(source)
        if not skills_root.exists():
            return []
        return sorted([p.name for p in skills_root.iterdir() if p.is_dir()])
    return source.skill_names(require_skill_md=True)


def expand_skills(specs: list[str], source, tags: dict, manifest: dict | None = None) -> list[str]:
    """Expanded skill list (mirror of `skillsync_workflow/common.py:expand_project_skills`).

    `source`: LayerSet or the `skills` directory of one library (`Path`, wrapped by `as_layerset` as a
    one-layer LayerSet without K12 checks; without the workflow package only directory names are read)."""
    try:
        from skillsync_workflow.common import resolve_profile_skills
        from skillsync_workflow.project_context import as_layerset
    except ModuleNotFoundError as error:
        if error.name not in ("skillsync_workflow", "skillsync_workflow.common", "skillsync_workflow.project_context"):
            raise
        if manifest is not None and manifest.get("workflow", {}).get("skill_profiles", {}).get("selected"):
            raise ValueError("Skill profiles require the skillsync_workflow package") from None
        available = available_skills(source)
    else:
        library = as_layerset(Path(source).parent if isinstance(source, (str, Path)) else source)
        if manifest is not None:
            specs = list(specs) + resolve_profile_skills(manifest, library)
        available = available_skills(library)
    expanded = []
    seen = set()

    def add_skill(name: str) -> None:
        # Same check and message as skillsync_workflow/common.py:expand_project_skills (parity).
        if not safe_skill_name(name):
            raise ValueError(f"Unsafe skill name: {name}")
        if name == LEGACY_WORKFLOW_SKILL and WORKFLOW_SKILL in available:
            name = WORKFLOW_SKILL
        if name in REMOVED_SKILL_ALIASES and REMOVED_SKILL_ALIASES[name] in available:
            name = REMOVED_SKILL_ALIASES[name]
        name = conditional_skill_alias(name, available)  # `status-board` -> `dashboard` only without an old layer
        if name not in seen:
            seen.add(name)
            expanded.append(name)

    for spec in specs:
        if spec.startswith("@"):
            tag_name = spec[1:]
            for tag_skill in tags.get(tag_name, []):
                add_skill(tag_skill)
            continue
        if "*" in spec or "?" in spec:
            for match in available:
                if safe_skill_name(match) and fnmatch.fnmatch(match, spec):  # unsafe directory names: skipped
                    add_skill(match)
            continue
        add_skill(spec)

    if WORKFLOW_SKILL in seen or LEGACY_WORKFLOW_SKILL in seen:
        for name in WORKFLOW_COMPANIONS:
            if name in available:
                add_skill(name)

    return expanded


def read_user_text(path: Path) -> str:
    """Text of a user's file without newline translation (CRLF stays CRLF, so it can be written back byte for byte)."""
    return path.read_bytes().decode("utf-8")


def json_file_text(data, like: str = "") -> str:
    """JSON text for a user's file in the line ending of `like` (its previous content); LF for a new file."""
    text = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    return text.replace("\n", detect_eol(like)) if like else text


def add_gitignore_entries(gitignore_path: Path, entries: list[str], dry_run: bool = False) -> bool:
    """Append the missing `entries` to a .gitignore without touching the existing bytes.

    The existing content (also mixed CRLF/LF, a missing final newline, non-UTF-8 bytes) stays byte for byte;
    the new lines use the line ending of the file's last line (LF for an empty or new file). Returns True when
    the file would change (or was changed)."""
    raw = gitignore_path.read_bytes() if gitignore_path.exists() else b""
    updated = append_missing_lines(raw.decode("utf-8", errors="surrogateescape"), entries)
    if updated is None:
        return False
    boundary.check(gitignore_path)
    if dry_run:
        print(f"[dry-run] Would update: {gitignore_path}")
        return True
    boundary.make_dirs(gitignore_path.parent)
    boundary.write_bytes(gitignore_path, updated.encode("utf-8", errors="surrogateescape"))
    return True


def ensure_gitignore(github_dir: Path, dry_run: bool = False) -> None:
    entries = list(GITHUB_IGNORE_ENTRIES)
    if not is_tracked(github_dir / ".skillsync.yaml"):   # a manifest tracked by git is not ignored (D5 B1); an existing entry stays
        entries.append(".skillsync.yaml")
    add_gitignore_entries(github_dir / ".gitignore", entries, dry_run)


def apply_variables(content: str, manifest: dict, config: dict) -> str:
    variables = {}
    variables.update(config.get("variables", {}))
    variables.update((manifest.get("instructions") or {}).get("variables", {}))
    for key, value in variables.items():
        content = content.replace(f"{{{{ {key} }}}}", str(value))
        content = content.replace(f"{{{{{key}}}}}", str(value))
    return content


def compose_base(layerset, text: str) -> str:
    """`_base` of the core plus `instructions/_base.d/*.md` of the active layers, each in its
    `SKILLSYNC:FRAGMENT` markers: `00-`..`09-` before the core text, the rest after it, all before
    `SKILLSYNC:BASE-END`. Without fragments the text is returned unchanged."""
    fragments = layerset.base_fragments()
    if not fragments:
        return text
    layers = _layers_module()
    blocks = {"pre": [], "post": []}
    for fragment in fragments:
        blocks[fragment["position"]].append(
            layers.fragment_block(fragment["layer"], fragment["name"], fragment["path"].read_text(encoding="utf-8")))
    pre = "\n".join(blocks["pre"])
    post = "\n".join(blocks["post"])
    if post and BASE_PREAMBLE_END_MARKER in text:
        before, after = text.split(BASE_PREAMBLE_END_MARKER, 1)
        text = before.rstrip("\n") + "\n\n" + post + "\n" + BASE_PREAMBLE_END_MARKER + after
    elif post:
        text = text.rstrip("\n") + "\n\n" + post
    return (pre + "\n" + text) if pre else text


def read_instruction(layerset, name: str) -> str | None:
    """Text of `instructions/<name>.md` resolved per file across layers (later wins); `_base` only from
    the core, composed with the `_base.d` fragments. None when no layer has it."""
    found = layerset.resolve(f"instructions/{name}.md")
    if found is None:
        return None
    text = found[1].read_text(encoding="utf-8")
    return compose_base(layerset, text) if name == "_base" else text


def missing_instruction(layerset, name: str) -> str:
    return f"instructions/{name}.md (layers: {', '.join(layerset.ids) or 'none'})"


def instructions_text(manifest: dict, config: dict, layerset, quiet: bool) -> str | None:
    """Text of `.github/copilot-instructions.md` built from `layerset` (`link` and `push`); None without any part."""
    instructions = manifest.get("instructions") or {}
    parts = []
    for name in list(instructions.get("merge") or []) + [instructions.get("template")]:
        text = read_instruction(layerset, name)
        if text is None:
            if not quiet:
                print(f"[warn] Missing instructions template: {missing_instruction(layerset, name)}")
            continue
        parts.append(text)
    if not parts:
        return None
    return apply_variables("\n\n".join(parts).rstrip() + "\n", manifest, config)


def build_instructions(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    instructions = manifest.get("instructions") or {}
    template_name = instructions.get("template")
    if not template_name:
        return

    def render(layerset, quiet):
        return instructions_text(manifest, config, layerset, quiet)

    content, keep = generated_text(project_dir, manifest, config, ".github/copilot-instructions.md", render)
    if content is None or keep:
        return

    target = project_dir / ".github" / "copilot-instructions.md"
    boundary.check(target)
    if dry_run:
        print(f"[dry-run] Would write: {target}")
        return
    boundary.write_text(target, content)


def claude_enabled(manifest: dict) -> bool:
    return claude_manifest.enabled(manifest)


def ensure_root_gitignore(project_dir: Path, dry_run: bool = False, entry: str = "CLAUDE.md") -> None:
    add_gitignore_entries(project_dir / ".gitignore", [entry], dry_run)


def handwritten_claude_md(project_dir: Path, manifest: dict) -> bool:
    """A CLAUDE.md without the generator header in a project without a template is the user's own file."""
    target = project_dir / "CLAUDE.md"
    return (not (manifest.get("instructions") or {}).get("template") and target.exists()
            and not target.read_text(encoding="utf-8").startswith(CLAUDE_MD_HEADER))


def claude_md_content(project_dir: Path, manifest: dict, config: dict, quiet: bool = False,
                      ignore_handwritten: bool = False, rel: str = "CLAUDE.md", layerset=None) -> str | None:
    """Body of the generated CLAUDE.md (without header), or None when nothing is generated
    (also handwritten CLAUDE.md, unless `ignore_handwritten`). `layerset`: the set of the file (Z4); without it the set of `rel`
    (`AGENTS.md` is written only when ignored, so it is always local)."""
    instructions = manifest.get("instructions") or {}
    template_name = instructions.get("template")
    if layerset is None:
        layerset = file_set(project_dir, manifest, config, rel, local=rel == "AGENTS.md").layerset
    merge_list = list(instructions.get("merge") or [])
    if not template_name and not merge_list and has_feature(manifest, config):
        merge_list = ["_base"]
    names = merge_list + ([template_name] if template_name else [])
    if not names:
        return None

    target = project_dir / "CLAUDE.md"
    if not ignore_handwritten and handwritten_claude_md(project_dir, manifest):
        if not quiet:
            print(f"[warn] Skipping handwritten instructions: {target}")
        return None

    parts = []
    for name in names:
        text = read_instruction(layerset, name)
        if text is None:
            if not quiet:
                print(f"[warn] Missing instructions template: {missing_instruction(layerset, name)}")
            continue
        parts.append(text)

    if not parts:
        return None

    content = apply_variables("\n\n".join(parts).rstrip() + "\n", manifest, config)

    if not template_name and (project_dir / ".github" / "copilot-instructions.md").exists():
        content += "\n## Project instructions\n\nRead `.github/copilot-instructions.md` for project-specific conventions.\n"
    return content


def build_claude_md(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False, mode: str = "inline") -> None:
    # Same source of truth as copilot-instructions.md (instructions.merge + .template);
    # this just renders it to CLAUDE.md at the project root with the Claude Code
    # boilerplate header prepended, so every skillsync-linked project gets a
    # Claude Code–aware CLAUDE.md for free, created if missing. In `agents` mode the
    # body lives in AGENTS.md and CLAUDE.md only imports it.
    if not claude_enabled(manifest):
        return
    target = project_dir / "CLAUDE.md"
    if mode == "agents":
        if claude_md_content(project_dir, manifest, config, rel="AGENTS.md") is None:
            return
        text, keep = CLAUDE_MD_HEADER + CLAUDE_IMPORT, False
    else:
        text, keep = generated_text(project_dir, manifest, config, "CLAUDE.md",
                                    lambda layerset, quiet: claude_md_content(project_dir, manifest, config, quiet=quiet, layerset=layerset),
                                    header=CLAUDE_MD_HEADER)
        if text is None:
            return
    boundary.check(target)
    if keep:
        ensure_root_gitignore(project_dir, dry_run=dry_run)
        return
    if dry_run:
        print(f"[dry-run] Would write: {target}")
        ensure_root_gitignore(project_dir, dry_run=dry_run)
        return
    boundary.write_text(target, text)
    ensure_root_gitignore(project_dir, dry_run=dry_run)


def project_skills(manifest: dict, config: dict) -> list[str]:
    return expand_skills(manifest.get("skills", []), config_layers(config), config.get("tags", {}), manifest)


def has_feature(manifest: dict, config: dict) -> bool:
    expanded = project_skills(manifest, config)
    return WORKFLOW_SKILL in expanded or LEGACY_WORKFLOW_SKILL in expanded


def codex_defaults(config: dict) -> dict:
    """`codex.yaml` merged across the layers (maps deep, `exclude_skills` = union)."""
    data = config_layers(config).merged_file("codex.yaml").data
    return data if isinstance(data, dict) else {}


def resolve_roles(manifest: dict, config: dict) -> list[str]:
    """Same roster for Claude and Codex: explicit `agents:` wins; feature defaults to all roles."""
    if "agents" in manifest:
        roles = []
        for name in manifest.get("agents") or []:
            name = RENAMED_ROLE_ALIASES.get(name, name)
            if name not in roles:
                roles.append(name)
        return roles
    if not has_feature(manifest, config):
        return []
    agents = codex_defaults(config).get("agents", {})
    return list(agents) if isinstance(agents, dict) else []


def codex_enabled(manifest: dict, config: dict) -> bool:
    value = manifest.get("codex")
    if value is False or isinstance(value, dict) and value.get("enabled") is False:
        return False
    return has_feature(manifest, config) or value is True or isinstance(value, dict)


def write_managed_text(path: Path, content: str, state: dict, key: str, dry_run: bool = False) -> bool:
    """Derived files only: local edits are never pushed back as source or overwritten."""
    boundary.check(path)   # a link out of the project is refused (exit 1); a link inside it is preserved as before
    if path.is_symlink() or path.exists() and (key not in state or tree_hash(path) != state[key]):
        print(f"[conflict] Preserving local file: {path}; edit library sources to regenerate")
        return False
    if path.exists() and path.read_text(encoding="utf-8") == content:
        return True
    if dry_run:
        print(f"[dry-run] Would generate: {path}")
        return True
    boundary.make_dirs(path.parent)
    boundary.write_text(path, content)
    state[key] = tree_hash(path)
    return True


def replace_managed_block(original: str, start: str, end: str, body: str, nl: str = "\n") -> str:
    """Replace or append the managed block. Text outside the block stays as it is; the lines the function adds
    use `nl` (the caller passes the file's line ending, `body` is converted to it)."""
    if original.count(start) != original.count(end) or original.count(start) > 1:
        raise ValueError("Malformed skillsync markers")
    body = body.replace("\r\n", "\n").replace("\n", nl)
    block = start + nl + body.rstrip() + nl + end if body else ""
    if start in original:
        before, rest = original.split(start, 1)
        middle, after = rest.split(end, 1)
        return before + block + after
    return original + (nl if original and not original.endswith("\n") else "") + (nl if original else "") + block + (nl if block else "")


def update_codex_entrypoint(project_dir: Path, enabled: bool, dry_run: bool = False) -> None:
    target = project_dir / "AGENTS.md"
    if target.is_symlink():
        print(f"[warn] Symlinked AGENTS.md left intact; include .codex/skillsync-instructions.md manually: {target}")
        return
    original = read_user_text(target) if target.exists() else ""
    body = ("## Skillsync: Codex\n\n"
            "Read `.codex/skillsync-instructions.md` before working in this project.\n"
            "For an implementation using `$feature`, read `.agents/skills/feature/SKILL.md`\n"
            "and its Codex adapter. Delegate the planned roles to native subagents from\n"
            "`.codex/agents/`; do not start this pipeline for questions or audits.\n"
            "Shared sources are in the skillsync library; do not edit generated TOML files.") if enabled else ""
    if not enabled and "<!-- SKILLSYNC:CODEX-BEGIN -->" not in original:
        return
    try:
        content = replace_managed_block(original, "<!-- SKILLSYNC:CODEX-BEGIN -->", "<!-- SKILLSYNC:CODEX-END -->", body,
                                        detect_eol(original))
    except ValueError as exc:
        print(f"[warn] {target}: {exc}")
        return
    if content == original:
        return
    backup = target.with_name("AGENTS.md.skillsync-backup")
    boundary.check(target)
    if original and not backup.exists():
        boundary.check(backup)
    if dry_run:
        print(f"[dry-run] Would update Codex entrypoint: {target}")
        return
    if original:
        if not backup.exists():
            boundary.write_text(backup, original)
        ensure_root_gitignore(project_dir, entry=backup.name)
    boundary.write_text(target, content)
    if not original:
        ensure_root_gitignore(project_dir, entry="AGENTS.md")


def instructions_entrypoint(manifest: dict, config: dict) -> str:
    """`instructions.entrypoint` from the manifest, else `entrypoint` from the machine config, else `inline`."""
    value = (manifest.get("instructions") or {}).get("entrypoint")
    if value is None:
        value = config.get("entrypoint")
    if value is None:
        return "inline"
    if value not in ENTRYPOINT_MODES:
        print(f"[warn] Unknown instructions entrypoint {value!r}; using inline (allowed: {', '.join(ENTRYPOINT_MODES)})")
        return "inline"
    return value


def only_generator_block(text: str) -> bool:
    if text.count(AGENTS_BEGIN) != 1 or text.count(AGENTS_END) != 1 or text.index(AGENTS_BEGIN) > text.index(AGENTS_END):
        return not text.strip()
    before, rest = text.split(AGENTS_BEGIN, 1)
    return not (before + rest.split(AGENTS_END, 1)[1]).strip()


def agents_md_shareable(project_dir: Path, text: str) -> bool:
    """False when filling AGENTS.md could publish private instructions: inside git and not ignored,
    or outside git with own content. Any git failure counts as "not ignored"."""
    def git(*args: str) -> subprocess.CompletedProcess | None:
        try:
            return subprocess.run(["git", "-C", str(project_dir), *args], capture_output=True, text=True, timeout=10,
                                  env={**os.environ, "LC_ALL": "C"})
        except (OSError, subprocess.SubprocessError):
            return None
    inside = git("rev-parse", "--is-inside-work-tree")
    if inside is None:
        return False
    if inside.returncode != 0:
        # Only a plain "not a git repository" means outside git; other git errors count as "not ignored".
        return "not a git repository" in (inside.stderr or "").lower() and only_generator_block(text)
    ignored = git("check-ignore", "-q", "--", "AGENTS.md")
    return ignored is not None and ignored.returncode == 0


def write_agents_block(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> str:
    """`agents` mode: write the instruction body once into the AGENTS.md block. Returns the effective mode;
    `inline` (also on fallback) means the generator keeps today's three files."""
    if instructions_entrypoint(manifest, config) != "agents":
        return "inline"
    codex = codex_enabled(manifest, config)
    claude_imports = claude_enabled(manifest) and not handwritten_claude_md(project_dir, manifest)
    if not (claude_imports or codex):
        return "inline"
    # Warnings come from build_claude_md when Claude renders; otherwise from here.
    content = claude_md_content(project_dir, manifest, config, quiet=claude_imports, ignore_handwritten=True, rel="AGENTS.md")
    if content is None:
        return "inline"
    target = project_dir / "AGENTS.md"
    if target.is_symlink():
        print(f"[warn] Symlinked AGENTS.md left intact; instructions stay in CLAUDE.md: {target}")
        return "inline"
    original = read_user_text(target) if target.exists() else ""
    if target.exists() and not agents_md_shareable(project_dir, original):
        print(f"[warn] AGENTS.md is shared (not ignored by git or has own content); instructions stay in CLAUDE.md: {target}")
        return "inline"
    body = content.rstrip() + ("\n\n" + CODEX_NOTE_BEGIN + "\n" + CODEX_NOTE + "\n" + CODEX_NOTE_END if codex else "")
    try:
        updated = replace_managed_block(original, AGENTS_BEGIN, AGENTS_END, body, detect_eol(original))
    except ValueError as exc:
        print(f"[warn] {target}: {exc}; instructions stay in CLAUDE.md")
        return "inline"
    if updated == original:
        return "agents"
    backup = target.with_name("AGENTS.md.skillsync-backup")
    keep_backup = bool(original) and not only_generator_block(original)
    boundary.check(target)
    if keep_backup and not backup.exists():
        boundary.check(backup)
    if dry_run:
        print(f"[dry-run] Would write instructions block: {target}")
        return "agents"
    if keep_backup:
        if not backup.exists():
            boundary.write_text(backup, original)
        ensure_root_gitignore(project_dir, entry=backup.name)
    boundary.write_text(target, updated)
    if not original:
        ensure_root_gitignore(project_dir, entry="AGENTS.md")
    return "agents"


def update_codex_config(project_dir: Path, limit: int, enabled: bool, dry_run: bool = False) -> None:
    target = project_dir / ".codex" / "config.toml"
    if target.is_symlink():
        boundary.check(target)   # a link out of the project: refused (exit 1); a link inside it stays as before
        print(f"[warn] Not modifying symlinked Codex config: {target}")
        return
    original = read_user_text(target) if target.exists() else ""
    nl = detect_eol(original)
    start, end = "# SKILLSYNC:AGENTS-BEGIN", "# SKILLSYNC:AGENTS-END"
    if not enabled and start not in original:
        return
    try:
        tomllib.loads(original)
        stripped = replace_managed_block(original, start, end, "", nl) if start in original else original
        data = tomllib.loads(stripped)
        agents = data.get("agents", {})
        lines = []
        if enabled:
            if "enabled" not in agents:
                lines.append("enabled = true")
            elif not agents["enabled"]:
                print(f"[warn] Native Codex agents disabled by local config: {target}")
            if "max_concurrent_threads_per_session" not in agents and "max_threads" not in agents:
                lines.append(f"max_concurrent_threads_per_session = {limit}")
        if start in original:
            content = replace_managed_block(original, start, end, "\n".join(lines), nl)
        elif lines:
            block = start + nl + nl.join(lines) + nl + end + nl
            table = re.search(r"(?m)^\s*\[agents\][ \t]*(?:#[^\r\n]*)?\r?\n", original)
            if table:
                content = original[:table.end()] + block + original[table.end():]
            elif "agents" in data:
                print(f"[warn] Nonstandard agents table, configure manually: {target}")
                return
            else:
                gap = (nl if original and not original.endswith("\n") else "") + (nl if original.strip() else "")
                content = original + gap + "[agents]" + nl + block
        else:
            content = stripped
        tomllib.loads(content)
    except (ValueError, TypeError) as exc:
        print(f"[warn] Invalid Codex config or markers, preserving {target}: {exc}")
        return
    if content == original:
        return
    backup = target.with_name("config.toml.skillsync-backup")
    boundary.check(target)
    if original and not backup.exists():
        boundary.check(backup)
    if dry_run:
        print(f"[dry-run] Would update native Codex settings: {target}")
        return
    boundary.make_dirs(target.parent)
    if original and not backup.exists():
        boundary.write_text(backup, original)
    boundary.write_text(target, content)


def build_codex(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False, mode: str = "inline") -> None:
    enabled = codex_enabled(manifest, config)
    layerset = config_layers(config)
    roots = managed_roots(layerset)
    defaults = codex_defaults(config)
    if enabled and not defaults:
        print(f"[warn] Missing native Codex defaults: codex.yaml (layers: {', '.join(layerset.ids) or 'none'})")
        return
    local = manifest.get("codex") if isinstance(manifest.get("codex"), dict) else {}
    limit = local.get("max_concurrent_threads_per_session", defaults.get("max_concurrent_threads_per_session", 3))
    if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
        raise ValueError("codex.max_concurrent_threads_per_session must be a positive integer")
    state = load_state(project_dir)
    method = (manifest.get("sync") or {}).get("method", "symlink")
    skills = project_skills(manifest, config) if enabled else []
    excluded = (defaults.get("exclude_skills") or []) + (local.get("exclude_skills") or [])
    skills = [name for name in skills if name not in excluded]
    skill_target = project_dir / ".agents" / "skills"
    with boundary.step():
        prune_managed(skill_target, "codex-skill", set(skills), roots, state, dry_run)
    for name in skills:
        dest = skill_target / name
        src = file_skill_source(project_dir, manifest, config, f".agents/skills/{name}", name, method, dry_run)
        if src is None:
            print(f"[warn] Missing skill: skills/{name} (layers: {', '.join(layerset.ids) or 'none'})")
            continue
        if boundary.is_link(dest) and not is_library_symlink(dest, roots):   # also a junction (Windows), never replaced here
            print(f"[conflict] Preserving external skill symlink: {dest}")
            continue
        with boundary.step():
            place(src, dest, method, state, f"codex-skill:{name}", False, dry_run)
    wanted = set()
    for source_name in (resolve_roles(manifest, config) if enabled else []):
        settings = codex_role_settings(manifest, config, source_name, defaults)
        if not settings:
            print(f"[warn] No Codex mapping for role: {source_name}")
            continue
        name = settings.get("name", "")
        if not re.fullmatch(r"[a-z][a-z0-9_]*", name) or Path(source_name).name != source_name:
            raise ValueError(f"Invalid Codex role name: {source_name} -> {name}")
        filename = name + ".toml"
        if filename in wanted:
            raise ValueError(f"Duplicate Codex role name: {name}")
        wanted.add(filename)
        found = file_set(project_dir, manifest, config, f".codex/agents/{filename}").layerset.resolve(f"agents/{source_name}.md")   # Z4: the set of this file
        if found is None:
            print(f"[warn] Missing shared role: agents/{source_name}.md (layers: {', '.join(layerset.ids) or 'none'})")
            continue
        source = found[1]
        parts = source.read_text(encoding="utf-8").split("---", 2)
        if len(parts) != 3 or parts[0].strip():
            raise ValueError(f"Missing role YAML frontmatter: {source}")
        metadata, body = parse_yaml(parts[1]), parts[2].strip()
        settings["description"] = metadata["description"]
        settings["developer_instructions"] = body
        allowed = {"name", "description", "developer_instructions", "model", "model_reasoning_effort", "sandbox_mode"}
        if set(settings) - allowed or not all(isinstance(value, str) for value in settings.values()):
            raise ValueError(f"Unsupported Codex settings for {source_name}")
        content = "# Generated by skillsync from shared agents/*.md and codex.yaml.\n"
        content += "\n".join(f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in settings.items()) + "\n"
        tomllib.loads(content)
        with boundary.step():
            write_managed_text(project_dir / ".codex" / "agents" / filename, content, state, f"codex-agent:{filename}", dry_run)
    with boundary.step():
        prune_managed(project_dir / ".codex" / "agents", "codex-agent", wanted, roots, state, dry_run)
    instruction_path = project_dir / ".codex" / "skillsync-instructions.md"
    instruction_key = "codex-instructions:skillsync-instructions.md"
    if enabled and mode == "agents":
        # The body lives in the AGENTS.md block; drop the managed copy, keep a locally edited one.
        if instruction_path.is_file() and not instruction_path.is_symlink():
            if instruction_key in state and tree_hash(instruction_path) == state[instruction_key]:
                boundary.check(instruction_path, "removal")
                if not dry_run:
                    boundary.remove(instruction_path)
                    state.pop(instruction_key)
            else:
                print(f"[warn] Keeping locally edited {instruction_path}; instructions now live in AGENTS.md")
    elif enabled:
        instructions = manifest.get("instructions") or {}
        names = list(instructions.get("merge") or ["_base"])
        if instructions.get("template"):
            names.append(instructions["template"])

        def render(file_layers, quiet):
            parts = []
            for name in dict.fromkeys(names):
                text = read_instruction(file_layers, name)
                if text is not None:
                    parts.append(text)
                elif not quiet:
                    print(f"[warn] Missing instructions template: {missing_instruction(file_layers, name)}")
            if not instructions.get("template") and (project_dir / ".github" / "copilot-instructions.md").exists():
                parts.append("Read `.github/copilot-instructions.md` for project-specific instructions.\n")
            return apply_variables("\n\n".join(parts).rstrip() + "\n", manifest, config)

        content, keep = generated_text(project_dir, manifest, config, ".codex/skillsync-instructions.md", render,
                                      writable=lambda: not (instruction_path.is_symlink() or instruction_path.exists() and (
                                          instruction_key not in state or tree_hash(instruction_path) != state[instruction_key])))
        if not keep:
            with boundary.step():
                write_managed_text(instruction_path, content, state, instruction_key, dry_run)
    elif instruction_key in state and instruction_path.is_file() and not instruction_path.is_symlink() and tree_hash(instruction_path) == state[instruction_key]:
        boundary.check(instruction_path, "removal")
        if not dry_run:
            boundary.remove(instruction_path)
            state.pop(instruction_key)
    with boundary.step():
        update_codex_config(project_dir, limit, enabled, dry_run)
    if mode != "agents":
        with boundary.step():
            update_codex_entrypoint(project_dir, enabled, dry_run)
    if enabled and not dry_run:
        for directory, entries in ((project_dir / ".codex", CODEX_IGNORE_FILES + ["agents/" + name for name in sorted(wanted)]),
                                   (project_dir / ".agents", ["skills/" + name for name in skills])):
            with boundary.step():
                boundary.make_dirs(directory)
                for entry in entries:
                    ensure_root_gitignore(directory, entry=entry)
    save_state(project_dir, state, dry_run)


LINK_TASK_LABEL = "skillsync: link"


_LINK_TAIL = ["link", "${workspaceFolder}"]


def _managed_prefix_len(args: list) -> int | None:
    """Length of the self-command part of args for a task shape generated by skillsync, else None."""
    if not all(isinstance(a, str) for a in args):
        return None
    if args == _LINK_TAIL:
        return 0  # entry shape: command = the skillsync entry itself (name checked by `is_managed_link_task`)
    if len(args) == 3 and args[1:] == _LINK_TAIL and Path(args[0].replace("\\", "/")).name == "skillsync":
        return 1  # old shape: command = python, args = [wrapper, link, folder]
    if len(args) >= 3 and args[-2:] == _LINK_TAIL:
        head = args[:-2]
        if head[-3:] == ["-P", "-m", "skillsync_workflow"]:
            return len(head)
        if head and Path(head[-1].replace("\\", "/")).name == "skillsync":
            return len(head)
    return None


def is_managed_link_task(task: dict) -> bool:
    """True for the shapes `ensure_link_on_open` generates: the current ones (K6) and the legacy one."""
    args = task.get("args")
    if not (task.get("type") == "process" and isinstance(task.get("command"), str) and isinstance(args, list)
            and task.get("runOptions") == {"runOn": "folderOpen"}):
        return False
    prefix = _managed_prefix_len(args)
    if prefix is None:
        return False
    if prefix == 0:  # entry shape: the command must be a skillsync entry
        return Path(task["command"].replace("\\", "/")).name.lower() in ("skillsync", "skillsync.exe")
    return True


def ensure_link_on_open(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    """Bootstrap folder-open sync for feature projects; refresh the script path of our own task, never replace custom tasks."""
    if not has_feature(manifest, config) or not (claude_enabled(manifest) or codex_enabled(manifest, config)):
        return
    if (manifest.get("vscode") or {}).get("link_on_open") is False:
        return

    target = project_dir / ".vscode" / "tasks.json"
    original = read_user_text(target) if target.exists() else ""
    try:
        data = json.loads(strip_jsonc(original)) if original else {"version": "2.0.0", "tasks": []}
    except json.JSONDecodeError:
        print(f"[warn] Invalid tasks JSONC, not overwriting: {target}")
        return
    if not isinstance(data, dict) or not isinstance(data.get("tasks", []), list):
        print(f"[warn] Invalid task structure, not overwriting: {target}")
        return
    tasks = data.get("tasks", [])
    from skillsync_workflow.selfcmd import link_task_argv
    argv = link_task_argv()
    existing = [task for task in tasks if isinstance(task, dict) and task.get("label") == LINK_TASK_LABEL]
    if existing:
        # Only the task shape generated by skillsync is refreshed; anything else is the user's own.
        managed = next((task for task in existing if is_managed_link_task(task)), None)
        if managed is None:
            return
        prefix = _managed_prefix_len(managed["args"])
        if managed["command"] == argv[0] and managed["args"][:prefix] == argv[1:]:
            return
        managed["command"] = argv[0]
        managed["args"] = argv[1:] + managed["args"][prefix:]
        message = f"[update] Refreshed folder-open sync path: {target}"
        dry_message = f"[dry-run] Would refresh folder-open sync path: {target}"
    else:
        tasks.append({
            "label": LINK_TASK_LABEL,
            "type": "process",
            "command": argv[0],
            "args": argv[1:] + _LINK_TAIL,
            "runOptions": {"runOn": "folderOpen"},
            "presentation": {"reveal": "silent", "panel": "shared"},
            "problemMatcher": [],
        })
        message = f"[update] Added folder-open sync: {target}"
        dry_message = f"[dry-run] Would add folder-open sync: {target}"
    data["tasks"] = tasks
    backup = target.with_name("tasks.json.skillsync-backup")
    boundary.check(target)
    if original:
        boundary.check(backup)
    if dry_run:
        print(dry_message)
        return
    boundary.make_dirs(target.parent)
    if original:
        boundary.write_text(backup, original)
    boundary.write_text(target, json_file_text(data, original))
    print(message)


def ensure_cursor_gitignore(cursor_rules_dir: Path, dry_run: bool = False) -> None:
    add_gitignore_entries(cursor_rules_dir / ".gitignore", ["*.mdc"], dry_run)


def _cursor_text(layerset, template: str, manifest: dict, config: dict) -> str | None:
    text = read_instruction(layerset, template)
    return None if text is None else apply_variables(text, manifest, config)


def build_cursor_rules(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    cursor_config = manifest.get("cursor") or {}
    if not cursor_config:
        return

    layerset = config_layers(config)
    cursor_rules_dir = project_dir / ".cursor" / "rules"
    boundary.check(cursor_rules_dir)
    if not dry_run:
        boundary.make_dirs(cursor_rules_dir)

    rules_config = cursor_config.get("rules") or {}

    # Generate base.mdc from base template (no merging - standalone file)
    base_template = rules_config.get("base")
    if base_template:
        content, keep = generated_text(project_dir, manifest, config, ".cursor/rules/base.mdc", lambda file_layers, quiet:
                                       _cursor_text(file_layers, base_template, manifest, config))
        if content is not None:
            dest = cursor_rules_dir / "base.mdc"
            with boundary.step():
                boundary.check(dest)
                if keep:
                    pass
                elif dry_run:
                    print(f"[dry-run] Would write: {dest}")
                else:
                    boundary.write_text(dest, content)
        else:
            print(f"[warn] Missing cursor base template: {missing_instruction(layerset, base_template)}")

    # Generate project.mdc from project template (no merging - standalone file)
    project_template = rules_config.get("project")
    if project_template:
        content, keep = generated_text(project_dir, manifest, config, ".cursor/rules/project.mdc", lambda file_layers, quiet:
                                       _cursor_text(file_layers, project_template, manifest, config))
        if content is not None:
            dest = cursor_rules_dir / "project.mdc"
            with boundary.step():
                boundary.check(dest)
                if keep:
                    pass
                elif dry_run:
                    print(f"[dry-run] Would write: {dest}")
                else:
                    boundary.write_text(dest, content)
        else:
            print(f"[warn] Missing cursor project template: {missing_instruction(layerset, project_template)}")

    # Link skills as .mdc files
    include_skills = cursor_config.get("skills", True)
    if include_skills:
        skills = project_skills(manifest, config)
        method = (manifest.get("sync") or {}).get("method", "symlink")
        probe = []   # whether this process can create symlinks: asked once, only when a copy might be kept

        def copies_only():
            if method == "copy" or symlinks_disabled():
                return True
            if not probe:
                probe.append(symlinks_work())
            return not probe[0]

        # Remove obsolete .mdc skill symlinks
        managed_names = {f"{s}.mdc" for s in skills}
        reserved_names = {"base.mdc", "project.mdc", ".gitignore"}
        if cursor_rules_dir.exists():
            for existing in cursor_rules_dir.iterdir():
                if existing.name in reserved_names:
                    continue
                if existing.suffix == ".mdc" and existing.name not in managed_names:
                    with boundary.step():
                        if boundary.is_link(existing):
                            boundary.check_entry(existing)
                        else:
                            boundary.check(existing, "removal")
                        if dry_run:
                            print(f"[dry-run] Would remove obsolete cursor rule: {existing.name}")
                            continue
                        boundary.remove(existing)
                        print(f"[clean] Removed obsolete cursor rule: {existing.name}")

        for skill in skills:
            found = file_set(project_dir, manifest, config, f".cursor/rules/{skill}.mdc").layerset.resolve(f"skills/{skill}/SKILL.md")   # Z4
            if found is None:
                print(f"[warn] Missing SKILL.md for cursor skill: {skill}")
                continue
            src = found[1]
            dest = cursor_rules_dir / f"{skill}.mdc"
            with boundary.step():
                if dest.exists() or dest.is_symlink():
                    if dest.is_symlink() and dest.resolve() == src.resolve():
                        continue
                    if boundary.is_link(dest):
                        boundary.check_entry(dest)
                    else:
                        boundary.check(dest, "removal")
                    if dry_run:
                        print(f"[dry-run] Would replace: {dest}")
                        continue
                    if (boundary.holds(dest, src.read_bytes()) and os.lstat(dest).st_nlink == 1
                            and not os.path.samefile(src, dest) and copies_only()):   # a hard link is replaced, as before
                        boundary.copy_file(src, dest)   # the same bytes: no write (the time stays), only the mode is put right
                        continue
                    boundary.remove(dest)
                boundary.check_entry(dest, "write")
                if dry_run:
                    print(f"[dry-run] Would create: {dest}")
                    continue
                if method == "copy" or not try_symlink(src, dest):
                    boundary.copy_file(src, dest)

    ensure_cursor_gitignore(cursor_rules_dir, dry_run=dry_run)


_symlink_warned = False


def _normalized_bytes(data: bytes) -> bytes:
    if b"\0" in data[:8000]:
        return data
    return data.replace(b"\r\n", b"\n")


def tree_hash(path: Path) -> str:
    # CRLF/LF-insensitive so autocrlf on Windows does not look like a local edit.
    digest = hashlib.sha256()
    if path.is_file():
        digest.update(_normalized_bytes(path.read_bytes()))
        return digest.hexdigest()
    for file in sorted(p for p in path.rglob("*") if p.is_file()):
        rel = file.relative_to(path)
        if ".git" in rel.parts:
            continue
        digest.update(rel.as_posix().encode("utf-8") + b"\0")
        digest.update(_normalized_bytes(file.read_bytes()) + b"\0")
    return digest.hexdigest()


def files_hash(files: dict) -> str:
    """`tree_hash` of the directory that a copy of `files` ({relative posix path: file}) would give."""
    digest = hashlib.sha256()
    for rel in sorted(files, key=lambda item: Path(item)):
        if ".git" in Path(rel).parts:
            continue
        digest.update(Path(rel).as_posix().encode("utf-8") + b"\0")
        digest.update(_normalized_bytes(Path(files[rel]).read_bytes()) + b"\0")
    return digest.hexdigest()


class Source:
    """What `place` links or copies.

    `link`: symlink target (a layer file, the skill directory of its only layer, or a composite in the
    cache); None = copy only. `files`: {relative path: file} of a directory source, copied per file
    from `layers.layer_files` (never `copytree`/`rglob` over a layer, D73); None for a single file.
    `owners`: {relative path ('' for a single file): owning layer id} recorded in the copy state."""

    def __init__(self, link, files: dict | None = None, owners: dict | None = None):
        self.link = Path(link) if link is not None else None
        self.files = files
        self.owners = dict(owners or {})

    def file_map(self) -> dict:
        """{relative path ('' = the single file itself): source file}."""
        if self.files is None:
            return {"": self.link} if self.link is not None else {}
        return dict(self.files)

    def owner(self, rel: str):
        return self.owners.get(rel)

    @classmethod
    def from_path(cls, path) -> "Source":
        path = Path(path)
        if path.is_dir():
            layers = _layers_module()
            files = {rel: path / rel for rel in layers.layer_files(layers.Layer("source", "core", path))}
            return cls(path, files)
        return cls(path)

    def hash(self) -> str:
        return tree_hash(self.link) if self.files is None else files_hash(self.files)

    def copy_to(self, dest: Path) -> None:
        if dest.exists() or boundary.is_link(dest):
            remove_item(dest)
        boundary.make_dirs(dest.parent)
        if self.files is None:
            boundary.copy_file(self.link, dest)
            return
        boundary.check(dest)
        dest.mkdir()
        for rel, path in sorted(self.files.items()):
            target = dest / rel
            boundary.make_dirs(target.parent)
            boundary.copy_file(path, target)


# Copy-mode state (K4): `files: {"<kind>:<name>[/<rel>]": {"owner": <layer id>, "base": <hash>}}`, one
# entry per copied file (`base` = content hash at copy time, the per-file merge base; None = local edit
# of unknown base after converting a legacy entry). Legacy entries `{"<kind>:<name>": <tree hash>}` are
# converted once when met (`convert_legacy_copy`). Derived files (`codex-agent:*`, `codex-instructions:*`)
# keep `{key: hash}`.
FILES_KEY = "files"
COPY_KINDS = ("github-skill", "claude-skill", "claude-agent", "codex-skill")


def _entry_key(key: str, rel: str) -> str:
    return f"{key}/{rel}" if rel else key


def copy_entries(state: dict, key: str) -> dict:
    """{relative path ('' = single file): entry} of the copy `key` in `state`."""
    entries = {}
    for name, entry in (state.get(FILES_KEY) or {}).items():
        if name == key:
            entries[""] = entry
        elif name.startswith(key + "/"):
            entries[name[len(key) + 1:]] = entry
    return entries


def set_copy_entry(state: dict, key: str, rel: str, owner, base, **extra) -> None:
    state.setdefault(FILES_KEY, {})[_entry_key(key, rel)] = {"owner": owner, "base": base, **extra}


OUTSIDE_SOURCE = "outside_source"  # entry flag: a file of a diverged legacy copy that the layers do not have


def drop_copy_entry(state: dict, key: str, rel: str) -> None:
    files = state.get(FILES_KEY) or {}
    files.pop(_entry_key(key, rel), None)
    if FILES_KEY in state and not files:
        state.pop(FILES_KEY)


def drop_copy(state: dict, key: str) -> None:
    """Forget the copy `key` (legacy entry and every per-file entry)."""
    state.pop(key, None)
    for rel in list(copy_entries(state, key)):
        drop_copy_entry(state, key, rel)


def copy_tracked(state: dict, key: str) -> bool:
    return isinstance(state.get(key), str) or bool(copy_entries(state, key))


def copy_keys(state: dict) -> list[str]:
    """Copy keys (`<kind>:<name>`) present in `state`, legacy or per file."""
    keys = {key for key, value in state.items() if isinstance(value, str) and key.partition(":")[0] in COPY_KINDS}
    for name in state.get(FILES_KEY) or {}:
        kind, _, rest = name.partition(":")
        if kind in COPY_KINDS and rest:
            keys.add(f"{kind}:{rest.split('/', 1)[0]}")
    return sorted(keys)


def copy_files(dest: Path) -> list[str]:
    """Relative posix paths of regular files of a copy (`''` for a single file), links and `.git` skipped."""
    if dest.is_file() and not dest.is_symlink():
        return [""]
    found = []
    for current, dirs, files in os.walk(dest, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d != ".git" and not (Path(current) / d).is_symlink())
        for name in files:
            path = Path(current) / name
            if not path.is_symlink() and path.is_file():
                found.append(path.relative_to(dest).as_posix())
    return sorted(found)


def _copy_path(dest: Path, rel: str) -> Path:
    return dest / rel if rel else dest


def convert_legacy_copy(state: dict, key: str, dest: Path, src: "Source") -> None:
    """One-time conversion of a legacy `{key: tree hash}` entry to per-file entries (K4).

    An untouched copy (tree hash equal to the legacy base) gets the exact base of every file (its
    current content); otherwise files equal to the current source get the source hash as base and
    the other ones are marked as local edits (`base: None`), never overwritten. In a diverged copy, files
    that are not in the source (maybe deleted in the layer) are marked `outside_source` with an `[info]`:
    `push` never adopts them (a file deleted in a layer is not restored). In an untouched copy such files
    were in the old source, so they keep their exact base and `link` removes them like any deleted file."""
    base = state.pop(key, None)
    if not isinstance(base, str) or not (dest.exists() and not dest.is_symlink()):
        return
    untouched = tree_hash(dest) == base
    sources = src.file_map()
    for rel in copy_files(dest):
        current = tree_hash(_copy_path(dest, rel))
        if untouched:
            set_copy_entry(state, key, rel, src.owner(rel), current)
        elif rel in sources and Path(sources[rel]).is_file() and tree_hash(Path(sources[rel])) == current:
            set_copy_entry(state, key, rel, src.owner(rel), current)
        elif rel in sources:
            set_copy_entry(state, key, rel, src.owner(rel), None)
        else:
            set_copy_entry(state, key, rel, None, None, **{OUTSIDE_SOURCE: True})
            print(f"[info] {_copy_path(dest, rel)} is not in the layers (state conversion); it is kept and never "
                  "pushed - add it to a layer by hand or delete it")


def record_copy(state: dict, key: str, src: "Source") -> None:
    """Per-file entries of a fresh copy of `src` (base = source content hash)."""
    drop_copy(state, key)
    for rel, path in sorted(src.file_map().items()):
        set_copy_entry(state, key, rel, src.owner(rel), tree_hash(Path(path)))


def copy_untouched(path: Path, state: dict, key: str) -> bool:
    """True when the managed copy `path` has no local change (safe to remove)."""
    legacy = state.get(key)
    if isinstance(legacy, str):
        return tree_hash(path) == legacy
    entries = copy_entries(state, key)
    if not entries or any(boundary.unsafe_relative(rel) for rel in entries):
        return False   # a path of the state that could point anywhere: never "untouched", the copy stays
    for rel, entry in entries.items():
        target = _copy_path(path, rel)
        if target.exists() and (entry.get("base") is None or tree_hash(target) != entry["base"]):
            return False
    return set(copy_files(path)) <= set(entries)


def unknown_base_message(project_dir: Path, path: Path) -> str:
    """Q3: a copy file of unknown merge base (`base: None` after converting a legacy entry) that differs
    from its owner's file is a conflict, resolved by hand."""
    return (f"{project_dir}: {path} (unknown merge base after state conversion); move the change into the "
            "layer by hand (git), or delete the local copy and run `skillsync link` to recreate it from the "
            "layer with a merge base")


def untracked_message(project_dir: Path, path: Path) -> str:
    """A copy file without a state entry that differs from its owner's file (e.g. created by hand where the
    layers also have it)."""
    return (f"{project_dir}: {path} is not tracked in the copy state and differs from the layer file; move "
            "the change into the layer by hand (git), or delete the local copy and run `skillsync link`")


def _project_of(dest: Path) -> Path:
    """Project directory of a managed copy (`<project>/.github|.claude|.agents/<kind>/<name>`)."""
    return dest.parent.parent.parent


def _remove_empty_parents(path: Path, stop: Path) -> None:
    current = path.parent
    while current != stop and stop in current.parents:
        if not boundary.remove_empty_dir(current):
            return
        current = current.parent


def merge_copy(src: "Source", dest: Path, state: dict, key: str, dry_run: bool = False) -> None:
    """Three-way merge per file of a managed copy with its source (copy mode, K4)."""
    if isinstance(state.get(key), str):
        convert_legacy_copy(state, key, dest, src)
    sources = src.file_map()
    single = src.files is None
    if single != (dest.is_file() and not dest.is_symlink()):
        print(f"[conflict] {dest} and the library both changed; not overwriting - resolve manually")
        return
    entries = copy_entries(state, key)
    unsafe = sorted(rel for rel in entries if boundary.unsafe_relative(rel))
    if unsafe:   # D1 K1: `..` or an absolute path in the state could point anywhere; nothing of this copy is written or removed
        boundary.reject(f"{dest}: the copy state ({STATE_FILE.as_posix()}) holds an unsafe path {_entry_key(key, unsafe[0])} "
                        "(`..` or absolute); refused, nothing of this copy written or removed - fix or delete the entry")
    refreshed, local, conflict = False, False, False
    for rel in sorted(set(sources) | set(entries)):
        target = _copy_path(dest, rel)
        entry = entries.get(rel)
        base = entry.get("base") if entry else None
        source = sources.get(rel)
        if source is None:  # removed from the layers
            if entry is None or entry.get(OUTSIDE_SOURCE):
                continue  # `outside_source`: reported once at the conversion, kept, never pushed
            if not target.exists():
                drop_copy_entry(state, key, rel)
            elif base is not None and tree_hash(target) == base:
                boundary.check(target, "removal")
                if dry_run:
                    print(f"[dry-run] Would update copy: {dest}")
                    return
                boundary.remove(target)
                _remove_empty_parents(target, dest)
                drop_copy_entry(state, key, rel)
                refreshed = True
            else:
                local = True
            continue
        source_hash = tree_hash(Path(source))
        if not target.exists():
            if entry is not None and (base is None or base == source_hash):
                local = True  # deleted locally; `push` never deletes layer files
                continue
            if entry is not None:
                conflict = True
                continue
            boundary.check(target)
            if dry_run:
                print(f"[dry-run] Would update copy: {dest}")
                return
            boundary.make_dirs(target.parent)
            boundary.copy_file(source, target)
            set_copy_entry(state, key, rel, src.owner(rel), source_hash)
            refreshed = True
            continue
        current = tree_hash(target)
        if current == source_hash:
            set_copy_entry(state, key, rel, src.owner(rel), source_hash)
        elif base is not None and current == base:
            boundary.check(target)
            if dry_run:
                print(f"[dry-run] Would update copy: {dest}")
                return
            boundary.copy_file(source, target)
            set_copy_entry(state, key, rel, src.owner(rel), source_hash)
            refreshed = True
        elif entry is None:
            print(f"[warn] {untracked_message(_project_of(dest), target)}")
        elif base is None:
            print(f"[warn] {unknown_base_message(_project_of(dest), target)}")
        elif source_hash == base:
            local = True
        else:
            conflict = True
    if not single and set(copy_files(dest)) - set(sources) - set(copy_entries(state, key)):
        local = True  # new local files (adopted by `push`)
    if refreshed:
        print(f"[update] Refreshed copy: {dest}")
    if conflict:
        print(f"[conflict] {dest} and the library both changed; not overwriting - resolve manually")
    elif local:
        if key.startswith(OUTPUT_STYLE_KEY + ":"):
            print(f"[info] Local edits kept: {dest}")   # `push` does not handle styles
        else:
            print(f"[info] Local edits in {dest} not pushed yet (run `skillsync push`)")


def load_state(project_dir: Path) -> dict:
    state_path = project_dir / STATE_FILE
    if not state_path.exists():
        return {}
    try:
        return json.loads(state_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return {}


def save_state(project_dir: Path, state: dict, dry_run: bool = False) -> None:
    if dry_run or state == load_state(project_dir):
        return
    state_path = project_dir / STATE_FILE
    if not state and not state_path.exists():
        return
    boundary.check(state_path)   # D1 K1: only inside the project (`link` and `push` run with an active `boundary.project`)
    boundary.make_dirs(state_path.parent)
    boundary.write_text(state_path, json.dumps(state, indent=2, sort_keys=True) + "\n")
    add_gitignore_entries(state_path.parent / ".gitignore", [STATE_FILE.name])


def remove_item(path: Path) -> None:
    """A link or junction goes as an entry (never its target); a file or a tree after the check of the boundary (D1 K1)."""
    boundary.remove(path)


def copy_item(src: Path, dest: Path) -> None:
    if dest.exists() or boundary.is_link(dest):
        remove_item(dest)
    boundary.make_dirs(dest.parent)
    boundary.check(dest)
    if src.is_dir():
        shutil.copytree(src, dest)
    else:
        boundary.copy_file(src, dest)


_TRUE_VALUES = ("1", "true", "yes", "on")
_FALSE_VALUES = ("", "0", "false", "no", "off")
_WARNED_NO_SYMLINK = set()


def symlinks_disabled() -> bool:
    """SKILLSYNC_NO_SYMLINK: 1/true/yes/on (any case) force copy mode; unset, empty, 0/false/no/off do not.

    Any other value warns once and counts as set: copy mode never creates a link, so it is the safe reading.
    """
    raw = os.environ.get("SKILLSYNC_NO_SYMLINK")
    if raw is None:
        return False
    value = raw.strip().lower()
    if value in _FALSE_VALUES:
        return False
    if value not in _TRUE_VALUES and value not in _WARNED_NO_SYMLINK:
        _WARNED_NO_SYMLINK.add(value)
        print("[warn] SKILLSYNC_NO_SYMLINK has an unrecognized value (use 1/true/yes/on or 0/false/no/off); "
              "treating it as set (copy mode)", file=sys.stderr)
    return True


def symlinks_work() -> bool:
    """True when this process can create a symlink: one try in a fresh temporary directory. Windows without Developer Mode
    (and without `SKILLSYNC_NO_SYMLINK`) answers False, so `link` keeps a copy with the same bytes instead of rewriting it."""
    import tempfile
    try:
        with tempfile.TemporaryDirectory(prefix="skillsync-symlink-probe-") as directory:
            target = Path(directory) / "target"
            target.write_bytes(b"")
            try:
                os.symlink(target, Path(directory) / "link")
            except (OSError, NotImplementedError):
                return False
    except OSError:   # no temporary directory to try in: `link` decides as without the probe (the copy becomes a link)
        return True
    return True


def try_symlink(src: Path, dest: Path) -> bool:
    global _symlink_warned
    boundary.check_entry(dest, "write")
    if symlinks_disabled():
        return False
    try:
        os.symlink(src, dest, target_is_directory=src.is_dir())
        return True
    except (OSError, NotImplementedError) as exc:
        if not _symlink_warned:
            print(f"[warn] Symlinks unavailable ({exc}); falling back to copy (Windows: enable Developer Mode)")
            _symlink_warned = True
        return False


def same_as_source(dest: Path, src: "Source") -> bool:
    """A directory (or file) that skillsync did not record equals the source (D1 K1): the same regular files with the same content (line endings
    do not count, empty directories do not count). A link anywhere inside, or `.git` anywhere inside, makes it different."""
    if src.files is None:
        return dest.is_file() and not boundary.is_link(dest) and src.link is not None and tree_hash(dest) == src.hash()
    if not dest.is_dir() or boundary.is_link(dest):
        return False
    files = {}
    for current, dirs, names in os.walk(dest, followlinks=False):
        base = Path(current)
        for name in list(dirs) + list(names):
            if name == ".git" or boundary.is_link(base / name):
                return False
        for name in names:
            path = base / name
            if not path.is_file():
                return False
            files[path.relative_to(dest).as_posix()] = path
    return files_hash(files) == src.hash()


def take_away_message(dest: Path, name: str) -> str:
    return (f"[error] {dest}: not created by skillsync (no link, no copy in the state) and different from the skill {name} of the layers; "
            "kept, not overwritten - move it out or delete it, then run `skillsync link` again")


def place(src, dest: Path, method: str, state: dict, key: str, owned: bool, dry_run: bool = False) -> None:
    """Link (or copy) a layer item to dest.

    `src` is a `Source` (a `Path` is wrapped). Copies are tracked in `state` (hash of the source
    content at copy time) so a local edit is never silently overwritten and `push` can send it back.
    `owned` means the target directory is managed by skillsync (.github/skills); its entries of ours are a link or junction, a link that git wrote
    as a file, and a copy of the state. A directory or file there that skillsync did not create is taken over only when it equals the source;
    otherwise it stays and the project fails (exit 1). Elsewhere (.claude/*) real files that skillsync did not create are left alone.
    """
    if not isinstance(src, Source):
        src = Source.from_path(src)
    if boundary.is_link(dest):
        if method != "copy" and src.link is not None and dest.resolve() == src.link.resolve():
            return
        boundary.check_entry(dest)
        if dry_run:
            print(f"[dry-run] Would replace: {dest}")
            return
        boundary.remove_entry_link(dest)
    elif dest.exists():
        if copy_tracked(state, key):
            merge_copy(src, dest, state, key, dry_run)  # per file `{owner, base}` (K4)
            return
        if not checked_out_link(dest):   # a link that git checked out as a file (core.symlinks off) is replaced, the user's file is not
            if not owned:
                print(f"[warn] Skipping {dest}: exists and is not managed by skillsync; to let skillsync manage it, delete it (keep your own changes elsewhere) and run `skillsync link` again")
                return
            if not same_as_source(dest, src):
                boundary.fail(take_away_message(dest, dest.name))
                return
        boundary.check(dest, "removal")
        if dry_run:
            print(f"[dry-run] Would replace: {dest}")
            return
        remove_item(dest)

    boundary.check_entry(dest, "write")
    if dry_run:
        print(f"[dry-run] Would create: {dest}")
        return
    boundary.make_dirs(dest.parent)
    if method != "copy" and src.link is not None and try_symlink(src.link, dest):
        drop_copy(state, key)
        return
    src.copy_to(dest)
    record_copy(state, key, src)


def prune_managed(target_dir: Path, prefix: str, wanted: set, library_root, state: dict,
                  dry_run: bool = False, owned: bool = False) -> None:
    """Remove entries in target_dir that are no longer wanted.

    owned=True (.github/skills): only entries of ours go - a link or junction (the entry, never its target), a link that git wrote as a file and an
    untouched copy of the state; anything else (a directory or file skillsync did not create, a copy with local changes) stays with a warning.
    Otherwise only symlinks into a layer, the composite cache or `legacy_library` (`library_root`: a root or a list of roots, see
    `managed_roots`) and untouched managed copies are removed - hand-written files are never touched.
    """
    if not target_dir.exists():
        return
    for existing in sorted(target_dir.iterdir()):
        if existing.name in wanted or existing.name == ".gitignore":
            continue
        key = f"{prefix}:{existing.name}"
        removable = False
        if owned:
            if boundary.is_link(existing) or checked_out_link(existing):
                removable = True
            elif copy_tracked(state, key) and existing.exists():
                removable = copy_untouched(existing, state, key)
                if not removable:
                    print(f"[warn] Keeping {existing}: an obsolete copy with local changes; push them (`skillsync push`) or delete it")
            else:
                print(f"[warn] Keeping {existing}: not created by skillsync (no link, no copy in the state); move it out of {target_dir} or delete it")
        elif is_library_symlink(existing, library_root):
            removable = True
        elif copy_tracked(state, key) and existing.exists() and not existing.is_symlink():
            removable = copy_untouched(existing, state, key)
        if not removable:
            continue
        with boundary.step():
            if boundary.is_link(existing):
                boundary.check_entry(existing)
            else:
                boundary.check(existing, "removal")
                for rel in sorted(copy_entries(state, key)):   # D1 K1: a file of the copy reached through a link out of the project: refused
                    boundary.check(_copy_path(existing, rel), "removal")
            if dry_run:
                print(f"[dry-run] Would remove obsolete: {existing.name}")
                continue
            remove_item(existing)
            drop_copy(state, key)
            print(f"[clean] Removed obsolete: {existing.name}")


def is_library_symlink(path: Path, library_root) -> bool:
    """True for a symlink into one of the managed roots (`library_root`: a path or a list of paths).

    Paths are compared in the `_link_text` form (Windows reports `\\\\?\\` forms for a dangling link, e.g. after a skill
    was renamed in the library); a dangling link is also judged by its own absolute target (`os.readlink`), with the existing parent of that
    target expanded through `os.path.realpath` (8.3 short names)."""
    if not path.is_symlink():
        return False
    roots = [library_root] if isinstance(library_root, (str, Path)) else list(library_root)
    candidates = []
    try:
        candidates.append(_link_text(str(path.resolve())))
    except (OSError, RuntimeError):
        pass
    if not path.exists():
        try:
            target = os.readlink(path)
            if not isabs(target):
                target = os.path.join(os.path.realpath(os.path.dirname(path)), target)
            target = os.path.normpath(target)
            candidates.append(_link_text(target))
            # the target stays in the form it was written in (Windows: 8.3 `RUNNER~1`), while the root resolves to the long form:
            # expand the existing parent directory of the (missing) target and keep the final name
            head, tail = os.path.split(target)
            candidates.append(_link_text(os.path.join(os.path.realpath(head), tail)))
        except OSError:
            pass
    for root in roots:
        try:
            base = _link_text(str(Path(root).expanduser().resolve())).rstrip("\\/")
        except (OSError, RuntimeError):
            continue
        prefixes = {base + os.sep, base + "/"}
        if any(item == base or item.startswith(tuple(prefixes)) for item in candidates):
            return True
    return False


def managed_roots(layerset) -> list[Path]:
    """Roots whose symlinks are generator-managed: every active and configured layer, the composite
    cache and `legacy_library` (old library, recognised only to clean up after migration)."""
    roots = [layer.root for layer in layerset.layers]
    roots += [layer.root for layer in layerset.config.layers.values()]
    attached = _layers_module().attached_translation_root(layerset.config)   # also at language pl: links of an earlier `en` stay recognised (W7)
    if attached is not None:
        roots.append(attached)
    roots.append(_layers_module().composed_root())
    if layerset.config.legacy_library:
        roots.append(Path(layerset.config.legacy_library))
    return list(dict.fromkeys(roots))


# ---------------------------------------------------------------- writes into layers (K4)

def status_code(*codes) -> int:
    """Combined exit code: BLOCKED (2) wins over FAIL (1) over PASS/NOT_RUN (0)."""
    return max([0, *[code or 0 for code in codes]])


def _detached_head(layer) -> bool:
    """True when the checkout of `layer` is a git repository on a detached HEAD (`ref` = tag/commit)."""
    layers = _layers_module()
    probe = layers._git_text(layer.path, "rev-parse", "--git-dir") if layer.path.is_dir() else None
    if probe is None or probe.returncode:
        return False
    branch = layers._git_text(layer.path, "symbolic-ref", "-q", "HEAD")
    return branch is not None and branch.returncode != 0


def layer_file_target(layer, rel: str) -> Path:
    """Path of `rel` in `layer` after the checks of a write: no escape (`..`, absolute) and no link on the
    path (D73). Raises LayerError (BLOCKED)."""
    layers = _layers_module()
    rel = layers._rel_strict(rel)
    target = layer.root / rel
    if not layer.root_clean or target.is_symlink() or not layers._clean(target if target.exists() else target.parent, layer.root):
        raise layers.LayerError(f"Layer {layer.id}: {rel} lies under a symlink/junction; not written",
                                "symlink-in-layer")
    current = layer.root
    for part in Path(rel).parent.parts:
        current = current / part
        if layers.is_link(current):
            raise layers.LayerError(f"Layer {layer.id}: {rel} lies under a symlink/junction; not written",
                                    "symlink-in-layer")
    return target


def write_layer_file(layer, rel: str, data: bytes) -> Path:
    """Atomic write of `rel` (relative to the layer root) in `layer`: temporary file + `os.replace`. Refuses
    paths escaping the layer and paths through links (D73)."""
    target = layer_file_target(layer, rel)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.skillsync-{os.getpid()}.tmp")
    try:
        temporary.write_bytes(data)
        if target.exists():
            shutil.copymode(target, temporary)
        from .locks import retry_transient   # Windows: the status page may be serving the file (layer assets) for an instant
        retry_transient(lambda: os.replace(temporary, target))
    finally:
        if temporary.exists():
            temporary.unlink()
    return target


def stays_in(file) -> str:
    """Tail of a `[warn] ... not adopted` line: where the edit is now (a later clean-up of the cache moves it to `.orphans`)."""
    return f"; the edit stays in {file}" if file else ""


class LayerWriter:
    """Writes of one command into layers (K4). Planned writes go to the owner chosen by the caller;
    `commit` refuses read-only layers (`writable: false`), the core layer without
    `--to-layer <core>` (`[info]`, skipped), detached HEAD checkouts, and runs `leakcheck --target <layer>`
    on every planned file (content and name) before writing anything.

    One unit (a project of `push`, an `import`, a `skills add`) is all-or-nothing: a BLOCKED refusal or a
    leak writes none of its files. `soft=True` (adoption during `link`): refusals and leaks are warnings
    only and never change `status` (the caller keeps the file in `.orphans`).

    `push=True` (K21 c): an owner other than the core that is read-only (`writable: false`, also the attached
    translation layer) is reported as `[conflict]` with what to do about it."""

    def __init__(self, layerset, to_layer=None, dry_run: bool = False, soft: bool = False, push: bool = False):
        self.push = push
        self.layerset = layerset
        self.to_layer = to_layer
        self.dry_run = dry_run
        self.soft = soft
        self.status = 0
        self.written = []
        self._guards = {}
        self._refusals = {}
        self._warned = set()
        self._reset()

    def _reset(self) -> None:
        self.planned = {}
        self.kept = {}   # {(layer id, rel): file that holds the edit when a soft write does not happen}
        self.finalizers = []
        self.aborted = False

    @property
    def consent_core(self) -> bool:
        core = self.layerset.core
        return core is not None and self.to_layer == core.id

    def new_file_layer(self):
        """Layer of a new file without an owner: `--to-layer`, else personal (None = none active)."""
        return self.layerset.get(self.to_layer) if self.to_layer else self.layerset.personal

    def refusal(self, layer):
        """None when `layer` accepts writes, else (code, message); code 0 = skipped with `[info]`."""
        if layer.id not in self._refusals:
            result = None
            if layer.kind == "core" and not self.consent_core:
                result = (0, f"files of the core layer {layer.id} are written only with `--to-layer {layer.id}`")
            elif not layer.writable:
                result = (2, f"layer {layer.id} is read-only (writable: false)")
            elif _detached_head(layer):
                result = (2, f"layer {layer.id} is on a detached HEAD (ref {layer.ref or '-'}); switch it to a "
                             f"branch with `skillsync layers update {layer.id} --ref <branch>`")
            self._refusals[layer.id] = result
        return self._refusals[layer.id]

    def _note(self, level: str, label: str, message: str, code: int = 0, file=None) -> None:
        if self.soft:
            print(f"[warn] {label}: not adopted ({message}){stays_in(file)}")
            return
        print(f"[{level}] {label}: {message}")
        if code:
            self.status = status_code(self.status, code)
            if code == 2:
                self.aborted = True

    def _read_only_owner(self, layer, file: str) -> None:
        self.conflict(f"{file}: owner layer {layer.id} is read-only; nothing written")
        why = ("it comes from the checkout of the core: make the change in the core repository (git)" if layer.attached
               else "move the change into the layer by hand (git)")
        print(f"[info] {file}: layer {layer.id} is only read here; {why}, or discard the local edit and run `skillsync link`")

    def plan(self, layer, rel: str, data: bytes, label: str, on_done=None, file=None) -> bool:
        """Plan writing `data` to `rel` of `layer` (owner already chosen); False when refused/skipped. `file`: the
        edited file of the project named by a read-only conflict (default: `label`)."""
        if layer is None:
            self._note("blocked", label, "no personal layer is active; pass `--to-layer ID`", 2, file)
            return False
        refused = self.refusal(layer)
        if refused and self.push and not self.soft and layer.kind != "core" and (layer.attached or not layer.writable):
            self._read_only_owner(layer, str(file or label))
            return False
        if refused:
            code, message = refused
            self._note("blocked" if code else "info", label, message + ("" if code else "; skipped"), code, file)
            if self.soft:
                self.aborted = True
            return False
        try:  # path checks before any write of the unit (all or nothing)
            target = layer_file_target(layer, rel)
        except ValueError as exc:
            self._note("blocked", label, str(exc), 2, file)
            if self.soft:
                self.aborted = True
            return False
        key = (layer.id, rel)
        if key in self.planned:
            if self.planned[key][1] != data:
                self.conflict(f"{label}: {layer.id}:{rel} was also changed differently in another copy; "
                              "nothing written - make the copies equal or resolve manually")
                return False
            if on_done:
                self.planned[key][3].append(on_done)
            return True
        # Expected state of the owner's file (hash, or None = absent), compared again under the cache lock
        # in `commit`: a concurrent push that changed it meanwhile is a conflict, never overwritten.
        expected = tree_hash(target) if target.is_file() else None
        self.planned[key] = [layer, data, label, [on_done] if on_done else [], expected]
        self.kept[key] = file
        return True

    def conflict(self, message: str) -> None:
        """A conflict that stops the whole unit (nothing written, BLOCKED): `[conflict] <message>`."""
        print(f"[conflict] {message}")
        if not self.soft:
            self.status = status_code(self.status, 2)
            self.aborted = True

    def finally_(self, callback) -> None:
        """Run `callback` at the end of `commit` (also when nothing was written), e.g. saving the copy state."""
        self.finalizers.append(callback)

    def _guard(self, layer):
        if layer.id not in self._guards:
            from skillsync_workflow.security import leakguard
            layers = _layers_module()
            config = self.layerset.config
            inputs = layers.leakguard_inputs(config, path=layer.root, target=layer.id)
            identity = list(inputs["identity_files"])
            for active in self.layerset.layers:
                found = active.identity_file()
                if found is not None and str(found) not in identity:
                    identity.append(str(found))
            prepared = leakguard.prepare(target=layer.id, targets=inputs["targets"], identity_files=identity,
                                         target_patterns=layers.target_patterns_file(config, layer.id),
                                         trailer_allow=inputs["trailer_allow"])
            for warning in list(inputs["warnings"]) + list(prepared.warnings):
                line = f"[warn] leakcheck {layer.id}: {warning}"
                if line not in self._warned:
                    self._warned.add(line)
                    print(line)
            self._guards[layer.id] = prepared
        return self._guards[layer.id]

    def _leaks(self):
        """[(layer id, finding)] of the planned writes, or None when the guard cannot run (BLOCKED)."""
        from skillsync_workflow.security import leakguard
        found = []
        groups = {}
        for (layer_id, rel), (layer, data, *_rest) in sorted(self.planned.items(), key=lambda item: item[0]):
            groups.setdefault(layer_id, (layer, []))[1].append((rel, data))
        for layer_id, (layer, items) in groups.items():
            try:
                prepared = self._guard(layer)
                texts = []
                for rel, data in items:
                    if b"\0" not in data[:8192]:
                        texts.append((rel, data.decode("utf-8", errors="replace")))
                reports = [leakguard.scan_texts(texts, prepared, "content"),
                           leakguard.scan_texts([(rel, "") for rel, _data in items], prepared, "filename")]
            except (ValueError, OSError) as exc:  # LayerError, LeakguardError, unreadable identity
                self._note("blocked", f"leakcheck {layer_id}", f"cannot check the target before writing: {exc}", 2)
                return None
            for report in reports:
                found.extend((layer_id, item) for item in report["findings"])
        return found

    def commit(self) -> int:
        """Leakcheck and write the planned files of one unit; returns the unit status (0/1/2)."""
        unit = 0
        try:
            if self.aborted:
                unit = 2 if not self.soft else 0
                if self.planned and not self.soft:
                    print(f"[blocked] nothing written ({len(self.planned)} planned file(s)): see the refusal above")
                return unit
            if not self.planned:
                return 0
            leaks = self._leaks()
            if leaks is None:
                return 0 if self.soft else 2
            if leaks:
                for layer_id, item in leaks:
                    line = f"{layer_id}:{item['path']} {item['location']} [{item['category']}]"
                    print(f"[warn] leak {line}; not adopted{stays_in(self.kept.get((layer_id, item['path'])))}" if self.soft
                          else f"[leak] {line}")
                if not self.soft:
                    print(f"[fail] leakcheck found a leak; nothing written ({len(self.planned)} planned file(s))")
                    self.status = status_code(self.status, 1)
                    unit = 1
                return unit
            items = sorted(self.planned.items(), key=lambda item: item[0])
            if self.dry_run:
                for (layer_id, rel), (layer, _data, label, *_rest) in items:
                    print(f"[dry-run] Would write: {layer.root / rel} (layer {layer_id}) from {label}")
                return 0
            locked_here = _composed_lock["handle"] is None
            acquire_composed_lock()  # concurrent pushes/adoptions: compare and write under one lock
            try:
                changed = [(layer_id, rel, label) for (layer_id, rel), (layer, _data, label, _callbacks, expected) in items
                           if ((tree_hash(layer.root / rel) if (layer.root / rel).is_file() else None) != expected)]
                if changed:
                    for layer_id, rel, label in changed:
                        message = (f"{label}: {layer_id}:{rel} changed in the layer since it was read (another push?); "
                                   "nothing written - run `skillsync link` and push again")
                        print(f"[warn] {message}{stays_in(self.kept.get((layer_id, rel)))}" if self.soft else f"[conflict] {message}")
                    if not self.soft:
                        self.status = status_code(self.status, 2)
                        return 2
                    return 0
                for (layer_id, rel), (layer, data, label, callbacks, _expected) in items:
                    target = write_layer_file(layer, rel, data)
                    self.written.append(target)
                    print(f"{'Adopted' if self.soft else 'Pushed'}: {label} -> {layer_id}:{rel}")
                    for callback in callbacks:
                        callback()
            finally:
                if locked_here:
                    release_composed_lock()
            return 0
        finally:
            for callback in self.finalizers:
                callback()
            self._reset()


# ---------------------------------------------------------------- composite skills (K4)

COMPOSED_REGISTRY = ".projects.json"                # set equal to the rule's set (as in 2.1.0): `{project: {skill: hash}}`, directories `composed/<skill>/<hash>`
COMPOSED_LANG_REGISTRY = ".projects.lang.json"      # derived sets (C1, K22): `{"<project>#<layer ids>": {skill: hash}}`, directories `composed/.en/<skill>/<hash>`
COMPOSED_DERIVED_DIR = ".en"                        # 2.1.0 skips names with a dot in its collection, so it never sees this directory
# (the same name is `layers.COMPOSED_DERIVED_DIR`: this module cannot import `layers` at load time; a test pins the equality)
_VARIANT_ID = re.compile(r"[a-z0-9][a-z0-9-]*")
COMPOSED_LOCK = ".lock"
LOCK_TIMEOUT_SECONDS = 60.0  # override: SKILLSYNC_LOCK_TIMEOUT
_composite_warned = False
_composed_lock = {"handle": None}
_layer_links_cache: dict = {}
_unrecorded_warned: set = set()   # (composite directory, file) already reported by `adopt_composite_files`, one run
_adopted_in_run: dict = {}   # {(real layer root, rel): bytes} adopted by `link` in this command: other bytes never overwrite them


def _lock_timeout() -> float:
    try:
        return max(0.0, float(os.environ.get("SKILLSYNC_LOCK_TIMEOUT") or LOCK_TIMEOUT_SECONDS))
    except ValueError:
        return LOCK_TIMEOUT_SECONDS


def acquire_composed_lock() -> None:
    """Exclusive inter-process lock of the composite cache (`<composed_root>/.lock`; `fcntl.flock` on
    POSIX, `msvcrt.locking` on Windows). Held by this process until `release_composed_lock`, so building
    composites, the registry and the collection of one `link` are atomic for other processes. A
    timeout raises LayerError `lock-timeout` (BLOCKED)."""
    if _composed_lock["handle"] is not None:
        return
    root = _layers_module().composed_root()
    root.mkdir(parents=True, exist_ok=True)
    handle = open(root / COMPOSED_LOCK, "a+b")
    deadline = time.monotonic() + _lock_timeout()
    while True:
        try:
            if os.name == "nt":
                import msvcrt
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except OSError:
            if time.monotonic() >= deadline:
                handle.close()
                raise _layers_module().LayerError(
                    f"Composite cache {root} is locked by another skillsync process for more than "
                    f"{_lock_timeout():g}s; try again when it finishes (or raise SKILLSYNC_LOCK_TIMEOUT)",
                    "lock-timeout") from None
            time.sleep(0.05)
    _composed_lock["handle"] = handle


def release_composed_lock() -> None:
    handle = _composed_lock["handle"]
    if handle is None:
        return
    _composed_lock["handle"] = None
    try:
        if os.name == "nt":
            import msvcrt
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    handle.close()


def skill_has_links(layer, name: str) -> bool:
    """True when `layer_links` (D73) reports a link inside `skills/<name>` of `layer` (cached per link run)."""
    key = (layer.id, str(layer.path), layer.subdir)
    if key not in _layer_links_cache:
        _layer_links_cache[key] = _layers_module().layer_links(layer)
    prefix = (f"{layer.subdir}/" if layer.subdir else "") + f"skills/{name}"
    return any(rel == prefix or rel.startswith(prefix + "/") for rel in _layer_links_cache[key])


def composite_hash(files: dict) -> str:
    """SHA-256 of the sorted list (relative path, layer id, realpath of the source file)."""
    rows = sorted((rel, layer.id, os.path.realpath(path)) for rel, (layer, path) in files.items())
    digest = hashlib.sha256()
    for rel, layer_id, real in rows:
        digest.update(f"{rel}\0{layer_id}\0{real}\n".encode("utf-8", "surrogateescape"))
    return digest.hexdigest()


_WINDOWS_PATHS = os.name == "nt"  # module constant instead of `os.name` in the function: the test seam for the Windows path forms


def _link_text(value: str) -> str:
    """Comparable symlink target (Windows may report `\\\\?\\` paths from `os.readlink`)."""
    if _WINDOWS_PATHS and value.startswith("\\\\?\\"):
        value = value[4:]
    return os.path.normcase(value)


def _composite_entries(directory: Path) -> tuple[dict, list, list]:
    """(symlinks {rel: target}, regular files [rel], linked directories [rel]) of a composite directory."""
    links, regular, linked_dirs = {}, [], []
    for current, dirs, files in os.walk(directory, followlinks=False):
        base = Path(current)
        for name in list(dirs):
            if (base / name).is_symlink():
                linked_dirs.append((base / name).relative_to(directory).as_posix())
                dirs.remove(name)
        for name in files:
            path = base / name
            rel = path.relative_to(directory).as_posix()
            if path.is_symlink():
                links[rel] = _link_text(os.readlink(path))
            else:
                regular.append(rel)
    return links, sorted(regular), sorted(linked_dirs)


def _orphan_target(orphans: Path, rel: str) -> Path:
    target = orphans / rel
    counter = 1
    while target.exists() or target.is_symlink():
        target = orphans / f"{rel}.{counter}"
        counter += 1
    return target


def _sweep_composite(directory: Path, expected: dict, owners: dict) -> None:
    """Make `directory` safe to (re)build or remove: wrong links go; a regular file (a new file or an
    editor's atomic save over a link) is never overwritten: unchanged copies of the owner's file are
    dropped, anything else moves to `<hash>.orphans/` with a warning (adoption to the owner: 2.2b)."""
    orphans = directory.with_name(directory.name + ".orphans")
    links, regular, linked_dirs = _composite_entries(directory)
    for rel in linked_dirs:
        (directory / rel).unlink()
    for rel, target in links.items():
        if expected.get(rel) != target:
            (directory / rel).unlink()
    for rel in regular:
        path = directory / rel
        owner = owners.get(rel)
        try:
            same = owner is not None and path.read_bytes() == Path(owner[1]).read_bytes()
        except OSError:
            same = False
        if same:
            path.unlink()
            continue
        target = _orphan_target(orphans, rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(path), str(target))
        hint = f" (owner layer: {owner[0].id})" if owner else ""
        print(f"[warn] Composite {directory.parent.name}: regular file {rel} moved to {target}{hint}; "
              "it was not adopted - move the change to the owning layer or delete it")
    for current, dirs, _files in sorted(os.walk(directory, followlinks=False), key=lambda item: -len(item[0])):
        if Path(current) != directory and not any(Path(current).iterdir()):
            Path(current).rmdir()


def variant_key(project_dir, ids=None) -> str:
    """Registry key of one set of a project (K22): the project path for the set equal to the rule's set (`ids` empty),
    else `<project>#<ids of the layers, separator ','>` (split at the last `#`; ids are [a-z0-9-])."""
    key = str(Path(project_dir).resolve())
    if not ids:
        return key
    ids = tuple(ids)
    if not all(isinstance(item, str) and _VARIANT_ID.fullmatch(item) for item in ids):
        raise ValueError(f"Unsafe layer id in a composite variant: {list(ids)}")
    return f"{key}#{','.join(ids)}"


def composite_variant(layerset, variant=None) -> tuple | None:
    """Layer ids of the derived set of `layerset` (None = the set equals the rule's set, C1). `variant` (a list of ids)
    forces a derived set (parameter for callers and tests); without it a set with an attached layer is derived."""
    if variant is not None:
        return tuple(variant) or None
    if any(getattr(layer, "attached", False) for layer in layerset.layers):
        return tuple(layerset.ids)
    return None


def composite_root(variant=None) -> Path:
    """Directory with `<skill>/<hash>` composites: `composed/` for the rule's set, `composed/.en/` for derived sets."""
    root = _layers_module().composed_root()
    return root / COMPOSED_DERIVED_DIR if variant else root


def build_composite(name: str, files: dict, variant=None) -> Path | None:
    """Composite of skill `name` in the cache: one symlink per file to its source in the owning layer
    (`files` from `LayerSet.skill_files`). Rebuilt when it differs; None when symlinks are unavailable.
    `variant` (layer ids of a derived set, C1) places it in `composed/.en/<skill>/<hash>`."""
    global _composite_warned
    root = _layers_module().composed_root()
    base = composite_root(variant)
    directory = base / name / composite_hash(files)
    if not directory.resolve().is_relative_to(root.resolve()) or directory.parent.parent != base:
        raise ValueError(f"Unsafe skill name: {name}")
    acquire_composed_lock()
    targets = {rel: os.path.abspath(path) for rel, (_layer, path) in files.items()}
    expected = {rel: _link_text(target) for rel, target in targets.items()}
    if directory.is_dir():
        links, regular, linked_dirs = _composite_entries(directory)
        if links == expected and not regular and not linked_dirs:
            return directory
        _sweep_composite(directory, expected, files)
    root.mkdir(parents=True, exist_ok=True)  # independent of the lock file side effect
    created_dirs, created_links = [], []
    try:
        for parent in reversed([directory, *directory.parents]):
            if parent == root or root in parent.parents:
                if not parent.exists():
                    parent.mkdir()
                    created_dirs.append(parent)
        for rel, target in sorted(targets.items()):
            entry = directory / rel
            if entry.is_symlink():
                continue  # kept by the sweep: already points to `target`
            for parent in reversed(entry.relative_to(directory).parents):
                folder = directory / parent
                if not folder.exists():
                    folder.mkdir()
                    created_dirs.append(folder)
            try:
                os.symlink(target, entry)
                created_links.append(entry)
            except FileExistsError:
                # Built by another process meanwhile: fine when it points where it should.
                if not (entry.is_symlink() and _link_text(os.readlink(entry)) == expected[rel]):
                    raise
    except (OSError, NotImplementedError) as exc:
        if not _composite_warned:
            print(f"[warn] Cannot build composite skills with symlinks ({exc}); falling back to copies")
            _composite_warned = True
        # Undo only what this call created; the shared composite directory is never swept here.
        for entry in reversed(created_links):
            try:
                entry.unlink()
            except OSError:
                pass
        for folder in reversed(created_dirs):
            try:
                folder.rmdir()
            except OSError:
                pass
        try:
            if directory.is_dir() and not any(directory.iterdir()):
                directory.rmdir()
        except OSError:
            pass
        return None
    return directory


def skill_source(config: dict, name: str, method: str, dry_run: bool = False, variant=None) -> Source | None:
    """Source of skill `name`: the skill directory of its only layer (symlinked as today) or, with two
    or more owning layers, a composite in the cache. Copy mode copies per file. None = missing skill.
    A set with an attached layer (or `variant`, a list of ids) builds its composite in `composed/.en/` (C1).
    `variant=None` means "decide from the layers" (auto: attached layer -> derived set), NOT "the rule's set"; a caller
    that needs a specific set (F4: `adopt_composite_files`, `_registered_hashes`) passes `variant` explicitly. An empty
    list forces the rule's set."""
    layerset = config_layers(config)
    ids = composite_variant(layerset, variant)
    if not dry_run and method != "copy" and not symlinks_disabled():
        adopt_composite_files(layerset, name, ids)  # K4: regular files in the composite go to their owner first
    files = layerset.skill_files(name)
    owners = {layer.id: layer for layer, _path in files.values()}
    plain = {rel: path for rel, (_layer, path) in files.items()}
    file_owners = {rel: layer.id for rel, (layer, _path) in files.items()}
    if not files:
        providers = layerset.skill_providers(name)
        return Source(providers[-1].root / "skills" / name, {}) if providers else None
    if len(owners) == 1:
        layer = next(iter(owners.values()))
        if not skill_has_links(layer, name):
            return Source(layer.root / "skills" / name, plain, file_owners)
        # D73: a link inside the skill directory must not reach the host through a directory symlink;
        # use a composite of the regular files (symlink mode) or per-file copies (copy mode).
    link = None
    if method != "copy" and not symlinks_disabled():
        if dry_run:
            link = composite_root(ids) / name / composite_hash(files)
        else:
            link = build_composite(name, files, ids)
        if link is not None and COMPOSITES_KEY in config and layerset.project is not None:
            config[COMPOSITES_KEY].setdefault(variant_key(layerset.project, ids), {})[name] = link.name
    return Source(link, plain, file_owners)


def _registered_hashes(project_dir, variant=None) -> dict:
    """{skill: hash} recorded for a project in the composite registry (empty without one): the set equal to the
    rule's set in `.projects.json`, with `variant` (layer ids of a derived set) the entry `<project>#<ids>` of `.projects.lang.json`."""
    if project_dir is None:
        return {}
    registry = _layers_module().composed_root() / (COMPOSED_LANG_REGISTRY if variant else COMPOSED_REGISTRY)
    if not registry.is_file():
        return {}
    return _read_registry(registry).get(variant_key(project_dir, variant), {})


def _foreign_link(layerset, links: dict) -> str | None:
    """The first link target of a composite (`_composite_entries` links) outside every layer root of `layerset`, else None."""
    roots = [os.path.join(_link_text(os.path.abspath(layer.root)), "") for layer in layerset.layers]
    return next((target for _rel, target in sorted(links.items()) if not target.startswith(tuple(roots))), None)


def plan_composite_adoption(layerset, name: str, directory: Path, writer: "LayerWriter", rels=None, shown=None) -> int:
    """Plan writes of the regular files of one composite directory of skill `name` (K4): a regular file
    where the owner's file exists (an editor's atomic save over a link) is a modification of the owner;
    a new file goes to the last provider of `SKILL.md` that is not attached (else personal, or `--to-layer`). A written file
    becomes a link to its new source again. `layerset` is the set of the variant the composite was made from (C2);
    `shown` is the path under which the project sees `directory`. A composite that links outside `layerset` was made from more
    layers than the set has (a layer absent or moved): the owner of its files is not known, nothing is planned.
    Returns the number of planned writes."""
    if not directory.is_dir() or directory.is_symlink():
        return 0
    links, regular, _dirs = _composite_entries(directory)
    if not regular:
        return 0
    foreign = _foreign_link(layerset, links)
    files = layerset.skill_files(name)
    planned = 0
    for rel in regular if rels is None else [item for item in regular if item in rels]:
        path = directory / rel
        owner = files.get(rel)
        try:
            data = path.read_bytes()
            if owner is not None and Path(owner[1]).read_bytes() == data:
                continue  # unchanged copy of the owner's file: the sweep relinks it
        except OSError:
            continue
        if foreign:
            file = Path(shown or directory) / rel
            why = f"the composite links to {foreign}, outside the layer set of its record"
            if writer.soft:
                writer._note("blocked", f"composite {name}/{directory.name}/{rel}", why, 2, path)
            else:
                writer.conflict(f"{file}: {why}; nothing written")
                print(f"[info] {file}: the edit is in {path}; restore the layer (machine config, checkout) and push again, or copy the "
                      "edit into the layer by hand (git), delete that file and run `skillsync link`")
            continue
        if owner is not None:
            layer = owner[0]
        elif writer.to_layer:
            layer = layerset.get(writer.to_layer) or writer.layerset.get(writer.to_layer)
        else:
            layer = layerset.skill_new_file_owner(name)

        def relink(path=path, layer=layer, rel=rel):
            target = os.path.abspath(layer.root / "skills" / name / rel)
            path.unlink()
            os.symlink(target, path)

        if writer.plan(layer, f"skills/{name}/{rel}", data, f"composite {name}/{directory.name}/{rel}", relink,
                       file=Path(shown or directory) / rel):
            planned += 1
    return planned


def _regular_files(directory: Path) -> list:
    """Regular files of a composite directory (an editor's save over a link, or a new file); [] without the directory."""
    if not directory.is_dir() or directory.is_symlink():
        return []
    return _composite_entries(directory)[1]


def _composite_records(project_dir) -> list:
    """[(layer ids of the derived set or None for the rule's set, skill, hash)] of a project in both registries
    (`.projects.json` first, then `.projects.lang.json`; K22). Unsafe names and hashes are left out."""
    if project_dir is None:
        return []
    root = _layers_module().composed_root()
    key = str(Path(project_dir).resolve())
    entries = [(None, _read_registry(root / COMPOSED_REGISTRY).get(key, {}))]
    for item, value in sorted(_read_registry(root / COMPOSED_LANG_REGISTRY).items()):
        if _lang_project(item) == key:
            ids = tuple(item[len(key) + 1:].split(","))
            if all(_VARIANT_ID.fullmatch(layer_id) for layer_id in ids):
                entries.append((ids, value))
    return [(ids, name, digest) for ids, value in entries for name, digest in sorted(value.items())
            if safe_skill_name(name) and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest)]


def _project_composite_links(project_dir) -> list:
    """[(link, composite directory, skill)] of the skill links of ONE project (`.github`, `.claude`, `.agents`) that point
    into the composite cache (K22 item 3, scoped to the project)."""
    if project_dir is None:
        return []
    root = _layers_module().composed_root()
    real_root = Path(os.path.realpath(root))
    found = []
    for host in (".github", ".claude", ".agents"):
        directory = Path(project_dir) / host / "skills"
        try:
            entries = sorted(directory.iterdir()) if directory.is_dir() else []
        except OSError as exc:
            print(f"[warn] Cannot scan {directory} for composite links ({exc})")
            continue
        for entry in entries:
            if not boundary.is_link(entry):
                continue
            try:
                parts = Path(os.path.realpath(entry)).relative_to(real_root).parts
            except (OSError, ValueError):
                continue
            derived = bool(parts) and parts[0] == COMPOSED_DERIVED_DIR
            tail = parts[1:] if derived else parts
            if len(tail) != 2 or tail[0].startswith("."):
                continue
            base = root / COMPOSED_DERIVED_DIR if derived else root
            found.append((entry, base / tail[0] / tail[1], tail[0]))
    return found


def _variant_layerset(layerset, ids):
    """LayerSet of a recorded composite variant of the project of `layerset` (C2, K21): `ids` None = the set of the rule,
    else the derived set of those ids. LayerError (ValueError) when it cannot be rebuilt; a set that is not the rule's
    (`--layer`) is never completed from the machine config, so another record than its own ids cannot be rebuilt."""
    layers = _layers_module()
    wanted = tuple(ids or ())
    if wanted and tuple(layerset.ids) == wanted:
        return layerset
    if wanted and layerset.origin != "rule":
        raise layers.LayerError(f"the record has the layers {list(wanted)}, the command runs with {layerset.ids} (`--layer`)", "bad-variant")
    project_set = layerset
    if layerset.origin == "rule" and layerset.project is not None:
        project_set = layers.resolve_layers(layerset.project, config=layerset.config)
    rule = layers.file_layerset(project_set, None)[0]
    if not wanted:
        return rule
    for known in (project_set, rule):
        if tuple(known.ids) == wanted:
            return known
    return layers.layerset_from_ids(project_set.config, wanted, project=project_set.project, rule=project_set.rule,
                                    matched_path=project_set.matched_path, rule_ids=rule.ids)


def adopt_composite_files(layerset, name: str, variant=None) -> None:
    """Rebuild-time adoption (`link`/`watch`, K4): regular files in this project's previous composites of `name` (recorded
    in either registry, K22) and in the current one are written to their owner after leakcheck, one file at a time, with
    the layer set of the variant each composite was made from; what cannot be adopted (leak, read-only or core owner,
    detached HEAD) is moved to `.orphans` by the sweep. A linked composite without a record is only reported (K21 a).
    A second, different edit of a layer file adopted already in this command is not written over the first one."""
    current = tuple(variant) if variant else None   # `variant`: layer ids of a derived set, resolved by the caller (None = the rule's set)
    wanted = {}   # composite directory -> variant it was made from
    for ids, skill, digest in _composite_records(layerset.project):
        if skill == name:
            wanted.setdefault(composite_root(ids) / name / digest, ids)
    try:
        files = layerset.skill_files(name)
    except ValueError:
        return
    if len({layer.id for layer, _path in files.values()}) > 1:
        wanted[composite_root(variant) / name / composite_hash(files)] = current
    for link, directory, skill in _project_composite_links(layerset.project):
        if skill != name or directory in wanted:
            continue
        for rel in _regular_files(directory):
            if (directory, rel) not in _unrecorded_warned:
                _unrecorded_warned.add((directory, rel))
                print(f"[warn] {layerset.project}: {(link / rel).relative_to(layerset.project).as_posix()}: "
                      f"no composite record for {name}; not adopted{stays_in(directory / rel)}")
    directories = [item for item in wanted if _regular_files(item)]
    if not directories:
        return
    acquire_composed_lock()
    for directory in directories:
        try:
            owners = layerset if wanted[directory] == current else _variant_layerset(layerset, wanted[directory])
        except ValueError as exc:
            for rel in _regular_files(directory):
                if (directory, rel) not in _unrecorded_warned:
                    _unrecorded_warned.add((directory, rel))
                    print(f"[warn] {directory}: not adopted ({exc}){stays_in(directory / rel)}")
            continue
        writer = LayerWriter(owners, soft=True)
        for rel in _regular_files(directory):
            plan_composite_adoption(owners, name, directory, writer, rels={rel})
            planned = {}
            for key, (layer, data, label, *_rest) in list(writer.planned.items()):
                place = (os.path.realpath(layer.root), key[1])
                if _adopted_in_run.get(place, data) != data:
                    print(f"[warn] {label}: {layer.id}:{key[1]} was also changed differently in another copy; "
                          f"not adopted{stays_in(directory / rel)}")
                    del writer.planned[key]
                else:
                    planned[place] = data
            written = len(writer.written)
            writer.commit()  # per file: one leak does not orphan the clean files
            if len(writer.written) > written:
                _adopted_in_run.update(planned)


def _load_registry_file(path: Path) -> dict:
    """A composite registry as written; {} only when the file does not exist. An existing file that cannot be read (OSError) or is damaged
    (not JSON, not a mapping of mappings) raises: whoever writes the registries or collects composites must not take it for an empty one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(data, dict) or not all(isinstance(value, dict) for value in data.values()):
        raise ValueError("not a mapping of mappings")
    return data


def _read_registry(path: Path) -> dict:
    """For readers that delete nothing: an unreadable or damaged registry has no entries, a damaged entry is left out."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {key: value for key, value in data.items() if isinstance(value, dict)} if isinstance(data, dict) else {}


def _lang_project(key: str) -> str | None:
    """Project path of a `.projects.lang.json` key (`<project>#<ids>`, split at the last `#`); None for a malformed key."""
    project, separator, ids = key.rpartition("#")
    return project if separator and project and ids else None


def update_composites(project_dir: Path, used: dict, dry_run: bool = False, collect: bool = True) -> None:
    """Record the composites of a project (`<cache>/composed/.projects.json` for the set equal to the rule's set,
    `.projects.lang.json` for derived sets) and, after `link` (`collect`), remove every `<hash>` no recorded project
    uses and no live link points to; `.orphans` are never removed. Nothing is written to the cache when no composite
    is involved. `used` = `{variant_key(project, ids): {skill: hash}}` (K22)."""
    if dry_run:
        return
    root = _layers_module().composed_root()
    registry_path = root / COMPOSED_REGISTRY
    lang_path = root / COMPOSED_LANG_REGISTRY
    if not used and not _project_registered(registry_path, lang_path, project_dir):
        # No composite and no registry entry: nothing to record or drop, so no lock (a foreign lock must
        # not turn a fully linked project into BLOCKED); unused hashes are collected by projects using the cache.
        return
    acquire_composed_lock()
    try:
        _update_registry(root, registry_path, project_dir, used, collect)
    finally:
        release_composed_lock()


def _project_registered(registry_path: Path, lang_path: Path, project_dir: Path) -> bool:
    """True when the project has an entry in `.projects.json` or any entry `<project>#<ids>` in `.projects.lang.json`."""
    key = str(Path(project_dir).resolve())
    if registry_path.is_file() and key in _read_registry(registry_path):
        return True
    return lang_path.is_file() and any(_lang_project(item) == key for item in _read_registry(lang_path))


def _live_composite_links(root: Path, projects):
    """{(directory, skill, hash)} of composites some project still links to (K22 item 3): `directory` is `""` for
    `composed/<skill>/<hash>` and `".en"` for `composed/.en/<skill>/<hash>`. Scans `.github/skills`, `.claude/skills` and
    `.agents/skills` of the projects; a link (or junction) is followed to its real target. Fail-closed: a directory or
    a link that cannot be read (`OSError`) makes the scan unknown, so None is returned and the caller collects nothing."""
    live = set()
    real_root = Path(os.path.realpath(root))
    for project in projects:
        for host in (".github", ".claude", ".agents"):
            directory = Path(project) / host / "skills"
            try:
                entries = list(directory.iterdir()) if directory.is_dir() else []
            except OSError as exc:
                print(f"[warn] Cannot scan {directory} for live composite links ({exc}); composites are not collected")
                return None
            for entry in entries:
                try:
                    parts = Path(os.path.realpath(entry)).relative_to(real_root).parts
                except ValueError:
                    continue
                except OSError as exc:
                    print(f"[warn] Cannot resolve {entry} ({exc}); composites are not collected")
                    return None
                if len(parts) >= 3 and parts[0] == COMPOSED_DERIVED_DIR:
                    live.add((COMPOSED_DERIVED_DIR, parts[1], parts[2]))
                elif len(parts) >= 2 and not parts[0].startswith("."):
                    live.add(("", parts[0], parts[1]))
    return live


def _collect_composites(base: Path, live: dict) -> None:
    """Remove `<skill>/<hash>` under `base` that is not in `live` ({skill: {hash}}); names with a dot, links and `.orphans` stay."""
    for skill_dir in sorted(base.iterdir()):
        if skill_dir.name.startswith(".") or skill_dir.is_symlink() or not skill_dir.is_dir():
            continue
        for child in sorted(skill_dir.iterdir()):
            if child.is_symlink() or not child.is_dir() or child.name.endswith(".orphans"):
                continue
            if child.name in live.get(skill_dir.name, ()):
                continue
            _sweep_composite(child, {}, {})
            if not any(child.iterdir()):
                child.rmdir()
        if not any(skill_dir.iterdir()):
            skill_dir.rmdir()


def _write_registry(registry_path: Path, registry: dict, create: bool = True) -> None:
    text = json.dumps(registry, indent=2, sort_keys=True) + "\n"
    if registry_path.is_file():
        if registry_path.read_text(encoding="utf-8") == text:
            return
    elif not create:
        return
    registry_path.parent.mkdir(parents=True, exist_ok=True)
    temporary = registry_path.with_name(registry_path.name + f".tmp-{os.getpid()}")
    write_text_lf(temporary, text)
    os.replace(temporary, registry_path)


def _split_used(key: str, used: dict) -> tuple[dict, dict]:
    """(`{skill: hash}` of the rule's set, `{variant key: {skill: hash}}` of the derived sets) for the project `key`.
    Fail-closed (collection deletes data): a wrong shape (the old flat `{skill: hash}`, a key of another project, a value
    that is not `{str: str}`) is a ValueError, never an empty result that would drop the project from the link scan."""
    if not isinstance(used, dict):
        raise ValueError(f"Composite usage must be a dict {{variant key: {{skill: hash}}}}, got {type(used).__name__}")
    base: dict = {}
    derived: dict = {}
    for item, value in used.items():
        if not isinstance(item, str) or not isinstance(value, dict) \
                or not all(isinstance(skill, str) and isinstance(digest, str) for skill, digest in value.items()):
            raise ValueError(f"Composite usage entry {item!r} is not {{skill: hash}} of a variant key")
        if item == key:
            base = value
        elif item.startswith(key + "#") and _lang_project(item) == key:
            derived[item] = value
        else:
            raise ValueError(f"Composite usage key {item!r} does not belong to project {key!r}")
    return base, derived


def _update_registry(root: Path, registry_path: Path, project_dir: Path, used: dict, collect: bool) -> None:
    lang_path = registry_path.with_name(COMPOSED_LANG_REGISTRY)
    key = str(project_dir.resolve())
    base_used, derived_used = _split_used(key, used)
    loaded = []
    for path in (registry_path, lang_path):   # both are read before either is written (fail-closed: collection deletes data)
        try:
            loaded.append(_load_registry_file(path))
        except (OSError, ValueError) as exc:
            print(f"[warn] {path}: the composite registry cannot be read ({exc}); the registries are not updated and composites are "
                  "not collected. Repair or restore the registry file first. If you delete it instead, run `skillsync link` without a path and "
                  "then `skillsync link <project>` for every project outside discover_paths, or their composites in composed/ and "
                  "composed/.en will be removed")
            return
    registry, lang = loaded
    if collect:
        if base_used:
            registry[key] = dict(sorted(base_used.items()))
        else:
            registry.pop(key, None)
        lang = {item: value for item, value in lang.items() if _lang_project(item) != key}
        lang.update({item: dict(sorted(value.items())) for item, value in derived_used.items() if value})
    else:
        if base_used:
            registry[key] = dict(sorted({**registry.get(key, {}), **base_used}.items()))
        for item, value in derived_used.items():
            if value:
                lang[item] = dict(sorted({**lang.get(item, {}), **value}.items()))
    registry = {path: value for path, value in sorted(registry.items()) if Path(path).is_dir()}
    lang = {item: value for item, value in sorted(lang.items()) if _lang_project(item) and Path(_lang_project(item)).is_dir()}
    # Records first, collection after: a failed write leaves the directories (and so the live links) alone.
    _write_registry(registry_path, registry)
    _write_registry(lang_path, lang, create=bool(lang))
    if collect and root.is_dir():
        # A directory a live link points to is never removed, whatever the registries say (K22 item 3); the project
        # being linked is always scanned, even when no registry entry is left for it.
        links = _live_composite_links(root, {key, *registry, *(_lang_project(item) for item in lang)})
        if links is None:
            return
        for directory, entries in (("", registry.values()), (COMPOSED_DERIVED_DIR, lang.values())):
            live = {}
            for value in entries:
                for skill, digest in value.items():
                    live.setdefault(skill, set()).add(digest)
            for place, skill, digest in links:
                if place == directory:
                    live.setdefault(skill, set()).add(digest)
            base = root / directory if directory else root
            if base.is_dir() and not base.is_symlink():
                _collect_composites(base, live)
                if directory and not any(base.iterdir()):
                    base.rmdir()


def build_claude_agents(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    # .claude/agents/ is NOT fully owned by skillsync (projects keep hand-written agents
    # there), so only library symlinks / untouched managed copies are cleaned or replaced.
    if not claude_enabled(manifest):
        return
    agent_names = resolve_roles(manifest, config)
    layerset = config_layers(config)
    agents_target = project_dir / ".claude" / "agents"
    if not agent_names and not agents_target.exists():
        return

    method = (manifest.get("sync") or {}).get("method", "symlink")
    state = load_state(project_dir)
    with boundary.step():
        prune_managed(agents_target, "claude-agent", {f"{a}.md" for a in agent_names}, managed_roots(layerset), state, dry_run)

    for agent in agent_names:
        found = file_set(project_dir, manifest, config, f".claude/agents/{agent}.md").layerset.resolve(f"agents/{agent}.md")   # Z4, K9d: the set of this file
        if found is None:
            print(f"[warn] Missing agent in library: {agent}")
            continue
        with boundary.step():
            place(Source(found[1], owners={"": found[0].id}), agents_target / f"{agent}.md", method, state,
                  f"claude-agent:{agent}.md", False, dry_run)
    save_state(project_dir, state, dry_run)


def build_claude_skills(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    # Same ownership rule as build_claude_agents: never touch hand-written skills.
    if not claude_enabled(manifest):
        return

    skills = project_skills(manifest, config)
    skills_target = project_dir / ".claude" / "skills"
    if not skills and not skills_target.exists():
        return

    method = (manifest.get("sync") or {}).get("method", "symlink")
    state = load_state(project_dir)
    with boundary.step():
        prune_managed(skills_target, "claude-skill", set(skills), managed_roots(config_layers(config)), state, dry_run)

    for skill in skills:
        src = file_skill_source(project_dir, manifest, config, f".claude/skills/{skill}", skill, method, dry_run)
        if src is None:
            print(f"[warn] Missing skill in library: {skill}")
            continue
        with boundary.step():
            place(src, skills_target / skill, method, state, f"claude-skill:{skill}", False, dry_run)
    save_state(project_dir, state, dry_run)


OUTPUT_STYLES = ("karta.md",)
OUTPUT_STYLE_KEY = "claude-output-style"


def build_claude_output_styles(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    """`claude.output_styles: true`: managed COPIES of the library styles in `.claude/output-styles/` (never links, never a foreign file or link, never
    the setting `outputStyle`). Otherwise (key off, absent, `claude: false`) only OUR copy of each listed style goes, nothing else in the directory is
    read or touched: untouched by state, or (no state entry) equal byte for byte to the library and not tracked by git (rule B1). Without the key and
    without such a file there is nothing to read or write (K8)."""
    from . import claude_manifest
    target = project_dir / ".claude" / "output-styles"
    wanted = claude_manifest.output_styles(manifest)
    if not wanted and not any((target / name).is_file() and not (target / name).is_symlink() for name in OUTPUT_STYLES):
        return
    if target.is_symlink() or (target.exists() and not target.is_dir()):
        if wanted:
            print(f"[warn] Skipping {target}: not a directory; output styles are not installed")
        return
    layerset = config_layers(config)
    state = load_state(project_dir)
    entries = []
    for name in OUTPUT_STYLES:
        dest = target / name
        key = f"{OUTPUT_STYLE_KEY}:{name}"
        found = layerset.resolve(f"output-styles/{name}")
        if wanted:
            if found is None:
                print(f"[warn] Missing output style in library: {name} (core layer)")
                continue
            if dest.is_symlink():
                with boundary.step():
                    boundary.check(dest)   # D1 K1: a link out of the project is refused (exit 1); a link inside it is skipped as before
                    print(f"[warn] Skipping {dest}: a link is not managed by skillsync; to let skillsync manage it, delete it and run `skillsync link` again")
                continue
            with boundary.step():
                place(Source(found[1], owners={"": found[0].id}), dest, "copy", state, key, False, dry_run)
            if copy_tracked(state, key) and dest.is_file() and not dest.is_symlink():
                entries.append(f"output-styles/{name}")
            continue
        if not dest.is_file() or dest.is_symlink():
            continue
        if copy_tracked(state, key):
            ours = copy_untouched(dest, state, key)
        else:   # without a state entry the copy is ours only when it equals the library byte for byte and git does not track it
            try:
                ours = found is not None and dest.read_bytes() == Path(found[1]).read_bytes() and not is_tracked(dest)
            except OSError:
                ours = False
        if not ours:
            continue
        with boundary.step():
            boundary.check(dest, "removal")
            if dry_run:
                print(f"[dry-run] Would remove obsolete: {name}")
                continue
            remove_item(dest)
            drop_copy(state, key)
            print(f"[clean] Removed obsolete: {name}")
    save_state(project_dir, state, dry_run)
    if wanted:
        ensure_claude_gitignore(project_dir / ".claude", entries, dry_run=dry_run)
    elif not dry_run and target.is_dir():
        boundary.remove_empty_dir(target)   # only when empty: a user's files keep the directory


def build_claude_hooks(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    if not claude_enabled(manifest) or has_feature(manifest, config):
        return
    hooks_config = manifest.get("hooks") or {}
    if not hooks_config.get("stop_tests"):
        return

    found = config_layers(config).resolve("hooks/check-tests.py")  # hooks: core layer only
    if found is None:
        print("[warn] Missing hook script in library: hooks/check-tests.py (core layer)")
        return
    hook_src = found[1]

    dest = project_dir / ".claude" / "hooks" / "check-tests.py"
    boundary.check(dest)

    if dry_run:
        print(f"[dry-run] Would write: {dest}")
        return

    boundary.install_file(hook_src, dest, executable=True)


def build_stop_hook_entry(config: dict, test_command: str) -> dict:
    python_command = config.get("python_command", "python3")
    return {
        "matcher": "",
        "hooks": [
            {
                "type": "command",
                "command": shlex.join([python_command, ".claude/hooks/check-tests.py", test_command]),
                "timeout": 300,
            }
        ],
    }


def is_skillsync_test_hook(hook: dict) -> bool:
    if not isinstance(hook, dict) or hook.get("type") != "command":
        return False
    try:
        args = shlex.split(hook.get("command", "")) + hook.get("args", [])
    except (ValueError, TypeError):
        return False
    return len(args) >= 2 and args[1] == ".claude/hooks/check-tests.py"


CLOSURE_HOOK = ".claude/hooks/check-closure.py"


def closure_wanted(manifest: dict, config: dict) -> bool:
    """Hook zamkniecia planu (K17): projekty z `feature`, wylaczany przez `hooks.stop_closure: false`."""
    hooks_config = manifest.get("hooks")
    disabled = isinstance(hooks_config, dict) and hooks_config.get("stop_closure") is False
    return claude_enabled(manifest) and has_feature(manifest, config) and not disabled


def nudge_wanted(manifest: dict, config: dict) -> bool:
    """Przypomnienie dla modelu (PostToolUse `Agent|Task`): projekty z `feature`, wylaczane przez `hooks.plan_nudge: false`."""
    hooks_config = manifest.get("hooks")
    disabled = isinstance(hooks_config, dict) and hooks_config.get("plan_nudge") is False
    return claude_enabled(manifest) and has_feature(manifest, config) and not disabled


def progress_wanted(manifest: dict, config: dict) -> bool:
    """Przypomnienie o `checkpoints.md` (PostToolUse `git commit` i UserPromptSubmit): projekty z `feature`, wylaczane przez `hooks.progress_nudge: false`.
    Niezalezne od `hooks.plan_nudge`."""
    hooks_config = manifest.get("hooks")
    disabled = isinstance(hooks_config, dict) and hooks_config.get("progress_nudge") is False
    return claude_enabled(manifest) and has_feature(manifest, config) and not disabled


def progress_strict(manifest: dict, config: dict) -> bool:
    """`hooks.progress_nudge: strict`: dodatkowy wpis `Stop --progress` (jednorazowa blokada); domyslnie wylaczony."""
    hooks_config = manifest.get("hooks")
    return progress_wanted(manifest, config) and isinstance(hooks_config, dict) and hooks_config.get("progress_nudge") == "strict"


def copy_closure_script(project_dir: Path, config: dict, dry_run: bool = False) -> bool:
    """Kopiuje hook z biblioteki; True, gdy skrypt jest (w dry-run: bylby) na miejscu."""
    found = config_layers(config).resolve("hooks/check-closure.py")  # hooks: core layer only
    if found is None:
        print("[warn] Missing hook script in library: hooks/check-closure.py (core layer)")
        return False
    hook_src = found[1]
    dest = project_dir / CLOSURE_HOOK
    boundary.check(dest)
    if dry_run:
        print(f"[dry-run] Would write: {dest}")
        return True
    try:
        boundary.install_file(hook_src, dest, executable=True)
    except OSError as error:
        print(f"[warn] Could not write {dest}: {error}")
        return False
    return True


def remove_closure_script(project_dir: Path, dry_run: bool = False) -> None:
    # Kopia hooka jest nasza (osobna nazwa pliku w .claude/hooks); dowiazan nie ruszamy.
    dest = project_dir / CLOSURE_HOOK
    if dest.is_file() and not dest.is_symlink():
        boundary.check(dest, "removal")
        if dry_run:
            print(f"[dry-run] Would remove: {dest}")
            return
        try:
            boundary.remove(dest)
        except OSError as error:
            print(f"[warn] Could not remove {dest}: {error}")


def build_closure_hook_entry(config: dict, extra_args: tuple = ()) -> dict:
    # Korzen z git: $CLAUDE_PROJECT_DIR to katalog startu sesji, czesto podkatalog; brak skryptu konczy sie exit 0.
    python_command = shlex.quote(config.get("python_command", "python3"))
    # `--cli`: argv tego skillsync (jak w session-context), zeby hook wolal `plan-fresh` bez zgadywania PATH.
    from .selfcmd import hook_argv_json
    cli_args = shlex.join(["--cli", hook_argv_json(), *extra_args])
    command = (f'f="$(git -C "${{CLAUDE_PROJECT_DIR:-.}}" rev-parse --show-toplevel 2>/dev/null)/{CLOSURE_HOOK}"; '
               f'if [ -f "$f" ]; then {python_command} "$f" {cli_args}; fi')
    return {"matcher": "", "hooks": [{"type": "command", "command": command, "timeout": 10}]}


def build_nudge_hook_entry(config: dict) -> dict:
    """Wpis PostToolUse tego samego skryptu: matcher `Agent|Task`, timeout 5 s (skrypt sam trzyma termin 3 s)."""
    entry = build_closure_hook_entry(config)
    return {"matcher": "Agent|Task", "hooks": [{**entry["hooks"][0], "timeout": 5}]}


PROGRESS_FLAG = "--progress"


def build_progress_hook_entries(config: dict) -> dict:
    """Wpisy przypomnienia o postepie, oznaczone argumentem `--progress`: PostToolUse (`Bash`, filtr `git commit *`), UserPromptSubmit
    i (tylko `strict`) Stop."""
    command = build_closure_hook_entry(config, (PROGRESS_FLAG,))["hooks"][0]["command"]
    hook = {"type": "command", "command": command, "timeout": 5}
    return {"PostToolUse": {"matcher": "Bash", "hooks": [{**hook, "if": "Bash(git commit *)"}]},
            "UserPromptSubmit": {"matcher": "", "hooks": [hook]},
            "Stop": {"matcher": "", "hooks": [hook]}}


def closure_gitignore_entries(manifest: dict, config: dict) -> list[str]:
    if not (closure_wanted(manifest, config) or nudge_wanted(manifest, config) or progress_wanted(manifest, config)):
        return []
    return ["hooks/check-closure.py", "settings.local.json", "settings.local.json.skillsync-backup"]


def _closure_script_hook(hook: dict) -> bool:
    return (isinstance(hook, dict) and hook.get("type") == "command"
            and CLOSURE_HOOK in str(hook.get("command", "")))


def is_progress_hook(hook: dict) -> bool:
    """Wpis przypomnienia o postepie: ten sam skrypt z argumentem `--progress`."""
    return _closure_script_hook(hook) and re.search(rf"\s{PROGRESS_FLAG}(?:;|\s|$)", str(hook.get("command", ""))) is not None


def is_closure_hook(hook: dict) -> bool:
    """Wpis Stop albo PostToolUse `Agent|Task` tego skryptu; wpisy `--progress` maja osobny rozpoznawacz."""
    return _closure_script_hook(hook) and not is_progress_hook(hook)


def is_tracked(path: Path) -> bool:
    """Czy plik jest sledzony przez git; brak gita, blad lub timeout to 'nie'."""
    try:
        result = subprocess.run(["git", "-C", str(path.parent), "ls-files", "--error-unmatch", path.name],
                                capture_output=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def merge_closure_settings(project_dir: Path, manifest: dict, config: dict, want: bool,
                           dry_run: bool = False) -> bool:
    """Dopisuje (`want`) albo usuwa wpis Stop; True, gdy po wywolaniu nie zostaje w pliku nasz wpis.

    Wpis trafia do ignorowanego settings.local.json (settings.json bywa sledzony); cudze hooki i uprawnienia
    zostaja. Blad pliku to [warn], nigdy wyjatek, zeby `link` szedl dalej."""
    entry = build_closure_hook_entry(config) if want else None   # the entry is needed only for adding (the early exits come first, as before)
    same = hooksync.closure_same(entry, is_closure_hook) if want else None   # `--cli` differs between checkouts: not compared, but required
    return hooksync.merge_entry(project_dir / ".claude" / "settings.local.json", "Stop", entry, is_closure_hook, want, dry_run, same=same)


def merge_nudge_settings(project_dir: Path, manifest: dict, config: dict, want: bool, dry_run: bool = False) -> bool:
    """Jak `merge_closure_settings`, dla wpisu PostToolUse (matcher `Agent|Task`); kopia `earliest`, bo wpis Stop pisze pierwszy."""
    entry = build_nudge_hook_entry(config) if want else None
    same = hooksync.closure_same(entry, is_closure_hook) if want else None
    if same is not None:
        base = same
        same = lambda groups: base(groups) and all(group.get("matcher") == entry["matcher"] for group in groups
                                                   if any(is_closure_hook(hook) for hook in group.get("hooks", [])))
    return hooksync.merge_entry(project_dir / ".claude" / "settings.local.json", "PostToolUse", entry, is_closure_hook, want, dry_run,
                                backup="earliest", same=same)


def merge_progress_settings(project_dir: Path, config: dict, event: str, want: bool, dry_run: bool = False) -> bool:
    """Jak `merge_nudge_settings`, dla wpisow `--progress` (`event`: PostToolUse albo UserPromptSubmit); porownuje tez matcher i filtr `if`."""
    entry = build_progress_hook_entries(config)[event] if want else None
    same = hooksync.closure_same(entry, is_progress_hook) if want else None
    if same is not None:
        base = same
        same = lambda groups: base(groups) and all(group.get("matcher") == entry["matcher"] for group in groups
                                                   if any(is_progress_hook(hook) for hook in group.get("hooks", [])))
    return hooksync.merge_entry(project_dir / ".claude" / "settings.local.json", event, entry, is_progress_hook, want, dry_run,
                                backup="earliest", same=same)


def sync_closure_hook(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    """Skrypt i wpisy (Stop, PostToolUse, UserPromptSubmit) sa spojne: wpis tylko przy skrypcie, a skrypt znika dopiero po usunieciu wszystkich wpisow."""
    if not claude_enabled(manifest):
        return
    stop, nudge, progress = closure_wanted(manifest, config), nudge_wanted(manifest, config), progress_wanted(manifest, config)
    present = copy_closure_script(project_dir, config, dry_run) if stop or nudge or progress else False
    stop_gone = merge_closure_settings(project_dir, manifest, config, stop and present, dry_run)
    nudge_gone = merge_nudge_settings(project_dir, manifest, config, nudge and present, dry_run)
    post_gone = merge_progress_settings(project_dir, config, "PostToolUse", progress and present, dry_run)
    prompt_gone = merge_progress_settings(project_dir, config, "UserPromptSubmit", progress and present, dry_run)
    strict_gone = merge_progress_settings(project_dir, config, "Stop", progress_strict(manifest, config) and present, dry_run)
    if not (stop or nudge or progress) and stop_gone and nudge_gone and post_gone and prompt_gone and strict_gone:
        remove_closure_script(project_dir, dry_run)


def guard_mode(manifest: dict, config: dict) -> str:
    """`deny` | `off` of the delete guard hook (explicit manifest value, else `deny` for agent-flow projects)."""
    if not claude_enabled(manifest):
        return "off"
    return guardhook.effective_mode(manifest, project_skills(manifest, config))


def guard_tests_config(manifest: dict, config: dict) -> dict | None:
    """The test commands part of the guard hook (`None` when it is not active: mode off, or the hook script does not read it yet)."""
    if not claude_enabled(manifest):
        return None
    return guardhook.tests_config(manifest, project_skills(manifest, config))


def guard_wanted(manifest: dict, config: dict) -> bool:
    """The hook entry and script are always wanted while Claude is enabled: the ban on AI attribution is not optional
    and does not depend on the delete guard or the test commands part."""
    return claude_enabled(manifest)


def guard_gitignore_entries(manifest: dict, config: dict) -> list[str]:
    if not guard_wanted(manifest, config):
        return []
    entries = ["hooks/guard-commands.py", "hooks/attribution-patterns.json", "settings.local.json", "settings.local.json.skillsync-backup"]
    if guard_tests_config(manifest, config) is not None:
        entries[2:2] = ["hooks/guard-tests.py", "hooks/test-tools.json"]
    if guardhook.secrets_config(manifest) is not None:
        entries.insert(entries.index("settings.local.json"), "hooks/secret-files.json")
    return entries


def copy_guard_script(project_dir: Path, config: dict, dry_run: bool = False) -> bool:
    found = config_layers(config).resolve("hooks/guard-commands.py")  # hooks: core layer only
    if found is None:
        print("[warn] Missing hook script in library: hooks/guard-commands.py (core layer)")
        return False
    dest = project_dir / guardhook.GUARD_HOOK
    boundary.check(dest)
    if dry_run:
        print(f"[dry-run] Would write: {dest}")
        return True
    try:
        boundary.install_file(found[1], dest, executable=True)
    except OSError as error:
        print(f"[warn] Could not write {dest}: {error}")
        return False
    return True


def copy_attribution_data(project_dir: Path, dry_run: bool = False) -> bool:
    """The patterns of the ban on AI attribution (a copy of the package data, the one source) next to the hook script. False when missing:
    the attribution part of the hook then stays silent and `doctor` reports it."""
    source = Path(__file__).resolve().parent / "data" / "attribution-patterns.json"
    dest = project_dir / guardhook.ATTRIBUTION_HOOK
    if not source.is_file():
        print("[warn] Missing attribution patterns in the package: data/attribution-patterns.json")
        return False
    boundary.check(dest)
    if dry_run:
        print(f"[dry-run] Would write: {dest}")
        return True
    try:
        boundary.install_file(source, dest)
    except OSError as error:
        print(f"[warn] Could not write {dest}: {error}")
        return False
    return True


def copy_secret_data(project_dir: Path, dry_run: bool = False) -> bool:
    """The list of files with secrets (a copy of the package data, the one source of the host rules too) next to the hook script. False when missing:
    the hook then lets reads through with a message and `doctor` reports an error."""
    source = guardhook.SECRETS_DATA
    dest = project_dir / guardhook.SECRETS_HOOK
    if not source.is_file():
        print("[warn] Missing list of files with secrets in the package: data/secret-files.json")
        return False
    boundary.check(dest)
    if dry_run:
        print(f"[dry-run] Would write: {dest}")
        return True
    try:
        boundary.install_file(source, dest)
    except OSError as error:
        print(f"[warn] Could not write {dest}: {error}")
        return False
    return True


def remove_guard_script(project_dir: Path, dry_run: bool = False) -> None:
    for name in (guardhook.GUARD_HOOK, guardhook.TESTS_HOOK, guardhook.TOOLS_HOOK, guardhook.ATTRIBUTION_HOOK, guardhook.SECRETS_HOOK):
        dest = project_dir / name
        if dest.is_file() and not dest.is_symlink():
            boundary.check(dest, "removal")
            if dry_run:
                print(f"[dry-run] Would remove: {dest}")
                continue
            try:
                boundary.remove(dest)
            except OSError as error:
                print(f"[warn] Could not remove {dest}: {error}")


def copy_test_files(project_dir: Path, config: dict, dry_run: bool = False) -> bool:
    """The test commands part of the hook: the classifier (library, core layer) and the table of the tools (a copy of the package data, the one source of
    `test_run.detect_tool`) next to the hook script. False when something is missing: the part then stays silent (the hook reads nothing it cannot find)."""
    found = config_layers(config).resolve("hooks/guard-tests.py")
    table = Path(__file__).resolve().parent / "data" / "test_tools.json"
    if found is None or not table.is_file():
        print("[warn] Missing test commands hook files (hooks/guard-tests.py in the core layer, data/test_tools.json in the package)")
        return False
    ok = True
    for source, name in ((found[1], guardhook.TESTS_HOOK), (table, guardhook.TOOLS_HOOK)):
        dest = project_dir / name
        boundary.check(dest)
        if dry_run:
            print(f"[dry-run] Would write: {dest}")
            continue
        try:
            boundary.install_file(source, dest)
        except OSError as error:
            print(f"[warn] Could not write {dest}: {error}")
            ok = False
    return ok


def remove_test_files(project_dir: Path, dry_run: bool = False) -> None:
    for name in (guardhook.TESTS_HOOK, guardhook.TOOLS_HOOK):
        dest = project_dir / name
        if dest.is_file() and not dest.is_symlink():
            boundary.check(dest, "removal")
            if dry_run:
                print(f"[dry-run] Would remove: {dest}")
                continue
            try:
                boundary.remove(dest)
            except OSError as error:
                print(f"[warn] Could not remove {dest}: {error}")


def merge_guard_settings(project_dir: Path, manifest: dict, config: dict, want: bool, dry_run: bool = False) -> bool:
    """Adds (`want`) or removes our PreToolUse entry in the ignored settings.local.json; foreign hooks and permissions stay.
    True when no entry of ours remains after the call. The earliest backup is kept (the closure hook writes the same file first); a tracked file is never written."""
    settings_path = project_dir / guardhook.SETTINGS
    if not want and not settings_path.exists():
        return True
    if want:   # the host setting that switches AI attribution off: always our value (hooksync writes it as `extra`)
        existing = hooksync.peek_settings(settings_path)
        pre = ((existing or {}).get("hooks") or {}).get("PreToolUse", [])
        if existing is not None and "attribution" in existing and existing["attribution"] != guardhook.ATTRIBUTION_SETTING \
                and not guardhook.attribution_state(existing["attribution"]) and hooksync.groups_valid(pre):
            print(f"[warn] {settings_path}: `attribution` switched on, set to the empty form (the ban on AI attribution cannot be turned off)")
    _, allow, _ = guardhook.hook_settings(manifest)
    entry = guardhook.hook_entry(config.get("python_command", "python3"), guard_mode(manifest, config), allow, guard_tests_config(manifest, config),
                                 hooksync.commit_mode(manifest, project_skills(manifest, config)),
                                 guardhook.publish_config(manifest, project_dir), guardhook.secrets_config(manifest)) if want else None
    return hooksync.merge_entry(settings_path, "PreToolUse", entry, guardhook.is_guard_hook, want, dry_run, backup="earliest",
                                extra={"attribution": dict(guardhook.ATTRIBUTION_SETTING)} if want else None,
                                same=hooksync.guard_same(entry) if want else None,
                                secret_rules=manifest if want else None)   # the block of the secret rules changes in the same write as the arguments


def sync_guard_hook(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    """Script and entry stay consistent: the entry only with the script, the script goes after the entry is removed."""
    if not claude_enabled(manifest):
        return
    for reason in (guardhook.hook_settings(manifest)[2] + guardhook.test_settings(manifest)[3] + guardhook.publish_settings(manifest)[1]
                   + guardhook.secret_settings(manifest)[3] + guardhook.secret_warnings(manifest)):
        print(f"[warn] {reason}")
    if guard_wanted(manifest, config):
        copied = copy_guard_script(project_dir, config, dry_run)
        # D1 K1: a refused data file (reported, exit 1) must not skip the entry of the guard below
        with boundary.step():
            if copied:
                copy_attribution_data(project_dir, dry_run)   # a missing copy leaves the ban silent; doctor reports it
        with boundary.step():
            if guard_tests_config(manifest, config) is not None:
                copy_test_files(project_dir, config, dry_run)   # missing files: the test part stays silent, the delete guard is unaffected
            else:
                remove_test_files(project_dir, dry_run)
        secrets_on = guardhook.secrets_config(manifest) is not None
        with boundary.step():
            if copied and secrets_on:
                copy_secret_data(project_dir, dry_run)
        merge_guard_settings(project_dir, manifest, config, copied, dry_run)
        if not secrets_on:   # the data goes only when no installed entry asks for it any more
            command = guardhook.installed(project_dir / guardhook.SETTINGS)
            if dry_run or command is None or (command and guardhook.command_secrets(command) is None):
                hooksync.remove_script(project_dir, Path(guardhook.SECRETS_HOOK).name, dry_run)
    elif merge_guard_settings(project_dir, manifest, config, False, dry_run):
        remove_guard_script(project_dir, dry_run)


def merge_claude_settings(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    # Only our Stop command is managed; preserve custom commands, even in a shared group.
    if not claude_enabled(manifest):
        return
    hooks_config = manifest.get("hooks") or {}
    tests_config = manifest.get("tests") or {}
    test_command = tests_config.get("command")
    want_hook = hooks_config.get("stop_tests") and not has_feature(manifest, config)
    if want_hook and not test_command:
        print(f"[warn] hooks.stop_tests is enabled but tests.command is missing from the manifest: {project_dir}")
        return

    settings_path = project_dir / ".claude" / "settings.json"

    existing = {}
    if settings_path.exists():
        try:
            existing = json.loads(settings_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            print(f"[error] Invalid JSON in {settings_path}, skipping merge")
            return

    if not isinstance(existing, dict) or not isinstance(existing.get("hooks", {}), dict):
        print(f"[warn] Invalid hook settings structure: {settings_path}")
        return
    updated = dict(existing)
    hooks_section = dict(updated.get("hooks") or {})
    stop = hooks_section.get("Stop", [])
    if not isinstance(stop, list) or any(not isinstance(group, dict) or not isinstance(group.get("hooks", []), list) for group in stop):
        print(f"[warn] Invalid Stop settings structure: {settings_path}")
        return
    kept = []
    for group in stop:
        remaining = [hook for hook in group.get("hooks", []) if not is_skillsync_test_hook(hook)]
        if remaining or not group.get("hooks"):
            kept.append({**group, "hooks": remaining})
    if want_hook:
        kept.append(build_stop_hook_entry(config, test_command))
    if kept:
        hooks_section["Stop"] = kept
    else:
        hooks_section.pop("Stop", None)
    if hooks_section or "hooks" in existing:
        updated["hooks"] = hooks_section

    if updated == existing:
        return

    backup_path = settings_path.with_name(settings_path.name + ".skillsync-backup")
    boundary.check(settings_path)
    if settings_path.exists():
        boundary.check(backup_path)
    if dry_run:
        print(f"[dry-run] Would update: {settings_path}")
        return

    boundary.make_dirs(settings_path.parent)
    if settings_path.exists():
        boundary.write_text(backup_path, read_user_text(settings_path))

    boundary.write_text(settings_path, json_file_text(updated, read_user_text(settings_path) if settings_path.exists() else ""))
    print(f"Updated: {settings_path}")


def mcp_enabled(manifest: dict) -> bool:
    mcp_cfg = manifest.get("mcp")
    if mcp_cfg is False:
        return False
    if isinstance(mcp_cfg, dict) and mcp_cfg.get("enabled") is False:
        return False
    return True


def strip_jsonc(text: str) -> str:
    """Drop // and /* */ comments and trailing commas (VS Code's mcp.json is JSONC)."""
    out: list[str] = []
    i, n = 0, len(text)
    in_string = False
    while i < n:
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < n:
                out.append(text[i + 1])
                i += 2
                continue
            if ch == '"':
                in_string = False
            i += 1
            continue
        if ch == '"':
            in_string = True
        elif text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end == -1 else end
            continue
        elif text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
            continue
        elif ch in "}]":
            k = len(out) - 1
            while k >= 0 and out[k].isspace():
                k -= 1
            if k >= 0 and out[k] == ",":
                del out[k]
        out.append(ch)
        i += 1
    return "".join(out)


def vscode_server_to_claude(name: str, server: object) -> dict | None:
    """Translate one VS Code mcp.json server entry to the .mcp.json format, or None to skip."""
    if not isinstance(server, dict):
        print(f"[warn] .vscode/mcp.json: server '{name}' is not an object, skipping")
        return None
    if "${input:" in json.dumps(server):
        print(f"[warn] .vscode/mcp.json: server '{name}' uses ${{input:...}}, unsupported in .mcp.json - skipping")
        return None
    dropped = sorted(set(server) - set(MCP_SERVER_KEYS))
    if dropped:
        print(f"[info] .vscode/mcp.json: server '{name}': ignoring keys not supported in .mcp.json: {', '.join(dropped)}")
    converted = json.dumps({k: v for k, v in server.items() if k in MCP_SERVER_KEYS})
    # Claude Code starts stdio servers in the project root and expands ${VAR} from the environment.
    converted = converted.replace("${workspaceFolder}", ".")
    converted = re.sub(r"\$\{env:([^}]+)\}", r"${\1}", converted)
    return json.loads(converted)


def mcp_server_names(vscode_names: list[str]) -> dict[str, str]:
    """Map VS Code server ids (e.g. 'io.github.ChromeDevTools/chrome-devtools-mcp') to names
    usable in .mcp.json: last path segment, only [A-Za-z0-9_-]; the full sanitized id on collision."""
    def sanitize(value: str) -> str:
        return re.sub(r"[^A-Za-z0-9_-]", "-", value)

    short = {name: sanitize(name.rsplit("/", 1)[-1]) for name in vscode_names}
    counts: dict[str, int] = {}
    for value in short.values():
        counts[value] = counts.get(value, 0) + 1
    return {name: (value if counts[value] == 1 else sanitize(name)) for name, value in short.items()}


def desired_mcp_servers(project_dir: Path) -> tuple[dict, bool]:
    """Return (servers, authoritative). Servers come from .vscode/mcp.json when it defines
    any (authoritative: they override same-named .mcp.json entries); otherwise the defaults,
    which only fill in what is missing."""
    vscode_path = project_dir / ".vscode" / "mcp.json"
    if vscode_path.exists():
        try:
            data = json.loads(strip_jsonc(vscode_path.read_text(encoding="utf-8")))
        except (json.JSONDecodeError, OSError) as exc:
            print(f"[warn] Cannot read {vscode_path} ({exc}); falling back to default MCP servers")
        else:
            raw = (data.get("servers") or data.get("mcpServers") or {}) if isinstance(data, dict) else {}
            if isinstance(raw, dict) and raw:
                names = mcp_server_names(list(raw))
                converted = {names[name]: vscode_server_to_claude(name, server) for name, server in raw.items()}
                return {name: server for name, server in converted.items() if server is not None}, True
    return copy.deepcopy(DEFAULT_MCP_SERVERS), False


def build_claude_mcp(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False) -> None:
    # Creates/updates .mcp.json (Claude Code project-scoped MCP servers). Only the servers
    # skillsync derives are touched; other servers and top-level keys stay as the project has
    # them. Servers dropped from .vscode/mcp.json are NOT removed - delete them by hand.
    if not claude_enabled(manifest) or not mcp_enabled(manifest):
        return

    wanted, authoritative = desired_mcp_servers(project_dir)
    target = project_dir / ".mcp.json"

    existing: dict = {}
    if target.exists():
        try:
            existing = json.loads(target.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            print(f"[error] Invalid JSON in {target}, skipping")
            return
        if not isinstance(existing, dict) or not isinstance(existing.get("mcpServers", {}), dict):
            print(f"[error] Unexpected structure of {target}, skipping")
            return

    servers = dict(existing.get("mcpServers") or {})
    for name, server in wanted.items():
        former = [] if authoritative else FORMER_DEFAULT_MCP_SERVERS.get(name, [])
        if name in servers and not authoritative:
            if servers[name] not in former:
                continue  # the user's entry stays
            if server in (value for key, value in servers.items() if key != name):
                continue  # a former default of ours, but the current one is already under another name - do not duplicate it
        elif name not in servers and (server in servers.values() or any(value in former for value in servers.values())):
            continue  # identical config (also a former default) already present under another name - do not duplicate it
        servers[name] = server
    if not servers:
        return

    updated = dict(existing)
    updated["mcpServers"] = servers
    if updated != existing:
        boundary.check(target)
        if dry_run:
            print(f"[dry-run] Would write: {target}")
        else:
            boundary.write_text(target, json_file_text(updated, read_user_text(target) if target.exists() else ""))
            print(f"Updated: {target}")
    if not is_tracked(target):   # a `.mcp.json` tracked by git is not ignored (D5 B2); an existing entry stays
        ensure_root_gitignore(project_dir, dry_run=dry_run, entry=".mcp.json")


def claude_gitignore_entries(manifest: dict, config: dict) -> list[str]:
    # Per-entry (not whole-directory) so hand-written agents/skills stay visible to git.
    # No trailing slash on skills: git treats a symlink-to-dir as a file, not a directory.
    entries = [f"agents/{agent}.md" for agent in resolve_roles(manifest, config)]
    for skill in project_skills(manifest, config):
        entries.append(f"skills/{skill}")
    if (manifest.get("hooks") or {}).get("stop_tests"):
        entries.append("hooks/check-tests.py")
        entries.append("settings.json.skillsync-backup")
    return entries


def ensure_claude_gitignore(claude_dir: Path, entries: list[str], dry_run: bool = False) -> None:
    if not entries:
        return
    add_gitignore_entries(claude_dir / ".gitignore", entries, dry_run)


def link_project(manifest_path: Path, config: dict, dry_run: bool = False, layerset=None) -> int:
    """Generate the artefacts of one project from its LayerSet (`layerset`, else resolved from the
    machine config by the project path; `cmd_link` resolves and gates it first). Returns 1 when a write or removal was refused by the boundary
    of the project or an entry of `.github/skills` is in the way (D1 K1; the other artefacts are still generated), else 0."""
    manifest = load_yaml(manifest_path)
    project_dir = manifest_path.parent.parent
    if layerset is None:
        layerset = config.get(LAYERSET_KEY) or resolve_project_layers(project_dir, config)
    config = with_layers(config, layerset)
    _layer_links_cache.clear()
    _unrecorded_warned.clear()
    with boundary.project(project_dir) as ctx:
        try:
            _link_project(manifest, project_dir, config, dry_run)
        finally:
            release_composed_lock()
    return 1 if ctx.failed else 0


def uses_composed_cache(project_dir: Path, manifest: dict, config: dict, skills: list) -> bool:
    """True when `link` of this project will touch the composite cache: a skill with two or more owning
    layers or with a link inside (symlink mode), or a registry entry of the project (to update/drop)."""
    layers = _layers_module()
    root = layers.composed_root()
    if _project_registered(root / COMPOSED_REGISTRY, root / COMPOSED_LANG_REGISTRY, project_dir):
        return True
    if (manifest.get("sync") or {}).get("method", "symlink") == "copy" or symlinks_disabled():
        return False
    layerset = config_layers(config)
    sets = [layerset]   # the set of a file "to git" (Z4) can differ from the set of the machine: its skills may need a composite too
    chosen = _layers_module().file_layerset(layerset, manifest_language_key(manifest))[0]
    if chosen.ids != layerset.ids:
        sets.append(chosen)
    for name in skills:
        for one in sets:
            owners = {layer.id: layer for layer, _path in one.skill_files(name).values()}
            if len(owners) > 1 or any(skill_has_links(layer, name) for layer in owners.values()):
                return True
    return False


def _link_project(manifest: dict, project_dir: Path, config: dict, dry_run: bool) -> None:
    """Runs inside `boundary.project(project_dir)`: every step is one `boundary.step()`, so a refused write (already reported) does not stop
    the other artefacts of the project."""
    layerset = config_layers(config)
    skills = project_skills(manifest, config)
    if not dry_run and uses_composed_cache(project_dir, manifest, config, skills):
        acquire_composed_lock()  # before the first write: a timeout leaves the project untouched

    prepare_file_state(project_dir, manifest, config, "link")   # before the first write: the state does not depend on what `link` writes
    github_dir = project_dir / ".github"
    skills_target = github_dir / "skills"
    with boundary.step():
        boundary.check(skills_target)
        if not dry_run:
            boundary.make_dirs(skills_target)

    method = (manifest.get("sync") or {}).get("method", "symlink")

    state = load_state(project_dir)
    with boundary.step():
        prune_managed(skills_target, "github-skill", set(skills), managed_roots(layerset), state, dry_run, owned=True)

    for skill in skills:
        src = file_skill_source(project_dir, manifest, config, f".github/skills/{skill}", skill, method, dry_run)
        if src is None:
            print(f"[warn] Missing skill in library: {skill}")
            continue
        with boundary.step():
            place(src, skills_target / skill, method, state, f"github-skill:{skill}", True, dry_run)
    with boundary.step():
        save_state(project_dir, state, dry_run)

    def run(function, *args, **kwargs):
        with boundary.step():
            return function(*args, **kwargs)
        return None

    run(build_instructions, project_dir, manifest, config, dry_run=dry_run)
    run(build_cursor_rules, project_dir, manifest, config, dry_run=dry_run)
    mode = run(write_agents_block, project_dir, manifest, config, dry_run=dry_run) or "inline"
    run(build_claude_md, project_dir, manifest, config, dry_run=dry_run, mode=mode)
    if claude_enabled(manifest):
        run(build_claude_agents, project_dir, manifest, config, dry_run=dry_run)
        run(build_claude_skills, project_dir, manifest, config, dry_run=dry_run)
        run(build_claude_hooks, project_dir, manifest, config, dry_run=dry_run)
        run(build_claude_output_styles, project_dir, manifest, config, dry_run=dry_run)
        run(merge_claude_settings, project_dir, manifest, config, dry_run=dry_run)
        run(sync_closure_hook, project_dir, manifest, config, dry_run=dry_run)
        run(sync_guard_hook, project_dir, manifest, config, dry_run=dry_run)
        run(hooksync.sync_hooks, project_dir, manifest, config, dry_run=dry_run)
        run(hooksync.sync_secret_rules, project_dir, manifest, dry_run=dry_run)
        run(build_claude_mcp, project_dir, manifest, config, dry_run=dry_run)
        run(ensure_claude_gitignore, project_dir / ".claude", claude_gitignore_entries(manifest, config), dry_run=dry_run)
        run(ensure_claude_gitignore, project_dir / ".claude", closure_gitignore_entries(manifest, config), dry_run=dry_run)
        run(ensure_claude_gitignore, project_dir / ".claude", guard_gitignore_entries(manifest, config), dry_run=dry_run)
        run(ensure_claude_gitignore, project_dir / ".claude", hooksync.gitignore_entries(manifest, config), dry_run=dry_run)
    else:
        run(build_claude_output_styles, project_dir, manifest, config, dry_run=dry_run)   # `claude: false` removes our copy of a style
        run(hooksync.remove_ours, project_dir, dry_run=dry_run, config=config)   # `claude: false` removes every entry and script of ours (K10)
        run(hooksync.sync_secret_rules, project_dir, manifest, dry_run=dry_run)   # and the block of the secret rules
    run(hooksync.clean_leftovers, project_dir, dry_run=dry_run)
    run(ensure_gitignore, github_dir, dry_run=dry_run)
    run(build_codex, project_dir, manifest, config, dry_run=dry_run, mode=mode)
    run(ensure_link_on_open, project_dir, manifest, config, dry_run=dry_run)
    if has_feature(manifest, config) or guard_mode(manifest, config) != "off" or guard_tests_config(manifest, config) is not None \
            or hooksync.wanted(manifest, config):
        run(ensure_root_gitignore, project_dir, entry=".skillsync/", dry_run=dry_run)  # also the trail of delete-guard exceptions (the attribution ban takes none)
    update_composites(project_dir, config[COMPOSITES_KEY], dry_run)


def cmd_init(args: argparse.Namespace) -> int:
    """`init` = `layers init --kind personal` (skeleton, `git init`, hooks, target stub)."""
    layers = _layers_module()
    layer_id = getattr(args, "id", None)
    directory = getattr(args, "directory", None) or layers.default_layer_path(layer_id or "personal")
    return layers._print(layers.layers_init(directory, "personal", layer_id), getattr(args, "json", False), "init")


def project_files(directory: Path) -> dict:
    """{relative posix path: file} of regular files under `directory` (links and `.git` skipped, with a warning
    for links: layers must not contain links, D73)."""
    found = {}
    for current, dirs, files in os.walk(directory, followlinks=False):
        base = Path(current)
        for name in sorted(dirs):
            if name == ".git" or (base / name).is_symlink():
                if name != ".git":
                    print(f"[warn] Skipping linked directory {base / name} (links are not allowed in layers)")
                dirs.remove(name)
        for name in sorted(files):
            path = base / name
            if path.is_symlink():
                print(f"[warn] Skipping link {path} (links are not allowed in layers)")
            elif path.is_file():
                found[path.relative_to(directory).as_posix()] = path
    return found


def command_layers(args, project_dir=None):
    """(config, LayerSet) of a command: `--layer` overrides, else `layer_rules` for `project_dir` (None:
    the rule for the current directory, outside projects all layers). Raises LayerError (BLOCKED)."""
    overrides = layer_overrides(args)
    config = load_config(optional=bool(overrides))
    return config, resolve_project_layers(project_dir, config, overrides)


def target_layer_arg(writer: "LayerWriter", args) -> bool:
    """False (BLOCKED, printed) when `--to-layer` names a layer that is not active."""
    if writer.to_layer and writer.layerset.get(writer.to_layer) is None:
        print(f"[blocked] --to-layer {writer.to_layer}: not an active layer ({', '.join(writer.layerset.ids) or 'none'})")
        return False
    return True


def cmd_import(args: argparse.Namespace) -> int:
    """Import the skills and instructions of a project into a layer (`--to-layer`, default personal)."""
    project_dir = Path(args.path).expanduser().resolve()
    github_dir = project_dir / ".github"
    skills_dir = github_dir / "skills"
    instructions_file = github_dir / "copilot-instructions.md"
    manifest_path = github_dir / ".skillsync.yaml"

    if report_blocked(project_dir):   # D1 K1: before anything is read into a layer or written into the project
        return 2
    if not github_dir.exists():
        print(f"[error] Missing .github in {project_dir}")
        return 1
    reason = boundary.refusal(project_dir, manifest_path) if not manifest_path.exists() else None
    if reason:   # the manifest that `import` would create: a (dangling) link out of the project is refused, also with --dry-run
        print(f"[error] {manifest_path}: the manifest {reason}; nothing imported - replace the link with the file of the project")
        return 1
    status = 1
    with boundary.project(project_dir) as ctx:
        status = _import_project(args, project_dir, github_dir, skills_dir, instructions_file, manifest_path)
    return status_code(status, 1 if ctx.failed else 0)


def _import_project(args, project_dir: Path, github_dir: Path, skills_dir: Path, instructions_file: Path, manifest_path: Path) -> int:
    """The body of `import` inside `boundary.project(project_dir)` (the layer writes are not under it)."""
    _config, layerset = command_layers(args)  # commands without a project context: rule for the cwd
    writer = LayerWriter(layerset, getattr(args, "to_layer", None), getattr(args, "dry_run", False))
    if not target_layer_arg(writer, args):
        return 2
    target = writer.new_file_layer()

    skill_names = []
    if skills_dir.exists():
        for skill_path in sorted(skills_dir.iterdir()):
            if skill_path.is_symlink():
                print(f"[info] Skipping {skill_path}: a link (managed by `skillsync link` or external)")
                continue
            if not skill_path.is_dir():
                continue
            if not safe_skill_name(skill_path.name):
                print(f"[warn] Skipping {skill_path}: unsafe skill name")
                continue
            for rel, path in sorted(project_files(skill_path).items()):
                writer.plan(target, f"skills/{skill_path.name}/{rel}", path.read_bytes(), str(path))
            skill_names.append(skill_path.name)

    template_name = None
    if instructions_file.exists():
        project_name = project_name_from_path(project_dir)
        template_name = slug_from_project_name(project_name)
        writer.plan(target, f"instructions/{template_name}.md", instructions_file.read_bytes(), str(instructions_file))

    status = writer.commit()
    if status:
        return status

    if not manifest_path.exists() and not writer.dry_run:
        manifest = {
            "version": 1,
            "project": {
                "name": project_name_from_path(project_dir),
                "type": "local",
            },
            "skills": sorted(skill_names),
            "instructions": {},
            "sync": {"method": "symlink"},
        }
        if template_name:
            manifest["instructions"]["template"] = template_name
        save_yaml(manifest_path, manifest)

    ensure_gitignore(github_dir, dry_run=writer.dry_run)
    print(f"Imported from {project_dir}")
    return 0


def cmd_link(args: argparse.Namespace) -> int:
    """Link every selected project; BLOCKED projects (exit 2) are reported and skipped, the rest is linked."""
    dry_run = getattr(args, "dry_run", False)
    config, selected, status = gated_projects(args)
    _adopted_in_run.clear()
    for manifest, layerset in selected:
        try:
            status = status_code(status, link_project(manifest, config, dry_run=dry_run, layerset=layerset))
        except ValueError as exc:
            if getattr(exc, "code", None) != "lock-timeout":
                raise
            print(f"[blocked] {manifest.parent.parent}: {exc}")
            status = 2
    return status


def cmd_pull(args: argparse.Namespace) -> int:
    """`pull` = `layers update` (every configured layer) + `link`; exit code = the worse of both."""
    layers = _layers_module()
    report = layers.layers_update()
    update = layers._print(report, False, "layers update")
    line = layers.superseded_summary(report)
    if line:
        print(f"  {line}")
    linked = cmd_link(argparse.Namespace(path=args.path, dry_run=False, layers=[]))
    return status_code(update, linked)


def snapshot_tree(root: Path) -> dict[str, float]:
    snapshot = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for filename in filenames:
            path = Path(dirpath) / filename
            try:
                snapshot[str(path)] = path.stat().st_mtime
            except FileNotFoundError:
                continue
    return snapshot


MEMORY_RETRY_SECONDS = 60
MEMORY_HOST_PATTERN = re.compile(r"^[A-Za-z0-9._@-]+$")


def memory_sync_settings(config: dict) -> tuple[list[Path], list[dict]]:
    """Machine-local `memory_sync:` section: source files and scp targets. Invalid entries are skipped with a warning."""
    section = config.get("memory_sync") or {}
    files = [Path(str(item)).expanduser() for item in section.get("files") or []]
    targets = []
    for target in section.get("targets") or []:
        host, directory = str(target.get("host", "")), str(target.get("dir", ""))
        if not MEMORY_HOST_PATTERN.match(host) or host.startswith("-") or not directory:
            print(f"[warn] memory_sync: skipping invalid target {target!r} (needs host and dir)")
            continue
        targets.append({"host": host, "dir": directory.rstrip("/\\") + "/"})
    return files, targets


def sync_memory(config: dict, state: dict, dry_run: bool = False, force: bool = False) -> list[str]:
    """One-way copy (scp) of memory files to remote hosts when their content changed.

    `state` maps (file, host) -> {"digest", "retry_at"}; a failed copy is retried after MEMORY_RETRY_SECONDS,
    never in a tight loop. Sources are only read, never overwritten.
    """
    files, targets = memory_sync_settings(config)
    messages = []
    for source in files:
        try:
            digest = hashlib.sha256(source.read_bytes()).hexdigest()
        except OSError:
            continue
        for target in targets:
            key = (str(source), target["host"])
            entry = state.setdefault(key, {})
            if not force and entry.get("digest") == digest:
                continue
            if time.time() < entry.get("retry_at", 0):
                continue
            destination = f"{target['host']}:{target['dir']}{source.name}"
            if dry_run:
                messages.append(f"[dry-run] Would copy: {source} -> {destination}")
                continue
            command = ["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", str(source), destination]
            failure = None
            try:
                result = subprocess.run(command, capture_output=True, text=True, timeout=60)
                if result.returncode:
                    failure = result.stderr.strip() or f"scp exit {result.returncode}"
            except (OSError, subprocess.TimeoutExpired) as exc:
                failure = str(exc)
            if failure is not None:
                entry["retry_at"] = time.time() + MEMORY_RETRY_SECONDS
                messages.append(f"[warn] memory_sync: {source.name} -> {target['host']} failed ({failure}); retry in {MEMORY_RETRY_SECONDS}s")
            else:
                entry.update(digest=digest, retry_at=0)
                messages.append(f"[update] memory_sync: {source.name} -> {destination}")
    return messages


def cmd_memory_sync(args: argparse.Namespace) -> None:
    config = load_config()
    files, targets = memory_sync_settings(config)
    if not files or not targets:
        print("[info] memory_sync: no files/targets configured in config.yaml")
        return
    for message in sync_memory(config, {}, dry_run=args.dry_run, force=True):
        print(message)


def cmd_attribution(args: argparse.Namespace) -> None:
    """`skillsync attribution [--user] [--dry-run] [--print-managed]`: the host setting that switches the attribution of Claude Code off.
    `link` writes it into every project; `--user` writes the same value into the user file `~/.claude/settings.json` (explicit, other keys stay)."""
    settings_path = Path.home() / ".claude" / "settings.json"
    if args.print_managed:
        print(json.dumps({"attribution": guardhook.ATTRIBUTION_SETTING}, indent=2))
        print("# The only setting level that other files cannot override is the managed one: put this object into the managed settings file of the host\n"
              "# (see the documentation of the host for its path on your system); `skillsync` never writes that file.", file=sys.stderr)
        return
    data, readable = guardhook._read_settings(settings_path)
    if not readable:
        print(f"[error] {settings_path} is unreadable or not a JSON object; nothing written")
        raise SystemExit(1)
    state = guardhook.attribution_state((data or {}).get("attribution"))
    if not args.user:
        print(f"user settings ({settings_path}): AI attribution {'off' if state else 'on or unset'}")
        print("projects: `skillsync link` writes the setting into .claude/settings.local.json; `skillsync attribution --user` writes it for every project of this user")
        raise SystemExit(0 if state else 1)
    updated = dict(data or {})
    updated["attribution"] = dict(guardhook.ATTRIBUTION_SETTING)
    if data is not None and data == updated:
        print(f"Up to date: {settings_path}")
        return
    if args.dry_run:
        print(f"[dry-run] Would update: {settings_path}")
        return
    try:
        settings_path.parent.mkdir(parents=True, exist_ok=True)
        if settings_path.exists():
            backup = settings_path.with_name(settings_path.name + ".skillsync-backup")
            if not backup.exists():
                write_text_lf(backup, read_user_text(settings_path))
        write_text_lf(settings_path, json_file_text(updated, read_user_text(settings_path) if settings_path.exists() else ""))
    except OSError as error:
        print(f"[error] Could not write {settings_path}: {error}")
        raise SystemExit(1)
    print(f"Updated: {settings_path}")


def watch_roots(machine) -> list[Path]:
    """Roots watched by `watch`: every configured layer present on the machine, the attached translation layer of the core checkout
    (whatever the key `language` says; none behind a link) and the composite cache (new files written into a composite are adopted
    at the next rebuild)."""
    roots = [layer.root for layer in machine.ordered_layers() if layer.present]
    attached = _layers_module().attached_translation_root(machine)   # K17: the translation layer of the core checkout, whatever the key `language` says
    if attached is not None and attached.is_dir() and not any(_layers_module()._path_key(attached) == _layers_module()._path_key(root) for root in roots):
        roots.append(attached)
    composed = _layers_module().composed_root()
    return roots + ([composed] if composed.is_dir() else [])


def watch_snapshot(machine) -> dict:
    snapshot = {}
    composed = _layers_module().composed_root()
    for root in watch_roots(machine):
        for path, mtime in snapshot_tree(root).items():
            if root == composed and (any(part.endswith(".orphans") for part in Path(path).relative_to(root).parts)
                                     or Path(path).name.startswith(".")):
                continue
            snapshot[path] = mtime
    return snapshot


def cmd_watch(args: argparse.Namespace) -> int:
    """Link after any change in any configured layer (or a composite); returns the last `link` status
    when interrupted."""
    config = load_config()
    machine = machine_config(config)
    if not machine.layers:
        try:
            resolve_project_layers(None, config, machine=machine)
        except ValueError as exc:
            print(f"[blocked] {exc}")
            return 2
    interval = args.interval

    last_snapshot = watch_snapshot(machine)
    memory_state: dict = {}
    status = 0
    watched = [layer.id for layer in machine.ordered_layers() if layer.present]
    attached = _layers_module().attached_translation_root(machine)
    if attached is not None and attached.is_dir() and attached.name not in watched:
        watched.append(f"{attached.name} (attached)")
    print(f"Watching layers {', '.join(watched)} "
          f"(interval={interval}s)")
    for message in sync_memory(config, memory_state):
        print(message)

    try:
        while True:
            time.sleep(interval)
            current_snapshot = watch_snapshot(machine)
            if current_snapshot != last_snapshot:
                print("Detected changes, linking...")
                status = cmd_link(argparse.Namespace(path=args.path, dry_run=False, layers=[]))
                # After link: its own rebuild of composites must not trigger the next cycle.
                current_snapshot = watch_snapshot(machine)
                last_snapshot = current_snapshot
            for message in sync_memory(config, memory_state):
                print(message)
    except KeyboardInterrupt:
        pass
    return status


def cmd_list(args: argparse.Namespace) -> None:
    """Skills of the active layers (rule for the current directory, else all layers) with a layer column."""
    overrides = layer_overrides(args)
    config = load_config(optional=bool(overrides))
    layerset = resolve_project_layers(None, config, overrides)
    skills = available_skills(layerset)

    if not skills:
        print("No skills found in library")
        return

    print(f"Available skills ({len(skills)}):")
    for skill in skills:
        owners = ",".join(layer.id for layer in layerset.skill_providers(skill))
        found = layerset.resolve(f"skills/{skill}/SKILL.md")
        if found is not None:
            skill_md = found[1]
            first_line = file_lines(skill_md.read_text(encoding="utf-8"))[0] if skill_md.stat().st_size > 0 else ""
            print(f"  • {skill:30s} [{owners}] {first_line[:60]}")
        else:
            print(f"  • {skill:30s} [{owners}]")


def cmd_add(args: argparse.Namespace) -> int:
    project_path = Path(args.project).expanduser().resolve()
    manifest_path = project_path / ".github" / ".skillsync.yaml"

    if not manifest_path.exists():
        print(f"[error] No manifest found at {manifest_path}")
        return 1
    if report_blocked(project_path):   # D1 K1: before the manifest is written
        return 2

    manifest = load_yaml(manifest_path)
    skills_list = manifest.get("skills", [])

    skill_name = args.skill
    if skill_name in skills_list:
        print(f"[warn] Skill '{skill_name}' already in manifest")
        return 0

    _config, layerset = command_layers(args, project_path)
    available = available_skills(layerset)
    if skill_name not in available:
        print(f"[error] Skill '{skill_name}' not found in layers {', '.join(layerset.ids) or '-'}")
        print(f"Available: {', '.join(available)}")
        return 1

    skills_list.append(skill_name)
    manifest["skills"] = sorted(skills_list)
    with boundary.project(project_path) as ctx:
        save_yaml(manifest_path, manifest)
    if ctx.failed:
        return 1

    print(f"Added '{skill_name}' to {project_path.name}")

    return cmd_link(argparse.Namespace(path=str(project_path), dry_run=False, layers=layer_overrides(args)))


def cmd_skills_add(args: argparse.Namespace) -> int:
    """Create a skill skeleton in a layer (`--to-layer`, default personal), after leakcheck."""
    skill_name = args.name
    if not safe_skill_name(skill_name):
        print(f"[error] Unsafe skill name: {skill_name}")
        return 1
    _config, layerset = command_layers(args)
    writer = LayerWriter(layerset, getattr(args, "to_layer", None))
    if not target_layer_arg(writer, args):
        return 2
    providers = layerset.skill_providers(skill_name)
    if providers:
        print(f"[error] Skill '{skill_name}' already exists (layers: {', '.join(layer.id for layer in providers)})")
        return 1
    target = writer.new_file_layer()

    template = f"""---
name: {skill_name}
description: Brief description of this skill
---

# {skill_name.replace('-', ' ').title()}

## Overview

Brief overview of what this skill covers.

## Key Concepts

- Concept 1
- Concept 2
- Concept 3

## Examples

```python
# Example code
pass
```

## Best Practices

1. Practice 1
2. Practice 2
3. Practice 3

## Common Pitfalls

- Pitfall 1
- Pitfall 2

## References

- Documentation links
- Related resources
"""

    planned = writer.plan(target, f"skills/{skill_name}/SKILL.md", template.encode("utf-8"), f"skills add {skill_name}")
    status = writer.commit()
    if status or not planned:
        return status or 2
    skill_md = target.root / "skills" / skill_name / "SKILL.md"
    print(f"Created skill '{skill_name}' at {skill_md.parent} (layer {target.id})")
    print(f"Edit: {skill_md}")

    if args.add_to_project:
        add_args = argparse.Namespace(project=args.add_to_project, skill=skill_name, layers=layer_overrides(args))
        return cmd_add(add_args)
    return 0

def cmd_instructions(args: argparse.Namespace) -> int:
    dry_run = getattr(args, "dry_run", False)
    config, selected, status = gated_projects(args)
    _adopted_in_run.clear()
    for manifest, layerset in selected:
        project_config = with_layers(config, layerset)
        project_dir = manifest.parent.parent
        _layer_links_cache.clear()
        _unrecorded_warned.clear()
        with boundary.project(project_dir) as ctx:
            try:
                loaded = load_yaml(manifest)
                prepare_file_state(project_dir, loaded, project_config, "instructions")
                if not dry_run and uses_composed_cache(project_dir, loaded, project_config,
                                                       project_skills(loaded, project_config)):
                    acquire_composed_lock()  # before the first write, as in `link`
                build_instruction_files(project_dir, loaded, project_config, dry_run=dry_run,
                                        codex_first=not getattr(args, "path", None))
                update_composites(project_dir, project_config[COMPOSITES_KEY], dry_run, collect=False)
            except ValueError as exc:
                if getattr(exc, "code", None) != "lock-timeout":
                    raise
                print(f"[blocked] {project_dir}: {exc}")
                status = 2
            finally:
                release_composed_lock()
        if ctx.failed:
            status = status_code(status, 1)
    return status


def build_instruction_files(project_dir: Path, manifest: dict, config: dict, dry_run: bool = False,
                            codex_first: bool = False) -> str:
    """Instruction files: the AGENTS.md block decides the mode before CLAUDE.md and Codex. `codex_first` keeps the
    historical order of `instructions` without a path in `inline` (it decides the order of .gitignore entries)."""
    with boundary.step():
        build_instructions(project_dir, manifest, config, dry_run=dry_run)
    mode = "inline"
    with boundary.step():
        mode = write_agents_block(project_dir, manifest, config, dry_run=dry_run)
    if codex_first and mode == "inline":
        with boundary.step():
            build_codex(project_dir, manifest, config, dry_run=dry_run, mode=mode)
        with boundary.step():
            build_claude_md(project_dir, manifest, config, dry_run=dry_run, mode=mode)
        return mode
    with boundary.step():
        build_claude_md(project_dir, manifest, config, dry_run=dry_run, mode=mode)
    with boundary.step():
        build_codex(project_dir, manifest, config, dry_run=dry_run, mode=mode)
    return mode


def strip_merge_preamble(source_text: str, merge_parts: list[str]) -> tuple[str, int]:
    """Strip the merged base preamble (e.g. _base.md) from the start of source_text,
    leaving just the project-local part meant to live in the library template."""
    stripped_count = 0
    merge_prefix = "\n\n".join(merge_parts).rstrip() if merge_parts else ""
    merge_prefix_legacy = merge_prefix.replace(BASE_PREAMBLE_END_MARKER, "").rstrip() if merge_prefix else ""

    # Preferred mode: cut everything before the last base marker.
    if BASE_PREAMBLE_END_MARKER in source_text:
        source_text = source_text.rsplit(BASE_PREAMBLE_END_MARKER, 1)[1]
        source_text = source_text.lstrip("\n")
        stripped_count = 1
    # Fallback mode: legacy prefix stripping when marker is missing.
    elif merge_parts:
        while source_text.startswith(merge_prefix):
            source_text = source_text[len(merge_prefix):]
            if source_text.startswith("\n\n"):
                source_text = source_text[2:]
            elif source_text.startswith("\n"):
                source_text = source_text[1:]
            stripped_count += 1

    # Extra cleanup: if historical template already contained merged preamble,
    # remove it from the beginning of local part as well (with or without marker).
    while True:
        if merge_prefix and source_text.startswith(merge_prefix):
            source_text = source_text[len(merge_prefix):]
        elif merge_prefix_legacy and source_text.startswith(merge_prefix_legacy):
            source_text = source_text[len(merge_prefix_legacy):]
        else:
            break

        if source_text.startswith("\n\n"):
            source_text = source_text[2:]
        elif source_text.startswith("\n"):
            source_text = source_text[1:]
        stripped_count += 1

    return source_text.rstrip() + "\n", stripped_count


def load_merge_parts(merge_names: list[str], layerset, manifest: dict | None = None, config: dict | None = None) -> list[str]:
    """Merge parts as `link` renders them (per file across layers, `_base` with its `_base.d` fragments,
    variables applied): the preamble that `push` cuts from a generated file."""
    merge_parts = []
    for name in merge_names:
        text = read_instruction(layerset, name)
        if text is None:
            print(f"[warn] Missing merge template: {missing_instruction(layerset, name)}")
            continue
        text = text.replace("\r\n", "\n")
        merge_parts.append(apply_variables(text, manifest or {}, config or {}) if config is not None else text)
    return merge_parts


FRAGMENT_BLOCK = re.compile(r"<!-- SKILLSYNC:FRAGMENT begin ([a-z0-9][a-z0-9-]*)/([^\s/>]+) -->\n(.*?)"
                            r"<!-- SKILLSYNC:FRAGMENT end \1/\2 -->\n?", re.DOTALL)


VARIABLE_PATTERN = re.compile(r"\{\{\s*[^{}\s]+\s*\}\}")


def has_variables(text: str) -> bool:
    """True when a layer file uses `{{ var }}` (push would write the project's values in their place)."""
    return bool(VARIABLE_PATTERN.search(text))


def variables_warning(label: str, layer_id: str, rel: str) -> None:
    print(f"[warn] {label}: {layer_id}:{rel} uses {{{{ variables }}}}; the generated text has the project's "
          "values in their place, so it is not pushed - edit the layer file by hand")


def _blank_normalized(text: str) -> str:
    return re.sub(r"\n{3,}", "\n\n", text.replace("\r\n", "\n")).strip()


def push_base_region(source_text: str, manifest: dict, config: dict, writer: "LayerWriter", label: str, layerset=None) -> None:
    """Text before `SKILLSYNC:BASE-END` of a generated file: each `_base.d` fragment block that differs from
    its fragment goes to the fragment's layer; the core `_base` text outside the blocks goes to the core
    layer only with `--to-layer <core>` (otherwise `[info]`). `layerset`: the set the file was generated from (C2)."""
    instructions = manifest.get("instructions") or {}
    if "_base" not in (instructions.get("merge") or []) or BASE_PREAMBLE_END_MARKER not in source_text:
        return
    layerset = layerset or writer.layerset
    found = layerset.resolve("instructions/_base.md")
    if found is None:
        return
    core_text = found[1].read_text(encoding="utf-8").replace("\r\n", "\n")
    if BASE_PREAMBLE_END_MARKER not in core_text:
        return
    region = source_text.rsplit(BASE_PREAMBLE_END_MARKER, 1)[0]
    fragments = {(item["layer"], item["name"]): item for item in layerset.base_fragments()}
    for match in FRAGMENT_BLOCK.finditer(region):
        layer_id, name, body = match.group(1), match.group(2), match.group(3)
        fragment = fragments.get((layer_id, name))
        if fragment is None:
            print(f"[warn] {label}: fragment {layer_id}/{name} is not active in this project; not pushed")
            continue
        raw = fragment["path"].read_text(encoding="utf-8").replace("\r\n", "\n")
        current = apply_variables(raw, manifest, config)
        if body.rstrip("\n") == current.rstrip("\n"):
            continue
        if has_variables(raw):
            variables_warning(f"{label} (fragment {layer_id}/{name})", layer_id, f"instructions/_base.d/{name}")
            continue
        text = body if body.endswith("\n") else body + "\n"
        writer.plan(layerset.get(layer_id), f"{_layers_module().FRAGMENTS_DIR}/{name}", text.encode("utf-8"),
                    f"{label} (fragment {layer_id}/{name})", file=label)
    outside = FRAGMENT_BLOCK.sub("", region)
    core_before, core_after = core_text.split(BASE_PREAMBLE_END_MARKER, 1)
    if _blank_normalized(outside) == _blank_normalized(apply_variables(core_before, manifest, config)):
        return
    if has_variables(core_text):
        variables_warning(f"{label} (base text)", found[0].id, "instructions/_base.md")
        return
    text = _blank_normalized(outside) + "\n" + BASE_PREAMBLE_END_MARKER + core_after
    writer.plan(found[0], "instructions/_base.md", text.encode("utf-8"), f"{label} (base text)", file=label)


def push_template_text(source: Path, source_text: str, manifest: dict, config: dict, writer: "LayerWriter",
                       kind: str, layerset=None) -> None:
    """Project part of a generated instructions file (after `BASE-END`) -> `instructions/<template>.md` of
    its owner (a new template: `--to-layer`, else personal). Unchanged text writes nothing. `layerset`: the set the
    file was generated from (C2; default: the set of the writer)."""
    instructions = manifest.get("instructions") or {}
    template_name = instructions.get("template")
    layerset = layerset or writer.layerset
    push_base_region(source_text, manifest, config, writer, str(source), layerset)
    merge_parts = load_merge_parts(list(instructions.get("merge") or []), layerset, manifest, config)
    local_text, stripped_count = strip_merge_preamble(source_text, merge_parts)
    rel = f"instructions/{template_name}.md"
    found = layerset.resolve(rel)
    if found is not None:
        raw = found[1].read_text(encoding="utf-8").replace("\r\n", "\n")
        current = apply_variables(raw, manifest, config)
        if current.rstrip() + "\n" == local_text:
            return
        if has_variables(raw):
            variables_warning(f"{kind} {source}", found[0].id, rel)
            return
        layer = found[0]
    else:
        layer = writer.new_file_layer()
    detail = f"stripped merge preamble x{stripped_count}" if stripped_count > 0 else "no merge preamble stripped"
    writer.plan(layer, rel, local_text.encode("utf-8"), f"{kind} ({detail}) {source}", file=source)


def _own_writer(config: dict, dry_run: bool, writer):
    """(writer, owned) for the `sync_*` helpers called alone (tests, scripts): own writer committed at the end."""
    if writer is not None:
        return writer, False
    return LayerWriter(config_layers(config), dry_run=dry_run, push=True), True


def _push_config(config: dict, writer: "LayerWriter") -> dict:
    """`config` of the push of one project carrying the LayerSet of its writer (the sets of its files derive from it)."""
    if config.get(LAYERSET_KEY) is writer.layerset:
        return config
    return with_layers(config, writer.layerset)


def _candidate_sets(project_dir: Path, manifest: dict, config: dict, rel: str, local: bool = False) -> list:
    """The sets the generated file `rel` may have been built from, its own set first: the set of the machine and of every
    value of the manifest key (R4: the git state or the language may have changed since the file was written)."""
    chosen = file_set(project_dir, manifest, config, rel, local=local)
    found = [chosen.layerset, chosen.project_set]
    found += [layerset_of_language(config, language) for language in (manifest_language_key(manifest), None, "pl", "en")]
    unique = {}
    for layerset in found:
        unique.setdefault(tuple(layerset.ids), layerset)
    return list(unique.values())


def _is_generator_output(current: str, sets: list, render) -> bool:
    """True when `current` is exactly (CRLF aside) the output `render(layerset)` of one of `sets`: nothing to push (R4)."""
    wanted = current.replace("\r\n", "\n")
    for layerset in sets:
        try:
            text = render(layerset)
        except (OSError, ValueError):
            continue
        if text is not None and wanted == text.replace("\r\n", "\n"):
            return True
    return False


def _preamble(text: str | None) -> str | None:
    """Normalized text before `SKILLSYNC:BASE-END`; None without the marker."""
    if text is None or BASE_PREAMBLE_END_MARKER not in text:
        return None
    return _blank_normalized(text.rsplit(BASE_PREAMBLE_END_MARKER, 1)[0])


def _foreign_preamble(source: Path, current: str, sets: list, render, writer: "LayerWriter") -> bool:
    """True (a conflict is reported) when the edited file starts with the preamble of another set than its own `sets[0]`: it was
    generated from that set (e.g. the translation), so pushing it would write its text over the layers of the file's set."""
    found = _preamble(current)
    if found is None:
        return False
    rendered = []
    for layerset in sets:
        try:
            rendered.append(_preamble(render(layerset)))
        except (OSError, ValueError):
            rendered.append(None)
    if found == rendered[0]:
        return False
    other = next((one for one, text in zip(sets[1:], rendered[1:]) if text == found), None)
    if other is None:
        return False
    writer.conflict(f"{source}: the text before SKILLSYNC:BASE-END is the preamble of the layers {','.join(other.ids)}, not of the "
                    f"layers of this file ({','.join(sets[0].ids)}); nothing written")
    print(f"[info] {source}: copy your edit aside, run `skillsync link` and make it again, or change the layer by hand (git)")
    return True


def sync_project_instructions_to_library(manifest: Path, config: dict, dry_run: bool = False, writer=None) -> int:
    if not manifest.exists():
        print(f"[warn] Missing manifest: {manifest}")
        return 0

    manifest_data = load_yaml(manifest)
    instructions = manifest_data.get("instructions") or {}
    template_name = instructions.get("template")
    if not template_name:
        print(f"[warn] Missing instructions.template in manifest: {manifest}")
        return 0

    project_dir = manifest.parent.parent
    source = project_dir / ".github" / "copilot-instructions.md"
    if not source.exists():
        print(f"[warn] Missing project instructions file: {source}")
        return 0

    writer, owned = _own_writer(config, dry_run, writer)
    config = _push_config(config, writer)
    source_text = source.read_text(encoding="utf-8").replace("\r\n", "\n")
    sets = _candidate_sets(project_dir, manifest_data, config, ".github/copilot-instructions.md")
    def render(one):
        return instructions_text(manifest_data, config, one, True)

    if not _is_generator_output(source_text, sets, render) and not _foreign_preamble(source, source_text, sets, render, writer):
        push_template_text(source, source_text, manifest_data, config, writer, "Synced instructions", sets[0])
    return writer.commit() if owned else 0


def sync_claude_md_to_library(manifest: Path, config: dict, dry_run: bool = False, writer=None) -> int:
    if not manifest.exists():
        print(f"[warn] Missing manifest: {manifest}")
        return 0

    manifest_data = load_yaml(manifest)
    if not claude_enabled(manifest_data):
        return 0

    instructions = manifest_data.get("instructions") or {}
    template_name = instructions.get("template")
    if not template_name:
        return 0

    project_dir = manifest.parent.parent
    source = project_dir / "CLAUDE.md"
    if not source.exists():
        return 0

    source_text = source.read_text(encoding="utf-8").replace("\r\n", "\n")
    header = CLAUDE_MD_HEADER if source_text.startswith(CLAUDE_MD_HEADER) else ""
    source_text = source_text[len(header):]
    imported = source_text.strip() == CLAUDE_IMPORT.strip()
    if imported:
        source_text = agents_block_for_push(project_dir / "AGENTS.md")
        if source_text is None:
            return 0

    # Same template as copilot-instructions.md: CLAUDE.md and copilot-instructions.md
    # share one project-local source of truth in the layers.
    writer, owned = _own_writer(config, dry_run, writer)
    config = _push_config(config, writer)
    # In `agents` mode the body is the block of AGENTS.md, a local file (the set of the machine).
    sets = _candidate_sets(project_dir, manifest_data, config, "AGENTS.md" if imported else "CLAUDE.md", local=imported)

    def render(one):
        body = claude_md_content(project_dir, manifest_data, config, quiet=True, ignore_handwritten=True, layerset=one)
        if body is None:
            return None
        return body.strip("\n") + "\n" if imported else body

    if not _is_generator_output(source_text, sets, render) and not _foreign_preamble(source, source_text, sets, render, writer):
        push_template_text(source, source_text, manifest_data, config, writer, "Synced CLAUDE.md", sets[0])
    return writer.commit() if owned else 0


def agents_block_for_push(path: Path) -> str | None:
    """AGENTS.md block body without the Codex note, or None (with a warning) when it cannot be cut safely."""
    text = path.read_text(encoding="utf-8").replace("\r\n", "\n") if path.is_file() else ""
    counts = [text.count(marker) for marker in (AGENTS_BEGIN, AGENTS_END, CODEX_NOTE_BEGIN, CODEX_NOTE_END)]
    if counts[:2] != [1, 1] or text.index(AGENTS_BEGIN) > text.index(AGENTS_END) or counts[2] != counts[3] or counts[2] > 1:
        print(f"[warn] Skipping push: no single skillsync block (or broken Codex note markers) in {path}")
        return None
    body = text.split(AGENTS_BEGIN, 1)[1].split(AGENTS_END, 1)[0]
    if body.count(CODEX_NOTE_BEGIN) != counts[2] or body.count(CODEX_NOTE_END) != counts[3]:
        print(f"[warn] Skipping push: Codex note markers outside the skillsync block in {path}")
        return None
    if counts[2]:
        before, rest = body.split(CODEX_NOTE_BEGIN, 1)
        if CODEX_NOTE_END not in rest or rest.split(CODEX_NOTE_END, 1)[1].strip():
            print(f"[warn] Skipping push: Codex note is not at the end of the skillsync block in {path}")
            return None
        body = before
    return body.strip("\n") + "\n"


def copy_source(layerset, kind: str, name: str) -> "Source | None":
    """Current source (with owners) of a copy key, or None when the layers no longer provide it."""
    if kind == "claude-agent":
        found = layerset.resolve(f"agents/{name}")
        return Source(found[1], owners={"": found[0].id}) if found else None
    try:
        files = layerset.skill_files(name)
    except ValueError:
        return None
    return Source(None, {rel: path for rel, (_layer, path) in files.items()},
                  {rel: layer.id for rel, (layer, _path) in files.items()})


def _replaced_in_git(states, project_dir: Path, target: Path, base: str) -> str | None:
    """Why git, not the user, may have put another file in place of the copy `link` made (None = it did not): `target` is tracked and the version
    in the index is not `base`, or git cannot tell the state or the version (which counts as replaced)."""
    rel = target.relative_to(project_dir).as_posix()
    state = states.state(rel)
    unknown = "git cannot tell whether the file is the copy `link` made"
    if state != filestate.TRACKED:
        return unknown if state == filestate.UNKNOWN else None
    shown = filestate.run_git(project_dir, ["cat-file", "blob", f":./{rel}"])
    if shown is None or shown[0] != 0:
        return unknown
    if hashlib.sha256(_normalized_bytes(shown[1])).hexdigest() == base:
        return None
    return "tracked in git, and the version in git is not the copy `link` made (a hand written or pulled file may have replaced it)"


def sync_copies_to_library(manifest: Path, config: dict, dry_run: bool = False, writer=None) -> int:
    """Send local edits of copy-mode skills/agents (Windows fallback) back to their owner layers, per file.

    The state entry `{owner, base}` of each file is its merge base: a local-only change goes to the layer
    that owns the file now (after leakcheck), a layer-only change is left for `link`, a change on both
    sides is a conflict and never overwritten. A new file of a skill goes to the last provider of its
    `SKILL.md` (else personal, or `--to-layer`). Legacy state entries are converted first.
    """
    project_dir = manifest.parent.parent
    state = load_state(project_dir)
    if not state:
        return 0
    writer, owned = _own_writer(config, dry_run, writer)
    config = _push_config(config, writer)
    manifest_data = load_yaml(manifest) if manifest.exists() else {}
    layout = {
        "github-skill": project_dir / ".github" / "skills",
        "claude-skill": project_dir / ".claude" / "skills",
        "claude-agent": project_dir / ".claude" / "agents",
        "codex-skill": project_dir / ".agents" / "skills",
    }
    states = filestate.ProjectFileState(project_dir)
    for key in copy_keys(state):
        kind, _, name = key.partition(":")
        dest = layout[kind] / name
        if not dest.exists() or dest.is_symlink():
            continue
        rel_path = dest.relative_to(project_dir).as_posix()
        layerset = file_set(project_dir, manifest_data, config, rel_path).layerset   # the set the copy was made from (C2)
        src = copy_source(layerset, kind, name)
        if src is None:
            continue
        if isinstance(state.get(key), str):
            convert_legacy_copy(state, key, dest, src)
        sources = src.file_map()
        entries = copy_entries(state, key)
        for rel in copy_files(dest) if kind != "claude-agent" else [""]:
            target = _copy_path(dest, rel)
            if not target.is_file():
                continue
            current = tree_hash(target)
            entry = entries.get(rel)
            source = sources.get(rel)
            source_hash = tree_hash(Path(source)) if source is not None else None
            if entry is not None and current == entry.get("base"):
                continue
            if source_hash == current:
                set_copy_entry(state, key, rel, src.owner(rel), current)
                continue
            if kind == "claude-agent":   # R4: the role as another set of the file writes it is not an edit
                found = [one.resolve(f"agents/{name}") for one in _candidate_sets(project_dir, manifest_data, config, rel_path)]
                if any(item is not None and tree_hash(item[1]) == current for item in found):
                    continue
            replaced = _replaced_in_git(states, project_dir, target, entry["base"]) if entry is not None and entry.get("base") is not None else None
            if replaced:
                writer.conflict(f"{target}: {replaced}; nothing written - move the change into the layer by hand (git); if the version of the "
                                f"layer should come back, delete {dest} and run `skillsync link` (the local changes there are lost)")
                continue
            # Every conflict stops the whole push of the project (nothing written, exit 2), as Q3.
            if entry is not None and entry.get(OUTSIDE_SOURCE):
                print(f"[info] {target} is not in the layers (state conversion); not pushed - add it to a layer "
                      "by hand or delete it")
                continue
            if source is not None and entry is None:
                writer.conflict(untracked_message(project_dir, target))
                continue
            if source is not None and entry.get("base") is None:
                writer.conflict(unknown_base_message(project_dir, target))
                continue
            if source is not None and source_hash != entry["base"]:
                writer.conflict(f"{project_dir}: {target} and the layer file both changed; nothing written - "
                                "merge the change into the layer by hand (git), then run `skillsync link`")
                continue
            if source is not None:
                layer = layerset.get(src.owner(rel))
                layer_rel = f"agents/{name}" if kind == "claude-agent" else f"skills/{name}/{rel}"
            elif entry is not None:
                writer.conflict(f"{project_dir}: {target} was removed from the layers but edited locally; nothing "
                                "written - restore it in a layer by hand or delete the local copy")
                continue
            else:
                layer = writer.new_file_layer() if writer.to_layer else layerset.skill_new_file_owner(name)
                layer_rel = f"skills/{name}/{rel}"

            def adopted(key=key, rel=rel, layer=layer, current=current):
                set_copy_entry(state, key, rel, layer.id if layer else None, current)

            writer.plan(layer, layer_rel, target.read_bytes(), f"local edits {target}", adopted, file=target)
    writer.finally_(lambda: save_state(project_dir, state, dry_run))
    return writer.commit() if owned else 0


def adopt_project_composites(project_dir: Path, writer: "LayerWriter") -> None:
    """`push` in symlink mode: regular files in the composites of this project (recorded in either registry) are planned
    for adoption with the layer set of the recorded variant (C2, K21, K22). A linked composite without a record, or a
    set that cannot be rebuilt, is a conflict: nothing of the project is written."""
    shown = {}
    links = _project_composite_links(project_dir)
    for link, directory, _name in links:
        shown.setdefault(directory, link)
    recorded = {}
    for ids, name, digest in _composite_records(project_dir):
        recorded.setdefault(composite_root(ids) / name / digest, (name, ids))

    def named(directory, rel):
        link = shown.get(directory)
        return (link / rel).relative_to(project_dir).as_posix() if link else str(directory / rel)

    for directory, (name, ids) in recorded.items():
        regular = _regular_files(directory)
        if not regular:
            continue
        try:
            owners = _variant_layerset(writer.layerset, ids)
        except ValueError as exc:
            for rel in regular:
                writer.conflict(f"{project_dir}: {named(directory, rel)}: the layer set of the composite record cannot be rebuilt "
                                f"({exc}); nothing written")
                print(f"[info] {project_dir}: {named(directory, rel)}: the edit is in {directory / rel}; restore the layers of the record "
                      "(machine config, isolation, checkout; no `--layer`) and push again, or copy the edit into the layer by hand (git), "
                      "delete that file and run `skillsync link`")
            continue
        plan_composite_adoption(owners, name, directory, writer, shown=shown.get(directory))
    for directory, name in dict((directory, name) for _link, directory, name in links).items():
        if directory not in recorded:
            for rel in _regular_files(directory):
                writer.conflict(f"{project_dir}: {named(directory, rel)}: no composite record for {name}; nothing written")
                print(f"[info] {project_dir}: {named(directory, rel)}: the edit is in {directory / rel}; copy it into the layer that owns "
                      "the file (git), delete that file and run `skillsync link`")


def cmd_push(args: argparse.Namespace) -> int:
    """Push local changes of projects to the layers that own them (K4); exit 0/1 (leak)/2 (BLOCKED)."""
    dry_run = getattr(args, "dry_run", False)
    overrides = layer_overrides(args)
    config = load_config(optional=bool(overrides))
    machine = machine_config(config)
    if not overrides and not machine.layers:
        try:
            resolve_project_layers(None, config, machine=machine)
        except ValueError as exc:
            print(f"[blocked] {exc}")
            return 2
    gate = LayerGate()
    status = 0
    for manifest in project_manifests(config, getattr(args, "path", None)):
        if not manifest.exists():
            print(f"[warn] Missing manifest: {manifest}")
            continue
        project_dir = manifest.parent.parent
        try:
            layerset = resolve_project_layers(project_dir, config, overrides, machine)
        except ValueError as exc:
            print(f"[blocked] {project_dir}: {exc}")
            status = 2
            continue
        if gate.blocked(project_dir, layerset, "pushed"):
            status = 2
            continue
        project_config = with_layers(config, layerset)
        writer = LayerWriter(layerset, getattr(args, "to_layer", None), dry_run, push=True)
        if not target_layer_arg(writer, args):
            status = 2
            continue
        root = _layers_module().composed_root()
        registered = _project_registered(root / COMPOSED_REGISTRY, root / COMPOSED_LANG_REGISTRY, project_dir)
        with boundary.project(project_dir) as ctx:   # D1 K1: the state file of the project is written only inside it
            try:
                if registered and not dry_run:
                    acquire_composed_lock()
                prepare_file_state(project_dir, load_yaml(manifest), project_config, "link", warn=False)   # as `link` sees it (W9)
                sync_project_instructions_to_library(manifest, project_config, dry_run, writer)
                sync_claude_md_to_library(manifest, project_config, dry_run, writer)
                sync_copies_to_library(manifest, project_config, dry_run, writer)
                adopt_project_composites(project_dir, writer)   # `--dry-run`: planned adoptions are shown, nothing is written
                status = status_code(status, writer.commit())
            except ValueError as exc:
                if getattr(exc, "code", None) not in ("lock-timeout", "symlink-in-layer"):
                    raise
                print(f"[blocked] {project_dir}: {exc}")
                status = 2
            finally:
                release_composed_lock()
        if ctx.failed:
            status = status_code(status, 1)
    return status


def cmd_skills_list(args) -> int:
    from skillsync_workflow.catalog import _cmd_skills_list
    return _cmd_skills_list(args)


def cmd_skills_remove(args) -> int:
    """Remove an explicitly listed skill from the project manifest (mirror of `add`); companions/tags/profiles cannot be removed here."""
    import json as _json
    project_path = Path(args.project).expanduser().resolve()
    manifest_path = project_path / ".github" / ".skillsync.yaml"

    def finish(report: dict, code: int) -> int:
        if args.json:
            print(_json.dumps(report, ensure_ascii=False, indent=2))
        else:
            print(report.get("reason") or f"Removed '{args.skill}' from {project_path.name}")
        return code

    if not manifest_path.exists():
        return finish({"schema": 1, "status": "BLOCKED", "reason": f"No manifest found at {manifest_path}"}, 2)
    blocked = boundary.blocked_messages(project_path)
    if blocked:   # D1 K1: before the manifest is written
        if args.json:
            print("\n".join(blocked), file=sys.stderr)
        return finish({"schema": 1, "status": "BLOCKED", "reason": "\n".join(blocked)}, 2)
    manifest = load_yaml(manifest_path)
    skills_list = list(manifest.get("skills") or [])
    if args.skill not in skills_list:
        try:
            from skillsync_workflow.catalog import skills_list as catalog_skills
            from skillsync_workflow.project_context import load_layer_project
            root, loaded, layerset = load_layer_project(str(project_path), layer_overrides(args))
            row = next((item for item in catalog_skills(root, loaded, layerset)["skills"] if item["name"] == args.skill), None)
        except (ValueError, OSError, yaml.YAMLError):
            row = None
        if row and row["status"] in ("active", "companion"):
            reason = f"Skill '{args.skill}' is part of the project via {row['origin']}, not an explicit manifest entry"
        else:
            reason = f"Skill '{args.skill}' is not in the manifest skills list"
        return finish({"schema": 1, "status": "BLOCKED", "reason": reason}, 2)
    manifest["skills"] = sorted(item for item in skills_list if item != args.skill)
    import contextlib
    with contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext():
        with boundary.project(project_path) as ctx:
            save_yaml(manifest_path, manifest)
    if ctx.failed:
        return finish({"schema": 1, "status": "FAIL", "reason": f"{manifest_path}: the manifest was not written (see the refusal above); "
                       "replace the link with the file of the project"}, 1)
    link_status = "NOT_RUN"
    if not args.no_link:
        # With --json the link output goes to stderr, so stdout stays one JSON report.
        with contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext():
            code = cmd_link(argparse.Namespace(path=str(project_path), dry_run=False, layers=layer_overrides(args)))
        link_status = {0: "PASS", 1: "FAIL"}.get(code or 0, "BLOCKED")
    report = {"schema": 1, "status": "PASS", "project": project_path.name, "removed": args.skill,
              "skills": manifest["skills"], "linked": link_status == "PASS", "link_status": link_status}
    if link_status in ("BLOCKED", "FAIL"):
        report["status"] = link_status
        report["reason"] = (f"Removed '{args.skill}' from the manifest of {project_path.name}, but `link` was "
                            f"{link_status} and the project artefacts were not regenerated; fix the layers "
                            "(see the link output) and run `skillsync link`")
        return finish(report, 2 if link_status == "BLOCKED" else 1)
    return finish(report, 0)


def cmd_skills_index(args) -> int:
    from skillsync_workflow.catalog import cmd_index
    return cmd_index(args)


def cmd_identity_show(args) -> int:
    from skillsync_workflow.dashboard import identity
    return identity.cmd_show(args)


def cmd_identity_unpair(args) -> int:
    from skillsync_workflow.dashboard import identity
    return identity.cmd_unpair(args)


def cmd_identity_pair(args) -> int:
    from skillsync_workflow.dashboard import identity
    return identity.cmd_pair(args)


def cmd_identity_ca_init(args) -> int:
    from skillsync_workflow.dashboard import team
    return team.cmd_ca_init(args)


def cmd_identity_init(args) -> int:
    from skillsync_workflow.dashboard import team
    return team.cmd_init(args)


def cmd_identity_sign(args) -> int:
    from skillsync_workflow.dashboard import team
    return team.cmd_sign(args)


def cmd_identity_export(args) -> int:
    from skillsync_workflow.dashboard import team
    return team.cmd_export(args)


def cmd_identity_server_cert(args) -> int:
    from skillsync_workflow.dashboard import team
    return team.cmd_server_cert(args)


def cmd_identity_team(args) -> int:
    from skillsync_workflow.dashboard import registry
    return registry.cmd_team(args)


class _TopParser(argparse.ArgumentParser):
    """The root parser. When only one command was registered (parse first, import later), an error of the root parser
    (`unrecognized arguments`, an invalid command) first completes the tree, so its usage line lists every command as before."""
    complete_tree = None

    def error(self, message):
        if self.complete_tree is not None:
            complete, self.complete_tree = self.complete_tree, None
            complete()
        super().error(message)


def _complete_tree(subparsers, own_order, registered) -> None:
    """Register the workflow modules that were left out and restore the order of the full tree (own commands first)."""
    from skillsync_workflow import COMMAND_MODULES, register_subcommands
    register_subcommands(subparsers, skip=registered)
    choices = subparsers.choices
    ordered = list(own_order) + [command for _module, commands in COMMAND_MODULES for command in commands]
    items = {name: choices[name] for name in ordered if name in choices}
    items.update({name: choices[name] for name in choices if name not in items})
    choices.clear()
    choices.update(items)


def main() -> None:
    from skillsync_workflow import __version__
    parser = _TopParser(prog="skillsync")
    parser.add_argument("--version", action="version", version=f"skillsync {__version__}")
    subparsers = parser.add_subparsers(dest="command", required=True)

    def add_to_layer_flag(command_parser, what: str) -> None:
        command_parser.add_argument("--to-layer", dest="to_layer", metavar="ID",
                                    help=f"Layer receiving {what} (writing to the core layer requires --to-layer <core>)")

    init_parser = subparsers.add_parser(
        "init", help="Create a personal layer (= layers init --kind personal)",
        description="Create a personal layer: the directory skeleton, git init, hooks and a target stub, and register it in "
                    "the machine config. Same as `layers init --kind personal`. Writes only into the new layer directory "
                    "and the machine config.")
    init_parser.add_argument("directory", nargs="?", help="Layer directory (default: per-user layers dir)/<id>")
    init_parser.add_argument("--id", help="Layer id (default: directory name, or 'personal')")
    init_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    init_parser.set_defaults(func=cmd_init)

    import_parser = subparsers.add_parser(
        "import", help="Import skills and instructions of a project into a layer",
        description="Copy the skills (.github/skills) and the instructions file (.github/copilot-instructions.md) of a project "
                    "into a layer (personal unless --to-layer is given), after the leak check. Creates the project manifest "
                    "when it is missing. With --dry-run nothing is written.")
    import_parser.add_argument("path", help="Project path")
    import_parser.add_argument("--dry-run", action="store_true", help="Show what would be written without writing")
    add_to_layer_flag(import_parser, "the imported files (default: personal)")
    add_layer_flag(import_parser)
    import_parser.set_defaults(func=cmd_import)

    link_parser = subparsers.add_parser(
        "link", help="Link skills and instructions",
        description="Generate the project artefacts from the layers: skill links or copies, instruction files "
                    "(CLAUDE.md, AGENTS.md, copilot-instructions) and host files. Without a path it links every project "
                    "known to the machine config. Writes into the projects; use --dry-run to see the changes only.")
    link_parser.add_argument("path", nargs="?", help="Project path or .skillsync.yaml")
    link_parser.add_argument("--dry-run", action="store_true", help="Show what would change without writing anything")
    add_layer_flag(link_parser)
    link_parser.set_defaults(func=cmd_link)

    instr_parser = subparsers.add_parser(
        "instructions", help="Build instructions",
        description="Build only the instruction files of the projects (CLAUDE.md, AGENTS.md, copilot-instructions) from the "
                    "layers, without relinking skills. Without a path it builds every project known to the machine config. "
                    "With --dry-run nothing is written.")
    instr_parser.add_argument("path", nargs="?", help="Project path or .skillsync.yaml")
    instr_parser.add_argument("--dry-run", action="store_true", help="Show what would change without writing anything")
    add_layer_flag(instr_parser)
    instr_parser.set_defaults(func=cmd_instructions)

    pull_parser = subparsers.add_parser(
        "pull", help="Update every layer (layers update) and link",
        description="Update every configured layer (same as `layers update`), then run `link` for the selected projects. "
                    "Writes into the layer checkouts and the projects.")
    pull_parser.add_argument("path", nargs="?", help="Project path or .skillsync.yaml")
    pull_parser.set_defaults(func=cmd_pull)

    push_parser = subparsers.add_parser(
        "push", help="Send project changes back to the layers that own them",
        description="Send local changes of generated project files (instructions, skills, copies) back into the layers that "
                    "own them, after the leak check. New files go to the personal layer unless --to-layer is given. "
                    "With --dry-run nothing is written.")
    push_parser.add_argument("path", nargs="?", help="Project path or .skillsync.yaml")
    push_parser.add_argument("--dry-run", action="store_true", help="Show what would change without writing anything")
    add_to_layer_flag(push_parser, "new files (default: personal; also the consent to write core files)")
    add_layer_flag(push_parser)
    push_parser.set_defaults(func=cmd_push)

    watch_parser = subparsers.add_parser(
        "watch", help="Watch every layer and link on changes",
        description="Poll every configured layer and run `link` after each change; also copies the configured memory files. "
                    "Runs until interrupted (Ctrl+C); the exit code is the status of the last link.")
    watch_parser.add_argument("path", nargs="?", help="Project path or .skillsync.yaml")
    watch_parser.add_argument("--interval", type=float, default=2.0, help="Polling interval in seconds (default: 2.0)")
    watch_parser.set_defaults(func=cmd_watch)

    memory_parser = subparsers.add_parser(
        "memory-sync", help="Copy configured memory files to remote hosts (config memory_sync:)",
        description="Copy the memory files listed in the memory_sync section of the machine config to the configured remote "
                    "hosts with scp, one way. Source files are only read. With --dry-run nothing is copied.")
    memory_parser.add_argument("--dry-run", action="store_true", help="Show what would be copied")
    memory_parser.set_defaults(func=cmd_memory_sync)

    attribution_parser = subparsers.add_parser(
        "attribution", help="Switch off the AI attribution of the host for the user (explicit; `link` does it per project)",
        description="Show or set the host setting that switches off the AI attribution in commits and pull requests. "
                    "Without options it only reads ~/.claude/settings.json and reports the state. --user writes the setting "
                    "there (other keys stay, a backup is kept). The managed settings file is never written.")
    attribution_parser.add_argument("--user", action="store_true", help="Write the setting into ~/.claude/settings.json (other keys stay)")
    attribution_parser.add_argument("--dry-run", action="store_true", help="Show what would be written")
    attribution_parser.add_argument("--print-managed", action="store_true", help="Print the object for the managed settings file (never written)")
    attribution_parser.set_defaults(func=cmd_attribution)

    list_parser = subparsers.add_parser(
        "list", help="List available skills (with the providing layers)",
        description="List the skills available in the active layers, with the layers that provide each one. Read-only.")
    add_layer_flag(list_parser)
    list_parser.set_defaults(func=cmd_list)

    add_parser = subparsers.add_parser(
        "add", help="Add skill to project",
        description="Add an existing skill to the skills list of the project manifest and run `link`. The skill must exist "
                    "in an active layer. Writes the manifest and the project artefacts.")
    add_parser.add_argument("project", help="Project path")
    add_parser.add_argument("skill", help="Skill name to add")
    add_layer_flag(add_parser)
    add_parser.set_defaults(func=cmd_add)

    skills_parser = subparsers.add_parser(
        "skills", help="Manage skills",
        description="Manage skills: create a skill in a layer (add), list the skills of a project (list), remove one from "
                    "the project manifest (remove) or generate the skill index (index).")
    skills_subparsers = skills_parser.add_subparsers(dest="skills_command", required=True)

    skills_add_parser = skills_subparsers.add_parser(
        "add", help="Create new skill",
        description="Create a skill skeleton (skills/<name>/SKILL.md) in a layer, personal unless --to-layer is given, after "
                    "the leak check. With --add-to-project it also adds the skill to that project manifest.")
    skills_add_parser.add_argument("name", help="Skill name (e.g., kubernetes-patterns)")
    skills_add_parser.add_argument("--add-to-project", help="Also add the new skill to the manifest of this project path and link it")
    add_to_layer_flag(skills_add_parser, "the new skill (default: personal)")
    add_layer_flag(skills_add_parser)
    skills_add_parser.set_defaults(func=cmd_skills_add)

    skills_list_parser = skills_subparsers.add_parser(
        "list", help="List project skills with status and metadata (read-only)",
        description="List the skills of a project with their status (active, companion, suggested, available) and metadata. "
                    "Read-only; prints one JSON report.")
    skills_list_parser.add_argument("path", nargs="?", default=".", help="Project path or .skillsync.yaml (default: .)")
    add_layer_flag(skills_list_parser)
    skills_list_parser.add_argument("--status", help="Comma list: active,companion,suggested,available (default: all)")
    skills_list_parser.add_argument("--json", action="store_true", help="JSON output (the only format)")
    skills_list_parser.set_defaults(func=cmd_skills_list)
    skills_remove_parser = skills_subparsers.add_parser(
        "remove", help="Remove an explicit skill from the project manifest",
        description="Remove a skill listed explicitly in the project manifest (the mirror of `add`), then run `link` unless "
                    "--no-link is given. Skills that come from companions, tags or profiles cannot be removed here.")
    skills_remove_parser.add_argument("project", help="Project path")
    skills_remove_parser.add_argument("skill", help="Skill name to remove")
    skills_remove_parser.add_argument("--no-link", action="store_true", help="Edit the manifest without running link")
    skills_remove_parser.add_argument("--json", action="store_true", help="JSON report")
    add_layer_flag(skills_remove_parser)
    skills_remove_parser.set_defaults(func=cmd_skills_remove)
    skills_index_parser = skills_subparsers.add_parser(
        "index", help="Generate the skill index from the merged skill catalog into the cache (never into a layer)",
        description="Generate the skill index from the merged skill catalog and write it to the cache, never into a layer. "
                    "With --check it only compares the cached index and writes nothing; with --stdout it prints the index.")
    add_layer_flag(skills_index_parser)
    skills_index_parser.add_argument("--check", action="store_true", help="Exit 1 when the cached index is stale")
    skills_index_parser.add_argument("--stdout", action="store_true", help="Print the index instead of writing the cache")
    skills_index_parser.set_defaults(func=cmd_skills_index)

    identity_parser = subparsers.add_parser(
        "identity", help="Pair, show or remove the browser pairings of the owner of this computer",
        description="The owner identity of this computer: browsers paired once are recognised by the status page without a "
                    "password. The store lies beside the machine config and keeps only digests of the credentials; secrets "
                    "and digests are never printed. `pair` pairs a browser (terminal only), `show` reads, `unpair` removes every pairing.")
    identity_subparsers = identity_parser.add_subparsers(dest="identity_command", required=True)
    identity_show_parser = identity_subparsers.add_parser(
        "show", help="Show the paired browsers of this computer and their last use (read-only)",
        description="Show how many browsers are paired on this computer, when each one was paired and last used. Read-only, "
                    "no terminal needed. An unsafe or damaged store is reported as BLOCKED and gives no identity.")
    identity_show_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    identity_show_parser.set_defaults(func=cmd_identity_show)
    identity_unpair_parser = identity_subparsers.add_parser(
        "unpair", help="Remove every browser pairing of this computer",
        description="Remove every browser pairing of this computer at once: the paired browsers lose the owner identity at "
                    "their next request. No terminal needed (it only takes rights away). A symlinked store or one of "
                    "another user is refused.")
    identity_unpair_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    identity_unpair_parser.set_defaults(func=cmd_identity_unpair)
    identity_pair_parser = identity_subparsers.add_parser(
        "pair", help="Pair the browser of this computer with a running status page (terminal only)",
        description="Print a one-time address http://skillsync.localhost:<port>/_identity/pair#t=<token> of a running status page, "
                    "valid for 2 minutes; opened in the browser of this computer it pairs that browser. Needs a terminal. Refused "
                    "when no status page of this version runs, when it does not answer under skillsync.localhost, or when another "
                    "program listens on [::1] at its port.")
    identity_pair_parser.add_argument("--port", type=int, default=None,
                                      help="The port of the status page to pair with (default: the default page port, else the lowest)")
    identity_pair_parser.set_defaults(func=cmd_identity_pair)
    identity_ca_parser = identity_subparsers.add_parser(
        "ca-init", help="Create the certificate authority (CA) of a team (terminal only)",
        description="Create the team CA with openssl: an EC P-256 key encrypted with a password typed twice (it never appears in an "
                    "argument), a self-signed certificate with CRITICAL name constraints (give at least one permitted name, address "
                    "range or e-mail domain), valid 10 years by default. The default directory is team-ca beside the identity store "
                    "(mode 700). An existing CA is never overwritten. Needs a terminal and the openssl command.")
    identity_ca_parser.add_argument("--name", required=True, help="Common name of the CA")
    identity_ca_parser.add_argument("--permitted-dns", action="append", default=[], metavar="DOMAIN",
                                    help="Permitted DNS domain (repeatable); a domain covers its subdomains")
    identity_ca_parser.add_argument("--permitted-ip", action="append", default=[], metavar="CIDR",
                                    help="Permitted address range, e.g. 10.20.0.0/16 (repeatable)")
    identity_ca_parser.add_argument("--permitted-email", action="append", default=[], metavar="DOMAIN",
                                    help="Permitted e-mail domain (repeatable)")
    identity_ca_parser.add_argument("--days", type=int, default=3650, help="Validity in days (default 3650)")
    identity_ca_parser.add_argument("--dir", default=None, help="Directory of the CA (default: team-ca beside the identity store)")
    identity_ca_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    identity_ca_parser.set_defaults(func=cmd_identity_ca_init)
    identity_init_parser = identity_subparsers.add_parser(
        "init", help="Create the key of a team member and a certificate request",
        description="Create an EC P-256 key (mode 600, in the identity directory, never overwritten) and a certificate request for "
                    "the owner of the team CA. Prints the path of the request and the first 16 characters of the key fingerprint. "
                    "Needs the openssl command.")
    identity_init_parser.add_argument("--name", required=True, help="Name of the member (the common name of the certificate)")
    identity_init_parser.add_argument("--email", default=None, help="E-mail address to put in the certificate")
    identity_init_parser.add_argument("--dir", default=None, help="Directory of the key (default: the identity directory)")
    identity_init_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    identity_init_parser.set_defaults(func=cmd_identity_init)
    identity_sign_parser = identity_subparsers.add_parser(
        "sign", help="Sign the certificate request of a member with the team CA (terminal only)",
        description="The owner of the team CA signs a request: client authentication only, not a CA, the name of the request, "
                    "valid 365 days by default (825 at most). Extensions asked for in the request are ignored. Prints the SHA-256 "
                    "digest of the certificate (the registry entry). Needs a terminal (the CA key password) and the openssl command.")
    identity_sign_parser.add_argument("csr", help="The certificate request of the member")
    identity_sign_parser.add_argument("--days", type=int, default=365, help="Validity in days (default 365, at most 825)")
    identity_sign_parser.add_argument("--ca-dir", default=None, help="Directory of the CA (default: team-ca beside the identity store)")
    identity_sign_parser.add_argument("--out", default=None, help="Certificate file to write (default: <name>.pem beside the request)")
    identity_sign_parser.add_argument("--email", default=None, help="E-mail address for the certificate (default: the one in the request)")
    identity_sign_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    identity_sign_parser.set_defaults(func=cmd_identity_sign)
    identity_export_parser = identity_subparsers.add_parser(
        "export", help="Export the key and certificate of a member as a .p12 file (terminal only)",
        description="Make a .p12 file with the member key, the certificate and the CA certificate, protected by a password typed twice "
                    "(asked again only when the file is imported into a browser). The file is mode 600 and never overwritten. "
                    "Needs a terminal and the openssl command.")
    identity_export_parser.add_argument("--cert", default=None, help="Certificate of the member (default: the only .pem in the identity directory besides ca.pem)")
    identity_export_parser.add_argument("--ca-cert", default=None, help="CA certificate (default: ca.pem in the identity directory)")
    identity_export_parser.add_argument("--out", default=None, help="The .p12 file to write (default: beside the certificate)")
    identity_export_parser.add_argument("--dir", default=None, help="Directory of the member key (default: the identity directory)")
    identity_export_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    identity_export_parser.set_defaults(func=cmd_identity_export)
    identity_server_parser = identity_subparsers.add_parser(
        "server-cert", help="Issue the TLS certificate of the Kokpit server with the team CA (terminal only)",
        description="The owner of the team CA issues a certificate for the Kokpit server: a new EC P-256 key (mode 600, not encrypted, "
                    "so the server starts without a person), server authentication only, not a CA, the given names and addresses in "
                    "the subject alternative name, valid 365 days by default (825 at most). The result is checked under the CA "
                    "(including its name constraints) before anything is written; a name outside them is refused and nothing is "
                    "written. Writes server.pem (certificate, then the CA certificate) and server.key to the output directory "
                    "(default: server beside the identity store); existing files are never overwritten. Needs a terminal (the CA key "
                    "password) and the openssl command.")
    identity_server_parser.add_argument("--host", action="append", default=[], metavar="NAME",
                                        help="DNS name of the server (repeatable; `*.` allowed only as the first label)")
    identity_server_parser.add_argument("--ip", action="append", default=[], metavar="ADDRESS", help="IP address of the server (repeatable)")
    identity_server_parser.add_argument("--days", type=int, default=365, help="Validity in days (default 365, at most 825)")
    identity_server_parser.add_argument("--ca-dir", default=None, help="Directory of the CA (default: team-ca beside the identity store)")
    identity_server_parser.add_argument("--out-dir", default=None, help="Directory for server.pem and server.key (default: server beside the identity store)")
    identity_server_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    identity_server_parser.set_defaults(func=cmd_identity_server_cert)
    identity_team_parser = identity_subparsers.add_parser(
        "team", help="List the team registry of the organisation layer or check a certificate against it (read-only)",
        description="The registry of the team is identity/team.yaml in the organisation layer. It counts only as committed in the layer "
                    "repository (HEAD): a file that differs from the commit, a layer that is no git checkout or a damaged file gives no "
                    "members. `list` shows the members and the state of the registry (approved, dirty, missing, invalid, no-git); "
                    "`check` tells whether a fingerprint (64 hex digits) or a certificate file (PEM) is in the approved registry. "
                    "Members are added or removed by a commit of that file in the layer; nothing here writes it.")
    identity_team_subparsers = identity_team_parser.add_subparsers(dest="team_command", required=True)
    identity_team_list_parser = identity_team_subparsers.add_parser(
        "list", help="Show the members and the state of the registry",
        description="Show the members of the registry of the organisation layer and its state. Read-only.")
    add_layer_flag(identity_team_list_parser)
    identity_team_list_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    identity_team_list_parser.set_defaults(func=cmd_identity_team)
    identity_team_check_parser = identity_team_subparsers.add_parser(
        "check", help="Tell whether a fingerprint or a certificate file is in the approved registry",
        description="Exit 0 when the SHA-256 fingerprint (64 hex digits, any letter case) or the certificate file (PEM) is a member in the committed "
                    "registry, 1 when it is not, 2 when the registry is not approved (dirty, missing, invalid, no git) or the input is bad.")
    identity_team_check_parser.add_argument("subject", metavar="FINGERPRINT-OR-PEM", help="A SHA-256 fingerprint (64 hex digits) or a certificate file")
    add_layer_flag(identity_team_check_parser)
    identity_team_check_parser.add_argument("--json", action="store_true", help="Print the report as JSON instead of text")
    identity_team_check_parser.set_defaults(func=cmd_identity_team)

    # One command needs only its own module: parse first, import later (the full tree is built for `--help`, `completion`
    # and unknown commands, where the help and the error text list every command).
    first = sys.argv[1] if len(sys.argv) > 1 else None
    own_order = list(subparsers.choices)
    own_commands = set(own_order)
    lean = first is not None and (first in own_commands or first == "--version")
    try:
        from skillsync_workflow import COMMAND_MODULE, FULL_TREE_COMMANDS, register_subcommands
        if lean:
            parser.complete_tree = lambda: _complete_tree(subparsers, own_order, None)   # no workflow module is needed to run it
        elif first in COMMAND_MODULE and first not in FULL_TREE_COMMANDS:
            register_subcommands(subparsers, only=first)
            parser.complete_tree = lambda: _complete_tree(subparsers, own_order, first)
        else:
            register_subcommands(subparsers)
    except ModuleNotFoundError as exc:
        if exc.name != "skillsync_workflow":
            raise
        # Older Windows installations can still run legacy sync commands.
        pass

    try:
        from skillsync_workflow.argtools import intermix_leaf_parsers
    except ModuleNotFoundError:   # an old installation without the module: the plain parsers
        pass
    else:
        intermix_leaf_parsers(parser)   # Python before 3.12: options between positionals (see argtools)
    try:
        from skillsync_workflow.cli_help import finish
    except ModuleNotFoundError:   # an old installation without the module
        pass
    else:
        finish(parser)   # `Exit codes:` epilogs and node keys from the tree (see cli_help)
    argv = sys.argv[1:]
    head, tail = argv, None
    if argv and argv[0] == "test-run":
        try:
            from skillsync_workflow.testing.test_run import split_command
        except ModuleNotFoundError:
            pass
        else:
            head, tail = split_command(argv)
    args = parser.parse_args(head)
    if tail is not None:
        args.command = tail   # `test-run ... -- <command>`: the same on every Python (see `split_command`)
    try:
        from skillsync_workflow import linkage
    except ModuleNotFoundError:   # an old installation without the module
        pass
    else:
        linkage.print_notice(args.command if isinstance(args.command, str) else "", getattr(args, "path", None), argv)
    try:
        result = args.func(args)
    except (ValueError, OSError, yaml.YAMLError) as exc:
        parser.exit(2, f"skillsync: {exc}\n")
    if result:
        sys.exit(result)


def run() -> None:
    """Console entry point (`skillsync`, wrapper, `python -m skillsync_workflow`)."""
    ensure_utf8_streams()
    sys.exit(main())


if __name__ == "__main__":
    run()
