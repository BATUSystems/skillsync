---
title: "Licznik `escalate` liczy rekordy problemu kroku, nie jedną usterkę: rundy review pod jedną nazwą kroku szybko dają `stop`"
tags: [skillsync, workflow, escalation, checkpoint, review, orchestrator]
paths: ['skillsync_workflow/escalation.py', 'skillsync_workflow/runs.py', 'library/skills/feature/references/claude.md', 'layers/core-en/skills/feature/references/claude.md']
source: .skillsync/runs/2026-12-19-core-2110-escalate (review E5 review/e5-review.md, uwagi 6 i 8); skillsync_workflow/runs.py `step_failures` i `_is_problem`; skillsync_workflow/escalation.py `is_stop`.
verified: 2026-12-22
---
**Objaw:** `escalate` zwraca `stop: true` po trzech wywołaniach, choć krok miał dwie prawdziwe porażki albo każda runda dotyczyła innej usterki.

**Przyczyna:** `failures` to liczba rekordów problemu kroku według `_is_problem` (FAIL, BLOCKED, NOT_RUN, `attempt > 1` i każdy rekord, który nie jest pierwszym rekordem kroku, także PASS). Sekwencja FAIL, PASS, FAIL daje 3. Licznik nie rozróżnia usterek: `cause_key` zawęża tylko wybór reguły, a nie liczenie. Rundy `code-review` zapisywane pod jedną nazwą kroku (`measurement.md`) liczą się tak samo jak ponowienia implementacji.

**Reguła:**
- `escalate` wołaj tylko przed ponowieniem kroku implementacyjnego po porażce, nie przed kolejną rundą review.
- `stop` przychodzi przy `failures ≥ max(3, 1 + największe after)` i tylko wtedy, gdy ostatni rekord kroku nie jest PASS. Reguła `after: n` podnosi sufit najwyżej do n+1.
- Kod 2 (`BLOCKED`) nie daje reguły ani `stop`: obowiązuje sufit 3 z `feature/SKILL.md`.

**Jak wykryć:**
- `python3 -m unittest tests.test_skillsync_escalation -k pass_in_the_middle` (FAIL, PASS, FAIL liczone jako problemy kroku).
- `skillsync escalate <projekt> --run <id> --step <krok> --json` pokazuje `records` i `failures`; `failures` bliskie `records` oznacza, że prawie każdy rekord kroku jest problemem.
