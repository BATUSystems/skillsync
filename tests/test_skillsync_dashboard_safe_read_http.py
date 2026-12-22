"""CORE-2800-PLAN-READ, F3: K5, K6 and K8 on a real server. A plan, a document or a finished plan that is deleted or swapped for a link after the check
gives 200 (status, history) or 404 (`/api/doc`), never a 500 and never a word of what lies outside the project, to the reader without a login and
to the signed-in approver alike."""
import contextlib
import json
import shutil
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import doc_open, plan_docs  # noqa: E402
from skillsync_workflow.dashboard import core as engine, http as srv
import test_skillsync_dashboard_server as kit  # noqa: E402
from test_skillsync_dashboard_safe_read import CANARY, LINKS, Case as Base  # noqa: E402


class Served(Base):
    def setUp(self):
        super().setUp()
        self.tmp_case = self   # `SessionKit` keeps its files under `case.tmp`
        self.kit = kit.SessionKit(self)
        self.board = srv.Board(self.root, prototype_port=1)
        self.board.prototype_acceptance = lambda slug: None
        server, self.port = kit.bind_free(lambda port: srv.make_server(self.board, '127.0.0.1', port, proto_app=self.kit.app), kit.free_port)
        self.kit.attach(server)
        threading.Thread(target=server.serve_forever, kwargs={'poll_interval': 0.1}, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.cookie = self.kit.login(self.port).pair

    def get(self, path, signed):
        headers = {'Cookie': self.cookie} if signed else None
        code, data, _ = kit.session_request(self.port, 'GET', path, headers=headers)
        return code, data

    def readers(self):
        return (('anonymous', False), ('approver', True))


class StatusOverHttp(Served):
    def after_the_list(self, change):
        real = engine.list_plans

        def listing(root, resolve=None):
            rows = real(root, resolve)
            change()
            return rows
        @contextlib.contextmanager
        def patched():   # M3: `plan_docs` reads its own name
            with mock.patch.object(engine, 'list_plans', listing), mock.patch.object(plan_docs, 'list_plans', listing):
                yield
        return patched()

    def test_a_plan_removed_after_the_list_is_a_200_without_it(self):
        for who, signed in self.readers():
            self.restore(self.plan, self.plan_body)
            with self.after_the_list(lambda: self.delete(self.plan)):
                code, data = self.get('/api/status', signed)
            self.assertEqual(code, 200, who)
            self.assertNotEqual((data.get('plan') or {}).get('path'), kit.PLAN, who)

    @LINKS
    def test_a_plan_swapped_for_a_link_after_the_list_shows_nothing_of_the_outside(self):
        for who, signed in self.readers():
            self.restore(self.plan, self.plan_body)
            with self.after_the_list(lambda: self.link(self.plan)):
                code, data = self.get('/api/status', signed)
            self.assertTrue(self.plan.is_symlink(), 'control: the change ran')
            self.assertEqual(code, 200, who)
            self.assertNotIn(CANARY, json.dumps(data), who)

    @LINKS
    def test_a_document_of_the_browser_swapped_for_a_link_shows_nothing_of_the_outside(self):
        notes = self.root / kit.RUN / 'S1-implementer.md'
        for who, signed in self.readers():
            self.restore(notes, b'# Raport S1\n\nStatus: PASS\n')
            with self.before_open(notes, lambda: self.link(notes)):
                code, data = self.get('/api/status', signed)
            self.assertTrue(self.fired, 'control: the change ran')
            self.assertEqual(code, 200, who)
            self.assertNotIn(CANARY, json.dumps(data), who)


class DocumentOverHttp(Served):
    def test_a_document_removed_between_the_check_and_the_open_is_a_404(self):
        for who, signed in self.readers():
            self.restore(self.spec, self.spec_body)
            with self.before_open(self.spec, lambda: self.delete(self.spec)):
                code, data = self.get(f'/api/doc?path={kit.SPEC}', signed)
            self.assertEqual(code, 404, who)

    @LINKS
    def test_a_document_swapped_for_a_link_is_a_404_without_the_outside(self):
        for who, signed in self.readers():
            self.restore(self.spec, self.spec_body)
            with self.before_open(self.spec, lambda: self.link(self.spec)):
                code, data = self.get(f'/api/doc?path={kit.SPEC}', signed)
            self.assertTrue(self.fired, 'control: the change ran')
            self.assertEqual(code, 404, who)
            self.assertNotIn(CANARY, json.dumps(data), who)

    def test_an_ordinary_document_is_a_200(self):
        for who, signed in self.readers():
            code, data = self.get(f'/api/doc?path={kit.SPEC}', signed)
            self.assertEqual((code, data['path']), (200, kit.SPEC), who)


class HistoryOverHttp(Served):
    DONE = 'docs/plans/2025-12-01-starszy.md'

    def test_a_finished_plan_removed_between_the_check_and_the_open_is_no_row(self):
        done = self.root / self.DONE
        for who, signed in self.readers():
            with self.before_open(done, lambda: self.delete(done)):
                code, data = self.get('/api/history', signed)
            self.assertEqual(code, 200, who)
            self.assertNotIn(self.DONE, [row['path'] for row in data['items']], who)
            self.restore(done, done.read_bytes() if done.exists() else b'# Plan: Starszy plan\n\nStatus: done\n')

    @LINKS
    def test_a_finished_plan_swapped_for_a_link_is_no_row_and_shows_nothing_of_the_outside(self):
        done = self.root / self.DONE
        self.outside.write_text(f'# {CANARY}\n\nStatus: done\n', encoding='utf-8')
        for index, (who, signed) in enumerate(self.readers()):
            with self.before_open(done, lambda: self.link(done)):
                code, data = self.get('/api/history', signed)
            if index == 0:   # the history of the tab is kept for a while: the second reader may be served the answer of the first
                self.assertTrue(self.fired, 'control: the change ran')
            self.assertEqual(code, 200, who)
            self.assertNotIn(CANARY, json.dumps(data), who)
            self.restore(done, b'# Plan: Starszy plan\n\nStatus: done\n')


if __name__ == '__main__':
    unittest.main()
