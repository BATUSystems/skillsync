"""CORE-2700-DASH F7.6: with `deps.skipUnchanged` an update that says what the page already shows is not drawn again.

- the nodes and the keyboard focus stay; the time in the footer and what `tick()` does follow;
- one changed field, a new minute, another answer of the session or of `canApprove`, and every change the page made itself (a view, a document, a plan, the
  descriptions, a notice, an armed consent, a window that was closed or refused) make the next update draw in full;
- the open document is read at every update, also a skipped one (the watcher of the server does not see every document it serves), and drawn
  again only when it changed;
- without the option (a host of another page) every update draws, as before; the page itself (`app.js`) turns it on."""
from __future__ import annotations

import unittest
from pathlib import Path

from tests.test_skillsync_dashboard_consents import action, status
from tests.test_skillsync_dashboard_renderer import ADAPTER, NODE_MAJOR, ms
from tests.test_skillsync_dashboard_renderer_i18n import HEAD, clone, run_node
from tests.test_skillsync_dashboard_steps import page_data

SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")

TAIL = r"""
(async () => {
  const out = {};
  const copy = (v) => JSON.parse(JSON.stringify(v));
  const q = (m, s) => m.root.querySelector(s);
  const base = Date.parse(input.data.generatedAt) - (Date.parse(input.data.generatedAt) % 60000);
  let clock = base;
  // the same status as the server answers it again: only the fields of the request differ
  let request = 0;
  const again = (d) => { request += 1; return Object.assign(copy(d), { generatedAt: new Date(base + request * 1000).toISOString(), version: d.version }); };
  const probes = (m) => ['.step-btn', '#foot span', '#acts .act', '#phases .phase', '#docList details'].map((s) => q(m, s));
  // true = the update drew the page again (all the parts), false = it kept every node
  const update = (m, d) => {
    const before = probes(m);
    m.board.update(d);
    const same = probes(m).map((node, i) => node === before[i]);
    if (same.every(Boolean)) return false;
    return same.some(Boolean) ? 'partly' : true;
  };
  const session = { value: null };
  const open = (d, opts) => {
    clock = base;
    const o = opts || {};
    const m = mount(copy(d), { now: () => clock, preview: o.preview, actions: o.actions,
      deps: Object.assign({ skipUnchanged: true }, o.session ? { session: () => session.value } : {}, o.deps || {}) });
    return m;
  };
  const approver = () => ({ state: 'user', name: 'a', roles: ['approver'], approver: true, mustChange: false, loginAllowed: true, passwordMin: 8 });

  // identical: the nodes and the focus stay, the footer says the new time, a tick after it rebuilds nothing
  {
    const m = open(input.data);
    const button = q(m, '.step-btn');
    button.dispatchEvent(new Ev('focusin'));
    button.focus();
    const foot = text(q(m, '#foot'));
    const next = again(input.data);
    next.generatedAt = new Date(base + 3600000).toISOString();
    next.version = (input.data.version || 0) + 7;
    const drawn = update(m, next);
    const tickBefore = q(m, '.step-btn');
    m.board.tick();
    out.identical = { drawn, focus: m.doc.focused === button, same: q(m, '.step-btn') === button && tickBefore === button, footChanged: text(q(m, '#foot')) !== foot };
    m.board.destroy();
  }
  // the silence block and an attention item: the tick of a skipped update keeps them too
  {
    const m = open(input.silent);
    clock = base + 40 * 60000;
    m.board.update(copy(input.silent));
    const item = q(m, '#attentionItems .wait-item');
    m.board.update(again(input.silent));
    m.board.tick();
    out.silent = { there: Boolean(item), same: q(m, '#attentionItems .wait-item') === item };
    m.board.destroy();
  }
  // without the option every update draws
  {
    const m = open(input.data, { deps: { skipUnchanged: undefined } });
    out.optOut = [update(m, again(input.data)), update(m, again(input.data))];
    m.board.destroy();
  }
  // one field changed
  {
    const m = open(input.data);
    const changed = again(input.data);
    changed.progress.phases[0].steps[0].title = 'inny tytul';
    out.changed = { drawn: update(m, changed), shown: text(q(m, '#phases')).includes('inny tytul'), then: update(m, again(changed)) };
    m.board.destroy();
  }
  // every reason to forget the last drawing: `before` is a skipped update, `after` the update that follows the event, `next` the one after it
  const cases = {
    minute: [(m) => { clock = base + 60000; }],
    session: [(m) => { session.value = Object.assign(approver(), { roles: [], approver: false }); }, { session: true }],
    canApprove: [(m) => { m.allowed.value = false; }],
    view: [(m) => { m.board.setView('docs', false); }],
    sameView: [(m) => { m.board.setView('progress', false); }],
    tabClick: [(m) => { q(m, '#tab-docs').click(); }],
    doc: [(m) => { m.board.setDoc('docs/specs/other.md'); }],
    testsStep: [(m) => { m.board.setTestsStep('F1.1'); }],
    plan: [(m) => { m.root.querySelectorAll('#planMenu li')[1].click(); }],
    descriptions: [(m) => { m.board.setDescriptions({}); }],
    notice: [(m) => { m.board.setNotice({ ok: false, word: 'CP', text: 'x' }); }],
    sessionChanged: [(m) => { m.board.sessionChanged(); }],
    closeDialogs: [(m) => { m.board.closeDialogs(); }],
    armed: [(m) => { q(m, 'button[data-approve="cp"]').click(); }],
    consentCancel: [(m) => { q(m, 'button[data-approve="cp"]').click(); q(m, '[data-consent-cancel]').click(); }, { session: true }],
    passwordClose: [(m) => { q(m, '[data-session="password"]').click(); q(m, '[data-pw-cancel]').click(); }, { session: true }],
    passwordRefused: [async (m) => {
      q(m, '[data-session="password"]').click();
      for (const [name, value] of [['current', 'old-words-1'], ['next', 'new-words-22'], ['repeat', 'new-words-22']]) q(m, `[data-pw="${name}"]`).value = value;
      m.board.update(again(input.consent));   // drawn: opening the window changed nothing
      q(m, '[data-pw-save]').click();
      await tick(); await tick();
    }, { session: true }],
  };
  out.cases = {};
  for (const [name, [event, opts]] of Object.entries(cases)) {
    const o = opts || {};
    session.value = approver();
    const allowed = { value: true };
    const m = open(input.consent, { session: o.session, deps: { canApprove: () => allowed.value }, actions: { changePassword: () => Promise.resolve({ ok: false, code: 'x' }) } });
    m.allowed = allowed;
    const before = update(m, again(input.consent));
    await event(m);
    const after = update(m, again(input.consent));
    out.cases[name] = { before, after, next: update(m, again(input.consent)) };
    m.board.destroy();
  }
  // changes that go through no `render()` at all: each one forgets the last drawing by itself. `quiet` is the control right before the change
  {
    const settle = async () => { await tick(); await tick(); await tick(); };
    const around = (m, d, change) => {
      const quiet = update(m, again(d));
      change();
      return { quiet, after: update(m, again(d)), next: update(m, again(d)) };
    };
    out.direct = {};
    // „show more tests”: the answer never comes, so no `render()` follows the click
    {
      const asked = [];
      const m = open(input.tests, { actions: { loadTests: (a) => { asked.push(a); return new Promise(() => {}); } } });
      out.direct.moreTests = around(m, input.tests, () => q(m, '.tmore').click());
      out.direct.moreTests.asked = asked.length;
      m.board.destroy();
    }
    // the window of a prototype action, cancelled
    {
      session.value = approver();
      const view = { schema: 1, slug: 'run-alpha', title: 'Alpha', format: 2, version: 'a'.repeat(64), iteration: 1, writing: null, sourceWrites: false, iterations: [1],
        can: { accept: true, restore: true, project: true }, problems: [], threadsMore: 0, screens: [{ id: 's1', title: 'One', hash: 'b'.repeat(64), state: 'pending' }], threads: [] };
      const m = open(input.protos, { session: true, actions: { loadPrototype: () => Promise.resolve({ ok: true, data: view }),
        prototypeAction: () => Promise.resolve({ ok: true }) } });
      q(m, '[data-proto-manage="run-alpha"]').click();
      await settle();
      m.board.update(again(input.protos));
      q(m, '[data-proto-act="accept"]').click();
      const there = Boolean(q(m, '[data-proto-cancel]'));
      m.board.update(again(input.protos));
      out.direct.protoWindow = around(m, input.protos, () => q(m, '[data-proto-cancel]').click());
      out.direct.protoWindow.opened = there && !q(m, '[data-proto-cancel]');
      m.board.destroy();
    }
    // the window of a change request, cancelled
    {
      const m = open(input.drafts, { actions: { feedbackApprove: () => Promise.resolve({ ok: true }) } });
      q(m, 'button.fb-approve').click();
      const there = Boolean(q(m, '.fb-modal button.fb-cancel'));
      m.board.update(again(input.drafts));
      out.direct.feedbackWindow = around(m, input.drafts, () => q(m, '.fb-modal button.fb-cancel').click());
      out.direct.feedbackWindow.opened = there && !q(m, '.fb-modal');
      m.board.destroy();
    }
  }
  // a consent: the armed button stays armed after a drawing, a new sha is what gets sent, and no button is left „saving”
  {
    const m = open(input.consent);
    const sel = 'button[data-approve="cp"]';
    q(m, sel).click();
    m.board.update(again(input.consent));
    const armed = q(m, sel).getAttribute('class');
    const newer = again(input.consent);
    newer.approvals.actions[0].sha = 'f'.repeat(40);
    m.board.update(newer);
    q(m, sel).click();
    m.board.update(again(newer));
    const label = text(q(m, sel));
    await tick(); await tick(); await tick();
    m.board.update(again(newer));
    out.consent = { armed, sent: m.calls.approve.map((a) => a.sha), saving: label, after: text(q(m, sel)), cls: q(m, sel).getAttribute('class'), then: update(m, again(newer)) };
    m.board.destroy();
  }
  // a window of consent never stays for another sha: the changed status closes it, also after identical ones
  {
    session.value = approver();
    const m = open(input.consent, { session: true });
    q(m, 'button[data-approve="cp"]').click();
    m.board.update(again(input.consent));
    m.board.update(again(input.consent));
    const kept = Boolean(q(m, '[data-consent-cancel]'));
    const newer = again(input.consent);
    newer.approvals.actions[0].sha = 'e'.repeat(40);
    m.board.update(newer);
    out.window = { kept, closed: !q(m, '[data-consent-cancel]') };
    m.board.destroy();
  }
  // the open document: read at every update (also an update of the same `version`: a document the watcher of the host does not see), and
  // drawn again only when what it says changed; a failed read is tried again
  for (const [key, skip] of [['document', true], ['documentOptOut', undefined]]) {
    let html = '<p>one</p>', fail = false;
    const reads = [];
    const m = open(input.data, { deps: { skipUnchanged: skip }, actions: { loadDoc: (p) => { reads.push(p); return fail ? Promise.reject(new Error('gone'))
      : Promise.resolve({ path: p, status: 'draft', mtime: '2026-01-12T10:00:00Z', html, truncated: false }); } } });
    const settle = async () => { await tick(); await tick(); };
    m.board.setView('docs', false);
    await settle();
    m.board.update(again(input.data));   // drawn after the change of view
    await settle();
    const seen = () => m.calls.mountHtml[m.calls.mountHtml.length - 1];
    const step = async (d) => { const n = reads.length, drawn = m.calls.mountHtml.length; m.board.update(d); await settle();
      return [reads.length - n, seen(), m.calls.mountHtml.length - drawn]; };
    const res = { same: await step(again(input.data)) };
    html = '<p>two</p>';
    res.unannounced = await step(again(input.data));
    const bumped = again(input.data); bumped.version = (input.data.version || 0) + 1;
    res.version = await step(bumped);
    res.repeat = await step(again(bumped));
    fail = true;
    const third = again(bumped); third.version += 1;
    res.failing = await step(third);
    fail = false;
    res.retried = (await step(again(third)))[0];
    res.settled = (await step(again(third)))[0];
    res.retry = Boolean(q(m, '#retryDoc'));
    out[key] = res;
    m.board.destroy();
  }
  // answers that come out of order: only the open document is drawn
  {
    const waiting = [];
    const m = open(input.data, { actions: { loadDoc: (p) => new Promise((resolve, reject) => waiting.push({ p, resolve, reject })) } });
    const settle = async () => { await tick(); await tick(); };
    const answer = (w) => w.resolve({ path: w.p, status: 'draft', mtime: '2026-01-12T10:00:00Z', html: w.p, truncated: false });
    const choose = (p) => { m.board.setDoc(p); m.board.setView('docs', false); return waiting[waiting.length - 1]; };
    const drawn = () => ({ html: m.calls.mountHtml.slice(), retry: Boolean(q(m, '#retryDoc')) });
    const first = choose('docs/a.md'), second = choose('docs/b.md');
    answer(second); await settle();
    answer(first); await settle();
    out.lateAnswer = drawn();
    const third = choose('docs/c.md'), fourth = choose('docs/d.md');
    answer(fourth); await settle();
    third.reject(new Error('gone')); await settle();
    out.lateError = drawn();
    const fifth = choose('docs/e.md');
    m.board.setDoc('docs/f.md');
    answer(fifth); await settle();
    out.lateAfterSetDoc = drawn();
    m.board.destroy();
  }
  // the same error again keeps the view (and the focus on „try again”), another error draws
  {
    let reason = 'gone';
    const reads = [];
    const m = open(input.data, { actions: { loadDoc: (p) => { reads.push(p); return reason
      ? Promise.reject(new Error(reason)) : Promise.resolve({ path: p, status: 'draft', mtime: '2026-01-12T10:00:00Z', html: 'ok', truncated: false }); } } });
    const settle = async () => { await tick(); await tick(); };
    m.board.setDoc('docs/a.md');
    m.board.setView('docs', false); await settle();
    const button = q(m, '#retryDoc');
    button.focus();
    const n = reads.length;
    m.board.update(again(input.data)); await settle();
    m.board.update(again(input.data)); await settle();
    const polled = { reads: reads.length - n, same: q(m, '#retryDoc') === button, focus: m.doc.focused === button };
    button.click(); await settle();
    const clicked = { same: q(m, '#retryDoc') === button, focus: m.doc.focused === button };
    reason = 'other';
    m.board.update(again(input.data)); await settle();
    const other = { same: q(m, '#retryDoc') === button, shown: text(q(m, '#docView')).includes('other') };
    reason = null;
    m.board.update(again(input.data)); await settle();
    const good = Boolean(q(m, '#retryDoc'));
    reason = 'other';
    m.board.update(again(input.data)); await settle();
    out.repeatedError = { polled, clicked, other, good, back: Boolean(q(m, '#retryDoc')) };
    m.board.destroy();
  }
  out.violations = violations;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


@SKIP
class SkipUnchanged(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        data = page_data()
        data["agents"] = None
        data["plans"] = list(data["plans"]) + [{"path": "docs/plans/other.md", "title": "Inny", "status": "draft"}]
        consent = clone(data)
        offer = status([action("cp", "waiting", "2 commity")])
        consent.update({key: offer[key] for key in ("approvals", "waiting", "silence", "prototype", "singleOrigin", "expertQuestions", "feedback")})
        silent = clone(consent)
        silent["silence"] = {"since": data["generatedAt"], "thresholdMin": 35}
        silent["run"].pop("lastReportAt", None)
        tests = clone(data)
        tests["tests"] = {"failedTotal": 0, "runningTotal": 1, "skipped": [], "sections": [
            {"step": {"id": "F1.1", "title": "x"}, "state": "running", "attempts": [{"n": 1, "state": "running", "levels": "tests",
             "counts": {"total": 3, "running": 3}, "groups": [{"name": "G", "state": "running", "total": 3, "counts": {},
                                                               "tests": [{"name": "t1", "state": "running"}]}]}]}]}
        protos = clone(consent)
        protos["prototypes"] = [{"slug": "run-alpha", "screens": 1, "accepted": 0, "iteration": 1, "threads": {}}]
        drafts = clone(consent)
        drafts["feedback"] = {"enabled": True, "total": 1, "drafts": [
            {"draft": "F1", "state": "waiting", "reason": None, "sha": "a" * 64, "sha12": "a" * 12, "generic": False, "given": None,
             "view": {"layer": "org", "target": {"organization": "O", "project": "P", "area": "A", "type": "Task"}, "mode": "create",
                      "item": None, "item_title": None, "title": "T", "tags": [], "body": "B",
                      "scan": {"status": "PASS", "coverage": "identity", "warnings": []}, "warning": None}}]}
        cls.out = run_node(HEAD + TAIL, {"data": data, "consent": consent, "silent": silent, "tests": tests, "protos": protos, "drafts": drafts,
                                         "now": ms(data["generatedAt"]), "fixtures": {}})

    def test_an_identical_status_keeps_the_nodes_and_the_focus(self):
        self.assertEqual(self.out["violations"], [])
        self.assertEqual(self.out["identical"], {"drawn": False, "focus": True, "same": True, "footChanged": True})
        self.assertEqual(self.out["silent"], {"there": True, "same": True})

    def test_without_the_option_every_update_draws(self):
        self.assertEqual(self.out["optOut"], [True, True])

    def test_one_changed_field_draws_again(self):
        self.assertEqual(self.out["changed"], {"drawn": True, "shown": True, "then": False})

    def test_every_change_of_the_page_or_around_it_forgets_the_last_drawing(self):
        for name, seen in self.out["cases"].items():
            with self.subTest(name=name):
                self.assertEqual(seen, {"before": False, "after": True, "next": False})

    def test_a_consent_keeps_neither_an_old_sha_nor_the_saving_state(self):
        seen = self.out["consent"]
        self.assertIn("is-armed", seen["armed"])
        self.assertEqual(seen["sent"], ["f" * 40])
        self.assertNotEqual(seen["saving"], seen["after"])
        self.assertNotIn("is-armed", seen["cls"])
        self.assertFalse(seen["then"])
        self.assertEqual(self.out["window"], {"kept": True, "closed": True})

    def test_a_change_made_without_a_drawing_forgets_the_last_one(self):
        for name in ("moreTests", "protoWindow", "feedbackWindow"):
            with self.subTest(name=name):
                seen = self.out["direct"][name]
                self.assertEqual((seen["quiet"], seen["after"], seen["next"]), (False, True, False))
        self.assertEqual(self.out["direct"]["moreTests"]["asked"], 1, "control: the click asked for the tests")
        self.assertTrue(self.out["direct"]["protoWindow"]["opened"], "control: the window was there and is gone")
        self.assertTrue(self.out["direct"]["feedbackWindow"]["opened"], "control: the window was there and is gone")

    def test_the_open_document_is_read_at_every_update_and_drawn_only_when_it_changed(self):
        seen = self.out["document"]
        self.assertEqual(seen["same"], [1, "<p>one</p>", 0], "the same document keeps its nodes")
        self.assertEqual(seen["unannounced"], [1, "<p>two</p>", 1], "the same `version` and mtime, another text")
        self.assertEqual(seen["version"], [1, "<p>two</p>", 0])
        self.assertEqual(seen["repeat"], [1, "<p>two</p>", 0])
        self.assertEqual(seen["failing"][0], 1)
        self.assertEqual((seen["retried"], seen["settled"], seen["retry"]), (1, 1, False))

    def test_without_the_option_the_open_document_is_read_at_every_update(self):
        seen = self.out["documentOptOut"]
        self.assertEqual((seen["same"][0], seen["unannounced"][:2]), (1, [1, "<p>two</p>"]))

    def test_a_late_answer_for_another_document_draws_nothing(self):
        self.assertEqual(self.out["lateAnswer"], {"html": ["docs/b.md"], "retry": False})
        self.assertEqual(self.out["lateError"], {"html": ["docs/b.md", "docs/d.md"], "retry": False})
        self.assertEqual(self.out["lateAfterSetDoc"], {"html": ["docs/b.md", "docs/d.md"], "retry": False})

    def test_the_same_error_again_keeps_the_view_and_the_focus(self):
        seen = self.out["repeatedError"]
        self.assertEqual(seen["polled"], {"reads": 2, "same": True, "focus": True})
        self.assertEqual(seen["clicked"], {"same": True, "focus": True})
        self.assertEqual(seen["other"], {"same": False, "shown": True}, "control: another error is drawn")
        self.assertEqual((seen["good"], seen["back"]), (False, True), "the same error after a good answer is drawn again")

    def test_the_page_turns_the_option_on(self):
        source = Path(ADAPTER).read_text(encoding="utf-8")
        self.assertRegex(source, r"function makeBoard\(\) \{[\s\S]{0,2500}?\bskipUnchanged: true,")


if __name__ == "__main__":
    unittest.main()
