---
title: "Zachowanie `dashboard serve` weryfikuj w trybie domyślnym (i dwóch gniazd), nie tylko z `--port N`: `--port` pomija walidację sekcji `dashboard` i daje fałszywy obraz"
tags: [skillsync, dashboard, serve, docs, verification, tls, identity]
paths: ['skillsync_workflow/dashboard/http.py', 'skillsync_workflow/dashboard_listen.py', 'docs/manifest.md', 'docs/upgrading.md', 'docs/cli.md']
---
Dowód: przebieg RELDOCS-2110 (22.12). Trzy commity dokumentacji (84ecbdb6, 1252b9ba, 27c8f0f4) twierdziły, że nieznany klucz `dashboard` (`identity`, `worktrees.mode`) nie kończy `serve` kodem BLOCKED, tylko startuje z ostrzeżeniem i samą zakładką katalogu. Sprawdzono to na v2.2.0, v2.10.0 i kodzie 2.11.0, ale za każdym razem z `--port N`. W tym trybie `serve` pomija `blocking_unknown_keys` i `settings`, więc sekcja `dashboard` nie jest walidowana, a nasłuch TLS nie istnieje. Bez `--port` (tryb domyślny i dwóch gniazd) te same wejścia kończą się BLOCKED z nazwą klucza; pierwotne zdania w dokumentacji były poprawne, a „poprawki” błędne. Wykrył to dopiero test literówki w `identity.tls` (`cert_fle`) bez `--port`.

Reguła: zanim opiszesz w dokumentacji, co robi `dashboard serve` (walidacja `dashboard:`, TLS, porty, zakładki worktree), uruchom to w trybie domyślnym (`--page-port N`, bez `--port`) i, gdy dotyczy, w trybie dwóch gniazd; `--port N` sprawdzaj dodatkowo i opisuj osobno jako tryb jednego gniazda. Wynik z jednego trybu nie dowodzi drugiego. Do TLS potrzebny jest Python z modułem `ssl` (nie pyenv `python3`) i tymczasowe CA oraz certyfikat serwera z `openssl` w katalogu tymczasowym.

Dotknięte obszary: dokumentacja zachowania serwera i przejść między wersjami (`docs/manifest.md`, `docs/upgrading.md`, `docs/configuration.md`, skill `dashboard`). Granice aktualności: do czasu, gdy `--port N` zacznie walidować sekcję `dashboard` tak jak tryb domyślny.
