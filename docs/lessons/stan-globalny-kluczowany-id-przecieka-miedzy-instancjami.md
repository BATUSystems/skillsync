---
title: 'Stan globalny procesu kluczowany id() przecieka na nową instancję pod tym samym adresem'
tags: [skillsync, tests, unittest, isolation, dashboard, flaky]
paths: ['skillsync_workflow/dashboard_http.py', 'tests/test_skillsync_dashboard_consent_session.py']
source: 'czerwony test zwijania odmów w CI na Windows przy wydaniu 2.6.0; odtworzony przez symulację powtórzonego id'
verified: 2026-12-05
---
**Objaw:** test przechodzi sam i zwykle w pełnym biegu, a czasem jego pierwsza linia audytu ma licznik, którego nie mógł naliczyć. Wygląda jak przełamane okno czasowe, ale okno przełamane w środku testu psułoby wcześniejszą asercję.

**Przyczyna:** globalny słownik z `id(obiektu)` w kluczu. `id` to adres; po zwolnieniu obiektu nowy może dostać ten sam i dziedziczy cudze wpisy.

**Reguła:** stan należący do obiektu trzymaj na tym obiekcie, nie w globalnej tabeli kluczowanej `id()`. Okna czasowe testuj podmienialnym zegarem modułu, nie `sleep` i nie założeniem, że kilka żądań zmieści się w sekundzie.

**Jak wykryć:** przeczytaj dokładnie, która asercja padła i z jaką wartością; powtórzenie adresu odtworzysz podmianą `id` w module (`mock.patch.object(modul, 'id', create=True, return_value=1)`).
