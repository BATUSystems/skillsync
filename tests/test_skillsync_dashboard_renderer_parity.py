"""CORE-2700-DASH F3.1: data parity of the status page with the frozen renderer 1.12.0, the safety net of the rebuild of the page.

Decision of the owner (spec, „Decyzje po pre-implement F3”): the text no longer has to be the one of 1.12.0, but every DATUM of the input that the old page
shows must be on the page of the current renderer. Data, not labels of the interface, are compared:

- marks: every free-text value of the status (titles, ids written as words, names, texts of the server, paths, logins, branches) gets a unique mark `zq<n>q`;
- value tokens: every token with a digit on the old page (numbers, percents, clocks, durations, sha, step ids, dated names), in the marked and the unmarked input.

Where a datum stands on a page:
- visible: a text node outside a `hidden` element. A tab panel (`view-*`), the checklist of a stage (`stage-*`, opened by its button of the stage bar), the menu of the plans and the panel of commits are `hidden` only until a click, so they
  count (`DISCLOSED`); a closed `<details>` counts too. Screen-reader-only text (`sr-only`) and `aria-label` do not count.
- tip: `data-tip`, `title`, `data-desc-extra` (the bubble) and an SVG `<title>`.

Rule (strict since F3.6, `STRICT_VISIBLE_ONLY`): every datum of the old page, also one it showed only in a tip, has to be visible text on the new page.
Layout (CSS that hides or cuts a text) is not seen here: that is the browser check.
"""
from __future__ import annotations

import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from tests.test_skillsync_dashboard_renderer import NODE_MAJOR, RENDERER  # noqa: E402
from tests.test_skillsync_dashboard_renderer_compat import OLD, RUNS_TAIL, run_with  # noqa: E402
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, clone, milestone_scenarios, scenarios, ui_catalog  # noqa: E402

SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")

# The page draws no hover tooltips and no glossary: a datum in a tip does not count. The rule itself is tested on an artificial tree (`StrictRule`).
STRICT_VISIBLE_ONLY = True

# ---------------------------------------------------------------------------------------------- what a page shows
# Replaces the `dump` of the scenario harness: one line per piece, `V\x01text` (visible) or `T\x01text` (tip). `input.mutate` plants a defect for the
# negative controls: the datum `needle` is removed, its element is hidden, or its text is moved to a `title`.
PAGE_JS = r"""
  const DISCLOSED = (el) => /^(view|stage)-/.test(el.getAttribute('id') || '') || ['planMenu', 'commitsPanel'].includes(el.getAttribute('id'));
  const TIPS = ['data-tip', 'title', 'data-desc-extra'];
  const plant = (root, mutate) => {
    const hits = [];
    walk(root, (n) => { if (n instanceof T && n.data.includes(mutate.needle)) hits.push(n); else if (n instanceof E) for (const k of TIPS) if (mutate.mode !== 'title' && (n.getAttribute(k) || '').includes(mutate.needle)) n.removeAttribute(k); });
    for (const n of hits) {
      if (mutate.mode === 'remove') n.data = n.data.split(mutate.needle).join('');
      else if (mutate.mode === 'hide') n.parentNode.setAttribute('hidden', '');
      else if (mutate.mode === 'title') { n.parentNode.setAttribute('title', n.data); n.data = ''; }
    }
  };
  const pieces = (root) => {
    const parts = [];
    const put = (kind, value) => { const v = String(value).replace(/\s+/g, ' ').trim(); if (v) parts.push(kind + '\u0001' + v); };
    const visit = (n, svgTip) => {
      if (n instanceof T) { put(svgTip ? 'T' : 'V', n.data); return; }
      if (n instanceof E) {
        if (n.hidden && !DISCLOSED(n)) return;
        if ((n.getAttribute('class') || '').split(/\s+/).includes('sr-only')) return;
        for (const k of TIPS) if (n.attrs.has(k)) put('T', n.attrs.get(k));
      }
      (n.childNodes || []).forEach((c) => visit(c, svgTip || (n instanceof E && n.localName === 'title')));
    };
    visit(root, false);
    return parts;
  };
"""
_DUMP = RUNS_TAIL[RUNS_TAIL.index("  const SHOW = "):RUNS_TAIL.index("  const deps0 = ")]
PARITY_TAIL = RUNS_TAIL.replace(_DUMP, PAGE_JS + """  const dump = (root) => { if (input.mutate) plant(root, input.mutate); return pieces(root).join('\\n'); };
""")
assert PARITY_TAIL != RUNS_TAIL and "const SHOW" not in PARITY_TAIL


def draw(renderer: Path, items: list[dict], mutate: dict | None = None, current_only: bool = False) -> dict:
    """name -> (visible pieces, tip pieces), gathered over every state the scenario goes through (open tests, more, approve, documents)."""
    out = run_with(renderer, HEAD + PARITY_TAIL, {"fixtures": {}, "now": {}, "scenarios": items, "mutate": mutate, "withCurrentOnly": current_only,
                                                  "catalogs": {"en": ui_catalog("en"), "pl": ui_catalog("pl")}})
    if out["violations"]:
        raise AssertionError(out["violations"])
    pages = {}
    for name, snap in out["runs"].items():
        lines = snap.split("\n")
        pages[name] = ([line[2:] for line in lines if line.startswith("V\x01")], [line[2:] for line in lines if line.startswith("T\x01")])
    return pages


# ---------------------------------------------------------------------------------------------- the data of a page
MARK = re.compile(r"zq\d+q")
TOKEN = re.compile(r"[\w./:#%+–-]*\d[\w./:#%+–-]*")


def atoms(pieces: list[str]) -> set[str]:
    """The data in the pieces: the marks and the tokens with a digit (a token with a mark in it counts as the mark only)."""
    found: set[str] = set()
    for piece in pieces:
        found.update(MARK.findall(piece))
        for token in TOKEN.findall(MARK.sub(" ", piece)):
            token = token.strip(".:–-/")
            if token:
                found.add(token)
    return found


def missing(old: tuple, new: tuple, strict: bool) -> list[tuple[str, str]]:
    """The data of the old page that the new page does not show where it must: (datum, where the old page had it)."""
    old_visible, old_tips, new_visible, new_tips = atoms(old[0]), atoms(old[1]), atoms(new[0]), atoms(new[1])
    lost = [(atom, "visible") for atom in old_visible - new_visible]
    allowed = new_visible if strict else new_visible | new_tips
    lost += [(atom, "tip") for atom in old_tips - old_visible - allowed]
    return sorted(lost)


# ---------------------------------------------------------------------------------------------- the inputs
# the values of these keys are words of the project or of the server shown as they are; keys with enums (`state`, `status`, `kind`, `source`, `mode`, `word`) stay
FREE_TEXT = frozenset((
    "title", "text", "what", "action", "label", "name", "tip", "detail", "question", "accepted", "note", "operation", "segment", "fragment", "subject", "msg",
    "message", "command", "login", "slug", "runSlug", "branch", "base", "target", "remote", "short", "blocked", "statusText", "warning", "linkWarning", "path",
    "file", "by", "account", "body", "item_title", "addressees", "tags", "organization", "project", "area", "reason", "acceptedBy", "author", "report", "phase",
))
# `reason` is also an enum the renderer translates: only a sentence (with a space) is a text of the server; dates, clocks, numbers and sha stay (they are tokens)
NOT_TEXT = re.compile(r"[\d:.\-+TZ ]*|[0-9a-f]{7,64}")


def marked(items: list[dict]) -> list[dict]:
    """The same scenarios with a unique mark on every free-text value (the same value gets the same mark, so links between fields hold)."""
    marks: dict[str, str] = {}

    def mark(value: str, key: str) -> str:
        if NOT_TEXT.fullmatch(value) or (key == "reason" and " " not in value):
            return value
        if value not in marks:
            tag = f"zq{len(marks) + 1}q"
            if " " in value:
                marks[value] = f"{value} {tag}"
            else:
                stem, dot, ext = value.rpartition(".")
                marks[value] = f"{stem}-{tag}.{ext}" if dot and ext in ("md", "js", "json", "txt") else f"{value}-{tag}"
        return marks[value]

    def walk(value, key=""):
        if isinstance(value, dict):
            # `segment` beside a known `segmentCode` is not shown as sent (both renderers name the segment from their own texts)
            return {k: v if k == "segment" and "segmentCode" in value else walk(v, k) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v, key) for v in value]
        if isinstance(value, str) and key in FREE_TEXT and value != "all":
            return mark(value, key)
        return value

    out = clone(items)
    for item in out:
        item["json"] = walk(item["json"])
        item["name"] += "|marked"
    return out


def numbered(base: dict) -> dict:
    """One status where the counters have values that occur nowhere else: a small number (`2`) is found on every page, `173` only where the page shows it."""
    item = clone(base)
    item["name"] = "numbers"
    data = item["json"]
    data["progress"].update({"done": 173, "total": 997, "percent": 61, "pendingPercent": 13, "activePercent": 17, "parallel": 19, "pending": 83})
    data["progress"]["current"]["index"] = 211
    data["progress"]["phases"][0].update({"done": 227, "total": 331, "percent": 69})
    data["plan"]["pr"]["number"] = 7919
    data["git"] = {"branch": "feat/numbers", "head": "c0ffee1234", "headFull": "c0ffee1234", "branchUrl": None, "branchPushed": True, "remote": None}
    data["delivery"].update({"mode": "pr", "branch": "feat/numbers", "remote": "origin/feat/numbers", "ahead": 37, "pushed": True,
                             "commits": [{"sha": "abc9876", "subject": "numbered commit"}], "commitsMore": 41})
    data["expertQuestions"].update({"open": 53, "blocking": 47, "runs": [{"slug": "run-numbers", "url": "/_experts/run-numbers", "open": 53, "addressees": ["ann"]}]})
    data["prototype"] = {"port": 5159, "slug": "proto-numbers", "up": True, "writing": {"screensDone": 23, "screensPlanned": 29}}
    data["spec"]["prototypeAcceptance"] = {"accepted": 31, "screens": 43}
    data["acts"][0]["stages"].append({"key": "stage_prototype", "label": "Prototyp", "done": False, "state": "active", "since": "07:41", "tip": "ekrany"})
    data["forecast"] = {"scope": "plan", "lowSeconds": 660, "medianSeconds": 1380, "highSeconds": 4140, "remaining": 59, "samples": 67, "paused": False}
    return item


def inputs() -> list[dict]:
    """Every scenario of the page that the frozen renderer can draw (`lang` and `texts` out), plain and marked, and the one with unique counters."""
    plain = scenarios() + milestone_scenarios()
    for item in plain:
        item["json"].pop("lang", None)
        item["json"].pop("texts", None)
    plain.append(numbered(next(item for item in plain if item["name"] == "fixture:plan-in-progress")))
    return plain + marked(plain)


# ---------------------------------------------------------------------------------------------- differences accepted on purpose
# Differences the page already had before the rebuild (HEAD bcc5ae4d), each narrowed to the data it concerns, computed from the input where possible.
# Every entry must still be needed (an unused one fails the test). Do not add an entry for a datum the rebuild drops: that is the failure this file is for.
def _prototype_link(item: dict) -> set[str]:
    """CORE-2000-UNIFIED: the link `Prototyp · N/M` next to the tabs (tip: slug, port, accepted of screens) was replaced by the tab of the prototypes,
    which does not show `prototype.port` or `spec.prototypeAcceptance`."""
    data = item["json"]
    proto = data.get("prototype") or {}
    if not proto.get("slug"):
        return set()
    gone = {str(proto.get("port"))} | set(MARK.findall(proto["slug"]))
    acceptance = (data.get("spec") or {}).get("prototypeAcceptance") or {}
    if acceptance.get("screens"):
        gone |= {f"{acceptance['accepted']}/{acceptance['screens']}", str(acceptance["accepted"]), str(acceptance["screens"])}
    return gone


# CORE-1150-ETA: the old bar „przekroczono ETA o N” is a line in the tile: a paused estimate says what it waits for instead of the overrun, and the overrun of
# a prototype stage is a countdown (`10:00`, not `10 min`)
_ETA_OVERRUN = {"eta-paused": {"24", "10"}, "eta-paused-user": {"24", "10"}, "eta-prototype-stage-over": {"10"}}
# N16: a live sub-mind run puts out the notice of silence (`od 60 min`, `co 30 minut`)
_SILENCE_PUT_OUT = {"agents-live-round": {"60"}, "agents-spec-round-no-number": {"60", "30"}}


def _single_origin_consent(item: dict) -> set[str]:
    """CORE-2000-UNIFIED `--single-origin`: the tip of a consent button says why it cannot be given there, not the server's `delivery.words[].tip`."""
    data = item["json"]
    if not data.get("singleOrigin"):
        return set()
    return {mark for word in (data.get("delivery") or {}).get("words") or [] for mark in MARK.findall(word.get("tip") or "")}


def _glossary_example(item: dict) -> set[str]:
    """The glossary left the page (CORE-2700 W1): its fixed example id „F1.2” is not a datum of the status, so only for an input that does not hold it."""
    return set() if "F1.2" in json.dumps(item["json"]) else {"F1.2"}


ACCEPTED = (
    ("example id of the removed glossary", _glossary_example),
    ("prototype link replaced by the prototypes tab", _prototype_link),
    ("overrun of the estimate shown in another form", lambda item: _ETA_OVERRUN.get(item["name"].split("|")[0], set())),
    ("silence put out by a live run", lambda item: _SILENCE_PUT_OUT.get(item["name"].split("|")[0], set())),
    ("consent tip of a single-origin server", _single_origin_consent),
)


def compare(item: dict, old: tuple, new: tuple, strict: bool) -> tuple[list, set[str]]:
    """The lost data of one scenario without the accepted differences, and the reasons of `ACCEPTED` that were needed."""
    allowed = {reason: gone(item) for reason, gone in ACCEPTED}
    lost, used = [], set()
    for datum, where in missing(old, new, strict):
        reasons = [reason for reason, gone in allowed.items() if datum in gone]
        used.update(reasons)
        if not reasons:
            lost.append((datum, where))
    return lost, used


@SKIP
class DataParityWith1120(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = inputs()
        cls.old = draw(OLD["1.12.0"], cls.items)
        cls.new = draw(RENDERER, cls.items)

    def test_every_datum_of_the_old_page_is_on_the_new_page(self):
        self.assertEqual(sorted(self.new), sorted(item["name"] for item in self.items))
        self.assertEqual(sorted(self.old), sorted(self.new))
        used: set[str] = set()
        for item in self.items:
            name = item["name"]
            lost, reasons = compare(item, self.old[name], self.new[name], STRICT_VISIBLE_ONLY)
            used |= reasons
            with self.subTest(scenario=name):
                self.assertEqual(lost, [], "data of the page of 1.12.0 that the current page does not show")
        self.assertEqual([reason for reason, _ in ACCEPTED if reason not in used], [], "stale exceptions")

    def test_the_comparison_looks_at_data(self):
        """Not an empty comparison: the old page really carries marks and tokens, visible and in tips, across the groups of the inputs."""
        visible = set().union(*(atoms(page[0]) for page in self.old.values()))
        tips = set().union(*(atoms(page[1]) for page in self.old.values()))
        self.assertGreater(len({a for a in visible if MARK.fullmatch(a)}), 150)
        self.assertGreater(len({a for a in tips - visible if MARK.fullmatch(a)}), 10)
        numbers = atoms(self.old["numbers"][0]) | atoms(self.old["numbers"][1])
        for token in ("173", "997", "61%", "#7919", "37", "41", "23", "29", "31/43", "5159", "abc9876", "F1.3"):
            self.assertTrue(any(token in found for found in numbers), token)
        for family in ("fixture:cp-ready", "fixture:readiness-blocked", "fixture:timing", "fixture:eta", "tests-tab", "result-rich", "prototype-writing-waiting", "timing-variants", "eta-deviation"):
            self.assertGreater(len(atoms(self.old[family + "|marked"][0])), 10, family)


@SKIP
class ParityCanFail(unittest.TestCase):
    """The negative control on the real page of the current renderer: one datum removed, hidden or moved into a `title` is reported."""

    @classmethod
    def setUpClass(cls):
        cls.items = [item for item in inputs() if item["name"] in ("fixture:plan-in-progress|marked", "numbers")]
        cls.old = draw(OLD["1.12.0"], cls.items)
        cls.new = draw(RENDERER, cls.items)
        data = next(item for item in cls.items if item["name"].endswith("|marked"))["json"]
        cls.mark = MARK.search(data["run"]["checkpoints"][0]["text"]).group(0)

    def lost(self, name: str, needle: str, mode: str) -> list[str]:
        item = next(item for item in self.items if item["name"] == name)
        page = draw(RENDERER, [item], mutate={"needle": needle, "mode": mode})
        return [datum for datum, _ in compare(item, self.old[name], page[name], False)[0]]

    def test_the_untouched_pages_are_complete(self):
        for item in self.items:
            self.assertEqual(compare(item, self.old[item["name"]], self.new[item["name"]], False)[0], [], item["name"])
        self.assertIn(self.mark, atoms(self.old["fixture:plan-in-progress|marked"][0]))

    def test_a_removed_text_is_reported(self):
        self.assertIn(self.mark, self.lost("fixture:plan-in-progress|marked", self.mark, "remove"))

    def test_a_hidden_text_is_reported(self):
        self.assertIn(self.mark, self.lost("fixture:plan-in-progress|marked", self.mark, "hide"))

    def test_a_text_moved_into_a_title_is_reported(self):
        self.assertIn(self.mark, self.lost("fixture:plan-in-progress|marked", self.mark, "title"))

    def test_a_removed_number_is_reported(self):
        self.assertIn("#7919", self.lost("numbers", "#7919", "remove"))
        self.assertIn("997", self.lost("numbers", "997", "remove"))


# Data that 1.12.0 does not know (so the comparison above cannot guard it), per scenario: the input paths the page of HEAD bcc5ae4d shows as visible text and
# the ones it shows in a tip only. `[]` is every item of a list; `[state=open]` the items of that state. Sub-mind runs are pinned by exact texts in
# `test_skillsync_dashboard_agents_render`.
BEYOND_1120 = {
    "feedback": (("feedback.drafts[].view.title", "feedback.drafts[].view.body", "feedback.drafts[].view.item_title", "feedback.drafts[].view.warning",
                  "feedback.drafts[].view.tags[]", "feedback.drafts[].view.target.organization", "feedback.drafts[].view.target.project",
                  "feedback.drafts[].view.target.area", "feedback.drafts[].reason"), ()),
    "questions-tab": (("blockingQuestions.items[].question", "assumptions.items[].question", "assumptions.items[].accepted", "prototypes[].slug",
                       "expertQuestions.current.items[state=open].text", "expertQuestions.current.items[].runSlug", "expertQuestions.runs[].slug"), ()),
    "session-approver": (("delivery.base", "delivery.branch", "delivery.target", "delivery.commits[].subject", "approvals.actions[].target", "approvals.last.file"),
                         ("delivery.remote", "delivery.words[].tip", "approvals.actions[].blocked", "approvals.actions[].reason")),
    "milestone-unverified": (("milestoneFindings[].path", "milestoneFindings[].message"), ()),
}


def values_at(data, path: str) -> list[str]:
    nodes = [data]
    for part in path.split("."):
        key, bracket, rule = part.partition("[")
        nodes = [node[key] for node in nodes if isinstance(node, dict) and node.get(key) is not None]
        if bracket:
            nodes = [item for node in nodes for item in node]
            if rule != "]":
                field, _, value = rule.rstrip("]").partition("=")
                nodes = [item for item in nodes if item.get(field) == value]
    return [node for node in nodes if isinstance(node, str)]


@SKIP
class DataUnknownTo1120(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.items = {item["name"].split("|")[0]: item for item in inputs() if item["name"].endswith("|marked") and item["name"].split("|")[0] in BEYOND_1120}
        cls.new = draw(RENDERER, list(cls.items.values()), current_only=True)

    def expected(self, name: str) -> tuple:
        """The marks of the input at the listed paths, shaped like a page (visible, tips), so `missing` applies the same rule and switch."""
        sides = []
        for paths in BEYOND_1120[name]:
            marks = []
            for path in paths:
                found = [mark for value in values_at(self.items[name]["json"], path) for mark in MARK.findall(value)]
                self.assertTrue(found, f"{name}: no marked value at {path}")
                marks += found
            sides.append(marks)
        return tuple(sides)

    def test_the_data_stays_on_the_page(self):
        self.assertEqual(sorted(self.items), sorted(BEYOND_1120))
        for name, item in self.items.items():
            with self.subTest(scenario=name):
                self.assertEqual(missing(self.expected(name), self.new[item["name"]], STRICT_VISIBLE_ONLY), [])

    def test_a_removed_or_hidden_datum_is_reported(self):
        item = self.items["feedback"]
        needle = MARK.search(values_at(item["json"], "feedback.drafts[].view.body")[0]).group(0)
        for mode in ("remove", "hide"):
            with self.subTest(mode=mode):
                page = draw(RENDERER, [item], mutate={"needle": needle, "mode": mode}, current_only=True)[item["name"]]
                self.assertIn((needle, "visible"), missing(self.expected("feedback"), page, False))


@SKIP
class StrictRule(unittest.TestCase):
    """The rules of „visible” and of the strict mode on an artificial tree, working now, whatever `STRICT_VISIBLE_ONLY` says."""

    TAIL = r"""
(async () => {
""" + PAGE_JS + r"""
  const doc = makeDoc();
  const el = (tag, attrs, ...kids) => { const e = doc.createElement(tag); for (const [k, v] of Object.entries(attrs)) e.setAttribute(k, v); kids.forEach((k) => e.appendChild(typeof k === 'string' ? doc.createTextNode(k) : k)); return e; };
  const root = el('div', {},
    el('p', {}, 'plain-1'),
    el('p', { title: 'title-2' }, 'x'), el('p', { 'data-tip': 'tip-3' }, 'x'), el('p', { 'data-desc-extra': 'bubble-4' }, 'x'),
    el('svg', {}, el('title', {}, 'svg-5')),
    el('div', { hidden: '' }, el('p', { title: 'gone-6' }, 'gone-7')),
    el('span', { class: 'sr-only' }, 'reader-8'),
    el('p', { 'aria-label': 'aria-9' }, 'x'),
    el('details', {}, el('summary', {}, 'x'), el('p', {}, 'folded-10')),
    el('section', { id: 'view-docs', hidden: '' }, 'panel-11'),
    el('ul', { id: 'planMenu', hidden: '' }, el('li', {}, 'menu-12')));
  process.stdout.write(JSON.stringify({ parts: pieces(root), violations }));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""

    @classmethod
    def setUpClass(cls):
        out = run_with(RENDERER, HEAD + cls.TAIL, {})
        cls.visible = [line[2:] for line in out["parts"] if line.startswith("V\x01")]
        cls.tips = [line[2:] for line in out["parts"] if line.startswith("T\x01")]

    def test_what_counts_as_visible_and_as_a_tip(self):
        self.assertEqual([v for v in self.visible if v != "x"], ["plain-1", "folded-10", "panel-11", "menu-12"])
        self.assertEqual(self.tips, ["title-2", "tip-3", "bubble-4", "svg-5"])

    def test_a_datum_in_a_tip_passes_the_loose_rule_and_fails_the_strict_one(self):
        old = (["zq1q 15"], ["zq2q 40%"])
        in_tip = (["zq1q 15"], ["zq2q 40%"])
        self.assertEqual(missing(old, in_tip, False), [])
        self.assertEqual(missing(old, in_tip, True), [("40%", "tip"), ("zq2q", "tip")])
        shown = (["zq1q 15", "zq2q 40%"], [])
        self.assertEqual(missing(old, shown, True), [])

    def test_a_visible_datum_may_not_move_into_a_tip(self):
        old, new = (["zq1q 15"], []), ([], ["zq1q 15"])
        for strict in (False, True):
            self.assertEqual(missing(old, new, strict), [("15", "visible"), ("zq1q", "visible")])


if __name__ == "__main__":
    unittest.main()
