---
title: "Asercje na obiektach zakresu sekretów wypisują sekrety: unittest drukuje repr listy przy porażce, a testy maskowania muszą czyścić środowisko"
tags: [testing, unittest, secrets, redaction, dashboard, mutation, agents]
paths: ['tests/test_skillsync_dashboard_request_scope.py', 'tests/test_skillsync_dashboard_request_scope_diff.py', 'skillsync_workflow/common.py', 'skillsync_workflow/dashboard/http.py']
source: "tests/test_skillsync_dashboard_request_scope.py (asercje zakresu, mutant zerowania poza `finally`, przegląd testów zakresu w cyklu RMASK-S, 29.12); tests/test_skillsync_redact_envcache.py (`assertNotIn(…, common._environment_secrets())`, wcześniejszy wydruk pełnego klucza)"
verified: 2026-12-29
---
**Objaw:** mutant „zerowanie poza `finally`” zaczerwienił asercję `assertEqual(scope[1:], [None, None])`. Unittest przy porażce wypisał
repr obu list, więc w wyniku testu pojawiła się lista sekretów środowiska procesu testowego, z początkiem prawdziwego klucza API.
Wynik komendy trafił do transkryptu podumysła (model API), choć nic nie było zacommitowane. Skan po fakcie nie znalazł kopii
w plikach przebiegu. Ten sam mechanizm (`assertNotIn` z listą sekretów) wcześniej wypisał pełny klucz w innym module testów maski.

**Przyczyna:** `assertEqual`, `assertNotEqual`, `assertIs`, `assertIsNot`, `assertIn` i `assertNotIn` wpisują do komunikatu
porażki `repr` obu argumentów, a `assertIsNone` i `assertFalse(obiekt)` `repr` sprawdzanego obiektu. Listy i pamięć zakresu (`secrets_scope`) zawierają surowe napisy środowiska, a `assertIn(sekret, tekst)`
wypisuje też sam sekret. Test maskowania ma z definicji w procesie prawdziwe sekrety, więc każda porażka zamienia się w wyciek.

**Reguła:**
- Testy maskowania najpierw czyszczą środowisko: w `setUp` pod `mock.patch.dict(os.environ)` usuwają zmienne, których wartości zwraca
  `common._environment_secrets()` (helper `drop_environment_secrets` w `tests/test_skillsync_dashboard_request_scope.py`), i sprawdzają,
  że po usunięciu lista jest pusta. Potem dopiero dodają atrapy.
- Asercje na listach, krotkach, pamięci zakresu i na napisach z sekretem nie używają `assertEqual`/`assertIs*`/`assertIn`
  z wartością w argumencie. Piszą `self.assertTrue(warunek, "opis bez wartości")`, np. `assertTrue(scope[1] is None, "...")`.
- Asercje na liczbach (liczniki odczytów), na tekście już zamaskowanym (`[REDACTED]`) i na atrapach dodanych po wyczyszczeniu
  środowiska są dozwolone.
- Mutanty i biegi testów maskowania uruchamiaj w `env -i` z `PATH`, `HOME`, `TMPDIR`, `LANG`, `PYTHONPATH` (i zmiennymi
  przydziału zasobów testów, np. `SKILLSYNC_TEST_DASHBOARD_PORTS`); przed biegiem
  sprawdź, że `len(_environment_secrets()) == 0`. Wynik mutanta zapisuj jako PASS/FAIL, nie jako wydruk komunikatu.
- Nie wklejaj komunikatów porażek testów maskowania do raportów, wiadomości ani planów; podawaj nazwę testu i liczniki.

**Jak wykryć:** `grep -nE "assert(Equal|NotEqual|IsNot|Is|IsNone|IsNotNone|In|NotIn|False)\(.*(secret|scope|memory|SECRET)" tests/test_skillsync_dashboard_request_scope*.py`
(każde trafienie musi być liczbą, tekstem już zamaskowanym albo mieć na tyle zamaskowaną wartość, by nie zawierała sekretu);
przed biegiem `env -i ... python3 -c` z `len(common._environment_secrets())` = 0; mutant zerowania poza `finally` musi dać FAIL bez
wypisania wartości.
