---
title: Rozwijanie skilli ma dwie implementacje
tags: [skillsync, skills, expansion, tests]
paths: ['skillsync_workflow/projectcfg.py', 'skillsync_workflow/common.py', 'tests/test_skillsync_dispatch.py']
---
Dowód: `skillsync_workflow/projectcfg.py:expand_skills` (generator; wejście `LayerSet` albo katalog `skills` owinięty w `LayerSet`, `tags` jako argument; wymaga `SKILL.md`, `projectcfg.py:124-128`) i `skillsync_workflow/common.py:expand_project_skills` (workflow; wejście `LayerSet`, `tags` z configu maszyny; wymaga `SKILL.md`, `common.py:1184`) rozwijają `skills:` niezależnie.
Stałe `WORKFLOW_SKILL`, `LEGACY_WORKFLOW_SKILL`, `WORKFLOW_COMPANIONS` i `REMOVED_SKILL_ALIASES` są zduplikowane w obu plikach (`projectcfg.py:19-24`, `common.py:1123-1127`).
Zmiana tylko jednej strony daje rozjazd: `link` instaluje inny zestaw skilli niż ten, który waliduje `doctor`.

Reguła: każdą zmianę reguł rozwijania (alias, towarzysze, tagi, wildcardy, profile) wprowadzaj w obu implementacjach i uruchom `tests/test_skillsync_dispatch.py`
(`SharedConstantsTests`, `ExpandSkillsTests`) — pilnują zgodności stałych i wyników. Nowy import z pakietu w `skillsync_workflow/projectcfg.py` wg reguły importów z [development](../development.md#reguły-zmian-w-kodzie) (na poziomie modułu tylko `boundary`, `claude_manifest`, `common`; reszta w funkcji).

Dotknięte obszary: `skillsync_workflow/projectcfg.py`, `skillsync_workflow/common.py` (profile: `resolve_profile_skills`, re-eksport w `skillsync_workflow/maintenance.py`). Granice aktualności: do czasu wydzielenia jednej wspólnej implementacji.
