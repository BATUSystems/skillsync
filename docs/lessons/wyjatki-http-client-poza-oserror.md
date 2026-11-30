---
title: "Wyjątki `http.client` nie są `OSError` i mogą nieść treść odpowiedzi: zamknij je w sterowniku jednym wyjątkiem ze stałym komunikatem"
tags: [skillsync, python, http, security, secrets, tracker, errors]
paths: ['skillsync_workflow/tracker_http.py', 'skillsync_workflow/delivery.py', 'tests/test_skillsync_tracker_errors.py']
source: 'CORE-2200-TRACKERTOKEN (2026-11-30): próba z atrapą serwera na gnieździe lokalnym (BadStatusLine z nagłówkiem Authorization w tracebacku); skillsync_workflow/tracker_http.py (_request); mutacje 9/9'
verified: 2026-11-30
---
**Objaw:** serwer odpowiadający zepsutą linią statusu, w której odbija nagłówek `Authorization`, powodował traceback `skillsync tracker --run` z tokenem.

**Przyczyna:** `BadStatusLine`, `UnknownProtocol`, `LineTooLong` i `IncompleteRead` dziedziczą po `HTTPException`, nie po `OSError`, więc `except (OSError, ValueError, …)` ich nie łapie, a komunikat `BadStatusLine` i `UnknownProtocol` zawiera surową treść z serwera (`IncompleteRead` trzyma ją w `.partial`). `json.loads` na głęboko zagnieżdżonej odpowiedzi rzuca `RecursionError`.

**Reguła:** granicę sieciową zamyka funkcja, która ją przekracza: łapie `HTTPException`, `OSError`, `ValueError` i `RecursionError` i rzuca własny wyjątek ze stałym komunikatem, nazwą klasy i bezpiecznym skrótem przyczyny (kod HTTP, przekroczenie czasu, stały komunikat sterownika) dla wołających, którzy go pokazują, z `from None`. Komunikatu przyczyny nie przekazuj dalej.

**Jak wykryć:** test, który wstawia token w treść każdego rodzaju błędu i sprawdza raport, stdout, stderr i sformatowany traceback, oraz wariant na gnieździe lokalnym z podmienionym `HTTPSConnection.connect` (bez certyfikatu; pomijany, gdy interpreter nie ma `ssl`).
