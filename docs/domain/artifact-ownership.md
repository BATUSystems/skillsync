---
title: Własność artefaktów generowanych w projektach
tags: [skillsync, artifacts, ownership, link, boundary, permissions]
paths: ['skillsync_workflow/cli.py', 'skillsync_workflow/boundary.py', 'skillsync_workflow/guardhook.py', 'skillsync_workflow/hooksync.py', 'skillsync_workflow/projectcfg.py', 'tests/test_skillsync*.py']
source: odczyt skillsync (place, prune_managed, write_managed_text, build_*) 2026-10-02; boundary.py, cli.py (place, prune_managed, build_claude_mcp, ensure_gitignore), tests/test_skillsync_link_boundary.py 2026-11-30; guardhook.py (find_secret_block, is_generated_rule), hooksync.py (apply_secret_rules, write_settings), tests/test_skillsync_secret_rules.py 2026-12-01
verified: 2026-12-01
---
Reguła: generator zmienia w projekcie wyłącznie to, co sam wytworzył albo co jest jednoznacznie linkiem do biblioteki, i tylko pod korzeniem projektu. Zakres zależy od miejsca:

| Miejsce | Zasada |
|---|---|
| `.github/skills/` | usuwane są tylko **nasze wpisy**: dowiązanie i junction (sam wpis, nigdy cel), plik zapisany przez gita w miejscu dowiązania (`checked_out_link`), nietknięta kopia ze stanu; kopia zmieniona lokalnie i wpis spoza stanu zostają (`[warn] Keeping …`); wpis spoza stanu pod nazwą skilla z listy jest przejmowany tylko, gdy równa się źródłu (`same_as_source`: te same pliki i treść, końce linii bez znaczenia, dowiązanie albo `.git` w środku = różny), inaczej `[error]` i kod 1 (`prune_managed(owned=True)`, `place`) |
| `.claude/skills/`, `.claude/agents/`, `.agents/skills/` | usuwane/zastępowane są tylko symlinki do biblioteki i nietknięte kopie z pliku stanu; własne pliki zostają (`[warn] Skipping ...`) |
| Pliki pochodne kopiowane (`.codex/agents/*.toml`, `.codex/skillsync-instructions.md`) | zapis tylko, gdy plik nie istnieje lub jest nietknięty względem stanu; lokalna edycja → `[conflict] Preserving local file` (`write_managed_text`) |
| `.claude/settings.json`, `.codex/config.toml`, `AGENTS.md`, `.vscode/tasks.json`, `.mcp.json` | scalane punktowo (hook Stop / blok `SKILLSYNC:*` / task `skillsync: link` / serwery pochodne); reszta pliku nietykalna; backup `*.skillsync-backup`: `AGENTS.md` i `config.toml` — tylko gdy backup jeszcze nie istnieje (pierwsza zmiana); `settings.json` i `tasks.json` — przy każdym zapisie, nadpisuje poprzedni (`merge_claude_settings`, `ensure_link_on_open`) |
| `.claude/settings.local.json`, blok w `permissions.deny` | własny jest tylko odcinek między znacznikami `Read(//skillsync-secrets/begin)` i `…/end` (blok wiodący albo jedyna czysta para); własność leży w tym samym pliku, bez rejestru w stanie. Reguła poza blokiem nie znika, także identyczna z naszą; obcy wpis z odcinka trafia za blok (przy `off` zostaje po usunięciu odcinka); reguła o kształcie generatora w odcinku jest nasza; znacznik zabłąkany niczego nie wyznacza (`find_secret_block`, `apply_secret_rules`) |
| `.mcp.json`, serwer domyślny | wersja przypięta (`DEFAULT_MCP_SERVERS`); wpis pod nazwą domyślną równy dawnemu domyślnemu (`FORMER_DEFAULT_MCP_SERVERS`) jest podmieniany, każdy inny zostaje; ta sama konfiguracja pod inną nazwą nie jest dublowana (`build_claude_mcp`) |
| `.gitignore` | wpisy są tylko dopisywane; śledzone `.github/.skillsync.yaml` i `.mcp.json` nie są dopisywane (`ensure_gitignore`, `is_tracked`) |
| `CLAUDE.md` | generowany; ręczny plik bez nagłówka generatora jest pomijany tylko, gdy projekt nie ma szablonu; w trybie `agents` tylko import `@AGENTS.md` |
| `.cursor/rules/*.mdc` | każdy `*.mdc` spoza `base`/`project`/skilli jest uznawany za przestarzały i **usuwany** (gdy skille Cursora włączone) |

Granica zapisu (`boundary.py`): katalog zarządzany dowiązany poza projekt (także wiszący) albo `.github/skills` wskazujące inny katalog = BLOCKED projektu, kod 2, nic nie jest zapisane. Cel zapisu lub usunięcia (także wiszące dowiązanie i jego rodzic) poza projektem albo w `.git` = `[error]`, kod 1, operacja odmówiona; ścieżka ze stanu z `..` albo bezwzględna jest odrzucana. Kopia skilla z podkatalogiem dowiązanym poza projekt nie jest usuwana (kod 1).

Dlaczego: projekty trzymają własne role, skille i ustawienia obok generowanych; jedyne bezpieczne kryterium to „link do biblioteki albo hash zgodny ze stanem”, a zapis przez dowiązanie mógłby zmienić albo usunąć pliki poza projektem.

Wyjątki i przykłady: zmiana nazwy skilla → stary link znika przy `link` (`[clean] Removed obsolete`), ale wpis `skills/<stara>` w `.claude/.gitignore` i `.agents/.gitignore` zostaje (martwy, nieszkodliwy).
Symlinkowany `AGENTS.md` jest pomijany z ostrzeżeniem (tryb bez zapisu); `.codex/config.toml` dowiązany wewnątrz projektu też, poza projekt daje odmowę. Nieprawidłowy JSON w `.claude/settings.json` lub `.mcp.json` → `[error]` i pominięcie, nigdy nadpisanie.

Gdzie w kodzie: `boundary`, `skillsync:place`, `skillsync:prune_managed`, `skillsync:write_managed_text`, `skillsync:build_cursor_rules`, `skillsync:merge_claude_settings`, `skillsync:build_claude_mcp`.
