---
title: "Walidator formatu planu musi czytać plan parserami strony statusu: nagłówek po `## Progress` i `## Progress notes` ukrywają kroki"
tags: [skillsync, plan, parser, dashboard, progress, validator, format]
paths: ['skillsync_workflow/plan_format.py', 'skillsync_workflow/dashboard.py', 'skillsync_workflow/checkpoint_log.py', 'skillsync_workflow/plan_phases.py', 'library/skills/feature/references/plan-details.md', 'tests/test_skillsync_plan_format.py']
source: "próba K10 walidatora F1–F6 na 152 istniejących planach (2026-12-01, przebieg 2026-12-01-core-2400-plannew): 68 nagłówków `## Wynik` po `## Progress`, 164 linie pól wyboru poza `dashboard.STEP_RE`, 40 planów bez `## Progress`; `plan_format.py` (reguła F4, komunikat `f4Page`)"
verified: 2026-12-01
---
Objaw: plan wygląda poprawnie, a strona statusu pokazuje zero kroków albo inne kroki niż sekcja `## Progress`.
Przyczyna: strona statusu czyta kroki parserem `dashboard.parse_progress`, który (1) bierze pierwszy nagłówek zaczynający się od `progress` (więc `## Progress notes` przed `## Progress` przejmuje sekcję), (2) kończy sekcję na następnym nagłówku poziomu 2 (więc `## Wynik` dopisane po `## Progress` odcina to, co stoi niżej), (3) przyjmuje tylko linie `- [ ] <id> <tytuł>` (id: najwyżej trzy litery, potem cyfra; inne linie z polem wyboru są pomijane) i (4) ma własną regułę bloków kodu. Czytanie planu osobnym regexem rozjeżdża się z tym, co widzi człowiek.
Reguła: walidator formatu planu (`plan_format.plan_violations`) nie ma własnego parsera kroków: reguła F4 woła `dashboard.parse_progress` i porównuje wynik z sekcją `## Progress`; rozbieżność to osobny komunikat (`f4Page`). Plan stawia `## Wynik` nad `## Progress`, a `## Progress` jest ostatnią sekcją. Nowa składnia kroku trafia do parsera strony i do walidatora jednocześnie; test wiążący (iloczyn wariantów płotów i nagłówków) pilnuje, że plan z PASS ma na stronie te same kroki.
Jak wykryć: `skillsync plan check <projekt> <plik>` (F4) albo porównaj `plans[].steps` z `skillsync status --json` z listą `- [ ]` w planie. Znane ograniczenie: wcześniejsze `## Progress notes` z polami wyboru nie jest zgłaszane, gdy strona pokazuje dokładnie jego kroki.
