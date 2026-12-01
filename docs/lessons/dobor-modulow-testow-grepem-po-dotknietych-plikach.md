---
title: "Moduły testów do biegu punktowego dobieraj grepem po każdym dotkniętym pliku, nie z pamięci: ręczne listy przepuściły dashboard (fikstura) i i18n (klucze)"
tags: [skillsync, tests, smart-test, dashboard, i18n, fixtures, ci]
paths: ['tests/test_skillsync_dashboard.py', 'tests/test_skillsync_i18n.py', 'tests/fixtures/dashboard/**', 'skillsync_workflow/data/i18n/*.json', 'library/skills/dashboard/assets/*']
---
Dowód: przebieg CORE-2100-MILESTONE (30.11). F5.2 dodał grupę dokumentów `milestones` i klucze `ui.ms.*`; lista modułów F5.4 była ułożona ręcznie z nazw (`milestone_*`, `dashboard_*` wybrane). `tests.test_skillsync_dashboard` (porównanie z `tests/fixtures/dashboard/milestones/expected.json`) i `tests.test_skillsync_i18n` (wzorzec klucza bez `_`, klucz `ui.ms.status.in_progress`) nie weszły do biegu; oba czerwone wyszły dopiero w F5.5 i F5a.5.

Reguła: dla biegu punktowego zbierz moduły przez `grep -l` po każdej ścieżce i nazwie pliku z `git diff --name-only` (także po nazwie katalogu fixture i prefiksie kluczy i18n) w `tests/*.py`, dopisz strażników wymaganych przez plan i dopiero wtedy uruchom. Brak modułu z dopasowaniem w liście wymaga uzasadnienia w raporcie. To samo przy scaleniu gałęzi: lista ze starszego kroku nie obejmuje plików dotkniętych później.

Dotknięte obszary: biegi punktowe kroków `feature`, zlecenia test-runnera. Pokrewna: [konsumenci fixtures kontraktu](konsumenci-fixtures-kontraktu-w-punktowym-zestawie.md). Granice aktualności: do czasu, gdy `skillsync smart-test` będzie dobierał moduły tak samo i to on stanie się źródłem listy.
