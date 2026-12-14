---
title: 'Windows: gołe os.replace lub os.rename pliku, który czyta działający serwer, kończy komendę odmową; strażnik wymaga retry_transient albo powodu'
tags: [skillsync, python, windows, atomic-write, concurrency, dashboard, prototype, tests]
paths: ['skillsync_workflow/quality.py', 'skillsync_workflow/feedback.py', 'skillsync_workflow/prototype.py', 'skillsync_workflow/cli.py', 'skillsync_workflow/locks.py', 'tests/test_skillsync_replace_guard.py', 'tests/test_skillsync_replace_retry_writers.py']
source: 'REPLACE-AUDIT i REPLACE-RETRY-2 (13.12): audyt gołych podmian po flake 500 przy archiwizacji planu (FLAKE-UPS)'
verified: 2026-12-13
---
**Objaw:** na Windows komenda CLI (`readiness`, `prototype accept --offer`, `feedback draft|preview|send`, `prototype question migrate`, `push` zapisujący assety dashboardu warstwy) kończy się `PermissionError` („Access is denied”), gdy w tej samej chwili strona statusu albo serwer prototypów czyta zapisywany plik. Gdy pisze sam serwer, wychodzi z tego HTTP 500.

**Przyczyna:** `os.replace` i `os.rename` na pliku otwartym przez inny wątek Windows odrzuca na chwilę; POSIX podmienia bez błędu. Observer dashboardu robi tylko `os.stat`, ale wątki żądań otwierają pliki, budując stronę po każdej zmianie, więc zapis zaraz po innym zapisie trafia na czytelnika.

**Reguła:** podmiana pliku, który może czytać działający serwer, idzie przez `retry_transient(lambda: os.replace(...))` z leniwym `from .locks import retry_transient`. `tests/test_skillsync_replace_guard.py` znajduje (AST) każde gołe `os.replace`/`os.rename` w `skillsync_workflow` i wymaga wpisu w `BARE` z powodem, dlaczego żaden serwer pliku nie czyta; wpis bez gołego wywołania też jest błędem. Test regresji jak w `tests/test_skillsync_replace_retry_writers.py`: `locks._WINDOWS=True` i `os.replace`, który odmawia raz albo zawsze.

**Jak wykryć:** czerwony `test_skillsync_replace_guard` z listą `plik:funkcja`; przy decyzji „owinąć czy wpisać do `BARE`” sprawdź, czy plik jest na liście `_own_files` w `dashboard_http.py` albo czyta go `prototype_server.py`.
