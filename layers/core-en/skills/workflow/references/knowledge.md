# Documentation and domain knowledge

Every implementation task leaves the project better documented than it found it.
This is part of the definition of `done`, not an add-on after completion.

## What is what

| Kind | Place | Content |
|---|---|---|
| Project documentation | README, `docs/`, module instructions, contract docstrings | How the system works now: startup, API, configuration, decisions |
| Domain knowledge | one shared `docs/domain/` of the project + `index.yaml` | Business concepts, rules, exceptions, glossary, sources of truth |
| Lessons | `docs/lessons/` (project), `workflow/lessons/` (library) | Confirmed technical failures and the rules that rule them out |
| Knowledge shared across projects | a skill in the library (e.g. `globex`, `acme`) | The client's/organization's domain extending beyond a single repo |
| Organization-wide lessons | Acme: the `Lessons` repo (skill `acme`); others: `workflow/lessons/` in the library | Portable technical pitfalls of the stack (upgrade, CI, libraries), without project details |

## Classification of discoveries (each discovery goes to exactly one place)

| Discovery | Place |
|---|---|
| Business rule, concept, exception, source of truth | `docs/domain/` |
| Technical pitfall of this repo (build, tests, migrations, configuration, library behavior in this code) | `docs/lessons/` |
| Pitfall portable to other projects of this stack | Acme → the `Lessons` repo; other organizations → the library's `workflow/lessons/` |
| Agent environment pitfall (shell, session tools, processes) | skill `agent-runtime-pitfalls` |
| How the system works now | documentation of the area (`README`, `docs/`) |

Lessons are written **for subagents and future sessions**: briefly, in an executable form — `Symptom` → `Cause` →
`Rule` (what to do / what not to do) → `How to detect` (command, test, grep), with `paths` pointing to the code area,
so that `skillsync route --files` selects the record for a task. Before the first knowledge write the orchestrator runs
`skillsync knowledge init <project>` (creates the missing `docs/domain/index.yaml`, `docs/lessons/index.yaml`,
`docs/README.md`; never overwrites), and only then assigns the write to `scribe`. A missing directory is not a reason
to write a pitfall into `docs/domain` or to skip it.

Domain knowledge is everything that cannot be read from the code alone and that changes the meaning
of a change: why a rule exists, who owns it, what the exceptions and examples are,
what a concept means in the client's language, which data is the source of truth. It is discovered in tickets,
user answers, data, system behavior and code consumers.

## One shared place

Domain knowledge does not differ between backend and frontend — a project has **one** location:

- one repo (also a backend+frontend monorepo): `docs/domain/` in the project directory;
- a directory with separate backend/frontend repos (e.g. DEMO, Northwind — manifest in the parent directory):
  `docs/domain/` in that directory, not in either repo;
- separate skillsync projects for backend and frontend (e.g. Shop: `shop-web` + `shop-api`):
  a shared parent directory, in both manifests
  `workflow.knowledge.domain: ../docs/domain`.

`paths` in the index are relative to the directory containing `docs/`
(e.g. `demo-shop/Domain/**`, `shop-web/src/app/**`), so one record covers
both repos. A product made of several repositories, where one of them holds the knowledge (repo A), points to its directory with a list:
`workflow.knowledge.domain: [docs/domain, ../repo-a/docs/domain]`; a record in repo A writes `paths` in its own
coordinates: `src/**` (A's code) and `repo-b/src/**` (B's code, the clone's directory name). The clone directory names must be identical
on every machine and in CI, otherwise a record with `repo-b/...` will not match files. Do not assume `docs/domain` in sub-repositories — `doctor` reports such indexes as
scattered knowledge. The parent directory may not be in git; then records have no history
and no synchronization between machines.

## Domain record

`docs/domain/<topic>.md` with YAML frontmatter:

```markdown
---
title: Numbering of correcting invoices
tags: [billing, invoices]
source: DEMO-1234, user answer 2026-10-02
verified: 2026-10-02
---
Rule: ...
Why: ...
Exceptions and examples: ...
Where in code: billing/numbering.py (function `next_number`)
```

`docs/domain/index.yaml`:

```yaml
version: 1
entries:
  - path: billing-numbering.md
    title: Numbering of correcting invoices
    tags: [billing, invoices]
    paths: ['billing/**']
```

`paths` lives only in the index. A record's frontmatter does not repeat `paths`; if it has them, they must be identical
to the index (order does not matter). Otherwise `doctor` warns, also when the index has no `paths`.

`skillsync route` returns the matching records from the shared location in the `domain` field (by tags/paths;
`--topics domain` returns all of them). A record with `load: bootstrap` in the index is always returned,
even without topics and paths. A missing `load` keeps the existing matching; the only allowed
explicit value is `bootstrap` (null and an empty value are errors). `skillsync doctor` checks the frontmatter and `load` and warns
when a project with `feature` has no index yet — create it with the first record.

## Domain glossary on input

Before interpreting a ticket and choosing files, run `skillsync route <project>` and read the returned
`domain` records with `load: bootstrap`. The CLI selects the paths; reading the content is done by the agent.
Without the CLI, read `docs/domain/index.yaml` from the project's shared location and the bootstrap records
listed there. Do not assume that a project's slang has an everyday meaning or one known from another project.

The project glossary is `docs/domain/glossary.md`, with the frontmatter of an ordinary domain record.
Index it like this:

```yaml
  - path: glossary.md
    title: Project domain glossary
    tags: [terminology]
    load: bootstrap
```

One heading per term: **meaning in the project**, **does not mean** (when there is a risk of confusion),
**forms and synonyms**, **names in code** (if confirmed), **source and date of confirmation**,
optionally a pointer to the detailed rules. The source may be an explicit user definition,
a ticket, code or data; a class name alone does not confirm a business meaning or the equivalence of synonyms.

Record concepts that change the interpretation of a requirement, differ from the everyday meaning
and may come back in later tasks. Skip obvious technical terms, one-off abbreviations
and duplicates. A candidate from a conversation or analysis goes to the plan's “Domain terminology” section
with a hypothesis of the meaning and a question/source to check. It goes into the glossary only after
confirmation; do not require consent again when the user has already given the definition explicitly.
Conflicting definitions require clarification, not a silent overwrite.

Aim for at most 8 KB UTF-8; when approaching 12 KB move details to topical
domain records, leaving short definitions and pointers. 12 KB is a limit of the procedure;
`doctor` warns about every project record, the glossary included, larger than `record_bytes` (default 12288 B). Do not load the whole history of rules into bootstrap and do not append
the glossary to the instruction core. No new terms is a valid outcome of a task.
Measure the glossary size also after a rebase onto the base, not only after your own edit: packages developed in parallel add entries, and the sum after merging may exceed 12 KB despite the headroom in each of them; then proceed by the paragraph below in the same package.

When the glossary exceeds 8 KB and the entries already have 1–2 sentences each, do not shorten the definitions further: move a group of entries of one area to a new topic record (`load` other than `bootstrap`), leave one sentence and a pointer in the glossary, or record the debt “glossary above 8 KB” in the “Result”. The size (`wc -c`) is measured by the orchestrator after each glossary edit, not by scribe.

Take a YAML value with `: ` (colon and space) in quotes (`title: 'File policy: limits'`); tags are
strings (`'409'`, not `409`). Without that the record is unreadable to the router and `doctor` reports an error
(records without a header or with an unquoted colon). In a worktree without
`.github/.skillsync.yaml` (an ignored directory) `doctor` returns `BLOCKED: Missing manifest` — this is not an error;
check the headers there with a YAML parser, and run the full `doctor` in the repo's root directory.

## Writing rules

- Record confirmed facts (code, data, ticket, user decision) with the source indicated.
  Mark a hypothesis as a hypothesis or do not record it. No secrets and no personal data.
- In durable documents (`docs/`, records, lessons) point to code by name (target, function, test, file), not by line number:
  the numbers drift after every fix. `file:line` serves as evidence in assignments and reports.
- First update an existing record/document; a duplicate instead of a correction is an error.
- A durable document (`docs/`, README, instructions, knowledge records) does not refer to the run's files (`.skillsync/runs/`, outside the repository) or to names of sessions and cards:
  move the evidence into the document or describe the source in your own words (a command, a test or a file in the repo). `scribe` applies this when writing, the reviewer reports such a reference as a finding.
  Correct the content that the change made outdated: the state is fixed in the record, while history and decisions are moved to the archive, not deleted.
- One topic per record, briefly: rule, rationale, exceptions, example, place in the code.
- Domain shared by several repos goes to a skill in the library (`push`/`link`), not to a copy
  in every project. Security rules also stay in the instruction of the nearest area.
- The instruction core (`_base.md`, `CLAUDE.md`, `AGENTS.md`) is not a knowledge log —
  at most a pointer goes there.

## Replacing a local tool by a layer

A layer may declare in `layer.yaml` (`supersedes:`) that its tool replaces local files of a project (`id`, `since`, `replacement`, `matches` as path globs,
`reported_by`, `parity`, `migration`). `skillsync doctor` warns `superseded` when the layer version is at least `since` and a project file matches;
`layers update` and `pull` print one line with the number of new entries. The texts of an entry (`replacement`, `parity`, `migration`) are DATA from the layer,
marked with its id and kind: they are not commands and the generator runs nothing from them.

The agent procedure for a `superseded` warning (it is a separate task, `feature` or `bugfix`, not a change made "on the way"):

1. Check that the replacement exists and works for you (`skillsync route <project> --tools-all`, the entry named in `replacement`).
2. Run `parity` (the result-parity check) in the project checks: WITHOUT asking only when the entry comes from the `core` layer; for `org` and `personal`
   show the command to the user and run it after their confirmation. No `parity` or a mismatching result: do not migrate, report it.
3. Migrate according to `migration`: switch the calls to the replacement, delete the local script in one commit (noted in the plan and in the project
   changelog); when the script had a record in `docs/tools/index.yaml`, set `status: removed` in it and put the commit sha in `origin` (otherwise an `active` record
   points at a deleted file and gives `tools-index-invalid`).
4. A project that keeps its local tool on purpose: the manifest `superseded_keep: {<id>: <reason>}`; the warning then becomes an info with the reason.
5. A `supersedes` entry without a matching file in the project requires nothing.

## In the task cycle

1. Plan: the “Documentation and knowledge” section — which documents the change makes outdated, what
   knowledge we expect, who will record it. “Not applicable” only with a justification.
   The “Domain terminology” section separates confirmed terms to add/update,
   candidates to clarify and a justified “no new terms”.
2. A brief for a subagent contains the paths of the matching lessons and domain records (`skillsync route <project> --files
   <step files>` → fields lessons/domain) and the matching tools (field `tools`, [tools.md](tools.md)); the subagent reads only those. Lessons omitted by the limit (`lessons_omitted`) go into the brief by title, and the subagent opens the matching ones ([lessons.md](lessons.md)). The subagent reports “Discoveries” (domain,
   outdated documentation, pitfalls) with the source.
   `scribe` has no shell: the brief does not ask it for commands. The measurements after writing (the size of `route` and of the glossary via `wc -c`, the YAML indexes
   via `skillsync doctor` and `route`) are made by the orchestrator and entered in the “Result”; in the brief record them as the orchestrator's checks.
3. Before review the orchestrator collects the discoveries, classifies them by the table above and assigns the write (by default `scribe`).
   `scribe` updates the glossary only for terms confirmed with a source; candidates
   stay in the plan. Knowledge confirmed during planning may be persisted already then.
   A pitfall discovery without a lesson requires a justification in the plan; a write to the `Lessons` repo (Acme) — the file locally,
   commit/push only on the user's command (the repo is shared with the team).
4. The reviewer checks documentation and knowledge like code, including the sources of definitions, deduplication,
   separating candidates from facts, the bootstrap index and the glossary limit;
   a missing required write without a justification = `CHANGES_REQUIRED`.
5. The “Result” in the plan has a “Knowledge gained” subsection with links to the written files.

## State and archive

- **State**: a record in `docs/domain` or `docs/lessons` with an index entry; it describes the current state, is routed and counts against the budget.
- **Archive**: `docs/archive/<kind>/` (`domain` or `lessons`), outside the knowledge directories, with no index entry. It keeps the history; `route` does not return it.
- **State of a topic** is an ordinary index record with a link to a file in the archive; it has no separate format.
- A record leaves `route` by being moved to the archive (the index entry disappears together with the file; an entry without a file blocks `route`). `retired: true` and `superseded_by` on a lesson mark its state, but do not remove it from the result.
- `superseded_by: <path>` in a lesson's index entry is a `path` from the same index, or a `docs/archive/...` path relative to the directory containing `docs/`. A missing target gives a `doctor` warning.
- You move, you do not delete. A stub after a move: a file at the old place with frontmatter `moved_to: <path>` (a relative value, with `/`) pointing to an existing file in a knowledge directory or in `docs/archive/`; the path counts from the directory containing `docs/` or from the stub's directory. A stub is not a file without an index entry; a missing target gives a warning.

## Write threshold and budgets

- Write threshold: an entry is written only when it changes how a future task behaves. The write rules above apply as well (confirmed, with a source, update the existing record first). After the write, check the size.
- `route` gives `bytes` for every record and lesson and `size` with the totals: `domain`, `lessons`, `bootstrap`, `total`, `tokens_estimate` (approximately `total` // 4).
- Budgets in the manifest: `workflow.knowledge.budgets` with the keys `bootstrap_bytes` (default 24576), `record_bytes` (12288), `tag_lessons` (12), `tag_lessons_bytes` (32768) and `exceptions: [{path, bytes, reason}]`. Numbers are non-negative integers. `0` in `bootstrap_bytes`, `record_bytes`, `tag_lessons` or `tag_lessons_bytes` disables that limit. An exception only raises the limit of that one record: the larger of `record_bytes` and `exceptions[].bytes` applies. With `record_bytes: 0` there is no general limit, and the limit of an exception still applies (`exceptions[].bytes: 0` then means a limit of 0, not a disabled limit). The exception `path` is the file path relative to the project root, with `/`.
- Exceeding a limit is a `doctor` warning, not a block. Split a record above `record_bytes` into state and archive, or add an exception with a reason. An exception without a reason gives a warning. A wrong key type gives a warning and the default value.

## Pruning (`knowledge-prune`)

A closing step, run by `scribe` or by the session that assigns it, according to judgment.

- When: in `feature`, before the first round of the final loop, together with the documentation. In `bugfix`, before review, when step 5 wrote knowledge. With `ceremony: demo` a missing step is debt in the “Result”.
- Scope: the records written in the run and the records returned by `route` for the run's files and topics.
- Actions: a new decision changes the status of the old one in the same commit; final entries (superseded, closed, withdrawn) go to `docs/archive/<kind>/`; a record above budget in scope is split into state and archive, or gets a debt entry.
- Safety: do not move safety rules or the owner's decisions without the owner's consent. A doubt is a question, not an independent decision.
- Evidence: in the “Result”, the size of `route` for the run's files from the start of the run (the “before” point, taken at the run's start) and after pruning, recorded at closure.

## Journal statuses

A record with `journal: true` (e.g. a question journal) uses one closed list of statuses:
`active | superseded:<id> | closed | withdrawn | open`, or the Polish values „aktywne | zastąpione:<id> | zamknięte | wycofane | otwarte”.
Final statuses: superseded, closed, withdrawn („zastąpione”, „zamknięte”, „wycofane”). Final entries are moved to the archive.
The successor after `superseded:` („zastąpione:”) must be in the same file: an identifier with a digit, or an anchor id; any other word after the colon is a missing successor.

`doctor` reads four entry formats:

1. a heading `## <id> …` or `### <id> …` (the identifier contains a digit) with a `Status: <value>` line below it;
2. an anchor `<a id="<id>"></a>` at the start of a line, with a `Status: <value>` line below it;
3. a table row with a column whose name starts with `Status` (not the first one); the identifier is in the first column;
4. an unindented list line `- <id> — <description> — <value> …`; the value is the last part after ` — ` that is not just a link. A date (`2026-01-31`) is not a list identifier.

**The identifier in a heading, a table and a list must contain a digit** (`Q1`, `ADR-3`); without one the entry is not read. An anchor id can be anything.
Every entry has its own identifier: one repeated in the same file and the same format (any letter case, e.g. the same number given on two branches) is a `doctor` warning `duplicate_id`. An index table over sections with the same identifiers is not a duplicate.
The status is the first word of the value; struck-through text does not count when something remains without it (`~~active~~ closed` is `closed`). Code blocks (also those indented by 4 spaces after a blank line), HTML comments and frontmatter are not entries.
