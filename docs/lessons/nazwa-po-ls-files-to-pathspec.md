---
title: "Argument `git ls-files -- <nazwa>` to pathspec, nie nazwa: odpowiedź może dotyczyć innego wpisu indeksu"
tags: [skillsync, git, pathspec, link, removal]
paths: ['skillsync_workflow/common.py', 'tests/test_skillsync_link_check.py']
source: "przebieg LINK-PATHSPEC (5.12), odtworzenie na 722ce4d3"
verified: 2026-12-05
---
Objaw: `link` usunął własny plik `note[1]`, bo w indeksie był link `note1` o tych samych bajtach; to samo dla `note*`, `note?` i nazwy będącej katalogiem w indeksie.
Przyczyna: argument po `--` git czyta jako wzorzec (glob i prefiks katalogu), a kod brał pierwszy rekord wyjścia i nie porównywał jego nazwy. `--literal-pathspecs` wyłącza glob, ale prefiks katalogu zostaje.
Reguła: gdy odpowiedź gita ma dotyczyć konkretnego pliku, szczególnie przed usunięciem, porównaj nazwę z rekordu `-z` z nazwą pliku (`ls-files -s -z` bez nazwy w argumentach i dopasowanie w bajtach).
Jak wykryć: test z plikiem `a[1]` obok śledzonego `a1` i z plikiem o nazwie katalogu z indeksu: `tests/test_skillsync_link_check.py`.
