---
title: "Maska źródła przed rendererem: szukaj sekretu w formie bez wszystkiego, co renderer może zdjąć, zamiast odtwarzać jego składnię; każdy odtworzony wyjątek zostawia następny wariant"
tags: [skillsync, redact, secrets, markdown, dashboard, renderer, review]
paths: ['skillsync_workflow/common.py', 'skillsync_workflow/doctext.py', 'skillsync_workflow/dashboard/http.py', 'tests/test_skillsync_markdown_source_secret.py']
source: "przebieg CORE-2111-PEM, kroki M3 i M123: review M123 r1 (białe znaki przy krawędzi code spana), r2 (cytat `>`, białe znaki Unicode, regex kwadratowy), r3 (cytat z samotnym CR, NBSP, `\\x0c` przed `>`; ścieżka bez znaczników), r4 PASS po zmianie podejścia; common.py `_search_form`, `redact_markdown_source`; dashboard/http.py `_code_spans`, cytaty, `.strip()`; czerwone biegi M3r3-red, M123r2-red, M123r3-red"
verified: 2026-12-28
---
**Objaw:** maska źródła Markdown (przed renderowaniem w Kokpicie) szukała sekretu środowiska w tekście bez wybranych znaków składni: najpierw bez `` ` * _ ~ ``, potem także bez spacji przy backtickach, potem bez prefiksu cytatu `>`. Każda runda review znajdowała kolejny wariant tej samej klasy: renderer zdejmował coś, czego maska nie zdejmowała (spację Unicode zamiast ASCII, samotny CR jako koniec linii, NBSP przed `>`, linie akapitu łączone spacją bez żadnego znacznika). Przy parze sekretów (krótszy w całości w jednym elemencie, dłuższy przez dwa) maska zakrywała krótszy, a reszta dłuższego trafiała do HTML.

**Przyczyna:** maska odtwarzała składnię renderera (regex prefiksu cytatu, białe znaki tylko przy backtickach, szybka ścieżka tylko dla tekstu ze znacznikami). Renderer ma więcej reguł niż odtworzona kopia, a każda różnica to przeciek. Do tego odtworzony regex (`\s+(?=`)`) był kwadratowy na długim ciągu spacji.

**Reguła:**
1. Szukaj sekretu w formie, z której usunięto każdy znak, jaki renderer może zdjąć albo przesunąć między częściami jednego pokazanego tekstu (znaczniki, nawiasy kątowe, wszystkie białe znaki według `str.split`, znaki ukryte), i czytaj sekret tak samo. Nie sprawdzaj, czy renderer w danym miejscu naprawdę je zdejmie: zbyt szeroka maska to nadmiar, zbyt wąska to przeciek.
2. Próg długości dotyczy formy po normalizacji (tu `SECRET_MIN_LENGTH`), bo krótka forma zasłoniłaby zwykłe słowa.
3. Formę całego tekstu licz raz na wywołanie (tani test przed mapą pozycji), bez regexów z kwantyfikatorem przed lookahead.
4. Ograniczenia, których forma nie obejmuje (tu: składnia linku, `\|` w komórce tabeli, escape'y), wypisz jawnie w `docs/security.md` i CHANGELOG.
5. Gdy druga z rzędu runda review znajduje wariant tej samej klasy, nie dopisuj kolejnego wyjątku: postępuj według `library/skills/feature/references/review-loop.md`, „Po rundzie” (jedno miejsce dla wszystkich ścieżek, test macierzowy, zapis w planie). W tym przebiegu zmiana podejścia przyszła dopiero po rundzie trzeciej, o jedną rundę za późno.

**Jak wykryć:**
- Testy `tests/test_skillsync_markdown_source_secret.py`: para sekretów w code spanie, nagłówku, cytacie (także z CR, NBSP, `\x0c`, zagnieżdżonym), autolinku i akapicie bez znaczników; sekret ze spacjami przy znaczniku; próg formy 7/8; liniowość na 200 tys. spacji.
- Mutacje (`m123r3-mutants.out`): przywrócenie szybkiej ścieżki „tylko ze znacznikami”, białe znaki tylko ASCII, formy z białymi znakami, `<>` poza zbiorem, próg 7 — każda musi zaczerwienić testy.
- Przy nowej konstrukcji renderera, która łączy części tekstu: sprawdź, czy separator należy do zbioru `_RENDER_DROPPED` albo białych znaków; jeśli nie, dopisz go albo ograniczenie w docs.
