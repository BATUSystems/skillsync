---
title: 'Hooki Claude Code: co faktycznie dociera do modelu, kiedy i z jakim payloadem; granica commitu podagenta'
tags: [skillsync, claude-code, hooks, session-context, subagents, guard, commit-boundary]
paths: ['library/hooks/**', 'skillsync_workflow/hooksync.py', 'skillsync_workflow/guardhook.py', 'skillsync_workflow/status.py', 'tests/test_skillsync_hook*.py', 'tests/test_skillsync_hooksync.py', 'tests/test_skillsync_status_open_plan.py']
source: 'Pomiar F0 i próba na żywo F7 przebiegu 2026-11-21-claude-3 (.skillsync/runs/2026-11-21-claude-3/F0.md, F7.md), Claude Code 2.1.318, haiku, konto prywatne, tymczasowy HOME i repo; PostToolUse: próba na żywo 24.11.2026 (Dyspozytor) i dokumentacja hooków; czas `status` na Windows: pomiar 4.12.2026 na laptopie z Windows (przebieg 2026-12-04-core-2600-hookstatus, 147 planów, hak 3/3 bez sekcji planu przy `status` 4,74 s); kod `library/hooks/session-context.py` (`run_status`, `open_plan`) i `skillsync_workflow/status.py` (`open_plan_report`), przegląd 5.12.2026 bez uruchomienia testów'
verified: 2026-12-05
---
Reguła: hook daje modelowi tylko to, co zwróci w `hookSpecificOutput.additionalContext` (albo stderr przy `deny`), i tylko w chwili, którą określa jego zdarzenie. Nie ma innego kanału kontekstu z hooka.

Co dociera (potwierdzone 2.1.318):
- SessionStart: `additionalContext` dociera do modelu dla `startup`, `compact` i `clear` (dla `clear` po wyczyszczeniu kontekstu, po `compact` model cytował znacznik i pamiętał słowo z poprzedniej tury). `resume`: NOT_VERIFIED (wymaga zapisu sesji w profilu konta; payload `source=resume` udokumentowany przez hosta, skrypt testowany wejściem JSON). Bez obietnicy `resume` w CHANGELOG.
- PreToolUse: `additionalContext` dociera PO wykonaniu narzędzia (ostrzeżenie o zapisie widać po jego wyniku). `deny` (exit 2) blokuje narzędzie, a stderr model widzi jako błąd hooka.
- PostToolUse (VERIFIED na żywo 24.11.2026, Claude Code 2.1.318, Haiku, konto prywatne, `claude -p --include-hook-events`, hook z matcherem `Agent|Task`; dowód: /tmp/claude-1000/livehook-out-2.1.318.jsonl na stacji): `hookSpecificOutput.additionalContext` przy exit 0 trafia do kontekstu modelu; model zacytował dosłownie magiczne słowo z hooka („po wywołaniu narzędzia dostałem przypomnienie systemowe… `PostToolUse:Agent`”). Dokumentacja: https://code.claude.com/docs/en/hooks.md, sekcje PostToolUse i „Add context for Claude” (zwykły stdout nie jest kanałem do modelu). Stdin ma `tool_name`, `tool_input`, `tool_response`, a w podagencie `agent_id`. Nazwa narzędzia podagenta: w próbie z 24.11 hook dostał `tool_name = Agent`; wcześniejszy pomiar F0 (21.11, ta sama wersja 2.1.318) podaje `Task` (zob. niżej); rozbieżności nie wyjaśniłem (starsze narzędzie z innego konta lub inny moment uruchomienia?), dlatego matcher to `Agent|Task`. Podagent w tle: hook odpala przy zwrocie wywołania (start, `async_launched`), nie po zakończeniu pracy (z dokumentacji, nie zmierzone). Stderr zdarzenia Stop przy exit 0 widzi tylko człowiek (blokada exit 2 trafia do modelu); `Stop` z `additionalContext` trafia do modelu, ale dokłada turę (limit 8 kolejnych).
- SubagentStop: `last_assistant_message` jest w payloadzie, więc transkrypt nie jest potrzebny.
- Timeout hooka (M6): hook kończy się `cancelled`, sesja idzie dalej (fail-open). SessionStart czeka jednak pełny `timeout`, stąd limit 3 s.

Payloady:
- Wspólne: `session_id`, `transcript_path`, `cwd`, `hook_event_name`, `permission_mode`.
- SessionStart: `source` (`startup`, `resume`, `clear`, `compact`).
- PreToolUse: `tool_name`, `tool_input` (`file_path` bezwzględna), `tool_use_id`. Z podagenta dodatkowo `agent_id` i `agent_type`; z sesji głównej nie ma ich wcale. To jedyny sygnał, po którym `guard-commands.py` odróżnia podagenta od sesji głównej (`hooks.subagent_commit`).
- SubagentStop: `agent_id`, `agent_type`, `agent_transcript_path`, `last_assistant_message`, `stop_hook_active`. Kompaktowanie wywołuje SubagentStop z PUSTYM `agent_type` (wewnętrzny podagent), więc filtr roli musi go pomijać.
- Narzędzia w 2.1.318: `Write`, `Edit`, `NotebookEdit`, `Bash`, `Task` (podagent). `MultiEdit` nie istnieje. W komunikatach modelu podagenta bywa nazwany `Agent`.

Co z tego wynika dla kodu:
- Kontekst startowy (`session-context.py`) działa dla `startup`, `compact`, `clear`; po `resume` nie ma potwierdzenia.
- Brak sekcji planu nie znaczy „nie ma otwartych planów”: gdy CLI nie odpowie w 2 s albo zawiedzie, hak mówi to linią „Open plans not shown”. Pomiar 4.12.2026 dotyczy pełnego `status` (147 planów, 4,74 s na Windows). Limitu 3 s hosta nie podnosimy, bo sesja czeka go w całości.

Hak startu sesji i plan (`library/hooks/session-context.py`):
- Pyta `skillsync status --open-plan --json` w katalogu projektu, z limitem 2 s na wywołanie i całym budżetem haka. Starszy CLI, który odrzuca nieznaną opcję (kod 2, pusty stdout), dostaje `status --json` w tym, co zostało z budżetu. Timeout, błąd albo wynik, który nie jest obiektem JSON, daje brak sekcji planu i linię „Open plans not shown”.
- Wybór planu robi CLI: pierwszy od najnowszego po nazwie plik `docs/plans/*.md`, który nie jest `done` ani `archived`. Zbiór słów zamkniętych w haku (`CLOSED`) jest szerszy niż w CLI (`CLOSED_PLAN_STATUSES`: `done`, `archived`); `archived` jest zamknięty w obu miejscach, więc zarchiwizowany plan nie jest pokazywany jako otwarty.
- Z odpowiedzi hak bierze tylko nazwę projektu, tytuł (jako dane), `status`, `statusText`, liczniki kroków, `needsHuman` oraz dwie liczby `linkage.hosts.claude` (sprawdzane jako liczby całkowite). Ścieżek, `root` i `findings` nie kopiuje.
- `status --open-plan` nie czyta speców, FRD, claimów ani `approvals.jsonl`; szczegóły: [cli](../cli.md) (`status --open-plan`).
- Granica `deny` dotyczy wyłącznie wywołań z niepustym `agent_id`. `warn` nie jest granicą, bo działa po poleceniu.
- Granica podagenta to guardrail przeciw pomyłce, nie zabezpieczenie: model może ją obejść (skrypt, pipe, alias). Wzorzec Bash w `disallowedTools` nie jest zamiennikiem (usuwa całe Bash, zob. lekcję `disallowedtools-wzorzec-bash-usuwa-cale-narzedzie-podagenta`).

Wyjątki i uwagi:
- `SKILLSYNC_GUARD_EXCEPT` nie omija granicy podagenta.
- Kontrola zawartości kontekstu wymaga próby na żywo, nie samego testu JSON.

Gdzie w kodzie: `library/hooks/session-context.py` (`build`, `parse_manifest`, `run_status`, `open_plan`), `skillsync_workflow/status.py` (`open_plan_report`, `_open_plans`), `library/hooks/check-subagent-report.py` (`REPORT_LINE`, `ROLES`), `library/hooks/guard-generated.py` (`classify`), `library/hooks/guard-commands.py` (`subagent_violation`, `--subagent-commit`), `skillsync_workflow/hooksync.py` (`merge_entry`, `SPECS`, `resolve`).
