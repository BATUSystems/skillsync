"""CORE-2700-DASH F3.3: the places of the consents on the status page. A consent that can be given stands in the block "Needs your attention"
(also when nothing else waits) with a visible sentence about what happens; every other state stands in the compact line of the progress view; one
button per kind, and none where the page had none before (no entry, approvals off, no session, unknown kind)."""
from __future__ import annotations

import json
import re
import subprocess
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from tests.test_skillsync_dashboard_renderer import NODE, NODE_MAJOR, RENDERER, fixture_files, ms
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, clone, ui_catalog

KINDS = ("spec", "plan", "cp", "ready")
WORDS = {"spec": "GO plan", "plan": "GO implement", "cp": "CP", "ready": "READY"}
SHA = "abcdef0123456789abcdef0123456789abcdef01"

TAIL = r"""
(async () => {
  const out = {};
  const copy = (v) => JSON.parse(JSON.stringify(v));
  const q = (m, s) => m.root.querySelector(s);
  const all = (m, s) => m.root.querySelectorAll(s).__asArray();
  const button = (b) => [b.getAttribute('data-gate'), b.getAttribute('data-state'), b.disabled, b.hasAttribute('data-approve')];
  const view = (m) => ({
    all: all(m, 'button[data-gate]').map(button),
    offers: all(m, '#waitBanner .consent-offer').map((n) => ({ kind: n.getAttribute('data-consent-offer'), buttons: n.querySelectorAll('button[data-gate]').__asArray().map(button),
      effect: n.querySelector('.consent-effect') ? text(n.querySelector('.consent-effect')) : null, detail: n.querySelector('.consent-detail') ? text(n.querySelector('.consent-detail')) : null,
      title: text(n.querySelector('strong')) })),
    items: all(m, '#waitBanner .wait-item').map((n) => ({ buttons: n.querySelectorAll('button[data-gate]').__asArray().map(button),
      effects: n.querySelectorAll('.consent-effect').length, detail: n.querySelector('.consent-detail') ? text(n.querySelector('.consent-detail')) : null })),
    line: all(m, '#consentLine .consent-state').map((n) => ({ kind: n.getAttribute('data-consent-state'), buttons: n.querySelectorAll('button[data-gate]').__asArray().map(button),
      detail: n.querySelector('.consent-detail') ? text(n.querySelector('.consent-detail')) : null })),
    lineHidden: q(m, '#consentLine').hidden, bannerHidden: q(m, '#waitBanner').hidden, headingHidden: q(m, '#attentionTitle').hidden, heading: text(q(m, '#attentionTitle')),
    inActs: all(m, '#acts button[data-gate]').length,
  });
  const run = (data, deps) => { const m = mount(copy(data), { now: input.now, deps }); const v = view(m); m.board.destroy(); return v; };

  for (const [name, data] of Object.entries(input.cases)) out[name] = run(data);

  const session = (extra) => ({ session: () => Object.assign({ state: 'user', name: 'a', roles: ['approver'], approver: true, mustChange: false, loginAllowed: true }, extra) });
  out.anonymous = run(input.cases.mixed, { session: () => ({ state: 'anonymous', roles: [], approver: false, loginAllowed: true }) });
  out.commenter = run(input.cases.mixed, session({ roles: ['commenter'], approver: false }));

  // the structure of the block and of the progress view
  {
    const m = mount(copy(input.cases.mixed), { now: input.now });
    const kids = (el) => el.childNodes.filter((n) => n instanceof E).map((n) => n.getAttribute('id'));
    out.structure = { block: kids(q(m, '#waitBanner')), progress: kids(q(m, '#view-progress')).slice(0, 4), mainFirst: kids(q(m, 'main.layout-main'))[0],
      live: q(m, '#attentionItems').getAttribute('aria-live'), lineAria: q(m, '#consentLine').getAttribute('aria-label') };
    m.board.setView('docs');
    out.otherView = view(m);
    m.board.destroy();
  }
  // clicks: two clicks on the offer send the shown sha once; a button of the line never sends
  {
    const m = mount(copy(input.cases.mixed), { now: input.now });
    for (const b of all(m, '#consentLine button[data-gate]')) { b.click(); b.click(); }
    await tick(); await tick();
    const fromLine = m.calls.approve.length;
    q(m, '#waitBanner button[data-approve="cp"]').click();
    q(m, '#waitBanner button[data-approve="cp"]').click();
    await tick(); await tick();
    out.clicks = { fromLine, sent: m.calls.approve.map((a) => [a.kind, a.sha]) };
    m.board.destroy();
  }
  // with a session: the button of the block opens the window, cancelling returns the focus to it
  {
    const m = mount(copy(input.cases.offers), { now: input.now, deps: session({}) });
    q(m, '#waitBanner button[data-approve="plan"]').click();
    const opened = all(m, '[data-dialog="consent"]').length;
    m.doc.focused = null;
    q(m, 'button[data-consent-cancel]').click();
    out.window = { opened, closed: all(m, '[data-dialog="consent"]').length, focusBack: m.doc.focused === q(m, '#waitBanner button[data-approve="plan"]'), sent: m.calls.approve.length };
    m.board.destroy();
  }
  // a status without the consent: the block and the line empty themselves
  {
    const m = mount(copy(input.cases.mixed), { now: input.now });
    const gone = copy(input.cases.mixed); gone.approvals.actions = [];
    m.board.update(gone);
    out.gone = view(m);
    m.board.destroy();
  }
  // feedback drafts stand in the block, also without anything else
  {
    const d = copy(input.cases.none);
    d.feedback = { enabled: true, total: 1, drafts: [{ draft: 'fb-1', state: 'waiting' }] };
    const m = mount(d, { now: input.now });
    const waiting = { hidden: q(m, '#waitBanner').hidden, inBlock: q(m, '#waitBanner section[data-feedback]') !== null, heading: q(m, '#attentionTitle').hidden };
    const section = q(m, 'section[data-feedback]');
    m.board.update(copy(d));
    waiting.kept = q(m, 'section[data-feedback]') === section;
    d.feedback.drafts[0].state = 'sent';
    m.board.update(copy(d));
    const sent = { hidden: q(m, '#waitBanner').hidden, heading: q(m, '#attentionTitle').hidden };
    d.feedback = { enabled: true, total: 0, drafts: [] };
    m.board.update(copy(d));
    out.drafts = { waiting, sent, none: { hidden: q(m, '#waitBanner').hidden, sections: all(m, 'section[data-feedback]').length } };
    m.board.destroy();
  }
  {
    const d = copy(input.cases.offers); d.lang = 'en'; d.texts = input.en;
    const m = mount(d, { now: input.now });
    out.en = { heading: text(q(m, '#attentionTitle')), line: q(m, '#consentLine').getAttribute('aria-label'), view: view(m) };
    m.board.destroy();
  }
  // a prototype frame on the screen: no consent that can be given beside it, the block says where they are; a given one stays
  {
    const d = copy(input.cases.mixed);
    d.prototype = { slug: 'a', frame: true, served: true, url: 'http://127.0.0.1:5999' }; d.prototypes = [{ slug: 'a' }];
    const m = mount(d, { now: input.now, deps: { prototypeFrame: true } });
    m.board.setView('prototypes');
    q(m, 'button[data-proto-embed="a"]').click();
    out.framed = Object.assign(view(m), { frame: q(m, 'iframe') !== null, note: q(m, '#waitBanner [data-frame-consents]') !== null });
    m.board.destroy();
  }
  out.violations = violations;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


def action(kind, state, reason=None):
    return {"kind": kind, "word": WORDS[kind], "state": state, "reason": reason, "path": f"docs/{kind}.md", "sha": SHA, "given": None}


def status(actions, waiting=(), **extra):
    data = clone(fixture_files()["plan-in-progress"])
    data.update({"waiting": list(waiting), "silence": None, "agents": None, "expertQuestions": None, "feedback": None, "singleOrigin": False})
    data["prototype"] = {}
    data["approvals"] = {"enabled": True, "here": True, "actions": actions}
    data.update(extra)
    return data


def item(kind, **extra):
    return dict({"what": WORDS[kind], "source": "checkpoint", "since": None, "action": "zrób", "link": None, "approve": kind, "word": WORDS[kind]}, **extra)


@unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")
class ConsentPlaces(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        offers = [action(k, "waiting") for k in KINDS]
        mixed = [action("spec", "after", "zgoda dana 10:00"), action("plan", "running", "czeka na recenzję"), action("cp", "waiting", "2 commity")]
        cases = {
            "offers": status(offers),
            "running": status([action(k, "running", "czeka na " + k) for k in KINDS]),
            "after": status([action(k, "after", "zgoda dana " + k) for k in KINDS]),
            "mixed": status(mixed),
            "claimed": status([action("cp", "waiting", "2 commity"), action("ready", "waiting", "tip")], [item("cp")]),
            "runningItem": status([action("plan", "running", "czeka na recenzję")], [item("plan")]),
            "none": status([]),
            "unknown": status([dict(action("cp", "waiting"), kind="deploy", word="CPD"), dict(action("cp", "after"), kind="merge", word="MERGE")]),
            "disabled": status(mixed),
            "viewer": status(mixed),
            "notHere": status(mixed),
            "single": status(mixed, singleOrigin=True),
        }
        cases["runningItem"]["plan"]["status"] = "draft"   # a plan that still waits for its consent
        cases["disabled"]["approvals"]["enabled"] = False
        cases["viewer"]["approvals"].update({"viewer": True, "here": False})
        cases["notHere"]["approvals"]["here"] = False
        # `silence.since` later than the consent ends the waiting item, an earlier one does not
        base = status([action("spec", "after", "x")], [item("spec")])
        now = ms(base["generatedAt"])
        iso = lambda minutes: datetime.fromtimestamp((now - minutes * 60000) / 1000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        base["approvals"]["actions"][0]["given"] = {"at": iso(5)}
        base["run"] = dict(base.get("run") or {}, lastReportAt=iso(20))
        cases["signNone"] = dict(clone(base), silence={"since": iso(20), "thresholdMin": 35})
        cases["signSilence"] = dict(clone(base), silence={"since": iso(1), "thresholdMin": 35})
        with tempfile.TemporaryDirectory() as tmp:
            harness, payload = Path(tmp) / "harness.cjs", Path(tmp) / "input.json"
            harness.write_text(HEAD + TAIL, encoding="utf-8")
            payload.write_text(json.dumps({"cases": cases, "now": now, "en": ui_catalog("en"), "fixtures": {}}), encoding="utf-8")
            proc = subprocess.run([NODE, str(harness), str(RENDERER), str(payload)], capture_output=True, text=True, timeout=60, cwd=tmp)
        if proc.returncode != 0 or not proc.stdout.strip():
            raise AssertionError(f"node rc={proc.returncode}: {proc.stderr[-2000:]}")
        cls.out = json.loads(proc.stdout)
        if "fatal" in cls.out:
            raise AssertionError(cls.out["fatal"])

    def places(self, name):
        got = self.out[name]
        offered = [o["kind"] for o in got["offers"]]
        in_items = [b[0] for i in got["items"] for b in i["buttons"]]
        return offered, in_items, [r["kind"] for r in got["line"]]

    def test_every_consent_to_give_is_offered_when_nothing_waits(self):
        got = self.out["offers"]
        self.assertEqual(self.out["violations"], [])
        self.assertEqual(self.places("offers"), (list(KINDS), [], []))
        self.assertEqual(got["all"], [[k, "waiting", False, True] for k in KINDS])
        self.assertEqual((got["bannerHidden"], got["headingHidden"], got["lineHidden"], got["heading"]), (False, False, True, "Wymaga Twojej uwagi"))
        catalog = ui_catalog("pl")
        for offer in got["offers"]:
            self.assertEqual(offer["effect"], catalog[f"ui.consentEffect.{offer['kind']}"])
            self.assertIn(SHA[:8], offer["detail"], "the shown version is visible, not only in the tooltip")
            self.assertIn(f"„{WORDS[offer['kind']]}”", offer["title"])
        ready = got["offers"][3]["effect"]
        self.assertIn("Merge i complete PR: agent nigdy bez polecenia właściciela", ready)

    def test_states_in_progress_and_given_are_the_compact_line(self):
        for name, state, text in (("running", "running", "czeka na "), ("after", "after", "zgoda dana ")):
            with self.subTest(name):
                got = self.out[name]
                self.assertEqual(self.places(name), ([], [], list(KINDS)))
                self.assertEqual(got["all"], [[k, state, True, False] for k in KINDS])
                self.assertEqual([r["detail"] for r in got["line"]], [text + k for k in KINDS])
                self.assertEqual((got["bannerHidden"], got["lineHidden"], got["inActs"]), (True, False, 0))

    def test_each_kind_has_exactly_one_place(self):
        self.assertEqual(self.places("mixed"), (["cp"], [], ["spec", "plan"]))
        self.assertEqual(self.places("claimed"), (["ready"], ["cp"], []))
        self.assertEqual(self.out["claimed"]["items"][0]["effects"], 1)
        self.assertEqual(self.places("runningItem"), ([], [], ["plan"]))
        self.assertEqual(self.out["runningItem"]["items"], [{"buttons": [], "effects": 0, "detail": "GO implement: czeka na recenzję"}])
        for name in ("mixed", "claimed", "runningItem"):
            kinds = [b[0] for b in self.out[name]["all"]]
            self.assertEqual(len(kinds), len(set(kinds)), name)

    def test_no_button_where_there_was_none(self):
        for name in ("none", "unknown", "disabled"):
            with self.subTest(name):
                got = self.out[name]
                self.assertEqual((got["all"], got["offers"], got["line"]), ([], [], []))
                self.assertEqual((got["bannerHidden"], got["lineHidden"]), (True, True))
        self.assertEqual((self.out["gone"]["all"], self.out["gone"]["bannerHidden"], self.out["gone"]["lineHidden"]), ([], True, True))
        got = self.out["anonymous"]   # without a session only a given consent is shown
        self.assertEqual(got["all"], [["spec", "after", True, False]])
        self.assertEqual((got["offers"], got["bannerHidden"]), ([], True))

    def test_a_consent_that_cannot_be_given_stays_disabled_with_a_visible_reason(self):
        for name in ("viewer", "notHere", "single", "commenter"):
            with self.subTest(name):
                got = self.out[name]
                self.assertEqual([o["kind"] for o in got["offers"]], ["cp"])
                self.assertEqual(got["offers"][0]["buttons"], [["cp", "waiting", True, False]])
                self.assertTrue(got["offers"][0]["detail"])
                self.assertTrue(got["offers"][0]["effect"])
                self.assertFalse([b for b in got["all"] if not b[2] or b[3]], got["all"])
        self.assertEqual(self.out["viewer"]["offers"][0]["detail"], ui_catalog("pl")["ui.viewer.readOnly"])

    def test_no_consent_to_give_beside_a_prototype_frame(self):
        got = self.out["framed"]
        self.assertTrue(got["frame"] and got["note"])
        self.assertEqual((got["all"], got["offers"]), ([["spec", "after", True, False]], []))

    def test_the_narrow_host_keeps_the_reason_next_to_the_button(self):
        css = (RENDERER.parent / "app.css").read_text(encoding="utf-8")
        hidden = [sel for sel, body in re.findall(r"([^{}]+)\{([^{}]*)\}", css) if "display: none" in body and ".wait-txt" in sel]
        self.assertEqual(hidden, [], "nothing of the waiting row is hidden on a narrow host: neither the reason nor the explanations")
        self.assertIn(".wait-txt", css)

    def test_the_block_stands_above_the_views(self):
        s = self.out["structure"]
        self.assertEqual(s["block"], ["attentionTitle", "attentionItems", "fbHost"])
        self.assertEqual(s["mainFirst"], "waitBanner")
        self.assertEqual(s["progress"][1:], ["stageBar", "consentLine", "acts"])   # the line of consents stands under the stage bar
        self.assertEqual((s["live"], s["lineAria"]), ("polite", "Stany zgód"))
        self.assertEqual([o["kind"] for o in self.out["otherView"]["offers"]], ["cp"])

    def test_clicks(self):
        self.assertEqual(self.out["clicks"], {"fromLine": 0, "sent": [["cp", SHA]]})
        self.assertEqual(self.out["window"], {"opened": 1, "closed": 0, "focusBack": True, "sent": 0})

    def test_drafts_of_feedback_stand_in_the_block(self):
        drafts = self.out["drafts"]
        self.assertEqual(drafts["waiting"], {"hidden": False, "inBlock": True, "heading": False, "kept": True})
        self.assertEqual(drafts["sent"], {"hidden": False, "heading": True})
        self.assertEqual(drafts["none"], {"hidden": True, "sections": 0})

    def test_a_later_silence_since_ends_the_waiting_item(self):
        self.assertEqual(len(self.out["signNone"]["items"]), 1)
        self.assertEqual(self.out["signSilence"]["items"], [])

    def test_english(self):
        en = self.out["en"]
        self.assertEqual((en["heading"], en["line"]), ("Needs your attention", "Approval states"))
        catalog = ui_catalog("en")
        self.assertEqual([o["effect"] for o in en["view"]["offers"]], [catalog[f"ui.consentEffect.{k}"] for k in KINDS])


if __name__ == "__main__":
    unittest.main()
