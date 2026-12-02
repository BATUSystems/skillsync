"""CORE-2400-LANG-TEXTS (K8, U1 A, R8): the checklists in `library/workflow/defaults.yaml` are English.

Keys `review.core`, `review.risks`, `review.prototype` and `review.ui_evidence` hold no Polish letters and no typical Polish words.
`readiness.required_sections` and `readiness.risk_sections` are heading tokens and stay out of the check.
"""
import re
import sys
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

DEFAULTS = ROOT / 'library' / 'workflow' / 'defaults.yaml'
PL_LETTERS = set('ąćęłńóśźżĄĆĘŁŃÓŚŹŻ')
# Typical Polish words without diacritics; words that are also English are left out on purpose.
PL_WORDS = {'brak', 'plik', 'nie', 'jest', 'oraz', 'przez', 'dla', 'bez', 'musi', 'wymaga', 'zakres', 'ekran', 'kryteria',
            'testy', 'dokumentacja', 'sprawdzone', 'niezalezne', 'uprawnienia', 'migracja', 'regresja', 'kontrakty', 'sciezki'}
KEYS = ('core', 'risks', 'prototype', 'ui_evidence')


def texts(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from texts(item)
    elif isinstance(value, dict):
        for item in value.values():
            yield from texts(item)


class DefaultsChecklistsAreEnglish(unittest.TestCase):
    def setUp(self):
        self.review = yaml.safe_load(DEFAULTS.read_text(encoding='utf-8'))['review']

    def test_the_four_checklists_have_text(self):
        for key in KEYS:
            with self.subTest(key=key):
                self.assertGreater(len(list(texts(self.review[key]))), 0)

    def test_no_polish_letters_in_the_checklists(self):
        for key in KEYS:
            for text in texts(self.review[key]):
                with self.subTest(key=key, text=text):
                    self.assertFalse(PL_LETTERS & set(text), text)

    def test_no_polish_words_in_the_checklists(self):
        for key in KEYS:
            for text in texts(self.review[key]):
                with self.subTest(key=key, text=text):
                    words = set(re.findall(r'[a-z]+', text.lower()))
                    self.assertEqual(words & PL_WORDS, set(), text)

    def test_heading_tokens_stay_untouched(self):
        readiness = yaml.safe_load(DEFAULTS.read_text(encoding='utf-8'))['readiness']
        self.assertEqual(readiness['required_sections'], ['Cel', 'Kryteria', 'TESTY', 'Wiedza'])
        self.assertEqual(readiness['risk_sections'], ['Kontrakty', 'Migracja', 'Ryzyka'])


if __name__ == '__main__':
    unittest.main()
