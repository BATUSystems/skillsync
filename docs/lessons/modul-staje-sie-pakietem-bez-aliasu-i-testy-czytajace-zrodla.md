---
title: "Moduł, którego nazwa staje się pakietem: bez aliasu, z `__getattr__`, nazwą lokalną i z testami czytającymi źródła po ścieżce"
tags: [skillsync, python, imports, packages, refactor, tests, mock, ci]
paths: ['skillsync_workflow/__init__.py', 'skillsync_workflow/dashboard/__init__.py', 'scripts/merge_modules.py', 'scripts/import_graph.py', 'tests/test_skillsync_testing_aliases.py', 'tests/test_skillsync_import_graph.py', '.github/workflows/ci.yml']
source: '.skillsync/runs/2026-12-19-core-2110-m3 (f4, f5/README.md: pełny bieg na trzech systemach, powtórka dwóch modułów); skillsync_workflow/dashboard/__init__.py; tests/test_skillsync_feedback_route.py; tests/test_skillsync_language_command.py'
verified: 2026-12-22
---
**Objaw:** po przeniesieniu `dashboard.py` do `dashboard/core.py` (2.11.0) wybór testów i testy punktowe były zielone,
a pełny bieg dał po 2 błędy na każdym systemie. Do tego jedno przepisanie importów skleiło importy wielowierszowe w jedną linię.

**Przyczyny i reguły:**
- Nazwa modułu, która staje się pakietem, nie może być aliasem: `skillsync_workflow.dashboard` jest już pakietem. `__init__.py`
  zostaje pusty poza docstringiem (lekkie moduły ładują się bez `core`) i ma `__getattr__`, który na atrybut dawnego modułu rzuca
  `AttributeError` z nową nazwą. Forma `from skillsync_workflow.dashboard import build_status` tej nazwy nie pokaże: Python zamienia
  błąd `__getattr__` na ogólny `ImportError` („cannot import name”), więc nowa nazwa musi stać w `upgrading.md` i CHANGELOG. Przekierowanie atrybutów zmieniłoby po cichu cel `mock.patch('skillsync_workflow.dashboard.X')`:
  łatka trafiłaby w pakiet, a kod czytałby `core`.
- Importy przepinaj z zachowaniem nazwy lokalnej (`from .dashboard import core as dashboard`, `from . import http as dashboard_http`),
  wtedy ciała funkcji i `mock.patch.object(dashboard, …)` się nie zmieniają. Przepisanie po tekście skleja importy wielowierszowe:
  importy względne przepisuj przez `ast` z zachowaniem układu linii, a tekstowo tylko nazwy absolutne i ścieżki w napisach.
- Kod w napisach (fragmenty uruchamiane w podprocesie testu) nie jest importem: `ast` ich nie widzi, strażnik starych nazw musi
  sprawdzać też napisy (`IN_STRING`, `FROM_IN_STRING`) i łańcuch atrybutów dawnego modułu.
- `merge_modules` musi wiedzieć, że zmiana dawnego pliku to zmiana nowego (`BECAME_PACKAGE`); inaczej zmiana `dashboard.py` przed
  przenosinami nie wybiera testów `dashboard.core`.
- Test czytający źródło po ścieżce wypada z doboru testów, bo nie importuje przenoszonego modułu. Tu: `feedback_route` liczył katalog
  i18n od `srv.__file__` (moduł zszedł poziom niżej), `language_command` czytał `skillsync_workflow/servers.py`. Reguła: katalog danych
  bierz ze stałej produktu (`i18n.CATALOG_DIR`), nie z `__file__` modułu; przed pełnym biegiem szukaj starych nazw plików w napisach testów.
- Polecenia `py_compile` wyliczają podkatalogi jawnie: nowy podpakiet dopisz w `ci.yml`, `CONTRIBUTING.md`, `docs/development.md` i w źródle
  instrukcji repo w bibliotece (PL, EN i wpis locka `core-en`), inaczej składnia nowego katalogu nie jest sprawdzana.
- Moduł, z którego wynosisz kod, nie może przy imporcie dopisywać do obiektów nowego modułu. Tu `dashboard/core.py` dopisywał
  `Run:` i `Date:` do `plan_text.HEADER_ALIASES`: `parse_header` bez załadowanego Kokpitu (np. `status`) czytał `run` i `date`
  zamiast `przebieg` i `data`, a przy `Run: A` przed `Przebieg: B` brał B. Testy tego nie widziały, bo w jednym procesie `unittest`
  ktoś zawsze załadował `core`. Reguła: dopiski stoją przy definicji, a test porównuje wynik w świeżym procesie bez Kokpitu i z nim.
- Stała przeniesiona do nowego modułu i importowana z powrotem po nazwie ma dwa wiązania (`DOC_SETTLE_NS`, `DOC_CACHE_MAX`,
  `PLAN_CACHE_MAX`, `HEADER_BYTES` w `dashboard.core` i `plan_docs`/`plan_text`). Łatka jednego wiązania nie zmienia tego, co czyta drugi
  moduł: test łata moduł, który stałą czyta (tu oba), a nowy kod czyta ją z modułu definicji.
- Mutacja `compat` (import na poziomie modułu dopisany do krawędzi z importem leniwym) nie zmienia flagi `lazy` krawędzi (leniwa, gdy
  choć jeden import jest leniwy). Asercja ma sprawdzać odrzucenie wpisu (`violations`), nie `lazy`.

**Jak wykryć:** `grep -rn "__file__" tests | grep -i parent` i `grep -rnE "'(<stare nazwy plików>)'" tests` przed pełnym biegiem;
`python3 -m unittest tests.test_skillsync_testing_aliases tests.test_skillsync_merge_modules tests.test_skillsync_import_graph`;
`grep -rn "py_compile skillsync " .github CONTRIBUTING.md docs library layers` po dodaniu podkatalogu; dopiski do obcych obiektów przy
imporcie: przegląd `ast` instrukcji poziomu modułu (przypisanie do `X[…]`/`X.attr` albo `X.append/update/add/…` na nazwie importowanej).
