# Kontrast elementów nietekstowych (`non-text`, WCAG 1.4.11)

Opis całego audytu (konfiguracja, wyjątki, schemat raportu, kody, limity): [a11y](a11y.md).

Kontrola `non-text` (poziom AA, `basis: wcag`) nie należy do domyślnych `checks`. Strona, która jej nie wymienia,
ma ten sam digest, `findings[]`, `summary` i kod wyjścia co przed nią. Kontrola nie ma trybu `report`: każdy FAIL
jest FAIL (kod 1), a UNVERIFIED działa jak w pozostałych regułach (kod 3). Brak kandydatów nie daje PASS (patrz
„Brak pomiaru”).

Kandydaci (zbiera skrypt strony, tylko do odczytu; nic na stronie nie jest klikane ani przełączane):

- komponenty formularza: `input` (bez `hidden`, `submit`, `button`, `reset` i `image`), `textarea`, `select` oraz
  elementy z rolą `textbox`, `combobox`, `searchbox`, `spinbutton`, `listbox`, `slider`, `switch`, `checkbox`, `radio`;
- ikony: `svg`, `img` i `canvas`, które są jedyną zawartością przycisku albo linku, albo mają rolę `img` z nazwą
  dostępną. Ikona przycisku bez tekstu jest oceniana na rekordzie grafiki, więc wynik wskazuje selektor `svg` albo `img`.
  Przycisk albo link milczy tylko wtedy, gdy któryś zebrany rekord grafiki wskazuje właśnie jego jako swoją kontrolkę;
  inaczej (np. grafika należy do linku zagnieżdżonego w przycisku) dostaje UNVERIFIED `shape-unknown`. Grafika w innej
  kontrolce z tekstem (np. komórka lub `div` z `tabindex`, pozycja menu) jest mierzona;
- wskaźniki stanu w bieżącym stanie: `aria-selected="true"`, `aria-pressed` i `aria-checked` ze stanem `true` albo
  `mixed`, `aria-current` innym niż `false`, `aria-expanded` także `false` (to też stan). Element w stanie „wyłączonym”
  bez roli przycisku nie daje wyniku (żadnego findingu). Przełączanie stanu (klik, zmiana `checked`) nie jest wykonywane.

Drzewo spłaszczone: kontrolkę ikony, `inactive`, `aria-hidden`, przodków i trafienie kontrola `non-text` ustala po
drzewie, które widać (element wstawiony przez `<slot>` otwartego shadow DOM należy do przodków slotu). Pozostałe
kontrole `a11y` tego nie robią.

Fokus: skrypt strony nie zdejmuje fokusu. Kandydat, który ma fokus podczas zbierania (np. `autofocus` albo `focus()`
w skrypcie, także wewnątrz shadow root), zawiera element z fokusem albo jest w nim zawarty, nie dostaje PASS ani FAIL:
UNVERIFIED `shape-unknown` (potwierdzalne) z notatką `the element had focus while measured; the focus indicator may be
in the sample`. Fokus na kontenerze (np. `main` z `tabindex="-1"`) obejmuje wszystkich kandydatów w środku.

Limit: 2000 kandydatów na stronę. Nadmiar nie jest mierzony: UNVERIFIED `truncated` z kluczem `nontext-truncated`
i ostrzeżenie `nontext-truncated` (bez ścieżki wyjątku).

Wyłączenia przed pomiarem (EXEMPT, w tej kolejności):

- `not-rendered`: ukryty przez `display`, `visibility` albo `opacity: 0`, o rozmiarze 0, przycięty do 1 px albo
  w zamkniętym `details`. Ukryty `input`, którego kontrolka może być rysowana gdzie indziej, nie jest tu wyłączany
  (zob. przyczynę `pseudo-element-control`).
- `inactive`: `disabled` albo `aria-disabled="true"` (także na kontrolce, do której należy ikona).
- `decorative`: `aria-hidden="true"` na elemencie lub przodku, `role="presentation"` albo `role="none"`, `img` z `alt=""`.
  Nie dotyczy elementu interaktywnego, komponentu, przycisku ani grafiki będącej jedynym znakiem kontrolki bez tekstu,
  więc `aria-hidden` i `alt=""` ich nie zwalniają. Ikona bez nazwy w przycisku z widocznym tekstem także jest `decorative`.
- `text-identifies`: przycisk lub link z widocznym tekstem (rozpoznanie daje tekst, który mierzy kontrola `contrast`).
  Nazwana ikona obok tekstu w takim przycisku lub linku dostaje `text-identifies`, nienazwana `decorative`. Zwolnienie
  grafiki obok tekstu dotyczy tylko przycisku i linku (element `button`, `a` z `href` albo `tabindex`, rola `button`
  lub `link`).
- `user-agent`: natywna kontrolka `checkbox`, `radio`, `range`, `color`, `file` albo `date` z zachowanym `appearance`
  i rozmiarem nieostylowanej kontrolki (±0,5 px). Obramowanie i tło nie są porównywane. Pola `text`, `email`,
  `password`, `search`, `number`, `textarea` i `select` nie są wyłączane: są mierzone, więc domyślne obramowanie
  przechodzi. Checkbox z zachowanym rozmiarem, ale ostylowany przez autora, dostaje EXEMPT (granica).

Regiony i werdykt. Pudełko komponentu (`box`, CSS px dokumentu) daje trzy prostokątne regiony:

- pasmo: cztery paski przy krawędziach, o grubości widocznego obramowania (styl inny niż `none` i `hidden`, szerokość
  co najmniej 1 px). Bez widocznego obramowania pasma nie ma (`border` w `measured` to `null`);
- wypełnienie: wnętrze bez pasma i bez marginesu 2 px;
- pierścień: 2 px na zewnątrz pudełka, bez fragmentów zasłoniętych przez inne komponenty i bez punktów poza stroną
  (tylko pierścień może być częściowy, zob. progi).

Kolor regionu to kolor dominujący (najczęstszy kolor próbek, odporny na antyaliasing i tekst).
Werdykt komponentu:

- PASS, gdy **pasmo albo wypełnienie** osiąga kontrast co najmniej 3,0 względem pierścienia (komponent rozpoznaje się
  po obramowaniu albo po wypełnieniu). `measured` ma `border`, `fill` i `outside` (kolor pierścienia) oraz
  `kind: boundary`; `borderFill` jest tylko informacją;
- FAIL, gdy oba są poniżej 3,0. `note` podaje, który region jest najlepszy;
- UNVERIFIED `media-background`, gdy żaden nie przechodzi, a któryś region nie ma koloru dominującego.

Ikona: kolor dominujący pikseli pudełka, które różnią się od tła pierścienia (więcej niż 1 w którymś kanale), wobec
tego tła. Pudełko ikony to region. Ikona z własnym kaflem (tłem w pudełku ikony) mierzy kafel, nie glif.
Wskaźnik stanu jest mierzony jak komponent (`kind: state`). W `measured` jest też `offContrast`: kontrast wypełnienia
wobec rodzeństwa w stanie „off”. To tylko informacja, nie wchodzi do werdyktu.

Wskaźnik stanu narysowany przez `box-shadow` (`measured.shadow`) albo przez rodzica:

- Cień o obsługiwanej geometrii (jedna warstwa, bez rozmycia, bez skali, o czytelnej wartości) jest mierzony jako pas
  wobec sąsiedniego tła: co najmniej 3:1 daje PASS, jeśli cień nie jest wspólny z odpowiednikiem (zob. następny punkt).
  Pas wewnętrzny (`inset`) mierzy się na dwóch pikselach po wewnętrznej
  stronie każdego boku, na którym biegnie cień; kolor dominujący każdego boku liczy się osobno i rozstrzyga najsłabszy
  bok. Bok bez dominującego koloru: UNVERIFIED `media-background`.
- Cień wspólny z odpowiednikiem: gdy odpowiednik w stanie „off” ma cień tego samego koloru (w tolerancji `recheck` tekstu: 1 na kanał, alfa 0,01), a pas własnego cienia elementu,
  ułożony na odpowiedniku i mierzony tak samo (wobec sąsiedniego tła), jest tam namalowany jak obliczony i ma co najmniej 3:1, cień nie odróżnia stanu. Wynik to FAIL z `measured.shadow` i `measured.offShadow`
  (kontrast pasa odpowiednika) oraz notą „the box-shadow is also on the “off” counterpart: it does not tell the state”.
  Odpowiednik to pierwszy element w tym samym rodzicu (dla bieżącego `a[aria-current]` listy `ul > li > a` także w innym `li` tej listy, bez `aria-current`), o tym samym tagu, widoczny (`hidden` = false), z `opacity` powyżej 0,
  bez flagi trafienia, filtra, grupy z malowaniem i multimediów, z atrybutem stanu w wartości przeciwnej („off”). Pierwszy
  taki element decyduje, także gdy nie ma cienia. Odpowiednik z cieniem innego koloru, innej grubości lub położenia, bez cienia, z cieniem o geometrii
  nieobsługiwanej, z pasem poniżej 3:1 albo brak odpowiednika daje PASS. Znacznik rodzica pokazany jak w „state-indicator-elsewhere”
  ma pierwszeństwo: wynik to wtedy UNVERIFIED `state-indicator-elsewhere` zamiast FAIL. Gdy pas odpowiednika nie daje się zmierzyć
  (brak dominującego koloru albo nieczytelna próbka), wynik to UNVERIFIED `media-background` (potwierdzalny).
- Inna geometria albo nieczytelna wartość cienia: UNVERIFIED `shape-unknown`. Element z fokusem: PASS, FAIL i
  `state-indicator-elsewhere` zamieniają się w `shape-unknown`.
- Obramowanie albo wypełnienie z kontrastem co najmniej 3:1 daje PASS przed cieniem.
- Znacznik na rodzicu (obramowanie, tło albo cień) daje UNVERIFIED `state-indicator-elsewhere` (potwierdzalny), gdy
  jest namalowany w kolorze ze stylu, ma co najmniej 3:1 wobec otoczenia i wobec tego samego miejsca u każdego
  odpowiednika, a styl rodzica różni się od stylu wszystkich odpowiedników. Odpowiednik to ten sam znacznik elementu
  w stanie „off”, którego rodzic ma ten sam znacznik i wspólnego dziadka z rodzicem elementu. Odpowiednik pod tym samym
  rodzicem (także ukryty) daje FAIL.
- Słaby, niemalowany albo nieczytelny znacznik na rodzicu zostaje FAIL.

Granice wskaźnika stanu: kontrast jest liczony wobec tła widocznego na zrzucie, więc cień przycięty przez kontener o tle
w kolorze cienia może dać PASS; ciemny fragment będący mniejszością boku nie obala PASS; `aria-expanded="false"` nie ma
odpowiednika, więc znacznik na rodzicu go nie dotyczy; `aria-current="page"` nie liczy `offContrast` (informacja);
czas sprawdzania znaczników na rodzicu nie został zmierzony.

Progi ochronne (wartości z `lib/a11y-nontext.mjs` i `lib/a11y-page.mjs`):

- region o mniej niż 8 punktach (`MIN_REGION_PIXELS`) to `shape-unknown`;
- pasmo, wypełnienie i ikona wymagają wszystkich punktów: choć jeden punkt pod innym komponentem albo poza stroną daje
  `clipped`, gdy poza stroną leży więcej punktów niż pod innymi komponentami, inaczej `occluded`;
- tylko pierścień toleruje brak części punktów: musi zostać co najmniej 50% (`MIN_RING_FRACTION`) i co najmniej 8
  próbek, inaczej `clipped` albo `occluded` jak wyżej;
- kolor dominujący: co najmniej 25% próbek regionu (`MIN_DOMINANT_SHARE`); inaczej region nie ma wiarygodnego koloru;
- tło pierścienia zmienne (gradient, obraz): kontrast według 1. percentyla, gdy jest co najmniej 100 próbek, a przy
  mniejszej liczbie według najgorszej próbki. Notatka `sampled`;
- glif ikony: co najmniej 8 pikseli różniących się od tła, inaczej UNVERIFIED `no-samples`. Ikona z więcej niż 6
  kolorami wypełnienia (`MAX_ICON_FILLS`), gradientem albo filtrem to `complex-graphic`;
- region o boku nie większym niż 2 × (obramowanie + 2) px (bez obramowania: 4 px) nie ma wnętrza do pomiaru, więc
  `shape-unknown`;
- próbkowanie siatką do około 4096 punktów na region (`MAX_REGION_POINTS`). Przerzedzenie dotyczy głównie dłuższego
  boku, tak aby cienkie pasma nie wypadły z próby.

Próg: `thresholds.nonText` (1..21, domyślnie 3,0). Podniesienie jest dozwolone. Zejście poniżej 3,0 wymaga `reason`
(bez niego błąd 2), z `reason` daje ostrzeżenie `threshold-lowered`. Kontrast tekstu tego klucza nie używa.

Drugi zrzut. Kontrola robi osobny zrzut całej strony, bez ukrywania tekstu (ikony często używają `currentColor`).
Ma ten sam plan klipów i limity dekodera co kontrast tekstu. Przed zrzutem i po nim sprawdzany jest układ: wysokość
i szerokość dokumentu oraz pudełka kandydatów (tolerancja 0,01 px), a dla każdego kandydata także wygląd: widoczność,
efektywna przezroczystość, tło i cień (tolerancje jak w `recheck` tekstu, [a11y](a11y.md#kontrast-tekstu-contrast)). Zmiana układu albo wyglądu daje UNVERIFIED
`layout-shift` dla całej strony, a wyniki zebrane z pikseli nie są raportowane (zostają tylko wyniki ustalone bez zrzutu);
strona za wysoka `page-too-tall`; obie przyczyny są UNVERIFIED reguły `non-text-contrast` bez ścieżki wyjątku.

Brak pomiaru: strona z `non-text` bez kandydatów, ze samymi EXEMPT albo z niepoprawnym rekordem kandydata daje
UNVERIFIED `no-samples` (exit 3). Strona bez pól i ikon nie dostaje PASS. Błąd samej fazy (wyjątek inny niż limit
dekodera) daje ostrzeżenie `nontext-failed` i UNVERIFIED `no-samples`.

Przyczyny UNVERIFIED tej kontroli (zob. też tabele w [a11y](a11y.md#kody-przyczyn)):

- `pseudo-element-control`: `input` ukryty wizualnie (`display: none`, `visibility`, `opacity: 0`, rozmiar do 1 px,
  poza stroną, `clip-path`), którego kontrolka może być rysowana gdzie indziej (poza pomiarem): widoczny pseudoelement
  z `content` przy nim, a dla `checkbox` i `radio` także widoczna etykieta (`label` owijająca albo przez `for`,
  widoczny element z `aria-labelledby`) lub widoczny sąsiad (poprzedni albo następny element), który coś maluje (tło,
  obramowanie, cień, pseudoelement, grafika; także w jego bezpośrednich dzieciach). Inna kontrolka formularza i
  etykieta innej kontrolki nie liczą się jako sąsiad. Taki `input` nie dostaje EXEMPT (poza `inactive`). Bez widocznej
  etykiety i rysującego sąsiada, a także gdy cała kontrolka razem z etykietą jest ukryta, zostaje `not-rendered`.
- `raster-graphic`: `img` lub `canvas` jako ikona (kolorów obiektu nie da się oddzielić od tła).
- `complex-graphic`: `svg` z gradientem, filtrem albo ponad 6 kolorami wypełnienia.
- `shape-unknown`: region bez wnętrza (zob. progi), przycisk z kilkoma grafikami bez tekstu, przycisk bez rekordu
  grafiki, który wskazywałby właśnie jego, element z fokusem podczas pomiaru albo rekord bez kształtu.
- przyczyny pomiarowe kontrastu tekstu (`occluded`, `clipped`, `filter-or-blend`, `media-background`,
  `opacity-group-with-paint`) obowiązują także tu.

Wszystkie te przyczyny można potwierdzić (`CONFIRMABLE_REASONS`), poza `truncated`, `page-too-tall`, `layout-shift`
i `no-samples`.

Granice kontroli `non-text`:

- Pasmo i pierścień są prostokątne. Kontrolka z widocznym obramowaniem, której proste odcinki boków stanowią mniej niż
  połowę obwodu prostokąta (`2·max(0, w − 2r) + 2·max(0, h − 2r) < w + h`, np. okrągłe radio albo krótka pigułka; promień
  nieczytelny albo eliptyczny też), a pomiar nie przechodzi, dostaje UNVERIFIED `shape-unknown` zamiast FAIL (zarówno
  `boundary`, jak i `state`). Dlatego naprawdę blade okrągłe obramowanie też jest UNVERIFIED, nie FAIL: obejrzyj je i
  potwierdź. PASS, kontrolki bez obramowania i ikony nie podlegają tej regule; zwykłe zaokrąglenie narożników (np. 4 px
  na polu) nadal daje FAIL. Promień to najmniejszy z czterech narożników, więc kontrolka z jednym ostrym rogiem i dużymi
  pozostałymi liczy się jak mniej zaokrąglona i może dać fałszywy FAIL; przy `transform` próg jest przybliżony.
- Kontrolka rysowana za ukryty `input` nie jest mierzona ani zbierana jako kandydat; wynik dostaje tylko `input`
  (`pseudo-element-control`). Wrapper, który nie jest etykietą (np. `div.checkbox::before` wokół ukrytego `input`), nie
  jest rozpoznawany: bez widocznej etykiety i bez rysującego sąsiada taki `input` dostaje EXEMPT `not-rendered`.
  Heurystyka sąsiada może też objąć element, który niczego dla kontrolki nie rysuje (UNVERIFIED zamiast EXEMPT).
- Za ukryty wizualnie liczy się też `input` z dowolnym `clip-path`: widoczny, tak ostylowany `checkbox` lub `radio`
  z etykietą dostaje UNVERIFIED zamiast pomiaru. Etykieta `display: contents` z samą grafiką, która nie stoi tuż obok
  `input`, nie jest widziana (EXEMPT `not-rendered`). Fokus w shadow root przypiętym do `body` nie jest wykrywany.
- Font ikonowy z ligaturami (np. słowo `delete` rysowane jako glif) liczy się jak widoczny tekst: przycisk lub link z
  samą taką ikoną dostaje `text-identifies`, a kontrast glifu mierzy tylko kontrola `contrast` (próg dla tekstu).
  Pomijane są tylko znaki z obszaru prywatnego i znaki formatujące.
- Fokus jest sprawdzany tylko jako relacja zawierania: pierścień elementu z fokusem, który sięga próbek sąsiada, nie
  jest wykrywany.
- Dla treści wstawionej przez `<slot>` ukrycie, `opacity`, filtr, przycięcie, transformacje i `fixed`/`sticky`
  elementów shadow DOM leżących między slotem a hostem nie są sprawdzane po drzewie spłaszczonym.
- Pseudoelementy z `content` poza ukrytym `input` nie są mierzone.
- Nakładka z `pointer-events: none` nie jest wykrywana jako zasłonięcie, bo trafienie (`elementFromPoint`) jej nie widzi.
- Element `fixed` albo `sticky` na stronie wyższej niż okno przeglądarki: UNVERIFIED `clipped`. Na stronie tylko
  szerszej niż okno takiej reguły nie ma, a położenie tych elementów w zrzucie całej strony nie zostało w tym układzie
  sprawdzone w przeglądarce.
- Animacje nieskończone (kolor, przezroczystość, cień, `transform`, Web Animations; także w otwartych shadow root, nie w ramkach)
  są anulowane od zebrania do ostatniego `recheck` i przywracane po nim: obracający się spinner albo pulsujący cień nie dają
  `layout-shift`, a kandydat jest oceniany w stylu bazowym. Animacja skończona (przejście, `animation` z liczbą powtórzeń)
  zmieniająca pudełko, kolor, przezroczystość albo cień kandydata między zebraniem a zrzutem może dać `layout-shift` dla całej
  strony; ta przyczyna nie ma wyjątku ani potwierdzenia.
- Nakładające się rodzeństwo zasłania region: choć jeden zakryty punkt pasma, wypełnienia albo ikony daje `occluded`;
  pierścień toleruje do połowy zakrytych punktów.
- Zmiana koloru ikony (np. `fill` w SVG) bez zmiany tła, cienia, widoczności i przezroczystości kandydata nie jest
  wykrywana: kontrola układu porównuje pudełka, wymiary, tło, cień, widoczność i efektywną przezroczystość.
- Stany są tylko bieżące. `aria-expanded="false"` też jest stanem, więc rozwijane listy mogą dać więcej FAIL, niż
  użytkownik widzi jako problem.
- Element z `aria-hidden` lub `alt=""`, który jest nadal mierzony (interaktywny, komponent, grafika bez tekstu),
  dostaje notatkę `aria-hidden on an element that is still judged`.
- Closed shadow DOM i iframe z innego originu nie są audytowane (jak przy kontraście tekstu).
- Czas pomiaru przy 2000 kandydatach nie został zmierzony.
- Poza zakresem: przełączanie stanów, tryb wysokiego kontrastu i forced colors, 2.4.11, 2.4.12.

Wyjątki dla `non-text`: zob. [a11y](a11y.md#plik-wyjątków-i-potwierdzeń). Fałszywy FAIL komponentu rozpoznawanego inną wskazówką
(np. wyraźna etykieta i podkreślenie) zamyka wyjątek z `reason`, tak jak dla tekstu.
