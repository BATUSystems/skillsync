---
title: 'Audyt dostępności `a11y` (ui-verify): pomiar z pikseli, UNVERIFIED zamiast zgadywania, wyjątki i zależności'
tags: [skillsync, ui-verify, a11y, wcag, verification, exit-codes, exceptions]
paths: ['library/skills/ui-verify/scripts/a11y.mjs', 'library/skills/ui-verify/scripts/lib/a11y-*.mjs', 'library/skills/ui-verify/fixtures/a11y/**', 'library/skills/ui-verify/references/a11y.md', 'library/skills/ui-verify/references/a11y-nontext.md', 'tests/ui_verify/a11y-*.test.mjs']
source: spec zadania (poza rdzeniem), rewizja 4, i kod a11y.mjs oraz lib/a11y-*.mjs w skillu ui-verify; część A (kontrast wskaźnika fokusu, CORE-1150-T2B) wg kodu lib/a11y-focus.mjs, lib/a11y-focus-contrast.mjs i lib/a11y-page.mjs (measureFocusStep, focusRuleFindings); część B (kontrola non-text, CORE-1150-T2B) wg kodu lib/a11y-nontext.mjs, lib/a11y-page.mjs (nonTextItem, measureNonText) i lib/a11y-exceptions.mjs (findingKey z measured.kind); CORE-2800-UI-VERIFY-A11Y wg kodu lib/a11y-page.mjs (tabLap, recordTabs, hideText, textHidden, recheck, phaseContrast), lib/a11y-tab.mjs (unsettledByDom), lib/a11y-nontext.mjs (state, boxShadowShape, parentMarkers), lib/a11y-report.mjs (contrast), lib/a11y-schema.mjs (LIMIT_REASONS, CONFIRMABLE_REASONS) i testów e2e K1–K8
verified: 2026-12-06
---
Reguła: audyt dostępności `a11y` mierzy kontrast tekstu z renderowanych pikseli, a nie ze składania kolorów warstw.
Brak pomiaru daje UNVERIFIED (kod 3), nigdy zgadywany PASS. Wyjątki i ręczne potwierdzenia zmieniają wynik tylko
z jawnym `reason` i terminem. Wyjątek zamienia FAIL w EXCEPTED, a potwierdzenie zamienia UNVERIFIED o przyczynie
pomiarowej w CONFIRMED. Oba liczą się jak PASS, ale są wymienione w raporcie z kluczami.

Dlaczego pomiar z pikseli: składanie `background-color` po łańcuchu przodków pomija pozycjonowane rodzeństwo,
nakładki, pseudoelementy, obrazy, gradienty i color-scheme, a grupowa semantyka `opacity` różni się od mnożenia
alf. Naiwny odczyt koloru samej półprzezroczystej warstwy daje inny werdykt niż pomiar z pikseli. Przypadek
`#layer-fail` w fikstury `contrast` (stosunek 2,52, FAIL) pokazuje to, a `naiveLayerRatio` jest tylko do testu
porównawczego (`library/skills/ui-verify/scripts/lib/a11y-contrast.mjs`). Tło to próbki ze zrzutu z ukrytym
tekstem; ważność próbki sprawdza `elementFromPoint` (nakładka, przycięcie).

Dlaczego UNVERIFIED zamiast zgadywania: przyczyny pomiarowe (`opacity-group-with-paint`, `background-clip-text`,
`color-unconvertible`, `occluded`, `clipped`, `filter-or-blend`, `inline-important-color`, `autofill`,
`media-background`) to nie wynik, tylko brak dowodu. Przyczyny limitów (`page-too-tall`, `layout-shift`,
`truncated`, `sequence-truncated`, `tab-frame`, `mouse-capture-failed`, `no-samples`, `no-assertion`, `no-checks`)
nie mają ścieżki wyjątku ani potwierdzenia. Kontrola `non-text` dodaje przyczyny `pseudo-element-control`,
`raster-graphic`, `complex-graphic`, `shape-unknown` i `state-indicator-elsewhere` (potwierdzalne). Limity bez
ścieżki wyjątku i potwierdzenia dochodzą: `dom-changed` (Tab, zmiana DOM w trakcie przejścia) i `text-not-hidden`
(kontrast: nie da się potwierdzić ukrycia tekstu na zrzucie). Źródło listy: `library/skills/ui-verify/scripts/lib/a11y-schema.mjs`;
mapowanie na werdykt: `lib/a11y-page.mjs`.

Zasada wyniku: `counted` w raporcie pomija tylko EXEMPT i INFO, a EXCEPTED i CONFIRMED liczy jako PASS
(`library/skills/ui-verify/scripts/lib/a11y-report.mjs`). `combine` daje FAIL, jeśli jest choć jedno FAIL;
PASS tylko z niepustej listy samych PASS; w pozostałych przypadkach UNVERIFIED, także dla pustej listy
(`lib/verdict.mjs`). Stąd: bieg bez zmierzonej kontroli, z samymi EXEMPT albo bez asercji to kod 3.
Test: selftest `report` w `a11y.mjs` (linie 105-111).

Wyjątki i potwierdzenia: klucz `<reguła>|<page>|<selektor>`, dopasowanie przez `key`, przez `rule` i dokładny
`selector` albo (tylko console) `messageContains` co najmniej 8 znaków. Wpis po terminie jest ignorowany z
ostrzeżeniem `exception-expired`. Potwierdzenie ma `result: PASS`, `checkedBy`, `reason` i `expires` najwyżej
12 miesięcy od daty biegu (`library/skills/ui-verify/scripts/lib/a11y-exceptions.mjs`, dopasowanie i
zamiana w `applyExceptions`, linie 117-165). Wyjątek jest decyzją człowieka: agent dopisuje go tylko za wyraźną zgodą.

Progi: zejście poniżej 4,5 albo 3,0 wymaga `reason`, inaczej błąd 2; z `reason` ostrzeżenie `threshold-lowered`
(`lib/a11y-contrast.mjs`). Werdykt z niezaokrąglonego stosunku. Duży tekst: 24 px albo 56/3 px przy wadze
700 i więcej (`lib/a11y-contrast.mjs`, `isLargeText`).

Mysz opt-in: `focus.mouse` wymaga jawnej listy do 20 selektorów. `report` daje INFO, `forbid` zamienia widoczną
ramkę w FAIL, `require` odwrotnie (`lib/a11y-focus.mjs`). Kliknięcie wykonuje akcje strony, więc
audyt nigdy nie klika sam z siebie.

Tryb `--expect`: kod wyjścia wynika wyłącznie z porównania z `expected.json` (0 zgodne, 1 niezgodność elementu lub
progu, 3 element nieobecny albo UNVERIFIED; `lib/a11y-expect.mjs`). Zgodny FAIL celowej fikstury to zgodność.

Zależności i granice kodu: `a11y.mjs` używa tych samych modułów co `measure` i `capture` skilla (`deps`,
`runtime`, `chrome`, `playwright-adapter`, `policy`, `out`, `verdict`, `cli`), ten sam cache i `package.json`
(`library/skills/ui-verify/scripts/a11y.mjs`). Nie importuje
`color.mjs`: jego `blend` zaokrągla kanały, a własna arytmetyka zmiennoprzecinkowa jest w `a11y-contrast.mjs`. Kolor,
którego nie da się zamienić na sRGB, to UNVERIFIED. Tekst ze strony to dane niezaufane: `cleanText` czyści znaki
sterujące i bidi oraz tnie do limitu (`lib/a11y-schema.mjs`).

Kontrast wskaźnika fokusu: reguły `focus-contrast` (WCAG 1.4.11, `basis: wcag`) i `focus-appearance` (WCAG 2.4.13,
`basis: wcag-aaa`) są opt-in (`focus.contrast`, `focus.appearance`, domyślnie `off`). Liczą z pikseli dwóch zrzutów:
z fokusem z klawiatury i po utracie fokusu (blur) przez ten sam element; drugi nie jest stanem sprzed fokusu
(`lib/a11y-page.mjs`, `measureFocusStep`). Pole wskaźnika to obwód elementu z promieniem narożników i próg z tolerancją na naroża
(zob. `references/a11y.md`, „Kontrast wskaźnika fokusu”). Gdy wskaźnik nie zmienia pikseli, reguły nie powstają.
Reguła: wynik `UNVERIFIED` z przyczyną `clipped` lub `shape-unknown` nie jest PASS, a w trybie `report` każdy
niepomyślny werdykt jest INFO i nie zmienia kodu wyjścia. Element o boku 1 px lub mniejszym albo o progu efektywnym 0
daje dla `focus-appearance` `shape-unknown`, nigdy PASS.

Granica obu reguł (i `focus-keyboard-indicator`): każda zmiana pikseli w klipie z 8 px marginesem liczy się jako
wskaźnik, np. walidacja on-blur, zaznaczenie treści wypełnionego pola po Tab, tooltip, placeholder lub lista
podpowiedzi, animacja JavaScript. Możliwy jest więc fałszywy PASS (fikstura `#blur-border` w `focus-contrast.html`).
Dopóki strona nie jest sprawdzona, zalecany jest tryb `report`, a wynik warto potwierdzić, oglądając element.

Kontrast elementów nietekstowych (`non-text`, WCAG 1.4.11, poziom AA) jest opt-in: strona musi wymienić `non-text` w
`checks`, bo nie należy do domyślnych pięciu kontroli. Komponent (pole, kontrolka) przechodzi, gdy obramowanie (pasmo)
albo wypełnienie ma kontrast co najmniej 3:1 wobec pierścienia 2 px wokół pudełka; ikona będąca jedyną treścią
przycisku lub linku musi mieć 3:1 wobec tła; wskaźnik stanu (`aria-selected`, `aria-pressed`, `aria-checked`,
`aria-current`, `aria-expanded`) jest oceniany w bieżącym stanie, bez przełączania. Przycisk i link z widocznym tekstem
są rozpoznawane przez tekst, więc ikona obok nie jest mierzona (w innych kontrolkach z tekstem jest). Ikona wstawiona
przez `<slot>` otwartego shadow DOM należy do kontrolki w drzewie spłaszczonym. Element z fokusem podczas zbierania (i
to, co go zawiera lub w nim jest) nie dostaje PASS ani FAIL, bo wskaźnik fokusu mógłby wejść do próbek, a fokusu
skrypt nie zdejmuje. Ukryty checkbox lub radio z widoczną etykietą albo rysującym sąsiadem to UNVERIFIED
`pseudo-element-control`, nie EXEMPT, bo kontrolkę widać gdzie indziej. Kontrola nie ma trybu `report`: FAIL zmienia wynik i kod
wyjścia. Strona bez kandydatów daje UNVERIFIED `no-samples`, nie PASS. Reguła: pasmo i pierścień są prostokątne,
więc kontrolka zaokrąglona (proste odcinki mniej niż połowa obwodu), która nie przechodzi, jest UNVERIFIED
`shape-unknown`, nigdy FAIL; blade okrągłe obramowanie też. Szczegóły,
progi i przyczyny: `library/skills/ui-verify/references/a11y-nontext.md`.

Kontrast tekstu nie zależy od tego, czy strona ma CSP: tekst na zrzucie ukrywa arkusz konstruowany, a jego skutek jest
sprawdzany po fakcie. Brak potwierdzonego ukrycia to UNVERIFIED `text-not-hidden`, nie zgadywany kolor. Zmiana układu
między pomiarem a zrzutem (`recheck`), także nowy narysowany tekst, daje UNVERIFIED `layout-shift` dla całej strony. Zero zmierzonych tekstów przy
narysowanym tekście nie jest PASS: strona dostaje ostrzeżenie `contrast-nothing-measured`, a licznik `pages[].contrast`
podaje narysowany, zmierzony i nierozstrzygnięty tekst. Przejście Tab zaczyna się od początku dokumentu, a treść
zamkniętego `details` nie jest celem, o ile strona jej nie pokazuje przez `::details-content`; zmiana DOM w trakcie przejścia zamienia FAIL reguł zależnych od przejścia
w UNVERIFIED `dom-changed`, nie w PASS.

Limity i granice są w `library/skills/ui-verify/references/a11y.md`, a granice `non-text` w `a11y-nontext.md` obok. Zamknięty shadow DOM i iframe z innego originu nie
są audytowane.
