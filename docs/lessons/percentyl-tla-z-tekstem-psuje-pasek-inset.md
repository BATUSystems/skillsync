---
title: "Percentyl tła po wnętrzu z tekstem psuje pomiar paska inset: atrapa z jednolitym wnętrzem tego nie pokaże"
tags: [ui-verify, a11y, contrast, non-text, box-shadow, testing, fake-dom]
paths: ['library/skills/ui-verify/scripts/lib/a11y-nontext.mjs', 'library/skills/ui-verify/scripts/lib/a11y-contrast.mjs', 'library/skills/ui-verify/scripts/lib/a11y-page.mjs', 'library/skills/ui-verify/fixtures/a11y/state-shadow.*', 'tests/ui_verify/a11y-state*.test.mjs', 'tests/ui_verify/a11y-e2e.test.mjs']
source: "f3-report.md, sekcja Dopisek: poprawka po e2e (e2e 31 z 32, przypadek inset-pass FAIL przy measured.shadow 1,064, wnętrze pasa z literami); f3-e2e.log (wynik inset-pass FAIL, kind state); library/skills/ui-verify/scripts/lib/a11y-nontext.mjs:293-296 (surroundings: przy zmiennym tle worstRatio), a11y-contrast.mjs:99-100 (1. percentyl przy co najmniej 100 próbkach)"
verified: 2026-12-06
---
**Objaw:** wskaźnik stanu w postaci paska `box-shadow: inset` (2–4 px przy krawędzi) dostawał FAIL na prawdziwej stronie,
choć pasek miał kontrast powyżej 3:1. Atrapy DOM z tym samym paskiem przechodziły, bo ich wnętrze było jednolite.

**Przyczyna:** dla cienia `inset` tłem jest całe wnętrze elementu. Gdy wnętrze zawiera tekst, tło jest zmienne, więc
`surroundings()` ocenia kontrast wobec najgorszych próbek (1. percentyl przy co najmniej 100 próbkach, przy mniejszej
liczbie najgorsza próbka, `worstRatio`). Najgorsze próbki to wygładzone piksele liter, nie tło pasa. Wynik na stronie:
1,064:1 zamiast kontrastu pasa.

**Reguła:**
- Dla pasa `inset` sąsiedztwem są pasy przylegające po wewnętrznej stronie każdego boku (2 px), a nie całe wnętrze.
  Kolor dominujący każdego boku liczy się osobno, a najsłabszy bok rozstrzyga.
- Test pomiaru na zmiennym tle musi mieć w atrapie tekst w wnętrzu (litery w kolorze paska, litery w tle) i obok
  pasa blok o innym kolorze. Jednolite wnętrze nie sprawdza percentyla ani sąsiedztwa.
- Potwierdzenie na prawdziwej przeglądarce (fikstura `state-shadow`) jest konieczne przed uznaniem pomiaru za
  poprawny; sama atrapa nie wystarcza.

**Jak wykryć:**
- `node --test tests/ui_verify/a11y-state.test.mjs` i przypadki „inset: litery w kolorze paska we wnętrzu nie psują
  pomiaru (PASS)” oraz „inset: pas obok paska bez koloru dominującego to UNVERIFIED”.
- E2E: `node --test --test-name-pattern='e2e K7' tests/ui_verify/a11y-e2e.test.mjs` (z Chrome, `state-shadow.html`).

**Granice aktualności:** dotyczy `inset` na zmiennym tle (gałąź `varying` w `worstRatio`). Wydajność pomiaru na wielu
bokach nie została zmierzona.
