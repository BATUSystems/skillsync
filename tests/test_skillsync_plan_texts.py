"""CORE-2400-PLANNEW K11: the two rules of D9 stand in `plan-details.md` and in the skill `feature` (core and its English layer), and the skill `bugfix` writes the brief as a draft checked by `plan check`.

The rules: `plan check` before asking about "GO implement"; after the word typed in the session the status changes only through `skillsync plan approve`
(a refusal is a STOP). The model plan in `plan-details.md` is the template of `plan new`, and `## Wynik`/`## Result` stands above `## Progress`.
"""
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

FEATURE = 'skills/feature'
PL = ROOT / 'library'
EN = ROOT / 'layers' / 'core-en'


def read(base, relative):
    text = (base / relative).read_text(encoding='utf-8')
    if base == EN:   # the English layer writes curly quotes
        text = text.replace('“', '"').replace('”', '"')
    return ' '.join(text.split())


RULES = {
    'pl': {
        'check': 'Przed pytaniem o „GO implement” uruchom `skillsync plan check`',
        'approve': 'wyłącznie `skillsync plan approve`',
        'stop': 'odmowa to STOP',
    },
    'en': {
        'check': 'Before asking about "GO implement", run `skillsync plan check`',
        'approve': 'only by `skillsync plan approve`',
        'stop': 'a refusal is a STOP',
    },
}
BASES = {'pl': PL, 'en': EN}
FILES = (f'{FEATURE}/references/plan-details.md', f'{FEATURE}/SKILL.md')


class Rules(unittest.TestCase):
    def test_both_rules_stand_in_plan_details_and_in_the_feature_skill_in_both_languages(self):
        for lang, base in BASES.items():
            for relative in FILES:
                text = read(base, relative)
                for name, phrase in RULES[lang].items():
                    with self.subTest(lang=lang, file=relative, rule=name):
                        self.assertIn(phrase, text)

    def test_the_status_rule_names_the_session_word_and_forbids_a_manual_edit(self):
        pattern = {'pl': r'wpisanym w sesji.{0,200}wyłącznie `skillsync plan approve`.{0,200}nie edytuj statusu',
                   'en': r'typed in the session.{0,200}only by `skillsync plan approve`.{0,200}do not edit the status'}
        for lang, base in BASES.items():
            for relative in FILES:
                with self.subTest(lang=lang, file=relative):
                    self.assertRegex(read(base, relative), pattern[lang])

    def test_the_summary_warning_stays_a_warning_and_the_format_rules_block(self):
        for lang, base in BASES.items():
            text = read(base, f'{FEATURE}/references/plan-details.md')
            with self.subTest(lang=lang):
                self.assertIn('F1–F6', text)
                self.assertRegex(text, r'(?i)streszczeni.{0,300}bez blokady' if lang == 'pl' else r'(?i)summary.{0,300}(without blocking|no block)')

    def test_the_result_section_stands_above_progress(self):
        for lang, base in BASES.items():
            text = read(base, f'{FEATURE}/references/plan-details.md')
            heading = '## Wynik' if lang == 'pl' else '## Result'
            with self.subTest(lang=lang):
                self.assertRegex(text, re.escape(heading) + r'[^.]{0,120}(nad|above) `## Progress`')


class Bugfix(unittest.TestCase):
    def test_the_brief_is_a_draft_before_go_implement_and_plan_check_replaces_doctor(self):
        wanted = {'pl': ('status `draft`', 'nie `in_progress`', 'skillsync plan check'),
                  'en': ('status `draft`', 'not `in_progress`', 'skillsync plan check')}
        for lang, base in BASES.items():
            text = read(base, 'skills/bugfix/SKILL.md')
            with self.subTest(lang=lang):
                for phrase in wanted[lang]:
                    self.assertIn(phrase, text)
                self.assertNotIn('run `skillsync doctor` and remove the warnings about the plan format', text)
                self.assertNotIn('uruchom `skillsync doctor` i usuń ostrzeżenia o formacie planu', text)

    def test_the_bugfix_brief_rule_names_the_approval_path(self):
        pattern = {'pl': r'`skillsync plan check`.{0,300}`skillsync plan approve`', 'en': r'`skillsync plan check`.{0,300}`skillsync plan approve`'}
        for lang, base in BASES.items():
            with self.subTest(lang=lang):
                self.assertRegex(read(base, 'skills/bugfix/SKILL.md'), pattern[lang])


class OtherSkills(unittest.TestCase):
    def test_pre_implement_and_skillsync_know_the_new_commands(self):
        for lang, base in BASES.items():
            with self.subTest(lang=lang, skill='skillsync'):
                text = read(base, 'skills/skillsync/SKILL.md')
                self.assertIn('plan new <projekt> <slug>' if lang == 'pl' else 'plan new <project> <slug>', text)
                self.assertIn('plan check', text)
            with self.subTest(lang=lang, skill='pre-implement'):
                self.assertIn('plan check', read(base, 'skills/pre-implement/SKILL.md'))


if __name__ == '__main__':
    unittest.main()
