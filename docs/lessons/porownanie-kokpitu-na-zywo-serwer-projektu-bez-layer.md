---
title: "Porównanie Kokpitu na żywo dwóch wersji: serwer rodzaju `project` z warstwą z `SKILLSYNC_CONFIG`, bo `--layer` i `--port` dają serwer standalone bez Historii"
tags: [testing, dashboard, verification, chrome, cdp, process]
paths: ['skillsync_workflow/dashboard/token.py', 'skillsync_workflow/dashboard/core.py', 'skillsync_workflow/dashboard/http.py']
source: 'CORE-2110-M3 F8 K10 2026-12-22: pierwsze dwa podejścia (standalone z --port, potem --page-port z --layer) nie pokazały Historii; dopiero serwer project z dwiema zakładkami'
verified: 2026-12-22
---
**Objaw:** zrzut `/?tab=history` wygląda jak strona startowa, a `/api/history` zwraca plany. Druga zakładka (worktree) dopisywana
zwykłym `dashboard serve` próbuje zamiast tego postawić własny serwer na 5140.

**Przyczyna:** Historia istnieje tylko przy więcej niż jednej zakładce (`app.js`: „one tab: no History”). Zakładki dopisują się wyłącznie
do serwera rodzaju `project`, a serwer z flagą `--port` albo z `--layer` jest zawsze `standalone` (`ServePlan` w `dashboard/token.py`).

**Reguła:**
- Każdą wersję uruchamiaj z własnym `HOME` i własnym `SKILLSYNC_CONFIG` (warstwa `core` z `path:` i `subdir: library` tej samej kopii),
  w trybie domyślnym z `--page-port N --prototype-port M --read-bind 127.0.0.1 --local-only`. Sprawdź `kind: project` w rejestrze pod tym `HOME`.
- Drugą zakładkę daje `git worktree add` w projekcie testowym i `dashboard serve` z worktree przy tym samym `HOME` i configu.
- Plan wybiera `localStorage` (`dashboard:plan`, przy wielu zakładkach `dashboard:plan:<tab>`), a strona czyta go tylko przy pełnym
  załadowaniu: przed zmianą widoku przez `#hash` przejdź na `about:blank`.
- Porównuj DOM, `innerText`, zrzuty i API; różnice ze środowiska (port originu prototypów, znaczniki czasu, kropka „Na żywo”) wypisz jawnie.

**Jak wykryć:** `/api/tabs` ma jedną zakładkę albo rejestr serwera ma `"kind": "standalone"`; w zrzucie Historii brak listy „Zakończone plany”.
Sterownik CDP bez zależności: `.skillsync/runs/2026-12-19-core-2110-m3/tools/k10_cdp.py`.
