---
title: 'Adres LAN maszyny wirtualnej CI na macOS znika w trakcie testu: ponawiaj warunek środowiska, nie zachowanie produktu'
tags: [skillsync, tests, macos, ci, network, flaky, dashboard]
paths: ['tests/unified_helpers.py', 'tests/test_skillsync_unified_origins.py', 'tests/test_skillsync_unified_loopback.py', 'tests/test_skillsync_unified_lan_helpers.py']
source: 'diagnoza FLAKE-ORIGINS i poprawka CORE-FLAKE-LAN (14.12): logi CI macOS z 7–13.12, lokalny Mac ze stałym adresem 8/8 bez porażek, w 20 powtórkach raz pominięcia przy zbieraniu'
verified: 2026-12-14
---
**Objaw:** na macOS w CI test, który uruchamia `dashboard serve` na adresie LAN maszyny, raz na kilka runów pada: „dashboard serve did not start” z `EADDRNOTAVAIL` na 192.168.64.x, `[Errno 51] Network is unreachable` przy połączeniu z własnym adresem, „no port of the test pool is free on both addresses” albo „both sockets are closed”. Poprzedni podtest na tym samym adresie i porcie przeszedł chwilę wcześniej. Na maszynie ze stałym adresem porażki nie ma.

**Przyczyna:** adres maszyny wirtualnej runnera (vmnet, 192.168.64.x) chwilami znika z interfejsu albo traci trasę. W XNU `bind` zwraca `EADDRNOTAVAIL`, gdy adresu nie ma na żadnym interfejsie (zajęty port to `EADDRINUSE`). Test, który sprawdza adres raz (przy imporcie albo na starcie testu), nie widzi utraty w trakcie, a `bindable` zwracające `False` przy każdym `OSError` zamienia brak adresu w „gniazdo nadal otwarte”.

**Reguła:** w testach na adresie LAN potwierdzaj adres przed każdym podtestem i ponawiaj tylko warunek środowiska: jedno ponowienie, wyłącznie gdy porażka ma znak utraty adresu i adresu w chwili porażki naprawdę nie ma (sprawdzone osobno). Porażka przy obecnym adresie przechodzi bez zmian. Brak powrotu albo druga porażka kończy test komunikatem z listą interfejsów (`network_snapshot`), żeby następna porażka na CI miała dowód. `bind` z `EADDRNOTAVAIL` w sprawdzeniu „gniazdo zamknięte” zgłaszaj jako utratę adresu (`AddressLost`), nie jako `False`. W `with self.subTest(...)` ponowienie musi otaczać ciało wewnątrz kontekstu, bo podtest sam łapie wyjątki. Decyzję podejmowaną raz przy zbieraniu testów (adres LAN modułu, `skipUnless` klasy) bierz przez `settled`: czeka do 5 s na pierwszą niepustą odpowiedź sondy. Jedna próbka w chwili utraty adresu zamienia testy w pominięcia, a pominięcie spoza `tests/skip-baseline.json` to FAIL `check_skips`.

**Jak sprawdzić:** `python3 -m unittest discover -s tests -p test_skillsync_unified_lan_helpers.py` (logika ponowienia bez sieci); przy porażce na CI szukaj w komunikacie linii `network at HH:MM:SS: lan_address=...` i listy interfejsów.
