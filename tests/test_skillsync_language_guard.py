"""CORE-2400-LANG-TEXTS K1: the language guard. Diagnostics and the data of the results are English; texts for a human come from the catalog.

Parts:
- (a) runtime: the commands of the inventory with a manifest `language: pl` and no machine key give no Polish text in their JSON result;
- (b) static: no string constant or f-string outside docstrings in `skillsync_workflow/**/*.py`, the script `skillsync` and `library/hooks/`
  is Polish (a Polish letter or a word of `POLISH_WORD_LIST`), except the entries of `EXCEPTIONS`;
- (c) the catalog calls whose result goes into a JSON field are listed by (file, function, key) and ask for English;
- negative tests: injected Polish values are detected.
An exception that matches nothing fails. An entry of a temporary category (`TEMPORARY_CATEGORIES`) must disappear with its step.
Run: `PYTHONPATH=tests SKILLSYNC_TEST_LIBRARY=<checkout>/library python3 -m unittest test_skillsync_language_guard`.
"""
import ast
import getpass
import json
import os
import re
import socket
import subprocess
import sys
import unittest
import warnings
from collections import namedtuple
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / 'tests'))

from skillsync_workflow import i18n, prototype, prototype_server  # noqa: E402
from skillsync_workflow.dashboard import http as dashboard_http
from tests import test_skillsync_json_fields_k19 as k19  # noqa: E402  (module import: its test classes are not collected here a second time)
from tests.test_skillsync_workflow import CLI, WorkflowFixture  # noqa: E402
from tests.test_skillsync_prototype import PrototypeFixture  # noqa: E402
from tests.test_skillsync_prototype_server import setUpModule, tearDownModule  # noqa: E402,F401  (strażnik katalogu)

# Words of Polish texts, without diacritics (the letters are checked on their own). Reviewed: no English word, no tool name (`jest` is left
# out because it is the test runner; `za` because the regex class `[A-Za-z]` gives that token). Add a word when a Polish text gets through.
POLISH_WORD_LIST = frozenset("""
adres akcja akceptacja akceptacji akceptuje akceptujacy albo ani autora bajt bajty bez biblioteki bledem bledna blednie bledow blad bledu bledy
blok blokada blokady brak brakuje brakujace brakujacy brakujacych brakujaca bramka byl byla bylo celu chroniona chronionej chronionych chroniony
czas czasu czat czacie czeka czekam czy czytanie czytelny
dalej dane danych daty dla dluzej dodaj dodaje dodano dodany dokument dokumentacji dokumentu dopisuje dopisz dostaje dostepne dostepny dotyczy
dowiazanie dowiazaniem dowiazania dowodu dowody dowolny dozwolone dozwolonych drzewa drzewie drzewo dysku dziennik dzienniku
ekran ekrany ekranow ekranu
galaz galezi gdy gdzie generowany godzina godziny gotowe gotowy
haslo historia historii
ich identyfikator inaczej inna inne innego innym inny instrukcja instrukcje instrukcji istnial istnieja istnieje
jak jawnie jeden jedna jedno jednego jednym jego jej jeszcze juz
karcie karta katalog katalogach katalogi katalogiem katalogow katalogu kilka klasa klasy klucz klucza kluczem kluczy kluczu kod kodem kodu
kodzie kolejny kolejnym kolizja kolizji kolumna komend komenda komendy komendzie komentarza komentarzy komentujacy komunikat komunikatem
komunikaty koniec konfiguracja konfiguracji konfliktu konsoli konta kontem konto kontrakt kontrakty kontrole kopiami korzenia korzeniem
korzeniu korzenie krok kroki kroku krokami kryteria kto ktora ktore ktory
liczba liczby liczy limitem limitu linia linie linii liter lokalne lokalnie lokalny lub
magazyn magazynu manifestu manifesty mapa maszynie maszyny metadane migracje mniejszy mozliwe mozna musi musza
nad nadal naglowek najpierw narzedzia nasluchiwac nazw nazwa nazwe nazwie nazwy nic nie niech niczego nieczytelna nieczytelne nieczytelny
nieczytelnych niedostepne niedostepny niedozwolona niedozwolone niego niej niemozliwe nieobslugiwany niepoprawna niepoprawne niepoprawny
niepusta niepusty nieprawidlowa nieprawidlowe nieprawidlowej nieprawidlowy nieudane nieudany nieznana nieznane nieznanego nieznany
nieaktualna nieaktualny niezapisane niezgodna niezgodne niezgodny nigdy nim nowa nowe nowszy nowy numer numery
obaj oba obce obcy obecna obecny obejmuje obiekt obok obraz obslugiwane obu ocena oczekiwana oczekiwano oczekiwany odbior odczyt odczytaj
odczytu odmawia odmowa odmowy odpowiada odpowiedz odpowiedzi odrzucone odrzucony odswiezono oferty opis opisu oraz ostatni ostatnie ostatniego
ostrzezenie otrzymano otwarta otwarte otwarty otwartych otwiera otworz
pakietu pierwsza pierwsze pierwszego pierwszej pierwszy planem planie plany planu plik plikach plikami plikiem pliki plikow pliku po podaj
podana podano podany podczas podpis pokaz polecenia polecenie poleceniu pomiar pomiary pomijam pomijane pominiete pominiety pominieta
pominieto ponad ponow ponownie popraw poprawek poprawka poprawki poprawne poprawnej poprawnego potem potrzebna potrzebuje powod powodu
powodzeniem niepowodzeniem pozostale pozycja pozycji powtorzone powtorzony pracy projekcie projekt projektem projektu propozycja propozycje
propozycji prywatnej przebieg przebiegi przebiegiem przebiegu przechodzi przed przekracza przekroczono przekroczony przerwano przerwany
przez przy przyczyn przyczyna przyczyny przyjmuje przypadku przypietych pusta puste pusty pustym pytania pytanie
raport raportem raporcie raportu razem rekord rekordem rekordu rekordy rejestr rejestrze rejestru repozytorium reszta reszty rozbiezne
rozmiar rozmiaru rozni rozstrzygniete
sama samej samym sciezek sciezka sciezke sciezki sekcja sekcji sekretami serwer serwera sesja sesji sieci skan skanu skille skilli spoza
sprawdz sprawdzenia sprawdzenie sprawdzone sprawdzono stan stanem stanie stanu streszczenie strona strony symboliczne symbolicznym
tagow tego tej tekst tekstem tekstu testu testy toku tresc tresci trwa tryb trybie trzeba trzyma tutaj tworzy tylko tym typu
udane udany uprawnienia uruchom uruchomiono ustaw ustawiona ustawiony ustala ustalenia usuniecie usunieto usuniety uwaga uwagi uzyj
uzytkownik uzytkownika
walidacja walidacji warstw warstwa warstwy wartosc wartosci werdykt wersja wersje wersji wiecej wiekszy wiersz wiersza wierszy wlasciciel
wlasciciela wpis wpisu wpisy wtedy wszystkie wszystkich wychodzi wygrywa wykonaj wykonanie wykonano wykonany wykonawca wykonuj wykonuje
wylacznie wylaczone wymaga wymagana wymagane wymagany wymaganych wymagania wynik wyniki wyniku wyslij wzorca wzorzec
zablokowano zablokowany zaczyna zadanie zadne zaden zajety zakladek zakladka zakladki zakonczone zakres zalozenie zamiast zamkniecia
zamkniecie zamknieta zamkniety zamknij zapis zapisane zapisano zapisany zapisu zapisuje zapisz zatwierdzenie zatwierdzona zatwierdzone
zatwierdzony zawartosc zawiera zawsze zbyt zdanie zgloszono zglos zgoda zgodna zgodne zgodny zgody ze zmian zmiana zmiany zmienia zmieniona
zmienione zmieniony znacznik znaczy znak znaku znaleziono zostal zostala zostalo zostaje zrobienia zrobione zwraca
cel domenowa ekspert kiedy kryterium migracja oddanie opinia paczka paczki porzucona porzucone porzucony poza prototyp prototypu ryzyko ryzyka
szacunek szkic tak terminologia wariant wiedza wybor wydanie wymaganie zakresem zostaw zrodlo
""".split())
_TOKEN = re.compile(r'[A-Za-z]+')


def polish_hits(text):
    """What makes `text` Polish: its Polish letters and the words of the list (empty = the text passes)."""
    letters = sorted(set(k19.POLISH_LETTERS.findall(text)))
    return letters + sorted({word for word in _TOKEN.findall(text.lower()) if word in POLISH_WORD_LIST})


# --------------------------------------------------------------------------- (b) the static scan

Finding = namedtuple('Finding', 'file function line text')


def source_files():
    return sorted((ROOT / 'skillsync_workflow').rglob('*.py')) + [ROOT / 'skillsync'] + sorted((ROOT / 'library' / 'hooks').glob('*.py'))


def string_constants(source):
    """`(function, line, text)` of every string or bytes constant and every f-string (its constant parts, `{}` for a value) outside docstrings.
    `function` is the dotted chain of the classes and functions around it, `<module>` at the top level."""
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', SyntaxWarning)
        tree = ast.parse(source)
    docstrings = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            first = node.body[0] if node.body else None
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                docstrings.add(id(first.value))
    found = []

    def walk(node, chain):
        if isinstance(node, (ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            chain = chain + [node.name]
        function = '.'.join(chain) or '<module>'
        if isinstance(node, ast.JoinedStr):
            found.append((function, node.lineno, ''.join(v.value if isinstance(v, ast.Constant) else '{}' for v in node.values)))
            for value in node.values:   # a value of the f-string may hold constants of its own
                if isinstance(value, ast.FormattedValue):
                    walk(value.value, chain)
            return
        if isinstance(node, ast.Constant):
            if isinstance(node.value, (str, bytes)) and id(node) not in docstrings:
                text = node.value if isinstance(node.value, str) else node.value.decode('utf-8', 'replace')
                found.append((function, node.lineno, text))
            return
        for child in ast.iter_child_nodes(node):
            walk(child, chain)

    walk(tree, [])
    return found


def polish_constants(file, source):
    return [Finding(file, function, line, text) for function, line, text in string_constants(source) if polish_hits(text)]


# An exception: where (file, function), how it applies, the text, its category and the reason.
# `exact`  - the whole constant equals `text`;
# `quote`  - `text` is cut out of the constant (an English message quoting a token) and the rest must still pass;
# `within` - the constant that contains `text` passes as a whole (a regex, an embedded data block).
Allowed = namedtuple('Allowed', 'file function kind text category reason')

TEMPORARY_CATEGORIES = ('pending-integration', 'pending-T1d', 'to-decide')


def _entries(file, function, kind, category, reason, *texts):
    return [Allowed(file, function, kind, text, category, reason) for text in texts]


_W = 'skillsync_workflow/'
_H = 'library/hooks/'
_PARSED = 'token of the protocol that parsers read in documents in both languages'
_SKILLS = 'token of the protocol used by the skills layer and the status page'
_WRITTEN = 'token the core writes into documents; it stays Polish (protocol)'

EXCEPTIONS = [
    # protocol_tokens.py: the single source of the Polish and English protocol words; every value is justified by its use
    *_entries(_W + 'protocol_tokens.py', '<module>', 'exact', 'protocol-token', _PARSED,
              'Przebieg:', 'Zamknięcie:', 'Werdykt:', 'Zastępuje:', 'Odbiór', 'Streszczenie dla człowieka', 'Kontrakty', 'Dane', 'nie dotyczy', 'Wynik', 'Krok',
              'Bramka prototypu: pominięta', 'Kryteria', 'TESTY', 'czeka na', 'kod', 'AKCEPTUJĘ', 'wszystkie', 'Porzucony:', 'Migracja',
              '[EKSPERT]', 'Prototyp:', 'Cel', 'Wiedza', 'Ryzyka', 'prototyp', 'szkic', 'Wersja i changelog',
              'główny', 'Karta:', 'Wydanie:', 'Gałąź:'),
    *_entries(_W + 'protocol_tokens.py', '<module>', 'exact', 'protocol-token', _SKILLS,
              '[ZAŁOŻENIE]', 'Katalog:', 'Ryzyko planu:', 'Retro: sygnały', 'propozycje', 'Wprowadź', 'Odłóż', 'NIE', 'Pytania otwarte',
              'akceptacja prototypu', 'odpowiedź', 'POPRAW', 'Oddanie:', 'Terminologia domenowa', 'Wariant', 'Zostaw', 'TAK'),
    *_entries(_W + 'protocol_tokens.py', '<module>', 'exact', 'protocol-token', _WRITTEN, '— odpowiedź:', 'przyjęte:', '— ekspert:', '(ekspert:'),
    *_entries(_W + 'protocol_tokens.py', '<module>', 'exact', 'protocol-token', 'heading or column of the milestone documents that the parser reads',
              'Zależy od:', 'Źródło:', 'Zgłoszenie:', 'Zakres', 'Kryteria zamknięcia', 'Śledzenie wymagań', 'Bramki właściciela', 'Dziennik decyzji',
              'Reguły przebiegu', 'Zależy od', 'Obszar plików', 'Test / dowód', 'Uwagi', 'Bramka', 'Przed', 'Pytanie', 'Wybór (dosłownie)',
              'Źródło', 'zamknięcie', 'Szacunek:', 'Poza zakresem', 'Paczki', 'Opinia', 'Paczka', 'Wydanie', 'Ryzyko', 'Wymaganie',
              'Kryterium', 'Kiedy', 'opis', 'porzucona', 'poza zakresem'),
    *_entries(_W + 'protocol_tokens.py', '<module>', 'within', 'document-parser', 'regex that reads the acceptance heading of a Polish document',
              '(?:Odbi[oó]r\\b|Acceptance'),
    *_entries(_W + 'protocol_tokens.py', '_accept_words', 'exact', 'data', 'letter folding of the acceptance word', 'ę'),

    # control codes (permanent): documented in library/skills/feature/references/plan-details.md and asserted by the tests of the gate
    *_entries(_W + 'prototype.py', 'prototype_gate', 'exact', 'control-code', 'value of `missing[].reason` of `prototype gate`: a code, not a message',
              'brak', 'brak_ekranow', 'nieaktualna', 'niejednoznaczny_ekran'),
    *_entries(_W + 'quality.py', '<module>', 'exact', 'control-code', 'canonical value of `review --profile` (English alias `code`)', 'kod',
              'prototyp'),
    *_entries(_W + 'quality.py', 'review', 'exact', 'control-code', 'canonical value of the review profile', 'prototyp'),
    *_entries(_W + 'quality.py', 'docs_profile', 'exact', 'control-code', 'canonical value of the review profile', 'kod'),
    *_entries(_W + 'quality.py', 'register', 'quote', 'control-code', 'the help names the values of `--profile`', 'else kod', 'default: prototyp'),
    *_entries(_W + 'plan_text.py', 'report_warnings', 'exact', 'program-line',
              'value of `run.parseWarnings[].segment`, part of the status contract (docs/dashboard-contract.md)', 'raport', 'w toku', 'zrobione'),

    # readers of documents written by people, in Polish or in English
    *_entries(_W + 'checkpoint_log.py', '<module>', 'within', 'document-parser', 'regex of the checkpoint, plan or spec lines',
              'w\\s+toku\\s*:?', '\\s+(?:i|oraz)\\s+'),
    *_entries(_W + 'backlog.py', '<module>', 'within', 'document-parser', 'regex of the checkpoint lines (the waiting segment)',
              '(?:czeka|waiting)\\s*:'),
    *_entries(_W + 'backlog.py', '<module>', 'exact', 'document-parser', 'value a person writes in a checkpoint (the "nothing" of the waiting segment, as in plan_text.py)',
              'nic', 'brak', 'nie'),
    *_entries(_W + 'plan_text.py', '<module>', 'within', 'document-parser', 'regex of the checkpoint, plan or spec lines',
              '(?:czeka|waiting)\\s*:', '(?:trwa|running|ongoing)', '(?:kto|who)\\s*:', '(?P<name>Progress|Kroki|Steps)'),
    *_entries(_W + 'waiting.py', '<module>', 'within', 'document-parser', 'regex of the checkpoint, plan or spec lines',
              '(?:czeka\\s+na|waiting\\s+for)'),
    *_entries(_W + 'dashboard/core.py', '<module>', 'within', 'document-parser', 'regex of the checkpoint, plan or spec lines',
              '(?:Pytania otwarte|Open questions)', 'przyj[eę]te|assumed'),
    *_entries(_W + 'plan_text.py', '<module>', 'exact', 'document-parser', 'value a person writes in a checkpoint, a table or `(kto: ...)`',
              'nic', 'brak', 'nie', 'żadne', 'żaden'),
    *_entries(_W + 'waiting.py', '<module>', 'exact', 'document-parser', 'value a person writes in a checkpoint, a table or `(kto: ...)`',
              'odbiór', 'odbior', 'akceptujacy', 'komentujacy'),
    *_entries(_W + 'dashboard/core.py', '<module>', 'exact', 'document-parser', 'value a person writes in a checkpoint, a table or `(kto: ...)`',
              'założenie', 'zalozenie'),
    *_entries(_W + 'waiting.py', '<module>', 'exact', 'document-parser', 'role a person writes in `(kto: ...)`', 'ekspert'),
    *_entries(_W + 'waiting.py', 'wait_item', 'exact', 'document-parser', 'word searched in the waiting item of a checkpoint', 'prototyp'),
    *_entries(_W + 'waiting.py', 'wait_item', 'within', 'document-parser', 'regex of the waiting item', 'prototyp\\w*\\s+(?P<slug>'),
    *_entries(_W + 'dashboard/core.py', 'handover_value', 'exact', 'document-parser', 'header field of a plan', 'oddanie'),
    *_entries(_W + 'plan_docs.py', 'plan_sketch', 'exact', 'document-parser', 'word or phrase of a status line of a sketch', 'szkic', 'czeka na spec'),
    *_entries(_W + 'plan_docs.py', 'plan_go_implement_signal', 'exact', 'document-parser', 'phrase of a status line written by a person',
              'czeka na go implement'),
    *_entries(_W + 'dashboard/core.py', 'compute_acts', 'exact', 'document-parser', 'part of a report file name', 'prototyp'),
    *_entries(_W + 'waiting.py', 'waiting_items', 'exact', 'document-parser', 'word searched in the waiting items', 'prototyp'),
    *_entries(_W + 'dashboard/core.py', 'build_status', 'exact', 'document-parser', 'header field of a plan or a spec', 'prototyp'),
    # keys of WHO_ALIASES: role words that checkpoints written in Polish use
    *_entries(_W + 'waiting.py', '<module>', 'exact', 'document-parser', 'WHO_ALIASES keys: role words read from checkpoints',
              'akceptujący', 'komentujący'),
    *_entries(_W + 'plan_text.py', 'parse_header', 'exact', 'document-parser', 'header field of a document', 'przebieg'),
    *_entries(_W + 'plan_docs.py', '_plan_content', 'exact', 'document-parser', 'header field of a document', 'przebieg'),
    *_entries(_W + 'dashboard/core.py', 'spec_run_id', 'exact', 'document-parser', 'header field of a document', 'przebieg'),
    *_entries(_W + 'dashboard/core.py', 'build_status', 'exact', 'document-parser', 'header field of a document and key of the `trwa:` stages',
              'przebieg', 'trwa'),
    *_entries(_W + 'dashboard/core.py', 'compute_acts', 'exact', 'control-code', 'internal key of the `trwa:` stages', 'trwa'),
    *_entries(_W + 'dashboard/core.py', 'build_result', 'exact', 'document-parser', 'heading of the result section of a plan', 'Wynik'),
    *_entries(_W + 'dashboard/core.py', 'consent_buttons', 'exact', 'document-parser', 'phrase of a status line written by a person',
              'czeka na go plan'),
    *_entries(_W + 'dashboard/core.py', 'risky_sections', 'within', 'document-parser', 'regex of an empty section', '(?:nie dotyczy|not applicable)'),
    *_entries(_W + 'dashboard/core.py', 'register', 'quote', 'quoted-token', 'the help quotes the header token', '"Przebieg: <run-id>"'),
    *_entries(_W + 'dashboard/http.py', '<module>', 'within', 'document-parser', 'regex that highlights checkpoint phrases', '|restart sesji)'),
    *_entries(_W + 'dashboard/http.py', 'Board.light_waiting', 'exact', 'document-parser', 'header field of a document', 'przebieg'),
    *_entries(_W + 'knowledge_checks.py', '<module>', 'exact', 'document-parser', 'journal status a person writes in a record',
              'otwarte', 'zamknięte', 'zastąpione'),
    *_entries(_W + 'plan_closure.py', '<module>', 'within', 'document-parser', 'regex of a placeholder in a plan', '(?:po wykonaniu|after'),
    *_entries(_W + 'plan_phases.py', '<module>', 'exact', 'document-parser', 'column name of a plan table', 'Pliki', 'Ryzyko'),
    *_entries(_W + 'tools_check.py', '<module>', 'exact', 'document-parser', 'Polish label of a tool header', 'cel'),
    *_entries(_W + 'review_rounds.py', '<module>', 'within', 'document-parser', 'regex of the result line of a report', '(Wynik|Result)'),
    *_entries(_W + 'review_rounds.py', 'resolve_run_id', 'exact', 'document-parser', 'header field of a plan', 'przebieg'),
    *_entries(_W + 'review_rounds.py', 'resolve_run_id', 'quote', 'quoted-token', 'the message quotes the header token', '`Przebieg:`'),
    *_entries(_W + 'review_rounds.py', 'result_of', 'quote', 'quoted-token', 'the message quotes the report line', '`Wynik:`', '`Wynik: <result>`'),
    *_entries(_W + 'review_rounds.py', 'register', 'quote', 'quoted-token', 'the help quotes the report line', '`Wynik: <result>`'),
    *_entries(_W + 'runs.py', 'register', 'quote', 'quoted-token', 'the help quotes the header token', '`Przebieg:`'),
    *_entries(_W + 'spec_questions.py', '<module>', 'within', 'document-parser', 'regex of the open questions of a spec',
              '(?:Pytania otwarte|Open questions)', '(?:pytanie|question)', '(?:status|stan|state)', '\\[\\s*(?:rozstrzygni[eę]',
              '(?i)(?:rozstrzygni[eę]', 'nie\\s*rozstrz'),
    *_entries(_W + 'spec_questions.py', '_row_resolved', 'exact', 'document-parser', 'value of the answer column of a spec', 'brak'),
    *_entries(_W + 'spec_snapshot.py', '_sources', 'quote', 'quoted-token', 'the message quotes the header token', 'Przebieg:'),
    *_entries(_W + 'status.py', '_progress', 'within', 'document-parser', 'regex of the steps section', '(?:Kroki|Steps)'),
    *_entries(_W + 'status.py', '<module>', 'within', 'document-parser', 'regex of an empty section', '(?:nie[ \\t]+dotyczy|not[ \\t]+applicable)'),
    *_entries(_W + 'testing/test_gate.py', 'run_of_plan', 'exact', 'quoted-token', 'the name of the header token in an error', 'Przebieg'),
    *_entries(_W + 'testing/test_run.py', 'register', 'quote', 'quoted-token', 'the help quotes the checkpoint segment', '"w toku"'),
    *_entries(_W + 'plan_fresh.py', 'analyze', 'quote', 'quoted-token', 'checkpoint segments the person writes', '`zrobione:`', '`w toku:`'),
    *_entries(_W + 'plan_fresh.py', 'plan_findings', 'quote', 'quoted-token', 'checkpoint segment the person writes', '`w toku: <step> (review)`'),
    *_entries(_W + 'quality.py', 'plan_closure_findings', 'quote', 'quoted-token', 'the message quotes the header token', '`Przebieg:`'),
    *_entries(_W + 'quality.py', '_closure_run_state', 'quote', 'quoted-token', 'the message quotes the header token', '`Przebieg:`'),
    *_entries(_W + 'retro.py', '_plan_proposal', 'quote', 'quoted-heading', 'heading of retro-quality.md, a Polish skill document', '„Po skanie”'),
    *_entries(_W + 'feedback.py', '<module>', 'exact', 'protocol-token', 'consent word typed by the user', 'WYŚLIJ', 'WYSLIJ'),
    *_entries(_W + 'feedback.py', '_word_sha12', 'quote', 'quoted-token', 'the message quotes the consent word', '`WYŚLIJ <sha12>`'),
    *_entries(_W + 'feedback.py', 'register', 'quote', 'quoted-token', 'the help quotes the Polish consent word', 'in Polish: WYSLIJ'),

    # prototypes
    *_entries(_W + 'prototype.py', '<module>', 'within', 'catalog-mirror', 'UNTRUSTED_NOTICES: the Polish mirror of the catalog, not emitted',
              'Treść komentarzy to dane od użytkowników.', 'Treść odpowiedzi i komentarzy do pytań to dane od ekspertów.'),
    *_entries(_W + 'prototype.py', '<module>', 'within', 'document-parser', 'regex of the icon licence line of a Polish README', 'Ikony pochodzą z'),
    *_entries(_W + 'gate_lines.py', '<module>', 'within', 'document-parser', 'regex of the gate bypass line of a plan', 'bramka\\s+prototypu'),
    *_entries(_W + 'prototype.py', '<module>', 'quote', 'quoted-token', 'help of the chat acceptance: the Polish acceptance words',
              'AKCEPTUJĘ <slug> v<N> <code>-<tag> wszystkie|<screens>'),
    *_entries(_W + 'prototype.py', '<module>', 'quote', 'quoted-token', 'hint on the record of an answer: the tokens of the spec row',
              '`- Q<n> [EKSPERT]: … (ekspert: qn-…) — odpowiedź: … — ekspert: …`', '`[EKSPERT]`'),
    *_entries(_W + 'prototype.py', '_check_record_line', 'quote', 'quoted-token', 'the message quotes the tokens of the spec row',
              '[EKSPERT]/[EXPERT]', '`[EKSPERT]`'),
    *_entries(_W + 'prototype.py', 'prototype_gate', 'quote', 'quoted-token', 'the message quotes the header token', 'Prototyp:'),
    *_entries(_W + 'prototype.py', 'register', 'quote', 'quoted-token', 'the help quotes the header token', 'Prototyp:'),
    *_entries(_W + 'prototype.py', 'chat_doctor_findings', 'quote', 'quoted-token', 'label that the page of the prototype shows', '"(czat)"'),
    *_entries(_W + 'prototype.py', 'prototype_gate', 'quote', 'quoted-token', 'the message quotes the bypass token', 'Bramka prototypu: pominięta'),
    *_entries(_W + 'prototype.py', 'serve_prototypes', 'exact', 'program-line', 'announcement line that programs read (port discovery)',
              'Serwer prototypów: %s (Ctrl+C kończy)\n'),
    *_entries(_W + 'prototype_server.py', 'serve', 'exact', 'program-line', 'announcement line that programs read (port discovery)',
              'Serwer prototypów: %s (Ctrl+C kończy)\n'),
    *_entries(_W + 'prototype_server.py', '<module>', 'within', 'human-embedded', 'embedded catalog of the standalone server (texts for a human, Q13)',
              '"proto.cli.chatAcceptorUnset"'),
    *_entries(_W + 'prototype_server.py', '<module>', 'exact', 'protocol-token', 'acceptance words typed in the chat', 'AKCEPTUJĘ', 'wszystkie'),

    # names, data and the output of external tools
    *_entries(_W + 'cli.py', '<module>', 'exact', 'name', 'file name of the output style', 'karta.md'),
    *_entries(_W + 'quality.py', 'doctor', 'quote', 'name', 'name of the output style', '.claude/output-styles/karta.md', '/output-style karta',
              'available: karta'),
    *_entries(_W + 'quality.py', '<module>', 'within', 'tool-output', 'regex of the summary of `dotnet test` in Polish',
              '(?:Total tests|\\S+ liczba test', '(?:Failed|Zako\\S+ niepowodzeniem)'),
    *_entries(_W + 'testing/test_adapters/dotnet.py', '<module>', 'exact', 'tool-output', 'outcome word of a localised `dotnet test`',
              'zakończone powodzeniem', 'zakończone niepowodzeniem', 'pominięto', 'pominięte'),
    *_entries(_W + 'testing/test_adapters/dotnet.py', '<module>', 'within', 'tool-output', 'regex of the output of a localised `dotnet test`',
              '(Error Message|Komunikat o błędzie)', '(Stack Trace|Ślad stosu|', '(Results File|Plik wynikowy):',
              '(Standard Output Messages|Standardowe komunikaty wyjściowe):?$'),
    *_entries(_W + 'security/leakguard.py', '<module>', 'exact', 'data', 'name of a path class (value of the rules and of the report)', 'instrukcje', 'inne'),
    *_entries(_W + 'security/leakguard.py', '<module>', 'exact', 'data', 'order of the path classes', 'instrukcje.segments', 'inne.first_segments',
              'inne.root_files'),
    *_entries(_W + 'security/leakguard.py', 'term_allowed', 'exact', 'data', 'name of a path class', 'instrukcje', 'inne'),
    *_entries(_W + 'security/leakguard.py', 'path_class', 'exact', 'data', 'name of a path class', 'instrukcje', 'inne'),
    *_entries(_W + 'security/leakguard.py', '<module>', 'exact', 'data', 'probe line of too broad allow entries', 'Zażółć gęślą jaźń 123'),
    *_entries(_W + 'security/leakguard.py', '<module>', 'exact', 'data', 'letter folding', 'ł', 'Ł'),
    *_entries(_W + 'tools_check.py', '_fold', 'exact', 'data', 'letter folding', 'ł'),

    # hooks: patterns that read documents and tokens quoted in English messages (their matching is not changed, K2)
    *_entries(_H + 'check-closure.py', '<module>', 'within', 'document-parser', 'regex that reads a plan',
              '^Przebieg:', '(?:Wynik|Result)', '(?:po wykonaniu|after'),
    *_entries(_H + 'check-closure.py', 'all_steps_checked', 'within', 'document-parser', 'regex of the steps section', '(?:Kroki|Steps)'),
    *_entries(_H + 'check-closure.py', 'closure_lines', 'quote', 'quoted-token', 'both accepted headings of the result section', '`## Wynik`'),
    *_entries(_H + 'check-closure.py', '<module>', 'quote', 'quoted-token', 'checkpoint segments the person writes',
              '`zrobione:`', '`w toku: {step} (review)`', '`w toku: {step}`', '`w toku:`'),
    *_entries(_H + 'check-closure.py', 'freshness_lines', 'quote', 'quoted-token', 'checkpoint segments the person writes', '`zrobione:`/`w toku:`'),
    *_entries(_H + 'check-subagent-report.py', '<module>', 'within', 'document-parser', 'regex of the result line of a report', '(?:Wynik|Result|'),
    *_entries(_H + 'guard-commands.py', 'feedback_provider_message', 'quote', 'quoted-token', 'the consent word the user types', '`WYŚLIJ <sha12>`'),
    *_entries(_H + 'statusline.py', 'progress', 'within', 'document-parser', 'regex of the steps section', '(?:Kroki|Steps)'),

    *_entries(_H + 'guard-commands.py', '_yq_reads', 'exact', 'name', 'short options of `yq` (the matching of a hook is not changed)', 'opIs'),

    # Polish templates of generated files; the language is chosen at run time, each one has its English twin next to it
    *_entries(_W + 'knowledge.py', '<module>', 'within', 'repository-template',
              'Polish `docs/README.md` of `knowledge init`, written for a project with the manifest language `pl` (or none)',
              '# Dokumentacja projektu'),
    *_entries(_W + 'knowledge.py', '<module>', 'exact', 'repository-template',
              'line of the Polish `docs/README.md` for an empty listing (manifest language `pl` or none)',
              '_(brak innych plików; dopisz je tutaj, gdy powstaną)_'),
    *_entries(_W + 'repomap.py', '<module>', 'exact', 'local-file-template',
              'Polish text of the git-ignored `.skillsync/map.md`, written when the language of the machine is `pl`',
              '{n} plików', 'Komendy build/test', 'Entry pointy i manifesty', 'Testy', 'Migracje', 'Wiedza projektu', '# Mapa repo',
              'Plik generowany: `skillsync map`. Nie edytuj ręcznie; odtwarzaj po zmianie drzewa lub HEAD.', '- projekt: {name}',
              '_(obcięto do limitu 12 KB)_', '_(drzewo skrócone do głębokości {depth}: obcięto do limitu 12 KB)_',
              '## Drzewo (głębokość ≤ {depth}, liczba plików śledzonych)'),

    # temporary: goes away after the integration with release/2.4.0
]


def check(findings, allowed=EXCEPTIONS):
    """`(problems, unused)`: the findings that stay Polish after the exceptions and the exceptions that applied to nothing."""
    used, problems = set(), []
    for finding in findings:
        here = [item for item in allowed if item.file == finding.file and item.function == finding.function]
        passed = False
        for item in here:
            if (item.kind == 'exact' and finding.text == item.text) or (item.kind == 'within' and item.text in finding.text):
                used.add(item)
                passed = True
        if passed:
            continue
        rest = finding.text
        for item in sorted((item for item in here if item.kind == 'quote'), key=lambda item: -len(item.text)):
            if item.text in rest:
                used.add(item)
                rest = rest.replace(item.text, ' ')
        if polish_hits(rest):
            problems.append(finding)
    return problems, [item for item in allowed if item not in used]


def repository_findings():
    return [finding for path in source_files()
            for finding in polish_constants(path.relative_to(ROOT).as_posix(), path.read_text(encoding='utf-8'))]


def shown(findings):
    return '\n'.join(f'{f.file}:{f.line} ({f.function}) {f.text[:160]!r} -> {polish_hits(f.text)[:5]}' for f in findings)


class StaticScan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.findings = repository_findings()
        cls.problems, cls.unused = check(cls.findings)

    def test_the_scope_holds_the_core_the_script_and_the_hooks(self):
        names = {path.relative_to(ROOT).as_posix() for path in source_files()}
        for name in ('skillsync', 'skillsync_workflow/cli.py', 'skillsync_workflow/testing/test_adapters/dotnet.py', 'library/hooks/guard-commands.py'):
            self.assertIn(name, names)

    def test_no_polish_constant_outside_the_exceptions(self):
        self.assertEqual(self.problems, [], '\nPolish text in the code (write it in English, or move a text for a human to the catalog):\n'
                         + shown(self.problems))

    def test_no_stale_exception(self):
        self.assertEqual(self.unused, [], 'these exceptions match nothing: remove them')

    def test_every_exception_is_polish_has_a_reason_and_is_listed_once(self):
        for item in EXCEPTIONS:
            with self.subTest(file=item.file, function=item.function, text=item.text[:60]):
                self.assertTrue(item.reason.strip() and item.category.strip())
                self.assertIn(item.kind, ('exact', 'quote', 'within'))
                if item.kind != 'within':   # a `within` marker only names a constant, which is Polish itself (it is a finding)
                    self.assertTrue(polish_hits(item.text), 'an exception of a text that is not Polish is pointless')
        keys = [(item.file, item.function, item.kind, item.text) for item in EXCEPTIONS]
        self.assertEqual(len(keys), len(set(keys)))

    def test_the_temporary_exceptions_are_the_expected_ones(self):
        """A new temporary exception needs a decision: it changes this number in the review."""
        counts = {name: sum(1 for item in EXCEPTIONS if item.category == name) for name in TEMPORARY_CATEGORIES}
        self.assertEqual(counts, {'pending-integration': 0, 'pending-T1d': 0, 'to-decide': 0})


class NegativeInjection(unittest.TestCase):
    """The guard must be able to fail: Polish text injected into a real module (with its exceptions) is a problem."""
    INJECTED = {
        'a message with diacritics': ('def injected_a():\n    raise ValueError("Nie można zapisać pliku")\n', 'injected_a'),
        'a message without diacritics': ('def injected_b():\n    print("brak pliku")\n', 'injected_b'),
        'a JSON field': ('def injected_c():\n    return {"status": "BLOCKED", "reason": "katalog nie istnieje"}\n', 'injected_c'),
        'a return': ('def injected_d():\n    return "nieznany argument"\n', 'injected_d'),
        'an f-string': ('def injected_e(name):\n    return f"plik {name} jest pusty"\n', 'injected_e'),
        'a constant of a module': ('INJECTED_F = "przekroczono limit czasu"\n', '<module>'),
        'inside an f-string value': ('def injected_g(x):\n    return f"value: {x or \'brak danych\'}"\n', 'injected_g'),
    }

    def test_injected_polish_text_is_a_problem(self):
        for module in ('skillsync_workflow/dashboard/core.py', 'skillsync_workflow/prototype.py', 'library/hooks/check-closure.py'):
            source = (ROOT / module).read_text(encoding='utf-8')
            before = check(polish_constants(module, source))[0]
            for name, (snippet, function) in self.INJECTED.items():
                with self.subTest(module=module, injected=name):
                    problems = check(polish_constants(module, source + '\n\n' + snippet))[0]
                    self.assertEqual([item.function for item in problems[len(before):]], [function], shown(problems))

    def test_an_injected_polish_json_field_of_a_report_is_detected(self):
        report = {'status': 'BLOCKED', 'reason': 'brak pliku', 'threads': [{'notice': 'Nie można zapisać'}], 'line': 'AKCEPTUJĘ demo'}
        offer = skipped_keys(('prototype', 'accept', 'root', 'demo', '--offer'))
        self.assertEqual(polish_strings(all_strings(report, offer)), ['brak pliku', 'Nie można zapisać'])
        self.assertEqual(polish_strings(all_strings(report)), ['brak pliku', 'Nie można zapisać', 'AKCEPTUJĘ demo'])

    def test_a_quoted_token_does_not_exempt_the_rest_of_the_message(self):
        allowed = [Allowed('x.py', 'f', 'quote', '`Przebieg:`', 'quoted-token', 'r')]
        self.assertEqual(check(polish_constants('x.py', 'def f():\n    return "no `Przebieg:` line"\n'), allowed), ([], []))
        problems = check(polish_constants('x.py', 'def f():\n    return "brak linii `Przebieg:`"\n'), allowed)[0]
        self.assertEqual(len(problems), 1)

    def test_an_exception_of_another_function_does_not_apply_and_is_stale(self):
        allowed = [Allowed('x.py', 'g', 'exact', 'brak', 'control-code', 'r')]
        problems, unused = check(polish_constants('x.py', 'def f():\n    return "brak"\n'), allowed)
        self.assertEqual((len(problems), unused), (1, allowed))

    def test_docstrings_and_english_text_pass(self):
        source = '"""Brak pliku."""\ndef f():\n    """Nie ma."""\n    return "file not found: {}, jest-junit"\n'
        self.assertEqual(polish_constants('x.py', source), [])


class WordList(unittest.TestCase):
    def test_the_words_are_lowercase_ascii(self):
        self.assertEqual([word for word in POLISH_WORD_LIST if not re.fullmatch('[a-z]+', word)], [])

    def test_no_english_catalog_text_is_taken_for_polish(self):
        """False positives on English: no word of the list in the English catalogs (a Polish protocol token quoted there is listed here)."""
        quoted = ('Przebieg:', 'Bramka prototypu', 'AKCEPTUJĘ', 'WYŚLIJ', 'Wynik', '[EKSPERT]', 'zrobione:', 'w toku:', 'czeka:', 'Streszczenie dla człowieka', '"NIE ..."', '"TAK ..."', '"Porzucony"')
        for key, value in i18n.catalog('en').items():
            for text in (value.values() if isinstance(value, dict) else [value]):
                for token in quoted:
                    text = text.replace(token, ' ')
                with self.subTest(key=key):
                    self.assertEqual([hit for hit in polish_hits(text) if hit in POLISH_WORD_LIST], [], text)


class HumanTexts(unittest.TestCase):
    """Texts for a human that the code builds itself come from the catalog, in the language of the page or of the machine."""

    def test_the_renderer_of_the_status_page_takes_its_words_from_the_catalog(self):
        source = '![plan](a.png)\n\n- [x] one\n- [ ] two\n\n> ![q](b.png)\n\n| ![t](c.png) |\n|---|\n| - |\n'
        for lang, image, done, todo in (('pl', 'obraz', 'zrobione', 'do zrobienia'), ('en', 'image', 'done', 'to do')):
            with self.subTest(lang=lang):
                shown_html = dashboard_http.render_markdown(source, 'docs/plans/p.md', lang=lang)
                for name in ('plan', 'q', 't'):   # paragraph, quote and table all get the language
                    self.assertIn(f'[{image}: {name}]', shown_html)
                self.assertIn(f'aria-label="{done}"', shown_html)
                self.assertIn(f'aria-label="{todo}"', shown_html)
        self.assertIn('[obraz: plan]', dashboard_http.render_markdown(source))
        self.assertIn('[image: x]', dashboard_http.add_inline_html({'substeps': [{'title': '![x](a.png)'}]}, 'en')['substeps'][0]['titleHtml'])
        result = dashboard_http.result_html({'text': '![x](a.png)', 'path': 'docs/plans/p.md'}, 'en')
        self.assertIn('[image: x]', result['html'])

    def test_the_title_of_a_screen_of_a_question(self):
        self.assertEqual(prototype._parse_question_screen('demo#s4', 'pl')['title'], 'Ekran s4')
        self.assertEqual(prototype._parse_question_screen('demo#s4', 'en')['title'], 'Screen s4')


PAGE_PLAN = ('# Plan\n\nStatus: in_progress\nRun: R-1\n\n## Progress\n\n- [ ] F1 step ![shot](a.png)\n\n'
             '## Wynik\n\n![chart](b.png)\n\n- [x] done item\n- [ ] open item\n')


class PageLanguageWiring(WorkflowFixture):
    """The board of the status page hands its language to the renderers: a dropped argument shows the Polish default on an `en` page."""

    def board(self, language):
        path = self.root / 'docs' / 'plans' / 'p.md'
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(PAGE_PLAN, encoding='utf-8')
        return dashboard_http.Board(self.root, prototype_port=1, probe_prototype=False, language=i18n.ServerLanguage(language, 'flag'))

    def assert_words(self, shown_html, image, done, todo, name):
        self.assertIn(f'[{image}: {name}]', shown_html)
        self.assertIn(f'aria-label="{done}"', shown_html)
        self.assertIn(f'aria-label="{todo}"', shown_html)

    def test_the_document_view_takes_the_language_of_the_board(self):
        for language, words in (('en', ('image', 'done', 'to do')), ('pl', ('obraz', 'zrobione', 'do zrobienia'))):
            with self.subTest(language=language):
                self.assert_words(self.board(language).doc('docs/plans/p.md')['html'], *words, 'chart')

    def test_the_status_takes_the_language_of_the_board(self):
        for language, words in (('en', ('image', 'done', 'to do')), ('pl', ('obraz', 'zrobione', 'do zrobienia'))):
            with self.subTest(language=language):
                data = self.board(language).status()
                self.assert_words(data['result']['html'], *words, 'chart')   # result_html
                titles = [step.get('titleHtml', '') for phase in data['progress']['phases'] for step in phase['steps']]
                self.assertTrue(any(f'[{words[0]}: shot]' in title for title in titles), titles)   # add_inline_html


class QuestionLanguageWiring(PrototypeFixture):
    """The title of a screen is written into `questions.json` of the repository: the language of the manifest only (CORE-2500 K3)."""

    def stored_titles(self, machine, manifest=None):
        data = yaml.safe_load(self.machine_config.read_text(encoding='utf-8'))
        data['language'] = machine
        self.machine_config.write_text(yaml.safe_dump(data, sort_keys=False), encoding='utf-8')
        if manifest:
            self.manifest['language'] = manifest
            self.save()
        self.init('demo')
        return self.add_screen('demo#s4')

    def add_screen(self, screen):
        """`question add --screen`; the titles of all screens stored in `questions.json`."""
        result = subprocess.run([sys.executable, str(CLI), 'prototype', 'question', 'add', str(self.root), '--text', 'Q?', '--origin',
                                 'docs/req.md:Q1', '--assume', 'x', '--slug', 'demo', '--screen', screen, '--json'],
                                capture_output=True, text=True, encoding='utf-8', timeout=90, cwd=self.base, env=child_environment())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        stored = json.loads((self.proto_dir('demo') / prototype_server.QUESTIONS_FILE).read_text(encoding='utf-8'))
        return [ref['title'] for operation in stored['operations'] for ref in operation.get('refs', [])]

    def test_a_manifest_without_language_gives_a_polish_title_on_an_en_machine(self):
        self.assertEqual(self.stored_titles(machine='en'), ['Ekran s4'])

    def test_a_manifest_en_gives_an_english_title_on_a_pl_machine(self):
        self.assertEqual(self.stored_titles(machine='pl', manifest='en'), ['Screen s4'])

    def test_a_title_in_the_other_language_stays_valid_after_the_manifest_changes(self):
        self.assertEqual(self.stored_titles(machine='pl', manifest='en'), ['Screen s4'])
        self.manifest['language'] = 'pl'
        self.save()
        self.assertEqual(self.add_screen('demo#s5'), ['Screen s4', 'Ekran s5'])   # the whole file is read and validated before the append
        result = subprocess.run([sys.executable, str(CLI), 'prototype', 'question', 'list', str(self.root), '--slug', 'demo', '--json'],
                                capture_output=True, text=True, encoding='utf-8', timeout=90, cwd=self.base, env=child_environment())
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        for title in ('Screen s4', 'Ekran s5'):
            self.assertIn(title, result.stdout)


# --------------------------------------------------------------------------- (c) catalog calls of the JSON fields

# (file, function, catalog key): the calls whose result is a field of a JSON report. The key of a call with a variable key is the name of the
# variable, of an f-string its constant parts with `{}`. The language is the first argument: the literal 'en', `JSON_LANGUAGE`, or a parameter
# `language`/`lang` that every caller sets to English (`ENGLISH_PARAMETER`). A change of this list needs a review.
JSON_CATALOG_CALLS = {
    ('prototype.py', '_collect_dark_media', 'proto.gen.theme.darkMediaNested'),
    ('prototype.py', '_collect_dark_media', 'proto.gen.theme.darkMediaSelector'),
    ('prototype.py', '_collect', 'proto.gen.theme.darkMediaCondition'),
    ('prototype.py', 'read_app_theme', 'proto.gen.theme.appNotUtf8'),
    ('prototype.py', 'read_app_theme', 'proto.gen.theme.appUnparsable'),
    ('prototype.py', 'read_app_theme', 'proto.gen.theme.appImport'),
    ('prototype.py', 'read_app_theme', 'proto.gen.theme.appUrl'),
    ('prototype.py', 'read_app_theme', 'proto.gen.theme.appMedia'),
    ('prototype.py', '_theme_aliases', 'proto.gen.theme.mapUnknownKey'),
    ('prototype.py', '_theme_aliases', 'proto.gen.theme.mapNoTarget'),
    ('prototype.py', '_theme_aliases', 'proto.gen.theme.mapCycle'),
    ('prototype.py', '_refuse_foreign_app_theme', 'proto.gen.theme.appForeign'),
    ('prototype.py', '_refuse_foreign_app_theme', 'proto.gen.theme.appNotFile'),
    ('prototype.py', 'init_prototype', 'proto.gen.theme.noThemeLink'),
    ('prototype.py', 'sync_prototypes', 'proto.gen.theme.unlinked'),
    ('prototype.py', 'migrate_prototype', 'proto.gen.theme.noThemeLink'),
    ('prototype.py', 'migrate_prototype', 'proto.gen.cli.lostClasses'),
    ('prototype.py', 'login_link_prototype', 'proto.gen.cli.changePassword'),
    ('prototype.py', '_offer_chat_acceptance', 'proto.cli.chatOfferLine'),
    ('prototype.py', '_chat_acceptor', 'proto.cli.chatConfigFromEnv'),
    ('prototype.py', '_chat_acceptor', 'proto.cli.chatAcceptorUnset'),
    ('prototype.py', 'mark_untrusted', 'proto.gen.agent.{}'),
    ('dashboard/token.py', 'blocked_report', 'key'),
    ('dashboard/http.py', '_check_distinct_origins', 'srv.serve.sameOrigin'),
    ('dashboard/http.py', 'open_prototype_origin', 'key'),
    ('dashboard/http.py', 'open_prototype_origin', 'srv.serve.portOwner'),
    ('status.py', 'pre_implement_state', 'srv.status.preVerdict'),
    ('status.py', 'pre_implement_state', 'srv.status.noPreNoRun'),
    ('status.py', 'pre_implement_state', 'srv.status.noPre'),
}

# (file, function) -> the parameter that carries the language into the calls above. Every call of the function passes English (or the caller's
# own listed parameter), or leaves out a parameter whose default is English.
# Which calls are seen: in the defining file the calls by the bare name; in every other file of `skillsync_workflow` the calls through an
# import of that file (`from . import status as status_core` then `status_core.set_doc_status(...)`, or `from .status import set_doc_status`).
# Limits: not seen are a function passed around as a value (callback, `functools.partial`), `getattr`, a method call on an object, a re-export
# through a third module, a call from outside `skillsync_workflow` (the `skillsync` script, hooks) and arguments passed as `*args`/`**kwargs`.
# The rule reads names, it does not follow data: a language stored in a variable under another name fails the check instead of passing.
ENGLISH_PARAMETER = {
    ('prototype.py', '_collect_dark_media'): 'language',
    ('prototype.py', '_collect'): 'language',
    ('prototype.py', 'extract_tokens'): 'language',
    ('prototype.py', 'compose_tokens_css'): 'language',
    ('prototype.py', '_refuse_foreign_app_theme'): 'language',
    ('prototype.py', '_chat_acceptor'): 'language',
    ('status.py', 'pre_implement_state'): 'lang',
    ('status.py', '_approve_warnings'): 'lang',
    ('status.py', 'set_doc_status'): 'lang',
    ('status.py', '_set_doc_status'): 'lang',
}
# (file, calling function, called function): calls that pass no English and use no text of the result
ENGLISH_PARAMETER_IGNORED = {
    ('prototype.py', 'defined_tokens', 'extract_tokens'): 'only the token names (element 0) are used, the warnings are dropped',
}
# The same key in the same function also goes to stderr in the language of the human: so many calls of the entry are not English.
HUMAN_TWINS = {('dashboard/token.py', 'blocked_report', 'key'): 1}
_CATALOG_FUNCTIONS = ('i18n.t', '_text')


def _functions(tree):
    """`(function node or None, node)` of every node, with the nearest enclosing function."""
    def walk(node, owner):
        for child in ast.iter_child_nodes(node):
            yield owner, child
            yield from walk(child, child if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)) else owner)
    yield from walk(tree, None)


def _key_of(node):
    if isinstance(node, ast.Constant):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return ''.join(v.value if isinstance(v, ast.Constant) else '{}' for v in node.values)
    return ast.unparse(node)


class SourceModel:
    """The catalog calls of one module and the rule that says whether an expression is English."""

    def __init__(self, file, source):
        self.file = file
        self.tree = ast.parse(source)
        self.nodes = list(_functions(self.tree))
        self.functions = {node.name: node for _owner, node in self.nodes if isinstance(node, ast.FunctionDef)}
        self.json_language_is_en = any(isinstance(node, ast.Assign) and any(getattr(t, 'id', None) == 'JSON_LANGUAGE' for t in node.targets)
                                       and isinstance(node.value, ast.Constant) and node.value.value == 'en' for node in self.tree.body)

    def calls(self, name):
        return [(owner, node) for owner, node in self.nodes if isinstance(node, ast.Call) and ast.unparse(node.func) == name]

    def assigned_json_language(self, function, name):
        for node in ast.walk(function):
            if isinstance(node, ast.Assign):
                for target in node.targets:
                    names = target.elts if isinstance(target, ast.Tuple) else [target]
                    values = node.value.elts if isinstance(target, ast.Tuple) and isinstance(node.value, ast.Tuple) else [node.value]
                    for left, right in zip(names, values):
                        if getattr(left, 'id', None) == name:
                            return getattr(right, 'id', None) == 'JSON_LANGUAGE'
        return False

    def english(self, expression, owner):
        if isinstance(expression, ast.Constant):
            return expression.value == 'en'
        name = getattr(expression, 'id', None)
        if name == 'JSON_LANGUAGE':
            return self.json_language_is_en
        if name is None or owner is None:
            return False
        if self.assigned_json_language(owner, name):
            return self.json_language_is_en
        return ENGLISH_PARAMETER.get((self.file, owner.name)) == name

    def imported_names(self, file, function_name):
        """The spellings of a call of `function_name` of the sibling module `file` that this module's imports give."""
        module, spellings = file[:-len('.py')].replace('/', '.'), []
        for _owner, node in self.nodes:
            if not isinstance(node, ast.ImportFrom):
                continue
            source = node.module or ''
            if node.level == 0:
                if source != 'skillsync_workflow' and not source.startswith('skillsync_workflow.'):
                    continue
                source = source.partition('.')[2]
            for alias in node.names:
                if source == module and alias.name == function_name:
                    spellings.append(alias.asname or alias.name)
                elif not source and alias.name == module:
                    spellings.append(f'{alias.asname or alias.name}.{function_name}')
        return sorted(set(spellings))

    def parameter_problems(self, function_name, parameter, defining=None):
        """Calls of the function (of this module, or of `defining`) that may hand it a language other than English."""
        defining = defining or self
        function = defining.functions[function_name]
        spellings = [function_name] if defining is self else self.imported_names(defining.file, function_name)
        names = [argument.arg for argument in function.args.args]
        position = names.index(parameter)
        defaults = dict(zip(names[len(names) - len(function.args.defaults):], function.args.defaults))
        default_en = isinstance(defaults.get(parameter), ast.Constant) and defaults[parameter].value == 'en'
        problems = []
        for owner, call in [found for spelling in spellings for found in self.calls(spelling)]:
            caller = owner.name if owner is not None else '<module>'
            if (self.file, caller, function_name) in ENGLISH_PARAMETER_IGNORED:
                continue
            passed = next((k.value for k in call.keywords if k.arg == parameter), call.args[position] if len(call.args) > position else None)
            if (passed is None and not default_en) or (passed is not None and not self.english(passed, owner)):
                problems.append(f'{self.file}: {caller} calls {function_name} (line {call.lineno}) without English')
        return problems

    def listed_calls(self):
        """`(function, key, english)` of every catalog call of the module."""
        for name in _CATALOG_FUNCTIONS:
            for owner, call in self.calls(name):
                if owner is None or len(call.args) < 2:
                    continue
                yield owner.name, _key_of(call.args[1]), self.english(call.args[0], owner)


def model(file, source=None):
    return SourceModel(file, source if source is not None else (ROOT / 'skillsync_workflow' / file).read_text(encoding='utf-8'))


def catalog_call_problems(models, listed=JSON_CATALOG_CALLS):
    found = {}
    for item in models:
        for function, key, english in item.listed_calls():
            entry = (item.file, function, key)
            if entry in listed:
                found.setdefault(entry, []).append(english)
    problems = []
    for entry, flags in sorted(found.items()):
        if True not in flags or flags.count(False) != HUMAN_TWINS.get(entry, 0):
            problems.append(f'{entry}: a JSON field must ask for English')
    return problems + [f'{entry}: no such call (stale entry)' for entry in sorted(set(listed) - set(found))]


class CatalogCalls(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.models = {name: model(name) for name in sorted({entry[0] for entry in JSON_CATALOG_CALLS} | {key[0] for key in ENGLISH_PARAMETER})}

    def test_the_listed_calls_exist_and_ask_for_english(self):
        self.assertEqual(catalog_call_problems(self.models.values()), [])

    def test_every_language_parameter_gets_english(self):
        package = ROOT / 'skillsync_workflow'
        everyone = {name: self.models.get(name) or model(name) for name in sorted(path.relative_to(package).as_posix() for path in package.rglob('*.py'))}
        for (file, function), parameter in sorted(ENGLISH_PARAMETER.items()):
            with self.subTest(file=file, function=function):
                defining = everyone[file]
                self.assertEqual([problem for caller in everyone.values()
                                  for problem in caller.parameter_problems(function, parameter, None if caller is defining else defining)], [])
        self.assertTrue(everyone['dashboard/http.py'].imported_names('status.py', 'set_doc_status'), 'the cross-file calls are seen')

    def test_a_call_from_another_file_with_the_language_of_the_page_is_detected(self):
        defining = model('status.py', "def set_doc_status(root, lang='en'):\n    return lang\n")
        for source, expected in (("from . import status as core\ndef f(lang):\n    core.set_doc_status(1, lang=lang)\n", 1),
                                 ("from .status import set_doc_status as save\ndef f(page):\n    save(1, page)\n", 1),
                                 ("from . import status\ndef f():\n    status.set_doc_status(1)\n", 0),
                                 ("def set_doc_status(a, b):\n    pass\ndef f(page):\n    set_doc_status(1, page)\n", 0)):
            with self.subTest(source=source):
                self.assertEqual(len(model('x.py', source).parameter_problems('set_doc_status', 'lang', defining)), expected)

    def test_a_call_that_asks_for_english_is_listed(self):
        """A new JSON field with `'en'` or `JSON_LANGUAGE` goes onto the list."""
        for file, item in self.models.items():
            direct = {(file, owner.name, _key_of(call.args[1])) for name in _CATALOG_FUNCTIONS for owner, call in item.calls(name)
                      if owner is not None and len(call.args) > 1
                      and (getattr(call.args[0], 'id', None) == 'JSON_LANGUAGE' or getattr(call.args[0], 'value', None) == 'en')}
            with self.subTest(file=file):
                self.assertEqual(sorted(direct - JSON_CATALOG_CALLS), [])

    def test_a_call_moved_to_the_language_of_the_project_is_detected(self):
        listed = {('x.py', 'f', 'srv.a')}
        good = model('x.py', "def f():\n    return {'reason': i18n.t('en', 'srv.a')}\n")
        bad = model('x.py', "def f(lang):\n    return {'reason': i18n.t(lang, 'srv.a')}\n")
        self.assertEqual(catalog_call_problems([good], listed), [])
        self.assertEqual(len(catalog_call_problems([bad], listed)), 1)
        self.assertEqual(len(catalog_call_problems([model('x.py', 'def f():\n    return None\n')], listed)), 1)


# --------------------------------------------------------------------------- (a) the commands

# Fields of the exceptions O1 A (`lang`, `texts`) and O2 A (`specLine`, `answerLine`): in the language of the machine by design. The third O2 A
# field, `line`, has an everyday name, so it is skipped only in the report of the command that has the exception (`skipped_keys`).
SKIPPED_KEYS = ('lang', 'texts', 'specLine', 'answerLine')
# Protocol tokens and control values that a report may quote.
RUNTIME_TOKENS = ('## Streszczenie dla człowieka', 'Prototyp:')


def skipped_keys(args):
    """The fields not read in the report of the command `args`: `line` only for `prototype accept --offer` (the line typed in the chat)."""
    offer = tuple(args[:2]) == ('prototype', 'accept') and '--offer' in args
    return SKIPPED_KEYS + ('line',) if offer else SKIPPED_KEYS


def all_strings(value, skipped=SKIPPED_KEYS):
    """Every string value of a report except the fields of `skipped`."""
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for item in value:
            yield from all_strings(item, skipped)
    elif isinstance(value, dict):
        for key, item in value.items():
            if key not in skipped:
                yield from all_strings(item, skipped)


def host_parts(base):
    """What a report may quote from the host and not from the product: the temporary directory of the fixture (also its bare name, a random
    suffix), the checkout and the home directory, each as given, resolved and with forward slashes; the longest first."""
    forms = {Path(base).name}
    for path in (Path(base), ROOT, Path.home()):
        for form in (str(path), str(path.resolve()), os.path.realpath(path)):
            forms.update((form, form.replace(os.sep, '/')))
    return sorted((form for form in forms if len(form) > 3), key=len, reverse=True)


def host_names():
    names = [socket.gethostname()]
    try:
        names.append(getpass.getuser())
    except (OSError, KeyError, ImportError):   # no user name on this host: nothing to remove
        names.append('')
    return [name for name in names if len(name) > 2]


def without_host_parts(text, parts, names=()):
    for part in parts:
        text = re.sub(re.escape(part), ' ', text, flags=re.IGNORECASE if os.name == 'nt' else 0)
    for name in names:   # whole words only
        text = re.sub(rf'(?<![A-Za-z0-9]){re.escape(name)}(?![A-Za-z0-9])', ' ', text)
    return text


def child_environment():
    """The environment of the child processes: messages of git and of the system in the C locale, UTF-8 whatever the host."""
    return {**os.environ, 'LC_ALL': 'C', 'LANG': 'C', 'LANGUAGE': 'C', 'PYTHONUTF8': '1', 'PYTHONIOENCODING': 'utf-8'}


def polish_strings(strings, parts=(), names=()):
    found = []
    for text in strings:
        rest = without_host_parts(text, parts, names)
        for token in RUNTIME_TOKENS:
            rest = rest.replace(token, ' ')
        if polish_hits(rest):
            found.append(text)
    return found


def status_sentence_patterns():
    """The sentences of the status JSON (`srv.*` of the Polish catalog, exception O1 A) as patterns; a template made of placeholders only is left out."""
    patterns = []
    for key, value in i18n.catalog('pl').items():
        if not key.startswith('srv.'):
            continue
        for template in (value.values() if isinstance(value, dict) else [value]):
            parts = re.split(r'\{\w+\}', template)
            if re.search(r'[^\W\d_]{2}', ''.join(parts)):
                patterns.append(re.compile('.*?'.join(re.escape(part) for part in parts), re.DOTALL))
    return patterns


RISKY_SPEC = '# Spec\n\nStatus: draft\n\n## Contracts\n\n- `status` gets a field.\n\n## Migration\n\nNot applicable.\n'
PLAN = ('# Plan\n\nStatus: {status}\nSpec: docs/specs/s.md\nRun: R-1\n\n'   # passes the format gate of "GO implement" (F1-F6)
        '## Steps\n\n| Id | Step | Role | Files |\n|---|---|---|---|\n| F1 | step | implementer | a.py |\n\n'
        '## TESTS\n\n- unit tests\n\n## Version and changelog\n\n- 1.0.1\n\n## Progress\n\n- [ ] F1 step\n')


class PolishManifest:
    """The setting of K1 (a): manifest `language: pl`, no key `language` in the machine config."""

    def polish_manifest(self):
        self.manifest['language'] = 'pl'
        self.save()
        self.assertNotIn('language:', self.machine_config.read_text(encoding='utf-8'))

    def run_json(self, *args):
        result = subprocess.run([sys.executable, str(CLI), *args, '--json'], capture_output=True, text=True, encoding='utf-8', timeout=90,
                                cwd=self.root, stdin=subprocess.DEVNULL, env=child_environment())
        self.assertNotIn('Traceback', result.stderr, result.stderr)
        try:
            return result.returncode, json.loads(result.stdout)
        except ValueError:
            self.fail(f'{args}: not JSON (exit {result.returncode}): {result.stdout!r} {result.stderr!r}')

    def polish_in(self, strings):
        return polish_strings(strings, host_parts(self.base), host_names())


class ProjectCommands(PolishManifest, WorkflowFixture):
    def setUp(self):
        super().setUp()
        self.manifest['skills'] = ['dashboard']
        # no module reads `sync.library`, and its absolute path is an `owner-path` finding of `leakcheck` when the temporary
        # directory lies in the profile of the user (Windows)
        self.manifest.pop('sync', None)
        self.polish_manifest()
        self.write('.gitignore', '.skillsync/\n')   # as in a linked project: the run records of the commands hold absolute paths
        self.write('docs/specs/s.md', RISKY_SPEC)
        self.write('docs/plans/p.md', PLAN.format(status='draft'))
        subprocess.run(['git', 'init', '-q', str(self.root)], check=True, capture_output=True, timeout=60)

    def commands(self):
        """`(arguments, exit code, field)`: the field of the result that must hold the text under test. None = the report of a successful
        command has no text field here (only codes, ids, paths and the user's own content); all its strings are still read."""
        root = str(self.root)
        changed = ('--files', 'docs/specs/s.md')
        return [(('status', root), 0, 'warning'), (('doctor', root), 1, 'findings'), (('route', root, *changed), 0, None),
                (('review', root, *changed), 0, None), (('smart-test', root), 2, 'reason'), (('validate', root), 2, 'warnings'),
                (('readiness', root, '--plan', 'docs/plans/p.md', *changed), 2, 'warnings'),
                (('checkpoint', root, '--run-id', 'R-1', '--step', 'F1', '--status', 'NOT_RUN', '--next', 'x'), 0, None),
                (('resume', root, '--run-id', 'R-1'), 2, 'reasons'),   # after the checkpoint above: the step was not passed
                (('metrics', root), 0, None), (('retro', root), 0, None),
                (('retro-scan', root, '--run-id', 'R-1'), 2, 'reason'),
                (('retro-decide', root, '--cause-key', 'x', '--decision', 'maybe'), 2, 'reason'),
                (('review-round', 'start', root, '--kind', 'code', '--run-id', 'R-1'), 0, None), (('plan-fresh', root), 0, None),
                (('spec', 'snapshot', root, '--run-id', 'R-1'), 0, None), (('spec', 'approve', root, 'docs/specs/s.md'), 0, 'warnings'),
                (('plan', 'approve', root, 'docs/plans/p.md'), 0, 'warnings'), (('plan', 'abandon', root, 'docs/plans/p.md'), 2, 'reason'),
                (('resources', root), 0, 'reason'), (('map', root), 0, None), (('milestone', 'check', root), 0, None),
                (('claim', root, '--task-id', 'T1'), 0, None), (('env', root), 0, 'reason'), (('e2e', root), 0, 'reason'),
                (('upgrade', root), 0, 'reason'), (('suggest', root), 2, 'reason'), (('knowledge', 'init', root), 0, None),
                (('leakcheck', root), 0, 'warnings'), (('feedback', 'list', root), 0, None),
                (('prototype', 'gate', root, '--plan', 'docs/plans/p.md'), 0, 'note'),
                (('prototype', 'comments', root, 'demo'), 2, 'reason'), (('dashboard', 'url', root), 2, 'reason'),
                (('dashboard', 'serve', root, '--approve-bind', '1.2.3.4'), 2, 'reason')]

    def test_the_reports_hold_no_polish_text(self):
        for args, code, field in self.commands():
            name = ' '.join(item for item in args if item != str(self.root))
            with self.subTest(command=name):
                returned, report = self.run_json(*args)
                self.assertEqual(returned, code, f'{name}: {report}')
                if field:
                    self.assertTrue([text for text in all_strings(list(field_values(report, field))) if text.strip()],
                                    f'{name}: no text under `{field}`: {report}')
                self.assertEqual(self.polish_in(all_strings(report, skipped_keys(args))), [], name)

    def test_the_status_page_json_is_polish_only_in_the_sentences_of_the_catalog(self):
        """`dashboard show` (O1 A): its sentences follow the language, so every Polish string must be a sentence of the catalog."""
        code, report = self.run_json('dashboard', 'show', str(self.root))
        self.assertEqual(code, 0, report)
        patterns = status_sentence_patterns()
        polish = self.polish_in(all_strings(report))
        self.assertTrue(polish, 'the sentences of the page are Polish at this setting')
        self.assertEqual([text for text in polish
                          if not any(pattern.fullmatch(without_host_parts(text, host_parts(self.base), host_names())) for pattern in patterns)], [])


def field_values(value, name):
    """Every value stored under the key `name`, at any depth."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key == name:
                yield item
            yield from field_values(item, name)
    elif isinstance(value, list):
        for item in value:
            yield from field_values(item, name)


class HostIndependence(unittest.TestCase):
    """The runtime part must not depend on the host: a directory name with a listed word is not a message of the product."""

    def test_paths_of_the_host_are_not_read_as_text(self):
        base = Path(os.sep) / 'tmp' / 'skillsync-contract-brak_plik'
        parts = host_parts(base)
        reports = [f'no prototype with this slug in {base / "project" / "docs"}', f'missing: {base.as_posix()}/x.md',
                   'tab skillsync-contract-brak_plik', f'copy of {ROOT / "library"}']
        self.assertEqual(polish_strings(reports, parts), [])
        self.assertEqual(polish_strings([f'brak pliku w {base}'], parts), [f'brak pliku w {base}'])
        self.assertEqual(polish_strings(['user brak on host dane'], (), ['brak', 'dane']), [])
        self.assertEqual(polish_strings(['brakuje danych'], (), ['brak', 'dane']), ['brakuje danych'])

    def test_the_field_line_is_read_except_for_the_chat_offer(self):
        report = {'line': 'brak pliku', 'items': [{'line': 'AKCEPTUJĘ demo'}]}
        self.assertEqual(len(list(all_strings(report, skipped_keys(('prototype', 'comments'))))), 2)
        self.assertEqual(list(all_strings(report, skipped_keys(('prototype', 'accept', 'root', 'demo', '--offer')))), [])
        self.assertIn('line', skipped_keys(('prototype', 'accept', 'root', '--offer')))
        self.assertNotIn('line', skipped_keys(('prototype', 'accept', 'root', '--chat', 'x')))


class PrototypeCommands(PolishManifest, PrototypeFixture):
    """The content of a prototype (titles, pages) is the user's, so only the text fields are read (`k19.text_fields` plus `note` and `notes`)."""

    def text_values(self, report):
        values = [text for _key, text in k19.text_fields(report)]
        for key in ('note', 'notes', 'reasons'):
            if isinstance(report, dict) and key in report:
                values += list(all_strings(report[key]))
        return values

    def test_the_text_fields_hold_no_polish_text(self):
        """`(action, arguments, exit code, has text)`; `has text` False = a successful report without a text field (paths, slugs and counts only)."""
        self.polish_manifest()
        cases = [('init', ('demo', '--requirements', 'docs/req.md'), 0, False),
                 ('init', ('demo', '--requirements', 'docs/req.md'), 2, True),   # it exists now
                 ('list', (), 0, False), ('sync', ('--check',), 0, False), ('ids', ('demo', '--check'), 0, False),
                 ('comments', ('demo',), 0, True),   # the notice about untrusted data
                 ('comments', ('missing',), 2, True), ('gate', ('--plan', 'docs/missing.md'), 2, True),
                 ('question', ('add', '--text', 'Q?', '--origin', 'docs/req.md:Q1', '--assume', 'x', '--slug', 'missing'), 2, True)]
        for action, args, code, has_text in cases:
            with self.subTest(command=(action, args)):
                if action == 'question':   # `question add` takes the project after its own action
                    returned, report = self.run_json('prototype', 'question', 'add', str(self.root), *args[1:])
                else:
                    extra = ('--assets', str(self.assets)) if action in ('init', 'sync') else ()
                    returned, report = self.run_json('prototype', action, str(self.root), *args, *extra)
                self.assertEqual(returned, code, report)
                values = self.text_values(report)
                self.assertEqual(bool([text for text in values if text.strip()]), has_text, report)
                self.assertEqual(self.polish_in(values), [], (action, args))


if __name__ == '__main__':
    unittest.main()
