# Audyt `a11y`: fikstury i ich uruchamianie

Dla autorów zmian w skrypcie `a11y.mjs`; opis audytu: [a11y](a11y.md).

Katalog: `fixtures/a11y/` (strony HTML, konfiguracje `*.config.json`, `exceptions.json`, `contrast/`). Fikstury to
pliki `file:`, bez serwera, z wyjątkiem K4: test e2e podaje `csp-hide.html` z serwera loopback (`127.0.0.1`) z nagłówkiem
`Content-Security-Policy: style-src 'self'`.

| Fikstura | Co pokazuje |
|---|---|
| `contrast/page.html` + `contrast.config.json` + `contrast/expected.json` | pięć elementów kontrastu: `#pass` 4,61, `#large-only` 3,45 (duży tekst PASS), `#fail` 2,17, `#layer-pass` 12,30, `#layer-fail` 2,52. Przypadek odbiorczy |
| `defects.html` + `defects.config.json` | jeden świadomy błąd na regułę: cel 20 x 20 px bez odstępu, `outline: none`, `tabindex="3"`, `console.error`, tło z obrazem pod tekstem (FAIL każdej reguły) |
| `clean.html` + `clean.config.json` | wersja poprawna: PASS, bez FAIL i UNVERIFIED |
| `console.html` + `console.config.json` | żądanie spoza listy originów: abortowane, `blocked-origin` w `warnings` |
| `console-error.html` + `console-error.config.json` + `exceptions.json` | błąd konsoli zamieniony w EXCEPTED wpisem z `messageContains` |
| `console-only.config.json` | tylko `checks: ["console"]` z wyjątkiem |
| `opacity-group.html` + `opacity-group.config.json` | grupa `opacity` z tłem: UNVERIFIED, po potwierdzeniu w `exceptions.json` CONFIRMED |
| `overlay.html` + `overlay.config.json` | półprzezroczysta nakładka: UNVERIFIED, po potwierdzeniu CONFIRMED |
| `tall.html` + `tall.config.json` | strona ok. 5000 px: współrzędne dokumentu |
| `huge.html` + `huge.config.json` | strona powyżej 20 000 px: klipy po 4000 px |
| `too-tall.html` + `too-tall.config.json` | strona powyżej 64 000 px: UNVERIFIED `page-too-tall` |
| `fixed-sticky.html` + `fixed-sticky.config.json` | elementy `fixed` i `sticky` w początkowym przewinięciu |
| `lazy.html` + `lazy.config.json` | obraz `loading=lazy` z `data:` pod tekstem |
| `clip-text.html` + `clip-text.config.json` | `background-clip: text`: UNVERIFIED |
| `modern-colors.html` + `modern-colors.config.json` | oklch, lab, hsl, display-p3 zamieniane na sRGB |
| `frames-shadow.html` + `frames-shadow.config.json` | iframe (srcdoc) i otwarty shadow DOM |
| `mouse.html` + `mouse.config.json` | `focus.mouse`: nawigacja po kliknięciu poza originy zablokowana |
| `multi.config.json` | dwie strony w jednej konfiguracji |
| `login.html`, `app.html` + `login.config.json` | logowanie przez `fill` z `valueEnv` i `click`; zalogowany widok |
| `rtl.html` + `rtl.config.json` | `dir="rtl"`: kolejność Tab od prawej, bez cofnięcia (`order.mode: "fail"`) |
| `focus-contrast.html` + `focus-contrast.config.json` + `expected-focus.json` | `focus.contrast` i `focus.appearance` w trybie `fail`: pierścienie 2 px i 1 px, koło i pigułka, blady pierścień (FAIL `focus-contrast`), brak wskaźnika (bez nowych reguł), pierścień poza klipem (`clipped`), wielowierszowy link (`shape-unknown`), natywny fokus (zależny od przeglądarki), ramka pojawiająca się po utracie fokusu (`#blur-border`, udokumentowany fałszywy PASS) i kontrolka 1 x 1 z pierścieniem na sąsiedzie (`#sr-only`: `focus-contrast` PASS, `focus-appearance` `shape-unknown`). `expected-focus.json` to wartości policzone ręcznie, czytane przez test e2e (nie przez `--expect`) |
| `non-text.html` + `non-text.config.json` + `expected-nontext.json` | kontrola `non-text` (`checks: ["non-text"]`): pole z bladym obramowaniem 1,61:1 (FAIL), pole z obramowaniem 7:1 (PASS), pole bez obramowania z wypełnieniem 7:1 (PASS), ikona przycisku bez tekstu 7:1 (PASS) i 1,92:1 (FAIL), ikona dekoracyjna i przycisk z tekstem (EXEMPT), `disabled` (EXEMPT), natywny checkbox (EXEMPT `user-agent`), ukryty checkbox z `::before` i ukryty checkbox z samą widoczną etykietą (UNVERIFIED `pseudo-element-control`), ukryty checkbox bez etykiety i rysującego sąsiada (EXEMPT `not-rendered`), ikona 1,92:1 wstawiona przez `<slot>` do przycisku w shadow DOM (FAIL), pole z `autofocus` (UNVERIFIED `shape-unknown`), ikona `img` (UNVERIFIED `raster-graphic`), ikona z gradientem (UNVERIFIED `complex-graphic`), zaznaczona zakładka 5,99:1 (PASS) i 1,16:1 (FAIL), pole na gradiencie (PASS, 1. percentyl). Okrągłe radio 24 px z czarnym i z bladym obramowaniem (UNVERIFIED `shape-unknown`) oraz pigułka 48 × 24 px z czarnym obramowaniem (PASS); granica w „Granice kontroli `non-text`”. `expected-nontext.json` to wartości policzone ręcznie, czytane przez test e2e |
| `non-text-empty.html` + `non-text-empty.config.json` | strona bez kandydatów przy `checks: ["non-text"]` (sam tekst): UNVERIFIED `no-samples`, kod 3 |
| `tab-dom-once.html`, `tab-dom-always.html` + `*.config.json` | strona, która podmienia węzły celów w trakcie przejścia Tab: raz (`once`) albo przy każdym przejściu (`always`). Pierwsza daje PASS po powtórce, druga UNVERIFIED `dom-changed` |
| `tab-skip.html`, `tab-cut.html`, `tab-keep.html` + `tab-defects.config.json` | cel nieosiągalny (`tab-unreachable` FAIL), ucięta sekwencja przez `blur` na pierwszym elemencie i pułapka fokusu (`tab-trap` FAIL) bez zmian DOM |
| `details.html` + `details.config.json` | zagnieżdżone zamknięte `details`: treść ukryta nie jest celem Tab ani tekstem do kontrastu; `summary` zamkniętego `details` jest celem |
| `autofocus.html`, `autofocus-tabindex.html`, `autofocus-dialog.html`, `focus-script.html`, `autofocus-modal.html` | `autofocus` i `focus()` przy starcie strony: przejście zaczyna się od początku dokumentu; `autofocus-modal` (okno z pułapką) zachowuje sekwencję `#m1`, `#m2`, `#m3` |
| `state-shadow.html` + `state-shadow.config.json` | wskaźniki stanu przez `box-shadow` elementu i na rodzicu (kontrola `non-text`) |
| `state-shadow-near.html` + `state-shadow-near.config.json` + `expected-nontext.json` (`nearShadow`) | wspólny cień w innym `li` listy `ul > li > a` (`aria-current`) i kolor cienia odpowiednika o 1 albo 3 na kanał |
| `recheck-late.html` + `recheck-late.config.json` | jedyny tekst ukryty przy zebraniu i pokazany przy `recheck`, bez zrzutu: `layout-shift` |
| `animations.html` + `animations.config.json` | pięć rodzajów animacji nieskończonych (kolor, `opacity`, cień, `transform`, Web Animations) pole z animowanym obramowaniem i blok zmieniający rozmiar dokumentu: bez `layout-shift` |
| `details-shown.html` + `details-shown.config.json` | zamknięte `details`, którego treść strona pokazuje przez `::details-content`: treść jest mierzona; `#plain` dostaje EXEMPT tylko wtedy, gdy przeglądarka czyta styl pseudoelementu |
| `current-color.html` + `current-color.config.json` | tło i obramowanie na `currentColor` pod tekstem zostają na zrzucie; `select` i markery list mają `color` ustawiony (K4) |
| `math-hide.html` + `math-hide.config.json` | rozciągnięte nawiasy i pierwiastek MathML nie zostają na zrzucie, więc nie dają fałszywego FAIL (K4) |
| `csp-hide.html`, `csp-hide.css`, `csp-hide.js`, `csp-shadow.css` | K4: strona z `style-src 'self'`, tekst w shadow root i `::before`; wymuszony `!important` (`-webkit-text-fill-color` na elemencie, `text-shadow` na `::first-letter` i `::first-line`, który Chrome maluje mimo arkusza) daje `text-not-hidden` |
| `recheck-visible.html`, `recheck-hidden.html` | tekst widoczny i ukryty na jednej stronie (K5, kontrola zmian układu) |
| `state-zero/` | wzorzec (golden) zachowania konfiguracji bez kluczy `focus.contrast` i `focus.appearance`: `configs.json`, `configs-synthetic.json` i raporty `report-*.json|md`; czyta je test `a11y-baseline.test.mjs`. Brak pliku to błąd testu |
| `golden-e2e/state-zero-e2e.json` | wynik wszystkich istniejących fikstur `a11y` w prawdziwym Chrome: reguła, selektor, werdykt, przyczyna, `summary`, wynik i kod wyjścia (wartości `measured` nie są porównywane). Nagrywany tylko ze skryptów wskazanego commitu bazowego; czyta go `a11y-golden-e2e.test.mjs` (zob. nagłówek testu). Test wymaga Chrome i cache zależności |

Uruchomienie (wymaga Chrome i zależności z cache, czyli `install.mjs --check` z kodem 0). `outDir` musi leżeć pod
katalogiem konfiguracji, więc fikstury kopiuje się do katalogu tymczasowego (tak robi test e2e):

```
node <skill>/scripts/a11y.mjs --config <kopia>/contrast.config.json --expect contrast/expected.json out-contrast
```

Selftest: `node <skill>/scripts/a11y.mjs --selftest` (bez sieci i przeglądarki). Testy: `tests/ui_verify/a11y-*.test.mjs`
(czysta logika, a także e2e z Chrome, pomijane z powodem `e2e-chrome` bez przeglądarki).
