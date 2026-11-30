# Odczyt stanu zgłoszeń (`skillsync milestone tracker`)

Czytaj, gdy milestone ma linię `Zgłoszenie:` i potrzebny jest stan zgłoszenia albo ostrzeżenie o rozjeździe. Praca bez klucza
zgłoszenia nie wymaga niczego z trackera; tracker nigdy nie jest bramką.

## Zasada

- Tylko odczyt, tylko na jawne polecenie i tylko wbudowanymi sterownikami GitHub, Jira i Azure (dostawca wynika z kształtu linii
  `Zgłoszenie:`). Komenda nie czyta adapterów projektu (`.skillsync/providers/`) ani deskryptorów trackerów warstw i nie idzie przez
  `skillsync tracker`. Serwer strony, `skillsync status` i haki nie wołają trackera: czytają tylko lokalną pamięć odczytu.
- Zapis do trackera nie istnieje w tym skillu; zmianę zgłoszenia robi człowiek albo osobny skill trackera, na osobne polecenie.

## Kroki

1. `skillsync milestone tracker <projekt> [M<n>]` (bez `--run`): plan odczytu, bez sieci i bez zapisu (`status: NOT_RUN`, kod 0). Pokazuje
   każde zgłoszenie, dostawcę i zmienne środowiska, których wymaga sterownik (oraz których brakuje), i listę stanów końcowych.
2. **Przejrzyj cele planu przed `--run`**, zwłaszcza po zmianach od innych osób: odczyt idzie Twoim tokenem do zgłoszenia wskazanego
   w pliku (dowolne repozytorium, projekt albo organizacja w zasięgu tokena), a odczytany stan widać potem na stronie statusu także bez logowania.
3. `skillsync milestone tracker <projekt> [M<n>] --run`: odczyt stanu i zapis w `.skillsync/milestone-tracker.json` checkoutu źródłowego
   (stan, czas odczytu, poprzedni stan, rozjazd). Zgłoszenie, którego nie dało się odczytać, dostaje „niezweryfikowane”, a komenda kończy
   się `BLOCKED` (kod 2). Nieczytelna pamięć odczytu blokuje `--run` bez nadpisania. Poświadczenia tylko ze zmiennych środowiska; nie wpisuj ich do plików.

## Stany końcowe i rozjazd

- Stany końcowe to `workflow.milestones.tracker.done_states` w manifeście **checkoutu źródłowego** (lista napisów wspólna dla dostawców,
  porównywana bez wielkości liter); wartości z domyślnych warstw są ignorowane. Zła wartość daje ostrzeżenie `bad-config`. Bez listy stan
  jest pokazywany bez oceny rozjazdu.
- Rozjazd liczy tylko `--run`: wszystkie nieporzucone paczki odebrane, a stan zgłoszenia nie jest końcowy; albo zgłoszenie wróciło ze stanu
  końcowego do innego (utrzymuje się, dopóki stan znów nie będzie końcowy). `check`, `status` i strona pokazują zapis jako ostrzeżenia
  `tracker-drift` i `tracker-unverified` (po błędzie odczytu, innym kluczu albo nieczytelnej pamięci). Zgłoszenie nigdy nieodczytane ma stan
  „niezweryfikowane” bez ostrzeżenia.
- Rozjazd to sygnał do rozmowy z właścicielem, nie powód do zmiany pliku milestone'a ani zgłoszenia bez decyzji.
