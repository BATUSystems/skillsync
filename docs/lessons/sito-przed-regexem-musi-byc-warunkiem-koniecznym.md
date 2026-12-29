---
title: 'Sito przed regexem musi być warunkiem koniecznym wzorca: casefold zamiast lower, bez liter wrażliwych na wielkość w słowie sita, a test różnicowy z zamrożonym starym kodem'
tags: [skillsync, secrets, masking, regex, performance, unicode, tests]
paths: ['skillsync_workflow/common.py', 'tests/test_skillsync_redact_differential.py', 'tests/test_skillsync_redact_linear.py', 'tests/perfpy_reference.py', 'skillsync_workflow/mask_sieve.py', 'tests/redact_reference.py']
source: 'Specyfikacja CORE-2700-PERFPY, sekcja Ryzyka (wiersz o sicie w maskowaniu) i Strategia testów (2026-12-04); kod skillsync_workflow/common.py:_run_stages (docstring, sita casefold) i skillsync_workflow/mask_sieve.py (FOLD_LETTERS, 29.12.2026); bramka P6 (pre-implement-p6.md, 5.12.2026); przegląd kodu 5.12.2026 bez uruchomienia testów'
verified: 2026-12-29
---
**Objaw:** przy przyspieszaniu maskowania sito (sprawdzenie słowa kluczowego przed wzorcem) mogłoby przepuścić sekret, który wzorzec z `re.IGNORECASE` by złapał. To ryzyko zidentyfikowane w specyfikacji i bramce, a nie zaobserwowany wyciek: wzorce są pisane z `(?i)`, a sito czyta tekst innym sposobem niż wzorzec.

**Przyczyna:** `(?i)` w Pythonie dopasowuje więcej znaków niż `lower()` widzi:
- `ſ` (długie s, U+017F) jest już małą literą, więc `lower()` go nie zmienia; wzorzec `(?i)s` go łapie, a sito szukające `s` w `text.lower()` nie.
- Znak Kelvina (U+212A) i `k`: wzorzec łapie oba; `casefold()` daje `k` dla obu.
- Wielka `İ` (U+0130) i mała `ı` (U+0131) pasują do `(?i)i`, a `casefold()` zostawia `ı` bez zmian, z `İ` zaś daje `i` z kropką łączącą (U+0307), więc słowo z `i` w środku nie zostanie znalezione. Dlatego słowo sita nie może zawierać litery `i`.

Sito jest warunkiem koniecznym tylko wtedy, gdy każde trafienie wzorca musi zawierać słowo sita w tej samej postaci, w jakiej je szukamy. Każde odstępstwo cicho wyłącza wzorzec dla części wejść.

**Reguła:**
- Słowa sita szukaj w `text.casefold()`, nie w `text.lower()`. Wyjątek: sito, które potrzebuje pozycji w tekście (`mask_sieve`), bierze `lower()`, bo `casefold()` zmienia długość; najpierw odrzuca wtedy cały tekst z `ſ`, znakiem Kelvina, `İ` lub `ı` (`FOLD_LETTERS`, zbiór wyprowadzony w teście z całego Unicode) i oddaje go pełnemu przebiegowi. Zamrożony tekst złożony z liter wymienionych wyżej jest wejściem testu.
- Słowo sita nie zawiera litery `i` (ani żadnej litery z równoważnościami Unicode, których nie znasz). Dla wzorca bez takiego literału sita nie stosuj.
- Sito dotyczy całego tekstu, nie pojedynczej linii, bo wzorzec może objąć kilka linii (praca na oknach linii wymaga marginesu i bezpiecznika: [maska sekretów](maska-sekretow-ksztalty-sita-i-fail-open.md), reguła 8); zmiana tekstu przez zamianę `[REDACTED]` nie tworzy nowego słowa sita.
- Przed zmianą kodu zamroź w teście kopię starej funkcji i porównuj nowe wyjście ze starym na korpusie: zwykłe przypadki, wielkość liter, cudzysłowy, końce linii Windows, słowa na granicy linii i ciągi z powyższymi znakami Unicode. Test różnicowy ma być zielony przed zmianą, czyli dowodzić zgodności ze starym zachowaniem.
- Po dodaniu sita sprawdź, że każde wejście dodatnie i każde wejście wrogie strażnika czasu nadal dochodzi do wzorca. Sito po cichu rozbraja istniejący test, bez zmiany jego treści: w CORE-2700-PERFPY warunek `@` dla adresów sprawił, że wejścia bez `@` ze strażnika liniowości (`tests/test_skillsync_redact_linear.py`) przestały uruchamiać wzorzec URL i kwadratowe cofanie przeszłoby niezauważone. Takie wejścia dostają też wariant z `@`.
- Wzorce stojące za sitami są przypięte w teście różnicowym: zmiana wzorca wymaga sprawdzenia jego sita.

**Jak wykryć:**
- `grep -n "casefold\|lower()\|IGNORECASE\|(?i)" skillsync_workflow/common.py skillsync_workflow/mask_sieve.py`: sito na `lower()` bez odrzucenia `FOLD_LETTERS` albo słowo sita z `i` przy `(?i)` wzorcu to błąd.
- `python3 -c "print('ſecret'.lower(), 'ſecret'.casefold())"` pokazuje różnicę (`ſecret` i `secret`).
- Test różnicowy: `tests/test_skillsync_redact_differential.py` porównuje `common` z zamrożoną kopią (`tests/redact_reference.py`; `tests/perfpy_reference.py` to starsza kopia sprzed sit) na tym samym korpusie i wymaga identycznego tekstu; nowe przypadki Unicode dodawaj do jego korpusu.
