"""CHANGELOG.md: każda sekcja „Breaking” wydania ma treść (lista zmian albo „None.”), TECH-140 D6.
To samo dla library/CHANGELOG.md od wydania 2.7.0; starsze sekcje biblioteki zostają bez zmian.
Uruchamianie: `python3 -m unittest discover -s tests -p test_skillsync_changelog_breaking.py`.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RELEASE = re.compile(r'^## \[(\d+\.\d+\.\d+)\]', re.M)
LIBRARY_SINCE = (2, 7, 0)


def sections(text):
    marks = list(RELEASE.finditer(text))
    for index, mark in enumerate(marks):
        end = marks[index + 1].start() if index + 1 < len(marks) else len(text)
        yield mark.group(1), text[mark.end():end]


def breaking_problems(text, since=(0, 0, 0)):
    problems = []
    for version, body in sections(text):
        if tuple(int(part) for part in version.split('.')) < since:
            continue
        match = re.search(r'^### Breaking\s*\n(.*?)(?=^### |\Z)', body, re.M | re.S)
        if match is None:
            problems.append(f'{version}: brak sekcji Breaking')
        elif not match.group(1).strip():
            problems.append(f'{version}: pusta sekcja Breaking (napisz „None.”)')
    return problems


class ChangelogBreakingTests(unittest.TestCase):
    def test_every_release_has_a_non_empty_breaking_section(self):
        text = (ROOT / 'CHANGELOG.md').read_text(encoding='utf-8')
        self.assertEqual(breaking_problems(text), [])

    def test_every_library_release_from_2_7_0_has_a_non_empty_breaking_section(self):
        text = (ROOT / 'library' / 'CHANGELOG.md').read_text(encoding='utf-8')
        self.assertTrue(list(sections(text)))
        self.assertEqual(breaking_problems(text, LIBRARY_SINCE), [])

    def test_the_library_threshold_skips_only_older_releases(self):
        text = ('## [2.10.0]\n### Changed\n- a\n## [2.7.0]\n### Breaking\n\n### Changed\n- b\n'
                '## [2.6.0]\n### Changed\n- c\n')
        self.assertEqual(breaking_problems(text, LIBRARY_SINCE),
                         ['2.10.0: brak sekcji Breaking', '2.7.0: pusta sekcja Breaking (napisz „None.”)'])
        self.assertEqual(breaking_problems('## [2.7.0]\n### Breaking\n- None.\n', LIBRARY_SINCE), [])


if __name__ == '__main__':
    unittest.main()
