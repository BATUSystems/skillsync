"""CORE-2100-THEME, step F2.3: independent tests of `prototype.theme.app_css` against the acceptance criteria K1 (foreign file without the
key), K3, K6-K10 of the spec (section D4): several prototypes at once, `sync <slug>`, the v1 migration, side effects of refusals and of
`--dry-run`, line endings, file modes, `dark_theme: false`, iterations, the key removed afterwards and mixed failures."""
import os
import shutil
import stat
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skillsync_workflow import prototype_server as ps  # noqa: E402
from tests.test_skillsync_prototype_theme_sources import HEADER, REQUIRED, ThemeFixture  # noqa: E402
from tests.test_skillsync_prototype_cli import SPRITE_HEAD, V1  # noqa: E402
from tests.test_skillsync_prototype_demo import DemoCase  # noqa: E402
from tests.test_skillsync_prototype_server import Client, write  # noqa: E402
from layers_helpers import needs_os_symlinks  # noqa: E402
from tmp_paths import child, descend  # noqa: E402

APP = b':root { --app-surface: #abc; }\n.card { color: var(--app-surface); }\n'
TOKENS = ':root { --color-bg: #fafafa; }\n'
HEAD_BYTES = HEADER.encode('utf-8')
LINK = '<link rel="stylesheet" href="app-theme.css">'
THEME_LINK = '<link rel="stylesheet" href="theme.css">'
THEMED_HEAD = SPRITE_HEAD.replace('</head>', THEME_LINK + '\n</head>')
FOREIGN = b'.mine { color: red; }\n'
POSIX_USER = unittest.skipUnless(os.name == 'posix' and os.geteuid() != 0, 'POSIX file modes, not as root')


def sheets(html):
    return [part.split('"')[0] for part in html.split('<link rel="stylesheet" href="')[1:]]


def whole_tree(top):
    """Every entry below `top` with its type, mode, modification time and content: any write, creation or removal shows."""
    found = {}
    for current, dirs, files in os.walk(str(top)):
        for name in dirs + files:
            path = os.path.join(current, name)
            info = os.lstat(path)
            content = None
            if stat.S_ISLNK(info.st_mode):
                content = os.readlink(path)
            elif stat.S_ISREG(info.st_mode) and info.st_mode & 0o400:
                with open(path, 'rb') as handle:
                    content = handle.read()
            stamp = None if stat.S_ISDIR(info.st_mode) else info.st_mtime_ns
            found[os.path.relpath(path, str(top))] = (stat.S_IFMT(info.st_mode), stat.S_IMODE(info.st_mode), stamp, content)
    return found


class Fixture(ThemeFixture):
    def source_bytes(self, data=APP):
        target = descend(self.root, 'app/theme.css')
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def disable(self, **keys):
        """The theme of the project without `app_css`."""
        self.use_theme(app=TOKENS, **keys)

    def enable(self, data=APP, **keys):
        target = self.source_bytes(data)
        self.disable(app_css='app/theme.css', **keys)
        return target

    def file(self, name, slug='demo'):
        return child(self.proto_dir(slug), name)

    def run_for(self, slug, action, *args, code=0):
        extra = ['--assets', str(self.assets)] if action == 'migrate' else []
        return self.proto(action, slug, *extra, *args, code=code)

    def tree(self):
        return whole_tree(self.root / 'docs')

    def index_bytes(self, slug='demo'):
        return self.file('index.html', slug).read_bytes()

    def drop_link(self, slug='demo', name='app-theme.css'):
        path = self.file('index.html', slug)
        data = path.read_bytes()
        changed = data.replace(('<link rel="stylesheet" href="%s">' % name).encode('utf-8'), b'')
        self.assertNotEqual(changed, data, 'control: the link was there')
        path.write_bytes(changed)


# ── K6/K8: several prototypes, `sync <slug>`, mixed failures ─────────────────

class SeveralPrototypesTests(Fixture):
    def make(self):
        """`unlinked` and `foreign` and `broken` exist without the link or are damaged, `linked` is complete."""
        self.disable()
        for slug in ('broken', 'foreign', 'linked', 'unlinked'):
            self.init(slug)
        source = self.enable()
        self.run_for('foreign', 'migrate')
        self.run_for('linked', 'migrate')
        self.file('app-theme.css', 'foreign').write_bytes(FOREIGN)
        self.file('index.html', 'broken').unlink()
        self.file('index.html', 'broken').mkdir()
        source.write_bytes(APP + b'.new{}\n')
        self.source('docs/own.css', '.changed{}\n')
        return source

    def only(self, tree, slug):
        prefix = os.path.join('prototypes', slug) + os.sep
        return {name: value for name, value in tree.items() if name.startswith(prefix)}

    def test_sync_writes_only_the_complete_prototype_and_names_the_failed_ones(self):
        self.make()
        before = self.tree()
        report = self.proto('sync', code=2)
        after = self.tree()
        self.assertEqual(sorted(item['slug'] for item in report['failed']), ['broken', 'foreign'])
        self.assertEqual(report['synced'], ['linked'])
        self.assertEqual(sorted(report['files']),
                         ['docs/prototypes/linked/app-theme.css', 'docs/prototypes/linked/theme.css'])
        for slug in ('broken', 'foreign', 'unlinked'):
            with self.subTest(slug=slug):
                self.assertEqual(self.only(after, slug), self.only(before, slug))
        self.assertEqual(self.file('app-theme.css', 'linked').read_bytes(), HEAD_BYTES + APP + b'.new{}\n')
        self.assertTrue(any(item.startswith('unlinked:') and 'prototype migrate' in item for item in report['warnings']), report)

    def test_check_reports_stale_unlinked_and_failed_together_and_writes_nothing(self):
        self.make()
        before = self.tree()
        report = self.proto('sync', '--check', code=2)
        self.assertEqual(self.tree(), before)
        self.assertEqual(report['unlinked'], ['unlinked'])
        self.assertEqual(sorted(item['slug'] for item in report['failed']), ['broken', 'foreign'])
        self.assertEqual(sorted(report['checked']), ['linked', 'unlinked'])
        self.assertIn('docs/prototypes/linked/app-theme.css', report['stale'])
        self.assertIn('docs/prototypes/unlinked/app-theme.css', report['stale'])
        self.assertFalse([item for item in report['stale'] if '/foreign/' in item or '/broken/' in item], report)

    def test_sync_of_one_slug_does_not_see_the_other_prototypes(self):
        self.make()
        before = self.tree()
        check = self.proto('sync', 'linked', '--check', code=1)
        self.assertEqual(check['checked'], ['linked'])
        self.assertNotIn('unlinked', check)
        self.assertNotIn('failed', check)
        report = self.proto('sync', 'linked')
        self.assertEqual(report['synced'], ['linked'])
        self.assertNotIn('warnings', report)
        after = self.tree()
        for slug in ('broken', 'foreign', 'unlinked'):
            self.assertEqual(self.only(after, slug), self.only(before, slug), slug)
        self.assertNotEqual(self.only(after, 'linked'), self.only(before, 'linked'), 'control: the slug was written')
        self.assertEqual(self.proto('sync', 'linked', '--check')['status'], 'PASS')

    def test_sync_of_the_unlinked_slug_writes_nothing(self):
        self.make()
        before = self.tree()
        report = self.proto('sync', 'unlinked')
        self.assertEqual((report['synced'], report['files']), ([], []))
        self.assertTrue(any('prototype migrate' in item for item in report['warnings']), report)
        check = self.proto('sync', 'unlinked', '--check', code=1)
        self.assertEqual(check['unlinked'], ['unlinked'])
        self.assertEqual(self.tree(), before)

    def test_migrate_touches_its_slug_only_and_heals_the_unlinked_one(self):
        self.make()
        before = self.tree()
        self.run_for('unlinked', 'migrate')
        after = self.tree()
        for slug in ('broken', 'foreign', 'linked'):
            self.assertEqual(self.only(after, slug), self.only(before, slug), slug)
        self.assertEqual(self.proto('sync', 'unlinked', '--check')['status'], 'PASS')

    def test_a_link_inside_a_comment_or_in_the_body_is_not_a_link(self):
        self.enable()
        for name, replacement in (('comment', b'<!-- ' + LINK.encode() + b' -->'), ('preload', LINK.replace('stylesheet', 'preload').encode())):
            with self.subTest(name=name):
                self.init(name)
                path = self.file('index.html', name)
                path.write_bytes(path.read_bytes().replace(LINK.encode(), replacement))
                self.source('docs/own.css', '.changed-%s{}\n' % name)
                before = self.tree()
                self.assertEqual(self.proto('sync', name)['files'], [])
                self.assertEqual(self.proto('sync', name, '--check', code=1)['unlinked'], [name])
                self.assertEqual(self.tree(), before)

    def test_a_hand_written_form_of_the_link_counts_and_is_not_doubled(self):
        self.enable()
        self.init('demo')
        path = self.file('index.html')
        path.write_bytes(path.read_bytes().replace(LINK.encode(), b"<link href='./app-theme.css?v=2' rel='stylesheet' />"))
        index = path.read_bytes()
        self.source_bytes(APP + b'.new{}\n')
        self.assertEqual(self.proto('sync')['files'], ['docs/prototypes/demo/app-theme.css'])
        self.migrate()
        self.assertEqual(self.index_bytes(), index)


# ── K8: refusals leave no trace ──────────────────────────────────────────────

class RefusalTests(Fixture):
    BROKEN = (('not utf-8', b':root { --a: 1; }\n/* \xff */\n'), ('utf-16', ':root { --a: 1; }'.encode('utf-16')),
              ('unclosed block', b':root { --a: 1;\n'), ('nesting', b'a {' * 20000 + b'}' * 20000))

    def two_and_a_pending_change(self):
        source = self.enable()
        self.init('alpha')
        self.init('beta')
        self.source('docs/own.css', '.changed{}\n')   # something every command would otherwise write
        (self.assets / 'repo' / 'screens.css').write_text('.new-engine{}\n', encoding='utf-8')
        return source

    def commands(self):
        yield 'sync', lambda: self.proto('sync', code=2)
        yield 'sync slug', lambda: self.proto('sync', 'beta', code=2)
        yield 'sync check', lambda: self.proto('sync', '--check', code=2)
        yield 'migrate', lambda: self.run_for('alpha', 'migrate', code=2)
        yield 'migrate dry run', lambda: self.run_for('alpha', 'migrate', '--dry-run', code=2)
        yield 'init', lambda: self.init('gamma', code=2)

    def test_a_broken_source_stops_every_command_before_any_write(self):
        source = self.two_and_a_pending_change()
        for name, data in self.BROKEN:
            source.write_bytes(data)
            before = self.tree()
            for command, run in self.commands():
                with self.subTest(source=name, command=command):
                    self.assertIn('app/theme.css', run()['reason'])
                    self.assertEqual(self.tree(), before)
        source.write_bytes(APP)
        self.assertTrue(self.proto('sync')['files'], 'control: with a good source the pending change is written')

    def test_a_removed_source_is_an_error_of_the_key_and_writes_nothing(self):
        source = self.two_and_a_pending_change()
        source.unlink()
        before = self.tree()
        for command, run in self.commands():
            with self.subTest(command=command):
                report = run()
                self.assertTrue(any(item.startswith('prototype.theme.app_css: file does not exist') for item in report['errors']), report)
                self.assertEqual(self.tree(), before)

    @POSIX_USER
    def test_an_unreadable_source_writes_nothing(self):
        source = self.two_and_a_pending_change()
        os.chmod(source, 0)
        self.addCleanup(os.chmod, source, 0o644)
        before = self.tree()
        for command, run in self.commands():
            with self.subTest(command=command):
                run()
                self.assertEqual(self.tree(), before)

    def test_init_never_overwrites_a_foreign_file_in_an_existing_directory(self):
        self.enable()
        self.proto_dir().mkdir(parents=True)
        self.file('app-theme.css').write_bytes(FOREIGN)
        before = self.tree()
        self.init('demo', code=2)
        self.assertEqual(self.tree(), before)
        self.assert_no_staging()

    def refused(self):
        before = self.tree()
        for args in (('--dry-run',), ()):
            self.run_for('demo', 'migrate', *args, code=2)
        self.proto('sync', code=2)
        self.proto('sync', '--check', code=2)
        self.assertEqual(self.tree(), before)

    def old_prototype_with_pending_work(self):
        self.disable()
        self.init('demo')
        self.enable()
        self.source('docs/own.css', '.changed{}\n')
        (self.assets / 'repo' / 'screens.css').write_text('.new-engine{}\n', encoding='utf-8')

    @needs_os_symlinks
    def test_a_dangling_link_is_refused_and_its_target_is_not_created(self):
        self.old_prototype_with_pending_work()
        target = descend(self.outside, 'nowhere.css')
        os.symlink(target, self.file('app-theme.css'))
        self.refused()
        self.assertFalse(os.path.lexists(target))

    @needs_os_symlinks
    def test_a_link_to_a_generated_looking_file_of_the_same_prototype_is_refused(self):
        self.old_prototype_with_pending_work()
        self.file('other.css').write_bytes(HEAD_BYTES + APP)
        os.symlink('other.css', self.file('app-theme.css'))
        self.refused()

    @unittest.skipUnless(hasattr(os, 'mkfifo'), 'needs a FIFO')
    def test_a_fifo_is_refused_without_waiting_for_a_writer(self):
        self.old_prototype_with_pending_work()
        os.mkfifo(self.file('app-theme.css'))
        self.refused()

    @POSIX_USER
    def test_an_unreadable_file_of_the_prototype_is_not_overwritten(self):
        self.old_prototype_with_pending_work()
        path = self.file('app-theme.css')
        path.write_bytes(FOREIGN)
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o644)
        self.refused()
        os.chmod(path, 0o644)
        self.assertEqual(path.read_bytes(), FOREIGN)

    def test_a_header_that_is_not_the_whole_first_line_is_a_foreign_file(self):
        self.old_prototype_with_pending_work()
        line = HEADER.rstrip('\n').encode('utf-8')
        for name, data in (('suffix', line + b' and my rules\n'), ('second line', b'\n' + HEAD_BYTES),
                           ('bom', b'\xef\xbb\xbf' + HEAD_BYTES), ('prefix', line[:-3] + b'\n')):
            with self.subTest(name=name):
                self.file('app-theme.css').write_bytes(data)
                self.refused()


# ── K6: the v1 prototype ─────────────────────────────────────────────────────

class FirstVersionMigrationTests(Fixture):
    def setUp(self):
        super().setUp()
        shutil.copytree(V1, self.proto_dir('stary'))

    def old(self, name):
        return self.file(name, 'stary')

    def migrate_old(self, *args, code=0):
        return self.run_for('stary', 'migrate', *args, code=code)

    def test_one_migration_converts_and_adds_the_file_with_the_link_in_order(self):
        self.enable()
        before = self.tree()
        dry = self.migrate_old('--dry-run')
        self.assertEqual(self.tree(), before)
        report = self.migrate_old()
        for item in (dry, report):
            self.assertIn('link_app_css', [step['action'] for step in item['steps']])
            self.assertIn('docs/prototypes/stary/app-theme.css', item['tokens_files'])
        self.assertEqual(self.old('app-theme.css').read_bytes(), HEAD_BYTES + APP)
        self.assertEqual(sheets(self.old('index.html').read_text(encoding='utf-8')),
                         ['tokens.css', 'theme.css', 'app-theme.css', 'components.css', 'screens.css', 'prototype.css', 'project.css'])
        self.assertTrue(self.old('comments.json').is_file())
        after = self.tree()
        again = self.migrate_old()
        self.assertEqual(self.tree(), after)
        self.assertEqual((again['result'], again['tokens_files']), ('already_migrated', []))
        self.assertEqual(self.proto('sync', '--check')['status'], 'PASS')

    def assert_refused_untouched(self):
        before = self.tree()
        for args in (('--dry-run',), (), ('--allow-skipped',)):
            self.migrate_old(*args, code=2)
        self.assertEqual(self.tree(), before)
        self.assertFalse(os.path.lexists(self.old('comments.json')))
        self.assertTrue(self.old('comments.js').is_file())

    def test_without_the_theme_link_nothing_is_converted(self):
        self.enable()
        index = self.old('index.html')
        index.write_text(index.read_text(encoding='utf-8').replace(THEME_LINK + '\n', ''), encoding='utf-8')
        self.assert_refused_untouched()

    def test_a_foreign_file_stops_the_conversion(self):
        self.enable()
        self.old('app-theme.css').write_bytes(FOREIGN)
        self.assert_refused_untouched()

    def test_a_broken_source_stops_the_conversion(self):
        self.enable(b':root {')
        self.assert_refused_untouched()


# ── K6: bytes, line endings, link position, modes, light only ────────────────

class BytesAndHeadTests(Fixture):
    def test_the_bytes_of_the_source_arrive_unchanged_and_a_second_sync_writes_nothing(self):
        source = self.enable()
        self.init('demo')
        for data in (b'', b':root{--a:1}', APP.replace(b'\n', b'\r\n'), b'a{}\r.b{}\n\n\n',
                     '.zażółć::after { content: "  \t"; }  '.encode('utf-8')):
            with self.subTest(data=data[:30]):
                source.write_bytes(data)
                self.proto('sync')
                self.assertEqual(self.file('app-theme.css').read_bytes(), HEAD_BYTES + data)
                before = self.tree()
                self.assertEqual(self.proto('sync')['files'], [])
                self.assertEqual(self.migrate()['tokens_files'], [])
                self.assertEqual(self.tree(), before)

    def test_migrate_keeps_a_crlf_index_and_adds_one_crlf_line(self):
        self.disable()
        self.init('demo')
        path = self.file('index.html')
        crlf = path.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        crlf = crlf.replace(THEME_LINK.encode(), b'\t  ' + THEME_LINK.encode())
        path.write_bytes(crlf)
        self.migrate()
        self.assertEqual(path.read_bytes(), crlf, 'control: without the key the CRLF index is already current')
        self.enable()
        self.migrate()
        self.assertEqual(path.read_bytes(), crlf.replace(THEME_LINK.encode(), THEME_LINK.encode() + b'\r\n\t  ' + LINK.encode()))
        after = self.tree()
        self.migrate()
        self.assertEqual(self.tree(), after)
        self.assertEqual(self.proto('sync', '--check')['status'], 'PASS')

    def test_init_from_a_crlf_template_adds_one_crlf_line(self):
        self.enable()
        template = self.assets / 'repo' / 'index.html'
        data = template.read_bytes().replace(b'\r\n', b'\n').replace(b'\n', b'\r\n')
        template.write_bytes(data)
        self.init('demo')
        index = self.index_bytes()
        self.assertIn(THEME_LINK.encode() + b'\r\n' + LINK.encode() + b'\r\n', index)
        self.assertEqual(index.count(b'\n'), index.count(b'\r\n'))

    def test_the_link_stays_before_a_project_css_link_that_the_same_migrate_adds(self):
        self.disable()
        self.init('demo')
        path = self.file('index.html')
        text = path.read_text(encoding='utf-8')
        head, rest = text.split(THEME_LINK)
        path.write_text(head + THEME_LINK + '\n</head>' + rest.split('</head>', 1)[1], encoding='utf-8')
        self.enable()
        self.migrate()
        self.assertEqual(sheets(path.read_text(encoding='utf-8')), ['tokens.css', 'theme.css', 'app-theme.css', 'project.css'])

    def test_a_closing_head_named_in_a_comment_does_not_hide_the_theme_link(self):
        self.disable()
        self.init('demo')
        path = self.file('index.html')
        text = path.read_text(encoding='utf-8').replace(THEME_LINK, '<!-- keep the sheets above </head> -->\n' + THEME_LINK)
        path.write_text(text, encoding='utf-8')
        self.enable()
        report = self.proto('migrate', 'demo', '--assets', str(self.assets))
        self.assertIn('link_app_css', [step['action'] for step in report['steps']])
        self.assertIn(THEME_LINK + '\n' + LINK, path.read_text(encoding='utf-8'))

    @unittest.skipUnless(os.name == 'posix', 'POSIX file modes')
    def test_the_file_gets_the_mode_of_the_other_theme_files_and_keeps_a_changed_one(self):
        def mode(name, slug):
            return stat.S_IMODE(self.file(name, slug).stat().st_mode)

        self.disable()
        self.init('old', umask=0o027)
        source = self.enable()
        self.init('new', umask=0o027)
        self.assertEqual((mode('theme.css', 'new'), mode('app-theme.css', 'new')), (0o640, 0o640))
        self.proto('migrate', 'old', '--assets', str(self.assets), umask=0o027)
        self.assertEqual(mode('app-theme.css', 'old'), 0o640)
        self.file('app-theme.css', 'new').unlink()
        self.proto('sync', 'new', umask=0o002)
        self.assertEqual(mode('app-theme.css', 'new'), 0o664)
        os.chmod(self.file('app-theme.css', 'old'), 0o604)
        source.write_bytes(APP + b'.x{}\n')
        self.proto('sync', 'old', umask=0o077)
        self.assertEqual(mode('app-theme.css', 'old'), 0o604)
        self.assertTrue(self.file('app-theme.css', 'old').read_bytes().endswith(b'.x{}\n'))

    def test_a_light_only_project_gets_the_mark_the_link_and_the_warning(self):
        media = b'@media (prefers-color-scheme: dark) { :root { --app-surface: #000; } }\n'
        self.disable()
        self.init('old')
        self.enable(APP + media, )
        self.set_prototype({'dark_theme': False, 'theme': self.manifest['prototype']['theme']})
        new = self.init('new')
        migrated = self.run_for('old', 'migrate')
        for slug, report in (('new', new), ('old', migrated)):
            with self.subTest(slug=slug):
                self.assertTrue(any('prefers-color-scheme' in item and 'app/theme.css' in item for item in report['warnings']), report)
                index = self.read(slug, 'index.html')
                self.assertIn('data-proto-dark="off"', index)
                self.assertEqual(index.count(LINK), 1)
                self.assertIn(THEME_LINK + '\n' + LINK, index)
                self.assertEqual(self.file('app-theme.css', slug).read_bytes(), HEAD_BYTES + APP + media)
        after = self.tree()
        self.run_for('old', 'migrate')
        self.assertEqual(self.tree(), after)
        check = self.proto('sync', '--check')
        self.assertFalse([item for item in check['warnings'] if 'data-proto-dark' in item], check)


# ── K1 and D4: the key removed afterwards ────────────────────────────────────

class KeyRemovedTests(Fixture):
    def test_nothing_is_removed_or_reported_and_a_new_prototype_gets_nothing(self):
        source = self.enable()
        self.init('demo')
        index = self.index_bytes()
        generated = self.file('app-theme.css').read_bytes()
        self.disable()
        source.write_bytes(APP + b'.later{}\n')
        for report in (self.proto('sync', '--check'), self.proto('sync'), self.migrate('--dry-run'), self.migrate()):
            self.assertNotIn('unlinked', report)
            self.assertNotIn('app-theme', str(report))
        self.assertEqual((self.index_bytes(), self.file('app-theme.css').read_bytes()), (index, generated))
        report = self.init('other')
        self.assertNotIn('app-theme', str(report))
        self.assertFalse(os.path.lexists(self.file('app-theme.css', 'other')))
        self.assertNotIn(LINK, self.read('other', 'index.html'))

    def test_removing_the_link_and_the_file_by_hand_leaves_a_clean_prototype(self):
        self.enable()
        self.init('demo')
        self.disable()
        self.drop_link()
        self.file('app-theme.css').unlink()
        self.proto('sync')
        self.migrate()
        self.assertFalse(os.path.lexists(self.file('app-theme.css')))
        self.assertNotIn('app-theme', self.read('demo', 'index.html'))
        self.assertEqual(self.proto('sync', '--check')['status'], 'PASS')

    def test_the_key_set_again_works_on_the_leftover_file(self):
        source = self.enable()
        self.init('demo')
        self.disable()
        source.write_bytes(APP + b'.later{}\n')
        self.assertEqual(self.proto('sync', '--check')['status'], 'PASS')
        self.disable(app_css='app/theme.css')
        self.assertEqual(self.proto('sync', '--check', code=1)['stale'], ['docs/prototypes/demo/app-theme.css'])
        self.proto('sync')
        self.assertEqual(self.file('app-theme.css').read_bytes(), HEAD_BYTES + APP + b'.later{}\n')


# ── K3: required tokens ──────────────────────────────────────────────────────

class RequiredTokenTests(Fixture):
    HTML_DARK = 'html[data-theme="dark"]'

    def setUp(self):
        super().setUp()
        (self.assets / 'theme' / 'required-tokens.txt').write_text(REQUIRED + '--zz\n', encoding='utf-8')

    def check(self, app, own=':root { }\n', **keys):
        self.source_bytes(app.encode('utf-8'))
        self.use_theme(app=TOKENS, own=own, app_css='app/theme.css', **keys)
        self.proto('sync')
        warned = any(item == 'Missing required tokens: --zz' for item in self.proto('sync', 'demo').get('warnings', []))
        code = 1 if warned else 0
        report = self.proto('sync', '--check', code=code)
        self.assertEqual(report.get('missing', []), ['--zz'] if warned else [])
        return not warned

    def test_which_rules_of_the_application_stylesheet_define_a_required_token(self):
        self.enable()
        self.init('demo')
        dark = {'dark_selectors': [self.HTML_DARK]}
        for app, keys, defined in (
                (':root { --zz: 1; }', {}, True),
                ('html { --zz: 1; }', dark, True),
                ('@layer a { @layer b { :root { --zz: 1; } } }', {}, True),
                ('html[data-theme="dark"], html { --zz: 1; }', dark, True),
                ('html[data-theme="dark"] { --zz: 1; }', dark, False),
                (':root[data-theme="dark"] { --zz: 1; }', {}, False),
                ('[data-theme="dark"] { --zz: 1; }', {}, False),
                ('@media (prefers-color-scheme: dark) { :root { --zz: 1; } }', {'dark_media': True}, False),
                ('@layer a { @media (prefers-color-scheme: dark) { html { --zz: 1; } } }', {}, False),
                ('@theme inline { --zz: 1; }', {}, False),
                ('.theme-hook { --zz: 1; }', {}, False),
                ('/* :root { --zz: 1; } */', {}, False),
                ('.a::after { content: ":root { --zz: 1; }"; }', {}, False)):
            with self.subTest(app=app, keys=keys):
                self.assertEqual(self.check(app, **keys), defined)

    def test_theme_css_counts_as_before_next_to_the_application_stylesheet(self):
        self.enable()
        self.init('demo')
        for own, defined in (('.theme-hook { --zz: 1; }', True), ('@theme { --zz: 1; }', True),
                             ('@media (min-width: 1px) { .a { --zz: 1; } }', True), ('.dark { --zz: 1; }', False)):
            with self.subTest(own=own):
                self.assertEqual(self.check('.x{}', own=own), defined)

    def test_init_and_migrate_warn_about_the_token_without_blocking(self):
        self.disable()
        self.init('old')
        self.enable(b'.hook { --zz: 1; }\n')
        for report in (self.init('new'), self.run_for('old', 'migrate')):
            self.assertIn('Missing required tokens: --zz', report['warnings'])


# ── K9: acceptances ──────────────────────────────────────────────────────────

class AcceptanceTests(Fixture):
    def accepted(self):
        """Accepted screens of a prototype whose theme is current; only `app_css` is enabled afterwards."""
        self.disable()
        directory = self.prepare(head=THEMED_HEAD)
        self.migrate()
        self.assertEqual(self.stale(), 0, 'control: accepted before the key')
        return directory

    def stale(self):
        return self.proto('list')['prototypes'][0]['acceptance']['stale']

    def only_app(self):
        self.source_bytes()
        self.disable(app_css='app/theme.css')

    def test_the_application_stylesheet_alone_loses_them_and_dry_run_leaves_no_trace(self):
        self.accepted()
        self.only_app()
        scratch = self.base / 'scratch-tmp'
        scratch.mkdir()
        before = self.tree()
        dry = self.proto('migrate', 'demo', '--assets', str(self.assets), '--dry-run', env={'TMPDIR': str(scratch)})
        self.assertEqual(self.tree(), before)
        self.assertEqual(os.listdir(scratch), [])
        self.assertEqual(self.stale(), 0)
        report = self.migrate()
        self.assertEqual(report['tokens_files'], ['docs/prototypes/demo/app-theme.css'], 'control: nothing else of the theme changed')
        self.assertEqual((dry['acceptance'], report['acceptance']), ({'lost': 2, 'screens': ['s1', 's2']},) * 2)
        self.assertEqual(self.stale(), 2)
        self.assertEqual(self.migrate()['acceptance']['lost'], 0, 'nothing more to lose')

    def test_only_the_acceptances_that_were_valid_are_counted(self):
        directory = self.accepted()
        index = directory / 'index.html'
        index.write_text(index.read_text(encoding='utf-8').replace('<h1>Jeden</h1>', '<h1>Inny</h1>'), encoding='utf-8')
        self.assertEqual(self.stale(), 1)
        self.only_app()
        dry = self.migrate('--dry-run')
        report = self.migrate()
        self.assertEqual((dry['acceptance'], report['acceptance']), ({'lost': 1, 'screens': ['s2']},) * 2)

    def test_a_refused_sync_of_an_unlinked_prototype_keeps_them(self):
        self.accepted()
        self.only_app()
        self.source('docs/own.css', '.changed{}\n')
        self.proto('sync')
        self.assertEqual(self.stale(), 0)
        self.migrate()
        self.assertEqual(self.stale(), 2, 'control: the same change loses them once linked')

    def test_a_synced_change_and_a_removal_by_hand_make_them_stale(self):
        source = self.source_bytes()
        self.disable(app_css='app/theme.css')
        self.prepare(head=THEMED_HEAD.replace('</head>', LINK + '\n</head>'))
        self.assertEqual(self.stale(), 0)
        source.write_bytes(APP + b'.x{}\n')
        self.assertEqual(self.stale(), 0, 'the source alone is not a file of the prototype')
        self.proto('sync')
        self.assertEqual(self.stale(), 2)
        source.write_bytes(APP)
        self.proto('sync')
        self.assertEqual(self.stale(), 0)
        self.disable()
        self.drop_link()
        self.file('app-theme.css').unlink()
        self.assertEqual(self.stale(), 2)


# ── K7: iterations ───────────────────────────────────────────────────────────

class IterationTests(Fixture):
    def accounts(self):
        users = ps.UsersFile(str(self.root / '.skillsync' / 'prototype' / 'users.json'), iterations=1000)
        ps.add_user(users, 'ala@example.pl', role='acceptor', password='correct-horse-battery')

    def edit(self):
        index = self.file('index.html')
        data = index.read_bytes()
        self.assertEqual(data.count(b'Ekran B'), 1)
        index.write_bytes(data.replace(b'Ekran B', b'Ekran B zmieniony'))

    def frozen(self, number, name):
        return self.proto_dir() / 'iterations' / str(number) / name

    def restore(self, *args, code=0):
        return self.proto('restore', 'demo', '--screen', 's2', '--from', '1', '--reason', 'wstecz', '--who', 'ala@example.pl',
                          *args, code=code)

    def test_the_copy_frozen_by_a_restore_holds_the_current_sheet_and_the_old_iteration_keeps_its_own(self):
        first = APP.replace(b'\n', b'\r\n')
        source = self.enable(first)
        self.init('demo')
        self.proto('iterate', 'demo')
        old = whole_tree(self.proto_dir() / 'iterations' / '1')
        source.write_bytes(APP + b'.second{}\n')
        self.proto('sync')
        self.migrate()
        self.assertEqual(whole_tree(self.proto_dir() / 'iterations' / '1'), old, 'sync and migrate leave iterations alone')
        self.assertEqual(self.frozen(1, 'app-theme.css').read_bytes(), HEAD_BYTES + first)
        self.edit()
        self.accounts()
        index = self.index_bytes()
        self.restore('--dry-run')
        self.assertEqual(self.index_bytes(), index)
        report = self.restore()
        number = report['frozen']
        self.assertEqual(number, 2)
        self.assertEqual(self.frozen(number, 'app-theme.css').read_bytes(), HEAD_BYTES + APP + b'.second{}\n')
        self.assertEqual(self.frozen(number, 'index.html').read_text(encoding='utf-8').count(LINK), 1)
        self.assertEqual(self.file('app-theme.css').read_bytes(), HEAD_BYTES + APP + b'.second{}\n')
        self.assertEqual(self.index_bytes(), index.replace(b'Ekran B zmieniony', b'Ekran B'))
        self.assertEqual(whole_tree(self.proto_dir() / 'iterations' / '1'), old)

    def test_the_preview_against_an_iteration_without_the_file_and_the_freeze_of_the_restore(self):
        self.disable()
        self.init('demo')
        self.proto('iterate', 'demo')
        self.assertFalse(os.path.lexists(self.frozen(1, 'app-theme.css')), 'control: an old iteration')
        self.enable()
        self.migrate()
        self.edit()
        self.accounts()
        before = self.tree()
        preview = self.restore('--dry-run')
        self.assertEqual((preview['unchanged'], preview['from']), (False, 1))
        self.assertEqual(self.tree(), before)
        report = self.restore()
        self.assertEqual(report['result'], 'restored')
        self.assertEqual(self.frozen(report['frozen'], 'app-theme.css').read_bytes(), HEAD_BYTES + APP)
        self.assertIn(LINK, self.read('demo', 'index.html'))
        self.assertFalse(os.path.lexists(self.frozen(1, 'app-theme.css')))

    def test_a_restore_from_an_iteration_with_the_file_after_the_key_was_removed_by_hand(self):
        self.enable()
        self.init('demo')
        self.proto('iterate', 'demo')
        self.disable()
        self.drop_link()
        self.file('app-theme.css').unlink()
        self.edit()
        self.accounts()
        self.restore()
        self.assertNotIn(LINK, self.read('demo', 'index.html'))
        self.assertFalse(os.path.lexists(self.file('app-theme.css')))


class ServingTests(DemoCase):
    CSS = ':root{--a:1}\n.x{}\n'

    def test_the_show_gives_the_exact_bytes_as_css_also_to_head(self):
        write(os.path.join(self.demo, 'app-theme.css'), self.CSS)
        status, headers, body = self.raw('GET', '/demo/app-theme.css')
        self.assertEqual((status, body), (200, Path(self.demo, 'app-theme.css').read_bytes()))
        self.assertIn('text/css', headers.get('Content-Type'))
        status, headers, body = self.raw('HEAD', '/demo/app-theme.css')
        self.assertEqual((status, body), (200, b''))

    @needs_os_symlinks
    def test_the_show_refuses_the_name_when_it_leads_to_a_private_file(self):
        name = os.path.join(self.demo, 'app-theme.css')
        os.symlink(os.path.join(self.demo, 'theme.css'), name)
        self.assertEqual(self.raw('GET', '/demo/app-theme.css')[0], 200, 'control: a link to a style sheet of the show is served')
        os.unlink(name)
        os.symlink(os.path.join(self.demo, 'comments.json'), name)
        self.assertTrue(Path(name).read_bytes(), 'control: the target has content')
        status, _, body = self.raw('GET', '/demo/app-theme.css')
        self.assertIn(status, (403, 404))
        self.assertNotIn(b'skillsync-prototype-comments', body)

    def test_the_normal_server_gives_the_current_and_the_frozen_sheet_and_404_for_an_old_iteration(self):
        write(os.path.join(self.demo, 'app-theme.css'), 'current{}')
        write(os.path.join(self.demo, 'iterations', '1', 'app-theme.css'), 'frozen{}')
        write(os.path.join(self.demo, 'iterations', '2', 'index.html'), '<html></html>')
        client = Client(self._servers[0][0])
        for path, status, text in (('/demo/app-theme.css', 200, 'current{}'), ('/demo/iterations/1/app-theme.css', 200, 'frozen{}'),
                                   ('/demo/iterations/2/index.html', 200, None), ('/demo/iterations/2/app-theme.css', 404, None)):
            with self.subTest(path=path):
                response = client.get(path)
                self.assertEqual(response.status, status, response.text)
                if text is not None:
                    self.assertEqual(response.text, text)


# ── K10 (app_css): validation and the two languages ──────────────────────────

class ValidationTests(Fixture):
    def doctor_errors(self, value):
        self.set_prototype({'theme': {'app_css': value}})
        result = self.cli('doctor')
        self.assertNotIn('Traceback', result.stderr)
        return [item['reason'] for item in self.findings_of(result.stdout) if item['level'] == 'error'
                and item['reason'].startswith('prototype.')], result.returncode

    def findings_of(self, text):
        import json
        report = json.loads(text)
        found = report.get('findings')
        if found is None:
            found = [item for check in report.get('checks', []) for item in check.get('findings', [])]
        return found

    def bad_values(self):
        outside = descend(self.outside, 'out.css')
        outside.write_bytes(APP)
        values = ['app/none.css', '../outside/out.css', str(outside), 'docs', 7, None, [], {'path': 'a.css'}, '  ']
        if os.name == 'posix':
            os.symlink(outside, descend(self.root, 'docs/leaves.css'))
            values.append('docs/leaves.css')
        return values

    def test_doctor_names_the_key_for_every_bad_value_and_accepts_a_good_one(self):
        for value in self.bad_values():
            with self.subTest(value=value):
                errors, code = self.doctor_errors(value)
                self.assertEqual(len(errors), 1, errors)
                self.assertTrue(errors[0].startswith('prototype.theme.app_css: '), errors)
                self.assertNotEqual(code, 0)
        self.source_bytes()
        self.assertEqual(self.doctor_errors('app/theme.css'), ([], 0))

    def test_a_command_with_a_path_outside_the_repository_writes_nothing(self):
        self.disable()
        self.init('demo')
        values = self.bad_values()
        for value in values:
            with self.subTest(value=value):
                self.disable(app_css=value)
                before = self.tree()
                for report in (self.proto('sync', code=2), self.migrate(code=2), self.init('other', code=2)):
                    self.assertTrue(any(item.startswith('prototype.theme.app_css: ') for item in report['errors']), report)
                self.assertEqual(self.tree(), before)


class LanguageTests(Fixture):
    def both(self, action):
        texts = []
        for language in ('pl', 'en'):
            self.manifest['language'] = language
            self.save()
            texts.append(action())
        return texts

    def assert_pair(self, texts, polish, english):
        self.assertIn(polish, texts[0])
        self.assertNotIn(english, texts[0])
        self.assertIn(english, texts[1])
        self.assertNotIn(polish, texts[1])

    def test_the_warnings_about_the_source(self):
        self.disable()
        self.init('demo')
        self.enable(b'@import "x.css";\n.a{background:url(../img/a.png)}\n@media (prefers-color-scheme: dark){:root{--q:1}}\n')

        def warnings():
            report = self.proto('sync', '--check', code=1)
            return report['warnings']

        pl, en = self.both(warnings)
        for marker in ('@import', 'url()', 'prefers-color-scheme'):
            with self.subTest(marker=marker):
                first = [item for item in pl if marker in item]
                second = [item for item in en if marker in item]
                self.assertEqual((len(first), len(second)), (1, 1), (pl, en))
                self.assertNotEqual(first, second)
                self.assertTrue(first[0].startswith('app/theme.css') and second[0].startswith('app/theme.css'), (first, second))
        self.assertFalse([item for item in en if set('ąćęłńóśźż') & set(item)], en)
        unlinked = ['\n'.join(item for item in found if item.startswith('demo:')) for found in (pl, en)]
        self.assert_pair(unlinked, 'nie linkuje app-theme.css', 'does not link app-theme.css')

    def test_the_refusals(self):
        self.disable()
        self.init('demo')
        source = self.enable()
        path = self.file('app-theme.css')
        reason = lambda: self.migrate(code=2)['reason']
        path.write_bytes(FOREIGN)
        self.assert_pair(self.both(reason), 'plik projektu', 'is a project file')
        failed = lambda: self.proto('sync', code=2)['failed'][0]['error']
        self.assert_pair(self.both(failed), 'plik projektu', 'is a project file')
        path.unlink()
        path.mkdir()
        self.assert_pair(self.both(reason), 'nic nie zapisano', 'nothing was written')
        path.rmdir()
        for data, polish, english in ((b'\xff', 'nie jest w UTF-8', 'is not UTF-8'), (b'a {', 'nie da się odczytać arkusza', 'cannot be parsed')):
            source.write_bytes(data)
            self.assert_pair(self.both(reason), polish, english)
        source.write_bytes(APP)
        self.drop_link(name='theme.css')
        self.assert_pair(self.both(reason), 'nie ma w sekcji head arkusza theme.css', 'has no theme.css stylesheet')


if __name__ == '__main__':
    unittest.main()
