---
title: "Nowa reguła haka bezpieczeństwa: testuj bliskie warianty tej samej klasy (znana zmienna, limity, ogromne liczby), nie tylko przypadek z raportu"
tags: [skillsync, hooks, guard, secrets, review, tests, fail-open]
paths: ['library/hooks/guard-commands.py', 'tests/test_skillsync_guard_secrets.py', 'tests/test_skillsync_guard_publish.py']
source: "'CORE-2101-A9 A-6: trzy rundy niezależnego przeglądu; r1 `cd \"$HOME/.ssh\" && cat id_rsa` i klamry {a..b} oraz powyżej 64 słów; r2 {1..<4400 cyfr>} (ValueError, fail-open granicy publikacji) i `cd $PWD`; commity 253bc4f6, d414c72b'"
verified: 2026-12-02
---
**Objaw:** poprawka jednego wariantu zostawiała sąsiedni: `cd ~/.ssh` było odmawiane, a `cd "$HOME/.ssh"` przechodziło; limit 64 słów klamer dawał ciche przejście; po dodaniu sekwencji `{a..b}` ogromna liczba (ponad 4300 cyfr) rzucała `ValueError`, a błąd własny haka to fail-open.

**Przyczyna:** testy pisane pod przypadek z raportu i pod implementację. Wariant, którego autor nie wymyślił, wychodził dopiero z niezależnego przeglądu i z próby na żywym haku.

**Reguła:**
1. Dla każdej nowej reguły haka zapisz klasę wejść (zmienna znana i nieznana, formy `${X:-y}`, `$PWD`, sekwencje i listy, rozmiary graniczne, liczby ponad limit typu int, nieparzyste znaki) i dla klasy zrób tabelę: odmowa, przejście, przejście z komunikatem.
2. Każde nowe parsowanie liczb i rozwijanie ma test na wartość, która nie mieści się w limicie (nie rzuca; ścieżka „za dużo” = odmowa albo komunikat).
3. Recenzentowi bez możliwości uruchamiania kodu nie wierz na słowo: potwierdź znalezisko komendą na prawdziwym haku (hak czyta `secret-files.json` leżący obok skryptu; bez niego nic nie jest odmawiane).

**Jak wykryć:** klasa `BraceAndDirectoryFixes` w `tests/test_skillsync_guard_secrets.py` i `PublishBraceSequences` w `tests/test_skillsync_guard_publish.py`; mutacja: usunięcie `BRACE_DIGITS` albo `SecretReads.join` musi zaczerwienić te klasy.
