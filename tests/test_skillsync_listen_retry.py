"""The start of the dashboard and prototype servers retries a `listen()` refused with "address in use".

On Linux two sockets with `SO_REUSEADDR` can both pass `bind()`, and when both call `listen()` at once both get `EADDRINUSE`: two
starts of one port at the same moment then left no server at all. The refusal of `listen()` is retried a few times with a random
pause; a port that somebody really holds refuses `bind()` already and is not retried. The cases inject the refusals."""
import errno
import http.server
import os
import socket
import socketserver
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from skillsync_workflow import dashboard_http as dh  # noqa: E402
from skillsync_workflow import prototype_server as ps  # noqa: E402

REAL_ACTIVATE = socketserver.TCPServer.server_activate
REAL_BIND = socketserver.TCPServer.server_bind


class Refusing:
    """`server_activate` that raises `error` for the first `times` calls, then listens; counts the calls and keeps the sockets."""

    def __init__(self, times, error=errno.EADDRINUSE):
        self.times, self.error, self.sockets = times, error, []

    def __call__(self, server):
        self.sockets.append(server.socket)
        if len(self.sockets) <= self.times:
            raise OSError(self.error, os.strerror(self.error))
        REAL_ACTIVATE(server)


def dashboard_server(port=0):
    return dh.Server(('127.0.0.1', port), http.server.BaseHTTPRequestHandler)


def prototype_server(port=0):
    return ps.PrototypeHTTPServer(('127.0.0.1', port), http.server.BaseHTTPRequestHandler, mock.Mock())


def origin_server(port=0):
    return dh.PrototypeOriginServer(('127.0.0.1', port), http.server.BaseHTTPRequestHandler, mock.Mock())


SERVERS = (('dashboard', dashboard_server), ('prototype', prototype_server), ('prototype origin', origin_server))


class ListenRefusedOnce(unittest.TestCase):
    def patched(self, refusing):
        return mock.patch.object(socketserver.TCPServer, 'server_activate', lambda server: refusing(server))

    def test_a_transient_refusal_is_retried_and_the_server_listens(self):
        for name, make in SERVERS:
            refusing = Refusing(2)
            with self.subTest(server=name), self.patched(refusing):
                server = make()
                self.addCleanup(server.server_close)
                self.assertEqual(len(refusing.sockets), 3)
                self.assertEqual([sock.fileno() for sock in refusing.sockets[:2]], [-1, -1])   # the refused sockets are closed
                socket.create_connection(('127.0.0.1', server.server_address[1]), timeout=5).close()

    def test_a_refusal_that_lasts_is_raised_as_before_after_a_bounded_wait(self):
        for name, make in SERVERS:
            refusing = Refusing(10 ** 9)
            with self.subTest(server=name), self.patched(refusing):
                started = time.monotonic()
                with self.assertRaises(OSError) as caught:
                    make()
                self.assertLess(time.monotonic() - started, 2.0)
                self.assertEqual((caught.exception.errno, caught.exception.strerror),
                                 (errno.EADDRINUSE, os.strerror(errno.EADDRINUSE)))
                self.assertEqual(len(refusing.sockets), ps.LISTEN_ATTEMPTS)
                self.assertEqual({sock.fileno() for sock in refusing.sockets}, {-1})

    def test_the_pauses_are_random_and_add_up_to_about_a_tenth_of_a_second(self):
        pauses = []
        with self.patched(Refusing(10 ** 9)), mock.patch.object(ps.time, 'sleep', pauses.append), self.assertRaises(OSError):
            dashboard_server()
        low, high = ps.LISTEN_PAUSE
        self.assertEqual(len(pauses), ps.LISTEN_ATTEMPTS - 1)
        self.assertTrue(all(low <= pause <= high for pause in pauses), pauses)
        self.assertGreater(len(set(pauses)), 1)
        self.assertLessEqual(high * (ps.LISTEN_ATTEMPTS - 1), 0.2)

    def test_another_error_of_listen_is_not_retried(self):
        refusing = Refusing(10 ** 9, errno.EACCES)
        for name, make in SERVERS:
            del refusing.sockets[:]
            with self.subTest(server=name), self.patched(refusing):
                with self.assertRaises(OSError) as caught:
                    make()
                self.assertEqual((caught.exception.errno, len(refusing.sockets)), (errno.EACCES, 1))

    def test_a_port_somebody_holds_is_refused_by_bind_and_not_retried(self):
        with socket.socket() as holder:
            holder.bind(('127.0.0.1', 0))
            holder.listen()
            port = holder.getsockname()[1]
            for name, make in SERVERS:
                binds = []

                def bind(server):
                    binds.append(1)
                    REAL_BIND(server)

                with self.subTest(server=name), mock.patch.object(socketserver.TCPServer, 'server_bind', bind), \
                        mock.patch.object(ps, '_WINDOWS', False):
                    with self.assertRaises(OSError):
                        make(port)
                    self.assertEqual(len(binds), 1)


if __name__ == '__main__':
    unittest.main()
