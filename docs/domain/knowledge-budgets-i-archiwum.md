---
title: "Budżety wiedzy routowanej, stan i archiwum"
tags: [skillsync, knowledge, budgets, archive, route, doctor, docs]
source: "odczyt skillsync_workflow/knowledge_budget.py, knowledge_checks.py, quality.py"
verified: 2026-12-03
---
# Budżety wiedzy, stan i archiwum

Źródło: `skillsync_workflow/knowledge_budget.py` (domyślne limity, `read_budgets`, `prune_tag_lessons`, `size_summary`),
`skillsync_workflow/knowledge_checks.py` (kontrole `doctor`), `skillsync_workflow/quality.py` (`route`). Stan z wersji 2.5.0.

## Wiedza routowana i jej koszt

Wiedza routowana to rekordy `docs/domain` i lekcje `docs/lessons`, które `skillsync route` zwraca agentowi przed zadaniem. Każdy zwrócony
rekord ma rozmiar `bytes` (po zamianie CRLF na LF), a `route` podaje sumy w `size`. Budżet wiedzy to zestaw limitów, które
ostrzegają albo ograniczają tę wiedzę. Wszystkie są ostrzeżeniami; żaden nie blokuje pracy.

Domyślne wartości: `bootstrap_bytes` 24576 (suma rekordów `load: bootstrap`), `record_bytes` 12288 (jeden rekord), `tag_lessons` 12
i `tag_lessons_bytes` 32768 (lekcje dobrane samym tagiem; lekcje dobrane przez `paths` nie są obcinane). Klucze żyją w
`workflow.knowledge.budgets`. Wartość 0 wyłącza limit. Wyjątek (`exceptions`) z powodem podnosi limit jednego rekordu.

## Stan i archiwum

Stan to rekord, który agent czyta na co dzień: bieżący opis, decyzje i odsyłacz. Archiwum to historia, która zostaje w repozytorium, ale
nie jest routowana. Plik trafia do `docs/archive/<rodzaj>/`, ma wpis w indeksie usunięty i nie pojawia się w `route` ani na liście dokumentów
strony statusu. Archiwum nie jest w indeksie, więc starsze wersje też go nie routują. Przeniesienie zostawia zaślepkę z `moved_to`
albo odsyłacz w stanie, a nie kasuje treści. Porządki wykonuje krok `knowledge-prune` w skillach `feature` i `bugfix`.

## Wiedza routowana bez historii

Rekordy z `retired: true` albo `superseded_by` nadal są routowane, dlatego `doctor` ostrzega o nich osobno. Wycięcie z `route`
nie jest mechanizmem przycinania; przycina tylko przeniesienie do archiwum.

## Kontrola

`doctor` czyta budżety i zgłasza przekroczenia, martwe globy, pliki poza indeksem i statusy w dziennikach. Kontrole tylko czytają,
nie zmieniają `status` ani kodu wyjścia.
