---
title: "Biegi macierzy na maszynach zdalnych: logi przyrostowo, śmierć drzewa po PID-ach, jedna pula portów na proces, lista modułów bez aliasów, tło na macOS bez setsid"
tags: [testing, remote, windows, macos, ports, processes, evidence]
paths: ['library/skills/feature/references/prepush-matrix.md', 'tests/**']
source: 'zdarzenia: noc 2026-11-15/16 (biegi macierzy punktowej na maszynach Windows i macOS) oraz 2026-12-04 (testy przerwań po starcie w tle i wielogodzinny bieg w jednym procesie na macOS); 2026-12-05 (stały port w teście równy portowi strony)'
verified: 2026-12-05
---
**Objaw:** bieg na maszynie zdalnej kończy się bez logu, z zajętym portem albo z błędnymi nazwami modułów; sprzątanie katalogów zawodzi, bo coś jeszcze je trzyma.

**Przyczyna i reguła (po jednej na objaw):**
- Log kopiowany dopiero po biegu ginie razem z ubitym biegiem: kopiuj logi modułów przyrostowo w trakcie biegu.
- `kill` jednego PID-u nie kończy drzewa (runner, interpreter, serwery testów): po kill sprawdź po PID-ach, że całe drzewo nie żyje, dopiero potem usuwaj katalogi.
- Plasterek portów testowych należy do jednego procesu naraz; drugi proces na tej samej puli daje zajęty port, który wygląda jak porażka produktu.
- W testach serwerów nie ma stałych portów: każdy bierz wolny z puli i inny niż porty już rozdane w tym teście oraz niż porty, które produkt sam wyliczy (np. strona + 2). Stały numer pada, gdy pula zaczyna się od niego i dostaje go inny serwer testu (przykład: `pool_port` w `tests/test_skillsync_dashboard_prototype_port.py`).
- Lista modułów zbierana przez alias powłoki (kolory, ikony) zawiera kody sterujące: używaj `command ls`, ścieżki bezwzględnej albo `glob` w skrypcie.
- macOS nie ma `setsid`, a `polecenie &` w nieinteraktywnej powłoce (także `nohup … &`) zostawia SIGINT zignorowany i testy przerwań padają bez winy produktu: trzymaj bieg w otwartej sesji ssh, a gdy musi być odłączony, startuj go przez `perl` (`fork`, `POSIX::setsid()`, `$SIG{INT}='DEFAULT'`, `exec`) z przekierowaniem wejścia i wyjścia oraz plikiem PID; w ciągu minuty sprawdź, że proces żyje i log rośnie.
- Pełny bieg w jednym procesie na wolniejszej maszynie potrafi trwać ponad 6 godzin: dziel moduły na części od początku, każdą z osobnym logiem i kodem wyjścia, i sprawdź, że części razem obejmują wszystkie moduły bez powtórek.

**Jak wykryć:** `--prototype-port N: cannot listen … used by the page` w teście ze stałym `N`; brak pliku logu na stacji w trakcie biegu; `OSError`/`WinError 10048` przy starcie serwera testowego; nazwy modułów z sekwencjami `ESC[` w komunikacie unittest; `setsid: command not found`; testy przerwań czerwone tylko w biegu odłączonym (`signal.getsignal(signal.SIGINT)` zwraca `SIG_IGN`).
