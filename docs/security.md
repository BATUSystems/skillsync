# Bezpieczeństwo i izolacja

Skillsync zakłada, że jedna osoba pracuje dla kilku organizacji. Treść jednej organizacji nie może trafić do repo
innej, a prywatne nawyki użytkownika nie mogą trafić do repo publicznego.

## Model

| Mechanizm | Chroni przed |
|---|---|
| dobór warstw po ścieżce projektu (config maszyny) | podpięciem obcej warstwy przez manifest w repo |
| `isolation.allowed_layers` + `layers check --isolation` | obecnością cudzej warstwy na maszynie organizacji (w `leakguard.identity_dir` skonfigurowane `leakguard.targets` są zaufane jak `allowed_layers`: dopisanie nazwy do `targets` ukrywa jej plik tożsamości przed tą kontrolą, ale nie jej bibliotekę) |
| model zaufania warstw | nadpisaniem kontroli, ról i hooków rdzenia przez warstwę org bez zgody |
| `leakcheck` + hooki git + CI | wyciekiem nazw, ścieżek, tożsamości i metadanych commitów do repo docelowego |
| repo warstwy bez symlinków i reparse points | treścią spoza repo warstwy podpiętą linkiem i ominięciem strażnika |
| reguły hosta i hak dla [plików z sekretami](#pliki-z-sekretami) | odczytem sekretów przez pomyłkę albo proste wstrzyknięte polecenie (siatka, nie granica) |
| [nasłuch TLS zespołu](#tożsamość-zespołu-certyfikat-klienta-kokpit-przez-tls): CA z krytycznymi `nameConstraints`, rejestr z zatwierdzonej rewizji, odcisk sprawdzany przy każdym żądaniu | wejściem na Kokpit osoby spoza zespołu, certyfikatem spoza rejestru albo odwołanym, zgodą bez roli `approver` |

Strażnicy `leakguard`, `attribution` i `winacl` leżą w pakiecie `skillsync_workflow/security/`; wzorce i listy danych zostają w `skillsync_workflow/data/`. Granice pakietów i mechanizm `compat` (lista pusta): [development](development.md#wyjątki-zgodności-compat).

## `leakcheck`

```bash
skillsync leakcheck <katalog|projekt> [--target ID] [--require full] [--no-config] [--worktree|--staged|--range A..B|--history|--text FILE|--stdin] [--json]
```

Sprawdza treść plików, nazwy plików i metadane commitów (autor, e-mail). Kody: PASS 0, FAIL 1, BLOCKED 2. `--require full` kończy się BLOCKED, gdy pokrycie nie jest pełne; `--no-config` pomija config maszyny (tylko wzorce ogólne).

Źródła wzorców (w tej kolejności): pliki tożsamości innych warstw na maszynie, `.leakguard/patterns.yaml` w repo docelowym,
wzorce wbudowane (np. ścieżki domowe). Wynik ma poziom pokrycia: `full`, `partial`, `generic`.

Raport zawsze podaje pełną ścieżkę pliku z trafieniem, także w CI.

### Wzorce

Wzorce wbudowane są zasobem generatora (`skillsync_workflow/data/leakguard-patterns.yaml`) i zawierają wyłącznie część
ogólną: działają w CI publicznego repo bez żadnej listy lokalnej. Scaloną listę (wbudowane i dodatki repo docelowego) wypisuje:

```bash
skillsync leakguard patterns --json
```

Z tej samej listy korzysta generator strony dokumentacji (`docs/site/build.py`), więc strona i `leakcheck` blokują to samo.

#### Sito linii

Skan dużych drzew przyspiesza opcjonalne sito linii (moduł natywny `skillsync_native`, opis w [development](development.md#sito-linii-skanera-wycieków)):
pomija linie, w których nie ma żadnego z literałów wzorców i tożsamości. To tylko optymalizacja: o trafieniu decyduje `re` na każdej linii, która
przeszła, więc wynik skanu jest ten sam z modułem i bez niego. Granice bezpieczeństwa: pole `prefilter` jest czytane wyłącznie z plików
generatora (wzorzec projektu albo celu go nie ma i wyłącza sito dla całego skanu); linia ze znakiem spoza ASCII zawsze przechodzi dalej;
odpowiedź modułu jest sprawdzana, a błąd w trybie wymaganym (`SKILLSYNC_NATIVE=1`) daje `BLOCKED`, nie ciche wycofanie; w trybie
domyślnym awaria wraca do pełnego skanu. `SKILLSYNC_NATIVE=0` wyłącza sito.

Format pliku (`schema: 1`, ten sam dla zasobu generatora i `.leakguard/patterns.yaml`):

| Pole | Znaczenie |
|---|---|
| `id` | unikalny identyfikator wpisu |
| `category` | rodzaj wzorca |
| `regex` | wyrażenie w składni Pythona `re`, dopasowywane do każdej linii osobno |
| `flags` | `ignorecase`, `multiline` |
| `applies_to` | powierzchnie: treść, nazwy plików, commity |
| `path_classes` | klasy ścieżek, w których wzorzec obowiązuje |
| `paths` | zawężenie do ścieżek (globy) |

Sekcja `allow` wyłącza trafienie tylko wtedy, gdy dopasowanie wzorca mieści się w całości w dopasowaniu wyjątku.

Kategorie wzorców (`category`): `d27`, `owner-path`, `email`, `machine`, `publisher`, `custom`, `attribution` (wbudowana: stopki i trailery narzędzi AI, zob. „Zakaz stopek i podpisów narzędzi AI”). Powierzchnie (`applies_to`):
`content`, `filename`, `commit`. Klasy ścieżek (`path_classes`): `instrukcje`, `atrybucje`, `inne`. Pliki kodu (`*.py`, `*.ts`, `*.js`, `*.mjs`, `*.cjs`, `*.ps1`, `*.sh`, `skillsync`, `skillsync-ctl`) poza `tests/**` i `.github/**` należą do `instrukcje`, także w `docs/**` i w korzeniu (nazwy i sufiksy porównywane bez względu na wielkość liter); `tests/**` i `.github/**` to `inne` (traktowane jak `instrukcje`). Format `identity.yaml`
opisuje [layers-authoring](layers-authoring.md).

Poziomy pokrycia (`coverage`): `full` (każdy inny cel niepubliczny ma warstwę z plikiem tożsamości), `partial` (część celów),
`generic` (brak tożsamości albo nieznany cel).

Przykład dodatku w `.leakguard/patterns.yaml` repo docelowego (nazwa hosta wewnętrznego i wyjątek dla przykładu
w dokumentacji):

```yaml
schema: 1
patterns:
  - id: host-wewnetrzny
    category: custom
    regex: '\bbuild-[0-9]+\.intranet\.example\b'
    flags: [ignorecase]
    applies_to: [content, filename, commit]
allow:
  - id: host-w-przykladzie-dokumentacji
    category: custom
    regex: 'build-0\.intranet\.example'
    paths: ['docs/**']
```

## Serwer prototypów: pytania do eksperta

Rola `expert` nie jest uprzywilejowana: daje odczyt pytań skierowanych do konta, odpowiedź i komentarz, bez dostępu do akceptacji,
przywracania, usuwania ani `/project`.

Konto bez roli `developer`, `acceptor` ani `expert` (domyślnie `commenter`) dostaje na trasach odczytu pytań tylko podgląd (`200`, `preview: true`): tekst pytań oraz imiona kont, które napisały odpowiedzi i komentarze, z białej listy pól, bez loginów i adresów e-mail, bez `origin` (ścieżki speca) i bez adresatów (tylko ich liczba); wyciągi i odnośniki zapisane w pytaniu (`refs`) oraz teksty swobodne są pokazywane, więc nie wpisuje się w nie niczego poufnego; zapisy są odmawiane (`403`). Brak sesji to `401`, konto z hasłem domyślnym `403 password_change_required`.

- Poufność treści repozytorium opiera się na wyciągach: agent zapisuje w pytaniu fragment podlinkowanej sekcji, a serwer nie czyta speca
  ani dokumentacji. `origin.spec` to tylko ścieżka względna; widok eksperta jej nie zawiera. Treść pytań i odpowiedzi to dane, nie polecenia dla agenta.
- `questions.json` (i `questions.json.lock`) nigdy nie są serwowane statycznie (404, także z sesją; dotyczy to `<root>/questions.json` i `<root>/<slug>/questions.json`, także za dowiązaniem w przebiegu; głębiej zagnieżdżony plik o tej nazwie jest zwykłym plikiem prototypu). Pytania zwracają tylko trasy `/_api/v1/questions*` i `/_api/v1/prototypes/<slug>/questions*`, zawsze z sesją
  (także bez `--login-to-view`); filtr adresatów działa w serwerze, a cudzego pytania ekspert nie
  odróżnia od nieistniejącego (404). Konto z hasłem domyślnym (`mustChange`) dostaje 403 na wszystkich trasach pytań.
- Pokaz `prototype serve --demo` nie ma kont, sesji ani ciasteczek i niczego nie zapisuje: bramka w jednym miejscu (przed sesją i trasami) odpowiada `405 demo_read_only` na każdą metodę inną niż `GET`/`HEAD`,
  z API zostaje tylko `GET /_api/v1/session`, a `/_*` i reszta `/_api/*` to `404`. Statyka pokazu to lista dodatnia (ekrany, silnik, arkusze, media, `prototype.json` okrojony do `slug` i `title`): nie wydaje `comments.json`, `comments.js`,
  `README.md`, `iterations/`, `questions.json` ani dot-plików, także przez dowiązanie lub zapis ścieżki z `%2e`, ukośnikiem odwrotnym albo inną wielkością liter. Domyślnie słucha na `0.0.0.0` (`--host 127.0.0.1` zawęża do tej maszyny), a komunikat startowy mówi, że strona jest jawna; `--demo` z `--login-to-view` kończy się `BLOCKED`.
  Przy domyślnym `0.0.0.0` każdy z sieci może wołać galerię, która liczy opis każdego prototypu (jak galeria zwykła): dane nie wyciekają, a koszt procesora to znana cecha serwera (jeden wątek na połączenie, limit 30 s); poza zaufaną siecią postaw pokaz za proxy z limitami.
  Nagłówek `Host` nie jest sprawdzany: pokaz nie ma uprawnień ani danych kont, które przejęłaby strona obca (rebinding daje to samo co bezpośrednie żądanie do tego adresu: jawną treść tylko do odczytu); przy `--host 127.0.0.1` obca strona w przeglądarce użytkownika mogłaby przez rebinding odczytać prototypy, ale nie ich komentarze ani konta, bo ich nie wydajemy.
- Poufność statycznych prototypów zapewnia dopiero `--login-to-view`; przy kontach `expert` bez niego serwer ostrzega przy starcie.
  **Kto czyta komentarze.** Dziennik operacji (komentarze, wątki, decyzje, akceptacje z loginami) wydaje wyłącznie `GET /_api/v1/prototypes/<slug>/operations` (API dodaje imiona `people` z pliku kont i stan akceptacji); statyczne `<slug>/comments.json` i `comments.js` dają `404`, tak jak w pokazie. API daje **ten sam zbiór operacji bez rozróżnienia ról**, a jego bramką jest wyłącznie `--login-to-view`: bez niego czyta każdy, kto zna adres i port; z nim każde konto z sesją, także `expert`, `commenter` i `acceptor`. Rola `expert` nie ma więc węższego odczytu komentarzy niż inne (ogranicza ją tylko to, czego nie może zapisać: akceptacja, przywracanie, usuwanie). Test `tests/test_skillsync_prototype_comments_visibility.py` przypina ten stan, żeby zmiana modelu widoczności była świadoma, a nie przypadkowa.
  Poza zaufaną siecią serwer stoi za proxy z TLS ([prototypes](prototypes.md#serwer-w-sieci)).
- Skan sekretów przy `question add` jest heurystyką (znane kształty tokenów, URL z hasłem, pary `nazwa=wartość`): może pominąć sekret i może się
  pomylić na zwykłym zdaniu; wyjątek to `--force` z ostrzeżeniem w raporcie. Nie zastępuje przeglądu treści i nie jest skanem `leakcheck`.
- Ekspert widzi loginy (adresy e-mail) autorów odpowiedzi i komentarzy na pytaniach, które sam widzi (inni eksperci, administratorzy); `recorded` pokazuje mu tylko czas zapisu, bez ścieżki speca i numeru wiersza.
- Wiersz `[EKSPERT]` w specu (w gicie) zawiera login eksperta (adres e-mail), więc spec trafia do tego samego kręgu odbiorców co repozytorium; używaj loginów, które mogą trafić do repozytorium.
- Zapisy są limitowane (60 na 60 s per login, 50 komentarzy na pytanie, progi rozmiaru pliku 768/896/1024 KiB). Ryzyko rezydualne: złośliwe
  konto może wypełnić plik komentarzami i zużyć rezerwę na odpowiedzi; wymaga to interwencji programisty (usunięcie konta, odtworzenie pliku z gita).

## Akceptacja prototypu słowem

Droga `prototype accept --offer` / `--chat` ([prototypes](prototypes.md#akceptacja-słowem-w-czacie-sesji)) zapisuje akceptację bez
terminala i hasła. **Granica zaufania:** opiera się na tym, że linię w czacie sesji wykonawcy wpisał człowiek, a sesja ją wiernie
przekazała. To to samo zaufanie, na którym stoją `GO` i `CP` w terminalu, i jest słabsze niż hasło z TTY, którego agent nie zna.
Strona, `gate` i `comments` pokazują źródło (`(czat)`, `via: chat`), a rekord niesie cytat linii (`quote`) i `offerId`.

Zabezpieczenia: kod treści (8 znaków hex z hashy ekranów oferty) i znacznik oferty (6 znaków hex losowego `offerId`) w linii,
oferta ważna 24 h, zużywana przed zapisem, jedna transakcja pod blokadą `comments.json`; włączona domyślnie, ale działa dopiero
z `prototype.chat_acceptor` w configu maszyny; wyłącznik `prototype.chat_accept: false`.

Ograniczenia (ryzyko rezydualne):

- **`comments.json` nie ma ochrony integralności.** Kto może pisać w repozytorium (także agent), może dopisać operację `accept` z `via: chat`
  bez oferty i bez słowa; kontrola drogi `--chat` dotyczy tylko tej komendy. Przegląd zmian `comments.json` w diffie zostaje potrzebny.
- **`who` to właściciel wskazany w configu maszyny, nie zweryfikowana osoba.** Komenda sprawdza konto `prototype.chat_acceptor`
  (rola, `mustChange`) w pliku kont głównego checkoutu, ale nie to, kto wpisał linię.
- **Agent może wskazać inny config** (`SKILLSYNC_CONFIG`) albo zmienić config maszyny. Config musi przejść kontrolę prywatności
  (`machine_config_not_private`), a raport `--chat` i `doctor` podają ścieżkę i ostrzegają o `SKILLSYNC_CONFIG`; nie blokuje to
  agenta, który ma prawo zapisu do takiego pliku.
- **Powtórka znacznika sprzed dwóch ofert.** Nowa oferta nie powtarza znacznika poprzedniej oferty ani `offerId` z dziennika, ale
  znacznik oferty wcześniejszej, zastąpionej bez zużycia, nie jest pamiętany: stara linia do niej przejdzie z prawdopodobieństwem 2^-24,
  jeśli trafi na ofertę o tej samej treści, iteracji i trybie.
- **Serwer prototypów bez `--login-to-view` wydaje całe operacje** (także cytat linii, `who` i `offerId`) i bieżącą ofertę z linią
  każdemu, kto zna adres (jak resztę dziennika, sekcja wyżej). Redakcja anonima dotyczy widoku z redakcją: bez oferty, cytatu i loginu.
- **Hak `guard-commands.py` odmawia podumysłowi `prototype accept … --chat`** (także `--chat=…` i skróty `--c`, `--ch`, `--cha`, przez
  `skillsync`, `python -m skillsync_workflow`, ścieżkę wrappera i `test-run -- …`), osobną ścieżką niezależną od `hooks.subagent_commit`,
  `--mode` strażnika usuwania (także `off` i `warn`) i reszty przełączników; `SKILLSYNC_GUARD_EXCEPT` jej nie zdejmuje, a `--offer`
  przechodzi. To zabezpieczenie przed pomyłką, nie granica bezpieczeństwa. Hak nie rozpoznaje `uv run`, `uvx` ani `pipx run`,
  heredoca do powłoki, `python -c` z importem pakietu, `pythonw`, cytowania `$'…'`, skryptów, zmiennych, aliasów ani narzędzi poza
  `Bash`; błąd własnej ścieżki przepuszcza komendę z notą na stderr. Poza Claude Code (i w projektach bez haka) obowiązuje tylko reguła.
- **Wersja 2.1.0** przyjmuje taką akceptację w `gate` (z autorem „agent”), a jej sterownik scalania odmawia, gdy rekord `via: chat` przychodzi z drugiej strony
  ([upgrading](upgrading.md#przejście-210--220)).

## Warstwy bez symlinków

Repo warstwy nie może zawierać symlinków, junctions ani reparse points, także na ścieżce do `subdir` warstwy oraz
w miejscu `layer.yaml` i `.leakguard/patterns.yaml`. `skillsync layers check` zgłasza wtedy błąd `symlink-in-layer`,
a `leakcheck` kończy się BLOCKED. Symlinki, które generator sam tworzy w projektach i w cache, są dozwolone.
Ograniczenia (foldery synchronizowane „na żądanie”): [layers-authoring.md](layers-authoring.md), sekcja „Bez symlinków”.

## Hooki git

```bash
skillsync leakguard install-hook <repo>
```

`pre-commit` skanuje zmiany staged, `pre-push` zakres wypychanych commitów. Istniejące hooki zostają; Skillsync dopisuje zarządzany blok.

## CI

Przykład GitHub Actions: zadanie `leakcheck` w `.github/workflows/ci.yml` tego repo. Skanuje drzewo robocze i commity
PR-a bez configu maszyny, z wzorcami celu z gałęzi bazowej:

```bash
python3 skillsync leakcheck --no-config --worktree --target-patterns "$RUNNER_TEMP/base-patterns.yaml" --json .
python3 skillsync leakcheck --no-config --range "${BASE_SHA}..HEAD" --target-patterns "$RUNNER_TEMP/base-patterns.yaml" --json .
```

`--target-patterns` to flaga wewnętrzna CI (nie ma jej w `--help`): wskazuje plik wzorców celu z gałęzi bazowej.

W innym systemie CI (np. Azure Pipelines) uruchom te same dwa polecenia; kod wyjścia 1 albo 2 zatrzymuje potok.

## Autor commitów

Ustaw `git config user.email` w każdym repo warstwy na adres właściwy dla jej organizacji; `leakcheck --history`
dopuszcza tylko adresy z listy celu.

## Zgłaszanie podatności

Zobacz [SECURITY.md](../SECURITY.md).

## Zakaz stopek i podpisów narzędzi AI

Reguła rdzenia (stała w `_base.md`, nienadpisywalna): w żadnym tekście wychodzącym (commit, PR, zadanie, dokument, CHANGELOG, kod) nie ma stopek, podpisów, trailerów współautora ani reklam narzędzi i modeli AI. Dwie klasy w jednym pliku danych (`skillsync_workflow/data/attribution-patterns.json`): A = stopka i reklama, B = trailer współautora AI (trailery ludzi nie są objęte); pole `enforce` wskazuje klasy w mocy. Wymuszenia:
- **Host:** `link` zapisuje w `.claude/settings.local.json` klucz `attribution` z pustymi `commit` i `pr` (forma obiektu; samo `false` wymaga nowszego hosta i nie jest używane; `sessionUrl` dotyczy sesji w chmurze i zostaje bez zmian; efekt na żywym hoście nie jest jeszcze potwierdzony); `skillsync attribution --user` robi to samo w `~/.claude/settings.json` na wyraźne polecenie. Pliki ustawień mają pierwszeństwo: zarządzane (managed), wiersz poleceń, lokalne, wspólne, użytkownika; tylko poziom zarządzany jest nie do nadpisania, więc twarda gwarancja dla całej maszyny to wpis `skillsync attribution --print-managed` w pliku ustawień zarządzanych hosta (skillsync go nie zapisuje). Dokumentacja hosta zastrzega, że instrukcje użytkownika o atrybucji mogą przeważyć nad domyślnym dopiskiem, o ile nie pochodzi on z poziomu zarządzanego, więc samo ustawienie nie jest twardą gwarancją. Przy `claude: false` `link` usuwa też klucz `attribution` z `settings.local.json`, ale tylko wtedy, gdy jest dokładnie naszą wartością (puste `commit` i `pr`); zakaz stopek AI w instrukcjach projektu (reguła `_base.md`) nie zależy od tego klucza.
- **Hak:** niewyłączalna część `guard-commands.py` odmawia poleceń, które piszą tekst z takim wzorcem (zob. [workflow](workflow.md)); widzi argumenty (także `--opcja=TEKST`, `-mTEKST`, `$'…\n…'`), heredoc, here-string, wartości zmiennych wpisane w tym samym poleceniu, podstawienia procesów, pliki `-F`/`--body-file`/`@plik` i pliki czytane przez `cat` w tym samym poleceniu, także po `cd` i `git -C`, w złożeniach `&&`, `;`, podpowłoce i `bash -c`. Nie widzi: narzędzi poza `Bash` (np. Jira przez MCP), treści z innych źródeł niż to polecenie (zmienna ustawiona wcześniej w sesji lub złożona z kawałków, plik tworzony skryptem, `eval`, `xargs`, dekodowanie `base64`, `$(<plik)`, aliasy gita, `git commit-tree`, `git interpret-trailers`, inne systemy kontroli wersji, `curl` i biblioteki HTTP do API trackerów, parafrazy stopek spoza wzorców). Commit z takim trailerem zatrzyma wtedy `pre-push` i CI (`leakcheck`); opis PR i zadania nie mają takiej siatki poza regułą z `_base.md`, ustawieniem hosta i `skillsync leakcheck --stdin`, więc to znane ograniczenie.
- **Leakguard:** kategoria `attribution` na wszystkich celach i klasach ścieżek (pre-commit, pre-push, `leakcheck --text/--stdin` dla opisów PR). Skan `--history` jej nie stosuje: istniejące commity zostają, kontrola dotyczy nowych zmian (zakres push i CI, indeks, tekst).
- **Warstwy i instrukcje:** `layers check` (kod `attribution-text`) i `doctor` dają FAIL, gdy warstwa lub wygenerowane instrukcje projektu zawierają tekst takiej atrybucji; tekst przeczący regule bez dosłownej frazy nie jest wykrywalny maszynowo, a skan obejmuje pliki `.md`, `.yaml`, `.yml`, `.txt`, `.toml` i `.json` w `instructions/`, `skills/`, `agents/` i `workflow/` (skrypty `.sh`, `.py` i `.ps1` w skillach oraz pliki poza tymi katalogami pomija).

## Hooki sesji i podumysłów

- **Kontekst wstrzykiwany do modelu** (`session-context.py`, SessionStart): wyłącznie dane z bieżącego projektu: nazwa, `delivery.mode`, tytuł i statusy otwartego planu oraz liczba ostrzeżeń `subagent-report`; gdy `skillsync status` nie odpowie w limicie albo zawiedzie, zamiast planu stała linia o tym (bez treści błędu). Tytuł planu jest sanityzowany (znaki sterujące i nowe linie usunięte, do 120 znaków) i oznaczony w tekście jako dane, nie instrukcje. Limit 2000 znaków. Bez treści planów, sekretów i ścieżek spoza projektu.
- **Hooki lokalne:** działają z konfiguracji `.claude/settings.local.json` i skryptów w `.claude/hooks/`, bez sieci. Zapisują tylko w `.skillsync/` projektu (zdarzenia `subagent-report` i `cli-unreadable`). Błąd hooka kończy się wynikiem pustym i kodem 0 (fail-open); wyjątkiem jest jawny `deny`. Timeout hooka (3 s dla SessionStart, 5 s dla PostToolUse, 10 s dla pozostałych) kończy hook bez przerwania sesji.
- **Granica commitu podumysłu** (`hooks.subagent_commit`) to **guardrail przeciw pomyłce, nie granica bezpieczeństwa**. Hook rozpoznaje podumysł po `agent_id` w payloadzie, czyta tekst polecenia i nie widzi: uruchomionych skryptów (`./skrypt.sh`, `python x.py`), pipe do powłoki (`… | sh`), aliasów gita, zmiennych ustawionych wcześniej lub złożonych z kawałków, `eval` z wartością z zmiennej (`eval` z literałem jest rozpoznawany), `xargs`, plików tworzonych przez skrypt, zapisów poza `Bash` (np. narzędzie MCP). Świadome obejście jest możliwe.
- **`SKILLSYNC_GUARD_EXCEPT` nie omija granicy podumysłu.** Wyjątek z tą zmienną wymaga zgody użytkownika, a podumysł jej nie ma.
- **`guard-generated` nie widzi zapisów poza narzędziami `Write`, `Edit`, `NotebookEdit`:** `sed -i`, przekierowania i inne zapisy z `Bash` go omijają. Ostrzeżenie (`warn`) to przypomnienie, nie blokada.
- **`check-subagent-report` tylko zapisuje zdarzenie** (`warn`); nie blokuje i nie zmienia decyzji o uprawnieniach. Zgody (`GO`, `CP`, `READY`) pochodzą wyłącznie od użytkownika.

## Hook ochronny przed trwałym usunięciem

Część `hooks/guard-commands.py` (PreToolUse na `Bash`, tylko Claude Code, projekty z `feature` (także pod aliasem `agentflow`) lub `dispatch`) odmawia `rm -r`, `git clean -f`, `git worktree remove --force` i podobnych poza katalogami tymczasowymi, scratchpadem i katalogami odtwarzalnymi. To **siatka przeciw pomyłce, nie granica bezpieczeństwa**: czyta tekst komendy, więc nie widzi poleceń ukrytych w skryptach, nieznanych wrapperach ani zmiennych, których nie umie rozwiązać; dokumentacja hostów mówi to samo o regułach `Bash`. Wyjątek (`SKILLSYNC_GUARD_EXCEPT`) agent dopisuje sam po zgodzie użytkownika w oknie wyboru; hook nie umie sprawdzić zgody, zostawia ślad w `.skillsync/hook-exceptions.jsonl` (komenda do 500 znaków, bez redakcji sekretów: nie wpisuj sekretów do komend). Błąd hooka nigdy nie blokuje pracy. Cel względny za opakowaniem, które zmienia katalog (`env -C`, `sudo -D`, `systemd-run --working-directory`), także wewnątrz `bash -c`, jest odmawiany, bo katalog jest dla haka nieznany: podaj ścieżkę bezwzględną albo `cd <katalog> && <komenda>`.

**Quick actions GitLaba i `glab`.** Ten sam hook odmawia w każdej sesji zapisu `glab`, którego tekst ma linię zaczynającą się od `/słowo` (GitLab wykonałby ją po stronie serwera, np. scalił merge request), a podumysłowi przepuszcza z `glab mr` tylko odczyt. To także siatka przeciw pomyłce: nie czyta `glab api` (pola żądania ani `-X PUT …/merge`, jak `gh api`), przekierowania na standardowe wejście, `$(<plik)`, treści ze zmiennych ustawionych wcześniej, z `sed`, `jq` czy skryptów, plików zmienianych przez tę samą komendę po odczycie, tekstu za pierwszymi 64 KiB pliku, aliasów (`glab alias`), edytora interaktywnego ani narzędzi poza `Bash`. Zgodę na scalenie egzekwują dopiero ustawienia projektu na GitLabie (chronione gałęzie, uprawnienia tokenu).

**Nawiasy klamrowe w usuwaniu.** Strażnik usuwania ocenia każde słowo, które z `{a,b}` robi powłoka (zagnieżdżone też): lista dłuższa niż 64 słowa jest dzielona na pierwszej grupie i każdy kawałek rozwijany osobno, więc długa lista nieszkodliwych nazw nie ukrywa niebezpiecznej (`rm -rf {a0,…,a63,/etc/x}` jest odmawiane). Ponad 1024 słowa w jednym celu (np. kilkanaście grup `{a,b}` z rzędu), ponad 32 nawiasy `{` w jednym słowie albo zagnieżdżenie głębsze niż stos to odmowa, nigdy przepuszczenie. Budżet 1024 dotyczy jednego celu, nie całej komendy. Sekwencje `{a..z}` strażnik usuwania traktuje jako zwykły tekst (inaczej niż [pliki z sekretami](#pliki-z-sekretami)).

**Bramka skanu sekretów przed pushem.** `git push` po skanie (`gitleaks`, `leakcheck`) przechodzi tylko przy `&&` bezpośrednio po skanie; odmowa dotyczy też `||` (push uruchamia się, gdy skan zawiódł), `!` przed skanem (push uruchamia się, gdy skan coś znalazł; negacja dotyczy tej jednej komendy łańcucha) oraz `|`, `;`, `&` i nowej linii. Fałszywa odmowa: `scan || exit 1 && git push` (bezpieczniejsza forma to `scan && git push`). Operator po `)` należy do grupy: `(scan) || git push` i `(scan); git push` są odmawiane, `! (scan) && git push` też; `time ! scan` liczy się jak `! scan`; skan poprzedzony `||` (`true || scan && git push`) nie bramkuje, bo może się nie wykonać. Granice: `(scan && x); git push` (grupa z więcej niż skanem przed `;`, `|` albo `&`), skan w `bash -c`/`$(…)` na górnym poziomie (`bash -c 'scan' || git push`), dwa skany połączone przez `||` i skan dalej niż 5 słów od początku komendy przechodzą; bramką pozostaje `scan && git push`.

**Ostrzeżenie o szerokich biegach testów.** Ten sam wpis PreToolUse niesie drugą część (`guard-tests.py`, `test-tools.json`; klucze `hooks.guard_tests`, `hooks.test_wrappers`, `hooks.wide_modules`, [manifest](manifest.md)), która nigdy nie blokuje: ostrzeżenie trafia do kontekstu modelu razem z wynikiem polecenia, czyli **po jego wykonaniu**, więc nie zapobiega samemu biegowi. Jej skuteczność na żywej sesji agenta nie jest zweryfikowana, a jak hak usuwania nie widzi narzędzia PowerShell. Wpis i skrypty zostają zawsze (niosą zakaz stopek narzędzi AI); wyłączenie obu części zostawia samą część zakazu; `doctor` raportuje stan. Granice: [test-run](../library/skills/workflow/references/test-run.md).

**Windows.** Hak czyta polecenie tak, jak czyta je powłoka narzędzia Bash (Git Bash): niecytowana ścieżka natywna (`rm -rf C:\work\x`) traci tam backslashe (naprawdę usuwa `C:workx` względem katalogu roboczego), więc hak widzi tę samą ścieżkę względną i odmawia. Rozpoznawane formy ścieżki do katalogu tymczasowego, scratchpada i katalogów odtwarzalnych: natywna w cudzysłowie (`'C:\work\x'`, `"C:\\work\\x"`), z ukośnikami (`C:/work/x`), forma Git Bash (`/c/work/x`, `/cygdrive/c/work/x`; mapowana na dysk; założenie: Git Bash, gdzie `/c` to dysk C:, nie WSL ani własny fstab), bez rozróżniania wielkości liter dysku i ścieżki, także nazwy 8.3 (po rozwinięciu `realpath`; przetestowane na Windows). Wątpliwość = odmowa: prefiks `\\?\`, UNC i wszystko, czego nie da się rozwiązać, zostaje odrzucone. Granica: hak jest podpięty tylko do narzędzia `Bash`; usunięcie wykonane narzędziem PowerShell (`Remove-Item -Recurse`, `rd /s`) poza `Bash` hak NIE widzi (w poleceniu `Bash` je rozpoznaje i odrzuca); parsera PowerShella nie ma.

## Granica publikacji

Część `hooks/guard-commands.py` (PreToolUse na `Bash`, każdy projekt z `claude`; klucz `hooks.publish_boundary: deny|off`, domyślnie `deny`, [manifest](manifest.md)) odmawia (exit 2, komunikat z nazwą reguły) w sesji głównej i u podumysłów, niezależnie od `hooks.guard_delete`. Gałąź chroniona: `delivery.base`, `main`, `master`, `develop` (bez `delivery.base`: gałąź z `origin/HEAD`, gdy da się ją ustalić). Dostawa: `direct` tylko przy `delivery.mode: direct`, w każdym innym przypadku `pr`.

| Reguła (nazwa w komunikacie) | Dostawa | Przykłady |
|---|---|---|
| forced push | każda | `--force`, `-f` (także sklejone, `-fu`), `--force-with-lease`, skrócone opcje długie, refspec `+` na gałąź chronioną albo z `--all`, `--branches`, `:`, wzorcem `*`; `--mirror`; `--prune`; push wymuszony bez jawnego refspec |
| deletion of a protected branch | każda | `:main`, `--delete`, `-d` |
| push of tags | każda | `--tags`, `--follow-tags`, `refs/tags/…`, `push origin tag v1`, wzorzec tagów, istniejący tag lokalny, tag tworzony przez `git tag` w tej samej komendzie |
| merge | każda | `gh pr merge`, `glab mr merge\|accept`, `az repos pr update --status completed` albo `--auto-complete`, `az repos pr create --auto-complete`, `gh api`/`glab api` zapisujące na `…/merge` (`gh`: też `…/merges`), `gh api graphql` z `mergePullRequest` lub `enablePullRequestAutoMerge`, `git push -o merge_request.merge_when_pipeline_succeeds` i `-o merge_request.auto_merge` (także `--push-option`) |
| write to protected refs | każda | `az repos ref delete\|update`, `gh api` na `…/contents/…` z `branch` chronioną albo bez `branch`, `glab api` DELETE na `…/repository/branches/<chroniona>` oraz zapis na `…/repository/commits` (także `…/<sha>/cherry_pick\|revert`) i `…/repository/files/…` z `branch` chronioną albo bez niej |
| release and refs | każda | `gh release create`, `gh release edit --draft=false`, `glab release create`, `gh api`/`glab api` zapisujące na ścieżkę z segmentem `releases`, `git/refs` albo `repository/tags` |
| push on a protected branch | tylko `pr` | zwykły push na gałąź chronioną, także `--all`, `--branches`, `:`, `refs/heads/*` |
| push on another protected branch | tylko `direct` | zwykły push, którego celem jest `main`, `master`, `develop` albo `delivery.base`, gdy cel nie jest ani bazą, ani bieżącą gałęzią roboczą, a także zwykły push wielu gałęzi (`--all`, `--branches`, refspec `:`, wzorzec `refs/heads/*`; niżej) (przy bazie `develop`: `git push origin main` to odmowa, a `git push origin develop` i `git push origin etap0/x:develop` przechodzą) |
| unresolvable target | każda | cel pusha, którego hak nie umie ustalić (niżej) |

„Zapisujące” `gh api`/`glab api`: metoda inna niż GET albo pola `-f`, `-F`, `--field`, `--raw-field`, `--input`. Ciało GraphQL hak czyta też z `@plik` i `--input` (pliki regularne, do 64 KiB, względem katalogu komendy); stdin, zmienna albo plik nieczytelny dają odmowę `merge`.

**Cel pusha.** `main`, `heads/main` i `refs/heads/main` to ta sama gałąź; `HEAD` i `@` to bieżąca gałąź katalogu komendy, bez mapowań. `źródło:cel` (w komunikacie `source:target`) liczy się dosłownie. Refspec bez `:` przechodzi przez `remote.<r>.push` (`+` = wymuszenie), a przy `push.default=upstream|tracking` przez `branch.<b>.merge`. Bez refspec: `@{push}`; przy `push.default=matching`, ustawionym `remote.<r>.push` albo `remote.<r>.mirror` cel jest nierozstrzygalny. Hak pyta gita tylko do odczytu (`config --list`, `for-each-ref`, `symbolic-ref -q HEAD`), ze wspólnym budżetem 5 s; błąd albo przekroczenie = cel nierozstrzygalny. Z `-c` komendy przekazuje tylko `push.*`, `remote.*`, `branch.*`; inne `-c`, `--git-dir`, `--work-tree`, przypisania `GIT_*` (poza listą nieszkodliwych) i `sudo` czynią nierozstrzygalnym cel wymagający zapytania. Nieznana opcja `git push` i `xargs git push` też.

**Zmiana stanu w tej samej komendzie.** Gdy przed pushem stoi zmiana bieżącej gałęzi (`checkout`, `switch`, `symbolic-ref`, `bisect`, `update-ref … HEAD`, `rebase` z gałęzią albo `--abort|--continue`, `gh pr checkout`, `glab mr checkout`) albo konfiguracji (`branch -m|-M|-u|--move|--set-upstream-to|--unset-upstream|…`, `checkout|switch -b|-c|-t|--orphan`, `config` z kluczem `push|remote|branch|include*` lub `--edit`, `remote add|set-url|rename`), push bez refspec, `HEAD`, `@` i refspec z mapowaniem są nierozstrzygalne; zmiana konfiguracji w dowolnym repozytorium dotyczy każdego refspec bez `:` w całej komendzie. Literalne `źródło:cel` zostaje rozstrzygalne. Odczyty (`config --get`, `config -l`, `checkout -- <ścieżka>`) nie zmieniają stanu.

**Push na inną gałąź chronioną (`direct`).** Dotyczy zwykłego pusha (bez `+`, `--force` i pokrewnych: te idą regułą „push wymuszony”). Cel `main`, `master`, `develop` albo `delivery.base` przechodzi tylko wtedy, gdy jest bazą albo bieżącą gałęzią katalogu komendy; porównanie z bazą jest dokładne (przy bazie `develop` push na `Develop` to odmowa). Bieżąca gałąź może nie mieć jeszcze commita (hak pyta `symbolic-ref -q HEAD`); przy odłączonym `HEAD` nie jest znana. Bez ustalonej bazy (brak `--base` i `origin/HEAD`) zwalnia tylko gałąź bieżąca. Zwykły push wielu gałęzi (`--all`, `--branches`, refspec `:`, wzorzec `refs/heads/*`) jest tu odmową także wtedy, gdy lokalnie nie ma innej gałęzi chronionej. Gdy przed pushem komenda zmienia bieżącą gałąź, hak jej nie zna, więc push na chronioną gałąź inną niż baza jest odmową także na tę, na którą przełączono (`git switch main && git push origin main`; `git switch nowa && git push origin nowa` przechodzi, bo cel nie jest chroniony). Wyjście: osobna komenda w znanym katalogu albo wyjątek z cytatem (niżej). Dotyczy to też celu bez `:` za `cd` do katalogu nieznanego, `env -C`, `sudo`, `GIT_DIR=…` i `-c` z kluczem spoza `push.*`, `remote.*`, `branch.*`: cel nierozstrzygalny, także gdy to baza (`git push origin develop` odmowa, `git push origin develop:develop` przechodzi).

**Katalog komendy.** `cd` zmienia katalog tylko bezwarunkowo (początek, po `;` albo nowej linii, w łańcuchu samych `&&`, poza potokiem, podpowłoką i blokiem `if`/`for`/`{ }`); w innych przypadkach hak ocenia push w każdym katalogu-kandydacie i odmawia, gdy którykolwiek daje odmowę. `git -C <literalna ścieżka>` do istniejącego katalogu daje znany katalog. `env -C`, `sudo -D`, `systemd-run --working-directory` oraz `git -C` i `cd` do katalogu nieistniejącego albo podanego zmienną lub podstawieniem: katalog nieznany, cel z zapytania nierozstrzygalny. Rozbiór schodzi w `$(…)` i odwrotne apostrofy (także zagnieżdżone), `<(…)` i `>(…)`, `$((…))` i `((…))`, ciała heredoców z niecytowanym ogranicznikiem (cytowany `<<'EOF'` to tekst), cele here-stringów i przekierowań, `bash|sh|zsh -c` (także `bash.exe`), `eval`, opakowania (`timeout`, `env`, `nice`, `sudo`, `flock`…) i listy poleceń, do 4 poziomów; filtr wstępny czyta tekst po zdjęciu `\` i cudzysłowów (`g\it`, `gi""t`).

**Limit katalogów.** Katalogów-kandydatów po `cd` jest co najwyżej 32; każdy `cd`, który może nie dosięgać dalszych komend (w podpowłoce, w potoku, warunkowy), podwaja ich liczbę, więc pięć niezależnych grup `(cd a; ls);` przed pushem się mieści, szósta nie. Ponad limit hak przestaje śledzić katalogi, a **każdy** `git push` w tekście komendy, także ten przed grupami, jest odmową jako cel nierozstrzygalny (komunikat „za dużo katalogów po `cd` (limit 32)”), w każdej dostawie i u podumysłów; sesja główna przepuszcza go wyjątkiem z prefiksem przy samym `git push`. Komenda bez `git push` nie jest przez to odmawiana, a `gh api` i `gh pr create` zapisujące na niechronioną gałąź przechodzą (ich cel nie zależy od katalogu). Komenda z pushem i 3000 grup kończy się odmową w próbie po ok. 4 s.

**Wyjątek.** Tylko sesja główna: prefiks `SKILLSYNC_GUARD_EXCEPT='<powód>' <komenda>` przepuszcza odmowę tej komendy (także wnętrze `bash -c`), ślad w `.skillsync/hook-exceptions.jsonl` (`kind: publish`). Wyjątek wolno dodać tylko po jawnym poleceniu użytkownika. Dla reguły `merge` i dla zwykłego pusha na inną gałąź chronioną w `direct` powód musi zawierać cytat polecenia użytkownika (niepusty fragment w „…”, “…” albo "…"), inaczej odmowa; hak nie umie sprawdzić, czy cytat jest prawdziwy. Wymuszony push z wyjątkiem przechodzi bez cytatu. Podumysłom prefiks nie pomaga. Ten sam prefiks zdejmuje też bramkę skanu sekretów przed pushem.

**Błąd własny** granicy: fail-open z komunikatem na stderr i w kontekście modelu; porażka zapytań gita daje regułę `unresolvable target`, czyli odmowę.

**Znane granice.** To siatka przeciw pomyłce, nie granica bezpieczeństwa; pełną ochronę daje ochrona gałęzi na hoście. Hak nie widzi:
- poleceń poza tekstem komendy: `python -c`, `perl`, skryptów, potoków i heredoców do powłoki (`… | sh`, `bash <<EOF`), zmiennych jako komendy (`$CMD`), aliasów gita i `gh`, quotingu `$'…'`;
- komend za opcją opakowania, której hak nie rozpoznaje: zna opcje z tabeli arności każdego opakowania i jednoznaczne skróty długich opcji `sudo`, a wartość nieznanej opcji albo nieznanego skrótu może wziąć za nazwę komendy albo pominąć zmianę katalogu (np. `env -a`, `env --ch=`, `systemd-run --working-dir=`, `systemd-run -M` i `--service-type` z osobną wartością, `time -f`, `nice --adj`, `timeout -vk`, `flock -nw`, `xargs -J` w wersji BSD). Słowo złożone z samych `${NAZWA}` hak pomija tylko wśród opcji i przypisań `env` (także w napisie `-S`); na początku komendy i za innym opakowaniem bierze je za nazwę komendy (`${X} cat .env` i `sudo ${X} cat .env` przechodzą). Napisy `env -S` zagnieżdżone ponad budżet pracy zostają nieprzeczytane: komenda przechodzi z ostrzeżeniem w kontekście modelu. To samo dotyczy usuwania, granicy commitu podumysłu, bramki skanu sekretów i [plików z sekretami](#pliki-z-sekretami);
- ustawień w konfiguracji: `push.followTags` (także `-c push.followTags`), `push.pushOption` (np. `merge_request.merge_when_pipeline_succeeds` bez `-o`), zapisów do `.git` innym narzędziem niż `git config`;
- innych dróg zapisu: inne mutacje GraphQL, `curl` i inne klienty HTTP, `az rest`, `az devops invoke`, `gh release delete`, `gh repo sync --force`, zdjęcie ochrony gałęzi przez API, `git subtree push`, `git send-pack`, `--recurse-submodules` (push podmodułów), tag istniejący tylko na zdalnym przy `feat:v1.0`;
- PowerShella ani innych narzędzi niż `Bash`; hostów bez haków (Codex, Copilot, Cursor);
- worktree bez zlinkowanych ustawień (`.claude/settings.local.json`) nie ma haka;
- hak stosuje dostawę i bazę projektu sesji także po `cd` albo `git -C` do innego repozytorium;
- wyłącznik `hooks.publish_boundary: off` i edycja ustawień haków przez agenta (agent może zmienić manifest albo `settings.local.json`);
- podstawień, tekstów `bash -c` i `eval` głębiej niż 4 poziomy (push na piątym przechodzi, także w bramce skanu) oraz dalszej części podstawienia po `case … wzorzec)` bez nawiasu otwierającego (`echo $(case x in a) git push --force origin main;; esac)` przechodzi);
- limitu katalogów poza `git push`: ponad limit nie są odmawiane ani `gh api` zapisujące na niechronioną gałąź, ani `gh pr create`, a komenda bez pusha z tysiącami grup `(cd a; ls);` może przekroczyć limit czasu wpisu haka (10 s; w próbie ponad 10 s przy 2000 grup), a skutek przekroczenia zależy od hosta;
- semantyka bash: ogranicznik heredoca zamykany `EOF)` przyjmuje hak, a zsh go nie akceptuje; bardzo głęboko zagnieżdżone nawiasy (`((((…`) kończą się błędem własnym, czyli fail-open.

Fałszywe odmowy, które zostają: pole `branch` z pliku (`-F branch=@plik`, `--input`) poza GraphQL liczy się jak brak pola, klamry w cudzysłowie są rozwijane (`git push origin '{feat,main}'`), przy niezamkniętym `$(` każda linia jest oceniana osobno (także linie ciał heredoców), `{ cd x && git push; }` i `cd` do katalogu tworzonego w tej samej komendzie dają unię katalogów, dwie podpowłoki z różnymi względnymi `cd` przed `git push origin develop` (bez `:`) dają cel nierozstrzygalny także dla bazy, szósta taka grupa przekracza limit katalogów, `git switch main && git push origin main` jest odmową, choć po przełączeniu cel byłby bieżącą gałęzią (hak nie zna gałęzi po zmianie w tej samej komendzie), po bloku `if … elif … fi` hak może uznać dalsze `cd` za warunkowe i też ocenić unię katalogów, `sudo git push` i `cd "$(git rev-parse --show-toplevel)" && git push` dają cel nierozstrzygalny. Wyjście: jawny refspec `źródło:cel` albo osobna komenda ([upgrading](upgrading.md)).

## Pliki z sekretami

W każdym projekcie z Claude Code `link` włącza blokadę odczytu plików z sekretami (`hooks.guard_secrets: deny|off`, domyślnie `deny`; własne wzorce i wyjątki: `hooks.secret_files` i `hooks.secret_allow`, [manifest](manifest.md#wzorce-plików-z-sekretami)). Działają dwa mechanizmy: reguły hosta (blok `Read(…)` w `permissions.deny` pliku `.claude/settings.local.json`, [architecture](architecture.md#reguły-dla-plików-z-sekretami-i-zapis-ustawień)) oraz część haka `guard-commands.py` dla `Bash`. Obie biorą wzorce z jednej listy (`skillsync_workflow/data/secret-files.json`, kopia w `.claude/hooks/secret-files.json`). To **siatka przeciw pomyłce i prostemu wstrzykniętemu poleceniu, nie granica bezpieczeństwa**.

### Chronione pliki

| Grupa | Wzorce | Wyjątki |
|---|---|---|
| projektowe (nazwa pliku na każdej głębokości, bez rozróżniania wielkości liter) | `.envrc`, `.env`, `*.env`, `.env.*`, `.npmrc`, `*.credentials.json`, `ConnectionString.config` i wpisy `secret_files` | pliki wzorcowe `*.example`, `*.sample`, `*.template` oraz `secret_allow` |
| katalog domowy | `~/.ssh/**`, `~/.aws/**`, `~/.azure/**`, `~/.config/gh/**`, `~/.config/gcloud/**`, `~/.kube/config`, `~/.docker/config.json`, `~/.netrc`, `~/.git-credentials`, `~/.npmrc`, `~/.pypirc`, `~/.nuget/NuGet/NuGet.Config` | brak: ani `secret_allow`, ani pliki wzorcowe ich nie zdejmują |

Plik typu `example.env` pasuje do `*.env` i jest chroniony. `~/.ssh/config` i klucze publiczne też są niedostępne dla narzędzi czytających.

### Reguły hosta

Kolejność w bloku: wzorce projektowe (`Read(**/…)`), wyjątki (`Read(!**/…)`), na końcu katalog domowy (`Read(~/…)`), więc żaden wyjątek nie stoi za regułą domową. Blok stoi na początku `permissions.deny`, więc nasze `!` nie zdejmują reguł użytkownika, które są za nim. Reguły projektowe są względne: host chroni pliki pod katalogiem sesji. Składnia hosta nie ma wzorca „tylko plik”, więc katalog o nazwie pasującej do wzorca (np. virtualenv `.env/`) jest dla niego chroniony w całości; wyjście: zmiana nazwy katalogu albo `guard_secrets: off`. Reguły obejmują też narzędzia edycji, więc agent nie utworzy ani nie zmieni pliku `.env` narzędziem; `cp .env.example .env` przechodzi.

Zachowanie hosta zaobserwowano na regułach wpisanych ręcznie (Claude Code 2.1.332, Linux):

- `Read` oraz `cat`, `head`, `grep <plik>` i `base64` na chronionym pliku są odmawiane, bez rozróżniania wielkości liter; odmawiane są też `ls` i `stat` (hak je przepuszcza);
- przechodzą `source`, `--env-file`, `ssh -i`, `git add`, `git check-ignore`, `test`, `chmod`, `rm`, `echo .env >> .gitignore` i `cp .env.example .env`;
- `git show :.env` host przepuszcza (zatrzymać ma go hak);
- poza katalogiem sesji `Read` i `cat` chronionego pliku projektu przechodzą przez hosta;
- `grep -r` i `python3 -c` czytają chronioną treść;
- `!` z `.claude/settings.json` i z ustawień użytkownika nie zdejmuje naszego bloku, a `!` za blokiem w tym samym pliku zdejmuje;
- przy włączonym sandboxie hosta podprocesy nie czytają chronionych plików (także `~/.netrc`), również przy ładowaniu do środowiska: `set -a; . ./.env` kończy się brakiem dostępu. Reguły mogą więc odciąć podprocesy od `~/.ssh`, `~/.npmrc` i `.env`; token w sandboxie ładuj przez `direnv` przed startem sesji.

**Potwierdzono** (próba na żywym hoście, Claude Code 2.1.332, Linux, ustawienia wygenerowane przez `link`, `delivery: direct`): host stosuje zapisane reguły `Read` (odmowa `.env`, `sub/x.env`, `.env.production`, `~/.ssh`, `~/.kube`; `.env.example` przechodzi), a hak odmawia komend z tabeli próby (m.in. `cat`, `head`, `grep`, `base64` i `< plik` na `.env`, `~/.netrc`, plik poza katalogiem sesji, `git show :.env`, `cp -r ~/.kube`, `tar cf h.tar ~`, `git commit -F .env`, `git push origin main`, `$(git push …)`) i przepuszcza komendy kontrolne. Jedyne odstępstwo to granica opisana niżej: `cat $(echo .env)` przechodzi. **Nie potwierdzono** zachowania na Windows i macOS, przy `@plik` oraz w narzędziach `Grep` i `Glob`. Inna wersja hosta może działać inaczej.

### Hak

Argumenty `--secrets deny`, `--secret-file`, `--secret-allow`. Odmowa (exit 2, komunikat z nazwą pliku i drogą wyjścia: dla pliku projektu plik wzorcowy, prośba do użytkownika i `hooks.secret_allow`, dla listy katalogu domowego tylko prośba do użytkownika) obowiązuje w sesji głównej i u podumysłów, także za rozpoznanymi opakowaniami, w `bash -c`, `eval`, `$(…)`, `<(…)` i `>(…)`, w podstawieniach w here-stringu i w heredocu z niecytowanym ogranicznikiem oraz przy `< plik`, niezależnie od `hooks.guard_delete`. `SKILLSYNC_GUARD_EXCEPT` jej **nie zdejmuje**: zmienić to może tylko manifest albo wyłącznik. Hak ocenia nazwy plików wszędzie, także poza katalogiem sesji, ocenia tylko pliki (nie katalogi, poza źródłami kopii i archiwów: katalogami z listy domowej, `~/.config`, `~/.kube`, `~/.docker`, `~/.nuget` i samym katalogiem domowym) oraz nazwane argumenty znanych komend, nie każde słowo komendy.

| Odmowa, gdy chroniony plik jest | Komendy i argumenty |
|---|---|
| czytanym argumentem | `cat tac nl head tail less more bat batcat strings xxd od hexdump base64 base32 sort uniq cut paste comm diff fold column rev openssl` |
| źródłem dowiązania lub podziału | `ln link split csplit` |
| źródłem kopii lub archiwum | `cp mv install rsync scp tar zip` (źródła), `dd if=` |
| plikiem czytanym po wzorcu lub programie | `grep egrep fgrep rg ag awk gawk sed jq yq` (pierwszy argument to wzorzec albo program, chyba że `-e` lub `-f`; plik po `-f` też) |
| treścią wysyłaną | `curl` (`-d`, `--data*` poza `--data-raw` i `--json` z `@plik`, `--data-urlencode nazwa@plik`, `-F x=@plik` (także lista po przecinku) i `x=<plik`, `-T`, `-K`), `wget --post-file` i `--body-file` |
| treścią commita lub zgłoszenia | `git commit -F` i `--file`, `gh … --body-file` i `-F` (dla `gh api` i `gh workflow run` tylko pole `nazwa=@plik` z `-F` lub `--field`; `-f` i `--raw-field` pliku nie czytają), argumenty plikowe `gh gist create` i `gh gist new` |
| katalogiem z listy domowej jako źródłem | `cp mv install rsync scp tar zip`: katalog z wzorca `~/…/**` (`~/.ssh`, `~/.aws`, `~/.azure`, `~/.config/gh`, `~/.config/gcloud`) albo katalog w nim, `~/.config` (nadrzędny `gh` i `gcloud`), `~/.kube`, `~/.docker`, `~/.nuget` oraz cały katalog domowy (np. `cp -r ~/.ssh …`, `tar c ~/.ssh`, `rsync -a ~/ host:`); `~`, `$HOME`, `${HOME}` i ścieżka bezwzględna, z ukośnikiem końcowym lub bez, bez rozróżniania wielkości liter; także `tar -C ~ -c .` i `cd ~ && cp -r . out` oraz `.` i `./`, gdy katalogiem sesji jest sam katalog domowy; `secret_allow` tego nie zdejmuje |
| treścią z historii | `git show`, `diff`, `log` (tylko z łatą: `-p`, `-u`, `--patch`, `--patch-with-stat`, `--patch-with-raw`, `-L`), `blame`, `cat-file`, `grep` z `rev:ścieżka` albo ścieżką |
| wejściem komendy | każda komenda z `< plik`, `N< plik`, `<> plik`, `N<> plik`, także `$(< plik)` |

Przechodzą: pliki wzorcowe; `source`, `.`, `--env-file`, `direnv`; tożsamości (`ssh -i`, `scp -i`, `rsync -e 'ssh -i …'`); `ls`, `test`, `stat`, `rm`, `chmod`; `git add`, `status`, `check-ignore`; `tar` z `-t`, `-x` albo `-d`; cel zapisu (`cp x .env`, `scp host:x .env`, `zip .env.zip src`, `sort -o .env`, `openssl -out`, `dd of=`); wartość opcji wykluczającej (`--exclude`, `-x`, `-g '!…'`, `:!ścieżka`); wzorzec `grep` i teksty (`echo .env >> .gitignore`, opis commita). Ładowanie przez podstawienie (`export $(grep -v … .env | xargs)`, `$(cat .env)`) jest odczytem i dostaje odmowę z podpowiedzią `set -a; . ./.env; set +a`, które hak przepuszcza.

Glob w argumencie hak rozwija jak powłoka (pliki z kropką tylko przy wzorcu z kropką), z limitem 1000 dopasowań na słowo i budżetem 4 s na całą komendę; istniejące dowiązanie ocenia także po celu; wzorzec z ukośnikiem na końcu (`cp -r */ out`) liczy tylko katalogi. Po przekroczeniu limitu albo budżetu nieocenione argumenty przechodzą z komunikatem widocznym dla modelu; budżet nie jest sprawdzany między ocenami kolejnych dopasowań jednego katalogu.

**Katalogi.** Katalogi-kandydatów po `cd` i `pushd` hak liczy jak [granica publikacji](#granica-publikacji); `cd --`, `-L`, `-P`, `-e` i `-@` nie zasłaniają celu. Limit to 32 kandydatów. Ponad limit zostają: katalog startowy, do 16 najkrótszych katalogów, z których da się sięgnąć listy domowej (sam katalog domowy i katalogi pod pierwszym członem jej wzorców, np. `~/.ssh`, `~/.aws`, `~/.azure`, `~/.config`), oraz najnowsze; reszta to katalog nieznany, do końca komendy i z komunikatem. W katalogu nieznanym (ponad limit, `env -C`, `sudo -D`, `systemd-run --working-directory`, `cd` do zmiennej nieznanej hakowi; znane zmienne `$HOME` i `${HOME}` liczą się jak `~`, a `$PWD`, `$OLDPWD` i formy z podstawieniem wartości (`${HOME:-/x}`) są nieznane: `cd "${HOME:-/x}/.ssh" && cat id_ed25519` przechodzi bez komunikatu) względną nazwę hak ocenia tylko po wzorcach projektowych i `secret_files`, bez listy domowej (`env -C ~/.ssh cat id_ed25519` przechodzi bez komunikatu), a względny glob, który powłoka może rozwijać w takim katalogu, hak sprawdza tylko w katalogach znanych i bez trafienia przepuszcza z komunikatem.

**Bramka skanu sekretów.** Komenda złożona z samego przekierowania wejścia (`< plik`) liczy się w niej jak osobne polecenie, więc `gitleaks … && < plik; git push` jest odmową. Bramka (odmowa `git push` po skanie `gitleaks` albo `leakcheck` połączonym przez `|`, `;`, `&` lub nową linię; niezależna od `--mode`) widzi `git push` także w `$(…)` i odwrotnych apostrofach (też zagnieżdżonych), `<(…)` i `>(…)`, `$((…))`, ciele heredoca z niecytowanym ogranicznikiem, celu here-stringu i przekierowania, `bash -c` i `eval` (także za opakowaniami, `bash.exe`), do 4 poziomów. Skan w podstawieniu obowiązuje do jego końca, a skan sprzed podstawienia obejmuje je wewnątrz (`gitleaks … && echo $(git push …)` przechodzi, `gitleaks … | tail; echo $(git push …)` jest odmową). Granice: skan w podstawieniu i push poza nim (`x=$(gitleaks dir .); git push` przechodzi), push głębiej niż 4 poziomy i po `case … wzorzec)` bez nawiasu otwierającego. Fałszywa odmowa: `gitleaks … && cat <<EOF` z `$(git push)` w ciele heredoca (ciało liczy się po nowej linii). Prefiks `SKILLSYNC_GUARD_EXCEPT` przy `git push` zdejmuje bramkę.

Fałszywe odmowy, które zostają: `git cat-file -e`, `-t` i `-s` oraz `git diff --name-only`, `--quiet` i `--stat` na chronionej ścieżce; `git diff ':/opis .env'` bez drugiej rewizji (wyszukiwanie commita po opisie zakończonym chronioną nazwą); glob za `tar -C katalog` hak rozwija w tym katalogu, choć powłoka rozwija go w katalogu sesji; kopia, archiwum albo przeniesienie całego `~`, `~/.kube`, `~/.docker` albo `~/.nuget` (`cp -r ~ backup`, `tar czf h.tgz ~`, `mv ~/.nuget …`, także z `--exclude .kube`), `rsync -n --list-only ~/.kube host:` i `cp -r "~/.kube" out` (powłoka nie rozwija tyldy w cudzysłowie), a w sesji z katalogiem roboczym w `~` każda kopia lub archiwum z `.` albo `./` (`tar czf a.tgz .`, `cd ~ && zip -r a.zip .`). Podkatalogi przechodzą (`~/.nuget/packages`, `~/.docker/contexts`, `~/.kube/cache`); kopię całości wykonuje użytkownik.

**Błąd własny** (także brak albo błąd listy wzorców obok haka): komenda przechodzi z komunikatem widocznym dla modelu; reguły hosta zostają, a `doctor` zgłasza błąd listy.

### Znane granice blokady

Blokada nie obejmuje m.in.:

- komend czytających spoza tabeli (`pr`, `fmt`, `expand`, `iconv`, `gzip -c`, `ed`, `vim -es`, `bash -v .env`), w tym podkomend gita (`format-patch`, `stash show -p`, `whatchanged`, `diff-tree`, `difftool`, `annotate`, `archive`);
- plików wskazanych opcją spoza tabeli (`curl -H @plik`, `-b`, `--variable x@plik`, `file://…`, `tar -T`, `rsync --files-from`, `sort --files0-from`) oraz zawartości archiwum (`tar xOf kopia.tar .env`);
- wzorca ścieżki gita bez pasującego pliku w drzewie roboczym, gdy sam jego tekst nie jest chronioną nazwą: `git log -p -- '.env*'` i `'.env?'` przechodzą, choć historia może mieć taki plik (`'*.env'` jest odmawiane);
- `:/…` przed `--` w `git show` i `git log`, a w `git diff` obok drugiej rewizji (hak bierze to za wyszukiwanie commita po opisie: `git show :/.env`, `git diff :/.env HEAD`);
- podstawień oraz tekstów `bash -c` i `eval` zagnieżdżonych głębiej niż 4 poziomy, a także dalszej części podstawienia po `case … wzorzec)` bez nawiasu otwierającego (`ls $(case x in a) cat .env;; esac)`);
- `grep -r` i innych czytników bez nazwy pliku, `git diff` i `git log -p` bez ścieżki;
- poleceń poza tekstem komendy: `python -c`, `perl`, skryptów i interpreterów, `subprocess`, potoków do powłoki (`… | sh`), aliasów gita, `git $X`, `find -exec`, nazw plików z wejścia `xargs`;
- nazw pochodzących w całości ze zmiennych (`cat "$PLIK"`) ani żadnej nazwy, której ostatni człon zawiera podstawienie lub zmienną nieznaną hakowi (hak zna tylko własne środowisko, nie przypisania z tej samej komendy), choćby reszta pasowała: `cat $NIEUSTAWIONA.env`, `E=; cat .env$E`, `cat .env$(true)` i `cat $(echo .env)` (nazwę składa dopiero powłoka z wyniku podstawienia) przechodzą bez komunikatu; hak chroni przed pomyłką agenta, nie przed celowym zaciemnianiem. Gdy nieznany jest tylko katalog, hak ocenia samą nazwę, bez listy domowej (`cat "$KATALOG/.env"` odmawia, `cat "$KATALOG/id_ed25519"` przechodzi);
- zdalnego źródła kopii (`scp host:.env x`, `rsync host:.env x`);
- kopii i archiwów całego katalogu projektu (`tar czf x.tgz .`, `zip -r x.zip .`, `rsync -a . host:`, `cp -r . /tmp/x`): zabierają `.env`, bo hak ocenia pliki, a z katalogów tylko źródła z listy domowej;
- skróconych opcji z wartością (`tar --dir=$HOME .ssh`: `--dir` to skrót `--directory`, hak zna tylko pełną nazwę), pliku po `xargs -a` i opakowań oraz czytników spoza tabeli (`fakeroot`, `su -c`, `watch`, `taskset`, `unshare`, `busybox cat`, `fish -c`, `bsdtar`, `gtar`, `gcat`);
- kombinacji nawiasów klamrowych ponad limit 64 słów, gdy chroniona nazwa powstaje dopiero ze złożenia kilku grup: przechodzą z komunikatem (`cat {x,.}{x,e}{x,n}{x,v}{,}{,}{,}`; jawna chroniona nazwa wśród alternatyw jest odmawiana, o ile mieści się w pierwszych 16 grupach i 512 słowach (dalsze grupy biorą pierwszy element), sekwencje `{a..z}` i `{1..9}` hak rozwija, w kandydatach ocenia najwyżej 16 grup i 512 słów); w poleceniu pusha ponad limit to odmowa;
- `HOME` w stylu MSYS (`/c/Users/x`) na Windows: lista domowa jest liczona od ścieżki natywnej, zachowanie niezweryfikowane;
- lokalizowanego napisu `$"…"` (jak `$'…'`);
- kopii i wysyłki, które nie biorą źródła z komendy kopiującej katalog: `ln -s ~/.ssh l` (dowiązanie katalogu), `tar -T lista`, `rsync --files-from`, `gh release upload`, `gh release edit --notes-file`, `gh api --input plik`, `gh secret set -f`, `git tag|notes|merge -F`, `git commit -t`, `glab … -F`; katalogów zawierających plik listy, które nie są wzorcem `…/**` ani `~/.kube`, `~/.docker`, `~/.nuget` (`cp -r ~/.nuget/NuGet out` przechodzi), i podkatalogów tych trzech (`cp -r ~/.kube/cache out` przechodzi); innych katalogów domowych niż lista (`~/.gnupg`), glob `~/*` (bez plików z kropką), katalogu nadrzędnego katalogu domowego (`cp -r ../ out`) i katalogu nieznanego hakowi (`env -C ~ cp -r .ssh out`, `cd "$X" && cp -r . out`, `cp -r "$ZMIENNA" out`);
- listy `~/.kube`, `~/.docker` i `~/.nuget` jako źródeł kopii: to stała w haku (`SECRET_HOME_TREES`), a nie wpis `secret-files.json`, więc `hooks.secret_files` jej nie rozszerza;
- globów `[^x]` i `[[:alpha:]]`, zapisu `$'…'` i ścieżek `//?/` w globie na Windows;
- obiektów gita czytanych po identyfikatorze;
- argumentów po przekroczeniu limitu dopasowań lub czasu (przepuszczenie z komunikatem);
- ładowania do środowiska i wypisania zmiennych (`set -a; . ./.env`, potem `env`);
- narzędzi innych niż `Bash` i czytników hosta (np. `Monitor`), w tym PowerShella;
- plików poza katalogiem sesji w regułach hosta; podprocesów bez sandboxa (natywny Windows nie ma sandboxa);
- Codexa, Copilota i innych hostów bez blokady;
- manifestu z repozytorium, który może wyłączyć blokadę (`hooks.guard_secrets: off`), ani agenta, który dopisze wyjątek w manifeście i uruchomi `link` albo zmieni ustawienia i hak;
- reguły użytkownika z `!` za blokiem w tym samym pliku, która osłabia nasz blok (`doctor` ostrzega);
- projektu w podkatalogu repozytorium (hak szuka skryptu w korzeniu gita) i świeżego worktree przed `link`.

Granice zapisu reguł:

- `permissions.deny`: wpis o kształcie reguły generatora wpisany ręcznie między znaczniki zostanie usunięty. Przy `off` (i `claude: false`) w układzie z drugą parą znaczników (`begin`, nasze reguły, `end`, `begin`, reguła użytkownika, `end`) po usunięciu pierwszego odcinka druga para staje się blokiem, więc reguła użytkownika o kształcie reguły generatora też znika; inne wpisy zostają;
- generator odrzuca więcej wzorców, niż potrzebuje sama składnia nazwy pliku ([manifest](manifest.md#wzorce-plików-z-sekretami)); odrzucony wpis `secret_files` **nie jest chroniony**;
- ostrzeżenie o zbyt szerokim wyjątku pada tylko, gdy `secret_allow` pokrywa cały wzorzec wbudowany; wyjątek częściowy (np. `.env.local`) nie ostrzega;
- przy `off` i uszkodzonej liście wzorców w paczce reguły katalogu domowego nie są rozpoznawane jako nasze i zostają za usuniętymi znacznikami;
- wartości argumentów haka są cytowane dla powłoki POSIX (`shlex.join`); przy uruchomieniu komendy przez `cmd.exe` apostrofy nie cytują;
- kopia `settings.local.json.skillsync-backup` powstaje z uprawnieniami z `umask`, nie oryginału;
- atomowa zamiana pliku ustawień (`os.replace`) nie przenosi list ACL ani twardych dowiązań oryginału.

## Granica zapisu `link`

`link`, `instructions`, `watch`, `pull`, `add`, `import` i `skills remove` piszą i usuwają w projekcie tylko pod jego korzeniem: dowiązany katalog zarządzany wychodzący poza projekt daje BLOCKED projektu (kod 2), a cel zapisu poza projektem albo w `.git` odmowę tej operacji (kod 1). W `.github/skills` usuwane są tylko nasze wpisy, a z dowiązania usuwany jest sam wpis, nigdy cel. Reguły: [architecture](architecture.md#granica-zapisu-w-projekcie).

Granice: kontrola stoi tuż przed każdą operacją, więc okno podmiany katalogu na dowiązanie w trakcie biegu jest zawężone, ale nie zamknięte (brak `openat`/`O_NOFOLLOW` per komponent). Czyszczenie `.cursor/rules` usuwa przy włączonych skillach każdy inny `*.mdc` w tym katalogu, także ręczny. Junction na Windows jest rozpoznawany tylko z kodu; dowód z Windows daje CI.

## Odczyt dokumentów przez Kokpit

Kokpit czyta dokumenty projektu (plany, specy, `docs[]`, `checkpoints.md`, readiness, stan planu w `approvals`, `/api/doc`,
historia, `light_waiting`) jednym czytnikiem, `skillsync_workflow/doc_open.py`. Czytnik nie podąża za linkami na drodze do pliku
i odpowiada tylko za plik, który sam otworzył. Dokument usunięty albo podmieniony w trakcie odczytu daje brak dokumentu
(pominięcie na liście, 404 w `/api/doc`), a nie błąd 500 ani treść spoza projektu. Dotyczy to także czytelnika bez logowania.
Maskowanie sekretów działa jak dotąd, na bajtach przed cięciem.

- **Linux i macOS.** Czytnik otwiera korzeń projektu, potem schodzi po jednym składniku od deskryptora katalogu (`dir_fd`).
  Każdy katalog jest otwierany z `O_NOFOLLOW` i `O_DIRECTORY`, plik z `O_NOFOLLOW` i `O_NONBLOCK` (FIFO nie blokuje). Potem
  `fstat` i sprawdzenie, że to zwykły plik. Podmiana katalogu pośredniego na dowiązanie w trakcie odczytu jest więc odrzucana:
  okno jest zamknięte.
- **Windows.** Brak `dir_fd`, więc czytnik wykonuje `lstat`, otwiera plik, wykonuje `fstat`, sprawdza, że `realpath` równa się
  ścieżce, i `samestat` między obiektem z `lstat` a otwartym plikiem. Przy niezgodności albo `PermissionError` (edytor lub git
  trzyma plik) ponawia do 3 prób.
  **Ograniczenie:** okno między sprawdzeniem a otwarciem jest zawężone, nie zamknięte. Podmiana wstawiona w to okno musi przejść
  3 kontrole z rzędu. Przy ciągłej podmianie dokument znika z jednego odświeżenia strony, zamiast zostać odczytany z błędnego miejsca.
- **Odpowiedź z pamięci.** Wpis w pamięci dokumentów zawiera tylko treść odczytaną wcześniej przez uchwyt czytnika. Przy ponownym
  odczycie `lstat` po ścieżce (bez podążania za dowiązaniem) porównuje klucz zapisany z wpisem; gdy jest ten sam, zwracana jest zapamiętana
  treść, bez nowego odczytu po ścieżce. Podmiana na dowiązanie lub junction zmienia typ, i-węzeł albo rozmiar, więc klucz się nie zgadza
  i plik otwiera czytnik. `st_ino` równe 0 nie jest zaufane. Na Windows `st_ctime` z `lstat` to czas utworzenia, więc przepisanie pliku w miejscu
  z tym samym rozmiarem i przywróconym czasem modyfikacji nie zmienia klucza (znane ograniczenie klucza).
- Link wewnątrz projektu do dozwolonego dokumentu działa tak jak wcześniej: czytany jest cel rozwiązany przez `resolve_doc`.

### Pozostałe czytniki Kokpitu i `checkpoint` (CORE-2900-PLAN-READ-B, CORE-2110-PLAN-READ-C)

Tym samym czytnikiem czytane są też pliki biegu, prototypów, gita i szkiców, więc link w ich miejscu albo podmiana na link w trakcie odczytu
nie wpuszcza treści spoza drzewa:

| Czytnik | Plik | Granica drzewa |
|---|---|---|
| `prototype_title`, `find_prototype`, `_read_questions` | `prototype.json`, `questions.json` | korzeń projektu (albo katalog prototypu) |
| `run_approvals`, `dashboard_agents._tail` | `approvals.jsonl`, `agents.jsonl` | korzeń projektu, katalog biegu |
| `test_events.read_attempt`, `read_events` | `tests/<n>.jsonl` | katalog prób; link do pliku spoza drzewa nie jest dowodem bramki `[T]` |
| `runs._read`, `_record_file`, `build_metrics` | `<run>.json`, `checkpoints.md` | katalog magazynu biegów; pamięć rekordów: stempel z `lstat` ścieżki, zapisany tylko, gdy dev, i-węzeł, rozmiar i mtime zgadzają się z uchwytem |
| `read_git`, `_origin_url`, `_has_ref`, `git_locations` | `.git/HEAD`, `config`, `refs/…`, `packed-refs`, `commondir` | katalog git; samo przekierowanie `gitdir:` pozostaje konfiguracją (worktree działa) |
| `feedback.read_json_file` | szkice i podgląd | katalog magazynu |
| `plans[].activity`, `choose_run_act` | czas modyfikacji `checkpoints.md`, `approvals.jsonl` | `doc_stat` bez otwarcia pliku; link jest pomijany |
| `test_gate._run_record` (`waived_steps`, `passed_steps`) | `.skillsync/runs/<run>.json` | korzeń projektu; rekord, który jest linkiem albo został nim podmieniony, nie zwalnia ani nie zalicza kroku `[T]` |
| `test_gate.doctor_findings` | `angular.json`, `package.json` | korzeń projektu; link do któregokolwiek z nich jest pomijany, a `package.json` nie do odczytania liczy się jak plik bez reportera |
| `Board._branch`, odczyt `worktrees/<id>/gitdir` (Kokpit) | `.git/HEAD`, `gitdir` | katalog git i `<commondir>/worktrees` (sam katalog bazowy jest rozwiązywany przez `realpath`, jak w fazie B); `HEAD` będący linkiem nie nazywa gałęzi; wynik służy tylko do wyboru ścieżek obserwowanych przez `stat` |
| `dashboard_history._git_stamp` | `.git` (plik `gitdir:`), `commondir` | katalog z `.git` i katalog git; link w ich miejscu nie wybiera ścieżek stempla |
| `dashboard_history._locked_change` | plan z `docs/plans` | korzeń projektu; plan podmieniony na link po sprawdzeniu nie jest czytany (`planGone`); ryzyko rezydualne: sam zapis (`set_doc_status`) czyta plan po nazwie, ale wymaga zgodnego `expect_sha` i odrzuca link przed podmianą pliku |

Zachowanie: link do pliku biegu jest pomijany (jak brak pliku); usunięcie pliku w trakcie odczytu daje brak pliku, a w `checkpoint` pod blokadą czytelny
błąd zamiast cichego zerowania rekordów; w `dashboard metrics` `MetricsBlocked`. Ograniczenie Windows jak wyżej (gałąź zastępcza). Nowy czytnik pliku
projektu ma korzystać z `doc_open` i mieć test z kontrolą dodatnią (ta sama treść jako zwykły plik w drzewie jest widoczna).
Świadomie poza tą listą: pliki warstw skilla (`_asset`, `load_descriptions`; katalogi warstw zaufane przez właściciela maszyny), czytniki kamieni milowych (osobny dług), listy nazw katalogów w `test_gate` (nazwy, nie treść).
Względny `gitdir:` z `..` jest składany leksykalnie (`normpath`) przed odczytem `commondir`; przy korzeniu będącym linkiem skutkiem jest co najwyżej nieświeży stempel pamięci podręcznej, nie odczyt spoza drzewa.
Na Windows `doc_stat` to samo `lstat` (bez przejścia po katalogach); ochrona dróg pośrednich jest tam zawężona jak w `doc_open`.
- **Ryzyko rezydualne** (czytnik ich nie obejmuje):
  - hard link do pliku spoza projektu jest zwykłym plikiem bez dowiązania. Nie jest wykrywany (nie sprawdzamy `st_nlink`, bo git
    i narzędzia tworzą takie pliki). Ktoś z prawem zapisu w projekcie i do celu może go założyć bez wyścigu;
  - montowania bind nie są wykrywane;
  - korzeń projektu jest rozwiązywany przy każdym wywołaniu; podmiana katalogu nad korzeniem (przodka korzenia) nie jest chroniona.

## Wyniki testów na Kokpicie

Wyniki testów kroków planu (nazwy testów, grupy, komunikaty porażek) są **niemaskowane**: zapisują się surowo w `.skillsync/runs/<run>/tests/<krok>/<n>.jsonl` i pokazują się bez maski w polu `tests` Kokpitu oraz w `GET /api/tests`, **na obu gniazdach, także gdy port odczytu jest widoczny w sieci lokalnej**. Komunikat porażki może nieść treść plików, które czyta test (porównania snapshotów, wydruk zmiennych), więc to w praktyce treść plików projektu.

- **Wiersz polecenia testów jest zawsze maskowany, heurystycznie** (`testing.test_events.mask_command` plus `redact`): pary `nazwa=wartość` (hasło, token, klucz...), dane w adresie URL, `Authorization`, **wartość po fladze** o nazwie zawierającej token, password, passwd, secret, key, pass, auth albo credential, albo `pat` lub `pwd` jako osobny człon (`--token WARTOŚĆ`, `-api-key WARTOŚĆ`, `--github-pat WARTOŚĆ`; nazwa zawierająca któreś z dłuższych słów, np. `--keyword`, też maskuje wartość: wolimy zamaskować niż ujawnić) oraz wartość po `-p` tylko dla narzędzi, w których to hasło (`mysql`, `mysqldump`, `mysqladmin`, `mariadb`, `sshpass`). **Nie maskuje:** sekretu jako argumentu pozycyjnego (`tool deploy TAJNE`), krótkiej flagi innego rodzaju (`-k WARTOŚĆ`, a `-p` przy pytest, mvn, ssh to wtyczka, profil i port), sekretu wczytywanego przez skrypt ze środowiska (nie ma go w linii), wartości zaczynającej się od `-` po fladze (`--token -abc`) ani reguły `-p`, gdy polecenie zaczyna się od `sudo`, `env X=y` albo `X=y mysql` (narzędzie nie jest wtedy pierwszym słowem). Sekrety do testów przekazuj przez zmienne środowiska, nie przez argumenty.
- Plik zdarzeń jest wejściem niezaufanym (może pochodzić z innej maszyny): czytnik pomija linię zbyt długą, zbyt głęboką, z liczbą spoza zakresu (NaN, nieskończoność, `1e999`) albo z typem, którego JSON nie ma; samotny surogat zamienia na U+FFFD; pola `start` i `end` zostawia tylko znane i właściwego rodzaju. Identyfikatory drzew git z pliku (`treeStart`, `tree`) przechodzą dalej tylko jako 40–64 znaki szesnastkowe (nic z pliku nie trafia do wiersza poleceń gita jako opcja). Opcjonalne `end.changed` (ścieżki zmienionych plików, do 5, każda do 300 znaków) jest maskowane przy zapisie i przy odczycie, także bez `tests.mask`, i trafia tylko do komunikatu bramki, nigdy do polecenia. Jeden zły plik albo katalog nie kosztuje strony: pole `tests.skipped` w odpowiedzi nazywa pominięte (`{path, reason}`, stały powód, bez treści pliku).
- Wyjątek od maski dotyczy tylko liści będących wynikiem testu (`id`, `name`, `group`, `msg`, nazwa grupy); wiersz polecenia, tytuł kroku, powód zakończenia i cała reszta strony przechodzą przez maskę (`dashboard_tests.finalize_status`). Pliki zdarzeń mają limity (10 000 testów, 8 MiB na bieg, komunikat do 2000 znaków).
- `tests.mask: true` w manifeście (maskuje każda wartość poza jawnym wyłączeniem, zob. [manifest](manifest.md#klucz-tests)) maskuje wyniki przy zapisie i w odpowiedzi strony (stare surowe zdarzenia zostają na dysku). Bez tego klucza wyniki są jawne także dla każdego, kto widzi port odczytu w sieci lokalnej (zob. niżej).
- `doctor` ostrzega (`runs-not-ignored`), gdy `.skillsync/runs` jest śledzony w git albo nieobjęty `.gitignore`. Kopia przebiegu jest dozwolona tylko na tej samej maszynie.
- Komunikatów porażek i nazw testów nie wolno wklejać do treści wychodzących poza maszynę (opis i komentarz PR, `## Wynik` planu, raporty w repozytorium, wiadomości między sesjami): podaje się liczniki, `id` testu i ścieżkę do pliku przebiegu.
- Bramka kroków `[T]` chroni przed POMINIĘCIEM testów, nie przed FAŁSZERSTWEM: `checkpoint --evidence` zapisuje skrót pliku i nie weryfikuje, kto go napisał.

## Plany z innego repozytorium (`dashboard.plans`)

Klucz `dashboard.plans` pokazuje na liście planów Kokpitu plany z innego repozytorium, wyłącznie do odczytu ([manifest](manifest.md#sekcja-dashboard)). To odczyt dysku wskazany konfiguracją, więc ma kilka granic:

- **Zgoda dwóch stron.** Manifest głównego katalogu listuje korzenie repozytoriów, a config maszyny (`dashboard.plans.roots`) jest allowlistą: wpis spoza niej jest pomijany. Sam sklonowany manifest nie ma więc wpływu na to, co serwer czyta; manifestu worktree serwer nie czyta.
- **Czytnik.** Każdy katalog od korzenia do `docs/plans` sprawdza `lstat` (dowiązanie symboliczne albo junction na Windows, rozpoznawany po znaczniku reparse, to odmowa), pliki otwiera `doc_open.open_doc`, bez podążania za dowiązaniami. Czyta tylko płaskie `docs/plans/*.md`; limity: 16 źródeł, 200 plików, 1 MiB na plik, 8 MiB łącznie. Plik ponad limitem, nieczytelny, nie-UTF-8 albo zniknięty jest pomijany. Ścieżki powyżej korzenia nie są sprawdzane `lstat`: wskazanie korzenia jest decyzją właściciela maszyny.
- **Tylko odczyt.** Plany z tego źródła nie mają zgód, zmiany statusu ani zapisu; treść idzie trasą `GET /api/plan-doc?p=<id>` po `redact` i renderze markdown. Id źródła to skrót, nie ścieżka; odmowa, nieznane id albo plan spoza `dashboard.plans` to 404 `unavailable` bez ścieżek.
- **Trasy i czytelnik bez sesji.** `/api/plans` i `/api/plan-doc` są w `TLS_DATA_PATHS`, więc na gnieździe TLS wymagają żywej sesji `cert` jak inne odczyty danych. Czytelnik bez sesji dostaje wiersze tylko z list dozwolonych kluczy (`PUBLIC_PLAN_KEYS`, `PUBLIC_PLANS_KEYS`, `PUBLIC_PLANS_ITEM_KEYS`, `PUBLIC_WORKTREE_KEYS`, `PUBLIC_STEPS_KEYS`; nowy klucz nie jest publiczny, dopóki ktoś go tam nie dopisze), a `name`, `branch` i `candidates` zaczynające się jak ścieżka bezwzględna są pomijane; `problems` widzi tylko sesja. Komunikaty o błędach konfiguracji podają nazwy kluczy i indeksy, nigdy wartości (ścieżek).
- **Cofnięcie zgody działa z opóźnieniem.** Serwer czyta manifest głównego katalogu i config maszyny co najwyżej raz na 10 s (`PLAN_SOURCES_CACHE_S`), a listę planów trzyma do 10 s (`PLANS_CACHE_S`), więc usunięcie wpisu z `dashboard.plans` albo z `dashboard.plans.roots` przestaje działać dopiero po ok. 10 do 20 s; do tego czasu plany z cofniętego źródła mogą być jeszcze listowane i czytane. Natychmiastowe zatrzymanie to restart serwera.
- **Przebieg planu `readOnly`.** Postęp, checkpointy i testy takiego planu serwer czyta wyłącznie z korzenia zarejestrowanej, widocznej zakładki, do której plan jest powiązany (`dashboard/plan_run.py`): id przebiegu z linii `Przebieg:` musi pasować do wzorca id przebiegu, żaden element drogi (`.skillsync`, `runs`, katalog przebiegu, `checkpoints.md`) nie może być dowiązaniem, plik otwiera `doc_open`, a tekst jest maskowany. Ścieżka z żądania ani z dokumentu nigdy nie trafia na dysk.
- **Treść planów** z innego repozytorium widzi każdy, kto widzi stronę (jak plany projektu, zob. „Kokpit w sieci lokalnej”); sekrety są maskowane heurystycznie.

## Kokpit w sieci lokalnej

`dashboard serve` bez flag słucha jednym gniazdem strony na `0.0.0.0` (port 5140), więc plany, specyfikacje, wyniki testów (jawne, bez maski, zob. wyżej; sekrety w pozostałej treści zredagowane heurystycznie) widzi każde urządzenie w sieci lokalnej, nieszyfrowanym HTTP. Bez sesji konta `approver` nie ma zgód; zgody i logowanie tego konta są przyjmowane lokalnie albo przez TLS. W nieufnej sieci zawęź nasłuch: `--read-bind 127.0.0.1` albo `dashboard.local_only: true` ([manifest](manifest.md#sekcja-dashboard)). Konsola przy starcie ostrzega o nasłuchu poza loopbackiem. Opis flag i sesji: [cli](cli.md), model zaufania: [domain/dashboard-server.md](domain/dashboard-server.md).

Zgoda wymaga sesji `approver` (konta albo [tożsamości właściciela](#tożsamość-właściciela-kokpitu-bez-hasła)) z tokenem CSRF i ścisłym `Origin` zgodnym z `Host`. Żądanie z nagłówkiem pośrednika (`Forwarded`, `X-Forwarded-*`, `Via` i inne z listy) nie jest „lokalne”. Przez proxy zgoda przechodzi tylko jako TLS: proxy jest zaufane (`--trust-proxy` z `--proxy-address`) i wysyła `X-Forwarded-Proto: https`; inaczej jest odrzucona. Proxy na tej samej maszynie, które nie dodaje żadnego nagłówka pośrednika i ustawia `Host` na loopback, nie różni się od połączenia lokalnego, dlatego proxy ma zawsze dodawać `X-Forwarded-For` i `X-Forwarded-Proto`. Hasło przechodzi tak samo: lokalnie albo przez TLS (także przy zmianie hasła); po zwykłym HTTP z sieci nikt się nie loguje, chyba że `--allow-plain-login` (konta `commenter` i `expert`). `--allow-proxy-headers` zostało usunięte. `X-Forwarded-For` nie zmienia adresu połączenia zapisanego w `via.peer`.

Maska sekretów (`common.redact`) obejmuje raporty JSON CLI, Kokpit, `dashboard show`, `skillsync status` i `GET /api/doc`; tekst planów i specyfikacji jest maskowany w całości przed parsowaniem. To heurystyka. Tokeny znanych kształtów są maskowane także bez klucza przed nimi (`secret_words.TOKEN_SHAPES`: `ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`, `github_pat_`, `glpat-`, `xox[abprs]-`, `sk-ant-`, `sk-proj-`, `sk-svcacct-`, goły `sk-` z 20+ znakami alfanumerycznymi, `sk_live_`, `pk_test_` i pokrewne, `AKIA`/`ASIA`, `AIza`, `npm_`, JWT, adres webhooka Slacka) i cały blok klucza prywatnego od `-----BEGIN … PRIVATE KEY-----` do `-----END`, a bez linii końcowej do 64 KiB od nagłówka; blok kończy się najpóźniej tam, gdzie zaczyna się nagłówek następnego klucza prywatnego, a każdy taki nagłówek jest maskowany od siebie (blok ucięty albo bez kresek zamykających linię END nie połyka następnego klucza; inny `-----BEGIN`, np. certyfikatu albo goły w komentarzu, niczego nie skraca; treść bez rozpoznanego nagłówka, np. z czterema kreskami, nie jest maskowana jako osobny blok); tę samą listę kształtów czytają skany `feedback` (z dodatkowymi progami bez lewej granicy: `gh[pousr]_` i `github_pat_` od 20, `glpat-` od 15 znaków) i `prototype question`, a skan `retro` jej listę prefiksów (`TOKEN_PREFIX_PATTERN`, bez progu długości). Token sklejony z poprzedzającą literą lub cyfrą (`x3ghp_…`) jest maskowany tylko przy długości prawdziwego tokenu (`gh[pousr]_` od 30 znaków alfanumerycznych, `github_pat_` od 40 znaków (litery, cyfry, `_`), `glpat-` od 20); krótsze ciało sklejone ze słowem to zwykły tekst. Dosłowny zapis znaku ESC w logach (`\033`, `\e`, `\a`, trzy cyfry ósemkowe) otwiera granicę jak `\x1b`. Wartość `Authorization` w cudzysłowie (`Authorization: "…"`, `{"Authorization": "Basic …"}`, także z ukośnikiem przed cudzysłowem w zserializowanym JSON) jest maskowana, a parametry `Digest` (`username="…", response="…"`, także w pojedynczych cudzysłowach, z ukośnikiem przed cudzysłowem i bez cudzysłowu zamykającego, wtedy do spacji, przecinka albo średnika) w całości. Ryzyko szczątkowe: schematy `Authorization` inne niż `Bearer`, `Basic`, `Digest` (`Token`, `Negotiate`, `NTLM`, `AWS4-HMAC-SHA256`) i krotka `('Authorization', 'Basic …')` bez `:` ani `=` nie są maskowane po słowie schematu. Nie jest maskowane to, co nie ma znanego kształtu ani klucza, wartości krótsze niż 8 znaków i zmienne o nazwach, które o tym nie mówią, chyba że są wpisane do `redact.env` w configu maszyny (zob. [configuration](configuration.md)) (nazwa mówi o sekrecie, gdy zawiera `token`, `secret`, `password`, `passwd`, `api_key`, `credential` albo `PAT` lub `PWD` jako osobny człon rozdzielony `_` albo w camelCase, np. `GITHUB_PAT`, `DB_PWD`, `githubPat` (na Windows nazwy zmiennych czyta się z bloku środowiska procesu przez `GetEnvironmentStringsW`, bo `os.environ` zamienia je na wielkie litery; blok nieczytelny zostawia nazwy z `os.environ`; blok jest czytany raz na stan `os.environ` i pamiętany razem z jego migawką, więc każda zmiana `os.environ` wymusza ponowny odczyt; wynik (`_environment_secrets`) jest pamiętany dla stanu `os.environ` i `redact.env`, w którym go policzono; zmiana środowiska z pominięciem `os.environ` (`os.putenv`, `os.unsetenv`, kod natywny) jest widoczna dopiero po następnej zmianie `os.environ`; klucz pamięci to migawka `os.environ` (z niej policzono też wynik), bo to jedyny sygnał zmiany, jaki ma proces; pomiar na Windows: przypisanie do `os.environ` nie zmienia bloku procesu); zmienna `PWD` to katalog roboczy i nie jest maskowana, a `OLDPWD`, `OLD_PWD` i `INIT_PWD` nie są maskowane, gdy ich wartość jest ścieżką). Wartość sekretu ze środowiska zawierająca znak niewidoczny (np. spację zerowej szerokości z wklejenia) trafia na listę także bez tych znaków, gdy ta postać ma co najmniej 8 znaków (wartość wieloliniowa także z końcami linii Windows), więc tekst z sekretem bez znaku niewidocznego jest maskowany, a skan `feedback` go znajduje. Sekret ze środowiska jest maskowany w każdym wystąpieniu, niezależnie od kolejności zmiennych: wystąpienia kilku sekretów nachodzące na siebie (np. krótszy sekret będący fragmentem dłuższego) dają jedną maskę, a stykające się zostają osobnymi maskami (wyjątek: wystąpienia tego samego sekretu nachodzące na siebie, np. `abcabcab` w `abcabcabcab`, są maskowane jak przez `str.replace`, więc za ostatnim wystąpieniem mogą zostać znaki z okresu tego sekretu). W polach HTML (`html`, `moreHtml`, `…Html`) przekazanych do `common.redact` wystąpienie sekretu ze środowiska, które biegnie przez kilka części tekstu jednego bloku (np. `a<code>b</code>c`), jest wyszukiwane w złączonym tekście bloku (czytanym bez znaków niewidocznych, jak w `redact`) i maskowane najpierw; taki blok jest potem pokazany jako zamaskowany tekst bez znaczników, a znacznik przed nim traci `id` (jak przy sekrecie rozbitym formatowaniem), więc ani `id`, ani link bloku nie zapisuje sekretu. Znacznik blokowy kończy łączony tekst, tak jak kończy linię tego, co widzi czytelnik. Źródło Markdown dokumentów renderowanych przez Kokpit (`GET /api/doc`, plany z sekcją `## Wynik`, specyfikacje, checkpointy; `doctext.read_masked`) jest maskowane przed parsowaniem przez `common.redact_markdown_source`: sekrety ze środowiska są wyszukiwane także w postaci źródła bez znaków, które renderer może zdjąć albo przesunąć: znaczników `` ` * _ ~ ``, nawiasów `<` `>` (prefiks linii cytatu, autolink), wszystkich białych znaków (także Unicode i samotnego CR; renderer obcina brzegi code spanu, łączy linie akapitu i cytatu, a sekret może mieć własne spacje) i znaków niewidocznych. Sekrety są czytane tak samo. Wyszukiwanie nie odtwarza składni renderera, więc w razie wątpliwości maskuje więcej, niż renderer by złączył. Każde znalezione miejsce jest maskowane w źródle razem z tym, co leży w środku, więc sekret rozdzielony formatowaniem (np. `` `krótszy`reszta ``, `` `krótszy `reszta ``, code span zawinięty w cytacie, sekret przełamany linią akapitu albo `**`) nie zostaje w tekście ani w `id` nagłówka. Ograniczenia: sekret rozdzielony składnią linku (`[…](…)`) albo `\|` w komórce tabeli nie jest tak znajdowany (w HTML przecieka wtedy reszta dłuższego sekretu z pary, której krótszy stoi w źródle w całości; pojedynczy sekret łapie maska pól HTML), sekret zapisany z escape'ami Markdown (`ab\_cd`) nie jest znajdowany wcale (renderer pokazuje go z backslashami), a postać sekretu bez tych znaków krótsza niż 8 znaków (`SECRET_MIN_LENGTH`) nie jest szukana. Ograniczenie, jak w zwykłym tekście: gdy sekret ze środowiska kończy się początkiem wzorca (prefiksem tokenu znanego kształtu, np. `…ghp_`, nazwą klucza przed `=` lub `:`, słowem `Bearer` albo początkiem adresu z poświadczeniami), reszta za nim nie jest rozpoznana przez ten wzorzec. Te same słowa (plus `api-key` i `authorization`) decydują, które klucze raportów i parametrów operacji `delivery` i `e2e` są sekretami. W tekście maskowana jest wartość po kluczu `password`, `passwd`, `token`, `secret`, `api_key`, `secret_key`, `access_key`, `private_key` ze znakiem `=` lub `:`; po złożonym `…_PAT`, `…-pwd` i `…Pat` tak samo, także gdy po `PAT` lub `PWD` wielkimi literami albo po `Pat` / `Pwd` w camelCase są kolejne człony (`GITHUB_PAT_RO`, `DB_PWD_PROD`, `githubPat_ro`; nie przy członie `_PATH`, `_DIR`, `_FILE`, `_HOME`, `_URL`), a po samym `pat` i `pwd` tylko przed `=` albo jako klucz w cudzysłowie (`pwd: …` i `PAT: …` to zwykłe zdania). `PWD` wielkimi literami przed ścieżką (`/`, `~`, `C:\`), `.`, `$(` lub `${` to katalog roboczy (także `$PWD`); każde inne `PWD=` to hasło z parametrów połączenia (hasło zaczynające się od `/`, `~` albo `\` zostaje wtedy widoczne). Dwa dalsze wyjątki, żeby nie maskować kodu i katalogów: wartość `OLDPWD`, `OLD_PWD`, `INIT_PWD` i flagi `--pwd`, która jest ścieżką (hasło o takim kształcie pod tymi nazwami zostaje widoczne), oraz przypisanie ze spacjami wokół `=`, którego niecytowana wartość jest wywołaniem albo elementem nazwy (`url_pat = re.compile(…)`). Te same nazwy (z `secret_words.py`) zna skan `feedback`, skan sekretów przy `prototype question` i maska parametrów URL w komunikatach o warstwach (tam także `pass`, `auth`, `key`, `sig`, `signature`, także parametr zagnieżdżony w wartości innego). Bramka `feedback send` jest szersza dla nazw z członem zaczynającym się od `_pat` (`github_pat_ro`, `MY_PATS`, wartość także w następnej linii; nie `_path`, `_pattern`, `_patch`). Ograniczenia: wywołanie z przecinkiem albo spacją w nawiasie (`re.compile(x, y)`) nadal jest maskowane, a hasło wyglądające dokładnie jak wywołanie (`pwd = Ab(cd)`) nie. Klucz lub wartość rozbite znakami niewidocznymi (kategoria Cf: spacja zerowej szerokości, znaki dwukierunkowe, miękki łącznik, BOM, oraz spoza Cf: U+034F, wypełniacze Hangul, selektory wariantów U+FE00–FE0F i znaki tagów, tablica `common._INVISIBLE`) są czytane bez nich, a gdy coś znajdą, wynik nie zawiera tych znaków (emoji z U+FE0F traci selektor tylko w tekście, w którym coś zamaskowano). Cudzysłów bez zamknięcia kończy się na końcu linii, także samotnym CR. Kontrakt: [dashboard-contract](dashboard-contract.md).

**Sito okien przyspiesza maskę i nie decyduje, co jest sekretem.** W tekście dłuższym niż 4096 znaków (`mask_sieve.THRESHOLD`) etapy maski po zamianie sekretów środowiska biegną tylko na oknach: liniach ze słowem wyzwalającym etapu i ich otoczeniu (moduł `skillsync_workflow/mask_sieve.py`). Niezmiennik: wynik jest bajt w bajt taki jak pełnego przebiegu na całym tekście; sprawdzają to testy różnicowe wobec zamrożonego wzorca ([development](development.md#sito-okien-maskowania)). Gdy tej równości nie da się z góry zapewnić, cały tekst idzie pełnym przebiegiem:

- tekst ma znak spoza ASCII, który `re` bez rozróżniania wielkości liter utożsamia z literą ASCII (U+0130, U+0131, U+017F, znak Kelvina U+212A);
- tekst ma początek sekwencji sterującej terminala (znak ESC albo jego dosłowny zapis, np. `\x1b`, `\033`, `\e`), także bez nawiasu `[`; trafia to też zwykły tekst z `\e`, np. ścieżkę Windows `C:\etc`;
- etap nie ma reguły w katalogu sita albo jego wzorce różnią się od tych, dla których regułę napisano (skrót wzorców w `RULES`), więc nowy albo zmieniony wzorzec z katalogu etapów sam wyłącza sito (skrót nie obejmuje kodu funkcji ani list nazw; ich zmianę łapią testy różnicowe). Krok maski dopisany poza katalogiem nie byłby wykonany w długim tekście, dlatego każdy krok po zamianie sekretów środowiska musi być etapem katalogu (`_STAGES_BEFORE_SHAPES`, `TOKEN_SHAPES`, `_STAGES_AFTER_SHAPES`);
- tekst ma `Authorization` ze schematem `Digest`: lista parametrów może iść przez dowolnie wiele linii, więc ten etap nie ma okien. Koszt: jedno wystąpienie wystarcza, żeby cały tekst (np. długi dziennik HTTP) poszedł pełnym przebiegiem, po części pracy sita;
- bezpiecznik: dopasowanie dotyka brzegu okna, za którym tekst biegnie dalej;
- dowolny błąd w sicie poza awarią modułu natywnego (niżej): tekst nie zostaje zamaskowany częściowo, a wyjątek nie wychodzi z `redact`.

Linie ze słowami wyzwalającymi znajduje opcjonalny moduł `skillsync_native`, a gdy go nie ma albo zawiedzie, Python; wynik jest ten sam. Tryb wymagany (`SKILLSYNC_NATIVE=1`) dotyczy tylko strażnika wycieków: maska nigdy nie blokuje pracy z powodu modułu i nie zgłasza jego braku. Odpowiedź modułu jest sprawdzana jak w skanerze (wersja, znane pytanie, zakres i porządek numerów), ale moduł, który przejdzie te kontrole i mimo to pominie linię, zostawiłby w niej sekret, dlatego instaluj tylko koło ze sprawdzoną sumą.

Bloki kluczy prywatnych są zawsze szukane w całym tekście. Kontrola tekstu wychodzącego (`feedback.secret_findings`) nie używa ani sita, ani pamięci wyników: woła pełny przebieg (`common.redact_in_full`), bo fałszywe „nic do ukrycia” oznaczałoby tam wysłany sekret.

**Zakres maski jednego zapytania `/api/status`.** Serwer czyta sekrety środowiska raz na zapytanie, nie przy każdym `redact`: `Handler._status_answer` otwiera `secrets_scope` w wątku zapytania (także `HEAD` i `?p=<id>`) i zamyka go przed zapisem odpowiedzi. Lista i pamięć wyników maski żyją tylko w tym zapytaniu i są zerowane także po wyjątku. Przy `--verbose` linia żądania w dzienniku powstaje po zamknięciu zakresu, więc maska czyta wtedy sekrety drugi raz. Granice tego kontraktu:

- **Sekret ustawiony w trakcie zapytania** jest maskowany od następnego zapytania, nie w bieżącym. Dotyczy to też linii logu pisanych w wątku zapytania wewnątrz zakresu (`observer:` z `catch_up`, `plans:`): maskuje je lista z początku zapytania. Wpis `error <trasa>` powstaje po zamknięciu zakresu. Okno to czas jednego zapytania.
- **Pamięci serwera bez skrótu sekretów w kluczu** mają własne okna, których zakres nie wydłuża ponad czas jednego zapytania: `Board.milestone_fields` (30 s), `Board._accept_table`, `prototype_overview` i `prototype_title` (30 s), `Board.ahead` (10 s, tematy commitów cięte do 80 znaków), `registry._plans_cache` (10 s; przy `?p=<id>` budowana w zakresie i podawana też `/api/plans` i `/api/plan-doc`, co dokłada do okna czas zapytania) oraz `dashboard.tests._CACHE` (stany prób, bez maski w pamięci; maska przy budowie). Sekret dodany po wypełnieniu takiej pamięci maskuje druga warstwa odpowiedzi (`finalize_show`, a tytuł dla czytelnika bez sesji także `_public_titles`), ale napis cięty przed tą warstwą (`prototypes[].title` do 160 znaków, temat commita do 80) może zostawić zalogowanemu ucięty początek sekretu do wygaśnięcia okna; `/api/plans` dla zalogowanego nie ma drugiej warstwy.
- **Tytuł prototypu dla czytelnika bez sesji** (`_public_titles`) jest maskowany ponownie w całości przed cięciem (`redact(whole)`). Zastrzeżenie: `prototype_title` zwija białe znaki po masce, więc sekret z nową linią, tabulatorem albo podwójną spacją, ustawiony po wypełnieniu pamięci tytułów, nie zostanie dopasowany przed wygaśnięciem okna (30 s).
- **Strażnik AST zakresu** (`test_only_the_one_shot_commands_and_one_server_request_open_the_scope` w `tests/test_skillsync_status_open_plan.py`) przypina listę funkcji otwierających zakres: komendy jednorazowe (`cmd_show`, `_cmd_show`, `_cmd_tests`, `_cmd_status`) i `Handler._status_answer`. W `dashboard/http.py` wolno dokładnie jedno otwarcie, w `_status_answer`. Test zabrania aliasów importu i nazwy `secrets_scope` poza ciałem funkcji, więc alias przez przypisanie na poziomie modułu albo klasy też jest błędem.
- **Windows:** wynik `_environment_secrets()` zostaje w pamięci procesu także między zapytaniami (`_SECRETS_MEMO`, blok środowiska w `_ENVIRONMENT_BLOCK`), póki nie zmienią się `os.environ` i `redact.env`; zakres tego nie zmienia.

Testy maskowania nie mogą mieć w środowisku prawdziwych sekretów: [lekcja](lessons/asercje-na-obiektach-zakresu-wypisuja-sekrety.md).

**Dziennik procesu Kokpitu jest maskowany w ujściu.** Linie, które serwer `dashboard serve` pisze w czasie pracy, przechodzą przez maskę `common.redact` w ujściu, nie w pojedynczych wywołaniach: funkcja `log` w `dashboard/http.py` (także `log_limited` i magazyny sesji), strumień logu wbudowanego serwera prototypów (linie i traceback błędu wewnętrznego), `handle_error` serwerów HTTP procesu (gniazda strony, gniazdo TLS tożsamości zespołu i gniazdo originu prototypów: wyjątek, który wyszedł z obsługi zapytania, idzie z tracebackiem przez `log`, nie przez `traceback.print_exc` biblioteki standardowej) oraz ostrzeżenie startu w `dashboard/token.py`. Tekst wyjątku trasy (`error <trasa>: …`) trafia do stderr już po masce. Format linii i odpowiedzi HTTP się nie zmieniły. Ryzyko szczątkowe:

- tekst przepuszczony przez `repr` (`{exc!r}`, a w tracebacku także `str(KeyError)` i nazwa pliku w `str(OSError)`): sekret ze znakami, które `repr` zapisuje jako sekwencję ucieczki (`\`, `'`, nowa linia, znaki spoza ASCII), ma w logu inną postać niż w środowisku, więc maska go nie dopasuje;
- sekret krótszy niż 8 znaków nie jest maskowany, jak w całym rdzeniu;
- samodzielny `skillsync prototype serve` (osobny proces, moduł bez importów z rdzenia) nie maskuje swojego logu;
- poza ujściami serwera zostają bez maski: komunikaty jednorazowych komend (`dashboard serve` dołączające zakładkę do działającego serwera, błąd parsera `skillsync`), domyślny traceback wyjątku, który zakończy proces albo wątek poza obsługą zapytania (Python bez `sys.excepthook` i `threading.excepthook` rdzenia), oraz na Windows ostrzeżenia `security/winacl.py`.

**Co widzi czytelnik bez sesji** (także sesja, która musi zmienić hasło, i zawsze gniazdo odczytu):

- Na Kokpicie (`/api/status`, `/api/tabs`, `/api/history`, `/api/plans`) odpowiedź ma tylko klucze główne z listy dozwolonych (nowy klucz nie jest publiczny, dopóki ktoś go tam nie dopisze; zob. `dashboard-contract.md`), a adres sesji agenta (`--session-url`, `session.url`) jest tylko dla zalogowanych. Adresy e-mail zastępuje etykieta `uczestnik` albo pseudonim konta, ścieżki bezwzględne stają się nazwami katalogów albo ścieżkami względem kopii roboczej (katalog domowy: `~`; to heurystyka na tekście: ścieżka spoza kopii roboczych i katalogu domowego przyklejona do litery, cyfry albo znaku takiego jak `.`, `)`, `*` czy `#` zostaje, zob. `dashboard-contract.md`), a w czekaniu nie ma loginu; sformatowany HTML zostaje tylko tam, gdzie nie było czego ukryć, inaczej jest zamaskowany zwykły tekst (zob. `dashboard-contract.md`). Treść dokumentów (`/api/doc`) i wyniki testów są jawne, w tym to, co wypisały testy.
- Na originie prototypów operacje komentarzy są budowane z białej listy pól (pseudonim zamiast loginu i imienia, bez `cid`, `importedAuthor` i nieznanych kluczy), `prototype.json` ma pięć pól bez ścieżek bezwzględnych, pytania do eksperta są podglądem z pseudonimami, a dzienniki `comments.json`, `questions.json` i ich kopie nie są serwowane jako pliki. Nie są też serwowane zapasy i kopie plików (w dowolnym miejscu, także katalogi: `*.bak`, `*.orig`, `*.old`, `*.rej`, `*.save`, `*.backup`, `*.swp`, `*~`, `#…#`, `plik.json-old`, `plik.html copy`), kopie `prototype.json` obok oryginału (`prototype (1).json`, `Copy of prototype.json`) ani żaden `prototype.json` poza katalogiem prototypu i zamrożonej iteracji. To reguła po nazwie pliku: kopia o innej nazwie (np. `index 2.html`, `notatki-stare.json`) jest zwykłym plikiem prototypu i jest jawna, więc nie trzymaj w katalogu prototypów niczego, czego nie mają czytać wszyscy w sieci.
- Origin prototypów słucha tam, gdzie strona, więc widzi go ten sam krąg w sieci. Zalogowany czytelnik widzi to co dotąd. Samodzielny `prototype serve` nie redaguje widoku.

**Limity serwera logowania** (Kokpit i `prototype serve`):

- Za zaufanym proxy źródło limitu prób to ostatni adres spoza listy proxy ze **wszystkich** linii `X-Forwarded-For` po kolei (klient może dodać własną linię przed tą od proxy).
- Tam, gdzie konto nie może się zalogować (konto `approver` z hasłem do zmiany poza originem Kokpitu; z `--allow-plain-login` zwykłe HTTP dla kont, których ta flaga nie wpuszcza; bez flagi zwykłe HTTP odmawia przed sprawdzeniem hasła i niczego nie liczy), dobre hasło liczy się jak próba: nie czyści licznika, kończy się na tym samym limicie (429) i podnosi alert konta `approver`. Ryzyko pozostające: odpowiedzi są różne (403 z drogą do logowania dla dobrego hasła, 401 dla złego albo nieznanego adresu, bez ujawniania, które adresy są kontami), więc w ramach limitu taki kanał odróżnia dobre hasło od złego.
- Ciało żądania tras logowania (`/_api/v1/login`, `logout`, `password`, `handoff` i `POST /_handoff`) ma jeden limit czasu na całość (10 s): klient wysyłający po bajcie nie przedłuża go i dostaje 408 `body_timeout`.
- Hasło ma co najmniej 1 znak (puste jest odrzucane), bez wymagań co do rodzaju znaków i bez osobnego progu dla `approver`; to samo w CLI, w `prototype serve` i na stronie, bo plik kont jest wspólny. Siłę hasła zastępują: PBKDF2 (600 000 iteracji), limit prób wyżej, logowanie hasłem tylko lokalnie albo przez TLS i hasło `approver` wpisywane w terminalu. Krótkie hasło konta, które loguje się z sieci (`--allow-plain-login`, TLS), zgadnie się w ramach limitu szybciej: to decyzja właściciela.
- `run/audit.jsonl` ma limit rozmiaru (5 MiB); pełny plik staje się `audit.jsonl.1`, zostają cztery starsze (`.1`–`.4`), najstarszy znika. Pola tekstowe są przycinane do 300 znaków, a linie odmów (`consent_refused`, `login_refused`, `login_limited`, `password_refused`) jednego źródła są ograniczone do 120 na minutę (reszta liczona w `suppressed`); zgody nie są pomijane. Ryzyko, które zostaje: nawet jedno źródło może w ciągu kilku do kilkunastu godzin (szacunek) zapełnić audyt odmowami i wypchnąć starsze wpisy, także zgody, a wiele adresów (np. wielu sieci IPv6) robi to szybciej, więc audyt, który ma przetrwać, trzeba kopiować poza maszynę. Gdy odłożenie się nie udaje (np. na Windows plik trzyma inny program), serwer dopisuje dalej do dwukrotności limitu, a potem traktuje audyt jako niedostępny, więc zgody są odrzucane (503 `audit_unavailable`), a konto `approver` się nie zaloguje. Narzędzie zbierające audyt powinno czytać także starsze pliki. Limit czasu nie obejmuje linii żądania i nagłówków (limit 30 s na odczyt) ani ciał tras zapisu zalogowanych kont.

### Hasło `approver` na originie makiet: przyjęte ryzyko

Konto z rolą `approver` loguje się hasłem na originie prototypów bez Kokpitu obok (`prototype serve`, `dashboard serve --single-origin`) i ma tam swoje pozostałe role (konto z samym `approver` działa jak `commenter`). Skrypty prototypów (często pisane przez agenta) mają ten sam origin co formularz logowania.

**Decyzja właściciela (2026-12-05).** Zgłoszenie: „Nie wiem dlaczego jeśli jestem approwerem, nie mogę zalogować się do makiet, te dwie role nie powinny się wykluczać.” Po przedstawieniu ryzyka (skrypt makiety przechwytuje hasło `approver`, którym potem da się zgodę na Kokpicie) właściciel wybrał: „3: hasło approvera na makietach”.

**Co zostaje otwarte:**

- Skrypt prototypu może odczytać hasło z okna logowania w makiecie albo z `/_login` (ramka, okno, podmiana `fetch`) i podstawić własny formularz. Wpisywanie hasła `approver` na tym originie wygląda przy tym normalnie.
- Autouzupełnianie menedżera haseł może wypełnić ukryte pole, jeśli hasło zapisano dla tego adresu (niektóre menedżery dopasowują sam host, bez portu; niesprawdzone).
- Przechwyconym hasłem da się zalogować na Kokpicie (lokalnie albo przez TLS; `curl` podrobi `Origin`) i dać `GO plan`, `GO implement`, `CP` i `READY`. Sesja Kokpitu nie wygasa.

**Co ogranicza skutki:**

- Sesja spoza originu Kokpitu nigdy nie ma `approver`: sama nie daje zgód, nie widzi, kto je dał, ani alertów logowań. Role makiet działają normalnie (akceptacja ekranów, a dla `acceptor` i `developer` także przywrócenie ekranu i zdjęcie znacznika pisania), więc skrypt może ich użyć w imieniu zalogowanego. Przy `--single-origin` akceptacja, przywrócenie i zdjęcie znacznika są odrzucane (403 `approvals_disabled`).
- Konto `approver` z hasłem do zmiany nie loguje się poza Kokpitem (403 `approver_login_elsewhere` z `passwordChangeRequired`), a zmiana hasła takiego konta działa tylko na Kokpicie albo przez `skillsync prototype user passwd <projekt> <e-mail> --password-prompt`: nowego hasła nie wpisuje się na originie makiet.
- Po zwykłym HTTP z sieci `approver` się nie loguje (także z `--allow-plain-login`). Origin prototypów odmawia rejestracji service workera.
- Ślad: udane logowanie jest w `run/audit.jsonl` (`event: login`, `origin: proto`) i w logu serwera, a start serwera i strona `/_login` ostrzegają. Ślad niczego nie blokuje, Kokpit go nie pokazuje, a okno logowania w makiecie nie ma uwagi. Serwer bez katalogu na audyt (samodzielne `prototype_server.py serve`) nie wpuszcza `approver` wcale (403 `approver_login_elsewhere`) i mówi to przy starcie; użyj `skillsync prototype serve`.

**Zalecenie:** trzymaj `approver` na osobnym koncie, którego hasła nie wpisujesz na makietach. Gdy podejrzewasz przechwycenie: zmień hasło (`skillsync prototype user passwd <projekt> <e-mail> --password-prompt`), zakończ sesje (`skillsync prototype user logout`) i przejrzyj zgody w `approvals.jsonl` i audycie.

CSP, `frame-ancestors`, COOP czy `autocomplete="off"` na `/_login` nie są stosowane jako ochrona przed skryptem makiety: hasło wpisuje się też w oknie wewnątrz makiety, gdzie skrypt ma pełny dostęp.

### Trwałe sesje Kokpitu

Sesja Kokpitu (`dashboard serve`) nie wygasa z czasu ani z bezczynności, także sesja `approver`, sesja z linku logowania i sesja przekazana na origin prototypów; przeżywa restart i działa na każdym serwerze i porcie strony tego projektu. Samodzielny `prototype serve` i `dashboard serve --single-origin` trzymają sesje w pamięci jak dotąd (12 h bezczynności, 7 dni; `approver` 2 h bez zapisu, 12 h).

- **Magazyn:** `<katalog pliku kont>/sessions/`, katalog 0700 (właściciel, nie dowiązanie; na Windows ACL tylko użytkownika, SYSTEM i administratorów, nadawany przy tworzeniu) z własnym `.gitignore` (`*`). Plik na sesję, 0600, zapis atomowy; nazwa to SHA-256 tokenu, w środku konto, SHA-256 skrótu hasła, origin (`page`/`proto`), `via` (`link`, `handoff` albo brak), token CSRF, czas utworzenia i skrót sesji nadrzędnej. Tokenu ani skrótu hasła nie ma na dysku. Identyfikator w nazwie ciasteczka i w prefiksie tokenu jest stały dla projektu (skrót ścieżki magazynu), a nie losowy na proces.
- **Odczyt jest ścisły i domyka się odmową:** brak pliku, dowiązanie, cudzy właściciel, szerszy tryb, więcej niż jedno dowiązanie twarde, rozmiar ponad 4 KiB, nieznany albo brakujący klucz, zły typ, sesja przekazana spoza originu prototypów albo bez sesji nadrzędnej: brak sesji, bez błędu 500. Na Windows odczyt nie sprawdza ACL pliku (tylko katalog przy tworzeniu). Każde żądanie czyta plik sesji, więc wylogowanie, zmiana hasła i `prototype user logout` z innego procesu działają od następnego żądania. Sesja jest ważna tylko przy zgodnym skrócie hasła konta z pliku kont, a role czyta się przy każdym żądaniu (odebranie `approver` odbiera zgody od razu). Origin sesji jest ścisły: sesja originu prototypów (także przekazana, z zawężonymi rolami) nie otwiera strony i odwrotnie, a jej ciasteczko ma inną nazwę.
- **Co sesję kończy:** wylogowanie (usuwa plik; gdy usunięcie się nie uda, odpowiedź to 503 `logout_failed` z wpisem w logu, nigdy 204, i sesja trwa), zmiana hasła (na stronie, `prototype user passwd`, `user roles` z nowym hasłem `approver`), usunięcie konta i `prototype user logout` (bez zmiany hasła). Sesja przekazana kończy się z sesją strony, z której ją przekazano. Na konto przypada najwyżej 50 sesji (kolejność usuwania nadmiaru na końcu punktu). Odczyt sesji niczego nie usuwa; pliki nieważne (konto usunięte, inne hasło, uszkodzone, osierocone sesje przekazane, nadmiar ponad limit) usuwa start serwera, ale tylko gdy plik kont da się przeczytać: brak pliku kont blokuje logowanie bez kasowania sesji, a po jego przywróceniu sesje działają. Zapis sesji, który się nie uda, kończy logowanie odpowiedzią 503 `session_unavailable`. Nowe logowanie (hasłem albo linkiem) najpierw kończy starą sesję przeglądarki; gdy jej pliku nie da się usunąć, logowanie kończy się 503 `logout_failed`, a link logowania nie zostaje zużyty (sprawdzany jest bez zużycia, zużywa go dopiero udane zakończenie starej sesji). `prototype user logout` kończy się błędem także wtedy, gdy któregoś pliku sesji nie da się przeczytać (może należeć do konta) albo jest ich więcej, niż obejmuje jedno przejrzenie katalogu. Ponad limit 50 sesji konta najpierw odchodzą najstarsze sesje przekazane na origin prototypów, a dopiero gdy ich zabraknie, najstarsze sesje strony; nigdy sesja właśnie utworzona ani sesja strony, od której zależy nowa sesja przekazana.
- **Przyjęte ryzyko (decyzja właściciela, Q2 i Q3):** link logowania może wydać każdy lokalny proces tego użytkownika, a uzyskana sesja nie wygasa, przeżywa restart i działa na wszystkich serwerach strony projektu; kończy ją zmiana hasła, usunięcie konta, wylogowanie albo `prototype user logout`. Skradzione ciasteczko działa bez końca do jednego z tych zdarzeń. Proces tego samego użytkownika może też podłożyć plik sesji (także konta `approver`), bo zna skrót hasła z pliku kont: granicą zaufania jest konto systemowe, jak dla pliku kont i katalogu `run/`. Granica zależy więc od poufności `users.json`: kto przeczyta plik kont (np. na Windows na FAT/exFAT albo udziale sieciowym bez ACL, gdzie ograniczenia dostępu nie da się ustawić), a może pisać w katalogu sesji, podrobi sesję każdego konta. Powrót do starszej wersji ignoruje magazyn, a ponowna aktualizacja ożywia sesje, które w międzyczasie nie zostały zakończone (zmiana hasła po drodze je unieważnia).
- **Granica ciasteczka:** przeglądarka wiąże ciasteczko z nazwą hosta, nie z portem, więc ta sama nazwa na innym porcie strony tego projektu ma tę samą sesję, a `localhost` i `127.0.0.1` wymagają osobnego logowania. Origin prototypów pod tą samą nazwą hosta dostaje ciasteczko strony w żądaniach, ale nie otwiera nim sesji (inna nazwa i inny origin w pliku), a skrypt prototypu go nie odczyta (`HttpOnly`).

## Tożsamość właściciela Kokpitu (bez hasła)

Przeglądarka tego komputera sparowana raz w terminalu (`skillsync identity pair`) daje na Kokpicie sesję z rolami `developer` i `approver` bez loginu i hasła, we wszystkich projektach. Jest to droga obok kont: hasła i konta działają, a sesja hasłowa w tej samej przeglądarce ma pierwszeństwo. Polecenia: [cli](cli.md#tożsamość-właściciela-identity), trasy i pola: [dashboard-contract](dashboard-contract.md#tożsamość-właściciela).

**Kiedy sesja właściciela działa.** Sprawdzane przy każdym żądaniu, także przy odczycie: serwer trzyma `[::1]` na portach wszystkich swoich gniazd; gniazdo strony (nie gniazdo odczytu i nie origin prototypów); bez `--single-origin` i `--trust-proxy`; kontekst lokalny (połączenie z pętli zwrotnej, żadnego nagłówka pośrednika, `Host` loopbackowy; `--allow-remote-approvals` i TLS tego nie poszerzają); `Sec-Fetch-Site` pusty, `none` albo `same-origin`; dokładnie jedno ciasteczko sesji tego serwera; parowanie nadal jest w magazynie. Trasy `/_identity/*` wymagają ponadto `Host` równego `skillsync.localhost:<port>`, a `POST` także `Origin` równego `Host`, `Sec-Fetch-Site: same-origin`, `X-Status-Board: 1` i JSON. Skrypt prototypu z osobnego originu nie przechodzi kontroli `Origin` i `Sec-Fetch-Site`.

**Co przeglądarka i dysk trzymają.** Poświadczenie właściciela: ciasteczko `skillsync_owner`, `HttpOnly`, `SameSite=Strict`, `Path=/_identity/`, 400 dni; w magazynie tylko skrót SHA-256. Sesja: ciasteczko `skillsync_id_<serverId>` (`Path=/`), 15 minut bez odnowienia (odnawia tylko `POST /_identity/session`; strona robi to co 10 minut), najdłużej 12 godzin. Magazyn to katalog `identity` obok configu maszyny (0700, pliki 0600; na Windows ACL użytkownika, SYSTEM i administratorów). Katalog albo plik z szerszymi prawami, cudzym właścicielem, dowiązaniem albo nieznanym ACL oraz plik uszkodzony nie dają żadnej tożsamości. Parowania i odmowy trafiają do `identity/audit.jsonl` (bez tokenów i poświadczeń), a zgoda właściciela ma w `approvals.jsonl` pole `identity: owner` i `by: id:owner`.

**Przyjęte ryzyko: przejęcie ciasteczka.** Przeglądarka wiąże ciasteczko z nazwą hosta, nie z portem. Inny serwer na tym komputerze (serwer deweloperski aplikacji, proces agenta, proces innego użytkownika), który skłoni przeglądarkę do wejścia pod `skillsync.localhost` i ścieżkę `/_identity/`, dostanie poświadczenie właściciela i może nim dawać `GO` i `CP` we wszystkich projektach, aż do `skillsync identity unpair`. Ciasteczko sesji ma `Path=/`, więc wycieka łatwiej niż poświadczenie (żyje najdłużej 12 godzin i tylko na serwerze, który je wydał). Ograniczenia: osobna nazwa (zwykłe serwery pod `localhost` i `127.0.0.1` tych ciasteczek nie dostają), wąski `Path` poświadczenia, licznik parowań, sesji i ostatnie użycie na Kokpicie i w `identity show`. Żadne z nich nie zatrzyma celowego napastnika.

**Reguła `[::1]` i sonda: co chronią, a co nie.** Przeglądarka otwiera `skillsync.localhost` zwykle najpierw na `[::1]`. Dlatego serwer na komputerze z włączoną tożsamością zajmuje `[::1]` na swoich portach (na Windows wszystkie gniazda na wyłączność), a gdy się nie da, nie wydaje ani nie przyjmuje sesji. `identity pair` wydaje token tylko serwerowi, który w pliku stanu deklaruje `identityIpv6: true`, i sprawdza, że pod nazwą na `127.0.0.1` i `[::1]` odpowiada serwer o tym samym `serverId`. Gdy na `[::1]` nic nie słucha, sonda tego nie odrzuca: opiera się wtedy na deklaracji `identityIpv6` z pliku stanu i odpowiedzi na `127.0.0.1`. Chroni to przed przypadkowym programem na tym porcie. Nie chroni przed wrogim: `serverId` jest publiczny w `/healthz`, plik stanu zapisze każdy proces tego użytkownika, inny port nie jest sprawdzany, a po zatrzymaniu Kokpitu port może zająć ktokolwiek.

**Agent na tym komputerze.** Wymóg terminala w `identity pair` chroni przed przypadkowym i łatwym obejściem, nie przed celowym działaniem: proces tego samego użytkownika może otworzyć pseudoterminal albo wprost dopisać parowanie do magazynu. Tak samo jak przy plikach sesji kont granicą zaufania jest konto systemowe.

**Katalog nadrzędny i listy ACL.** Sprawdzane są katalog `identity` i jego pliki, nie katalog nadrzędny (config maszyny). Kto może w nim pisać, może podmienić cały katalog tożsamości, także między sprawdzeniem a usunięciem w `unpair`; katalog configu nie może być zapisywalny dla innych. Rozszerzone listy ACL na macOS nie są sprawdzane (tylko tryb pliku).

**Blokada parowania i odzyskanie.** Po 5 błędnych tokenach w ciągu 10 minut Kokpit odmawia każdego parowania (429 `pair_limited`, poprawny token nie jest wtedy zużywany) do końca okna. Licznik jest w pamięci procesu, więc pomaga restart Kokpitu; potem `skillsync identity pair`. Gdy magazyn jest uszkodzony albo niebezpieczny: `skillsync identity show` mówi dlaczego, `skillsync identity unpair` usuwa parowania, potem parujesz ponownie. Gdy podejrzewasz przejęcie ciasteczka: `skillsync identity unpair` i przegląd zgód z `identity: owner` w `approvals.jsonl`.

**Przeglądarki.** Sprawdzone w próbie: Chrome na Linux, macOS i Windows oraz Firefox na Linux otwierają `skillsync.localhost` i trzymają ciasteczko po restarcie. Edge (oparty na Chromium) oraz Firefox na macOS i Windows nie były sprawdzone w przeglądarce. Safari nie otwiera tej nazwy i zostaje przy haśle. Zalecenie: chroń konto systemowe i profil przeglądarki hasłem albo PIN-em; skillsync tego nie wymusza.

## Tożsamość zespołu (certyfikat klienta, Kokpit przez TLS)

Wdrożenie i procedury: [team-identity](team-identity.md). Tu granice zaufania.

| Granica | Zachowanie |
|---|---|
| gniazdo | osobny port (`dashboard.identity.tls`) z TLS 1.2 i nowszym, `CERT_OPTIONAL`; certyfikat obcej CA, wygasły, bez `clientAuth` albo spoza `nameConstraints` przerywa handshake. Startuje tylko, gdy `team: true` jest w manifeście i w configu maszyny, a poświadczenia serwera przechodzą kontrolę (inaczej `serve` BLOCKED, nigdy powrotu do HTTP na tym porcie) |
| tożsamość | wyłącznie SHA-256 certyfikatu w DER, obecny w rejestrze `identity/team.yaml` zatwierdzonej rewizji warstwy organizacji (dokładnie jedna warstwa `org`); CN, SAN i e-mail nie są tożsamością |
| bramka sesji | każdy odczyt danych (także `GET`) wymaga w TYM żądaniu żywej sesji `cert` z odciskiem połączenia równym odciskowi sesji i obecnym w rejestrze; rejestr nieczytelny albo niezatwierdzony odmawia wszystkim |
| zgody | GO, CP i READY tylko z rolą `approver` z rejestru, z tokenem CSRF i ścisłym `Origin`; `developer` albo brak roli to 403 |
| ciasteczko | `__Host-skillsync_id_<serverId>`: `Secure`, `HttpOnly`, `SameSite=Strict`, `Path=/`, bez atrybutu `Domain` |
| wyłączone na gnieździe | link logowania, ramka, przekazanie sesji, prototypy, hasło i strumień `/events` (404 `tls_path_off`) |
| hasło właściciela | zostaje na portach HTTP pętli zwrotnej; gniazdo TLS go nie niesie |

**Ryzyko rezydualne** (opisane w [team-identity](team-identity.md#znane-zachowania-i-ryzyka-rezydualne)): wylogowanie nie blokuje ponownego wystawienia sesji tym samym certyfikatem (przeglądarka przedstawia go od razu); limit 32 równoległych handshake'ów bez limitu na adres (zajęcie slotów w sieci lokalnej na czas limitu handshake'u, 3 s); CA bez listy e-mail nie ogranicza adresów (tożsamość i tak z odcisku); brak HSTS; klucz serwera bez hasła na dysku Kokpitu (0600); Windows i macOS (ACL, LibreSSL) niesprawdzone; `.p12` z `identity export` ma 3DES i MAC SHA-1 (format dobrany pod Keychain macOS), więc jego ochrona zależy od siły hasła. Okno wyboru certyfikatu w przeglądarce pokazuje wszystkie certyfikaty użytkownika, bo serwer nie wysyła nazw CA.

## Błędy trackera (`skillsync tracker`)

Błąd połączenia albo odpowiedzi wbudowanego sterownika (`github`, `jira`, `azure`) daje `BLOCKED` ze stałym komunikatem, bez tracebacku. Sterownik zamienia taki błąd na wyjątek niosący tylko nazwę klasy błędu, kod HTTP, informację o przekroczeniu czasu albo stały komunikat sterownika (`summary`), bez treści odpowiedzi, nagłówków i adresu, bo serwer albo pośrednik może odesłać w niej nagłówek `Authorization`. Granice: udana odpowiedź nie jest maskowana pod kątem tokenu ponad zwykłe czyszczenie raportu, a wyjście adapterów uruchamianych jako komendy należy do tych komend.

## Zgłoszenia do trackera (`skillsync feedback`)

`feedback send` wysyła treść do trackera właściciela warstwy tylko po skanie wycieków (tożsamości innych warstw i znane kształty sekretów; wynik ma poziom pokrycia, `generic` nie sprawdza nazw klientów) i po zgodzie związanej z `sha12` dokładnej treści podglądu: zmiana treści unieważnia zgodę. Zgodę wyraża tylko użytkownik (słowo `WYŚLIJ <sha12>` albo przycisk na Kokpicie), a w sesji karty `send` i `approve` odmawiają. To guardrail przeciw pomyłce, nie granica bezpieczeństwa: granicą zaufania jest maszyna, a podgląd człowieka pozostaje główną kontrolą. Szczegóły i granice: [domain/feedback-channel](domain/feedback-channel.md).

## Weryfikacja UI (`ui-verify`)

- **Dekoder PNG odrzuca bomby dekompresyjne** przed dekodowaniem: bufor ponad 64 MiB, pierwszy chunk inny niż IHDR o długości 13, drugi IHDR, wymiar zerowy, ponad 16384 px na bok albo 50 Mpx, obraz z przeplotem Adam7, nieprawidłowy lub powtórzony chunk PLTE i ponad 100000 chunków kończą się kodem wyjścia 2 (`ImageLimitError`).
- **`capture --allow-trace` zapisuje artefakty z danymi wrażliwymi**: `trace.zip` i `storageState.json` mogą nieść wartości pól formularza, hasła, nagłówki, ciasteczka i tokeny. Pliki mają tryb 0600 (POSIX), a `<outDir>/.gitignore` je wyłącza, gdy żaden `.gitignore` jeszcze nie istnieje. Maska wyjścia ich nie obejmuje (`trace.zip` i PNG nie są maskowane, `storageState.json` tylko dla znanych wartości sekretów), więc brak znanego sekretu niczego nie dowodzi; nie commituj ich i nie wysyłaj poza maszynę.
- Werdykty, kody wyjścia i granice dowodu: [domain/ui-verify-werdykty-i-granice](domain/ui-verify-werdykty-i-granice.md).
