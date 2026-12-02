# Snapshot of a test database before a write (db_snapshot)

> **Verification status on the engine: verified on SQL Server LocalDB 2019 (Windows, sqlcmd 15.0, ODBC 17, integrated authentication); unverified: full instances, Linux/container (server account, copy directory), go-sqlcmd, the `--auth env` mode with SQL login, remote backup, `-C`, stability of the LocalDB identity after a restart of the instance.**
> The results of the live test (S7) and the conclusions are in the section "Verification status on the engine" at the end of the recipe.
> The logic, the order of calls, the refusals and the masking are additionally checked by tests with a `sqlcmd` stub.
> `restore --move existing|new`: the facts about the engine from the S1 probes (LocalDB 2019) are in the section "S1 probes"; the live test of the new code (K8(b)) was run on 23.11.2026 on LocalDB 2019 (all scenarios PASS, section "K8(b)" below), and the limits listed there (NOT_RUN) are unverified.
> `prune` does not touch the engine and is checked only by tests (an in-memory file system and a real temporary directory); unverified: Windows (file locks), copies created by the SQL service account, permissions to delete them.

Tool: `skills/test-env/scripts/db_snapshot.py` (Python 3.11+, the standard library only, requires `sqlcmd` in `PATH`).
The script has no shebang line, so run it through `python3`. The examples assume that you run the commands
from the directory of the script; from another directory give the full path to the file.

## When to use

- Before a test write in a **local** database: a migration, a data fix, an e2e test that writes.
- When you need to be able to roll the state of the database back to the moment before the write.
- Not for remote servers as an "undo": a remote `backup` is allowed only explicitly (see the security model),
  and `restore` on a non-local host is always refused.

## Commands

### backup: a copy before the write

```
python3 db_snapshot.py backup --database AppDb --label pre-migration --dir /srv/h/db-copies
```

A general example for LocalDB on Windows (the database always explicit; the names are an example, the preset of the project — server, database, labels — stays in the project documentation):

```
python -I db_snapshot.py backup --server "(localdb)\MSSQLLocalDB" --database AppDb --label pre-migration --sha256
python -I db_snapshot.py restore --server "(localdb)\MSSQLLocalDB" --database AppDb --confirm AppDb --file <plik.bak>
```

`--sha256` records the hash of the copy in the sidecar file; without it `restore` warns `no sha256 recorded in the sidecar` and has no way to confirm the integrity of the file beyond the header check. A copy without a sidecar file (e.g. made by another tool) is restored with `--allow-missing-sidecar` and `--dir <copy directory>`.

Order of operation:

1. Validation: database name, label, host, copy directory outside the repository, path as seen by the server. A refusal = code 2, zero `sqlcmd` calls.
2. Identity of the engine (`@@SERVERNAME`, `SERVERPROPERTY('MachineName')`, `SERVERPROPERTY('InstanceName')`), a read-only read.
3. `BACKUP DATABASE … WITH COPY_ONLY, INIT, CHECKSUM`. From this call on every failure is code 1.
4. `RESTORE VERIFYONLY … WITH CHECKSUM, FILE = 1` (unless `--no-verify`).
5. `RESTORE HEADERONLY`: exactly one set, `BackupType = 1` (a full backup), the database name matching regardless of letter case.
6. Check of the file (exists, non-empty), optionally `sha256`, writing the sidecar file `<file>.json`.

`COPY_ONLY` does not change the DBA's backup chain. The tool never overwrites an existing file.

File name: `<database>-<label>-<YYYYMMDD>-<HHMMSS>-<6 hex characters>.bak`, time in UTC, e.g.
`AppDb-pre-migration-20261122-102030-a1b2c3.bak`. Next to it `<file>.bak.json` (the sidecar) is created with the fields:
`schema`, `database`, `label`, `file`, `size`, `created_utc`, `server` (`raw`, `canonical`, `engine_server_name`,
`machine_name`, `instance_name`), `backup_set_guid`, `first_lsn`, `last_lsn`, `backup_finish_date`, `remote`,
`server_path`, `copy_only`, and with `--sha256` (a local copy) also `sha256`. The sidecar is written atomically, with mode 0600.

Options: `--server` (default `localhost`), `--dir <directory>` (path as seen by the server), `--auth auto|integrated|env`,
`--trust-server-certificate` (adds `-C`, local server only), `--timeout <s>` (default 600, see "Timeouts"),
`--allow-host <host>` (repeatable, remote backup only), `--server-os windows|linux` (required for a remote host with `--dir`),
`--sha256`, `--no-verify`, `--dry-run`, `--json`.

Text output: the first line is the status, then `key: value` fields sorted by key. The shape
(illustrative values):

```
PASS
coordinator_notice: Kopia bazy AppDb na serwerze localhost (backup, etykieta: pre-migration).
…
created_utc: 2026-11-22T10:20:30Z
database: AppDb
label: pre-migration
path: /srv/h/db-copies/AppDb-pre-migration-20261122-102030-a1b2c3.bak
remote: False
restore_command: db_snapshot.py restore --file /srv/h/db-copies/AppDb-pre-migration-20261122-102030-a1b2c3.bak --database AppDb --confirm AppDb --dir /srv/h/db-copies
server: localhost
sidecar: /srv/h/db-copies/AppDb-pre-migration-20261122-102030-a1b2c3.bak.json
size: 1048576
verified_locally: True
verify: passed
```

The `coordinator_notice` field is written by the tool in Polish (the sample line above is its literal value; the meaning: "Copy of the database AppDb on the server localhost (backup, label: pre-migration)").

The `restore_command` field is a ready undo command; save it before the test write. It contains `--server` when
the server is other than `localhost`, `--dir` when `--dir` was given, and `--trust-server-certificate` when it was used.
It starts with the name of the script: run it as `python3 db_snapshot.py restore …` from the directory of the script or with the full
path to the file. The command contains neither `--auth` nor `--allow-machine-mismatch`. When the backup used an `--auth` other
than `auto`, add the same value; when the restore requires `--allow-machine-mismatch`, add that flag too.

### restore: rolling back to a copy

```
python3 db_snapshot.py restore --file /srv/h/db-copies/AppDb-pre-migration-20261122-102030-a1b2c3.bak --database AppDb --confirm AppDb --dir /srv/h/db-copies
```

Conditions that must be met before the destructive step:

- `--confirm` must be exactly the name of the database (`AppDb`); otherwise a refusal (code 2).
- The file lies in the copy directory (the default or from `--dir`), is a regular file and is not a symbolic link.
- The sidecar file `<file>.json` exists and matches the file: database, file name, server (after normalization) and size.
  A missing sidecar = a refusal (code 2), unless `--allow-missing-sidecar` is given; then the result has a warning and the identity
  of the header is checked only against the target engine.
- A sidecar without the `sha256` field gives the warning `no sha256 recorded in the sidecar`. When `sha256` is present, the tool computes it
  before the destructive step; a mismatch = a refusal (code 2).
- The header of the copy (`HEADERONLY`): exactly one set, a full backup, the same database, `ServerName` and `MachineName`
  matching the target engine. When there is a sidecar, also `BackupSetGUID`, `FirstLSN`, `LastLSN` and `BackupFinishDate` match
  the sidecar, and `ServerName`/`MachineName` from the sidecar correspond to the target engine. A mismatch = a refusal, unless
  `--allow-machine-mismatch` (then a warning in the result).
- The target database: for `--move none` (the default) and `--move existing` it must exist and be `ONLINE`; for `--move new` it must not exist
  (see "restore --move"). Without `--move` restore uses the file paths recorded in the copy.
- Before the destructive step a safety copy `<database>-pre-restore-…bak` is made (the same name and sidecar as with
  `backup`, with its own `VERIFYONLY`). Only `--no-safety-backup` skips it. Its path is printed on stderr as
  `safety backup: <path>` before restoring, and in the result as `safety_backup_path`; `rollback_command` is the command to go back.

The result contains `previous_state` (the state before the restore; with `--move new` `null`, because the database did not exist), `warnings`, `restored_utc`, `rollback_command`
and `coordinator_notice`. The `FULL` state in recovery mode gives a warning: `RESTORE … WITH REPLACE` breaks the chain of
log backups, and the decision belongs to the administrator.

A preview without changes: add `--dry-run` (`--confirm <database>` is then required too; code 3, the plan printed, zero `sqlcmd` calls, no files and directories).

Returning to the state before `restore`: run the `rollback_command` from the result (it restores the safety copy).
The command starts with the name of the script, so run it like `restore_command` (with `python3`).

### Order of the restore checks

1. Validation without queries to the engine: name, local host, `--confirm`, directory outside the repository, file in the copy directory,
   a regular file (not a link), sidecar (database, file, server, size, presence or `--allow-missing-sidecar`), sha256 from the sidecar.
2. State of the database (`sys.databases`, with `-d master`): the database exists and is `ONLINE`. A missing database or another state = a refusal
   (the `--move new` mode the other way round: the database must not exist). The `FULL` mode = a warning.
3. Identity of the engine: `ServerName` and `MachineName` from the header of the copy and from the sidecar must correspond to the identity of the target engine, and
   the `MachineName` of the engine also to the name of this machine (case-insensitive; truncation to 15 characters only when one
   of the names has exactly 15 characters, like a NetBIOS name). A mismatch = a refusal, unless `--allow-machine-mismatch`.
4. `RESTORE HEADERONLY` and the check of the header (see above). A failure to read the header before a change = code 2.
5. `RESTORE VERIFYONLY … WITH CHECKSUM, FILE = 1` (limit `--restore-timeout`). A failure = code 2, the database untouched.
6. Check of `sha256` from the sidecar, if present (a mismatch = code 2).
6c. Only `--move existing` and `--move new`: reading the file list of the copy and building `MOVE` (see "restore --move"); every refusal comes before step 7.
7. The safety copy with its own `VERIFYONLY` (unless `--no-safety-backup`). Its failure stops the rollback; after its
   `BACKUP` has started the code is 1, and a failure before that (the second read of the identity, an existing file, the directory) is 2.
8. The path of the safety copy printed on stderr (`safety backup: …`), then the destructive step: one `sqlcmd -b` batch:
   `BEGIN TRY` → `ALTER DATABASE … SET SINGLE_USER WITH ROLLBACK IMMEDIATE` → `RESTORE DATABASE … WITH REPLACE, FILE = 1, CHECKSUM`
   → `ALTER DATABASE … SET MULTI_USER` → `END TRY`; `BEGIN CATCH` tries `MULTI_USER` and throws `THROW`.
9. State after: the database must be `ONLINE` and `MULTI_USER`. Otherwise code 1 with the state that was read and the way back.

Every `sqlcmd` call goes with `-d master` (a login whose default database is the target does not keep a connection to the database we are changing),
`-b` and `-x`.

### The way back after a restore failure

After a failure of the destructive step, an interruption or a timeout the tool reads the state of the database (a short limit of 30 s) and does not
blindly execute `MULTI_USER`. The message has the form:

```
SqlFailure: RESTORE DATABASE did not finish cleanly (…). Database state read afterwards: state_desc=…, user_access_desc=…. …
The way back: restore the safety backup /srv/h/db-copies/AppDb-pre-restore-….bak (command: db_snapshot.py restore … ).
```

When the state is other than `ONLINE` (e.g. `RESTORING`), the tool refuses `restore` from such a state, so the message gives
the manual way back:

```
RESTORE DATABASE [AppDb] FROM DISK = N'/srv/h/db-copies/AppDb-pre-restore-….bak' WITH REPLACE, RECOVERY, FILE = 1
```

The `FILE = 1` variant was confirmed on SQL Server LocalDB 2019 (test S7, 22.11.2026); the version without `FILE = 1` was not checked.

Run it on the server with an account that has permissions to `RESTORE` this database. Do not assume the database is healthy until you read its state.

**The `SET MULTI_USER` hint (also applies to the `none` mode).** The batch in the `CATCH` block tries to restore `MULTI_USER`, but the error of that attempt is
swallowed, so the tool **does not guarantee** a return to `MULTI_USER`: after a failure it reads the state and reports it (`user_access_desc`). When the state that was read is
`ONLINE` and `user_access_desc` is other than `MULTI_USER` (e.g. `SINGLE_USER`), the message gives **first** the cheapest way
`ALTER DATABASE [AppDb] SET MULTI_USER` (manually, the tool does not run it), and only then the restore from the safety copy (if one was made).
For the remaining states (`ONLINE` and `MULTI_USER`, `RESTORING`, unknown) the texts of the way back are as described above.

### restore --move: a different file path, a new database

`--move none|existing|new` (default `none`) chooses where restore takes the file paths of the database from. `none` works as described above: the same checks,
the same batch, **without** `RESTORE FILELISTONLY` and without reading `sys.master_files`. The other modes arise only through an explicit choice.

| Mode | Target database | Safety copy | `REPLACE` and `SINGLE_USER` | `--move-dir` |
|---|---|---|---|---|
| `none` | must exist and be `ONLINE` | yes | yes, paths from the copy | refusal (code 2) |
| `existing` | must exist and be `ONLINE` | yes | yes, `MOVE` onto the current files of **this** database | refusal (code 2) |
| `new` | **must not exist** (exists = a refusal with code 2) | none (nothing to copy); `--no-safety-backup` = a refusal | **no** (no `REPLACE`, no `ALTER`) | optional |

`--confirm` (equal to the database name) is required in every mode; `new` accepts the same connection and output flags as the rest, `--timeout` limits the `FILELISTONLY` and `HEADERONLY` reads (min(`--timeout`, 120 s); there is no safety copy). The database name in the copy must be the same as `--database`: there is no renaming on restore.

**`--move existing`.** After `HEADERONLY` and `VERIFYONLY` the tool reads `RESTORE FILELISTONLY` of the copy and the files of the database from `sys.master_files` (by `database_id`), binds them 1:1
by logical name (case-insensitive) and type (`D` ↔ `ROWS`, `L` ↔ `LOG`) and builds `RESTORE … WITH REPLACE, MOVE <logical name> TO <current path>, …, FILE = 1, CHECKSUM`
in the same `TRY/CATCH` structure as `none`. `MOVE` is emitted for every file, in the order of increasing `FileId` from the copy; the paths from the copy are not used. The order of rows of
`FILELISTONLY` and of `sys.master_files` does not matter. Mismatched names or types, a file of a kind other than data and log, or a path outside the whitelist = a refusal (code 2).
The files of the database are read **again** right before the destructive step (the safety copy takes time): a change of the layout after the safety copy = **code 1** (a message with the path of the safety copy
and the way back; the copy has already been made); with `--no-safety-backup` nothing has been written yet, so it is code 2.

**`--move new`.** Conditions: the database does not exist, the copy passed all the checks of the table "Order of the restore checks", and the file list passed validation. It executes one
`RESTORE DATABASE … WITH MOVE …, FILE = 1, CHECKSUM` (without `REPLACE`: the engine itself will refuse to overwrite existing files in use; unverified, fact 5). The target directory:
`--move-dir` or, without it, the default paths of the engine (`InstanceDefaultDataPath` and `InstanceDefaultLogPath`; an empty value or `NULL` = a refusal with the hint `--move-dir`).
The engine returns these paths with a trailing separator; the tool trims one separator before validation (it does not trim a disk root, e.g. `D:\`).

**`--move-dir`.** Only with `--move new`. The directory must **already exist**: the tool does not create it. The `isdir` check on the client side is only a warning (the server may see another file
system, e.g. a container); the engine decides about existence, and its error is code 1. The directory must lie outside the repository and consist only of characters of the path whitelist (ASCII: letters, digits,
space and `_ . - \ / :`; no `..`, no trailing dot and space, no device names). A character outside the whitelist, including parentheses (`Program Files (x86)`), tildes, commas and Polish letters, gives a refusal with the hint
`--move-dir`. This also applies to the paths returned by the engine: when the user profile has characters outside the whitelist, the default paths for `new` and `--move existing` are refused, and the way out is
`--move new --move-dir <directory made of whitelist characters>` (overwriting an existing database with moving the files is not supported: delete the database manually).

**File names of the new database** do not contain text from the copy: `<database>_<number>_<6 hex>.<mdf|ndf|ldf>`. `<number>` (1, 2, …) is assigned by the tool over all files in the order of increasing `FileId` from the copy,
`<6 hex>` is one per run. The data file with the lowest `FileId` is `mdf`, the next data files `ndf`, the logs `ldf`. The `FileId` from the copy must be a number of 1–5 digits, numerically unique
(`007` and `7` is a duplicate). The logical name from the copy (only for the `MOVE` clause): `A-Z a-z 0-9 _ . $ # @ -` and spaces inside, 1–128 characters, no edge spaces, no duplicates after case folding.
Types other than data and log (FILESTREAM, in-memory), no data files or more than 64 files = a refusal (code 2).

**Origin of the copy (important with `new`).** Creating a database from a copy is not a check of its content: the copy may carry CLR objects and `TRUSTWORTHY` settings. The result contains
a warning about it. A copy from another machine requires `--allow-machine-mismatch`, and with a `--server` value different from the one in the sidecar also `--allow-missing-sidecar` (a separate refusal "the backup comes from a
different server"); these flags remove the identity check of the copy, so in this scenario the origin is confirmed only by the header (and the sidecar, if there is one). Recommendation: make `backup` with `--sha256` and transfer the copy together with the sidecar.

**Access mode of the new database.** The new database inherits the access mode from the copy. When after creation it is not `MULTI_USER`, it is not a failure: the result has the warning `the new database is in access mode <mode> (taken over from the copy)`; changing the mode is the user's decision (`ALTER DATABASE … SET MULTI_USER` manually).

**Result of `new`.** `created: true`, `undo_note` and `coordinator_notice` without a safety copy (`safety_backup_path`, `previous_state` and `rollback_command` have the value `null`). `undo_note` is the manual
`DROP DATABASE [AppDb]` (for an `ONLINE` database with connections first `ALTER DATABASE [AppDb] SET SINGLE_USER WITH ROLLBACK IMMEDIATE`) and the file directories; **the tool does not run it and removes nothing**.

**Order and codes.** Everything new (the file list of the copy, reading `sys.master_files`, the default paths of the engine, building `MOVE`) happens before the safety copy and the destructive step, so a refusal
is code 2. Code 1 means a failure after a change started; the only exception to "code 2 before a change" is described under `existing` above (a difference of the file layout after the safety copy = 1).
A failure of `new` after `RESTORE` has started: code 1, the tool reads the state and distinguishes "the read succeeded and there is no database" from "the read failed (state unknown)"; the message says that the database may
have been created (state: …), gives `DROP` for the `RESTORING` state or another one, and the file directories.

**`--dry-run`** keeps zero `sqlcmd` calls: the plan lists the steps (reading the file layout, comparison, building `MOVE`), but does not contain the `MOVE` list (it requires the engine).

Examples:

```
python3 db_snapshot.py restore --file /srv/h/db-copies/AppDb-pre-migration-20261122-102030-a1b2c3.bak --database AppDb --confirm AppDb --dir /srv/h/db-copies --move existing
python3 db_snapshot.py restore --file /srv/h/db-copies/AppDb-pre-migration-20261122-102030-a1b2c3.bak --database AppDb --confirm AppDb --dir /srv/h/db-copies --move new --move-dir /srv/h/db-files
```

### verify: checking a copy without restoring

```
python3 db_snapshot.py verify --file /srv/h/db-copies/AppDb-pre-migration-20261122-102030-a1b2c3.bak --dir /srv/h/db-copies
```

Checks an old copy of this tool before use, without `--confirm`, without an existing database and without a safety copy. **It changes nothing** (no engine call is a changing one; no file is written). Local engine only. The checks in this order:

1. Place: the file in the copy directory, outside the repository, not a link (as in `restore`).
2. The sidecar file: read by a strict parser, consistency of the file name, server and database (`--database` is optional: without it the database from the sidecar file; when given it must match). A missing sidecar file is a refusal; `--allow-missing-sidecar` skips checks 2 and 3 with a warning, and with `--offline` it is a refusal (with a missing sidecar file and without the engine nothing would be checked).
3. Size and SHA-256 hash against the sidecar file (the hash only when `backup --sha256` recorded it; without it a warning).
4. The engine (skipped with `--offline`): the engine responds (identity), `RESTORE HEADERONLY` (one set, a full backup, database, server, GUID, LSN and date matching the sidecar file) and `RESTORE VERIFYONLY ... WITH CHECKSUM`.

`--dry-run` prints the plan (code 3). The result: the first line is the status, then the path, the list of checks (`location`, `sidecar`, `size`, `sha256`, `engine`, `header`, `verifyonly`) with the result, and warnings; `--json` gives one document. The codes (separate from `restore`, because `verify` changes nothing): **0** all checks passed; **1** the copy is damaged or inconsistent (size, hash, header, `VERIFYONLY` rejected); **2** it could not be checked (a rule, a missing file or sidecar file, `--offline` without a sidecar file, the engine does not respond or returns an error on reading the header, a usage error); a header that the engine returned but that has a missing column, a value outside the whitelist or does not match the sidecar file is **1** (a foreign or changed file); a `VERIFYONLY` error after a successful read of the header is also **1**, even when the connection to the engine is to blame (the risk is small, because the header passed a moment earlier; when in doubt repeat the run); **3** `--dry-run` or a missing `sqlcmd` (does not apply to `--offline`). The engine must see the same directory as this computer (as with `restore`).

Verification on the engine: `--selftest`, tests on engine stubs and a run on a real SQL Server LocalDB 2019 (Windows, sqlcmd 15.0, integrated authentication, 26.11.2026): a good copy 0, `--offline` 0, `--dry-run` 3, a changed byte (hash) 1, an appended byte (size) 1, a damaged copy without a sidecar rejected by `VERIFYONLY` 1. Other engine configurations (full instances, Linux, container, go-sqlcmd, `--auth env`) are unverified. The name of the LocalDB instance in `--server` has at most 16 characters.

### prune: retention of copies

```
python3 db_snapshot.py prune --database AppDb --confirm AppDb --dir /srv/h/db-copies --keep 5
```

Removes old copies **only from the local directory** and **without contacting the engine** (it does not use `sqlcmd`, `--server` or `--auth`). `backup` and
`restore` remove nothing; removing is always a conscious decision with `--confirm` (the database name), also with `--dry-run`.

**What is "ours" (the only thing that may be removed).** A file directly in the directory (no recursion; over 10,000 entries = a refusal) that is a regular file
(not a link or a directory), has a name matching the pattern `<database>-<label>-<YYYYMMDD>-<HHMMSS>-<6 hex>.bak` and a **local** sidecar
(`<file>.bak.json`, also a regular file, `remote: false`) consistent with the name: database (case-insensitive), label, `file`, `size` equal to the size of the file
and `created_utc` in the format `YYYY-MM-DDTHH:MM:SSZ` equal to the timestamp from the name (the date must exist in the calendar). Everything else (foreign files,
a `.bak` without a sidecar, a sidecar of another database, sidecars of remote copies, `.tmp`, links, directories) is **skipped with a reason and never removed**.

**The rule.** A group is (database case-insensitive, label). In a group the N newest by `created_utc` stay (a tie is decided by the file name):
`--keep N` (1–1000), default 5, and for the label `pre-restore` 3; an explicit `--keep` overrides the defaults. The rest is removed, and with `--older-than-days D`
(1–36500) only those that are both outside the N newest **and** older than D days (counted from `max(created_utc, file mtime)`). A `created_utc` timestamp
from the future (over 5 minutes) = skipped. **A hard lock:** nothing whose `max(created_utc, mtime)` is younger than 1 hour (the copy may have
just been written). `--label` narrows to one label; without it the plan covers all labels of the database, also those named by hand (`--dry-run` warns).

**Removal.** Permanent (`unlink`, not to the trash; removes the file from the directory and frees the space, does not wipe the content from the medium). The order: `.bak`, then the sidecar
(an interruption leaves at most an orphan sidecar, which the next `prune` removes after an hour; an orphan is a local, valid sidecar for which the directory has
**no** entry `X.bak`, not even a link, a directory or `X.BAK`). Right before removing each file `lstat` again: a change of size, time or
kind = skipped (`changed-since-planned`). A failure of one file (e.g. no permission for a copy created by the SQL service account) does not stop the rest, and the sidecar
of a copy whose `.bak` could not be removed stays. The disappearance of a `.bak` meanwhile (a parallel `prune`) is not a failure.

**The result** (text: the first line is the status; `--json`): `status`, `database`, `dir`, `label`, `older_than_days`, `deleted` (names of the removed files, also the sidecars),
`kept` and `skipped` (elements `{file, reason}`; `skipped` limited to 50, the rest summarized by `skipped_total`), `failed` (`{file, reason}`, the text of the system error without paths),
`dry_run`. `--dry-run` prints `would_delete` and `warnings` instead of removing (code 3).

| `prune` code | Meaning |
|---|---|
| 0 PASS | The plan was carried out (an empty removal list is PASS too). |
| 1 FAIL | At least one file was **removed**, and then a removal failed or an exception or interruption stopped the run. Stderr: `pliki kopii zostały częściowo usunięte` (the tool's literal Polish line, "the copy files were partially removed"; there is no line about the state of the database here). |
| 2 BLOCKED | A refusal before the first removal (name, `--confirm`, directory, entry limit, numbers out of range) **or** nothing was removed despite removal errors (stderr: `żaden plik kopii nie został usunięty`, the tool's literal Polish line, "no copy file was removed"; with an exception or interruption before the first removal stderr has only `<Exception type>: message`). For `prune` code 2 means "directory unchanged". |
| 3 NOT_RUN | `--dry-run`. |

**Residual risk.** `prune` and a parallel `restore` of an old copy: the 1 h lock does not protect a copy older than an hour from removal between the check
and `VERIFYONLY`; do not run `prune` in parallel with `backup` or `restore`. Case-insensitive grouping merges `App` and `app` (on a case-sensitive
server these are different databases: the retention of one affects the other), and the group (database, label) **does not distinguish servers**: two local instances with the same database name and label share N. Moving a `.bak` to an archive leaves its sidecar, which after an hour `prune` removes as an orphan (and the sidecar may be needed for `restore`): move both files. An orphan is not checked again right before removal (the window of the plan); an interruption exactly between `unlink` and writing the result may lose the information about the removal. **Remote** copies (the sidecar in the state directory, the `.bak` on the server) are not removed.

## Timeouts

- `--timeout <s>` (backup and restore, default 600 s): every call that writes a copy (`BACKUP`, the safety copy)
  and `VERIFYONLY` with `backup`. Reading the header (`HEADERONLY`) has the limit min(`--timeout`, 120 s).
- `--timeout <s>` (verify, default 600 s): `VERIFYONLY`; reading the header (`HEADERONLY`) has the limit min(`--timeout`, 120 s), reading the identity 30 s. Exceeding the time gives 2 (nothing is changed).
- `--restore-timeout <s>` (restore, default 3600 s): `VERIFYONLY` of the restored copy and the destructive batch.
- Reads of the identity and the state have a limit of 30 s (the shorter of the limits).
- After a timeout (`TimeoutExpired`) or an interruption of the client AFTER a change has started, the state of the database is uncertain, not the result (a timeout of a read before a change gives 2). The tool ends with code 1
  with the state that was read. An interruption in the middle of reading the state (a second Ctrl-C) gives the state `unknown`; the message contains the path
  of the safety copy.

## Exit codes

| Code | Status | Meaning |
|---|---|---|
| 0 | PASS | The operation was carried out and checked. |
| 1 | FAIL | The operation **started a change** (the first `BACKUP`, `ALTER` or `RESTORE` call) and failed; **the state of the database may have changed**. Stderr contains the line `stan bazy mógł się zmienić` (the tool's literal Polish line, "the state of the database may have changed"). |
| 2 | BLOCKED | **The database untouched** (with `restore --move`: also the refusals of the file list, paths and `--move-dir`; the only exception is a difference of the file layout after the safety copy in `existing`, code 1). A refusal (validation, host, `--confirm`, file, sidecar, identity, header, sha256, state of the database) or an execution error **before** the first changing call (reading the state, identity or header, `VERIFYONLY` of the copy before restoring). Also an argument syntax error. |
| 3 | NOT_RUN | `--dry-run` or a missing `sqlcmd` in `PATH`. |

There is one rule: code 1 only after a change has started, code 2 before it. A failure of `BACKUP` (the copy file may have been created) is code 1. This applies to `backup` and `restore`; `verify` changes nothing and has its own codes (the section "verify": 1 is a damaged or inconsistent copy); `prune` changes files, not the database, and has its own table of codes in the section "prune".

The difference from `ui-verify`: there 1 means a detected difference, here 1 means a failure of the operation after a change of the database started.
Read the code together with stderr.

An example of a refusal (code 2, the database untouched):

```
python3 db_snapshot.py restore --file /srv/h/db-copies/AppDb-pre-migration-20261122-102030-a1b2c3.bak --database AppDb
```

stderr: `Refusal: rule confirm: --confirm must repeat the database name exactly`, code 2.

An example of an error before a change (code 2, the database untouched): `SqlFailure: RESTORE VERIFYONLY failed (rc 1): …`. The copy is
damaged or foreign, so restoring does not start. No line `stan bazy mógł się zmienić`.

An example of a failure after a change (code 1): stderr contains `SqlFailure: RESTORE DATABASE did not finish cleanly (…)`, the state read
after the error, the path of the safety copy and the line `stan bazy mógł się zmienić`. First read the state of the database and the description,
then use the safety copy from the message (see "The way back").

An example of NOT_RUN (code 3): `--dry-run` prints `NOT_RUN` and the plan; a missing `sqlcmd` gives `NotRun: sqlcmd was not found on PATH; …`.

## Security model

- **Only a local host for restore.** Local hosts: `localhost`, `.`, `(local)`, `127.0.0.1`, `::1`, `[::1]`, `(localdb)\<instance>`,
  also with a port and an instance (`localhost\SQLEXPRESS`, `localhost,1433`). The full syntax: `host(\instance)?(,port)?`, instance
  `[A-Za-z0-9_$#-]{1,16}`, port 1–65535. Prefixes (`tcp:`, `np:`, `lpc:`), `0.0.0.0`, `127.1` and a trailing dot are a refusal.
  `localhost.evil.example` and `127.0.0.2` are foreign. `.\SQLEXPRESS` differs from `.` (the instance is part of the identity).
- **A remote backup only explicitly.** It requires `--allow-host <host>` (an exact match, repeatable), `--dir` (a path on the server)
  and `--server-os windows|linux`. The platform of the paths is `--server-os`; `realpath` and the `.git` check are skipped, because the path
  is on the server. The sidecar is written locally in the state directory, and the result marks "remote host; path not verified locally".
- **A refusal of restore on a remote host** is always, also with `--allow-host` (there is no such option for restore).
- **A system database** (`master`, `model`, `msdb`, `tempdb`, `distribution`, `mssqlsystemresource`, regardless of letter case) is rejected.
  Database name: `[A-Za-z0-9_]{1,128}` (ASCII). Label: `[a-z0-9-]{1,40}` (ASCII).
- **Login data** only from the variables `SQLCMDUSER` and `SQLCMDPASSWORD` (`--auth env`, the default outside Windows) or from the Windows login
  (`--auth integrated`, the default on Windows). The password never lands in the process arguments, the output or the sidecar. The output is
  masked (also the variants URL, JSON, base64, UTF-16LE). A missing variable in the `env` mode is a refusal (code 2) with the name of the variable.
  `--auth integrated` passes to the `sqlcmd` process only the variables from the whitelist (`PATH`, system ones, `LC_*`), no `SQLCMD*` at all.
- **The child process `sqlcmd`:** `shell=False`, a minimal environment, the working directory is a private empty directory 0700, created
  for the time of the run and removed after it (not the directory of the project, of the copies or the shared `/tmp`).
- **`--confirm`** must equal the database name. It protects against a mistake, not against a malicious call.
- **The safety copy** (`pre-restore`) is the default. `--no-safety-backup` is risky: no way back after a mistake.
  The result contains a warning.
- **`--allow-missing-sidecar`**: restore without the sidecar file. The identity of the header is checked against the target engine, and the result has a warning.
- **`--allow-machine-mismatch`**: consent to a copy from another machine or to an engine on another machine (e.g. a container, a tunnel).
  Without this flag a refusal. The flag applies to the header and the sidecar as well as to the machine name of the engine.
- **Copies outside the repository.** The directory must not lie in a tree with `.git` (also in a worktree and a submodule). The default directory is
  Linux `$XDG_STATE_HOME/db-copies` or `~/.local/state/db-copies`, macOS `~/Library/Application Support/db-copies`,
  Windows `%LOCALAPPDATA%\db-copies`. Paths: ASCII only, absolute, without `..`, without characters outside `[A-Za-z0-9 _.\-\\/:]`,
  without a trailing space or dot in a segment, without NTFS streams, without device names. A default directory with an apostrophe in the name of the
  user is rejected. The refusals `dir-outside-repo` and `server-path-charset` suggest using `--dir`.
- **The copies contain personal data and are not encrypted.** Keep them outside the repository; `backup` and `restore` do not remove them, and old copies are removed by a manually invoked `prune` (with `--confirm`).
- **The sidecar is untrusted data**: a limit of 64 KB, a strict schema (unknown keys = a refusal, a duplicated key = a refusal),
  no paths from it are read. The `sha256` field must have the form of 64 hex characters.
- **The copy file must not be a symbolic link** (the `realpath` of the file must point to this file in the copy directory).

## Path as seen by the server

The path of the copy is a path of the **server**, not of the client. For a local instance on the same machine it is the same directory.
A server in a container, under another account (e.g. the SQL service account) or with another view of the file system will not see the home directory of the client.
The directory is created with mode `0700`, so such an account will not read it. Then prepare a directory accessible to the server process
and give it in `--dir`. A missing file after `backup` gives code 1, not a silent success.

## Limits

- A new database (that does not exist) is created only by an explicit `restore --move new`; without `--move` restore requires an existing database and uses the paths from the copy. It does not change the database name on restore.
- FILESTREAM, in-memory files and files other than data and log are not supported in the `existing` and `new` modes.
- It supports only a single full backup set. A file with many sets is a refusal on restore and an error on backup.
- `RESTORE … WITH REPLACE` in the `FULL` mode breaks the chain of log backups. A warning in the result; the decision belongs to the administrator.
- `CHECKSUM` requires a copy with checksums. A copy without checksums (a foreign one) gives a `VERIFYONLY` error before a change, i.e. code 2.
- `VERIFYONLY` does not prove that `RESTORE` will succeed on another version of the engine.
- Retention only manual (`prune`): no schedule, only local copies of this tool; the tool does not make copies of other engines or of files outside the database.
- `--no-verify` skips `VERIFYONLY` on backup; the result has `verify: skipped`.
- Output of the tool: stdout and stderr are switched to `encoding=utf-8, errors=replace`, so the output is UTF-8 regardless of the code page of the
  console (also with redirection on Windows: cp1250, cp852); the switch also applies to the streams passed to `main`. The output of `sqlcmd`
  is decoded with `errors=replace` according to the local code page (without `-f`), so characters outside it do not break the run.
- The parser of the `HEADERONLY` table is strict: after the data there may be only `(N rows affected)` with a number equal to the number of rows;
  any other text = a refusal before a change. The tabular mode has the row width `-w 65535`.

## Mapping from local project scripts

You re-point the project scripts (PowerShell) to the tool after the release. The parameters map like this:

| Project script | db_snapshot.py |
|---|---|
| `-Label <label>` | `--label <label>` (only `[a-z0-9-]`, up to 40 characters) |
| `-Restore <file> -Force` | `restore --file <file> --confirm <database>` (without `--confirm` a refusal) |
| `-WhatIf` | `--dry-run` (code 3, does nothing) |

Differences: `--confirm` must be the database name, not just `-Force`. The safety copy by default.
Exit code 1 in this tool means "the state may have changed", not "a difference detected". Code 2 means "the database untouched".

## Information for the coordinator

The result of `backup` and `restore` contains the field `coordinator_notice`: in Polish, with the database, server, label, path,
size, UTC time, the undo command (without secrets) and warnings: a test database is a shared
state, the copy may contain personal data and is not encrypted. For `restore` the block also contains the path of the safety
copy and the command to go back. Paste this block to the coordinator of the test environment before the write and before the rollback.
The `--json` flag returns the same fields in machine form.

Run the undo command from the block from the directory of the script or with the full path to `db_snapshot.py`, with the prefix `python3`.

## A password without a trace in the shell history

Do not type the password in the arguments or in `export SQLCMDPASSWORD=…` on the command line. Set it with a prompt without echo:

```
read -r SQLCMDUSER
read -rs SQLCMDPASSWORD
export SQLCMDUSER SQLCMDPASSWORD
python3 db_snapshot.py backup --database AppDb --label pre-migration --auth env
unset SQLCMDPASSWORD SQLCMDUSER
```

An alternative: a secret manager that injects the variables into the process. On Windows use `--auth integrated`
(without variables) and the same Python interpreter.

## Verification status on the engine

The live test (S7), 22.11.2026. Environment: SQL Server LocalDB 2019 (15.0.4382.1) under Windows, `sqlcmd` 15.0 with ODBC Driver 17,
integrated authentication (`--auth integrated`). Only fresh test databases were tested, the copies in the user's directory.
The acceptance expected `sqlcmd` 18 or go-sqlcmd; this test was run on 15.0, so those versions remain unverified.

| # | Point | Result | Description |
|---|---|---|---|
| 1 | `-x` and `-X` versus the `sqlcmd` commands (`:!!`, `:r`) | PASS (tool); INFO (sqlcmd) | Under `-X` sqlcmd prints the error "ED and !!<command> commands, startup script, and environment variables are disabled". Under `-x` an attempt of `:!! echo` in `-Q` gave no output of the command (rc 0), so the behavior of `-x` is ambiguous. The tool does not rely on `-x`: the query is one line built from validated identifiers and paths (control characters and a new line rejected), so the `:` commands of sqlcmd cannot be injected. |
| 2 | Whether `-X` disables reading `SQLCMDPASSWORD` | INFO (confirmed) | Under `-X` sqlcmd asks for the password from the console despite the variable; without `-X` it used the variable. That is why the tool does not use `-X`. |
| 3 | The format of `RESTORE HEADERONLY` in `-W -s "\|" -w 65535` | PASS | One row, 56 columns, all required columns present, the line `(1 rows affected)` present, `BackupType` = 1. The same parser also copes without `-w` on this version, so `-w 65535` is a safeguard, not a requirement. |
| 4a | State of the database after an interrupted `RESTORE` | INFO (behavior of sqlcmd) | A database of about 480 MB; the client killed after 0.4 s in the destructive batch (a full restore takes about 1.3 s). The database stays `RESTORING` with `SINGLE_USER` and does not come back by itself (checked after 2 s and after 8 s). |
| 4b | Manual return from the safety copy | PASS | `RESTORE DATABASE … FROM DISK = N'<copy>' WITH REPLACE, RECOVERY, FILE = 1` restores `ONLINE` and `MULTI_USER`. Confirms that the tool rightly does not blindly execute `MULTI_USER`. |
| 4c | Failure of a middle step of the batch with `TRY/CATCH` (a missing copy file; errors 3201 and 3013) | PASS | `sqlcmd -b` returns code 1, both messages are in the output, after the failure the database is `ONLINE` and `MULTI_USER`. |
| 5 | The batch with `TRY/CATCH/THROW` compiles and works as described | PASS | The `CATCH` block with `THROW` compiles and works. An error of level 16 on `ALTER … SINGLE_USER` was not a separate test case (see the conclusions). |
| 6 | Permissions to the copy directory | PASS (LocalDB, user account); NOT_RUN (full instance, Linux, container) | LocalDB writes and reads copies in the user's directory. |
| 7a | Text of the login error message | PASS | The message contains the login name (`Login failed for user '<login>'`); the password was not printed. |
| 7b | `-C` on Linux | NOT_RUN | The test did not run on Linux. |
| 7c | Stability of the LocalDB identity after a restart of the instance | NOT_RUN | The instance was not allowed to be stopped. |
| — | Acceptance: backup → change → restore through the tool | PASS | The state returned to the original one, the safety copy was made, the database `ONLINE` and `MULTI_USER`; the undo commands with `--server`/`--dir` are in the result. |

Cleanup: the test databases removed; after the test no test databases and no `sqlcmd` processes; the test directory removed.

### Conclusions for the user

- **Do not use `-X` with `--auth env`.** Under `-X` sqlcmd does not read `SQLCMDPASSWORD` and asks for the password from the console. The tool does not use `-X`; do not add it by hand.
- **After an interrupted `restore` the database stays `RESTORING` with `SINGLE_USER`** and does not come back by itself. The tool will not fix it (it refuses `restore` from a state other than `ONLINE`). Restore it manually from the safety copy (the path from the message or the `safety backup:` line on stderr), on the server with an account that has the `RESTORE` permission:

  ```
  RESTORE DATABASE [AppDb] FROM DISK = N'<copy directory>\AppDb-pre-restore-….bak' WITH REPLACE, RECOVERY, FILE = 1
  ```

  The default copy directory on Windows is `%LOCALAPPDATA%\db-copies`. Then read `state_desc` and `user_access_desc` of the database; the expected values are `ONLINE` and `MULTI_USER`.
- **`-w 65535` stays.** The wide tabular mode protects the `HEADERONLY` parser from a row wrap, although on this version the parser also works without it.
- **An error of level 16 on `ALTER … SINGLE_USER` with `-b`** remains to be checked separately (point 5 of the previous list was not tested separately).
- A change of the version of `sqlcmd`, the engine or the system requires a new live test; the scope of the verification is described by the table above.

### S1 probes: the engine and `restore --move` (23.11.2026)

Environment: SQL Server LocalDB 2019 (15.0.4382.1, Express), `sqlcmd` 15.0, integrated authentication, temporary databases and directories cleaned up after the run. Evidence: `docs/probes/t6-s1/evidence-2026-11-23.md`.

| Fact | Result | Scope |
|---|---|---|
| 1. `RESTORE … WITH REPLACE` without `MOVE` onto an existing database | PASS within the scope of the probe | A copy of **another** database (the same file structure, different paths) restored onto an existing database uses the paths from the copy, not from the target database, and when their directory does not exist it fails in the planning phase (errors 5133, 3156, 3119, 3013); the database stays `ONLINE` with the original files. The probe executed a bare `RESTORE`, **not** the batch of the tool. |
| 2. `REPLACE, MOVE` onto the current paths | PASS | The files (`.mdf`, `.ndf` in a separate `FILEGROUP`, the log) are overwritten in place: `physical_name` unchanged, no orphans, data in both groups unchanged. The data were not changed between the copy and the restore, so this does not prove that `RESTORE` restored anything (that is the subject of K8(b)). |
| 3. `RESTORE FILELISTONLY` in the mode `-W -s "\|" -w 65535` | PASS | 22 columns (`LogicalName`, `PhysicalName`, `Type`, `FileGroupName`, `Size`, `MaxSize`, `FileId`, … `TDEThumbprint`, `SnapshotUrl`), `Type` `D` and `L`. The order of rows **is not** the order of `FileId` (e.g. 1, 3, 2) and differs from `sys.master_files`; the parser points to the columns by the header name and does not depend on the order of rows. |
| 4. `InstanceDefaultDataPath`, `InstanceDefaultLogPath` | PASS | Values non-empty, with a trailing separator; on LocalDB they point to the user profile directory. |
| 7. A path with Polish letters in `sqlcmd` | PASS (partially) | `sqlcmd` and the engine accepted such a path (`BACKUP`, `RESTORE VERIFYONLY`), but the messages of the engine reach the console garbled. The ASCII whitelist stays unchanged. |
| 10. An edge space in the logical name | PASS (part) | The engine trims it already at `CREATE DATABASE` (only this case was examined, not `ADD FILE` or `MODIFY NAME`). The validator "no edge spaces" protects against an untrusted copy. |

**NOT_RUN (unverified):** the LocalDB of another user (the name of the server and machine in the header of a copy from another account); a restricted login (permissions to `FILELISTONLY`, visibility of `sys.master_files`); TDE and copies from a newer version of the engine;
foreign files or orphaned files in the target directory with `new`; a database in the `RESTORING` state after a failed `new` (`ALTER`, `DROP`), a database with a snapshot; copies created by the SQL service account; a copy of **the same** database after its files were moved
(fact 1 was checked on a copy of another database; `existing`, which always emits `MOVE`, is resistant to this difference by construction); different file sizes in the copy and the database; a copy from another file layout.
**K8(b), a live test of the new code (LocalDB 2019, 23.11.2026; evidence `docs/probes/t6-k8/evidence-2026-11-23.md`), PASS:** `existing` with a data change after the copy: the data come back (1/1), `physical_name` unchanged, no orphans, the safety copy is made; `new` with `--move-dir`: code 0, files only in the given directory; `new` without `--move-dir`: code 0, files in the default directories of the engine (the user profile), after `DROP` without files; `new` with a nonexistent `--move-dir`: code 1, the database was not created, the message "No database was left"; `none` on a copy with nonexistent paths: code 1 (error 5133), after the failure the database `ONLINE`/`MULTI_USER` and the data unchanged (in this case `ALTER … SET MULTI_USER` from the `CATCH` block of the batch succeeded; that it will always be so is not proven); `none` unchanged (code 0, the data come back). Not examined: the remaining NOT_RUN items of the table (the LocalDB of another user, a restricted login, TDE and a newer version of the engine, foreign files in the target directory, a `RESTORING` database after a failed `new`, copies from the SQL service account, a copy of the same database after its files were moved).
