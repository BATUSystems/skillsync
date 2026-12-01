# Kod wydania 2.1.0 do testu zgodności (AK9 CORE-2101-ACCEPTWORD)

Źródło: tag `v2.1.0` (commit `b830df6d80b09a9786516f54f686c2a2b1a75c37`). Fikstura służy wyłącznie testowi
`tests/test_skillsync_prototype_release_compat.py`: jak wersja 2.1.0 czyta `comments.json` z akceptacją słowem (`via: chat`), jak ją ocenia
`gate`, kto może ją cofnąć i co robi scalanie. Test działa bez sieci i bez gita. **Nie aktualizuj tych plików przy zmianach generatora.**

## `prototype_server.py`

Bajtowa kopia samodzielnego modułu `skillsync_workflow/prototype_server.py` z tagu (tylko biblioteka standardowa, bez importów pakietu;
skopiowany sam ma pusty `__package__`, więc pomocnik ACL Windows jest pominięty, jak w kopii u klienta).

- sha256: `ae2547bbd08508d6ea7c26d13008880ef8c376a600e5de9d25144f7a468c72bd`
- sprawdzenie: `git show v2.1.0:skillsync_workflow/prototype_server.py | sha256sum`

## `prototype_fragment.py`

Ocena `gate` (`prototype_gate`) i sterownik scalania git (`merge-comments --driver`) leżą w `prototype.py`, który zależy od reszty pakietu;
fragment zawiera tylko potrzebne bloki, **każdy przepisany bajt w bajt** z podanego zakresu linii. Blok leży między znacznikami
`# >>> v2.1.0 <plik> L<od>-L<do> sha256=<sha bloku>` i `# <<<`; sha liczone z tekstu linii zakresu (UTF-8, z końcowymi `\n`).
Test sprawdza listę zakresów, liczbę linii i sha każdego bloku. Poza blokami jest tylko klej, każda funkcja z dopiskiem `glue:`:

- `server` wiąże ładujący test z kopią `prototype_server.py` (w 2.1.0: `server = lazy_module(f'{__package__}.prototype_server')`);
- `_settings` zwraca sam katalog prototypów (`<projekt>/<prototype.root>`), bez walidacji manifestu;
- `_driver_directory` zwraca `None`, jak funkcja 2.1.0, gdy katalog bieżący nie jest projektem (wpływa tylko na `missingIterations` przy PASS);
- `safe_report` zwraca raport bez zmian (oryginał zmienia tylko niebezpieczne znaki w tekstach), `emit` zapamiętuje raport i zwraca kod
  z zamrożonego `exit_code` zamiast drukować.

Gałąź `--plan` w `prototype_gate` nie jest używana (jej zależności nie są skopiowane); test woła `gate` dla slugów, jak `prototype gate <projekt> <slug>`.

| Plik w tagu | Linie | Zawartość | sha256 bloku |
|---|---|---|---|
| `skillsync_workflow/prototype.py` | 55-55 | `SLUG_PATTERN` | `0c1a5c4bdac40ff516fda8c9ae2da9404b9893122bad4de9a2fec6a6e5b7a27f` |
| `skillsync_workflow/prototype.py` | 99-104 | `PrototypeError` | `a87130b4c569205e9b75147e29ab7f46c2ed7d41415e533eb2baef01554d3ead` |
| `skillsync_workflow/prototype.py` | 132-133 | `valid_slug` | `547ff127aa14f63099a161e2adc0211f32c443bb055e8c38f4690440ed1badfe` |
| `skillsync_workflow/prototype.py` | 989-1015 | `read_regular_bytes` | `4dc3e01fcd3af2b1bf3767057b631c945148c6f85eb63c5147c2927eeff298cc` |
| `skillsync_workflow/prototype.py` | 1055-1069 | `_relative`, `is_prototype_dir` | `5aa61d6e5a381261e36fa5eeef9b60800b161f3a096fde564f43b8bb92cfe262` |
| `skillsync_workflow/prototype.py` | 1631-1631 | `MAX_COMMENTS_READ` | `e1aa52a065a9b0b9db76be725dba82834dd8ac25a0a24e6941166fcad8b36062` |
| `skillsync_workflow/prototype.py` | 3250-3255 | `_server_blocked` | `64dc38387ca57297084fa0bc70fdce8db343b8fb8e9b24b4d3551487e77b019d` |
| `skillsync_workflow/prototype.py` | 3270-3271 | `_store` | `3527ede0624432036a5c071d80b4903e0da76a18ec20a5de2559323161d49705` |
| `skillsync_workflow/prototype.py` | 3489-3492 | `_blocked` | `d00816bbe55303697a0a26f162a8be5500bf8fe176f339788e055f76716da10d` |
| `skillsync_workflow/prototype.py` | 3726-3852 | `prototype_gate` | `41ef066f0f8f49fe939862b425092128037e2d4a9e63f01c4ca32bd4f40a924d` |
| `skillsync_workflow/prototype.py` | 4118-4142 | `_read_comments_file`, `_merge_report` | `6b7dea90eee00c039c67c4b3197e5f5ec2ba662fe1bf6f425c0672ba856cd900` |
| `skillsync_workflow/prototype.py` | 4177-4192 | `merge_comments_driver` | `a9177b7695e4905329b6259fe83a31d9bb7ae0782f5c3fa52109444c9b18aa22` |
| `skillsync_workflow/prototype.py` | 5350-5370 | `_merge_comments_handler` | `a4bcc5fe09ba3b75822dc606f310893a208804e818f82db4e2ab90b19dfc3a82` |
| `skillsync_workflow/common.py` | 195-196 | `exit_code` | `6ad1050dafb43ad5c93e4328925fbaa66d3f76b774dd7e453db1ff6f46611d0f` |

Całe pliki w tagu: `prototype.py` sha256 `4d6c5613968d9132c72648b31ee152bd6b55960947de50b5a7e1bab158d30ff0`,
`common.py` sha256 `58ca83a91af8f7e1c98cd4ffa61c1cff51ccc4813b2512fd1f1585760a488341`.
Sprawdzenie bloku: `git show v2.1.0:skillsync_workflow/prototype.py | sed -n '3726,3852p' | sha256sum`.
