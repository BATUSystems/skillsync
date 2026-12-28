---
title: Poziomy testów rdzenia (krok [T], bramka przed scaleniem, wydanie), zakres właściciela i selektor testów
tags: [skillsync, test-run, smart-test, selector, merge, ci, release, testing, terminology]
paths: ['skillsync_workflow/selection.py', 'skillsync_workflow/testing/test_run.py', 'scripts/merge_modules.py', 'scripts/ci_plan.py', 'scripts/ci_run_modules.py', 'library/workflow/projects/BATUSystems-Skillsync.yaml', 'tests/test_skillsync_smart_selection*.py', 'tests/test_skillsync_merge_modules_owner.py', 'tests/test_skillsync_test_run*.py']
source: skillsync_workflow/selection.py (`execute_selector`, `selector_state`, `SELECTOR_FALLBACK_CODES`), skillsync_workflow/testing/test_run.py (`_selected`, `_selected_check`, komunikaty `narrowed to`, `full run of check`), scripts/merge_modules.py (`select_owner`, `owner_result`, `UNCERTAIN_PATHS`, `--scope`), scripts/ci_plan.py (poziomy `selected`, `release`, `full`; `FULL_PATHS`), scripts/ci_run_modules.py (`main`), skillsync_workflow/common.py (`deep_merge`, `validate_workflow`), library/workflow/projects/BATUSystems-Skillsync.yaml (`testing.selector`, `validation.checks`, `skillsync-unit`); stan 2026-12-28
verified: 2026-12-28
---
Reguła: poziomy testów rdzenia nie zastępują się nawzajem. Krok `[T]` daje dowód kroku planu, bramka przed scaleniem
sprawdza gałąź przed scaleniem, wydanie sprawdza pełny zestaw. Zawężenie na niższym poziomie jest świadome: pełną
weryfikację daje poziom wyżej.

## Poziomy

1. **Krok `[T]`** (`skillsync test-run --selected`, albo `-- <polecenie>`). Dowód zapisuje się w `tests/<krok>/<n>.jsonl`
   i bramka `checkpoint` go przyjmuje. `--selected` bierze jedyną kontrolę testową planu `smart-test --profile quick`
   i zawęża ją selektorem, gdy ten działa (`test_run.py`, `_selected`). Zawężony bieg obejmuje tylko moduły z listy.
2. **Bramka przed scaleniem** (`ci_plan.py` na diffie od merge-base). Poziom `selected`: pull request, którego każda ścieżka
   leży w `SELECTED_PATHS`; zestaw modułów daje `merge_modules.py` (zakres `merge`) ze świeżą mapą wczytań. Poziom
   `release`: gałąź `release/*`, etykieta `ci:full` albo zmiana rdzenia wydania (`ci_plan.py`, `FULL_PATHS`), także nieznany
   diff. Poziom `full`: push, harmonogram, `workflow_dispatch`. Zestaw `selected` to dolna granica, nie pełny zestaw.
3. **Wydanie.** Pull request z gałęzi `release/*` idzie na poziomie `release` (pełna macierz zredukowana). Poziom `full`
   (po scaleniu i nocą) jest według `ci_plan.py` siatką przed każdym wydaniem (`ci_plan.py`, komentarz przy poziomach).

## Zakres właściciela

`scripts/merge_modules.py --scope owner` (z `--worktree`, `--files-from`) wylicza testy, które są właścicielem zmiany.
Powody: `direct` (test albo pomocnik `tests/` importuje zmieniony moduł produktu, `scripts/` albo pomocnika) i `command`
(test uruchamia zmieniony moduł przez polecenie `skillsync`, czytane statycznie z `COMMAND_MODULES`). Wynik `uncertain: true`
(zmiana ścieżki z `UNCERTAIN_PATHS`, plik nie do sparsowania, brak tabeli komend itd.) oznacza, że woła się cały zestaw.
Zakres właściciela nie jest zestawem przy scalaniu (`--scope merge`, z mapą wczytań i regułami `import`/`loads`).

## Selektor testów

Klucz projektu `workflow.testing.selector` (`narrows`, `argv`, `run_argv`, `profiles`, `timeout`, `run_timeout`).
Stany pola `selector` raportu: `NOT_RUN`, `PASS` (z `modules`), `FALLBACK` (z `fallback_reason` z listy
`SELECTOR_FALLBACK_CODES`), `INACTIVE` (`fallback-plan`, `profile`, `not-planned`). Każda porażka selektora daje pełny bieg
z powodem, nigdy `BLOCKED` (`selection.py`, `execute_selector`). Rdzeń konfiguruje selektor dla profilu `quick` (`profiles: [quick]`),
więc profil `final` biegnie w pełni.

## Ustawienia rdzenia i migracja

- Timeout kontroli `skillsync-unit` w `library/workflow/projects/BATUSystems-Skillsync.yaml` to 19500 s: dwukrotność najdłuższego
  znanego pełnego biegu Linux rdzenia (9706 s, 15306 testów, log `2026-12-04-core-2700-progress/full-linux.log`).
  Pełny fallback kroku `[T]` wymaga `test-run --timeout 19500`, bo `--selected` ma własny limit `--timeout` (domyślnie 3600 s).
- Lista w manifeście projektu zastępuje całą listę rdzenia (`common.py`, `deep_merge`: wartość nie-słownikowa idzie w całości).
  Lokalne `workflow.testing` i `workflow.validation` przesłaniają więc selektor i kontrole rdzenia. Migracja: usunąć oba klucze
  z lokalnych manifestów.

## Granice (uczciwie)

- Zawężenie jest celowo węższe niż bezpieczne (moduły spoza listy nie biegną w kroku `[T]`); pełną weryfikację daje bramka
  przed scaleniem i wydanie.
- Zmiana drzewa między selekcją a startem zawężonego biegu daje ostrzeżenie na stderr, nie blokadę.
- Pomocnik `[…, SKILLSYNC_PATH, *args]` nie daje powodu `command`; łapie to bramka przed scaleniem.

## Jak wykryć

- Krok `[T]`: stderr `test-run: check <id> narrowed to N test modules` (zawężony) albo `test-run: full run of check <id> (fallback_reason: …)`;
  zdarzenie `start`, pole `selection`.
- `smart-test … --run`: pole `selector` raportu; `reason: profile` dla profilu `final`.
- Zakres właściciela: `python3 scripts/merge_modules.py --scope owner --worktree --json`, pola `uncertain` i `modules[].reasons`.
