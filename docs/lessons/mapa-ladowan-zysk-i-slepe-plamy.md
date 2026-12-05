---
title: "Mapa ładowań testów: zysk tylko dla modułów liściowych, a test pominięty przy nagraniu udaje, że nic nie ładuje"
tags: [skillsync, tests, merge-modules, smart-test, ci, runtime-map]
paths: ['scripts/merge_modules.py', 'scripts/record_loads.py', 'tests/runtime-map.json', 'scripts/ci_plan.py']
---
Dowód: przebieg CORE-2600-M0E (5.12). Po nagraniu na Linuksie i macOS zawężanie dawało dla zmiany samego `dashboard` 209 modułów zamiast 316, ale dla
`common` 319 zamiast 331 i dla `layers` 317 zamiast 331: te moduły ładuje prawie każdy test. Dwa moduły E2E skończyły się kodem 0, a testy
pominęły z braku przeglądarki (11/11 i 14/20), więc ich wpisy udawałyby, że nie ładują nic z tego, co ładują przy pełnym biegu.

Reguła: krótszego biegu po zmianie rdzenia szukaj w podziale zależności, nie w mapie. Przy każdym nagraniu przejrzyj pominięcia i usuń wpisy
modułów pominiętych z braku narzędzia (kod 0 nie dowodzi, że test się wykonał). Mapa zebrana na jednym systemie nie mówi nic o innym,
dlatego zawęża tylko dla systemów z pola `systems`. Odwrotnie przy dokładaniu: wpis z dowolnego systemu wystarcza, żeby test dodać
(reguła `loads`), bo nadmiar kosztuje tylko czas.

Mapa widzi też to, czego reguły statyczne zwykle nie widzą, czyli moduł ładowany przez CLI w podprocesie: dopóki tylko zawężała, 20 modułów czerwonych od
celowo zepsutego importu nie było nigdy wybieranych (K4 przebiegu M0e). Test nowy od nagrania nie ma wpisu i nadal tak może umknąć.

Dotknięte obszary: dobór testów przed scaleniem, CI `selected`, procedura wydania. Pokrewna:
[dobór modułów grepem](dobor-modulow-testow-grepem-po-dotknietych-plikach.md). Granice aktualności: do zmiany sposobu nagrywania.
