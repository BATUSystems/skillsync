# Release plan and progress per release

Read when creating and changing `docs/releases.md`, when assigning a package to a release and before writing `released`.

## Release and file

A release is a named version of the project that gathers **slices** of zero or more milestones; a milestone may belong to several releases.
One file `docs/releases.md` (kept by the coordinating session, in a dispatch in `dispatch.owned_files`):

- for every release a heading `## Release <version>` (the version starts with a digit or `v` and a digit, without spaces
  and without text after the version), a line `Status: planned | released | cancelled`, optionally `Date:` (planned or actual) and a description;
- **the order of the sections is the order of the releases** (earliest first); the tool does not compare version numbers;
- other `##` headings and text are ignored; work without a milestone may be described in plain text under a release;
- there is no list of milestones in the file: the membership follows from the `Releases:` lines and the `Release` field of the packages.

A file without any release heading enables nothing (an existing hand-written document stays plain text).

## Version and `released`

- The version number still comes from the question to the user ([release](../../workflow/references/release.md)): the release plan records the answer
  and does not replace the question. A new release in the file is a proposal to confirm, not a decision.
- `released` is written by the coordinating session **after the actual release**; the write tags and publishes nothing (a tag, a release and publishing
  a package are on a separate command). `released` requires every non-empty slice of the release to be `complete` (else `released-incomplete`).
- Moving a package to another release is a change of the `Release` field (and if needed of the `Releases:` list) and an entry in the decision log.

## Rules checked by `check`

| Code | When |
|---|---|
| `missing-release-plan` (error) | a milestone has a non-empty `Releases:` and the file is missing |
| `bad-release-entry`, `duplicate-release` (errors) | a missing or unknown `Status:`, text after the version, a repeated version |
| `unknown-release` (error) | a version of `Releases:` has no section in the plan |
| `package-release-not-listed` (error) | the `Release` of a package is not on the `Releases:` list of the milestone |
| `release-order` (error) | a package with a release depends on a package of a later release or on an unassigned one |
| `released-incomplete` (error) | a `released` release with a non-empty slice that is not complete |
| `release-cancelled`, `empty-slice`, `unassigned-release` (warnings) | a cancelled release with packages that are not dropped; an empty slice; a package without a release while several versions are listed |
| `release-dependency-order` (warning) | a dependency has a slice in a release later than the earliest release of the dependent milestone |

An error of the release plan blocks the readiness of the milestones with a `Releases:` field.

## Progress per release

A slice is the packages of one milestone assigned to one release (separately the “unassigned” slice).

- **Packages:** `done` = with a receipt; `total` = all packages of the slice without the dropped ones.
- **Requirements:** dropped packages leave the list of packages of a requirement. A requirement belongs to the latest release among the remaining
  packages; when one of them is unassigned or none remains, to the “unassigned”. Covered = has evidence, at least one package remains
  and all the remaining ones have a receipt. “Out of scope” does not count in the sum.
- **State of a slice:** `empty`, `open` or `complete` (every package that is not dropped received and every requirement of the slice covered). A slice
  of an earlier release may be `complete` while the milestone is still `in_progress`.
- **The whole:** the sum of the slices with the “unassigned” one. The status of the milestone stays one and does not follow from the releases.

`skillsync milestone list --release <version>` shows only the milestones with a slice in that release and counts the progress of that slice;
an unknown version is `BLOCKED`.

## Template

A made-up example for the [milestone template](format.md#template):

```markdown
# Release plan

## Release 1.4.0

Status: planned
Date: 2026-02-01

Report export (M1).
```
