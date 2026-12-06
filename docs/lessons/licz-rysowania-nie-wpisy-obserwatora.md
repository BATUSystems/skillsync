---
title: "Przebudowę strony liczy się rysowaniami i tożsamością węzłów, nie liczbą wpisów MutationObserver"
tags: [skillsync, dashboard, renderer, testing, performance, accessibility]
paths: ['library/skills/dashboard/assets/dashboard-render.js', 'tests/test_skillsync_dashboard_skip_unchanged.py']
source: "przebieg CORE-2800-DASH-REDRAW (6.12): Kokpit przy skipUnchanged nadal przebudowywał stronę co minutę i po zmianie listy zakładek worktree"
verified: 2026-12-06
---
Objaw: strona „miga” albo gubi fokus, choć na ekranie nic się nie zmienia.
Przyczyna: podpis rysowania zawierał dane, których strona nie pokazuje (minuta zegara, pole `worktrees`). Jeden `render()` daje setki wpisów obserwatora, a zapis tekstu co sekundę daje wpisy bez żadnego rysowania, więc sama ich liczba nie mówi, czy strona została przebudowana.
Reguła: mierz tożsamość węzłów (referencja sprzed zdarzenia nadal w dokumencie, fokus na tym samym węźle) i osobno liczbę rysowań z ich źródłem. Tekst zależny od zegara wpisuj w istniejący węzeł tylko przy zmianie, a przy dodaniu takiego tekstu dołącz go do `updateClockTexts` (`clocked`); próg zegara zmieniający budowę strony musi mieć wykrycie w `tick()`.
Jak wykryć: testy `ClockWithoutRedraw` w `tests/test_skillsync_dashboard_skip_unchanged.py` porównują teksty po minutach ze stroną narysowaną od zera.
