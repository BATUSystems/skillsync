"""CORE-2400-SMALL (K6): the texts that carry the rule of the soft limit of subagents.

The skill `feature` (Polish and the `core-en` mirror) says: the limit comes from `skillsync resources --json` (`max`, `writers`, `allowed`,
`limitSource`), the keys and the precedence, the limit of `resources` is the Claude session while the thread limit of the Codex host applies
on top, exceeding the soft limit only after asking the user (a choice window, with a reason, no permanent write without asking), and a
suggestion to raise it rests on data. `docs/manifest.md` and `docs/cli.md` name the keys and the report fields. English texts are compared
after the typographic quotes are normalised.
"""
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
QUOTES = str.maketrans({'‘': "'", '’': "'", '“': '"', '”': '"'})


def text(rel):
    return re.sub(r'\s+', ' ', (ROOT / rel).read_text(encoding='utf-8').translate(QUOTES))


def paragraph(rel, start):
    """The text from `start` to the end of its paragraph (a blank line), whitespace collapsed."""
    body = (ROOT / rel).read_text(encoding='utf-8').translate(QUOTES)
    begin = body.index(start)
    end = body.find('\n\n', begin)
    return re.sub(r'\s+', ' ', body[begin:end if end != -1 else len(body)])


COMMON = ('skillsync resources --json', '`max`', '`writers`', '`allowed`', '`limitSource`', '`workflow.limits.subagents`',
          '`workflow.limits.writers`', '`limits.subagents`', '`limits.writers`', '`--max`', 'Codex')
SKILLS = {
    'pl': ('library/skills/feature/SKILL.md', 'Limit podumysłów jest miękki',
           ('sesji Claude', 'obowiązuje dodatkowo', 'tylko po pytaniu użytkownika oknem wyboru', 'z uzasadnieniem',
            'niczego nie zapisuj trwale', 'bez pytania', 'rozłączne kroki', 'zasoby współdzielone',
            'pierwszeństwo: `--max` > manifest > config maszyny > domyślne 5 i 2')),
    'en': ('layers/core-en/skills/feature/SKILL.md', 'The limit of subagents is soft',
           ('Claude session', 'applies in addition', 'only after asking the user in a choice window', 'with a reason',
            'write nothing permanently', 'without asking', 'disjoint plan steps', 'shared resources',
            'precedence: `--max` > manifest > machine config > the defaults 5 and 2')),
}


class FeatureSkillLimit(unittest.TestCase):
    def test_the_rule_of_the_soft_limit_is_in_both_languages(self):
        for language, (rel, start, phrases) in SKILLS.items():
            part = paragraph(rel, start)
            for phrase in COMMON + phrases:
                with self.subTest(language=language, phrase=phrase):
                    self.assertIn(phrase, part)

    def test_the_old_fixed_limit_sentence_is_gone(self):
        for rel in ('library/skills/feature/SKILL.md', 'layers/core-en/skills/feature/SKILL.md'):
            body = text(rel)
            for old in ('limit 5 pomniejszony', 'The limit of 5 and the load', 'Limit 5 i obciążenie', 'the limit of 5 minus'):
                with self.subTest(rel=rel, old=old):
                    self.assertNotIn(old, body)

    def test_the_claude_adapter_points_to_resources_and_the_question(self):
        for rel, phrases in (('library/skills/feature/references/claude.md', ('skillsync resources --json', '`max`', '`writers`', 'po pytaniu użytkownika')),
                             ('layers/core-en/skills/feature/references/claude.md', ('skillsync resources --json', '`max`', '`writers`', 'only after asking the user'))):
            body = text(rel)
            for phrase in phrases:
                with self.subTest(rel=rel, phrase=phrase):
                    self.assertIn(phrase, body)

    def test_the_skill_skillsync_describes_the_new_resources_fields(self):
        for rel in ('library/skills/skillsync/SKILL.md', 'layers/core-en/skills/skillsync/SKILL.md'):
            body = text(rel)
            for phrase in ('`--max` 1-16', '`workflow.limits.subagents`', '`limits.subagents`', '`writers`', '`limitSource`', '`warnings`'):
                with self.subTest(rel=rel, phrase=phrase):
                    self.assertIn(phrase, body)
            self.assertNotIn('`--max` 1-5', body)


class Documents(unittest.TestCase):
    def test_the_manifest_document_names_the_keys(self):
        body = text('docs/manifest.md')
        for phrase in ('`workflow.limits`', '`subagents`', '`writers`', '1-16', '`limits`', 'config.yaml', '--max N',
                       'domyślne 5 i 2', 'ostrzeżenie'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, body)

    def test_the_cli_document_names_the_fields_and_the_range(self):
        body = text('docs/cli.md')
        for phrase in ('`writers`', '`limitSource{subagents, writers}`', '`warnings[]`', '`--max N` (1-16', '`cli`, `manifest`, `machine`',
                       'limit: 8 (manifest), writers 2 (default)', '`warning: …`', 'inna rzecz niż pole raportu `limits{byMax, byLoad, byMemory}`',
                       'Invalid lesson record #3 (path: foo.md)'):
            with self.subTest(phrase=phrase):
                self.assertIn(phrase, body)
        self.assertNotIn('`--max` 1-5', body)

    def test_the_workflow_documents_do_not_state_the_fixed_limit(self):
        self.assertIn('limit 1–16', text('docs/workflow.md'))
        self.assertNotIn('limit 1–5', text('docs/workflow.md'))
        self.assertIn('`max` z `skillsync resources --json`', text('docs/workflow-details.md'))

    def test_the_changelogs_announce_the_keys(self):
        for rel in ('CHANGELOG.md', 'library/CHANGELOG.md'):
            body = text(rel)
            unreleased = body[body.index('[Unreleased]'):body.index('## [2.1.0]')]
            with self.subTest(rel=rel):
                self.assertIn('soft limit of subagents', unreleased.lower())
                self.assertIn('`resources`', unreleased)
        self.assertIn('resources --max` accepts 1-16', text('CHANGELOG.md'))


if __name__ == '__main__':
    unittest.main()
