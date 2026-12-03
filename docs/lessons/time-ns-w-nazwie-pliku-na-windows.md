---
title: "time_ns() i PID w nazwie pliku nie dają unikalności: zegar Windows stoi przez kilka wywołań"
tags: [skillsync, python, windows, time, files, o_excl]
paths: ['skillsync_workflow/dashboard_detach.py', 'tests/test_skillsync_dashboard_detach.py']
source: 'kod skillsync_workflow/dashboard_detach.py (_next_stamp, open_log, NAME_TRIES); testy LogTests w tests/test_skillsync_dashboard_detach.py; bieg Windows 2026-12-02 (FileExistsError w LogTests)'
verified: 2026-12-03
---
**Objaw:** dwa szybkie wywołania w jednym procesie kończą się na Windows `FileExistsError` przy `O_EXCL`; test bywa niestabilny lokalnie, a w CI przechodzi.

**Przyczyna:** `time.time_ns()` ma jednostkę nanosekund, ale nie taką rozdzielczość: kolejne odczyty mogą zwrócić tę samą wartość, a PID jest ten sam.

**Reguła:**
- Nazwa, która ma być unikalna i sortować się w kolejności tworzenia: znacznik `max(time_ns(), najnowszy istniejący + 1)`, a przy `O_EXCL` ograniczone ponowienie ze znacznikiem + 1. Przyrostek (`-1`) psuje kolejność: `-` sortuje się przed `.`.
- Dowiązania nie licz do maksimum i nie ponawiaj po nim: podłożony link ma dać odmowę.

**Jak wykryć:** test z zamrożonym zegarem (`mock.patch.object(<moduł>.time, "time_ns", lambda: 7)`) i kilkoma wywołaniami; nie zależy od szybkości maszyny.
