---
title: "Pełny bieg testów pada na strażniku real-state, gdy ktokolwiek dotknie gitem prawdziwych klonów warstw"
tags: [testing, layers, lease, dispatch, flaky, git]
paths: ['tests/layers_helpers.py', 'tests/test_skillsync_workflow.py', 'tests/test_skillsync_state_guard.py']
source: 'INST-1, bieg pełny 2026-11-09 10:22–11:10: po 1 FAIL w każdym trybie, za każdym razem inny test; mtime .git/index klonów warstwy core i warstwy organizacji 10:39 i 10:53'
verified: 2026-12-05
---
**Objaw:** w pełnym zestawie pada jeden losowy test z asercją „test touched real Skillsync state dirs”
(`tests/layers_helpers.py:real_state_snapshot`, cleanup w `test_skillsync_workflow.py`). Padający test zmienia się między biegami,
a sam w izolacji przechodzi.

**Przyczyna:** strażnik porównuje rozmiar i mtime plików pod `~/.local/share/skillsync` przed i po teście. Komenda git albo
skillsync na prawdziwym klonie warstwy, która zmienia porównywany plik (`HEAD`, `config`, `packed-refs`, ref lub log gałęzi spoza
dołączonych worktree, plik warstwy), np. `skillsync pull` albo `fetch` przynoszący nowe commity, daje różnicę testowi, który akurat
biegł. Sprawcą jest proces zewnętrzny (inna sesja, Dyspozytor, usługa watch), nie kod pod testem.

**Reguła:**
- W trakcie `LEASE` pełnego biegu nikt (karty, Dyspozytor, watch) nie dotyka gitem ani komendami skillsync prawdziwych klonów warstw
  i configu maszyny. Usługę watch na czas biegu zatrzymaj (`skillsync-ctl stop`) albo przyjmij ryzyko jednego FAIL.
- Taki FAIL rozstrzygaj dowodem, nie powtórką w ciemno: `find ~/.local/share/skillsync -newermt <start biegu>` pokazuje dotknięte
  pliki, a nanosekundowe mtime z komunikatu asercji przeliczone na czas wskazują chwilę ingerencji. Potem powtórz tylko padnięty moduł
  (`python3 -m unittest discover -s tests -p "test_skillsync_<moduł>.py"`; moduły importują się nawzajem, więc nie przez `tests.<moduł>`).
- Dowodem końcowym pełnego zestawu jest CI PR, które ma własny, czysty HOME.

**Czego strażnik nie liczy:** metadanych katalogów pod `composed` (`cache/composed` na Windows), wpisów rejestru
`composed/.projects.json` dla projektów spoza katalogu tymczasowego (przepisanie ich przez `skillsync link` innej sesji nie powoduje porażki, ale utworzenie lub usunięcie composite tak), plików
`FETCH_HEAD`, `.git/index`, `*.lock` i `gc.pid` w `.git` oraz tego, co zapisuje praca w dołączonym worktree (`worktrees/`,
`objects/`, refy i logi gałęzi tam wyciągniętych). Commit w dołączonym worktree nie czerwieni; usunięcie lub przełączenie worktree
z gałęzią, dodanie go na istniejącej gałęzi, rebase i `push -u` nadal mogą, więc reguła o `LEASE` obowiązuje. Pełna lista i cena:
`docs/development.md`, „Kontrola izolacji stanu”.

**Jak wykryć:** komunikat „test touched real Skillsync state dirs” podaje do 10 zmienionych ścieżek (`<ścieżka>: <przed> -> <po>`),
więc sprawcę ustalasz z samej różnicy.
