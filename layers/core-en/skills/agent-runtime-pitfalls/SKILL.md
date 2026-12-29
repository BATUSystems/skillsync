---
name: agent-runtime-pitfalls
description: Confirmed pitfalls of the agent environment (zsh, scratchpad, background processes, npm, Django/Angular tests, evidence, worktrees) and how to avoid them. Read before scripts and tests.
---

# Pitfalls of the agents' working environment

Every rule comes from a real failure. When a rule stops
fitting the environment, fix it here instead of working around it.

## Shell (the user's zsh with aliases)

- **`cp`, `mv`, `rm` may be aliases with `-i`.** The command asks "overwrite?" and in a script
  without a terminal it waits forever. In scripts of subagents use `command cp -f`,
  `command mv -f`, `command rm -f` (two shells hung on
  `cp -i` when restoring a file from a copy after a mutation test).
- **`ls` may be an alias to `lsd`** with colors and icons — the output is not suitable for
  parsing. For file lists use `command ls -1`, `find` or `git ls-files`.
- **zsh does not split unquoted variables into words.** `env $ENV cmd` (when
  `ENV="A=1 B=2"`) passes one argument, and `${3:+--option "$3"}` gives one word
  `--option text` — the command gets a wrong argument and fails or silently ignores the option
  (`az boards work-item update` with a comment was not executed,
  and `env $ENV` did not set the variables). Pass environment variables directly before the command,
  build optional options in an array (`args=(--option "$x"); cmd "${args[@]}"`) or use
  `${=VAR}` deliberately. The same in loops: `for x in "a b"; do set -- $x` does not split `x`
  (no `SH_WORD_SPLIT`); write `set -- ${=x}` or separate calls (`skillsync claim` returned BLOCKED with correct data).
- **A security check of the host can reject a command with an expansion specific to zsh** before it is executed.
  Rewrite it into explicit arguments the check can read. When the refusal concerns the operation itself and not the notation
  of the command, do not work around it, report it to the user.
- **`command` is a shell builtin — `xargs` will not run it** (`xargs: could not
  run command 'command'`); aliases do not work in `xargs` anyway, so give an absolute
  path: `xargs -0 -I{} /usr/bin/cp --parents {} <target>/` (effect: a snapshot of the
  worktree without the new files).
- **An unquoted glob in an argument ends the command in zsh** (`grep --include=*.cs …` →
  `no matches found`, the command is not executed). Quote it: `--include='*.cs'`, `'*.md'`.
- Mutation tests (deliberately breaking a file) always end with restoring through `git checkout --
  <file>` or `command cp -f`, and before the commit check `git diff`. Working copies of mutations
  (scripts, subagents) save in the scratchpad or in the worktree directory, never directly in `/tmp`:
  a copy of `prototype.py` in `/tmp/x` broke a Skillsync test that assumes `/tmp/x` does not exist
  (`tests/test_skillsync_knowledge_init.py:97`).
  When the restore hangs (`cp -i`) or the script is interrupted, **the mutant stays on the disk**:
  before further work compare the file with the copy (`diff -q`) or `git diff`, do not assume the initial state.
- **zsh: `=====` as an argument and backticks in `echo "…"`.** A string starting with `=` (e.g. the separator `echo =====` or `print ======`) is expanded by zsh like `=command` and ends with a `not found` error (zsh strips the first `=`); the following commands in the `&&` chain are not executed. In the quotes of `echo "…"` backticks around a name and `$(…)` execute the command instead of printing the text (a description with the name of a command in backticks started that command). Write the separator as `printf '%s\n' '-----'` or `echo '====='` in apostrophes, and pass text with backticks in apostrophes or through `cat <<'E'`.
- **An MSYS shell (e.g. Git Bash on Windows) rewrites arguments that look like POSIX paths.** An argument starting with `/`
  (a path in an API, a path on a remote server, a tool switch) reaches the native program as a Windows path. Turn the conversion off
  for that command: `MSYS_NO_PATHCONV=1 <command>` (Git Bash; in plain MSYS2 `MSYS2_ARG_CONV_EXCL='*'`).

## Scratchpad and session tools

- **The session scratchpad (`/tmp/claude-…/scratchpad`) disappears on a restart or resume of the
  session** — together with the tools installed there (`func`, `azurite`), the logs and the working
  files. Before a run check the tools (`<tool> --version`), and before using a
  file check that it exists: `az repos pr create --description "$(cat <file>)"` with a nonexistent
  file created a PR with an empty description. Install tools needed repeatedly
  in a durable directory (e.g. `~/.local/share/agent-tools`) or recreate them at the start.
  `/tmp` is tmpfs: a power failure clears the scratchpads of all sessions at once. Keep evidence and copies
  of runs in the repo (`.skillsync/runs/`, ignored) or in the worktree (after a failure the scratchpads of the cards and of the dispatcher were lost, the evidence survived in
  `.skillsync/runs`).
- **The chrome-devtools MCP connects to `127.0.0.1:9222`** and without a running Chrome returns
  `Could not connect to Chrome`. Start it in the background for the time of the check:
  `google-chrome-stable --headless=new --remote-debugging-port=9222
  --remote-debugging-address=127.0.0.1 --user-data-dir=<directory outside /tmp>`, and after the check
  stop the process and check the port (`ss -ltn`); the browser lease covers port 9222 as well.
  **First check who holds the port** (`ss -ltnp 'sport = :9222'`). If 9222 on 127.0.0.1
  is held by the user's browser, the headless one gets only `[::1]:9222`, and the MCP controls
  **the user's real Chrome** (opens tabs in it). Then do not use the MCP. Start your own
  headless on another port (e.g. 9333) and control it through CDP. Do not touch the user's tabs,
  and close one that was opened by accident.
- **Do browser screenshots and readings in a separate profile without extensions** (`--user-data-dir=<empty directory>`),
  and verify colors from tokens and computed styles (`getComputedStyle`), not from a screenshot. An extension
  changing the theme (e.g. dark mode) recolors the page and falsifies the screenshots, so a "wrong color" may be
  an effect of an extension in the profile and not a bug of the page. The user's profile has such extensions.
- **`chrome --headless=new` has a minimum window of 500 px.** Screenshots and layout measurements narrower than 500 px (a phone 360-420 px,
  `@media`/`@container` rules below that width) lie: `--window-size=360,800` is ignored and `window.innerWidth` stays 500, so
  the breakpoints do not fire and the test comes out falsely green. Down to 360 px use `chrome-headless-shell` (from the playwright or puppeteer cache,
  e.g. `~/.cache/ms-playwright/chromium_headless_shell-*/`) and confirm the width by reading `window.innerWidth` before measuring.
- **`python3 -m http.server` does not disable the browser cache.** Chrome then serves the old
  `prototype.js`/CSS after the file changed. The effect is a false red or a false green
  on a repeated test. Before measuring turn on `Network.setCacheDisabled({cacheDisabled: true})` through CDP
  or open the file with the parameter `?v=<mtime>`.
- **The default `node`/`npm` in the shell may be old** (npm 16 from the default nvm alias), and the project
  requires Node 22 (`.nvmrc`). Set PATH absolutely in the same command:
  `PATH=$HOME/.nvm/versions/node/v22.<x>/bin:$PATH npm …` (`nvm use` does not survive between
  tool calls).
- **`python3` from PATH may be a pyenv without the needed modules** — scripts with PyJWT fail on
  the missing `jwt`, and scripts with `import yaml` can fail on `No module named 'yaml'`.
  Pass `PYTHON=/usr/bin/python3` to test scripts (Linux; first check that this
  Python has the needed modules). The user's main machine has PyYAML also in pyenv 3.11.8, but
  that Python has no `ssl` module, so `pip` will not download from the network; on other machines keep checking.
- **An active virtual environment changes the interpreter chosen by version number.** `python3.11` from PATH can then be the
  interpreter of the environment, e.g. one built without `ssl`: a test is skipped and the run has to be repeated. Before a test run
  give the interpreter by its full path and write to the log the result of `<python> -c 'import sys, ssl, yaml; print(sys.executable, sys.version)'`
  (an import error = change the interpreter before the run); a skip because of a missing module is `NOT_RUN`, not a pass.
- **Run `skillsync` directly** (the uv shim has its own interpreter, the project's active `.venv`
  does not interfere with it); do not call it through `/usr/bin/python3`: with a uv installation
  the system Python does not see the package and ends with
  `ModuleNotFoundError: No module named 'skillsync_workflow'`.
- **A GUI/IDE started through `systemd --user` (e.g. a restored KDE session) does not have the PATH from the shell
  rc** — among others `~/.local/bin` is missing, so the extension or agent gets
  `spawn skillsync ENOENT`, while in the terminal everything works. How to recognize it: the parent of the IDE process
  (`ps -o ppid= -p <pid>`) is `systemd --user`, the PATH is as in `systemctl --user show-environment`.
  Call tools from `~/.local/bin` by an absolute path or with a PATH that has the fallback
  directories appended at the end (`~/.local/bin`, `~/bin`, `/usr/local/bin`); do not read the PATH from the login
  shell — it executes the rc and offline can hang (lesson
  `docs/lessons/path-hosta-z-systemd-user.md`).
- **`pgrep -f` and `grep` catch their own shell** when the pattern is in the text of the command. Count with `pgrep -f '[p]attern' | wc -l` (a bracket on the first letter of the pattern),
  and check that a process belongs to a directory in `/proc/<pid>/cwd`.
- **The session clock drifted from the machine.** A time "from the head", from the context of the conversation or from a timestamp in a message may be shifted by hours (a drift of about +2 h in a run state). Every time written into a plan, checkpoint, state or report take from `date` (e.g. `date +%H:%M`, `date -Iseconds`) or from the source that gave it; do not estimate and do not copy it from the previous message.

- **Glob and Grep do not see skills linked into a project.** Skills in `.claude/skills/` and `.github/skills/` are links (or copies) of the library, and the search tools of the host do not traverse them, so a "no such file" result may be false. `Read` with the full path of the file works; look for the list and content through `command ls -1`, `find -L` or `Read`.
- **The editing tool of the host saves a file with mixed line endings (CRLF/LF) with LF only**, so one small change rewrites the endings in the whole file and the diff shows every line. For files with mixed line endings check the endings after the edit (`git diff --stat`, `file <file>`) or edit with a byte-level script that checks the number of replacements.
- **A literal `\0` in a byte-level edit script inserts a NUL byte** into a text file saved by a byte-level script (the character sequence `\0` in the replacement text is interpreted as NUL). The file stops being text, and the diff and the tools reject it. In `str.replace`/`bytes.replace` a raw string is enough, but the replacement template of `re.sub` interprets `\0` also in a raw string (double the backslash there), and after saving look for NUL (`grep -c -P '\x00' <file>`).
- **PowerShell: a here-string in quotes (`@"…"@`) treats the backtick as an escape character.** A backtick before the letter `t` gives TAB, before `a` BEL, and before another letter it disappears, so markdown with inline code saved this way loses the backticks or gets control characters (found only in review). Save content with backticks with the write tool or with a here-string in apostrophes (`@'…'@`), and after saving check the file for control characters.
- **A link (junction) of `node_modules` to another checkout does not isolate the installation of dependencies.** A build script that always runs the dependency installation will install them through the link in the source directory, and when interrupted it leaves it in a partial state (`.staging`) for all sessions. In a fresh worktree install dependencies locally (or skip the install step if the script allows it); allow the link only for a directory the tools do not write to.
- **The interpreter of `uv run --with …` is temporary.** A remembered path (e.g. `sys.executable`) disappears after
  the command ends, and a scenario script may then give empty exit codes without an error. When the interpreter is to be
  called later, create a lasting environment (`uv venv`, `uv pip install --python …`) and treat an empty exit code as a failure.
- **Save screenshots from browser tools in the run directory.** Without an explicit path or with a relative one the file lands in the working
  directory of the tool, often the repo root, from where it gets into a commit or gets lost. Give an absolute path under `.skillsync/runs/<run-id>/`,
  and after the check look at `git status`.
- **`python -I` ignores the `PYTHON*` environment variables, including `PYTHONIOENCODING` and `PYTHONUTF8`.** A script run in isolated mode
  falls back to the system encoding and on Windows can fail with `UnicodeEncodeError` despite the variable being set. Set the encoding in the script
  (`sys.stdout.reconfigure(encoding='utf-8')`, the same for `sys.stderr`) or pass the `-X utf8` option.
- **`python -I` also hides user packages.** Isolated mode turns on `-s`, so a module from `pip install --user` (e.g. PyYAML) does not
  import although it does without `-I` (seen on Windows; the option works the same on every system). For your own, trusted harness
  `-P -X utf8` is enough (`-P`, from Python 3.11, does not add the script directory to `sys.path` but keeps the `PYTHON*` variables and
  user packages); with untrusted data keep `-I` and install the dependency in a virtual environment.
- **Replacing `HOME` (on Windows `APPDATA`) in a test moves the user package base too**, so a subprocess loses the dependencies from
  `pip install --user`. Read the base before the replacement (`python -c 'import site; print(site.getuserbase())'`) and give it to the
  subprocess in `PYTHONUSERBASE`; with `-I` user packages are off anyway.

## Processes

- **Look for processes by working directory, not by name pattern.** `pgrep -f` catches its own
  shell, whose command line contains the sought text (false alarms), and misses processes
  with a name other than the guessed one (a card was looking for `sed -i`/`ng test`, and `cp -i` was hanging).
  Pattern: `for p in $(pgrep -f '<pattern>'); do echo "$p $(readlink /proc/$p/cwd) $(ps -o etime=,stat= -p $p)"; done`.
- **`cat > file` without a redirected input waits forever for stdin**, the command
  goes to the background after the time limit and a hanging `zsh -c …` with `cat` stays. Save files with
  the write tool or a heredoc (`cat > file <<'END'`). When cleaning up such a process, kill
  the parent shell first, then `cat` — closing `cat` alone lets the shell execute
  the rest of the planned command (e.g. the same file edit a second time).
- **An ad hoc script with a `while` loop or without a memory limit can eat all the memory of the station** (incident: a loop
  without incrementing the index in one branch appended to a list endlessly, the process grew to over ten GB outside
  `systemd-run`, the OOM killer killed it and restarted the station; effect: lost temporary directories of other sessions).
  Save the script with the write tool (not a heredoc with loop code), prefer `for`/`enumerate` loops with
  an explicit upper bound and run `timeout 60 systemd-run --user --scope -q -p MemoryMax=1G python3 file`.
  **After the time limit the Bash tool does not kill the command, it moves it to the background**: a command that went
  to the background after the limit is a signal for an immediate `TaskStop` (or a kill by PID), not for waiting.
- End only the processes you started yourself, by PID, after checking the cwd and the parent
  (`ps -o ppid=`). Never `pkill`/`killall` by pattern — it kills the tests of other sessions.
- Run a long test run in the background with the log to a file and `timeout`; end it only after
  checking that it really hangs (state `S` without progress in the log), not that it is in progress.
- **A background chain must not start a timing measurement on a shared machine by itself.** `preparation && measurement` starts the
  measurement without checking that the machine is free, also when someone else's run started meanwhile. End the chain before the
  measurement and start the measurement with a separate command after reading processes and load (in a session with a dispatcher after
  `LEASE GRANT`). A measurement that overlapped another run: stop it by your own PID, discard the result and repeat.
- **Report the PID of the test process, not of the wrapper.** `nohup`/`zsh -c` ends at once and leaves
  the chain `zsh -c` → `timeout` → `python -m pytest`; the reported PID of the wrapper "does not exist", and
  counting processes by a pattern gives three "runs" instead of one (twice the PID of
  the wrapper, once a false alarm about three parallel runs). Give the PID from
  `pgrep -f 'venv/bin/python -m pytest'` and its cwd.
- **Take the time limit of a long run from a measurement.** Set `timeout` to the measured time of the previous run with a margin;
  when there is no measurement or the run does not fit in the limit of the tool, split it into parts (modules) with a separate log
  and exit code. After a cut by the limit the rest is `NOT_RUN`.
- **A run on Windows started from an ssh session may die after the disconnect**, also through `Start-Process`
  (observed). Keep the session until the end of the run (`Wait-Process`) or create the process outside it
  (`Invoke-CimMethod -ClassName Win32_Process -MethodName Create`). After 1–2 minutes check the processes and the growth of the logs;
  the waiting ends not only on the final line of the log, but also when the processes disappear.
- **A loop waiting for the end of a remote run must not depend on the exit code of a check of a disappearing artifact.** After the resource is released the
  files of the run disappear, the command over ssh ends with code 1 and an `until ssh …` loop never ends, so the release of the resource is late. The remote
  command must end with code 0 and print the state as a word (running, finished, no artifact); the loop ends on finished and on no artifact, reports an ssh
  error (code 255) after a few attempts and has an upper time limit. A missing artifact without a log with an exit code is not a pass.
- **A `perl -e 'alarm …; exec …'` limit in front of `uv run` may not stop the run** (observed on macOS: the run went on after the limit). Check the limit
  first with a short probe (a few seconds and `sleep` in the same chain of commands); when it does not work, use a supervisor that ends the whole process
  group after the time, and confirm by PIDs that nothing is left.

## Permanent deletion and the protective hook

- **To the trash, not permanently.** Instead of `rm -r`, `command rm -rf`, `git clean -fd` and `git worktree remove --force` use `trash -- <paths>`
  or `git worktree remove <path>` (without `--force`; report a dirty worktree to the user). Temporary directories, the scratchpad and
  reproducible directories (`node_modules`, `__pycache__`, `dist`, `build`) you remove with a plain `rm -r`.
- **The hook `guard-commands.py` refuses the rest** (projects with the skill `feature` or `dispatch`) and gives a ready trash command. It is a net
  against a mistake, not a prohibition: when a permanent deletion is really needed, **ask the user in the choice window** (AskUserQuestion),
  and after consent repeat the command with the prefix `SKILLSYNC_GUARD_EXCEPT='<reason and quote of the consent>' <command>`. The hook appends a line to
  `.skillsync/hook-exceptions.jsonl` (command, time, reason). You add the prefix only after consent; a subagent reports the matter to the main session. The prefix with `bash -c '…'` covers the whole inner text, so do not combine in it deletions for which there was no consent. The hook itself does not see the consent (it is a net against a mistake): do not add the prefix without it.
- **Clean up logs on a remote machine only after a verified copy** (number of files and total size on both sides),
  as one conditional step; in a remote zsh do not give `tar` patterns without sure matches. Case: `tar` over ssh
  stopped on "no matches found", the copy was empty, and the next independent command removed the run directories anyway.

## Claude Code hooks: context, subagents, cost (Claude Code 2.1.318)

- **`additionalContext` from PreToolUse reaches the model after the tool is executed**, not before: the warning about editing a generated file is visible only after the write. `deny` (exit 2) blocks the tool, and the model sees stderr.
- **SessionStart `additionalContext` is delivered for `startup`, `compact` and `clear`** (measured; `resume` unverified). Check the content of the context with a live trial (`claude -p` with a probe hook), not with a quote of the model from memory.
- **Subagent:** PreToolUse from a subagent has `agent_id` and `agent_type`, from the main session it has none at all. The name of the subagent's tool in events is `Task`, and in model messages it may be `Agent`.
- **SubagentStop on compaction** arrives with an EMPTY `agent_type`: a filter by role must skip empty values.
- **No `MultiEdit`** in 2.1.318: the hook matchers are `Write`, `Edit`, `NotebookEdit`, `Bash`, `Task`.
- **Cost of the timeout of a start hook:** the timeout does not break the session (fail-open), but SessionStart waits the full `timeout`. That is why SessionStart has 3 s, and the CLI limit inside the hook 2 s.
- **A subagent with `git commit` despite its role:** a Bash pattern in `disallowedTools` is not a boundary (see `disallowedtools-wzorzec-bash-usuwa-cale-narzedzie-podagenta`); the boundary is given by the hook `guard-commands.py` with `hooks.subagent_commit`, and even that is a guardrail, not a sandbox.
- How to detect: `claude -p --output-format stream-json --verbose --include-hook-events` in a temporary repo and HOME; the `hook_response` events and the payload from the probe file prove the delivery.

## Time in reports

- **Do not write hours from memory or from an estimate.** The session clock and the machine clock drift apart ("about 09:50" at 20:26).
  The time comes from the result of `date` run right before writing the report or from a log (timestamps, `ls -l --time-style=full-iso`).
  A report to the dispatcher starts with the line `date: <literal result of the date command>`; the pattern is in the skill `feature`
  (`references/multi-session.md`, "Verification and reports").

## subagents in the background

- **A review or another subagent in the background may not come back** (a broken session, a restart). Set a deadline in the assignment;
  after it treat the result as lost, send `STATUS` and run the task again — do not wait without a trace
  (a card waited for a review that did not come back; the dispatcher noticed it from the
  lack of writes in the transcript).
- **Commit a step only after the subagent that touched those files reports the end, also when it works in the background.**
  A subagent with control tests (mutations) makes changes in production files and reverts them after a series of tests; `git add` with explicit
  paths does not save you if the state of the files is not final yet: a mutation lands in history (a constant with `void` without use,
  a commented-out condition, a changed threshold), and the tests in the saved state are red or check nothing. Before `git add` look at
  `git diff` for such traces and run the tests on the state you are saving. When assigning control mutations, require them to be reverted
  and confirmed by a clean `git diff` in the report. How to detect after the fact: `git show <sha> -- <file>` (lines outside the description of the step),
  `grep -n "void [a-zA-Z]*;" <production files>`. Record: `docs/lessons/commit-dopiero-po-koncu-podumyslu-takze-w-tle.md`.

## npm and the lockfile

- **`npm ci --dry-run` can wipe `node_modules`** in the current directory (observation). To check the consistency of the lockfile use a real `npm ci` in a worktree.
- **A newer npm rewrites unrelated lockfile fields** (e.g. it removed `libc` in the whole file).
  When adding a dependency: the change in one commit only, and the proof of consistency is
  `sha256sum package-lock.json package.json` before and after a real `npm ci` (they must be
  identical) and `npm ls <package>` without peer/invalid errors.
- **`npm ci` with the wrong npm version ends with `EUSAGE`** ("`npm ci` can only install packages when your package.json and package-lock.json are in sync", with `Missing`/`Invalid … from lock file`), although the lockfile may be correct: the default npm of the shell is older than the one that generated it. Before you decide the mismatch is real, check the npm version first. Before `npm ci` check `npm -v` and `node -v` against `engines`/the documentation of the project and run with the right Node: `PATH=$HOME/.nvm/versions/node/v22.<x>/bin:$PATH npm ci`; do not "fix" the lockfile until the npm version matches.

## Tests

- **A pipe loses the exit code of the test runner.** `tests | tail -5 && git commit` (or `… | grep result`) returns the code of the last command in the pipe, so red tests look green and the commit is executed anyway. Save the code in a variable: `tests > log 2>&1; rc=$?; tail -5 log; [ $rc -eq 0 ] && git commit …`, or `set -o pipefail` (zsh: `setopt pipefail`); the result always by `rc`, not by the last line of output.
- **`scan; push` (a secret scan joined with a push by an operator) is not a gate.** The semicolon runs the push regardless of the result of the scan, and `scan | tail && git push` loses the exit code as in the point above, so a detected secret goes out to the remote repository anyway. Run the scan as a separate command, read the result (exit code and report) and only then issue a separate `git push` command; do not join them in one call, also not `gitleaks … && git push`.

- **Windows: `Path.write_text` converts LF to CRLF**, so a hash (sha256) computed in a test from text with LF
  does not match the hash of the file. A fixture helper that writes evidence writes with `newline=''` or with bytes.
  Paths in JSON outputs and in the state go through `.as_posix()`, not `str(relative_to(...))`.
- **Test evidence is valid only when the run started after the last change of the code.**
  Compare the start time in the log (`Start at` in Vitest, the header of the log) with `stat -c %y` of the files
  of the commit. A change of the test after the run invalidates the evidence.
- **A non-interactive ssh session does not load the full shell configuration**, so `PATH` may lack the directory with `node`
  or another tool (observed on macOS). Tests that need it are skipped with exit code 0 and the run looks green.
  In the same remote command set `PATH` or the variable with the path of the tool, save `command -v` in the log, and after
  the run count the skips with their reasons; a skip for a missing tool is `NOT_RUN`, not a pass.
- **A copy from `git archive` is not a git checkout.** Guards that read git (tracked files, `.gitignore`) fail on it or are
  skipped regardless of the change. Run such modules on a checkout of the same sha (locally, a clone or a worktree) and save
  both logs; without this comparison do not attribute the failure to the change or to the environment, and do not count the
  skips as a pass.
- **`element.click()` from evaluate does not prove that the element can be clicked** — it bypasses overlays
  (panels, dialogs). In a UI check click with a pointer (chrome-devtools `click` by uid,
  CDP `Input.dispatchMouseEvent`), check `document.elementFromPoint` at the place of the click
  and repeat at several window widths (e.g. 375, 1000, 1400 px). Evidence: the comment panel of the
  prototype below 64rem covered the content — a pointer click hit the panel, and
  `element.click()` "worked".
- Save logs with a header: command (without secrets), cwd, commit, start, load; numbers and
  `exit=<n>` at the end. The session scratchpad disappears after a restart — keep a durable copy of the evidence, needed
  to resume, in the worktree outside the commit or in the report.
- **Django `manage.py test --parallel N` can fail on `cannot pickle 'traceback' object`**,
  which hides the real exception from the test in a subprocess. Such a result is not a "flake": run
  serially and only that decides.
- High load (load > about 12) spoils time-dependent tests — record the load at the start;
  with several sessions one full front-end run at a time, serial Django runs can go in parallel
  on separate databases (e.g. PostgreSQL `postgresql:///<project>_<package>`).
- **Parallel Django runs on one PostgreSQL server share the lock table**
  (`max_locks_per_transaction × max_connections`). With schema migrations in tests (django-tenants)
  two full runs at the default 64 fail on `out of shared memory`; after
  `ALTER SYSTEM SET max_locks_per_transaction = 256` + a restart four ran at once. In the report give
  `lock-errors` = the number of `OutOfMemory|max_locks` in the log.
- **The number of tests in a full run must match the expected one.** A directory without `__init__.py`
  (a namespace package) is skipped by `unittest discover`, also in `manage.py test`
  and in CI — the tests pass when run with a label, and in a full run they do not exist
  (a missing `core/__init__.py` hid security tests). When a package
  adds tests and the number does not change, count the discovered ones:
  `DiscoverRunner().build_suite([]).countTestCases()` or compare with `build_suite(["<app>"])`.
- **xUnit can skip a theory case with the same ID** (data differing only in a long
  string are shortened in the name): in the log `Skipping test case with duplicate ID`, and the total looks
  credible. Add a first label parameter and check the logs with `grep -i duplicate`.
- Tests "red before the fix" must fail on an assertion, not on a compilation error
  (e.g. a missing method) — otherwise they prove only that the code did not compile.
- **Tests of backward migrations use factories on an older schema.** When a package removes a default
  or `NOT NULL` from a field, a factory without an explicit value gives `NULL`, and after reverting the migration
  the row breaks the old constraint (errors in the migration test
  of another package, invisible in a targeted `-k` run). When changing a default search the
  migration tests (`migrate_to`, `MigrationExecutor`) and give the values there explicitly.
- Do not run tests during an unfinished rebase (`git status`: "rebase in progress"):
  the run measures an intermediate state and is not evidence for any commit.
- **`psql` without `-d` connects to the database named after the user** (e.g. `user`), which usually does not exist: the command
  ends with an error, and the cleanup script "dropped" the databases only in the report. Use `psql -d postgres` and check
  the result (`select count(*) from pg_database where datname like ...`) after every `dropdb`.
- **A subagent writes files relative to its own cwd**, not the orchestrator's worktree: the path `../<repo>-wt/<package>`
  computed from the worktree gives `<repo>-wt-wt/...`. In the assignment give absolute paths and check `git status` after the step.
- **Do not run a helper script by its name alone.** A script from a temporary directory (e.g. the session scratchpad) with a name
  suggesting an SQL query turned out to be a test runner: it collected 0 tests and for a moment changed the test
  configuration file with access data. Before running, read its beginning and the list of files it writes;
  after the run check `git status` and `git diff` of the configuration files (restore them), and treat the result "0 tests"
  as a lack of evidence, not as a green run. Name helper scripts after what they do.
- **Check a mutation with `git diff` before running the tests.** `sed` without a match (multi-line
  code, a different indentation, CRLF) ends with success and changes nothing, so "the mutant
  survived" is false. An empty diff = the mutation was not applied;
  edit with the editing tool or with a script that checks the number of replacements.
- **Mutations on a copy of the project are fail-closed.** The script starts with `cd <copy> || exit 1` (without it the mutant lands
  in the real worktree), has a name unique to the subagent (the scratchpad may be shared by sessions, and someone else's script with the same
  name will run), and with an editable install set `PYTHONPATH=<copy>` and check `<package>.__file__`; otherwise
  the tests load the original and the mutant is not tested. After the series, `git diff` in the real worktree must be empty.
- **Every mutant run must have a hard limit of memory and time.** A mutant can turn a condition
  into an endless loop that allocates memory; `node --test` without a limit took all the RAM
  and swap. The machine stopped and had to be restarted (mutant `if (view)` → `if (true)`). There was no loop in the tested code. The assertion did not pass
  on a DOM stub, and `node:assert` built the failure message through `inspect` with a large depth
  and without `customInspect`. It walked the whole cyclic graph `parent↔children↔sink`.
  In DOM stubs set the fields pointing to other nodes (`parent`, `children`, `sink`, `listeners`)
  as non-enumerable through `Object.defineProperty(this, k, { enumerable: false })`.
  The `util.inspect.custom` hook does not help here, because `assert` skips it. Run
  `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 timeout 300 node --test …`.
  This limit covers the whole process tree, also the subprocesses of the tests. `NODE_OPTIONS=--max-old-space-size`
  is not enough, because it does not limit buffers outside the heap. When a single process hits the limit,
  you get exit 137. `node --test` works differently: the OOM kills only the subprocess of the test file,
  and the parent ends with exit 1, as with an ordinary failed test. That is why recognize the limit
  by the lack of a summary (`ℹ tests N`) or by `oom-kill` in `journalctl --user`, not by the exit
  code. Record it as `KILLED-LIMIT`, never as SURVIVED. The same rule applies
  to calibration loops, fuzzing and load scripts.
- **`@vscode/test-electron`: `runTests` without `version` downloads the latest stable VS Code.**
  The worktree and main may then test on different versions: the worktree had 1.145.0,
  and main 1.144.x. Pin the version in one module imported by the runner and the scripts, and add
  a guard test.
- **test-electron gives the runner only the exit code**, so the log keeps just
  `Test run failed with code 1`. Let the suite write a failure report to a file pointed to by an
  environment variable (scenario, last passed block, message, stack), and let the runner
  print it. Replacing `console.log` in the extension host does not reach the runner, so
  write the block marker explicitly.

## Angular

- **`<iframe [src]="url">` with a plain string throws `NG0904`** (unsafe value in resource
  URL context) and the preview does not load. Use `DomSanitizer.bypassSecurityTrustResourceUrl`
  only for addresses matching a strict allowlist (an anchored regex of a path of the same
  origin) and test the rejection of others.
- A store with `providedIn: 'root'` lives for the whole session of the application: the condition "I already have the data of this
  project, I do not fetch" in the constructor of a page gives stale data after returning to
  the page. On entering the page always fetch (without overwriting unsaved changes).
- Code after `await` in a component can execute after its destruction (`NG0911` with
  `afterNextRender` on a destroyed injector) — check the flag from `DestroyRef`.
- The Enter/Space keys on a button inside an element with `(keydown.enter)` bubble —
  a delete button needs `stopPropagation` on keydown or separating the elements.

## zsh: parameter modifiers and the background

- In zsh `$S:Q1` is `$S` with the modifier `:Q` (removes quoting), not `S` plus `:Q1`: write `"${S}:Q1"`.
  The bash forms `${x,,}`/`${x^^}` give `bad substitution`: write `${x:l}`/`${x:u}` or `tr`.
- The footer `[exited with code 0]` in the output file of a command in the background (`question wait` and similar) is a marker
  of the tool, not the output of the command: do not parse it as JSON and do not look for it in the report.

## PDF (reportlab)

- `Frame.addFromList` does not support `KeepTogether` or `keepWithNext` — an "orphan"
  (a heading alone at the bottom of a page) must be handled with your own frame-filling loop; such a loop
  uses private fields of reportlab, so after updating the library run the PDF tests.

## Git: assembling a release from many worktrees

- Assemble packages on separate branches onto the release branch with `git cherry-pick -x`; after
  each step check the correctness of shared files (e.g. `pl.json` as JSON without
  duplicated keys) and run one full test pass on the assembled branch before the push.
- Before removing a worktree after a release check `git cherry origin/<branch> <package-branch>`
  — zero `+` lines mean that every change is already on the remote branch despite different hashes.
- Push a release only as a fast-forward; confirm the hash through `git ls-remote`.
- **List the paths for `git add` explicitly**, not from a filter or a grep on `git status`. A filter also catches the user's
  untracked files that lie in the tree next to the work, and they land in the commit. Before the commit
  compare `git diff --cached --name-only` with the list of the step.
- **A repository copy made with `git archive` and committed after a fresh `git init` loses files that are tracked despite ignore rules.** In the
  source they were tracked; in the copy `git add -A` skips them, so a measurement on the copy is wrong. In a disposable directory into which you
  unpacked only the archive, use `git add -A -f`, then compare `git ls-files` in the copy with `git ls-tree -r --name-only <sha>` in the source
  and explain the differences (e.g. submodules, `export-ignore`). `-f` only in such a copy, never in a working repository; you do not push the copy.

## Access to servers and permissions

- **Do not peek into a file with a secret, also not through a masking filter** (`cat`, `sed`, `grep` with a value replacement). The filter may let the value through, and the result lands in the conversation and the logs. Check the existence, size and key names without the content of the values (`test -s <file>`, `wc -c < <file>`; key names only for files in the `KEY=VALUE` format: `cut -d= -f1 -s <file>`, because `cut` without `-s` prints in full every line without the `=` character, e.g. a PEM key or a bare token); do comparisons in memory and print only the logical result.

- In auto mode the classifier may reject SSH to a server as a read from production even
  with an `allow` rule in the settings; an explicit command of the user in the conversation may change
  the assessment. Do not work around a refusal — stop and give the user a ready command.
- `sudo` on a remote server in non-interactive SSH ends with `a password is required` —
  leave the `sudo` step (e.g. a service restart) to the user or agree with them on an entry
  in sudoers only for that command.
