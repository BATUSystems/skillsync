"""K9 (CORE-2400-SMALL): `prototype serve` on a port that is already taken ends with exit 2 and a BLOCKED report naming the port, without a
traceback; the state file of the first server stays as it was and the second `serve` writes none of its own.

The port comes from the test pool (`tests/unified_helpers.free_port`, `SKILLSYNC_TEST_DASHBOARD_PORTS`); the first server holds it in `listen()`,
so the refusal is real (a bare `bind()` with SO_REUSEADDR could pass). The text of `strerror` depends on the system and is not asserted."""
import json
import os
import subprocess
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.test_skillsync_prototype import CLI, PrototypeFixture  # noqa: E402
from tests.unified_helpers import free_port  # noqa: E402

SECRET = '-'.join(('Sekret', 'Haslo', str(9917)))   # assembled at run time: a fake password must not be a literal (secret scan)
ANNOUNCE = 'Serwer prototypów:'
STARTS = 4   # a port that was free can be taken before the bind: another port from the pool


class ServeBusyPortTests(PrototypeFixture):
    def setUp(self):
        super().setUp()
        config = self.base / 'machine.yaml'
        config.write_text(f'prototype:\n  default_password: {SECRET}\n', encoding='utf-8')
        os.chmod(config, 0o600)
        self.env = {**os.environ, 'SKILLSYNC_CONFIG': str(config)}
        self.protos.mkdir(parents=True, exist_ok=True)   # serve refuses a project without the prototypes directory
        self.run_dir = self.root / '.skillsync' / 'prototype' / 'run'
        add = subprocess.run([sys.executable, str(CLI), 'prototype', 'user', 'add', str(self.root), 'dev@example.pl',
                              '--role', 'developer', '--json'], capture_output=True, text=True, timeout=60,
                             cwd=self.base, env=self.env)
        self.assertEqual(add.returncode, 0, add.stdout + add.stderr)

    def serve_argv(self, port):
        return [sys.executable, str(CLI), 'prototype', 'serve', str(self.root), '--port', str(port), '--json']

    def state_snapshot(self):
        if not self.run_dir.is_dir():
            return {}
        return {path.name: path.read_bytes() for path in sorted(self.run_dir.glob('*.json'))}

    def start_first(self):
        """The first server on a port from the pool, announced; returns `(process, port)`."""
        skip = set()
        for _attempt in range(STARTS):
            port = free_port(skip=skip)
            skip.add(port)
            process = subprocess.Popen(self.serve_argv(port), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                       cwd=self.base, env=self.env)
            watchdog = threading.Timer(30, process.kill)
            watchdog.start()
            try:
                announced = any(line.startswith(ANNOUNCE) for line in process.stderr)
            finally:
                watchdog.cancel()
            if announced:
                self.addCleanup(self.stop, process)
                return process, port
            self.stop(process)
        self.fail(f'no first server started on the ports {sorted(skip)}')

    @staticmethod
    def stop(process):
        if process.poll() is None:
            process.terminate()
            try:
                process.communicate(timeout=20)
                return
            except subprocess.TimeoutExpired:
                process.kill()
        process.communicate()

    def test_second_serve_on_a_taken_port_is_refused_and_leaves_the_first_state_alone(self):
        _process, port = self.start_first()
        before = self.state_snapshot()
        self.assertEqual(len(before), 1, before)
        second = subprocess.run(self.serve_argv(port), capture_output=True, text=True, timeout=60, cwd=self.base, env=self.env)
        self.assertEqual(second.returncode, 2, second.stdout + second.stderr)
        self.assertNotIn('Traceback', second.stdout + second.stderr)
        report = json.loads(second.stdout)
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertIn(str(port), report['reason'])
        self.assertNotIn(SECRET, second.stdout + second.stderr)
        self.assertEqual(self.state_snapshot(), before, 'the state file of the first server is unchanged and the second adds none')


if __name__ == '__main__':
    unittest.main()
