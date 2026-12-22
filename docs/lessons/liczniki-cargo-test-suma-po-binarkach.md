---
title: "Liczniki `cargo test`: suma linii `test result:` po wszystkich binarkach, nie pierwsze trafienie `N passed`"
tags: [skillsync, testing, test-run, cargo, rust, counts, adapters]
paths: ['skillsync_workflow/quality.py', 'skillsync_workflow/testing/test_run.py', 'skillsync_workflow/testing/test_adapters/rust.py', 'tests/test_skillsync_cargo_totals.py', 'tests/test_skillsync_adapter_rust.py']
source: .skillsync/runs/2026-12-21-core-2110-cargo-counts (C1-C3, review C4 review/c4-review.md); skillsync_workflow/quality.py:157-166 (`_CARGO_RESULT`, `_cargo_totals`), :202-204 (`_test_counts`); skillsync_workflow/testing/test_adapters/rust.py:259-268 (`end`, kompletność); nagrania tests/fixtures/test-runs/rust-workspace-{first-empty,last-empty,quiet}.jsonl (cargo / rustc 1.97.1).
verified: 2026-12-22
---
**Objaw:** zielony `cargo test` w workspace kończy `test-run` jako `BLOCKED` „Zero executed tests” albo podaje za mały `counts.total`.

**Przyczyna:** `cargo test` drukuje jedną linię `test result: … P passed; F failed; I ignored; …` na KAŻDĄ binarkę testową (biblioteka, każdy `tests/*.rs`, doc-testy), także dla binarki bez testów (`0 passed`). Ogólny czytnik brał pierwsze `N passed` wyjścia, czyli jedną binarkę: pierwsza pusta dawała 0, a późniejsze binarki wypadały z sumy. Testy `#[ignore]` nie były liczone wcale.

**Reguła:**
- Liczniki biegu narzędzia, które drukuje podsumowanie per jednostkę (binarka, plik, projekt), to suma wszystkich linii podsumowania, a nie pierwsze ani ostatnie trafienie. Kształt linii (początek wiersza, dozwolony kolor wokół `ok`/`FAILED`) decyduje, nie nazwa narzędzia: tak samo czyta `--format lines`, skrypt i `cargo make test`.
- Ten sam kształt linii czytają dwa miejsca (adapter `rust.py` `SUMMARY` i `quality._CARGO_RESULT`): zmiana jednego bez drugiego rozjeżdża `source: adapter` i `source: regex`. Pilnuje tego test parzystości w `tests/test_skillsync_cargo_totals.py` (`OneRuleForTheAdapterAndTheReader`).
- Adapter uznaje zapis pojedynczych testów za kompletny tylko przy kodzie 0, gdy `ΣP + ΣF + ΣI` równa się liczbie testów z wynikiem; inaczej liczniki idą z sumy linii. Tożsamość testu bez nazwy (`-q`) albo trzecia binarka o tej samej etykiecie i nazwie testu to brak kompletności, nie błąd.
- `I ignored` to pominięte: przy kodzie 0 bieg z `#[ignore]` wymaga `--allow-skips` (`test-run`) albo `allow_skips: true` w checku (`validate`, `smart-test`).

**Jak wykryć:**
- Nagranie workspace z pierwszą albo ostatnią binarką bez testów przez prawdziwe CLI: `python3 -m unittest tests.test_skillsync_cargo_totals -v` (test `Runs.test_a_complete_recorded_workspace_is_counted_by_the_adapter` oczekuje `source: adapter`, total 6).
- Mutacja „tylko pierwsza linia” w `_cargo_totals` musi zaczerwienić testy parzystości i biegów przez CLI.
