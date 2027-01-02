# Changelog

Format: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), wersje: [SemVer](https://semver.org/lang/pl/).

## [Unreleased]

### Breaking

- None.

### Changed

- Skill `prototype` (`references/screen-patterns.md`, PL and EN): before asking for acceptance, the mockup also shows the progress and result of every long operation (with the question whether it is a window over the list or a separate page), what is visible while a screen or tab loads, and values as long as in real data.
- Skill `feature` (`references/spec.md`, PL and EN): before a criterion requires a person to enter a value (or blocks an operation without it), check in real data whether the system already has it in another source; if so, `Contracts` names where it is read from and written to; contradictory sources are a `Q` question.
- Skill `feature` (`references/review-loop.md`, PL and EN): while the user keeps adding features during acceptance, each new one is reviewed by the loop of its step; the final loop starts after the user confirms that the scope is closed.
- Skill `feature` (`references/review-material.md`, PL and EN): when a change adds a check or a refusal before a write, the reviewer looks for the other ways of writing the same field (import, manual editing, a background job, a script) and checks that they apply the same rule.
- Skill `feature` (`references/plan-large.md`, PL and EN): before the questions of a large plan, search the tracker or backlog for issues about the same area (open and closed, with comments), not only the issue from the input; the rules found go into the scope, the decisions or `Q` questions with their source.
- Skill `workflow` (`references/test-run.md`, PL and EN): when the tested code lives in a repository other than the project, record the sha and `git status --porcelain` of that repository next to the run, attach it as an additional `--evidence`, and repeat the run after a change there (the tree fingerprint sees only the project).
- **Skill `dashboard` (assets of the Cockpit), for hosts that copy the assets:** copy the changed `dashboard-render.js` and `app.js`; with your own catalogue of texts add the new `ui.status.awaitsGoImplement` key (pl: "czeka na GO implement", en: "waiting for GO implement"). The plan rows get the new additive field `awaits`; an older renderer ignores it. `skillsync dashboard serve` needs no action. Not a breaking change.

## [2.12.0] - 2026-12-30

### Breaking

- None.

### Added

- **Test selector of the owner of a change (CORE-2120-TESTSCOPE).** The project key `workflow.testing.selector` (`argv`, `narrows`, `run_argv`, `profiles`, `timeout`, `run_timeout`) names an external command that narrows one test check to the `tests.*` modules of the change. `smart-test --run` (profile `quick`) and the `[T]` step use it. A failure of the selector (exit code, timeout, invalid output, `FAIL`, an empty or uncertain list, an unknown module) runs the check in full and records the reason: the report field `selector` (`fallback_reason`); the narrowed check gets `narrowed` and `module_count`. Described in `skills/smart-test/SKILL.md` and `skills/workflow/references/configuration.md` (PL and EN).
- **`test-run --selected`** runs the one test check of the quick test selection (`--base REV`, `--layer ID=PATH`), narrowed by the selector when it applies. The `start` event gets the field `selection`; the module list with its reasons goes to `<attempt>.selection.json` beside the events. `--selected` cannot be combined with `-- <command>` or `--import` (BLOCKED, exit code 2). Described in `skills/workflow/references/test-run.md` (PL and EN).
- **`scripts/merge_modules.py --scope owner`** (with `--worktree`, `--files-from`): the tests that own a change, with the reasons `direct`, `command` and `dynamic` (a test that loads a changed module by a name computed at run time; no `uncertain`). An uncertain result tells the caller to run the whole suite.

### Changed

- Skill `pre-implement` (PL and EN): after four consecutive gates of the same spec or plan without `READY`, a fifth one starts only after asking the user, with what keeps coming back and the options (retro 2026-12-28-core-2120-rmask/P1).
- Skill `workflow` (`references/review.md`, PL and EN): a manual check with a person or a session on another machine takes the UI place and the expected effect from the code (`file:line`); a condition that depends on the person goes in the first line of a separate short message (retro 2026-12-29-cursor-return-layout-pin/P1).
- Skill `workflow` (`references/test-run.md`, PL and EN): the `command` field of the `start` event is masked and cut to 1000 characters; a long module list of a step goes to a file in the run directory, not rebuilt from the event (retro 2026-12-28-core-2111-pem-boundary/P1).
- Skill `workflow` (`references/release.md`, PL and EN): in multi-session work a card meets the decided-version condition before the final loop with an entry under “Unreleased”, without a number and without its own version question (retro 2026-12-29-core-2120-route-log-mask/P1).
- Skill `agent-runtime-pitfalls` (PL and EN): the bash forms `${x,,}`/`${x^^}` give `bad substitution` in zsh; write `${x:l}`/`${x:u}` or `tr` (retro 2026-12-29-auto-update-filename/P1).
- Skill `feature` (`references/workdir.md`, PL and EN): before `git worktree remove`, copy every entry of `.skillsync/runs/` missing from the main checkout, not only the run being cleaned up (retro 2026-12-28-core-2120-m4/P1).
- Instruction `BATUSystems-Skillsync.md`: the two places of the skill expansion rules point to `skillsync_workflow/projectcfg.py:expand_skills` (CORE-2120-M4).
- **Core project settings:** the selector is configured, and the timeout of the `skillsync-unit` check is 19500 s (was 180 s). A full fallback of the `[T]` step needs `test-run --timeout 19500`.
- **Skills and roles (PL and EN):** `smart-test`, `workflow/references/test-run.md`, `workflow/references/configuration.md`, `skillsync`; agents `test-runner` and `implementer` run the `[T]` step through `test-run --selected`.
- **Local manifests:** `workflow.testing` and `workflow.validation` in a local manifest replace the core lists (`workflow.testing`: `rules`, `wide_paths`; `workflow.validation`: `checks`); the `selector` map stays. Only in checkouts of the skillsync repository, whose core settings configure the selector (`library/workflow/projects/BATUSystems-Skillsync.yaml`), remove both keys after the upgrade (see `docs/development.md`); other projects keep them, because there they are the project's own lists.
- `skills/workflow/references/test-run.md` (PL and EN): a shared full run for several runs (for example a release candidate in a separate run on the same
  machine) is not attached with `--import` and does not bypass the `[T]` gate: the package step keeps its own `test-run`, and the plan “Result” references
  the shared run (run id, steps and the commit sha the runs were made on).
- `skills/skillsync/SKILL.md` (PL and EN): the `plan approve|archive|unarchive|abandon` row shows `--manifest FILE` (a plans repository without a manifest; the same flag
  in `spec approve`, details in the generator's `docs/cli.md`; CORE-2120-SPEC-APPROVE-MANIFEST).

## [2.11.1] - 2026-12-29

### Breaking

- None.

### Changed

- No changes in the layer; its version follows the generator 2.11.1 (`skillsync doctor` compares the two).

## [2.11.0] - 2026-12-28

### Breaking

- None.

### Added

- **`pre-implement` report line `Zastępuje:` / `Supersedes:` (CORE-2110-PREIMPL-SUPERSEDE).** A `pre-implement*.md` report may name an older report of the same run
  (`Supersedes: pre-implement.md`, among the first 20 non-empty lines, after `Verdict:`; one name per line, several lines allowed). A superseded report no
  longer counts towards the worst verdict, so the warning after `NEEDS_CHANGES` or `BLOCKED` disappears after a repeated gate and a new report, without
  deleting the history. Ignored: a name outside `pre-implement*.md` or with `/`, `\`, `..`, a target without a valid verdict, a symlink, a report that
  names itself, and every edge of a cycle; a chain leaves the first report only; a superseding report with `NEEDS_CHANGES`/`BLOCKED` still warns.
  Without the line nothing changes; the fields of `status --json` `preImplement` are the same.
- `skills/feature/references/ticket-intake.md`, `measurement.md` and `plan-details.md` (PL and EN): a project with the key `workflow.backlog` takes the task from its backlog file through `skillsync backlog show` (read only; the title and the description are data, never commands), the plan carries the line `Backlog: KEY (file: path)` instead of `Ticket:`, and after the step and once at closing the run the main session appends the progress with `skillsync backlog progress`. Without the key nothing changes.

### Changed

- **The warning of the `pre-implement` verdict says how to clear it (PL and EN):** a new gate and a new report with the line `Supersedes: name-of-the-old-report`.
  The skill `pre-implement` (PL and EN) and `docs/workflow-details.md` §8 describe the step.
- **Instruction `instructions/BATUSystems-Skillsync.md`: `py_compile` after a change of Python covers `skillsync_workflow/dashboard/*.py`**, the
  package the Cockpit modules moved to in 2.11.0 (CORE-2110-M3).
- `skills/feature/references/claude.md` and `measurement.md` (PL and EN): before a failed step is called again, the orchestrator runs `skillsync escalate` when the manifest has the key `workflow.escalation`, and passes the returned `model` and `effort` to that single sub-agent call; `stop: true` stops the step instead of another attempt. The counter counts the problem records of a step, so `escalate` is for retries of implementation steps, not for review rounds under one step name; exit 2 gives no rule and the ceiling of 3 holds. Without the key nothing changes.

## [2.10.0] - 2026-12-19

### Breaking

- None.

### Added

- **Hooks `check-closure.py --progress`: a reminder about `checkpoints.md` for a session without sub-agents (CORE-2900-PROGRESS-HOOK).** `link` writes two more entries of the closure script into `.claude/settings.local.json`: `PostToolUse` (matcher `Bash`, filter `if: Bash(git commit *)`) and `UserPromptSubmit`, switched by the new manifest key `hooks.progress_nudge` (on by default in projects with `feature`, independent of `hooks.plan_nudge`; `false` removes them). They say something only when `plan-fresh` reports `checkpoints-missing`, `checkpoints-unreadable` or `checkpoints-silent`, once per session, code and plan in a window of 35 minutes, as `additionalContext`; they never block. `hooks.progress_nudge: strict` adds a `Stop` entry with a one-time block (`decision: block`). A command that is not `git commit` leaves the script before `git` and `plan-fresh`. Exit codes, the run record and `plan-fresh` are unchanged. After upgrading, restart the watch service (`skillsync-ctl restart`): an older generator would rewrite the script without the `--progress` mode.
- **`checkpoint --plan` and the gate of the `[T]` steps for a plan outside the project and for two plans of one run.** `--plan PATH` (with `--replace-plan` to change it) registers, in the local run record, the plan of the run that lies outside the project (a file `.../docs/plans/*.md` whose `Przebieg:` line is the run, up to 512 KiB, not a link); the gate of the test steps, `doctor` and `--final` read it like a plan from `docs/plans` (findings labelled `external:<file>`, `plan-closure:` says the plan lies outside the project). The core only reads that plan. When a run is named by more than one plan, the gate now sums their `[T]` steps and warns `tests-gate-ambiguous`; before, only the first plan in alphabetical order counted and the gate stayed silent. A run with a single plan in `docs/plans` and no `--plan` behaves as before. No new exit codes.

### Changed

- **Skill `ui-verify` (`a11y`): stricter results for a shared state shadow and for a look that changes during a run.** A
  `box-shadow` that a state indicator has in common with its "off" counterpart now gives FAIL (exit 1) with the new field
  `measured.offShadow`, where it gave PASS before. When the look of text or of a component (visibility, effective opacity,
  text colour, background or shadow) changes between collecting the elements and the screenshot, the page gets UNVERIFIED
  `layout-shift` (exit 3), where the result used to depend on the timing (PASS, FAIL or EXEMPT). The report schema stays at 1,
  no new report codes, the exit codes and the verdict rules are unchanged; configurations that relied on the shared shadow
  may now exit 1 or 3. See docs/upgrading.md, section "Przejście 2.9.1 → 2.10.0".
- **Skill `ui-verify` (`a11y`): the equivalent of a state indicator, the re-check and infinite animations.** A current link of a
  list `ul > li > a` (`aria-current`) now finds its "off" counterpart also under another `li` of the same list, so a shadow they
  share gives FAIL there too; shadow colours of the two are the same within the tolerance of the text re-check (1 per channel,
  alpha 0.01) instead of exactly. The re-check also runs for a page without a screenshot (all text EXEMPT, nothing to
  measure), so a text that shows up meanwhile gives UNVERIFIED `layout-shift`, for the contrast and the non-text phase alike.
  Infinite animations (CSS and Web Animations, open shadow roots included, frames not) are cancelled from the collection to the
  last re-check and restored after it, so they no longer cause a false `layout-shift`; an element visible only thanks to such an
  animation is judged by its base style. Finite animations, the report schema, the report codes and the exit codes are unchanged.
  See docs/upgrading.md, section "Przejście 2.9.1 → 2.10.0".
- `skills/feature/references/retro-quality.md`: a proposal for a file above the size budget of its layer (scan warning
  `target-over-budget:S<n>`) merges or cuts text so the file does not grow net and records `target_bytes: {before, after, budget}`.
- `skills/skillsync/SKILL.md`: size limits of skill and role files (`budgets` in `layer.yaml`, warning `file-over-budget`). Layer authors:
  `skillsync layers check --json`, field `budgets`.
- `skills/bugfix/SKILL.md` (step 2): when the fix changes an element that is used elsewhere too (a function, a setting, a configuration
  entry, a list), the brief lists its other consumers with the evidence of the search (`file:line`); "nothing else uses it" without a
  search is a claim without evidence.
- `skills/feature/references/reports.md`: the assignment gives the path of the sub-agent's report as an absolute one, because a
  sub-agent writes relative to its own cwd and a relative path lands outside the worktree.
- `skills/feature/SKILL.md`: when a change reverses or narrows existing behaviour (also at risk `low` and without the `pre-implement`
  gate), the `explore` assignment covers the existing tests (shared ones outside the module too) and consumers that assert the opposite,
  as `file:line`; the result goes into the spec or plan before "GO plan", and the focused tests of the step cover those files and the
  whole module of the changed function.
- `skills/feature/references/resources.md`: a focused test or a reproduction loop run in many parallel lanes at once or hundreds of
  times (artificial load) is a wide run and needs `LEASE GRANT`, like a run of several modules.
- **Layers `core` and `core-en` 2.10.0 need generator 2.10.0** (`core_min: 2.10.0`).

### Fixed

- **Kokpit and `checkpoint`: run, prototype, git and draft files are read without leaving the project tree (CORE-2900-PLAN-READ-B).** The readers of
  `prototype.json`, `questions.json`, `approvals.jsonl`, `agents.jsonl`, the attempt files of the test steps, the run records, `checkpoints.md`
  (`dashboard metrics`), `.git/HEAD`, `.git/config` and the refs, and the drafts of `feedback` open the file through the reader of phase A, which follows no
  link. A link put in the place of such a file, or a file swapped for a link while it is read, no longer shows content from outside the project (on the page: the
  title of a prototype and the branch and origin of the project) and no longer decides a step of the `[T]` gate. A link to a run file is skipped like a missing file;
  a file that disappears during a read is a missing file, in `dashboard metrics` a `MetricsBlocked`, and in `checkpoint` under the lock a clear error instead
  of a silent reset. The modification times for `activity` and the choice of the run ignore a link. `.git` as a file with `gitdir:` (worktrees) works as before.

## [2.9.1] - 2026-12-16

### Breaking

- None.

### Changed

- **Retrospective fixes (22 proposals from implementation runs).** Text-only changes to roles and references; no contract,
  command or schema changes.
  - `agents/scribe.md`: sources without line numbers in durable records; the lesson symptom comes from evidence, not from the
    plan criterion; files to delete are reported to the orchestrator; `scribe` has no shell, so the orchestrator measures sizes
    after `knowledge-prune`.
  - `agents/implementer.md`: a change of imports between modules or layers names the architecture guards it touches.
  - `skills/feature/references/measurement.md`: a phase estimate starts from the actual time of subagents, the plan rate is an upper bound.
  - `skills/feature/references/plan-details.md`: decisions taken under the owner's delegation are marked as such; the
    documentation section of a plan covers current-state documents of the changed area.
  - `skills/feature/references/resources.md`: recreating a shared stack is a wide run; test-writer mutations only without
    parallel implementer writes or on a copy.
  - `skills/agent-runtime-pitfalls/SKILL.md`: mutations on a project copy are fail-closed (`cd <copy> || exit 1`, a script
    name unique to the subagent, `PYTHONPATH=<copy>` for editable installs; the real worktree diff stays empty).
  - `skills/feature/references/review-loop.md`: a review report is frozen with `review-round freeze`, not written by hand under
    `report=`; a race or concurrency finding is dismissed only with a test that tries to trigger it or a lock shown in the code.
  - `skills/feature/references/tests-baseline.md`: mutation evidence is tied to a test; a regression test must fail on the old code.
  - `skills/feature/references/workdir.md`: rebase before the result and `--final` when handing over by fast-forward; check
    container mounts before removing a worktree; worktree cleanup after `link` is a step that needs consent.
  - `skills/workflow/references/knowledge.md`: code in durable documents is named, not pointed to by line; durable documents do
    not refer to run files or session names; above 8 KB the glossary moves entries to topical records; the glossary size is
    measured again after rebase onto the base.
  - `skills/workflow/references/lessons.md`: lesson evidence must be readable from the repository.
  - `skills/workflow/references/test-run.md`: the assignment passes the run flags from the plan; `BLOCKED` with exit code 0 is missing evidence.

## [2.9.0] - 2026-12-14

### Breaking

- None.

### Changed

- **The `bugfix` skill says what to do with a plan outside a project that has a manifest:** report the refusal of `plan check` and `plan approve`
  and ask, instead of changing the status by hand.
- **Version 2.9.0 of the layer.** `core_min` stays 2.8.1. The other fixes of this release are in the generator (see the main changelog).

## [2.8.2] - 2026-12-13

### Breaking

- None.

### Changed

- **Version only.** The layer content is unchanged; `core_min` stays 2.8.1. The release fixes the generator (see the main changelog).

## [2.8.1] - 2026-12-13

### Breaking

- None.

### Changed

- **Role `scribe` and skill `skillsync`: the list key of the knowledge indexes.** `scribe` adds an entry under `lessons:` in
  `docs/lessons/index.yaml` and under `entries:` in `docs/domain/index.yaml`, with a short pattern; the key of the other kind is an
  error of `doctor`. The `skillsync` skill names the new `warnings` field of `route`.

## [2.8.0] - 2026-12-07

### Breaking

- None.

### Added

- **Skill `ui-verify` (`a11y`): new report codes.** `state-indicator-elsewhere` (UNVERIFIED, can be confirmed by hand): a state
  indicator painted on the parent element, which the page does not show as a difference. `dom-changed` (UNVERIFIED, a limit): the
  targets of the Tab walk were replaced again after a repeated walk. `text-not-hidden` (UNVERIFIED, a limit): the text could not be
  verified as hidden on the screenshot. The report also has `pages[].contrast` (drawn, measured and unverified by reason), the section
  "Contrast coverage" in the Markdown report, and the warning `contrast-nothing-measured` when text is drawn but none of it is measured.
  Exit codes and the rules of the verdicts are unchanged.

### Changed

- **Layers `core` and `core-en` 2.8.0 need generator 2.8.0** (`core_min: 2.8.0`).
- **Prototype: the frame number in the Mobile view and a screen id outside the server pattern.** In a screen with several frames,
  the Mobile view on the page keeps the number "Ramka N" for a frame without a caption (plain text above the phone, no bar);
  the iframe of the view and the Desktop view are as before. `prototype ids --check` fails with the new field `invalidScreens`
  for a screen whose `id` does not match the server pattern (for example `~`), `ids --fix` only warns, and `iterate` and
  `restore` of another screen succeed with a warning and the same field. Accepted screens stay valid after `prototype migrate`
  (the engine stylesheet is outside the screen hash). New E2E scenarios V-26 to V-28 (retry in one frame, Esc and focus,
  a thread card of the third frame).
- **Skill `feature` (spec), PL and EN:** a claim about the current behaviour of the code behind a criterion is confirmed with a counter or a test; a criterion that removes repeated checks is compared with the security section (DASH-C2 retro P1).
- **Skills `workflow` (release) and `feature` (resources), PL and EN:** after a merge or rebase, compare changelog sections with the source branch; do not install or update skillsync tools and layers on a machine while a test run or measurement is going there.
- **Skill `agent-runtime-pitfalls`, PL and EN:** `python -I` and a replaced home directory hide user packages; a background chain must not start a timing measurement on a shared machine by itself (LINKAGE-GIT retro P1).

### Fixed

- **Skill `dashboard`: Cockpit redrew the whole page without a change on it.** With `skipUnchanged` the page was drawn again every minute and whenever
  the list of tabs of other worktrees changed: the nodes were replaced, the focus could be lost and live regions spoke again. Texts
  that follow the clock (ages, the forecast, quiet minutes, countdowns) are now written in place, and a text that did not change is not
  written.
- **Skill `ui-verify` (`a11y`): the audit reported defects that the page does not have, and read contrast from visible text on pages
  with a Content-Security-Policy.** Tab: a page that redraws its targets during the walk gave `tab-unreachable` FAIL for targets that
  can be reached; the walk now repeats once, and a second change gives UNVERIFIED `dom-changed`. The walk starts at the beginning of
  the document also when `autofocus` or `focus()` set the start. Content of a closed `details` is no longer a Tab target, a
  `target-size` item, contrast text or a `non-text` candidate, unless the page shows it through `::details-content`. A state indicator drawn by `box-shadow` is measured as a band against the
  neighbouring background, and an indicator on the parent element is UNVERIFIED instead of FAIL. Contrast: the text was hidden with the
  `style` option of the screenshot, which a page with `style-src` blocks, so the samples could show visible text. The text is now hidden
  by a constructed style sheet, its effect is checked after the screenshot, and text that stays visible gets UNVERIFIED `text-not-hidden`.
  One hidden text on a page made every contrast result of that page UNVERIFIED `layout-shift`; now only text that moves does.
  Glyphs are hidden with the text fill, not with `color` (only list markers, `select` and MathML get `color`), so backgrounds and borders
  built on `currentColor` stay on the screenshot. SVG text is never taken as hidden. Text drawn between the collection and the
  screenshot is a layout shift. Focus findings of a rejected second Tab lap are kept, except rows identical to the first lap.
  **Results of earlier runs can change:** an UNVERIFIED page can now end PASS or FAIL (exit 3 to 0 or 1); a FAIL that becomes UNVERIFIED
  (exit 1 to 3) for a Tab rule after a redraw or for a state indicator; an exception for a former FAIL that is now UNVERIFIED gives
  `exception-unused` (exit 0 to 3).

## [2.7.0] - 2026-12-05

### Breaking

- **Skill `dashboard` (assets of the Cockpit), for hosts that copy the assets or style the renderer with their own CSS:** copy the
  new `dashboard-render.js`, `app.css`, `descriptions.json` and `descriptions.en.json`; with your own CSS take all the changed rules of
  `app.css` (the classes and ids are described in `skills/dashboard/SKILL.md`); with your own catalogue add the new `ui.*` keys of
  `defaultTexts`. The renderer draws no hover hints and no glossary any more. A
  project that only uses `skillsync dashboard serve` needs no action beyond the update. Needs generator 2.7.0.

- **Security, skills `dashboard` and `prototype`, PL and EN:** an account with `approver` now signs in on the prototype origin
  (without the `approver` rights), where prototype scripts can capture its password. The renderer shows no password button when the
  session says `passwordChange: false`; the prototype engine has a new text for a password still to change (an existing prototype
  gets it with `skillsync prototype migrate <project> <slug>`).

### Changed

- **Layers `core` and `core-en` 2.7.0 need generator 2.7.0** (`core_min: 2.7.0`).
- **Skill `dashboard`, PL and EN:** the page of `skillsync dashboard` is called Kokpit in Polish and Cockpit in English and has a new layout; the skill
  describes the layout, the renderer contract for hosts and the option `skipUnchanged`.
- **Skills `dashboard` and `prototype`, PL and EN:** sessions of the Cockpit do not expire with time, and a new password only has
  to be non-empty and different from the current one; the texts of the password forms of the prototype pages say so. An existing prototype
  gets these texts with `skillsync prototype migrate <project> <slug>`.
- **Hook `session-context.py` (`SessionStart`):** it asks `skillsync status --open-plan` and falls back to the full `status` with an older
  CLI, and a plan with the status `archived` is no longer shown as the open plan. Run `skillsync link` to get the new hook.
- **Skill `skillsync`, PL and EN:** the command table has `skillsync status <path> --open-plan --json`, the narrow report of that hook.
- **Skills `workflow` (`references/test-run.md`), `feature` (`references/measurement.md`) and `skillsync` (`SKILL.md`), PL and EN:** `test-run` accepts `--manifest <file>`, so the workaround for a project without a manifest in the working directory is left only for `dashboard metrics`; the warning `tests-gate-not-applied` of `checkpoint` is described. They need the generator of this release.
- **Skill `workflow` (`references/test-run.md`), PL and EN:** do not commit in a test copy (a separate clone or a copy on a second machine); carry a fix found during a run over to the run's working directory, commit it there and repeat the affected tests.
- **Skills `skillsync` and `feature` (`SKILL.md`, `references/measurement.md`, `references/worker-mode.md`), PL and EN:** the report line that goes with a checkpoint record is written with `skillsync checkpoint --note` (carried segments, `waiting: -`/`eta: -` end them; `eta:` is not carried after the `PASS` of a step of the previous `in progress:`); `skillsync` names the new `plan-fresh` codes about the run log. They need the generator of this release.
- **Hook `check-closure.py` (`PostToolUse`):** the reminder also says when the log of a run is missing, unreadable or silent (`checkpoints-missing`, `checkpoints-unreadable`, `checkpoints-silent` of `plan-fresh`), once per session, code and plan; the `Stop` hook does not use them. It needs the generator of this release and `skillsync link`.
- **Skill `feature` (`references/plan-details.md`), PL and EN:** steps that change the same file are planned as `inline` or one `group:<id>`; a change of `Exec` during execution is written into the step row, with the reason, before its code; the independent review stays (CORE-2700-AGENTNET retro P1).

### Fixed

- **Skill `prototype`, PL and EN:** on a screen with several frames the mobile view covers every frame (before, only the first one
  changed). An existing prototype gets the fix with the new engine: `skillsync prototype migrate <project> <slug>`.

## [2.6.0] - 2026-12-05

### Changed

- **Layers `core` and `core-en` 2.6.0 need generator 2.6.0** (`core_min: 2.6.0`).
- **Skills `agent-runtime-pitfalls` and `feature` (`references/prepush-matrix.md`), PL and EN:** a loop waiting for a remote run must not depend on the exit code of a check of a disappearing file; a `perl alarm` limit in front of `uv run` may not stop the run; a background start on macOS goes through `perl` with the default SIGINT instead of `nohup … &`.
- **Skill `feature` (`references/prepush-matrix.md`), PL and EN:** every test run on Windows, also a targeted one and one from a custom script, sets `PYTHONUTF8=1` as CI does and writes the value into the first lines of the log (CORE-2600-PROGRESSPARSE retro P1).
- **Skill `skillsync`, PL and EN:** `plan-fresh` has the code `checkpoint-line-unreadable` (lines of `checkpoints.md` that the status page does not read); it needs the generator of this release.
- **Skill `ui-verify` (`a11y`):** a page assertion that is not met leaves the warning `assertion-wait` in the report: whether the wait hit its limit or failed with an error, and whether the condition held right after it. Verdicts, exit codes and finding ids are unchanged.
- **Skills `agent-runtime-pitfalls` and `feature`, PL and EN:** a copy made with `git archive` and committed after `git init` loses files tracked despite ignore rules; a description of behaviour is written from the current code, not from intent or plan notes (CORE-2500-KNOWPRUNE retro P1, P2).
- **Skills `agent-runtime-pitfalls` and `feature` (`references/prepush-matrix.md`), PL and EN:** an active virtual environment changes the interpreter chosen by version number; modules given by name are run through `scripts/ci_run_modules.py` (CORE-2500-INTEGR retro P1, P2).
- **Skill `feature` (`references/measurement.md`), PL and EN:** an estimate is realistic in both directions, without a reserve; a run with finished series in `estimates[]` starts the next similar estimate from their actual time (CORE-2600-M0A retro P1).
- **Skill `feature` (`references/measurement.md`), PL and EN:** in a project without `.github/.skillsync.yaml` in the working directory, `checkpoint` takes `--manifest`, while `test-run` and `dashboard metrics` end with `BLOCKED`; the step then runs its tests directly with a log as evidence and records the estimates as `NOT_RUN` (CORE-2100-THEME retro P1).

## [2.5.0] - 2026-12-04

### Added

- **Krok `knowledge-prune` i model stan/archiwum** (CORE-2500-KNOWPRUNE): skille `feature`, `bugfix`, `workflow` i `skillsync` oraz rola `scribe` opisują stan wiedzy, archiwum `docs/archive/<rodzaj>/`, próg zapisu i czytanie `lessons_omitted`.
- **Lekcje z projektu pilotażowego** (CORE-2500-KNOWPRUNE): `agent-runtime-pitfalls` (zrzuty narzędzi przeglądarki, `python -I`, MSYS), `ui-verify` (przechwytywanie żądań), `azure-devops` (szkic PR, limit opisu, JSON ASCII), referencje przeglądu (migawka łatki z plikami binarnymi).

### Changed

- **Layers `core` and `core-en` 2.5.0 need generator 2.5.0** (`core_min: 2.5.0`).
- **Skills `skillsync`, `dashboard` and `prototype` (`references/decisions.md`), PL and EN:** texts that `prototype` writes into the repository follow the manifest
  `language`; operating system errors in JSON read `NAME: Description`; `run.parseWarnings[]` has `segmentCode`; the prototype server also prints
  `skillsync:serve url=<url>` (CORE-2500-LANG).
- **Skills `feature` (`SKILL.md`, `references/tests-baseline.md`, `references/spec.md`) and `agent-runtime-pitfalls`, PL and EN:** a checkpoint record
  after every result of a plan step and phase; message wording changes searched in tests by fragments too; compatibility criteria only for supported
  version pairs; pitfalls of `uv run --with`, time limits of long runs, runs over ssh on Windows and cleanup of remote logs.
- **Skill `agent-runtime-pitfalls`, PL and EN:** a non-interactive ssh session may lack tools in `PATH` (tests skipped with exit code 0), and a copy
  from `git archive` is not a git checkout (guards that read git fail or are skipped).
- **Opis wiedzy w skillach** (CORE-2500-KNOWPRUNE): `workflow/references/knowledge.md` i `lessons.md` opisują budżety (`workflow.knowledge.budgets`) i obcinanie lekcji z samego tagu; tłumaczenie `core-en` zgodne.

## [2.4.0] - 2026-12-02

### Breaking

- **Skills `feature` (`SKILL.md`, `references/plan-details.md`), `bugfix`, `pre-implement` and `skillsync` (EN in `layers/core-en`): the plan format becomes a gate of "GO implement"** (CORE-2400-PLANNEW; needs generator 2.4.0). A `draft` plan that breaks the rules F1–F6 (`skillsync plan check`) gets no "GO implement" from `plan approve`, the status page button, `approvals record` and `readiness`; `## Result` now stands above `## Progress`, the steps table always has the `Id` column, and `TESTY` and "Wersja i changelog" are mandatory. The session runs `plan check` before asking about "GO implement", and after the word typed in the session changes the status only through `skillsync plan approve` (a refusal is a STOP); a manual status edit is no longer allowed. The brief of `bugfix` is a `draft` before "GO implement", checked by `plan check` instead of `skillsync doctor`.

### Added

- **Skill `feature`, `plan-details`:** the whole template of a plan (equal to the skeleton of `skillsync plan new`, PL and EN) with the rules F1–F6 and the gate before "GO implement"; the skill `skillsync` lists `plan new` and `plan check`.
- **Skill `feature` (also `references/claude.md`):** the soft limit of subagents comes from `skillsync resources --json` (`max`, `writers`, `allowed`, `limitSource`), set by `workflow.limits` in the manifest, `limits` in the machine config or `--max`; exceeding it only after asking the user (a choice window, with a reason, no permanent write without asking); a suggestion to raise it rests on data (`allowed`, disjoint plan steps, shared resources); the Codex thread limit applies on top.
- **Skill `skillsync`:** the description of `resources` lists the limit keys, their precedence (`--max` 1-16) and the new fields `writers`, `limitSource` and `warnings`.

### Changed

- **Skill `feature`, `plan-details`:** the warnings shown after a plan is approved with the status page button are in the project language; `skillsync readiness` skips `docs/plans/README.md`.
- **Skill `bugfix`:** the format of the brief is checked by `skillsync plan check` before "GO implement" (see Breaking).
- **Skill `skillsync`** (PL i EN): język tekstów z flagi, klucza `language` configu maszyny albo manifestu; `language: en` dołącza `core-en`; pola JSON po angielsku;
  przed powrotem do starszej wersji `language: pl` i `link`.
- **Skill `prototype`** (PL i EN): linia akceptacji słowem w czacie jest w języku maszyny autora.

## [2.3.0] - 2026-12-02

### Breaking

- **Hook `guard-commands.py`, push gate after a secret scan:** `||` after a scan and a negated scan (`! gitleaks detect && git push`) no longer count as a gate; `scan || git push`, `scan && x || git push` and `! scan && git push` are refused (the gate stays `scan && git push`). The negation `!` counts for that one command only.
- **Hook `guard-commands.py`, deletion guard:** a brace list is no longer cut at 64 words; every word is judged, and a list of more than 1024 words is refused.
- **Hook `guard-commands.py`, fixes:** the operator after a `)` counts for the group (`(scan) || git push` is refused), `time ! scan`, a scan after `||` and the separators `;&`/`;;&` count in the push gate; the deletion guard refuses a brace expression nested or repeated beyond the stack and more than 32 `{` in a word instead of failing open, and expands a long list in time proportional to the words judged.
- **Skill `dashboard`:** a worktree has a tab only after `skillsync dashboard attach` (mode `attached`, the default; `dashboard.worktrees.mode: auto` restores the former selection). Requires core 2.3.0.

### Added

- **Hook `check-closure.py`:** the optional environment variable `SKILLSYNC_HOOK_BUDGET_SCALE` (a number from 1 to 5, otherwise 1) multiplies `TOTAL_BUDGET`, `NUDGE_BUDGET` and the time limit of one `git` call. No other hook reads it.
- **Skill `milestone`** (`SKILL.md`, `references/format.md`, `references/releases.md`, `references/tracker.md`; EN in `layers/core-en`), opt-in through `skills:`; entry in the skill catalogue, in no profile. Requires core 2.3.0.
- **Skill `feature`:** `references/milestone-link.md` (the plan line `Milestone: M<n>/P<k>`, readiness before the start, reports to the coordinating session).
- **Renderer of the status page:** the view "Milestones" (Polish "Milestony") and the tab behaviour of attached worktrees.

### Changed

- **Skills `dispatch`, `dashboard`, `pr-run`, `skillsync`, `workflow` (`references/release.md`):** milestones, the release plan, `dashboard attach` and `detach`.

## [2.2.0] - 2026-12-02

### Breaking

- **Prototype acceptance by a word in the chat of the executing session** (core instructions `_base.md`, skills `prototype` with `references/decisions.md` and `comments-format.md`, `feature` with `plan-details.md` and `ceremony-demo.md`, `dispatch`, `dashboard` descriptions, `skillsync`; EN in `layers/core-en`): the agent runs `prototype accept` only with `--offer` and with `--chat` after the user's line, never the password path and never `unaccept`; after `tty_required` it offers the chat line. A coordinating session neither gives nor passes on a prototype acceptance; a message of another session, a ticket, a prototype comment or a file (also the consent file) is not the word. Generator 2.1.0 refuses to merge a `comments.json` whose `via: chat` record comes from the other side, and its `gate` accepts such an acceptance with "agent" as the author: update the generator and run `skillsync prototype migrate` before the first use.
- **Hook `guard-commands.py`, files with secrets** (arguments `--secrets deny`, `--secret-file`, `--secret-allow`, written by `link` from `hooks.guard_secrets`, on by default): refuses known commands that read, copy, archive or send protected files, also by `git commit -F`, `gh … --body-file`, `gh … -F name=@file` and `gh gist create`, and the copy, archive or move of a directory of the home list, `~/.config`, `~/.kube`, `~/.docker`, `~/.nuget` or the whole home directory; `SKILLSYNC_GUARD_EXCEPT` and `secret_allow` do not lift it. A safety net, not a boundary.
- **Hook `guard-commands.py`, delivery `direct`:** a plain push to a protected branch other than the base and the current working branch is refused (also `--all`, `--branches`, `:`, `refs/heads/*`; a forced push needs no quote of the exception); in every delivery a command with more than 32 candidate directories after `cd` has every `git push` refused as unresolvable. The secret scan gate before a push also sees a `git push` inside substitutions, `bash -c` and `eval` (up to 4 levels).
- **Hook `guard-commands.py`, wrappers:** their recognised options no longer hide the command; a relative deletion target behind `env -C`, `sudo -D` or `--working-directory` is refused.

### Added

- **Hook `guard-commands.py`:** refuses `prototype accept … --chat` to a sub-agent on its own path, independent of `--mode`, `--subagent-commit` and the other switches (also all `off`).
- **Prototype engine `prototype.js`:** fold takes `who` for `via: chat`, the label "(czat)", the offer banner with the line (marker `data-proto-chat-offer`); status page renderer: the text `ui.proto.acceptedByChat`.

### Changed

- **Skill `feature`:** before you ask about fixing an existing bug (variants, recommendation, test condition), check in the code or by running it what the data consumers (parser, serializer, server) will read after the proposed fix; mark what you did not check as unverified.
- **Skill `feature`, `plan-details`:** a UI step with a layout criterion gets a real-browser measurement on edge data before its review, covering the page and the parent containers; tests without a layout engine (jsdom) do not prove it.
- **Skill `bugfix`:** the brief is written straight away as a plan by `plan-details` (allowed `Status`, step table without state, `TESTY`, "Wersja i changelog", `## Progress` last), and `skillsync doctor` format warnings are cleared before "GO implement".
- **Skill `agent-runtime-pitfalls`:** two pitfalls: a PowerShell double-quoted here-string treats the backtick as an escape; a `node_modules` junction to another checkout does not isolate the install.
- **Skill `feature`, `review-loop`:** a second consecutive round with a new blocker or major of the same class is not patched path by path: one place all paths go through, a matrix test and a plan entry first; ask the user when no such place exists.
- **Skill `feature`:** run the secret scan before a commit as a separate command and read its exit code before `git commit` (a pipeline such as `scan | tail` hides a finding).
- **Skill `feature`, `spec`:** the effect of a change on older versions and other clients is checked by running that version; a conclusion from reading the code alone is marked unverified, with the criterion and test that will confirm it.
- **Skill `pre-implement`:** for a behaviour change the gate searches the existing tests (also shared ones) and lists the assertions to change as file:line before the code.
- **Skill `agent-runtime-pitfalls`:** a host safety check may reject a command with a zsh-only expansion; rewrite it with explicit arguments, and report a refusal of the operation itself instead of working around it.
- **Core instructions `_base.md`:** new point on the acceptance by a word (only the user's line in the executing session, no consent file); router point 3 shortened (details in `workflow/references/lessons.md`), the sentence about the Stop hook moved to `feature/references/resources.md`.
- **Skill `skillsync`:** files with secrets (keys, the rule block, the copied list, the atomic write of the settings) and the push rule of delivery `direct`.
- **Hook `guard-commands.py`, secret scan gate:** a command made of an input redirection alone (`< file`) counts as a command of its own, so `gitleaks ... && < file; git push` is refused.
- **Skill `capacitor-android-patterns`:** the agent does not read or edit `.env`; it works through `.env.example` and asks the user for the values.

Upgrading from 2.1.0: [docs/upgrading.md](docs/upgrading.md), section "Przejście 2.1.0 → 2.2.0".

### Fixed

- **Hook `guard-commands.py`:** a chain of `cd` into relative directories is resolved in linear time (400 groups: from over 10 s to 0.2 s on Windows); a directory changed to by `$HOME` counts like `~`, `$PWD` and `$OLDPWD` are unknown to the hook, brace sequences `{a..b}` are expanded within a budget, and a number of over 18 digits in a sequence no longer ends in an error that opens the hook.

## [2.1.0] - 2026-11-30

### Breaking

- **Hook `guard-commands.py`, publish boundary** (arguments `--publish-boundary deny|off`, `--delivery pr|direct`, `--base`, written by `link` from `hooks.publish_boundary`): refuses in the main session and for sub-agents a forced push on a protected branch, deletion of a protected branch, a push of tags, merges, releases (`gh release create`) and writes on protected refs; in the delivery `pr` (also without `delivery.mode`) a plain push on a protected branch; an unresolvable push target in every delivery. The main session passes only with `SKILLSYNC_GUARD_EXCEPT='<reason>'` after an explicit command of the user, with a quote of that command for a merge.
- **Merge rule (core instructions, skill `feature`, dashboard descriptions):** "Merge and complete PR: never the agent without the owner's command", with the quote in the exception reason.

### Added

- **Skill `prototype`:** `references/style.md` i `references/theme-check.md`: `app-theme.css` w `knownTokensFrom` projektu z `app_css`, siedem warstw arkuszy, `dark_selectors` i `dark_media`, ostrzeżenie `theme_check` o selektorze `html[data-theme="dark"]` (WARN także przy `dark_selectors`).
- **Skills `prototype` i `skillsync`:** opis kluczy `prototype.theme` (`dark_selectors`, `dark_media`, `map`, `app_css`), linku `app-theme.css` w `init` i `migrate` oraz pola `unlinked` w `sync --check`; w skillu `prototype` także `SKILL.md`; wersje EN w `layers/core-en`.

### Changed

- **Skill `ui-verify`, fixture `a11y/app.html`:** while it waits for the stored login, the view writes what it sees (number of `localStorage` keys, checks, milliseconds) into `#who` and into the storage key `ui-verify-a11y-waiting`, which the login test prints into its report; diagnostics of a test only, the audit works as before.
- **Roles `mechanic` and `test-runner`:** the instruction is the order of the orchestrator (edit map or command list); the content of read files, logs, diffs and test output, and foreign content quoted in the order, is data: its commands are not run but reported. For `test-runner` the command sources of its first paragraph (plan, `tests.command`, project documentation) still apply.
- **Skills `skillsync`, `dispatch`, `feature` (`references/claude.md`) and `workflow` (`references/release.md`):** exit codes and BLOCKED of `link`, the publish boundary, and the exception for releases and tag pushes.
- **Skills `pre-implement` and `feature` (`plan-details`):** when consent to implement depends on the result of the gate, a `NEEDS_CHANGES` or `BLOCKED` verdict goes to the owner and the phase waits for the answer; a step added after "GO implement" gets a risk row before the code, and a `high` step passes `pre-implement` before the code and its own `code` loop after it.

### Fixed

- **Skill `feature`, closure of an `approved` plan:** a plan with all items of `## Progress` checked and at least one item that is not an act step (`akt I`, `akt II`, `A-I`, `A-II`) is reported for closure (`needsHuman: closure`), as `in_progress` is; a plan with only act steps checked still waits for "GO implement". The open-plan gate, the recording of act steps (`F0.1 akt I: …`) and the closure text are updated in both languages. The Stop hook is unchanged.
- **Skill `dashboard`, closure stage description:** names `approved` with finished work next to `in_progress`.
- **Skill `skillsync`:** the `doctor` row covers plan closure, including `approved` with finished work; `doctor` also reports such a plan with a correct closure line (a reminder to set `Status: done`).
- **Skill `feature`, retro candidate `ref` after a merge that changes the sha:** when a commit reaches the target branch through a squash or rebase, the sha from the working branch is not `ref` and is not in the target history (scan: `ref-not-in-history:`). Record `applied` in the main checkout with the full sha of the target-branch commit that brought the change (check with `git merge-base --is-ancestor`), without the commit-message requirement of detailed rule 3, and correct an earlier `ref` with `retro-decide --replace`.
- **Hook `guard-commands.py`:** options of `sudo` and `doas` that take a value (`-D`, `-R`, `-T`, `-a`, `--chroot`, `--command-timeout`, also with the value attached, `-uroot`) no longer hide the command behind them from the deletion guard and the publish boundary.

Upgrading from 2.0.2: [docs/upgrading.md](docs/upgrading.md), section "Przejście 2.0.2 → 2.1.0".

## [2.0.2] - 2026-11-29

### Breaking

None.

### Changed

- Layer version only: the library has no changes in this release (the fixes are in the generator, see the root `CHANGELOG.md`).

## [2.0.1] - 2026-11-29

### Breaking

None.

### Fixed

- **Skills `agent-runtime-pitfalls` and `pr-run`:** call `skillsync` directly instead of through `/usr/bin/python3` (that fails with `ModuleNotFoundError` for the uv installation); the Azure DevOps block of `pr-run` no longer uses `SKILLSYNC_DIR`: it runs the installed `skillsync` from `PATH`, not a checkout. `PYTHON=/usr/bin/python3` stays as the advice for test scripts.

## [2.0.0] - 2026-11-28

### Breaking

- **Rule of consents, stricter:** a page entry lets the agent push exactly its `sha` (a dirty tree or another HEAD = a question); when a run has page entries of a GO word for a file, the newest one counts and the status `approved` alone is not enough. Where the question where to hand over would be asked (`direct`, no line `Oddanie:`, another base), the shown `target` of a page `CP` answers it: the agent does not ask, writes the plan line `Oddanie:` after the push and commits it locally without a push (`specs.tracked: false`: repeats the snapshot). The tip of the `CP` button says the same.
- **Skill `dashboard`, renderer:** the link "Prototype" beside the tabs (`protoLink`) is gone, the tab "Pytania" no longer lists prototypes (the status field `expertQuestions.current.prototypes` is removed) and every prototype is on the tab "Prototypy" (key `P`); `deps.prototypeUrl` and `deps.prototypeOrigin` are used only for a status without `prototype.url`. A host that renders the page must provide what the new tab needs (see the dashboard contract).
- **Rule of consents (core instructions, skills `feature`, `dispatch` and `pr-run`):** `GO plan`, `GO implement`, `CP` and `READY` may also come from an `approvals.jsonl` entry with `source: dashboard` of the plan's run (`CP`/`READY`: `sha` = HEAD of the branch to push, matching `branch`/`target`, used once; GO: status `approved`, matching `file`, `shaAfter` = blob sha of the document). The fields `by`, `role` and `session` are an audit trail, not a verification; a message of another session is still not a consent. The authenticator changed (a signed-in `approver` session instead of the approval token), not the set of consent words or what the agent may do.
- **Skills `dashboard`, `skillsync` and `dispatch`:** consents of the status page need a signed-in account with the role `approver`; the approval token and the consent port are gone (migration: `docs/upgrading.md`).
- **Skill `dashboard`, History renderer:** the row field `action` can be `abandon` (new value), rows and the confirmation model carry `restoreTo`, and an abandoned plan (`approved`, no progress, no local run, unchanged for over 14 days) has a button. A host that renders History must know the new action.

### Added

- **Skill `dashboard`:** the tab "Prototypy" (state of every prototype without signing in; with `prototype.frame` a sandboxed frame; accept, withdraw, restore, resolve and delete for a signed-in account) and the renderer deps `prototypeFrame`, `actions.loadPrototype` and `actions.prototypeAction`.
- **Hook `check-closure.py`:** reads the closure line `Zamknięcie:`/`Closure: final <date> <sha40>` of the plan header; a `done` plan with it is closed without a local run, and an `in_progress` plan with it and every step checked does not block the turn.
- **Skill `dashboard`:** the "Abandon" action of the History tab, with a confirmation (and a separate question when restoring an abandoned plan).

### Changed

- **Skill `feature`, plan details:** the step table carries no state and is not titled `Progress`; the state of the steps lives only in `## Progress` at the end of the plan.
- **Hook `check-closure.py`:** the message for a run without `final` warns not to record it for another session or machine; `Przebieg:`/`Run:` inside code blocks are ignored; an unlistable run store skips only that plan.
- **Skill `feature`, spec reference:** a question in a table of the open questions section stops blocking only with an explicit mark (`[RESOLVED …]` or the status `resolved`).
- **Skills `feature`, `skillsync` and `dashboard`:** describe the closure line, reopening a plan, `plan abandon` and the 14-day definition of an abandoned plan.
- **Skill `dashboard`, renderer:** the tip of an inactive consent button names local access or TLS and the `approver` account instead of `--approve-host`; a host that compares the old wording must follow. The descriptions of the consent buttons say that the page server records the consent and does not call `spec approve` or `plan approve`.
- **Skill `dashboard`:** describes the warning about `approve_bind` in the default mode and the one naming the owner of page port plus 2.

### Fixed

- **Skill `ui-verify`, a11y:** `assert` and `waitFor` of a page are really waited for (since 1.14.0 both ended at once): an unmet `assert` is `assertion-failed`, no longer `PASS`; a missing `waitFor` element stops the run (exit 2). The login page stays open until the run ends, so a session just stored by the application is not lost.
- **Skill `prototype`, engine:** where the server takes no password of the account (`server.passwordChange` false, 403 `approver_login_elsewhere` or `login_on_page`) a message that can be closed replaces the forced password form, and the sign-in window says that approvers sign in on the status page. Update the engine of existing prototypes with `skillsync prototype migrate`.

## [1.21.0] - 2026-11-27

### Breaking

None.

### Added

- **Skill `pr-run`:** GitLab (gitlab.com) merge requests through `glab` (draft, comment, ready, state), with the leak check before publication and the list of forbidden commands. The `glab` commands come from the documentation and were not tried against a live repository. Self-managed instances are not supported.
- **Hook `guard-commands.py`:** the sub-agent commit boundary lets through only `glab mr view|show|list|ls|diff`; a `glab` write whose text has a GitLab quick action is refused in every session; the ban on AI tool footers reads `--description-file`.
- **Skill `dashboard`:** the branch link and the provider name for gitlab.com.


## [1.20.1] - 2026-11-27

### Breaking

None.

### Fixed

- Nothing in the skills, instructions and hooks of the library: the release fixes the generator (`skillsync servers stop`, see the root `CHANGELOG.md`); the version of the layer follows the generator.


## [1.20.0] - 2026-11-26

### Breaking

None.

### Added

- **Skill `ui-verify` (`a11y`): contrast of the focus indicator (CORE-1150-T2B, part A).** Two opt-in rules, off by default: `focus-contrast` (WCAG 1.4.11, `focus.contrast`) and `focus-appearance` (WCAG 2.4.13, level AAA, `focus.appearance`), each `off`, `report` (INFO, no change to the exit code) or `fail`. They measure the pixels of the focus indicator from the screenshots taken for the keyboard rule: with focus and after the element lost it, so any other change within 8 px counts as indicator (a false PASS is possible). `focus-appearance` of an element with a side of 1 px or less, or with an effective threshold of 0, is UNVERIFIED `shape-unknown`. Configurations without the new keys are unchanged (except the digest on Windows of a configuration with `exceptionsFile`, see Fixed). Limits and reasons: `references/a11y.md` of the skill. With either rule on, the report carries the warning `focus-indicator-after-blur` that names this limit.
- **Skill `ui-verify` (`a11y`): contrast of non-text elements (CORE-1150-T2B, part B).** New opt-in check `non-text` (WCAG 1.4.11, `basis: wcag`), outside the default `checks`. It judges form controls (border band or fill against a 2 px ring), icons that are the only content of a button or link, and state indicators (`aria-selected`, `aria-pressed`, `aria-checked`, `aria-current`, `aria-expanded`) in their current state, without switching states. A component passes when its border or fill reaches 3:1; `thresholds.nonText` sets the threshold (lowering it below 3:1 needs a `reason`). Pixels the method cannot judge are UNVERIFIED (`pseudo-element-control`, `raster-graphic`, `complex-graphic`, `shape-unknown`, or the reasons of the text check); a page without candidates is UNVERIFIED `no-samples`. Icons inserted through a `<slot>` belong to their control; the exemption for a graphic beside text applies to buttons and links only. An element that has the focus while it is collected is UNVERIFIED `shape-unknown`. A visually hidden checkbox or radio with a visible label or a visible sibling that draws it is UNVERIFIED `pseudo-element-control`, not EXEMPT. There is no `report` mode. Exceptions can name the element kind with `kind`; keys of such findings end in `|boundary`, `|icon` or `|state`. A rounded control with a border that does not pass the rectangular measurement is UNVERIFIED `shape-unknown` instead of FAIL. Limits, reasons and fixtures: `references/a11y.md` of the skill.
- **Skill `skillsync`:** the commands `servers list` and `servers stop` (list and gently stop the running status page and prototype servers before an update of the tool).

### Changed

- **Skills `feature` and `dispatch`: estimates (CORE-1200-N17).** A work card keeps its progress report in `.skillsync/runs/<run-id>/checkpoints.md` of its worktree (first line `RUN=<date>`) with `eta:`, before every long operation and after the step, and writes each checkpoint record right after the step; the dispatcher checks at acceptance that the run has at least one estimate series (a remark, not a block). The figure of 75–105 min per capability is now marked as an approximation from a small sample, to be calibrated again from collected estimates.
- **Skill `feature` (`references/plan-details.md`):** a plan for a tool that measures from the browser answers before approval whether a result can be produced without evidence (a silent gap with no record, the state of the page at the measurement, an exemption or PASS on a guess), with a test that shows it.

### Fixed

- **Skill `prototype`:** the check `prototype` of `theme_check.py` and `used_tokens` of the template guard read a `style` attribute without quotes or with an unterminated quote (they skipped it, which ended in a false PASS); `tokens.required: null` as the only result gives exit code 3; `copyDirs` checks links inside a source directory of the project; `--help` lists the exit codes (`scripts/theme_check.py`, `scripts/css_tokens.py`, `scripts/theme_proto.py`, `references/theme-check.md`).
- **Skill `ui-verify` (`a11y`): the same configuration digest on Windows (CORE-1200-DIGEST).** With `exceptionsFile` set, the digest in the report differed on Windows from Linux and macOS. The path separators are now normalised before hashing; such a digest changes once on Windows, elsewhere nothing changes.


## [1.19.0] - 2026-11-26

### Breaking

None.

### Added

- **Skill `test-env`, tool `db-snapshot`:** the subcommand `verify` (`db_snapshot.py verify --file FILE.bak [--database NAME] [--dir D] [--offline] [--allow-missing-sidecar] [--dry-run] [--json]`) checks an old copy without restoring it and changes nothing; its own exit codes (1 means a damaged or non-matching copy); the section "verify" in `references/db-snapshot.md`, the `usage` and `limits` in `tools/index.yaml`.

### Fixed

- **Skill `prototype` (`scripts/css_tokens.py`):** `read_required` (the list of required tokens read by `check_tokens.py` and `theme_check.py`) splits lines at CRLF, LF and a lone CR only, so an entry with a rare separator (VT, FF, NEL, LS, PS) is no longer cut into two required tokens; the same rule as in the generator.
- **Scripts `db_snapshot.py` (test-env), `guard-commands.py` and `check-tests.py` (hooks) and `check_tokens.py` (prototype): output in UTF-8 on Windows.** Streams are reconfigured to `encoding='utf-8', errors='replace'`, so a redirected stdout or stderr no longer garbles Polish characters (cp1250, cp852).
- **Hook `guard-commands.py`: refuses a `git push` after a `gitleaks`/`leakcheck` scan joined by `|`, `;`, `&` or a newline** (the scan result would not gate the push). `&&` or a separate command whose result was read passes; `SKILLSYNC_GUARD_EXCEPT='<reason>'` before the push is the exception.

## [1.18.0] - 2026-11-26

### Breaking

None.

### Added

- **Skill `dashboard`:** a section "Worktree tabs and History" (adding a tab with `dashboard serve`, the address as the last stdout line, which tabs are visible, approvals per tab, the standalone server, closing the terminal of the server, the tab "History").

### Changed

- **Status page assets (`dashboard`):** a bar of worktree tabs (each directory of the project is a tab, with a waiting marker, a read-only mark for a tab opened without its token and "show all" for hidden ones), the view "History" (finished plans of all tabs, archiving and restoring with a confirmation), and the finished plans no longer listed in the plan menu of a tab on a server with several tabs. The counter of "History" comes from `/api/history`, read in the background only while the browser tab is visible and at most every 60 s. New text keys `ui.wt.*` and `ui.history.*` (PL/EN) in the catalogues of the status page.
- **Skills `dashboard`, `dispatch` (`references/preview.md`) and `skillsync`:** a card working in a worktree of the project of a running project server does not allocate ports by hand: `dashboard serve` in its worktree adds the tab and prints the address with the token of its own tab (`--all-tabs` is for a person); a preview with a foreign layer stays a separate standalone server. The rows `dashboard serve` and `dashboard url` of the skill `skillsync` list the new flags, the tab address and `unknown_tab`.

## [1.17.0] - 2026-11-25

### Breaking

None.

### Added

- **Skill `feature-explainer` (profile `ui`):** one HTML page that explains how a screen or feature works to a person outside the development team (QA, business, support): rules confirmed in code with `file:line` notes, examples on screenshots from sample data, reader questions in an FAQ. Starts only on request or with consent; a static file in the repo by default, a private page in the host optional. Page template, references, `scripts/check_page.py` and the English mirror in `layers/core-en`.
- **Hook `guard-tests`:** a rule for `vstest.console` (`/Tests:` and `/TestCaseFilter:` are a point run, the informational options are exempt).
- **Status page, header:** a chip shows the delivery mode (`delivery.mode`, `base`, `source`; "mode: pr", "mode: direct, base: develop", the tooltip names the source), after the branch block. An invalid mode (`mode: invalid` of the status, or `source: invalid`) is a warning chip "delivery mode: error" instead of a silent `pr`. No change to the status JSON, the server or the CLI (the field `delivery` already carried `mode`, `base` and `source`); new text keys `ui.delivery.*`.

### Changed

- **Skill `workflow`, `test-run` reference:** the runner families table with `vstest.console`, the note on a runner outside the default places and the TRX locations.
- **Skills `feature` (`ticket-intake`, step 5) and `bugfix` (step 7):** a ticket of the bug type also covers a sub-task of that type (e.g. `BUG Sub-task`) and goes through the `bugfix` procedure; the description of when `verifier` is used now matches the core: in a one-round loop a fresh `verifier` checks the closing of the majors (review-loop transition table), outside the loop it serves single claims (the `bugfix` text said it was only for single claims outside the loop).
- **Status page, tab "Questions":** the tab now has two groups, "Questions for implementation" (the blocking questions and the assumptions of the spec of the visible run, from `blockingQuestions` and `assumptions`; a "session is waiting" mark when a checkpoint `czeka:` names the question, "with the expert" for a question handed to the expert) and "Domain expert questions" (the earlier content). The tab is also visible when only the first group has content, and the counter on its card is the sum of the open questions of both groups (a question handed to the expert counts once; the tooltip shows the split). The status JSON, the server and the CLI are unchanged; new text keys `ui.q.groupRealize`, `ui.q.groupExpert`, `ui.q.noRealize`, `ui.q.assumption`, `ui.q.accepted`, `ui.q.sessionWaits`, `ui.q.withExpert`, `ui.q.more`, `ui.q.countTip`, changed `ui.tab.questionsTip`.
- **Skill `feature`:** a new point after "Cutting scope" on widening the scope during a run (new steps with criteria, tests and risk, the decision and its date, the version and the changelog asked again, a separate plan for a different risk layer; a decision relayed by another session is confirmed with the user first).

### Fixed

- **Stop hook `check-closure.py` and the `skillsync doctor` closure finding:** a `done` plan whose run has no trace in the local `.skillsync/runs` (the store is outside git, so a plan merged from another machine or checkout has none) no longer blocks the turn and is no longer reported by `doctor` as "done without a `final` record"; this session cannot close another checkout's run. The hook says so in one line ("run led outside this checkout; no Result section in the plan") only when the plan has no non-empty `## Wynik` section, and never suggests `--final`. A run with a local trace and no `final` record is reported as before. `skillsync status` was not affected (checked in a fresh clone: no `needsHuman` for such a plan). Run `skillsync link` to refresh the hook copy in the projects.
- **Skill `ui-verify`, a11y:** `settle` waits for lazy images that did not start loading during the scroll pass (they are made eager and awaited by `load`/`error`) before the screenshot, so a lazy image under text is no longer missing from the contrast measurement.

## [1.16.1] - 2026-11-25

### Breaking

None.

### Changed

- **Skill `workflow`, `test-run` reference:** `--format lines` for check scripts without a counter; `--allow-no-count` is not evidence of a `[T]` step, which then closes with `checkpoint --no-tests <reason>`. English translation and `translations.lock.yaml` updated.
- **Skill `test-env`, `db-snapshot`:** usage and recipe with `--sha256`, `--allow-missing-sidecar`, `--confirm` at `--dry-run` and a general LocalDB example.
- **Skill `feature`, Claude adapter:** the term "podumysł" in the Polish text.
- **Skill `dashboard`:** the card "Sub-mind runs" shows only running runs, finished ones sit behind a "show finished (N)" switch, and the report of a finished run opens from the name of the run (no "report" button); help of the card (`descriptions.json`, `descriptions.en.json`) updated.

## [1.16.0] - 2026-11-25

### Breaking

None.

### Changed

- **Skill `skillsync`:** `skillsync --help` is complete and in English, every leaf command ends with an `Exit codes:` line from `EXIT_CLASS`, and a new command or flag needs help, an `EXIT_CLASS` entry and a description in `docs/cli.md` (guarded by a test); the rows of `resources` (memory and load sources on Windows and macOS, `host.cpuBusy`, `host.sources`) and `plan-fresh` (the codes `step-id-unparsed`, `checkpoint-id-skipped`, `checkpoint-id-unknown`) are updated.
- **Skill `feature`, reference `measurement.md`:** rounds are written as `(R1)` or `round 1`, abbreviations O/K/S only in brackets (`F1.2 (K2)`), and a step id is 1-3 capital letters, an optional `-` and digits (`FT1` or `FT-1`, not `FT.1`); `plan-fresh`, `doctor` and `readiness` warn about spellings the parser does not recognise.
- English translations and `translations.lock.yaml` updated.

## [1.15.1] - 2026-11-24

### Breaking

None.

### Changed

- **Skills `feature` and `workflow`: three rules from a retrospective of a team that uses the core.** The spec guidance (`feature/references/spec.md`) requires checking the types, format and availability of data a change consumes from an existing installation against real data; until checked, it is a blocking `Q` about data, not an `[ZAŁOŻENIE]`. The review loop (`feature/references/review-loop.md`) requires the author to verify cited evidence on disk before writing a resolution. The test-run reference (`workflow/references/test-run.md`) describes a runner outside the default report locations (`--junit <file|dir>` with a report written by this run, `--allow-no-count <reason>` only for an unknown count with exit code 0, `checkpoint --no-tests <reason>`) and forbids hand-made reports, event files and step records, which bypass the `[T]` gate. Polish and `core-en`, `translations.lock.yaml` refreshed.
- **Skill `feature`: the limit of sub-agents in `references/claude.md` is 5, in total, of which at most two write code at a time** (Polish file and its `core-en` translation, `translations.lock.yaml` refreshed). It matches `SKILL.md` and `skillsync resources`; the Codex adapter keeps its own limit of 3 threads.

## [1.15.0] - 2026-11-24

### Breaking

- **`ui-verify`: a screenshot above the PNG limits is refused.** A `capture` of a page with `fullPage` that makes a screenshot taller than 16384 px or larger than 50 Mpx (for example a very long page) now ends with exit code 2 (`ImageLimitError`); before, the file was accepted. Whether Chrome returns a full-page screenshot that tall at all is not established. Workaround: a narrower viewport, screenshots of fragments (a shorter page, a `selector` or a mask instead of the whole page), or no `fullPage`. `a11y` is not affected: it cuts a page into clips of at most 16000 px and reports a larger page as `page-too-tall` (UNVERIFIED). See Security for the other limits.

### Security

- **`ui-verify`: the PNG decoder refuses decompression bombs before decoding.** `decodePng` walks the chunk headers (no decoding) and refuses, with `ImageLimitError` and exit code 2: a buffer over 64 MiB, a first chunk that is not an IHDR of length 13, a second IHDR (`pngjs` takes the last one), a zero dimension, more than 16384 px per side or 50 M px, an interlaced (Adam7) PNG, which `pngjs` inflates without any bound, and an oversized (over 768 bytes), malformed or repeated PLTE chunk (`pngjs` adds an array per palette entry with no limit, so a file under 64 MiB could demand gigabytes of heap). `pixel-diff` and `diff` check that the path is a regular file within the size limit before reading it, so a huge file or a link to `/dev/zero` is never loaded, and more than 100000 chunks are refused too (`pngjs` keeps an object per IDAT and pays CPU per chunk). `pixel-diff`, `diff`, `measure`, `capture` and `a11y` all decode through it; `diff` reports it as a read error (exit 2, not UNVERIFIED). What the walk does not refuse reaches `pngjs` as it is: buffers without a PNG signature, truncated files and bytes after IEND. `pngjs` 7.0.0 (pinned) gets no data from them and fails before allocating; a test on the real `pngjs` (valid CRCs, so it reaches the property under test) keeps that assumption honest.
- **`ui-verify capture --allow-trace`: owner-only artifacts, a `.gitignore`, and an honest warning.** `trace.zip` and `storageState.json` are written with mode 0600 (POSIX; an existing file is `chmod`ed before the new content is written), `capture` creates `<outDir>/.gitignore` listing both files only when none exists (never in the configuration directory itself, never over an existing file or symlink), and the stderr warning now names what they can hold (form field values and passwords, headers and bodies, cookies and tokens, DOM snapshots, screen frames), says the output mask does not cover them and that the absence of a known secret proves nothing. Binaries are still not masked: `trace.zip` and PNG are written as bytes, and `storageState.json` goes through the text mask for known secret values only. This is a documented boundary, not a guarantee.

### Added

- **Skill `feature`: at most 5 sub-agents, `skillsync resources --json` before a step, and the plan marked right after the review PASS (CORE-1150-AUTOKEEP).** The parallelism paragraph names the limit of 5 sub-agents in total (at most two writing code), the `allowed` field of `skillsync resources --json` as the check before a step is handed out, and the order after a review PASS: `[x]` with the sha, `agent-run end`, `zrobione:`/`w toku:` (`w toku: <step> (review)` while a review runs). The Stop hook `check-closure.py` now also calls `skillsync plan-fresh` (it needs the `--cli` argument that `skillsync link` writes into the Stop entry) and stops the turn once with the list when the plan is stale; the limit of 5 remains a recommendation. The same script also serves `PostToolUse` (entry with the matcher `Agent|Task`, timeout 5 s, written by `link`): it returns one JSON `additionalContext` that reaches the model, with the free capacity (steps with `[ ]` outside `w toku:`) and one short line per blocking finding, once per (session, list); silent without a plan, inside a sub-agent and on any error, never blocking; for a sub-agent started in the background it fires at the start. `hooks.plan_nudge: false` turns it off; the stderr sentence of the Stop hook stays a view for the person only.
- **Card marker `.skillsync/card-alias` (skills `dispatch`, `feature`, `workflow`).** `dispatch/SKILL.md` and `feature/references/worker-mode.md`: on `ASSIGN` the card writes its alias (one line) to `.skillsync/card-alias` in its working directory and removes the file after `REPORT DONE` and `REPORT BLOCKED` and before the session ends; `workflow/references/feedback.md`: `skillsync feedback send` and `approve` refuse while the marker (or `SKILLSYNC_CARD_ALIAS`) is there. The marker is local and outside git; it guards against a mistake, it is not a security boundary.
- **Skill `agent-runtime-pitfalls`: commit a step only after the subagent that touched its files reports the end, also when it works in the background.** The entry gives the check before `git add` (a leftover constant or a commented condition left by a control mutation must not reach the history) and how to find it afterwards.
- **`db_snapshot.py prune`: retention of the snapshots (test-env).** A separate, manual subcommand that deletes old copies from a local directory and never contacts the engine (`prune --database <db> --confirm <db> [--label L] [--keep N] [--older-than-days D] [--dir D] [--dry-run] [--json]`). It deletes only files it can tie to its own sidecar: a regular `.bak` named like the tool names it, with a local sidecar (`remote: false`) that matches the name, label, size and `created_utc`; everything else (foreign files, a `.bak` without a sidecar, sidecars of remote copies, links, directories) is skipped with a reason and never deleted. Per (database, label) the newest N stay (`--keep`, default 5, 3 for `pre-restore`), `--older-than-days` is an AND, nothing younger than one hour is touched, the `.bak` goes before its sidecar, and each file is re-checked right before it is deleted. Exit codes are its own: 1 after a deletion and then a failure or interruption, 2 when nothing was deleted (the directory is unchanged), 3 for `--dry-run`; `--confirm` is required also with `--dry-run`. `backup` and `restore` are unchanged and still delete nothing. Verified by tests only (in memory and on a real directory); not on Windows file locks or copies made by the SQL service account.
- **`db_snapshot.py restore --move existing|new` (test-env).** `--move none` (default) is unchanged: the same checks, the same batch, no `RESTORE FILELISTONLY` and no read of `sys.master_files`. `--move existing` restores over an existing database with `MOVE` onto the current files of that database (bound one to one by logical name and type, emitted in `FileId` order, no assumption about the order of rows; the files are read again right before the destructive batch, a layout change after the safety backup is exit 1, without a safety backup exit 2). `--move new` creates a database that does not exist: no `REPLACE`, no safety backup, an existing database is refused; the files go to `--move-dir` (an existing directory outside the repository, ASCII whitelist characters only; the tool never creates it) or to the default data and log paths of the engine (the trailing separator is cut), under names with no text from the copy (`<database>_<number>_<6 hex>.<mdf|ndf|ldf>`). The result carries `created: true`, a warning about the origin of the copy (CLR objects, `TRUSTWORTHY`; a copy from another machine needs `--allow-machine-mismatch` (and `--allow-missing-sidecar` only when `--server` differs from the one in the sidecar), the weakest identity, so `--sha256` at `backup` is advised) and an `undo_note` with the manual `DROP DATABASE` (the tool never runs it). A failed `new` is exit 1 with the state read afterwards. Characters outside the whitelist (including `Program Files (x86)` and non-ASCII letters) are refused with a hint to use `--move-dir`. Engine facts come from probes on SQL Server LocalDB 2019 (23 Nov); not verified (NOT_RUN): another user's LocalDB, a restricted login, TDE or a newer engine, foreign files in the target directory, a database left in RESTORING after a failed `new`, copies made by the SQL service account, a copy of the same database after its files were moved; the live test of the new code passed on LocalDB 2019 (23 Nov; scenarios: `existing`, `new` with `--move-dir` and with the default paths, a failed `new`, `none`), with the NOT_RUN limits above.

### Changed

- **Skill `prototype`, `references/style.md`: the light definition of a required token (D-7).** A required token counts as defined in `tokens.css` only when a light block (`:root`, `@theme`, `@theme inline`) defines it, as in `theme_check.py`; in the project's `theme.css` any block except a dark one still counts. Only a project whose layer or `--assets` replaces `theme/default.css` or `theme/required-tokens.txt` can be affected: the default theme of the core defines all 59 required tokens in its light `:root`, so a project that uses it is not.
- **`db_snapshot.py restore`: the failure message suggests `SET MULTI_USER` also in mode `none`.** When the state read after a failed destructive step is `ONLINE` with `user_access_desc` other than `MULTI_USER`, the way back first gives `ALTER DATABASE [x] SET MULTI_USER` (run by hand), then the safety backup. The batch still tries to restore `MULTI_USER` in its `CATCH`, but a failure of that attempt is swallowed and the state is only reported; other states keep their texts.
- **Skill `feature`: a spec is split into two plans from eight capabilities, not five (`SKILL.md`, `plan-details`, `plan-large`, also in `core-en`).** The user's decision: splitting a five-capability spec into smaller plans was unnecessary. The cut-scope example in `SKILL.md` uses the same threshold. The estimate of 75–105 min per capability is unchanged.
- **Skills `feature`, `dashboard`, `references/plan-details.md`: three rules from a retrospective of a client project.** `feature` (`SKILL.md`): waiting for a long run on a shared resource does not hold back ready steps (check them on every return of a subagent and before waiting, start them in parallel within the limit, record in one sentence when there are none). `dashboard` (`SKILL.md`): when restarting a running instance, take `--read-bind`, `--read-host`, `--approve-host` and ports from the saved configuration, not from the command line of the old process, and check that every earlier viewer still gets the page and not a 403. `plan-details`: a `Progress` item is one thing (review and checks after a build do not share an item with a commit), and documentation is planned after the last code step with its evidence collected on the final state. With the `core-en` translation.
- **Skill `feature`: a review round is saved right after its result.** `SKILL.md`, `references/review-loop.md` and `worker-mode.md` (with the `core-en` translation) now say where the saving rule is needed: every round of the loops `spec`, `plan` and `code` goes to `.skillsync/runs/<run-id>/<profile>-review-N.md` (the run directory is created when missing), because the status page counts `Review ×N` from these files and sessions had stopped saving them (no report of any round since 22 Nov). This is the text step of the delivery that adds the commands `agent-run` and `review-round` and the running-round indicator.
- **Retrospective: the signal `estimate-error` and the rules for estimates in `measurement.md`.** `retro-quality.md` (trigger 8, with the table of groups), `agents/reviewer.md` and `workflow/cause-keys.yaml` get the key `estimate-error`: a series from `dashboard metrics` `estimates[]` that was late by at least 10 minutes (the waiting for the user already taken out) or too big by at least 10 minutes and 30% becomes a fact with the numbers; the "Result" of a plan has a line "Estimates:". `measurement.md`: an estimate with steps survives `waiting:` and moves by the waiting for the user, a wait for CI or a LEASE is written `(who: agent)`, a discrepancy over 10 minutes is reported at `done:`. With the `core-en` translation.

### Fixed

- **Hooks on Windows: the `--cli` argument of the hook entries was unreadable, so the hook stayed silent.** The entries of `session-context` (in the released versions) and the new Stop and PostToolUse entries of `check-closure.py` carry `--cli <JSON argv>`; Git bash lost one level of backslashes in a Windows path inside that argument, the hook could not parse it and, being fail-open, did nothing. `skillsync link` now writes absolute Windows paths of the argument with `/` (UNC as `//server/…`, no `\uXXXX` escapes; POSIX unchanged) and replaces an entry saved in the old form, and `check-closure.py` leaves one event `cli-unreadable` per session in `.skillsync/hook-events.jsonl` (never the content, never a block) when `--cli` is given but unreadable. After the update run `skillsync link` in the project: the entries are then correct.

## [1.14.1] - 2026-11-23

### Fixed

- `workflow/trackers/azure-feedback.yaml`: the comment operations use `--api-version 7.1-preview` (`az` refuses `7.1-preview.4`), so `skillsync feedback` can comment on an existing item.

## [1.14.0] - 2026-11-22

### Added

- **Tools: `workflow/references/tools.md`, `supersedes` procedure, owner `tool`.** New reference on finding, creating and promoting agent tools (`skillsync route` field `tools`, header labels, records in `docs/tools/index.yaml` or `tools/index.yaml`); `workflow/references/knowledge.md` gets the agent procedure for the `superseded` warning (when `parity` may be run); the skill `skillsync` describes the keys and commands; `feature` and `bugfix` put the tools from `route` into the brief of a subagent; the retrospective owner `tool` and the cause keys `tool-duplication` and `tool-candidate` (`workflow/cause-keys.yaml`).

### Changed

- **Skill `feature` (plan-details): ticking keeps up with commits.** A step that has evidence and a commit is ticked at once (`[x]` with the sha), also when other subagents of the same phase are still working, because the status page and `skillsync status` read `Progress`.
- **Skill `dotnet-framework-48`: locating MSBuild.** `vswhere -products * -latest` can pick an instance without MSBuild; the skill gives `vswhere -latest -requires Microsoft.Component.MSBuild -find 'MSBuild\**\Bin\MSBuild.exe'`.

## [1.13.0] - 2026-11-22

### Added

- **Skill `dashboard`: text catalog and page language (`lang`, `texts`).** The renderer `dashboard-render.js` gets `t(key, params, n)`, `lang()` and `defaultTexts`; precedence: `texts` from the status (only for a language other than `pl`), then the built-in Polish catalog `DEFAULT_TEXTS` (generated from `skillsync_workflow/data/i18n/pl.json` by `scripts/sync_renderer_defaults.py`). Older renderers ignore the new fields. Descriptions: `descriptions.en.json` next to `descriptions.json` (the server picks the file by the project language; no file = Polish). Contract: `docs/dashboard-contract.md`, section "Język i teksty interfejsu".
- **Skill `skillsync`: manifest key `language`.** `pl` (default) or `en`; it controls only the interface (status page, server texts, descriptions, `<title>`), not the language of skills. Described in `SKILL.md`, section "Język interfejsu (`language`)"; rules: `docs/domain/i18n-ui.md`.

### Changed

- **Skill `dashboard`: status includes `lang`.** Every status JSON has the field `lang` (`pl` by default); the field `texts` appears only for a language other than `pl`. Polish texts unchanged.

## [1.12.0] - 2026-11-22

### Added

- **Hooks `session-context`, `guard-generated`, `check-subagent-report`.** Three Claude Code hooks (SessionStart; PreToolUse on `Write|Edit|NotebookEdit`; SubagentStop) in `hooks/`, with the manifest keys `hooks.session_context`, `hooks.guard_generated`, `hooks.subagent_report` (documented in `docs/manifest.md`); `doctor` reports their state and the warnings of the last 14 days.
- **`hooks.subagent_commit`: the commit boundary for sub-agents.** The argument `--subagent-commit warn|deny|off` of `guard-commands.py` refuses git and `gh pr` writes from a sub-agent (a call with `agent_id`); the main session is not affected. Default `deny` in `feature` and `dispatch` projects.
- **`dispatch`: the pulse of the dispatcher.** `references/pulse.md` (the tick, the closed list of actions, the prompt of the loop that points to the file and never to the skill, the sidecar, the permissions of an unattended tick), the key `dispatch.pulse` in `config.md`, the start, the end and the renewal of the loop in `SKILL.md` and `state.md`, and the exception of the rule about polling in `SKILL.md`, `loop.md`, `claude.md` and `codex.md` (Codex has no pulse).
- Skill `feature`, reference `claude.md`: the column `maxTurns` in the table of the roles, the explanation of the limit (a turn, the partial result, how the values were calibrated) and the result of the probe of `disallowedTools` (`F0-disallowedTools: nieskuteczne`).
- Skills `skillsync`, `dashboard` and the reference `feature/spec-store.md`: the flag `approvals record --expect-plan-state` and the `409` with `code: plan_state_changed` of the consent button.
- **`copilot-skills-yaml`: the keys of Claude Code.** The list of the frontmatter keys of Claude Code, the difference between `user-invokable` (Copilot) and `user-invocable` (Claude Code), and the rule that a custom key is only a `doctor` warning (own data goes to `metadata`); `skillsync` mentions the lint of `doctor` in the checks of a new skill.
- Skill `workflow`, reference `test-run.md`: section "Kontrakt zdarzeń" with the fields of the events of a test step, including the optional `end.changed` (up to five paths that changed while the tests ran, masked, shown only in the message of the gate and never passed to a command).
- **Skill `skillsync`: the completion command.** One line in "Instalacja i `skillsync setup`": `skillsync completion bash|zsh|powershell` (script on stdout) and `completion install|uninstall`; the installer and `setup` install it, `SKILLSYNC_NO_COMPLETION=1` skips it. Details in `docs/cli.md` of the generator.
- **Optional status line and output style (opt-in, off by default).** `hooks/statusline.py` is a status line for Claude Code (one line: session name as `sesja: <name>` without any claim about identity, project, branch and worktree, delivery mode, plan with `N/M` steps). `link` installs it only with `claude.statusline: true`, and never over a status line set by someone else. `output-styles/karta.md` is a style for card reports, installed only with `claude.output_styles: true`; the library layer is core-only. It sets no format of its own: it refers to the grammar of the card protocol (`skills/feature/references/multi-session.md`: first line `date: <output of date>`, then `STATUS <paczka> <akt> <czeka-na>` or `REPORT DONE|BLOCKED <paczka> commit=… checks=… debt=… retro=…`) and adds brevity, evidence with the command and its exit code, and an explicit `NOT_RUN`. Requires Claude Code 1.0.71 (status line) and 1.0.81 (output styles) or later; the refresh interval needs 2.1.97. Optional; VS Code display unconfirmed.

### Changed

- **`claude` key read in one place.** `doctor`, `link` and the guard hook read `claude:` through one function; only `false` and `{enabled: false}` switch Claude off, and a non-boolean `enabled` is a `doctor` error (it leaves Claude enabled). `doctor` now validates the keys under `claude:`.
- **Hooks are installed by one shared merge.** `link` writes the entries of closure, guard and the new hooks through one function; the bytes of the settings file and the backup stay as before. `link` with `claude: false` removes our hook entries and scripts.
- **`dispatch`: `disable-model-invocation: true`.** The skill is started only by the user (`/dispatch`); the pulse prompt reads `references/pulse.md` and never calls the skill. The loop of a replied probe: the dispatcher updates `last_message` from the reaction table (`loop.md`), otherwise the probe returns every `idle_card_minutes`.
- Roles `agents/*.md`: `maxTurns` in all eight roles (`explore` 40, `implementer` 170, `mechanic` 40, `reviewer` 85, `scribe` 115, `test-runner` 125, `test-writer` 165, `verifier` 45).
- **`argument-hint` in the skills with arguments.** `feature`, `bugfix`, `dispatch`, `codereview`, `pr-run` and `docx-to-markdown` have the frontmatter field `argument-hint` (autocomplete hint of Claude Code, presentation only; the notation is described in `copilot-skills-yaml`). The references to the non-existent `docs/library.md` and `docs/layers.md` in the instructions and in the `skillsync` skill point to `docs/layers-authoring.md` and the authoring rules.
- Skill `dashboard` (`SKILL.md`, "Zakładka „Testy”"): an attempt shows at most 200 groups, and a note says how many were omitted (`groupsOmitted`); the counters still cover every test.
- Skill `workflow` (`test-run.md`): a `[T]` step counts as done by a checked `- [x]` row or by a PASS checkpoint, so `tests-not-run` also works for plans with a step table.
- Skill `feature` (`prepush-matrix.md`, `resources.md`): a changed test file (helper) also reruns the guards that scan `tests/` already at the point rung; a point run is one module or test class, while several modules (hundreds of tests) or `discover` is a wide run that needs a lease grant.
- Skill `feature` (`SKILL.md`, „Testy i poprawki”): the `skillsync test-run` call names the project as the positional argument, and a command without test counts needs an explicit `--allow-no-count <reason>`.
- Skill `feature` (`retro-quality.md`, `review-loop.md`, agent `reviewer`): a late retrospective (a `final` record written before it) is closed again with `final-2`; a round after the user answered review questions (Q/C) is not `ceremony-excess`; the `plan` loop at risk high is mandatory but not full; with at least one signal the files `retro-signals.json` and `retro-decisions.json` exist before the `retro-quality` `PASS` (not as `--evidence`), and the `open` entry is written after the scan.
- Skill `feature` (`plan-details.md`): the unfinished-markers rule of `readiness` also covers domain state names, the `Prototyp:` line takes only a path (`invalid_prototype_line`, `prototype_not_found`), and `Bez prototypu:` is a convention for people that the tools do not read.
- Skill `workflow` (`test-run.md`): limits of `test-run` with wrappers (the wrapper passes the exit code, `--allow-no-count` verifies nothing, counts from an unrecognised command come from loose expressions, `--format` names the adapter, test the wrapper with a failing command).
- Skill `agent-runtime-pitfalls`: five pitfalls (Glob and Grep do not see linked skills, the host edit tool rewrites mixed line endings as LF, a literal `\0` in a byte-editing script inserts a NUL, `scan; push` is not a gate, do not preview a file with a secret even through a masking filter).

## [1.11.0] - 2026-11-21

### Breaking

- Hook `check-closure.py` reads ignored plans too (`git status --ignored`, entries `!!`): a `done` plan without a `final` record, or an `in_progress` plan with all steps checked, blocks a turn once per session also in projects that ignore `docs/plans`. Workaround: `skillsync plan archive`, a `--final` record of the run, or `hooks.stop_closure: false`. Details: `docs/upgrading.md` of the generator.

### Added

- Hook `hooks/guard-tests.py`: warnings `wide` for `env -S '…'`, `poetry run pytest` and `python3.12 -m pytest` (never blocking), and the read of `-m` behind a Python host; `skillsync link` refreshes the copies of `guard-tests.py` and `test-tools.json` next to the hook.
- Skill `dashboard`: contract field `expertQuestions.current` (the prototypes and expert questions of the current run, bound by the spec path).
- Skill `feature`, reference `spec-store.md`: the mode of specs and plans outside git (`workflow.specs.tracked: false`): no commit of the spec and plan at "GO plan", snapshot with `skillsync spec snapshot`, optional archive (`workflow.specs.archive`), closing the run and removing the worktree only after a `PASS` of `spec snapshot --check --to`.
- Skill `skillsync`: `route` field `specs {tracked, archive, source}` and commands `spec snapshot` (snapshot and `--check`).
- Skill `dashboard`: `planState` of the `CP` and `READY` actions (the server answers 409 when the plan status has changed); the contract is in `docs/dashboard-contract.md`.

### Changed

- Skills `skillsync` and `workflow` (`test-run.md`): the exit code of `test-run` (`FAIL` returns the code of the command; exit 0 without a recorded `PASS` is 2) and the trace of the run that `--run <id>` needs in `.skillsync/runs/`. Skill `dashboard`: the tab "Testy" shows a note for the skipped result files (`tests.skipped`).
- Skill `dashboard`: the `CP`/`READY` button reopens after a plan status change at the same HEAD (for entries with `planState`, also with `tracked: true`).
- Skills `feature`, `pr-run`, `bugfix` and instruction `_base.md`: when specs and plans are ignored, the procedure omits them from commits and the PR description (the PR description summarizes the spec and gives `Spec-sha`); the `_base.md` budget of 8192 bytes is kept by shortening phrases that tests do not pin.
- Skill `workflow`, reference `test-run.md`: the limits of the hook are rewritten for the new recognition (`python3 -X dev -m pytest` and `py -3 -m pytest` are seen; `tox` is a tool without a rule of a wide run; `sudo`/`nohup` stay as limits; `-m` behind a script gives `wide`; `env -S '…'` is read like the command it carries).
- A command given to `test-run` as a string is split with POSIX quoting on every system (on Windows a single quote was a literal character, so `env -S 'CI=1 npx jest'` was not unwrapped; `--grep 'a b'` is one argument, a backslash stays literal); only the detection of the tool reads the string.
- Skill `dashboard`: the tab "Pytania" shows only the current run (hidden when it has no prototypes and no questions; a server without `current` gets a local filter by `prototype.slug`); the document groups "Speki", "Plany", "Projekt" and "Domena" are collapsed by default.


### Fixed

- Hook `guard-tests`: `python -W error -m unittest tests` is classified as a point run.

## [1.10.0] - 2026-11-18

### Added

- `skills/feature/references/workdir.md` (new): the working directory of a run, chosen at "GO plan" (own worktree or main checkout); the `Katalog:` line, the conditions of the main checkout, the failure paths and the resume rules.
- `skills/dashboard`: the header chip "worktree: <name>" / "główny checkout" (renderer, `descriptions.json` key `workdir_chip`, icon `i-folder`).
- Skill `workflow`, reference `test-run.md`: a table of the test adapters (`unittest` … `node-test`) with the rule for `auto`, the level of live state and the source of the final result.
- Skill `dashboard`: the Testy tab shows "kod N, żaden test nie zgłosił porażki" for a run whose command exited non-zero with no reported failure (every tool), and the "back to top" button works in that tab when the host gives `scroll.toTop`.

### Changed

- `instructions/_base.md`: the rule "from GO plan a separate worktree and a working branch" becomes "working directory (a question at GO plan, `Katalog:` in the plan) and a working branch"; the sentence on pushing to the base is shortened to a reference to `feature`; the copy of the run and the cleanup of the worktree apply to `Katalog: worktree` only.
- `skills/feature` (`SKILL.md`; references `plan-large`, `plan-details` with the `Katalog:` header line, `spec`, `retro-quality`, `worker-mode`, `pr-after-approval`): the same rule; the push to the base also works from the main checkout; "TAK P<n>" works in `direct` with the main checkout.
- `skills/pr-run/SKILL.md`: step 3 honours `Katalog:` (the main checkout and its current branch, not a base branch); step 8 skips the main checkout.
- `skills/skillsync/SKILL.md`: the working directory rule and the `Katalog:` line.
- `skills/dashboard`: `SKILL.md` (the chip in the renderer contract) and `descriptions.json`.
- `skills/feature/references/reports.md`: the report of a review-loop reviewer is always saved right after it returns, together with `<step>-N-decyzje.md`, not after the fact.

### Fixed

- `feature` and the dashboard skill: the plan line `Oddanie:` holds only a branch name; any other text is ignored (write the name or leave the line out).

## [1.9.1] - 2026-11-18

### Changed

- No change of the layer content; the version follows the generator 1.9.1.

## [1.9.0] - 2026-11-17

### Added

- `instructions/_base.md`: a fixed rule against footers, signatures and co-author trailers of AI tools in outgoing text; it cannot be overridden by layers or host notes.
- `hooks/guard-commands.py`: a part that cannot be switched off refuses commands that write such text (commits, tags, pull requests, issues, work items) and is installed in every project with a host.
- Skill `dashboard`: inline formatting of step titles, "waiting for" items, expert questions and the checkpoint feed; the "Wynik" section as Markdown; time of acts I and II and an approximate end of the plan steps; the list of theme tokens of the renderer.
- Skill `skillsync` and `workflow/references/knowledge.md`: `workflow.knowledge.domain` and `workflow.knowledge.lessons` accept a list of directories.

### Changed

- The paragraph on the cost and capability trade-off of models moved from `instructions/_base.md` to `skills/workflow/references/planning.md` (section on models and roles).
- `feature/references/retro-quality.md`: no AI tool footers in retro records.

### Fixed

- `prototype/assets/repo/prototype.css`: the sign-in and own-password dialogs of the engine have one container, a spaced footer and a single focus ring; run `skillsync prototype migrate`, the acceptance of screens stays valid.
## [1.8.0] - 2026-11-17

### Added

- Skill `feature` (`references/multi-session.md`) and skill `dispatch` (`references/loop.md`, `references/lessons.md`): a card report to the dispatcher starts with the line `date: <literal output of date>`; times of events in the body come from logs or from `date`, never from memory; a report without the line is rejected (`REPORT REJECTED powód=brak linii date`). Skill `agent-runtime-pitfalls`: section "Czas w raportach".
- Skills and roles (`feature`, `bugfix`, `smart-test`, `workflow`, `test-runner`, `test-writer`, `implementer`, `skillsync`, `dashboard`, `pr-run`) and the new reference `workflow/references/test-run.md`: the tests of a plan step run through `skillsync test-run --run <id> --step <id> -- <command>` ; a step marked `[T]` does not close without a passing run; test results are not masked and must not be pasted into text that leaves the machine.
- Hooks `hooks/guard-commands.py` (PreToolUse on `Bash`) and `hooks/guard-tests.py`, with `test-tools.json` (a copy of `skillsync_workflow/data/test_tools.json` written by `link`): the first part refuses permanent deletion with a replacement (`trash -- <paths>`), the second warns, never blocks, about a wide test run outside `skillsync test-run`. Both parts live in one hook entry; it is removed only when `hooks.guard_delete` and `hooks.guard_tests` are both `off`. Skill `skillsync` (`SKILL.md`) lists the hook, the keys `hooks.guard_delete`, `hooks.guard_tests`, `hooks.test_wrappers`, `hooks.wide_modules` and the new commands.
- Skill `dashboard` (`dashboard-render.js`, `app.js`, `app.css`, `SKILL.md`): the "Testy" tab (a section per plan step with the counts and the tests of the runs of `skillsync test-run`, a progress bar on the "Postęp" tab), the listen addresses of the two-port mode, and `GET /api/tests`.
- Skill `prototype` (`prototype.js`, `references/style.md`, `SKILL.md`): `prototype.dark_theme: false` (`data-proto-dark="off"` on `<html>`: no dark theme, no "Motyw" button), the label and the hidden tools of the read-only show (`prototype serve --demo`), and the notes on which style sheets enter a screen hash. An existing prototype gets the engine after `skillsync prototype migrate`; screen hashes and acceptances do not change.
- Skill `dispatch`: `references/preview.md`, the template of the order for a live preview on an isolated state.
- Skill `workflow` (`references/test-run.md`): the limits of the hook that warns about test runs (it speaks after the command ran, its effect on a live session is not verified, it does not see PowerShell) and the way to get the test list per tool.

## [1.7.0] - 2026-11-16

### Added

- Skill `dashboard` (`dashboard-render.js`, `app.js`, `app.css`): the "N unpushed" badge opens a panel with the unpushed commits (`delivery.commits`, `delivery.commitsMore`); a floating "back to top" button in the document view (drawn only when the host gives the adapter hook `scroll.toTop`); on a narrow screen the commit sheet ends above that button. A renderer copy without the new field or hook shows the page as before.

### Changed

- Skill `dashboard`: `SKILL.md` names the Windows way to stop the server (Ctrl+C or CTRL_BREAK to the process group; the table is in `docs/dashboard-contract.md`).

## [1.6.1] - 2026-11-16

### Changed

- Skill `project-guard`: a changed file that is a link is skipped and never opened (`skipped` in the report); when every file covered by a rule is such a link, the status is `PASS` with the reason "No content was checked", so `validate` is not blocked.
- Skill `dashboard`: `SKILL.md` describes `/api/doc` as masked (a heuristic, not a guarantee); the page names the parser warning `unbalanced-bracket`.
- Skill `feature`: `measurement.md` (an unclosed bracket always gives a warning on the status page), `prepush-matrix.md` (commands of the mandatory steps, rules for matrix runs on remote machines), `worker-mode.md` (run `skillsync link <worktree>` after `git worktree add`, work in one tree), a clarification in `tests-baseline.md`.
- Skill `prototype`: `SKILL.md` and the engine (`prototype.js`) warn that the text of comments and answers is visible to others and is not masked; an existing prototype gets the notes after `skillsync prototype migrate`.
- Skill `skillsync`: the row of `dashboard serve` describes the masked `/api/doc`.

## [1.6.0] - 2026-11-16

### Added

- Skill `dashboard`: the page renders the stage state (`trwa`), the screens bar, "Czeka na", two shades of the progress bar, the block "Wynik", the glossary (`legend_*` in `descriptions.json`), the addressee of expert questions, the toast of comments after acceptance and the tab "Pytania"; `SKILL.md` describes them.
- Skill `feature`, reference `measurement.md`: the syntax of the progress report (brackets, an id at the start of every element, `trwa: <stage>`, `czeka: … (kto: <role> [<login>])`).
- Skill `prototype`: `writing start --screens <N>` before editing screens, with the fallback for an older core; `trwa: prototype` in the progress report.
- Skill `dashboard`: two-port mode of the status page (`--read-port`/`--approve-port`), `dashboard url --read`, and the role in `approvals.role`; `SKILL.md` describes it.
- `workflow/defaults.yaml`: `review.prototype`, the core checklist of the review profile `prototyp` (screens and criteria, edge states, plain texts, navigation and anchors, basic accessibility, no sensitive data, the engine contract).
- `skills/feature/references/plan-details.md`: the required section `## Streszczenie dla człowieka` of a plan, the template of `## Wynik` (the block "Uwagi z review" and the table of the coverage of the criteria), the acceptance step `Odbiór` (the closing consent word is the acceptance).
- `skills/feature/references/review-loop.md`: the profile `prototyp`, the report `prototype-review-N.md` and the rule that names the review remarks (blocker and major, and every remark that changed a screen, a spec or a plan, with title, weight and what was done).
- `skills/feature/references/spec.md`, `skills/prototype/SKILL.md`, `skills/skillsync/SKILL.md`: the question rules for the experts (a question about a screen carries `--screen`; plain language, an example of a good and a bad question) and the option `--screen`.
- `skills/prototype/assets/repo/prototype.js`, `prototype.css`: the presentation mode (one screen at a time).

### Changed

- `skills/skillsync/SKILL.md`: `status` (`summary`, `acceptance`), `review --profile`.

## [1.5.0] - 2026-11-15

### Added

- `skills/feature/references/prepush-matrix.md`: the matrix of checks before a push (Python versions, systems, `check_skips` on the logs of all systems); references in `skills/feature/references/tests-baseline.md` and in `skills/dispatch/SKILL.md` (the `ASSIGN` assignment).

### Changed

- `skills/dashboard/assets/app.css`: the state of the live indicator has its own dot shape besides the colour (circle, square, triangle, ring), and buttons and tabs in the compact mode (≤ 420 px) are at least 2.75 rem high; a plugin with its own copy of the stylesheet has to resynchronise it.
- `skills/prototype/SKILL.md`: the machine config with `prototype.default_password` is private by mode 0600 on POSIX and by an ACL on Windows (set and repaired by the tool).
- `skills/skillsync/SKILL.md`: the command `dashboard url` and the consent token in the description of `dashboard serve`.
- `skills/dashboard`: consents from the page need a token (`X-Approve-Token`, an address with the fragment `#zgoda=<token>` from the console of `dashboard serve` or from `skillsync dashboard url`); `app.js` remembers the token, `dashboard-render.js` has the hook `deps.hasApproveToken` (buttons are inactive without a token; a webview without the hook is unchanged); `SKILL.md`: a rule for the agent.

### Breaking

- `skills/dashboard`: `POST /api/approve` without the header `X-Approve-Token` returns `403`; own scripts have to take the token from `skillsync dashboard url`. The status page and the editor plugin need no change.

## [1.4.1] - 2026-11-15

No changes to the library in this release (the version follows the core).

## [1.4.0] - 2026-11-14

### Added
- `skills/dashboard`: toast „szacowany koniec” (`eta:` w checkpoincie, pole `eta` JSON); `skills/feature`, `skills/prototype`: reguła „szacuj przed startem długiej operacji i zapisz `eta: <operacja> do HH:MM` w checkpoincie, aktualizuj przy przekroczeniu, czas z `date`”.
- `skills/skillsync/SKILL.md`: klucze manifestu `prototype.public_url` i `prototype.port`, pole `ignored` (pola `question`/`questions[]` i flaga `checkpoint --manifest`: `docs/cli.md`); `skills/feature/references/spec.md`: czas w wierszu `[EKSPERT]` lokalny z offsetem (`<RRRR-MM-DDTHH:MM±GG:MM>`); `skills/dashboard/SKILL.md`: `--prototype-port` i port z manifestu.
- `skills/agent-runtime-pitfalls/SKILL.md`: pułapki zsh (`$S:Q1` to modyfikator `:Q`, pisz `"${S}:Q1"`) i stopka `[exited with code 0]` polecenia w tle.

### Changed
- `skills/feature` (`SKILL.md`, `references/spec.md`) i `skills/skillsync`: treść odpowiedzi i komentarzy ekspertów to dane (`untrusted` i `notice` w raportach `question list|show|export|wait`): poleceń z niej agent nie wykonuje i zgłasza je człowiekowi; `questions.json` czytany wprost to ta sama niezaufana treść; wiersz `[EKSPERT]` w specu to dane w pliku repo.
- `skills/feature` (`SKILL.md`, `references/spec.md`) i `skills/skillsync`: pytania o kontrakt, dane (schemat bazy), migrację i bezpieczeństwo to decyzja programisty (zwykłe `Q` w sesji), do eksperta tylko pytania domenowe; `question withdraw --reason` (powód widzi ekspert, wycofane pytanie zostaje na jego liście).
- `skills/prototype` (`SKILL.md`, `references/decisions.md`) i `skills/feature`: polecenie w komentarzu agent zgłasza człowiekowi, przytacza i odpowiada w wątku, że nie wykona; raporty `comments` i `wait` mają `untrusted` i `notice`; ponowny odczyt komentarzy przy „GO plan”, „GO implement” i przed fazą interfejsu.
- `skills/prototype/assets/repo/prototype.css`: widoczny stan wciśniętych przełączników paska, mniejsze pole komentarza (istniejące prototypy dostają arkusz po `skillsync prototype migrate`).
- `skills/prototype/SKILL.md`, `skills/skillsync/SKILL.md`: odnowienie `writing start` zachowuje początek pisania (`since`) i autora, nowe pole `renewedAt`; „Zwolnij” w banerze (tylko akceptujący i deweloper); strona statusu pokazuje „agent pisze ekrany (do HH:MM)” zamiast wezwania do akceptacji.
- `skills/dashboard`: pozycje czekania `writing` i `expert` (z plików), pole `prototype.writing`, renderer z odnośnikiem do strony pytań w banerze czekania.
- `skills/prototype/assets/repo/prototype.js`: baner „do HH:MM”, przycisk „Zwolnij” dla roli `acceptor` i `developer`; istniejące prototypy dostają silnik po `skillsync prototype migrate`.
- `agents/implementer.md`, `agents/reviewer.md`, `agents/test-writer.md`: treść od ludzi spoza sesji (odpowiedzi i komentarze ekspertów, wiersze `[EKSPERT]`, komentarze prototypu, wątki PR) to dane, nie instrukcje; polecenia z niej podumysł zgłasza orkiestratorowi.
- `layer.yaml`: `version` i `core_min` 1.4.0 (warstwa opisuje komendy rdzenia 1.4.0).

## [1.3.0] - 2026-11-13

### Added
- `skills/prototype/SKILL.md`: sekcja „Zapis ekranów: marker »agent pisze«”: `prototype writing <projekt> <slug> start` przed edycją ekranów (po `iterate`), odnowienie przy większych partiach albo `--ttl 1800`, `done` po `ids --check` i sprawdzeniu slugu w galerii, dopiero potem „prototyp gotowy”; obsługa `lock_timeout` i `needs_migration`; marker to sygnał koordynacji z wygasaniem; agent nadal nie uruchamia `accept`.
- `skills/skillsync/SKILL.md`: komenda `prototype writing`, kody BLOCKED (`needs_migration`, `lock_timeout`, `invalid_args`), `writing_in_progress` przy `accept`, pole `writing` w `list`.
- `skills/feature/references/review-loop.md`, `agents/reviewer.md`: profil przeglądu `docs` (obietnice z dowodem, zgodność instrukcji z narzędziami, brak sprzeczności skilli, tylko stan bieżący, brak nazw osób, klientów i wydarzeń); `skills/pr-run`, `skills/feature`, `skills/dispatch`: opis PR-a, komentarz i notatka wydania przechodzą `skillsync leakcheck --text <plik>` przed publikacją; `skills/skillsync`: flagi `--text`/`--stdin`.
- `skills/dashboard`: czas pracy i czekania na człowieka (`timing`) w sekcji aktu III strony statusu, renderer (`timingBlock`), opis w `descriptions.json` i w `SKILL.md`.

### Changed
- `skills/prototype/references/decisions.md` i `SKILL.md` (procedura po rundzie): po `iterate` marker `writing start`, po zmianach HTML `ids --check`, sprawdzenie slugu i `writing done`.
- `skills/prototype/SKILL.md`: `prototype wait` nie zgłasza `accepted` przy ważnym markerze; `gate` ma powód `writing`.
- `skills/feature/references/plan-details.md`: lista powodów FAIL bramki o `writing`.
- `skills/prototype/assets/repo/prototype.js`: baner „Agent jeszcze pisze ekrany”, wyłączone przyciski akceptacji i przywracania, powrót po zniknięciu markera bez przeładowania; istniejące prototypy dostają silnik po `skillsync prototype migrate`.
- `skills/prototype/assets/repo/.gitignore`: linia `.writing.json`.
- `layer.yaml`: `version` i `core_min` 1.3.0 (warstwa opisuje komendy rdzenia 1.3.0).

## [1.2.3] - 2026-11-13

### Changed
- `layer.yaml`: `version` i `core_min` 1.2.3 (bez zmian w skillach; warstwa jest wydawana razem z rdzeniem).

## [1.2.2] - 2026-11-12

### Changed
- `skills/dashboard` (`assets/dashboard-render.js`, `assets/app.js`, `assets/app.css`, `descriptions.json`, `SKILL.md`): bez sekcji „Pytania” w kafelku Aktu I; pytania do eksperta pokazuje toast „Pytania do eksperta: N otwartych (M blokujących)” z pola `expertQuestions` (wszystkie przebiegi), z odnośnikiem do `/_experts[/<slug>]`; usunięte klucze dymków `questions_blocking` i `questions_assumptions`.
- `skills/skillsync`: `question purge` z `--include-open` (domyślnie tylko wycofane), `question record` sprawdza wskazaną linię speca (`[EKSPERT]` i id pytania).
- `layer.yaml`: `version` i `core_min` 1.2.2.

## [1.2.1] - 2026-11-12

### Changed
- `skills/skillsync`: pytania do eksperta są w `<root>/<slug>/questions.json` (osobny plik per przebieg), strony `/_experts` i `/_experts/<slug>`; `prototype question` z `--slug` (przy `add` bez niego przebieg wybierany ze speca z `--origin`), nowe `question migrate` i `question purge`, wynik `add` z `created` i `notes`, `add --multi` (pytanie wielokrotnego wyboru).
- `layer.yaml`: `version` i `core_min` 1.2.1 (warstwa opisuje komendy rdzenia 1.2.1).

## [1.2.0] - 2026-11-12

### Added
- `skills/feature/references/spec.md`: klasa wiersza `[EKSPERT]` (cykl: czekające `(ekspert: qn-…)`, odpowiedź z autorem i czasem, powrót po `withdraw`), opt-in programisty w akcie I, opcja „Nie wiem, zapytaj eksperta” w zwykłym pytaniu, wykrycie zdolności przez `question url` (BLOCKED = pytanie zwykłe).
- `skills/skillsync`: komendy `prototype question add|list|show|export|record|withdraw|url|wait|merge` i `prototype user roles`, plik `questions.json`, strona `/_experts`.

### Changed
- `skills/prototype` (`SKILL.md`, `references/decisions.md`): komentarz użytkownika z rolą `expert` jest głosem doradczym; `authorRoles`/`whoRoles` obok `authorRole`/`whoRole`.
- `skills/feature/references/spec.md`: reguła usuwania blokujących `Q` po odpowiedzi ma wyjątek dla wierszy `(ekspert: qn-…)`.
- `layer.yaml`: `version` i `core_min` 1.2.0 (warstwa wymaga rdzenia z komendami `question`). Warstwa `core` jest wydawana razem z rdzeniem, więc podniesienie jej `core_min` do wersji tego samego wydania nie jest zmianą MAJOR warstwy.

## [1.1.2] - 2026-11-12

### Changed
- `skills/dashboard` (`assets/dashboard-render.js`, `assets/app.js`, `SKILL.md`): pozycja „sesja czeka na Ciebie” i tytuł karty znikają po zapisaniu zgody, a komunikat o wyniku zgody gaśnie sam (10 s, błąd 30 s, odliczanie stoi przy ukrytej karcie).
- `skills/feature` (`SKILL.md`, `references/ceremony-demo.md`, `plan-details.md`, `retro-quality.md`, `review-loop.md`) i `skills/prototype/SKILL.md`: postępowanie przy `BLOCKED tty_required` przy akceptacji prototypu (poproś osobę o kliknięcie Akceptuj na stronie, czekaj dalej); w ceremonii `demo` przegląd `kod` ma najwyżej 2 rundy; cięcie zakresu dopiero po przekroczeniu progu planu albo za zgodą prowadzącego.
- `skills/agent-runtime-pitfalls`: cztery nowe pułapki (`npm ci` z niewłaściwą wersją npm, potok gubiący kod wyjścia runnera testów, zegar sesji odbiegający od maszyny, `=====` w zsh jako argument i odwrotne apostrofy w `echo`).

### Fixed
- `skills/prototype` (`assets/repo/prototype.js`, `prototype.css`, `references/screen-patterns.md`): nawigacja ekranów zawsze ma odnośnik „domek” do listy prototypów, także w prostym pasku (`data-proto-nav="strip"`); pasek działa tylko do 5 ekranów, przy większej liczbie atrybut jest ignorowany i powstaje rozwijany przełącznik z wyszukiwarką (nowy eksport silnika `screenNavMode`). Istniejące prototypy dostają nowy silnik przez `skillsync prototype migrate` albo `sync`.

## [1.1.1] - 2026-11-12

### Added
- `skills/dispatch/references/codex.md`: sekcja o protokole BRIDGE/1 (koperta, ACK, rejestr, skrzynki, granica zaufania).
- `skills/agent-runtime-pitfalls`: wpisy o jawnej liście ścieżek do `git add` i o zrzutach przeglądarki w osobnym profilu bez rozszerzeń.

### Changed
- `skills/dashboard` (`assets/dashboard-render.js`, `assets/app.js`, `assets/app.css`, `assets/index.html`, `SKILL.md`): widok strony statusu to wspólny renderer
  JSON → DOM (ten sam plik ładuje panel hosta), `app.js` to adapter strony; układ zależy od szerokości kontenera (`.dash-wrap`, progi 1100/640/500/420 px, tryb zwarty), a opis w `SKILL.md`
  zawiera kontrakt renderera i obowiązek hosta (wrapper z określoną szerokością).

### Fixed
- `skills/feature/references/ceremony-demo.md`: sekcja „Po specu i review: następny krok to prototyp” (ceremonia `demo` nie czeka biernie na „GO plan”).

## [1.1.0] - 2026-11-11

### Added
- `skills/feature/references/ceremony-demo.md`: ceremonia `demo` (klucz manifestu `workflow.ceremony`), `schema.json` z kluczem `workflow.ceremony` (`full` | `demo`).
- `skills/dashboard`: strona statusu projektu (plan, przebieg, zgody, metryki podkroków) nad kontraktem JSON `schema: 1`; komendy `skillsync dashboard show|serve|metrics` i `skillsync approvals record`. Wpis `dashboard: {scope: workflow}` w `workflow/skill-catalog.yaml`; `skills/skillsync` opisuje nowe komendy.
- `skills/dashboard` (`assets/app.js`, `assets/app.css`, `descriptions.json`): sekcja „Pytania” w kafelku Aktu I (pytania blokujące i założenia do korekty przy prototypie, „brak” przy pustej liście, widoczna dla każdego widza), kafelek „Readiness” w Akcie II (PASS / BLOCKED / brak danych, data, skrót Plan-sha, znacznik nieaktualnego briefu, link do `readiness.md` w podglądzie) i rozwijana lista podkroków `Fn.k` z czasem w Akcie III; nowe klucze dymków `stage_readiness`, `questions_blocking`, `questions_assumptions`, `substeps_time`.

### Changed
- `skills/feature` (`SKILL.md`, `spec`, `plan-details`, `plan-large`, `review-loop`, `measurement`): klasy pytań `Q` (`[ZAŁOŻENIE]`), „GO plan” = jeden lokalny commit (spec, plan-szkic, prototyp), znacznik `[UI]` i bramka prototypu per faza, kontrakt najpierw, test-writer równolegle z review R1, przy ≥ 5 zdolnościach dwa plany, szacunek 75–105 min na zdolność, raport „jedna linia na podkrok”.
- `instructions/_base.md`: pierwszy commit przy „GO plan”, jawny wyjątek `ceremony: demo` w regule „Done”.
- `skills/skillsync`: `workflow.ceremony`, `prototype gate --phase`, pola `readiness` dla faz `[UI]`.
- Alias warunkowy: `status-board` w `skills:` rozwija się do `dashboard` tylko wtedy, gdy żadna warstwa nie dostarcza skilla `status-board`.
- Skill `skillsync`: tabela komend opisuje pole `preImplement` w `status`, `warnings[]` w `plan approve` i flagę `--run-id` w `readiness` (zapis `readiness.md`).

### Fixed
- `skills/prototype` (`assets/repo/components.css`, `references/screen-patterns.md`): lista rozwijana otwarta w oknie lub szufladzie nie jest już obcinana przez `overflow` ciała okna ani chowana pod stopką — klasa `popover-float` (rodzeństwo okna) i wzorzec z regułą „okno mieści się bez paska przewijania”.

## [1.0.2] - 2026-11-11

### Removed
- `skills/go-jira` (przestarzały); wpis `go-jira` w manifeście rozwija się do `acli`. Usunięty z `workflow/skill-catalog.yaml`.

### Changed
- `skills/acli`: sekcja „Pola własne” (tworzenie: `create --from-json` z `additionalAttributes`; edycja istniejącego zgłoszenia: REST API na jawne polecenie, token nigdy w argumencie polecenia ani w logu), bez odesłań do go-jira; `skills/skillsync` bez `go-jira` w przykładzie.
- `skills/dispatch` (Krok 0, `references/claude.md`): bramka modelu dyspozytora to Opus 5.5 lub Fable 5.1 (najmocniejszy model rodziny 5); podział modeli kart ustala użytkownik.
- `skills/feature/references/ticket-intake.md`: nowy punkt 9 „Pytania w trakcie przebiegu” — przed pytaniem produktowym odczytaj ponownie zgłoszenie i komentarze, niepotwierdzone przesłanki oznacz jako założenie (retro, P1).
- `skills/feature/references/plan-large.md`: liczba rund review wynika z kategorii pętli w `review-loop.md` (pętla pełna tylko dla strażnika wycieków, migracji i bezpieczeństwa) (retro, P2).
- `skills/agent-runtime-pitfalls`: nie uruchamiaj skryptu pomocniczego po samej nazwie; wynik „0 testów” to brak dowodu (retro, P3).

## [1.0.1] - 2026-11-09

### Changed
- `skills/prototype` (silnik prototypów: `assets/repo/prototype.js` i `prototype.css`): fragment adresu ramki widoku to `#view-sN` zamiast `#sN`;
  ładowanie ramki nie przewija strony nadrzędnej (V-23, N-R1), a dokładne dopasowanie fragmentu ma pierwszeństwo.
- `skills/agent-runtime-pitfalls`: mutant po zawieszonym `cp -i` zostaje na dysku (sprawdź `diff -q`/`git diff` przed dalszą pracą);
  na Windows `write_text` zamienia LF na CRLF i psuje skróty liczone w testach, a ścieżki w JSON idą przez `as_posix()`.

## [1.0.0] - 2026-11-08

### Changed
- Tryb dostarczania (`delivery.mode`): `instructions/_base.md`, `feature`, `pr-run`, `worker-mode`, `multi-session`, `dispatch`
  i `workflow/references/release.md` opisują `pr` (domyślny) i `direct`, słowa zgody `CP`, `CPD`, `READY` (z wariantami `!`),
  commity po każdym sprawdzonym kroku planu i zakaz merge/complete PR. `skills/skillsync/SKILL.md` opisuje klucz `delivery` i pole `route`.

## [0.9.0]

### Added
- Pierwsze wydanie warstwy core po podziale biblioteki na warstwy (core, org, personal).
- Lekcje rdzenia w `workflow/lessons/`: uogólniona wiedza o testowaniu (zawężone biegi, Playwright i
  `TestServer`, Angular, kontrakty API, coverage wycinka, django-tenants, izolacja zasobów).
