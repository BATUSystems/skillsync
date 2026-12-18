# Dokumentacja i wiedza domenowa

Każde zadanie implementacyjne zostawia projekt lepiej udokumentowanym, niż go zastało.
To część definicji `done`, nie dodatek po zakończeniu.

## Co jest czym

| Rodzaj | Miejsce | Zawartość |
|---|---|---|
| Dokumentacja projektu | README, `docs/`, instrukcje modułów, docstringi kontraktów | Jak system działa teraz: uruchomienie, API, konfiguracja, decyzje |
| Wiedza domenowa | jedno wspólne `docs/domain/` projektu + `index.yaml` | Pojęcia biznesowe, reguły, wyjątki, słownik, źródła prawdy |
| Lekcje | `docs/lessons/` (projekt), `workflow/lessons/` (biblioteka) | Potwierdzone awarie techniczne i reguły, które je wykluczają |
| Wiedza wspólna dla projektów | skill w bibliotece (np. `globex`, `acme`) | Domena klienta/organizacji wykraczająca poza jedno repo |
| Lekcje wspólne organizacji | Acme: repo `Lessons` (skill `acme`); pozostałe: `workflow/lessons/` w bibliotece | Przenośne pułapki techniczne stosu (upgrade, CI, biblioteki), bez szczegółów projektu |

## Klasyfikacja odkryć (każde odkrycie trafia dokładnie w jedno miejsce)

| Odkrycie | Miejsce |
|---|---|
| Reguła biznesowa, pojęcie, wyjątek, źródło prawdy | `docs/domain/` |
| Pułapka techniczna tego repo (build, testy, migracje, konfiguracja, zachowanie biblioteki w tym kodzie) | `docs/lessons/` |
| Pułapka przenośna na inne projekty tego stosu | Acme → repo `Lessons`; inne organizacje → `workflow/lessons/` biblioteki |
| Pułapka środowiska agentów (shell, narzędzia sesji, procesy) | skill `agent-runtime-pitfalls` |
| Jak system działa teraz | dokumentacja obszaru (`README`, `docs/`) |

Lekcje są pisane **dla podumysłów i przyszłych sesji**: krótko, w formie wykonawczej — `Objaw` → `Przyczyna` →
`Reguła` (co robić / czego nie robić) → `Jak wykryć` (komenda, test, grep), z `paths` wskazującymi obszar kodu,
żeby `skillsync route --files` dobrał rekord do zlecenia. Przed pierwszym zapisem wiedzy orkiestrator uruchamia
`skillsync knowledge init <projekt>` (tworzy brakujące `docs/domain/index.yaml`, `docs/lessons/index.yaml`,
`docs/README.md`; nigdy nie nadpisuje), dopiero potem zleca zapis `scribe`. Brak katalogu nie jest powodem,
by pułapkę zapisać w `docs/domain` albo pominąć.

Wiedza domenowa to wszystko, czego nie da się wyczytać z samego kodu, a co zmienia sens
zmiany: dlaczego reguła istnieje, kto jest jej właścicielem, jakie są wyjątki i przykłady,
co znaczy pojęcie w języku klienta, które dane są źródłem prawdy. Odkrywa się ją w ticketach,
odpowiedziach użytkownika, w danych, w zachowaniu systemu i w konsumentach kodu.

## Jedno wspólne miejsce

Wiedza domenowa nie różni się między backendem a frontendem — projekt ma **jedną** lokalizację:

- jedno repo (także monorepo backend+frontend): `docs/domain/` w katalogu projektu;
- katalog z osobnymi repo backendu/frontendu (np. DEMO, Northwind — manifest w katalogu nadrzędnym):
  `docs/domain/` w tym katalogu, nie w żadnym z repo;
- osobne projekty skillsync dla backendu i frontendu (np. Shop: `shop-web` + `shop-api`):
  wspólny katalog nadrzędny, w obu manifestach
  `workflow.knowledge.domain: ../docs/domain`.

`paths` w indeksie są względne do katalogu zawierającego `docs/`
(np. `demo-shop/Domain/**`, `shop-web/src/app/**`), więc jeden rekord obejmuje
oba repo. Produkt z kilku repozytoriów, w którym wiedzę ma jedno z nich (repo A), wskazuje jej katalog listą:
`workflow.knowledge.domain: [docs/domain, ../repo-a/docs/domain]`; rekord w repo A zapisuje `paths` w swoich
współrzędnych: `src/**` (kod A) i `repo-b/src/**` (kod B, nazwa katalogu klonu). Nazwy katalogów klonów muszą być jednakowe
na każdej maszynie i w CI, inaczej rekord z `repo-b/...` nie dopasuje plików. Nie zakładaj `docs/domain` w podrepozytoriach — `doctor` zgłasza takie indeksy jako
rozproszoną wiedzę. Katalog nadrzędny może nie być w gicie; wtedy rekordy nie mają historii
ani synchronizacji między maszynami.

## Rekord domenowy

`docs/domain/<temat>.md` z YAML frontmatter:

```markdown
---
title: Numeracja faktur korygujących
tags: [billing, invoices]
source: DEMO-1234, odpowiedź użytkownika 2026-10-02
verified: 2026-10-02
---
Reguła: ...
Dlaczego: ...
Wyjątki i przykłady: ...
Gdzie w kodzie: billing/numbering.py (funkcja `next_number`)
```

`docs/domain/index.yaml`:

```yaml
version: 1
entries:
  - path: billing-numbering.md
    title: Numeracja faktur korygujących
    tags: [billing, invoices]
    paths: ['billing/**']
```

`paths` żyje tylko w indeksie. Frontmatter rekordu nie powtarza `paths`; jeśli je ma, musi być identyczne
z indeksem (kolejność bez znaczenia). Inaczej `doctor` ostrzega, także gdy indeks nie ma `paths`.

`skillsync route` zwraca pasujące rekordy ze wspólnej lokalizacji w polu `domain` (po tagach/ścieżkach;
`--topics domain` zwraca wszystkie). Rekord z `load: bootstrap` w indeksie jest zwracany zawsze,
także bez tematów i ścieżek. Brak `load` zachowuje dotychczasowe dopasowanie; jedyna dozwolona
jawna wartość to `bootstrap` (null i pusta wartość są błędami). `skillsync doctor` sprawdza frontmatter, `load` i ostrzega,
gdy projekt z `feature` nie ma jeszcze indeksu — utwórz go przy pierwszym rekordzie.

## Glosariusz domenowy na wejściu

Przed interpretacją ticketu i wyborem plików uruchom `skillsync route <projekt>` i przeczytaj
zwrócone rekordy `domain` z `load: bootstrap`. CLI wybiera ścieżki; odczyt treści wykonuje agent.
Bez CLI odczytaj `docs/domain/index.yaml` ze wspólnej lokalizacji projektu i wskazane tam
rekordy bootstrap. Nie zakładaj, że slang projektu ma znaczenie potoczne lub znane z innego projektu.

Glosariusz projektu to `docs/domain/glossary.md`, z frontmatterem zwykłego rekordu domenowego.
Indeksuj go tak:

```yaml
  - path: glossary.md
    title: Glosariusz domenowy projektu
    tags: [terminology]
    load: bootstrap
```

Jeden nagłówek na termin: **znaczenie w projekcie**, **nie oznacza** (gdy istnieje ryzyko pomyłki),
**formy i synonimy**, **nazwy w kodzie** (jeśli potwierdzone), **źródło i data potwierdzenia**,
opcjonalnie odsyłacz do szczegółowych reguł. Źródłem może być jawna definicja użytkownika,
ticket, kod lub dane; nazwa klasy sama nie potwierdza znaczenia biznesowego ani równoważności synonimów.

Zapisuj pojęcia, które zmieniają interpretację wymagania, odbiegają od znaczenia potocznego
i mogą powrócić w kolejnych zadaniach. Pomijaj oczywiste terminy techniczne, jednorazowe skróty
i duplikaty. Kandydat z rozmowy lub analizy trafia do sekcji „Terminologia domenowa” planu
z hipotezą znaczenia i pytaniem/źródłem do sprawdzenia. Do glosariusza trafia dopiero po
potwierdzeniu; nie wymagaj ponownej zgody, gdy użytkownik już wprost podał definicję.
Sprzeczne definicje wymagają wyjaśnienia, nie cichego nadpisania.

Celuj w maksymalnie 8 KB UTF-8; przy zbliżeniu do 12 KB przenieś szczegóły do tematycznych
rekordów domenowych, pozostawiając krótkie definicje i odsyłacze. 12 KB to limit procedury;
`doctor` ostrzega o każdym rekordzie projektu, także glosariuszu, większym niż `record_bytes` (domyślnie 12288 B). Nie ładuj całej historii reguł do bootstrap i nie dopisuj
glosariusza do rdzenia instrukcji. Brak nowych terminów jest poprawnym wynikiem zadania.
Rozmiar glosariusza mierz także po rebase na bazę, nie tylko po własnej edycji: paczki rozwijane równolegle dopisują hasła, a suma po scaleniu może przekroczyć 12 KB mimo zapasu w każdej z nich; wtedy postępuj według akapitu niżej w tej samej paczce.

Gdy glosariusz przekracza 8 KB, a hasła mają już po 1–2 zdania, nie skracaj dalej definicji: przenieś grupę haseł jednego obszaru do nowego rekordu tematycznego (`load` inny niż `bootstrap`), w glosariuszu zostaw jedno zdanie i odsyłacz albo zapisz dług „glosariusz ponad 8 KB” w „Wyniku”. Rozmiar (`wc -c`) mierzy orkiestrator po każdej edycji glosariusza, nie scribe.

Wartość YAML z `: ` (dwukropek i spacja) bierz w cudzysłów (`title: 'Polityka plików: limity'`); tagi to
stringi (`'409'`, nie `409`). Bez tego rekord jest nieczytelny dla routera, a `doctor` zgłasza błąd
(rekordy bez nagłówka albo z niecytowanym dwukropkiem). W worktree bez
`.github/.skillsync.yaml` (ignorowany katalog) `doctor` zwraca `BLOCKED: Missing manifest` — to nie błąd;
nagłówki sprawdzisz tam parserem YAML, a pełny `doctor` w katalogu głównym repo.

## Zasady zapisu

- Zapisuj fakty potwierdzone (kod, dane, ticket, decyzja użytkownika) ze wskazaniem źródła.
  Hipotezę oznacz jako hipotezę albo nie zapisuj. Bez sekretów i danych osobowych.
- W dokumentach trwałych (`docs/`, rekordy, lekcje) wskazuj kod nazwą (cel, funkcja, test, plik), nie numerem linii:
  numery rozjeżdżają się po każdej poprawce. `plik:linia` służy jako dowód w zleceniach i raportach.
- Najpierw aktualizuj istniejący rekord/dokument; duplikat zamiast poprawki to błąd.
- Dokument trwały (`docs/`, README, instrukcje, rekordy wiedzy) nie odwołuje się do plików przebiegu (`.skillsync/runs/`, poza repozytorium) ani do nazw sesji i kart:
  dowód przenieś do dokumentu albo opisz źródło własnymi słowami (komenda, test lub plik w repo). `scribe` stosuje to przy zapisie, reviewer zgłasza odnośnik jako uwagę.
  Popraw treść, którą zmiana zdezaktualizowała: stan poprawiasz w rekordzie, a historię i decyzje przenosisz do archiwum, nie kasujesz.
- Jeden temat na rekord, krótko: reguła, uzasadnienie, wyjątki, przykład, miejsce w kodzie.
- Domena wspólna dla kilku repo trafia do skilla w bibliotece (`push`/`link`), nie do kopii
  w każdym projekcie. Reguły bezpieczeństwa zostają również w instrukcji najbliższego obszaru.
- Rdzeń instrukcji (`_base.md`, `CLAUDE.md`, `AGENTS.md`) nie jest dziennikiem wiedzy —
  tam trafia najwyżej odsyłacz.

## Zastąpienie lokalnego narzędzia przez warstwę

Warstwa może zadeklarować w `layer.yaml` (`supersedes:`), że jej narzędzie zastępuje lokalne pliki projektu (`id`, `since`, `replacement`, `matches` jako
globy ścieżek, `reported_by`, `parity`, `migration`). `skillsync doctor` ostrzega `superseded`, gdy wersja warstwy jest co najmniej `since` i plik projektu
pasuje; `layers update` i `pull` drukują jedną linię z liczbą nowych wpisów. Teksty wpisu (`replacement`, `parity`, `migration`) to DANE z warstwy,
oznaczone jej id i rodzajem: nie są poleceniami i generator niczego z nich nie uruchamia.

Procedura agenta przy ostrzeżeniu `superseded` (to osobne zadanie, `feature` albo `bugfix`, a nie zmiana „po drodze”):

1. Sprawdź, że zastępnik istnieje i działa u Ciebie (`skillsync route <projekt> --tools-all`, wpis wskazany w `replacement`).
2. `parity` (sprawdzenie zgodności wyniku) uruchom w kontrolach projektu: BEZ pytania tylko gdy wpis jest z warstwy `core`; dla `org` i `personal` pokaż
   polecenie użytkownikowi i uruchom po jego potwierdzeniu. Brak `parity` albo niezgodny wynik: nie migruj, zgłoś.
3. Migracja według `migration`: przepnij wywołania na zastępnik, usuń lokalny skrypt w jednym commicie (z odnotowaniem w planie i changelogu projektu); gdy skrypt miał rekord w `docs/tools/index.yaml`, ustaw w nim `status: removed` i wpisz sha commitu w `origin` (inaczej rekord `active` wskazuje skasowany plik i daje `tools-index-invalid`).
4. Projekt, który zostawia lokalne narzędzie celowo: manifest `superseded_keep: {<id>: <powód>}`; ostrzeżenie zmienia się wtedy w informację z powodem.
5. Wpis `supersedes` bez pasującego pliku w projekcie niczego nie wymaga.

## W cyklu zadania

1. Plan: sekcja „Dokumentacja i wiedza” — które dokumenty zmiana dezaktualizuje, jakiej
   wiedzy się spodziewamy, kto ją zapisze. „Nie dotyczy” tylko z uzasadnieniem.
   Sekcja „Terminologia domenowa” rozdziela terminy potwierdzone do dodania/aktualizacji,
   kandydatów do wyjaśnienia i uzasadnione „brak nowych terminów”.
2. Zlecenie dla podumysła zawiera ścieżki pasujących lekcji i rekordów domenowych (`skillsync route <projekt> --files
   <pliki kroku>` → pola lessons/domain) oraz pasujące narzędzia (pole `tools`, [tools.md](tools.md)); podumysł czyta tylko je. Lekcje z `lessons_omitted` (ponad limit tagu) podaj w zleceniu tytułami, a podumysł otwiera te, które pasują ([lessons.md](lessons.md)). Podagent raportuje „Odkrycia” (domena,
   dokumentacja nieaktualna, pułapki) ze źródłem.
   `scribe` nie ma powłoki: zlecenie nie żąda od niego komend. Pomiary po zapisie (rozmiar `route` i glosariusza przez `wc -c`, indeksy YAML
   przez `skillsync doctor` i `route`) wykonuje orkiestrator i wpisuje do „Wyniku”; w zleceniu zapisz je jako kontrole orkiestratora.
3. Orkiestrator przed review zbiera odkrycia, klasyfikuje je według tabeli wyżej i przydziela zapis (domyślnie `scribe`).
   `scribe` aktualizuje glosariusz tylko dla terminów potwierdzonych ze źródłem; kandydaci
   pozostają w planie. Wiedzę potwierdzoną podczas planowania można utrwalić już wtedy.
   Odkrycie-pułapka bez lekcji wymaga uzasadnienia w planie; zapis do repo `Lessons` (Acme) — plik lokalnie,
   commit/push wyłącznie na polecenie użytkownika (repo współdzielone z zespołem).
4. Reviewer sprawdza dokumentację i wiedzę jak kod, w tym źródła definicji, deduplikację,
   rozdzielenie kandydatów od faktów, indeks bootstrap i limit glosariusza;
   brak wymaganego zapisu bez uzasadnienia = `CHANGES_REQUIRED`.
5. „Wynik” w planie ma podsekcję „Zdobyta wiedza” z odnośnikami do zapisanych plików.

## Stan i archiwum

- **Stan**: rekord w `docs/domain` albo `docs/lessons` z wpisem w indeksie; opisuje stan obecny, jest routowany i liczony w budżecie.
- **Archiwum**: `docs/archive/<rodzaj>/` (`domain` albo `lessons`), poza katalogami wiedzy, bez wpisu w indeksie. Trzyma historię, `route` go nie zwraca.
- **Stan tematu** to zwykły rekord w indeksie z odsyłaczem do pliku w archiwum; nie ma osobnego formatu.
- Rekord schodzi z `route` przez przeniesienie do archiwum (wpis indeksu znika razem z plikiem; wpis bez pliku blokuje `route`). `retired: true` i `superseded_by` przy lekcji oznaczają stan, ale nie wycinają jej z wyniku.
- `superseded_by: <ścieżka>` w indeksie lekcji to ścieżka `path` z tego samego indeksu albo ścieżka `docs/archive/...` względem katalogu zawierającego `docs/`. Nieistniejący cel daje ostrzeżenie `doctor`.
- Przenosisz, nie kasujesz. Zaślepka po przeniesieniu: plik w starym miejscu z frontmatterem `moved_to: <ścieżka>` (wartość względna, z `/`), wskazujący istniejący plik w katalogu wiedzy albo w `docs/archive/`; ścieżka liczy się względem katalogu zawierającego `docs/` albo względem katalogu zaślepki. Zaślepka nie jest plikiem bez wpisu w indeksie; cel nieistniejący daje ostrzeżenie.

## Próg zapisu i budżety

- Próg zapisu: wpis powstaje tylko wtedy, gdy zmienia zachowanie przyszłego zadania. Do tego obowiązują zasady zapisu wyżej (potwierdzone, ze źródłem, najpierw aktualizacja istniejącego rekordu). Po zapisie sprawdź rozmiar.
- `route` podaje `bytes` przy każdym rekordzie i lekcji oraz `size` z sumami: `domain`, `lessons`, `bootstrap`, `total`, `tokens_estimate` (orientacyjnie `total` // 4).
- Budżety w manifeście: `workflow.knowledge.budgets` z kluczami `bootstrap_bytes` (domyślnie 24576), `record_bytes` (12288), `tag_lessons` (12), `tag_lessons_bytes` (32768) i `exceptions: [{path, bytes, reason}]`. Liczby są całkowite nieujemne. `0` w `bootstrap_bytes`, `record_bytes`, `tag_lessons` albo `tag_lessons_bytes` wyłącza ten limit. Wyjątek tylko podnosi limit tego jednego rekordu: obowiązuje większa z wartości `record_bytes` i `exceptions[].bytes`. Przy `record_bytes: 0` nie ma limitu ogólnego, a limit z wyjątku działa nadal (`exceptions[].bytes: 0` to wtedy limit 0, nie wyłączenie). `path` wyjątku to ścieżka pliku względem korzenia projektu, z `/`.
- Przekroczenie to ostrzeżenie `doctor`, nie blokada. Rekord ponad `record_bytes` podziel na stan i archiwum albo dodaj wyjątek z powodem. Wyjątek bez powodu daje ostrzeżenie. Zły typ klucza daje ostrzeżenie i wartość domyślną.

## Przycinanie (`knowledge-prune`)

Krok zamknięcia, wykonywany przez `scribe` albo sesję zlecającą zgodnie z oceną.

- Kiedy: w `feature` przed pierwszą rundą pętli końcowej, razem z dokumentacją. W `bugfix` przed review, gdy krok 5 zapisał wiedzę. Przy `ceremony: demo` brak tego kroku to dług w „Wyniku”.
- Zakres: rekordy zapisane w przebiegu oraz rekordy zwrócone przez `route` dla plików i tematów przebiegu.
- Działania: nowa decyzja zmienia status starej w tym samym commicie; wpisy końcowe (zastąpione, zamknięte, wycofane) idą do `docs/archive/<rodzaj>/`; rekord ponad budżet z zakresu dostaje podział na stan i archiwum albo wpis o długu.
- Bezpieczeństwo: reguł bezpieczeństwa i decyzji właściciela nie przenosisz bez jego zgody. Wątpliwość to pytanie, nie samodzielna decyzja.
- Dowód: w „Wyniku” rozmiar `route` dla plików przebiegu z początku przebiegu i po przycinaniu, wpisany przy zamknięciu.

## Statusy wpisów dziennika

Rekord z `journal: true` (np. dziennik pytań) używa jednej zamkniętej listy statusów:
`aktywne | zastąpione:<id> | zamknięte | wycofane | otwarte` albo `active | superseded:<id> | closed | withdrawn | open`.
Statusy końcowe: zastąpione, zamknięte, wycofane (`superseded`, `closed`, `withdrawn`). Wpisy końcowe przenosisz do archiwum.
Następca po `zastąpione:` (`superseded:`) musi być w tym samym pliku: identyfikator z cyfrą albo id kotwicy; inne słowo po dwukropku to brak następcy.

`doctor` czyta cztery formaty wpisu:

1. nagłówek `## <id> …` albo `### <id> …` (identyfikator zawiera cyfrę) z linią `Status: <wartość>` pod nim;
2. kotwica `<a id="<id>"></a>` na początku linii, z linią `Status: <wartość>` pod nią;
3. wiersz tabeli z kolumną o nazwie zaczynającej się od `Status` (nie pierwszą); identyfikator w pierwszej kolumnie;
4. linia listy `- <id> — <opis> — <wartość> …` bez wcięcia; wartość to ostatni człon po ` — `, który nie jest samym odsyłaczem. Data (`2026-01-31`) nie jest identyfikatorem listy.

**Identyfikator w nagłówku, tabeli i liście musi zawierać cyfrę** (`Q1`, `ADR-3`); bez niej wpis nie jest czytany. Id kotwicy jest dowolne.
Każdy wpis ma własny identyfikator: powtórzony w tym samym pliku i tym samym formacie (bez wielkości liter, np. ten sam numer nadany na dwóch gałęziach) `doctor` zgłasza ostrzeżeniem `duplicate_id`. Tabela-indeks nad sekcjami z tymi samymi identyfikatorami nie jest duplikatem.
Statusem jest pierwsze słowo wartości; treść przekreślona się nie liczy, gdy coś poza nią zostaje (`~~aktywne~~ zamknięte` to `zamknięte`). Bloki kodu (także wcięte 4 spacjami po pustej linii), komentarze HTML i frontmatter nie są wpisami.
