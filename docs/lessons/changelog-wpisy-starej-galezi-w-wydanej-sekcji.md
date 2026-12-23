---
title: "Przeniesienie starszej gałęzi: wpisy [Unreleased] wchodzą bez konfliktu do wydanej sekcji changeloga; porównaj wydane sekcje z bazą"
tags: [skillsync, changelog, git, merge, cherry-pick, release]
source: "przeniesienie paczek 2.9.0 na bazę 2.10.0 (PR #122); reguła: library/skills/workflow/references/release.md, punkt o changelogu"
verified: 2026-12-20
---
**Objaw:** gałąź odbita przed wydaniem 2.8.0 dopisała wpis do `[Unreleased]`. Po scaleniu na bazę, w której ta treść jest już sekcją `[2.8.0]`,
wpis stoi w `[2.8.0]`, a `[Unreleased]` jest bez niego. Git nie zgłasza konfliktu. Z pięciu paczek trzy weszły do głównego `CHANGELOG.md`
bez konfliktu i wszystkie trzy do złej sekcji.

**Przyczyna:** scalenie trójstronne dopasowuje otoczenie wpisu, nie nagłówek sekcji. Wydanie zmienia nagłówek nad tym samym otoczeniem,
więc otoczenie z gałęzi pasuje do sekcji wydanej wersji.

**Reguła:** właścicielem reguły jest `release.md` („Po scaleniu albo rebase porównaj sekcje każdego changeloga”). Przy przenoszeniu gałęzi
starszej niż ostatnie wydanie wykonaj to porównanie dla każdej gałęzi osobno, przed commitem, także gdy scalenie przeszło bez konfliktu.

**Jak wykryć:** wydane sekcje mają być takie same jak w bazie (kod 0, brak wyjścia); `<baza>` to commit, na który przenosisz:

```bash
for f in CHANGELOG.md library/CHANGELOG.md; do
  diff <(git show <baza>:$f | sed -n '/^## \[[0-9]/,$p') <(sed -n '/^## \[[0-9]/,$p' $f)
done
```

`docs/upgrading.md` ma inny układ nagłówków: porównaj go osobno. `test_skillsync_changelog_breaking` tego nie wykrywa, bo sprawdza tylko,
czy sekcja Breaking każdego wydania ma treść.

**Granice aktualności:** commit, który sam tworzy sekcję wydania, zawsze pokaże różnicę; wtedy porównuj z bazą sprzed wydania, pomijając nową sekcję.
