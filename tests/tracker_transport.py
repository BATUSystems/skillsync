"""The transport of the tracker tests: the sockets of `http.client` go to a stub on the loopback, every other connection and name lookup is refused
and noted. One implementation of the patches (`_patches`) for both modes:
- `installed(port, log, cap)` or `Transport(...).installed()`: a context manager for a call in the test process (`unittest.mock.patch.object`,
  undone on every way out);
- run as a script, `python tracker_transport.py <cli> <argv...>`: patches the new interpreter for good and runs `<cli>` as `__main__`; the port,
  the log and the cap come from the environment (`Transport.environ()`).

Only the opening of the socket is replaced (plain TCP to the stub instead of TLS to the real host) and the scheme, host and timeout the client
asked for are noted: `urllib`, the redirect handling, the headers and the drivers are the production ones. TLS itself and the verification of
certificates are not covered. A Python without the `ssl` module has no HTTPS: the script puts a stand-in of `HTTPSConnection` in before
`urllib.request` is imported; in the test process that is too late, so `installed` refuses there (`IN_PROCESS_POSSIBLE`).
The patches are on classes and a module: they hold for every thread of the process while the context is open.
The script must not become slower to start: `unittest.mock` is imported only by `installed`."""
import contextlib
import http.client
import json
import os
import socket
import sys
from collections import namedtuple

SCRIPT = os.path.abspath(__file__)
LOOPBACK = ('127.0.0.1', '::1', 'localhost')
DEFAULT_CAP = 30   # seconds: the longest a connection to the stub waits, whatever the client asked for
IN_PROCESS_POSSIBLE = hasattr(http.client, 'HTTPSConnection')


def _patches(port, log, cap):
    """`(owner, name, replacement)` of everything that is replaced; the functions replaced now are the ones the replacements call."""
    real_connect, real_connect_ex, real_lookup = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def note(*row):
        with open(log, 'a', encoding='utf-8') as handle:
            handle.write(json.dumps(row) + '\n')

    def check(host):
        if host not in LOOPBACK:
            note('refused', str(host), None, None)
            raise OSError('refused by the test')

    def connect(sock, address):
        check(address[0] if isinstance(address, tuple) else address)
        return real_connect(sock, address)

    def connect_ex(sock, address):
        check(address[0] if isinstance(address, tuple) else address)
        return real_connect_ex(sock, address)

    def lookup(host, *args, **kwargs):
        check(host.decode() if isinstance(host, bytes) else host)
        return real_lookup(host, *args, **kwargs)

    def to_stub(self):
        wanted = self.timeout if isinstance(self.timeout, (int, float)) else None
        note('https' if isinstance(self, http.client.HTTPSConnection) else 'http', self.host, self.port, wanted)
        self.sock = socket.create_connection(('127.0.0.1', port), min(wanted or cap, cap))

    return ((socket.socket, 'connect', connect), (socket.socket, 'connect_ex', connect_ex), (socket, 'getaddrinfo', lookup),
            (http.client.HTTPConnection, 'connect', to_stub), (http.client.HTTPSConnection, 'connect', to_stub))


@contextlib.contextmanager
def installed(port, log, cap=DEFAULT_CAP):
    """The patches for the block, in this process."""
    from unittest import mock
    if not IN_PROCESS_POSSIBLE:
        raise RuntimeError('this Python has no HTTPS: the transport works only in a new interpreter (run this module as a script)')
    with contextlib.ExitStack() as undo:
        for owner, name, replacement in _patches(port, log, cap):
            undo.enter_context(mock.patch.object(owner, name, replacement))
        yield


class Transport(namedtuple('Transport', 'port log cap', defaults=(DEFAULT_CAP,))):
    """Where one call goes: the port of the stub, the file of the noted connections and the cap of the timeout."""

    def installed(self):
        return installed(*self)

    def environ(self):
        """The variables that the script reads."""
        return {'STUB_PORT': str(self.port), 'STUB_CONNECTIONS': str(self.log), 'STUB_TIMEOUT': str(self.cap)}


def main():
    """The script: patches this interpreter and runs `sys.argv[1]` with the rest of the arguments."""
    port, log = int(os.environ['STUB_PORT']), os.environ['STUB_CONNECTIONS']
    cap = float(os.environ.get('STUB_TIMEOUT') or DEFAULT_CAP)
    if not hasattr(http.client, 'HTTPSConnection'):   # a Python without `ssl`: a stand-in, defined before `urllib.request` is imported
        class HTTPSConnection(http.client.HTTPConnection):
            default_port = 443

            def __init__(self, *args, context=None, check_hostname=None, **kwargs):
                super().__init__(*args, **kwargs)

        http.client.HTTPSConnection = HTTPSConnection
    for owner, name, replacement in _patches(port, log, cap):
        setattr(owner, name, replacement)
    import runpy
    cli = sys.argv[1]
    sys.argv = sys.argv[1:]
    sys.path[0] = os.path.dirname(cli)   # the directory of this script leaves the path
    runpy.run_path(cli, run_name='__main__')


if __name__ == '__main__':
    main()
