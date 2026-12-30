---
name: agent-runtime-pitfalls
description: Potwierdzone pułapki środowiska agentów (zsh, scratchpad, procesy w tle, npm, testy Django/Angular, dowody, worktree) i jak ich unikać. Czytaj przed skryptami i testami.
---

# Pułapki środowiska pracy agentów

Każda reguła wynika z rzeczywistej awarii. Gdy reguła przestaje
pasować do środowiska, popraw ją tutaj zamiast obchodzić.

## Powłoka (zsh użytkownika z aliasami)

- **`cp`, `mv`, `rm` mogą być aliasami z `-i`.** Polecenie pyta „nadpisać?” i w skrypcie
  bez terminala czeka w nieskończoność. W skryptach podumysłów używaj `command cp -f`,
  `command mv -f`, `command rm -f` (dwie powłoki wisiały na
  `cp -i` przy przywracaniu pliku z kopii po teście mutacyjnym).
- **`ls` może być aliasem do `lsd`** z kolorami i ikonami — wynik nie nadaje się do
  parsowania. Do list plików używaj `command ls -1`, `find` albo `git ls-files`.
- **zsh nie dzieli niecytowanych zmiennych na słowa.** `env $ENV cmd` (gdy
  `ENV="A=1 B=2"`) przekazuje jeden argument, a `${3:+--opcja "$3"}` daje jedno słowo
  `--opcja tekst` — polecenie dostaje zły argument i pada albo cicho ignoruje opcję
  (`az boards work-item update` z komentarzem się nie wykonał,
  a `env $ENV` nie ustawił zmiennych). Zmienne środowiskowe podawaj wprost przed poleceniem,
  opcje opcjonalne buduj w tablicy (`args=(--opcja "$x"); cmd "${args[@]}"`) albo użyj
  `${=VAR}` świadomie. To samo w pętlach: `for x in "a b"; do set -- $x` nie rozbija `x`
  (brak `SH_WORD_SPLIT`); pisz `set -- ${=x}` albo osobne wywołania (`skillsync claim` zwracał BLOCKED przy poprawnych danych).
- **Kontrola bezpieczeństwa hosta potrafi odrzucić polecenie z rozwinięciem właściwym tylko dla zsh**, zanim się wykona.
  Przepisz je na jawne argumenty, które kontrola potrafi odczytać. Gdy odmowa dotyczy samej operacji, a nie zapisu
  polecenia, nie obchodź jej, tylko zgłoś użytkownikowi.
- **`command` to builtin powłoki — `xargs` go nie uruchomi** (`xargs: nie udało się
  uruchomić polecenia 'command'`); aliasy i tak nie działają w `xargs`, więc podawaj ścieżkę
  bezwzględną: `xargs -0 -I{} /usr/bin/cp --parents {} <cel>/` (skutek: snapshot
  worktree bez nowych plików).
- **Niecytowany glob w argumencie kończy polecenie w zsh** (`grep --include=*.cs …` →
  `no matches found`, polecenie się nie wykonuje). Cytuj: `--include='*.cs'`, `'*.md'`.
- Testy mutacyjne (celowe psucie pliku) zawsze kończ przywróceniem przez `git checkout --
  <plik>` albo `command cp -f`, a przed commitem sprawdź `git diff`. Kopie robocze mutacji
  (skrypty, podumysły) zapisuj w scratchpadzie lub katalogu worktree, nigdy wprost w `/tmp`:
  kopia `prototype.py` w `/tmp/x` wywróciła test Skillsync, który zakłada brak `/tmp/x`
  (`tests/test_skillsync_knowledge_init.py:97`).
  Gdy przywrócenie zawiesi się (`cp -i`) albo skrypt zostanie przerwany, **mutant zostaje na dysku**:
  przed dalszą pracą porównaj plik z kopią (`diff -q`) lub `git diff`, nie zakładaj stanu wyjściowego.
- **zsh: `=====` jako argument i backticki w `echo "…"`.** Napis zaczynający się od `=` (np. separator `echo =====` albo `print ======`) zsh rozwija jak `=polecenie` i kończy się błędem `not found` (zsh zdejmuje pierwsze `=`); kolejne polecenia w łańcuchu `&&` się nie wykonują. W cudzysłowie `echo "…"` backticki wokół nazwy i `$(…)` wykonują komendę zamiast wypisać tekst (opis z nazwą polecenia w backtickach odpalił to polecenie). Separator pisz jako `printf '%s\n' '-----'` albo `echo '====='` w apostrofach, a tekst z backtickami podawaj w apostrofach lub przez `cat <<'E'`.
- **Powłoka MSYS (np. Git Bash na Windows) przepisuje argumenty wyglądające na ścieżki POSIX.** Argument zaczynający się od `/`
  (ścieżka w API, ścieżka na zdalnym serwerze, przełącznik narzędzia) dociera do natywnego programu jako ścieżka Windows. Wyłącz konwersję
  dla tego polecenia: `MSYS_NO_PATHCONV=1 <polecenie>` (Git Bash; w czystym MSYS2 `MSYS2_ARG_CONV_EXCL='*'`).

## Scratchpad i narzędzia sesji

- **Scratchpad sesji (`/tmp/claude-…/scratchpad`) znika przy restarcie lub wznowieniu
  sesji** — razem z narzędziami tam zainstalowanymi (`func`, `azurite`), logami i plikami
  roboczymi. Przed biegiem sprawdzaj narzędzia (`<narzędzie> --version`), a przed użyciem
  pliku jego istnienie: `az repos pr create --description "$(cat <plik>)"` z nieistniejącym
  plikiem utworzył PR z pustym opisem. Narzędzia potrzebne wielokrotnie
  instaluj w trwałym katalogu (np. `~/.local/share/agent-tools`) albo odtwarzaj na starcie.
  `/tmp` to tmpfs: awaria zasilania czyści naraz scratchpady wszystkich sesji. Dowody i kopie
  przebiegów trzymaj w repo (`.skillsync/runs/`, ignorowane) albo w worktree (po awarii przepadły scratchpady kart i dyspozytora, dowody przetrwały w
  `.skillsync/runs`).
- **chrome-devtools MCP łączy się z `127.0.0.1:9222`** i bez działającego Chrome zwraca
  `Could not connect to Chrome`. Uruchom go w tle na czas sprawdzenia:
  `google-chrome-stable --headless=new --remote-debugging-port=9222
  --remote-debugging-address=127.0.0.1 --user-data-dir=<katalog poza /tmp>`, a po sprawdzeniu
  zatrzymaj proces i sprawdź port (`ss -ltn`); dzierżawa przeglądarki obejmuje też port 9222.
  **Najpierw sprawdź, kto trzyma port** (`ss -ltnp 'sport = :9222'`). Jeśli 9222 na 127.0.0.1
  trzyma przeglądarka użytkownika, headless dostaje tylko `[::1]:9222`, a MCP steruje
  **prawdziwym Chrome użytkownika** (otwiera mu karty). Wtedy nie używaj MCP. Uruchom własny
  headless na innym porcie (np. 9333) i steruj nim przez CDP. Kart użytkownika nie ruszaj,
  a przypadkiem otwartą zamknij.
- **Zrzuty i odczyty przeglądarki rób w osobnym profilu bez rozszerzeń** (`--user-data-dir=<pusty katalog>`),
  a kolory weryfikuj z tokenów i computed styles (`getComputedStyle`), nie ze zrzutu. Rozszerzenie
  zmieniające motyw (np. dark mode) przekolorowuje stronę i fałszuje zrzuty, więc „zły kolor” bywa
  skutkiem rozszerzenia w profilu, a nie błędem strony. Profil użytkownika ma takie rozszerzenia.
- **`chrome --headless=new` ma minimalne okno 500 px.** Zrzuty i pomiary układu węższe niż 500 px (telefon 360-420 px,
  reguły `@media`/`@container` poniżej tej szerokości) kłamią: `--window-size=360,800` jest ignorowane, a `window.innerWidth` zostaje 500, więc
  breakpointy nie odpalają, a test wychodzi fałszywie zielony. Do 360 px używaj `chrome-headless-shell` (z cache playwright albo puppeteer,
  np. `~/.cache/ms-playwright/chromium_headless_shell-*/`) i potwierdź szerokość odczytem `window.innerWidth` przed pomiarem.
- **`python3 -m http.server` nie wyłącza cache przeglądarki.** Chrome serwuje wtedy stare
  `prototype.js`/CSS po zmianie pliku. Skutek to fałszywa czerwień albo fałszywa zieleń
  przy powtórnym teście. Przed pomiarem włącz `Network.setCacheDisabled({cacheDisabled: true})` przez CDP
  albo otwórz plik z parametrem `?v=<mtime>`.
- **Domyślny `node`/`npm` w powłoce bywa stary** (npm 16 z domyślnego aliasu nvm), a projekt
  wymaga Node 22 (`.nvmrc`). Ustawiaj PATH bezwzględnie w tym samym poleceniu:
  `PATH=$HOME/.nvm/versions/node/v22.<x>/bin:$PATH npm …` (`nvm use` nie przetrwa między
  wywołaniami narzędzia).
- **`python3` z PATH bywa pyenv bez potrzebnych modułów** — skrypty z PyJWT padają na
  brak `jwt`, a skrypty z `import yaml` potrafią paść na `No module named 'yaml'`.
  Skryptom testowym przekazuj `PYTHON=/usr/bin/python3` (Linux; najpierw sprawdź, czy ten
  Python ma potrzebne moduły). Maszyna główna użytkownika ma PyYAML także w pyenv 3.11.8, ale
  ten Python nie ma modułu `ssl`, więc `pip` nie pobierze z sieci; na innych maszynach nadal sprawdzaj.
- **Aktywne środowisko wirtualne zmienia interpreter wybrany po numerze wersji.** `python3.11` z PATH może wtedy być
  interpreterem ze środowiska, np. zbudowanym bez `ssl`: test się pomija i bieg trzeba powtórzyć. Przed biegiem testów
  podaj interpreter pełną ścieżką i zapisz w logu wynik `<python> -c 'import sys, ssl, yaml; print(sys.executable, sys.version)'`
  (błąd importu = zmień interpreter przed biegiem); pominięcie z braku modułu to `NOT_RUN`, nie zaliczenie.
- **`skillsync` uruchamiaj bezpośrednio** (shim uv ma własny interpreter, aktywny `.venv`
  projektu mu nie przeszkadza); nie wywołuj go przez `/usr/bin/python3`: przy instalacji uv
  systemowy Python nie widzi pakietu i kończy na
  `ModuleNotFoundError: No module named 'skillsync_workflow'`.
- **GUI/IDE uruchomione przez `systemd --user` (np. przywrócenie sesji KDE) nie ma PATH z rc
  powłoki** — brakuje m.in. `~/.local/bin`, więc rozszerzenie lub agent dostaje
  `spawn skillsync ENOENT`, a w terminalu wszystko działa. Rozpoznanie: rodzic procesu IDE
  (`ps -o ppid= -p <pid>`) to `systemd --user`, PATH jak w `systemctl --user show-environment`.
  Narzędzia z `~/.local/bin` wołaj przez ścieżkę bezwzględną albo PATH z dopisanymi na końcu
  katalogami zapasowymi (`~/.local/bin`, `~/bin`, `/usr/local/bin`); nie czytaj PATH z powłoki
  logowania — wykonuje rc i offline potrafi zawisnąć (lekcja
  `docs/lessons/path-hosta-z-systemd-user.md`).
- **`pgrep -f` i `grep` łapią własną powłokę**, gdy wzorzec jest w treści polecenia. Licz przez `pgrep -f '[w]zorzec' | wc -l` (nawias na pierwszej literze wzorca),
  a przynależność procesu do katalogu sprawdzaj w `/proc/<pid>/cwd`.
- **Zegar sesji rozjechany z maszyną.** Godzina „z głowy”, z kontekstu rozmowy albo ze znacznika w wiadomości bywa przesunięta o godziny (dryf rzędu +2 h w stanie przebiegu). Każdy czas wpisywany do planu, checkpointu, stanu lub raportu bierz z `date` (np. `date +%H:%M`, `date -Iseconds`) albo z źródła, które go podało; nie szacuj i nie przepisuj z poprzedniej wiadomości.

- **Glob i Grep nie widzą skilli dowiązanych do projektu.** Skille w `.claude/skills/` i `.github/skills/` to dowiązania (albo kopie) biblioteki, a narzędzia wyszukiwania hosta ich nie przechodzą, więc wynik „brak pliku” bywa fałszywy. `Read` po pełnej ścieżce pliku działa; listę i treść szukaj przez `command ls -1`, `find -L` albo `Read`.
- **Narzędzie edycji hosta zapisuje plik z mieszanymi końcami linii (CRLF/LF) w samym LF**, więc jedna drobna zmiana przepisuje końce w całym pliku i diff pokazuje każdy wiersz. Przy plikach z mieszanymi końcami linii sprawdź końce po edycji (`git diff --stat`, `file <plik>`) albo edytuj skryptem na bajtach, który sprawdza liczbę zamian.
- **Literał `\0` w skrypcie edycji na bajtach wstawia bajt NUL** do pliku tekstowego zapisywanego skryptem na bajtach (sekwencja znaków `\0` w tekście zamiany jest interpretowana jako NUL). Plik przestaje być tekstem, a diff i narzędzia go odrzucają. W `str.replace`/`bytes.replace` wystarczy surowy napis, ale szablon zamiany `re.sub` interpretuje `\0` także w surowym napisie (tam podwajaj odwrotny ukośnik), a po zapisie szukaj NUL (`grep -c -P '\x00' <plik>`).
- **PowerShell: here-string w cudzysłowie (`@"…"@`) traktuje backtick jako znak ucieczki.** Backtick przed literą `t` daje TAB, przed `a` BEL, a przed inną literą znika, więc markdown z inline code zapisany tą drogą traci backticki albo dostaje znaki sterujące (wykryto dopiero w review). Treść z backtickami zapisuj narzędziem do zapisu albo here-stringiem w apostrofach (`@'…'@`), a po zapisie sprawdź plik pod kątem znaków sterujących.
- **Dowiązanie (junction) `node_modules` do innego checkoutu nie izoluje instalacji zależności.** Skrypt budowania, który zawsze uruchamia instalację zależności, zainstaluje je przez dowiązanie w katalogu źródłowym, a przerwany zostawi go w stanie częściowym (`.staging`) dla wszystkich sesji. W świeżym worktree instaluj zależności lokalnie (albo pomiń krok instalacji, jeśli skrypt na to pozwala); dowiązanie dopuszczaj tylko dla katalogu, do którego narzędzia nie zapisują.
- **Interpreter z `uv run --with …` jest tymczasowy.** Zapamiętana ścieżka (np. `sys.executable`) znika po
  zakończeniu polecenia, a skrypt scenariuszy może dać puste kody wyjścia bez błędu. Gdy interpreter ma być wołany
  później, utwórz trwałe środowisko (`uv venv`, `uv pip install --python …`) i traktuj pusty kod wyjścia jako porażkę.
- **Zrzuty z narzędzi przeglądarki zapisuj w katalogu przebiegu.** Bez jawnej ścieżki albo ze ścieżką względną plik ląduje w katalogu
  roboczym narzędzia, często w korzeniu repo, skąd trafia do commita albo ginie. Podawaj ścieżkę bezwzględną pod `.skillsync/runs/<run-id>/`,
  a po sprawdzeniu zajrzyj do `git status`.
- **`python -I` ignoruje zmienne środowiskowe `PYTHON*`, także `PYTHONIOENCODING` i `PYTHONUTF8`.** Skrypt uruchomiony w trybie izolowanym
  wraca do kodowania systemowego i na Windows potrafi paść na `UnicodeEncodeError` mimo ustawionej zmiennej. Ustaw kodowanie w skrypcie
  (`sys.stdout.reconfigure(encoding='utf-8')`, tak samo `sys.stderr`) albo podaj opcję `-X utf8`.
- **`python -I` ukrywa też pakiety użytkownika.** Tryb izolowany włącza `-s`, więc moduł z `pip install --user` (np. PyYAML) nie
  importuje się, choć bez `-I` działa (zaobserwowane na Windows; opcja działa tak na każdym systemie). Własnemu, zaufanemu harnessowi
  wystarczy `-P -X utf8` (`-P`, od Pythona 3.11, nie dopisuje katalogu skryptu do `sys.path`, ale zostawia zmienne `PYTHON*` i pakiety
  użytkownika); przy danych niezaufanych zostaw `-I` i zainstaluj zależność w środowisku wirtualnym.
- **Podmiana `HOME` (na Windows `APPDATA`) w teście przenosi też bazę pakietów użytkownika**, więc podproces traci zależności z
  `pip install --user`. Przed podmianą odczytaj bazę (`python -c 'import site; print(site.getuserbase())'`) i podaj ją podprocesowi
  w `PYTHONUSERBASE`; z `-I` pakiety użytkownika i tak są wyłączone.

## Procesy

- **Szukaj procesów po katalogu roboczym, nie po wzorcu nazwy.** `pgrep -f` łapie własną
  powłokę, której wiersz poleceń zawiera szukany tekst (fałszywe alarmy), i pomija procesy
  o innej nazwie niż zgadnięta (karta szukała `sed -i`/`ng test`, a wisiał `cp -i`).
  Wzorzec: `for p in $(pgrep -f '<wzorzec>'); do echo "$p $(readlink /proc/$p/cwd) $(ps -o etime=,stat= -p $p)"; done`.
- **`cat > plik` bez przekierowanego wejścia czeka w nieskończoność na stdin**, polecenie
  przechodzi w tło po limicie czasu i zostaje wiszący `zsh -c …` z `cat`. Pliki zapisuj
  narzędziem do zapisu albo heredociem (`cat > plik <<'END'`). Sprzątając taki proces, zabij
  najpierw powłokę-rodzica, potem `cat` — samo zamknięcie `cat` pozwala powłoce wykonać
  resztę zaplanowanego polecenia (np. drugi raz tę samą edycję pliku).
- **Doraźny skrypt z pętlą `while` albo bez limitu pamięci potrafi zjeść całą pamięć stacji** (incydent: pętla
  bez zwiększenia indeksu w jednej gałęzi dopisywała do listy bez końca, proces urósł do kilkunastu GB poza
  `systemd-run`, OOM killer zabił go i zrestartował stację; skutek: utracone katalogi tymczasowe innych sesji).
  Skrypt zapisuj narzędziem do zapisu (nie heredoc z kodem pętlowym), preferuj pętle `for`/`enumerate` z
  jawną górną granicą i uruchamiaj `timeout 60 systemd-run --user --scope -q -p MemoryMax=1G python3 plik`.
  **Narzędzie Bash po limicie czasu nie zabija polecenia, tylko przenosi je w tło**: polecenie, które przeszło
  w tło po limicie, to sygnał do natychmiastowego `TaskStop` (albo kill po PID), nie do czekania.
- Kończ wyłącznie procesy uruchomione przez siebie, po PID, sprawdziwszy cwd i rodzica
  (`ps -o ppid=`). Nigdy `pkill`/`killall` wzorcem — zabija testy innych sesji.
- Długi bieg testów uruchamiaj w tle z logiem do pliku i `timeout`; kończ go dopiero po
  sprawdzeniu, że naprawdę wisi (stan `S` bez postępu w logu), a nie że trwa.
- **Łańcuch w tle nie może sam startować pomiaru czasu na współdzielonej maszynie.** `przygotowanie && pomiar` uruchamia pomiar bez
  sprawdzenia, czy maszyna jest wolna, także gdy tymczasem ruszył cudzy bieg. Zakończ łańcuch przed pomiarem, a pomiar uruchom
  osobnym poleceniem po odczycie procesów i obciążenia (w sesji z dyspozytorem po `LEASE GRANT`). Pomiar, który nałożył się na cudzy
  bieg, przerwij po własnym PID, odrzuć wynik i powtórz.
- **Raportuj PID procesu testów, nie wrappera.** `nohup`/`zsh -c` kończy się od razu i zostawia
  łańcuch `zsh -c` → `timeout` → `python -m pytest`; zgłoszony PID wrappera „nie istnieje”, a
  liczenie procesów wzorcem daje trzy „biegi” zamiast jednego (dwa razy PID
  wrappera, raz fałszywy alarm o trzech równoległych biegach). Podawaj PID z
  `pgrep -f 'venv/bin/python -m pytest'` i jego cwd.
- **Limit czasu długiego biegu bierz z pomiaru.** `timeout` ustaw na zmierzony czas poprzedniego biegu z zapasem;
  gdy pomiaru nie ma albo bieg nie mieści się w limicie narzędzia, podziel go na części (moduły) z osobnym logiem
  i kodem wyjścia. Po ucięciu limitem reszta jest `NOT_RUN`.
- **Bieg na Windows uruchomiony z sesji ssh może zginąć po rozłączeniu**, także przez `Start-Process`
  (zaobserwowane). Trzymaj sesję do końca biegu (`Wait-Process`) albo utwórz proces poza nią
  (`Invoke-CimMethod -ClassName Win32_Process -MethodName Create`). Po 1–2 minutach sprawdź procesy i przyrost logów;
  czekanie kończy się nie tylko na linii końcowej logu, ale też gdy procesy znikną.
- **Pętla czekająca na koniec zdalnego biegu nie może zależeć od kodu sprawdzenia znikającego artefaktu.** Po zwolnieniu
  zasobu pliki biegu znikają, polecenie przez ssh kończy się kodem 1 i pętla `until ssh …` nie wychodzi, więc zwolnienie
  zasobu się spóźnia. Zdalne polecenie ma kończyć się kodem 0 i wypisywać stan słowem (trwa, koniec, brak artefaktu);
  pętla wychodzi przy końcu i przy braku artefaktu, błąd ssh (kod 255) zgłasza po kilku próbach i ma górny limit czasu.
  Brak artefaktu bez logu z kodem wyjścia to nie zaliczenie.
- **Limit `perl -e 'alarm …; exec …'` przed `uv run` może nie przerwać biegu** (zaobserwowane na macOS: bieg trwał po
  upływie limitu). Limit sprawdź najpierw krótką próbą (kilka sekund i `sleep` w tym samym łańcuchu poleceń); gdy nie
  działa, użyj nadzorcy, który po czasie kończy całą grupę procesów, i potwierdź po PID-ach, że nic nie zostało.

## Trwałe usuwanie i hook ochronny

- **Do kosza, nie na stałe.** Zamiast `rm -r`, `command rm -rf`, `git clean -fd` i `git worktree remove --force` używaj `trash -- <ścieżki>`
  albo `git worktree remove <ścieżka>` (bez `--force`; brudny worktree zgłoś użytkownikowi). Katalogi tymczasowe, scratchpad i katalogi
  odtwarzalne (`node_modules`, `__pycache__`, `dist`, `build`) usuwasz zwykłym `rm -r`.
- **Hook `guard-commands.py` odmawia reszty** (projekty ze skillem `feature` lub `dispatch`) i podaje gotową komendę kosza. To siatka
  przeciw pomyłce, nie zakaz: gdy trwałe usunięcie jest naprawdę potrzebne, **zapytaj użytkownika w oknie wyboru** (AskUserQuestion),
  a po zgodzie powtórz komendę z prefiksem `SKILLSYNC_GUARD_EXCEPT='<powód i cytat zgody>' <komenda>`. Hook dopisze wiersz do
  `.skillsync/hook-exceptions.jsonl` (komenda, czas, powód). Prefiks dopisujesz tylko po zgodzie; podumysł zgłasza sprawę sesji głównej. Prefiks przy `bash -c '…'` obejmuje cały wewnętrzny tekst, więc nie łącz w nim usunięć, na które zgody nie było. Hook sam nie widzi zgody (to siatka przeciw pomyłce): nie dopisuj prefiksu bez niej.
- **Logi na maszynie zdalnej sprzątaj tylko po zweryfikowanej kopii** (liczba plików i suma rozmiarów po obu stronach),
  jako jeden warunkowy krok; w zdalnym zsh nie dawaj `tar` wzorców bez pewnych dopasowań. Przypadek: `tar` przez ssh
  przerwał się na „no matches found”, kopia była pusta, a następne niezależne polecenie i tak usunęło katalogi biegu.

## Hooki Claude Code: kontekst, podagenci, koszt (Claude Code 2.1.318)

- **`additionalContext` z PreToolUse dociera do modelu po wykonaniu narzędzia**, nie przed nim: ostrzeżenie o edycji pliku generowanego widać dopiero po zapisie. `deny` (exit 2) blokuje narzędzie, a stderr widzi model.
- **SessionStart `additionalContext` dociera dla `startup`, `compact` i `clear`** (zmierzone; `resume` niezweryfikowane). Kontrolę zawartości kontekstu zrób próbą na żywo (`claude -p` z hookiem-sondą), nie cytatem modelu z pamięci.
- **Podagent:** PreToolUse z podagenta ma `agent_id` i `agent_type`, z sesji głównej nie ma ich wcale. Nazwa narzędzia podagenta w zdarzeniach to `Task`, a w komunikatach modelu bywa `Agent`.
- **SubagentStop przy kompaktowaniu** przychodzi z PUSTYM `agent_type`: filtr po roli musi pomijać puste wartości.
- **Brak `MultiEdit`** w 2.1.318: dopasowania hooków to `Write`, `Edit`, `NotebookEdit`, `Bash`, `Task`.
- **Koszt timeoutu hooka startowego:** timeout nie przerywa sesji (fail-open), ale SessionStart czeka pełny `timeout`. Dlatego SessionStart ma 3 s, a limit CLI wewnątrz hooka 2 s.
- **Podagent z `git commit` mimo roli:** wzorzec Bash w `disallowedTools` nie jest granicą (zob. `disallowedtools-wzorzec-bash-usuwa-cale-narzedzie-podagenta`); granicę daje hook `guard-commands.py` z `hooks.subagent_commit`, a i tak to guardrail, nie sandbox.
- Jak wykryć: `claude -p --output-format stream-json --verbose --include-hook-events` w tymczasowym repo i HOME; zdarzenia `hook_response` i payload z pliku-sondy dowodzą dostarczenia.

## Czas w raportach

- **Godzin nie wpisuj z pamięci ani z szacunku.** Zegar sesji i zegar maszyny rozjeżdżają się („około 09:50” przy 20:26).
  Czas pochodzi z wyniku `date` uruchomionego tuż przed napisaniem raportu albo z logu (znaczniki, `ls -l --time-style=full-iso`).
  Raport do dyspozytora zaczyna się linią `date: <dosłowny wynik polecenia date>`; wzorzec w skillu `feature`
  (`references/multi-session.md`, „Weryfikacja i raporty”).

## Podumysły w tle

- **Review lub inny podumysł w tle może nie wrócić** (zerwana sesja, restart). Ustal termin w zleceniu;
  po nim uznaj wynik za utracony, wyślij `STATUS` i puść zadanie ponownie — nie czekaj bez śladu
  (karta czekała na review, które nie wróciło; dyspozytor wykrył to po
  braku zapisów w transkrypcie).
- **Commit kroku dopiero po zgłoszeniu końca przez podumysł, który dotykał tych plików, także gdy pracuje w tle.**
  Podumysł z testami kontrolnymi (mutacje) wprowadza zmiany w plikach produkcyjnych i cofa je po serii testów; `git add` z jawnymi
  ścieżkami nie ratuje, jeśli stan plików nie jest jeszcze końcowy: w historię trafia mutacja (stała z `void` bez użycia,
  zakomentowany warunek, zmieniony próg), a testy w zapisanym stanie są czerwone albo nic nie sprawdzają. Przed `git add` obejrzyj
  `git diff` pod kątem takich śladów i uruchom testy na stanie, który zapisujesz. Zlecając mutacje kontrolne, każ je cofnąć
  i potwierdzić czystym `git diff` w raporcie. Jak wykryć po fakcie: `git show <sha> -- <plik>` (linie spoza opisu kroku),
  `grep -n "void [a-zA-Z]*;" <pliki produkcyjne>`. Rekord: `docs/lessons/commit-dopiero-po-koncu-podumyslu-takze-w-tle.md`.

## npm i lockfile

- **`npm ci --dry-run` potrafi wyczyścić `node_modules`** w bieżącym katalogu (obserwacja). Do sprawdzenia spójności lockfile użyj prawdziwego `npm ci` w worktree.
- **Nowszy npm przepisuje niezwiązane pola lockfile** (np. usunął `libc` w całym pliku).
  Przy dodawaniu zależności: zmiana tylko w jednym commicie, a dowód spójności to
  `sha256sum package-lock.json package.json` przed i po prawdziwym `npm ci` (muszą być
  identyczne) oraz `npm ls <pakiet>` bez błędów peer/invalid.
- **`npm ci` z niewłaściwą wersją npm kończy się `EUSAGE`** („`npm ci` can only install packages when your package.json and package-lock.json are in sync”, z `Missing`/`Invalid … from lock file`), choć lockfile bywa poprawny: domyślny npm z powłoki jest starszy niż ten, którym go wygenerowano. Zanim uznasz rozjazd za prawdziwy, sprawdź najpierw wersję npm. Przed `npm ci` sprawdź `npm -v` i `node -v` względem `engines`/dokumentacji projektu i uruchom z właściwym Node: `PATH=$HOME/.nvm/versions/node/v22.<x>/bin:$PATH npm ci`; nie „naprawiaj” lockfile, dopóki wersja npm się nie zgadza.

## Testy

- **Potok gubi kod wyjścia runnera testów.** `testy | tail -5 && git commit` (albo `… | grep wynik`) zwraca kod ostatniego polecenia w potoku, więc czerwone testy wyglądają na zielone, a commit i tak się wykonuje. Zapisz kod w zmiennej: `testy > log 2>&1; rc=$?; tail -5 log; [ $rc -eq 0 ] && git commit …`, albo `set -o pipefail` (zsh: `setopt pipefail`); wynik zawsze według `rc`, nie według ostatniej linii wyjścia.
- **`skan; push` (skan sekretów połączony z pushem operatorem) nie jest bramką.** Średnik uruchamia push niezależnie od wyniku skanu, a `skan | tail && git push` gubi kod wyjścia jak w punkcie wyżej, więc wykryty sekret i tak wychodzi na zdalne repozytorium. Skan uruchom osobnym poleceniem, odczytaj wynik (kod wyjścia i raport) i dopiero potem wydaj osobne polecenie `git push`; nie łącz ich w jednym wywołaniu, także `gitleaks … && git push`.

- **Windows: `Path.write_text` zamienia LF na CRLF**, więc skrót (sha256) liczony w teście z tekstu z LF
  nie zgadza się ze skrótem pliku. Helper fikstur, który zapisuje dowody, pisze z `newline=''` albo bajtami.
  Ścieżki w wyjściach JSON i w stanie przechodzą przez `.as_posix()`, nie `str(relative_to(...))`.
- **Dowód z testów jest ważny tylko, gdy bieg zaczął się po ostatniej zmianie kodu.**
  Porównuj godzinę startu w logu (`Start at` w Vitest, nagłówek logu) z `stat -c %y` plików
  z commita. Zmiana testu po biegu unieważnia dowód.
- **Nieinteraktywna sesja ssh nie wczytuje pełnej konfiguracji powłoki**, więc w `PATH` może brakować katalogu z `node`
  albo innym narzędziem (zaobserwowane na macOS). Testy, które go wymagają, pomijają się przy kodzie wyjścia 0 i bieg
  wygląda na zielony. W tym samym poleceniu zdalnym ustaw `PATH` albo zmienną ze ścieżką narzędzia, zapisz w logu
  `command -v`, a po biegu policz pominięcia z powodami; pominięcie z braku narzędzia to `NOT_RUN`, nie zaliczenie.
- **Kopia z `git archive` nie jest checkoutem gita.** Strażnicy czytający gita (śledzone pliki, `.gitignore`) padają na
  niej albo się pomijają niezależnie od zmiany. Takie moduły uruchom na checkoucie tego samego sha (lokalnie, klon albo
  worktree) i zapisz oba logi; bez tego porównania nie przypisuj porażki ani zmianie, ani środowisku, a pominięć nie licz
  jako zaliczenia.
- **`element.click()` z evaluate nie dowodzi, że element da się kliknąć** — omija nakładki
  (panele, dialogi). W sprawdzeniu UI klikaj wskaźnikiem (chrome-devtools `click` po uid,
  CDP `Input.dispatchMouseEvent`), sprawdzaj `document.elementFromPoint` w miejscu kliku
  i powtarzaj w kilku szerokościach okna (np. 375, 1000, 1400 px). Dowód: panel komentarzy
  prototypu poniżej 64rem nakrywał treść — klik wskaźnikiem trafiał w panel, a
  `element.click()` „działał”.
- Logi zapisuj z nagłówkiem: komenda (bez sekretów), cwd, commit, start, load; liczby i
  `exit=<n>` na końcu. Scratchpad sesji znika po restarcie — trwałą kopię dowodu, potrzebną
  do wznowienia, trzymaj w worktree poza commitem albo w raporcie.
- **Django `manage.py test --parallel N` może paść na `cannot pickle 'traceback' object`**,
  co ukrywa prawdziwy wyjątek z testu w podprocesie. Taki wynik to nie „flake”: puść bieg
  seryjnie i dopiero on rozstrzyga.
- Wysokie obciążenie (load > ok. 12) psuje testy czasowe — zapisuj load przy starcie;
  przy kilku sesjach jeden pełny bieg frontu naraz, seryjne biegi Django mogą iść równolegle
  na osobnych bazach (np. PostgreSQL `postgresql:///<projekt>_<paczka>`).
- **Równoległe biegi Django na jednym serwerze PostgreSQL dzielą tablicę blokad**
  (`max_locks_per_transaction × max_connections`). Przy migracjach schematów w testach (django-tenants)
  dwa pełne biegi przy domyślnym 64 padają na `out of shared memory`; po
  `ALTER SYSTEM SET max_locks_per_transaction = 256` + restarcie szły cztery naraz. W raporcie podawaj
  `lock-errors` = liczba `OutOfMemory|max_locks` w logu.
- **Liczba testów w pełnym biegu ma się zgadzać z oczekiwaną.** Katalog bez `__init__.py`
  (namespace package) jest pomijany przez `unittest discover`, także w `manage.py test`
  i w CI — testy przechodzą przy uruchomieniu z etykietą, a w pełnym biegu nie istnieją
  (brak `core/__init__.py` ukrywał testy bezpieczeństwa). Gdy paczka
  dodaje testy, a liczba się nie zmienia, policz wykryte:
  `DiscoverRunner().build_suite([]).countTestCases()` albo porównaj z `build_suite(["<app>"])`.
- **xUnit może pominąć przypadek theory z tym samym ID** (dane różniące się tylko długim
  napisem są skracane w nazwie): w logu `Skipping test case with duplicate ID`, a suma wygląda
  wiarygodnie. Dodaj pierwszy parametr-etykietę i sprawdzaj logi `grep -i duplicate`.
- Testy „czerwone przed poprawką” mają padać na asercji, nie na błędzie kompilacji
  (np. brak metody) — inaczej dowodzą tylko, że kod się nie kompilował.
- **Testy migracji wstecz używają fabryk na starszym schemacie.** Gdy paczka zdejmuje z pola
  default albo `NOT NULL`, fabryka bez jawnej wartości daje `NULL`, a po cofnięciu migracji
  wiersz łamie stare ograniczenie (błędy w teście
  migracji innej paczki, niewidoczne w biegu celowanym `-k`). Przy zmianie defaultu przeszukaj
  testy migracji (`migrate_to`, `MigrationExecutor`) i podaj tam wartości jawnie.
- Nie uruchamiaj testów przy niedokończonym rebase (`git status`: „rebase in progress”):
  bieg mierzy stan pośredni i nie jest dowodem dla żadnego commita.
- **`psql` bez `-d` łączy się z bazą o nazwie użytkownika** (np. `user`), której zwykle nie ma: polecenie
  kończy się błędem, a skrypt sprzątający „usunął” bazy tylko w raporcie. Używaj `psql -d postgres` i sprawdzaj
  wynik (`select count(*) from pg_database where datname like ...`) po każdym `dropdb`.
- **Podumysł zapisuje pliki względem własnego cwd**, nie worktree orkiestratora: ścieżka `../<repo>-wt/<paczka>`
  liczona z worktree daje `<repo>-wt-wt/...`. W zleceniu podawaj ścieżki bezwzględne i sprawdzaj `git status` po kroku.
- **Nie uruchamiaj skryptu pomocniczego po samej nazwie.** Skrypt z katalogu tymczasowego (np. scratchpadu sesji) o nazwie
  sugerującej zapytanie SQL okazał się runnerem testów: zebrał 0 testów i na chwilę zmienił plik konfiguracji
  testów z danymi dostępowymi. Przed uruchomieniem przeczytaj jego początek i listę zapisywanych plików;
  po biegu sprawdź `git status` i `git diff` plików konfiguracji (przywróć je), a wynik „0 testów” traktuj
  jako brak dowodu, nie jako zielony bieg. Skrypty pomocnicze nazywaj według tego, co robią.
- **Mutację sprawdź `git diff` przed uruchomieniem testów.** `sed` bez dopasowania (kod
  wielolinijkowy, inne wcięcie, CRLF) kończy się sukcesem i nic nie zmienia, więc „mutant
  przeżył” jest fałszywy. Pusty diff = mutacja niezastosowana;
  edytuj narzędziem do edycji albo skryptem, który sprawdza liczbę zamian.
- **Mutacje na kopii projektu robisz fail-closed.** Skrypt zaczyna od `cd <kopia> || exit 1` (bez tego mutant ląduje
  w prawdziwym worktree), ma nazwę unikalną dla podumysłu (scratchpad bywa wspólny dla sesji, cudzy skrypt o tej samej
  nazwie się uruchomi), a przy instalacji editable ustaw `PYTHONPATH=<kopia>` i sprawdź `<pakiet>.__file__`; inaczej
  testy ładują oryginał i mutant nie jest testowany. Po serii `git diff` w prawdziwym worktree ma być pusty.
- **Każdy bieg mutanta ma mieć twardy limit pamięci i czasu.** Mutant może zamienić warunek
  na pętlę bez końca, która alokuje pamięć; `node --test` bez limitu zajął całą pamięć RAM
  i swap. Maszyna stanęła i trzeba było ją zrestartować (mutant `if (view)` → `if (true)`). W testowanym kodzie nie było pętli. Asercja nie przeszła
  na atrapie DOM, a `node:assert` zbudował komunikat porażki przez `inspect` z dużą głębokością
  i bez `customInspect`. Przeszedł przy tym cały cykliczny graf `parent↔children↔sink`.
  W atrapach DOM pola wskazujące na inne węzły (`parent`, `children`, `sink`, `listeners`)
  ustawiaj jako nieenumerowalne przez `Object.defineProperty(this, k, { enumerable: false })`.
  Hook `util.inspect.custom` tu nie pomaga, bo `assert` go pomija. Uruchamiaj
  `systemd-run --user --scope -q -p MemoryMax=4G -p MemorySwapMax=0 timeout 300 node --test …`.
  Ten limit obejmuje całe drzewo procesów, także podprocesy testów. `NODE_OPTIONS=--max-old-space-size`
  nie wystarcza, bo nie ogranicza buforów poza stertą. Gdy w limit uderzy pojedynczy proces,
  dostajesz exit 137. `node --test` działa inaczej: OOM zabija tylko podproces pliku testowego,
  a rodzic kończy z exit 1, tak jak przy zwykłym nieudanym teście. Dlatego limit rozpoznawaj
  po braku podsumowania (`ℹ tests N`) albo po `oom-kill` w `journalctl --user`, nie po kodzie
  wyjścia. Zapisuj go jako `ZABITY-LIMIT`, nigdy jako PRZEŻYŁ. Ta sama zasada dotyczy
  pętli kalibracyjnych, fuzzingu i skryptów obciążeniowych.
- **`@vscode/test-electron`: `runTests` bez `version` pobiera najnowsze stabilne VS Code.**
  Worktree i main mogą wtedy testować na różnych wersjach: worktree miał 1.145.0,
  a main 1.144.x. Wersję przypinaj w jednym module, z którego importują runner i skrypty, i dodaj
  test-strażnika.
- **test-electron oddaje runnerowi tylko kod wyjścia**, więc w logu zostaje samo
  `Test run failed with code 1`. Niech suite zapisuje raport porażki do pliku wskazanego
  zmienną środowiskową (scenariusz, ostatni zaliczony blok, komunikat, stos), a runner niech go
  wypisze. Podmiana `console.log` w hoście rozszerzeń nie przechodzi do runnera, więc znacznik
  bloku zapisuj jawnie.

## Angular

- **`<iframe [src]="url">` ze zwykłym stringiem rzuca `NG0904`** (unsafe value in resource
  URL context) i podgląd się nie ładuje. Używaj `DomSanitizer.bypassSecurityTrustResourceUrl`
  wyłącznie dla adresów pasujących do ścisłej allowlisty (zakotwiczony regex ścieżki tego
  samego origin) i testuj odrzucenie innych.
- Store z `providedIn: 'root'` żyje przez całą sesję aplikacji: warunek „mam już dane tego
  projektu, nie pobieram” w konstruktorze strony daje nieaktualne dane po powrocie na
  stronę. Przy wejściu na stronę pobieraj zawsze (bez nadpisywania niezapisanych zmian).
- Kod po `await` w komponencie może wykonać się po jego zniszczeniu (`NG0911` przy
  `afterNextRender` na zniszczonym injectorze) — sprawdzaj flagę z `DestroyRef`.
- Klawisze Enter/Spacja na przycisku wewnątrz elementu z `(keydown.enter)` bąbelkują —
  przycisk usuwający wymaga `stopPropagation` na keydown albo rozdzielenia elementów.

## zsh: modyfikatory parametrów i tło

- W zsh `$S:Q1` to `$S` z modyfikatorem `:Q` (zdejmuje cytowanie), nie `S` plus `:Q1`: pisz `"${S}:Q1"`.
  Bashowe `${x,,}`/`${x^^}` dają `bad substitution`: pisz `${x:l}`/`${x:u}` albo `tr`.
- Stopka `[exited with code 0]` w pliku wyjścia polecenia w tle (`question wait` i podobne) to znacznik
  narzędzia, nie wyjście komendy: nie parsuj jej jako JSON ani nie szukaj w raporcie.

## PDF (reportlab)

- `Frame.addFromList` nie obsługuje `KeepTogether` ani `keepWithNext` — „sierotę”
  (nagłówek sam na dole strony) trzeba obsłużyć własną pętlą wypełniania ramki; taka pętla
  używa prywatnych pól reportlaba, więc po aktualizacji biblioteki uruchom testy PDF.

## Git: składanie wydania z wielu worktree

- Paczki na osobnych gałęziach składaj na gałęzi wydania przez `git cherry-pick -x`; po
  każdym kroku sprawdź poprawność plików współdzielonych (np. `pl.json` jako JSON bez
  zdublowanych kluczy) i puść jeden pełny przebieg testów na złożonej gałęzi przed pushem.
- Przed usunięciem worktree po wydaniu sprawdź `git cherry origin/<gałąź> <gałąź-paczki>`
  — zero linii `+` oznacza, że każda zmiana jest już na zdalnej gałęzi mimo innych hashy.
- Push wydania tylko fast-forward; potwierdzaj hash przez `git ls-remote`.
- **Listę ścieżek do `git add` wypisuj jawnie**, a nie z filtra ani grepa po `git status`. Filtr łapie też
  nieśledzone pliki użytkownika, które leżą w drzewie obok pracy, i trafiają do commita. Przed commitem
  porównaj `git diff --cached --name-only` z listą kroku.
- **Kopia repozytorium z `git archive`, zatwierdzana po nowym `git init`, gubi pliki śledzone mimo reguł ignore.** W źródle były
  śledzone, w kopii `git add -A` je pomija, więc pomiar na kopii jest błędny. W jednorazowym katalogu, do którego rozpakowałeś
  wyłącznie archiwum, użyj `git add -A -f`, potem porównaj `git ls-files` w kopii z `git ls-tree -r --name-only <sha>` w źródle
  i wyjaśnij różnice (np. submoduły, `export-ignore`). `-f` tylko w takiej kopii, nigdy w repozytorium roboczym; kopii nie pushujesz.

## Dostęp do serwerów i uprawnienia

- **Nie podglądaj pliku z sekretem, także przez filtr maskujący** (`cat`, `sed`, `grep` z zamianą wartości). Filtr może przepuścić wartość, a wynik trafia do rozmowy i logów. Sprawdzaj istnienie, rozmiar i nazwy kluczy bez treści wartości (`test -s <plik>`, `wc -c < <plik>`; nazwy kluczy tylko dla plików w formacie `KEY=VALUE`: `cut -d= -f1 -s <plik>`, bo `cut` bez `-s` drukuje w całości każdą linię bez znaku `=`, np. klucz PEM albo goły token); porównania rób w pamięci i drukuj tylko wynik logiczny.

- W trybie auto klasyfikator może odrzucić SSH do serwera jako odczyt z produkcji nawet
  przy regule `allow` w ustawieniach; jawne polecenie użytkownika w rozmowie może zmienić
  ocenę. Odmowy nie obchodź — zatrzymaj się i podaj użytkownikowi gotowe polecenie.
- `sudo` na zdalnym serwerze w nieinteraktywnym SSH kończy się `a password is required` —
  krok z `sudo` (np. restart usługi) zostaw użytkownikowi albo uzgodnij z nim wpis
  w sudoers tylko dla tego polecenia.
