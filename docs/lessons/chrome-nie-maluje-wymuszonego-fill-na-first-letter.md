---
title: "Chrome nie maluje wymuszonego -webkit-text-fill-color na ::first-letter i ::first-line: przypadek negatywny ukrycia tekstu potwierdzaj licznikiem pikseli"
tags: [ui-verify, a11y, css, chrome, pseudo-element, contrast, testing, evidence]
paths: ['library/skills/ui-verify/scripts/lib/a11y-page.mjs', 'library/skills/ui-verify/fixtures/a11y/csp-hide.*', 'library/skills/ui-verify/fixtures/a11y/csp-shadow.css', 'tests/ui_verify/a11y-hide-text.test.mjs', 'tests/ui_verify/a11y-e2e.test.mjs']
source: "log .skillsync/runs/2026-12-05-core-2800-ui-verify-a11y/f4-probe-pixels.log (liczniki ciemnych pikseli: control 1655, oldLetter bez arkusza 1655 i z arkuszem 0, newLetter 1748 i 130, newLine 2722 i 1525); f4-report.md, sekcje Sonda Chrome 158 i Zmiana oczekiwania K4; library/skills/ui-verify/scripts/lib/a11y-page.mjs:42 (HIDE_TEXT_CSS), a11y-page.mjs:1579-1596 (sampleHidden: sprawdzenie skutku przed zdjęciem arkusza)"
verified: 2026-12-06
---
**Objaw:** fikstura K4 zakładała, że wymuszone `-webkit-text-fill-color: transparent !important` na `::first-letter` i `::first-line`
ukrywa tekst. Na zrzucie tekst był widoczny tak samo jak bez reguły, więc oczekiwanie „tekst ukryty” nie miało pokrycia.

**Przyczyna:** w Chrome 158 wymuszony `-webkit-text-fill-color` nie wpływa na malowanie `::first-letter` ani `::first-line`
(raport F4 podaje to samo dla `color`, obrysu i znaków akcentu). Pomiar pikseli: licznik ciemnych pikseli dla reguły
wymuszającej fill jest równy licznikowi bez reguły (1655 = 1655). Z kolei `text-shadow` na tych pseudoelementach maluje:
bez arkusza ukrywającego zostaje 1748 (litera) i 2722 (linia) pikseli, z arkuszem 130 i 1525.

**Reguła:**
- Przypadek negatywny „ten styl ukrywa tekst” potwierdzaj licznikiem ciemnych pikseli na zrzucie: kontrola bez reguły,
  przypadek bez arkusza i przypadek z arkuszem. Sam odczyt stylu obliczonego nie wystarcza.
- Do fikstury, która ma pokazać tekst nadal widoczny mimo ukrycia, używaj właściwości, którą Chrome maluje
  (w K4 to `text-shadow`), nie `-webkit-text-fill-color` na `::first-letter`/`::first-line`.
- Kiedy oczekiwanie fikstury nie zgadza się z pikselami, najpierw sprawdź zachowanie przeglądarki, dopiero potem kod
  narzędzia. Zmiana oczekiwania bez pomiaru to fałszywy PASS w teście.

**Jak wykryć:**
- Sonda: strona z `::first-letter { -webkit-text-fill-color: transparent !important }` i zrzutem klipu; wynik porównać
  z kontrolą bez reguły. Równe liczby = reguła nic nie robi.
- Test: `node --test --test-name-pattern='e2e K4' tests/ui_verify/a11y-e2e.test.mjs` (z Chrome; bez przeglądarki przypadek
  jest pominięty, to nie dowód).

**Granice aktualności:** pomiar dotyczy Chrome 158 (macOS). Inne wersje przeglądarki nie były sprawdzane; przed zmianą
sposobu ukrywania powtórz sondę licznikiem pikseli.
