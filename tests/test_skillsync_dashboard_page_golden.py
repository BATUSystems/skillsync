"""CORE-2700-DASH F3.7: the recorded page of the status board („Kokpit” / „Cockpit”).

The current renderer draws a few statuses in the shadow DOM of the renderer test and the whole tree (tags, ids, classes, attributes, texts, widths set
through the CSSOM) is compared with the files of `tests/fixtures/dashboard-page-2.7.0/`. A change of the structure or of a visible text is therefore a
visible change of those files. `test_skillsync_dashboard_renderer_parity` guards that the data of a status is on the page; this one guards how.

After a change of the page that is meant: `python3 tests/test_skillsync_dashboard_page_golden.py --record`, then review the diff of the files.

Determinism: `now` is the `generatedAt` of the status, the locale formatting of dates is replaced in the harness by a fixed UTC form (no time zone and no ICU
of the machine), the files are UTF-8 with LF.
"""
from __future__ import annotations

import difflib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from skillsync_workflow import i18n  # noqa: E402
from tests.test_skillsync_dashboard_renderer import HARNESS, NODE, NODE_MAJOR, RENDERER, fixture_files, ms  # noqa: E402

GOLDEN = ROOT / "tests" / "fixtures" / "dashboard-page-2.7.0"
DESCRIPTIONS = {"pl": RENDERER.parents[1] / "descriptions.json", "en": RENDERER.parents[1] / "descriptions.en.json"}
RECORD = "python3 tests/test_skillsync_dashboard_page_golden.py --record"
SKIP = unittest.skipUnless(NODE_MAJOR >= 18, "set SKILLSYNC_TEST_NODE (or have node on PATH), node >= 18")

# name -> (fixture of tests/fixtures/dashboard, language, role of the session or None)
PAGES = {
    "plan-in-progress": ("plan-in-progress", "pl", None),
    "plan-in-progress-en": ("plan-in-progress", "en", None),
    "spec-act": ("spec-act", "pl", None),
    "questions": ("questions", "pl", None),
    "cp-ready-approver": ("cp-ready", "pl", "approver"),
}

_HEAD = HARNESS[:HARNESS.index("(async () => {\n  const out = { fixtures: {}")]
_TAIL = r"""
const two = (n) => String(n).padStart(2, '0');
const day = (d) => `${d.getUTCFullYear()}-${two(d.getUTCMonth() + 1)}-${two(d.getUTCDate())}`;
const clock = (d) => `${two(d.getUTCHours())}:${two(d.getUTCMinutes())}`;
Date.prototype.toLocaleString = function () { return `${day(this)} ${clock(this)}`; };
Date.prototype.toLocaleDateString = function () { return day(this); };
Date.prototype.toLocaleTimeString = function () { return clock(this); };
const lines = (node, depth, out) => {
  const pad = '  '.repeat(depth);
  if (node instanceof T) { out.push(pad + JSON.stringify(node.data)); return; }
  const classes = (node.getAttribute('class') || '').split(/\s+/).filter(Boolean).map((c) => '.' + c).join('');
  const id = node.hasAttribute('id') ? '#' + node.getAttribute('id') : '';
  const attrs = [...node.attrs.keys()].filter((k) => k !== 'id' && k !== 'class').sort().map((k) => ` ${k}=${JSON.stringify(node.attrs.get(k))}`).join('');
  const width = node.style.width ? ` {width: ${node.style.width}}` : '';
  out.push(pad + node.localName + id + classes + attrs + width);
  node.childNodes.forEach((c) => lines(c, depth + 1, out));
};
const pages = {};
for (const p of input.pages) {
  const deps = { sprite: false, prototypeUrl: (port, slug) => `http://127.0.0.1:${port}/${slug}/`, prototypeOrigin: (port) => `http://127.0.0.1:${port}`,
    scroll: { save: () => 0, restore: () => {}, reveal: () => {}, toTop: { subscribe: (cb) => { cb({ y: 0, viewport: 0 }); return () => {}; }, go: () => {} } } };
  const actions = {};
  if (p.session) {
    deps.session = () => p.session;
    Object.assign(actions, { login: () => {}, logout: () => Promise.resolve({ ok: false }), changePassword: () => Promise.resolve({ ok: true }) });
  }
  const m = mount(p.json, { now: p.now, deps, actions, theme: true, descriptions: p.descriptions });
  const out = [];
  lines(m.root, 0, out);
  pages[p.name] = out.join('\n') + '\n';
  m.board.destroy();
}
process.stdout.write(JSON.stringify({ pages, violations }));
"""


def inputs() -> list[dict]:
    fixtures = fixture_files()
    out = []
    for name, (fixture, lang, role) in PAGES.items():
        data = json.loads(json.dumps(fixtures[fixture]))
        session = None
        if lang == "en":
            data["lang"] = "en"
            data["texts"] = i18n.catalog_for_client("en")
        if role:
            data["approvals"]["here"] = True
            session = {"state": "user", "name": "Ola", "roles": [role], "approver": role == "approver", "mustChange": False, "loginAllowed": True,
                       "expired": False, "legacy": False, "tab": ""}
        out.append({"name": name, "json": data, "now": ms(data["generatedAt"]), "session": session,
                    "descriptions": json.loads(DESCRIPTIONS[lang].read_text(encoding="utf-8"))})
    return out


def draw(renderer: Path = RENDERER) -> dict[str, str]:
    """The text of every page of `PAGES` drawn by `renderer`."""
    with tempfile.TemporaryDirectory() as tmp:
        harness, data = Path(tmp) / "harness.cjs", Path(tmp) / "input.json"
        harness.write_text(_HEAD + _TAIL, encoding="utf-8")
        data.write_text(json.dumps({"pages": inputs()}), encoding="utf-8")
        proc = subprocess.run([NODE, str(harness), str(renderer), str(data)], capture_output=True, text=True, encoding="utf-8", timeout=120, cwd=tmp)
    if proc.returncode != 0 or not proc.stdout.strip():
        raise AssertionError(f"node rc={proc.returncode}: {proc.stderr[-2000:]}")
    out = json.loads(proc.stdout)
    if out["violations"]:
        raise AssertionError(f"forbidden DOM calls: {out['violations']}")
    return out["pages"]


def recorded(name: str) -> str:
    # bytes, not text mode: a CR in the file must show, not be translated away
    return (GOLDEN / f"{name}.txt").read_bytes().decode("utf-8")


def difference(name: str, page: str, limit: int = 60) -> str:
    """Empty when `page` equals the record, otherwise the first lines of the unified diff."""
    expected = recorded(name)
    if page == expected:
        return ""
    diff = difflib.unified_diff(expected.splitlines(), page.splitlines(), f"recorded/{name}", f"drawn/{name}", lineterm="", n=2)
    return "\n".join(list(diff)[:limit]) or f"{name}: only the line ends differ"


@SKIP
class ThePageIsTheRecordedOne(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.pages = draw()

    def test_every_page_equals_its_record(self):
        for name in PAGES:
            with self.subTest(name):
                diff = difference(name, self.pages[name])
                self.assertFalse(diff, f"the page changed; if that is meant: {RECORD}\n{diff}")

    def test_the_records_are_the_pages_of_this_test_and_nothing_else(self):
        self.assertEqual(sorted(path.name for path in GOLDEN.iterdir()), sorted(f"{name}.txt" for name in PAGES))

    def test_the_records_hold_a_whole_page_with_lf_only_and_no_path_of_this_machine(self):
        for name, (_, lang, role) in PAGES.items():
            with self.subTest(name):
                page = recorded(name)
                for part in ("header.top", "nav.side", "main.layout-main", "aside#layoutPanel", "footer#foot", "details.about"):
                    self.assertIn(part, page)
                self.assertIn('"Cockpit"' if lang == "en" else '"Kokpit"', page)
                self.assertEqual('"Ola"' in page, role is not None, "the account of the session is on the page of a logged-in user only")
                self.assertNotIn("\r", page)
                for path in (str(ROOT), ROOT.as_posix(), str(Path.home()), tempfile.gettempdir() + "/"):
                    self.assertNotIn(path, page)

    def test_a_second_drawing_gives_the_same_text(self):
        self.assertEqual(draw(), self.pages)

    def test_negative_control_a_planted_change_fails(self):
        source = RENDERER.read_text(encoding="utf-8")
        for label, old, new in (("a class", '"brand-name"', '"brand-title"'), ("a text", '"ui.brand.name": "Kokpit"', '"ui.brand.name": "Pulpit"')):
            with self.subTest(label), tempfile.TemporaryDirectory() as tmp:
                self.assertIn(old, source, "the planted change no longer finds its place in the renderer")
                changed = Path(tmp) / "dashboard-render.js"
                changed.write_text(source.replace(old, new), encoding="utf-8")
                diff = difference("plan-in-progress", draw(changed)["plan-in-progress"])
                self.assertIn(new.rsplit('"', 2)[1], diff)


def record() -> None:
    if NODE_MAJOR < 18:
        raise SystemExit("node >= 18 is required (SKILLSYNC_TEST_NODE or node on PATH)")
    GOLDEN.mkdir(parents=True, exist_ok=True)
    for name, page in draw().items():
        with open(GOLDEN / f"{name}.txt", "w", encoding="utf-8", newline="\n") as handle:
            handle.write(page)
        print(f"recorded {name}.txt ({page.count(chr(10))} lines)")


if __name__ == "__main__":
    if sys.argv[1:] == ["--record"]:
        record()
    else:
        unittest.main()
