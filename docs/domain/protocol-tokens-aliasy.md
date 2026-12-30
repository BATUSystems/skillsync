---
title: "Aliasy angielskie tokenów protokołu: czytamy oba języki, zapisujemy po polsku"
tags: [skillsync, protocol, tokens, i18n, aliases, parser, plan, spec]
paths: ['skillsync_workflow/protocol_tokens.py', 'skillsync_workflow/plan_closure.py', 'skillsync_workflow/quality.py', 'skillsync_workflow/status.py', 'skillsync_workflow/prototype.py', 'skillsync_workflow/gate_lines.py', 'skillsync_workflow/testing/test_gate.py', 'skillsync_workflow/plan_phases.py', 'skillsync_workflow/common.py', 'skillsync_workflow/retro.py', 'library/hooks/check-closure.py', 'tests/test_skillsync_run_alias.py', 'skillsync_workflow/milestones.py', 'tests/test_skillsync_milestone_parse.py', 'skillsync_workflow/milestone_check.py']
source: "spec paczki CORE-1130-I18N-ALIASES (22.11, zatwierdzony) (status approved; decyzja Barcisia 22.11 „(b) Angielskie aliasy”); skillsync_workflow/protocol_tokens.py:30 (TOKENS), :79 (READINESS_PAIRS), :85 (PL_TO_EN), :112-120 (bare_names, bare_alternation), :131-155 (RunLine, RUN_LINE), :158-169 (risk_section_title), :172-180 (ACCEPTANCE_PATTERN, acceptance_title); skillsync_workflow/prototype.py:3180-3186, :3217-3225, :3296-3298; review 22.11 (runda 1); skillsync_workflow/protocol_tokens.py (MILESTONE_TOKENS, MILESTONE_SECTIONS, milestone_names, milestone_bare, unclosed_fence_start) i skillsync_workflow/milestones.py, odczyt 29.11; skillsync_workflow/milestone_check.py:60-61, :105, :109-120 i milestone_cli.py:40, odczyt 1.12; skillsync_workflow/protocol_tokens.py `phase`, `version_changelog` (CORE-2400-PLANNEW, 2026-12-01)"
verified: 2026-12-22
---
Reguła: parsery generatora czytają polskie **i** angielskie tokeny protokołu planu, speca i raportów. Rdzeń zapisuje własne wiersze po polsku, także w dokumencie angielskim. Jedyna lista tokenów to `skillsync_workflow/protocol_tokens.py` (`TOKENS`, `PL_TO_EN`, `READINESS_PAIRS`, `RUN_LINE`, `risk_section_title`, `acceptance_title`, `bare_names`, `bare_alternation`); moduły importują ją, nie kopiują reguł. Linie zamknięcia i porzucenia: `closure_line`, `closure_line_present`, `abandoned_line`, `fenced_lines`, `mask_fenced`. Jedyny wyjątek to hook `check-closure.py` (zob. niżej).

Dlaczego: wersja wielojęzyczna skilli i instrukcji ma pozwolić pisać dokumenty po angielsku bez zmiany parserów. Polski zapis rdzenia jest stały, bo testy porównują istniejące wiersze bajtowo.

Pary (polski / angielski):
- `Przebieg:` / `Run:` — w nagłówku planu (przed pierwszym `## `); polskie w całym tekście; linie w blokach kodu są pomijane.
- `Zamknięcie:` / `Closure:` — `final <YYYY-MM-DD> <sha40>`; tylko nagłówek (przed pierwszym `## `, pierwsze 4000 znaków bez linii przeciętej limitem), poza blokami kodu; pierwsza poprawna linia wygrywa; linia z tokenem o innym kształcie to ostrzeżenie, nie zamknięcie.
- `Porzucony:` / `Abandoned:` — `<YYYY-MM-DD>`; czytana jak linia zamknięcia (nagłówek, poza blokami kodu); inny kształt = brak linii.
- `Werdykt:` / `Verdict:` — raport pre-implement i raport retro.
- `Zastępuje:` / `Supersedes:` — raport pre-implement: nazwa starszego raportu `pre-implement*.md` tego przebiegu (jedna na linię, w pierwszych 20 niepustych liniach, po `Werdykt:`; kropka na końcu albo lista po przecinku to nie nazwa); zastąpiony raport nie liczy się do najgorszego werdyktu; cykl jest ignorowany.
- `Odbiór` / `Acceptance` — tytuł kroku planu: cały tytuł albo przed `:`, `–`, `—`, `(`, albo przed `-` poprzedzonym spacją.
- `Streszczenie dla człowieka` / `Summary for humans`; `Wynik` / `Result`.
- `Kontrakty` / `Contracts`, `Migracja` / `Migration`, `Dane` / `Data` — sekcje ryzyka speca.
- `nie dotyczy` / `not applicable` — treść pustej sekcji ryzyka.
- kolumna `Krok` / `Step` — tabela kroków planu; w kontroli formatu planu (reguła F3) także `Faza` / `Phase` (token `phase`).
- `Wersja i changelog` / `Version and changelog` — nagłówek sekcji planu wymaganej przez regułę F6 (token `version_changelog`); `TESTY` / `TESTS` wymaga reguła F5.
- `[EKSPERT]` / `[EXPERT]` — wiersz pytania do eksperta.
- `Prototyp:` / `Prototype:`; `Bramka prototypu: pominięta — …` / `Prototype gate: skipped — …`.
- sekcje `readiness`: Cel/Goal, Kryteria/Criteria, TESTY/TESTS, Wiedza/Knowledge, Ryzyka/Risks, Kontrakty/Contracts, Migracja/Migration (zasady dopasowania niżej).
- `review --profile`: `code` = `kod`, `prototype` = `prototyp`.

Wyjątki i zasady:
- Wiele wariantów w jednym dokumencie: wygrywa pierwsza linia od góry; wartości się nie mieszają.
- Alias nie zmienia wartości tokenów już angielskich (`READY`, `PASS`, statusy).
- Angielskie `Contracts|Migration|Data` są sekcją ryzyka tylko na początku tytułu, po którym jest koniec tytułu albo separator, albo ` and`; dopasowanie jest bez względu na wielkość liter (`Data And Migration` jest sekcją). „Data model” nie jest sekcją ryzyka. Polskie słowa działają gdziekolwiek w tytule. Lekcja: `docs/lessons/alias-sekcji-ryzyka-tylko-na-poczatku-tytulu.md`.
- `Acceptance tests` i `Acceptance criteria` nie są krokiem odbioru. Myślnik bez spacji przed nim nie kończy tytułu: `Acceptance-tests suite` nie jest krokiem odbioru (`protocol_tokens.py:174`, `[ \t]+-`).
- Sekcje `readiness`: nagłówek pasuje do sekcji, gdy zawiera którąkolwiek nazwę pary (bez względu na wielkość liter). Konfigurowane `Cel` spełnia też `## Goal`, `TESTY` także `## TESTS`; `contracts` przyjmuje też `Kontrakty`, `risks` przyjmuje `Ryzyka`. `evidence` nie ma pary w `READINESS_PAIRS` — spełnia go tylko nagłówek `evidence` (stan kodu; do decyzji, czy dodać parę).
- Sekcje `readiness` z dwiema nazwami: wygrywa pierwszy nagłówek od góry, także pusty; pusty nie ustępuje późniejszemu. Polski plan z pustym `## Risks of …` przed `## Ryzyka` daje `Empty plan section: risks`.
- `Step` działa tylko w tabeli z kolumną Risk/Role/Files albo Ryzyko/Rola/Pliki; przy obu kolumnach `Krok` i `Step` wygrywa `Krok`. `Faza` jak `Krok` (wystarcza `Id` obok), `Phase` jak `Step`; rozpoznawanie faz `[UI]` i `[T]` tego nie zmienia.
- Bliska forma linii `Prototyp:` albo obejścia bramki daje `BLOCKED` (fail closed), w obu językach. Każda linia nagłówka planu (przed pierwszym `## `, bez `#` na początku), która zaczyna się od `Prototype gate` albo `Bramka prototypu` i nie jest pełną linią obejścia, także angielska proza, daje `BLOCKED` `invalid_bypass_line` (`prototype.py:3186`, `:3296-3298`). Lekcja: `docs/lessons/alias-regexu-fail-closed-zamyka-literowki.md`.
- `waiting for` / `czeka na` po `Status:` w `approve` jest tylko dopiskiem do wyczyszczenia; nie jest zgodą. Lekcja: `docs/lessons/waiting-for-w-approve-to-tylko-dopisek.md`.
- `plan_section(text, name)` przyjmuje listę nazw: wygrywa pierwszy nagłówek od góry, także pusty.
- Hook `check-closure.py` (tylko biblioteka standardowa) ma lokalne kopie reguły `Run:`/`Przebieg:` (`_RUN_PL`, `_RUN_EN`, `find_run`), linii zamknięcia (`find_closure`, `_closure_header`) i maskowania bloków kodu (`_mask_fenced`); zgodność z `protocol_tokens.py` pilnuje `tests/test_skillsync_run_alias.py`, a zgodność werdyktu zamknięcia z `plan_closure.closure_verdict` `tests/test_skillsync_closure_verdict.py`. Lekcja: `docs/lessons/tokeny-protokolu-jedno-zrodlo.md`.

Pliki milestone'ów i planu wydań (`milestones.py`) mają własną tabelę `MILESTONE_TOKENS` (pomocniki `milestone_names`, `milestone_bare`, lista sekcji `MILESTONE_SECTIONS`), osobną od `TOKENS` i poza `PL_TO_EN`: `Odbiór` to tu kolumna `Received` (w `TOKENS`: `Acceptance`), a `Id`, `Status:` i `Spec / plan` są takie same w obu językach. Pary wspólne z `TOKENS` (`Zamknięcie:`, `Data:`, `Cel`, `Ryzyka`, `Wynik`) są z niej kopiowane przez `_same`. Nazwy (polska / angielska):
- nagłówek: `Status:`, `Zależy od:` / `Depends on:`, `Wydania:` / `Releases:`, `Zamknięcie:` / `Closure:`, `Źródło:` / `Source:`, `Zgłoszenie:` / `Ticket:`, `Szacunek:` / `Estimate:`; w planie wydań `## Wydanie <wersja>` / `## Release <wersja>`, `Status:`, `Data:` / `Date:`;
- sekcje: Cel/Goal, Zakres/Scope, Poza zakresem/Out of scope, Kryteria zamknięcia/Closing criteria, Paczki/Packages, Śledzenie wymagań/Requirements trace, Bramki właściciela/Owner gates, Opinia/Opinion, Dziennik decyzji/Decision log, Reguły przebiegu/Run rules, Ryzyka/Risks, Wynik/Result;
- kolumny: Paczka/Package, Wydanie/Release, Zależy od/Depends on, Obszar plików/File area, Ryzyko/Risk, Odbiór/Received, Wymaganie/Requirement, Kryterium/Criterion, Test / dowód / Test / evidence, Uwagi/Notes, Bramka/Gate, Przed/Before, Wynik/Result, Kiedy/When, Pytanie/Question, Wybór (dosłownie)/Choice (verbatim), Źródło/Source;
- wartości: `opis`/`brief`, `porzucona`/`dropped`, `poza zakresem`/`out of scope`, `zamknięcie`/`closure`; `done`, `FRD`, statusy milestone'a i wydania są tylko angielskie.

Nazwy sekcji, nagłówków i kolumn muszą być zapisane dokładnie (wielkość liter); wartości słowne tabel (`dropped`, `closure`, `done`) bez względu na wielkość liter. Oba języki wolno mieszać w jednym pliku.

Linia `Milestone: M<n>/P<k>` w nagłówku planu (albo speca) nie jest w `protocol_tokens.py`: ma jedną nazwę w obu językach, a definiuje ją `milestone_check.py` (`_PLAN_LINK_NAME`, wzorzec `_PLAN_LINK`, odczyt `plan_link_line`); tę samą nazwę powtarza `milestone_cli.py` (`_LINK_NAME`), a `milestone_source.py`, `status.py` i `plan_docs.py` sprawdzają ją jako literał. Linia musi zaczynać wiersz, przed pierwszym `## ` i poza blokami kodu; liczy się pierwsza. Wartość po zdjęciu backticków i wyróżnień (`milestones.bare`) zaczyna się od `M<n>/P<k>` (liczby od 1, bez zer wiodących, do 9 cyfr), po którym nie ma litery, cyfry, `_` ani `/`. `milestone_check.py` bierze z `protocol_tokens` tylko `fenced_lines`; nazwy tokenów plików milestone'ów czyta `milestones.py`. Linię przebiegu kopii planu (`Przebieg:` / `Run:`) czyta `milestone_source.py`.

Poza zakresem tej zmiany: Kokpit (dashboard), serwer prototypów i decyzje wątku w skillach nie czytają jeszcze angielskich aliasów; `TAK`/`NIE` (propozycje retro) pozostaje po polsku, a alias `YES`/`NO` należy do warstwy skilli. Kod tych czytników nie był zmieniany.

Dlaczego to ważne: jedna lista tokenów oznacza, że nowy token nie rozjedzie się między modułami; reguła „czytamy oba, zapisujemy po polsku” chroni istniejące dokumenty przed zmianą wyniku.

Gdzie w kodzie: `skillsync_workflow/protocol_tokens.py` (źródło). Importują go: `plan_closure.py` (`RUN_LINE`, `closure_line`, `fenced_lines`), `quality.py` (`RUN_LINE`, `READINESS_PAIRS`, `alternation`), `testing/test_gate.py` (`RUN_LINE`), `status.py` (`ACCEPTANCE_PATTERN`, `risk_section_title`, `token_alternation`, `names`), `prototype.py` (`token_alternation`, `GATE_PROTOTYPE_LINE`, `GATE_BYPASS_LINE`), `retro.py` (`bare_alternation`, np. `_SIGNAL`), `plan_phases.py` (`bare_names`), `milestones.py` (`MILESTONE_TOKENS` przez `milestone_names` i `milestone_bare`, `MILESTONE_SECTIONS`, `alternation`, `ci`, `fenced_lines`, `unclosed_fence_start`). `common.py` tokenów nie importuje (`plan_section` przyjmuje nazwy jako argument). Hook `library/hooks/check-closure.py`; test zgodności `tests/test_skillsync_run_alias.py`.
