"""CORE-FLAKE-LAN: the helpers of the tests that run a server on the LAN address of this machine. The address of a CI VM can go away for a
moment while a test runs (`EADDRNOTAVAIL` on bind, `ENETUNREACH` on connect); only that precondition of the environment is retried, once,
and only while the address is really gone, never what the product does. No network is used here: the probe and the bind are stand-ins.
python3 -m unittest tests.test_skillsync_unified_lan_helpers
"""
from __future__ import annotations

import ast
import errno
import inspect
import shutil
import socket
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unified_helpers  # noqa: E402
from unified_helpers import AddressLost, address_loss_sign, assert_refused, network_snapshot, on_lan, settled, stable_addresses  # noqa: E402
from test_skillsync_unified_origins import bindable  # noqa: E402

ADDRESS = "192.0.2.7"
NOT_STARTED = ('dashboard serve did not start: {"status": "BLOCKED", "reason": "cannot listen on 192.0.2.7:5151 '
               '(EADDRNOTAVAIL: Cannot assign requested address); ports 5151 must be free."}')


class Network:
    """The address of this machine as the helpers see it: `up` now; `back_after` polls while it is down bring it back (None: never)."""

    def __init__(self, back_after: int | None = 1) -> None:
        self.up, self.back_after, self.down_polls = True, back_after, 0

    def present(self, address: str) -> bool:
        if not self.up:
            self.down_polls += 1
            if self.back_after is not None and self.down_polls > self.back_after:
                self.up = True
        return self.up


class Body:
    """A subtest: each call takes the next outcome (an exception to raise, or a value to return); `net` goes down before a raise when `drop`."""

    def __init__(self, net: Network, outcomes: list, drop: bool = True) -> None:
        self.net, self.outcomes, self.drop, self.calls = net, list(outcomes), drop, 0

    def __call__(self):
        self.calls += 1
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            if self.drop:
                self.net.up, self.net.down_polls = False, 0
            raise outcome
        return outcome


def run(case: unittest.TestCase, net: Network, body: Body, wait: float = 0.3):
    return on_lan(case, ADDRESS, body, wait=wait, pause=0.0, present=net.present, snapshot=lambda: "SNAPSHOT-OF-THE-NETWORK")


class LossSignTests(unittest.TestCase):
    def test_the_signs_of_a_lost_address(self) -> None:
        for error in (AssertionError(NOT_STARTED), OSError(errno.ENETUNREACH, "Network is unreachable"),
                      OSError(errno.EHOSTUNREACH, "No route to host"), OSError(errno.EADDRNOTAVAIL, "Cannot assign requested address"),
                      AddressLost(f"{ADDRESS}:5151")):
            self.assertTrue(address_loss_sign(error), error)

    def test_other_failures_are_no_sign(self) -> None:
        # a socket still bound (EADDRINUSE) or a pool without a free port is not a lost address: `bindable` raises `AddressLost` for that
        for error in (AssertionError("500 != 200"), OSError(errno.ECONNREFUSED, "Connection refused"), ValueError("bad"),
                      unittest.SkipTest("no LAN"), AssertionError("False is not true : both sockets are closed"),
                      RuntimeError("no port of the test pool is free on both addresses")):
            self.assertFalse(address_loss_sign(error), error)


class OnLanTests(unittest.TestCase):
    def test_a_lost_address_that_comes_back_runs_the_subtest_once_more(self) -> None:
        net = Network(back_after=1)
        body = Body(net, [AssertionError(NOT_STARTED), "served"])
        self.assertEqual(run(self, net, body), "served")
        self.assertEqual(body.calls, 2)

    def test_an_unreachable_network_is_a_sign_too(self) -> None:
        net = Network(back_after=1)
        body = Body(net, [OSError(errno.ENETUNREACH, "Network is unreachable"), "served"])
        self.assertEqual(run(self, net, body), "served")
        self.assertEqual(body.calls, 2)

    def test_an_address_that_does_not_come_back_fails_with_the_first_message_and_the_snapshot(self) -> None:
        net = Network(back_after=None)
        body = Body(net, [AssertionError(NOT_STARTED), "never"])
        with self.assertRaises(AssertionError) as caught:
            run(self, net, body, wait=0.2)
        self.assertIn("EADDRNOTAVAIL", str(caught.exception))
        self.assertIn("SNAPSHOT-OF-THE-NETWORK", str(caught.exception))
        self.assertEqual(body.calls, 1)

    def test_a_failure_while_the_address_is_there_is_not_retried_and_keeps_its_message(self) -> None:
        net = Network()
        failure = AssertionError(NOT_STARTED)
        body = Body(net, [failure, "never"], drop=False)
        with self.assertRaises(AssertionError) as caught:
            run(self, net, body)
        self.assertIs(caught.exception, failure)
        self.assertEqual(body.calls, 1)

    def test_a_failure_without_a_sign_is_not_retried_although_the_address_is_gone(self) -> None:
        net = Network(back_after=1)
        failure = AssertionError("500 != 200")
        body = Body(net, [failure, "never"])
        with self.assertRaises(AssertionError) as caught:
            run(self, net, body)
        self.assertIs(caught.exception, failure)
        self.assertEqual(body.calls, 1)

    def test_at_most_one_retry_and_the_second_failure_names_both(self) -> None:
        net = Network(back_after=1)
        body = Body(net, [AssertionError(NOT_STARTED), AssertionError("both sockets are closed"), "never"])   # the second: any failure
        with self.assertRaises(AssertionError) as caught:
            run(self, net, body)
        text = str(caught.exception)
        self.assertIn("EADDRNOTAVAIL", text)
        self.assertIn("both sockets are closed", text)
        self.assertIn("SNAPSHOT-OF-THE-NETWORK", text)
        self.assertEqual(body.calls, 2)

    def test_an_address_gone_before_the_subtest_fails_with_the_snapshot_and_runs_nothing(self) -> None:
        net = Network(back_after=None)
        net.up = False
        body = Body(net, ["never"])
        with self.assertRaises(AssertionError) as caught:
            run(self, net, body, wait=0.2)
        self.assertIn("SNAPSHOT-OF-THE-NETWORK", str(caught.exception))
        self.assertEqual(body.calls, 0)

    def test_a_skip_inside_the_subtest_stays_a_skip(self) -> None:
        net = Network(back_after=1)
        body = Body(net, [unittest.SkipTest("no LAN")])
        with self.assertRaises(unittest.SkipTest):
            run(self, net, body)
        self.assertEqual(body.calls, 1)


class BindableTests(unittest.TestCase):
    def bind_failing_with(self, code: int):
        real = socket.socket

        class Probe(real):
            def bind(self, address):
                raise OSError(code, "stand-in")
        return mock.patch.object(socket, "socket", Probe)

    def test_a_missing_address_is_reported_not_answered_with_false(self) -> None:
        with self.bind_failing_with(errno.EADDRNOTAVAIL), self.assertRaises(AddressLost) as caught:
            bindable(5151, ADDRESS)
        self.assertIn(ADDRESS, str(caught.exception))

    def test_a_taken_port_is_still_false(self) -> None:
        with self.bind_failing_with(errno.EADDRINUSE):
            self.assertFalse(bindable(5151, ADDRESS))


class SharedHelperTests(unittest.TestCase):
    def test_stable_addresses_takes_its_probe(self) -> None:
        answers = iter([[], [ADDRESS], [ADDRESS]])
        self.assertEqual(stable_addresses(lambda: next(answers), wait=5.0, pause=0.0), [ADDRESS])

    def test_the_snapshot_names_the_lan_address_and_hides_hardware_addresses(self) -> None:
        listing = "en0: flags=8863<UP>\n\tether aa:bb:cc:dd:ee:ff\n\tinet 192.0.2.7 netmask 0xffffff00\n"
        with mock.patch.object(unified_helpers, "lan_address", return_value=ADDRESS), \
                mock.patch.object(unified_helpers.subprocess, "run",
                                  return_value=unified_helpers.subprocess.CompletedProcess(["ifconfig"], 0, stdout=listing, stderr="")):
            text = network_snapshot(notes=("stand-in reachable=True",))
        self.assertIn(f"lan_address={ADDRESS!r}", text)
        self.assertIn("stand-in reachable=True", text)
        self.assertIn("inet 192.0.2.7", text)
        self.assertNotIn("aa:bb:cc", text)


class SettledTests(unittest.TestCase):
    """The address a module decides on when it is collected (`LAN`, the skip of `LanBindTests`): one sample taken while the address is away
    for a moment turned the tests into skips, which `check_skips` fails on a machine whose baseline has none."""

    def counting(self, answers):
        calls = []

        def probe():
            calls.append(1)
            return next(answers)
        return probe, calls

    def test_an_address_away_for_a_moment_is_waited_for(self) -> None:
        probe, calls = self.counting(iter([None, None, ADDRESS]))
        self.assertEqual(settled(probe, wait=5.0, pause=0.0), ADDRESS)
        self.assertEqual(len(calls), 3)

    def test_a_list_of_addresses_is_waited_for_too(self) -> None:
        probe, _ = self.counting(iter([[], [ADDRESS]]))
        self.assertEqual(settled(probe, wait=5.0, pause=0.0), [ADDRESS])

    def test_an_address_there_at_once_costs_no_wait(self) -> None:
        probe, calls = self.counting(iter([ADDRESS]))
        with mock.patch.object(unified_helpers.time, "sleep") as sleep:
            self.assertEqual(settled(probe, wait=5.0, pause=0.3), ADDRESS)
        sleep.assert_not_called()
        self.assertEqual(len(calls), 1)

    def test_a_machine_without_an_address_gets_the_empty_answer_when_the_wait_is_over(self) -> None:
        for empty in (None, []):
            with self.subTest(empty=empty):
                clock = [0.0]
                calls = []

                def probe():
                    calls.append(clock[0])
                    if len(calls) > 20:
                        raise AssertionError("settled went on probing after its wait")
                    return empty
                with mock.patch.object(unified_helpers.time, "monotonic", side_effect=lambda: clock[0]), \
                        mock.patch.object(unified_helpers.time, "sleep", side_effect=lambda pause: clock.__setitem__(0, clock[0] + pause)):
                    found = settled(probe, wait=1.0, pause=0.3)
                self.assertIs(type(found), type(empty))
                self.assertEqual(found, empty)
                self.assertEqual(len(calls), 5)   # at 0, 0.3, 0.6, 0.9 and the last one past the wait, at 1.2


class AssertRefusedTests(unittest.TestCase):
    """A negative check on the LAN address (a socket that listens on this machine only): a refusal passes, a lost address is not a refusal
    (CORE-FLAKE-LAN-2: `assertRaises(OSError)` turned a lost address green)."""

    def connecting(self, outcome, present=True):
        connect = mock.patch.object(unified_helpers.socket, "create_connection", side_effect=outcome if isinstance(outcome, BaseException) else None,
                                    return_value=mock.MagicMock())
        return connect, (lambda address: present)

    def check(self, outcome, present=True):
        connect, there = self.connecting(outcome, present)
        with connect:
            return assert_refused(self, ADDRESS, 5151, present=there)

    def test_a_refusal_passes(self) -> None:
        self.assertIsNone(self.check(ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused")))

    def test_a_timeout_with_the_address_present_fails_and_is_no_lost_address(self) -> None:
        # No answer in time is no refusal: a firewall that drops packets (or a socket that does not answer) proves nothing (CORE-LANGUARD-2).
        with self.assertRaises(AssertionError) as caught:
            self.check(socket.timeout("timed out"))   # the same class as TimeoutError since Python 3.10
        self.assertNotIsInstance(caught.exception, AddressLost)
        self.assertIn("no refusal", str(caught.exception))

    def test_a_timeout_without_the_address_is_a_lost_address(self) -> None:
        with self.assertRaises(AddressLost):
            self.check(TimeoutError("timed out"), present=False)

    def test_the_default_wait_outlasts_the_refusal_on_windows(self) -> None:
        # Windows refuses a closed port of its own LAN address only after about 2 s (SYN retries; measured 2.03-2.07 s on 14.12): a shorter wait
        # times out every time, and the check then never sees a refusal (CORE-LANGUARD-2).
        self.assertGreaterEqual(inspect.signature(assert_refused).parameters["timeout"].default, 5.0)

    def test_a_lost_address_is_no_refusal(self) -> None:
        for error, present in ((OSError(errno.ENETUNREACH, "Network is unreachable"), True),
                               (ConnectionRefusedError(errno.ECONNREFUSED, "Connection refused"), False)):
            with self.subTest(error=error, present=present), self.assertRaises(AddressLost) as caught:
                self.check(error, present)
            self.assertIn(f"{ADDRESS}:5151", str(caught.exception))

    def test_a_connection_taken_fails_and_is_no_lost_address(self) -> None:
        with self.assertRaises(AssertionError) as caught:
            self.check(None)
        self.assertNotIsInstance(caught.exception, AddressLost)
        self.assertIn("took a connection", str(caught.exception))

    def test_on_lan_waits_for_a_lost_address_and_checks_again(self) -> None:
        network = Network(back_after=1)
        outcomes = [OSError(errno.ENETUNREACH, "Network is unreachable"), ConnectionRefusedError(errno.ECONNREFUSED, "refused")]

        def body():
            network.up = False if network.down_polls == 0 else network.up
            with mock.patch.object(unified_helpers.socket, "create_connection", side_effect=outcomes.pop(0)):
                return assert_refused(self, ADDRESS, 5151, present=network.present)
        self.assertIsNone(on_lan(self, ADDRESS, body, wait=1.0, pause=0.0, present=network.present, snapshot=lambda: "SNAPSHOT"))
        self.assertEqual(outcomes, [])   # the lost address was not taken for a refusal: the check ran again, and refused


# The modules whose tests serve on the LAN address (CORE-FLAKE-LAN, CORE-FLAKE-LAN-2): none of them decides to skip on one sample of the address.
# Found by what they import, so a new one is guarded without a list to keep; these five are known and must be found.
KNOWN_LAN_MODULES = frozenset({"test_skillsync_unified_origins", "test_skillsync_unified_loopback", "test_skillsync_unified_network",
                               "test_skillsync_unified_prototype_actions", "test_skillsync_dashboard_ports"})
HELPERS = frozenset({"lan_address", "self_reachable", "settled", "on_lan"})
PROBES = frozenset({"lan_address", "self_reachable"})
SKIPS = frozenset({"skipUnless", "skipIf"})
SET_UP = frozenset({"setUpClass", "setUpModule"})


def called_name(call: ast.Call) -> str | None:
    """`lan_address()` and `unified_helpers.lan_address()` are the same probe."""
    return call.func.id if isinstance(call.func, ast.Name) else call.func.attr if isinstance(call.func, ast.Attribute) else None


def probe_calls(node, names=PROBES) -> list:
    return [found for found in ast.walk(node) if isinstance(found, ast.Call) and called_name(found) in names]


def skips(node) -> bool:
    """`self.skipTest(...)` or `raise unittest.SkipTest(...)` anywhere in `node`."""
    return any(isinstance(found, ast.Call) and called_name(found) in ("skipTest", "SkipTest") for found in ast.walk(node))


def takes_a_lan_helper(node) -> bool:
    """`from unified_helpers import lan_address` (also `tests.unified_helpers`, also `*`) or `unified_helpers.<helper>(...)`."""
    if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[-1] == "unified_helpers":
        return bool({"*", *HELPERS} & {alias.name for alias in node.names})
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr in HELPERS \
        and isinstance(node.func.value, ast.Name) and node.func.value.id == "unified_helpers"


def lan_modules(directory: Path) -> set:
    """The test modules that take a probe or a LAN helper from `unified_helpers`, or define their own `lan_address` (this module only tests
    the helpers)."""
    found = set()
    for path in directory.glob("test_skillsync_*.py"):
        if path.stem == Path(__file__).stem:
            continue
        text = path.read_text(encoding="utf-8")
        if "unified_helpers" not in text and "def lan_address" not in text:   # most modules: no parse needed
            continue
        tree = ast.parse(text)
        if any(takes_a_lan_helper(node) for node in ast.walk(tree)) or any(isinstance(node, ast.FunctionDef) and node.name == "lan_address" for node in tree.body):
            found.add(path.stem)
    return found


def string_constants(tree) -> dict:
    return {target.id: node.value.value for node in tree.body if isinstance(node, ast.Assign) and isinstance(node.value, ast.Constant)
            and isinstance(node.value.value, str) for target in node.targets if isinstance(target, ast.Name)}


def calls_settled(node) -> bool:
    return any(isinstance(found, ast.Call) and called_name(found) == "settled" for found in ast.walk(node))


def unguarded_lan_checks(source: str) -> list:
    """Two forms a module can take without a LAN helper at all (CORE-FLAKE-LAN-2):
    - a skip whose reason names a missing non-loopback address, in a function (and module) that never waits with `settled`;
    - `assertRaises(OSError)` around a connection to an address other than 127.0.0.1/localhost: a lost address passes it green."""
    tree, found = ast.parse(source), []
    constants, module_settles = string_constants(tree), any(calls_settled(node) for node in tree.body if not isinstance(node, (ast.FunctionDef, ast.ClassDef)))

    def reason(call: ast.Call) -> str:
        texts = [argument.value if isinstance(argument, ast.Constant) and isinstance(argument.value, str) else constants.get(getattr(argument, "id", None), "")
                 for argument in (*call.args, *(keyword.value for keyword in call.keywords))]
        return " ".join(text for text in texts if isinstance(text, str))

    for function in (node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef)):
        for call in (node for node in ast.walk(function) if isinstance(node, ast.Call) and called_name(node) in ("skipTest", "SkipTest")):
            if "loopback" in reason(call).lower() and not calls_settled(function) and not module_settles:
                found.append(f"{call.lineno}: a skip for a missing LAN address without settled")
        for block in (node for node in ast.walk(function) if isinstance(node, ast.With)):
            if not any(isinstance(item.context_expr, ast.Call) and called_name(item.context_expr) == "assertRaises"
                       and any(getattr(argument, "id", None) == "OSError" for argument in item.context_expr.args) for item in block.items):
                continue
            for connect in (node for statement in block.body for node in ast.walk(statement) if isinstance(node, ast.Call) and called_name(node) == "create_connection"):
                target = connect.args[0] if connect.args else None
                host = target.elts[0] if isinstance(target, ast.Tuple) and target.elts else None
                if not (isinstance(host, ast.Constant) and host.value in ("127.0.0.1", "localhost")):
                    found.append(f"{connect.lineno}: assertRaises(OSError) on a connection that a lost address passes")
    return found


def one_sample_decisions(source: str) -> list:
    """Where a test module decides to skip on one sample of the address:
    - `lan_address()` assigned at module level, in a class body or in `setUpClass`/`setUpModule`;
    - a `skipUnless`/`skipIf` on a probe called right there;
    - an `if` on a probe that skips in either branch;
    - a function that skips and calls `lan_address()` itself.
    `settled(lan_address)` passes the function (no call), so it is not one sample; `settled(lan_address())` is."""
    tree, found = ast.parse(source), []
    holders = [tree, *(node for node in ast.walk(tree) if isinstance(node, ast.ClassDef)),
               *(node for node in ast.walk(tree) if isinstance(node, ast.FunctionDef) and node.name in SET_UP)]
    for holder in holders:
        for node in holder.body:
            if isinstance(node, (ast.Assign, ast.AnnAssign)) and node.value is not None and probe_calls(node.value, {"lan_address"}):
                found.append(f"{node.lineno}: lan_address() assigned once")
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            for decorator in node.decorator_list:
                if isinstance(decorator, ast.Call) and called_name(decorator) in SKIPS \
                        and any(probe_calls(argument) for argument in (*decorator.args, *(keyword.value for keyword in decorator.keywords))):
                    found.append(f"{decorator.lineno}: a skip decorator on one sample")
        if isinstance(node, ast.If) and probe_calls(node.test) and any(skips(part) for part in (*node.body, *node.orelse)):
            found.append(f"{node.lineno}: a skip on one sample")
        if isinstance(node, ast.FunctionDef) and node.name not in SET_UP and skips(node) and probe_calls(node, {"lan_address"}):
            found.append(f"{node.lineno}: {node.name} skips and samples lan_address() itself")
    return found


class OneSampleGuardTests(unittest.TestCase):
    """An address away for a moment on a CI VM turned one sample into skips, which `check_skips` fails (CORE-FLAKE-LAN-2)."""

    def test_the_lan_modules_never_skip_on_one_sample(self) -> None:
        directory = Path(__file__).resolve().parent
        modules = lan_modules(directory)
        self.assertLessEqual(KNOWN_LAN_MODULES, modules)   # the control: the import scan finds the modules it must guard
        for name in sorted(modules):
            with self.subTest(module=name):
                self.assertEqual(one_sample_decisions((directory / f"{name}.py").read_text(encoding="utf-8")), [])

    def test_no_test_module_checks_the_lan_without_a_helper(self) -> None:
        directory = Path(__file__).resolve().parent
        for path in sorted(directory.glob("test_skillsync_*.py")):
            text = path.read_text(encoding="utf-8")
            if path.stem == Path(__file__).stem or ("loopback" not in text.lower() and "OSError" not in text):
                continue
            with self.subTest(module=path.stem):
                self.assertEqual(unguarded_lan_checks(text), [])

    def test_the_guard_sees_a_lan_check_without_a_helper(self) -> None:
        cases = {
            "def t(self):\n    if not probe:\n        self.skipTest('no non-loopback address on this machine')\n": 1,
            "NO = 'brak adresu spoza loopbacku'\ndef t(self):\n    if not probe:\n        self.skipTest(NO)\n": 1,
            "def t(self):\n    with self.assertRaises(OSError):\n        socket.create_connection((probe, port), timeout=1).close()\n": 1,
        }
        for source, count in cases.items():
            with self.subTest(source=source):
                self.assertEqual(len(unguarded_lan_checks(source)), count, unguarded_lan_checks(source))
        for source in ("def t(self):\n    address = settled(lan_address)\n    if not address:\n        self.skipTest('no non-loopback address')\n",
                       "LAN = settled(lan_address)\ndef t(self):\n    if not LAN:\n        self.skipTest('no non-loopback address')\n",
                       "def t(self):\n    with self.assertRaises(OSError):\n        socket.create_connection(('127.0.0.1', port)).close()\n",
                       "def t(self):\n    with self.assertRaises(OSError):\n        os.replace(a, b)\n"):
            with self.subTest(source=source):
                self.assertEqual(unguarded_lan_checks(source), [])

    def test_the_guard_sees_every_form_of_one_sample(self) -> None:
        cases = {
            "LAN = lan_address()\n": 1,
            "LAN: str | None = unified_helpers.lan_address()\n": 1,
            "LAN = settled(lan_address())\n": 1,
            "class C:\n    LAN = lan_address()\n": 1,
            "class C:\n    @classmethod\n    def setUpClass(cls):\n        cls.lan = lan_address()\n": 1,
            "@unittest.skipUnless(lan_address(), 'no')\nclass C: pass\n": 1,
            "@unittest.skipIf(condition=not self_reachable(LAN), reason='no')\nclass C: pass\n": 1,
            "def t(self):\n    if not self_reachable(LAN):\n        self.skipTest('no')\n": 1,
            "def t(self):\n    if self_reachable(LAN):\n        pass\n    else:\n        raise unittest.SkipTest('no')\n": 1,
            "def t(self):\n    address = lan_address()\n    if not address:\n        self.skipTest('no')\n": 1,
        }
        for source, count in cases.items():
            with self.subTest(source=source):
                self.assertEqual(len(one_sample_decisions(source)), count, one_sample_decisions(source))

    def test_a_settled_address_and_a_probe_outside_a_skip_pass(self) -> None:
        for source in ("LAN = settled(lan_address)\n",
                       "@unittest.skipUnless(settled(addresses), 'no')\nclass C: pass\n",
                       "def t(self):\n    if not LAN:\n        self.skipTest('no')\n",
                       "def addresses():\n    return [lan_address(), STAND_IN if self_reachable(STAND_IN) else None]\n"):
            with self.subTest(source=source):
                self.assertEqual(one_sample_decisions(source), [])

    def test_the_import_scan_finds_a_module_by_what_it_imports(self) -> None:
        root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, root, True)
        (root / "test_skillsync_a.py").write_text("from unified_helpers import UnifiedCase, self_reachable\n", encoding="utf-8")
        (root / "test_skillsync_b.py").write_text("from unified_helpers import UnifiedCase\n", encoding="utf-8")
        (root / "test_skillsync_c.py").write_text("def lan_address():\n    return None\n", encoding="utf-8")
        (root / "test_skillsync_d.py").write_text("from unified_helpers import settled\n", encoding="utf-8")
        (root / "test_skillsync_e.py").write_text("from tests.unified_helpers import *\n", encoding="utf-8")
        (root / "test_skillsync_f.py").write_text("import unified_helpers\nLAN = unified_helpers.lan_address()\n", encoding="utf-8")
        (root / "test_skillsync_g.py").write_text("import unified_helpers\nPORT = unified_helpers.free_port()\n", encoding="utf-8")
        self.assertEqual(lan_modules(root), {"test_skillsync_a", "test_skillsync_c", "test_skillsync_d", "test_skillsync_e", "test_skillsync_f"})


if __name__ == "__main__":
    unittest.main()
