---
title: Rozwijanie listy skilli (alias, towarzysze, tagi, profile)
tags: [skillsync, skills, feature, expansion]
paths: ['skillsync_workflow/projectcfg.py', 'skillsync_workflow/cli.py', 'skillsync_workflow/common.py', 'skillsync_workflow/maintenance.py', 'skillsync_workflow/catalog.py']
source: odczyt skillsync_workflow/projectcfg.py:expand_skills i skillsync_workflow/common.py:expand_project_skills (common.py:1175, conditional_skill_alias common.py:1134); tests/test_skillsync_dispatch.py, skill-profiles.yaml 2026-10-21; skillsync_workflow/common.py:1131-1150 (alias warunkowy) 2026-11-11
verified: 2026-12-29
---
Reguła: `manifest.skills` jest rozwijane do jednej listy wspólnej dla wszystkich hostów (Copilot, Claude, Codex, Cursor): nazwy, `@tag` (z `config.tags`), wildcardy `*`/`?`, skille profili,
alias `agentflow` → `feature` (gdy `feature` istnieje w bibliotece) i — gdy lista zawiera `feature` lub `agentflow` — towarzysze `WORKFLOW_COMPANIONS`
(rdzeń: `workflow`, `pre-implement`, `smart-test`, `bugfix`, `codereview`; tylko istniejące w bibliotece). Pozostałe skille workflow (`workflow-retro`, `task-claim`, `workflow-upgrade`,
`skill-profiles`, `project-guard`, `dispatch`, `ci-stabilize`, `tracker-workflow`) dostarcza profil `workflow-extended`, włączany w manifeście.

Dlaczego: jeden skill-wejście (`feature`) ma zasilać cały pakiet workflow bez wypisywania go w każdym manifeście; alias zapewnia ciągłość po zmianie nazwy `agentflow` → `feature`.

Wyjątki i przykłady:
- **Dwie implementacje**: `skillsync_workflow/projectcfg.py:expand_skills` (wejście: `LayerSet` albo katalog `skills` owinięty w `LayerSet`, `projectcfg.py:124-128`; `tags` jako argument) i `skillsync_workflow/common.py:expand_project_skills` (wejście: `LayerSet`; `tags` z configu maszyny, `common.py:1180-1181`). Obie budują zbiór dostępnych skilli (wzorce, aliasy, towarzysze) tylko z katalogów z `SKILL.md` (`projectcfg.py:124-128` przez `layers.py:1082-1087`; `common.py:1184`); nazwy wpisane jawnie przechodzą bez tego warunku.
  Stałe (`WORKFLOW_SKILL`, `LEGACY_WORKFLOW_SKILL`, `WORKFLOW_COMPANIONS`, `REMOVED_SKILL_ALIASES`) są zduplikowane w obu plikach. Zmiana reguł = obie implementacje; zgodność pilnują `SharedConstantsTests` i `ExpandSkillsTests`.
- Tagi pochodzą z `~/.config/skillsync/config.yaml` (per maszyna), nie z biblioteki.
- Profile (`workflow.skill_profiles.selected`, domyślnie `core`, `testing`; dawny `delivery` wchłonął `workflow-extended`) dodają skille do jawnej listy; `selected: []` to opt-out. Profil z nieistniejącym skillem → błąd.
- Alias warunkowy `status-board` → `dashboard` (`common.py:CONDITIONAL_SKILL_ALIASES`, `conditional_skill_alias`): wpis rozwija się do `dashboard` tylko wtedy, gdy żadna warstwa nie ma skilla `status-board`, a `dashboard` jest dostępny; warstwa, która nadal dostarcza `status-board`, zachowuje go wraz z linkami. Jedna logika w `common.py`, używana przez `projectcfg.py:expand_skills` i `expand_project_skills`.
- `doctor` ostrzega o `agentflow` w `skills:` (przestarzałe), ale nadal go akceptuje.

Gdzie w kodzie: `skillsync_workflow/projectcfg.py:expand_skills`, `projectcfg.py:has_feature`, `skillsync_workflow/common.py:expand_project_skills`, `skillsync_workflow/common.py:resolve_profile_skills` (definicja; `skillsync_workflow/maintenance.py` importuje ją i `_name` z `common` i trzyma te nazwy jako trwały re-eksport). `expand_project_skills` i `resolve_profile_skills` leżą w `common`; `projectcfg.expand_skills` importuje `resolve_profile_skills` z `common` leniwie (`projectcfg.py:116`), a `catalog.py` bierze ją z `common`. Nazwa `cli.expand_skills` jest aliasem do `projectcfg.expand_skills` (`cli.py:23-24`).
