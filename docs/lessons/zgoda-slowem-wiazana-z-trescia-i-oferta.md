---
title: "Zgoda słowem musi wskazywać treść i konkretną ofertę: sam kod treści przepuszcza starą linię po zastąpieniu, wygaśnięciu albo unaccept"
tags: [skillsync, prototype, acceptance, consent, chat, replay, security, review]
paths: ['skillsync_workflow/prototype.py', 'skillsync_workflow/protocol_tokens.py', 'skillsync_workflow/prototype_server.py', 'tests/test_skillsync_prototype_chat_accept.py', 'tests/test_skillsync_protocol_tokens.py']
source: '.skillsync/runs/2026-11-30-core-2101-acceptword/code-review-F1-1.md (MAJOR-1: linia nie jest związana z ofertą; po wygaśnięciu albo unaccept stara linia przechodzi wobec nowej oferty na tej samej treści); f1-impl-report.md, odstępstwo 4 (identyczna oferta = identyczna linia); q9.md i spec p. 1, 3, 4 (decyzja Q9a: znacznik oferty w linii); kod skillsync_workflow/prototype.py:3574-3604 (znacznik, unikanie powtórki, 32 losowania), 3893-3899 (znacznik linii = znacznik oferty, offerId już w dzienniku)'
verified: 2026-11-30
---
**Objaw:** zgoda wpisywana przez człowieka (linia `AKCEPTUJĘ <slug> v<N> <kod> …`) była związana z treścią (kod z hashy ekranów) i iteracją, ale nie z konkretną ofertą. Po zastąpieniu, wygaśnięciu albo `unaccept` nowa oferta na tej samej treści, iteracji i trybie dawała **identyczną** linię, więc stara wiadomość z historii czatu przechodziła drugi raz. Testy zastąpienia z inną listą ekranów i ze zmianą treści były zielone, bo nie sprawdzały tego przypadku.

**Przyczyna:** wszystkie pola linii były pochodną stanu (treść, iteracja, ekrany), a nie samej oferty. Zużycie oferty i 24 h chronią tylko plik oferty, nie linię: linia nie niosła niczego, co różni dwie oferty na tym samym stanie. Losowy `offerId` w pliku nie pomaga, jeśli nie trafia do tekstu, który wpisuje człowiek.

**Reguła:**
- Tekst zgody, który przepisuje człowiek, niesie i treść (kod z hashy), i identyfikator jednej oferty (tu znacznik: 6 znaków hex losowego `offerId`). Każda nowa oferta ma nowy identyfikator, także na tej samej treści.
- Linia bez identyfikatora albo z uszkodzonym = brak zgody (`chat_word_invalid`); identyfikator inny niż bieżącej oferty = `chat_offer_missing`, zanim porówna się treść.
- Nowy identyfikator nie może powtórzyć identyfikatora poprzedniej oferty ani żadnego zapisanego w dzienniku (losowanie ponowne z limitem; po limicie odmowa `write_failed`, stara oferta zostaje). Zapisany rekord niesie pełny `offerId`, a oferta z `offerId` już w dzienniku jest odmawiana także po przywróceniu pliku.
- Krótki identyfikator ma resztowe ryzyko kolizji (tu 2^-24 dla oferty sprzed dwóch); opisz je w dokumentacji bezpieczeństwa zamiast przemilczać.
- Przy projektowaniu zgody słowem przejdź scenariusz „ta sama treść, nowa oferta” dla każdego sposobu zakończenia oferty: zastąpienie, wygaśnięcie, zużycie i cofnięcie akceptacji.

**Jak wykryć:**
- Test: złóż ofertę, zapisz linię, zakończ ofertę (zastąp identyczną, przestaw zegar o 24 h, `unaccept`), złóż nową ofertę na tej samej treści i podaj **starą** linię: oczekiwany `BLOCKED chat_offer_missing`; nowa linia przechodzi (`tests/test_skillsync_prototype_chat_accept.py`, przypadki D8 i AK10).
- Przegląd: czy w tekście zgody jest coś, czego nie da się wyliczyć ze stanu repozytorium? Jeśli nie, stara wiadomość może przejść ponownie.
- `grep -n "chat_offer_tag\|_taken_chat_tags" skillsync_workflow/prototype.py`: znacznik powstaje z `offerId` i jest sprawdzany przed treścią.
