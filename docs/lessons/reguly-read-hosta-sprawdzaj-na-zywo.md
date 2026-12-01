---
title: "Reguły Read w permissions.deny działają inaczej niż opis w dokumentacji hosta: odmawiają też ls i stat, w sandboxie blokują ładowanie .env"
tags: [skillsync, claude-code, permissions, secrets, sandbox, testy]
paths: ['skillsync_workflow/guardhook.py', 'skillsync_workflow/data/secret-files.json', 'docs/security.md']
source: 'przebieg 2026-11-30-core-2101-a9, próba A-0 (Claude Code 2.1.332, Linux, reguły wpisane ręcznie, atrapy z kanarkiem, 2026-11-30)'
verified: 2026-12-01
---
**Objaw:** dokumentacja hosta wymienia dla reguł `Read(…)` w `Bash` komendy `cat`, `head`, `tail`, `sed`, `tee` i przekierowania. Próba na żywo pokazała więcej: odmowę także dla `grep <plik>`, `base64`, `ls` i `stat`, bez rozróżniania wielkości liter; `git show :.env` przechodził. Przy włączonym sandboxie nie działało też ładowanie `set -a; . ./.env`.

**Przyczyna:** zakres rozpoznawanych komend i zachowanie sandboxa należą do hosta i nie są w całości opisane; mogą się zmieniać z wersją.

**Reguła:**
- Zanim oprzesz kryterium na zachowaniu reguł hosta, sprawdź je próbą na żywo: podstawiony `HOME` i `CLAUDE_CONFIG_DIR`, atrapy z losowym kanarkiem, w każdej sesji kontrola dodatnia.
- Wynik klasyfikuj z `tool_result`: odmowa reguły, odmowa haka, odmowa modelu, brak zgody na narzędzie, treść przeczytana. Tylko odmowa reguły albo haka potwierdza blokadę.
- Obserwację zapisuj z wersją hosta; czego nie sprawdzono, to jawna granica. Próba na regułach ręcznych nie dowodzi działania reguł generowanych.

**Jak wykryć:** porównaj zapis próby (przypadek, oczekiwane, zastane) z dokumentacją hosta po aktualizacji wersji.
