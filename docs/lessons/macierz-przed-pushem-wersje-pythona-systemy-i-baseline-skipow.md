---
title: "Trzy czerwone obroty CI 1.4.1: macierz przed pushem (Python 3.11, Windows 3.13, macOS, check_skips na logach wszystkich systemów)"
tags: [skillsync, ci, windows, macos, python, tests, skips, process]
paths: ['tests/test_skillsync_runs_rooted.py', 'tests/test_skillsync_isabs.py', 'tests/skip-baseline.json', 'scripts/check_skips.py', 'skillsync_workflow/fsutil.py']
source: 'wydanie 1.4.1: PR #70 (Python 3.11), run e2c0189 (Windows 3.13, isabs), run 907bd78 (macOS, kategoria skipa); PR #122 (2.10.0, skip zależny od systemu)'
verified: 2026-12-21
---
**Objaw:** trzy kolejne obroty CI po lokalnie zielonych biegach. (1) Python 3.11: nowy test podmieniał `os.name` na `nt`, a `Path(text)` w `runs._is_rooted` próbował wtedy utworzyć `WindowsPath` (na 3.12+ nie): sześć błędów. (2) Windows z Pythonem 3.13: `ntpath.isabs('/x')` jest od 3.13 False (do 3.12 True), więc reguły warstw ze ścieżką od `/` przestały pasować i hook ze ścieżką `/…` nie był sprawdzany. (3) macOS: dopisane przeze mnie fragmenty kategorii skipów (`posix-only`) przechwyciły powód „Linux ownership backend” przed właściwą kategorią (`linux-only-env`), bo `check_skips` bierze pierwszą pasującą kategorię.
**Przyczyna:** biegi szły na interpreterze stacji (3.14) i na jednym systemie, a baseline skipów nie był sprawdzony na logach pozostałych systemów.
**Reguła:** przed pushem macierz z `library/skills/feature/references/prepush-matrix.md`: Linux na 3.11 i na interpreterze stacji, Windows 3.11/3.12/3.13 w środowisku jak runner (pusty profil, PATH bez `skillsync`), macOS dla zmian HTTP/plików/sygnałów, `check_skips` z baseline po zmianie na logach `-v` wszystkich systemów; nowe fragmenty kategorii skipów sprawdź na samospójność (każdy fragment klasyfikuje się do własnej kategorii). Ścieżki rootowane na Windows rozstrzyga `fsutil.isabs`, nie `os.path.isabs`. Samodzielne skrypty (hooki w `library/hooks/`) nie importują `fsutil`: mają własne `isabs`, a strażnik AST w `test_skillsync_isabs` pilnuje gołego `os.path.isabs` także tam (1.8.0: hak odmawiał mimo wpisu `delete_allow` na Windows 3.13, lokalna macierz Windows nie obejmowała 3.13).
**Dodatek (paczka D 1.5.0):** po zmianie funkcji produktu powtórz WSZYSTKIE moduły, które ją dotykają (grep po nazwie w `tests/`): strażnik AST przeciw nowym `os.path.isabs` wyszedł czerwony dopiero w przeglądzie, bo po zmianie hooków uruchomiłem tylko moduł hooków.
**Jak wykryć:** `python3 -m unittest discover -s tests -p test_skillsync_<moduł>.py` na `python3.11`; grep po `os.path.isabs` w produkcie; `scripts/check_skips.py <log> --system <os> --mode <tryb>` na logach CI (`gh api --allow-escape-sequences repos/<org>/<repo>/actions/jobs/<id>/logs`).

**Dodatek (2.10.0, skip zależny od systemu):** nowy test z `skipUnless`/`skipIf` zależnym od systemu dostaje wpis w `tests/skip-baseline.json` w tym samym
commicie, na każdym kluczu `<system>/<tryb>`, na którym się pominie. Objaw braku: wszystkie testy zielone, a zadania Windows czerwone w kroku `check_skips`
(2.10.0: dwa zadania przez jeden test FIFO, `test_skillsync_doc_open_b.Stat.test_a_fifo_is_none_without_blocking`). Zielony `check_skips` na Linuksie tego nie wykryje,
bo tam test się wykonuje. Trzy pułapki: (1) notatka „baseline nie ma wpisów dla Windows” była nieprawdziwa (`windows-latest/copy` miał ich 597), więc sprawdź klucz
w pliku; (2) `windows-latest/symlink` ma `null`, więc lokalny log Windows sprawdzony z `--mode symlink` tylko ostrzega i kończy się bez błędu; porównaj listę pominięć
z kluczem `windows-latest/copy`, którego używa CI; (3) wpis, który paczka powinna mieć, sprawdź także przy przenoszeniu jej na nową bazę.

**Biegi na wspólnej maszynie:** procesy zatrzymuj tylko po własnym PID (albo własnej grupie lub scope `systemd-run`), nigdy `pkill -f` po wzorcu nazwy (zabija cudze biegi); równoległe biegi dostają rozłączne plasterki portów (`SKILLSYNC_TEST_DASHBOARD_PORTS`).

**Zakres macierzy:** pełna macierz idzie raz, na gałąź wydania; gałąź robocza dostaje dowód punktowy (zmienione moduły na Windows 3.11/3.12/3.13 i macOS dla HTTP, plików i sygnałów), bo maszyny są wspólne dla projektów.
