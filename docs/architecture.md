# Architektura

Opisuje elementy generatora, składanie warstw, generowanie artefaktów per host agenta, przekazywanie warstw do procesów
potomnych, stan lokalny i granice. Czytaj przed zmianą generatora albo gdy trzeba ustalić, skąd w projekcie wziął się plik
i kto jest jego właścicielem.

## 1. Elementy

| Element | Rola |
|---|---|
| `skillsync_workflow/` | pakiet generatora: polecenia (`cli.py`: synchronizacja `link`, `instructions`, `push`, `pull`, `watch`, warstwy `layers`, strażnik `leakcheck`, `leakguard`) i komendy workflow (`doctor`, `route`, `validate`, `smart-test`, `checkpoint`, `prototype` i inne); punkt wejścia pakietu `skillsync` i `python -m skillsync_workflow` |
| `skillsync` | wrapper w korzeniu repo: uruchamia pakiet z checkoutu |
| `skillsync_workflow/selfcmd.py` | `self_argv()`: polecenie, którym Skillsync wywołuje sam siebie w zapisywanych artefaktach (`[python, <checkout>/skillsync]` albo `[python, -P, -m, skillsync_workflow]`) |
| `skillsync_workflow/common.py` | jądro: wspólne narzędzia (manifest, `expand_project_skills`, `resolve_profile_skills`, `redact`, `require_layerset`); `secrets_scope` daje komendzie albo jednemu zapytaniu `/api/status` serwera jedną listę sekretów środowiska i pamięć wyników maski (pełny napis → wynik `_redact`, tylko zwykły `str` w wątku zakresu z tą samą listą, bez wyników `_redact_html` i `redact_markdown_source`, zerowana przy wyjściu; kontrakt: zakres otwiera komenda, która się kończy, albo jedno zapytanie serwera (zakres otwierany w wątku zapytania wokół budowy odpowiedzi i zamykany przed zapisem na gniazdo), nigdy wokół serwera, strumienia, `yield` ani `await`; w serwerze jedyne miejsce to `Handler._status_answer` dla `/api/status`, także `HEAD` i `?p=`); `redact_in_full` to maska bez sita i bez tej pamięci (kontrola tekstu wychodzącego); `load_yaml` to czytnik YAML jądra: bierze libyaml dla tekstu (bytes czyta czysty loader), gdy PyYAML go ma, tekst nie ma konstrukcji czytanych przez libyaml inaczej i szacunek głębokości mieści się w `YAML_C_DEPTH_LIMIT`; po błędzie libyaml czyta go czysty loader (wynik i błędy jak z `yaml.safe_load`, poza zagnieżdżeniem około 490–1000, gdzie libyaml zwraca wartość zamiast `RecursionError`) |
| `skillsync_workflow/machine_config.py` | jądro: ścieżka configu maszyny (`config_path`, strażnik `SKILLSYNC_FORBID_REAL_CONFIG`), `LayerError` i wspólna flaga `--layer` (`add_layer_argument`); tylko biblioteka standardowa |
| `skillsync_workflow/locks.py` | jądro: `FileLock`, `retry_transient`, `LockTimeout`, `LockUnavailable`, `PrototypeServerError`; tylko biblioteka standardowa, składnia Pythona 3.8; źródło bloku, który serwer prototypów ma w kopii samodzielnej ([development](development.md#blok-generowany-blokad)) |
| `skillsync_workflow/checkpoint_log.py` | jądro: czytniki dziennika `checkpoints.md` (wpisy, niewczytane linie, id kroków); używają ich `test-run` i Kokpit |
| `skillsync_workflow/project_context.py` | generator: projekt z jego warstwami, `load_layer_project` (manifest + `LayerSet`) i `as_layerset` |
| `skillsync_workflow/projectcfg.py` | generator: konfiguracja projektu bez importu `cli`: config maszyny (`config_path`, `load_config`), warstwy projektu (`resolve_project_layers`, `config_layers`, `machine_config`), rozwijanie listy skilli (`expand_skills`, `project_skills`, alias `agentflow`, towarzysze, tagi), przełączniki `has_feature` i `claude_enabled`, pomocniki plików projektu (odczyt i zapis z zachowaniem bajtów, wpisy `.gitignore`, `is_tracked`, `ensure_claude_gitignore`); `layers` i `project_context` ładowane na żądanie |
| `skillsync_workflow/hooksync.py` | generator: wpisy ustawień haków Claude Code bez importu `cli`; scalanie wpisu zdarzenia (`merge_entry`), zapis `settings.local.json`, budowniczowie i rozpoznawacze wpisów haków zamknięcia (`build_closure_hook_entry`, `is_closure_hook`) i postępu (`build_progress_hook_entries`, `is_progress_hook`), przełączniki postępu (`progress_wanted`, `progress_strict`); przełączniki zamknięcia i kopia `check-closure.py` zostają w `cli`; reguły: [development](development.md#reguły-zmian-w-kodzie) |
| `skillsync_workflow/dashboard/` | pakiet `dashboard` (podkatalog, od 2.11.0): Kokpit, 13 modułów; `__init__.py` jest pusty poza docstringiem i `__getattr__`, więc lekkie moduły (`ports`, `token`, `servers`, `identity`) ładują się bez `core`; granica i stare nazwy: [Granice modułów](#granice-modułów) |
| `skillsync_workflow/dashboard/core.py` | stan projektu jako kontrakt JSON `schema: 1` (`dashboard show`, `dashboard metrics`) i polecenia `dashboard`; tylko odczyt, bez zapisu zgód; kontrakt: [dashboard-contract](dashboard-contract.md) |
| `skillsync_workflow/plan_format.py`, `data/plan-template.{pl,en}.md` | reguły formatu planu F1–F6 jako czysta funkcja (tekst → lista naruszeń, na tych samych parserach co Kokpit) i szablony `plan new`; komendy [plan new i plan check](cli.md#plan-new-i-plan-check) |
| `skillsync_workflow/status.py` | raport `status`, tworzenie i kontrola planu (`plan new`, `plan check`), zmiana linii `Status:` (`plan`/`spec approve`) i zgody: `approvals wait` oraz `approvals record`, którego jedyny zapis `status.record_approval` woła też serwer dashboardu |
| `skillsync_workflow/dashboard/http.py` | serwer HTTP Kokpitu (`dashboard serve`, tylko biblioteka standardowa, ładowany leniwie); strona i zasoby pochodzą ze skilla `dashboard` aktywnych warstw; model zaufania: [domain/dashboard-server.md](domain/dashboard-server.md) |
| `skillsync_workflow/dashboard/identity.py` | tożsamość właściciela komputera: magazyn parowań obok configu maszyny (tylko skróty), tokeny parowania, `identity pair\|show\|unpair`, linie trybu dla startu Kokpitu i `doctor`; sesje tożsamości trzyma `dashboard/sessions.py`, trasy `/_identity/*` i `[::1]` `dashboard/http.py`; `identity_findings` czyta `doctor` przez dostawcę `dashboard` w rejestrze `contrib` (`cli.register_providers`) |
| `skillsync_workflow/contrib.py` | `workflow`: rejestr dostawców `doctor` i `readiness` (`register`, `provider`, `registered`, `snapshot`, `restore`, `reset`); `cli` zgłasza dostawców pakietów `prototypes` i `dashboard`, `quality` decyduje o wyzwoleniu bez ich importu; zasady: [Rejestr dostawców](#rejestr-dostawców-doctor-i-readiness) |
| `skillsync_workflow/gate_lines.py` | `workflow`: wykrywanie linii bramki prototypu w nagłówku planu (`Prototyp:`, `Bramka prototypu:` i linie z literówką, fail closed); `plan_has_gate_lines` czyta `quality.readiness`, a `prototype` importuje te nazwy stąd; importuje z jądra tylko `common.file_lines` |
| `skillsync_workflow/tool_detect.py` | `workflow`: rozpoznawanie komendy testów (`detect_tool`, `unwrap_command`, `tool_table`, `program_name`, `expand_cmd`) z tabeli `data/test_tools.json` (schema 1); tylko biblioteka standardowa, bez importu pakietu; importują go `testing.test_run` (dalej dostępny pod swoimi nazwami), adaptery `dotnet` i `node_test` oraz `quality` |
| `skillsync_workflow/dashboard/token.py` | plik stanu Kokpitu (bez tokenu; zgody daje sesja konta `approver`): zapis w katalogu danych maszyny (0600/ACL), `skillsync dashboard url`, adres strony bez fragmentu. Plik stanu `schema: 2` (rodzaj serwera `project`/`standalone`, `commonDir`, `serverId`, `tabs[]`; pliki `schema: 1` starszych serwerów są czytane jako `standalone`); przypięcia: `dashboard serve` w kolejnym worktree zapisuje `<data home>/dashboard/<serverId>-pins/<id zakładki>.json` zamiast otwierać gniazda (serwer je waliduje i dopisuje zakładkę, `append_command`); `plan_serve` ustala, czy dopisać, czy wystartować |
| `skillsync_workflow/dashboard_worktrees.py` | rejestr zakładek worktree jednego projektu git: tożsamość projektu, lista z `<common dir>/worktrees`, reguły R1 (ślad pracy, tryb `auto`), dołączenie (tryb `attached`), R2 (powiązanie zwrotne gita), R3 (wykluczenia), identyfikatory zakładek; tylko odczyt, bez wywołań gita; obserwator odświeżający listę działa w `dashboard/http.py`; płaski plik w pakiecie `workflow` (czyta go też `milestone_source`) |
| `skillsync_workflow/doc_open.py` | jedyny czytnik dokumentów projektu dla Kokpitu (plany, specy, `docs[]`, `checkpoints.md`, readiness, `/api/doc`, historia, `light_waiting`): otwiera plik bez podążania za dowiązaniami po drodze (Linux i macOS: `dir_fd`, `O_NOFOLLOW`; Windows: `lstat`, `fstat`, `realpath`, `samestat`, do 3 prób), zwraca uchwyt `Doc` (`info`, `read`, `read_at`, `tail`, `sha`); `doc_stat` czyta metadane bez otwierania pliku; nie zależy od produktu, więc `testing/test_gate.py` importuje go wprost; ograniczenia: [security.md](security.md) |
| `skillsync_workflow/mask_sieve.py` | jądro: sito okien maski sekretów; w długim tekście etapy `common._run_stages` po zamianie sekretów środowiska, poza blokami kluczy prywatnych, biegną tylko wokół słów wyzwalających, z wynikiem pełnego przebiegu ([security](security.md)) |
| `skillsync_workflow/doctext.py` | jądro: tekst dokumentu projektu (zwykły, z zamaskowanymi sekretami, plik pod bazą przez `doc_open`); `workflow` czyta dokumenty bez importu Kokpitu |
| `skillsync_workflow/gitread.py` | jądro: repozytorium projektu z plików `.git`, bez uruchamiania gita (położenia katalogów git, rodzaj worktree, gałąź, HEAD, adres WWW `origin`); czytają go `status`, `prototype` i Kokpit |
| `skillsync_workflow/netaddr.py` | jądro: adresy tej maszyny (wyszukiwanie nazwy ograniczone czasem `HOST_LOOKUP_TIMEOUT`, z pamięcią podręczną) i adresy IPv4 do wypisania; używają go `prototype` i Kokpit |
| `skillsync_workflow/plan_text.py` | `workflow`: tekst planu i speca bez systemu plików: nagłówek (`parse_header`, `doc_status`, `_status_fields`), kroki `## Progress` (`STEP_RE`, `parse_progress`, `plan_step_gaps`), notatki checkpointu i pliki rund review |
| `skillsync_workflow/plan_docs.py` | `workflow`: plany, specy i rekordy przebiegów na dysku (`list_plans`, `list_specs`, `choose_plan`, `run_records`, `resolve_doc`) i pamięci podręczne dokumentów |
| `skillsync_workflow/waiting.py` | `workflow`: na co i na kogo czeka sesja (`waiting_items`: notatki `czeka:`, akceptacje, odpowiedzi retro) i pytania ekspertów (`build_expert_questions`) |
| `skillsync_workflow/dashboard/attach.py` | `dashboard attach` i `dashboard detach`: znacznik `<katalog>/.skillsync/dashboard-attach`, który daje worktree zakładkę w trybie `attached` (sprawdza powiązanie zwrotne i wykluczenie; powtórzone `attach` odświeża tylko czas znacznika, liczony jako aktywność); nic poza znacznikiem nie zapisuje |
| `skillsync_workflow/milestones.py` | format i parser plików milestone'ów (`docs/milestones/M<n>-*.md`) i planu wydań (`docs/releases.md`): dane niezaufane, maskowane przed cięciem, bez czytania poza projektem; uwagi jednego pliku |
| `skillsync_workflow/milestone_source.py` | checkout źródłowy milestone'ów (wykrywany z plików `.git` bez uruchamiania gita, albo `--source`) i kopie planów worktree wiązane z paczkami (linia `Milestone:`) |
| `skillsync_workflow/milestone_check.py` | obliczenia na sparsowanych milestone'ach: graf, gotowość milestone'ów i paczek, wycinki wydań, warunki `done`, sha FRD, uwagi wieloplikowe; bez zapisu, gita i sieci |
| `skillsync_workflow/milestone_cli.py` | `skillsync milestone list\|graph\|show\|check\|tracker` oraz pola milestone'ów w `status`, `dashboard show` i na Kokpicie (`milestoneSource`, `milestones`, `releases`, `milestoneFindings`); tylko odczyt poza `tracker --run` |
| `skillsync_workflow/milestone_tracker.py` | `milestone tracker`: odczyt zgłoszeń tylko wbudowanymi sterownikami (`tracker_http`, operacja `read`), `done_states` z manifestu checkoutu źródłowego, rozjazd i pamięć odczytu `.skillsync/milestone-tracker.json`; jedyna komenda milestone'ów z siecią i zapisem (`--run`) |
| `skillsync_workflow/dashboard_history.py` | zakładka „Historia” Kokpitu: lista planów `done` i `archived` wszystkich zakładek projektu oraz archiwizacja i przywracanie (blokada pliku, audyt `plan-status.jsonl`); płaski plik w pakiecie `workflow` (`plan abandon` woła go ze `status`) |
| `skillsync_workflow/plan_worktree_link.py` | `workflow`: powiązanie planu z worktree z samych plików, bez gita (`link_plans`): linie `Katalog:` i `Przebieg:`, stany `linked`, `none`, `ambiguous`, `linked-hidden`, kandydaci wybierani najnowszym zapisem przebiegu; dokłada pola `worktree`, `card`, `release`, `steps` do wierszy `plans[]` (`dashboard/http.py:_link_plans`) |
| `skillsync_workflow/dashboard_plan_sources.py` | czytnik planów z innych repozytoriów (`dashboard.plans`, tylko odczyt): `plan_sources` (zgoda manifestu i configu maszyny przez `dashboard_listen.plans_decision`), `read_plans`, `read_document`; `lstat` bez dowiązań i junctions, tylko płaskie `docs/plans/*.md`, limity wierszy i bajtów; na zewnątrz tylko id źródła |
| `skillsync_workflow/dashboard_plans_api.py` | agregat listy planów Kokpitu (`GET /api/plans`, `GET /api/plan-doc`): plany zakładek i źródeł `dashboard.plans`, kopie jako jeden wiersz, limity i `truncated`, cache po stampie w `TabRegistry`, listy kluczy dla czytelnika bez sesji; woła go `dashboard/http.py` |
| `skillsync_workflow/testing/` | pakiet `testing` (podkatalog, od 2.6.0): `test_run.py` (`test-run`, rejestrator zdarzeń), `test_reports.py` (raporty), `test_adapters/` (adaptery narzędzi testowych; opis: [test-adapters](test-adapters.md)); `test_gate.py` (bramka testów), `test_events.py` (zdarzenia biegu) i `test_adapters/karma_line.py` leżą fizycznie w tym podkatalogu, ale należą do pakietu `workflow`; nazwy `skillsync_workflow.test_*` działają jako aliasy do 2.7.x włącznie, usunięcie najwcześniej w 2.8.0 |
| `skillsync_workflow/security/` | pakiet `security` (od 2.8.0): `leakguard.py` (API strażnika wycieków: `prepare`, `scan_texts`, `leakcheck`, `install_hook`, `select_target`), `attribution.py` (stopki i trailery narzędzi AI), `winacl.py` (uprawnienia plików na Windows); pliki danych leżą w `skillsync_workflow/data/`; stare nazwy `skillsync_workflow.attribution`, `skillsync_workflow.leakguard` i `skillsync_workflow.winacl` działają jako aliasy do 2.9.x |
| `skillsync_workflow/leakguard_cli.py` | warstwa poleceń `leakcheck` i `leakguard` (parsery, wyjście, kody wyjścia, `config_inputs` z configu maszyny przez `layers.leakguard_inputs`); pakiet `generator` |
| warstwy | repo z układem `skills/`, `instructions/`, `agents/`, `workflow/` i plikiem `layer.yaml`; patrz [layers-authoring](layers-authoring.md) |
| usługa watch | ciągła synchronizacja po zmianach w warstwach; szczegóły usługi per system: [installation](installation.md) |
| `skillsync-ctl` | sterowanie usługą watch na Linuksie (`start`, `stop`, `restart`, `enable`, `disable`, `status`, `logs`); dostępne tylko w checkoucie repo |
| `skillsync-windows.ps1` | pomocniczy skrypt dla Windows: uruchamia `skillsync link` przez wrapper z checkoutu, więc warstwy obsługuje sam generator; dostępny tylko w checkoucie repo |

### Granice modułów

Moduły `skillsync_workflow` są przypisane do pakietów logicznych w `scripts/packages.yaml`, od góry: `kernel` (jądro), `security`,
`generator`, `workflow`, `testing`, `prototypes`, `dashboard`, `cli`. Moduł importuje swój pakiet i pakiety wyżej na tej liście;
import niżej to krawędź łamiąca, którą raportuje `scripts/import_graph.py`.

Graf pakietów: osiem pakietów (`kernel`, `security`, `generator`, `workflow`, `testing`, `prototypes`, `dashboard`, `cli`) jest w `strict`,
a lista `compat` w `scripts/packages.yaml` jest pusta. Strażnik `scripts/import_graph.py` kończy się kodem `1` przy każdej krawędzi w górę,
także leniwej, oraz przy imporcie względnym modułu, którego nie ma (pole `missing_imports`). Pakiet `workflow` nie importuje `prototypes`
ani `dashboard`; ustalenia tych pakietów dla `doctor` i `readiness` idą przez rejestr dostawców.

Pakiet `testing` ma fizyczny podkatalog `skillsync_workflow/testing/` i twardą granicę (`strict` w `scripts/packages.yaml`); dokładne wpisy `testing.test_gate`, `testing.test_events` i `testing.test_adapters.karma_line` przypisują te moduły do pakietu `workflow`, bo dokładna nazwa wygrywa ze wzorcem `testing.*`.
Pakiet nie ma wyjątków `compat`: czytniki `checkpoints.md` (`checkpoint_log.py`) leżą w jądrze, więc `test-run` nie sięga do Kokpitu.

Pakiet `security` (`skillsync_workflow/security/`: `attribution`, `leakguard`, `winacl`) ma twardą granicę (`strict`) i nie ma wyjątków `compat`: importuje tylko jądro. `security.leakguard` nie zna warstw ani configu maszyny; polecenia `leakcheck` i `leakguard` z odczytem configu leżą w `skillsync_workflow/leakguard_cli.py` (pakiet `generator`). Stare nazwy `skillsync_workflow.attribution`, `skillsync_workflow.leakguard` i `skillsync_workflow.winacl` są aliasami tych samych obiektów modułów do 2.12.x; usunięcie najwcześniej w 2.13.0. `guardhook` należy do pakietu `generator`; plik zostaje w `skillsync_workflow/guardhook.py`.

Pakiet `dashboard` (`skillsync_workflow/dashboard/`, od 2.11.0: `core`, `agents`, `attach`, `detach`, `estimates`, `forecast`, `http`, `identity`, `plan_run`, `ports`, `servers`, `sessions`, `tests`, `token`) ma twardą granicę (`strict`) i nie ma wyjątku `compat` po swojej stronie. `quality` nie importuje `dashboard`: tożsamość właściciela czyta `doctor` przez `identity_findings`, a dostawcę zgłasza `cli` (zob. [Rejestr dostawców](#rejestr-dostawców-doctor-i-readiness)). Funkcje czytania planów, checkpointów, dokumentów i gita, których używa `workflow`, leżą niżej (`doctext`, `gitread`, `netaddr` w jądrze; `plan_text`, `plan_docs`, `waiting` w `workflow`), a Kokpit importuje je stamtąd. `dashboard_listen`, `dashboard_worktrees`, `dashboard_history`, `dashboard_plan_sources` i `dashboard_plans_api` oraz `plan_worktree_link` zostają płaskimi plikami w pakiecie `workflow`, bo czytają je `milestone_source`, `quality` i `status`. Stare nazwy `skillsync_workflow.dashboard_agents` … `skillsync_workflow.dashboard_token`, `skillsync_workflow.identity` i `skillsync_workflow.servers` są aliasami tych samych obiektów modułów w 2.11.x i 2.12.x; usunięcie najwcześniej w 2.13.0. Dawny moduł `skillsync_workflow.dashboard` aliasu nie ma, bo ta nazwa jest teraz pakietem: odczyt atrybutu dawnego modułu (np. `dashboard.build_status`) rzuca `AttributeError` ze wskazaniem `skillsync_workflow.dashboard.core`, a forma `from skillsync_workflow.dashboard import build_status` daje ogólny `ImportError` („cannot import name”) bez tej wskazówki, bo Python nie przekazuje komunikatu `__getattr__`; bez przekierowania (przekierowanie zmieniłoby po cichu cel `mock.patch`).

Moduły `projectcfg` i `hooksync` (pakiet `generator`) nie importują `cli`. `cli` przez 33 aliasy re-eksportuje ich nazwy (`cli.py:22-28`, w tym `expand_skills`, `claude_enabled`, `build_closure_hook_entry`); aliasy działają w 2.12.x i 2.13.x, usunięcie najwcześniej w 2.14.0. Nowy kod importuje z `projectcfg` i `hooksync`.

Pakiet `prototypes` też ma twardą granicę (`strict`, od 2.11.0) bez fizycznego podkatalogu: nie ma krawędzi w górę.

- Jądro (`kernel`) nie importuje żadnego wyższego pakietu, ani na poziomie modułu, ani leniwie. Skrypt sprawdza to jako `strict`
  (kod `1` przy krawędzi). Jądro nie ma wyjątku `compat`.
- Moduł `prototype_server.py` nie jest w jądrze: jest samodzielny (Python 3.8, sama biblioteka standardowa, działa po skopiowaniu
  jednego pliku). Blokady bierze z `locks.py` w pakiecie, a w kopii samodzielnej z bloku wygenerowanego z `locks.py`.
- Stan łącza logowania (`link_*`) i `WRITING_MARKER` zostają w `prototype_server.py`; `layers`, `boundary`, `feedback`,
  `milestone_tracker`, `status` (przez `_lock_module`) i `testing.test_events` biorą blokady z `locks`, nie z serwera prototypów.
- Zasady i kroki przy zmianie jądra: [development](development.md#jądro-bez-zależności-w-górę-strict).

### Rejestr dostawców `doctor` i `readiness`

`quality` (pakiet `workflow`) nie importuje `prototypes` ani `dashboard`. Ustalenia tych pakietów dostarczają funkcje zarejestrowane w `skillsync_workflow/contrib.py`:

- rodzaj `doctor`: `fn(ctx) -> [(poziom, ścieżka, powód)]`, wynik w kolejności `doctor` (prototypy w środku raportu, tożsamość i zespół na końcu);
- rodzaj `readiness`: `fn(root, manifest, plan) -> słownik bramki` (`status` PASS, FAIL lub BLOCKED, `missing`, `reason`), jak `prototype_gate`.

Rejestruje `cli.register_providers()` (`cli.py`): wywołuje ją `cli.main` i kod, który woła `quality` wprost; import rejestracji nie wywołuje jej.
Zarejestrowani są: `doctor` i `readiness` dla `prototypes`, `doctor` dla `dashboard`. Każda funkcja dostawcy importuje swój pakiet dopiero przy wywołaniu.

Warunek wyzwolenia liczy `quality`, bez importu pakietu:

- `prototypes` (`doctor`): manifest ma sekcję `prototype` albo istnieje katalog `docs/prototypes` (`quality.py:1454`);
- `dashboard` (`doctor`): istnieje magazyn tożsamości obok configu maszyny albo manifest prosi o zespół (`quality.py:1442-1443`, `:1734`);
- `prototypes` (`readiness`): plan ma linię bramki (`gate_lines.plan_has_gate_lines`) albo fazy UI (`quality.py:1862`).

Fail closed: gdy warunek jest spełniony, a dostawcy nie ma, `doctor` zgłasza błąd `gate_provider_missing` (`quality.py:1446-1448`), a `readiness` daje bramkę BLOCKED z `error: gate_provider_missing` i linią w `issues` (`quality.py:1863-1865`, `:1876-1877`). Brak dostawcy bez spełnionego warunku nic nie zmienia. Wyjątki: `readiness` z `ValueError` albo `OSError` daje BLOCKED z `gate_failed` (`quality.py:1869-1870`); w bloku poleceń `route`, `validate`, `doctor`, `readiness` i `review` wyjątki `OSError`, `ValueError`, `TypeError`, `KeyError`, `yaml.YAMLError` i `subprocess.SubprocessError` kończą raport BLOCKED z `reason`; inne wyjątki nie są zamieniane na raport (`quality.py:2090-2091`).

### Moduły `gate_lines` i `tool_detect`

- `gate_lines.py` (`workflow`) wykrywa linie bramki prototypu w nagłówku planu (przed pierwszym `## `): `Prototyp:` i `Bramka prototypu:`, a także linie z literówką lub zapisane punktorem, które odrzuca zamiast ignorować. Importuje tylko `common.file_lines`. `prototype.py` importuje te nazwy z niego.
- `tool_detect.py` (`workflow`) rozpoznaje komendę testów i jej opakowania z tabeli `data/test_tools.json` (schema 1, czytana raz; brak lub zły plik to `ValueError`). Importuje tylko bibliotekę standardową, więc każda warstwa może go importować. Opis reguł: [test-run](domain/test-run-rozpoznanie-narzedzia-i-liczniki-karmy.md).

Pełną listę komend (m.in. `agent-run`, `review-round`, `resources`, `plan-fresh`, `feedback`, `test-run`, `completion`) opisuje [cli](cli.md).

Zainstalowany pakiet zawiera wyłącznie `skillsync_workflow`; `skillsync-ctl` i `skillsync-windows.ps1` zostają skryptami checkoutu.

Generator nie zawiera treści organizacji. Wiedzę dostarczają warstwy, a generator je składa.

Osobno w `rust/` leży opcjonalny moduł natywny `skillsync_native` (sito linii skanera wycieków i maski sekretów);
`skillsync_workflow/linesieve.py` importuje go leniwie, a bez niego skaner i maska dają ten sam wynik w Pythonie ([rozwój](development.md#moduł-natywny-rust)).

## 2. Składanie warstw

Maszyna ma listę warstw w configu ([configuration](configuration.md)). Dobór warstw dla projektu idzie po ścieżce projektu
(`layer_rules`). Składanie tworzy jeden widok rozwiązanych plików (`LayerSet`), z którego korzystają wszystkie komendy. Przy `language: en` w configu maszyny do zestawu dochodzi warstwa tłumaczenia `core-en` z checkoutu rdzenia, a plik śledzony w repozytorium projektu dostaje zestaw wg klucza manifestu ([manifest](manifest.md#język-i-pliki-śledzone)).

### Kolejność i własność pliku

- Plik należy do warstwy, z której został rozwiązany. Późniejsza warstwa w kolejności `use` wygrywa, `core` jest pierwsza,
  `personal` ostatnia.
- Nowy plik w skillu trafia do warstwy ostatniego dostawcy `SKILL.md` (bez dołączonej warstwy tłumaczenia); nowy skill do `personal` (albo do wskazanej flagą warstwy).
- Komenda `push` zapisuje zmianę do właściciela pliku.

### Semantyka scalania

| Plik lub klucz | Semantyka |
|---|---|
| `skills/<n>/**` | per plik, późniejsza warstwa wygrywa; skill z dwoma dostawcami składany z symlinków |
| `instructions/<n>.md` | cały plik, późniejsza warstwa wygrywa; kolizja nazwy w dwóch warstwach = ostrzeżenie `doctor` |
| `instructions/_base.md`, `workflow/schema.json`, `workflow/benchmark.yaml`, `hooks/*` | tylko `core`; wyjątek: warstwa tłumaczenia może zastąpić `_base.md` (zob. „Model zaufania”) |
| `output-styles/*` | tylko `core` (style odpowiedzi Claude Code; instalacja tylko przy `claude.output_styles: true`) |
| `instructions/_base.d/*.md` | suma; kolejność: warstwy w `use`, potem nazwa pliku; każdy fragment w znacznikach `SKILLSYNC:FRAGMENT` z nazwą warstwy i pliku |
| `agents/<n>.md` | cały plik, późniejsza warstwa wygrywa |
| `codex.yaml` | mapy scalane głęboko; listy wykluczeń skilli to suma |
| `workflow/defaults.yaml` | mapy scalane, listy zastępowane; wyjątki: `validation.checks[]` i `guardrails.rules[]` łączone po `id`, `routing.rules[]`, `guardrails.checks[]` i `review.prototype[]` dopisywane z deduplikacją po treści |
| `workflow/projects/*.yaml`, `workflow/trackers/*.yaml` | cały plik, późniejsza warstwa wygrywa |
| `workflow/skill-catalog.yaml` z `.d/` | suma wpisów `skills` i `orgs`; kolizja klucza: późniejsza |
| `workflow/skill-profiles.yaml` z `.d/` | per profil suma list skilli z deduplikacją |
| `workflow/cause-keys.yaml` z `.d/` | suma kluczy i aliasów; kolizja aliasu między warstwami = błąd `layers check` |
| `workflow/lessons/index.yaml` z `.d/` | suma rekordów po `path` |
| `tools/index.yaml` | suma rekordów po `id` (bez `index.d/`); późniejsza warstwa zastępuje cały rekord, `supersedes` ukrywa rekordy niższych warstw; uszkodzony plik lub rekord jest pomijany z ostrzeżeniem `tools-index-invalid` |
| `NOTICE`, `CHANGELOG`, `README`, `layer.yaml`, `leakguard/` | nie są składane; należą do własnej warstwy |

### Model zaufania

Warstwa `org` nie nadpisuje elementów `core` (sprawdzeń, adapterów trackerów, ról, hooków, kluczy ról w `codex.yaml`
i istniejących plików skilli rdzenia, np. `skills/<n>/SKILL.md`) bez wpisu w `allow_override`. Kolizja bez zgody to błąd
`layers check`. Warstwa `personal` może nadpisywać. Warstwa jest kodem wykonywalnym (sprawdzenia i hooki), więc
podpinaj tylko źródła, którym ufasz. Przypięcie `ref` do taga ogranicza zmiany bez Twojej wiedzy.

Wyjątek: warstwa `org` z `translation_of: core` w `layer.yaml` i `translation: true` we wpisie warstwy w configu maszyny (zgoda
idzie z configu, sama deklaracja z repo warstwy nic nie zmienia) zastępuje teksty skilli, ról i instrukcji oraz `_base.md` bez
`allow_override`. Zasady: [domain/layers](domain/layers.md), sekcja „Warstwa tłumaczenia”.

### Zakaz symlinków w warstwach

Repo warstwy nie zawiera symlinków, junctions ani innych reparse points. Taki wpis to błąd `symlink-in-layer` w `layers check`
i w `leakcheck`. Odczyty generatora go pomijają. Symlinki tworzone przez generator w projektach i w cache kompozytów są dozwolone.

### Kompozyt skilla

Skill dostarczany przez co najmniej dwie warstwy jest składany w cache: `<cache>/composed/<skill>/<hash>`, gdzie katalog `<cache>` zależy od systemu (tabela w [configuration](configuration.md), sekcja „Katalogi danych i cache”).
Wpisy to symlinki do plików źródłowych, więc edycja w projekcie trafia do pliku właściciela. W trybie kopii w projekcie
zapisywany jest stan `.github/.skillsync-state.json` z bazą scalania per plik.

Nowy plik w kompozycie jest przy odbudowie i przy `push` przenoszony do właściciela po `leakcheck`. Gdy to niemożliwe, trafia do
katalogu `<hash>.orphans/`, którego generator nie usuwa; `layers check` go wypisuje. Nieużywane `<hash>` usuwa `link`.

## 3. Generowanie artefaktów per host

`link` buduje artefakty w projekcie w tej kolejności:

1. skille z listy `skills` (po rozwinięciu) do `.github/skills/<skill>` (symlink albo kopia);
2. `.github/copilot-instructions.md` z `_base` warstw i szablonu projektu;
3. `.cursor/rules/*`, gdy manifest ma sekcję `cursor`;
4. blok z treścią w `AGENTS.md` (tryb `agents`);
5. `CLAUDE.md` (w trybie `agents` tylko import `@AGENTS.md`), role, skille, hooki i ustawienia Claude Code, `.mcp.json`;
6. `.github/.gitignore`;
7. artefakty Codexa: `.agents/skills`, `.codex/*`, blok w `AGENTS.md`;
8. task `skillsync: link` w `.vscode/tasks.json`, gdy projekt ma `feature`;
9. wpis `.skillsync/` w `.gitignore`, gdy projekt ma `feature`.

Każdy krok respektuje `--dry-run` i jest idempotentny.

### Artefakty per host

Kolumna „właściciel” określa, co generator może nadpisać lub usunąć.

| Host | Artefakt | Źródło | Właściciel |
|---|---|---|---|
| Copilot | `.github/skills/<skill>` | `skills/<skill>` | tylko nasze wpisy (dowiązanie, junction, plik zapisany przez gita w miejscu dowiązania, kopia zapisana w stanie); nieaktualne są usuwane, kopia zmieniona lokalnie zostaje z ostrzeżeniem; wpis spoza stanu zostaje (`[warn] Keeping …`), a pod nazwą skilla z listy jest przejmowany tylko, gdy równa się źródłu (inaczej `[error]`, kod 1) |
| Copilot | `.github/copilot-instructions.md` | `_base` i szablon | wygenerowany, nie edytować |
| Claude Code | `CLAUDE.md` | nagłówek generatora, te same `_base` i szablon | ręczny plik bez nagłówka jest pomijany z ostrzeżeniem |
| Claude Code | `.claude/agents/<rola>.md`, `.claude/skills/<skill>` | role i skille | tylko zarządzane pliki; własne pliki zostają |
| Claude Code | `.claude/hooks/*.py`, `.claude/settings*.json` | kopie hooków; scalane wpisy Stop (zamknięcie planu), SessionStart, SubagentStop, PostToolUse (zob. „Hooki Claude Code”) i PreToolUse (zawsze: zakaz stopek i trailerów narzędzi AI w commitach, PR i zadaniach, kopia `attribution-patterns.json`; blokada trwałego usunięcia, `hooks.guard_delete`; granica publikacji, `hooks.publish_boundary`; blokada odczytu plików z sekretami, `hooks.guard_secrets`, z kopią `secret-files.json`; ostrzeżenie o gołych testach, `hooks.guard_tests`) oraz klucz `attribution` w `settings.local.json` (puste `commit` i `pr`) i blok reguł `Read(…)` na początku `permissions.deny` (zob. „Reguły dla plików z sekretami i zapis ustawień”) | scalane tylko własne wpisy i klucz, reszta pliku zostaje; kopia zapasowa przed zapisem; plik śledzony przez git nie jest zapisywany |
| Claude Code | `.mcp.json` | `.vscode/mcp.json` albo domyślny serwer (`chrome-devtools-mcp` w przypiętej wersji) | wyłączany `mcp: false`; wpis pod nazwą domyślną równy dawnemu domyślnemu jest podmieniany, każdy inny zostaje, ta sama konfiguracja pod inną nazwą nie jest dublowana; plik śledzony przez git nie trafia do `.gitignore` |
| Claude Code | `.claude/hooks/statusline.py`, wpis `statusLine` w `.claude/settings.local.json` | `library/hooks/statusline.py`; wpis wskazuje tę kopię | tylko przy `claude.statusline: true`; cudzy `statusLine` nie jest nadpisywany (`[warn]`); usuwany przy wyłączeniu, razem z kopią naszą (sygnatura `skillsync-managed` albo bajty biblioteki); edytowana kopia bez sygnatury zostaje; plik ustawień śledzony przez git nie jest zapisywany |
| Claude Code | `.claude/output-styles/karta.md` | `library/output-styles/karta.md` (tylko warstwa `core`) | kopia zarządzana, tylko przy `claude.output_styles: true`; usuwana tylko nietknięta albo zgodna z biblioteką i nieśledzona przez git; cudze pliki i dowiązania w katalogu nie są ruszane; `outputStyle` ustawia użytkownik |
| Codex | `.agents/skills/<skill>`, `.codex/agents/<nazwa>.toml` | skille i role | generowane |
| Codex | `.codex/config.toml`, `AGENTS.md` | tylko zarządzane bloki | reszta pliku zostaje; kopia zapasowa |
| Cursor | `.cursor/rules/*.mdc` | szablony i symlinki do `SKILL.md` | przy włączonych skillach każdy inny `*.mdc` w tym katalogu jest usuwany |
| VS Code | `.vscode/tasks.json` | task `skillsync: link` | tylko własny task; cudze taski zostają |

Obsługiwane hosty: Copilot, Claude Code, Codex i Cursor (plus VS Code dla taska `link`). Stan zapisuje `.github/.skillsync-state.json`.

### Tryb symlink i kopia

- Domyślnie generator tworzy symlinki. Gdy system ich nie pozwala, `sync.method: copy` albo `SKILLSYNC_NO_SYMLINK=1`
  wymuszają kopie.
- W trybie kopii przy kolejnym `link` porównywane są trzy strony: zmiana tylko w warstwie odświeża kopię; zmiana tylko
  lokalna zostaje; zmiana po obu stronach daje `[conflict]` i nic nie jest nadpisywane.
- `push` przenosi lokalne zmiany do właściciela. Kopii paska statusu i stylu (`statusline.py`, `karta.md`) `push` nie przenosi.

Windows: symlink wymaga trybu dewelopera albo uprawnień administratora. Gdy `link` nie może go utworzyć, wypisuje
`[warn] Symlinks unavailable (…); falling back to copy (Windows: enable Developer Mode)` i przechodzi na kopie ze stanem
w `.github/.skillsync-state.json`. Repo warstw nie zawierają symlinków (`symlink-in-layer`), więc ustawienie gita
`core.symlinks` nie wpływa na ich checkouty.

## 4. Przekazywanie warstw do procesów potomnych

Procesy potomne, które `skillsync` uruchamia sam (np. `quality` wywołuje `guard`), dostają warstwy jawnie w argumentach
`--layer ID=PATH`. Warstwy nie są przenoszone przez zmienne środowiskowe. Komendy projektu uruchamiane przez `validate`,
`guard` i `smart-test --run` nie dostają żadnych informacji o warstwach.

## 5. Stan i katalogi robocze

| Ścieżka | Zawartość | Git |
|---|---|---|
| `.github/.skillsync-state.json` | stan trybu kopii i plików pochodnych | ignorowany (`.github/.gitignore`) |
| `.skillsync/logs/<uuid>/` | logi `validate --run` i `smart-test --run` | ignorowany |
| `.skillsync/cache/smart-test/` | zapisany plan selekcji testów (nie wynik) | ignorowany |
| `.skillsync/runs/<run-id>.json` | punkty kontrolne przebiegu | ignorowany |
| `.skillsync/runs/<run-id>/checkpoints.md` | dziennik punktów kontrolnych przebiegu, czytany przez Kokpit i `plan-fresh` | ignorowany |
| `.skillsync/runs/<run-id>/agents.jsonl`, `.agents.lock` | dziennik uruchomień podumysłów (`agent-run`, `review-round`), zapisywany tylko przez orkiestratora; blokada zapisu | ignorowany |
| `.skillsync/runs/<run-id>/spec-review-N.md`, `code-review-<krok>-N.md` | raporty rund review (speca, planu, kodu) zapisane od razu po wyniku (`review-round`) | ignorowany |
| `.skillsync/runs/<run-id>/tests/<krok>/<n>.jsonl` | zdarzenia wyników testów kroku (`test-run`) | ignorowany |
| `.skillsync/runs/<run-id>/approvals.jsonl` | zgody użytkownika (jedno źródło: `approvals record`, serwer dashboardu, IDE); jedna linia JSON na zgodę, blokada `approvals.jsonl.lock` | ignorowany |
| `.skillsync/runs/<run-id>/docs/specs\|plans/`, `docs/.saved.json` | migawka speca i planu przebiegu (`spec snapshot`), sha ostatniego zapisu na parę (cel, plik) | ignorowany |
| `<archiwum>/<projekt>/<run-id>/specs\|plans/` | opcjonalne archiwum speców (`workflow.specs.archive`), tylko z manifestu projektu | poza repozytorium |
| `.skillsync/environments/`, `e2e/`, `claims/`, `upgrade/`, `providers/` | stan komend workflow | ignorowany |
| `.skillsync/hook-events.jsonl` | zdarzenia hooków Claude Code (`subagent-report`, `cli-unreadable`); zob. „Hooki Claude Code” | ignorowany |
| `.skillsync/feedback/` | szkice, podglądy i wyniki zgłoszeń (`skillsync feedback`); rekord: [domain/feedback-channel](domain/feedback-channel.md) | ignorowany |
| `.skillsync/card-alias` | znacznik sesji karty dyspozycji; zapisuje go karta, `feedback send` i `approve` odmawiają przy jego obecności | ignorowany |
| `.skillsync/dispatch/<run-id>.yaml` | stan dyspozycji; zapisuje go skill, generator tylko go ignoruje | ignorowany |
| `~/.cache/skillsync/composed/` | cache kompozytów; odtwarzalny | poza projektem |
| `<projekt>/.skillsync/prototype/users.json` | konta serwera prototypów (domyślnie) | ignorowany |
| `<root>/<slug>/questions.json` (`root` = katalog prototypów, `slug` = przebieg) | pytania do eksperta przebiegu; blokada `questions.json.lock` i `*.tmp` ignorowane | śledzony w gicie |
| `<root>/questions.json` (jeden plik projektowy zamiast plików przebiegów) | tylko do odczytu, dopóki `skillsync prototype question migrate` go nie przeniesie | śledzony w gicie, do usunięcia po migracji |

Stan w `.skillsync/` zapisuje się przez kontrolowane ścieżki: bez dowiązań i wyjścia poza projekt.

### Strażnicy zależne od gita przy `workflow.specs.tracked: false`

Spec i plan ignorowane przez git zmieniają wynik kilku konsumentów gita. Tryb nie zmienia odczytu plików przez `dashboard` i `status` (czytają drzewo robocze bez gita). Zmiany dotyczą:
- hook zamknięcia `library/hooks/check-closure.py`: lista planów z `git status --ignored` (wpisy `!!`); bez reguły zachowanie bez zmian;
- odbiór planu (`status.acceptance_pending`): przy `tracked: false` zamknięcie zgody zależy od `planState` wpisu, nie od `git show` ani `git log`; przy `tracked: true` odbiór rozstrzyga git; przycisk `CP`/`READY` porównuje wpis z `planState` ze statusem planu niezależnie od gita. Wpis `done` zamyka odbiór przy `tracked: false` tylko wtedy, gdy jego sha jest commitem repozytorium (`_commit_exists`);
- bramka testów (`testing/test_gate.py`, `work_tree_id`): reguła w `.gitignore` wyłącza spec i plan z identyfikatora drzewa; `TREE_EXCLUDES` bez zmian;
- polecenia z `--exclude-standard` (`runs.py`, `selection.py`, `common.py`, `security/leakguard.py`, `quality.py`): edycja speca i planu nie unieważnia odcisku wznowienia ani nie wymusza testów przy `Stop`; to zamierzone w trybie nieśledzonym;
- `doctor`: błędy i ostrzeżenia dla `workflow.specs` i śledzonych plików w `docs/specs` lub `docs/plans`.

Wykrywanie trybu i migawka: [domain/spec-store](domain/spec-store.md).

## 6. Granice

| Generator czyta | Generator zapisuje | Generator nie rusza |
|---|---|---|
| config maszyny, manifest projektu, checkouty warstw, pliki projektu | artefakty z sekcji 3, stan w `.skillsync/`, checkouty warstw przy `layers` i `pull`, zapis do właściciela przy `push` | pliki własne użytkownika w `.claude/` i `.agents/`, cudze hooki i taski, pliki projektów poza zarządzanymi artefaktami |

- Poza artefaktami z sekcji 3 (wraz z ich wpisami w `.gitignore`) generator zapisuje w repo projektu tylko stan z sekcji 5
  (`.skillsync/`, `.github/.skillsync-state.json`) i zarządzany blok w lokalnym katalogu hooków git (niżej).
- Poza projektem generator zapisuje tylko na jawne polecenie: `completion install` (pliki startowe powłoki), `attribution --user` (`~/.claude/settings.json`) oraz checkouty warstw przy `layers` i `pull`.
- Zapis do warstwy `core` wymaga jawnej zgody (`--to-layer core`).
- Hooki git generator dopisuje tylko do lokalnego katalogu hooków, w zarządzanym bloku. Gdy `core.hooksPath` wskazuje katalog
  śledzony w repo, generator odmawia i wypisuje instrukcję ręcznego wywołania.
- Strażnik wycieków działa przed zapisem do warstwy i przed publikacją: [security](security.md).

### Granica zapisu w projekcie

Jedno miejsce reguły: `skillsync_workflow/boundary.py`. Dotyczy `link`, `instructions`, `watch`, `pull`, `add`, `import` i `skills remove`, także z `--dry-run`; zapis stanu obejmuje też `push`.

- **BLOCKED projektu (kod 2).** Katalog zarządzany (`.github`, `.github/skills`, `.github/instructions`, `.claude` i jego `skills`, `agents`, `hooks`, `output-styles`, `.codex`, `.codex/agents`, `.agents`, `.agents/skills`, `.cursor`, `.cursor/rules`, `.vscode`), który istnieje (także jako wiszące dowiązanie) i rozwiązuje się poza projekt, blokuje cały projekt przed pierwszym zapisem; dotyczy także katalogów hostów wyłączonych w manifeście. `.github/skills` rozwiązujące się do innego katalogu niż własny (korzeń projektu, przodek, `.git`, inny katalog projektu) też. Pozostałe projekty biegu idą dalej. `add`, `skills remove` (także `--json`: `status: BLOCKED`) i `import` sprawdzają to przed zapisem manifestu; `link <ścieżka>` z dowiązanym `.github` bez manifestu też daje BLOCKED.
- **Odmowa zapisu (kod 1).** Cel każdego zapisu i usunięcia pod projektem (pliki generowane, każdy plik kopii skilla, manifest, stan, skrypty haków, ustawienia i ich kopie `*.skillsync-backup`, `.codex/config.toml`, `.gitignore`, `.mcp.json`, `tasks.json`) jest sprawdzany tuż przed operacją: sam cel (także wiszące dowiązanie) i rodzic po `realpath`. Cel poza projektem albo w `.git` projektu = `[error]` i odmowa tej operacji; reszta projektu się linkuje, a `link` kończy się kodem 1. Ścieżka ze stanu z `..`, bezwzględna albo z dyskiem jest odrzucana. Usunięcie samego wpisu-dowiązania (nie celu) jest dozwolone; dowiązany `AGENTS.md` zostaje w trybie bez zapisu.
- Dowiązania w katalogach nie-owned (np. `.agents/skills/<skill>` wskazujące poza projekt) zostają. Zapisy do warstw i cache kompozytów nie podlegają regule.
- Windows: dowiązaniem jest symlink i punkt reparse z tagiem name-surrogate (symlink, junction); inne punkty reparse (np. pliki chmurowe) to zwykłe pliki. Junction jest usuwany bez wchodzenia do celu.
- Granica: kontrola stoi tuż przed operacją, co zawęża, ale nie zamyka okna podmiany katalogu na dowiązanie w trakcie biegu ([security](security.md)).

### Hooki Claude Code

`link` zapisuje wpisy hooków do `.claude/settings.local.json` (ignorowany) i kopiuje skrypty do `.claude/hooks/`.
Scalanie wpisu jednego zdarzenia robi wspólna funkcja `hooksync.merge_entry` (używana przez closure, strażnika poleceń i trzy
nowe hooki). Zapis pomija śledzony przez git plik, błąd pliku daje `[warn]`, plik albo skrypt dowiązany poza projekt daje `[error]` i kod 1 (granica zapisu), a cudze wpisy i uprawnienia zostają.
Wszystkie hooki są fail-open (błąd nie blokuje sesji), poza jawnym `deny`.

| Zdarzenie | Skrypt | Tryb | Bramka manifestu | Domyślnie (feature/dispatch; plain) |
|---|---|---|---|---|
| `Stop` | `check-closure.py` | `--cli <argv JSON>` | `hooks.stop_closure` | `feature`: włączony; `dispatch` i pozostałe: wyłączony |
| `PostToolUse` `Agent\|Task` (timeout 5 s) | `check-closure.py` | `--cli <argv JSON>` | `hooks.plan_nudge` | `feature`: włączony; pozostałe: wyłączony |
| `PostToolUse` `Bash` (filtr `if: Bash(git commit *)`, timeout 5 s) i `UserPromptSubmit` (timeout 5 s) | `check-closure.py` | `--cli <argv JSON> --progress` | `hooks.progress_nudge` | `feature`: włączony; pozostałe: wyłączony |
| `Stop` z `--progress` (timeout 5 s) | `check-closure.py` | `--cli <argv JSON> --progress` | `hooks.progress_nudge: strict` | wyłączony |
| `PreToolUse` `Bash` | `guard-commands.py` | `--mode deny\|off`, `--tests warn\|off`, `--subagent-commit warn\|deny\|off`, `--publish-boundary deny\|off` z `--delivery pr\|direct` i `--base`, `--secrets deny` z `--secret-file` i `--secret-allow` | `hooks.guard_delete`, `hooks.guard_tests`, `hooks.subagent_commit`, `hooks.publish_boundary`, `hooks.guard_secrets` (`secret_files`, `secret_allow`) | `deny`, `warn`, `deny`, `deny`, `deny`; `off`, `off`, `off`, `deny`, `deny` |
| `PreToolUse` `Write\|Edit\|NotebookEdit` | `guard-generated.py` | `--mode warn\|deny\|off` | `hooks.guard_generated` | `warn`; `off` |
| `SessionStart` (`startup\|resume\|clear\|compact`, timeout 3 s) | `session-context.py` | `--cli <argv JSON>` | `hooks.session_context` | włączony; wyłączony |
| `SubagentStop` | `check-subagent-report.py` | `--mode warn\|off` | `hooks.subagent_report` | `warn`; `off` |

- `check-closure.py` czyta jedną zmienną środowiska, `SKILLSYNC_HOOK_BUDGET_SCALE` (liczba 1–5; zła wartość = 1), która mnoży oba terminy (`TOTAL_BUDGET`, `NUDGE_BUDGET`) i limit jednego wywołania gita. To mechanizm dla wolnych i obciążonych maszyn oraz testów: wpisy w ustawieniach mają stały `timeout` (10 s i 5 s), więc skala większa niż 1 wymaga zgodnego `timeout`. Żaden inny hak jej nie czyta; `guard-commands.py` po swoim terminie odmawia, a jej wartość nie zmienia tego terminu.
- Wpis `PostToolUse` skryptu `check-closure.py` zwraca modelowi przypomnienie (`additionalContext`): wolną pojemność, blokujące znaleziska `plan-fresh` i stan dziennika przebiegu (`checkpoints-missing`, `checkpoints-unreadable`, `checkpoints-silent`); nigdy nie blokuje (opis: [workflow](workflow.md)).
- `hooks.subagent_commit` to argument `--subagent-commit` strażnika `guard-commands.py`. `deny` działa tylko dla podumysłów
  (wywołanie z niepustym `agent_id` w payloadzie); sesja główna nie jest dotykana. `warn` działa po wykonaniu polecenia
  (ostrzeżenie trafia do modelu razem z wynikiem), więc nie jest granicą.
- `hooks.publish_boundary` to argumenty `--publish-boundary`, `--delivery` i `--base` strażnika (reguły: [security](security.md#granica-publikacji)).
  `--delivery` to `direct` tylko przy `delivery.mode: direct`, inaczej `pr`; `--base` z `delivery.base`, a bez niej z `origin/HEAD`
  repozytorium projektu (git szuka w górę). Przy `off` wpis nie ma tych argumentów; wpis bez nich działa bez granicy publikacji.
  `doctor` zgłasza dryf argumentów i złą wartość klucza.
- Odmowa `prototype accept … --chat` dla podumysła (akceptacja słowem) nie ma argumentu ani klucza manifestu: działa w każdym wpisie
  `guard-commands.py`, przed resztą haka i także przy wszystkich przełącznikach `off` (wtedy hak czyta wejście, zamiast od razu kończyć).
  Granice rozpoznawania: [security](security.md#akceptacja-prototypu-słowem).
- `session-context.py` wstrzykuje do kontekstu do 2000 znaków (projekt, `delivery.mode`, plan z `skillsync status --open-plan --json`; ze starszym CLI, który odrzuca opcję (kod 2, pusty stdout), pełny `skillsync status --json` w pozostałym budżecie,
  liczba ostrzeżeń `subagent-report`, jedna linia, gdy `status` zgłasza niezlinkowane skille claude: `linkage_status` w `skillsync_workflow/linkage.py`,
  ta sama funkcja zasila zbiorczy błąd `doctor`, pola `route` i `status` oraz wiersz na stderr; hak instaluje `link`, więc świeży klon go nie ma). Limit czasu CLI: 2 s (cały hak: 3 s). Bez wyniku nie ma sekcji planu, a jedna linia to mówi (`did not finish in time` albo `failed`) i każe uruchomić `skillsync status`; limit znaków tej linii nie usuwa. Bez `--cli` hak nic o planie nie mówi.
- `guard-generated.py` rozpoznaje pliki generowane tylko jawnymi regułami (wzorce `.claude/agents|skills`, `.agents`,
  `.codex`, `.github/copilot-instructions.md`, `.github/skills|agents`, dowiązania do warstwy, blok Codex w `AGENTS.md`,
  `CLAUDE.md` z markerem `SKILLSYNC:BASE-END`, nagłówek „Generated by skillsync”).
- `check-subagent-report.py` zapisuje zdarzenia `subagent-report` do `.skillsync/hook-events.jsonl` (w `.gitignore` projektu); `check-closure.py` dopisuje tam zdarzenie `cli-unreadable` (raz na sesję, bez treści), gdy jego `--cli` jest podany, ale nieczytelny;
  czyta je `doctor` i `session-context` (okno 14 dni, ostatnie 500 linii).
- `doctor` porównuje zainstalowane wpisy z tym, co zapisze `link` (część stała: skrypt, tryby, matcher, `timeout`,
  interpreter; argv CLI tylko gdy wskazuje nieistniejącą ścieżkę).
- Przy `claude: false` `link` usuwa nasze wpisy hooków (closure, strażnik poleceń i trzy nowe hooki; wpis Stop testów ze `settings.json` i jego skrypt zostają), blok reguł dla plików z sekretami oraz nasze skrypty; cudze zostają.

### Reguły dla plików z sekretami i zapis ustawień

Treść i granice blokady: [security](security.md#pliki-z-sekretami). Lista wzorców `skillsync_workflow/data/secret-files.json` jest jedynym źródłem reguł hosta i danych haka (`.claude/hooks/secret-files.json`; przy `off` nie jest kopiowana, a usuwana dopiero, gdy żaden zainstalowany wpis jej nie wymaga). Argumenty haka: `--secrets deny`, potem powtarzane `--secret-file` i `--secret-allow`; przy `off` wpis nie ma żadnego z nich.

**Blok i jego własność.** Blok w `permissions.deny` to znacznik `Read(//skillsync-secrets/begin)`, reguły (bez powtórzeń) i znacznik `Read(//skillsync-secrets/end)`; ścieżki znaczników nie istnieją. Zależy wyłącznie od manifestu, a własność jest zapisana w tym samym pliku, bez osobnego rejestru. Nasz blok to blok wiodący (znacznik początku na pozycji 0 i pierwszy po nim znacznik końca, bez innego znacznika między nimi), a gdy go nie ma, jedyna czysta para (dokładnie jeden początek i jeden koniec, w tej kolejności). Każdy inny znacznik jest zabłąkany: nie wyznacza niczego do usunięcia, `link` ostrzega, a `doctor` zgłasza problem.

| `permissions.deny` | `deny` | `off` albo `claude: false` |
|---|---|---|
| jest nasz blok | nowy blok na pozycji 0; wpisy z odcinka, których generator nie potrafi wytworzyć, trafiają za blok z ostrzeżeniem (z liczbą reguł `!` wśród nich) | w jednym zapisie usuwane są odcinki, dopóki któryś jest „naszym blokiem”; obce wpisy zostają, puste `deny` i `permissions` znikają |
| nie ma naszego bloku | blok wstawiany na pozycję 0 | bez zmian |

Reguły spoza bloku, ich kolejność i inne klucze zostają. Wynik równy zastanemu nie powoduje zapisu. Blok i argumenty haka zmieniają się w jednym zapisie; osobny krok `link` obsługuje przypadek bez skryptu haka i `claude: false`. Reguła o kształcie generatora wpisana ręcznie między znaczniki zostanie usunięta; ręczną zmianę bloku `link` naprawia, a `doctor` wcześniej zgłasza. `permissions` albo `deny` o złym typie, ustawienia śledzone przez git albo błędna lista wzorców w paczce: ostrzeżenie, reguły nietknięte.

**Zapis `settings.local.json`** (każdy zapis generatora: haki, `statusLine`, blok):

1. kontrola granicy zapisu dla pliku, kopii i celu dowiązania;
2. wzorzec `settings.local.json.skillsync-tmp*` w `.claude/.gitignore` (dopisywany tylko w projekcie, którego plik ustawień generator zapisuje);
3. pytanie do gita: plik tymczasowy musi być ignorowany. Poza drzewem roboczym gita warunek nie obowiązuje. Brak gita, każdy inny jego błąd, nieignorowany plik tymczasowy albo nieudany wpis w `.gitignore` wstrzymują zapis z ostrzeżeniem;
4. kopia `settings.local.json.skillsync-backup`;
5. zapis atomowy: plik tymczasowy `settings.local.json.skillsync-tmp-<losowy przyrostek>` (pełna kopia ustawień, także `env`) powstaje z `O_CREAT|O_EXCL` w katalogu celu, dostaje uprawnienia oryginału i zastępuje cel przez `os.replace` (na Windows z ponowieniem przy chwilowej odmowie). Przerwanie przed zamianą zostawia oryginał bez zmian.

Plik tylko do odczytu nie jest podmieniany. Dowiązany plik ustawień zostaje dowiązaniem: zamieniany jest jego cel, jeśli przechodzi kontrolę granicy i nie jest śledzony przez git. Każdy `link` usuwa resztki plików tymczasowych starsze niż minuta (tylko zwykłe pliki i dowiązania, bez śledzonych).

`doctor` raportuje: stan blokady (w wierszu aktywnego haka), błędną wartość kluczy i zbyt szeroki wyjątek, brak lub rozjazd bloku, blok przy wyłączonej blokadzie, zabłąkane znaczniki, reguły przed blokiem, reguły `!` za blokiem w tym samym pliku, w `.claude/settings.json` i w ustawieniach użytkownika, projekt w podkatalogu repozytorium, rozjazd argumentów haka i kopii listy wzorców. Brak albo błąd listy wzorców (w paczce lub obok haka) i kopia bez wzorców, które obowiązują, to `error`; pozostałe to ostrzeżenia. Rozjazdy bloku, znaczniki i argumenty zgłasza także przy `claude: false`.

### Pasek statusu i styl (`claude.statusline`, `claude.output_styles`)

Oba klucze są opt-in (domyślnie `false`). Bez nich `link` nie zapisuje ani nie czyta niczego z tej części.

- `link` kopiuje `library/hooks/statusline.py` do `.claude/hooks/statusline.py` i dopisuje do `.claude/settings.local.json`
  wpis `statusLine` (`refreshInterval` 15), który wskazuje tę kopię po ścieżce projektu. Generator nie ustawia `outputStyle`.
- Cudzy `statusLine` w `.claude/settings.local.json`, `.claude/settings.json`, `~/.claude/settings.json` albo
  `$CLAUDE_CONFIG_DIR/settings.json` (gdy zmienna jest bezwzględna), `disableAllHooks: true` w którymkolwiek z nich albo
  nieczytelny plik ustawień: `link` nie zapisuje wpisu i wypisuje `[warn]` z nazwą pliku. Gdy nasz wpis już istnieje, usuwa
  go wraz z kopią skryptu, z tym samym `[warn]`. Plik śledzony przez git nie jest zapisywany.
- Wyłączony klucz (`claude.statusline`, `claude.output_styles`) albo `claude: false` usuwa nasz wpis `statusLine`, kopię
  `statusline.py` (tylko naszą: z sygnaturą `skillsync-managed: hooks/statusline.py` w pierwszych 2 KiB albo bajt w bajt z biblioteką; wpis uznajemy za nasz, gdy kopia jest nasza albo wpis ma dokładnie kształt zapisywany przez `link`) i kopię
  `.claude/output-styles/karta.md` (tylko nietkniętą albo zgodną z biblioteką i nieśledzoną przez git). Obce pliki zostają.
- Styl `karta.md` (tylko warstwa `core`) jest kopią zarządzaną w `.claude/output-styles/`. Cudzy plik albo dowiązanie pod
  tą nazwą nie jest zastępowane (`[warn]`).
- Granice, pułapki i ręczna próba: [domain](domain/statusline-i-output-styles.md), [development](development.md).

## 7. Prototypy

Komenda `prototype` tworzy klikalne prototypy HTML w repo projektu. Serwer wspólnych komentarzy jest samodzielnym modułem
bez zależności od PyYAML i bez importów z generatora. Kierunek zależności: moduł prototypów korzysta z serwera, nigdy odwrotnie.
Blokady plików serwer bierze z jądra (`locks.py`), gdy działa w pakiecie; jako pojedynczy plik ma ich kopię w bloku generowanym
(`scripts/sync_proto_locks.py`, test równości). Szczegóły: [development](development.md#blok-generowany-blokad).
Ten sam serwer obsługuje pytania do eksperta: klasa `QuestionsStore` (dziennik `<root>/<slug>/questions.json`, jeden na przebieg, ta sama blokada
pliku i zapis atomowy co `comments.json`; `PrototypeApp.questions_store(slug)` daje magazyn przebiegu), trasy `/_api/v1/questions*` i
`/_api/v1/prototypes/<slug>/questions*`, strona `/_experts` i `/_experts/<slug>`; po stronie generatora `prototype question …` (`prototype.py`)
czyta pliki przebiegów bez serwera, a `migrate` i `purge` pracują na nich pod blokadą pliku. Opis: [prototypes](prototypes.md#pytania-do-eksperta), rekord: [expert-questions](domain/expert-questions.md).

