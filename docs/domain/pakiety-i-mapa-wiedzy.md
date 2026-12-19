---
title: "Pakiety rdzenia, mapa wiedzy i budżety per pakiet"
tags: [skillsync, packages, boundaries, knowledge, route, budgets, import-graph]
source: "scripts/packages.yaml, scripts/import_graph.py (`build_report`, `knowledge_report`, `violations`), tests/test_skillsync_package_knowledge.py, tests/test_skillsync_import_graph.py, stan 2026-12-06 (po M2)"
verified: 2026-12-06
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

## Pakiety i warstwy

Pakiet to logiczna grupa modułów `skillsync_workflow` (nie pakiet Pythona). Kolejność na liście to warstwy: pakiet może importować
siebie i pakiety wyżej na liście; import pakietu niżej to krawędź łamiąca (raport). Kolejność jak w mapie:

| Pakiet | Moduły (przykład) | Rola |
|---|---|---|
| `kernel` | `common`, `locks`, `machine_config`, `secret_words`, `i18n`, `limits`, `storage`, `__init__` | wspólne narzędzia, blokady plików, ścieżka configu maszyny, `__version__`; nie importuje wyższych pakietów |
| `security` | `security.leakguard`, `security.attribution`, `security.winacl` (fizycznie `skillsync_workflow/security/`) | API strażnika wycieków, atrybucje stopek narzędzi AI, uprawnienia Windows; importuje tylko jądro |
| `generator` | `layers`, `linkage`, `catalog`, `setup_wizard`, `guardhook`, `leakguard_cli` | warstwy, `link`, katalog skilli, wpisy haków i reguły ustawień hosta, polecenia `leakcheck` i `leakguard` |
| `workflow` | `quality`, `status`, `spec_*`, `plan_*`, `runs`, `dispatch` | `route`, `doctor`, statusy, przebiegi |
| `testing` | `testing.test_run`, `testing.test_gate`, `testing.test_events`, `testing.test_reports`, `testing.test_adapters.*` (fizycznie `skillsync_workflow/testing/`) | `test-run`, bramka testów i adaptery narzędzi testowych |
| `prototypes` | `prototype`, `prototype_server` | prototypy i serwer komentarzy |
| `dashboard` | `dashboard_*`, `servers` | Kokpit i serwery |
| `cli` | `cli`, `cli_help`, `__main__` | wejście poleceń |

Lista `strict` w mapie (pakiety, których krawędzie łamiące kończą skrypt kodem 1) to dziś `kernel`, `security` i `testing`. Jądro nie ma krawędzi w górę.
Lista wyjątków `compat` jest pusta (`compat: []`); test sprawdza, że lista jest zamknięta. Czytniki
`checkpoints.md` leżą w jądrze (`checkpoint_log`). Zasady i kroki przy zmianie jądra:
[development](../development.md#jądro-bez-zależności-w-górę-strict).

## Przypisanie modułu

Każdy moduł należy do dokładnie jednego pakietu. Wzorce są fnmatch (np. `dashboard_*`, `testing.*`, `milestone*`); pakiet `testing` to `testing` i `testing.*`. Moduł
bez pakietu albo w dwóch to błąd testu `test_skillsync_import_graph` (kod 1), który działa też, gdy PR tylko dodaje moduł.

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
