# Format pliku milestone'a

Czytaj przy tworzeniu i każdej edycji pliku `docs/milestones/M<n>-<slug>.md`. Parser jest w rdzeniu (`skillsync milestone check`);
tu są reguły, które musi spełnić plik, i wzorzec, który przechodzi `check`.

## Plik i nagłówek

- Ścieżka `docs/milestones/M<n>-<slug>.md`: `n` od 1 bez zer wiodących, slug małymi literami, cyfry i łączniki. Katalog jest stały
  (bez klucza manifestu); `README.md` w nim jest pomijany.
- Linie nagłówka stoją przed pierwszym `## `, poza blokami kodu. Kolejność linii jest dowolna, każda najwyżej raz.

| Linia (alias) | Wymagana | Wartość |
|---|---|---|
| `# Milestone M<n>: <tytuł>` | tak | numer zgodny z nazwą pliku (inaczej `id-mismatch`) |
| `Status:` | tak | `draft`, `planned`, `in_progress`, `done`, `abandoned` |
| `Zależy od:` (`Depends on:`) | tak | lista `M<n>` po przecinku albo kreska (`-`, `–`, `—`); pusta wartość to błąd |
| `Wydania:` (`Releases:`) | nie | lista wersji z planu wydań po przecinku (także jedna) albo kreska; wersja to `v?<cyfra>…` bez spacji |
| `Zamknięcie:` (`Closure:`) | przy `done` | `D<k> <data>`: wpis dziennika z potwierdzeniem właściciela |
| `Źródło:` (`Source:`) | tak | `FRD <ścieżka względna> @ <sha40>` (sha z `git hash-object`) albo `opis` (`brief`) |
| `Zgłoszenie:` (`Ticket:`) | nie | `jira:<KLUCZ>`, `github:<właściciel>/<repo>#<numer>` albo `azure:<organizacja>/<projekt>/<numer>` |
| `Szacunek:` (`Estimate:`) | nie | tekst; z podstawą pomiaru, gdy ją znasz |

- Ścieżka FRD bezwzględna, wychodząca poza projekt albo prowadząca przez dowiązanie to błąd `bad-source` (pliku się nie czyta). FRD
  powyżej 16 MiB nie jest liczony (`source-unverified`). Brak pliku w checkoucie źródłowym to `source-unverified`, nigdy wynik zgodny;
  sha liczy się z surowych bajtów i z wariantu po zamianie CRLF na LF (zgodność którejkolwiek to zgodność).
- Zgłoszenie innego kształtu to `bad-ticket`. Nazwy organizacji i projektu Azure mogą mieć znaki spoza ASCII.
- `<data>` to `RRRR-MM-DD`, opcjonalnie z godziną (`RRRR-MM-DD GG:MM` albo z `T`, także z sekundami) i strefą (`Z`, `+01:00`).

## Statusy

| Status | Znaczenie | Przejście |
|---|---|---|
| `draft` | podział w pisaniu albo z otwartymi pytaniami | do `planned`, gdy nie ma blokujących pytań i podział jest pełny |
| `planned` | gotowy opis, praca nie ruszyła | do `in_progress` przy starcie pierwszej paczki |
| `in_progress` | co najmniej jedna paczka ruszyła | do `done` przez sesję koordynującą, po warunkach zamknięcia i potwierdzeniu właściciela |
| `done` | zamknięty | ponowne otwarcie tylko decyzją właściciela zapisaną w dzienniku |
| `abandoned` | porzucony, z powodem w `## Wynik` | stan końcowy |

## Sekcje

Nagłówki dosłowne, alias angielski w nawiasie. Obowiązkowe dla parsera są cztery sekcje z tabelami: `Paczki`, `Śledzenie wymagań`,
`Bramki właściciela`, `Dziennik decyzji` (brak sekcji, brak tabeli albo wiersz poza tabelą to `bad-table` z numerem wiersza). Sekcji
prozatorskich parser nie zgłasza, ale skill ich wymaga.

1. `## Cel` (`Goal`), `## Zakres` (`Scope`), `## Poza zakresem` (`Out of scope`), `## Kryteria zamknięcia` (`Closing criteria`).
2. `## Paczki` (`Packages`): `| Id | Paczka | Wydanie | Zależy od | Obszar plików | Ryzyko | Spec / plan | Odbiór |`.
   `Id` to `P<k>`. `Wydanie` to jedna wersja z listy `Wydania:`; przy jednej wersji na liście puste pole oznacza tę wersję, przy kilku
   puste pole to „nieprzypisana” (ostrzeżenie `unassigned-release`). `Zależy od` to lista `P<k>` tego milestone'a albo pusta komórka
   lub kreska. `Odbiór` jest pusty, `done <sha40> <data>` albo `porzucona <data> (D<k>)`.
3. `## Śledzenie wymagań` (`Requirements trace`): `| Wymaganie | Paczka | Kryterium | Test / dowód | Uwagi |`. `Paczka` to jedna paczka
   albo lista po przecinku; wymaganie poza zakresem ma tam `poza zakresem (D<k>)`.
4. `## Bramki właściciela` (`Owner gates`): `| Id | Bramka | Przed | Wynik |`; `Id` to `B<k>`, `Przed` to `P<k>` albo `zamknięcie`,
   `Wynik` pusty albo `D<k>`.
5. `## Opinia` (`Opinion`): każdy wpis zaczyna linia od daty (także po `- ` albo w nagłówku `### `), potem dosłowna treść i skutek.
6. `## Dziennik decyzji` (`Decision log`): `| Id | Kiedy | Pytanie | Wybór (dosłownie) | Źródło |`; `Id` to `D<k>`.
7. `## Reguły przebiegu` (`Run rules`, opcjonalna), `## Ryzyka` (`Risks`), `## Wynik` (`Result`, przy zamknięciu).

Pusta wartość komórki to pusta komórka albo kreska. Powtórzony identyfikator `P`, `W`, `B` albo `D` to `duplicate-entry`, odwołanie
do nieistniejącej paczki `unknown-package`, do nieistniejącej decyzji `unknown-decision`.

## Limity

- Lista po przecinku (`Zależy od:`, `Wydania:`, komórka `Zależy od`, komórka `Paczka` w śledzeniu) ma najwyżej 50 pozycji, liczonych
  przed usunięciem powtórzeń, razem z błędnymi. Tabele `Paczki` i `Bramki właściciela` mają najwyżej 200 wierszy. Nadmiar to błąd
  (`bad-header` albo `bad-table`), a milestone, jego paczki i milestone'y od niego zależne nie są gotowe.
- Najwyżej 200 plików i 512 KiB na plik; dowiązanie, zły UTF-8 (także UTF-16), plik za duży albo ponad limit to `file-skipped` i brak
  gotowości zależnych. Na plik zgłaszanych jest najwyżej 50 uwag, potem jedna `too-many-findings` z liczbą pominiętych.
- Paczka i milestone niosą najwyżej 20 powodów niegotowości (`blockedByTruncated: true` przy przycięciu; `ready: false` bez zmian).
- Blok kodu niezamknięty do końca pliku to `bad-table`: reszta pliku nie jest czytana. Sekret w pliku jest maskowany przed czytaniem;
  gdy maskowanie zmieni strukturę, plik ma `bad-table`: usuń sekret.

## Wzorzec

Przykład zmyślony; przechodzi `skillsync milestone check` (kod 0) razem z planem wydań z [wydań](releases.md#wzorzec). Zastąp wartości
własnymi, zachowaj nazwy linii, sekcji i kolumn.

```markdown
# Milestone M1: Eksport raportów

Status: planned
Zależy od: —
Wydania: 1.4.0
Źródło: opis
Zgłoszenie: jira:DEMO-1
Szacunek: 2 paczki, ok. 6 h (ocena, bez pomiaru)

## Cel

Użytkownik pobiera raport miesięczny jako CSV.

## Zakres

Format pliku, przycisk pobrania, dokumentacja.

## Poza zakresem

Eksport do PDF.

## Kryteria zamknięcia

Wymagania W1 i W2 mają dowód; paczki odebrane; bramka B1 rozstrzygnięta.

## Paczki

| Id | Paczka | Wydanie | Zależy od | Obszar plików | Ryzyko | Spec / plan | Odbiór |
|---|---|---|---|---|---|---|---|
| P1 | Format CSV | 1.4.0 | — | `src/export/**` | low | | |
| P2 | Przycisk pobrania | | P1 | `web/reports/**` | medium | | |

## Śledzenie wymagań

| Wymaganie | Paczka | Kryterium | Test / dowód | Uwagi |
|---|---|---|---|---|
| W1 | P1 | K1 | | |
| W2 | P2 | K2 | | |

## Bramki właściciela

| Id | Bramka | Przed | Wynik |
|---|---|---|---|
| B1 | Wygląd przycisku | P2 | |

## Opinia

- 2026-01-05: „Najpierw sam CSV, PDF później.” Skutek: PDF poza zakresem (D1).

## Dziennik decyzji

| Id | Kiedy | Pytanie | Wybór (dosłownie) | Źródło |
|---|---|---|---|---|
| D1 | 2026-01-05 10:12 +01:00 | Czy PDF wchodzi do M1? | „Najpierw sam CSV, PDF później.” | opinia 2026-01-05 |

## Ryzyka

Duże raporty mogą przekroczyć limit czasu pobrania.

## Wynik
```

Po odbiorze paczki P1 jej wiersz ma w `Odbiór` np. `done 0123456789abcdef0123456789abcdef01234567 2026-01-20`, a `Spec / plan`
ścieżkę planu. Przy zamknięciu: `Status: done`, linia `Zamknięcie: D2 2026-02-01` z wpisem D2 (potwierdzenie właściciela) i treść `## Wynik`.
