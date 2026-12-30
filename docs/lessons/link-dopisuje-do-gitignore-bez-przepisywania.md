---
title: 'link przepisywał cały .gitignore projektu: dopisuj do plików użytkownika bez zmiany istniejących bajtów'
tags: [skillsync, windows, gitignore, crlf, link]
paths: ['skillsync_workflow/cli.py', 'skillsync_workflow/projectcfg.py', 'tests/test_skillsync_gitignore_eol.py']
source: 'projekt na natywnym Windows z core.autocrlf=true i plikiem .gitignore z mieszanymi końcami linii (i/mixed); dowód na Windows 5.11: stary kod zwiększył plik z 25 do 44 bajtów i zamienił CRLF na LF, nowy dopisał tylko dwie linie w stylu CRLF'
verified: 2026-12-29
---
**Objaw:** po `skillsync link` diff `.gitignore` obejmował cały plik zamiast dopisanych linii: `read_text().splitlines()` gubiło końce linii, a `write_text_lf` zapisało całość z LF.

**Przyczyna:** zapis „dopisz do pliku użytkownika” przechodził przez odczyt tekstowy i zapis całego pliku z `\n`.

**Reguła:** dopisuj przez `add_gitignore_entries` (bajty istniejącej treści bez zmian, nowe linie w stylu ostatniej linii pliku, brak końcowego nowego wiersza uzupełniony, plik nowy albo pusty = LF). Każde nowe miejsce, które dopisuje do pliku użytkownika, używa tej funkcji albo zachowuje bajty tak samo; testy `tests/test_skillsync_gitignore_eol.py` pilnują CRLF, mieszanych końców i bajtów spoza UTF-8.

**Ten sam wzorzec:** `AGENTS.md` i `.codex/config.toml` (odczyt przez `read_user_text`, blok zarządzany w stylu końców pliku, backup bajtowy), pliki JSON (`json_file_text`), `.gitignore`/`.gitattributes` prototypu (`append_missing_lines`). Pliki tekstowe czytaj i pisz z jawnym `encoding='utf-8'` (strażnik: `tests/test_skillsync_text_encoding.py`).

**Jak wykryć:** `git diff --stat` na `.gitignore` po `link` w projekcie z CRLF; `git ls-files --eol .gitignore` (`i/mixed`).
