---
title: "Pakiety rdzenia, mapa wiedzy i budżety per pakiet"
tags: [skillsync, packages, boundaries, knowledge, route, budgets, import-graph]
source: "scripts/packages.yaml, scripts/import_graph.py (`build_report`, `knowledge_report`, `violations`), skillsync_workflow/cli.py (`register_providers`, `register_subcommands`), skillsync_workflow/contrib.py, tests/test_skillsync_package_knowledge.py, tests/test_skillsync_import_graph.py, stan 2026-12-30"
verified: 2026-12-30
---
# Pakiety rdzenia, mapa wiedzy i budżety per pakiet

Źródło: `scripts/packages.yaml` (mapa, `version: 1`), `scripts/import_graph.py` (raport granic i wiedzy, `schema: 1`).
Instrukcja uruchamiania i kody wyjścia: [docs/development.md](../development.md), „Granice pakietów”. Ten rekord opisuje pojęcia
i stan mapy; liczby mierzy skrypt, nie ten plik.

## Pojęcia

- **Pakiet (logiczny):** grupa modułów `skillsync_workflow` z `scripts/packages.yaml`; kolejność grup to warstwy. Nie oznacza pakietu
  Pythona. Źródło: `scripts/packages.yaml`.
- **Budżet wiedzy pakietu:** `knowledge.max_bytes` w mapie: limit bajtów rekordów, które `route` zwraca dla jednego modułu pakietu; tylko
  raport. Źródło: `scripts/import_graph.py` (`knowledge_report`).
- **Krawędź łamiąca:** import modułu z pakietu, który na liście mapy stoi niżej niż importujący; raport, błąd tylko dla `strict`.
  Źródło: `scripts/import_graph.py` (`violations`).
- **Wyjątek zgodności (`compat`):** zamknięta lista pojedynczych krawędzi w górę, honorowana tylko wtedy, gdy każdy import krawędzi wykonuje się dopiero przy użyciu (w funkcji, lambdzie albo przez `lazy_module`); wpis bez krawędzi to błąd. Nie wyłącza kontroli: import na poziomie modułu zostaje naruszeniem. Źródło: `scripts/packages.yaml`, `scripts/import_graph.py` (`check_compat`, `compat`, `refused_compat`, `unused_compat`).
- **Warstwa czytania (Kokpitu):** funkcje czytające plany, specy, checkpointy, dokumenty i git projektu bez wiedzy o Kokpicie: `doctext`, `gitread`, `netaddr` (jądro), `plan_text`, `plan_docs`, `waiting` (`workflow`); używają ich `status`, `plan_fresh`, `review_rounds`, `prototype` i sam Kokpit. Nie mylić z warstwą biblioteki (`core`, `org`, `personal`). Źródło: spec CORE-2110-M3, R2, 2026-12-22.
- **Warstwa widoku (Kokpitu):** to, co Kokpit buduje z warstwy czytania (`build_status`, zgody, czasy, rejestracja poleceń), w pakiecie `dashboard` (`skillsync_workflow/dashboard/`, `strict`); moduł spoza Kokpitu jej nie importuje (lista `compat` jest pusta). Źródło: spec CORE-2110-M3, 2026-12-22.
- **Alias starej nazwy modułu:** stara nazwa przeniesionego modułu (np. `skillsync_workflow.dashboard_http`) daje ten sam obiekt modułu co nowa (`skillsync_workflow.dashboard.http`); tabela `_MOVED_TO` w `skillsync_workflow/__init__.py` (stara nazwa → pełna nowa), okres w komentarzu tabeli. Moduł, którego nazwa stała się pakietem (dawny `skillsync_workflow.dashboard`), aliasu nie ma: odczyt atrybutu daje `AttributeError` z nową nazwą, a `from … import <nazwa>` ogólny `ImportError` bez niej. Nie mylić z aliasem skilla ani tokenu protokołu. Źródło: spec CORE-2110-M3, R1, 2026-12-22.

## Pakiety i warstwy

Pakiet to logiczna grupa modułów `skillsync_workflow` (nie pakiet Pythona). Kolejność na liście to warstwy: pakiet może importować
siebie i pakiety wyżej na liście; import pakietu niżej to krawędź łamiąca (raport). Kolejność jak w mapie:

| Pakiet | Moduły (przykład) | Rola |
|---|---|---|
| `kernel` | `common`, `locks`, `machine_config`, `secret_words`, `i18n`, `limits`, `storage`, `doctext`, `gitread`, `netaddr`, `__init__` | wspólne narzędzia, blokady plików, ścieżka configu maszyny, odczyt dokumentów i gita projektu, adresy maszyny, `__version__`; nie importuje wyższych pakietów |
| `security` | `security.leakguard`, `security.attribution`, `security.winacl` (fizycznie `skillsync_workflow/security/`) | API strażnika wycieków, atrybucje stopek narzędzi AI, uprawnienia Windows; importuje tylko jądro |
| `generator` | `layers`, `linkage`, `catalog`, `setup_wizard`, `guardhook`, `leakguard_cli` | warstwy, `link`, katalog skilli, wpisy haków i reguły ustawień hosta, polecenia `leakcheck` i `leakguard` |
| `workflow` | `quality`, `status`, `spec_*`, `plan_*` (w tym `plan_text`, `plan_docs`), `waiting`, `runs`, `dispatch`, `dashboard_listen`, `dashboard_worktrees`, `dashboard_history`, `tool_detect`, `gate_lines`, `contrib`, `testing.test_gate`, `testing.test_events`, `testing.test_adapters.karma_line` | `route`, `doctor`, statusy, przebiegi, czytanie planów i checkpointów, ustawienia i historia Kokpitu, rozpoznawanie komendy testów, linie bramki prototypu, rejestr dostawców `doctor` i `readiness`; trzy moduły fizycznie w `testing/`, ale należą do `workflow` (wyjątek, zob. niżej) |
| `testing` | `testing.test_run`, `testing.test_reports`, `testing.test_adapters.*` (bez trzech modułów wymienionych w `workflow`; fizycznie `skillsync_workflow/testing/`) | `test-run` i adaptery narzędzi testowych |
| `prototypes` | `prototype`, `prototype_server` | prototypy i serwer komentarzy |
| `dashboard` | `dashboard.core`, `dashboard.http`, `dashboard.identity`, `dashboard.servers`, `dashboard.*` (fizycznie `skillsync_workflow/dashboard/`) | Kokpit, tożsamość właściciela i serwery |
| `cli` | `cli`, `cli_help`, `__main__` | wejście poleceń; `register_subcommands`, `register_providers` (zgłasza dostawców `doctor` i `readiness` pakietów `prototypes` i `dashboard`) |

Lista `strict` w mapie (pakiety, których krawędzie łamiące kończą skrypt kodem 1) to wszystkie osiem pakietów: `kernel`, `security`, `generator`, `workflow`, `testing`, `prototypes`, `dashboard` i `cli`. Jądro nie ma krawędzi w górę.
Lista wyjątków `compat` jest pusta (`compat: []`); test przypina listę. Czytniki
`checkpoints.md` leżą w jądrze (`checkpoint_log`). Zasady i kroki przy zmianie jądra:
[development](../development.md#jądro-bez-zależności-w-górę-strict).

## Przypisanie modułu

Każdy moduł należy do dokładnie jednego pakietu. Wzorce są fnmatch (np. `dashboard.*`, `testing.*`, `milestone*`); pakiet `testing` to `testing` i `testing.*`. Moduł
bez pakietu albo w dwóch to błąd testu `test_skillsync_import_graph` (kod 1), który działa też, gdy PR tylko dodaje moduł. Nazwa wpisana dosłownie w jednym pakiecie
wygrywa ze wzorcem innego; dwa dosłowne wpisy albo same wzorce w dwóch pakietach to moduł w dwóch pakietach. Wyjątek od wzorca `testing.*`:
`testing.test_gate`, `testing.test_events` i `testing.test_adapters.karma_line` leżą w `skillsync_workflow/testing/`, ale ich dosłowne wpisy w `scripts/packages.yaml` przypisują je do `workflow`. Import względny modułu, którego nie ma, to też kod 1
(pole raportu `missing_imports`).

## Mapa wiedzy pakietu

Każdy pakiet ma blok `knowledge`: `sample` (moduł, na którym test wywołuje `route --files`, największy moduł pakietu wg linii), `expect`
(rekordy, które musi zwrócić), `max_bytes` (budżet). Test `test_skillsync_package_knowledge` sprawdza, że `expect` jest w wyniku `route`,
że `sample` należy do pakietu, że raport czyta budżet z mapy (przekroczenia nie sprawdza) i że żaden `expect` nie jest rekordem `load: bootstrap` (ten wraca zawsze, więc nic nie sprawdza).

Budżet to maksimum bajtów rekordów `docs/domain` i `docs/lessons` (bez bootstrapu), które `route` zwraca dla jednego modułu pakietu.
Mierzy się maksimum per pakiet, nie medianę: budżet musi pokryć najgorszy moduł, bo to on wyznacza koszt agenta. Wartość początkowa to
pomiar zaokrąglony w górę do 8 KiB. Budżet jest tylko raportem (`over_budget`) i nie zmienia kodu wyjścia.

Aktualne `sample`, `expect` i `max_bytes` są w `scripts/packages.yaml`; maksima, przekroczenia i moduły bez rekordu pokazuje sekcja
„Knowledge per package” raportu `scripts/import_graph.py`.

## Reguła przypisań `paths`

- Rekord o temacie całego obszaru (duży rekord, ogólny opis) nie dostaje `paths` na duży moduł tylko dlatego, że wspomina go w jednym
  zdaniu. Taki `paths` dokłada cały rekord do każdego `route` na tym module i przepycha budżet pakietu. Wzmianka wystarcza do tematu
  (`tags`, `route --topic`).
- Przypisanie `paths` na konkretny moduł jest właściwe, gdy rekord opisuje ten moduł (reguły, kody wyjścia, format).
- Zawężenie globu (z `skillsync_workflow/**` na konkretne moduły) robi się po odczycie rekordu i kodu; zawężenie ukrywa rekord
  przy zmianie innego pliku, więc każdy taki rekord musi być w `expect` swojego pakietu, jeśli pakiet go wymaga.
- Jeśli frontmatter rekordu ma `paths`, muszą być takie same jak w indeksie (test `test_frontmatter_paths_equal_the_index`).

## Rekordy o pakietach

Ten rekord ma `paths` tylko na `scripts/` i testy skryptu. Nie obejmuje modułów `skillsync_workflow`, więc nie zmienia budżetów
pakietów ani ich `expect`.
