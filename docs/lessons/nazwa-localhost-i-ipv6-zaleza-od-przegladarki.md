---
title: "Nazwa *.localhost: każda przeglądarka rozwiązuje ją po swojemu, a Chrome idzie najpierw na [::1]"
tags: [skillsync, dashboard, identity, localhost, ipv6, browser, safari, cookies]
paths: ['skillsync_workflow/dashboard/identity.py', 'skillsync_workflow/dashboard/http.py', 'skillsync_workflow/prototype_server.py']
source: "CORE-NOPASS, próba A0 (14.12): Chrome na Linux, macOS i Windows, Firefox na Linux, WebKit na macOS 15.8.3"
verified: 2026-12-14
---
Objaw: ta sama nazwa `skillsync.localhost` działa w Chrome i Firefox, w WebKit (silnik Safari, macOS) kończy się „server ... could not be found”; `urllib` na macOS i Windows też jej nie zna.
Przyczyna: nazwę rozwiązuje przeglądarka, nie system. Resolver systemowy Linux ją zna, macOS i Windows nie. Chrome (Linux, macOS, Windows) łączy się najpierw z `[::1]`, Firefox na Linux wybrał `127.0.0.1`. Serwer słuchający tylko na `127.0.0.1` oddaje więc pierwsze połączenie (z ciasteczkiem) temu, kto trzyma `[::1]:<port>`.
Reguła: kto polega na nazwie `*.localhost`, sam trzyma oba adresy pętli zwrotnej na swoich portach albo nie wydaje niczego; klient w Pythonie łączy się z adresem i podaje `Host`; wsparcie przeglądarki potwierdza się w tej przeglądarce, nie z dokumentacji.
Jak wykryć: próba z dwoma nasłuchami (`127.0.0.1` i `[::1]`) zapisującymi, który dostał żądanie, `Host` i obecność ciasteczka; test `tests/test_skillsync_identity_browser.py` (`HoldIpv6`, `RealServer`).
