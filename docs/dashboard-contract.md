# Kontrakt JSON dashboardu (`schema: 1`)

Kokpit (`skillsync dashboard`) to strona projektu: ten sam stan, który widzi człowiek w przeglądarce, jest dostępny jako JSON.
Kontrakt jest wspólny dla renderera strony, innych konsumentów (np. IDE) i testów. Przykłady wejścia i oczekiwanego
wyniku: `tests/fixtures/dashboard/<przypadek>/input/` i `expected.json`.

## Komendy

| Komenda | Zachowanie |
|---|---|
| `skillsync dashboard show <projekt> [--json] [--plan <rel>] [--html] [--manifest PLIK]` | drukuje kontrakt `schema: 1` (JSON; bez `--json` ten sam JSON, formatowany); tylko odczyt, bez zapisu do projektu; `--plan` wybiera plan (ścieżka względna, np. `docs/plans/<plik>.md`), bez niego plan wybierany jest automatycznie (`planAuto: true`); `--html` dodaje pola renderowane przez `/api/status`: `result.html`, `result.moreHtml`, `result.moreLines` i pola `…Html` w linii (ta sama maska i ten sam strażnik HTML co na serwerze; bez pól zależnych od żądania); `--manifest PLIK`: manifest spoza repozytorium zamiast `.github/.skillsync.yaml` |
| `skillsync dashboard serve <projekt> [--port N] [--read-port N --approve-port M] [--read-bind A] [--approve-bind A] [--host H] [--approve-host H] [--read-host H] [--standalone] [--all-tabs] [--json] […]` | serwer HTTP nad tym samym JSON (`/api/status`, strumień zmian `/events`, przyciski zgód i logowanie kontem `approver`); bez flag portów: jedno gniazdo strony na 5140 (wszystkie interfejsy; zgody tylko z sesji `approver`, lokalnie albo przez TLS), `--port N`: jedno gniazdo na 127.0.0.1, `--read-port`/`--approve-port`: jawne numery (sekcja „Serwer”); port wybiera się per projekt, by strony nie kolidowały; pełna składnia (m.in. `--plan`, `--no-approvals`, `--prototype-port`, `--session-url`, `--trust-proxy`, `--public-url`) w sekcji „Serwer”; `--allow-proxy-headers` jest BLOCKED |
| `skillsync dashboard metrics <projekt> <run-id> [--json] [--plan <rel>] [--manifest PLIK]` | ogólne metryki przebiegu: czas podkroków `Fn.k` z checkpointów, liczby rund i porażek; podkrok bez danych jest oznaczony jawnie (sekcja „Metryki przebiegu”) |
| `skillsync dashboard tests <projekt> <run-id> [--step ID] [--attempt N] [--group NAZWA] [--limit N] [--offset N] [--manifest PLIK] [--json]` | testy jednej próby: treść `GET /api/tests` dla zalogowanej sesji (`run`, `step`, `attempt`, `group`, `total`, `offset`, `limit`, `hasMore`, `tests[]`, porażki pierwsze) plus `schema: 1` i `status: "PASS"`; ta sama maska (`tests.mask`); bez `--attempt` najnowsza próba kroku, bez `--step` bieg bez kroku; `--limit` domyślnie 500, najwyżej 5000 (sekcja „`tests`”) |
| `skillsync dashboard url <projekt> [--port N] [--host H] [--read] [--lan] [--all-tabs] [--json]` | drukuje adres działającego serwera (zgody, `--read`: odczyt, `--lan`: adresy dla innych urządzeń; sekcja „Plik stanu i `dashboard url`”) |
| `skillsync approvals record <projekt> --word "GO plan\|GO implement\|CP\|READY" --run <run-id> [--sha <git sha>] [--target X] [--branch Y] [--file docs/…] [--expect-plan-state <status>] --source <cli\|ide> [--json]` | zapisuje zgodę użytkownika (patrz niżej; `dashboard` ustawia tylko serwer) |

Kody wyjścia (jak pozostałe komendy workflow): `0` = PASS, `2` = BLOCKED (błąd danych wejściowych, odmowa zapisu, brak
projektu lub przebiegu). Raport komend zapisujących i `metrics --json` to JSON z polami `schema`, `status` (`PASS` albo
`BLOCKED`) i `reason` przy odmowie; tak samo `dashboard tests` (brak próby, zła nazwa, brak manifestu = `BLOCKED`). `skillsync approvals wait` (odczyt zgód, zob. [cli](cli.md)) kończy się `3` przy przekroczeniu czasu.

### `approvals record`

- Dopisuje jedną linię JSON do `.skillsync/runs/<run-id>/approvals.jsonl` pod blokadą plikową (jedyne źródło, które czyta
  `skillsync approvals wait`). Pola wpisu: `schema`, `at` (UTC), `word`, `sha`, `by`, `source` (`cli`, `dashboard` albo
  `ide`), opcjonalnie `file`, `run`, `plan`, `planState`, `target`, `branch`, `ahead`, `mode`, `identity` (tylko zgody sesji [tożsamości właściciela](#tożsamość-właściciela): `owner`), `via` (tylko zgody z gniazda zgód trybu dwóch gniazd, zapisuje
  je serwer; obiekt `{port, host, peer}`, zob. „Ślad zgody”), `worktree` (tylko zgody z serwera projektu: nazwa katalogu zakładki, która dała zgodę, 1–128 drukowalnych znaków; wyłącznie do audytu, czytelnicy ją pomijają; zob. „Serwer projektu i zakładki”). Wpis z `record` ma zawsze `at`
  (`YYYY-MM-DDTHH:MM:SSZ`), `run` (= `--run`) i `by` (nazwa użytkownika systemu, `unknown`, gdy jej nie da się odczytać);
  pola opcjonalne bez wartości są pominięte (nie `null`). `planState` (tylko `CP`/`READY`): status planu, którego linia `Przebieg:`
  wskazuje ten przebieg (`draft`, `approved`, `in_progress`, `done`, `archived`), w chwili zgody; wypełnia go sam zapis
  (`approvals record`, przycisk strony) z planu przebiegu, nie z planu oglądanego na stronie; bez planu przebiegu albo ze statusem
  spoza listy pole jest pominięte. Pole `plan` nadal jest ścieżką planu. Wartości tekstowe przechodzą przez maskowanie sekretów.
- `--sha` (7–64 znaków hex, małe litery): dla `GO plan`/`GO implement` git blob sha zatwierdzanego pliku (domyślnie: sha
  pliku z `--file`), dla `CP`/`READY` HEAD gałęzi roboczej, którą zgoda wypchnie (domyślnie HEAD repozytorium projektu,
  odczytany z `.git` bez uruchamiania git). Bez `--sha` i bez czytelnego HEAD (projekt bez `.git`): `BLOCKED`. Słowo GO
  bez `--file` i bez `--sha` = `BLOCKED` (sha zgody GO to zawsze sha pliku, nigdy HEAD).
- `--source`: komenda przyjmuje `cli` albo `ide` (panel IDE woła ją bez terminala, więc TTY nie jest wymagane).
  `--source dashboard` z komendy = `BLOCKED` (kod `2`): tę wartość ustawia wyłącznie serwer dashboardu, wołając
  `status.record_approval(..., source="dashboard")` we własnym procesie.
- `--file` tylko dla słów GO: `docs/specs/*.md` dla `GO plan`, `docs/plans/*.md` dla `GO implement` (plik zwykły, nie
  dowiązanie, nie `README.md`); dla `CP`/`READY` → `BLOCKED`. `--target`/`--branch`: nazwa gałęzi.
- Odmawia (kod `2`) drugiego zapisu tego samego słowa z tym samym `sha` i tym samym `planState` w tym samym przebiegu (dla GO:
  ta sama wersja pliku, dla CP/READY: ten sam HEAD przy tym samym statusie planu; porównanie dotyczy OSTATNIEGO wpisu tego słowa w przebiegu
  (jak `after` przycisku), więc po sekwencji `CP`(`in_progress`, S), `CP`(`done`, S), `CP`(`in_progress`, S) trzeci zapis jest dozwolony; `CP` zapisane w trakcie realizacji nie blokuje `CP`
  po zamknięciu planu przy tym samym HEAD; wpis bez pola ma `planState` pusty, więc nie zmienia wyniku); nieznane słowo, zły `--source`, run-id spoza wzorca `[A-Za-z0-9][A-Za-z0-9_.-]{0,79}`, brak
  katalogu przebiegu, dowiązanie na drodze `.skillsync/runs/<run-id>` lub dowiązany `approvals.jsonl`, plik, który
  przekroczyłby 256 KiB (czytelnicy pomijają większy plik w całości), albo blokada trzymana dłużej niż 10 s też kończą się
  `BLOCKED`.
- `--expect-plan-state <status>` (tylko `CP`/`READY`; `draft`, `approved`, `in_progress`, `done` albo `archived`): zapis odczytuje status planu przebiegu pod tą samą blokadą pliku, co zapis, porównuje go z podanym przed testem duplikatu i odmawia (kod `2`, `status: BLOCKED`, dodatkowe pole raportu `code: plan_state_changed`, nic nie zapisane), gdy status jest inny albo nieznany (brak planu z `Przebieg:`, brak linii `Status:`, status spoza listy, plan ponad limit rozmiaru). Komunikat: `approvals record: plan state changed (expected <X>, current <Y>); consent not recorded`, `<Y>` = `unknown` przy nieznanym. Zapisany wpis ma `planState` równy podanemu. Wartość spoza listy, flaga ze słowem GO i flaga razem z jawnym `plan_state` (API) to zwykłe `BLOCKED` bez `code`. Odmowa z powodu rozmiaru pliku albo zajętej blokady poprzedza porównanie i też nie ma `code`. Serwer wywołuje tę samą funkcję (`expect_plan_state`), zob. `POST /api/approve`.
- Blokada: blokada systemowa na pliku `approvals.jsonl.lock` w katalogu przebiegu (`fcntl.flock` na POSIX,
  `msvcrt.locking` na Windows), ta sama implementacja (`locks.FileLock`; `prototype_server.FileLock` to ten sam obiekt) co blokady pliku pytań, komentarzy
  i użytkowników serwera prototypów. Nie ma pojęcia „porzuconej” blokady ani jej przejmowania: o zajętości decyduje
  jądro, a zakończenie procesu (także awaria) zwalnia blokadę. Plik `.lock` jest tymczasowy: zapis usuwa go jeszcze
  pod blokadą, a kolejny pisarz sprawdza po `flock`, że ścieżka nadal wskazuje plik, który zablokował (inaczej
  otwiera nowy), więc usunięcie nie narusza wzajemnego wykluczania. Treść i wiek istniejącego pliku `.lock` (resztka po
  starszym zapisie albo po awarii) nie mają znaczenia. Czekanie najwyżej 10 s (`BLOCKED`, powód „locked by another
  writer”). System plików bez blokad systemowych (część udziałów sieciowych i sterowników FUSE: ENOTSUP, ENOLCK)
  daje od razu `BLOCKED` z powodem „file locks are not supported”, bez czekania; `.skillsync/` trzymaj wtedy na dysku
  lokalnym. Kontrola duplikatu, dopisanie linii i `fsync` odbywają się pod blokadą; urwana ostatnia linia pliku nie
  łączy się z nowym wpisem. Czytelnicy zgód (`read_approvals`, Kokpit) nie biorą blokady, a zdublowany wpis tego samego
  słowa i sha jest dla nich nieszkodliwy (ostatni wpis na parę przebieg-słowo wygrywa; ślad na stronie pokazuje
  wpisy tak, jak zapisano).
- Raport (JSON na stdout, także bez `--json`): `schema`, `status` (`PASS`/`BLOCKED`), `reason`, `entry` (zapisany wpis albo
  `null` przy odmowie), przy `PASS` także `path` (ścieżka pliku względem projektu). Ta sama funkcja rdzenia
  (`status.record_approval`) służy serwerowi dashboardu; polecenie nie uruchamia podprocesów.
- Zgodę wyraża wyłącznie użytkownik (wpisuje komendę sam albo naciska przycisk strony, którą woła serwer). Agent tej komendy
  nie wywołuje: wiadomość agenta nie jest zgodą. To reguła tekstowa (skill `dashboard`, `feature`), nie zabezpieczenie
  techniczne: proces tego samego użytkownika systemu może wywołać komendę albo `POST /api/approve` na loopbacku. Ślad
  zostawia `source` (`cli`/`ide` z komendy, `dashboard` tylko z serwera) i `by`; granicą zaufania jest maszyna.
- Konsument (sesja `feature`) przyjmuje „GO plan”, „GO implement”, „CP” i „READY” także z wpisu o `source: dashboard` z sha
  równym bieżącemu („CP”/„READY”: `sha` = HEAD; GO: `shaAfter` = blob sha pliku z `file`). Jedyny wpis zapisywany przez sesję to ślad odbioru po słowie wpisanym w niej przez
  użytkownika (skill `feature`). Pola `by`, `role` i
  `session` są śladem audytu, nie weryfikacją: czytelnicy zgód po nich nie rozstrzygają.

## Zasady zmian

- Po publikacji kontrakt zmienia się wyłącznie addytywnie: nowe klucze, nowe dozwolone wartości wyliczeń, nowe pola
  opcjonalne. Konsument ignoruje nieznane klucze.
- Zmiana łamiąca (usunięcie lub zmiana typu/semantyki klucza) podnosi `schema` i wymaga nowego opisu oraz fixtures.
- Pola `null` są zawsze obecne (klucz nie znika), chyba że opis mówi „opcjonalne”: wtedy klucz może być nieobecny.
- Tablice zachowują kolejność z opisu; obiekty w fixtures mają klucze posortowane alfabetycznie (kolejność kluczy nie jest
  znacząca).

## Normalizacja w fixtures

`expected.json` to wynik `dashboard show` dla `input/` po normalizacji, aby wynik nie zależał od maszyny i czasu:

- `input/` jest kopiowany do katalogu o nazwie `demo`, więc `project.name` = `demo`; `project.path` zastąpione `<root>`;
- wszystkie pliki wejściowe mają czas modyfikacji `2026-01-11T10:00:00Z`, strefa `UTC` (stąd `mtime`, `lastUpdate`,
  `run.lastReportAt` = `2026-01-11T10:00:00+00:00`);
- `generatedAt` zastąpione `2026-01-12T12:00:00+00:00`, `app.version` zastąpione `<version>`, `milestoneSource.path` (gdy pole jest)
  zastąpione `<root>`;
- bez repozytorium git (wejście to same pliki tekstowe): `git.*` ma wartości `null`, `delivery.ahead` = `null`, `delivery.commits` = `null`, `delivery.commitsMore` = `0`;
- wyjątek: przypadek `cp-ready` wymaga repozytorium; test zakłada w kopii `input/` repozytorium git (gałąź `feat/demo`,
  jeden commit, neutralna tożsamość, bez `origin`), a sha HEAD (pełne, 12, 8 i 7 znaków) zastępuje `<head>`. Wariant
  `expected-after.json` to wynik po zapisie zgody `CP` przez `record_approval` (źródło `dashboard`, w procesie testu): w zapisanym wpisie `at` = `2026-01-12T12:00:00Z`,
  `by` = `user`, a godzina w `reason`/`blocked` = `12:00`;
- `project.worktree`: bez repozytorium `null`; `cp-ready` (repozytorium zakładane w teście) ma `{kind: "main", name: "demo", path: "<root>", mainPath: null}`
  w `expected.json` i `expected-after.json`. Przypadek `worktree` nie ma katalogu w fixtures (`input/` nie może zawierać `.git`):
  test `test_skillsync_dashboard_workdir.py` buduje w katalogu tymczasowym repozytorium `demo` i jego powiązany worktree
  (`git worktree add`) i porównuje po normalizacji: `path` → `<root>`, `mainPath` (gdy nie `null`) → `<main>`, `name` = `demo`;
- JSON: `sort_keys`, wcięcie 2, `ensure_ascii=false`, końcowy znak nowej linii.

## `project.worktree`

Pole addytywne `schema: 1`: `project.worktree` to obiekt `{kind, name, path, mainPath}` albo `null`; klucz jest zawsze obecny.

| Pole | Typ | Opis |
|---|---|---|
| `kind` | `"main"` \| `"worktree"` | `main`: `.git` jest katalogiem albo plikiem `gitdir:` do katalogu bez `commondir` (submoduł, `--separate-git-dir`); `worktree`: `.git` jest plikiem `gitdir:` do katalogu z `commondir` (powiązany worktree). Nowe wartości addytywnie |
| `name` | string | nazwa katalogu projektu (`project.name`) |
| `path` | string | `project.path`, w postaci podanej serwerowi (bez rozwiązywania dowiązań) |
| `mainPath` | string lub `null` | dla `worktree`: katalog nadrzędny wspólnego katalogu git, gdy ten nazywa się `.git`; ścieżka w postaci rozwiązanej, więc przy dowiązaniu (np. `/var` → `/private/var`) `path` i `mainPath` mogą mieć różne prefiksy. Dla `main` i dla wspólnego katalogu o innej nazwie `null` |

Rozpoznanie czyta wyłącznie `.git` (plik albo katalog) i, dla powiązanego worktree, plik `commondir` w katalogu z `gitdir:`, z limitem rozmiaru; względny `gitdir:` jest liczony od katalogu projektu, względny `commondir` od katalogu git (tego z `gitdir:`); proces `git` nie jest uruchamiany. Odczyt `gitdir`/`commondir` jest wspólny z polami `git.*`.

`project.worktree` = `null`: brak `.git`, katalog podrzędny repozytorium (`.git` leży wyżej, nie jest szukany) oraz każdy błąd odczytu, w tym uszkodzony powiązany worktree (brak katalogu wskazanego przez `gitdir:`, nieczytelny `commondir`); uszkodzony worktree nie jest `main`. `commondir` liczy się tylko przy `.git` będącym plikiem `gitdir:`: `.git` będący katalogiem to zawsze `main`, także z plikiem `commondir` w środku. `commondir` wskazujący nieistniejący katalog to świadomie nadal `worktree`, a `mainPath` (gdy ten katalog nazywa się `.git`) wskazuje nieistniejącą ścieżkę: nic nie jest sprawdzane poza odczytem plików.

Zgodność wsteczna: starszy serwer nie ma pola, konsument traktuje brak klucza jak `null` (pole opcjonalne dla konsumenta, w fixtures zawsze obecne).

## `worktrees[]`

Pole opcjonalne `schema: 1`: lista zakładek serwera projektu (zob. „Serwer projektu i zakładki”). Dodaje je wyłącznie `GET /api/status`, i tylko gdy serwer ma więcej niż jedną zakładkę; serwer z jedną zakładką, serwer `standalone` i `dashboard show` pola nie mają (brak klucza = jedna zakładka). Lista jest jednakowa dla każdej zakładki (to lista serwera, nie zakładki, o którą pytano) i nie zawiera tokenów.

| Pole | Typ | Opis |
|---|---|---|
| `id` | string | `main` (główny katalog) albo 12 znaków szesnastkowych (skrót ścieżki worktree); klucz zakładki w `?tab=` |
| `name` | string | nazwa katalogu zakładki |
| `path` | string | ścieżka katalogu po `realpath`, w postaci posix |
| `kind` | `"main"` \| `"worktree"` | główny katalog albo powiązany worktree |
| `branch` | string lub `null` | gałąź z `HEAD` zakładki (odczyt z plików, bez `git`); `null` przy odłączonym HEAD |
| `head` | string lub `null` | pierwsze 12 znaków HEAD zakładki, z plików gita |
| `current` | bool | `true` dla zakładki domyślnej serwera (katalog, w którym uruchomiono `dashboard serve`; bez `?tab=` otwiera ją strona i API) |
| `lastActivity` | string lub `null` | najnowszy czas modyfikacji pliku przebiegu, planu lub checkpointu zakładki (plik, który nie jest zwykłym plikiem, na przykład link, jest pomijany), a w trybie `attached` także znacznika `.skillsync/dashboard-attach` worktree (tryb `auto` go pomija; główny katalog znacznika nie ma); ISO 8601 UTC z dokładnością do sekundy; `null` = brak śladu |
| `waiting` | bool | czy sesja tej zakładki czeka na użytkownika (wskaźnik „czeka” na pasku zakładek); semantyka niżej |

`branch`, `head` i `lastActivity` są odświeżane razem z listą zakładek (co 2 s, bez uruchamiania `git`).

`waiting` liczy obserwator serwera dla **każdej** zakładki, także tej, której nikt nie ogląda, wyłącznie z plików zakładki (bez `git` i bez budowania pełnego statusu), ale tylko gdy zmieni się podpis plików (plany, specyfikacje, w tym spec spoza `docs/specs` wskazany w planie linią `Spec:`, `checkpoints.md`, `approvals.jsonl`, HEAD) albo po 30 s od ostatniego liczenia (pełne przeliczenie planów, więc zimny cache planów nie zna `Spec:` do pierwszego przeliczenia): wybiera plan tak jak status, czyta tekst `czeka na …` ze statusu planu lub speca i najnowszy `czeka:` z checkpointów, po czym odejmuje to, co `approvals.jsonl` przebiegu już zawiera (GO plan i GO implement: jakikolwiek wpis tego słowa; CP i READY: wpis z sha zaczynającym się od HEAD zakładki). Jest to lżejszy odpowiednik `waiting[]` pełnego statusu: nie widzi oczekiwania na prototyp ani na pytania eksperta, więc może dać `false` tam, gdzie pełny status ma niepuste `waiting[]`, ale po udzielonej zgodzie nie da `true`. Do pierwszego przebiegu po starcie (dla 16 zakładek po ok. 220 plików ok. 3,8 s w wątku obserwatora) i przy błędzie odczytu zakładki wartość to `false` albo ostatnia znana. Dokładny stan zakładki, którą oglądasz, to jej własne `waiting[]`. Znane ograniczenie: podpis tych plików to nazwa, `mtime` i rozmiar, więc po podmianie pliku z tym samym rozmiarem i `mtime` znacznik „czeka” bywa nieaktualny do 30 s.

## Język i teksty interfejsu

- Język tekstów (**język efektywny**): flaga `--language` > klucz `language` configu maszyny ([configuration](configuration.md#język-maszyny-language)) > klucz `language` manifestu zakładki ([manifest](manifest.md)) > `pl`. Serwer rozstrzyga flagę i klucz maszyny raz, przy starcie.
- Status (`dashboard show --json`, `dashboard serve`) zawsze ma pole `lang` (`pl` albo `en`). Pole `texts` jest tylko przy `lang` ≠ `pl`: to katalog `ui.*` języka (napis albo obiekt form liczby mnogiej `{one, few, many, other}` dla pl, `{one, other}` dla en). Brak `texts` = renderer używa wbudowanego polskiego.
- Teksty `srv.*` (zdania budowane przez serwer) nie są w `texts`: trafiają do pól już przetłumaczone w języku efektywnym (`waiting[].action`, etykiety etapów, powody zgód, ostrzeżenia strony, `error` odpowiedzi HTTP). Pozostałe pola tekstowe wyników `--json` komend rdzenia są po angielsku; wyjątkiem są `lang`, `texts` i te zdania statusu w `dashboard show --json`.
- Pierwszeństwo tekstów renderera: `texts` ze statusu > wbudowany polski katalog (`DEFAULT_TEXTS`). Wyjątek: `deps.texts` hosta nadpisuje tylko `live`, `liveTip` i `noConnection`; to obiekt albo funkcja `(lang) => obiekt`, wołana przy każdym odczycie z aktualnym językiem (host zmienia teksty po zmianie języka); wyjątek funkcji lub wynik inny niż obiekt = brak nadpisania. Obiekt renderera ma `t(key, params, n)` (`board.t`), `lang()` i `DashboardRenderer.defaultTexts` (polski katalog). `DEFAULT_TEXTS` jest generowany z `skillsync_workflow/data/i18n/pl.json` przez `scripts/sync_renderer_defaults.py` (`--check`: kod 1 przy rozjeździe; nie edytuj bloku ręcznie).
- Reguły wartości `texts`: renderer wstawia je wyłącznie przez `textContent`; wartości nie zawierają `<` ani `>`; fragment w odwrotnych apostrofach to kod (`mono`); `{nazwa}` podstawiane jest raz. Wartość nie może wyglądać jak sekret dla maskowania (`common.redact`: słowo `token`, `password`, `secret` i podobne, po którym idzie `:` albo `=`), bo zostanie zamaskowana.
- Starsze renderery (zamrożone kopie w testach) ignorują pola `lang` i `texts`; nowe pola są addytywne. Funkcji `deps.texts` nie znają zamrożone kopie (czytają `texts.live` z funkcji jako brak nadpisania): host obsługujący starsze kopie podaje obiekt.
- Opisy dymków: `descriptions.json` (pl) i obok `descriptions.en.json` w tej samej warstwie skilla `dashboard`. `GET /api/descriptions` wybiera plik wg `lang`; brak pliku = polski `descriptions.json`. Host, który kopiuje assety skilla (np. wtyczka), musi skopiować też `descriptions.<lang>.json`, inaczej dostanie polskie dymki.
- Strona HTML: dla `en` atrybut `<html lang="en">` i `<title>` z katalogu; `app.js` aktualizuje `lang` wg pola `lang` statusu. Nagłówek „Wczytuję status…” przed pierwszym statusem zostaje po polsku.
- Ostrzeżenie o nieznanej wartości `language` (np. `de`) pojawia się w `findings` `skillsync status`; status JSON wtedy ma `lang: "pl"` i nie ma `texts` (o ile flaga ani klucz maszyny nie ustawiają innego języka).

Szczegóły i granice: [domain/i18n-ui](domain/i18n-ui.md).

## Pola najwyższego poziomu

| Klucz | Typ | Opis |
|---|---|---|
| `schema` | int | wersja kontraktu, obecnie `1` |
| `lang` | string | język efektywny tekstów (`pl` albo `en`; flaga > klucz maszyny > manifest > `pl`); zdania budowane przez serwer (`waiting[].action`, etykiety etapów, powody zgód, ostrzeżenia, błędy HTTP) są już w tym języku. Pole addytywne |
| `texts` | obiekt | tylko gdy `lang` ≠ `pl`: katalog tekstów renderera (klucze `ui.*`, napis albo obiekt form liczby mnogiej); brak pola = renderer używa wbudowanego polskiego |
| `app` | obiekt | `name` (`"dashboard"`), `version` (wersja generatora, string) |
| `project` | obiekt | `name` (nazwa katalogu projektu), `path` (ścieżka bezwzględna), `worktree` (obiekt albo `null`, niżej: „`project.worktree`”) |
| `generatedAt` | string | czas wygenerowania, ISO 8601 z przesunięciem strefy |
| `version` | int | licznik zmian obserwatora (serwer: rośnie przy każdej zmianie plików wykrytej przez obserwator); zakładka bez klientów SSE i bez zapytania w ostatnich 30 s nie jest sprawdzana, więc jej `version` rośnie dopiero przy następnym zapytaniu; `show` zwraca `0` |
| `lastUpdate` | string lub null | najnowsza z: modyfikacji pliku bieżącego planu, speca lub `checkpoints.md` i czasu najnowszego rekordu przebiegu („Rekordy przebiegu”); null = brak jednego i drugiego |
| `git` | obiekt | stan repozytorium (niżej) |
| `plans` | tablica | wszystkie plany projektu (niżej) |
| `planAuto` | bool | `true`, gdy plan wybrano automatycznie (brak `--plan` albo nieznana ścieżka). Wybór: najniższa ranga statusu (`in_progress`, `approved`, `draft`, ostatni `done`), przy czym plan `in_progress`/`approved` z kompletem kroków `[x]` i bez katalogu przebiegu (sierota) liczy się jak `done`; w obrębie rangi pierwszeństwo ma plan z istniejącym przebiegiem i najświeższą aktywnością (`checkpoints.md`, `approvals.jsonl`, czas planu), potem data w nazwie. Plan z niezaznaczonym krokiem (albo bez kroków) ma przebieg także wtedy, gdy są tylko jego rekordy („Rekordy przebiegu”), a czas najnowszego rekordu liczy się do aktywności |
| `mode` | string | `plan`, `spec`, `run` albo `none` (niżej) |
| `plan` | obiekt lub null | wybrany plan |
| `spec` | obiekt | spec bieżącego zadania (zawsze obecny) |
| `run` | obiekt | przebieg `.skillsync/runs/<run-id>` |
| `progress` | obiekt | postęp z sekcji `## Progress` planu |
| `acts` | tablica | trzy akty (Spec, Plan, Realizacja) z kafelkami etapów |
| `waiting` | tablica | na co czeka sesja |
| `silence` | obiekt lub null | cisza raportów |
| `approvals` | obiekt | zgody i przyciski zgód |
| `delivery` | obiekt | tryb dostarczania i stan gałęzi |
| `feedback` | obiekt | stany szkiców zgłoszeń zmian do warstw (tylko pliki lokalne) |
| `session` | obiekt | adres sesji agenta (opcjonalny) |
| `prototype` | obiekt | prototyp powiązany ze specem i, tylko z `GET /api/status`, adres originu prototypów (zob. sekcja `prototype`) |
| `singleOrigin` | bool (opcjonalne) | tylko z `GET /api/status` serwera z `--single-origin`: zawsze `true`; strona wyłącza zgody i akceptacje i mówi dlaczego |
| `docs` | tablica | dokumenty do przeglądania, pogrupowane |
| `readiness` | obiekt | brief gotowości przebiegu |
| `assumptions` | obiekt | założenia ze speca |
| `blockingQuestions` | obiekt | pytania blokujące ze speca |
| `expertQuestions` | obiekt | otwarte pytania do eksperta (projekt: `open`, `blocking`, `runs[]`, `items[]`; bieżący przebieg: `current`) |
| `prototypes` | tablica | wszystkie prototypy projektu (do 50, wg `slug`): `{slug, iteration, screens, accepted, stale, threads, commentsAfterAcceptance, gate, writing[, title]}`; `threads` = liczby wątków wg statusu (open, awaiting, decided, closed…), `writing` jak w `prototype.writing`; `gate` = `pass`, gdy każdy ekran ma aktualną akceptację i żadna sekcja ekranu nie jest niejednoznaczna, inaczej `fail` (trwający zapis pokazuje `writing`); `title` = `title` z `prototype.json` (jedna linia, do 160 znaków, sekrety zamaskowane, dla anonima po redakcji). Adres prototypu: `prototype.url` + `/<slug>/`, a bez klucza `url` składa go host (`deps.prototypeUrl`) |
| `result` | obiekt albo null | `{text, path}` (w `show` i w `GET /api/status`): sekcja `## Wynik` wybranego planu (do 4 KiB, tekst Markdown), gdy plan jest `in_progress`, `done` albo `implemented`; null bez planu, bez sekcji albo dla planu, który nie ruszył. Tylko z `GET /api/status` (nie w `show`) dochodzą, addytywnie, pola `html` (widoczna część wyrenderowana tym samym bezpiecznym rendererem Markdown co `/api/doc`: nagłówki, listy, pogrubienie, kod w linii, tabele, akapity; surowy HTML źródła escapowany, linki tylko bezpieczne), `moreHtml` i `moreLines` (zwinięta reszta i liczba jej linii źródła; brak, gdy nie ma czego zwijać). Tekst jest maskowany z sekretów w całości przed podziałem i renderem. Podział widoczne/zwinięte przebiega tylko między blokami Markdown (nigdy w środku tabeli, listy, bloku kodu ani akapitu): ostatnia granica bloku nie dalej niż po 12 liniach, której część widoczna zawiera coś więcej niż nagłówki; gdy takiej nie ma, pierwsza granica za 12 liniami; bez granicy nic się nie zwija. Klient bez `html` (stary serwer, `show`) pokazuje `text` jako zwykły tekst. Wtyczka edytora używa kopii renderera z rdzenia (`npm run sync:dashboard`) i czyta `dashboard show`, który nie zawiera `html`/`moreHtml`/`moreLines`, więc pokazuje `text` jako zwykły tekst (renderer bez `deps.mountHtml`). Host może dodać `mountHtml` i własne renderowanie Markdown, ale nie musi |
| `eta` | obiekt albo null | szacowany koniec bieżącej operacji z najnowszego checkpointu (`eta:`) |
| `forecast` | obiekt | PROGNOZA pozostałej pracy do końca kroków planu z tempa bieżącego przebiegu, osobna od `eta` (deklaracji agenta) i od `timing` (pomiaru); zob. sekcja `forecast` |
| `substeps` | tablica | podkroki `Fn.k` z czasem |
| `agents` | obiekt (opcjonalne) | trwające i niedawno zakończone biegi podumysłów i rundy review z dziennika `.skillsync/runs/<run-id>/agents.jsonl`; brak dziennika = brak pola (zob. sekcja `agents`) |
| `estimates` | tablica (opcjonalne) | wiersze szacunków z linii `eta:` checkpointów, jeden na serię (brak pola = żaden checkpoint nie ma `eta:`; zob. sekcja `estimates`) |
| `tests` | obiekt (opcjonalne) | wyniki testów kroków planu z `.skillsync/runs/<run-id>/tests/` (brak pola = zakładka „Testy” niewidoczna; zob. sekcja `tests`) |
| `timing` | obiekt | czas pracy i czas czekania na człowieka per krok i per faza planu |
| `milestoneSource` | obiekt (opcjonalne) | `{path, branch}` checkoutu źródłowego plików milestone'ów; razem z pozostałymi polami milestone'ów, gdy źródło da się wykryć (zob. „`milestones`, `releases`, `milestoneFindings`”) |
| `milestones` | tablica (opcjonalne) | milestone'y projektu (`docs/milestones/M<n>-*.md` checkoutu źródłowego), tylko przy włączonej funkcji (zob. „`milestones`, `releases`, `milestoneFindings`”) |
| `releases` | tablica (opcjonalne) | wydania z `docs/releases.md` checkoutu źródłowego w kolejności pliku, tylko przy włączonej funkcji |
| `milestoneFindings` | tablica (opcjonalne) | błędy i ostrzeżenia milestone'ów i powiązań planów; przy włączonej funkcji, przy planie z linią `Milestone:` i przy niewykrytym źródle obok plików milestone'ów |
| `worktrees` | tablica (opcjonalne) | zakładki serwera projektu, tylko z `GET /api/status` serwera, który ma więcej niż jedną zakładkę; `dashboard show` jej nie ma (zob. „`worktrees[]`”) |

**Formatowanie w linii** (tylko `GET /api/status`, nie `show`; addytywnie, `schema: 1`): teksty jednoliniowe mają obok pola tekstowego pole `…Html` z bezpiecznym HTML-em w linii (pogrubienie, kursywa, kod, przekreślenie, link bezpiecznego schematu; bez bloków, nagłówków, list i tabel; surowy HTML źródła escapowany; ten sam renderer co `/api/doc`). Pola: `progress.phases[].steps[].titleHtml`, `progress.current.titleHtml`, `substeps[].titleHtml` (od `title`), `run.checkpoints[].textHtml` (od `text`; serwer wyróżnia w nim id kroków i frazy kluczowe tak jak strona w wierszu bez formatowania: `<span class=\"sidc\">`, `<span class=\"ph\">`, tylko w tekście poza `<code>` i `<a>`), `waiting[].whatHtml` i `waiting[].actionHtml` (od `what` i `action`), `expertQuestions.items[].textHtml` i `expertQuestions.current.items[].textHtml` (od `text`, przycięte do tych samych 160 znaków co zwykły tekst; przycięcie na źródle PRZED renderem, nigdy w środku znacznika, a zakres kodu, linku albo pogrubienia, który przecięłaby granica, odpada w całości). Pole `…Html` jest tylko wtedy, gdy tekst ma formatowanie; bez niego klient pokazuje zwykły tekst. Pola tekstowe (`title`, `what`, `action`, `text`) zostają bez zmian, a dymki, `title` i `aria-*` używają wyłącznie ich (z zdjętymi znacznikami po stronie renderera). Tekst jest maskowany z sekretów przy odczycie planu i checkpointów, przed renderem. Strona wstawia HTML wyłącznie przez `deps.mountHtml`. Pola `…Html` (jak `result.html`) dochodzą tylko z `GET /api/status`, nie z `dashboard show`. Wtyczka edytora używa kopii renderera z rdzenia (`npm run sync:dashboard`) i czyta `show`, więc ich nie dostaje i pokazuje pola tekstowe jako zwykły tekst (znaczniki Markdown widoczne), a renderer bez `deps.mountHtml` ignoruje `…Html` także wtedy. `forecast` i `timing.acts` są w `show`, więc dochodzą do wtyczki bez zmian.


### `mode`

| Wartość | Znaczenie |
|---|---|
| `plan` | wybrano plan; `plan` jest obiektem |
| `spec` | akt I: spec `draft`/`approved`, którego nie wskazuje żaden plan (czeka na „GO plan”); `plan` = null |
| `run` | akt I przed specem: jest przebieg z `checkpoints.md`, brak speca i planu; `spec.preparing` = true |
| `none` | brak planów, specyfikacji i przebiegów |

W trybach innych niż `plan` pola `plan`, `progress.phases` itd. są puste (`plan` = null, `progress.total` = 0).

### `git`

| Pole | Typ | Opis |
|---|---|---|
| `branch` | string lub null | bieżąca gałąź |
| `head` | string lub null | skrót HEAD (12 znaków) |
| `headFull` | string lub null | pełne sha HEAD |
| `remote` | obiekt lub null | `{host: "azure"\|"github"\|"gitlab", repo}` rozpoznany z `origin` (GitLab tylko `gitlab.com`, także podgrupy); null gdy nieznany host. Konsument przyjmuje też nieznaną wartość `host` |
| `branchUrl` | string lub null | adres gałęzi na hoście |
| `branchPushed` | bool lub null | czy `origin/<gałąź>` istnieje (nie znaczy „wszystko wypchnięte”: liczba niewypchniętych commitów to `delivery.ahead`) |

### `plans[]`

`path` (string), `title` (string), `status` (`draft`, `approved`, `in_progress`, `done`, `implemented` albo null), `spec`
(ścieżka speca lub null), `run` (id przebiegu lub null), `milestone` (opcjonalne: `"M<n>/P<k>"`, tylko gdy nagłówek planu ma linię `Milestone:`, której wartość zaczyna się od tego identyfikatora; opis w „`milestones`, `releases`, `milestoneFindings`”). Plan wiąże się z przebiegiem linią `Przebieg: <run-id>` albo `Run: <run-id>` w nagłówku planu, czyli przed pierwszym `## ` (`parse_header`); gdy występują obie, wygrywa linia położona wcześniej. `skillsync status` (`status.py`) czyta polskie `Przebieg:` w całym tekście planu, a angielskie `Run:` tylko w nagłówku (`protocol_tokens.RUN_LINE`). Sam `checkpoint --run-id X` tworzy `.skillsync/runs/X`, ale bez tej linii `plans[].run` i `run.id` Kokpitu zostają `null` (strona nie zgaduje powiązania). Tę samą regułę stosują wszystkie czytniki linii przebiegu (`quality._PLAN_RUN`, `testing.test_gate._RUN_LINE`, a przez nie `status.plan_state_for_run`, czyli `planState` zgód): `Przebieg:` w całym tekście, `Run:` tylko w nagłówku; zob. [domain/i18n-ui](domain/i18n-ui.md).

Pola dodatkowe, emitowane tylko przy wartości (`schema: 1` bez zmian):

| Pole | Typ | Znaczenie |
|---|---|---|
| `card` | string | alias karty z linii `Karta:` / `Card:` nagłówka planu (`Card-2`); wartość spoza wzorca aliasu (litera, litery, cyfry, `_`, `-`, do 32 znaków) nie jest emitowana |
| `release` | string | wersja z linii `Wydanie:` / `Release:` (`2.12.0`, bez `v`; pierwsza wersja w wartości); wartość bez wersji nie jest emitowana |
| `steps` | obiekt | `{done, total}`: liczba kroków `## Progress` zaznaczonych `[x]` i wszystkich; tylko plan z krokami |
| `worktree` | obiekt | tylko w odpowiedziach serwera z więcej niż jedną zakładką (`/api/status`, `/api/plans`); nigdy w `skillsync status --json` i `dashboard show`. `{id, name, branch, state, reason[, candidates]}`: `state` to `linked` (powód `main`, `name`, `name+branch`, `name+copy`, `newest`, `run`), `none` (`no-directory`, `placeholder`, `not-found`, `no-main`), `ambiguous` (`name-collision`, `no-run-record`, `tie`) albo `linked-hidden` (powód ukrycia z rejestru: `unattached`, `inactive`, `limit`, `trace`); `id` to id zakładki (null bez dopasowania i dla `linked-hidden`), `name` nazwa katalogu, `branch` gałąź z zakładki; `candidates` (tylko niepuste) to nazwy katalogów kandydatów. Wiązanie liczy serwer z linii `Katalog:` / `Directory:` (nazwa katalogu albo `główny`), opcjonalnej `Gałąź:` / `Branch:` i `Przebieg:` (czas ostatniego zapisu przebiegu rozstrzyga tylko wśród worktree o tej samej nazwie), bez `git`; wartość `chosenNewest` wynika z powodu `newest` |
| `copies` | liczba | tylko `/api/plans`: w ilu zakładkach leży ta sama kopia planu (ta sama ścieżka i ten sam sha treści) |
| `copyTabs` | lista | tylko `/api/plans` (plan zakładek): id zakładek, które mają kopię planu; strona otwiera plan jako tablicę worktree z `worktree.id` tylko wtedy, gdy to id jest na liście, inaczej czyta dokument z zakładki właściciela i mówi, że worktree nie ma kopii |
| `awaits` | string | jedyna wartość `"goImplement"`: plan `draft`, którego `statusText` (ucięty do 80 znaków) nie zawiera „szkic”, „sketch”, „czeka na spec” ani „waiting for spec”, i który (a) ma linię `Spec:`, a spec pod nią ma w chwili odczytu status `approved`, albo (b) nie ma linii `Spec:`, a `statusText` zawiera „czeka na GO implement” / „waiting for GO implement”; linia `Spec:` bez pliku albo ze specem w innym statusie = brak pola; brak pola = brak etykiety (plan `draft` strona pokazuje jako „szkic”); `/api/plans` trzyma odpowiedź przy tym samym stemplu `docs/plans` i `docs/specs` najwyżej 10 s, więc zmiana speca spoza `docs/specs` dociera do listy po tym czasie; wiersze ze źródła `dashboard.plans` pola nie dostają |

`skillsync status --json` ma własny `plans[]` (bez tych pól).

### `plan`

`path`, `title`, `status` (jw.; znormalizowany do małych liter, `-` → `_`), `statusText` (surowy tekst z nagłówka, np.
`draft (czeka na GO implement)`), `date` (string lub null), `mtime` (ISO), `fileSha` (git blob sha pliku; wersja, którą
zatwierdza zgoda), `pr` (`{number, url}` z linii `PR: #N (link: https://…)` lub null), `awaits` (jak w `plans[]`: to samo wyliczenie, pole tylko przy wartości).

### `spec`

| Pole | Typ | Opis |
|---|---|---|
| `path` | string lub null | ścieżka speca |
| `exists` | bool | czy plik istnieje i jest czytelny |
| `preparing` | bool | `true` w trybie `run` (spec w przygotowaniu) |
| `sha` | string lub null | `Spec-sha:` z planu |
| `prototype` | string lub null | katalog prototypu |
| `title`, `status`, `statusText`, `mtime`, `fileSha` | | tylko gdy `exists`; jak w `plan` (opcjonalne) |
| `prototypeAcceptance` | obiekt lub null | `{screens, accepted, stale}` (opcjonalne; gdy jest prototyp) |

### `run`

| Pole | Typ | Opis |
|---|---|---|
| `id` | string lub null | id przebiegu |
| `exists` | bool | czy katalog `.skillsync/runs/<id>` istnieje |
| `start`, `startIso` | string lub null | `RUN=` z `checkpoints.md` (surowo i znormalizowane) |
| `checkpoints` | tablica | `{time: "HH:MM", text}`, najnowszy pierwszy |
| `files` | tablica | pliki `*.md` przebiegu (ścieżki względne, posortowane) |
| `lastReportAt` | string | opcjonalne; czas modyfikacji `checkpoints.md` (rekordy przebiegu go nie zmieniają) |
| `inProgressFrom` | string | opcjonalne; czas checkpointu z ostatnim „w toku” |
| `parseWarnings` | tablica | opcjonalne (brak klucza = brak ostrzeżeń); do 10 najnowszych: `{time, segment: "w toku"\|"zrobione"\|"raport", segmentCode: "in-progress"\|"done"\|"report", fragment (do 80 znaków), reason: "no-step-id"\|"later-id"\|"unbalanced-bracket"}`; `segmentCode` i okres przejściowy `segment`: akapit „Segment wpisu `parseWarnings`” |
| `unloggedSteps` | tablica | id kroków `[x]` wybranego planu, które mają rekord przebiegu (dowolny status), a żadna czytelna linia `checkpoints.md` nie ma ich w `zrobione:`; w kolejności planu, bez powtórek; `[]` bez takich kroków, bez planu albo bez rekordów |
| `unreadableLines` | int | liczba linii `checkpoints.md`, których parser nie czyta (te same, co `checkpoint-line-unreadable` w `plan-fresh`); `0` bez takich linii i bez pliku |
| `staleMinutes` | int lub null | o ile pełnych minut najnowszy rekord przebiegu jest nowszy od `checkpoints.md`; liczba tylko, gdy większa niż 35, inaczej null; null także bez pliku i bez rekordów |

Trzy ostatnie pola są w `run` zawsze. `checkpoints.md` dowiązany symbolicznie albo nieczytelny liczy się jak brak pliku. Przykładowe obiekty `run` (pola puste, każde niepuste osobno, serwer bez tych pól): `tests/fixtures/dashboard_progress/`.

Format checkpointu: `- HH:MM <tekst>`. Parser czyta też datę przed godziną (`RRRR-MM-DD` ze spacją albo `T`), sekundy i strefę po godzinie oraz linię bez myślnika od pierwszej kolumny; datę i sekundy pomija (dziennik z kilku dni nadal liczy się po samej godzinie), a pauzę po godzinie w takich liniach traktuje jak separator. Strefa jest częścią godziny tylko po dacie. Linia z datą albo bez myślnika zaczyna wpis wyłącznie od pierwszej kolumny i nie w zamkniętym bloku kodu ani komentarzu HTML; w takim bloku wpisem jest tylko postać `- HH:MM`. Wcięta linia to ciąg dalszy poprzedniej. Blok kodu otwiera płot z co najmniej trzech znaków `` ` `` albo `~` od pierwszej kolumny (gdy w tej samej linii stoi druga trójka tego znaku, to zapis w linii, nie płot), a zamyka linia złożona tylko z tego samego znaku, co najmniej tak długa jak otwarcie, bez tekstu po niej. Komentarz `<!--` otwarty od pierwszej kolumny zamyka `-->`; gdy przed nim stoi kolejny `<!--` albo płot, komentarz nie jest zamknięty. Niezamknięty blok niczego nie ukrywa: jego linie są czytane albo liczone jako nieczytane. Innych niepustych linii (poza `RUN=`, nagłówkami oraz zamkniętymi blokami kodu i komentarzami HTML) strona nie pokazuje; zgłasza je `plan-fresh` (`checkpoint-line-unreadable`). Segmenty `w toku: F1.2, F1.3`, `zrobione: F1.1`, `czeka: <na co>`, `eta: <operacja> do HH:MM`,
`trwa: <klucz etapu>[, …]`. Angielskie odpowiedniki, czytane przez parser obok polskich:

| Polski | Angielski | Reguła w parserze |
|---|---|---|
| `w toku:` | `in progress:` | angielska forma wymaga dwukropka i działa tylko na początku segmentu (`;` dzieli segmenty); polska forma działa w dowolnym miejscu segmentu i ma pierwszeństwo: angielska liczy się dopiero, gdy w liniach brak polskiej |
| `zrobione:` | `done:` | j.w.; forma polska działa też bez dwukropka |
| `czeka:` | `waiting:` | tylko na początku segmentu; w tej samej linii wygrywa nad `trwa:` |
| `eta: <operacja> do HH:MM` | `eta: <operacja> until HH:MM` | na początku segmentu; czas `HH:MM` na końcu |
| `trwa:` | `running:`, `ongoing:` | tylko na początku segmentu |
| `(kto: …)` | `(who: …)` | suffix wartości `czeka:` |

Przykład angielski: `- 14:05 in progress: F1.2; eta: rendering 12 prototype screens until 15:10`.

Składnia segmentów: `;` kończy segment tylko poza nawiasami `()`, `[]`, `{}` (opis w nawiasie może zawierać `;`); linia z
niezbalansowanym nawiasem dzieli się po każdym `;`, więc id po takim `;` może zginąć z odczytu; `parseWarnings` zgłasza zawsze to dzielenie wpisem
`unbalanced-bracket` (`segmentCode` `report`, `segment` `raport`, fragment od elementu z niezamkniętym nawiasem, raz na checkpoint), także gdy żadne id nie zginęło. Każdy element listy „w toku” i „zrobione” zaczyna się od id kroku;
elementy rozdziela przecinek, a id w jednym elemencie łączą `/`, `+`, `&`, `‖`, `||`, „i” i „oraz”. Element bez id na początku
(`no-step-id`) i id dalej w elemencie niż na początku (`later-id`) nie wchodzą do `progress.active`; zgłasza je `parseWarnings`.
Segment wpisu `parseWarnings`: `segmentCode` to stały kod z zamkniętego zbioru (`report`, `in-progress`, `done`), niezależny od języka checkpointu i strony;
`segment` ma obok niego dotychczasowe wartości (`raport`, `w toku`, `zrobione`). Renderer pokazuje nazwę z katalogu (`ui.parseSegment.*`) według `segmentCode`,
a bez kodu (starszy serwer) albo przy nieznanym kodzie pokazuje `segment`. Nowi konsumenci czytają `segmentCode`. `segment` zostaje co najmniej przez 2.5.x;
jego usunięcie będzie wpisem Breaking w CHANGELOG i podniesie `schema`.
Id kroku (`STEP_ID`) to 1-3 wielkie litery, opcjonalny `-`, cyfry, opcjonalna litera i opcjonalny podkrok `.cyfry[litera]` (`S1`, `S2a`, `A-1`, `F1.2`); ten sam wzorzec czyta krok planu (`- [ ] <id>` w sekcji `## Progress`, a w starszych planach `## Kroki` albo `## Steps`) i checkpoint. `plan-fresh` i ostrzeżenia o id biorą `## Progress` z polami wyboru, także gdy `## Kroki` albo `## Steps` stoi wcześniej; bez takiej sekcji `Progress` czytają `## Kroki`/`## Steps`. Zapis spoza wzorca (`FT.1`, `1`, `**0.1**`) pomija `plan-fresh` i Kokpit (czyta tylko sekcję `## Progress`, `plan-fresh` także `## Kroki` i `## Steps`); nie są zgłaszane zwykłe zdania w polu wyboru (`- [ ] Napisać testy`) ani id z samych liter (`- [ ] A foo`). `skillsync plan-fresh` zgłasza (informacyjnie, `blocking: false`, jedno znalezisko na kod i plan z licznikiem `count` i trzema fragmentami, kod wyjścia bez zmian): `step-id-unparsed` (linia kroku planu bez czytelnego id, także gdy plan nie ma żadnego rozpoznanego kroku), `checkpoint-id-skipped` (element najnowszej linii `w toku`/`zrobione` z `no-step-id` albo `later-id`) i `checkpoint-id-unknown` (id na początku elementu, które pasuje do wzorca, ale nie jest krokiem żadnego planu `in_progress` tego przebiegu, np. `K2`, `O113`). `skillsync doctor` pokazuje je jako `warning` (jedno na kod i plan `in_progress` z `Przebieg:`; kody `checkpoint-*` przy pierwszym planie przebiegu), a `skillsync readiness <plan>` jako wpis w `warnings` (bez zmiany `status`).
Segment `trwa:` nazywa etapy, które trwają teraz (klucz etapu bez `stage_` albo jego etykieta, np. `spec_review`, `prototyp`); liczy się
tylko najnowszy checkpoint, a `czeka:` w tej samej linii wygrywa (sesja czeka, nie pracuje). Suffix `(kto: <rola>[ <login>])` w
wartości `czeka:` wskazuje adresata (role: `acceptor`, `developer`, `expert`, `commenter`, `agent`; po polsku też „akceptujący”,
„programista”, „ekspert”, „komentujący”, „odbiór”); angielskie aliasy `approver` i `acceptance` dają `acceptor`.

Tokeny w drugim języku, też czytane przez parser (poza checkpointem):

- plan: `Verdict:` (jak `Werdykt:`); sekcje `## Result` (jak `## Wynik`) i `## Summary for humans` (jak `## Streszczenie dla człowieka`); krok `Acceptance` w `## Progress` (jak `Odbiór`); nagłówki `Prototype:` i `Handoff:` (jak `Prototyp:`, `Oddanie:`);
- status w nagłówku planu lub speca (`statusText`): `czeka na <słowo zgody>` albo `waiting for <słowo zgody>` daje pozycję czekania na zgodę, gdy status to `draft`, `approved` albo `in_progress` i zgoda nie jest jeszcze dana (`waiting.py`, `STATUS_WAIT_RE`);
- plan szkicowy (akt I, „GO implement” jeszcze nie): `szkic` albo `sketch` w tekście planu, `czeka na spec` albo `waiting for spec` (podciągi tekstu planu, `dashboard/core.py` przy `sketch`);
- gotowość przebiegu: `Date:` (jak `Data:`); `Readiness:` i `Plan-sha:` bez wariantu angielskiego (nazwy są wspólne);
- decyzja retro: pozycja `what`, w której występują `TAK`/`YES` i `NIE`/`NO` (albo `P<n>`), dostaje akcję retro w obu językach.

Sekcje ryzyka `Kontrakty`, `Migracja` i `Dane` parsery rdzenia czytają także po angielsku (`Contracts`, `Migration`, `Data`; sekcją ryzyka jest nagłówek, którego tytuł zaczyna się tym słowem). Ostrzeżenie `warning` aktu I (`acts[0]`) rozpoznaje te same tytuły (polskie i angielskie).

#### Rekordy przebiegu

Rekordy `skillsync checkpoint` z plików `.skillsync/runs/<run-id>.json` i `.skillsync/runs/<run-id>.<liczba>.json` (innych nazw strona nie czyta). Katalog przebiegu nie jest potrzebny (`run.exists` mówi tylko o katalogu), ale dowiązany `runs/<run-id>`, `runs` albo `.skillsync` ukrywa rekordy. Plik dowiązany, nie-zwykły, za duży, uszkodzony albo z wynikami `benchmark` jest pomijany bez błędu, tak jak rekord bez poprawnego `recorded_at`. O kroku decyduje jego najnowszy rekord wg `recorded_at` (czas bez strefy to UTC, czas z przyszłości jest przycinany do bieżącego). Krok rekordu i krok planu łączy identyczne id: rekord `F1` nie obejmuje `F1.1`. Na wyjście trafiają wyłącznie id kroków planu i czasy, nigdy `next` ani `cause`.

Linie `checkpoints.md` nie mają własnej daty, więc „linia starsza niż rekord” oznacza czas modyfikacji całego pliku. Dopisanie dowolnej linii po rekordzie sprawia, że wszystkie wcześniejsze linie liczą się jako nowsze od niego. Przykład: po `zrobione: S3` rekord `FAIL` kroku `S3` zdejmuje zgłoszenie, a dopisana potem linia `w toku: S4` przywraca `S3` jako zgłoszony. Tak samo wcześniejsze `w toku: S3` znów wygrywa z rekordem `PASS`.

Rekord z czasem z przyszłości (przestawiony zegar) po przycięciu liczy się jako „teraz” przy każdym odczycie: wygrywa z każdym plikiem zmienionym wcześniej, `silence.since` i `lastUpdate` wskazują chwilę odczytu (sygnał ciszy się wtedy nie pojawia), a `staleMinutes` to minuty od zmiany pliku do odczytu. O najnowszym rekordzie kroku decyduje czas zapisany, przed przycięciem, więc rekord z przyszłości przesłania późniejsze rekordy tego kroku, dopóki ich czas go nie przekroczy.

### `progress`

`total`, `done`, `percent`, `pending` (liczba kroków zgłoszonych w `checkpoints.md` albo rekordem przebiegu, jeszcze nie zaznaczonych w planie), `pendingPercent`,
`activePercent` (opcjonalne; kroki w toku liczone jako połowa kroku, różnica zaokrągleń, więc `percent` + `pendingPercent` +
`activePercent` ≤ 100), `active` (id kroków w toku), `activeSource` (`checkpoint`, `first-unchecked` lub null), `current` (`{index, id, title}` lub
null), `parallel` (liczba kroków w toku ponad pierwszy), `reported` (id), `phases[]`.

Zgłoszone (`reported`) to niezaznaczone kroki z `zrobione:` w `checkpoints.md` albo z najnowszym rekordem `PASS` („Rekordy przebiegu”); `done` i `percent` liczą się wyłącznie z `[x]`. Rekord wygrywa z linią, gdy jego `recorded_at` jest nowszy niż czas pliku (bez pliku decydują rekordy): nowszy `PASS` zdejmuje krok z `w toku:`, a nowszy `FAIL` albo `BLOCKED` zdejmuje zgłoszenie z `zrobione:`. Krok wskazany w `w toku:` własnym id jest `active`, o ile nowszy rekord `PASS` go nie zdejmuje. Rozwinięcie fazy (`w toku: F1` to pierwszy otwarty podkrok `F1.x`) i krok domyślny (`first-unchecked`) pomijają kroki zgłoszone; gdy nic nie zostaje, `active` jest `[]`, `activeSource` i `current` są null. Krok zgłoszony nie liczy się w pasku drugi raz jako krok w toku.

`phases[]`: `name`, `label` (część przed `:`), `short`, `total`, `done`, `percent`, `pending`, `pendingPercent`, `state`
(`done`, `active`, `planned`), `steps[]`: `id`, `title`, `done`, `note`, `sha` (sha commita z notatki lub null), `index`,
`state` (`done`, `active`, `reported`, `planned`).

### `acts[]`

Trzy obiekty o `key` `spec` (I), `plan` (II), `real` (III). Wspólne: `key`, `roman`, `name`, `state` (`planned`, `active`,
`done`), `status` (status speca lub planu, null), `detail` (string lub null), `stages[]`.

Kafelek etapu: `label`, `done` (bool), `tip` (dymek), `key` (klucz opisu w `descriptions.json` skilla lub null), `state`
(opcjonalne: `done`, `active`, `planned`; `done: true` ⇔ `state: "done"`), `since` (opcjonalne, `HH:MM`; od kiedy etap trwa). Etap jest
`active`, gdy najnowszy checkpoint ma `trwa:` z jego kluczem (bez `czeka:` w tej linii), spec jest w przygotowaniu (etap „Szkic”)
albo znacznik pisania prototypu jest ważny (etap „Prototyp”); etap zrobiony zostaje `done`.
Etykieta rund review (`Review ×N`, `Review kodu ×N`) liczy tylko zamrożone raporty w katalogu przebiegu: pliki `.md` o nazwie
`spec-review-N.md`, `plan-review-N.md`, `code-review-N.md`, `code-review-<krok>-N.md` (numer rundy na końcu, dopuszczalne `rN`) oraz
starsze `final-review[-<słowo>...][-N].md` (np. `final-review-guard-1.md`; jako review kodu). Rundą nie jest plik, którego nazwa zawiera segment `decisions` lub `decyzje` w dowolnym miejscu (np. `code-review-final-decisions-1.md`), dowody
checkpointu (`*.log`), `*.json` ani inne dopiski obok raportu; jedna runda to jeden raport.

Rundę review w toku pokazuje etykieta `Review ×N` zieloną pulsującą kropką (kolor z tokenu `--done`, jak etykieta zrobionego etapu) i dopiskiem „runda N trwa od HH:MM”, gdy `agents.running` ma bieg `kind: review` o `profile` zgodnym z kafelkiem (`spec` → „Review” aktu I, `plan` → „Review” aktu II, `code` i `final` → „Review kodu”); numer rundy pochodzi z pola `round` zdarzenia, nie z licznika raportów. Gdy kafelek nie ma jeszcze żadnego raportu (runda 1), bieg ustawia w **rendererze** stan `active` kafelka (`since` = start biegu; serwer nie zmienia `acts[].stages[].state`), a przy ręcznym `trwa:` i biegu naraz wygrywa bieg z dziennika. W rundach 2 i dalszych kafelek jest `done` (reguła wyżej), więc dochodzi sama kropka i dopisek. Bieg przeterminowany (reguła z sekcji `agents`) gasi kropkę, a dopisek mówi „runda nie zakończona”.

Stan `active` zostaje w danych także po śmierci sesji (serwer nie czyta zegara); renderer gasi tylko pulsowanie i pisze „brak aktywności od N min”, gdy przebieg jest cichy: wg `silence` (`since`, `thresholdMin`), a bez niego wg `run.lastReportAt` i tego samego progu 35 minut.

Pola szczególne: `warning` (tylko akt I; ostrzeżenie o braku pre-implement przed „GO plan” przy sekcjach
Kontrakty/Migracja/Dane albo Contracts/Migration/Data; zdanie wymienia tytuły nagłówków dosłownie, w kolejności dokumentu, liczą się tylko nagłówki `##`), `linkWarning` (tylko akt I, opcjonalne; zdanie o przerwanym powiązaniu spec → przebieg → prototyp: brak `Przebieg:`, brak katalogu
przebiegu albo prototypu, którego nie ma; null przy kompletnym powiązaniu), `percent` (tylko akt III; = `progress.percent`).

### `waiting[]`

`what`, `source` (`checkpoint`, `plan`, `spec`, `prototype`, `writing`, `expert`), `since` (`HH:MM` lub null), `action` (podpowiedź dla
człowieka), `link` (`{kind: "doc", path}`, `{kind: "prototype", slug}`, `{kind: "expert", slug, url}` lub null); opcjonalnie `word` (np. `GO plan`) i
`approve` (`spec`, `plan`, `cp`, `ready`), gdy czekanie odpowiada przyciskowi zgody.

`who` (opcjonalne): `{role, login, label}`, na kogo czeka sesja. `role`: `acceptor`, `developer`, `expert`, `commenter`, `agent` albo null
(nieznana rola z sufiksu: `label` to jej tekst); `login` tylko dla jednego adresata, inaczej null; `label` po polsku („akceptujący”,
„programista”, „ekspert”, „komentujący”, „agent”, „odbiór”). Źródła: sufiks `(kto: …)` w `czeka:` (tekst `what` jest bez sufiksu) albo
domyślnie `source` (`expert` → ekspert, `writing` → agent, `prototype`, `plan`, `spec` i pozycje zgód → akceptujący); bez źródła pola nie ma.

Pytania blokujące (`blockingQuestions`) generują czekanie tylko, gdy sesja zgłosi je w checkpoincie (`czeka: odpowiedź Q3`);
założenia nigdy nie są akcją „Odpowiedz na pytania”. Pozycja `waiting[]` ze `source: "checkpoint"` oznacza w zakładce „Pytania” wiersz, którego id wymienia (znacznik „sesja czeka”).

Dwie pozycje powstają z plików, bez znacznika w checkpoincie:

- `source: "writing"`: prototyp przebiegu ma ważny znacznik zapisu (`prototype.writing` nie jest null). `what` = „agent pisze ekrany (do HH:MM)”
  (czas lokalny hosta strony z `expiresAt`), `since` = `HH:MM` początku pisania, `link` = `{kind: "prototype", slug}`. Pozycja jest pierwsza
  i zastępuje każdą pozycję akceptacji prototypu (też tę z `czeka:` w checkpoincie), bo nie ma czego akceptować, dopóki agent pisze.
  Renderer pisze „Sesja pracuje od HH:MM: …”, nie „Sesja czeka na Ciebie”.
- `source: "expert"`: `expertQuestions.blocking > 0`, a najnowszy checkpoint nie ma znacznika `czeka:`. `what` = „odpowiedź eksperta (N blokujących)”,
  `link` = `{kind: "expert", slug, url}`: przy jednym przebiegu (tu: prototypie) z otwartymi pytaniami jego `slug` i `/_experts/<slug>`, w pozostałych
  przypadkach `slug: null` i `/_experts`. Renderer składa adres jak w toaście (`prototype.url` plus ścieżka, a bez klucza `url`
  `deps.prototypeOrigin(port)` plus ścieżka; bez adresu originu prototypów pozycja nie ma odnośnika). Pytania bez `blocking` nie tworzą pozycji.

### `silence`

`{since, thresholdMin}` (czas ostatniego raportu i próg w minutach, 35), gdy plan jest `in_progress`, jest `checkpoints.md` albo rekord przebiegu i sesja
nie czeka jawnie (żaden element `waiting` ze źródłem `checkpoint` ani `expert`; `czeka:` w najnowszej linii wycisza także po nowszym rekordzie); w przeciwnym razie null.
`since` to nowszy z: czasu `checkpoints.md` i najnowszego rekordu przebiegu, więc nigdy nie jest starszy niż `run.lastReportAt`. Minuty liczy konsument.

Pole zostaje bez zmian także wtedy, gdy trwa bieg podumysła z dziennika `agents`: ciszę gasi **renderer** (kafelek aktywnego etapu i baner ciszy nie liczą jej, dopóki `agents.running` ma bieg niezestarzały według reguły z sekcji `agents`; w to miejsce „Trwa: <rola>, runda N, od HH:MM”). Po `end` albo po przeterminowaniu biegu cisza wraca.

### `approvals`

`{enabled, actions[], last}`; `last` = ostatni wpis `approvals.jsonl` lub null; `enabled` = false (z `--no-approvals`) daje
`actions: []`.
Opcjonalne pola tylko z serwera (`/api/status`, nie w `show`): `here` (bool: to żądanie mogłoby dać zgodę, czyli zgody są włączone,
a żądanie jest lokalne albo przez TLS) i `viewer` (bool: nie mogłoby; sam odczyt); o prawie do zgody decyduje sesja z rolą `approver`; `role` (`page` w trybie domyślnym, w trybie dwóch gniazd `read` albo `approve`), a `here`/`viewer` są wtedy z gniazda;
opis w sekcji „Serwer”.

`actions[]`: `kind` (`spec`, `plan`, `cp`, `ready`), `word` (`GO plan`, `GO implement`, `CP`, `READY`), `state`:

| `state` | Znaczenie |
|---|---|
| `waiting` | przycisk aktywny: sesja czeka na tę zgodę |
| `running` | widoczny, nieaktywny: akt trwa, `reason` mówi „czeka na…” |
| `after` | zgoda już dana; drugiego zapisu nie ma; `given` to wpis zgody |

Pola: `reason` (string lub null), `blocked` (powód nieaktywności; null dla `waiting`), `path` (plik speca/planu; dla
`cp`/`ready` id przebiegu), `planState` (tylko `cp`/`ready`, gdy plan przebiegu istnieje: jego status w chwili budowy statusu; klient odsyła go w `POST /api/approve` jako `planState`, a serwer odpowiada `409` (ciało `{error, code: "plan_state_changed"}`), gdy status planu odczytany przez zapis pod blokadą pliku jest inny, np. plan zamknięto po narysowaniu strony przy tym samym HEAD; brak pola w żądaniu = zachowanie bez tej kontroli), `sha` (git blob sha pliku do zgody GO albo HEAD dla CP/READY; pusty string, gdy brak), `given`
(wpis lub null), `target` (tylko `cp`/`ready`; dokąd oddać), `run` (id przebiegu, do którego trafi wpis zgody, gdy katalog
`.skillsync/runs/<run-id>` istnieje; inaczej null; pole dodane addytywnie, `path` dla `cp`/`ready` bez zmian).

`given` w stanie `after`: wpis zgody w postaci zapisanej w `approvals.jsonl` (wpis z `approvals record` ma zawsze `at`).
Dla `spec`/`plan` stan `after` wynika ze statusu pliku (`approved` i dalej), więc zgoda mogła zostać dana poza
`approvals.jsonl` (np. `spec approve`/`plan approve` w IDE albo słowo wpisane w sesji): wtedy `given` = `{"at": null}`, a
`reason` mówi „zgoda … już dana”. Dla `cp`/`ready` stan `after` jest tylko przy ostatnim wpisie słowa, którego `sha` = `git.headFull` i którego `planState` równa się
bieżącemu statusowi planu przebiegu (zmiana statusu planu po zgodzie ponownie otwiera przycisk, także bez nowego commitu). Wpis bez
`planState` liczy się po samym `sha`, z wyjątkiem repozytorium z `workflow.specs.tracked: false` (plany poza gitem) i planu `done`:
taki wpis nie daje `after`, bo stara zgoda blokowałaby nową.

Wpisy zgód (`given`, `last`) pochodzą z `approvals.jsonl` bieżącego przebiegu w kolejności pliku, w postaci zapisanej; linie
spoza reguł `skillsync status` (nieznane słowo, nieczytelne `at`, sha spoza 7–64 znaków hex, plik ponad 256 KiB) są pomijane.

### `delivery`

`mode` (`pr`, `direct`, `invalid`), `base` (string lub null), `source` (`manifest`, `default`, `invalid`; przy `invalid` także `error`), `branch`, `target` (dokąd
oddaje „CP”; w `direct` z linii planu `Oddanie:`, gdy cała wartość jest jedną poprawną nazwą gałęzi; inny tekst linii jest ignorowany, a podpowiedź słowa `CP` mówi „Oddanie: wartość pominięta, to nie nazwa gałęzi”; jednowyrazowe słowa zastępcze (`brak`, `TBD`, `todo`, `none`, `n/a`, `null`, `nie`, `nic`, także pusta wartość, `-` i `—`; wielkość liter nie ma znaczenia) są ignorowane tak jak inny tekst (słowa byłyby poprawnymi nazwami gałęzi, ale nikt nie oddaje pracy na gałąź o takiej nazwie; pusta wartość i `-` niczego nie oddają i nie dają podpowiedzi „wartość pominięta”)), `remote`, `pushed` (bool lub null), `ahead` (int lub null; commity
niewypchnięte; renderer pokazuje je przy gałęzi w nagłówku jako „N niewypchniętych” (neutralnie w trybie `direct`, do zakończenia planu)), `commits` (lista `{sha, subject}` tych commitów, najnowsze pierwsze, do 20; `sha` to krótki skrót, `subject` to pierwsza linia opisu po zamaskowaniu sekretów, jedna linia do 80 znaków, obcięta kończy się „…”; `null`, gdy liczba niewypchniętych jest nieznana, `[]` gdy ich nie ma), `commitsMore` (int; ile starszych niewypchniętych commitów nie weszło do `commits`), `words[]`: `{word: "CP"|"READY", active, tip, target}` (`READY` tylko w trybie `pr`; przy `invalid` pusta
tablica).

Renderer pokazuje w nagłówku (po bloku gałęzi, przed chipem PR) chip trybu dostarczania z `delivery.mode`, `base` i `source`: „tryb: pr”, „tryb: direct, baza: develop”; dymek podaje tryb, bazę i źródło (z manifestu albo domyślny, gdy manifest nie ma `delivery.mode`). Zły tryb (`mode: invalid`, a także `source: invalid`) to ostrzegawczy chip „tryb dostarczania: błąd”, nie cichy `pr`; serwer zapisuje zły manifest jako `{mode: "invalid", base: null, source: "invalid", error}`, a `skillsync route` jako `{mode: null, base: null, source: "invalid", error}` (`source` i `error`, bez wartości, są te same; jedyna różnica to `mode`: `null` w `route`, `"invalid"` na stronie); do renderera dociera tylko `/api/status`, a chip czyta `mode: "invalid"` albo `source: "invalid"`. Brak pola `delivery` albo `mode` niebędący niepustym tekstem: bez chipu. Wartość `base` jest wstawiana jako tekst.

### `feedback`

`{enabled, total, drafts[]}`: stany szkiców `skillsync feedback` liczone wyłącznie z plików lokalnych (szkice, `F<n>.preview.json`, `.skillsync/feedback/approvals.jsonl`,
rekordy wyniku, konfiguracja maszyny i sekcje `feedback` warstw); bez sieci, bez `az`, bez zapisu. `enabled` = istnieje szkic albo warstwa proponuje cel;
bez szkiców i bez sekcji `{enabled: false, total: 0, drafts: []}`. `total` liczy wszystkie szkice, `drafts` zawiera do 50 najnowszych (malejąco po numerze).
Uszkodzony plik szkicu lub podglądu daje stan `stale` z powodem `unreadable`, uszkodzony plik zgód nie daje zgody.

Stany w kolejności sprawdzania: `sent` (rekord `F<n>.sent*.json` z sha podglądu albo zużyta zgoda), `stale` (brak podglądu lub jego `view`, podgląd starszy niż 24 h, cel
niezaufany, szkic zmieniony po podglądzie), `blocked` (skan nie PASS albo limit 5 wysyłek na 24 h), `after` (ważna, niezużyta zgoda dla bieżącego sha), `waiting`.

Rola z zgodami (gniazdo zgód albo `approvals.here`) dostaje pełny element: `{draft, sha, sha12, state, reason, given, generic[, view]}`; `given` = `{at, source}`
(`cli`, `ide`, `dashboard`) tylko w stanie `after`, `generic` = pokrycie skanu `generic` (nazwy klientów nie są sprawdzane), `view` = migawka podglądu (bez niej przy `sent`).
Element `stale` ma tylko `{draft, state, reason[, sha12]}`. Rola tylko do odczytu (gniazdo odczytu, `--read-host`) dostaje wyłącznie `{draft, state}`: bez sha, treści i celu.
Rola jest ustalana dla każdego żądania, wynik nie jest współdzielony między rolami.

### `session`

`{url: string|null}`; https, bez danych logowania w adresie. `show` zwraca null. Z `GET /api/status` adres z `--session-url` dostaje tylko zalogowana sesja: czytelnik bez sesji (także sesja, która musi zmienić hasło, i gniazdo odczytu) ma zawsze `url: null`.

### `prototype`

`{slug: string|null, port: int, up: bool, writing: object|null}`; `up` bez serwera (`show`) = false.

Tylko z `GET /api/status` serwera z originem prototypów (nie w `show`) dochodzą pola zależne od żądania:

- `url`: origin prototypów (`schemat://host[:port]`) widziany przez TEGO żądającego, z `--prototype-url` albo `--public-url`, a bez nich z nazwy `Host` żądania; w `--single-origin` origin strony. `null`, gdy adresu nie da się ustalić (np. pośrednik bez `--prototype-url`): wtedy nie ma odnośnika, ramki ani przekazania sesji, a renderer nie zgaduje adresu z portu.
- `served`: origin prototypów pokazuje prototypy TEJ zakładki (worktree); `false` = odnośniki i akcje są niedostępne.
- `frame`: stronie wolno osadzić prototyp w ramce (dwa originy, `served`, adres, który może nazwać CSP).

 `writing` = `{since, expiresAt, renewedAt[, screensPlanned], screensDone}`
(UTC, milisekundy; nigdy `by`; `screensPlanned` (1–200) tylko gdy agent podał `writing start --screens N`, `screensDone` = liczba ekranów `index.html` bez przykładowego, liczona jak akceptacja) ważnego znacznika zapisu ekranów `docs/prototypes/<slug>/.writing.json`, inaczej null (brak, wygasły, uszkodzony,
dowiązanie symboliczne). Odczyt jest tym samym kodem co w serwerze prototypów, tylko do odczytu; serwer strony śledzi plik znacznika i jego ważność,
więc strona odświeża się też przy wygaśnięciu.

`commentsAfterAcceptance` (opcjonalne w `prototype` i w `prototypes[]`): `{count, screens: [{id, count}]}`; wiadomości (nowy wątek albo odpowiedź, bez wycofanych)
późniejsze niż ostatnia WAŻNA akceptacja ekranu, w wątkach niezałatwionych (`open`, `awaiting`; nie `decided` ani `closed`). Bezstanowe: bez znacznika
„przeczytane”, znika po załatwieniu wątku albo nowej akceptacji. W `prototype` tylko gdy `count > 0`.

### `docs[]`

Grupy `{key, label, items[]}`; `key`: `task` (bieżący spec i plan), `run` (pliki przebiegu), `specs`, `plans`, `design`,
`domain`. Element: `path`, `title`, `status` (lub null), `mtime`.

Renderer rysuje wszystkie grupy jako `<details class="doc-group">`: `task` i `run` domyślnie otwarte (można je zwinąć), `specs`, `plans`,
`design`, `domain` domyślnie zwinięte. Nagłówek grupy to `<summary>` z etykietą i liczbą dokumentów. Stan zwinięcia żyje w stanie renderera (bez `localStorage` i bez callbacka hosta): przeżywa
odświeżenie, nie przeżywa ponownego wejścia na stronę. Wybór dokumentu (kliknięcie, adres, odnośnik) rozwija jego grupę jeden raz;
odświeżenie bez zmiany wyboru jej nie rozwija, gdy użytkownik ją zwinął. Domyślnie wybrany pierwszy dokument rozwija swoją grupę, gdy lista nie zaczyna się od `task`. Przyciski dokumentów zostają w DOM także w zwiniętej grupie; `docs[]` w JSON bez zmian.

## Pola dodane do kontraktu

### `readiness`

Źródło: `.skillsync/runs/<run-id>/readiness.md` (produkuje `skillsync readiness --run-id`): pierwsza linia
`Readiness: PASS|BLOCKED`, potem `Data:` (albo `Date:`) i `Plan-sha:`.

| Pole | Typ | Opis |
|---|---|---|
| `status` | `"PASS"`, `"BLOCKED"` albo null | null = brak pliku (stan „brak danych”) albo nierozpoznana pierwsza linia |
| `date` | string lub null | `Data:` (albo `Date:`) |
| `planSha` | string lub null | `Plan-sha:`; konsument porównuje z `plan.fileSha` (różnica = brief nieaktualny) |
| `source` | string lub null | ścieżka pliku względem projektu; null bez pliku |

Pierwsza niepusta linia decyduje o `status`; `Data:` i `Plan-sha:` są czytane także przy nierozpoznanej pierwszej linii
(wtedy `status` = null, a `source` wskazuje plik). Bez katalogu przebiegu wszystkie pola są null.

### `assumptions` i `blockingQuestions`

Źródło: sekcja `## Pytania otwarte` albo `## Open questions` bieżącego speca (`spec.path`).

- Założenie: `- Q<n> [ZAŁOŻENIE]: <pytanie> — przyjęte: <wartość>` albo `- Q<n> [ASSUMPTION]: <pytanie> — assumed: <wartość>`
  (także `— accepted: <wartość>`) → `assumptions.items[]` = `{id, question, accepted}`, `assumptions.count` = długość listy.
- Pytanie blokujące: `- Q<n>: <pytanie>` (bez znacznika w nawiasie kwadratowym) → `blockingQuestions.items[]` =
  `{id, question}`, `count`.
- Linie ze znacznikiem innym niż `[ZAŁOŻENIE]`/`[ASSUMPTION]` (np. `[ROZSTRZYGNIĘTE …]`, `[EKSPERT]`) i linie spoza sekcji są pomijane.
- Założenia nie są akcją „Odpowiedz na pytania”; tej akcji (`waiting`) dotyczą tylko pytania blokujące zgłoszone przez sesję.
- Renderer rysuje te pola w zakładce „Pytania”, w grupie „Pytania do realizacji” (pytania blokujące, potem założenia jako osobny stan „założenie” z „przyjęte: …”);
  zakładka i jej liczniki: sekcja `expertQuestions` niżej. Kafelek Aktu I nadal nie ma listy pytań. Liczniki renderera biorą długość `items[]`, nie `count`.
- Separator przed `przyjęte:` (także `assumed:`, `accepted:`) może być półpauzą, pauzą, `--` albo `-` (otoczonymi spacjami); znacznik bez rozróżnienia
  wielkości liter, także bez polskich znaków (`[ZALOZENIE]`, `[assumption]`). Założenie bez `przyjęte:`/`assumed:`/`accepted:` ma `accepted` = `""`.
- Wiersz tabeli `| Q<n> | <pytanie> | … |` (jak w szkielecie speca) jest pytaniem blokującym; `question` = pierwsza niepusta
  komórka po id. Id pogrubione (`**Q4**`) jest rozpoznawane; powtórzone id liczy się raz (pierwsze wystąpienie); bloki kodu
  są pomijane.
- Pytanie rozstrzygnięte w tabeli nie jest blokujące tylko przy jawnym znaku w jego wierszu: komórka zaczynająca się od `[ROZSTRZYGNIĘTE …]` /
  `[RESOLVED …]` albo, w tabeli z wierszem separatora, kolumna `Status` o wartości dokładnie `rozstrzygnięte` / `resolved` (z opcjonalną datą i autorem w nawiasie); sama wypełniona
  kolumna odpowiedzi (`Rozstrzygnięcie`, `Decyzja`, `Odpowiedź`) nie zdejmuje pytania. W razie wątpliwości pytanie zostaje blokujące: słowo mówiące,
  że sprawa jest otwarta, częściowa albo wstępna, lub `?` w dowolnej komórce poza samą treścią pytania (kolumna `Pytanie` / `Question`), pusta albo zastępcza wartość w kolumnie odpowiedzi,
  inny status, przekreślenie, liczba komórek inna niż w nagłówku, dwie tabele bez pustej linii albo to samo `Q<n>` otwarte w innym miejscu sekcji.
- Bez speca: `{count: 0, items: []}`.

### `expertQuestions`

Źródło: pliki `docs/prototypes/<slug>/questions.json` wszystkich prototypów projektu (format `expert-questions/1`), a nie
wiersze widocznego speca. Czytane tak samo jak w serwerze prototypów (bez jego importu), tylko do odczytu: katalog i pliki
bez dowiązań symbolicznych, `prototype.json` obok, plik do 2 MiB (serwer zapisuje do 1 MiB plus jedna operacja), uszkodzony albo nieznany plik jest pomijany.

- Pytanie jest otwarte od pierwszego `ask` do pierwszego `answer` albo `withdraw` (wycofane i odpowiedziane się nie liczą);
  blokujące = `blocking: true` w `ask`.
- Słownik: „przebieg” (przebieg pracy) to praca nad jednym specem i planem; w nazwach pól pytań do eksperta „przebieg” oznacza
  prototyp (`runSlug`, `runs[]`, `/_experts/<slug>`). Dotyczy to też `runs[]`, `items[]`, toastu i pozycji `waiting` z `source: "expert"`
  (zdanie „przy jednym przebiegu” = przy jednym prototypie z otwartymi pytaniami). Dwa widoki: **projektowy** (`open`, `blocking`, `runs[]`, `items[]`; toast i baner
  czekania) i **przebiegu** (`current`).
- `open`, `blocking`: sumy po wszystkich prototypach projektu (widok projektowy); zawsze obecne, `0` bez pytań. Nie zależą od
  wybranego planu ani speca, więc pytanie z prototypu A nie znika po starcie przebiegu B. `runs[]` i `items[]` też są projektowe.
- `current`: `null` albo `{spec, open, blocking, items}`; zawsze obecne (także `null`), identyczne w `dashboard show` i
  `GET /api/status`. Widok bieżącego przebiegu (wybranego speca), bez prototypów: wszystkie są w `prototypes[]`. `spec` = ścieżka speca;
  `open`, `blocking` = liczby otwartych i blokujących pytań przebiegu (bez limitu); `items` = jak `items[]` (do 50 najnowszych, także odpowiedziane i wycofane).
  Wiązanie po ścieżce speca (porównanie po znormalizowanej ścieżce względnej): pytania przebiegu to pytania ze WSZYSTKICH prototypów,
  których `ask` ma `origin.spec` równe ścieżce speca. `ask` bez `origin` jest tylko w widoku projektowym.
  `origin.spec` służy wyłącznie jako filtr i nie trafia do odpowiedzi.

  | Stan | `current` |
  |---|---|
  | brak speca przebiegu (tryb `none`/`run`), brak katalogu `docs/prototypes`, katalog będący dowiązaniem | `null` |
  | spec jest, ale bez pytań przebiegu (także gdy ma prototypy) | `null` |
  | spec jest i są pytania przebiegu | obiekt |
  | plan z `Spec:` bez pliku speca | `null` |
  | uszkodzony albo za duży `questions.json` jednego prototypu | plik pominięty, reszta liczona |
  | ponad 50 prototypów w projekcie | pytania przebiegu ze wszystkich; `prototypes[]` nadal do 50 |

  `current.items` przechodzą to samo maskowanie co `items[]`. `textHtml` (przycięcie tekstu do 160 znaków przed renderem) jest
  tylko w `GET /api/status`; `dashboard show` go nie ma.
- `runs[]`: tylko przebiegi z otwartymi pytaniami, w kolejności `slug`: `{slug, open, blocking, url, addressees}`; `url` to ścieżka
  strony przebiegu na serwerze prototypów (`/_experts/<slug>`), host dokłada konsument. `addressees` (opcjonalne): `"all"`, gdy któreś otwarte
  pytanie przebiegu nie ma adresatów, inaczej posortowana suma loginów adresatów otwartych pytań.
- `items[]` (opcjonalne): do 50 najnowszych pytań wszystkich przebiegów, najnowsze pierwsze: `{id, runSlug, text (do 160 znaków), blocking,
  addressees (lista loginów, pusta = wszyscy eksperci), state (open, answered, withdrawn), at, url}`.
- Widok widza (`approvals.viewer`): ta sama odpowiedź co dla operatora (loginy, nazwiska, treści pytań, plany i teksty checkpointów są widoczne; strona jest wewnątrzfirmowa). Różni się tylko flaga `approvals.viewer` (bez zapisu zgód) i `approvals.here`; w trybie dwóch gniazd obie flagi (i `approvals.role`) pochodzą z gniazda, nie z nagłówka `Host`, a treść pozostaje bez filtra także na gnieździe odczytu.
- Renderer pokazuje toast „Pytania do eksperta: N otwartych (M blokujących)” w banerze, gdy `open > 0`: to stan, nie wynik
  akcji, więc bez timera i bez „×”; znika, gdy `open` spadnie do `0`. Odnośnik „Odpowiedz na pytania” prowadzi do
  `/_experts/<slug>` przy jednym przebiegu (tu: prototypie) albo do `/_experts` przy kilku. Adres originu to `prototype.url`
  (`null` albo `served: false` = bez odnośnika, bez zgadywania z portu), a gdy status nie ma klucza `url` (`dashboard show`, starszy
  serwer), `deps.prototypeOrigin(port)`; bez adresu toast jest samym tekstem. Pole nie zależy od `approvals.here` ani `viewer`. Toast i
  baner czekania (`source: expert`) liczą po całym projekcie.
- Zakładka „Pytania” (`tab-questions`, `view-questions`, `qCount`) ma dwie grupy (`section.q-group[data-group]`), w tej kolejności:
  „Pytania do realizacji” (`realize`: `blockingQuestions.items[]` i `assumptions.items[]` widocznego speca; wiersz = id, tekst obcięty do 160 znaków, pełny w `title`;
  znacznik „sesja czeka” przy pytaniu, na które czeka sesja według `waiting[]` ze `source: "checkpoint"`, z dopasowaniem po granicy identyfikatora: `Q1` nie oznacza `Q10`;
  pytanie z `(ekspert: qn-<hex>)` (w specu angielskim `(expert: qn-<hex>)`) w tekście dostaje znacznik „u eksperta” i nie jest liczone) i „Pytania do eksperta domenowego” (`expert`: dotychczasowa treść,
  `current`: pytania bieżącego przebiegu; prototypów tu nie ma, mają własną zakładkę). Każda grupa ma limit 50 wierszy (w grupie realizacji łączny: najpierw pytania, potem założenia), nadmiar to jedna notka „+N więcej” (licznik grupy liczy wszystkie).
  Licznik grupy realizacji = pytania blokujące bez oddanych ekspertowi (z `items[]`); licznik grupy eksperta = `current.open`; `qCount` = suma obu, a dymek karty rozbija ją
  („N do realizacji, M do eksperta”); założenia nie wchodzą do żadnego licznika. Zakładka jest widoczna, gdy którakolwiek grupa ma treść (pytanie blokujące, założenie
  albo pytanie eksperta); przy `current: null` bywa więc widoczna samą grupą realizacji. Grupa bez treści przy drugiej z treścią ma nagłówek i komunikat „Brak …”;
  obie puste ukrywają zakładkę. Pola `blockingQuestions` i `assumptions` mogą nie istnieć (starszy serwer) albo mieć zły typ: pozycje bez `id` i `question` są pomijane.
  Przy BRAKU klucza `current` (odpowiedź starszego serwera) grupa eksperta filtruje lokalnie po `prototype.slug`: pytania po `runSlug`,
  licznik z `runs[]` tego sluga; to przybliżenie (nie zna `origin.spec`). Bez `prototype.slug` grupa eksperta jest pusta; ze slugiem bez dopasowań pokazuje pustą listę „Brak …”.

### `agents`

Opcjonalne pole najwyższego poziomu (`show` i `GET /api/status`; obie drogi budują je jedną funkcją, `dashboard.tests.add_to_status`, więc są zgodne). Źródło: dziennik `.skillsync/runs/<run-id>/agents.jsonl`, który zapisują `skillsync agent-run` i `skillsync review-round` (jedna linia = jedno zdarzenie, UTF-8, tylko wartości z list zamkniętych, nic z treści sesji ani raportów). **Brak dziennika = brak pola** (`show` bez dziennika jest bajt w bajt taki jak przed wprowadzeniem pola); stary renderer ignoruje pole.

Zdarzenia (`v: 1`): `start` (`agent` `a-<n>`, `role`, `kind`, `profile`, `step`, `round`, `eta`), `eta` (`agent`, `eta`: nowy termin, przesunięcie), `end` (`agent`, `result`, `report`); `t` to czas zdarzenia ISO 8601 ze strefą. `role` ∈ `reviewer`, `verifier`, `implementer`, `test-writer`, `test-runner`, `scribe`, `mechanic`, `explore`; `kind` ∈ `review`, `run`; `profile` (tylko `review`) ∈ `spec`, `plan`, `code`, `final`, `docs`, `prototype`, `retro`, `pre-implement`; `step` to id kroku (`[A-Za-z0-9._-]{1,32}`) albo null; `round` 1–99 albo null; `eta` to `HH:MM` albo null; `result` ∈ `PASS`, `FAIL`, `CHANGES_REQUIRED`, `BLOCKED`, `NOT_RUN`, `DONE`, `CONFIRMED`, `REFUTED`, `UNDETERMINED`, `ABORTED`. Linia uszkodzona albo z wartością spoza listy jest pomijana.

```
agents: {
  running: [{agent, role, kind, profile|null, step|null, round|null, startedAt, eta|null, etaFirst|null, etaIso|null, etaShifts}],
  recent:  [{agent, role, kind, profile|null, step|null, round|null, startedAt, endedAt, seconds|null, measured, etaIso|null, result, report|null}],
  omitted: {running, recent}
}
```

- `running` = `start` bez `end`, od najstarszego; najwyżej 6 (najstarsze do `omitted.running`). `recent` = tylko biegi z `end`, najnowsze pierwsze, najwyżej 8 (reszta do `omitted.recent`); biegi `kind: run` krótsze niż 2 min albo bez żadnego terminu (`eta`) nie wchodzą do `recent` (szum, nie liczy się do `omitted`), rundy `review` wchodzą zawsze. Pełna lista jest tylko w `dashboard metrics`.
- `etaFirst` = termin ze `start` (null, gdy go nie miał), `etaShifts` = liczba zdarzeń `eta`, `eta` = ostatni termin (`HH:MM`), `etaIso` = ostatni termin rozwiązany z `t` zdarzenia, które go niosło (data i strefa zdarzenia; termin o ponad 12 h wcześniejszy niż zdarzenie to następny dzień, jak w `eta`). `startedAt` i `endedAt` to ISO 8601 ze strefą, `seconds` = `endedAt − startedAt`.
- `measured` = `false` tylko dla biegu, który zapisano wyłącznie po to, by go od razu zamknąć (`review-round freeze` bez wcześniejszego `start`: w dzienniku `start` ma `"measured":false`); wtedy `seconds` = null (czas nieznany, nie 0 s), a strona pisze „czas nieznany” zamiast „trwał …”. Każdy inny bieg ma `measured: true` i `seconds` w sekundach. Odbiorca czytający `seconds` jako liczbę musi znieść null.
- `report` to nazwa pliku w katalogu przebiegu i jest linkiem tylko wtedy, gdy plik jest w `run.files` (raport `.log` albo `.json` nie dostaje linku); w pozostałych przypadkach null.
- Czytane jest najwyżej ostatnie 500 linii i 256 KiB pliku (jedno otwarcie); osierocone `end` i `eta` (ich `start` poza ogonem) są ignorowane, powtórzone id `start` nie otwiera biegu drugi raz. Dziennik innego przebiegu niż bieżący nie jest czytany, dowiązanie w miejscu pliku lub katalogu przebiegu to brak pola.
- **Serwer nie czyta zegara i nie ma pola `stale`.** Przeterminowanie liczy konsument: bieg `running` jest przeterminowany, gdy teraz > `max(startedAt + 45 min, etaIso + 15 min)` (bez `etaIso` samo `startedAt + 45 min`). Przeterminowany bieg renderer pokazuje przygaszony („nie zakończono”), nie liczy go do „Trwa”, nie świeci jego kropki i nie pozwala mu tłumić ciszy.
- Odświeżanie: `agents.jsonl` jest w obserwowanych ścieżkach i w `signature()` serwera, więc nowa linia podbija wersję SSE.

Renderer: sekcja „Biegi podumysłów” poza aktami (jedna, widoczna w każdym akcie; lista `ul`, rozwinięta, gdy `running` jest niepusty; domyślnie tylko trwające biegi): wiersz `rola · runda N · krok S · od HH:MM · koniec ok. HH:MM`, pasek upływu (`role="progressbar"`, `aria-valuenow`, tekstowy odpowiednik w `aria-valuetext`), „ETA przesunięte ×N” przy `etaShifts > 0`, po terminie „przekroczono ETA o N min” (jak wiersz `eta` w kafelku aktu); zakończone (lista `recent`): wynik i czas trwania; lista jest ukryta za przyciskiem „pokaż zakończone (N)” / „ukryj zakończone” (`aria-expanded`, `aria-controls`; stan to wybór użytkownika z kliknięcia przełącznika, zapamiętany między odświeżeniami danych na żywo, nie przeładowaniem strony; sam przełącznik jest też, gdy nic nie trwa), a raport otwiera kliknięcie tekstu wiersza (natywny `button`, `aria-label` „Otwórz raport <plik>: <tekst wiersza>”; bez raportu zwykły tekst; osobnego przycisku „raport” nie ma). Notka „Pominięto starsze: N” liczy pominięte trwające zawsze, a pominięte zakończone tylko przy rozwiniętej liście zakończonych. Wartości z dziennika są wstawiane wyłącznie jako tekst; brak albo uszkodzone pole = brak sekcji.

Znacznik „N rund review kroku” przy kroku planu (renderer) liczy zamrożone raporty `code-review-<krok>-N.md` z `run.files` (wielkość liter bez znaczenia, także `-rN`, bez `-decyzje` i `-verifier`), tak jak etykieta `Review ×N`, a nie biegi widoczne w `agents` (te są ucięte limitami).

### `eta`

Źródło: segment `eta: <operacja> do HH:MM` albo `eta: <operacja> until HH:MM` (`ETA_AT_RE`) NAJNOWSZEGO checkpointu przebiegu
(`.skillsync/runs/<run>/checkpoints.md`), w tej samej linii co `zrobione: …; w toku: …` (segmenty rozdziela `;`):

```
- 14:05 w toku: F1.2; eta: rysowanie 12 ekranów prototypu do 15:10
- 14:05 in progress: F1.2; eta: rendering 12 prototype screens until 15:10
```

Agent pisze segment PRZED długą operacją (spec, prototyp i jego iteracje, plan, krok implementacji), powtarza go w każdej linii
raportu aż do końca operacji (czytana jest tylko najnowsza linia) i po przekroczeniu podaje w nowej linii nowy termin (bez zatrzymywania pracy); czas bierze z `date`, nie z szacunku zegara.

- `{operation, until, untilIso, untilOriginalIso, since, steps, paused, shiftSeconds}`: `operation` to tekst przed ` do `, `until` to ORYGINALNE `HH:MM`
  z checkpointu, `since` to czas checkpointu niosącego szacunek, `untilOriginalIso` to pełna data z godziną rozwiązana jak w `timing` (start
  przebiegu `RUN=` plus przejścia przez północ; szacunek o ponad 12 h wcześniejszy niż checkpoint, który go niesie, liczy się jako następny dzień),
  `untilIso` = `untilOriginalIso` + `shiftSeconds` (czas zamkniętych okien oczekiwania NA UŻYTKOWNIKA od chwili ustawienia terminu; okno z `(kto: agent)`
  nie przesuwa), `steps` = id podkroków z „w toku” tej samej linii (`[]` dla spec, plan, review), `paused` = otwarte okno oczekiwania na użytkownika
  przy szacunku z krokami. Bez startu przebiegu `untilIso` i `untilOriginalIso` są null, a `shiftSeconds` 0. Konsument pokazuje godzinę z `untilIso`
  (czas lokalny), a bez niej z `until`.
- **Koniec szacunku: jedna tabela, kolejność od góry.** Seria szacunku = ciąg linii z `eta:` tej samej operacji (tekst bez różnicy wielkości liter
  i spacji) i tych samych kroków. 1) plan `done`/`implemented`: brak `eta`. 2) `eta: -` kończy. 3) `zrobione` wszystkich kroków serii kończy (także w linii
  z `czeka:`). 4) linia z `czeka:`: seria Z KROKAMI trwa (z `eta:` w tej linii dalej wg 5–6), seria BEZ kroków kończy się (np. „czeka: GO plan” po
  specu kasuje szacunek). 5) `eta:` tej samej operacji i kroków: trwa (inny termin przesuwa i zeruje `shiftSeconds`; ten sam termin niczego nie zmienia).
  6) `eta:` innej operacji albo kroków: kończy poprzednią, zaczyna nową. 7) pierwsza linia bez `czeka:` po linii z `czeka:`, bez `eta:`, z „w toku”
  któregoś kroku serii: seria z krokami trwa jeden raz. 8) każda inna linia bez `eta:` kończy szacunek. `eta` jest więc null, gdy seria nie jest otwarta
  po najnowszej linii.
- Serwer nie czyta zegara: „przekroczono” liczy konsument z `untilIso` (po przesunięciu). Renderer NIE pokazuje szacunku w pasku powiadomień: wiersz
  „<operacja>: koniec ok. HH:MM” z żywym odliczaniem („zostało MM:SS”, od godziny „H h MM min”; po terminie „przekroczono o MM:SS”) jest w kafelku
  aktywnego aktu (`data-eta-line="act"`) i przy aktywnym kroku z `eta.steps` (`data-eta-line="step"`). `tick()` aktualizuje tekst odliczania W MIEJSCU
  (`data-eta-countdown`, `role="timer"`, `aria-live="off"`, etykieta „<operacja>: koniec ok. HH:MM, <odliczanie>” odnawiana raz na minutę i w chwili przekroczenia; bez `untilIso` jest sama godzina, bez timera). Godzina „koniec ok.” z `untilIso` jest czasem lokalnym przeglądarki, więc u widza w innej strefie niż sesja różni się od `HH:MM` z checkpointu, bez przebudowy strony. `paused` pokazuje „wstrzymane: czeka
  na <co>” zamiast odliczania; `shiftSeconds` > 0 daje dymek o przesunięciu. Przy krokach serii zakończonej z `estimates[]` (`late`/`early`) dymek
  „szacunek X, było Y, czekanie na użytkownika Z”. Wartości wstawiane są jako tekst; widz widzi to samo (stan, nie wynik akcji). Renderer bez obsługi pola
  pokazuje toast z `until`/`untilIso`. Pole nie zależy od `approvals.here` ani `viewer`.

### `estimates`

Opcjonalne pole (brak = żaden checkpoint nie ma `eta:`; `schema: 1`, addytywnie), też w `dashboard metrics` (wraz z `estimateTotals`). Wiersz na SERIĘ szacunku
(patrz „Koniec szacunku” w sekcji `eta`), nie na krok: `{steps, operation, estimatedAt, etaFirst, etaLast, etaShifts, endedAt, estimatedSeconds, actualSeconds,
userWaitSeconds, errorSeconds, adjustedErrorSeconds, state}`. `estimatedAt` = chwila pierwszego `eta:` serii, `etaFirst`/`etaLast` = pierwszy i ostatni termin
(bez przesunięcia o czekanie), `etaShifts` = liczba zmian terminu w serii, `endedAt` = chwila linii kończącej serię, `estimatedSeconds = etaFirst − estimatedAt`,
`actualSeconds = endedAt − estimatedAt` (z czekaniem), `errorSeconds = endedAt − etaFirst` (dodatni = opóźnienie), `userWaitSeconds` = suma okien oczekiwania
na użytkownika z `timing.windows` (okno, którego każda część ma `(kto: agent)`, nie liczy się) przyciętych do `[estimatedAt, endedAt]`. **Asymetria:**
przy `errorSeconds > 0` `adjustedErrorSeconds = max(0, errorSeconds − userWaitSeconds)` (opóźnienie z oczekiwania na użytkownika nie jest błędem szacunku),
przy `errorSeconds ≤ 0` `adjustedErrorSeconds = errorSeconds` bez korekt (szacunek za duży liczy się zawsze). `state`: `late` (adjusted > 0), `early` (< 0),
`ontime` (== 0), `open` (seria niezakończona: tylko `estimatedAt`, `etaFirst`, `etaLast`, `etaShifts`), `unknown` (okno oczekiwania otwarte w przedziale:
`userWaitSeconds`, `adjustedErrorSeconds` null). Bez `RUN=` albo z nieczytelną godziną brak wierszy. `estimateTotals` (metryki): `{series, late, early, ontime, open,
unknown, lateSeconds, earlySeconds, medianAbsoluteErrorSeconds}` (sumy i mediana po seriach zamkniętych `late`/`early`/`ontime`; bez kalibracji stawek).

### `substeps[]`

Podkroki o id `Fn.k` z planu (każdy krok z kropką), w kolejności planu. Czas z checkpointów (rozdzielczość minuty).

| Pole | Typ | Opis |
|---|---|---|
| `id`, `title` | string | krok planu |
| `phase` | string | etykieta fazy (część przed `:` w nagłówku `### Faza n: …`) |
| `state` | string | jak `progress.phases[].steps[].state` |
| `done` | bool | zaznaczone `[x]` w planie |
| `startedAt` | `"HH:MM"` lub null | pierwszy checkpoint z id w „w toku” |
| `finishedAt` | `"HH:MM"` lub null | pierwszy checkpoint z id w „zrobione” |
| `seconds` | int lub null | `finishedAt − startedAt` w sekundach (przejście przez północ: +24 h); null, gdy brak któregoś znacznika |
| `missingData` | bool | `true`, gdy podkrok jest zrobiony (zaznaczony albo zgłoszony), a `seconds` = null |
| `noData` | bool | `true` ⇔ `seconds` = null (także dla podkroku zaplanowanego), to samo znaczenie co `noData` w `metrics`; pole addytywne |

### `tests`

Opcjonalne pole najwyższego poziomu (brak = zakładka „Testy” niewidoczna; `schema: 1`, addytywnie): wyniki testów kroków planu z plików `.skillsync/runs/<run-id>/tests/<krok>/<n>.jsonl` (zapisuje je `skillsync test-run`). Postać: `{sections: [...], failedTotal, runningTotal, skipped?}` (`skipped`: do 20 wpisów `{path, reason}` plików i katalogów, które pominięto, bo nie dało się ich złożyć; stały powód, bez treści; brak pola = nic nie pominięto; zły plik nie psuje reszty strony); sekcja: `{step: {id, title}|null, state, attempts: [...]}` (najnowsza sekcja pierwsza, do 5 ostatnich biegów kroku, najnowszy bieg pierwszy); bieg: `n`, `state` (`running`, `passed`, `failed`, `blocked`, `interrupted`; `blocked` = koniec zapisany jako `BLOCKED`: bieg zakończył się bez wiarygodnego wyniku (polecenie się nie wykonało, przekroczyło limit czasu, przerwał je sygnał, albo przy kodzie 0 nie dało dodatniej liczby testów lub wyjście zgłasza porażki), powód w `reason`, na stronie „zablokowany”; `interrupted` = bieg bez zapisanego końca, którego proces zniknął albo milczy ponad próg, oraz koniec bez statusu lub z nieznanym statusem, na stronie „przerwany”; sekcja ma `state` swojego najnowszego biegu), `startedAt`, `endedAt`, `durationMs`, `command` (zawsze zamaskowane), `tool`, `levels` (`command`, `counts`, `tests`), `source`, `exit`, `reason`, `counts {total, passed, failed, skipped, running, waiting}`, `truncated`, `groups[]`: `{name, state, total, counts, tests[]}`; w `tests[]` tylko testy czerwone i uruchomione (do 100 na grupę): `{id, name, state, group, ms, msg}`; resztę grupy daje `GET /api/tests?run=&step=&attempt=&group=&limit=&offset=` (tylko do odczytu, na obu gniazdach jak `/api/status`; `limit` domyślnie 500, maks. 5000).
Próba zawiera najwyżej 200 grup (`MAX_GROUPS`): najpierw grupy z porażkami, potem w toku, reszta po nazwie; ucięcie następuje po sortowaniu. Pola `groupsTotal` (liczba wszystkich grup próby) i `groupsOmitted` (liczba uciętych; 0, gdy nic nie ucięto) są zawsze obecne w próbie. Liczniki próby `counts` obejmują wszystkie testy, także w uciętych grupach; testy uciętej grupy są w `GET /api/tests` i w `skillsync dashboard tests` tak jak reszta grup (`group=` albo `--group` podaje nazwę grupy). Zmiana jest addytywna, `schema` zostaje 1.

Stan „polecenie zawiodło”: w nagłówku sekcji (widocznym przy zwiniętej treści) renderer pokazuje czerwony znacznik `kod N, żaden test nie zgłosił porażki`, gdy pokazany bieg nie jest `running`, ma `levels` `tests` lub `counts`, `exit` liczbowy różny od 0 i `counts.failed = 0` (wyjątek poza raportowanymi testami; wyniki ok dotyczą tylko testów, które zdążyły się wykonać). Stan wynika z istniejących pól `exit` i `counts`: zapis biegu i `failedTotal` (licznik zakładki) się nie zmieniają. Bez znacznika: `exit` 0, brak `exit`, porażki w `counts.failed`, bieg trwający.

Pominięte pliki (lista `tests.skipped`, opisana wyżej): przy niepustej liście renderer pokazuje w zakładce „Testy” notkę `role="note"`: „Pominięto N plików lub katalogów wyników testów (nie dało się ich uwzględnić): ścieżka (powód), …” (do 5 ścieżek, potem „i N więcej”; „co najmniej 20” przy 20 wpisach, bo serwer ucina listę do 20 i nie podaje sumy; powody mają polskie opisy: katalog spoza kroków, nieczytelny; wpis całego katalogu `tests` daje zdanie „Nie udało się odczytać wyników testów.”). Przy pustych sekcjach widać samą notkę i „Brak odczytanych wyników.”.

Przycisk „na górę” (haczyk `deps.scroll.toTop`, te same progi i histereza co w dokumencie) działa też w widoku Testy; bez haczyka go nie ma. Po ukryciu lub kliknięciu fokus wraca na zakładkę bieżącego widoku (`tab-<widok>`), a widok Testy ma zapas pod treścią (`padding-bottom` 4,5 rem).

Krok planu z testami ma w `progress.phases[].steps[]` opcjonalne `tests` (`{state, attempt, counts}`; pasek przy kroku i link do sekcji) i `test: true` dla kroku oznaczonego `[T]` (tytuł jest podawany bez znacznika). Stary renderer ignoruje oba pola.

**Maska:** odpowiedź strony przechodzi przez jedną funkcję (`dashboard.tests.finalize_status`): wszystko jest maskowane, z wyjątkiem liści będących wynikiem testu (`id`, `name`, `group`, `msg`, nazwa grupy), które są surowe, dopóki w manifeście nie ma `tests.mask: true`. Dotyczy to obu gniazd, także gdy port odczytu jest widoczny w sieci lokalnej (zob. `docs/security.md`). Żądanie bez zalogowanej sesji dostaje przy wyłączonej masce `tests.publicRaw: true` (tylko `/api/status`), a renderer pokazuje wtedy w zakładce „Testy” ostrzeżenie, że wyniki są surowe.

**Klucze dla czytelnika bez sesji (lista dozwolonych, fail closed).** Czytelnik bez sesji (także sesja, która musi zmienić hasło, i zawsze gniazdo odczytu) dostaje z `/api/status`, `/api/tabs`, `/api/history` i `/api/plans` tylko **klucze główne** wymienione niżej: odpowiedzi oraz każdego wiersza ich list zakładek i planów. Każdy inny klucz główny znika bez błędu. Zagnieżdżone klucze poniżej nie są filtrowane po nazwie (działają dla nich reguły treści z akapitów niżej), ale całe drzewo kluczy tych trzech odpowiedzi przypina test `tests/test_skillsync_unified_anonymous_keys.py` z listą w `tests/fixtures/unified-anonymous-keys.json`: nowy klucz na dowolnym poziomie oblewa test i wymaga decyzji, czy może wyjść bez logowania. Zalogowana sesja dostaje wszystko jak dotąd. Listy w kodzie: stałe `PUBLIC_*_KEYS` w `dashboard/http.py`.

| Odpowiedź albo wiersz | Dozwolone klucze |
|---|---|
| `/api/status` | `schema`, `lang`, `texts`, `app`, `project`, `generatedAt`, `version`, `lastUpdate`, `git`, `plans`, `planAuto`, `mode`, `plan`, `spec`, `run`, `progress`, `acts`, `result`, `waiting`, `eta`, `silence`, `approvals`, `delivery`, `feedback`, `session` (tylko `url: null`; sesja, która musi zmienić hasło, dostaje też własne `account`, `roles`, `mode`), `prototype`, `prototypes`, `docs`, `readiness`, `assumptions`, `blockingQuestions`, `expertQuestions`, `substeps`, `timing`, `forecast`, `estimates`, `agents`, `tests`, `worktrees`, `singleOrigin` |
| `worktrees[]` i `tabs[]` | `id`, `name`, `path`, `kind`, `branch`, `head`, `current`, `history`, `lastActivity`, `waiting` |
| `/api/tabs` | `tabs`, `current`, `hidden` |
| `hidden[]` | `name`, `lastActivity`, `reason` |
| `/api/history` | `schema`, `truncated`, `count`, `tabs`, `items`, `here` |
| `/api/history` `tabs[]` | `id`, `name`, `branch`, `main` |
| `/api/history` `items[]` | `tab`, `tabName`, `path`, `title`, `status`, `sha`, `copies`, `copyTabs`, `abandoned`, `action`, `restoreTo`, `mtime` |
| `plans[]` (`/api/status`) | `path`, `title`, `status`, `awaits`, `spec`, `run`, `milestone`, `card`, `release`, `steps` (tylko `done`, `total`), `worktree`, `copies`; każdy inny klucz wiersza znika (fail closed), wiersz, który nie jest obiektem, znika w całości |
| `/api/plans` | `schema`, `truncated`, `count`, `items`, `here` |
| `/api/plans` `items[]` | klucze `plans[]` oraz `id`, `tab`, `readOnly`, `sha`, `mtime`, `copyTabs` |
| `worktree` | `id`, `name`, `branch`, `state`, `reason`, `candidates` (`name`, `branch` i elementy `candidates` to nazwy bez ścieżek: tekst zaczynający się jak ścieżka bezwzględna albo zawierający `\` jest pomijany; `Karta:` i `Wydanie:` przechodzą przez filtr treści jak każdy tekst) |

Strumień `/events` niesie tylko `version`, `heartbeat` i czas, bez danych statusu.

**Ścieżki dla czytelnika bez sesji.** W odpowiedziach `/api/status`, `/api/tabs`, `/api/history`, `/api/plans`, `/api/plan-doc` i `/api/tests` serwer ukrywa ścieżki bezwzględne w polach, które sam składa (także `command` i `reason` biegu): ścieżka pod katalogiem roboczym projektu staje się względna, pod katalogiem domowym zaczyna się od `~`, a każda inna (POSIX, Windows, UNC, `file://`) zostaje samą nazwą ostatniego członu po `…/` (katalog domowy użytkownika i sam serwer UNC: `…`). Adresy URL, trasy serwera (`/api/…`, `/_api/…`, `/_login`, `/_experts`, `/_handoff`, `/assets/…`, `/events`, `/healthz`) i pojedynczy człon spoza katalogów systemowych (np. `/feature`) zostają. Filtr działa na polach tekstowych i strukturalnych; w gotowym HTML (`html`, `moreHtml`, `…Html`) nigdy niczego nie podstawia (akapit niżej). Cytat (apostrofy, cudzysłów, odwrotne apostrofy) zaczynający się jak ścieżka bezwzględna zostaje bez zmian tylko wtedy, gdy w środku jest sama trasa serwera albo jeden człon bez `\`, dysku i spacji. Ścieżka od początku cytatu (także ze spacjami) zostaje samą nazwą; w pozostałych (np. `'/p:OutDir=C:\x\y'`) tekst przed pierwszą ścieżką jest filtrowany, a od niej do końca cytatu to jedna ścieżka. Katalog domowy Windows ze spacją w nazwie (do czterech słów), który kończy tekst, linię albo cytat, daje `…`. Filtr to heurystyka na tekście. Ścieżka pod katalogiem roboczym projektu albo domowym jest podmieniana zawsze; inna ścieżka bezwzględna przyklejona do litery, cyfry albo `_` (ścieżka POSIX także do `-`, `.`, `~`, `…`, `}`, `)`, `]`, `%`, `*`, `#` albo `$`) wygląda jak względna i zostaje bez zmian. Poza tym ścieżka ze spacją (POSIX poza cytatem albo w cytacie, który nie zaczyna się od niej, np. `'--out=/srv/a b/c'`; Windows, gdy po członie ze spacją nie ma separatora) jest skracana do spacji, a reszta zostaje jako tekst względny. Wyniki testów (liście wymienione wyżej) i treść dokumentów (`/api/doc`) pozostają jawne (decyzja z 2026-11-27).

**Pola HTML dla czytelnika bez sesji (fail closed).** Pole `html`, `moreHtml` albo `…Html` w `/api/status`, `/api/tabs`, `/api/history` i `/api/plan-doc` czytelnik bez sesji dostaje tylko bez zmian i tylko wtedy, gdy filtr (adresy e-mail i ścieżki) nie zmieniłby niczego ani w tekście źródłowym obok (`text` dla `html`, `moreHtml` i `textHtml`; `title`, `what`, `action` dla `titleHtml`, `whatHtml`, `actionHtml`), ani w tekście, który ten HTML pokazuje. W przeciwnym razie, a także gdy pole nie ma źródła obok, pole znika (z `html` także `moreHtml` i `moreLines`), a strona pokazuje zamaskowany zwykły tekst. Jeden adres albo jedna ścieżka w sekcji `## Wynik` oznacza więc cały wynik bez formatowania. Id nagłówka (`md-…`) powstaje ze słów widocznych w nagłówku, nie ze źródła Markdown.

**Strażnik HTML.** Każda odpowiedź JSON przed wysłaniem, także `/api/doc` i także dla sesji, przechodzi przez sprawdzenie pól HTML parserem według listy dozwolonych znaczników i atrybutów (to, co piszą renderery); `href` zaczyna się od `http://`, `https://`, `mailto:` albo `#`, `data-doc` jest dozwoloną ścieżką dokumentu, a wartość atrybutu nie zawiera `<`, `"` ani znaku NUL. Pola, które tego nie spełnia, serwer nie naprawia: obok zwykłego tekstu pole znika, a `html` dokumentu staje się jego ucieczonym tekstem w `<pre>`. Link, którego cel zawiera `"`, jest tekstem.

### `timing`

Czas pracy i czas czekania na człowieka, liczone z dziennika `.skillsync/runs/<run-id>/checkpoints.md` (znaczniki „w toku”,
„zrobione”, `czeka:`) i z `.skillsync/runs/<run-id>/approvals.jsonl` (zgody). Nic nie jest szacowane: czego nie da się
policzyć, jest jawnie oznaczone `unknown`. Ta sama funkcja (`build_timing`) daje `timing` w `show` i w `dashboard metrics`.

**Czas bezwzględny.** Checkpoint ma tylko `HH:MM`, więc pierwszy odczytuje się względem `RUN=<iso>` (start przebiegu), a zegar
cofający się względem poprzedniego checkpointu to następna doba. `HH:MM` jest czasem w strefie z `RUN=`, rozdzielczość to minuta
(zgody z `approvals.jsonl` mają sekundy, więc różnica do 59 s jest możliwa). Bez `RUN=`, przy nieczytelnym czasie albo gdy pierwszy
checkpoint jest wcześniejszy niż `RUN=` (zegar innej strefy, błędny start: nie zgadujemy doby) `available: false` z `reason`, a listy są puste.

**Okno czekania** (`windows[]`) otwiera checkpoint z `czeka: <co>`. Zamyka je:

- zgoda z `approvals.jsonl` o słowie wymienionym w `<co>` (`GO plan`, `GO implement`, `CP`, `READY`), pierwsza o `at` nie
  wcześniejszym niż otwarcie okna (`source: "approval"`); albo
- następny checkpoint bez `czeka:` (`source: "checkpoint"`), gdy `<co>` nie nazywa zgody (np. odpowiedź na pytanie) albo zgodę
  dano w sesji, a nie przyciskiem (brak wpisu w pliku zgód: dokładność do kolejnego ruchu sesji).

Kolejny checkpoint z `czeka:`, gdy poprzednie okno nie jest jeszcze zamknięte zgodą, jest tym samym oknem (teksty `what` łączone
`; `); po zgodzie otwiera nowe okno. Okno, którego nic nie zamyka (ostatni checkpoint przebiegu to `czeka:` i brak zgody), ma
`unknown: true`, `seconds: null`, `endedAt: null`, `source: null`; trwające czekanie nie jest liczone do bieżącej chwili.

**Czas pracy kroku** = pierwszy checkpoint z id w „w toku” do pierwszego z id w „zrobione” minus okna czekania w tym przedziale.
Krok bez któregoś znacznika (albo zrobiony `[x]` bez żadnego), z końcem przed początkiem albo obejmujący okno `unknown` ma
`unknown: true`, `workSeconds: null` i `reason` (`no-start`, `no-finish`, `order`, `open-window`). Krok zaplanowany bez znaczników
nie występuje w liście.

| Pole | Typ | Opis |
|---|---|---|
| `available` | bool | `false`, gdy nie da się ustalić czasu bezwzględnego (brak `RUN=`) |
| `reason` | string lub null | powód `available: false` |
| `windows[]` | tablica | `{what, startedAt, endedAt, seconds, source, unknown}`; czasy ISO 8601 ze strefą startu przebiegu; `unknown` ⇔ `seconds` = null ⇔ `source` = null |
| `steps[]` | tablica | `{id, phase, startedAt, finishedAt, workSeconds, waitSeconds, unknown, reason}`; `waitSeconds` = części okien w przedziale kroku (null przy `unknown`); `phase` = etykieta fazy (część przed `:` w nagłówku `### Faza n: …`, jak `progress.phases[].label`; ta sama w `show` i w `metrics`) |
| `stages[]` | tablica | per faza planu z danymi: `{phase, name, workSeconds, waitSeconds, unknownSteps, complete}`; `workSeconds` = suma czasów pracy znanych kroków fazy (kroki równoległe sumują się), `waitSeconds` = część okien w przedziale od pierwszego startu do ostatniego końca znanych kroków fazy (okno liczone raz); `complete` ⇔ nie ma kroków `unknown` i `waitSeconds` jest znane |
| `acts[]` | tablica | POMIAR czasu aktów I i II: `{key: "spec"\|"plan", startedAt, endedAt, workSeconds, waitSeconds, unknown, reason, endSource}`; akt I = od `RUN=` do pierwszej zgody `GO plan` z `approvals.jsonl`, akt II = od niej do pierwszego `GO implement`; czas pracy = trwanie minus okna czekania (jak krok). Bez zgody w pliku (zgodę dano w sesji albo akt trwa) `endedAt: null`, `unknown: true`, `reason: "no-approval"`; okno nic nie zamykające w akcie: `reason: "open-window"`; koniec przed początkiem: `"order"`. Akt II jest na liście tylko, gdy znany jest `GO plan`. Bez `RUN=` lista jest pusta. Nic nie jest szacowane |
| `totals` | obiekt | `{workSeconds, waitSeconds, windows, unknownWindows, unknownSteps, complete}`; `waitSeconds` = suma okien znanych, `workSeconds` = suma faz z czasem pracy (null, gdy żadna faza nie ma znanego czasu pracy: „brak danych”, nie zero), `complete` ⇔ brak okien i kroków `unknown` i `available` |

Renderer pokazuje w akcie III rozwijaną sekcję „Czas pracy i czekania”: sumy na fazę (praca, czekanie, znacznik „niepełne” przy
`complete: false`) oraz sumę przebiegu, a w dymku okna czekania (`what`, od–do, źródło albo „nieznane”). Brak danych to
„brak danych”, nie zero. Wartości wstawiane są jako tekst.

### `forecast`

PROGNOZA, nie pomiar: ile jeszcze PRACY do końca kroków planu, jeśli nikt na nic nie będzie czekał. Czysta funkcja `timing` i `progress` (`dashboard.forecast.build_forecast`), bez czytania plików i zegara; jest w `show` i `GET /api/status` (nie w `dashboard metrics`, który nie ma `progress`). Osobne pole od `eta` (deklaracja agenta o końcu jednej operacji), które zostaje bez zmian.

**Model (tempo przebiegu).** Odstępy między kolejnymi zakończeniami kroków (kroki z oboma znacznikami „w toku” i „zrobione”, w kolejności zakończenia; pierwszy odstęp od pierwszego „w toku”; odstęp dzielą po równo kroki zakończone w tym samym momencie, bo sesja często zgłasza kilka kroków jednym checkpointem), okna czekania wewnątrz odstępu odjęte (noc albo restart sesji BEZ markera `czeka:` wchodzi do próbki jako praca i zawyża tempo); odstęp, którego nie da się policzyć (okno bez końca przed jego końcem), jest pomijany. Wynik: `zostało kroków × kwartyl` (zakres) i `× mediana` (wartość środkowa), kwartyle metodą włączającą. Zakres kwartylowy nie jest gwarancją pokrycia (zob. wynik powtórki niżej). Tempo jest całego przebiegu, więc kroki równoległe są uwzględnione; rozmiaru kroku, zmiany tempa ani czekania na ludzi nie modelujemy. „Zostało kroków” = kroki planu bez `[x]` i bez zgłoszonych jako zrobione.

**Minimum danych:** 4 zakończone kroki z czasem w bieżącym przebiegu (stała `MIN_FINISHED_STEPS`), zakończone w co najmniej 3 różnych momentach (`MIN_FINISH_MOMENTS`; kroki zgłoszone jednym checkpointem to jedna obserwacja, nie cztery). Brak danych albo słabe dane = brak liczby z powodem, nigdy zgadywanie. Rzetelność: zakres kwartylowy pokrywa rzeczywisty czas słabiej niż nominalne 50%, a środek bywa mylny. Wniosek: zakres jest rzędem wielkości, nie obietnicą, więc strona opisuje go jako orientacyjny („orientacyjnie”, „Rząd wielkości, nie obietnica.”), a dymek podaje wzór i zastrzeżenie. Domyślnie strona pokazuje zakres z orientacyjną godziną końca; wariant samego tempa zostaje jako opcja.

| Pole | Typ | Opis |
|---|---|---|
| `scope` | string | `"plan"` |
| `reason` | string | tylko bez liczby: `plan-not-running` (plan nie jest `in_progress`), `no-run-start` (brak czasu bezwzględnego, jak `timing.available: false`), `no-remaining` (wszystkie kroki zrobione), `not-enough-data` (z `have` i `need`: zakończone kroki z czasem i minimum), `few-moments` (z `have` i `need`: różne momenty zakończenia i minimum) |
| `remaining` | int | kroków do końca |
| `samples` | int | liczba odstępów w próbce |
| `basis` | string | `"run"` (tempo bieżącego przebiegu; historia międzyprzebiegowa nie jest używana) |
| `paused` | bool | najnowszy checkpoint ma `czeka:`: zakres to praca bez czekania, strona nie podaje godziny końca |
| `lowSeconds`, `medianSeconds`, `highSeconds` | int | pierwszy kwartyl, mediana i trzeci kwartyl × `remaining`, w sekundach pracy |

**Widok na stronie.** Pole `forecast` w JSON niesie zakres (`lowSeconds`, `medianSeconds`, `highSeconds`); domyślnie strona pokazuje zakres pracy do końca kroków i orientacyjną godzinę końca (`orientacyjnie: do końca kroków ok. A–B pracy (zostało M kroków, tempo z K próbek…), bez czekania na zgody; koniec ok. HH:MM–HH:MM. Rząd wielkości, nie obietnica.`; godzina liczona z `deps.now` w chwili odświeżenia strony, bez godziny przy `paused`). Opcja `tempo` pokazuje samo tempo: „orientacyjnie, tempo: ok. N min pracy na krok, z K zakończonych kroków; zostało M kroków” (`medianSeconds / remaining`), bez sumy i godziny. Widok wybiera stała `FORECAST_VIEW` renderera (`"range"` domyślnie) albo opcja hosta `deps.forecastView` (`"range"` / `"tempo"`); zmiana nie zmienia JSON-a. Renderer pokazuje prognozę inaczej niż pomiar: etykieta „Prognoza:”, przerywana ramka i kursywa, zawsze przedział, a bez liczby powód (domyślny widok `range` pokazuje przedział, opcja `tempo` samo tempo); pomiar („Pomiar:”, ciągła ramka) to `timing.acts` w kafelkach aktów I i II. Klient bez `forecast` albo z uszkodzonym polem nie pokazuje wiersza.

### `milestones`, `releases`, `milestoneFindings`

Pola opcjonalne (CORE-2100-MILESTONE, `schema: 1`, addytywnie), te same w `dashboard show`, w `GET /api/status` sesji zalogowanej i w
`skillsync status`. Liczy je `skillsync_workflow/milestone_cli.py` (`page_fields`) z parsera `milestones.py` i kontroli
`milestone_check.py`; format plików, reguły gotowości i wydań opisuje spec skilla `milestone`.

**Checkout źródłowy.** `docs/milestones/` i `docs/releases.md` są czytane tylko z niego; kopie w powiązanych worktree są
ignorowane. Dla katalogu bez `.git` i dla głównego checkoutu (także osobnego klonu, submodułu, `--separate-git-dir` i podkatalogu) to
ten katalog; w powiązanym worktree z poprawnym powiązaniem zwrotnym, gdy wspólny katalog git nazywa się `.git` i repozytorium nie jest
bare, to ta sama ścieżka względna w głównym checkoucie. W innym worktree, przy uszkodzonym wpisie albo błędzie odczytu źródła nie da się
wykryć (bez uruchamiania gita: do wykrycia źródła czytane są `.git`, `commondir` i pliki wpisu worktree). `status` i `dashboard show` jawnej ścieżki nie przyjmują.

**`milestoneSource`**: `{path, branch}`: katalog źródła (ze znakami `/`) i jego gałąź; `branch` = null przy odłączonym albo nieczytelnym
HEAD (także z niedrukowalną nazwą), przy gałęzi nie do ustalenia (format reftable) i bez repozytorium.

**Kiedy są.** `milestones` i `releases` są obecne, gdy checkout źródłowy ma funkcję włączoną: co najmniej jeden plik
`docs/milestones/M<n>-*.md` (sam `README.md` nie wystarcza) albo `docs/releases.md` z co najmniej jednym nagłówkiem
`## Wydanie <wersja>` / `## Release <wersja>` (wersja zaczyna się od cyfry albo `v` i cyfry). Worktree bez tych plików pokazuje dane
źródła; `plans[]` i `plans[].milestone` dotyczą zawsze bieżącego katalogu. `milestoneFindings` jest obecne przy włączonej funkcji i wtedy,
gdy któryś plan bieżącego katalogu ma linię `Milestone:` (przy źródle bez plików: ostrzeżenie `milestone-unverified`). `milestoneSource`
towarzyszy `milestoneFindings`. Gdy źródła nie da się wykryć, a katalog sesji ma pliki milestone'ów, plan wydań z nagłówkiem wydania
albo plan z linią `Milestone:`, jedynym polem jest `milestoneFindings` z jedną uwagą `milestone-unverified` (bez `milestoneSource`,
`milestones` i `releases`). Bez plików w źródle i bez linii `Milestone:` w planach odpowiedź jest taka sama jak w 2.2.x i starszych: żadnego z czterech
kluczy, `plans[]` bez `milestone`, a planów innych katalogów się nie czyta. Zastany plik, który niczego nie włącza (`docs/releases.md` bez
nagłówków wydań, `docs/milestones/m1.md`), nie daje znalezisk.

**Plany.** Przy włączonej funkcji powiązania planów z paczkami (`has-plan`, `duplicate-plan-link`, `unknown-plan-link`,
`progress-mismatch`) pochodzą z checkoutu źródłowego, katalogu sesji, wszystkich powiązanych worktree obu repozytoriów (źródła i sesji) i ich
głównych checkoutów, pod tą samą ścieżką względną projektu. Główny checkout repozytorium ze wspólnym katalogiem git o innej nazwie niż
`.git` (submoduł, `--separate-git-dir`) wskazuje `core.worktree` z jego `config` (czytanego bez podążania za dowiązaniem, do 1 MiB, bez
plików dołączanych), gdy `.git` tego katalogu to plik wskazujący ten wspólny katalog; inaczej jest nim źródło albo katalog sesji, który
nie jest powiązanym worktree tego repozytorium. Zakładki strony nie mają tu znaczenia. Czytany jest tylko nagłówek planu
(pierwsze 8 KiB; wiersze przed pierwszym `## ` poza blokami kodu, tak samo dla `plans[].milestone`). Kopie o tej samej ścieżce i linii `Przebieg:` to jeden plan; blokuje go każda niezarchiwizowana kopia. Status planu dla
`progress-mismatch` daje jedna kopia: spośród katalogów z `.skillsync/runs/<run-id>/`, bez takich ze źródła, bez niego dowolna; wśród
nich ta o najdalszym statusie. Nieaktualna kopia w katalogu z przebiegiem może więc dać mylące ostrzeżenie. Limity: 64
worktree na repozytorium i 1000 planów na katalog (najnowsze według nazwy). Błąd `file-skipped` (blokuje gotowość wszystkiego) dają:
nieczytelny plan albo `docs/plans` (dowiązanie, ponad 512 KiB, zły UTF-8, nagłówek poza 8 KiB, brak uprawnień), przekroczony limit,
nieczytelna lista albo wpis `worktrees/`, istniejący katalog worktree, którego nie da się zweryfikować (także źródło albo katalog sesji
bez poprawnego powiązania zwrotnego: repozytorium z ich `commondir` nie jest czytane), nieustalony główny checkout repozytorium, które nie
jest bare (`path` = `.git`), katalog o nazwie `*.md` w `docs/plans`, nieczytelny katalog przebiegu
oraz brakujący katalog worktree z blokadą `locked`. Brakujący katalog bez `locked` to ostrzeżenie `worktree-skipped`. Uwagi o wpisach
worktree mają `path` `.git/worktrees[/<nazwa wpisu>]`. Ostrzeżenie `source-branch` (`path` = `.github/.skillsync.yaml`): manifest
źródła ma `delivery.base`, a źródło jest na innej gałęzi, na odłączonym `HEAD` albo jego `HEAD` nie da się odczytać; gałąź nie do
ustalenia (reftable) nie daje ostrzeżenia.

**`milestones[]`** (po numerze, także pliki pominięte: `id` z nazwy pliku albo null, `status` null):
`{id, path, title, status, dependsOn[], ready, blockedBy[], progress: {packages: {done, total}, requirements: {covered, total}},
packages[], releases[], gates[], decisions[], opinions[], tracker, issues[]}`.

- `ready`: „gotowy do startu” (`planned`, każda zależność `done`, żadnego błędu w nim ani w zależnościach, także pośrednich).
- `blockedBy[]` (także w paczkach): `{code, ref, path}`, kody z zamkniętej listy `milestone-status` (`ref` = status), `milestone-dependency`
  (`ref` = `M<n>`), `package-dependency` (`P<k>`), `open-gate` (`B<k>`), `has-plan` (`path` = plan), `received`, `dropped`, `data-error`
  (`ref` = kod błędu, `path` = plik z błędem). Powód z innego katalogu niż źródło niesie `worktree` (nazwa katalogu checkoutu). `ready` to
  brak jakiegokolwiek powodu; lista może być pusta przy `ready: false` tylko razem z `blockedByTruncated`. Każda paczka powtarza
  powody milestone'a (`milestone-status`, `milestone-dependency`, `data-error`).
- `blockedByTruncated`: tylko `true`, w `milestones[]` i `packages[]`, gdy lista jest przycięta: ponad 20 powodów na paczkę albo milestone,
  a w `packages[]` także po wyczerpaniu łącznego limitu 2000 powodów w odpowiedzi (w kolejności milestone'ów i paczek: paczka, na której
  limit się kończy, ma listę częściową, dalsze z powodami `blockedBy: []`). `ready` się przez to nie zmienia; `blockedBy[]` milestone'a do
  limitu łącznego się nie liczy, a komendy `skillsync milestone` go nie mają.
- `packages[]`: `{id, title, release, received, ready, blockedBy[]}`; `release` to wydanie efektywne (komórka albo jedyne wydanie z
  `Wydania:`), null = nieprzypisana; `received` to `{sha, date}` albo null.
- `releases[]` (wycinki): `{version, state, packages: {done, total}, requirements: {covered, total}}`, `state` = `empty`, `open` albo
  `complete`; kolejność: wydania z `Wydania:` według planu wydań (także puste), inne wersje, na końcu wycinek „nieprzypisane”
  (`version: null`, tylko gdy niepusty). `progress` to suma wycinków.
- `gates[]`: `{id, title, before, result}` (`before` = `P<k>`, `closure` albo null przy błędnym wierszu; `result` = `D<k>` albo null).
- `decisions[]`: `{id, when, question, choice, source}`; `opinions[]`: `{date, text}`. Treść jest dosłowna (po maskowaniu sekretów).
- `tracker`: `null` bez linii `Zgłoszenie:`, inaczej `{key, state, readAt, drift}` z lokalnej pamięci odczytu
  `.skillsync/milestone-tracker.json` checkoutu źródłowego (zapisuje ją tylko `skillsync milestone tracker --run`; strona, `status` i serwer
  trackera nie wołają). `state` = null: „niezweryfikowane” (nigdy nieodczytane, błąd odczytu, inny klucz, nieczytelna pamięć); `drift`:
  `true`/`false`, a null bez listy `workflow.milestones.tracker.done_states` w manifeście źródła (stan bez oceny rozjazdu).
- `issues[]`: `{code, severity, line}`, znaleziska pliku tego milestone'a (`line` w tym pliku albo null).

**`releases[]`** (kolejność sekcji `docs/releases.md`, powtórzona wersja raz): `{version, status, date, milestones: [{id, state, packages,
requirements}], issues: [{code, severity, line}]}`. `issues` bez `path`: znaleziska sekcji wydania mają `line` w `docs/releases.md`, a
`released-incomplete`, `empty-slice` i `release-cancelled` mają `line` wiersza `Wydania:` pliku milestone'a; pełną postać z `path`
daje `milestoneFindings`.

**`milestoneFindings[]`**: `{code, severity: error|warning, path, line, message}`, wszystkie znaleziska (także nieprzypisane do wiersza
list powyżej, do 50 na ścieżkę). Uwaga z innego katalogu niż źródło niesie `worktree`. `skillsync status` ma je dodatkowo w `findings`
jako napisy `milestone[<kod>] <ścieżka>[:<wiersz>]: <komunikat>`, z dopiskiem ` (worktree <nazwa>)` przy polu `worktree`.

**Worktree wykluczone ze strony** (`.skillsync/no-dashboard` albo `dashboard.worktrees.exclude` w manifeście głównego checkoutu; gdy tego
manifestu nie da się odczytać albo jego sekcja `dashboard:` jest błędna lub ma nieznany klucz, oraz gdy katalogu worktree nie da się
ustalić, worktree liczy się jako wykluczone; główny checkout nigdy). `status` i strona nie podają jego nazwy ani ścieżek: powód ma
`path: null` bez `worktree`; uwaga ma stały komunikat o wykluczonym worktree, bez `worktree`, z `path: null` i `line: null` (plik
milestone'a i plan wydań, jako pliki źródła, zachowują ścieżkę i wiersz), a napis w `findings` zaczyna się wtedy od
`milestone[<kod>] (excluded worktree):`. Komendy `skillsync milestone` pokazują wszystko.

**Granice liczenia na stronie i w `status`.** Łączny limit treści 4 MiB (plan wydań, potem milestone'y niezamknięte, na końcu `done`
i `abandoned`, w każdej grupie od najwyższego numeru); plik poza limitem to `file-skipped`, więc jego gotowość i gotowość zależnych
od niego to `false`. Zamknięta zależność, która wypadła z limitu, daje więc na stronie „niegotowy”, a komendy `skillsync milestone`
(bez łącznego limitu) mogą pokazać „gotowy”: rozstrzygają komendy. Strona i `status` nie czytają plików FRD (brak `source-changed`
i `source-unverified` nie znaczy zgodności) i nie uruchamiają gita (brak `untracked-files`). Postęp w osobnych klonach i na innych
maszynach nie jest widoczny. Błąd w pliku milestone'a nigdy nie psuje odpowiedzi; wyjątek części milestone'ów zostawia cztery klucze
nieobecne (`status`: jedna uwaga w `findings`).

**Maskowanie.** Treść plików jest maskowana w całości przez parser, zanim zostanie pocięta; całe pola (także ścieżki znalezisk, czyli
nazwy plików) przechodzą jeszcze `milestone_cli.mask`: ta sama funkcja co `redact`, liczona raz na różny napis (`dashboard show` i
`GET /api/status` kończą odpowiedź przez `dashboard.finalize_show`). Widok bez logowania dostaje te cztery klucze
(`PUBLIC_STATUS_KEYS`, drzewo kluczy przypięte w `tests/fixtures/unified-anonymous-keys.json`) z dotychczasowym filtrem tekstu: adresy
e-mail i ścieżki bezwzględne w treści są zastępowane, sekrety maskowane, loginy zapisane w treści, opinie, dziennik i klucze zgłoszeń
zostają; `milestoneSource.path` to sama nazwa katalogu źródła (gałąź zostaje). `plans[].milestone` przechodzi razem z `plans`.

**Na stronie** (pozycja projektu „Milestone'y”, `?view=milestones` albo na serwerze bez `/api/plans` `?tab=milestones`, renderer `createMilestoneView`). Pozycja stoi nad listą planów (na serwerze bez `/api/plans` na pasku zakładek
między zakładkami worktree a „Historią”) i jest rysowana tylko wtedy, gdy status zakładki na stronie ma `milestones` (projekt bez plików
milestone'ów nie widzi żadnej zmiany; przy niewykrytym źródle pozycji nie ma, a uwaga `milestone-unverified` stoi w widoku „Postęp”).
Przy jednej zakładce pasek jest rysowany także dla tej pozycji (decyzja właściciela do makiety, 29.11): zakładka i „Milestone'y”, bez
„Historii”. Dane są te same w każdej zakładce (liczy je checkout źródłowy); widok tylko pokazuje: graf w warstwach liczonych w
przeglądarce z `dependsOn` (cykl, zależność od cyklu albo od nieznanego milestone'a: „bez warstwy”), warstwy jako kolumny (do trzech po
jednej trzeciej szerokości; przy większej liczbie przewija się w poziomie tylko obszar grafu, dostępny z klawiatury; przy widoku do 900 px
warstwy stoją jedna pod drugą), „gotowe do startu”, otwarte bramki,
wydania (z wycinkami „nieprzypisane” złożonymi z `milestones[].releases[]` o `version: null`), błędy i ostrzeżenia z kolumną worktree i
wpływem na gotowość oraz szczegóły milestone'a (paczki z powodami, bramki, dziennik od najnowszego wpisu, opinie, tracker). Żaden przycisk
nie zmienia pliku ani nie daje zgody; wpis w pliku nie jest zgodą. Odnośnik „otwórz zakładkę” przy powodzie `has-plan` jest tylko
wtedy, gdy `worktree` powodu to nazwa dokładnie jednej zarejestrowanej zakładki serwera; bez zakładki strona pisze „(bez zakładki)”, a
przy `path: null` „ma plan (bez nazwy worktree i ścieżki)”. W zakładce worktree plan z `plans[].milestone` ma tylko odnośnik do paczki
(przy `milestones` w statusie; bez nich sam znacznik `Milestone: M<n>/P<k>`). „Dokument” otwiera plik w przeglądarce dokumentów zakładki
katalogu głównego; serwer bez tej zakładki (`serve` w worktree) pokazuje dane bez podglądu dokumentów. Wszystko z plików trafia do DOM
jako tekst; widok nie ma odnośnika `href` z danych. Starszy renderer i starszy host nowe pola ignorują.

**Dokumenty.** `docs[]` ma grupę `milestones` (plan wydań, potem pliki milestone'ów w kolejności `milestones[]`) tylko w zakładce, która jest
checkoutem źródłowym i ma funkcję włączoną; kopia w worktree nie jest pokazywana. Plan wydań ma w grupie i w odpowiedzi `GET /api/doc` `status: null` (linie `Status:`
należą do pojedynczych wydań, nie do pliku), więc ani lista, ani podgląd nie rysują przy nim znacznika. `GET /api/doc` otwiera `docs/releases.md` i pliki wprost
w `docs/milestones/` tylko wtedy, gdy są w tej grupie zakładki (ten sam warunek, pola z pamięci statusu), z tymi samymi limitami i maskowaniem
co plany. Poza nią (zakładka worktree, projekt bez funkcji, ręczny `docs/releases.md` bez nagłówka wydania, `docs/milestones/README.md`) jest
404, także dla zalogowanego. Dowiązanie w tych ścieżkach daje 404. Lista dopuszczonych ścieżek pozostałych dokumentów się nie
zmienia: `docs/releases.md` nie jest planem (także jako cel dowiązania z `docs/plans/`), celem linii `Spec:` ani odnośnikiem `data-doc` w podglądzie.
Pod listą grupy strona pisze, że inne pliki wprost w `docs/` nie są dostępne. Uwaga wydania (`releases[].issues[]` nie ma ścieżki) to
znalezisko `milestoneFindings` o tym samym kodzie i wierszu w planie wydań albo w pliku milestone'a z wycinkiem w tym wydaniu, każde raz.

**Odświeżanie.** Serwer liczy pola milestone'ów raz na zmianę obserwowanych plików zakładki (pamięć `Board.milestone_fields`, klucz:
licznik zmian obserwatora i linie `Milestone:` planów zakładki, najwyżej 30 s), nie przy każdym żądaniu. Obserwator zakładki obejmuje
`docs/milestones/` (katalog i do 200 plików `*.md` o najwyższych nazwach, tyle ile czyta parser), `docs/releases.md`,
`.skillsync/milestone-tracker.json` i manifest checkoutu źródłowego oraz, gdy źródło ma pliki, `docs/plans` źródła i powiązanych worktree
jego repozytorium (katalog i do 1000 plików o najwyższych nazwach, jak parser; do 64 wpisów `worktrees/`, w kolejności parsera) z ich
znacznikami `.skillsync/no-dashboard` i `.skillsync/dashboard-attach` (w checkoucie i w katalogu projektu): nowy znacznik wykluczenia daje nowe
pola. Listę katalogów obserwator czyta z plików `gitdir` (bez gita) i odświeża co 30 s. Zakładki jednego źródła dzielą jedno przejście `stat`
w tym samym przebiegu obserwatora (wynik młodszy niż 0,5 s, zrobiony przez inną zakładkę).

## Świeżość danych i ograniczenia

- **Świeżość.** Serwer sprawdza pliki tylko tych zakładek, które ktoś ogląda: klient strumienia `/events` albo zapytanie w ostatnich 30 s. Zapytanie po przerwie sprawdza pliki, zanim odpowie. Zmiana pliku widoczna w `/api/status` i w `version` pojawia się więc od razu, gdy ktoś patrzy, a bez klienta dopiero przy następnym zapytaniu.
- **Teksty liczone z zegara.** Przy `skipUnchanged` identycznego stanu nie rysuje się ponownie. Wiek pytań i wątków, godzinę końca prognozy, minuty ciszy etapu i bloku „Wymaga Twojej uwagi” oraz licznik terminu etapu `tick()` wpisuje w istniejące węzły, więc mówią to samo co strona narysowana od nowa. Nagłówek (`#ago`) i czas trwania zmieniają się co sekundę. Równy tekst nie jest zapisywany ponownie, także w regionach `aria-live`.
- **Windows.** `st_ctime` to tam czas utworzenia. Przepisanie pliku w miejscu z tym samym rozmiarem i przywróconym `mtime` (np. `cp -p`) oraz zmiana ACL nie unieważniają pamięci: tytułu i statusu na liście dokumentów, wyboru planu i speca, postępu z rekordów przebiegu, wierszy „Historii” i sha treści planów worktree w trybie `auto`. Zob. [domain/dashboard-server.md](domain/dashboard-server.md).
- **Dokument nieczytelny.** Dokument, którego Kokpit nie może teraz odczytać (usunięty, dowiązanie, plik inny niż zwykły, np. katalog
  albo FIFO), jest pomijany w listach i w `docs[]`. `GET /api/doc` odpowiada 404 zamiast 500; treść to `{"error": …}` z komunikatem
  klucza `docUnavailable`, bez pola `code`. Plan nieodczytany wypada z `plans[]`. Gdy żądany parametrem `plan` jest nieodczytany,
  traktuje się go jak plan nieznany: `planAuto: true` i wybór automatyczny. Gdy nieodczytane są wszystkie plany, `plan` ma `null`,
  tak jak w projekcie bez planów. Zmiana nie dodaje pól: `schema: 1` bez zmian.
- **Opcja renderera `skipUnchanged`** (domyślnie wyłączona; Kokpit ją włącza): `deps.skipUnchanged === true` nie rysuje ponownie aktualizacji, która niczego nie zmienia na stronie. Podpis porównuje status bez pól `generatedAt`, `version` i `worktrees` (pasek zakładek należy do hosta; renderer tego pola nie czyta), sesję i `canApprove`; zegar nie należy do podpisu. Próg zegara, który zmienia budowę strony (cichy etap, cisza przebiegu, przestarzały albo spóźniony subagent, zgoda starsza niż okno świeżości), jest widoczny przy najbliższym `tick()`: rysuje stronę, a sama cisza przebiegu tylko blok „Wymaga Twojej uwagi”. Każdy `render()` oraz każda zmiana stanu strony bez `render()` kasuje podpis, więc następna aktualizacja rysuje się w całości. Host bez tej opcji dostaje rysowanie każdej aktualizacji jak dotąd.

## Metryki przebiegu (`dashboard metrics`)

`skillsync dashboard metrics <projekt> <run-id> [--json] [--plan <rel>]` liczy ogólne metryki jednego przebiegu (bez
formatów warstw). Tylko odczyt; bez `--json` drukuje ten sam JSON. Wejście:

- dziennik `.skillsync/runs/<run-id>/checkpoints.md` (te same znaczniki „w toku”/„zrobione” co `substeps[]`; czasy liczy ta
  sama funkcja co `show`, więc podkrok z czasem w obu wynikach ma identyczne `seconds`, `startedAt`, `finishedAt`);
- rekordy checkpointów `.skillsync/runs/<run-id>.json` (`skillsync checkpoint`), jeśli plik jest;
- plan: `--plan` (ścieżka względna planu projektu; nieznany plan = `BLOCKED`), bez niego plan z linią `Przebieg: <run-id>` albo `Run: <run-id>` (zob. `plans[].run`; wybór
  jak dla `show`, zob. `planAuto`). Bez planu podkroki to id `Fn.k` z dziennika w
  kolejności pierwszego wystąpienia (`title` = null).

| Pole | Typ | Opis |
|---|---|---|
| `schema` | int | `1` |
| `status` | `"PASS"` | odmowa ma kształt `{schema, status: "BLOCKED", reason}` |
| `run` | string | id przebiegu |
| `plan` | string lub null | plan, z którego pochodzą podkroki; null = bez planu |
| `generatedAt` | string | czas wygenerowania, ISO 8601 z przesunięciem strefy |
| `substeps[]` | tablica | podkroki `Fn.k` w kolejności planu (patrz niżej) |
| `phases[]` | tablica | `{id, seconds}`: `id` = część id podkroku przed kropką (`F1`), w kolejności pierwszego podkroku; `seconds` = suma czasów podkroków fazy albo null, gdy choć jeden podkrok fazy nie ma danych |
| `totals` | obiekt | `substeps` (liczba), `withData`, `withoutData` (int), `seconds` (suma wszystkich podkroków albo null, gdy któryś nie ma danych lub nie ma podkroków), `measuredSeconds` (suma podkroków z danymi albo null, gdy żaden ich nie ma; wartość częściowa, zawsze czytana razem z `withoutData`) |
| `rounds` | obiekt | `records` (liczba rekordów), `failed` (`FAIL`+`BLOCKED`), `notRun` (`NOT_RUN`), `repeatedSteps` (rekordy kroku zapisanego już wcześniej); liczone jak w `skillsync metrics` i `skillsync retro`; bez pliku rekordów wszystkie cztery = null (brak danych, nie zero) |
| `failures[]` | tablica | `{step, status, causeKey}` dla rekordów `FAIL`/`BLOCKED` w kolejności pliku; `causeKey` = `cause_key` rekordu lub null; bez rekordów pusta |
| `interventions` | null | zarezerwowane; rdzeń nie mierzy interwencji człowieka |
| `estimates[]` | tablica (opcjonalne) | wiersze serii szacunku jak w polu `estimates` Kokpitu (sekcja `estimates`); brak pola = żaden checkpoint nie ma linii `eta:` |
| `estimateTotals` | obiekt (opcjonalne) | sumy po seriach szacunku, tylko razem z `estimates[]` (kształt w sekcji `estimates`) |
| `agents[]` | tablica (opcjonalne) | tylko gdy przebieg ma dziennik `agents.jsonl`: surowe wiersze WSZYSTKICH biegów w kolejności `start`, bez limitów strony i bez filtra szumu (czytane najwyżej 8 MiB od ogona): `{agent, role, kind, profile, step, round, startedAt, etaFirst, etaShifts, etaMoves[], endedAt, seconds, measured, result}`; `etaFirst` = pierwszy termin ze `start`, `etaMoves[]` = każde przesunięcie `{at, eta}`, `endedAt`/`seconds`/`result` = null dla biegu bez `end`. Bez statystyk i bez kalibracji (źródło dla N17) `seconds` = null i `measured` = false dla biegu bez pomiaru (zob. pole `agents`: `recent`); kto liczy średnie czasów, pomija taki wiersz. |
| `timing` | obiekt | czas pracy i czekania per krok i faza (jak w `show`, sekcja `timing`); plan z `--plan`/`Przebieg:`, zgody z `approvals.jsonl` przebiegu |

`substeps[]`:

| Pole | Typ | Opis |
|---|---|---|
| `id` | string | id podkroku |
| `title` | string lub null | tytuł z planu; null bez planu |
| `startedAt`, `finishedAt` | `"HH:MM"` lub null | pierwszy checkpoint z id w „w toku” / „zrobione” (także, gdy brakuje drugiego znacznika) |
| `seconds` | int lub null | `finishedAt − startedAt` (przejście przez północ: +24 h); bez obu znaczników suma `duration_seconds` rekordów kroku (zaokrąglona do sekundy), o ile każdy rekord ma czas; w przeciwnym razie null |
| `noData` | bool | `true` ⇔ `seconds` = null; czas nigdy nie jest szacowany |
| `source` | `"checkpoints.md"`, `"records"` albo null | skąd pochodzi `seconds`; null przy `noData` |

Różnica wobec `substeps[].missingData` w `show`: `missingData` dotyczy tylko podkroków zrobionych, `noData` każdego podkroku
bez czasu (także zaplanowanego). `show` ma oba pola.

Kody wyjścia: `0` = PASS; `2` = BLOCKED: brak projektu, id przebiegu spoza wzorca (`[A-Za-z0-9][A-Za-z0-9_.-]{0,79}`, np.
`../x`), brak katalogu `.skillsync/runs/<run-id>`, dowiązanie (`.skillsync`, `.skillsync/runs`, katalog przebiegu,
`checkpoints.md`, plik rekordów), nieczytelny plik rekordów, nieznany `--plan`.

Fixtures: `tests/fixtures/dashboard/<przypadek>/expected-metrics.json` (przypadki `plan-in-progress` z plikiem rekordów,
`silence`, `run-mode`); normalizacja: `generatedAt` = `2026-01-12T12:00:00+00:00`, JSON jak w `expected.json`.

## Zgodność z `skillsync status`

`skillsync status` (`skillsync_workflow/status.py`) jest wąskim, stabilnym raportem planów/przebiegów/zgód (`schema: 1`
własnego kontraktu) i nie zależy od Kokpitu. Dashboard (`skillsync_workflow/dashboard/core.py`) używa jego funkcji tam, gdzie
semantyka jest ta sama:

| Funkcja `status.py` | Użycie w dashboardzie |
|---|---|
| `git_blob_sha` | `plan.fileSha`, `spec.fileSha`, sha akcji GO |
| `_status_fields` | `status` i `statusText` planów, speców i dokumentów (słowo statusu jak w pliku, bez listy dozwolonych; brak linii = null) |
| `APPROVAL_WORDS`, `_approval_at`, `_APPROVAL_SHA`, `MAX_APPROVALS_BYTES`, `APPROVALS_FILE` | reguły przyjęcia wpisu zgody |
| `delivery_mode.delivery_info` | `delivery.mode/base/source` (ta sama wartość, którą zwraca `route`; błąd walidacji = `mode: invalid`, `source: invalid`, `error`) |

Pola rekordu planu tylko w `skillsync status` (`GET /api/status` ich nie ma; konsument JSON-u ignoruje nieznane klucze):

- `plans[].closure` `{state, sha}`, tylko dla planów `done`: `state` to `none`, `tracked`, `final`, `bad-line`, `foreign` albo `open` ([workflow](workflow.md#dowód-zamknięcia-w-planie-linia-zamknięcie)); `sha` (40 znaków hex z linii `Zamknięcie:`) tylko przy `tracked`, inaczej `null`. Pole nie niesie nazwy hosta ani ścieżek.
- `plans[].abandoned` (bool), tylko dla planów `approved` ([definicja](workflow.md#plan-porzucony)).

Pola milestone'ów (`milestoneSource`, `milestones`, `releases`, `milestoneFindings`, `plans[].milestone`) są w obu raportach te same; `skillsync status` ma dodatkowo ich napisy w `findings`.

Różnice rozstrzygnięte świadomie:

- Postęp: `status._progress` liczy każdą linię `- [ ]`/`- [x]` sekcji `## Progress` (także bez id i w blokach kodu), a dla
  starszych planów listę z `## Kroki` / `## Steps`. Dashboard (`parse_progress`) liczy tylko kroki z id (`S1`, `F1.2`, `A-1`)
  poza blokami kodu, grupuje je w fazy `### …` i nie czyta `## Kroki`. Dla planów z `## Progress`, w których każdy krok ma id
  (format skilla `feature`), `progress.total`/`progress.done` = `plans[].steps` z `status`; test zgodności porównuje oba
  polecenia na wszystkich fixtures i przypina różnicę na przykładzie.
- Zgody: `status.read_approvals` zwraca najnowszy wpis na parę (przebieg, słowo) ze wszystkich przebiegów, znormalizowany
  (bez `by`, `schema`; `planState` jest przenoszone, gdy ma status z listy). Dashboard pokazuje wpisy jednego przebiegu w postaci zapisanej (`given`, `last`), więc ma własny
  odczyt pliku z tymi samymi regułami przyjęcia wpisu.
- Odbiór planu (`needsHuman: acceptance`, `status.acceptance_pending`): przy `tracked: true` o zamknięciu rządzi git (commit ze zgodą,
  w którym plan jest `done`). Przy `tracked: false` plany nie mają historii, więc odbiór jest zamknięty, gdy ostatni wpis (przebieg,
  słowo zamykające trybu: `READY` w `pr`, `CP` w `direct`) ma `planState: done`, jego sha jest commitem repozytorium (`_commit_exists`) i plan jest teraz `done`; późniejszy wpis z innym
  stanem otwiera odbiór ponownie, zmiana innych linii planu (np. `Oddanie:`) nie. Wpis bez `planState` w tym trybie niczego nie zamyka.
- Status planu: `_status_fields` czyta pierwszą linię statusu z pierwszych 4000 znaków (także `**Status:**`, `- Status:`);
  słowo statusu to litery i `_`, z jednym wyjątkiem: `in progress`, `in-progress` i `in_progress` (każda wielkość liter) to `in_progress`; każde inne słowo spoza listy statusów planu to `unknown` (w `readiness` jest o nim ostrzeżenie), a `dashboard.doc_status` zostawia pierwsze słowo.

## Serwer (`dashboard serve`)

`skillsync dashboard serve <projekt> [--port N] | [--read-port N] [--approve-port M] [--read-bind A] [--approve-bind A] [--read-host H ...] [--approve-host H ...] [--trust-proxy --proxy-address ADR] [--allow-remote-approvals] [--allow-plain-login] [--local-only] [--secure-cookies] [--public-url URL] [--prototype-url URL]
[--prototype-port N (domyślnie port strony plus 2)] [--single-origin] [--page-port N] [--host H] [--approve-host H ...] [--read-host H ...] [--no-approvals] [--plan <rel>]
[--session-url https://…] [--poll SEK] [--verbose] [--layer id=ścieżka ...] [--standalone] [--all-tabs] [--json]` (moduł `skillsync_workflow/dashboard/http.py`, ładowany leniwie; tryb
dwóch gniazd: `skillsync_workflow/dashboard/ports.py`) działa na pierwszym planie; Ctrl+C albo SIGTERM kończy go raportem
`{"status": "PASS", "url", "stopped": true}` (kod `0`; w trybie dwóch gniazd `{"status": "PASS", "stopped": true, "ports": {"read": N, "approve": M}}`, bez pól „read”/„approve” dla pustego gniazda).
Odmowa startu = `BLOCKED` (kod `2`): port spoza 5100–5199 albo zakazany (4444–4448, 9222, 9333), brak manifestu, brak
`skills/dashboard/assets/index.html` w aktywnych warstwach, `--session-url` inny niż https bez danych logowania, `--plan`
spoza dozwolonych dokumentów, port zajęty (z numerem portu i właścicielem, zob. „Port zajęty”), nieznany klucz albo zła
wartość w `dashboard:` (zob. „Ustawienia `dashboard:`”), kombinacja flag z tabeli niżej. Port wybiera się per projekt.
Bez flag portów (`serve <projekt>`) działa jedno gniazdo strony `page` na porcie 5140 (wszystkie interfejsy): odczyt dla każdego, zgody tylko z sesji konta z rolą `approver`. Zgody nie mają tokenu.

### Tryb dwóch gniazd

Bez `--port` serwer uruchamia jedno gniazdo strony (rola `page`, port 5140). Jawne `--read-port N` i/lub `--approve-port M`
uruchamia gniazda na podane porty (flagi nie mają wartości domyślnej; numer podaje się sam). Gniazda dzielą jeden stan projektu (jeden watcher, jeden strumień SSE). Rola wynika z **gniazda**, nie z nagłówka `Host`:

| Gniazdo | Rola (`approvals.role`) | Zachowanie |
|---|---|---|
| strona (domyślne, `page`) | `page` | `GET`/`HEAD` dla każdego dozwolonego `Host`; `POST /api/approve`, `/api/feedback-approve`, `/api/plan-status` tylko z sesji `approver`; `/_login` i `/_api/v1/*` (sesje) |
| odczyt (`--read-port`) | `read` | `GET`/`HEAD` jak na stronie; każda metoda zapisu (`POST`, `PUT`, `DELETE`, `PATCH`, `OPTIONS`) = 404, przed innymi sprawdzeniami; brak tras zgód i sesji; `approvals`: `here` false, `viewer` true; `/healthz` `{ok, version, serverId}` |
| zgód (`--approve-port`) | `approve` | strona i trasy sesji jak na gnieździe strony; zgody `POST /api/approve`, `/api/feedback-approve`, `/api/plan-status` tylko z sesji `approver`; `here` true; `/healthz` `{ok, version, serverId}` |

Tryb `--port` (jedno gniazdo) nie ma pola `approvals.role`; zgody mają w nim tę samą kolejność odmów i te same warunki co na
gnieździe strony (tabela „Kolejność odmów na gnieździe zgód”). Tryb wybiera się jawnie (`--port N`); `serve` bez flag portów to tryb domyślny.

**Nasłuch.** Gniazdo strony (tryb domyślny) i gniazdo odczytu (`--read-port`) słuchają domyślnie na `0.0.0.0` (każdy interfejs, także LAN).
Kolejność źródeł dla gniazda strony lub odczytu: flaga `--read-bind A`, potem `--host H` (w trybie domyślnym BLOCKED; z `--read-port` tylko odczyt; `--host ''` = wszystkie
interfejsy), potem `dashboard:` w manifeście projektu, potem `dashboard:` w configu maszyny, na końcu domyślne `0.0.0.0`.
Gniazdo zgód (tylko z jawnym `--approve-port`): flaga `--approve-bind A`, potem `dashboard:` (manifest, config maszyny), na końcu `127.0.0.1`. `--host`
go nie dotyczy. `approve_bind` nie działa w trybie domyślnym, bo zgody idą przez gniazdo strony.
Jawny bind wygrywa ze skrótem `local_only` w tym samym źródle. Adres: literał IP, `localhost`, `0.0.0.0` albo `::`. `--no-approvals`
nie zmienia nasłuchu strony (bez zgód). W trybie `--port` nasłuch to `127.0.0.1`, chyba że podano `--host`.
Gniazdo ze stroną i trasami sesji (strona, zgody, tryb `--port`) oraz origin prototypów, gdy słuchają na adresie bez logowania lokalnego (nie `127.0.0.1`, `::1`, `localhost`, `0.0.0.0` ani `::`; także inny adres z `127.*`), mają drugie gniazdo na `127.0.0.1` z tym samym portem i `serverId`; zajęty port na `127.0.0.1` = BLOCKED. Konsola wypisuje oba adresy. Plik stanu opisuje nadal adres z flagi (`host`, `bind`), a adres strony dla człowieka (`url`, `--detach`, dopisanie) to `127.0.0.1`.

Przy nasłuchu poza loopbackiem konsola wypisuje ostrzeżenie o dostępności dla każdego urządzenia w sieci; zgody działają tylko
lokalnie albo przez TLS (zob. „Zgody” poniżej). Ruch bez TLS jest nieszyfrowany; logowanie z sieci przez zwykły HTTP obsługują tylko konta `commenter` i `expert` (z `--allow-plain-login`), nigdy `approver`.

**Ustawienia `dashboard:`.** Sekcja `dashboard:` jest w configu maszyny (`~/.config/skillsync/config.yaml`) i w manifeście projektu.
Klucze: `local_only: true|false` (`true`: oba gniazda na `127.0.0.1`; `false`: brak preferencji), `read_bind`, `approve_bind`
(literał IP, `localhost`, `0.0.0.0` albo `::`). Pierwszeństwo: flaga CLI (`--read-bind`/`--approve-bind`, dla odczytu potem `--host`) >
manifest > config maszyny > domyślne; manifest może tylko ZAWĘŻAĆ (loopback albo `local_only: true`), szerszy adres w nim blokuje `serve`, a uszkodzony config maszyny blokuje `serve` także przy flagach pokrywających oba gniazda. Nieznany klucz: `doctor` ostrzega, `serve` BLOCKED z nazwą klucza. Zła wartość: błąd
z nazwą klucza, nigdy z wartością. Dla tego ustawienia nie ma zmiennej środowiskowej: tylko config i manifest.

**Port zajęty.** Przed bindem każde gniazdo jest sondowane połączeniem `connect` na loopback (`dashboard.ports.port_taken`)
na każdym systemie: gdy coś już przyjmuje połączenia na tym porcie, start kończy się `BLOCKED` (exit 2) z numerem portu,
flagami do zmiany (`--read-port` / `--approve-port`) i właścicielem portu: projekt z plików stanu albo „inny proces”. Sonda
jest potrzebna, bo na macOS/BSD (`SO_REUSEADDR`) i na Windows węższy adres może związać się obok cudzego `*:P`, a sam bind
tego nie wykryje. Serwer nie przechodzi na inny port. Na Windows gniazda dwóch portów dostają `SO_EXCLUSIVEADDRUSE`:
drugi proces nie przejmie węższego adresu.

**Konsola przy starcie.** Przy odczycie poza loopbackiem jedno ostrzeżenie o dostępności strony dla każdego urządzenia w sieci
lokalnej (plany, specyfikacje, wyniki, sekrety zredagowane heurystycznie, ale wyniki testów jawne, bez maski; ruch nieszyfrowany), z podpowiedzią `--read-bind 127.0.0.1`
albo `dashboard.local_only: true`. Adresy IPv4 maszyny (sieć tylko-IPv6 ich nie
dostanie) są wypisane po jednym w linii, z adresem po nazwie maszyny (`http://<nazwa>.local:5140/`); nazwa maszyny (`socket.gethostname()`)
pojawia się w komunikacie startowym. Konsola podaje, że zgody działają tylko lokalnie albo przez TLS, a sesja jest kontem `approver`.
Gdy oba gniazda słuchają na loopbacku, konsola pisze `the page is on this machine only (listening on loopback)`. Na Windows, przy pierwszym nasłuchu na
`0.0.0.0`, jest linia o Zaporze Windows: „Zezwól” w sieci prywatnej daje podgląd z telefonu, odmowa zostawia stronę lokalnie,
w sieci publicznej nie zezwalaj. Na macOS zapora aplikacji może też zapytać o dostęp przy pierwszym nasłuchu.

**Linie konsoli** (jedna linia na gniazdo): w trybie domyślnym `page (everybody reads; consents after signing in with an account that has the role approver, locally or through TLS): <url>  [listening on <bind>:<port>]`;
w trybie dwóch gniazd `read (for tunnels and links): <addr>  [listening on <bind>:<port>, no consents]` oraz `consents (sign in with an account that has the role approver): <url>  [listening on <bind>:<port>]`. Adres nigdy nie zawiera sekretu.

**Start atomowy.** Oba gniazda wiązane są przed wątkami, plikami stanu i wpisami w konsoli. Błąd drugiego wiązania zamyka
pierwsze i kończy `BLOCKED` (`nie można nasłuchiwać …; porty … muszą być wolne`, z numerem portu i właścicielem) bez śladu
stanu. Ctrl+C albo SIGTERM zamyka oba gniazda i usuwa oba pliki stanu.

**Jak zatrzymać serwer na Windows** (`dashboard serve` i `prototype serve`; na Linuksie i macOS bez zmian: Ctrl+C albo SIGTERM). Kolumna „Pomiar” odsyła do zapisu w [docs/measurements/](measurements/README.md) (data, system, wersja, polecenie, wynik) albo mówi, że wiersz jest tylko oczekiwany z dokumentacji systemu i nie był mierzony:

| Sposób | Skutek | Plik stanu po zatrzymaniu | Pomiar |
|---|---|---|---|
| Ctrl+C w konsoli serwera | łagodnie: raport `PASS`/`stopped`, kod wyjścia 0 | usunięty | zmierzone: [win-stop-ctrl-c](measurements/win-stop-ctrl-c.md) |
| `CTRL_BREAK_EVENT` do serwera uruchomionego z `CREATE_NEW_PROCESS_GROUP` (`os.kill(pid, signal.CTRL_BREAK_EVENT)` z launchera, wspólna konsola) | łagodnie jak Ctrl+C (sygnał `SIGBREAK`), kod wyjścia 0; drugi CTRL_BREAK w ciągu 10 s po pierwszym jest ignorowany (nie przerywa sprzątania; zmierzono drugi sygnał po 0,15 s, okno 10 s wynika z kodu), późniejszy zatrzymuje ponownie | usunięty (w trybie dwóch gniazd oba pliki) | zmierzone: [win-stop-ctrl-break](measurements/win-stop-ctrl-break.md) |
| `Stop-Process`, `taskkill /F`, `Popen.terminate()` | twardo (`TerminateProcess`), bez sprzątania | **zostaje** (plik stanu bez sprzątania; `dashboard url` i dopisanie wykrywają go przez `/healthz`) | zmierzone: [win-stop-hard-kill](measurements/win-stop-hard-kill.md) |
| `taskkill /PID` bez `/F` | nie działa: „This process can only be terminated forcefully (with /F option).” | – | zmierzone: [win-stop-taskkill-no-f](measurements/win-stop-taskkill-no-f.md) |
| zamknięcie okna konsoli (przycisk „Zamknij”) | łagodnie: system wysyła `CTRL_CLOSE_EVENT`, serwer sprząta (handler czeka najwyżej `min(4 s, limit systemowy − 1 s)`, w pomiarze limit 5000 ms), potem system kończy proces (kod wyjścia niezmierzony); poza limitem albo bez handlera twardo | usunięty | zmierzone w klasycznej konsoli (`ConsoleWindowClass`): [win-stop-console-close](measurements/win-stop-console-close.md); Windows Terminal (pseudokonsola) niezmierzony |
| Menedżer zadań („Zakończ zadanie”) dla aplikacji konsolowej | oczekiwane: według dokumentacji systemu to samo zdarzenie `CTRL_CLOSE_EVENT` co przy zamknięciu okna, więc łagodnie jak wyżej; dla procesu bez okna możliwe zakończenie przez `TerminateProcess` (twardo) | oczekiwane: usunięty albo zostaje | niezmierzone (oczekiwane) |

Po twardym zakończeniu port jest wolny od razu, a następny start na tym samym porcie zastępuje plik stanu; plik innego portu zostaje, aż ten port zostanie użyty ponownie. Ctrl+C dziedziczy ustawienie „ignoruj CTRL+C” po procesie rodzicu (np. skrypt uruchomiony z sesji ssh): wtedy serwer uruchomiony z takiego procesu go nie odbierze, a CTRL_BREAK tak. Dziecko uruchomione z `CREATE_NEW_PROCESS_GROUP` w ogóle nie dostaje Ctrl+C (system wyłącza go w nowej grupie), więc launcher zatrzyma je tylko CTRL_BREAKiem.

**Kombinacje flag** (wszystkie walidacje przed bindem; `BLOCKED`, kod `2`):

| Wywołanie | Wynik |
|---|---|
| `serve <projekt>` | jedno gniazdo strony na `0.0.0.0`, port 5140; zgody przez sesję `approver` |
| `serve --no-approvals` | jedno gniazdo strony na `0.0.0.0`, port 5140, bez zgód (`POST` zgód = 403 `approvals_disabled`) |
| `serve --port N` (z `--host`, `--approve-host`, `--read-host`) | jawny tryb jednego portu, `127.0.0.1` (chyba że `--host`) |
| `serve --host A` | BLOCKED z podpowiedzią: tryb jednego portu `--port N --host A`, tryb dwóch gniazd `--read-port N --host A` (odczyt) |
| `serve --approve-host H` (bez portów) | BLOCKED z podpowiedzią: `--port N --approve-host H` albo `--approve-port M --approve-host H` |
| `serve --read-host H` | jedno gniazdo strony; `H` dodaje nazwę `Host` |
| `serve --read-bind A` | jedno gniazdo strony z podanym bindem |
| `serve --approve-bind A` (bez `--approve-port`) | BLOCKED: zgody idą przez gniazdo strony |
| `serve --allow-proxy-headers` | BLOCKED (usunięte; za proxy z TLS: `--trust-proxy --proxy-address ADR`) |
| `serve --read-port N --approve-port M` | odczyt na `0.0.0.0`, zgody na `127.0.0.1` |
| `serve --read-port N --approve-port M --host A` | odczyt na `A`, zgody na `127.0.0.1` |
| `serve --approve-port M --host A` (bez `--read-port`) | BLOCKED: `--host` dotyczy odczytu |
| `serve --port N` z `--read-bind`, `--approve-bind`, `--read-port` albo `--approve-port` | BLOCKED |
| `--port N` z `--read-port` i `--approve-port` razem | BLOCKED (niejednoznaczne) |
| `--read-port` i `--approve-port` z tym samym numerem | BLOCKED |
| `--no-approvals` z `--approve-port` albo z `--approve-bind` | BLOCKED (port zgód nie startuje bez zgód) |
| `--no-approvals` z `--read-port` | dozwolone: tylko odczyt |
| `--approve-host '*'` | BLOCKED |

Bez portów w trybie domyślnym dozwolone są `--read-host` i `--read-bind` (oba dotyczą jedynego gniazda strony). `--approve-bind`
jest BLOCKED bez `--approve-port`. Gdy `--host` albo `--approve-host` jest podane bez portów, start kończy się BLOCKED z podpowiedzią:
zapis trybu jednego portu (`--port N --host A`, `--port N --approve-host H`) i trybu dwóch gniazd (`--read-port N --host A`).

`--approve-host` z samym `--read-port` jest dozwolone: jego nazwy otwierają również odczyt. `--read-host '*'` (dowolna nazwa)
działa tylko na gnieździe odczytu (`--read-port`); na gnieździe zgód nie daje dostępu.

Jawne `--read-port N` / `--approve-port M` bez bindów: odczyt na `0.0.0.0`, zgody na `127.0.0.1`. Zgody z innego urządzenia
wymagają `--approve-bind 0.0.0.0` albo ustawienia `approve_bind` w `dashboard:` oraz logowania przez TLS (zgody bez TLS są tylko lokalne).
`--host X` przesuwa tylko bind odczytu (`--host ''` = wszystkie interfejsy); gniazdo zgód zostaje na `127.0.0.1`, dopóki nie ma jawnego `--approve-bind` albo `approve_bind`.

### Serwer projektu i zakładki

Jeden projekt git (wspólny katalog git, `commondir` po `realpath`) ma jeden serwer rodzaju `project` na jednym zestawie portów; obsługuje główny katalog (jeśli istnieje) i powiązane worktree jako **zakładki**. Serwer rodzaju `standalone` (start z `--standalone`, `--no-approvals`, `--layer`, z flagą ustawień obok działającego serwera projektu albo z katalogu, który nie przechodzi walidacji zakładki) ma jedną zakładkę katalogu startu, nie przyjmuje innych i nie jest celem dopisania. Rodzaj ustala start i nie zmienia się w trakcie życia serwera. Komendy (`serve`, dopisanie, `url`, flagi `--standalone`, `--all-tabs`, `--json`, kody `BLOCKED`): [cli.md](cli.md). Reguły rejestru i pułapki: [domain/dashboard-server](domain/dashboard-server.md).

**Serwer starszej wersji.** Serwer, którego plik stanu (albo plik drugiego gniazda tego samego `serverId`) ma pole `token` (wersje 1.x, także schema 2 z zakładkami), nie jest celem dopisania: `serve` i `serve --detach` bez flag ustawień kończą się `BLOCKED` `legacy_server` z portem i PID, jak przy serwerze schema 1.

**Zakładka** to katalog roboczy z własnym `Board` (korzeń, cache, blokada zgód, ścieżki feedbacku). Wspólne dla serwera są gniazda i opcje nasłuchu, `serverId` i limity: najwyżej 16 widocznych zakładek, jeden wątek obserwatora, jeden licznik SSE (64 łącznie, 48 na gnieździe odczytu i 16 na gnieździe zgód, niezależnie od liczby zakładek). Id zakładki: `main` (główny katalog) albo pierwsze 12 znaków szesnastkowych `sha256` znormalizowanej ścieżki (na Windows i macOS bez rozróżniania wielkości liter); musi pasować do `^(main|[0-9a-f]{12})$` i jest wyłącznie kluczem słownika rejestru, nigdy częścią ścieżki pliku. Gdy dwie ścieżki dają to samo 12-znakowe id, druga zakładka jest pominięta z ostrzeżeniem w logu.

**Adresowanie.** Strona serwera z `GET /api/plans` używa `/?p=<id>` (plan), `/?view=done` (zakończone) i `/?view=milestones` (Milestone'y); stare `/?tab=<id>` przekierowuje na plan tej zakładki (zakładka bez planu otwiera „Inne worktree”), `?tab=history` na `?view=done`, `?tab=milestones` na `?view=milestones`. Strona serwera bez tej trasy zostaje przy adresach `/?tab=<id>`, `/?tab=history` i `/?tab=milestones` (żadne z nich nie jest id zakładki katalogu; `milestones` bez pól milestone'ów w statusie wraca do zakładki). Trasy `GET /api/status`, `/api/doc`, `/api/tests` i `/events` przyjmują `?tab=<id>`; bez `tab` odpowiada zakładka domyślna (katalog uruchomienia serwera). Id spoza wzorca, nieznane, zakładka, której już nie ma, i zakładka domyślna wykluczona znacznikiem albo kluczem manifestu dają 404 `{error, code: "unknownTab"}`; `/api/doc` rozwiązuje ścieżkę wyłącznie pod korzeniem wskazanej zakładki. `/api/tabs`, `/api/history`, `/api/descriptions`, `/healthz` i assety nie biorą `tab`. Strona ukrywa w menu planów zakładki plany `done` i `archived` (są w Historii) tylko wtedy, gdy serwer ma więcej niż jedną zakładkę; serwer z jedną zakładką pokazuje menu jak dotąd. Zakładka, która zniknęła spod strony, zostaje na niej oznaczona także wtedy, gdy na serwerze została jedna (strona nie przełącza treści sama; inną wybiera użytkownik), a nieznany `?tab=` na serwerze z `/api/tabs` pokazuje zakładkę domyślną z ostrzeżeniem. Wykluczona zakładka domyślna nie jest wymieniana w `GET /api/tabs` (zachowanie docelowe). Pole `worktrees[]` w statusie: [sekcja wyżej](#worktrees).

**`GET /api/tabs`** (każde gniazdo, które czyta; bez tokenów): `{tabs: [{id, name, path, kind, branch, head, current, history}], current[, hidden]}`; `tabs[]` ma te same pola co `worktrees[]` poza `lastActivity` i `waiting`, a `history` to liczba planów `done` i `archived` zakładki z ostatniego odświeżenia listy (0 do pierwszego odświeżenia; licznik na pasku „Historia”); `current` to id zakładki domyślnej. Worktree ma zakładkę, gdy przechodzi walidację (powiązanie zwrotne gita, brak wykluczenia) i jest dołączony (znacznik `.skillsync/dashboard-attach`, `dashboard attach`) albo przypięty przez `serve`; w trybie `dashboard.worktrees.mode: auto` zamiast dołączenia decyduje ślad pracy skillsync. Zgody, trasy z `?tab=`, ochrona zapisu, widok bez logowania i „Historia” dotyczą zarejestrowanych zakładek, więc plany niedołączonych worktree nie trafiają do „Historii”. Odłączona zakładka znika jak usunięta (dwa odświeżenia, potem 410 `tabGone`). Nagrobek niesie powód: `removed` (worktree usunięty), `detached` (odłączony albo bez śladu pracy w trybie `auto`), `inactive` (wypchnięty jako nieaktywny) albo `limit` (ponad limit 16). Odpowiedź 410 ma wtedy `{error, code: "tabGone", reason}`; dla `inactive` i `limit` tekst mówi prawdę, że zakładka jest ukryta, a worktree istnieje (dołączenie: `skillsync dashboard attach KATALOG`), a nie że został usunięty albo odłączony. Strona bierze powód z odpowiedzi 410 albo z `hidden[]` (`reason`) i pokazuje go w pasku, alercie i komunikatach „Historii”. `hidden[]` jest tylko przy serwerze projektu: worktree, które ostatnie odświeżenie pominęło, od najnowszej aktywności, najwyżej 64, `{name, lastActivity, reason}` bez ścieżki i tokenu; `reason`: `unattached` (niedołączony; tryb domyślny `attached`), `trace` (brak śladu pracy skillsync; tylko tryb `auto`), `inactive` (nieaktywny dłużej niż `dashboard.worktrees.inactive_days`, domyślnie 7 dni) albo `limit` (ponad limit 16). `lastActivity` jak w `worktrees[]` (w trybie `attached` liczy się też czas znacznika, więc `inactive` oznacza brak aktywności także od ostatniego `dashboard attach`). Wykluczone worktree nie są tam wymieniane. Strona bez `/api/tabs` (starszy serwer, odpowiedź 404) jest jednozakładkowa. Przy jednej zakładce pasek zakładek nie jest rysowany, chyba że `hidden[]` nie jest pusta (dowolny powód), status ma `milestones`, wybrana zakładka zniknęła spod strony, `?tab=` wskazuje nieznaną zakładkę albo zgoda wysłana z innej zakładki skończyła się wynikiem do pokazania: wtedy pasek ma tę zakładkę, pozycję „Milestone'y” (przy `milestones`; obok znikniętej zakładki tylko dopóki widok „Milestone'y” jest otwarty), oznaczoną zakładkę, która zniknęła, „pokaż wszystkie” (przy `hidden[]`) i alert (zniknięta zakładka, nieznany `?tab=`, wynik zgody), bez „Historii”. Gdy widok „Milestone'y” jest otwarty, a zakładka pod nim zniknęła, zaznaczona pozostaje pozycja projektu, „Dokument” prowadzi do zakładki `main`, a Wstecz i Dalej przechodzą między widokiem a stroną znikniętej zakładki (obowiązują jej reguły: bez zgód i bez samoczynnej zmiany treści).

**Zakładka w zgodzie.** Zgoda nie ma tokenu ani nagłówka `X-Approve-Token`. Adres zakładki to `/?tab=<id>` (bez fragmentu). Zgoda niesie pole `tab` w ciele żądania: brak pola na serwerze z więcej niż jedną zakładką to 400 `badRequest`, a nieznany id to 404 `unknownTab`, zakładka po zniknięciu (nagrobek) to 410 `{error, code: "tabGone", reason}` (`reason`: `removed|detached|inactive|limit`). Pliki stanu nie zawierają żadnego sekretu (`tabs[]` to `{id, path[, current]}`); `serve` i `url` drukują adresy bez fragmentu, a `--all-tabs` dodaje adresy wszystkich zakładek.

**Kolejność odmów zapisu** (tabela „Kolejność odmów na gnieździe zgód”): po sesji, roli i CSRF serwer sprawdza `tab` z ciała i stan zakładki. Dopiero po tym:

| Sytuacja | Odpowiedź |
|---|---|
| `tab` z nagrobkiem zakładki (przed chwilą zniknęła, np. worktree usunięty, odłączony, nieaktywny albo ponad limit) | 410 `{error, code: "tabGone", reason}`, bez zapisu |
| `tab` nieznany | 404 `unknownTab` |
| zakładka zniknęła między sprawdzeniem a zapisem | 410 `{error, code: "tabGone", reason}` |
| powiązanie zwrotne (R2) albo korzeń zakładki zmienione, wykluczenie (R3) dodane od rejestracji, nieczytelne `dashboard.worktrees` albo serwer bez projektu i z wieloma zakładkami (re-walidacja tuż przed zapisem, pod blokadą zakładki) | 409 `tabChanged`, bez zapisu |
| `branch`/`target`/`mode`/`base` z CP lub READY inne niż pokazane na stronie | 409 `delivery_changed`, bez zapisu |
| `planState` inny niż status planu w chwili zapisu | 409 `plan_state_changed`, bez zapisu |
| `sha` inne niż oferta zakładki | 409, jak dotąd |

Nagrobek (id, znormalizowana ścieżka, czas) zostaje po wyrejestrowaniu zakładki na 10 minut, najwyżej 64 naraz (najstarszy wypada); ponowna rejestracja tej samej ścieżki go kasuje. Zakładka usunięta przez wykluczenie nagrobka nie dostaje, więc zgoda do niej dostaje 404 `unknownTab`, jak do nieznanej zakładki. Wyrejestrowanie następuje po dwóch kolejnych odświeżeniach listy (co 2 s) bez zakładki; zakładka domyślna nigdy nie jest usuwana (po wykluczeniu odpowiada jak nieznana, a zapisy odmawia re-walidacja). Re-walidacja jest ochroną najlepszego wysiłku (zawęża okno podmiany ścieżki, nie eliminuje go). Dla zgód GO/CP/READY rewalidacja następuje przed czekaniem na blokady plików, więc to również ochrona najlepszego wysiłku: zakładka zmieniona w trakcie tego czekania może jeszcze dostać zapis.

**Które zapisy trafiają do zakładki.** CP, READY, GO plan, GO implement i zmiana statusu planu zapisują wyłącznie w katalogu zakładki wskazanej przez `tab`, pod blokadą jej zgód; dwa worktree o identycznym HEAD mają identyczne `sha`, więc izolację daje wtedy pole `tab` i `Board` zakładki, nie `sha`. Zgoda feedbacku (`POST /api/feedback-approve`) wymaga istniejącej zakładki, ale zapisuje w magazynie feedbacku **głównego katalogu** projektu (`.skillsync/feedback`, wspólnym dla projektu) z polem `tab` (id zakładki, tylko audyt); nie dotyka `runs` ani `docs` żadnej zakładki. Wpis `approvals.jsonl` z serwera projektu ma pole `worktree` (nazwa katalogu zakładki).

**`POST /api/plan-status`** (sesja `approver` na gnieździe strony albo zgód; to akcja zapisu na własnej trasie, nie zgoda GO i nie dotyka `approvals.jsonl`): ciało `{tab, path, sha, action}`, wszystkie cztery pola obowiązkowe (tekst), `action` to `archive`, `unarchive` albo `abandon`, `path` plan z `docs/plans`, `sha` to blob sha pliku z listy. Łańcuch odmów jak przy `/api/approve` (sesja `approver`, CSRF, `Origin`); `tab` wskazuje zakładkę, której dotyczy plik. Serwer sam wylicza dozwoloną zmianę `archive` `done` → `archived`; `abandon` `approved` → `archived` z dopisaniem linii `Porzucony:`, tylko dla planu [porzuconego](workflow.md#plan-porzucony) (inaczej 409 `notAbandoned`); `unarchive` `archived` → `done`, a dla planu z linią `Porzucony:` → `approved` bez tej linii. Zapis wykonuje, pod blokadą pliku `<korzeń>/.skillsync/locks/plan-status.lock` (czekanie do 3 s, potem 409 `locked`; blokada chroni zapisy skillsync, w tym CLI `plan archive|approve`, nie edytor), po ponownej walidacji zakładki: (1) wiersz audytu `intent`, (2) zmiana linii `Status`, (3) wiersz audytu `done`. Audyt to `<korzeń>/.skillsync/audit/plan-status.jsonl` (JSON Lines, limit 1 MiB bez rotacji; zapis jak `record_approval`: bez dowiązań na drodze, blokada pliku, `O_NOFOLLOW`): `{at, by, via, tab, path, from, to, sha, phase}`, gdzie `phase` to `intent`, `done` (z `sha` po zmianie i `shaBefore`) albo `failed` (zmiana nie powiodła się po zapisanej intencji), `by` to pseudonim konta sesji, która zmieniła status (pole `account` konta; nie użytkownik systemu), `via` to `{port, host, peer}` gniazda zgód. Porażka zapisu audytu PRZED zmianą (także wyczerpany limit) = 500 `auditRefused` i brak zmiany; porażka po zmianie = 200 z `auditFailed: true` i wpis w logu serwera. Odpowiedź 200: `{ok, tab, path, from, to, sha, auditFailed}`. Odmowy `{error, code}`: 401 `login_required` / `session_expired`, 403 `forbidden_role` i `approvals_disabled` (`--no-approvals`), 400 `badRequest`, 404 `planGone`, 409 `shaMismatch` (plik zmieniony od wyświetlenia), `statusNotAllowed`, `tabChanged`, `locked`, 410 `tabGone`, 500 `auditRefused` i `serverError`. Zmiana linii `Status` w pliku śledzonym zabrudza `git status` tego worktree i może dać konflikt przy scaleniu; wiersz audytu leży w katalogu zakładki i znika razem z worktree.

**`GET /api/history`** (każde gniazdo, które czyta; strona czyta ją przy otwarciu widoku Historia i po udanym `POST /api/plan-status`, a w tle, dla licznika na pasku, tylko przy widocznej karcie i nie częściej niż co 60 s): zakończone i porzucone plany wszystkich zakładek, czytane wyłącznie z korzeni zarejestrowanych zakładek (nigdy ze ścieżki z żądania), zakładka domyślna pierwsza. Odczyt używa stanu rejestru zakładek, więc zakładka wykluczona (R3) albo niespełniająca już R2/R3 znika z listy dopiero po odświeżeniu rejestru (okno ujawnienia to ok. dwa odświeżenia listy plus TTL 2 s wyniku); zapisy rewalidują zakładkę na dysku. Wiersz to para (`path`, blob `sha`): ten sam plik w kilku zakładkach jest pokazany raz, z `copies` i `copyTabs` (prezentacja, nie zapis między zakładkami), a przyciski zmiany statusu działają na kopii zakładki właściciela wiersza. `abandoned` oznacza plan `approved` spełniający definicję [porzuconego](workflow.md#plan-porzucony) (liczoną w katalogu zakładki) i ma akcję `abandon`; `restoreTo` mówi, dokąd wróci wiersz `archived` po `unarchive` (`approved` przy linii `Porzucony:`, inaczej `done`; w innych statusach `null`). Pola i limity: wiersz tabeli tras. Podgląd planu: `GET /api/doc?tab=<zakładka właściciela>&path=…`. Odczyt używa stanu rejestru zakładek z ostatniego odświeżenia listy i krótkiego TTL (2 s) własnego wyniku; cache odpowiedzi jest unieważniany po każdym udanym zapisie statusu planu (także z `auditFailed`), więc Historia odświeża się od razu po archiwizacji i przywróceniu; pełna rewalidacja zakładek (R2/R3) odbywa się tylko na zapisach, więc lista może do kilku sekund pokazywać plany zakładki, która właśnie przestała spełniać R2/R3.

**`GET /api/plans`** (każde gniazdo, które czyta; strona czyta ją przy otwarciu i odświeża w tle): lista planów całego serwera, czytana wyłącznie z korzeni zarejestrowanych zakładek i z katalogów `dashboard.plans` (nigdy ze ścieżki z żądania): `{schema: 1, truncated, count, items[], problems[], here}`. `items[]`: `id` (12 znaków szesnastkowych `sha256` pary identyfikator źródła i ścieżka względna; zakładki projektu mają wspólne źródło, więc kopie planu w wielu worktree to jedno id; kolizja id pomija późniejszy plan), `path`, `title`, `status`, `spec`, `run`, `mtime`, opcjonalnie `milestone`, `card`, `release`, `steps`, `sha`, oraz `worktree` (jw.). Plan zakładek ma `tab` (zakładka kopii będącej właścicielem wiersza) i `copies`; gdy kopie tej samej ścieżki różnią się treścią, wiersz to kopia z powiązanego worktree, a bez niej najnowsza. Plan z `dashboard.plans` ma `readOnly: true` i nie ma `tab` ani `copies`; jego `worktree` wynika z linii `Katalog:`, a gdy ta nic nie mówi, z worktree, które ma katalog przebiegu z linii `Przebieg:` (powód `run`; to zastępcze wiązanie dotyczy wyłącznie planów `readOnly`, plany zakładek wiążą się tylko po `Katalog:` i gałęzi, bo plan zakładki leży w worktree, które i tak go ma). Lista ma najwyżej 600 wierszy (`truncated`), zakładka najwyżej 300 najnowszych planów; odpowiedź jest trzymana do 10 s, dopóki nie zmieni się stamp plików planów (odczyt co 2 s jest tani). `problems[]` to komunikaty o `dashboard.plans` bez wartości (tylko zalogowana sesja; czytelnik bez sesji ich nie dostaje); także błąd walidacji innego klucza `dashboard.*` (nieznany klucz blokuje `serve`), gdy projekt prosi o `dashboard.plans`, jest tu komunikatem „ignored”, nie ciszą. Trasa jest na liście `TLS_DATA_PATHS`: przez TLS wymaga żywej sesji `cert`. Wiązanie `plans[].worktree` w `/api/status` bierze listę z ostatniej budowy (cache), nigdy jej nie buduje w wątku żądania: zimny cache daje wiersze bez `worktree` do czasu, aż odświeżenie w tle (jedno naraz) skończy budowę.

**`GET /api/plan-doc?p=<id>`** (każde gniazdo, które czyta; tylko odczyt): dokument planu z `dashboard.plans` po id z `/api/plans` w kształcie `/api/doc` (`path`, `title`, `status`, `mtime`, `size`, `truncated`, `html`) plus `readOnly: true` i, gdy plan ma `worktree` w stanie `linked` (widoczna zakładka) i linię `Przebieg:` ze wzorca id przebiegu, obiekt `run` z katalogu `.skillsync/runs/<id>` tego worktree: `{id, start, lastReportAt, checkpoints[] (najnowsze 40: time, text), checkpointsTotal, inProgress[], reported[], tests: {failedTotal, runningTotal, sections[]: {step, title, state, counts}}}`. Ścieżka przebiegu pochodzi tylko z korzenia zarejestrowanej zakładki; dowiązanie na drodze (`.skillsync`, `runs`, katalog przebiegu, `checkpoints.md`) to odmowa, id spoza wzorca nie czyta niczego, a teksty przechodzą przez maskowanie sekretów. Czytnik nie podąża za dowiązaniami i nie wychodzi poza zaakceptowany katalog `docs/plans`. Nieznane id, plan zakładki (dla niego jest `/api/doc`) i każda odmowa czytnika to jednakowe 404 `{error, code: "unavailable"}` bez ścieżek. Trasa jest na liście `TLS_DATA_PATHS`.

**Parametr strony `?p=<id>`.** Strona wskazuje plan listą `/api/plans`: `/?p=<id>`. To inny parametr niż `?plan=<ścieżka względna>` (parametr API `/api/status`, bez zmian). `GET /api/status?p=<id>` bez `tab` i `plan` zamienia id na `tab` (worktree planu, gdy `linked`, inaczej zakładka kopii) i `plan` (ścieżka); nieznane id, plan z `dashboard.plans` i plan bez zakładki zostawiają odpowiedź taką, jak bez `p`.

### Model zagrożeń zakładek

Chroniony zasób: zapis zgody (CP, READY, GO) i zmiany statusu planu do konkretnego katalogu i `sha`. Rozważani przeciwnicy: (a) klient, który podaje `tab` innej zakładki niż ta, której dotyczy plik lub `sha`; (b) klient w sieci bez sesji `approver` (zgody są domyślnie lokalne albo przez TLS); (c) stara karta z cudzym adresem; (d) fałszywy lub podmieniony wpis worktree. Obrony: sesja `approver` z CSRF i ścisłym `Origin`, odmowa przed zapisem przy każdej zmianie roli lub sesji, `sha` jako druga warstwa, `Board` i blokada per zakładka, powiązanie zwrotne i `realpath` przy rejestracji i przy zapisie, `tab` tylko jako klucz słownika z walidacją wzorcem, `/api/doc` zamknięte w korzeniu zakładki, wykluczenie worktree (znacznik `.skillsync/no-dashboard` w worktree albo `dashboard.worktrees.exclude` w manifeście głównego katalogu).

Poza modelem, jawnie: człowiek albo agent z dostępem do plików użytkownika (może użyć konta `approver` na tej maszynie; granicą zaufania zgód pozostaje użytkownik: karta nie powinna sama wysyłać CP ani READY); ktoś, kto może dopisać worktree do repozytorium (ma już w nim zapis). Znacznik wykluczenia może usunąć każdy z zapisem w worktree: to wygoda, nie kontrola dostępu.

**Odczyt jest wspólny.** Gniazdo odczytu (także z `--read-bind 0.0.0.0`) udostępnia status, dokumenty, testy, `/api/tabs` i `/api/history` wszystkich zakładek projektu: ścieżki, gałęzie, HEAD i treści planów worktree widzi każdy, kto dziś widzi stronę. Nie ma ustawień per zakładka; ograniczeniem jest wykluczenie worktree. Ustawienia sieciowe (`--read-bind`, `--read-host`, `--approve-host` i pozostałe) są ustawieniami całego serwera.

### Model zagrożeń (dwa gniazda)

- **Widz w sieci bez logowania** widzi wszystko, co pokazuje gniazdo odczytu: plany, specyfikacje, wyniki, checkpointy i raporty
  przebiegów. Maskowanie sekretów (`redact`) jest heurystyczne, nie gwarancją. Gdy przebieg ma wyniki testów (pole `tests`),
  wyniki są na porcie odczytu bez maski, także w sieci.
- Widz **nie robi zgód**: bez sesji `approver` każdy zapis zgody dostaje 401 albo 403. Gniazdo odczytu (`--read-port`) nie ma żadnej trasy zapisu.
- **Ruch jest nieszyfrowany** (HTTP bez TLS). Sesja `approver` nie działa z sieci przez zwykły HTTP: zgoda i logowanie tego konta są tylko lokalnie albo przez TLS (`--allow-remote-approvals` to świadome wyłączenie w zaufanej sieci).
- **Nieufne sieci** (hotel, konferencja, hotspot, sieć gościnna): `dashboard.local_only: true` albo `--read-bind 127.0.0.1`
  (strona zostaje na tej maszynie; zgody przez tunel SSH na port strony).
- `prototype serve` ma własny nasłuch i model zaufania, opisane w [prototypes](prototypes.md); ten model dotyczy tylko `dashboard serve`.

### Kolejność odmów na gnieździe zgód

Każda odmowa kończy żądanie; odpowiedź nie mówi, które warstwy przeszły.

| Krok | Warunek | Odpowiedź |
|---|---|---|
| 1 | `Host` spoza dozwolonych (loopback, literał IP tej maszyny, nazwy z `--read-host`, `--approve-host`, `--public-url`, nazwa maszyny) | 403 z tekstem gniazda, bez treści |
| 2 | trasa inna niż `POST /api/approve`, `POST /api/feedback-approve` i `POST /api/plan-status` | 404 |
| 3 | pochodzenie żądania nie jest lokalne ani TLS (bez `--allow-remote-approvals`) | 403 `consent_context` |
| 4 | brak `X-Status-Board: 1`, `Content-Type` inny niż `application/json`, `Origin` niezgodny z `Host` (tabela niżej) albo `Sec-Fetch-Site` inny niż `same-origin` | 403 `consent_refused` |
| 5 | brak sesji (brak ciasteczka) | 401 `login_required` |
| 6 | ciasteczko, które nie otwiera sesji (wygasła, zakończona, zmiana hasła) | 401 `session_expired` |
| 7 | nagłówek `X-Skillsync-CSRF` inny niż token CSRF sesji (porównanie stałoczasowe) | 403 `consent_refused` |
| 8 | rola `approver` brak u konta (także sesja z linku logowania lub przekazania) | 403 `forbidden_role` |
| 9 | konto musi zmienić hasło | 403 `password_change_required` |
| 10 | zgody wyłączone (`--no-approvals`) | 403 `approvals_disabled` |
| 11 | długość ciała 1–4096, ciało tak długie, jak zapowiada `Content-Length` (urwane połączenie = 400 `badLength`), obiekt JSON; przy wielu zakładkach `tab` w ciele; `tab` nieznany / z nagrobkiem | 400 `badLength` / `badRequest`, 404 `unknownTab`, 410 `tabGone` (`{error, code, reason}`) |
| 12 | CP/READY: `branch`, `target`, `mode` i `base` (`delivery.base`) w ciele (wszystkie wymagane, `null` dozwolone) | 400 `badRequest`; różne od pokazanych = 409 `delivery_changed` |
| 12a | „GO implement” (`kind: plan`): plan `draft` łamie regułę formatu F1–F6 (`skillsync plan check`), sprawdzane przed linią zamiaru i jeszcze raz, pod blokadą, na bajtach zapisywanych | 409 `plan_format`: `error` ma PEŁNĄ listę naruszeń w języku projektu (bez cięcia), `violations` to `[{rule, line, message}]`; plik i ślad zgody bez zmian, a w zwykłym przypadku (plan zepsuty przy pierwszej kontroli) także linia zamiaru |
| 13 | zapis: linia zamiaru w audycie (`consent_intent` w `run/audit.jsonl`), potem ponowne sprawdzenie sesji i zakładki; to samo sprawdzenie powtarza pisarz pod blokadą pliku, tuż przed zapisem | 503 `audit_unavailable` (zgoda nie zapisana); zmiana sesji = 401/403, zakładki = 409 `tabChanged` |
| 14 | zapis: `planState` inny niż status planu w chwili zapisu; `sha` inne niż oferta; zakładka zmieniona (R2/R3) | 409 `plan_state_changed`, 409 (sha), 409 `tabChanged` |

Ciało jest czytane z limitem czasu (408 `body_timeout`); każda zgoda w audycie; odmowy też, powtarzane składane i ograniczane (`suppressed`) (`consent_refused`), a odpowiedź nie mówi,
które kroki przeszły, ani czy konto istnieje. Porównanie `Origin` i `Host` jest ścisłe, zob. tabelę niżej.

**Origin na gnieździe strony i zgód** (ścisły: schemat, nazwa i port, bez rozróżniania wielkości liter; zgoda wymaga nagłówka, bo pochodzi z przeglądarki na tej samej stronie):

| Przypadek | Wynik |
|---|---|
| brak nagłówka `Origin` | 403 `consent_refused` |
| dokładnie `http://<wartość Host>` (np. `http://127.0.0.1:5140`), a przez TLS `https://<wartość Host>` | dalej |
| `null`, pusty, `file://`, a przez TLS `http://…` | 403 |
| bez portu, gdy `Host` ma port (`http://127.0.0.1` przy `127.0.0.1:5140`) | 403 |
| inny port lub inna nazwa, ścieżka, ukośnik na końcu, dane logowania, dwa nagłówki `Origin` | 403 |

**Nagłówki pośrednika** (lista zamknięta; liczy się sama obecność, także pusta wartość i duplikat): `Forwarded`,
`Forwarded-For`, `X-Forwarded-For`, `X-Forwarded-Host`, `X-Forwarded-Proto`, `X-Forwarded-Port`, `X-Forwarded-Server`,
`X-Forwarded-Scheme`, `X-Forwarded-Prefix`, `X-Original-Forwarded-For`, `X-Original-Host`, `X-Real-IP`, `X-Client-IP`,
`X-Cluster-Client-IP`, `True-Client-IP`, `CF-Connecting-IP`, `Fastly-Client-IP`, `X-Envoy-External-Address`, `Via`. To
heurystyka: pośrednik może nie dodać żadnego z nich, więc barierą są sesja `approver`, token CSRF i ścisłe `Origin`, nie ta lista.
Żądanie z takim nagłówkiem nie jest „lokalne”, więc nie dostaje zgody bez TLS (krok 3): zgodę przez odwrotny proxy z TLS daje `--trust-proxy` z listą `--proxy-address`. Adres w `via.peer` to zawsze adres połączenia, nigdy wartość nagłówka (za proxy: adres proxy).

### Zgody i sesje

Zgody nie mają tokenu. Zgodę wyraża zalogowana sesja konta z rolą `approver` (konto zakładane jest przez `skillsync prototype user add|roles`, zob. [upgrading](upgrading.md)) albo sesja [tożsamości właściciela](#tożsamość-właściciela). Poniższe punkty o kontach, hasłach i magazynie sesji dotyczą sesji kont.

- **Role kont:** `commenter`, `acceptor`, `developer`, `expert` i `approver` (pole `roles` w `users.json`). Opcjonalne pole `account` to pseudonim konta (unikalny, `[a-z0-9._-]`, do 40 znaków). Sesja z linku logowania (`login-link`) albo przekazania nigdy nie niesie `approver`, `acceptor` ani `developer`.
- **Trasy sesji** (na Kokpicie i na gniazdach z sesją): `GET /_login` (formularz; parametr `next` akceptuje tylko lokalną ścieżkę zaczynającą się od jednego `/`), `GET /_login/link?t=…` (tylko gdy serwer ma przygotowany link logowania), `GET /_api/v1/session`, `POST /_api/v1/login`, `POST /_api/v1/logout`, `POST /_api/v1/password`, `POST /_api/v1/handoff`.
- **Ciasteczko sesji:** `[__Host-]skillsync_<page|proto>_<identyfikator serwera>`, `HttpOnly`, `SameSite=Strict`, `Path=/`; prefiks `__Host-` przy `Secure` (za TLS). Stare ciasteczka nie są czytane: każdy loguje się ponownie.
- **Czas sesji:** sesja Kokpitu (`dashboard serve`) nie wygasa z czasu ani z bezczynności, także sesja `approver`; jest plikiem w `<katalog pliku kont>/sessions/`, przeżywa restart i działa na każdym serwerze i porcie strony projektu. Kończą ją wylogowanie, zmiana hasła, usunięcie konta i `skillsync prototype user logout`; najwyżej 50 sesji na konto. Limity bezczynności (zwykła sesja: 12 h bez aktywności, najwyżej 7 dni; `approver`: 2 h bez zapisu, zapis z poprawnym CSRF odnawia, z wyjątkiem wydania kodu przekazania `POST /_api/v1/handoff`, najwyżej 12 h) dotyczą sesji w pamięci: `prototype serve` i `dashboard serve --single-origin`. Zmiana hasła kończy wszystkie sesje konta.
- **Hasła:** co najmniej 1 znak, także dla konta z `approver` (puste hasło jest odrzucane; te same reguły w CLI i na stronie). Hasło `approver` ustawia się w terminalu (`--password-prompt`). Ryzyko przyjęte przez właściciela: `docs/security.md`, „Trwałe sesje Kokpitu”.
- **Limity i odmowy logowania:** licznik per konto i źródło zwraca 429 z `Retry-After`; równoległe sprawdzenia haseł są ograniczone (ponad limit: 503 `busy` z `Retry-After`); po kolejnych nieudanych logowaniach na konto `approver` pojawia się alarm.
- **Logowanie przez zwykły HTTP z sieci:** tylko `commenter` i `expert` (z `--allow-plain-login`); konto z `approver` nigdy.
- **`approver` poza originem Kokpitu** (`prototype serve`, `--single-origin`): konto loguje się, ale sesja nie ma roli `approver` (`user.roles` bez niej; samo `approver` daje `commenter`), a `server` nie ma `alerts` i ma `passwordChange: false`. Konto z hasłem do zmiany dostaje po poprawnym haśle 403 `approver_login_elsewhere` z `passwordChangeRequired: true`. `server.passwordSignIn` nie jest `true` na `--single-origin`. Odpowiedź `POST /_api/v1/login` ma pole `server` o treści jak w `GET /_api/v1/session`. Wpis audytu `login` ma `origin` (`page` albo `proto`). Ryzyko: [security](security.md#hasło-approver-na-originie-makiet-przyjęte-ryzyko).
- **Przekazanie sesji** (`/_handoff`): z origin strony do origin prototypów. `POST /_api/v1/handoff` wydaje jednorazowy kod tylko zalogowanej sesji, związany z nonce ciasteczkiem origin prototypów (`/_handoff/begin`, limit 20 na źródło na minutę, 429 powyżej). Wydanie kodu nie przedłuża bezczynności sesji `approver`.
- **Audyt:** `.skillsync/prototype/run/audit.jsonl` (JSON Lines, bez haseł, kodów i ciał żądań). Zgoda to dwie linie z tymi samymi polami `at`, `account`, `source`, `route`, `tab`, `session` (8 znaków skrótu sesji) oraz `word`, `path`, `sha` itd.: `event: "consent_intent"` tuż przed zapisem (gdy nie da się jej dopisać, zgoda nie powstaje) i `event: "consent"` dopiero po zapisie, który się udał (przy akceptacji całego projektu po jednej na zapisany prototyp). Sama linia `consent_intent` bez `consent` oznacza zamiar, po którym nic nie zapisano, albo (rzadko) zapis, po którym nie udało się dopisać drugiej linii. Odmowa: `event: "consent_refused"` z `code`, `http`, `route`, `tab`; odmowy tego samego rodzaju z tego samego źródła w ciągu sekundy są składane w pole `suppressed` następnej linii.
- **`approvals.jsonl`:** wpis zgody z serwera dostaje `by` (konto; dla właściciela `id:owner`), `role` (`approver`), `session` (skrót sesji), `via` (`{port, host, peer}`), `worktree` (serwer projektu) i, tylko dla sesji tożsamości, `identity` (`owner`). Wpis sesji hasłowej albo z linku nie ma pola `identity`; dostają je zgody zapisywane przez `record_approval` (nie zgody feedbacku ani zmiany statusu planu), a inna wartość to `BLOCKED`.
- **Pola anonimowe `approvals` w `/api/status`:** bez sesji `approver` (także bez logowania) `last` i `actions[].given` zawierają tylko `word`, `at`, `sha`, `source`, `target` i `planState`. Pola `by`, `role`, `session`, `via`, `worktree` i `identity` są tylko dla sesji `approver`.
- **Odpowiedź `/healthz`:** `{ok, version, serverId}`; bez `tokenId`.

### Strona i renderer: sesja i zgody

Strona (`assets/app.js` + `assets/dashboard-render.js`) zatwierdza wyłącznie sesją originu strony. Czyta ją z `GET /_api/v1/session` (start, co 30 s przy widocznej karcie, powrót do karty, ponowne połączenie strumienia i po odmowie), token CSRF trzyma tylko w pamięci, loguje przez `/_login?next=<bieżący adres>`, wylogowuje i zmienia hasło przez `/_api/v1/logout|password`. Przy starcie usuwa z `localStorage` klucze `dashboard:approveToken*` i `status-board:approveToken*`, a fragment `#zgoda=` usuwa z paska adresu. `server` w odpowiedzi sesji na originie strony ma dla zalogowanego dodatkowo `passwordMin` (minimalna długość nowego hasła **konta**, także gdy sesja nie pokazuje roli `approver`) i `passwordSignIn` (`true`: konto ma rolę `approver`, a ta sesja, np. z linku logowania, nie zatwierdza i trzeba zalogować się hasłem); bez sesji tych pól nie ma. `server.alerts` (tylko dla sesji z efektywną rolą `approver`): lista `{at, account, failures}`, serie nieudanych logowań na konta z rolą `approver` od startu serwera (najwyżej 20; seria to co trzecia porażka konta w oknie 15 minut, `account` to pseudonim, `failures` liczba porażek w oknie). `server.passwordChange: false` (pole obecne tylko wtedy, dla zalogowanego) mówi, że ten serwer nie przyjmie nowego hasła konta: konto `approver` poza originem strony albo origin prototypów obok strony; `POST /_api/v1/password` odpowiada wtedy 403 `approver_login_elsewhere` albo `login_on_page`.

Żądania zapisu strony mają nagłówki `Content-Type: application/json`, `X-Status-Board: 1` i `X-Skillsync-CSRF`; `Origin`, `Sec-Fetch-Site` i ciasteczko dodaje przeglądarka. `POST /api/approve`: `{kind, path, sha, plan, branch, target, mode, base[, planState][, tab]}`; `tab` strona wysyła na serwerze z więcej niż jedną zakładką; zgody z zakładki, która zniknęła spod strony, strona nie wysyła wcale. `POST /api/plan-status`: `{tab, path, sha, action}`.

Kontrakt renderera (dodatki; wszystkie opcjonalne, host bez nich, np. webview, zachowuje się jak dotąd: dwa kliknięcia i brak nagłówka konta):

- `deps.session()` zwraca `null` (host bez sesji) albo `{state: "loading"|"anonymous"|"user", name, roles, approver, mustChange, loginAllowed, expired, legacy, tab, passwordMin, passwordSignIn[, passwordChange][, alerts][, login]}`. `passwordChange: false` (z `server.passwordChange`): bez „Zmień hasło” i bez okna hasła. `alerts` (z `server.alerts`): dla konta z `approver` renderer rysuje w pasku sesji ostrzeżenie o ostatniej serii każdego konta; host bez tego pola rysuje stronę jak dotąd. Anonim i `loading` nie widzą przycisków zgód (zostają tylko „zgoda dana”); konto bez roli `approver` albo ze zmianą hasła do wykonania widzi je nieaktywne z powodem. `deps.hasApproveToken` i pole `approvals.tokenRequired` nie są czytane.
- `actions.login()`, `actions.logout()` → `{ok}`, `actions.changePassword({current, next})` → `{ok, code}`: nagłówek konta, pasek logowania i okno zmiany hasła (minimum z `passwordMin`).
- `actions.approve({kind, sha, path, word, planState, branch, target, mode, base})` → `{ok, word, text[, code]}`; dla kodów `login_required`, `session_expired`, `forbidden_role`, `password_change_required`, `consent_refused`, `delivery_changed` i `tabChanged` renderer pokazuje własny tekst katalogu. Dla `plan_format` i pozostałych kodów bez klucza w katalogu renderer pokazuje `text` (`error` serwera) bez zmian.
- Z sesją zgoda idzie przez okno potwierdzenia bez hasła (słowo, dokument, zakładka i ścieżka względna worktree, 7 znaków sha, gałąź, cel, tryb; dla `READY` cel to baza PR (`delivery.base`), a gałąź jest opisana jako robocza; fokus na „Anuluj”). Wysyłane jest dokładnie to, co okno pokazało. Okno zamyka się bez wysłania, gdy zmieni się `sha`, `path`, `planState`, `branch`, `target`, `mode`, `base` albo konto traci prawo zatwierdzania; zmiana zakładki niszczy je razem z rendererem, a `board.closeDialogs()` woła host, gdy chowa stronę (widok Historia).
- **Okna decyzji** (zgoda, zmiana hasła, zgoda feedbacku, akcja na prototypie, potwierdzenie w Historii) to `<dialog>` otwierany `showModal()` (górna warstwa przeglądarki: nic z treści strony nie przykryje ich przycisków). `cancel` (Escape) i zamknięcie wymuszone przez przeglądarkę anulują okno; w trakcie zapisu okno zostaje. Host albo DOM bez `showModal` dostaje dotychczasową warstwę nad stroną (`role="dialog"` / `alertdialog`). `createArchiveView` rysuje potwierdzenie jako okno, więc host, który chowa Historię, podaje model bez `confirm`.
- `board.sessionChanged()` po zmianie sesji. `createArchiveView`: `deps.onLogin`, a `why` wiersza to `login`, `role`, `password` albo `viewer`.
- Host z sesją widzi obok plakietki trybu dostarczania, którą zgodą oddaje się pracę (`CP` w `direct`, `READY` w `pr`). Przy `singleOrigin: true` pasek pod nagłówkiem mówi, że zgody ze strony są wyłączone i dlaczego, a przycisk zgody, jeśli status go oferuje, jest nieaktywny.

### Tożsamość właściciela

**Źródła sesji.** Sesja strony powstaje z hasła (`password`), linku logowania (`link`), przekazania (`handoff`) albo tożsamości (`owner`: przeglądarka sparowana przez `skillsync identity pair`). `session.mode` w `/api/status` przyjmuje te cztery wartości. Sesja `owner` ma konto syntetyczne `id:owner` z rolami `developer` i `approver`, bez hasła (`server.passwordChange: false`, `passwordSignIn: false`; `POST /_api/v1/password` = 403 `password_change_unavailable`). Sesja konta w tej samej przeglądarce ma pierwszeństwo.

**Trasy** (tylko gniazdo strony; nigdy gniazdo odczytu ani origin prototypów). Odmowa ma postać `{error, code}` i zamyka połączenie; kolejność: `--trust-proxy` (404 `not_found`), `--single-origin` (403 `identity_single_origin`), gniazdo bez tożsamości (404 `not_found`), `Host` inny niż `skillsync.localhost:<port gniazda>` (403 `identity_host`), kontekst inny niż lokalny (403 `identity_context`).

| Trasa | Żądanie | Odpowiedź i odmowy |
|---|---|---|
| `GET /_identity/pair` | token we fragmencie `#t=` (nie trafia do serwera) | strona parowania |
| `POST /_identity/pair` | `{token}`, nagłówki `Origin` = `Host`, `Sec-Fetch-Site: same-origin`, `X-Status-Board: 1`, JSON, ciało do 512 B | 200 `{paired, pairing, message}` + ciasteczko `skillsync_owner`; 403 `identity_request` albo `pair_refused` (każdy zły token), 429 `pair_limited` (5 błędnych w 10 minut), 400, 409 `too_many_pairings`, 503 `identity_ipv6` albo `identity_store` |
| `POST /_identity/session` | te same nagłówki, poświadczenie w ciasteczku; `{}` (strona sama) albo `{"resume": true}` (kliknięcie) | 200 `{user, csrf, server}` (jak logowanie) + ciasteczko `skillsync_id_<serverId>`; żywa sesja tego parowania jest odnawiana; 401 `identity_unpaired`, `identity_cookie_duplicate`, `identity_logged_out`; 503 `identity_ipv6`, `identity_store` |

**Czas i koniec sesji:** 15 minut od utworzenia albo odnowienia, najwyżej 12 godzin, najwyżej 32 sesje na proces; obiekty w pamięci, pliki w `<katalog tożsamości>/sessions/`. Kończą ją wylogowanie, logowanie hasłem albo linkiem w tej przeglądarce, `identity unpair` (z dowolnego procesu, od następnego żądania) i restart serwera (strona tworzy nową z poświadczenia). Wylogowanie (z sesji tożsamości albo konta) ustawia ciasteczko `skillsync_id_out` (bez portu i serwera; wartość to MAC kluczem magazynu, więc podrobione nic nie blokuje): dopóki jest, żaden Kokpit nie honoruje sesji tożsamości w tej przeglądarce, a `resume` je usuwa.

**Przekazanie na origin prototypów** działa jak dla sesji konta: sesja potomna (`skillsync_idh_<serverId>`) nie ma `approver` ani `developer`, żyje najwyżej 12 godzin i tylko dopóki żyje sesja strony, z której pochodzi; dzienniki prototypów zapisują `id:owner`. Akcje na prototypach z Kokpitu sesja właściciela wykonuje jak `developer`.

**`GET /_api/v1/session`:** obiekt `server.identity` istnieje tylko tam, gdzie sesja tożsamości byłaby możliwa (serwer trzyma `[::1]`, gniazdo strony, kontekst lokalny): `{paired, here, url, loggedOut}` (`here`: ten adres jest adresem tożsamości; `url`: ten adres), a dla sesji właściciela także `owner: true`, `pairings`, `sessions` i `lastUsed`. Ciasteczko `skillsync_owner` nie jest tu wysyłane (`Path=/_identity/`).

**Adres kanoniczny i `Host`.** Nazwa `skillsync.localhost` (dokładnie ta, bez innych `*.localhost`) jest zawsze na liście `Host` Kokpitu i liczy się jako loopback, także bez parowania; origin prototypów nie może być `http://skillsync.localhost:<port strony>`. Na sparowanym komputerze linia startu i `dashboard url` podają ją, gdy serwer trzyma `[::1]` (nigdy dla gniazda odczytu).

**Renderer** (dodatki opcjonalne): `deps.session()` dostaje `owner` (sesja właściciela) i `identity` (`server.identity`), `actions.resumeOwner()` → `{ok}` to przycisk „Zaloguj jako właściciel”, `deps.safari: true` pokazuje niezalogowanemu notę, że Safari zostaje przy haśle (renderer sam nie czyta `navigator`).

### Tożsamość zespołu (certyfikat klienta)

Gniazdo TLS `dashboard serve` (klucze `dashboard.identity.tls`, [cli](cli.md#dashboard-serve-nasłuch-tls-zespołu), wdrożenie: [team-identity](team-identity.md)). Kontekst żądania to `cert`; `session.mode` w `/api/status` i `GET /_api/v1/session` przyjmuje na nim wartość `cert`, konto ma postać `id:<konto albo nazwa z rejestru>`, role pochodzą z rejestru (brak ról = czytelnik bez prawa zgody).

**Ścieżki na gnieździe TLS** (stała `TLS_ALLOWED_PATHS`; inne to 404 `tls_path_off`, także z ważną sesją):

| Grupa | Ścieżki | Bramka |
|---|---|---|
| otwarte (`TLS_OPEN_PATHS`) | `/healthz`, `/`, `/index.html`, `/assets/*`, `/api/descriptions`, `POST /_identity/cert-session`, `/_api/v1/session`, `/_api/v1/logout` | bez sesji; powłoka i opisy nie niosą danych projektu |
| zgody | `/api/approve`, `/api/feedback-approve`, `/api/plan-status` | bramka zgód: sesja `cert`, rola `approver`, CSRF, `Origin` = `Host` |
| odczyty (`TLS_DATA_PATHS`) | `/api/status`, `/api/tabs`, `/api/history`, `/api/doc`, `/api/tests` | żywa sesja `cert` w TYM żądaniu; odcisk połączenia = odcisk sesji = wpis zatwierdzonego rejestru |

`GET /healthz` zwraca `{"ok": true, "scheme": "https"}`: bez wersji (licznik zmian projektu) i bez id serwera. Odpowiedzi mają `Cache-Control: no-store`, `Referrer-Policy: no-referrer`, `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Cross-Origin-Resource-Policy: same-origin` i `Vary: Cookie`; `/api/status` nie podaje na tym gnieździe adresu prototypów ani ramki.

**`POST /_identity/cert-session`** (ciało `{}` albo puste, nagłówki jak `POST /_identity/session`: `Origin` = `Host`, `Sec-Fetch-Site: same-origin`, `X-Status-Board: 1`): odcisk SHA-256 certyfikatu połączenia musi być w zatwierdzonym rejestrze. Odpowiedź 200 `{user, csrf, server}` (jak logowanie) i ciasteczko `__Host-skillsync_id_<serverId>` (`Secure`, `HttpOnly`, `SameSite=Strict`, `Path=/`); żywa sesja tego samego certyfikatu jest odnawiana, inna sesja tej przeglądarki jest zastępowana. Odmowy mają postać `{error, code}`:

| Status | `code` | Znaczenie |
|---|---|---|
| 401 | `cert_required` | połączenie bez certyfikatu klienta (także odczyt danych bez certyfikatu) |
| 401 | `not_a_member` | odczyt z certyfikatem spoza zatwierdzonego rejestru (sesja takiego odcisku kończy się) |
| 403 | `not_a_member` | `cert-session` z certyfikatem spoza rejestru (liczy się do limitu prób) |
| 401 | `cert_session_required` | członek bez sesji `cert` (strona woła `cert-session` i ponawia raz) |
| 403 | `registry_unavailable` | rejestr nieczytelny, niezatwierdzony (brudny, bez gita, brak albo dwie warstwy `org`) albo tożsamość zespołu wyłączona; nie kasuje sesji |
| 403 | `identity_request` | złe nagłówki żądania |
| 429 | `cert_limited` | zbyt wiele nieudanych prób: 5 na odcisk w oknie, 30 na adres (liczone tylko dla certyfikatów spoza rejestru) |
| 404 | `not_found` | gniazdo bez sesji, `--single-origin`, `--trust-proxy` albo inna trasa `/_identity/*` |
| 503 | `identity_store` | magazyn sesji niedostępny |

Zdarzenia audytu (`identity/audit.jsonl`): `identity_cert_session` (imię i 12 znaków odcisku) i `identity_cert_refused`; `approvals.jsonl` ma `by` = `id:<konto>` bez odcisku. Jeden certyfikat trzyma najwyżej 4 sesje, wspólny sufit sesji `cert` to 256.

### Zakładka „Prototypy”

Zakładka (`tab-prototypes`, `view-prototypes`, licznik `pCount`) powstaje, gdy `prototypes[]` nie jest puste, dla każdego hosta i bez logowania; klawisz `P` ją otwiera (bez prototypów `P` otwiera „Postęp”). Zastępuje odnośnik „Prototyp · N/M” obok zakładek. Wiersz: slug, tytuł, iteracja, ekrany zaakceptowane i nieaktualne, znacznik zapisu, otwarte wątki, komentarze po akceptacji, bramka planu (`gate`; przy `writing` „czeka na koniec zapisu”) i „Otwórz” (nowa karta z `rel="noopener noreferrer"`).

Dodatki opcjonalne (host bez nich ma samą listę z odnośnikami):

| Dodatek | Działanie |
|---|---|
| `deps.prototypeFrame: true` | przy `prototype.frame: true` przycisk „Pokaż w zakładce”: `iframe` z `sandbox="allow-scripts allow-same-origin allow-forms"` i `referrerpolicy="no-referrer"`. Dopóki ramka jest na ekranie, przyciski i okno zgód nie są rysowane; zmiana zakładki, widok akceptacji i `board.closeDialogs()` usuwają ramkę. Strona nie słucha `postMessage` |
| `deps.session()` | anonim: zachęta do logowania; zalogowany: „Zaloguj w prototypach” (odnośnik otwiera w nowej karcie `<prototype.url>/_handoff/begin`, nigdy w ramce; kończy się w galerii originu prototypów, sesja bez `approver`, `acceptor`, `developer`) |
| `actions.loadPrototype({slug})` → `{ok, data}` albo `{ok: false, code, text}` | `slug: null` = lista wersji projektu; strona woła `GET /api/prototypes[/<slug>]` |
| `actions.prototypeAction({slug, action, body})` → `{ok, code, text}` | `action`: `accept`, `unaccept`, `restore`, `resolve`, `delete`, `project/accept`; z sesją daje „Akceptacje i wątki” (widok bez ramki) i, dla `acceptor` i `developer`, akceptację projektu. Każda akcja ma okno potwierdzenia (bez hasła) z wartościami widoku; wysyłane są dokładnie te hashe i wersja, które widok pokazał, nigdy wartości z `/api/status`. Po odpowiedzi widok jest czytany od nowa |

Przycisk akceptacji projektu nie jest rysowany obok otwartej ramki, a okno zmiany hasła ją zamyka. Zmiana konta albo ról (`deps.session().login` i `roles`) zamyka widok i okno akcji. Zamknięte okno akcji oddaje fokus przyciskowi, który je otworzył (gdy go już nie ma, „Wróć do listy”), a odświeżenie statusu zostawia fokus na przycisku listy, który go miał. `title` w `prototypes[]` dla anonima przechodzi filtr adresów i ścieżek przed przycięciem.

Akcje i widok są niedostępne przy `singleOrigin`, `prototype.served: false`, `approvals.viewer: true`, sesji ze zmianą hasła do wykonania i bez sesji.

### Akcje na prototypach

**Widoki przed akcją** (to samo gniazdo): `GET /api/prototypes[?tab=]` → `{schema: 1, prototypes: [{slug, title, iteration, screens, problems, open, awaiting, version, format, writing[, error]}]}`; `GET /api/prototypes/<slug>[?tab=]` → `{schema: 1, slug, title, format, version, iteration, writing, sourceWrites, can: {accept, restore, project}, screens: [{id, title, hash, state, acceptedBy, acceptedVia, acceptedAt, canUnaccept}], problems: [{screen, problem}], iterations: [N], threads: [{id, screen, status, author, at, text, messages, canResolve, canDelete}], threadsMore}` (`state`: `accepted`, `stale`, `pending`; wątki: niezałatwione pierwsze, do 100; autorzy jako pseudonimy; `title` ekranu = pierwszy nagłówek `h1`–`h3` sekcji; `acceptedBy` = pseudonim autora akceptacji: dla `via: cli` i `via: chat` jest to osoba z `who`, nie „agent” z `by`, bez dopisku źródła; `acceptedVia` = `ui`, `cli`, `chat` albo `null` (brak akceptacji lub nieznane `via`); przy `chat` renderer pisze tekst `ui.proto.acceptedByChat`, „akceptacja: {who} (czat)” / „accepted by: {who} (chat)”, w innych przypadkach `ui.proto.acceptedBy`). Tylko dla zalogowanej sesji: 401 `login_required` i `session_expired`, 403 `password_change_required`, 404 `unknownTab` i `not_found`, 409 `prototypes_not_served`; gniazdo odczytu daje 404. Odczyt niczego nie zapisuje i nie jest zgodą: flagi `can*` są podpowiedzią, o prawie decyduje bramka akcji.

Kokpit przyjmuje akcje na prototypach na gnieździe z sesją: `POST /api/prototypes/<slug>/accept|unaccept|restore|resolve|delete` i `POST /api/project/accept`. Gniazdo odczytu ich nie ma, a origin prototypów ich nie przyjmuje.

- **Bramka** jest ta sama co dla zgód (pochodzenie, nagłówki i `Origin`, sesja, CSRF, hasło do zmiany, `--no-approvals` i `--single-origin`), ale zamiast roli `approver` decyduje macierz ról silnika: `developer` robi wszystkie akcje; `acceptor` akceptuje (ekran i projekt), przywraca i cofa tylko własną akceptację; `resolve` własnego wątku może każde konto; `resolve` cudzego wątku i `delete` tylko `developer`. Sesja z linku logowania rozwiązuje tylko własne wątki; sesja przekazana na origin prototypów nie wykonuje akcji.
- **Ciało** (obok `tab`): `accept` `{cid, screens: {sN: hash}, version}`, `unaccept` `{cid, screens: [sN]}`, `restore` `{cid, screen, from, reason, version}`, `resolve` i `delete` `{cid, threadId}`, `project/accept` `{cid, versions: {slug: version}}`. Autora nie podaje się w ciele: operację zapisuje konto sesji.
- **Odpowiedź:** 200 `{ok: true, …}`; odmowa `{error, code}`, przy części kodów z polami `slug`, `since`, `expiresAt`, `writing`, `stale`, `accepted`, `pending` albo `recovery`. Przykładowe kody: 403 `forbidden_role` i `approvals_disabled`, 404 `unknownTab` i `not_found`, 409 `stale_view`, `cid_conflict`, `writing_in_progress`, `tabChanged` i `prototypes_not_served` (zakładka ma inny katalog prototypów niż ten, który pokazuje origin prototypów), 400 dla złego ciała, 503 `audit_unavailable`. Powtórzone `cid` tej samej operacji nie zapisuje drugi raz; `cid` innej operacji to `cid_conflict`.
- **Zapis i audyt:** tuż przed każdym zapisem, pod blokadą prototypu, serwer sprawdza sesję i zakładkę i dopisuje linię do `run/audit.jsonl` ze słowem `prototype-<akcja>` (`prototype-project-accept` po jednej na prototyp). Bez linii audytu nic nie jest zapisywane. `restore` wymaga katalogu roboczego gita.

**Reguła `Host` w trybie dwóch gniazd.** Oba gniazda akceptują `localhost`, `127.0.0.1`, `::1` (bez portu, bez rozróżniania
wielkości liter), nazwy z `--approve-host` oraz literały IP interfejsów tej maszyny. Literał IP jest sprawdzany przy każdym
żądaniu próbą `bind` gniazda UDP na tym adresie (udaje się dla adresu własnego interfejsu, ale też dla multicastu i
broadcastu, więc te są odrzucane wprost: multicast, adresy zarezerwowane, `0.0.0.0`, `::`, `255.255.255.255` i każdy adres
IPv4 kończący się na `.255`, bo maska nie jest znana, chyba że to adres wyliczony z nazwy maszyny lub trasy, np. `10.0.1.255` w sieci
/23; jeśli prawdziwy adres maszyny na `.255` mimo to dostaje 403, wpisz go w `--approve-host <IP>`). Nazwa maszyny jest rozwiązywana w tle z limitem 2 s (jedno rozwiązanie naraz, wynik zapamiętany na 60 s, brak odpowiedzi w limicie na 15 s, przy czym wcześniejsza dobra odpowiedź obsługuje wolny resolver najwyżej 5 minut od ostatniego UDANEGO rozwiązania, potem zbiór jest pusty): gdy resolver nie zdąży, adres `.255` niewyliczony inną drogą (trasa) jest ODRZUCANY (fail closed), a start i zamykanie serwera nie czekają na resolver; gdzie `bind` nic nie dowodzi (Linux z `ip_nonlocal_bind`), liczą się
tylko adresy wyliczone z nazwy maszyny i trasy. Nagłówek `Host` nie jest barierą dostępu przy nasłuchu w sieci: klient spoza
przeglądarki ustawia go dowolnie, a zgody chroni sesja `approver` z tokenem CSRF i ścisłym `Origin`. Strona na gnieździe strony jest dostępna pod adresem IP maszyny (`http://<IP maszyny>:5140/`) bez wpisywania go w `--approve-host`, ale zgoda z sieci wymaga TLS.
Gniazdo odczytu dodatkowo przyjmuje nazwy z `--read-host` oraz własną nazwę maszyny: `socket.gethostname()` (małymi literami),
jej krótką formę i `<krótka>.local`. To dopasowanie tekstowe, bez DNS, bez rozróżniania wielkości liter, i tylko dla odczytu (gniazdo zgód go nie ma). Pusta nazwa
i nazwy podobne do `localhost` są odrzucane. Ograniczenie: pełna nazwa z innym sufiksem (np. `laptop.lan`, gdy maszyna zna się
jako `laptop`) nie jest jej częścią i dostaje 403; wtedy dodaj ją w `--read-host`. Nazwa maszyny jest w komunikacie startowym.
Uzasadnienie wobec DNS rebinding: nazwa, którą maszyna sama sobie nadała, nie jest domeną atakującego, a odczyt i tak nie
ma trasy zgód. Nazwa spoza listy dostaje 403, więc DNS rebinding nie działa.
Granica zaufania: nazwa maszyny jest rozwiązywana lokalnie (`/etc/hosts`, DNS), więc kto kontroluje to rozwiązywanie, decyduje, które adresy `.255` uchodzą za lokalne. To nie osłabia ochrony, bo przy zgodzie barierą są sesja `approver`, CSRF i `Origin`, a nie `Host`; wynik rozwiązania nazwy służy do oceny nagłówka `Host` i do podpowiedzi adresów na konsoli, i nie wolno go użyć jako dowodu do niczego innego.

**Plik stanu i `dashboard url`.** Po nieudanym zapisie plików stanu (np. odmowa `os.replace` na Windows po wyczerpaniu ponowień) serwer ponawia zapis przy kolejnych odświeżeniach listy zakładek, ale nie częściej niż co 30 s (`RESYNC_BACKOFF_S`); udany zapis zeruje odliczanie. Każde gniazdo ma własny plik stanu (po numerze portu), z polami `role` (`page`, a w trybie dwóch gniazd `read` albo
`approve`), `peer` (port drugiego gniazda) i `bind` (rzeczywisty adres nasłuchu gniazda, z którego `dashboard url --lan` liczy
adresy dla innych urządzeń); brak `role` oznacza tryb `--port`. Plik nie zawiera żadnego tokenu. Rekord
gniazda bez zgód ma `approvals: false`. Na komputerze z włączoną tożsamością właściciela plik ma też `identityIpv6` (`true`: serwer trzyma `[::1]` na portach wszystkich gniazd; `false`: nie dał rady); brak pola = tożsamość nie dotyczy tego startu. Plik jest `schema: 2` i dodaje: `kind` (`project` albo `standalone`), `serverId` (to samo, co zwraca `/healthz`), `prototypePort` (port drugiego gniazda, czyli originu prototypów; brak przy `--single-origin`), `commonDir` (wspólny katalog gita, gdy katalog jest w projekcie git), `tabs[]` (`{id, path[, current]}`; `current: true` ma zakładka katalogu uruchomienia) i `terminal` (`TMUX`, `TERM_SESSION_ID` procesu serwera, do komunikatu, gdzie serwer działa). Nazwa pliku (skrót katalogu `root` i port) pozostaje; w projekcie git `root` to główny katalog (gdy istnieje), niezależnie od katalogu, który serwer uruchomił, więc plik jest jeden na projekt i port. `tabs[]` odświeża serwer atomowo przy każdej zmianie listy zakładek. `dashboard url` i dopisanie czytają pliki schema 1 i 2; serwer projektu znajdują wyszukiwaniem po `commonDir` we wszystkich plikach (tylko schema 2, `kind: project`), nie po nazwie pliku, a serwer schema 1 nigdy nie jest celem dopisania. Zachowanie `dashboard url` (bez `--port`: tylko serwer `project`; `--port N`: dowolny; `--all-tabs`) opisuje [cli.md](cli.md). `dashboard url <projekt>` (bez `--port`) wybiera rekord zgód; `ambiguous_server` dotyczy tylko kilku serwerów zgód (różnych `serverId`),
więc dwa gniazda jednego procesu nie kolidują. `dashboard url <projekt> --read` wypisuje adres odczytu bez fragmentu, do
przekazania osobie z zewnątrz; bez gniazda odczytu = `server_not_running`. `dashboard url <projekt> --lan` wypisuje adresy
odczytu dla innych urządzeń, jeden na linię (`http://<IP>:<port>/`); w `--json` pole `lanUrls`. Gdy gniazdo odczytu słucha
tylko na loopbacku, BLOCKED `read_not_exposed` (exit 2). `--json` zwraca `{schema, status, url, port, pid}`;
dla gniazda zgód dodaje `role: "approve"` i `readUrl` (adres odczytu, gdy znany), a dla `--read` zwraca `role`.

**Ślad zgody (`via`).** Zgoda z gniazda zgód trybu dwóch gniazd dopisuje do wpisu `approvals.jsonl` pole
`via: {port, host, peer}`: port gniazda, nazwa z `Host` (do 80 znaków) i adres klienta z połączenia (do 64 znaków). Wpisy bez
`via` (także z trybu `--port`) czyta się bez zmian; `sha == HEAD` i pozostałe warunki zgody są te same. Zgoda z adresu
spoza loopbacku (przez TLS i zaufany proxy) daje linię w konsoli (`consent from the network: <peer> (port <port>, Host <host>)`).

Endpointy:

| Endpoint | Odpowiedź |
|---|---|
| `GET /`, `/index.html` | strona (`assets/index.html` skilla `dashboard`) |
| `GET /assets/<plik>` | tylko nazwy `[\w-]+.(html\|css\|js\|svg)` z `skills/dashboard/assets/` aktywnych warstw (`LayerSet.skill_files`: późniejsza warstwa wygrywa per plik, dowiązania pomijane); inne = 404 |
| `GET /api/status[?plan=<rel>][&tab=<id>]` | kontrakt `schema: 1` (to samo co `show`, z tym samym maskowaniem sekretów, z żywym `version`, `session.url` tylko dla zalogowanej sesji, `prototype.up`) plus `approvals.here` i `approvals.viewer` (zob. sekcję `approvals`) oraz pole `session` (tylko przy zalogowanym żądaniu: konto tej sesji, zob. „Zgody i sesje”); w trybie dwóch gniazd także `approvals.role` (`read`/`approve`), a `here` i `viewer` są z gniazda, nie z `Host` |
| `GET /api/doc?path=<rel>[&tab=<id>]` | `{path, title, status, mtime, size, truncated, html}`: podgląd `*.md` z `docs/specs`, `docs/plans`, `docs/design`, `docs/domain` i `.skillsync/runs/<run>/`, a także dokumenty grupy `milestones` zakładki (`docs/releases.md` i pliki wprost w `docs/milestones/`, tylko w checkoucie źródłowym z włączoną funkcją; zob. „Dokumenty” w sekcji milestone'ów); bez `..`, ścieżek absolutnych, ukrytych katalogów i dowiązań poza listę; limit 2 MB (`truncated`); inne = 404; dokument i cała odpowiedź (także `path` i `title`) są maskowane (`redact`), tak jak `/api/status`; zasady odczytu tekstu niżej |
| `GET /events[?tab=<id>]` | SSE zakładki (domyślnej bez `tab`): `hello {version, heartbeat}` (z `retry: 3000`), `change {version}` po zmianie obserwowanych plików, `ping {version, t}` co 15 s; najwyżej 64 połączenia na gnieździe strony (dalej 503; w trybie dwóch gniazd osobne udziały: 48 na gnieździe odczytu i 16 na gnieździe zgód, więc urządzenie zapełniające odczyt nie odbierze odświeżania stronie zatwierdzającego); `HEAD /events` = same nagłówki (200, `text/event-stream`), bez strumienia i bez zajmowania miejsca |
| `GET /api/descriptions` | `descriptions.json` skilla (`{klucz: {title, text}}`) |
| `GET /healthz` | `{ok: true, version, serverId}`; `serverId` to losowy identyfikator procesu serwera (nie sekret), po którym `dashboard url` i dopisanie odróżniają ten serwer od obcego procesu na porcie; pola `tokenId` nie ma (serwer nie ma tokenu zgód) |
| `POST /api/approve` | na gnieździe strony i zgód (na gnieździe odczytu każda metoda zapisu = 404); tylko sesja `approver` (zob. „Zgody i sesje”); `{kind: spec\|plan\|cp\|ready, path, sha[, plan][, planState][, tab]}`, a dla `cp`/`ready` także pola `branch`, `target`, `mode` i `base` (muszą być w ciele, wartość może być `null`; inna niż w bieżącym `delivery` = 409 `delivery_changed`); `tab` jest wymagane, gdy serwer ma więcej niż jedną zakładkę; tylko akcja, którą `/api/status` właśnie oferuje w stanie `waiting`, z tym samym `sha`; odpowiedź 200: `{ok, word, file, next}`, dla GO także `trail` (ścieżka `approvals.jsonl` przebiegu albo null bez przebiegu); odmowa formatu planu: 409 `plan_format` z `error` (cała lista naruszeń F1–F6 w języku projektu) i `violations[{rule, line, message}]`, strona pokazuje `error` tak, jak jest |
| `POST /api/feedback-approve` | na gnieździe strony i zgód (na gnieździe odczytu 404; `--no-approvals` = 403 jak dla `/api/approve`); `{draft: "F<n>", sha: "<64 znaki hex>", tab}`, inne ciało = 400 bez wpisu; te same zabezpieczenia co `/api/approve` (`Host`, `Origin`, `X-Status-Board`, JSON, sesja `approver`, CSRF); zapis przez `feedback.approve_from_preview(..., source='dashboard')` w głównym checkoutcie, bez wywołania trackera; 200 `{ok, draft, sha12, approval, already}` (ponowny klik = 200 z `already: true`, jeden wiersz także przy równoległych żądaniach); odmowa `{error, code}`: `card` 403, `no_preview`, `content_changed`, `stale` (też podgląd bez `view`), `sent`, `scan` i inne błędy = 409, błąd zapisu = 500; tekst z katalogu `srv.feedback.<code>`, bez tytułu, treści i sha; log: tylko szkic, sha12 i `via` |
| `GET /api/tabs` | każde gniazdo, które czyta; 200 `{tabs: [{id, name, path, kind, branch, head, current, history}], current[, hidden]}`, bez tokenów; `history` = liczba planów `done` i `archived` w katalogu zakładki, bez limitów i bez planów porzuconych, więc to wyłącznie wskazówka licznika, nie liczba wierszy `GET /api/history` (licznik na pasku strony pochodzi z `count` odpowiedzi `/api/history` czytanej w tle co najwyżej raz na 60 s przy widocznej karcie; do tego czasu strona pokazuje największą wskazówkę z `tabs[].history`) (ta ma limity, planów porzuconych i scala kopie; wykluczona zakładka znika z obu po odświeżeniu listy; wykluczona zakładka domyślna nie jest wymieniana w `tabs`), liczona przy odświeżeniu listy zakładek z planów, które odświeżenie i tak wylicza (bez dodatkowego otwarcia pliku i bez pracy w odczycie); 0 do pierwszego odświeżenia |
| `GET /api/history` | każde gniazdo, które czyta (`Host` jak inne GET), bez parametru `tab`; czytana przy otwarciu Historii, po zmianie statusu i w tle co ≥60 s przy widocznej karcie; z korzeni zarejestrowanych zakładek (bez wykluczonych, R3); 200 `{schema: 1, here, truncated, count, tabs: [{id, name, branch, main}], items: [{tab, tabName, path, title, status: done\|archived\|approved, sha, copies, copyTabs, abandoned, action: archive\|unarchive\|abandon\|null, restoreTo: approved\|done\|null, mtime}]}`; wiersz = para (`path`, blob `sha`), właściciel = pierwsza zakładka z pary, `copies`/`copyTabs` (w kolejności `tabs`) liczą kopie; `abandoned` = plan `approved` [porzucony](workflow.md#plan-porzucony) (akcja `abandon`; strona pokazuje takie plany jako „porzucony”); `restoreTo` = cel `unarchive` wiersza `archived`; do 200 zakończonych planów na zakładkę (z co najwyżej 3000 przejrzanych plików) i 1000 wierszy; ucięcie którymkolwiek limitem = `truncated`, `count` = liczba wierszy przed limitem wierszy |
| `POST /api/plan-status` | na gnieździe strony i zgód; `{tab, path, sha, action: archive\|unarchive\|abandon}` (`tab` obowiązkowe); łańcuch odmów jak `/api/approve`; pod blokadą pliku `<root>/.skillsync/locks/plan-status.lock`: audyt `intent` w `<root>/.skillsync/audit/plan-status.jsonl`, zmiana wiersza `Status` (`done`↔`archived`, porzucony `approved`↔`archived` z linią `Porzucony:`), audyt `done`; nie dotyka `approvals.jsonl`; 200 `{ok, tab, path, from, to, sha, auditFailed}`; odmowa `{error, code}`: 401 `login_required` / `session_expired`, 403 `forbidden_role` i `approvals_disabled`, 400 `badRequest`, 404 `planGone`, 409 `shaMismatch`, `statusNotAllowed`, `notAbandoned`, `tabChanged`, `locked`, 410 `tabGone`, 500 `auditRefused` (nic nie zmieniono) i `serverError` |

W trybie `--port` kontrola `Host` na wszystkich endpointach (`GET`, `HEAD`, SSE `/events`, `POST`; w trybie dwóch gniazd zob. „Reguła `Host` w trybie dwóch gniazd”): nagłówek `Host` musi wskazywać loopback
(`localhost`, `127.0.0.1`, `[::1]`, z dowolnym portem; bez rozróżniania wielkości liter), nazwę z `--approve-host` albo
nazwę z `--read-host` (obie listy: port pomijany, bez rozróżniania wielkości liter, flagi powtarzalne). Inny albo
brakujący `Host` (DNS rebinding, tunel lub nazwa LAN spoza list) = 403 `{"error": "<tekst>"}` bez treści strony,
dokumentu ani statusu. Tekst wskazuje, która flaga otwiera TO gniazdo: odczyt (`--read-port`) `--read-host` (oraz adres IP i własną nazwę maszyny),
zgody (`--approve-port`) `--approve-host`, tryb jednego portu (`--port`) obie (`--approve-host`: odczyt i zgody, `--read-host`: tylko odczyt); kończy go
`(nagłówek Host: <nazwa>)`. Nazwa pochodzi z żądania i przed wpisaniem do odpowiedzi jest oczyszczona (małe litery bez portu, tylko litery, cyfry, `.`, `:`, `-`, `_`,
reszta `?`, najwyżej 64 znaki, brak = `(brak)`), więc nie niesie znaków sterujących ani znaczników; odpowiedź niesie tylko nazwę flagi i oczyszczony `Host` z żądania (nic, czego żądający sam nie wysłał).
**`Host` a zgody.** `Host` z listy otwiera stronę, nie daje zgody. Zgoda (`POST`) wymaga w każdym trybie sesji `approver`, tokenu CSRF, dokładnego `Origin` i żądania lokalnego (adres połączenia z loopbacku, bez nagłówków pośrednika, `Host` loopbacku) albo przez TLS za zaufanym proxy (`--trust-proxy` z `--proxy-address`; `--allow-remote-approvals` świadomie to zdejmuje). Nazwa z `--approve-host` albo `--read-host` pod zwykłym HTTP z innej maszyny daje więc sam odczyt (`approvals.here: false`, `viewer: true`). Przy starcie serwer wypisuje osobno hosty z `--approve-host` i z `--read-host`.

| Żądanie | Odczyt (`GET`, `HEAD`, `/events`, `/api/*`, `/healthz`, assety) | Zgoda (`POST`) | `approvals.here` / `approvals.viewer` |
|---|---|---|---|
| lokalne (loopback) | tak | sesja `approver` | `true` / `false` |
| przez TLS za zaufanym proxy, `Host` z listy | tak | sesja `approver` | `true` / `false` |
| zwykły HTTP z sieci albo z tunelu pod inną nazwą, `Host` z listy | tak | 403 `consent_context` | `false` / `true` |
| `Host` spoza listy albo brak | 403 | 403 | (brak odpowiedzi z danymi) |

`--read-host` służy pokazowi przez tunel: połączenie przychodzi z loopbacku, ale przeglądarka widza wysyła `Host: <nazwa>:5140`; widzowie widzą wszystko, co pokazuje strona bez sesji. W trybie `--port` tunel `ssh -L` na `127.0.0.1`, w którym przeglądarka wysyła `Host: localhost:<port>`, działa bez flagi i liczy się jako lokalny, więc zatwierdzający loguje się przez niego hasłem. W trybie dwóch gniazd port odczytu nie ma tras zgód ani sesji: tunel na zgody wymaga jawnego `--approve-port M`.

Granica: tunel albo pośrednik, który przepisuje `Host` na loopback i nie dodaje nagłówków pośrednika, wygląda dla serwera jak klient lokalny. Barierą są wtedy sesja `approver` (hasło), token CSRF i `Origin`.
**Odczyt tekstu i maskowanie.** Tekst planów, speców, checkpointów, nagłówków i dokumentów podglądu czyta `dashboard.read_masked`: bajty są dekodowane (`decode_text`: UTF-16 z BOM jako UTF-16, reszta jako UTF-8 z zastępnikiem dla błędnych bajtów; znaki NUL są zdejmowane, bo renderer też je zdejmuje), cały tekst jest maskowany (`common.redact`), dopiero potem parsowany, renderowany i przycinany do limitu bajtów (czytnik bierze zapas 4 KiB ponad limit, żeby sekret na granicy był maskowany w całości). Odpowiedź `/api/doc` jest maskowana jeszcze raz w całości, tak jak `/api/status`. Maskowanie to heurystyka, nie gwarancja: obejmuje wzorce kluczowe (`password`, `token`, `secret`, `api_key`, `secret_key`, `access_key`, `private_key`, `authorization`, `bearer`, `pat` i `pwd` z ograniczeniami opisanymi w [security](security.md), dane w adresach URL, także pary JSON w cudzysłowach) i wartości zmiennych środowiska, których nazwa mówi o sekrecie (te same słowa), co najmniej 8 znaków; sekretów nie trzyma się w dokumentach projektu.

Osobna instancja dla widzów bez żadnych zgód: `skillsync dashboard serve <projekt> --port <inny port> --no-approvals --read-host <host>` (bez zapisu, ten sam projekt; wspólny jest tylko `approvals.jsonl`). Widz z odczytem widzi też podgląd dokumentów `/api/doc`; jest maskowany jak `/api/status`, ale maskowanie jest heurystyką (patrz wyżej). Wartości `--read-host` i `--approve-host` to same nazwy hostów: z portem, nawiasami, `/` albo białym znakiem start kończy się `BLOCKED` (exit 2).

Pola `approvals.here` i `approvals.viewer` dodaje wyłącznie serwer; `dashboard show` z wiersza poleceń ich nie ma (brak
klucza = `false`). Renderer pokazuje przy żądaniu z `viewer: true` informację, że zgody daje prowadzący na komputerze z
sesją, zamiast instrukcji wpisania słowa.

Renderer strony (`assets/app.js`) rysuje pola dodane do kontraktu w kafelkach aktów; każda wartość z danych przechodzi
przez escapowanie HTML, a widoczność nie zależy od `approvals.here` ani `approvals.viewer`:

- Akt I nie ma sekcji z pytaniami: ani listy blokujących, ani założeń (także z zerem, dla prowadzącego i widza); pytania blokujące i założenia są w zakładce „Pytania”
  (grupa „Pytania do realizacji”). Pytania do eksperta pokazuje toast w banerze z pola `expertQuestions` (sekcja `expertQuestions`) i grupa „Pytania do eksperta domenowego”.
- Akt II, kafelek „Readiness”: `readiness.status` PASS (zielony), BLOCKED (ostrzeżenie), null (neutralny „brak danych”);
  obok `readiness.date`, pierwsze 8 znaków `readiness.planSha`, znacznik „brief dla innej wersji planu”, gdy `planSha` różni
  się od `plan.fileSha`, i przycisk otwierający `readiness.source` w podglądzie dokumentów (`/api/doc`); bez `source`
  przycisku nie ma.
- Akt III, rozwijana lista „Podkroki i czas (N)” z `substeps[]`: `seconds` jako czas, `missingData: true` jako „brak danych”,
  podkrok niezrobiony pokazuje swój stan. Pusta tablica = brak listy.
- Akt III, rozwijana sekcja „Czas pracy i czekania” z `timing`: wiersz na fazę (`stages[]`: praca, czekanie, „niepełne” przy `complete: false`), wiersz sumy (`totals`), dymek z oknami czekania (`windows[]`). `available: false` albo brak okien i faz = brak sekcji.

Dymki tych elementów mają klucze `stage_readiness` i `substeps_time` w `descriptions.json`.

Zgody in-process (bez podprocesu `skillsync`, bez własnego zapisu serwera): „GO plan”/„GO implement” =
`status.set_doc_status(root, path, "approve", specs|plans, expect_sha=<sha z żądania>)` (plik zmieniony od wyświetlenia =
409), a potem, gdy katalog przebiegu akcji (`actions[].run`) istnieje, `status.record_approval(..., source="dashboard",
file=path, sha_after=<sha po zmianie>)`: wpis `{schema, at, word, sha, by, source: "dashboard", file, shaAfter, run}`.
Bez katalogu przebiegu zgoda GO zmienia tylko linię `Status:` (`trail: null`; sesja czyta zgodę ze statusu pliku, jak
`approvals wait --file`). „CP”/„READY” = `status.record_approval(..., source="dashboard")` z `run`, `plan`, `planState` (z żądania, przekazany do zapisu jako `expect_plan_state`; przy innym niż odczytany pod blokadą = 409 z `code: plan_state_changed`), `target` (tylko
CP), `branch`, `ahead`, `mode`; odmowa rdzenia po przejściu kontroli serwera (blokada pliku, limit 256 KiB, zła nazwa
gałęzi, wyścig z drugim zapisem) = 500 z powodem; wyjątek: odmowa z `code: plan_state_changed` (stan planu inny niż oczekiwany, także plan nieznany) = 409, bo to rdzeń zapisu porównuje stan pod blokadą pliku, a serwer nie ma własnego porównania. Id przebiegu: wzorzec `status.RUN_ID` (`[A-Za-z0-9][A-Za-z0-9_.-]{0,79}`):
pierwszy znak alfanumeryczny (więc ani `.`, ani `..` jako całe id) i bez `/`; ciągu `..` wewnątrz id (`a..b`) wzorzec nie
wyklucza, a ponieważ `/` jest zabronione, taki człon nie wychodzi poza `.skillsync/runs/`. Dowiązanie na drodze
`.skillsync`, `.skillsync/runs` albo katalogu przebiegu wyłącza odczyt przebiegu w `show` i `/api/status` (`run.exists:
false`, akcje bez `run`) i odmowę zapisu w `record`; serwer przyjmuje z żądania tylko id, które `/api/status` właśnie oferuje.

Zabezpieczenia `POST /api/feedback-approve` są te same i w tej samej kolejności (odmowa = 403 albo 409 z `{error, code}`, bez zapisu); zamiast `set_doc_status`/`record_approval` zapis robi `feedback.approve_from_preview`, a kody odmów są w wierszu tabeli tras.

Zabezpieczenia `POST /api/approve` (odmowa = 4xx, bez wywołania `set_doc_status`/`record_approval`) są w tabeli „Kolejność odmów na gnieździe zgód” w tej sekcji: lokalizacja albo TLS, nagłówek `X-Status-Board: 1`, `Content-Type: application/json`, dokładny `Origin` (schemat, nazwa i port jak `Host`), `Sec-Fetch-Site: same-origin`, sesja `approver` i token CSRF sesji (nagłówek `X-Skillsync-CSRF`). Własny nagłówek `X-Status-Board` i `Content-Type: application/json` wymuszają preflight CORS, na który serwer nie odpowiada, więc obca strona w przeglądarce ich nie wyśle.

**Brak tokenu zgód.** Zgody nie mają tokenu ani fragmentu `#zgoda=`; nie ma sekretu w adresie. Adres strony to `http://127.0.0.1:<port>/`, a zakładki `http://127.0.0.1:<port>/?tab=<id>`. Adres bierze się z linii konsoli `dashboard serve`
albo z `skillsync dashboard url <projekt> [--port N] [--host NAZWA] [--json]`, który czyta plik stanu `<katalog danych maszyny>/dashboard/<skrót katalogu projektu>-<port>.json`
(poza drzewem projektu; 0600 w katalogu 0700, na Windows ACL właściciela przez wspólny pomocnik, gdy jest; zapis atomowy, ACL na pliku tymczasowym przed `os.replace`; usuwany przy zamknięciu serwera; serwer z `--no-approvals` zapisuje ten sam plik BEZ tokenu (`"approvals": false`), żeby `dashboard url` mógł powiedzieć, że zgody są wyłączone; katalog stanu musi być prawdziwym katalogiem użytkownika (dowiązanie albo cudzy katalog na POSIX = pliku nie zapisano, jedno ostrzeżenie), a start serwera sprząta osierocone `.tmp-<skrót>-<port>-*.tmp` swojego projektu i portu; plik tymczasowy nie ma sufiksu `.json`, więc czytelnik katalogu stanu, który wybiera `*.json`, nie trafia na pusty plik w trakcie zapisu; pole `root` pliku i skrót, który nazywa plik, liczone są z jednej postaci ścieżki (`pathfmt.posix`: `/` także na Windows, jak w innych polach ścieżek raportów), więc serwer i `dashboard url` trafiają w ten sam plik; serwer przy zamknięciu usuwa plik tylko wtedy, gdy zapisany w nim `pid` jest jego własny (stary serwer nie skasuje pliku nowego na tym samym porcie). Znane ograniczenie: na Windows (gdzie `servers` nie sprawdza `pid`, decyduje `/healthz`) rekord serwera `--no-approvals` z obcym procesem odpowiadającym na `/healthz` tego samego portu może dać fałszywe `approvals_disabled` zamiast `server_not_running` (tylko komunikat);
pozostałość po zabitym procesie jest ignorowana albo usuwana: serwer musi odpowiadać `/healthz` z tym samym `serverId` (16 znaków hex); plik zawiera też adres bindu, pod którym sonduje się serwer, i nazwy z `--approve-host`; adres używa loopbacku albo nazwy z `--approve-host`, bo strona odpowiada tylko pod nimi). `dashboard url`: `PASS {url, port, pid}` albo `BLOCKED` (exit 2) z kodem
`server_not_running` (brak żywego serwera z plikiem stanu), `approvals_disabled` (serwer działa z `--no-approvals`: zgód nie ma), `ambiguous_server` (kilka serwerów projektu, podaj `--port`), `unknown_tab` (katalog nie ma zakładki na tym serwerze albo nie jest jeszcze zarejestrowany), `host_not_allowed` (`--host` spoza loopbacku i nazw z `--approve-host` tego serwera), `invalid_project`.
Bez zalogowania konta `approver` przyciski zgód są nieaktywne z jednym powodem, a odczyt działa w pełni. Sesja jest w ciasteczku `HttpOnly` (zob. „Zgody i sesje”), a nie w `localStorage`, więc skrypt strony jej nie czyta. `--approve-host` i `--read-host` dotyczą tylko tego, pod jaką nazwą strona się otwiera; zgody nie zależą od nich.
Dalej `Content-Length` 1–4096 (inaczej 400), treść JSON-obiekt (inaczej 400), `--no-approvals` = 403, akcja
nieoferowana, nieaktywna albo z innym `sha` = 409 (także drugi zapis CP/READY dla tego samego HEAD i tego samego `planState`: `BLOCKED`); CP/READY ze zmienionym od wyświetlenia statusem planu (`planState` żądania inny niż bieżący) = 409; `planState` spoza listy statusów planu (`draft`, `approved`, `in_progress`, `done`, `archived`) albo nie-tekst = 400. Każda odpowiedź ma
`X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: no-referrer`, `Cache-Control: no-cache,
no-store`. Połączenie bez kompletnego żądania jest zamykane po 30 s (timeout gniazda obsługi). Strona HTML ma także CSP
`default-src 'self'; script-src 'self'; style-src 'self' 'sha256-…'; …; frame-ancestors 'none'`, bez `'unsafe-inline'`: atrybut `style` i blok `<style>` spoza listy skrótów nie działają (dwa banery serwera i bloki stylu strony logowania mają swoje skróty; renderer ustawia rozmiary przez CSSOM). W trybie `--port` z `--host 0.0.0.0` inne urządzenia dostają 403,
dopóki ich adres z paska przeglądarki nie trafi do `--approve-host` albo `--read-host` (serwer wypisuje to przy starcie). W trybie dwóch gniazd literały IP tej maszyny są przyjmowane bez tej listy.
