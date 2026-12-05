---
title: "Zawężenie ról sesji nie może psuć kontroli, które pytają o konto (audyt, limity, zmiana hasła)"
tags: [skillsync, security, sessions, approver, roles, prototype-server]
paths: ['skillsync_workflow/prototype_server.py', 'skillsync_workflow/dashboard_http.py']
source: "paczka CORE-2700-APPROVER-PROTO (5.12); PrototypeApp.effective_roles / restrict_user / audit_account"
verified: 2026-12-05
---
Objaw: po zdjęciu roli z widoku sesji (`restrict_user`) kod, który pytał „czy to konto `approver`?” na tym widoku, przestaje audytować, skraca limity albo przyjmuje nowe hasło.
Przyczyna: „co wolno tej sesji” i „jakie jest to konto” to dwa różne pytania, a oba używają `roles_of`.
Reguła: uprawnienia czytaj z `effective_roles(user, session)`; cechy konta (audyt, limity sesji, miejsce zmiany hasła, alerty) z zapisanego rekordu (`app.users.get`). Rola sesji zależy od originu (`session.kind`), nie tylko od `session.via`; sesja bez originu nie ma `approver`.
Jak wykryć: `grep -n "restrict_user\|effective_roles\|roles_of(" skillsync_workflow/prototype_server.py`; test logowania i wylogowania konta `approver` na originie prototypów sprawdza audyt i limity (`tests/test_skillsync_prototype_approver.py`, `PrototypeOriginApproverTests`).
