---
title: "Mapa ładowań testów: zysk tylko dla modułów liściowych, mapa bez odświeżania przestaje zawężać, a test pominięty przy nagraniu udaje, że nic nie ładuje"
tags: [skillsync, tests, merge-modules, smart-test, ci, runtime-map, freshness]
paths: ['scripts/merge_modules.py', 'scripts/record_loads.py', 'tests/runtime-map.json', 'scripts/ci_plan.py']
---
Dowód 1: przebieg CORE-2600-M0E (5.12). Po nagraniu na Linuksie i macOS zawężanie dawało dla zmiany samego `dashboard` 209 modułów zamiast 316, ale dla
`common` 319 zamiast 331 i dla `layers` 317 zamiast 331: te moduły ładuje prawie każdy test. Dwa moduły E2E skończyły się kodem 0, a testy
pominęły z braku przeglądarki (11/11 i 14/20), więc ich wpisy udawałyby, że nie ładują nic z tego, co ładują przy pełnym biegu.

Dowód 2: pomiar 29.12, paczka BACKLOG CI fix, `scripts/merge_modules.py --base d56116cc --head 8b08850e --json` z checkoutem na `8b08850e`.
Mapa nagrana na `ffce0a36` (461 wpisów): 353 moduły wybrane, 0 odrzuconych; powody braku zawężenia: `test-changed` 100,
`helper-changed` 88, `no-entry` 29, `loads-changed` 19. Ta sama paczka z mapą nagraną na `1b24b2d8` (509 wpisów z Linuksa, macOS i Windows):
172 wybrane, 190 odrzuconych (`not-loaded`).

Objaw: mapa nagrana kilka wydań temu przestaje zawężać. Po kilku wydaniach stara mapa nie odrzuca nic, a świeża odrzuca setki modułów.
Przyczyna: wpis testu niesie sha testu, sha jego pomocników w `tests/` i zestaw wczytań. Zmiana któregokolwiek z nich unieważnia wpis
(`test-changed`, `helper-changed`, `loads-changed`) i test zostaje wybrany. Wpis z dowodu 2 pokazuje, że zmiany kodu i testów w kolejnych
wydaniach wystarczają do takiego unieważnienia.

Reguła:
- Krótszego biegu po zmianie rdzenia szukaj w podziale zależności; mapę odświeżaj po każdym wydaniu, bo nieaktualna przestaje zawężać.
- Odświeżenie: `scripts/record_loads.py run` na trzech systemach (Linux, macOS, Windows), zapis do katalogu poza checkoutem; potem
  `scripts/record_loads.py merge` na checkoucie z commitem nagrania. `merge` odmawia, gdy checkout ma inny commit niż nagranie.
- `merge_modules.py` bez `--worktree` (tryb `merge` i zakres właściciela bez tej flagi) wymaga checkoutu na `--head` (inaczej kod 2). Z `--worktree` nie wymaga: `--head` jest wtedy opcjonalny, a analiza czyta drzewo robocze, nie historię.
- Przy każdym nagraniu przejrzyj pominięcia i usuń wpisy modułów pominiętych z braku narzędzia (kod 0 nie dowodzi, że test się wykonał).
- Moduł, który w nagraniu padł (rc≠0, np. SkipTest przy imporcie albo błąd), nie dostaje wpisu: wybrany regułą statyczną nie jest
  odrzucany przez zawężenie (`no-entry`), ale reguła `loads` go nie dokłada.
- Mapa zebrana na jednym systemie nie mówi nic o innym, dlatego zawęża tylko dla systemów z pola `systems`. Odwrotnie przy dokładaniu:
  wpis z dowolnego systemu wystarcza, żeby test dodać (reguła `loads`), bo nadmiar kosztuje tylko czas.

Jak wykryć: w wyniku `merge_modules.py --json` pole `narrowed` z `dropped` i `why`. Rozkład z dużym `test-changed`, `helper-changed`
albo `loads-changed` i zerem `not-loaded` oznacza mapę do odświeżenia. Duży `no-entry` oznacza wybrane testy bez nagrania (nowe albo padnięte), których zawężenie nie odrzuca.

Mapa widzi też to, czego reguły statyczne zwykle nie widzą, czyli moduł ładowany przez CLI w podprocesie: dopóki tylko zawężała, 20 modułów czerwonych od
celowo zepsutego importu nie było nigdy wybieranych (K4 przebiegu M0e). Test nowy od nagrania (albo padnięty w nagraniu) nie ma wpisu,
więc reguła `loads` go nie dokłada i bez reguły statycznej nadal może umknąć.

Dotknięte obszary: dobór testów przed scaleniem, CI `selected`, procedura wydania (odświeżenie mapy po wydaniu). Pokrewna:
[dobór modułów grepem](dobor-modulow-testow-grepem-po-dotknietych-plikach.md). Granice aktualności: do zmiany sposobu nagrywania i do najbliższego odświeżenia mapy.
