# „Milestone'y” na stronie statusu (CORE-2100)

Slug: milestone-page

Klikalna makieta ekranów do przeglądu z zespołem przed implementacją. Wymagania: spec CORE-2100-MILESTONE (przechowywany poza repozytorium rdzenia)

## Mapa wymagań na ekrany

Wszystkie dane na ekranach są zmyślone (projekt „Aplikacja demonstracyjna” w `/srv/demo/aplikacja-demo`, milestone'y
`M1`–`M12`, klucze `DEMO-n`, osoby „Osoba A” i „Osoba B”, worktree `katalog-widok`, `tagi-proba`, `import-stary`,
`raport-b`, `archiwum-c`, `stary-eksport`). „Milestone'y” to pozycja projektu obok zakładek worktree i „Historii”, z nagłówkiem źródła (ścieżka, gałąź);
w zakładce worktree jest tylko odnośnik z planu do paczki. Ekrany 1–4 pokazują jeden stan plików. Ekran 5, druga ramka
ekranu 4 i ramka limitu pliku na ekranie 7 to drugi stan, z celowo zepsutymi plikami. Pozostałe ramki ekranu 7 i ramki
ekranów 8–12 oraz trzecia ramka ekranu 5 to osobne stany. Tekst uwagi `milestone-unverified` na ekranie 8 jest przykładowy.

| Ekran (sN) | Nazwa | Wymaganie |
|---|---|---|
| s1 | Pozycja projektu, źródło, graf w warstwach, gotowe do startu, otwarte bramki; ramka po angielsku | K3, K10, K14, K20 |
| s2 | Szczegóły: wycinki wydań, paczki z powodami i odnośnikiem do zakładki worktree, bramki, liczniki wymagań i „Dokument” | K10, K14, K19 |
| s3 | Szczegóły: dziennik decyzji, opinie, tracker (zgodny, rozjazd, niezweryfikowane) | K10, K12, K16 |
| s4 | Plan wydań, także wydanie z błędem | K8, K10, K14 |
| s5 | Błędy i ostrzeżenia z kolumną worktree, wpływ na gotowość; nieodczytany plan i worktree (`file-skipped`, `worktree-skipped`, wykluczony bez ścieżki) | K2, K10, K19 |
| s6 | Widok bez logowania: pozycja projektu i podgląd dokumentu | K10, K21, Q11, Q15 |
| s7 | Stany danych: bez plików (także plan z linią `Milestone:`), pusto, pliki pominięte przez limity | K9, K10, K19 |
| s8 | Źródło: `source-branch`, brak nazwy gałęzi, niewykryte (`milestone-unverified`), serwer standalone bez podglądu dokumentów | K9, K10, K20 |
| s9 | Zakładki: dołączony worktree z odnośnikiem planu, „pokaż wszystkie” (`unattached`, `inactive`, `limit`) | K10, K23, Q18 |
| s10 | Plany z worktree: stara kopia blokuje, worktree wykluczony bez nazwy i ścieżek, przycięte powody | K10, K19, K21, K22 |
| s11 | Jedna zakładka: pozycja projektu i „pokaż wszystkie” przy samym katalogu głównym | K9, K10, K23 |
| s12 | Graf z porzuconym milestonem i z cyklem | K2, K10, K19 |

## Pytania do właściciela

Makieta pokazuje to, co obiecuje spec. Pytania 1–3 rozszerzałyby kontrakt, 4–7 doprecyzowują wygląd.

| Nr | Pytanie | Dziś w makiecie |
|---|---|---|
| 1 | Czy wiersz milestone'a w statusie ma nieść `requirements[]`, żeby strona pokazywała listę wymagań z dowodami? | liczniki (całość i wycinki) i przycisk „Dokument” |
| 2 | Czy paczka w statusie ma nieść datę i decyzję porzucenia? | sam stan „porzucona” |
| 3 | Czy wiersz milestone'a w statusie ma nieść pole `layer`, zamiast liczyć warstwy w przeglądarce? | warstwy liczone z `dependsOn` |
| 4 | Co strona pisze przy planie z worktree wykluczonego i skąd to wie (JSON nie ma osobnego znacznika)? | „ma plan (bez nazwy worktree i ścieżki)” |
| 5 | Czy przy niewykrytym źródle strona ma mieć pozycję „Milestone'y” z samą uwagą? | pozycji nie ma, uwaga w „Postępie” |
| 6 | Gdzie na pasku stoi pozycja i jak wygląda na serwerze standalone? | między zakładkami worktree a „Historią”; standalone bez „Historii” i „pokaż wszystkie” |
| 7 | Czy przy jednej zakładce pasek pojawia się dla pozycji projektu i ukrytych worktree, bez „Historii”? | tak (ekran 11) |

## Jak otworzyć prototyp

- Plik: otwórz `index.html` w przeglądarce. Z adresu `file://` pasek pokazuje „Bez serwera”: to tylko podgląd ekranów,
  bez komentowania, logowania i akceptacji.
- Zwykły serwer statyczny (np. `python3 -m http.server` w tym katalogu): wygląd i nawigacja jak z pliku, a pasek pokazuje
  „Tylko odczyt”: silnik czyta `comments.json` i pokazuje wątki, ale niczego nie zapisuje.
- Serwer komentarzy: `skillsync prototype serve <projekt>` z kontami użytkowników; komentarze, głosy, decyzje i akceptacja
  są wspólne dla wszystkich osób z dostępem.

## Komentarze

Komentowanie (tylko przy `skillsync prototype serve`, po zalogowaniu) włącza przycisk „Komentarze (C)” na pasku albo klawisz C. Kliknięty element dostaje wątek; do wątku można odpowiadać, głosować
i zmieniać jego status. Zapis idzie do `comments.json` (dziennik operacji, który tylko rośnie, więc dobrze się scala w gicie).
Gdy serwer jest niedostępny, wpisy czekają w kolejce offline przeglądarki i można je ponowić; odrzucone przez serwer wpisy
zostają na liście „Pokaż odrzucone”.

## Widok desktop / mobile

Przełącznik „Desktop” / „Mobile” w nagłówku ekranu z ramką zmienia widok tylko tego ekranu; po wczytaniu strony każdy ekran
jest w Desktop. Widok mobile pokazuje ramkę ekranu w iframe o szerokości 375 px, więc działają
media queries makiety. Komentarz dostaje widok, w którym powstał, a jego pinezka jest widoczna tylko w tym widoku; panel
„Wątki” ma plakietkę i filtr widoku. Akceptacja ekranu obejmuje oba widoki.

## Iteracje i przywracanie

Po rundzie uwag agent zamraża oglądaną wersję w podkatalogu `iterations/` (`skillsync prototype iterate`, kolejne numery N) i dopiero potem zmienia
`index.html`. W ekranie można porównać bieżący stan z wybraną iteracją. Wcześniejszy wygląd pojedynczego ekranu wraca
poleceniem `skillsync prototype restore <projekt> <slug> --screen sN --from N --reason "…" --who <login>` (najpierw z `--dry-run`).

## Akceptacja

Ekran albo cały projekt akceptuje człowiek z rolą akceptującego albo programisty: w interfejsie albo poleceniem `skillsync prototype accept`
(hasło wpisane w terminalu). Zmiana ekranu po akceptacji unieważnia ją. Bramka `skillsync prototype gate` sprawdza przed
implementacją, czy każdy ekran ma aktualną akceptację.

## Gdzie zmieniać treść, style i motyw

- Treść ekranów: `index.html`; każdy ekran to `<section class="screen" id="sN">`.
- Style projektu: `project.css` (ładowany jako ostatni arkusz, po `screens.css`; `sync` i `migrate` go nie ruszają). Pliki biblioteki `prototype.css`, `components.css` i `screens.css` nadpisuje `migrate`, więc nie edytuj ich ręcznie.
- Motyw (kolory, czcionki, zaokrąglenia): pliki wskazane w manifeście projektu (`prototype.theme.tokens_from`, `prototype.theme.css`).
  `tokens.css` i `theme.css` w tym katalogu generuje z nich `skillsync prototype sync` (także `migrate`); nie edytuj ich ręcznie.
- Silnik (`prototype.js`, `prototype.css`) jest kopią z biblioteki; nie zmieniaj go lokalnie.

## Aktualizacja silnika

`skillsync prototype migrate <projekt> <slug>` kopiuje pliki silnika (`prototype.js`, `prototype.css`, `components.css`,
`screens.css`) z biblioteki, gdy się różnią, a prototyp w starym formacie (`comments.js`) przenosi do `comments.json`.
Kopia nadpisuje te pliki w całości, dlatego własne style trzymaj w `project.css`, którego migracja nie dotyka. Przy starszym prototypie `migrate` utworzy `project.css` i ostrzeże o klasach ze starego `screens.css`, których nie ma w nowym; przenieś te reguły do `project.css`.
Z opcją `--dry-run` pokazuje zmiany bez zapisu. `skillsync prototype sync` odświeża tylko `tokens.css` i `theme.css`.

## Uchwyty elementów

Każdy element komentowalny w ramce ekranu ma stały uchwyt `data-proto-id` (np. `s2-zapisz`). Wątek trzyma się uchwytu, więc
po nadaniu nie zmieniaj go. Brakujące uchwyty sprawdza `skillsync prototype ids <projekt> <slug> --check`, a `--fix` dopisuje
je, nie zmieniając wyglądu.
