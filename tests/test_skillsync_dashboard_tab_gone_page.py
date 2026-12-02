"""CORE-2100 etap 2b (decyzja A), strona: zakladka wypchnieta jako `inactive` albo `limit` mowi, ze jest UKRYTA (z poleceniem `attach`), nie ze jest usunieta.

Dwie czesci, obie w node na atrapach przegladarki (bez sieci i serwera, jak `test_skillsync_dashboard_tabs_page`):

- `TabGoneAdapter`: `app.js` wobec atrapy renderera. Powod zakladki bierze sie z odpowiedzi 410 (`reason`) albo z `hidden[]` listy zakladek (po nazwie worktree);
  `inactive` i `limit` dostaja przyrostek tekstu (`goneSuffix`: `Inactive`, `Limit`), kazdy inny powod (`removed`, `detached`, `unattached`, `trace`, brak, obcy
  tekst) zostaje przy dotychczasowym tekscie. Ten sam powod wybiera tekst alertu zakladki i komunikat „Historii” (`ui.history.err.tabGone<Przyrostek>`).
- `TabGoneRenderer`: `createTabBar` z `dashboard-render.js` (czysty widok): podpis zakladki i tekst dla czytnika ekranu per `goneSuffix`, w obu jezykach.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, run_node, ui_catalog  # noqa: E402
from tests.test_skillsync_dashboard_history_page import A1, B1, OPEN, last_arch, routes  # noqa: E402
from tests.test_skillsync_dashboard_tabs_page import (  # noqa: E402
    SKIP, TAB_A, TAB_B, TAB_C, last_model, run_page, session_route, status_body, tabs_body,
)

NAME_B = "ENROLL-6431"   # the name of TAB_B in `tabs_body`
SUFFIX = {"inactive": "Inactive", "limit": "Limit"}
NO_SUFFIX = ("removed", "detached", "unattached", "trace", "", "<b>x</b>", "Inactive", "INACTIVE")   # every other word is the old text


def suffix_of(reason) -> str:
    return SUFFIX.get(reason, "")


def ghost(out, tab=TAB_B):
    return next(t for t in last_model(out)["tabs"] if t["id"] == tab)


def title_key(out) -> str:
    return next(a["title"][0] for a in last_model(out)["alerts"] if a["title"][0].startswith("ui.wt.gone"))


def approve_routes(status=410, body=None, tabs=(TAB_A, TAB_C), **extra):
    """The page is on TAB_B; the server refuses the consent for it (`body`) and lists `tabs` (B is not among them)."""
    answer = {"error": "gone", "code": "tabGone", **(body or {})}
    return {"/api/tabs": tabs_body(TAB_A, TAB_B, TAB_C), "/api/status": status_body(), "/_api/v1/session": session_route(),
            "/api/approve": {"status": status, "body": answer}, **extra}


def refuse(reason, **body):
    """Page on TAB_B, the list drops it, a consent comes back 410 with `reason` (None: no `reason` field at all)."""
    extra = {} if reason is None else {"reason": reason}
    return run_page(routes=approve_routes(body={**extra, **body}), search="?tab=" + TAB_B, storage={"dashboard:terminalNote": "1"},
                    steps=[{"op": "route", "path": "/api/tabs", "value": tabs_body(TAB_A, TAB_C)}, {"op": "approve"}])


def listed_hidden(reason, name=NAME_B):
    """Page on TAB_B; two polls later the list has A only and B is among the hidden worktrees with `reason`."""
    left = tabs_body(TAB_A, hidden=[{"name": name, "lastActivity": None, "reason": reason}])
    return run_page(routes={"/api/tabs": tabs_body(TAB_A, TAB_B), "/api/status": status_body(), "/_api/v1/session": session_route()},
                    search="?tab=" + TAB_B, storage={"dashboard:terminalNote": "1"},
                    steps=[{"op": "route", "path": "/api/tabs", "value": left}, {"op": "poll"}, {"op": "poll"}])


@SKIP
class TabGoneAdapter(unittest.TestCase):
    # ------------------------------------------------------------------------------------------------------- the reason of the 410
    def test_a_410_with_inactive_or_limit_marks_the_tab_with_its_reason_and_the_alert_says_it(self):
        for reason, suffix in SUFFIX.items():
            with self.subTest(reason=reason):
                out = refuse(reason)
                self.assertEqual(out["results"][0]["ok"], False)
                tab = ghost(out)
                self.assertEqual((tab["gone"], tab.get("goneSuffix")), (True, suffix))
                self.assertEqual(title_key(out), "ui.wt.goneTitle" + suffix)
                alert = next(a for a in last_model(out)["alerts"] if a["title"][0].startswith("ui.wt.gone"))
                self.assertEqual(alert["title"][1], {"name": NAME_B})
                self.assertEqual(alert["body"], ["ui.wt.goneBody", {}], "the line about the unavailable consents stays")

    def test_every_other_reason_keeps_the_old_text(self):
        for reason in (None, *NO_SUFFIX):
            with self.subTest(reason=reason):
                out = refuse(reason)
                tab = ghost(out)
                self.assertEqual((tab["gone"], tab.get("goneSuffix") or ""), (True, ""))
                self.assertEqual(title_key(out), "ui.wt.goneTitle")

    def test_the_session_survives_a_410_with_a_reason(self):
        out = refuse("limit")
        self.assertEqual(out["session"]["state"], "user", "a hidden tab does not end the session")

    # ------------------------------------------------------------------------------------------------------- the reason from hidden[]
    def test_a_tab_that_left_the_list_for_the_hidden_worktrees_takes_the_reason_of_the_list(self):
        for reason in ("inactive", "limit", "unattached", "trace"):
            with self.subTest(reason=reason):
                out = listed_hidden(reason)
                tab = ghost(out)
                self.assertEqual((tab["gone"], tab["active"], tab.get("goneSuffix") or ""), (True, True, suffix_of(reason)))
                self.assertEqual(title_key(out), "ui.wt.goneTitle" + suffix_of(reason))

    def test_a_hidden_entry_of_another_worktree_says_nothing_about_this_tab(self):
        out = listed_hidden("inactive", name="another-worktree")
        self.assertEqual(ghost(out).get("goneSuffix") or "", "")
        self.assertEqual(title_key(out), "ui.wt.goneTitle")

    def test_the_reason_of_the_410_wins_over_the_list(self):
        tabs = tabs_body(TAB_A, hidden=[{"name": NAME_B, "lastActivity": None, "reason": "inactive"}])
        out = run_page(routes=approve_routes(body={"reason": "limit"}, tabs=(TAB_A, TAB_B)), search="?tab=" + TAB_B, storage={"dashboard:terminalNote": "1"},
                       steps=[{"op": "route", "path": "/api/tabs", "value": tabs}, {"op": "approve"}])
        self.assertEqual(ghost(out).get("goneSuffix"), "Limit")

    def test_a_410_that_names_removed_or_detached_ignores_a_hidden_worktree_of_the_same_name(self):
        """Two worktrees with one directory name: the one of the page was removed (410 `removed`), the other is hidden as `inactive`: the page must not mix them."""
        for reason in ("removed", "detached"):
            with self.subTest(reason=reason):
                tabs = tabs_body(TAB_A, hidden=[{"name": NAME_B, "lastActivity": None, "reason": "inactive"}])
                out = run_page(routes=approve_routes(body={"reason": reason}, tabs=(TAB_A, TAB_B)), search="?tab=" + TAB_B, storage={"dashboard:terminalNote": "1"},
                               steps=[{"op": "route", "path": "/api/tabs", "value": tabs}, {"op": "approve"}])
                self.assertEqual(ghost(out).get("goneSuffix") or "", "")
                self.assertEqual(title_key(out), "ui.wt.goneTitle")

    def test_a_tab_that_is_not_gone_has_no_reason_and_no_alert(self):
        out = run_page(routes={"/api/tabs": tabs_body(TAB_A, TAB_B), "/api/status": status_body()}, search="?tab=" + TAB_B)
        for tab in last_model(out)["tabs"]:
            self.assertFalse(tab["gone"])
            self.assertFalse(tab.get("goneSuffix"))
        self.assertEqual([a for a in last_model(out)["alerts"] if a["title"][0].startswith("ui.wt.gone")], [])

    # ------------------------------------------------------------------------------------------------------- the History
    def history(self, key, reason, status=410):
        body = {"error": "server says gone", "code": "tabGone", **({} if reason is None else {"reason": reason})}
        out = run_page(routes=routes(**{"/api/plan-status": {"status": status, "body": body}}),
                       steps=OPEN + [{"op": "arch", "name": "onSelect", "args": [key]}, {"op": "arch", "name": "onAction", "args": [key]}, {"op": "arch", "name": "onConfirm"}])
        return out, last_arch(out)["notice"]

    def test_the_message_of_the_history_says_why_the_owner_tab_is_gone(self):
        for key in (f"{TAB_A}|{A1['path']}", f"{TAB_B}|{B1['path']}"):
            for reason, suffix in SUFFIX.items():
                with self.subTest(key=key, reason=reason):
                    out, notice = self.history(key, reason)
                    self.assertEqual((notice["kind"], notice["title"][0]), ("error", "ui.history.failedTitle"))
                    self.assertEqual(notice["body"][0], "ui.history.err.tabGone" + suffix)
                    self.assertGreaterEqual(len([c for c in out["log"]["fetch"] if c["url"].startswith("/api/tabs")]), 2, "the list of the tabs is read again")

    def test_the_history_keeps_the_old_message_for_every_other_reason(self):
        for reason in (None, *NO_SUFFIX):
            with self.subTest(reason=reason):
                _, notice = self.history(f"{TAB_B}|{B1['path']}", reason)
                self.assertEqual(notice["body"][0], "ui.history.err.tabGone")

    def test_a_reason_is_only_read_for_a_tab_gone_and_never_for_another_code(self):
        for code, http in (("tabChanged", 409), ("locked", 409), ("planGone", 404)):
            with self.subTest(code=code):
                body = {"error": "x", "code": code, "reason": "inactive"}
                out = run_page(routes=routes(**{"/api/plan-status": {"status": http, "body": body}}),
                               steps=OPEN + [{"op": "arch", "name": "onSelect", "args": [f"{TAB_B}|{B1['path']}"]}, {"op": "arch", "name": "onAction", "args": [f"{TAB_B}|{B1['path']}"]},
                                             {"op": "arch", "name": "onConfirm"}])
                self.assertEqual(last_arch(out)["notice"]["body"][0], "ui.history.err." + code)
                self.assertFalse(any(t.get("gone") for t in last_model(out)["tabs"]), "another refusal does not mark a tab gone")


# ---------------------------------------------------------------------------------------------------------------------- the bar (renderer)
BAR_TAIL = r"""
(async () => {
  const out = { runs: {}, violations };
  const cat = input.catalogs[input.lang];
  const t = (key, params) => {
    const v = cat[key];
    return (typeof v === 'string' ? v : '<<' + key + '>>').replace(/\{(\w+)\}/g, (w, n) => (params && Object.prototype.hasOwnProperty.call(params, n) ? String(params[n]) : w));
  };
  const doc = makeDoc();
  const base = [{ id: 'a1', name: 'Skillsync', sub: 'main', active: false, waiting: false, readOnly: false, gone: false }];
  for (const suffix of ['', 'Inactive', 'Limit', undefined, 'Weird']) {
    const root = doc.createElement('div'); doc.root = root;
    const bar = R.createTabBar(root, { t, panelId: 'app', panel: doc.createElement('div'), onSelect() {}, onToggleAll() {}, onDismiss() {} });
    const gone = { id: 'b2', name: 'ENROLL-6431', sub: '', active: true, waiting: false, readOnly: true, gone: true };
    if (suffix !== undefined) gone.goneSuffix = suffix;
    bar.update({ tabs: [...base, gone], archive: null, hidden: null, showAll: false, lang: input.lang,
      alerts: [{ kind: 'error', title: ['ui.wt.goneTitle' + (suffix || ''), { name: 'ENROLL-6431' }], body: ['ui.wt.goneBody', {}], dismiss: null }] });
    const button = root.querySelector('[data-wt-tab="b2"]');
    out.runs[String(suffix)] = { text: text(button), sub: text(button.querySelector('.wt-sub')), sr: text(button.querySelector('.wt-sr')), cls: button.getAttribute('class'),
      alert: text(root.querySelector('.wt-alert')) };
    bar.destroy();
  }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(e); process.exit(1); });
"""


def bar_run(lang: str) -> dict:
    return run_node(HEAD + BAR_TAIL, {"lang": lang, "catalogs": {"pl": ui_catalog("pl"), "en": ui_catalog("en")}})["runs"]


@SKIP
class TabGoneRenderer(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = {"pl": bar_run("pl"), "en": bar_run("en")}

    def test_the_caption_and_the_reader_text_follow_the_suffix(self):
        words = {"pl": {"Inactive": "ukryty: nieaktywny", "Limit": "ukryty: ponad limit", "": "usunięty albo odłączony"},
                 "en": {"Inactive": "hidden: inactive", "Limit": "hidden: over the limit", "": "removed or detached"}}
        for lang in ("pl", "en"):
            for key, suffix in (("Inactive", "Inactive"), ("Limit", "Limit"), ("", ""), ("undefined", ""), ("Weird", "Weird")):
                with self.subTest(lang=lang, suffix=key):
                    run = self.runs[lang][key]
                    if suffix == "Weird":   # a suffix the catalog does not know is not a text the page invents
                        self.assertIn("<<ui.wt.goneSubWeird>>", run["sub"])
                        continue
                    self.assertEqual(run["sub"], words[lang][suffix])
                    self.assertEqual(run["sr"], words[lang][suffix], "the reader says it too")
                    self.assertIn("is-gone", run["cls"])

    def test_a_hidden_tab_is_not_called_removed_in_either_language(self):
        for lang in ("pl", "en"):
            for suffix in ("Inactive", "Limit"):
                with self.subTest(lang=lang, suffix=suffix):
                    run = self.runs[lang][suffix]
                    for part in (run["sub"], run["sr"], run["alert"]):
                        self.assertNotRegex(part, r"(?i)usuni|odłącz|removed|detached")
                    self.assertIn("attach", run["alert"])
                    self.assertIn("ENROLL-6431", run["alert"])
                    self.assertNotIn("<<", run["text"] + run["alert"], "every key of the new texts has a text")

    def test_the_alert_of_a_removed_tab_is_the_old_one(self):
        self.assertIn("usunięty albo odłączony", self.runs["pl"][""]["alert"])
        self.assertIn("removed or detached", self.runs["en"][""]["alert"])
        self.assertEqual(self.runs["pl"][""]["alert"], self.runs["pl"]["undefined"]["alert"])

    def test_the_english_bar_has_no_polish_letter(self):
        import re
        polish = re.compile("[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]")
        for suffix in ("", "Inactive", "Limit"):
            with self.subTest(suffix=suffix):
                run = self.runs["en"][suffix]
                self.assertIsNone(polish.search(run["text"] + run["alert"]), run)


if __name__ == "__main__":
    unittest.main()
