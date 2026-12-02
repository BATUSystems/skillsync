# Plan wydań i postęp w wydaniach

Czytaj przy tworzeniu i zmianie `docs/releases.md`, przy przypisaniu paczki do wydania i przed zapisem `released`.

## Wydanie i plik

Wydanie to nazwana wersja projektu, która zbiera **wycinki** zera lub więcej milestone'ów; milestone może należeć do kilku wydań.
Jeden plik `docs/releases.md` (prowadzi go sesja koordynująca, w dyspozycji `dispatch.owned_files`):

- dla każdego wydania nagłówek `## Wydanie <wersja>` (`## Release <wersja>`; wersja zaczyna się od cyfry albo `v` i cyfry, bez spacji
  i bez tekstu po wersji), linia `Status: planned | released | cancelled`, opcjonalnie `Data:` (`Date:`, planowana albo faktyczna) i opis;
- **kolejność sekcji jest kolejnością wydań** (od najwcześniejszego); narzędzie nie porównuje numerów wersji;
- inne nagłówki `##` i tekst są ignorowane; praca bez milestone'a może być opisana zwykłym tekstem pod wydaniem;
- listy milestone'ów w pliku nie ma: przynależność wynika z linii `Wydania:` i pola `Wydanie` paczek.

Plik bez żadnego nagłówka wydania niczego nie włącza (zastany ręczny dokument zostaje zwykłym tekstem).

## Wersja i `released`

- Numer wersji nadal pochodzi z pytania do użytkownika ([release](../../workflow/references/release.md)): plan wydań zapisuje odpowiedź,
  a nie zastępuje pytania. Nowe wydanie w pliku to propozycja do potwierdzenia, nie decyzja.
- `released` zapisuje sesja koordynująca **po faktycznym wydaniu**; zapis niczego nie taguje ani nie publikuje (tag, release i publikacja
  pakietu są na osobne polecenie). `released` wymaga, żeby każdy niepusty wycinek wydania był `complete` (inaczej `released-incomplete`).
- Przeniesienie paczki do innego wydania to zmiana pola `Wydanie` (i w razie potrzeby listy `Wydania:`) oraz wpis w dzienniku decyzji.

## Reguły sprawdzane przez `check`

| Kod | Kiedy |
|---|---|
| `missing-release-plan` (błąd) | milestone ma niepuste `Wydania:`, a pliku nie ma |
| `bad-release-entry`, `duplicate-release` (błędy) | brak albo nieznany `Status:`, tekst po wersji, wersja powtórzona |
| `unknown-release` (błąd) | wersja z `Wydania:` nie ma sekcji w planie |
| `package-release-not-listed` (błąd) | `Wydanie` paczki spoza listy `Wydania:` milestone'a |
| `release-order` (błąd) | paczka z wydaniem zależy od paczki z późniejszego wydania albo nieprzypisanej |
| `released-incomplete` (błąd) | wydanie `released` z niepustym wycinkiem niekompletnym |
| `release-cancelled`, `empty-slice`, `unassigned-release` (ostrzeżenia) | wydanie anulowane z nieporzuconymi paczkami; pusty wycinek; paczka bez wydania przy kilku wersjach |
| `release-dependency-order` (ostrzeżenie) | zależność ma wycinek w wydaniu późniejszym niż najwcześniejsze wydanie milestone'a zależnego |

Błąd planu wydań blokuje gotowość milestone'ów z polem `Wydania:`.

## Postęp w wydaniach

Wycinek to paczki jednego milestone'a przypisane do jednego wydania (osobno wycinek „nieprzypisane”).

- **Paczki:** `done` = z odbiorem; `total` = wszystkie paczki wycinka bez porzuconych.
- **Wymagania:** porzucone paczki wypadają z listy paczek wymagania. Wymaganie należy do najpóźniejszego wydania spośród pozostałych
  paczek; gdy któraś jest nieprzypisana albo nie została żadna, do „nieprzypisanych”. Pokryte = ma dowód, zostaje co najmniej jedna paczka
  i wszystkie pozostałe mają odbiór. „Poza zakresem” nie wchodzi do sumy.
- **Stan wycinka:** `empty`, `open` albo `complete` (każda nieporzucona paczka odebrana i każde wymaganie wycinka pokryte). Wycinek
  wcześniejszego wydania może być `complete`, gdy milestone nadal jest `in_progress`.
- **Całość:** suma wycinków razem z „nieprzypisanymi”. Status milestone'a pozostaje jeden i nie wynika z wydań.

`skillsync milestone list --release <wersja>` pokazuje tylko milestone'y z wycinkiem w tym wydaniu i liczy postęp tego wycinka;
nieznana wersja to `BLOCKED`.

## Wzorzec

Przykład zmyślony do [wzorca milestone'a](format.md#wzorzec):

```markdown
# Plan wydań

## Wydanie 1.4.0

Status: planned
Data: 2026-02-01

Eksport raportów (M1).
```
