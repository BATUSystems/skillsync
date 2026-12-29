---
title: "Porażka asercji na liście sekretów drukuje sekrety maszyny: testy maski w czystym środowisku, asercje bez wartości i strażnik AST"
tags: [skillsync, redact, secrets, tests, environment, guard, mutation, transcript]
paths: ['tests/secret_env.py', 'tests/test_skillsync_secret_test_hygiene.py', 'tests/test_skillsync_redact_envcache.py', 'tests/test_skillsync_redact_differential.py', 'tests/test_skillsync_redact_secret_order.py', 'docs/development.md']
source: "CORE-2120-MASK-TESTENV (29.12): porażka test_skillsync_redact_envcache przy MASK5-WIN i mutant w RMASK-S wypisały prawdziwe sekrety środowiska stacji do transkryptu sesji agenta"
verified: 2026-12-29
---
**Objaw:** test maski (`assertNotIn(OTHER, common._environment_secrets())`) albo mutant w czasie pracy agenta padł, a `unittest` wypisał w komunikacie całą listę sekretów środowiska: także prawdziwy klucz API maszyny, bo test dodawał atrapę przez `patch.dict(os.environ, {...})` bez `clear=True`. Komunikat trafił do transkryptu sesji i do API modelu; klucz trzeba było rotować.

**Przyczyna:** (1) test maski czyta to samo środowisko co proces, więc bez wyczyszczenia widzi sekrety maszyny; (2) `assertIn`, `assertEqual` i `assertTrue(lista)` drukują przy porażce cały argument; (3) mutanty i testy agenta biegną w sesji, której wyjście jest zapisywane, więc „tylko lokalna” porażka to publikacja.

**Reguła:**
1. Testy czytające sekrety środowiska biegną w czystym środowisku (`secret_env.clean_environ()`: `clear=True`, minimum zmiennych procesu, config maszyny nieistniejący), najprościej w `setUpModule`.
2. Asercje na liście sekretów: `assertTrue(x in found, 'opis bez wartości')`, liczby (`len`), nigdy sama lista w argumencie ani w `msg`.
3. Strażnik AST (`test_skillsync_secret_test_hygiene`) odrzuca asercję na wyniku czytników (także `masking_secrets` i pamięci `_SECRETS_MEMO`, po pętli, `join` i kopii), asercję na całym `os.environ` w każdym module oraz `patch.dict(os.environ)` poza czystym środowiskiem; czyszczenie liczy się tylko, gdy jest uruchomione (`start()`, `enterContext`, `with`), a `clear=True` z wartościami rozłożonymi z `os.environ` nie jest czyste. Wyjątek tylko znacznikiem z powodem w nawiasie.
4. Mutanty i biegi agenta przez `env -i` z minimum zmiennych; dowód skuteczności: sonda (atrapa „sekretu maszyny”) w zewnętrznym środowisku nie może pojawić się w wyjściu porażki.

**Jak wykryć:** `tests/test_skillsync_secret_test_hygiene.py` (także mutanty strażnika); mutant „pamiętane stare sekrety” w `_environment_secrets` na bazie 7c6943fa wypisał sondę 3 razy, po poprawce 0 razy.
