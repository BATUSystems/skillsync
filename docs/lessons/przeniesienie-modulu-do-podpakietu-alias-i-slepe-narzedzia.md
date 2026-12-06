---
title: "Przenosiny modułu do podpakietu: płaski glob ślepnie, narzędzia statyczne nie widzą aliasu, a alias ładuje cel w find_spec"
tags: [skillsync, python, imports, packages, refactor, tests, threads]
paths: ['skillsync_workflow/__init__.py', 'skillsync_workflow/testing/**', 'scripts/packages.yaml', 'scripts/import_graph.py', 'scripts/merge_modules.py', 'tests/package_sources.py', 'tests/test_skillsync_testing_aliases.py']
source: '.skillsync/runs/2026-12-05-core-2600-m1 (rename-map/report.md, review kodu 5.12); .skillsync/runs/2026-12-05-core-2800-m2 (f3-report.md, Odkrycia 1–2); tests/test_skillsync_testing_aliases.py'
verified: 2026-12-06
---
**Objaw:** po `git mv` modułów do podkatalogu testy dalej są zielone, choć część strażników niczego już nie sprawdza.

**Przyczyny i reguły:**
- Strażnik z `glob('*.py')` po pakiecie nie widzi podkatalogów. Pliki pakietu bierz z `tests/package_sources.py` (przegląd rekurencyjny).
- Alias starej nazwy w `sys.meta_path` jest niewidoczny dla `merge_modules` (dobór testów), `import_graph` (granice) i asercji
  „moduł nie został załadowany”. Cały kod repo, także testy, przechodzi na nowe nazwy w tym samym commicie, a strażnik
  zabrania starych (`test_skillsync_testing_aliases.NoOldNameInTheRepository`). Zgodność starych nazw dowodzi osobny test.
- Nagrane dane też znają stare nazwy: mapa ładowań sprzed przenosin nie wskazałaby żadnego testu modułu pod nową nazwą, więc reguła
  `loads` w `merge_modules` tłumaczy je własną tabelą (`MOVED_TO`, `MOVED_PACKAGES`), równość z aliasem pilnuje test.
- Asercja negatywna ze starą nazwą w napisie przechodzi pusto: po przepięciu pokaż mutacją, że potrafi paść.
- Alias musi dawać ten sam obiekt: wyszukiwacz na początku `sys.meta_path` (inaczej drugi egzemplarz przez `__path__` albo pusty
  pakiet z pozostałego `__pycache__`), podmiana `sys.modules[stara]` w `exec_module`.
- Cel importuj w `find_spec`, nie w `exec_module`: inaczej na 3.11 drugi wątek bierze pustą zaślepkę z `sys.modules`
  (`ImportError: cannot import name`), a `find_spec` brakującej nazwy zwraca spec zamiast `None`.
- Reguła `path` w `scripts/merge_modules.py` (`select`) dla pliku w podpakiecie wymaga pełnej ścieżki w napisie albo dwóch osobnych
  napisów: samej nazwy pliku i nazwy folderu bezpośredniego. Strażnik z kluczem `'plik.py'` albo `'podpakiet/plik.py'` wypada z doboru po cichu, a test dalej jest zielony
  (w przenosinach `strerror_guard` tak wypadł). Reguła: w strażniku wpisuj pełną ścieżkę (`skillsync_workflow/security/leakguard.py`)
  albo stałą z pełną ścieżką.
- `try/except ImportError` wokół importu przeniesionego modułu zamienia literówkę w nazwie w cichy brak zabezpieczenia: wywołanie
  przechodzi bez błędu, a ochrona (np. ACL na Windows) znika. Alias tego nie wykryje, bo dotyczy tylko starych nazw. Reguła: importuj
  przeniesiony moduł bez `try` albo sprawdź w teście, że ochrona działa; mutacja nazwy importu ma dać FAIL. Źródło: `skillsync_workflow/prototype_server.py`
  (`winacl`), `skillsync_workflow/dashboard_token.py` (`_restrict`: literówka dałaby plik tokenu bez ACL, a testy podmieniają tę funkcję,
  więc pilnuje tego tylko statyczne sprawdzenie nazw), `tests/e2e/prototype/env.py`.

**Jak wykryć:** `grep -rnF "glob('*.py')" tests scripts` oraz `python3 -m unittest tests.test_skillsync_testing_aliases`.
Dla przenoszonego pliku porównaj wybór testów `merge_modules` (`select`) przed i po zmianie, a w kodzie szukaj `except ImportError`
obok importów przeniesionych modułów: `grep -rn -B2 "except ImportError" skillsync_workflow tests`.
