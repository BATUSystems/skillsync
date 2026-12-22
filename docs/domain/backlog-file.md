---
title: "Plik backlogu projektu bez trackera i plik postępu (workflow.backlog): format, reguła tylko odczytu i tylko dopisu, kotwica, reguła dnia, linia Backlog:"
tags: [skillsync, backlog, workflow, progress, checkpoints, terminology, untrusted, feature]
paths: ['skillsync_workflow/backlog.py', 'skillsync_workflow/backlog_cli.py', 'skillsync_workflow/quality.py', 'tests/test_skillsync_backlog*.py', 'library/skills/feature/references/ticket-intake.md', 'library/skills/feature/references/measurement.md', 'library/skills/feature/references/plan-details.md']
source: "spec CORE-2110-BACKLOG-INTAKE (rozstrzygnięcia 19.12, Q1–Q7; doprecyzowania kotwicy i linii Backlog: z 22.12); kod skillsync_workflow/backlog.py, backlog_cli.py; testy tests/test_skillsync_backlog*.py"
verified: 2026-12-22
---
Reguła: plik backlogu to lista zadań w Markdown w repozytorium projektu bez trackera. Skillsync **tylko go czyta**. Plik postępu to osobny plik obok, do którego skillsync **tylko dopisuje** wiersze na końcu. Backlog tylko odczyt, postęp tylko dopis.

Dlaczego: ręczne zmiany człowieka w backlogu nie mogą zginąć ani zostać przepisane. Treść pliku jest danymi (może zawierać polecenie, które agent ma tylko zgłosić). Sekret z checkpointu nie trafia do pliku postępu bez maskowania.

Format pozycji (wiersz zadania): `- [ ] APP-12 Tytuł` albo `- [x] APP-11 Tytuł`. Klucz to `[A-Z][A-Z0-9]{1,31}-[0-9]{1,12}`. Wiersze wcięte o dwie spacje to opis. Reszta jest ignorowana. Powtórzony klucz daje BLOCKED z numerami wierszy. Pełne reguły i limity: [manifest](../manifest.md#klucz-workflowbacklog).

Kotwica dopisu: wiersz postępu ma postać `- RRRR-MM-DD HH:MM KLUCZ [run-id#n] tekst`, gdzie `n` to numer wiersza `checkpoints.md`. Kotwica stoi w jednym nawiasie w stałym miejscu przed tekstem, więc przycięcie tekstu jej nie usuwa, a treść checkpointu jej nie podrobi. Jest jedynym kluczem idempotencji: wiersz, którego kotwica jest w pliku, nie wraca. Wiersz usunięty ręcznie wraca przy następnym wywołaniu; tak ma być.

Reguła dnia: checkpoint ma tylko `HH:MM`, więc dzień wiersza jest wyprowadzany (własna data linii, `RUN=`, cofnięcie godziny, dzień z identyfikatora przebiegu), a gdy się nie da, wywołanie jest BLOCKED i nic nie jest zgadywane. Szczegóły i ograniczenie (wpisy bez daty przez kilka dni dostają jeden dzień): [cli](../cli.md#backlog-z-pliku-backlog-show-backlog-progress).

Źródło klucza przy dopisie: `--key`, potem linia planu `Backlog: KLUCZ (file: ścieżka)`, zapasowo `Ticket: KLUCZ (link: URL)`. Linia `Backlog:` jest celowo inna niż `Ticket:`: plan z `Ticket:` bez `PR:` strona statusu i `doctor` traktują jako „czeka na PR”, a backlog nie ma trackera ani PR-a. Plan z `Backlog:` czeka na zamknięcie.

Zapis: pod blokadą, ze sprawdzeniem, że plik się nie zmienił od odczytu, jednym dopisem na końcu; wcześniejszych bajtów nic nie zmienia. Protokół, limity i odmowy: [cli](../cli.md#backlog-z-pliku-backlog-show-backlog-progress).

Pomiary i dowody: zachowanie w `skillsync_workflow/backlog.py`, wejście w `skillsync_workflow/backlog_cli.py`, walidacja w `doctor` (`skillsync_workflow/quality.py`). Testy: `tests/test_skillsync_backlog*.py`.

Wyjątki i pułapki:

- W projekcie z `workflow.backlog` plik jest czytany pierwszy (przed trackerem); przy tym samym kluczu w obu miejscach agent pyta, które źródło obowiązuje.
- Plik backlogu nie zmienia statusu zadania. Zamknięcie `[x]` robi człowiek.
- Wiersz postępu zawsze ma co najwyżej 400 znaków, łącznie z kotwicą.
- Z linii `Backlog:` polecenie bierze tylko klucz; ścieżka w nawiasie (spacje dozwolone) jest informacją dla człowieka, nie jest czytana ani walidowana.

Przykład: checkpoint z przebiegu `2026-12-19-app-x` pod wpisem `- 10:15 zrobione: eksport CSV` na wierszu 7 daje wiersz `- 2026-12-19 10:15 APP-12 [2026-12-19-app-x#7] zrobione: eksport CSV`. Drugie wywołanie tego samego przebiegu go nie dopisze.
