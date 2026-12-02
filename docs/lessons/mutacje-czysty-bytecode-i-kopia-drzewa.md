---
title: "Mutacje bez czystego bytecode dają fałszywe wyniki, a po ubiciu procesu mutacja zostaje w drzewie roboczym"
tags: [skillsync, tests, mutation, pycache, worktree, evidence, agents]
paths: ['tests/test_skillsync*.py', 'library/hooks/*.py', '.skillsync/runs/**/*mutations*']
source: 'przebieg 2026-11-30-core-2101-a9, kroki A-1 i A-2 (2026-12-01): biegi mutacji i przywrócenie pliku haka z czystej kopii po przerwanym biegu'
verified: 2026-12-01
---
**Objaw:** wyniki mutacji nie odpowiadały zmienionemu kodowi, a po awarii sesji w pliku haka w worktree został wstrzyknięty błąd (warunek bez jednej opcji), choć skrypt mutacji przywracał plik w `finally`.

**Przyczyna:** (1) bieg testów czytał skompilowany bytecode z wcześniejszej wersji pliku. (2) `finally` nie wykonuje się, gdy proces zostaje ubity (awaria sesji, limit pamięci, SIGKILL), więc mutacja wykonywana w drzewie roboczym zostaje w nim.

**Reguła:**
- Każdy bieg mutacji ma `PYTHONDONTWRITEBYTECODE=1` i pusty `PYTHONPYCACHEPREFIX` (świeży katalog).
- Mutacje biegną w osobnej kopii drzewa poza worktree; plik w worktree nie jest zmieniany.
- Po przerwanym biegu porównaj plik z czystą kopią albo `git diff`, zanim cokolwiek uznasz za dowód lub zacommitujesz.

**Jak wykryć:** `git diff` po biegu pokazuje obce linie; skrót pliku różni się od skrótu zapisanego w raporcie kroku.
