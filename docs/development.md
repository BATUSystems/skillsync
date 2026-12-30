# Rozwój generatora

Instrukcja zmieniania `skillsync` i pakietu `skillsync_workflow/`: środowisko, testy, kontrole składni, bezpieczne próby na
projekcie testowym, usługa watch, Windows i pułapki. Czytaj przed pierwszą edycją kodu.
Zasady udziału zewnętrznego (zgłoszenia, `leakcheck` przed PR): [CONTRIBUTING](../CONTRIBUTING.md).

## Układ repo

| Element | Rola |
|---|---|
| `skillsync` | wrapper uruchamiający pakiet z checkoutu (skrypt bez rozszerzenia) |
| `skillsync_workflow/` | pakiet generatora: polecenia w `cli.py`, komendy workflow (źródłem prawdy jest tabela `COMMAND_MODULES` w `__init__.py`; rejestruje je `register_subcommands` w `cli.py`; `__init__.py` nie importuje żadnego modułu pakietu), `selfcmd.py` |
| `skillsync-ctl` | sterowanie usługą watch (bash, tylko Linux) |
| `skillsync-windows.ps1` | bootstrapper dla Windows |
| `tests/` | testy `unittest` i zasoby testowe (`tests/fixtures/`, `tests/e2e/prototype/`) |
| `tools/claude-headless/` | wspólny rdzeń opakowań `claude` i zadania nieinteraktywne `claude -p` (audyt wydania, dryf dokumentacji), patrz „Zadania nieinteraktywne” |
| `tools/claude-eval/` | opakowanie `plugin eval` Claude Code dla skilli biblioteki i przypadki eval (`evals/`), patrz „Eval zachowania skilli” |
| `tools/d28/` | narzędzie pomocnicze do porównywania plików (podobieństwo rezydualne po odjęciu źródeł kontraktu), uruchamiane ręcznie |
| `scripts/` | skrypty kontrolne i pomocnicze CI oraz wydań (`check_skips.py`, `check_release.py`, `check_wheel.py`, `check_core_en.py`, `merge_modules.py`, `ci_plan.py`, `ci_shards.py`, `platform_sensitive.py`, `smoke.sh`/`smoke.ps1`, `windows_shim_check.py`, generatory `sync_renderer_defaults.py`, `sync_proto_i18n.py` i `sync_proto_locks.py`, `record_loads.py`); `import_graph.py` i jego mapa pakietów `packages.yaml` (patrz „Granice pakietów”) |
| `rust/` | opcjonalny moduł natywny `skillsync_native` (PyO3, maturin): osobny pakiet z sitem linii skanera wycieków i maski sekretów; produkt importuje go leniwie i działa bez niego; patrz „Moduł natywny (`rust/`)” |
| `library/` | warstwa `core`: skille, role, instrukcje i workflow rdzenia |
| `layers/core-en/` | warstwa tłumaczenia `core-en` (angielskie przekłady biblioteki), patrz „Tłumaczenie biblioteki” |
| `docs/` | dokumentacja użytkownika (ta strona i pozostałe) |

## Środowisko

- Python 3.11 lub nowszy (`tomllib`) i PyYAML. Testy używają wyłącznie `unittest`, bez pytest, żeby działały na Windows bez dodatkowych instalacji.
- Kod poleceń leży w `skillsync_workflow/cli.py`; testy importują go przez `tests/cli_module.py`. Plik `skillsync` to tylko
  wrapper (bez PyYAML kończy się komunikatem `PyYAML is required`).
- Uruchamianie z drzewa źródeł: `./skillsync ...` w katalogu repo albo `python3 -m skillsync_workflow ...`.
- Artefakty, które wywołują Skillsync (zadanie VS Code, launchery, hooki strażnika, `{skillsync}` w poleceniach), dostają
  postać z `selfcmd.self_argv()`: z checkoutu `python <checkout>/skillsync`, z pakietu `python -P -m skillsync_workflow`.
  Po przeniesieniu checkoutu uruchom `skillsync link` w projektach.

Instalacja deweloperska: `uv tool install -e .`. Jeśli `~/.local/bin/skillsync` jest już dowiązaniem, usuń je przed instalacją (inaczej uv odmówi nadpisania), potem sprawdź `which skillsync`.

## Moduł natywny (`rust/`)

`rust/` to osobny pakiet `skillsync-native` z modułem `skillsync_native` (PyO3, abi3 od Pythona 3.11). Moduł ma klasę `Sieve` (zestaw literałów),
funkcję `sieve(text, spec)` (sito linii skanera wycieków i maski sekretów, opisy niżej) i stałą `ABI_VERSION`. Pakiet `skillsync` nie zależy od modułu,
nie zabiera go do sdist ani koła i nie instaluje go; do pracy nad generatorem i do testów Rust nie jest potrzebny, a bez modułu
skaner i maska dają ten sam wynik, tylko wolniej.

Narzędzia (instalacje w katalogu użytkownika):

| System | Linker i narzędzia systemowe | Rust | Stan opisu |
|---|---|---|---|
| Linux | `gcc` albo `clang` z pakietów dystrybucji | `rustup` ≥ 1.28 z pakietu dystrybucji albo ze strony rustup.rs | budowa i import sprawdzone lokalnie |
| macOS | `xcode-select --install` | `rustup` ze strony rustup.rs | niesprawdzone lokalnie; build sprawdza CI |
| Windows | Visual Studio Build Tools z „Desktop development with C++” | `rustup-init.exe` ze strony rustup.rs, toolchain MSVC | niesprawdzone lokalnie; build sprawdza CI |

Wersję toolchaina przypina `rust/rust-toolchain.toml`, a `rustup` czyta ten plik tylko od katalogu bieżącego w górę, więc
polecenia uruchamiaj w `rust/` (`rustup toolchain install` bez nazwy wersji wymaga rustup ≥ 1.28). `maturin` instaluje się
w wersji z `rust/pyproject.toml`, tu w osobnym venv. Blok dla bash (Linux, macOS):

```bash
cd rust
rustup toolchain install                       # wersja z rust-toolchain.toml
cargo fmt --check && cargo clippy --locked -- -D warnings
PYO3_PYTHON=python3 cargo test --locked             # testy jednostkowe Rust (nie biegną w CI; sprawdzone na Linuksie)
python3 -m venv /tmp/maturin && /tmp/maturin/bin/pip install maturin==1.16.0
/tmp/maturin/bin/maturin build --release --locked -i python3 --out dist
python3 -m venv /tmp/native && /tmp/native/bin/pip install dist/*.whl
/tmp/native/bin/python -I -c 'import skillsync_native'
```

Na Windows ten sam blok jest przeznaczony dla Git Bash (niesprawdzone lokalnie), z `python` zamiast `python3`, `Scripts/`
zamiast `bin/` w venv i katalogami venv pod `$TEMP` zamiast `/tmp`. `rust/target/` i `rust/dist/` są ignorowane przez git.

Reguły: `Cargo.lock` jest śledzony, a build idzie z `--locked`; zmiana wersji PyO3, maturina lub toolchaina to jawny commit
(`tests/test_skillsync_native_scaffold.py` trzyma wartości). Każde użycie modułu w produkcie ma zapasową implementację w Pythonie
i test różnicowy obu; moduł importuje się tylko leniwie, w jednym miejscu (`skillsync_workflow/linesieve.py`).

### Sito linii skanera wycieków

`skillsync_workflow/linesieve.py` łączy skaner (`security/leakguard.py`) z modułem. Sito dostaje tekst i listę literałów (ASCII, bez
rozróżniania wielkości liter) i zwraca numery linii, które mogą zawierać trafienie; o trafieniu nadal decyduje `re` na każdej takiej
linii. Sito niczego więc nie rozstrzyga, tylko pomija linie bez żadnego literału: skan daje ten sam wynik z modułem i bez niego.

- Literały: wbudowane reguły (`leakguard-patterns.yaml`, `attribution-patterns.json`) mają pole `prefilter`: literał, który jest podciągiem
  każdego trafienia reguły. Literały tożsamości (`TermMatcher.sieve_literals`) wyprowadza kod. Sito działa na sumie literałów wszystkich
  reguł; reguła bez `prefilter` (wzorzec projektu albo celu, pole jest czytane tylko z plików generatora) wyłącza sito dla całego skanu.
- Linia z jakimkolwiek znakiem spoza ASCII zawsze przechodzi dalej (sito nie składa wielkości liter Unicode). Skaner zawsze tak działa.
  `LineSieve.candidates(…, non_ascii=False)` tych linii nie dokłada; wolno jej użyć tylko temu, kto wcześniej odrzucił każdy tekst ze znakami
  U+0130, U+0131, U+017F i U+212A (`re` z `(?i)` utożsamia je z literami ASCII). Wyłącza tylko dosłowne `False`. Odpowiedź modułu jest
  sprawdzana przed użyciem (wersja `ABI_VERSION`, zakres i porządek numerów), a przy budowie sita moduł odpowiada na znane pytanie (tekst
  ze wszystkimi rodzajami końca linii, pustą linią i wielką literą; zła odpowiedź = moduł nie pasuje); skan samych commitów sita nie buduje.
- `SKILLSYNC_NATIVE`: puste albo brak (auto) = sito, gdy moduł jest zainstalowany i pasuje, a każda awaria cicho wraca do pełnego
  skanu; `0` = bez sita; `1` = moduł wymagany: brak, zła wersja, wyjątek albo odpowiedź niepoprawna to `BLOCKED` (nie ciche
  wycofanie); inna wartość to też `BLOCKED`. `1` obowiązuje tylko tam, gdzie sito da się zbudować, więc samo `1` nie dowodzi użycia modułu
  (dowodzą tego testy z kołem, np. `test_the_required_mode_builds_a_sieve`). Tryb wymagany i `BLOCKED` dotyczą tylko skanera; maska przy każdej
  z tych wartości i awarii działa dalej ([sito okien](#sito-okien-maskowania)).
- Moduł instaluje się do tego samego środowiska co `skillsync` (`pip install` koła z `rust/dist/`, patrz wyżej); `skillsync` go nie
  instaluje ani nie aktualizuje.

### CI modułu (workflow `rust-wheel`)

Workflow buduje, nic nie publikuje i nie jest wymaganą kontrolą. Działa w pull requestach i po pushu do `main` przy zmianie
`paths`: `rust/**`, samego workflow, `skillsync_workflow/linesieve.py`, `skillsync_workflow/security/**`, obu plików wzorców i testów
sita (`tests/test_skillsync_native_sieve.py`, `tests/test_skillsync_linesieve*.py`) i strażnika (`tests/test_skillsync_leakguard*.py`,
`tests/test_skillsync_leakcheck_text.py`) oraz maskowania (`common.py`, `secret_words.py` i `mask_sieve.py` w `skillsync_workflow/`,
`tests/redact_reference.py`, `tests/perfpy_reference.py`, `tests/test_skillsync_redact*.py`; bez `machine_config.py` i `oserrors.py`, które `common.py`
importuje, bo nie wpływają na wzorce maski); tagi `v*` uruchamiają go zawsze, bo GitHub nie
liczy filtrów ścieżek dla tagów. Joby:

- `wheel (<system>)`: sprawdzenie przypiętego toolchaina, format i lint (`cargo fmt --check`, `cargo clippy -D warnings`), koło
  (`maturin build`), instalacja w czystym venv i `import skillsync_native` tego samego koła na Pythonie 3.11 i 3.13; koło jest
  artefaktem `rust-wheel-<system>` (7 dni). Testy jednostkowe Rust
  (`cargo test`) w CI nie biegną: uruchamia się je lokalnie (blok wyżej), zachowanie sita sprawdzają testy Pythona z kołem;
- `differential (<system>, Python <wersja>)`: to samo koło obok produktu, testy sita z `SKILLSYNC_NATIVE=1` (`test_skillsync_native_sieve`,
  `test_skillsync_linesieve`, `test_skillsync_linesieve_native`) i maskowania (`test_skillsync_redact_differential`, `test_skillsync_redact_linear`,
  `test_skillsync_redact_sieve`, `test_skillsync_redact_native`; testy maski sprawdzają też licznikiem, że linie znalazło koło, a nie zapasowy wariant),
  trzy systemy i Python 3.11 oraz 3.13; **zero pominiętych testów**
  jest warunkiem zaliczenia (kontrola w osobnej linii kroku, a `tests/test_skillsync_native_scaffold.py` pilnuje, żeby nie zniknęła);
  najpierw, w osobnym kroku tego jobu, zestawy strażnika (`test_skillsync_leakguard_differential`, `test_skillsync_leakguard`, `_cli`, `_reader`, `_smoke`,
  `test_skillsync_leakcheck_text`) biegną z kołem (`1`) i bez niego (`0`): oba przebiegi zielone i te same pominięte testy (pominięcia są
  tam systemowe: brak zsh, brak dowiązań), inaczej job pada; timeout jobu 40 min;
- `checksums (<system>)`: sumy SHA256 kół (z LF, jeden plik na system, artefakt `rust-wheel-sha256-<system>`), do dołączenia do wydania
  przez właściciela; sumy są bez podpisu, więc dowodzą tylko, że pobrane koło jest tym z CI.

Koło nie trafia do wydania samo; załączenie go i sum to osobny krok właściciela.

Po zmianie wzorców wbudowanych kopia skryptu hooka w projekcie jest nieaktualna: `doctor` ostrzega „differ from the generator data
(outdated copy)” i podaje `skillsync link`; ostrzeżenie znika po `link`, a kopia z dawnej wersji nie osłabia wtedy zakazu.

## Sito okien maskowania

`skillsync_workflow/mask_sieve.py` ogranicza etapy maski (`common._run_stages`) do okien wokół słów wyzwalających; co wyłącza sito i dlaczego,
opisuje [security](security.md). Pełny przebieg i okna używają tych samych etapów, drugiej kopii potoku nie ma.

- **Wyszukiwanie linii** ma dwa warianty o tym samym wyniku; etapy, okna i bezpiecznik są wspólne. Gdy `skillsync_native` jest zainstalowany
  i pasuje, jedno sito z literałami wszystkich reguł (na proces) zwraca linie z którymkolwiek z nich, a Python wybiera linie danego etapu. Inaczej
  Python szuka literałów w całym tekście.
- **`SKILLSYNC_NATIVE`**: puste = moduł, gdy jest; `0` = Python; `1` też nie wymaga modułu: jego brak, zła odpowiedź, wyjątek oraz wartość spoza
  listy dają wariant Python, a `redact` nie rzuca. Sito powstaje raz na proces, więc po zmianie zmiennej albo modułu w teście wołaj
  `mask_sieve.reset()`.
- **Okno**: linia (podział `str.splitlines()`) spełniająca warunek etapu i po jednej linii z obu stron; okna, które się stykają, są łączone. Okno
  rośnie w dół, dopóki jedna z dwóch ostatnich linii jest pusta albo kończy się słowem etapu (`Rule.words`), cudzysłowem, `=` lub `:`.
- **Zmiana wzorca etapu** zmienia jego skrót (`pin`), więc sito wyłącza się dla wszystkich tekstów, a test katalogu jest czerwony. Najpierw sprawdź,
  czy wyzwalacze, warunek linii i słowa rozszerzenia nadal pasują do wzorca, i dopiero potem wpisz nowy skrót do `RULES`. Skrót obejmuje wzorce i literały, a nie kod funkcji ani listy nazw (np.
  `_mask_value`, `WORKDIR_NAMES`): ich zmiana sita nie wyłącza i łapią ją tylko testy różnicowe.
- **Wzorzec testów** `tests/redact_reference.py` to kopia maski z ustalonego commita, wycięta przez `tests/make_redact_reference.py`; nie edytuj jej
  ręcznie. Celowa zmiana reguł maski wymaga nowego zamrożenia, z decyzją w planie. Generator nie przyjmie commita, który zawiera sito: `_redact`
  i `_mask_text` wołają tam funkcje spoza listy `NAMES` (`_scope_memory`, `_redact_string`, `_run_stages`), więc kończy się błędem. Najpierw trzeba go
  zmienić tak, żeby składał potok bez sita i bez pamięci zakresu; samo dopisanie tych nazw wciągnęłoby sito do wzorca.
- **Testy**: `test_skillsync_redact_differential` (korpus `docs/` i przypadki losowe z ziarnem w logu), `test_skillsync_redact_sieve` (katalog,
  okna, bezpiecznik), `test_skillsync_redact_linear` (wrogie wejścia, koszt liniowy). Krótkie teksty idą przez sito tylko po ustawieniu w teście
  `mask_sieve.THRESHOLD = -1`.
- **Liczniki** `mask_sieve.COUNTS` (ustawia je test) mówią, ile tekstów przeszło sitem, ile pełnym przebiegiem i z jakiego powodu oraz ile było
  błędów i ile wyszukań linii zrobił moduł natywny (`finder/native`), a ile Python (`finder/python`).
  Bez nich test różnicowy byłby zielony także wtedy, gdy sito nigdy nie działa.

## Testy

```bash
python3 -m unittest discover -s tests -p 'test_skillsync*.py'      # pełny zestaw
python3 -m unittest tests/test_skillsync_dispatch.py               # jeden plik
python3 -m unittest tests.test_skillsync_dispatch.ExpandSkillsTests # jedna klasa
python3 -m py_compile skillsync skillsync_workflow/*.py skillsync_workflow/dashboard/*.py skillsync_workflow/security/*.py skillsync_workflow/testing/*.py skillsync_workflow/testing/test_adapters/*.py             # składnia Pythona
bash -n skillsync-ctl                                               # składnia skryptu
```

Po każdej zmianie Pythona uruchom `py_compile`, po zmianie `skillsync-ctl` uruchom `bash -n`. Każda zmiana zachowania wymaga testu;
nie osłabiaj asercji, żeby dopasować je do błędu.

**Testy maski a sekrety maszyny.** Test, który czyta listę sekretów środowiska (`_environment_secrets`, `masking_secrets`, `_environment_items`, `_windows_environment`)
albo pamięć za nią (`_SECRETS_MEMO`, `_ENVIRONMENT_BLOCK`, lista i pamięć zakresu `_SECRETS_SCOPE`), biegnie w czystym środowisku: `setUpModule` albo `with` z `secret_env.clean_environ()` (`tests/secret_env.py`),
a własne `patch.dict(os.environ, …)` tylko wewnątrz niego. Asercja (każde `assert*`, `fail`, `subTest`, `print`, instrukcja `assert`) nie może wypisać tej listy przy porażce:
`assertTrue(x in found, 'opis bez wartości')` albo liczby, nigdy `assertIn`/`assertEqual` na samej liście ani na wartościach z niej (także po pętli, `join` czy kopii).
W każdym module testów asercja nie bierze całego `os.environ` (`assertNotIn('X', os.environ)` wypisuje środowisko): `assertFalse('X' in os.environ, '…')`.
Pilnuje tego `tests/test_skillsync_secret_test_hygiene.py` w modułach, które czytają listę; wyjątek tylko znacznikiem z powodem w nawiasie: `# secrets-guard: clean (<dlaczego>)`
przy patchu w środowisku wyczyszczonym przez wywołującego, `# secrets-guard: no values (<dlaczego>)` przy asercji, która wypisuje tylko nazwy, liczby albo atrapy testu. Strażnik czyta drzewo składni: śledzi nazwy w funkcji (także `:=`, `x: T =`, `acc.extend(...)`,
alias `eq = self.assertEqual`) i atrybuty `self.<nazwa>` w całym module, ale nie wartości przekazane przez inne funkcje ani moduły.
Pozostałe testy maski (np. `redact_shapes`, `redact_linear`) biegną na prawdziwym środowisku, ale sprawdzają wynik `redact`, w którym nie ma sekretów środowiska spoza wejścia.
Mutanty maski uruchamiaj przez `env -i` z minimum zmiennych.

### Wywołania CLI w procesie testu

Test może wywołać `skillsync` w swoim procesie (`run_cli` albo `skillsync_cli` z `tests/cli_inprocess.py`) zamiast w podprocesie.
Oszczędza to start interpretera i import pakietu przy każdym wywołaniu; wynik (kod, stdout, stderr) jest taki sam jak w podprocesie,
a stan procesu (katalog, środowisko, `sys.argv`, `sys.path`, strumienie, obsługa sygnałów, filtry ostrzeżeń, moduły spoza pakietu)
jest przywracany po każdym wywołaniu, także po wyjątku.

- **W procesie** wolno tylko polecenia z zamkniętej listy `IN_PROCESS_COMMANDS` w `tests/cli_inprocess.py`. Wpis to nazwa polecenia
  albo polecenie z podkomendą: `leakcheck`, `attribution`, `resources`, `leakguard` (polecenia pilotażu), `milestone tracker`,
  `milestone list`, `milestone show`, `milestone graph`, `milestone check`, `status`, `dashboard show`. `dashboard serve` i `tracker`
  (wykonuje polecenia z deskryptorów) są poza listą. Inne polecenie przez `skillsync_cli` daje `ValueError`.
- **Deskryptory i stdout.** Polecenia pilotażu nie przekierowują deskryptorów 1 i 2: proces potomny, który pisze wprost na deskryptor,
  pisze na deskryptor procesu testu. Pozostałe polecenia z listy (`CAPTURED_COMMANDS`) działają z `like_child=True`: deskryptory 1 i 2
  idą na czas wywołania do plików, a zapis wprost na nie (także z kodu C) trafia do stdout i stderr wyniku. Pamięci ostrzeżeń „raz na
  proces” (`ONCE_PER_PROCESS`) są na czas wywołania puste, jak w nowym interpreterze. Stdout w `skillsync_cli` ma domyślnie
  `backslashreplace`; testy `milestone_tracker_stub` podają `stdout_errors='strict'`, więc samotny surogat na stdout daje kod 1
  i traceback, jak w podprocesie.
- **Transport testowy** (`tests/tracker_transport.py`) podmienia w `http.client` tylko otwarcie gniazda, na atrapę w pętli zwrotnej;
  zapisuje schemat, host i timeout, a inne połączenia i rozwiązywanie nazw odrzuca. Argument `transport=` działa w procesie jako
  menedżer kontekstu na czas jednego wywołania, w podprocesie przez skrypt przed `skillsync`. `milestone tracker --run` bez `transport=`
  daje `ValueError` w `run_cli` i w `skillsync_cli` (także przy przełączniku; przechodzi tylko jawne `subprocess_only=True`), bo bez
  atrapy poszedłby prawdziwą siecią z poświadczeniami ze środowiska. Bez `ssl` w interpreterze
  transport nie działa w procesie, więc `skillsync_cli` wysyła każde wywołanie z transportem do podprocesu; cały moduł
  `test_skillsync_milestone_tracker_stub.py` idzie wtedy podprocesami, a testy transportu w procesie są pomijane
  (`test_skillsync_cli_inprocess.py`: klasy `TransportInProcess` i `TrackerStubModes` oraz
  `test_a_read_of_the_tracker_through_the_transport`; w `test_skillsync_tracker_errors.py` test HTTPS). CI ma `ssl`, więc tych
  pominięć nie ma w bazie `check_skips`.
- **W podprocesie** (`subprocess_only=True`, a w `skillsync_cli` także przy `SKILLSYNC_TEST_CLI_SUBPROCESS=1`) zostaje test, który
  potrzebuje granicy procesu: sygnały wysyłane do polecenia, przerwania, timeouty (polecenie, które może się zawiesić: FIFO, blokada
  plikowa), kod wyjścia samego interpretera, hooki, testy wejścia `skillsync` i `python -m skillsync_workflow` (czarna skrzynka),
  kod podłożony w projekcie (wykonałby się w procesie testu) oraz dym sprawdzający prawdziwe strumienie interpretera.
  Timeout w procesie jest ignorowany; działa wtedy limit `faulthandler`, który kończy cały bieg.
- **`SKILLSYNC_TEST_CLI_SUBPROCESS=1`** kieruje do podprocesu każde wywołanie `skillsync_cli`, także w module, który domyślnie idzie
  w procesie.
- **Dodanie polecenia do listy** wymaga dwóch rzeczy: wiersza w teście parzystości (`test_skillsync_cli_inprocess.py`,
  tabela przypadków dla każdego polecenia z listy) oraz przeglądu stanu, który moduły polecenia trzymają między wywołaniami.
  Moduły pakietu mogą trzymać tylko pamięć podręczną czystych wartości albo stos kontekstu, który sam się zwija.
  `cli.py` ma własny stan `link`/`push` (np. `_WARNED_NO_SYMLINK`, `_composed_lock`), więc sprawdź go przed dodaniem polecenia.
- **`SUBPROCESS_ONLY` w modułach** wymienia przypadki testowe, które idą przez podproces; pozostałe testy modułu idą
  w procesie. Mają ją `test_skillsync_leakcheck_text.py`, `test_skillsync_attribution.py`
  i `test_skillsync_limits_config.py` (krotka nazw), `test_skillsync_retro_scan.py` i `test_skillsync_milestone_tracker_stub.py`
  (słownik z uzasadnieniem przy każdym przypadku). W module `milestone_tracker_stub` nazwa klasy obejmuje wszystkie jej przypadki,
  także nowe; osobnym miejscem jest tryb `fifo` w `HostileCache` (atrybut `in_subprocess`). Zmiana nazwy takiego przypadku wymaga zmiany wpisu na liście. W trzech pierwszych modułach test
  `PilotSubprocessOnly` w `test_skillsync_cli_inprocess.py` sprawdza, że każda nazwa istnieje i że jej wywołanie idzie
  podprocesem, a nazwany w tym teście przypadek kontrolny idzie w procesie.

### Testy w przeglądarce (`ui-verify`, `css-scope`)

`discover` nie dowodzi, że testy w Chrome pobiegły: bez zmiennych zestaw `node:test` pomija je, a skipów Node nie widać w logu `unittest`. Przed wydaniem
i po zmianie Kokpitu uruchom je osobno, jak zadanie `e2e` w `.github/workflows/ci.yml` (wynik: 0 `fail`; pominięte wolno tylko `needs-network`
i `needs-windows`):

```bash
export UI_VERIFY_CACHE_DIR=<katalog-cache> UI_VERIFY_TEST_CACHE=<katalog-cache> UI_VERIFY_CHROME=<ścieżka-chrome>
node library/skills/ui-verify/scripts/install.mjs
node --test 'tests/ui_verify/*.test.mjs' 'tests/css_scope/*.test.mjs'
```

Widok „Milestone'y” Kokpitu ma własne testy w Chrome (`tests/test_skillsync_milestone_page_e2e.py`, 11 testów, lokalnie ok. 6–7 min na
interpreter): bez `SKILLSYNC_E2E_CHROME` są pomijane (kategoria `e2e-chrome` w bazie skipów), a w zadaniu `e2e` pominięcie jest błędem. Lokalnie:
`SKILLSYNC_E2E_CHROME=<ścieżka-chrome> SKILLSYNC_TEST_DASHBOARD_PORTS=<pula portów> python3 -m unittest tests.test_skillsync_milestone_page_e2e`.

### Skipy

Skip bez powodu albo poza listą dozwolonych to błąd, nie zielony wynik. Same skipy nie dowodzą zaliczenia: sprawdź liczbę
uruchomionych testów.

- Dekoratory z powodem są w `tests/layers_helpers.py`. Sprawdzają **system** (np. `needs_os_symlinks`, `needs_posix`, `needs_flock`),
  nigdy tryb linkowania: `SKILLSYNC_NO_SYMLINK=1` nie może pomijać testu, który tylko podkłada dowiązanie.
- Test, który sprawdza wynik trybu symlink, przypina go dekoratorem `@link_mode('symlink')`; odpowiednik trybu kopii to `@link_mode('copy')`.
- Test nie wraca po cichu tam, gdzie niczego nie sprawdza (`if os.name == 'nt': return` raportuje PASS i omija baseline): mechanizm, którego system nie ma, to `self.skipTest(powód)` albo `@unittest.skipUnless`; pilnuje tego `tests/test_skillsync_no_silent_return.py`.
- `tests/skip-baseline.json` opisuje dozwolone pominięcia per system i tryb (klucz `macos-uv/*`: lokalna macierz macOS na interpreterach uv, które nie mają `time.tzset`; CI używa `macos-latest/*`); `scripts/check_skips.py` sprawdza log biegu (klucz najwyższego poziomu `environment_categories` wymienia kategorie zależne od maszyny, np. `needs-git-2-48` dla testu z `git worktree add --relative-paths`; takie pominięcie jest dozwolone na każdym kluczu bez wpisu):

```bash
python3 -m unittest discover -s tests -p 'test_skillsync*.py' -v 2>&1 | tee run.log
python3 scripts/check_skips.py run.log --system ubuntu-latest --mode copy
```

Wejście może zawierać kilka biegów (sklejone logi): każdy bieg kończy się linią `OK`/`FAILED`/`NO TESTS RAN` po `Ran N tests` i jest sprawdzany osobno (liczba zebranych testów większa od zera, `skipped=` zgodne z liniami), a werdykt obejmuje pominięcia ze wszystkich. Wyniki testów albo `Ran` po ostatnim pełnym biegu, drugie `Ran` przed podsumowaniem (urwany bieg) i każdy niezgodny bieg to kod 2. Urwany bieg bez linii `Ran`, po którym doklejono pełny, nie jest wykrywalny, jeśli nie miał pominięć.

### Kontrola izolacji stanu (`real_state_snapshot`)

Kontrola „test touched real Skillsync state dirs” porównuje stan prawdziwych katalogów użytkownika (`REAL_STATE_DIRS`) przed testem i po nim
(`IsolatedTestCase`, `guard_real_state`, cleanup w `test_skillsync_workflow.py`). Porażka podaje do 10 zmienionych ścieżek w formie
`<ścieżka>: <przed> -> <po>` (`brak` = nie istniało; reszta jako `i N innych`), więc zaczynasz od nazwy pliku, nie od zrzutu słowników.

- Porównywane są rozmiar i czas modyfikacji każdego pliku, a katalogi razem z nimi, z wyjątkami: pliki odświeżane przez `git` tylko do odczytu
  (`FETCH_HEAD`, `.git/index`, `*.lock` i `gc.pid` w `.git`) i **metadane katalogów pod `composed`** (`cache/composed` na Windows) razem z potomkami:
  nowy i usunięty katalog oraz każdy plik w nich nadal są widoczne, sam czas i rozmiar katalogu nie.
- W `.git` obserwowanych klonów pomijane są też: `worktrees/`, `objects/`, wpisy katalogów oraz refy i logi gałęzi (lokalnych i śledzących)
  wyciągniętych w dołączonych worktree, więc commit innej sesji w worktree warstwy nie czerwieni testu. `HEAD`, `config`, `packed-refs`,
  `hooks/`, pozostałe refy i logi oraz pliki warstwy są porównywane. Nie widać więc, gdy sam test na prawdziwym klonie doda worktree
  (odłączony albo na nowej gałęzi bez śledzenia), zapisze ref gałęzi wyciągniętej w worktree, usunie lub przytnie (`prune`) worktree
  z odłączonym `HEAD`, wykona `worktree lock` albo pisze w `objects/`. Porażka nadal możliwa, gdy w trakcie testu worktree z wyciągniętą
  gałęzią zostanie usunięty lub przycięty, worktree zostanie dodany na istniejącej gałęzi, przełączony albo odłączony (także rebase),
  gdy `worktree add` lub `push -u` zmieni `config` oraz przy każdej zmianie porównywanego pliku (np. nowy tag, `fetch` refa innej gałęzi).
- Rejestr `composed/.projects.json` jest porównywany **tylko we wpisach projektów spod katalogu tymczasowego** (`tempfile.gettempdir()`
  z chwili importu, po `resolve`); plik tymczasowy rejestru (`.projects.json.tmp-*`) jest pomijany, zły JSON liczy się jako pusty rejestr.
  Tak samo traktowany jest rejestr zestawów pochodnych `composed/.projects.lang.json`.
  Rejestr jest rozpoznawany po miejscu pod `REAL_STATE_DIRS`, nie przez `composed_root()`, bo cleanup biegnie przy podstawionym środowisku.
- Powód: `skillsync link` dowolnej innej sesji przepisuje rejestr i zmienia czas katalogu `composed`, co nie jest wyciekiem testu.
- Cena: kontrola nie wykryje przejściowego zapisu pliku w katalogu pod `composed` (utworzony i usunięty, zmienia tylko czas katalogu) ani testu,
  który linkuje PRAWDZIWY projekt spoza katalogu tymczasowego (zmiana jego wpisu w rejestrze). Nie wykryje też usunięcia i odtworzenia pustego katalogu pod `composed`. Pozostałe zapisy plików są wykrywane, poza wyjątkami opisanymi w tej sekcji.
- **Serwer spoza biegu testów (tylko Linux).** Rekord `dashboard/<skrót>-<port>.json` wypada z porównania, gdy jednocześnie: proces z `pid`
  żyje i nie jest testem ani jego potomkiem (łańcuch PPID w `/proc`), ma czytelne, niepuste środowisko bez znacznika `SKILLSYNC_TEST_RUN`
  (ustawia go import `layers_helpers`, a dziedziczy go też serwer odłączony od testu) i serwuje `root` spoza katalogu tymczasowego.
  Razem z nim wypadają: `<skrót>-detach-*.log` i `.tmp-<skrót>-*` dla skrótu rekordu i skrótów worktree z jego zakładek (`tabs[].path`
  spoza katalogu tymczasowego), katalog `<serverId>-pins/`, jego pliki tymczasowe i przypięcia katalogów spoza katalogu tymczasowego, oraz
  sam czas i rozmiar katalogu `dashboard/`, gdy coś w tym porównaniu pominięto. Przypadek nierozstrzygalny (martwy `pid`, uszkodzony rekord
  lub przypięcie, nieczytelne środowisko) alarmuje. Porównuj przez `real_state_difference` albo `assert_real_state_unchanged`; równość
  migawek (`==`) niczego nie pomija.
- Przejścia, które test mógłby wykonać niezauważenie, gdy taki serwer działa: przepisanie albo zatrzymanie jego rekordu; log lub plik
  tymczasowy o skrócie jego rekordu albo którejś zakładki (np. test, który na prawdziwym katalogu stanu serwuje katalog albo worktree
  obsługiwane przez ten serwer, także worktree testowanego repozytorium przy jego serwerze projektu); dopisanie, podmiana lub usunięcie
  przypięcia katalogu spoza katalogu tymczasowego, usunięcie `<serverId>-pins/` z takimi przypięciami i dowolny `.tmp-*` w nim; własny przejściowy plik
  w `dashboard/` widoczny tylko w czasie katalogu.
- Alarm zostaje dla: serwera spoza biegu, który serwuje katalog tymczasowy; serwera, który wystartował i zakończył się między migawkami;
  sprzątania martwych rekordów (start innego serwera, `dashboard url`, `stop`) i przypięć (start serwera projektu); serwera, który dopiero
  zakłada katalog `dashboard/`; zawsze na macOS i Windows (tam uruchamiaj strzeżone testy, gdy żaden inny `dashboard serve` tego
  użytkownika nie zmienia stanu). Alarm może też dać migawka trafiona w środek startu (log przed rekordem) albo zatrzymania (rekord znika
  przed przypięciami).
- Przy porażce nadal obowiązuje procedura z lekcji `pelny-bieg-testow-a-git-na-prawdziwych-warstwach.md`: ustal sprawcę z różnicy, powtórz moduł.
- Cudzy bieg testów (blokada maszyny albo `LEASE`) obejmuje też katalogi z `REAL_STATE_DIRS` (`tests/layers_helpers.py`). W jego czasie nie startuj, nie
  zatrzymuj i nie restartuj `dashboard serve` tego użytkownika, także przez instalację albo aktualizację `skillsync` (pliki stanu leżą w `dashboard/`),
  i niczego tam nie zapisuj. Kopii roboczych ani katalogów pomocniczych nie zakładaj w tych katalogach nigdy: ich miejsce jest poza stanem Skillsync.

### Tłumaczenie biblioteki (`layers/core-en`)

Zmiana pliku Markdown w `library/skills/**`, `library/agents/**` albo `library/instructions/**`, który ma przekład w `layers/core-en/`, wymaga w tym samym
commicie: (1) aktualizacji przekładu (te same nagłówki, ten sam frontmatter poza `description`; tokeny protokołu po angielsku wg `protocol_tokens.py`),
(2) `python3 scripts/check_core_en.py --update` (odświeża `translations.lock.yaml`; bez flagi skrypt tylko raportuje). Inaczej pada
`tests/test_skillsync_core_en.py` (`translation-stale`, `translation-structure`). Nowy plik `.md` w skillu, który ma przekład, musi dostać przekład (skill w warstwie
jest kompletny). Opis i reguły: `docs/domain/layers.md`, „Warstwa tłumaczenia”.

### Zestaw modułów przy scalaniu

`python3 scripts/merge_modules.py --base <baza> --head <sha> [--json | --names]` wylicza z diffu `<baza>..<sha>` moduły testowe do uruchomienia
przy scalaniu, z uzasadnieniem na moduł. Reguły: zmieniony test; test importujący zmieniony moduł produktu, skryptu lub pomocnika
`tests/` (statycznie, bezpośrednio albo przez inne moduły); test nazywający zmieniony plik w napisie (uruchamia kod podprocesem);
plik danych pakietu inny niż `.py` (katalogi tekstów, wzorce, szablony; reguła `data`) dobiera testy, które same albo przez pomocnika `tests/` importują moduł czytający ten plik (bez domknięcia przechodniego, bo `i18n` ładuje prawie cały zestaw), oraz testy nazywające plik albo jego katalog danych; plik inny niż kod produktu, `.py` w `scripts/` i zawartość `tests/` (instalatory, wrappery, `.github/`, biblioteka, `scripts/*.yaml|sh|ps1`; bez Markdown i `docs/`) dobiera testy nazywające go ściśle (pełna ścieżka z `/`, nazwa z wyróżniającym katalogiem albo nazwa unikalna z rozszerzeniem lub myślnikiem); literał komunikatu (min. 12 znaków i spacja, więc identyfikatory, ścieżki i przedrostki modułów się nie liczą; skutek uboczny: jednowyrazowe kody wyniku, np. `plan_not_found`, i komunikaty pocięte przez placeholdery na kawałki poniżej 12 znaków nie są wykrywane) z dodanego lub usuniętego wiersza zmienionego pliku produktu (także pliku danych pakietu; tylko teksty w cudzysłowach) w teście albo w fiksturze `*.json` nazwanej w teście; zmieniona
fikstura i testy czytające `expected*` przy zmianie w `skillsync_workflow/`; test, który sam albo przez pomocnika `tests/` wypisuje lub parsuje pliki pakietu `skillsync_workflow` (strażnicy skanujący wszystkie źródła, jak `load_yaml` i `report_paths`), przy zmianie lub usunięciu dowolnego modułu produktu (poza samym podniesieniem `__version__`; reguła `sources`, bo taki test nie importuje zmienionego modułu); zmiana lub usunięcie skilla, roli albo `layer.yaml` warstwy tego repozytorium (`library/`, `layers/core-en/`) dobiera strażnika budżetu rozmiaru `test_skillsync_library_budget` (reguła `budget`, także w zakresie właściciela); zmiana plików, z których `link` generuje artefakty (`ARTEFACT_SOURCES`: generator `cli.py`, `layers.py`, `guardhook.py`, `common.py`, `selfcmd.py`, `fsutil.py`, `pathfmt.py`, `machine_config.py`, `locks.py`, `project_context.py`, `projectcfg.py`, `hooksync.py`, `library/hooks|instructions|skills|agents`) dobiera testy, które uruchamiają `link` podprocesem i porównują jego wynik (`ARTEFACT_TESTS`: baseline w `layers_equivalence`, śledzone linki w `worktree_links`), bo nie nazywają żadnego pliku produktu; zmiana silnika prototypów (`library/skills/prototype/assets/repo/prototype.js`) albo jego kopii w `tests/fixtures/prototype/engine-v2/` dobiera `test_skillsync_prototype_engine` (reguła `engine`), który porównuje kopię ze źródłem tylko przy ustawionym `SKILLSYNC_PROTOTYPE_ENGINE_V2_SOURCE` (bez niego test świeżości się pomija), więc przy takim wyborze skrypt ostrzega na stderr; zmiana pliku skilla biblioteki albo jego przekładu (`SKILL_SOURCES`: `library/skills/`, `layers/core-en/skills/`) dobiera `test_skillsync_skill_argument_hint`, `test_skillsync_skill_frontmatter` i `test_skillsync_core_en` (`SKILL_TESTS`, reguła `skills`), bo przeglądają wszystkie skille, częściowo po zamkniętych listach, i nie nazywają zmienionego pliku; stały zestaw strażników (`GUARDS` w skrypcie). Przykład uruchomienia:
`python3 -m unittest $(python3 scripts/merge_modules.py --base <baza> --head <sha> --names)`. Analiza czyta drzewo robocze, więc checkout musi być `--head` (inaczej kod 2); diff liczony od merge-base. Usunięty lub przemianowany moduł produktu wybiera testy, które go importują albo nazywają. Zmiany samych dokumentów (`docs/`, `CHANGELOG.md`) wybierają tylko strażników, bo nie mają odwzorowania na moduły; ich treści pilnują strażnicy dokumentacji z `GUARDS`. Zestaw to dolna granica, nie zastępuje pełnego
biegu przed wydaniem; nie widzi importów dynamicznych ani poleceń znanych tylko z nazwy (np. `skillsync status` w napisie), o ile nie złapie ich mapa (reguła `loads`). Szeroko
importowany moduł (`cli.py`, `common.py`) daje szeroki zestaw, co jest zamierzone. Mapa z biegów testów zawęża regułę `import`
i dokłada testy regułą `loads` („Mapa ładowanych modułów” niżej). Wyjątki zawężające: zmiana `skillsync_workflow/__init__.py` ograniczona do wierszy `__version__` (podniesienie wersji) nie uruchamia reguły `import`, tylko wybiera testy wspominające `__version__` (reguła `version`); fikstura jest dobierana nazwą pliku, dwoma ostatnimi składnikami ścieżki (`docs/releases.md`) albo nazwą katalogu, o ile nie jest ogólna (`GENERIC_DIRS`: `docs`, `fixtures`, `data`, `expected`...).

### Tryb właściciela (`merge_modules.py --scope owner`)

`python3 scripts/merge_modules.py --scope owner --worktree [--base REV] [--head REV] [--files-from FILE] --json` wylicza testy, które są właścicielem zmiany. Używa go selektor `workflow.testing.selector` (`smart-test --run`, `test-run --selected`). Domyślny `--scope merge` (zestaw przy scalaniu, wyżej) nie zmienia się. `--worktree` liczy zmiany od `--base` (bez `--base`: zmiany lokalne, także nieśledzone, których git nie ignoruje) do drzewa roboczego; `--files-from` dodaje ścieżki z pliku (jedna na linię). Tryb nie używa mapy wczytań: z `--no-map` i `--system` daje błąd użycia.

Powody w wyniku (`modules[].reasons`, każdy w formie `<reguła>: …`): `direct` (test, albo pomocnik `tests/`, który sam importuje zmieniony lub usunięty moduł produktu, `scripts/` albo pomocnika), `dynamic` (test albo pomocnik `tests/` wywołuje `import_module`/`lazy_module` z nazwą wyliczaną w czasie biegu, a zmienił się lub został usunięty moduł niebędący modułem testów; nie daje `uncertain`), `command` (test uruchamia przez polecenie moduł zmieniony albo moduł komendy, który sam bezpośrednio importuje zmieniony moduł, `merge_modules.py:1008-1017`: element listy argv po wrapperze z `WRAPPER_NAMES` albo listy przekazanej do `run_cli`/`skillsync_cli`; polecenie mapuje się na moduł z tabeli `COMMAND_MODULES` (albo `COMMAND_MODULE`) w `skillsync_workflow/__init__.py`, czytanej statycznie bez importu pakietu). Słowo komendy w innym miejscu (klucz słownika, argument innej komendy) powodu nie daje. Launcher rozpoznaje `is_wrapper` (`merge_modules.py:901-913`): nazwa z `WRAPPER_NAMES` albo nazwa, której plik testu sam przypisuje `<ścieżka> / 'skillsync'` lub którą importuje z pliku, który ją tak przypisuje (`:994-1006`) (także atrybut `x.CLI`, `str(…)`/`os.fspath(…)` takiej nazwy), wyrażenie `<ścieżka> / 'skillsync'` albo literał równy `skillsync` albo kończący się na `/skillsync` (także zapisany z `\`). Znane ograniczenie: pomocnik `[…, SKILLSYNC_PATH, *args]` nie daje powodu `command`; łapie to bramka przed scaleniem.

`uncertain: true` (scalający uruchamia cały zestaw, a `--names` nic nie wypisuje i kończy się kodem 2) przy zmianie ścieżki z `UNCERTAIN_PATHS` (m.in. `skillsync_workflow/cli.py`, `layers.py`, `guardhook.py`, `machine_config.py`), ścieżki spoza zakresu analizy, usunięciu lub przemianowaniu pliku produktu `.py` (`merge_modules.py:960-961`), zmianie `__init__.py` poza wierszami `__version__` (`:962-963`), pliku produktu, którego nie da się sparsować, modułu testu nie leżącego wprost w `tests/`, albo braku tabeli komend. Powód jest w polu `uncertainty` wyniku (lista tekstów, np. `nested: <moduł> …`, `merge_modules.py:1048-1049`).

### Migracja lokalnych manifestów (2.12.0)

Dotyczy tylko checkoutów repozytorium rdzenia: selektor jest ustawiony w `library/workflow/projects/BATUSystems-Skillsync.yaml`. Inne projekty zostawiają swoje `workflow.testing` i `workflow.validation`, bo to ich własne listy testów i kontroli.

Mapy scalają się rekurencyjnie, listy zastępuje cała wartość (`skillsync_workflow/common.py:184-191`, `deep_merge`). Lokalny `workflow.testing` zastępuje więc listy rdzenia (`rules`, `wide_paths`), a lokalny `workflow.validation` listę `checks` (np. z `timeout: 300`; wtedy pełny fallback `smart-test --run` kończy się `BLOCKED` `Timeout`). Mapa `selector` zostaje z warstwy rdzenia. Z nieusuniętym `workflow.testing` zmiana modułu produktu objętego lokalnymi szerokimi `wide_paths` (w manifeście rdzenia `skillsync_workflow/**`) albo nieobjętego lokalnymi `rules` daje selektor `INACTIVE` z `fallback-plan` zamiast zawężenia (`skillsync_workflow/selection.py:457-458`, `:472-473`). Po aktualizacji usuń z lokalnego manifestu checkoutu rdzenia oba klucze: `workflow.testing` i `workflow.validation`. Pozostałe klucze `workflow` zostają.

Sprawdzenie na kopii manifestu (`<kopia>`) bez obu kluczy: zmiana jednego modułu produktu spoza `UNCERTAIN_PATHS` (`scripts/merge_modules.py`; moduł z tej listy, np. `cli.py`, daje wynik niepewny i pełną kontrolę), dla którego selektor coś wybiera, `skillsync test-run <projekt> --manifest <kopia> --selected --base <baza>` (uruchamia testy; wymaga przydziału zasobów) pisze na stderr `narrowed to N test modules`. Ten sam bieg z kluczami w kopii pisze `full run of check … (fallback_reason: inactive: fallback-plan)`.

Poziomy testów (krok `[T]`, bramka przed scaleniem, wydanie) i ich granice: [poziomy testów](domain/poziomy-testow-i-zakres-wlasciciela.md).

### Granice pakietów (`scripts/import_graph.py`, `scripts/packages.yaml`)

`scripts/packages.yaml` (`version: 1`) przypisuje każdy moduł `skillsync_workflow` do dokładnie jednego pakietu logicznego. Kolejność
pakietów na liście to warstwy: moduł może importować swój pakiet i pakiety wyżej na liście; import pakietu niżej to krawędź łamiąca.
Opis pojęć i stan mapy: [pakiety i mapa wiedzy](domain/pakiety-i-mapa-wiedzy.md).

Uruchomienie (z korzenia repo, tylko odczyt, bez importowania badanego kodu, wymaga PyYAML):

- `python3 scripts/import_graph.py` raport w Markdownie na stdout;
- `python3 scripts/import_graph.py --json` raport JSON (`schema: 1`) na stdout;
- `python3 scripts/import_graph.py --output graph.json --summary graph.md` oba pliki naraz (tak robi CI);
- `--repo <katalog>` i `--map <plik>` wskazują inną kopię repo lub mapę.

Kody wyjścia:

- `0`: raport; krawędzie łamiące z pakietów spoza `strict` nie zmieniają kodu;
- `1`: moduł w żadnym pakiecie albo w dwóch, naruszenie krawędzi z pakietu z `strict`, wpis `compat` bez krawędzi w górę albo import względny modułu, którego nie ma (pole raportu `missing_imports`, `{from, module, line}`; także import kropkami ponad pakiet); raport jest zapisany, a komunikaty idą na stderr;
- `2`: błąd użycia, mapy (w tym zły kształt wpisu `compat`), indeksu wiedzy, parsowania pliku albo zapisu wyjścia.

Nowy moduł: dopisz jego nazwę (względną wobec `skillsync_workflow`, bez prefiksu; wzorce fnmatch) do pakietu, do którego
należy według warstw. Brak przypisania albo drugi pakiet to czerwony `test_skillsync_import_graph` z komunikatem, co dopisać.
Nazwa wpisana dosłownie w jednym pakiecie wygrywa ze wzorcem innego pakietu (np. `tool_detect` w `workflow` obok wzorca innego pakietu); dwa dosłowne wpisy
albo same wzorce w dwóch pakietach to nadal drugi pakiet (kod `1`).
Moduł nie wymaga wpisu w `knowledge`; wiedzę o nim dostarcza rekord z `paths` obejmującym ten moduł.

Pola:

- `strict`: lista id pakietów; krawędź łamiąca z modułu takiego pakietu (także leniwa) kończy skrypt kodem `1`. Dziś wszystkie osiem pakietów z mapy: `[kernel, security, generator, workflow, testing, prototypes, dashboard, cli]`, zob. „Jądro bez zależności w górę”.
- `compat`: zamknięta lista wyjątków, po jednym na krawędź w górę; zob. „Wyjątki zgodności (`compat`)”.
- `knowledge.sample`: moduł, dla którego test sprawdza `route` (największy moduł pakietu według linii).
- `knowledge.expect`: rekordy, które `route --files <sample>` musi zwrócić.
- `knowledge.max_bytes`: budżet bajtów rekordów jednego pliku modułu pakietu (bez bootstrapu). Tylko raport: przekroczenie
  widać w sekcji „Knowledge per package” streszczenia (kolumna „Over budget” i wiersze „over budget”) i nie zmienia kodu wyjścia. Wartość początkowa to pomiar zaokrąglony w górę do 8 KiB.

Krawędź i flaga `lazy`:

- krawędź to para modułów (bez pętli na sobie), a `lazy` oznacza, że przynajmniej jeden z jej importów jest leniwy;
- import jest leniwy, gdy nie jest bezpośrednią instrukcją ciała modułu: stoi w funkcji, lambdzie, klasie, `try` albo `if` na poziomie modułu;
  import w `try`/`if` na górze pliku jest więc leniwy, a krawędź mająca import na górze i w funkcji jest leniwa;
- krawędź z `lazy_module(...)` jest zawsze leniwa;
- `importlib.import_module(...)` daje krawędź, gdy nazwa jest zapisana w wywołaniu: literał albo `__name__`/`__package__` z literalną końcówką
  (nazwa względna wymaga argumentu `package` zapisanego tak samo).

Nierozpoznane importy dynamiczne: wywołanie z nazwą ze zmiennej, albo z nazwą wewnątrz pakietu, która nie jest modułem, nie daje krawędzi
i trafia do `unresolved` (plik, linia, wyrażenie) oraz do sekcji „Unresolved dynamic imports” streszczenia. Wywołania z nazwą spoza
`skillsync_workflow` są pomijane. Lista nie zmienia kodu wyjścia. Dziś cztery wpisy: w `__init__.py` dispatcher
i alias starych nazw, `lazymod.py` oraz wykrywanie adapterów w `testing/test_adapters/__init__.py`.

Test `test_skillsync_package_knowledge` (w `GUARDS`) czerwony:

1. Przeczytaj komunikat: brakujący rekord z `expect`, rekord `load: bootstrap` w `expect`, `sample` poza pakietem, budżet w raporcie
   różny od mapy, `paths` we frontmatterze różne od indeksu albo rekord, którego jedyną ścieżką jest launcher `skillsync`.
2. Sprawdź `skillsync route . --files skillsync_workflow/<sample>.py`: czy zwraca rekord. Jeśli nie, popraw `paths` rekordu w
   `docs/*/index.yaml` (i we frontmatterze, bo test sprawdza zgodność). Nie usuwaj rekordu z `expect` tylko po to, by test przeszedł.
3. Zmiana budżetu to zmiana mapy: w tym samym commicie z uzasadnieniem w opisie zmiany. Nie zmieniaj `sample` bez potrzeby.

CI: zadanie `boundaries` w `.github/workflows/ci.yml` uruchamia `scripts/import_graph.py` (Ubuntu, PyYAML w wersji z workflow) i wgrywa
artefakt `import-graph` (`import-graph.json`, `import-graph.md`) także po kodzie `1`. Streszczenie idzie do `GITHUB_STEP_SUMMARY`.
Zadanie kończy się błędem przy kodach `1` i `2`. Nie należy do agregatu `tests` ani do wymaganych kontroli scalania: sprawdzaj to
odczytem rulesetu (`gh api repos/<owner>/<repo>/rulesets`), nie zakładaj tego. Zadanie nie biegnie na pushu gałęzi roboczej, więc dowód z artefaktem daje draft PR.

Nowe wpisy w `GUARDS` (`scripts/merge_modules.py`): `test_skillsync_import_graph` (kompletność mapy, każdy moduł w jednym pakiecie) i
`test_skillsync_package_knowledge` (`route` dla `sample` każdego pakietu). Oba biegną przy każdym scalaniu, także gdy zmiana tylko dodaje moduł.

### Nowy moduł i dostawcy `doctor`/`readiness`

Nowy moduł `skillsync_workflow`:

1. Dopisz jego nazwę (względną, bez prefiksu) do pakietu w `scripts/packages.yaml`. Dokładna nazwa wygrywa ze wzorcem innego pakietu, więc
   moduł wpisany dosłownie do niższego pakietu nie trafi do wyższego przez wzorzec.
2. Uruchom `python3 scripts/import_graph.py`; wynik musi być kodem `0`, a `missing_imports` pusta.
3. Moduł niższego pakietu nie importuje wyższego. Jeśli jego ustalenia mają trafić do `doctor` albo `readiness`, zgłasza je dostawca
   z rejestru `skillsync_workflow/contrib.py`: `cli.register_providers()` rejestruje funkcję (`contrib.register(rodzaj, pakiet, fn)`),
   a warunek wyzwolenia liczy `quality` bez importu. Opis: [architecture](architecture.md#rejestr-dostawców-doctor-i-readiness).

Testy, które wołają `quality.doctor` albo `quality.readiness` wprost, rejestrują dostawców jawnie:

- na początku wywołaj `cli.register_providers()`;
- test zmieniający rejestr zapisuje `state = contrib.snapshot()` i przywraca `contrib.restore(state)` po teście (np. przez `addCleanup`), żeby rejestracja z innego testu w tym samym procesie nie zmieniała wyniku;
- test „bez rejestracji” czyści rejestr (`contrib.reset()`) i sprawdza, że bramka daje BLOCKED z `gate_provider_missing` (a `doctor` błąd), a nie PASS;
- asercja pustej listy ustaleń ma kontrolę pozytywną, żeby nie przechodziła próżno.

### Jądro bez zależności w górę (`strict`)

Jądro to pakiet `kernel` w `scripts/packages.yaml`: `__init__`, `argtools`, `checkpoint_log`, `common`, `delivery_mode`, `doc_open`,
`doctext`, `filestate`, `fsutil`, `gitread`, `i18n`, `lazymod`, `limits`, `linesieve`, `locks`, `machine_config`, `mask_sieve`, `netaddr`,
`oserrors`, `pathfmt`, `protocol_tokens`, `secret_words`, `selfcmd`, `skill_frontmatter`, `storage`. Moduł jądra nie importuje modułu z wyższego pakietu, ani na poziomie modułu, ani leniwie. Jądro nie ma wyjątków `compat`.

- Kontrola: `python3 scripts/import_graph.py` kończy się kodem `1`, gdy jądro ma krawędź w górę (także leniwą). Testy
  `tests/test_skillsync_import_graph.py` mutują kopię repo: import wyższego pakietu w module jądra oraz import
  `project_context` na poziomie modułu `common` muszą dać kod `1`. Importu z nazwą zapisaną w zmiennej graf nie widzi.
- Raport JSON (`schema: 1`) pokazuje jądro poza silnie spójną składową; wyjątki `compat`, jeśli są, nie wchodzą do składowej.
- Nowy moduł jądra: dopisz go do `kernel` w mapie i importuj tylko z jądra i ze standardowej biblioteki. Jeśli moduł potrzebuje
  generatora albo warstw, nie jest jądrem: zostaje wyżej, a potrzebną część przenieś do jądra (tak jest z `machine_config`:
  `LayerError`, `config_path` i `add_layer_argument` bez `layers`).
- Zmiana nazwy albo przeniesienie modułu jądra: przepnij importy w tym samym commicie i sprawdź, że `import_graph.py` kończy się kodem `0`.
- Przeniesienie modułu do podpakietu (jak `security/` i `dashboard/`): przepnij importy w tym samym commicie, dopisz starą nazwę i pełną nową do `_MOVED_TO` w `skillsync_workflow/__init__.py` i do `MOVED_TO` w `scripts/merge_modules.py` (test równości pilnuje obu), a test aliasów `tests/test_skillsync_testing_aliases.py` sprawdza, że stara nazwa daje ten sam obiekt. Tabela mapuje nazwę na nazwę, nie przedrostek na podpakiet, więc nowa nazwa może być inna niż stara (`dashboard_http` → `dashboard.http`); okres aliasów zapisz w komentarzu tabeli (dziś: Kokpit 2.11.x–2.12.x). Strażnik starych nazw w tym samym teście (`NoOldNameInTheRepository`) odrzuca starą nazwę w imporcie absolutnym, względnym, w `from … import` i w napisie, także łańcuch atrybutów `skillsync_workflow.dashboard.X` dawnego modułu.
- Moduł, którego nazwa staje się nazwą podpakietu (jak `dashboard.py` → `dashboard/core.py`), nie może mieć aliasu: stara nazwa jest pakietem. `__init__.py` podpakietu zostaje pusty poza docstringiem (lekkie moduły ładują się bez reszty) i ma `__getattr__`, który przy odczycie atrybutu dawnego modułu rzuca `AttributeError` z nazwą nowego (forma `from pakiet import nazwa` daje ogólny `ImportError` bez tej nazwy, bo Python nie przekazuje komunikatu `__getattr__`; nową nazwę podaj więc w `upgrading.md` i CHANGELOG), bez przekierowania (przekierowanie zmieniłoby po cichu cel `mock.patch`). Importy przepinaj z zachowaniem nazwy lokalnej (`from .dashboard import core as dashboard`), napisy `mock.patch('skillsync_workflow.dashboard.X')` na `…dashboard.core.X`; w `merge_modules.py` taki moduł wpisz do `BECAME_PACKAGE`, żeby zmiana dawnego pliku wybierała testy nowego. Pułapki i reguły: [lekcja o przenosinach do podpakietu](lessons/przeniesienie-modulu-do-podpakietu-alias-i-slepe-narzedzia.md), [lekcja o module, który staje się pakietem](lessons/modul-staje-sie-pakietem-bez-aliasu-i-testy-czytajace-zrodla.md).

### Wyjątki zgodności (`compat`)

`compat` w `scripts/packages.yaml` to zamknięta lista wyjątków, po jednym na krawędź w górę (`from` → `to`). Stan: lista pusta (`compat: []`); żaden pakiet nie ma wyjątku. Test `tests/test_skillsync_import_graph.py` pilnuje, że lista jest zamknięta: wpis bez krawędzi to błąd, a nowy wpis wymaga zmiany w teście.

- **Honorowany**, gdy każdy import tej krawędzi wykonuje się dopiero przy użyciu: w ciele funkcji albo lambdy, albo przez `lazy_module`.
  Krawędź nie jest naruszeniem, nie wchodzi do składowej i raport wypisuje ją w `compat`.
- **Odrzucony** (`refused_compat`), gdy import wykonuje się przy imporcie modułu: na poziomie modułu, także w `try`, `if`
  albo w ciele klasy. Krawędź zostaje naruszeniem, więc w `strict` skrypt kończy się kodem `1`.
- **Błąd** (kod `1`, `unused_compat`), gdy wpis nie odpowiada żadnej krawędzi w górę. Zła postać wpisu albo para podana dwa razy
  to błąd wejścia (kod `2`).
- Nowy wpis nie jest zwykłą edycją mapy: nagłówek pliku mówi, że test przypina listę i nowy wpis to decyzja, którą trzeba
  zmienić w teście.

### Blok generowany blokad

`skillsync_workflow/locks.py` jest źródłem blokad (`FileLock`, `retry_transient`, `LockTimeout`, `LockUnavailable`,
`PrototypeServerError`, `LOCK_TIMEOUT`, `TRANSIENT_RETRY_SECONDS` i prywatne pomocniki). Kod między znacznikami
`# BEGIN SHARED prototype-server` a `# END SHARED prototype-server` jest jednocześnie blokiem w `prototype_server.py`.

Samodzielna kopia `prototype_server.py` (bez pakietu) nie może importować `locks`, więc `prototype_server.py` ma dwie gałęzie:

- `if __package__:` importuje sześć nazw z `locks` przez `importlib.import_module('.locks', __package__)`, bez `try`:
  `PrototypeServerError`, `LockTimeout`, `LockUnavailable`, `FileLock`, `retry_transient`, `LOCK_TIMEOUT`;
- `else:` zawiera blok między `# BEGIN GENERATED proto-locks` a `# END GENERATED proto-locks` (wcięty, z nagłówkiem „Generated from …”).

W module pakietowym nie istnieją `TRANSIENT_RETRY_SECONDS`, `_WINDOWS`, `_try_lock_fd`, `_unlock_fd`, `_process_lock` ani `_discard_fd`:
podmiana którejkolwiek z nich w teście pada na `AttributeError`, nie przechodzi po cichu. Test `StalePatches` w
`tests/test_skillsync_kernel_compat.py` pilnuje listy takich nazw.

Zasady:

- Nie edytuj bloku ręcznie. `python3 scripts/sync_proto_locks.py` przepisuje blok z `locks.py`; `--check` tylko porównuje
  (kod `0`: aktualny, `1`: nieaktualny, `2`: złe znaczniki albo import z `locks.py`, którego serwer nie ma przed blokiem).
- Test `tests/test_skillsync_proto_locks.py` sprawdza równość bloku z `locks.py` (pada, gdy zmieni się tylko jedna strona),
  kopię samodzielną uruchamianą przez `python3 -I` (blokuje plik i ponawia operację) i to, że `locks.py` parsuje się jako Python 3.8
  z samą biblioteką standardową.

Zmiana `locks.py` (kolejność):

1. Zmień kod między znacznikami `SHARED` w `locks.py`. Nowy import w `locks.py` dopisz też w `prototype_server.py` przed blokiem.
2. `python3 scripts/sync_proto_locks.py`, potem `python3 scripts/sync_proto_locks.py --check` (kod `0`).
3. Uruchom testy modułowe: `test_skillsync_proto_locks`, `test_skillsync_kernel_compat`, `test_skillsync_retry_transient`,
   `test_skillsync_filelock_fd`, `test_skillsync_filelock_unsupported`. Zmiana `locks.py` dobiera też `test_skillsync_prototype_server`
   i kilkanaście innych modułów (`scripts/merge_modules.py`), a `ci_plan` wybiera poziom `release`; pełny bieg przed scaleniem jest obowiązkowy.
4. Kod blokad na Windows (`msvcrt`) i POSIX (`fcntl`) przenosi się bez zmian; zmiany w tych gałęziach sprawdza bieg na Windows.
5. Globale, które czyta kod blokad (`time`, `_WINDOWS`, `TRANSIENT_RETRY_SECONDS`, `_try_lock_fd`), podmieniaj w `locks`: podmiana
   w `prototype_server` na kod blokad nie wpływa. `FileLock` i `retry_transient` odbiorca wiąże przy swoim imporcie (np.
   `prototype_server`, `dashboard_history`), więc te nazwy podmieniaj w module, który ich używa, nie w `locks`.

Kopia `prototype_server.py` działa samodzielnie tylko z pustym `__package__` (sam plik, uruchomiony jako skrypt). Kopia włożona do
innego pakietu albo uruchomiona przez `python -m <pakiet>.prototype_server` wymaga obok modułu `locks`; bez niego import pada
(celowo bez `try`, żeby nie powstała druga hierarchia wyjątków).

### Mapa ładowanych modułów (zawężanie i rozszerzanie doboru)

Reguła `import` czyta importy statyczne, także te w funkcjach, więc zmiana jednego modułu potrafi wybrać testy, które nigdy go nie ładują.
`tests/runtime-map.json` zapisuje, które moduły `skillsync_workflow` **naprawdę załadował** każdy moduł testów, który przeszedł nagranie. `merge_modules.py`
usuwa na jej podstawie test wybrany **wyłącznie** przez `import`, gdy ani jego wpis, ani nic osiągalnego przez krawędzie importu dodane po
nagraniu nie zawiera zmienionego modułu. Pozostałe reguły i `GUARDS` działają bez zmian, a brak albo wątpliwość w danych zostawia test.

- Mapa zawęża tylko dla systemów z jej pola `systems`. Domyślnie liczy się system, na którym działa skrypt; dobór pod zdalny bieg na innym
  systemie podaje `--system linux|windows|darwin`, a dla systemu spoza mapy nic nie odpada (`system-not-mapped`).
- **Rozszerzanie (reguła `loads`):** po zawężaniu dochodzi każdy istniejący moduł testów, którego wpis w mapie (z pakietami nadrzędnymi)
  zawiera zmieniony albo usunięty moduł produktu, a nie wybrała go żadna inna reguła; tak trafiają do doboru testy uruchamiające CLI
  w podprocesie. Działa na każdym systemie, także gdy zakres zmienia mapę; liczy tylko nagrane `loads` i tylko dodaje (moduł odrzucony
  przez zawężanie nie wraca). Nazwy modułów przeniesionych do podpakietu (`MOVED_TO`, `MOVED_PACKAGES`) liczą się jak stare
  i nowe. `--json` mówi w `widening`: `applied`, `off` albo powód braku mapy (`no-map`, `unreadable-map`, `version`).
- `--no-map` daje dobór bez mapy: ani nie zawęża, ani nie rozszerza. `--json` pokazuje w `narrowed` każdy rozważany test i pierwszy powód, który go zatrzymał albo usunął; kody
  powodów i ich warunki opisuje docstring `scripts/merge_modules.py`.
- Nic nie jest zawężane m.in. wtedy, gdy zakres zmienia samą mapę albo moduł produktu, którego mapa nie zna (nowy lub przeniesiony), a test
  zostaje, gdy on sam albo jego pomocnik różni się od wersji z nagrania, gdy sięga zmienionego pliku spoza pakietu albo czyta źródła produktu.
- W CI (poziom `selected`) komórki systemów z mapy biegną na liście zawężonej, pozostałe na pełnej. Listy transz
  `platform_sensitive.py` nie są zawężane, ale rozszerzanie je obejmuje. Zmiana `tests/runtime-map.json` w PR wymusza poziom `release`.
- **Czego nagranie nie widzi:** innego interpretera (kopia, zainstalowane koło, `-S`), pliku ładowanego po ścieżce
  (`spec_from_file_location`, skrypt uruchomiony wprost), kodu zależnego od innego Pythona albo trybu linków niż w nagraniu oraz importu
  leniwego, który moduł już miał, a zaczął wykonywać dopiero po nagraniu. Siecią są tiery `release` i `full` oraz odświeżanie przy wydaniu.

#### Nagranie i odświeżenie przy wydaniu

Mapę zmienia tylko krok wydania (albo osobna paczka), nigdy zwykła zmiana funkcji: inaczej to stałe konflikty na dużym pliku.

1. Na każdym systemie, który ma zawężać, z tym samym czystym commitem i środowiskiem jak do pełnego biegu (biblioteka testowa z checkoutu,
   Node, przeglądarka): `python3 scripts/record_loads.py run --repo . --out <katalog poza repo> [--shard i/n]`. Trwa mniej więcej tyle, co
   pełny zestaw; przerwany bieg wznawia ponowne uruchomienie z tym samym `--out`.
   Wszystkie systemy nagrywaj tą samą wersją minor Pythona (np. 3.11). Na Windows uruchamiaj skrypt interpreterem z venv, który ma PyYAML: testy
   z podmienionym środowiskiem nie widzą pakietów z katalogu użytkownika i padają. Gdy moduł przekroczy limit (`--timeout`),
   wznowienie go nie powtórzy, bo ma już wynik: skopiuj katalog nagrania, w kopii usuń jego linię z `results.jsonl` i uruchom
   `run` na kopii z dłuższym limitem; do scalenia daj kopię zamiast oryginału.
2. Scal wszystkie nagrania (katalogi z innych maszyn skopiuj): `python3 scripts/record_loads.py merge --repo . --output tests/runtime-map.json
   <out-1> <out-2> …`. Wpis dostaje tylko moduł, który ma wynik z każdego nagranego systemu i w żadnym nagraniu nie skończył się
   timeoutem ani kodem innym niż 0, nie zgubił śladów i daje się sparsować. `merge` nie sprawdza kompletności: niepełne nagranie i tak
   dopisuje system do `systems`, a brakujące moduły nie są dla nikogo zawężane, więc scalaj pełne nagrania.
3. Usuń z `tests` mapy wpisy modułów, których testy pominięto z braku narzędzia na maszynie nagrania (`skipped=` w `<out>/logs/`; powód
   pokaże `python -m unittest -v` tego modułu). `merge` tego nie robi, a pominięty test niczego nie załadował. Pominięcie systemowe, które
   inny system z `systems` wykonuje, wpisu nie usuwa. Zapis pliku zostaje taki sam (`ensure_ascii=False, indent=1, sort_keys=True`,
   końcowa nowa linia, końce LF).
4. Porównaj starą mapę z nową względem poprzedniego tagu; każdą wypisaną linię wpisz do „Wyniku” wydania jako ślad możliwego pominięcia
   przed scaleniem (test ładuje dziś zmieniony moduł, którego poprzednie nagranie u niego nie widziało):

   ```bash
   git show <poprzedni tag>:tests/runtime-map.json > /tmp/runtime-map.old.json
   python3 - /tmp/runtime-map.old.json tests/runtime-map.json <poprzedni tag> <<'EOF'
   import json, subprocess, sys
   old, new = (json.load(open(path, encoding='utf-8'))['tests'] for path in sys.argv[1:3])
   files = subprocess.run(['git', 'diff', '--name-only', sys.argv[3] + '...HEAD', '--', 'skillsync_workflow'],
                          capture_output=True, text=True, check=True).stdout.split()
   changed = {name[:-3].replace('/', '.').removesuffix('.__init__') for name in files if name.endswith('.py')}
   for test in sorted(set(old) & set(new)):
       hit = (set(new[test]['loads']) - set(old[test]['loads'])) & changed
       if hit:
           print(test, ', '.join(sorted(hit)))
   EOF
   ```

   Przykład linii wyjścia (test, potem zmienione moduły, których poprzednia mapa u niego nie miała):
   `tests.test_skillsync_status skillsync_workflow.dashboard, skillsync_workflow.runs`. Brak wyjścia = nic do wpisania. Skrypt porównuje tylko testy obecne w obu mapach
   i nie pokaże zmiany samego `skillsync_workflow/__init__.py` (mapa nie zapisuje korzenia pakietu). Przy pierwszym
   wydaniu z mapą nie ma starej wersji, więc ten punkt odpada.

### Pomiary w dokumentacji

Tabela, która mówi „zmierzone”, ma kolumnę „Pomiar” z odesłaniem do zapisu w `docs/measurements/<id>.md` (pola: Data, System, Wersja,
Polecenie, Wynik; system w formie „Windows 11, Python 3.12.16”, bez nazw maszyn i osób). Wiersz bez zapisu jest oznaczony
„niezmierzone” albo „oczekiwane”. Pilnuje tego `tests/test_skillsync_measurements.py`. Nowy pomiar: dodaj zapis i odsyłacz w tabeli.

### Macierz przed pushem: ostrzeżenie o kodzie zależnym od systemu

`python3 scripts/platform_sensitive.py --base <baza> --head <sha> [--json]` czyta diff `<baza>...<sha>` i **ostrzega** (nigdy nie blokuje,
kod wyjścia 0; 2 tylko przy błędzie wejścia), gdy zmiana dotyka kodu zależnego od systemu (także samego hooka hosta: `library/hooks/`, `guardhook.py` wymagają dowodu z Windows i macOS modułu tego hooka przed scaleniem, kategoria `host-hook`): `os.name`/`sys.platform`, sygnały
(`signal.SIG*`, `CTRL_*_EVENT`, `os.killpg`, `start_new_session`), `ctypes`/`windll`, symlinki i `core.symlinks`, `rmtree`/usuwanie plików,
końce linii (`\r\n`, `newline=`, `splitlines`, `file_lines`), ścieżki z backslashem, opcje gniazd `SO_*` oraz `<katalog tmp> / <zmienna>` w
testach. Dla każdej kategorii podaje systemy, z których potrzebny jest dowód (windows/macos/linux), a na końcu moduły testowe do transzy
(zestaw `merge_modules.py` bez zawężania mapą, z rozszerzaniem `loads`). Dopasowanie jest tekstowe (docstringi pomijane po obu stronach diffu; usunięty plik jest skanowany po stronie usuniętej): to wskazówka, gdzie spojrzeć, nie wynik. Przed pushem
uruchom skrypt na swojej gałęzi i zdecyduj, które systemy sprawdzasz lokalnie, a które zostają dla CI; brak dowodu z systemu wpisz do „Wynik”
planu jako NOT_RUN.

### Nazwy z danych pod katalogiem tymczasowym

`tests/tmp_paths.py` (`child`, `make_dir`, `write_file`) składa ścieżkę pod katalogiem tymczasowym z nazwy pochodzącej z danych i odmawia
nazwy z separatorem, dyskiem, `..`, znakiem sterującym, końcową kropką lub spacją oraz nazwy zastrzeżonej Windows, także z rozszerzeniem
(`CON`, `NUL`, `COM1`, `nul.json`…); wynik sprawdza `relative_to`. Ścieżka względna z wieloma członami składa się przez `descend(base, "a/b")`
(bez `..`, bez ścieżki bezwzględnej, z wynikiem w bazie). Powód: na Windows nazwa `\n` (backslash, `n`) jest ścieżką od korzenia dysku, więc `tmp / nazwa` zapisuje poza
katalogiem tymczasowym. `tests/test_skillsync_tmp_path_guard.py` jest strażnikiem ścisłym (`STRICT = True`): każde wyrażenie
`<ścieżka tmp> / <zmienna lub wywołanie>` w testach (poza `tmp_paths.py` i samym strażnikiem) kończy test błędem, chyba że stoi w `ALLOWED`.
Klucz wpisu to `(plik, tekst wyrażenia z ast.unparse)`, wartość to uzasadnienie; wpis bez trafienia też jest błędem (test „stale”).
Strażnik rozpoznaje ścieżkę tmp po nazwie (`tmp`, `temp`, `tmp_dir`…) i pochodzeniu z `tempfile` (`mkdtemp`, `TemporaryDirectory`, `with … as nazwa`)
albo z innej ścieżki tmp. Zasięg skażenia: nazwa lokalna jest tmp w całej funkcji, która ją przypisuje (kolejność instrukcji bez znaczenia),
oraz w funkcjach zagnieżdżonych, lambdach i składaniach; nazwa modułowa w całym module; nazwa z ciała klasy w samym ciele klasy (nie w metodach).
Atrybuty (`self.root`) i każda skażona nazwa tworzą wspólny zbiór `attrs`, który działa w całym pliku: dla wyrażeń z atrybutem
(fikstura w jednej klasie obsługuje mixin w innej) i dla parametrów (parametr jest tmp, gdy w pliku jest skażona nazwa o tej samej nazwie, np. pomocnik
`write(root, rel)`). Przy skanowaniu repozytorium strażnik buduje najpierw rejestr klas ze wszystkich `tests/**/*.py` (klasa → atrybuty `self.x`
skażone w jej metodach i w jej ciele oraz nazwy baz). Podklasa dziedziczy atrybuty skażone klas bazowych z innych plików: po prostej nazwie
klasy (`Name` albo ostatni człon `modul.Klasa`), przechodnio przez bazy baz; kolizja nazw klas z różnych plików daje sumę atrybutów i baz,
a cykl dziedziczenia nie zapętla skanu. Odziedziczony atrybut działa tylko dla wyrażeń z atrybutem w zasięgu klasy podrzędnej i jej podklas.
Cel pochodny od atrybutu odziedziczonego (`self.out = self.work / "o"`, `base = self.work / "x"`) ma zasięg: nazwa w funkcji, atrybut w klasie;
nie wchodzi do wspólnego zbioru `attrs` pliku ani do rejestru. `scan(tree)` bez rejestru nie dziedziczy (kontrakt dla
`scripts/platform_sensitive.py`). Strażnik nie widzi przepływu przez wywołania (`self.root = make_project(self.tmp)`), fabryk, `global`/`nonlocal`,
`joinpath`, `os.path.join` ani `Path(a, b)`; atrybut o tej samej nazwie w niezwiązanej klasie skazi cały plik. Wyrażenie `X.name` jest ścieżką tmp, gdy `X` jest nazwą lub atrybutem
związanym z `TemporaryDirectory(...)` (np. `temp = TemporaryDirectory(...)`); stąd `self.root = Path(temp.name).resolve()` w klasie bazowej
`IsolatedTestCase` (`tests/layers_helpers.py`) skaża `self.root` i `self.work` w podklasach z innych plików. `NamedTemporaryFile` i `mkdtemp`
nie dają takiego `.name`, a `Path(x).name` jest tylko nazwą składnika. Złączenia `os.path.join(x.name, …)` i f-stringi z `.name` nie są
wykrywane, podobnie jak obiekt `TemporaryDirectory` podany jako argument innego wywołania (`x = wrap(TemporaryDirectory())`, `self.enterContext(TemporaryDirectory())`) (znane ograniczenia). Klasy rozpoznaje prosta nazwa, bez rozwiązywania importów. Nowy test, który składa ścieżkę z danych,
używa pomocnika. Trafienie naprawia się domyślnie (`child` dla jednej nazwy, `descend` dla ścieżki z `/`, w helperze u źródła; stała, liczba lub pętla po nie-literale też jest naprawą, nie wyjątkiem). Wpis do `ALLOWED` jest wyjątkiem i wolno go dodać tylko wtedy, gdy WSZYSTKIE wystąpienia klucza (plik, tekst wyrażenia) spełniają jeden z warunków: (a) nazwy są celowo wrogie i test jest zabezpieczony przed Windows albo `child` odrzuciłby dokładnie to, co test sprawdza, (b) prawa strona jest wynikiem walidatora z `tmp_paths` lub testu, nie kodu produktu, (c) `descend` zmieniłby semantykę testu; uzasadnienie wpisu wskazuje dowód dla każdego wystąpienia. Gdy wpisów robi się więcej niż kilkanaście, reguła skanera jest za szeroka i trzeba ją przeanalizować, zamiast dopisywać.

### Serwery w testach

Testy serwerów łączą się po adresie liczbowym (`127.0.0.1`), bez rozwiązywania nazw: bez `localhost` w `create_connection`, `urlopen` i `HTTPConnection`, a gniazdo klienta w testach niskiego poziomu otwieranie przez `connect(('127.0.0.1', port))`. Serwer testowy nie woła `socket.getfqdn` (podklasa `ThreadingHTTPServer` z `server_bind` bez odwrotnego DNS, jak serwery produkcyjne). Na runnerze macOS rozwiązywanie nazw potrafi sporadycznie stanąć na ok. 35 s, a pomiary czasu w testach mierzymy po stronie serwera, nie po stronie klienta.

Port z `free_port()` był wolny tylko w chwili próby. Serwer w wątku binduje przez `tests/serve_start.py:bind_free(fabryka, free_port)` (ponowienie na kolejnym porcie przy „adres zajęty”), podproces `dashboard serve` startuje przez `start_serve` (gotowość dopiero po pliku stanu własnego serwera; ponowienie tylko po utraconym bindzie) i zatrzymuje się przez `stop_serve`. Na Windows produkcja obsługuje tylko SIGTERM, więc `stop_serve` zabija drzewo procesu (`taskkill /T` po własnym PID) i zwraca `graceful=False`: testy sprawdzają wtedy start i odpowiedzi, a asercje łagodnego stopu (kod 0, raport, usunięty plik stanu) tylko na POSIX. Ponowienie po utraconym bindzie (`lost_bind`) rozpoznaje polskie słowo „nasłuchiwać” w komunikacie produkcji po zdekodowaniu stdout: bieg Windows bez `PYTHONUTF8=1` (CI go ustawia) może je zdekodować błędnie i wyłączyć ponowienie (start wtedy pada od razu: bezpiecznie, ale nieoczywiście).

### Zmienne testów

| Zmienna | Skutek |
|---|---|
| `SKILLSYNC_TEST_LIBRARY` | katalog warstwy `core` z szablonami i skillami (`library/` w repo albo w testowanej kopii, nigdy zainstalowana warstwa: Python zapisze tam `__pycache__`); część testów pomija się bez niej |
| `SKILLSYNC_TEST_NODE` | ścieżka do Node ≥ 18 (testy silnika prototypów) |
| `SKILLSYNC_E2E_CHROME` | binarka Chrome/Chromium dla testów E2E; bez niej przypadki z przeglądarką się pomijają |
| `SKILLSYNC_TEST_DASHBOARD_PORTS` | zakres portów testów dashboardu, `<od>-<do>` w granicach 5100-5199 (domyślnie 5101-5199 poza 5140): osobny wycinek na bieg pozwala puścić kilka biegów testów naraz na jednym hoście (inaczej `free_port` zgłasza „brak wolnego portu”) |
| `SKILLSYNC_TEST_CLI_SUBPROCESS` | `1` wymusza podprocesy w testach, które wołają CLI w procesie przez `tests/cli_inprocess.py` (dziś `test_skillsync_attribution.py`, `test_skillsync_leakcheck_text.py`, `test_skillsync_limits_config.py` i `test_skillsync_retro_scan.py`): porównanie obu trybów i pomiar; bez zmiennej te testy oszczędzają start interpretera |
| `SKILLSYNC_E2E_PORTS` | porty E2E `<chrome>,<serwer1>,<serwer2>` (domyślnie `9333,4445,4446`) |
| `SKILLSYNC_E2E_RESULTS_DIR`, `SKILLSYNC_E2E_ONLY` | katalog wyników JSON; lista ID scenariuszy (tylko do debugowania) |
| `SKILLSYNC_PROTOTYPE_ENGINE_V2_PATH` | plik silnika prototypów ładowany przez testy modułu silnika (domyślnie kopia z `tests/fixtures/prototype/engine-v2/`) |
| `SKILLSYNC_PROTOTYPE_ENGINE_V2_SOURCE` | źródło silnika w warstwie `core`; test sprawdza świeżość kopii |
| `SKILLSYNC_PROTOTYPE_ENGINE_SKIP_FRESHNESS=1` | jawne pominięcie kontroli świeżości (gdy `V2_PATH` wskazuje inny silnik niż kopia) |
| `SKILLSYNC_PROTOTYPE_NOW` | wstrzyknięty zegar `prototype init` (pole `created`); tylko testy |
| `SKILLSYNC_TEST_DOC_TOPICS` | plik `tematy-dokumentow.md` dla testu tematów (opcjonalny; bez niego test czyta plik z `docs/prototype-contract/`) |
| `SKILLSYNC_TEST_TIME_SCALE` | mnożnik 1–3 progów czasu w testach (`tests/time_scale.py`); bez zmiennej pomiar maszyny (koszt startu interpretera), poza zakresem ignorowana |
| `SKILLSYNC_HOOK_BUDGET_SCALE` | mnożnik 1–5 terminów haka `check-closure.py` (`TOTAL_BUDGET` 7 s, `NUDGE_BUDGET` 3 s, `GIT_TIMEOUT` 1,5 s); testy `closure` ustawiają go z pomiaru maszyny; czyta go tylko ten hak, nigdy `guard-commands.py` (strażnik po terminie odmawia); zła wartość = 1 |
| `SKILLSYNC_CONFIG` | config maszyny; w testach ustawiaj konfigurację słownikiem `config`, a nie zmienną po imporcie |

**Progi czasu w testach przez pomocnika.** Limit czasu w teście (`assertLess(czas, 0.25)`, termin haka, `timeout`) pisz jako `time_scale.scaled(<wartość dla szybkiej maszyny>)` (`from time_scale import scaled`; `tests/` jest w `PYTHONPATH`). Wartość bazowa zostaje taka, jaka jest na stacji Linux; wolniejsza lub obciążona maszyna (macOS, Windows z Defenderem) dostaje mnożnik 1–3 z jednorazowego pomiaru startu interpretera. Test haka, który uruchamia `check-closure.py` jako podproces, ustawia też `SKILLSYNC_HOOK_BUDGET_SCALE` z `time_scale.hook_budget_scale()`. Skala nie zastępuje liczenia pracy zamiast zegara (lekcja `limit-czasu-w-tescie-hooka-liczy-prace-nie-zegar`).

**Obciążona stacja.** Pomiar `time_scale` liczy koszt startu interpretera, więc nie widzi prędkości rdzenia przy pracy czysto procesorowej w Pythonie (np. `test_skillsync_milestone_cli.Timing`: maskowanie sekretów po 4 MiB tekstu; przy obciążeniu ok. 5 na stacji część milestone'u trwa 1,3–1,9 s przy limicie 1,0 s). Na obciążonej stacji ustaw `SKILLSYNC_TEST_TIME_SCALE=2` dla biegów lokalnych; CI liczy bez tej zmiennej.

Kompletny bieg prototypów kończy się bez skipów: wymaga Node, `SKILLSYNC_TEST_LIBRARY`, `SKILLSYNC_E2E_CHROME` i node ≥ 22 dla E2E.
Ciężkie biegi uruchamiaj pod limitem pamięci, np. `systemd-run --user --scope -p MemoryMax=4G -p MemorySwapMax=0`.

### Katalog tymczasowy

Testy tworzą repozytoria git w katalogu tymczasowym. Gdy `TMPDIR` leży w repozytorium, test sprawdzający `map` poza repo git nie przechodzi.
Ustaw prywatny katalog tymczasowy spoza repo, a nie współdzielone `/tmp`:

```bash
export TMPDIR="$(mktemp -d -p <katalog spoza repo>)"
```

`TMPDIR` ustawiają same testy: `tests/test_skillsync_leakguard.py`, `tests/test_skillsync_closure.py`,
`tests/test_skillsync_prototype_server.py` i `tests/e2e/prototype/env.py`.

### Środowisko E2E prototypu (`tests/e2e/prototype/env.py`)

`python3 env.py prepare|chrome|stop` przygotowuje projekt testowy, uruchamia Chrome w trybie headless i sprząta po biegu.
Sprzątanie kończy wyłącznie własne procesy: te z plików `*.pid` w katalogu roboczym i ich potomków wypisanych przed pierwszym
sygnałem, każdy po tożsamości (pid, czas startu, właściciel), nigdy po nazwie. Plik PID znika dopiero po potwierdzonej śmierci
procesu; nieczytelny plik jest usuwany z komunikatem na stderr. Plik z samym numerem i nazwą spoza `chrome*`, `static-*`, `serve-*`
zostaje na miejscu z komunikatem i nic nie jest wtedy sygnalizowane. Czas startu z `ps` (`lstart`, czas lokalny) jest rozstrzygany
przez `etime`, więc godzina zmiany czasu nie przesuwa go o godzinę. Windows nie jest obsługiwany: każde polecenie kończy się od razu
komunikatem `BLOCKED` i kodem wyjścia 2, bez startu Chrome.

### CI

Workflow `ci` (`.github/workflows/ci.yml`) ma zadania:

- `plan`: wybiera poziom testów i macierz (`scripts/ci_plan.py`, checkout z pełną historią); dane PR-a (gałąź, etykiety, baza) idą do skryptu tylko przez zmienne środowiskowe;
- `test (<system>, <python>, <tryb>, <shard>)`: komórki macierzy pochodzą z `plan`. Poziom `full`: systemy `ubuntu-latest`, `windows-latest`, `macos-latest` × Python 3.11, 3.12, 3.13 i 3.14 × tryby `symlink`, `copy`
  (`SKILLSYNC_NO_SYMLINK=1`; Windows tylko w trybie kopii i bez 3.14, Python 3.14 tylko na Ubuntu, macOS tylko 3.13 `copy` i 3.12 `symlink`: 13 komórek), każda komórka w shardach zależnych od systemu (ubuntu 4, windows 3, macos 3; `scripts/ci_shards.py`: posortowane moduły `tests/test_skillsync*.py`,
  rozdział round-robin albo, gdy istnieje `tests/ci-durations.json` (`{"test_skillsync_x": sekundy}`), według czasów; wynik zależy tylko od zbioru modułów, liczby shardów i tego pliku). Czy komórka blokuje, mówi plan: pole `informational` macierzy
  (`scripts/ci_plan.py`, funkcja `informational`) steruje `continue-on-error` zadania. Nie blokują (widoczne w macierzy): Windows, Python 3.14 i macOS 3.12 `symlink`; blokują Ubuntu na 3.11-3.13 i macOS 3.13 `copy`. Limity czasu: Ubuntu 90, macOS 90, Windows 150 minut.
  Biblioteka testowa to `library/` z checkoutu, silnik prototypu z `library/skills/prototype/assets/repo/prototype.js`. Kroki: składnia (`py_compile`, `bash -n`),
  `tests/k1_grep.py` (K1), kontrola K5 (zakaz ścieżki obok pakietu poza `selfcmd.py`: użyj `selfcmd.self_argv()`), zależności `ui-verify` (npm),
  testy jednostkowe shardu (`python -m unittest <moduły>` z `PYTHONPATH=tests`, jak `discover -s tests`), skipy wobec `tests/skip-baseline.json` (`scripts/check_skips.py`, z `--partial` na każdym poziomie poza `full`: zredukowany poziom nie widzi wszystkich wpisów bazy, więc
  niespotkane wpisy są tylko liczone, a nowy skip nadal jest błędem) i smoke (`scripts/smoke.sh`, na Windows `scripts/smoke.ps1`; tylko w pierwszym shardzie komórki);
- `tests`: zadanie zbiorcze (`needs: [plan, test]`, `if: always()`); pada, gdy `plan` albo któraś blokująca komórka `test` nie zakończyła się sukcesem (komórki z `continue-on-error` raportują sukces zadania). **To jedyny wymagany check testów w rulesecie**
  (nazwy `test (...)` zależą od poziomu i shardu, więc nie nadają się do wiązania);
- `install-smoke (<system>)`: budowa koła (`uv build`), `scripts/check_wheel.py`, instalacja jako narzędzie i `skillsync --version`, `--help`, `leakcheck`, `self_argv` poza checkoutem, `install.sh`, na Windows `install.ps1` (trzy uruchomienia, brak `uv`, polityka `Restricted`, obcy `skillsync`, blokada przy działającym serwerze); krok `pwsh` albo `powershell`, który oczekuje niezerowego kodu, przed sprawdzeniem ustawia `$PSNativeCommandUseErrorActionPreference = $false` i kończy się jawnym `exit 0` (runner dopisuje `exit $LASTEXITCODE`), czego pilnuje `tests/test_skillsync_ci_workflows.py`;
- `e2e (ubuntu-latest)`: E2E prototypu i `ui-verify` w Chrome (pominięty test jest błędem zadania);
- `release-check`: `scripts/check_release.py` (sekcja CHANGELOG dla `__version__`; w PR tylko gdy zmienia `__version__`);
- `leakcheck`: strażnik na drzewie roboczym i commitach PR-a; działa tylko w pull requestach repo `BATUSystems/skillsync`.

#### Poziomy testów w CI

`plan` (`scripts/ci_plan.py`) wybiera poziom; pierwszy pasujący wygrywa:

| Poziom | Kiedy | Co biegnie |
|---|---|---|
| `full` | push do `main`, harmonogram (nocny, 02:17 UTC), `workflow_dispatch` | wszystkie moduły, 13 komórek (ubuntu 4, windows 3, macos 3 shardy), 47 jobów testowych; macOS: 3.13 copy (blokująca) i 3.12 symlink (informacyjna) |
| `release` | PR z gałęzi `release/*`, PR z etykietą `ci:full`, PR zmieniający rdzeń generatora (`cli.py`, `layers.py`, `guardhook.py`, `machine_config.py`, `locks.py`, `project_context.py`, `projectcfg.py`, `hooksync.py`, `library/hooks/`), `.github/workflows/`, `tests/skip-baseline.json`, `tests/ci-durations.json`, `tests/runtime-map.json`, `scripts/merge_modules.py`, `scripts/ci_*.py`, `pyproject.toml`; nieznany diff | wszystkie moduły, 6 komórek: ubuntu 3.11 i 3.14 w obu trybach, jedna komórka macOS (3.13 copy, blokująca) i jedna Windows (3.13 copy, informacyjna); te same shardy. `full` dodaje Ubuntu 3.12 i 3.13 (oba tryby, blokujące) oraz informacyjne macOS 3.12 symlink i Windows 3.11 i 3.12, a przed READY biegną pełne biegi lokalne na maszynie macOS (Python 3.11, oba tryby) i na maszynie Windows. macOS 3.12 copy i 3.13 symlink nie są sprawdzane ani w CI, ani lokalnie |
| `selected` | PR, w którym każda zmieniona ścieżka to `skillsync_workflow/**/*.py`, `scripts/**/*.py`, `tests/**`, `docs/**/*.md` albo `*.md` w katalogu głównym | moduły z `scripts/merge_modules.py --base <baza PR> --head HEAD` (z zestawem strażników; komórki systemów z mapy ładowanych modułów dostają listę zawężoną, pozostałe pełną) oraz testy nazywające zmieniony plik Markdown, cztery komórki: ubuntu 3.11 symlink, ubuntu 3.12 copy (komórki blokujące; 3.14 jest informacyjne), macos 3.13 copy (blokująca), windows 3.13 copy (informacyjna); powyżej 120 modułów 2 shardy. CI zawęża tylko dla tych ścieżek, więc **każda inna ścieżka** (dane pakietu: `i18n`, `leakguard-patterns.yaml`, `attribution-patterns.json`, `test_tools.json`; `library/**`, `layers/**`, `skillsync`, `skillsync-ctl`, `install.sh`, `scripts/*.sh|ps1`, pliki niebędące Markdownem pod `docs/`) wymusza `release` |
| `docs` | PR zmieniający wyłącznie pliki `*.md` w katalogu głównym i pod `docs/` (bez `docs/examples/`, bez innych typów plików) | zestaw strażników, oba testy frontmatter (`lessons_frontmatter`, `domain_frontmatter`) i testy, które w tekście nazywają zmieniony dokument (ścieżką, samą nazwą pliku w cudzysłowie) albo jego katalog (`docs/lessons`, `docs/domain`: testy iterują po katalogu); ubuntu 3.11, jedna komórka. `library/**/*.md` to NIE `docs`: testy czytają teksty skilli dosłownie, a `link` generuje z nich artefakty, więc to `release`. `docs/examples/**` (warstwa testowa przeglądana po katalogu): Markdown to `selected`, inne pliki `release` |

Shardy zależą od systemu, bo darmowa organizacja ma około 20 równoległych jobów, w tym około 5 macOS: czas jobu to czas zestawu przez liczbę shardów plus ok. 8 minut przygotowania (zestaw: Ubuntu 60-80, macOS 80-90, Windows 120-150 min), a `release` i `selected` mają jedną komórkę macOS, więc kolejki do pięciu slotów nie ma i trzy shardy dają ok. 45-55 minut jobu (`SHARDS_BY_OS` w `scripts/ci_plan.py`); poziom `full` ma dwie komórki macOS, czyli 6 jobów testowych i `install-smoke` na pięć slotów, więc dwa joby czekają na zwolnienie slotu. Więcej komórek macOS nie dodawaj bez policzenia jobów: GitHub anuluje job, który nie dostał runnera (widziane po 15 i 28 minutach w biegu 52607569329, w tym po 15 przy jednym jobie macOS w repozytorium, oraz po 61 i 64 minutach w biegu 52705460021), więc mniej jobów zmniejsza to ryzyko, ale go nie usuwa, a anulowany job `test`, także informacyjny, daje porażkę zadania `tests`. W bramce na biegu `full` uruchomionym z gałęzi (`workflow_dispatch`) job komórki informacyjnej anulowany z braku runnera to NOT_RUN, nigdy PASS: trafia do raportu z adnotacją joba i nie blokuje, także gdy `tests` pada wyłącznie przez takie joby; joby blokujące i `install-smoke` muszą przejść. Pełna macierz zostaje na `main`, w nocy i po ręcznym starcie.

Współbieżność: nowy push do PR-a anuluje jego trwające biegi, ale biegi `main` (push, nocny, ręczny) nigdy się nawzajem nie anulują (grupa zawiera rodzaj zdarzenia, `cancel-in-progress` tylko dla `pull_request`).

Wymuszenie przeglądu całego zestawu w PR (poziom `release`): etykieta `ci:full` (dodanie etykiety uruchamia CI ponownie), gałąź o nazwie `release/*` albo ręczny start `workflow_dispatch` na gałęzi. Przed wydaniem zestaw pełny musi przejść (PR wydania idzie z `release/*`). Zestaw `selected` to dolna granica
(zob. „Zestaw modułów przy scalaniu”): nie widzi importów dynamicznych ani poleceń znanych tylko z nazwy; to, co przepuści, łapie bieg `full` po scaleniu do `main` i nocny.
Lokalna próba decyzji: `python3 scripts/ci_plan.py --event pull_request --head-ref x --changed docs/cli.md` (bez gita), z gitem: `--base <sha> --head HEAD`. Podział na shardy: `python3 scripts/ci_shards.py --shards 4 --check`.

Workflow `rust-wheel` (`.github/workflows/rust-wheel.yml`) buduje i sprawdza koło modułu natywnego na trzech systemach (joby, `paths`
i warunki opisuje „CI modułu (workflow `rust-wheel`)”). Nie publikuje, nie dokłada plików do wydania, ma tylko `contents: read` i **nie
jest wymaganym checkiem**, więc jego czerwony wynik nie blokuje scalenia: trzeba go przeczytać. Sam push gałęzi roboczej go
nie uruchamia. W `ci` zmiana w `rust/` daje poziom `release` (ścieżka spoza analizy modułów).

Workflow `release-smoke` (`.github/workflows/release-smoke.yml`) po tagu `v*` sprawdza CHANGELOG względem tagu i instalację z tagu na trzech systemach (`uv tool install` z gita, `install.sh` przez `curl | sh`, na Windows `install.ps1` udokumentowaną jedną linią i formą z argumentami). Jego kroków nie da się sprawdzić przed tagiem.

## Teksty interfejsu (i18n)

Teksty Kokpitu, serwera prototypów i komunikatów leżą w katalogu `skillsync_workflow/data/i18n/`: `<język>.json` (np. `pl.json`, `en.json`)
oraz fragmenty `<język>.<przestrzeń>.json` (np. `pl.proto.json`); ten sam klucz w dwóch plikach jednego języka to błąd ładowania (`skillsync_workflow/i18n.py`).
Dwa miejsca trzymają wygenerowane kopie katalogu i nie edytuje się ich ręcznie:

```bash
python3 scripts/sync_renderer_defaults.py [--check]   # blok DEFAULT_TEXTS w library/skills/dashboard/assets/dashboard-render.js (z pl.json)
python3 scripts/sync_proto_i18n.py [--check]          # blok proto-i18n w skillsync_workflow/prototype_server.py (z <język>.proto.json)
python3 scripts/sync_proto_locks.py [--check]         # blok GENERATED proto-locks w skillsync_workflow/prototype_server.py (z skillsync_workflow/locks.py)
```

`--check` nie zapisuje niczego i kończy się kodem 1 przy rozjeździe; pilnują tego testy `tests/test_skillsync_dashboard_renderer_i18n.py`
i `tests/test_skillsync_proto_i18n.py`. Reguły i granice: [domain/i18n-ui](domain/i18n-ui.md).

### Strażnik języka: reakcja na błąd

`tests/test_skillsync_language_guard.py` pilnuje, że komunikaty CLI, odmowy haków i pola tekstowe JSON nie są po polsku, także gdy polski tekst nie ma polskich liter (lista słów polskich w tym pliku). Skanuje stałe tekstowe i f-stringi w `skillsync_workflow/**/*.py`, w skrypcie `skillsync` i w `library/hooks/`, a komendy z listy uruchamia przy manifeście `pl`.

Gdy strażnik zgłosi tekst:

1. Napisz go po angielsku. Gdy ma być widoczny człowiekowi w języku efektywnym (strona, stderr, monit), przenieś go do katalogu `skillsync_workflow/data/i18n/` (`pl.<przestrzeń>.json` i `en.<przestrzeń>.json`).
2. Wyjątek w liście `EXCEPTIONS` tego testu wpisuje się tylko z powodem i po przeglądzie. Nie wyciszaj testu i nie usuwaj asercji.
3. Wyjątek jest przypięty do pliku i funkcji: po przeniesieniu kodu przepnij go na nowe miejsce (ta sama funkcja, ten sam tekst). Bieg punktowy kroku z nowymi tekstami albo przeniesionym kodem obejmuje `tests.test_skillsync_language_guard`, `tests.test_skillsync_dashboard_i18n` (lista `SOURCES`) i testy czytające źródła: skanujące cały pakiet (te, które `scripts/merge_modules.py` wybiera regułą `sources`) oraz czytające konkretny plik po nazwie albo ścieżce. Tych drugich reguła `sources` nie obejmuje: znajdź je w `tests/` po starej i nowej nazwie pliku.

Kategorie wyjątków (każdy wpis ma powód): `protocol-token` (token protokołu czytany przez parser), `document-parser` (regex czytający polskie dokumenty użytkownika), `quoted-token` (angielski komunikat cytujący token), `quoted-heading` (cytat nagłówka polskiego dokumentu), `control-code` (wartość sterująca raportu, np. kod bramki prototypu), `contract` (stała, której treść czyta program albo która trafia do repozytorium użytkownika), `program-line` (linia czytana przez program), `catalog-mirror` (polskie lustro katalogu, którego nie wypisuje się), `human-embedded` (osadzony tekst serwera widoczny człowiekowi), `data` (dane, np. wartości tabel), `name` (nazwa), `tool-output` (tekst zewnętrznego narzędzia). Kategorie tymczasowe (`pending-integration`, `pending-T1d`, `to-decide`) muszą zniknąć przed zamknięciem prac, których dotyczą.

## Próba na projekcie testowym

Nigdy nie sprawdzaj nowego zachowania `link` najpierw na prawdziwym projekcie. Receptura z izolowanym configiem (nic nie jest zapisywane):

```bash
tmp=$(mktemp -d); mkdir -p "$tmp/proj/.github"
cat > "$tmp/config.yaml" <<EOF
layers:
  - {id: core, kind: core, path: <ścieżka do checkoutu repo>, subdir: library}
layer_rules:
  - match: ["**"]
    use: [core]
discover_paths: []
python_command: python3
EOF
cat > "$tmp/proj/.github/.skillsync.yaml" <<EOF
version: 1
project: {name: Org/Projekt, type: local}
skills: [feature]
instructions: {merge: [_base], template: Org-Projekt}
sync: {method: symlink}
tests: {command: "make test"}
EOF
SKILLSYNC_CONFIG="$tmp/config.yaml" ./skillsync link "$tmp/proj" --dry-run
SKILLSYNC_CONFIG="$tmp/config.yaml" ./skillsync instructions "$tmp/proj" --dry-run
```

Prawdziwy `link` na projekcie testowym (też w `$tmp`) pokazuje pełny efekt. Potem `SKILLSYNC_CONFIG=... ./skillsync doctor "$tmp/proj"`
powinien dać PASS. Przed pierwszym `link` doctor zwraca FAIL z powodu braku zainstalowanych skilli i `CLAUDE.md`; to oczekiwane.
`skillsync link` bez ścieżki działa na wszystkich projektach z `discover_paths`.

W recepturze warstwa ma `path` (istniejący checkout); sam `source` bez `layers add` daje warstwę nieobecną
(`[info] Layer core is not present`).

## Tryb symlink i kopia

- Domyślnie generator tworzy dowiązania. `SKILLSYNC_NO_SYMLINK=1` albo `sync.method: copy` wymuszają kopie ze stanem w `.github/.skillsync-state.json`.
- Testy na obu trybach: dowiązania przypinane do trybu symlink, odpowiedniki kopii do trybu copy (zob. sekcja „Skipy”).
- Przed zmianą logiki linkowania uruchom testy w obu trybach.

## Usługa watch

- Usługa `skillsync-watch.service` (Linux, systemd user) uruchamia `watch` i trzyma kod z chwili startu. Po zmianie generatora: `skillsync-ctl restart`.
- Plik unitu leży poza repo, w katalogu użytkownika systemd; `ExecStart` wskazuje dowiązanie `skillsync` do watch.
- Watch linkuje automatycznie przy każdej zmianie w warstwach. Przy wieloetapowej zmianie (rename skilla, nowa wersja protokołu) zatrzymaj usługę
  (`skillsync-ctl stop`), wykonaj zmiany, sprawdź `link --dry-run`, potem `skillsync-ctl start`.
- Stan i logi: `skillsync-ctl status`, `skillsync-ctl logs`.

Na macOS i Windows usługi watch nie ma; `skillsync watch` uruchamia się tam ręcznie.

## Windows

- Skopiuj razem `skillsync`, katalog `skillsync_workflow/` i `skillsync-windows.ps1`. Sam `skillsync` bez pakietu nie działa (to wrapper).
- Bootstrapper `skillsync-windows.ps1` z Pythonem 3 i plikiem `skillsync` obok woła `skillsync link <projekt>` i tworzy config, jeśli go brak.
- Nieudany `git pull` warstwy nie przerywa synchronizacji, ale skrypt kończy się kodem 3 i ostrzeżeniem o starych artefaktach. Nieudany `git clone` daje kod 1.
- Bez Developer Mode dowiązania nie działają: generator przechodzi w tryb kopii; wymusisz go `SKILLSYNC_NO_SYMLINK=1` lub `sync.method: copy`.
- Ścieżki w wyjściach JSON i w zapisywanym stanie przechodzą przez `.as_posix()` (nie `str(relative_to(...))`); wywołanie `redact` na kluczu słownika przekazuje `True` (próg sekretu z env: 8 znaków dla kluczy i tekstu). Szczegóły: `docs/lessons/windows-sciezki-json-i-redact-kluczy.md`.
- Test środowiska: `tests/windows/skillsync-windows-check.ps1` (raport `[PASS]/[FAIL]/[SKIP]/[INFO]`, praca na kopii w katalogu tymczasowym).
  Uruchomienie z korzenia repo: `powershell -NoProfile -ExecutionPolicy Bypass -File .\tests\windows\skillsync-windows-check.ps1`.
- Windows nie ma backendu własności procesów: `env up` i `env down` zwracają BLOCKED.

Zakres obsługi Windows to tryb kopii, CLI, `link` i `doctor` (bez usługi, bez `flock` i TTY), zgodnie z tabelą wsparcia. Windows i macOS są w macierzy CI (zob. „CI”); na Windows zadanie testowe nie blokuje scalenia, więc dowód z Windows zbierz własnym biegiem (`tests/windows/skillsync-windows-check.ps1`, `scripts/windows_shim_check.py`).

## Reguły zmian w kodzie

- **Rozwijanie skilli ma dwie implementacje** (`skillsync_workflow/projectcfg.py:expand_skills` i `skillsync_workflow/common.py:expand_project_skills`) oraz zduplikowane stałe (`WORKFLOW_SKILL`, `LEGACY_WORKFLOW_SKILL`, `WORKFLOW_COMPANIONS`, `REMOVED_SKILL_ALIASES`, w obu plikach: `projectcfg.py:19-24`, `common.py:1123-1127`). Zmieniaj obie; `tests/test_skillsync_dispatch.py` pilnuje zgodności.
  Nowy kod importuje konfigurację projektu z `projectcfg.py`, nie z `cli.py`; `cli.py` tylko re-eksportuje te nazwy (aliasy w 2.12.x i 2.13.x, `cli.py:22-28`). Moduły `generator` nie importują `cli`.
  Reguła importów `projectcfg.py`: na poziomie modułu `boundary`, `claude_manifest`, `common`; `layers` i `project_context` ładowane przy użyciu (`projectcfg.py:_layers_module`, import w funkcji), bo koszt importu; strażnik: `ImportProbe` w `tests/test_skillsync_m4_generator.py`. Krawędzi `generator` → `cli` zabrania `GeneratorEdges` w tym samym pliku.
- **Reguła importów (czas startu CLI):** `skillsync --version` i komendy z `cli.py` nie mogą ładować modułów poleceń workflow, a komenda workflow ładuje tylko swój moduł (`cli.main` najpierw czyta pierwszy argument, potem importuje: `--help`, `completion`, `setup` (instaluje completion w procesie) i nieznana komenda budują pełne drzewo, a błąd parsera uzupełnia drzewo przed wypisaniem listy komend). Ciężkie moduły (`prototype_server`, `dashboard.core`, `testing.test_run`, `quality`, `http.server`, `http.client`) importuj lokalnie w funkcji, która ich używa, albo przez `skillsync_workflow/lazymod.py:lazy_module` (stały `server.` w `prototype.py`; odczyt, zapis i `mock.patch.object` przechodzą do prawdziwego modułu). Stałej z ciężkiego modułu nie używaj na poziomie modułu (kopia z testem równości, jak `MAX_COMMENTS_READ`). Test, który podmienia nazwę przez `mock.patch("skillsync_workflow.<moduł>.<nazwa>")`, wymaga, by nazwa była nazwą modułu, więc przy przenoszeniu importu do funkcji sprawdź testy (`grep`). Pomiar: `python3 -X importtime skillsync --version`; strażnik: `tests/test_skillsync_import_budget.py` (zbiór modułów, nie czas).
- **Nowa komenda workflow:** moduł w `skillsync_workflow/` z `register(subparsers)` i handlerem zwracającym kod wyjścia (`emit(report)`); wpis w tabeli `COMMAND_MODULES` w `skillsync_workflow/__init__.py` (moduł, jego komendy, kolejność z `--help`; tabelę porównuje `tests/test_skillsync_import_budget.py` z tym, co moduł rejestruje); `help` komendy, jej flag i `description` (grupy także) po angielsku, w ASCII; wpis w `EXIT_CLASS` w `skillsync_workflow/cli_help.py` (klasę kodu potwierdź w handlerze, nie z pamięci); testy; opis w [cli](cli.md) (wiersz w spisie i sekcja).
- **Komenda synchronizacji:** parser w `skillsync_workflow/cli.py:main` i funkcja `cmd_*` w tym samym pliku; `help` każdej flagi i `help` komendy, wpis w `EXIT_CLASS` (`cli_help.py`), wiersz w spisie i sekcja w [cli](cli.md).

- **Nowy artefakt hosta:** builder wywoływany w `link_project`, obsługa `--dry-run`, reguła własności (nie nadpisuj ręcznych plików), wpisy gitignore, sprzątanie osieroconych plików, testy i opis w [architecture](architecture.md).
- Komendy wykonujące polecenia (`--run`) pobierają je tylko z zaufanego manifestu lub warstwy. Ścieżki stanu przechodzą przez kontrolę `storage.py:state_path`
  (bez dowiązań i wyjścia z projektu). Wynik przechodzi przez `common.py:redact`.
- **Nowe polecenie z dwoma argumentami pozycyjnymi albo opcjonalnym pozycyjnym** (`nargs='?'`/`'*'`): argparse Pythona przed 3.12 dopasowuje opcjonalny pozycyjny pusto przed opcjami, więc `polecenie <a> --json <b>` kończyło się `unrecognized arguments`. Parsery liściowe rdzenia czytają argumenty przemieszane (`skillsync_workflow/argtools.py:IntermixedParser`, włączane w `cli.main` tylko na Pythonie < 3.12; od 3.12 nic się nie zmienia). Nie używaj w takim poleceniu `nargs=REMAINDER` ani grupy wzajemnie wykluczającej z argumentem pozycyjnym (parser zostaje wtedy standardowy, a `tests/test_skillsync_argparse_positionals.py` zgłasza polecenie). Tabela poleceń w tym teście jest generowana z definicji parserów; dowód na 3.11: `python3.11 -m unittest tests.test_skillsync_argparse_positionals` musi przejść.
- Po zmianie kontraktu (nazwy skilli, ścieżki artefaktów, klucze manifestu, kody wyjścia): testy oraz aktualizacja [cli](cli.md), [manifest](manifest.md),
  [architecture](architecture.md) i `skills/skillsync/SKILL.md` w warstwie `core`.
- Zmiana `docs/upgrading.md`: nagłówki `## Przejście …` muszą być unikalne, a sekcja przejścia na bieżącą wersję generatora musi istnieć; pilnuje tego `tests/test_skillsync_upgrading_headings.py`.
- Testy czytają dokumenty także po dosłownych nagłówkach. Po zmianie albo przeniesieniu nagłówka, również przy rozwiązywaniu konfliktu w rebase, przed pełnym biegiem uruchom moduły czytające zmieniony plik (`grep -lF '<nazwa pliku>' tests/test_*.py`): `scripts/merge_modules.py` dla zmian samych dokumentów dobiera tylko strażników z `GUARDS`.
- Istotna zmiana generatora lub CLI: wpis w `CHANGELOG.md` w sekcji `[Unreleased]`. Zmiana sekcji **Breaking** wymaga opisu zmiany niezgodnej.

### Help i kody wyjścia w `--help`

`tests/test_skillsync_cli_help_guard.py` sprawdza `skillsync --help` na całym drzewie parsera. Wspólny odczyt drzewa jest w
`tests/parser_tree.py`: to jedyne miejsce testów, które używa prywatnego API argparse. Reguły:

- G1: każdy węzeł i każdy argument ma `help`. G2: każda komenda liściowa i grupa ma `description`.
- G3: każda komenda liściowa ma wpis w `EXIT_CLASS`, a jej epilog `Exit codes:` podaje dokładnie kody klasy (tabela klas: [statuses-and-exit-codes](domain/statuses-and-exit-codes.md)). G3b uruchamia naprawdę reprezentantów klas. Znana granica: `serve` nie jest uruchamiany do kodu 0.
- G4: domyślna wartość jest w wyrenderowanym tekście `help`.
- G5: każda komenda najwyższego poziomu jest w tabeli „Spis komend” w `docs/cli.md` z poprawnym linkiem i kotwicą.
- G6: flagi wymagane występują w opisie komendy w `docs/cli.md`, a flagi wymienione obok komendy istnieją w jej parserze (uproszczenie: jednostka tekstu zakotwiczona w komendzie).
- G7: teksty są po angielsku, w czystym ASCII.
- G8: wyjątki od G1–G7 (zob. niżej). G9: pełny rendering `--help` przy szerokości 80 i 200 kolumn.

Tekst `EXIT_CLASS`, `EXIT_CLASSES` i `CUSTOM_EPILOG` jest w `skillsync_workflow/cli_help.py`. Epilog ustawia `finish(parser)`, które `cli.main` wywołuje raz po zarejestrowaniu wszystkich komend.

Wyjątki: `tests/data/cli_help_exceptions/<paczka>.yaml` (paczki to litery reguł, np. `G.yaml`). Każdy wpis ma klucz `path` (ścieżka komendy), `rule` i `dest` oraz niepusty `reason`. Wpis, który nie pasuje już do żadnego znaleziska, jest błędem: usuń go, gdy luka jest usunięta. Górna granica `MAX_EXCEPTIONS` w strażniku tylko spada. Nowy wyjątek dopisuje się tylko z uzasadnieniem, a najpierw poprawia się tekst.

Uruchomienie:

```bash
python3 -m unittest discover -s tests -p test_skillsync_cli_help_guard.py
```

## Kontrola przed commitem

```bash
python3 -m py_compile skillsync skillsync_workflow/*.py skillsync_workflow/dashboard/*.py skillsync_workflow/security/*.py skillsync_workflow/testing/*.py skillsync_workflow/testing/test_adapters/*.py
bash -n skillsync-ctl
python3 -m unittest discover -s tests -p 'test_skillsync*.py'
```

Dla zmiany linkowania dodatkowo: `link --dry-run` na projekcie testowym (receptura wyżej).

**Rdzeń nie przechowuje specyfikacji, planów zadań, milestone'ów ani planu wydań.** Repozytorium jest publiczne: pliki pod `docs/specs/`, `docs/plans/` i `docs/milestones/` oraz `docs/releases.md` nie są śledzone, a w plikach poza `tests/` nie wskazujemy konkretnych (datowanych) specyfikacji ani planów; piszemy opis bez ścieżki. Pilnuje tego `tests/test_skillsync_repo_hygiene.py` (w CI na każdym PR). Konwencja katalogów projektu użytkownika (`docs/specs/*.md`, `docs/plans/*.md`), z której korzysta generator, pozostaje opisana normalnie.

Rdzeń ignoruje `/docs/specs/`, `/docs/plans/`, `/docs/milestones/` i `/docs/releases.md` w korzeniowym `.gitignore` (wpisy zakotwiczone, więc fikstury `tests/fixtures/**/input/docs/{specs,plans}/` pozostają śledzone i nieignorowane). Strażnik higieny (`test_skillsync_repo_hygiene.py`) sprawdza to przez `git check-ignore --no-index -v` i wywołuje `specs_info(REPO, {})`, które musi dać `tracked: false`, `source: gitignore`. Testy `check-ignore` używają środowiska z `skillsync_workflow/specs.py` (`_git_env`: bez zmiennych `GIT_*`, `HOME` i `XDG_CONFIG_HOME` wskazują na nieistniejący katalog, `GIT_CONFIG_GLOBAL=/dev/null`, `GIT_CONFIG_NOSYSTEM=1`), żeby wynik nie zależał od konfiguracji maszyny. Zmiana wpisu w `.gitignore` wymaga aktualizacji tego testu i tej sekcji.

To wyjątek rdzenia: w innych projektach `docs/milestones/` i `docs/releases.md` są śledzone w gicie także wtedy, gdy `docs/specs/` i `docs/plans/` są ignorowane. W rdzeniu te pliki istnieją tylko w checkoucie źródłowym; sesja koordynująca archiwizuje je w repozytorium operacyjnym (po zamknięciu milestone'a i przed usunięciem albo ponownym sklonowaniem checkoutu).

## Strażnik wycieków na maszynie dewelopera

Pełne sprawdzenie (`skillsync leakcheck . --require full`) potrzebuje plików tożsamości innych celów niż publiczny rdzeń.
Strażnik w hooku i w CI patrzy na zakres zmian (`--range`, `--staged`, tekst PR-a), więc plik dodany, zanim jego termin trafił do plików tożsamości, wychodzi dopiero przy skanie całości. Przed wydaniem uruchom `skillsync leakcheck . --target core --worktree --require full` i `skillsync leakcheck . --target core --history` (pełny skan drzewa i historii, na maszynie z plikami tożsamości).
Nie trzymamy ich w tym repo: wskaż katalog w configu maszyny (`~/.config/skillsync/config.yaml`, albo ścieżka z `SKILLSYNC_CONFIG`):

```yaml
leakguard:
  identity_dir: <katalog z plikami tożsamości>/leakguard
```

Z ustawionym `identity_dir` `--require full` działa bez osobnego configu pomocniczego. Szczegóły pola: [configuration](configuration.md#strażnik-wycieków-leakguard).
`skillsync layers check --isolation` szuka plików tożsamości w katalogu biblioteki warstwy (korzeń `layer.yaml`), nie w całym klonie. Pliki w `leakguard.identity_dir` (tożsamości wszystkich celów maszyny, także tych, które nie są warstwami, np. repo wtyczki) są pomijane, gdy ich właściciel jest skonfigurowanym `leakguard.targets`; właściciel spoza `targets` i spoza `isolation.allowed_layers` nadal daje `isolation-foreign-identity`, a ta sama tożsamość w bibliotece warstwy też.

Po sklonowaniu repo do rozwoju zainstaluj hooki strażnika: `skillsync leakguard install-hook <klon>`. Worktree dzielą `.git/hooks` klonu, więc jedna instalacja obejmuje wszystkie; bez niej push nie przechodzi przez strażnika (przy `core.hooksPath` poza `.git` komenda odmówi i trzeba wołać `leakcheck` ręcznie). `skillsync leakcheck` w katalogu roboczym klonu celu `public` ostrzega o braku hooków (ostrzeżenie, nie błąd) i podaje polecenie instalacji.

Treść tytułu i opisu każdego PR do publicznego rdzenia skanuje workflow `.github/workflows/pr-text.yml` (job `pr-text (leakcheck)`, `skillsync leakcheck --text`, narzędzie i dodatki `.leakguard/patterns.yaml` z gałęzi bazowej; uruchamia się też po edycji opisu, bez macierzy testów). To nie jest wymagany check rulesetu (jego dodanie jest osobną decyzją o konfiguracji repozytorium); definicja workflow pochodzi z merge ref PR-a, więc job działa już w PR-ze, który go wprowadza, a narzędzie z bazy musi mieć `--text` (1.3.0+).

## Flagi dla narzędzi integracyjnych

Strażnik ma flagi jawnych wejść dla hooków i narzędzi integracyjnych, nie do pracy ręcznej (działają, ale `--help`
ich nie pokazuje): `leakcheck` i `leakguard install-hook` mają `--identity`, `--targets-json` i `--trailer-allow`,
a `leakcheck` i `leakguard patterns` mają `--target-patterns`. W `leakcheck` każda z flag `--identity`, `--targets-json`, `--trailer-allow` zastępuje wejścia
z configu maszyny w całości: bez `--targets-json` cel jest nieznany, więc `--require full` kończy się BLOCKED.

## Eval zachowania skilli

`tools/claude-eval/run.py` jest jedynym wejściem do `claude plugin eval` dla skilli biblioteki; bezpośrednie wywołanie `claude plugin eval` na bibliotece nie jest wspierane. Sprawdza, czy model z wtyczką wykonuje to, co skill zapisuje (np. czyta referencję `ticket-intake` przy kluczu zgłoszenia), względem ramienia bez wtyczki. Każdy przebieg to prawdziwe wywołanie modelu na koncie użytkownika, więc ma koszt i limit. Zalecane jest osobne konto przeznaczone do testów na żywo; wymagany jest tylko `--config-dir`.

```
python3 tools/claude-eval/run.py --model haiku --max-cost-usd 0.5 --config-dir /bezwzględna/ścieżka/profilu [--runs 1..3] [--case glob] [--out katalog] [--dry-run]
```

- Wymagane: `--model` (prosty identyfikator), `--max-cost-usd` (większy od 0, najwyżej 5.0) i `--config-dir` (istniejący katalog bezwzględny bez `..`; profil Claude, z którego idzie koszt). Brak któregokolwiek kończy się odmową przed startem.
- Wymuszone: `--no-publish`, `--trust-plugin` wyłącznie dla skopiowanego katalogu, `--concurrency 1`, `--ablation with-without`. Nigdy: `--scaffold`, `--allow-tools`, `--allow-real-servers`, `--publish-report`, mocki.
- Środowisko dziecka: tylko `PATH`, `HOME`, `LANG`, `LC_*` i `CLAUDE_CONFIG_DIR` z argumentu; katalog roboczy to pusty katalog tymczasowy poza repozytorium. `--dry-run` drukuje polecenie i środowisko bez uruchamiania.
- Biblioteka nie jest dotykana: skille `feature`, `bugfix`, `pre-implement`, `workflow` (oraz `dispatch`, gdy ma `disable-model-invocation`) trafiają jako kopie do `<out>/stage/plugin` razem z `.claude-plugin/plugin.json`; z przypadków kopiowane są tylko `prompt.md` i `graders/*.md`, a po skopiowaniu przypadki są walidowane ponownie. Dowiązania i twarde linki są odrzucane.
- Przypadek (`evals/<nazwa>/prompt.md` + `graders/*.md`) ma zamkniętą listę kluczy (`description`, `tags`, `runs` do 3, `max_turns` do 10, `timeout_seconds` do 300, `allowed_tools` tylko `Read`, `Glob`, `Grep`, `Skill`) i graderów deterministycznych (`regex`, `tool_used`, `tool_order`, `file_exists`). W `tool_used` pole `min` ma domyślnie 1, więc kontrola „nie wywołano” wymaga `min: 0` i `max: 0`.
- Opakowanie zawsze przekazuje `--runs` (domyślnie 3), a `claude plugin eval` daje mu pierwszeństwo, więc `runs` z `prompt.md` jest ignorowane. Domyślne `--out` to `<katalog bieżący>/.skillsync/claude-eval/<czas>`; wynik: `<out>/aggregate.json`, `<out>/report.html`. Kody wyjścia 1 (wynik poniżej progu) i 2 (przerwanie limitem kosztu) pochodzą z `plugin eval` i są przekazywane bez zmian; opakowanie samo zwraca 2 przy błędzie przypadków, a odmowa argumentów kończy się kodem 2 z argparse. Flagi `--claude-bin`, `--evals-dir` i `--library` służą testom.
- Opis, kryteria adopcji i granice wniosków: [claude-plugin-eval](domain/claude-plugin-eval.md).
- Testy opakowania używają fałszywego `claude` (`--claude-bin`) i nie wywołują modelu: `tests/test_skillsync_claude_eval_wrapper.py`, `tests/test_skillsync_claude_eval_cases.py`. Prawdziwe wywołania wymagają zgody na koszt.

## Zadania nieinteraktywne (`claude -p`)

`tools/claude-headless/run.py` jest jedynym wejściem do uruchamiania prawdziwego `claude -p` na zadaniach **poza** pipeline'em `feature` (skill `feature` zabrania `claude -p` zamiast natywnego podumysła). Zadania są doradcze i tylko do odczytu; wynik nie jest bramką merge ani wydania. Opakowanie uruchamia człowiek (albo sesja główna na jego polecenie), nie podumysł w pipeline'ie `feature`.

```
python3 tools/claude-headless/run.py release-audit --tag-from vA --tag-to vB --model sonnet --max-cost-usd 1.5 --config-dir /bezwzględna/ścieżka/profilu [--max-turns N] [--timeout-seconds S] [--repo katalog] [--out katalog] [--dry-run]
python3 tools/claude-headless/run.py docs-drift --ref release/X.Y.Z --model sonnet --max-cost-usd 1.5 --config-dir /bezwzględna/ścieżka/profilu
```

- **Zadania.** `release-audit` (J1): spójność changelogów (`CHANGELOG.md`, `library/CHANGELOG.md`), numeru wersji i dokumentacji z diffem między dwoma tagami. `docs-drift` (J2): zgodność `docs/cli.md` z definicjami argparse na wskazanym refie. Prompt, schemat wyniku i opis wejść: `tools/claude-headless/jobs/<zadanie>/`.
- **Wymuszone flagi** (stała w kodzie, nie do nadpisania z linii poleceń): `-p --output-format json --no-session-persistence --permission-prompts none --restricted --tools Read,Grep,Glob --strict-mcp-config --disable-slash-commands`, `--json-schema` z treścią schematu, `--max-budget-usd` (limit wywołania, wymagany, najwyżej 5 USD), `--max-turns` (domyślnie 25, czyli wartość pomiarów poniżej; najwyżej 30), `--model`. Prompt idzie przez stdin. Nigdy `--bare` (wymaga klucza API, a pracujemy na subskrypcji), `--dangerously-skip-permissions` ani narzędzia zapisujące. `--restricted` jest podstawą: `--setting-sources user` samo ładuje ustawienia profilu, w tym jego hooki, wtyczki i reguły `permissions.allow`.
- **Dane.** Zadanie czyta kopię **publicznej części** rdzenia zbudowaną z tagu albo gałęzi (`git archive` z allowlistą: `CHANGELOG.md`, `README.md`, `docs/*.md`, `docs/domain`, `docs/lessons`, `library`, `skillsync_workflow`, `skillsync`, `skillsync-ctl`), nigdy żywego drzewa roboczego, repozytoriów spoza rdzenia, warstw org i personal, `.skillsync/`, `docs/plans` ani `docs/specs`. Po zbudowaniu kopii skan odmawia startu, gdy cokolwiek spoza allowlisty zostało; dowiązania i hardlinki nie są kopiowane. Dla `release-audit` host dokłada `_audit/diff.patch` (pełny patch changelogów i `docs/*.md`) i `_audit/diffstat.txt` (statystyki reszty); rozmiar tych plików jest ograniczony do 400 KB.
- **Konto i środowisko.** Profil (`--config-dir`) musi być wymieniony w pliku `~/.local/state/skillsync/claude-headless-profiles.txt` (jedna ścieżka bezwzględna na linię; domyślna odmowa, porównanie po rozwinięciu dowiązań); wpisz tam wyłącznie profil osobnego konta przeznaczonego do testów na żywo. Środowisko dziecka: `PATH`, `LANG`, `LC_*`, tymczasowy `HOME` i `CLAUDE_CONFIG_DIR` z argumentu; `cwd` w tymczasowej kopii. `--ledger` i `--profiles-file` można przekierować (testy tego potrzebują): to ochrona przed pomyłką, nie przed celowym obejściem.
- **Księga kosztów konta** (`~/.local/state/skillsync/claude-headless-ledger.json`, zapis pod blokadą pliku, atomowy): licznik wywołań i suma kosztów; łączny budżet i limit wywołań to stałe w kodzie (`tools/claude-headless/run.py`; `--total-budget-usd` może tylko obniżyć sumę). Start odmawia, gdy suma plus limit wywołania przekroczyłaby budżet. Budżet jest łączny dla konta, bez okna czasowego; odnawia go wyłącznie właściciel konta (ręczne przeniesienie pliku księgi). Koszt nieznany (wynik nie-JSON, NaN, brak pola) albo przerwanie liczy się jako limit wywołania.
- **Wynik.** `result.json` (pole `structured_output` sprawdzone własnym walidatorem podzbioru JSON Schema), `raw.json`, `stderr.txt`, `metadata.json` (wersja Claude Code, czas, koszt) w katalogu poza gitem (`.skillsync/claude-headless/<czas>-<pid>/`). Kody: 0 PASS; 1 zadanie nie powiodło się albo wynik niezgodny ze schematem (także brak `structured_output` przy sukcesie `claude`); 2 odmowa przed startem (argumenty, profil, księga, rozmiar wejścia, niepusty katalog wyniku); 3 przerwanie limitem kosztu.
- **Wspólny rdzeń** z opakowaniem `claude-eval`: `tools/claude-headless/claude_headless_core.py` (walidacja limitu kosztu, katalogu profilu i modelu, środowisko dziecka, czytnik frontmattera). Zmiana rdzenia nie zmienia zachowania `claude-eval` (test porównuje jego `--dry-run` z migawką).

**Granice zadań.** Zadania są doradcze: znaleziska traktuj jak podpowiedzi do sprawdzenia w pliku, nie jak werdykt, a narzędzie nie wchodzi do kontroli przed wydaniem. Zadanie widzi tylko to, co wynika z diffu i z niespójności dokumentów (dokument kontra kod, dokument kontra changelog), a nie braki praktyki (czego dokumentacja w ogóle nie opisuje). Typowe fałszywe alarmy to rutynowe podniesienie `core_min`, pliki spoza kopii i twierdzenia nieweryfikowalne z samego diffstat. Wywołania idą na wspólny limit konta, więc uruchamiaj je poza godzinami intensywnej pracy.

## Ręczna próba: pasek statusu i styl `karta`

Próbę wykonuje właściciel w sesji interaktywnej; agent jej nie uruchamia. Wymaga Claude Code ≥ 2.1.97. Używaj osobnego projektu testowego,
nie projektu produkcyjnego. Wynik (wersja Claude Code, CLI czy VS Code, co widać, zrzut tekstu paska) zapisz w „Wynik” planu wydania.
Nie blokuje wydania. Do czasu próby wynik wyświetlania w UI to `NOT_RUN` z powodem „brak sesji interaktywnej”.

1. W manifeście projektu testowego (`.github/.skillsync.yaml`) włącz klucze:
   ```yaml
   claude:
     statusline: true
     output_styles: true
   ```
2. `skillsync link <projekt-testowy> --dry-run`, potem `skillsync link <projekt-testowy>`. Oczekiwane: w `.claude/hooks/` jest `statusline.py`,
   w `.claude/output-styles/` jest `karta.md`, w `.claude/settings.local.json` jest klucz `statusLine` z `refreshInterval` 15.
   `skillsync doctor <projekt-testowy>` nie zgłasza `error`; ma `info` o wymaganiu 2.1.97 i o niepotwierdzonym VS Code, a przy `output_styles` także `info` o stylu `karta` (`/output-style karta`).
3. CLI: w katalogu projektu uruchom `claude`. Zaakceptuj zaufanie do katalogu (pasek działa dopiero po nim).
4. Nadaj nazwę sesji: `/rename pasek-proba`.
5. Pasek ma pokazać jedną linię, np. `session: pasek-proba | <projekt> | <gałąź> | <tryb> | plan <slug> N/M`. Segment bez danych
   jest pominięty. `plan` pojawia się tylko przy planie w statusie `in_progress`.
6. Styl: wpisz `/output-style karta` (wymaga ≥ 2.1.269) i zadaj pytanie o stan pracy. Odpowiedź ma format protokołu kart
   ([multi-session](../library/skills/feature/references/multi-session.md)): pierwsza linia `date: <wynik date>`, potem
   `STATUS <paczka> <akt> <czeka-na>` albo `REPORT DONE|BLOCKED <paczka> commit=… checks=… debt=… retro=…`; dowody z komendą
   i kodem wyjścia, a niewykonane kontrole jawnie jako `NOT_RUN`. Sam plik stylu niczego nie aktywuje; wybór zapisuje się
   w `.claude/settings.local.json` jako `outputStyle`.
7. Brak nazwy sesji (bez `/rename`): pasek nie pokazuje segmentu `session:`, reszta działa. To nie jest błąd. Brak paska w ogóle:
   uruchom `claude --debug` (stderr skryptu), sprawdź `skillsync doctor` i istnienie kopii skryptu. Cudzy pasek w jednym z plików
   ustawień zgłasza `doctor` z nazwą pliku.
8. VS Code: otwórz projekt w VS Code z rozszerzeniem Claude Code. Zapisz, czy pasek się pojawił, oraz wersję rozszerzenia.
   Picker stylów jest od 2.1.257. Brak paska w VS Code to wynik zgodny z dokumentacją, bo wyświetlanie tam jest niepotwierdzone.
9. Powrót: w manifeście ustaw `claude.statusline: false` i `claude.output_styles: false`, potem `skillsync link`. `link` usuwa
   wpis `statusLine` i kopię skryptu paska, jeśli są nasze (kopia zmieniona ręcznie znika razem z wpisem), oraz kopię stylu,
   jeśli jest nietknięta albo zgodna z biblioteką i nieśledzona przez git. Kopia stylu zmieniona ręcznie zostaje
   w `.claude/output-styles/` i usuwasz ją ręcznie. Klucz `outputStyle`, jeśli został zapisany przez `/output-style`,
   usuwasz ręcznie z `.claude/settings.local.json`.

## Pułapki

1. **`doctor` przed `link`**: FAIL (brak zainstalowanych skilli i instrukcji Claude). Po `link` ma być PASS. Same ostrzeżenia dają PASS (exit 0).
2. **Martwe wpisy gitignore po zmianie nazwy skilla**: `link` usuwa osierocone dowiązania (`[clean] Removed obsolete`), ale wpisy `skills/<stara>` w `.claude/.gitignore` i `.agents/.gitignore` zostają; są nieszkodliwe.
3. **Task folder-open** (`.vscode/tasks.json`): generator odświeża ścieżkę tylko w tasku o postaci, którą sam zapisał. Task niestandardowy o tej samej etykiecie zostaje bez zmian.
4. **Usługa watch** uruchamia kod z chwili startu; przy zmianach w wielu krokach zatrzymaj ją.
5. **Pliki generowane** (`CLAUDE.md`, `AGENTS.md`, `.github/copilot-instructions.md`, `.codex/*`) nie są do edycji; zmieniaj warstwę i uruchom `link`, albo `push`.
6. **`.github/.gitignore` zawiera `.skillsync.yaml`**: manifest nie jest śledzony przez git (wymaga `git add -f`).
7. **`sync.library` w manifeście** jest ignorowane z ostrzeżeniem; dobór warstw jest tylko w configu maszyny.
8. **`instructions`** buduje też wszystkie artefakty Codexa (skille, role, `AGENTS.md`), nie tylko instrukcje.
9. **`add`** przepisuje YAML manifestu: traci komentarze i sortuje `skills`.
10. **Cursor**: przy włączonych skillach inne pliki `*.mdc` w `.cursor/rules/` są usuwane jako przestarzałe.
11. **`list`** w kolumnie opisu drukuje `---` (pierwsza linia `SKILL.md`).
12. **`checkpoint`** po awarii procesu może zostawić katalog `<run-id>.lock`; usuń go ręcznie po sprawdzeniu, że nic nie zapisuje.
13. **`smart-test`** wymaga, by projekt był korzeniem repo git; ścieżki wspólne i niezmapowane dają fallback do wszystkich testów (zamierzone).
14. **`SKILLSYNC_CONFIG`** jest czytane przy każdym użyciu (`projectcfg.config_path()` → `layers.config_path()` → `machine_config.config_path()`; `cli.config_path` to alias do `projectcfg`), nie przy imporcie; test może ustawić je w fixture po zaimportowaniu `cli`. Strażnik realnego configu to `machine_config.config_path`: jedna podmiana obejmuje wszystkie odczyty.
15. **Zapis `tasks.json` przez generator** przepisuje plik jako czysty JSON (usuwa komentarze i CRLF); kopia zapasowa jest nadpisywana przy kolejnym odświeżeniu.
16. **Biegi na maszynach zdalnych** (Windows, macOS): logi kopiowane przyrostowo, sprawdzenie śmierci drzewa procesów po PID-ach przed usunięciem katalogów, jedna pula portów na proces, lista modułów bez aliasów powłoki, start w tle na macOS bez `setsid`: reguły w `library/skills/feature/references/prepush-matrix.md` (sekcja „Biegi na maszynie zdalnej”).
17. **Podmiana starej nazwy nie działa po przeniesieniu.** Kod czyta nazwę z modułu, który ją definiuje: `project_context.load_layer_project`
    i `project_context.as_layerset`, `locks.FileLock` i `locks.retry_transient`
    (nie `prototype_server`), `machine_config.config_path` (nie `layers`, które deleguje). Podmiana starej nazwy potrafi przejść pusto (zwykłe przypisanie), więc
    `tests/test_skillsync_kernel_compat.py` (`StalePatches`) zamyka listę takich nazw; nowa podmiana musi celować w nazwę, którą czyta kod.
    Aliasy w `cli` z `projectcfg` i `hooksync`: łatkę na alias nazwy, której `cli` nie czyta (np. `cli.expand_skills`, `cli.config_path`, stałe skilli), zgłasza `StalePatches` (`STALE_NAMES`). Łatka na alias nazwy, którą `cli` czyta (np. `cli.claude_enabled`, `cli.project_skills`, `cli.has_feature`), działa tylko na kod zostający w `cli`, a skaner jej nie zgłasza: ścieżkę w `projectcfg` lub `hooksync` łata się na tym module, a łatkę izolującą sprawdza licznik wywołań (nie sama podmiana).
    `fsutil.is_link`, `fsutil.path_case_key` i `fsutil.clean_path` mają te same obiekty w `layers` pod starymi nazwami: `mock.patch.object(layers, 'is_link', …)`
    działa na kod `layers`, ale nie dociera do `fsutil.clean_path` ani do `security.leakguard`; granicę pokazuje
    `test_a_patch_of_is_link_reaches_only_the_module_that_looks_the_name_up` (`tests/test_skillsync_layers_merge.py`), a nie lista `StalePatches`.
18. **Podmiana globala modułu serwera nie dociera do blokad.** `mock.patch.object(prototype_server, 'time')` nie wpływa na `locks`; podmieniaj
    `locks.time`. Nazwy `_WINDOWS`, `TRANSIENT_RETRY_SECONDS` i `_try_lock_fd` w module `prototype_server` nie istnieją w pakiecie (zob. „Blok generowany blokad”).
19. **PowerShell 5 (Windows)**: skrypt pomocniczy z polskimi znakami zapisany bez BOM bywa niepoprawnie odczytany przez parser; zapisuj z BOM albo bez polskich znaków. Wyjście natywnej komendy na stderr przy `2>&1` jest pokazywane jako błąd mimo kodu wyjścia 0: oceniaj `$LASTEXITCODE`, nie tekst.
