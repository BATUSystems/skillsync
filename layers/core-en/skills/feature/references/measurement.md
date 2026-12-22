# Interruption and measurement

Read before the first checkpoint of a run, when interrupting work, resuming, or recording measurements.

## Progress report: after every step or every 30 minutes

A progress report is a line `- HH:MM done: …; in progress: …; risk: …[; waiting: …]` in `.skillsync/runs/<run-id>/checkpoints.md`
(read by a human and the Cockpit). Append it **after every step OR every 30 minutes, whichever comes first**. An agent has no
clock: on every subagent return and before every long operation check the time (`date +%H:%M`) and, when 30 minutes have passed since the last
line, append a `in progress: …` line even without a finished step. The long work of a single subagent does not excuse
the report: after about 35 minutes of silence with a plan `in_progress` the Cockpit shows "no report for N min".
The report "one line per substep": after every substep `Fn.k` append one line (the substep, the result or sha, the time), or every 30 minutes,
whichever comes first. This line fills the existing format `- HH:MM done: …` (the substep and the result or sha in `done`), and does not replace it.
The report does not replace the `skillsync checkpoint` record (below) nor the reverse.

With the record of a step append the line in the same command: `skillsync checkpoint … --note "done: F1.2 (<sha>); in progress: F1.3; eta: <next operation> until HH:MM"`
(or `eta: -`): after the `PASS` of a step in `in progress:` the old `eta:` is not carried, so the next step has an estimate only when the note gives one
(the tool gives the time and the format; `done:` with the sha you write yourself). `in progress:`, `waiting:`, `eta:` and `running:` are
carried over from the last line when the note has none of its own (except `eta:` when the passed step, `PASS`, was in the previous `in progress:`), so write their end explicitly: `waiting: -`, `eta: -`, `running: -`.
Lines without a record (every 30 minutes, `eta:` before an operation) you append to the file yourself; do not save a record only to add a line.

## Report segment syntax

The segment keywords are literal and stay as written: `done:` (done), `in progress:` (in progress), `risk:` (risk), `waiting:` (waiting), `running:` (stage in progress), `who:` (who).

- Segments are separated by `;`, but a `;` inside brackets `()`, `[]`, `{}` does not end a segment (a step description in brackets may contain it).
  Always close an unbalanced bracket; on an error the line splits at every `;`, an id after such a `;` may be lost from the reading, and the Cockpit
  always shows a warning about an unclosed bracket (`unbalanced-bracket`).
- **Every element** of the `in progress: …` and `done: …` lists starts with a step id (`F1.2`), elements are separated by a comma, and the description goes in brackets:
  `in progress: F1.1 (contracts; tests), F1.2`. Ids are joined in one element by `/`, `+`, `&`, `‖`, `||`. A role before an id
  (`implementer: F1.1`) and a second id inside a description are skipped; the Cockpit then shows a warning about skipped fragments.
  Write rounds as `(R1)` or `round 1` and the abbreviations O/K/S only in brackets (`F1.2 (K2)`): a bare `review R1` is an element without an id, and a leading `K2` is not a step of the plan.
  A step id is 1-3 capital letters, an optional `-` and digits (`FT1` or `FT-1`, not `FT.1`); `plan-fresh`, `doctor` and `readiness` warn about spellings the parser does not recognise.
- `running: <stage>[, <stage>]` says which stage is in progress now (e.g. `spec_review`, `prototyp`, `plan`); the page reads only the latest line, so
  repeat the segment in every line while the stage lasts, and omit it in the first line after it ends (with `--note`: `-`). `waiting:` in the same line wins.
- `waiting: <what> (who: <role>[ <login>])` names the addressee (`acceptor`, `developer`, `expert`, `commenter`, `agent`, `acceptance`);
  the page writes "Waiting for: <role>". Without the suffix the role is chosen by the source of the item.

## Estimate before a long operation: `eta:`

Estimates are counted only in a file whose first line is `RUN=<output of date -Iseconds>` (before the first report line).

Before starting a long operation (spec, prototype and its iterations, plan, every implementation step, a long test run) estimate how much
you need, and append a report line with the segment `eta: <operation> until HH:MM`; compute the time from `date +%H:%M`, never from an estimate:

```
- 14:05 in progress: F1.2; eta: drawing 12 prototype screens until 15:10
```

The Cockpit shows "<operation>: ends about 15:10" with a countdown in the tile of the active act and at the active step, and after the deadline "exceeded by N min", so a human
does not have to ask "how is it going?". While the operation lasts, EVERY report line (also the one required every 30 minutes or after a substep)
repeats `eta:` with the same text of the operation; another text or other steps in "in progress" is a NEW operation for the page (a new estimate, its own settlement).
When the operation exceeds the ETA, do NOT stop the work: give a new deadline in the nearest report. After the operation ends, the next report line is without `eta:` (with `--note`: `-`)
(the estimate disappears; `eta: -` ends it explicitly). An estimate with steps (`in progress: F1.2; eta: …`) goes through the lines with `waiting:`: after the reaction of the user
the first line may omit `eta:` (from the second one repeat `eta:` with the same deadline), the page moves the deadline by the time the user was waited for (write waiting for CI, a LEASE and other resources as `waiting: … (who: agent)`:
it is then not taken out of the error of the estimate). An estimate without steps (spec, plan, review) disappears at `waiting:`. At `done:` of a step that exceeded the estimate
by more than 10 minutes add one line of the discrepancy ("estimate 40 min, took 65 min, waiting for the user 15 min"); `skillsync dashboard metrics` counts the same series
(`estimates[]`) and the retrospective uses their numbers ([retro-quality](retro-quality.md), trigger 8).
The estimate should be realistic in both directions, without a reserve "just in case": a deadline far too late is also an error
(thresholds: [retro-quality](retro-quality.md), trigger 8). When `estimates[]` of the run already has finished series of similar
operations, start from their actual time: after a series that ended far before its deadline shorten the next similar estimate,
after a late one lengthen it.
Start the estimate of a phase that sub-agents carry out in the background (implementer, test-runner, reviewer) from their actual time in
`estimates[]` of the project's previous runs, not from the plan's rate per capability: the rate describes the work of one session and is
an upper bound, not an estimate of the phase. Without such history give an estimate shorter than the rate, and after the first closed
series correct the following ones by the rule above. State the term of the sub-agent's run itself in `agent-run`, not in `eta:`.

## Long runs of sub-agents: `agent-run` and `review-round`

Run a review round with `skillsync review-round start|freeze` (see the [review loop](review-loop.md)); open any other sub-agent run that is going to take more than a few minutes (implementer, test-runner) with `skillsync agent-run start --run-id <id> --role <role> --kind run [--step <step>] [--eta HH:MM]` (prints `agent=a-<k>`; the directory `.skillsync/runs/<id>` must exist, `mkdir -p`) and close it with `agent-run end --run-id <id> --agent a-<k> --result <result>` after its report, before the checkpoint of the step; move the term with `agent-run eta --run-id <id> --agent a-<k> --eta HH:MM` when it is exceeded. The Cockpit reads the log: it shows the role, round, start, term and result, and raises no silence during the run. State the term of such a run only here, not in the `eta:` of the report (`eta:` stays for the operations of the main session). A sub-agent never calls these commands itself.

## Checkpoint after every result (mandatory)

The record is written by the orchestrator, not in parallel, after every step result, also `FAIL`, `BLOCKED` and `NOT_RUN`:
`skillsync checkpoint <project> --run-id <id> --step <step> --status <status> --evidence <file> --next <description> [--note <report line>]`.

- `<project>` (project): the directory you work in; in dispatch the package worktree.
- `--run-id`: the plan slug; in dispatch `<run>.<package>`, and on a retry in a new worktree `<run>.<package>.2`.
- `--status`: record `CHANGES_REQUIRED` as `FAIL`; `spec-review` and `plan-review` rounds without `--cause-key`, `code-review*` rounds with a substantive key (steps and exception: `review-loop.md`). An intended test red is a `PASS` of a separate step with a red log, not a failure.
- `--evidence`: required for `PASS`; for `FAIL` give the failure log. Every record has its own file in `.skillsync/runs/<run-id>/` (`<step>-<attempt>.log`), without overwriting. The plan or any other tracked file is not evidence: it will change and permanently yield `partial`.
- `--note T` carries over from the last line of `checkpoints.md` the segments `in progress:`, `waiting:`, `eta:` and `running:` that T lacks (`eta:` is not carried after the `PASS` of a step of the previous `in progress:`; `waiting: -` ends the waiting, `done:` you write yourself).
- A retry and the closing of a failure go under **the same name** `--step` with the next `--attempt`, also when the failure is closed by another role, e.g. the next `code-review` round after fixes. A new step name leaves the old one at `FAIL` and yields `incomplete`. Exception: re-closing `final-2`, because `final` already has `PASS`. Check `retro` also during the run, not only at closing.
- On a problem (failure, retry, non-execution): `--cause <description>`, `--cause-key <stable slug>`, `--attempt <n>` (counts the step's attempts in this run, not `.N`); `--owner instruction|skill|hook|route|test|tool` only when certain, otherwise omit. `warnings` in the write result means that a run ended this way will get the class `unexplained`: immediately append a record of this step with a cause or new evidence.
- The counter of `skillsync escalate` ([claude](claude.md)) counts the step's problems from these records, and the rules of `workflow.escalation` may depend on `--cause-key`: record every failure with a key. `escalate --note` appends to `checkpoints.md` the line `escalation: <step> attempt <n> (<key>) -> model=… effort=…` (`-> no change`, `-> stop`), in the language of the project (`language`).
- Known numbers, increment in this record: `--denied <n>` (rejected actions), `--inherited <n>` (inherited failures).
- Closing: a separate step `final` with the log of the final checks and `--status PASS --final`, on re-closing `final-2`. A repeated step is a problem, and a record after `--final` reopens the run. Without closing the run has the class `incomplete`.
- A step that ends `NOT_RUN` or `BLOCKED` stays so: do not change it to `PASS`. The run stays `incomplete`; give the reason in the "Result".
- A project with `workflow.backlog`: after the step record with `--note` also `backlog progress` (below, “Backlog progress file”).
- Do not put secrets or session content in `--step`, `--cause-key` or the evidence name: these fields go into the report.

Recording only `PASS` gives a false "clean": the tool does not detect a failure without a record.
A checkpoint that cannot be made (no CLI or manifest): `NOT_RUN` in the "Result" with a reason; in dispatch `REPORT BLOCKED`.

Project without `.github/.skillsync.yaml` in the working directory: `checkpoint` and `test-run` accept `--manifest <file>`, while `dashboard metrics` does not have this option and ends with `BLOCKED`. Record the estimates in the "Result" as `NOT_RUN` with a reason then, and add the deviation to `checkpoints.md` (`checkpoint --note` with a step record).

## Backlog progress file (`workflow.backlog`)

A project with `workflow.backlog` (a task list in a file, no tracker) has a progress report in a separate file (`workflow.backlog.progress`,
by default `<file without .md>.progress.md`). After the step record with `--note` and once at the closing of the run (after `final`) the main
session calls `skillsync backlog progress <project> --run <run-id>` (the key from the `Backlog:` line of the plan, else `Ticket:`, or `--key <KEY>`; `--dry-run`
shows the rows without writing). The command appends rows `- YYYY-MM-DD HH:MM <KEY> [<run-id>#<n>] <text>` from the `done:` and `waiting:`
segments (without `in progress:` and `eta:`, with secrets masked) at the end of the file and changes no earlier row. The anchor `<run-id>#<n>`
(the line number in `checkpoints.md`) skips rows already there; a row removed by hand comes back. Exit codes: 0 `PASS` or `NOT_RUN` (nothing
new), 2 `BLOCKED` (nothing written: report the reason, do not work around it). Commit the progress file with the step, by an explicit path.
Do not call the command from a sub-agent or a hook, and not at all without `workflow.backlog`.

## Self-improvement loop (at closing, mandatory)

The quality retrospective ([retro-quality](retro-quality.md)) comes before `final`. Plan `done` requires a prior `--final` record of the run from the `Run:` line; `--final` writes the closure line `Closure:` into the plan, commit it. The Stop hook (`hooks.stop_closure`) blocks the turn once per session and plan when a plan `done` is changed relative to `HEAD` or ignored by git (an `!!` entry), has no valid closure line `Closure:` in the header, and the run named by `Run:` has a local trace and no `final` record; `doctor` reports a warning. Record `CHANGES_REQUIRED` as `FAIL` with a key from `workflow/cause-keys.yaml` (`spec-review` and `plan-review` rounds without a key, [loop](review-loop.md)); `unrecorded_signals` in `retro` shows the skipped ones. The key names what the review found (`docs-behind-code`, `test-gap`, `state-rule-gap`, another list item, as a last resort `other`), not the mere fact of findings: `review-changes-required` is historical, and a new record under it returns as `recurred`. Re-recording a step after a fix: `--attempt N` with the same `--cause-key`, otherwise the run gets the class `unexplained`; record a second `--final` only when the state changed after the first.

1. `skillsync retro <project> --run-id <id>`: the run class and the rubric for the "Result"; explain `incomplete`/`unexplained`, do not fix the records.
2. Candidates are counted across the whole project (threshold: the same `cause_key` in ≥ 2 runs). Present to the user `recurred`
   (the fix did not work), then `ready`; `needs_owner`/`needs_case` with what is missing; skip `decided`. `BLOCKED` due to
   `decisions.status: invalid` fix in the registry before the decisions.
3. A candidate fix = one smallest owner and a case that fails first ([lessons](../../workflow/references/lessons.md)).
   Exception: a quality retrospective proposal with owner `skill`, `instruction`, `docs` or `route`, accepted by "YES P<n>" or "YES <run-id>/P<n>", does not require a case that fails first or a separate `bugfix`/`feature` ([retro-quality](retro-quality.md)); code (`test`, `hook`) unchanged. Step 4 (a separate `bugfix`/`feature`) still applies to `skillsync retro` candidates from failures.
   Without the user's consent change nothing; a proposal does not block `done` of the current run.
4. Record the decision with the command `skillsync retro-decide <project> --cause-key K --decision approved|rejected`, with `approved` with `--owner` and `--case`;
   do not edit the YAML by hand. After the fix: `--decision approved --replace --ref <commit>`, which moves the date to the day of the fix. Implement the fix as a separate `bugfix`/`feature` with this case as the oracle.
5. Subsequent runs verify: `recurred` returns to step 3 with a new case, and `recurred` with `approved` and `fixed: false` means the fix is still pending; `decided` is not proposed again.
   A one-off problem (one run) stays a record with `--cause-key`; do not create a rule for it (exception: a user correction in the quality retrospective, [retro-quality](retro-quality.md)).

## Resume and measurement

A checkpoint is a record of the operator's assessment, not an automatic confirmation of correctness; it is bound by a fingerprint of code and evidence.
`skillsync resume` checks freshness before resuming, and `metrics` aggregates real
measurements. Recording time/cost is optional; a missing measurement stays unknown.
Lead recurring conclusions through `workflow-retro` (if installed — `workflow-extended`), not by growing the core.
