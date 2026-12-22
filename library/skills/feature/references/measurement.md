# Przerwanie i pomiar

Czytaj przed pierwszym checkpointem przebiegu, przy przerwaniu pracy, wznowieniu albo zapisie pomiarów.

## Raport postępu: po każdym kroku albo co 30 minut

Raport postępu to linia `- HH:MM zrobione: …; w toku: …; ryzyko: …[; czeka: …]` w `.skillsync/runs/<run-id>/checkpoints.md`
(czyta ją człowiek i Kokpit). Dopisuj ją **po każdym kroku ALBO co 30 minut, co nastąpi pierwsze**. Agent nie ma
zegara: przy każdym powrocie podumysła i przed każdą długą operacją sprawdź godzinę (`date +%H:%M`) i, gdy od ostatniej
linii minęło 30 minut, dopisz linię `w toku: …` nawet bez zakończonego kroku. Długa praca jednego podumysła nie zwalnia
z raportu: Kokpit po ok. 35 minutach ciszy przy planie `in_progress` pokazuje „brak raportu od N min”.
Raport „jedna linia na podkrok”: po każdym podkroku `Fn.k` dopisz jedną linię (podkrok, wynik albo sha, czas), albo co 30 minut,
co nastąpi pierwsze. Ta linia wypełnia istniejący format `- HH:MM zrobione: …` (podkrok i wynik albo sha w `zrobione`), a nie zastępuje go.
Raport nie zastępuje rekordu `skillsync checkpoint` (niżej) ani odwrotnie.

Przy rekordzie kroku linię dopisz tym samym poleceniem: `skillsync checkpoint … --note "zrobione: F1.2 (<sha>); w toku: F1.3; eta: <następna operacja> do HH:MM"`
(albo `eta: -`): po `PASS` kroku z `w toku:` stare `eta:` nie przechodzi, więc szacunek następnego kroku istnieje tylko wtedy, gdy poda go nota
(godzinę i format daje narzędzie; `zrobione:` z sha podajesz sam). `w toku:`, `czeka:`, `eta:` i `trwa:` przechodzą z ostatniej
linii, gdy nota nie ma własnych (wyjątek: `eta:`, gdy zaliczony krok, `PASS`, był w poprzednim `w toku:`), więc ich koniec zapisz jawnie: `czeka: -`, `eta: -`, `trwa: -`. Linie bez rekordu (co 30 minut,
`eta:` przed operacją) dopisujesz do pliku sam; nie zapisuj rekordu tylko po to, żeby dopisać linię.

## Składnia segmentów raportu

- Segmenty rozdziela `;`, ale `;` wewnątrz nawiasów `()`, `[]`, `{}` nie kończy segmentu (opis kroku w nawiasie może go zawierać).
  Niezbalansowany nawias zawsze domykaj; w razie błędu linia dzieli się po każdym `;`, id po takim `;` może zginąć z odczytu, a Kokpit
  zawsze pokazuje ostrzeżenie o niezamkniętym nawiasie (`unbalanced-bracket`).
- **Każdy element** list `w toku: …` i `zrobione: …` zaczyna się od id kroku (`F1.2`), elementy rozdziela przecinek, opis idzie w nawiasie:
  `w toku: F1.1 (kontrakty; testy), F1.2`. Id łączą w jednym elemencie `/`, `+`, `&`, `‖`, `||`, „i”, „oraz”. Rola przed id
  (`implementer: F1.1`) i drugie id w środku opisu są pomijane; Kokpit pokaże wtedy ostrzeżenie o pominiętych fragmentach.
  Rundy zapisuj jako `(R1)` albo `runda 1`, a skróty O/K/S tylko w nawiasach (`F1.2 (K2)`): goły `review R1` to element bez id, a `K2` na początku nie jest krokiem planu.
  Id kroku to 1-3 wielkie litery, opcjonalny `-` i cyfry (`FT1` albo `FT-1`, nie `FT.1`); o zapisach, których parser nie rozpozna, ostrzegają `plan-fresh`, `doctor` i `readiness`.
- `trwa: <etap>[, <etap>]` mówi, który etap trwa teraz (np. `spec_review`, `prototyp`, `plan`); strona czyta tylko najnowszą linię, więc
  powtarzaj segment w każdej linii, dopóki etap trwa, i pomiń go w pierwszej linii po jego końcu (przy `--note`: `-`). `czeka:` w tej samej linii wygrywa.
- `czeka: <co> (kto: <rola>[ <login>])` nazywa adresata (`akceptujący`, `programista`, `ekspert`, `komentujący`, `agent`, `odbiór`);
  strona pisze „Czeka na: <rola>”. Bez sufiksu rolę wybiera źródło pozycji.

## Szacunek przed długą operacją: `eta:`

Szacunki liczą się tylko w pliku z pierwszą linią `RUN=<wynik date -Iseconds>` (przed pierwszą linią raportu).

Przed startem długiej operacji (spec, prototyp i jego iteracje, plan, każdy krok implementacji, długi bieg testów) oszacuj, ile
potrzebujesz, i dopisz linię raportu z segmentem `eta: <operacja> do HH:MM`; godzinę policz z `date +%H:%M`, nigdy z szacunku:

```
- 14:05 w toku: F1.2; eta: rysowanie 12 ekranów prototypu do 15:10
```

Kokpit pokazuje „<operacja>: koniec ok. 15:10” z odliczaniem w kafelku aktywnego aktu i przy aktywnym kroku, a po terminie „przekroczono o N min”,
więc człowiek nie musi pytać „jak idzie?”. Dopóki operacja trwa, KAŻDA linia raportu (także ta wymagana co 30 minut albo po podkroku)
powtarza `eta:` z tym samym tekstem operacji; inny tekst albo inne kroki w „w toku” to dla strony NOWA operacja (nowy szacunek, własne rozliczenie).
Gdy operacja przekroczy ETA, NIE zatrzymuj pracy: w najbliższym raporcie podaj nowy termin. Po zakończeniu operacji następna linia raportu jest bez `eta:` (przy `--note`: `-`)
(szacunek znika; `eta: -` kończy go jawnie). Szacunek z krokami (`w toku: F1.2; eta: …`) przechodzi przez linie z `czeka:`: po reakcji użytkownika pierwsza linia może
być bez `eta:` (od drugiej powtarzaj `eta:` z tym samym terminem), strona przesuwa termin o czas czekania na użytkownika (czekanie na CI, LEASE i inne zasoby zapisuj `czeka: … (kto: agent)`: wtedy nie jest
wyjęte z błędu szacunku). Szacunek bez kroków (spec, plan, review) znika z `czeka:`. Przy `zrobione:` kroku, który przekroczył szacunek o ponad 10 minut,
dopisz jedną linię rozbieżności („szacunek 40 min, było 65 min, czekanie na użytkownika 15 min”); `skillsync dashboard metrics` liczy te same serie
(`estimates[]`), a retrospektywa używa ich liczb ([retro-quality](retro-quality.md), wyzwalacz 8).
Szacunek ma być realny w obie strony, bez zapasu „na wszelki wypadek”: termin dużo za późny też jest błędem
(progi: [retro-quality](retro-quality.md), wyzwalacz 8). Gdy `estimates[]` przebiegu ma już zakończone serie podobnych
operacji, wyjdź od ich czasu rzeczywistego: po serii skończonej dużo przed terminem skróć następny podobny szacunek,
po spóźnionej go wydłuż.
Szacunek fazy, którą wykonują podumysły w tle (implementer, test-runner, reviewer), zaczynaj od ich faktycznego czasu z
`estimates[]` poprzednich przebiegów projektu, nie od stawki planu na zdolność: stawka opisuje pracę jednej sesji i jest
górną granicą, nie szacunkiem fazy. Bez takiej historii podaj szacunek krótszy niż stawka i po pierwszej zamkniętej
serii skoryguj kolejne według reguły powyżej. Termin samego biegu podumysłu podawaj w `agent-run`, nie w `eta:`.

## Długie biegi podumysłów: `agent-run` i `review-round`

Rundę review prowadź `skillsync review-round start|freeze` (zob. [pętla przeglądu](review-loop.md)); inny bieg podumysłu, który ma potrwać ponad kilka minut (implementer, test-runner), otwórz `skillsync agent-run start --run-id <id> --role <rola> --kind run [--step <krok>] [--eta HH:MM]` (drukuje `agent=a-<k>`; katalog `.skillsync/runs/<id>` musi istnieć, `mkdir -p`) i zamknij `agent-run end --run-id <id> --agent a-<k> --result <wynik>` po jego raporcie, przed checkpointem kroku; przy przekroczeniu terminu `agent-run eta --run-id <id> --agent a-<k> --eta HH:MM`. Dziennik czyta Kokpit: pokazuje rolę, rundę, start, termin i wynik, i nie zapala ciszy w trakcie biegu. Termin takiego biegu podawaj tylko tu, nie w `eta:` raportu (`eta:` zostaje dla operacji sesji głównej). Podumysł sam tych poleceń nie wywołuje.

## Checkpoint po każdym wyniku (obowiązkowe)

Rekord zapisuje orkiestrator, nie równolegle, po każdym wyniku kroku, także `FAIL`, `BLOCKED` i `NOT_RUN`:
`skillsync checkpoint <projekt> --run-id <id> --step <krok> --status <status> --evidence <plik> --next <opis> [--note <linia raportu>]`.

- `<projekt>`: katalog, w którym pracujesz; w dispatch worktree paczki.
- `--run-id`: slug planu; w dispatch `<run>.<paczka>`, a przy ponowieniu w nowym worktree `<run>.<paczka>.2`.
- `--status`: `CHANGES_REQUIRED` zapisuj jako `FAIL`; rundy `spec-review` i `plan-review` bez `--cause-key`, rundy `code-review*` z kluczem merytorycznym (kroki i wyjątek: `review-loop.md`). Zamierzona czerwień testu to `PASS` osobnego kroku z logiem czerwieni, nie porażka.
- `--evidence`: wymagany przy `PASS`; przy `FAIL` podaj log porażki. Każdy rekord ma własny plik w `.skillsync/runs/<run-id>/` (`<krok>-<próba>.log`), bez nadpisywania. Plan ani inny plik śledzony nie jest dowodem: zmieni się i trwale da `partial`.
- `--note T` przenosi z ostatniej linii `checkpoints.md` segmenty `w toku:`, `czeka:`, `eta:` i `trwa:`, których T nie ma (`eta:` nie przechodzi po `PASS` kroku z poprzedniego `w toku:`; `czeka: -` czyści czekanie, `zrobione:` podajesz sam).
- Ponowienie i domknięcie porażki idą pod **tą samą nazwą** `--step` z kolejnym `--attempt`, także gdy porażkę zamyka inna rola, np. kolejna runda `code-review` po poprawkach. Nowa nazwa kroku zostawia stary na `FAIL` i daje `incomplete`. Wyjątek: ponowne zamknięcie `final-2`, bo `final` ma już `PASS`. `retro` sprawdzaj też w trakcie przebiegu, nie dopiero przy zamknięciu.
- Przy problemie (porażka, ponowienie, niewykonanie): `--cause <opis>`, `--cause-key <stały slug>`, `--attempt <n>` (liczy próby kroku w tym przebiegu, nie `.N`); `--owner instruction|skill|hook|route|test|tool` tylko przy pewności, inaczej pomiń. `warnings` w wyniku zapisu znaczy, że tak zakończony przebieg dostanie klasę `unexplained`: od razu dopisz rekord tego kroku z przyczyną lub nowym dowodem.
- Licznik `skillsync escalate` ([claude](claude.md)) liczy problemy kroku z tych rekordów, a reguły `workflow.escalation` mogą zależeć od `--cause-key`: zapisuj każdą porażkę z kluczem. `escalate --note` dopisuje do `checkpoints.md` linię `eskalacja: <krok> próba <n> (<klucz>) -> model=… effort=…` (`-> bez zmiany`, `-> stop`), w języku projektu (`language`).
- Znane liczby, przyrost w tym rekordzie: `--denied <n>` (odrzucone akcje), `--inherited <n>` (zastane porażki).
- Zamknięcie: osobny krok `final` z logiem końcowych kontroli i `--status PASS --final`, przy ponownym zamknięciu `final-2`. Powtórzony krok to problem, a rekord po `--final` otwiera przebieg. Bez zamknięcia przebieg ma klasę `incomplete`.
- Krok, który kończy się `NOT_RUN` albo `BLOCKED`, zostaje taki: nie zamieniaj go na `PASS`. Przebieg pozostaje `incomplete`; powód podaj w „Wyniku”.
- Projekt z `workflow.backlog`: po rekordzie kroku z `--note` także `backlog progress` (niżej, „Plik postępu backlogu”).
- W `--step`, `--cause-key` ani nazwie dowodu nie wpisuj tajemnic ani treści sesji: te pola trafiają do raportu.

Zapis samych `PASS` daje fałszywe „czysto”: narzędzie nie wykryje porażki bez rekordu.
Checkpoint niewykonalny (brak CLI albo manifestu): `NOT_RUN` w „Wyniku” z powodem; w dispatch `REPORT BLOCKED`.

Projekt bez `.github/.skillsync.yaml` w katalogu pracy: `checkpoint` i `test-run` przyjmują `--manifest <plik>`, a `dashboard metrics` nie ma tej opcji i kończy się `BLOCKED`. Szacunki zapisz wtedy w „Wyniku” jako `NOT_RUN` z powodem, a odstępstwo dopisz do `checkpoints.md` (`checkpoint --note` przy rekordzie kroku).

## Plik postępu backlogu (`workflow.backlog`)

Projekt z `workflow.backlog` (lista zadań w pliku, bez trackera) ma raport postępu w osobnym pliku (`workflow.backlog.progress`,
domyślnie `<plik bez .md>.progress.md`). Po rekordzie kroku z `--note` i raz przy zamknięciu przebiegu (po `final`) sesja główna
wywołuje `skillsync backlog progress <projekt> --run <run-id>` (klucz z linii `Backlog:` planu, inaczej `Ticket:`, albo `--key <KLUCZ>`; `--dry-run` pokazuje
wiersze bez zapisu). Polecenie dopisuje na końcu pliku wiersze `- RRRR-MM-DD HH:MM <KLUCZ> [<run-id>#<n>] <tekst>` z segmentów
`zrobione:` i `czeka:` (bez `w toku:` i `eta:`, z maskowaniem sekretów) i nie zmienia wcześniejszych wierszy. Kotwica `<run-id>#<n>`
(numer linii `checkpoints.md`) pomija wiersze już obecne; wiersz usunięty ręcznie wraca. Kody: 0 `PASS` albo `NOT_RUN` (nic nowego),
2 `BLOCKED` (nic nie zapisano: zgłoś przyczynę, nie obchodź jej). Plik postępu commituj z krokiem, jawną ścieżką. Nie wołaj polecenia
z podumysła ani haka, a bez `workflow.backlog` wcale.

## Pętla samodoskonalenia (przy zamknięciu, obowiązkowe)

Przed `final` idzie retrospektywa jakościowa ([retro-quality](retro-quality.md)). Plan `done` wymaga wcześniej rekordu `--final` przebiegu z linii `Przebieg:`; `--final` dopisuje do planu linię `Zamknięcie:`, którą zacommituj. Hook Stop (`hooks.stop_closure`) zablokuje turę raz na sesję i plan, gdy plan `done` jest zmieniony względem `HEAD` albo ignorowany przez git (wpis `!!`), nie ma w nagłówku poprawnej linii `Zamknięcie:`, a przebieg z `Przebieg:` ma lokalny ślad i nie ma rekordu `final`; `doctor` zgłosi ostrzeżenie. `CHANGES_REQUIRED` zapisuj jako `FAIL` z kluczem z `workflow/cause-keys.yaml` (rundy `spec-review` i `plan-review` bez klucza, [pętla](review-loop.md)); `unrecorded_signals` w `retro` pokazuje pominięte. Klucz nazywa to, co review znalazło (`docs-behind-code`, `test-gap`, `state-rule-gap`, inna pozycja listy, w ostateczności `other`), nie sam fakt uwag: `review-changes-required` jest historyczny, a nowy rekord pod nim wraca jako `recurred`. Ponowny zapis kroku po poprawce: `--attempt N` z tym samym `--cause-key`, inaczej przebieg dostaje klasę `unexplained`; drugi `--final` zapisuj tylko wtedy, gdy stan po pierwszym się zmienił.

1. `skillsync retro <projekt> --run-id <id>`: klasa przebiegu i rubryka do „Wyniku”; `incomplete`/`unexplained` wyjaśnij, nie poprawiaj rekordów.
2. Kandydaci są liczeni z całego projektu (próg: ten sam `cause_key` w ≥ 2 przebiegach). Przedstaw użytkownikowi `recurred`
   (poprawka nie zadziałała), potem `ready`; `needs_owner`/`needs_case` z brakiem; `decided` pomiń. `BLOCKED` przez
   `decisions.status: invalid` napraw w rejestrze przed decyzjami.
3. Poprawka kandydata = jeden najmniejszy właściciel i przypadek, który najpierw zawodzi ([lessons](../../workflow/references/lessons.md)).
   Wyjątek: propozycja retrospektywy jakościowej z właścicielem `skill`, `instruction`, `docs` albo `route`, przyjęta przez „TAK P<n>” albo „TAK <run-id>/P<n>”, nie wymaga przypadku, który najpierw zawodzi, ani osobnego `bugfix`/`feature` ([retro-quality](retro-quality.md)); kod (`test`, `hook`) bez zmian. Krok 4 (osobny `bugfix`/`feature`) dalej obowiązuje kandydatów `skillsync retro` z porażek.
   Bez zgody użytkownika nic nie zmieniaj; propozycja nie blokuje `done` bieżącego przebiegu.
4. Decyzję zapisz poleceniem `skillsync retro-decide <projekt> --cause-key K --decision approved|rejected`, przy `approved` z `--owner` i `--case`;
   nie edytuj YAML ręcznie. Po poprawce: `--decision approved --replace --ref <commit>`, co przesuwa datę na dzień poprawki. Poprawkę realizuj jako osobny `bugfix`/`feature` z tym przypadkiem jako oracle.
5. Kolejne przebiegi weryfikują: `recurred` wraca do kroku 3 z nowym przypadkiem, a `recurred` z `approved` i `fixed: false` znaczy, że poprawka jeszcze czeka; `decided` nie jest ponownie proponowany.
   Problem jednorazowy (jeden przebieg) zostaje rekordem z `--cause-key`; nie twórz dla niego reguły (wyjątek: korekta użytkownika w retrospektywie jakościowej, [retro-quality](retro-quality.md)).

## Wznowienie i pomiar

Checkpoint jest zapisem oceny operatora, nie samoczynnym potwierdzeniem poprawności; wiąże go fingerprint kodu i dowodów.
`skillsync resume` przed wznowieniem sprawdza aktualność, a `metrics` agreguje realne
pomiary. Zapisywanie czasu/kosztu jest opcjonalne; brak pomiaru pozostaje unknown.
Powtarzalne wnioski prowadź przez `workflow-retro` (jeśli zainstalowany — `workflow-extended`), nie przez powiększanie rdzenia.
