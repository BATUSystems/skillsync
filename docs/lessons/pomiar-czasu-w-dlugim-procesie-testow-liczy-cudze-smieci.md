---
title: "Pomiar czasu w długim procesie testów liczy cudze śmieci, a gc.collect przed każdym pomiarem płaci za całą stertę"
tags: [skillsync, python, testing, performance, gc]
paths: ['tests/test_skillsync_unified_render_guard.py']
source: 'tests/test_skillsync_unified_render_guard.py (timed, test_the_time_grows_in_line_with_the_text); CI 2.8.2 (macOS 3.12: 195,8 s po dodaniu gc.collect); pomiar na stacji 2026-12-14'
verified: 2026-12-14
---
**Objaw:** test porównujący dwa czasy pada tylko w pełnym biegu; po dodaniu `gc.collect()` przed pomiarem przestaje padać, ale trwa od kilku do kilkunastu razy dłużej niż przedtem.

**Przyczyna:** w długim procesie testów sterta jest duża. Pełne zbieranie trafia losowo w jeden z pomiarów, a wywoływane przed każdym z setek pomiarów przechodzi za każdym razem całą stertę.

**Reguła:**
- Przed serią pomiarów: `gc.collect(); gc.freeze()` i `self.addCleanup(gc.unfreeze)`; `gc.collect()` przed każdym pomiarem zostaje i obejmuje już tylko nowe obiekty.
- `freeze` i `unfreeze` działają na cały proces: `unfreeze` odmraża też to, co zamroził ktoś inny.
- Zbieracza nie wyłączaj: koszt mierzonego kodu ma zostać w pomiarze.

**Jak wykryć:** uruchom test w procesie z balastem (np. 1,5 mln słowników z listą) i porównaj czas z biegiem samego modułu.
