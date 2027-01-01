# Katalog roboczy przebiegu (pytanie przy „GO plan”)

Czytaj przy „GO plan” (bez „GO plan”: przy „GO implement”), przy wznowieniu planu z linią `Katalog:` oraz gdy reguła katalogu dotyka `CP`, `pr-run` albo „TAK P<n>”.
Rdzeń instrukcji ma tylko regułę; warunki i ścieżki porażek są tutaj.

## Linia `Katalog:`

Wybór zapisuje linia nagłówka planu (obok `Przebieg:`, `Oddanie:`; [plan](plan-details.md)): `Katalog: worktree <nazwa-katalogu>` albo `Katalog: główny`.
`worktree` niesie sama nazwa katalogu, nie ścieżka bezwzględna; ścieżkę odnajdź przez `git worktree list` (po nazwie i gałęzi). Linia trafia do commita i PR-a, więc bez ścieżek lokalnych.
Linia powstaje w planie-szkicu przed commitem „GO plan” (przy `specs.tracked: false` commit nie obejmuje speca i planu, zob. [spec-store](spec-store.md)). Wznowienie ją czyta: brak linii `Katalog:` w planie = worktree jak dotąd;
zniknięty katalog worktree z linii planu = STOP i pytanie (odtworzyć z gałęzi?), bez cichego przełączenia na `główny`.
Wznowienie z `Katalog: główny` sprawdza warunki ponownie przed pierwszym commitem (pytanie o katalog nie pada, a gałąź lub HEAD mogły się zmienić między sesjami): HEAD odłączony = STOP; żywa dzierżawa innego przebiegu = STOP z propozycją worktree; bieżąca gałąź inna niż przy poprzednich commitach przebiegu = STOP z pytaniem, które nazywa obie gałęzie; gałąź równa `delivery.base` w `pr` = STOP („główny” nie jest przyjmowany); w `direct` na bazie ostrzeżenie jak przy wyborze i pytanie o kontynuację.

## Pytanie

Przy „GO plan” (bez „GO plan”: przy „GO implement”, pierwszym słowie zgody, które zakłada katalog) sesja zadaje jedno pytanie z dwiema opcjami (host z oknem wyboru: okno; bez niego pytanie tekstowe):
„Gdzie pracować nad tym przebiegiem?”: „własny worktree” (domyślnie, zalecane: izolacja plików, równoległe sesje, bez ryzyka dla bieżącej gałęzi) albo „główny checkout” (jeden katalog, bez drugiej kopii).
Pytanie o katalog podaje nazwę tej gałęzi (bieżącej w głównym checkoucie); przy `delivery.base` oraz przy `main`, `master` i `develop` ostrzega, że commity i `CP` pójdą na gałąź bazową lub główną.
Brak odpowiedzi, odmowa albo anulowanie = brak „GO plan”: nic nie powstaje, bez commita i bez linii `Katalog:` (spec zostaje `draft`, chyba że przycisk `skillsync spec approve` ustawił już `approved`; wiersz tabeli wznowienia w [spec](spec.md) dla specu `approved` (przycisk albo `skillsync spec approve`) bez planu albo z planem-szkicem bez `Spec-sha` obsługuje ten stan).

Pytanie nie pada: (1) gdy plan ma już linię `Katalog:` (wznowienie, ponowne „GO plan” po zmianie speca); (2) w trybie karty (`ASSIGN`/`dispatch:`) katalog wynika ze zlecenia, domyślnie worktree paczki, karta nie pyta
(karta (worker-mode) pracuje zawsze w worktree ze zlecenia, [tryb roboczy](worker-mode.md)); (3) przy wejściu z klucza zgłoszenia (`pr-after-approval`): „rób PR” używa bieżącej gałęzi i nie zakłada worktree, bez zmian ([wejście z klucza](pr-after-approval.md)).

## `worktree`

Jak dotąd: osobne drzewo robocze i gałąź robocza (zakłada ją „GO plan”, jeśli jej nie ma), kopia nieśledzonego szkicu speca, manifest i `skillsync link` według [trybu roboczego](worker-mode.md).

## Zakładka na Kokpicie

Kokpit pokazuje zakładkę głównego katalogu zawsze, a worktree tylko dołączony (domyślny tryb `dashboard.worktrees.mode: attached`).
- **Dołączenie:** `skillsync dashboard attach <katalog główny worktree>` przy założeniu worktree, przy starcie planu w nim i przy wznowieniu;
  karta po `ASSIGN` ([tryb roboczy](worker-mode.md)). Komenda jest powtarzalna, nie potrzebuje serwera i zapisuje tylko znacznik
  `.skillsync/dashboard-attach`; dla głównego katalogu to `PASS` bez zapisu. Znacznik nie odświeża aktywności: dołączony worktree bez świeżej
  aktywności (`inactive_days`) strona nadal ukrywa jako nieaktywny. `BLOCKED` (kod 2: worktree wykluczony, zerwane powiązanie,
  dowiązanie `.skillsync`) to ostrzeżenie w raporcie, nie zatrzymanie pracy; zgody na tej zakładce będą wtedy niedostępne, dopóki
  ktoś jej nie dołączy albo nie uruchomi w worktree `skillsync dashboard serve` (przypina zakładkę do końca życia serwera).
- **Odłączenie:** `skillsync dashboard detach <katalog>` w trybie `direct` po oddaniu na bazę, w trybie `pr` po `READY` albo zamknięciu PR-a,
  i przy porzuceniu planu. Nie przy samym `done` ani przy `CP` w trybie `pr`: zakładka jest potrzebna do zgód. Sprzątnięcie worktree usuwa
  znacznik razem z nim.
- Przy `dashboard.worktrees.mode: auto` w manifeście głównego katalogu komendy działają, ale znacznik nie zmienia zakładek.

## `główny`: warunki wejścia

Gałąź robocza to bieżąca gałąź głównego checkoutu, jakakolwiek, także `delivery.base`, bez `git switch`. Commit „GO plan” powstaje na niej w głównym checkoucie, `git add` wyłącznie z jawnymi ścieżkami, nigdy plików generowanych.

- HEAD odłączony = STOP z propozycją worktree (brak gałęzi, brak `CP`, brak PR-a).
- Zmiany w śledzonych plikach (poza plikami generowanymi przez `link`) = pytanie „kontynuować z tymi zmianami w drzewie?”; lista tych zmian trafia do baseline planu, a domyślna odpowiedź to „użyj worktree” (nie stash, nie `checkout --`).
  Plik z baseline, który krok planu też zmienia = pytanie albo STOP (bez commita mieszanego: `git add <ścieżka>` zatwierdziłby zmiany użytkownika).
  Nieśledzone obce pliki: baseline bez pytania.
- Żywa dzierżawa innego przebiegu w tym katalogu (`.skillsync/claims`) = STOP i propozycja worktree.
- W trybie `pr` z bieżącą gałęzią równą `delivery.base` „główny” nie jest przyjmowany (PR z bazy do bazy nie istnieje); pytanie oferuje wtedy tylko własny worktree albo przejście użytkownika na inną gałąź w głównym checkoucie.
- Tryb `direct` na bazie: bez pytania o `Oddanie:` i bez tej linii (robocza = baza, nie ma dokąd oddawać); `CP` pushuje bieżącą gałąź będącą bazą (reguła „nigdy na `delivery.base` … chyba że robocza nią jest”). Przy innej gałęzi niż baza pytanie i `Oddanie:` jak dotąd.

## Skutki dla innych reguł

- `pr-run` krok 3 przy `Katalog: główny` używa głównego checkoutu i jego bieżącej gałęzi (nie zakłada worktree ani gałęzi), pod warunkiem gałęzi innej niż `delivery.base`; krok 8 pomija `główny`.
- W trybie `pr` przy `główny` przed użyciem bieżącej gałęzi sprawdź istniejący PR i upstream z cudzymi commitami (są = pytanie). `pr-run` krok 3 ma konwencję nazwy gałęzi (np. z kluczem ticketu); bieżąca gałąź jej nie musi spełniać, ale pytanie to pokazuje.
- `CP` bez zmian (push bieżącej gałęzi roboczej na jej zdalny odpowiednik). Push na bazę, fast-forward `robocza:base`, działa także z głównego checkoutu; główny checkout aktualizowany `--ff-only` tylko gdy czysty i na `base` (gdy gałąź bieżąca to baza, `CP` pushuje ją wprost; przy innej gałęzi ta aktualizacja jest nieaktywna).
- Oddanie na bazę fast-forwardem (`direct`) wymaga, by sha z linii `Zamknięcie:` był osiągalny z bazy. Gdy baza przesunęła się od odgałęzienia, a rebase jest dozwolony (osobna zgoda, zob. „CP”), wykonaj go przed „Wynikiem” i `checkpoint --final`: rebase po nich zmienia sha commitów i linia wskazuje sha spoza bazy. Po rebase sprawdź `git merge-base --is-ancestor <sha z Zamknięcie> <baza>`.
- Kopia przebiegu poza worktree i sprzątanie worktree dotyczą tylko `Katalog: worktree`; przy `główny` przebieg zostaje w katalogu projektu.
- Przy `specs.tracked: false` sprzątanie worktree wymaga `skillsync spec snapshot --check --to <korzeń kopii>` z `PASS` (spec i plan nie są w gicie; samo usunięcie worktree je gubi, [spec-store](spec-store.md)); „commit GO plan” obejmuje wtedy tylko pliki śledzone.
- W `direct` z `Katalog: główny` „TAK P<n>” działa (główny checkout); w `pr` propozycje `repo: project` zostają `deferred` jak dotąd ([retro-quality](retro-quality.md)). „TAK” po rekordzie końcowym zmienia HEAD i unieważnia `sha` zgody `CP` (istniejąca reguła: inny `sha` = pytanie).
- Odwrócenie: `główny` nie zmienia gałęzi; commit „GO plan” jest lokalny, odwracalny `git reset` tylko za zgodą użytkownika; po oddaniu na bazę w `direct` z gałęzi roboczej sesja proponuje `git switch <baza>`, nie robi tego sama.
- Druga sesja albo IDE w tym samym głównym katalogu (lekcja `zmiana-head-w-trakcie-biegu-uniewaznia-bieg`): commity trafiają na gałąź, którą ta sesja ma wybraną; dlatego pytanie ostrzega, a żywa dzierżawa kończy się STOP.
- Przed sprzątaniem worktree sprawdź, czy nie hostuje plików działającego stosu: katalog ignorowany przez git (np. dane i klucze lokalnego stosu kontenerów z bind-mountami) znika razem z worktree, a stos działa dalej bez nich. Sprawdź montowania działających kontenerów (`podman inspect` albo `docker inspect`, pole `Mounts`) pod ścieżką worktree; gdy któreś są, zatrzymaj stos jego poleceniem albo jawnie przekaż go właścicielowi do odtworzenia, i dopiero potem usuń worktree.

## Sprzątanie worktree

- `git worktree remove` kasuje pliki ignorowane, więc także `.skillsync/runs/` cudzych przebiegów (inna paczka, planista). Przed usunięciem wypisz wszystkie wpisy tego katalogu i skopiuj do głównego checkoutu każdy, którego tam nie ma,
  nie tylko przebieg sprzątanej pracy. Kopia o innej treści albo żywy przebieg innej sesji = STOP i pytanie.
- Worktree, w którym działał `skillsync link`, ma nieśledzone pliki wygenerowane, więc `git worktree remove` bez `--force` odmawia,
  a hak guard blokuje `--force` bez wyjątku zatwierdzonego przez właściciela. Sprzątanie zaplanuj jako krok wymagający zgody
  (przed zamknięciem przebiegu): przed pytaniem sprawdź, że `git status --short` w worktree pokazuje wyłącznie pliki wygenerowane,
  a commity są przeniesione albo wypchnięte. Nie obchodź haka innym poleceniem usuwającym.
- Na Windows przy działającym Kokpicie `git worktree remove` może raz odmówić, bo Kokpit chwilowo czyta plik tego worktree
  (plik otwarty na Windows nie da się usunąć); drzewo zostaje wtedy częściowo usunięte. Powtórz tę samą komendę po chwili, bez `--force`.
