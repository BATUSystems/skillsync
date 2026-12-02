"""CORE-2400-LANG-TEXTS K4 (T1d): the questions of `skillsync setup` come from the catalog (`setup.*`) in the language of
the run: `--language` > machine config key > the answer to the language question > English. The report stays English."""
import argparse
import builtins
import contextlib
import importlib.util
import io
import json
import re
import sys
import unittest
from pathlib import Path
from unittest import mock

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'tests'))
sys.path.insert(0, str(ROOT))

from skillsync_workflow import i18n, setup_wizard  # noqa: E402
from test_skillsync_language_guard import polish_hits  # noqa: E402  (letters and words; a name, so no test is collected twice)
from test_skillsync_setup import CORE_TAG, SetupCase  # noqa: E402

KEYS = ('setup.ask.authorEmail', 'setup.ask.language', 'setup.ask.orgId', 'setup.ask.orgSource', 'setup.ask.ruleGlob')
ORG = 'acme'
EMAIL = 'new.dev@example.test'


def fragment(lang):
    return json.loads((i18n.CATALOG_DIR / f'{lang}.setup.json').read_text(encoding='utf-8'))


def prompts(lang):
    """The five prompts as the wizard shows them, in the order of the steps: email, language, organisation, URL, glob."""
    return [i18n.t(lang, 'setup.ask.authorEmail') + ': ', i18n.t(lang, 'setup.ask.language') + ': ',
            i18n.t(lang, 'setup.ask.orgId') + ': ', i18n.t(lang, 'setup.ask.orgSource', org=ORG) + ': ',
            i18n.t(lang, 'setup.ask.ruleGlob') + ' [**]: ']


class SetupCatalogTest(unittest.TestCase):
    def test_same_keys_and_parameters_in_both_languages(self):
        pl, en = fragment('pl'), fragment('en')
        self.assertEqual(sorted(pl), sorted(KEYS))
        self.assertEqual(sorted(en), sorted(KEYS))
        for key in KEYS:
            with self.subTest(key=key):
                self.assertEqual(re.findall(r'\{\w+\}', pl[key]), re.findall(r'\{\w+\}', en[key]))
                self.assertNotEqual(pl[key], en[key])
                self.assertEqual(polish_hits(en[key]), [])
                self.assertTrue(polish_hits(pl[key]))

    def test_the_wizard_uses_exactly_these_keys(self):
        source = (ROOT / 'skillsync_workflow' / 'setup_wizard.py').read_text(encoding='utf-8')
        self.assertEqual(sorted(set(re.findall(r"'(setup\.[a-zA-Z.]+)'", source))), sorted(KEYS))
        self.assertEqual(re.findall(r"run\.ask\((?!run\.text\()[^\n]*", source), [], 'a question outside the catalog')

    def test_the_fragments_are_allowed_in_the_wheel(self):
        spec = importlib.util.spec_from_file_location('check_wheel_for_setup', ROOT / 'scripts' / 'check_wheel.py')
        check_wheel = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(check_wheel)
        for lang in i18n.SUPPORTED_LANGUAGES:
            self.assertTrue(check_wheel.allowed(f'skillsync_workflow/data/i18n/{lang}.setup.json'), lang)


class SetupTextsTest(SetupCase):
    def setUp(self):
        super().setUp()
        self.set_git_identity('')   # the author question is asked only without git user.email

    def machine_key(self, value):
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        self.config_file.write_text(f'language: {value}\n', encoding='utf-8')

    def terminal(self, language_answer='', **overrides):
        """The command on a terminal, every question answered: `(exit code, prompts, stdout, stderr)`."""
        values = dict(yes=False, dry_run=False, core_source=str(self.core_src), core_ref=CORE_TAG, org=None, org_source=None,
                      org_ref=None, match=None, json=False, language=None)
        values.update(overrides)
        asked = []

        def fake_input(prompt=''):
            asked.append(prompt)
            # the prompt goes to stderr in `--json` mode, so the answer follows the order of the calls
            return answers.pop(0)

        # a run that has a language already is not asked about it
        has_language = values['language'] is not None or (self.config_file.exists() and self.config().get('language') in i18n.SUPPORTED_LANGUAGES)
        answers = [EMAIL] + ([] if has_language else [language_answer]) + [ORG, str(self.org_src), '']
        stdin = mock.Mock()
        stdin.isatty.return_value = True
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, 'stdin', stdin), mock.patch.object(builtins, 'input', fake_input), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = setup_wizard._cmd(argparse.Namespace(**values))
        self.assertEqual(answers, [], 'every question was asked')
        return code, asked, out.getvalue(), err.getvalue()

    def without_paths(self, text):
        """The text without the paths of the temporary tree: a random directory name is not a Polish word."""
        for path in (str(self.root), Path(self.root).as_posix()):
            text = text.replace(path, ' ')
        return text

    def test_a_wrong_answer_keeps_the_following_questions_english(self):
        code, asked, out, err = self.terminal(language_answer='de')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(asked, prompts('en'))
        self.assertNotIn('language', self.config())

    def test_a_bad_machine_key_asks_in_english(self):
        self.machine_key('de')
        code, asked, out, err = self.terminal(language_answer='')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(asked, prompts('en'))

    def without_language_question(self, lang):
        return [text for index, text in enumerate(prompts(lang)) if index != 1]

    def assert_english_report(self, out):
        self.assertIn('setup: PASS', out)
        self.assertIn('Next:', out)
        self.assertEqual(polish_hits(self.without_paths(out)), [], out)

    def test_flag_pl_asks_in_polish_and_the_report_stays_english(self):
        code, asked, out, err = self.terminal(language='pl')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(asked, self.without_language_question('pl'))
        self.assertEqual(self.config()['language'], 'pl')
        self.assertIn('[done] language: language of this machine set to pl', out)

    def test_machine_key_pl_asks_in_polish(self):
        self.machine_key('pl')
        code, asked, out, err = self.terminal()
        self.assertEqual(code, 0, out + err)
        self.assertEqual(asked, self.without_language_question('pl'))
        self.assertIn('[unchanged] language: ', out)

    def test_flag_beats_the_machine_key(self):
        self.machine_key('pl')
        code, asked, out, err = self.terminal(language='en')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(asked, self.without_language_question('en'))

    def test_neither_flag_nor_key_empty_answer_is_english_and_writes_no_key(self):
        code, asked, out, err = self.terminal(language_answer='')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(asked, prompts('en'))
        self.assertEqual([prompt for prompt in asked if polish_hits(prompt)], [])
        self.assertNotIn('language', self.config())
        self.assert_english_report(out)

    def test_the_answer_sets_the_language_of_the_following_questions(self):
        code, asked, out, err = self.terminal(language_answer='pl')
        self.assertEqual(code, 0, out + err)
        self.assertEqual(asked, prompts('en')[:2] + prompts('pl')[2:])   # asked before the answer: still English
        self.assertEqual(yaml.safe_load(self.config_file.read_text(encoding='utf-8'))['language'], 'pl')

    def test_the_answer_of_a_dry_run_sets_the_language_without_writing(self):
        self.assertEqual(self.dry_questions('pl'), prompts('pl')[2:])
        self.assertFalse(self.config_file.exists())

    def dry_questions(self, language_answer):
        """The prompts of a dry run after the language question."""
        asked = []
        answers = [language_answer, ORG, str(self.org_src), '']

        def fake_input(prompt=''):
            asked.append(prompt)
            return answers.pop(0)

        stdin = mock.Mock()
        stdin.isatty.return_value = True
        args = argparse.Namespace(yes=False, dry_run=True, core_source=str(self.core_src), core_ref=CORE_TAG, org=None,
                                  org_source=None, org_ref=None, match=None, json=False, language=None)
        with mock.patch.object(sys, 'stdin', stdin), mock.patch.object(builtins, 'input', fake_input):
            report = setup_wizard.run_setup(args)
        self.assertEqual(report['status'], 'PASS', report)
        self.assertEqual(asked[0], prompts('en')[1])
        return asked[1:]

    def test_json_mode_asks_on_stderr_in_polish_and_keeps_english_fields(self):
        code, asked, out, err = self.terminal(language='pl', json=True)
        self.assertEqual(code, 0, out + err)
        self.assertEqual(asked, [''] * 4)   # `input()` without a prompt: stdout carries only the report
        self.assertEqual(err, ''.join(self.without_language_question('pl')))
        report = json.loads(out)
        texts = [item['detail'] for item in report['steps']] + report['warnings'] + report['next']
        self.assertEqual([text for text in texts if polish_hits(self.without_paths(text))], [])


if __name__ == '__main__':
    unittest.main()
