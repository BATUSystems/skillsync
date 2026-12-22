# Plan: wymagana zawartość i zatwierdzenie

Czytaj przy pisaniu planu `docs/plans/RRRR-MM-DD-<slug>.md`.

Nagłówek planu ma linię `Przebieg: <run-id>` z identyfikatorem użytym w `checkpoint`; hook i `doctor` sprawdzają po niej zamknięcie.
Linię `Zamknięcie: final <data UTC> <sha, 40 hex>` (alias `Closure:`) dopisuje pod nią `skillsync checkpoint --final` (nie pisz jej ręcznie). Plan `done` z poprawną linią w nagłówku
(poza blokami kodu) jest zamknięty w każdym checkoucie, także bez lokalnego `.skillsync/runs`. Przy ponownym otwarciu planu (`done` → `in_progress`) usuń tę linię;
kolejne `--final` zapisze ją od nowa. Cudzego przebiegu nie domykaj własnym `--final`: poproś właściciela albo zarchiwizuj plan.
Opcjonalna linia `Oddanie: <gałąź>` zapisuje odpowiedź użytkownika, dokąd „CP” oddaje pracę w trybie `direct` (rdzeń AGENTS); bez niej
„CP” wypycha tylko gałąź roboczą. Wartość to sama nazwa gałęzi (poprawna według `git check-ref-format --branch`); inny tekst (zastępczy, z dopiskiem) jest ignorowany, więc nie wpisuj tekstu zastępczego, tylko pomiń linię albo zapytaj.
Linia `Katalog: worktree <nazwa-katalogu>` albo `Katalog: główny` zapisuje wybór katalogu roboczego z „GO plan” (nazwa, nie ścieżka bezwzględna; brak linii = worktree);
pytanie, warunki i wznowienie: [workdir](workdir.md).
Linia `Ceremonia: demo` (opcjonalna przy `full`) zapisuje wartość `workflow.ceremony` z `skillsync route`; rozbieżność z `route` przy „GO implement”
to pytanie do użytkownika ([ceremonia demo](ceremony-demo.md)).
Przy `specs.tracked: false` plan jest lokalny (ignorowany przez git): jego trwałość daje migawka, a odbiór zamyka wpis zgody z `planState: done` (pole zgody, nie historia gita; [spec-store](spec-store.md)).

Plan dużej zmiany ma w nagłówku linię `Spec: <docs/specs/RRRR-MM-DD-slug.md>` (jak `Przebieg:`, osobny wiersz, sama ścieżka),
a od „GO plan” `Spec-sha: <git hash-object speca>` (plan-szkic, [plan-large](plan-large.md) §5). Liczy się tylko linia `Spec:` z nagłówka (przed pierwszym `## `): `status`, `readiness`
i `spec snapshot` pomijają linie `Spec:` niżej, np. podsumowanie review w „Wyniku”. Plan przy specu nie powtarza jego treści:
ma dosłowne nagłówki `Cel` (z odnośnikiem do speca), `Kryteria akceptacji (mapowanie)` (tabela kryterium speca → kroki → dowód; kryteria
i mapa wymagań FRD są w specu), `TESTY` (komendy), `Dokumentacja i wiedza` oraz kroki, zasoby, wersję, Wynik (nad Progress) i Progress. Przy FRD plan
zapisuje sha pliku FRD i założenia z `LUKI` ([frd-intake](frd-intake.md)). Statusy, sha i wznowienie speca: [spec](spec.md).

**Streszczenie dla człowieka.** Plan zaczyna się sekcją `## Streszczenie dla człowieka` (nagłówek dosłowny, zaraz po liniach metadanych),
do jednego ekranu: do 40 linii i do 4000 znaków (tyle pokazuje Kokpit; dłuższy tekst jest przycinany znakiem `…`). Cztery bloki:
**Co zmieniamy**, **Czego nie robimy**, **Ryzyka**, **Decyzje do podjęcia** (każda z rekomendacją). Nie powtarzaj w niej treści planu.
`skillsync readiness --plan` i `skillsync doctor` ostrzegają (warning, bez blokady), gdy plan `draft` albo `approved` nie ma tej sekcji
lub jest pusta; plany `in_progress`, `done` i `archived` bez niej są poprawne. `skillsync status` podaje sekcję w `plans[].summary`.

**Źródło decyzji i zgód.** Decyzję albo zgodę (także na zmianę asercji testu) podjętą przez sesję działającą z delegacji właściciela zapisuj jako „z delegacji właściciela (<kto>, <zakres>)”, nie jako decyzję właściciela wprost; „właściciel” bez dopisku tylko z jego własnej linii w sesji albo z pliku zgód. Dotyczy planu, dziennika decyzji i raportów.

Plan ze statusem `draft` zawiera: cel, kryteria akceptacji (przy specu: mapowanie), kroki z rolą, plikami i ryzykiem kroku, zależności,
instrukcje/skille do odczytu, TESTY, zasoby, ryzyka, **Dokumentacja i wiedza**, **Wersja i changelog**
(propozycja wersji; pytanie do właściciela) oraz otwarte pytania. Przy linii `Spec:` zakres, kontrakty, migracja i ryzyka są w specu, a ścieżka jest względna do katalogu projektu. Sekcja wiedzy wskazuje dokumenty
dezaktualizowane przez zmianę, spodziewaną wiedzę domenową i właściciela zapisu
([zasady](../../workflow/references/knowledge.md)); „nie dotyczy” wymaga uzasadnienia. Użyj też
rekordów `domain` zwróconych przez `route`. TESTY: komendy, cwd, środowisko, testy do dostosowania,
nowe testy i porównanie z baseline przy starych porażkach ([szczegóły](tests-baseline.md)).

Sekcja **Terminologia domenowa** zawiera potwierdzone terminy do dodania/aktualizacji,
kandydatów z hipotezą znaczenia i źródłem/pytaniem do wyjaśnienia albo uzasadniony brak nowych
terminów. Przed interpretacją zadania przeczytaj rekordy `load: bootstrap`; do glosariusza
trafiają tylko definicje potwierdzone ze źródłem ([zasady](../../workflow/references/knowledge.md)).

Wersja: propozycja i pytanie w akcie II, odpowiedź najpóźniej przy „GO implement”; numer trafia do diffu przed rundą 1 pętli końcowej
`kod` ([pętla](review-loop.md)).

Statusy szkicu w akcie II: `draft` (plan w pisaniu albo w pętli `plan`), `draft (czeka na GO implement)` (pętla zakończona, `readiness`
zrobione), `draft (czeka na spec)` (zmiana merytoryczna speca w akcie II; „GO plan” zdejmuje sufiks). Po „GO implement” przeczytaj ponownie ewentualne zmiany
użytkownika, porównaj `Spec-sha` i ustaw `approved`, potem `in_progress`. Plan zatwierdzony przez `skillsync plan approve` albo
przyciskiem (zmienia tylko plan): wznowienie według tabeli w [spec](spec.md), np. przy specu `draft` STOP i pytanie.
Plany sprzed tych zasad, także duże, pozostają poprawne bez speca: bez migracji, wznowienie jak dotąd.
Statusy: `draft`, `approved`, `in_progress`, `done`, `archived`; blokadę zapisz w nawiasie po wartości (`in_progress (blocked — powód)`), nie jako status. `skillsync plan archive|unarchive <projekt> <plik>` przełącza `done` ↔ `archived`. `skillsync plan abandon <projekt> <plik>` archiwizuje porzucony plan `approved` (żadnego `[x]`, brak lokalnego przebiegu, plik niezmieniany ponad 14 dni według gita) i dopisuje `Porzucony: <data>`; `unarchive` takiego planu wraca do `approved`. To decyzja człowieka: agent jej nie podejmuje sam.

Narzędzie mierzące z przeglądarki (zrzuty, piksele, DOM, audyt strony): przed zatwierdzeniem trzeba odpowiedzieć, **czy wynik może
powstać bez dowodu** (przy specu w specu przed „GO plan”, zawsze w planie przed „GO implement”, także bez speca): element bez żadnego rekordu albo wyniku (cichy brak), stan strony w chwili pomiaru (fokus, blur, animacja, przewinięcie,
zasłonięcie, kształt) i zwolnienie albo PASS na domysł. Dla każdego takiego przypadku plan wskazuje, jaki dowód powstanie albo że wynikiem jest „niezweryfikowane”, oraz test,
który to pokaże w prawdziwej przeglądarce lub na atrapie strony.

Dla kontraktów/API/danych/wysokiego ryzyka przed zapisem kodu użyj `pre-implement`: odczytaj
rzeczywistych konsumentów i zapisz sekcje Kontrakty, Migracja, Ryzyka: w specu, gdy istnieje (akt I, przed pętlą `spec`), inaczej w planie; TESTY zawsze w planie.
`skillsync readiness <projekt> --plan <plik> --risk high --files <ścieżki>` kontroluje strukturę;
poprawność merytoryczną ocenia orkiestrator/reviewer; przy specu `readiness` idzie w akcie II, przed „GO implement”. Plan `direct`
przy ryzyku planu high albo na prośbę właściciela przechodzi [pętlę przeglądu](review-loop.md) w profilu `plan`; pozostałe plany mogą dostać jedną rundę.

## Testy przeciwne

Gdy zmiana odwraca albo zawęża zastane zachowanie (także przy ryzyku `low` i bez bramki `pre-implement`), zlecenie `explore` obejmuje
zastane testy (także wspólne, spoza modułu) i konsumentów, które twierdzą coś przeciwnego, jako plik:linia; wynik trafia do speca
albo planu przed „GO plan”, a testy punktowe kroku obejmują te pliki i cały moduł zmienianej funkcji.

## Wzór planu i reguły formatu

`skillsync plan new <projekt> <slug> [--spec <plik>]` zakłada `docs/plans/RRRR-MM-DD-<slug>.md` z tego wzoru w języku projektu (przy `--spec` z nagłówkami planu przy specu, jak wyżej).
Miejsca `<…>` wypełnij; nie zostawiaj ich w planie, bo tekst zastępczy nie jest treścią. Pełny wzór planu `draft`:

```markdown
# Plan: <tytuł>

Status: draft
Data: <RRRR-MM-DD>
Przebieg: <RRRR-MM-DD-slug>

## Streszczenie dla człowieka

**Co zmieniamy.** <opis zmiany>

**Czego nie robimy.** <poza zakresem>

**Ryzyka.** <najważniejsze ryzyka>

**Decyzje do podjęcia.** <decyzje z rekomendacją albo „brak”>

## Cel

<cel zmiany>

## Kryteria akceptacji

| Kryterium | Krok | Dowód |
|---|---|---|
| <K1: obserwowalne zachowanie> | <id kroku> | <test albo kontrola> |

## Zakres kroków

| Id | Krok | Rola | Exec | Ryzyko kroku | Pliki |
|---|---|---|---|---|---|
| P1 | <tytuł kroku> | <rola> | <inline, dispatch albo group:id> | <low, medium albo high> | <pliki> |

- <zależności i kolejność kroków>
- <instrukcje i skille do odczytu>

## Kontrakty

<kontrakty API i danych oraz ich konsumenci albo „nie dotyczy” z uzasadnieniem>

## Migracja

<migracja i odwrócenie zmian albo „nie dotyczy” z uzasadnieniem>

## TESTY

- <komendy testów, cwd i środowisko>
- <testy nowe i do dostosowania, porównanie z baseline>

## Zasoby

<bazy, porty i katalogi oraz ich właściciele>

## Ryzyka

<ryzyka, ich waga i sposób łagodzenia>

## Dokumentacja i wiedza

<dokumenty do aktualizacji (także dokumenty stanu bieżącego, np. `docs/architecture.md`, gdy opisują obszar zmiany: aktualizacja albo uzasadnione „bez zmian”), wiedza domenowa i właściciel zapisu>

## Terminologia domenowa

<terminy do dodania albo uzasadniony brak>

## Wersja i changelog

<propozycja wersji, pytanie do właściciela i wpis do changeloga>

## Pytania otwarte

<pytania albo „brak”>

## Progress
Pole puste (`- [ ]`) = do zrobienia, zaznaczone (`- [x]`) = zrobione; po kroku dopisz jego sha po ` — `. Sekcję `## Wynik` dodaj przy zamknięciu przebiegu nad tą sekcją.

- [ ] P1 <tytuł kroku>
```

Wzór nie ma linii `Spec:`, `Spec-sha:`, `Katalog:`, `Oddanie:`, `Ryzyko planu:` i `Prototyp:`; dopisz te, które dotyczą planu (opisane wyżej). Sekcję `## Wynik` dodaj przy zamknięciu przebiegu **nad** `## Progress`.

Reguły formatu (`skillsync plan check <projekt> <plik>` zgłasza wszystkie naruszenia naraz: kod reguły, linię i sposób poprawy; nagłówki i tabele liczą się poza blokami kodu):

| Reguła | Wymaganie |
|---|---|
| F1 status | w nagłówku planu (przed pierwszym `## `) linia `Status:` ze słowem `draft`, `approved`, `in_progress`, `done` albo `archived` (dopisek w nawiasie dozwolony; `in progress` i `in-progress` to naruszenie) |
| F2 przebieg | w nagłówku linia `Przebieg:` (`Run:`) z poprawnym identyfikatorem |
| F3 tabela kroków | tabela z kolumnami `Id` i `Krok` (`Step`, `Faza`, `Phase`) z co najmniej jednym wypełnionym wierszem, bez powtórzonych id i bez stanu `[ ]`/`[x]` |
| F4 postęp | dokładnie jeden nagłówek `## Progress`, bez nagłówka poziomu 2 po nim, z krokami `- [ ] <id> <tytuł>`, które czyta Kokpit |
| F5 testy | niepusta sekcja `## TESTY` (`## TESTS`) |
| F6 wersja | niepusta sekcja `## Wersja i changelog` (`## Version and changelog`) |

**Blokada „GO implement”.** `skillsync plan approve`, przycisk Kokpitu, `skillsync approvals record` ze słowem „GO implement” i `skillsync readiness --plan` (plik z `docs/plans`)
odmawiają planowi `draft`, który łamie F1–F6 (BLOCKED, kod `plan_format`, pełna lista naruszeń); `skillsync doctor` tylko ostrzega. Plany `approved` i dalsze nie są sprawdzane; wyłącznika nie ma.
Streszczenie dla człowieka i pozostałe wymagania tego pliku zostają ostrzeżeniami, bez blokady.

**Bramka przed „GO implement”.** Przed pytaniem o „GO implement” uruchom `skillsync plan check` na planie i popraw każde naruszenie, aż wynik to PASS (potem `readiness` i pytanie o wersję).
Po słowie „GO implement” wpisanym w sesji status planu zmienia wyłącznie `skillsync plan approve`: nie edytuj statusu ręcznie, bo ręczna zmiana omija bramkę formatu.
Gdy `plan approve` odmówi (`BLOCKED`, `plan_format`): odmowa to STOP; popraw plan według listy naruszeń i zapytaj o zgodę ponownie.

## Kroki, Exec i Progress

Krok planu to faza: spójny kawałek, który kończy się działającą aplikacją, zielonym szczeblem testów i commitem (zwykle 5–8 na
plan, np. model i migracja; reguły i silnik; API; UI; testy integracyjne i e2e; domknięcie). Kilkanaście drobnych kroków mnoży
przekazania między rolami (implementer → test-writer → review → verifier → commit) i to one, nie zakres, wydłużają przebieg.
Krok ma stały id i wiersz w tabeli o kolumnach `Id | Krok | Rola | Exec | Ryzyko kroku | Pliki`:

| Id | Krok | Rola | Exec | Ryzyko kroku | Pliki |
|---|---|---|---|---|---|

Tabela kroków opisuje rolę, pliki i ryzyko; nie nosi stanu (`[ ]`/`[x]`, sha) i nie nazywa się `Progress`. Stan prowadzi wyłącznie `## Progress` na końcu planu: inaczej Kokpit nie widzi kroków, a stan w dwóch miejscach się rozjeżdża.

Faza z FE i BE zaczyna od kroku kontraktu (DTO, endpointy, migawka kontraktu w commicie); potem FE i BE idą równolegle na tym samym
kontrakcie, bez tury „dopasowania”. Test-writer pracuje równolegle z review R1 fazy (jego testy sprawdza runda 2 albo, w pętli jednorundowej, świeży `verifier` przed odhaczeniem kroku sprawdza testy test-writera względem kryteriów kroku (czy je pokrywają i czy potrafią paść), a dowód (raport weryfikatora) trafia do rekordu checkpointu kroku), ale tylko
w fazach, które mają test-writera w planie. Szacunek kalibruj na ok. 75–105 min pracy na zdolność z pełną pętlą review (przybliżenie: mała próba czasów checkpointów z 2026-11-26 go nie obala i nie potwierdza dokładniej; do ponownej kalibracji z `estimates[]` po zebraniu co najmniej 10 serii szacunków z co najmniej dwóch wydań); spec
z co najmniej 8 zdolnościami to dwa plany ([plan-large](plan-large.md)).

Ryzyko kroku to `low`, `medium` albo `high`. Ryzyko `high` dostaje krok dotykający kontraktu, danych, uprawnień lub migracji i ma zaraz po sobie własną [pętlę przeglądu](review-loop.md) w profilu `kod`. Najwyższe ryzyko kroków to ryzyko planu: przekaż je do `readiness --risk` i ono wyznacza zakres diffu końcowej pętli. Bez kolumny ryzyka plan bierze ryzyko z sekcji `Ryzyka`, a gdy jej brak, zadaj pytanie.

Krok dopisany po „GO implement” (decyzja w trakcie przebiegu, rozszerzenie zakresu z [feature](../SKILL.md)) dostaje wiersz w tabeli kroków z ryzykiem kroku, zanim powstanie kod.
Przy ryzyku `high` (także zmiana współbieżności lub kolejności zapisów) przed kodem przechodzi bramkę `pre-implement` tego kroku (`pre-implement-<krok>.md`), a po kodzie własną pętlę `kod`.

`Exec` ustalaj raz, przy planowaniu: `inline` (sesja główna), `dispatch[:tier]` (osobny podumysł na każdy krok), `group:<id>[:tier]` (jeden podumysł na serię kroków). Brak wartości znaczy `inline`. `tier` to klasa modelu: `cheap` dla kroku w pełni wyspecyfikowanego, `standard`, `capable` dla kroku trudnego; klasę na model tłumaczy adapter hosta, a modelu, którego dostępności nie potwierdzono, nie deklaruj.
Kroki zmieniające ten sam plik planuj jako `inline` albo jedną `group:<id>`, nie osobne `dispatch`. Gdy w trakcie wykonania zmieniasz `Exec` (np. `dispatch` na `inline`), przed kodem kroku popraw wiersz tabeli i dopisz powód; niezależne review zostaje.

Sekcja `## Progress` jest obowiązkowa, parsowana przez narzędzia i stoi na końcu planu (po niej nie ma nagłówków poziomu 2, więc `## Wynik` stoi nad nią); jej wzór:
```markdown
## Progress
Pole puste (`- [ ]`) = do zrobienia, zaznaczone (`- [x]`) = zrobione; po wylądowaniu kroku dopisz jego sha po ` — `, a id ani tytułów nie zmieniaj.
PR: #123 (link: https://example.com/pr/123)

### Faza 1: Przykład
- [x] F1.1 Kod BE ‖ FE (implementer) — moduł 631/631
- [x] F1.2 Szczebel testów i commit kodu — 1a2b3c4
- [ ] F1.3 Testy integracyjne (test-writer) i commit
- [ ] F1.4 Review i poprawki
- [ ] F1.5 `--fast` końca fazy i checkpoint fazy
```
- Faza jest jednostką review i commitów, a **podkrok fazy jednostką raportowania**: każda faza ma podkroki `Fn.1…Fn.k`
  (typowo: kod BE ‖ FE, szczebel testów i commit kodu, testy integracyjne i commit, review i poprawki, `--fast` końca
  fazy i checkpoint), odhaczane z sha albo wynikiem; raport postępu po każdym podkroku albo co 30 minut, co nastąpi
  pierwsze (jedna linia na podkrok: podkrok, wynik albo sha, czas). Starsze plany z krokami bez kropki (`S1`, `S2a`, `K1`) są poprawne.
- Kroki to pozycje `- [ ]` / `- [x]` z id i tytułem; krok odhacz dopiero po sprawdzeniu dowodów (checkpoint, wynik polecenia), nigdy na samej deklaracji podumysłu.
- **Kroki aktów.** Pozycję opisującą akt I albo II potoku (spec, plan) zapisuj z id z cyfrą, jak w gramatyce Kokpitu: `- [x] F0.1 akt I: spec`, `- [x] F0.1 akt II: plan`. Tylko `akt I`, `akt II` (także `A-I`, `A-II`) są krokami aktów; `akt III` i reszta to praca realizacji. Plan `approved`, którego `Progress` ma komplet `[x]` wyłącznie z takich kroków, czeka na „GO implement” i nie jest zgłaszany do zamknięcia; z co najmniej jednym krokiem spoza aktów jest zgłaszany (`needsHuman: closure`).
- Pozycja `Progress` to jedna rzecz: review i kontrole po buildzie nie idą w jednej pozycji z commitem ani ze sobą (szczebel testów z commitem kodu jak we wzorze to jedna pozycja); inaczej jej stan nie mówi, co jest zrobione.
- Dokumentację planuj po ostatnim kroku kodu, a jej dowody (zgodność z kodem, przykłady, liczby) zbieraj na stanie końcowym: dokumentacja napisana przed wdrożeniem rozjeżdża się z kodem.
- Krok interfejsu z kryterium układu (szerokość ekranu, zawijanie, rozłączność elementów) ma w TESTY pomiar w prawdziwej przeglądarce przed review tego kroku: na danych skrajnych (długie nazwy ze spacjami i bez, pełne listy, tryb tylko do odczytu), obejmujący stronę i kontenery nadrzędne, nie tylko badany element. Testy bez silnika układu (np. jsdom) tego nie dowodzą; brak narzędzia to `NOT_RUN`.
- Odhaczenie i linia postępu nadążają za commitami: krok, który ma dowody i commit, odhaczasz od razu (`[x]` z sha), także gdy inne podumysły tej samej fazy dalej pracują; nie odkładaj odhaczania do końca fazy. Kokpit i `skillsync status` czytają `Progress`, więc zaniżony postęp wprowadza człowieka w błąd.
- Ostatni krok `Progress` to zamknięcie przebiegu (rola: orkiestrator): „Wynik”, `retro-quality`, checkpoint `--final`,
  `Status: done` planu i `implemented` speca. Bez niego plan po ostatnim `[x]` zostaje `in_progress` (albo `approved`) i `skillsync status`
  zgłasza `needsHuman: closure`. Linia `Zamknięcie:` z `--final` trafia do tego samego commita co `Status: done`. Przy `ceremony: demo` `retro-quality` jest odroczone do podsekcji „Dług (ceremony: demo)” w „Wyniku” ([ceremonia demo](ceremony-demo.md)).
- **Krok „Odbiór”** (rola: orkiestrator; plan z nim jest opcjonalny, plany bez niego działają jak dotąd) stoi przed krokami zamknięcia przebiegu
  i kończy się, gdy człowiek dostał materiał do odbioru: **listę kontrolną** (jedna linia na kryterium speca: co sprawdzić ręcznie albo gdzie jest
  dowód automatyczny i jak go zobaczyć) oraz tabelę pokrycia „kryterium → test(y) → wynik” (wzór w „Wyniku”). Agent zaznacza go `[x]` po
  przekazaniu materiału; to przygotowanie, nie zgoda. **Odbiorem jest końcowe słowo zgody trybu dostarczania**, to samo, które już dziś kończy
  przebieg: `READY` w trybie `pr`, `CP` w trybie `direct` (żadnego nowego słowa, przycisku ani rodzaju zgody). Po zamknięciu przebiegu (`done`) plan z
  krokiem „Odbiór” i aktywnym przebiegiem (istnieje `.skillsync/runs/<run-id>/`) ma `needsHuman: acceptance` do czasu wpisu tego słowa w `.skillsync/runs/<run-id>/approvals.jsonl` (z sha commitu, w którym plan jest już `done`)
  (przycisk Kokpitu albo `skillsync approvals record` po słowie wpisanym przez użytkownika w sesji); kolejne commity nie zapalają zamkniętego planu od nowa, a
  zaznaczenie kroku ani linia w planie niczego nie gaszą. `closure` i `acceptance` nie występują naraz: najpierw zamknięcie (`in_progress` albo `approved` z ukończoną pracą, wszystkie `[x]`),
  potem `acceptance` (`done`). Uwagi z odbioru wracają jako nowe kroki planu, nie jako zgoda.
- Fazy to nagłówki poziomu 3 lub niższego; nagłówek poziomu 2 zamyka sekcję `Progress`.
- Linia `PR: #<n> (link: <url>)` zaczyna wiersz (nie jest punktem listy ani cytatem) i stoi pod `## Progress`; opcjonalna `Ticket: <KEY> (link: <url>)` ma klucz Jira, np. `ABC-123`; plan z pliku backlogu ma zamiast niej `Backlog: <KEY> (file: <ścieżka>)` ([ticket-intake](ticket-intake.md)).
- Plan `draft` musi mieć `## Progress` najpóźniej do chwili „GO implement” (reguła F4); starsze plany `approved` i dalsze bez `Progress` są poprawne i nie wymagają migracji; opcjonalny przebieg do PR-a opisuje [pr-run](../../pr-run/SKILL.md).

## Wynik: wzór

Sekcja `## Wynik` powstaje przy zamknięciu przebiegu, stoi nad `## Progress` (nagłówek poziomu 2 po `## Progress` to naruszenie F4) i ma stałe podsekcje (kolejność jak niżej; „brak” zapisz wprost):

```markdown
## Wynik
### Zmiany i dowody
### Uwagi z review
| Uwaga (tytuł) | Waga | Co zrobiono |
|---|---|---|
| Przykład uwagi | major | naniesiono (commit 1a2b3c4) |
### Pokrycie kryteriów
| Kryterium | Test(y) | Wynik |
|---|---|---|
| K1 | tests/test_x.py::test_a | PASS |
| K2 | bez testu: ręczny odbiór (uzasadnienie) | — |
### Stare porażki i ograniczenia
### Zdobyta wiedza
```

- **Uwagi z review:** wszystkie uwagi wagi `blocker` i `major` oraz każda uwaga, która zmieniła ekran, spec, plan albo kod, **z tytułem,
  wagą i tym, co zrobiono** (naniesiono, odrzucono z powodem, odłożono), także gdy uwaga została naniesiona (naniesiona nie znika w liczbie);
  uwagi `minor` tylko liczbą; liczba rund według [pętli przeglądu](review-loop.md).
- **Pokrycie kryteriów:** tabela „kryterium → test(y) → wynik”, źródło: kolumna „dowód” mapowania kryteriów planu. Brak testu jest
  widoczny jako „bez testu” z uzasadnieniem, nie ukryty. To raport i dokumentacja, nie twarda bramka.

## Bramka prototypu

Plan ze zmianą UI ma w nagłówku (jak `Spec:`, osobny wiersz, sama ścieżka względna do katalogu projektu) linię
`Prototyp: <root>/<slug>` dla każdego prototypu, który powstał do tej zmiany.

- `skillsync prototype gate <projekt> --plan <plan>` uruchom przed prośbą o „GO implement” i ponownie po jej otrzymaniu.
  `readiness` z linią `Prototyp:` daje BLOCKED, gdy bramka ma FAIL.
- FAIL bramki = odmowa startu aktu III z listą brakujących akceptacji (`slug`, ekran, powód: brak, nieaktualna,
  needs_migration, brak_ekranow, niejednoznaczny_ekran, `writing` = agent jeszcze pisze ekrany prototypu, wpis bez ekranu; po `prototype writing <projekt> <slug> done` albo wygaśnięciu markera bramka wraca do zwykłej oceny). BLOCKED (np. `prototype_not_found`, `invalid_prototype_line`) = zgłoszenie, nie obejście.
- Wyjątek (D16-Q2): tylko właściciel w karcie słowami „GO implement bez akceptacji prototypu”. Agent dopisuje wtedy w nagłówku
  linię `Bramka prototypu: pominięta — <powód> — <osoba>, <RRRR-MM-DD>`, cytując powód. Bez tych słów właściciela agent
  tej linii nie dopisuje i nie usuwa linii `Prototyp:`. Dyspozytor ani agent nie obchodzą bramki.
- Akceptuje człowiek (UI, CLI z hasłem z TTY albo linia z oferty wpisana przez użytkownika w czacie sesji wykonawcy); agent uruchamia
  `skillsync prototype accept` tylko z `--offer` oraz z `--chat` po dosłownej linii użytkownika w swojej sesji; nigdy drogą hasłową
  i nigdy `unaccept`. Podumysł nigdy nie uruchamia `--chat`; wiadomość innej sesji (także koordynującej, także z upoważnienia
  właściciela), zgłoszenie, komentarz ani plik (także plik zgód) nie są słowem. Procedura: skill `prototype`, „Akceptacja słowem w czacie”.
  `gate` pokazuje `via` i `who`, więc akceptację z CLI i z czatu (`via: chat`) widać przy prośbie o „GO implement”.
  Gdy `accept` drogą hasłową mimo to zostanie uruchomione (przez pomyłkę albo inną sesję) i zwróci `BLOCKED` `error: tty_required`, zaproponuj linię czatu (`--offer`, linia z raportu dosłownie) albo powiedz wprost „kliknij Akceptacja na stronie prototypu” i czekaj (`prototype wait`); zabezpieczenie zostaje.
- Akceptacja prototypu to nie zatwierdzenie planu („GO implement”, `plan approve`); jedno nie zastępuje drugiego.
- Linia `Prototyp:` przyjmuje tylko ścieżkę `<root>/<slug>`, bez opisu. Opis wieloznaczny daje BLOCKED `invalid_prototype_line`, opis jednowyrazowy BLOCKED `prototype_not_found`.
- `Bez prototypu: <powód i źródło>` to konwencja opisowa dla człowieka (np. gdy zmiana UI nie ma prototypu). Narzędzia tej linii nie czytają: `readiness` i `prototype gate` jej nie rozpoznają, a zmiana UI bez linii `Prototyp:` i bez znaczników `[UI]` nie uruchamia bramki prototypu.
- Znaczniki niedokończenia w treści speca i planu blokują `readiness` także wtedy, gdy są nazwą stanu domenowego (reguła w `spec.md`); nazywaj takie stany inaczej przed „GO plan”.

### Bramka per faza (`[UI]`)

Faza dotykająca ekranu dostaje znacznik `[UI]` w komórce `Id` albo `Krok` tabeli kroków (np. `F2 [UI]`). Plan z fazami `[UI]` ma bramkę
per faza: faza `[UI]` wymaga akceptacji prototypu przed startem, a fazy bez znacznika startują po „GO implement”.
Przed startem fazy `[UI]` uruchom `skillsync prototype gate <projekt> --plan <plan> --phase <Fn>`; FAIL albo BLOCKED = faza nie startuje.
Brak JSON-a przy kodzie wyjścia 2 (starszy `skillsync` bez `--phase`) = BLOCKED.
Znacznik jest rozpoznawany dosłownie: `[UI]` w środku komórki `Krok`, w apostrofach albo poza tabelą kroków nie liczy się, a zdublowane id fazy wyłączają fazy planu (plan wraca do bramki całego planu); pisz znacznik na początku albo końcu komórki `Krok` albo w komórce `Id`.
Faza `[UI]` wymaga linii `Prototyp:`; bez niej `gate` i `readiness` dają BLOCKED `ui_phase_without_prototype` (chyba że jest obejście właściciela).
Plan z linią `Prototyp:` bez żadnej fazy `[UI]` działa jak dotąd: cały plan za bramką.
Przy planie z fazami `[UI]` FAIL bramki całego planu nie blokuje faz bez znacznika ani `readiness`; o starcie fazy decyduje `prototype gate --phase <Fn>`.
Prośba o „GO implement” dla planu z fazami `[UI]` wymienia jawnie fazy `[UI]` i fazy bez znacznika (pola `uiPhases` i `nonUiPhases`
z `skillsync readiness`), żeby podział zatwierdzał użytkownik.

