---
name: test-env
description: Plan and manage repeatable project environments with readiness checks,
  freshness, cold/warm starts and verified process cleanup.
---

# test-env

Before integration tests learn the actual recipe of the repo: dependencies, database, ports,
seed, migrations, start and health. Do not guess the command and do not close other people's processes.
Write the trusted argv in workflow.environment and the isolated resources. Review
`skillsync env .`, then `--action up --run`. Check the descriptor and the cold/warm start.
After the work `--action down --run`; on a failure keep the evidence. inputs and TTL invalidate
reuse, health must check the service. A missing recipe gives NOT_RUN. Linux has a check of
PID/UID/starttime/session; the Windows lifecycle stays BLOCKED until the backend is deployed.
Launchers: `env . --generate --run`. Do not announce a Windows start as verified.

Snapshot of a local SQL Server database before a test write: `scripts/db_snapshot.py` (`backup`, `restore`, `verify`, `prune`), recipe
[db-snapshot](references/db-snapshot.md). Undoing requires `--confirm` with the database name. `backup --sha256` records the hash of the copy (without it `restore` warns); a copy without the sidecar file is restored with `--allow-missing-sidecar`. A general example for LocalDB (`--server "(localdb)\MSSQLLocalDB"`, the database always explicit) is in the recipe; the preset of a project (server, database) stays in the project. `restore --move existing|new` restores a copy with different file paths onto an existing database or creates a database that does not exist (`new`, optionally `--move-dir`; live test of the new code: NOT_RUN). An old copy is checked without restoring by `verify` (file, size, SHA-256 from the sidecar file and, on the engine, the header and `VERIFYONLY`; `--offline` without the engine; changes nothing; codes 0, 1 copy damaged or inconsistent, 2 could not be checked, 3 dry-run). Old copies are removed manually by `prune` (also `--confirm`; only copies of this tool, without contacting the engine). Unverified on the engine.

Contracts and examples: [workflow v2](../workflow/references/eight.md).
