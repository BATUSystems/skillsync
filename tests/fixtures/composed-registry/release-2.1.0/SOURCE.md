# Rejestr kompozytów wydania 2.1.0 do testu zgodności (K20, CORE-2400-LANG F3a)

Źródło: tag `v2.1.0` (commit `b830df6d80b09a9786516f54f686c2a2b1a75c37`), plik `skillsync_workflow/cli.py`
(sha256 całego pliku w tagu `1f91f2fbcc0624910f13f797b8294db89b19f45aac1dffc2c3e3a82fd68c2929`). Fikstura służy wyłącznie testowi
`tests/test_skillsync_composed_registry.py`: prawdziwy kod rejestru i sprzątania 2.1.0 (`update_composites`, `_update_registry`,
`_read_registry`, `_sweep_composite`) uruchomiony na katalogu `composed/` zapisanym przez 2.4.0 niczego z niego nie usuwa i nie zgłasza
błędu. Test działa bez sieci i bez gita. **Nie aktualizuj tego pliku przy zmianach generatora.**

## `registry_functions.py`

Każdy blok leży między znacznikami `# >>> v2.1.0 skillsync_workflow/cli.py L<od>-L<do> sha256=<sha bloku>` i `# <<<` i jest bajtową
kopią podanych linii (sha liczone z tekstu linii zakresu, UTF-8, z końcowymi `\n`). Poza blokami jest tylko klej (`glue:`): zmienna
`COMPOSED_ROOT` (wskazuje katalog `composed/`, w 2.1.0 `_layers_module().composed_root()`), `LayerError` i `_layers_module()`.

| Linie | Zawartość | sha256 bloku |
|---|---|---|
| 72-74 | `write_text_lf` | `39db778e9f942d59bc1b8e596057916a526d7c535273cff63501b5ea4eecf99c` |
| 1961-1966 | `COMPOSED_REGISTRY`, `COMPOSED_LOCK`, `LOCK_TIMEOUT_SECONDS`, `_composite_warned`, `_composed_lock`, `_layer_links_cache` | `45f26f855a3338b524ee4dc32d9385e5ccc1b0ed188afe4ad83cf0e61f54c328` |
| 1969-2023 | `_lock_timeout`, `acquire_composed_lock`, `release_composed_lock` | `5daaa39586b8d52ab01b7700f899836c230547d4b015deaff346413e532b0685` |
| 2044-2111 | `_WINDOWS_PATHS`, `_link_text`, `_composite_entries`, `_orphan_target`, `_sweep_composite` | `022cfffa8aa7671451f76ce83e8c7fb8af824166db5e58308128ba55acb178d3` |
| 2208-2215 | `_registered_hashes` | `fe349f0210fdabe1be4bbd14dc8a6d4916b9c0b48e737d17326d4ef19da0e8d9` |
| 2282-2344 | `_read_registry`, `update_composites`, `_update_registry` | `b74bd75249679220cb0a943f312fb0571a737d80956820235d08337e80250265` |

- sha256 pliku `registry_functions.py`: `c1cc1995781bfd166e3cabb827ef2de6501bbaebaa9c4735ec575528b7841ddc`
- sprawdzenie bloku: `git show v2.1.0:skillsync_workflow/cli.py | sed -n '2282,2344p' | sha256sum`
- odtworzenie fikstury: `git show v2.1.0:skillsync_workflow/cli.py`, bloki z tabeli w tej kolejności pod klejem z początku pliku.

Kluczowe zachowanie 2.1.0 (K20, C1): `_update_registry` czyta tylko `composed/.projects.json`, usuwa wpisy, których klucz nie jest istniejącym
katalogiem, i sprząta `composed/<skill>/<hash>` poza hashami z tego pliku; `root.iterdir()` pomija nazwy z kropką (`.en/`, `.lock`) i pliki
(`.projects.lang.json`).
