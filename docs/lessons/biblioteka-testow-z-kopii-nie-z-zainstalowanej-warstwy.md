---
title: "SKILLSYNC_TEST_LIBRARY wskazuje kopię biblioteki, nigdy zainstalowaną warstwę: Python zapisuje tam __pycache__ i strażnik stanu w cudzym biegu pada"
tags: [skillsync, tests, isolation, hooks, pycache, guard, process]
paths: ['tests/layers_helpers.py', 'docs/development.md', 'tests/test_skillsync_closure.py', 'tests/test_skillsync_plan_fresh.py']
source: 'biegi wydania 2.11.0 (21.12): powtórka modułów hooków na zainstalowanej bibliotece w trakcie pełnej selekcji innej paczki na tej samej maszynie'
verified: 2026-12-21
---
**Objaw:** w pełnym biegu jeden test z `guard_real_state` (`tests/layers_helpers.py`) pada na zmianie w katalogu danych
(`layers/core/library/hooks/__pycache__/<hak>.cpython-3XX.pyc`), a powtórka tego modułu jest zielona. Bieg sam niczego tam nie zapisał:
wersja Pythona w nazwie pliku jest inna niż wersja biegu.

**Przyczyna:** inny bieg na tej samej maszynie ustawił `SKILLSYNC_TEST_LIBRARY` na bibliotekę zainstalowanej warstwy `core`
(żeby nie pomijać testów hooków). Testy hooków ładują skrypty z tej biblioteki, Python zapisuje obok nich `__pycache__`,
a strażnik stanu w każdym trwającym biegu widzi zmianę w prawdziwym katalogu danych. Ten sam objaw daje instalacja albo `skillsync link`
w trakcie cudzego biegu.

**Reguła:** `SKILLSYNC_TEST_LIBRARY` wskazuje `library/` z testowanej kopii albo checkoutu (`docs/development.md`, tabela zmiennych),
nigdy katalog zainstalowanej warstwy. Pliku, który już powstał, nie usuwaj w trakcie cudzych biegów: usunięcie to też zmiana stanu.

**Jak wykryć:** wersja Pythona w nazwie `.pyc` różna od wersji biegu oznacza obcy proces; czas modyfikacji pliku porównaj z godzinami
biegów na maszynie. Przed powtórką modułu hooków sprawdź wartość zmiennej (`echo "$SKILLSYNC_TEST_LIBRARY"`).
