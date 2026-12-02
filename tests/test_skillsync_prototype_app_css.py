"""CORE-2100-THEME: `prototype.theme.app_css`, the application stylesheet copied to `app-theme.css` after `theme.css`."""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow import prototype  # noqa: E402
from skillsync_workflow import prototype_server as ps  # noqa: E402
from tests.test_skillsync_prototype_theme_sources import HEADER, LINKS, PROTOTYPE, REQUIRED, ThemeFixture  # noqa: E402
from tests.test_skillsync_prototype_cli import SPRITE_HEAD  # noqa: E402
from tests.test_skillsync_prototype_demo import DemoCase  # noqa: E402
from tests.test_skillsync_prototype_server import write  # noqa: E402
from layers_helpers import needs_os_symlinks  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

APP = b':root { --app-surface: #abc; }\r\n.card { color: var(--app-surface); }\r\n'
TOKENS = ':root { --color-bg: #fafafa; }\n'   # `tokens_from` without warnings of its own
LINK = '<link rel="stylesheet" href="app-theme.css">'
GENERATED = HEADER.encode('utf-8') + APP


def links(html):
    return [part.split('"')[0] for part in html.split('<link rel="stylesheet" href="')[1:]]


class AppFixture(ThemeFixture):
    def use_app(self, data=APP, **keys):
        target = descend(self.root, 'app/theme.css')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self.use_theme(app=TOKENS, app_css='app/theme.css', **keys)
        return target

    def file(self, name, slug='demo'):
        return child(self.proto_dir(slug), name)

    def snapshot(self, slug='demo'):
        return {path.name: path.read_bytes() for path in self.proto_dir(slug).iterdir() if path.is_file() and not path.name.endswith('.lock')}

    def without_key(self):
        self.use_theme(app=TOKENS)


class InitTests(AppFixture):
    def test_writes_the_file_and_the_link_right_after_theme_css(self):
        self.use_app()
        report = self.init('demo')
        self.assertEqual(self.file('app-theme.css').read_bytes(), GENERATED)
        self.assertIn('docs/prototypes/demo/app-theme.css', report['files'])
        self.assertEqual(self.files(), sorted(PROTOTYPE + ['app-theme.css']))
        index = self.read('demo', 'index.html')
        self.assertEqual(links(index), LINKS[:2] + ['app-theme.css'] + LINKS[2:])
        self.assertIn('href="theme.css">\n' + LINK + '\n', index)

    def test_a_bom_is_dropped_and_the_other_bytes_stay(self):
        self.use_app(b'\xef\xbb\xbf' + APP)
        self.init('demo')
        self.assertEqual(self.file('app-theme.css').read_bytes(), GENERATED)

    def test_without_the_theme_link_in_the_template_nothing_is_created(self):
        self.use_app()
        template = self.assets / 'repo' / 'index.html'
        template.write_text(template.read_text(encoding='utf-8').replace('<link rel="stylesheet" href="theme.css">', ''), encoding='utf-8')
        report = self.init('demo', code=2)
        self.assertIn('theme.css', report['reason'])
        self.assertFalse(self.proto_dir().exists())
        self.assert_no_staging()

    def test_a_source_that_is_not_utf8_or_not_parsable_writes_nothing(self):
        for data, key in ((b'\xff\xfe:root{}', 'UTF-8'), (b':root { --a: 1;', 'app/theme.css')):
            with self.subTest(data=data):
                self.use_app(data)
                self.assertIn(key, self.init('demo', code=2)['reason'])
                self.assertFalse(self.proto_dir().exists())

    def test_a_missing_file_or_a_path_outside_the_repository_is_an_error_of_the_key(self):
        for value in ('app/none.css', '../outside.css', 'app', 3, ''):
            with self.subTest(value=value):
                errors = prototype.validate_prototype({'theme': {'app_css': value}}, self.root)[0]
                self.assertEqual(len(errors), 1, errors)
                self.assertTrue(errors[0].startswith('prototype.theme.app_css'), errors)

    def test_warnings_for_import_url_and_an_unguarded_dark_media(self):
        data = (b'@import "x.css";\n.a { background: url(img/a.png); }\n.b { background: url("data:image/png;base64,AA"); }\n'
                b'@media (prefers-color-scheme: dark) { html { --a: 1; } :root:not([data-theme]) { --b: 2; } .x { --c: 3; } }\n')
        self.use_app(data)
        warnings = '\n'.join(self.init('demo')['warnings'])
        self.assertIn('@import', warnings)
        self.assertIn('url()', warnings)
        self.assertEqual(warnings.count('prefers-color-scheme'), 1, warnings)
        self.assertIn('app/theme.css: html in @media', warnings)

    def test_no_warning_for_absolute_urls_and_guarded_rules(self):
        data = (b'/* @import "x"; url(a.png) */\n.a { background: url(https://example.org/a.png); mask: url(#m); }\n'
                b'@media (prefers-color-scheme: dark) { :root:not([data-theme="light"]) { --b: 2; } html { color: red; } }\n')
        self.use_app(data)
        self.assertNotIn('warnings', self.init('demo'))


class UnguardedMediaTests(AppFixture):
    def test_which_selectors_of_the_page_root_are_reported(self):
        for selector, reported in ((':root', True), ('html', True), (':root:not([data-theme="dark"])', True),
                                   (':root:not([data-theme])', False), ('html:not([data-theme="light"])', False),
                                   (":root:not( [data-theme='light'] )", False), ('.card', False), ('html .card', False)):
            with self.subTest(selector=selector):
                css = f'@media (prefers-color-scheme: dark) {{ {selector} {{ --a: 1; }} }}'
                found = prototype._unguarded_dark_media(prototype.parse_css_blocks(css, 'a.css'))
                self.assertEqual(bool(found), reported, found)
                nested = f'{selector} {{ color: red; @media (prefers-color-scheme: dark) {{ --a: 1; }} }}'
                found = prototype._unguarded_dark_media(prototype.parse_css_blocks(nested, 'a.css'))
                self.assertEqual(bool(found), reported, found)


class CompiledStylesheetTests(AppFixture):
    ESCAPED = rb""".a\:content-\[\'\'\]:after{content:var(--tw-content)}.b\{x\}{color:red}.c\"{color:red}.w-1\/\*{x:1}"""

    def test_a_minified_sheet_with_escapes_in_a_layer_is_accepted_and_copied_byte_for_byte(self):
        data = b'@layer utilities{' + self.ESCAPED + b'}\n'
        self.use_app(data)
        self.init('demo')
        self.assertEqual(self.file('app-theme.css').read_bytes(), HEADER.encode('utf-8') + data)

    def test_tokens_and_warnings_after_an_escaped_selector_are_still_seen(self):
        (self.assets / 'theme' / 'required-tokens.txt').write_text(REQUIRED + '--zz\n', encoding='utf-8')
        self.use_app(self.ESCAPED + b':root{--zz:1}@media (prefers-color-scheme: dark){html{--a:1}}\n')
        report = self.init('demo')
        self.assertEqual(self.proto('sync', '--check')['status'], 'PASS')
        self.assertEqual(sum('prefers-color-scheme' in item and 'app/theme.css: html' in item for item in report['warnings']), 1)

    def test_a_token_inside_media_after_an_escaped_brace_does_not_leave_the_media(self):
        css = '@media (min-width:1px){.a\\{{x:1}:root{--zz:1}}'
        self.assertEqual(prototype.root_tokens(css), {})
        self.assertEqual(prototype.root_tokens(css + ':root{--yy:2}'), {'--yy': '2'})

    def test_strings_comments_and_escapes_do_not_hide_a_later_token(self):
        for css in (r'/* a \*/ :root{--zz:1}',
                    r'.a{content:"/*"}@layer u{.b\'c{x:1}}/* end */:root{--zz:1}',
                    r'.a{content:"/*"}.b\'c{x:1}:root{--zz:1}/* end */',
                    '.a{content:"x\\\r\n{"}:root{--zz:1}',
                    '.a{content:"x\\\n{"}:root{--zz:1}',
                    r'.a{content:"\"{"}:root{--zz:1}',
                    r'.a\[,:root{--zz:1}',
                    '.a{background:url(data:image/*;base64,AAAA)}:root{--zz:1}',
                    '@import url(https://x.test/a/*);:root{--zz:1}/* c */',
                    '.a{mask:URL( a/*.svg )}:root{--zz:1}/* c */',
                    '.a{content:"broken\n}:root{--zz:1}'):
            with self.subTest(css=css):
                self.assertEqual(prototype.root_tokens(css), {'--zz': '1'})

    def test_an_escaped_comma_does_not_make_a_selector_of_the_page_root(self):
        self.assertEqual(prototype.root_tokens(r'.a\,html{--zz:1}'), {})

    def test_strings_keep_their_text_for_selectors_and_urls(self):
        self.assertEqual(prototype.readable_css('[data-theme="light"] url("a/*b*/.png") /* c */'),
                         '[data-theme="light"] url("a/*b*/.png") ')
        self.assertEqual(prototype.root_tokens(':root{--a:"\\41 "}@layer x{html{--b:2}}'), {'--a': '"_1 "', '--b': '2'})


class SyncTests(AppFixture):
    def test_a_changed_source_is_stale_and_then_written_byte_for_byte(self):
        source = self.use_app()
        self.init('demo')
        self.assertEqual(self.proto('sync', '--check')['status'], 'PASS')
        source.write_bytes(APP + b'.x{}\r\n')
        report = self.proto('sync', '--check', code=1)
        self.assertEqual(report['stale'], ['docs/prototypes/demo/app-theme.css'])
        self.assertNotIn('unlinked', report)
        self.assertEqual(self.proto('sync')['files'], ['docs/prototypes/demo/app-theme.css'])
        self.assertEqual(self.file('app-theme.css').read_bytes(), GENERATED + b'.x{}\r\n')

    def test_without_the_link_no_theme_file_of_that_prototype_is_written(self):
        self.without_key()
        self.init('demo')
        self.init('linked')
        self.use_app()
        self.migrate_slug('linked')
        before = self.snapshot()
        self.source('docs/own.css', '.changed{}\n')
        report = self.proto('sync')
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(report['synced'], ['linked'])
        self.assertEqual(report['files'], ['docs/prototypes/linked/theme.css'])
        self.assertTrue(any('migrate' in item and item.startswith('demo:') for item in report['warnings']), report)
        self.assertNotIn('unlinked', report)
        check = self.proto('sync', '--check', code=1)
        self.assertEqual(check['unlinked'], ['demo'])
        self.assertIn('docs/prototypes/demo/app-theme.css', check['stale'])
        self.assertEqual(self.snapshot(), before)

    def migrate_slug(self, slug):
        return self.proto('migrate', slug, '--assets', str(self.assets))

    def test_check_fails_for_an_unlinked_prototype_with_current_files(self):
        self.use_app()
        self.init('demo')
        index = self.file('index.html')
        index.write_text(index.read_text(encoding='utf-8').replace(LINK, ''), encoding='utf-8')
        report = self.proto('sync', '--check', code=1)
        self.assertEqual((report['stale'], report['unlinked']), ([], ['demo']))

    def test_a_project_file_is_not_overwritten(self):
        self.use_app()
        self.init('demo')
        for data in (b'.mine{}\n', b'', b' ' + GENERATED):
            with self.subTest(data=data[:10]):
                self.file('app-theme.css').write_bytes(data)
                self.source('docs/own.css', '.changed{}\n')
                before = self.snapshot()
                for args in ((), ('--check',)):
                    report = self.proto('sync', *args, code=2)
                    self.assertEqual([item['slug'] for item in report['failed']], ['demo'])
                self.assertEqual(self.snapshot(), before)

    def test_a_crlf_header_is_still_a_generated_file(self):
        self.use_app()
        self.init('demo')
        self.file('app-theme.css').write_bytes(HEADER.rstrip('\n').encode('utf-8') + b'\r\nold\r\n')
        self.assertEqual(self.proto('sync')['files'], ['docs/prototypes/demo/app-theme.css'])
        self.assertEqual(self.file('app-theme.css').read_bytes(), GENERATED)

    def test_a_directory_is_refused(self):
        self.use_app()
        self.init('demo')
        self.file('app-theme.css').unlink()
        self.file('app-theme.css').mkdir()
        self.source('docs/own.css', '.changed{}\n')
        before = self.snapshot()
        self.proto('sync', code=2)
        self.assertEqual(self.snapshot(), before)

    @needs_os_symlinks
    def test_a_symbolic_link_is_refused_and_its_target_stays(self):
        self.use_app()
        self.init('demo')
        victim = descend(self.outside, 'victim.css')
        victim.write_bytes(GENERATED + b'victim')
        self.file('app-theme.css').unlink()
        os.symlink(victim, self.file('app-theme.css'))
        self.source('docs/own.css', '.changed{}\n')
        before = self.snapshot()
        self.proto('sync', code=2)
        self.migrate(code=2)
        self.assertEqual(self.snapshot(), before)
        self.assertEqual(victim.read_bytes(), GENERATED + b'victim')

    def test_a_broken_source_writes_nothing(self):
        source = self.use_app()
        self.init('demo')
        before = self.snapshot()
        self.source('docs/own.css', '.changed{}\n')
        source.write_bytes(b':root { --a: 1;')
        self.proto('sync', code=2)
        self.migrate(code=2)
        self.assertEqual(self.snapshot(), before)


class OnlyTheAppLinkTests(AppFixture):
    def test_init_refuses_a_template_without_the_theme_link_even_with_the_app_link(self):
        self.use_app()
        template = self.assets / 'repo' / 'index.html'
        text = template.read_text(encoding='utf-8')
        self.assertIn('href="theme.css"', text)
        template.write_text(text.replace('href="theme.css"', 'href="app-theme.css"'), encoding='utf-8')
        self.assertIn('theme.css', self.init('demo', code=2)['reason'])
        self.assertFalse(self.proto_dir().exists())

    def test_sync_treats_such_a_page_as_linked(self):
        source = self.use_app()
        self.init('demo')
        index = self.file('index.html')
        index.write_text(index.read_text(encoding='utf-8').replace('<link rel="stylesheet" href="theme.css">', ''), encoding='utf-8')
        source.write_bytes(APP + b'.x{}\n')
        self.assertEqual(self.proto('sync')['files'], ['docs/prototypes/demo/app-theme.css'])
        self.assertNotIn('unlinked', self.proto('sync', '--check'))


class MigrateTests(AppFixture):
    def test_adds_the_file_and_the_link_once(self):
        self.init('demo')
        self.use_app()
        before = self.snapshot()
        dry = self.migrate('--dry-run')
        self.assertEqual(self.snapshot(), before)
        report = self.migrate()
        for item in (dry, report):
            self.assertIn('link_app_css', [step['action'] for step in item['steps']])
            self.assertIn('docs/prototypes/demo/app-theme.css', item['tokens_files'])
        self.assertEqual(self.file('app-theme.css').read_bytes(), GENERATED)
        index = self.read('demo', 'index.html')
        self.assertEqual(links(index), LINKS[:2] + ['app-theme.css'] + LINKS[2:])
        after = self.snapshot()
        again = self.migrate()
        self.assertEqual(self.snapshot(), after)
        self.assertEqual((again['result'], again['tokens_files']), ('already_migrated', []))

    def test_refuses_before_any_write(self):
        self.init('demo')
        self.use_app()
        index = self.file('index.html')
        original = index.read_text(encoding='utf-8')
        engine = self.assets / 'repo' / 'screens.css'
        engine.write_text('.new-engine{}\n', encoding='utf-8')
        for name, change in (('no theme link', lambda: index.write_text(original.replace('href="theme.css"', 'href="other.css"'),
                                                                        encoding='utf-8')),
                             ('only the app link', lambda: index.write_text(original.replace('href="theme.css"', 'href="app-theme.css"'),
                                                                            encoding='utf-8')),
                             ('project file', lambda: self.file('app-theme.css').write_bytes(b'.mine{}'))):
            with self.subTest(name=name):
                index.write_text(original, encoding='utf-8')
                change()
                before = self.snapshot()
                for args in ((), ('--dry-run',)):
                    self.assertIn('nothing was written', self.migrate(*args, code=2)['reason'])
                self.assertEqual(self.snapshot(), before)

    def test_the_language_of_the_project(self):
        self.init('demo')
        self.use_app()
        self.manifest['language'] = 'en'
        self.save()
        self.file('app-theme.css').write_bytes(b'.mine{}')
        self.assertIn('nothing was written', self.migrate(code=2)['reason'])


class AddLinkTests(unittest.TestCase):
    def test_forms_of_the_head(self):
        add = prototype.add_app_css_link
        head = '<head>\r\n    <link rel="stylesheet" href="./theme.css?v=1">\r\n  </head>'
        self.assertEqual(add(head), ('<head>\r\n    <link rel="stylesheet" href="./theme.css?v=1">\r\n    ' + LINK + '\r\n  </head>', 'added'))
        inline = '<head><title>t</title><link rel="stylesheet" href="theme.css"></head>'
        self.assertEqual(add(inline), (inline.replace('</head>', LINK + '</head>'), 'added'))
        self.assertEqual(add(add(inline)[0])[1], 'present')
        for text, status in (('<p></p>', 'no_head'), ('<head></head>', 'no_theme_link'),
                             ('<head><!-- <link rel="stylesheet" href="theme.css"> --></head>', 'no_theme_link'),
                             ('<head><link rel="preload" href="theme.css"></head>', 'no_theme_link'),
                             ('<head></head><body><link rel="stylesheet" href="theme.css"></body>', 'no_theme_link')):
            with self.subTest(text=text):
                self.assertEqual(add(text), (text, status))
        commented = '<head><link rel="stylesheet" href="theme.css"><!-- ' + LINK + ' --></head>'
        self.assertEqual(add(commented)[1], 'added')
        alone = '<head>' + LINK + '</head>'
        self.assertEqual(add(alone), (alone, 'present_without_theme'))
        for noise in ('<!-- </head> -->', '<!-- <head></head> -->'):
            with self.subTest(noise=noise):
                text = '<head>' + noise + '<link rel="stylesheet" href="theme.css"></head>'
                if noise.startswith('<!-- <head>'):
                    text = noise + text
                self.assertEqual(add(text), (text.replace('href="theme.css">', 'href="theme.css">' + LINK), 'added'))


class RequiredTokenTests(AppFixture):
    def test_only_a_rule_of_the_page_root_defines_a_token(self):
        for css, found in ((':root { --zz: 1; }', True), ('html { --zz: 1; }', True), ('@layer base { :root { --zz: 1; } }', True),
                           (':root, .dark { --zz: 1; }', True), ('.hook { --zz: 1; }', False), ('@theme { --zz: 1; }', False),
                           ('.dark { --zz: 1; }', False), ('html[data-theme="dark"] { --zz: 1; }', False), ('body { --zz: 1; }', False),
                           ('@media (min-width: 1px) { :root { --zz: 1; } }', False), ('@supports (color: red) { :root { --zz: 1; } }', False),
                           (':root .card { --zz: 1; }', False)):
            with self.subTest(css=css):
                self.assertEqual(prototype.missing_required_tokens(['--zz'], ':root{}', '', frozenset(), css),
                                 [] if found else ['--zz'])

    def test_sync_check_counts_the_application_stylesheet(self):
        (self.assets / 'theme' / 'required-tokens.txt').write_text(REQUIRED + '--zz\n', encoding='utf-8')
        source = self.use_app(b':root { --zz: 1; }\n')
        self.init('demo')
        self.assertEqual(self.proto('sync', '--check')['status'], 'PASS')
        source.write_bytes(b'@theme { --zz: 1; }\n')
        self.proto('sync')
        self.assertEqual(self.proto('sync', '--check', code=1)['missing'], ['--zz'])


THEMED_HEAD = SPRITE_HEAD.replace('</head>', '<link rel="stylesheet" href="theme.css">\n</head>')


class AcceptanceTests(AppFixture):
    def test_migrate_counts_the_lost_acceptances_the_same_with_and_without_dry_run(self):
        directory = self.prepare(head=THEMED_HEAD)
        self.migrate()
        self.assertEqual(self.proto('list')['prototypes'][0]['acceptance']['stale'], 0, 'control: accepted before the key')
        self.use_app()
        dry = self.migrate('--dry-run')
        report = self.migrate()
        self.assertEqual(dry['acceptance'], {'lost': 2, 'screens': ['s1', 's2']})
        self.assertEqual(report['acceptance'], dry['acceptance'])
        self.assertEqual(self.proto('list')['prototypes'][0]['acceptance']['stale'], 2)
        self.assertTrue((directory / 'app-theme.css').is_file())

    def test_a_changed_application_stylesheet_alone_makes_them_stale(self):
        source = self.use_app()
        directory = self.prepare(head=THEMED_HEAD.replace('</head>', LINK + '\n</head>'))
        self.assertEqual(self.proto('list')['prototypes'][0]['acceptance']['stale'], 0)
        before = ps.screen_hashes(str(directory))['screens']
        source.write_bytes(APP + b'.x{}\n')
        report = self.migrate('--dry-run')
        self.assertEqual(report['acceptance']['lost'], 2, report)
        self.assertEqual(ps.screen_hashes(str(directory))['screens'], before)


class IterationTests(AppFixture):
    def test_an_iteration_holds_the_file_and_a_restore_keeps_the_current_look(self):
        self.use_app()
        self.init('demo')
        self.proto('iterate', 'demo')
        frozen = self.proto_dir() / 'iterations' / '1'
        self.assertEqual((frozen / 'app-theme.css').read_bytes(), GENERATED)
        self.assertIn(LINK, (frozen / 'index.html').read_text(encoding='utf-8'))

    def test_restore_from_an_iteration_without_the_file(self):
        self.init('demo')
        self.proto('iterate', 'demo')
        self.assertFalse((self.proto_dir() / 'iterations' / '1' / 'app-theme.css').exists(), 'control: an old iteration')
        self.use_app()
        self.migrate()
        index = self.file('index.html')
        text = index.read_text(encoding='utf-8')
        self.assertEqual(text.count('Ekran B'), 1)
        index.write_text(text.replace('Ekran B', 'Ekran B zmieniony'), encoding='utf-8')
        users = ps.UsersFile(str(self.root / '.skillsync' / 'prototype' / 'users.json'), iterations=1000)
        ps.add_user(users, 'ala@example.pl', role='acceptor', password='correct-horse-battery')
        self.proto('restore', 'demo', '--screen', 's2', '--from', '1', '--reason', 'wróć', '--who', 'ala@example.pl')
        restored = index.read_text(encoding='utf-8')
        self.assertNotIn('zmieniony', restored)
        self.assertIn(LINK, restored)
        self.assertEqual(self.file('app-theme.css').read_bytes(), GENERATED)


class ShowTests(DemoCase):
    def test_the_guest_gets_the_application_stylesheet_and_no_other_new_file(self):
        write(os.path.join(self.demo, 'app-theme.css'), ':root{}')
        write(os.path.join(self.demo, 'app-other.css'), ':root{}')
        write(os.path.join(self.demo, 'iterations', '1', 'app-theme.css'), ':root{}')
        self.assertEqual(self.guest.get('/demo/app-theme.css').status, 200)
        for path in ('/demo/app-other.css', '/demo/iterations/1/app-theme.css'):
            with self.subTest(path=path):
                self.assertEqual(self.guest.get(path).status, 404)


if __name__ == '__main__':
    unittest.main()
