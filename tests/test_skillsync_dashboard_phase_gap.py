"""180-G: the phases never touch the blocks around them, in every layout of the stylesheet. CORE-2700-DASH F3.5: the phases are one list under the
checklists of the stages (`#acts`), closed by the folded explanation of a phase; `.work` and the grid of cards are gone."""
import re
import unittest
from pathlib import Path

CSS = Path(__file__).resolve().parents[1] / 'library' / 'skills' / 'dashboard' / 'assets' / 'app.css'


def declarations(text):
    """[(selectors, {property: value})] of every innermost rule of a stylesheet (comments removed; a rule inside `@container` is listed too, with an
    index of its block so that the rules of one layout can be told from another)."""
    text = re.sub(r'/\*.*?\*/', '', text, flags=re.S)
    out, depth_stack, pos = [], [], 0
    blocks = []   # (start, end) of each @container block
    for match in re.finditer(r'@container[^{]*\{', text):
        depth, i = 1, match.end()
        while depth:
            depth += {'{': 1, '}': -1}.get(text[i], 0)
            i += 1
        blocks.append((match.start(), i))
    for match in re.finditer(r'([^{}@]+)\{([^{}]*)\}', text):
        layout = next((n for n, (a, b) in enumerate(blocks) if a < match.start() < b), None)
        props = {k.strip(): v.strip() for k, v in re.findall(r'([\w-]+)\s*:\s*([^;]+);?', match.group(2))}
        out.append(([s.strip() for s in match.group(1).split(',')], props, layout))
    return out


def spacing(text):
    """{layout: margin-bottom of `.acts`} of every layout that declares one (layout None = the base rules)."""
    found = {}
    for selectors, props, layout in declarations(text):
        if '.acts' in selectors:
            if 'margin-bottom' in props:
                found[layout] = props['margin-bottom']
            elif 'margin' in props:
                found[layout] = props['margin']
    return found


def spacing_problems(text):
    """The list of steps stands right under `#acts` (checked on the DOM by `test_skillsync_dashboard_steps`): the space above it is the bottom margin of
    `.acts`, which every layout that sets one must keep, and nothing may pull the list up. The explanation closing the list keeps off its frame."""
    found = spacing(text)
    problems = []
    if len(found) < 3:
        problems.append('the base layout and the two narrow layouts must set the margin of `.acts`: %r' % found)
    problems += ['layout %s: `.acts` margin %r' % (layout, value) for layout, value in found.items() if re.fullmatch(r'0(\w+|%)?', value)]
    rules = declarations(text)
    if any(set(selectors) & {'.phases', '.phases.is-list'} and props.get('margin-top', '').startswith('-') for selectors, props, _ in rules):
        problems.append('the list of steps is pulled up')
    if not any('.phases.is-list > details.about' in selectors and props.get('padding', '0') != '0' for selectors, props, _ in rules):
        problems.append('the explanation closing the list has no padding: it touches the frame of the list')
    return problems


class PhaseGridSpacing(unittest.TestCase):
    def test_the_list_of_steps_does_not_touch_its_neighbours_in_any_layout(self):
        self.assertEqual(spacing_problems(CSS.read_text(encoding='utf-8')), [])

    def test_mutation_without_the_margin_fails(self):
        text = CSS.read_text(encoding='utf-8')
        no_acts = re.sub(r'(\.acts \{[^}]*?)margin-bottom: [^;}]+;?', r'\1', text)
        self.assertNotEqual(no_acts, text)
        self.assertTrue(spacing_problems(no_acts))
        zero = text.replace('.acts { gap: .4rem; margin-bottom: .6rem; }', '.acts { gap: .4rem; margin-bottom: 0; }')
        self.assertNotEqual(zero, text)
        self.assertTrue(spacing_problems(zero), 'one narrow layout without the space is enough to fail')
        glued = text.replace('details.about { margin: 0; padding: .35rem .75rem; }', 'details.about { margin: 0; }')
        self.assertNotEqual(glued, text)
        self.assertTrue(spacing_problems(glued))


if __name__ == '__main__':
    unittest.main()
