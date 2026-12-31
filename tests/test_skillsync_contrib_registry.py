"""CORE-2130 A2 (K4, D8): the registry of the providers of `doctor` and `readiness`, and the parity of both commands through the CLI.

`quality` asks the registry instead of importing `prototype` and `dashboard.identity`; `cli` registers the providers. A missing provider
never passes silently: where its condition holds, `readiness` is BLOCKED and `doctor` reports an error.

Run: `PYTHONPATH=tests python3 -m unittest test_skillsync_contrib_registry`.
"""
from __future__ import annotations

import ast
import importlib
import json
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
for _entry in (str(ROOT), str(ROOT / 'tests'), str(ROOT / 'scripts')):
    if _entry not in sys.path:
        sys.path.insert(0, _entry)

import import_graph  # noqa: E402
import test_skillsync_workflow as workflow_tests  # noqa: E402  (the module, not its classes: they are not collected twice)
from skillsync_workflow import i18n, quality  # noqa: E402
from skillsync_workflow.dashboard import identity  # noqa: E402

PROVIDERS = [('doctor', 'prototypes'), ('readiness', 'prototypes'), ('doctor', 'dashboard')]
MANIFEST = '.github/.skillsync.yaml'
MISSING_DOCTOR = 'gate_provider_missing: doctor provider of package {} is not registered'
MISSING_READINESS = 'readiness provider of package prototypes is not registered'
# A process where nothing registers a provider: `quality` is called as a library would call it.
UNREGISTERED = '''
import json, sys
sys.path.insert(0, sys.argv[1])
from skillsync_workflow import quality
from skillsync_workflow.project_context import load_layer_project
root, manifest, layerset = load_layer_project(sys.argv[2], [])
if sys.argv[3] == 'readiness':
    report = quality.readiness(root, manifest, layerset, ['helper.py'], plan='plan.md')
else:
    report = quality.doctor(root, manifest, layerset)
print('REPORT=' + json.dumps(report))
'''
ENTRY = '''
import json, sys
sys.path.insert(0, sys.argv[1])
import skillsync_workflow.contrib as contrib
seen = {'alone': contrib.registered()}
from skillsync_workflow import cli
seen['after the import of cli'] = contrib.registered()
sys.argv = ['skillsync', '--version']
try:
    cli.main()
except SystemExit:
    pass
seen['after main'] = contrib.registered()
seen['loaded'] = sorted(name for name in sys.modules if name in ('skillsync_workflow.prototype', 'skillsync_workflow.prototype_server',
                                                                'skillsync_workflow.dashboard.identity'))
cli.register_providers()
cli.register_providers()
seen['registered again'] = contrib.registered()
seen['callable'] = [callable(contrib.provider(kind, package)) for kind, package in seen['registered again']]
print('SEEN=' + json.dumps(seen))
'''


class Project(workflow_tests.WorkflowFixture):
    """The fixture of the workflow tests with the prototype and plan helpers of the gate tests."""
    FULL = workflow_tests.ReadinessPrototypeGate.FULL
    BYPASS = workflow_tests.ReadinessPrototypeGate.BYPASS
    UI_TABLE = workflow_tests.ReadinessPrototypeGate.UI_TABLE
    ARGS = workflow_tests.ReadinessPrototypeGate.ARGS
    prototype = workflow_tests.ReadinessPrototypeGate.prototype
    plan = workflow_tests.ReadinessPrototypeGate.plan

    def old_engine(self, slug='alpha'):
        """A prototype whose engine copy has no marker of the acceptance by a word in the chat."""
        directory = self.prototype(slug)
        (directory / 'prototype.js').write_text('// an old engine\n', encoding='utf-8')
        return directory

    def unregistered(self, command):
        done = subprocess.run([sys.executable, '-c', UNREGISTERED, str(ROOT), str(self.root), command], capture_output=True, text=True,
                              encoding='utf-8', timeout=60, cwd=str(self.root))
        lines = [line for line in done.stdout.splitlines() if line.startswith('REPORT=')]
        self.assertTrue(lines, done.stdout + done.stderr)
        return json.loads(lines[-1][len('REPORT='):])


class RegistryCase(unittest.TestCase):
    """An empty registry for one test; what was registered before comes back after it."""

    def setUp(self):
        super().setUp()
        self.contrib = importlib.import_module('skillsync_workflow.contrib')
        self.addCleanup(self.contrib.restore, self.contrib.snapshot())
        self.contrib.reset()


class RegistryApi(RegistryCase):
    def test_the_kinds_and_an_empty_registry(self):
        self.assertEqual(tuple(self.contrib.KINDS), ('doctor', 'readiness'))
        self.assertEqual(self.contrib.registered(), [])
        self.assertIsNone(self.contrib.provider('doctor', 'prototypes'))

    def test_an_unknown_kind_is_a_value_error_and_registers_nothing(self):
        with self.assertRaises(ValueError):
            self.contrib.register('review', 'prototypes', len)
        self.assertEqual(self.contrib.registered(), [])

    def test_the_order_is_the_first_registration_and_a_repeat_replaces_the_function(self):
        self.contrib.register('readiness', 'prototypes', len)
        self.contrib.register('doctor', 'prototypes', len)
        self.contrib.register('doctor', 'dashboard', len)
        self.contrib.register('readiness', 'prototypes', max)
        self.assertEqual(self.contrib.registered(), [('readiness', 'prototypes'), ('doctor', 'prototypes'), ('doctor', 'dashboard')])
        self.assertIs(self.contrib.provider('readiness', 'prototypes'), max)
        self.assertIs(self.contrib.provider('doctor', 'prototypes'), len)   # the same package, another kind

    def test_snapshot_and_restore_give_the_state_back(self):
        self.contrib.register('doctor', 'prototypes', len)
        state = self.contrib.snapshot()
        self.contrib.register('doctor', 'prototypes', max)
        self.contrib.register('doctor', 'dashboard', max)
        self.contrib.restore(state)
        self.assertEqual(self.contrib.registered(), [('doctor', 'prototypes')])
        self.assertIs(self.contrib.provider('doctor', 'prototypes'), len)
        self.contrib.reset()
        self.assertEqual(self.contrib.registered(), [])


class EntryThroughCli(unittest.TestCase):
    def test_main_registers_the_providers_in_order_and_loads_none_of_their_modules(self):
        done = subprocess.run([sys.executable, '-c', ENTRY, str(ROOT)], capture_output=True, text=True, encoding='utf-8', timeout=60)
        lines = [line for line in done.stdout.splitlines() if line.startswith('SEEN=')]
        self.assertTrue(lines, done.stdout + done.stderr)
        seen = json.loads(lines[-1][len('SEEN='):])
        expected = [list(item) for item in PROVIDERS]
        self.assertEqual((seen['alone'], seen['after the import of cli']), ([], []), 'a registration on import')
        self.assertEqual(seen['after main'], expected)
        self.assertEqual(seen['loaded'], [])
        self.assertEqual(seen['registered again'], expected)
        self.assertEqual(seen['callable'], [True, True, True])


class ReadinessWithoutProvider(Project):
    def assert_refused(self):
        report = self.unregistered('readiness')
        gate = report.get('prototypeGate') or {}
        self.assertEqual((gate.get('status'), gate.get('error'), gate.get('reason')),
                         ('BLOCKED', 'gate_provider_missing', MISSING_READINESS), report)
        self.assertEqual(report['status'], 'BLOCKED')
        self.assertIn(f'Prototype gate BLOCKED: {MISSING_READINESS}', report['issues'])
        return report

    def test_a_prototype_line_of_an_accepted_prototype_is_blocked(self):
        self.prototype('alpha', accepted=True)   # the real gate would PASS
        self.plan(header=['Prototyp: docs/prototypes/alpha'])
        self.assert_refused()

    def test_a_bypass_line_alone_is_blocked(self):
        self.plan(header=[self.BYPASS])
        self.assert_refused()

    def test_a_ui_phase_without_any_gate_line_is_blocked(self):
        self.plan(body=self.FULL + self.UI_TABLE)
        report = self.assert_refused()
        self.assertEqual((report['uiPhases'], report['nonUiPhases']), (['F1'], ['F2']))
        self.assertNotIn('uiPhasesWaiting', report)

    def test_without_a_gate_line_and_a_ui_phase_the_missing_provider_changes_nothing(self):
        self.prototype('alpha', accepted=False)
        self.plan()
        report = self.unregistered('readiness')
        self.assertEqual((report['status'], report['issues']), ('PASS', []), report)
        self.assertNotIn('prototypeGate', report)


class DoctorWithoutProvider(Project):
    def missing(self, report):
        return [(item['level'], item['path'], item['reason']) for item in report['findings'] if 'gate_provider_missing' in item['reason']]

    def assert_refused(self, *packages):
        report = self.unregistered('doctor')
        self.assertEqual(self.missing(report), [('error', MANIFEST, MISSING_DOCTOR.format(package)) for package in packages], report['findings'])
        self.assertEqual(report['status'], 'FAIL')

    def test_a_prototype_section_needs_the_provider(self):
        self.manifest['prototype'] = {'root': 'docs/prototypes'}
        self.save()
        self.assert_refused('prototypes')

    def test_the_directory_of_prototypes_alone_needs_the_provider(self):
        (self.root / 'docs' / 'prototypes').mkdir(parents=True)
        self.assert_refused('prototypes')

    def test_an_identity_store_needs_the_provider(self):
        identity.IdentityStore(self.base / 'identity').add_pairing()
        self.assert_refused('dashboard')

    def test_a_manifest_that_asks_for_the_team_needs_the_provider(self):
        self.manifest['dashboard'] = {'identity': {'team': True}}
        self.save()
        self.assert_refused('dashboard')

    def test_without_any_condition_the_missing_providers_change_nothing(self):
        report = self.unregistered('doctor')
        self.assertEqual(self.missing(report), [])
        self.assertEqual(report['status'], 'PASS', report['findings'])


class ProvidersInQuality(RegistryCase, Project):
    """The exceptions and the input of a provider (contract of A2.1): a fake one in an empty registry."""

    def gate_plan(self):
        self.plan(header=['Prototyp: docs/prototypes/alpha'])

    def readiness(self):
        return quality.readiness(str(self.root), self.manifest, self.layerset(), ['helper.py'], plan='plan.md')

    def test_a_readiness_provider_that_raises_value_or_os_error_gives_gate_failed(self):
        self.gate_plan()
        for error in (ValueError('bad value'), OSError('no disk')):
            with self.subTest(error=type(error).__name__):
                self.contrib.register('readiness', 'prototypes', mock.Mock(side_effect=error))
                report = self.readiness()
                self.assertEqual(report['prototypeGate'], {'status': 'BLOCKED', 'error': 'gate_failed', 'reason': str(error)})
                self.assertIn(f'Prototype gate BLOCKED: {error}', report['issues'])

    def test_an_exception_of_a_doctor_provider_is_not_swallowed(self):
        (self.root / 'docs' / 'prototypes').mkdir(parents=True)
        self.contrib.register('doctor', 'prototypes', mock.Mock(side_effect=RuntimeError('provider broke')))
        with self.assertRaisesRegex(RuntimeError, 'provider broke'):
            quality.doctor(str(self.root), self.manifest, self.layerset())

    def test_the_context_of_a_doctor_provider_and_the_place_of_its_findings(self):
        seen = {}

        def dashboard(ctx):
            seen.update(vars(ctx))
            return [('warning', 'dashboard-path', 'from the dashboard provider')]

        def prototypes(ctx):
            return [('warning', 'prototypes-path', 'from the prototypes provider')]

        self.write('docs/plans/2026-11-15-a.md', '# A\n\nStatus: draft\n')
        (self.root / 'docs' / 'prototypes').mkdir(parents=True)
        self.manifest['dashboard'] = {'identity': {'team': True}}
        self.contrib.register('doctor', 'dashboard', dashboard)   # registered first: the place in the report does not follow the registry
        self.contrib.register('doctor', 'prototypes', prototypes)
        findings = quality.doctor(str(self.root), self.manifest, self.layerset())['findings']
        paths = [item['path'] for item in findings]
        self.assertEqual(paths[-1], 'dashboard-path', paths)
        self.assertLess(paths.index('prototypes-path'), paths.index('docs/plans/2026-11-15-a.md'), paths)
        self.assertEqual(seen['root'], str(self.root), 'the root as doctor got it, not resolved again')
        self.assertEqual(seen['manifest'], self.manifest)
        self.assertEqual((seen['identity_store'], seen['team']), (False, True))
        self.assertEqual(Path(seen['machine_path']), self.machine_config)
        self.assertIn(seen['language'], ('pl', 'en'))
        self.assertTrue(hasattr(seen['layerset'], 'layers'))

    def test_a_provider_gets_the_root_exactly_as_doctor_got_it(self):
        # `doctor` passes its `root` on as it is (as before the registry: `validate_prototype(section, root)`); the CLI resolves the path
        # (`common._read_manifest`). A root whose text differs from its resolved form (here `sub/..`; on macOS /var -> /private/var, on
        # Windows a short 8.3 name) must reach the provider unchanged. Only literals join the temporary root (tmp-path guard).
        seen = {}

        def prototypes(ctx):
            seen['root'] = ctx.root
            return []

        (self.root / 'docs' / 'prototypes').mkdir(parents=True)
        self.contrib.register('doctor', 'prototypes', prototypes)
        (self.root / 'sub').mkdir()
        root = str(self.root / 'sub' / '..')
        self.assertNotEqual(Path(root), Path(root).resolve(), 'the probe needs a root that is not in its resolved form')
        quality.doctor(root, self.manifest, self.layerset())
        self.assertEqual(seen['root'], root)


class RegisteredReadinessProvider(RegistryCase, Project):
    def test_it_reads_the_gate_of_prototype_when_it_is_called(self):
        from skillsync_workflow import cli, prototype
        cli.register_providers()
        provider = self.contrib.provider('readiness', 'prototypes')
        with mock.patch.object(prototype, 'prototype_gate', return_value={'status': 'PASS', 'probe': True}) as gate:
            self.assertEqual(provider(str(self.root), self.manifest, 'plan.md'), {'status': 'PASS', 'probe': True})
        self.assertEqual(gate.call_count, 1)


class QualityImports(unittest.TestCase):
    def test_quality_imports_no_module_of_prototypes_or_dashboard(self):
        edges = import_graph.build_graph(ROOT)['edges']
        targets = sorted(import_graph.short(target) for source, target in edges if import_graph.short(source) == 'quality')
        self.assertIn('plan_phases', targets)   # control: the edges of `quality` are read
        self.assertEqual([name for name in targets if name.split('.')[0] in ('prototype', 'prototype_server', 'dashboard')], [])

    def test_prototype_takes_the_detection_of_gate_lines_from_the_workflow_module(self):
        from skillsync_workflow import prototype
        gate_lines = importlib.import_module('skillsync_workflow.gate_lines')
        for name in ('plan_has_gate_lines', '_plan_header', '_gate_line_kind', '_NEAR_PROTOTYPE', '_NEAR_BYPASS'):
            with self.subTest(name=name):
                self.assertIs(getattr(prototype, name), getattr(gate_lines, name))
        tree = ast.parse((ROOT / 'skillsync_workflow' / 'prototype.py').read_text(encoding='utf-8'))
        self.assertEqual([node.name for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == 'plan_has_gate_lines'], [])


# ── Parity through the CLI: green before and after the registry ──

class DoctorParity(Project):
    def doctor(self, code=0):
        return self.report('doctor', code=code)

    def lines(self, report):
        return [(item['level'], item['path'], item['reason']) for item in report['findings']]

    def block(self, report, *starts):
        """The findings of the reasons that begin with `starts`, which must stand next to each other in that order."""
        reasons = [item['reason'] for item in report['findings']]
        positions = []
        for start in starts:
            found = [index for index, reason in enumerate(reasons) if reason.startswith(start)]
            self.assertEqual(len(found), 1, (start, reasons))
            positions.append(found[0])
        self.assertEqual(positions, list(range(positions[0], positions[0] + len(starts))), reasons)
        return positions

    def test_prototypes_in_the_middle_then_identity_then_team_at_the_end(self):
        self.old_engine()
        self.manifest['prototype'] = {'chat_accept': False, 'zzz': 1}
        self.manifest['agents'] = ['Explore']
        self.manifest['dashboard'] = {'identity': {'team': True}}
        self.save()
        self.write('docs/plans/2026-11-15-a.md', '# A\n\nStatus: draft\n')
        identity.IdentityStore(self.base / 'identity').add_pairing()
        report = self.doctor()
        for item in report['findings']:
            self.assertEqual(sorted(item), ['level', 'path', 'reason'])
        block = self.block(report, 'prototype.zzz: unknown key', 'prototype.chat_accept: off', 'prototype alpha: the engine copy')
        found = self.lines(report)
        self.assertEqual([(found[index][0], found[index][1]) for index in block],
                         [('warning', MANIFEST), ('info', MANIFEST), ('warning', MANIFEST)])
        reasons = [item['reason'] for item in report['findings']]
        renamed = next(index for index, reason in enumerate(reasons) if reason.startswith('Renamed role `Explore`'))
        plan = next(index for index, item in enumerate(report['findings']) if item['path'] == 'docs/plans/2026-11-15-a.md')
        self.assertTrue(renamed < block[0] and block[-1] < plan, reasons)
        language = i18n.effective_language(self.manifest, config_path=self.machine_config)[0]
        store = (self.base / 'identity').as_posix()
        paired = [index for index, item in enumerate(found) if item[1] == store]
        self.assertEqual([found[index][::2] for index in paired], [('info', i18n.t(language, 'identity.mode.paired', n=1))])
        team_text = i18n.t(language, 'identity.doctor.manifestOnly')
        team = [index for index, reason in enumerate(reasons) if reason == team_text]
        self.assertEqual(len(team), 1, reasons)
        self.assertLess(plan, paired[0])
        self.assertLess(paired[0], team[0])
        self.assertEqual({item['level'] for item in report['findings'][team[0]:]}, {'warning'})
        self.assertEqual({reason for reason in reasons[paired[0] + 1:] if reason.startswith('prototype')}, set())

    def test_the_directory_alone_gives_the_chat_lines_without_a_section(self):
        self.old_engine()
        found = [(level, path, reason) for level, path, reason in self.lines(self.doctor()) if reason.startswith('prototype')]
        self.assertEqual([(level, path) for level, path, _reason in found], [('info', MANIFEST), ('warning', MANIFEST)], found)
        self.assertTrue(found[0][2].startswith('prototype.chat_accept: on, but'), found)
        self.assertTrue(found[1][2].startswith('prototype alpha: the engine copy'), found)

    def test_a_section_without_a_directory_gives_the_lines_of_the_section_only(self):
        self.manifest['prototype'] = {'zzz': 1}
        self.save()
        found = [(level, reason.split(':')[0]) for level, _path, reason in self.lines(self.doctor()) if reason.startswith('prototype')]
        self.assertEqual(found, [('warning', 'prototype.zzz')])

    def test_an_invalid_section_is_an_error_and_the_prototypes_are_not_read(self):
        self.old_engine()
        self.manifest['prototype'] = {'chat_accept': 'yes'}
        self.save()
        report = self.doctor(code=1)
        self.assertEqual(report['status'], 'FAIL')
        self.assertEqual([(level, reason) for level, _path, reason in self.lines(report) if reason.startswith('prototype')],
                         [('error', 'prototype.chat_accept: must be true or false (false = no acceptance by a word in the chat of the session)')])

    def test_a_project_without_prototypes_identity_and_team_has_none_of_those_lines(self):
        report = self.doctor()
        self.assertEqual([item for item in report['findings'] if item['reason'].startswith('prototype')
                          or item['path'] == (self.base / 'identity').as_posix()], [])


class ReadinessParity(Project):
    """What `ReadinessPrototypeGate` of `test_skillsync_workflow` does not pin: the whole field set and the order of the issues."""
    REPORT = ['areas', 'files', 'issues', 'note', 'risk', 'risks', 'sections', 'spec', 'status']

    GATE = ['acceptances', 'missing', 'phases', 'plan', 'prototypes', 'status', 'uiPhases']

    def test_the_gate_issues_follow_the_issues_of_the_sections(self):
        self.prototype('alpha', accepted=False)
        self.plan(header=['Prototyp: docs/prototypes/alpha'], body='# Contracts\ncontract text\n')
        report = self.report(*self.ARGS, code=2)
        self.assertEqual(report['issues'], ['Missing plan section: risks', 'Missing plan section: evidence',
                                            'Prototype gate FAIL: alpha s2 (brak)', 'Prototype gate FAIL: alpha s3 (brak)'])

    def test_the_fields_of_a_bypassed_gate_with_a_ui_phase(self):
        self.prototype('alpha', accepted=False)
        self.plan(header=['Prototyp: docs/prototypes/alpha', self.BYPASS], body=self.FULL + self.UI_TABLE)
        report = self.report(*self.ARGS)
        self.assertEqual(sorted(report), sorted(self.REPORT + ['prototypeGate', 'uiPhases', 'nonUiPhases', 'warnings']))
        self.assertEqual(sorted(report['prototypeGate']), sorted(self.GATE + ['bypassed']))
        self.assertEqual(report['warnings'], ['gate skipped by the owner'])

    def test_the_fields_of_a_waiting_ui_phase(self):
        self.prototype('alpha', accepted=False)
        self.plan(header=['Prototyp: docs/prototypes/alpha'], body=self.FULL + self.UI_TABLE)
        report = self.report(*self.ARGS)
        self.assertEqual(sorted(report), sorted(self.REPORT + ['prototypeGate', 'uiPhases', 'nonUiPhases', 'uiPhasesWaiting']))
        self.assertEqual(sorted(report['prototypeGate']), self.GATE)
        self.assertEqual([sorted(item) for item in report['prototypeGate']['missing']], [['path', 'reason', 'screen', 'slug']] * 2)

    def test_review_does_not_call_the_gate(self):
        self.prototype('alpha', accepted=False)
        self.plan(header=['Prototyp: docs/prototypes/alpha'])
        report = self.report('review', '--files', 'helper.py')
        self.assertEqual(report['status'], 'NOT_RUN')
        self.assertNotIn('prototypeGate', report)


if __name__ == '__main__':
    unittest.main()
