---
title: 'Windows: odczyt pliku podmienianego przez os.replace dostaje chwilową odmowę; każdy czytelnik idzie przez retry_transient, także w testach'
tags: [skillsync, python, windows, atomic-write, concurrency, prototype, tests]
paths: ['skillsync_workflow/prototype.py', 'skillsync_workflow/prototype_server.py', 'skillsync_workflow/locks.py', 'tests/test_skillsync_retry_transient.py', 'tests/test_skillsync_unified_prototype_actions.py']
source: 'CORE-2002: czerwone zadanie Windows 3.11 w CI wydania 2.0.1 (PermissionError na comments.json) i przegląd pozostałych czytelników'
verified: 2026-11-29
---
**Objaw:** na Windows pojedynczy `PermissionError` na `comments.json` w teście, który odpytuje plik zapisywany przez serwer. W produkcie ta sama odmowa wychodzi z kodu jako „unreadable”, 404 albo `False` (wyczytane z kodu, na Windows nieodtworzone).

**Przyczyna:** POSIX podaje czytelnikowi stary albo nowy plik, a Windows odmawia `open` na chwilę, gdy inny wątek go podmienia. Ponowienie miały magazyny (`CommentsStore`, pytania), a nie miały między innymi: `read_regular_bytes`, `has_questions`, serwowanie statyczne (także przycięty `prototype.json`) i pomocnik testowy. Bez ponowienia nadal czytają `read_index_html`, `HashCache.digest`, `engine_digests` i `_prototype_title` w `prototype_server.py` (stan z CORE-2002, skutku na Windows nie śledzono).

**Reguła:** nowy odczyt pliku, który ktoś zapisuje przez `atomic_write_bytes` albo `os.replace`, opakuj w `locks.retry_transient` (samo otwarcie lub odczyt, nie cała operacja). `retry_transient` żyje w jądrze, `skillsync_workflow/locks.py`; `prototype_server.retry_transient` to ten sam obiekt. Obejmuje to testy odpytujące plik w pętli. Test regresji wstrzykuje odmowę i ustawia `locks._WINDOWS`, więc działa na każdym systemie; w module pakietowym `prototype_server` nazwy `_WINDOWS` nie ma, więc podmiana na niej pada na `AttributeError` zamiast po cichu nic nie zmieniać.

**Jak wykryć:** `grep -n "read_text\|read_bytes\|os.open(\|open(" skillsync_workflow/prototype*.py` i sprawdzenie, czy czytany plik ma równoległego pisarza; grep `retry_transient` w `skillsync_workflow/` pokazuje, które odczyty już ponawiają.
