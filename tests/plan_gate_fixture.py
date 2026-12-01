"""CORE-2400-PLANNEW P3: texts of plans that meet the format rules F1-F6 (`plan_format`), for the tests of every path that gives "GO implement".

A plan `draft` that breaks a rule is refused by `plan approve`, the button of the status page, `approvals record` and `readiness`, so a fixture
that only wants "a draft plan" needs the sections below. `FORMAT_TAIL` is appended to a header the test already has (the header must carry
`Przebieg:`); `valid_plan` is a whole plan.
"""

FORMAT_TAIL = {
    'pl': ('\n## Zakres kroków\n\n| Id | Krok | Rola | Pliki |\n|---|---|---|---|\n| P1 | Zrobić rzecz | implementer | a.py |\n'
           '\n## TESTY\n\n- `python3 -m unittest`\n\n## Wersja i changelog\n\n1.0.0, wpis w CHANGELOG.\n\n## Progress\n\n- [ ] P1 Zrobić rzecz\n'),
    'en': ('\n## Steps of work\n\n| Id | Step | Role | Files |\n|---|---|---|---|\n| P1 | Do the thing | implementer | a.py |\n'
           '\n## TESTS\n\n- `python3 -m unittest`\n\n## Version and changelog\n\n1.0.0, a CHANGELOG entry.\n\n## Progress\n\n- [ ] P1 Do the thing\n'),
}
RUN_TOKEN = {'pl': 'Przebieg:', 'en': 'Run:'}


def valid_plan(status='draft', run='2026-01-10-demo', lang='pl', spec=None, title='Plan: Demo'):
    """A whole plan that passes F1-F6 (the same text for both languages except the tokens)."""
    header = f'# {title}\n\nStatus: {status}\n{RUN_TOKEN[lang]} {run}\n' + (f'Spec: {spec}\n' if spec else '')
    return header + FORMAT_TAIL[lang]


def fit(text, lang='pl', run='2026-01-10-demo'):
    """The text of a plan (`str` or `bytes`) made to meet F1-F6 without touching what a test asserts: a `Przebieg:` line is added under the
    first `Status:` line when there is none, and `FORMAT_TAIL` is appended. The line ending of the text (LF or CRLF) is kept; the `Status:` line
    and everything the test wrote stay as they were, so `fit(before)` and `fit(after)` differ only where `before` and `after` do."""
    raw = isinstance(text, bytes)
    text = text.decode('utf-8') if raw else text
    eol = '\r\n' if '\r\n' in text else '\n'
    lines = text.split(eol)
    if not any(line.startswith(RUN_TOKEN[lang]) for line in lines):
        for number, line in enumerate(lines):
            if line.lower().lstrip('-*> ').startswith('status:'):
                lines.insert(number + 1, f'{RUN_TOKEN[lang]} {run}')
                break
    text = eol.join(lines)
    text += '' if text.endswith('\n') else eol
    text += FORMAT_TAIL[lang].replace('\n', eol)
    return text.encode('utf-8') if raw else text
