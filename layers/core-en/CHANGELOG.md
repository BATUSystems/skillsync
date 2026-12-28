# Changelog

## [Unreleased]

### Changed

- Translation of `instructions/BATUSystems-Skillsync.md`: `py_compile` covers `skillsync_workflow/dashboard/*.py` (CORE-2110-M3).
- Translations of `skills/feature/references/retro-quality.md` (proposals for a file above its size budget do not grow it net,
  `target_bytes`) and `skills/skillsync/SKILL.md` (size limits, `budgets` in `layer.yaml`). Layer authors: `skillsync layers check --json`,
  field `budgets`.
- Translation of `skills/skillsync/SKILL.md`: `--manifest FILE` in `plan approve|archive|unarchive|abandon` and `spec approve` (CORE-2120-SPEC-APPROVE-MANIFEST).

### Added

- The layer itself (CORE-1130-I18N). Translated files are listed in `translations.lock.yaml`.
