---
title: "Zmiana renderera chipów, pakietu dashboard albo okna zgody: selekcja kroku musi zawierać strażników hover, aliasów i okna zgody"
tags: [skillsync, dashboard, testy, selekcja, renderer, strażniki]
paths: ['library/skills/dashboard/assets/dashboard-render.js', 'skillsync_workflow/dashboard/*', 'tests/test_skillsync_dashboard_hover.py', 'tests/test_skillsync_testing_aliases.py', 'tests/test_skillsync_unified_consent_window.py']
source: 'CORE-NOPASS część B (2.11.0): poprawki po CI PR #124 e0e3e579 (chip z `title`, strażnik hover), 9da5ef8b (DASHBOARD_NEW w testing_aliases), 72234ccc (stub harnessu okna zgody po B4), scalone jako 6489b437; testy tests/test_skillsync_dashboard_hover.py, tests/test_skillsync_testing_aliases.py:42-43, tests/test_skillsync_unified_consent_window.py'
verified: 2026-12-23
---
**Objaw:** krok planu zmienia renderer strony (`dashboard-render.js`), dodaje moduły do pakietu `skillsync_workflow/dashboard/` albo zmienia okno zgody, a wskazane testy kroku przechodzą. Pełne CI wydania wykrywa dopiero później trzy czerwone moduły, których krok nie uruchamiał.

**Przyczyna:** selekcja kroku była listą modułów ułożoną ręcznie wokół nowej funkcji (tożsamość zespołu), a strażnicy ogólni mają wejście przez inny kanał niż zmieniany plik:
- `test_skillsync_dashboard_hover` przechodzi po wszystkich stanach strony i odrzuca `title`, `data-tip`, `role="tooltip"` i inne dymki; nowy chip z atrybutem `title` łamie go, choć żaden test chipa tego nie sprawdza.
- `test_skillsync_testing_aliases` zna listę modułów pakietu (`DASHBOARD_NEW`); moduł powstały od razu w pakiecie (bez starej nazwy) trzeba tam dopisać.
- `test_skillsync_unified_consent_window` ma harness okna zgody ze stubem odpowiedzi serwera; zmiana kształtu odpowiedzi (np. `ok: s.ok === true`) wymaga poprawki `setUp`.
- `test_skillsync_status_open_plan` pilnuje czytania planów przez stronę statusu i też nie wchodzi do selekcji wokół tożsamości.

**Reguła:**
- Przy zmianie renderera chipów, listy modułów pakietu `dashboard` albo okna zgody dodaj do selekcji kroku: `dashboard_hover`, `testing_aliases`, `unified_consent_window`, `status_open_plan` (wraz z modułami renderera, np. `dashboard_renderer_i18n`).
- Dobieraj selekcję przez `skillsync smart-test <projekt>` (zmiany z gita), a listę ręczną traktuj jako dodatek, nie zamiennik. Brak mapowania rozszerza zakres.
- Nowy chip, etykieta albo stan na stronie: opis tylko w treści elementu i w dokumentacji, bez `title`; dymki zakazuje strażnik hover.
- Nowy moduł pakietu `dashboard` bez starej nazwy: dopisz go do `DASHBOARD_NEW` w tym samym kroku.

**Jak wykryć:**
- `python3 -m unittest tests.test_skillsync_dashboard_hover tests.test_skillsync_testing_aliases tests.test_skillsync_unified_consent_window` przed `done` kroku zmieniającego renderer, pakiet albo okno zgody.
- `git diff --name-only <baza>..HEAD | grep -E 'dashboard-render.js|skillsync_workflow/dashboard/'`: każdy trafiony plik wymaga tej trójki w selekcji.

**Granice aktualności:** stan kodu z `8d31420b` (2.11.0); lista strażników może się wydłużyć, a `smart-test` dobiera ją według mapowania z manifestu, które w chwili pisania tych modułów nie obejmowało.
