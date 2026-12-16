---
title: "Budżety rozmiaru plików biblioteki"
tags: [skillsync, layers, budgets, skills, agents, retro, doctor]
source: "odczyt skillsync_workflow/library_budget.py, layers.py (budget_findings), retro_scan.py (_over_budget)"
verified: 2026-12-16
---
# Budżety rozmiaru plików biblioteki

Źródło: `skillsync_workflow/library_budget.py` (domyślne limity, `parse_budgets`, `classify`, `layer_budget`),
`skillsync_workflow/layers.py` (`budget_findings`, pole `budgets` raportu `layers check`), `skillsync_workflow/retro_scan.py`
(`target-over-budget`). Stan z wersji 2.10.0.

## Po co

Skille i role warstwy agent czyta w całości przy każdym użyciu. Budżet rozmiaru to limit bajtów jednego pliku, po którym
`layers check` i `doctor` ostrzegają. Nie mylić z [budżetami wiedzy routowanej](knowledge-budgets-i-archiwum.md)
(`workflow.knowledge.budgets`, rekordy `docs/domain` i lekcje), budżetem instrukcji projektu (`workflow.context.budgets`), limitem odczytu
`retro-scan` (`ScanBudget`) ani budżetami pakietów kodu.

## Rodzaje i limity

| Rodzaj | Pliki | Klucz | Domyślnie |
|---|---|---|---|
| skill | `skills/<nazwa>/SKILL.md` | `skill_bytes` | 24576 |
| referencja | inny `.md` pod `skills/<nazwa>/` | `reference_bytes` | 32768 |
| rola | `agents/<nazwa>.md` (pierwszy poziom) | `agent_bytes` | 8192 |

Rozmiar liczy się po zamianie CRLF na LF. Limity żyją w sekcji `budgets` pliku `layer.yaml` warstwy, więc obowiązują autora warstwy,
a nie projekt. Wartość 0 wyłącza limit rodzaju.

## Wyjątki i zapadki

Wyjątek `{path, bytes, reason}` podnosi limit jednego pliku; ścieżka jest względna do korzenia warstwy i musi wskazywać plik skilla albo
roli. Zapadka to wyjątek ustawiony na obecny rozmiar zaokrąglony w górę do pełnego KiB: plik ponad limitem nie może dalej rosnąć, a cięcie
zapisuje się nowym, niższym wyjątkiem. Wyjątek dla pliku, który mieści się w limicie, jest zbędny i należy go usunąć.

## Kody

Wszystkie są ostrzeżeniami (jeden na kod i warstwę, do 5 nazwanych plików): `budgets-invalid` (zła sekcja albo klucz; obowiązuje
wartość domyślna), `file-over-budget` (plik ponad limitem po wyjątku), `budget-exception-invalid` (zła ścieżka, brak powodu, plik spoza
skilli i ról, duplikat), `budget-exception-unneeded`. `doctor` pokazuje je jako ostrzeżenia, `link` ich nie drukuje. Pole `budgets`
raportu `skillsync layers check --json` wylicza pliki ponad limitem rodzaju, także te objęte wyjątkiem.

## Retrospektywa

`retro-scan` ostrzega `target-over-budget:S<n>`, gdy sygnał z `repo: library` celuje w plik ponad limitem rodzaju (wyjątek tego nie zmienia).
Propozycja do takiego pliku łączy albo wycina tekst, tak żeby plik nie urósł netto, i podaje `target_bytes: {before, after, budget}`
(`retro-quality`, część „Propozycja”).
