---
title: "Log maskuj w ujściu, nie w wywołaniach: nowe wywołanie `log` bez maski przecieka, a maska po cięciu tekstu może nie złapać sekretu"
tags: [skillsync, dashboard, logs, redact, secrets, fail-open, stderr]
paths: ['skillsync_workflow/dashboard/http.py', 'skillsync_workflow/dashboard/token.py', 'skillsync_workflow/status.py', 'tests/test_skillsync_dashboard_log_mask.py']
source: "commity 1574226e i 85962fd6 (CORE-2120-ROUTE-LOG-MASK): w dashboard/http.py około 30 wywołań log bez maski, w tym error {route}: {exc!r}; wzorzec redact przed cięciem już w status._message"
verified: 2026-12-29
---
**Objaw:** w procesie `skillsync dashboard serve` tekst wyjątku trasy (`error /api/…: {exc!r}`), traceback błędu wewnętrznego wbudowanej aplikacji prototypów i ostrzeżenie startu (`WARNING: dashboard serve: …`) trafiały na stderr z wartością sekretu ze środowiska. Odpowiedź HTTP 500 była czysta, więc test samej odpowiedzi tego nie widział.

**Przyczyna:** maska `redact` była wołana w pojedynczych miejscach (tam, gdzie autor o niej pomyślał). Funkcja `log` drukowała `msg` wprost, a trzy dalsze ujścia (strumień `sys.stderr` przekazany do wbudowanej aplikacji, `print(..., file=sys.stderr)` w `token.py`, `handle_error` serwerów z biblioteki standardowej) w ogóle nie przechodziły przez maskę. Powód nieczytelnego manifestu głównego checkoutu był dodatkowo sklejany w jedną linię i cięty, zanim maska `log` go zobaczyła; sklejony albo obcięty fragment sekretu nie pasuje już do listy sekretów.

**Reguła:**
1. Maskuj w miejscu, przez które przechodzi każda linia logu (funkcja `log`, strumień zapisu, jedyny `print` do stderr), a nie w każdym wywołaniu. Nowe wywołanie `log(f"… {exc!r}")` ma być bezpieczne bez pamiętania o masce.
2. Maskę nakładaj na pełny tekst przed sklejeniem i przed cięciem (`redact(text)[:n]`, a nie `redact(text[:n])`), bo cięcie może zostawić fragment, którego maska już nie dopasuje.
3. Strumień przekazany do obcego kodu (wbudowana aplikacja, biblioteka) jest ujściem: opakuj go obiektem z `write`, który maskuje, a nie przekazuj `sys.stderr`. Biblioteka standardowa ma własne ujście: `socketserver.BaseServer.handle_error` drukuje traceback wyjątku z obsługi zapytania przez `traceback.print_exc`, więc każda klasa serwera procesu (także dziedzicząca z obcego modułu) nadpisuje `handle_error` i pisze przez maskujące `log`.
4. Test ujścia wymaga sekretu w środowisku, wyjątku z sekretem w treści i sprawdzenia stderr; sprawdzenie samej odpowiedzi HTTP nie wystarcza.
5. Maska nie łapie sekretu, który `repr` zapisał inaczej (znaki ucieczki, znaki spoza ASCII; także w tracebacku) ani krótszego niż próg `redact`. To ryzyko szczątkowe, opisane w `docs/security.md` (Kokpit w sieci lokalnej), nie do ukrycia w kodzie wywołania.

**Jak wykryć:** `grep -n "file=sys.stderr\|sys.stderr" skillsync_workflow/dashboard/*.py` (ujścia bez maski); `grep -rn "class .*HTTPServer\|handle_error" skillsync_workflow/dashboard/` (każdy serwer ma `handle_error` przez `log`); `grep -n "{exc!r}" skillsync_workflow/dashboard/http.py` (wyjątki w logu); `grep -n "redact" skillsync_workflow/dashboard/http.py skillsync_workflow/dashboard/token.py` (maska w ujściu). Test `tests/test_skillsync_dashboard_log_mask.py` musi być czerwony po usunięciu maski w `log`, w strumieniu wbudowanej aplikacji, w `handle_error` któregoś serwera albo w `token.py` oraz po przeniesieniu maski za cięcie tekstu.
