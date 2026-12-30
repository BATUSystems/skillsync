"""CORE-2500 F3 (K8, K9, K12): text of an `OSError` in JSON fields and HTTP answers is English (`errno` name and a description of our own),
never the `strerror` of the operating system.

K9: one group per command or endpoint of the plan section `Miejsca dla K9`, each with a Polish `strerror` injected. K12: a busy port, a bad host
and a refusal of `listen()` in a SUBPROCESS, the Polish `strerror` injected by a `sitecustomize` of the test directory.
Run: `python3 -m unittest tests.test_skillsync_oserrors` (PYTHONPATH=.:tests, SKILLSYNC_CONFIG in a temporary directory). Ports of the
subprocess tests: `SKILLSYNC_TEST_DASHBOARD_PORTS` (`first-last`, default 5180-5189) and 0.
"""
import argparse
import ast
import contextlib
import errno
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import common  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard, attach as dashboard_attach, detach as dashboard_detach, http as dashboard_http, token as dashboard_token
from skillsync_workflow import project_context, prototype, status  # noqa: E402
from skillsync_workflow.security import winacl  # noqa: E402
from skillsync_workflow import prototype_server as ps  # noqa: E402
from tests.test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402
from tests.test_skillsync_prototype import PrototypeFixture  # noqa: E402
from tests.test_skillsync_prototype_server import forbidden_imports, scan_forbidden  # noqa: E402
# modules, not classes: their tests are not collected a second time
import tests.test_skillsync_prototype_chat_accept as chat_tests  # noqa: E402
import tests.test_skillsync_prototype_cli as cli_tests  # noqa: E402

try:   # a Python built without OpenSSL has no `ssl` (the pass-through of its errors is then not testable)
    import ssl
except ImportError:
    ssl = None

try:   # absent before the fix: every test of it then fails by itself, the other tests still run
    from skillsync_workflow import oserrors
except ImportError:
    oserrors = None

PL_BUSY = 'Adres jest już używany'
PL_DENIED = 'Odmowa dostępu'
PL_NAME = 'Nazwa lub usługa nieznana'
PL_ALL = (PL_BUSY, PL_DENIED, PL_NAME)
BUSY = 'EADDRINUSE: Address already in use'
DENIED = 'EACCES: Permission denied'
SECRET = os.path.abspath(os.sep + os.path.join('abs', 'secret-dir', 'file.json'))
DENIED_AT = f'{DENIED}: {SECRET!r}'   # the variant with the path, where the old code used `str(error)`


def denied(*filename):
    return OSError(errno.EACCES, PL_DENIED, *filename)


def emitted(call):
    """`(exit code, report)` of a command handler that prints one JSON object."""
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        code = call()
    return code, json.loads(out.getvalue())


class Assertions(unittest.TestCase):
    def assert_translated(self, text, expected=DENIED):
        self.assertIn(expected, text)
        for polish in PL_ALL:
            self.assertNotIn(polish, text)


# ── K8: the function ─────────────────────────────────────────────────────────

class Describe(Assertions):
    def setUp(self):
        self.assertIsNotNone(oserrors, 'skillsync_workflow/oserrors.py is missing')

    def test_name_and_our_own_description(self):
        self.assertEqual(oserrors.describe(OSError(errno.EADDRINUSE, PL_BUSY)), BUSY)
        self.assertEqual(oserrors.describe(denied()), DENIED)
        self.assertEqual(oserrors.describe(FileNotFoundError(errno.ENOENT, 'x')), 'ENOENT: No such file or directory')

    def test_path_variant_one_and_two_paths_and_bare_variant_without_path(self):
        error = OSError(errno.EACCES, PL_DENIED, SECRET)
        self.assertEqual(oserrors.describe(error), DENIED)
        self.assertEqual(oserrors.describe(error, paths=True), f'{DENIED}: {SECRET!r}')
        two = OSError(errno.EXDEV, 'x', 'a', None, 'b')
        self.assertEqual(oserrors.describe(two, paths=True), "EXDEV: Invalid cross-device link: 'a' -> 'b'")
        self.assertEqual(oserrors.describe(two), 'EXDEV: Invalid cross-device link')

    def test_winerror_different_from_errno_is_appended(self):
        error = denied(SECRET)
        error.winerror = 5
        self.assertEqual(oserrors.describe(error), f'{DENIED} (WinError 5)')
        self.assertEqual(oserrors.describe(error, paths=True), f'{DENIED} (WinError 5): {SECRET!r}')
        same = OSError(errno.EACCES, 'x')
        same.winerror = errno.EACCES
        self.assertEqual(oserrors.describe(same), DENIED)

    def test_winsock_names_take_the_posix_form(self):
        with mock.patch.dict(errno.errorcode, {10048: 'WSAEADDRINUSE', 10013: 'WSAEACCES', 11001: 'WSAHOST_NOT_FOUND'}):
            self.assertEqual(oserrors.describe(OSError(10048, PL_BUSY)), BUSY)
            self.assertEqual(oserrors.describe(OSError(10013, 'x')), DENIED)
            self.assertEqual(oserrors.describe(OSError(11001, 'x')), 'WSAHOST_NOT_FOUND: operating system error')

    def test_unknown_name_and_unknown_number(self):
        with mock.patch.dict(errno.errorcode, {99999: 'EMADEUP'}):
            self.assertEqual(oserrors.describe(OSError(99999, PL_DENIED)), 'EMADEUP: operating system error')
        self.assertEqual(oserrors.describe(OSError(99998, PL_DENIED)), 'errno 99998: operating system error')

    def test_name_resolution_errors(self):
        for kind in (socket.gaierror, socket.herror):
            self.assertEqual(oserrors.describe(kind(-2, PL_NAME)), 'name resolution failed (code -2)')
            self.assertEqual(oserrors.describe(kind(-2, PL_NAME), paths=True), 'name resolution failed (code -2)')

    def test_url_error_reason_goes_through_the_same_function(self):
        text = oserrors.describe(urllib.error.URLError(ConnectionRefusedError(errno.ECONNREFUSED, PL_DENIED)))
        self.assertEqual(text, '<urlopen error ECONNREFUSED: Connection refused>')
        plain = urllib.error.URLError('unknown url type: x')
        self.assertEqual(oserrors.describe(plain), str(plain))

    def test_passthrough_not_oserror_errno_none_ssl_and_own_message(self):
        tls = [ssl.SSLError(1, '[SSL] bad')] if ssl else []
        for error in (ValueError('x: y'), OSError('the state directory is a link'), TimeoutError('timed out'), *tls):
            for paths in (False, True):
                self.assertEqual(oserrors.describe(error, paths=paths), str(error))
        own = oserrors.own_error(errno.EADDRINUSE, 'Address already in use: 127.0.0.1:1, loopback socket beside x')
        self.assertEqual(oserrors.describe(own), 'Address already in use: 127.0.0.1:1, loopback socket beside x')   # as `.strerror` gave it
        self.assertEqual(oserrors.describe(own, paths=True), str(own))

    def test_mixin_keeps_the_class_and_the_bare_variant_never_adds_the_path(self):
        own = oserrors.own_error(errno.EACCES, 'the file is read-only', SECRET)
        self.assertIsInstance(own, PermissionError)
        self.assertIsInstance(own, oserrors.OwnMessage)
        self.assertEqual(type(own).__name__, 'PermissionError')
        self.assertEqual(oserrors.describe(own, paths=True), str(own))
        self.assertEqual(oserrors.describe(own), 'the file is read-only')

    def test_a_subclass_without_the_marker_is_translated(self):
        self.assertEqual(oserrors.describe(ps.ListenRefused(errno.EADDRINUSE, PL_BUSY)), BUSY)
        self.assertEqual(oserrors.describe(PermissionError(errno.EACCES, PL_DENIED)), DENIED)

    def test_the_own_messages_of_production_code_are_marked(self):
        with tempfile.TemporaryDirectory() as directory:
            loop = Path(directory) / 'a'
            try:
                os.symlink(loop, loop)
            except (OSError, NotImplementedError):
                self.skipTest('no symbolic links')
            with mock.patch.object(Path, 'resolve', lambda self, strict=False: self):   # the branch of the Pythons that return the stuck path
                with self.assertRaises(OSError) as looped:
                    common.resolve_loop_checked(loop)
        self.assertIsInstance(looped.exception, oserrors.OwnMessage)
        with mock.patch.object(dashboard_http.ports, 'loopback_companion', return_value='127.0.0.1'):
            server = SimpleNamespace(server_address=('10.0.0.1', 5180))
            with mock.patch.object(dashboard_http.ports, 'port_taken', return_value=True):
                with self.assertRaises(OSError) as taken:
                    dashboard_http.open_loopback_companion(server, 5180, None)
            self.assertIsInstance(taken.exception, oserrors.OwnMessage)
            with mock.patch.object(dashboard_http.ports, 'port_taken', return_value=False):
                with self.assertRaises(OSError) as wrapped:
                    dashboard_http.open_loopback_companion(server, 5180, mock.Mock(side_effect=OSError(errno.EADDRINUSE, PL_BUSY)))
        self.assertIsInstance(wrapped.exception, oserrors.OwnMessage)
        self.assertEqual(wrapped.exception.strerror, f'{BUSY}: 127.0.0.1:5180, loopback socket beside 10.0.0.1')

    def test_table_matches_this_system(self):
        if not sys.platform.startswith('linux'):
            self.skipTest('the descriptions are those of Linux')
        wrong = {name: (text, os.strerror(getattr(errno, name))) for name, text in oserrors.DESCRIPTIONS.items()
                 if hasattr(errno, name) and os.strerror(getattr(errno, name)) != text}
        self.assertEqual(wrong, {})
        for name in ('EACCES', 'EPERM', 'ENOENT', 'EEXIST', 'EADDRINUSE', 'EADDRNOTAVAIL', 'ECONNREFUSED', 'ENOSPC', 'EROFS', 'ELOOP'):
            self.assertIn(name, oserrors.DESCRIPTIONS)


class Standalone(Assertions):
    source_path = ROOT / 'skillsync_workflow' / 'oserrors.py'

    def test_module_is_stdlib_only_python_38_without_package_imports(self):
        self.assertTrue(self.source_path.is_file(), 'skillsync_workflow/oserrors.py is missing')
        source = self.source_path.read_text(encoding='utf-8')
        ast.parse(source, feature_version=(3, 8))
        self.assertEqual(scan_forbidden(source), [])
        self.assertEqual(forbidden_imports(source), [])

    def test_copied_single_server_file_gives_the_errno_name_without_strerror(self):
        program = '''
import errno, importlib.util, json, os, sys
try:
    import ssl
except ImportError:
    ssl = None
spec = importlib.util.spec_from_file_location('prototype_server', sys.argv[1])
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
def refuse(path):
    raise OSError(errno.EACCES, 'Odmowa dost\\u0119pu', os.path.abspath(os.sep + 'abs'))
real, os.lstat = os.lstat, refuse
problem = module.link_directory_problem('run')
os.lstat = real
print(json.dumps({'problem': problem,
    'none': module.os_error_text(OSError('own words')),
    'ssl': module.os_error_text(ssl.SSLError(1, 'bad certificate')) if ssl else 'bad certificate',
    'own': module.os_error_text(module.own_os_error(errno.EIO, 'no progress while writing')),
    'unknown': module.os_error_text(OSError(99998, 'x')),
    'path': module.os_error_text(OSError(errno.EACCES, 'x', 'rel'), paths=True),
    'package': module.__package__}))
'''
        with tempfile.TemporaryDirectory() as directory:
            target = os.path.join(directory, 'prototype_server.py')
            shutil.copy(str(ROOT / 'skillsync_workflow' / 'prototype_server.py'), target)
            run = subprocess.run([sys.executable, '-I', '-c', program, target], cwd=directory, capture_output=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr.decode('utf-8', 'replace'))
        found = json.loads(run.stdout)
        self.assertEqual(found['problem'], 'cannot stat (EACCES: operating system error)')
        self.assertEqual(found['none'], 'own words')
        self.assertIn('bad certificate', found['ssl'])
        self.assertIn('no progress while writing', found['own'])
        self.assertEqual(found['unknown'], 'errno 99998: operating system error')
        self.assertEqual(found['path'], "EACCES: operating system error: 'rel'")


# ── K9: shared helpers, status and approvals ─────────────────────────────────

class SharedHelpers(Assertions):
    def test_status_message_keeps_the_path_and_masks_secrets(self):
        value = ''.join(('Zq7', 'Kw2', 'Xv9', 'Lm4'))   # composed at run time: no literal for a secret scanner to find
        path = os.path.join(os.path.dirname(SECRET), ''.join(('tok', 'en=', value)))
        text = status._message(denied(path), 500)
        self.assert_translated(text, f'{DENIED}: ')
        self.assertIn('secret-dir', text, 'the path stays')
        self.assertIn('=[REDACTED]', text)
        self.assertNotIn(value, text)

    def test_raw_text(self):
        self.assert_translated(dashboard_token.raw_text(denied(SECRET)), f'{DENIED}: ')

    def test_prototype_error_text_stays_relative_and_has_no_strerror(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory).resolve()
            text = prototype._error_text(OSError(errno.EACCES, PL_DENIED, str(repo / 'secret-dir')), repo)
        self.assertEqual(text, f'{DENIED}: secret-dir')

    def test_the_wrapper_of_the_main_manifest(self):
        project = SimpleNamespace(main_path=str(ROOT))
        with mock.patch.object(common, 'read_project', side_effect=denied(SECRET)):
            with self.assertRaises(ValueError) as caught:
                dashboard_token._main_manifest(project, ROOT, {})
        self.assert_translated(str(caught.exception))


class StatusAndApprovals(Assertions, WorkflowFixture):
    def args(self, **extra):
        return SimpleNamespace(path=str(self.root), json=True, **extra)

    def test_status(self):
        with mock.patch.object(status, 'project_status', side_effect=denied(SECRET)):
            code, report = emitted(lambda: status._cmd_status(self.args()))
        self.assertEqual((code, report['status']), (2, 'BLOCKED'), report)
        self.assert_translated(report['reason'])

    def test_plan_and_spec_approve(self):
        for kind, folder in (('plan', 'plans'), ('spec', 'specs')):
            self.write(f'docs/{folder}/p.md', '# X\n\nStatus: draft\n')
            args = self.args(doc=f'docs/{folder}/p.md', doc_kind=kind, doc_action='approve', expect_sha=None, layers=None, manifest=None)
            with self.subTest(kind=kind), mock.patch.object(status, 'set_doc_status', side_effect=denied(SECRET)):
                code, report = emitted(lambda: status._cmd_doc(args))
                self.assertEqual((code, report['status']), (2, 'BLOCKED'), report)
                self.assert_translated(report['reason'])

    def test_http_post_approve(self):
        offer = {'kind': 'spec', 'path': 'docs/specs/s.md', 'state': 'waiting', 'word': 'GO plan', 'sha': 'a' * 40, 'reason': None, 'run': None}
        board = SimpleNamespace(approvals=True, root=self.root, _approve_lock=threading.Lock(), lang=lambda fresh=False: 'en',
                                status=lambda plan: {'approvals': {'actions': [offer]}})
        with mock.patch.object(status, 'set_doc_status', side_effect=denied(SECRET)):
            code, body = dashboard_http.Board.approve(board, 'spec', 'docs/specs/s.md', 'a' * 40)
        self.assertEqual((code, body['code']), (409, 'statusRefused'), body)
        self.assert_translated(body['error'])


# ── K9: `dashboard` commands ─────────────────────────────────────────────────

class DashboardCommands(Assertions, WorkflowFixture):
    def args(self, **extra):
        return SimpleNamespace(path=str(self.root), json=True, **extra)

    def test_url(self):
        with mock.patch.object(project_context, 'load_layer_project', side_effect=denied(SECRET)) as load:
            code, report = emitted(lambda: dashboard_token.url_command(self.args(language=None, port=None, host=None, layers=None)))
        load.assert_called_once()
        self.assertEqual((code, report['code']), (2, 'invalid_project'), report)
        self.assert_translated(report['reason'])

    def test_show_and_metrics(self):
        for command, builder, extra in ((dashboard._cmd_show, 'build_status', {'plan': None, 'language': None}),
                                        (dashboard._cmd_metrics, 'build_metrics', {'plan': None, 'run_id': 'R-1'})):
            with self.subTest(builder=builder), mock.patch.object(dashboard, builder, side_effect=denied(SECRET)):
                code, report = emitted(lambda: command(self.args(**extra)))
                self.assertEqual((code, report['status']), (2, 'BLOCKED'), report)
                self.assert_translated(report['reason'])

    def test_metrics_with_unreadable_run_records(self):
        from skillsync_workflow import runs
        self.write('.skillsync/runs/R-1/checkpoints.log', 'RUN=2026-12-03T10:00:00Z\n')
        with mock.patch.object(runs, '_store_path', side_effect=denied(SECRET)):
            code, report = emitted(lambda: dashboard._cmd_metrics(self.args(plan=None, run_id='R-1')))
        self.assertEqual((code, report['status']), (2, 'BLOCKED'), report)
        self.assertIn('run records: ', report['reason'])
        self.assert_translated(report['reason'])

    def test_attach_and_detach_marker_have_no_path_where_only_strerror_was_used(self):
        for action, command in (('attach', dashboard_attach.attach_command), ('detach', dashboard_attach.detach_command)):
            args = self.args(dashboard_action=action)
            with self.subTest(action=action), mock.patch.object(dashboard_attach, action, side_effect=denied(SECRET)):
                code, report = emitted(lambda: command(args))
                self.assertEqual((code, report['code']), (2, 'marker_failed'), report)
                self.assert_translated(report['reason'])
                self.assertNotIn('secret-dir', report['reason'])

    def test_serve_detach_log_and_start(self):
        plan = SimpleNamespace(mode='new', legacy=None, root=self.root, lang='en')
        args = self.args(language=None, port=None)
        for place, open_log, start in (('log', mock.Mock(side_effect=denied(SECRET)), None),
                                       ('start', mock.Mock(return_value=(self.base / 'x.log', io.StringIO())), mock.Mock(side_effect=denied(SECRET)))):
            with self.subTest(place=place), mock.patch.object(dashboard_token, 'plan_serve', return_value=plan), \
                    mock.patch.object(dashboard_detach.servers, 'sweep_dead'), mock.patch.object(dashboard_detach, 'running_here', return_value=[]), \
                    mock.patch.object(dashboard_detach, 'open_log', open_log), mock.patch.object(dashboard_detach, 'start_server', start):
                code, report = emitted(lambda: dashboard_detach.serve_detached(args, argv=['x']))
                self.assertEqual((code, report['code']), (2, 'detach_failed'), report)
                self.assert_translated(report['reason'])


# ── K9: `prototype` commands ─────────────────────────────────────────────────

class PrototypeCommands(Assertions, PrototypeFixture):
    def setUp(self):
        super().setUp()
        self.init()

    def project(self):
        return common.read_project(str(self.root))

    def test_manifest_path_validation(self):
        with mock.patch.object(prototype, 'contained', side_effect=denied(SECRET)):
            path, error = prototype.resolve_repo_path(self.root, 'docs/x', 'prototype.root')
        self.assertIsNone(path)
        self.assertEqual(error, f'prototype.root: {DENIED}')

    def test_read_of_a_project_file(self):
        with mock.patch.object(os, 'lstat', side_effect=denied(SECRET)):
            data, reason = prototype.read_regular_bytes('x', 10)
        self.assertEqual((data, reason), (None, f'unreadable ({DENIED})'))

    def test_accept_offer(self):
        root, manifest = self.project()
        with mock.patch.object(ps.CommentsStore, 'state', side_effect=denied(SECRET)):
            report = prototype._offer_chat_acceptance(root, prototype._settings(root, manifest) | {'chat_accept': True}, 'demo', None, 'en')
        self.assertEqual((report['status'], report['error']), ('BLOCKED', 'write_failed'), report)
        self.assert_translated(report['reason'])

    def test_gate(self):
        root, manifest = self.project()
        with mock.patch.object(ps, 'screen_hashes', side_effect=denied(SECRET)):
            report = prototype.prototype_gate(root, manifest, slugs=['demo'])
        self.assertEqual(report['error'], 'prototype_unreadable', report)
        self.assert_translated(report['reason'])

    def test_writing_warning(self):
        root, manifest = self.project()
        with mock.patch.object(prototype, '_ensure_lines', side_effect=denied(SECRET)):
            report = prototype.writing_prototype(root, manifest, 'demo', 'start')
        self.assertEqual(report['status'], 'PASS', report)
        self.assert_translated(' '.join(report['warnings']))

    def test_generic_blocked_answer_of_every_action(self):
        handler = prototype._run(mock.Mock(side_effect=denied(SECRET)))
        code, report = emitted(lambda: handler(SimpleNamespace(path=str(self.root), json=True, language=None)))
        self.assertEqual((code, report['status']), (2, 'BLOCKED'), report)
        self.assert_translated(report['reason'])

    def test_login_link(self):
        for place in ('read_project', 'login_link_prototype'):
            with self.subTest(place=place), mock.patch.object(prototype, place, side_effect=denied(SECRET)):
                code, report = emitted(lambda: prototype._login_link_handler(SimpleNamespace(path=str(self.root), json=True, language=None)))
                self.assertEqual((code, report['status']), (2, 'BLOCKED'), report)
                self.assert_translated(report['reason'])

    def test_login_link_directory_has_no_path_of_the_error(self):
        with mock.patch.object(os, 'lstat', side_effect=denied(SECRET)):
            self.assertEqual(ps.link_directory_problem('run'), f'cannot stat ({DENIED})')
        with mock.patch.object(ps, 'link_directory_problem', side_effect=['missing']), \
                mock.patch.object(os, 'makedirs', side_effect=denied(SECRET)):
            self.assertEqual(ps.link_prepare_run_dir('run'), f'cannot create ({DENIED})')

    def test_login_link_errors_have_no_path_of_the_error(self):
        with mock.patch.object(ps, 'link_directory_problem', side_effect=[None, 'missing']), \
                mock.patch.object(ps, '_link_make_private_dir', side_effect=denied(SECRET)):
            with self.assertRaises(ps.LoginLinkError) as created:
                ps.link_login_dir(str(self.base / 'run'), create=True)
        self.assert_translated(created.exception.message)
        self.assertNotIn('secret-dir', created.exception.message)
        with mock.patch.object(ps, 'link_login_dir', return_value=str(self.base / 'run' / 'login')), \
                mock.patch.object(ps, '_link_sweep', return_value=0), mock.patch.object(os, 'open', side_effect=denied(SECRET)):
            with self.assertRaises(ps.LoginLinkError) as written:
                ps.link_issue(str(self.base / 'run'), 'a@b.c', '/')
        self.assert_translated(written.exception.message)
        self.assertNotIn('secret-dir', written.exception.message)

    def test_audit_has_no_path_of_the_error(self):
        with mock.patch.object(ps, '_link_audit_rotate', side_effect=denied(SECRET)):
            reason = ps.link_audit_problem(str(self.base))
        self.assert_translated(reason)
        self.assertNotIn('secret-dir', reason)

    def test_restore_and_iterate_messages_of_the_http_answer(self):
        directory = str(self.proto_dir())
        with mock.patch.object(ps, 'iteration_directory', return_value=directory), \
                mock.patch.object(os.path, 'isfile', return_value=True), mock.patch.object(ps, 'read_raw_index', side_effect=denied(SECRET)):
            with self.assertRaises(ps.PrototypeServerError) as restore:
                ps.plan_restore(directory, {}, 's1', 1)
            with self.assertRaises(ps.PrototypeServerError) as iterate:
                ps._iterate_after_recovery(None, directory, 'agent', None, {'appended': []}, [])
        for caught in (restore, iterate):
            self.assert_translated(caught.exception.message)

    def test_users_file_state(self):
        (self.root / 'users.json').write_text('{}', encoding='utf-8')
        with mock.patch.object(prototype, '_users', side_effect=denied(SECRET)):
            records, error, message = prototype._users_state(self.root, 'users.json')
        self.assertEqual((records, error), (None, 'users_file_invalid'))
        self.assert_translated(message)

    def test_windows_acl_warning(self):
        with mock.patch.object(winacl, '_get_backend', side_effect=denied(SECRET)):
            restricted, warning = winacl._restrict(str(self.base / 'file'), False)   # the warning of `private_notes` (`prototype serve` errors)
        self.assertFalse(restricted)
        self.assert_translated(warning)


# ── K9: `prototype migrate`, `iterate`, `accept`, `question`, merges ─────────

def command_line(*argv):
    """`(exit code, report)` of `skillsync prototype ...` in this process: the real parser and handler, so an injected fault applies."""
    parser = argparse.ArgumentParser()
    prototype.register(parser.add_subparsers())
    args = parser.parse_args(['prototype', *map(str, argv)])
    return emitted(lambda: args.func(args))


class MigrateCommand(Assertions, cli_tests.SpriteFixture):
    def run_migrate(self):
        return prototype.migrate_prototype(self.root, self.manifest, self.layerset(), 'demo', assets=str(self.assets))

    def test_hashes_after_the_migration_not_computed(self):
        self.prepare()   # two accepted screens: the comparison of the acceptances runs
        with mock.patch.object(prototype, '_stage_for_hashes', side_effect=denied(SECRET)) as stage:
            report = self.run_migrate()
        stage.assert_called_once()
        self.assertEqual(report['status'], 'PASS', report)
        found = [item for item in report['warnings'] if item.startswith('acceptance: hashes after migration not computed')]
        self.assertEqual(len(found), 1, report)
        self.assert_translated(found[0], DENIED_AT)

    def test_unreadable_sprite_writes_nothing(self):
        directory = self.prepare()
        self.library_sprite()
        before = (directory / 'index.html').read_bytes()
        real = prototype._read_asset

        def read(path):
            if Path(path).name == 'sprite.svg':
                raise denied(SECRET)
            return real(path)

        with mock.patch.object(prototype, '_read_asset', side_effect=read):
            with self.assertRaises(prototype.PrototypeError) as caught:
                self.run_migrate()
        self.assertTrue(str(caught.exception).startswith('sprite.svg: '), caught.exception)
        self.assertIn('(nothing was written)', str(caught.exception))
        self.assert_translated(str(caught.exception), DENIED_AT)
        self.assertEqual((directory / 'index.html').read_bytes(), before)


class IterateCommand(Assertions, PrototypeFixture):
    def test_git_that_cannot_run_before_an_iteration(self):
        self.init()
        self.set_prototype({'commit_before_iteration': True})
        root, manifest = common.read_project(str(self.root))
        with mock.patch.object(prototype.subprocess, 'run', side_effect=denied(SECRET)):
            report = prototype.iterate_prototype(root, manifest, 'demo')
        self.assertEqual(report['status'], 'BLOCKED', report)
        self.assertIn('git rev-parse: ', report['reason'])
        self.assert_translated(report['reason'], DENIED_AT)


class AcceptCommand(Assertions, chat_tests.ChatProject):
    def accept(self, **kwargs):
        root, manifest = common.read_project(str(self.root))
        return prototype.accept_prototype(root, manifest, **kwargs)

    def offered_line(self):
        report = self.accept(slug='alpha', offer=True)
        self.assertEqual(report['status'], 'PASS', report)
        return report['line']

    def assert_blocked(self, report, code, expected=DENIED_AT):
        self.assertEqual((report['status'], report.get('error')), ('BLOCKED', code), report)
        self.assert_translated(report['reason'], expected)

    def assert_nothing_accepted(self):
        self.assertEqual(self.accepts(), [])

    def test_offer_file_that_cannot_be_written(self):
        with mock.patch.object(prototype, 'atomic_write', side_effect=denied(SECRET)):
            report = self.accept(slug='alpha', offer=True)
        self.assert_blocked(report, 'write_failed')
        self.assertIn('cannot be written', report['reason'])
        self.assertFalse(self.offer_path().exists())

    def test_offer_ignore_entry_that_cannot_be_added_is_a_warning(self):
        with mock.patch.object(prototype, '_ensure_chat_offers_ignored', side_effect=denied(SECRET)):
            report = self.accept(slug='alpha', offer=True)
        self.assertEqual(report['status'], 'PASS', report)
        (warning,) = [item for item in report['warnings'] if item.startswith('.gitignore: could not add')]
        self.assert_translated(warning, DENIED_AT)

    def test_chat_users_file_that_cannot_be_read(self):
        line = self.offered_line()
        with mock.patch.object(ps.UsersFile, 'load', side_effect=denied(SECRET)):
            report = self.accept(chat=line)
        self.assert_blocked(report, 'users_unreadable')
        self.assert_nothing_accepted()

    def test_chat_offer_that_cannot_be_examined(self):
        line = self.offered_line()
        real = os.lstat

        def lstat(path, *args, **kwargs):
            if str(path).endswith(os.path.join('chat-offers', 'alpha.json')):
                raise denied(SECRET)
            return real(path, *args, **kwargs)

        with mock.patch.object(os, 'lstat', side_effect=lstat):
            report = self.accept(chat=line)
        self.assert_blocked(report, 'chat_offer_missing')
        self.assert_nothing_accepted()

    def test_chat_offer_that_cannot_be_removed(self):
        line = self.offered_line()
        real = os.unlink

        def unlink(path, *args, **kwargs):
            if str(path).endswith(os.path.join('chat-offers', 'alpha.json')):
                raise denied(SECRET)
            return real(path, *args, **kwargs)

        with mock.patch.object(os, 'unlink', side_effect=unlink):
            report = self.accept(chat=line)
        self.assert_blocked(report, 'write_failed')
        self.assertIn('cannot be removed', report['reason'])
        self.assert_nothing_accepted()
        self.assertTrue(self.offer_path().exists())

    def test_chat_prototype_state_that_cannot_be_read(self):
        line = self.offered_line()
        with mock.patch.object(ps.CommentsStore, 'state', side_effect=denied(SECRET)):
            report = self.accept(chat=line)
        self.assert_blocked(report, 'write_failed')
        self.assertIn('the prototype alpha cannot be read', report['reason'])
        self.assert_nothing_accepted()

    def test_chat_transaction_that_fails(self):
        line = self.offered_line()
        with mock.patch.object(ps.CommentsStore, 'transaction', side_effect=denied(SECRET)):
            report = self.accept(chat=line)
        self.assert_blocked(report, 'write_failed')
        self.assert_nothing_accepted()

    def test_terminal_transaction_that_fails(self):
        with mock.patch.object(prototype, '_stdin_is_tty', return_value=True), \
                mock.patch.object(prototype.getpass, 'getpass', return_value=chat_tests.SECRET_PW), \
                mock.patch.object(ps.CommentsStore, 'transaction', side_effect=denied(SECRET)):
            report = self.accept(slug='alpha', all_screens=True, by=chat_tests.ACCEPTOR)
        self.assert_blocked(report, 'write_failed')
        self.assert_nothing_accepted()


class QuestionAndMergeCommands(Assertions, PrototypeFixture):
    def test_question_add_with_ignore_lines_that_cannot_be_written(self):
        self.init()
        with mock.patch.object(prototype, '_ensure_root_lines', side_effect=denied(SECRET)):
            code, report = command_line('question', 'add', self.root, '--slug', 'demo', '--text', 'Czy numer jest nowy?',
                                        '--assume', 'tak', '--origin', 'docs/req.md:Q1', '--json')
        self.assertEqual((code, report['status']), (0, 'PASS'), report)
        (warning,) = [item for item in report['warnings'] if 'the ignore/attributes lines were not' in item]
        self.assert_translated(warning, DENIED_AT)
        self.assertTrue((self.protos / 'demo' / 'questions.json').is_file(), 'control: the question was written')

    def test_merge_commands(self):
        for argv, name in ((('merge-comments', '--driver', 'o', 'a', 'b'), 'merge_comments_driver'),
                           (('question', 'merge', '--driver', 'o', 'a', 'b'), 'merge_questions_driver')):
            with self.subTest(command=argv[0]), mock.patch.object(prototype, name, side_effect=denied(SECRET)) as merge:
                code, report = command_line(*argv)
                merge.assert_called_once_with('o', 'a', 'b')
                self.assertEqual((code, report['status']), (2, 'BLOCKED'), report)
                self.assert_translated(report['reason'], DENIED_AT)


# ── K12: busy port, bad host and refused `listen()` in a subprocess ──────────

SITECUSTOMIZE = '''import errno
import os
import socket

_bind, _listen, _getaddrinfo = socket.socket.bind, socket.socket.listen, socket.getaddrinfo


def bind(self, address):
    try:
        return _bind(self, address)
    except socket.gaierror as error:
        raise socket.gaierror(error.errno, 'Nazwa lub us\\u0142uga nieznana') from None
    except OSError as error:
        raise OSError(error.errno, 'Adres jest ju\\u017c u\\u017cywany') from None


def listen(self, *args):
    if os.environ.get('SKILLSYNC_TEST_REFUSE_LISTEN'):
        raise OSError(errno.EADDRINUSE, 'Adres jest ju\\u017c u\\u017cywany')
    return _listen(self, *args)


def getaddrinfo(*args, **kwargs):
    try:
        return _getaddrinfo(*args, **kwargs)
    except socket.gaierror as error:
        raise socket.gaierror(error.errno, 'Nazwa lub us\\u0142uga nieznana') from None


socket.socket.bind, socket.socket.listen, socket.getaddrinfo = bind, listen, getaddrinfo
'''
BAD_HOST = 'no-such-host.invalid'


def pool():
    first, _, last = os.environ.get('SKILLSYNC_TEST_DASHBOARD_PORTS', '5180-5189').partition('-')
    return range(int(first), int(last or first) + 1)


def free_port(step=0):
    """A free port of the pool such that `port + step` (the origin of the prototypes) is free too."""
    for port in pool():
        if port + step not in pool():
            continue
        try:
            for number in (port, port + step):
                with socket.socket() as probe:
                    probe.bind(('127.0.0.1', number))
            return port
        except OSError:
            continue
    raise unittest.SkipTest('no free port in the pool')


class Subprocess(Assertions):
    def prepare_site(self):
        self.site = self.base / 'site'
        self.site.mkdir()
        (self.site / 'sitecustomize.py').write_text(SITECUSTOMIZE, encoding='utf-8')
        holder = socket.socket()
        holder.bind(('127.0.0.1', free_port()))   # `dashboard serve` refuses a port outside its range
        holder.listen(1)
        self.addCleanup(holder.close)
        self.busy = str(holder.getsockname()[1])

    def run_cli(self, *args, refuse_listen=False):
        env = dict(os.environ, PYTHONPATH=str(self.site))
        if refuse_listen:
            env['SKILLSYNC_TEST_REFUSE_LISTEN'] = '1'
        done = subprocess.run([sys.executable, str(CLI), *args, '--json'], capture_output=True, text=True, timeout=60, cwd=self.root,
                              env=env, stdin=subprocess.DEVNULL)
        self.assertNotIn('Traceback', done.stderr, done.stderr)
        report = json.loads(done.stdout)
        self.assertEqual((done.returncode, report['status']), (2, 'BLOCKED'), (report, done.stderr))
        return report['reason']


class DashboardServeInSubprocess(Subprocess, WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.manifest['skills'] = ['dashboard']
        self.save()
        page = self.library / 'skills' / 'dashboard' / 'assets'
        page.mkdir(parents=True)
        (page / 'index.html').write_text('<!doctype html><title>t</title>', encoding='utf-8')
        self.prepare_site()

    def test_busy_port(self):
        reason = self.run_cli('dashboard', 'serve', str(self.root), '--port', self.busy)
        self.assertIn('cannot listen', reason)
        self.assert_translated(reason, BUSY)

    def test_bad_host(self):
        reason = self.run_cli('dashboard', 'serve', str(self.root), '--port', str(free_port()), '--host', BAD_HOST)
        self.assertIn('cannot listen', reason)
        self.assert_translated(reason, 'name resolution failed (code ')

    def test_refused_listen_single_port(self):
        reason = self.run_cli('dashboard', 'serve', str(self.root), '--port', str(free_port()), refuse_listen=True)
        self.assertIn('cannot listen', reason)
        self.assert_translated(reason, BUSY)

    def test_refused_listen_page_port_mode(self):
        reason = self.run_cli('dashboard', 'serve', str(self.root), '--page-port', str(free_port(2)), refuse_listen=True)
        self.assertIn('cannot listen', reason)
        self.assert_translated(reason, BUSY)


class PrototypeServeInSubprocess(Subprocess, PrototypeFixture):
    def setUp(self):
        super().setUp()
        self.init()
        self.prepare_site()

    def serve(self, *args, **kwargs):
        return self.run_cli('prototype', 'serve', str(self.root), '--demo', *args, **kwargs)

    def test_busy_port(self):
        self.assert_translated(self.serve('--host', '127.0.0.1', '--port', self.busy), BUSY)

    def test_bad_host(self):
        self.assert_translated(self.serve('--host', BAD_HOST, '--port', '0'), 'name resolution failed (code ')

    def test_refused_listen(self):
        self.assert_translated(self.serve('--host', '127.0.0.1', '--port', '0', refuse_listen=True), BUSY)


if __name__ == '__main__':
    unittest.main()
