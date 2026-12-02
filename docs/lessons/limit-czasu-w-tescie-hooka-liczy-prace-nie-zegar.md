---
title: "Test wydajności haka: licz pracę (wywołania realpath, lstat), nie zegar; test z zegarem zielony na Linuksie może być czerwony na Windows"
tags: [skillsync, hooks, guard, windows, performance, tests, realpath]
paths: ['library/hooks/guard-commands.py', 'tests/test_skillsync_guard_publish.py', 'tests/time_scale.py', 'tests/test_skillsync_closure.py', 'tests/test_skillsync_guard_tests_hook.py', 'tests/test_skillsync_hook_session_context.py']
source: "'CORE-2101-A9 K11: pomiar na wolniejszym Windows (Python 3.11): 400 grup `(cd aN; ls);` + `git status` 9,98–10,30 s przy 0,20 s po poprawce; profil cProfile na Linuksie: 470 realpath i 83 643 lstat; commit 32fdf98c'"
verified: 2026-12-02
---
**Objaw:** test `test_relative_directories_that_double_the_candidates_answer_in_time` (limit 9,5 s) przechodził na Linuksie i w CI Windows, a na wolniejszym Windows padał 3 razy z 3 (10,0 s, cały budżet wpisu haka).

**Przyczyna:** bazowy strażnik usuwania (`Guard.classify`) przy każdym `cd` liczył `realpath` całej rosnącej ścieżki (`a0/a1/…/aN`), czyli koszt kwadratowy: przy 400 grupach ok. 84 tys. `lstat`. Na Linuksie to 0,4 s, na Windows z Defenderem rząd wielkości więcej. Kod był sprzed pakietu; test z zegarem go ujawnił dopiero tam, gdzie `lstat` jest drogi.

**Dodatek (CORE-2201-FLAKES):** gdy limit czasu musi zostać (koszt startu procesu, termin haka), przechodzi przez `tests/time_scale.py` (`scaled()`), a nie przez stałą pisaną pod stację Linux: macOS pod obciążeniem startuje proces 6–7 razy wolniej.

**Reguła:**
1. Wydajność haka przypinaj licznikiem pracy (ile razy wywołano `realpath`/`lstat`), nie samym zegarem. Test z zegarem zostaje jako siatka, ale nie jest jedynym dowodem.
2. Cwd hooka jest zawsze ścieżką rzeczywistą, więc dla prostej ścieżki względnej sprawdzaj tylko nowe komponenty (`Guard.real_below`); dowiązanie, `..`, `:`, `\`, nazwa `~cyfra`, kończąca się kropką lub spacją i punkt reparse (junction) zawsze idą przez `realpath`.
3. Pomiar rosnących N (20, 100, 400) na wolnej maszynie (Windows) przed zamknięciem poprawki: wzrost kwadratowy widać od razu.

**Jak wykryć:**
- `ChainOfCdIsLinear` w `tests/test_skillsync_guard_publish.py`: czerwony bez `real_below` (pierwszy test liczy `realpath`), zielony z nim.
- Ręcznie: hak na 20/100/400 grupach `(cd aN; ls);` + `git status`; czas ma rosnąć liniowo (0,12 → 0,17 → 0,20 s na Windows po poprawce).
