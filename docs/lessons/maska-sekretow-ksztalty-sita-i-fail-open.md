---
title: "Maska sekretów: kształty tokenów w jednym miejscu, sita literałów zamiast regexów na całym tekście, a każda ścieżka błędu ma zostawić maskę włączoną"
tags: [skillsync, redact, secrets, tokens, performance, windows, unicode, fail-open, review]
paths: ['skillsync_workflow/secret_words.py', 'skillsync_workflow/common.py', 'skillsync_workflow/feedback.py', 'skillsync_workflow/retro.py', 'skillsync_workflow/prototype.py', 'tests/test_skillsync_redact_shapes.py', 'tests/test_skillsync_redact_invisible.py', 'tests/test_skillsync_redact_env.py', 'tests/test_skillsync_redact_windows.py', 'tests/test_skillsync_scan_shapes.py', 'tests/test_skillsync_redact_gaps.py']
source: "'CORE-2120-MASK-GAPS (29.12): luki Authorization w cudzysłowie i token sklejony ze znakiem; CORE-2110-MASK5 (S1-S6): pomiar fałszywych trafień na 187 226 plikach, review D113 S3-S5: czytnik bloku środowiska Windows tracił zmienne po znaku spoza BMP (fail-open), cache configu zapamiętywał błąd odczytu, sekret ze znakiem ukrytym w mieszanym tekście'"
verified: 2026-12-29
---
**Objaw:** maska `redact` zna kształt tokenu tylko w jednym z trzech skanów (`feedback`, `retro`, `prototype`), każdy z innym zestawem; goły token bez klucza przechodził. Po rozszerzeniu maski wyszły trzy klasy błędów, które wyglądały jak drobiazgi, a każda otwierała maskę: ucięty blok zmiennych środowiska Windows, wynik błędu odczytu configu zapamiętany jako „brak nazw” i sekret ze znakiem niewidocznym, który po zdjęciu znaku przestawał pasować do listy sekretów.

**Przyczyna:** (1) kształty tokenów skopiowane w kilku miejscach rozchodzą się przy każdej zmianie; (2) regex po całym tekście kosztuje, a maska chodzi po każdym łańcuchu odpowiedzi; (3) ścieżka błędu maski jest ścieżką bezpieczeństwa: wyjątek lub pusty wynik oznacza mniej maskowania, nie więcej.

**Reguła:**
1. Jedna lista kształtów (`secret_words.TOKEN_SHAPES` z sitami literałów), z której czytają maska i wszystkie skany; skan, który miał własny próg (retro: długość 1, feedback: bez lewej granicy), dzieli listę prefiksów, a własne odstępstwo opisuje obok (`LOOSE_SHAPES`, `TOKEN_PREFIX_PATTERN`).
2. Wzorzec kształtu zaczyna się od literału, ma stałoszerokie lookbehindy i nie ma `(?i)`; pierwsza kontrola to `literał in text`. Blok klucza prywatnego to funkcja (`find` w oknie), nie leniwy regex. Test wydajności z tekstem bez sekretu i z tekstem wrogim (`ghp_ghp_…`, `eyJeyJ…`).
3. Znaki niewidoczne: tabela literałów, szybka kontrola `isascii()` przed zdejmowaniem, a sekrety ze środowiska zdejmuj z tych samych znaków co tekst.
4. Czytnik natywny (`GetEnvironmentStringsW`): długość wpisu licz w jednostkach UTF-16 (`encode('utf-16-le', 'surrogatepass')`), nie w znakach Pythona; test ze zmienną z znakiem spoza BMP stojącą przed zmienną, której szukasz.
5. Config maszyny w masce: odczyt nigdy nie rzuca, a wynik po wyjątku nie trafia do cache; cache to jedna krotka wymieniana atomowo. Walidacja z komunikatem stałym (bez cytatu configu) idzie do punktów wejścia komend (`discover_manifests`, `retro --all`), nie do `redact`.
6. Testy tokenów składaj z fragmentów w czasie wykonania (gitleaks), a testy z atrapą środowiska ustawiaj `SKILLSYNC_CONFIG` na nieistniejący plik (hermetyczność wobec configu maszyny).

7. Lewa granica kształtu tokenu nie może zależeć od tego, co poprzedza go w logu: dosłowny zapis znaku ESC (`\033`, `\e`) kończy się cyfrą albo literą, więc wchodzi do `_ESCAPES`; token sklejony ze słowem maskuj tylko przy długości prawdziwego tokenu (osobne wpisy `TOKEN_SHAPES` bez lewej granicy, ciało bez `_`, żeby `ghp_ghp_…` nie dawało kwadratowych prób), a krótkie ciało sklejone ze słowem zostaje tekstem (CORE-2120-MASK-GAPS). Wartość `Authorization` bywa w cudzysłowie (JSON, `\"` w serializacji): klucz i wartość mają opcjonalny cudzysłów, a `Digest` ma listę parametrów.

**Jak wykryć:** `tests/test_skillsync_scan_shapes.py` (jedna lista dla trzech skanów), `test_skillsync_redact_windows.py::TheRealBlock::test_a_character_outside_the_bmp_does_not_cut_the_block` (tylko Windows), `test_skillsync_redact_env.py::test_a_failed_read_is_not_remembered`, `test_skillsync_redact_invisible.py::test_a_secret_of_the_environment_that_holds_a_hidden_character_is_masked`; mutacja: powrót do `len(entry)` w `_windows_environment` albo zapis do cache po wyjątku musi zaczerwienić te testy.
