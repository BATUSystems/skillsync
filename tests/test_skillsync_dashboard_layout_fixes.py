"""CORE-2700-DASH F8a: the defects of layout and accessibility of the status page found in a real browser (U1-U11).

Behaviour is asked of the renderer in the shadow DOM of the renderer test; rules that only a style sheet carries are asked of `app.css`. What the sizes of a
real browser show (where the first step stands, where the focus ring is drawn) is not proven here.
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
from skillsync_workflow import i18n, prototype_server  # noqa: E402
from tests.test_skillsync_dashboard_renderer import HARNESS, NODE_MAJOR, RENDERER, fixture_files, ms  # noqa: E402
from tests.test_skillsync_dashboard_renderer_compat import run_with  # noqa: E402

SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")
ASSETS = RENDERER.parent
SKILL = ASSETS.parent

_HEAD = HARNESS[:HARNESS.index("(async () => {\n  const out = { fixtures: {}")]
_TAIL = r"""
const out = {};
const data = () => JSON.parse(JSON.stringify(input.status));
const q = (m, s) => m.root.querySelector(s);
const all = (m, s) => m.root.querySelectorAll(s).__asArray();
const press = (el, key, init) => { const e = new Ev('keydown', Object.assign({ key }, init || {})); el.dispatchEvent(e); return e.defaultPrevented; };
const focused = (m) => (m.doc.focused ? m.doc.focused.getAttribute('data-plan') ?? m.doc.focused.getAttribute('id') : null);

// ---- the folds of the implementation and of the attention block
{
  const m = mount(data(), { now: input.now });
  out.stage = { real: q(m, '#stage-real').hidden, button: q(m, '[data-stage="real"]').getAttribute('aria-expanded') };
  const noSteps = data(); noSteps.progress.phases = [];
  const n = mount(noSteps, { now: input.now });
  out.stage.withoutSteps = q(n, '#stage-real').hidden;
  q(m, '[data-stage="real"]').click();
  m.board.update(data());
  out.stage.afterClick = q(m, '#stage-real').hidden;
  const help = q(m, '#acts details.progress-more');
  out.progress = { help: help !== null, open: help.hasAttribute('open'), legendIn: help.querySelector('[data-bar-legend]') !== null,
    noteInNow: q(m, '#acts .now .now-note') !== null, noteInHelp: help.querySelector('.now-note') !== null };
  const item = q(m, '#attentionItems .wait-item');
  const more = item.querySelector('details.wait-more');
  out.wait = { more: more !== null, open: more.hasAttribute('open'), source: more.querySelector('small') !== null,
    effectOutside: item.querySelector('.consent-effect') !== null && more.querySelector('.consent-effect') === null,
    detailOutside: item.querySelector('.consent-detail') !== null && more.querySelector('.consent-detail') === null,
    button: item.querySelector('button[data-approve]') !== null && more.querySelector('button') === null };
  m.board.destroy(); n.board.destroy();
}

// ---- the menu of plans with the keyboard
{
  const m = mount(data(), { now: input.now });
  const btn = q(m, '#planBtn'), menu = q(m, '#planMenu');
  const state = () => ({ open: !menu.hidden, expanded: btn.getAttribute('aria-expanded'), focused: focused(m) });
  const option = () => m.doc.focused;
  const k = {};
  k.options = all(m, '#planMenu [role="option"]').map((o) => o.getAttribute('tabindex'));
  k.paths = all(m, '#planMenu [role="option"]').map((o) => o.getAttribute('data-plan'));
  k.label = menu.getAttribute('aria-label');
  k.downPrevented = press(btn, 'ArrowDown');
  k.opened = state();
  press(option(), 'End'); k.end = state();
  press(option(), 'ArrowDown'); k.pastEnd = state();
  press(option(), 'ArrowUp'); k.up = state();
  press(option(), 'Home'); k.home = state();
  press(option(), 'ArrowDown'); k.down = state();
  const chosen = focused(m);
  m.doc.focused = null;
  const changed = data(); changed.plans[0].status = 'abandoned';
  m.board.update(changed);   // the list is built again under the focus
  k.afterUpdate = state();
  const views = m.board.state().view;
  m.board.handleKey(new Ev('keydown', { key: 'd', target: option() }));
  k.pageKeyIgnored = m.board.state().view === views;
  press(option(), 'Escape'); k.escape = state();
  press(btn, 'ArrowDown'); press(option(), 'ArrowDown'); press(option(), 'Enter');
  k.enter = state(); k.picked = m.calls.selectPlan.slice();
  press(btn, 'ArrowDown'); k.tabPrevented = press(option(), 'Tab'); k.tab = state();
  k.chosen = chosen;
  out.menu = k;
  m.board.destroy();
}

// ---- the list of open plans, the way past it and the headings
{
  const many = data();
  many.plans = Array.from({ length: 20 }, (_, i) => ({ path: 'docs/plans/p' + i + '.md', title: 'Plan: numer ' + i + ' z `kodem' + i + '`', status: 'draft' }));
  many.plans[0] = Object.assign({}, data().plan, { path: data().plan.path, title: data().plan.title, status: 'in_progress' });
  const m = mount(many, { now: input.now });
  const shown = () => all(m, '#sidePlans li').filter((li) => !li.hidden).length;
  const more = q(m, '#sideMore');
  const side = { rows: all(m, '#sidePlans li').length, shown: shown(), more: text(more), expanded: more.getAttribute('aria-expanded'), moreHidden: more.hidden,
    currentShown: all(m, '#sidePlans li').filter((li) => !li.hidden).some((li) => li.querySelector('[aria-current="true"]') !== null),
    narrow: all(m, '#sidePlans li.is-first [aria-current="true"]').length };
  const name = q(m, '#sidePlans .side-plan-name');
  side.name = text(name); side.code = name.querySelector('.mono') !== null;
  more.click();
  side.after = { shown: shown(), expanded: more.getAttribute('aria-expanded'), cls: q(m, '#sidePlans').getAttribute('class') };
  more.click();
  side.back = shown();
  const skip = q(m, '.skip-link');
  const first = q(m, '.dash-wrap').childNodes[0] === skip;
  const nav = m.calls.nav.length;
  skip.click();
  side.skip = { first, name: skip.localName, text: text(skip), toMain: m.doc.focused === q(m, 'main'), tabindex: q(m, 'main').getAttribute('tabindex'), navigated: m.calls.nav.length - nav };
  side.headings = { group: q(m, '#sidePlansTitle').localName, phases: all(m, '#phases [role="heading"]').map((h) => h.getAttribute('aria-level')) };
  out.side = side;
  m.board.destroy();
}

// ---- the header in one line: the secondary facts behind a button
{
  const m = mount(data(), { now: input.now });
  const meta = q(m, '#meta'), more = q(m, '#metaMore');
  const secondary = () => all(m, '#meta [data-more]').length;
  const head = { secondary: secondary(), cls: meta.getAttribute('class'), expanded: more.getAttribute('aria-expanded'), last: meta.childNodes[meta.childNodes.length - 1] === more,
    elapsed: q(m, '#meta [data-more] #elapsed') !== null, ago: q(m, '#meta [data-more] #ago') !== null };
  more.click();
  head.open = { cls: meta.getAttribute('class'), expanded: more.getAttribute('aria-expanded') };
  meta.parentNode.dispatchEvent(new Ev('focusin', { target: more }));
  more.dispatchEvent(new Ev('focusin'));
  const changed = data(); changed.run = Object.assign({}, changed.run, { id: 'inny-przebieg' });
  m.doc.focused = null;
  m.board.update(changed);
  const again = q(m, '#metaMore');
  head.redrawn = { cls: meta.getAttribute('class'), expanded: again.getAttribute('aria-expanded'), focused: m.doc.focused === again };
  m.board.handleKey(new Ev('keydown', { key: 'Escape' }));
  head.escape = { cls: meta.getAttribute('class'), expanded: again.getAttribute('aria-expanded') };
  const bad = data(); bad.delivery = { mode: 'invalid', source: 'invalid' }; bad.git = bad.git || { branch: 'x' };
  m.board.update(bad);
  const chip = q(m, '#meta [data-delivery="invalid"]');
  head.invalidAlwaysShown = chip !== null && chip.closest('[data-more]') === null;
  out.head = head;
  m.board.destroy();
}

// ---- the button of the list of open plans with no and with one open plan
{
  out.few = [0, 1].map((count) => {
    const d = data(); d.plans = d.plans.filter((p) => p.path === d.plan.path).slice(0, count);
    const m = mount(d, { now: input.now });
    const more = q(m, '#sideMore');
    const seen = { rows: all(m, '#sidePlans li').length, hidden: more.hidden, classes: (more.getAttribute('class') || '').split(' ') };
    m.board.destroy();
    return seen;
  });
}

// ---- every item of attention has its own fold
{
  const d = data();
  const silent = (min) => ({ what: 'brak raportu od ' + min + ' min', source: 'silence', action: 'Zajrzyj', since: '11:00' });
  d.waiting = [d.waiting[0], { what: 'odpowiedź na Q1', source: 'checkpoint', action: 'Odpowiedz', since: '12:00' }, silent(40)];
  const m = mount(d, { now: input.now });
  const folds = () => all(m, '#attentionItems details.wait-more');
  const opened = () => folds().map((f) => f.hasAttribute('open'));
  const w = { count: folds().length, ids: new Set(folds().map((f) => f.getAttribute('data-fold'))).size };
  for (const i of [1, 2]) { folds()[i].setAttribute('open', ''); folds()[i].dispatchEvent(new Ev('toggle')); }
  folds()[1].querySelector('summary').dispatchEvent(new Ev('focusin'));
  m.doc.focused = null;
  const next = JSON.parse(JSON.stringify(d)); next.waiting[2] = silent(41);
  m.board.update(next);
  w.opened = opened();
  w.focus = folds().map((f) => f.querySelector('summary') === m.doc.focused);
  out.waits = w;
  m.board.destroy();
}

// ---- the focus of a rebuilt plan menu does not scroll the page; „Szczegóły” closes what any click closes; Escape moves the focus only from the header facts
{
  const d = data();
  d.git = Object.assign({ branch: 'feat/x' }, d.git);
  d.delivery = Object.assign({}, d.delivery, { mode: 'direct', ahead: 1, commits: [{ sha: 'abc1234', subject: 'x' }] });
  const m = mount(d, { now: input.now });
  const proto = Object.getPrototypeOf(m.root);
  const plain = proto.focus;
  const asked = [];
  proto.focus = function (how) { if (this.getAttribute('role') === 'option') asked.push(how || null); plain.call(this); };
  press(q(m, '#planBtn'), 'ArrowDown');
  press(m.doc.focused, 'ArrowDown');
  const byUser = asked.splice(0);
  const changed = JSON.parse(JSON.stringify(d)); changed.plans[0].status = 'abandoned';
  m.board.update(changed);
  out.scroll = { byUser, rebuilt: asked.splice(0) };
  proto.focus = plain;

  const menu = { before: !q(m, '#planMenu').hidden };
  q(m, '#metaMore').click();
  menu.after = !q(m, '#planMenu').hidden; menu.meta = q(m, '#meta').getAttribute('class');
  q(m, '#commitsBtn').click();
  const commits = { before: !q(m, '#commitsPanel').hidden };
  q(m, '#metaMore').click();
  commits.after = !q(m, '#commitsPanel').hidden; commits.meta = q(m, '#meta').getAttribute('class');
  out.details = { menu, commits };

  const escape = (from) => {
    q(m, '#metaMore').click();
    const el = from();
    el.dispatchEvent(new Ev('focusin'));
    m.doc.focused = el;
    m.board.handleKey(new Ev('keydown', { key: 'Escape', target: el }));
    return { cls: q(m, '#meta').getAttribute('class'), moved: m.doc.focused !== el, toButton: m.doc.focused === q(m, '#metaMore') };
  };
  out.escapeFrom = { outside: escape(() => q(m, '#planBtn')), inside: escape(() => q(m, '#meta #elapsed')) };
  m.board.destroy();
}
// ---- a redraw keeps the keyboard focus on the controls of the header facts and of the footer
{
  const base = () => {
    const d = data();
    d.git = Object.assign({}, d.git, { branch: 'feat/x', branchUrl: 'https://example.test/tree/x', branchPushed: true });
    d.delivery = Object.assign({}, d.delivery, { mode: 'direct', ahead: 1, commits: [{ sha: 'abc1234', subject: 'x' }] });
    d.project = Object.assign({}, d.project, { worktree: { kind: 'worktree', name: 'x', path: '/tmp/x' } });
    d.plan = Object.assign({}, d.plan, { pr: { number: 7, url: 'https://example.test/pr/7' } });
    d.plans = d.plans.map((p) => (p.path === d.plan.path ? Object.assign({}, p, { milestone: 'M1/P2' }) : p));
    d.milestones = [];
    return d;
  };
  const open = () => {
    const m = mount(base(), { now: input.now, actions: { openMilestone: () => {} } });
    m.board.setDescriptions({ workdir_chip: { title: 'Katalog', text: 'Opis' } });
    return m;
  };
  let run = 0;
  // an update that changes the status, so the page is drawn again; the fake DOM then has no focus unless the renderer gives it
  const update = (m, change) => {
    m.doc.focused = null;
    const next = base(); run += 1; next.run = Object.assign({}, next.run, { id: 'r' + run });
    if (change) change(next);
    m.board.update(next);
  };
  const controls = { badge: '#commitsBtn', link: '#meta a.git-link', pr: '#meta a.chip.git-link', milestone: '#meta .ms-plan-link',
    foot: '#foot details.about summary' };
  out.kept = {};
  for (const [name, selector] of Object.entries(controls)) {
    const m = open();
    const before = q(m, selector);
    before.dispatchEvent(new Ev('focusin'));
    const seen = [];
    for (let i = 0; i < 2; i += 1) {   // the second redraw comes without another focusin: the fake DOM sends none for focus()
      const old = q(m, selector);
      update(m);
      seen.push({ rebuilt: q(m, selector) !== old, focused: m.doc.focused === q(m, selector) });
    }
    out.kept[name] = seen;
    m.board.destroy();
  }
  out.left = {};
  for (const [name, selector] of Object.entries(controls)) {
    const m = open();
    const el = q(m, selector);
    el.dispatchEvent(new Ev('focusin'));
    el.dispatchEvent(new Ev('focusout'));
    update(m);
    out.left[name] = m.doc.focused ? m.doc.focused.localName : null;
    m.board.destroy();
  }
  {
    const m = open();
    q(m, '#commitsBtn').dispatchEvent(new Ev('focusin'));
    update(m, (d) => { d.delivery.ahead = 0; d.delivery.commits = []; });
    const gone = { there: q(m, '#commitsBtn') !== null, focused: m.doc.focused ? m.doc.focused.localName : null };
    update(m);
    gone.back = q(m, '#commitsBtn') !== null;
    gone.after = m.doc.focused ? m.doc.focused.localName : null;
    out.gone = gone;
    m.board.destroy();
  }
}
out.violations = violations;
process.stdout.write(JSON.stringify(out));
"""


def status() -> dict:
    """A plan in progress with phases and a consent that waits."""
    fixtures = fixture_files()
    data = json.loads(json.dumps(fixtures["cp-ready"]))
    data["approvals"]["here"] = True
    steps = json.loads(json.dumps(fixtures["plan-in-progress"]))
    data["progress"] = steps["progress"]
    data["acts"] = steps["acts"]
    data["progress"]["percent"], data["progress"]["pendingPercent"] = 25, 10
    data["waiting"] = [{"what": "CP", "action": "Sprawdź wynik", "source": "checkpoint", "approve": "cp", "since": "12:00"}]
    if not any(a.get("kind") == "cp" for a in data["approvals"]["actions"]):
        raise AssertionError("fixture without a CP consent")
    for action in data["approvals"]["actions"]:
        if action["kind"] == "cp":
            action["state"] = "waiting"
            action.pop("given", None)
    data.setdefault("run", {})["startIso"] = data["generatedAt"]
    if len(data.get("plans") or []) < 3:
        data["plans"] = [{"path": data["plan"]["path"], "title": data["plan"]["title"], "status": "in_progress"},
                         {"path": "docs/plans/b.md", "title": "Plan: B", "status": "draft"}, {"path": "docs/plans/c.md", "title": "Plan: C", "status": "approved"}]
    return data


@SKIP
class ThePageWithoutItsDefects(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        data = status()
        cls.out = run_with(RENDERER, _HEAD + _TAIL, {"fixtures": {}, "now": ms(data["generatedAt"]), "status": data})

    def test_u1_the_list_of_steps_is_not_pushed_down_by_folds_that_start_open(self) -> None:
        self.assertEqual(self.out["violations"], [])
        stage = self.out["stage"]
        self.assertEqual((stage["real"], stage["button"]), (True, "false"), "the checklist of the implementation starts folded")
        self.assertFalse(stage["afterClick"], "what the user opened stays open")
        self.assertFalse(stage["withoutSteps"], "with no list of steps the checklist is the content and starts open")
        self.assertEqual(self.out["progress"], {"help": True, "open": False, "legendIn": True, "noteInNow": False, "noteInHelp": True})
        self.assertEqual(self.out["wait"], {"more": True, "open": False, "source": True, "effectOutside": True, "detailOutside": True, "button": True},
                         "the origin is folded; what the consent does, its version and its button stay in sight")

    def test_u2_the_menu_of_plans_works_with_the_keyboard(self) -> None:
        k = self.out["menu"]
        self.assertEqual(set(k["options"]), {"-1"})
        self.assertTrue(k["label"])
        first, last = k["paths"][0], k["paths"][-1]
        selected = k["opened"]["focused"]
        self.assertEqual((k["downPrevented"], k["opened"]["open"], k["opened"]["expanded"]), (True, True, "true"))
        self.assertIn(selected, k["paths"], "opening focuses an option")
        self.assertEqual(k["end"]["focused"], last)
        self.assertEqual(k["pastEnd"]["focused"], last)
        self.assertEqual(k["up"]["focused"], k["paths"][-2])
        self.assertEqual(k["home"]["focused"], first)
        self.assertEqual(k["down"]["focused"], k["paths"][1])
        self.assertEqual((k["afterUpdate"]["open"], k["afterUpdate"]["focused"]), (True, k["chosen"]), "an update gives the focus back to the same option")
        self.assertTrue(k["pageKeyIgnored"], "a key of the page does nothing inside the list")
        self.assertEqual(k["escape"], {"open": False, "expanded": "false", "focused": "planBtn"})
        self.assertEqual(k["enter"], {"open": False, "expanded": "false", "focused": "planBtn"})
        self.assertEqual(len(k["picked"]), 1)
        self.assertEqual((k["tabPrevented"], k["tab"]["open"], k["tab"]["focused"]), (False, False, "planBtn"), "Tab closes and the browser moves on")

    def test_u4_a_long_list_of_open_plans_has_a_limit_and_a_way_past_it(self) -> None:
        side = self.out["side"]
        self.assertEqual((side["rows"], side["shown"], side["moreHidden"], side["expanded"]), (20, 7, False, "false"),
                         "the first six and the current plan, which is the last of the list")
        self.assertEqual(side["more"], "Pokaż wszystkie (20)")
        self.assertTrue(side["currentShown"])
        self.assertEqual(side["narrow"], 1, "a narrow host shows the current plan alone")
        self.assertEqual(side["after"], {"shown": 20, "expanded": "true", "cls": "side-plans is-all"})
        self.assertEqual(side["back"], 7)
        self.assertNotIn("`", side["name"])
        self.assertTrue(side["code"])
        self.assertEqual(side["skip"], {"first": True, "name": "button", "text": "Przejdź do treści", "toMain": True, "tabindex": "-1", "navigated": 0})

    def test_with_no_or_one_open_plan_the_button_of_the_list_shows_nowhere(self) -> None:
        css = (ASSETS / "app.css").read_text(encoding="utf-8")
        for count, seen in enumerate(self.out["few"]):
            with self.subTest(open_plans=count):
                self.assertEqual((seen["rows"], seen["hidden"]), (count, True))
                self.assertEqual(display_of(css, seen["classes"], hidden=True), "none", "no rule of a narrow host beats `hidden`")
        self.assertEqual(display_of(css, ["side-more", "is-narrow-only"], hidden=False), "inline-block", "control: a narrow host shows it")

    def test_a_redraw_keeps_the_focus_in_the_header_facts_and_the_footer(self) -> None:
        for part in ("badge", "link", "pr", "milestone", "foot"):
            with self.subTest(part=part):
                self.assertEqual(self.out["kept"][part], [{"rebuilt": True, "focused": True}] * 2, "two redraws in a row")

    def test_a_redraw_does_not_take_the_focus_to_a_control_the_user_has_left(self) -> None:
        for part in ("badge", "link", "pr", "milestone", "foot"):
            with self.subTest(part=part):
                self.assertIsNone(self.out["left"][part])

    def test_a_control_that_is_gone_does_not_get_the_focus_when_it_comes_back(self) -> None:
        self.assertEqual(self.out["gone"], {"there": False, "focused": None, "back": True, "after": None})

    def test_every_item_of_attention_has_its_own_fold(self) -> None:
        waits = self.out["waits"]
        self.assertEqual((waits["count"], waits["ids"]), (3, 3))
        self.assertEqual(waits["opened"], [False, True, True], "also the item of silence, whose text counts minutes")
        self.assertEqual(waits["focus"], [False, True, False], "the focus comes back to the same item, not to the first")

    def test_the_plan_menu_rebuilt_under_the_focus_does_not_scroll(self) -> None:
        scroll = self.out["scroll"]
        self.assertTrue(scroll["byUser"])
        self.assertEqual(set(map(json.dumps, scroll["byUser"])), {"null"}, "control: the arrows still scroll to the option")
        self.assertEqual(scroll["rebuilt"], [{"preventScroll": True}])

    def test_the_details_button_closes_the_plan_menu_and_the_commits_panel(self) -> None:
        details = self.out["details"]
        self.assertEqual(details["menu"], {"before": True, "after": False, "meta": "meta is-open"})
        self.assertEqual(details["commits"], {"before": True, "after": False, "meta": "meta"})

    def test_escape_moves_the_focus_to_details_only_from_the_header_facts(self) -> None:
        self.assertEqual(self.out["escapeFrom"], {"outside": {"cls": "meta", "moved": False, "toButton": False},
                                                  "inside": {"cls": "meta", "moved": True, "toButton": True}})

    def test_u5_the_header_keeps_the_secondary_facts_behind_a_button(self) -> None:
        head = self.out["head"]
        self.assertGreaterEqual(head["secondary"], 3)
        self.assertEqual((head["cls"], head["expanded"], head["last"], head["elapsed"], head["ago"]), ("meta", "false", True, True, True))
        self.assertEqual(head["open"], {"cls": "meta is-open", "expanded": "true"})
        self.assertEqual(head["redrawn"], {"cls": "meta is-open", "expanded": "true", "focused": True})
        self.assertEqual(head["escape"], {"cls": "meta", "expanded": "false"})
        self.assertTrue(head["invalidAlwaysShown"], "a warning is never folded away")

    def test_u11_the_open_plans_and_the_phases_are_headings(self) -> None:
        headings = self.out["side"]["headings"]
        self.assertEqual(headings["group"], "h2")
        self.assertTrue(headings["phases"])
        self.assertEqual(set(headings["phases"]), {"2"})


def rules(css: str) -> dict[str, str]:
    """selector -> declarations of every simple rule (comments removed; a later rule of the same selector adds to it)."""
    out: dict[str, str] = {}
    for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S)):
        out[selector.strip()] = out.get(selector.strip(), "") + body
    return out


def display_of(css: str, classes: list[str], hidden: bool) -> str | None:
    """`display` of an element with these classes after the cascade of `app.css`, with every `@container` block taken as true (a narrow host).
    Only rules of one compound selector of classes and `[hidden]` / `:not([hidden])` are known; another rule about these classes fails."""
    found = []
    for order, (selectors, body) in enumerate(re.findall(r"([^{}]+)\{([^{}]*)\}", re.sub(r"/\*.*?\*/", "", css, flags=re.S))):
        value = re.search(r"(?<![\w-])display\s*:\s*([\w-]+)", body)
        if not value:
            continue
        for selector in (part.strip() for part in selectors.split(",")):
            names = re.findall(r"\.([\w-]+)", selector)
            if not names or not set(names) <= set(classes):
                continue
            if not re.fullmatch(r"(\.[\w-]+|\[hidden\]|:not\(\[hidden\]\))+", selector):
                raise AssertionError(f"a rule this reader does not understand: {selector}")
            negated = ":not([hidden])" in selector
            needed = "[hidden]" in selector.replace(":not([hidden])", "")
            if (negated and hidden) or (needed and not hidden):
                continue
            found.append((len(names) + negated + needed, order, value.group(1)))
    return max(found)[2] if found else None


class TheStylesWithoutTheDefects(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.rules = rules((ASSETS / "app.css").read_text(encoding="utf-8"))

    def declares(self, selector: str, declaration: str) -> None:
        self.assertIn(selector, self.rules)
        self.assertIn(declaration, self.rules[selector], selector)

    def test_u3_the_focus_of_a_folded_phase_stays_inside_the_clipping_card(self) -> None:
        self.declares(".phases.is-list .phase-head:focus-visible", "outline-offset: -2px")

    def test_u7_the_hidden_milestone_root_takes_no_room(self) -> None:
        self.declares(".ms-root[hidden]", "display: none")

    def test_u8_targets_are_at_least_24px_high(self) -> None:
        for selector in ("summary", ".chip.ahead-btn", ".side-more", ".meta-toggle"):
            self.declares(selector, "min-height: 24px")

    def test_u10_the_selected_entry_has_a_bar_besides_its_tint(self) -> None:
        for selector in ('.side-plan[aria-current="true"]', '.side .tabs [aria-selected="true"]', '.menu li[aria-selected="true"]',
                         '.doc-item[aria-current="true"]'):
            self.declares(selector, "box-shadow: inset 3px 0 0 var(--accent)")

    def test_u5_the_secondary_facts_are_hidden_until_asked_for(self) -> None:
        self.declares(".meta:not(.is-open) [data-more]", "display: none")


def luminance(colour: str) -> float:
    """Relative luminance of `#rgb` / `#rrggbb` (WCAG 2.x)."""
    digits = colour.lstrip("#")
    if len(digits) == 3:
        digits = "".join(c * 2 for c in digits)
    parts = [int(digits[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    red, green, blue = (p / 12.92 if p <= 0.04045 else ((p + 0.055) / 1.055) ** 2.4 for p in parts)
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first: str, second: str) -> float:
    high, low = sorted((luminance(first), luminance(second)), reverse=True)
    return (high + 0.05) / (low + 0.05)


class TheFieldsOfTheLoginPage(unittest.TestCase):
    """U9: the border is what shows where a field of the login page is (WCAG 1.4.11: 3:1 against what stands on both sides of it)."""

    def test_u9_the_border_of_a_field_has_contrast_in_both_themes(self) -> None:
        page = prototype_server._LOGIN_TEMPLATE
        themes = [dict(re.findall(r"--([\w-]+):\s*(#[0-9a-fA-F]+)", body)) for body in re.findall(r":root\{([^}]*)\}", page)]
        self.assertEqual(len(themes), 2, "the light and the dark theme")
        token = re.search(r"(?m)^input\{[^}]*border:1px solid var\(--([\w-]+)\)", page).group(1)
        for name, theme in zip(("light", "dark"), themes):
            for beside in ("surface", "bg"):   # the card around the field and the field itself
                with self.subTest(theme=name, beside=beside):
                    self.assertGreaterEqual(contrast(theme[token], theme[beside]), 3.0)
        self.assertAlmostEqual(contrast("#000000", "#ffffff"), 21.0, places=1, msg="control of the formula")


class TheTextsOfThePageNameWhatIsThere(unittest.TestCase):
    """U6: the page has no acts, banners or tiles any more, so no text of it sends the reader to one."""

    GONE = {"pl": r"\bakt(u|cie|em|y|ów|ach|ami)?\b|\bbaner|\bkaf(el|l)", "en": r"(?<![.\w])acts?\b|\bbanner|\btiles?\b"}   # `timing.acts` is the name of a field
    KEYS = ("srv.wait.", "srv.consent.", "ui.wait.")
    UNUSED = ("legend_act", "legend_stage")   # entries of the removed glossary: no part of the page asks for them

    def test_u6_catalogs(self) -> None:
        for lang, pattern in self.GONE.items():
            catalog = i18n.catalog_for_client(lang) if lang != "pl" else {}
            raw = json.loads((ROOT / "skillsync_workflow" / "data" / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
            for key, value in list(raw.items()) + list(catalog.items()):
                if key.startswith(self.KEYS):
                    with self.subTest(lang=lang, key=key):
                        self.assertNotRegex(json.dumps(value, ensure_ascii=False).lower(), pattern)

    def test_u6_descriptions(self) -> None:
        for lang, name in (("pl", "descriptions.json"), ("en", "descriptions.en.json")):
            for key, item in json.loads((SKILL / name).read_text(encoding="utf-8")).items():
                if key not in self.UNUSED:
                    with self.subTest(lang=lang, key=key):
                        self.assertNotRegex(f"{item.get('title', '')} {item.get('text', '')}".lower(), self.GONE[lang])


if __name__ == "__main__":
    unittest.main()
