---
title: "milestone check: untracked-files daje każdy plik w repo git bez commita, a poza gitem nie daje nic; wzorzec sprawdzaj poza gitem albo po commicie"
tags: [skillsync, milestone, git, tests, templates]
paths: ['skillsync_workflow/milestone_check.py', 'skillsync_workflow/milestone_cli.py', 'library/skills/milestone/references/format.md', 'tests/test_skillsync_milestone_skill.py']
---
Dowód: F6 przebiegu CORE-2100-MILESTONE (30.11): wzorzec pliku milestone'a ze skilla w katalogu bez gita dał `milestone check` PASS bez uwag, a ten sam wzorzec w świeżym `git init` bez commita dał po ostrzeżeniu `untracked-files` dla każdego pliku. `milestone_cli.untracked_paths` zwraca poza repozytorium `None`, więc kontrola milczy.

Reguła: sprawdzenie „wzorzec przechodzi czysto” (kod 0, zero uwag) rób w katalogu bez gita (jak `tests/test_skillsync_milestone_skill.py`, `GIT_CEILING_DIRECTORIES`) albo po commicie plików. Brak `untracked-files` poza gitem nie dowodzi, że pliki są śledzone; w projekcie ignorującym `docs/` ostrzeżenie jest oczekiwane.

Dotknięte obszary: testy wzorców skilla `milestone`, ręczne sprawdzenia w katalogach tymczasowych. Wiedza o funkcji: [milestones](../domain/milestones.md). Granice aktualności: do zmiany źródła listy nieśledzonych plików.
