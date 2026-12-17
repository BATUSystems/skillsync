# Własna warstwa: organizacja albo osobista

Warstwa to repo git z układem `skills/`, `instructions/`, `agents/`, `workflow/` i plikiem `layer.yaml`.
Warstwa **org** niesie wiedzę jednej organizacji; warstwa **personal** niesie Twoje nawyki, opcjonalną personę agenta
i własne narzędzia. Gotowy przykład: [examples/personal-layer/](examples/personal-layer/).
Jak warstwy składają się w projekcie i jaka jest semantyka scalania: [architecture](architecture.md).
Podpinanie warstw na maszynie: [configuration](configuration.md).

## 1. Załóż repo

```bash
skillsync layers init ~/Repos/moje-skillsync --kind personal --id moja   # albo --kind org
git -C ~/Repos/moje-skillsync add -A
git -C ~/Repos/moje-skillsync commit -m "Szkielet warstwy"
```

Komenda tworzy repo git z hookami strażnika, ale bez commita. `layers add` (§4) klonuje repo, więc szkielet trzeba
najpierw zatwierdzić. Opcje: `--id ID` (domyślnie nazwa katalogu; `id` musi być tym samym, które podasz w `layers add`),
`--json`.

`layers init` tworzy:

- `layer.yaml` (`version: 0.1.0`, `core_min` równe wersji generatora);
- `README.md` i `CHANGELOG.md`;
- `instructions/_base.d/10-persona.md` (bez persony, z komentarzem-podpowiedzią);
- `leakguard/identity.yaml` (`schema: 1`, `layer: <id>`, `terms: []`);
- `.gitignore`;
- repo git z hookami `pre-commit` i `pre-push`;
- wpis `leakguard.targets.<id>` w configu maszyny.

### Bez symlinków

Repo warstwy nie może zawierać symlinków, junctions ani reparse points. Zakaz obejmuje też ścieżkę do `subdir` warstwy
oraz pliki `layer.yaml` i `.leakguard/patterns.yaml`. W takim repo `skillsync layers check` zgłasza błąd
`symlink-in-layer`, a `leakcheck` kończy się BLOCKED. Symlinki, które generator sam tworzy w projektach i w cache,
są w porządku.

Znane ograniczenie: placeholdery chmury (OneDrive „pliki na żądanie”, iCloud Drive z optymalizacją miejsca) i pliki
deduplikacji mają atrybut reparse point i zostaną odrzucone. Nie trzymaj checkoutu warstwy w folderze synchronizowanym
w trybie „na żądanie”.

## 2. `layer.yaml`

```yaml
schema: 1
id: moja
kind: personal          # org | personal
version: 0.1.0
core_min: X.Y.Z         # minimalna wersja rdzenia
requires: []            # inne warstwy, których potrzebujesz
identity: leakguard/identity.yaml   # tylko warstwy prywatne
```

- `version` i `core_min` mają format `X.Y.Z`. `core_min` jest porównywane z wersją generatora.
- `layers check` zwraca BLOCKED (2), gdy brakuje `version` lub `core_min`, gdy `requires` albo `core_min` nie są spełnione,
  albo gdy zależności tworzą cykl.
- `layers check` ostrzega o braku `README.md`, `CHANGELOG.md` albo `version` w warstwie.

Pola `layer.yaml`: `schema` (wymagane, `1`), `id` (`[a-z0-9][a-z0-9-]*`), `kind` (`core`, `org` albo `personal`), `version`,
`core_min` (SemVer), `requires` (lista `id`), `identity` (ścieżka względna, domyślnie `leakguard/identity.yaml`). Opcjonalne:
`translation_of: core` (tylko `kind: org`; warstwa jest tłumaczeniem rdzenia, zob. „Warstwa tłumaczenia” w §4), `language` (kod małymi literami, np. `en`),
`supersedes` (lista wpisów `{id, since, replacement, matches, reported_by, parity, migration}`: narzędzie warstwy zastępuje lokalne pliki projektu;
zły wpis jest pomijany z ostrzeżeniem `supersedes-invalid`, a `id` wpisu powinno być w `CHANGELOG.md` warstwy), `feedback` (niżej) i `budgets` (niżej). Nieznane
klucze są ignorowane. Brak `layer.yaml` daje BLOCKED. Zasady `supersedes` i indeksu narzędzi: [domain/tools-and-superseding](domain/tools-and-superseding.md).

Kody `layers check`:

| Poziom | Kody |
|---|---|
| BLOCKED (2) | `core-missing`, `layer-yaml-invalid`, `layer-yaml-missing`, `id-mismatch`, `kind-mismatch`, `version-missing`, `core-min-missing`, `core-min-unmet`, `requires-unmet`, `requires-cycle` |
| FAIL (1) | `symlink-in-layer`, `hook-missing`, `identity-invalid`, `case-collision`, `override-without-consent`, `merge-invalid`, `alias-collision`, `attribution-text`, `lessons-index-key` (indeks lekcji z `entries:` zamiast `lessons:`), `translation-*` (warstwa tłumaczenia, zob. §4) |
| ostrzeżenie | `feedback-invalid`, `readme-missing`, `changelog-missing`, `identity-layer-mismatch`, `core-version-mismatch`, `hook-legacy`, `instruction-collision`, `orphans`, `core-not-first`, `personal-not-last`, `project-name-mismatch`, `rule-unreachable`, `core-only-ignored`, `supersedes-invalid`, `supersedes-changelog-missing`, `tools-index-invalid`, `tool-header-incomplete`, `budgets-invalid`, `file-over-budget`, `budget-exception-invalid`, `budget-exception-unneeded` |
| informacja | `layer-absent`, `isolation-layer-absent`, `tool-id-shadowed`, `tool-supersedes-ignored` |

Pełny wykaz z efektem w `doctor` i `link`: [domain/layers](domain/layers.md), „Istotność kodów `layers check`”. `doctor` zamienia kody BLOCKED oraz `attribution-text`, `attribution-data-invalid` i `lessons-index-key` na błędy, pozostałe na ostrzeżenia. Manifest z `layers` lub `layer_rules` daje błąd `doctor`.

### Zgłoszenia zmian do warstwy (`feedback:`)

Warstwa może wskazać, dokąd zespoły spoza jej repozytorium zgłaszają potrzebę zmiany: `feedback: {kind: azure-boards, organization, project, area, type, labels}`
(organizacja i projekt wzorcami, `area` jako ścieżka pod projektem z `/`, `type` domyślnie `Task`, do 5 etykiet bez zarezerwowanych `fb-`, `fbk-`, `layer:`, `feedback`,
`core-candidate`). To tylko propozycja: cel zatwierdza człowiek w konfiguracji maszyny (`feedback_targets`), a zła sekcja daje ostrzeżenie `feedback-invalid` i jest pomijana.
Szczegóły: [zgłoszenia zmian](domain/feedback-channel.md).

### Budżety rozmiaru plików (`budgets:`)

`layers check` mierzy pliki skilli i ról warstwy (bajty po zamianie CRLF na LF) i ostrzega `file-over-budget`, gdy plik przekracza limit:

```yaml
budgets:
  skill_bytes: 24576       # skills/<nazwa>/SKILL.md
  reference_bytes: 32768   # inne pliki .md pod skills/<nazwa>/
  agent_bytes: 8192        # agents/<nazwa>.md
  exceptions:
    - {path: skills/feature/SKILL.md, bytes: 30720, reason: "do przycięcia, zob. roadmap"}
```

Brak sekcji = te wartości domyślne; 0 wyłącza limit rodzaju. Wyjątek podnosi limit jednego pliku i wymaga powodu. Zła sekcja daje
`budgets-invalid` (wartość domyślna), zły wyjątek `budget-exception-invalid`, a wyjątek dla pliku mieszczącego się w limicie
`budget-exception-unneeded`. Wszystkie są ostrzeżeniami. Pliki ponad limit rodzaju (także objęte wyjątkiem) są w polu `budgets`
raportu `skillsync layers check --json`. Szczegóły: [domain/library-budgets](domain/library-budgets.md).

### Tożsamość (tylko warstwy prywatne)

Plik `leakguard/identity.yaml` opisuje terminy, których nie może zawierać repo publiczne: nazwy organizacji, projektów,
osób i domen. Format jest zapisany w [security](security.md). Plik nie trafia do repo publicznego i nie jest składany
z innymi warstwami.

Format `identity.yaml`: `schema: 1`, `layer: <id>`, `terms: []`. Każdy termin ma pola `term`, `kind`
(`org`, `project`, `domain`, `person`, `domain-term`, `machine`, `owner-nick`, `owner-name`, `persona`, `publisher`), `case`
(`insensitive` domyślnie albo `sensitive`), `allow_in` (domyślnie `[layer]`), `path_classes` (podzbiór `instrukcje`, `atrybucje`,
`inne`) i `match` (`part` domyślnie albo `whole`).

## 3. Co można dodać

| Element | Gdzie | Uwagi |
|---|---|---|
| nowy skill | `skills/<nazwa>/SKILL.md` | nazwa nie może kolidować z rdzeniem bez `allow_override` (org) |
| fragment instrukcji bazowych | `instructions/_base.d/NN-nazwa.md` | sumowane w kolejności warstw, potem nazw plików |
| szablon instrukcji | `instructions/<nazwa>.md` | późniejsza warstwa wygrywa |
| rola agenta | `agents/<nazwa>.md` | |
| indeks narzędzi | `tools/index.yaml` | rekordy po `id`; późniejsza warstwa zastępuje rekord wcześniejszej (warstwa org zacieniająca rekord rdzenia potrzebuje `allow_override`); katalog `tools/` podlega skanowi atrybucji; zasady: [domain/tools-and-superseding](domain/tools-and-superseding.md) |
| ustawienia workflow | `workflow/defaults.yaml`, `workflow/projects/*.yaml` | zasady scalania: [architecture](architecture.md); listę kontrolną review prototypu rozszerzasz kluczem `review.prototype` (pozycje warstw, projektu i manifestu są dopisywane do listy rdzenia bez `allow_override`, bez usuwania pozycji rdzenia, dedup po treści dosłownej: zostaje pierwsza; warstwa, która go używa, deklaruje `core_min` co najmniej 1.6.0) |
| persona i imiona kart (tylko personal) | `instructions/_base.d/10-persona.md`, nakładka imion | |

**Pola frontmattera roli** (`agents/<nazwa>.md`, Claude Code). Podstawowe: `name`, `description`, `tools`, `model`. Dodatkowe: `effort`, `omitClaudeMd` (rola nie widzi CLAUDE.md), `maxTurns` (limit tur; po nim podumysł zwraca wynik częściowy, wznawialny przez `SendMessage`). Starszy Claude Code pomija nieznane pole bez komunikatu, więc `skillsync doctor` wypisuje jeden wpis `info` z wymaganą wersją (tabela `ROLE_FIELDS` w `skillsync_workflow/skill_frontmatter.py`; `doctor` nie uruchamia `claude` i nie wykrywa zainstalowanej wersji). Nowe pole roli wymaga wpisu w tej tabeli (pilnuje tego test). Limity i uzasadnienie: tabela ról w `skills/feature/references/claude.md`. Wzorzec Bash w `disallowedTools` usuwa cały Bash podumysłu, więc nie służy do zawężania poleceń.

Zasady treści:

- persona agenta i imiona kart należą wyłącznie do warstwy personal; warstwy core i org ich nie zawierają;
- warstwa org niesie treść jednej organizacji; wiedza wspólna kilku organizacji trafia do warstwy core tylko wtedy,
  gdy jest ogólna i neutralna;
- warstwa personal nie zawiera nazw klientów ani ich projektów;
- każda warstwa ma `README.md`, `CHANGELOG.md` i `version` w `layer.yaml`.

Kolejność fragmentów `_base.d`: fragmenty `00-`…`09-` idą przed tekstem bazowym rdzenia, pozostałe po nim, a wszystkie przed
znacznikiem `SKILLSYNC:BASE-END`. Każdy fragment jest w znacznikach `SKILLSYNC:FRAGMENT begin/end <warstwa>/<plik>`.

Plik `imiona.md` (w skillu `dispatch` w warstwie personal) nie jest czytany przez kod. Czyta go agent; nakładka działa per plik
w kompozycie skilla.

## 4. Podłącz warstwę

```bash
skillsync layers add moja --kind personal --source ~/Repos/moje-skillsync
skillsync layers use moja --match "**"
skillsync layers check
```

`layers add` klonuje warstwę, rejestruje ją w configu, instaluje hooki `pre-commit` i `pre-push` ze strażnikiem wycieków
w checkoucie (bez nadpisywania istniejących hooków) i dopisuje wpis celu strażnika. Nowa warstwa bez tożsamości ma ostrzeżenie `coverage: generic`.
`layers add` nie tworzy reguły `**`: tę dodaje `layers use`. Wyjątek: warstwa `core` dodana do configu bez żadnej reguły dostaje
regułę domyślną `**: [core]` (bez niej żaden projekt nie pasuje, a `layers use` odmawia rdzenia). Nowa reguła z `layers use` bierze `use`
reguły `**`; gdy ta nie ma warstwy personal, a w configu jest dokładnie jedna, nowa reguła ją dostaje (jak bez reguły `**`).

Dodatkowe opcje `layers add`: `--subdir` (katalog z układem biblioteki w repo), `--ref` (tag, gałąź albo commit), `--path` (własny katalog checkoutu),
`--writable` / `--read-only` (czy `push` może zapisywać do warstwy), `--json`.

### Warstwa tłumaczenia

Warstwa `org` z `translation_of: core` i `language: <kod>` w `layer.yaml` jest tłumaczeniem rdzenia. Deklaracja to tylko roszczenie: zgodę wyraża config maszyny,
wpis dodany flagą `--translation`:

```bash
skillsync layers add core-en --kind org --source <repo> --subdir layers/core-en --translation
skillsync layers translations [--project <ścieżka>]      # raport zgodności z rdzeniem
skillsync layers translations --update                   # po przeglądzie przekładów: zapis translations.lock.yaml
```

Bez zgody `layers check` zgłasza `translation-not-consented`, a zgoda bez deklaracji to `translation-not-declared`. Tłumaczenie może zastępować pliki Markdown
skilli, ról i instrukcji o tej samej ścieżce bez `allow_override`; pozostałe pliki pozostają pod modelem zaufania. Reguły, kody `translation-*` i ryzyko rezydualne:
[domain/layers](domain/layers.md), „Warstwa tłumaczenia”. Język skilli wybiera `layer_rules`, język interfejsu klucz manifestu `language` ([manifest](manifest.md)).

Strażnik na katalogu, w którym edytujesz warstwę, wymaga jawnego celu: `skillsync leakcheck ~/Repos/moje-skillsync --target moja`.

`link` czyta checkout warstwy (`~/.local/share/skillsync/layers/<id>`), a nie katalog, w którym edytujesz. Po każdej
zmianie: commit, `skillsync layers update moja`, potem `skillsync link <projekt>`.

### Warstwa dołączona przez klucz języka

Tłumaczenia rdzenia `core-en` nie trzeba podłączać ręcznie: przy `language: en` w configu maszyny `link` dołącza `layers/core-en` z checkoutu warstwy `core`
zaraz po niej. `layers list --json` oznacza taką warstwę polem `implicit: true`. Jest tylko do odczytu, a `watch` obserwuje jej katalog.

- Nie jest dołączana, gdy reguła ma już warstwę tłumaczenia, przy `--layer` i bez warstwy `core`.
- Katalog musi leżeć wewnątrz checkoutu rdzenia, bez dowiązań po drodze, z poprawnym `layer.yaml` (`id: core-en`, `kind: org`, `translation_of: core`, `language: en`)
  i `core_min` nie wyższym niż generator. Inaczej: ostrzeżenie `translation-layer-invalid` i skille zostają polskie. Wpis `core` w formie `path: <checkout>/library`
  bez `subdir` nie widzi tego katalogu; ostrzeżenie podaje linię naprawy (`path: <checkout>`, `subdir: library`).
- `isolation.allowed_layers` bez `core-en`: ostrzeżenie `translation-layer-not-allowed`.
- Reguła z ręcznie wybraną warstwą tłumaczenia działa jak dotąd; gdy język maszyny jest inny, `doctor` i `status` zgłaszają `language-mismatch`.
- `doctor` wymienia (poziom info) aktywne skille bez tłumaczenia; zostają po polsku.

## 5. Kilka organizacji

Każda organizacja to osobna warstwa i osobna reguła `match` na jej katalog projektów. Nie łącz treści dwóch organizacji
w jednej warstwie. Zobacz [configuration](configuration.md) i [security](security.md).

## 6. Wersje i aktualizacja

Podbijaj `version` zgodnie z tabelą poniżej, taguj `vX.Y.Z` i prowadź `CHANGELOG.md`. Użytkownicy aktualizują warstwy
przez `skillsync pull` (albo `skillsync layers update`).

| Kiedy podbić | Warstwa ze skillami (org, personal) |
|---|---|
| **MAJOR** | usunięcie lub zmiana nazwy skilla, szablonu instrukcji albo roli; zmiana ścieżki pliku nadpisywanego przez inne warstwy; zmiana `id` elementów scalanych; zmiana semantyki skilla łamiąca istniejące manifesty; podniesienie `core_min` o major |
| **MINOR** | nowy skill, szablon, referencja albo fragment; podniesienie `core_min` o minor; rozszerzenie skilla bez zmiany istniejącego zachowania |
| **PATCH** | poprawki tekstu, aktualizacja danych (osoby, kontakty, adresy), literówki |

Podbicie major wymaga wpisu **Breaking** w `CHANGELOG.md` warstwy. Wersje rdzenia i jego zasady: [upgrading](upgrading.md).

## 7. Kontakt i autorstwo

Warstwa org może podawać osobę kontaktową w `README.md`. Strażnik dopuszcza imię i nazwisko w warstwie org, a w rdzeniu
i w warstwie personal nie. Adresy autorów commitów muszą należeć do listy celu w configu.

## 8. Przeniesienie zmian z projektu do warstwy

`skillsync push [ścieżka] [--dry-run] [--to-layer ID]` przenosi lokalne zmiany skilli i instrukcji do właściwej warstwy,
po `leakcheck` celu. Zapis do właściciela; nowe pliki trafiają do warstwy wskazanej przez `--to-layer` (domyślnie personal).
Zapis do `core` wymaga `--to-layer core`.

Przy wielu warstwach `push` zapisuje każdy zmieniony plik do warstwy, z której ten plik pochodzi **w zestawie, z którego powstał**: dla pliku generowanego
to zestaw tego pliku ([manifest](manifest.md#język-i-pliki-śledzone)), dla pliku w kompozycie skilla zestaw zapisany w rejestrze. Pliki warstwy `core`
bez `--to-layer core` są pomijane z `[info]`. Warstwa na odłączonym HEAD albo `core` z `--to-layer core` bez prawa zapisu daje BLOCKED; wtedy `push`
nie zapisuje niczego w tym projekcie.

`push` kończy się `[conflict]` i kodem 2, bez zapisu w projekcie, a linia `[info]` mówi, gdzie leży edycja i co zrobić:

| Konflikt | Co oznacza | Naprawa |
|---|---|---|
| `owner layer <id> is read-only` | właściciel poza `core` jest tylko do odczytu (`writable: false`, także dołączona `core-en`) | wprowadź zmianę w warstwie ręcznie (git; `core-en` w repozytorium rdzenia) albo porzuć edycję i uruchom `link` |
| `the layer set of the composite record cannot be rebuilt` | warstwy z wpisu nie ma w configu albo na dysku, nie wolno jej dołączyć, albo `--layer` | przywróć warstwy (bez `--layer`) i powtórz |
| `the composite links to … outside the layer set of its record` | kompozyt powstał z większej liczby warstw, niż ma zestaw | jak wyżej |
| `no composite record for <skill>` | dowiązany kompozyt bez wpisu w rejestrze | skopiuj zmianę do warstwy ręcznie, usuń plik, uruchom `link` |
| `the text before SKILLSYNC:BASE-END is the preamble of the layers …` | plik wygenerowano z innego zestawu niż jego bieżący | odłóż edycję, uruchom `link`, nanieś ją ponownie |
| `tracked in git, and the version in git is not …` albo `git cannot tell …` | tryb kopii: plik roli albo skilla śledzony w gicie ma w indeksie inną treść niż kopia z `link` (np. po `git pull`), albo git nie umie tego powiedzieć | przenieś zmianę do warstwy ręcznie; gdy ma wrócić wersja z warstwy, usuń plik roli albo **cały katalog skilla** i uruchom `link` (sam `link` zmienionej kopii nie nadpisuje) |

`link` w tych sytuacjach tylko ostrzega (`not adopted (…)`) i mówi, gdzie została edycja (`the edit stays in <ścieżka>`). Dwie różne edycje tego samego pliku
warstwy w jednym `link`: zapisana zostaje pierwsza, druga dostaje ostrzeżenie `was also changed differently in another copy`. Gdy rejestru kompozytów nie da się
odczytać, `link` ostrzega i niczego w rejestrach ani w cache nie usuwa.
