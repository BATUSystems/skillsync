---
title: "Zapis przez os.replace omija bit tylko do odczytu i gubi ACL oraz twarde dowiązania, a kontrola granicy musi poprzedzać rozwiązanie dowiązania"
tags: [skillsync, atomic-write, permissions, symlink, boundary, windows]
paths: ['skillsync_workflow/boundary.py', 'skillsync_workflow/hooksync.py', 'tests/test_skillsync_secret_rules.py', 'tests/test_skillsync_link_boundary.py']
source: 'przebieg 2026-11-30-core-2101-a9, krok A-3 (2026-12-01): czerwone moduły closure i statusline_install na pierwszej wersji writera; boundary.replace_file i link_target'
verified: 2026-12-01
---
**Objaw:** po przejściu na zapis atomowy plik ustawień ustawiony przez użytkownika jako tylko do odczytu został podmieniony, choć wcześniejszy `write_text` odmawiał.

**Przyczyna:** `os.replace` zmienia wpis w katalogu, więc nie pyta o prawo zapisu do zastępowanego pliku; nowy plik ma też własne metadane (bez list ACL i twardych dowiązań oryginału). Cel dowiązania poza projektem nie jest objęty granicą po ścieżce, więc kontrola samego celu po `realpath` nie wystarcza.

**Reguła:**
- Przed zamianą sprawdź prawo zapisu istniejącego celu i odmów przy pliku tylko do odczytu.
- Plik tymczasowy twórz z `O_EXCL`, nigdy szerzej niż oryginał, potem ustaw jego tryb.
- Sprawdź granicę na ścieżce dowiązania przed jego rozwiązaniem, potem na pliku tymczasowym i celu.
- Na Windows ponawiaj `os.replace` przy chwilowej odmowie.

**Jak wykryć:** test z celem `chmod 0o400` i z dowiązaniem poza projekt, asercja treści obu plików bez zmian.
