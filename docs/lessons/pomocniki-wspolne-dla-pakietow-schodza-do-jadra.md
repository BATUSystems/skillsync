---
title: "Pomocnik wspólny dla pakietów schodzi do jądra; warstwa poleceń zależna od configu maszyny zostaje w pakiecie, który config zna; mock.patch na starej nazwie nie dotyka kodu z jądra"
tags: [skillsync, python, imports, packages, refactor, tests, mock, links]
paths: ['skillsync_workflow/fsutil.py', 'skillsync_workflow/layers.py', 'skillsync_workflow/leakguard_cli.py', 'skillsync_workflow/security/leakguard.py', 'skillsync_workflow/boundary.py', 'tests/test_skillsync_layers_merge.py']
source: "CORE-2900-M2-LAYEREDGE: skillsync_workflow/fsutil.py:133-191 (path_case_key, is_link, clean_path), skillsync_workflow/layers.py:34 (przypisania pod starymi nazwami), skillsync_workflow/security/leakguard.py:25-29 (import z jądra), skillsync_workflow/leakguard_cli.py:58-61 (import leniwy z layers), skillsync_workflow/boundary.py:68 (inna is_link); docs/development.md, „Podmiana starej nazwy nie działa po przeniesieniu”, pozycja 17"
verified: 2026-12-06
---
**Objaw:** po przeniesieniu pomocnika z `layers` do jądra `mock.patch('skillsync_workflow.layers.is_link', ...)` przechodzi bez błędu,
a kod, który go używa (np. strażnik wycieków), dalej woła oryginał. Test z tą podmianą jest zielony i niczego nie dowodzi.

**Przyczyny i reguły:**
- Przypisanie `layers.is_link = fsutil.is_link` tworzy drugą nazwę tego samego obiektu. Moduł `security/leakguard.py` importuje
  `is_link` z `fsutil` i trzyma własną referencję; podmiana w `layers` nie dociera do jego wywołań. Reguła: podmieniaj nazwę,
  którą czyta testowany kod (`skillsync_workflow.security.leakguard.is_link` albo `skillsync_workflow.fsutil.is_link`, zależnie
  od miejsca importu). Zwykłe przypisanie nie rzuca wyjątku, więc `mock.patch` na starej nazwie nie zgłasza, że trafił w próżnię.
- Pomocnik współdzielony przez pakiety idzie do jądra (`fsutil`), a nie do pakietu, który go dotąd trzymał. Jądro nie importuje
  wyżej, więc to jedyny kierunek, który przechodzi `strict`.
- Warstwa poleceń zależna od konfiguracji maszyny (parsery, wyjście, odczyt configu) zostaje w pakiecie, który config zna:
  `leakguard_cli` (pakiet `generator`) czyta `layers.leakguard_inputs` leniwie. `security` dostaje gotowe dane wejściowe.
  Przeniesienie tej części do `security` albo jądra dałoby krawędź w górę.
- Dwie funkcje `is_link` o różnej semantyce nie łączy się przy okazji przenosin. Jądrowa (`fsutil.is_link`, ścisła, D73) uznaje
  symlink, junction i dowolny punkt reparse. `boundary.is_link` uznaje tylko punkty reparse z tagiem „name surrogate”;
  zastępniki OneDrive i ProjFS są dla niej zwykłymi plikami. Scalenie zmienia wynik po cichu, a zielony test na Linuksie tego
  nie dowodzi.

**Jak wykryć:**
- `grep -rnE "layers\.(is_link|path_case_key|_clean)|layers\._clean" tests` i `grep -rn "mock.patch" tests | grep "layers"`:
  każdy trafiony patch sprawdź pod kątem nazwy, którą czyta kod.
- Mutacja: przestaw patch na starą nazwę i uruchom test; ma paść. Jeśli nie pada, patch jest pusty.
- `python3 scripts/import_graph.py` (kod `0`). Lista `StalePatches` w `tests/test_skillsync_kernel_compat.py` nie obejmuje nazw
  z `fsutil`; granicę patcha pokazuje `test_a_patch_of_is_link_reaches_only_the_module_that_looks_the_name_up`.
- Przed scaleniem dwóch `is_link`: `grep -rn "def is_link" skillsync_workflow` musi pokazywać obie, każda z własnym kontraktem.
