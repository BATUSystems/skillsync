"""CORE-2400-PLANNEW P3: blokada błędu formatu planu (reguły F1–F6) w czterech ścieżkach „GO implement” i w `doctor`.

K5: `plan approve` i przycisk strony odmawiają planowi `draft` z naruszeniem bez zmiany pliku, bez wpisu zgody i bez śladu `intent`; strona dostaje
kod `plan_format`, pełną listę w `error` (bez cięcia) i `violations[]`. K6: `approvals record "GO implement"` (z `--file`, z samym `--sha` i bez
`--file`, gdzie plan wyznacza `Przebieg:`) i `readiness --plan` odmawiają z tymi samymi powodami. K7: plan `approved`, `in_progress`, `done` albo
`archived` nie jest blokowany; brak statusu albo słowo spoza listy tak (F1). K9: `doctor` ostrzega o planach `draft` (nigdy błąd).
Testy sprawdzają kontrakt, nie implementację: każda odmowa ma dowód braku zapisu (bajty planu, brak `approvals.jsonl`, brak linii `intent`).
"""
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from plan_gate_fixture import FORMAT_TAIL, valid_plan  # noqa: E402
from test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402
from tmp_paths import descend  # noqa: E402

from skillsync_workflow import dashboard_http as srv  # noqa: E402
from skillsync_workflow import plan_format, quality  # noqa: E402
from skillsync_workflow import status as status_core  # noqa: E402
from test_skillsync_dashboard_server import HttpCase, PLAN  # noqa: E402

RUN = '2026-01-10-demo'
NAME = f'docs/plans/{RUN}.md'
# F1–F6 naraz: słowo statusu spoza listy, brak przebiegu, brak tabeli kroków, brak Progress, TESTY i wersji
# (zapis `in progress` czyta narzędzie jako `in_progress`, więc ten plan nie stoi na „GO implement”; blokuje słowo spoza listy)
BROKEN = '# Plan\n\nStatus: mystery\n\n## Cel\n\nCoś.\n'
BROKEN_DRAFT = BROKEN.replace('mystery', 'draft')   # `plan approve` przyjmuje tylko `draft`: F2–F6
BROKEN_RULES = ['F1', 'F2', 'F3', 'F4', 'F5', 'F6']
STATES_NOT_CHECKED = ('approved', 'in_progress', 'done', 'archived')


def rules(violations):
    return sorted({item['rule'] for item in violations})


class GateCase(WorkflowFixture):
    """Projekt tymczasowy z katalogiem przebiegu `RUN`; wszystko idzie przez prawdziwe CLI albo funkcje rdzenia."""

    def setUp(self):
        super().setUp()
        (self.root / '.skillsync' / 'runs' / RUN).mkdir(parents=True)

    def language(self, lang):
        self.manifest['language'] = lang
        self.save()

    def plan(self, text, name=NAME):
        return self.write(name, text)

    def run_cli(self, *args, code=None):
        done = subprocess.run([sys.executable, str(CLI), *map(str, args)], capture_output=True, text=True, encoding='utf-8', timeout=60,
                              cwd=self.root, env={**os.environ, 'PYTHONIOENCODING': 'utf-8'})
        self.assertNotIn('Traceback', done.stderr, done.stderr)
        if code is not None:
            self.assertEqual(done.returncode, code, done.stdout + done.stderr)
        return done

    def json_cli(self, *args, code=None):
        return json.loads(self.run_cli(*args, '--json', code=code).stdout)

    def trail(self):
        path = self.root / '.skillsync' / 'runs' / RUN / 'approvals.jsonl'
        return path.read_text(encoding='utf-8').splitlines() if path.exists() else []

    def record(self, *extra, word='GO implement', code=None):
        return self.json_cli('approvals', 'record', self.root, '--word', word, '--run', RUN, '--source', 'cli', *extra, code=code)

    def expected(self, text, lang='pl'):
        found = plan_format.plan_violations(text, lang)
        return [{key: item[key] for key in ('rule', 'line', 'message')} for item in found]

    def assert_whole_list(self, text, expected):
        for item in expected:
            self.assertIn(item['message'], text)


class Approve(GateCase):
    def test_broken_draft_is_refused_with_the_whole_list_and_nothing_is_written(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                path = self.plan(BROKEN_DRAFT)
                before = path.read_bytes()
                expected = self.expected(BROKEN_DRAFT, 'en')   # a JSON result: English whatever the project language (K19)
                self.assertEqual(rules(expected), BROKEN_RULES[1:])
                report = self.json_cli('plan', 'approve', self.root, NAME, code=2)
                self.assertEqual((report['status'], report['code']), ('BLOCKED', 'plan_format'))
                self.assertEqual(report['violations'], expected)
                self.assert_whole_list(report['reason'], expected)
                self.assertIn('rules F1', report['reason'])
                self.assertEqual(path.read_bytes(), before)
                self.assertEqual(self.trail(), [])

    def test_the_core_function_raises_with_the_list_in_the_language_asked(self):
        path = self.plan(BROKEN_DRAFT)
        before = path.read_bytes()
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                with self.assertRaises(status_core.PlanFormatError) as caught:
                    status_core.set_doc_status(self.root, NAME, 'approve', 'plans', lang=lang)
                self.assertEqual(caught.exception.violations, self.expected(BROKEN_DRAFT, lang))
                self.assert_whole_list(str(caught.exception), caught.exception.violations)
                self.assertIn('reguły F1' if lang == 'pl' else 'rules F1', str(caught.exception))   # the frame of the message is in the language too
                self.assertIsInstance(caught.exception, ValueError)
                self.assertEqual(path.read_bytes(), before)
        self.assertNotEqual(self.expected(BROKEN_DRAFT, 'pl'), self.expected(BROKEN_DRAFT, 'en'))

    def test_a_valid_draft_is_approved_in_both_languages(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                self.plan(valid_plan(lang=lang))
                report = self.json_cli('plan', 'approve', self.root, NAME, code=0)
                self.assertEqual((report['status'], report['to']), ('PASS', 'approved'))
                self.assertIn('Status: approved', descend(self.root, NAME).read_text(encoding='utf-8'))

    def test_a_draft_note_is_still_a_draft(self):
        for note in ('draft (czeka na GO implement)', 'draft (szkic — czeka na GO plan)'):
            with self.subTest(note):
                path = self.plan(BROKEN.replace('mystery', note))
                before = path.read_bytes()
                self.assertEqual(self.json_cli('plan', 'approve', self.root, NAME, code=2)['code'], 'plan_format')
                self.assertEqual(path.read_bytes(), before)
                self.plan(valid_plan(status=note))
                self.json_cli('plan', 'approve', self.root, NAME, code=0)

    def test_a_plan_broken_after_the_read_is_refused_and_the_edit_is_not_overwritten(self):
        """Kontrola idzie na bajtach odczytanych pod blokadą; zapis spoza blokady tuż przed `os.replace` (jak `plan_abandon.writer_in_the_gap`)
        nie przechodzi: odmowa, plik zostaje taki, jak go zapisał cudzy edytor, bez śladu pliku tymczasowego."""
        path = self.plan(valid_plan())
        broken = BROKEN_DRAFT.encode('utf-8')
        real, done = os.chmod, []

        def chmod(target, mode, *args, **kwargs):
            if not done and str(target).endswith('.tmp') and path.name in str(target):
                done.append(1)
                path.write_bytes(broken)
            return real(target, mode, *args, **kwargs)
        with mock.patch.object(status_core.os, 'chmod', chmod):
            with self.assertRaises(ValueError):
                status_core.set_doc_status(self.root, NAME, 'approve', 'plans')
        self.assertEqual(done, [1])
        self.assertEqual(path.read_bytes(), broken)
        self.assertEqual([item.name for item in path.parent.iterdir()], [path.name])
        self.assertEqual(self.trail(), [])

    def test_other_transitions_are_not_checked(self):
        """Archiwizacja, porzucenie i inne zmiany nie dotyczą „GO implement”: plan zepsuty w formacie nie blokuje `archive`."""
        self.plan('# Plan\n\nStatus: done\n\nbrak sekcji\n')
        report = self.json_cli('plan', 'archive', self.root, NAME)
        self.assertEqual(report['to'], 'archived')


class Record(GateCase):
    def test_file_form_is_refused_without_an_entry(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                self.plan(BROKEN)
                report = self.record('--file', NAME, code=2)
                self.assertEqual((report['status'], report['code'], report['entry']), ('BLOCKED', 'plan_format', None))
                self.assertEqual(report['violations'], self.expected(BROKEN, 'en'))   # K19
                self.assert_whole_list(report['reason'], report['violations'])
                self.assertIn('rules F1', report['reason'])
                self.assertEqual(self.trail(), [])

    def test_a_sha_that_differs_from_the_file_still_checks_the_current_file(self):
        self.plan(BROKEN_DRAFT.replace('Status: draft', f'Status: draft\nPrzebieg: {RUN}'))   # the run line lets the sha-only form find it
        for extra in (('--file', NAME, '--sha', 'a' * 40), ('--sha', 'b' * 40)):
            with self.subTest(extra=extra):
                self.assertEqual(self.record(*extra, code=2)['code'], 'plan_format')
                self.assertEqual(self.trail(), [])

    def test_without_a_file_the_plan_is_the_one_whose_run_line_names_the_run(self):
        self.plan(BROKEN.replace('Status: mystery', f'Status: draft\nPrzebieg: {RUN}'))
        self.plan(valid_plan(run='2026-01-10-other'), 'docs/plans/2026-01-10-other.md')
        report = self.record('--sha', 'a' * 40, code=2)
        self.assertEqual(report['code'], 'plan_format')
        self.assertEqual(self.trail(), [])
        self.plan(valid_plan(run=RUN))
        self.assertEqual(self.record('--sha', 'a' * 40, code=0)['status'], 'PASS')
        self.assertEqual(len(self.trail()), 1)

    def test_without_a_file_no_plan_or_more_than_one_is_blocked(self):
        self.assertEqual(self.record('--sha', 'a' * 40, code=2)['status'], 'BLOCKED')   # nie ma żadnego planu
        self.plan(valid_plan(run='2026-01-10-other'), 'docs/plans/2026-01-10-other.md')
        report = self.record('--sha', 'a' * 40, code=2)   # jest plan, ale innego przebiegu
        self.assertIn(RUN, report['reason'])
        self.assertEqual(self.trail(), [])
        self.plan(valid_plan(run=RUN))
        self.plan(valid_plan(run=RUN), 'docs/plans/2026-01-11-copy.md')
        report = self.record('--sha', 'a' * 40, code=2)   # dwa plany tego samego przebiegu: też poprawne
        self.assertEqual((report['status'], report['entry']), ('BLOCKED', None))
        self.assertEqual(self.trail(), [])
        self.assertIn('needs exactly one plan whose run line names', report['reason'])
        self.assertNotIn('Przebieg', report['reason'])   # K19: no token of one language in the JSON
        self.assertEqual(self.record('--sha', 'a' * 40, '--file', NAME, code=0)['status'], 'PASS')   # jawny plik rozstrzyga

    def test_statuses_after_draft_are_not_checked_and_a_missing_or_unknown_one_is(self):
        for status in STATES_NOT_CHECKED + ('in progress',):   # `in progress` is read as `in_progress` by every tool: no draft, no gate (D3)
            with self.subTest(status):
                self.plan(BROKEN.replace('mystery', status))
                self.assertEqual(self.record('--file', NAME, code=0)['status'], 'PASS')
                (self.root / '.skillsync' / 'runs' / RUN / 'approvals.jsonl').unlink()
        for text in (BROKEN.replace('Status: mystery\n', ''), BROKEN, BROKEN_DRAFT):
            with self.subTest(text=text[:30]):
                self.plan(text)
                self.assertEqual(self.record('--file', NAME, code=2)['code'], 'plan_format')
                self.assertEqual(self.trail(), [])

    def test_go_plan_and_the_other_words_are_not_checked(self):
        self.plan(BROKEN)
        self.write('docs/specs/s.md', '# Spec\n\nStatus: draft\n')
        self.assertEqual(self.record('--file', 'docs/specs/s.md', word='GO plan', code=0)['status'], 'PASS')

    def test_after_the_approval_the_record_sees_approved_and_does_not_check(self):
        """Przycisk strony: najpierw `approve` (kontrola), potem `record_approval` na pliku już `approved`."""
        self.plan(valid_plan())
        self.json_cli('plan', 'approve', self.root, NAME, code=0)
        self.write(NAME, descend(self.root, NAME).read_text(encoding='utf-8').replace('## TESTY', '## Inne'))   # po zatwierdzeniu zepsuty plan nie staje
        report = status_core.record_approval(self.root, 'GO implement', RUN, file=NAME, source='dashboard')
        self.assertEqual(report['status'], 'PASS', report)

    def test_a_valid_plan_is_recorded_in_both_languages(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                self.plan(valid_plan(lang=lang))
                self.assertEqual(self.record('--file', NAME, code=0)['status'], 'PASS')
                (self.root / '.skillsync' / 'runs' / RUN / 'approvals.jsonl').unlink()


class Readiness(GateCase):
    def issues(self, name=NAME):
        report = self.json_cli('readiness', self.root, '--files', 'a.py', '--plan', name)
        return report, [item for item in report['issues'] if item.startswith('Plan format')]

    def test_broken_draft_is_blocked_with_the_same_reasons(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                self.plan(BROKEN)
                result = self.run_cli('readiness', self.root, '--files', 'a.py', '--plan', NAME, '--json', code=2)
                report = json.loads(result.stdout)
                found = [item for item in report['issues'] if item.startswith('Plan format')]
                expected = self.expected(BROKEN, 'en')   # K19
                self.assertEqual(report['status'], 'BLOCKED')
                self.assertEqual(len(found), len(expected))
                for text, item in zip(found, expected):
                    self.assertIn(item['rule'], text)
                    self.assertIn(item['message'], text)

    def test_a_valid_draft_has_no_format_issue(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                self.plan(valid_plan(lang=lang))
                self.assertEqual(self.issues()[1], [])

    def test_only_a_draft_or_a_missing_or_unknown_status_is_checked(self):
        for status in STATES_NOT_CHECKED:
            with self.subTest(status):
                self.plan(BROKEN.replace('mystery', status))
                self.assertEqual(self.issues()[1], [])
        for text in (BROKEN.replace('Status: mystery\n', ''), BROKEN, BROKEN_DRAFT.replace('draft', 'draft (szkic)')):
            with self.subTest(text=text[:30]):
                self.plan(text)
                self.assertTrue(self.issues()[1])

    def test_the_readme_of_docs_plans_is_not_a_plan(self):
        for name in ('docs/plans/README.md', 'docs/plans/readme.md'):
            with self.subTest(name):
                self.plan(BROKEN_DRAFT, name)
                self.assertEqual(self.issues(name)[1], [])

    def test_a_plan_outside_docs_plans_works_as_before(self):
        for name in ('plan.md', 'docs/specs/p.md', 'docs/plans/sub/p.md', 'docs/plans/p.txt'):
            with self.subTest(name):
                self.plan(BROKEN_DRAFT, name)
                self.assertEqual(self.issues(name)[1], [])


class Doctor(GateCase):
    def findings(self):
        report = self.json_cli('doctor', self.root)
        return report, [item for item in report['findings'] if item['reason'].startswith('Plan format')]

    def test_a_broken_draft_is_a_warning_and_never_an_error(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.language(lang)
                self.plan(BROKEN_DRAFT)
                result = self.run_cli('doctor', self.root, '--json')
                report = json.loads(result.stdout)
                found = [item for item in report['findings'] if item['reason'].startswith('Plan format')]
                expected = self.expected(BROKEN_DRAFT, 'en')   # K19
                self.assertEqual(len(found), len(expected))
                self.assertEqual({item['level'] for item in found}, {'warning'})
                self.assertEqual({item['path'] for item in found}, {NAME})
                for text, item in zip(found, expected):
                    self.assertIn(item['message'], text['reason'])
                self.assertFalse([item for item in report['findings'] if item['level'] == 'error' and item['path'] == NAME])

    def test_other_statuses_and_valid_drafts_are_silent(self):
        # tylko `draft`: plany bez statusu i ze słowem spoza listy to sprawa `plan check` i bramki, nie ostrzeżenia `doctor` (K9)
        for text in ([BROKEN.replace('mystery', status) for status in STATES_NOT_CHECKED] + [BROKEN, BROKEN.replace('Status: mystery\n', '')]
                     + [valid_plan(), valid_plan(lang='en')]):
            with self.subTest(text=text[:40]):
                self.plan(text)
                self.assertEqual(self.findings()[1], [])

    def test_the_function_and_the_gate_are_one(self):
        self.plan(BROKEN_DRAFT)
        found = quality.plan_format_findings(self.root, 'pl')
        self.assertEqual([item[1].split(': ', 1)[1] for item in found],
                         [item['message'] for item in status_core.plan_gate_violations(BROKEN_DRAFT, 'pl', only_draft=True)])


class Page(HttpCase):
    """Przycisk strony przez prawdziwy HTTP: `POST /api/approve` planu `draft`."""
    SPEC2 = 'docs/specs/demo-etap-2.md'
    PLAN2 = 'docs/plans/2026-01-20-demo-etap-2.md'
    RUN2 = '2026-01-20-demo-etap-2'

    def manifest(self, text):
        path = self.root / srv.MANIFEST
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')

    def offer(self, text):
        (self.root / '.skillsync' / 'runs' / self.RUN2).mkdir(parents=True, exist_ok=True)
        spec = self.root / self.SPEC2
        spec.write_text(f'# Spec: Demo 2\n\nStatus: approved\nPlan: {self.PLAN2}\n', encoding='utf-8')
        later = (self.root / PLAN).stat().st_mtime + 100
        os.utime(spec, (later, later))
        plan = self.root / self.PLAN2
        plan.write_text(text, encoding='utf-8')
        os.utime(plan, (later + 10, later + 10))
        offers = {a['kind']: a for a in self.board.status(self.PLAN2)['approvals']['actions']}
        self.assertEqual(offers['plan']['state'], 'waiting', offers)
        return offers['plan']

    def body(self, offer):
        return {'kind': 'plan', 'path': self.PLAN2, 'sha': offer['sha'], 'plan': self.PLAN2}

    def trail(self):
        path = self.root / '.skillsync' / 'runs' / self.RUN2 / 'approvals.jsonl'
        return path.read_text(encoding='utf-8').splitlines() if path.exists() else []

    def audit(self):
        path = Path(self.kit.run_dir) / 'audit.jsonl'
        return path.read_text(encoding='utf-8') if path.exists() else ''

    def broken(self):
        return f'# Plan: Demo 2\n\nStatus: draft (czeka na GO implement)\nSpec: {self.SPEC2}\nPrzebieg: {self.RUN2}\n\n## Cel\n\nCoś.\n'

    def test_refusal_has_the_code_the_whole_list_and_leaves_no_trace(self):
        for lang in ('pl', 'en'):
            with self.subTest(lang):
                self.manifest(f'language: {lang}\n')
                text = self.broken()
                offer = self.offer(text)
                before = (self.root / self.PLAN2).read_bytes()
                audit_before = self.audit()
                code, body = self.post(self.body(offer), self.OK)
                expected = [{key: item[key] for key in ('rule', 'line', 'message')} for item in plan_format.plan_violations(text, lang)]
                self.assertGreaterEqual(len(expected), 4)
                self.assertEqual((code, body['code']), (409, 'plan_format'), body)
                self.assertEqual(body['violations'], expected)
                self.assertGreater(len(body['error']), 300)   # nie jest ucięte do 300 znaków
                for item in expected:
                    self.assertIn(item['message'], body['error'])
                self.assertIn(plan_format.plan_violations(text, lang)[0]['message'], body['error'])
                self.assertIn('F1', body['error'])
                self.assertEqual((self.root / self.PLAN2).read_bytes(), before)
                self.assertEqual(self.trail(), [])
                self.assertNotIn('consent_intent', self.audit()[len(audit_before):])   # żaden ślad zamiaru

    def test_a_plan_broken_between_the_check_and_the_write_gets_the_same_refusal(self):
        """Gałąź `except PlanFormatError` przycisku: pierwsza kontrola przechodzi (atrapa), `set_doc_status` widzi plik zepsuty i odmawia tak samo."""
        offer = self.offer(self.broken())
        before = (self.root / self.PLAN2).read_bytes()
        with mock.patch.object(srv.status_core, 'plan_gate_for_file', return_value=[]) as first:
            code, body = self.post(self.body(offer), self.OK)
        first.assert_called()
        expected = [{key: item[key] for key in ('rule', 'line', 'message')} for item in plan_format.plan_violations(self.broken(), 'pl')]
        self.assertEqual((code, body['code']), (409, 'plan_format'), body)
        self.assertEqual(body['violations'], expected)
        self.assertIn(expected[0]['message'], body['error'])
        self.assertEqual((self.root / self.PLAN2).read_bytes(), before)
        self.assertEqual(self.trail(), [])

    def test_the_error_language_is_the_language_of_the_project(self):
        self.manifest('language: en\n')
        offer = self.offer(self.broken())
        code, body = self.post(self.body(offer), self.OK)
        self.assertEqual(code, 409)
        self.assertIn('plan format', body['error'].lower())
        self.assertNotIn('Popraw', body['error'])

    def test_a_valid_plan_is_approved_by_the_button(self):
        offer = self.offer(self.broken() + FORMAT_TAIL['pl'])
        code, body = self.post(self.body(offer), self.OK)
        self.assertEqual(code, 200, body)
        self.assertIn('consent_intent', self.audit())   # kontrola dodatnia: zgoda zostawia ślad zamiaru, odmowa nie
        self.assertIn('Status: approved', (self.root / self.PLAN2).read_text(encoding='utf-8'))
        self.assertEqual(len(self.trail()), 1)

    def test_the_renderer_shows_the_error_text_as_it_is(self):
        """K5: strona pokazuje `body.error` bez przerabiania: `postApprove` oddaje `body.error`, a renderer nie ma tłumaczenia dla `plan_format`."""
        assets = ROOT / 'library' / 'skills' / 'dashboard' / 'assets'
        app = (assets / 'app.js').read_text(encoding='utf-8')
        render = (assets / 'dashboard-render.js').read_text(encoding='utf-8')
        self.assertIn('text: body.error || board.t("ui.httpError"', app)
        self.assertNotIn('plan_format', render)
        self.assertNotIn('plan_format', app)


if __name__ == '__main__':
    unittest.main()
