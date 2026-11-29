# Milestone M2: Przykład 2

Status: in_progress
Zależy od: —
Wydania: 2.1.0, 2.2.0
Źródło: opis

## Paczki

| Id | Paczka | Wydanie | Zależy od | Obszar plików | Ryzyko | Spec / plan | Odbiór |
|---|---|---|---|---|---|---|---|
| P1 | Paczka P1 | 2.1.0 | — | a/** | low |  | done aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa 2026-03-05 |
| P2 | Paczka P2 | 2.1.0 | P1 | a/** | low |  | done bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 2026-03-05 |
| P3 | Paczka P3 | 2.2.0 | P2 | a/** | low |  |  |
| P4 | Paczka P4 | 2.2.0 | P3 | a/** | low |  |  |

## Śledzenie wymagań

| Wymaganie | Paczka | Kryterium | Test / dowód | Uwagi |
|---|---|---|---|---|
| W1 | P1 | K1 | test_w1 |  |
| W2 | P2 | K1 | test_w2 |  |
| W3 | P2, P3 | K1 | test_w3 |  |
| W4 | P4 | K1 | test_w4 |  |

## Bramki właściciela

| Id | Bramka | Przed | Wynik |
|---|---|---|---|

## Opinia

- 2026-03-01: „Katalog w dwóch wydaniach.” Skutek: dwa wydania.

## Dziennik decyzji

| Id | Kiedy | Pytanie | Wybór (dosłownie) | Źródło |
|---|---|---|---|---|
| D1 | 2026-03-01 10:00 +01:00 | Opinia o M2 | zob. opinia | opinia z 2026-03-01 (`## Opinia`) |

## Wynik
