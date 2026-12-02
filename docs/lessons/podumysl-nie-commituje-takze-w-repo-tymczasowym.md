---
title: "Granica commitu podumysłu nie patrzy na repozytorium: git add -A i commit są odmawiane także w repo tymczasowym, więc scenariusze z worktree buduje test Pythona albo runner"
tags: [skillsync, hooks, subagent, git, worktree, tests, guard-commands]
paths: ['library/hooks/guard-commands.py', 'tests/test_skillsync_milestone_skill.py', 'tests/test_skillsync_milestone_source.py']
---
Dowód: F6 przebiegu CORE-2100-MILESTONE (30.11, karta B): implementer skilla `milestone` chciał sprawdzić na żywo zachowanie komend w powiązanym worktree, klonie i repo bare. Hak `guard-commands.py` (`--subagent-commit deny`) odmówił `git add -A` w katalogu tymczasowym poza projektem, a bez commita nie ma `git worktree add`. Opis zachowania w skillu oparto na kodzie (`milestone_cli._source_of`, `milestone_source.detect_source`) i testach F3.

Reguła: granica podumysłu (`subagent_violation`) ocenia samą komendę (`git commit|push|reset|stash|clean|…`, `git add -A|--all|.`), nie katalog ani repozytorium, w którym działa. Scenariusz wymagający commita albo worktree w repo tymczasowym zlecasz od razu jako test Pythona (git w procesie testu nie przechodzi przez hak) albo runnerowi lub sesji głównej; nie planujesz go jako ręcznego sprawdzenia podumysłu. `git add <jawna ścieżka>` nie jest odmawiane, ale samo nie daje commita.

Dotknięte obszary: zlecenia implementerów i test-writerów ze sprawdzeniami na żywo w gicie; `library/hooks/guard-commands.py` (K6). Granice aktualności: do zmiany granicy tak, by rozróżniała repozytorium projektu od tymczasowego (dziś to świadomie barierka przed pomyłką, nie granica bezpieczeństwa).
