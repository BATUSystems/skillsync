---
title: "Serwer uruchomiony w procesie testów oddaje handlery sygnałów: inaczej SIGTERM trafia w przypadkowy moduł"
tags: [skillsync, python, signals, tests, dashboard]
paths: ['skillsync_workflow/dashboard_http.py', 'tests/test_skillsync_stop_signals.py', 'tests/test_skillsync_console_close.py']
source: 'dashboard_http.py: _install_stop_handlers, _restore_stop_handlers; tests/test_skillsync_stop_signals.py: ServerGivesTheHandlersBackTests; commit 470bd485'
verified: 2026-12-13
---
**Objaw:** po teście serwera w długim procesie testów `SIGTERM` (np. z `timeout`) rzuca `KeyboardInterrupt` w zupełnie innym module.

**Przyczyna:** `dashboard serve` ustawiał handler `SIGTERM` (na Windows też `SIGBREAK`) i go nie przywracał. Robiły to też testy,
które wołały `_install_stop_handlers()` bez atrapy `signal.signal`.

**Reguła:** kod, który ustawia handler sygnału i może działać wewnątrz innego procesu, zapamiętuje poprzedni i przywraca go w
`finally` (handler spoza Pythona, `None`, wraca jako `SIG_DFL`). Test wołający instalację handlerów bezpośrednio podmienia
`signal.signal`. Atrapa `SIGTERM`, która nic nie robi, sprawia, że `timeout` nie zakończy zawieszonego biegu: dawaj `timeout -k`.

**Jak wykryć:** porównaj `signal.getsignal` przed testem i po nim dla `SIGTERM` i `SIGBREAK`; pierwsza zmiana nie pokazuje
wszystkich źródeł, więc po każdym teście przywracaj stan i mierz dalej.
