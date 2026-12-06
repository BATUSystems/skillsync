---
title: "Sprawdzona ścieżka nie jest sprawdzonym odczytem: „sprawdź ścieżką, potem otwórz po ścieżce” to okno wyścigu, odczyt idzie z uchwytu otwartego bez podążania za linkiem"
tags: [skillsync, dashboard, security, filesystem, race, symlink]
paths: ['skillsync_workflow/doc_open.py', 'skillsync_workflow/dashboard.py', 'skillsync_workflow/dashboard_http.py', 'skillsync_workflow/dashboard_history.py', 'skillsync_workflow/testing/test_gate.py', 'tests/test_skillsync_doc_open.py', 'tests/test_skillsync_dashboard_safe_read.py', 'tests/test_skillsync_dashboard_safe_read_docs.py', 'tests/test_skillsync_dashboard_safe_read_http.py']
source: "docs/specs/2026-12-06-core-2800-plan-read.md, sekcja Pomiar (e65858f6): wyścig 2056 wywołań build_status, 135 wyjątków przy usuwaniu planu, 240 z 1785 raportów z treścią spoza drzewa przy podmianie planu na link, HTTP 500 dla GET /api/status; plan 2026-12-06-core-2800-plan-read.md, kroki F1-F3 (commity 0bb1c549, c134f830, 47c639cf); skillsync_workflow/doc_open.py (open_doc, Doc)"
verified: 2026-12-06
---
**Objaw:** strona Kokpitu dostaje HTTP 500 (`FileNotFoundError`), gdy plan zostanie usunięty między sprawdzeniem ścieżki a odczytem. Gdy plan zostanie podmieniony na dowiązanie do pliku spoza projektu, treść tego pliku wraca w `plan`, `docs`, `progress` albo `acts` odpowiedzi `/api/status`, także dla czytelnika bez logowania. Zmierzone w specu: przy podmianie 240 z 1785 raportów miało treść spoza drzewa.

**Przyczyna:** wzorzec „sprawdź (`resolve`, `is_symlink`, `lstat`), potem otwórz po ścieżce (`read_text`, `read_bytes`, `open`, `file_sha(path)`)”. Sprawdzenie dotyczy nazwy, a otwarcie dotyczy tego, co wtedy leży pod nazwą. Między tymi wywołaniami plik można usunąć albo podmienić. Ten sam błąd jest w każdym czytniku, który rozdziela sprawdzenie i odczyt: wybór planu, spec, `docs[]`, `checkpoints.md`, historia, `/api/doc`.

**Reguła:**
- Dokument z projektu otwieraj jednym przejściem: `doc_open.open_doc(root, cel)`. Czytnik nie podąża za dowiązaniem po drodze i odrzuca wszystko, co nie jest zwykłym plikiem (dowiązanie, FIFO, katalog).
- Treść, `fileSha` i `mtime` bierz z tego samego uchwytu (`Doc.read`, `Doc.sha`, `Doc.info`). Uchwyt zamykaj (`with`), także przy trafieniu w pamięci podręcznej.
- Nie dodawaj drugiego `resolve` ani `stat` po ścieżce „dla pewności” po otwarciu: sprawdzają nazwę, nie obiekt, który właśnie czytasz.
- Brak dokumentu (`OSError` z czytnika) zamieniaj na „brak” (pominięcie w liście, `None` w `build_status`, 404 w `/api/doc`). Nie zamieniaj go na drugi odczyt po ścieżce i nie pozwalaj mu wyjść jako 500.
- Pamięć podręczna działa na `stat` otwartego pliku (`st_dev`, `st_ino`, `st_mtime_ns`, `st_ctime_ns`, rozmiar), nie na `stat` ścieżki wykonanym osobno.
- Na Windows nie ma `dir_fd`, więc ochrona jest zawężona, nie zamknięta (`doc_open`: `lstat`, `fstat`, `realpath`, `samestat`, do 3 prób). Nie opisuj tego jako pełnej ochrony.

**Jak wykryć:**
- Testy: `tests/test_skillsync_doc_open.py` (uchwyt, dowiązanie na drodze, FIFO, podmiana w oknie), `tests/test_skillsync_dashboard_safe_read.py`, `tests/test_skillsync_dashboard_safe_read_docs.py`, `tests/test_skillsync_dashboard_safe_read_http.py` (`/api/doc`: 404 zamiast 500 i zamiast treści; `/api/status` bez treści spoza drzewa).
- Przegląd: `grep -n "read_text\|read_bytes\|open(\|file_sha(" skillsync_workflow/dashboard*.py skillsync_workflow/testing/test_gate.py` — każdy odczyt dokumentu projektu, który idzie do odpowiedzi albo do cache, ma iść przez `doc_open`. Wyniki spoza tej listy (`metrics`, pliki biegu, prototypy) to osobna pozycja, nie błąd tej reguły.
- Pokrewne: `przenosny-odczyt-obcych-drzew.md` (`O_NOFOLLOW` i `samestat` w `retro`), `atomowa-zamiana-omija-tylko-do-odczytu.md`.
