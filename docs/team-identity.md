# Tożsamość zespołu certyfikatem klienta (Kokpit przez TLS)

Członek zespołu wchodzi na Kokpit współdzielonego komputera swoim certyfikatem klienta, bez hasła i bez konta w `users.json`. Rola `approver`
(GO, CP, READY) przysługuje tylko tym, których rejestr zespołu tak nazywa. Hasło właściciela komputera zostaje na portach HTTP pętli zwrotnej;
nasłuch TLS go nie niesie. Polecenia: [cli](cli.md#tożsamość-właściciela-identity), klucze: [manifest](manifest.md#sekcja-dashboard),
kontrakt: [dashboard-contract](dashboard-contract.md#tożsamość-zespołu-certyfikat-klienta), granice: [security](security.md#tożsamość-zespołu-certyfikat-klienta-kokpit-przez-tls).

## Model

- **CA zespołu** (`identity ca-init`): klucz EC P-256 zaszyfrowany hasłem właściciela CA i certyfikat z **krytycznymi `nameConstraints`**
  (dozwolone DNS, adresy IP i domena e-mail). Certyfikat, którego nazwa wychodzi poza ograniczenia, nie przejdzie weryfikacji u żadnej ze stron.
- **Rejestr zespołu**: plik `identity/team.yaml` w warstwie organizacji, liczony wyłącznie z **zatwierdzonej rewizji** (`HEAD` warstwy). Brudny,
  nieśledzony, usunięty albo podmieniony na link plik nie daje członków. Dodanie i usunięcie członka to commit tego pliku. Opcjonalny
  `ca_fingerprint` wiąże rejestr z konkretną CA: plik `ca` maszyny o innym odcisku blokuje `dashboard serve`.
- **Tożsamością jest odcisk**: SHA-256 certyfikatu w DER (64 znaki szesnastkowe). Ani CN, ani SAN, ani adres e-mail nie są tożsamością; liczy się
  wpis w rejestrze o tym odcisku. Odcisk jest sprawdzany przy każdym żądaniu, także na połączeniu keep-alive i po wznowieniu sesji TLS.
- **Role**: `developer` i `approver` z rejestru. GO, CP i READY tylko z rolą `approver`; `developer` albo brak roli = 403. W `approvals.jsonl`
  pole `by` ma postać `id:<nazwa>`; odcisk (12 znaków) trafia tylko do `audit.jsonl`.
- **Osobne gniazdo TLS** (`dashboard.identity.tls`): serwer prosi o certyfikat klienta, ale go nie wymaga (`CERT_OPTIONAL`, TLS 1.2 i nowszy).
  Ciasteczko sesji jest `Secure` z prefiksem `__Host-`. Strona Kokpitu działa przez TLS; każdy odczyt danych wymaga w tym żądaniu żywej sesji z
  certyfikatu. Link logowania, ramka, przekazanie sesji, prototypy, hasło i strumień `/events` są tu wyłączone.

## Wdrożenie krok po kroku

Polecenia zespołu wymagają `openssl` w PATH (na Windows dostarcza go Git for Windows). Hasła CA i `.p12` wpisuje się w terminalu; do procesu
`openssl` trafiają przez zmienną środowiska.

**Właściciel CA** (jedna osoba, która ma kopię klucza CA poza serwerami i poza repozytorium):

1. `skillsync identity ca-init --name "Zespół Acme" --permitted-dns team.acme.example --permitted-ip 10.20.0.0/16 --permitted-email team.acme.example`
   Powstaje katalog `team-ca` (klucz zaszyfrowany i `ca.pem`). Członkom przekazuje się tylko `ca.pem`. Odcisk CA wypisany przez polecenie
   idzie do `ca_fingerprint` rejestru.
2. `skillsync identity server-cert --host board.team.acme.example --ip 10.20.1.5`
   Powstaje `server.pem` (certyfikat serwera, potem CA) i `server.key` (0600, bez hasła, żeby serwer startował bez człowieka). Nazwa spoza
   `nameConstraints` kończy się BLOCKED `outside-constraints`. `server.pem` i `server.key` kopiuje się na komputer z Kokpitem.

**Członek zespołu** (na swoim komputerze):

3. `skillsync identity init --name "Ala Kowalska" [--email ala@team.acme.example]` tworzy klucz członka (nie opuszcza komputera) i żądanie
   certyfikatu (CSR). CSR idzie do właściciela CA razem z 16 znakami odcisku klucza publicznego, żeby mógł sprawdzić, że to to żądanie.
4. Właściciel CA: `skillsync identity sign ala.csr [--days 365]` podpisuje żądanie (tylko `clientAuth`, `CA:FALSE`; rozszerzenia z żądania są
   ignorowane) i wypisuje pełny SHA-256 certyfikatu: to wpis rejestru. Członkowi wraca certyfikat i `ca.pem`.
5. Członek: `skillsync identity export` robi `.p12` (klucz, certyfikat, certyfikat CA; hasło wpisane dwa razy, plik 0600). Bez opcji szuka w katalogu
   tożsamości (`identity` obok configu maszyny; `--dir` wskazuje inny) klucza `member.key`, **dokładnie jednego** pliku `*.pem` z certyfikatem członka
   i `ca.pem`: skopiuj tam otrzymane pliki albo wskaż je opcjami `--cert <plik.pem>` i `--ca-cert <ca.pem>`.
6. Członek importuje `.p12` do przeglądarki albo systemu (Chrome i Edge: magazyn systemu; Firefox: własny magazyn; Safari: Keychain). CA
   zespołu (`ca.pem`) musi być zaufana w tym samym magazynie, żeby przeglądarka przyjęła certyfikat serwera.

**Rejestr** (w repozytorium warstwy organizacji):

7. Dopisz członka do `identity/team.yaml` i zrób commit w warstwie:

   ```yaml
   schema: 1
   ca_fingerprint: <SHA-256 certyfikatu CA, 64 znaki>
   members:
     - name: Ala Kowalska
       fingerprint: <SHA-256 certyfikatu członka, 64 znaki>
       added: 2026-12-22
       account: ala            # opcjonalnie: nazwa w id:<account>
       roles: [developer, approver]
   ```

   Sprawdzenie: `skillsync identity team list` (stan musi być `approved`) i `skillsync identity team check <odcisk-lub-plik.pem>`.

**Komputer z Kokpitem**:

8. Manifest projektu (`.github/.skillsync.yaml`):

   ```yaml
   dashboard:
     identity:
       team: true
   ```

   Config maszyny (zgoda tego komputera; `tls` tylko tu):

   ```yaml
   dashboard:
     identity:
       team: true
       tls:
         cert: /ścieżka/do/server.pem
         key: /ścieżka/do/server.key
         ca: /ścieżka/do/ca.pem
         port: 5183
         bind: 0.0.0.0        # opcjonalnie; domyślnie 0.0.0.0
   ```

9. `skillsync doctor` w projekcie z `dashboard.identity.team: true` pokazuje, czego brakuje (włączenie tylko w manifeście, poświadczenia, plik CA, stan rejestru,
   bliski termin ważności certyfikatu serwera i CA). Projekt bez tego klucza nie dostaje żadnych uwag.
10. `skillsync dashboard serve`. Konsola podaje adres `https://<nazwa>:<port>/`. Członek wchodzi na ten adres, wybiera certyfikat w oknie
    przeglądarki i widzi Kokpit jako `id:<nazwa>` z rolami z rejestru.

**Odwołanie członka.** Usuń wpis z `identity/team.yaml` i zrób commit w warstwie organizacji. Rejestr jest czytany przy każdym żądaniu, więc sesja
tego członka kończy się przy następnym żądaniu; nowe sesje z jego certyfikatu są odmawiane (`not_a_member`).

**Rotacja.** Certyfikat członka i certyfikat serwera mają termin (domyślnie 365 dni, najwyżej 825): `skillsync doctor` ostrzega 30 dni przed wygaśnięciem certyfikatu **serwera** i **CA**. Terminu certyfikatów członków nikt nie
monitoruje: wygasły certyfikat członka kończy się błędem handshake'u w przeglądarce (patrz niżej), więc pilnuje go właściciel CA.
Nowy certyfikat członka to nowy odcisk: dopisz go do rejestru, a stary usuń w tym samym commicie. **Wymiana CA**: `identity ca-init` w nowym katalogu,
nowe certyfikaty serwera i wszystkich członków, nowy `ca_fingerprint` oraz nowe odciski w jednym commicie rejestru, potem nowy `ca` w configu maszyny
i restart `dashboard serve`. Do czasu zgodności `ca_fingerprint` z plikiem `ca` serwer się nie uruchomi.

## Czego doświadcza członek z nieważnym certyfikatem

Certyfikat odrzucony przez weryfikację (obca CA, wygasły, spoza `nameConstraints`, bez `clientAuth`) **przerywa handshake**: przeglądarka pokazuje
własny błąd połączenia, a nie stronę Kokpitu ani stronę z hasłem (hasło właściciela działa wyłącznie na porcie HTTP pętli zwrotnej, bez TLS).
Alerty obserwowane po stronie klienta: `UNKNOWN_CA`, `CERTIFICATE_EXPIRED`, `CERTIFICATE_UNKNOWN`, `UNSUPPORTED_CERTIFICATE`. Bez certyfikatu
handshake przechodzi, a serwer odpowiada tylko na ścieżki otwarte (strona pokazuje ekran logowania certyfikatem). Serwer ze stdlib nie wysyła listy
nazw CA, więc **okno wyboru certyfikatu pokazuje wszystkie certyfikaty użytkownika**, nie tylko ten zespołu; członek wybiera właściwy. Drugiego
gniazda TLS „bez certyfikatu” nie ma: jeden port, jeden tryb.

## Znane zachowania i ryzyka rezydualne

- **Wylogowanie nie blokuje ponownego wejścia.** Sesja `cert` kończy się, ale przeglądarka przedstawi ten sam certyfikat przy następnym połączeniu,
  więc ponowne wejście albo przycisk loguje od nowa. Żeby to przerwać, wyczyść wybór certyfikatu w przeglądarce (Chrome: wyczyść stan SSL albo
  uruchom przeglądarkę od nowa; Firefox: „Pytaj za każdym razem”).
- **CA bez listy e-mail nie ogranicza adresów.** Tożsamość i tak wynika z odcisku w rejestrze, nie z adresu w certyfikacie.
- **Limit handshake'ów: 32 równoległe, bez limitu na adres.** Klient w LAN może zająć sloty na 3 s (limit czasu handshake'u) i opóźniać innych;
  to przyjęte ryzyko rezydualne (DoS w sieci lokalnej). Limit nieudanych prób sesji jest osobny (na odcisk i na adres).
- **Keychain macOS odrzuca `.p12` z `identity export`** (sprawdzone na macOS 15.8.5). Plik ma format OpenSSL 3 (PBES2, PBKDF2, AES-256-CBC, MAC SHA-256),
  a `security import` i podwójne kliknięcie kończą się błędem „MAC verification failed during PKCS12 import” bez zaimportowanej tożsamości. Serwer
  przyjmuje ten certyfikat poprawnie; problem dotyczy tylko importu na macOS. Obejście: przepakuj plik do starszego formatu poleceniem
  `openssl pkcs12 -legacy` (OpenSSL 3). Hasło podaj przez zmienną środowiskową, nigdy w argumentach:

  ```bash
  read -rs P12_PASS && export P12_PASS
  openssl pkcs12 -in member.p12 -nodes -passin env:P12_PASS \
    | openssl pkcs12 -export -legacy -out member-legacy.p12 -passout env:P12_PASS
  unset P12_PASS
  ```

  Klucz przechodzi tylko przez potok, bez zapisu na dysk. Zaimportuj `member-legacy.p12`, potem przenieś oba pliki do kosza. Poprawka eksportu: 2.11.1.
- **Brak HSTS.** Odpowiedzi nie niosą `Strict-Transport-Security`: przeglądarka nie zapamiętuje, że ta nazwa ma być otwierana tylko przez https.
- **`/events` jest wyłączony**: strona odpytuje co 5 s, bo strumień trzymałby sesję otwartą po usunięciu członka.
- **Git przy każdym żądaniu.** Rejestr jest czytany z zatwierdzonej rewizji przy każdym żądaniu (limit 5 s wywołań gita); na wolnym dysku albo
  dużej warstwie kosztuje to opóźnienie. Rejestr w stanie innym niż `approved` odmawia wszystkim (403 `registry_unavailable`).
- **Windows i macOS niesprawdzone**: listy ACL klucza serwera, LibreSSL (brak `-not_before` i `-not_after`, więc testy wygasłych certyfikatów się
  pomijają), `.p12` w magazynie Windows, okno wyboru certyfikatu.
- **Klucz serwera bez hasła** leży na dysku komputera z Kokpitem (0600): kto ma do niego dostęp, podszyje się pod serwer, ale nie pod członka.

## Co sprawdza człowiek przed wydaniem

1. Okno wyboru certyfikatu w Chrome, Edge, Firefox i Safari: czy się pojawia, czy lista zawiera wszystkie certyfikaty użytkownika, czy po wyborze
   Kokpit pokazuje członka z rejestru.
2. Import `.p12` w Keychain (macOS) i w magazynie Windows, także z `.p12` z OpenSSL 3.
3. Odcisk widoczny w przeglądarce (szczegóły certyfikatu) zgadza się z wynikiem `skillsync identity team check <plik.pem>`.
4. Odwołanie: po commicie usuwającym członka jego otwarta karta traci dostęp przy następnym żądaniu (do 5 s).
5. `skillsync doctor` w projekcie z włączonym zespołem: ostrzeżenia znikają po naprawie opisanej w komunikacie.
6. Zgoda GO jako `approver` w prawdziwej przeglądarce przechodzi, a ta sama akcja jako `developer` kończy się 403 z czytelnym komunikatem.
7. Wylogowanie pokazuje ekran zatrzymania (także z otwartą Historią albo Kamieniami milowymi); przycisk logowania certyfikatem i ponowne wejście
   na adres uruchamiają stronę od nowa.
8. Odwołanie członka z otwartym widokiem Historii: po następnym żądaniu strona pokazuje ekran zatrzymania bez danych historii.
9. Kokpit za proxy https (`--trust-proxy`, `--public-url https://...`, `--secure-cookies`), bez trybu certyfikatu: strona startuje zwyczajnie, bez ekranu
   zatrzymania, bo o trybie decyduje serwer, nie protokół.
10. Firefox z ustawieniem „Pytaj za każdym razem”: okno wyboru certyfikatu pojawia się przy wejściu, a po wylogowaniu i ponownym wejściu można wybrać
    inny certyfikat albo anulować.
