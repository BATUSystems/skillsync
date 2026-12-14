"""CORE-FLAKE-LAN: the helpers of the tests that run a server on the LAN address of this machine. The address of a CI VM can go away for a
moment while a test runs (`EADDRNOTAVAIL` on bind, `ENETUNREACH` on connect); only that precondition of the environment is retried, once,
and only while the address is really gone, never what the product does. No network is used here: the probe and the bind are stand-ins.
python3 -m unittest tests.test_skillsync_unified_lan_helpers
"""
from __future__ import annotations

import errno
import socket
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import unified_helpers  # noqa: E402
from unified_helpers import AddressLost, address_loss_sign, network_snapshot, on_lan, settled, stable_addresses  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
