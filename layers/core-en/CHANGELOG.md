# Changelog

## [Unreleased]

### Changed

- Translation of `skills/feature/references/workdir.md`: on Windows, with the Cockpit running, `git worktree remove` may refuse once; repeat the same command, without `--force` (CORE-2130).
- Translation of `instructions/BATUSystems-Skillsync.md`: the two places of the skill expansion rules point to `skillsync_workflow/projectcfg.py:expand_skills` (CORE-2120-M4).
- Translation of `instructions/BATUSystems-Skillsync.md`: `py_compile` covers `skillsync_workflow/dashboard/*.py` (CORE-2110-M3).
- Translations of `skills/feature/references/retro-quality.md` (proposals for a file above its size budget do not grow it net,
  `target_bytes`) and `skills/skillsync/SKILL.md` (size limits, `budgets` in `layer.yaml`). Layer authors: `skillsync layers check --json`,
  field `budgets`.
- Skills and roles: `smart-test`, `workflow/references/test-run.md`, `workflow/references/configuration.md`, `skillsync`; agents `test-runner` and `implementer` run the `[T]` step through `test-run --selected` (CORE-2120-TESTSCOPE).
- Local manifests: `workflow.testing` and `workflow.validation` in a local manifest replace the core lists (`workflow.testing`: `rules`, `wide_paths`; `workflow.validation`: `checks`); the `selector` map stays; only in checkouts of the skillsync repository, whose core settings configure the selector, remove both keys after the upgrade; other projects keep them, because there they are the project's own lists.
- Core project settings: the test selector is configured, and the `skillsync-unit` check has a timeout of 19500 s (was 180 s).
- Translation of `skills/skillsync/SKILL.md`: `--manifest FILE` in the `plan approve|archive|unarchive|abandon` row (CORE-2120-SPEC-APPROVE-MANIFEST).

### Added

- The layer itself (CORE-1130-I18N). Translated files are listed in `translations.lock.yaml`.
- The test selector of the owner of a change: `workflow.testing.selector` in `smart-test --run` and `test-run --selected` (with `--base` and `--layer`), a failure runs the check in full with a reason. `scripts/merge_modules.py --scope owner` (CORE-2120-TESTSCOPE).
