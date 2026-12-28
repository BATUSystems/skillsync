---
title: "Alarm „touched real Skillsync state dirs” w pełnym biegu: sprawcę ustal po polu `root` rejestru serwera i logu startu, nie po zbieżności czasu"
tags: [testing, guard, dashboard, flaky, process, evidence]
paths: ['tests/layers_helpers.py', 'skillsync_workflow/dashboard/token.py', 'skillsync_workflow/dashboard/detach.py']
source: 'CORE-2110-M3 F8 2026-12-22: tor Linux copy, dwa moduły czerwone (11:47, 12:59) od Kokpitów innego projektu; jedno przypisanie najpierw błędne (po samym czasie)'
verified: 2026-12-22
---
**Objaw:** w pełnym biegu pojedynczy moduł pada na strażniku stanu: nowy plik `~/.local/share/skillsync/dashboard/<hash>-<port>.json`
(albo log `<hash>-detach-…-<pid>.log`) w oknie testu. Moduł niczego tam nie zapisał, a powtórka na tej samej kopii jest zielona.

**Przyczyna:** `dashboard serve` każdego projektu na stacji (także Kokpit uruchomiony przez inną sesję) zapisuje rejestr serwera i log
startu w prawdziwym katalogu stanu. Migawka strażnika widzi to jak zapis testu. W M3 F8 oba alarmy dały Kokpity innego projektu; jeden
przypisałem najpierw innemu serwerowi tylko dlatego, że wystartował w tej samej minucie.

**Reguła:**
- Sprawcę wskazuj z pliku, nie z zegara: pola `root`, `pid`, `port`, `startedAt` z `<hash>-<port>.json` i ścieżka projektu z logu
  `<hash>-detach-…-<pid>.log`. Uwaga: `root` rejestru to katalog główny repozytorium (`commonDir`), więc serwer worktree widać pod nazwą
  głównego checkoutu; worktree pokazuje log startu i `cwd` procesu.
- Powtórz tylko dotknięte moduły na tej samej kopii i w tym samym środowisku; w RELEASE podaj `root`, PID i godzinę startu jako dowód.
- Własnego Kokpitu nie uruchamiaj w trakcie cudzego albo własnego pełnego biegu. Porównanie na żywo (np. K10) rób z izolowanym `HOME`
  i `SKILLSYNC_CONFIG` w katalogu tymczasowym: rejestr serwera trafia wtedy pod ten `HOME`.

**Jak wykryć:** komunikat strażnika wymienia ścieżkę pod `dashboard/`; `python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["root"])' <plik>`
oraz `ps -o pid,lstart,cwd -p <pid>` (dopóki proces żyje) albo nagłówek logu startu.
