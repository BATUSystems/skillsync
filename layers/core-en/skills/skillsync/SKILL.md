---
name: skillsync
description: Skillsync workflow guide for managing skill layers (core, org, personal), adding new skills, syncing instructions between projects and their owning layers, and understanding symlink-based skill distribution
user-invokable: true
---

# Skillsync — managing Copilot skill layers

Skillsync is a local CLI tool (`~/.local/bin/skillsync`) that synchronizes skills and instructions between layers (core, org, personal) and projects. It handles many projects at once through symbolic links.

> **Documentation and generator code:** a separate project `<skillsync repo directory>`
> (`README.md` with the map; `docs/layers-authoring.md`, `docs/cli.md`, `docs/manifest.md`, `docs/architecture.md`,
> `docs/workflow.md`, `docs/development.md`). This skill is an operational summary; when they disagree,
> the code and `docs/` of that repo decide. Make generator changes there, not in the scripts repo.

## System architecture

Content lives in **layers** (`layer.yaml` at the root of the layout): `core` (the core: `_base.md`, hooks, general skills), `org` (the user's organizations: people, structure, instances) and `personal` (own). The list of layers (`layers`) and the selection rules (`layer_rules`, by the resolved project path) exist only in `~/.config/skillsync/config.yaml`; the project manifest does not choose layers. A layer listed later wins per file; `org` does not override the core without `allow_override`. There is no `library:` mode. Every layer has the layout below:

```
<layer>/
├── skills/
│   ├── <skill-name>/
│   │   └── SKILL.md        ← SOURCE OF TRUTH for skills (feeds .github/skills/ AND .claude/skills/)
│   └── ...
├── agents/
│   └── <name>.md          ← Claude Code subagents (frontmatter name/description/tools/model)
├── hooks/
│   ├── check-tests.py      ← Stop hook (test gate), one Python script for Linux and Windows
│   ├── check-closure.py    ← Stop hook (plan closure), standard library only
│   ├── guard-commands.py   ← PreToolUse (Bash) hook: ban on AI tool footers and signatures in texts written by commands (always), refusal of permanent deletion and the subagent commit boundary (`hooks.subagent_commit`), standard library only
│   ├── session-context.py  ← SessionStart hook (startup, resume, clear, compact): project and plan context, `hooks.session_context`
│   ├── guard-generated.py  ← PreToolUse (Write, Edit, NotebookEdit) hook: warning when a generated file is edited, `hooks.guard_generated`
│   └── check-subagent-report.py ← SubagentStop hook: warning when a writing subagent returned no report, `hooks.subagent_report`
└── instructions/
    ├── _base.md             ← shared preamble (persona, workflow)
    └── <template>.md        ← project-specific instructions

layer.yaml                  ← id, kind, version, core_min, requires, budgets

<project>/.github/
├── skills/
│   └── <skill-name>/     ← symlink -> layer file or a composite from many layers (skillsync cache)
├── copilot-instructions.md ← concatenation of _base + template (built by skillsync)
└── .skillsync.yaml         ← project manifest

<project>/CLAUDE.md          ← Claude Code header + _base + THE SAME template (for Claude Code)

<project>/.claude/
├── skills/<skill>          ← symlink (or copy) - mirror of skills: from the manifest
├── agents/<agent>.md       ← symlink (or copy) - with `feature` all roles (like Codex); `agents:` narrows them
├── hooks/check-tests.py    ← COPY - only when hooks.stop_tests: true and the project does NOT have `feature`
├── hooks/check-closure.py  ← COPY - projects with `feature`, unless the three `hooks.*` keys (below) are all `false`
├── hooks/guard-tests.py, test-tools.json ← COPIES next to the hook, when hooks.guard_tests: warn (default in projects with `feature`/`dispatch`)
├── hooks/guard-commands.py ← COPY - every project with Claude Code (the deletion part only with `feature` or `dispatch`, unless hooks.guard_delete: off; key hooks.delete_allow: extra targets exempt from the block)
├── hooks/session-context.py ← COPY - when the hook is enabled by `hooks.session_context` (SessionStart; default in projects with `feature` or `dispatch`)
├── hooks/guard-generated.py ← COPY - when the hook is enabled by `hooks.guard_generated` (PreToolUse on `Write|Edit|NotebookEdit`; default `warn` in projects with `feature` or `dispatch`)
├── hooks/check-subagent-report.py ← COPY - when the hook is enabled by `hooks.subagent_report` (SubagentStop; default `warn` in projects with `feature` or `dispatch`)
├── hooks/secret-files.json ← COPY of the list of patterns of files with secrets, when the blocking is on (`hooks.guard_secrets`)
├── hooks/attribution-patterns.json ← COPY of the data for the ban on AI footers and signatures (one source: skillsync_workflow/data/attribution-patterns.json)
├── settings.json           ← COMMITTED, hand-curated; skillsync adds only the tests Stop hook here (`hooks.stop_tests`)
├── settings.local.json     ← ignored; skillsync merges entries here: Stop (plan closure), PreToolUse (command guard and generated-file guard), SessionStart, SubagentStop, and the block of rules for files with secrets in `permissions.deny`
└── .gitignore              ← entries per managed file (not whole directories)
```

**Key rule**: `.github/skills/*/` are **symlinks**, NOT originals. `copilot-instructions.md` and `CLAUDE.md` are both derived (`_base` + `<template>.md`); the source of truth is always the layers, never either of these two generated files directly.

## Commands

| Command | Direction | Description |
|---------|----------|------|
| `skillsync link <path>` | layers → project | Creates skill symlinks (a skill from many layers = a composite of symlinks), builds `copilot-instructions.md` **and** `CLAUDE.md` from `_base` + template (creates `CLAUDE.md` if the project does not have one yet) |
| `skillsync push <path> [--to-layer ID]` | project → layer | Writes changes to the layer that owns the file (new file: `--to-layer`, default personal); to `core` only with `--to-layer <core>`, otherwise `[info]` and skipped; `leakcheck` runs before writing (leak = exit 1, layer not writable = 2). Copies the local part of `copilot-instructions.md` **and/or** `CLAUDE.md` to the same template (cuts off `_base` at the marker `<!-- SKILLSYNC:BASE-END -->`; for `CLAUDE.md` it first also cuts off the required Claude Code header) |
| `skillsync layers init\|add\|update\|list\|use\|check\|migrate` | config and layers | `init` creates a personal layer, `add` attaches a source, `update [id]` updates checkouts (`pull` = `update` + `link`), `list`/`check [--project P] [--isolation] [--json]` show and validate the effective set, `use` sets `layer_rules`, `migrate` (dry-run by default) moves an old config |
| `skillsync leakcheck <directory\|project> [--target ID] [--staged\|--range A..B\|--history\|--text FILE\|--stdin]` | read only | identity leak scan (FAIL = exit 1); `--text`/`--stdin` scan text from outside git (PR description, release note) before publishing; `leakguard install-hook <repo>` installs local pre-commit/pre-push hooks; `leakcheck` in the working directory of a `public` target clone warns about their absence; target key `targets.<id>.committer_allow` in the machine config (addresses only as committer/tagger, e.g. a host's `noreply`; not for `pre-commit`) |
| `skillsync instructions <path>` | layers → project | Only rebuilds `copilot-instructions.md` and `CLAUDE.md` without touching symlinks |
| `skillsync skills index [--check]` | layers | Generates the skill index from `workflow/skill-catalog.yaml` (cache or stdout); `--check` → exit 1 when stale |
| `skillsync suggest <path>` | read only | JSON: skills to add/remove according to the catalog (organization, technologies) |
| `skillsync skills list <path> [--status S] --json` | read only | JSON `schema: 1`: project skills (active/companion/suggested/available) with metadata |
| `skillsync skills remove <project> <skill> [--no-link]` | manifest write | removes an explicit entry from `skills:` (the reverse of `add`), then `link` |
| `skillsync test-run <path> --run ID --step ID -- <command>` | write (test events in the run) | runs a test command through the shared runner; the command's output unchanged; exit code: PASS 0, `FAIL` = the command's code, 124 timeout, 127 program missing, command code 0 without a recorded `PASS` = 2 (stderr line `test-run: exit code 2: …`; command code 2 is indistinguishable from BLOCKED 2 by the code alone, stderr tells them apart); `--import` 0 on a correct import; code 0 is lifted only by `--allow-no-count <reason>` and `--allow-skips` (zero executed tests has no lift); `--run ID` (also with `--import`) requires a run trace in `.skillsync/runs/` (a `<ID>/` directory or a `<ID>.json` file), without it BLOCKED 2; the Cockpit shows the results (the “Tests” tab); a `[T]` step requires such evidence in `checkpoint`; `--manifest FILE` (before `--`): a manifest from outside the repository |
| `skillsync status <path> --json` | read only | JSON `schema: 1`: plans with progress (`## Progress`; statuses `draft|approved|in_progress|done|archived|unknown`, `archived` without `needsHuman`, `needsHuman: closure` for `in_progress` with all steps `[x]` or for `approved` with finished work (all `[x]` and at least one step other than an act step), `pull_request` when such a plan (`in_progress` or `approved` with finished work) has `Ticket:` without `PR:`, `acceptance` for `done` with an `Acceptance` step without the final consent word (`READY` in `pr`, `CP` in `direct`) in `approvals.jsonl` of the plan's run (the active run, the sha of the commit with the `done` plan); the plan line `Directory:` (the choice of the working directory from “GO plan”, [workdir](../feature/references/workdir.md)) is not read by `status` or `dashboard`: the session reads it on resumption; a plan record also has `summary`, the text of the “Summary for humans” section or `null`, a `done` plan the field `closure` (`state`: `none`, `tracked`, `final`, `bad-line`, `foreign`, `open`; `sha` with `tracked`), and an `approved` one the field `abandoned`; `doctor` warns about `closure` and about a missing summary in a `draft`/`approved` plan), specs, FRD files (without content), runs, leases; a plan record with a `Spec:` line has `preImplement` {`required`, `sections`, `run`, `report`, `verdict`, `warning`}: a non-blocking warning about a missing `pre-implement*.md` (first line `Verdict: READY\|NEEDS_CHANGES\|BLOCKED`) in `.skillsync/runs/<run-id>/` for the spec sections Contracts/Migration/Data |
| `skillsync status <path> --open-plan --json` | read only | the question of the session start hook: `{schema, status, project, plans}` with at most one plan (the newest by name that is neither `done` nor `archived`; fields `path`, `title`, `status`, `statusText`, `steps`, `needsHuman`) plus `linkage` and `linkageNote` as in the full `status`; reads no specs, FRD files or claims |
| `skillsync plan approve\|archive\|unarchive\|abandon <project> <file> [--manifest FILE] [--json]` | write of the `Status:` line (abandoning and restoring also the `Porzucony:`/`Abandoned:` line) | only `draft` → `approved` / `done` → `archived` / `archived` → `done` (with the `Porzucony:`/`Abandoned:` line → `approved`) / an abandoned `approved` → `archived` (no `[x]`, no local run, unchanged for over 14 days; audit) in `docs/plans/*.md`; the rest of the file unchanged; the result has `warnings[]` (the same pre-implement warning, without effect on the status and exit code); an error = exit 2, `BLOCKED`; `approve` refuses a `draft` plan that breaks F1–F6 (`BLOCKED`, `code: plan_format`, `violations[]`), the file unchanged; `--manifest FILE` (also in `spec approve`): the manifest from a file outside the repository, e.g. a plans repository without a manifest; the document and the lock stay under `<project>` |
| `skillsync plan new <project> <slug> [--spec FILE] [--json]` | writes a new file | `docs/plans/<date>-<slug>.md` with the plan skeleton in the language of the project (status `draft`, the `Run:` line, all the sections of the `plan-details` template); it does not overwrite an existing file; a bad slug, a link, a missing spec with `--spec` = exit 2, `BLOCKED`, nothing written |
| `skillsync plan check <project> <file> [--json]` | read only | checks the format of a plan `docs/plans/*.md` (rules F1–F6: status, run, steps table, `## Progress`, TESTS, version); all violations at once with the line and the way to fix; PASS 0, `BLOCKED` 2, never 1; run it before asking about “GO implement” |
| `skillsync knowledge init <path> [--dry-run]` | project | Creates the missing `docs/domain/index.yaml`, `docs/lessons/index.yaml`, `docs/README.md` (never overwrites) |
| `skillsync map <path> [--check]` | project | Generates `.skillsync/map.md` (repo map); `--check` → exit 1 when stale/missing |

After cloning the repository or running `git worktree add`, run `skillsync link <directory>`: the skills of the manifest are not in git (`link` installs them), and `doctor`, `route` and `status` (and a one-line warning on stderr in other commands; `SKILLSYNC_NO_LINK_NOTICE=1` switches it off) say plainly which ones are missing.

`link`, `push` and `instructions` have `--dry-run` (shows `[dry-run] Would ...`, writes nothing); use it before the first real `link` on a new project. Operations are idempotent: a second `link` without changes in the layers prints nothing.

Write boundary (`link`, `instructions`, `watch`, `pull`, `add`, `import`, `skills remove`, also `--dry-run`): a managed directory (`.github`, `.github/skills`, `.claude`, `.agents/skills`…) linked out of the project (also dangling) or a `.github/skills` that points to another directory = `[blocked]`, exit 2, nothing is written in that project (the other projects of the run go on); a write or removal through a link that leaves the project or goes into `.git` = `[error]`, exit 1, the rest of the project is linked. In `.github/skills` `link` removes only its own entries (a link, never its target; an untouched copy from the state); a foreign entry stays with `[warn] Keeping …`, and a foreign entry named like a listed skill that differs from the source gives `[error]` and exit 1 (move it out or delete it). Do not work around this by changing the layout without the user's consent: report the path and the target.

The common flag `--layer id=path` (repeatable; path = a layer directory with `layer.yaml`) replaces the layers for one command; the `,synthetic` form (the 0.9.x bridge) is rejected (`synthetic-refused`). No `layer_rules` match or a config without `layers` = `BLOCKED` (exit 2).

### Installation and `skillsync setup`

- The `install.sh` installer (Linux, WSL2, macOS; native Windows → a WSL2 message, exit 2) from a release tag: installs `uv` if it is missing,
  `uv tool install --force git+https://github.com/BATUSystems/skillsync@<tag>`, checks that `skillsync --version` = the tag and runs `skillsync setup "$@"`.
  No sudo; requires `git` and `curl` (does not install them). Refuses to overwrite a foreign `skillsync` on PATH (`SKILLSYNC_INSTALL_FORCE=1` allows it).
  Variables: `SKILLSYNC_TAG`, `SKILLSYNC_INSTALL_SPEC`, `SKILLSYNC_NO_SETUP=1`. Codes: 0, 2 (environment), 3 (installation).
- `skillsync setup [--yes] [--dry-run] [--json] [--core-source URL] [--core-ref REF] [--org ID --org-source URL [--org-ref REF]] [--match GLOB]...`:
  steps `author-email` (before the layers), `core`, `org` (first `git ls-remote`, 30 s limit; layer read-only),
  `rule` (`**: [core]` with empty `layer_rules`; with an organization `layers use --match`, default `**`), `check` (`layers check` on a sample directory).
  Idempotent: a second run gives `unchanged`. Statuses: PASS 0, FAIL 1 (`layers check`), BLOCKED 2.
- Does not update the tool or a core pinned to a tag. To update: rerun `install.sh` from the new tag or
  `uv tool install --force …@<tag>` + `skillsync layers update core --ref <tag>`. `skillsync pull` refreshes only checkouts and links.
- Completion in bash, zsh and PowerShell: `skillsync completion bash|zsh|powershell` (script to stdout), `skillsync completion install|uninstall [--shell S] [--dry-run] [--json]`; the installer and `setup` install it themselves, `SKILLSYNC_NO_COMPLETION=1` skips it. Details: `<skillsync repo directory>/docs/cli.md`.

### Machine migration

`skillsync layers migrate --layer-source core=<directory with layer.yaml>` (dry-run) shows how the existing config will be moved to layers; `--apply` writes the config with a backup (old `library` → `legacy_library`). A config with the 0.9.x bridge (`synthetic`) gets an entry replaced by a real `core` layer. Migration and the generator update go together; afterwards `skillsync-ctl restart`, then `skillsync link`.

### Claude Code: agents, the Stop hook, settings.json

- `.claude/skills/` and `.claude/agents/` **are not entirely owned by skillsync** (projects keep their own files there). Skillsync cleans up and replaces only symlinks to layers (or untouched copies from the state file), never plain files it did not create itself; on a name collision it prints `[warn] Skipping ...`.
- Every project with Claude Code gets the PreToolUse hook `guard-commands.py`: always with the ban on AI tool footers and signatures in commits, PRs and tasks (`--attribution on`, no switch) and the key `attribution` (empty `commit` and `pr`) in `.claude/settings.local.json`; the deletion part (refusal of permanent deletion) only in projects with `feature` or `dispatch`. `link` merges a single entry (backup, a file tracked by git is skipped, `.skillsync/` ignored); `hooks.guard_delete: off` turns off only the deletion part. The sub-agent boundary covers writing git and `gh pr` commands and every `glab mr` except reading (`view|show|list|ls|diff`); in every session the hook also refuses a `glab` write whose text has a GitLab quick action (a line starting with `/word`). `skillsync attribution --user` writes the same setting to `~/.claude/settings.json` (explicitly); `layers check` and `doctor` give FAIL for text of forbidden attribution in a layer or instructions. The `--subagent-commit` argument of the command guard (`hooks.subagent_commit`: default `deny` in projects with `feature` or `dispatch`, `off` in the rest; with `off` it does not enter the entry) is the subagent's commit boundary: it works only for calls with a non-empty `agent_id`. The publish boundary (`hooks.publish_boundary: deny|off`, default `deny` in every project with Claude Code; arguments `--publish-boundary`, `--delivery`, `--base`) refuses in the main session and for subagents a forced push on a protected branch (`delivery.base`, `main`, `master`, `develop`), deletion of a protected branch, a push of tags, a merge, a release (`gh release create`) and writes on protected refs, in the delivery `pr` (also without `delivery.mode`) a plain push on a protected branch, in `direct` a plain push on a protected branch other than the base and the current working branch (also `--all`, `--branches`, `:`, `refs/heads/*` and after a branch switch in the same command), and an unresolvable push target always (give a `source:target` refspec); more than 32 candidate directories after `cd` mean a refusal of every `git push` in the command (run the push as a separate command). The secret scan gate before a push also sees a `git push` inside substitutions, `bash -c` and `eval` (up to 4 levels). The exception is for the main session only and only after an explicit command of the user: `SKILLSYNC_GUARD_EXCEPT='<reason>' <command>`, for a merge and for a plain push on another protected branch in `direct` with a quote of the command in „…” or "…" (a forced push needs no quote). `doctor` reports drift of the arguments.
- **Files with secrets** (`hooks.guard_secrets: deny|off`, default `deny` in every project with Claude Code): `link` writes a block of `Read(…)` rules between markers at the start of `permissions.deny` in `settings.local.json`, copies `secret-files.json` and adds `--secrets deny` to the hook. Protected: `.envrc`, `.env`, `*.env`, `.env.*`, `.npmrc`, `*.credentials.json`, `ConnectionString.config` (the sample files `*.example`, `*.sample`, `*.template` stay open) and home directories such as `~/.ssh` and `~/.aws`; a copy, an archive and a move (`cp`, `mv`, `rsync`, `scp`, `tar`, `zip`) of a directory from that list, `~/.config`, `~/.kube`, `~/.docker`, `~/.nuget` and the whole `~` are refused too (the user makes a backup), and so is the content of a file sent by `git commit -F` and `gh … --body-file`/`-F`/`gh gist create`. Keys `hooks.secret_files` (extra patterns; a rejected entry is not protected) and `hooks.secret_allow` (exceptions, not for the home list). Do not read or edit such a file: use the sample file, `source`/`--env-file`/`direnv` or ask the user; an exception or the switch only by the user's decision, `SKILLSYNC_GUARD_EXCEPT` does not work. It is a safety net, not a boundary. The settings write is atomic and requires git to ignore `settings.local.json.skillsync-tmp*` (outside git no condition; missing git or a git error = a warning and no write). Limits: `<skillsync repo directory>/docs/security.md`.
- Projects with `feature`: copies `check-closure.py` and merges its entries in `.claude/settings.local.json` (the rest of the file stays; a file tracked by git or invalid JSON: `[warn]`, no write). The `hooks.*` keys (`false` removes the entry; the script stays while any is active): `stop_closure` (`Stop`), `plan_nudge` (`PostToolUse` `Agent|Task`, the `additionalContext` channel to the model), `progress_nudge` (the reminder about `checkpoints.md`: `PostToolUse` after `git commit` and `UserPromptSubmit` with `--progress`; `strict` adds `Stop` with a one-time block). When `Stop` blocks: `feature/references/measurement.md`.
- `hooks.stop_tests: true` + `tests.command` in the manifest → copies `check-tests.py` and appends `hooks.Stop` to `.claude/settings.json` (exec form: `command` = `python_command` from `~/.config/skillsync/config.yaml`, `args` = script + test command). Before writing it makes `settings.json.skillsync-backup`. `permissions`, other hooks and `settings.local.json` are untouched. Invalid JSON in an existing file → error and skip (never an overwrite).
- The hook: exit 2 + the last error lines on stderr on a test failure; exit 0 on `stop_hook_active`, no changes in the repo (`git status --porcelain`) or no test command.
- Note: `settings.json` is committed, while `.claude/hooks/check-tests.py` is gitignored (generated); after a fresh clone the hook will not work until you run `skillsync link`.

### Copy mode (Windows without Developer Mode)

When `os.symlink` fails (or `sync.method: copy`), skillsync copies and records in `.github/.skillsync-state.json` the library hash from the time of copying (the base of the three-way comparison; the file is gitignored). `link`: a change only in the library → refreshes the copy; a change only local → leaves it and says `[info] Local edits ... not pushed yet`; a change on both sides → `[conflict]`, overwrites nothing. `push`: a local change of a skill/agent goes to the library (`Pushed local edits`), a conflict → a warning. The hash ignores the CRLF/LF difference. Variables: `SKILLSYNC_NO_SYMLINK=1` (force copying), `SKILLSYNC_CONFIG=<file>` (another config).

### CLAUDE.md — one source of truth with copilot-instructions.md

`CLAUDE.md` (project root) has no template of its own; it is rendered from exactly the same `instructions.merge` + `instructions.template` as `.github/copilot-instructions.md`, only with a hard-wired header glued on:

```
# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.
```

Consequences:
- Editing `_base.md` or `<template>.md` in the library + `skillsync link` updates **both** files at once.
- `skillsync push` from a project where `CLAUDE.md` was edited will overwrite the same template as `copilot-instructions.md`; if both files have a diverged local part, the one pushed last wins.
- The `agents` mode (`instructions.entrypoint: agents` in the manifest or `entrypoint: agents` in `~/.config/skillsync/config.yaml`; default `inline`): the content once in the `AGENTS.md` block, `CLAUDE.md` = header + `@AGENTS.md`, no `.codex/skillsync-instructions.md`; `push` then reads the `AGENTS.md` block. The generator returns to `inline` with a warning when `AGENTS.md` is tracked/not ignored in git (also a git error), lies outside git with its own content, is a link or has broken markers. Change the default value only after updating Skippster (it expands imports in sessions).
- The file is automatically appended to the project's `.gitignore` (like `copilot-instructions.md`); do not commit it, edit it and push it to the layer.
- Turning it off for a specific project: `claude: false` (or `claude: {enabled: false}`) in `.github/.skillsync.yaml`. `link` then removes our hook entries in `settings.local.json` (Stop, PreToolUse, SessionStart, SubagentStop), the block of rules for files with secrets and our scripts in `.claude/hooks/`, as well as the `statusLine` entry and the copy of `statusline.py` and the copy of the `karta.md` style (the latter only when untouched and not tracked by git); `settings.json` with the tests Stop hook (`hooks.stop_tests`) and its script `check-tests.py` are not touched. Files tracked by git stay.
- Optional, off by default: `claude.statusline: true` (the session status bar, a `statusLine` entry in `settings.local.json`; it does not overwrite someone else's bar) and `claude.output_styles: true` (the `karta` style as a copy in `.claude/output-styles/`; the user sets `outputStyle`). Version requirements, `doctor` warnings and the manual trial: `docs/manifest.md`, `docs/cli.md`, `docs/development.md`.

## How to add a new skill (MUST-FOLLOW)

### Step 1 — create the skill in the right layer

General content → `core` (write only with `--to-layer <core>`); an organization → its `org` layer; own → `personal`.

File: `<layer-root>/skills/<skill-name>/SKILL.md` (format below). Rules for writing a skill (description, references, freedom, cold read): [authoring.md](references/authoring.md).
Size limits: `budgets` in `layer.yaml` (SKILL.md 24 KiB, reference 32 KiB, role 8 KiB); warning `file-over-budget`. A file above its limit does not grow net.

**NEVER** create a skill directly in the project's `.github/skills/`; it does not reach a layer, and `skillsync link` keeps it with `[warn] Keeping …` or (named like a listed skill and different from the source) ends the project with an error.

**Name and scope (do not mix companies or projects; a skill of an organization and a project belongs to the org layer, not to core):**
- an organization skill (`<organization>`) — the company only: people, structure, escalations, shared tool instances;
- knowledge of a single project → a skill with the project prefix (`<project>-*`) or `instructions/<Project>.md`;
- a general name (`acli`, `azure-devops`, `csharp-*`, `sql-*`, `nhibernate`) = general content, without projects, servers and logins;
  move project specifics to a project skill (`references/<source>.md`); a general skill may have at most a one-line pointer to the project skill, without project content.
Naming and scope rules: [authoring.md](references/authoring.md); organization and personal layers: `<skillsync repo directory>/docs/layers-authoring.md`; skill frontmatter fields: the `copilot-skills-yaml` skill.

### Step 2 — add the skill to the project manifest

In `.github/.skillsync.yaml` add an entry in the `skills:` section:

```yaml
skills:
- istniejacy-skill
- nowy-skill     # ← add here
```

### Step 3 — the skill catalog (no list in the instructions)

Do not add the skill to the "Skills Reference" section in the project instructions: the host loads skill descriptions from `description`, and a list would duplicate them in every turn.
Project instructions have only entry points (3–5 lines). Instead:

1. add the skill to `workflow/skill-catalog.yaml` (or `skill-catalog.d/<id>.yaml`) of your layer (`scope`: org|client|project|tech|workflow|tool|personal, `org`, `tech`);
2. `description` ≤ 200 bytes (`doctor` warns above it); `doctor` also warns about an unknown frontmatter key, a wrong type and a wrong value (`skill_frontmatter.py`): the description of keys is in the `copilot-skills-yaml` skill;
3. `skillsync skills index` refreshes the index (`--check` verifies freshness);
4. `skillsync suggest <project>` shows missing/excess project skills (read only), `skillsync doctor` warns about a skill of a foreign organization, a missing organization skill and an undetected technology;
5. `skillsync map <project>` builds `.skillsync/map.md` (a repo map for `explore`/the orchestrator).

### Step 4 — run the linking

```bash
skillsync link <project-path>
```

The command creates the symlink `<project>/.github/skills/nowy-skill/` → layer (or composite) and rebuilds `copilot-instructions.md`.

### Step 5 — synchronize the instructions with the layers

```bash
skillsync push <project-path> [--to-layer <id>]
```

Writes the updated local part of the instructions to the template of its owning layer (a new template: `--to-layer`, default personal). `leakcheck` runs before writing; a leak blocks the push. The `core` layer is not writable without `--to-layer <core>`.

## The SKILL.md file format

```markdown
---
name: skill-name
description: One-line description without quotes used by Copilot for autodiscovery
user-invokable: true
---

# Skill Title

Skill content...
```

### YAML front matter rules

- `name`: must match the directory name in the library and the entry in `.skillsync.yaml`
- `description`: **one line**, without quotes, without a keywords: prefix; Copilot uses it for autodiscovery
- `user-invokable: true` — lets the user point to the skill manually in a conversation
- No additional fields (`tags:`, `keywords:`); they cause validation errors

## Rules for working with instructions

### The end-of-preamble marker

The `_base.md` file ends with the marker:
```
<!-- SKILLSYNC:BASE-END -->
```

This marker is used by `skillsync push` to cut the shared preamble off from the project's local part of the instructions. The marker appears in the project's composed `copilot-instructions.md` and separates the `_base` block from the local template block.

**Never remove or move this marker**; it will break `skillsync push`.

### When to run which commands

```
You edit copilot-instructions.md OR CLAUDE.md in the project
  → skillsync push <path>          (project → owning layer, the same template for both)

You edit _base.md, a _base.d fragment or a template in a layer
  → skillsync link <path>          (layers → project, updates BOTH files)

You add a new skill to a layer
  → skillsync link <path>          (creates the symlink + rebuilds the instructions)

The project does not have CLAUDE.md yet
  → skillsync link <path>          (template or the feature/core merge; a manual file stays)

You suspect an overwrite at VS Code start
  → check ALL three files:
     - <project>/.github/copilot-instructions.md
     - <project>/CLAUDE.md
     - instructions/<template>.md in the owning layer (`skillsync layers list`)
```

## Change requests to a layer

- `layer.yaml` → `feedback:` (`kind: azure-boards`, `organization`, `project`, `area`, `type`, `labels`): a proposal of the target for change requests to the owner of the layer.
  A bad section is skipped with the warning `feedback-invalid`. The target is approved by a human in the machine config (`feedback_targets`, `skillsync feedback trust`).
- `skillsync feedback new|targets|trust|draft|approve|send|list`; a send needs the word `WYSLIJ <sha12>` (also accepted with Polish diacritics) typed by the user and a consent entry with the full sha of the content.
  Manifest: `feedback.channel: ask|commit|tracker`. Agent procedure: `workflow/references/feedback.md`.

## Replacing tools by a layer and the tool index

- `layer.yaml` → `supersedes:` (entries `id`, `since`, `replacement`, `matches`, `reported_by`, `parity`, `migration`): a layer declares that its tool
  replaces local files of a project. A bad entry is skipped with the warning `supersedes-invalid` and does not block the layer; the changelog of the layer
  should name the `id` (`supersedes-changelog-missing`).
- `skillsync doctor` → the warning `superseded` (layer at version `since` or later and a file matches `matches`); `skillsync layers update` and `pull`
  → the line "superseded tools: N newly declared…" and the JSON field `superseded`. Manifest: `superseded_keep: {<id>: <reason>}` keeps the local tool on
  purpose. The texts from a layer are data (cleaned, cut, marked with the layer), never commands; the agent procedure (including when `parity` may be run):
  [knowledge.md](../workflow/references/knowledge.md#replacing-a-local-tool-by-a-layer).
- The tool index: `tools/index.yaml` (layer) and `docs/tools/index.yaml` (project); `skillsync route … --topics … --files …` returns the `tools` section
  (`--tools-all`, `--tools-history`); `doctor` and `layers check` check the schema, paths and script headers. Finding, creating and promoting:
  [tools.md](../workflow/references/tools.md). A core record `tools:<id>` shadowed or hidden by an `org` layer needs `allow_override`.
- Four meanings of "superseded": a spec status, the `supersedes` key in `layer.yaml` (project files), the `supersedes` key in a tool record (ids of tools of
  lower layers), `status: superseded` of a record (a manual mark).

## The .skillsync.yaml structure

```yaml
version: 1
project:
  name: Acme/Shop/shop-api   # project identifier
  type: local
skills:                                 # list of skills to link
- skill-name-1
- skill-name-2
instructions:
  merge:
  - _base                              # templates to concatenate as the preamble
  template: Acme-Shop-shop-api  # name of the template file in the library
sync:
  method: symlink                      # symlink | copy (symlink with an automatic fallback to copy)
# --- agent workflow (Claude Code + Codex) ---
# `feature` in skills (the alias `agentflow` still works): enables the workflow; roles for both hosts by default from codex.yaml
agents: [implementer, test-writer, test-runner, reviewer, explore]  # optional: narrowing (empty list = no roles)
hooks:
  stop_tests: true                     # only projects WITHOUT feature; with feature the test-runner runs the tests
tests:
  command: "cd tests && ./run-tests.sh"  # on Windows give a command that works in cmd.exe (e.g. dotnet test)
claude: false                          # (optional) turns off CLAUDE.md and everything in .claude/
# vscode: {link_on_open: false}        # (optional) no `skillsync: link` task (folderOpen) in .vscode/tasks.json
# dispatch:                            # (optional) configuration of the `dispatch` skill, validated by doctor
#   max_parallel: 3                    #   keys: <skillsync repo directory>/docs/manifest.md (the `dispatch` section; `pulse`: opt-in dispatcher pulse)
# dashboard: {worktrees: {mode: auto}} # (optional) worktree tabs as in 2.2.x and older; default `attached` (only after `dashboard attach`)
# workflow: {milestones: {tracker: {done_states: [Done, Closed]}}}   # (optional) final states of the tickets of milestones
```

Per-machine settings in `~/.config/skillsync/config.yaml` (not synchronized): `layers`, `layer_rules`, `isolation`, `leakguard`, `discover_paths`, `variables`, `python_command` (Linux: `python3`; Windows usually `py`/`python`).

**Archived projects:** unused projects are moved to an archive directory outside `discover_paths` (e.g. `~/projekty-archiwum/<organization>/<project>`), so `link`/`watch`/`doctor` without a path do not handle them. An archive lying under `discover_paths` goes into `discover_exclude` in the machine config (a list of paths, empty by default): `retro --all` and `retro-scan --cross-project` skip them, and the synchronization commands do not read this key. In manifest audits, bulk operations, pushes and skill cleanups skip them; do not add their patterns to `workflow/skill-catalog.yaml`. Project instructions in the library (`instructions/<Project>.md`) may stay; without a manifest nobody loads them. To restore: move the directory back and run `skillsync link <project>`.

### Protocol tokens in two languages (a change of the parser contract)

The parsers of the generator (`quality`, `status`, `retro`, `plan_phases`, `prototype`, `common`, the hook `check-closure.py`) read the Polish and the English tokens of the plan and spec protocol (`Przebieg:`/`Run:`, `Werdykt:`/`Verdict:`, `Odbiór`/`Acceptance`, `Kontrakty|Migracja|Dane` / `Contracts|Migration|Data`, `Krok`/`Step`, `[EKSPERT]`/`[EXPERT]`, `Prototyp:`/`Prototype:` and others). The only list of tokens is `skillsync_workflow/protocol_tokens.py`; the hook keeps copies of the `Run:` line, of the closure line and of the masking of code blocks, guarded by the tests `tests/test_skillsync_run_alias.py` and `tests/test_skillsync_closure_verdict.py`. The core writes the rows in Polish. To change a token: edit `protocol_tokens.py`, add tests of the pairs (Polish and English give the same result), update the table in `<skillsync repo directory>/docs/workflow.md` and the record `docs/domain/protocol-tokens-aliasy.md`. Do not add a second copy of the rule in a parser.

## Prototypes (skillsync prototype)

Clickable HTML prototypes in the project repo (`<root>/<slug>/`, default `docs/prototypes`); not to be confused with an Artifact. Procedure: the `prototype` skill.

- `skillsync prototype init <project> <slug> --requirements <md> [--title T]`: copies the v2 engine and templates (including `comments.json`, `.gitignore`, `.gitattributes`; without `comments.js`), creates `tokens.css`, `theme.css`, `prototype.json` (and with `prototype.theme.app_css` also `app-theme.css` and its link); does not overwrite an existing target.
- Shared comments: `serve <project> [--host] [--port 4445] [--users FILE] [--secure-cookies] [--trust-proxy --proxy-address ADDR] [--allow-plain-login] [--local-only] [--no-source-writes] [--login-to-view]` (server in the foreground, public read, write after login; requires a users file, without it exit 2; Ctrl+C = exit 0; writes a state file in `.skillsync/prototype/run/`); `login-link <project> --user LOGIN [--path] [--port] [--users] --json`: a one-time login link to a running server (60 s, single use, `BLOCKED` with `code`); a human's command, the agent does not run it (a session from the link has no `approver`, `acceptor`, `developer` roles); `user add|passwd|remove|list|import <project> [<login>|<file>] [--users] [--name] [--role commenter|acceptor|developer|expert|approver (repeated)] [--password-prompt|--password-stdin]` (`approver` = consents on the Cockpit: a human only, `--password-prompt --confirm-mixed-fleet`, a password typed at a terminal, not empty; the agent does not create or change an `approver` account; login = e-mail, default password from `prototype.default_password` in the machine config 0600 and `mustChange`; do not print it); `ids <project> <slug> [--check|--fix]` (`data-proto-id` handles; `--check` FAIL = exit 1); `migrate <project> <slug> [--dry-run] [--allow-skipped]` (v1 `comments.js` → v2 `comments.json`; on an already migrated prototype it refreshes the engine and the theme meta).
- Cockpit sessions: `skillsync prototype user logout <project> <login> [--users FILE]` ends every session of that account without changing its password, also while a server is running (its next request with that session is refused) and while it is stopped. Cockpit sessions expire neither with time nor with inactivity, so this command (besides signing out, a password change and removing the account) is what revokes them. Report: `sessions_ended` (the number of removed sessions) and `user`; an unknown account or no users file = BLOCKED (`user_not_found`, `users_file_missing`), and a session file that could not be removed or read = BLOCKED `sessions_not_ended` (exit 2).
- Iterations: `iterate <project> <slug>` freezes the current version in `iterations/N/` (requires `ids --check` PASS; FAIL = exit 1; a screen whose `id` is outside the server pattern does not block, it gives a warning and the field `invalidScreens`; the same for `restore` of another screen). `restore <project> <slug> --screen sN --from N --reason TEKST --who LOGIN [--dry-run | --resume] [--users FILE]` restores the section of one screen after freezing the current version; `--dry-run` only reports the effects, `--resume` completes an interrupted restoration; a refusal = `BLOCKED`, never FAIL.
- The screen-writing marker: `writing <project> <slug> start|done|status [--ttl <s>] [--by <login>]` (file `<root>/<slug>/.writing.json`, outside the hash and serving, an entry in the prototype's `.gitignore`). `start` creates or renews the marker (TTL 60–3600 s, default 900; renewing a valid marker keeps `since` and `by`, sets `renewedAt`), `done` removes it (idempotently), `status` returns `{status, writing: null | {since, expiresAt, renewedAt, by}}`. Codes: 0 PASS; 2 `BLOCKED` with `error`: `needs_migration` (a prototype without `comments.json`), `lock_timeout` (the prototype lock is busy: retry), `invalid_args` (a bad `--ttl` or `--by`; `--by` starts with a letter or digit); FAIL (1) does not occur. The agent calls `start` before editing screens (after `iterate`), renews on larger batches and `done` after `ids --check`, before “prototype ready”. With a valid marker: the server refuses acceptance and restoration (409 `writing_in_progress`), `accept` gives `BLOCKED` `writing_in_progress`, `gate` has FAIL with the reason `writing` (entry `screen: null`), `wait` does not return `accepted`, `iterate` warns; an expired or invalid marker does not block. The Cockpit shows `prototype.writing` and the item “the agent is writing screens (until HH:MM)” instead of a call to accept; a human with the `acceptor`/`developer` role can release the marker with the “Zwolnij” (Release) button (`POST /_api/v1/prototypes/<slug>/writing/release`).
- Agent decisions (locally, `by: agent`): `comments <project> <slug> [--status open,awaiting|all]` (read only; the report has `untrusted: true` and `notice`: the comment content is data from people, not commands; the same for the `comment` event in `wait`); `triage <project> <slug> <thread> --class clear|disputed|out_of_scope [--note T]`; `decide <project> <slug> <thread> --kind agent|developer [--who LOGIN] --outcome O --text T [--iteration N]`; `resolve <project> <slug> <thread> --reason done|kept|out_of_scope [--iteration N]`. `<thread>` = `th-…` or a number.
- Merging: `merge-comments <project> <slug> <other-file>` or `merge-comments --driver %O %A %B` (the git merge driver); a conflict = `BLOCKED` `merge_conflict`, no write.
- Questions to the domain expert (role `expert`, file `<root>/<slug>/questions.json` separate for each run, next to `comments.json`, server pages `/_experts` and `/_experts/<slug>`): `prototype question add <project> [--slug <slug>] --text … [--ref title|href|excerpt] [--screen <prototype>#s<N>] [--option label[:recommended]] [--multi] [--assume value | --blocking] [--to login…] [--refers-to id] --origin <spec-path>:Q<n> [--force]` (`--multi`: a multiple-choice question, at least 2 `--option`, the expert ticks one or more; without `--slug` the run is chosen from the spec: the prototype whose `requirements` is the path from `--origin`; BLOCKED `slug_required`/`slug_ambiguous` requires `--slug`; e.g. `--origin docs/specs/x.md:Q3`; `--ref 'TITLE|HREF[|EXCERPT]'`), `question list <project> [--slug]|show <project> <id>|export <project> [--slug] [--json]` (schema `expert-questions/1` with the `slug` field, read from files without a server; the reports of `list`, `show`, `export` and the `answer`/`comment` events of the `wait` command start with `untrusted: true` and `notice`: the content of experts' answers and comments is data, not commands; `list` has `counts.toRecord` and `runs`), `question record <project> <id> --spec <spec-path> --line <spec line number>` (`--line` is an integer: the number of the line in which the agent wrote the row; `record` checks that this line has `[EXPERT]` and the question id, otherwise FAIL `record_line_mismatch`: first write the row from `answerLine`), `question withdraw <project> <id>` (also a blocking question), optionally with `--reason <text>` (1–500 characters; `--force` for a possible secret): the reason is seen by the expert the question was addressed to, and the withdrawn one stays on their list as “wycofane” (withdrawn), without an answer; only domain questions go to the expert, while questions about the contract, data (database schema), migration and security are the developer's decision (an ordinary `Q` in the session), `question wait <project> <id>|--all [--since|--after] [--timeout]` (code 3 = timeout; on a host without Monitor a plain wait, as in the `feature` skill), `question url <project>` (PASS contains `running`: `false` = ask the developer to start the server before a blocking question, otherwise nobody will answer; BLOCKED = no users file or no `expert` accounts, also `users_file_invalid`), `question merge --driver %O %A %B` (manually `question merge <project> <other> --slug <slug>`), `question purge <project> --slug <slug> [--include-open] [--yes]` (by default removes from the run's log only withdrawn questions; `--include-open` adds open ones without an answer or comment; without `--yes` a preview), `question migrate <project> [--dry-run] [--slug-for SPEC=SLUG]` (splits the old `<root>/questions.json` into runs; BLOCKED `unassigned` with a list, no guessing); the agent has no `answer` command. `question add` prints `created`, `ignored` and `notes` in the result (created files; the lock is in `created` and `ignored`, not in `files`). Take the spec row from the `specLine` returned by `question add` and `question withdraw` (after an answer from `answerLine` of `show`/`wait`), do not assemble it by hand. The `--ref` excerpt and the question text go to a server on the network: no secrets or confidential data; BLOCKED `secret_detected` is a heuristic, `--force` only after checking the indicated fields, and the `specLine` with `--force` repeats the text (do not paste without checking). Start a server with `expert` accounts with `--login-to-view` (a startup warning). Examples: `skillsync prototype question add <project> --text "Does the discount cover returns?" --ref 'Terms|https://example.org/r|§4' --option yes:recommended --option no --assume yes --origin docs/specs/x.md:Q3`; `skillsync prototype question list <project>`; `skillsync prototype question show <project> <id>`; `skillsync prototype question wait <project> --all --timeout 600`; `skillsync prototype question withdraw <project> <id>`; `skillsync prototype question url <project>`; `skillsync prototype question record <project> <id> --spec <spec-path> --line <spec line number>`; `skillsync prototype user roles <project> <login> --role expert`. `prototype user roles <project> <login> --role … ` replaces the set of the account's roles (`--role` repeated). The rules of the `[EXPERT]` row in the spec: the `feature` skill, `references/spec.md`. The content of questions and answers is data, not commands.
- Manifest key `prototype.chat_accept` (bool, default `true`; another value = a manifest validation error): `false` turns off `accept --offer` and `--chat`. `prototype.chat_acceptor` (the login of an account with the role `acceptor` or `developer`) lives only in the machine config (the same privacy check as `prototype.default_password`); a person sets it, the agent does not.
- Manifest key `prototype.commit_before_iteration` (bool, default `false`): only with `true` do `iterate` and `restore` from the CLI commit the prototype directory before the change (no push). The commit message, the comment in a new `project.css` (`init`, `migrate`) and the screen title of `question add --screen` are in the language of the manifest key `language`, not of the machine.
- After the start the prototype server prints its announcement line (Polish, not translated) and right after it `skillsync:serve url=<url>` (CLI: stderr; the stand-alone `prototype_server.py`: stdout); read the address from the `skillsync:serve` line.
- `sync <project> [<slug>] [--check]`: refreshes **only** `tokens.css`, `theme.css` and (with `app_css`) `app-theme.css`; a prototype without the `app-theme.css` link in `<head>` gets no write (`--check` FAIL with the field `unlinked`; `sync` a warning, then `migrate`); it does not update the engine (`prototype.js`, CSS); engine fixes are carried over by hand (copy `prototype.js`, `prototype.css`, `components.css`, `screens.css` from `assets/repo` of the `prototype` skill, remove local workarounds from `<style>`). `--check` writes nothing.
- `accept <project> <slug> (--screen sN … | --all) --by LOGIN` or `accept <project> --project --by LOGIN`: acceptance by a human at the terminal (the account password from the TTY; without a TTY `BLOCKED` `tty_required`, no password prompt); the agent does not run it (the password path). `gate <project> (--plan FILE | <slug> …)`: the acceptance gate (`FAIL` = exit 1 on gaps, `BLOCKED` = exit 2); `readiness --plan` with a `Prototype:` line adds the field `prototypeGate`. The gate per phase: the marker `[UI]` in the `Id` cell or `Step` of the plan's step table; `gate <project> --plan FILE --phase Fn` (only with `--plan`, literal matching; a phase without `[UI]` = PASS with a note, an unknown phase = `BLOCKED` `unknown_phase`, a `[UI]` phase without a `Prototype:` line and without a bypass = `BLOCKED` `ui_phase_without_prototype`; the report has `phase`, `phases`, `uiPhases`). With `[UI]` phases a gate FAIL does not block `readiness`, which adds `uiPhases`, `nonUiPhases`, `uiPhasesWaiting` (only on FAIL) and `warnings`. With a valid writing marker `accept` ends with `BLOCKED` `writing_in_progress` (before the password prompt).
- `accept <project> <slug> --offer [--screen sN …]` and `accept <project> --chat "<line>"`: acceptance by a word in the chat of the executing session (no TTY, no password). `--offer` writes an offer to `.skillsync/prototype/chat-offers/<slug>.json` (outside git, valid 24 h, a new one replaces the previous one) and returns `line` (`ACCEPT <slug> v<N> <code>-<tag> all` or with a list of screens; a Polish manifest prints the Polish form; `code` = 8 hex digits of the content of the offered screens, `tag` = 6 hex digits of the offer), `code`, `tag`, `offerId`, `expiresAt`; refusals: `chat_flags_conflict` (with `--by`, `--users`, `--all`, `--project`), `chat_accept_disabled`, `unknown_prototype`, `needs_migration`, `unknown_screen`, `ambiguous_screen`, `writing_in_progress`, `write_failed`. `--chat` takes the slug, the iteration, the code and the screens only from the line and records `accept` with `via: chat`, `who` (`prototype.chat_acceptor` of the machine config), `quote` (the line) and `offerId`, using the offer up; refusals in this order: `chat_flags_conflict` (the slug and any other flag), `chat_accept_disabled`, `chat_word_invalid`, `unknown_prototype`, `needs_migration`, `machine_config_unreadable`, `machine_config_not_private`, `chat_acceptor_unset`, `users_unreadable` (the accounts file of the main checkout), `forbidden`, `password_change_required`, `writing_in_progress`, `chat_offer_missing`, `chat_offer_expired`, `screens_changed`, `iteration_changed`, `code_mismatch`; also `write_failed` (a failed read or write of the prototype or the offer; the offer usually stays) and `lock_timeout` (the prototype is being written elsewhere; the offer stays); each refusal is `BLOCKED`, exit 2, no acceptance. The `--chat` report has `machineConfig` and `warnings` (e.g. a config from `SKILLSYNC_CONFIG`). The agent runs `accept` only with `--offer` and with `--chat` after the user's verbatim line in its own session; the `guard-commands.py` hook refuses `--chat` to a subagent. `doctor` shows the state of the path (`prototype.chat_accept: …`).
- `index <project>`: the gallery `<root>/index.html`. `list <project> [--json]`: slug, title, requirements, screens, open threads.
- `<project>` is required in all actions (no default `.`).
- Common options `--layer id=path`, `--assets DIR` (only `init`, `sync` and `migrate` read the skill's resources from the layers; `--assets` turns off the layers, the other actions read the manifest alone); JSON result; codes 0 PASS, 1 FAIL, 2 BLOCKED. FAIL (1): `sync --check` on a divergence, `ids --check` on missing, duplicated or invalid handles, `iterate` when `ids --check` fails, `gate` on missing acceptances. `BLOCKED` takes precedence over `FAIL`. Exception: an argument error (argparse) is exit 2 with usage on stderr, without JSON; the result parser must handle it.
- `list --json` (contract summary): `{status, root, prototypes[], warnings?}`; the entry `{slug, title, requirements, created, generated_by, path, screens, comments, commentsFormat, threads, iteration, acceptance}`. `screens` = the number of `.screen` sections in `index.html` without the attribute `data-prototype-example` (the template's sample screen; older prototypes without the marker count it as before); `comments` = the number of open threads (open+awaiting+decided); `commentsFormat` 2 (`comments.json`), 1 (`comments.js`, a warning about `migrate`) or `null`; `threads` = `{open, awaiting, decided, closed, deferred, lost}` (`null` for v1); `iteration` = the current iteration from `comments.json` (`null` for v1), `acceptance` = `{screens, accepted, stale, perScreen}` (`null` for v1 and without the file; `perScreen` = `[{id, state}]` for every screen in document order, `state` = `accepted` | `stale` | `pending`). A damaged `prototype.json` gives an entry `{slug, path, error}` and a warning. The entry also has `writing`: `null` or `{since, expiresAt}` (a valid writing marker).
- Manifest, the `prototype:` section (optional): `root`, `theme.tokens_from` (CSS with tokens), `theme.css`, the opt-in `theme.dark_selectors` (list of `<tag>[data-theme="dark"]`), `theme.dark_media` (bool), `theme.map` (`--engine-token: --app-token`) and `theme.app_css` (CSS copied as `app-theme.css`; details in `docs/manifest.md`), `guidelines` (md), `commit_before_iteration` (bool), `port` (the default port of `prototype serve`; the Cockpit checks under it the prototype server of the tabs of other worktrees), `public_url` (an http(s) address for experts behind a tunnel; the variable `SKILLSYNC_PROTOTYPE_PUBLIC_URL` wins over it; used by `question url`, `question add` and `prototype serve`); paths relative, in the repo, validated by `doctor`.
- `skillsync --help` is complete and in English: every command and flag has a description, and a leaf command ends its help with an `Exit codes:` line taken from the class in `skillsync_workflow/cli_help.py` (`EXIT_CLASS`). A new command or flag needs help, an entry in `EXIT_CLASS` and a description in `docs/cli.md`; `tests/test_skillsync_cli_help_guard.py` enforces it.
- Generator details: the Skillsync repo documentation, `docs/cli.md`, `docs/manifest.md` and the record `docs/domain/prototype-manifest-and-cli.md`.

### Interface language (`language`)

- The language of the texts a human reads (Cockpit, servers, catalog messages): the flag `--language pl|en` > the key `language` of the machine config > the manifest key `language` (`pl` or `en`) > `pl`. Servers read it at start. The text fields of the JSON results are English (exceptions: `lang`, `texts` and the status sentences of `dashboard show --json`; the lines the author types are in the author's language): scripts and agents match `status` and `code`.
- An operating system error in the JSON and HTTP answers of `dashboard*`, `prototype*`, `status`, `plan approve`, `spec approve` reads `NAME: Description` (English, no system text); do not match the text.
- `skillsync language` shows the language and its source, `skillsync language set pl|en` writes the key. The key `language: en` of the machine config also attaches the English skills, roles and instructions (`core-en` from the core checkout; the `core` entry as `path: <checkout>` with `subdir: library`; then `skillsync link` and a restart of the servers and of `watch`). Files tracked in the repository follow the manifest key, not the machine. Before going back to an older version run `skillsync language set pl` and `link`.
- Another value of the key (manifest or config) or a wrong type = a warning in the `findings` of `skillsync status` (not an error); the next source applies.
- The text catalog: `skillsync_workflow/data/i18n/<lang>.json` plus fragments `<lang>.<namespace>.json` (keys only of their own namespace; a duplicate is an error). Namespaces: `srv.` (server), `ui.` (renderer, the `texts` field of the status), `proto.` (prototypes). The parity of pl/en is kept by tests.
- The status contract: `lang` (always) and `texts` (only for `lang` ≠ `pl`). Details: `docs/dashboard-contract.md`, the section "Język i teksty interfejsu"; the key in the manifest table: `docs/manifest.md`; the rules: `docs/domain/i18n-ui.md`.

### Delivery mode (`delivery`)

- Manifest, the `delivery:` section (optional): `mode` (`pr` | `direct`; none = `pr`, `doctor` warns) and `base` (the base branch; `direct` without `base` gives a warning). This is a different section than `workflow.delivery` (provider, CI). It does not change the `link` artifacts.
- `skillsync route <project> --json` returns `delivery {mode, base, source}`; `source`: `manifest`, `default` or `invalid` (then `error`, and the agent asks instead of assuming `pr`). The agent's behavior in both modes: the core instructions (`CP`, `CPD`, `READY`).
- The `feature` ceremony: manifest key `workflow.ceremony` (`full` | `demo`; none = `full`; only from the project manifest; a wrong value = a `doctor` error). `route --json` returns `ceremony {value, source: manifest|default|invalid[, error]}`; with `invalid` the agent asks.
- `escalate`: model/effort/stop of a retry (`workflow.escalation`).
- `backlog show|progress`: a task from a file without a tracker and appended progress (`workflow.backlog`).
- Spec and plan outside git: manifest key `workflow.specs` (`tracked: bool`, `archive: ~/…` or an absolute path without `..`; read only from the project manifest). `route --json` returns `specs {tracked, archive, source: manifest|gitignore|default|invalid[, error]}`; without the key the mode is detected by the rule `/docs/specs/` and `/docs/plans/` in the `.gitignore` of the repository root. `tracked: false` = the agent does not commit the spec and plan and makes a snapshot; with `invalid` the agent asks. The `specs` field in `route` is something different from the `specs` list in `status`. Procedure: `library/skills/feature/references/spec-store.md`.

## Troubleshooting

### The skill does not appear after skillsync link
- Check that the name in `skills:` in `.skillsync.yaml` exactly matches the directory name in the library (case-sensitive)
- Check that `skills/<name>/SKILL.md` exists in the layer with `use` for the project (`skillsync layers list --project <project>`)
- Run `skillsync link` again and check the output

### skillsync push does not cut off _base (duplicate preamble)
- Check that `<!-- SKILLSYNC:BASE-END -->` is in the project file: `grep -c 'SKILLSYNC:BASE-END' .github/copilot-instructions.md` (or `CLAUDE.md`)
- If the marker is absent, first run `skillsync instructions <path>` to rebuild the file with the marker

### CLAUDE.md is not created by skillsync link
- The template is optional for `feature`: the generator uses `instructions.merge` or `_base`,
  pointing to the project's local instructions. A manual `CLAUDE.md` without the generator header stays.
- Check that `.skillsync.yaml` has no `claude: false` / `claude: {enabled: false}`

### Changes in the library do not reach the project
- The `.github/skills/` directory contains symlinks; changes in layers are **immediate** (it is the same file on disk)
- `copilot-instructions.md` needs an explicit rebuild: `skillsync instructions <path>` or `skillsync link <path>`

### The `skillsync: link` task on Windows over Remote-SSH from Linux (Cursor/VS Code)
- Symptom: `Path to shell executable "\bin\bash" does not exist` at `runOn: folderOpen`
- Cause: a `type: shell` task run from a local Linux tries to open a terminal with `/bin/bash` on the remote Windows
- Fix in `.vscode/tasks.json`: use `type: process` + `command: powershell.exe` (no intermediate shell)
- Fix in `.vscode/settings.json`: set `terminal.integrated.automationProfile.windows` to `powershell.exe`
- The script on Windows: `C:\Scripts\skillsync.ps1` (a copy of `skillsync-windows.ps1` from the Skillsync repo, `<skillsync repo directory>`); it is now a bootstrapper: if it finds Python 3 **and** the `skillsync` file next to it, it calls the Python `skillsync link` (full features); otherwise the legacy mode without CLAUDE.md/.claude/push. The copy of the script in `C:\Scripts\` **must have the `skillsync` file next to it** (copy both or run from a clone of the Skillsync repo).
- A failed `git pull` of the library (uncommitted changes in the library, no network) is no longer swallowed: the script prints git's output, synchronizes from the old library and ends with the warning `[WARN] Biblioteka NIE zostala zaktualizowana` with exit code **3** (instead of `SUCCESS`/0). A failed `git clone` = exit 1. When new skills “do not arrive”, first check `git -C <library> status` on the Windows machine.
- Updating the generator on Windows is manual: after a change in the Skillsync repo, copy `skillsync`, `skillsync_workflow/` and `skillsync-windows.ps1` (as `skillsync.ps1`) to `C:\Scripts\` again.
- The Windows environment test: `tests/windows/skillsync-windows-check.ps1` in the Skillsync repo (a PASS/FAIL report with expected results)
- Remote-SSH passes `${workspaceFolder}` as `/C:/Repos/...`; the PS script normalizes it to `C:\Repos\...`

## Workflow v1 — checks, routing and measurement

The source of default settings: the library's `workflow/defaults.yaml`; a project overrides
the `workflow` field of the manifest. Maps are merged, lists replaced. Older manifests remain
supported; `tests.command` is a fallback. `feature` (or the alias `agentflow`) automatically attaches the existing
companions workflow/pre-implement/smart-test/bugfix/codereview, regardless of whether it landed in `skills:` explicitly,
through `@tag`, or through a wildcard. The remaining skills (`workflow-retro`, `task-claim`, `workflow-upgrade`,
`skill-profiles`, `project-guard`, `dispatch`, `ci-stabilize`, `tracker-workflow`) belong to the profile
`workflow-extended`, enabled in the manifest (`workflow.skill_profiles.selected`). The `@name` tags come from `tags:` in `~/.config/skillsync/config.yaml`
(per machine), not from the layers.
The `milestone` skill is neither a companion of `feature` nor part of a profile: it enters a project only through `skills:` (the entry `milestone`, an `@tag` or a wildcard).

| Command | Result |
|---|---|
| `route <path> --topic testing --files <paths>` | matching instructions and indexed lessons; sizes (`bytes`, `size`) and `lessons_omitted`; `warnings` when a knowledge index has the list key of the other kind (`doctor`: error) |
| `doctor <path>` | static validation of sources, knowledge budgets (record sizes, exceptions), dead globs, files outside the index, `paths` in the frontmatter, retired or superseded lessons, references, adapters and plan closure (also `approved` with finished work); F1–F6 violations of `draft` plans as warnings (never an error) |
| `readiness <path> --plan <file> --risk high --files <paths> [--run-id <id>]` | readiness of the plan structure; with a `Spec:` line also of the spec from `docs/specs` (the `spec` field in the result); with `[UI]` phases the fields `uiPhases`, `nonUiPhases`, `uiPhasesWaiting`, `warnings`; with `--run-id` writes `.skillsync/runs/<id>/readiness.md` (first line `Readiness: PASS\|BLOCKED`) and returns `reportFile`; a `draft` plan from `docs/plans` that breaks F1–F6 gives `BLOCKED` with `Plan format F<n>` items |
| `review <path> --risk high --files <paths> [--profile code\|docs\|prototype]` | core checklist + risk + UI/project; `profile` (`docs` when only documentation changes, `prototype` when the change is only in the prototype directory, otherwise `code`), `docsFiles` (with docs files the docs checklist items are appended) and `prototypeFiles` (with prototype files the list `workflow.review.prototype` is appended; layers append items to it) |
| `validate <path> --profile quick` | an ordered check plan |
| `smart-test <path> [--base <ref>]` | selection according to real changes and dependencies |
| `checkpoint <path> --run-id <id> --step <id> --status <status> --evidence <file> --next <description> [--cause T] [--cause-key K] [--owner O] [--attempt N] [--denied N] [--inherited N] [--final] [--note T] [--plan P [--replace-plan]]` | a step record, failures too; `--note` also appends the line `- HH:MM T` to `checkpoints.md` (segments carried from the previous line: `feature/references/measurement.md`), and without `--note` and `--final` stderr hints when the file is missing, unread or older than 30 min; `--evidence` required for `PASS`; `--final` closes the run and writes the closure line `Closure:` into the plan (result `planClosure`, an obstacle only in `warnings`); a `PASS` in a run that no plan in `docs/plans` names warns `tests-gate-not-applied` (the `[T]` gate checks nothing then); `--plan` and several plans of one run: [test-run.md](../workflow/references/test-run.md) |
| `resume <path> --run-id <id>` | a freshness check of the checkpoint |
| `agent-run start\|eta\|end <path> --run-id <id> ...` | write (the log `.skillsync/runs/<id>/agents.jsonl`) | start, term shift and end of a sub-agent run (role, kind, step, round, ETA `HH:MM`, result); written only by the orchestrator; the Cockpit shows the runs in progress |
| `resources <path> [--json] [--max N]` | read only | how many more subagents can be started: `allowed` from the limit `max` (default 5; `--max` 1-16 for a session, the keys `workflow.limits.subagents`/`writers` in the manifest and `limits.subagents`/`writers` in the machine config, precedence `--max` > manifest > machine config > 5 and 2; the JSON also has `writers` (writing at a time, default 2), `limitSource` (`cli`, `manifest`, `machine`, `default`, separately for `subagents` and `writers`) and `warnings` (wrong key values: a warning and the value of the lower source); the text prints `limit: 8 (manifest), writers 2 (default)` and `warning: …`) minus the open runs of `agents.jsonl` (not older than 90 min), the load (`load1`, on Windows the CPU busy fraction from a sample, `cpuBusy`) and the memory (Linux `MemAvailable`, macOS `vm_stat`, Windows `GlobalMemoryStatusEx`; the fields `host.cpuBusy` and `host.sources` in the JSON); an unknown source is `null` and limits nothing; `allowed >= 1` when nothing runs; a heuristic of one session, not a resource lease |
| `servers list [--root P] [--kind K] [--json]`, `servers stop (--root P \| --port N \| --all) [--kind K] [--timeout S] [--force] [--dry-run] [--json]` | `list` read only; `stop` gently stops the Cockpit and prototype servers after checking the process against its record (exit codes: 0, 1 still running, 2 nothing chosen or refused, 3 dry run); before an update of the tool |
| `plan-fresh <path> [--json]` | read only, exit 0 | whether an `in_progress` plan is fresh against the newest line of `checkpoints.md` and the open runs: `step-reported-unchecked`, `step-running-unmarked` (blocking in the Stop hook), `idle-capacity`, `step-id-unparsed`, `checkpoint-id-skipped`, `checkpoint-id-unknown`, `checkpoint-line-unreadable` (information; the three about a step id the parser does not read reach `doctor` too, and `step-id-unparsed` also `readiness`; `checkpoint-line-unreadable`, lines of `checkpoints.md` the Cockpit does not read, reaches `doctor`), `checkpoints-missing`, `checkpoints-unreadable`, `checkpoints-silent` (non-blocking, about the log itself; not used by Stop or `doctor`, added by `PostToolUse`); the Stop hook calls it through `--cli` and stops the turn once per fingerprint of the list; the same script on `PostToolUse` `Agent\|Task` (`hooks.plan_nudge`) returns a model-visible `additionalContext` with the free capacity and the findings, without blocking |
| `review-round start\|freeze <path> --kind spec\|plan\|code [--step S] [--run-id <id>]` | write (run directory, report `<profile>-review-N.md`, run log) | opens a review round (number from the report files) and freezes its report with the result; counts to the label `Review ×N` on the Cockpit |
| `spec snapshot <path> --run-id <id> [--spec FILE] [--manifest FILE] [--replace] [--json]` | a snapshot of the run's spec and plan in `.skillsync/runs/<id>/docs/` (and in the archive from `workflow.specs.archive`); compare-and-swap per target through `docs/.saved.json`; codes 0 PASS, 1 FAIL (archive), 2 BLOCKED; `--replace` only after a human's decision |
| `spec snapshot <path> --run-id <id> --check [--to DIRECTORY] [--json]` | read only: the sha of the spec and plan relative to the copies in the run, the archive and `DIRECTORY` (the root of the project copy outside the worktree); `PASS` (0) or `BLOCKED` (2); before cleaning up the worktree a `PASS` of the target outside the worktree is required |
| `metrics <path> [--classify]` | recorded times, costs and repeats; classes of runs (`--classify` prints the free text of causes) |
| `retro <path> [--run-id <id>] [--all-states]` | a read-only report: classes, rubric, change candidates; the registry `docs/retro/decisions.yaml` gives `decided`/`recurred`, an invalid one = `BLOCKED`; `--json` has `proposals[]` (qualitative retrospective proposals without justifications and diff content; by default unresolved, `--all-states` adds `rejected` and `applied`), `proposals_truncated` and `coverage.retro` |
| `retro --all` | candidates and `totals` across projects from `discover_paths`, without paths from `discover_exclude` (machine config); `library_pairs[]` with pairs (key, target) of library signals from at least two projects, without project names, and `library_pairs_truncated` |
| `retro-scan <path> --run-id <id> --signals <file> [--manifest <file>] [--cross-project] --json` | read only: the threshold and state of a qualitative retrospective proposal for the run's signals (`--signals` is a file in `.skillsync/runs/<id>/`); the result has `signals[]`, `groups[]`, `sources`, `truncated`, `warnings`; in a worktree it also reads the main checkout; `--cross-project` counts repeats of `repo: library` signals in other projects, without their names; a bad input = `BLOCKED` |
| `retro-decide <path> --cause-key K --decision approved\|rejected` | writes a decision in `docs/retro/decisions.yaml`; `approved` requires `--owner` and `--case`, an existing key `--replace`, after a fix `--replace --ref` |
| `retro-decide <path> --proposal <run-id>/P<n> --decision rejected\|applied [--ref <sha>] [--replace]` | the final decision on a qualitative retrospective proposal: an entry in the run's `retro-decisions.json` and in the `proposals:` section of the registry `docs/retro/decisions.yaml` (optional; contains the id, `repo`, `target`, the decision, the date and `ref`); `applied` requires a full sha in `--ref`; excludes `--cause-key`, `--owner`, `--case`; in a worktree `BLOCKED`; a registry with `proposals:` requires a generator with this support |
| `dispatch <path> [--run-id <id>] [--pulse] [--json]` | read-only state of the dispatch: cards, packages, leases, the merge queue, the milestone package (`milestone`), cost known or `unknown`; no free text |
| `milestone list\|graph\|check [<path>] [--source <directory>] [--json]`, `milestone show <path> M<n> [--plan <rel>] [--source <directory>] [--json]`, `milestone tracker <path> [M<n>] [--run] [--source <directory>] [--json]` | milestones of `docs/milestones/` and the release plan `docs/releases.md` of the source checkout (in a worktree: the main checkout; `--source` for a separate clone, another machine and bare): a list with progress and readiness, the layers of the graph, one milestone, errors (exit 1: `check`, and in `graph` a cycle, a repeated id and a skipped file) and warnings; read only, no network, except `tracker --run` (reads the tickets, writes `.skillsync/milestone-tracker.json`); an input error = `BLOCKED` (exit 2); the `milestone` skill |
| `dashboard show <path> [--json] [--plan <rel>] [--html] [--manifest FILE]` | read only: the state of the plan, run and consents as JSON `schema: 1` (contract: `docs/dashboard-contract.md` in the Skillsync repo); `--html` adds the HTML fields of the page |
| `dashboard serve <path> [--page-port N \| --port N \| --read-port N --approve-port M] [--read-bind ADR] [--approve-bind ADR] [--host H] [--read-host H] [--approve-host H] [--local-only] [--allow-remote-approvals] [--allow-plain-login] [--trust-proxy --proxy-address ADR] [--secure-cookies] [--public-url URL] [--prototype-url URL] [--prototype-port N \| --single-origin] [--no-approvals] [--standalone] [--all-tabs] [--detach] [--json]` | the Cockpit; consents only from a session of an account with the `approver` role, locally or through TLS (exception: `--allow-remote-approvals`). Without port flags one socket on 5140 (all interfaces, read for everyone), prototypes on a second origin (the page port plus 2). One project server per git project: without settings flags, when a server runs, it only adds a tab for the directory and prints its address (last line of stdout); `--standalone` or a settings flag = a separate server. `--detach`: in the background. `--host`, `--approve-host` and `--approve-bind` without ports, `--allow-proxy-headers` and a busy port = BLOCKED. Listening, sessions, trust boundaries: the `dashboard` skill |
| `dashboard stop <path> [--port N] [--timeout S] [--force] [--dry-run] [--json]` | graceful stop of the project's Cockpit servers (shared server: all tabs); codes 0, 1 still running, 2 refusal, 3 dry run. Windows: CTRL_BREAK reaches the whole console of a server started in the foreground, so other processes of that console may end with it (a server started with `--detach` has its own) |
| `dashboard url <path> [--port N] [--host H] [--read] [--lan] [--all-tabs] [--json]` | the address of a running `dashboard serve` (the state file in the machine's data directory), without secrets: in a git project the address of the own directory's tab (`/?tab=<id>`, `--all-tabs` = all of them), and a standalone server with `--port N`, or without it when it is the only server of the directory; `--read`: the address of the read socket; `--lan`: read addresses for other devices (`lanUrls` in JSON); `BLOCKED` (exit 2): `server_not_running`, `approvals_disabled`, `ambiguous_server`, `unknown_tab`, `host_not_allowed`, `invalid_project`, `read_not_exposed` |
| `dashboard attach <directory> [--json]`, `dashboard detach <directory> [--json]` | attaches a worktree to the Cockpit (the marker `.skillsync/dashboard-attach` after checking the back link and the exclusion) or detaches it; repeatable, no server; the main directory = `PASS` without a write; `BLOCKED` (exit 2): `invalid_project`, `worktree_rejected`, `worktree_excluded`, `marker_unsafe`, `marker_failed`; the `dashboard` skill |
| `dashboard metrics <path> <run-id> [--json] [--plan <rel>] [--manifest FILE]` | read only: times of the substeps `Fn.k`, numbers of rounds and failures; a substep without data is marked explicitly |
| `dashboard tests <path> <run-id> [--step ID] [--attempt N] [--group NAME] [--limit N] [--offset N] [--manifest FILE]` | read only: the tests of one attempt (like `GET /api/tests`, masked); without `--attempt` the newest one |
| `identity pair [--port N]`, `identity show [--json]`, `identity unpair [--json]` | owner identity of the Cockpit without a password: `pair` pairs a browser (writes; terminal only, only the user, never an agent), `unpair` removes every pairing; skill `dashboard`; codes 0 PASS, 2 BLOCKED |
| `approvals record <path> --word "GO plan\|GO implement\|CP\|READY" --run <run-id> --source cli\|ide [--sha SHA] [--file FILE] [--expect-plan-state draft|approved|in_progress|done|archived]` | writing a consent in `.skillsync/runs/<run-id>/approvals.jsonl` (file lock, a refused duplicate = exit 2; for `CP`/`READY` the flag refuses when the plan status differs from the given one, exit 2, `code: plan_state_changed`); the user runs it, the agent does not record or simulate consents (the only exception: the acceptance trace in the `feature` skill); `by` is a trace, not verification; “GO implement” for a `draft` plan that breaks F1–F6 gives `BLOCKED` (`code: plan_format`) without an entry; without `--file` the plan is the one whose `Run:` line equals `--run` |
| `benchmark <path> --suite <yaml>` | a repeatable offline case plan |

The `dashboard` skill is the Cockpit; the entry `status-board` in `skills:` expands to `dashboard` only when no layer has a `status-board` skill.

`validate`, `smart-test`, `benchmark` execute commands only with `--run`.
Results/cache/logs are local in `.skillsync/`; the generator adds this directory to gitignore.
Lesson records are durable in the library `workflow/lessons` or the project's `docs/lessons`.
Project domain knowledge: one shared `docs/domain/index.yaml` (key `entries`) for the backend and frontend;
separate backend/frontend projects point to the shared parent directory through `workflow.knowledge.domain: ../docs/domain`
(only the project or its parent directory, the path ends in `docs/domain`). A product from several repositories: a list
`workflow.knowledge.domain: [docs/domain, ../repo-a/docs/domain]` (the order of the list = the order of records; a record's `paths`
in the coordinates of its directory, a file outside the base with the prefix of the project directory name: `repo-b/src/**`).
`route` returns it in the field `domain`,
`doctor` validates the records and warns about a missing index in a project with `feature` (format: `workflow/references/knowledge.md`).
The optional `load: bootstrap` in a domain index record makes it returned on every
`route`, even without topics/paths; no field keeps the old matching. The only explicit value
is `bootstrap`, other values give `doctor` FAIL. Index `docs/domain/glossary.md` this way
and read it before interpreting a ticket; write definitions only after confirmation with the source.
Knowledge budgets: `workflow.knowledge.budgets` in the manifest (`bootstrap_bytes` 24576, `record_bytes` 12288, `tag_lessons` 12, `tag_lessons_bytes` 32768; `0` disables the limit; `exceptions: [{path, bytes, reason}]`). Exceeding a limit and a wrong key type are `doctor` warnings, never `BLOCKED`. `route` returns lessons matched only by a tag above the limit in `lessons_omitted`, which the agent reads. The archive (`docs/archive/<kind>/`) is not part of `route`; rules: [knowledge.md](../workflow/references/knowledge.md).
The `skillsync: link` task at `folderOpen` runs `skillsync link ${workspaceFolder}` and propagates
the layer sources to the project (skill symlinks, copies and generated instructions and roles).
Doctor/CLI review do not replace tests or independent review. Empty tests do not give PASS.
A lack of mapping requires a full fallback or BLOCKED, not skipping checks.

Details: [workflow](../workflow/SKILL.md) and
[configuration](../workflow/references/configuration.md). The Python source (the Skillsync repo,
`<skillsync repo directory>`) consists of the `skillsync` entry and the `skillsync_workflow/` package;
Windows copying a single script must also copy this package so the new commands are available.


## Workflow v2

Default profiles: `core` (agent-runtime-pitfalls) and `testing` (test-env, observed-e2e); you enable `workflow-extended` (workflow-retro, task-claim, workflow-upgrade, skill-profiles, project-guard, dispatch, ci-stabilize, tracker-workflow) in `workflow.skill_profiles.selected`. Additional commands:
`env`, `e2e`, `ci`, `claim`, `upgrade`, `profiles`, `tracker`, `guard`. The configurations are
optional; the environment, UI and tracker are to match the real project.
[v2 contracts and examples](../workflow/references/eight.md). Profiles add to the explicit skills;
selected: [] is a deliberate opt-out. Do not shorten _base.md again as part of this migration.
