"""Helpers of the end-to-end tests of CORE-2000-UNIFIED (`test_skillsync_unified_*.py`).

Everything here talks to REAL processes: the server is `skillsync dashboard serve <temporary project> ...` in a subprocess, accounts are made by the
real CLI `skillsync prototype user add` (the password of an approver is typed on a pseudoterminal; on Windows through `win_terminal.py`), and requests are plain HTTP over a
socket. Nothing of the production code is patched, with ONE exception that is stated where it is used: the default (one socket, `page` role) mode has no
port flag and listens on 5140, which a test must never take, so `PAGE_LAUNCHER` moves that one constant (`dashboard_ports.DEFAULT_READ_PORT`) to a test
port before it runs the unchanged command line.

State is isolated (`layers_helpers.isolated_paths`: HOME, XDG_*, LOCALAPPDATA, SKILLSYNC_CONFIG under a temporary directory). Ports come from
`SKILLSYNC_TEST_DASHBOARD_PORTS` when set, else 5151-5169. Processes are ended by the PID of the test's own `Popen`. Secrets are put together at run time.
"""
from __future__ import annotations

import errno
import hashlib
import http.client
import json
import os
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
for _entry in (str(ROOT), str(HERE)):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

from layers_helpers import GIT_IDENTITY_VARS, REAL_HOME, guard_real_state, isolated_paths  # noqa: E402
from serve_start import ATTEMPTS, kill_tree, lost_bind, own_state, release, require_isolated_state, state_files, state_snapshot  # noqa: E402
from tmp_paths import descend  # noqa: E402
from plan_gate_fixture import fit  # noqa: E402

from skillsync_workflow.status import git_blob_sha  # noqa: E402

CLI = ROOT / "skillsync"
LAYER = ["--layer", f"core={ROOT / 'library'}"]
FIX = HERE / "fixtures" / "dashboard_server"
PORTS_ENV = "SKILLSYNC_TEST_DASHBOARD_PORTS"
DEFAULT_PORTS = "5151-5169"
FORBIDDEN_PORTS = (5140, 5141, 5142)
WIN_TERMINAL = HERE / "win_terminal.py"   # Windows only: the stand-in for the keyboard of `getpass`

# passwords of the test accounts, put together at run time (secret scanners)
APPROVER_PASSWORD = "-".join(("Zatwierdzam", "Etap", "Scalony", "2026"))
APPROVER_NEW_PASSWORD = "-".join(("Zupelnie", "Inne", "Haslo", "Zatwierdzajace", "77"))
COMMENTER_PASSWORD = "-".join(("Komentuje", "Tylko", "4455"))
APPROVER, COMMENTER, ACCEPTOR = "ap.person@example.com", "com.person@example.com", "acc.person@example.com"
APPROVER_ACCOUNT = "pseudonim-kanarek-ap"

PLAN = "docs/plans/2026-01-10-demo-etap-1.md"
SPEC = "docs/specs/demo-etap-1.md"
RUN_ID = "2026-01-10-demo-etap-1"
SPEC2 = "docs/specs/demo-etap-2.md"
PLAN2 = "docs/plans/2026-01-20-demo-etap-2.md"
RUN2_ID = "2026-01-20-demo-etap-2"
DONE_PLAN = "docs/plans/2025-12-01-starszy.md"
BRANCH = "feature/demo"
HEAD = "abc1234def5678"
HEAD_NEXT = "fff0000aaa1111"

PAGE_LAUNCHER = '''import sys
sys.path.insert(0, {root!r})
from skillsync_workflow.dashboard import ports as dashboard_ports
dashboard_ports.DEFAULT_READ_PORT = int(sys.argv.pop(1))
from skillsync_workflow.cli import run
run()
'''

# The owner identity of the real machine (`identity.default_directory()` beside the real machine config): a test never reads or writes it.
REAL_IDENTITY_DIR = REAL_HOME / ".config" / "skillsync" / "identity"


def real_identity_snapshot(directory: Path = REAL_IDENTITY_DIR) -> tuple | None:
    """What a test could change in the real identity directory, and nothing a running dashboard of the developer changes on its own
    (`lastUsed`, the lock, its sessions): whether the directory and the pairings file exist and a SHA-256 over the sorted
    `(id, digest)` pairs of the pairings. None when the directory is absent. Only the fingerprint is kept, never a digest."""
    if not os.path.lexists(directory):
        return None
    path = directory / "pairings.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        pairs = sorted((item["id"], item["digest"]) for item in data["pairings"])
    except FileNotFoundError:
        return ("dir", None)
    except (OSError, ValueError, KeyError, TypeError) as error:
        return ("dir", "unreadable:" + type(error).__name__)
    return ("dir", hashlib.sha256(json.dumps(pairs).encode("utf-8")).hexdigest())


def guard_real_identity(case: unittest.TestCase, env: dict) -> None:
    """The identity store of a test lies under its isolated machine (its `SKILLSYNC_CONFIG`), the real config may not be read
    (`SKILLSYNC_FORBID_REAL_CONFIG` for every process of the test), and the real identity directory is unchanged at the end."""
    config = Path(env["SKILLSYNC_CONFIG"]).resolve()
    real_config_dir = (REAL_HOME / ".config" / "skillsync").resolve()
    case.assertNotIn(real_config_dir, config.parents, "the machine config of a test must not lie in the real config directory")
    env["SKILLSYNC_FORBID_REAL_CONFIG"] = "1"
    before = real_identity_snapshot()
    case.addCleanup(lambda: case.assertEqual(real_identity_snapshot(), before, "a test changed the real identity directory"))


def write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def port_pool() -> range:
    raw = os.environ.get(PORTS_ENV) or DEFAULT_PORTS
    low, _, high = raw.partition("-")
    first, last = int(low), int(high or low)
    if not 5100 <= first <= last <= 5199:
        raise ValueError(f"{PORTS_ENV}={raw!r}: expected <from>-<to> within 5100-5199")
    return range(first, last + 1)


def free_port(address: str = "127.0.0.1", skip=()) -> int:
    for port in port_pool():
        if port in FORBIDDEN_PORTS or port in skip:
            continue
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
            if os.name != "nt":
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((address, port))
            except OSError:
                continue
            return port
    raise RuntimeError(f"no free port in the test pool {port_pool().start}-{port_pool().stop - 1}")


def self_reachable(address: str) -> bool:
    """True when this machine can listen on `address` and connect to that listener."""
    try:
        with socket.socket() as listener, socket.socket() as client:
            listener.bind((address, 0))
            listener.listen(1)
            client.settimeout(3)
            client.connect((address, listener.getsockname()[1]))
        return True
    except OSError:
        return False


def lan_address() -> str | None:
    """A non-loopback IPv4 address of this machine that the machine can connect to itself (route probe, nothing leaves it), None without one.
    A point-to-point tunnel (VPN) can own the default route and take a bind, yet never deliver a connection to its own address."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            found = probe.getsockname()[0]
        if found.startswith("127.") or found == "0.0.0.0":
            return None
        return found if self_reachable(found) else None
    except OSError:
        return None


SNAPSHOT_COMMANDS = (("ifconfig", "-a"), ("ip", "-o", "addr"), ("ipconfig",))   # the first the machine has
SNAPSHOT_HIDDEN = re.compile(r"\b(ether|lladdr|hwaddr|link/ether|physical address)\b|fe80:", re.I)   # no hardware address, nor an IPv6 link-local one that encodes it, is needed to see an address go away


def network_snapshot(limit: int = 3000, notes=()) -> str:
    """What this machine's network looked like when a test failed: `lan_address()`, the `notes` of the caller and the interface list
    (no hardware addresses; the command is cut off after 5 s). A test that depends on a LAN address fails with it, so that the next failure
    on a machine whose address comes and goes (a fresh CI VM) shows what the machine did."""
    lines = [", ".join((f"network at {time.strftime('%H:%M:%S')}: lan_address={lan_address()!r}", *notes))]
    for command in SNAPSHOT_COMMANDS:
        try:
            done = subprocess.run(list(command), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=5, check=False)
        except FileNotFoundError:
            continue
        except (OSError, subprocess.SubprocessError) as error:
            lines.append(f"{' '.join(command)}: {type(error).__name__}")
            break
        lines.append(f"$ {' '.join(command)} (exit {done.returncode})")
        lines.extend(line for line in done.stdout.splitlines() if not SNAPSHOT_HIDDEN.search(line))
        break
    return "\n".join(lines)[:limit]


def stable_addresses(probe, wait: float = 5.0, pause: float = 0.3) -> list:
    """`probe()` (a list of addresses) for one test, taken once: the same non-empty answer twice, `pause` apart, within `wait` seconds. Only the
    precondition of the environment is retried (an address that comes and goes on a CI VM); what the product does with the address is never."""
    deadline = time.monotonic() + wait
    found = probe()
    while True:
        time.sleep(pause)
        again = probe()
        if found and again == found:
            return found
        found = again
        if time.monotonic() >= deadline:
            return found


def settled(probe, wait: float = 5.0, pause: float = 0.3):
    """The first non-empty answer of `probe()` within `wait` seconds, else its last (empty) answer. For what a module decides once, when it is
    collected (the LAN address, whether a class runs): an address away for a moment on a CI VM must not turn the tests into skips, which
    `check_skips` fails; a machine without one pays `wait` once and keeps its skip. No wait when the first answer is there."""
    deadline = time.monotonic() + wait
    found = probe()
    while not found and time.monotonic() < deadline:
        time.sleep(pause)
        found = probe()
    return found


class AddressLost(AssertionError):
    """The address a test listens on is not this machine's any more (`bind` answered `EADDRNOTAVAIL`): not a socket that is still open."""


# What a subtest on a LAN address shows when the address went away under it (CORE-FLAKE-LAN; seen on the macOS VMs of CI): the server refuses
# the bind (`EADDRNOTAVAIL`), a connection to the own address has no route (`ENETUNREACH`, `EHOSTUNREACH`); `bindable` raises `AddressLost`.
# Windows: `errno` holds the WSA codes under these names (10049, 10051, 10065), the literals cover an interpreter that would not.
LOSS_ERRNOS = frozenset({*(getattr(errno, name) for name in ("EADDRNOTAVAIL", "ENETUNREACH", "EHOSTUNREACH") if hasattr(errno, name)),
                         *((10049, 10051, 10065) if os.name == "nt" else ())})
LOSS_SIGNS = ("EADDRNOTAVAIL", "Cannot assign requested address", "Network is unreachable", "No route to host")


def address_loss_sign(error: BaseException) -> bool:
    """True when `error` is what a lost address looks like (the list above); a skip is never one."""
    if isinstance(error, unittest.SkipTest):
        return False
    if isinstance(error, AddressLost) or (isinstance(error, OSError) and error.errno in LOSS_ERRNOS):
        return True
    return any(sign in str(error) for sign in LOSS_SIGNS)


def assert_refused(case: unittest.TestCase, address: str, port: int, timeout: float = 5.0, present=self_reachable) -> None:
    """A connection to `address:port` is refused: the negative check of a socket that listens on this machine only. `assertRaises(OSError)`
    took a lost address for a refusal and passed green (CORE-FLAKE-LAN-2): a failure with a sign of a lost address, or while `present(address)`
    is false, raises `AddressLost` (`on_lan` waits for the address and checks again); a connection taken is a failure. A timeout is no refusal
    (CORE-LANGUARD-2): a firewall that drops packets proves nothing, and Windows refuses a closed port of its own LAN address only after about
    2 s (SYN retries), so the wait is 5 s and running out of it fails."""
    try:
        socket.create_connection((address, port), timeout=timeout).close()
    except OSError as error:
        if address_loss_sign(error) or not present(address):
            raise AddressLost(f"{address}:{port}: {error}") from error
        if isinstance(error, TimeoutError):
            case.fail(f"{address}:{port} gave no refusal within {timeout} s: a dropped connection proves nothing about the socket")
        return
    case.fail(f"{address}:{port} took a connection: the socket listens beyond this machine")


def on_lan(case: unittest.TestCase, address: str, body, wait: float = 5.0, pause: float = 0.3, present=self_reachable, snapshot=network_snapshot):
    """Runs the subtest `body()` on `address` and returns what it returns. First the address is confirmed (`stable_addresses`); gone for the
    whole `wait` = a failure with `snapshot()`. A failure of `body` with a sign of a lost address (`address_loss_sign`) while `present(address)`
    is false waits for the address and runs `body` once more; no return = a failure with the first message and the snapshot, a second failure =
    a failure that names both. Any other failure, or one while the address is there, is raised as it is: the product is never retried."""
    def confirmed() -> list:
        return stable_addresses(lambda: [address] if present(address) else [], wait, pause)

    if not confirmed():
        case.fail(f"the address {address} is not this machine's before the subtest (for {wait} s)\n{snapshot()}")
    try:
        return body()
    except Exception as error:   # noqa: BLE001 - re-raised below unless it is a lost address
        if not address_loss_sign(error) or present(address):
            raise
        first = error
    if not confirmed():
        case.fail(f"the address {address} went away during the subtest and did not come back within {wait} s; "
                  f"the failure: {type(first).__name__}: {first}\n{snapshot()}")
    try:
        return body()
    except unittest.SkipTest:
        raise
    except Exception as error:   # noqa: BLE001 - the one retry is spent: a failure that names both attempts
        case.fail(f"the subtest failed again after the address {address} came back: {type(error).__name__}: {error}\n"
                  f"the first failure (address gone): {type(first).__name__}: {first}\n{snapshot()}")


class Reply:
    def __init__(self, status: int, headers: list, raw: bytes) -> None:
        self.status, self.headers, self.raw = status, headers, raw
        try:
            self.data = json.loads(raw) if raw else {}
        except ValueError:
            self.data = {}

    @property
    def text(self) -> str:
        return self.raw.decode("utf-8", "replace")

    def header(self, name: str) -> str | None:
        return next((value for key, value in self.headers if key.lower() == name.lower()), None)

    @property
    def set_cookie(self) -> str:
        return self.header("Set-Cookie") or ""


def http_request(address: str, port: int, method: str, path: str, headers: dict | None = None, body=None) -> Reply:
    """One request; `Host` defaults to `address:port`. A header with the value None is left out."""
    conn = http.client.HTTPConnection(address, port, timeout=30)
    send = {"Host": f"{address}:{port}"}
    send.update(headers or {})
    send = {key: value for key, value in send.items() if value is not None}
    data = json.dumps(body).encode("utf-8") if isinstance(body, (dict, list)) else body
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        for key, value in send.items():
            conn.putheader(key, value)
        if data is not None or method in ("POST", "PUT", "PATCH", "DELETE"):
            conn.putheader("Content-Length", str(len(data or b"")))
        conn.endheaders(data)
        response = conn.getresponse()
        raw = b"" if path.startswith("/events") else response.read()
        return Reply(response.status, response.getheaders(), raw)
    finally:
        conn.close()


class Browser:
    """A client of one origin of the server: the cookie jar of one session and its CSRF token."""

    def __init__(self, port: int, address: str = "127.0.0.1", host: str | None = None, scheme: str = "http", extra: dict | None = None) -> None:
        self.port, self.address, self.scheme = port, address, scheme
        self.host = host or f"{address}:{port}"
        self.extra = dict(extra or {})   # headers of a proxy in front of the server
        self.cookie: str | None = None
        self.csrf: str | None = None

    @property
    def origin(self) -> str:
        return f"{self.scheme}://{self.host}"

    @property
    def token(self) -> str:
        return (self.cookie or "").partition("=")[2]

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.token.encode("utf-8")).hexdigest()[:8]

    def base_headers(self) -> dict:
        return {"Host": self.host, **self.extra, **({"Cookie": self.cookie} if self.cookie else {})}

    def get(self, path: str, headers: dict | None = None) -> Reply:
        return http_request(self.address, self.port, "GET", path, {**self.base_headers(), **(headers or {})})

    def post_headers(self, **override) -> dict:
        """The headers a browser of the page sends with a write; `override` uses `_` for `-`, None removes a header."""
        headers = {**self.base_headers(), "Content-Type": "application/json", "Origin": self.origin, "Sec-Fetch-Site": "same-origin",
                   "X-Status-Board": "1", "X-Skillsync-CSRF": self.csrf}
        headers.update({key.replace("_", "-"): value for key, value in override.items()})
        return headers

    def post(self, path: str, body=None, headers: dict | None = None) -> Reply:
        return http_request(self.address, self.port, "POST", path, headers if headers is not None else self.post_headers(),
                            {} if body is None else body)

    def login(self, login: str = APPROVER, password: str = APPROVER_PASSWORD) -> Reply:
        reply = self.post("/_api/v1/login", {"login": login, "password": password})
        if reply.status == 200:
            self.cookie = reply.set_cookie.split(";")[0]
            self.csrf = reply.data.get("csrf")
        return reply

    def change_password(self, current: str, new: str) -> Reply:
        reply = self.post("/_api/v1/password", {"current": current, "new": new})
        if reply.status == 204:
            self.cookie = reply.set_cookie.split(";")[0]
            self.csrf = self.get("/_api/v1/session").data.get("csrf")
        return reply

    def clone(self) -> "Browser":
        other = Browser(self.port, self.address, self.host, self.scheme, self.extra)
        other.cookie, other.csrf = self.cookie, self.csrf
        return other

    def status(self, plan: str | None = None) -> dict:
        reply = self.get("/api/status" + (f"?plan={plan}" if plan else ""))
        assert reply.status == 200, (reply.status, reply.text[:300])
        return reply.data

    def offer(self, kind: str, plan: str | None = None) -> dict:
        found = [item for item in self.status(plan)["approvals"]["actions"] if item["kind"] == kind]
        assert len(found) == 1, (kind, found)
        return found[0]


def start_server(command: list, **kwargs) -> subprocess.Popen:
    """`Popen` of a server of a test. On Windows it leads its own process group, so `gentle_stop` reaches it and not the test run."""
    flags = subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    proc = subprocess.Popen(command, creationflags=flags, **kwargs)
    proc.own_group = bool(flags)
    return proc


def gentle_stop(proc) -> None:
    """The ordinary stop of our own server: SIGTERM, on Windows CTRL_BREAK (SIGTERM there ends it without any cleanup)."""
    if os.name != "nt":
        proc.terminate()   # SIGTERM by the PID of our own process
    elif getattr(proc, "own_group", False):
        proc.send_signal(signal.CTRL_BREAK_EVENT)
    else:
        kill_tree(proc)   # an event for a process that leads no group would reach every process of the console


class Server:
    def __init__(self, proc, ports: tuple, address: str, out: Path, err: Path) -> None:
        self.proc, self.ports, self.address, self.out, self.err = proc, ports, address, out, err
        self.port = ports[-1]   # the socket with the session routes (the approve socket in the two-socket mode)

    def log(self) -> str:
        return self.out.read_text(encoding="utf-8", errors="replace") + self.err.read_text(encoding="utf-8", errors="replace")

    def browser(self, **kwargs) -> Browser:
        kwargs.setdefault("address", self.address)
        return Browser(self.port, **kwargs)

    def stop(self) -> None:
        if self.proc.poll() is None:
            gentle_stop(self.proc)
            try:
                self.proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                kill_tree(self.proc)
                self.proc.wait(timeout=10)


class UnifiedCase(unittest.TestCase):
    """One temporary project and one isolated machine per test; accounts are made once per class by the real CLI and copied."""

    ACCOUNTS: tuple = ()          # (login, roles, password, account pseudonym or None)
    _templates: dict = {}

    def setUp(self) -> None:
        guard_real_state(self)
        self.tmp = Path(tempfile.mkdtemp(prefix="unified-e2e-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        machine = self.tmp / "machine"
        machine.mkdir()
        self.env = {key: value for key, value in os.environ.items() if key not in GIT_IDENTITY_VARS}
        self.env.update(isolated_paths(machine))
        self.env.update({"PYTHONUTF8": "1", "PYTHONDONTWRITEBYTECODE": "1"})
        guard_real_identity(self, self.env)
        self.project = self.tmp / "proj"
        self.build_project(self.project, "direct")
        self.servers = 0
        if self.ACCOUNTS:
            self.install_accounts(self.project)

    # --- project

    def build_project(self, root: Path, mode: str) -> None:
        for rel, source in ((PLAN, "plan.md"), (SPEC, "spec.md"), (DONE_PLAN, "plan-done.md"), (f".skillsync/runs/{RUN_ID}/checkpoints.md", "checkpoints.md")):
            write(descend(root, rel), (FIX / source).read_text(encoding="utf-8"))
        self.set_delivery(root, mode)
        write(root / ".git" / "HEAD", f"ref: refs/heads/{BRANCH}\n")
        self.set_head(HEAD, root)
        write(root / ".gitignore", ".skillsync/\n")

    def set_delivery(self, root: Path, mode: str) -> None:
        write(root / ".github" / ".skillsync.yaml", f"skills: [dashboard]\ndelivery:\n  mode: {mode}\n  base: main\n")

    def set_head(self, sha: str, root: Path | None = None) -> None:
        write(descend(root or self.project, f".git/refs/heads/{BRANCH}"), sha + "\n")

    def session_waits_for(self, word: str) -> None:
        with descend(self.project, f".skillsync/runs/{RUN_ID}/checkpoints.md").open("a", encoding="utf-8") as handle:
            handle.write(f"- 11:20 zrobione: S9; w toku: —; czeka: {word}\n")

    def spec_waits_for_go_plan(self) -> None:
        """A second spec that waits for `GO plan`, newer than the plan in progress, with a run directory for the trail."""
        spec = write(descend(self.project, SPEC2), f"# Spec: Demo 2\n\nStatus: draft (czeka na GO plan)\nPlan: {PLAN2}\nPrzebieg: {RUN2_ID}\n")
        later = descend(self.project, PLAN).stat().st_mtime + 100
        os.utime(spec, (later, later))
        descend(self.project, f".skillsync/runs/{RUN2_ID}").mkdir(parents=True, exist_ok=True)

    def plan_waits_for_go_implement(self) -> None:
        # CORE-2400-PLANNEW: a draft must meet F1-F6 to get "GO implement": the step table, TESTY, the version section and Progress come from `fit`
        plan = write(descend(self.project, PLAN2), fit(f"# Plan: Demo 2\n\nStatus: draft (czeka na GO implement)\nSpec: {SPEC2}\nPrzebieg: {RUN2_ID}\n")
                     .replace("- [ ] P1 Zrobić rzecz", "- [ ] S1 Krok"))
        later = descend(self.project, SPEC2).stat().st_mtime + 100
        os.utime(plan, (later, later))

    def rows(self, run: str = RUN_ID) -> list:
        path = descend(self.project, f".skillsync/runs/{run}/approvals.jsonl")
        if not path.exists():
            return []
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]

    def snapshot(self) -> dict:
        """Bytes of every document and every run file of the project (the audit of sign-ins lives elsewhere and is not part of it)."""
        found = {}
        for sub in ("docs", ".skillsync/runs", ".skillsync/audit", ".git", ".github"):
            base = descend(self.project, sub)
            for path in sorted(base.rglob("*")) if base.is_dir() else []:
                if path.is_file() and not path.name.endswith(".lock"):
                    found[path.relative_to(self.project).as_posix()] = path.read_bytes()
        return found

    def audit(self) -> list:
        path = self.project / ".skillsync" / "prototype" / "run" / "audit.jsonl"
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def blob_sha(self, rel: str) -> str:
        return git_blob_sha(descend(self.project, rel).read_bytes())

    # --- the real CLI

    def cli(self, *args: str, timeout: float = 90) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CLI), *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                              timeout=timeout, env=self.env, check=False, cwd=str(self.tmp), stdin=subprocess.DEVNULL)

    def cli_with_stdin(self, line: str, *args: str) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, str(CLI), *args], input=line + "\n", capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=90, env=self.env, check=False, cwd=str(self.tmp))

    def cli_on_terminal(self, password: str, *args: str, timeout: float = 90) -> tuple:
        """Runs the CLI with a pseudoterminal as stdin and stderr and types `password` at each of the two prompts of `--password-prompt`.
        Returns `(returncode, stdout, what the terminal showed)`. Windows has no pseudoterminal: the CLI runs under `win_terminal.py`,
        which stands in for the console reads of `getpass`."""
        if os.name == "nt":
            return self.cli_with_fake_console(password, *args, timeout=timeout)
        master, slave = os.openpty()
        try:
            proc = subprocess.Popen([sys.executable, str(CLI), *args], stdin=slave, stderr=slave, stdout=subprocess.PIPE, env=self.env,
                                    cwd=str(self.tmp), start_new_session=True)   # no controlling terminal: getpass reads our pseudoterminal
        finally:
            os.close(slave)
        shown, out, typed, asked_from = b"", b"", 0, 0
        deadline = time.monotonic() + timeout
        streams = [master, proc.stdout.fileno()]
        try:
            while streams and time.monotonic() < deadline:
                ready, _, _ = select.select(streams, [], [], 0.2)
                for fd in ready:
                    try:
                        chunk = os.read(fd, 4096)
                    except OSError:   # EIO: the other side of the terminal is closed
                        chunk = b""
                    if not chunk:
                        streams.remove(fd)
                    elif fd == master:
                        shown += chunk
                    else:
                        out += chunk
                # a prompt ends with a colon; getpass flushes pending input before it prints it, so type only after it is on the screen
                if typed < 2 and shown[asked_from:].rstrip().endswith(b":"):
                    asked_from = len(shown)
                    os.write(master, password.encode("utf-8") + b"\n")
                    typed += 1
                if proc.poll() is not None and not ready:
                    break
            proc.wait(timeout=max(1.0, deadline - time.monotonic()))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=10)
            proc.stdout.close()
            os.close(master)
        return proc.returncode, out.decode("utf-8", "replace"), shown.decode("utf-8", "replace")

    def cli_with_fake_console(self, password: str, *args: str, timeout: float = 90) -> tuple:
        handle, name = tempfile.mkstemp(prefix="typed-", dir=self.tmp)
        with os.fdopen(handle, "w", encoding="utf-8") as target:
            target.write(password)
        try:
            done = subprocess.run([sys.executable, str(WIN_TERMINAL), name, str(CLI), *args], capture_output=True, text=True, encoding="utf-8",
                                  errors="replace", timeout=timeout, env=self.env, check=False, cwd=str(self.tmp), stdin=subprocess.DEVNULL)
        finally:
            Path(name).unlink(missing_ok=True)   # the launcher removes it itself; this covers a start that failed
        return done.returncode, done.stdout, done.stderr

    def user_add_approver(self, root: Path, login: str, password: str, roles: str = "approver", account: str | None = None) -> tuple:
        extra = ["--account", account] if account else []
        return self.cli_on_terminal(password, "prototype", "user", "add", str(root), login, "--roles", roles, "--password-prompt",
                                    "--confirm-mixed-fleet", *extra, *LAYER)

    def install_accounts(self, root: Path) -> None:
        key = (type(self).__module__, self.ACCOUNTS)
        target = root / ".skillsync" / "prototype" / "users.json"
        template = UnifiedCase._templates.get(key)
        if template is None:
            for login, roles, password, account in self.ACCOUNTS:
                if "approver" in roles:
                    code, out, shown = self.user_add_approver(root, login, password, roles, account)
                    self.assertEqual(code, 0, f"user add {login}: {out}\n{shown}")
                else:
                    done = self.cli_with_stdin(password, "prototype", "user", "add", str(root), login, "--roles", roles, "--password-stdin", *LAYER)
                    self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            UnifiedCase._templates[key] = target.read_bytes()
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(template)
            target.chmod(0o600)

    # --- the real server

    def serve(self, *extra: str, mode: str = "page", address: str = "127.0.0.1", port: int | None = None) -> Server:
        """Starts `dashboard serve` of the temporary project. `mode`: `page` (the default mode of 2.0.0, see `PAGE_LAUNCHER`), `port`
        (`--port N`) or `two` (`--read-port R --approve-port A`; `Server.ports` = (R, A))."""
        require_isolated_state(self, self.env)
        last = ""
        for _attempt in range(ATTEMPTS):
            first = port or free_port(address)
            if mode == "page":
                launcher = write(self.tmp / "page_launcher.py", PAGE_LAUNCHER.format(root=str(ROOT)))
                ports = (first,)
                command = [sys.executable, str(launcher), str(first), "dashboard", "serve", str(self.project), "--read-bind", address]
            elif mode == "port":
                ports = (first,)
                command = [sys.executable, str(CLI), "dashboard", "serve", str(self.project), "--port", str(first), "--host", address]
            else:
                ports = (first, free_port(address, skip=(first,)))
                command = [sys.executable, str(CLI), "dashboard", "serve", str(self.project), "--read-port", str(ports[0]), "--approve-port",
                           str(ports[1]), "--read-bind", address, "--approve-bind", address]
            self.servers += 1
            out, err = descend(self.tmp, f"serve-{self.servers}.out"), descend(self.tmp, f"serve-{self.servers}.err")
            before, started = state_snapshot(self.env), datetime.now(timezone.utc)
            with out.open("wb") as out_handle, err.open("wb") as err_handle:
                proc = start_server([*command, *extra, *LAYER], stdout=out_handle, stderr=err_handle, env=self.env, cwd=str(self.tmp))
            self.addCleanup(release, proc)
            server = Server(proc, ports, address, out, err)
            deadline = time.monotonic() + 30
            while time.monotonic() < deadline and proc.poll() is None:
                try:
                    alive = all(http_request(address, p, "GET", "/healthz", {"Host": f"127.0.0.1:{p}"}).status in (200, 403) for p in ports)
                except OSError:
                    alive = False
                if alive and all(own_state(self.env, proc, p, self.project, started, before=before) for p in ports):
                    self.addCleanup(server.stop)
                    return server
                time.sleep(0.1)
            kill_tree(proc)
            proc.wait(timeout=10)
            last = server.log()
            if port is not None or not lost_bind(last):
                break
        self.fail(f"dashboard serve did not start: {last.strip()[-800:]}")

    def state_texts(self) -> list:
        return [path.read_text(encoding="utf-8") for path in state_files(self.env)]
