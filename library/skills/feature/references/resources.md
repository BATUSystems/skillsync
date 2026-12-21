# Zasoby i równoległość

Czytaj przed równoległym przydziałem kroków albo uruchomieniem testów w kilku rolach.

Równoległość wymaga **niezależnych zależności, plików i zasobów**, nie tylko innych ścieżek:
- Jeden właściciel zapisu danego pliku, także indeksów, routingu, tłumaczeń i lockfile.
  Nowy plik poza zakresem wymaga najpierw uzgodnienia z orkiestratorem, nie raportu po fakcie.
- Domyślnie jeden aktywny proces testowy na wspólną bazę, port i katalog build/coverage.
  Dotyczy także testów `test-writer`, implementera i hooków. Testy równoległe tylko po
  potwierdzeniu izolacji wszystkich tych zasobów. Osobny worktree nie izoluje bazy ani portów.
- Testy w tym workflow uruchamia przydzielony agent, nie automatyczny hook `Stop`; hook nie dubluje runnera.
  `skillsync` usuwa własny hook testowy w projektach z `feature`; cudze hooki pozostawia.
  Przed testami sprawdź, czy pozostałe hooki także nie uruchamiają tego samego zestawu.
- Agent bez przydziału zasobów raportuje `NOT_RUN` i oddaje komendę runnerowi. Nie czeka
  w nieskończoność i nie uruchamia testów na domyślnej bazie „na próbę”.
- W sesji z dyspozytorem pełne biegi testów i mutacje, także zlecane podumysłom, ruszają dopiero po
  `LEASE GRANT` na zajmowany zasób (zestaw, build, port, baza). Zlecenie podaje przydział albo zakaz
  takich biegów; testy punktowe (jeden moduł albo klasa testowa) na prywatnym TMPDIR idą bez dzierżawy ([wiele sesji](multi-session.md)).
  Bieg kilku modułów (setki testów), przez `discover` albo poza `test-run` to bieg szeroki: wymaga `LEASE GRANT`;
  tak samo test punktowy albo pętla odtworzenia puszczone wieloma torami naraz albo setki razy (sztuczne obciążenie),
  a zlecenie dla podumysłu wprost go zakazuje, gdy przydziału nie ma.
- Polecenie, które odtwarza, przebudowuje albo restartuje wspólny stos (kontenery, baza, port; np. skrypt z `up --force-recreate`), też jest biegiem szerokim: podumysł dostaje wyłącznie runner testów na działającym stosie, a odtworzenie stosu zostaje przy sesji z przydziałem.
- Nie zmieniaj plików objętych trwającą weryfikacją. Wstrzymaj zapisy na czas końcowych
  testów i review; zmiana testowanego stanu wymaga odświeżenia wyniku.
- Test-writer i implementer w jednym drzewie: mutacje kontrolne (celowe psucie plików produkcyjnych) ruszają dopiero, gdy implementer nie zmienia tych
  plików, albo na kopii poza drzewem projektu; inaczej mutacja nadpisze poprawki. Po mutacjach potwierdź przywrócenie czystym `git diff` (poza zmianą kroku).
- Instalacja też zmienia testowany stan: dopóki na maszynie trwa przydzielony albo cudzy bieg testów lub pomiar, nie przełączaj,
  nie instaluj ani nie aktualizuj tam narzędzi i warstw skillsync, które bieg może czytać. Przed instalacją sprawdź przydziały
  i procesy; gdy bieg trwa, poczekaj na jego koniec albo uzgodnij termin z tym, kto przydziela zasoby.
- Kolejność migracji oraz kontrakt backend/frontend ustal przed równoległą implementacją.
- Kilka **sesji** roboczych z dyspozytorem (nie podagentów jednej sesji): dzierżawy zasobów,
  PUSH SLOT, nadawanie identyfikatorów (np. SEC-*, ADR, scenariusze E2E) wyłącznie przez
  dyspozytora — patrz [wiele sesji](multi-session.md).
