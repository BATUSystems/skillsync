"""Project configuration of the generator: the machine config, the layers of a project, the expanded skill list and the switches read from them.

Moved from `cli` (CORE-2120-M4), so that modules of `generator` read them without importing `cli`; `cli` keeps the same objects under the same
names (deprecated, until 2.14.0). `layers` and `project_context` are imported on use only."""
import fnmatch
import re
from pathlib import Path

from . import claude_manifest
from .common import conditional_skill_alias
from .common import load_yaml as parse_yaml

# Workflow skill: `feature` is canonical; `agentflow` is the deprecated name, accepted in manifests as an
# alias (and used as a transitional fallback while the library still ships `skills/agentflow`).
# Mirrored in skillsync_workflow/common.py (tests keep both copies identical).
WORKFLOW_SKILL = "feature"
LEGACY_WORKFLOW_SKILL = "agentflow"
WORKFLOW_COMPANIONS = ("workflow", "pre-implement", "smart-test", "bugfix", "codereview")
# Removed skills kept as manifest aliases: `go-jira` (removed from the library) resolves to `acli`.
# Mirrored in skillsync_workflow/common.py (tests keep both copies identical).
REMOVED_SKILL_ALIASES = {"go-jira": "acli"}

LAYERSET_KEY = "_layerset"      # LayerSet attached to the config dict by `with_layers` (link, instructions)
SAFE_SKILL_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]*")


def load_yaml(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as handle:
        data = parse_yaml(handle) or {}
    return data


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


def config_layers(config: dict):
    """LayerSet attached by `with_layers`; otherwise resolved like a command without a project."""
    layerset = config.get(LAYERSET_KEY)
    if layerset is None:
        layerset = resolve_project_layers(None, config)
    return layerset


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


def project_skills(manifest: dict, config: dict) -> list[str]:
    return expand_skills(manifest.get("skills", []), config_layers(config), config.get("tags", {}), manifest)


def has_feature(manifest: dict, config: dict) -> bool:
    expanded = project_skills(manifest, config)
    return WORKFLOW_SKILL in expanded or LEGACY_WORKFLOW_SKILL in expanded


def claude_enabled(manifest: dict) -> bool:
    return claude_manifest.enabled(manifest)
