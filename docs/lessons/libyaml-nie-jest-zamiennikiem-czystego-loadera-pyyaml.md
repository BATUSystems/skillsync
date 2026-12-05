---
title: 'libyaml nie jest zamiennikiem czystego loadera PyYAML: inne wyniki na kilku konstrukcjach, segfault przy głębokim zagnieżdżeniu; czytaj przez load_yaml z bramką'
tags: [skillsync, yaml, pyyaml, libyaml, performance, parser, recursion]
paths: ['skillsync_workflow/common.py', 'skillsync_workflow/dashboard_listen.py', 'tests/test_skillsync_load_yaml.py']
source: 'skillsync_workflow/common.py:42-100 (bramka _libyaml_reads_alike, _yaml_depth_bound, load_yaml, komentarze o znanych różnicach i segfaulcie); CHANGELOG.md sekcja Unreleased, Changed (YAML z libyaml); specyfikacja CORE-2700-PERFPY, ryzyka (segfault zmierzony 5.12.2026); tests/test_skillsync_load_yaml.py (przegląd kodu 5.12.2026 bez uruchomienia testów)'
verified: 2026-12-05
---
**Objaw:** `CSafeLoader` (libyaml) przyspiesza `route`, `link` i `doctor`, ale czyta niektóre teksty inaczej niż `SafeLoader` czysty w PyYAML albo nie kończy się wyjątkiem. Znane przypadki: tabulator w tekście (libyaml przyjmuje, czysty skaner odrzuca), BOM po pierwszym znaku, nagłówek bloku z komentarzem (`|#`, `>#`), samotny tag `!`, tag z `,[]{}<%`, dyrektywa `%YAML`, znak `?` w kolekcji flow. Zagnieżdżenie rzędu 100 000 nawiasów `[` zabija proces (segfault, zmierzone 5.12.2026), a czysty loader zgłasza `RecursionError`.

**Przyczyna:** libyaml i czysty skaner PyYAML to dwie implementacje tego samego języka, które w kilku miejscach różnie interpretują składnię. libyaml składa węzły rekurencją w C bez limitu głębokości; wątek wtórny w macOS ma domyślnie tylko 512 KiB stosu, więc głębokie wejście kończy proces zamiast wyjątku.

**Reguła:**
- Nie podstawiaj `yaml.CSafeLoader` ani `Loader=` w miejscach produktu. Czytaj przez `common.load_yaml`: bierze libyaml tylko wtedy, gdy `_libyaml_reads_alike` nie znajduje żadnej z konstrukcji wyżej i szacunek głębokości `_yaml_depth_bound` nie przekracza `YAML_C_DEPTH_LIMIT` (1000). W pozostałych przypadkach, i po każdym wyjątku libyaml, czyta czysty loader.
- Nowa konstrukcja, którą libyaml czyta inaczej, dopisz do bramki i do testu z tekstem YAML (nie z wywołaniem), zanim zmienisz wybór loadera.
- Znana różnica zostaje udokumentowana: dla zagnieżdżenia około 490 do 1000 czysty loader zgłasza `RecursionError`, a libyaml zwraca wartość (wpis w CHANGELOG). Nie przenoś tego do nowego kodu bez decyzji.
- Wyłącznik `SKILLSYNC_YAML_PURE=1` (wartość niepusta i inna niż `0`) wymusza czysty loader; użyj go przy porównaniach i przy wątpliwym wejściu.
- Błędy są jak z `safe_load`: wskazują linię, a nazwę pliku tylko wtedy, gdy `load_yaml` dostał obiekt pliku. W plikach z sekretami kod czytający YAML nie może cytować treści w komunikacie (zob. [blad-yaml-cytuje-linie-pliku-wyciek-sekretu](blad-yaml-cytuje-linie-pliku-wyciek-sekretu.md)).

**Jak wykryć:**
- `grep -rn "safe_load\|CSafeLoader\|Loader=" skillsync_workflow` poza `common.py`: każde trafienie czytające YAML produktu powinno iść przez `load_yaml`.
- `python3 -m unittest discover -s tests -p 'test_skillsync_load_yaml.py'`: test sam porównuje `load_yaml` z `yaml.safe_load` na plikach YAML repozytorium i przypadkach błędnych (ustawia i zeruje `SKILLSYNC_YAML_PURE` w swoim zakresie).
- Test głębokiego zagnieżdżenia uruchom w podprocesie, nie w procesie testu: segfault zabiłby cały bieg.
