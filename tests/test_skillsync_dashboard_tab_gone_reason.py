"""CORE-2100 etap 2b (decyzja A): zakladka wypchnieta z widoku jako `inactive` albo `limit` ma wlasny, prawdziwy tekst, nie „usuniety albo odlaczony”.

Kontrakt (plan CORE-2100 F5a.5, `docs/dashboard-contract.md`): 410 i `code: tabGone` zostaja; odpowiedz niesie `reason` (`removed|detached|inactive|limit`);
powod bierze sie z werdyktu odswiezenia, ktore ostatecznie zdjelo zakladke (`hidden_reasons`: `inactive` i `limit` zostaja, `unattached` i `trace` => `detached`, brak
werdyktu => `removed`); dla `removed` i `detached` tekst jest dotychczasowy („usuniety albo odlaczony”); katalogi pl i en maja te same nowe klucze.
Testy chodza prawdziwym HTTP na rejestrze `TabRegistry` (budowa jak w `test_skillsync_dashboard_tabs_approvals`); nic nie dotyka prawdziwego stanu Skillsync."""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from skillsync_workflow import dashboard_worktrees as dw  # noqa: E402
from skillsync_workflow import i18n  # noqa: E402
from tests.test_skillsync_dashboard_tabs_approvals import TTL, TabsCase  # noqa: E402

CATALOGS = ROOT / "skillsync_workflow" / "data" / "i18n"
NEW_KEYS = tuple(f"{base}{suffix}" for base in ("srv.http.tabGone", "ui.wt.goneSub", "ui.wt.goneTitle", "ui.history.err.tabGone") for suffix in ("Inactive", "Limit"))
OLD_KEYS = ("srv.http.tabGone", "ui.wt.goneSub", "ui.wt.goneTitle", "ui.history.err.tabGone")
GONE_WORD = re.compile(r"usuni|odłącz|removed|detached", re.IGNORECASE)   # what a still existing, only hidden worktree must not be called


def catalog(lang: str) -> dict:
    return json.loads((CATALOGS / f"{lang}.json").read_text(encoding="utf-8"))


class Gone(TabsCase):
    """A second tab that is taken off the registry for a stated reason; `post_json` is the consent route, the answer is the 410."""

    def second_tab(self, name: str = "t2") -> tuple:
        root = self.extra_worktree(name)
        return root, self.register_root(root)

    def gone_answer(self, tab: str, route: str = "/api/approve") -> tuple:
        body = {"draft": "F1", "sha": "a" * 64, "tab": tab} if route == "/api/feedback-approve" else self.cp_body("a" * 40, tab)
        return self.post_json(body, route=route)

    def text_of(self, key: str) -> str:
        return i18n.t(self.board_a.lang(), key)

    def assert_hidden_text(self, body: dict) -> None:
        error = body["error"]
        self.assertIsNone(GONE_WORD.search(error), f"a worktree that still exists is not removed: {error!r}")
        self.assertIn("attach", error)

    def refresh_without(self, tab_entry, reason, rounds: int | None = None) -> None:
        """`rounds` refreshes that do not list the tab among the visible ones; `reason` is the verdict of the refresh (None: the worktree is not listed at all)."""
        found = dw.Registry()
        found.tabs = [dw.Entry(self.id_a, dw.normalize_path(str(self.root_a)), self.root_a.name, "main", False, False, None, None, None)]
        found.hidden = [tab_entry] if reason else []
        found.hidden_reasons = {tab_entry.id: reason} if reason else {}
        found.excluded = []
        for _ in range(rounds or self.reg.MISSING_ROUNDS):
            self.reg.reconcile(found)


class TabGoneAfterAPush(Gone):
    def test_inactive_and_limit_are_a_410_with_their_own_text_that_says_attach(self) -> None:
        for reason, key in (("inactive", "srv.http.tabGoneInactive"), ("limit", "srv.http.tabGoneLimit")):
            for route in ("/api/approve", "/api/feedback-approve"):
                with self.subTest(reason=reason, route=route):
                    root, tab = self.second_tab(f"{reason}{len(route)}")
                    self.reg.deregister(tab, reason=reason)
                    code, body = self.gone_answer(tab, route)
                    self.assertEqual((code, body.get("code"), body.get("reason")), (410, "tabGone", reason), body)
                    self.assert_hidden_text(body)
                    self.assertEqual(body["error"], i18n.t(self.board_a.lang(), key, limit=dw.MAX_VISIBLE))
                    self.assertNotIn("{limit}", body["error"])
                    if reason == "limit":
                        self.assertIn(str(dw.MAX_VISIBLE), body["error"])
                    self.assertNotEqual(body["error"], self.text_of("srv.http.tabGone"))

    def test_removed_and_detached_keep_the_old_text_and_name_their_reason(self) -> None:
        for reason in ("removed", "detached"):
            with self.subTest(reason=reason):
                _, tab = self.second_tab(reason)
                self.reg.deregister(tab, reason=reason)
                code, body = self.gone_answer(tab)
                self.assertEqual((code, body.get("code"), body.get("reason")), (410, "tabGone", reason), body)
                self.assertEqual(body["error"], self.text_of("srv.http.tabGone"))
                self.assertRegex(body["error"], r"usunięty albo odłączony|removed or detached")

    def test_a_plain_deregister_is_removed_and_a_foreign_reason_falls_back_to_removed(self) -> None:
        _, tab = self.second_tab("plain")
        self.reg.deregister(tab)
        code, body = self.gone_answer(tab)
        self.assertEqual((code, body.get("reason"), body["error"]), (410, "removed", self.text_of("srv.http.tabGone")))
        _, other = self.second_tab("odd")
        self.reg.deregister(other, reason="<script>")
        code, body = self.gone_answer(other)
        self.assertEqual((code, body.get("reason"), body["error"]), (410, "removed", self.text_of("srv.http.tabGone")), "the reason of the answer is one of four words, never a given string")

    def test_the_reason_of_a_tombstone_dies_with_it_and_the_gone_tab_does_not_become_hidden_again(self) -> None:
        _, tab = self.second_tab("late")
        self.reg.deregister(tab, reason="inactive")
        self.assertEqual(self.reg.gone_reason(tab), "inactive")
        self.clock[0] += TTL + 1
        self.assertEqual(self.reg.gone_reason(tab), "removed", "no tombstone: nothing to say but the default")
        code, body = self.gone_answer(tab)
        self.assertEqual((code, body.get("code")), (404, "unknownTab"), body)
        self.assertNotIn("reason", body)

    def test_gone_reason_of_an_unknown_or_malformed_id(self) -> None:
        for value in ("1" * 12, "../x", "", None, 7):
            with self.subTest(value=value):
                self.assertEqual(self.reg.gone_reason(value), "removed")

    def test_the_new_tab_of_the_same_path_clears_the_reason(self) -> None:
        root, tab = self.second_tab("again")
        self.reg.deregister(tab, reason="limit")
        self.assertEqual(self.reg.gone_reason(tab), "limit")
        self.assertEqual(self.register_root(root), tab)
        code, body = self.gone_answer(tab)
        self.assertNotEqual(code, 410, body)

    def test_an_anonymous_request_gets_a_401_without_a_reason(self) -> None:
        """The refusal of the session comes first: an anonymous request learns nothing, not even the reason (no `reason` in a 401)."""
        _, tab = self.second_tab("anon")
        self.reg.deregister(tab, reason="inactive")
        code, body = self.post_json(self.cp_body("a" * 40, tab), None)
        self.assertEqual(code, 401, body)
        self.assertNotIn("reason", body)
        self.assertNotIn("attach", json.dumps(body))


class ReasonFromTheRefresh(Gone):
    """What the refresh that finally drops the tab says about it: the reason of `hidden_reasons` through `TabRegistry.reconcile`."""

    EXPECTED = (("inactive", "inactive"), ("limit", "limit"), ("unattached", "detached"), ("trace", "detached"), (None, "removed"))

    def test_the_mapping_of_the_verdicts(self) -> None:
        for number, (verdict, reason) in enumerate(self.EXPECTED):
            with self.subTest(verdict=verdict):
                root, tab = self.second_tab(f"map{number}")
                entry = self.entry_for(root)
                self.refresh_without(entry, verdict)
                self.assertNotIn(tab, self.reg.ids())
                self.assertEqual(self.reg.gone_reason(tab), reason)
                code, body = self.gone_answer(tab)
                self.assertEqual((code, body.get("code"), body.get("reason")), (410, "tabGone", reason), body)
                if reason in ("inactive", "limit"):
                    self.assert_hidden_text(body)
                else:
                    self.assertEqual(body["error"], self.text_of("srv.http.tabGone"), "removed and detached say what they said before")

    def test_one_missing_round_does_not_drop_the_tab_and_leaves_no_tombstone(self) -> None:
        root, tab = self.second_tab("flicker")
        self.refresh_without(self.entry_for(root), "inactive", rounds=1)
        self.assertIn(tab, self.reg.ids())
        self.assertEqual(self.reg.lookup(tab)[0], "ok")

    def test_the_verdict_of_the_dropping_round_wins(self) -> None:
        """Hidden as `limit` in the first round and `inactive` in the round that drops it: the tab went because of the last verdict."""
        root, tab = self.second_tab("flip")
        entry = self.entry_for(root)
        self.refresh_without(entry, "limit", rounds=1)
        self.refresh_without(entry, "inactive", rounds=1)
        self.assertNotIn(tab, self.reg.ids())
        self.assertEqual(self.reg.gone_reason(tab), "inactive")

    def test_an_excluded_worktree_leaves_no_tombstone_and_so_no_reason(self) -> None:
        root = self.extra_worktree("shut", excluded=True)
        entry = dw.Entry("5a1700000001", dw.normalize_path(str(root)), root.name, "worktree", False, False, None, None, None)
        self.reg.register(entry, board=self.new_board(root))
        found = dw.Registry()
        found.tabs = [dw.Entry(self.id_a, dw.normalize_path(str(self.root_a)), self.root_a.name, "main", False, False, None, None, None)]
        found.hidden, found.hidden_reasons, found.excluded = [], {}, [entry.path]
        for _ in range(self.reg.MISSING_ROUNDS):
            self.reg.reconcile(found)
        self.assertNotIn(entry.id, self.reg.ids())
        code, body = self.gone_answer(entry.id)
        self.assertEqual((code, body.get("code")), (404, "unknownTab"), body)


class WordsOfTheCatalogs(unittest.TestCase):
    def test_the_new_keys_exist_in_both_languages_with_the_same_placeholders(self) -> None:
        pl, en = catalog("pl"), catalog("en")
        for key in NEW_KEYS:
            with self.subTest(key=key):
                self.assertIn(key, pl)
                self.assertIn(key, en)
                self.assertTrue(pl[key].strip() and en[key].strip())
                self.assertNotEqual(pl[key], en[key])
                self.assertEqual(sorted(re.findall(r"\{\w+\}", pl[key])), sorted(re.findall(r"\{\w+\}", en[key])))

    def test_no_new_key_exists_in_one_language_only(self) -> None:
        pl, en = catalog("pl"), catalog("en")
        mine = lambda catalog_: {key for key in catalog_ if re.search(r"(tabGone|goneSub|goneTitle)(Inactive|Limit)$", key)}   # noqa: E731
        self.assertEqual(mine(pl), mine(en))
        self.assertEqual(mine(pl), set(NEW_KEYS))

    def test_a_hidden_worktree_is_never_called_removed_or_detached(self) -> None:
        for lang in ("pl", "en"):
            data = catalog(lang)
            for key in NEW_KEYS:
                with self.subTest(lang=lang, key=key):
                    self.assertIsNone(GONE_WORD.search(data[key]), data[key])
                    if not key.startswith("ui.wt.goneSub"):   # the short caption of the tab says „hidden” only
                        self.assertIn("attach", data[key])

    def test_the_two_hidden_texts_differ_and_the_limit_one_names_the_limit(self) -> None:
        for lang, word in (("pl", "limit"), ("en", "limit")):
            data = catalog(lang)
            for base in ("srv.http.tabGone", "ui.wt.goneSub", "ui.wt.goneTitle", "ui.history.err.tabGone"):
                with self.subTest(lang=lang, base=base):
                    self.assertNotEqual(data[base + "Inactive"], data[base + "Limit"])
                    self.assertIn(word, data[base + "Limit"].lower())
                    self.assertNotIn(word, data[base + "Inactive"].lower())

    def test_the_texts_of_the_removed_and_detached_tab_are_unchanged(self) -> None:
        for lang, words in (("pl", "usunięty albo odłączony"), ("en", "removed or detached")):
            data = catalog(lang)
            for key in OLD_KEYS:
                with self.subTest(lang=lang, key=key):
                    self.assertIn(words, data[key])

    def test_the_english_texts_have_no_polish_letter(self) -> None:
        polish = re.compile("[ąćęłńóśźżĄĆĘŁŃÓŚŹŻ]")
        en = catalog("en")
        for key in NEW_KEYS:
            with self.subTest(key=key):
                self.assertIsNone(polish.search(en[key]), en[key])

    def test_the_client_catalog_carries_the_ui_keys_in_both_languages(self) -> None:
        for lang in ("pl", "en"):
            texts = i18n.catalog_for_client(lang)
            for key in NEW_KEYS:
                if key.startswith("ui."):
                    with self.subTest(lang=lang, key=key):
                        self.assertEqual(texts.get(key), catalog(lang)[key])


if __name__ == "__main__":
    unittest.main()
