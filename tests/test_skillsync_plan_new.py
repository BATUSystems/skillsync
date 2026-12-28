"""CORE-2400-PLANNEW P2: `skillsync plan new` (szkielet planu z `data/plan-template.{pl,en}.md`) i `skillsync plan check` (reguły F1–F6).

K1: nowy plan w języku projektu. K2: nic nie jest nadpisywane i nic nie wychodzi poza projekt; `--spec` dodaje linię `Spec:` i nagłówki planu
przy specu. K3: świeży szkielet nie przechodzi kontroli, wypełniony przechodzi ją i `readiness`. K4: `check` zgłasza wszystkie naruszenia,
kody 0 albo 2, nic nie zapisuje.
"""
import datetime
import json
import os
import re
import subprocess
import sys
import unittest
import zipfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from layers_helpers import needs_mode_enforcement, needs_os_symlinks, needs_posix  # noqa: E402
from test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from skillsync_workflow import plan_format, status as status_core  # noqa: E402
from skillsync_workflow.dashboard import core as dashboard

TEMPLATES = ROOT / 'skillsync_workflow' / 'data'
LIBRARY = ROOT / 'library'
PLACEHOLDER = re.compile(r'<(?!!--|https?:)[^<>\n]*>')
HEADINGS = {
    'pl': ['## Streszczenie dla człowieka', '## Cel', '## Kryteria akceptacji', '## Zakres kroków', '## Kontrakty', '## Migracja', '## TESTY',
           '## Zasoby', '## Ryzyka', '## Dokumentacja i wiedza', '## Terminologia domenowa', '## Wersja i changelog', '## Pytania otwarte',
           '## Progress'],
    'en': ['## Summary for humans', '## Goal', '## Acceptance criteria', '## Steps of work', '## Contracts', '## Migration', '## TESTS',
           '## Resources', '## Risks', '## Documentation and knowledge', '## Domain terminology', '## Version and changelog', '## Open questions',
           '## Progress'],
}
STEP_HEADER = {'pl': '| Id | Krok | Rola | Exec | Ryzyko kroku | Pliki |', 'en': '| Id | Step | Role | Exec | Step risk | Files |'}
DATE_SLOT = {'pl': '<RRRR-MM-DD>', 'en': '<YYYY-MM-DD>'}
RUN_SLOT = {'pl': '<RRRR-MM-DD-slug>', 'en': '<YYYY-MM-DD-slug>'}
RUN_TOKEN = {'pl': 'Przebieg:', 'en': 'Run:'}
CRITERIA_WITH_SPEC = {'pl': '## Kryteria akceptacji (mapowanie)', 'en': '## Acceptance criteria (mapping)'}
SPEC = 'docs/specs/2026-01-10-widget.md'
SPEC_TEXT = '# Spec\n\nStatus: approved\n\n## Kontrakty\n\nNowa komenda.\n\n## Migracja\n\nBrak.\n\n## Ryzyka\n\nBrak.\n'


def template(lang):
    return (TEMPLATES / f'plan-template.{lang}.md').read_text(encoding='utf-8')


def level_two(text):
    return [line for line in text.splitlines() if line.startswith('## ')]


def filled(text):
    return PLACEHOLDER.sub('Treść 1', text)


def rules(violations):
    return sorted({item['rule'] for item in violations})


class Templates(unittest.TestCase):
    maxDiff = None

    def test_headings_in_order_and_progress_last(self):
        for lang, expected in HEADINGS.items():
            with self.subTest(lang):
                self.assertEqual(level_two(template(lang)), expected)

    def test_header_has_the_status_the_date_and_the_run_slots(self):
        for lang in HEADINGS:
            with self.subTest(lang):
                header = template(lang).split('\n## ', 1)[0].splitlines()
                self.assertIn('Status: draft', header)
                self.assertIn(f'Data: {DATE_SLOT[lang]}' if lang == 'pl' else f'Date: {DATE_SLOT[lang]}', header)
                self.assertIn(f'{RUN_TOKEN[lang]} {RUN_SLOT[lang]}', header)
                self.assertEqual([line for line in header if line.startswith('Spec:')], [])

    def test_step_table_and_nothing_that_counts_as_unfinished_or_hidden_content(self):
        for lang in HEADINGS:
            with self.subTest(lang):
                text = template(lang)
                self.assertIn(STEP_HEADER[lang], text.splitlines())
                for forbidden in ('<!--', '```', '~~~', '[UI]'):
                    self.assertNotIn(forbidden, text)
                self.assertNotRegex(text, r'(?i)\b(?:TODO|TBD)\b')
                self.assertTrue(text.endswith('\n'))

    def test_the_raw_template_with_a_run_fails_only_on_the_content_rules(self):
        for lang in HEADINGS:
            with self.subTest(lang):
                text = template(lang).replace(RUN_SLOT[lang], '2026-01-10-widget')
                self.assertEqual(rules(plan_format.plan_violations(text, lang)), ['F3', 'F4', 'F5', 'F6'])

    def test_filled_template_passes_and_the_status_page_sees_the_step(self):
        for lang in HEADINGS:
            with self.subTest(lang):
                text = filled(template(lang).replace(RUN_SLOT[lang], '2026-01-10-widget'))
                self.assertEqual(plan_format.plan_violations(text, lang), [])
                self.assertEqual([step['id'] for phase in dashboard.parse_progress(text) for step in phase['steps']], ['P1'])
                self.assertIsNotNone(status_core.plan_summary(text))

    def test_the_tests_and_version_sections_each_need_their_own_filling(self):
        for lang in HEADINGS:
            for rule, heading in (('F5', HEADINGS[lang][6]), ('F6', HEADINGS[lang][11])):
                with self.subTest(lang=lang, rule=rule):
                    raw = template(lang).replace(RUN_SLOT[lang], '2026-01-10-widget')
                    sections = re.split(r'(?m)^(?=## )', raw)
                    text = ''.join(part if part.startswith(heading + '\n') else filled(part) for part in sections)
                    self.assertEqual([item['rule'] for item in plan_format.plan_violations(text, lang)], [rule])


class PlanCase(WorkflowFixture):
    def run_cli(self, *args, code=0):
        done = subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True, encoding='utf-8', timeout=60,
                              cwd=self.root, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        self.assertNotIn('Traceback', done.stderr, done.stderr)
        self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done

    def report(self, *args, code=0):
        return json.loads(self.run_cli(*args, '--json', code=code).stdout)

    def language(self, lang):
        self.manifest['language'] = lang
        self.save()

    def plans(self):
        directory = self.root / 'docs' / 'plans'
        return sorted(path.name for path in directory.iterdir()) if directory.is_dir() else []

    def new(self, slug='widget', *args):
        before = datetime.date.today()
        report = self.report('plan', 'new', self.root, slug, *args)
        days = {before.isoformat(), datetime.date.today().isoformat()}
        self.assertIn(report['run'][:10], days)
        return report

    def snapshot(self):
        found = {}
        for path in sorted(self.base.rglob('*')):
            if path.is_file() and not path.is_symlink():
                found[path.relative_to(self.base).as_posix()] = (path.read_bytes(), path.stat().st_mtime_ns)
            else:
                found[path.relative_to(self.base).as_posix()] = None
        return found


class New(PlanCase):
    def test_creates_a_draft_plan_in_the_default_language(self):
        report = self.new()
        run = report['run']
        self.assertEqual(run[10:], '-widget')
        self.assertEqual(report, {'schema': 1, 'status': 'PASS', 'reason': report['reason'], 'plan': f'docs/plans/{run}.md', 'run': run,
                                  'language': 'pl', 'spec': None, 'warnings': []})
        raw = descend(self.root, report['plan']).read_bytes()
        self.assertNotIn(b'\r', raw)
        expected = template('pl').replace(RUN_SLOT['pl'], run).replace(DATE_SLOT['pl'], run[:10])
        self.assertEqual(raw.decode('utf-8'), expected)
        lines = expected.splitlines()
        self.assertIn('Status: draft', lines)
        self.assertIn(f'Przebieg: {run}', lines)
        self.assertIn(f'Data: {run[:10]}', lines)

    def test_english_project_gets_the_english_skeleton(self):
        self.language('en')
        report = self.new()
        self.assertEqual(report['language'], 'en')
        text = descend(self.root, report['plan']).read_text(encoding='utf-8')
        self.assertEqual(level_two(text), HEADINGS['en'])
        self.assertIn(f'Run: {report["run"]}', text.splitlines())

    def test_an_unsupported_language_gives_polish_and_a_warning(self):
        self.language('de')
        report = self.new()
        self.assertEqual(report['language'], 'pl')
        self.assertEqual(len(report['warnings']), 1)
        done = self.run_cli('plan', 'new', self.root, 'other')
        self.assertIn('language', done.stderr)
        self.assertEqual(len(done.stdout.splitlines()), 1)

    def test_text_output_is_the_path(self):
        done = self.run_cli('plan', 'new', self.root, 'widget')
        self.assertEqual(done.stdout.splitlines(), [f'docs/plans/{self.plans()[0]}'])

    def test_a_fresh_skeleton_fails_check_and_a_filled_one_passes_check_and_readiness(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                name = self.new(f'widget-{lang}')['plan']
                fresh = self.report('plan', 'check', self.root, name, code=2)
                self.assertEqual(rules(fresh['violations']), ['F3', 'F4', 'F5', 'F6'])
                path = descend(self.root, name)
                path.write_text(filled(path.read_text(encoding='utf-8')), encoding='utf-8')
                self.assertEqual(self.report('plan', 'check', self.root, name)['violations'], [])
                ready = self.report('readiness', self.root, '--layer', f'core={LIBRARY}', '--plan', name, '--risk', 'high', '--files', 'a.py')
                self.assertEqual((ready['status'], ready['issues'], ready.get('warnings')), ('PASS', [], None))
                self.assertEqual(len(ready['sections']), 7)

    def test_slug_bounds(self):
        for slug in ('a', '7', 'a-1-b', 'x' * 60):
            with self.subTest(slug):
                self.new(slug)
        bad = ('', 'A', 'aB', 'a_b', 'a-', 'a--b', 'a.b', 'a b', '../a', 'a/b', 'a\\b', 'zażółć', 'a\n', 'x' * 61, '١')
        before = self.plans()
        for slug in bad:
            with self.subTest(slug=slug):
                report = self.report('plan', 'new', self.root, slug, code=2)
                self.assertEqual((report['status'], report['plan']), ('BLOCKED', None))
                self.assertIn('slug', report['reason'])
        self.assertEqual(self.plans(), before)

    def test_a_bad_slug_creates_no_directory(self):
        self.report('plan', 'new', self.root, 'A', code=2)
        self.assertFalse((self.root / 'docs').exists())

    def test_text_output_of_a_refusal(self):
        done = self.run_cli('plan', 'new', self.root, 'A', code=2)
        self.assertEqual(done.stdout.splitlines()[0], 'plan new: BLOCKED')
        self.assertIn('slug', done.stdout)

    def test_an_existing_plan_is_not_overwritten(self):
        name = self.new()['plan']
        path = descend(self.root, name)
        path.write_bytes(b'mine\n')
        report = self.report('plan', 'new', self.root, 'widget', code=2)
        if report.get('run') in (None, path.stem):   # the same day
            self.assertIn('already exists', report['reason'])
        self.assertEqual(path.read_bytes(), b'mine\n')

    def test_a_directory_in_place_of_the_file_is_refused(self):
        name = f'docs/plans/{datetime.date.today().isoformat()}-widget.md'
        descend(self.root, name).mkdir(parents=True)
        self.report('plan', 'new', self.root, 'widget', code=2)

    def test_docs_that_is_a_file_is_refused(self):
        self.write('docs', 'x\n')
        self.report('plan', 'new', self.root, 'widget', code=2)
        self.assertEqual((self.root / 'docs').read_bytes(), b'x\n')

    def test_a_missing_manifest_is_refused(self):
        (self.root / '.github' / '.skillsync.yaml').unlink()
        report = self.report('plan', 'new', self.root, 'widget', code=2)
        self.assertIn('manifest', report['reason'].lower())
        self.assertFalse((self.root / 'docs').exists())

    @needs_os_symlinks
    def test_a_link_at_the_target_is_not_followed(self):
        outside = self.base / 'outside.md'
        for existing in (False, True):
            with self.subTest(existing=existing):
                if existing:
                    outside.write_bytes(b'mine\n')
                target = descend(self.root, 'docs/plans') / f'{datetime.date.today().isoformat()}-widget.md'
                target.parent.mkdir(parents=True, exist_ok=True)
                if not target.is_symlink():
                    target.symlink_to(outside)
                self.report('plan', 'new', self.root, 'widget', code=2)
                self.assertEqual(outside.read_bytes() if outside.exists() else None, b'mine\n' if existing else None)
                self.assertTrue(target.is_symlink())

    @needs_os_symlinks
    def test_a_linked_directory_is_refused_wherever_it_leads(self):
        outside = self.base / 'elsewhere'
        inside = self.root / 'kept'
        for label, link, destination in (('docs outside', 'docs', outside), ('plans outside', 'docs/plans', outside),
                                         ('docs inside', 'docs', inside), ('plans inside', 'docs/plans', inside),
                                         ('dangling', 'docs', self.base / 'nowhere')):
            with self.subTest(label):
                if label != 'dangling':
                    destination.mkdir(exist_ok=True)
                if link == 'docs/plans':
                    (self.root / 'docs').mkdir()
                path = self.root / 'docs' if link == 'docs' else self.root / 'docs' / 'plans'
                path.symlink_to(destination, target_is_directory=True)
                try:
                    report = self.report('plan', 'new', self.root, 'widget', code=2)
                    self.assertIn('link', report['reason'].lower())
                    self.assertEqual(sorted(destination.rglob('*')) if destination.exists() else [], [])
                finally:
                    path.unlink()
                    if link == 'docs/plans':
                        (self.root / 'docs').rmdir()

    def test_a_failed_write_leaves_no_partial_file(self):
        with mock.patch.object(status_core, 'write_all', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                status_core.new_plan(self.root, 'widget')
        self.assertEqual(self.plans(), [])


class DirectoryBoundary(PlanCase):
    """A directory that leaves the project without being a symlink (a Windows junction passes `is_symlink`): the boundary of the project decides."""

    def test_check_and_a_spec_ask_the_project_boundary(self):
        self.write(SPEC, SPEC_TEXT)
        self.write('docs/plans/x.md', 'x\n')
        with mock.patch.object(status_core.boundary, 'refusal', return_value='resolves outside the project (elsewhere)'):
            with self.assertRaisesRegex(ValueError, 'outside the project'):
                status_core.check_plan(self.root, 'docs/plans/x.md')
            with self.assertRaisesRegex(ValueError, 'outside the project'):
                status_core.new_plan(self.root, 'widget', SPEC)
            with self.assertRaisesRegex(ValueError, 'outside the project'):
                status_core.new_plan(self.root, 'widget')
        self.assertEqual(self.plans(), ['x.md'])


class NewWithSpec(PlanCase):
    def setUp(self):
        super().setUp()
        self.write(SPEC, SPEC_TEXT)

    def test_adds_the_spec_line_and_the_headings_of_a_plan_next_to_a_spec(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                report = self.new(f'widget-{lang}', '--spec', SPEC)
                self.assertEqual(report['spec'], SPEC)
                text = descend(self.root, report['plan']).read_text(encoding='utf-8')
                header = text.split('\n## ', 1)[0].splitlines()
                self.assertEqual(header[header.index(f'{RUN_TOKEN[lang]} {report["run"]}') + 1], f'Spec: {SPEC}')
                self.assertEqual([line for line in text.splitlines() if line.startswith('Spec:')], [f'Spec: {SPEC}'])
                expected = list(HEADINGS[lang])
                expected[2] = CRITERIA_WITH_SPEC[lang]
                del expected[4:6]
                self.assertEqual(level_two(text), expected)
                goal = text.split(f'\n{expected[1]}\n', 1)[1].split('\n## ', 1)[0]
                self.assertIn(f'`{SPEC}`', goal)
                self.assertEqual(PLACEHOLDER.findall(goal), [])
                self.assertNotRegex(goal, r'\{\w+\}')

    def test_a_fresh_skeleton_fails_and_a_filled_one_passes_check_and_readiness(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                name = self.new(f'widget-{lang}', '--spec', SPEC)['plan']
                fresh = self.report('plan', 'check', self.root, name, code=2)
                self.assertEqual(rules(fresh['violations']), ['F3', 'F4', 'F5', 'F6'])
                path = descend(self.root, name)
                path.write_text(filled(path.read_text(encoding='utf-8')), encoding='utf-8')
                self.report('plan', 'check', self.root, name)
                ready = self.report('readiness', self.root, '--layer', f'core={LIBRARY}', '--plan', name, '--risk', 'high', '--files', 'a.py')
                self.assertEqual((ready['status'], ready['issues'], ready['spec']), ('PASS', [], SPEC))

    def test_an_absolute_path_of_the_spec_is_written_relative(self):
        report = self.new('widget', '--spec', self.root.resolve() / 'docs' / 'specs' / '2026-01-10-widget.md')
        self.assertEqual(report['spec'], SPEC)

    def refused(self, spec):
        report = self.report('plan', 'new', self.root, 'widget', '--spec', spec, code=2)
        self.assertEqual((report['status'], report['plan']), ('BLOCKED', None))
        self.assertFalse((self.root / 'docs' / 'plans').exists())
        return report['reason']

    def test_a_spec_that_is_not_a_project_spec_is_refused_without_a_write(self):
        self.write('docs/specs/README.md', 'x\n')
        self.write('docs/specs/with space.md', 'x\n')
        self.write('docs/specs/sub/deep.md', 'x\n')
        self.write('docs/specs/note.txt', 'x\n')
        self.write('docs/other.md', 'x\n')
        outside = self.base / 'spec.md'
        outside.write_text('x\n', encoding='utf-8')
        for spec in ('', 'docs/specs/missing.md', 'docs/specs/README.md', 'docs/specs/with space.md', 'docs/specs/sub/deep.md',
                     'docs/specs/note.txt', 'docs/other.md', 'docs/specs/../specs/2026-01-10-widget.md', str(outside), 'docs/specs'):
            with self.subTest(spec=spec):
                self.refused(spec)

    @needs_os_symlinks
    def test_a_linked_spec_is_refused(self):
        outside = self.base / 'spec.md'
        outside.write_text('x\n', encoding='utf-8')
        (self.root / 'docs' / 'specs' / 'out.md').symlink_to(outside)
        (self.root / 'docs' / 'specs' / 'in.md').symlink_to(self.root / 'docs' / 'specs' / '2026-01-10-widget.md')
        for spec in ('docs/specs/out.md', 'docs/specs/in.md'):
            with self.subTest(spec):
                self.refused(spec)


BROKEN = ('# Plan\n\nStatus: in progress\n\n## Kroki\n\n| Id | Krok |\n|---|---|\n| P1 | [x] a |\n\n## Progress\n\n- [ ] zrobić\n\n'
          '## TESTY\n')
NAME = 'docs/plans/2026-01-10-widget.md'


class Check(PlanCase):
    def good(self, lang='pl'):
        return filled(template(lang).replace(RUN_SLOT[lang], '2026-01-10-widget').replace(DATE_SLOT[lang], '2026-01-10'))

    def test_pass_report_has_exactly_the_contract_fields_and_nothing_is_written(self):
        self.write(NAME, self.good())
        before = self.snapshot()
        report = self.report('plan', 'check', self.root, NAME)
        self.assertEqual(report, {'schema': 1, 'status': 'PASS', 'reason': report['reason'], 'plan': NAME, 'violations': []})
        done = self.run_cli('plan', 'check', self.root, NAME)
        self.assertEqual(done.stdout.splitlines(), ['plan check: PASS', f'  plan: {NAME}'])
        self.assertEqual(self.snapshot(), before)

    def test_every_violation_is_reported_with_exit_2_json_in_english_and_text_in_the_project_language(self):
        self.write(NAME, BROKEN)
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                before = self.snapshot()
                expected = [{'rule': item['rule'], 'line': item['line'], 'message': item['message']}
                            for item in plan_format.plan_violations(BROKEN, 'en')]   # the JSON: English whatever the project language (K19)
                shown_in_text = plan_format.plan_violations(BROKEN, lang)
                self.assertEqual(rules(expected), ['F1', 'F2', 'F3', 'F4', 'F5', 'F6'])
                report = self.report('plan', 'check', self.root, NAME, code=2)
                self.assertEqual(sorted(report), ['plan', 'reason', 'schema', 'status', 'violations'])
                self.assertEqual((report['status'], report['plan'], report['violations']), ('BLOCKED', NAME, expected))
                self.assertIn(str(len(expected)), report['reason'])
                lines = self.run_cli('plan', 'check', self.root, NAME, code=2).stdout.splitlines()
                shown = [f'{NAME}:{item["line"]}: {item["rule"]} {item["message"]}' if item['line'] is not None
                         else f'{NAME}: {item["rule"]} {item["message"]}' for item in shown_in_text]
                self.assertEqual(lines[0], 'plan check: BLOCKED')
                self.assertEqual(lines[-len(shown):], shown)
                self.assertEqual(self.snapshot(), before)

    def test_every_status_is_checked_the_same_way(self):
        self.write(NAME, self.good().replace('Status: draft', 'Status: done').replace('## TESTY', '## Inne'))
        self.assertEqual(rules(self.report('plan', 'check', self.root, NAME, code=2)['violations']), ['F5'])

    def test_crlf_and_a_byte_order_mark_are_read(self):
        for text in (self.good().replace('\n', '\r\n'), '﻿' + self.good()):
            with self.subTest(text=text[:10]):
                self.write(NAME, text)
                self.report('plan', 'check', self.root, NAME)

    def test_an_absolute_path_is_accepted(self):
        self.write(NAME, self.good())
        report = self.report('plan', 'check', self.root, self.root.resolve() / 'docs' / 'plans' / '2026-01-10-widget.md')
        self.assertEqual(report['plan'], NAME)

    def refused(self, name):
        report = self.report('plan', 'check', self.root, name, code=2)
        self.assertEqual((report['status'], report['plan'], report['violations']), ('BLOCKED', None, []))
        self.assertTrue(report['reason'])
        return report['reason']

    def test_files_outside_docs_plans_are_refused(self):
        good = self.good()
        for name in ('plan.md', 'docs/plan.md', 'docs/specs/x.md', 'docs/plans/sub/x.md', 'docs/plans/x.txt', 'docs/plans/README.md'):
            self.write(name, good)
            with self.subTest(name):
                self.refused(name)
        outside = self.base / 'x.md'
        outside.write_text(good, encoding='utf-8')
        for name in (str(outside), '../x.md', 'docs/plans/../plans/x.md', 'docs/plans/missing.md', 'docs/plans', ''):
            with self.subTest(name=name):
                self.refused(name)

    def test_size_limit(self):
        base = self.good()
        room = status_core.MAX_PLAN_BYTES - len(base.encode('utf-8'))
        path = self.write(NAME, base)
        path.write_bytes(base.encode('utf-8') + b'\n' * room)
        self.assertNotIn('KiB', self.report('plan', 'check', self.root, NAME,
                                            code=2 if rules(plan_format.plan_violations(base + '\n' * room)) else 0)['reason'])
        path.write_bytes(base.encode('utf-8') + b'\n' * (room + 1))
        self.assertIn('KiB', self.refused(NAME))

    def test_a_file_that_is_not_utf_8_is_refused(self):
        for raw in (b'\xff\x00x', self.good().encode('utf-16'), self.good().encode('cp1250')):
            with self.subTest(raw=raw[:6]):
                descend(self.root, 'docs/plans').mkdir(parents=True, exist_ok=True)
                descend(self.root, NAME).write_bytes(raw)
                self.assertIn('UTF-8', self.refused(NAME))

    def test_a_missing_manifest_is_refused(self):
        self.write(NAME, self.good())
        (self.root / '.github' / '.skillsync.yaml').unlink()
        self.refused(NAME)

    def test_a_missing_argument_is_exit_2(self):
        self.run_cli('plan', 'check', self.root, code=2)
        self.run_cli('plan', 'new', self.root, code=2)

    @needs_os_symlinks
    def test_linked_plans_are_refused(self):
        self.write(NAME, self.good())
        outside = self.base / 'x.md'
        outside.write_text(self.good(), encoding='utf-8')
        (self.root / 'docs' / 'plans' / 'out.md').symlink_to(outside)
        (self.root / 'docs' / 'plans' / 'in.md').symlink_to(descend(self.root, NAME))
        (self.root / 'docs' / 'plans' / 'loop.md').symlink_to(self.root / 'docs' / 'plans' / 'loop.md')
        for name in ('docs/plans/out.md', 'docs/plans/in.md', 'docs/plans/loop.md'):
            with self.subTest(name):
                self.refused(name)

    @needs_os_symlinks
    def test_a_linked_plans_directory_is_refused(self):
        outside = child(self.base, 'elsewhere')
        outside.mkdir()
        (outside / 'x.md').write_text(self.good(), encoding='utf-8')
        (self.root / 'docs').mkdir()
        (self.root / 'docs' / 'plans').symlink_to(outside, target_is_directory=True)
        self.refused('docs/plans/x.md')

    @needs_mode_enforcement
    def test_a_system_error_is_exit_2(self):
        path = self.write(NAME, self.good())
        directory = path.parent
        for target, mode, args in ((path, 0o000, ('check', self.root, NAME)), (directory, 0o500, ('new', self.root, 'other'))):
            with self.subTest(args[0]):
                before = target.stat().st_mode & 0o7777
                target.chmod(mode)
                try:
                    report = self.report('plan', *args, code=2)
                finally:
                    target.chmod(before)
                self.assertEqual((report['status'], report['plan']), ('BLOCKED', None))
        self.assertEqual(self.plans(), [path.name])

    @needs_posix
    def test_a_name_that_is_not_valid_text_is_exit_2(self):
        self.write(NAME, self.good())   # with `docs/plans` the refusal quotes the name
        name = os.fsdecode(b'docs/plans/\xff.md')
        for args in (('check', self.root, name), ('new', self.root, os.fsdecode(b'\xff'))):
            with self.subTest(args[0]):
                # the report itself is printed, not the generic error of `cli.run` (which exits 2 as well)
                lines = self.run_cli('plan', *args, code=2).stdout.splitlines()
                self.assertEqual(lines[0], f'plan {args[0]}: BLOCKED')
                self.assertEqual(self.report('plan', *args, code=2)['status'], 'BLOCKED')


class ModelInPlanDetails(PlanCase):
    """K8: the full model plan in `plan-details.md` (core and English layer) is the template of `plan new`, and a filled one passes every road to "GO implement"."""

    FILES = {'pl': ROOT / 'library' / 'skills' / 'feature' / 'references' / 'plan-details.md',
             'en': ROOT / 'layers' / 'core-en' / 'skills' / 'feature' / 'references' / 'plan-details.md'}
    RUN = '2026-01-10-demo'

    def model(self, lang):
        text = self.FILES[lang].read_text(encoding='utf-8')
        blocks = re.findall(r'(?ms)^```markdown\n(# Plan:.*?)^```$', text)
        self.assertEqual(len(blocks), 1, f'{self.FILES[lang]}: need exactly one ```markdown block of a whole plan')
        return blocks[0]

    def test_the_model_is_equal_to_the_template(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.assertEqual(self.model(lang), template(lang))

    def test_a_filled_model_passes_check_approve_record_and_readiness(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                name = f'docs/plans/{self.RUN}.md'
                text = filled(self.model(lang).replace(RUN_SLOT[lang], self.RUN))
                self.write(name, text)
                (self.root / '.skillsync' / 'runs' / self.RUN).mkdir(parents=True, exist_ok=True)
                self.assertEqual(self.report('plan', 'check', self.root, name)['violations'], [])
                ready = self.report('readiness', self.root, '--layer', f'core={LIBRARY}', '--plan', name, '--risk', 'high', '--files', 'a.py')
                self.assertEqual((ready['status'], ready['issues']), ('PASS', []))
                recorded = self.report('approvals', 'record', self.root, '--word', 'GO implement', '--run', self.RUN, '--source', 'cli', '--file', name)
                self.assertEqual(recorded['status'], 'PASS', recorded)
                self.assertEqual(self.report('plan', 'approve', self.root, name)['status'], 'PASS')
                self.assertIn('Status: approved', (self.root / name).read_text(encoding='utf-8'))
                (self.root / '.skillsync' / 'runs' / self.RUN / 'approvals.jsonl').unlink()


class Wheel(PlanCase):
    TEMPLATE_NAMES = ['skillsync_workflow/data/plan-template.pl.md', 'skillsync_workflow/data/plan-template.en.md']
    BASE = ['skillsync_workflow/__init__.py', 'skillsync_workflow/cli.py', 'skillsync_workflow/__main__.py',
            'skillsync_workflow/selfcmd.py', 'skillsync_workflow/status.py', 'skillsync_workflow/data/skills.yaml',
            'skillsync_workflow/security/__init__.py', 'skillsync_workflow/security/attribution.py',
            'skillsync_workflow/security/leakguard.py', 'skillsync_workflow/security/winacl.py',
            'skillsync_workflow/data/attribution-patterns.json', 'skillsync_workflow/data/leakguard-patterns.yaml',
            'skillsync_workflow/data/leakguard-suffixes-pl.txt']

    def check_wheel(self, names):
        path = self.base / 'skillsync-0.9.0-py3-none-any.whl'
        with zipfile.ZipFile(path, 'w') as archive:
            for name in names:
                archive.writestr(name, 'x = 1\n')
        return subprocess.run([sys.executable, str(ROOT / 'scripts' / 'check_wheel.py'), str(path)], capture_output=True, text=True, timeout=60)

    def test_a_wheel_with_the_plan_commands_needs_both_templates(self):
        done = self.check_wheel(self.BASE + self.TEMPLATE_NAMES)
        self.assertEqual(done.returncode, 0, done.stdout)
        for missing in self.TEMPLATE_NAMES:
            with self.subTest(missing):
                done = self.check_wheel(self.BASE + [name for name in self.TEMPLATE_NAMES if name != missing])
                self.assertEqual((done.returncode, done.stdout.splitlines()), (1, [f'missing: {missing}']))


if __name__ == '__main__':
    unittest.main()
