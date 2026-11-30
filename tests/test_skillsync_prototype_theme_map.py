"""CORE-2100-THEME: `prototype.theme.map`, aliases of engine tokens to tokens of the application, their targets and cycles."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow import prototype  # noqa: E402
from tests.test_skillsync_prototype_theme_sources import DEFAULT_CSS, HEADER, PROTOTYPE, REQUIRED, ThemeFixture  # noqa: E402
from tmp_paths import descend  # noqa: E402

APP = ':root { --app-surface: #abc; --app-ink: #111; }\n'
ALIASES = ('\n:root {\n  --color-bg: var(--app-surface);\n}\n'
           '\n:root[data-theme="dark"] {\n  --color-bg: var(--app-surface);\n}\n'
           '\n@media (prefers-color-scheme: dark) {\n  :root:not([data-theme]) {\n    --color-bg: var(--app-surface);\n  }\n}\n')
MAP = {'--color-bg': '--app-surface'}


class MapFixture(ThemeFixture):
    def theme(self, mapping=MAP, app=APP, own=':root{}\n', **keys):
        self.use_theme(app=app, own=own, map=mapping, **keys)

    def sheet(self, text):
        target = descend(self.root, 'app/theme.css')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding='utf-8', newline='\n')

    def tokens(self, slug='demo'):
        return self.read(slug, 'tokens.css')

    def aliased(self, key='--color-bg', target='--app-surface'):
        return self.tokens().count(f'{key}: var({target});')


class AliasTests(MapFixture):
    def test_three_blocks_after_the_project_tokens(self):
        self.theme()
        report = self.init('demo')
        self.assertTrue(self.tokens().endswith(ALIASES), self.tokens())
        self.assertTrue(self.tokens().startswith(HEADER + DEFAULT_CSS))
        self.assertNotIn('warnings', report)
        self.assertEqual(self.proto('sync', '--check')['status'], 'PASS')
        self.assertEqual(self.files(), PROTOTYPE)

    def test_an_empty_map_changes_nothing(self):
        self.theme({})
        report = self.init('demo')
        self.assertNotIn('var(', self.tokens())
        self.assertNotIn('warnings', report)

    def test_a_target_may_come_from_every_source(self):
        for slug, options in (('default-theme', {'mapping': {'--color-bg': '--color-text'}}),
                              ('tokens-from', {'app': '@theme { --app-surface: 1; }\n'}),
                              ('theme-css', {'app': ':root{--other:1}\n', 'own': 'html { --app-surface: 1; }\n'}),
                              ('app-css', {'app': ':root{--other:1}\n', 'sheet': '@layer a { :root { --app-surface: 1; } }\n'})):
            with self.subTest(source=slug):
                sheet = options.pop('sheet', None)
                if sheet:
                    self.sheet(sheet)
                    options['app_css'] = 'app/theme.css'
                self.theme(**options)
                self.init(slug)
                target = options.get('mapping', MAP)['--color-bg']
                self.assertIn(f'--color-bg: var({target});', self.read(slug, 'tokens.css'))

    def test_no_alias_and_a_warning_for_a_target_without_a_light_value(self):
        for own in ('.hook { --app-gone: 1; }\n', '@theme { --app-gone: 1; }\n', '.dark { --app-gone: 1; }\n',
                    '@media (min-width: 1px) { :root { --app-gone: 1; } }\n'):
            with self.subTest(own=own):
                self.theme({'--color-bg': '--app-gone'}, own=own)
                report = self.proto('sync') if self.proto_dir().exists() else self.init('demo')
                self.assertNotIn('var(--app-gone)', self.tokens())
                self.assertTrue(any('--app-gone' in item and '--color-bg' in item for item in report['warnings']), report)

    def test_a_required_token_is_not_satisfied_by_an_empty_alias(self):
        (self.assets / 'theme' / 'required-tokens.txt').write_text(REQUIRED + '--zz\n', encoding='utf-8')
        self.theme({'--zz': '--app-gone'})
        self.init('demo')
        self.assertEqual(self.proto('sync', '--check', code=1)['missing'], ['--zz'])
        self.theme({'--zz': '--app-surface'})
        self.proto('sync')
        self.assertEqual(self.proto('sync', '--check')['status'], 'PASS')

    def test_a_chain_through_another_key_and_the_order_of_the_manifest(self):
        self.theme({'--color-bg': '--color-panel', '--color-panel': '--app-surface', '--color-x': '--color-y', '--color-y': '--app-gone'})
        report = self.init('demo')
        tokens = self.tokens()
        self.assertIn('--color-bg: var(--color-panel);\n  --color-panel: var(--app-surface);\n}', tokens)
        self.assertNotIn('--color-x: var', tokens)
        self.assertNotIn('--color-y: var', tokens)
        warnings = '\n'.join(report['warnings'])
        self.assertIn('--color-y', warnings)
        self.assertIn('--color-panel nie jest tokenem', warnings)
        self.assertNotIn('--color-bg nie jest tokenem', warnings)

    def test_the_warnings_in_english(self):
        self.theme({'--color-typo': '--app-gone'})
        self.manifest['language'] = 'en'
        self.save()
        warnings = '\n'.join(self.init('demo')['warnings'])
        self.assertIn('--color-typo is not a token of the prototype theme', warnings)
        self.assertIn('--app-gone has no light value', warnings)

    def test_migrate_adds_the_aliases(self):
        self.use_theme(app=APP, own=':root{}\n')
        self.init('demo')
        self.theme()
        self.assertEqual(self.proto('sync', '--check', code=1)['stale'], ['docs/prototypes/demo/tokens.css'])
        self.assertIn('docs/prototypes/demo/tokens.css', self.migrate()['tokens_files'])
        self.assertTrue(self.tokens().endswith(ALIASES))


class CycleTests(MapFixture):
    def blocked(self, **options):
        self.use_theme(app=APP, own=':root{}\n')
        self.proto('sync') if self.proto_dir().exists() else self.init('demo')
        sheet = options.pop('sheet', None)
        if sheet:
            self.sheet(sheet)
            options['app_css'] = 'app/theme.css'
            index = self.proto_dir() / 'index.html'
            index.write_text(index.read_text(encoding='utf-8').replace(
                '<link rel="stylesheet" href="theme.css">',
                '<link rel="stylesheet" href="theme.css">\n<link rel="stylesheet" href="app-theme.css">'), encoding='utf-8')
        self.theme(**options)
        before = {path.name: path.read_bytes() for path in self.proto_dir().iterdir() if path.is_file()}
        reasons = [self.proto('sync', code=2)['reason'], self.proto('sync', '--check', code=2)['reason'],
                   self.migrate(code=2)['reason'], self.init('other', code=2)['reason']]
        self.assertEqual({path.name: path.read_bytes() for path in self.proto_dir().iterdir()
                          if path.is_file() and not path.name.endswith('.lock')}, before)
        self.assertFalse(self.proto_dir('other').exists())
        for reason in reasons:
            self.assertIn('pętlę var()', reason)
        return reasons[0]

    def test_through_the_application_tokens(self):
        reason = self.blocked(app=':root { --app-surface: var(--color-bg); }\n')
        self.assertIn('--color-bg -> --app-surface -> --color-bg', reason)

    def test_through_theme_css_and_a_fallback(self):
        self.blocked(own='html { --app-surface: var(--app-other, var(--color-bg)); }\n')

    def test_through_app_css(self):
        self.blocked(sheet=':root { --app-surface: var(--color-bg); }\n')

    def test_only_in_the_dark_theme(self):
        for options in ({'app': APP + '.dark { --app-surface: var(--color-bg); }\n'},
                        {'own': '[data-theme="dark"] { --app-surface: var(--color-bg); }\n'},
                        {'own': 'html[data-theme="dark"] { --app-surface: var(--color-bg); }\n',
                         'dark_selectors': ['html[data-theme="dark"]']},
                        {'app': APP + '@media (prefers-color-scheme: dark) { :root { --app-surface: var(--color-bg); } }\n',
                         'dark_media': True}):
            with self.subTest(options=options):
                self.blocked(**options)

    def test_what_does_not_enter_the_graph(self):
        for name, own in (('unrecognized dark selector', 'html[data-theme="dark"] { --app-surface: var(--color-bg); }\n'),
                          ('media of a copied sheet', '@media (prefers-color-scheme: dark) { :root { --app-surface: var(--color-bg); } }\n'),
                          ('a class hook', '.hook { --app-surface: var(--color-bg); }\n'),
                          ('a comment', '/* :root { --app-surface: var(--color-bg); } */\n')):
            with self.subTest(name=name):
                self.theme(own=own)
                self.proto('sync') if self.proto_dir().exists() else self.init('demo')
                self.assertEqual(self.aliased(), 3)

    def test_a_cycle_without_an_alias_is_not_ours(self):
        self.theme(app=APP + ':root { --x: var(--y); --y: var(--x); }\n')
        self.init('demo')
        self.assertEqual(self.aliased(), 3)

    def test_an_alias_replaces_the_value_of_the_key_in_tokens_css(self):
        # `--color-bg` of the application used `--app-surface`; the alias replaces it in tokens.css, so this is no cycle
        self.theme(app=APP + ':root { --color-bg: var(--app-surface); }\n')
        self.init('demo')
        self.assertEqual(self.aliased(), 4)


class UnclosedThemeCssTests(MapFixture):
    def test_an_unclosed_block_is_read_as_a_browser_reads_it(self):
        self.theme({'--color-bg': '--app-x'}, own='.dark { --app-x: 1; }\n.open { color: red;\n')
        report = self.init('demo')
        self.assertEqual(self.aliased(target='--app-x'), 0)
        self.assertTrue(any('--app-x' in item for item in report['warnings']), report)
        self.theme({'--color-bg': '--app-x'}, own=':root { --app-x: 1;\n')
        self.proto('sync')
        self.assertEqual(self.aliased(target='--app-x'), 3)

    def test_a_cycle_in_an_unclosed_block_stops_the_command(self):
        self.theme(own=':root { --app-surface: var(--color-bg);\n')
        self.assertIn('pętlę var()', self.init('demo', code=2)['reason'])


class NonAsciiCycleTests(MapFixture):
    def test_a_cycle_through_a_name_outside_ascii(self):
        self.theme(app=':root { --app-surface: var(--tło); --tło: var(--color-bg); }\n')
        self.assertIn('--tło', self.init('demo', code=2)['reason'])


class ValidationTests(MapFixture):
    def errors(self, value):
        return prototype.validate_prototype({'theme': {'map': value}}, self.root)[0]

    def test_the_shape_and_cycles_inside_the_map(self):
        for value in (None, 'x', [], ['--a', '--b'], {'a': '--b'}, {'--a': 'b'}, {'--a': 'var(--b)'}, {'--a': 1}, {1: '--b'},
                      {'--a b': '--c'}, {'--a': '--a'}, {'--a': '--b', '--b': '--a'}, {'--a': '--b', '--b': '--c', '--c': '--a'}):
            with self.subTest(value=value):
                errors = self.errors(value)
                self.assertEqual(len(errors), 1, errors)
                self.assertTrue(errors[0].startswith('prototype.theme.map: '), errors)

    def test_good_maps(self):
        for value in ({}, {'--a': '--b'}, {'--a': '--b', '--b': '--c'}, {'--a_1': '--B-2'}):
            with self.subTest(value=value):
                self.assertEqual(prototype.validate_prototype({'theme': {'map': value}}, self.root), ([], []))

    def test_a_long_chain_does_not_recurse(self):
        chain = {f'--t{number}': f'--t{number + 1}' for number in range(3000)}
        self.assertEqual(self.errors(chain), [])
        self.assertEqual(len(self.errors({**chain, '--t3000': '--t0'})), 1)


if __name__ == '__main__':
    unittest.main()
