---
name: observed-e2e
description: Record actual browser flows and evidence before deriving scenarios and
  executing existing native E2E runners.
---

# observed-e2e

First watch the actual path in an available browser, together with its error states.
Record the observation, the action/locator/expected steps, the UTC time, the fingerprint of the sources and the local
evidence in .skillsync/e2e. Do not invent selectors and do not put secrets into the records.
`skillsync e2e . --action record --observation .skillsync/e2e/input.json --run`
validates the evidence and creates a data scenario; the recording alone does not mean the test was executed.
Adapt the existing runner to the scenario, use dynamic fixtures and cleanup.
Configure workflow.e2e.checks (argv, kind: e2e); tests that were actually executed are required.
`e2e . --action run --run` checks the freshness of the observation/evidence and executes the runner.
Keep the trace/screenshot/log of a failure locally. Report a missing browser/runner as BLOCKED.

Contracts and examples: [workflow v2](../workflow/references/eight.md).
