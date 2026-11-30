# Reading the state of tickets (`skillsync milestone tracker`)

Read when a milestone has a `Ticket:` line and the state of the ticket or a warning about a drift is needed. Work without a ticket
key needs nothing from the tracker; the tracker is never a gate.

## Rule

- Read only, only on an explicit command and only with the built-in GitHub, Jira and Azure drivers (the provider follows from the shape of the
  `Ticket:` line). The command reads neither the adapters of the project (`.skillsync/providers/`) nor the tracker descriptors of the layers and does not go
  through `skillsync tracker`. The page server, `skillsync status` and the hooks do not call the tracker: they read only the local cache of the reads.
- A write to the tracker does not exist in this skill; a change of a ticket is made by a person or a separate tracker skill, on a separate command.

## Steps

1. `skillsync milestone tracker <project> [M<n>]` (without `--run`): the plan of the read, without network and without a write (`status: NOT_RUN`, exit 0). It shows
   every ticket, the provider and the environment variables the driver needs (and which are missing), and the list of final states.
2. **Review the targets of the plan before `--run`**, especially after changes by other people: the read uses your token for the ticket named
   in the file (any repository, project or organization within the reach of the token), and the state read is then visible on the status page also without login.
3. `skillsync milestone tracker <project> [M<n>] --run`: the read of the state and the write to `.skillsync/milestone-tracker.json` of the source checkout
   (state, time of the read, previous state, drift). A ticket that could not be read gets “unverified”, and the command ends
   `BLOCKED` (exit 2). An unreadable cache blocks `--run` without overwriting it. Credentials only from environment variables; do not write them to files.

## Final states and drift

- The final states are `workflow.milestones.tracker.done_states` in the manifest of the **source checkout** (a list of strings common to the providers,
  compared without case); the values of the layer defaults are ignored. A bad value gives the warning `bad-config`. Without a list the state
  is shown without judging a drift.
- Only `--run` computes the drift: all packages that are not dropped are received and the state of the ticket is not final; or the ticket went back from a final
  state to another one (it stays until the state is final again). `check`, `status` and the page show the record as the warnings
  `tracker-drift` and `tracker-unverified` (after a failed read, another key or an unreadable cache). A ticket never read has the state
  “unverified” without a warning.
- A drift is a signal for a talk with the owner, not a reason to change the milestone file or the ticket without a decision.
