---
title: "Nowy moduł skillsync_workflow: wpis w scripts/packages.yaml w tym samym kroku, a w testach punktowych package_knowledge i import_graph"
tags: [skillsync, python, packages, imports, tests, smart-test, process]
paths: ['skillsync_workflow/*.py', 'scripts/packages.yaml', 'scripts/import_graph.py', 'tests/test_skillsync_package_knowledge.py', 'tests/test_skillsync_import_graph.py']
source: '.skillsync/runs/2026-12-19-core-2110-backlog-intake (plan, Wynik B3 i Progress B5; review b6-review.md B-m1); .skillsync/runs/2026-12-19-core-2110-escalate (test-run E5-fix/1)'
verified: 2026-12-22
---
**Objaw:** kroki dodające nowy moduł przechodzą testy punktowe, a pełny bieg pada na `package_knowledge` (moduł bez pakietu) albo `import_graph` (nowa krawędź w górę ponad pułap).

**Dowód:** ESCALATE E1 dodał `escalation.py`, BACKLOG B1–B2 `backlog.py` i `backlog_cli.py`; żaden test punktowy tych kroków nie obejmował strażników pakietów. Wada wyszła dopiero w B5: próba 1 FAIL `package_knowledge` (trzy moduły bez wpisu w `scripts/packages.yaml`), próba 2 FAIL `import_graph` (`backlog → testing.test_gate` przekroczyła pułap krawędzi w górę). Poprawka 9bcc9115: pakiet `workflow` i plan przebiegu przez `status._plans_of_run`. Gałąź ESCALATE bez tej poprawki dalej dawała `package_knowledge` 121 != 122 (test-run E5-fix/1).

**Reguła:**
- Nowy plik w `skillsync_workflow/` dostaje wpis w `scripts/packages.yaml` w tym samym commicie co sam moduł.
- Lista testów punktowych kroku z nowym modułem albo nowym importem między pakietami zawiera `tests.test_skillsync_package_knowledge` i `tests.test_skillsync_import_graph`, niezależnie od tego, co znajdzie grep po nazwach.
- Import, który przekracza pułap krawędzi w górę, rozwiązuj zmianą zależności (np. wspólny pomocnik w jądrze), a nie podniesieniem pułapu.

**Granice aktualności:** do czasu, gdy `skillsync smart-test` sam dołoży oba strażniki przy nowym pliku pakietu. Pokrewne: [dobór modułów grepem](dobor-modulow-testow-grepem-po-dotknietych-plikach.md), [przenosiny modułu do podpakietu](przeniesienie-modulu-do-podpakietu-alias-i-slepe-narzedzia.md).
