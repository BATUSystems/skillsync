"""CORE-2700-DASH F7.6: with `deps.skipUnchanged` an update that says what the page already shows is not drawn again.

- the nodes and the keyboard focus stay; the time in the footer and what `tick()` does follow;
- the clock alone draws nothing: the texts worded from it are written in place and equal the texts of a page drawn from nothing, the tabs of other
  worktrees are not part of the page, and no live region is written when it says the same;
- one changed field, another answer of the session or of `canApprove`, and every change the page made itself (a view, a document, a plan, the
  descriptions, a notice, an armed consent, a window that was closed or refused) make the next update draw in full;
- the open document is read at every update, also a skipped one (the watcher of the server does not see every document it serves), and drawn
  again only when it changed;
- without the option (a host of another page) every update draws, as before; the page itself (`app.js`) turns it on."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone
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


CLOCK = r"""
(async () => {
  const out = {};
  const copy = (v) => JSON.parse(JSON.stringify(v));
  const q = (m, s) => m.root.querySelector(s);
  const base = Date.parse(input.now0);
  let clock = base;
  const again = (d, n) => Object.assign(copy(d), { generatedAt: new Date(base + n * 1000).toISOString() });
  const nodes = (root) => { const all = []; const walk = (n) => n.childNodes.forEach((c) => { all.push(c); walk(c); }); walk(root); return all; };
  const kept = (before, root) => { const now = new Set(nodes(root)); const after = nodes(root); const was = new Set(before);
    return { gone: before.filter((n) => !now.has(n)).length, added: after.filter((n) => !was.has(n)).length }; };
  // the page as text: tags, attributes and words (`data-minute` and `data-w` are memory of `tick()` and of the animation; the page shows the width)
  const ser = (n) => (n.nodeType === 3 ? n.data : '<' + n.localName + [...n.attrs].filter(([k]) => k !== 'data-minute' && k !== 'data-w').map(([k, v]) => ` ${k}=${v}`).sort().join('') + (n.style && n.style.width ? ` width=${n.style.width}` : '') + '>' + n.childNodes.map(ser).join('') + '</>');
  const differs = (a, b) => { const x = ser(a), y = ser(b); if (x === y) return null; let i = 0; while (x[i] === y[i]) i++; return [x.slice(Math.max(0, i - 120), i + 80), y.slice(Math.max(0, i - 120), i + 80)]; };
  // writes inside a live region, also writes of the same text
  const live = (n) => { for (let x = n; x; x = x.parentNode) if (x.attrs && ((x.attrs.has('aria-live') && x.attrs.get('aria-live') !== 'off') || ['status', 'alert'].includes(x.attrs.get('role')))) return x; return null; };
  let writes = null;
  const note = (n) => { if (!writes) return; const region = live(n); if (region) writes.push((region.attrs.get('id') || region.attrs.get('class')) + ': ' + n.textContent.slice(0, 40)); };
  const own = Object.getOwnPropertyDescriptor(T.prototype, 'textContent');
  Object.defineProperty(T.prototype, 'textContent', { get: own.get, set(v) { note(this); own.set.call(this, v); } });
  const append = N.prototype.appendChild, remove = N.prototype.removeChild;
  N.prototype.appendChild = function (c) { note(this); return append.call(this, c); };
  N.prototype.removeChild = function (c) { note(this); return remove.call(this, c); };
  const wt = (i) => [{ id: 'a', current: true, lastActivity: 'x' }, { id: 'b', lastActivity: String(i), head: String(i), waiting: i % 2 }];
  const open = (d, deps) => mount(copy(d), { now: () => clock, deps: Object.assign({ skipUnchanged: true, forecastView: 'range' }, deps || {}) });
  // minutes: several boundaries, each followed by the update of the host and a tick; then the same page drawn from nothing at the same clock
  for (const [name, start, steps] of [['working', 0, [61, 122, 200, 400]], ['quiet', 36 * 60, [61, 122, 400]]]) {
    const data = input[name];
    clock = base + start * 1000;
    const m = open(data);
    m.board.update(again(data, 1));
    m.board.tick();
    const before = nodes(m.root);
    const focused = ['#metaMore', '#commitsBtn', '.phase-head', '.step-btn', '#foot summary'].map((s) => q(m, s)).filter(Boolean);
    if (focused[0]) focused[0].focus();
    const holder = m.doc.focused;
    const seen = [];
    const shownBefore = ser(m.root);
    for (const [i, seconds] of steps.entries()) {
      clock = base + (start + seconds) * 1000;
      writes = [];
      m.board.update(Object.assign(again(data, 1), { worktrees: wt(i) }));
      m.board.tick();
      const wrote = writes; writes = null;
      const fresh = open(data);
      fresh.board.update(Object.assign(again(data, 1), { worktrees: wt(i) }));
      fresh.board.tick();
      seen.push({ nodes: kept(before, m.root), differs: differs(m.root, fresh.root), writes: wrote });
      fresh.board.destroy();
    }
    out[name] = { seen, focus: m.doc.focused === holder, focusable: focused.length, held: focused.every((el) => el.isConnected), moved: ser(m.root) !== shownBefore };
    m.board.destroy();
  }
  // the same clock, only the request and the other tabs differ: nothing at all is written in a live region
  {
    clock = base;
    const m = open(input.working);
    m.board.update(again(input.working, 1));
    const before = nodes(m.root);
    writes = [];
    m.board.update(Object.assign(again(input.working, 9), { version: 99, worktrees: wt(3) }));
    m.board.tick();
    const still = kept(before, m.root);
    m.board.setLive('live');
    writes = [];
    m.board.setLive('live');
    out.still = { nodes: still, writes };
    writes = null;
    m.board.destroy();
  }
  // thresholds of the clock that change how the page is built: seen at the next tick, and equal to a page drawn from nothing
  out.thresholds = {};
  for (const [name, key, from, to, selector] of [['quietStage', 'quiet', 34 * 60, 36 * 60, '.stage.is-quiet'], ['silence', 'noStage', 34 * 60, 36 * 60, '#attentionItems .wait-item'],
    ['staleAgent', 'noStageWorking', 44 * 60, 46 * 60, '.agent-row.is-stale'], ['etaOver', 'working', 0, 5 * 60, '.eta-line.is-over'],
    ['oldConsent', 'consent', 9 * 60, 11 * 60, '#attentionItems .wait-item']]) {
    const data = input[key];
    clock = base + from * 1000;
    const m = open(data);
    m.board.update(again(data, 1));
    m.board.tick();
    const count = () => m.root.querySelectorAll(selector).length;
    const was = count();
    clock = base + to * 1000;
    m.board.tick();
    const fresh = open(data);
    fresh.board.tick();
    const now = count();
    const drawn = nodes(m.root);
    m.board.update(again(data, 2));   // the same data after the threshold: nothing is drawn a second time
    m.board.tick();
    out.thresholds[name] = { was, now, expected: fresh.root.querySelectorAll(selector).length, again: kept(drawn, m.root) };
    fresh.board.destroy();
    m.board.destroy();
  }
  // without the option the tick writes none of these texts: the next update draws them, as before
  {
    clock = base + 36 * 60000;
    const m = open(input.quiet, { skipUnchanged: undefined });
    m.board.tick();
    const words = () => ['.forecast', '.q-age', '.stage-note'].map((s) => text(q(m, s)));
    const was = words();
    clock += 120000;
    m.board.tick();
    out.otherHost = { same: JSON.stringify(words()) === JSON.stringify(was), there: was.every(Boolean) };
    m.board.destroy();
  }
  out.violations = violations;
  process.stdout.write(JSON.stringify(out));
})().catch((e) => { process.stdout.write(JSON.stringify({ fatal: String(e && e.stack || e) })); });
"""


def clock_data():
    """A page with every text worded from the clock: forecast, deadline of an operation, age of a question, a running subagent, a stage of screens."""
    data = page_data()
    start = ms(data["generatedAt"])
    iso = lambda seconds: datetime.fromtimestamp(start / 1000 + seconds, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    data["forecast"] = {"scope": "plan", "remaining": 3, "samples": 5, "lowSeconds": 1200, "medianSeconds": 1800, "highSeconds": 2400}
    data["eta"] = {"operation": "testy", "until": "12:00", "untilIso": iso(180), "steps": ["F2.1"], "shiftSeconds": 0}
    data["expertQuestions"] = {"open": 1, "blocking": 0, "runs": [], "items": [], "current": {"open": 1, "items": [{"id": "qn-1", "state": "open", "text": "t", "at": iso(-20)}]}}
    data["lastUpdate"] = iso(-5)
    stages = [stage for act in data["acts"] for stage in act.get("stages") or []]
    stages[0].update({"key": "stage_prototype", "state": "active", "since": "10:00", "done": False})
    data["prototype"] = {"writing": {"screensDone": 1, "screensPlanned": 3}}
    data["silence"] = {"since": data["generatedAt"], "thresholdMin": 35}
    data["run"].pop("lastReportAt", None)
    return data


@SKIP
class ClockWithoutRedraw(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        working = clock_data()
        quiet = clone(working)
        quiet["agents"] = None
        no_stage_working = clone(working)
        for act in no_stage_working["acts"]:
            for stage in act.get("stages") or []:
                if stage.get("state") == "active":
                    stage["state"] = "done"
        no_stage = clone(no_stage_working)
        no_stage["agents"] = None
        no_stage_working.pop("silence")
        consent = clone(no_stage)
        consent.pop("silence")
        consent["waiting"] = [{"what": "CP", "approve": "cp"}]
        consent["approvals"] = {"actions": [{"kind": "cp", "state": "after", "given": {"at": consent["generatedAt"]}}]}
        working["agents"]["running"][0]["etaIso"] = datetime.fromtimestamp(ms(working["generatedAt"]) / 1000 + 3000, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        thresholds = {"noStage": no_stage, "noStageWorking": no_stage_working, "consent": consent}
        cls.out = run_node(HEAD + CLOCK, {**thresholds, "working": working, "quiet": quiet, "now0": working["generatedAt"], "now": ms(working["generatedAt"]), "fixtures": {}})
        if "fatal" in cls.out:
            raise AssertionError(cls.out["fatal"])

    def test_the_request_and_other_tabs_write_nothing(self):
        self.assertEqual(self.out["violations"], [])
        self.assertEqual(self.out["still"], {"nodes": {"gone": 0, "added": 0}, "writes": []})

    def test_the_minutes_keep_the_nodes_and_say_what_a_new_page_says(self):
        for name in ("working", "quiet"):
            seen = self.out[name]
            for index, step in enumerate(seen["seen"]):
                with self.subTest(name=name, step=index):
                    self.assertEqual(step["nodes"], {"gone": 0, "added": 0})
                    self.assertIsNone(step["differs"])
            self.assertTrue(seen["moved"], "control: the texts of the clock changed on the way")

    def test_the_focus_stays_on_the_same_node(self):
        for name in ("working", "quiet"):
            with self.subTest(name=name):
                self.assertGreaterEqual(self.out[name]["focusable"], 3, "control: there is something to focus")
                self.assertEqual((self.out[name]["focus"], self.out[name]["held"]), (True, True))

    def test_a_live_region_is_written_only_when_what_it_says_changes(self):
        for index, step in enumerate(self.out["working"]["seen"]):
            with self.subTest(step=index):
                self.assertEqual(step["writes"], [])
        for index, step in enumerate(self.out["quiet"]["seen"]):
            with self.subTest(step=index):
                self.assertEqual([w for w in step["writes"] if "min" not in w], [], "only the minutes of the silence")

    def test_a_threshold_of_the_clock_is_seen_at_the_next_tick(self):
        for name, seen in self.out["thresholds"].items():
            with self.subTest(name=name):
                self.assertNotEqual(seen["now"], seen["was"], "control: the threshold changes what is there")
                self.assertEqual(seen["now"], seen["expected"])
                self.assertEqual(seen["again"], {"gone": 0, "added": 0})

    def test_without_the_option_the_tick_writes_no_new_text(self):
        self.assertEqual(self.out["otherHost"], {"same": True, "there": True})


if __name__ == "__main__":
    unittest.main()
