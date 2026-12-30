---
title: "Zapis i usuwanie przez dowiązanie wychodzą poza projekt: except OSError połyka odmowę, copy2/chmod piszą przez link, Path / '/abs', punkty reparse"
tags: [skillsync, link, symlink, junction, windows, boundary, security]
paths: ['skillsync_workflow/boundary.py', 'skillsync_workflow/cli.py', 'skillsync_workflow/hooksync.py', 'skillsync_workflow/projectcfg.py', 'tests/test_skillsync_link_boundary.py']
source: 'CORE-2100-SEC krok S-1 (2026-11-29): raport implementera i review rund 1-2; cli.py copy_guard_script, hooksync.merge_entry, cli.py:main, cli.py:_copy_path, boundary.is_link; testy test_a_path_of_the_state_with_dotdot_or_absolute_is_rejected, ReparsePoints, CopyIntoDirectory'
verified: 2026-12-29
---
**Objaw:** `link` w projekcie z dowiązanym `.github/skills` albo `.claude` usuwał lub nadpisywał pliki poza projektem; odmowa zapisu wychodziła jako `[warn]` z kodem 0 albo jako kod 2 całego biegu; wpis stanu `github-skill:foo//abs/x` wskazywał dowolny plik; na Windows plik chmurowy (reparse CLOUD) był traktowany jak dowiązanie i usuwany.

**Przyczyna:**
- `except OSError` w writerach (`copy_*_script`, `merge_entry`) zamienia każdy błąd zapisu na `[warn]`, a `main` łapie `OSError`/`ValueError` jako kod 2: wyjątek odmowy dziedziczący po nich ginie albo zmienia kod.
- `shutil.copy2`, `Path.chmod`, `open('w')` i `rmtree` na katalogu-dowiązaniu działają PRZEZ dowiązanie; kontrola `is_symlink()` była tylko w części miejsc. `copy2` do istniejącego katalogu pisze `dest/<nazwa>` bez kontroli.
- `Path(a) / '/abs'` daje `/abs`: ścieżka względna z pliku stanu nie jest bezpieczna bez sprawdzenia.
- Atrybut reparse ma też plik chmurowy i deduplikowany; dowiązaniem jest tylko tag name-surrogate (`st_reparse_tag & 0x20000000`: symlink, junction).

**Reguła:** każdy zapis i usunięcie pod projektem idzie przez `boundary` (`write_text`, `copy_file`, `remove`, `remove_entry_link`, `make_dirs`…), które sprawdza cel i rodzica po `realpath` (także wiszące dowiązanie) tuż przed operacją. `BoundaryError` dziedziczy tylko po `Exception`. Ścieżkę ze stanu z `..`, bezwzględną albo z dyskiem odrzucaj (`unsafe_relative`). Usuwając dowiązanie, usuwaj sam wpis, nigdy cel. Dowiązanie rozpoznawaj przez `S_ISLNK` albo tag name-surrogate, nie przez sam atrybut reparse.

**Jak wykryć:** test z katalogiem-wabikiem poza projektem i dowiązaniem do niego (cel istniejący i wiszący), asercja „wabik bez zmian” i kod wyjścia; grep nowych `copy2|chmod|unlink|rmtree|write_text|open\(` w `cli.py`/`hooksync.py`/`projectcfg.py` bez `boundary`; grep `except OSError` wokół nowych zapisów.
