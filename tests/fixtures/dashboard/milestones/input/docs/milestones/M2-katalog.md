# Milestone M2: Katalog

Status: in_progress
Zależy od: M1
Wydania: 2.1.0, 2.2.0
Źródło: opis

## Cel

Katalog zmyślony.

## Paczki

| Id | Paczka | Wydanie | Zależy od | Obszar plików | Ryzyko | Spec / plan | Odbiór |
|---|---|---|---|---|---|---|---|
| P1 | Format | 2.1.0 | — | `c/**` | low | docs/plans/c.md | done bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb 2026-02-01 |
| P2 | Lista | 2.1.0 | P1 | `d/**` | low | docs/plans/d.md | done cccccccccccccccccccccccccccccccccccccccc 2026-02-05 |
| P3 | Widok | 2.2.0 | P2 | `e/**` | medium | docs/plans/e.md | |
| P4 | Eksport | 2.2.0 | P3 | `f/**` | low | | |
| P5 | Wycofana | 2.2.0 | — | `g/**` | low | | porzucona 2026-02-07 (D1) |

## Śledzenie wymagań

| Wymaganie | Paczka | Kryterium | Test / dowód | Uwagi |
|---|---|---|---|---|
| W1 | P1 | K1 | test_format | |
| W2 | P2 | K2 | test_lista | |
| W3 | P2, P3 | K3 | test_widok | |
| W4 | P4 | K4 | | |
| W5 | P5 | K5 | | czeka na nową paczkę |

## Bramki właściciela

| Id | Bramka | Przed | Wynik |
|---|---|---|---|
| B1 | Wygląd eksportu | P4 | |
| B2 | Odbiór całości | zamknięcie | |

## Opinia

- 2026-01-20: „Katalog w dwóch wydaniach.” Skutek: dwa wydania.

## Dziennik decyzji

| Id | Kiedy | Pytanie | Wybór (dosłownie) | Źródło |
|---|---|---|---|---|
| D1 | 2026-02-07 10:00 +01:00 | P5 potrzebna? | „nie teraz” | rozmowa |

## Wynik
