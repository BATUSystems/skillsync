---
title: "Przenosiny modułu do podpakietu: płaski glob ślepnie, narzędzia statyczne nie widzą aliasu, a alias ładuje cel w find_spec"
tags: [skillsync, python, imports, packages, refactor, tests, threads]
paths: ['skillsync_workflow/__init__.py', 'skillsync_workflow/testing/**', 'scripts/packages.yaml', 'scripts/import_graph.py', 'scripts/merge_modules.py', 'tests/package_sources.py', 'tests/test_skillsync_testing_aliases.py']
source: '.skillsync/runs/2026-12-05-core-2600-m1 (rename-map/report.md, review kodu 5.12); tests/test_skillsync_testing_aliases.py'
verified: 2026-12-05
---
**Objaw:** po `git mv` modułów do podkatalogu testy dalej są zielone, choć część strażników niczego już nie sprawdza.

**Przyczyny i reguły:**
- Strażnik z `glob('*.py')` po pakiecie nie widzi podkatalogów. Pliki pakietu bierz z `tests/package_sources.py` (przegląd rekurencyjny).
- Alias starej nazwy w `sys.meta_path` jest niewidoczny dla `merge_modules` (dobór testów), `import_graph` (granice) i asercji
  „moduł nie został załadowany”. Cały kod repo, także testy, przechodzi na nowe nazwy w tym samym commicie, a strażnik
  zabrania starych (`test_skillsync_testing_aliases.NoOldNameInTheRepository`). Zgodność starych nazw dowodzi osobny test.
- Nagrane dane też znają stare nazwy: mapa ładowań sprzed przenosin nie wskazałaby żadnego testu modułu pod nową nazwą, więc reguła
  `loads` w `merge_modules` tłumaczy je własną tabelą (`MOVED_MODULES`, `MOVED_PACKAGE`), równość z aliasem pilnuje test.
- Asercja negatywna ze starą nazwą w napisie przechodzi pusto: po przepięciu pokaż mutacją, że potrafi paść.
- Alias musi dawać ten sam obiekt: wyszukiwacz na początku `sys.meta_path` (inaczej drugi egzemplarz przez `__path__` albo pusty
  pakiet z pozostałego `__pycache__`), podmiana `sys.modules[stara]` w `exec_module`.
- Cel importuj w `find_spec`, nie w `exec_module`: inaczej na 3.11 drugi wątek bierze pustą zaślepkę z `sys.modules`
  (`ImportError: cannot import name`), a `find_spec` brakującej nazwy zwraca spec zamiast `None`.

**Jak wykryć:** `grep -rnF "glob('*.py')" tests scripts` oraz `python3 -m unittest tests.test_skillsync_testing_aliases`.
