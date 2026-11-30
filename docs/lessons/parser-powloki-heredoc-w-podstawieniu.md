---
title: "Parser powłoki w haku: heredoc wewnątrz $(…) i filtr wstępny na surowym tekście przepuszczają push"
tags: [skillsync, hooks, guard, shell, parser, heredoc, publish]
paths: ['library/hooks/guard-commands.py', 'tests/test_skillsync_guard_publish.py', 'tests/test_skillsync_guard_hook.py']
source: 'CORE-2100-SEC krok S-2 (2026-11-29): review rund 2-3 (N1, M1), raport implementera; wiersze c48, f28-f30, t25-t30 w tests/test_skillsync_guard_publish.py; próba stdin z g\it push; library/hooks/guard-commands.py (_match_paren, _skip_heredocs, publish_findings)'
verified: 2026-11-30
---
**Objaw:** `git commit -m "$(cat <<'EOF' … don't … EOF)" && git push --force origin main` przechodziło przez hak: apostrof w ciele heredoca otwierał cudzysłów, parser nie znajdował `)`, a reszta komendy stawała się częścią argumentu. `g\it push --force origin main` i `gi""t push --tags` omijały filtr wstępny.

**Przyczyna:** szukanie domykającego `)` liczyło cudzysłowy także w ciele heredoca (`<<`, `<<-`, ogranicznik cytowany lub zwykły) i nie kończyło ciała na linii `EOF)`. Filtr wstępny działał na surowym tekście, a powłoka zdejmuje `\` i cudzysłowy przed uruchomieniem.

**Reguła:** w parserze pomijaj ciała heredoców (kilka w linii, `<<-` z tabulatorami, koniec także na linii `<ogranicznik>)`), nie myl `<<<` ani arytmetyki `$((…))` z heredokiem; przy niezamkniętym `$(` oceniaj każdą linię osobno (wolimy fałszywą odmowę). Filtr wstępny uruchamiaj na tekście po zdjęciu `\`, `'` i `"`. Parser jest wspólny ze strażnikiem usuwania: każdą poprawkę sprawdzaj w obu tabelach testów. Przyjmujemy semantykę bash (zsh nie akceptuje `EOF)`).

**Jak wykryć:** wiersz testu z heredokiem z apostrofem w `$(…)`, za którym stoi `&& git push --force origin main` (i `&& rm -rf src` w tabeli usuwania), z parą kontrolną na gałęzi niechronionej; próba haka przez stdin z `g\it` i `gi""t`.
