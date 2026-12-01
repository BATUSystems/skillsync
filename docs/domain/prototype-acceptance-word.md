---
title: "Akceptacja prototypu słowem w czacie sesji: oferta, kod treści, znacznik, kto przyjmuje słowo i czym różni się od słów zgody GO/CP"
tags: [skillsync, prototype, acceptance, consent, chat, security, terminology, gate]
paths: ['skillsync_workflow/prototype.py', 'skillsync_workflow/prototype_server.py', 'skillsync_workflow/protocol_tokens.py', 'skillsync_workflow/dashboard_http.py', 'library/hooks/guard-commands.py', 'library/skills/prototype/**', 'library/instructions/_base.md', 'tests/test_skillsync_prototype_chat_accept.py', 'tests/test_skillsync_prototype_chat_view.py']
source: 'spec i plan CORE-2101-ACCEPTWORD (decyzje właściciela Q1-Q9, przekazane przez koordynatora i potwierdzone w sesji wykonawcy 2026-11-30); kod skillsync_workflow/prototype.py:3569-3604 (offerId, znacznik, 32 losowania), 3666-3749 (--offer), 3752-3775 (chat_acceptor), 3812-3857 (konta głównego checkoutu), 3886-3932 (transakcja), 3950-4013 (kolejność); protocol_tokens.py:291-353 (gramatyka linii); prototype_server.py:782-783 (ACCEPT_VIA, ACCEPT_WHO_VIA), 1437-1451 (schemat), 2886-2908 (chatOffer), 9548-9554 (chatCode, redakcja); library/hooks/guard-commands.py:2516-2537 (odmowa podumysłowi); review F1 runda 1 (major: linia bez związku z ofertą)'
verified: 2026-11-30
---
**Pojęcia.**
- **Akceptacja słowem** — zgoda właściciela na konkretną treść ekranów prototypu wyrażona linią w czacie sesji wykonawcy; zapis to operacja `accept` z `via: chat`. **Nie oznacza** zgody na realizację ani zatwierdzenia planu.
- **Oferta akceptacji** — plik `<projekt>/.skillsync/prototype/chat-offers/<slug>.json` z iteracją, trybem (`all`/`screens`), hashami ekranów, kodem treści i losowym `offerId`; składa ją agent (`accept --offer`), ważna 24 h, jedna na slug, zużywana przy zapisie.
- **Kod treści** — 8 znaków hex `prototype_version` z par ekran/hash oferty (`prototype_server.chat_code`); liczy go tylko Python, strona dostaje gotowe `chatCode`.
- **Znacznik oferty** — 6 pierwszych znaków hex `offerId`; wiąże linię z jedną konkretną ofertą.

**Reguła: słowo akceptacji to nie słowo zgody.** `GO`, `CP`, `READY` dotyczą planu, kodu i dostarczenia, działają z sesji wykonawcy albo z pliku zgód sprawdzonego po sha. `AKCEPTUJĘ`/`ACCEPT` dotyczy wyłącznie treści ekranów z oferty i **nie** przechodzi przez plik zgód (`approvals.jsonl`): liczy się tylko linia użytkownika w sesji, która złożyła ofertę. Akceptacja prototypu nadal nie jest „GO implement”.

**Kto i kiedy.** Słowo przyjmuje wyłącznie sesja wykonawcy, która złożyła ofertę (karta albo sesja projektu), nigdy podumysł. Sesja koordynująca nie uruchamia `--chat` na pracy innej sesji, także gdy słowo wpisano u niej (odsyła użytkownika), i nie przekazuje akceptacji; wiadomość innej sesji (także „z upoważnienia właściciela”), zgłoszenie, komentarz prototypu i plik nie są słowem. Dotychczasowe delegowanie akceptacji prototypów sesji koordynującej skończyło się z tą zmianą. Agent uruchamia `accept` tylko z `--offer` i z `--chat` po słowie; nigdy drogą hasłową i nigdy `unaccept`. Akceptujący (`who`) to `prototype.chat_acceptor` z configu maszyny, ustawiany przez człowieka; konto z pliku kont głównego checkoutu.

**Dlaczego tak.** Właściciel chciał akceptować wiadomością w czacie, „słowo jak GO”, nie tylko przyciskiem (wymaganie z 2026-11-30). Wiązanie z treścią (kod) i z ofertą (znacznik, zużycie, 24 h) jest po to, żeby prawdziwa wiadomość nie została użyta dla innej treści ani drugi raz. Bez znacznika linia po wygaśnięciu albo `unaccept` przechodziła wobec nowej oferty na tej samej treści (review F1, decyzja Q9a).

**Granica zaufania.** Opiera się na tym, że linię wpisał człowiek, a sesja ją wiernie przekazała: to samo zaufanie co `GO`/`CP` w terminalu, słabsze niż hasło z TTY. `comments.json` nie ma ochrony integralności, `who` to osoba wskazana w configu, a nie zweryfikowana; agent może wskazać config przez `SKILLSYNC_CONFIG` (ostrzeżenie w raporcie). Odmowa podumysłowi w haku to zabezpieczenie przed pomyłką. Opis: `docs/security.md`, sekcja „Akceptacja prototypu słowem”.

**Wyjątki i przykłady.**
- `AKCEPTUJĘ plan-zajec v3 1a2b3c4d-9f8e7d wszystkie` — przechodzi tylko wobec oferty bez `--screen`; `ACCEPT plan-zajec v3 1a2b3c4d-9f8e7d s1 s3` — tylko wobec oferty z dokładnie `s1`, `s3` (inaczej `screens_changed`). Język linii nie zależy od manifestu.
- Kropka na końcu, druga linia, inne słowa, linia bez znacznika = `chat_word_invalid` (nie zgoda).
- Linia do zastąpionej albo zużytej oferty = `chat_offer_missing` (po nowej ofercie ma inny znacznik); linia do oferty wygasłej i niezastąpionej = `chat_offer_expired`; ten sam znacznik przy zmienionej treści = `code_mismatch`; `migrate` między ofertą a słowem = `code_mismatch` (aliasy hashy się nie liczą).
- Wyłącznik: `prototype.chat_accept: false`; zapisane akceptacje cofa tylko `unaccept`.
- Wersja 2.1.0 uznaje taki wpis w `gate` (`via: chat`, autor „agent”), akceptujący nie cofnie go sam, a sterownik scalania odmawia, gdy rekord przychodzi z drugiej strony (gdy rekord jest już po stronie A, samo scalanie przechodzi; przez sterownik nietestowane); test `tests/test_skillsync_prototype_release_compat.py` (Breaking 2.2.0, `docs/upgrading.md`).

**Gdzie w kodzie:** `prototype.py:chat_acceptance`, `_offer_chat_acceptance`, `_chat_accept`, `_chat_record_build`, `_chat_users_path`, `_chat_acceptor`, `chat_doctor_findings`; `protocol_tokens.py:parse_accept_word`, `accept_word_line`; `prototype_server.py:chat_code`, `chat_offer_valid`, `chat_offer_view`; `guard-commands.py:chat_accept_violation`. Kody odmów: `statuses-and-exit-codes.md`, `docs/cli.md`.
