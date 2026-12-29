"""CORE-2120-SPEC-APPROVE-MANIFEST: `spec approve` and `plan approve|archive|unarchive|abandon` take `--manifest FILE`.

A plans repository without `.github/.skillsync.yaml` (the plans and specs of a public core kept apart from it) changes the Status line
with the command instead of by hand: the manifest comes from the file, the document and the lock stay under `<path>` (K1, K4). Without the
flag nothing changes (K2); a bad manifest file is BLOCKED, exit 2, with the flag in the reason and the document untouched (K3).
"""
import json
import os
import subprocess
import sys
import time
import unittest

from tests.test_skillsync_workflow import CLI, WorkflowFixture
import sys as _sys_tmp_paths  # noqa: E402
from pathlib import Path as _Path_tmp_paths  # noqa: E402
_sys_tmp_paths.path.insert(0, str(_Path_tmp_paths(__file__).resolve().parent))  # noqa: E402
from plan_gate_fixture import fit  # noqa: E402
from tmp_paths import descend  # noqa: E402

SPEC = 'docs/specs/2026-12-28-x.md'
PLAN = 'docs/plans/2026-12-28-x.md'
DAY = 24 * 3600


class DocManifest(WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.ops = self.base / 'ops'   # a plans repository without .github/.skillsync.yaml
        (self.ops / 'docs/specs').mkdir(parents=True)
        (self.ops / 'docs/plans').mkdir(parents=True)
        self.outside = self.base / 'core'
        self.outside.mkdir()
        self.manifest_file = self.outside / 'manifest.yaml'
        self.manifest_file.write_text('workflow: {}\n', encoding='utf-8')

    def put(self, name, data):
        path = descend(self.ops, name)
        path.write_bytes(data)
        return path

    def run_cli(self, *args):
        return subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True, timeout=30, cwd=self.base,
                              env={**os.environ, 'SKILLSYNC_CONFIG': str(self.base / 'none.yaml')})

    def doc(self, kind, action, name, *extra, code=0):
        result = self.run_cli(kind, action, self.ops, name, *extra)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def outside_listing(self):
        return sorted(path.relative_to(self.outside).as_posix() for path in self.outside.rglob('*'))

    def test_spec_approve_with_the_manifest_in_a_repository_without_one(self):
        path = self.put(SPEC, b'# Spec\n\nStatus: draft\n\nrest\n')
        report = self.doc('spec', 'approve', SPEC, '--manifest', self.manifest_file)
        self.assertEqual((report['status'], report['from'], report['to'], report['spec']), ('PASS', 'draft', 'approved', SPEC))
        self.assertEqual(path.read_bytes(), b'# Spec\n\nStatus: approved\n\nrest\n')
        self.assertEqual(self.outside_listing(), ['manifest.yaml'], 'K4: nothing is written next to the manifest file')
        self.assertFalse((self.ops / '.github').exists(), 'K4: no manifest appears in the plans repository')

    def test_plan_status_changes_with_the_manifest(self):
        path = self.put(PLAN, fit(b'# Plan\n\nStatus: draft\n\nrest\n'))
        report = self.doc('plan', 'approve', PLAN, '--manifest', self.manifest_file)
        self.assertEqual((report['status'], report['from'], report['to']), ('PASS', 'draft', 'approved'))
        path.write_bytes(path.read_bytes().replace(b'Status: approved', b'Status: done'))
        for action, source, target in (('archive', 'done', 'archived'), ('unarchive', 'archived', 'done')):
            with self.subTest(action):
                report = self.doc('plan', action, PLAN, '--manifest', self.manifest_file)
                self.assertEqual((report['status'], report['from'], report['to']), ('PASS', source, target))
        self.assertIn(b'Status: done', path.read_bytes())
        self.assertEqual(self.outside_listing(), ['manifest.yaml'])

    def test_plan_abandon_with_the_manifest(self):
        path = self.put(PLAN, b'# Plan\n\nStatus: approved\nPrzebieg: 2026-12-28-x\n\n## Progress\n\n- [ ] A1 krok\n')
        old = time.time() - 40 * DAY
        os.utime(path, (old, old))
        report = self.doc('plan', 'abandon', PLAN, '--manifest', self.manifest_file)
        self.assertEqual((report['status'], report['from'], report['to']), ('PASS', 'approved', 'archived'))
        self.assertIn(b'Status: archived', path.read_bytes())
        self.assertEqual(self.outside_listing(), ['manifest.yaml'])
        self.assertTrue((self.ops / '.skillsync/audit/plan-status.jsonl').is_file(), 'K4: the audit stays under <path>')

    def test_without_the_flag_a_repository_without_a_manifest_is_refused_as_before(self):
        path = self.put(SPEC, b'Status: draft\n')
        report = self.doc('spec', 'approve', SPEC, code=2)
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertIn('Missing manifest', report['reason'])
        self.assertEqual(path.read_bytes(), b'Status: draft\n')

    def test_a_bad_manifest_file_is_blocked_and_nothing_is_written(self):
        (self.outside / 'bad.yaml').write_text('workflow: [\n', encoding='utf-8')
        (self.outside / 'list.yaml').write_text('- a\n', encoding='utf-8')
        cases = {'missing': self.outside / 'absent.yaml', 'directory': self.outside, 'yaml': self.outside / 'bad.yaml',
                 'not a mapping': self.outside / 'list.yaml'}
        path = self.put(SPEC, b'Status: draft\n')
        plan = self.put(PLAN, fit(b'# Plan\n\nStatus: draft\n'))
        for label, manifest in cases.items():
            for kind, name, before in (('spec', SPEC, b'Status: draft\n'), ('plan', PLAN, fit(b'# Plan\n\nStatus: draft\n'))):
                with self.subTest(label, kind=kind):
                    report = self.doc(kind, 'approve', name, '--manifest', manifest, code=2)
                    self.assertEqual(report['status'], 'BLOCKED')
                    self.assertIn('--manifest', report['reason'])
                    self.assertEqual(descend(self.ops, name).read_bytes(), before)
        self.assertEqual(path.read_bytes(), b'Status: draft\n')
        self.assertEqual(plan.read_bytes(), fit(b'# Plan\n\nStatus: draft\n'))

    def test_every_status_subcommand_offers_the_flag(self):
        for kind, action in (('spec', 'approve'), ('plan', 'approve'), ('plan', 'archive'), ('plan', 'unarchive'), ('plan', 'abandon')):
            with self.subTest(f'{kind} {action}'):
                result = self.run_cli(kind, action, '--help')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('--manifest', result.stdout)


if __name__ == '__main__':
    unittest.main()
