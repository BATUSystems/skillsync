---
title: "Milestone'y i plan wydań (docs/milestones, docs/releases.md): checkout źródłowy, paczki, gotowość, tracker, widok na stronie, zakładki dołączane jawnie"
tags: [skillsync, milestone, releases, dispatch, feature, dashboard, tracker, worktree, terminology]
paths: ['skillsync_workflow/milestones.py', 'skillsync_workflow/milestone_check.py', 'skillsync_workflow/milestone_cli.py', 'skillsync_workflow/milestone_source.py', 'skillsync_workflow/milestone_tracker.py', 'skillsync_workflow/dashboard_attach.py', 'library/skills/milestone/**', 'library/skills/feature/references/milestone-link.md', 'tests/test_skillsync_milestone*.py', 'tests/test_skillsync_dashboard_attach*.py']
source: "spec CORE-2100-MILESTONE (poza rdzeniem; decyzje Q1–Q21); kod modułów z `paths`; raporty kroków F4, F5.2, F5.5, F5a.5 i F6 tego przebiegu (poza rdzeniem)"
verified: 2026-11-30
---
Reguła: milestone to plik `docs/milestones/M<n>-<slug>.md` (paczki, śledzenie wymagań, bramki właściciela, dziennik decyzji, opinia), a plan wydań to `docs/releases.md`. Pliki prowadzi wyłącznie **sesja koordynująca** (w `dispatch` Dyspozytor) w **checkoucie źródłowym**; karty tylko raportują. Wpis w pliku (opinia, dziennik, bramka, status) nigdy nie jest zgodą: GO, `CP` i `READY` daje użytkownik w sesji wykonawcy. Commit i push tych plików idą według trybu dostarczania i słów zgody checkoutu źródłowego; gdy tryb nie pozwala (np. `pr` na bazie), STOP i pytanie (Q21).

Dlaczego: postęp wieloplanowej pracy żył w ręcznych roadmapach poza narzędziem. Jeden prowadzący i parser z błędami z numerem wiersza ograniczają rozjazd plików z rzeczywistością; zgody zostają tam, gdzie były, żeby treść pliku (w tym dosłowne wypowiedzi) nie mogła niczego odblokować.

Pojęcia, które łatwo pomylić:
- **Checkout źródłowy:** katalog, z którego czytane są milestone'y, plan wydań, FRD, `done_states` i pamięć trackera: główny checkout wykryty z plików `.git` (gita się nie uruchamia), a przy osobnym klonie, innej maszynie albo repozytorium bare jawnie `--source <katalog>`. Kopie plików w worktree są ignorowane. Bez wykrycia komendy kończą się `BLOCKED` (kod 2), a strona i `status` mówią „niezweryfikowane”.
- **Paczka milestone'a** (`P<k>`, wiersz tabeli `Paczki`) to nie **paczka dyspozycji** (wpis `packages[]` pliku stanu `dispatch`, praca jednej karty). Wiąże je pole `milestone: M<n>/P<k>` w stanie dyspozycji, `M<n>/P<k>` w `ASSIGN` i linia `Milestone: M<n>/P<k>` w nagłówku planu.
- **Odbiór paczki** to kolumna `Odbiór` (`done <sha40> <data>` albo `porzucona <data> (D<k>)`), trwałe źródło postępu całości. **Krok „Odbiór” planu** to osobna reguła `feature` (sygnał `acceptance` w `status`).
- **`Zamknięcie:` milestone'a** ma postać `D<k> <data>` i wskazuje wpis dziennika z potwierdzeniem właściciela; **`Zamknięcie:` planu** to `final <data> <sha>` ([workflow](../workflow.md#dowód-zamknięcia-w-planie-linia-zamknięcie)).
- **Gotowość paczki** (`ready`, `blockedBy[]`) liczy się z checkoutu źródłowego i planów wszystkich worktree projektu; `--plan <plan>` wyłącza z powodów `has-plan` tylko ten plan. Dyspozytor przydziela tylko paczki gotowe; sesja bez komendy `milestone` (starszy generator) traktuje gotowość jako „niezweryfikowane”: STOP.

Tracker: tylko `skillsync milestone tracker --run` czyta zgłoszenia (wbudowane sterowniki, operacja `read`), z `workflow.milestones.tracker.done_states` wyłącznie z manifestu checkoutu źródłowego, i zapisuje `.skillsync/milestone-tracker.json`. Serwer strony, `status` i haki czytają tylko tę pamięć; bez zapisu albo po błędzie stan jest „niezweryfikowany”.

Strona statusu: pozycja projektu „Milestone'y” (`/?tab=milestones`) jest tylko, gdy status zakładki ma `milestones`; dane są te same w każdej zakładce. Grupa dokumentów `milestones` jest tylko w zakładce checkoutu źródłowego; plan wydań nie ma znacznika statusu. Widok bez logowania widzi milestone'y jak plany (opinie, dziennik i klucze zgłoszeń jawne; `milestoneSource.path` to sama nazwa katalogu; podgląd dokumentu maskuje tylko sekrety). Limit 4 MiB plików i łączne limity sprawiają, że strona może pokazać paczkę jako niegotową, choć komendy liczą ją jako gotową: rozstrzygają komendy.

Zakładki worktree dołączane jawnie (Q18–Q20): w trybie domyślnym `dashboard.worktrees.mode: attached` worktree ma zakładkę tylko po `skillsync dashboard attach` (znacznik `.skillsync/dashboard-attach`) albo przypięciu przez `serve` w nim. Czas modyfikacji znacznika liczy się jako aktywność, powtórzone `attach` odświeża tylko ten czas (cudzy znacznik z prawem zapisu dostaje oba czasy na teraz, bez prawa zapisu `marker_failed`). O zakładce, która zniknęła, strona mówi „usunięty albo odłączony” (także przy wypchnięciu jako `inactive` albo `limit`: zastane, decyzja otwarta). Powrót: `mode: auto` (rdzeń 2.2.x i starszy nie zna klucza).

Wyjątki i pułapki:
- `milestone check` w repo git bez commita daje `untracked-files` dla każdego pliku; poza gitem nie daje ich wcale (`untracked_paths` zwraca `None`). Wzorzec skilla przechodzi czysto tylko poza gitem albo po commicie.
- `graph` daje FAIL wyłącznie dla `cycle`, `duplicate-id` i `file-skipped` pliku milestone'a (`milestone_check.GRAPH_ERROR_CODES` i `milestone_cli._graph_failed`).
- `released-incomplete` wydania jest uwagą w pliku milestone'a (wiersz komórki `Wydania:`), nie w `docs/releases.md`; `releases[].issues[]` nie ma `path`.
- Publiczny rdzeń ignoruje `/docs/milestones/` i `/docs/releases.md` w `.gitignore`; inne projekty je śledzą (także przy `specs.tracked: false`).

Gdzie w kodzie: `milestones.parse_project`, `milestone_check` (graf, gotowość, `done`), `milestone_source.detect_source`, `milestone_cli.dashboard_fields`, `milestone_tracker.command`, `dashboard_attach`; skill `milestone` (PL i EN) i `feature/references/milestone-link.md`; kontrakt pól: `docs/dashboard-contract.md`, komendy: `docs/cli.md`.
