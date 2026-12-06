# Instalacja

Skillsync to narzędzie wiersza poleceń w Pythonie, instalowane przez [uv](https://docs.astral.sh/uv/) z tagu wydania.
Po instalacji dodajesz warstwy (`skillsync layers add`) i reguły ich użycia (`skillsync layers use`).

## Wymagania

| | Linux | macOS | Windows |
|---|---|---|---|
| git | z menedżera pakietów | Xcode Command Line Tools lub Homebrew | Git for Windows |
| Python 3.11+ | systemowy albo z `uv` | systemowy albo z `uv` | systemowy albo z `uv` |
| usługa watch | systemd (user), `skillsync-ctl` z checkoutu | brak (`skillsync watch` ręcznie) | brak (`skillsync watch` ręcznie) |

Obsługiwane są Linux, WSL2, macOS i natywny Windows. Instalator `install.sh` działa na Linuksie, w WSL2 i na macOS;
na natywnym Windows jest `install.ps1` (Windows PowerShell 5.1 i PowerShell 7). Oba kończą `skillsync setup`. WSL2 (Ubuntu) zostaje
alternatywą: działa tam ta sama ścieżka co na Linuksie.

Pakiet jest czystym Pythonem, więc na macOS działa tak samo na Apple Silicon i Intel. Zakres wsparcia systemów: tabela
w [README](../README.pl.md#wymagania).

Rozwijane i sprawdzane z uv 0.13; minimalna wersja nie została zmierzona. CI używa bieżącego uv.

### GitLab: narzędzie `glab`

Potrzebne tylko do merge requestów skilla `pr-run` w repozytoriach na gitlab.com (Kokpit go nie używa). Instalacja według
[dokumentacji GitLab CLI](https://gitlab.com/gitlab-org/cli/-/raw/main/docs/installation_options.md) (odczyt 2026-11-27; Skillsync nie
sprawdzał jej na żywo):

| System | Komenda |
|---|---|
| macOS | `brew install glab` |
| Linux | `brew install glab` albo pakiet dystrybucji, np. `pacman -S glab` (Arch), `dnf install glab` (Fedora), `sudo snap install glab` |

Potem zaloguj się sam (agent tego nie robi): `glab auth login --hostname gitlab.com`, a stan sprawdza `glab auth status --hostname gitlab.com`.
Token zostaje w `glab` albo w zmiennej `GITLAB_TOKEN`; nie wpisuj go do plików projektu. Instancje self-managed nie są obsługiwane.

## Szybka instalacja (Linux, WSL2, macOS)

Instalator `install.sh` instaluje narzędzie i uruchamia kreator `skillsync setup`, który dodaje warstwę core,
opcjonalnie warstwę organizacji, regułę doboru warstw i kończy `skillsync layers check`:

```bash
curl --proto '=https' --tlsv1.2 -LsSf https://raw.githubusercontent.com/BATUSystems/skillsync/<tag>/install.sh | sh -s -- [opcje setup]
```

Przykład z organizacją (`<org-id>` i `<org-repo-url>` zastąp wartościami swojej organizacji):

```bash
curl --proto '=https' --tlsv1.2 -LsSf https://raw.githubusercontent.com/BATUSystems/skillsync/<tag>/install.sh | sh -s -- --org <org-id> --org-source <org-repo-url>
```

Co robi instalator, w tej kolejności:

| Krok | Działanie | Błąd |
|---|---|---|
| 1 | sprawdza system: Linux, WSL2, macOS | natywny Windows (powłoka POSIX, np. Git Bash): wskazuje `install.ps1` i WSL2, kod 2 |
| 2 | sprawdza `git` i `curl` (ich nie instaluje) | brak narzędzia: komunikat z poleceniem instalacji, kod 2 |
| 3 | instaluje [uv](https://docs.astral.sh/uv/) oficjalnym instalatorem, jeśli `uv` nie ma w `PATH` | kod 3 |
| 4 | `uv tool install --force git+https://github.com/BATUSystems/skillsync@<tag>` | kod 3 |
| 5 | sprawdza, że `skillsync --version` zwraca tag | kod 3 |
| 6 | uruchamia `skillsync setup` z opcjami podanymi po `--` | wynik `setup`, patrz [cli](cli.md) |

Kody wyjścia instalatora: `0` (ok), `2` (błąd środowiska: system, brak `git` lub `curl`, obcy `skillsync` na `PATH`),
`3` (błąd instalacji `uv` lub `skillsync`). Po udanej instalacji instalator kończy się kodem `skillsync setup`
(`0` PASS, `1` FAIL, `2` BLOCKED). Kod `2` ma więc dwa źródła; komunikat (`install.sh: error: …` albo `setup: BLOCKED` z listą
kroków) mówi, które. Przy `BLOCKED` kreatora popraw przyczynę z komunikatu i uruchom `skillsync setup` ponownie (bez
ponownej instalacji); `skillsync setup --dry-run` pokazuje plan bez zapisu.

Bezpieczeństwo:

- Przed uruchomieniem przeczytaj skrypt (pobierz `install.sh` do pliku i otwórz go; nie uruchamiaj od razu `| sh`).
  Skrypt jest dostępny z niezmiennego tagu wydania; tag `v*` jest chroniony przez ruleset repo.
- Tag jest wbity w skrypt: instalator instaluje dokładnie tę wersję, którą opisuje dokumentacja tego tagu.
- Instalator nie używa `sudo`.
- Gdy na `PATH` jest `skillsync` niezainstalowany przez `uv` (checkout, symlink, pip), instalator odmawia nadpisania
  i kończy się kodem 2. Usuń ten `skillsync` albo uruchom instalator z `SKILLSYNC_INSTALL_FORCE=1`.
- Instalator nie pobiera żadnych skryptów poza oficjalnym instalatorem `uv` (`https://astral.sh/uv/install.sh`, tylko gdy `uv` brak).

Zmienne środowiskowe (głównie testy i CI):

| Zmienna | Skutek |
|---|---|
| `SKILLSYNC_TAG` | instaluje inny tag niż wbity w skrypt |
| `SKILLSYNC_INSTALL_SPEC` | pełna specyfikacja dla `uv tool install` (np. ścieżka do koła); pomija sprawdzenie wersji |
| `SKILLSYNC_NO_SETUP=1` | instaluje tylko narzędzie, bez `skillsync setup` |
| `SKILLSYNC_INSTALL_FORCE=1` | zgadza się na nadpisanie obcego `skillsync` na `PATH` |
| `SKILLSYNC_NO_COMPLETION=1` | pomija instalację uzupełniania poleceń (też dla `skillsync setup`) |

Gdy odpowiedzi kreatora mają być czytane z terminala, a skrypt jest w potoku (`curl … | sh`), instalator czyta je z `/dev/tty`,
jeśli jest dostępny (ta gałąź nie ma testu automatycznego: sprawdzana ręcznie na koncie próbnym). Bez terminala `setup` działa nieinteraktywnie.

Opcje `skillsync setup` (pełna lista: `skillsync setup --help`):

| Opcja | Znaczenie |
|---|---|
| `--yes` | bez pytań; używa flag i wartości domyślnych |
| `--dry-run` | pokazuje plan i sprawdza dostęp (`git ls-remote`), nic nie zapisuje |
| `--json` | wynik w JSON (dane logowania w adresach są zredagowane) |
| `--core-source URL` | repo warstwy core (domyślnie `https://github.com/BATUSystems/skillsync`) |
| `--core-ref REF` | tag, gałąź lub commit core (domyślnie `v<zainstalowana wersja>`) |
| `--org ID` | id warstwy organizacji do dodania (bez opcji organizacji nie dodajesz) |
| `--org-source URL` | adres repo warstwy organizacji (wymagany przy nowej warstwie) |
| `--org-ref REF` | tag, gałąź lub commit warstwy organizacji |
| `--match GLOB` | glob projektów dla warstwy organizacji (powtarzalna; domyślnie `**`) |

Opcje `setup` przekazane po `sh -s --` trafiają do `skillsync setup` bez zmian.

Przykład z organizacją i jednym katalogiem projektów:

```bash
curl --proto '=https' --tlsv1.2 -LsSf https://raw.githubusercontent.com/BATUSystems/skillsync/<tag>/install.sh | sh -s -- \
  --org <org-id> --org-source <org-repo-url> --match '~/Repos/<org-id>/**'
```

Wszystkie kroki `setup`, statusy i kody: [cli](cli.md), sekcja „Konfiguracja maszyny (`setup`)”. Dostęp do repo organizacji musi działać
bez pytań: `git ls-remote <org-repo-url>` kończy się sukcesem bez hasła i bez potwierdzenia klucza.

Aktualizacja i odinstalowanie: [poniżej](#aktualizacja).

## Szybka instalacja (Windows natywny)

Instalator `install.ps1` jest odpowiednikiem `install.sh` dla Windows PowerShell 5.1 i PowerShella 7. Nie wymaga uprawnień
administratora, można go uruchamiać ponownie. Poza `git` (Git for Windows: `winget install --id Git.Git -e`) niczego nie trzeba mieć wcześniej;
`curl` nie jest potrzebny.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/BATUSystems/skillsync/<tag>/install.ps1 | iex; exit (Get-Variable LASTEXITCODE -ValueOnly)"
```

Z opcjami `skillsync setup` (pobierz, przeczytaj, uruchom z argumentami; `<org-id>` i `<org-repo-url>` zastąp wartościami swojej organizacji):

```powershell
$s = irm https://raw.githubusercontent.com/BATUSystems/skillsync/<tag>/install.ps1
$s    # przeczytaj skrypt
& ([scriptblock]::Create($s)) --org <org-id> --org-source <org-repo-url>
```

Albo z pliku: `powershell -NoProfile -ExecutionPolicy Bypass -File .\install.ps1 --org <org-id> --org-source <org-repo-url>`.
Skrypt przekazuje wszystkie argumenty (`--yes`, `--org` …) do `skillsync setup` bez zmian.

Co robi instalator, w tej kolejności:

| Krok | Działanie | Błąd |
|---|---|---|
| 1 | sprawdza system: Windows (Linux, WSL2 i macOS: komunikat wskazujący `install.sh`) | inny system: kod 2 |
| 2 | sprawdza `git` (go nie instaluje) | brak: komunikat z `winget install --id Git.Git -e`, kod 2 |
| 3 | instaluje `uv` oficjalnym instalatorem (`https://astral.sh/uv/install.ps1`), jeśli go brak: pobiera do pliku tymczasowego i uruchamia w osobnym PowerShellu (`-ExecutionPolicy Bypass -File`), nie przez `iex` | kod 3 |
| 4 | odmawia nadpisania `skillsync` z `PATH`, który nie jest narzędziem `uv` (bez `SKILLSYNC_INSTALL_FORCE=1`) | kod 2 |
| 5 | odmawia aktualizacji przy działających serwerach skillsync (`skillsync servers list`), chyba że `SKILLSYNC_INSTALL_STOP_SERVERS=1` | kod 2 |
| 6 | `uv tool install --force git+https://github.com/BATUSystems/skillsync@<tag>` i sprawdzenie, że `skillsync --version` zwraca tag | kod 3 |
| 7 | `skillsync completion install --auto` (porażka tylko ostrzega) | ostrzeżenie |
| 8 | uruchamia `skillsync setup` z podanymi argumentami (pomija je `SKILLSYNC_NO_SETUP=1`) | wynik `setup`, patrz [cli](cli.md) |

Kody wyjścia i komunikaty (`install.ps1: …`, błędy na stderr) jak w `install.sh`: `0` ok, `2` błąd środowiska, `3` błąd instalacji,
po udanej instalacji kod `skillsync setup`. Uruchomiony przez `irm | iex` skrypt nie wywołuje `exit` (zamknąłby okno): kod zostaje w `$LASTEXITCODE`;
uruchomiony przez `-File` jest kodem procesu.

Decyzje, które warto znać:

- **`ExecutionPolicy`.** Polityki nie zmieniamy. `irm | iex` i `-ExecutionPolicy Bypass` na jeden proces omijają ją dla instalacji. Skrypt `uv`
  działa w osobnym procesie z `Bypass` tylko dla tego pliku. Późniejsze uzupełnianie w profilu PowerShella wymaga polityki innej niż
  `Restricted` i `AllSigned` (zob. [Uzupełnianie poleceń](#uzupełnianie-poleceń-w-powłoce)). `-ExecutionPolicy Bypass` ustawia w procesie zmienną
  `PSExecutionPolicyPreference`, którą dziedziczą procesy potomne; instalator usuwa ją na czas `skillsync completion install` i `skillsync setup` (potem ją przywraca),
  żeby `skillsync` zobaczył prawdziwą politykę i przy `Restricted` nie zapisał profilu, którego PowerShell nie wczyta.
- **`PATH`.** Oficjalny instalator `uv` sam dopisuje swój katalog do `PATH` użytkownika. Katalog narzędzi (`uv tool dir --bin`) instalator dodaje
  do `PATH` bieżącej sesji, żeby dokończyć instalację. Trwałej zmiany `PATH` użytkownika nie robimy domyślnie (ta sama zasada co w `install.sh`):
  gdy katalogu brak w `PATH` użytkownika, instalator mówi to wprost i prosi o `uv tool update-shell` oraz nową konsolę. `SKILLSYNC_INSTALL_UPDATE_SHELL=1`
  wykonuje `uv tool update-shell` za Ciebie (zapisuje `PATH` użytkownika, bez administratora).
- **Serwery na Windows.** Działający serwer (`skillsync dashboard serve`, `skillsync prototype serve`) blokuje pliki, które podmienia `uv tool install --force`;
  przerwana podmiana zostawia `skillsync` bez modułu. Dlatego instalator przed zmianą sprawdza `skillsync servers list --json` i przy żywym serwerze
  kończy się kodem 2 bez żadnej zmiany. Zatrzymaj serwery (`skillsync servers stop --all`) albo uruchom instalator z `SKILLSYNC_INSTALL_STOP_SERVERS=1`
  (wykona `servers stop --all`; oczekująca zgoda GO, CP, READY przepada). Sprawdzenie nie widzi innych procesów (np. `skillsync watch`) ani pokazowego serwera prototypów: zamknij je sam.

Ograniczenia: `SKILLSYNC_TAG` musi wyglądać jak `v1.2.3` (albo `v1.2.3-rc1`); Windows PowerShell 5.1 nie zabezpiecza cudzysłowów w argumentach
natywnych programów, więc nie umieszczaj `"` w opcjach `setup`. Pobranie instalatora `uv` jest odrzucane (kod 3), gdy przekierowanie kończy się poza `https`.
`SKILLSYNC_UV_INSTALLER_URL` (tylko testy; `https://`, a `file://` tylko z `SKILLSYNC_INSTALL_TESTING=1`) podmienia adres instalatora `uv`.
Błąd odczytu `skillsync servers list --json` to ostrzeżenie (serwerów wtedy nie sprawdzono), błąd `uv tool list` albo `uv tool dir --bin` kończy się kodem 3.

Zmienne środowiskowe jak w `install.sh` (`SKILLSYNC_TAG`, `SKILLSYNC_INSTALL_SPEC`, `SKILLSYNC_NO_SETUP`, `SKILLSYNC_INSTALL_FORCE`,
`SKILLSYNC_NO_COMPLETION`) oraz dwie tylko dla Windows: `SKILLSYNC_INSTALL_STOP_SERVERS=1` i `SKILLSYNC_INSTALL_UPDATE_SHELL=1`.
Bezpieczeństwo: tag jest wbity w skrypt (niezmienny tag wydania), przeczytaj skrypt przed uruchomieniem, instalator pobiera tylko oficjalny instalator `uv`.

Instalator uruchamia się w prawdziwym Windows w CI (`install-smoke`, PowerShell 7 i Windows PowerShell 5.1, trzy uruchomienia i porównanie configu, osobno bieg bez `uv` w `PATH` z prawdziwym pobraniem instalatora `uv` oraz bieg z polityką `Restricted`). Ten sam job sprawdza też blokadę przy działającym serwerze: z żywym `dashboard serve --detach` instalator kończy się kodem 2 i `skillsync` dalej działa, a z `SKILLSYNC_INSTALL_STOP_SERVERS=1` zatrzymuje serwer i przechodzi. Po tagu `v*` workflow `release-smoke` instaluje na Windows z tagu opisaną wyżej jedną linią i formą z argumentami.
Interaktywne pytania `skillsync setup` bez `--yes` nie mają testu automatycznego.

## Instalacja

```bash
uv tool install git+https://github.com/BATUSystems/skillsync@vX.Y.Z
```

Gdy powłoka nie widzi polecenia `skillsync`, uruchom `uv tool update-shell` i otwórz nową powłokę.

## Linux

Usługa watch (`skillsync-watch.service`, systemd user) działa z checkoutu repo przez `skillsync-ctl`
(`start`, `stop`, `restart`, `enable`, `disable`, `status`, `logs`).

## macOS

Ścieżki na macOS: config `~/.config/skillsync/config.yaml` (albo plik ze zmiennej `SKILLSYNC_CONFIG`), checkouty warstw
`~/Library/Application Support/skillsync/layers/<id>`, cache `~/Library/Caches/skillsync`.

## Windows

Symlinki na Windows wymagają trybu dewelopera (Ustawienia → Dla deweloperów) albo uprawnień administratora. Bez nich
`skillsync link` wypisuje `[warn] Symlinks unavailable (…); falling back to copy (Windows: enable Developer Mode)` i tworzy
kopie. Tryb kopii można też wybrać wprost: `sync.method: copy` w manifeście albo `SKILLSYNC_NO_SYMLINK` z wartością
`1`, `true`, `yes` lub `on` (`0`, `false`, `no`, `off` albo pusta wartość go wyłączają; inna wartość daje ostrzeżenie i włącza
tryb kopii). Repo warstw nie zawierają symlinków, więc `git config core.symlinks` nie wpływa na checkouty warstw. Ścieżki: config
`%USERPROFILE%\.config\skillsync\config.yaml`, warstwy `%LOCALAPPDATA%\skillsync\layers\<id>`, cache
`%LOCALAPPDATA%\skillsync\cache`.

## Uzupełnianie poleceń w powłoce

`install.sh`, `install.ps1` i `skillsync setup` instalują uzupełnianie poleceń `skillsync` (Tab) dla bash, zsh i PowerShella, o ile dana
powłoka jest na PATH. Nie potrzeba uprawnień administratora ani nowej zależności. Ręcznie: `skillsync completion install`
(opcje w [cli](cli.md), sekcja „Uzupełnianie powłoki (`completion`)”). Wyłączenie przed instalacją: `SKILLSYNC_NO_COMPLETION=1`.
Usunięcie: `skillsync completion uninstall`.

- **bash:** plik w `~/.local/share/bash-completion/completions/skillsync`. Pliku `~/.bashrc` nie zmieniamy. Uzupełnianie
  działa tylko z pakietem bash-completion, który ładuje pliki z tego katalogu. Bez niego dodaj do `~/.bashrc` ręcznie:
  `source "${XDG_DATA_HOME:-$HOME/.local/share}/bash-completion/completions/skillsync"`. Zapis `--flag=value` nie jest uzupełniany
  (bash rozbija słowo na `=`): używaj `--flag wartość`.
- **zsh:** plik `_skillsync` w `~/.local/share/zsh/site-functions/` i jeden blok w `${ZDOTDIR:-~}/.zshrc`. Blok dodaje
  katalog do `fpath` i rejestruje funkcję. Jeśli reszta `.zshrc` ma w linii niebędącej komentarzem słowo `compinit`, ładuje `oh-my-zsh`
  albo prezto z modułem `completion`, blok nie wywołuje `compinit` (wariant A: późniejszy `compinit` znajdzie funkcję przez `fpath`, a gdy
  `compdef` jeszcze nie istnieje, jednorazowy hook `precmd` zarejestruje funkcję po starcie); nazwy `zinit`, `antidote`, `zplug` ani słowo
  w komentarzu wariantu A nie wybierają. W przeciwnym razie (wariant B) wywołuje `compinit -i`, gdy `compdef` jeszcze nie istnieje. Zmiana wariantu przy
  ponownej instalacji podmienia blok w miejscu. `install.sh` nie widzi zmiennej `ZDOTDIR` ustawionej tylko w `~/.zshenv`, więc blok trafi do
  `~/.zshrc`, którego zsh wtedy nie czyta. W takiej konfiguracji uruchom `skillsync completion install` z zsh, w którym
  `ZDOTDIR` jest już ustawione.
- **PowerShell:** skrypt `skillsync-completion.ps1` w katalogu danych użytkownika i jeden blok w profilu
  `CurrentUserAllHosts` (`profile.ps1`), który wczytuje skrypt przez kropkę. Ten profil czytają wszystkie hosty, także konsola
  rozszerzenia VS Code. Instalator obsługuje oba hosty znalezione na PATH: PowerShell 7 (`pwsh`) i Windows PowerShell 5.1
  (`powershell`); każdy ma swój profil, a jego ścieżkę host podaje jako base64 z bajtów UTF-8 (strona kodowa nie ma znaczenia, polskie litery
  w ścieżce są bezpieczne). Host bez użytecznej odpowiedzi jest pomijany z ostrzeżeniem. Profile zachowują swoje końce linii
  i BOM, a nowe pliki powstają jako UTF-8 z BOM, bo Windows PowerShell 5.1 czyta UTF-8 bez BOM jako ANSI. Skrypt ładuje każdy host (profil `AllHosts`), więc start PowerShella wydłuża się o ok. 38 ms.
  Plik z twardymi dowiązaniami jest zapisywany w miejscu, a taki zapis nie jest atomowy.
  **ExecutionPolicy:** przy polityce `Restricted` albo `AllSigned` (domyślna dla Windows PowerShell 5.1 na kliencie jest `Restricted`) niczego nie
  zapisujemy, bo profil nie wczytałby niepodpisanego skryptu. Instalator podaje polecenie
  `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`, które wykonujesz sam; potem uruchom `skillsync completion install`. Polityki nie zmieniamy
  za Ciebie.

Przed pierwszą edycją pliku startowego (`.zshrc`, profil PowerShella) powstaje kopia `<plik>.skillsync-bak`. Kopia zostaje
po `uninstall`; usuń ją ręcznie, gdy nie jest potrzebna. Plik rc z kilkoma twardymi dowiązaniami jest zapisywany w miejscu, a wiszący
symlink (cel nie istnieje) kończy się błędem bez tworzenia czegokolwiek. Szczegóły zachowania plików: [cli](cli.md), sekcja „Uzupełnianie powłoki (`completion`)”.

### Windows natywny

Na natywnym Windows uzupełnianie instalują `install.ps1` i `skillsync setup` albo ręczne `skillsync completion install` po
`uv tool install`. Skrypt `skillsync-windows.ps1` to skrypt synchronizacji biblioteki, nie instalator, i nie instaluje uzupełniania.

## Warstwy

```bash
skillsync layers add core --kind core --source https://github.com/BATUSystems/skillsync --subdir library --ref vX.Y.Z
skillsync layers add <id> --kind personal|org --source <URL albo ścieżka> [--ref <tag>]
skillsync layers use <id> --match "<katalog projektów>/**"
skillsync layers check
```

Warstwy i reguły trafiają do configu maszyny (ścieżki: [configuration](configuration.md)).

## Prywatne warstwy

Warstwy prywatne klonuje `git clone` bez pytań w terminalu (`GIT_TERMINAL_PROMPT=0`). Przed `skillsync layers add`
skonfiguruj dostęp tak, żeby `git clone <URL warstwy>` działał bez pytania o hasło: SSH (klucz w agencie) albo HTTPS
z menedżerem poświadczeń (np. Git Credential Manager, `gh auth setup-git`).

## Sprawdzenie instalacji

```bash
skillsync --version
skillsync layers check
skillsync doctor <projekt>
```

## Aktualizacja

`skillsync pull` aktualizuje checkouty warstw (`layers update`) i linkuje projekty (`link`). Nie aktualizuje narzędzia
`skillsync` ani warstwy core przypiętej do tagu.

Aktualizację pakietu wykonaj ponownym zainstalowaniem z nowego tagu: `uv tool install --force git+https://github.com/BATUSystems/skillsync@vX.Y.Z`. `uv tool upgrade skillsync` zostaje przy przypiętym tagu.

**Przed `uv tool install --force` zatrzymaj działające procesy skillsync, zwłaszcza serwery** (`skillsync dashboard serve`, `skillsync prototype serve`, także `skillsync watch`): obserwowane na Windows, trzymają one pliki w katalogu narzędzia (`Scripts`), więc `uv` nie może ich podmienić, a polecenie `skillsync` zostaje bez modułu (`ModuleNotFoundError: skillsync_workflow`) aż do zatrzymania procesów. Naprawa: zatrzymaj je łagodnie: `skillsync servers list` pokazuje działające serwery Kokpitu i prototypów, `skillsync servers stop --all` zatrzymuje je (sprawdza proces wobec wpisu, czeka na zakończenie; `--force` kończy zawieszony; szczegóły i granice (serwer prototypów w nieznanym projekcie wymaga `--root`): [cli.md](cli.md), `servers`); `watch` na Linuksie zatrzymuje `skillsync-ctl stop`, a okna z serwerami uruchomionymi ręcznie Ctrl+C (inne sposoby i skutki twardego zakończenia, które zostawia plik stanu z tokenem zgód: [dashboard-contract.md](dashboard-contract.md), „Jak zatrzymać serwer na Windows”) i powtórz instalację; po niej uruchom serwery ponownie.

Po aktualizacji rdzenia uruchom `skillsync link` w projektach: nowe wersje zapisują w nich nowe pliki (hooki i ustawienia Claude Code, skille). Na Linuksie uruchom ponownie usługę watch (`skillsync-ctl restart`), a działające serwery (`skillsync dashboard serve`, `skillsync prototype serve`) wystartuj od nowa na nowym kodzie. Komendy inne niż `link`, `pull`, `watch`, `doctor`, `route` i `status` wypisują na stderr jedną linię, gdy w projekcie z manifestem brakuje zainstalowanych skilli; wyłącza ją zmienna `SKILLSYNC_NO_LINK_NOTICE=1`.

Po instalacji przez `install.sh` uruchom ponownie instalator z nowego tagu (`<tag>` w adresie) albo wykonaj poniższe:

```bash
uv tool install --force git+https://github.com/BATUSystems/skillsync@vX.Y.Z
skillsync layers update core --ref vX.Y.Z
skillsync pull
```

Skrypt uzupełniania jest kopią z wersji, która go zainstalowała. Po aktualizacji innej niż ponowny `install.sh` albo
`skillsync setup` (np. samym `uv tool upgrade`) uruchom `skillsync completion install`.

Przed przejściem na nową wersję MAJOR przeczytaj [upgrading.md](upgrading.md).

## Odinstalowanie

Najpierw usuń uzupełnianie (bloki w plikach startowych i skrypty): `skillsync completion uninstall`.

```bash
uv tool uninstall skillsync
```

Na Linuksie najpierw zatrzymaj usługę watch: `skillsync-ctl stop` w checkoucie repo.

Po odinstalowaniu zostają: config maszyny, checkouty warstw i kopie zapasowe w katalogu danych oraz cache (ścieżki:
[configuration](configuration.md)), a także kopie `<plik>.skillsync-bak` obok plików startowych powłok (`.zshrc`, profil
PowerShella). Usuń je ręcznie, jeśli nie są potrzebne.

## Migracja z instalacji ręcznej

Dotyczy maszyn, na których Skillsync działał z klonu repo i jednej biblioteki.

`skillsync layers migrate --layer-source core=<klon>/library` pokazuje plan (domyślnie dry-run, nic nie zapisuje);
z `--apply` zapisuje config z warstwami i kopię zapasową. Stara ścieżka biblioteki zostaje w configu jako `legacy_library`
do `layers migrate --finish --apply`. Powrót: kopia configu i poprzednia wersja generatora. Pełna procedura:
[upgrading](upgrading.md).

## Rozwiązywanie problemów

| Objaw | Przyczyna | Rozwiązanie |
|---|---|---|
| `skillsync: command not found` | katalog narzędzi `uv` poza `PATH` | `uv tool update-shell`, nowa powłoka |
| `layers check` → BLOCKED | brak `core`, niespełnione `core_min` albo `requires` | kod w wyniku: `core-missing` → `skillsync layers add core …`; `core-min-unmet` → nowszy generator albo starsza warstwa; `requires-unmet` → dodaj wymaganą warstwę; `layer-yaml-missing` → zatwierdź `layer.yaml` w repo warstwy i `skillsync layers update <id>` |
| pliki w projekcie są kopiami zamiast symlinków (Windows) | brak uprawnień do symlinków | tryb dewelopera Windows i ponowny `skillsync link`; albo świadomie tryb kopii (`sync.method: copy`) |
| prywatna warstwa się nie klonuje | brak uwierzytelnienia | dostęp SSH albo HTTPS z menedżerem poświadczeń; `git clone <URL>` musi działać bez pytań |
| `layers check` → `symlink-in-layer`, `leakcheck` → BLOCKED (Windows, macOS) | checkout warstwy leży w folderze synchronizowanym „na żądanie” (OneDrive „pliki na żądanie”, iCloud Drive z optymalizacją miejsca); placeholdery chmury i pliki deduplikacji są reparse pointami | przenieś checkout warstwy poza folder synchronizowany, np. do domyślnego katalogu warstw; zobacz sekcję „Bez symlinków” w [layers-authoring.md](layers-authoring.md) |
| usługa nie linkuje po zmianie (Linux) | usługa działa na kodzie z chwili startu | `skillsync-ctl status`, potem `skillsync-ctl restart` |
| `link` → `[blocked] … No layer_rules entry matches …` | brak reguły dla katalogu projektu | `skillsync layers use <personal|org> --match <glob>` (albo reguła `**`) |
| `layers check` → FAIL `hook-missing` | warstwa zapisywalna bez hooków strażnika | `skillsync leakguard install-hook <katalog warstwy>` |
| `layers check` → FAIL `hook-command-missing` | hook strażnika warstwy wywołuje plik, którego już nie ma (np. przeniesiony checkout generatora) | `skillsync leakguard install-hook <katalog warstwy>` (albo `skillsync layers add` dla tej warstwy) |
| `doctor` → FAIL `Missing installed skill` | projekt jeszcze nie podlinkowany | `skillsync link <projekt>` |
| komunikat, że skille z manifestu nie są zlinkowane (`doctor`, początek sesji Claude Code, ostrzeżenie innych komend) | skille nie leżą w gicie: świeży klon albo `git worktree add` ich nie ma | `skillsync link <katalog>`; komunikat można wyłączyć zmienną `SKILLSYNC_NO_LINK_NOTICE=1` |
| `doctor` → ostrzeżenie o frontmatterze skilla (nieznany klucz, zły typ wartości) | skill ma klucz, którego żaden host nie zna, albo wartość złego typu | popraw frontmatter w warstwie (skill `copilot-skills-yaml` opisuje klucze); to ostrzeżenie, nie błąd |
| `.claude/settings.local.json` nie ma wpisu `Stop` z `--cli` ani wpisu `PostToolUse` (projekt ze skillem `feature`) | projekt linkowany starszym generatorem | `skillsync link <projekt>` (klucze `hooks.stop_closure`, `hooks.plan_nudge` i `hooks.progress_nudge` w [manifest](manifest.md) je wyłączają) |
| `install.sh: error: native Windows is not supported` (kod 2) | uruchomienie w natywnym Windows (PowerShell, cmd, Git Bash) | zainstaluj WSL2 (`wsl --install -d Ubuntu`), otwórz powłokę Ubuntu i uruchom instalator tam |
| `install.sh: error: missing: git curl` (kod 2) | brak `git` albo `curl`; instalator ich nie instaluje | zainstaluj pakiety (np. `sudo apt-get install -y git curl`, `brew install git curl`) i uruchom instalator ponownie |
| `'skillsync' on PATH … was not installed by uv` (kod 2) | obcy `skillsync` (checkout, symlink, pip) | usuń go albo uruchom z `SKILLSYNC_INSTALL_FORCE=1` |
| `could not download the uv installer` (kod 3) | brak sieci albo proxy do `astral.sh` | zainstaluj `uv` ręcznie ([docs.astral.sh/uv](https://docs.astral.sh/uv/)) i uruchom instalator ponownie |
| `'uv tool install' failed` (kod 3) | tag nie istnieje albo brak dostępu do github.com | sprawdź tagi w repo na GitHubie i połączenie; `SKILLSYNC_TAG` pokazuje, jaki tag był użyty |
| `uv tool install --force` nie może usunąć katalogu `Scripts` albo `skillsync` zgłasza `ModuleNotFoundError: skillsync_workflow` (Windows) | działający `skillsync dashboard serve`, `prototype serve` lub `watch` trzyma pliki narzędzia (obserwowane na Windows) | zatrzymaj je łagodnie (`skillsync servers stop --all`; zob. akapit „Aktualizacja”), powtórz `uv tool install --force git+https://github.com/BATUSystems/skillsync@vX.Y.Z`, uruchom serwery ponownie |
| `skillsync was installed but is not on PATH` (kod 3) | katalog narzędzi `uv` poza `PATH` | `uv tool update-shell`, nowa powłoka, potem `skillsync setup` |
| `setup: BLOCKED` → `no access to …: … Permission denied (publickey)` | klucz SSH nie jest w agencie albo nie jest dodany u dostawcy | `ssh-add -l`; dodaj klucz do konta u dostawcy; `ssh -T <git-host>`; potem `skillsync setup` |
| `setup: BLOCKED` → `Host key verification failed` | nieznany klucz hosta | połącz się raz interaktywnie (`ssh -T <git-host>`, potwierdź), potem `skillsync setup` |
| `setup: BLOCKED` → `could not resolve` / `timed out` | brak sieci albo VPN | sprawdź sieć lub VPN; `git ls-remote <url>` musi działać bez pytań |
| `setup: BLOCKED` → `Unknown ref <ref>` i „The ref … does not exist” w kroku `core` | wersja bez zdalnego tagu (build deweloperski) | podaj istniejący tag, gałąź albo commit: `skillsync setup --core-ref <ref>`; `main` nie jest używany automatycznie |
| `setup:` ostrzeżenie `git user.email is not set` | adres autora nie jest ustawiony przed dodaniem warstw | `git config --global user.email "<adres>"`, potem `skillsync layers check` |
| `setup: BLOCKED` → `… is not empty` (organizacja) | przerwane klonowanie zostawiło katalog warstwy | usuń wskazany katalog (`rm -r <ścieżka>`; nie ma go w configu) i uruchom `setup` ponownie |
| `setup: BLOCKED` → `already configured with a different kind or source` | id warstwy istnieje z innym adresem albo rodzajem | zmień ją poleceniami `skillsync layers …`; `setup` nie nadpisuje warstw |
| `setup: FAIL` → `layers check` (np. `symlink-in-layer`) | `layers check` zgłasza problem w warstwie | kod w wypisie; napraw warstwę według [layers-authoring](layers-authoring.md) i uruchom `skillsync layers check` |
| `setup` z `--yes` → `the config already has layer_rules: pass --match` | reguły już są, a `--yes` nie wie, który projekt ma używać warstwy | podaj `--match <glob>` |
