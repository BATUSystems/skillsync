# Manifest projektu

Każdy projekt ma plik `.github/.skillsync.yaml`. Manifest wybiera skille, profile, kontrole i ustawienia workflow
**tego projektu**. Nie wskazuje warstw ani organizacji: o tym decyduje [config maszyny](configuration.md), a dobór
warstw idzie po ścieżce projektu, nie po nazwie.

## Minimalny manifest

```yaml
version: 1
project: {name: Org/Projekt, type: local}
skills: [feature]
instructions: {merge: [_base], template: Org-Projekt}   # plik instructions/Org-Projekt.md w warstwie
sync: {method: symlink}
tests: {command: "make test"}
```

Po zapisaniu manifestu: `skillsync link <projekt> --dry-run`, potem `skillsync link <projekt>`, potem
`skillsync doctor <projekt>`.

## Klucze

| Klucz | Typ / domyślnie | Skutek |
|---|---|---|
| `version` | `1` | jedyna obsługiwana wersja |
| `language` | `pl` \| `en` (opcjonalny) | język projektu. Dwie role: (1) domyślny język tekstów dla człowieka (Kokpit, serwery, komunikaty katalogu), gdy ani flaga `--language`, ani klucz `language` [configu maszyny](configuration.md#język-maszyny-language) go nie ustawiają; (2) język plików śledzonych w repozytorium (instrukcje, `CLAUDE.md`, role, skille i reguły w stanie „do gita”), niezależny od maszyny: `pl` bez warstw tłumaczenia innego języka, `en` z tłumaczeniem z reguły albo z `core-en` z checkoutu rdzenia. Brak klucza: domyślnym językiem tekstów jest `pl`, a pliki śledzone powstają z reguł `layer_rules`. Inna wartość albo zły typ = `pl` i ostrzeżenie w `findings` `skillsync status` i `skillsync doctor` (nie błąd). Szczegóły: [Język i pliki śledzone](#język-i-pliki-śledzone), [domain](domain/i18n-ui.md), kontrakt: [dashboard-contract](dashboard-contract.md), sekcja „Język i teksty interfejsu”. |
| `project.name` | string | wybiera plik `workflow/projects/<name z / → ->.yaml`; nie wpływa na dobór warstw |
| `skills` | lista | skille: nazwa, `@tag`, wildcard `*`/`?`; patrz sekcja „Specyfikacja `skills`” niżej |
| `instructions.merge` | lista nazw | części wspólne scalane przed szablonem (zwykle `[_base]`) |
| `instructions.template` | nazwa `instructions/<nazwa>.md` | szablon instrukcji projektu; bez niego nie powstaje `.github/copilot-instructions.md` i `push` nie działa |
| `instructions.variables` | mapa | zmienne szablonów; nadpisują `variables` z configu |
| `instructions.entrypoint` | `inline` (domyślnie) \| `agents` | tryb wejścia instrukcji; `inline` pełna treść w `CLAUDE.md`, `agents` treść w `AGENTS.md`, a `CLAUDE.md` importuje ją |
| `sync.method` | `symlink` (domyślnie) \| `copy` | `copy` wymusza kopie ze śledzeniem stanu |
| `sync.library` | — | **ignorowane** z ostrzeżeniem; dobór warstw jest tylko w configu maszyny |
| `agents` | lista nazw ról | zawęża role dla obu hostów; pusta lista = brak ról; brak klucza przy `feature` = wszystkie role z `codex.yaml` |
| `superseded_keep` | mapa `{<id>: <powód>}` | projekt zostawia lokalne narzędzie celowo mimo wpisu `supersedes` warstwy: ostrzeżenie `superseded` z `doctor` zmienia się w `info` z powodem; powód to niepusty tekst; zły typ albo klucz nieznany żadnej warstwie = ostrzeżenie (nigdy BLOCKED); brak klucza = zachowanie bez zmian |
| `feedback.channel` | `ask` (domyślnie) \| `commit` \| `tracker` | jak zespół zgłasza potrzebę zmiany warstwy, której repozytorium nie jest jego: `ask` pyta człowieka raz na propozycję, `commit` zmiana commitem do repozytorium warstwy, `tracker` zgłoszenie przez `skillsync feedback` (wymaga sekcji `feedback:` warstwy i zatwierdzonego celu w konfiguracji maszyny; zob. [zgłoszenia zmian](domain/feedback-channel.md)). Zła wartość = błąd `doctor`; klucz nieznany = ostrzeżenie; brak klucza = `ask` |
| `hooks.plan_nudge` | bool | projekty z `feature`: wpis `PostToolUse` (matcher `Agent\|Task`, timeout 5 s, `--cli`) tego samego skryptu `check-closure.py`: przypomnienie o wolnej pojemności, nieaktualnym planie i stanie dziennika przebiegu (brak `checkpoints.md`, plik nieczytelny, cisza) jako `additionalContext` dla modelu; `false` usuwa wpis (skrypt zostaje, dopóki działa wpis Stop albo wpis `--progress`) |
| `hooks.progress_nudge` | bool albo `strict` | projekty z `feature` (domyślnie włączone, niezależnie od `hooks.plan_nudge`): wpisy `check-closure.py --progress`: `PostToolUse` (matcher `Bash`, filtr `if: Bash(git commit *)`, timeout 5 s) i `UserPromptSubmit` (matcher pusty, timeout 5 s). Przypominają modelowi o `checkpoints.md` (kody `checkpoints-missing`, `checkpoints-unreadable`, `checkpoints-silent`, okno 35 min na sesję, kod i plan) jako `additionalContext`, nigdy nie blokują. `strict` dodaje wpis `Stop --progress`: jednorazowa blokada (`decision: block`) na sesję, kod i plan; `false` usuwa wszystkie wpisy `--progress` (skrypt zostaje, dopóki działa inny wpis) |
| `hooks.stop_closure` | bool | projekty z `feature`: kopiuje `check-closure.py` i dopisuje hook Stop (zamknięcie przebiegu i aktualność planu, `--cli` wpisu); `false` usuwa wpis Stop (skrypt zostaje, dopóki działa wpis `PostToolUse` z `hooks.plan_nudge` albo wpis `--progress`; pełne wyłączenie: `hooks.stop_closure`, `hooks.plan_nudge` i `hooks.progress_nudge` równe `false`) |
| `hooks.guard_delete` | `deny` \| `off` (też `true` = `deny`, `false` = `off`) | hook PreToolUse na `Bash` odmawiający trwałego usunięcia (`rm -r`, `git clean -f`, `git worktree remove --force`, …) z gotową komendą kosza; brak klucza: `deny` w projektach ze skillem `feature`, `agentflow` albo `dispatch`, `off` w pozostałych; `off` wyłącza tylko część usuwania: wpis i skrypt zostają zawsze, bo niosą niewyłączalny zakaz stopek i podpisów narzędzi AI (`--attribution on`, bez klucza manifestu); błędna wartość = `off` i ostrzeżenie; hak istnieje tylko dla Claude Code (przy wyłączonym `claude` brak haka); `doctor` raportuje stan (nieobecny lub bez danych zakazu atrybucji = FAIL, nieaktualny = ostrzeżenie, aktywny = info) |
| `hooks.guard_tests` | `warn` \| `off` (też `true` = `warn`, `false` = `off`) | ta sama część PreToolUse **ostrzega** (nie blokuje) o szerokim biegu testów poza `skillsync test-run` (`unittest discover`, `pytest` bez pliku, `dotnet test` bez `--filter`, `cargo test` bez filtra, `ng test`, `npm test` i inne z tabeli narzędzi); ostrzeżenie trafia do kontekstu modelu razem z wynikiem polecenia, czyli po jego wykonaniu; brak klucza: `warn` w projektach ze skillem `feature`/`agentflow`/`dispatch`, `off` w pozostałych; błędna wartość = `off` i ostrzeżenie w `link`/`doctor`; `link` kopiuje `guard-tests.py` i `test-tools.json` obok hooka |
| `hooks.test_wrappers` | lista napisów | prefiksy polecenia, które liczą się jak opakowanie (ostrzeżenie ich nie obejmuje), np. `make test`; wbudowane: `skillsync test-run`, `skillsync validate`/`smart-test`, `flock … systemd-run …` |
| `hooks.wide_modules` | liczba całkowita ≥ 2 | od ilu modułów `unittest` bieg liczy się jako szeroki (domyślnie 25) |
| `hooks.delete_allow` | lista napisów | dodatkowe cele wolne od blokady: nazwa katalogu (np. `coverage`), ścieżka względna od korzenia projektu (`out/cache`) albo bezwzględna (jak katalog tymczasowy); domyślnie `node_modules`, `.venv`, `__pycache__`, `dist`, `build` i katalogi tymczasowe |
| `hooks.stop_tests` | bool | kopiuje `check-tests.py` i dopisuje hook Stop; tylko projekty **bez** `feature`, wymaga `tests.command` |
| `hooks.session_context` | `true` \| `false` | hook SessionStart (`startup`, `resume`, `clear`, `compact`) wstrzykuje do kontekstu nazwę projektu, `delivery.mode`, plan z `skillsync status` i liczbę ostrzeżeń `subagent-report`; domyślnie `true` w projektach z `feature` lub `dispatch`, `false` w pozostałych; błędna wartość = `false` i ostrzeżenie w `link`/`doctor` |
| `hooks.guard_generated` | `warn` \| `deny` \| `off` | hook PreToolUse na `Write`, `Edit`, `NotebookEdit` ostrzega przy ręcznej edycji pliku generowanego przez skillsync; `deny` (exit 2) działa tylko po jawnym ustawieniu, nigdy domyślnie; domyślnie `warn` w projektach z `feature` lub `dispatch`, `off` w pozostałych; błędna wartość = `off` i ostrzeżenie |
| `hooks.subagent_report` | `warn` \| `off` | hook SubagentStop zapisuje w `.skillsync/hook-events.jsonl` wpis, gdy podumysł piszący (`implementer`, `test-writer`, `scribe`, `mechanic`, `test-runner`) nie wskazał pliku w `.skillsync/runs/` i nie dał raportu inline; nigdy nie blokuje; domyślnie `warn` w projektach z `feature` lub `dispatch` (także w `dispatch`, bez skilla `feature`), `off` w pozostałych; błędna wartość = `off` i ostrzeżenie |
| `hooks.subagent_commit` | `warn` \| `deny` \| `off` | argument `--subagent-commit` strażnika `guard-commands.py`: granica commitu podumysłu (`git commit`, `push`, `tag`, `merge`, `rebase`, `reset`, `stash`, `checkout --`, `restore`, `clean`, `add -A`/`add .`, `cherry-pick`, `revert`, `gh pr create\|merge\|edit\|close\|ready`, każde `glab mr` poza `view\|show\|list\|ls\|diff`). `deny` blokuje (exit 2) **tylko wywołania podumysłów**, rozpoznanych po niepustym `agent_id` w payloadzie; sesja główna nie jest dotykana, a `SKILLSYNC_GUARD_EXCEPT` tej granicy nie omija. `warn` działa po wykonaniu polecenia i nie jest granicą. Domyślnie `deny` w projektach z `feature` lub `dispatch`, `off` w pozostałych; błędna wartość = `off` i ostrzeżenie. `deny` to guardrail przeciw pomyłce, nie granica bezpieczeństwa ([security](security.md)) |
| `hooks.publish_boundary` | `deny` \| `off` | argumenty `--publish-boundary`, `--delivery`, `--base` strażnika `guard-commands.py`: granica publikacji (push wymuszony, usunięcie gałęzi chronionej, tagi, merge, release, zapis na refy chronione; w dostawie `pr` też zwykły push na gałąź chronioną, a w `direct` zwykły push na gałąź chronioną inną niż baza i bieżąca gałąź robocza (także `--all`, `--branches`, `:` i `refs/heads/*`; wyjątek tylko z cytatem polecenia użytkownika); komenda z ponad 32 katalogami-kandydatami po `cd` ma każdy `git push` odmówiony jako cel nierozstrzygalny; reguły i wyjątek: [security](security.md#granica-publikacji)) w sesji głównej i u podumysłów. Domyślnie `deny` w każdym projekcie z `claude`, niezależnie od `hooks.guard_delete`; `false` z YAML = `off`; inna wartość = `deny` z ostrzeżeniem w `link` i `doctor`. Dostawa hakowi: `direct` tylko przy `delivery.mode: direct`, inaczej `pr`; baza z `delivery.base`, a bez niej z `origin/HEAD` |
| `hooks.guard_secrets` | `deny` \| `off` (też `true` = `deny`, `false` = `off`) | blokada odczytu plików z sekretami: blok reguł `Read(…)` w `permissions.deny` pliku `.claude/settings.local.json` i argumenty `--secrets`, `--secret-file`, `--secret-allow` strażnika `guard-commands.py`. Domyślnie `deny` w każdym projekcie z `claude`, niezależnie od skilli; inna wartość = `deny` z ostrzeżeniem w `link` i `doctor`; `off` (i `claude: false`) usuwa przy `link` blok i argumenty. Reguły i granice: [security](security.md#pliki-z-sekretami) |
| `hooks.secret_files` | lista wzorców | dodatkowe chronione pliki, np. `appsettings*.json`, `Web.config`, `users.json`; zob. [wzorce](#wzorce-plików-z-sekretami) |
| `hooks.secret_allow` | lista wzorców | wyjątki od wzorców projektowych i `secret_files`; nie zdejmuje listy katalogu domowego ani odmowy kopii i archiwów katalogów domowych (`~/.ssh`, `~/.kube`, `~/.docker`, `~/.nuget`, cały `~`); zob. [wzorce](#wzorce-plików-z-sekretami) |
| `tests.command` | string | komenda dla hooka Stop i fallback `legacy-tests` dla `validate` i `smart-test` |
| `claude` | `false` \| `{enabled: false}` \| mapa `{enabled?, statusline?, output_styles?}` | wyłącza `CLAUDE.md` i wszystko w `.claude/`, w tym `.mcp.json`. Klucz `claude` wyłącza Claude tylko wartością `false` (`claude: false` albo `claude: {enabled: false}`); każda inna wartość `enabled`, także nie-bool jak `0` czy `null`, zostawia Claude włączonego, a `skillsync doctor` zgłasza ją jako błąd; wszystkie odczyty (link, hook, doctor) są jednakowe. `statusline` i `output_styles` są opt-in: tylko boolowskie `true`, nigdy przy wyłączonym Claude. Wartość inna niż mapa lub `false`/`true` (np. liczba) zostawia Claude włączonego z ostrzeżeniem `doctor`. |
| `claude.statusline` | `true` \| `false` (domyślnie `false`) | opt-in: pasek statusu sesji (`statusLine`) z kopią `.claude/hooks/statusline.py`, wpis w `.claude/settings.local.json`. Wymaga Claude Code ≥ 1.0.71; odświeżanie co 15 s (`refreshInterval`) wymaga ≥ 2.1.97. Cudzy `statusLine` w trzech plikach ustawień albo `disableAllHooks: true` = `link` nie zapisuje, a `doctor` ostrzega. Pasek może chować podpowiedzi stopki i na wąskim terminalu bywa skracany. Wyświetlanie w VS Code i w `-p` niepotwierdzone. Przy wyłączeniu klucza i przy `claude: false` znika nasz wpis i nasza kopia skryptu (sygnatura `skillsync-managed` w pierwszej linii albo bajty biblioteki); edytowana kopia bez sygnatury, cudzy wpis i cudzy plik zostają. Jeśli edytujesz skrypt na stałe, usuń linię `skillsync-managed`, inaczej `link` go nadpisze. Cudzy plik `.claude/hooks/statusline.py` (bez naszej sygnatury) blokuje instalację z `[warn]`. Usługa `watch` nie widzi `CLAUDE_CONFIG_DIR`, więc cudzy pasek w tym katalogu wykrywa tylko `link` uruchomiony z tą zmienną (zob. [cli](cli.md)). Szczegóły: [domain](domain/statusline-i-output-styles.md) |
| `claude.output_styles` | `true` \| `false` (domyślnie `false`) | opt-in: styl odpowiedzi `karta` jako zarządzana kopia w `.claude/output-styles/` (nie dowiązanie). Wymaga Claude Code ≥ 1.0.81; wybór stylu `/output-style karta` wymaga ≥ 2.1.269. Generator nie ustawia `outputStyle`; nowy plik stylu działa po restarcie sesji. Szczegóły: [domain](domain/statusline-i-output-styles.md) |
| `mcp` | `false` \| `{enabled: false}` | wyłącza tylko `.mcp.json` |
| `codex` | `true` \| `false` \| mapa | domyślnie włączony przy `feature`; mapa: `enabled`, `max_concurrent_threads_per_session` (int ≥ 1), `exclude_skills`, `agent_overrides` |
| `cursor` | mapa | `rules.base`, `rules.project` (nazwy szablonów), `skills` (bool, domyślnie `true`); pusta sekcja = bez Cursora |
| `vscode.link_on_open` | bool | `false` wyłącza dopisywanie taska `skillsync: link` |
| `workflow` | mapa | nadpisania ustawień workflow, patrz sekcja „Scalanie ustawień workflow” niżej |
| `workflow.ceremony` | `full` \| `demo` | ceremonia skilla `feature`; brak klucza = `full`; wartości tylko małymi literami, inna wartość (także pusta, `null`, nie napis) = błąd `doctor`. Czytany wyłącznie z manifestu projektu: w `workflow/defaults.yaml` i `workflow/projects/<slug>.yaml` jest ignorowany. `route` zwraca `ceremony {value, source: manifest\|default\|invalid[, error]}` |
| `workflow.escalation` | lista reguł `{role?, cause_key?, after, model?, effort?}` | opt-in: model i effort następnego wywołania podumysłu po powtórzonej porażce kroku; brak klucza = wyłączone; czytany wyłącznie z manifestu projektu; zasady i przykład: [niżej](#klucz-workflowescalation) |
| `workflow.backlog` | mapa `{file: ścieżka.md, progress?: ścieżka.md}` | opt-in: plik backlogu projektu bez trackera (wejście `/feature` i `/bugfix` przez `backlog show`) i plik postępu, do którego `backlog progress` dopisuje wiersze z checkpointów; brak klucza = wyłączone; czytany wyłącznie z manifestu projektu; format i reguły: [niżej](#klucz-workflowbacklog) |
| `workflow.limits` | mapa `{subagents: 1-16, writers: 1-subagents}` (oba klucze opcjonalne) | miękki limit podumysłów skilla `feature`: `subagents` to najwyżej tylu podumysłów łącznie (domyślnie 5), `writers` najwyżej tylu piszących kod naraz (domyślnie 2, nie więcej niż `subagents`). Wartość poprawna to liczba całkowita (nie `true`, nie `3.0`, nie napis); `writers` sprawdza się względem `subagents` z tego samego poziomu (bez niego względem 5). Błędna wartość, nieznany podklucz albo `limits` niebędące mapą = ostrzeżenie `doctor` i `resources` (`warnings`), a limit bierze się z niższego źródła; praca nie staje. Ten sam klucz `limits: {subagents, writers}` w configu maszyny (`config.yaml`) ustawia limit dla wszystkich projektów maszyny; pierwszeństwo: `skillsync resources --max N` (sesja) > manifest > config maszyny > domyślne 5 i 2. Czytany wyłącznie z manifestu projektu. Opis pól raportu: [cli](cli.md#resources) |
| `workflow.specs` | mapa `{tracked: bool, archive: string}` (oba klucze opcjonalne) | przechowywanie speców i planów. `tracked: false` = spec i plan nie są śledzone przez git (tryb nieśledzony); bez klucza tryb wykrywa reguła `/docs/specs/` i `/docs/plans/` w którymkolwiek `.gitignore` drzewa repozytorium (także zagnieżdżonym). `archive` = opcjonalne archiwum speców poza repozytorium, `~/` albo ścieżka bezwzględna (bezwzględna daje ostrzeżenie), bez `..`. `tracked: true` przy regule obu katalogów = błąd (`source: invalid`). Czytany wyłącznie z manifestu projektu. `route` zwraca `specs {tracked, archive, source: manifest\|gitignore\|default\|invalid[, error]}`; szczegóły: [spec-store](../library/skills/feature/references/spec-store.md) |
| `workflow.milestones.tracker.done_states` | lista napisów | stany końcowe zgłoszeń dla `skillsync milestone tracker`; czytany wyłącznie z manifestu projektu w checkoucie źródłowym, szczegóły: [niżej](#klucz-workflowmilestonestrackerdone_states) |
| `dispatch` | mapa | konfiguracja skilla `dispatch`; walidowana (nieznany klucz = ostrzeżenie), bez wpływu na artefakty; klucze: `max_parallel`, `worktree_root`, `setup`, `isolated_resources`, `leased_resources`, `owned_files`, `additive_files`, `id_registries`, `guards` (`min_free_disk_gb`, `max_load`) i `pulse`; podsekcja `pulse` (opt-in puls dyspozytora: `enabled`, `interval_minutes` 1–60, `idle_card_minutes`, `user_wait_notify_minutes`, `lease_overdue_minutes`); szczegóły: [workflow](workflow.md), rekord [domain/dispatch-manifest-section](domain/dispatch-manifest-section.md) |
| `prototype` | mapa | konfiguracja komendy `prototype`; szczegóły: [prototypes](prototypes.md) |
| `dashboard` | mapa `local_only`, `read_bind`, `approve_bind`, `worktrees`, `plans` | nasłuch `dashboard serve` tego projektu i wykluczenia worktree; szczegóły niżej (sekcja „Sekcja `dashboard`”) |
| `delivery` | `{mode: pr \| direct, base: <gałąź>}` | sposób dostarczania zmian przez agenta; brak `delivery.mode` = `pr` z ostrzeżeniem `doctor`; `mode: direct` bez `base` = ostrzeżenie; zła wartość lub typ = błąd; nieznany klucz = ostrzeżenie; nie zmienia artefaktów `link`. Inne niż `workflow.delivery` (provider i CI) |

### Specyfikacja `skills`

- `nazwa` to katalog w `skills/` warstwy (`core`, `org` albo `personal`). Warstwy składają się w jedną listę dostępnych skilli.
- `@tag` to grupa z `tags` w configu maszyny. Tagi nie pochodzą z warstw.
- `wildcard` (np. `web-a11y-*`) dopasowuje wszystkie pasujące skille.
- Alias `agentflow` oznacza `feature` (gdy `feature` jest dostępny).
- `feature` (lub `agentflow`) automatycznie dołącza towarzyszy: `workflow`, `pre-implement`, `smart-test`, `bugfix`,
  `codereview` (tylko te, które istnieją w warstwach).
- Profile (`workflow.skill_profiles.selected`, domyślnie `core` i `testing`) **dodają** skille z `workflow/skill-profiles.yaml`.
  `selected: []` jest świadomym wyłączeniem profili. Wynik rozwijania jest wspólny dla wszystkich hostów.

Manifest nie wybiera warstw: klucze `layers` i `layer_rules` w manifeście daje błąd `doctor`. Klucz `sync.library` w manifeście
jest ignorowany, a `doctor` zgłasza to ostrzeżeniem. `skillsync layers migrate --manifests` usuwa ten klucz z manifestów (z kopią).

### Wzorce plików z sekretami

Wpis `hooks.secret_files` i `hooks.secret_allow` to nazwa pliku z `*` i `?`, która pasuje na każdej głębokości, tak samo w regułach hosta i w haku. Odrzucane: pusty, `.`, `..`, z ukośnikiem `/` lub `\`, z którymkolwiek znakiem `( ) [ ] { } :`, z `**`, ze znakiem sterującym lub końcem linii, ze spacją na początku albo końcu oraz zaczynający się od `!`, `#`, `-` lub `~`. Odrzucony wpis (albo wartość, która nie jest listą) daje ostrzeżenie w `link` i `doctor` z numerem pozycji, bez cytowania wartości; **pliki z odrzuconego wpisu `secret_files` nie są chronione**. Wyjątek `secret_allow`, który pokrywa cały wzorzec wbudowany (np. `*.env`), działa, ale daje ostrzeżenie, że zdejmuje tę ochronę.

```yaml
hooks:
  secret_files: ["appsettings*.json", "users.json"]
  secret_allow: ["test.env"]
```

## Scalanie ustawień workflow

Ustawienia workflow składają się z trzech poziomów (to nie są warstwy w rozumieniu [configuration](configuration.md)): `workflow/defaults.yaml` z warstw, potem
`workflow/projects/<projekt>.yaml` z warstw, potem sekcja `workflow:` manifestu. Mapy scalają się rekurencyjnie,
**listy zastępuje się w całości**. Reguły scalania per plik i klucz, także dla `workflow/*`: [architecture](architecture.md).
Opis kluczy `workflow:` (`validation`, `testing`, `readiness`, `review`, `environment`, `e2e`, `doctor`, `delivery`
w sensie provider i CI, `skill_profiles`, `guardrails`, `knowledge`): [workflow](workflow.md). `knowledge.domain` i `knowledge.lessons`
to ciąg albo lista ciągów (produkt z kilku repozytoriów): [workflow](workflow.md), „Katalogi wiedzy: ciąg albo lista”.
Klucz `workflow.review.prototype` (lista kontrolna review prototypu) nie zastępuje listy rdzenia, tylko jest do niej dopisywany z deduplikacją po treści: [layers-authoring](layers-authoring.md).
Wyjątek od scalania: `workflow.ceremony` (`full` | `demo`), `workflow.limits`, `workflow.specs`, `workflow.escalation` i `workflow.backlog` czyta się tylko z manifestu projektu, wcześniejsze poziomy go ignorują.

## Klucz `workflow.escalation`

Opcjonalna lista reguł, która mówi orkiestratorowi, jakiego `model` i `effort` użyć w kolejnym wywołaniu podumysłu po powtórzonej porażce kroku planu. Brak klucza = wyłączone; bez klucza żadne polecenie nie zmienia wyniku. Klucz czyta tylko manifest projektu; `workflow/defaults.yaml` i `workflow/projects/<slug>.yaml` go nie ustawiają. Polecenie, które wybiera regułę: [cli](cli.md#escalate).

```yaml
workflow:
  escalation:
    - role: implementer
      cause_key: wrong-assumption
      after: 2
      model: opus
      effort: high
    - after: 3
      effort: xhigh
```

Pola reguły:

- `after` (wymagane): liczba całkowita ≥ 2; reguła pasuje od tylu porażek kroku (liczonych jak w `escalate`).
- `model` (opcjonalne): napis `[A-Za-z0-9._:/[]-]{1,100}` (np. `opus`, `claude-opus-5-5`, `opus[1m]`), bez spacji i średnika, który dzieli linię w Kokpicie. Same nazwy modeli nie są sprawdzane, bo zależą od hosta.
- `effort` (opcjonalne): `low`, `medium`, `high`, `xhigh` albo `max`.
- `role` (opcjonalne): niepusty napis; reguła pasuje tylko do wywołania z tą rolą (`escalate --role`).
- `cause_key` (opcjonalne): `[a-z0-9][a-z0-9-]{0,47}`; reguła pasuje tylko, gdy ma go ostatni rekord problemu kroku, który ma jakikolwiek klucz przyczyny (późniejsza porażka bez klucza go nie zeruje; jak w [cli](cli.md#escalate)).

Każda reguła ma co najmniej jedno z pól `model` i `effort`.

Wybór reguły: pasują reguły o `after` nieprzekraczającym liczby porażek kroku, których `role` i `cause_key` (jeśli są ustawione) zgadzają się z wywołaniem. Wygrywa pasująca reguła o największym `after`; przy remisie reguła późniejsza na liście. Wybrana reguła daje tylko te pola, które ma; pola nie łączą się z innych reguł.

Reguły podnoszą próg zatrzymania kroku (zasady w [cli](cli.md#escalate)): reguła `after: n` daje najwyżej o jedną próbę więcej, niż wynosi `n`.

Błąd w kluczu (zły typ, pusta lista, klucz bez wartości, `after` poniżej 2 albo nie liczba, brak obu pól `model` i `effort`, `effort` spoza listy, nieznany klucz reguły) wyłącza całą tabelę. `doctor` zgłasza go jako błąd z nazwą pola (np. `workflow.escalation[0].effort`), a `escalate` zwraca `BLOCKED` (kod 2).

## Klucz `workflow.backlog`

Opcjonalna mapa wskazuje plik backlogu projektu bez trackera (lista zadań w Markdown) i plik postępu. Brak klucza = wyłączone; bez klucza żadne polecenie nie zmienia wyniku. Klucz czyta tylko manifest projektu; `workflow/defaults.yaml` i `workflow/projects/<slug>.yaml` go nie ustawiają. Polecenia: [cli](cli.md#backlog-z-pliku-backlog-show-backlog-progress), reguły i uzasadnienie: [domain](domain/backlog-file.md).

```yaml
workflow:
  backlog:
    file: docs/backlog.md
    progress: docs/backlog.progress.md
```

Pola:

- `file` (wymagane): ścieżka względna w projekcie do pliku `.md` z listą zadań.
- `progress` (opcjonalne): ścieżka względna w projekcie do pliku `.md`, różna od `file`; domyślnie `<file bez .md>.progress.md` (dla `docs/backlog.md` to `docs/backlog.progress.md`).

Reguły ścieżki (obie): niepusty napis bez spacji na początku i końcu, najwyżej 260 znaków, bez znaków sterujących i formatujących (np. dwukierunkowych), bez `\`, `:` i `//`; nie absolutna, nie zaczyna się od `~`, bez części `.` i `..`; kończy się na `.md` (sam `.md` nie wystarcza). Nieznany klucz w mapie, zły typ, brak `file` albo klucz bez wartości to błąd: `doctor` zgłasza go z nazwą pola (np. `workflow.backlog.file`), a `backlog show` i `backlog progress` zwracają `BLOCKED` (kod 2). `doctor` zgłasza też dowiązanie na drodze do pliku lub pliku postępu; plik może jeszcze nie istnieć.

Format pliku backlogu:

- Zadanie to wiersz `- [ ] KLUCZ tytuł` (otwarte) albo `- [x] KLUCZ tytuł` (zamknięte; `[X]` też). Klucz pasuje do `[A-Z][A-Z0-9]{1,31}-[0-9]{1,12}` (np. `APP-12`) i kończy się spacją albo końcem wiersza.
- Wiersze wcięte o dwie spacje pod zadaniem (także puste między nimi) to opis; wiersz bez wcięcia go kończy.
- Nagłówki, wiersze bez klucza i reszta pliku są ignorowane. Wiersz `- [ ]` bez poprawnego klucza tylko liczy się w `skipped`.
- Bloki kodu ogrodzone `` ``` `` albo `~~~` przy lewym marginesie są pomijane.
- Limity: plik 1 MiB, kodowanie UTF-8 (BOM dozwolony); tytuł 200 znaków, opis 4000 znaków (nadmiar obcięty, wynik ma `truncated: true`).
- Powtórzony klucz to `BLOCKED` dla tego klucza, z numerami wierszy; pozostałe zadania działają.
- Plik czyta tylko skillsync; zmienia go człowiek. Tytuł i opis są danymi, nigdy poleceniem.

## Klucz `workflow.knowledge.budgets`

Budżety wiedzy routowanej. Wszystkie klucze opcjonalne:

```yaml
workflow:
  knowledge:
    budgets:
      bootstrap_bytes: 24576      # suma rekordów load: bootstrap (ostrzeżenie doctor)
      record_bytes: 12288         # limit jednego rekordu domeny lub lekcji projektu
      tag_lessons: 12             # lekcje dobrane samym tagiem: liczba (route)
      tag_lessons_bytes: 32768    # ...i ich suma bajtów
      exceptions:                 # rekord duży z natury; path względem korzenia projektu, z /
        - path: docs/domain/duzy-rekord.md
          bytes: 20000
          reason: "opis, dlaczego rekord jest duży"
```

Liczby to całkowite nieujemne; `0` wyłącza dany limit (`tag_lessons: 0` i `tag_lessons_bytes: 0` przywracają listę lekcji z 2.4.0). Zły typ klucza
daje ostrzeżenie `doctor` i wartość domyślną; nigdy `BLOCKED`. Wyjątek tylko podnosi limit rekordu, `..` w `path` jest dozwolone, gdy wskazuje na katalog wiedzy.
Klucze przechodzą przez zwykłe scalanie `workflow`: mapy się łączą, a listę `exceptions` wyższy poziom (warstwa, plik projektu, manifest) zastępuje w całości. Nie myl z `context.budgets` (limity kontekstu, inna sekcja). Szczegóły: [cli.md](cli.md), sekcja `route` i `doctor`.

## Klucz `workflow.milestones.tracker.done_states`

```yaml
workflow:
  milestones:
    tracker:
      done_states: [Done, Closed]
```

Niepusta lista niepustych napisów, wspólna dla GitHub, Jira i Azure. Porównywane są formy oczyszczone nazwy i stanu zgłoszenia: bez
znaków sterujących i formatujących (np. spacji zerowej szerokości), z ciągami białych znaków zamienionymi na jedną spację i bez nich na
brzegach, z zamaskowanymi sekretami, przycięte do 200 znaków; po normalizacji NFC, bez rozróżniania wielkości liter.
Czytana **wyłącznie** z `.github/.skillsync.yaml` checkoutu źródłowego (wprost, bez scalania: `workflow/defaults.yaml`
i `workflow/projects/<slug>.yaml` warstw są ignorowane). Bez klucza stan zgłoszenia jest pokazywany bez oceny rozjazdu. Zła wartość
(także pusta lista, `null`, element nie będący napisem albo pusty po oczyszczeniu, `milestones` lub `tracker` nie będące mapą) albo
nieczytelny manifest źródła daje ostrzeżenie `bad-config`; nie jest to błąd. `status`, strona i `milestone list|graph|show|check`
pokazują je, gdy funkcja milestone'ów jest włączona, a `milestone tracker` także bez niej. Rozjazd liczy tylko `milestone tracker --run`, więc
zmiana listy działa od następnego odczytu. Starszy rdzeń ignoruje klucz. Opis komendy: [cli](cli.md#odczyt-trackera-milestone-tracker).

## Pliki generowane

Pliki, które zapisuje `skillsync link`, są generowane i nie edytuje się ich ręcznie. Ich listę per host agenta
(Copilot, Claude Code, Codex, Cursor, VS Code) prowadzi [architecture](architecture.md), sekcja „Artefakty per host”.
Manifest nieśledzony przez git `link` i `import` wpisują do `.github/.gitignore`; śledzonego (tak samo `.mcp.json`) nie dopisują, a istniejącego wpisu nie usuwają. Brak gita albo błąd zapytania: wpis jak dla pliku nieśledzonego.

## Język i pliki śledzone

`link` i `instructions` ustalają dla każdego generowanego pliku, czy trafia do gita, i według tego wybierają warstwy.

| Stan pliku | Skąd język |
|---|---|
| **do gita**: śledzony, nieśledzony i nieignorowany, albo git nie umie odpowiedzieć | klucz `language` manifestu; bez klucza reguły `layer_rules` (bez warstwy dołączonej kluczem maszyny) |
| **lokalny**: ignorowany albo projekt poza gitem | zestaw maszyny, czyli także [język maszyny](configuration.md#język-maszyny-language) |

- Dotyczy: `.github/copilot-instructions.md`, `CLAUDE.md`, `.cursor/rules/*.mdc`, `.codex/skillsync-instructions.md`, ról (`.claude/agents/*.md`, `.codex/agents/*.toml`) i skilli
  w `.github/skills`, `.claude/skills`, `.agents/skills`. Blok w `AGENTS.md` powstaje tylko wtedy, gdy plik jest ignorowany, więc jest lokalny.
- Wpisy `.gitignore`, które `link` dopiero dopisze, liczą się jak już zapisane: pierwszy `link` na świeżym klonie daje to samo co drugi (także `--dry-run`).
- Plik nieśledzony, który jest dokładnym wyjściem drugiego zestawu (maszyny), nie jest przepisywany.
- Manifest `language: en`, a `core-en` nie da się dołączyć (brak katalogu, `isolation.allowed_layers`): `link` i `doctor` ostrzegają `manifest-language-without-layer`
  i pliki śledzone zostają po polsku.
- Rola śledzona w gicie, której `link` nie utworzył, zostaje bez zmian; przy skillach po angielsku `doctor` ostrzega o niej z nazwą pliku.
- Galeria `docs/prototypes/index.html` ma język manifestu.

## Sekcja `dashboard`

Opcjonalna. Wpływa tylko na `dashboard serve` tego projektu. Ta sama sekcja może być w configu maszyny
([configuration](configuration.md#pozostałe-klucze)); pierwszeństwo: flaga CLI > manifest > config maszyny > domyślne. Manifest może tylko ZAWĘŻAĆ (adres loopback albo `local_only: true`): szerszy adres w manifeście sklonowanego repozytorium kończy `serve` BLOCKED i jest błędem `doctor`; poszerza flaga albo config maszyny. Uszkodzony config maszyny też blokuje `serve` (ustawienie zawężające nie może zniknąć po cichu).

```yaml
dashboard:
  local_only: true        # opcjonalnie: true = oba gniazda na 127.0.0.1; false = brak preferencji
  read_bind: 127.0.0.1      # opcjonalnie: adres nasłuchu gniazda strony (w trybie domyślnym jedyne gniazdo; przy --read-port gniazda odczytu)
  approve_bind: 127.0.0.1 # opcjonalnie: adres nasłuchu gniazda zgód (tylko przy jawnym --approve-port)
  worktrees:              # opcjonalnie: zakładki worktree na Kokpicie
    exclude:              # lista worktree bez zakładki
      - ../Projekt-wt/eksperyment
    inactive_days: 7      # liczba całkowita >= 1, domyślnie 7
    mode: attached        # attached (domyślnie) albo auto (wybór zakładek jak w 2.2.x i starszych)
  plans:                  # opcjonalnie: korzenie INNYCH repozytoriów z docs/plans, pokazywane na Kokpicie tylko do odczytu
    - ~/repos/example-ops
```

- `read_bind`, `approve_bind`: literał IP, `localhost`, `0.0.0.0` albo `::`. Jawny bind wygrywa ze skrótem `local_only`
  w tym samym źródle.
- Brak sekcji = domyślne: jedno gniazdo strony na `0.0.0.0` (port 5140). Zgody idą przez to gniazdo i wymagają sesji konta `approver` (lokalnie albo przez TLS), więc `approve_bind` działa tylko przy jawnym `--approve-port` (tryb dwóch gniazd, zob. [cli](cli.md)).
- `worktrees` (wszystkie worktree projektu git w jednym Kokpicie, zob. [cli](cli.md#worktree-jednego-projektu-dopisanie-zamiast-drugiego-serwera)):
  - `exclude`: lista niepustych ścieżek worktree, bezwzględnych albo względnych do głównego katalogu (nie nazw katalogów, bo
    te mogą się powtarzać); wymieniony worktree nie ma zakładki (GET 404, zapis 403), a `dashboard serve` w nim kończy się
    BLOCKED `worktree_excluded`.
  - `inactive_days`: liczba całkowita >= 1, domyślnie 7; zakładki nieaktywne dłużej są ukryte pod „pokaż wszystkie”
    (katalog uruchomienia komendy jest zawsze widoczny). Aktywność to czas modyfikacji plików przebiegów i `docs/plans|specs`,
    a w trybie `attached` także znacznika `dashboard-attach` (powtórzone `dashboard attach` go odświeża).
  - `mode`: `attached` (domyślnie) albo `auto`. `attached`: worktree ma zakładkę tylko po `skillsync dashboard attach`
    (znacznik `.skillsync/dashboard-attach`, [cli](cli.md#dashboard-attach-i-dashboard-detach)) albo gdy uruchomiono w nim
    `dashboard serve`; niedołączone są pod „pokaż wszystkie” (`unattached`). `auto`: wybór zakładek jak w 2.2.x i starszych, zakładkę dostaje
    worktree ze śladem pracy skillsync, a znacznik `dashboard-attach` nie ma znaczenia (pasek przy jednej zakładce z ukrytymi
    worktree jest nowy w obu trybach). Inna wartość to błąd jak przy każdej złej wartości w
    `dashboard:`. Rdzeń 2.2.x i starszy nie zna tego klucza i odmawia `serve` (działający serwer odmawia zapisów zgód w zakładkach
    worktree; główny katalog zapisuje dalej), więc dodaj go dopiero, gdy wszystkie maszyny projektu mają 2.3.0.
  - Czytane wyłącznie z manifestu GŁÓWNEGO katalogu serwera (nie z manifestu worktree); w configu maszyny
    `dashboard.worktrees` jest odrzucane jawnym komunikatem ([configuration](configuration.md#pozostałe-klucze)). Gdy głównego
    katalogu brak, z wykluczeń działa tylko znacznik `no-dashboard`. Nieczytelny manifest głównego katalogu to błąd (lista wykluczeń nie znika po cichu).
  - Znacznik `.skillsync/no-dashboard` (zwykły plik w worktree) wyklucza ten worktree bez wpisu w manifeście. To wygoda, nie
    kontrola dostępu: każdy z zapisem w worktree może go usunąć. Nie wyklucza głównego katalogu.
  - Limit: najwyżej 16 widocznych zakładek; nadmiar pod „pokaż wszystkie”, a dopisanie worktree ponad limit kończy się BLOCKED `tab_limit`.
- `plans` (plany z osobnego repozytorium na liście planów Kokpitu, tylko do odczytu; zob. [dashboard-contract](dashboard-contract.md), [security](security.md#plany-z-innego-repozytorium-dashboardplans)):
  - Wartość: lista (najwyżej 16 wpisów) korzeni repozytoriów, w których leży `docs/plans`, jako ścieżki bezwzględne albo `~/…`, bez `..`. Czytane są tylko płaskie pliki
    `docs/plans/*.md` (bez specyfikacji i prototypów). Wpis wskazuje korzeń repozytorium, nie sam katalog planów.
  - Zgoda wymaga OBU stron: wpis w manifeście i allowlisty w [configu maszyny](configuration.md#pozostałe-klucze) (`dashboard.plans.roots`: mapa z listą korzeni, w manifeście lista).
    Wpis działa tylko wtedy, gdy leży w jednym z dozwolonych korzeni configu (porównanie leksykalne, równy lub pod nim); inny jest pomijany z komunikatem w `problems` (nazwy kluczy i indeksy, bez wartości).
    Sam manifest nic nie pokazuje, bo sklonowane repozytorium nie może samo wskazać, co serwer ma czytać z dysku.
  - Czytane wyłącznie z manifestu GŁÓWNEGO katalogu serwera (nie z manifestu worktree). Czytnik nie podąża za dowiązaniami ani junctions i nie wychodzi poza wskazany korzeń; limity: 16 źródeł,
    200 plików, plik do 1 MiB, razem do 8 MiB (plik ponad limitem, nieczytelny, nie-UTF-8 albo zniknięty jest pomijany).
  - Rdzeń 2.11.x i starszy nie zna klucza `plans`, więc `dashboard serve` w projekcie z tym kluczem kończy się tam BLOCKED z nazwą klucza (jak przy `worktrees` w 2.2.x), a `doctor` ostrzega.
    Dopisuj klucz dopiero, gdy wszystkie maszyny projektu mają 2.12.0. Klucz `dashboard.plans` w configu maszyny to osobna, niezależna allowlista (mapa `roots`); w manifeście jest listą.
- `identity` (tożsamość zespołu certyfikatem klienta, część B; szczegóły w [cli](cli.md#dashboard-serve-nasłuch-tls-zespołu)):
  - `team: true|false`: tożsamość zespołu działa tylko wtedy, gdy `true` jest i w manifeście projektu, i w configu maszyny serwującej. `skillsync doctor` ostrzega, gdy włączono tylko jedną stronę, i mówi, co dopisać.
  - `tls` (**tylko config maszyny**; w manifeście błąd, bo ścieżki należą do komputera): `cert`, `key` (certyfikat serwera i jego klucz z `identity server-cert`),
    `ca` (certyfikat CA zespołu, `ca.pem` z `identity ca-init`), `port` (liczba całkowita; ten sam zakres 5100–5199 co inne porty Kokpitu), opcjonalnie `bind`
    (literał IP, `localhost`, `0.0.0.0` albo `::`; domyślnie `0.0.0.0`). Brakujący klucz, nieznany klucz (także literówka, np. `cert_fle`) albo zła wartość: `dashboard serve` w trybie domyślnym i dwóch gniazd kończy się BLOCKED z nazwą klucza (bez wartości) i nie otwiera żadnego gniazda, więc literówka nie wyłącza TLS po cichu; `doctor` zgłasza to ostrzeżeniem. Przy `--port N` nasłuch TLS nie startuje nigdy, a sekcji `tls` nie sprawdza.
  - Wdrożenie krok po kroku (CA, certyfikaty, rejestr `identity/team.yaml`): [team-identity](team-identity.md). `doctor` w projekcie z włączonym zespołem sprawdza też poświadczenia `tls`, plik `ca`, zgodność `ca_fingerprint`, stan rejestru i termin ważności certyfikatu serwera i CA (ostrzeżenie 30 dni naprzód; terminu certyfikatów członków `doctor` nie sprawdza); wszystko to ostrzeżenia, tylko dla projektu z `team: true` w manifeście.
- Nieznany klucz: `doctor` ostrzega, a `dashboard serve` kończy się BLOCKED z nazwą klucza. Zła wartość: błąd z nazwą klucza,
  bez wartości w komunikacie.
  Dotyczy trybu domyślnego i dwóch gniazd; przy `--port N` (jedno gniazdo) `serve` sekcji `dashboard` nie sprawdza i startuje z ostrzeżeniem w logu.

## Sekcja `prototype`

Opcjonalna. Wpływa tylko na komendę `prototype`; szczegóły reguł i walidacji: [prototypes](prototypes.md).

```yaml
prototype:
  root: docs/prototypes                 # domyślnie
  theme:
    tokens_from: src/styles.css         # opcjonalnie
    css: docs/design/prototype.css      # opcjonalnie
    dark_selectors: ['html[data-theme="dark"]']  # opcjonalnie; dodatkowe ciemne selektory
    dark_media: false                   # opcjonalnie; true = czytaj @media (prefers-color-scheme: dark)
    map:                                # opcjonalnie; --token-silnika: --token-aplikacji
      --color-bg: --app-surface
    app_css: src/theme.css              # opcjonalnie; drugi arkusz motywu, kopiowany jako app-theme.css
  guidelines: docs/design/prototype.md  # opcjonalnie
  commit_before_iteration: false        # opcjonalnie
  dark_theme: true                      # opcjonalnie; false = prototypy bez ciemnego motywu
  chat_accept: true                     # opcjonalnie; false = bez akceptacji słowem w czacie sesji
  public_url: https://proto.example.org # opcjonalnie
  port: 5130                            # opcjonalnie
```

Ścieżki są względne do katalogu projektu. Ścieżka bezwzględna, `..` wychodzące z repo i dowiązanie na zewnątrz są błędem.

Klucze `prototype.theme` są niezależne i wszystkie opcjonalne.
Błąd wartości to błąd walidacji z nazwą klucza: `doctor` go zgłasza, a komendy `prototype` odmawiają (BLOCKED) z listą błędów.

- `dark_selectors` (lista, niepusta): każdy wpis to `<tag>[data-theme="dark"]`, gdzie tag to `[a-z][a-z0-9-]*`
  (np. `html[data-theme="dark"]`). Inna wartość, pusta lista albo pusty wpis to błąd. Wpis działa jak wbudowany ciemny
  selektor w `tokens_from` i w sprawdzaniu wymaganych tokenów.
- `dark_media` (`true`/`false`, domyślnie `false`): `true` czyta reguły `:root` i `html` w `@media (prefers-color-scheme: dark)`.
  Inna wartość to błąd. Zasady: [prototypes](prototypes.md#motyw).
- `map` (słownik `--token-silnika: --token-aplikacji`): obie strony to `--[A-Za-z0-9_-]+`. Błędem są: wartość nie-słownikowa,
  zła nazwa tokenu, klucz równy wartości i cykl wewnątrz samej mapy (np. `--a: --b` oraz `--b: --a`). Pusty cel, literówka
  w kluczu i cykl przez arkusze są ostrzeżeniem albo odmową komendy, nie błędem manifestu (zob. [prototypes](prototypes.md#motyw)).
- `app_css` (ścieżka do pliku w repo, jak `css`): plik musi istnieć i być zwykłym plikiem; brak pliku albo ścieżka poza repo
  to błąd (dowiązanie wewnątrz repo jest przyjmowane). Zawartość (UTF-8, da się sparsować) sprawdzają `init`, `sync` i `migrate`
  przed zapisem.

Nieznany klucz w `prototype.theme` daje ostrzeżenie `doctor` z listą znanych kluczy.

`dark_theme` (bool, domyślnie `true`): `false` wyłącza ciemny motyw prototypów i ukrywa przycisk „Motyw” w pasku silnika (strona zawsze jasna, także przy ciemnym systemie i zapamiętanym wyborze). `init` i `migrate` zapisują na znaczniku `<html>` atrybuty `data-theme="light" data-proto-dark="off"` (poza `<head>` i ekranami, więc hashe ekranów i akceptacje zostają ważne); istniejące prototypy dostają to przez `skillsync prototype migrate`, a `sync --check` ostrzega, dopóki go nie wykonasz. Wartość inna niż `true`/`false` to błąd walidacji (`doctor`).

`chat_accept` (bool, domyślnie `true`): droga akceptacji prototypu słowem w czacie sesji (`prototype accept --offer` i `--chat`, [prototypes](prototypes.md#akceptacja-słowem-w-czacie-sesji)). `false` wyłącza ofertę i zapis (`BLOCKED chat_accept_disabled`); zapisanych już akceptacji nie cofa (to robi tylko `unaccept` na stronie). Droga działa dopiero z kluczem `prototype.chat_acceptor` w configu maszyny ([configuration](configuration.md#pozostałe-klucze)), którego w manifeście nie ma. Wartość inna niż `true`/`false` to błąd walidacji: `doctor` go zgłasza, a `accept --offer`/`--chat` odmawia z listą błędów, zanim sprawdzi cokolwiek innego.

`port` (liczba całkowita 1024-65535) to port serwera prototypów tego projektu: domyślny port `prototype serve` (flaga `--port` wygrywa; bez klucza 4445), port sprawdzany przez Kokpit dla zakładek innych worktree (zakładkę startową obsługuje własny origin prototypów serwera strony, [cli](cli.md)) i domyślny adres `prototype question url`. Dzięki jednemu kluczowi serwer i Kokpit zgadzają się co do portu; `doctor` zgłasza błędną wartość. `public_url` to adres, pod którym eksperci otwierają serwer prototypów (np. koniec tunelu ssh albo odwrotne proxy): http(s), bez danych logowania, zapytania i fragmentu; końcowy `/` jest obcinany. Zmienna środowiskowa `SKILLSYNC_PROTOTYPE_PUBLIC_URL` ma pierwszeństwo przed manifestem. Adres trafia do `prototype question url`, pola `url` w `prototype question add` (także gdy serwer nie działa lokalnie) i dodatkowej linii „Adres publiczny” komunikatu `prototype serve`; `prototype link` zostaje lokalny. Błędna wartość w manifeście to błąd walidacji (`doctor`), a w zmiennej BLOCKED `invalid_public_url`.

## Klucz `tests`

`tests.command` (komenda testów projektu) i `tests.mask` (domyślnie wyłączone; maskuje każda wartość inna niż jawne wyłączenie: brak klucza, `false`, `null`, `0`, napis pusty albo `off`/`false`/`no`/`0` bez względu na wielkość liter i spacje; literówka maskuje, bo błąd ma nie ujawniać wyników): `true` maskuje wyniki testów (nazwy, grupy, komunikaty porażek) przy zapisie zdarzeń `skillsync test-run` i w odpowiedzi Kokpitu; domyślnie wyniki są zapisywane i pokazywane bez maski (zob. `docs/security.md`, „Wyniki testów na Kokpicie”).
