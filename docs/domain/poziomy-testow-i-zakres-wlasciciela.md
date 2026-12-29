---
title: Poziomy testów rdzenia (krok [T], bramka przed scaleniem, wydanie), zakres właściciela i selektor testów
tags: [skillsync, test-run, smart-test, selector, merge, ci, release, testing, terminology]
paths: ['skillsync_workflow/selection.py', 'skillsync_workflow/testing/test_run.py', 'scripts/merge_modules.py', 'scripts/ci_plan.py', 'scripts/ci_run_modules.py', 'library/workflow/projects/BATUSystems-Skillsync.yaml', 'tests/test_skillsync_smart_selection*.py', 'tests/test_skillsync_merge_modules_owner.py', 'tests/test_skillsync_test_run*.py']
source: skillsync_workflow/selection.py (`execute_selector`, `selector_state`, `SELECTOR_FALLBACK_CODES`), skillsync_workflow/testing/test_run.py (`_selected`, `_selected_check`, komunikaty `narrowed to`, `full run of check`), scripts/merge_modules.py (`select_owner`, `owner_result`, `UNCERTAIN_PATHS`, `--scope`), scripts/ci_plan.py (poziomy `selected`, `release`, `full`; `FULL_PATHS`), scripts/ci_run_modules.py (`main`), skillsync_workflow/common.py (`deep_merge`, `validate_workflow`), library/workflow/projects/BATUSystems-Skillsync.yaml (`testing.selector`, `validation.checks`, `skillsync-unit`); stan 2026-12-28
verified: 2026-12-29
---
Reguła: poziomy testów rdzenia nie zastępują się nawzajem. Krok `[T]` daje dowód kroku planu. Bramka przed scaleniem to zestaw
z `ci_plan.py` (poziomy `selected`, `docs`, `release`; `selected` jest podzbiorem; `full` to push, harmonogram i `workflow_dispatch`, nie pull request). Pełny zestaw na wszystkich
systemach daje bieg wydania. Zawężenie na niższym poziomie jest świadome.

## Poziomy

1. **Krok `[T]`** (`skillsync test-run --selected`, albo `-- <polecenie>`). Dowód zapisuje się w `tests/<krok>/<n>.jsonl`
   i bramka `checkpoint` go przyjmuje. `--selected` bierze jedyną kontrolę testową planu `smart-test --profile quick`
   i zawęża ją selektorem, gdy ten działa (`test_run.py`, `_selected`). Zawężony bieg obejmuje tylko moduły z listy.
2. **Bramka przed scaleniem** (`ci_plan.py` na diffie od merge-base; kolejność sprawdzania w `decide`: `full` dla zdarzeń bez pull requestu, potem `release`, `docs`, `selected`).
   Poziom `selected`: pull request, którego każda ścieżka leży w `SELECTED_PATHS`; zestaw modułów daje
   `merge_modules.select` (z zabezpieczeniami) i testy nazywające zmieniony plik Markdown, na zredukowanej macierzy.
   Poziom `docs`: tylko pliki `*.md` w katalogu głównym i pod `docs/` (nie `docs/examples/`), jedna komórka Ubuntu 3.11.
   Poziom `release`: gałąź `release/*`, etykieta `ci:full`, zmiana rdzenia generatora/linku, CI, `scripts/merge_modules.py`,
   `scripts/ci_*.py`, `pyproject.toml`, `tests/skip-baseline.json`, `tests/ci-durations.json`, mapa wczytań `tests/runtime-map.json`, pusty lub nieznany diff; każda ścieżka spoza `SELECTED_PATHS` (np. `library/`,
   `layers/`) też wymusza `release`. Poziom `full`: push, harmonogram, `workflow_dispatch`. Zestaw `selected` to dolna granica,
   nie pełny zestaw. Ustalona bramka (spec CORE-2120-TESTSCOPE, decyzje Q3 i Q10): `merge_modules.py` ze świeżą mapą
   wczytań na Linuksie; przy poziomie `release` albo `full` dodatkowo pełny bieg Linux przed scaleniem (Q10; wywołanie bramki z `--event pull_request` daje najwyżej `release`).
3. **Wydanie.** Pełny zestaw na wszystkich systemach daje bieg wydania: poziom `release` to każdy moduł na macierzy
   wydania (6 komórek); poziom `full` (po scaleniu i nocą) jest według `ci_plan.py` siatką przed każdym wydaniem.

## Zakres właściciela

`scripts/merge_modules.py --scope owner` (z `--worktree`, `--files-from`) wylicza testy, które są właścicielem zmiany.
Powody: `direct` (test albo pomocnik `tests/` importuje zmieniony moduł produktu, `scripts/` albo pomocnika), `command`
(test uruchamia przez polecenie `skillsync` moduł komendy, który się zmienił albo sam importuje zmieniony moduł; tabela czytana statycznie z `COMMAND_MODULES`) i `dynamic` (test albo pomocnik `tests/`
wywołuje `import_module`/`lazy_module` z nazwą wyliczaną w czasie biegu, a zmienił się lub został usunięty moduł niebędący modułem testów; taki test
dochodzi do wyboru bez `uncertain`). `direct` rozpoznaje formy importu: `import` i `from` modułu produktu, ładowanie sąsiada przez
`import_module('.x', __package__)` (obsługiwane przez `dynamic_targets`) oraz `import_module`/`lazy_module` z nazwą zapisaną w źródle (`dynamic_targets`, `written_name`: literał z pełną nazwą, np. `skillsync_workflow.claude_manifest`,
nazwa względna z pakietem podanym literałem albo `__package__`, sklejenie i f-string z literałów, `__name__` i `__package__`), także w module komendy.
Nazwa, której nie da się odczytać ze źródła, daje powód `dynamic`. Wynik `uncertain: true`
(zmiana ścieżki z `UNCERTAIN_PATHS`, plik nie do sparsowania, brak tabeli komend itd.) oznacza, że woła się cały zestaw.
Zakres właściciela nie jest zestawem przy scalaniu (`--scope merge`, z mapą wczytań i regułami `import`/`loads`).

## Selektor testów

Klucz projektu `workflow.testing.selector` (`narrows`, `argv`, `run_argv`, `profiles`, `timeout`, `run_timeout`).
Stany pola `selector` raportu: `NOT_RUN`, `PASS` (z `modules`), `FALLBACK` (z `fallback_reason` z listy
`SELECTOR_FALLBACK_CODES`), `INACTIVE` (`fallback-plan`, `profile`, `not-planned`). Każda porażka selektora daje pełny bieg
z powodem, nigdy `BLOCKED` (`selection.py`, `execute_selector`). Rdzeń konfiguruje selektor dla profilu `quick` (`profiles: [quick]`),
więc profil `final` biegnie w pełni. Log stderr selektora ucięty ponad 256 KiB (albo niekompletny) ma w końcu znacznik
`[skillsync: selector stderr truncated …]` (`selection.py`, stała `_STDERR_CUT` i zapis logu `_write_selector_log`).

## Ustawienia rdzenia i migracja

- Timeout kontroli `skillsync-unit` w `library/workflow/projects/BATUSystems-Skillsync.yaml` to 19500 s: dwukrotność najdłuższego
  znanego pełnego biegu Linux rdzenia (pomiar z 2026-12-04: 15306 testów, 9706 s).
  Pełny fallback kroku `[T]` wymaga `test-run --timeout 19500`, bo `--selected` ma własny limit `--timeout` (domyślnie 3600 s).
- Mapy scalają się z warstwą rdzenia, listy zastępuje cała wartość (`common.py`, `deep_merge`). Lokalny `workflow.testing`
  zastępuje więc listy `rules` i `wide_paths`, a `workflow.validation` listę `checks`; mapa `selector` zostaje. Migracja:
  usunąć oba klucze z lokalnych manifestów (szczegóły: [development.md](../development.md#migracja-lokalnych-manifestów-2120)).

## Granice (uczciwie)

- Zawężenie jest celowo węższe niż bezpieczne (moduły spoza listy nie biegną w kroku `[T]`). Bramka przed scaleniem to
  zestaw z `ci_plan.py` (poziom `selected` jest podzbiorem); pełny zestaw daje bieg wydania.
- Zmiana drzewa między selekcją a startem zawężonego biegu daje ostrzeżenie na stderr, nie blokadę.
- Luka zastana: plik `.py` pod `tests/`, który nie jest modułem testów, tylko jest ładowany po ścieżce (np. `tests/fixtures/smart_selector/fake_selector.py`),
  nie wybiera swojego konsumenta ani w trybie `merge`, ani w zakresie właściciela; łapie go dopiero pełny bieg albo reguła statyczna.
- Pomocnik `[…, SKILLSYNC_PATH, *args]` nie daje powodu `command`; łapie to bramka przed scaleniem.
- Zakres właściciela zachowuje reguły statyczne trybu `merge` (m.in. `skills`, `budget`): zmiana skilla, roli albo `layer.yaml` warstwy (`library/`, `layers/core-en/`) dobiera strażnika budżetu rozmiaru `test_skillsync_library_budget`, który nie nazywa żadnego zmienionego pliku.

## Jak wykryć

- Krok `[T]`: stderr `test-run: check <id> narrowed to N test modules` (zawężony) albo `test-run: full run of check <id> (fallback_reason: …)`;
  zdarzenie `start`, pole `selection`.
- `smart-test … --run`: pole `selector` raportu; `reason: profile` dla profilu `final`.
- Zakres właściciela: `python3 scripts/merge_modules.py --scope owner --worktree --json`, pola `uncertain`, `uncertainty` i `modules[].reasons`.
