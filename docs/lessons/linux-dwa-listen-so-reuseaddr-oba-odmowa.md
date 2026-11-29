---
title: 'Linux: dwa gniazda z SO_REUSEADDR przechodzą bind(), a równoczesne listen() potrafi odmówić obu'
tags: [skillsync, python, sockets, linux, concurrency, dashboard, prototype, tests, flaky]
paths: ['skillsync_workflow/prototype_server.py', 'skillsync_workflow/dashboard_http.py', 'tests/test_skillsync_listen_retry.py', 'tests/test_skillsync_dashboard_detach.py']
source: 'CORE-2100-PORTRACE: porażka CI na main po 2.0.1 (dwa równoczesne starty dashboard) i próbka C na stacji'
verified: 2026-11-29
---
**Objaw:** dwa równoczesne `serve` na jednym porcie kończą się dwoma „Address already in use” i żaden serwer nie działa; test `test_two_starts_at_once_on_one_port…` pada sporadycznie na Linuksie.

**Przyczyna:** z `SO_REUSEADDR` dwa gniazda mogą związać ten sam adres, dopóki żadne nie nasłuchuje. Przy równoczesnym `listen()` oba mogą zobaczyć konkurenta i dostać `EADDRINUSE` (próbka C, jądro 7.3.5: 38 podwójnych porażek na 300000 prób). Port naprawdę zajęty odpada już na `bind()`.

**Reguła:** odmowę `EADDRINUSE` z `listen()` ponawiaj kilka razy z losową pauzą, na nowym gnieździe (`retry_listen`, `activate_listening` w `prototype_server.py`); odmowy `bind()` nie ponawiaj. Nowa klasa serwera potrzebuje obu wywołań.

**Jak wykryć:** w logu obu startów ten sam port i „Address already in use”, a po porcie nikt nie odpowiada.
