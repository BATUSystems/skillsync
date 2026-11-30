# Format of a milestone file

Read when creating and at every edit of a `docs/milestones/M<n>-<slug>.md` file. The parser is in the core (`skillsync milestone check`);
here are the rules the file must meet and a template that passes `check`.

## File and header

- Path `docs/milestones/M<n>-<slug>.md`: `n` from 1 without leading zeros, the slug in lower case letters, digits and hyphens. The directory is fixed
  (no manifest key); a `README.md` in it is skipped.
- The header lines stand before the first `## `, outside code blocks. Their order is free, each at most once.

| Line (alias) | Required | Value |
|---|---|---|
| `# Milestone M<n>: <title>` | yes | the number equal to the one of the file name (else `id-mismatch`) |
| `Status:` | yes | `draft`, `planned`, `in_progress`, `done`, `abandoned` |
| `Depends on:` | yes | a list of `M<n>` after commas or a dash (`-`, `–`, `—`); an empty value is an error |
| `Releases:` | no | a list of versions of the release plan after commas (also one) or a dash; a version is `v?<digit>…` without spaces |
| `Closure:` | at `done` | `D<k> <date>`: the log entry with the confirmation of the owner |
| `Source:` | yes | `FRD <relative path> @ <sha40>` (the sha of `git hash-object`) or `brief` |
| `Ticket:` | no | `jira:<KEY>`, `github:<owner>/<repo>#<number>` or `azure:<organization>/<project>/<number>` |
| `Estimate:` | no | text; with the basis of the measurement when you know it |

The parser accepts the Polish forms of every line, section, column and value too (the Polish `milestone` skill lists them); a file uses one language.

- An FRD path that is absolute, leaves the project or goes through a link is the error `bad-source` (the file is not read). An FRD
  over 16 MiB is not hashed (`source-unverified`). A file missing in the source checkout is `source-unverified`, never a match;
  the sha is computed from the raw bytes and from the variant after replacing CRLF with LF (a match of either is a match).
- A ticket of another shape is `bad-ticket`. The names of an Azure organization and project may have characters outside ASCII.
- `<date>` is `YYYY-MM-DD`, optionally with a time (`YYYY-MM-DD HH:MM` or with `T`, also with seconds) and a zone (`Z`, `+01:00`).

## Statuses

| Status | Meaning | Transition |
|---|---|---|
| `draft` | the split is being written or has open questions | to `planned` when there are no blocking questions and the split is complete |
| `planned` | the description is ready, work has not started | to `in_progress` at the start of the first package |
| `in_progress` | at least one package has started | to `done` by the coordinating session, after the closing conditions and the confirmation of the owner |
| `done` | closed | reopening only by an owner decision recorded in the log |
| `abandoned` | abandoned, with the reason in `## Result` | final state |

## Sections

The headings verbatim. For the parser the four sections with tables are required: `Packages`, `Requirements trace`,
`Owner gates`, `Decision log` (a missing section, a missing table or a row outside the table is `bad-table` with the line number). The parser does not
report the prose sections, but the skill requires them.

1. `## Goal`, `## Scope`, `## Out of scope`, `## Closing criteria`.
2. `## Packages`: `| Id | Package | Release | Depends on | File area | Risk | Spec / plan | Received |`.
   `Id` is `P<k>`. `Release` is one version of the `Releases:` list; with one version on the list an empty field means that version, with several
   an empty field is “unassigned” (warning `unassigned-release`). `Depends on` is a list of `P<k>` of this milestone or an empty cell
   or a dash. `Received` is empty, `done <sha40> <date>` or `dropped <date> (D<k>)`.
3. `## Requirements trace`: `| Requirement | Package | Criterion | Test / evidence | Notes |`. `Package` is one package
   or a list after commas; a requirement out of scope has `out of scope (D<k>)` there.
4. `## Owner gates`: `| Id | Gate | Before | Result |`; `Id` is `B<k>`, `Before` is `P<k>` or `closure`,
   `Result` empty or `D<k>`.
5. `## Opinion`: every entry starts a line with a date (also after `- ` or in a `### ` heading), then the verbatim content and the effect.
6. `## Decision log`: `| Id | When | Question | Choice (verbatim) | Source |`; `Id` is `D<k>`.
7. `## Run rules` (optional), `## Risks`, `## Result` (at closing).

An empty cell value is an empty cell or a dash. A repeated id `P`, `W`, `B` or `D` is `duplicate-entry`, a reference
to a package that does not exist `unknown-package`, to a decision that does not exist `unknown-decision`.

## Limits

- A list after commas (`Depends on:`, `Releases:`, the `Depends on` cell, the `Package` cell of the trace) has at most 50 items, counted
  before the repetitions are removed, with the broken ones. The tables `Packages` and `Owner gates` have at most 200 rows. The excess is an error
  (`bad-header` or `bad-table`), and the milestone, its packages and the milestones depending on it are not ready.
- At most 200 files and 512 KiB per file; a link, a bad UTF-8 (also UTF-16), a file too large or over the limit is `file-skipped` and no
  readiness of the dependent ones. At most 50 findings are reported per file, then one `too-many-findings` with the number of the skipped ones.
- A package and a milestone carry at most 20 reasons of not being ready (`blockedByTruncated: true` when cut; `ready: false` unchanged).
- A code block not closed until the end of the file is `bad-table`: the rest of the file is not read. A secret in the file is masked before reading;
  when the masking changes the structure, the file has `bad-table`: remove the secret.

## Template

A made-up example; it passes `skillsync milestone check` (exit 0) together with the release plan of [releases](releases.md#template). Replace the values
with your own, keep the names of the lines, sections and columns.

```markdown
# Milestone M1: Report export

Status: planned
Depends on: -
Releases: 1.4.0
Source: brief
Ticket: jira:DEMO-1
Estimate: 2 packages, about 6 h (assessment, not measured)

## Goal

A user downloads the monthly report as CSV.

## Scope

File format, download button, documentation.

## Out of scope

Export to PDF.

## Closing criteria

Requirements W1 and W2 have evidence; packages received; gate B1 decided.

## Packages

| Id | Package | Release | Depends on | File area | Risk | Spec / plan | Received |
|---|---|---|---|---|---|---|---|
| P1 | CSV format | 1.4.0 | - | `src/export/**` | low | | |
| P2 | Download button | | P1 | `web/reports/**` | medium | | |

## Requirements trace

| Requirement | Package | Criterion | Test / evidence | Notes |
|---|---|---|---|---|
| W1 | P1 | K1 | | |
| W2 | P2 | K2 | | |

## Owner gates

| Id | Gate | Before | Result |
|---|---|---|---|
| B1 | Look of the button | P2 | |

## Opinion

- 2026-01-05: "CSV first, PDF later." Effect: PDF out of scope (D1).

## Decision log

| Id | When | Question | Choice (verbatim) | Source |
|---|---|---|---|---|
| D1 | 2026-01-05 10:12 +01:00 | Does PDF belong to M1? | no (content in the opinion) | opinion 2026-01-05 |

## Risks

Large reports may exceed the download time limit.

## Result
```

After the receipt of package P1 its row has in `Received` e.g. `done 0123456789abcdef0123456789abcdef01234567 2026-01-20`, and in `Spec / plan`
the path of the plan. At closing: `Status: done`, the line `Closure: D2 2026-02-01` with the entry D2 (confirmation of the owner) and the content of `## Result`.
