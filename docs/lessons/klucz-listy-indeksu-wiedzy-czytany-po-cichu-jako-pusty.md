---
title: "Klucz listy indeksu wiedzy: brakujący klucz nie może dawać cichej pustej listy (lessons: w indeksie lekcji, entries: w indeksie domeny)"
tags: [skillsync, knowledge, lessons, domain, doctor, route, yaml]
paths: ['skillsync_workflow/quality.py', 'skillsync_workflow/knowledge_checks.py', 'tests/test_skillsync_knowledge_index_key.py']
source: "zgłoszenie Core-SA 13.12 (projekt z docs/lessons/index.yaml pod entries:, route bez lekcji od 15.11); odtworzenie na f0dd1be9: doctor PASS z ostrzeżeniem o plikach bez wpisu, route lessons: []; quality.py:knowledge_records (data.get(key, [])), knowledge_checks.py:_unlisted"
verified: 2026-12-13
---
Objaw: `route` nie podaje żadnej lekcji (albo rekordu domeny), choć indeks i pliki istnieją. `doctor` przechodzi i mówi tylko, że pliki `.md`
„nie mają wpisu w index.yaml”, więc naprawa idzie w złą stronę (dopisywanie wpisów, które już są).
Przyczyna: indeks lekcji czyta listę spod `lessons:`, indeks domeny spod `entries:`. Odczyt `data.get(key, [])` przy kluczu drugiego rodzaju
zwraca pustą listę i przechodzi walidację, więc rekordy znikają bez śladu, a kontrola niezindeksowanych plików widzi wszystkie pliki katalogu.
Reguła: odczyt listy z YAML-a, w którym brak klucza jest możliwą pomyłką, sprawdza obecność klucza znanego z sąsiedniego formatu i zgłasza go
z kluczem wymaganym i znalezionym. Błąd zgłasza walidator (`doctor`), a czytnik w trakcie pracy (`route`) ostrzega i działa dalej. Dopóki
źródło błędu jest zgłoszone, kontrola pochodna („bez wpisu”) milczy dla tego katalogu. Formatu nie rozszerzaj o drugi klucz.
Jak wykryć: `skillsync doctor <projekt> --json` (error „lists its records under …, found …”), pole `warnings` w `skillsync route --json`;
testy `tests/test_skillsync_knowledge_index_key.py`.
