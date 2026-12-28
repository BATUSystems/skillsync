"""Tokeny protokołu w dwóch językach (PL/EN): jedno źródło prawdy dla generatora.

Czytamy oba języki, ZAPISUJEMY po polsku (poza zapisem w trybie `language: en`,
który obsługuje inna część systemu). Moduł jest liściem: importuje wyłącznie
bibliotekę standardową i nie ma efektów ubocznych przy imporcie.

Rodzaje (`kind`):
- `parsed`  - czytany przez parser generatora (oba języki muszą działać),
- `written` - zapisywany przez rdzeń (zostaje polski),
- `skills`  - dotyczy tylko warstwy skilli i dashboardu.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass


@dataclass(frozen=True)
class Token:
    """Para token polski / angielski z rodzajem użycia."""
    pl: str
    en: str
    kind: str


def _t(pl: str, en: str, kind: str) -> Token:
    return Token(pl, en, kind)


TOKENS: dict[str, Token] = {
    'run': _t('Przebieg:', 'Run:', 'parsed'),
    'closure': _t('Zamknięcie:', 'Closure:', 'parsed'),
    'abandoned': _t('Porzucony:', 'Abandoned:', 'parsed'),
    'verdict': _t('Werdykt:', 'Verdict:', 'parsed'),
    'supersedes': _t('Zastępuje:', 'Supersedes:', 'parsed'),
    'acceptance': _t('Odbiór', 'Acceptance', 'parsed'),
    'summary': _t('Streszczenie dla człowieka', 'Summary for humans', 'parsed'),
    'contracts': _t('Kontrakty', 'Contracts', 'parsed'),
    'migration': _t('Migracja', 'Migration', 'parsed'),
    'data': _t('Dane', 'Data', 'parsed'),
    'not_applicable': _t('nie dotyczy', 'not applicable', 'parsed'),
    'result': _t('Wynik', 'Result', 'parsed'),
    'step': _t('Krok', 'Step', 'parsed'),
    'phase': _t('Faza', 'Phase', 'parsed'),   # the step column of the plan format check (F3), not of the `[UI]`/`[T]` phases
    'expert': _t('[EKSPERT]', '[EXPERT]', 'parsed'),
    'assumption': _t('[ZAŁOŻENIE]', '[ASSUMPTION]', 'skills'),
    'handoff': _t('Oddanie:', 'Handoff:', 'skills'),
    'directory': _t('Katalog:', 'Directory:', 'skills'),
    'directory_main': _t('główny', 'main', 'parsed'),   # the value of `Katalog:` that names the main checkout (`plan_worktree_link`)
    'card': _t('Karta:', 'Card:', 'parsed'),   # the alias of the card (session) that carries the plan, read by the dashboard list of plans
    'release': _t('Wydanie:', 'Release:', 'parsed'),   # the version of the release of the plan (the group of the dashboard list of plans)
    'branch': _t('Gałąź:', 'Branch:', 'parsed'),   # the optional branch of the plan header (link plan -> worktree)
    'prototype': _t('Prototyp:', 'Prototype:', 'parsed'),
    'prototype_gate': _t('Bramka prototypu: pominięta', 'Prototype gate: skipped', 'parsed'),
    'plan_risk': _t('Ryzyko planu:', 'Plan risk:', 'skills'),
    'domain_terminology': _t('Terminologia domenowa', 'Domain terminology', 'skills'),
    'retro_signals': _t('Retro: sygnały', 'Retro: signals', 'skills'),
    'retro_proposals': _t('propozycje', 'proposals', 'skills'),
    'decision_apply': _t('Wprowadź', 'Apply', 'skills'),
    'decision_variant': _t('Wariant', 'Variant', 'skills'),
    'decision_defer': _t('Odłóż', 'Defer', 'skills'),
    'decision_keep': _t('Zostaw', 'Keep', 'skills'),
    'answer_marker': _t('— odpowiedź:', '— answer:', 'written'),
    'expert_marker': _t('— ekspert:', '— expert:', 'written'),
    'expert_ref': _t('(ekspert:', '(expert:', 'written'),
    'assumed_marker': _t('przyjęte:', 'assumed:', 'written'),
    'yes': _t('TAK', 'YES', 'skills'),
    'no': _t('NIE', 'NO', 'skills'),
    'goal': _t('Cel', 'Goal', 'parsed'),
    'criteria': _t('Kryteria', 'Criteria', 'parsed'),
    'tests': _t('TESTY', 'TESTS', 'parsed'),
    'knowledge': _t('Wiedza', 'Knowledge', 'parsed'),
    'risks': _t('Ryzyka', 'Risks', 'parsed'),
    'version_changelog': _t('Wersja i changelog', 'Version and changelog', 'parsed'),
    'waiting': _t('czeka na', 'waiting for', 'parsed'),
    'open_questions': _t('Pytania otwarte', 'Open questions', 'skills'),
    'readiness_date': _t('Data:', 'Date:', 'skills'),
    'review_code': _t('kod', 'code', 'parsed'),
    'review_prototype': _t('prototyp', 'prototype', 'parsed'),
    'sketch': _t('szkic', 'sketch', 'parsed'),
    # Wartości segmentu `czeka:`/`waiting:` czytane przez dashboard (parser po stronie dashboard.py) i słowo zgody `POPRAW` (protokół wiadomości w skillu):
    'waiting_acceptance': _t('akceptacja prototypu', 'acceptance of prototype', 'skills'),
    'waiting_answer': _t('odpowiedź', 'answer', 'skills'),
    'fix_word': _t('POPRAW', 'FIX', 'skills'),
    # Słowo akceptacji prototypu w czacie sesji (`prototype accept --chat`): pierwszy wyraz linii i wyraz „wszystkie ekrany oferty”.
    'accept_word': _t('AKCEPTUJĘ', 'ACCEPT', 'parsed'),
    'accept_all': _t('wszystkie', 'all', 'parsed'),
}

# Pary sekcji kontroli gotowości (`readiness`): nagłówek pasuje do któregokolwiek członka pary.
READINESS_PAIRS: dict[str, tuple[str, str]] = {
    key: (TOKENS[key].pl, TOKENS[key].en)
    for key in ('goal', 'criteria', 'tests', 'knowledge', 'risks', 'contracts', 'migration')
}

# Płaska mapa polski -> angielski (wszystkie pozycje, także `written` i `skills`).
PL_TO_EN: dict[str, str] = {t.pl: t.en for t in TOKENS.values()}


# Tokeny formatu plików milestone'ów i planu wydań (`skillsync_workflow/milestones.py`). Osobna tabela, bo część polskich nazw ma tu
# inny odpowiednik niż w `TOKENS` (`Odbiór` to kolumna `Received`), a część nazw jest taka sama w obu językach (`Id`, `Status:`).
# Nazwy wspólne z `TOKENS` pochodzą z tamtej tabeli.
def _same(key: str, kind: str = 'parsed') -> Token:
    return Token(TOKENS[key].pl, TOKENS[key].en, kind)


MILESTONE_TOKENS: dict[str, Token] = {
    # linie nagłówka
    'status': _t('Status:', 'Status:', 'parsed'),
    'depends': _t('Zależy od:', 'Depends on:', 'parsed'),
    'releases': _t('Wydania:', 'Releases:', 'parsed'),
    'closure': _same('closure'),
    'source': _t('Źródło:', 'Source:', 'parsed'),
    'ticket': _t('Zgłoszenie:', 'Ticket:', 'parsed'),
    'estimate': _t('Szacunek:', 'Estimate:', 'parsed'),
    'date': _same('readiness_date'),
    # sekcje
    'section_goal': _same('goal'),
    'section_scope': _t('Zakres', 'Scope', 'parsed'),
    'section_out_of_scope': _t('Poza zakresem', 'Out of scope', 'parsed'),
    'section_closing_criteria': _t('Kryteria zamknięcia', 'Closing criteria', 'parsed'),
    'section_packages': _t('Paczki', 'Packages', 'parsed'),
    'section_trace': _t('Śledzenie wymagań', 'Requirements trace', 'parsed'),
    'section_gates': _t('Bramki właściciela', 'Owner gates', 'parsed'),
    'section_opinion': _t('Opinia', 'Opinion', 'parsed'),
    'section_decisions': _t('Dziennik decyzji', 'Decision log', 'parsed'),
    'section_run_rules': _t('Reguły przebiegu', 'Run rules', 'parsed'),
    'section_risks': _same('risks'),
    'section_result': _same('result'),
    # kolumny tabel (nazwa wspólna z linią nagłówka to ten sam wpis bez dwukropka: `depends`, `source`)
    'col_id': _t('Id', 'Id', 'parsed'),
    'col_package': _t('Paczka', 'Package', 'parsed'),
    'col_release': _t('Wydanie', 'Release', 'parsed'),
    'col_depends': _t('Zależy od', 'Depends on', 'parsed'),
    'col_files': _t('Obszar plików', 'File area', 'parsed'),
    'col_risk': _t('Ryzyko', 'Risk', 'parsed'),
    'col_spec_plan': _t('Spec / plan', 'Spec / plan', 'parsed'),
    'col_received': _t('Odbiór', 'Received', 'parsed'),
    'col_requirement': _t('Wymaganie', 'Requirement', 'parsed'),
    'col_criterion': _t('Kryterium', 'Criterion', 'parsed'),
    'col_evidence': _t('Test / dowód', 'Test / evidence', 'parsed'),
    'col_notes': _t('Uwagi', 'Notes', 'parsed'),
    'col_gate': _t('Bramka', 'Gate', 'parsed'),
    'col_before': _t('Przed', 'Before', 'parsed'),
    'col_result': _same('result'),
    'col_when': _t('Kiedy', 'When', 'parsed'),
    'col_question': _t('Pytanie', 'Question', 'parsed'),
    'col_choice': _t('Wybór (dosłownie)', 'Choice (verbatim)', 'parsed'),
    'col_source': _t('Źródło', 'Source', 'parsed'),
    # wartości i nagłówek wydania (`done` nie ma aliasu)
    'brief': _t('opis', 'brief', 'parsed'),
    'dropped': _t('porzucona', 'dropped', 'parsed'),
    'out_of_scope': _t('poza zakresem', 'out of scope', 'parsed'),
    'closing': _t('zamknięcie', 'closure', 'parsed'),
    'release': _t('Wydanie', 'Release', 'parsed'),
}

# Klucze sekcji milestone'a (bez przedrostka `section_`), w kolejności formatu.
MILESTONE_SECTIONS: tuple[str, ...] = tuple(key[len('section_'):] for key in MILESTONE_TOKENS if key.startswith('section_'))


def milestone_names(key: str) -> tuple[str, str]:
    """Zwraca (polski, angielski) tokenu formatu milestone'ów; KeyError dla nieznanego klucza."""
    tok = MILESTONE_TOKENS[key]
    return (tok.pl, tok.en)


def milestone_bare(key: str) -> tuple[str, str]:
    """Jak `milestone_names`, ale bez końcowego dwukropka."""
    return tuple(n[:-1] if n.endswith(':') else n for n in milestone_names(key))  # type: ignore[return-value]


def names(key: str) -> tuple[str, str]:
    """Zwraca (polski, angielski) dla klucza; KeyError dla nieznanego klucza."""
    tok = TOKENS[key]
    return (tok.pl, tok.en)


def alternation(*names_: str) -> str:
    """Nieprzechwytująca alternatywa `(?:a|b|...)`: elementy escapowane, unikalne, najdłuższy pierwszy."""
    if not names_:
        raise ValueError('alternation needs at least one name')
    unique = sorted(set(names_), key=lambda n: (-len(n), n))
    return '(?:' + '|'.join(re.escape(n) for n in unique) + ')'


def ci(pattern: str) -> str:
    """Opakowuje wzorzec w lokalną flagę ignorowania wielkości liter `(?i:...)`."""
    return '(?i:' + pattern + ')'


def token_alternation(key: str) -> str:
    """Alternatywa obu języków tokenu o danym kluczu."""
    return alternation(*names(key))


def bare_names(key: str) -> tuple[str, str]:
    """Nazwy (polska, angielska) bez końcowego dwukropka, np. `('Werdykt', 'Verdict')` dla `verdict`."""
    return tuple(n[:-1] if n.endswith(':') else n for n in names(key))  # type: ignore[return-value]


def bare_alternation(key: str, *extra: str, capture: bool = False) -> str:
    """Alternatywa nazw tokenu bez dwukropka (plus ewentualne `extra`); `capture=True` daje jedną grupę przechwytującą zamiast `(?:...)`."""
    alt = alternation(*bare_names(key), *extra)
    return '(' + alt[3:] if capture else alt


def _run_regex(name: str) -> re.Pattern[str]:
    # Gramatyka linii identyczna jak dawny `quality._PLAN_RUN`.
    return re.compile('^' + re.escape(name) + r'[ \t]*`?([^\s`]*)`?[ \t\r]*$', re.MULTILINE)


_SECTION_LINE = re.compile(r'^## ', re.MULTILINE)


class RunLine:
    """Linia przebiegu planu: polskie `Przebieg:` w całym tekście, angielskie `Run:` tylko w nagłówku; zawsze poza blokami kodu.

    Nagłówek to tekst przed pierwszą linią zaczynającą się od `## ` (brak takiej linii: cały tekst).
    Gdy pasują oba, wygrywa linia położona wcześniej. Zwracany jest prawdziwy `re.Match`.
    """

    def __init__(self) -> None:
        pl, en = names('run')
        self._pl = _run_regex(pl)
        self._en = _run_regex(en)

    def search(self, text: str) -> re.Match[str] | None:
        section = _SECTION_LINE.search(text)
        header_end = section.start() if section else len(text)
        masked = mask_fenced(text)   # długość bez zmian: pozycje dopasowania odnoszą się do `text`
        pl_match = self._pl.search(masked)
        en_match = self._en.search(masked, 0, header_end)
        if pl_match is None:
            return en_match
        if en_match is None:
            return pl_match
        return en_match if en_match.start() < pl_match.start() else pl_match


RUN_LINE = RunLine()


# Linia zamknięcia planu: `Zamknięcie: final <data UTC YYYY-MM-DD> <sha40>` (alias `Closure:`). W odróżnieniu od `Przebieg:` oba języki
# są czytane tylko w nagłówku (przed pierwszym `## `, w pierwszych `HEADER_LIMIT` znakach), żeby cytat w treści planu go nie zamykał.
HEADER_LIMIT = 4000
_CLOSURE_LINE = re.compile('^' + alternation(*names('closure'))
                           + r'[ \t]*final[ \t]+([0-9]{4}-[0-9]{2}-[0-9]{2})[ \t]+([0-9a-fA-F]{40})[ \t\r]*$', re.MULTILINE)
_CLOSURE_ANY = re.compile('^' + alternation(*names('closure')), re.MULTILINE)
# Wiersz, który zapis linii może zastąpić: sam token albo token z `final` i najwyżej dwoma polami; inna treść po tokenie to tekst autora planu.
_CLOSURE_REPLACEABLE = re.compile('^' + alternation(*names('closure')) + r'[ \t]*(?:final(?:[ \t]+[^ \t\r\n]+){0,2})?[ \t\r]*$')


def plan_header(text: str) -> str:
    """Nagłówek planu: pierwsze `HEADER_LIMIT` znaków (bez linii przeciętej limitem) do pierwszej linii zaczynającej się od `## `."""
    head = text[:HEADER_LIMIT]
    if text[HEADER_LIMIT:HEADER_LIMIT + 1] not in ('', '\r', '\n'):
        head = head[:head.rfind('\n') + 1]
    section = _SECTION_LINE.search(head)
    return head[:section.start()] if section else head


# Otwarcie bloku kodu: co najmniej trzy ` albo ~ (po ``` w tym samym wierszu nie może być kolejnego `).
_FENCE = re.compile(r'^[ \t]*(`{3,}(?=[^`]*$)|~{3,})')


def _scan_fences(lines: list[str]) -> tuple[set[int], int | None]:
    """(numery wierszy bloków kodu razem ze znacznikami, numer wiersza otwierającego blok bez zamknięcia albo None)."""
    opened, start, found = None, 0, set()
    for index, line in enumerate(lines):
        if opened is None:
            match = _FENCE.match(line.rstrip('\r\n'))
            if match:
                opened, start = match.group(1), index
                found.add(index)
        else:
            found.add(index)
            stripped = line.strip()
            if stripped.startswith(opened) and not stripped.strip(opened[0]):
                opened = None
    return found, None if opened is None else start


def fenced_lines(lines: list[str]) -> set[int]:
    """Numery wierszy bloków kodu (``` albo ~~~, razem ze znacznikami); niezamknięty blok trwa do końca listy."""
    return _scan_fences(lines)[0]


def unclosed_fence(text: str) -> bool:
    """Czy tekst ma blok kodu bez zamknięcia (brak pary, zamknięcie z dopiskiem albo krótszym znacznikiem): reszty tekstu nie da się
    wtedy ocenić, więc czytelnik, który nie może się pomylić, nie wyciąga z niej wniosków."""
    return _scan_fences(text.split('\n'))[1] is not None


def unclosed_fence_start(lines: list[str]) -> int | None:
    """Numer (od zera) wiersza, który otwiera blok kodu bez zamknięcia, albo None."""
    return _scan_fences(lines)[1]


def mask_fenced(text: str) -> str:
    """Tekst tej samej długości z wierszami bloków kodu zamienionymi na spacje: przykłady linii planu to treść autora."""
    if '```' not in text and '~~~' not in text:
        return text
    lines = text.split('\n')
    fenced = fenced_lines(lines)
    return '\n'.join(' ' * len(line) if index in fenced else line for index, line in enumerate(lines))


def closure_line(text: str) -> tuple[str, str] | None:
    """`(data, sha)` pierwszej poprawnej linii zamknięcia w nagłówku planu (poza blokami kodu) albo None."""
    match = _CLOSURE_LINE.search(mask_fenced(plan_header(text)))
    return (match.group(1), match.group(2)) if match else None


def closure_line_present(text: str) -> bool:
    """Czy nagłówek (poza blokami kodu) ma wiersz zaczynający się od tokenu zamknięcia (przy `closure_line` równym None: linia o złym kształcie)."""
    return _CLOSURE_ANY.search(mask_fenced(plan_header(text))) is not None


def closure_line_replaceable(line: str) -> bool:
    """Czy pojedynczy wiersz (bez końca linii) to linia zamknięcia, także pusta lub o złym kształcie (`final` i najwyżej dwa pola)."""
    return _CLOSURE_REPLACEABLE.match(line) is not None


# Linia porzucenia planu: `Porzucony: <data UTC YYYY-MM-DD>` (alias `Abandoned:`), czytana jak linia zamknięcia (nagłówek, poza blokami kodu).
_ABANDONED_LINE = re.compile('^' + alternation(*names('abandoned')) + r'[ \t]*([0-9]{4}-[0-9]{2}-[0-9]{2})[ \t\r]*$', re.MULTILINE)


def abandoned_line(text: str) -> str | None:
    """Data pierwszej poprawnej linii porzucenia w nagłówku planu (poza blokami kodu) albo None."""
    match = _ABANDONED_LINE.search(mask_fenced(plan_header(text)))
    return match.group(1) if match else None


def without_abandoned_lines(text: str) -> str:
    """Tekst planu bez poprawnych linii porzucenia w nagłówku (poza blokami kodu); reszta bez zmian co do znaku."""
    header = plan_header(text)
    lines = [line for line in re.split(r'(?<=\n)', header) if line]
    fenced = fenced_lines(lines)
    kept: list[str] = []
    for index, line in enumerate(lines):
        if index not in fenced and _ABANDONED_LINE.match(line.rstrip('\n')):
            if not line.endswith('\n') and kept:   # linia kończyła plik bez końca linii: poprzednia też go traci
                kept[-1] = kept[-1].rstrip('\r\n')
            continue
        kept.append(line)
    return ''.join(kept) + text[len(header):]


# Sekcja ryzyka: polskie słowo gdziekolwiek w tytule, angielskie tylko na jego początku (po numeracji i znacznikach).
_RISK_KEYS = ('contracts', 'migration', 'data')
_RISK_PL = re.compile(ci(r'\b' + alternation(*(TOKENS[k].pl for k in _RISK_KEYS)) + r'\b'))
_RISK_EN_PREFIX = re.compile(r'^[\s*_`]*(?:\d+(?:\.\d+)*[.)]?[\s*_`]*)?')
_RISK_EN = re.compile(ci(alternation(*(TOKENS[k].en for k in _RISK_KEYS)) + r'(?:[\s*_`]*(?:$|[:\-–—/,+&(])|\s+and\b)'))


def risk_section_title(title: str) -> bool:
    """Czy tytuł nagłówka nazywa sekcję ryzyka (Kontrakty/Migracja/Dane albo Contracts/Migration/Data na początku tytułu)."""
    if _RISK_PL.search(title):
        return True
    return _RISK_EN.match(title, _RISK_EN_PREFIX.match(title).end()) is not None


_ID = r'(?:[A-Za-z]+\d+(?:\.\d+)?\s+)?'
# Tytuł kroku akceptacyjnego (po opcjonalnym id kroku): `Odbiór` albo `Acceptance` jako cały tytuł lub przed `: – — - (`.
ACCEPTANCE_PATTERN = _ID + r'(?:Odbi[oó]r\b|Acceptance(?:[ \t\r]*$|[ \t]*[:–—(]|[ \t]+-))'
_ACCEPTANCE_TITLE = re.compile('^[ \\t]*' + ci(ACCEPTANCE_PATTERN))


def acceptance_title(title: str) -> bool:
    """Czy tytuł kroku planu to krok akceptacyjny (`Odbiór` albo `Acceptance`)."""
    return _ACCEPTANCE_TITLE.match(title) is not None


# Linia akceptacji prototypu w czacie sesji: `AKCEPTUJĘ <slug> v<N> <kod>-<znacznik> wszystkie|<ekrany>` albo
# `ACCEPT <slug> v<N> <kod>-<znacznik> all|<ekrany>`; kod = 8 znaków hex treści, znacznik = 6 znaków hex oferty (początek `offerId`).
# Przed porównaniem: NFC, obcięcie spacji z brzegów, kilka spacji jak jedna, bez rozróżniania wielkości liter; `AKCEPTUJE` bez ogonka też.
# Każda inna treść (kropka, drugi wiersz, tab lub inny biały znak, inne słowo, mieszanie języków, brak lub zły znacznik, ponad 500 znaków)
# nie jest zgodą: None.
ACCEPT_WORD_MAX = 500
_ACCEPT_BREAKS = frozenset('\n\r\x0b\x0c\x1c\x1d\x1e\x85\u2028\u2029')
_ACCEPT_SLUG = re.compile(r'[a-z0-9]+(?:-[a-z0-9]+)*')
_ACCEPT_ITERATION = re.compile(r'v([1-9][0-9]{0,8})')
_ACCEPT_CODE = re.compile(r'([0-9a-f]{8})-([0-9a-f]{6})')
ACCEPT_TAG_LENGTH = 6
_ACCEPT_SCREEN = re.compile(r'[A-Za-z][A-Za-z0-9_-]{0,63}')


def _accept_words() -> dict[str, str]:
    """`{wyraz małymi literami: język}` pierwszego wyrazu linii (polski także bez ogonka)."""
    pl, en = names('accept_word')
    words = {pl.lower(): 'pl', en.lower(): 'en'}
    words[unicodedata.normalize('NFC', pl.lower()).replace('ę', 'e')] = 'pl'
    return words


def parse_accept_word(text: object) -> dict | None:
    """`{language, slug, iteration, code, tag, all, screens}` linii akceptacji albo None, gdy to nie jest zgoda.

    `slug`, `code` i `tag` (znacznik oferty) małymi literami, `screens` w kolejności z linii (pisownia z linii), `all` dla `wszystkie`/`all` jako jedynego
    wyrazu po kodzie (w języku pierwszego wyrazu). Powtórzony ekran (bez rozróżniania wielkości liter) i pusta lista ekranów to None."""
    if not isinstance(text, str) or len(text) > ACCEPT_WORD_MAX:
        return None
    text = unicodedata.normalize('NFC', text)
    # wyrazy rozdziela tylko spacja (obcinana z brzegów); tab, inny biały znak i znak nowej linii = nie zgoda
    if len(text) > ACCEPT_WORD_MAX or any(char in _ACCEPT_BREAKS or (char != ' ' and char.isspace()) for char in text):
        return None
    parts = [part for part in text.strip(' ').split(' ') if part]
    if len(parts) < 5:
        return None
    language = _accept_words().get(parts[0].lower())
    slug, iteration, marked = parts[1].lower(), _ACCEPT_ITERATION.fullmatch(parts[2].lower()), _ACCEPT_CODE.fullmatch(parts[3].lower())
    if language is None or not _ACCEPT_SLUG.fullmatch(slug) or iteration is None or marked is None:
        return None
    rest = parts[4:]
    every = {word.lower() for word in names('accept_all')}
    own = names('accept_all')[0 if language == 'pl' else 1].lower()
    result = {'language': language, 'slug': slug, 'iteration': int(iteration.group(1)), 'code': marked.group(1), 'tag': marked.group(2),
              'all': False, 'screens': []}
    if len(rest) == 1 and rest[0].lower() == own:
        result['all'] = True
        return result
    seen = set()
    for screen in rest:
        key = screen.lower()
        if key in every or key in seen or not _ACCEPT_SCREEN.fullmatch(screen):
            return None
        seen.add(key)
    result['screens'] = rest
    return result


def accept_word_line(language: str, slug: str, iteration: int, code: str, tag: str, screens: list[str] | None) -> str:
    """Linia do wpisania w czacie w języku `language` (`pl`/`en`): `<kod>-<znacznik>`, `screens` None = wszystkie ekrany oferty."""
    index = 1 if language == 'en' else 0
    tail = names('accept_all')[index] if screens is None else ' '.join(screens)
    return f'{names("accept_word")[index]} {slug} v{iteration} {code}-{tag} {tail}'
