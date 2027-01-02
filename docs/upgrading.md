# Wersje i aktualizacje

Rdzeń, Skippster i każda warstwa mają wersję [SemVer](https://semver.org/lang/pl/) i tagi `vX.Y.Z`.
Warstwa deklaruje `core_min`: minimalną wersję rdzenia, z którą działa. `link` i `layers check` zwracają BLOCKED (2),
a `doctor` zgłasza błąd (FAIL, 1), gdy rdzeń jest za stary.

## Kiedy podbić wersję

| | Rdzeń | Warstwa org/personal |
|---|---|---|
| **MAJOR** | niezgodna zmiana CLI, kodów wyjścia, schematów JSON, kluczy manifestu/configu, formatu artefaktów; usunięcie lub zmiana nazwy skilla, roli, szablonu | usunięcie lub zmiana nazwy skilla, szablonu, roli; zmiana ścieżki pliku wskazywanego przez inne warstwy; podniesienie `core_min` o MAJOR |
| **MINOR** | nowe komendy, klucze, skille, role zgodne wstecz; rozszerzenie formatu pliku o pole, które starszy rdzeń ignoruje bez eskalacji uprawnień | nowy skill, szablon, fragment; podniesienie `core_min` o MINOR |
| **PATCH** | poprawki, dokumentacja; także PATCH ma w tym pliku sekcję „Przejście X → Y” (pilnuje tego `tests/test_skillsync_upgrading_headings.py`) | poprawki tekstu, aktualizacja danych |

## Co oznacza `core_min`

- Wersja rdzenia to wersja generatora.
- `layers check` i `link` zwracają BLOCKED (2), gdy `core_min` warstwy jest wyższe niż wersja generatora.
- `doctor` zgłasza to jako błąd (FAIL, 1).
- Rozjazd wersji generatora i warstwy `core`, który nie narusza `core_min`, to ostrzeżenie.
- Warstwa, która podnosi `core_min` o MAJOR, sama wymaga wpisu **Breaking** w `CHANGELOG.md`.

Wersję generatora pokazuje `skillsync --version`.

Pakiet aktualizujesz ponownym zainstalowaniem z tagu (`uv tool install --force git+https://github.com/BATUSystems/skillsync@vX.Y.Z`); zobacz [installation.md](installation.md#aktualizacja). Przed ponowną instalacją zatrzymaj działające procesy skillsync (`dashboard serve`, `prototype serve`, `watch`): obserwowane na Windows, trzymają pliki narzędzia i `uv` ich nie podmieni, a `skillsync` zostaje bez modułu (`ModuleNotFoundError: skillsync_workflow`); naprawa: zatrzymaj serwery i powtórz instalację.

## Przejście na nową wersję MAJOR

1. Przeczytaj sekcję **Breaking** w `CHANGELOG.md` (zmiany niezgodne są tam wypisane).
2. Zaktualizuj rdzeń, potem warstwy.
3. `skillsync layers check` i `skillsync doctor` w projektach.
4. `skillsync link <projekt>` w każdym projekcie z `discover_paths` (albo `skillsync link` bez ścieżki).
5. Uruchom ponownie procesy działające na starym kodzie: usługę watch (`skillsync-ctl restart`, Linux) oraz serwery `skillsync dashboard serve` i `skillsync prototype serve`.

## Przejście 2.12.0 → 2.12.1

Wydanie PATCH (sekcja **Breaking** to „None.”). Poprawka Kokpitu: trwający bieg testów bez znanej liczby testów pokazuje `x/?` zamiast `x/x` z pełnym paskiem,
a Playwright z reporterem `list` podaje liczbę testów od pierwszego wyniku. W danych strony i w `GET /api/tests` pole `counts.total` trwającego biegu jest `null`,
dopóki liczba nie jest znana ([dashboard-contract](dashboard-contract.md)); własny odczyt tego pola musi to dopuszczać. Pozostałe zmiany dotyczą testów i CI tego
repozytorium. Warstwy `core` i `core-en` mają nadal `core_min: 2.12.0`; skill `dashboard` ma nowy zasób strony, więc potrzebny jest `link`.

1. Zatrzymaj procesy na starym kodzie: usługę watch (`skillsync-ctl stop`, Linux) i serwery (`skillsync servers stop --all`).
2. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.12.1`, potem warstwy (`skillsync layers update core --ref v2.12.1`).
3. `skillsync link` w projektach i `skillsync doctor`.
4. Uruchom ponownie zatrzymane procesy; Kokpit ładuje stronę po restarcie serwera.

Cofnięcie: tag `v2.12.0`. Dane się nie zmieniają.

## Przejście 2.11.1 → 2.12.0

Wydanie MINOR (sekcja **Breaking** to „None.”). Kokpit dostaje listę planów zamiast paska zakładek worktree (KOKPIT-PLANY). Formaty danych, pliki zgód, kody wyjścia
i `skillsync status --json` bez zmian; dashboardowy `plans[]` (schema 1) ma pola dodatkowe emitowane tylko przy wartości (`worktree`, `card`, `release`, `steps`).

- **Warstwy `core` i `core-en` 2.12.0 wymagają generatora 2.12.0** (`core_min: 2.12.0`; dotąd 2.10.0): role `test-runner`
  i `implementer` uruchamiają testy przez `test-run --selected`, którego rdzeń 2.11.x nie zna. Najpierw zaktualizuj generator, potem warstwy; starszy
  rdzeń zatrzyma `link` komunikatem `core-min-unmet`.
- Stare nazwy importu modułów `security` (`skillsync_workflow.attribution`, `skillsync_workflow.leakguard`, `skillsync_workflow.winacl`) działają także
  w 2.12.x; usunięte zostaną najwcześniej w 2.13.0.
- Nowe trasy odczytu `/api/plans` i `/api/plan-doc` oraz adres strony `?p=<id>`; stare adresy `?tab=<id>`, `?tab=history` i `?tab=milestones` są przekierowywane
  na plan, sekcję „Zakończone” i widok Milestone'y ([dashboard-contract](dashboard-contract.md)). Stary `?plan=<ścieżka>` zostaje parametrem API.
- Nagłówki planu `Karta:`, `Wydanie:` i `Katalog:` (aliasy EN `Card:`, `Release:`, `Directory:`) wiążą plan z worktree bez `dashboard attach`.
- Nowy klucz `dashboard.plans` (plany z innego repozytorium, tylko odczyt): w manifeście lista korzeni, w configu maszyny allowlista `dashboard.plans.roots`; bez obu nic się nie zmienia
  ([manifest](manifest.md#sekcja-dashboard), [configuration](configuration.md#pozostałe-klucze)). **Rdzeń 2.11.x nie zna klucza `plans`:** `dashboard serve` w projekcie z manifestem zawierającym `dashboard.plans`
  kończy się tam BLOCKED z nazwą klucza (`doctor` ostrzega), więc dopisz go dopiero, gdy wszystkie maszyny projektu mają 2.12.0.
- Maska sekretów używa opcjonalnego modułu `skillsync_native`, gdy jest zainstalowany (dotąd tylko skaner wycieków). Wynik maski jest ten sam bez modułu i ze sprawnym modułem, ale moduł, który przejdzie kontrole i pominie linię, zostawiłby
  w niej sekret: instaluj tylko koło ze sprawdzoną sumą. `SKILLSYNC_NATIVE=0` wyłącza moduł w obu miejscach, a `1` wymaga go tylko w skanerze ([security](security.md)).
- Nowe moduły płaskie w pakiecie `workflow`: `plan_worktree_link`, `dashboard_plan_sources`, `dashboard_plans_api`, a w jądrze `mask_sieve` ([architecture](architecture.md)).
- Nazwy, które `cli` re-eksportuje z `projectcfg` i `hooksync` (33 aliasy, np. `expand_skills`, `claude_enabled`), działają do 2.13.x włącznie; usunięcie najwcześniej w 2.14.0. Skrypty i wtyczki importujące je z `skillsync_workflow.cli` przejdź na `skillsync_workflow.projectcfg` albo `skillsync_workflow.hooksync` ([architecture](architecture.md)).
- Tylko checkouty repozytorium rdzenia (selektor ustawia `library/workflow/projects/BATUSystems-Skillsync.yaml`): selektor testów właściciela zmiany (TESTSCOPE) działa tylko bez lokalnych list testów: lokalny `workflow.testing` zastępuje listy rdzenia (`rules`, `wide_paths`), a lokalny `workflow.validation` listę `checks`. Z nieusuniętym `workflow.testing` selektor zostaje `INACTIVE` (`fallback-plan`) i krok `[T]` biegnie w całości. Po aktualizacji usuń z lokalnego manifestu takiego checkoutu oba klucze ([development](development.md#migracja-lokalnych-manifestów-2120)); pozostałe klucze `workflow` zostają. Inne projekty zostawiają swoje `workflow.testing` i `workflow.validation`: to ich własne listy testów i kontroli. Pełny fallback kroku `[T]` potrzebuje `test-run --timeout 19500` (limit kontroli `skillsync-unit` w manifeście rdzenia).
- Windows (MASK5-WIN): lista sekretów środowiska jest liczona raz na stan `os.environ` i `redact.env`. Zmienna zmieniona z pominięciem `os.environ` (`os.putenv`, `os.unsetenv`, kod natywny) trafia do maski dopiero po następnej zmianie `os.environ` ([security](security.md)).
- Maska sekretów obejmuje więcej niż w 2.11.1 (MASK-GAPS, MASK-TESTENV): wartość `Authorization` w cudzysłowie, parametry `Digest` (także w pojedynczych cudzysłowach i bez cudzysłowu zamykającego), token znanego kształtu sklejony z poprzedzającą literą, cyfrą albo dosłownym zapisem ESC oraz wartość sekretu środowiska ze znakiem niewidocznym także w tekście bez tego znaku. Raporty JSON, Kokpit, logi i zgłoszenia `feedback` mogą więc mieć więcej `[REDACTED]`; porównania z wynikami 2.11.1 zaktualizuj. Czynności nie wymaga.

1. Zatrzymaj procesy na starym kodzie: usługę watch (`skillsync-ctl stop`, Linux) i serwery (`skillsync servers stop --all`).
2. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.12.0`, potem warstwy (`skillsync layers update core --ref v2.12.0`).
3. `skillsync link` w projektach (skill `dashboard` ma nowe zasoby strony) i `skillsync doctor`.
4. Uruchom ponownie zatrzymane procesy; Kokpit ładuje stronę po restarcie serwera.

Cofnięcie: tag `v2.11.1`. Dane się nie zmieniają. Jedyny klucz nowy w 2.12.0 to `dashboard.plans`; przed cofnięciem usuń go z manifestu (starszy rdzeń blokuje przez niego `serve`) i z configu maszyny.

## Przejście 2.11.0 → 2.11.1

Wydanie PATCH (sekcja **Breaking** to „None.”). Poprawki generatora: plik `.p12` z `identity export` ma format przyjmowany przez Keychain
macOS (algorytmy starszego typu, więc ochrona pliku opiera się na haśle) oraz maska sekretów (`common.redact`, Kokpit, `milestone_tracker`)
nie odsłania już reszty dłuższego sekretu ani klucza za uciętym blokiem PEM; szczegóły i znane ograniczenia w `CHANGELOG.md`. Warstwy `core`
i `core-en` nie zmieniają treści, tylko numer wersji; mają nadal `core_min: 2.10.0`.

1. **Krok (tylko gdy używasz `.p12` z 2.11.0):** wyeksportuj plik ponownie (`skillsync identity export`); obejście z przepakowaniem nie jest już potrzebne.
2. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.11.1` (na Windows najpierw zatrzymaj działające procesy skillsync, także serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.11.1`.
3. Uruchom ponownie procesy działające na starym kodzie: serwery `skillsync dashboard serve` i `skillsync prototype serve` oraz usługę watch (`skillsync-ctl restart`, Linux).

## Przejście 2.10.0 → 2.11.0

Wydanie MINOR (sekcja **Breaking** to „None.”). Warstwy `core` i `core-en` 2.11.0 mają nadal `core_min: 2.10.0`: nowe komendy, z których korzystają skille
(`escalate`, `backlog`), działają tylko przy kluczach manifestu nowych w 2.11.0. Stare nazwy importu modułów `security`
(`skillsync_workflow.attribution`, `skillsync_workflow.leakguard`, `skillsync_workflow.winacl`) działają także w 2.11.x; usunięte zostaną
najwcześniej w 2.12.0.

Zmiany, po których operator musi coś zrobić, są na górze listy i oznaczone **Krok**; reszta jest opcjonalna albo niewidoczna.

- **Krok: `cargo test` z testami `#[ignore]` kończy `test-run`, `validate --run` i `smart-test --run` jako `BLOCKED` (CARGO).** `skillsync test-run` liczy `I ignored`
  z każdej linii `test result:` jako testy pominięte, na każdej ścieżce (adapter, brak adaptera, `--format lines`). Przebieg z testami `#[ignore]` i kodem wyjścia 0
  kończy się teraz `BLOCKED` („Skipped tests require explicit disposition”), chyba że podasz `--allow-skips` (w `validate` i `smart-test` klucz `allow_skips: true` sprawdzenia).
  Przejrzyj sprawdzenia z `cargo test` w manifestach projektów z Rustem: odblokuj ignorowane testy albo świadomie ustaw `allow_skips`. Zliczanie obejmuje też wszystkie binaria testowe
  (biblioteka, `tests/*.rs`, doc-testy) i niepowodzenia ukryte za kodem 0 (`cargo test || true` kończy `BLOCKED`, nie PASS). Format plików i JSON bez zmian.
- **Krok: po aktualizacji uruchom `skillsync link` w projektach (MASK-5, R1).** Wzorce zakazu atrybucji dostały pole `prefilter`, więc kopia skryptu haka różni się od danych
  generatora, dopóki `link` nie przepisze jej; do tego czasu `doctor` ostrzega „differ from the generator data (outdated copy)” i podaje krok `skillsync link`. Kopia pozostaje
  co najmniej tak surowa jak dotąd, więc nic nie jest odsłonięte w międzyczasie. Zob. też maska sekretów niżej.
- **Maska sekretów `common.redact` (MASK-5).** Tokeny znanych kształtów (`ghp_`, `github_pat_`, `glpat-`, `xox…-`, `sk-ant-`, Stripe, `AKIA`, JWT i inne) i cały blok klucza prywatnego są maskowane
  bez nazwy zmiennej przed nimi; znaki ukrywające klucz (Cf, U+034F i podobne) są pomijane przy czytaniu. Nowy, opcjonalny klucz `redact.env` configu maszyny wymienia zmienne, których wartości (8+ znaków)
  są zawsze maskowane; zła wartość zatrzymuje `link`, `instructions`, `pull`, `push` i `watch` bez ścieżki oraz `retro --all` komunikatem i kodem 2 (sama `redact` nie rzuca). Skan `feedback` i `prototype question`
  czyta tę samą listę kształtów, więc `feedback send` odrzuca też krótsze tokeny i takie z `_` lub `-` w środku niż dotąd; goły `sk-` po którym idzie `-` lub `_` (np. kod języka) nie jest już kształtem. Bez klucza `redact.env` nic więcej się nie zmienia. Rdzeń 2.10.0 nie zna klucza i ignoruje go bez ostrzeżenia (`doctor`, `link` i `dashboard serve` bez różnicy), więc maska tych zmiennych nie działa na maszynie ze starszym rdzeniem; dopisz go po aktualizacji maszyny.
- **Odczyty plików bez podążania za dowiązaniem (PLAN-READ C).** Sześć kolejnych odczytów (zapis przebiegu w bramce testów, `angular.json` i `package.json` w `doctor`, gałąź z `.git/HEAD` i `gitdir` worktree w Kokpicie,
  stempel listy historii, plan czytany przez `archive`, `abandon` i `unarchive`) czyta przez `doc_open`: dowiązanie podstawione po sprawdzeniu ścieżki nie wprowadzi pliku spoza projektu. Zapis przebiegu spoza projektu nie może już
  zwolnić ani zaliczyć kroku `[T]`; brakujący plik jest czytany jak nieobecny. Brak zmian w schematach i polach; nie obejmuje plików warstw skilli, czytników milestone'ów ani list nazw katalogów bramki testów.
  `package.json` będący dowiązaniem jest teraz pomijany (dawniej czytany), więc ostrzeżenie `tests-reporter-missing` w projekcie Angulara bez reportera pozostaje.
- **Raport `pre-implement` może zastąpić starszy (PREIMPL-SUPERSEDE).** Linia `Zastępuje: pre-implement.md` (po angielsku `Supersedes:`; wśród pierwszych 20 niepustych linii, po `Werdykt:`) sprawia, że zastąpiony raport nie liczy się do najgorszego
  werdyktu, więc ostrzeżenie po `NEEDS_CHANGES` lub `BLOCKED` znika po ponownej bramce i nowym raporcie, bez kasowania historii. Bez tej linii nic się nie zmienia; pola `status --json` `preImplement` są te same.
- **Karta „Testy” Kokpitu: przebieg zakończony `BLOCKED` to „zablokowany”, nie „przerwany”.** Czytnik prób i dane `tests` strony dają nowy stan `blocked` (PL „zablokowany”, EN „blocked”) z powodem z `end.reason`;
  „przerwany” zostaje dla przebiegu bez zapisanego końca, którego proces zniknął. Format pliku zdarzeń (`v: 1`) bez zmian, bramka testów bez zmian (dowodem jest tylko `passed`). Starsza strona nie pokazuje etykiety nowego stanu.
- **Opcjonalne sito linii skanera wycieków (R1).** Pakiet `skillsync_native.sieve` (Rust, katalog `rust/`, osobny pakiet, którego `skillsync` nie instaluje) pozwala skanerowi `leakcheck`, haków gita i `leakguard` pomijać linie bez literałów wzorców;
  wynik jest taki sam z modułem i bez niego. `SKILLSYNC_NATIVE`: pusty = użyty, gdy zainstalowany i pasujący (każda awaria wraca do pełnego skanu), `0` = wyłączony, `1` = wymagany (brak lub awaria modułu to BLOCKED).
  Nic nie trzeba instalować; budowa i test różnicowy: [development](development.md).
- **Reguły eskalacji modelu po porażce kroku (ESCALATE).** Opcjonalny klucz manifestu `workflow.escalation` i polecenie tylko do odczytu `skillsync escalate <projekt> --run <run-id> --step <krok>` podają model, effort i decyzję o zatrzymaniu następnego
  wywołania podumysłu; `--note` dopisuje jedną linię do `checkpoints.md`. Polecenie nie uruchamia podumysłu. Bez klucza nic się nie zmienia; zły klucz to `error` w `doctor`, a `escalate` kończy się BLOCKED (2). Rdzeń 2.10.0 nie zna klucza ani polecenia `escalate` i **ignoruje klucz bez żadnego ostrzeżenia** (`doctor` i `route` dają ten sam wynik z kluczem i bez niego),
  więc reguły nie działają na maszynie ze starszym rdzeniem; dopisz klucz dopiero, gdy wszystkie maszyny projektu mają 2.11.0. Zob. [manifest](manifest.md#klucz-workflowescalation) i [cli](cli.md#escalate).
- **Backlog z pliku dla projektu bez trackera (BACKLOG).** Opcjonalny klucz `workflow.backlog` (plik Markdown z listą `- [ ] KLUCZ tytuł` i plik postępu obok) oraz `skillsync backlog show` i `skillsync backlog progress`. Tytuł i opis są danymi nieufnymi; `backlog progress` dopisuje wiersze
  z kotwicą `run-id#n` na końcu pliku postępu (powtórne wywołanie nic nie dodaje, wcześniejsze bajty obu plików nie są zmieniane). Bez klucza nic się nie zmienia; rdzeń 2.10.0 nie zna klucza ani poleceń `backlog` i **ignoruje klucz bez ostrzeżenia** (sprawdzone: `doctor` i `route` bez różnicy), więc dopisz go po aktualizacji wszystkich maszyn projektu. Zob. [manifest](manifest.md#klucz-workflowbacklog), [cli](cli.md#backlog-z-pliku-backlog-show-backlog-progress).
- **CI repozytorium rdzenia: jedna blokująca komórka macOS i jedna Windows (CI-MAC).** Dotyczy tylko CI tego repozytorium i wydań: `release` ma 6 komórek zamiast 10, a pełne biegi macOS (oba tryby) i Windows biegną lokalnie na sha kandydata przed READY.
  Wymagany check `tests`, `rust-wheel.yml` i `release-smoke.yml` bez zmian. Nie wpływa na projekty użytkowników.

- **Tożsamość zespołu certyfikatem klienta (NOPASS B).** Nowe i opcjonalne; bez nowych kluczy nic się nie zmienia. Polecenia `skillsync identity ca-init`,
  `init`, `sign`, `export`, `server-cert` i `team list|check` (wymagają `openssl`), rejestr `identity/team.yaml` w warstwie organizacji i nasłuch TLS
  Kokpitu. Nowe klucze: `dashboard.identity.team` (manifest i config maszyny; działa tylko, gdy `true` jest w obu) oraz `dashboard.identity.tls`
  (`cert`, `key`, `ca`, `port`, opcjonalnie `bind`; tylko config maszyny, w manifeście błąd). Rdzeń 2.10.0 nie zna klucza `identity` w sekcji
  `dashboard`. W manifeście `doctor` ostrzega „dashboard.identity: unknown key”, w configu maszyny nie ostrzega wcale, a `dashboard serve` bez `--port` (tryb domyślny i dwóch gniazd)
  kończy się BLOCKED z nazwą klucza, w obu przypadkach (w trybie `--port N` startuje z ostrzeżeniem w logu i samą zakładką bieżącego katalogu); `link` nie reaguje. Dopisz
  więc klucz dopiero, gdy wszystkie maszyny projektu mają 2.11.0. Nic się nie zmienia w istniejących formatach ani w kodach wyjścia. Opis i wdrożenie:
  [team-identity](team-identity.md).

- **Moduły Kokpitu w pakiecie `skillsync_workflow/dashboard/` (M3).** CLI, JSON, formaty, kody wyjścia i zachowanie są bez zmian.
  `skillsync_workflow/dashboard.py` to teraz `skillsync_workflow/dashboard/core.py`, a `dashboard_agents`, `dashboard_attach`, `dashboard_detach`,
  `dashboard_estimates`, `dashboard_forecast`, `dashboard_http`, `dashboard_ports`, `dashboard_sessions`, `dashboard_tests`, `dashboard_token`,
  `identity` i `servers` leżą w `skillsync_workflow/dashboard/` bez przedrostka. Stare nazwy importu tych dwunastu modułów działają w 2.11.x
  i 2.12.x i dają ten sam obiekt co nowe; usunięte zostaną najwcześniej w 2.13.0. Dawny moduł `skillsync_workflow.dashboard` aliasu nie ma,
  bo ta nazwa jest teraz pakietem: odczyt jego atrybutu (np. `dashboard.build_status`) daje `AttributeError` ze wskazaniem nowej nazwy,
  a `from skillsync_workflow.dashboard import build_status` ogólny `ImportError` („cannot import name …”) bez niej.
  Własny kod w Pythonie przepnij, np.:

  ```python
  from skillsync_workflow.dashboard import core as dashboard
  from skillsync_workflow.dashboard import http
  ```

1. **Zatrzymaj procesy na starym kodzie przed instalacją:** usługę watch (`skillsync-ctl stop`, Linux) i serwery (`skillsync servers stop --all`).
   Proces na starym kodzie, który już po instalacji ładuje moduł przy pierwszym użyciu, dostałby pakiet `dashboard` zamiast dawnego modułu.
2. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.11.0`, potem warstwy (`skillsync layers update core --ref v2.11.0`).
3. Projekty: przeniesienie modułów nie zmienia wygenerowanych plików, haków ani manifestu, ale nowe pola wzorców zakazu atrybucji tak (kopia skryptu haka), więc uruchom `skillsync link` w każdym projekcie (bez ścieżki: we wszystkich) i sprawdź `skillsync doctor`.
4. Uruchom ponownie zatrzymane procesy: `skillsync-ctl start` (Linux), `skillsync dashboard serve` i `skillsync prototype serve`, jeśli ich używasz.

Cofnięcie: tag `v2.10.0` (`uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.10.0`); M3 i tożsamość zespołu nie zmieniają formatów danych. Klucze nowe w 2.11.0 nie blokują 2.10.0 (sprawdzone): `workflow.escalation`, `workflow.backlog` i `redact.env` są ignorowane bez ostrzeżenia, a `dashboard.identity` daje ostrzeżenie `doctor` (tylko w manifeście), a `dashboard serve` bez `--port` kończy się BLOCKED z nazwą klucza. Usuń z manifestu i configu maszyny `dashboard.identity` (`team`, `tls`) przed cofnięciem; pozostałe klucze możesz zostawić.

## Przejście 2.9.1 → 2.10.0

Wydanie MINOR (sekcja **Breaking** to „None.”). Siedem paczek: LIBPRUNE, FIX-2A00, FLAKE-FILELOGIN, NOPASS A, KOKPIT-CLI, DEBT-2900
i MERGE-2900 (pięć paczek z linii 2.9 przeniesionych na bazę 2.10.0: M2-LAYEREDGE, PLAN-READ B, TGATE-OPS-B, PROGRESS-HOOK, UIV-PAINT).
Bez `skillsync identity pair` Kokpit działa jak w 2.9.1, z dwoma wyjątkami: nazwa `skillsync.localhost` jest na listach `Host` zawsze, także bez parowania (liczy się jako adres tego komputera), a trasy `/_identity/*` pod tą nazwą odpowiadają także na komputerze bez parowania (`GET` strony parowania: 200, `POST` z nagłówkami strony parowania: 503 `identity_ipv6`, bez nich 403 `identity_request`).

Co się zmienia dla użytkownika:

- **Kokpit bez hasła na własnym komputerze (NOPASS A).** Po jednorazowym `skillsync identity pair` w terminalu strona statusu każdego projektu daje sparowanej przeglądarce wszystkie zgody i akcje bez logowania, także po restarcie. `identity show` wypisuje sparowane przeglądarki, `identity unpair` usuwa wszystkie. Konta i hasła działają jak dotąd. Sprawdzone w Chrome i Firefoksie na Linuksie (Edge nie testowany); Safari zostaje przy haśle.
- **Adres Kokpitu po sparowaniu** to `http://skillsync.localhost:<port>/`, także w polu `url` z `dashboard url --json` (skrypty porównujące go z `127.0.0.1` trzeba poprawić). Zakładki i zapisane logowania pod starym adresem działają nadal; pod nową nazwą logowanie hasłem wpisujesz osobno. Start serwera i `skillsync doctor` mówią, czy tożsamość właściciela jest włączona i co ją wyłącza.
- **Dane Kokpitu z wiersza poleceń (KOKPIT-CLI).** `skillsync dashboard tests [projekt] <run-id>` wypisuje testy jednej próby kroku (`--step`, `--attempt`, `--group`, `--limit`, `--offset`); `dashboard show --html` dodaje pola, które rysuje strona; `dashboard show`, `metrics` i `tests` przyjmują `--manifest PLIK` (manifest poza repozytorium, jak w `test-run`). Wyjście bez nowych flag bez zmian.
- **Budżety rozmiaru plików warstw (LIBPRUNE).** `layers check` i `doctor` ostrzegają `file-over-budget` o plikach skilla, referencji i roli ponad limit (domyślnie 24576, 32768 i 8192 bajtów), z własnymi limitami i wyjątkami w `layer.yaml` (`budgets`). To tylko ostrzeżenia, kody wyjścia bez zmian; JSON `layers check` ma nowe pole `budgets`. Autorzy warstw: `skillsync layers check --json`, pole `budgets`. `retro-scan` ostrzega `target-over-budget:S<n>`.
- **Drobne poprawki (FIX-2A00).** Tylko linia `Spec:` z nagłówka planu wiąże spec (plan z linią `Spec:` niżej, poza nagłówkiem, nie wiąże już specu: przenieś ją do nagłówka); `doctor` wskazuje powtórzony numer wpisu w rejestrze `journal: true` i plik lekcji lub rekord domeny nie w UTF-8 zamiast się wywracać; `layers update` ostrzega o wydaniu warstwy bez tagu; `layers add <id> --kind core` na configu bez `layer_rules` dopisuje regułę domyślną; `layers use` zachowuje jedyną warstwę personal w nowej regule; na Windows bez dowiązań `link` nie przepisuje niezmienionych plików `.mdc`, a odczyty silnika prototypów ponawiają chwilową odmowę.
- **`ui-verify` (FLAKE-FILELOGIN, DEBT-2900).** Strona, która nie widzi sesji z logowania (Chrome pod obciążeniem czasem odcina `localStorage`), jest otwierana ponownie w nowej karcie, najwyżej trzy razy, z ostrzeżeniem `login-storage-isolated` (klucze, których nie widzi żadna karta, wychodzą z kontroli z ostrzeżeniem `login-storage-snapshot`); `capture` ma w wyniku listę `warnings`. Werdykty i kody wyjścia bez zmian. W Kokpicie nic nie leży już nad tytułami kroków: wiersz kroku przyjmuje klik sam, link w tytule i klawiatura działają jak dotąd.

Paczki z linii 2.9 przeniesione na bazę 2.10.0 (MERGE-2900):

- **Strażnik wycieków nie importuje `layers` (M2-LAYEREDGE).** Wyjątek `compat` dla `security.leakguard` jest usunięty, lista w `scripts/packages.yaml` jest pusta; polecenia `leakcheck` i `leakguard` obsługuje moduł `leakguard_cli`. Zachowanie, CLI, format raportu i kody wyjścia bez zmian. Dla programujących w repozytorium: pomocniki ścieżek (`fsutil.path_case_key`, `is_link`, `clean_path`) są w jądrze, `layers` zachowuje stare nazwy.
- **Odczyty plików biegu, prototypów, git i szkiców nie wychodzą poza drzewo projektu (PLAN-READ B).** Dowiązanie podstawione w miejsce `prototype.json`, `questions.json`, `approvals.jsonl`, `agents.jsonl`, prób testów, rekordów biegu, `checkpoints.md`, `.git/HEAD`, `.git/config`, refów albo szkiców `feedback` (także plik podmieniony na dowiązanie w trakcie odczytu) nie pokazuje już treści spoza projektu i nie rozstrzyga kroku bramki `[T]`. Dowiązanie do pliku biegu jest pomijane jak brak pliku. `.git` jako plik `gitdir:` (worktree) działa jak dotąd.
- **`checkpoint --plan` i bramka kroków `[T]` (TGATE-OPS-B).** `--plan ŚCIEŻKA` (z `--replace-plan` do zmiany) rejestruje w lokalnym rekordzie biegu plan leżący poza projektem (plik `.../docs/plans/*.md` z linią `Przebieg:`, do 512 KiB, nie dowiązanie); bramka kroków testowych, `doctor` i `--final` czytają go jak plan z `docs/plans`. Gdy bieg nazywa więcej niż jeden plan, bramka sumuje ich kroki `[T]` i ostrzega `tests-gate-ambiguous` (dawniej liczył się tylko pierwszy plan alfabetycznie, bez słowa). Bieg z jednym planem w `docs/plans` i bez `--plan` działa jak dotąd; bez nowych kodów wyjścia.
- **Przypomnienie o `checkpoints.md` dla sesji bez podagentów (PROGRESS-HOOK).** `skillsync link` dopisuje w projektach ze skillem `feature` wpisy hooka `check-closure.py --progress` (po `git commit` i przy wiadomości użytkownika): przypominają o `checkpoints.md`, nie blokują. Wyłącza je `hooks.progress_nudge: false`, a `strict` dodaje jednorazową blokadę przy końcu tury. Usługę watch uruchom ponownie po aktualizacji (`skillsync-ctl restart`), żeby zapisywała nowe wpisy. `skillsync doctor` porównuje te wpisy (PostToolUse po `git commit`, UserPromptSubmit i, przy `strict`, Stop) z tym, co zapisze `link`: brakujący wpis, rozbieżność (matcher, filtr `if`, timeout, interpreter, ścieżka CLI, która już nie istnieje) i wpis zostawiony mimo wyłączenia w manifeście to ostrzeżenia, nigdy błędy; tuż po `link` nie ma żadnego.
- **`ui-verify a11y` jest ostrzejszy (UIV-PAINT).** Wspólny `box-shadow` wskaźnika stanu i jego odpowiednika w stanie „off” daje FAIL (kod 1) z nowym polem `measured.offShadow`, a zmiana wyglądu (widoczność, przezroczystość, kolor tekstu, tło albo cień) między zebraniem elementów a zrzutem daje UNVERIFIED `layout-shift` (kod 3) zamiast wyniku zależnego od momentu zmiany. Schemat raportu zostaje na 1, bez nowych kodów raportu; konfiguracje, które polegały na wspólnym cieniu, mogą teraz kończyć się kodem 1 albo 3.
  Dotyczy to też:
  - bieżącego linku listy `ul > li > a` (`aria-current`), którego odpowiednik leży pod innym `li`, także gdy kolory cieni różnią się o 1 na kanał: FAIL zamiast PASS;
  - strony, na której przy zebraniu nie było nic do zmierzenia, a tekst pokazał się później: UNVERIFIED `layout-shift`.
  Animacje nieskończone nie dają już same z siebie `layout-shift`. Element widoczny tylko dzięki takiej animacji jest oceniany w stylu bazowym, więc może mieć EXEMPT `not-rendered`.

Cztery reguły skilli doszły z retrospektyw (tekst skilli, dociera przez `layers update`): (1) skill `bugfix` w kroku 2 wymaga, żeby brief wymieniał pozostałych konsumentów zmienianego elementu (funkcji, ustawienia, wpisu konfiguracji, listy) z dowodem wyszukiwania `plik:linia`; (2) skill `feature` (`references/reports.md`) każe podawać podumysłowi ścieżkę raportu jako bezwzględną, bo względna ląduje poza worktree; (3) skill `feature`: gdy zmiana odwraca albo zawęża zastane zachowanie, zlecenie `explore` obejmuje zastane testy (także wspólne, spoza modułu) i konsumentów, które twierdzą coś przeciwnego, jako `plik:linia`, przed „GO plan”; (4) skill `feature` (`references/resources.md`): test punktowy albo pętla odtworzenia puszczone wieloma torami naraz albo setki razy to bieg szeroki i wymaga `LEASE GRANT`.

**Warstwy `core` i `core-en` 2.10.0 wymagają generatora 2.10.0** (`core_min: 2.10.0`; dotąd 2.8.1). `layer.yaml` z `budgets` i skill `skillsync` opisujący budżety wymagają rdzenia z budżetami rozmiaru; generator 2.9.1 pomija nieznany klucz bez słowa, więc starszy rdzeń zablokuje teraz warstwę komunikatem `core-min-unmet` (`it needs generator >= 2.10.0`) zamiast po cichu ignorować budżety. Zaktualizuj rdzeń przed `layers update`.

Stare nazwy importu modułów `security` (`skillsync_workflow.attribution`, `skillsync_workflow.leakguard`, `skillsync_workflow.winacl`) działają także w 2.10.x; usunięte zostaną najwcześniej w 2.11.0.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.10.0` (na Windows najpierw zatrzymaj działające procesy skillsync, także serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.10.0`.
2. Sprawdź warstwy: `skillsync layers check` (nowe ostrzeżenia `file-over-budget` i `budgets-invalid` to tylko informacja) i `skillsync doctor`.
3. Opcjonalnie sparuj przeglądarkę: `skillsync identity pair` (pierwsze parowanie wymaga ponownego uruchomienia działających `dashboard serve`). Zgody właściciela mają w `approvals.jsonl` pole `identity`; starsze wersje je ignorują i nie czytają magazynu tożsamości.
4. Uruchom ponownie procesy działające na starym kodzie: serwery `skillsync dashboard serve` i `skillsync prototype serve` oraz usługę watch (`skillsync-ctl restart`, Linux).

## Przejście 2.9.0 → 2.9.1

Wydanie PATCH (sekcja **Breaking** to „None.”). Zmieniają się tylko testy: sprawdzenie, że gniazdo nie przyjmuje połączenia z adresu LAN,
nie liczy już przekroczenia czasu jako odmowy (na Windows odmowa przychodzi po ok. 2 s), a testy wycieku sekretów `db_snapshot` nie
zależą od nazwy maszyny. W kodzie generatora zmienia się tylko tekst jednego pola szablonu `plan new` (dokumenty do aktualizacji obejmują dokumenty stanu bieżącego). Warstwa `core` (i jej tłumaczenie `core-en`) dostaje poprawki tekstów ról
`scribe` i `implementer`, skilla `agent-runtime-pitfalls` oraz referencji skilli `feature` i `workflow` z retrospektyw przebiegów (bez zmian kontraktu, poleceń i kluczy).
Warstwy `core` i `core-en` mają nadal `core_min: 2.8.1`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.9.1` (na Windows najpierw zatrzymaj działające procesy skillsync, także serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.9.1`.
2. Uruchom ponownie procesy działające na starym kodzie: serwery `skillsync dashboard serve` i `skillsync prototype serve` oraz usługę watch (`skillsync-ctl restart`, Linux).

## Przejście 2.8.2 → 2.9.0

Wydanie MINOR (sekcja **Breaking** to „None.”). Nowe: indeks lekcji warstwy z kluczem `entries:` zamiast `lessons:` nie jest już po cichu
czytany jako pusty — `skillsync layers check` zgłasza `lessons-index-key` i kończy się `FAIL`, `doctor` zgłasza błąd, `route` zwraca
ostrzeżenie w `warnings`, a `link` ostrzega i działa dalej; warstwa z poprawnym kluczem nie widzi zmiany. Poprawione: `dashboard serve`
oddaje po zakończeniu obsługę sygnałów zatrzymania; na Windows kolejne komendy (m.in. `readiness`, zapisy plików prototypu, magazyn
`feedback`, `prototype question migrate`, pliki warstwy z `push`) ponawiają chwilową odmowę podmiany pliku czytanego przez działający
serwer. Zmiany tylko w testach: diagnostyka testu logowania `ui-verify a11y`, krótszy test czasu renderera, odporność testów LAN na
znikający adres. Skill `bugfix` mówi, co zrobić z planem poza projektem z manifestem. Warstwy `core` i `core-en` mają nadal `core_min: 2.8.1`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.9.0` (na Windows najpierw zatrzymaj działające procesy skillsync, także serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.9.0`.
2. Sprawdź warstwy: `skillsync layers check` — `lessons-index-key` oznacza indeks lekcji z kluczem `entries:`; zmień go na `lessons:`.
3. Uruchom ponownie procesy działające na starym kodzie: serwery `skillsync dashboard serve` i `skillsync prototype serve` oraz usługę watch (`skillsync-ctl restart`, Linux).

## Przejście 2.8.1 → 2.8.2

Wydanie PATCH (sekcja **Breaking** to „None.”). Poprawione: na Windows zapis statusu planu lub specu (przyciski Historii i GO na Kokpicie,
`plan archive|approve`, `spec approve`), linia zamknięcia planu i rekord checkpointu ponawiają chwilową odmowę systemu, gdy działający
`dashboard serve` czyta ten sam plik (wcześniej: błąd 500 „Błąd serwera” albo błąd komendy). Test czasu renderera Kokpitu nie pada już
na sprzątaniu pamięci po wcześniejszych testach. Warstwy `core` i `core-en` mają nadal `core_min: 2.8.1`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.8.2` (na Windows najpierw zatrzymaj działające procesy skillsync, także serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.8.2`.
2. Uruchom ponownie procesy działające na starym kodzie: serwery `skillsync dashboard serve` i `skillsync prototype serve` oraz usługę watch (`skillsync-ctl restart`, Linux).

## Przejście 2.8.0 → 2.8.1

Wydanie PATCH (sekcja **Breaking** to „None.”). Poprawione: indeks wiedzy z kluczem listy drugiego rodzaju (`entries:` w indeksie lekcji
albo `lessons:` w indeksie domeny) nie jest już po cichu czytany jako pusty. `skillsync doctor` zgłasza błąd na tym `index.yaml`
z oczekiwanym i znalezionym kluczem, a `skillsync route` działa dalej i zwraca opcjonalne pole `warnings` z tą samą przyczyną.
Warstwy `core` i `core-en` mają `core_min: 2.8.1`: najpierw zaktualizuj generator, potem warstwy.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.8.1` (na Windows najpierw zatrzymaj działające procesy skillsync, także serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.8.1`.
2. `skillsync doctor` w projektach: błąd klucza indeksu wiedzy naprawiasz, zmieniając klucz listy na `lessons:` (indeks lekcji) albo `entries:` (indeks domeny).
3. Uruchom ponownie procesy działające na starym kodzie: serwery `skillsync dashboard serve` i `skillsync prototype serve` oraz usługę watch (`skillsync-ctl restart`, Linux).

## Przejście 2.7.0 → 2.8.0

Wydanie nie ma zmian niezgodnych (sekcja **Breaking** w `CHANGELOG.md`: „None.”). Warstwy `core` i `core-en` mają `core_min: 2.8.0`:
najpierw zaktualizuj generator, potem warstwy. Dwie zmiany zachowania warto znać przed aktualizacją (reszta w [CHANGELOG](../CHANGELOG.md)):

- **`ui-verify` `a11y`: wyniki dawnych przebiegów mogą się zmienić.** Strona UNVERIFIED może teraz skończyć PASS lub FAIL (kod wyjścia 3
  → 0 lub 1), FAIL może stać się UNVERIFIED (1 → 3), a wyjątek dla dawnego FAIL, który jest teraz UNVERIFIED, daje `exception-unused`
  (0 → 3). Kody wyjścia werdyktów i ich reguły są bez zmian; doszły kody raportu `state-indicator-elsewhere`, `dom-changed`
  i `text-not-hidden`. Projekt z `ui-verify` w CI: po aktualizacji przejrzyj wyjątki (`exception-unused`) i strony UNVERIFIED.
  Konsument JSON, który waliduje zamknięty zbiór kodów, dopisuje te trzy.
- **`prototype ids --check` odrzuca ekran z `id` spoza wzorca serwera** (np. `~`): nowe pole `invalidScreens`, wynik FAIL. Dotąd ten
  przypadek przechodził, choć serwer nie przyjmował dla takiego ekranu komentarzy, akceptacji ani przywracania. Zmień `id` na pasujące
  (zalecane `sN`) i popraw odnośniki `#...` oraz `data-goto`; `ids --fix` tylko ostrzega, `iterate` i `restore` innego ekranu kończą
  się ostrzeżeniem.

Przeniesienie modułów nie zmienia CLI, formatów, kodów wyjścia ani zachowania: moduły `attribution`, `leakguard` i `winacl`
leżą w pakiecie `skillsync_workflow/security/`. Stare nazwy importu (`skillsync_workflow.attribution`, `skillsync_workflow.leakguard`,
`skillsync_workflow.winacl`) działają do 2.10.x i dają ten sam obiekt co nowe nazwy; usunięte zostaną najwcześniej w 2.11.0. Własny kod
w Pythonie przepnij przed 2.11.0, np.:

```python
from skillsync_workflow.security import leakguard
```

1. **Zatrzymaj procesy na starym kodzie:** na Linuksie `skillsync-ctl stop` (w checkoucie repo), a serwery
   `skillsync dashboard serve` i `skillsync prototype serve` przez `skillsync servers stop --all`.
2. **Zainstaluj pakiet** (tag `v2.8.0`) i, jeśli używasz warstwy `core` z tym tagiem, zaktualizuj ją:
   ```bash
   uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.8.0
   skillsync layers update core --ref v2.8.0
   skillsync pull
   ```
3. **Projekty:** przeniesienie modułów nie zmienia wygenerowanych haków ani ustawień, a manifest, klucze i ścieżki artefaktów są bez
   zmian, więc samo nie wymaga `skillsync link`; uruchom go, jeśli chcesz dostać nowe teksty skilli z warstwy. Silnik istniejącego prototypu
   (`prototype.css`) zostaje na starej wersji, dopóki go nie zaktualizujesz: numer „Ramka N” przy ramce bez podpisu w widoku mobilnym
   pojawia się dopiero po `skillsync prototype migrate <projekt> <slug> --dry-run`, potem bez `--dry-run`. To zmiana opcjonalna, wyglądu
   ramek bez podpisu; zaakceptowane ekrany zostają ważne.
4. **Uruchom ponownie zatrzymane procesy:** na Linuksie `skillsync-ctl start`, potem `skillsync dashboard serve` i
   `skillsync prototype serve`, jeśli ich używasz.

Cofnięcie: tag `v2.7.0` (`uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.7.0`, `skillsync layers update core --ref v2.7.0`).
Wydanie nie zmienia formatów danych, więc nic poza tym nie wymaga cofnięcia; prototyp po `prototype migrate` działa także ze starszym
generatorem (historia skrótów silnika zostaje w `prototype.json`).

## Przejście 2.6.0 → 2.7.0

Zmiany niezgodne dotyczą Kokpitu (sesje, hasła, kontrakt dla hostów) i dwóch importów z rdzenia. Przeczytaj sekcję
**Breaking** w `CHANGELOG.md`, potem wykonaj:

1. **Zatrzymaj procesy na starym kodzie:** na Linuksie `skillsync-ctl stop` (w checkoucie repo), a serwery
   `skillsync dashboard serve` i `skillsync prototype serve` przez `skillsync servers stop --all`.
2. **Zainstaluj pakiet i warstwę core** (tag `v2.7.0`):
   ```bash
   uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.7.0
   skillsync layers update core --ref v2.7.0
   skillsync pull
   ```
   Warstwy `core` i `core-en` mają `core_min: 2.7.0`: najpierw zaktualizuj generator, potem warstwy.
3. **Odśwież projekty:** `skillsync link <projekt>` (albo `skillsync link` bez ścieżki), żeby dostać nowe haki. W istniejących prototypach zaktualizuj silnik
   (`sync` go nie rusza): `skillsync prototype migrate <projekt> <slug> --dry-run`, potem bez `--dry-run`. Od 2.6.0 zmieniły
   się w nim komunikaty o haśle.
4. **Uruchom ponownie zatrzymane procesy:** na Linuksie `skillsync-ctl start`, potem `skillsync dashboard serve` i
   `skillsync prototype serve`, jeśli ich używasz. Sesje Claude Code uruchom od nowa, bo haki czytają przy starcie.

### Konto `approver` loguje się do makiet (zmiana bezpieczeństwa)

`prototype serve` i `dashboard serve --single-origin` przyjmują hasło konta z rolą `approver`. Sesja nie ma uprawnień `approver`,
ale skrypty prototypów mogą przechwycić wpisane hasło, a nim da się dać zgody na Kokpicie. Jeśli nie chcesz tego ryzyka, trzymaj
`approver` na osobnym koncie i nie wpisuj jego hasła na makietach. Po aktualizacji uruchom serwery od nowa; konto z hasłem do
zmiany najpierw ustawia je na Kokpicie albo przez `skillsync prototype user passwd <projekt> <e-mail> --password-prompt`. Przed aktualizacją przeczytaj
[security](security.md#hasło-approver-na-originie-makiet-przyjęte-ryzyko). Po cofnięciu aktualizacji zmień hasła kont `approver`, które wpisywano na makietach, i zakończ ich sesje
(`skillsync prototype user logout <projekt> <e-mail>`).

### Sesje Kokpitu nie wygasają

Sesja `dashboard serve`, także konta z rolą `approver`, nie kończy się już z czasem ani z bezczynności i przeżywa restart
serwera. `prototype serve` i `dashboard serve --single-origin` mają limity jak dotąd. Sesję kończy wylogowanie, zmiana
hasła, usunięcie konta albo:

```bash
skillsync prototype user logout <projekt> <e-mail>
```

Jeśli strona słucha poza loopback albo z komputera korzystają inne osoby, przeczytaj przed aktualizacją przyjęte ryzyko:
[security](security.md#trwałe-sesje-kokpitu).

### Hasło może mieć jeden znak

Nowe hasło musi być niepuste, także na koncie z rolą `approver` (było co najmniej 10 i 14 znaków). Dotyczy to Kokpitu,
`prototype serve` i `skillsync prototype user`, bo plik kont jest wspólny. Istniejące hasła
działają bez zmian. O siłę hasła dba teraz właściciel konta.

### Hosty Kokpitu

Dotyczy tylko programów, które kopiują assety skilla `dashboard` albo stylują renderer własnym CSS:

- skopiuj nowe `dashboard-render.js` i `app.css`; przy własnym CSS przejmij wszystkie zmienione reguły `app.css`, bo układ
  strony jest nowy (klasy i identyfikatory opisuje `library/skills/dashboard/SKILL.md`);
- przy własnym katalogu tekstów dodaj 38 nowych kluczy `ui.*` (żaden nie zniknął): porównaj
  `DashboardRenderer.defaultTexts` z wersją z 2.6.0. Brakujący klucz pokazuje wbudowany tekst polski;
- skopiuj oba pliki opisów, `descriptions.json` i `descriptions.en.json`;
- strona nie ma dymków ani sekcji „Pojęcia”; `hideTip()` można dalej wołać, nic nie robi;
- opcja renderera `skipUnchanged: true` pomija rysowanie niezmienionego statusu. Jest opcjonalna; bez niej host rysuje
  każdą aktualizację jak dotąd.

### Usunięte nazwy w rdzeniu

Dotyczy tylko własnego kodu w Pythonie, który importuje moduły rdzenia. `common.load_layer_project` i
`common.as_layerset` już nie istnieją. Importuj je z nowego miejsca:

```python
from skillsync_workflow.project_context import load_layer_project, as_layerset
```

Stary import kończy się `ImportError`, a odczyt `common.<nazwa>` błędem `AttributeError`.

### Cofnięcie do 2.6.0

Zatrzymaj procesy jak w punkcie 1, zainstaluj tag `v2.6.0` i uruchom je ponownie:

```bash
uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.6.0
skillsync layers update core --ref v2.6.0
skillsync pull
skillsync link <projekt>
```
 2.6.0 trzyma sesje w pamięci i nie czyta katalogu
`sessions/` obok pliku kont, więc wszyscy logują się od nowa. Usuń ten katalog w każdym projekcie: inaczej ponowna aktualizacja ożywi sesje,
których w międzyczasie nic nie zakończyło.

## Przejście 2.5.0 → 2.6.0

Zmiana granic modułów rdzenia nie zmienia zachowania, formatów, kodów wyjścia ani komunikatów. Przy aktualizacji trzeba zrobić
cztery rzeczy: zatrzymać działające procesy, zainstalować, uruchomić je ponownie i przepiąć dwa importy.

1. **Przed aktualizacją zatrzymaj procesy na starym kodzie.** Na Linuksie usługę watch: `skillsync-ctl stop` w checkoucie repo.
   Serwery: `skillsync dashboard serve` i `skillsync prototype serve`. `skillsync servers list` pokazuje działające serwery,
   `skillsync servers stop --all` je zatrzymuje (szczegóły w [cli](cli.md), `servers`). Powód: działający proces ma w pamięci
   moduły z 2.5.0. Gdy pliki na dysku są już z 2.6.0, proces dociąga nowe moduły i miesza je ze starymi: może wtedy paść
   `ImportError` przy leniwym imporcie albo działać dwie różne klasy `LockTimeout` i `LayerError`, których stare `except` nie łapie.
2. **Zainstaluj pakiet i warstwę core** (tag `v2.6.0`):
   ```bash
   uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.6.0
   skillsync layers update core --ref v2.6.0
   skillsync pull
   ```
   Warstwy `core` i `core-en` mają `core_min: 2.6.0`: najpierw zaktualizuj generator, potem warstwy.
   Dane (config maszyny, checkouty warstw, `.skillsync/` w projektach) nie zmieniają formatu i nie wymagają migracji.
3. **Uruchom ponownie zatrzymane procesy:** na Linuksie `skillsync-ctl start`, potem `skillsync dashboard serve` i
   `skillsync prototype serve`. Procesy startują na nowym kodzie.
4. **Przepnij importy przestarzałe w 2.6.0.** `common.load_layer_project` i `common.as_layerset` nadal działają, bo `common` oddaje je
   leniwie, ale są przestarzałe i znikają w 2.7.0. Importuj je z `project_context`:
   ```python
   from skillsync_workflow.project_context import load_layer_project, as_layerset
   ```
   Test, który podmienia te nazwy w `common`, przechodzi pusto: podmieniaj je w `project_context`. Pozostałe re-eksporty zostają
   także w 2.7.0: `layers.LayerError`, `layers.add_layer_argument`, `layers.config_path`, `maintenance.resolve_profile_skills`
   oraz `prototype_server.FileLock`, `LockTimeout`, `LockUnavailable`, `PrototypeServerError`, `retry_transient` i `LOCK_TIMEOUT`.
5. **Stare nazwy modułów testów działają do 2.7.x włącznie.** Moduły `test_run`, `test_gate`, `test_events`, `test_reports` i
   `test_adapters` leżą w `skillsync_workflow/testing/`. Import ze starą nazwą (`skillsync_workflow.test_run` itd.) daje ten sam
   obiekt co nowa nazwa (`skillsync_workflow.testing.test_run`). Stare nazwy zostaną usunięte najwcześniej w 2.8.0, więc przed przejściem na 2.8.0
   skrypty i własne narzędzia trzeba przepiąć na `skillsync_workflow.testing`. Ten punkt nie wymaga działania przed
   aktualizacją do 2.6.0.

**Cofnięcie do 2.5.0.** Zatrzymaj procesy jak w punkcie 1, potem `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.5.0`
i `skillsync layers update core --ref v2.5.0`, na końcu `skillsync pull` i uruchom procesy ponownie. Dane zostają bez zmian.

## Przejście 2.4.0 → 2.5.0

Zmiany widoczne dla projektów i skryptów (żadna nie wymaga migracji; istniejących plików i commitów nic nie przepisuje):

1. Manifest `language: en`: nowe commity przed iteracją prototypu, komentarz w nowym `project.css` i tytuły ekranów z `question add --screen` są po angielsku. Tytuł ekranu nie zależy już od języka maszyny: przy manifeście `pl` albo bez klucza jest polski także na maszynie `language: en`.
2. Błędy systemowe w JSON i HTTP komend `dashboard*`, `prototype*`, `status`, `plan approve`, `spec approve` mają postać `NAZWA: Description`: skrypt, który szukał tekstu błędu, przepnij na `status` i `code`.
3. Serwer prototypów dopisuje linię `skillsync:serve url=<url>`; program wykrywający adres może czytać ją zamiast linii `Serwer prototypów: …`.
4. `run.parseWarnings[]` ma `segmentCode`; czytaj go zamiast `segment` ([dashboard-contract](dashboard-contract.md)).
5. Warstwy `core` i `core-en` mają `core_min: 2.5.0`: najpierw zaktualizuj generator, potem warstwy.

### Knowledge budgets

Wiedza i lekcje nie zmieniają kodów wyjścia i nie wymagają zmian w projekcie. Lekcje dobrane samym tagiem są domyślnie ograniczone.

- **Limity.** `route` zwraca domyślnie co najwyżej 12 lekcji dobranych samym tagiem i 32768 B tych lekcji (`tag_lessons` i `tag_lessons_bytes` w `workflow.knowledge.budgets`). Lekcje dobrane przez `paths` zawsze zostają. Pominięte są w `lessons_omitted`, a `note` podaje ich liczbę.
- **Klucze przywracające listę z 2.4.0.** W manifeście projektu (albo w warstwie) ustaw `workflow.knowledge.budgets.tag_lessons: 0` i `tag_lessons_bytes: 0`. Wartość 0 wyłącza limit; `record_bytes` i `bootstrap_bytes` też przyjmują 0.
- **Ostrzeżenia `doctor`.** Nowe ostrzeżenia to: rekordy ponad budżet, suma bootstrap ponad limit, martwe globy w `paths`, pliki poza indeksem, `paths` we frontmatterze różne od indeksu, lekcje zastąpione lub wycofane, które nadal są routowane, oraz statusy w dziennikach. Nie zmieniają `status` ani kodu wyjścia.
- **Kroki migracji** (każdy w osobnym commicie): (1) `doctor` podaje listy; (2) historia idzie do `docs/archive/<rodzaj>/`, a w rekordzie zostaje stan i odsyłacz; (3) wpis indeksu przeniesionego pliku znika razem z przeniesieniem; (4) plik bez wpisu dostaje wpis albo idzie do archiwum; (5) martwe globy i `paths` we frontmatterze są poprawiane; (6) rekordy duże z natury dostają wyjątek w `workflow.knowledge.budgets.exceptions` z powodem. Mieszany stan wersji jest bezpieczny.

### Powrót do 2.4.0

Nowe elementy w plikach to: `journal`, `retired` i `superseded_by` w `index.yaml`, `workflow.knowledge.budgets` w manifeście, katalog `docs/archive/` oraz `moved_to` we frontmatterze zaślepek. Wersje 2.3.0 i 2.4.0 je ignorują: na projekcie po migracji `route` zwraca te same rekordy, a `doctor` te same uwagi co przed nią (sprawdzone na Linuksie).

## Przejście 2.3.0 → 2.4.0

### Blokada „GO implement” dla planu o złym formacie (Breaking)

`plan approve`, przycisk „GO implement” Kokpitu, `approvals record` ze słowem „GO implement” i `readiness --plan` (plik z `docs/plans`)
odmawiają planowi `draft`, który łamie reguły formatu F1–F6 (status z listy, linia `Przebieg:`, tabela kroków z `Id`, dokładnie jeden `## Progress`,
niepuste `TESTY` i `Wersja i changelog`). Odmowa to `BLOCKED` (kod 2) z kodem `plan_format` i pełną listą naruszeń; plik i wpis zgody zostają bez zmian.
Dotyczy to także szkicu `draft (czeka na GO implement)` i planu bez linii `Status:` albo ze słowem spoza listy. Plany `approved`, `in_progress`, `done` i `archived`
nie są sprawdzane; wyłącznika nie ma, a `doctor` zgłasza te naruszenia tylko jako ostrzeżenia.

Co zrobić przed aktualizacją:

1. Plany `draft`, które mają jeszcze dostać „GO implement”, sprawdź `skillsync plan check <projekt> <plik>`; komenda wypisuje wszystkie naruszenia z linią i sposobem poprawy.
2. Krótkie plany i briefy (np. z `bugfix`) muszą mieć tabelę kroków z kolumną `Id`, sekcje `TESTY` i `Wersja i changelog` oraz `## Progress` jako ostatnią sekcję; `## Wynik` stoi nad nią.
3. Nowe plany zakładaj przez `skillsync plan new <projekt> <slug> [--spec PLIK]`: szkielet jest w języku projektu i przechodzi kontrolę po wypełnieniu miejsc `<…>`.

Starszy generator nie ma komend `plan new` i `plan check` i niczego nie blokuje; plany z `plan new` są dla niego zwykłymi planami. Szczegóły: [cli](cli.md#plan-new-i-plan-check).

### Język per maszyna

Config maszyny ma nowy klucz najwyższego poziomu `language: pl|en` ([configuration](configuration.md#język-maszyny-language)). Z wartością `en` Kokpit, serwery
i komunikaty są po angielsku, a `link` bierze angielskie skille, role i instrukcje z warstwy `core-en` z checkoutu rdzenia, bez `layers add` i `layers use`.
Bez klucza dobór języka i warstw jest jak w 2.3.0; zmiany niżej oznaczone **(Breaking)** dotyczą także maszyn bez klucza.

#### Pola JSON po angielsku (Breaking)

- Pola tekstowe wyników `--json` generowane przez rdzeń (`reason`, `message`, `notice`, `findings`, `warning`, `warnings` i podobne) są po angielsku przy każdym
  języku maszyny i manifestu. Przy manifeście `language: pl` były po polsku, m.in. odmowy `dashboard url|detach|serve`, raporty `prototype`, ostrzeżenia
  `status`, `plan approve` i `spec approve`.
- Wyjątki: `lang`, `texts` i zdania statusu `dashboard show --json` są w języku efektywnym; `specLine`, `answerLine`, linia akceptacji i `line` oferty czatu
  są w języku maszyny autora (to wiersze do zapisania w specu albo wpisania w czacie).
- Skrypty dopasowują `status` i `code`, nie treść zdań.
- Odpowiedzi HTTP serwera (`error`) nie są wynikiem komendy: są w języku serwera.
- Wartości nie-zdaniowe: nazwa grupy testów bez grupy to `other tests` (`groups[].name` w `dashboard --json`), a goły `PASS`/`FAIL` w `test-run` ma nazwę
  `(unnamed)`. Skrypty dopasowujące `(bez nazwy)` albo `pozostałe testy` przechodzą na te wartości.
- `layers migrate --json` (także `--finish`) nie ma klucza `preview`: niósł cały config maszyny z `default_password`. Plan zmian jest w `changes`. Gdy agent
  albo człowiek zapisał lub udostępnił taki raport (2.0.0–2.3.0), a config ma hasło domyślne, zmień je.

#### Komunikaty CLI i odmowy haków po angielsku

- Linie `[warn]` i `[error]` na stderr (np. `link`, `instructions`, `doctor`, `layers`, `retro`) i teksty wyjątków są po angielsku przy każdym `language`.
- Odmowy haków `guard-commands`, `guard-generated`, `session-context`, `check-closure` i `check-tests` są po angielsku. Decyzje, kod wyjścia 2 i wzorce
  dopasowania bez zmian.
- Etykieta segmentu paska statusu: `sesja:` → `session:`.
- Skrypty nie mogą dopasowywać tych tekstów; dopasowują kod wyjścia, `status` i `code`.

#### Konsola dashboard i prefiksy

- Konsola `dashboard serve` pisze stałe linie kodu po angielsku (np. `project <root> → <url>  (Ctrl+C stops)`, `consent from the network: …`) i linie
  z katalogu tekstów w języku efektywnym.
- Prefiks `WARNING:` stałych linii kodu nie jest tłumaczony. Linie z katalogu `pl` zaczynają się od `UWAGA:`, z katalogu `en` od `WARNING:`.
- Przy `language: pl` konsola miesza więc linie polskie z angielskimi.
- Odmowa `dashboard url|serve|detach|stop` na stderr zaczyna się od kodu odmowy (`{code}: …`).
- Linia `Serwer prototypów: <url> (Ctrl+C kończy)` nie jest tłumaczona: czytają ją programy do wykrycia portu.

#### Raport readiness, checklisty i pliki generowane

- `readiness.md` jest w języku maszyny autora: klucz `language` configu maszyny, potem manifestu, potem `pl`. Tokeny `Readiness:`, `Data:` i `Plan-sha:` są
  takie same w obu językach.
- Checklisty `review.core`, `review.risks`, `review.prototype` i `review.ui_evidence` w `workflow/defaults.yaml` są po angielsku; `required_sections`
  i `risk_sections` bez zmian.
- `.skillsync/map.md` idzie za językiem maszyny (`map --check` tego nie sprawdza), a `docs/README.md` z `skillsync knowledge init` za językiem manifestu.
  Istniejącego `docs/README.md` komenda nie nadpisuje.

#### `push`: nowe konflikty (Breaking)

`push` kończy się `[conflict]` i kodem 2, bez zapisu, gdy nie da się ustalić, skąd pochodzi zmieniony plik: właściciel jest tylko do odczytu (także dołączona
`core-en`), zestawu warstw kompozytu nie da się odtworzyć, kompozyt nie ma wpisu w rejestrze albo plik zaczyna się preambułą innego zestawu. Linia `[info]`
pod konfliktem mówi, gdzie leży edycja i co zrobić ([layers-authoring §8](layers-authoring.md#8-przeniesienie-zmian-z-projektu-do-warstwy)).

W trybie kopii `[conflict]` (kod 2, bez zapisu) dostaje też zmieniony plik roli albo skilla śledzony w gicie, którego wersja w **indeksie** nie jest kopią
zrobioną przez `link` (także gdy git nie umie tego powiedzieć): plik mógł przyjść przez `git pull` albo zostać zacommitowany ręcznie. Dotąd `push` wysyłał
go do warstwy. Zmianę przenieś do warstwy ręcznie; gdy ma wrócić wersja z warstwy, usuń plik roli albo cały katalog skilla
i uruchom `skillsync link` (lokalne zmiany przepadają; sam `link` zmienionej kopii nie nadpisuje).
Niezacommitowana edycja śledzonej kopii idzie do warstwy jak dotąd tylko wtedy, gdy w indeksie leży kopia z `link`: po `link`, który odświeżył
śledzoną kopię, najpierw zacommituj odświeżenie, a potem edytuj. Nadal idą do warstwy, także gdy przyszły przez `git pull`: nowy plik w śledzonym
skillu, niezacommitowane ręczne nadpisanie kopii i plik za dowiązanym katalogiem nadrzędnym (np. dowiązane `.claude`).

#### Pliki we wspólnym repozytorium

- Plik śledzony w gicie (albo taki, który może do niego trafić) powstaje w języku klucza `language` **manifestu**, niezależnie od języka maszyny; plik ignorowany
  ma język maszyny. Manifest bez klucza: pliki śledzone powstają z reguł warstw jak w 2.3.0.
- Dodanie klucza `language` do manifestu zmienia pliki śledzone przy następnym `link`; usunięcie klucza przywraca poprzednie reguły. Ustal to w zespole przed włączeniem.
- **Jednorazowa zmiana:** manifest z jawnym `language: pl` przy warstwie `core-en` wybranej ręcznie w `layer_rules`: plik śledzony zmienia się raz na polski, a `link` o tym ostrzega.
- Zespół z różnymi wersjami rdzenia i manifestem `en`: starszy rdzeń nie zna dołączonej warstwy i wygeneruje plik po polsku, nowszy po angielsku. Zaktualizujcie
  wszystkie maszyny albo na starszych dodajcie ręczną regułę z `core-en`.
- Pliki, które komendy zapisują do repozytorium jako treść projektu, idą za językiem manifestu, nie maszyny: szablon `docs/README.md` z `knowledge init` wybiera `pl`
  albo `en` z manifestu; komunikat commita prototypu i komentarz w `project.css` są po polsku. `.skillsync/map.md` (ignorowana przez git) idzie za językiem maszyny.

#### Włączenie języka angielskiego na maszynie

1. Checkout rdzenia w configu zapisany jako `path: <checkout>` z `subdir: library`. Starsza forma `path: <checkout>/library` bez `subdir` nie widzi `layers/core-en`:
   `link` i `doctor` ostrzegają i podają linię naprawy, a skille zostają polskie.
2. Gdy config ma `isolation.allowed_layers`, dopisz do listy `core-en`.
3. `skillsync language set en` (zapisuje klucz w configu maszyny); przy nowej instalacji to samo robi `skillsync setup --language en`.
4. `skillsync link` (wszystkie projekty albo `skillsync link <projekt>`).
5. Uruchom ponownie `skillsync-ctl restart` (Linux) oraz serwery `skillsync dashboard serve` i `skillsync prototype serve`: czytają klucz przy starcie.

#### Powrót do starszej wersji po `language: en`

Kolejność ma znaczenie:

1. Na **nowej** wersji wykonaj `skillsync language set pl`, potem `skillsync link` w projektach.
2. Dopiero potem zainstaluj starszą wersję i wykonaj `skillsync link`.

Po instalacji starszej wersji uruchom najpierw jej `link`, a dopiero potem `doctor`: przed `link` `doctor` kończy się `BLOCKED` (kod 2) `Path escapes project: .github/skills/…/SKILL.md`.

Bez kroku 1 starsza wersja przepina skille w `.claude` i `.github`, ale linki Codexa `.agents/skills/*` zostają na `core-en`: `link` pisze
`[conflict] Preserving external skill symlink`, a `doctor` kończy się błędem `Foreign installed skill symlink`. Naprawa po fakcie: usuń wskazane dowiązania
w `.agents/skills/` i wykonaj `skillsync link`. Sam klucz `language` starsza wersja ignoruje bez komunikatu (sprawdzone na 2.1.0 i 2.3.0); nie czyta i nie usuwa
`composed/.projects.lang.json` ani katalogu `composed/.en/`.

## Przejście 2.2.0 → 2.3.0

Wydanie jeszcze niewydane: MINOR z nowym skillem `milestone`, komendami `skillsync milestone …` i `skillsync dashboard attach|detach`, polami milestone'ów w `status` i na Kokpicie. **Zmiana zachowania w MINOR** (sekcja **Breaking** w `CHANGELOG.md`): zakładki worktree na Kokpicie są dołączane jawnie.

### Zakładki worktree dołączane jawnie

- Po aktualizacji i restarcie `skillsync dashboard serve` niedołączone worktree znikają z paska zakładek (są pod „pokaż wszystkie” z powodem „niedołączony”), a ich plany także z „Historii”. Zgody w takim worktree wymagają zakładki: bez niej strona ich nie przyjmuje.
- Dołączenie: `skillsync dashboard attach <katalog>` (katalog główny worktree) albo wznowienie planu przez `feature`; karty `dispatch` dołączają swój worktree po `ASSIGN`. `dashboard serve` uruchomione w katalogu pokazuje go do końca życia serwera. Odłączenie: `skillsync dashboard detach <katalog>`; strona mówi wtedy o zakładce, że worktree został „usunięty albo odłączony”.
- Aktywność: czas modyfikacji znacznika `.skillsync/dashboard-attach` liczy się jako aktywność worktree, a powtórzone `attach` odświeża tylko ten czas. Stary worktree nieaktywny dłużej niż `dashboard.worktrees.inactive_days` (domyślnie 7 dni) wraca więc na pasek po ponownym `attach`; bez niego trafia pod „pokaż wszystkie” z powodem `inactive`. Cudzy znacznik z prawem zapisu dostaje oba czasy (dostępu i modyfikacji) na teraz; bez prawa zapisu komenda kończy się `BLOCKED marker_failed`.
- Pasek zakładek jest rysowany także przy jednej zakładce, gdy są worktree pod „pokaż wszystkie”, projekt ma milestone'y (pozycja „Milestone'y”), wybrana zakładka zniknęła albo `?tab=` wskazuje nieznaną zakładkę; w obu trybach.
- Powrót do wyboru zakładek jak w 2.2.x i starszych: `dashboard.worktrees.mode: auto` w manifeście **głównego** katalogu; znaczniki `.skillsync/dashboard-attach` można usunąć bez skutków.
- Rdzeń 2.2.x i starszy nie zna klucza `mode`: `serve` kończy się `BLOCKED`, a działający serwer odmawia zapisów zgód w zakładkach worktree (główny katalog zapisuje dalej). Dodaj klucz dopiero, gdy wszystkie maszyny projektu mają 2.3.0.

### Milestone'y (bez kroków obowiązkowych)

- Nowe pliki i pola są opcjonalne: projekt bez `docs/milestones/` i bez linii `Milestone:` w planach nie widzi zmian w `status`, `dashboard show` ani na stronie.
- Skill `milestone` nie jest towarzyszem `feature` ani częścią profilu: projekt, który go chce, dopisuje `milestone` do `skills` manifestu i uruchamia `skillsync link`. Biblioteka ze skillem wymaga rdzenia 2.3.0 (`core_min`); sesja, której `skillsync` nie zna komendy `milestone`, traktuje gotowość paczki jako „niezweryfikowane”.
- Rdzeń 2.2.x i starszy ignoruje katalog `docs/milestones/`, plik `docs/releases.md`, linię `Milestone:` w planie i klucz `workflow.milestones.tracker.done_states`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.3.0` (na Windows najpierw `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.3.0`.
2. `skillsync link <projekt>` w projektach (skille `dashboard`, `feature`, `dispatch` opisują `dashboard attach`).
3. Restart serwerów `skillsync dashboard serve`, potem `skillsync dashboard attach <worktree>` dla worktree, które mają mieć zakładkę (albo `mode: auto` po aktualizacji wszystkich maszyn).

## Przejście 2.1.0 → 2.2.0

Wydanie MINOR z nowymi domyślnymi odmowami (sekcja **Breaking** w `CHANGELOG.md`): blokada odczytu plików z sekretami (także kopii i archiwów katalogów domowych, w tym całego `~`), ostrzejsza granica publikacji w `delivery.mode: direct` z limitem 32 katalogów po `cd`, bramka skanu sekretów widząca `git push` w podstawieniach i warunek gita dla zapisu ustawień. Reguły i granice: [security](security.md#pliki-z-sekretami).

### Zmiany niezgodne wstecz i co zrobić

| Nr | Zmiana | Kogo dotyczy | Co zrobić |
|---|---|---|---|
| 1 | Agent nie odczyta plików z sekretami (`.env`, `.envrc`, `.npmrc`, `*.credentials.json`, `ConnectionString.config`, katalogi domowe jak `~/.ssh`) narzędziami Claude Code ani komendami z tabeli haka; `SKILLSYNC_GUARD_EXCEPT` tej odmowy nie zdejmuje | każdy projekt z Claude Code | używaj pliku wzorcowego (`*.example`); gdy agent musi czytać dany plik projektu, właściciel dopisuje `hooks.secret_allow` albo `hooks.guard_secrets: off` i uruchamia `link` |
| 2 | Agent nie utworzy ani nie zmieni takiego pliku narzędziem edycji | jak wyżej | `cp .env.example .env` przechodzi; treść uzupełnia człowiek |
| 3 | Przy włączonym sandboxie hosta podprocesy mogą stracić dostęp do `.env`, `~/.ssh`, `~/.npmrc`; `set -a; . ./.env` nie działa | sesje z sandboxem | ładuj token przez `direnv` przed startem sesji albo wyłącz blokadę |
| 4 | W `delivery.mode: direct` zwykły push na `main`, `master`, `develop` albo `delivery.base`, gdy cel nie jest bazą ani bieżącą gałęzią roboczą, jest odmową (także `--all`, `--branches`, `:`, `refs/heads/*`; także po zmianie gałęzi w tej samej komendzie: `git switch main && git push origin main`). Komenda z ponad 32 katalogami-kandydatami po `cd` ma odmówiony każdy `git push` (w każdej dostawie) | projekty `direct`; limit katalogów każdy projekt z Claude Code | push na bazę przechodzi; na inną gałąź chronioną tylko po poleceniu użytkownika: `SKILLSYNC_GUARD_EXCEPT='polecenie: „…”' <komenda>` (wymuszony push wyjątku z cytatem nie wymaga); `git switch` i `git push` jako osobne komendy; `git push` osobną komendą, bez serii `(cd …);` |
| 5 | Kopie, archiwa i przeniesienia (`cp`, `mv`, `install`, `rsync`, `scp`, `tar`, `zip`) katalogów z listy domowej (`~/.ssh`, `~/.aws`, `~/.azure`, `~/.config/gh`, `~/.config/gcloud`, nadrzędnego `~/.config`), `~/.kube`, `~/.docker`, `~/.nuget` i całego katalogu domowego (`~`, `$HOME`, ścieżka bezwzględna) oraz wysyłka chronionego pliku przez `git commit -F`, `gh … --body-file`, `gh … -F`/`--field nazwa=@plik` i `gh gist create` są odmawiane; kopia zapasowa całego `~` też (fałszywa odmowa) | każdy projekt z Claude Code | kopię wykonuje człowiek; podkatalogi (`~/.nuget/packages`, `~/.docker/contexts`) przechodzą |
| 6 | Cel względny usunięcia za `env -C`, `sudo -D` i `systemd-run --working-directory` jest odmawiany, a rozpoznane opcje opakowań (`env`, `nice`, `ionice`, `xargs`, `exec`, `time`, `systemd-run`, jednoznaczne skróty `sudo`) nie ukrywają komendy przed hakiem ([granice](security.md#granica-publikacji)) | komendy z opakowaniami | ścieżka bezwzględna albo `cd <katalog> && <komenda>` |
| 7 | Każdy zapis `.claude/settings.local.json` przez generator wymaga, żeby git ignorował plik tymczasowy; brak gita, błąd gita (np. niezaufany katalog) albo nieudany wpis w `.claude/.gitignore` wstrzymują zapis z ostrzeżeniem, także zapis haków | maszyny i projekty z niesprawnym gitem | napraw gita (np. `safe.directory`), potem `skillsync link`; plik ustawień tylko do odczytu też nie jest zapisywany |
| 8 | Bramka skanu sekretów liczy komendę złożoną z samego przekierowania wejścia (`< plik`) jak osobne polecenie: `gitleaks … && < plik; git push` jest odmową. Widzi też `git push` w `$(…)`, odwrotnych apostrofach, `bash -c`, `eval`, ciele heredoca z niecytowanym ogranicznikiem i celu przekierowania (do 4 poziomów): `gitleaks … \| tail; echo $(git push)` jest odmową | komendy łączące skan z pushem | połącz skan i push przez `&&` albo uruchom je osobno |

### Kroki

1. Zatrzymaj usługę watch i serwery (stary kod przepisałby hak bez blokady), potem rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.2.0` i `skillsync layers update core --ref v2.2.0`.
2. W projektach, które muszą czytać chroniony plik, dopisz `hooks.secret_allow` albo `hooks.guard_secrets: off`.
3. `skillsync link <projekt>` (albo bez ścieżki): dopisuje blok reguł, argumenty haka, `.claude/hooks/secret-files.json` i wpisy `.claude/.gitignore` (`hooks/secret-files.json`, `settings.local.json.skillsync-tmp*`). Plik ustawień śledzony przez git nie jest zapisywany.
4. Uruchom usługę watch (`skillsync-ctl restart`) i ponownie sesje Claude Code.
5. `skillsync doctor`. Po aktualizacji, a przed `link`, zgłasza błąd braku listy wzorców obok haka i ostrzeżenia o braku bloku i argumentów.

### Cofnięcie do wcześniejszej wersji

1. Ustaw `hooks.guard_secrets: off` w manifestach i uruchom `skillsync link`: znikają blok i argumenty haka.
2. Zatrzymaj `skillsync-watch`, zainstaluj wcześniejszą wersję, uruchom `link` i `skillsync-ctl restart`.
3. Starszy generator nie zna bloku. Jeśli został w `.claude/settings.local.json`, usuń ręcznie z `permissions.deny` odcinek od `Read(//skillsync-secrets/begin)` do `Read(//skillsync-secrets/end)` włącznie, zostawiając własne reguły.

### Akceptacja prototypu słowem w czacie sesji

Nowa droga akceptacji prototypu: oferta `skillsync prototype accept <projekt> <slug> --offer` i zapis linii użytkownika
`accept <projekt> --chat "<linia>"` ([prototypes](prototypes.md#akceptacja-słowem-w-czacie-sesji), granice: [security](security.md#akceptacja-prototypu-słowem)).
Klucz manifestu `prototype.chat_accept` jest domyślnie `true`, ale droga działa dopiero z `prototype.chat_acceptor` w configu maszyny.

**Zmiana niezgodna wstecz (Breaking).** Operacja `accept` z `via: chat` (pola `quote` i `offerId`) w `comments.json` jest nowa. Wersja 2.1.0
wobec takiego pliku (zachowanie sprawdzone testem; starszych wersji nie sprawdzano):

| Działanie w starszej wersji | Wynik |
|---|---|
| odczyt dziennika | plik jest czytany; autorem akceptacji jest „agent”, akceptujący nie trafia do listy osób |
| `prototype gate` | akceptacja jest uznana (PASS) z `via: chat`, ale z `who: agent` zamiast akceptującego |
| `unaccept` | akceptujący nie cofnie jej sam (403); cofa tylko konto `developer` |
| sterownik scalania gita (`merge-comments --driver`) | konflikt (kod 2, plik A bez zmian), gdy rekord `via: chat` przychodzi z drugiej strony; gdy jest już po stronie A, samo scalanie (`merge_operations`) przechodzi (przez sterownik tego przypadku nie testowano) |
| `merge-comments <projekt> <slug> <plik>` | to samo scalanie co w sterowniku (`merge_operations`); całej komendy nie testowano |
| strona prototypów 2.1.0 i zapis nowej operacji przez 2.1.0 do takiego pliku | niepotwierdzone |

Kolejność aktualizacji, zanim ktokolwiek użyje słowa:

1. **Generator u całego zespołu i w CI na 2.2.0:** `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.2.0`
   (na Windows najpierw `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.2.0` i `skillsync link <projekt>`.
2. **Kopie silnika w repozytoriach:** `skillsync prototype migrate <projekt> <slug>` w każdym prototypie. `doctor` ostrzega
   o każdej kopii `prototype.js` starszej niż 2.2.0 (bez znacznika `data-proto-chat-offer`): taka strona nie pokaże oferty ani „(czat)”.
3. **Człowiek ustawia `prototype.chat_acceptor`** w configu maszyny ([configuration](configuration.md#pozostałe-klucze)); konto musi być
   w pliku kont głównego checkoutu, z rolą `acceptor` albo `developer`. `doctor` pokazuje stan drogi: „ready” znaczy, że config maszyny ma `chat_acceptor`; konto, jego rolę i prawa pliku kont sprawdza dopiero `--chat`.
4. Uruchom ponownie serwery prototypów i Kokpitu (kod z chwili startu) i sesje Claude Code (świeży hak po `link`).
5. Dopiero wtedy pierwsze użycie słowa.

Zespół, który nie chce tej drogi: `prototype.chat_accept: false` w manifeście. Odwrócenie: `chat_accept: false` i usunięcie
`chat_acceptor`; zapisane już akceptacje cofa tylko `unaccept` na stronie.

Pozostałe zmiany zachowania:

- Argparse już nie wymaga `--by`: `accept` bez terminala kończy się `tty_required`, a przy terminalu bez `--by` JSON-em `BLOCKED` (exit 2) zamiast usage.
- Kokpit pokazuje jako autora akceptacji z terminala osobę z `who` (dotąd „agent”); nowe pola `acceptedVia` ([dashboard-contract](dashboard-contract.md#akcje-na-prototypach)) i `comments.acceptances` ([cli](cli.md#akceptacja-słowem-w-czacie-accept---offer-accept---chat)).
- `--offer` dopisuje `.skillsync/` do `.gitignore` projektu, gdy oferty nie ignoruje żaden wpis.
- Hak `guard-commands.py` przy wszystkich przełącznikach `off` czyta wejście: niepoprawne daje notę `blad hooka` na stderr (exit 0) zamiast ciszy.
- Reguła rdzenia i skille: agent uruchamia `prototype accept` tylko z `--offer` i z `--chat` po słowie użytkownika; sesja koordynująca nie daje
  i nie przekazuje akceptacji prototypu (dotychczasowe delegowanie akceptacji się kończy).

## Przejście 2.0.2 → 2.1.0

Wydanie MINOR z nowymi domyślnymi odmowami (sekcja **Breaking** w `CHANGELOG.md`): granica publikacji w haku `guard-commands.py`, granica zapisu `link` i węższe sprzątanie `.github/skills`. Reguły: [security](security.md#granica-publikacji), [architecture](architecture.md#granica-zapisu-w-projekcie). Nowość bez wpływu na istniejące instalacje: instalator `install.ps1` dla natywnego Windows ([installation](installation.md#szybka-instalacja-windows-natywny)); aktualizację na Windows zacznij od zatrzymania serwerów (`skillsync servers stop --all`).

### Zmiany niezgodne wstecz i co zrobić

| Nr | Zmiana | Kogo dotyczy | Co zrobić |
|---|---|---|---|
| 1 | Hak odmawia (sesja główna i podumysły): pusha wymuszonego na gałąź chronioną (`delivery.base`, `main`, `master`, `develop`), usunięcia gałęzi chronionej, pusha tagów, merge, release i zapisu na refy chronione | każdy projekt z Claude Code | wydanie, tag i merge tylko po jawnym poleceniu użytkownika, przez wyjątek `SKILLSYNC_GUARD_EXCEPT='<powód>' <komenda>` (prefiks stoi bezpośrednio przed odmawianą komendą; w liście komend obejmuje tylko pierwszą); dla merge powód z cytatem polecenia w „…” albo "…" (bez cytatu: odmowa); podumysł nie ma wyjątku |
| 2 | Projekt bez `delivery.mode` (albo z niepoprawnym blokiem) ma dostawę `pr`: zwykły push na gałąź chronioną jest odmawiany | projekty pushujące wprost na `main` | dopisz `delivery.mode: direct` i uruchom `skillsync link`; w `pr` zmiany trafiają na gałąź chronioną przez PR |
| 3 | Cel pusha nierozstrzygalny jest odmową w każdej dostawie | komendy łączące zmianę gałęzi lub konfiguracji z pushem, pushe bez refspec przy nietypowej konfiguracji | jawny refspec `źródło:cel` albo osobna komenda (przykłady niżej) |
| 4 | `link` (także `instructions`, `watch`, `pull`, `add`, `import`, `skills remove`) daje BLOCKED projektu (kod 2), gdy katalog zarządzany (`.github`, `.github/skills`, `.claude`, `.claude/hooks`, `.agents/skills`…) jest dowiązaniem poza projekt (także wiszącym) albo `.github/skills` wskazuje inny katalog | projekty z celowo dowiązanymi katalogami | zastąp dowiązanie zwykłym katalogiem (albo przenieś projekt), potem `skillsync link` |
| 5 | Zapis lub usunięcie przez dowiązanie wychodzące z projektu (plik haka, ustawienia, `.gitignore`, `.mcp.json`, plik w kopii skilla) jest odmawiany z `[error]`, kod 1 | projekty z dowiązanymi plikami generowanymi | zastąp dowiązanie zwykłym plikiem albo usuń je i uruchom `link` |
| 6 | `.github/skills` nie jest zarządzane w całości: usuwane są tylko nasze wpisy (dowiązanie, junction, plik gita w miejscu dowiązania, kopia ze stanu); obcy katalog lub plik zostaje z `[warn] Keeping …` | projekty z własnymi katalogami w `.github/skills` | usuń albo przenieś wpis ręcznie, jeśli ma zniknąć; wpis pod nazwą skilla z listy, różny od źródła, daje `[error]` i kod 1 („przenieś albo usuń”); identyczny ze źródłem jest przejmowany |
| 7 | Kopia skilla (tryb kopii) z podkatalogiem dowiązanym poza projekt: zapis i usunięcie odmówione, kod 1, kopia zostaje | projekty w trybie kopii z takim dowiązaniem | usuń dowiązanie z kopii (albo całą kopię) ręcznie i uruchom `link` |

### Komendy odmawiane i wyjście z każdej

| Komenda | Reguła | Wyjście |
|---|---|---|
| `git switch -c x && git push -u origin HEAD` | cel nierozstrzygalny (zmiana gałęzi i konfiguracji przed pushem) | `git switch -c x && git push -u origin x:x` albo dwie osobne komendy |
| `git checkout feat && git push` | cel nierozstrzygalny | `git push origin feat:feat` albo osobna komenda `git push` po przełączeniu |
| `cd "$(git rev-parse --show-toplevel)" && git push` | cel nierozstrzygalny (katalog `cd` nieznany) | jawny refspec albo `cd` z literalną ścieżką |
| `git push` przy `remote.origin.push=HEAD` (albo innym `remote.<r>.push`, `push.default=matching`, `remote.<r>.mirror`) | cel nierozstrzygalny | `git push origin feat:feat` |
| `cd` zagnieżdżone (`if …; then cd x; fi; git push`, `{ cd x && git push; }`, podpowłoka, `cd` do katalogu tworzonego w tej komendzie), `sudo git push` | push oceniany w każdym katalogu-kandydacie: push na gałąź chronioną albo cel nierozstrzygalny | `cd x && git push` bez bloku, jawny refspec albo osobna komenda; przy `sudo git push` tylko jawny refspec |
| `gh release create`, `git push --tags`, `git push origin v1.0.0`, `gh pr merge` | release i refy, push tagów, merge | tylko na jawne polecenie użytkownika: `SKILLSYNC_GUARD_EXCEPT='<powód>' <komenda>`, z prefiksem bezpośrednio przed odmawianą komendą (po `cd x &&`, nie przed `cd`); merge: `SKILLSYNC_GUARD_EXCEPT='polecenie: „scal PR 12”' gh pr merge 12` |
| `git push --force origin main` | push wymuszony | wyjątek jak wyżej, po jawnym poleceniu użytkownika |

Wyłączenie granicy: `hooks.publish_boundary: off` i `skillsync link`.

### Pozostałe zmiany

- **MCP:** domyślny serwer w `.mcp.json` ma przypiętą wersję (`chrome-devtools-mcp@1.14.0`); `link` podmienia wpis pod nazwą domyślną tylko, gdy jest równy dawnemu domyślnemu (`@latest`); zmieniony przez użytkownika zostaje. Odwrócenie nie przywraca dawnego wpisu.
- **`.gitignore`:** śledzone `.github/.skillsync.yaml` i `.mcp.json` nie są już dopisywane; istniejący wpis zostaje. `doctor` zgłasza śledzony `.mcp.json`, który jest ignorowany: usuń wpis z `.gitignore` albo plik z indeksu (`git rm --cached`).
- **Role `mechanic` i `test-runner`** traktują treść plików, logów, diffów, wyjścia testów i cytowaną obcą treść jako dane (po `link`).

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.1.0`, potem `skillsync layers update core --ref v2.1.0`.
2. Przy projektach bez `delivery.mode`, które pushują wprost na bazę: dopisz `delivery.mode: direct`.
3. `skillsync link <projekt>` w projektach (albo bez ścieżki): dopisuje argumenty haka, podmienia dawny wpis MCP. Kod 2 albo 1: popraw układ według tabeli wyżej. Projekt BLOCKED (albo z odmową zapisu ustawień lub pliku haka) zostaje przy starym wpisie haka, bez granicy publikacji, dopóki układ nie zostanie poprawiony i `link` nie przejdzie.
4. Uruchom ponownie sesje Claude Code (hosty wczytują haki przy starcie), usługę watch (`skillsync-ctl restart`) i serwery.
5. `skillsync doctor`: dryf argumentów haka i zła wartość `hooks.publish_boundary` są ostrzeżeniami.

### Motyw prototypów (klucze opcjonalne)

Nowe klucze `prototype.theme` są opcjonalne i domyślnie wyłączone:
`dark_selectors` (dodatkowe ciemne selektory `<tag>[data-theme="dark"]`), `dark_media` (ciemny `@media (prefers-color-scheme: dark)`),
`map` (aliasy nazw silnika na nazwy tokenów aplikacji) i `app_css` (drugi arkusz motywu, kopiowany jako `app-theme.css`).
Bez nich `tokens.css`, `theme.css`, `index.html`, raporty i kody wyjścia są takie jak w 2.0.x. Opis kluczy: [manifest](manifest.md#sekcja-prototype),
zasady motywu: [prototypes](prototypes.md#motyw).

1. **Cały zespół na rdzeniu co najmniej 2.1.0, zanim włączysz któryś z kluczy.** Na maszynach i w CI uruchamiających `prototype sync`, `migrate` albo `init`:
   - starszy rdzeń ostrzega o nieznanym kluczu i ignoruje go;
   - generuje `tokens.css` bez aliasów `map` i bez ciemnych bloków z `dark_selectors` i `dark_media`, więc `prototype sync` na starej wersji cofa motyw;
   - nie zna `app-theme.css`: `sync --check` go nie sprawdza, a widok pokazowy go nie poda.
2. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.1.0` (na Windows najpierw zatrzymaj działające procesy skillsync, także serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.1.0`.
3. `skillsync link <projekt>` w projektach, żeby skille `prototype` i pozostałe generowane pliki były aktualne.
4. **Włączanie `app_css` w istniejącym prototypie.**
   - Dodaj `app_css` do sekcji `prototype.theme` w manifeście, ścieżka do pliku w repo.
   - `skillsync prototype migrate <projekt> <slug> --dry-run`: w polu `acceptance` widać `lost` (liczbę ekranów z utraconą akceptacją) i listę `screens`.
   - Jeśli `<head>` nie ma linku `theme.css` (wzorzec: `<link rel="stylesheet" href="theme.css">` po `tokens.css`), dopisz go ręcznie. Bez niego `migrate` odmawia przed zapisem.
   - `skillsync prototype migrate <projekt> <slug>`: tworzy `app-theme.css` z nagłówkiem generatora i dopisuje `<link rel="stylesheet" href="app-theme.css">` zaraz po linku `theme.css`. Drugie uruchomienie niczego nie zmienia.
   - `skillsync prototype sync <projekt> --check`: PASS, jeśli nie ma innych rozbieżności.
   - Akceptacje ekranów z pola `lost` są unieważnione. Ponowną akceptację daje człowiek (Kokpit albo `skillsync prototype accept` w terminalu).
5. **Zmiany `dark_selectors`, `dark_media` i `map` też unieważniają akceptacje**, bo zmieniają `tokens.css`. Liczbę pokazuje `migrate --dry-run`. Sam `sync` jej nie liczy.
6. **Restart procesów na starym kodzie:** `skillsync prototype serve` każdego projektu, Kokpit (`skillsync dashboard serve`), także na maszynie z pokazem (`skillsync prototype serve --demo`). Serwer trzyma kod z chwili startu.
7. **Widok pokazowy** (`serve --demo`) poda plik `app-theme.css` także projektowi bez klucza `app_css`, jeśli w prototypie leży plik o tej nazwie. To jedyny wyjątek od zasady „bez nowych kluczy nic się nie zmienia”: sprawdź, czy taki plik nie jest twoim plikiem, zanim włączysz pokaz.
8. **Wycofanie (rollback) ręcznie.**
   - Usuń z manifestu klucze `dark_selectors`, `dark_media`, `map` i `app_css`, które chcesz wycofać.
   - W `index.html` każdego prototypu usuń link `<link rel="stylesheet" href="app-theme.css">` i usuń plik `app-theme.css`. Silnik nie robi tego sam i nie zgłasza, że klucza już nie ma.
   - `skillsync prototype sync` (bez `--check`), żeby odtworzyć `tokens.css` i `theme.css` bez usuniętych wpisów. Wycofanie zmienia pliki prototypu, więc akceptacje ekranów też wygasają.
   - Powrót do 2.0.x jest możliwy po tych krokach. Starszy rdzeń pomija `app-theme.css` w `sync --check`, a widok pokazowy go nie poda.
9. Poprawki bez kroków po stronie użytkownika: skill `prototype` (`references/style.md`, `references/theme-check.md`) i komunikaty PL/EN.

### Plany `approved` z ukończoną pracą

`skillsync status` i `doctor` zgłaszają plan `approved`, którego wszystkie pozycje `## Progress` są odhaczone i co najmniej jedna nie jest krokiem aktu (`akt I`, `akt II`, `A-I`, `A-II`); plan czekający na „GO implement” z samymi krokami aktów nie jest zgłaszany. Stare plany w tym stanie zaczną być zgłaszane (`needsHuman: closure`, a `doctor` ostrzeże o niezamkniętym planie `approved`); to tylko ostrzeżenie, nic nie jest blokowane (hak Stop nadal dotyczy tylko `in_progress`). Zgaszenie: zamknij przebieg (Wynik, `retro-quality`, `skillsync checkpoint --final`, `Status: done`), albo ustaw `Status: done` i zarchiwizuj plan (`skillsync plan archive <projekt> <plik>`). Plik planu nie jest zmieniany.

## Przejście 2.0.0 → 2.0.1

Wydanie PATCH (sekcja **Breaking** to „None.”). Poprawione: skille `agent-runtime-pitfalls` i `pr-run` każą uruchamiać `skillsync` bezpośrednio, a nie przez `/usr/bin/python3` (przy instalacji uv kończyło się to `ModuleNotFoundError`); blok Azure DevOps w `pr-run` używa zainstalowanego `skillsync` i nie potrzebuje `SKILLSYNC_DIR`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.0.1` (na Windows najpierw zatrzymaj działające procesy skillsync, także serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.0.1`.
2. `skillsync link <projekt>` w projektach (albo `skillsync link` bez ścieżki), żeby skille były aktualne.

## Przejście 2.0.1 → 2.0.2

Wydanie PATCH (sekcja **Breaking** to „None.”). Poprawione: na Windows odczyty plików prototypu ponawiają chwilową odmowę systemu przy podmianie pliku (listy i Kokpit, serwer prototypów, znacznik pytań w galerii); `plan-fresh` i ostrzeżenia o id kroków czytają `## Progress` także wtedy, gdy przed nim stoi `## Kroki` albo `## Steps`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.0.2` (na Windows najpierw zatrzymaj działające procesy skillsync, także serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v2.0.2`.
2. Uruchom ponownie procesy działające na starym kodzie: serwery `skillsync dashboard serve` i `skillsync prototype serve` oraz usługę watch (`skillsync-ctl restart`, Linux).

## Przejście 1.21.0 → 2.0.0

Wydanie MAJOR, z wersji 1.21.0 (z 1.20.x i starszych najpierw przeczytaj wcześniejsze sekcje). Niżej każda zmiana niezgodna wstecz z krokiem migracji,
potem szczegóły, tabela losu flag i kolejność kroków.

### Zmiany niezgodne wstecz i co zrobić

| Nr | Zmiana | Kogo dotyczy | Co zrobić |
|---|---|---|---|
| 1 | Zgody z Kokpitu daje tylko zalogowana sesja konta z rolą `approver`; nie ma tokenu (`X-Approve-Token`, `#zgoda=`, `tokenId` w `/healthz`) ani portu zgód 5141 | każdy, kto zatwierdzał ze strony; skrypty i hosty wysyłające token | załóż konto `approver` (niżej), zaloguj się na stronie; usuń wysyłanie tokenu i adresy z `#zgoda=`; zatrzymaj stare serwery |
| 2 | Zgoda `CP` i `READY` niesie `branch`, `target`, `mode` i `base`; serwer z kilkoma zakładkami wymaga `tab` | własne klienty `POST /api/approve` | wysyłaj `branch`, `target`, `mode` i `base` (`delivery.base`) z pokazanej oferty (klucze muszą być w ciele, wartość może być `null`; brak klucza: 400; zmiana wartości: 409 `delivery_changed`) i `tab` (brak przy kilku zakładkach: 400); klient wysyła też nagłówki `X-Status-Board: 1`, `Sec-Fetch-Site: same-origin`, `Origin` równy adresowi strony, `Content-Type: application/json` i `X-Skillsync-CSRF` |
| 3 | `dashboard serve --allow-proxy-headers` nie startuje; `--trust-proxy` bez listy proxy nie startuje (także w `prototype serve`) | serwer za odwrotnym proxy | zamień na `--trust-proxy --proxy-address ADRES` (proxy z TLS) |
| 4 | `--approve-bind` i `--approve-host` bez portów są BLOCKED | skrypty i usługi uruchamiające stronę | usuń te flagi albo podaj `--approve-port M` (tryb dwóch gniazd); nasłuch i nazwy strony ustawiają `--read-bind` i `--read-host` |
| 5 | Nowe sesje: inne ciasteczko (`SameSite=Strict`), zmiana hasła kończy sesje, sesja z `login-link` bez ról `approver`/`acceptor`/`developer`, hasło po HTTP z sieci nie działa (403 `secure_connection_required`), chyba że `--allow-plain-login`, które wpuszcza tylko konta `commenter` i `expert` | wszyscy użytkownicy serwera prototypów i strony | zaloguj się ponownie; do akceptacji i akcji deweloperskich loguj się hasłem, nie linkiem; z sieci użyj TLS: proxy z `--trust-proxy --proxy-address ADR`, które dodaje `X-Forwarded-For` i `X-Forwarded-Proto: https`, albo tunelu |
| 6 | Konto z rolą `approver`: hasło od 14 znaków, wpisywane w terminalu (`--password-prompt`); logowanie tylko na origin Kokpitu (od 2.7.0 także na originie prototypów, bez uprawnień `approver`: [Przejście 2.6.0 → 2.7.0](#przejście-260--270)) | zakładający konta | nadaj rolę poleceniem z `--password-prompt --confirm-mixed-fleet`; wszystkie maszyny używające tego pliku kont podnieś do 2.0.0 (starszy rdzeń odrzuci plik) |
| 7 | Nowa definicja planu „porzuconego” i akcja `abandon` w `GET /api/history` (pole `restoreTo`) | hosty rysujące Historię; plany `approved` bez postępu | host traktuje nieznaną akcję jak brak akcji; plan, który ma zostać, wznów albo odznacz w nim krok (szczegóły niżej) |
| 8 | Parametr operacji `delivery` o nazwie `pat` albo `pwd` (także członem nazwy: `github_pat`, w camelCase: `githubPat`) jest odrzucany | konfiguracje operacji `delivery` z takimi parametrami | usuń parametr z operacji; poświadczenie przekaż zmienną środowiskową |
| 9 | `dashboard serve --prototype-port` to teraz port drugiego originu serwera strony, a nie port zewnętrznego serwera prototypów do sprawdzania; porty zakazane (w tym 4445) i 5141 są odrzucane, a `prototype.port` manifestu nie steruje zakładką startową | skrypty z `--prototype-port 4445` albo z portem działającego `prototype serve` | usuń flagę (domyślnie port strony plus 2) albo podaj wolny port spoza listy zakazanych; osobnego `prototype serve` obok strony nie potrzeba |
| 10 | Czytelnik bez sesji dostaje zredagowany widok strony i originu prototypów: pseudonimy zamiast loginów i adresów, nazwy zamiast ścieżek bezwzględnych (np. `project.path` w `/api/status`) | hosty i skrypty czytające `/api/status` bez logowania | nie polegaj na ścieżkach i loginach w odpowiedzi anonimowej; pełne dane daje zalogowana sesja albo `skillsync dashboard show` na maszynie |
| 11 | Serwer prototypów (`prototype serve` i origin strony) odmawia żądań service workera (403 `service_worker_refused`) | prototypy rejestrujące service worker | usuń rejestrację z prototypu; jeśli była potrzebna do pokazu, serwuj ten prototyp innym serwerem |
| 12 | `dashboard serve --read-host '*'` bez `--read-port` jest BLOCKED (tryb domyślny) | skrypty z `--read-host '*'` bez portów | usuń `*` albo podaj `--read-port N` |
| 13 | `prototype user add` bez `--account` odmawia (`account_required`), gdy pseudonim z adresu (część przed `@`) jest już zajęty | zakładający konta, których pseudonim koliduje z istniejącym | podaj `--account PSEUDONIM` |
| 14 | Origin prototypów (nowy w 2.0.0) słucha tam, gdzie strona, czyli domyślnie na każdym interfejsie; komentarze i API pytań czyta anonim z sieci (pod pseudonimami) | zespoły, które chcą podglądu tylko z tej maszyny | `dashboard serve --read-bind 127.0.0.1` albo `dashboard.local_only: true` (lub `--local-only`, które odrzuca peery spoza loopbacku) |
| 15 | Reguła zgód dla agentów (po `skillsync link`) jest ostrzejsza dla wpisów strony: `CP`/`READY` pozwala wypchnąć tylko pokazany commit (brudne drzewo albo inny HEAD = pytanie, bez nowego commita) i jest jednorazowe; przy wpisie strony `GO plan`/`GO implement` liczy się najnowszy wpis dla pliku, a sam status `approved` nie wystarcza, gdy `shaAfter` się różni. Tylko gdy padłoby pytanie „dokąd oddać” (`direct`, brak linii `Oddanie:`, baza inna niż robocza), odpowiada na nie cel pokazany przy `CP` ze strony; linię `Oddanie:` agent zapisuje po pushu i commituje lokalnie bez pusha (przy `specs.tracked: false` ponawia migawkę) | każdy, kto daje zgody ze strony | przed `CP`/`READY` na stronie poczekaj na commit pracy; po zmianie dokumentu albo nowym commicie zatwierdź ponownie |

Co się zmienia:

- **Zgody nie mają tokenu.** Nie ma nagłówka `X-Approve-Token`, adresu z `#zgoda=`, pola `tokenId` w `/healthz` ani gniazda zgód na porcie 5141. Zgodę (`GO plan`, `GO implement`, `CP`, `READY`) daje zalogowana sesja konta z rolą `approver` na Kokpicie, lokalnie albo przez TLS, bez drugiego hasła. Stary adres z tokenem przestaje działać, a klient, który wysyła token, dostaje odmowę.
- **Jeden domyślny port: 5140.** `dashboard serve` bez flag portów otwiera jedno gniazdo strony (każdy interfejs; odczyt dla wszystkich, zgody przez sesję `approver`). Port 5141 nie jest już używany. Serwer starszej wersji zajmujący 5140 albo 5141 blokuje start (`legacy_server`): zatrzymaj go przed uruchomieniem nowego.
- **Ponowne logowanie.** Sesje mają nową nazwę ciasteczka (zawiera rodzaj źródła i identyfikator serwera), `SameSite=Strict`, a każdy użytkownik loguje się ponownie na stronie. Zmiana hasła kończy wszystkie sesje konta.
- **Konto `approver`:** hasło co najmniej 14 znaków, wpisywane w terminalu (`--password-prompt`). Bez tej flagi polecenie nadania roli kończy się błędem. Nadanie roli zmienia format pliku kont, więc starszy serwer lub rdzeń odrzuci cały plik: polecenie wymaga `--confirm-mixed-fleet`, a wycofanie to usunięcie roli.
- **Sesja `approver`** wygasa po 2 h bez zapisu i najpóźniej po 12 h. Logowanie działa tylko na origin Kokpitu (nie w `prototype serve` ani w samodzielnym pliku). Tam konto `approver` nie zmienia też hasła. Od 2.7.0 konto loguje się także na originie prototypów, ale bez uprawnień `approver` ([Przejście 2.6.0 → 2.7.0](#przejście-260--270)).
- **Zgoda `CP` i `READY` niesie `branch`, `target`, `mode` i `base`** (`delivery.base`) z ekranu. Gdy wartości się zmieniły, zgoda jest odrzucana (409 `delivery_changed`); brak któregokolwiek klucza w ciele to 400 (wartość może być `null`). Serwer z więcej niż jedną zakładką worktree odrzuca zgodę bez pola `tab` (400).
- **Audyt:** każda zgoda trafia do `.skillsync/prototype/run/audit.jsonl` (konto, źródło, słowo, ścieżka, sha); odmowy też, ale powtarzane są składane i ograniczane na źródło (`suppressed`). Zgoda, której wiersza audytu nie da się zapisać, nie jest zapisana (503 `audit_unavailable`).
- **Wpisy `approvals.jsonl`** dostają pola `by`, `role` i `session`. Anonimowy czytelnik `/api/status` widzi tylko `word`, `at`, `sha`, `source`, `target` i `planState`.

- **Prototypy mają własny origin na serwerze strony** (port strony plus 2; `--prototype-port`, `--prototype-url`, a `--single-origin` łączy je ze stroną kosztem izolacji i zgód). Port 5141 jest odrzucany także jawnie. Żądania rejestrujące service workera na originie prototypów dostają 403. Otwórz w zaporze albo tunelu także ten drugi port, jeśli prototypy ogląda się z innej maszyny.
- **Proxy a kanoniczny adres:** za proxy z `--public-url` zachowaj `Host` albo ustaw `--trust-proxy --proxy-address ADRES` z nagłówkami `X-Forwarded-*`. Proxy, które przepisuje `Host` bez tych nagłówków, nie zapętla przekierowania 302 (strona się wyświetla), ale logowanie i zgody przez nie nie działają.
- **Czytelnik bez sesji dostaje zredagowany widok:** pseudonimy zamiast loginów i adresów, nazwy zamiast ścieżek bezwzględnych; treść dokumentów i wyniki testów zostają jawne ([security](security.md)). Origin prototypów słucha tam, gdzie strona, więc komentarze czyta z sieci anonim (pod pseudonimami); ogranicz to `--read-bind 127.0.0.1` albo `--local-only`. `prototype serve` nie redaguje widoku.
- **Parametr operacji `delivery` o nazwie `pat` albo `pwd`** (także jako człon nazwy, np. `github_pat`, albo w camelCase, `githubPat`) jest odrzucany jak `token` i `password`: poświadczenia pochodzą ze środowiska. Maska sekretów zna te nazwy wszędzie; na Windows nie rozpoznaje nazw zmiennych środowiskowych w camelCase ([security](security.md)).

Jak człowiek zakłada konto `approver` (z katalogu projektu):

1. `skillsync prototype user add <projekt> <e-mail> --role approver --password-prompt --confirm-mixed-fleet` (`<projekt>` to katalog projektu, argument pozycyjny; hasło co najmniej 14 znaków wpisane w terminalu, bez terminala polecenie kończy się błędem; w `--role` można dać kilka ról po przecinku; gdy pseudonim z adresu jest zajęty, dodaj `--account PSEUDONIM`).
2. Dla istniejącego konta: `skillsync prototype user roles <projekt> <e-mail> --role approver --password-prompt --confirm-mixed-fleet` (hasło zostaje zastąpione, a konto dostaje obowiązkową zmianę hasła). Do tej zmiany każde żądanie zapisu tego konta, także zgoda, dostaje 403 `password_change_required`: zmień hasło na Kokpicie (co najmniej 14 znaków), potem zgody działają.
3. Zaloguj się na Kokpicie (`http://127.0.0.1:5140/`, lokalnie) tym kontem i zatwierdzaj z przycisków. Nie przekazuj hasła przez argumenty polecenia ani w czacie.

Tabela losu flag `dashboard serve` (zgodnie z parserem i `dashboard_ports.resolve`):

| Flaga | Los w 2.0.0 |
|---|---|
| `--read-bind ADR` | działa: adres jedynego gniazda strony (tryb domyślny) albo gniazda odczytu (`--read-port`); z `--port` = BLOCKED; z samym `--approve-port` = BLOCKED |
| `--read-host NAZWA` | działa: dodatkowa nazwa `Host` strony, także w trybie domyślnym; `'*'` = BLOCKED poza gniazdem odczytu (`--read-port`) |
| `--approve-bind ADR` | BLOCKED bez `--approve-port` (zgody idą tym samym portem co strona); z `--approve-port` działa; w trybie domyślnym klucz `dashboard.approve_bind` nic nie zmienia i `serve` wypisuje ostrzeżenie: usuń klucz albo podaj `--approve-port M` |
| `--approve-host NAZWA` | BLOCKED bez portów (z podpowiedzią `--port N --approve-host` albo `--approve-port M --approve-host`); z `--port` i z `--approve-port` działa; `'*'` = BLOCKED. Zgoda z sieci po HTTP dostaje odmowę `consent_context`, więc zdalnie zgody idą przez TLS |
| `--approve-port M` | działa jako jawny tryb dwóch gniazd; zgody na tym gnieździe przez sesję `approver`, bez tokenu; z `--no-approvals` = BLOCKED |
| `--no-approvals` | działa: strona tylko do odczytu, zgody odmawiane (403 `approvals_disabled`); z `--approve-port` = BLOCKED |
| `--allow-proxy-headers` | usunięta: każde użycie = BLOCKED (kod 2). Za odwrotnym proxy z TLS: `--trust-proxy` z `--proxy-address ADRES` |
| `--host H` | bez portów = BLOCKED; z `--port N` zmienia adres nasłuchu; z `--read-port` przesuwa tylko gniazdo odczytu |
| `--port N` | działa jako tryb jednego portu (domyślnie `127.0.0.1`); nie łączy się z `--read-port`, `--approve-port`, `--read-bind`, `--approve-bind` |
| `--read-port N`, `--approve-port M` | działają jako jawny tryb dwóch gniazd; podajesz numery sam; bez tokenu |

Nowe flagi `dashboard serve`: `--allow-remote-approvals` (zgody z innej maszyny bez TLS, tylko w zaufanej sieci; nie pozwala na sesję `approver` po HTTP z sieci), `--allow-plain-login` (konta `commenter` i `expert` mogą logować się przez HTTP z sieci; nigdy `approver`), `--local-only` (odrzuca każdego peera spoza loopbacku), `--trust-proxy` i `--proxy-address` (zaufane proxy; lista jest wymagana, bez niej serwer nie startuje), `--secure-cookies` (ciasteczko `Secure`, za TLS), `--public-url` (adres strony widziany w przeglądarce za proxy), `--prototype-url` (adres prototypów, cel przekazania sesji), `--prototype-port` (port originu prototypów, domyślnie port strony plus 2), `--page-port` (port jedynego gniazda trybu domyślnego, domyślnie 5140) i `--single-origin` (prototypy na originie strony: bez izolacji i bez zgód ze strony).

`dashboard url` (bez `--port`) zwraca adres bez tokenu. Flagi `--read`, `--lan`, `--all-tabs`, `--json` i `--host` działają jak wcześniej. `approvals_disabled` oznacza serwer z `--no-approvals`, a nie brak tokenu.

Kroki:

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v2.0.0` (na Windows najpierw zatrzymaj działające procesy skillsync), potem `skillsync layers update core --ref v2.0.0`.
2. Zatrzymaj wszystkie `skillsync dashboard serve` i `skillsync prototype serve` działające na starym kodzie, także te z `--no-approvals` (adresy z tokenem przestają działać).
3. Sprawdź flagi w skryptach i usługach: `--allow-proxy-headers`, `--approve-bind` i `--approve-host` bez portów oraz `--read-host '*'` bez `--read-port` są teraz BLOCKED (zob. tabelę). Skrypty wysyłające zgody `CP` i `READY` dopisują `branch`, `target`, `mode` i `base`. Konto `approver` nadane przez `user roles` wymaga zmiany hasła (zob. „Jak człowiek zakłada konto”).
4. Uruchom `skillsync dashboard serve` ponownie. Otwórz stronę, zaloguj się kontem `approver` i wyślij ponownie zgody, które są jeszcze potrzebne. Zgody zapisane przed aktualizacją zostają w `approvals.jsonl`.
5. `skillsync link` w projektach (w trybie kopii odświeża skille `dashboard`, `dispatch` i pozostałe generowane pliki).

### Zamknięcie przebiegu i plany porzucone

[Dowód zamknięcia w planie](workflow.md#dowód-zamknięcia-w-planie-linia-zamknięcie) i [plan porzucony](workflow.md#plan-porzucony):

1. `skillsync link` w projektach: odświeża kopię haka `check-closure.py`, który czyta linię `Zamknięcie:` (w trybie dowiązań odświeża się sama). Do czasu `link` hak jej nie zna.
2. Planów nie trzeba migrować: plan `done` bez linii `Zamknięcie:` jest oceniany po lokalnym śladzie przebiegu. Linię dopisuje `skillsync checkpoint --final`; zacommituj ją razem z planem.
3. Restart `skillsync dashboard serve`, żeby strona dostała nowy renderer i nową regułę porzuconych planów.
4. Skrypty i hosty czytające `GET /api/history`: plan `approved` jest „porzucony” według [definicji](workflow.md#plan-porzucony) (14 dni, bez postępu i przebiegu), wiersz ma akcję `abandon` i pole `restoreTo`; nieznaną akcję traktuj jak brak akcji.

## Przejście 1.20.1 → 1.21.0

Wydanie MINOR (sekcja **Breaking** to „None.”). Nowe: GitLab (gitlab.com, ssh i https, także podgrupy): Kokpit pokazuje odnośnik repozytorium i gałęzi, a skill `pr-run` prowadzi merge request przez `glab` (draft, komentarz, ready, stan). Komend `glab` nie próbowano na żywo. Granica commitu podumysłu przepuszcza z `glab mr` tylko odczyt (`view`, `show`, `list`, `ls`, `diff`), a hook odmawia w każdej sesji zapisu `glab`, którego tekst ma quick action GitLaba (linia od `/słowo`). Pole `git.remote.host` statusu może mieć wartość `gitlab`; host Kokpitu, który je czyta, nie powinien traktować każdej innej wartości jako GitHuba.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.21.0` (na Windows najpierw zatrzymaj działające procesy skillsync, np. `skillsync servers stop --all`), potem `skillsync layers update core --ref v1.21.0`.
2. `skillsync link` w projektach: nowa wersja hooka `guard-commands.py` i skilli (w trybie symlinków skille odświeżają się same).
3. Projekty na gitlab.com: zainstaluj `glab` ([instalacja](installation.md#gitlab-narzędzie-glab)) i zaloguj się.

## Przejście 1.20.0 → 1.20.1

Wydanie PATCH (sekcja **Breaking** to „None.”). Poprawione: `skillsync servers stop` dla serwera Kokpitu z dwoma gniazdami (domyślne `dashboard serve`) wysyła jeden sygnał i podaje ten sam wynik dla obu portów; wcześniej drugi port bywał raportowany jako `refused` (kod 2), mimo że serwer się zatrzymał.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.20.1` (na Windows najpierw zatrzymaj działające procesy skillsync; przy aktualizacji z 1.20.0 `skillsync servers stop --all` może jeszcze zwrócić kod 2 dla serwera z dwoma gniazdami, więc sprawdź `skillsync servers list`), potem `skillsync layers update core --ref v1.20.1`.
2. Poza tym nic nie trzeba zmieniać.

## Przejście 1.19.0 → 1.20.0

Wydanie MINOR (sekcja **Breaking** to „None.”). Nowe: `skillsync servers list` i `skillsync servers stop` (lista i zatrzymywanie działających serwerów `dashboard serve` i `prototype serve`, bez tokenów w wyniku; kody stop: 0 zatrzymane, 1 nadal działa, 2 brak wyboru lub odmowa, 3 dry-run; `--force` tylko po kontroli tożsamości procesu); w `ui-verify a11y` dwie reguły opt-in: kontrast wskaźnika fokusu (WCAG 2.4.13) i kontrast elementów nietekstowych (WCAG 1.4.11). Poprawione: `theme_check.py` widzi atrybut `style` bez cudzysłowów (wcześniej fałszywy PASS) i daje kod 3, gdy jedynym wynikiem jest brak pomiaru; ten sam skrót konfiguracji `a11y` na Windows. W skillach `feature` i `dispatch` karta zapisuje szacunek `eta:` przed długą operacją.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.20.0` (na Windows najpierw zatrzymaj działające procesy skillsync, np. `skillsync servers stop --all`), potem `skillsync layers update core --ref v1.20.0`.
2. `skillsync link` w projektach w trybie kopii, żeby skille dostały nowe teksty.
3. Projekty, których prototypy mają `style=` bez cudzysłowów z twardymi kolorami, mogą zobaczyć FAIL kontroli motywu zamiast dotychczasowego PASS; to poprawka fałszywego wyniku, nie zmiana reguły.

## Przejście 1.18.0 → 1.19.0

Wydanie MINOR (sekcja **Breaking** to „None.”). Nowe: `db_snapshot.py verify` (sprawdza kopię bazy bez przywracania; kody 0 OK, 1 kopia uszkodzona lub niezgodna, 2 nie dało się sprawdzić, 3 dry-run albo brak `sqlcmd`) i `retro-scan --manifest`. Zmienione: `Status: in progress (…)` w planie jest czytane jako `in_progress`; `review-round freeze` bez `start` zapisuje bieg o nieznanym czasie (`measured: false`, `seconds: null` zamiast 0); `common.redact` maskuje też zmienne `…_PAT`/`…_PWD`, znaki formatujące Unicode i samotny CR. Poprawione: hak `guard-commands.py` odmawia `git push` po skanie połączonym przez `|`, `;`, `&` albo nową linię (bramką jest `&&` albo osobna komenda); wyjście skryptów na Windows w UTF-8; komunikat o zbyt dużym pliku stanu `dispatch`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.19.0` (na Windows najpierw zatrzymaj działające procesy skillsync), potem `skillsync layers update core --ref v1.19.0`.
2. `skillsync link` w projektach, żeby haki `guard-commands.py`, `check-tests.py`, `check-closure.py` i `statusline.py` dostały nowe wersje (w trybie dowiązań odświeżają się same).
3. Skrypty, które czytają pole `seconds` biegów podumysłów albo zakładają `0` dla `freeze` bez `start`, traktują teraz `null` jako „nie mierzono”.

## Przejście 1.17.0 → 1.18.0

Wydanie MINOR: jeden serwer Kokpitu na projekt git z zakładkami worktree i zakładką „Historia”. `schema: 1` JSON-a statusu bez zmian; dochodzą pola opcjonalne i nowe trasy, a zmienia się zachowanie `dashboard serve` i `dashboard url` (niżej).

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.18.0` (na Windows najpierw zatrzymaj działające serwery: `skillsync servers stop --all`), potem `skillsync layers update core --ref v1.18.0`.
2. **Zatrzymaj i uruchom ponownie `skillsync dashboard serve`.** Działający serwer trzyma kod z chwili startu: bez restartu nie ma zakładek, a strona nie dostaje nowego renderera. Adresy z tokenem sprzed restartu i tak przestają działać (token żyje do końca procesu).
3. W trybie kopii (bez dowiązań) `skillsync link` w projektach odświeża skopiowane skille `dashboard` i `dispatch` (w trybie dowiązań odświeżają się same). Obowiązkowe są tylko kroki 1 i 2.
4. Opcjonalnie: klucze `dashboard.worktrees.exclude` (lista ścieżek worktree, bezwzględnych albo względnych do głównego katalogu, które nie dostają zakładki) i `dashboard.worktrees.inactive_days` (liczba całkowita ≥ 1, domyślnie 7) w manifeście **głównego** katalogu; w configu maszyny te klucze są odrzucane. Worktree można też wykluczyć znacznikiem `.skillsync/no-dashboard`. Bez nich zachowanie jest domyślne i nic nie trzeba ustawiać.

Zmiany widoczne:

- **`dashboard serve` dopisuje się, zamiast startować drugi serwer.** W projekcie git, w którym działa serwer projektu, `serve` uruchomione bez żadnej flagi ustawień serwera (`--port`, `--read-port`, `--approve-port`, `--read-bind`, `--approve-bind`, `--read-host`, `--approve-host`, `--allow-proxy-headers`, `--no-approvals`, `--layer`, `--prototype-port`, `--host`, `--session-url`, `--poll`, `--verbose`) i bez `--standalone` nie otwiera gniazd: dopisuje katalog jako zakładkę, wypisuje jej adres (ostatnia linia stdout, kod 0) i obowiązują ustawienia działającego serwera. Skrypt karty, który po `serve` w worktree liczył na własny serwer i własne porty, dostaje adres zakładki istniejącego serwera. Dotychczasowe zachowanie (osobny serwer) zostaje dla `--standalone` i dla każdej z tych flag; podgląd z cudzą warstwą (`--port … --no-approvals --layer …`) działa jak dotąd. Nowe flagi `serve`: `--standalone`, `--json` i `--all-tabs` (dla człowieka; drukuje adresy wszystkich zakładek).
- **`dashboard url` w projekcie git** zwraca bez `--port` adres zakładki podanego katalogu na serwerze rodzaju `project` (`/?tab=<id>#zgoda=<id>.<token>`, tylko jej token). Gdy serwera projektu nie ma, odpowiada jedyny serwer tego katalogu (`standalone` albo starszej wersji) adresem jak dotąd; kilka takich serwerów to `ambiguous_server` (podaj `--port N`), a serwer projektu ma pierwszeństwo przed `standalone`. Nowe kody `BLOCKED`: `unknown_tab`, `worktree_rejected`, `worktree_excluded`, `tab_limit`, `registration_timeout` (tabela w [cli.md](cli.md#kody-blocked-serve-i-url)); skrypt wołający `url` bez `--port` działa jak dotąd.
- **Token ma postać `<id>.<token>`** i niesie zakładkę; serwer z wieloma zakładkami nie przyjmuje gołego tokenu (403). Zgoda z jednej zakładki nie zapisze się w innej.
- **Serwer 1.17.0 ignoruje pliki stanu schema 2 (zgodność w przód) i nie jest dopisywany.** Plik stanu serwera 1.18.0 ma `schema: 2`, a 1.17.0 czyta tylko `schema: 1` i nie usuwa cudzych plików, więc serwery obu wersji nie widzą się nawzajem (`dashboard url` z 1.17.0 daje `server_not_running` dla serwera 1.18.0); nie uruchamiaj ich równocześnie na tym samym katalogu. Gdy na portach domyślnych tego samego projektu działa jeszcze serwer 1.17.0, `serve` z 1.18.0 kończy się komunikatem z prośbą o jego zatrzymanie albo o `--standalone` na innych portach.
- **`GET /healthz` zwraca `{ok, version, serverId}` oraz, jak dotąd, `tokenId`** (skrót tokenu zakładki domyślnej; nie na gnieździe odczytu i nie bez zgód). `serverId` to losowy identyfikator procesu; klient 1.17 i nowy rozpoznają serwer każdy po swoim polu.
- **Lista „Plany historyczne” przeniesiona do zakładki „Historia”** (`/?tab=history`): znika z menu planów zakładki, ale tylko na serwerze z więcej niż jedną zakładką (serwer z jedną zakładką pokazuje menu jak dotąd); zakładka „Historia” pokazuje zakończone plany wszystkich zakładek projektu (podgląd planu jest tylko do odczytu, ale z przyciskami „Archiwizuj” (`done` → `archived`) i „Przywróć”) oraz [porzucone](workflow.md#plan-porzucony) plany `approved`; to samo robi CLI `plan archive|unarchive`. Zmiana statusu ze strony jest zapisywana w `.skillsync/audit/plan-status.jsonl` zakładki pod blokadą `.skillsync/locks/plan-status.lock`; blokada obejmuje też `plan archive|unarchive|approve` z CLI (zajęta po 5 s = `BLOCKED`).
- **Odczyt jest wspólny:** gniazdo odczytu pokazuje status, dokumenty i plany wszystkich zakładek projektu każdemu, kto widzi stronę (także przy `--read-bind 0.0.0.0`); ograniczeniem jest wykluczenie worktree.
- **Id zakładki na macOS i Windows** jest liczone z klucza ze składaniem wielkości liter i normalizacją NFC; dla katalogu, którego ścieżka jest w NFD, oznacza to nowe id, więc nowy token i nowy pin po aktualizacji (adresy zakładek z `dashboard url` sprzed restartu i tak przestają działać).
- **Nowe pola i trasy (addytywnie, `schema: 1`):** `worktrees[]` w `GET /api/status` serwera z więcej niż jedną zakładką, `GET /api/tabs` (pole `history` to wskazówka; licznik na pasku strony bierze `count` z `/api/history`, czytanego w tle co najwyżej raz na 60 s przy widocznej karcie), `GET /api/history`, `POST /api/plan-status`, parametr `?tab=<id>` tras strony i opcjonalne pole `worktree` w rekordzie `approvals.jsonl`. Konsument JSON-u ignoruje nieznane pola; pola zakładek opisuje [dashboard-contract.md](dashboard-contract.md).

## Przejście 1.16.1 → 1.17.0

Wydanie MINOR (sekcja **Breaking** to „None.”). Kokpit: zakładka „Pytania” ma dwie grupy (pytania do realizacji i do eksperta), a nagłówek pokazuje tryb dostarczania. Nowy skill `feature-explainer`. Hak Stop i `skillsync doctor` nie zgłaszają już planu `done`, którego przebieg prowadzono w innym checkoucie. `ui-verify` czeka na obrazy `loading=lazy` przed pomiarem kontrastu. Do tego `skillsync test-run` rozpoznaje `vstest.console` (także `cmd /c "vstest.console.exe …"`), czyta TRX z miejsc podanych w poleceniu (`/ResultsDirectory`, `/Logger:trx;LogFileName=`), a bez TRX liczby z bloku podsumowania konsoli (EN i PL); hak `guard-tests` zna ten program. **Nowa wartość pola `tool` w zdarzeniach testów: `vstest`** (bieg `vstest.console` wcześniej miał `unknown`). Konsument, który czyta zdarzenia testów (własny skrypt, raport, strona statusu spoza rdzenia), musi tę wartość znać albo traktować nieznane wartości `tool` jako opaque. Kody wyjścia i flagi `test-run` bez zmian.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.17.0` (na Windows najpierw zatrzymaj działające procesy skillsync), potem `skillsync layers update core --ref v1.17.0`.
2. `skillsync link` w projektach, żeby hak `guard-tests` dostał regułę `vstest`, a hak Stop (`check-closure.py`) nową regułę zamknięcia (w trybie dowiązań odświeżają się same).
3. Restart `skillsync dashboard serve`, żeby strona dostała nowy renderer (zakładka „Pytania”, tryb dostarczania).
4. Skutek uboczny: `cmd /c "<jedno słowo ze spacją>"` (całe polecenie w jednym cudzysłowie) jest teraz rozbijane przy rozpoznawaniu narzędzia także dla innych programów (np. `cmd /c "dotnet test"` to `dotnet`, nie `unknown`), więc zmienia się wartość `tool` w zdarzeniach (`dotnet` zamiast `unknown`), domyślne `TestResults/*.trx` w `find_reports` i komunikat o adapterze; adapter nie jest wybierany (`accepts` dostaje nierozwinięty argv). Rozbicie dotyczy każdego narzędzia (np. `cmd /c "echo pytest"` to `pytest` przez regułę słowa modułu).

## Przejście 1.16.0 → 1.16.1

Wydanie poprawkowe (PATCH, sekcja **Breaking** to „None.”): sekcja „Biegi podumysłów” na Kokpicie pokazuje domyślnie trwające biegi, zakończone są za przełącznikiem, a raport otwiera kliknięcie nazwy biegu; ścieżka konfiguracji maszyny jest czytana przy każdym użyciu; na Windows nowa próba `test-run` znosi przejściowy `PermissionError`; teksty skilli `workflow`, `test-env` i `feature`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.16.1` (na Windows najpierw zatrzymaj działające procesy skillsync), potem `skillsync layers update core --ref v1.16.1`.
2. Restart `skillsync dashboard serve`, żeby strona dostała nowy renderer. W trybie kopii (bez dowiązań) `skillsync link` w projektach odświeża skopiowane skille.

## Przejście 1.15.1 → 1.16.0

Wydanie MINOR.

1. **`skillsync resources` liczy limit z pamięci i obciążenia także na Windows i macOS.** Pamięć: Windows `GlobalMemoryStatusEx`, macOS `vm_stat` (strony wolne, spekulatywne i nieaktywne), Linux `MemAvailable`. Obciążenie na Windows to zajętość procesora z dwóch próbek `GetSystemTimes` w odstępie 0,5 s, przeliczona na rdzenie (`byLoad = floor(0,75 * cpus − zajętość * cpus)`); Linux i macOS używają średniej `load1` z minuty. Skutek: na Windows i macOS `allowed` bywa teraz mniejsze niż 5 przy zajętej maszynie, a `skillsync resources` na Windows trwa ok. 0,5 s dłużej (okno próbki). Hak sesji (`plan-fresh`) próbki procesora nie robi, więc jego czas się nie zmienia.
   - **Pola JSON** (`schema: 1`, tylko dodane, kształt stały na każdym systemie): `host.cpuBusy` (0…1 albo `null`) i `host.sources` (`{load: "loadavg"|"cpu-sample"|null, mem: "proc-meminfo"|"vm_stat"|"global-memory-status"|null}`); `load1` zostaje wyłącznie średnią systemową (na Windows `null`).
   - **Co zrobić:** nic obowiązkowego. Konsument JSON-u przyjmuje nowe pola `host`.
   - **Ograniczenia:** próbka procesora na Windows jest jednym krótkim oknem (bardziej chwiejnym niż średnia z minuty) i nie widzi głębokości kolejki; maszyny z więcej niż 64 procesorami logicznymi (grupy procesorów Windows) nie były sprawdzane; definicja dostępnej pamięci na macOS jest celowo ostrożna (zaniża względem Monitora aktywności); limit kontenera i cgroup nie jest widziany na żadnym systemie.

2. **Kompletny `skillsync --help` z kodami wyjścia (zmiana widoczna, bez zmiany zachowania komend).** Każda komenda, podkomenda i flaga ma opis, każda komenda kończy pomoc linią `Exit codes:` z kodami swojej klasy, a wartości domyślne (np. `watch --interval`, `test-run --format`) są podane w opisie. 27 napisów pomocy (m.in. `smart-test`, `checkpoint`, `retro`, `metrics --classify`) zmienia język z polskiego na angielski; pomoc jest po angielsku wszędzie.
   - **Co zrobić:** nic obowiązkowego. Skrypt, który parsuje polski tekst `--help`, trzeba dostosować; flagi, wartości domyślne, `choices`, kody wyjścia i formaty raportów nie zmieniły się.
   - **Dla współtwórców rdzenia:** nowa komenda albo flaga musi mieć `help`, `description`, wpis klasy kodów wyjścia w `skillsync_workflow/cli_help.py` i opis w `docs/cli.md`; pilnuje tego `tests/test_skillsync_cli_help_guard.py` (zasady w `docs/development.md`).

3. **Ostrzeżenia o id kroków, których parser nie rozpoznaje (zmiana widoczna, tylko ostrzeżenia).** `skillsync plan-fresh` zgłasza informacyjnie zapisy, które Kokpit i `plan-fresh` dotąd pomijały po cichu: krok planu bez czytelnego id (`- [ ] FT.1`), element `w toku:`/`zrobione:` bez id na początku (`review R1`) i id spoza planu (`K2`, `O113`). `skillsync doctor` pokazuje je jako ostrzeżenie (jedno na kod i plan `in_progress`), a `skillsync readiness <plan>` jako wpis w `warnings`; każde z podpowiedzią poprawnego zapisu. Do instrukcji checkpointów (`feature`, `measurement.md`) doszło zdanie: rundy jako `(R1)` albo `runda 1`, skróty O/K/S w nawiasach, id `FT1` albo `FT-1`.
   - **Co zrobić:** nic obowiązkowego. Kody wyjścia, `status` i hak Stop bez zmian; `skillsync layers update core --ref v1.16.0` dostarcza nowy tekst instrukcji.
   - **Co sprawdzić:** gdy `doctor` zgłasza ostrzeżenie, popraw zapis w planie albo checkpoincie według podpowiedzi; wzorzec id kroku (`STEP_ID`) się nie zmienił.

## Przejście 1.15.0 → 1.15.1

Wydanie poprawkowe (PATCH, sekcja **Breaking** to „None.”): uzupełniona dokumentacja (README, `docs/`) i wyrównany limit podumysłów w adapterze Claude skilla `feature` (5 łącznie, najwyżej dwa piszące). Kod generatora się nie zmienia.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.15.1`, potem `skillsync layers update core --ref v1.15.1`.
2. W trybie kopii (bez dowiązań, np. Windows bez uprawnień do symlinków) uruchom `skillsync link` w projektach, żeby odświeżyć skopiowane pliki skilli. Przy dowiązaniach nowy tekst działa od razu po `layers update`.

## Przejście 1.14.1 → 1.15.0

Wydanie MINOR z dwoma wpisami **Breaking**: zaostrzenie `prototype sync --check` (D-7, decyzja właściciela: zmiana wyniku, więc nie PATCH) i twardsze limity PNG w `ui-verify`. Najważniejsze nowości: biegi podumysłów i rundy review na Kokpicie (N16, polecenia `agent-run` i `review-round`), koniec szacunku przy kroku z odliczaniem i porównaniem szacunków z rzeczywistością (ETA), automatyczne pilnowanie planu i liczby podumysłów (AUTOKEEP: `resources`, `plan-fresh` i hooki Claude Code) oraz ostrzeżenie o niezlinkowanych skillach. Dodatkowo plik-znacznik karty dla `skillsync feedback`, przycisk zgody FEEDBACK na Kokpicie, `db_snapshot.py prune` i `restore --move`, poprawki poza CLI i zmiany tekstu skilli. **Krok obowiązkowy po aktualizacji: `skillsync link` w każdym projekcie z skillem `feature` (pkt 1), bo dopiero on zapisuje nowe wpisy hooków.** Szczegóły: `CHANGELOG.md`, sekcje **Breaking** i **Security**.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.15.0`, potem `skillsync layers update core --ref v1.15.0` i `skillsync link` w projektach. **To `link` jest obowiązkowe w każdym projekcie ze skillem `feature` (zob. pkt 14):** dopiero ono zapisuje w `.claude/settings.local.json` nowe wpisy hooków (Stop z `--cli` i PostToolUse dla `Agent|Task`) i kopiuje zaktualizowane skrypty hooków. Potem restart tego, co działa na starym kodzie: `skillsync dashboard serve` (Kokpit z N16 i ETA wymaga nowego serwera i odświeżonych zasobów) oraz `skillsync-ctl restart` tam, gdzie działa usługa `watch`. Na Windows zatrzymaj najpierw działające procesy skillsync (`dashboard serve`, `prototype serve`, `watch`): trzymają pliki zainstalowanego narzędzia i `uv tool install --force` zostawia wtedy `skillsync` bez modułu (`ModuleNotFoundError: skillsync_workflow`); zob. `docs/installation.md`, sekcja Aktualizacja.
2. **`prototype sync --check` ostrzejsze (Breaking, D-7).** Token z `assets/theme/required-tokens.txt` liczy się jako zdefiniowany, gdy definiuje go JASNY blok (`:root`, `@theme`, `@theme inline`, także w `@layer`) w `tokens.css`; token zdefiniowany tylko w bloku ciemnym (`.dark`, `[data-theme="dark"]`, `@media (prefers-color-scheme: dark)`) jest brakujący. Dotąd takie tokeny przechodziły po cichu. W `theme.css` projektu wystarczy definicja w dowolnym bloku poza ciemnym (hak klasy, np. `.theme-hook { --x: 1; }`).
   - **Co sprawdzić:** w każdym projekcie z prototypami `skillsync prototype sync --check` (kod 1 i pole `missing` z listą tokenów oraz ostrzeżenie `Missing required tokens` przy `init`, `sync`, `migrate`). Dotknięty może być tylko projekt, w którym warstwa albo `--assets` zastępuje `theme/default.css` lub `theme/required-tokens.txt`: motyw domyślny rdzenia definiuje wszystkie 59 wymaganych tokenów w jasnym `:root`, więc projekt, który go używa, nie jest dotknięty (także z własnym `tokens_from`).
   - **Jak naprawić:** dopisz brakujący token w jasnym bloku pliku wskazanego w `prototype.theme.tokens_from` (np. `:root { --nazwa: wartość; }`; ciemny wariant zostaje w `.dark` albo `[data-theme="dark"]`) albo w dowolnym bloku poza ciemnym w `theme.css` projektu, potem `skillsync prototype sync` i ponownie `sync --check` (oczekiwane `PASS`). Warstwa organizacji z własną kopią motywu: zaktualizuj kopię, a kontrola `theme_check.py` rdzenia ma to samo znaczenie.
3. **`ui-verify`: twardsze obchodzenie się z PNG (Security, zmiana zachowania).** `pixel-diff`, `diff`, `measure`, `capture` i `a11y` odmawiają kodem 2 (w `diff` jako błąd odczytu, nie UNVERIFIED) pliku PNG, który wygląda na bombę dekompresji: bufor ponad 64 MiB, pierwszy chunk inny niż IHDR długości 13, drugi IHDR, wymiar zero, ponad 16384 px na bok albo ponad 50 M px, PNG z przeplotem (Adam7), zbyt duży (ponad 768 bajtów), uszkodzony albo powtórzony chunk PLTE i ponad 100000 chunków; `pixel-diff` i `diff` odczytują tylko zwykły plik w limicie rozmiaru (dowiązanie do `/dev/zero` czy gigantyczny plik nie jest wczytywany). **Co zrobić:** jeśli skrypt CI dostał kod 2 po aktualizacji, sprawdź komunikat: prawdopodobnie zrzut jest z przeplotem albo bardzo duży; wyeksportuj go bez przeplotu i w rozsądnym rozmiarze albo zmniejsz stronę. **Zmiana wyniku (Breaking):** `capture` strony z `fullPage`, której zrzut przekracza limity (ponad 16384 px wysokości albo ponad 50 Mpx, np. bardzo długa strona), kończy się teraz kodem 2 (`ImageLimitError`); dotąd plik był przyjmowany. Czy Chrome w ogóle oddaje zrzut `fullPage` tak wysokiej strony, nie jest ustalone. **Obejście:** węższy viewport, zrzuty fragmentów (krótsza strona, `selector` albo maska zamiast całej strony) albo bez `fullPage`. `a11y` nie jest dotknięty: sam tnie stronę na kawałki do 16000 px, a większą zgłasza jako `page-too-tall` (UNVERIFIED).
4. **`ui-verify capture --allow-trace` (Security).** `trace.zip` i `storageState.json` powstają z trybem 0600 (POSIX), a `capture` zakłada `<outDir>/.gitignore` z tymi dwoma plikami, gdy go tam nie ma (nigdy w katalogu konfiguracji, nigdy nad istniejącym plikiem ani dowiązaniem). Ostrzeżenie na stderr wymienia, co pliki mogą zawierać (hasła i wartości pól, nagłówki i treści, ciasteczka i tokeny, migawki DOM, klatki ekranu) i że maska wyjścia ich nie obejmuje. **Co zrobić:** nie commituj tych plików (nawet z `.gitignore`: sprawdź `git status`), po użyciu usuń je z dysku; jeśli katalog wyjścia ma już własny `.gitignore`, dopisz do niego oba pliki sam.
5. **Znacznik karty `.skillsync/card-alias` (procedura kart, `skillsync feedback`).** `feedback send` i `approve` odmawiają w sesji karty dyspozytora: zmienna `SKILLSYNC_CARD_ALIAS` albo plik `.skillsync/card-alias` w katalogu projektu (obecność pliku wystarcza). Karta zapisuje swój alias (jedna linia) w swoim katalogu roboczym przy `ASSIGN` i usuwa plik po `REPORT DONE` oraz `REPORT BLOCKED` i przed zakończeniem sesji. **Sprzątanie:** znacznik jest per katalog, nie per sesja; jeśli `send` albo `approve` w sesji głównej odmawia z komunikatem „a card session (…)”, a to nie jest karta, usuń `.skillsync/card-alias` w tym katalogu (komunikat podaje ścieżkę) i sprawdź, czy żadna karta nie pracuje w katalogu głównym. Plik jest lokalny; `.skillsync/` trafia do `.gitignore` po `skillsync link` tylko w projektach z `feature`, ze strażnikiem poleceń albo z hookami Claude (w innych dopisz wpis sam).
6. Poprawki bez kroków po stronie użytkownika: strażnik `tests/test_skillsync_upgrading_headings.py` (nagłówki `## Przejście …` unikalne i sekcja dla bieżącej wersji istnieje; po podbiciu wersji generatora wymaga sekcji przejścia) oraz wpis w skillu `agent-runtime-pitfalls` o commicie dopiero po zakończeniu podumysłu, także w tle.
7. **`db_snapshot.py prune` (nowość, `test-env`, opcjonalne).** Nowe, ręczne podpolecenie czyszczące stare kopie z lokalnego katalogu migawek: `python3 <skill>/scripts/db_snapshot.py prune --database <baza> --confirm <baza> [--label E] [--keep N] [--older-than-days D] [--dir K] [--dry-run] [--json]`. To jedyne miejsce w narzędziu, które trwale usuwa pliki, i tylko własne: zwykły plik `.bak` o nazwie nadanej przez narzędzie z lokalnym sidecarem (`remote: false`) zgodnym z nazwą, etykietą, rozmiarem i `created_utc`; obcy plik, `.bak` bez sidecara, sidecar kopii zdalnej, dowiązanie czy katalog są pomijane z powodem i nigdy usuwane. Na parę (baza, etykieta) zostaje najnowszych N (`--keep`, domyślnie 5, dla `pre-restore` 3), `--older-than-days` zawęża (AND), nic młodszego niż godzina nie jest ruszane, `.bak` znika przed sidecarem. `--confirm <baza>` jest wymagane także z `--dry-run`. **Co zrobić:** najpierw `--dry-run` (kod 3, lista tego, co zostałoby usunięte), potem to samo bez `--dry-run`. Kody wyjścia własne: 1 po usunięciu i późniejszym błędzie albo przerwaniu, 2 gdy nic nie usunięto (katalog bez zmian), 3 dla `--dry-run`. `backup` i `restore` bez zmian i nadal niczego nie usuwają. Zachowanie sprawdzone testami (w pamięci i na prawdziwym katalogu); nie na blokadach plików Windows ani na kopiach z konta usługi SQL.
8. **Ostrzeżenie o niezlinkowanych skillach (nowość, bez kroków obowiązkowych).** Skille z manifestu nie są w gicie, więc świeży klon albo `git worktree add` ich nie ma, dopóki nie uruchomisz `skillsync link <katalog>`. Teraz mówią to wprost: `doctor` zwraca jeden zbiorczy błąd na host (claude, codex, copilot), `route` i `status --json` dodają pola `linkage` i `linkageNote` (tylko gdy coś nie jest zlinkowane), hak `session-context` dopisuje jedną linię o skillach claude (hak instaluje `link`, więc świeży klon go nie ma), a każde inne polecenie uruchomione w takim projekcie wypisuje jeden wiersz `skillsync: Skills from the manifest are not linked …` na **stderr** (stdout, `--json` i kody wyjścia bez zmian; pomijane dla `link`, `pull`, `watch`, `doctor`, `route`, `status` i wywołań z `--json`). **Co zrobić:** nic, jeśli skille są zlinkowane; w przeciwnym razie `skillsync link <katalog>`. Skrypt, który łączy stderr ze stdout (`2>&1`) i nie przewiduje dodatkowego wiersza, wyłącz zmienną `SKILLSYNC_NO_LINK_NOTICE=1`. Projekt zlinkowany płaci tylko odczyt manifestu i kilka `stat`. Szczegóły: `docs/cli.md`.
9. **Przycisk zgody FEEDBACK na Kokpicie (nowość, opcjonalne).** Sekcja „Zgłoszenia do warstw” pokazuje szkice `skillsync feedback` z dokładną treścią, która poszłaby do trackera (cel, tryb, tytuł, tagi, treść, wynik skanu wycieków, `sha12`), a przycisk „Daj zgodę na wysyłkę” zapisuje zgodę (`source: dashboard` w `.skillsync/feedback/approvals.jsonl`); niczego nie wysyła, wysyła nadal `feedback send` w sesji głównej. Nowa trasa `POST /api/feedback-approve` (te same kontrole co `/api/approve`; przy wyłączonych zgodach 403) i polecenie `skillsync feedback wait F<n>` (tylko odczyt: 0 przy ważnej zgodzie, 3 po limicie czasu). Klucz `feedback` w statusie jest addytywny. Bez kroków obowiązkowych; instancję `dashboard serve` uruchom ponownie, by dostać nową trasę.
10. **`db_snapshot.py restore --move none|existing|new` (nowość, `test-env`, opcjonalne).** Tryb domyślny `none` działa bez zmian (te same kontrole i ta sama paczka poleceń). `--move existing` odtwarza kopię nad istniejącą bazą na jej bieżące pliki; `--move new` tworzy bazę, której nie ma (bez `REPLACE` i bez kopii bezpieczeństwa, istniejąca baza jest odmowa), a pliki trafiają do `--move-dir` (istniejący katalog poza repozytorium, tylko znaki z białej listy ASCII; narzędzie go nie tworzy) albo do domyślnych ścieżek danych i logu silnika. Kopia z innej maszyny wymaga `--allow-machine-mismatch` (oraz `--allow-missing-sidecar` tylko gdy `--server` różni się od zapisanego w pliku pomocniczym); zalecany `--sha256` przy `backup`. Wynik `new` ma `created: true` i `undo_note` z ręcznym `DROP DATABASE` (narzędzie go nie wykonuje). Podpowiedź `SET MULTI_USER` po nieudanym kroku pojawia się teraz także w trybie `none`. Granice (NOT_RUN, niezweryfikowane): LocalDB innego użytkownika, login ograniczony, TDE i nowszy silnik, obce pliki w katalogu docelowym, baza w RESTORING po nieudanym `new`, kopie konta usługi SQL, kopia tej samej bazy po przeniesieniu plików; fakty o silniku pochodzą z sond na LocalDB 2019, test nowego kodu na żywo (K8) przeszedł na LocalDB 2019.
11. **Biegi podumysłów i rundy review (nowość N16, opcjonalne dla użytkownika, zmiana procedury sesji).** Nowe polecenia: `skillsync agent-run start|eta|end` zapisuje `.skillsync/runs/<run-id>/agents.jsonl` (bieg podumysłu, termin, koniec), a `skillsync review-round start|freeze --kind spec|plan|code [--step S]` otwiera rundę review i zapisuje jej raport jako `<profil>-review-N.md` (nigdy nie nadpisuje; wynik z `--result` albo z linii `Wynik:`). Skill `feature` nakazuje teraz orkiestratorowi zapisywać każdą rundę review od razu po wyniku, bo strona liczy `Review ×N` z tych plików (sesje przestały je zapisywać). Kokpit ma opcjonalne pole `agents` (`show` i `GET /api/status`, addytywne, `schema: 1` bez zmian; brak dziennika = brak pola), sekcję „Biegi podumysłów” i zieloną pulsującą kropkę na etykiecie `Review ×N` w trakcie rundy; `dashboard metrics` daje surowe wiersze biegów (`agents[]`). `status --json` ma `plans[].reviewRounds: {missing: ["spec"]}`, a `doctor` uwagę `info`, gdy plan aktu I (`approved` albo `in_progress`, ze `Spec:` i `Spec-sha:`) nie ma żadnego zapisu przeglądu speca; to nigdy błąd i nie zmienia kodów wyjścia ani `needsHuman`.
   - **Co zrobić:** nic obowiązkowego. Konsument JSON-u Kokpitu przyjmuje nowe opcjonalne pola (`agents`, `plans[].reviewRounds`). Wtyczka kopiująca renderer (np. Skippster) kopiuje też nowy `dashboard-render.js` i `app.css`; starszy renderer pomija nowe pola.
12. **Szacunek końca (nowość ETA, opcjonalne dla użytkownika, zmiana procedury sesji).** Strona pokazuje „<operacja>: koniec ok. HH:MM” z żywym odliczaniem („zostało MM:SS”, po terminie „przekroczono o …”) w kafelku aktywnego aktu i przy aktywnym kroku; powiadomienie w postaci paska (toast) już się nie pojawia. Szacunek z krokami (`w toku: F1.2; eta: …`) przechodzi przez linie `czeka:` i przesuwa termin o czas czekania na użytkownika; czekanie na CI albo zasób zapisuj `czeka: … (kto: agent)`, wtedy się nie liczy. `eta` ma nowe pola (`steps`, `paused`, `shiftSeconds`, `untilOriginalIso`, przesunięte `untilIso`), a nowe opcjonalne pole `estimates[]` (także w `dashboard metrics` z `estimateTotals`) porównuje serie szacunków z rzeczywistym czasem: opóźnienie z powodu czekania na użytkownika nie jest błędem szacunku. Retrospektywa ma nowy sygnał `estimate-error` (wyzwalacz 8; seria spóźniona o co najmniej 10 minut albo za duża o co najmniej 10 minut i 30%), a „Wynik” planu ma linię „Szacunki:”. Nowe zasady linii `eta:` i `czeka:` (po reakcji użytkownika pierwsza linia może być bez `eta:`, od drugiej powtarzaj `eta:` z tym samym terminem; rozbieżność ponad 10 minut zgłoś przy `zrobione:`) są w `measurement.md`.
   - **Co zrobić:** nic obowiązkowego. Konsument JSON-u przyjmuje nowe pola `eta` i `estimates`. Renderer starszy niż 1.15.0 pokazuje powiadomienie (toast) z `until`/`untilIso` (po przesunięciu terminu liczy „przekroczono” od nowego terminu, ale pokazuje starą godzinę).
13. **Automatyczne pilnowanie planu i podumysłów (nowość AUTOKEEP, `skillsync resources`, `skillsync plan-fresh`).** `skillsync resources [ścieżka] [--json] [--max N]` czyta otwarte biegi podumysłów, obciążenie i dostępną pamięć maszyny i podaje, ile podumysłów jeszcze się zmieści (`allowed`, limit 5). `skillsync plan-fresh [ścieżka] [--json]` porównuje każdy plan `in_progress` z najnowszą linią `checkpoints.md` i otwartymi biegami: `step-reported-unchecked` (`zrobione:` z sha, a krok nadal `[ ]`) i `step-running-unmarked` (otwarty bieg kroku spoza `w toku:`) blokują, `idle-capacity` informuje. Oba są tylko do odczytu i kończą się kodem 0. Hook Stop (`check-closure.py`) dostaje od `link` argument `--cli`, woła `plan-fresh` i raz na (sesję, listę) zatrzymuje turę z konkretnymi poprawkami; drugi wpis, PostToolUse z matcherem `Agent|Task`, po powrocie podumysłu daje modelowi jednozdaniowe przypomnienie (wolne miejsce, kroki `[ ]` poza `w toku:`), nigdy nie blokuje i milczy bez planu, w podumyśle, bez `--cli` i przy błędzie. `doctor` ostrzega o planie z blokującymi uwagami (dla hostów bez hooków).
   - **Klucze manifestu:** `hooks.stop_closure: false` wyłącza wpis Stop, `hooks.plan_nudge: false` wyłącza wpis PostToolUse (skrypt zostaje, dopóki któryś jest włączony); zmiana działa po następnym `skillsync link`. Istniejące wpisy Stop bez `--cli` `link` zastępuje.
   - **Ograniczenia:** `running` widzi tylko biegi zapisane `agent-run` w tym projekcie, `cpu_count` i odczyt pamięci nie widzą limitu cgroup kontenera, limit 5 pozostaje zaleceniem (hook wymusza tylko aktualność planu).
14. **KROK OBOWIĄZKOWY: `skillsync link` w każdym projekcie ze skillem `feature`.** Bez niego Stop nie dostaje `--cli` (kontrola aktualności planu jest pomijana), a wpisu PostToolUse nie ma wcale. Sprawdzenie: w `.claude/settings.local.json` jest wpis `Stop` z `--cli` i wpis `PostToolUse` z matcherem `Agent|Task` (chyba że wyłączone kluczami z pkt 13). Na Windows ten sam `skillsync link` naprawia też wpis `session-context`: jego argument `--cli` miał ścieżki z backslashami, które Git bash gubił, więc hak milczał (od teraz ścieżki są z `/`, a `check-closure.py` zostawia zdarzenie `cli-unreadable` w `.skillsync/hook-events.jsonl`, gdy `--cli` jest nieczytelny). Potem restart `skillsync dashboard serve` i `skillsync-ctl restart` (zob. pkt 1).
15. Zmiany bez kroków po stronie użytkownika: `doctor` rozwiązuje odwołanie `../<inny-skill>/<plik>` w `SKILL.md` także między warstwami (znika fałszywe ostrzeżenie `Unresolved skill reference`, gdy skill warstwy org linkuje plik skilla z rdzenia); hak `session-context` zapisuje katalog w linii „skills not linked” jak pozostałe podpowiedzi poleceń (na Windows bez ścieżki w postaci z gita); `db_snapshot.py restore` podpowiada `SET MULTI_USER` także w trybie `none`; ostrzeżenie o `uv` na Windows (pkt 1 i `docs/installation.md`).
16. Zmiany tekstu skilli (bez zmiany zachowania narzędzi): skill `feature` dzieli spec na dwa plany od ośmiu zdolności, nie pięciu (`SKILL.md`, `plan-details`, `plan-large`; także `core-en`); zasady z retrospektywy projektu klienta: czekanie na długi bieg na zasobie współdzielonym nie wstrzymuje gotowych kroków (`feature`), przy restarcie działającego Kokpitu bierz `--read-bind`, `--read-host`, `--approve-host` i porty z zapisanej konfiguracji (`dashboard`), pozycja `Progress` to jedna rzecz, a dokumentację planuje się po ostatnim kroku kodu (`plan-details`); `measurement.md`, `retro-quality.md`, skille `dashboard`, `feature` i `prototype` opisują teraz ETA bez toastu. Skille w projektach odświeża `skillsync link`.

## Przejście 1.14.0 → 1.14.1

Wydanie poprawkowe (PATCH, sekcja **Breaking** to „None.”): dwie poprawki `skillsync feedback` wykryte przy pierwszym użyciu na prawdziwym Azure Boards.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.14.1`, potem `skillsync layers update core --ref v1.14.1`.
2. `skillsync feedback` w trybie komentarza (ten sam klucz przyczyny co otwarty element) działa dopiero od 1.14.1; na 1.14.0 `send` kończył się `FAIL` bez zapisu.
3. Szkic, którego komentarz padł na 1.14.0 i zostawił `F<n>.sending.json` z `"uncertain": false`, wyślesz ponownie tą samą zgodą; przy `"uncertain": true` najpierw sprawdź element w trackerze, potem usuń plik intencji.

## Przejście 1.13.0 → 1.14.0

Wydanie dodaje narzędzia weryfikacji UI w skillu `ui-verify`, migawkę bazy w `test-env`, indeks narzędzi, zastępowanie narzędzi projektu przez warstwę i zgłoszenia zmian do właściciela warstwy. Dwie zmiany mogą zmienić wynik albo zgodność; opisuje je sekcja **Breaking** w `CHANGELOG.md` (MINOR z wpisem **Breaking** z decyzji właściciela).

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.14.0`, potem `skillsync layers update core --ref v1.14.0` i `skillsync link` w projektach.
2. **Właściciel retro `tool` (Breaking dla starszych generatorów):** rekordy przebiegów z `owner: tool` zapisane przez 1.14.0 czyta poprawnie generator 1.13.0 albo nowszy (nieznany właściciel daje ostrzeżenie). Generator 1.12.0 lub starszy zatrzyma się na takim pliku. Zaktualizuj rdzeń na każdej maszynie i w CI, które czytają te same przebiegi, zanim pierwsza z nich zapisze taki rekord.
3. **`check_tokens.py` ostrzejszy (Breaking):** deklaracja `--x:` w atrybucie `style` jednego elementu nie zastępuje już tokenu w motywie, a ciemne bloki to wyłącznie `.dark`, `[data-theme="dark"]` i `:root[data-theme="dark"]` (selektor typu `.card-dark` nie jest ciemnym blokiem). Prototyp, który dotąd przechodził kontrolę, może dostać FAIL; uzupełnij brakujące tokeny w motywie. Nowa kontrola całego motywu: `prototype/scripts/theme_check.py` z konfiguracją JSON.
4. **Narzędzia `ui-verify` (nowość, opcjonalne):** skill `ui-verify` nie jest linkowany domyślnie (profil `ui`). Po dodaniu skillu do projektu zależności Node instaluje `node <skill>/scripts/install.mjs` do cache użytkownika; potrzebny Node 22 i systemowy Chrome. Polecenia: `measure`, `pixel-diff`, `capture`, `diff`, `a11y`, `css-scope`. Polecenie `css-scope` dodało zależność `sass.js`, a hash cache zależności skilla liczy się z `package.json` i `package-lock.json`: cache z 1.13.0 nie jest ponownie użyty, więc w katalogu skilla uruchom `node scripts/install.mjs` i `node scripts/install.mjs --check` (kod 0); do tego czasu polecenia ładujące zależności kończą się kodem 3 z podpowiedzią (`css-scope check`, `diff` i `selftest` nie wymagają `sass.js`). Wynik `css-scope` opisuje `library/skills/ui-verify/references/css-scope.md`.
5. **Indeks narzędzi i `supersedes` (nowość):** `skillsync route` zwraca sekcję `tools`, gdy w warstwach albo w projekcie jest `tools/index.yaml` / `docs/tools/index.yaml` (bez indeksu wynik jak w 1.13.0). `skillsync doctor` ostrzega `superseded`, gdy warstwa zastępuje plik projektu; wyjątek: `superseded_keep: {<id>: <powód>}` w manifeście. `doctor` niczego z warstwy nie uruchamia.
6. **Zgłoszenia do właściciela warstwy (nowość):** `skillsync feedback` działa tylko dla celów zatwierdzonych w configu maszyny (`skillsync feedback trust <warstwa>` w terminalu) i wysyła dopiero po słowie zgody `WYŚLIJ <sha12>` wpisanym przez użytkownika. Klucz manifestu `feedback.channel: ask|commit|tracker`.
7. **`skillsync test-run --format lines` (nowość):** dla skryptów drukujących `PASS <nazwa>`/`FAIL <nazwa>` w kolumnie 0; tylko jawnie, `auto` go nie wybiera.

## Przejście 1.12.0 → 1.13.0

Wydanie dodaje język interfejsu i angielską warstwę skilli. Polski projekt bez nowych kluczy dostaje te same teksty, ten sam HTML strony i te same polskie wiersze zapisywane przez rdzeń. Dwie zmiany odczytu dokumentów mogą zmienić wynik dla istniejących planów; opisuje je sekcja **Breaking** w `CHANGELOG.md` (MINOR z wpisem **Breaking** z decyzji właściciela).

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.13.0`, potem `skillsync layers update core --ref v1.13.0` i `skillsync link` w projektach.
2. **Sekcje gotowości w obu językach (Breaking):** nazwa sekcji z `readiness` jest spełniona przez nagłówek z którąkolwiek nazwą pary (`Cel`/`Goal`, `TESTY`/`TESTS`, `Kontrakty`/`Contracts`, `Ryzyka`/`Risks`). Wygrywa pierwszy pasujący nagłówek od góry, także pusty, więc polski plan z pustym `## Risks …` nad `## Ryzyka` zgłasza `Empty plan section: risks`. Polski nagłówek zaczynający się od `Data` liczy się teraz jako sekcja ryzyka `Dane`/`Data`. Sprawdzenie: `skillsync status <projekt>` i `skillsync pre-implement` na otwartych planach.
3. **Bramka prototypu (Breaking, poprawka fail-open):** linia nagłówka planu zaczynająca się od `Prototype gate` albo `Bramka prototypu`, która nie jest pełną linią obejścia, oraz literówki linii `Prototyp:`/`Prototype:` kończą się `BLOCKED` (`invalid_bypass_line`, `invalid_prototype_line`). Dotąd błędna angielska linia obejścia przechodziła po cichu jako `PASS`.
4. **Język interfejsu (nowość, opcjonalne):** `language: en` w `.github/.skillsync.yaml` przełącza Kokpit, serwer prototypów i komunikaty serwera na angielski; brak klucza = `pl`. JSON statusu ma zawsze pole `lang`, a przy `en` także `texts`. Konsument JSON-u, który porównuje cały obiekt, musi przyjąć nowe pole.
5. **Angielska warstwa `core-en` (nowość, opcjonalne):** `skillsync layers add core-en --kind org --translation …` (zgoda na warstwę tłumaczenia jest w configu maszyny, nie w samej warstwie), potem reguła `layer_rules` dla projektów, które mają dostać angielskie skille. Zmiana skilli w bibliotece wymaga przekładu i `scripts/check_core_en.py --update` (zob. `docs/development.md`).
6. **Angielskie tokeny protokołu (zmiana addytywna):** parsery planu, speca, postępu, retro i Kokpitu czytają angielskie formy (`Run:`, `Handoff:`, `Verdict:`, `Result`, `[EXPERT]`, `YES`/`NO` …) obok polskich; rdzeń dalej zapisuje polskie wiersze, a przy `language: en` także angielskie wiersze ekspertów w specu.
7. **Plik przebiegu z nieznanym właścicielem (zmiana addytywna):** rekord z `owner` spoza listy tej wersji (np. zapisany przez nowszy generator) jest czytany z ostrzeżeniem, nie odrzucany.
8. Wtyczki kopiujące renderer Kokpitu (np. Skippster): skopiuj też `descriptions.en.json`; `deps.texts` może być funkcją `(lang) => {…}`.

## Przejście 1.11.0 → 1.12.0

Zmiana kodu wyjścia `test-run` przy ukrytych porażkach jest opisana w sekcji **Breaking** `CHANGELOG.md` (MINOR z wpisem **Breaking** z decyzji właściciela).

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.12.0`, potem `skillsync layers update core --ref v1.12.0`.
2. **Ukryte niepowodzenia przy kodzie 0 (Breaking):** `test-run` przy kodzie polecenia 0 i źródle liczników `regex` (polecenie bez adaptera i bez raportu JUnit) kończy bieg jako `BLOCKED` (kod 2), gdy wyjście zawiera zakotwiczone podsumowanie niezaliczonych testów: Playwright (`  N failed`, `  N interrupted`), Vitest (wiersz `Tests` z `N failed`, nie `Test Files`) albo Jest (`Tests: N failed,`). Dotąd taki bieg kończył się `PASS` albo `BLOCKED` z innej przyczyny. Jest nie ma kotwicy końca, więc linia logu zaczynająca się od `Tests: 2 failed, …` też zablokuje. Źródła `junit` i `adapter` nie zmieniają się. Nie ma flagi, która to zdejmuje (`--allow-no-count` tego nie robi). Obejście: napraw polecenie albo nakładkę tak, by jej kod wyjścia był kodem testów; podaj `--format` (`playwright`, `vitest`) albo raport `--junit` (Jest nie ma adaptera, więc zostaje `--junit`).
3. **Komunikat `retro-decide --proposal` (zmiana addytywna, bez wpisu w **Breaking**):** brak pliku `retro-signals.json` w przebiegu jest odróżniony od pliku niepoprawnego, a komunikat nazywa plik (`retro-signals.json` albo `retro-decisions.json`) i podaje podpowiedź. Kod wyjścia 2 i kształt JSON `BLOCKED` się nie zmieniają. Skrypt, który dopasowuje tekst komunikatu, ma sprawdzać nowy tekst; skrypt sprawdzający kod wyjścia nie wymaga zmian.
4. **Nowe hooki Claude Code (zmiana zachowania `link`, bez wpisu w **Breaking**):** pierwszy `link` w projektach z `feature` lub `dispatch` (i z włączonym `claude`) dopisuje do `.claude/settings.local.json` trzy hooki, `SessionStart` (`session-context.py`), `PreToolUse` dla `Write|Edit|NotebookEdit` (`guard-generated.py`) i `SubagentStop` (`check-subagent-report.py`), kopiuje ich skrypty do `.claude/hooks/`, a w strażniku poleceń dodaje `--subagent-commit deny`: podumysł nie wykona między innymi `git commit`, `push`, `tag`, `merge`, `rebase`, `reset`, `restore`, `clean` ani `gh pr create` (pełna lista: [manifest](manifest.md), klucz `hooks.subagent_commit`). Sesja główna nie jest objęta. Cudze wpisy i uprawnienia zostają; kopia zapasowa `settings.local.json.skillsync-backup` jak dotąd. Wyłączenie w `.github/.skillsync.yaml`: `hooks.session_context: false`, `hooks.guard_generated: off`, `hooks.subagent_report: off`, `hooks.subagent_commit: off`; następny `link` usuwa wpis, potem skrypt. `claude: false` teraz usuwa nasze wpisy i skrypty hooków (wcześniej `link` ich nie ruszał) oraz klucz `attribution` w `settings.local.json`, ale tylko wtedy, gdy jest dokładnie naszą wartością (puste `commit` i `pr`); zakaz stopek AI w instrukcjach projektu nie zależy od tego klucza. Wpis Stop testów w `settings.json` (`hooks.stop_tests`) i jego skrypt zostają. Projekty bez `feature` i `dispatch` nie zmieniają się (klucze domyślnie wyłączone). Sprawdzenie: `skillsync doctor <projekt>` raportuje stan trzech hooków i ostrzeżenia `subagent-report`.
5. **Autouzupełnianie powłoki (nowość):** `skillsync completion bash|zsh|powershell`. `install.sh` i `skillsync setup` instalują je same, także przy aktualizacji przez ponowne `install.sh`. Po samym `uv tool upgrade` skrypt jest stary: uruchom `skillsync completion install`.
   - Wyłączenie przed instalacją lub `setup`: `SKILLSYNC_NO_COMPLETION=1`. Usunięcie bloków i plików: `skillsync completion uninstall`. Kopie `<plik>.skillsync-bak` zostają.
   - Ograniczenie zsh: `ZDOTDIR` ustawione tylko w `~/.zshenv` jest niewidoczne dla `install.sh`; blok trafi wtedy do `~/.zshrc`. Uruchom `skillsync completion install` z zsh, w którym `ZDOTDIR` jest już ustawione.
   - bash: uzupełnianie wymaga pakietu bash-completion; zapis `--flag=value` nie jest uzupełniany (użyj `--flag wartość`).
   - PowerShell: blok trafia do profilu `CurrentUserAllHosts` (`profile.ps1`, czytanego też przez konsolę rozszerzenia VS Code). Przy `ExecutionPolicy` `Restricted` albo `AllSigned` niczego nie zapisujemy; wykonaj sam `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned` i powtórz `skillsync completion install`. Start PowerShella wydłuża się o ok. 38 ms.
   - zsh: gdy `.zshrc` ma w linii niebędącej komentarzem `compinit`, ładuje oh-my-zsh albo prezto z modułem `completion`, blok tylko rejestruje funkcję i nie wywołuje `compinit` (zinit, antidote i zplug same wariantu nie wybierają).
6. **`doctor` sprawdza klucze `claude:` (zmiana diagnostyki, bez wpisu w **Breaking**):** wartość `enabled`, `statusline` albo `output_styles` niebędąca wartością logiczną (np. `"yes"`) jest teraz błędem `doctor`, a nieznany klucz pod `claude:` ostrzeżeniem. Popraw manifest na `true`/`false`. `link` i domyślne zachowanie się nie zmieniają.
7. **Pasek stanu i styl `karta` (nowość, opcjonalne, domyślnie wyłączone):** `claude.statusline: true` w `.github/.skillsync.yaml` i `skillsync link` dopisują `statusLine` do `.claude/settings.local.json` (cudzego paska nie nadpisujemy, `doctor` go zgłasza); `claude.output_styles: true` instaluje styl `.claude/output-styles/karta.md`, który włączasz sam: `/output-style karta`. Bez tych kluczy nic się nie zmienia.

## Przejście 1.10.0 → 1.11.0

Zmiany rozpoznawania narzędzia w `test-run` i hooka `guard-tests`, odczytu liczników Karmy, śladu przebiegu i kodu wyjścia `test-run`, Kokpitu oraz specyfikacji i planów poza gitem; cztery zmiany (dowód Karmy, `--run` bez śladu, kod wyjścia `test-run`, hook `check-closure.py`) są opisane w sekcji **Breaking** `CHANGELOG.md`. Zmiana kodów wyjścia i odmowa `--run` bez śladu przebiegu to według sekcji „Kiedy podbić wersję” niezgodne zmiany CLI (MAJOR); to wydanie jest MINOR z wpisem **Breaking** z decyzji właściciela.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.11.0`, potem `skillsync layers update core --ref v1.11.0`.
2. `skillsync link` w projektach z hookiem testów (zalecane): odświeża kopię `guard-tests.py` i kopię `test-tools.json` leżące przy haku. Nowe opakowania (`poetry|pdm|pipenv run`, `env -S`) zależą od kopii tabeli, a krok `-m` z „gospodarzem” (`python3.12 -m pytest`) i nowe werdykty `wide` od kopii skryptu haka; bez `link` hak ich nie ma.
3. **Dowód Karmy w `validate`:** linia `Executed N of M` jest liczona tylko według reguły wspólnego odczytu (pusty prefiks albo etykieta przeglądarki kończąca się `): `, po `of M` koniec linii albo `(`/`SUCCESS`/`ERROR`/`DISCONNECTED`/`FAILED`; `docs/test-adapters.md`). Wyjście Karmy z innym prefiksem lub ogonem nie jest liczone i może dać `BLOCKED` „Test count unknown”. Obejście: w `validate` `success_pattern` w checku; w `test-run` `--allow-no-count <powód>` albo raport `--junit` (`--format karma` nie pomaga: adapter jest węższy od wspólnego odczytu). Przy kodzie wyjścia 0 wyjście z niewykonanymi testami (`Executed 3 of 11 DISCONNECTED`) daje `BLOCKED` „Karma executed N of M specs”; zdejmuje to tylko `success_pattern` w `validate`. `skipped` biegu przerwanego i `passed` czytnika na żywo są teraz poprawne.
4. Windows: ostrzeżenie `test-run: warning: …` przed startem polecenia `.cmd`/`.bat` z metaznakami cmd.exe w argumencie; nie blokuje i nie zmienia kodu wyjścia. Zdarzenie `start` ma `command` z polecenia użytkownika, nie z rozwiązanej ścieżki.
5. **Kokpit (zakładka „Pytania” i lista dokumentów):** Zmiana jest addytywna (ta zmiana nie dodaje wpisu do sekcji **Breaking**). W zakładce „Pytania” strona pokazuje wyłącznie bieżący przebieg w grupie eksperta (zakładka jest ukryta, gdy żadna grupa nie ma treści; bywa widoczna także przy samych pytaniach do realizacji, od 1.17.0); toast i baner czekania nadal liczą po całym projekcie. Lista dokumentów ma zwinięte grupy „Speki”, „Plany”, „Projekt” i „Domena”. Klienci JSON mogą czytać `expertQuestions.current`; dotychczasowe pola zostają bez zmian. Uruchom ponownie działający `skillsync dashboard serve`.
6. **`test-run --run <id>` i `--import … --run <id>` wymagają śladu przebiegu (Breaking):** w `.skillsync/runs/` musi być katalog `<id>/` (nie dowiązanie) albo zwykły plik `<id>.json`, nazwa dokładna. Bez śladu: BLOCKED (2) z komunikatem `--run <id>: no such run in .skillsync/runs/ (runs: …)`, nic się nie zapisuje, polecenie nie startuje. Obejście: załóż przebieg przez `skillsync checkpoint`; przy `--import` skopiuj też przebieg. Wybór domyślny bez `--run` bez zmian.
7. **Kod wyjścia `test-run` (Breaking):** PASS 0, `FAIL` zwraca kod polecenia, a bieg z kodem polecenia 0 bez zapisanego `PASS` kończy się kodem 2 z linią stderr `test-run: exit code 2: …` (dotąd kod 0). Obejście: `--allow-no-count <powód>` (brak liczników) i `--allow-skips` (pominięte); zero wykonanych testów, „kod 0, ale wyjście raportuje niezaliczone” i niewykonane specyfikacje Karmy nie mają zdjęcia flagą: wymagają naprawy polecenia testów. Skrypty, które sprawdzają kod 2, rozróżniają BLOCKED od kodu polecenia 2 po linii stderr. `--import` zwraca 0 przy poprawnym imporcie.
8. **Kokpit (zakładka „Testy”):** zmiana addytywna (bez wpisu w **Breaking**). Przy niepustym `tests.skipped` strona pokazuje notkę o pominiętych plikach wyników testów; pole `tests.skipped` bez zmian. Uruchom ponownie działający `skillsync dashboard serve`.
9. **Spec i plan poza gitem (`workflow.specs`, opcjonalne):** nic nie trzeba robić. Repozytorium bez klucza i bez reguły `/docs/specs/` i `/docs/plans/` w żadnym `.gitignore` drzewa repozytorium zostaje w trybie śledzonym. Projekt, który chce tryb nieśledzony, dopisuje do `.gitignore` obie reguły i ustawia `workflow.specs.tracked: false` (opcjonalnie `archive: ~/…`). Potem `skillsync route <projekt>` zwraca `specs`, a `doctor` pokazuje wynik. Procedura: [spec-store](../library/skills/feature/references/spec-store.md).
10. **`skillsync link` w projektach (zalecane):** odświeża kopię hooka `check-closure.py`, która od tej wersji czyta także pliki ignorowane. Do czasu `link` hook ich nie widzi. Uwaga: projekt, który ignoruje `docs/plans`, dostanie blokadę pierwszej tury nowej sesji dla planów `done` bez rekordu `final`. To zmiana **Breaking** (`CHANGELOG.md`). Wyjście: `skillsync plan archive`, rekord `--final` przebiegu albo `hooks.stop_closure: false` i `skillsync link`.
11. **Migawka przy sprzątaniu worktree (tylko tryb nieśledzony):** przed usunięciem worktree wykonaj `skillsync spec snapshot <projekt> --run-id <id>`, skopiuj przebieg poza worktree i `skillsync spec snapshot <projekt> --run-id <id> --check --to <korzeń kopii poza worktree>`. Usuwaj worktree dopiero po `PASS`. Migawka w samym worktree nie wystarcza.
12. **Mieszane wersje:** starszy generator ignoruje `workflow.specs` (nieznany klucz) i `route` nie zwraca `specs`; procedura bez pola traktuje repozytorium jako śledzone. Zgody zapisane starszym narzędziem nie mają `planState`: przy `tracked: false` odbiór wisi do ponownej zgody (informacja, nie blokada).
13. **Przebieg w toku:** plan z już zacommitowanym specem w repozytorium z regułą: `doctor` ostrzega; usuń śledzenie ręcznie przez `git rm --cached` (pliki zostają na dysku). Ponowienie `spec snapshot` jest idempotentne. Cofnięcie: usunięcie linii z `.gitignore` przywraca wykrywanie trybu śledzonego; migawki, archiwum i `.saved.json` są plikami użytkownika i usuwa się je ręcznie.

## Przejście 1.9.1 → 1.10.0

Wydanie 1.10.0 jest MINOR (sekcja **Breaking** w `CHANGELOG.md` to „None.”). Nie ma kroków obowiązkowych: nowe pole i nowe pytanie działają same, a stare pliki planu i stary renderer dalej działają.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.10.0`, potem `skillsync layers update core --ref v1.10.0`.
2. `skillsync link` w projektach (zalecane, nieobowiązkowe): instrukcje i skille dostają nową regułę katalogu roboczego. Bez `link` projekt dalej ma regułę 1.9.1 („od GO plan osobny worktree”), czyli zachowanie dzisiejsze.
3. Kokpit: uruchom ponownie działający `skillsync dashboard serve`, żeby pokazać chip. Nowe pole `project.worktree` (`dashboard show`, `GET /api/status`) jest addytywne: stary renderer je ignoruje, a nowy renderer przy serwerze bez pola nie rysuje chipu. Konsument JSON-a ma przepuszczać nieznane klucze.
4. Linia planu `Katalog:` w nagłówku: `Katalog: worktree <nazwa-katalogu>` albo `Katalog: główny`. Plan bez tej linii (także każdy plan sprzed aktualizacji) znaczy `worktree`, jak dotąd; nie trzeba go przepisywać. Cofnięcie do 1.9.1: plan z `Katalog: główny` pozostaje czytelny, bo nieznana linia jest ignorowana.
5. Przy „GO plan” sesja zapyta: „Gdzie pracować nad tym przebiegiem?”. Domyślna odpowiedź to własny worktree. „Główny checkout” pracuje na bieżącej gałęzi głównego katalogu, także na gałęzi bazowej (wtedy commity i `CP` idą na bazę; pytanie to ostrzega). Brak odpowiedzi oznacza brak „GO plan”. Szczegóły i warunki: `skills/feature/references/workdir.md`.
6. Liczba rund review na Kokpicie: rundą jest tylko raport `<krok>-N.md`. Pliki decyzji `<krok>-N-decyzje.md` nie są już liczone, więc liczniki „Review ×N” mogą być niższe niż przed aktualizacją; prawdziwa liczba rund się nie zmieniła. Historyczne raporty `final-review*` są liczone jak dotąd.
7. **`test-run`: adaptery `tap` i `node-test`.** `skillsync test-run -- node --test …` wybiera teraz sam adapter `node-test` (pojedyncze testy na stronie zamiast samego poziomu polecenia); goły skrypt drukujący TAP (`node plik.test.js`, `bats --tap`, `prove`) wymaga jawnego `--format tap`. Bieg z linią `Bail out!` nie zalicza się już na podstawie planu `1..N`. Nagrania formatów Node 25 i Windows nie są sprawdzone na prawdziwym strumieniu (`docs/test-adapters.md`).
8. **Zakładka „Testy”:** bieg, którego polecenie skończyło się kodem różnym od 0 bez porażki testu, ma znacznik „kod N, żaden test nie zgłosił porażki”; licznik porażek zakładki się nie zmienia. Przycisk „na górę” działa także w tej zakładce (host musi podawać `deps.scroll.toTop`).
9. **`dashboard serve`:** znika dopisek konsoli „od 1.8.0 odczyt słucha domyślnie na wszystkich interfejsach…”; ostrzeżenie o nasłuchu w sieci i podpowiedzi zostają.
10. **Procedura `feature`:** raport recenzenta pętli przeglądu jest zapisywany zawsze, zaraz po rundzie (`references/reports.md`).
11. **Linia planu `Oddanie:`** przyjmuje tylko samą nazwę gałęzi (poprawną według `git check-ref-format --branch`). Tekst zastępczy albo dopisek (np. `do ustalenia przy pierwszym CP`, `main (po CP)`) jest ignorowany: Kokpit i przycisk „CP” oddają wtedy pracę na gałąź roboczą, a dymek słowa CP o tym mówi; zapis zgody z innym celem jest odrzucany. Plan z takim tekstem popraw na samą nazwę albo usuń linię.

## Przejście 1.9.0 → 1.9.1

Wydanie 1.9.1 jest PATCH (sekcja **Breaking** w `CHANGELOG.md` to „None.”) z poprawkami bez zmiany kontraktów.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.9.1`, potem `skillsync layers update core --ref v1.9.1`. Treść warstwy `core` się nie zmienia, więc `skillsync link` nie jest wymagany.
2. Uruchom ponownie działający `skillsync dashboard serve`: plik tymczasowy stanu serwera ma teraz rozszerzenie `.tmp` zamiast `.json`, a start serwera sprząta pozostałości starej postaci. Konsument katalogu stanu, który czytał `*.json`, nie trafi już na pusty plik tymczasowy.
3. Windows: dwa równoległe kroki `skillsync test-run` tworzące ten sam katalog (`.skillsync/runs/<przebieg>/tests`, `.skillsync/logs`, katalog blokad) nie kończą się już `BLOCKED` (kod 2) przez `PermissionError` ani przez fałszywe „Path escapes project” dla `.skillsync/logs/<id>`.

## Przejście 1.8.0 → 1.9.0

Wydanie 1.9.0 wprowadza globalny zakaz stopek, podpisów i trailerów narzędzi AI w tekstach wychodzących (sekcja **Breaking** w `CHANGELOG.md`).

1. **Rdzeń.** `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.9.0`, potem `skillsync layers update core --ref v1.9.0`, potem `skillsync link` w projektach (instrukcje, hak i ustawienie hosta).
2. **Przed aktualizacją sprawdź warstwy.** Warstwa (własna, organizacji, personal), której instrukcje, skille, role lub `workflow/` zawierają tekst takiej atrybucji, dostanie `FAIL` w `skillsync layers check`, a projekt `FAIL` w `doctor`. Przegląd: `git grep -n -i -E "generated (with|by)|made with|co-authored-by: *(claude|codex|copilot|cursor|gemini)|claude-session"` w warstwach i w plikach `AGENTS.md`/`CLAUDE.md`/`.github/copilot-instructions.md`; usuń takie linie u źródła.
3. **Trailer narzędzia AI w commitach przestaje być dozwolony** (dotąd leakguard go przepuszczał). `pre-push` i CI odrzucają nowe commity z takim trailerem lub stopką; commity już istniejące zostają bez zmian i `leakcheck --history` ich nie zgłasza. Opisy PR sprawdzisz `skillsync leakcheck --stdin`. Uwaga: `pre-push` i CI skanują zakres także na starych commitach, które do niego wchodzą (pierwszy push gałęzi bez `refs/remotes/<zdalne>/HEAD`, push po scaleniu gałęzi domyślnej); commit z takim trailerem w zakresie blokuje push, więc przed pierwszym pushem po aktualizacji sprawdź `skillsync leakcheck . --range <baza>..HEAD`.
4. **Hak poleceń w każdym projekcie z Claude Code.** `link` instaluje `guard-commands.py` i `attribution-patterns.json` także tam, gdzie wcześniej hooka nie było (projekty bez `feature` i `dispatch`: tylko zakaz, część usuwania wyłączona). Zakaz odmawia poleceń zapisujących tekst (`git commit`, `gh pr create`, `az repos pr create` itd.) z taką stopką lub trailerem, nie ma przełącznika w manifeście ani wyjątku. `doctor`: brak haka lub danych to FAIL.
5. **Ustawienie hosta.** `link` zapisuje w `.claude/settings.local.json` klucz `attribution` z pustymi `commit` i `pr` (pozostałe klucze zostają; wartość niepusta jest zastępowana z ostrzeżeniem). Dla wszystkich projektów użytkownika: `skillsync attribution --user` (jawnie). Twarda gwarancja na maszynie: wpis z `skillsync attribution --print-managed` w pliku ustawień zarządzanych hosta; skillsync go nie zapisuje.
6. **Instrukcja bazowa.** Akapit o kompromisie koszt/możliwości modeli przeniesiono z `_base.md` do `skills/workflow/references/planning.md` (nowa reguła zajęła jego miejsce; limit `base_max_bytes` zostaje 8192). Treść zasady o doborze modeli się nie zmienia; po `skillsync link` generowane `AGENTS.md`, `CLAUDE.md` i `copilot-instructions.md` nie mają już tego akapitu.
7. **Prototypy: arkusz silnika `prototype.css` zmieniony** (układ okien logowania i ustawienia hasła). Istniejący prototyp dostaje poprawkę dopiero po `skillsync prototype migrate <slug>` (plik silnika jest kopiowany do katalogu prototypu). Akceptacje ekranów zostają ważne: `prototype.css` nie wchodzi do skrótu ekranu, a `migrate` zapisuje skrót wymienianego pliku w `prototype.json` (zgodność ze starszym wzorem). `components.css` i `screens.css` bez zmian.
8. **`prototype serve`: dziennik tylko przez API.** `GET /<slug>/comments.json` i `GET /<slug>/comments.js` (także w korzeniu) zwracają `404` dla każdej roli, z `--login-to-view` i bez; tak samo działał już pokaz (`serve --demo`). Skrypt zewnętrzny, który pobierał `comments.json` po HTTP z `serve`, ma czytać `GET /_api/v1/prototypes/<slug>/operations` (te same operacje, ta sama bramka sesji; odpowiedź ma dodatkowo `people` i stan akceptacji) albo plik z dysku/repozytorium.
   Silnik prototypu nie wymaga zmian: pod `serve` czyta API, a na zwykłym hostingu statycznym (bez API skillsync) nadal czyta `comments.json` z tego hosta w trybie „tylko odczyt”. `migrate` nie ma nic do zrobienia; akceptacje i hashe ekranów bez zmian (plik jest poza hashem).
   Poufność się nie zmienia: API nigdy nie filtrowało operacji po roli, więc nowa jest spójność, nie ukrycie czegokolwiek.

## Przejście 1.7.0 → 1.8.0

Wydanie 1.8.0 ma dwie zmiany zachowania (sekcja **Breaking** w `CHANGELOG.md`): domyślny nasłuch Kokpitu (punkty 2–5) i wynik `prototype sync --check` (punkt 6). Pozostałe punkty to nowe funkcje, które włączają się same albo wymagają jednego polecenia. Flagi i schematy JSON zostają w `schema: 1`.

1. **Rdzeń.** `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.8.0`, potem `skillsync layers update core --ref v1.8.0`. Python 3.11 jest wspierany: polecenia z opcją między argumentami pozycyjnymi (`prototype sync <ścieżka> --json <slug>`, `prototype gate`, `prototype question wait` i inne) działają tak samo jak na 3.12 i nowszych; nic nie trzeba zmieniać.
2. **Kokpit: dwa gniazda i sieć lokalna (Breaking).** `skillsync dashboard serve <projekt>` bez flag portów działa teraz jako dwa gniazda: odczyt na 5140 na wszystkich interfejsach (`0.0.0.0`), zgody na 5141 tylko na tej maszynie (`127.0.0.1`). Wcześniej jedno gniazdo na pętli zwrotnej obsługiwało obie role. Co zobaczysz:
   - Adres zgód z tokenem podaje `skillsync dashboard url <projekt>`; adresy odczytu dla innych urządzeń: `skillsync dashboard url <projekt> --lan` (jeden na linię, w `--json` pole `lanUrls`). Strona odczytu odpowiada też pod nazwą maszyny (`<nazwa>`, `<nazwa>.local`); inna nazwa daje 403 z podpowiedzią flagi `--read-host`.
   - Start wypisuje ostrzeżenia: strona odczytu jest widoczna w sieci (plany, specyfikacje, wyniki; sekrety maskowane heurystycznie; ruch nieszyfrowany), jak wrócić do starego zachowania i że zgody są tylko lokalne.
   - Przy pierwszym nasłuchu na `0.0.0.0` zapora systemu może zapytać o dostęp: Windows Firewall (zezwól w sieci prywatnej, żeby zobaczyć stronę z telefonu; odmowa zostawia stronę lokalną), a na macOS zapora aplikacji.
   - Ustawienia trzymasz w sekcji `dashboard:` configu maszyny albo manifestu projektu (`local_only`, `read_bind`, `approve_bind`; zob. [manifest](manifest.md)); manifest projektu może tylko zawężać, szerszy adres to błąd `doctor` i BLOCKED przy `serve`.
3. **Jawne porty i zgody z sieci.** Skrypt lub usługa z jawnymi `--read-port/--approve-port`, z samym `--read-port` albo z `--no-approvals` ma od teraz gniazdo odczytu na `0.0.0.0` (wcześniej na pętli zwrotnej): plany, specyfikacje i wyniki są widoczne w sieci. Żeby zostało lokalnie, dodaj `--read-bind 127.0.0.1` albo ustaw `dashboard.local_only: true` (zob. punkt 4). Kto dawał zgody z telefonu lub innego komputera, dopisuje `--approve-bind 0.0.0.0` (albo `approve_bind: 0.0.0.0` w sekcji `dashboard:`); token zgód idzie wtedy nieszyfrowanym HTTP.
4. **Po staremu, tylko ta maszyna:** `dashboard.local_only: true` w configu maszyny ([configuration](configuration.md#pozostałe-klucze)) albo `--read-bind 127.0.0.1` przy starcie. Stary tryb jednego portu zostaje: `skillsync dashboard serve <projekt> --port 5140`. Uruchom ponownie działający `dashboard serve` i zatrzymaj stare procesy na portach 5140 i 5141: zajęty port daje BLOCKED z numerem portu i właścicielem (serwer nie przechodzi na inny port).
5. **`serve --host ADR` i `serve --approve-host NAZWA` bez flag portów** kończą się BLOCKED z podpowiedzią (dotąd znaczyły jeden port z bramką `Host`). Stary tryb, także za tunelem: `skillsync dashboard serve <projekt> --port 5140 --approve-host <nazwa tunelu>`. W trybie dwóch portów `--host` przesuwa tylko odczyt; zgody z sieci wymagają `--approve-bind 0.0.0.0`.
6. **`prototype sync --check` (Breaking).** Kończy się `FAIL` (kod 1, pole `missing`), gdy motyw nie definiuje wszystkich tokenów z `required-tokens.txt`; wcześniej tylko ostrzegał, a wynik to `PASS`. Dopisz brakujące tokeny (lista jest w komunikacie) w arkuszu z `prototype.theme.tokens_from` albo w `theme.css`. Nie ma przełącznika, który wyłącza kontrolę. `sync` bez `--check`, `init` i `migrate` nadal tylko ostrzegają.
7. **Prototypy: motyw, pokaz, migracja.**
   - `prototype.dark_theme: false` w manifeście wyłącza ciemny motyw i przycisk „Motyw”. Po dopisaniu klucza uruchom `skillsync prototype migrate <projekt> <slug>` (nowa kopia silnika i atrybuty `data-theme="light" data-proto-dark="off"` na `<html>`); akceptacje ekranów zostają, `migrate` pokazuje `acceptance.lost: 0`. Bez `migrate` stara kopia silnika zignoruje klucz.
   - `skillsync prototype serve <projekt> --demo` to pokaz tylko do odczytu bez kont (zob. [prototypes](prototypes.md#pokaz-tylko-do-odczytu-serve---demo)): domyślnie na `0.0.0.0`, strony są publiczne (`--host 127.0.0.1` zawęża), nie łączy się z `--login-to-view` (BLOCKED). Stara kopia silnika pokaże narzędzia komentowania (serwer i tak odmówi każdego zapisu), więc uruchom `prototype migrate`.
   - Uruchom ponownie działający `prototype serve`.
8. **Testy: `test-run`, kroki `[T]`, zakładka „Testy”.**
   - Testy kroku planu uruchamiaj przez `skillsync test-run <projekt> --run <id> --step <id> -- <polecenie>` (opcje: `--junit`, `--format`, `--allow-no-count`, `--allow-skips`, `--import PLIK --source-sha SHA`; zob. [cli](cli.md)). `validate` i `smart-test` nie zapisują zdarzeń testów; ręcznie puszczone komendy nie są widoczne na stronie. Zakładka „Testy” jest ukryta, dopóki przebieg nie ma pliku zdarzeń.
   - Kroki testowe oznacz w planie `[T]` (na początku lub końcu tytułu kroku w `## Progress` albo w komórce `Krok` tabeli). `checkpoint --status PASS` takiego kroku wymaga dowodu z `test-run` albo `--no-tests <powód>` (`doctor` ostrzega `tests-waived`).
   - Wynik `test-run` to `PASS` tylko przy znanej, dodatniej liczbie wykonanych testów; zero testów, nieznana liczba i pominięcia dają `BLOCKED`.
   - Lista testów na stronie zależy od narzędzia (szczegóły i granice: [test-adapters](test-adapters.md)):

     | Narzędzie | Lista testów i stan na żywo | Jak uzyskać listę |
     |---|---|---|
     | `unittest` | tak, stan „uruchomiony” | `python -m unittest -v` |
     | `pytest` | tak, stan „uruchomiony” | `pytest -v` (przy `-n`/xdist stan „uruchomiony” jest niewiarygodny); raport: `--junit-xml` |
     | `dotnet test` | tak, wynik po końcu testu | TRX: `--logger trx` (VSTest) albo `--report-xunit-trx` (Microsoft.Testing.Platform; `--output Detailed` drukuje też zaliczone) |
     | `cargo test` | tak (`--test-threads=1`: też stan „uruchomiony”) | domyślny format libtest |
     | Vitest | tak, po końcu testu | `--reporter=verbose`; bez niego same liczniki |
     | Karma | same liczniki | raport `karma-junit-reporter` i `--junit <plik>` dają nazwy |
     | `ng test` | liczniki; lista jak Vitest albo Karma | `--reporters=verbose` (Vitest) albo raport JUnit (Karma) |
     | Playwright | tak, po końcu testu | reporter `list` |
     | Cypress | tak, po końcu testu | reporter `spec` |

     Narzędzia webowe nie drukują linii startu pojedynczego testu, więc test jest „oczekujący” do wyniku. Linia `adapter <nazwa>` na stderr mówi, który adapter wybrano albo jak go wskazać (`--format <nazwa>`, `--format none`).
   - **Wyniki testów nie są maskowane** (Kokpit, także port odczytu widoczny w sieci lokalnej, i pliki `.skillsync/runs/<run>/tests/`): sprawdź, czy `.skillsync/` jest w `.gitignore` (`doctor`: `runs-not-ignored`), a kto chce maskę, ustawia `tests.mask: on` w `.github/.skillsync.yaml`. Maskowanie wiersza polecenia biegu jest heurystyką.
   - Konsument JSON `skillsync status` i Kokpitu: przyjmij nieznaną wartość `tests` w `plans[].needsHuman` (krok testowy zamknięty bez testów) oraz nowe opcjonalne pola `tests`, `progress.phases[].steps[].tests`, `lanUrls` i `bind` w plikach stanu. Wtyczka edytora ignoruje nieznane pola, a zakładkę „Testy” dostanie z własnym wydaniem.
9. **Haki Claude Code.** Po następnym `skillsync link` projekt dostaje w ignorowanym `.claude/settings.local.json` wpis `PreToolUse` na `Bash` i skrypty w `.claude/hooks/` (część usuwania i ostrzeżenie o testach: projekty ze skillem `feature`, `agentflow` albo `dispatch`; zakaz stopek narzędzi AI: każdy projekt z Claude Code, zob. „Przejście 1.8.0 → 1.9.0”):
   - `guard-commands.py` odmawia trwałego usuwania (`rm -r`, `git clean -f`, `git worktree remove --force`, `find -delete`, ...) poza katalogami tymczasowymi i odtwarzalnymi; odmowa podaje zamiennik (`trash -- <ścieżki>`). Jednorazowy wyjątek zatwierdza użytkownik (`SKILLSYNC_GUARD_EXCEPT='<powód>'`, ślad w `.skillsync/hook-exceptions.jsonl`). Klucze: `hooks.guard_delete: deny|off`, `hooks.delete_allow`.
   - Ten sam wpis niesie ostrzeżenie o szerokim biegu testów poza `skillsync test-run`: `guard-tests.py` i `test-tools.json` obok. Ostrzega, nigdy nie blokuje, i odzywa się po wykonaniu polecenia. Klucze: `hooks.guard_tests: warn|off`, `hooks.test_wrappers` (prefiksy liczone jak opakowanie), `hooks.wide_modules` (od ilu modułów `unittest` bieg jest szeroki, domyślnie 25).
   - `hooks: {guard_delete: off, guard_tests: off}` wyłącza obie te części, a wpis i skrypty zostają, bo niosą zakaz stopek narzędzi AI. Śledzony `settings.local.json` nigdy nie jest zapisywany. Hak nie widzi narzędzia PowerShell. `skillsync link --dry-run` pokazuje zmianę, `doctor` stan.

## Przejście 1.6.1 → 1.7.0

Wydanie 1.7.0 jest MINOR (sekcja **Breaking** w `CHANGELOG.md` to „None.”): nowe elementy Kokpitu i poprawki odczytu plików projektu.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.7.0`, potem `skillsync layers update core --ref v1.7.0`.
2. Uruchom ponownie działający `skillsync dashboard serve` (panel niewypchniętych commitów i przycisk powrotu na górę przychodzą z nowym kodem i zasobami strony). `skillsync prototype migrate` nie jest potrzebne: silnik prototypów się nie zmienił.
3. Wiersz `Prototyp:` (albo `Bramka prototypu:`) w nagłówku planu, który zawiera niewidoczny znak końca linii wklejony z dokumentu lub strony WWW (np. U+2028), jest teraz odrzucany z komunikatem podającym znak i jego pozycję; wcześniej był po cichu ucinany. Usuń znak i uruchom polecenie ponownie.
4. Windows: serwer uruchomiony przez program nadrzędny w osobnej grupie procesów zatrzymuj sygnałem CTRL_BREAK (kończy się kodem 0 i usuwa pliki stanu, jak Ctrl+C w konsoli). `Stop-Process` i `taskkill /F` nadal kończą proces natychmiast i zostawiają plik stanu; tabela jest w [dashboard-contract](dashboard-contract.md).
5. Konsument JSON-a Kokpitu: `delivery` ma nowe pola `commits` i `commitsMore` (zawsze obecne; bez gita `null` i `0`).

## Przejście 1.6.0 → 1.6.1

Wydanie 1.6.1 jest PATCH (sekcja **Breaking** w `CHANGELOG.md` to „None.”) z poprawkami maskowania sekretów na Kokpicie (sekcja **Security**).

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.6.1`, potem `skillsync layers update core --ref v1.6.1`.
2. Uruchom ponownie działający `skillsync dashboard serve` (proces sprzed aktualizacji ma w pamięci stary kod i nadal oddaje `GET /api/doc` bez maskowania) oraz `prototype serve`.
3. Uwagi o widoczności komentarzy i odpowiedzi trafiają do istniejącego prototypu dopiero po `skillsync prototype migrate` (kopiowany jest tylko plik silnika `prototype.js`; arkusze stylów się nie zmieniają, więc akceptacja ekranów pozostaje ważna).
4. Projekt, który śledzi w git dowiązania skilli: po `git worktree add` uruchom `skillsync link <worktree>`; `doctor` ostrzega o śledzonych plikach generowanych i podaje gotowe `git rm --cached`. Na Windows z `core.symlinks=false` git zapisuje śledzone dowiązanie jako zwykły plik: `doctor` nazywa ten stan, a `skillsync link <projekt>` zastępuje takie pliki.
5. Konsument JSON-a `doctor`: `reason` znalezisk „Missing installed skill” i o dowiązaniu bez celu kończy się podpowiedzią `run skillsync link <projekt>`, więc dopasowuj początek tekstu. Raport `guard` może mieć pola `skipped` i `reason`.
6. `layers check`, `doctor` i `link` ostrzegają (`rule-unreachable`) o wpisie `layer_rules`, którego `match` powtarza wcześniejszy: scal takie wpisy w jeden.

## Przejście 1.5.0 → 1.6.0

Wydanie 1.6.0 jest MINOR z jednym wpisem **Breaking** w `CHANGELOG.md`: konto zalogowane na serwerze prototypów bez roli eksperta dostaje przy `GET /_api/v1/questions`, `/_api/v1/questions/<id>` i trasach przebiegu `GET /_api/v1/prototypes/<slug>/questions[/<id>]` odpowiedź `200` z podglądem tylko do odczytu (`preview: true`) zamiast `403`; klient, który po `403` poznawał brak roli, ma czytać `preview`. Zapis nadal kończy się `403`. Reszta jest zgodna wstecz: nowe klucze `dashboard show` i `/api/status` są opcjonalne (`schema: 1`), a stary renderer je pomija.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.6.0`, potem `skillsync layers update core --ref v1.6.0`.
2. Tryb prezentacji prototypu dostają tylko prototypy po `skillsync prototype migrate` (zmiana arkusza stylów może unieważnić akceptację ekranów; lista jest w polu `acceptance` wyniku).
3. Kokpit na dwóch portach (opcjonalnie): jedno wywołanie `skillsync dashboard serve <projekt> --read-port 5140 --approve-port 5141` zastępuje dwie instancje (jedną z `--no-approvals`). Najpierw zatrzymaj stare procesy; oba porty muszą być wolne, inaczej start kończy się `BLOCKED` bez skutków ubocznych. Token zgód idzie zwykłym HTTP: w sieci nieznanej użyj `--approve-bind 127.0.0.1` albo tunelu SSH, a tunele kieruj na port odczytu. Port odczytu nie wymaga logowania i pokazuje treść pytań oraz loginy adresatów każdemu, kto ma do niego dostęp w sieci (świadoma decyzja właściciela): w sieci niezaufanej zawęź go przez `--read-bind 127.0.0.1`.
4. Warstwa, która dodaje pozycje do `workflow.review.prototype`, wymaga `core_min` 1.6.0 (starszy rdzeń nie ma profilu `prototyp`, `layers check` blokuje warstwę).
5. Konsument `skillsync status` ma przyjąć nieznaną wartość `acceptance` w `plans[].needsHuman`.
6. Uruchom ponownie działający `skillsync dashboard serve` i `prototype serve`.

## Przejście 1.4.1 → 1.5.0

Wydanie 1.5.0 jest MINOR z wpisem **Breaking** w `CHANGELOG.md` (decyzja właściciela): zgody z Kokpitu wymagają tokenu, więc własne skrypty i klienty, które wołają `POST /api/approve`, przestają działać bez dostosowania. Kokpit i wtyczka edytora tego samego wydania nie wymagają zmian.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.5.0`, potem `skillsync layers update core --ref v1.5.0`.
2. **Token zgód (Breaking).** `POST /api/approve` bez nagłówka `X-Approve-Token` dostaje `403` (`code: "approve_token"`). Własny skrypt albo klient bierze adres poleceniem `skillsync dashboard url <projekt>` (token to fragment `#zgoda=<token>`) i wysyła jego wartość w nagłówku. Otwarta karta ze starą stroną dostaje to samo `403`, dopóki nie zostanie otwarta ponownie z adresu z fragmentem (przeglądarka zapamiętuje token w `localStorage`).
3. Uruchom ponownie działający `skillsync dashboard serve` i `prototype serve`: działający proces ma w pamięci stary kod (bez tokenu zgód i bez ACL plików).
4. Windows: pliki, które POSIX trzyma w trybie 0600 (plik użytkowników, stan i tokeny logowania jednorazowego, `audit.jsonl`, config maszyny z `prototype.default_password`, plik stanu tokenu zgód), są prywatne przez ACL; plik zapisany przez starszą wersję jest naprawiany przy pierwszej komendzie, która go czyta lub zapisuje (jedna linia `ACL Windows: ...`). Ostrzeżenie „kontrola uprawnień 0600 pominięta na Windows” znika: konsument filtrujący jego tekst musi to uwzględnić.
5. Windows: pola ścieżek we wszystkich raportach CLI mają `/` (zob. lista w `CHANGELOG.md`); konsument porównujący je z natywną ścieżką (`C:\...`) musi porównywać z `/` albo normalizować (`Path(wartość)`). Linux i macOS bez zmian.
6. Nowy klucz `targets.<id>.committer_allow` w configu maszyny (strażnik wycieków; domyślnie pusta lista, bez klucza zachowanie bez zmian).
7. Maskowanie sekretów ze zmiennych środowiska działa od 8 znaków: sekret krótszy niż 8 znaków nie jest już maskowany w wyjściu (maskowanie wzorcowe bez zmian).

## Przejście 1.4.0 → 1.4.1

Wydanie 1.4.1 jest PATCH (zgodne wstecz w kontraktach: sekcja **Breaking** w `CHANGELOG.md` to „None.”), ale zmienia mechanizm blokady pliku zgód `approvals.jsonl` (zob. [dashboard-contract](dashboard-contract.md), „Blokada”).

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.4.1`, potem `skillsync layers update core --ref v1.4.1`.
2. **Uruchom ponownie działający `skillsync dashboard serve` PRZED pierwszą zgodą po aktualizacji i zaktualizuj każdą kopię `skillsync` (też z innego środowiska wirtualnego), z której wołasz `approvals record`.** Działający proces ma w pamięci stary kod i zapisuje zgody starą blokadą (plik `approvals.jsonl.lock` tworzony wyłącznie, `O_EXCL`), a nowy kod bierze blokadę systemową na tym samym pliku. Stary pisarz respektuje nowego (plik `.lock` istnieje przez cały czas jego trzymania, więc `O_EXCL` starego zawodzi i stary czeka), ale nowy nie widzi starego: otwiera plik `.lock` starego pisarza i blokuje go bez czekania, więc w tej samej chwili piszą obaj, a przy zwolnieniu nowy usuwa plik, który mógł być starego. Oba dopisują linię `O_APPEND` z `fsync`, więc nie uszkodzą pliku, ale mogą zapisać dwa razy tę samą parę słowo + sha. Czytelnicy zgód są na zdublowany wpis odporni (liczy się ostatni wpis na parę przebieg-słowo, test `test_a_duplicate_entry_in_the_file_is_harmless_for_the_readers`), więc skutek jest kosmetyczny. Po restarcie serwera i aktualizacji wszystkich kopii problem znika. Plik `approvals.jsonl.lock` pozostały po starym zapisie lub po awarii niczemu nie szkodzi: nowy kod go ignoruje.
3. Systemy plików bez blokad systemowych (niektóre udziały sieciowe, sterowniki FUSE): `approvals record` i zapis zgody z Kokpitu kończą się `BLOCKED` z powodem „file locks are not supported”, zamiast czekać (to jedyna zmiana zgodności tej wersji: stara blokada plikowa działała na każdym systemie plików z atomowym tworzeniem pliku). Trzymaj `.skillsync/` na dysku lokalnym. To samo rozróżnienie dotyczy blokad pytań do eksperta, komentarzy i użytkowników serwera prototypów (błąd 503 `lock_unsupported` zamiast `lock_timeout` po 5 s; polecenia `prototype user` zgłaszają `lock_unsupported`). Błąd `ENOLCK` (brak menedżera blokad) jest przez pierwszą połowę czasu oczekiwania ponawiany, bo bywa chwilowy.

## Przejście 1.3.0 → 1.4.0

Wydanie 1.4.0 jest MINOR (zgodne wstecz): sekcja **Breaking** w `CHANGELOG.md` to „None.”. Zbiera pięć zmian: szacunek czasu (`eta`) na Kokpicie, drobne poprawki techniczne (publiczny adres prototypów, JSON w `show`/`wait`, port dashboardu), znacznik pisania z odnowieniem i zwolnieniem, polecenia w komentarzach i decyzje programisty, oznaczenie niezaufanej treści w komendach `question`. Warstwa `core` ma `core_min: 1.4.0`:

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.4.0`, potem `skillsync layers update core --ref v1.4.0`.
2. Istniejące prototypy dostają nowy arkusz i silnik (stan przełączników, mniejsze pole komentarza, baner zapisu z godziną i „Zwolnij”) przez `skillsync prototype migrate`.
3. Pole `reason` w pytaniach do eksperta (`question withdraw --reason`): starsza wersja odrzuci plik `questions.json` z tym polem, więc zaktualizuj rdzeń u wszystkich pracujących na wspólnym projekcie, zanim ktokolwiek go użyje.
4. Raporty `prototype comments`, `prototype wait` i `question list|show|export|wait` mają dwa nowe klucze na początku (`untrusted`, `notice`); konsument pomijający nieznane klucze nie jest dotknięty.
5. Uruchom ponownie działający `prototype serve` i serwer Kokpitu.

## Przejście 1.2.x → 1.3.0

Wydanie 1.3.0 jest MINOR (zgodne wstecz): sekcja **Breaking** w `CHANGELOG.md` to „None.”. Dodaje marker „agent pisze ekrany” (`skillsync prototype writing`, blokada akceptacji i przywracania), czas pracy i czekania na Kokpicie, `skillsync leakcheck --text` i profil przeglądu `docs`; repozytorium rdzenia przestaje śledzić `docs/specs/**` i `docs/plans/**`. Warstwa `core` ma `core_min: 1.3.0`:

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.3.0`, potem `skillsync layers update core --ref v1.3.0`.
2. Istniejące prototypy dostają nowy silnik (baner zapisu) przez `skillsync prototype migrate`; do tego czasu starszy silnik pokazuje ogólny błąd przy zablokowanej akceptacji.
3. Uruchom ponownie działający `prototype serve`.

## Przejście 1.2.2 → 1.2.3

Wydanie 1.2.3 jest PATCH (sekcja **Breaking** w `CHANGELOG.md` to „None.”). Strona `/_experts` odświeża listę sama co 15 s, a tytuł karty pokazuje liczbę otwartych pytań, także blokujących; odpowiedzi `GET /_api/v1/questions` mają w `runs[]` pole `blocking`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.2.3`, potem `skillsync layers update core --ref v1.2.3`.
2. Uruchom ponownie działający `prototype serve`.

## Przejście 1.2.1 → 1.2.2

Wydanie 1.2.2 jest PATCH, ale sekcja **Breaking** w `CHANGELOG.md` wymienia zmiany zachowania (bez zmiany istniejących pól JSON): `skillsync prototype question purge --yes` usuwa domyślnie tylko pytania wycofane (otwarte bez odpowiedzi i komentarza wymagają `--include-open`), `question record` odmawia linii specu, która nie jest wierszem `[EKSPERT]` danego pytania, a Kokpit nie rysuje już sekcji „Pytania” aktu specu (pola `blockingQuestions` i `assumptions` zostają w JSON).

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.2.2`, potem `skillsync layers update core --ref v1.2.2`.
2. Skrypty, które czyściły pytania przez `question purge --yes`, dopisz `--include-open`, gdy mają usuwać także otwarte pytania.
3. Konsument JSON-u Kokpitu może czytać nowe pole `expertQuestions` (pytania otwarte we wszystkich przebiegach projektu).
4. Uruchom ponownie działające `dashboard serve` i `prototype serve`.

## Przejście 1.2.0 → 1.2.1

Wydanie 1.2.1 jest PATCH (sekcja **Breaking** w `CHANGELOG.md` opisuje zmianę lokalizacji pliku pytań). Pytania do eksperta są osobne dla każdego przebiegu:
`<root>/<slug>/questions.json` zamiast jednego `<root>/questions.json`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.2.1`, potem `skillsync layers update core --ref v1.2.1`.
2. Projekt z pytaniami i starym plikiem `<root>/questions.json`: `skillsync prototype question migrate . --dry-run` (plan), potem `skillsync prototype question migrate .`.
   BLOCKED `unassigned` oznacza pytania bez jednoznacznego przebiegu; rozstrzygnij je przez `--slug-for SPEC=SLUG`. Do czasu migracji serwer pokazuje stare pytania tylko do odczytu.
3. Uruchom ponownie działający `prototype serve`. Rejestracja sterownika `skillsync-questions` nie zmienia się, ale `merge` z ręczną formą projektową wymaga `--slug`.

## Przejście 1.1.x → 1.2.0

Wydanie 1.2.0 jest MINOR (zgodne wstecz): sekcja **Breaking** w `CHANGELOG.md` to „None.”. Dodaje pytania do eksperta domenowego: rolę `expert`,
konta z wieloma rolami, plik pytań przebiegu (`questions.json`), stronę `/_experts` i komendy `skillsync prototype question …` oraz `prototype user roles`.
Kolejność jest obowiązkowa, bo warstwa `core` ma `core_min: 1.2.0`. Warstwa `core` jest wydawana razem z rdzeniem, więc podniesienie jej `core_min` do wersji tego samego wydania nie jest zmianą MAJOR warstwy (reguły w tabeli i w sekcji „Co oznacza `core_min`” wyżej dotyczą rozjazdu między osobno wydawanymi warstwami):

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.2.0`, potem `skillsync layers update core --ref v1.2.0`.
2. Pozostałe warstwy: `skillsync layers update <id>` albo `skillsync pull`, potem `skillsync link`; uruchom ponownie działające `prototype serve`.

Plik kont i starszy rdzeń:

- konta ze starym polem `role` czytasz bez migracji, a odczyt niczego nie zapisuje;
- zapis jest zgodny wstecz: pole `role` zawiera najwyższą rolę ze zbioru rozumianego przez starszy rdzeń (`commenter`, `acceptor`, `developer`; kolejność `developer` > `acceptor` > `commenter`; konto tylko z `expert`
  ma `commenter`), a pole `roles` dochodzi obok tylko dla kont z rolą `expert` albo z kilkoma rolami;
- starszy rdzeń (1.1.x) czyta ten sam plik: ignoruje `roles`, więc widzi eksperta jako komentującego, bez eskalacji uprawnień;
  komendy `question` ma tylko rdzeń 1.2.0, dlatego `core_min` warstwy `core` blokuje jej linkowanie na starszym rdzeniu;
- `comments.json` i silnik prototypu nie zmieniają się; nowa funkcja `questions` w `GET /_api/v1/session` (`features`) to dodatek, a nie
  zmiana `server.version`.

Ręcznie, jeśli projekt używa pytań do eksperta: zarejestruj sterownik scalania `skillsync-questions`
([prototypes](prototypes.md#pytania-do-eksperta-w-gicie)) i uruchamiaj `serve` z `--login-to-view`.

## Przejście 1.1.1 → 1.1.2

Wydanie 1.1.2 jest PATCH (sekcja **Breaking** w `CHANGELOG.md` to „None.”). Nagłówek Kokpitu pokazuje „N niewypchniętych” albo „gałąź nie wypchnięta”, a silnik prototypu zawsze rysuje link „home” i przy więcej niż 5 ekranach buduje przełącznik z wyszukiwaniem.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.1.2`, potem `skillsync layers update core --ref v1.1.2`.
2. Istniejące prototypy dostają nowy silnik przez `skillsync prototype migrate` (albo `prototype sync`); uruchom ponownie działające `prototype serve` i `dashboard serve`.

## Przejście 1.1.0 → 1.1.1

Wydanie 1.1.1 jest PATCH (sekcja **Breaking** w `CHANGELOG.md` to „None.”). Poprawia działanie na Windows (kodowanie UTF-8 przy przekierowanym wyjściu, sprzątanie przerwanych klonów warstw, dowiązania do skilli bez celu), a Kokpit dostaje wspólny renderer `assets/dashboard-render.js`.

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.1.1`, potem `skillsync layers update core --ref v1.1.1`.
2. Host, który osadza renderer Kokpitu i przekazywał mu `actions.copyText`, usuwa ten element z `deps` (przyciski „Kopiuj” zniknęły); Kokpit działa bez zmian.

## Przejście 1.0.x → 1.1.0

Wydanie 1.1.0 jest MINOR (zgodne wstecz): nowe komendy i klucze, bez zmian niezgodnych (sekcja **Breaking** w `CHANGELOG.md` to „None.”).
Gdy któraś warstwa ma `core_min: 1.1.0`, kolejność jest obowiązkowa:

1. Rdzeń: `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.1.0`, potem `skillsync layers update core --ref v1.1.0`.
   Warstwa z `core_min` wyższym niż wersja generatora jest odrzucana (`layers check` i `link` zwracają BLOCKED).
2. Pozostałe warstwy: `skillsync layers update <id>` albo `skillsync pull`, potem `skillsync link`.

Co się zmienia dla użytkownika:

- nowe komendy: `skillsync dashboard show|serve|metrics`, `skillsync approvals record`, `skillsync prototype login-link`;
- nowy klucz manifestu `workflow.ceremony` (`full` | `demo`), bramka prototypu per faza (`[UI]` w tabeli kroków planu), klasy pytań `Q` w specu;
- alias `status-board` → `dashboard`: wpis `status-board` w `skills:` rozwija się do `dashboard` tylko wtedy, gdy żadna warstwa nie dostarcza skilla
  `status-board`. Warstwa, która nadal go ma, zachowuje własny skill; po jego usunięciu z warstwy alias zaczyna działać, a skrypty projektów
  odwołujące się do ścieżki `status-board/scripts/status_board.py` trzeba zmienić na `skillsync dashboard serve <projekt>`.

## Przejście maszyny na warstwy (wersja 1.0.0)

Generator 1.0.0 nie czyta dwóch wcześniejszych postaci configu i dla obu zwraca BLOCKED z instrukcją
`skillsync layers migrate`:

- config z kluczem `library:`;
- config z mostem: tymczasowa warstwa `core` oznaczona `synthetic` (tylko do odczytu).

Procedura jest dla obu taka sama; przy moście `layers migrate` zastępuje tymczasowy wpis prawdziwą warstwą `core`.
Config jest per maszyna: wszystkie kroki wykonujesz osobno na każdej maszynie.

### Warstwa `core`

Repo rdzenia ma katalog `library/` z warstwą `core` i jej `layer.yaml` (`version`, `core_min`). Jeśli warstwa `core` leży
w innym katalogu (np. własna kopia biblioteki), podaj jego ścieżkę w `--layer-source core=…`.

Katalog bez `layer.yaml` wymaga w kroku 3 `--kind core=core`. Przed kontrolą w kroku 7 dodaj w nim `layer.yaml` z polami `schema: 1`,
`id: core`, `kind: core`, `version` i `core_min`. Bez tego pliku `layers check` i `link` zwracają BLOCKED (2,
`layer-yaml-missing`), a `doctor` zgłasza błąd (FAIL, 1); `layers migrate` tylko ostrzega.

### Kroki

1. **Kopia.** Zrób kopię configu (`~/.config/skillsync/config.yaml` albo plik wskazany przez `SKILLSYNC_CONFIG`) oraz kopie
   manifestów projektów i definicji usługi watch.
2. **Przepięcie generatora** na wersję 1.0.0 (dowiązanie albo pakiet). Nie restartuj jeszcze usługi watch i nie wykonuj `link`:
   nowy generator czyta config dopiero po migracji (kroki 3–4).

   Linux z checkoutu: usuń dowiązanie `~/.local/bin/skillsync`, potem `uv tool install --force git+https://github.com/BATUSystems/skillsync@v1.0.0` i sprawdź `skillsync --version`. `skillsync-ctl` zostaje w checkoucie (nie wchodzi do pakietu).
3. **Dry-run.** Sprawdź plan migracji:

   ```bash
   skillsync layers migrate --layer-source core=<lokalny klon repo skillsync>/library
   ```

   Dla warstw `org` i `personal`, które mają lokalne checkouty, dodaj `--layer-source <id>=<ścieżka>`. Dla każdej warstwy bez
   `layer.yaml` (także `core`) dodaj `--kind <id>=<rodzaj>` (`core`, `org` albo `personal`). Dla warstw `org` dodaj
   `--match <id>=<glob>`.
4. **Zapis.** Powtórz polecenie z `--apply`. Generator zapisuje kopię zapasową configu przed zmianą.
5. **Manifesty (opcjonalnie).** Usuń z manifestów projektów ignorowane ustawienie źródła biblioteki:

   ```bash
   skillsync layers migrate --manifests          # podgląd zmian
   skillsync layers migrate --manifests --apply  # zapis
   ```

   Kopie zmienionych manifestów trafiają do `~/.local/share/skillsync/backups/manifests/<czas>/`. Bez tego kroku manifesty
   zostają bez zmian (ustawienie jest ignorowane z ostrzeżeniem).
6. **Hooki warstw zapisywalnych.** Dla każdej warstwy `org` i `personal` z lokalnym checkoutem uruchom
   `skillsync leakguard install-hook <ścieżka warstwy>`, aby hooki `pre-commit` i `pre-push` działały bez zmian w repo.
7. **Kontrola.** `skillsync layers check` (PASS wymaga `layer.yaml` warstwy `core`, patrz „Warstwa `core`”, i hooków
   z kroku 6: bez nich FAIL `hook-missing`).
8. **Restart usługi watch** i `skillsync link` wszystkich projektów z `discover_paths`.
   Na Linuksie restart: `skillsync-ctl restart` w checkoucie repo.

   Na macOS i Windows usługi watch nie ma: zatrzymaj ręcznie uruchomione `skillsync watch` i uruchom je ponownie.
9. **Doctor.** `skillsync doctor <projekt>` w każdym projekcie: oczekiwany PASS.

### Zakończenie migracji

`legacy_library` to ścieżka starej biblioteki zapisana przez `layers migrate`. Służy do rozpoznawania dowiązań
utworzonych przez starą konfigurację.

```bash
skillsync layers migrate --finish          # podgląd
skillsync layers migrate --finish --apply  # usuwa legacy_library z configu tej maszyny
```

Wykonaj `--finish --apply`, gdy `skillsync layers check --isolation` daje PASS (`--finish` wymaga też
`isolation.allowed_layers` w configu).

Często `legacy_library` to ten sam katalog co warstwa `core`: wtedy go nie usuwaj, `--finish` przechodzi. Gdy warstwa `core`
wskazuje inny katalog, `--finish` zwraca BLOCKED (2), dopóki stary klon spod `legacy_library` istnieje: przenieś z niego
lokalne zmiany i usuń go.

### Cofnięcie

1. Przywróć poprzednią wersję generatora (odwrotność kroku 2): generator 1.0.0 zwraca BLOCKED dla przywróconego configu
   z `library:`.
2. Przywróć kopię configu i kopie manifestów oraz dowiązania i definicję usługi watch.

### Znane ograniczenie

Przed `layers migrate` config zawiera najwyżej jedną warstwę `personal`.

Przy kilku warstwach `personal` `layers migrate` kończy się BLOCKED (`More than one personal layer: <id>, <id>`) i niczego
nie zapisuje; w regułach (`layer_rules`) każda reguła może mieć najwyżej jedną warstwę `personal`.

### Reguła domyślna

Reguła `**` dla projektów bez innej reguły tworzy `layers migrate` albo ręcznie `skillsync layers use <personal> --match '**'`.
`layers add` i `layers init` tylko ostrzegają o jej braku.

### Warstwy zdalne

`--layer-source` przyjmuje wyłącznie ścieżki lokalne. Warstwę zdalną dodaj po migracji:
`skillsync layers add <id> --kind <rodzaj> --source <URL>`.

## Windows z instalacji uv

Aktualizacja maszyny z Windows, na której rdzeń stoi jako narzędzie uv (maszyna z instalacją sprzed kilku wydań). Polecenia z katalogu projektu, nie z katalogu domowego.

1. `uv tool install --force git+https://github.com/BATUSystems/skillsync@vX.Y.Z` (docelowy tag).
2. `skillsync layers update core --ref vX.Y.Z` (zapisuje kopię configu `.bak-<czas>`).
3. W katalogu projektu `skillsync layers check`. Dla każdej warstwy zapisywalnej: `skillsync leakguard install-hook <ścieżka warstwy>`; bez hooków `layers check` kończy się FAIL `hook-missing`.
4. `skillsync layers update <id warstwy org>`.
5. `skillsync link <projekt> --dry-run`, potem `skillsync link <projekt>`, na końcu `skillsync doctor <projekt>`.

Co zobaczysz po drodze:

- **`layers list` i `layers check` zależą od katalogu.** Pokazują warstwy według reguł dla bieżącego katalogu: poza projektem tylko `core`, w katalogu projektu także warstwę org. Sprawdzaj z katalogu projektu.
- **Projekt dowiązany jeszcze do starej biblioteki.** `doctor` przed `link` zwraca BLOCKED „Path escapes project: .github/skills/…”. `link` przepina dowiązania na warstwy (część skilli wskazuje wtedy katalog cache `composed`), usuwa przestarzały plik roli i odświeża zadanie startowe edytora.
- **Zadanie startowe edytora** (`.vscode/tasks.json`, `runOn: folderOpen`): stara definicja wołała `python <klon generatora>/skillsync link …` i po migracji configu na warstwy kończyła się `KeyError: 'library'`. `link` z nowej wersji przepisuje ją na plik wykonywalny z instalacji uv; edytor trzyma starą definicję do przeładowania okna.
- **Dwie komendy `skillsync` na PATH.** Obok pliku z instalacji uv może leżeć stary skrypt-opakowanie klonu; obowiązuje pierwsza. Sprawdź `Get-Command skillsync -All` (PowerShell) albo `where skillsync`.
- **Manifest.** `doctor` ostrzega o ignorowanym `sync: {library: …}` i o przemianowanej roli `Explore` → `explore`. `skillsync layers migrate --manifests` obejmuje tylko projekty z `discover_paths`; w projekcie spoza listy usuń klucz ręcznie.
- **Rekord domenowy z dwukropkiem w nagłówku.** `doctor` zgłasza błąd YAML przy niecytowanej wartości zawierającej „: ”; ujmij ją w apostrofy.
- **Warstwa prywatna** wymaga dostępu do jej repozytorium z tej maszyny; bez niego generowane instrukcje nie zawierają części pochodzących z tej warstwy.

## Ograniczenia na poszczególnych systemach

Zakres wsparcia systemów opisuje tabela w [README](../README.pl.md#wymagania).

Aktualizacja maszyny Windows z instalacji uv: sekcja „Windows z instalacji uv” wyżej (natywny Windows jest poza drogą instalatora (`install.sh`): WSL2). Maszynę macOS przenosisz na warstwy tak samo jak Linuksową: `skillsync layers migrate` (sekcja „Przejście maszyny na warstwy (wersja 1.0.0)”), a aktualizację wykonujesz według [installation](installation.md#aktualizacja).

## Co dalej

Zmiany między wersjami opisuje wyłącznie [CHANGELOG](../CHANGELOG.md); kroki po stronie użytkownika są w sekcjach „Przejście …” wyżej (najnowsza na górze). Przed przejściem na nową wersję MAJOR zacznij od sekcji „Przejście na nową wersję MAJOR”.
