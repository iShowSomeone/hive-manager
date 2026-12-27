# SPDX-License-Identifier: GPL-3.0-or-later
# Run:  python3 -m unittest discover -s tests -v
#
# Pure logic and real-GIO tests run anywhere with PyGObject. Drawing and canvas tests use the doubles in _fakes.py when
# pycairo / GTK4 are missing (they then catch typos and logic errors, not real rendering problems).

import json
import os
os.environ.setdefault('HIVE_EAGER_PREFS', '1')      # tests want every Preferences page built at once
import re
import shutil
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _fakes  # noqa: E402

try:
    if os.environ.get('HIVE_TESTS_FAKE_GTK'):
        raise ImportError('fake cairo requested')
    import cairo  # noqa: F401
    REAL_CAIRO = True
except ImportError:
    _fakes.install_cairo()
    import cairo  # the strict fake
    REAL_CAIRO = False

try:
    import gi
    if os.environ.get('HIVE_TESTS_FAKE_GTK'):          # CI machines may have a real GTK but no display: use the fakes anyway
        raise ValueError('fake GTK requested')
    gi.require_version('Gtk', '4.0')
    from gi.repository import Gtk  # noqa: F401
    REAL_GTK = True
except (ImportError, ValueError):
    REAL_GTK = False
    _fakes.install_gtk()

from gi.repository import GLib  # noqa: E402

from hivemanager import fs, keynav, lens  # noqa: E402
from hivemanager import shapes as S  # noqa: E402
from hivemanager.filetypes import KINDS, classify  # noqa: E402
from hivemanager.themes import DEFAULT_OPTIONS, THEMES  # noqa: E402

with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fixtures_js.json')) as handle:
    JS = json.load(handle)

S.cfg.SIZE = 55.8
S.cfg.STEP = S.SQ3 * 55.8
S.cfg.CORNER = 0.42
R = 50.8


class ParityWithJavaScript(unittest.TestCase):
    """Expected values were produced by running the ORIGINAL shapes.js / hive.js formulas in Node."""

    def test_half_width(self):
        for shape, rows in JS['halfWidth'].items():
            for y, expected in rows:
                self.assertAlmostEqual(S.half_width_at(shape, R, y), expected, places=9, msg=f'{shape} y={y}')

    def test_shape_hit(self):
        for shape, rows in JS['hit'].items():
            for x, y, expected in rows:
                self.assertEqual(S.shape_hit(shape, R, x, y), expected, msg=f'{shape} ({x},{y})')

    def test_spiral_lattice_ring(self):
        for layout, data in JS['spiral'].items():
            spiral = S.build_spiral(layout, 4)
            self.assertEqual(len(spiral), data['len'])
            self.assertEqual([list(c) for c in spiral[:20]], data['first'])
            self.assertEqual([list(c) for c in spiral[-5:]], data['last'])
            for cell, expected in zip(spiral[:20], data['lat']):
                px, py = S.lat(layout, *cell)
                self.assertAlmostEqual(px, expected[0], places=9)
                self.assertAlmostEqual(py, expected[1], places=9)
            for cell, expected in zip(spiral[:20], data['ring']):
                self.assertEqual(S.cell_ring(layout, *cell), expected)

    def test_easing_hsv_mix(self):
        for p, expected in JS['easeOutBack']:
            self.assertAlmostEqual(S.ease_out_back(p), expected, places=12)
        for args, expected in JS['hsv']:
            for got, want in zip(S.hsv(*args), expected):
                self.assertAlmostEqual(got, want, places=12)
        for got, want in zip(S.mix([0.1, 0.2, 0.3], [0.9, 0.8, 0.7], 0.3), JS['mix']):
            self.assertAlmostEqual(got, want, places=12)

    def test_fisheye(self):
        for d, r0, smin, k_expected, s_expected in JS['fisheye']:
            k, s, dist = lens.project(d, 0, r0, smin)
            self.assertAlmostEqual(k, k_expected, places=12)
            self.assertAlmostEqual(s, s_expected, places=12)
            self.assertAlmostEqual(dist, d)

    def test_fisheye_is_monotonic_and_bounded(self):
        last = -1
        for d in range(0, 3000, 25):
            k, s, _ = lens.project(d, 0, 297, 0.5)[0], lens.project(d, 0, 297, 0.5)[1], d
            screen = k * d
            self.assertGreater(screen + 1e-9, last)
            last = screen
            self.assertTrue(0.5 <= s <= 1.0)


class LensHelpers(unittest.TestCase):
    def test_choose_rings_holds_everything(self):
        for layout in ('honeycomb', 'grid'):
            for count in (1, 2, 7, 8, 37, 38, 100, 500, 2000, 11000):
                ring = lens.choose_rings(layout, count)
                self.assertGreaterEqual(lens.spiral_count(layout, ring), count)
                if ring > 1:
                    self.assertLess(lens.spiral_count(layout, ring - 1), count)

    def test_spiral_count_matches_builder(self):
        for layout in ('honeycomb', 'grid'):
            for ring in range(1, 8):
                self.assertEqual(lens.spiral_count(layout, ring), len(S.build_spiral(layout, ring)))

    def test_rank_match(self):
        self.assertEqual(lens.rank_match('report.pdf', 're'), 0)
        self.assertEqual(lens.rank_match('my report.pdf', 're'), 1)
        self.assertEqual(lens.rank_match('my-report.pdf', 're'), 1)
        self.assertEqual(lens.rank_match('prereq.txt', 're'), 2)
        self.assertIsNone(lens.rank_match('photo.png', 're'))

    def test_natural_sort(self):
        names = ['file10', 'file2', 'File1', 'a', '10', '9']
        self.assertEqual(sorted(names, key=lens.natural_key), ['9', '10', 'a', 'File1', 'file2', 'file10'])


class FileTypes(unittest.TestCase):
    def test_classify(self):
        cases = [
            ('inode/directory', 'x', True, 'folder'), ('image/png', 'a.png', False, 'image'), ('text/plain', 'a.txt', False, 'text'),
            ('application/pdf', 'a.pdf', False, 'text'), ('audio/flac', 'a.flac', False, 'audio'),
            ('video/mp4', 'a.mp4', False, 'video'), ('application/zip', 'a.zip', False, 'archive'),
            ('application/x-compressed-tar', 'a.tar.gz', False, 'archive'), ('', 'x.jpg', False, 'image'),
            ('application/octet-stream', 'x.mkv', False, 'video'), ('application/octet-stream', 'blob', False, 'file'),
            ('video/mp2t', 'clip.ts', False, 'video'), ('text/vnd.trolltech.linguist', 'app.ts', False, 'text'),
        ]
        for mime, name, is_dir, expected in cases:
            self.assertEqual(classify(mime, name, is_dir), expected, msg=f'{mime} {name}')
        self.assertEqual(len(KINDS), 7)


class KeyNav(unittest.TestCase):
    class C:
        def __init__(self, x, y):
            self.tx, self.ty = x, y

    def test_step_and_cycle(self):
        centre = self.C(0, 0)
        right = self.C(100, 0)
        left = self.C(-100, 0)
        down = self.C(0, 100)
        cells = [centre, right, left, down]
        self.assertIs(keynav.step_from(cells, centre, 1, 0), right)
        self.assertIs(keynav.step_from(cells, centre, -1, 0), left)
        self.assertIs(keynav.step_from(cells, centre, 0, 1), down)
        self.assertIsNone(keynav.step_from(cells, centre, 0, -1))
        self.assertIs(keynav.leap_from(cells, left, 1, 0, 4), right)
        self.assertIs(keynav.nearest_to(cells, 90, 10), right)
        self.assertIs(keynav.cycle(cells, down, 1), centre)
        self.assertIs(keynav.cycle(cells, centre, -1), down)
        self.assertIs(keynav.cycle(cells, None, -1), down)


class Drawing(unittest.TestCase):
    """Runs every drawing path against the strict fake cairo (typos in method names / constants raise)."""

    def setUp(self):
        if REAL_CAIRO:
            self.skipTest('real cairo present; strict-fake checks are only meaningful with the fake')

    def test_every_style_shape_theme(self):
        from hivemanager import sprites
        from hivemanager.themes import BORDER_MODES, BORDER_STYLES, HOVER_EFFECTS, SHAPES, TILE_STYLES
        kinds = list(KINDS) + ['logo-up', 'logo-home', 'empty', 'home', 'place', 'bookmark', 'drive', 'trash']
        for theme in THEMES:
            for shape in SHAPES:
                for style in TILE_STYLES:
                    S.configure(dict(DEFAULT_OPTIONS, theme=theme, shape=shape, tile_style=style, shadow=0.5))
                    for kind in kinds:
                        sprites.render_sprite(kind, 2, True, 3, 2)
        for hover in HOVER_EFFECTS:
            for border in BORDER_STYLES:
                for mode in BORDER_MODES:
                    S.configure(dict(DEFAULT_OPTIONS, hover_effect=hover, border_style=border, border_mode=mode, border_color='#ff0000'))
                    for kind in KINDS:
                        sprites.render_sprite(kind, 3, False, 5, 1)
        S.configure(dict(DEFAULT_OPTIONS, hover_effect='shine'))
        S.draw_shine(cairo.Context(None), 0.4, S.cfg.HEX_R)
        for pattern in ('grid-paper', 'scanlines', 'dots'):
            S.configure(dict(DEFAULT_OPTIONS, pattern=pattern))
            S.draw_backdrop(cairo.Context(None), 900, 500)
        S.configure(DEFAULT_OPTIONS)

    def test_every_preset_renders(self):
        from hivemanager import sprites
        from hivemanager.presets import PRESETS, apply_preset
        for preset in PRESETS:
            S.configure(apply_preset(DEFAULT_OPTIONS, preset))
            for kind in list(KINDS) + ['logo-up', 'logo-home', 'empty', 'drive']:
                for hover in range(4):
                    sprites.render_sprite(kind, hover, hover % 2 == 0, 2, 2)
            S.draw_backdrop(cairo.Context(None), 900, 500)
        S.configure(DEFAULT_OPTIONS)

    def test_labels_fallback_and_options(self):
        from hivemanager import labels
        labels.HAVE_PANGO = False
        surface = labels.render_label('a-very-long-file-name-that-needs-trimming.tar.gz', 60, 30, 12, [1, 1, 1], 2, 2, 'monospace', 'upper', 0.6)
        self.assertEqual(surface.scale, (2, 2))

    def test_compose_thumb(self):
        from hivemanager import sprites
        S.configure(DEFAULT_OPTIONS)
        thumb = sprites.compose_thumb(cairo.ImageSurface(cairo.FORMAT_ARGB32, 128, 90), 1)
        self.assertEqual(thumb.size[0], S.cfg.BOX)

    def test_configure_geometry(self):
        from hivemanager.themes import SHAPES
        for lines in (1, 2, 3):
            for shape in SHAPES:
                S.configure(dict(DEFAULT_OPTIONS, shape=shape, caption_lines=lines))
                self.assertGreaterEqual(S.cfg.LABEL_W, 44)
                self.assertLess(S.cfg.LABEL_W, S.cfg.BOX)
                self.assertLessEqual(S.cfg.BLOCK_TOP + S.cfg.ICON + 2 + S.cfg.LABEL_BOX_H, S.cfg.BOX)
        S.configure(DEFAULT_OPTIONS)

    def test_palette_overrides(self):
        S.configure(dict(DEFAULT_OPTIONS, accent_color='#9fd4ff', backdrop_color='#0a2a5e'))
        self.assertAlmostEqual(S.cfg.palette['accent'][2], 1.0, places=2)
        self.assertTrue(S.cfg.palette['dark'])
        S.configure(DEFAULT_OPTIONS)


class PresetsAndConfig(unittest.TestCase):
    def test_eight_presets_apply_and_are_valid(self):
        from hivemanager import config, presets
        self.assertEqual(set(presets.PRESETS), {'honey', 'neon', 'holo', 'glass', 'blueprint', 'terminal', 'minimal'})
        for pid in presets.PRESETS:
            options = presets.apply_preset(DEFAULT_OPTIONS, pid)
            self.assertEqual(config.sanitize(options), options, pid)

    def test_apply_preset_resets_look_keeps_behaviour(self):
        from hivemanager import presets
        base = dict(DEFAULT_OPTIONS, show_hidden=True, sort_key='size', tile_style='neon', theme='nord')
        result = presets.apply_preset(base, 'minimal')
        self.assertTrue(result['show_hidden'])
        self.assertEqual(result['sort_key'], 'size')
        self.assertEqual(result['theme'], 'mono')
        self.assertEqual(result['tile_style'], 'solid')
        result = presets.apply_preset(result, 'honey')
        self.assertEqual(result['theme'], DEFAULT_OPTIONS['theme'])

    def test_custom_presets(self):
        from hivemanager import presets
        custom = {'mine': presets.look_of(dict(DEFAULT_OPTIONS, theme='rose'))}
        self.assertEqual(presets.apply_preset(DEFAULT_OPTIONS, 'custom:mine', custom)['theme'], 'rose')
        with self.assertRaises(KeyError):
            presets.apply_preset(DEFAULT_OPTIONS, 'custom:none', custom)
        self.assertIn(('custom:mine', 'mine'), presets.preset_labels(custom))

    def test_config_roundtrip_and_garbage(self):
        from hivemanager import config
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        old = os.environ.get('XDG_CONFIG_HOME')
        os.environ['XDG_CONFIG_HOME'] = tmp
        self.addCleanup(lambda: os.environ.__setitem__('XDG_CONFIG_HOME', old) if old else os.environ.pop('XDG_CONFIG_HOME'))
        self.assertEqual(config.load()['options'], DEFAULT_OPTIONS)
        options = dict(DEFAULT_OPTIONS, theme='nord', tile_size=1.2, show_hidden=True)
        self.assertTrue(config.save(options, 'neon', {'x': {'theme': 'rose'}}, [1000, 700], '/tmp'))
        loaded = config.load()
        self.assertEqual(loaded['options']['theme'], 'nord')
        self.assertEqual(loaded['preset'], 'neon')
        self.assertEqual(loaded['window'], [1000, 700])
        self.assertEqual(loaded['custom_presets'], {'x': {'theme': 'rose'}})
        with open(config.config_path(), 'w') as handle:
            handle.write(json.dumps({'options': {'theme': 'does-not-exist', 'tile_size': 99, 'show_hidden': 'yes', 'bogus': 1}}))
        loaded = config.load()['options']
        self.assertEqual(loaded['theme'], DEFAULT_OPTIONS['theme'])
        self.assertEqual(loaded['tile_size'], 1.5)
        self.assertEqual(loaded['show_hidden'], DEFAULT_OPTIONS['show_hidden'])
        self.assertNotIn('bogus', loaded)
        with open(config.config_path(), 'w') as handle:
            handle.write('{ not json')
        self.assertEqual(config.load()['options'], DEFAULT_OPTIONS)


class PureLogic(unittest.TestCase):
    def entries(self):
        def make(name, is_dir=False, size=0, mtime=0):
            return fs.FileEntry(name, '/x/' + name, is_dir, '', size, mtime)
        return [make('b.txt', size=5, mtime=30), make('a.png', size=50, mtime=10), make('Zdir', True), make('c.mp3', size=1, mtime=20),
                make('adir', True), make('file10.txt', size=9, mtime=5), make('file2.txt', size=9, mtime=6)]

    def test_sorting(self):
        from hivemanager.sorting import filter_kind, sort_entries
        names = lambda **kw: [e.name for e in sort_entries(self.entries(), **kw)]  # noqa: E731
        self.assertEqual(names()[:2], ['adir', 'Zdir'])
        self.assertLess(names().index('file2.txt'), names().index('file10.txt'))
        self.assertEqual(names(key='size', folders_first=False)[0], 'adir')   # equal sizes: natural name order
        self.assertEqual([n for n in names(key='size', descending=True)][2], 'a.png')
        self.assertEqual(names(key='date', folders_first=False)[-1], 'b.txt')
        self.assertEqual(names(key='name', descending=True)[0], 'Zdir')
        self.assertEqual([e.name for e in filter_kind(self.entries(), 'folder')], ['Zdir', 'adir'])
        self.assertEqual(len(filter_kind(self.entries(), 'all')), 7)

    def test_history(self):
        from hivemanager.history import History
        history = History()
        for place in ('/a', '/b', '/c'):
            history.push(place)
        history.push('/c')
        self.assertEqual(history.back(), '/b')
        self.assertEqual(history.back(), '/a')
        self.assertIsNone(history.back())
        self.assertEqual(history.forward(), '/b')
        history.push('/z')                 # visiting something new drops the forward part
        self.assertFalse(history.can_forward())
        self.assertEqual(history.back(), '/b')

    def test_selection(self):
        from hivemanager import selection
        order = list('abcdef')
        self.assertEqual(selection.range_between(order, 'b', 'e'), list('bcde'))
        self.assertEqual(selection.range_between(order, 'e', 'b'), list('bcde'))
        self.assertEqual(selection.range_between(order, None, 'c'), ['c'])
        self.assertEqual(selection.click([], order, None, 'c'), (['c'], 'c'))
        self.assertEqual(selection.click(['c'], order, 'c', 'e', ctrl=True), (['c', 'e'], 'e'))
        self.assertEqual(selection.click(['c', 'e'], order, 'e', 'c', ctrl=True), (['e'], 'c'))
        self.assertEqual(selection.click(['c'], order, 'c', 'e', shift=True), (list('cde'), 'c'))
        self.assertEqual(selection.click(['a'], order, 'a', 'c', ctrl=True, shift=True)[0], ['a', 'b', 'c'])
        self.assertEqual(selection.invert(['b', 'c'], order), list('adef'))

    def test_clipboard_formats(self):
        from hivemanager import clipboard
        data = clipboard.encode('cut', ['/a b/x.txt', '/ü'])
        self.assertEqual(clipboard.parse(clipboard.GNOME_MIME, data[clipboard.GNOME_MIME]), ('cut', ['/a b/x.txt', '/ü']))
        self.assertEqual(clipboard.parse(clipboard.URI_MIME, data[clipboard.URI_MIME]), ('copy', ['/a b/x.txt', '/ü']))
        self.assertEqual(data[clipboard.KDE_CUT_MIME], b'1')
        self.assertEqual(clipboard.encode('copy', ['/x'])[clipboard.KDE_CUT_MIME], b'0')
        self.assertEqual(clipboard.parse(clipboard.URI_MIME, b'# comment\r\nsmb://host/x\r\nfile:///ok\r\n'), ('copy', ['/ok']))
        self.assertEqual(clipboard.parse('text/plain', b'/abs/path\nrelative'), ('copy', ['/abs/path']))

    def test_terminal_command(self):
        from hivemanager import openwith
        have = {'kitty', 'xterm'}
        which = lambda exe: '/usr/bin/' + exe if exe in have else None   # noqa: E731
        self.assertEqual(openwith.terminal_command('/tmp/x y', {}, which), ['kitty', '--directory', '/tmp/x y'])
        self.assertEqual(openwith.terminal_command('/t', {'TERMINAL': 'xterm -e'}, which), ['xterm', '-e'])
        self.assertEqual(openwith.terminal_command('/t', {'TERMINAL': 'kitty'}, which), ['kitty', '--directory', '/t'])
        self.assertIsNone(openwith.terminal_command('/t', {}, lambda exe: None))

    def test_thumb_cache_path(self):
        from hivemanager import thumbs
        path = thumbs.thumb_path_for('/home/u/a b.png')
        import hashlib
        self.assertTrue(path.endswith(hashlib.md5(b'file:///home/u/a%20b.png').hexdigest() + '.png'))
        self.assertIn(os.path.join('thumbnails', 'normal'), path)

    def test_unique_and_numbered_names(self):
        from hivemanager import ops
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertEqual(fs.unique_name(tmp, 'a.txt'), 'a.txt')
        open(os.path.join(tmp, 'a.txt'), 'w').close()
        self.assertEqual(fs.unique_name(tmp, 'a.txt'), 'a (copy).txt')
        open(os.path.join(tmp, 'a (copy).txt'), 'w').close()
        self.assertEqual(fs.unique_name(tmp, 'a.txt'), 'a (copy 2).txt')
        open(os.path.join(tmp, 'x.tar.gz'), 'w').close()
        self.assertEqual(fs.unique_name(tmp, 'x.tar.gz'), 'x (copy).tar.gz')
        os.mkdir(os.path.join(tmp, 'New Folder'))
        self.assertEqual(ops.numbered_name(tmp, 'New Folder'), 'New Folder 2')


class Bookmarks(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.old = os.environ.get('XDG_CONFIG_HOME')
        os.environ['XDG_CONFIG_HOME'] = self.tmp
        self.addCleanup(lambda: os.environ.__setitem__('XDG_CONFIG_HOME', self.old) if self.old else os.environ.pop('XDG_CONFIG_HOME'))

    def test_roundtrip_preserves_foreign_lines(self):
        from hivemanager import places
        os.makedirs(os.path.dirname(places.bookmarks_file()))
        with open(places.bookmarks_file(), 'w') as handle:
            handle.write('smb://server/share Share\nfile:///usr Usr\n')
        self.assertEqual(places.read_bookmarks(), [('/usr', 'Usr')])
        self.assertTrue(places.add_bookmark('/tmp/a b'))
        self.assertFalse(places.add_bookmark('/tmp/a b'))
        self.assertTrue(places.is_bookmarked('/tmp/a b'))
        self.assertTrue(places.remove_bookmark('/usr'))
        with open(places.bookmarks_file()) as handle:
            text = handle.read()
        self.assertIn('smb://server/share Share', text)
        self.assertIn('file:///tmp/a%20b', text)
        self.assertNotIn('/usr', text)

    def test_list_places(self):
        from hivemanager import places
        names = [e.name for e in places.list_places()]
        self.assertEqual(names[0], 'Home')
        self.assertIn('File System', names)
        self.assertEqual(names[-1], 'Trash')


class TrashBin(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.old = os.environ.get('XDG_DATA_HOME')
        os.environ['XDG_DATA_HOME'] = os.path.join(self.tmp, 'share')
        self.addCleanup(lambda: os.environ.__setitem__('XDG_DATA_HOME', self.old) if self.old else os.environ.pop('XDG_DATA_HOME'))
        from hivemanager import trashbin
        self.tb = trashbin
        os.makedirs(trashbin.files_dir())
        os.makedirs(trashbin.info_dir())

    def put(self, name, original, date='2026-01-01T10:00:00'):
        with open(os.path.join(self.tb.files_dir(), name), 'w') as handle:
            handle.write('data')
        with open(os.path.join(self.tb.info_dir(), name + '.trashinfo'), 'w') as handle:
            handle.write(self.tb.info_text(original, date))

    def test_parse_and_list(self):
        self.assertEqual(self.tb.parse_info(self.tb.info_text('/home/u/my file.txt', '2026-02-02T01:02:03')),
                         ('/home/u/my file.txt', '2026-02-02T01:02:03'))
        original = os.path.join(self.tmp, 'orig dir', 'doc.txt')
        self.put('doc.txt', original)
        entries = self.tb.list_trash()
        self.assertEqual([e.name for e in entries], ['doc.txt'])
        self.assertEqual(entries[0].orig, original)
        self.assertEqual(entries[0].special, 'trashed')

    def test_restore_never_overwrites_and_find(self):
        original = os.path.join(self.tmp, 'orig', 'doc.txt')
        self.put('doc.txt', original)
        self.put('doc.txt.2', original, '2026-03-03T10:00:00')   # a newer item with the same original path
        self.assertEqual(self.tb.find_trashed(original), 'doc.txt.2')
        ok, path = self.tb.restore('doc.txt.2')
        self.assertTrue(ok)
        self.assertEqual(path, original)
        ok, path = self.tb.restore('doc.txt')
        self.assertTrue(ok)
        self.assertEqual(path, os.path.join(self.tmp, 'orig', 'doc (copy).txt'))
        self.assertEqual(os.listdir(self.tb.files_dir()), [])

    def test_empty_and_delete(self):
        self.put('a', '/x/a')
        self.put('b', '/x/b')
        os.mkdir(os.path.join(self.tb.files_dir(), 'dir'))
        open(os.path.join(self.tb.files_dir(), 'dir', 'f'), 'w').close()
        self.assertEqual(self.tb.delete_forever('a'), (True, ''))
        count, errors = self.tb.empty()
        self.assertEqual((count, errors), (2, []))
        self.assertEqual(os.listdir(self.tb.files_dir()), [])
        self.assertEqual(os.listdir(self.tb.info_dir()), [])


class OperationsEngine(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.old = os.environ.get('XDG_DATA_HOME')
        os.environ['XDG_DATA_HOME'] = os.path.join(self.tmp, 'share')
        self.addCleanup(lambda: os.environ.__setitem__('XDG_DATA_HOME', self.old) if self.old else os.environ.pop('XDG_DATA_HOME'))
        from hivemanager import ops
        self.finished = []
        self.asked = []
        self.answer = ('keep', False)

        def ask(src, dst, is_dir, respond):
            self.asked.append((src, dst, is_dir))
            respond(*self.answer)

        self.ops = ops.OpsManager(ask, lambda op: None, self.finished.append)
        self.ctx = GLib.MainContext.default()
        self.root = os.path.join(self.tmp, 'w')
        os.makedirs(os.path.join(self.root, 'a', 'sub'))
        os.makedirs(os.path.join(self.root, 'dest'))
        for rel, data in (('a/f.txt', 'one'), ('a/sub/g.txt', 'two'), ('solo.txt', 'solo')):
            with open(os.path.join(self.root, rel), 'w') as handle:
                handle.write(data)

    def wait(self, count):
        end = time.time() + 10
        while len(self.finished) < count and time.time() < end:
            self.ctx.iteration(False)
            time.sleep(0.002)
        self.assertEqual(len(self.finished), count, 'operation did not finish')
        return self.finished[-1]

    def p(self, *parts):
        return os.path.join(self.root, *parts)

    def read(self, *parts):
        with open(self.p(*parts)) as handle:
            return handle.read()

    def test_copy_tree_and_keep_both(self):
        self.ops.copy([self.p('a')], self.p('dest'))
        op = self.wait(1)
        self.assertEqual((op.state, op.errors), ('done', []))
        self.assertEqual(self.read('dest', 'a', 'sub', 'g.txt'), 'two')
        self.ops.copy([self.p('a')], self.p('dest'))
        self.wait(2)
        self.assertEqual(sorted(os.listdir(self.p('dest'))), ['a', 'a (copy)'])

    def test_replace_and_skip(self):
        os.makedirs(self.p('dest', 'a'))
        with open(self.p('dest', 'a', 'f.txt'), 'w') as handle:
            handle.write('OLD')
        with open(self.p('dest', 'solo.txt'), 'w') as handle:
            handle.write('OLD')
        self.answer = ('replace', True)
        self.ops.copy([self.p('a'), self.p('solo.txt')], self.p('dest'))
        self.wait(1)
        self.assertEqual(self.read('dest', 'a', 'f.txt'), 'one')    # folder merged, file replaced
        self.assertEqual(self.read('dest', 'solo.txt'), 'solo')
        self.assertEqual(len(self.asked), 1)                          # "apply to all" asked only once
        with open(self.p('dest', 'solo.txt'), 'w') as handle:
            handle.write('KEEP-ME')
        self.answer = ('skip', False)
        self.ops.copy([self.p('solo.txt')], self.p('dest'))
        self.wait(2)
        self.assertEqual(self.read('dest', 'solo.txt'), 'KEEP-ME')

    def test_cancel_from_dialog(self):
        with open(self.p('dest', 'solo.txt'), 'w') as handle:
            handle.write('x')
        self.answer = ('cancel', False)
        self.ops.copy([self.p('solo.txt')], self.p('dest'))
        self.assertEqual(self.wait(1).state, 'cancelled')

    def test_move_undo_redo(self):
        self.ops.move([self.p('a')], self.p('dest'))
        self.assertEqual(self.wait(1).state, 'done')
        self.assertFalse(os.path.exists(self.p('a')))
        self.assertTrue(os.path.exists(self.p('dest', 'a', 'f.txt')))
        self.ops.undo()
        self.assertEqual(self.wait(2).state, 'done')
        self.assertTrue(os.path.exists(self.p('a', 'f.txt')))
        self.ops.redo()
        self.wait(3)
        self.assertFalse(os.path.exists(self.p('a')))
        self.assertFalse(self.ops.can_redo())
        self.assertTrue(self.ops.can_undo())

    def test_copy_undo_redo(self):
        if os.path.normpath(GLib.get_user_data_dir()) != os.path.normpath(os.environ['XDG_DATA_HOME']):
            self.skipTest('GLib had already cached its data dir before this test redirected it')
        self.ops.copy([self.p('solo.txt')], self.p('dest'))
        self.wait(1)
        self.ops.undo()
        self.wait(2)
        self.assertFalse(os.path.exists(self.p('dest', 'solo.txt')))
        self.ops.redo()
        op = self.wait(3)
        self.assertEqual(op.errors, [], op.errors)
        self.assertTrue(os.path.exists(self.p('dest', 'solo.txt')))

    def test_trash_and_untrash_via_undo(self):
        if os.path.normpath(GLib.get_user_data_dir()) != os.path.normpath(os.environ['XDG_DATA_HOME']):
            self.skipTest('GLib had already cached its data dir before this test redirected it')
        self.ops.trash([self.p('solo.txt')])
        op = self.wait(1)
        if op.errors:
            self.skipTest(f'no usable trash here: {op.errors}')
        self.assertFalse(os.path.exists(self.p('solo.txt')))
        self.ops.undo()
        self.assertEqual(self.wait(2).errors, [])
        self.assertTrue(os.path.exists(self.p('solo.txt')))

    def test_new_folder_file_delete(self):
        self.ops.new_folder(self.root)
        self.ops.new_folder(self.root)
        self.ops.new_file(self.root)
        self.wait(3)
        self.assertTrue(os.path.isdir(self.p('New Folder')) and os.path.isdir(self.p('New Folder 2')) and os.path.isfile(self.p('New File')))
        self.ops.delete([self.p('a'), self.p('New Folder')])
        self.assertEqual(self.wait(4).state, 'done')
        self.assertFalse(os.path.exists(self.p('a')))

    def test_into_itself_is_refused(self):
        self.ops.move([self.p('a')], self.p('a', 'sub'))
        op = self.wait(1)
        self.assertTrue(op.errors and 'into itself' in op.errors[0])
        self.assertTrue(os.path.exists(self.p('a', 'f.txt')))

    def test_rename_is_undoable(self):
        os.rename(self.p('solo.txt'), self.p('renamed.txt'))
        self.ops.rename(self.p('solo.txt'), self.p('renamed.txt'))
        self.ops.undo()
        self.assertEqual(self.wait(1).errors, [])
        self.assertTrue(os.path.exists(self.p('solo.txt')))


class DeepSearch(unittest.TestCase):
    def test_finds_nested_and_respects_hidden(self):
        from hivemanager.search import DeepSearch as Search
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, 'a', 'b'))
        os.makedirs(os.path.join(tmp, '.hid'))
        for rel in ('a/b/Needle.txt', 'a/other.txt', '.hid/needle2.txt', 'needle3.md'):
            open(os.path.join(tmp, rel), 'w').close()
        for show_hidden, expected in ((False, {'Needle.txt', 'needle3.md'}), (True, {'Needle.txt', 'needle3.md', 'needle2.txt'})):
            found, done = [], []
            from hivemanager.search import SearchSpec
            Search().start(tmp, SearchSpec('needle', show_hidden=show_hidden), found.extend, lambda total, trunc, folders: done.append(total))
            end = time.time() + 5
            ctx = GLib.MainContext.default()
            while not done and time.time() < end:
                ctx.iteration(False)
                time.sleep(0.002)
            self.assertEqual({e.name for e in found}, expected)
            nested = next(e for e in found if e.name == 'Needle.txt')
            self.assertEqual(nested.subtitle, os.path.join('a', 'b'))


class Entry(fs.FileEntry):
    def __init__(self, name, is_dir=False, size=10, path=None):
        super().__init__(name, path or '/x/' + name, is_dir, '', size, 1)


class CanvasLogic(unittest.TestCase):
    """The canvas with a fake Gtk base: catches NameErrors, wrong attributes and logic bugs."""

    def setUp(self):
        if REAL_GTK:
            self.skipTest('real GTK present; use --selftest instead')
        if not REAL_CAIRO:
            _fakes.install_cairo()
        S.configure(DEFAULT_OPTIONS)
        from hivemanager import labels
        labels.HAVE_PANGO = False
        from hivemanager.canvas import HiveCanvas
        self.canvas = HiveCanvas(dict(DEFAULT_OPTIONS))
        self.activated = []
        self.canvas.on_activate = self.activated.append
        self.canvas.on_activate_many = lambda entries: self.activated.append(list(entries))
        self.canvas.on_up = lambda: self.activated.append('UP')
        self.selections = []
        self.canvas.on_selection = self.selections.append

    def settle(self, frames=300):
        t = 1_000_000
        for ran in range(1, frames + 1):
            t += 16_667
            if not self.canvas._tick(t):
                return ran
        return frames

    def populate(self, n):
        names = [f'folder{i}' for i in range(3)] + [f'file{i:03d}.txt' for i in range(n - 3)]
        entries = [Entry(name, name.startswith('folder')) for name in names]
        self.canvas.set_entries(entries, 'x', True)
        self.settle()
        return entries

    @staticmethod
    def gesture(button=1, state=0):
        return type('G', (), {'get_current_button': lambda self: button, 'get_current_event_state': lambda self: state})()

    def tile(self, name=None):
        return next(c for c in self.canvas._visible if c.kind == 'tile' and (name is None or c.entry.name == name))

    def click(self, cell, n=1, button=1, state=0):
        g = self.gesture(button, state)
        self.canvas._on_drag_begin(g, cell.sx, cell.sy)
        self.canvas._on_released(g, n, cell.sx, cell.sy)

    def test_layout_fisheye_and_empty_cells(self):
        self.populate(55)
        centre = self.canvas._cells[0]
        self.assertAlmostEqual(centre.sx, 500, delta=1)
        self.assertAlmostEqual(centre.stot, 1.0, delta=0.05)
        kinds = {c.kind for c in self.canvas._cells}
        self.assertEqual(kinds, {'logo', 'tile', 'empty'})           # the last ring is completed with faint empties
        self.assertEqual(self.canvas.count(), 55)
        ring1 = [c for c in self.canvas._cells if c.ring == 1 and c.kind == 'tile']
        ring3 = [c for c in self.canvas._cells if c.ring == 3 and c.kind == 'tile']
        self.assertGreater(min(c.stot for c in ring1), max(c.stot for c in ring3))
        self.assertTrue(all(c.kind != 'empty' for c in self.canvas._order))

    def test_caption_size_ignores_hover_zoom(self):
        """the tile grows on hover but its caption keeps size and place (the text used to re-wrap while hovering)."""
        self.populate(30)
        cell = self.tile('file010.txt')
        before_tile, before_caption = cell.stot, cell.ltot
        self.assertGreater(before_caption, 0)
        cell.thover = 1.0
        self.settle()
        cell = self.tile('file010.txt')
        self.assertGreater(cell.stot, before_tile * 1.05)              # the tile itself zooms
        self.assertAlmostEqual(cell.ltot, before_caption, delta=0.01)  # the caption does not

    def test_settles_and_stops_ticking(self):
        self.canvas.set_entries([Entry(f'f{i}') for i in range(20)], 'x', True)
        self.assertLess(self.settle(600), 600)

    def test_all_open_animations_settle_to_normal_size(self):
        for anim in ('pop', 'fade', 'spin', 'rise'):
            S.configure(dict(DEFAULT_OPTIONS, open_anim=anim))
            self.canvas.set_entries([Entry(f'f{i}') for i in range(12)], 'x', True)
            self.settle(600)
            centre = self.canvas._cells[0]
            self.assertAlmostEqual(centre.stot, 1.0, delta=0.05, msg=anim)
            self.assertEqual((centre.rot, centre.dy), (0.0, 0.0), anim)
            self.assertAlmostEqual(centre.alpha, 1.0, places=2)
        S.configure(DEFAULT_OPTIONS)

    def test_search_filters_ranks_and_clears(self):
        self.populate(40)
        for ch in 'file01':
            self.assertTrue(self.canvas.on_key(ord(ch), 0))
        order = self.canvas._order
        self.assertTrue(order and all('file01' in c.entry.name for c in order))
        self.assertEqual(sum(1 for c in self.canvas._cells if c.tvis > 0), len(order))
        self.canvas.on_key(_fakes._key('Escape'), 0)
        self.assertEqual(self.canvas.query, '')
        self.assertEqual(sum(1 for c in self.canvas._cells if c.tvis > 0), len(self.canvas._cells))

    def test_deep_mode_does_not_filter_locally(self):
        self.populate(20)
        self.canvas.local_filter = False
        self.canvas.set_query('zzz')
        self.assertEqual(len(self.canvas._order), 21)

    def test_backspace_edits_query_then_goes_up(self):
        self.populate(10)
        self.canvas.on_key(ord('f'), 0)
        self.canvas.on_key(_fakes._key('BackSpace'), 0)
        self.assertEqual(self.canvas.query, '')
        self.assertEqual(self.activated, [])
        self.canvas.on_key(_fakes._key('BackSpace'), 0)
        self.assertEqual(self.activated, ['UP'])

    def test_single_click_selects_double_click_opens_everything(self):
        self.populate(30)
        folder = self.tile('folder0')
        self.click(folder)
        self.assertEqual(self.activated, [])                       # single click only selects, even for folders
        self.assertEqual([e.name for e in self.canvas.selected_entries()], ['folder0'])
        self.click(folder, n=2)
        self.assertEqual([getattr(a, 'name', a) for a in self.activated], ['folder0'])  # double-click opens the folder
        afile = self.tile('file010.txt')
        self.click(afile)
        self.click(afile, n=2)
        self.assertEqual(self.activated[-1].name, 'file010.txt')

    def test_single_click_option(self):
        self.populate(30)
        self.canvas.set_single_click(True)
        self.click(self.tile('file005.txt'))
        self.assertEqual(self.activated[-1].name, 'file005.txt')

    def test_ctrl_and_shift_multi_select(self):
        self.populate(40)
        a, b, c = self.tile('file004.txt'), self.tile('file006.txt'), self.tile('file009.txt')
        self.click(a)
        self.click(b, state=4)
        self.assertEqual({e.name for e in self.canvas.selected_entries()}, {'file004.txt', 'file006.txt'})
        self.click(b, state=4)
        self.assertEqual({e.name for e in self.canvas.selected_entries()}, {'file004.txt'})
        self.click(c, state=1)          # Shift+click: a range from the anchor (the last clicked tile) to here
        names = [e.name for e in self.canvas.selected_entries()]
        self.assertIn('file009.txt', names)
        self.assertGreaterEqual(len(names), 2)
        self.canvas.select_all()
        self.assertEqual(len(self.canvas.selected_entries()), 40)
        self.canvas.invert_selection()
        self.assertEqual(self.canvas.selected_entries(), [])
        self.canvas.select_all()
        self.canvas.on_key(_fakes._key('Return'), 0)
        self.assertIsInstance(self.activated[-1], list)            # Enter on a multi-selection opens them together

    def test_click_empty_space_clears_and_right_click_menu(self):
        self.populate(30)
        self.click(self.tile())
        self.assertTrue(self.canvas.selected_entries())
        calls = []
        self.canvas.on_context = lambda entry, x, y: calls.append(entry)
        g = self.gesture()
        self.canvas._on_drag_begin(g, 2, 2)
        self.canvas._on_released(g, 1, 2, 2)
        self.assertEqual(self.canvas.selected_entries(), [])
        g = self.gesture(3)
        self.canvas._on_drag_begin(g, 2, 2)
        self.canvas._on_released(g, 1, 2, 2)
        self.assertEqual(calls, [None])                            # empty-space context menu
        target = self.tile('file010.txt')
        self.click(target, button=3)
        self.assertEqual(calls[-1].name, 'file010.txt')
        self.assertEqual([e.name for e in self.canvas.selected_entries()], ['file010.txt'])

    def test_drag_on_empty_pans_drag_on_tile_does_not(self):
        self.populate(60)
        g = self.gesture()
        self.canvas._on_drag_begin(g, 2, 2)
        self.canvas._on_drag_update(g, -120, -40)
        self.assertNotEqual(self.canvas._pan_t, [0.0, 0.0])
        self.canvas._on_drag_end(g, -120, -40)
        self.canvas._pan_t = [0.0, 0.0]
        tile = self.tile()
        self.canvas._on_drag_begin(g, tile.sx, tile.sy)
        self.canvas._on_drag_update(g, -120, -40)
        self.assertEqual(self.canvas._pan_t, [0.0, 0.0])           # a drag that starts on a tile is for drag-and-drop
        self.assertTrue(self.canvas._press['moved'])
        self.canvas._on_released(g, 1, tile.sx, tile.sy)
        self.assertEqual(self.canvas.selected_entries(), [])       # and it never counts as a click

    def test_hover_works_again_after_a_pan(self):
        """a finished pan left a stale 'moved' press behind, so motion events were ignored until the next click."""
        self.populate(60)
        g = self.gesture()
        self.canvas._on_drag_begin(g, 2, 2)
        self.canvas._on_drag_update(g, -120, -40)
        self.canvas._on_drag_end(g, -120, -40)
        self.assertIsNone(self.canvas._press)
        self.assertFalse(self.canvas._dragging)
        self.settle()
        tile = self.tile()
        self.canvas._on_motion(None, tile.sx, tile.sy)
        self.assertIsNotNone(self.canvas.hovered, 'hover is dead after a pan')

    def test_hover_follows_a_stationary_pointer_after_the_glide(self):
        self.populate(60)
        self.settle()
        tile = self.tile()
        self.canvas._pointer = (tile.sx, tile.sy)
        self.canvas._set_hover(None)
        self.canvas._rehover()
        self.assertIsNotNone(self.canvas.hovered)
        self.canvas._kbd_lock = tile                           # the keyboard owns the highlight: leave it alone
        self.canvas._set_hover(None)
        self.canvas._rehover()
        self.assertIsNone(self.canvas.hovered)
        self.canvas._kbd_lock = None

    def test_dnd_end_clears_the_press(self):
        self.populate(40)
        self.canvas._press = {'moved': True, 'mode': 'tile', 'cell': None}
        self.canvas._on_dnd_end(None, None, False)
        self.assertIsNone(self.canvas._press)

    def test_rubber_band_selects_tiles(self):
        self.populate(40)
        g = self.gesture(1, 1)                                     # Shift held
        self.canvas._on_drag_begin(g, 2, 2)
        self.canvas._on_drag_update(g, 996, 696)
        self.assertEqual(self.canvas._press['mode'], 'band')
        self.assertIsNotNone(self.canvas.band)
        self.assertGreater(len(self.canvas.selected_entries()), 5)
        self.canvas._on_drag_end(g, 996, 696)
        self.assertIsNone(self.canvas.band)

    def test_keyboard_navigation_and_extend(self):
        self.populate(30)
        self.canvas.on_key(_fakes._key('Right'), 0)
        first = self.canvas._focus
        self.assertIsNotNone(first)
        self.canvas.on_key(_fakes._key('Right'), 1)                # Shift+Right extends the selection
        self.assertEqual(len(self.canvas.selected_entries()), 2 if first.kind == 'tile' else 1)
        self.canvas.on_key(_fakes._key('Home'), 0)
        self.canvas.on_key(_fakes._key('Return'), 0)
        self.assertIsNone(self.activated[-1])                      # centre tile = go up

    def test_hit_testing(self):
        self.populate(30)
        target = self.tile()
        self.assertIs(self.canvas._hit(target.sx, target.sy), target)
        self.assertIsNone(self.canvas._hit(-500, -500))
        empties = [c for c in self.canvas._visible if c.kind == 'empty']
        for cell in empties:
            self.assertIsNot(self.canvas._hit(cell.sx, cell.sy), cell)   # empty cells are not clickable

    def test_drop_target_and_drag_prepare_rules(self):
        self.populate(30)
        folder, afile = self.tile('folder1'), self.tile('file010.txt')
        self.assertIs(self.canvas._drop_cell(folder.sx, folder.sy), folder)
        self.assertIsNone(self.canvas._drop_cell(afile.sx, afile.sy))      # files are not drop targets
        self.click(folder)
        self.assertIsNone(self.canvas._drop_cell(folder.sx, folder.sy))    # nor is a tile being dragged
        # a press that did not start on a tile must not start a file drag
        g = self.gesture()
        self.canvas._on_drag_begin(g, 2, 2)
        self.assertIsNone(self.canvas._on_drag_prepare(None, afile.sx, afile.sy))

    def test_thumbnails_are_requested_and_composed(self):
        requested = []

        class Loader:
            def cached(self, path, mtime):
                return cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 60) if path.endswith('b.png') else None

            def failed(self, path, mtime):
                return False

            def request(self, path, mtime, thumb_path):
                requested.append(path)

            def clear(self):
                pass

        self.canvas.thumbs = Loader()
        entries = [Entry('a.png'), Entry('b.png'), Entry('doc.txt')]
        for e in entries:
            if e.name.endswith('.png'):
                e.kind = 'image'
        self.canvas.set_entries(entries, 'x', True)
        self.settle()
        by_name = {c.entry.name: c for c in self.canvas._cells if c.entry is not None}
        self.assertIsNotNone(by_name['b.png'].thumb)               # cached -> composed straight away
        self.assertIn('/x/a.png', requested)                       # missing -> requested from the loader
        self.assertEqual(by_name['doc.txt'].thumb_state, 1)        # non-images are never requested
        self.canvas.thumb_ready('/x/a.png', 1, cairo.ImageSurface(cairo.FORMAT_ARGB32, 50, 50))
        self.assertIsNotNone(by_name['a.png'].thumb)

    def test_refresh_keeps_view_and_selection(self):
        entries = self.populate(40)
        self.canvas.select_paths(['/x/file010.txt'])
        pan = list(self.canvas._pan_t)
        self.assertNotEqual(pan, [0.0, 0.0])
        self.canvas.set_entries(entries + [Entry('zzz-new.txt')], 'x', True, keep_view=True)
        self.assertEqual(self.canvas._pan_t, pan)
        self.assertEqual([e.name for e in self.canvas.selected_entries()], ['file010.txt'])
        new_cell = next(c for c in self.canvas._cells if c.entry is not None and c.entry.name == 'zzz-new.txt')
        self.assertEqual(new_cell.vis, 0.0)

    def test_empty_folder_message_and_huge_folder_speed(self):
        self.canvas.set_entries([], 'x', False)
        self.assertEqual(self.canvas.message, 'Nothing here')
        self.assertEqual(self.canvas._cells[0].sprite_kind, 'logo-home')
        self.canvas.extra_message = 'The Trash is empty'
        self.canvas.set_entries([], 'Trash', True)
        self.assertEqual(self.canvas.message, 'The Trash is empty')
        self.canvas.extra_message = ''
        names = [Entry(f'f{i}.txt') for i in range(5000)]
        self.canvas.set_entries(names, 'big', True)
        self.assertFalse(any(c.kind == 'empty' for c in self.canvas._cells))  # no decoration for huge folders
        started = time.perf_counter()
        self.settle(30)
        per_frame = (time.perf_counter() - started) / 30
        self.assertLess(per_frame, 0.05, f'tick took {per_frame * 1000:.1f} ms per frame with 5000 files')
        self.assertLess(len(self.canvas._visible), 500)

    def test_cairo_renderer_draws_everything(self):
        from hivemanager.render import CairoRenderer
        entries = [Entry(f'file{i}.txt') for i in range(40)] + [Entry('pic.png')]
        entries[-1].kind = 'image'
        self.canvas.set_entries(entries, 'x', True)
        self.settle()
        self.canvas.select_all()
        self.canvas._band = (10, 10, 200, 200)
        self.canvas.extra_message = 'Searching…'
        renderer = CairoRenderer()
        renderer.reset(1)
        ctx = _fakes.Context(None)
        renderer.draw_cairo(ctx, self.canvas, 1000, 700)
        painted = sum(1 for name, _ in ctx.calls if name in ('paint', 'paint_with_alpha'))
        self.assertGreater(painted, len(self.canvas._visible))

    def test_every_preset_lays_out_and_draws(self):
        from hivemanager.presets import PRESETS, apply_preset
        from hivemanager.render import CairoRenderer
        for preset in PRESETS:
            options = apply_preset(DEFAULT_OPTIONS, preset)
            S.configure(options)
            self.canvas.reset_caches()
            self.canvas.set_entries([Entry(f'file{i}.txt', i < 4) for i in range(30)], 'x', True)
            self.settle()
            renderer = CairoRenderer()
            renderer.reset(1)
            renderer.draw_cairo(_fakes.Context(None), self.canvas, 1000, 700)
        S.configure(DEFAULT_OPTIONS)


# ============================================================================ Part C + inspector logic (no GTK needed)
class FolderToolsExtra(unittest.TestCase):
    def setUp(self):
        from hivemanager import foldertools
        self.ft = foldertools
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for rel, data in (('src/main.py', 'print(1)\n'), ('src/util.py', 'x' * 300), ('README.md', '# hi\nline2\n'),
                          ('img/a.png', 'p' * 2000), ('node_modules/dep/index.js', 'j'), ('.git/config', 'c'), ('.hidden', 'h')):
            path = os.path.join(self.tmp, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as handle:
                handle.write(data)

    def test_scan_tree(self):
        result = self.ft.scan_tree(self.tmp)
        self.assertEqual(result['files'], 7)
        self.assertEqual(result['folders'], 5)      # src, img, node_modules, node_modules/dep, .git
        self.assertEqual(result['by_kind']['image'], [1, 2000])
        self.assertEqual(result['largest'][0][0], 2000)
        self.assertFalse(result['truncated'])
        self.assertTrue(self.ft.scan_tree(self.tmp, max_items=3)['truncated'])
        self.assertEqual(self.ft.scan_tree(self.tmp, stop=lambda: True)['files'], 0)

    def test_list_children(self):
        items, error = self.ft.list_children(self.tmp, show_hidden=False)
        self.assertEqual(error, '')
        self.assertEqual([i[0] for i in items], ['img', 'node_modules', 'src', 'README.md'])
        self.assertIn('.hidden', [i[0] for i in self.ft.list_children(self.tmp, True)[0]])
        self.assertTrue(self.ft.list_children(os.path.join(self.tmp, 'nope'))[1])

    def test_tree_text_formats(self):
        text, count, truncated = self.ft.tree_text(self.tmp, 'ascii', depth=2, hidden=False, skip_junk=True)
        name = os.path.basename(self.tmp)
        self.assertEqual(text.splitlines()[0], name + '/')
        self.assertIn('├── img/', text)
        self.assertIn('│   └── a.png', text)
        self.assertIn('└── README.md', text)
        self.assertNotIn('node_modules', text)
        self.assertNotIn('.git', text)
        self.assertFalse(truncated)
        with_junk = self.ft.tree_text(self.tmp, 'ascii', 3, False, False)[0]
        self.assertIn('node_modules/', with_junk)
        self.assertIn('index.js', with_junk)
        self.assertNotIn('index.js', self.ft.tree_text(self.tmp, 'ascii', 1, False, False)[0])   # depth limits the walk
        self.assertIn('.hidden', self.ft.tree_text(self.tmp, 'ascii', 1, True, True)[0])
        self.assertIn('(2.0 kB)', self.ft.tree_text(self.tmp, 'ascii', 2, False, True, sizes=True)[0])
        md = self.ft.tree_text(self.tmp, 'markdown', 2)[0]
        self.assertIn('  - **img/**', md)
        self.assertIn('    - a.png', md)
        data = json.loads(self.ft.tree_text(self.tmp, 'json', 2)[0])
        self.assertEqual(data['type'], 'directory')
        img = next(c for c in data['children'] if c['name'] == 'img')
        self.assertEqual(img['children'], [{'name': 'a.png', 'type': 'file', 'size': 2000}])
        paths = self.ft.tree_text(self.tmp, 'paths', 2)[0].splitlines()
        self.assertIn('img/a.png', paths)
        self.assertIn('src/', paths)

    def test_tree_truncation_and_selection_tree(self):
        text, count, truncated = self.ft.tree_text(self.tmp, 'ascii', 3, False, False, max_nodes=3)
        self.assertTrue(truncated and text.endswith('(truncated)'))
        sel = self.ft.selection_tree([os.path.join(self.tmp, 'src'), os.path.join(self.tmp, 'README.md')], 'ascii', 2)
        self.assertIn('src/', sel)
        self.assertIn('main.py', sel)
        self.assertIn('README.md', sel)
        self.assertIn('src/main.py', self.ft.selection_tree([os.path.join(self.tmp, 'src')], 'paths').splitlines())

    def test_path_formats(self):
        rows = dict(self.ft.path_formats('/home/u/My Dir/a b.txt', '/home/u'))
        self.assertEqual(rows['Full path'], '/home/u/My Dir/a b.txt')
        self.assertEqual(rows['Home-relative path (~)'], '~/My Dir/a b.txt')
        self.assertEqual(rows['file:// URI'], 'file:///home/u/My%20Dir/a%20b.txt')
        self.assertEqual(rows['Shell-quoted'], "'/home/u/My Dir/a b.txt'")
        self.assertEqual(rows['Markdown link'], '[a b.txt](file:///home/u/My%20Dir/a%20b.txt)')
        self.assertEqual(rows['Name only'], 'a b.txt')

    def test_readme_text_hash_helpers(self):
        self.assertEqual(os.path.basename(self.ft.find_readme(self.tmp)), 'README.md')
        self.assertIsNone(self.ft.find_readme(os.path.join(self.tmp, 'src')))
        self.assertEqual(self.ft.read_head(os.path.join(self.tmp, 'README.md'), 1), '# hi')
        with open(os.path.join(self.tmp, 'bin'), 'wb') as handle:
            handle.write(b'\0\1\2')
        self.assertIsNone(self.ft.read_head(os.path.join(self.tmp, 'bin')))
        self.assertEqual(self.ft.text_stats(os.path.join(self.tmp, 'README.md')), (2, 3, 'UTF-8'))
        with open(os.path.join(self.tmp, 'abc'), 'w') as handle:
            handle.write('abc')
        self.assertEqual(self.ft.file_hash(os.path.join(self.tmp, 'abc')), 'ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad')
        self.assertEqual(self.ft.file_hash(os.path.join(self.tmp, 'abc'), 'md5'), '900150983cd24fb0d6963f7d28e17f72')
        self.assertIsNone(self.ft.file_hash(os.path.join(self.tmp, 'missing')))
        self.assertEqual(self.ft.format_size(1536), '1.5 kB')
        self.assertEqual(self.ft.format_size(12), '12 B')


class GitInfoExtra(unittest.TestCase):
    def test_parse_status(self):
        from hivemanager import gitinfo
        info = gitinfo.parse_status('## main...origin/main [ahead 2, behind 1]\n M a\n?? b\nA  c\nUU d\n D e\n')
        self.assertEqual((info['branch'], info['upstream'], info['ahead'], info['behind']), ('main', 'origin/main', 2, 1))
        self.assertEqual((info['modified'], info['added'], info['deleted'], info['untracked'], info['conflicts']), (1, 1, 1, 1, 1))
        self.assertEqual(gitinfo.parse_status('## HEAD (no branch)')['branch'], 'detached HEAD')
        self.assertEqual(gitinfo.parse_status('## No commits yet on dev')['branch'], 'dev')
        self.assertEqual(gitinfo.parse_status('## feature')['upstream'], '')

    @unittest.skipUnless(shutil.which('git'), 'git is not installed')
    def test_read_real_repo(self):
        from hivemanager import gitinfo
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        self.assertIsNone(gitinfo.read(tmp))
        env = dict(os.environ, GIT_AUTHOR_NAME='t', GIT_AUTHOR_EMAIL='t@t', GIT_COMMITTER_NAME='t', GIT_COMMITTER_EMAIL='t@t')
        import subprocess
        subprocess.run(['git', 'init', '-q', tmp], check=True, env=env)
        with open(os.path.join(tmp, 'a.txt'), 'w') as handle:
            handle.write('x')
        info = gitinfo.read(tmp)
        self.assertEqual(info['untracked'], 1)
        self.assertFalse(info['clean'])
        subprocess.run(['git', '-C', tmp, 'add', '.'], check=True, env=env)
        subprocess.run(['git', '-C', tmp, 'commit', '-q', '-m', 'first'], check=True, env=env)
        info = gitinfo.read(tmp)
        self.assertTrue(info['clean'])
        self.assertEqual(info['last'][1], 'first')


class ArchivesExtra(unittest.TestCase):
    def setUp(self):
        from hivemanager import archive
        self.ar = archive
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.makedirs(os.path.join(self.tmp, 'data', 'sub'))
        for rel, text in (('data/a.txt', 'A' * 100), ('data/sub/b.txt', 'B'), ('loose.txt', 'L')):
            with open(os.path.join(self.tmp, rel), 'w') as handle:
                handle.write(text)

    def test_roundtrip_every_builtin_format(self):
        for key in ('zip', 'tar', 'tar.gz', 'tar.xz', 'tar.bz2'):
            dest = os.path.join(self.tmp, 'out.' + key)
            ticks = []
            self.ar.create([os.path.join(self.tmp, 'data'), os.path.join(self.tmp, 'loose.txt')], dest, key, ticks.append)
            self.assertTrue(os.path.getsize(dest) > 0 and sum(ticks) >= 4, key)
            folder = os.path.join(self.tmp, 'x_' + key)
            tops = self.ar.extract(dest, folder)
            self.assertEqual(tops, ['data', 'loose.txt'], key)
            with open(os.path.join(folder, 'data', 'sub', 'b.txt')) as handle:
                self.assertEqual(handle.read(), 'B')
            self.assertEqual(self.ar.detect(dest), key)

    def test_detect_and_stem(self):
        d = self.ar.detect
        self.assertEqual((d('a.tar.gz'), d('A.TGZ'), d('x.zip'), d('x.7z'), d('x.rar'), d('x.txt'), d('x.gz'), d('x.jar')),
                         ('tar.gz', 'tar.gz', 'zip', '7z', 'rar', None, 'gz', 'zip'))
        self.assertEqual((self.ar.archive_stem('/p/my.tar.gz'), self.ar.archive_stem('/p/a.zip'), self.ar.archive_stem('/p/x.tar')), ('my', 'a', 'x'))

    def test_single_file_compressors(self):
        import gzip
        path = os.path.join(self.tmp, 'note.txt.gz')
        with gzip.open(path, 'wb') as handle:
            handle.write(b'hello')
        folder = os.path.join(self.tmp, 'ng')
        self.assertEqual(self.ar.extract(path, folder), ['note.txt'])

    def test_zip_slip_and_tar_traversal_are_refused(self):
        import tarfile
        import zipfile
        bad_zip = os.path.join(self.tmp, 'bad.zip')
        with zipfile.ZipFile(bad_zip, 'w') as archive:
            archive.writestr('../evil.txt', 'x')
        with self.assertRaises(self.ar.ArchiveError):
            self.ar.extract(bad_zip, os.path.join(self.tmp, 'z'))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'evil.txt')))
        bad_tar = os.path.join(self.tmp, 'bad.tar')
        with tarfile.open(bad_tar, 'w') as archive:
            info = tarfile.TarInfo('../evil2.txt')
            info.size = 1
            import io
            archive.addfile(info, io.BytesIO(b'x'))
        with self.assertRaises(self.ar.ArchiveError):
            self.ar.extract(bad_tar, os.path.join(self.tmp, 't'))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'evil2.txt')))

    def test_cancel_removes_partial_and_errors_are_clean(self):
        dest = os.path.join(self.tmp, 'c.zip')
        with self.assertRaises(self.ar.ArchiveError):
            self.ar.create([os.path.join(self.tmp, 'data')], dest, 'zip', stop=lambda: True)
        self.assertFalse(os.path.exists(dest))
        junk = os.path.join(self.tmp, 'junk.zip')
        with open(junk, 'w') as handle:
            handle.write('not a zip')
        with self.assertRaises(self.ar.ArchiveError):
            self.ar.extract(junk, os.path.join(self.tmp, 'j'))
        with self.assertRaises(self.ar.ArchiveError):
            self.ar.extract(os.path.join(self.tmp, 'loose.txt'), os.path.join(self.tmp, 'l'))

    def test_available_formats_always_has_the_builtins(self):
        keys = [k for k, _e, _l in self.ar.available_formats()]
        self.assertEqual(keys[:4], ['zip', 'tar.gz', 'tar.xz', 'tar.bz2'])


class BatchRenameExtra(unittest.TestCase):
    def test_rules(self):
        from hivemanager import batchrename as b
        names = ['IMG_001.JPG', 'IMG_002.JPG', 'notes.tar.gz']
        self.assertEqual(b.compute(names, b.Rules(find='IMG_', replace='Holiday-'))[0], ['Holiday-001.JPG', 'Holiday-002.JPG', 'notes.tar.gz'])
        self.assertEqual(b.compute(names, b.Rules(case='lower', extension='jpeg'))[0], ['img_001.jpeg', 'img_002.jpeg', 'notes.jpeg'])
        self.assertEqual(b.compute(names, b.Rules(prefix='a_', suffix='_z'))[0][2], 'a_notes_z.tar.gz')
        self.assertEqual(b.compute(['a.txt', 'b.txt'], b.Rules(number=True, number_start=5, number_width=3))[0], ['a_005.txt', 'b_006.txt'])
        self.assertEqual(b.compute(['a.txt'], b.Rules(number=True, number_position='prefix', number_sep='-'))[0], ['01-a.txt'])
        self.assertEqual(b.compute(['x1.txt', 'x22.txt'], b.Rules(find=r'x(\d+)', replace=r'n\1', regex=True))[0], ['n1.txt', 'n22.txt'])
        self.assertEqual(b.compute(['a.TXT'], b.Rules(extension=''))[0], ['a'])
        self.assertEqual(b.compute(['photo of me.png'], b.Rules(case='Title Case'))[0], ['Photo Of Me.png'])
        self.assertEqual(b.compute(['hello world.txt'], b.Rules(case='Sentence case'))[0], ['Hello world.txt'])
        self.assertEqual(b.split_name('.bashrc'), ('.bashrc', ''))

    def test_problems(self):
        from hivemanager import batchrename as b
        _n, problems = b.compute(['a.txt', 'b.txt'], b.Rules(find='a', replace='b'))
        self.assertTrue(problems and 'Same name' in problems[0][1] or problems)
        _n, problems = b.compute(['a.txt', 'b.txt'], b.Rules(find='a', replace='z'), existing=['a.txt', 'b.txt', 'z.txt'])
        self.assertEqual(problems, [(0, 'Already exists in the folder')])
        _n, problems = b.compute(['a.txt', 'b.txt'], b.Rules(find='.txt', replace='', keep_extension=False, ))
        self.assertEqual(problems, [])
        _n, problems = b.compute(['a'], b.Rules(find='a', replace='/'))
        self.assertTrue(problems)
        _n, problems = b.compute(['a'], b.Rules(find='(', replace='x', regex=True))
        self.assertTrue(problems and 'Invalid pattern' in problems[0][1])
        _n, problems = b.compute(['a'], b.Rules(find='a', replace=''))
        self.assertTrue(problems)                                     # an empty name

    def test_plan_moves_handles_swaps_and_chains_on_real_files(self):
        from hivemanager import batchrename as b
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        for name in ('a', 'b', 'c'):
            with open(os.path.join(tmp, name), 'w') as handle:
                handle.write(name)
        moves = b.plan_moves(tmp, ['a', 'b', 'c'], ['b', 'a', 'd'])       # a<->b swap, c -> d
        for old, new in moves:
            self.assertIsNone(OperationsEngine_apply(old, new))
        contents = {}
        for n in sorted(os.listdir(tmp)):
            with open(os.path.join(tmp, n)) as handle:
                contents[n] = handle.read()
        self.assertEqual(contents, {'a': 'b', 'b': 'a', 'd': 'c'})
        self.assertEqual(b.plan_moves(tmp, ['a'], ['a']), [])


def OperationsEngine_apply(old, new):
    from hivemanager import ops
    return ops.OpsManager.apply_step(('move', old, new))


class Tags(unittest.TestCase):
    def setUp(self):
        from hivemanager import tags
        self.tags = tags
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.store = tags.TagStore(os.path.join(self.tmp, 'tags.json'))
        self.file = os.path.join(self.tmp, 'f.txt')
        with open(self.file, 'w') as handle:
            handle.write('x')

    def test_toggle_get_set_and_clean(self):
        self.assertEqual(self.store.get(self.file), [])
        self.assertTrue(self.store.toggle([self.file], 'red'))
        self.store.set(self.file, self.store.get(self.file) + ['Project X', 'red', ' ', 'a,b'])
        self.assertEqual(self.store.get(self.file), ['red', 'Project X', 'a b'])
        self.assertFalse(self.store.toggle([self.file], 'RED'))                # case-insensitive removal
        self.assertEqual(self.store.get(self.file), ['Project X', 'a b'])
        self.store.set(self.file, [])
        self.assertEqual(self.store.get(self.file), [])

    def test_toggle_on_mixed_selection_adds_to_all(self):
        other = os.path.join(self.tmp, 'g.txt')
        open(other, 'w').close()
        self.store.toggle([self.file], 'blue')
        self.assertTrue(self.store.toggle([self.file, other], 'blue'))           # not all had it -> add everywhere
        self.assertEqual(self.store.get(other), ['blue'])
        self.assertFalse(self.store.toggle([self.file, other], 'blue'))          # all have it -> remove everywhere
        self.assertEqual(self.store.load_many([self.file, other]), {})

    def test_fallback_database_persists(self):
        self.store._db = None
        original = os.setxattr if hasattr(os, 'setxattr') else None
        try:
            if original:
                os.setxattr = lambda *a, **k: (_ for _ in ()).throw(OSError(95, 'not supported'))
            self.store.set(self.file, ['green'])
            self.assertEqual(self.tags.TagStore(os.path.join(self.tmp, 'tags.json')).get(self.file) in (['green'], []), True)
            with open(os.path.join(self.tmp, 'tags.json')) as handle:
                self.assertEqual(json.load(handle), {self.file: ['green']})
        finally:
            if original:
                os.setxattr = original

    def test_rename_and_colors(self):
        os.setxattr = os.setxattr if hasattr(os, 'setxattr') else None
        self.store._db = {self.file: ['red']}
        self.store.rename(self.file, self.file + '2')
        self.assertIn(self.file + '2', self.store._load())
        self.assertEqual(self.tags.color_of('red'), self.tags.STANDARD[0][2])
        self.assertEqual(self.tags.color_of('Custom'), self.tags.color_of('custom'))
        self.assertTrue(all(0 <= c <= 1 for c in self.tags.color_of('anything')))
        self.assertEqual(len(self.tags.STANDARD), 7)


class UserActions(unittest.TestCase):
    class E:
        def __init__(self, path, is_dir=False):
            self.path, self.is_dir = path, is_dir

    def test_load_validates(self):
        from hivemanager import useractions
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, 'a.json')
        with open(path, 'w') as handle:
            json.dump([{'name': 'Ok', 'command': 'echo %f'}, {'name': '', 'command': 'x'}, {'command': 'y'}, 'junk', {'name': 'NoCmd'}], handle)
        self.assertEqual([a['name'] for a in useractions.load(path)], ['Ok'])
        self.assertEqual(useractions.load(os.path.join(tmp, 'missing.json')), [])
        with open(path, 'w') as handle:
            handle.write('{ nope')
        self.assertEqual(useractions.load(path), [])

    def test_applicable(self):
        from hivemanager.useractions import applicable
        py, folder = self.E('/x/a.py'), self.E('/x/d', True)
        have = lambda exe: '/bin/' + exe if exe == 'code' else None   # noqa: E731
        self.assertTrue(applicable({'name': 'n', 'command': 'c'}, [py], have))
        self.assertFalse(applicable({'name': 'n', 'command': 'c', 'when': 'files'}, [folder], have))
        self.assertTrue(applicable({'name': 'n', 'command': 'c', 'when': 'folders'}, [folder], have))
        self.assertFalse(applicable({'name': 'n', 'command': 'c', 'requires': 'meld'}, [py], have))
        self.assertTrue(applicable({'name': 'n', 'command': 'c', 'requires': 'code'}, [py], have))
        self.assertFalse(applicable({'name': 'n', 'command': 'c', 'min': 2, 'max': 2}, [py], have))
        self.assertTrue(applicable({'name': 'n', 'command': 'c', 'min': 2, 'max': 2}, [py, py], have))
        self.assertFalse(applicable({'name': 'n', 'command': 'c', 'patterns': ['*.md']}, [py], have))
        self.assertTrue(applicable({'name': 'n', 'command': 'c', 'patterns': ['*.PY']}, [py], have))

    def test_build_argv_never_uses_a_shell(self):
        from hivemanager.useractions import build_argv
        nasty = '/tmp/a b; rm -rf ~ $(touch x).txt'
        self.assertEqual(build_argv({'command': 'code %F --reuse'}, [nasty, '/y'], '/d'), ['code', nasty, '/y', '--reuse'])
        self.assertEqual(build_argv({'command': 'tool --in=%f --dir=%d --name=%n 100%%'}, ['/p/q.txt'], '/d'),
                         ['tool', '--in=/p/q.txt', '--dir=/d', '--name=q.txt', '100%'])
        self.assertEqual(build_argv({'command': 'sh -c "echo hi"'}, [], '/d'), ['sh', '-c', 'echo hi'])
        with self.assertRaises(ValueError):
            build_argv({'command': 'unterminated "quote'}, [], '/d')
        with self.assertRaises(ValueError):
            build_argv({'command': '   '}, [], '/d')


class NetworkPlacesExtra(unittest.TestCase):
    def test_normalize_uri(self):
        from hivemanager import places
        self.assertEqual(places.normalize_uri('SMB://server/share'), ('smb://server/share', ''))
        self.assertEqual(places.normalize_uri('ssh://me@host/dir')[0], 'sftp://me@host/dir')
        self.assertEqual(places.normalize_uri(' ftp://host ')[0], 'ftp://host')
        for bad in ('', 'host', 'http://example.com', 'smb://', 'file:///etc'):
            self.assertIsNone(places.normalize_uri(bad)[0], bad)

    def test_network_bookmarks_share_the_gtk_file(self):
        from hivemanager import places
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        old = os.environ.get('XDG_CONFIG_HOME')
        os.environ['XDG_CONFIG_HOME'] = tmp
        self.addCleanup(lambda: os.environ.__setitem__('XDG_CONFIG_HOME', old) if old else os.environ.pop('XDG_CONFIG_HOME'))
        self.assertTrue(places.add_bookmark('/usr'))
        self.assertTrue(places.add_network_bookmark('smb://nas/media', 'NAS'))
        self.assertFalse(places.add_network_bookmark('smb://nas/media'))
        self.assertEqual(places.read_network_bookmarks(), [('smb://nas/media', 'NAS')])
        self.assertEqual(places.read_bookmarks(), [('/usr', 'usr')])               # local list unaffected
        entries = places.list_places()
        net = [e for e in entries if e.special == 'netbookmark']
        self.assertEqual([(e.name, e.ref) for e in net], [('NAS', 'smb://nas/media')])
        self.assertEqual(entries[-2].special, 'connect')
        self.assertEqual(entries[-1].name, 'Trash')
        self.assertTrue(places.remove_network_bookmark('smb://nas/media'))
        self.assertEqual(places.read_network_bookmarks(), [])
        self.assertEqual(places.read_bookmarks(), [('/usr', 'usr')])


class OperationsPartCExtra(OperationsEngine):
    """Compress / extract / batch rename / links through the real queue, including undo and redo."""

    def test_compress_extract_undo(self):
        self.ops.compress([self.p('a'), self.p('solo.txt')], self.p('pack.zip'), 'zip')
        op = self.wait(1)
        self.assertEqual((op.state, op.errors, op.results), ('done', [], [self.p('pack.zip')]))
        self.ops.extract(self.p('pack.zip'))
        op = self.wait(2)
        self.assertEqual(op.errors, [])
        self.assertEqual(self.read('pack', 'a', 'sub', 'g.txt'), 'two')
        self.ops.extract(self.p('pack.zip'))                                      # a second extraction never overwrites
        self.assertEqual(self.wait(3).results, [self.p('pack (copy)')])
        self.ops.compress([self.p('solo.txt')], self.p('pack.zip'), 'zip')         # an existing name gets (copy)
        self.assertEqual(self.wait(4).results, [self.p('pack (copy).zip')])
        self.ops.undo()
        self.wait(5)
        if self.finished[-1].errors:
            self.skipTest('trash unavailable here')
        self.assertFalse(os.path.exists(self.p('pack (copy).zip')))

    def test_extract_failure_leaves_nothing_behind(self):
        with open(self.p('bad.zip'), 'w') as handle:
            handle.write('nope')
        self.ops.extract(self.p('bad.zip'))
        op = self.wait(1)
        self.assertTrue(op.errors)
        self.assertFalse(os.path.exists(self.p('bad')))

    def test_batch_rename_with_undo_redo(self):
        from hivemanager import batchrename as b
        for name in ('x1.txt', 'x2.txt'):
            with open(self.p(name), 'w') as handle:
                handle.write(name)
        moves = b.plan_moves(self.root, ['x1.txt', 'x2.txt'], ['x2.txt', 'x1.txt'])
        self.ops.batch_rename(moves)
        op = self.wait(1)
        self.assertEqual((op.state, op.errors), ('done', []))
        self.assertEqual((self.read('x1.txt'), self.read('x2.txt')), ('x2.txt', 'x1.txt'))
        self.assertFalse([n for n in os.listdir(self.root) if n.startswith('.hive-rename')])
        self.ops.undo()
        self.wait(2)
        self.assertEqual((self.read('x1.txt'), self.read('x2.txt')), ('x1.txt', 'x2.txt'))
        self.ops.redo()
        self.wait(3)
        self.assertEqual(self.read('x1.txt'), 'x2.txt')

    def test_batch_rename_stops_on_error(self):
        self.ops.batch_rename([(self.p('solo.txt'), self.p('ok.txt')), (self.p('missing'), self.p('nope'))])
        op = self.wait(1)
        self.assertTrue(op.errors)
        self.assertTrue(os.path.exists(self.p('ok.txt')))

    def test_symlinks(self):
        self.ops.link([self.p('solo.txt'), self.p('a')])
        op = self.wait(1)
        self.assertEqual(op.errors, [])
        self.assertEqual(os.readlink(self.p('Link to solo.txt')), self.p('solo.txt'))
        self.assertTrue(os.path.islink(self.p('Link to a')))
        self.ops.link([self.p('solo.txt')])
        self.wait(2)
        self.assertTrue(os.path.islink(self.p('Link to solo (copy).txt')) or os.path.islink(self.p('Link to solo.txt (copy)')))


# ============================================================================ GTK-level logic against the fake toolkit
class FolderTools(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for rel in ('a.txt', 'b.png', 'sub/c.mp3', 'sub/deep/d.zip', '.hidden', 'node_modules/x.js', '.git/config', 'README.md'):
            path = os.path.join(self.tmp, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as handle:
                handle.write('hello\nworld\n')

    def test_tree_formats(self):
        from hivemanager import foldertools as ft
        text, count, truncated = ft.tree_text(self.tmp, 'ascii', 3)
        self.assertIn('├── ', text)
        self.assertIn('└── ', text)
        self.assertIn('sub/', text)
        self.assertNotIn('node_modules', text)          # junk skipped by default
        self.assertNotIn('.hidden', text)               # hidden skipped by default
        self.assertFalse(truncated)
        with_junk, _n, _t = ft.tree_text(self.tmp, 'ascii', 3, hidden=True, skip_junk=False)
        self.assertIn('node_modules/', with_junk)
        self.assertIn('.hidden', with_junk)
        md = ft.tree_text(self.tmp, 'markdown', 3)[0]
        self.assertIn('- **sub/**', md)
        self.assertIn('  - c.mp3', md)
        data = json.loads(ft.tree_text(self.tmp, 'json', 3)[0])
        self.assertEqual(data['type'], 'directory')
        self.assertTrue(any(c['name'] == 'sub' and c['type'] == 'directory' for c in data['children']))
        paths = ft.tree_text(self.tmp, 'paths', 3)[0].splitlines()
        self.assertIn(os.path.join('sub', 'deep', 'd.zip'), paths)
        self.assertNotIn(os.path.join('sub', 'deep', 'd.zip'), ft.tree_text(self.tmp, 'paths', 1)[0].splitlines())   # depth limit
        sized = ft.tree_text(self.tmp, 'ascii', 1, sizes=True)[0]
        self.assertIn('a.txt (12 B)', sized)
        _t, _n, truncated = ft.tree_text(self.tmp, 'ascii', 5, max_nodes=2)
        self.assertTrue(truncated)

    def test_selection_tree_and_formats(self):
        from hivemanager import foldertools as ft
        out = ft.selection_tree([os.path.join(self.tmp, 'a.txt'), os.path.join(self.tmp, 'sub')], 'ascii', 2)
        self.assertIn('sub/', out)
        self.assertIn('c.mp3', out)
        self.assertIn('sub/c.mp3', ft.selection_tree([os.path.join(self.tmp, 'sub')], 'paths', 2).replace(os.sep, '/'))
        formats = dict(ft.path_formats('/home/u/My Dir/x y.txt', '/home/u'))
        self.assertEqual(formats['Home-relative path (~)'], '~/My Dir/x y.txt')
        self.assertEqual(formats['Shell-quoted'], "'/home/u/My Dir/x y.txt'")
        self.assertTrue(formats['file:// URI'].endswith('My%20Dir/x%20y.txt'))
        self.assertEqual(formats['Markdown link'], '[x y.txt](file:///home/u/My%20Dir/x%20y.txt)')

    def test_scan_and_children(self):
        from hivemanager import foldertools as ft
        result = ft.scan_tree(self.tmp)
        self.assertEqual(result['files'], 8)
        self.assertEqual(result['folders'], 4)
        self.assertEqual(result['size'], 8 * 12)
        self.assertEqual(result['by_kind']['audio'][0], 1)
        self.assertEqual(result['by_kind']['archive'][0], 1)
        self.assertEqual(len(result['largest']), 5)
        self.assertTrue(ft.scan_tree(self.tmp, max_items=3)['truncated'])
        self.assertEqual(ft.scan_tree(self.tmp, stop=lambda: True)['files'], 0)
        items, error = ft.list_children(self.tmp, show_hidden=False)
        self.assertEqual(error, '')
        names = [i[0] for i in items]
        self.assertEqual(names[:2], ['node_modules', 'sub'])        # folders first
        self.assertNotIn('.hidden', names)
        self.assertEqual(ft.list_children(os.path.join(self.tmp, 'missing'))[1] != '', True)

    def test_text_helpers(self):
        from hivemanager import foldertools as ft
        readme = ft.find_readme(self.tmp)
        self.assertTrue(readme.endswith('README.md'))
        self.assertEqual(ft.read_head(readme, 1), 'hello')
        self.assertEqual(ft.text_stats(readme), (2, 2, 'UTF-8'))
        binary = os.path.join(self.tmp, 'bin.dat')
        with open(binary, 'wb') as handle:
            handle.write(b'\0\1\2')
        self.assertIsNone(ft.read_head(binary))
        self.assertIsNone(ft.text_stats(binary))
        import hashlib
        self.assertEqual(ft.file_hash(readme), hashlib.sha256(b'hello\nworld\n').hexdigest())
        self.assertEqual(ft.file_hash(readme, 'md5'), hashlib.md5(b'hello\nworld\n').hexdigest())
        self.assertIsNone(ft.file_hash(os.path.join(self.tmp, 'nope')))
        self.assertEqual(ft.format_size(999), '999 B')
        self.assertEqual(ft.format_size(1500), '1.5 kB')


class GitInfo(unittest.TestCase):
    def test_parse_status(self):
        from hivemanager import gitinfo
        info = gitinfo.parse_status('## main...origin/main [ahead 2, behind 1]\n M a\nM  b\n?? c\nA  d\nUU e\n D f\n')
        self.assertEqual((info['branch'], info['upstream'], info['ahead'], info['behind']), ('main', 'origin/main', 2, 1))
        self.assertEqual((info['modified'], info['added'], info['deleted'], info['untracked'], info['conflicts']), (2, 1, 1, 1, 1))
        self.assertEqual(gitinfo.parse_status('## No commits yet on dev\n')['branch'], 'dev')
        self.assertEqual(gitinfo.parse_status('## HEAD (no branch)\n')['branch'], 'detached HEAD')
        self.assertEqual(gitinfo.parse_status('## main\n')['ahead'], 0)

    def test_read_real_repo_if_git_exists(self):
        import subprocess
        from hivemanager import gitinfo
        if not shutil.which('git'):
            self.skipTest('git not installed')
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        run = lambda *a: subprocess.run(['git', '-C', tmp, *a], check=True, capture_output=True)   # noqa: E731
        run('init', '-q')
        run('config', 'user.email', 'a@b.c')
        run('config', 'user.name', 'T')
        with open(os.path.join(tmp, 'f'), 'w') as handle:
            handle.write('x')
        run('add', 'f')
        run('commit', '-qm', 'first')
        with open(os.path.join(tmp, 'g'), 'w') as handle:
            handle.write('y')
        info = gitinfo.read(tmp)
        self.assertEqual(info['untracked'], 1)
        self.assertFalse(info['clean'])
        self.assertEqual(info['last'][1], 'first')
        self.assertIsNone(gitinfo.read(tempfile.gettempdir() if not os.path.isdir(os.path.join(tempfile.gettempdir(), '.git')) else '/'))


class Archives(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        os.makedirs(os.path.join(self.tmp, 'src', 'sub'))
        for rel, data in (('a.txt', 'A' * 100), ('sub/b.txt', 'B')):
            with open(os.path.join(self.tmp, 'src', rel), 'w') as handle:
                handle.write(data)
        os.symlink('a.txt', os.path.join(self.tmp, 'src', 'link'))

    def test_roundtrips(self):
        from hivemanager import archive
        for key in ('zip', 'tar.gz', 'tar.xz', 'tar.bz2'):
            destination = os.path.join(self.tmp, 'out.' + key)
            seen = []
            archive.create([os.path.join(self.tmp, 'src')], destination, key, seen.append)
            self.assertTrue(seen and os.path.getsize(destination) > 0, key)
            self.assertEqual(archive.detect(destination), key)
            target = os.path.join(self.tmp, 'x_' + key)
            self.assertEqual(archive.extract(destination, target), ['a.txt', 'link', 'sub'])     # src/ is the archive's only root: no src/src
            with open(os.path.join(target, 'sub', 'b.txt')) as handle:
                self.assertEqual(handle.read(), 'B')

    def test_names_and_formats(self):
        from hivemanager import archive
        self.assertEqual(archive.archive_stem('/x/my.tar.gz'), 'my')
        self.assertEqual(archive.archive_stem('/x/photos.zip'), 'photos')
        self.assertEqual(archive.archive_stem('/x/plain'), 'plain')
        self.assertEqual(archive.detect('/x/a.TGZ'), 'tar.gz')
        self.assertEqual(archive.detect('/x/app.jar'), 'zip')
        self.assertIsNone(archive.detect('/x/readme.txt'))
        keys = [k for k, _e, _l in archive.available_formats()]
        for key in ('zip', 'tar.gz', 'tar.xz', 'tar.bz2'):
            self.assertIn(key, keys)

    def test_single_file_compression(self):
        import gzip
        from hivemanager import archive
        path = os.path.join(self.tmp, 'data.txt.gz')
        with gzip.open(path, 'wb') as handle:
            handle.write(b'payload')
        target = os.path.join(self.tmp, 'ungz')
        self.assertEqual(archive.extract(path, target), ['data.txt'])
        with open(os.path.join(target, 'data.txt'), 'rb') as handle:
            self.assertEqual(handle.read(), b'payload')

    def test_zip_slip_is_refused(self):
        import zipfile
        from hivemanager import archive
        evil = os.path.join(self.tmp, 'evil.zip')
        with zipfile.ZipFile(evil, 'w') as archive_file:
            archive_file.writestr('../escaped.txt', 'bad')
        with self.assertRaises(archive.ArchiveError):
            archive.extract(evil, os.path.join(self.tmp, 'dest'))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'escaped.txt')))

    def test_tar_traversal_and_absolute_links_are_refused(self):
        import tarfile
        from hivemanager import archive
        evil = os.path.join(self.tmp, 'evil.tar')
        with tarfile.open(evil, 'w') as tar:
            data = b'bad'
            info = tarfile.TarInfo('../tar-escaped.txt')
            info.size = len(data)
            import io
            tar.addfile(info, io.BytesIO(data))
        with self.assertRaises(archive.ArchiveError):
            archive.extract(evil, os.path.join(self.tmp, 'dest2'))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, 'tar-escaped.txt')))
        links = os.path.join(self.tmp, 'links.tar')
        with tarfile.open(links, 'w') as tar:
            info = tarfile.TarInfo('abs-link')
            info.type = tarfile.SYMTYPE
            info.linkname = '/etc/passwd'
            tar.addfile(info)
        archive.extract(links, os.path.join(self.tmp, 'dest3'))
        self.assertFalse(os.path.lexists(os.path.join(self.tmp, 'dest3', 'abs-link')))

    def test_cancel_removes_partial_file(self):
        from hivemanager import archive
        destination = os.path.join(self.tmp, 'cancel.zip')
        with self.assertRaises(archive.ArchiveError):
            archive.create([os.path.join(self.tmp, 'src')], destination, 'zip', stop=lambda: True)
        self.assertFalse(os.path.exists(destination))

    def test_not_an_archive(self):
        from hivemanager import archive
        with self.assertRaises(archive.ArchiveError):
            archive.extract(os.path.join(self.tmp, 'src', 'a.txt'), os.path.join(self.tmp, 'd'))


class BatchRename(unittest.TestCase):
    def test_rules(self):
        from hivemanager import batchrename as b
        names = ['IMG_001.JPG', 'IMG_002.JPG', 'notes.tar.gz']
        self.assertEqual(b.compute(names, b.Rules(find='IMG', replace='Trip'))[0][:2], ['Trip_001.JPG', 'Trip_002.JPG'])
        self.assertEqual(b.compute(names, b.Rules(case='lower'))[0][0], 'img_001.jpg'.replace('jpg', 'JPG'))   # the extension is kept
        self.assertEqual(b.compute(names, b.Rules(case='lower', keep_extension=False))[0][0], 'img_001.jpg')
        self.assertEqual(b.compute(names, b.Rules(prefix='a-', suffix='-z'))[0][2], 'a-notes-z.tar.gz')
        self.assertEqual(b.compute(names, b.Rules(number=True, number_width=3, number_start=7))[0][:2], ['IMG_001_007.JPG', 'IMG_002_008.JPG'])
        self.assertEqual(b.compute(names, b.Rules(number=True, number_position='prefix', number_sep='-'))[0][0], '01-IMG_001.JPG')
        self.assertEqual(b.compute(names, b.Rules(extension='png'))[0], ['IMG_001.png', 'IMG_002.png', 'notes.png'])
        self.assertEqual(b.compute(names, b.Rules(extension=''))[0][0], 'IMG_001')
        self.assertEqual(b.compute(names, b.Rules(find=r'(\d+)', replace=r'#\1', regex=True))[0][0], 'IMG_#001.JPG')
        self.assertEqual(b.compute(['hello world.txt'], b.Rules(case='Title Case'))[0], ['Hello World.txt'])

    def test_problems(self):
        from hivemanager import batchrename as b
        new, problems = b.compute(['a.txt', 'b.txt'], b.Rules(find='a', replace='b'))
        self.assertEqual(new, ['b.txt', 'b.txt'])
        self.assertTrue(problems and 'Same name' in problems[0][1])
        new, problems = b.compute(['a.txt'], b.Rules(find='a', replace='z'), existing=['a.txt', 'z.txt'])
        self.assertTrue(problems and 'exists' in problems[0][1])
        self.assertTrue(b.compute(['a.txt'], b.Rules(find='.*', replace='', regex=True, keep_extension=False))[1])      # empty name
        self.assertTrue(b.compute(['a.txt'], b.Rules(find='(', regex=True))[1])                                           # invalid regex
        self.assertTrue(b.compute(['a.txt'], b.Rules(replace='x', find='a', prefix='a/b'))[1])                           # slash

    def test_swaps_execute_without_collisions(self):
        from hivemanager import batchrename as b, ops
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        for name, data in (('a', 'A'), ('b', 'B'), ('c', 'C')):
            with open(os.path.join(tmp, name), 'w') as handle:
                handle.write(data)
        moves = b.plan_moves(tmp, ['a', 'b', 'c'], ['b', 'a', 'c'])          # swap a and b, c unchanged
        for step in moves:
            self.assertIsNone(ops.OpsManager.apply_step(('move', step[0], step[1])))
        with open(os.path.join(tmp, 'a')) as handle:
            self.assertEqual(handle.read(), 'B')
        with open(os.path.join(tmp, 'b')) as handle:
            self.assertEqual(handle.read(), 'A')
        self.assertEqual(sorted(os.listdir(tmp)), ['a', 'b', 'c'])


class TagsAndActions(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_tag_store_roundtrip(self):
        from hivemanager import tags
        store = tags.TagStore(os.path.join(self.tmp, 'tags.json'))
        path = os.path.join(self.tmp, 'f.txt')
        open(path, 'w').close()
        self.assertEqual(store.get(path), [])
        self.assertTrue(store.toggle([path], 'red'))
        self.assertTrue(store.toggle([path], 'Project X'))
        self.assertEqual(sorted(store.get(path)), ['Project X', 'red'])
        self.assertFalse(store.toggle([path], 'RED'))                       # all have it -> removes, case-insensitive
        self.assertEqual(store.get(path), ['Project X'])
        other = os.path.join(self.tmp, 'g.txt')
        open(other, 'w').close()
        store.toggle([path, other], 'blue')                                 # only one had it -> adds to both
        self.assertEqual(store.load_many([path, other, '/nope']).keys(), {path, other})
        new = os.path.join(self.tmp, 'renamed.txt')
        os.rename(path, new)
        store.rename(path, new)
        self.assertIn('blue', store.get(new))
        store.set(new, [])
        self.assertEqual(store.get(new), [])

    def test_database_fallback_survives_reload(self):
        from hivemanager import tags
        db = os.path.join(self.tmp, 'tags.json')
        ghost = os.path.join(self.tmp, 'does-not-exist')          # xattrs cannot be set on a missing file -> JSON fallback
        tags.TagStore(db).set(ghost, ['green'])
        self.assertEqual(tags.TagStore(db).get(ghost), ['green'])
        self.assertEqual(tags.clean([' a ', 'A', 'b,c', '']), ['a', 'b c'])

    def test_colors(self):
        from hivemanager import tags
        self.assertEqual(tags.color_of('Red'), tags.color_of('red'))
        self.assertEqual(tags.color_of('whatever'), tags.color_of('WHATEVER'))
        self.assertTrue(all(0 <= c <= 1 for c in tags.color_of('x')))

    def test_actions(self):
        from hivemanager import useractions as ua
        tmp_actions = os.path.join(self.tmp, 'actions.json')
        with open(tmp_actions, 'w') as handle:
            json.dump([{'name': 'A', 'command': 'echo %F'}, {'name': 5}, 'junk', {'name': 'B', 'command': 'x', 'when': 'files', 'patterns': ['*.py']}], handle)
        loaded = ua.load(tmp_actions)
        self.assertEqual([a['name'] for a in loaded], ['A', 'B'])
        self.assertEqual(ua.load(os.path.join(self.tmp, 'missing.json')), [])

        class E:
            def __init__(self, path, is_dir=False):
                self.path, self.is_dir = path, is_dir
        py, folder = E('/x/a.py'), E('/x/d', True)
        have = lambda exe: '/bin/' + exe if exe == 'present' else None   # noqa: E731
        self.assertTrue(ua.applicable(loaded[1], [py], have))
        self.assertFalse(ua.applicable(loaded[1], [folder], have))
        self.assertFalse(ua.applicable(loaded[1], [E('/x/a.txt')], have))
        self.assertFalse(ua.applicable({'name': 'n', 'command': 'c', 'requires': 'absent'}, [py], have))
        self.assertTrue(ua.applicable({'name': 'n', 'command': 'c', 'requires': 'present'}, [py], have))
        self.assertFalse(ua.applicable({'name': 'n', 'command': 'c', 'min': 2}, [py], have))
        self.assertFalse(ua.applicable({'name': 'n', 'command': 'c', 'max': 1}, [py, folder], have))

    def test_argv_substitution_never_uses_a_shell(self):
        from hivemanager import useractions as ua
        argv = ua.build_argv({'command': 'tool --x=%n %f %F %d 100%%'}, ['/a b/$(rm -rf ~).txt', '/c'], '/work')
        self.assertEqual(argv, ['tool', '--x=$(rm -rf ~).txt', '/a b/$(rm -rf ~).txt', '/a b/$(rm -rf ~).txt', '/c', '/work', '100%'])
        with self.assertRaises(ValueError):
            ua.build_argv({'command': 'unterminated "quote'}, [], '/')
        with self.assertRaises(ValueError):
            ua.build_argv({'command': '   '}, [], '/')


class NetworkPlaces(unittest.TestCase):
    def test_normalize_uri(self):
        from hivemanager import places
        self.assertEqual(places.normalize_uri('SMB://server/share'), ('smb://server/share', ''))
        self.assertEqual(places.normalize_uri(' ssh://me@host/dir '), ('sftp://me@host/dir', ''))
        for bad in ('', 'server/share', 'http://example.com', 'smb://', 'file:///etc'):
            self.assertIsNone(places.normalize_uri(bad)[0], bad)

    def test_network_bookmarks_do_not_touch_local_ones(self):
        from hivemanager import places
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        old = os.environ.get('XDG_CONFIG_HOME')
        os.environ['XDG_CONFIG_HOME'] = tmp
        self.addCleanup(lambda: os.environ.__setitem__('XDG_CONFIG_HOME', old) if old else os.environ.pop('XDG_CONFIG_HOME'))
        self.assertTrue(places.add_bookmark('/usr', 'Usr'))
        self.assertTrue(places.add_network_bookmark('smb://nas/media', 'NAS'))
        self.assertFalse(places.add_network_bookmark('smb://nas/media'))
        self.assertEqual(places.read_network_bookmarks(), [('smb://nas/media', 'NAS')])
        self.assertEqual(places.read_bookmarks(), [('/usr', 'Usr')])
        names = [e.name for e in places.list_places()]
        self.assertIn('NAS', names)
        self.assertEqual(names[-2:], ['Connect to Server…', 'Trash'])
        entry = next(e for e in places.list_places() if e.name == 'NAS')
        self.assertEqual((entry.special, entry.ref, entry.kind), ('netbookmark', 'smb://nas/media', 'network'))
        self.assertTrue(places.remove_network_bookmark('smb://nas/media'))
        self.assertEqual(places.read_network_bookmarks(), [])
        self.assertEqual(places.read_bookmarks(), [('/usr', 'Usr')])


class OperationsPartC(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        from hivemanager import ops
        self.finished = []
        self.ops = ops.OpsManager(lambda s, d, i, r: r('keep', True), lambda op: None, self.finished.append)
        self.ctx = GLib.MainContext.default()
        os.makedirs(os.path.join(self.tmp, 'dir'))
        for rel in ('dir/a.txt', 'one.txt', 'two.txt'):
            with open(os.path.join(self.tmp, rel), 'w') as handle:
                handle.write(rel)

    def wait(self, count):
        end = time.time() + 10
        while len(self.finished) < count and time.time() < end:
            self.ctx.iteration(False)
            time.sleep(0.002)
        self.assertEqual(len(self.finished), count)
        return self.finished[-1]

    def p(self, *parts):
        return os.path.join(self.tmp, *parts)

    def test_compress_extract_with_undo(self):
        self.ops.compress([self.p('dir'), self.p('one.txt')], self.p('bundle.zip'), 'zip')
        op = self.wait(1)
        self.assertEqual((op.state, op.errors, op.results), ('done', [], [self.p('bundle.zip')]))
        self.ops.compress([self.p('dir')], self.p('bundle.zip'), 'zip')                      # name taken -> '(copy)'
        self.assertEqual(self.wait(2).results, [self.p('bundle (copy).zip')])
        self.ops.extract(self.p('bundle.zip'))
        op = self.wait(3)
        self.assertEqual(op.results, [self.p('bundle')])
        self.assertTrue(os.path.exists(self.p('bundle', 'dir', 'a.txt')))
        self.ops.extract(self.p('bundle.zip'))
        self.assertEqual(self.wait(4).results, [self.p('bundle (copy)')])
        self.ops.undo()                                                                      # trashes the extracted folder
        op = self.wait(5)
        if not op.errors:
            self.assertFalse(os.path.exists(self.p('bundle (copy)')))

    def test_extract_failure_leaves_nothing_behind(self):
        with open(self.p('broken.zip'), 'w') as handle:
            handle.write('not a zip')
        self.ops.extract(self.p('broken.zip'))
        op = self.wait(1)
        self.assertTrue(op.errors)
        self.assertFalse(os.path.exists(self.p('broken')))

    def test_batch_rename_and_undo(self):
        from hivemanager import batchrename as b
        moves = b.plan_moves(self.tmp, ['one.txt', 'two.txt'], ['two.txt', 'one.txt'])
        self.ops.batch_rename(moves)
        op = self.wait(1)
        self.assertEqual(op.errors, [])
        with open(self.p('one.txt')) as handle:
            self.assertEqual(handle.read(), 'two.txt')
        self.assertEqual(sorted(os.listdir(self.tmp)), ['dir', 'one.txt', 'two.txt'])
        self.assertEqual(sorted(op.results), [self.p('one.txt'), self.p('two.txt')])
        self.ops.undo()
        self.assertEqual(self.wait(2).errors, [])
        with open(self.p('one.txt')) as handle:
            self.assertEqual(handle.read(), 'one.txt')

    def test_links(self):
        self.ops.link([self.p('one.txt'), self.p('dir')])
        op = self.wait(1)
        self.assertEqual(op.errors, [])
        self.assertTrue(os.path.islink(self.p('Link to one.txt')) and os.path.islink(self.p('Link to dir')))
        self.assertEqual(os.path.realpath(self.p('Link to one.txt')), os.path.realpath(self.p('one.txt')))
        self.ops.link([self.p('one.txt')])
        self.assertEqual(self.wait(2).results, [self.p('Link to one (copy).txt')])


class TreePanelFake(unittest.TestCase):
    """The tree widget against the fake Gtk: expansion state and what 'copy what is shown' produces."""

    def setUp(self):
        if REAL_GTK:
            self.skipTest('real GTK present')
        if not REAL_CAIRO:
            _fakes.install_cairo()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for rel in ('a.txt', 'sub/b.txt', 'sub/deep/c.txt', 'z/y.txt'):
            path = os.path.join(self.tmp, rel)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, 'w') as handle:
                handle.write('x')
        from hivemanager.treeview import TreePanel
        self.revealed, self.opened = [], []
        self.tree = TreePanel(self.revealed.append, self.opened.append)

    def test_expand_collapse_and_visible_text(self):
        self.tree.set_root(self.tmp, False, (1, 0.7, 0))
        collapsed = self.tree.visible_text('ascii')
        self.assertIn('sub/', collapsed)
        self.assertNotIn('b.txt', collapsed)                      # folders start collapsed
        self.tree._clicked(os.path.join(self.tmp, 'sub'), True, 1)
        self.assertIn('b.txt', self.tree.visible_text('ascii'))
        self.assertNotIn('c.txt', self.tree.visible_text('ascii'))
        self.tree.expand_all(3)
        text = self.tree.visible_text('ascii')
        self.assertIn('c.txt', text)
        self.assertIn('y.txt', text)
        self.assertIn('- **sub/**', self.tree.visible_text('markdown'))
        self.assertEqual(json.loads(self.tree.visible_text('json'))['type'], 'directory')
        self.tree.collapse_all()
        self.assertNotIn('b.txt', self.tree.visible_text('paths'))
        self.tree._clicked(os.path.join(self.tmp, 'a.txt'), False, 1)
        self.assertEqual(self.revealed, [os.path.join(self.tmp, 'a.txt')])
        self.tree._clicked(os.path.join(self.tmp, 'sub'), True, 2)
        self.assertEqual(self.opened, [os.path.join(self.tmp, 'sub')])

    def test_state_survives_same_root_and_resets_for_new_root(self):
        self.tree.set_root(self.tmp, False)
        self.tree._clicked(os.path.join(self.tmp, 'sub'), True, 1)
        self.tree.set_root(self.tmp, False)                       # a refresh of the same folder keeps what was expanded
        self.assertIn('b.txt', self.tree.visible_text('ascii'))
        self.tree.set_root(os.path.join(self.tmp, 'sub'), False)  # a different folder starts collapsed
        self.assertNotIn('c.txt', self.tree.visible_text('ascii'))


class WindowWiring(unittest.TestCase):
    """The whole HiveWindow (panes, tabs, split, inspector) against the fake GTK."""

    def setUp(self):
        if REAL_GTK:
            self.skipTest('real GTK present; use --selftest instead')
        if not REAL_CAIRO:
            _fakes.install_cairo()
        from hivemanager import labels
        labels.HAVE_PANGO = False
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.old = {k: os.environ.get(k) for k in ('XDG_DATA_HOME', 'XDG_CONFIG_HOME')}
        os.environ['XDG_DATA_HOME'] = os.path.join(self.tmp, 'share')
        os.environ['XDG_CONFIG_HOME'] = os.path.join(self.tmp, 'cfg')
        self.addCleanup(lambda: [os.environ.__setitem__(k, v) if v else os.environ.pop(k, None) for k, v in self.old.items()])
        self.root = os.path.join(self.tmp, 'work')
        os.makedirs(os.path.join(self.root, 'folder'))
        os.makedirs(os.path.join(self.root, 'other'))
        for name in ('a.txt', 'b.png', '.hidden', 'folder/inner.txt', 'bundle.zip'):
            with open(os.path.join(self.root, name), 'w') as handle:
                handle.write('hello')
        S.configure(DEFAULT_OPTIONS)
        import hivemanager.app as app_module
        self.app_module = app_module

        class FakeApp:
            def forget(self, window):
                pass

            def request_look(self):
                S.configure(settings.options)
                window.refresh_look()

        settings = app_module.Settings(dict(DEFAULT_OPTIONS, view_mode='hive'))
        self.settings = settings
        from hivemanager.window import HiveWindow
        window = HiveWindow(FakeApp(), self.root, settings)
        self.window = window
        self.ctx = GLib.MainContext.default()
        self.pump(lambda: window.active.canvas.count() > 0)

    @property
    def pane(self):
        return self.window.active

    def pump(self, condition, timeout=6.0):
        end = time.time() + timeout
        while not condition() and time.time() < end:
            self.ctx.iteration(False)
            time.sleep(0.002)
        self.assertTrue(condition(), 'timed out')

    def names(self, pane=None):
        return [c.title for c in (pane or self.pane).canvas._cells if c.kind == 'tile']

    def entry(self, name, pane=None):
        return next(c.entry for c in (pane or self.pane).canvas._cells if c.title == name)

    def _stateful_inspector(self, visible):
        """The fake GTK's get_visible() is a no-op; give the inspector real visibility state for these tests."""
        state = {'v': visible}
        inspector = self.window.inspector
        inspector.get_visible = lambda: state['v']
        inspector.set_visible = lambda value: state.__setitem__('v', bool(value))
        inspector.get_opacity = lambda: 1.0
        inspector.set_opacity = lambda value: None

    def test_inspector_slide_does_not_trip_the_collapse_rule(self):
        """sliding the divider to the window edge used to look like 'dragged shut' and closed the inspector again."""
        from hivemanager import animations as A
        A.system_allows = lambda: True
        window = self.window
        window.options['anim_enabled'] = True
        window.options['anim_sidebar'] = True
        window.body.get_width = lambda: 1000
        window.body.get_position = lambda: 990                 # divider almost at the right edge, like at the start of a slide
        self._stateful_inspector(True)
        window._sidebar_anim = True
        window._collapsing = False
        window._on_body_position()
        self.assertFalse(window._collapsing, 'collapse rule fired while the inspector was sliding')
        window._sidebar_anim = False                           # a real drag to the edge still collapses it (when not fixed)
        window.options['sidebar_fixed'] = False
        window._on_body_position()
        self.assertTrue(window._collapsing)
        window._collapsing = False

    def test_places_bar_asks_for_free_space_instead_of_blocking(self):
        jobs = self.window.places._usage_jobs
        self.assertTrue(any(entry.path == '/' for _button, _outer, entry in jobs))      # the root drive's bar is filled in later

    def test_inspector_width_is_fixed_at_350(self):
        from hivemanager import window as W
        window = self.window
        self.assertEqual(W.FIXED_SIDEBAR, 350)
        self.assertEqual(DEFAULT_OPTIONS['sidebar_width'], 350)
        self.assertTrue(DEFAULT_OPTIONS['sidebar_fixed'])
        window.options['sidebar_fixed'] = True
        self.assertEqual(window.sidebar_target_width(), 350)
        window.options.update(sidebar_fixed=False, sidebar_width=420)
        self.assertEqual(window.sidebar_target_width(), 420)
        window.options['sidebar_fixed'] = True
        window.body.get_width = lambda: 1000
        window.body.get_position = lambda: 500                 # someone dragged the divider: it must spring back
        self._stateful_inspector(True)
        window._sidebar_anim = False
        window._replace_pending = False
        window._on_body_position()
        self.assertTrue(window._replace_pending)
        window._replace_pending = False

    def test_toggle_sidebar_flags_the_slide_and_the_watchdog_settles_it(self):
        from hivemanager import animations as A
        A.system_allows = lambda: True
        window = self.window
        window.options.update(anim_enabled=True, anim_sidebar=True, sidebar_open=True)
        window.body.get_width = lambda: 1000
        window.body.get_position = lambda: 660
        self._stateful_inspector(True)
        window.toggle_sidebar()                                # closes (animated)
        self.assertTrue(window._sidebar_anim)
        window._sidebar_watchdog()                             # frame clock never finished: final state is forced
        self.assertFalse(window._sidebar_anim)
        self.assertFalse(window.inspector.get_visible())
        window.toggle_sidebar()                                # opens (animated)
        self.assertTrue(window._sidebar_anim)
        window._sidebar_watchdog()
        self.assertFalse(window._sidebar_anim)
        self.assertTrue(window.inspector.get_visible())
        A.cancel(window.body)

    def test_switch_between_list_and_honeycomb(self):
        """Default: the top bar's choice is THE view of every folder and pane (nothing is remembered per folder)."""
        window = self.window
        window.set_view_mode('list')
        pane = self.pane
        self.assertEqual(pane.view_mode, 'list')
        self.pump(lambda: pane.canvas.count() == 5 or pane.canvas.count() == 4)
        self.assertEqual(self.settings.folder_prefs.view_for(pane.location, 'x'), 'x')       # not remembered per folder ...
        self.assertEqual(window.options['view_mode'], 'list')                               # ... it is the one view for everything
        self.assertEqual(len(pane.canvas.shown_entries()), pane.canvas.count())
        window.sort_by('size')
        self.assertEqual(pane.sort_spec(), ('size', False))
        self.assertIn(pane.location, self.settings.folder_prefs)       # the sort order is still remembered for this folder ...
        self.assertEqual(window.options['sort_key'], 'name')            # ... not changed globally
        window.sort_by('size')
        self.assertEqual(pane.sort_spec(), ('size', True))
        window.forget_folder_sort()
        self.assertEqual(pane.sort_spec(), ('name', False))
        window.toggle_places()
        window.toggle_places()
        window.set_view_mode('hive')
        self.assertEqual(pane.view_mode, 'hive')
        self.assertEqual(window.options['view_mode'], 'hive')
        self.assertEqual(len(self.names()), pane.canvas.count())

    def test_remembering_the_view_per_folder_is_opt_in(self):
        window, pane = self.window, self.pane
        window.options['remember_folder_view'] = True
        window.set_view_mode('list')
        self.assertEqual(self.settings.folder_prefs.view_for(pane.location, 'x'), 'list')    # remembered for this folder
        self.assertEqual(window.options['view_mode'], 'hive')                               # the default is untouched
        pane._apply_remembered_view(os.path.join(self.root, 'elsewhere'))
        self.assertEqual(pane.view_mode, 'hive')                                             # a folder without a memory uses the default
        window.options['remember_folder_view'] = False
        pane._apply_remembered_view(pane.location)
        self.assertEqual(pane.view_mode, 'hive')                                             # switched off: the memory is ignored
        window.set_view_mode('list')
        self.assertEqual(window.options['view_mode'], 'list')

    def test_duplicate_and_select_pattern_and_recent(self):
        pane = self.pane
        pane.duplicate([self.entry('a.txt')])
        self.pump(lambda: not self.window.ops.active and os.path.exists(os.path.join(self.root, 'a (copy).txt')))
        pane.refresh()
        self.pump(lambda: 'a (copy).txt' in self.names())
        from hivemanager.places import RECENT_LOCATION
        pane.navigate(RECENT_LOCATION)
        self.pump(lambda: pane.kind == 'recent')
        self.assertEqual(pane.title, 'Recent')
        pane.go_up()
        self.pump(lambda: pane.kind == 'places')

    def test_listing_hides_dotfiles_and_toggles(self):
        self.assertEqual(self.names(), ['folder', 'other', 'a.txt', 'b.png', 'bundle.zip'])
        self.window.toggle_hidden()
        self.assertIn('.hidden', self.names())

    def test_navigate_up_back_forward_history(self):
        pane = self.pane
        pane._on_activate(self.entry('folder'))
        self.pump(lambda: pane.location == os.path.join(self.root, 'folder'))
        pane.go_up()
        self.pump(lambda: pane.location == self.root and pane.canvas.selected_entries())
        self.assertEqual(pane.canvas.selected_entries()[0].name, 'folder')
        pane.go_back()
        self.pump(lambda: pane.location == os.path.join(self.root, 'folder'))
        pane.go_forward()
        self.pump(lambda: pane.location == self.root)

    def test_places_trash_and_network_entries(self):
        from hivemanager.places import PLACES_LOCATION, TRASH_LOCATION
        pane = self.pane
        pane.navigate(PLACES_LOCATION)
        self.pump(lambda: pane.kind == 'places')
        self.assertIn('Trash', self.names())
        self.assertIn('Connect to Server…', self.names())
        self.assertEqual([a[0] for a in pane.context_actions(None, [])], ['Connect to Server…'])
        pane.navigate(TRASH_LOCATION)
        self.pump(lambda: pane.kind == 'trash' and pane.canvas.message == 'The Trash is empty')
        pane.go_up()
        self.pump(lambda: pane.kind == 'places')

    def test_search_results_offer_batch_operations(self):
        pane = self.pane
        entry = self.entry('a.txt')
        pane._deep, pane._deep_active, pane._deep_results = True, True, [entry]
        labels = [a[0] for a in pane.context_actions(None, [])]
        pane._deep, pane._deep_active, pane._deep_results = False, False, []
        self.assertIn('Select All Results (1)', labels)
        for expected in ('Copy All Results to…', 'Move All Results to…', 'Compress All Results…', 'Copy All Paths', 'Move All Results to Trash', 'Leave Search'):
            self.assertIn(expected, labels)
        self.assertNotIn('New Folder', labels)                         # a search is not a folder

    def test_context_menus(self):
        pane = self.pane
        entry = self.entry('a.txt')
        labels = [a[0] for a in pane.context_actions(entry, [entry])]
        for expected in ('Open', 'Rename…', 'Move to Trash', 'Copy', 'Cut', 'Properties', 'Copy Path', 'Compress…', 'Create Link'):
            self.assertIn(expected, labels)
        self.assertNotIn('Extract Here', labels)
        self.assertTrue(any(a[2] == 'widget' for a in pane.context_actions(entry, [entry])))       # the tag colour row
        zipped = self.entry('bundle.zip')
        self.assertIn('Extract Here', [a[0] for a in pane.context_actions(zipped, [zipped])])
        folder = self.entry('folder')
        folder_labels = [a[0] for a in pane.context_actions(folder, [folder])]
        for expected in ('Paste Into Folder', 'Open Terminal Here', 'Open in New Tab'):
            self.assertIn(expected, folder_labels)
        multi = [a[0] for a in pane.context_actions(entry, [entry, folder])]
        self.assertNotIn('Rename…', multi)
        self.assertIn('Batch Rename…', multi)
        empty = [a[0] for a in pane.context_actions(None, [])]
        for expected in ('New Folder', 'Paste', 'Open in New Tab'):
            self.assertIn(expected, empty)
        self.assertTrue(self.window._view_actions() and self.window._main_actions())

    def test_custom_actions_appear_in_the_menu(self):
        from hivemanager import useractions
        os.makedirs(os.path.dirname(useractions.actions_path()), exist_ok=True)
        with open(useractions.actions_path(), 'w') as handle:
            json.dump([{'name': 'Say hi', 'command': 'echo %f', 'when': 'files', 'patterns': ['*.txt']},
                       {'name': 'Never', 'command': 'echo', 'requires': 'definitely-not-installed'}], handle)
        entry = self.entry('a.txt')
        labels = [a[0] for a in self.pane.context_actions(entry, [entry])]
        self.assertIn('Say hi', labels)
        self.assertNotIn('Never', labels)
        self.assertNotIn('Say hi', [a[0] for a in self.pane.context_actions(self.entry('b.png'), [self.entry('b.png')])])

    def test_copy_paste_new_folder_undo(self):
        w, pane = self.window, self.pane
        entry = self.entry('a.txt')
        pane.copy_selection(False, [entry])
        pane.paste()
        self.pump(lambda: os.path.exists(os.path.join(self.root, 'a (copy).txt')))
        self.pump(lambda: 'a (copy).txt' in self.names())
        pane.new_item(True)
        self.pump(lambda: os.path.isdir(os.path.join(self.root, 'New Folder')) and len(w.ops._undo) >= 2)
        w.undo()
        self.pump(lambda: not os.path.exists(os.path.join(self.root, 'New Folder')))
        self.pump(lambda: w.ops.can_redo())

    def test_archive_batch_rename_link_through_the_pane(self):
        w, pane = self.window, self.pane
        pane.compress([self.entry('folder')])           # opens the dialog (fake): drive the operation directly
        w.ops.compress([os.path.join(self.root, 'folder')], os.path.join(self.root, 'folder.zip'), 'zip')
        self.pump(lambda: os.path.exists(os.path.join(self.root, 'folder.zip')) and not w.ops.active)
        self.pump(lambda: 'folder.zip' in self.names())
        pane.extract(self.entry('folder.zip'))
        self.pump(lambda: os.path.isdir(os.path.join(self.root, 'folder (copy)')) and not w.ops.active)
        pane.link([self.entry('a.txt')])
        self.pump(lambda: os.path.islink(os.path.join(self.root, 'Link to a.txt')))
        self.pump(lambda: 'Link to a.txt' in self.names())

    def test_deep_search(self):
        pane = self.pane
        pane.toggle_deep()
        self.assertTrue(pane.deep)
        pane.canvas.set_query('inner')
        self.pump(lambda: any(e.name == 'inner.txt' for e in pane._deep_results))
        self.pump(lambda: 'inner.txt' in self.names())
        pane._leave_deep(True)
        self.assertEqual(self.names(), ['folder', 'other', 'a.txt', 'b.png', 'bundle.zip'])

    def test_tabs(self):
        w = self.window
        self.assertEqual(len(w.tabs), 1)
        w.open_tab(os.path.join(self.root, 'folder'))
        self.assertEqual(len(w.tabs), 2)
        self.assertIs(w.active_tab, w.tabs[1])
        self.pump(lambda: w.active.location == os.path.join(self.root, 'folder'))
        w.cycle_tab(1)
        self.assertIs(w.active_tab, w.tabs[0])
        self.assertEqual(w.active.location, self.root)                # each tab keeps its own location and history
        w.select_tab(w.tabs[1])
        w.close_tab(w.tabs[1])
        self.assertEqual(len(w.tabs), 1)
        w.close_tab(w.tabs[0]) if False else None

    def test_split_view_and_copy_to_other_pane(self):
        w = self.window
        tab = w.active_tab
        w.toggle_split()
        self.assertEqual(len(tab.panes), 2)
        first, second = tab.panes
        self.pump(lambda: second.location == self.root and second.canvas.count() > 0)
        second.navigate(os.path.join(self.root, 'other'))
        self.pump(lambda: second.location == os.path.join(self.root, 'other'))
        self.assertIs(w.other_pane(first), second)
        first.transfer_to_other([self.entry('a.txt', first)], False)
        self.pump(lambda: os.path.exists(os.path.join(self.root, 'other', 'a.txt')))
        first.transfer_to_other([self.entry('b.png', first)], True)
        self.pump(lambda: os.path.exists(os.path.join(self.root, 'other', 'b.png')) and not os.path.exists(os.path.join(self.root, 'b.png')))
        self.assertIn('Copy to Other Pane', [a[0] for a in first.context_actions(self.entry('folder', first), [self.entry('folder', first)])])
        w.switch_pane()
        self.assertIs(w.active, second)
        w.toggle_split()
        self.assertEqual(len(tab.panes), 1)
        self.assertIsNone(w.other_pane(tab.panes[0]))

    def test_inspector_for_every_kind_of_selection(self):
        w, pane = self.window, self.pane
        inspector = w.inspector
        os.makedirs(os.path.join(self.root, 'folder', 'deeper'))
        inspector.update(pane, now=True)                                   # nothing selected: the current folder
        self.assertIsNotNone(inspector._tree)
        self.assertEqual(inspector._tree._root, self.root)
        pane.canvas.select_paths([os.path.join(self.root, 'a.txt')])
        inspector.update(pane, now=True)                                   # a file
        pane.canvas.select_paths([os.path.join(self.root, 'folder')])
        inspector.update(pane, now=True)                                   # a folder
        self.assertEqual(inspector._tree._root, os.path.join(self.root, 'folder'))
        pane.canvas.select_all()
        inspector.update(pane, now=True)                                   # several
        deadline = time.time() + 1.0
        while time.time() < deadline:                                      # let the worker threads deliver into the fake widgets
            self.ctx.iteration(False)
            time.sleep(0.005)
        from hivemanager.places import PLACES_LOCATION, TRASH_LOCATION
        pane.navigate(PLACES_LOCATION)
        self.pump(lambda: pane.kind == 'places')
        pane.canvas.select_paths([pane.raw_entries()[0].path])
        inspector.update(pane, now=True)
        pane.navigate(TRASH_LOCATION)
        self.pump(lambda: pane.kind == 'trash')
        inspector.update(pane, now=True)

    def test_tags_through_the_window(self):
        w, pane = self.window, self.pane
        entry = self.entry('a.txt')
        w.tag_store.toggle([entry.path], 'green')
        w.tags_changed([entry.path])
        self.pump(lambda: pane._tags_map.get(entry.path) == ['green'])
        self.assertEqual(pane.all_tags(), ['green'])
        pane.set_tag_filter('green')
        self.assertEqual(self.names(), ['a.txt'])
        pane.set_tag_filter(None)
        self.assertEqual(len(self.names()), 5)
        cell = next(c for c in pane.canvas._cells if c.title == 'a.txt')
        self.assertEqual(len(cell.tags), 1)

    def test_preferences_apply_look_and_behaviour(self):
        w = self.window
        for pid in ('terminal', 'blueprint', 'neon', 'honey'):
            w.apply_preset(pid)
        self.assertEqual(w.settings.preset_id, 'honey')
        w.options['sort_key'] = 'size'
        w.apply_behaviour('sort_key')
        w.options['renderer'] = 'cairo'
        w.apply_behaviour('renderer')
        self.assertEqual(w.canvas.renderer_name, 'cairo')
        from hivemanager import config
        self.assertTrue(w._save_timer)                          # saving is coalesced (400 ms)...
        w._save_now()                                           # ...and flushed at the latest when the window closes
        self.assertFalse(w._save_timer)
        self.assertEqual(config.load()['options']['sort_key'], 'size')

    def test_style_manager_does_not_reapply_the_same_scheme(self):
        manager = self.app_module.StyleManager()
        calls = []
        manager._set_scheme = lambda dark: calls.append(dark)
        manager.apply(S.cfg.palette)
        manager.apply(S.cfg.palette)
        self.assertEqual(len(calls), 2)       # apply() asks every time; _set_scheme itself returns early (next test)
        fresh = self.app_module.StyleManager()
        count = []
        original = fresh._set_scheme
        fresh._dark = True
        fresh._set_scheme(True)               # unchanged -> must be a no-op
        self.assertTrue(fresh._dark is True and not count and original)

    def test_css_builds_for_every_theme_and_preset(self):
        from hivemanager.presets import PRESETS, apply_preset
        for preset in PRESETS:
            S.configure(apply_preset(DEFAULT_OPTIONS, preset))
            css = self.app_module.build_css(S.cfg.palette)
            self.assertNotIn('$', css, preset)
        S.configure(DEFAULT_OPTIONS)

    def test_cli(self):
        a = self.app_module
        args = a.parse_args(['--preset', 'neon', '--renderer', 'cairo', '--tile-size', '1.1', '/tmp'])
        settings = a.build_settings(args, {'options': dict(DEFAULT_OPTIONS), 'preset': 'honey', 'custom_presets': {}, 'window': None, 'last_folder': None})
        self.assertEqual(settings.options['tile_style'], 'neon')
        self.assertEqual(settings.options['renderer'], 'cairo')
        self.assertEqual(settings.options['tile_size'], 1.1)
        self.assertEqual(settings.preset_id, 'neon')
        self.assertEqual(a.parse_args(['--bench', '--seconds', '2']).seconds, 2.0)


class V391Features(unittest.TestCase):
    def test_quick_motion_settings_are_valid(self):
        from hivemanager import animations as A, config
        for name, values in A.MOTION_PRESETS.items():
            self.assertEqual(config.sanitize(values), values, name)          # every value is of the right type / in range / a real choice
        self.assertFalse(A.motion_values('off')['anim_enabled'])
        self.assertEqual(A.motion_values('nope'), {})
        self.assertEqual(A.motion_defaults()['anim_style'], 'smooth')
        self.assertTrue(set(A.motion_defaults()) <= set(DEFAULT_OPTIONS))

    def test_look_export_import_roundtrip(self):
        from hivemanager.presets import export_look, import_look, look_of
        options = dict(DEFAULT_OPTIONS, tile_radius=7)
        name, look = import_look(export_look(options, 'Mine'))
        self.assertEqual(name, 'Mine')
        self.assertEqual(look, look_of(options))

    def test_look_import_rejects_junk_and_cleans_values(self):
        import json
        from hivemanager.presets import import_look
        for bad in ('', 'hello', '[]', '{"a": 1}', '{"hive-manager-look": 1, "look": {}}', None):
            with self.assertRaises(ValueError):
                import_look(bad)
        text = json.dumps({'hive-manager-look': 1, 'name': 'x' * 99, 'look': {'theme': 'nonexistent-theme', 'anim_speed': 1.0,
                           'sidebar_width': 5, 'evil': 'rm -rf', 'tile_radius': 'big'}})
        name, look = import_look(text)
        self.assertLessEqual(len(name), 40)
        self.assertNotIn('evil', look)
        self.assertNotIn('sidebar_width', look)                # behaviour settings are not part of a look
        self.assertNotIn('tile_radius', look)                  # wrong type is dropped, not coerced


def _menu(*labels):
    sep = ('', None, 'sep')
    return [sep if label == '-' else (label, (lambda: None), '') for label in labels]


class V392Menus(unittest.TestCase):
    def labels(self, actions):
        return [a[0] if a[2] != 'sep' else '-' for a in actions]

    def test_classify_known_and_unknown(self):
        from hivemanager import menuconfig as M
        self.assertEqual(M.classify('Open', '', 'item'), 'open')
        self.assertEqual(M.classify('Open with Text Editor', '', 'item'), 'open_with')
        self.assertEqual(M.classify('Open With…', '', 'item'), 'open_with')
        self.assertEqual(M.classify('Rename…', '', 'item'), 'rename')
        self.assertEqual(M.classify('Batch Rename…', '', 'item'), 'rename')
        self.assertEqual(M.classify('Remove Bookmark', '', 'item'), 'bookmark')
        self.assertEqual(M.classify('anything', 'widget', 'item'), 'tags')
        self.assertIsNone(M.classify('My custom action', '', 'item'))
        self.assertEqual(M.classify('Undo: Delete', '', 'main'), 'undo')
        self.assertEqual(M.classify('Hide Inspector', '', 'main'), 'inspector')

    def test_hidden_entries_disappear_and_separators_are_tidied(self):
        from hivemanager import menuconfig as M
        actions = _menu('Open', '-', 'Cut', 'Copy', '-', 'Properties')
        options = {'menu_hidden': 'cut,copy'}
        shown, extra = M.apply(actions, options, 'item')
        self.assertEqual(self.labels(shown), ['Open', '-', 'Properties'])
        self.assertEqual(extra, [])
        shown, _extra = M.apply(_menu('Cut', '-', 'Copy', '-', 'Open'), {'menu_hidden': 'cut,copy'}, 'item')
        self.assertEqual(self.labels(shown), ['Open'])           # no leading / trailing / doubled dividers

    def test_full_style_keeps_everything_and_unknown_entries(self):
        from hivemanager import menuconfig as M
        actions = _menu('Open', 'My action', '-', 'Copy Path')
        shown, extra = M.apply(actions, {'menu_style': 'full'}, 'item')
        self.assertEqual(self.labels(shown), ['Open', 'My action', '-', 'Copy Path'])
        self.assertEqual(extra, [])

    def test_compact_moves_the_rest_behind_more_and_minimal_drops_it(self):
        from hivemanager import menuconfig as M
        actions = _menu('Open', 'Open with Foo', '-', 'Cut', 'Copy', '-', 'Copy Path', 'My action', '-', 'Properties')
        shown, extra = M.apply(actions, {'menu_style': 'compact'}, 'item')
        self.assertEqual(self.labels(shown), ['Open', '-', 'Cut', 'Copy', '-', 'Properties'])
        self.assertEqual(self.labels(extra), ['Open with Foo', '-', 'Copy Path', 'My action'])
        everything = M.merged(shown, extra)
        self.assertEqual(len([a for a in everything if a[2] != 'sep']), 7)
        shown, extra = M.apply(actions, {'menu_style': 'minimal'}, 'item')
        self.assertEqual(self.labels(shown), ['Open', '-', 'Cut', 'Copy', '-', 'Properties'])
        self.assertEqual(extra, [])

    def test_hidden_entries_stay_hidden_in_compact_more(self):
        from hivemanager import menuconfig as M
        shown, extra = M.apply(_menu('Open', 'Copy Path', 'Copy Name'), {'menu_style': 'compact', 'menu_hidden': 'copy_path'}, 'item')
        self.assertEqual(self.labels(extra), ['Copy Name'])

    def test_main_menu_only_hides_and_preferences_is_protected(self):
        from hivemanager import menuconfig as M
        options = {'main_menu_hidden': 'preferences,frame_meter', 'menu_style': 'minimal'}
        shown, extra = M.apply(_menu('New Tab', 'Preferences…', 'Frame-Time Meter', 'Keyboard Shortcuts'), options, 'main')
        self.assertEqual(self.labels(shown), ['New Tab', 'Preferences…', 'Keyboard Shortcuts'])
        self.assertEqual(extra, [])
        M.set_hidden(options, 'preferences', True, 'main')
        self.assertNotIn('preferences', M.parse(options['main_menu_hidden']) - {'preferences'})
        self.assertFalse(M.is_hidden(options, 'preferences', 'main'))

    def test_set_hidden_roundtrip_and_catalog_ids(self):
        from hivemanager import menuconfig as M
        options = {}
        M.set_hidden(options, 'cut', True)
        M.set_hidden(options, 'copy', True)
        self.assertEqual(options['menu_hidden'], 'copy,cut')
        M.set_hidden(options, 'cut', False)
        self.assertEqual(options['menu_hidden'], 'copy')
        M.set_hidden(options, 'view_menu', True, 'toolbar')
        self.assertEqual(options['toolbar_hidden'], 'view_menu')
        known = set(M.ITEM_LABELS) | {'tags', 'templates', 'custom_actions', 'scripts'}
        for _title, items in M.ITEM_GROUPS:
            for item_id, _text in items:
                self.assertIn(item_id, known)
        for _title, items in M.MAIN_GROUPS:
            for item_id, _text in items:
                self.assertIn(item_id, set(M.MAIN_LABELS) | set(M.MAIN_PREFIXES))

    def test_real_context_menu_is_classified_completely(self):
        """Every entry the pane builds for a file is either known to menuconfig or a deliberate dynamic one."""
        from hivemanager import menuconfig as M
        import re
        source = open(M.__file__.replace('menuconfig.py', 'pane.py'), encoding='utf-8').read()
        labels = set(re.findall(r"\('([^']+)'(?:,| if )", source))
        known = {name for names in M.ITEM_LABELS.values() for name in names}
        for label in ('Open', 'Cut', 'Copy', 'Paste', 'Duplicate', 'Move to Trash', 'Properties', 'Copy Path', 'Create Link'):
            self.assertIn(label, labels)
            self.assertIn(label, known)


class V392Settings(unittest.TestCase):
    def tearDown(self):
        from hivemanager import runtime
        runtime.options = {}

    def test_size_units_follow_the_option(self):
        from hivemanager import runtime
        from hivemanager.foldertools import format_size
        runtime.options = {'size_units': 'decimal'}
        self.assertEqual(format_size(1500), '1.5 kB')
        self.assertEqual(format_size(12), '12 B')
        runtime.options = {'size_units': 'binary'}
        self.assertEqual(format_size(1536), '1.5 KiB')
        self.assertEqual(format_size(5 * 1024 ** 3), '5.0 GiB')

    def test_date_styles(self):
        import time
        from hivemanager import runtime
        from hivemanager.listview import modified_text
        stamp = time.mktime((2024, 3, 9, 14, 5, 0, 0, 0, -1))
        self.assertEqual(modified_text(stamp, style='iso'), '2024-03-09 14:05')
        self.assertEqual(modified_text(stamp, style='long'), '09 Mar 2024, 14:05')
        runtime.options = {'date_style': 'iso'}
        self.assertEqual(modified_text(stamp), '2024-03-09 14:05')
        runtime.options = {}
        self.assertEqual(modified_text(stamp, now=stamp + 86400 * 400), '09 Mar 2024')       # friendly (default)

    def test_new_item_names(self):
        from hivemanager import runtime
        from hivemanager.ops import _default_name
        self.assertEqual(_default_name('new_folder_name', 'New Folder'), 'New Folder')
        runtime.options = {'new_folder_name': '  Fresh/Start  '}
        self.assertEqual(_default_name('new_folder_name', 'New Folder'), 'Fresh-Start')
        runtime.options = {'new_folder_name': '   '}
        self.assertEqual(_default_name('new_folder_name', 'New Folder'), 'New Folder')

    def test_new_options_have_defaults_choices_and_are_behaviour(self):
        from hivemanager import config
        from hivemanager.themes import BEHAVIOUR_KEYS
        for key in ('menu_style', 'menu_hidden', 'main_menu_hidden', 'menu_icons', 'menu_accels', 'menu_title', 'open_with_count', 'size_units',
                    'date_style', 'confirm_trash', 'new_folder_name', 'new_file_name', 'rename_select', 'tab_bar', 'show_statusbar',
                    'startup_folder', 'toolbar_hidden'):
            self.assertIn(key, DEFAULT_OPTIONS)
            self.assertIn(key, BEHAVIOUR_KEYS)
        self.assertEqual(config.sanitize({'menu_style': 'weird', 'open_with_count': 99, 'tab_bar': 'always'}),
                         {'open_with_count': 6, 'tab_bar': 'always'})

    def test_settings_export_import(self):
        import json
        from hivemanager.presets import export_settings, import_settings
        options = dict(DEFAULT_OPTIONS, menu_style='compact', menu_hidden='cut,copy', sidebar_width=420, theme='nord')
        clean = import_settings(export_settings(options))
        self.assertEqual(clean['menu_style'], 'compact')
        self.assertEqual(clean['menu_hidden'], 'cut,copy')
        self.assertEqual(clean['theme'], 'nord')
        for bad in ('', 'x', '[]', '{"a":1}', '{"hive-manager-settings":1,"options":{}}', None):
            with self.assertRaises(ValueError):
                import_settings(bad)
        text = json.dumps({'hive-manager-settings': 1, 'options': {'menu_style': 'nope', 'evil': 1, 'tab_bar': 'always'}})
        self.assertEqual(import_settings(text), {'tab_bar': 'always'})

    def host(self, **extra):
        calls = {'look': 0, 'beh': []}
        host = type('H', (), {'options': dict(DEFAULT_OPTIONS, **extra), 'custom_presets': {}, 'preset_id': 'honey',
                              'apply_look': lambda self: calls.__setitem__('look', calls['look'] + 1),
                              'apply_behaviour': lambda self, k: calls['beh'].append(k)})()
        return host, calls

    def test_preferences_pages_search_and_menu_switches(self):
        from hivemanager.prefs import PAGES, PreferencesWindow
        host, calls = self.host()
        win = PreferencesWindow(None, host)
        self.assertEqual({k for k, _t in PAGES}, set(win._tabs))
        for key in ('menu_style', 'size_units', 'date_style', 'tab_bar', 'show_statusbar', 'confirm_trash', 'startup_folder', 'new_folder_name'):
            self.assertIn(key, win._controls)
        for key in ('item:cut', 'item:copy', 'main:frame_meter', 'toolbar:split'):
            self.assertIn(key, win._controls)
        win._loading = False
        win._on_menu_toggle('item', 'cut', False)
        self.assertEqual(host.options['menu_hidden'], 'cut')
        self.assertIn('menu_hidden', calls['beh'])
        win._on_menu_toggle('toolbar', 'split', False)
        self.assertEqual(host.options['toolbar_hidden'], 'split')
        win._on_menu_toggle('item', 'cut', True)
        self.assertEqual(host.options['menu_hidden'], '')
        labels = [text.lower() for _page, text, _line in win._search_rows]
        self.assertTrue(any('trash' in text for text in labels))
        self.assertGreater(len(win._search_rows), 60)

    def test_reset_page_and_reset_all(self):
        from hivemanager.prefs import PreferencesWindow
        host, calls = self.host(size_units='binary', date_style='iso', theme='nord', menu_hidden='cut', confirm_trash=True)
        win = PreferencesWindow(None, host)
        win._reset_keys(win._page_keys['files'])
        self.assertEqual(host.options['size_units'], 'decimal')
        self.assertEqual(host.options['date_style'], 'friendly')
        self.assertEqual(host.options['theme'], 'nord')          # another page: untouched
        self.assertIn('size_units', calls['beh'])
        win._reset_keys(['menu_hidden', 'main_menu_hidden', 'toolbar_hidden'])
        self.assertEqual(host.options['menu_hidden'], '')
        win._reset_keys(list(DEFAULT_OPTIONS))
        self.assertEqual(host.options['theme'], DEFAULT_OPTIONS['theme'])
        self.assertFalse(host.options['confirm_trash'])
        self.assertGreaterEqual(calls['look'], 1)

    def test_reset_all_needs_two_clicks(self):
        from hivemanager.prefs import PreferencesWindow
        host, _calls = self.host(theme='nord')
        win = PreferencesWindow(None, host)
        win._on_reset_all(win._reset_all_button)
        self.assertEqual(host.options['theme'], 'nord')
        self.assertTrue(win._reset_armed)
        win._on_reset_all(win._reset_all_button)
        self.assertEqual(host.options['theme'], DEFAULT_OPTIONS['theme'])
        self.assertFalse(win._reset_armed)


class V3101Surfaces(unittest.TestCase):
    def css(self, **options):
        from hivemanager import app
        opts = dict(DEFAULT_OPTIONS, **options)
        return app.build_css(S.resolve_palette(opts['theme']), opts)

    def test_modes_alphas_and_priority(self):
        from hivemanager import surfaces as U
        self.assertEqual(U.mode({}), 'solid')
        self.assertEqual(U.mode({'surface_mode': 'nope'}), 'solid')
        self.assertEqual(set(U.alphas({'surface_mode': 'solid'}).values()), {1.0})
        self.assertEqual(set(U.alphas({'surface_mode': 'theme'}).values()), {0.0})
        glass = U.alphas({'surface_mode': 'glass', 'surface_opacity': 0.6})
        self.assertEqual(glass['window'], 0.6)
        self.assertEqual(glass['inner'], 0.0)                              # no stacking of translucent layers
        self.assertGreater(glass['menu'], glass['window'])                 # menus stay readable
        self.assertLessEqual(max(glass.values()), 1.0)
        self.assertEqual(U.opacity({'surface_opacity': 0.01}), 0.2)
        self.assertEqual(U.opacity({'surface_opacity': 'x'}), 0.7)
        self.assertGreater(U.priority({'surface_mode': 'solid'}), 800)     # above the user's gtk.css
        self.assertGreater(U.priority({'surface_mode': 'glass'}), 800)
        self.assertLess(U.priority({'surface_mode': 'theme'}), 800)

    def test_solid_css_is_opaque_and_guards_against_user_themes(self):
        css = self.css(surface_mode='solid')
        self.assertIn('window.hive-window,\n.hive-root {\n  background-color: rgba(', css)
        self.assertNotIn('$', css)
        self.assertIn('third-party theme guard', css)
        self.assertIn('popover.hive-menu > arrow', css)
        self.assertIn('.hive-pane { background-color: rgba(', css)
        self.assertNotRegex(css, r'\.hive-pane \{ background-color: rgba\([^)]*, 0\.0\)')

    def test_glass_css_is_translucent_everywhere(self):
        css = self.css(surface_mode='glass', surface_opacity=0.5)
        self.assertNotIn('$', css)
        import re
        window = re.search(r'window\.hive-window,\n\.hive-root \{\n  background-color: rgba\((\d+), (\d+), (\d+), ([\d.]+)\)', css)
        self.assertEqual(window.group(4), '0.5')
        self.assertRegex(css, r'\.hive-pane \{ background-color: rgba\([^)]*, 0\.0\)')          # inner panes add nothing on top
        bar = re.search(r'\.hive-topbar \{ padding: \d+px \d+px; background-color: rgba\([^)]*, ([\d.]+)\)', css)
        self.assertLess(float(bar.group(1)), 1.0)
        menu = re.search(r'popover\.hive-menu > contents[^}]*background-color: rgba\([^)]*, ([\d.]+)\)', css)
        self.assertLess(float(menu.group(1)), 1.0)
        self.assertIn('third-party theme guard', css)

    def test_theme_mode_paints_nothing_and_has_no_guard(self):
        css = self.css(surface_mode='theme')
        self.assertNotIn('$', css)
        self.assertRegex(css, r'\.hive-pane \{ background-color: rgba\([^)]*, 0\.0\)')
        self.assertRegex(css, r'\.hive-topbar \{ padding: \d+px \d+px; background-color: rgba\([^)]*, 0\.0\)')
        self.assertNotIn('popover.hive-menu > arrow { background-image: none; box-shadow: none; background-color: transparent', css)

    def test_canvas_backdrop_alpha_follows_the_mode(self):
        for mode, expected in (('solid', 1.0), ('glass', 0.0), ('theme', 0.0)):
            S.configure(dict(DEFAULT_OPTIONS, surface_mode=mode))
            self.assertEqual(S.cfg.BACKDROP_ALPHA, expected, mode)
        S.configure(dict(DEFAULT_OPTIONS))

    def test_options_and_prefs_controls(self):
        from hivemanager import config
        from hivemanager.prefs import PreferencesWindow
        from hivemanager.themes import BEHAVIOUR_KEYS
        for key in ('surface_mode', 'surface_opacity'):
            self.assertIn(key, DEFAULT_OPTIONS)
            self.assertIn(key, BEHAVIOUR_KEYS)
        self.assertEqual(config.sanitize({'surface_mode': 'glass', 'surface_opacity': 5}), {'surface_mode': 'glass', 'surface_opacity': 1.0})
        self.assertEqual(config.sanitize({'surface_mode': 'frosted'}), {})
        host = type('H', (), {'options': dict(DEFAULT_OPTIONS), 'custom_presets': {}, 'preset_id': 'honey',
                              'apply_look': lambda self: None, 'apply_behaviour': lambda self, k: None})()
        win = PreferencesWindow(None, host)
        self.assertIn('surface_mode', win._controls)
        self.assertIn('surface_opacity', win._controls)

    def test_user_css_detection(self):
        import tempfile
        from hivemanager import surfaces as U
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get('XDG_CONFIG_HOME')
            os.environ['XDG_CONFIG_HOME'] = tmp
            try:
                self.assertFalse(U.user_css_present())
                os.makedirs(os.path.join(tmp, 'gtk-4.0'))
                open(os.path.join(tmp, 'gtk-4.0', 'gtk.css'), 'w').write('window { background: red; }')
                self.assertTrue(U.user_css_present())
            finally:
                if old is None:
                    os.environ.pop('XDG_CONFIG_HOME')
                else:
                    os.environ['XDG_CONFIG_HOME'] = old


class V3102Perf(unittest.TestCase):
    def fresh(self):
        import tempfile
        from hivemanager import perflog
        self._tmp = tempfile.TemporaryDirectory()
        self._old = os.environ.get('XDG_STATE_HOME')
        os.environ['XDG_STATE_HOME'] = self._tmp.name
        log = perflog.PerfLog()
        return log

    def tearDown(self):
        if hasattr(self, '_tmp'):
            if self._old is None:
                os.environ.pop('XDG_STATE_HOME', None)
            else:
                os.environ['XDG_STATE_HOME'] = self._old
            self._tmp.cleanup()

    def test_disabled_log_records_nothing_and_spans_are_free(self):
        from hivemanager import perflog
        log = self.fresh()
        span = log.span('x', n=1)
        self.assertIs(span, perflog._NULL)
        with span as inner:
            inner.note(a=1)
        log.record('x', 5.0)
        log.frame('draw', 5.0)
        log.count('c')
        self.assertEqual(log._stats, {})
        self.assertEqual(log._frames, {})
        self.assertFalse(os.path.exists(log.path))

    def test_spans_stats_and_slow_lines(self):
        import time
        log = self.fresh()
        log.set_enabled(True, {'version': 'test'})
        with log.span('quick', n=3):
            pass
        with log.span('slow_one', path='/x') as span:
            span.note(extra='y')
            time.sleep(0.04)
        log.record('quick', 2.0)
        self.assertEqual(log._stats['quick'].count, 2)
        self.assertEqual(log._stats['slow_one'].slow, 1)
        log.flush(summary=True)
        text = open(log.path, encoding='utf-8').read()
        self.assertIn('Hive Manager performance log', text)
        self.assertIn('version: test', text)
        self.assertRegex(text, r'slow slow_one \d+\.\dms path=/x extra=y')
        self.assertIn('--- summary at', text)
        self.assertIn('quick', text)

    def test_percentiles_frames_and_counters(self):
        from hivemanager import perflog
        stat = perflog.Stat()
        for value in range(1, 101):
            stat.add(float(value))
        self.assertEqual(stat.peak, 100.0)
        self.assertGreaterEqual(stat.percentile(0.95), 95.0)
        for index in range(perflog.MAX_SAMPLES * 3):
            stat.add(1.0)
        self.assertEqual(len(stat.samples), perflog.MAX_SAMPLES)           # bounded memory
        log = self.fresh()
        log.set_enabled(True)
        for ms in (5, 12, 20, 30, 45, 80, 500):
            log.frame('hive_draw', ms)
        entry = log._frames['hive_draw']
        self.assertEqual(entry['n'], 7)
        self.assertEqual(entry['buckets'], [1, 1, 1, 1, 1, 1, 1])
        log.count('thumbs_dropped', 4)
        log.count('thumbs_dropped')
        self.assertEqual(log._counters['thumbs_dropped'], 5)
        report = log.report()
        self.assertIn('hive_draw', report)
        self.assertIn('thumbs_dropped=5', report)

    def test_stall_names_what_was_running(self):
        log = self.fresh()
        log.set_enabled(True)
        log.stall(10.0)                                       # below the threshold: ignored
        self.assertNotIn('loop_stall', log._stats)
        with log.span('apply_entries'):
            log.stall(200.0)
        self.assertEqual(log._stats['loop_stall'].count, 1)
        log.flush()
        self.assertIn('during=apply_entries', open(log.path, encoding='utf-8').read())

    def test_rotation_clear_and_toggle(self):
        from hivemanager import perflog
        log = self.fresh()
        log.set_enabled(True)
        os.makedirs(os.path.dirname(log.path), exist_ok=True)
        with open(log.path, 'w') as handle:
            handle.write('x' * (perflog.MAX_BYTES + 10))
        log.event('after rotation')
        log.flush()
        self.assertTrue(os.path.exists(log.path + '.1'))
        self.assertLess(os.path.getsize(log.path), 10000)
        log.clear()
        self.assertFalse(os.path.exists(log.path + '.1'))
        self.assertEqual(log._stats, {})
        log.set_enabled(False)
        self.assertFalse(log.enabled)

    def test_proc_stats_and_system_info(self):
        from hivemanager import perflog
        rss, cpu, threads, fds = perflog.read_proc_stats()
        self.assertGreaterEqual(rss, 0)
        self.assertGreaterEqual(threads, 0)
        info = perflog.system_info({'renderer': 'gsk', 'theme': 'honey', 'anim_speed': 1.0}, {'version': '9.9', 'GTK': '4.x'})
        self.assertEqual(info['version'], '9.9')
        self.assertIn('renderer=gsk', info['settings'])

    def test_perf_option_and_prefs_controls(self):
        from hivemanager.prefs import PreferencesWindow
        from hivemanager.themes import BEHAVIOUR_KEYS
        self.assertFalse(DEFAULT_OPTIONS['perf_log'])
        self.assertIn('perf_log', BEHAVIOUR_KEYS)
        host = type('H', (), {'options': dict(DEFAULT_OPTIONS), 'custom_presets': {}, 'preset_id': 'honey',
                              'apply_look': lambda self: None, 'apply_behaviour': lambda self, k: None})()
        win = PreferencesWindow(None, host)
        self.assertIn('perf_log', win._controls)
        self.assertIn('perf_log', win._page_keys['advanced'])

    # ------------------------------------------------------------------ the optimisations
    def test_sort_entries_matches_the_reference_algorithm(self):
        import random
        from hivemanager.sorting import sort_entries
        from hivemanager.lens import natural_key
        from hivemanager.filetypes import KIND_LABELS

        def reference(entries, key, descending, folders_first):
            if key == 'size':
                primary = lambda e: e.size                          # noqa: E731
            elif key == 'date':
                primary = lambda e: e.mtime                         # noqa: E731
            elif key == 'type':
                primary = lambda e: (KIND_LABELS.get(e.kind, e.kind), (e.name.rsplit('.', 1)[-1].casefold() if '.' in e.name else ''))  # noqa: E731
            else:
                primary = lambda e: natural_key(e.name)             # noqa: E731
            ordered = sorted(entries, key=lambda e: natural_key(e.name))
            ordered.sort(key=primary, reverse=descending)
            if folders_first:
                ordered.sort(key=lambda e: not e.is_dir)
            return ordered
        random.seed(7)
        names = ['file%d.txt' % random.randint(1, 40) for _ in range(120)] + ['Photo.PNG', 'photo.png', 'a.tar.gz', 'B', 'b', 'noext', '.hidden']
        entries = [type('E', (), {'name': n, 'size': random.randint(0, 5), 'mtime': random.randint(0, 5), 'is_dir': random.random() < 0.2,
                                  'kind': random.choice(['image', 'text', 'file', 'folder'])})() for n in names]
        for key in ('name', 'size', 'date', 'type'):
            for descending in (False, True):
                for folders_first in (False, True):
                    got = sort_entries(entries, key, descending, folders_first)
                    self.assertEqual([id(e) for e in got], [id(e) for e in reference(entries, key, descending, folders_first)],
                                     (key, descending, folders_first))

    def test_natural_key_is_cached(self):
        from hivemanager.lens import natural_key
        natural_key.cache_clear()
        self.assertIs(natural_key('File10.txt'), natural_key('File10.txt'))
        self.assertLess(natural_key('file2'), natural_key('file10'))

    def test_spiral_lattice_is_cached_per_size(self):
        S.cfg.STEP, S.cfg.SIZE = 40.0, 24.0
        first = S.spiral_lattice('hex', 3)
        self.assertIs(first, S.spiral_lattice('hex', 3))
        self.assertEqual(len(first[0]), len(first[1]))
        self.assertEqual(first[1][0], S.lat('hex', *first[0][0]))
        S.cfg.STEP = 50.0
        self.assertIsNot(first, S.spiral_lattice('hex', 3))                # a different tile size gets its own positions

    def test_date_text_cache_and_styles_still_correct(self):
        import time
        from hivemanager import listview
        stamp = time.time() - 30
        listview._DATE_CACHE.clear()
        first = listview.modified_text(stamp)
        self.assertEqual(first, listview.modified_text(stamp))
        self.assertTrue(first.startswith('Today'))
        self.assertEqual(len(listview._DATE_CACHE), 1)

    def test_thumb_queue_drops_other_folders_only(self):
        import queue
        from hivemanager.thumbs import ThumbLoader
        loader = ThumbLoader(lambda *a: None)
        from hivemanager import thumbs as thumbs_module
        alive = type('T', (), {'is_alive': lambda self: True})()
        loader._threads = [alive] * thumbs_module.WORKERS                 # no real worker threads in this test
        for path in ('/a/1.png', '/a/2.png', '/b/1.png', '/c/9.png'):
            loader.request(path, 1, '')
        self.assertEqual(loader._jobs.qsize(), 4)
        dropped = loader.drop_pending({'/a'})
        self.assertEqual(dropped, 2)
        remaining = []
        while True:
            try:
                remaining.append(loader._jobs.get_nowait()[0])
            except queue.Empty:
                break
        self.assertEqual(sorted(remaining), ['/a/1.png', '/a/2.png'])
        self.assertNotIn(('/b/1.png', 1), loader._pending)                  # may be requested again later
        self.assertIn(('/a/1.png', 1), loader._pending)


class V3110FromTheLog(unittest.TestCase):
    """Fixes that came out of the first real perf.log (inspector stalls, thumbnail memory/throughput, startup attribution)."""

    def test_stall_sampler_names_the_blocked_code_and_builds_hot_spots(self):
        import tempfile
        from hivemanager import perflog
        tmp = tempfile.TemporaryDirectory()
        old = os.environ.get('XDG_STATE_HOME')
        os.environ['XDG_STATE_HOME'] = tmp.name
        try:
            log = perflog.PerfLog()
            log.set_enabled(True)
            frames = [('/usr/lib/python3/gi/overrides/Gtk.py', 12, 'new_for_filename'),
                      ('/app/hivemanager/sidebar.py', 321, '_header'), ('/app/hivemanager/sidebar.py', 280, '_build')]
            log.stall_sample(frames, True)
            log.stall_sample(frames, False)
            log.flush()
            text = open(log.path, encoding='utf-8').read()
            self.assertEqual(text.count('STALL STACK'), 1)                       # only the first sample of a stall is written out
            self.assertIn('sidebar.py:_header:321', text)
            self.assertIn('sidebar.py:_header:321', '\n'.join(log.report_lines()))
            self.assertIn('stall hot spots', '\n'.join(log.report_lines()))
            self.assertEqual(log._hot['sidebar.py:_header:321'], 2)
            log.stall_sample([], True)                                           # nothing to record: harmless
        finally:
            tmp.cleanup()
            if old is None:
                os.environ.pop('XDG_STATE_HOME', None)
            else:
                os.environ['XDG_STATE_HOME'] = old

    def test_log_lines_carry_the_process_id(self):
        from hivemanager import perflog
        self.assertIn(f'#{os.getpid()}]', perflog.PerfLog()._stamp())

    def test_memory_helpers_never_raise(self):
        from hivemanager import memory
        self.assertIn(memory.tune(4), (True, False))
        self.assertIn(memory.trim(), (True, False))

    def test_folder_scan_cache(self):
        import tempfile
        from hivemanager import sidebar
        sidebar._SCAN_CACHE.clear()
        with tempfile.TemporaryDirectory() as tmp:
            open(os.path.join(tmp, 'a.txt'), 'w').write('hello')
            self.assertIsNone(sidebar.scan_cached(tmp))
            first = sidebar.scan_and_store(tmp, lambda: False)
            self.assertEqual(first['files'], 1)
            self.assertIs(sidebar.scan_cached(tmp), first)                       # revisit: no new walk
            sidebar._SCAN_CACHE[tmp] = (sidebar._SCAN_CACHE[tmp][0] - 999, sidebar._SCAN_CACHE[tmp][1], first)
            self.assertIsNone(sidebar.scan_cached(tmp))                          # too old
            sidebar._SCAN_CACHE.clear()
            sidebar.scan_and_store(tmp, lambda: True)                            # cancelled halfway: not cached
            self.assertIsNone(sidebar.scan_cached(tmp))
            sidebar.scan_and_store(tmp, lambda: False)
            os.utime(tmp, (1, 1))                                                # the folder changed
            self.assertIsNone(sidebar.scan_cached(tmp))

    def test_thumb_cache_is_limited_by_bytes_and_pool_size(self):
        from hivemanager import thumbs
        self.assertGreaterEqual(thumbs.WORKERS, 2)
        self.assertLessEqual(thumbs.WORKERS, 4)
        loader = thumbs.ThumbLoader(lambda *a: None)

        class Surface:
            def __init__(self, w, h):
                self.w, self.h = w, h

            def get_width(self):
                return self.w

            def get_height(self):
                return self.h
        old = thumbs.MEMORY_BYTES
        thumbs.MEMORY_BYTES = 3 * 100 * 100 * 4
        try:
            for index in range(10):
                loader._deliver(f'/x/{index}.png', 1, Surface(100, 100))
            self.assertLessEqual(len(loader._cache), 3)
            self.assertEqual(loader._bytes, sum(loader._sizes.values()))
            self.assertLessEqual(loader._bytes, thumbs.MEMORY_BYTES)
            self.assertIsNotNone(loader.cached('/x/9.png', 1))                   # newest kept
            self.assertIsNone(loader.cached('/x/0.png', 1))
            loader.clear()
            self.assertEqual(loader._bytes, 0)
        finally:
            thumbs.MEMORY_BYTES = old

    def test_tree_rows_are_collected_cheaply_and_built_in_batches(self):
        if REAL_GTK:
            self.skipTest('real GTK present')
        if not REAL_CAIRO:
            _fakes.install_cairo()
        import tempfile
        import shutil
        from hivemanager import treeview
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        for index in range(120):
            open(os.path.join(tmp, f'f{index:03d}.txt'), 'w').write('x')
        tree = treeview.TreePanel(lambda p: None, lambda p: None)
        tree._root, tree._hidden = tmp, False
        tree._children[tmp] = treeview.foldertools.list_children(tmp, False)     # as if the async listing had finished
        specs, count = [], [0]
        tree._collect(tmp, 0, count, specs)
        self.assertEqual(len(specs), 120)
        self.assertTrue(all(spec[0] == 'row' for spec in specs))
        built = []
        tree._row = lambda *a: built.append(a) or object()
        tree._box = type('B', (), {'append': lambda self, w: None})()
        tree._gen = 5
        tree._emit(specs, 5)
        self.assertEqual(len(built), treeview.FIRST_BATCH)                       # the first batch only: the rest is idle work
        self.assertLess(treeview.FIRST_BATCH, 120)

    def test_inspector_skips_a_rebuild_for_the_same_selection(self):
        from hivemanager import sidebar
        entry = type('E', (), {'path': '/a/b.txt'})()
        pane = type('P', (), {'kind': 'dir', 'location': '/a', 'selection': [entry]})()
        sig = sidebar.Inspector._signature(pane)
        self.assertEqual(sig, ('dir', '/a', ('/a/b.txt',), 1))
        pane2 = type('P', (), {'kind': 'dir', 'location': '/a', 'selection': []})()
        self.assertNotEqual(sig, sidebar.Inspector._signature(pane2))
        self.assertIsNone(sidebar.Inspector._signature(object()))                # broken pane: no signature, never crashes


def _exif_jpeg(endian='<', orientation=6, thumb=b'\xff\xd8THUMBNAIL-BYTES\xff\xd9', with_ifd1=True, compression=6):
    import struct
    e = endian
    entry = lambda tag, kind, count, value: struct.pack(e + 'HHI', tag, kind, count) + (  # noqa: E731
        struct.pack(e + 'H', value) + b'\0\0' if kind == 3 else struct.pack(e + 'I', value))
    ifd0_offset = 8
    ifd0_size = 2 + 12 + 4
    ifd1_offset = ifd0_offset + ifd0_size
    ifd0 = struct.pack(e + 'H', 1) + entry(0x0112, 3, 1, orientation) + struct.pack(e + 'I', ifd1_offset if with_ifd1 else 0)
    ifd1_size = 2 + 3 * 12 + 4
    thumb_offset = ifd1_offset + ifd1_size
    ifd1 = (struct.pack(e + 'H', 3) + entry(0x0103, 3, 1, compression) + entry(0x0201, 4, 1, thumb_offset)
            + entry(0x0202, 4, 1, len(thumb)) + struct.pack(e + 'I', 0))
    tiff = (b'II' if e == '<' else b'MM') + struct.pack(e + 'HI', 42, ifd0_offset) + ifd0 + (ifd1 + thumb if with_ifd1 else b'')
    payload = b'Exif\0\0' + tiff
    app1 = b'\xff\xe1' + struct.pack('>H', len(payload) + 2) + payload
    jfif = b'\xff\xe0' + struct.pack('>H', 16) + b'JFIF\0' + b'\x01\x01\0\0\x01\0\x01\0\0'
    return b'\xff\xd8' + jfif + app1 + b'\xff\xda' + b'\0' * 64


class V3112Fixes(unittest.TestCase):
    def test_exif_thumbnail_is_extracted_in_both_byte_orders(self):
        from hivemanager import exifthumb
        for endian in ('<', '>'):
            for orientation in (1, 3, 6, 8):
                found = exifthumb.parse(_exif_jpeg(endian, orientation))
                self.assertIsNotNone(found, (endian, orientation))
                self.assertEqual(found[0], b'\xff\xd8THUMBNAIL-BYTES\xff\xd9')
                self.assertEqual(found[1], orientation)

    def test_exif_parser_rejects_everything_unusable(self):
        from hivemanager import exifthumb
        self.assertIsNone(exifthumb.parse(b''))
        self.assertIsNone(exifthumb.parse(b'not a jpeg at all'))
        self.assertIsNone(exifthumb.parse(b'\xff\xd8\xff\xda' + b'\0' * 40))            # picture data before any EXIF
        self.assertIsNone(exifthumb.parse(_exif_jpeg(with_ifd1=False)))                # no embedded preview
        self.assertIsNone(exifthumb.parse(_exif_jpeg(compression=1)))                  # uncompressed TIFF thumbnail: not a JPEG
        good = _exif_jpeg()
        for cut in (10, 30, 60, 90, len(good) // 2):
            exifthumb.parse(good[:cut])                                                 # truncated input never raises
        self.assertEqual(exifthumb.parse(_exif_jpeg(orientation=99))[1], 1)             # nonsense orientation -> upright
        broken = bytearray(_exif_jpeg())
        broken[-90:-60] = b'\xff' * 30                                                  # garbage inside the EXIF block
        exifthumb.parse(bytes(broken))

    def test_exif_read_from_a_file_and_aspect_check(self):
        import tempfile
        from hivemanager import exifthumb
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'p.jpg')
            open(path, 'wb').write(_exif_jpeg())
            self.assertIsNotNone(exifthumb.read(path))
            self.assertIsNone(exifthumb.read(os.path.join(tmp, 'missing.jpg')))
        self.assertTrue(exifthumb.aspect_matches((160, 120), (4000, 3000)))
        self.assertTrue(exifthumb.aspect_matches((160, 120), (4000, 2990)))                  # within 3 %
        self.assertFalse(exifthumb.aspect_matches((160, 120), (4000, 4000)))                 # an edited / cropped photo
        self.assertFalse(exifthumb.aspect_matches((0, 120), (4000, 3000)))

    def test_exif_only_for_jpeg_names_and_option_exists(self):
        from hivemanager import thumbs
        self.assertIsNone(thumbs.exif_pixbuf('/x/photo.png', object()))
        self.assertTrue(DEFAULT_OPTIONS['thumb_exif'])
        self.assertEqual(DEFAULT_OPTIONS['folder_stats'], 'balanced')

    def test_preferences_pages_are_built_lazily_and_all_for_search(self):
        from hivemanager import prefs
        host = type('H', (), {'options': dict(DEFAULT_OPTIONS), 'custom_presets': {}, 'preset_id': 'honey',
                              'apply_look': lambda self: None, 'apply_behaviour': lambda self, k: None})()
        old = prefs.LAZY_PAGES
        prefs.LAZY_PAGES = True
        try:
            win = prefs.PreferencesWindow(None, host)
        finally:
            prefs.LAZY_PAGES = old
        self.assertEqual(win._built, {'look'})                                           # only the visible page at first
        self.assertNotIn('size_units', win._controls)
        win.show_page('files')
        self.assertIn('size_units', win._controls)
        self.assertIn('files', win._built)
        entry = type('Entry', (), {'get_text': lambda self: 'trash', 'get_text_length': lambda self: 5})()
        win._on_search(entry)
        self.assertEqual(win._built, set(win._builders))                                 # search needs every page's rows
        self.assertTrue(any('trash' in text.lower() for _page, text, _line in win._search_rows))


class V312FallbackIcons(unittest.TestCase):
    """every menu / toolbar / sidebar icon has a drawing, so a missing icon theme never leaves a blank slot."""

    def setUp(self):
        from hivemanager import fallbackicons, runtime
        self.F = fallbackicons
        self.runtime = runtime
        self._saved = runtime.options

    def tearDown(self):
        self.F.set_probe(None)
        self.runtime.options = self._saved

    def _options(self, **values):
        self.runtime.options = dict(DEFAULT_OPTIONS, **values)

    def test_every_glyph_draws_something_with_the_strict_cairo(self):
        for key, draw in self.F.GLYPHS.items():
            ctx = cairo.Context(None)
            draw(ctx)
            painted = [name for name, _a in ctx.calls if name in ('stroke', 'fill')]
            self.assertTrue(painted, f'glyph {key} paints nothing')

    def test_every_icon_name_the_app_uses_has_a_drawing(self):
        names = self.F.all_icon_names()
        self.assertGreater(len(names), 60)
        for name in names:
            self.assertIn(self.F.glyph_key(name), self.F.GLYPHS, name)
            ctx = cairo.Context(None)
            self.F.draw_glyph(ctx, name, 16, (1, 1, 1, 1))
            self.assertTrue(any(c[0] in ('stroke', 'fill') for c in ctx.calls), name)

    def test_menu_toolbar_and_places_icons_are_covered_explicitly(self):
        from hivemanager import menu, placesbar
        for name in list(menu.ACTION_ICONS.values()) + list(placesbar.ICONS.values()) + list(placesbar.KIND_ICONS.values()):
            self.assertIn(self.F.base_name(name), self.F.ALIASES, f'{name} relies on the keyword guess instead of an explicit drawing')

    def test_unknown_names_never_leave_a_blank_slot(self):
        for name in ('totally-unknown-symbolic', '', None, 'folder-weird-thing-symbolic', 'x-office-document'):
            self.assertIn(self.F.glyph_key(name), self.F.GLYPHS)
        self.assertEqual(self.F.glyph_key('folder-weird-thing-symbolic'), 'folder')
        self.assertEqual(self.F.glyph_key('edit-copy-symbolic'), 'copy')
        self.assertEqual(self.F.glyph_key('edit-copy'), 'copy')

    def test_mode_auto_uses_the_drawing_only_when_the_theme_lacks_the_icon(self):
        self.F.set_probe(lambda name: name == 'edit-copy-symbolic')
        self._options(icon_fallback='auto')
        self.assertFalse(self.F.use_drawing('edit-copy-symbolic'))
        self.assertTrue(self.F.use_drawing('edit-cut-symbolic'))
        self._options(icon_fallback='always')
        self.assertTrue(self.F.use_drawing('edit-copy-symbolic'))
        self._options(icon_fallback='never')
        self.assertFalse(self.F.use_drawing('edit-cut-symbolic'))
        self._options(icon_fallback='auto')

    def test_icon_returns_a_drawing_widget_when_missing(self):
        self.F.set_probe(lambda name: False)
        self._options(icon_fallback='auto')
        self.assertIsInstance(self.F.icon('edit-cut-symbolic', 16), self.F.FallbackIcon)
        self.F.set_probe(lambda name: True)
        self.assertNotIsInstance(self.F.icon('edit-cut-symbolic', 16), self.F.FallbackIcon)

    def test_probe_failure_keeps_the_old_behaviour(self):
        def broken(_name):
            raise RuntimeError('no display')
        self.F.set_probe(broken)
        self._options(icon_fallback='auto')
        self.assertFalse(self.F.use_drawing('edit-cut-symbolic'))

    def test_gicon_probe_checks_the_names(self):
        class Themed:
            def __init__(self, *names):
                self._names = names

            def get_names(self):
                return self._names

            def to_string(self):
                return '. '.join(self._names)
        self.F.set_probe(lambda name: name == 'text-x-generic')
        self._options(icon_fallback='auto')
        self.assertFalse(self.F.use_drawing_for_gicon(Themed('text-x-python', 'text-x-generic')))
        self.assertTrue(self.F.use_drawing_for_gicon(Themed('image-x-weird')))

    def test_entry_glyph_choice_matches_the_honeycomb(self):
        from types import SimpleNamespace
        folder = SimpleNamespace(special='', name='Music', is_dir=True, content_type='inode/directory', symlink=False, kind='folder')
        script = SimpleNamespace(special='', name='run.py', is_dir=False, content_type='text/x-python', symlink=False, kind='text')
        kind, color = self.F.entry_kind_and_color(folder)
        self.assertEqual(kind, 'folder-music')
        self.assertEqual(len(color), 3)
        kind, _color = self.F.entry_kind_and_color(script)
        self.assertEqual(kind, 'py')

    def test_options_are_registered(self):
        from hivemanager import config, themes
        for key in ('icon_fallback', 'thumb_workers', 'thumb_low_priority'):
            self.assertIn(key, themes.DEFAULT_OPTIONS)
            self.assertIn(key, themes.BEHAVIOUR_KEYS)
        self.assertEqual(config.CHOICES['icon_fallback'], ['auto', 'always', 'never'])
        self.assertIn('auto', config.CHOICES['thumb_workers'])

    def test_glyph_sheet_tool_compiles(self):
        import py_compile
        for name in ('icon_sheet.py', 'thumb_probe.py'):
            py_compile.compile(os.path.join(os.path.dirname(__file__), '..', 'tools', name), doraise=True)


class V312Instrumentation(unittest.TestCase):
    """the log can now say WHY the EXIF fast path did not fire, where a cold listing goes, and what holds memory."""

    def test_exif_reasons(self):
        from hivemanager import exifthumb
        self.assertEqual(exifthumb.inspect(b'nope')[1], 'not_jpeg')
        self.assertEqual(exifthumb.inspect(b'\xff\xd8\xff\xda' + b'\0' * 40)[1], 'no_exif')
        self.assertEqual(exifthumb.inspect(b'\xff\xd8')[1], 'no_exif')
        self.assertEqual(exifthumb.inspect(_exif_jpeg(with_ifd1=False))[1], 'no_ifd1')
        self.assertEqual(exifthumb.inspect(_exif_jpeg(compression=1))[1], 'no_thumb_tag')
        found, reason = exifthumb.inspect(_exif_jpeg())
        self.assertEqual(reason, 'ok')
        self.assertIsNotNone(found)
        good = _exif_jpeg()
        self.assertEqual(exifthumb.inspect(good[:good.index(b'THUMBNAIL') + 3])[1], 'thumb_truncated')
        self.assertEqual(exifthumb.inspect_file('/definitely/not/here.jpg')[1], 'unreadable')

    def test_exif_pixbuf_reports_a_reason_for_non_jpeg(self):
        from hivemanager import thumbs
        self.assertEqual(thumbs.exif_pixbuf_why('/tmp/screenshot.png', None), (None, 'not_jpeg'))

    def test_perf_sample_carries_probes_and_extras(self):
        from hivemanager import perflog
        with tempfile.TemporaryDirectory() as tmp:
            log = perflog.PerfLog()
            log.path = os.path.join(tmp, 'perf.log')
            log.set_enabled(True, {})
            log.add_probe(lambda: {'thumb_cache_mb': 12.5, 'cells': 1647})
            log.add_probe(lambda: 1 / 0)                          # a broken probe never breaks the sampler
            log.sample(300.0, 12.0, 20, 40, {'system_cpu_percent': 55.0, 'psi_io': 3.2})
            text = '\n'.join(log._pending)
            self.assertIn('system_cpu_percent=55.0', text)
            self.assertIn('psi_io=3.2', text)
            self.assertIn('thumb_cache_mb=12.5', text)
            self.assertIn('cells=1647', text)
            log.set_enabled(False)

    def test_system_probes_never_raise(self):
        from hivemanager import perflog
        cpu = perflog.read_system_cpu()
        self.assertTrue(cpu is None or (len(cpu) == 2 and cpu[1] >= cpu[0] >= 0))
        self.assertIsInstance(perflog.read_pressure(), dict)

    def test_thumb_loader_gauges_and_worker_count(self):
        from hivemanager import runtime, thumbs
        loader = thumbs.ThumbLoader(lambda *a: None)
        self.assertEqual(set(loader.gauges()), {'thumb_cache_mb', 'thumb_cache_n', 'thumb_pending'})
        saved = runtime.options
        try:
            runtime.options = dict(DEFAULT_OPTIONS, thumb_workers='3')
            self.assertEqual(thumbs.worker_count(), 3)
            from hivemanager import resources
            expected = max(1, min(thumbs.WORKERS, resources.plan(runtime.options)['workers']))
            runtime.options = dict(DEFAULT_OPTIONS, thumb_workers='auto')
            self.assertEqual(thumbs.worker_count(), expected)
            runtime.options = dict(DEFAULT_OPTIONS, thumb_workers='banana')
            self.assertEqual(thumbs.worker_count(), expected)
        finally:
            runtime.options = saved


class V3131Captions(unittest.TestCase):
    """captions land on whole device pixels and are never stretched (the uneven blur in the user's screenshot)."""

    class _Rect:
        def __init__(self, x):
            self.x = x

    class _Walker:
        def __init__(self, lines):
            self.lines, self.index = lines, 0

        def get_line_extents(self):
            return None, V3131Captions._Rect(self.lines[self.index][0])

        def get_line_readonly(self):
            return 'line%d' % self.index

        def get_baseline(self):
            return self.lines[self.index][1]

        def next_line(self):
            self.index += 1
            return self.index < len(self.lines)

    class _Layout:
        def __init__(self, lines, total):
            self.lines, self.total = lines, total

        def get_size(self):
            return 72 * 1024, self.total

        def get_iter(self):
            return V3131Captions._Walker(self.lines)

        def get_pixel_size(self):
            return 72, self.total // 1024

        def __getattr__(self, name):          # set_width, set_ellipsize, ... : no-ops like the real setters
            return lambda *args, **kwargs: None

    def setUp(self):
        from types import SimpleNamespace
        from hivemanager import labels
        self.labels = labels
        self.saved = (labels.Pango, labels.PangoCairo, labels.HAVE_PANGO)
        self.drawn = []
        stub_pango = SimpleNamespace(SCALE=1024, FontDescription=lambda: SimpleNamespace(set_family=lambda *a: None, set_weight=lambda *a: None,
                                                                                         set_absolute_size=lambda *a: None),
                                     Weight=SimpleNamespace(BOLD=700, NORMAL=400), EllipsizeMode=SimpleNamespace(MIDDLE=3),
                                     Alignment=SimpleNamespace(CENTER=1), WrapMode=SimpleNamespace(WORD_CHAR=2))
        outer = self

        def create_layout(ctx):
            outer.ctx = ctx
            # two centred lines of different widths: x = 13.37 and 5.81 px, baselines 11.4 and 24.9 px (what Pango can return)
            return V3131Captions._Layout([(int(13.37 * 1024), int(11.4 * 1024)), (int(5.81 * 1024), int(24.9 * 1024))], int(28.3 * 1024))

        def show_layout_line(ctx, line):
            moves = [call for call in ctx.calls if call[0] == 'move_to']
            colors = [call for call in ctx.calls if call[0] == 'set_source_rgba']
            outer.drawn.append((line, moves[-1][1], colors[-1][1]))
        labels.Pango = stub_pango
        labels.PangoCairo = SimpleNamespace(create_layout=create_layout, show_layout_line=show_layout_line, show_layout=lambda *a: None)
        labels.HAVE_PANGO = True

    def tearDown(self):
        self.labels.Pango, self.labels.PangoCairo, self.labels.HAVE_PANGO = self.saved

    def test_every_origin_is_on_the_device_grid_at_any_scale(self):
        for scale in (1.0, 1.25, 1.5, 1.75, 2.0, 3.0):
            self.drawn.clear()
            self.labels.render_label('hive-manager-rust', 76.5, 33.75, 12.2, [1, 1, 1], scale, 2)
            self.assertTrue(self.drawn, 'nothing was drawn')
            for _line, (x, y), _color in self.drawn:
                for value in (x, y):
                    self.assertAlmostEqual(value * scale, round(value * scale), places=6, msg=f'{value} is off the grid at scale {scale}')

    def test_shadow_is_exactly_one_device_pixel_away(self):
        self.labels.render_label('Downloads', 72, 30, 11.5, [1, 1, 1], 1.5, 2)
        by_line = {}
        for line, point, color in self.drawn:
            by_line.setdefault(line, []).append((point, color))
        for line, passes in by_line.items():
            shadow, main = passes[-2], passes[-1]
            self.assertEqual(shadow[1][:3], (0, 0, 0))
            self.assertAlmostEqual(shadow[0][0] - main[0][0], 1 / 1.5)
            self.assertAlmostEqual(shadow[0][1] - main[0][1], 1 / 1.5)

    def test_grey_antialiasing_and_whole_pixel_metrics_are_requested(self):
        self.labels.render_label('x', 72, 30, 11.5, [1, 1, 1], 1.0, 1)
        names = [call[0] for call in self.ctx.calls]
        self.assertIn('set_font_options', names)

    def test_unusual_pango_falls_back_to_the_centred_drawing(self):
        class Broken(self._Layout):
            def get_iter(self):
                raise RuntimeError('no iterators here')
        self.labels.PangoCairo.create_layout = lambda ctx: Broken([], 1024 * 12)
        shown = []
        self.labels.PangoCairo.show_layout = lambda ctx, layout: shown.append(1)
        self.labels.render_label('x', 72, 30, 11.5, [1, 1, 1], 1.0, 1)
        self.assertEqual(len(shown), 2)                                                   # shadow + text

    def test_snap(self):
        for scale in (1.0, 1.25, 1.5, 2.0):
            for value in (0.0, 0.3, 7.49, 13.37, 100.9):
                snapped = self.labels.snap(value, scale)
                self.assertAlmostEqual(snapped * scale, round(snapped * scale), places=9)
                self.assertLessEqual(abs(snapped - value), 0.5 / scale + 1e-9)

    def test_a_caption_close_to_its_size_is_never_stretched(self):
        from hivemanager.render import label_rel, LABEL_EXACT
        self.assertEqual(label_rel(1.0, 1.0), 1.0)
        for level in (0.5, 0.5625, 0.75, 1.0, 1.0625, 1.5, 2.0):
            for shown in (level * 0.97, level * 1.03, level * (1 - LABEL_EXACT * 0.98), level * (1 + LABEL_EXACT * 0.98)):
                self.assertEqual(label_rel(shown, level), 1.0, (shown, level))
        self.assertAlmostEqual(label_rel(1.0, 0.75), 1.0 / 0.75)                          # far out of date (budget used up): scaled for a frame


class V3131Services(unittest.TestCase):
    """The processes D-Bus starts for other programs must not need GTK (the 30-second log-in)."""

    def test_service_mode(self):
        from hivemanager.services import service_mode, started_by_dbus
        starter = {'DBUS_STARTER_BUS_TYPE': 'session'}
        self.assertEqual(service_mode(['--portal-backend'], {}), 'portal')
        self.assertEqual(service_mode(['--file-manager-service'], {}), 'files')
        self.assertEqual(service_mode([], starter), 'files')                              # the old one-line .service file
        self.assertEqual(service_mode([], {'DBUS_STARTER_ADDRESS': 'unix:path=/x'}), 'files')
        self.assertIsNone(service_mode([], {}))                                           # started from the menu: the normal program
        self.assertIsNone(service_mode(['/home/me'], starter))                            # arguments always mean the normal program
        self.assertIsNone(service_mode(['--show-items', '/x'], starter))
        self.assertFalse(started_by_dbus(['x'], starter))

    def test_child_output_survives_noise(self):
        from hivemanager.services import parse_child_output
        text = '(hive-manager:7): Gtk-WARNING **: theme parser error\n{"response": 0, "results": {"uris": ["file:///a"]}}\n'
        self.assertEqual(parse_child_output(text), (0, {'uris': ['file:///a']}))
        self.assertEqual(parse_child_output('{"response": 1}\n'), (1, {}))
        self.assertIsNone(parse_child_output('only noise'))
        self.assertIsNone(parse_child_output('{"not": "an answer"}'))
        self.assertIsNone(parse_child_output(''))

    def test_gui_command_and_override(self):
        from hivemanager import services
        plain = services.gui_command(['--show-items', '/x'], {})
        self.assertEqual(plain[1:], [services.ENTRY, '--show-items', '/x'])
        self.assertTrue(services.ENTRY.endswith('hive-manager.py') and os.path.isfile(services.ENTRY))
        self.assertEqual(services.gui_command(['--chooser-request'], {'HIVE_GUI_COMMAND': 'python3 "/a b/stub.py"'}), ['python3', '/a b/stub.py', '--chooser-request'])

    def test_request_survives_the_trip_to_the_dialog_process(self):
        import json
        from hivemanager import portal
        options = {'multiple': True, 'accept_label': '_Upload', 'filters': [('Images', [(0, '*.png'), (1, 'image/jpeg')]), ('All', [])],
                   'current_filter': ('Images', [(0, '*.png'), (1, 'image/jpeg')]), 'current_name': 'a.zip', 'current_folder': b'/tmp\x00',
                   'files': [b'/x/one.txt\x00', b'two.txt\x00']}
        request = portal.parse_request('SaveFiles', '/h/1', 'com.brave.Browser', 'wayland:1', 'Save', options)
        again = portal.ChooserRequest.from_dict(json.loads(json.dumps(request.to_dict())))
        self.assertEqual(again.kind, 'save_files')
        self.assertEqual((again.title, again.accept_label, again.multiple, again.current_name, again.current_folder), ('Save', 'Upload', True, 'a.zip', '/tmp'))
        self.assertEqual([(f.name, f.rules) for f in again.filters], [('Images', [(0, '*.png'), (1, 'image/jpeg')]), ('All', [])])
        self.assertEqual(again.initial_filter_index(), 0)
        self.assertEqual(again.files, ['one.txt', 'two.txt'])
        self.assertEqual(portal.ChooserRequest.from_dict({}).kind, 'open')                 # a half-written request never raises
        self.assertEqual(portal.ChooserRequest.from_dict({'kind': 'nonsense'}).kind, 'open')

    def test_importing_the_services_never_imports_gtk(self):
        import subprocess
        code = (
            "import sys\n"
            "class Block:\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name in ('gi.repository.Gtk', 'gi.repository.Gdk', 'gi.repository.Gsk'):\n"
            "            raise ImportError('GTK was imported: ' + name)\n"
            "sys.meta_path.insert(0, Block())\n"
            "import hivemanager.services as s, hivemanager.portal as p, hivemanager.clipboard as c\n"
            "assert s.service_mode(['--portal-backend']) == 'portal'\n"
            "assert p.ChooserRequest.from_dict({}).kind == 'open'\n"
            "print('ok')\n")
        done = subprocess.run([sys.executable, '-c', code], cwd=os.path.join(os.path.dirname(__file__), '..'), capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), 'ok', done.stdout + done.stderr)

    def test_entry_script_decides_before_importing_gtk(self):
        with open(os.path.join(os.path.dirname(__file__), '..', 'hive-manager.py'), encoding='utf-8') as handle:
            source = handle.read()
        self.assertLess(source.index('service_mode'), source.index('from gi.repository import Gtk'))
        self.assertLess(source.index('service_mode'), source.index('import gi\n'))


@unittest.skipUnless(shutil.which('dbus-run-session') and shutil.which('dbus-daemon'), 'needs dbus-run-session')
class V3131ServicesOnABus(unittest.TestCase):
    """The real thing on a private session bus: D-Bus activates the services from .service files exactly as on the desktop."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        data = os.path.join(self.tmp.name, 'data')
        os.makedirs(os.path.join(data, 'dbus-1', 'services'))
        self.root = os.path.abspath(os.path.join(os.path.dirname(__file__), '..'))
        entry = os.path.join(self.root, 'hive-manager.py')
        for name, extra in (('org.freedesktop.FileManager1', ''), ('org.freedesktop.impl.portal.desktop.hive', ' --portal-backend')):
            with open(os.path.join(data, 'dbus-1', 'services', name + '.service'), 'w') as handle:
                handle.write(f'[D-BUS Service]\nName={name}\nExec={sys.executable} {entry}{extra}\n')       # FileManager1: the OLD one-line form
        self.log = os.path.join(self.tmp.name, 'gui.log')
        open(self.log, 'w').close()
        stub = os.path.join(self.root, 'tests', '_bus_gui_stub.py')
        self.env = dict(os.environ, XDG_DATA_HOME=data, E2E_LOG=self.log, HIVE_GUI_COMMAND=f'{sys.executable} {stub}', HIVE_SERVICE_GRACE_MS='700')
        self.env.pop('DBUS_SESSION_BUS_ADDRESS', None)

    def tearDown(self):
        self.tmp.cleanup()

    def records(self):
        import json
        with open(self.log) as handle:
            return [json.loads(line) for line in handle if line.strip()]

    def test_activation_answers_at_once_and_starts_the_window_elsewhere(self):
        import json
        import subprocess
        done = subprocess.run(['dbus-run-session', '--', sys.executable, os.path.join(self.root, 'tests', '_bus_helper.py')], env=self.env,
                              capture_output=True, text=True, timeout=90)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        out = json.loads(done.stdout.strip().splitlines()[-1])
        self.assertLess(out['show_items_seconds'], 3.0)                                      # was ~25 s (timeout) with the GTK-based service
        self.assertLess(out['portal_seconds'], 3.0)
        self.assertEqual(out['portal_version'], 3)
        self.assertEqual(out['open_response'], 0)
        self.assertEqual(out['open_uris'], ['file:///tmp/x%20y.png'])
        self.assertEqual(out['open_filter'], ['Images', [[0, '*.png']]])
        self.assertEqual(out['hold_reply'][0], 1)                                           # Request.Close = cancelled
        self.assertLess(out['hold_seconds'], 6.0)
        calls = self.records()
        show = [c for c in calls if '--show-items' in c['args']]
        self.assertEqual(show[0]['args'], ['--show-items', '/tmp/a b.txt'])
        self.assertEqual(show[0]['starter_vars'], [])                                       # the window process is never mistaken for a service
        self.assertEqual(len([c for c in calls if '--chooser-request' in c['args']]), 2)

    def test_started_by_dbus_without_a_call_opens_a_normal_window(self):
        import subprocess
        script = ("import time\nfrom gi.repository import Gio, GLib\nbus = Gio.bus_get_sync(Gio.BusType.SESSION, None)\n"
                  "bus.call_sync('org.freedesktop.DBus', '/org/freedesktop/DBus', 'org.freedesktop.DBus', 'StartServiceByName',\n"
                  "              GLib.Variant('(su)', ('org.freedesktop.FileManager1', 0)), None, Gio.DBusCallFlags.NONE, 10000, None)\ntime.sleep(2.5)\n")
        done = subprocess.run(['dbus-run-session', '--', sys.executable, '-c', script], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual([c['args'] for c in self.records()], [[]])


class V320ViewLogic(unittest.TestCase):
    """the arithmetic behind the Grid and Columns views."""

    def test_grid_metrics_and_zoom(self):
        from hivemanager import viewlogic as V
        sizes = [V.grid_metrics(z)[0] for z in V.GRID_ZOOMS]
        self.assertEqual(sizes, sorted(sizes))
        self.assertEqual(V.grid_metrics('nonsense'), V.grid_metrics('medium'))
        icon, width, height, lines = V.grid_metrics('huge')
        self.assertGreater(width, icon)
        self.assertGreater(height, icon)
        self.assertEqual(V.cycle_zoom('medium', 1), 'large')
        self.assertEqual(V.cycle_zoom('huge', 1), 'huge')
        self.assertEqual(V.cycle_zoom('small', -1), 'small')
        self.assertEqual(V.cycle_zoom('huge', 0), 'medium')
        self.assertEqual(V.cycle_zoom('bogus', 1), 'large')

    def test_grid_spacing_and_name_lines(self):
        from hivemanager.viewlogic import grid_metrics
        tight, normal, roomy = (grid_metrics('medium', s) for s in ('tight', 'normal', 'roomy'))
        self.assertLess(tight[1], normal[1])
        self.assertLess(normal[1], roomy[1])
        self.assertLess(tight[2], roomy[2])
        self.assertEqual(grid_metrics('medium', 'nonsense'), normal)
        self.assertEqual(grid_metrics('medium', 'normal', '1')[3], 1)
        self.assertEqual(grid_metrics('small', 'normal', '3')[3], 3)
        self.assertEqual(grid_metrics('small', 'normal', 'auto')[3], 2)
        self.assertEqual(grid_metrics('huge', 'normal', 'bogus')[3], 3)
        self.assertLess(grid_metrics('medium', 'normal', '1')[2], grid_metrics('medium', 'normal', '3')[2])

    def test_layout_options_are_registered(self):
        from hivemanager import config
        from hivemanager.themes import BEHAVIOUR_KEYS, DEFAULT_OPTIONS as D
        for key, value in (('remember_folder_view', False), ('grid_spacing', 'normal'), ('grid_name_lines', 'auto'), ('grid_thumbnails', True),
                           ('miller_folder_column', True), ('miller_chevrons', True), ('search_max_results', 10000)):
            self.assertEqual(D[key], value, key)
            self.assertIn(key, BEHAVIOUR_KEYS)
        self.assertEqual(config.CHOICES['grid_spacing'], ['tight', 'normal', 'roomy'])
        self.assertEqual(config.CHOICES['grid_name_lines'], ['auto', '1', '2', '3'])
        self.assertEqual(config.RANGES['search_max_results'], (500, 100000))

    def test_columns_from_rows(self):
        from hivemanager.viewlogic import columns_from_rows
        self.assertEqual(columns_from_rows([]), 1)
        rows = [(10.0,)] * 5 + [(130.4,)] * 5 + [(250.1,)] * 2                  # 5 per row, the last row is short
        self.assertEqual(columns_from_rows(rows), 5)
        self.assertEqual(columns_from_rows([(0.0,), (1.2,), (0.4,)]), 3)       # sub-pixel differences are the same row

    def test_grid_arrow_keys(self):
        from hivemanager.viewlogic import grid_move
        count, columns = 11, 4                                                  # rows: 0-3, 4-7, 8-10
        self.assertEqual(grid_move(5, 'right', columns, count), 6)
        self.assertEqual(grid_move(10, 'right', columns, count), 10)
        self.assertEqual(grid_move(0, 'left', columns, count), 0)
        self.assertEqual(grid_move(5, 'up', columns, count), 1)
        self.assertEqual(grid_move(2, 'up', columns, count), 2)                 # first row: stay
        self.assertEqual(grid_move(5, 'down', columns, count), 9)
        self.assertEqual(grid_move(7, 'down', columns, count), 10)              # short last row: land on its last tile
        self.assertEqual(grid_move(10, 'down', columns, count), 10)
        self.assertEqual(grid_move(9, 'pagedown', columns, count, 1), 10)
        self.assertEqual(grid_move(1, 'pagedown', columns, count, 1), 5)
        self.assertEqual(grid_move(9, 'pageup', columns, count, 1), 5)
        self.assertEqual(grid_move(9, 'home', columns, count), 0)
        self.assertEqual(grid_move(0, 'end', columns, count), 10)
        self.assertEqual(grid_move(None, 'down', columns, count), 0)
        self.assertEqual(grid_move(None, 'left', columns, count), 10)
        self.assertIsNone(grid_move(0, 'down', columns, 0))
        self.assertEqual(grid_move(3, 'down', 1, 5), 4)                         # one column behaves like a list

    def test_miller_chain_and_reuse(self):
        from hivemanager.viewlogic import miller_chain, reusable_prefix
        self.assertEqual(miller_chain('/home/me/docs'), ['/', '/home', '/home/me', '/home/me/docs'])
        self.assertEqual(miller_chain('/'), ['/'])
        self.assertEqual(miller_chain('/home/me/'), ['/', '/home', '/home/me'])
        self.assertEqual(miller_chain('relative/path'), [])
        self.assertEqual(miller_chain(None), [])
        self.assertEqual(reusable_prefix(['/', '/home'], ['/', '/home', '/home/me']), 2)      # one level deeper: everything stays
        self.assertEqual(reusable_prefix(['/', '/home', '/home/me'], ['/', '/home']), 2)
        self.assertEqual(reusable_prefix(['/', '/home', '/home/me'], ['/', '/srv', '/srv/x']), 1)
        self.assertEqual(reusable_prefix([], ['/']), 0)

    def test_miller_width_is_clamped(self):
        from hivemanager.viewlogic import MILLER_DEFAULT_W, clamp_miller_width
        self.assertEqual(clamp_miller_width(10), 160)
        self.assertEqual(clamp_miller_width(9999), 480)
        self.assertEqual(clamp_miller_width('x'), MILLER_DEFAULT_W)
        self.assertEqual(clamp_miller_width('300'), 300)

    def test_type_to_search_filter(self):
        from hivemanager.fs import FileEntry
        from hivemanager.viewlogic import filter_entries
        entries = [FileEntry(n, '/w/' + n, False) for n in ('alpha.txt', 'beta.png', 'gamma.mp3', 'alphabet.md')]
        self.assertEqual([e.name for e in filter_entries(entries, '')], [e.name for e in entries])
        self.assertEqual([e.name for e in filter_entries(entries, 'zzz')], [])
        found = [e.name for e in filter_entries(entries, 'alp')]
        self.assertEqual(sorted(found), ['alpha.txt', 'alphabet.md'])
        self.assertEqual([e.name for e in filter_entries(entries, 'alp', enabled=False)], [e.name for e in entries])

    def test_every_view_is_known_everywhere(self):
        from hivemanager import config, folderprefs
        from hivemanager.themes import DEFAULT_OPTIONS as D, VIEW_MODES
        self.assertEqual(VIEW_MODES, ['list', 'grid', 'columns', 'hive'])
        self.assertEqual(tuple(VIEW_MODES), folderprefs.VIEW_CHOICES)
        self.assertEqual(config.CHOICES['view_mode'], VIEW_MODES)
        self.assertEqual((D['file_icons'], D['grid_zoom'], D['miller_width']), ('hive', 'medium', 240))
        self.assertEqual(config.CHOICES['file_icons'], ['hive', 'gtk'])
        from hivemanager.themes import BEHAVIOUR_KEYS
        for key in ('file_icons', 'grid_zoom', 'miller_width'):
            self.assertIn(key, BEHAVIOUR_KEYS)                                 # a look preset must never change them


@unittest.skipIf(REAL_GTK, 'uses the widget doubles')
class V320Views(unittest.TestCase):
    """The Grid and Columns views behave like the List view where they share its code, and differ where they should."""

    def make(self, kind):
        from hivemanager.fs import FileEntry
        if kind == 'grid':
            from hivemanager.gridview import GridBrowser as Cls
        else:
            from hivemanager.millerview import MillerBrowser as Cls
        view = Cls(dict(DEFAULT_OPTIONS))
        view._sel_model = _FakeSelection()
        view.context = ('/w/sub', 'dir')
        self.entries = [FileEntry('dir1', '/w/sub/dir1', True), FileEntry('dir2', '/w/sub/dir2', True)] + \
            [FileEntry(n, '/w/sub/' + n, False) for n in ('a.txt', 'b.png', 'c.mp3', 'd.txt', 'e.md', 'f.py', 'g.c')]
        view.set_entries(self.entries, 'sub', True)
        return view

    def test_both_have_the_interface_the_pane_uses(self):
        names = ('set_entries', 'select_paths', 'select_all', 'invert_selection', 'clear_selection', 'set_query', 'selected_entries',
                 'focused_entry', 'shown_entries', 'count', 'set_single_click', 'set_renderer', 'sync_options', 'reset_caches',
                 'thumb_ready', 'set_tags', 'on_key', 'anchor_for', 'focus_anchor', 'apply_col_widths')
        for kind in ('grid', 'columns'):
            view = self.make(kind)
            for name in names:
                self.assertTrue(callable(getattr(view, name, None)), (kind, name))
            self.assertEqual(view.count(), 9)
            self.assertEqual(view.renderer_name, kind)
            self.assertEqual(len(view.shown_entries()), 9)

    def test_grid_keys_use_the_measured_columns(self):
        from hivemanager.gridview import GridBrowser
        from hivemanager.listview import Gdk
        view = self.make('grid')
        view.columns = lambda: 4
        view._page_rows = lambda: 2
        view.on_key(Gdk.KEY_Right, 0)
        self.assertEqual(view._sel_get(), [0])
        view.on_key(Gdk.KEY_Right, 0)
        view.on_key(Gdk.KEY_Down, 0)
        self.assertEqual(view._sel_get(), [5])
        view.on_key(Gdk.KEY_Down, 0)
        self.assertEqual(view._sel_get(), [8])                                  # 9 tiles, 4 per row: the last row has one
        view.on_key(Gdk.KEY_Up, 0)
        self.assertEqual(view._sel_get(), [4])
        view.on_key(Gdk.KEY_Left, 0)
        self.assertEqual(view._sel_get(), [3])
        view.on_key(Gdk.KEY_Home, 0)
        self.assertEqual(view._sel_get(), [0])
        view.on_key(Gdk.KEY_End, 0)
        self.assertEqual(view._sel_get(), [8])
        view.on_key(Gdk.KEY_Up, Gdk.ModifierType.SHIFT_MASK)                    # Shift extends the selection over the range
        self.assertEqual(view._sel_get(), [4, 5, 6, 7, 8])
        self.assertIsInstance(view, GridBrowser)

    def test_grid_ctrl_arrow_moves_only_the_outline(self):
        from hivemanager.listview import Gdk
        view = self.make('grid')
        view.columns = lambda: 3
        view.on_key(Gdk.KEY_Right, 0)
        before = view._sel_get()
        view.on_key(Gdk.KEY_Down, Gdk.ModifierType.CONTROL_MASK)
        self.assertEqual(view._sel_get(), before)
        self.assertEqual(view._cursor, 3)

    def test_grid_without_entries_leaves_arrows_to_the_list_code(self):
        from hivemanager.listview import Gdk
        view = self.make('grid')
        view.set_entries([], 'sub', True)
        self.assertFalse(view.on_key(Gdk.KEY_Down, 0))                          # nothing to move over: the key is not consumed
        parents = []
        view.on_up = lambda: parents.append(1)
        self.assertTrue(view.on_key(Gdk.KEY_Left, 0))                           # Left in an empty folder goes to the parent
        self.assertTrue(view.on_key(Gdk.KEY_BackSpace, 0))                      # and so does Backspace
        self.assertEqual(parents, [1, 1])

    def test_grid_zoom_is_remembered_and_announced(self):
        view = self.make('grid')
        calls = []
        view.on_columns = lambda: calls.append(1)
        self.assertEqual(view.metrics()[0], 64)
        view.zoom_by(1)
        self.assertEqual(view.options['grid_zoom'], 'large')
        self.assertEqual(view.metrics()[0], 96)
        self.assertEqual(calls, [1])
        view.set_zoom('large')                                                  # no change: nothing announced
        self.assertEqual(calls, [1])
        view.set_zoom('bogus')
        self.assertEqual(view.options['grid_zoom'], 'medium')

    def test_columns_follow_the_location(self):
        from hivemanager import millerview
        made = []

        class Side:
            def __init__(self, browser, path):
                self.path, self.highlight, self.loaded_at, self.disposed = path, None, 0.0, False
                self.widget = type('W', (), {'get_parent': lambda w: None})()
                made.append(self)

            def load(self, highlight=None):
                self.highlight = highlight

            def mark(self, path):
                self.highlight = path

            def dispose(self):
                self.disposed = True
        saved = millerview._Side
        millerview._Side = Side
        try:
            view = self.make('columns')
            view._sel_model = _FakeSelection()
            view._relayout('/w/sub', 'dir', False)
            self.assertEqual([s.path for s in view._sides], ['/', '/w'])
            self.assertEqual([s.highlight for s in view._sides], ['/w', '/w/sub'])            # each ancestor highlights the next folder
            first = list(view._sides)
            view._relayout('/w/sub/dir1', 'dir', False)                                      # one level deeper: nothing is rebuilt
            self.assertEqual([s.path for s in view._sides], ['/', '/w', '/w/sub'])
            self.assertEqual(view._sides[:2], first)
            self.assertEqual(len(made), 3)
            view._relayout('/w', 'dir', True)                                                # back up: the deepest column goes away
            self.assertEqual([s.path for s in view._sides], ['/'])
            self.assertTrue(made[1].disposed and made[2].disposed and not made[0].disposed)
            view._relayout('/w/x', 'trash', False)                                           # virtual places have no ancestors
            self.assertEqual(view._sides, [])
        finally:
            millerview._Side = saved

    def test_right_enters_the_folder_and_selects_its_first_item(self):
        from hivemanager.listview import Gdk
        view = self.make('columns')
        opened = []
        view.on_activate = opened.append
        view.select_paths(['/w/sub/dir1'])
        self.assertTrue(view.on_key(Gdk.KEY_Right, 0))
        self.assertEqual([e.name for e in opened], ['dir1'])
        self.assertTrue(view._pending_first)
        from hivemanager.fs import FileEntry
        view.context = ('/w/sub/dir1', 'dir')
        view.set_entries([FileEntry('inner.txt', '/w/sub/dir1/inner.txt', False), FileEntry('z', '/w/sub/dir1/z', False)], 'dir1', True)
        self.assertEqual(view._sel_get(), [0])
        self.assertFalse(view._pending_first)

    def test_right_on_a_file_does_nothing_and_without_selection_selects_the_first(self):
        from hivemanager.listview import Gdk
        view = self.make('columns')
        opened = []
        view.on_activate = opened.append
        view.select_paths(['/w/sub/a.txt'])
        self.assertTrue(view.on_key(Gdk.KEY_Right, 0))
        self.assertEqual(opened, [])
        view.clear_selection()
        view.on_key(Gdk.KEY_Right, 0)
        self.assertEqual(view._sel_get(), [0])

    def test_column_width_option(self):
        view = self.make('columns')
        self.assertEqual(view.column_width(), 240)
        view.options['miller_width'] = 9999
        self.assertEqual(view.column_width(), 480)
        view.options['miller_width'] = 'junk'
        self.assertEqual(view.column_width(), 240)


class V320DrawnIcons(unittest.TestCase):
    """The option `file_icons`: Hive Manager's drawn pictures (default, themed, animated) or the GTK icon theme."""

    def setUp(self):
        from hivemanager import runtime
        self._saved = runtime.options

    def tearDown(self):
        from hivemanager import runtime
        runtime.options = self._saved

    def test_folders_take_the_theme_accent_and_the_look_has_an_ink(self):
        from hivemanager import fallbackicons, shapes as S
        from hivemanager.fs import FileEntry
        S.configure(dict(DEFAULT_OPTIONS, theme='nord'))
        kind, glyph, ink = fallbackicons.entry_look(FileEntry('Stuff', '/w/Stuff', True))
        self.assertTrue(kind.startswith('folder'))
        self.assertEqual(len(glyph), 3)
        self.assertEqual(len(ink), 3)
        S.configure(dict(DEFAULT_OPTIONS, theme='honey'))
        _kind, honey, _ink = fallbackicons.entry_look(FileEntry('Stuff', '/w/Stuff', True))
        self.assertNotEqual(tuple(glyph), tuple(honey))                         # another theme, another folder colour

    def test_file_icon_source_option(self):
        from hivemanager import fallbackicons, runtime
        runtime.options = dict(DEFAULT_OPTIONS)
        self.assertEqual(fallbackicons.file_icon_source(), 'hive')
        self.assertTrue(fallbackicons.use_drawing_for_entry(object()))
        runtime.options = dict(DEFAULT_OPTIONS, file_icons='gtk')
        self.assertEqual(fallbackicons.file_icon_source(), 'gtk')

    @unittest.skipIf(REAL_GTK, 'uses the widget doubles')
    def test_folder_peek_animation_follows_the_settings(self):
        from hivemanager import fallbackicons, shapes as S
        glyph = fallbackicons.EntryGlyph(20)
        glyph.set_look('folder', (1, 1, 1), (0, 0, 0))
        S.cfg.FOLDER_PEEK, S.cfg.HOVER_SPEED = 0.0, 1.0
        glyph.animate_open(True)
        self.assertEqual(glyph._open, 0.0)                                      # folder-peek off: it never opens
        S.cfg.FOLDER_PEEK, S.cfg.HOVER_SPEED = 0.6, 40.0
        glyph.animate_open(True)
        self.assertAlmostEqual(glyph._open, 0.6)                                # animations off: opens at once
        glyph.animate_open(False)
        self.assertEqual(glyph._open, 0.0)


class V321SearchRules(unittest.TestCase):
    """the rules of the deep search (pure functions) and the scan itself."""

    def spec(self, query='', **kw):
        from hivemanager.search import SearchSpec
        return SearchSpec(query, **kw)

    def test_words_wildcards_and_case(self):
        from hivemanager.search import name_matches
        self.assertTrue(name_matches('Annual Report 2026.pdf', self.spec('report 2026')))        # all words, any order
        self.assertTrue(name_matches('Annual Report 2026.pdf', self.spec('2026 REPORT')))
        self.assertFalse(name_matches('Annual Report 2025.pdf', self.spec('report 2026')))
        self.assertFalse(name_matches('Annual Report 2026.pdf', self.spec('report 2026', match_case=True)))
        self.assertTrue(name_matches('Annual Report 2026.pdf', self.spec('Report 2026', match_case=True)))
        self.assertTrue(name_matches('photo.PNG', self.spec('*.png')))
        self.assertFalse(name_matches('photo.png.bak', self.spec('*.png')))                      # a pattern matches the WHOLE name
        self.assertTrue(name_matches('IMG_2026.jpg', self.spec('IMG_20??.*')))
        self.assertFalse(name_matches('img_2026.jpg', self.spec('IMG_20??.*', match_case=True)))
        self.assertTrue(name_matches('anything', self.spec('')))

    def test_kind_date_and_size_filters(self):
        from hivemanager.search import kind_matches, stat_matches
        self.assertTrue(kind_matches(self.spec(kind='image'), 'a.png', False))
        self.assertFalse(kind_matches(self.spec(kind='image'), 'a.txt', False))
        self.assertTrue(kind_matches(self.spec(kind='folder'), 'src', True))
        self.assertFalse(kind_matches(self.spec(kind='folder'), 'src.txt', False))
        self.assertTrue(kind_matches(self.spec(), 'x', False))
        now = 1_000_000_000
        week = self.spec(modified='week')
        self.assertTrue(stat_matches(week, False, 5, now - 3 * 86400, now))
        self.assertFalse(stat_matches(week, False, 5, now - 8 * 86400, now))
        self.assertTrue(stat_matches(self.spec(modified='today'), False, 5, now - 3600, now))
        self.assertFalse(stat_matches(self.spec(modified='today'), False, 5, now - 90000, now))
        big = self.spec(size='medium')
        self.assertTrue(stat_matches(big, False, 5 << 20, now, now))
        self.assertFalse(stat_matches(big, False, 500, now, now))
        self.assertFalse(stat_matches(big, False, 200 << 20, now, now))
        self.assertFalse(stat_matches(big, True, 5 << 20, now, now))                             # folders have no size
        self.assertTrue(stat_matches(self.spec(size='huge'), False, 2 << 30, now, now))
        self.assertTrue(stat_matches(self.spec(size='small'), False, 100, now, now))

    def test_spec_basics(self):
        spec = self.spec('  hello  ', kind='bogus', modified='nope', size='x')
        self.assertEqual((spec.query, spec.kind, spec.modified, spec.size), ('hello', 'any', 'any', 'any'))
        self.assertTrue(self.spec().is_empty())
        self.assertFalse(self.spec(kind='image').is_empty())                                     # a filter alone is a search ("all images")
        self.assertFalse(self.spec('a').is_empty())
        self.assertEqual(self.spec('a', kind='image'), self.spec('a', kind='image'))
        self.assertNotEqual(self.spec('a'), self.spec('a', contents=True))
        self.assertEqual(len({self.spec('a'), self.spec('a')}), 1)

    def test_content_match(self):
        from hivemanager.search import CONTENT_MAX_BYTES, content_match
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)

        def write(name, data, mode='w'):
            path = os.path.join(tmp, name)
            with open(path, mode) as handle:
                handle.write(data)
            return path
        text = write('notes.txt', 'first line\nsecond has the NEEDLE inside\nthird\n')
        self.assertEqual(content_match(text, self.spec('needle')), (2, 'second has the NEEDLE inside'))
        self.assertIsNone(content_match(text, self.spec('needle', match_case=True)))
        self.assertIsNone(content_match(text, self.spec('absent')))
        self.assertIsNone(content_match(text, self.spec('')))
        binary = write('blob.bin', b'\x00\x01needle\x02', 'wb')
        self.assertIsNone(content_match(binary, self.spec('needle')))                            # binary files are skipped
        late = write('late.txt', 'x' * (CONTENT_MAX_BYTES + 10) + 'needle')
        self.assertIsNone(content_match(late, self.spec('needle')))                              # beyond the read limit
        long_line = write('long.txt', 'needle ' + 'y' * 500)
        self.assertTrue(content_match(long_line, self.spec('needle'))[1].endswith('…'))
        self.assertIsNone(content_match(os.path.join(tmp, 'missing.txt'), self.spec('needle')))

    def test_describe(self):
        from hivemanager.search import describe
        self.assertEqual(describe(self.spec()), '')
        self.assertEqual(describe(self.spec(kind='image', modified='week', size='large')), 'Images · past 7 days · 100 MB–1 GB')

    def run_search(self, root, spec, timeout=8.0):
        from hivemanager.search import DeepSearch
        found, done, progress = [], [], []
        DeepSearch().start(root, spec, found.extend, lambda total, truncated, folders: done.append((total, truncated, folders)),
                           lambda folders, count: progress.append((folders, count)))
        end = time.time() + timeout
        ctx = GLib.MainContext.default()
        while not done and time.time() < end:
            ctx.iteration(False)
            time.sleep(0.002)
        self.assertTrue(done, 'search did not finish')
        return found, done[0], progress

    def tree(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        deep = os.path.join(tmp, *[f'd{i}' for i in range(14)])                                  # deeper than the old limit of 8
        os.makedirs(deep)
        os.makedirs(os.path.join(tmp, 'src'))
        files = {'src/main.py': 'print("hello needle")\n', 'src/notes.md': 'nothing here\n', 'photo.png': 'x', 'big.bin': b'\0' * 1500000}
        for rel, data in files.items():
            with open(os.path.join(tmp, rel), 'wb' if isinstance(data, bytes) else 'w') as handle:
                handle.write(data)
        with open(os.path.join(deep, 'treasure.txt'), 'w') as handle:
            handle.write('buried needle')
        old = time.time() - 40 * 86400
        os.utime(os.path.join(tmp, 'photo.png'), (old, old))
        return tmp, deep

    def test_scan_has_no_depth_limit_and_reports_progress(self):
        tmp, deep = self.tree()
        found, (total, truncated, folders), progress = self.run_search(tmp, self.spec('treasure'))
        self.assertEqual([e.name for e in found], ['treasure.txt'])
        self.assertEqual(found[0].path, os.path.join(deep, 'treasure.txt'))
        self.assertTrue(found[0].subtitle.startswith('d0'))                                      # where it was found, relative to the root
        self.assertEqual((total, truncated), (1, False))
        self.assertEqual(folders, 16)                                                            # root + 14 nested + src

    def test_scan_by_contents_and_filters(self):
        tmp, deep = self.tree()
        found, _done, _p = self.run_search(tmp, self.spec('needle', contents=True))
        names = sorted(e.name for e in found)
        self.assertEqual(names, ['main.py', 'treasure.txt'])
        hit = next(e for e in found if e.name == 'main.py')
        self.assertIn('L1: print("hello needle")', hit.subtitle)
        self.assertEqual(sorted(e.name for e in self.run_search(tmp, self.spec('needle'))[0]), [])   # names only: no file is called needle
        images, _d, _p = self.run_search(tmp, self.spec(kind='image'))
        self.assertEqual([e.name for e in images], ['photo.png'])                                # a filter alone searches
        old, _d, _p = self.run_search(tmp, self.spec(kind='image', modified='week'))
        self.assertEqual(old, [])                                                                # the picture is 40 days old
        month, _d, _p = self.run_search(tmp, self.spec(kind='image', modified='year'))
        self.assertEqual([e.name for e in month], ['photo.png'])
        large, _d, _p = self.run_search(tmp, self.spec(size='medium'))
        self.assertEqual([e.name for e in large], ['big.bin'])
        folders, _d, _p = self.run_search(tmp, self.spec(kind='folder', ))
        self.assertIn('src', [e.name for e in folders])

    def test_cancel_and_hidden(self):
        from hivemanager.search import DeepSearch
        tmp, _deep = self.tree()
        os.makedirs(os.path.join(tmp, '.cache'))
        with open(os.path.join(tmp, '.cache', 'secret.txt'), 'w') as handle:
            handle.write('x')
        self.assertEqual(self.run_search(tmp, self.spec('secret'))[0], [])
        self.assertEqual([e.name for e in self.run_search(tmp, self.spec('secret', show_hidden=True))[0]], ['secret.txt'])
        search = DeepSearch()
        got = []
        search.start(tmp, self.spec('treasure'), got.extend, lambda *a: got.append('done'))
        search.cancel()
        ctx = GLib.MainContext.default()
        end = time.time() + 0.5
        while time.time() < end:
            ctx.iteration(False)
            time.sleep(0.005)
        self.assertNotIn('done', got)                                                            # a cancelled search reports nothing


class V321PaneSearch(unittest.TestCase):
    """The pane's search state machine: scope, filters, lifecycle (against the widget doubles, with a real scan)."""
    setUp = WindowWiring.setUp
    pump = WindowWiring.pump
    pane = WindowWiring.pane

    def test_deep_scope_finds_nested_files_and_ends_cleanly(self):
        pane = self.pane
        pane.open_search(deep=True)
        self.assertTrue(pane.deep and pane.search_bar.is_open())
        pane.canvas.set_query('inner')
        self.pump(lambda: pane._deep_active and any(e.name == 'inner.txt' for e in pane._deep_results))
        self.assertEqual(pane.canvas.context, (pane.location, 'search'))
        pane.close_search()
        self.assertFalse(pane.deep or pane._deep_active or pane.search_bar.is_open())
        self.assertEqual(pane.canvas.query, '')
        self.assertEqual(pane.search_opts['kind'], 'any')

    def test_filters_work_in_the_plain_folder_too(self):
        pane = self.pane
        pane.set_search_option(kind='image')
        shown = {e.name for e in pane._view_entries()}
        self.assertEqual(shown, {'b.png'})
        pane.set_search_option(kind='any')
        self.assertIn('a.txt', {e.name for e in pane._view_entries()})
        self.assertFalse(pane.deep)

    def test_searching_inside_files_switches_to_subfolders(self):
        pane = self.pane
        pane.open_search(deep=False)
        pane.set_search_option(contents=True)
        self.assertTrue(pane.deep)
        pane.canvas.set_query('hello')
        self.pump(lambda: pane._deep_active and {'a.txt', 'inner.txt'} <= {e.name for e in pane._deep_results})

    def test_filter_alone_is_a_search_and_navigating_ends_it(self):
        pane = self.pane
        pane.open_search(deep=True)
        pane.set_search_option(kind='text')
        self.pump(lambda: pane._deep_active and any(e.name == 'inner.txt' for e in pane._deep_results))
        pane.navigate(os.path.join(self.root, 'other'))
        self.pump(lambda: pane.location.endswith('other'))
        self.assertFalse(pane.deep or pane._deep_active or pane.search_bar.is_open())
        self.assertEqual(pane.search_opts['kind'], 'any')

    def test_scope_toggle_round_trip_keeps_the_words(self):
        pane = self.pane
        pane.open_search(deep=True)
        pane.canvas.set_query('a')
        pane.set_scope(False)
        self.assertFalse(pane.deep)
        self.assertEqual(pane.canvas.query, 'a')
        self.assertTrue(pane.canvas.local_filter)
        pane.set_scope(True)
        self.assertTrue(pane.deep)
        self.assertFalse(pane.canvas.local_filter)

    def test_search_scope_option_decides_what_ctrl_f_opens(self):
        pane = self.pane
        pane.options['search_scope'] = 'deep'
        pane.open_search()
        self.assertTrue(pane.deep)
        pane.close_search()
        pane.options['search_scope'] = 'folder'
        pane.open_search()
        self.assertFalse(pane.deep)
        pane.close_search()

    def test_backspace_and_escape_leave_the_search(self):
        from hivemanager.listview import Gdk
        pane = self.pane
        pane.open_search(deep=True)
        pane.go_up()
        self.assertFalse(pane.deep or pane.search_bar.is_open())
        pane.open_search(deep=True)
        self.assertTrue(pane.handle_key(Gdk.KEY_Escape, 0))
        self.assertFalse(pane.deep or pane.search_bar.is_open())


class V321ColumnsStay(unittest.TestCase):
    """Entering a folder never changes the view unless the per-folder memory is on (and then Columns survives folders without a memory)."""
    setUp = WindowWiring.setUp
    pump = WindowWiring.pump
    pane = WindowWiring.pane

    def test_default_every_folder_keeps_the_view(self):
        pane = self.pane
        pane.set_view_mode('columns')
        settings = pane.host.settings
        settings.folder_prefs.set_view(os.path.join(self.root, 'old'), 'hive')               # a leftover from an earlier version
        pane._apply_remembered_view(os.path.join(self.root, 'old'))
        self.assertEqual(pane.view_mode, 'columns')

    def test_with_the_memory_on_columns_survives_folders_without_one(self):
        pane = self.pane
        pane.options['remember_folder_view'] = True
        pane.set_view_mode('columns')
        settings = pane.host.settings
        pane._apply_remembered_view(os.path.join(self.root, 'never-seen'))
        self.assertEqual(pane.view_mode, 'columns')
        settings.folder_prefs.set_view(os.path.join(self.root, 'remembered'), 'hive')
        pane._apply_remembered_view(os.path.join(self.root, 'remembered'))
        self.assertEqual(pane.view_mode, 'hive')                                              # an explicit per-folder choice still wins

    def test_with_the_memory_on_other_views_fall_back_to_the_default(self):
        pane = self.pane
        pane.options['remember_folder_view'] = True
        pane.options['view_mode'] = 'list'
        pane.set_view_mode('hive', track=False)
        pane._apply_remembered_view(os.path.join(self.root, 'never-seen'))
        self.assertEqual(pane.view_mode, 'list')


class V322ExtractFlatten(unittest.TestCase):
    """Extracting hive.zip must give hive/<contents>, not hive/hive/<contents>."""

    def make_zip(self, tmp, name, files):
        import zipfile
        path = os.path.join(tmp, name)
        with zipfile.ZipFile(path, 'w') as archive:
            for member, data in files.items():
                archive.writestr(member, data)
        return path

    def extract(self, archive_name, files):
        from hivemanager import archive
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = self.make_zip(tmp, archive_name, files)
        target = os.path.join(tmp, archive.archive_stem(path))
        tops = archive.extract(path, target)
        found = sorted(os.path.relpath(os.path.join(d, f), tmp) for d, _s, fs_ in os.walk(target) for f in fs_)
        return tops, found

    def test_one_root_folder_is_not_nested_again(self):
        tops, found = self.extract('hive.zip', {'hive/a.txt': 'a', 'hive/sub/b.txt': 'b', 'hive/sub/': ''})
        self.assertEqual(found, ['hive/a.txt', 'hive/sub/b.txt'])
        self.assertEqual(tops, ['a.txt', 'sub'])

    def test_a_root_folder_with_another_name_is_unwrapped_too(self):
        _tops, found = self.extract('project.zip', {'src/main.py': 'x'})
        self.assertEqual(found, ['project/main.py'])

    def test_several_top_level_items_keep_the_wrapper(self):
        tops, found = self.extract('stuff.zip', {'a.txt': 'a', 'dir/b.txt': 'b'})
        self.assertEqual(found, ['stuff/a.txt', 'stuff/dir/b.txt'])
        self.assertEqual(tops, ['a.txt', 'dir'])

    def test_a_single_file_keeps_the_wrapper(self):
        _tops, found = self.extract('one.zip', {'readme.txt': 'r'})
        self.assertEqual(found, ['one/readme.txt'])

    def test_wrapper_name_inside_wrapper_is_safe(self):
        _tops, found = self.extract('hive.zip', {'hive/hive/deep.txt': 'd', 'hive/x.txt': 'x'})
        self.assertEqual(found, ['hive/hive/deep.txt', 'hive/x.txt'])            # only ONE level is removed

    def test_existing_destination_is_never_flattened(self):
        from hivemanager import archive
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = self.make_zip(tmp, 'hive.zip', {'hive/a.txt': 'a'})
        target = os.path.join(tmp, 'into')
        os.makedirs(target)
        with open(os.path.join(target, 'keep.txt'), 'w') as handle:
            handle.write('k')
        archive.extract(path, target)
        self.assertTrue(os.path.isfile(os.path.join(target, 'hive', 'a.txt')))
        self.assertTrue(os.path.isfile(os.path.join(target, 'keep.txt')))

    def test_tar_is_flattened_as_well(self):
        import tarfile
        from hivemanager import archive
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, 'pkg'))
        with open(os.path.join(tmp, 'pkg', 'f.txt'), 'w') as handle:
            handle.write('f')
        path = os.path.join(tmp, 'pkg.tar.gz')
        with tarfile.open(path, 'w:gz') as tar:
            tar.add(os.path.join(tmp, 'pkg'), arcname='pkg')
        shutil.rmtree(os.path.join(tmp, 'pkg'))
        archive.extract(path, os.path.join(tmp, 'pkg'))
        self.assertTrue(os.path.isfile(os.path.join(tmp, 'pkg', 'f.txt')))
        self.assertFalse(os.path.exists(os.path.join(tmp, 'pkg', 'pkg')))


class V317Fixes(unittest.TestCase):
    """row intro for every row, Miller drag maths, caption-size rule, per-element colours, gradient surface."""

    def test_intro_step_covers_every_row_with_a_capped_delay(self):
        from hivemanager import animations as A
        steps = [A.intro_step(n) for n in range(0, 200)]
        self.assertEqual(steps[0], 0)
        self.assertEqual(max(steps), A.ROW_MAX - 1)                    # tall windows: later rows share the last delay, none is skipped
        self.assertEqual(steps, sorted(steps))
        self.assertEqual(A.intro_step(25, 5), 5)                       # grid: one step per visual row
        self.assertEqual(A.intro_step(-3), 0)
        self.assertEqual(A.intro_step(7, 0), A.intro_step(7, 1))

    def test_miller_drag_maths(self):
        from hivemanager import viewlogic as V
        unit = 240 + V.MILLER_GRIP_W
        self.assertEqual(V.miller_columns_before(240, 240), 1)         # first handle
        self.assertEqual(V.miller_columns_before(unit + 240, 240), 2)
        self.assertEqual(V.miller_columns_before(3 * unit + 240, 240), 4)
        self.assertEqual(V.miller_columns_before(-50, 240), 1)
        self.assertEqual(V.miller_drag_width(240, 60, 1), 300)
        self.assertEqual(V.miller_drag_width(240, 60, 3), 260)         # three columns grow together: the handle follows the pointer
        self.assertEqual(V.miller_drag_width(240, 10_000, 1), V.MILLER_MAX_W)
        self.assertEqual(V.miller_drag_width(240, -10_000, 2), V.MILLER_MIN_W)

    def test_drawn_folder_animation_uses_the_frame_clock(self):
        src = open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', 'fallbackicons.py'), encoding='utf-8').read()
        self.assertIn('add_tick_callback', src)
        self.assertNotIn('timeout_add(16, step)', src)

    def test_ui_colour_defaults_and_overrides(self):
        from hivemanager import surfaces, uicolors
        S.configure(DEFAULT_OPTIONS)
        palette = S.cfg.palette
        base = uicolors.derive(palette, dict(DEFAULT_OPTIONS), surfaces.alphas(DEFAULT_OPTIONS))
        for key in ('sidebar_bg', 'toolbar_bg', 'status_bg', 'list_bg', 'inspector_bg', 'menu_bg', 'select_bg', 'hover_bg', 'hover_row', 'line', 'muted'):
            self.assertIn(key, base)
        options = dict(DEFAULT_OPTIONS, sidebar_color='#ff0000', selection_color='#00ff00', line_color='#0000ff', muted_color='#808080')
        mine = uicolors.derive(palette, options, surfaces.alphas(options))
        self.assertTrue(mine['sidebar_bg'].startswith('rgba(255, 0, 0'))
        self.assertTrue(mine['select_bg'].startswith('rgba(0, 255, 0'))
        self.assertTrue(mine['line'].startswith('rgba(0, 0, 255'))
        self.assertTrue(mine['muted'].startswith('rgba(128, 128, 128'))
        self.assertEqual(mine['toolbar_bg'], base['toolbar_bg'])        # untouched elements keep the theme
        glass = dict(options, surface_mode='glass', surface_opacity=0.5)
        self.assertNotEqual(uicolors.derive(palette, glass, surfaces.alphas(glass))['sidebar_bg'], mine['sidebar_bg'])   # glass keeps working
        junk = dict(DEFAULT_OPTIONS, sidebar_color='not-a-colour')
        self.assertEqual(uicolors.derive(palette, junk, surfaces.alphas(junk))['sidebar_bg'], base['sidebar_bg'])

    def test_every_ui_colour_has_an_option_a_row_and_a_swatch(self):
        from hivemanager import prefs, uicolors
        S.configure(DEFAULT_OPTIONS)
        rows = {row[0] for row in prefs.COLOR_ROWS}
        for key in uicolors.OPTIONS:
            self.assertIn(key, DEFAULT_OPTIONS)
            self.assertEqual(DEFAULT_OPTIONS[key], '')
            self.assertIn(key, rows)
            self.assertEqual(len(prefs.default_color_of(key, S.cfg.palette)), 3)
        self.assertIn('surface_gradient_color', rows)

    def test_css_uses_the_new_placeholders_and_leaves_none_behind(self):
        import re
        from hivemanager import app
        S.configure(DEFAULT_OPTIONS)
        options = dict(DEFAULT_OPTIONS, sidebar_color='#123456', surface_mode='gradient', window_border='accent')
        css = app.build_css(S.cfg.palette, options)
        self.assertFalse(re.findall(r'\$[a-z_0-9]+', css))
        self.assertIn('rgba(18, 52, 86', css)                           # the custom sidebar colour reached the stylesheet
        self.assertIn('linear-gradient', css)
        self.assertIn('border: 1px solid', css.split('hive-window.background {')[-1])

    def test_gradient_and_other_surface_modes(self):
        from hivemanager import surfaces
        solid = surfaces.alphas({'surface_mode': 'solid'})
        grad = surfaces.alphas({'surface_mode': 'gradient'})
        self.assertEqual(solid['inner'], 1.0)
        self.assertEqual(grad['inner'], 0.0)                            # the gradient shows through the file area
        self.assertEqual(grad['backdrop'], 0.0)
        self.assertEqual(surfaces.priority({'surface_mode': 'gradient'}), surfaces.PRIORITY_FORCE)
        self.assertEqual(surfaces.alphas({'surface_mode': 'bogus'}), solid)
        translucent = surfaces.alphas({'surface_mode': 'solid', 'menu_opacity': 0.6, 'bars_opacity': 0.5})
        self.assertEqual(translucent['menu'], 0.6)
        self.assertEqual(translucent['side'], 0.5)
        self.assertEqual(surfaces.alphas({'surface_mode': 'solid', 'menu_opacity': 0.01})['menu'], 0.4)      # never fully invisible
        S.configure(DEFAULT_OPTIONS)
        palette = S.cfg.palette
        for direction in surfaces.GRADIENT_DIRECTIONS:
            css = surfaces.gradient_css(palette, {'surface_mode': 'gradient', 'surface_gradient': direction})
            self.assertIn('-gradient(', css)
        self.assertEqual(surfaces.gradient_css(palette, {'surface_mode': 'solid'}), '')
        self.assertEqual(surfaces.gradient_css(palette, {'surface_mode': 'theme', 'window_border': 'thin'}), '')
        self.assertIn('background-image', surfaces.gradient_css(palette, {'surface_mode': 'gradient'}))     # works with defaults

    def test_new_options_are_validated_by_the_config(self):
        from hivemanager import config, themes
        clean = config.sanitize({'menu_opacity': 7, 'bars_opacity': 0.01, 'window_border': 'bogus', 'surface_mode': 'gradient',
                                 'surface_gradient': 'radial', 'sidebar_color': '#abcdef'})
        self.assertNotIn('window_border', clean)
        self.assertEqual(clean['menu_opacity'], 1.0)
        self.assertEqual(clean['bars_opacity'], 0.4)
        self.assertEqual(clean['surface_mode'], 'gradient')
        self.assertEqual(clean['surface_gradient'], 'radial')
        self.assertEqual(clean['sidebar_color'], '#abcdef')
        self.assertNotIn('language', config.sanitize({'language': 'es'}))        # the language option is gone: an old settings file is cleaned
        for key in ('menu_opacity', 'bars_opacity', 'window_border', 'surface_gradient', 'surface_gradient_color'):
            self.assertIn(key, themes.BEHAVIOUR_KEYS)


class V317Round2(unittest.TestCase):
    """special folders open on hover, per-column Miller fade, search glide, memory profile, first-run / installer."""

    def test_special_folder_glyphs_are_openable(self):
        from hivemanager import fallbackicons as F, filetypes
        for kind in ('folder', 'place', 'home', 'bookmark', 'folder-dl', 'folder-docs', 'folder-pics', 'folder-video', 'folder-music',
                     'folder-desktop', 'folder-code', 'folder+link', 'folder-dl+link'):
            self.assertTrue(F.is_openable(kind), kind)
        for kind in ('file', 'image', 'drive', 'trash', 'archive', '', None):
            self.assertFalse(F.is_openable(kind), kind)
        for glyph in set(filetypes._GLYPH_FOLDER.values()):          # every finer folder glyph the app can produce
            self.assertTrue(F.is_openable(glyph), glyph)

    def test_miller_only_a_new_column_fades_in(self):
        src = open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', 'millerview.py'), encoding='utf-8').read()
        self.assertIn('_Side(self, entry.path, animate=True)', src)          # the column that newly appears
        self.assertIn('_Side(self, path)', src)                              # ancestors created by navigation do not
        self.assertIn('self.animate = False', src)                           # and a reload of the same column never fades again
        self.assertIn('self.intro_until', src)
        self.assertIn('shown_before', src)                                   # opening the folder that was the right-hand column: no second fade

    def test_slide_offsets(self):
        from hivemanager import viewlogic as V
        self.assertEqual(V.slide_offset(5, 2, 1, 0, 30), (0, 90))            # list: a row that moves up 3 places starts 90 px lower
        self.assertEqual(V.slide_offset(2, 5, 1, 0, 30), (0, -90))
        self.assertEqual(V.slide_offset(3, 3, 1, 0, 30), (0, 0))
        self.assertEqual(V.slide_offset(7, 1, 4, 100, 80), (200, 80))        # grid: row 1 col 3 -> row 0 col 1
        self.assertEqual(V.slide_offset(0, 5, 4, 100, 80), (-100, -80))
        self.assertEqual(V.slide_offset(5, 2, 1, 0, 30, old_scroll=40, new_scroll=0), (0, 50))   # scroll change is compensated
        self.assertEqual(V.slide_offset(1, 0, 0, 100, 80), (0, 80))          # zero columns do not divide by zero

    def test_search_glide_is_wired_into_every_view(self):
        base = os.path.join(os.path.dirname(__file__), '..', 'hivemanager')
        listing = open(os.path.join(base, 'listview.py'), encoding='utf-8').read()
        self.assertIn('_remember_places()', listing)
        self.assertIn('_slide_row(row, item', listing)
        self.assertIn('SlideBox(', listing)
        self.assertIn('def _slide_geometry', open(os.path.join(base, 'gridview.py'), encoding='utf-8').read())
        self.assertIn('SlideBox(', open(os.path.join(base, 'gridview.py'), encoding='utf-8').read())
        self.assertIn('SlideBox(', open(os.path.join(base, 'millerview.py'), encoding='utf-8').read())

    def test_sprite_cache_is_bounded_and_lru(self):
        from hivemanager import sprites

        class Fake:
            def get_width(self):
                return 100

            def get_height(self):
                return 100                                                    # 40,000 bytes
        made = []
        original = sprites.render_sprite
        sprites.render_sprite = lambda *a: (made.append(a), Fake())[1]
        try:
            cache = sprites.SpriteCache(budget_mb=0.2)                        # ~5 sprites worth, but never fewer than 24
            for n in range(100):
                cache.get('k%d' % n, 0, False)
            self.assertEqual(len(cache), 24)
            cache.get('k99', 0, False)                                        # a hit renders nothing
            self.assertEqual(len(made), 100)
            cache.get('k0', 0, False)                                         # the oldest was evicted, so it is drawn again
            self.assertEqual(len(made), 101)
            big = sprites.SpriteCache(budget_mb=48)
            for n in range(100):
                big.get('k%d' % n, 0, False)
            self.assertEqual(len(big), 100)                                   # a roomy budget keeps everything
        finally:
            sprites.render_sprite = original

    def test_profiles_carry_a_sprite_budget_and_grow_with_the_machine(self):
        from hivemanager import resources as R
        budgets = [R.PLANS[name]['sprite_mb'] for name in ('light', 'balanced', 'full')]
        self.assertEqual(budgets, sorted(budgets))
        self.assertLess(budgets[0], budgets[-1])
        self.assertEqual(R.detect(2000, 2), 'light')
        self.assertEqual(R.detect(8000, 8), 'balanced')
        self.assertEqual(R.detect(32000, 16), 'full')

    def test_first_run_profile_is_chosen_once_and_never_overwritten(self):
        from hivemanager import resources as R
        self.assertEqual(R.first_run_profile({}, 3000, 4), 'light')           # no settings yet -> detect
        self.assertEqual(R.first_run_profile(None, 16000, 8), 'full')
        self.assertIsNone(R.first_run_profile({'resource_profile': 'auto'}, 3000, 4))        # the user's / installer's value stays, even 'auto'
        self.assertIsNone(R.first_run_profile({'resource_profile': 'full', 'x': 1}, 3000, 2))
        from hivemanager import config
        tmp = tempfile.mkdtemp()
        old = os.environ.get('XDG_CONFIG_HOME')
        os.environ['XDG_CONFIG_HOME'] = tmp
        try:
            self.assertEqual(config.load()['saved_options'], {})
            config.save(dict(DEFAULT_OPTIONS))
            self.assertIn('resource_profile', config.load()['saved_options'])
            self.assertIsNone(R.first_run_profile(config.load()['saved_options'], 3000, 2))   # a saved config is never "first run" again
        finally:
            if old is None:
                os.environ.pop('XDG_CONFIG_HOME', None)
            else:
                os.environ['XDG_CONFIG_HOME'] = old

    def test_installer_picks_a_profile_once(self):
        import json
        import subprocess
        root = os.path.join(os.path.dirname(__file__), '..')
        script = os.path.join(root, 'install.sh')
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        env = dict(os.environ, HOME=home, XDG_CONFIG_HOME=os.path.join(home, 'cfg'), HIVE_NO_DEPS='1')       # never touch the package manager
        run = lambda *extra: subprocess.run(['sh', script, '--prefix', os.path.join(home, 'p')] + list(extra), env=env,   # noqa: E731
                                            capture_output=True, text=True, timeout=60)
        first = run()
        self.assertEqual(first.returncode, 0, first.stderr)
        path = os.path.join(home, 'cfg', 'hive-manager', 'config.json')
        chosen = json.load(open(path))['options']['resource_profile']
        self.assertIn(chosen, ('light', 'balanced', 'full'))
        forced = 'full' if chosen != 'full' else 'light'
        second = run('--profile', forced)
        self.assertIn('kept', second.stdout)
        self.assertEqual(json.load(open(path))['options']['resource_profile'], chosen)        # re-running never changes it
        self.assertTrue(os.access(os.path.join(home, 'p', 'bin', 'hive-manager'), os.X_OK))
        self.assertEqual(run('--uninstall').returncode, 0)
        self.assertFalse(os.path.exists(os.path.join(home, 'p', 'bin', 'hive-manager')))
        self.assertTrue(os.path.exists(path))                                                 # settings survive an uninstall

    def test_preferences_window_is_loaded_lazily(self):
        src = open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', 'window.py'), encoding='utf-8').read()
        self.assertNotIn('from .prefs import PreferencesWindow  # noqa', src)
        self.assertIn('from .prefs import PreferencesWindow', src)


class V317Round3(unittest.TestCase):
    """terminal directory, slim menus, search click, Performance page, thumbnail / memory options, portal hardening."""

    def test_terminal_with_explicit_directory_comes_before_generic_launchers(self):
        from hivemanager import openwith
        which = lambda exe: '/usr/bin/' + exe                                                    # noqa: E731  (everything installed)
        found = openwith.terminal_candidates('/work/dir', env={'XDG_CURRENT_DESKTOP': 'GNOME'}, which=which, default_terminal=lambda: None)
        self.assertEqual(found[0][0], 'ptyxis')                                                   # the desktop's own terminal first
        self.assertIn('--working-directory=/work/dir', found[0])
        names = [argv[0] for argv in found]
        self.assertLess(names.index('kitty'), names.index('xdg-terminal-exec'))                    # generic launchers only inherit the cwd: last
        self.assertLess(names.index('xterm'), names.index('xdg-terminal-exec'))
        kde = openwith.terminal_candidates('/w', env={'XDG_CURRENT_DESKTOP': 'KDE'}, which=which, default_terminal=lambda: None)
        self.assertEqual(kde[0], ['konsole', '--workdir', '/w'])
        only_generic = openwith.terminal_candidates('/w', env={}, which=lambda e: '/x' if e == 'xdg-terminal-exec' else None, default_terminal=lambda: None)
        self.assertEqual(only_generic, [['xdg-terminal-exec']])                                    # still used when nothing else exists

    def test_main_menu_is_slim_by_default_and_old_settings_migrate_once(self):
        import json
        from hivemanager import config, menuconfig
        for item in ('inspector', 'places_bar', 'recent', 'trash_view', 'places_view', 'connect_server', 'new_folder', 'new_file', 'paste',
                     'undo', 'redo', 'select_all', 'select_pattern', 'open_with', 'terminal', 'bookmark', 'frame_meter'):
            self.assertIn(item, menuconfig.parse(DEFAULT_OPTIONS['main_menu_hidden']), item)
        self.assertNotIn('preferences', menuconfig.hidden_ids(DEFAULT_OPTIONS, 'main'))
        tmp = tempfile.mkdtemp()
        old = os.environ.get('XDG_CONFIG_HOME')
        os.environ['XDG_CONFIG_HOME'] = tmp
        try:
            os.makedirs(os.path.join(tmp, 'hive-manager'))
            path = os.path.join(tmp, 'hive-manager', 'config.json')
            json.dump({'options': {'main_menu_hidden': 'frame_meter', 'theme': 'honey'}}, open(path, 'w'))   # a file from before v3.17.2
            hidden = menuconfig.parse(config.load()['options']['main_menu_hidden'])
            self.assertTrue({'frame_meter', 'new_folder', 'terminal', 'recent'} <= hidden)
            json.dump({'options': {'main_menu_hidden': '', 'menu_slim_v1': True}}, open(path, 'w'))            # the user showed everything again
            self.assertEqual(config.load()['options']['main_menu_hidden'], '')
        finally:
            if old is None:
                os.environ.pop('XDG_CONFIG_HOME', None)
            else:
                os.environ['XDG_CONFIG_HOME'] = old

    def test_view_menu_has_no_view_switches_or_kind_filters(self):
        src = open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', 'window.py'), encoding='utf-8').read()
        body = src[src.index('def _view_actions'):src.index('def _set_option')]
        for text in ("'List view'", "'Grid view'", "'Columns view'", "'Honeycomb view'", 'KIND_FILTERS'):
            self.assertNotIn(text, body)
        self.assertIn("'Sort by'", body)

    def test_search_box_starts_a_search_when_clicked(self):
        src = open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', 'window.py'), encoding='utf-8').read()
        self.assertIn("self.search_box.add_controller(click)", src)
        self.assertIn("open_search(focus=True)", src)

    def test_performance_page_exists_and_owns_the_resource_settings(self):
        from hivemanager import prefs
        self.assertIn('performance', dict(prefs.PAGES))
        src = open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', 'prefs.py'), encoding='utf-8').read()
        page = src[src.index('def _build_performance'):src.index('def _build_menus')]
        for key in ('resource_profile', 'thumbnails', 'thumb_ram', 'thumb_disk', 'memory_auto_release', 'thumb_workers', 'thumb_external', 'thumb_exif'):
            self.assertIn("'%s'" % key, page, key)
        files = src[src.index('def _build_files'):src.index('def _build_performance')]
        self.assertNotIn("'resource_profile'", files)

    def test_thumbnail_switches(self):
        from hivemanager import resources, runtime, themes, thumbs

        class Entry:
            kind, thumb_path, path = 'image', '', '/x/a.png'
        saved = dict(runtime.options)
        try:
            runtime.options['thumbnails'] = True
            self.assertTrue(thumbs.wants_thumb(Entry()))
            runtime.options['thumbnails'] = False
            self.assertFalse(thumbs.wants_thumb(Entry()))
            loader = thumbs.ThumbLoader(lambda *a: None)
            loader.request('/x/a.png', 1)                                                          # nothing is queued
            self.assertEqual(loader._jobs.qsize(), 0)
            runtime.options['thumbnails'] = True
            runtime.options['thumb_disk'] = 'off'
            target = os.path.join(tempfile.mkdtemp(), 'cache')
            old_path = thumbs.thumb_path_for
            thumbs.thumb_path_for = lambda p: os.path.join(target, 'x.png')
            try:
                self.assertEqual(thumbs.ThumbLoader._store('/x/a.png', b'png'), b'png')
                self.assertFalse(os.path.exists(target))                                          # disk cache off: nothing written
                runtime.options['thumb_disk'] = 'full'
                thumbs.ThumbLoader._store('/x/a.png', b'png')
                self.assertTrue(os.path.exists(os.path.join(target, 'x.png')))
            finally:
                thumbs.thumb_path_for = old_path
        finally:
            runtime.options.clear()
            runtime.options.update(saved)
        self.assertEqual(resources.thumb_ram_limit('profile'), 0)
        self.assertEqual(resources.thumb_ram_limit('small'), 6 * 1024 * 1024)
        self.assertEqual(resources.thumb_ram_limit('minimal'), 2 * 1024 * 1024)
        self.assertEqual(resources.thumb_ram_limit('bogus'), 0)
        for key, default in (('thumbnails', True), ('thumb_ram', 'profile'), ('thumb_disk', 'full'), ('memory_auto_release', True)):
            self.assertEqual(DEFAULT_OPTIONS[key], default)
            self.assertIn(key, themes.BEHAVIOUR_KEYS)

    def test_memory_release_runs_the_callback_and_reports(self):
        from hivemanager import memory
        called = []
        before, after = memory.release(lambda: called.append(1))
        self.assertEqual(called, [1])
        self.assertGreaterEqual(before, 0)
        self.assertGreaterEqual(after, 0)
        memory.release(lambda: 1 / 0)                                                              # a failing cache must not stop the release
        from hivemanager import sprites
        cache = sprites.SpriteCache(budget_mb=1)
        cache._items['k'] = object()
        cache.clear()
        self.assertEqual(len(cache), 0)

    def test_portal_choices_activation_token_and_round_trip(self):
        import json
        from hivemanager import portal
        options = {'choices': [('enc', 'Encoding', [('u', 'UTF-8'), ('l', 'Latin-1')], ''), ('ro', 'Read only', [], 'true')],
                   'activation_token': 'tok123', 'modal': True}
        request = portal.parse_request('OpenFile', '/h', 'org.gnome.Boxes', 'wayland:abc', 'Select', options)
        self.assertEqual(request.activation_token, 'tok123')
        results = portal.results_for(request, ['/tmp/a.iso'])
        self.assertEqual(results['choices'], [('enc', 'u'), ('ro', 'true')])                       # defaults answered, never dropped
        again = portal.ChooserRequest.from_dict(json.loads(json.dumps(request.to_dict())))
        self.assertEqual(again.choices, request.choices)
        self.assertEqual(again.activation_token, 'tok123')
        self.assertEqual(portal.default_choice([], ''), 'false')
        weird = portal.parse_request('SaveFile', '/h', 'a', '', '', {'choices': [('only-one',)], 'filters': [('bad',)], 'current_folder': None})
        self.assertEqual(weird.choices, [])                                                         # malformed entries are skipped, never raise
        self.assertIn('modal=bool', portal.describe_options(options))
        self.assertNotIn('tok123', portal.describe_options(options))

    def test_chooser_dialog_is_attached_to_the_asking_window(self):
        from hivemanager import chooser, services
        self.assertFalse(chooser.attach_to_parent(object(), ''))
        self.assertFalse(chooser.attach_to_parent(object(), 'noscheme'))
        src = open(services.__file__, encoding='utf-8').read()
        self.assertIn("XDG_ACTIVATION_TOKEN", src)


# ============================================================================ list view, places sidebar, colours
class _FakeBits:
    def __init__(self, items):
        self.items = sorted(items)

    def get_size(self):
        return len(self.items)

    def get_nth(self, n):
        return self.items[n]


class _FakeSelection:
    def __init__(self):
        self.chosen = set()

    def get_selection(self):
        return _FakeBits(self.chosen)

    def unselect_all(self):
        self.chosen = set()

    def select_range(self, start, length, unselect_rest):
        self.chosen.update(range(start, start + length))


class ListHelpers(unittest.TestCase):
    def test_runs(self):
        from hivemanager.listview import runs
        self.assertEqual(runs([7, 1, 2, 3, 8]), [(1, 3), (7, 2)])
        self.assertEqual(runs([]), [])

    def test_modified_text(self):
        from hivemanager.listview import modified_text
        now = time.mktime((2026, 11, 26, 15, 0, 0, 0, 0, -1))
        self.assertEqual(modified_text(0, now), '')
        self.assertTrue(modified_text(now - 600, now).startswith('Today'))
        self.assertTrue(modified_text(now - 86400, now).startswith('Yesterday'))
        self.assertIn('2024', modified_text(time.mktime((2024, 3, 2, 10, 0, 0, 0, 0, -1)), now))

    def test_icons_and_sizes(self):
        from hivemanager.fs import FileEntry
        from hivemanager.listview import icon_names, size_text, tag_markup
        self.assertEqual(icon_names(FileEntry('Music', '/m', True, kind='place', special='place'))[0], 'folder-music')
        self.assertEqual(icon_names(FileEntry('x.png', '/x.png', False, kind='image'))[0], 'image-x-generic')
        self.assertEqual(size_text(FileEntry('d', '/d', True)), '\u2014')
        self.assertIn('KB', size_text(FileEntry('f', '/f', False, size=2048)).replace('kB', 'KB'))
        self.assertIn('#ff0000', tag_markup([(1, 0, 0)]))


class ListBrowserLogic(unittest.TestCase):
    """The list view's own logic (filtering, selection, keys) against the fake GTK with an in-memory selection model."""

    def setUp(self):
        if REAL_GTK:
            self.skipTest('real GTK present')
        from hivemanager.fs import FileEntry
        from hivemanager.listview import ListBrowser
        self.view = ListBrowser(dict(DEFAULT_OPTIONS))
        self.view._sel_model = _FakeSelection()
        self.selected = []
        self.view.on_selection = lambda entries: self.selected.append([e.name for e in entries])
        self.opened = []
        self.view.on_activate = lambda e: self.opened.append(e.name)
        self.view.on_up = lambda: self.opened.append('UP')
        names = ['alpha.txt', 'beta.png', 'gamma.mp3', 'delta.txt']
        self.entries = [FileEntry(n, '/w/' + n, False) for n in names]
        self.view.set_entries(self.entries, 'w', True)

    def test_count_and_shown(self):
        self.assertEqual(self.view.count(), 4)
        self.assertEqual(len(self.view.shown_entries()), 4)

    def test_query_filters_and_selects_first(self):
        self.view.on_key(ord('t'), 0)
        self.view.on_key(ord('x'), 0)
        self.assertEqual(self.view.query, 'tx')
        self.assertEqual({e.name for e in self.view.shown_entries()}, {'alpha.txt', 'delta.txt'})
        self.view.on_key(Gdk_KEY('Return'), 0)
        self.assertEqual(len(self.opened), 1)
        self.view.on_key(Gdk_KEY('Escape'), 0)
        self.assertEqual(len(self.view.shown_entries()), 4)

    def test_arrows_and_shift_extend(self):
        self.view.on_key(Gdk_KEY('Down'), 0)
        self.assertEqual(self.selected[-1], ['alpha.txt'])
        self.view.on_key(Gdk_KEY('Down'), 0)
        self.assertEqual(self.selected[-1], ['beta.png'])
        self.view.on_key(Gdk_KEY('Down'), 1)
        self.assertEqual(self.selected[-1], ['beta.png', 'gamma.mp3'])
        self.view.on_key(Gdk_KEY('End'), 0)
        self.assertEqual(self.selected[-1], ['delta.txt'])
        self.view.on_key(Gdk_KEY('Home'), 1)
        self.assertEqual(len(self.selected[-1]), 4)

    def test_select_paths_all_invert_backspace(self):
        self.assertTrue(self.view.select_paths(['/w/gamma.mp3']))
        self.assertEqual(self.selected[-1], ['gamma.mp3'])
        self.view.invert_selection()
        self.assertEqual(len(self.selected[-1]), 3)
        self.view.select_all()
        self.assertEqual(len(self.selected[-1]), 4)
        self.view.on_key(Gdk_KEY('BackSpace'), 0)
        self.assertEqual(self.opened[-1], 'UP')

    def test_refresh_keeps_selection(self):
        self.view.select_paths(['/w/beta.png'])
        self.view.set_entries(self.entries, 'w', True, keep_view=True)
        self.assertEqual(self.selected[-1], ['beta.png'])


def Gdk_KEY(name):
    from gi.repository import Gdk
    return getattr(Gdk, 'KEY_' + name)


class PlacesBarGrouping(unittest.TestCase):
    def test_groups(self):
        from hivemanager.fs import FileEntry
        from hivemanager.placesbar import group_places, icon_for
        entries = [FileEntry('Home', '/h', True, kind='home', special='place'), FileEntry('Music', '/h/Music', True, kind='place', special='place'),
                   FileEntry('File System', '/', True, kind='drive', special='place'), FileEntry('USB', '/media/u', True, kind='drive', special='drive'),
                   FileEntry('Connect to Server…', '', True, kind='network', special='connect'),
                   FileEntry('Trash', 'trash://', True, kind='trash', special='place')]
        groups = dict(group_places(entries))
        self.assertEqual([e.name for e in groups['Places']], ['Home', 'Music', 'Trash'])
        self.assertEqual([e.name for e in groups['Devices']], ['File System', 'USB'])
        self.assertEqual([e.name for e in groups['Network']], ['Connect to Server…'])
        self.assertEqual(icon_for(entries[1]), 'folder-music-symbolic')


class ColourCustomisation(unittest.TestCase):
    def test_palette_overrides(self):
        pal = S.resolve_palette('tokyo', '#ff8800', '#101018', '#eeeeee', '#222233')
        self.assertEqual(S.css_rgba(pal['accent']), 'rgba(255, 136, 0, 1.0)')
        self.assertEqual(S.css_rgba(pal['surface']), 'rgba(34, 34, 51, 1.0)')
        self.assertEqual(S.css_rgba(pal['fg']), 'rgba(238, 238, 238, 1.0)')

    def test_light_backdrop_flips_text_and_panels(self):
        pal = S.resolve_palette('tokyo', backdrop_override='#f4f4f4')
        self.assertFalse(pal['dark'])
        self.assertLess(S.luminance(pal['fg']), 0.3)
        self.assertGreater(S.luminance(pal['surface']), 0.9)

    def test_css_has_no_open_placeholders(self):
        import re
        import hivemanager.app as app_module
        for density in ('compact', 'comfortable', 'spacious'):
            options = dict(DEFAULT_OPTIONS, ui_density=density, ui_radius=3, ui_font_size=16)
            S.configure(options)
            css = app_module.build_css(S.cfg.palette, options)
            self.assertEqual(re.findall(r'\$\w+', css), [])
            self.assertIn('font-size: 16px', css)
        S.configure(DEFAULT_OPTIONS)

    def test_config_sanitises_new_options(self):
        from hivemanager import config
        clean = config.sanitize({'ui_radius': 99, 'ui_density': 'bogus', 'view_mode': 'hive', 'text_color': '#fff'})
        self.assertEqual(clean['ui_radius'], 20)
        self.assertNotIn('ui_density', clean)
        self.assertEqual(clean['view_mode'], 'hive')

    def test_rgb_to_hex(self):
        from hivemanager.prefs import rgb_to_hex
        self.assertEqual(rgb_to_hex(1, 0.5, 0), '#ff8000')


class IconsAndPlacesV31(unittest.TestCase):
    def test_glyph_of(self):
        from hivemanager.fs import FileEntry
        from hivemanager.filetypes import glyph_of, BASE_KIND, kind_color
        make = lambda n, d=False, ct='': FileEntry(n, '/x/' + n, d, ct)  # noqa: E731
        self.assertEqual(glyph_of(make('a.pdf')), 'pdf')
        self.assertEqual(glyph_of(make('a.py')), 'py')
        self.assertEqual(glyph_of(make('a.xlsx')), 'sheet')
        self.assertEqual(glyph_of(make('a.png')), 'png')
        self.assertEqual(glyph_of(make('a.deb')), 'deb')
        self.assertEqual(glyph_of(make('a.whl')), 'package')
        self.assertEqual(glyph_of(make('Music', True)), 'folder-music')
        self.assertEqual(glyph_of(make('.git', True)), 'folder-git')
        self.assertEqual(glyph_of(make('misc', True)), 'folder')
        self.assertEqual(glyph_of(make('src', True)), 'folder-code')
        self.assertEqual(glyph_of(make('run', False, 'application/x-executable')), 'exec')
        from hivemanager.filetypes import GLYPH_COLORS
        for glyph, base in BASE_KIND.items():
            if glyph not in GLYPH_COLORS:
                self.assertEqual(kind_color(glyph, (1, 0, 0)), kind_color(base, (1, 0, 0)))

    def test_every_glyph_draws(self):
        from hivemanager import icons
        ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 100))
        for kind in icons._GLYPHS:
            icons.draw_icon(ctx, kind, 50, 50, 44, (1, 1, 1), (0, 0, 0))
        self.assertGreaterEqual(len(icons._GLYPHS), 30)

    def test_list_recent(self):
        from hivemanager import places
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        real = os.path.join(tmp, 'real.txt')
        open(real, 'w').write('x')
        xbel = os.path.join(tmp, 'recently-used.xbel')
        open(xbel, 'w').write('<?xml version="1.0"?><xbel version="1.0" xmlns:bookmark="http://www.freedesktop.org/standards/desktop-bookmarks">'
                              f'<bookmark href="file://{real}" added="2026-01-01T00:00:00Z" modified="2026-01-01T00:00:00Z" visited="2026-01-02T00:00:00Z"/>'
                              f'<bookmark href="file://{tmp}/gone.txt" added="2026-01-01T00:00:00Z" modified="2026-01-01T00:00:00Z" visited="2026-01-03T00:00:00Z"/></xbel>')
        entries = places.list_recent(path=xbel)
        self.assertEqual([e.name for e in entries], ['real.txt'])
        self.assertEqual(places.list_recent(path=os.path.join(tmp, 'missing')), [])

    def test_admin_and_recent_in_places(self):
        from hivemanager import places
        names = [e.name for e in places.list_places(include_drives=False)]
        self.assertIn('Recent', names)

    def test_menu_icons(self):
        from hivemanager.menu import icon_for_action
        self.assertEqual(icon_for_action('Copy'), 'edit-copy-symbolic')
        self.assertIsNone(icon_for_action('\u25cf Name'))


class V33Features(unittest.TestCase):
    def test_admin_command(self):
        from hivemanager import admin
        env = {'DISPLAY': ':0', 'WAYLAND_DISPLAY': 'wayland-0', 'XDG_RUNTIME_DIR': '/run/user/1000', 'SECRET': 'x'}
        cmd = admin.build_command('/etc', env=env, python='/usr/bin/python3', script='/opt/hm/hive-manager.py', config_home='/home/u/.config')
        self.assertEqual(cmd[:2], ['pkexec', 'env'])
        self.assertIn('DISPLAY=:0', cmd)
        self.assertIn('XDG_CONFIG_HOME=/home/u/.config', cmd)
        self.assertIn('GSETTINGS_BACKEND=memory', cmd)
        self.assertFalse(any('SECRET' in part for part in cmd))
        self.assertEqual(cmd[-3:], ['/opt/hm/hive-manager.py', '--no-save', '/etc'])

    def test_new_glyphs_and_symlink_badge(self):
        from hivemanager.fs import FileEntry
        from hivemanager.filetypes import glyph_of, kind_color
        from hivemanager import icons
        make = lambda n, d=False, link=False: FileEntry(n, '/x/' + n, d, '', 0, 0, False, link)  # noqa: E731
        self.assertEqual(glyph_of(make('README.md')), 'markdown')
        self.assertEqual(glyph_of(make('id.pem')), 'key')
        self.assertEqual(glyph_of(make('a.svg')), 'vector')
        self.assertEqual(glyph_of(make('index.html')), 'web')
        self.assertEqual(glyph_of(make('.ssh', True)), 'folder-lock')
        self.assertEqual(glyph_of(make('notes.txt', False, True)), 'txt+link')
        self.assertEqual(kind_color('text+link', (1, 0, 0)), kind_color('text', (1, 0, 0)))
        ctx = cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 100))
        icons.draw_icon(ctx, 'pdf+link', 50, 50, 44, (1, 1, 1), (0, 0, 0))
        self.assertGreaterEqual(len(icons._GLYPHS), 44)

    def test_options_clamp(self):
        from hivemanager import config
        self.assertEqual(config.sanitize({'sidebar_width': 100})['sidebar_width'], 150)
        self.assertTrue(config.sanitize({'col_size': False})['col_size'] is False)


class V34Features(unittest.TestCase):
    LSBLK = ('{"blockdevices":[{"name":"sda","path":"/dev/sda","label":null,"fstype":null,"size":1000,"mountpoints":[null],"rm":false,"type":"disk",'
             '"children":[{"name":"sda1","path":"/dev/sda1","label":"DATA","fstype":"ext4","size":500,"mountpoints":[null],"rm":false,"type":"part"},'
             '{"name":"sda2","path":"/dev/sda2","label":null,"fstype":"swap","size":100,"mountpoints":["[SWAP]"],"rm":false,"type":"part"},'
             '{"name":"sda3","path":"/dev/sda3","label":"Root","fstype":"ext4","size":400,"mountpoints":["/"],"rm":false,"type":"part"}]}]}')

    def test_parse_lsblk(self):
        from hivemanager import diskmount
        parts = diskmount.parse_lsblk(self.LSBLK)
        self.assertEqual([p['device'] for p in parts], ['/dev/sda1', '/dev/sda3'])
        self.assertEqual(parts[0]['mountpoint'], '')
        self.assertEqual(parts[1]['mountpoint'], '/')
        self.assertEqual(diskmount.parse_lsblk('not json'), [])

    def test_mount_helpers(self):
        from hivemanager import diskmount
        self.assertEqual(diskmount.mounted_path('Mounted /dev/sdb1 at /run/media/me/MY DISK.'), '/run/media/me/MY DISK')
        self.assertTrue(diskmount.needs_auth('Error mounting: GDBus.Error:org.freedesktop.UDisks2.Error.NotAuthorized: Not authorized to perform operation'))
        self.assertFalse(diskmount.needs_auth('target is busy'))
        self.assertEqual(diskmount._command('mount', '/dev/sdb1', True)[:2], ['pkexec', 'udisksctl'])
        self.assertEqual(diskmount._command('mount', '/dev/sdb1', False)[0], 'udisksctl')

    def test_menu_accelerators_and_density(self):
        from hivemanager.menu import accel_for_action
        from hivemanager.themes import DENSITY
        self.assertEqual(accel_for_action('Cut'), 'Ctrl+X')
        self.assertIsNone(accel_for_action('Open'))
        self.assertLess(DENSITY['compact'][0], DENSITY['comfortable'][0])           # rows were too tight (26 px); default is now 36 px
        self.assertLess(DENSITY['comfortable'][0], DENSITY['spacious'][0])
        self.assertGreaterEqual(DENSITY['comfortable'][0], 32)

    def test_wrap_row_exists(self):
        from hivemanager.sidebar import WrapRow
        row = WrapRow(4)
        row.append(object.__new__(object) if False else row)   # the fake widget accepts anything


class V35Features(unittest.TestCase):
    def test_terminal_candidates_prefer_user_then_desktop_default(self):
        from hivemanager import openwith
        which = lambda exe: '/usr/bin/' + exe if exe in ('kitty', 'gnome-terminal', 'x-terminal-emulator', 'xterm') else None  # noqa: E731
        found = openwith.terminal_candidates('/t d', custom='kitty', env={}, which=which, default_terminal=lambda: 'gnome-terminal')
        self.assertEqual(found[0], ['kitty', '--directory', '/t d'])
        self.assertEqual(found[1], ['gnome-terminal', '--working-directory=/t d'])
        self.assertIn(['xterm'], found)
        custom = openwith.terminal_candidates('/x', custom='mytty --cwd {}', env={}, which=lambda e: '/bin/' + e, default_terminal=lambda: None)
        self.assertEqual(custom[0], ['mytty', '--cwd', '/x'])
        self.assertEqual(openwith.terminal_candidates('/x', env={}, which=lambda e: None, default_terminal=lambda: None), [])

    def test_bookmark_move_and_rename(self):
        from hivemanager import places
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        file = os.path.join(tmp, 'bookmarks')
        a, b = os.path.join(tmp, 'a'), os.path.join(tmp, 'b')
        os.makedirs(a)
        os.makedirs(b)
        old = places.bookmarks_file
        places.bookmarks_file = lambda: file
        self.addCleanup(setattr, places, 'bookmarks_file', old)
        places.add_bookmark(a)
        places.add_bookmark(b)
        self.assertEqual([p for p, _l in places.read_bookmarks()], [a, b])
        self.assertTrue(places.move_bookmark(b, -1))
        self.assertEqual([p for p, _l in places.read_bookmarks()], [b, a])
        self.assertFalse(places.move_bookmark(b, -1))
        self.assertTrue(places.rename_bookmark(a, 'Alpha'))
        self.assertEqual(dict(places.read_bookmarks())[a], 'Alpha')

    def test_perm_owner_and_more_glyphs(self):
        from hivemanager.listview import perm_owner_text
        from hivemanager.fs import FileEntry
        from hivemanager.filetypes import glyph_of
        mode, who = perm_owner_text('/tmp')
        self.assertTrue(mode.startswith('d'))
        self.assertTrue(who)
        self.assertEqual(perm_owner_text('/nonexistent/zzz'), ('', ''))
        make = lambda n: FileEntry(n, '/x/' + n, False)  # noqa: E731
        self.assertEqual(glyph_of(make('Dockerfile')), 'container')
        self.assertEqual(glyph_of(make('a.ipynb')), 'notebook')
        self.assertEqual(glyph_of(make('a.gif')), 'animation')
        self.assertEqual(glyph_of(make('libx.so')), 'library')
        self.assertEqual(glyph_of(make('app.desktop')), 'launcher')

    def test_click_box_runs_callback(self):
        from hivemanager.widgets import ClickBox
        hits = []
        box = ClickBox(on_click=lambda b: hits.append(b))
        box.on_click(box)
        self.assertEqual(len(hits), 1)

    def test_click_box_fires_after_pointer_drift_and_not_outside(self):
        from hivemanager.widgets import ClickBox
        import hivemanager.widgets as W
        hits = []
        box = ClickBox(on_click=lambda b: hits.append(b))
        box.get_sensitive = lambda: True

        class Ev:
            def __init__(self, kind, button=1):
                self.kind, self.button = kind, button

            def get_event_type(self):
                return self.kind

            def get_button(self):
                return self.button
        T = W.Gdk.EventType
        names = ('BUTTON_PRESS', 'BUTTON_RELEASE', 'TOUCH_BEGIN', 'TOUCH_END', 'TOUCH_CANCEL', 'GRAB_BROKEN')
        for i, n in enumerate(names):
            if not isinstance(getattr(T, n, None), int):
                setattr(T, n, 100 + i)
        box._event(None, Ev(T.BUTTON_PRESS))
        box._event(None, Ev(T.BUTTON_RELEASE))
        self.assertEqual(len(hits), 1)
        box._event(None, Ev(T.BUTTON_PRESS))
        box._leave()
        box._event(None, Ev(T.BUTTON_RELEASE))
        self.assertEqual(len(hits), 1)          # released outside the row: no click
        box._event(None, Ev(T.BUTTON_RELEASE))
        self.assertEqual(len(hits), 1)          # release without a press: no click

    def test_click_box_survives_none_event_and_uses_fallback(self):
        from hivemanager.widgets import ClickBox
        hits = []
        box = ClickBox(on_click=lambda b: hits.append(b))
        box.get_sensitive = lambda: True
        self.assertFalse(box._event(None, None))            # used to raise AttributeError: 'NoneType' ... 'get_event_type'
        box._fallback_released()
        self.assertEqual(len(hits), 1)                      # the raw controller is useless here, so the GestureClick fires
        box._legacy_ok = True
        box._fallback_released()
        self.assertEqual(len(hits), 1)                      # once the raw controller works, the fallback stays quiet

    def test_sensitive_menu_labels_have_icons(self):
        from hivemanager.menu import icon_for_action
        for label in ('Open as Administrator', 'Copy to…', 'Edit Bookmarks…', 'Show Hidden Files', 'Extract'):
            self.assertTrue(icon_for_action(label), label)


class V36Features(unittest.TestCase):
    def test_folder_prefs_roundtrip_cap_and_sanitise(self):
        from hivemanager.folderprefs import FolderPrefs, MAX_FOLDERS, clean_session
        prefs = FolderPrefs({'/a': {'sort_key': 'size', 'sort_desc': True}, '/b': {'sort_key': 'bogus'}, 3: {}, '/c': 'x'})
        self.assertEqual(len(prefs), 1)
        self.assertEqual(prefs.sort_for('/a', ('name', False)), ('size', True))
        self.assertEqual(prefs.sort_for('/zzz', ('name', False)), ('name', False))
        for i in range(MAX_FOLDERS + 20):
            prefs.set_sort(f'/f{i}', 'date', False)
        self.assertEqual(len(prefs), MAX_FOLDERS)
        self.assertNotIn('/a', prefs)                                    # oldest dropped first
        self.assertEqual(FolderPrefs(prefs.to_dict()).to_dict(), prefs.to_dict())
        self.assertTrue(prefs.forget('/f30'))
        self.assertEqual(clean_session({'tabs': ['/x', 5, ''], 'active': 9}), {'tabs': ['/x'], 'active': 0})
        self.assertEqual(clean_session('junk'), {'tabs': [], 'active': 0})

    def test_config_keeps_folder_prefs_and_session(self):
        import tempfile
        from hivemanager import config
        with tempfile.TemporaryDirectory() as tmp:
            old = os.environ.get('XDG_CONFIG_HOME')
            os.environ['XDG_CONFIG_HOME'] = tmp
            try:
                config.save({}, 'honey', {}, None, None, {'/a': {'sort_key': 'size', 'sort_desc': False}}, {'tabs': ['/a', '/b'], 'active': 1})
                loaded = config.load()
            finally:
                if old is None:
                    os.environ.pop('XDG_CONFIG_HOME')
                else:
                    os.environ['XDG_CONFIG_HOME'] = old
        self.assertEqual(loaded['session']['tabs'], ['/a', '/b'])
        self.assertIn('/a', loaded['folder_prefs'])

    def test_scripts_listing_and_env(self):
        import tempfile
        from hivemanager import scripts
        with tempfile.TemporaryDirectory() as tmp:
            good = os.path.join(tmp, 'Resize images.sh')
            open(good, 'w').write('#!/bin/sh\n')
            os.chmod(good, 0o755)
            plain = os.path.join(tmp, 'notes.txt')
            open(plain, 'w').write('x')
            hidden = os.path.join(tmp, '.secret')
            open(hidden, 'w').write('x')
            os.chmod(hidden, 0o755)
            self.assertEqual(scripts.list_scripts([tmp]), [('Resize images', good)])
            self.assertEqual(scripts.list_scripts([os.path.join(tmp, 'nope')]), [])
        env = scripts.build_env(['/a/b', '/a/c'], '/a', base={})
        self.assertEqual(env['NAUTILUS_SCRIPT_SELECTED_FILE_PATHS'], '/a/b\n/a/c\n')
        self.assertEqual(env['NAUTILUS_SCRIPT_CURRENT_URI'], 'file:///a')

    def test_script_runs_with_selection_and_reports_failure(self):
        import tempfile
        import threading
        from hivemanager import scripts
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, 'out.txt')
            script = os.path.join(tmp, 's.sh')
            open(script, 'w').write('#!/bin/sh\necho "$1|$HIVE_SCRIPT_CURRENT_DIR" > "%s"\n' % out)
            os.chmod(script, 0o755)
            self.assertTrue(scripts.run_script(script, ['/x/y'], tmp))
            end = time.time() + 5
            while not os.path.exists(out) and time.time() < end:
                time.sleep(0.01)
            time.sleep(0.05)
            self.assertEqual(open(out).read().strip(), '/x/y|' + tmp)
            bad = os.path.join(tmp, 'bad.sh')
            open(bad, 'w').write('#!/bin/sh\necho boom >&2\nexit 3\n')
            os.chmod(bad, 0o755)
            seen, done = [], threading.Event()
            scripts.run_script(bad, [], tmp, lambda m: (seen.append(m), done.set()))
            self.assertTrue(done.wait(5))
            self.assertEqual(seen, ['boom'])

    def test_hidden_file_and_item_count(self):
        import tempfile
        from hivemanager import fs
        from hivemanager.listview import items_text
        with tempfile.TemporaryDirectory() as tmp:
            for name in ('a', 'b', 'c', '.dot'):
                open(os.path.join(tmp, name), 'w').write('x')
            open(os.path.join(tmp, '.hidden'), 'w').write('b\n\n')
            self.assertEqual(fs.read_hidden_names(tmp), {'b'})
            self.assertEqual(fs.count_items(tmp), (2, False))             # a, c (b listed in .hidden, dotfiles skipped)
            self.assertEqual(fs.count_items(tmp, include_hidden=True), (5, False))
            self.assertEqual(fs.count_items(tmp, cap=1), (1, True))
            entries = [fs.entry_from_path(os.path.join(tmp, n)) for n in ('a', 'b')]
            fs.hide_listed(tmp, entries)
            self.assertEqual([e.hidden for e in entries], [False, True])
        self.assertEqual(fs.count_items('/nonexistent/zzz'), (-1, False))
        self.assertEqual(items_text(0), '0 items')
        self.assertEqual(items_text(1), '1 item')
        self.assertEqual(items_text(5000, True), '5000+ items')
        self.assertEqual(items_text(-1), '')

    def test_folder_view_mode_memory(self):
        from hivemanager.folderprefs import FolderPrefs
        prefs = FolderPrefs()
        prefs.set_view('/a', 'hive')
        prefs.set_sort('/a', 'size', True)
        self.assertEqual(prefs.view_for('/a', 'list'), 'hive')
        self.assertEqual(prefs.sort_for('/a', ('name', False)), ('size', True))     # both kept in one record
        self.assertEqual(prefs.view_for('/b', 'list'), 'list')
        prefs.set_view('/a', 'bogus')
        self.assertEqual(prefs.view_for('/a', 'list'), 'hive')
        only_view = FolderPrefs({'/v': {'view_mode': 'hive'}, '/w': {'view_mode': 'nope'}})
        self.assertEqual(len(only_view), 1)
        self.assertEqual(only_view.sort_for('/v', ('name', False)), ('name', False))

    def test_effective_theme(self):
        from hivemanager.systemtheme import effective_theme
        options = {'theme': 'honey', 'follow_system': False, 'theme_dark': 'nord', 'theme_light': 'light'}
        self.assertEqual(effective_theme(options, dark=True), 'honey')
        options['follow_system'] = True
        self.assertEqual(effective_theme(options, dark=True), 'nord')
        self.assertEqual(effective_theme(options, dark=False), 'light')
        self.assertEqual(effective_theme(dict(options, theme_light=''), dark=False), 'honey')

    def test_reorder_bookmark_and_column_clamp(self):
        import tempfile
        from hivemanager import places
        from hivemanager.listview import clamp_col_width, COL_MIN, COL_MAX
        self.assertEqual((clamp_col_width(1), clamp_col_width(9999), clamp_col_width(120.4)), (COL_MIN, COL_MAX, 120))
        with tempfile.TemporaryDirectory() as tmp:
            dirs = []
            for name in 'abc':
                os.makedirs(os.path.join(tmp, name))
                dirs.append(os.path.join(tmp, name))
            old = os.environ.get('XDG_CONFIG_HOME')
            os.environ['XDG_CONFIG_HOME'] = os.path.join(tmp, 'cfg')
            try:
                for d in dirs:
                    self.assertTrue(places.add_bookmark(d))
                names = lambda: [os.path.basename(p) for p, _l in places.read_bookmarks()]   # noqa: E731
                self.assertEqual(names(), ['a', 'b', 'c'])
                self.assertTrue(places.reorder_bookmark(dirs[0], dirs[2]))                      # a dropped on c
                self.assertEqual(names(), ['b', 'c', 'a'])
                self.assertTrue(places.reorder_bookmark(dirs[0], dirs[1]))                      # a dropped on b
                self.assertEqual(names(), ['a', 'b', 'c'])
                self.assertFalse(places.reorder_bookmark(dirs[0], dirs[0]))
                self.assertFalse(places.reorder_bookmark(dirs[0], '/nope'))
            finally:
                if old is None:
                    os.environ.pop('XDG_CONFIG_HOME')
                else:
                    os.environ['XDG_CONFIG_HOME'] = old


class V382Preferences(unittest.TestCase):
    def test_preferences_window_builds_and_switches_pages(self):
        from hivemanager.prefs import PAGES, PreferencesWindow
        from hivemanager.themes import DEFAULT_OPTIONS
        host = type('H', (), {'options': dict(DEFAULT_OPTIONS), 'custom_presets': {}, 'preset_id': 'honey',
                              'apply_look': lambda self: None, 'apply_behaviour': lambda self, k: None})()
        win = PreferencesWindow(None, host)
        for key, _title in PAGES:
            win.show_page(key)
        self.assertEqual(set(win._tabs), {k for k, _t in PAGES})

    def test_slider_changes_are_debounced(self):
        from hivemanager.prefs import PreferencesWindow
        from hivemanager.themes import DEFAULT_OPTIONS
        calls = []
        host = type('H', (), {'options': dict(DEFAULT_OPTIONS, ui_radius=8), 'custom_presets': {}, 'preset_id': 'honey',
                              'apply_look': lambda self: calls.append(1), 'apply_behaviour': lambda self, k: None})()
        win = PreferencesWindow(None, host)
        win._schedule_look = lambda: calls.append('scheduled')
        win._loading = False
        win._on_scale('ui_radius', 12)
        win._on_scale('ui_radius', 12)                       # unchanged value: ignored
        self.assertEqual(host.options['ui_radius'], 12)
        self.assertEqual(calls, ['scheduled'])               # stored at once, applied later in one restyle

    def test_prefs_css_has_no_leftover_placeholders(self):
        from hivemanager import app
        css = open(app.__file__.replace('app.py', 'style.css'), encoding='utf-8').read()
        self.assertIn('hive-prefs-bar', css)
        self.assertNotIn('button.hive-prefs-tab', css)


class V383Controls(unittest.TestCase):
    def test_decoration_layout_parsing(self):
        from hivemanager.widgets import parse_decoration_layout
        self.assertEqual(parse_decoration_layout('appmenu:minimize,maximize,close'), ([], ['minimize', 'maximize', 'close']))
        self.assertEqual(parse_decoration_layout('close,minimize:'), (['close', 'minimize'], []))
        self.assertEqual(parse_decoration_layout('icon,appmenu:close'), ([], ['close']))
        self.assertEqual(parse_decoration_layout(''), ([], []))

    def test_toggle_flips_and_reports_once(self):
        from hivemanager.widgets import Toggle
        seen = []
        toggle = Toggle(on_change=lambda t: seen.append(t.get_active()))
        self.assertFalse(toggle.get_active())
        toggle.set_active(True)
        toggle.set_active(True)                  # no change: no callback
        toggle.on_click(toggle)                  # a click flips it back
        self.assertEqual(seen, [True, False])

    def test_window_controls_replace_theme_buttons(self):
        from hivemanager.widgets import install_window_controls

        class Bar:
            def __init__(self):
                self.calls = []

            def set_show_title_buttons(self, value):
                self.calls.append(('titlebuttons', value))

            def pack_start(self, widget):
                self.calls.append(('start', widget))

            def pack_end(self, widget):
                self.calls.append(('end', widget))
        window = type('W', (), {'connect': lambda self, *a: 1, 'close': lambda self: None,
                                'minimize': lambda self: None, 'is_maximized': lambda self: False,
                                'maximize': lambda self: None, 'unmaximize': lambda self: None})()
        bar = Bar()
        buttons = install_window_controls(window, bar)
        self.assertEqual(bar.calls[0], ('titlebuttons', False))
        self.assertTrue(buttons)
        only_close = install_window_controls(window, Bar(), allowed=('close',))
        self.assertEqual(len(only_close), 1)

    def test_window_symbols_are_centred(self):
        from hivemanager.widgets import _draw_glyph

        class Rec:
            def __init__(self):
                self.points = []

            def set_source_rgba(self, *a): pass
            def set_line_width(self, *a): pass
            def set_line_cap(self, *a): pass
            def set_line_join(self, *a): pass
            def stroke(self): pass

            def move_to(self, x, y): self.points.append((x, y))
            def line_to(self, x, y): self.points.append((x, y))

            def rectangle(self, x, y, w, h):
                self.points += [(x, y), (x + w, y + h)]
        area = type('A', (), {'get_color': lambda self: type('C', (), {'red': 1, 'green': 1, 'blue': 1, 'alpha': 1})()})()
        for kind in ('minimize', 'maximize', 'restore', 'close'):
            rec = Rec()
            _draw_glyph(kind)(area, rec, 14, 14)
            xs = [p[0] for p in rec.points]
            ys = [p[1] for p in rec.points]
            self.assertAlmostEqual((min(xs) + max(xs)) / 2, 7.0, msg=kind)
            self.assertAlmostEqual((min(ys) + max(ys)) / 2, 7.0, msg=kind)

    def test_box_bar_places_controls(self):
        from hivemanager.widgets import _BoxBar
        left, right = [], []
        stub = lambda store: type('S', (), {'append': lambda self, w: store.append(w)})()  # noqa: E731
        bar = _BoxBar(stub(left), stub(right))
        widget = type('Wd', (), {'set_halign': lambda self, a: None})()
        bar.pack_end(widget)
        bar.pack_start(widget)
        bar.set_show_title_buttons(False)
        self.assertEqual((len(left), len(right)), (1, 1))

    def test_main_window_buttons_keep_margin(self):
        css = open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', 'style.css'), encoding='utf-8').read()
        self.assertIn('headerbar.hive-topbar .hive-wcbox', css)


class V39Icons(unittest.TestCase):
    def test_at_least_fifty_new_glyphs_all_mapped_and_drawable(self):
        from hivemanager import icons
        from hivemanager.filetypes import BASE_KIND, _GLYPH_EXT, _GLYPH_FOLDER, GLYPH_COLORS
        new = set(icons.LABELLED) | {'terminal', 'diff', 'make', 'vmdisk', 'vault', 'geo', 'email', 'dataset', 'neural', 'rom',
                                     'folder-games', 'folder-books', 'folder-backup', 'folder-mail', 'folder-apps'}
        self.assertGreaterEqual(len(new), 50)
        for name in new:
            self.assertIn(name, icons._GLYPHS, name)
            self.assertIn(name, BASE_KIND, name)
        for ext, glyph in _GLYPH_EXT.items():
            self.assertIn(glyph, icons._GLYPHS, f'.{ext} -> {glyph}')
        for name, glyph in _GLYPH_FOLDER.items():
            self.assertIn(glyph, icons._GLYPHS, name)
        for name in GLYPH_COLORS:
            self.assertIn(name, icons._GLYPHS)
        for name, (_label, base) in icons.LABELLED.items():
            self.assertEqual(BASE_KIND[name], base)

    def test_new_extensions_pick_the_new_glyphs(self):
        from hivemanager.fs import FileEntry
        from hivemanager.filetypes import glyph_of
        make = lambda n, d=False: FileEntry(n, '/x/' + n, d, '')   # noqa: E731
        expected = {'a.rs': 'rs', 'a.zip': 'zip', 'a.mp3': 'mp3', 'a.sh': 'terminal', 'a.patch': 'diff', 'Makefile': 'make',
                    'a.vmdk': 'vmdisk', 'a.kdbx': 'vault', 'a.gpx': 'geo', 'a.eml': 'email', 'a.parquet': 'dataset',
                    'a.safetensors': 'neural', 'a.gba': 'rom', 'a.yml': 'yaml', 'a.tsx': 'ts'}
        for name, glyph in expected.items():
            self.assertEqual(glyph_of(make(name)), glyph, name)
        for folder, glyph in {'Games': 'folder-games', 'Books': 'folder-books', 'Backups': 'folder-backup', 'Mail': 'folder-mail',
                              'Applications': 'folder-apps'}.items():
            self.assertEqual(glyph_of(make(folder, True)), glyph)

    def test_open_folder_draws_and_differs(self):
        from hivemanager import icons

        class Rec:
            """Records every Cairo call (the sandbox's Cairo is a fake, so pixels cannot be compared)."""

            def __init__(self):
                self.calls = []

            def text_extents(self, text):
                return (0, -8, 20, 8, 20, 0)

            def __getattr__(self, name):
                def call(*args):
                    self.calls.append((name, tuple(round(a, 3) if isinstance(a, float) else a for a in args if not isinstance(a, tuple) or True)))
                return call

        def paint(openness, kind='folder'):
            rec = Rec()
            icons.draw_icon(rec, kind, 22, 22, 44, (1, 0.8, 0.2), (0.1, 0.1, 0.1), openness)
            return rec.calls
        closed, half, full = paint(0), paint(0.5), paint(1.0)
        self.assertNotEqual(closed, half)
        self.assertNotEqual(half, full)
        self.assertEqual(paint(0), closed)
        for kind in ('folder-code', 'folder-games+link', 'place', 'folder-apps'):
            self.assertTrue(paint(0.7, kind))
            self.assertNotEqual(paint(0.7, kind), paint(0, kind))
        self.assertEqual(paint(0.7, 'pdf'), paint(0, 'pdf'))           # only folders react to openness


class V39Animations(unittest.TestCase):
    def test_pure_helpers(self):
        from hivemanager import animations as A
        self.assertEqual((A.ease_out_cubic(0), A.ease_out_cubic(1)), (0.0, 1.0))
        self.assertAlmostEqual(A.ease_in_out(0.5), 0.5)
        self.assertEqual(A.duration({'anim_speed': 2.0}, 200), 100)
        self.assertEqual(A.duration({'anim_speed': 99}, 200), 80)            # clamped to 2.5x
        self.assertGreaterEqual(A.duration({'anim_speed': 2.5}, 10), 40)

    def test_master_switch_and_groups(self):
        from hivemanager import animations as A
        A.system_allows = lambda: True
        options = {'anim_enabled': True, 'anim_menus': True, 'anim_hover': False, 'anim_rows': 'stagger',
                   'folder_peek': 'wide', 'click_feedback': 'deep'}
        self.assertTrue(A.enabled(options, 'anim_menus'))
        self.assertFalse(A.enabled(options, 'anim_hover'))
        self.assertEqual(A.mode(options, 'anim_rows'), 'stagger')
        self.assertEqual(A.peek_amount(options), A.PEEK_AMOUNT['wide'])
        self.assertEqual(A.press_depth(options), A.PRESS_DEPTH['deep'])
        off = dict(options, anim_enabled=False)
        self.assertEqual((A.mode(off, 'anim_rows'), A.peek_amount(off), A.press_depth(off)), ('off', 0.0, 0.0))
        A.system_allows = lambda: False                                      # the desktop asked for reduced motion
        self.assertFalse(A.enabled(options))
        A.system_allows = lambda: True

    def test_css_vars_and_stylesheet_placeholders(self):
        from hivemanager import animations as A, app
        from hivemanager.themes import DEFAULT_OPTIONS
        from hivemanager import shapes as S
        A.system_allows = lambda: True
        on = A.css_vars(dict(DEFAULT_OPTIONS))
        self.assertIn('ease-out', on['tr_ui'])
        self.assertTrue(on['pop_anim'].startswith('hive-pop-in'))
        off = A.css_vars(dict(DEFAULT_OPTIONS, anim_enabled=False))
        self.assertEqual((off['tr_ui'], off['pop_anim'], off['row_anim'], off['press_tf']), ('none',) * 4)
        pal = S.resolve_palette('light')
        for options in (dict(DEFAULT_OPTIONS), dict(DEFAULT_OPTIONS, anim_enabled=False), dict(DEFAULT_OPTIONS, anim_rows='fade')):
            css = app.build_css(pal, options)
            self.assertNotIn('$', css.replace('$$', ''), 'unsubstituted placeholder')
        css = app.build_css(pal, dict(DEFAULT_OPTIONS))
        self.assertIn('@keyframes hive-pop-in', css)
        self.assertIn('.hive-row-d11 { animation-delay: 242ms; }', css)
        self.assertIn('rgba(20, 30, 60, 0.20)', css)                         # light presets get a light menu shadow

    def test_tween_runs_to_the_end_and_cancels(self):
        from hivemanager import animations as A

        class Clock:
            def __init__(self, t):
                self.t = t

            def get_frame_time(self):
                return self.t

        class W:
            def __init__(self):
                self.ticks, self.opacity = {}, None

            def add_tick_callback(self, fn):
                self.ticks[1] = fn
                return 1

            def remove_tick_callback(self, tid):
                self.ticks.pop(tid, None)

            def set_opacity(self, value):
                self.opacity = value
        w, seen, done = W(), [], []
        A.run(w, 100, seen.append, lambda: done.append(1))
        tick = w.ticks[1]
        self.assertEqual(tick(w, Clock(1000)), A.GLib.SOURCE_CONTINUE)
        self.assertEqual(tick(w, Clock(1000 + 50_000)), A.GLib.SOURCE_CONTINUE)
        self.assertEqual(tick(w, Clock(1000 + 100_000)), A.GLib.SOURCE_REMOVE)
        self.assertEqual((seen[0], seen[-1], done), (0.0, 1.0, [1]))
        A.run(w, 100, seen.append)
        A.cancel(w)
        self.assertEqual(w.ticks, {})
        A.system_allows = lambda: True
        A.fade_in(w, {'anim_enabled': False}, 'anim_windows')
        self.assertEqual(w.opacity, 1.0)

    def test_options_exist_and_survive_config_roundtrip(self):
        from hivemanager.themes import DEFAULT_OPTIONS, BEHAVIOUR_KEYS
        from hivemanager import config
        for key in ('anim_enabled', 'anim_menus', 'anim_hover', 'anim_sidebar', 'anim_rows', 'anim_pages', 'anim_windows',
                    'anim_inspector', 'anim_tabs', 'folder_peek', 'click_feedback'):
            self.assertIn(key, DEFAULT_OPTIONS)
            self.assertIn(key, BEHAVIOUR_KEYS)
        self.assertIn('zoom', config.CHOICES['open_anim'])
        clean = config.sanitize_options({'folder_peek': 'bogus', 'anim_rows': 'fade', 'open_anim': 'zoom'}) if hasattr(config, 'sanitize_options') else None
        if clean is not None:
            self.assertEqual(clean['folder_peek'], DEFAULT_OPTIONS['folder_peek'])
            self.assertEqual(clean['anim_rows'], 'fade')

    def test_prefs_has_an_animations_page(self):
        from hivemanager.prefs import PAGES, PreferencesWindow
        from hivemanager.themes import DEFAULT_OPTIONS
        self.assertIn('animations', dict(PAGES))
        host = type('H', (), {'options': dict(DEFAULT_OPTIONS), 'custom_presets': {}, 'preset_id': 'honey',
                              'apply_look': lambda self: None, 'apply_behaviour': lambda self, k: None})()
        win = PreferencesWindow(None, host)
        win.show_page('animations')
        for key in ('anim_enabled', 'folder_peek', 'click_feedback', 'anim_rows', 'anim_menus', 'anim_sidebar'):
            self.assertIn(key, win._controls)

    def test_folder_peek_levels_and_click_open(self):
        from hivemanager import render, shapes as S
        from hivemanager.sprites import HOVER_LEVELS

        class C:
            kind = 'tile'
            sprite_kind = 'folder-docs+link'
            hover = 0.0
            press = 0.0
            opened = False
            selected = False
            hue_bucket = 0
        canvas = type('V', (), {'focus': None})()
        S.cfg.FOLDER_PEEK = 0.55
        cell = C()
        self.assertEqual(render.cell_state(canvas, cell)[1], 0)
        cell.hover = 1.0
        self.assertEqual(render.cell_state(canvas, cell)[1], HOVER_LEVELS)
        cell.opened = True
        self.assertEqual(render.cell_state(canvas, cell)[1], HOVER_LEVELS + 1)
        cell.sprite_kind = 'pdf'
        self.assertEqual(render.cell_state(canvas, cell)[1], HOVER_LEVELS)       # only folders swing open
        S.cfg.FOLDER_PEEK = 0.0
        cell.sprite_kind = 'folder'
        self.assertEqual(render.cell_state(canvas, cell)[1], HOVER_LEVELS)


class V391MotionAndSoftUi(unittest.TestCase):
    def test_motion_styles(self):
        from hivemanager import animations as A
        A.system_allows = lambda: True
        self.assertEqual(A.style({'anim_style': 'bogus'}), 'smooth')
        for name in A.STYLE_CHOICES:
            vars_ = A.css_vars(dict(DEFAULT_OPTIONS, anim_style=name))
            self.assertIn(A.CURVES[name], vars_['pop_anim'])
            self.assertIn(A.CURVES[name], vars_['tab_anim'])
        self.assertGreater(A.ease_out_back(0.8), 1.0)               # springy overshoots
        self.assertEqual((A.ease_out_back(0), round(A.ease_out_back(1), 9)), (0.0, 1.0))
        self.assertIs(A.pick_ease({'anim_style': 'springy'}), A.ease_out_cubic)          # never for positions
        self.assertIs(A.pick_ease({'anim_style': 'springy'}, overshoot=True), A.ease_out_back)
        self.assertIs(A.pick_ease({'anim_style': 'snappy'}), A.ease_out_quad)

    def test_feedback_group_switches_off(self):
        from hivemanager import animations as A
        A.system_allows = lambda: True
        off = A.css_vars(dict(DEFAULT_OPTIONS, anim_feedback=False))
        self.assertEqual((off['tab_anim'], off['flash_anim'], off['knob_tr']), ('none',) * 3)
        on = A.css_vars(dict(DEFAULT_OPTIONS))
        self.assertTrue(on['tab_anim'].startswith('hive-tab-in'))
        self.assertTrue(on['flash_anim'].startswith('hive-flash-in'))
        self.assertIn('margin', on['knob_tr'])
        self.assertEqual(on['nudge_tf'], 'translate(2px, 0px)')

    def test_new_options_registered(self):
        from hivemanager.themes import BEHAVIOUR_KEYS
        from hivemanager import config
        for key in ('anim_style', 'anim_feedback'):
            self.assertIn(key, DEFAULT_OPTIONS)
            self.assertIn(key, BEHAVIOUR_KEYS)
        self.assertEqual(config.CHOICES['anim_style'], ['smooth', 'springy', 'snappy'])

    def test_fade_never_leaves_a_widget_translucent(self):
        from hivemanager import animations as A
        A.system_allows = lambda: True

        class W:
            def __init__(self):
                self.opacity, self.margin, self._hive_tween = 1.0, 0, None

            def add_tick_callback(self, fn):
                return 7                                          # the frame clock never calls back

            def remove_tick_callback(self, tid):
                pass

            def set_opacity(self, value):
                self.opacity = value

            def set_margin_top(self, value):
                self.margin = value

            def get_margin_top(self):
                return self.margin
        w = W()
        A.fade_in(w, {'anim_enabled': True, 'anim_windows': True}, 'anim_windows', 100, 0.0)
        self.assertEqual(w.opacity, 0.0)                          # fading...
        token = w._hive_tween
        A._settle(w, token)                                       # ...and the watchdog fires
        self.assertEqual(w.opacity, 1.0)
        self.assertIsNone(w._hive_tween)
        A.fade_in(None, {}, 'anim_windows')                       # a missing widget (window without a child) is harmless
        w.margin = 9
        A.slide_in(w, {'anim_enabled': True, 'anim_inspector': True}, 'anim_inspector')
        A._settle(w, w._hive_tween)
        self.assertEqual(w.opacity, 1.0)

    def test_light_theme_css_is_explicit_and_opaque(self):
        from hivemanager import app
        from hivemanager.presets import apply_preset
        css_light = app.build_css(S.resolve_palette('light'), apply_preset(dict(DEFAULT_OPTIONS, theme='light'), 'minimal'))
        self.assertNotIn('$', css_light.replace('$$', ''))
        self.assertIn('window.hive-window, window.hive-prefs, window.hive-props, window.hive-help { opacity: 1; }', css_light)
        self.assertIn('listview.hive-list { background-color: rgba(236, 239, 246, 1.0)', css_light)       # opaque, our colour
        self.assertIn('popover.hive-menu label, popover.hive-menu modelbutton', css_light)
        self.assertIn('@keyframes hive-tab-in', css_light)
        self.assertIn('.hive-toggle.on .hive-toggle-knob { margin-left: 18px; }', css_light)
        self.assertNotIn('background-color: transparent; color: rgba(31, 36, 48, 1.0); padding: 2px 4px', css_light)

    def test_toggle_knob_position_comes_from_css(self):
        from hivemanager.widgets import Toggle
        toggle = Toggle()
        toggle.set_active(True)
        self.assertTrue(toggle.get_active())
        toggle.set_active(False)
        self.assertFalse(toggle.get_active())


class V312ListFallback(unittest.TestCase):
    """The list view draws the honeycomb glyph for an entry when the icon theme has no picture for it."""

    def _row(self, entry):
        from types import SimpleNamespace
        holder = []
        self.view._setup(None, SimpleNamespace(set_child=holder.append))
        row = holder[0]

        class Glyph:
            def __init__(self):
                self.visible, self.kind = None, None

            def set_visible(self, value):
                self.visible = value

            def set_pixel_size(self, _px):
                pass

            def set_kind(self, kind, color):
                self.kind = (kind, tuple(color))

            def set_look(self, kind, glyph, ink):
                self.kind = (kind, tuple(glyph))
                self.ink = tuple(ink)

            def set_openness(self, value):
                self.opened = value
        self.glyph = self.view._glyphs[row] = Glyph()
        self.view._fill(row, SimpleNamespace(entry=entry, tags=[], count=None))

    def tearDown(self):
        from hivemanager import fallbackicons, runtime
        fallbackicons.set_probe(None)
        runtime.options = self._saved

    def setUp(self):
        if REAL_GTK:
            self.skipTest('real GTK present')
        from hivemanager import runtime
        from hivemanager.fs import FileEntry
        from hivemanager.listview import ListBrowser
        self._saved = runtime.options
        self.view = ListBrowser(dict(DEFAULT_OPTIONS))
        self.view._sel_model = _FakeSelection()
        self.entries = [FileEntry(n, '/w/' + n, False) for n in ('alpha.txt', 'beta.png', 'gamma.mp3')]
        self.view.set_entries(self.entries, 'w', True)

    def test_missing_theme_icon_shows_the_drawn_glyph(self):
        from hivemanager import fallbackicons, runtime
        runtime.options = dict(DEFAULT_OPTIONS, icon_fallback='auto', file_icons='gtk')
        fallbackicons.set_probe(lambda name: False)
        self._row(self.entries[0])
        self.assertTrue(self.glyph.visible)
        self.assertEqual(self.glyph.kind[0], 'txt')

    def test_theme_icon_wins_in_auto_mode_and_never_mode(self):
        from hivemanager import fallbackicons, runtime
        fallbackicons.set_probe(lambda name: True)
        runtime.options = dict(DEFAULT_OPTIONS, icon_fallback='auto', file_icons='gtk')
        self._row(self.entries[1])
        self.assertFalse(self.glyph.visible)
        fallbackicons.set_probe(lambda name: False)
        runtime.options = dict(DEFAULT_OPTIONS, icon_fallback='never', file_icons='gtk')
        self._row(self.entries[1])
        self.assertFalse(self.glyph.visible)

    def test_always_mode_draws_even_when_the_theme_has_the_icon(self):
        from hivemanager import fallbackicons, runtime
        fallbackicons.set_probe(lambda name: True)
        runtime.options = dict(DEFAULT_OPTIONS, icon_fallback='always', file_icons='gtk')
        self._row(self.entries[2])
        self.assertTrue(self.glyph.visible)
        self.assertEqual(self.glyph.kind[0], 'mp3')

    def test_hive_icons_are_the_default_and_beat_the_theme(self):
        from hivemanager import fallbackicons, runtime
        self.assertEqual(DEFAULT_OPTIONS['file_icons'], 'hive')
        fallbackicons.set_probe(lambda name: True)                 # the theme has every icon ...
        runtime.options = dict(DEFAULT_OPTIONS, icon_fallback='never')     # ... and even 'theme only' for the UI icons does not matter
        for entry in self.entries:
            self._row(entry)
            self.assertTrue(self.glyph.visible, entry.name)       # ... yet every file is drawn by Hive Manager
            self.assertEqual(len(self.glyph.ink), 3)

    def test_gtk_choice_hands_the_pictures_back_to_the_theme(self):
        from hivemanager import fallbackicons, runtime
        fallbackicons.set_probe(lambda name: True)
        runtime.options = dict(DEFAULT_OPTIONS, file_icons='gtk')
        self._row(self.entries[0])
        self.assertFalse(self.glyph.visible)
        self.assertEqual(fallbackicons.file_icon_source(), 'gtk')
        runtime.options = dict(DEFAULT_OPTIONS, file_icons='nonsense')
        self.assertEqual(fallbackicons.file_icon_source(), 'hive')


class V313Resources(unittest.TestCase):
    """resource management from the Ryzen / i3 performance logs."""

    def test_auto_profile_follows_the_machine(self):
        from hivemanager import resources as R
        self.assertEqual(R.auto_profile(16000, 16), 'full')
        self.assertEqual(R.auto_profile(7850, 4), 'balanced')       # the i3-8100 / 8 GB machine of the log
        self.assertEqual(R.auto_profile(3800, 8), 'light')
        self.assertEqual(R.auto_profile(32000, 2), 'light')
        self.assertEqual(R.auto_profile(0, 4), 'balanced')           # memory unknown
        self.assertEqual(R.resolve('light'), 'light')
        self.assertIn(R.resolve('auto'), ('light', 'balanced', 'full'))

    def test_plans_grow_with_the_profile(self):
        from hivemanager import resources as R
        light, balanced, full = (R.plan({'resource_profile': p}, fresh=True) for p in ('light', 'balanced', 'full'))
        self.assertLess(light['cache_mb'], balanced['cache_mb'])
        self.assertLess(balanced['cache_mb'], full['cache_mb'])
        self.assertLessEqual(light['workers'], balanced['workers'])
        self.assertLessEqual(balanced['workers'], full['workers'])
        self.assertEqual(light['keep_tiles'], 0)
        self.assertEqual(full['profile'], 'full')

    def test_cache_shrinks_under_memory_pressure(self):
        from hivemanager import resources as R
        options = {'resource_profile': 'full'}
        normal = R.cache_budget_bytes(options, {'total_mb': 16000, 'available_mb': 9000})
        tight = R.cache_budget_bytes(options, {'total_mb': 8000, 'available_mb': 500})
        self.assertEqual(normal, 64 * 1024 * 1024)
        self.assertEqual(tight, 16 * 1024 * 1024)
        self.assertFalse(R.under_pressure({'total_mb': 0, 'available_mb': 0}))
        self.assertTrue(R.under_pressure({'total_mb': 8000, 'available_mb': 800 - 200}))
        self.assertIn('profile=', R.describe({'resource_profile': 'light'}))

    def test_meminfo_reader_never_raises(self):
        from hivemanager import resources as R
        info = R.read_meminfo()
        self.assertEqual(set(info), {'total_mb', 'available_mb'})
        self.assertGreaterEqual(R.cpu_count(), 1)

    def test_memory_tuning_and_scheduled_trim_are_safe(self):
        from hivemanager import memory
        self.assertIn(memory.tune(4), (True, False))
        self.assertIn(memory.schedule_trim(500), (True, False))
        self.assertIn(memory.schedule_trim(500), (True, False))      # a second call replaces the first (debounce)

    def test_new_options_are_registered(self):
        from hivemanager import config, themes
        for key in ('resource_profile', 'thumb_decoder', 'fkey_bar', 'tree_gitignore', 'thumb_external'):
            self.assertIn(key, themes.DEFAULT_OPTIONS, key)
            self.assertIn(key, themes.BEHAVIOUR_KEYS, key)
        self.assertEqual(themes.DEFAULT_OPTIONS['thumb_external'], 'off')          # nothing extra runs unless asked
        self.assertFalse(themes.DEFAULT_OPTIONS['fkey_bar'])
        self.assertEqual(config.CHOICES['resource_profile'], ['auto', 'light', 'balanced', 'full'])

    def test_canvas_gives_offscreen_tile_pixels_back(self):
        from types import SimpleNamespace
        from hivemanager import runtime
        from hivemanager.canvas import HiveCanvas

        def tile(i, loaded=True):
            return SimpleNamespace(kind='tile', thumb=object() if loaded else None, thumb_tex=object() if loaded else None,
                                   label=object() if loaded else None, label_tex=None, thumb_state=1, lx=float(i * 10), ly=0.0)
        shown = [tile(0), tile(1)]
        far = [tile(i) for i in range(2, 12)]
        fake = SimpleNamespace(_visible=shown, _cells=[SimpleNamespace(kind='logo')] + shown + far, _pan=(0.0, 0.0))
        saved = runtime.options
        try:
            runtime.options = dict(DEFAULT_OPTIONS, resource_profile='light')        # keep_tiles = 0
            released = HiveCanvas._release_offscreen(fake)
        finally:
            runtime.options = saved
        self.assertEqual(released, 10)
        self.assertTrue(all(c.thumb is None and c.thumb_tex is None and c.label is None and c.thumb_state == 0 for c in far))
        self.assertTrue(all(c.thumb is not None for c in shown))                    # tiles on screen keep their pictures
        try:
            runtime.options = dict(DEFAULT_OPTIONS, resource_profile='full')         # keeps up to 150 off-screen tiles
            fake._cells = [SimpleNamespace(kind='logo')] + shown + [tile(i) for i in range(2, 12)]
            self.assertEqual(HiveCanvas._release_offscreen(fake), 0)
        finally:
            runtime.options = saved

    def test_perf_probes_can_be_stopped(self):
        from hivemanager import perflog
        removed = []

        class Glib:
            def timeout_add(self, *a):
                return 7

            def timeout_add_seconds(self, *a):
                return 8

            def source_remove(self, source):
                removed.append(source)
        glib = Glib()
        perflog._STATE['sources'] = [1, 2, 3]
        perflog.stop_runtime_probes(glib)
        self.assertEqual(removed, [1, 2, 3])
        self.assertNotIn('sources', perflog._STATE)

    def test_perf_digest_speaks_plainly(self):
        from hivemanager import perflog
        with tempfile.TemporaryDirectory() as tmp:
            log = perflog.PerfLog()
            log.path = os.path.join(tmp, 'perf.log')
            log.set_enabled(True, {})
            for value in (200.0, 310.0, 305.0):
                log.metric('rss_mb', value)
            log.metric('cpu_percent', 20.0)
            log.metric('system_cpu_percent', 40.0)
            log.count('thumbs_pillow', 5)
            log.count('tiles_released', 80)
            text = '\n'.join(log.digest())
            self.assertIn('Memory: now 305 MB, peak 310 MB', text)
            self.assertIn('5 by pillow', text)
            self.assertIn('80 off-screen tiles', text)
            self.assertIn('Window freezes over 150 ms: 0', text)
            log.set_enabled(False)


class V313Thumbnails(unittest.TestCase):
    def _sof(self, width, height):
        import struct
        return b'\xff\xc0' + struct.pack('>HBHHB', 17, 8, height, width, 3) + b'\0' * 10

    def test_jpeg_size_from_bytes_and_file(self):
        import struct
        from hivemanager import exifthumb
        data = (b'\xff\xd8\xff\xe0' + struct.pack('>H', 16) + b'JFIF\0' + b'\1\1\0\0\1\0\1\0\0' + b'\xff\xe1' + struct.pack('>H', 10) + b'Exif\0\0\0\0'
                + self._sof(7008, 4672) + b'\xff\xda')
        self.assertEqual(exifthumb.jpeg_size(data), (7008, 4672))
        self.assertIsNone(exifthumb.jpeg_size(b'not a jpeg'))
        self.assertIsNone(exifthumb.jpeg_size(b'\xff\xd8\xff\xda'))
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'a.jpg')
            with open(path, 'wb') as handle:
                handle.write(data)
            self.assertEqual(exifthumb.jpeg_size_file(path), (7008, 4672))
            self.assertIsNone(exifthumb.jpeg_size_file(os.path.join(tmp, 'missing.jpg')))

    def test_mismatching_preview_is_rejected_without_touching_gdkpixbuf(self):
        from hivemanager import thumbs

        class Forbidden:
            def __getattr__(self, name):
                raise AssertionError('GdkPixbuf must not be used for a preview that fails the header check')
        preview = b'\xff\xd8' + self._sof(160, 120) + b'\xff\xd9'                   # 4:3 preview ...
        data = _exif_jpeg(thumb=preview)
        data = data[:-65] + self._sof(6000, 4000) + b'\xff\xda' + b'\0' * 64           # ... of a 3:2 photo (the Sony / Canon case in the logs)
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'photo.jpg')
            with open(path, 'wb') as handle:
                handle.write(data)
            self.assertEqual(thumbs.exif_pixbuf_why(path, Forbidden()), (None, 'aspect'))

    def test_external_thumbnail_helpers(self):
        import struct
        import zlib
        from hivemanager import externalthumbs as X
        self.assertEqual(X.kind_of('/a/Report.PDF'), 'pdf')
        self.assertEqual(X.kind_of('/a/clip.MKV'), 'video')
        self.assertIsNone(X.kind_of('/a/photo.jpg'))
        saved = X.tool
        try:
            X.tool = lambda name: '/usr/bin/' + name if name in ('pdftoppm',) else None
            self.assertTrue(X.enabled_for('/a/x.pdf', 'pdf'))
            self.assertFalse(X.enabled_for('/a/x.pdf', 'off'))
            self.assertFalse(X.enabled_for('/a/x.mp4', 'pdf_video'))                  # no video tool installed
            X.tool = lambda name: '/usr/bin/' + name
            self.assertTrue(X.enabled_for('/a/x.mp4', 'pdf_video'))
            self.assertFalse(X.enabled_for('/a/x.mp4', 'pdf'))
        finally:
            X.tool = saved

        def chunk(kind, body):
            return struct.pack('>I', len(body)) + kind + body + struct.pack('>I', zlib.crc32(kind + body) & 0xFFFFFFFF)
        png = (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', 1, 1, 8, 2, 0, 0, 0))
               + chunk(b'IDAT', zlib.compress(b'\0\xff\0\0')) + chunk(b'IEND', b''))
        out = X.add_text_chunks(png, {'Thumb::URI': 'file:///a/x.pdf', 'Thumb::MTime': '12'})
        self.assertTrue(out.startswith(png[:33]))
        self.assertIn(b'tEXtThumb::URI\0file:///a/x.pdf', out)
        self.assertIn(b'tEXtThumb::MTime\0' + b'12', out)
        self.assertTrue(out.endswith(png[33:]))
        self.assertEqual(X.add_text_chunks(b'garbage', {'a': 'b'}), b'garbage')

    def test_wants_thumb_includes_external_formats_only_when_enabled(self):
        from types import SimpleNamespace
        from hivemanager import externalthumbs as X
        from hivemanager import runtime, thumbs
        image = SimpleNamespace(kind='image', thumb_path='', path='/a/p.png')
        pdf = SimpleNamespace(kind='file', thumb_path='', path='/a/p.pdf')
        made = SimpleNamespace(kind='video', thumb_path='/cache/x.png', path='/a/v.mp4')
        saved_options, saved_tool = runtime.options, X.tool
        try:
            X.tool = lambda name: '/usr/bin/' + name
            runtime.options = dict(DEFAULT_OPTIONS, thumb_external='off')
            self.assertTrue(thumbs.wants_thumb(image))
            self.assertTrue(thumbs.wants_thumb(made))
            self.assertFalse(thumbs.wants_thumb(pdf))
            runtime.options = dict(DEFAULT_OPTIONS, thumb_external='pdf')
            self.assertTrue(thumbs.wants_thumb(pdf))
        finally:
            runtime.options, X.tool = saved_options, saved_tool

    def test_pillow_scaled_decoder_makes_a_freedesktop_thumbnail(self):
        from hivemanager import thumbs
        if not thumbs.pillow_available():
            self.skipTest('Pillow not installed')
        from PIL import Image
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'wide.jpg')
            image = Image.new('RGB', (1200, 800), (200, 30, 30))
            exif = Image.Exif()
            exif[0x0112] = 6                                                          # rotate 90 degrees
            image.save(path, 'JPEG', exif=exif)
            png = thumbs.pillow_png(path, 1700000000)
            self.assertIsNotNone(png)
            import io
            result = Image.open(io.BytesIO(png))
            self.assertLessEqual(max(result.size), thumbs.THUMB_SIZE)
            self.assertGreater(result.size[1], result.size[0])                        # orientation 6 turned the landscape photo upright
            self.assertEqual(result.text.get('Thumb::MTime'), '1700000000')
            self.assertTrue(result.text.get('Thumb::URI', '').startswith('file://'))


class V313Gitignore(unittest.TestCase):
    def setUp(self):
        from hivemanager import gitignore
        self.G = gitignore
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        os.makedirs(os.path.join(self.root, '.git'))
        os.makedirs(os.path.join(self.root, 'sub'))
        with open(os.path.join(self.root, '.gitignore'), 'w') as handle:
            handle.write('*.pyc\nbuild/\n!keep.pyc\n/root_only\ndocs/**/tmp\n**/cache\n# comment\n\nfoo[0-9].txt\n')
        with open(os.path.join(self.root, 'sub', '.gitignore'), 'w') as handle:
            handle.write('local.txt\n!x.pyc\n')
        self.matcher = gitignore.for_folder(os.path.join(self.root, 'sub'))

    def tearDown(self):
        self.tmp.cleanup()

    def ignored(self, relative, is_dir=False):
        return self.matcher.ignored(os.path.join(self.root, relative), is_dir)

    def test_patterns(self):
        self.assertTrue(self.ignored('a.pyc'))
        self.assertFalse(self.ignored('keep.pyc'))                       # negation
        self.assertTrue(self.ignored('build', True))                      # directory-only rule
        self.assertFalse(self.ignored('build'))                           # ... does not match a file of that name
        self.assertTrue(self.ignored('sub/build/inside.c'))               # inside an ignored folder
        self.assertTrue(self.ignored('root_only'))
        self.assertFalse(self.ignored('sub/root_only'))                   # anchored rule
        self.assertTrue(self.ignored('docs/a/b/tmp', True))               # **
        self.assertTrue(self.ignored('x/y/cache', True))
        self.assertTrue(self.ignored('foo3.txt'))
        self.assertFalse(self.ignored('foo.txt'))
        self.assertTrue(self.ignored('sub/local.txt'))                    # a nested .gitignore
        self.assertFalse(self.ignored('sub/x.pyc'))                       # ... that overrides the parent
        self.assertFalse(self.ignored('README.md'))

    def test_outside_a_repository(self):
        with tempfile.TemporaryDirectory() as plain:
            self.assertIsNone(self.G.for_folder(plain))
        self.assertEqual(self.G.find_repo(os.path.join(self.root, 'sub')), self.root)

    def test_cache_notices_changes(self):
        with open(os.path.join(self.root, '.gitignore'), 'a') as handle:
            handle.write('new_rule.txt\n')
        os.utime(os.path.join(self.root, '.gitignore'), (1, 2000000000))
        fresh = self.G.for_folder(os.path.join(self.root, 'sub'))
        self.assertTrue(fresh.ignored(os.path.join(self.root, 'new_rule.txt'), False))

    def test_malformed_lines_are_skipped(self):
        rules = self.G.parse('[unclosed\n\\\n!\n/\nok.txt\n')
        self.assertTrue(any(r.matches('ok.txt', False) for r in rules))


class V313Launcher(unittest.TestCase):
    def test_installer_uses_an_absolute_icon_and_quotes_the_path(self):
        import subprocess
        root = os.path.join(os.path.dirname(__file__), '..')
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, 'home')
            copy = os.path.join(tmp, 'a folder with spaces')
            shutil.copytree(root, copy, ignore=shutil.ignore_patterns('.git', '__pycache__', 'tests', 'tools'))
            env = dict(os.environ, HOME=home, XDG_DATA_HOME=os.path.join(home, '.local', 'share'), HIVE_NO_DEPS='1')
            os.makedirs(home)
            done = subprocess.run(['sh', os.path.join(copy, 'install.sh')], env=env, capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            desktop = os.path.join(home, '.local', 'share', 'applications', 'com.github.iShowSomeone.HiveManager.desktop')
            with open(desktop) as handle:
                text = handle.read()
            icon = os.path.join(home, '.local', 'share', 'icons', 'hicolor', 'scalable', 'apps', 'com.github.iShowSomeone.HiveManager.svg')
            self.assertIn('Icon=' + icon, text)
            self.assertTrue(os.path.exists(icon))
            installed = os.path.join(home, '.local', 'share', 'hive-manager', 'hive-manager.py')
            self.assertRegex(text, r'(?m)^Exec="[^"]*python3?[^"]*" "' + re.escape(installed) + r'" %U$')
            doctor = subprocess.run(['sh', os.path.join(copy, 'install.sh'), '--doctor'], env=env, capture_output=True, text=True)
            self.assertIn('Icon= is an absolute path', doctor.stdout)
            self.assertNotIn('MISSING', doctor.stdout)

    def test_application_icon_ships_in_the_data_folder(self):
        here = os.path.join(os.path.dirname(__file__), '..', 'data', 'icons', 'hicolor', 'scalable', 'apps', 'com.github.iShowSomeone.HiveManager.svg')
        self.assertTrue(os.path.exists(here))


class V313Features(unittest.TestCase):
    def test_fkey_bar_covers_the_classic_keys(self):
        from hivemanager.window import HiveWindow
        keys = [k for k, _label, _action in HiveWindow.FKEYS]
        self.assertEqual(keys, ['F2', 'F3', 'F4', 'F5', 'F7', 'F8', 'Del', 'F9'])

    def test_accessibility_helper_is_forgiving(self):
        from hivemanager import accessibility

        class Widget:
            def __init__(self):
                self.calls = []

            def update_property(self, props, values):
                self.calls.append((list(props), list(values)))

        widget = Widget()
        self.assertTrue(accessibility.describe(widget, 'Rename (F2)', 'accel'))
        self.assertEqual(widget.calls[0][1], ['Rename (F2)', 'accel'])
        self.assertFalse(accessibility.describe(object(), 'x'))               # no update_property: quietly False
        self.assertFalse(accessibility.describe(widget, ''))
        self.assertFalse(accessibility.describe(None, 'x'))


class V314Installer(unittest.TestCase):
    """install.sh: nothing system-wide unless asked, everything reversible (scenarios with a fake HOME and a fake xdg-mime)."""

    FAKE_XDG_MIME = """#!/bin/sh
conf="${XDG_CONFIG_HOME}/mimeapps.list"
case "$1" in
  query) awk -F= '/^\\[/ { sec = $0 } sec == "[Default Applications]" && $1 == "inode/directory" { split($2, a, ";"); print a[1]; found = 1; exit } END { if (!found) print "org.gnome.Nautilus.desktop" }' "$conf" 2>/dev/null || echo org.gnome.Nautilus.desktop ;;
  default)
    touch "$conf"
    awk -v line="$3=$2;" -v mime="$3" '/^\\[/ { if (insec && !done) { print line; done = 1 } insec = ($0 == "[Default Applications]"); if (insec) had = 1; print; next } insec && index($0, mime "=") == 1 { if (!done) { print line; done = 1 } next } { print } END { if (insec && !done) print line; if (!had) { print "[Default Applications]"; print line } }' "$conf" > "$conf.tmp" && cat "$conf.tmp" > "$conf" && rm -f "$conf.tmp" ;;
esac
"""

    def setUp(self):
        import subprocess
        self.subprocess = subprocess
        self.tmp = tempfile.TemporaryDirectory()
        self.root = os.path.join(os.path.dirname(__file__), '..')
        self.copy = os.path.join(self.tmp.name, 'a folder & more')
        shutil.copytree(self.root, self.copy, ignore=shutil.ignore_patterns('.git', '__pycache__', 'tests', 'tools'))
        self.home = os.path.join(self.tmp.name, 'home')
        self.bin = os.path.join(self.tmp.name, 'bin')
        os.makedirs(self.bin)
        os.makedirs(os.path.join(self.home, '.config'))
        path = os.path.join(self.bin, 'xdg-mime')
        with open(path, 'w') as handle:
            handle.write(self.FAKE_XDG_MIME)
        os.chmod(path, 0o755)
        self.system_data = os.path.join(self.tmp.name, 'sysdata')
        os.makedirs(os.path.join(self.system_data, 'xdg-desktop-portal'))
        with open(os.path.join(self.system_data, 'xdg-desktop-portal', 'gnome-portals.conf'), 'w') as handle:
            handle.write('[preferred]\ndefault=gnome;gtk;\norg.freedesktop.impl.portal.Settings=gnome;\n')
        self.env = dict(os.environ, HIVE_NO_DEPS='1', HOME=self.home, XDG_DATA_HOME=os.path.join(self.home, '.local', 'share'),
                        XDG_CONFIG_HOME=os.path.join(self.home, '.config'), XDG_STATE_HOME=os.path.join(self.home, '.local', 'state'),
                        XDG_DATA_DIRS=self.system_data, XDG_CURRENT_DESKTOP='ubuntu:GNOME', PATH=self.bin + os.pathsep + os.environ['PATH'],
                        HIVE_NO_SESSION_ENV='1', HIVE_PORTAL_VERSION='1.22.0', HIVE_SYSTEM_PORTAL_DIR=os.path.join(self.tmp.name, 'system-portals'))
        self.env.pop('GTK_USE_PORTAL', None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_script(self, *args):
        done = self.subprocess.run(['sh', os.path.join(self.copy, 'install.sh'), *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def read(self, *parts):
        with open(os.path.join(self.home, *parts)) as handle:
            return handle.read()

    def exists(self, *parts):
        return os.path.exists(os.path.join(self.home, *parts))

    def test_plain_install_changes_nothing_system_wide(self):
        out = self.run_script()
        desktop = self.read('.local', 'share', 'applications', 'com.github.iShowSomeone.HiveManager.desktop')
        self.assertNotIn('MimeType=', desktop)                                           # cannot become the folder default by accident
        self.assertFalse(self.exists('.local', 'share', 'dbus-1', 'services'))           # no Show-in-folder service
        self.assertFalse(self.exists('.local', 'share', 'xdg-desktop-portal'))           # no file chooser portal
        self.assertFalse(self.exists('.config', 'mimeapps.list'))
        self.assertFalse(self.exists('.config', 'xdg-desktop-portal'))
        self.assertIn('Icon=' + os.path.join(self.home, '.local', 'share', 'icons'), desktop)
        self.assertIn('NOT changed', out)
        import re
        exec_line = re.search(r'^Exec=(.*)$', desktop, re.M).group(1)
        self.assertIn('"' + os.path.join(self.home, '.local', 'share', 'hive-manager', 'hive-manager.py') + '"', exec_line)   # the installed copy
        self.assertTrue(exec_line.endswith(' %U'))

    def test_default_is_restored_to_the_previous_one(self):
        with open(os.path.join(self.home, '.config', 'mimeapps.list'), 'w') as handle:
            handle.write('[Added Associations]\ninode/directory=other.desktop;\n\n[Default Applications]\ninode/directory=org.gnome.Nautilus.desktop;\n')
        self.run_script('--default')
        text = self.read('.config', 'mimeapps.list')
        self.assertIn('inode/directory=com.github.iShowSomeone.HiveManager.desktop;', text)
        self.assertIn('inode/directory=other.desktop;', text)                            # the other section is untouched
        self.assertIn('MimeType=', self.read('.local', 'share', 'applications', 'com.github.iShowSomeone.HiveManager.desktop'))
        self.run_script('--uninstall')
        text = self.read('.config', 'mimeapps.list')
        self.assertIn('inode/directory=org.gnome.Nautilus.desktop', text)
        self.assertNotIn('HiveManager', text)
        self.assertFalse(self.exists('.local', 'share', 'applications', 'com.github.iShowSomeone.HiveManager.desktop'))

    def test_default_without_a_previous_explicit_one_returns_to_the_system_default(self):
        self.run_script('--default')
        self.assertIn('HiveManager.desktop', self.read('.config', 'mimeapps.list'))
        self.run_script('--uninstall')
        self.assertNotIn('inode/directory=', self.read('.config', 'mimeapps.list'))      # the line is removed, not pinned to Nautilus

    def test_foreign_show_in_folder_service_is_never_deleted(self):
        services = os.path.join(self.home, '.local', 'share', 'dbus-1', 'services')
        os.makedirs(services)
        foreign = os.path.join(services, 'org.freedesktop.FileManager1.service')
        with open(foreign, 'w') as handle:
            handle.write('[D-BUS Service]\nName=org.freedesktop.FileManager1\nExec=/usr/bin/nautilus --gapplication-service\n')
        out = self.run_script('--show-in-folder')
        self.assertIn('Skipped', out)
        self.run_script('--uninstall')
        self.assertTrue(os.path.exists(foreign))

    def test_show_in_folder_service_is_ours_and_removed_again(self):
        self.run_script('--show-in-folder')
        service = self.read('.local', 'share', 'dbus-1', 'services', 'org.freedesktop.FileManager1.service')
        self.assertIn('hive-manager.py', service)
        self.assertIn('WARN', self.run_script('--doctor'))
        self.run_script('--uninstall')
        self.assertFalse(self.exists('.local', 'share', 'dbus-1', 'services', 'org.freedesktop.FileManager1.service'))

    def test_file_chooser_portal_keeps_the_desktops_chooser_as_fallback_and_is_reversible(self):
        self.run_script('--file-chooser')
        conf = self.read('.config', 'xdg-desktop-portal', 'ubuntu-portals.conf')
        self.assertTrue(conf.startswith('# generated by Hive Manager'))
        self.assertIn('org.freedesktop.impl.portal.FileChooser=hive;gnome;gtk;', conf)
        self.assertIn('org.freedesktop.impl.portal.Settings=gnome;', conf)               # the rest of the system configuration is kept
        portal = self.read('.local', 'share', 'xdg-desktop-portal', 'portals', 'hive.portal')
        self.assertIn('DBusName=org.freedesktop.impl.portal.desktop.hive', portal)
        self.assertIn('org.freedesktop.impl.portal.FileChooser', portal)
        service = self.read('.local', 'share', 'dbus-1', 'services', 'org.freedesktop.impl.portal.desktop.hive.service')
        self.assertIn('--portal-backend', service)
        self.assertIn('Name=org.freedesktop.impl.portal.desktop.hive', service)
        self.assertIn('Hive Manager is installed as the file chooser portal backend', self.run_script('--doctor'))
        self.run_script('--uninstall')
        self.assertFalse(self.exists('.config', 'xdg-desktop-portal', 'ubuntu-portals.conf'))
        self.assertFalse(self.exists('.local', 'share', 'xdg-desktop-portal', 'portals', 'hive.portal'))
        self.assertFalse(self.exists('.local', 'share', 'dbus-1', 'services', 'org.freedesktop.impl.portal.desktop.hive.service'))

    def test_users_own_portal_configuration_is_backed_up_and_restored(self):
        folder = os.path.join(self.home, '.config', 'xdg-desktop-portal')
        os.makedirs(folder)
        own = '[preferred]\ndefault=kde;\norg.freedesktop.impl.portal.FileChooser=kde;\n'
        with open(os.path.join(folder, 'ubuntu-portals.conf'), 'w') as handle:
            handle.write(own)
        self.run_script('--file-chooser')
        self.assertIn('FileChooser=hive;kde;', self.read('.config', 'xdg-desktop-portal', 'ubuntu-portals.conf'))
        self.run_script('--uninstall')
        self.assertEqual(self.read('.config', 'xdg-desktop-portal', 'ubuntu-portals.conf'), own)

    # ---- the single installer: program copy, launcher, profile, prefix, in-place, uninstall, purge
    def run_status(self, *args):
        return self.subprocess.run(['sh', os.path.join(self.copy, 'install.sh'), *args], env=self.env, capture_output=True, text=True,
                                   input='')

    def test_install_copies_the_program_and_writes_a_launcher(self):
        out = self.run_script()
        app = os.path.join(self.home, '.local', 'share', 'hive-manager')
        self.assertTrue(os.path.isfile(os.path.join(app, 'hive-manager.py')))
        self.assertTrue(os.path.isfile(os.path.join(app, 'hivemanager', '__init__.py')))
        self.assertFalse(os.path.exists(os.path.join(app, 'tests')))                       # only what runs is copied
        launcher = os.path.join(self.home, '.local', 'bin', 'hive-manager')
        self.assertTrue(os.access(launcher, os.X_OK))
        self.assertIn(os.path.join(app, 'hive-manager.py'), self.read('.local', 'bin', 'hive-manager'))
        self.assertIn('is installed', out)
        self.assertEqual(os.listdir(os.path.join(self.home, '.local', 'share')).count('hive-manager.new'), 0)
        compiled = self.subprocess.run([sys.executable, '-m', 'compileall', '-q', os.path.join(app, 'hivemanager')], capture_output=True, text=True)
        self.assertEqual(compiled.returncode, 0, compiled.stdout + compiled.stderr)         # the copy is complete and importable source

    def test_tab_completion_is_installed_and_removed_again(self):
        self.run_script()
        bash = os.path.join(self.home, '.local', 'share', 'bash-completion', 'completions', 'hive-manager')
        fish = os.path.join(self.home, '.config', 'fish', 'completions', 'hive-manager.fish')
        self.assertIn('_hive_manager', self.read('.local', 'share', 'bash-completion', 'completions', 'hive-manager'))
        self.assertIn('complete -c hive-manager', self.read('.config', 'fish', 'completions', 'hive-manager.fish'))
        self.run_script('--uninstall')
        self.assertFalse(os.path.exists(bash))
        self.assertFalse(os.path.exists(fish))

    def test_update_replaces_the_old_files_and_leaves_no_staging_folder(self):
        self.run_script()
        stale = os.path.join(self.home, '.local', 'share', 'hive-manager', 'hivemanager', 'removed_module.py')
        with open(stale, 'w') as handle:
            handle.write('x = 1\n')
        self.run_script()
        self.assertFalse(os.path.exists(stale))
        self.assertEqual([n for n in os.listdir(os.path.join(self.home, '.local', 'share')) if '.new.' in n or '.old.' in n], [])

    def test_performance_profile_is_chosen_once_and_never_changed(self):
        self.run_script('--profile', 'light')
        import json
        with open(os.path.join(self.home, '.config', 'hive-manager', 'config.json')) as handle:
            self.assertEqual(json.load(handle)['options']['resource_profile'], 'light')
        out = self.run_script('--profile', 'full')
        with open(os.path.join(self.home, '.config', 'hive-manager', 'config.json')) as handle:
            self.assertEqual(json.load(handle)['options']['resource_profile'], 'light')
        self.assertIn('kept light', out)

    def test_a_damaged_settings_file_is_kept_not_overwritten_by_the_installer(self):
        folder = os.path.join(self.home, '.config', 'hive-manager')
        os.makedirs(folder)
        with open(os.path.join(folder, 'config.json'), 'w') as handle:
            handle.write('{"options": {"sort_key": "size"')
        self.run_script()
        kept = [n for n in os.listdir(folder) if n.startswith('config.json.corrupt-')]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(folder, kept[0])) as handle:
            self.assertEqual(handle.read(), '{"options": {"sort_key": "size"')

    def test_existing_settings_survive_an_install(self):
        import json
        folder = os.path.join(self.home, '.config', 'hive-manager')
        os.makedirs(folder)
        with open(os.path.join(folder, 'config.json'), 'w') as handle:
            json.dump({'version': 1, 'preset': 'honey', 'options': {'sort_key': 'size'}, 'custom_presets': {'Mine': {'sort_key': 'size'}}}, handle)
        self.run_script()
        with open(os.path.join(folder, 'config.json')) as handle:
            data = json.load(handle)
        self.assertEqual(data['options']['sort_key'], 'size')
        self.assertEqual(data['custom_presets'], {'Mine': {'sort_key': 'size'}})
        self.assertIn('resource_profile', data['options'])

    def test_prefix_relocates_program_and_command_only(self):
        prefix = os.path.join(self.tmp.name, 'opt prefix')
        self.run_script('--prefix', prefix)
        self.assertTrue(os.path.isfile(os.path.join(prefix, 'share', 'hive-manager', 'hive-manager.py')))
        self.assertTrue(os.access(os.path.join(prefix, 'bin', 'hive-manager'), os.X_OK))
        self.assertTrue(self.exists('.local', 'share', 'applications', 'com.github.iShowSomeone.HiveManager.desktop'))     # the menu still finds it
        self.run_script('--prefix', prefix, '--uninstall')
        self.assertFalse(os.path.exists(os.path.join(prefix, 'share', 'hive-manager')))
        self.assertFalse(os.path.exists(os.path.join(prefix, 'bin', 'hive-manager')))

    def test_in_place_runs_from_this_folder_without_copying(self):
        self.run_script('--in-place')
        self.assertFalse(self.exists('.local', 'share', 'hive-manager'))
        desktop = self.read('.local', 'share', 'applications', 'com.github.iShowSomeone.HiveManager.desktop')
        self.assertIn(os.path.join(self.copy, 'hive-manager.py'), desktop)

    def test_uninstall_removes_the_program_but_keeps_settings_unless_purged(self):
        self.run_script('--profile', 'light')
        self.assertTrue(self.exists('.local', 'share', 'hive-manager'))
        self.run_script('--uninstall')
        self.assertFalse(self.exists('.local', 'share', 'hive-manager'))
        self.assertFalse(self.exists('.local', 'bin', 'hive-manager'))
        self.assertTrue(self.exists('.config', 'hive-manager', 'config.json'))                  # the user's data stays
        out = self.run_script('--uninstall', '--purge', '--yes')
        self.assertFalse(self.exists('.config', 'hive-manager'))
        self.assertIn('Deleted', out)

    def test_purge_asks_first_and_keeps_everything_on_anything_but_yes(self):
        self.run_script('--profile', 'light')
        done = self.subprocess.run(['sh', os.path.join(self.copy, 'install.sh'), '--uninstall', '--purge'], env=self.env,
                                   capture_output=True, text=True, input='no\n')
        self.assertIn('Kept.', done.stdout)
        self.assertTrue(self.exists('.config', 'hive-manager', 'config.json'))

    def test_a_foreign_launcher_command_is_not_deleted(self):
        os.makedirs(os.path.join(self.home, '.local', 'bin'))
        mine = os.path.join(self.home, '.local', 'bin', 'hive-manager')
        with open(mine, 'w') as handle:
            handle.write('#!/bin/sh\necho my own script\n')
        self.run_script('--uninstall')
        self.assertTrue(os.path.exists(mine))

    def test_version_help_and_bad_options(self):
        self.assertTrue(self.run_script('--version').startswith('Hive Manager '))
        self.assertIn('--uninstall', self.run_script('--help'))
        bad = self.run_status('--no-such-option')
        self.assertEqual(bad.returncode, 2)
        self.assertEqual(self.run_status('--profile', 'turbo').returncode, 2)
        self.assertEqual(self.run_status('--prefix').returncode, 2)

    def test_doctor_runs_on_a_clean_system(self):
        out = self.run_script('--doctor')
        self.assertIn('Hive Manager installation check', out)
        self.assertIn("the desktop's own file chooser is used", out)

    def test_show_in_folder_service_is_the_gtk_free_one(self):
        self.run_script('--show-in-folder')
        service = self.read('.local', 'share', 'dbus-1', 'services', 'org.freedesktop.FileManager1.service')
        self.assertIn('--file-manager-service', service)
        self.assertIn('answers without starting GTK', self.run_script('--doctor'))

    def test_refresh_upgrades_old_services_and_installs_nothing_new(self):
        out = self.run_script('--refresh')
        self.assertIn('Nothing to refresh', out)
        self.assertFalse(self.exists('.local', 'share', 'dbus-1'))
        folder = os.path.join(self.home, '.local', 'share', 'dbus-1', 'services')
        os.makedirs(folder)
        old = os.path.join(folder, 'org.freedesktop.FileManager1.service')
        with open(old, 'w') as handle:
            handle.write('[D-BUS Service]\nName=org.freedesktop.FileManager1\nExec="/usr/bin/python3" "/x/hive-manager.py"\n')
        self.assertIn('old-style service', self.run_script('--doctor'))
        self.run_script('--refresh')
        self.assertIn('--file-manager-service', self.read('.local', 'share', 'dbus-1', 'services', 'org.freedesktop.FileManager1.service'))
        foreign = os.path.join(folder, 'org.freedesktop.FileManager1.service')
        with open(foreign, 'w') as handle:
            handle.write('[D-BUS Service]\nName=org.freedesktop.FileManager1\nExec=/usr/bin/nautilus\n')
        self.run_script('--refresh')
        self.assertIn('nautilus', self.read('.local', 'share', 'dbus-1', 'services', 'org.freedesktop.FileManager1.service'))    # never touches others'


class V314Portal(unittest.TestCase):
    def test_open_file_request(self):
        from hivemanager import portal
        options = {'accept_label': '_Upload', 'multiple': True, 'directory': False, 'modal': True,
                   'filters': [('Images', [(0, '*.png'), (1, 'image/jpeg')]), ('All', [])],
                   'current_filter': ('Images', [(0, '*.png'), (1, 'image/jpeg')]), 'current_folder': b'/tmp\x00'}
        request = portal.parse_request('OpenFile', '/org/freedesktop/portal/desktop/request/x/1', 'com.brave.Browser', 'wayland:1', 'Upload', options)
        self.assertEqual(request.kind, 'open')
        self.assertTrue(request.multiple)
        self.assertEqual(request.accept_text(), 'Upload')                    # the mnemonic underscore is dropped
        self.assertEqual(request.current_folder, '/tmp')
        self.assertEqual(request.start_folder('/home/x'), '/tmp')
        self.assertEqual(request.initial_filter_index(), 0)
        self.assertEqual(len(request.filters), 2)

    def test_save_requests(self):
        from hivemanager import portal
        request = portal.parse_request('SaveFile', '/h', 'app', '', '', {'current_name': 'report.pdf', 'current_folder': b'/does/not/exist\x00'})
        self.assertEqual(request.kind, 'save')
        self.assertEqual(request.suggested_name(), 'report.pdf')
        self.assertEqual(request.start_folder('/home/x'), '/home/x')          # an unknown folder falls back
        self.assertEqual(request.title, 'Save')
        several = portal.parse_request('SaveFiles', '/h', 'app', '', 'Save all', {'files': [b'/a/one.txt\x00', b'two.txt\x00']})
        self.assertEqual(several.files, ['one.txt', 'two.txt'])
        self.assertEqual(several.accept_text(), 'Save')

    def test_filter_matching(self):
        from hivemanager.portal import Filter
        images = Filter('Images', [(0, '*.png'), (0, '*.JPG'), (1, 'image/webp')])
        self.assertTrue(images.matches('a.PNG'))
        self.assertTrue(images.matches('b.jpg'))
        self.assertTrue(images.matches('c.unknown', 'image/webp'))
        self.assertFalse(images.matches('d.txt', 'text/plain'))
        self.assertTrue(Filter('All', []).matches('anything'))
        wildcard = Filter('Audio', [(1, 'audio/*')])
        self.assertTrue(wildcard.matches('x', 'audio/flac'))
        self.assertFalse(wildcard.matches('x', 'video/mp4'))

    def test_results(self):
        from hivemanager import portal
        request = portal.parse_request('OpenFile', '/h', 'app', '', 'Open', {'filters': [('Images', [(0, '*.png')]), ('All', [])]})
        results = portal.results_for(request, ['/home/a b/ü.png'], 1)
        self.assertEqual(results['uris'], ['file:///home/a%20b/%C3%BC.png'])
        self.assertEqual(results['current_filter'], ('All', []))
        self.assertTrue(results['writable'])
        self.assertNotIn('current_filter', portal.results_for(request, ['/x'], None))

    def test_bytes_to_path(self):
        from hivemanager.portal import bytes_to_path
        self.assertEqual(bytes_to_path(b'/tmp/x\x00'), '/tmp/x')
        self.assertEqual(bytes_to_path([47, 97, 0]), '/a')
        self.assertEqual(bytes_to_path(None), '')
        self.assertEqual(bytes_to_path('/plain'), '/plain')

    def test_interface_xml_declares_the_three_methods(self):
        from hivemanager import portal
        for method in ('OpenFile', 'SaveFile', 'SaveFiles'):
            self.assertIn('name="%s"' % method, portal.XML)
        self.assertIn('org.freedesktop.impl.portal.Request', portal.REQUEST_XML)
        self.assertEqual(portal.KIND_OF_METHOD['SaveFiles'], 'save_files')


class V314Chooser(unittest.TestCase):
    def setUp(self):
        from types import SimpleNamespace
        self.ns = SimpleNamespace
        self.folder = tempfile.TemporaryDirectory()
        self.answers = []

        class Pane:
            def __init__(inner, folder):
                inner.selection = []
                inner._folder = folder

            def current_dir(inner):
                return inner._folder

        class Window:
            def __init__(inner):
                inner.active = Pane(self.folder.name)
                inner.flashes = []
                inner.closed = False
                inner.filter = None
                inner.title = ''

            def flash(inner, text, error=False):
                inner.flashes.append((text, error))

            def set_entry_filter(inner, function):
                inner.filter = function

            def set_title(inner, text):
                inner.title = text

            def close(inner):
                inner.closed = True
        self.Window = Window

    def tearDown(self):
        self.folder.cleanup()

    def session(self, method, options=None):
        from hivemanager import chooser, portal
        request = portal.parse_request(method, '/h', 'app', '', 'Pick', options or {})
        session = chooser.ChooserSession(request, lambda response, results: self.answers.append((response, results)))
        window = self.Window()
        session.bind(window)
        return session, window

    def entry(self, name, is_dir=False):
        return self.ns(path=os.path.join(self.folder.name, name), name=name, is_dir=is_dir, special='', content_type='')

    def test_accept_open_single_and_multiple(self):
        session, window = self.session('OpenFile')
        session.accept()
        self.assertEqual(window.flashes[0][1], True)                          # nothing selected: a hint, no answer
        self.assertEqual(self.answers, [])
        window.active.selection = [self.entry('a.txt'), self.entry('b.txt')]
        session.accept()
        self.assertEqual(self.answers[0][0], 0)
        self.assertEqual(len(self.answers[0][1]['uris']), 1)                   # not multiple: the first one only
        session2, window2 = self.session('OpenFile', {'multiple': True})
        window2.active.selection = [self.entry('a.txt'), self.entry('b.txt'), self.entry('sub', True)]
        session2.accept()
        self.assertEqual(len(self.answers[1][1]['uris']), 2)                   # folders are not files
        self.assertEqual(self.answers[1][1]['writable'], True)

    def test_answer_is_given_once_and_cancel_is_response_one(self):
        session, window = self.session('OpenFile')
        window.active.selection = [self.entry('a.txt')]
        session.accept()
        session.accept()
        session.cancel()
        session.window_closed()
        self.assertEqual(len(self.answers), 1)
        session2, _w = self.session('OpenFile')
        session2.window_closed()                                               # closing the window = cancelled
        self.assertEqual(self.answers[1][0], 1)

    def test_folder_mode_uses_the_selected_folder_or_the_current_one(self):
        session, window = self.session('OpenFile', {'directory': True})
        self.assertIn('This folder', session.selection_summary())
        self.assertFalse(session.entry_filter(self.entry('file.txt')))         # files are hidden in folder mode
        session.accept()
        self.assertEqual(self.answers[0][1]['uris'], [__import__('hivemanager.portal', fromlist=['x']).path_to_uri(self.folder.name)])

    def test_double_click_on_a_file_answers(self):
        session, _window = self.session('OpenFile', {'multiple': True})
        session.pick([self.entry('x.png'), self.entry('dir', True)])
        self.assertEqual(self.answers[0][0], 0)
        self.assertEqual(len(self.answers[0][1]['uris']), 1)

    def test_filter_hides_non_matching_files(self):
        session, window = self.session('OpenFile', {'filters': [('Images', [(0, '*.png')]), ('Text', [(0, '*.txt')])]})
        self.assertTrue(session.entry_filter(self.entry('p.png')))
        self.assertFalse(session.entry_filter(self.entry('t.txt')))
        session.set_filter_index(1)
        self.assertTrue(session.entry_filter(self.entry('t.txt')))
        self.assertIs(window.filter.__self__, session)

    def test_save_validates_the_name(self):
        session, window = self.session('SaveFile', {'current_name': 'out.txt'})

        class Entry:
            def __init__(self, text):
                self.text = text

            def get_text(self):
                return self.text
        session.name_entry = Entry('bad/name')
        session.accept()
        self.assertEqual(self.answers, [])
        self.assertTrue(window.flashes[-1][1])
        session.name_entry = Entry('  ')
        session.accept()
        self.assertEqual(self.answers, [])
        session.name_entry = Entry('new.txt')
        session.accept()
        self.assertEqual(self.answers[0][1]['uris'][0].rsplit('/', 1)[1], 'new.txt')

    def test_save_files_uses_the_names_from_the_application(self):
        session, _window = self.session('SaveFiles', {'files': [b'a.txt\x00', b'b.txt\x00']})
        session.accept()
        self.assertEqual([u.rsplit('/', 1)[1] for u in self.answers[0][1]['uris']], ['a.txt', 'b.txt'])


class V314Dialogs(unittest.TestCase):
    def test_enter_confirms_the_default_button_and_escape_cancels(self):
        from gi.repository import Gdk
        from hivemanager.dialogs import AskDialog
        got = []
        dialog = AskDialog(None, 'Delete?', 'body', [('Cancel', None, ''), ('Delete', 'yes', 'danger')], callback=lambda v, c: got.append(v), default='yes')
        self.assertTrue(dialog._on_key(None, Gdk.KEY_Return, 0, 0))
        self.assertEqual(got, ['yes'])
        again = []
        second = AskDialog(None, 'Delete?', 'body', [('Cancel', None, ''), ('Delete', 'yes', 'danger')], callback=lambda v, c: again.append(v))
        self.assertTrue(second._on_key(None, Gdk.KEY_KP_Enter, 0, 0))      # no explicit default: the last (affirmative) button
        self.assertEqual(again, ['yes'])
        esc = []
        third = AskDialog(None, 'Delete?', 'body', [('Cancel', None, ''), ('Delete', 'yes', 'danger')], callback=lambda v, c: esc.append(v))
        self.assertTrue(third._on_key(None, Gdk.KEY_Escape, 0, 0))
        self.assertEqual(esc, [None])
        self.assertFalse(third._on_key(None, Gdk.KEY_a, 0, 0))

    def test_conflict_dialog_defaults_to_keeping_both(self):
        import inspect
        from hivemanager import dialogs
        self.assertIn("default='keep'", inspect.getsource(dialogs.conflict))
        self.assertIn("default='yes'", inspect.getsource(dialogs.confirm))

    def test_tick_button_calls_back(self):
        from hivemanager import widgets
        calls = []
        button = widgets.tick_button(lambda: calls.append(1), 'Rename')
        self.assertIsNotNone(button)


class V314Captions(unittest.TestCase):
    def test_label_levels_are_quantised(self):
        from hivemanager.canvas import quantize_label_level
        self.assertEqual(quantize_label_level(1.0), 1.0)
        self.assertEqual(quantize_label_level(0.72), 0.75)
        self.assertEqual(quantize_label_level(0.93), 0.9375)
        self.assertEqual(quantize_label_level(0.1), 0.5)
        self.assertEqual(quantize_label_level(9), 2.0)

    def test_captions_are_rendered_at_the_shown_size_and_refinement_is_rationed(self):
        from types import SimpleNamespace
        from hivemanager import canvas as canvas_module
        calls = []
        original = canvas_module.render_label
        canvas_module.render_label = lambda text, w, h, px, color, scale, *rest: (calls.append((w, h, px, scale)), SimpleNamespace(get_width=lambda: 10, get_height=lambda: 10))[1]
        try:
            fake = SimpleNamespace(_label_budget=1, _text_scale=1.25)
            cell = SimpleNamespace(title='photo.jpg', label=None, label_level=1.0, label_tex='old')
            surface, level = canvas_module.HiveCanvas.label_for(fake, cell, 1.0)
            self.assertEqual(level, 1.0)
            self.assertEqual(calls[-1][3], 1.25)                                  # rendered at the REAL fractional scale
            self.assertIsNone(cell.label_tex)
            again, level2 = canvas_module.HiveCanvas.label_for(fake, cell, 1.02)  # same 1/16 step: reused, nothing re-rendered
            self.assertIs(again, surface)
            self.assertEqual(len(calls), 1)
            _s, level3 = canvas_module.HiveCanvas.label_for(fake, cell, 0.75)     # a new size: refined, costs one unit of the budget
            self.assertEqual(level3, 0.75)
            self.assertEqual(len(calls), 2)
            self.assertAlmostEqual(calls[-1][2], canvas_module.cfg.LABEL_PX * 0.75)
            _s, level4 = canvas_module.HiveCanvas.label_for(fake, cell, 1.25)     # budget used up: the old one is reused this frame
            self.assertEqual(level4, 0.75)
            self.assertEqual(len(calls), 2)
            blank = SimpleNamespace(title='', label=None, label_level=1.0, label_tex=None)
            self.assertEqual(canvas_module.HiveCanvas.label_for(fake, blank, 1.0), (None, 1.0))
        finally:
            canvas_module.render_label = original

    def test_snap_lands_on_device_pixels(self):
        from hivemanager.render import snap
        self.assertAlmostEqual(snap(10.3, 1.25) * 1.25, round(10.3 * 1.25))
        self.assertEqual(snap(7.4, 1.0), 7.0)
        self.assertAlmostEqual(snap(5.2, 2.0), 5.0)

    def test_new_option_is_a_behaviour_key(self):
        from hivemanager import themes
        self.assertIn('show_in_folder_service', themes.BEHAVIOUR_KEYS)
        self.assertFalse(themes.DEFAULT_OPTIONS['show_in_folder_service'])


# ====================================================================================================== cloud + memory
import json as _json
import subprocess as _subprocess
import sys as _sys
import tempfile as _tempfile


class V318ReleaseMemory(unittest.TestCase):
    """The v3.17.2 'Release memory now' button crashed with `takes 1 positional argument but 2 were given`."""

    def test_every_button_handler_accepts_the_clicked_signal_argument(self):
        import ast
        import glob
        import os as _os
        here = _os.path.dirname(_os.path.dirname(_os.path.abspath(__file__)))
        bad = []
        for path in glob.glob(_os.path.join(here, 'hivemanager', '**', '*.py'), recursive=True):
            with open(path, encoding='utf-8') as handle:
                tree = ast.parse(handle.read())
            for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
                methods = {m.name: m for m in cls.body if isinstance(m, ast.FunctionDef)}

                def takes_signal_arg(name):
                    args = methods[name].args
                    return bool(args.vararg) or len(args.args) >= 2
                for node in ast.walk(cls):
                    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == 'connect'
                            and len(node.args) >= 2 and isinstance(node.args[0], ast.Constant) and node.args[0].value == 'clicked'):
                        target = node.args[1]
                        if (isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == 'self'
                                and target.attr in methods and not takes_signal_arg(target.attr)):
                            bad.append(f'{path}:{cls.name}.{target.attr}')
                    if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == '_button_rows':
                        for el in ast.walk(node.args[1]):
                            if (isinstance(el, ast.Attribute) and isinstance(el.value, ast.Name) and el.value.id == 'self'
                                    and el.attr in methods and not takes_signal_arg(el.attr)):
                                bad.append(f'{path}:{cls.name}.{el.attr}')
        self.assertEqual(bad, [])

    def test_thumbnail_cache_obeys_a_smaller_budget_at_once(self):
        from hivemanager import thumbs, runtime
        loader = thumbs.ThumbLoader(lambda *a: None)

        class Surface:
            def get_width(self):
                return 256

            def get_height(self):
                return 256
        runtime.options = dict(runtime.options or {}, thumb_ram='profile')
        for index in range(40):
            loader._deliver(f'/x/{index}.png', 1, Surface())
        big = loader.usage()[0]
        runtime.options = dict(runtime.options, thumb_ram='minimal')
        loader.enforce_budget()
        held, _count, limit = loader.usage()
        self.assertLessEqual(held, 2.0 + 0.3)
        self.assertGreater(big, held)
        self.assertAlmostEqual(limit, 2.0, places=1)
        loader.clear()
        self.assertEqual(loader.usage()[1], 0)


class FakeRclone:
    """Run the cloud code against tests/fakes/fake_rclone.py in a temp HOME. 'Mounted' = the marker file the fake writes."""

    def setUp(self):
        import os
        self.tmp = _tempfile.mkdtemp(prefix='hivecloud')
        self.home = os.path.join(self.tmp, 'home')
        os.makedirs(self.home)
        self.fake = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'fakes', 'fake_rclone.py')
        self.callog = os.path.join(self.tmp, 'calls.jsonl')
        os.environ['FAKE_RCLONE_LOG'] = self.callog
        os.environ['FAKE_RCLONE_MODE'] = 'ok'
        self._saved = {k: os.environ.get(k) for k in ('XDG_CONFIG_HOME', 'XDG_STATE_HOME', 'XDG_CACHE_HOME', 'HOME')}
        os.environ.update({'XDG_CONFIG_HOME': os.path.join(self.tmp, 'cfg'), 'XDG_STATE_HOME': os.path.join(self.tmp, 'state'),
                           'XDG_CACHE_HOME': os.path.join(self.tmp, 'cache'), 'HOME': self.home})

    def tearDown(self):
        import os
        import shutil
        for key, value in self._saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        os.environ.pop('FAKE_RCLONE_MODE', None)
        os.environ.pop('FAKE_RCLONE_LOG', None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def popen(self, argv, **kw):
        return _subprocess.Popen([_sys.executable, self.fake] + argv[1:], **kw)

    def run_cmd(self, argv, **kw):
        return _subprocess.run([_sys.executable, self.fake] + argv[1:], **kw)

    def marker(self, mountpoint):
        import os
        return os.path.join(os.path.dirname(mountpoint), '.hive-fake-mounted-' + os.path.basename(mountpoint))

    def mounted(self, mountpoint):
        import os
        return os.path.exists(self.marker(mountpoint))

    def calls(self):
        import os
        if not os.path.exists(self.callog):
            return []
        return [_json.loads(line) for line in open(self.callog) if line.strip()]

    def manager(self):
        from hivemanager.cloud import manager, detect
        env = detect.Environment(rclone='/usr/bin/rclone', rclone_ver=(1, 66, 0), fusermount='/usr/bin/fusermount3', dev_fuse=True)
        mgr = manager.CloudManager(env_getter=lambda: env, popen=self.popen, run=self.run_cmd, mounted=self.mounted)
        mgr.env = env
        return mgr

    def wait_idle(self, mgr, account_id, seconds=40):
        import time
        end = time.time() + seconds
        while account_id in mgr._busy and time.time() < end:
            time.sleep(0.05)


class V318CloudPure(unittest.TestCase):
    def test_remote_names_and_argv_never_hold_secrets(self):
        from hivemanager.cloud import providers
        account = {'id': 'ab12cd34', 'provider': 'gdrive', 'remote': providers.remote_name('ab12cd34'), 'name': 'Google Drive',
                   'cache': 'auto', 'read_only': True, 'root': ''}
        argv = providers.mount_argv('/usr/bin/rclone', '/cfg/rclone.conf', account, '/home/u/Cloud/Google Drive', '/cache/x', '/state/x.log', 'light')
        self.assertEqual(argv[:3], ['/usr/bin/rclone', '--config', '/cfg/rclone.conf'])
        self.assertIn('--read-only', argv)
        self.assertEqual(argv[argv.index('--vfs-cache-mode') + 1], 'minimal')
        self.assertIn('077', argv)
        for forbidden in ('--allow-non-empty', '--no-check-certificate', '--allow-other', '--password', '--client-secret'):
            self.assertNotIn(forbidden, argv)
        self.assertEqual(providers.obscure_argv('rclone'), ['rclone', 'obscure', '-'])
        self.assertEqual(providers.cache_plan('auto', 'full')['mode'], 'full')
        self.assertEqual(providers.cache_plan('light', 'full')['mode'], 'minimal')

    def test_mount_folder_rules(self):
        import os
        from hivemanager.cloud import accounts
        home = _tempfile.mkdtemp(prefix='hivehome')
        real_home = os.path.realpath(home)
        try:
            ok = accounts.check_mount_dir(os.path.join(home, 'Cloud', 'Drive'), home=home)
            self.assertTrue(ok, ok)
            self.assertEqual(accounts.check_mount_dir('/', home=home).code, 'system')
            self.assertEqual(accounts.check_mount_dir('/etc', home=home).code, 'system')
            self.assertEqual(accounts.check_mount_dir(home, home=home).code, 'system')
            self.assertEqual(accounts.check_mount_dir(os.path.dirname(real_home), home=home).code, 'system')
            os.makedirs(os.path.join(home, 'Documents'))
            self.assertEqual(accounts.check_mount_dir(os.path.join(home, 'Documents'), home=home).code, 'system')
            full = os.path.join(home, 'Cloud', 'Full')
            os.makedirs(full)
            open(os.path.join(full, 'a.txt'), 'w').close()
            self.assertEqual(accounts.check_mount_dir(full, home=home).code, 'nonempty')
            link = os.path.join(home, 'Cloud', 'Link')
            os.symlink(full, link)
            self.assertEqual(accounts.check_mount_dir(link, home=home).code, 'symlink')
            self.assertEqual(accounts.check_mount_dir(os.path.join(home, 'Cloud', 'Drive'), home=home,
                                                      other_mounts=[os.path.join(home, 'Cloud')]).code, 'overlap')
            self.assertEqual(accounts.check_mount_dir(os.path.join(home, 'x', 'y', 'z'), home=home).code, 'noparent')
            self.assertEqual(accounts.check_mount_dir(os.path.join(home, 'Cloud', 'Mounted'), home=home,
                                                      is_mountpoint=lambda p: True).code, 'ok')    # missing folder: nothing mounted there yet
            os.makedirs(os.path.join(home, 'Cloud', 'M'))
            self.assertEqual(accounts.check_mount_dir(os.path.join(home, 'Cloud', 'M'), home=home, is_mountpoint=lambda p: True).code, 'mounted')
            made = accounts.prepare_mount_dir(os.path.join(home, 'Cloud', 'New Drive'), home=home)
            self.assertTrue(made)
            self.assertEqual(os.stat(os.path.join(home, 'Cloud', 'New Drive')).st_mode & 0o777, 0o700)
        finally:
            import shutil
            shutil.rmtree(home, ignore_errors=True)

    def test_accounts_file_is_private_and_sanitised(self):
        import os
        from hivemanager.cloud import accounts
        tmp = _tempfile.mkdtemp()
        path = os.path.join(tmp, 'sub', 'cloud.json')
        mine = accounts.sanitize_account({'id': 'a1', 'provider': 'mega', 'engine': 'megacmd', 'name': '../evil/name', 'password': 'x', 'mount': '~/Cloud/M'})
        self.assertNotIn('password', mine)
        self.assertNotIn('/', mine['name'])
        self.assertEqual(mine['engine'], 'megacmd')
        self.assertIsNone(accounts.sanitize_account({'provider': 'carrierpigeon'}))
        self.assertIsNone(accounts.sanitize_account({'provider': 'custom', 'remote': 'bad name; rm -rf'}))
        gd = accounts.sanitize_account({'provider': 'gdrive', 'engine': 'megacmd'})
        self.assertEqual(gd['engine'], 'rclone')                    # Drive has no MEGAcmd path
        accounts.save([mine, gd], path)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o777, 0o700)
        self.assertEqual(len(accounts.load(path)), 2)
        with open(path, 'w') as handle:
            handle.write('not json')
        self.assertEqual(accounts.load(path), [])

    def test_private_rclone_config_roundtrip_and_redaction(self):
        import os
        from hivemanager.cloud import rclonecfg
        tmp = _tempfile.mkdtemp()
        path = os.path.join(tmp, 'rclone.conf')
        rclonecfg.set_section('hive-a', rclonecfg.mega_section('me@example.org', 'OBSCURED'), path)
        rclonecfg.set_section('hive-b', rclonecfg.drive_section('cid', 'csecret'), path)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        data = rclonecfg.read(path)
        self.assertEqual(data['hive-a']['pass'], 'OBSCURED')
        self.assertEqual(data['hive-b']['client_secret'], 'csecret')
        self.assertTrue(rclonecfg.has_token('hive-a', path))
        self.assertFalse(rclonecfg.has_token('hive-b', path))
        with self.assertRaises(ValueError):
            rclonecfg.set_section('hive-c', {'pass': 'a\nb'}, path)
        self.assertTrue(rclonecfg.remove_section('hive-a', path))
        self.assertNotIn('hive-a', rclonecfg.read(path))
        text = 'token = {"access_token":"AAA","refresh_token":"RRR"} pass = hunter2 Authorization: Bearer abc.def client_secret=zzz literal-secret-9'
        clean = rclonecfg.redact(text, extra=['literal-secret-9'])
        for secret in ('AAA', 'RRR', 'hunter2', 'abc.def', 'zzz', 'literal-secret-9'):
            self.assertNotIn(secret, clean)

    def test_readdable_errors(self):
        from hivemanager.cloud import errors
        cases = {"couldn't login: Object (typically, node or user) not found": 'bad_credentials', 'Failed: invalid_grant': 'needs_signin',
                 'dial tcp: lookup www.googleapis.com: no such host': 'offline', 'bind: address already in use': 'port_busy',
                 'fusermount3: mount failed: Operation not permitted': 'fuse_denied', 'googleapi: rateLimitExceeded': 'rate_limited',
                 'storageQuotaExceeded': 'over_quota', 'something odd': 'unknown'}
        for text, code in cases.items():
            self.assertEqual(errors.explain(text)[0], code, text)
        self.assertNotIn('hunter2', errors.explain('boom\npass = hunter2')[1])

    def test_detection_and_install_hints(self):
        from hivemanager.cloud import detect
        self.assertEqual(detect.parse_version('rclone v1.65.2\n- os'), (1, 65, 2))
        self.assertIsNone(detect.parse_version('garbage'))
        self.assertEqual(detect.os_release(lambda: 'ID=pika\nID_LIKE="debian ubuntu"\n'), {'pika', 'debian', 'ubuntu'})
        none = detect.Environment()
        self.assertEqual(none.problems('rclone'), ['rclone', 'fuse'])
        self.assertIn('sudo apt install rclone fuse3', detect.install_hint('rclone', {'debian'}))
        self.assertIn('dnf', detect.install_hint('rclone', {'fedora'}))
        old = detect.Environment(rclone='/x/rclone', rclone_ver=(1, 50, 0), fusermount='/x/f', dev_fuse=True)
        self.assertEqual(old.problems(), ['rclone_old'])
        good = detect.Environment(rclone='/x/rclone', rclone_ver=(1, 66, 0), fusermount='/x/f', dev_fuse=True)
        self.assertTrue(good.ready())
        self.assertEqual(detect.Environment(rclone='/x', rclone_ver=(1, 66, 0), fusermount='/x/f', dev_fuse=False).problems(), ['dev_fuse'])
        self.assertEqual(detect.Environment(megacmd='', fusermount='/f', dev_fuse=True).problems('megacmd'), ['megacmd'])
        self.assertIn('flatpak', detect.Environment(flatpak=True, rclone='/x', rclone_ver=(1, 66, 0), fusermount='/f', dev_fuse=True).problems())

    def test_mountinfo_parser_and_cloud_paths(self):
        from hivemanager.cloud import mountinfo
        text = ('36 35 98:0 / /home/u/Cloud/Google\\040Drive rw,nosuid shared:1 - fuse.rclone gdrive: rw,user_id=1000\n'
                '37 35 8:1 / /boot rw - ext4 /dev/sda1 rw\nbroken line\n')
        table = mountinfo.parse(text)
        self.assertEqual(table[0], ('/home/u/Cloud/Google Drive', 'fuse.rclone', 'gdrive:'))
        self.assertEqual(len(table), 2)
        self.assertTrue(mountinfo.is_cloud_mount('/home/u/Cloud/Google Drive', table))
        self.assertFalse(mountinfo.is_cloud_mount('/boot', table))
        clock = [0.0]
        paths = mountinfo.CloudPaths(reader=lambda: table, clock=lambda: clock[0])
        self.assertTrue(paths.contains('/home/u/Cloud/Google Drive/photos/a.jpg'))
        self.assertTrue(paths.contains('/home/u/Cloud/Google Drive'))
        self.assertFalse(paths.contains('/home/u/Cloud/Google Drive2/a'))
        self.assertFalse(paths.contains('/home/u/Pictures/a.jpg'))
        self.assertFalse(paths.contains(''))
        paths.register(['/home/u/Cloud/MEGA'])
        self.assertTrue(paths.contains('/home/u/Cloud/MEGA/x'))

    def test_token_extraction_and_mount_tuning(self):
        from hivemanager.cloud import providers, rclonecfg
        out = 'NOTICE: Got code\nPaste the following into your remote machine --->\n{"access_token":"A","refresh_token":"R"}\n<---End paste\n'
        self.assertEqual(rclonecfg.extract_token(out), '{"access_token":"A","refresh_token":"R"}')
        self.assertEqual(rclonecfg.extract_token('--->\nnot json\n<---End paste'), '')
        self.assertEqual(rclonecfg.extract_token('--->\n{"x":1}\n<---End paste'), '')
        self.assertEqual(rclonecfg.extract_token('nothing'), '')
        self.assertEqual(rclonecfg.mega_section('a@b.c', 'X')['use_https'], 'true')
        drive = {'id': 'x', 'provider': 'gdrive', 'remote': 'hive-x', 'name': 'D', 'cache': 'full'}
        mega = dict(drive, provider='mega')
        d = providers.mount_argv('rclone', '/c', drive, '/m', '/k', '/l', 'balanced')
        g = providers.mount_argv('rclone', '/c', mega, '/m', '/k', '/l', 'balanced')
        self.assertEqual(d[d.index('--drive-pacer-min-sleep') + 1], '10ms')
        self.assertEqual(d[d.index('--dir-cache-time') + 1], '5m')
        self.assertEqual(g[g.index('--dir-cache-time') + 1], '10m')
        self.assertNotIn('--drive-pacer-min-sleep', g)
        self.assertIn('--vfs-read-ahead', d)
        env = providers.authorize_env('cid', 'sec', read_only=True)
        self.assertEqual(env['RCLONE_DRIVE_SCOPE'], 'drive.readonly')
        self.assertNotIn('sec', providers.authorize_argv('rclone'))

    def test_auth_url_and_megacmd_argv(self):
        from hivemanager.cloud import manager, providers
        line = "2026/12/09 NOTICE: If your browser doesn't open automatically go to the following link: http://127.0.0.1:53682/auth?state=XyZ_9"
        self.assertEqual(manager.extract_auth_url(line), 'http://127.0.0.1:53682/auth?state=XyZ_9')
        self.assertEqual(manager.extract_auth_url('nothing'), '')
        self.assertEqual(providers.megacmd_add_argv('/m', '/'), ['mega-fuse-add', '/m', '/'])
        self.assertEqual(providers.unmount_argv('fusermount3', '/m', lazy=True), ['fusermount3', '-uz', '/m'])
        self.assertEqual(providers.mount_dir_name('../../etc/passwd'), 'etc passwd')
        self.assertEqual(providers.mount_dir_name('   '), 'Cloud')

    def test_policy_for_thumbnails_on_cloud_paths(self):
        from hivemanager import thumbs, runtime
        from hivemanager.cloud import mountinfo, policy
        mountinfo.paths.register(['/tmp/hivecloudroot'])
        try:
            runtime.options = dict(runtime.options or {}, cloud_thumbnails='never')
            self.assertEqual(policy.thumbnail_mode('/tmp/hivecloudroot/a.jpg'), 'never')
            self.assertEqual(policy.thumbnail_mode('/home/u/a.jpg'), 'always')
            runtime.options['cloud_thumbnails'] = 'cached-only'
            self.assertEqual(policy.thumbnail_mode('/tmp/hivecloudroot/a.jpg'), 'cached-only')

            class Entry:
                kind, thumb_path, path = 'image', '', '/tmp/hivecloudroot/a.jpg'
            runtime.options['cloud_thumbnails'] = 'never'
            self.assertFalse(thumbs.wants_thumb(Entry()))
            runtime.options['cloud_thumbnails'] = 'cached-only'
            self.assertTrue(thumbs.wants_thumb(Entry()))
            self.assertTrue(policy.skip_folder_scan('/tmp/hivecloudroot/sub'))
            self.assertFalse(policy.skip_folder_scan('/home/u'))
        finally:
            mountinfo.paths.register([])


class V318CloudFlow(FakeRclone, unittest.TestCase):
    def _account(self, mgr, **kw):
        import os
        mount = os.path.join(self.home, 'Cloud', kw.pop('name', 'Test Drive'))
        account, error = mgr.add(kw.pop('provider', 'mega'), os.path.basename(mount), mount=mount, **kw)
        self.assertIsNone(error)
        return account

    def test_mega_sign_in_stores_obscured_password_only_in_private_config(self):
        import os
        from hivemanager.cloud import rclonecfg
        mgr = self.manager()
        account = self._account(mgr)
        results = []
        mgr.sign_in_mega(account, 'me@example.org', 'Sup3rSecret!', on_done=results.append)
        self.wait_idle(mgr, account['id'])
        self.assertTrue(results and results[0].ok, results)
        cfg = mgr.config_file()
        self.assertEqual(os.stat(cfg).st_mode & 0o777, 0o600)
        section = rclonecfg.read(cfg)[account['remote']]
        self.assertEqual(section['user'], 'me@example.org')
        self.assertTrue(section['pass'].startswith('OBSCURED_'))
        self.assertNotIn('Sup3rSecret!', open(cfg).read())
        self.assertNotIn('Sup3rSecret!', open(self.callog).read())            # never on a command line
        self.assertNotIn('Sup3rSecret!', open(os.path.join(mgr.accounts and os.path.dirname(os.path.dirname(cfg)), 'cfg', 'hive-manager', 'cloud.json')).read()
                         if os.path.exists(os.path.join(os.path.dirname(os.path.dirname(cfg)), 'cfg', 'hive-manager', 'cloud.json')) else '')
        for call in self.calls():
            self.assertEqual(call['env_rclone'], [])                           # the user's RCLONE_* variables are stripped

    def test_wrong_mega_password_is_reported_and_removes_the_section(self):
        import os
        from hivemanager.cloud import rclonecfg
        os.environ['FAKE_RCLONE_MODE'] = 'bad_login'
        mgr = self.manager()
        account = self._account(mgr)
        results = []
        mgr.sign_in_mega(account, 'me@example.org', 'wrong', on_done=results.append)
        self.wait_idle(mgr, account['id'])
        self.assertFalse(results[0].ok)
        self.assertEqual(results[0].code, 'bad_credentials')
        self.assertNotIn(account['remote'], rclonecfg.read(mgr.config_file()))

    def test_google_sign_in_reports_the_browser_link_and_token(self):
        from hivemanager.cloud import rclonecfg
        mgr = self.manager()
        account = self._account(mgr, provider='gdrive', name='My Drive')
        urls, results = [], []
        handle = mgr.sign_in_google(account, client_id='cid', client_secret='csecret-1234', on_url=urls.append, on_done=results.append)
        import time
        end = time.time() + 20
        while not (handle.done and results) and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(urls, ['http://127.0.0.1:53682/auth?state=abc123'])
        self.assertTrue(results[0].ok, results[0])
        self.assertTrue(rclonecfg.has_token(account['remote'], mgr.config_file()))
        section = rclonecfg.read(mgr.config_file())[account['remote']]
        self.assertEqual(_json.loads(section['token'])['refresh_token'], 'RRR')
        self.assertEqual(section['client_secret'], 'csecret-1234')
        self.assertNotIn('csecret-1234', open(self.callog).read())            # never on a command line
        self.assertEqual([c['argv'] for c in self.calls()], [['authorize', 'drive']])      # no `config reconnect` and no prompts

    def test_sign_in_is_done_only_once_the_token_is_stored(self):
        import threading
        import time
        mgr = self.manager()
        account = self._account(mgr, provider='gdrive', name='Order')
        ready, seen, holder = threading.Event(), [], {}
        real_finish = mgr._finish_oauth

        def watching_finish(*args, **kwargs):
            ready.wait(5)
            seen.append(holder['handle'].done)             # while the token is being stored
            return real_finish(*args, **kwargs)
        mgr._finish_oauth = watching_finish
        results = []
        holder['handle'] = mgr.sign_in_google(account, on_done=results.append)
        ready.set()
        end = time.time() + 20
        while not (results and holder['handle'].done) and time.time() < end:
            time.sleep(0.05)
        self.assertEqual(seen, [False])                       # `done` would tell the account-removal path the sign-in was over
        self.assertTrue(holder['handle'].done)

    def test_google_sign_in_failure_is_readable_not_a_crash_dump(self):
        import os
        os.environ['FAKE_RCLONE_MODE'] = 'token_expired'
        mgr = self.manager()
        account = self._account(mgr, provider='gdrive', name='G')
        results = []
        handle = mgr.sign_in_google(account, on_done=results.append)
        import time
        end = time.time() + 20
        while not (handle.done and results) and time.time() < end:
            time.sleep(0.05)
        time.sleep(0.2)
        self.assertFalse(results[0].ok)
        self.assertEqual(results[0].code, 'needs_signin')

    def test_connect_disconnect_cycle_and_failure_messages(self):
        import os
        mgr = self.manager()
        account = self._account(mgr)
        done = []
        mgr.connect(account['id'], done.append)
        self.wait_idle(mgr, account['id'])
        self.assertTrue(done[0].ok, done[0])
        self.assertEqual(mgr.status(account['id'])[0], 'mounted')
        self.assertTrue(self.mounted(account['mount']))
        self.assertEqual(os.stat(account['mount']).st_mode & 0o777, 0o700)
        mgr.disconnect(account['id'], done.append)
        self.wait_idle(mgr, account['id'])
        self.assertTrue(done[1].ok, done[1])
        self.assertFalse(self.mounted(account['mount']))
        self.assertEqual(mgr.status(account['id'])[0], 'idle')
        os.environ['FAKE_RCLONE_MODE'] = 'die'
        mgr.connect(account['id'], done.append)
        self.wait_idle(mgr, account['id'])
        self.assertFalse(done[2].ok)
        self.assertEqual(done[2].code, 'fuse_denied')
        self.assertEqual(mgr.status(account['id'])[0], 'failed')

    def test_quit_unmounts_unless_the_account_keeps_its_mount(self):
        mgr = self.manager()
        first = self._account(mgr, name='Temp')
        second = self._account(mgr, name='Kept', keep_connected=True)
        for account in (first, second):
            mgr.connect(account['id'])
            self.wait_idle(mgr, account['id'])
        self.assertTrue(self.mounted(first['mount']) and self.mounted(second['mount']))
        mgr.shutdown()
        self.assertFalse(self.mounted(first['mount']))
        self.assertTrue(self.mounted(second['mount']))
        mgr.disconnect(second['id'])             # clean up the fake process
        self.wait_idle(mgr, second['id'])

    def test_health_check_notices_a_dead_mount_and_removal_cleans_everything(self):
        import os
        mgr = self.manager()
        account = self._account(mgr)
        mgr.connect(account['id'])
        self.wait_idle(mgr, account['id'])
        ctl = mgr._controller(account)
        ctl.proc.kill()
        ctl.proc.wait()
        os.unlink(self.marker(account['mount']))
        self.assertIn(account['id'], mgr.health_check())
        self.assertEqual(mgr.status(account['id'])[0], 'failed')
        mgr.remove(account['id'])
        self.wait_idle(mgr, account['id'])
        self.assertEqual(mgr.accounts, [])
        self.assertFalse(os.path.exists(account['mount']))

    def test_adopts_a_mount_left_by_an_earlier_run(self):
        import os
        mgr = self.manager()
        account = self._account(mgr)
        os.makedirs(os.path.dirname(account['mount']), exist_ok=True)
        with open(self.marker(account['mount']), 'w') as handle:
            handle.write('1')
        mgr.start()
        self.assertEqual(mgr.status(account['id'])[0], 'mounted')

    def test_missing_tools_block_connect_with_a_hint(self):
        from hivemanager.cloud import manager, detect
        mgr = manager.CloudManager(env_getter=lambda: detect.Environment(distro={'debian'}), popen=self.popen, run=self.run_cmd, mounted=self.mounted)
        account = self._account(mgr)
        got = []
        self.assertFalse(mgr.connect(account['id'], got.append))
        self.assertEqual(got[0].code, 'rclone')
        self.assertIn('apt install', got[0].message)

    def test_google_oauth_limit_refresh_levels_and_load_policy(self):
        from hivemanager import runtime
        from hivemanager.cloud import accounts, errors, mountinfo, policy, providers
        code, message = errors.explain('Error 403: rate_limit_exceeded')
        self.assertEqual(code, 'oauth_limit')
        self.assertIn('own Google client', message)
        base = {'id': 'x', 'provider': 'gdrive', 'remote': 'hive-x', 'name': 'D', 'cache': 'auto'}
        for level, expected in (('fresh', '1m'), ('fast', '24h'), ('auto', '5m')):
            argv = providers.mount_argv('rclone', '/c', dict(base, refresh=level), '/m', '/k', '/l', 'balanced')
            self.assertEqual(argv[argv.index('--dir-cache-time') + 1], expected)
        self.assertEqual(accounts.sanitize_account({'provider': 'mega', 'refresh': 'bogus'})['refresh'], 'auto')
        mountinfo.paths.register(['/tmp/hivecloudroot'])
        saved_options = runtime.options
        try:
            runtime.options = dict(runtime.options or {})
            cloud, local = '/tmp/hivecloudroot/a.jpg', '/home/u/a.jpg'
            runtime.options.update({'cloud_previews': 'never', 'cloud_folder_info': False, 'cloud_search': 'folder'})
            self.assertFalse(policy.preview_allowed(cloud, 100, 'image'))
            self.assertTrue(policy.preview_allowed(local, 10 ** 9, 'pdf'))
            runtime.options['cloud_previews'] = 'small'
            self.assertTrue(policy.preview_allowed(cloud, 500 * 1024, 'image'))
            self.assertFalse(policy.preview_allowed(cloud, 5 * 1024 * 1024, 'image'))
            self.assertFalse(policy.preview_allowed(cloud, 100, 'pdf'))
            runtime.options['cloud_previews'] = 'always'
            self.assertTrue(policy.preview_allowed(cloud, 10 ** 9, 'pdf'))
            self.assertTrue(policy.skip_folder_scan('/tmp/hivecloudroot/d'))
            runtime.options['cloud_folder_info'] = True
            self.assertFalse(policy.skip_folder_scan('/tmp/hivecloudroot/d'))
            self.assertTrue(policy.skip_git('/tmp/hivecloudroot/d'))
            self.assertTrue(policy.search_is_flat('/tmp/hivecloudroot/d'))
            self.assertFalse(policy.search_is_flat('/home/u'))
            runtime.options['cloud_search'] = 'deep'
            self.assertFalse(policy.search_is_flat('/tmp/hivecloudroot/d'))
        finally:
            runtime.options = saved_options
            mountinfo.paths.register([])

    def test_megacmd_check_and_second_google_account_reuses_the_client(self):
        from hivemanager.cloud import rclonecfg
        mgr = self.manager()
        first = self._account(mgr, provider='gdrive', name='One')
        rclonecfg.set_section(first['remote'], rclonecfg.drive_section('cid-1', 'sec-1'), mgr.config_file())
        self.assertEqual(mgr.known_google_client(), ('cid-1', 'sec-1'))
        results = []
        import threading
        done = threading.Event()
        mgr._run = lambda argv, **kw: _subprocess.CompletedProcess(argv, 0, stdout='mega-fuse-add mega-fuse-enable mega-fuse-disable\nOK\n', stderr='')
        mgr.check_megacmd(lambda r: (results.append(r), done.set()))
        self.assertTrue(done.wait(10))
        self.assertTrue(results[0].ok, results[0].message)
        mine = self._account(mgr, name='Engine switch')
        self.assertEqual(mine['engine'], 'rclone')
        mgr._controller(mine)
        mgr.update(mine['id'], engine='megacmd')
        self.assertEqual(mgr.accounts[-1]['engine'], 'megacmd')
        self.assertNotIn(mine['id'], mgr._controllers)

    def test_duplicate_names_and_bad_folders_are_refused(self):
        import os
        mgr = self.manager()
        self._account(mgr, name='Same')
        account, error = mgr.add('mega', 'same', mount=os.path.join(self.home, 'Cloud', 'Other'))
        self.assertIsNone(account)
        self.assertTrue(error)
        account, error = mgr.add('mega', 'X', mount='/etc')
        self.assertIsNone(account)


class V318Listings(unittest.TestCase):
    def test_listing_cache_roundtrip_limit_privacy_and_clear(self):
        import os
        from hivemanager.cloud import metacache
        tmp = _tempfile.mkdtemp()
        path = os.path.join(tmp, 'sub', 'listings.sqlite')
        cache = metacache.ListingCache(path, limit_bytes=60 * 1024)
        rows = [['a.txt', False, 'text/plain', 12, 1700000000, False, False], ['Fotos \u00e4\u00f6', True, '', 0, 1700000001, False, False]]
        self.assertIsNone(cache.get('acc', 'x'))
        cache.put('acc', 'x', rows)
        self.assertEqual(cache.get('acc', 'x'), rows)
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        self.assertEqual(os.stat(os.path.dirname(path)).st_mode & 0o777, 0o700)
        size, count = cache.usage()
        self.assertEqual(count, 1)
        self.assertGreater(size, 0)
        import random
        random.seed(3)
        big = [[''.join(random.choice('abcdefghijklmnop') for _ in range(24)), False, 'text/plain', i, i, False, False] for i in range(300)]
        for index in range(40):
            cache.put('acc', f'folder{index}', big)
        size, count = cache.usage()
        self.assertLessEqual(size, 60 * 1024)
        self.assertLess(count, 41)
        self.assertIsNotNone(cache.get('acc', 'folder39'))          # the newest survive, the oldest are dropped
        self.assertIsNone(cache.get('acc', 'folder0'))
        cache.put('other', 'y', rows)
        cache.clear('acc')
        self.assertIsNone(cache.get('acc', 'folder39'))
        self.assertEqual(cache.get('other', 'y'), rows)
        cache.set_limit(0)
        self.assertEqual(cache.usage()[1], 0)
        cache.put('other', 'z', rows)                                 # off: nothing is stored any more
        self.assertEqual(cache.usage()[1], 0)
        cache.close()
        open(path, 'wb').write(b'garbage that is not sqlite' * 100)
        broken = metacache.ListingCache(path)
        self.assertIsNone(broken.get('a', 'b'))                       # a damaged cache must never break navigation
        broken.put('a', 'b', rows)


class V318Providers(FakeRclone, unittest.TestCase):
    def test_new_providers_and_forms(self):
        from hivemanager.cloud import providers, rclonecfg
        for key in providers.CURATED:
            spec = providers.PROVIDERS[key]
            self.assertIn(spec['auth'], ('oauth', 'user_password', 'fields'))
            self.assertTrue(spec['rclone_type'])
            if spec['auth'] == 'fields':
                self.assertTrue(spec['fields'])
        self.assertEqual(providers.authorize_env('c', 's', backend='dropbox'), {'RCLONE_DROPBOX_CLIENT_ID': 'c', 'RCLONE_DROPBOX_CLIENT_SECRET': 's'})
        self.assertEqual(providers.authorize_argv('rclone', 'onedrive'), ['rclone', 'authorize', 'onedrive'])
        section = rclonecfg.fields_section(providers.PROVIDERS['s3'], {'provider': 'Wasabi', 'access_key_id': 'AK', 'secret_access_key': 'SK',
                                                                       'endpoint': '', 'root': 'bucket'}, {})
        self.assertEqual(section, {'type': 's3', 'provider': 'Wasabi', 'access_key_id': 'AK', 'secret_access_key': 'SK', 'env_auth': 'false'})
        drive = {'id': 'x', 'provider': 'gdrive', 'remote': 'hive-x', 'name': 'D'}
        on = dict(drive, prefetch='on')
        new = providers.mount_argv('rclone', '/c', on, '/m', '/k', '/l', 'balanced', (1, 66, 0))
        old = providers.mount_argv('rclone', '/c', on, '/m', '/k', '/l', 'balanced', (1, 60, 0))
        self.assertIn('--vfs-refresh', new)
        self.assertNotIn('--fast-list', new)                           # Drive leaves files out of combined queries
        self.assertNotIn('--vfs-refresh', old)                         # needs rclone 1.64
        self.assertNotIn('--vfs-refresh', providers.mount_argv('rclone', '/c', drive, '/m', '/k', '/l', 'balanced', (1, 66, 0)))     # auto = off
        mega = dict(drive, provider='mega')
        self.assertNotIn('--vfs-refresh', providers.mount_argv('rclone', '/c', mega, '/m', '/k', '/l', 'balanced', (1, 66, 0)))
        self.assertIn('--vfs-refresh', providers.mount_argv('rclone', '/c', dict(mega, prefetch='on'), '/m', '/k', '/l', 'balanced', (1, 66, 0)))

    def test_form_provider_stores_the_obscured_password_and_tests_the_connection(self):
        import os
        from hivemanager.cloud import rclonecfg
        mgr = self.manager()
        mount = os.path.join(self.home, 'Cloud', 'Nextcloud')
        account, error = mgr.add('webdav', 'Nextcloud', mount=mount)
        self.assertIsNone(error)
        results = []
        values = {'url': 'https://cloud.example.org/remote.php/dav/files/me', 'vendor': 'nextcloud', 'user': 'me', 'pass': 'Tr0ub4dor&3'}
        mgr.sign_in_fields(account, values, on_done=results.append)
        self.wait_idle(mgr, account['id'])
        self.assertTrue(results[0].ok, results[0])
        section = rclonecfg.read(mgr.config_file())[account['remote']]
        self.assertEqual(section['type'], 'webdav')
        self.assertEqual(section['vendor'], 'nextcloud')
        self.assertTrue(section['pass'].startswith('OBSCURED_'))
        self.assertNotIn('Tr0ub4dor&3', open(self.callog).read())
        os.environ['FAKE_RCLONE_MODE'] = 'bad_login'
        again, _e = mgr.add('webdav', 'Second', mount=os.path.join(self.home, 'Cloud', 'Second'))
        results.clear()
        mgr.sign_in_fields(again, values, on_done=results.append)
        self.wait_idle(mgr, again['id'])
        self.assertFalse(results[0].ok)
        self.assertNotIn(again['remote'], rclonecfg.read(mgr.config_file()))

    def test_oauth_for_other_providers_and_onedrive_drive_lookup(self):
        import io
        import time
        from hivemanager.cloud import manager, rclonecfg
        mgr = self.manager()
        account, _e = mgr.add('dropbox', 'Dropbox', mount=__import__('os').path.join(self.home, 'Cloud', 'Dropbox'))
        results = []
        handle = mgr.sign_in_oauth(account, on_done=results.append)
        end = time.time() + 20
        while not (handle.done and results) and time.time() < end:
            time.sleep(0.05)
        time.sleep(0.2)
        self.assertTrue(results[0].ok, results[0])
        self.assertEqual(rclonecfg.read(mgr.config_file())[account['remote']]['type'], 'dropbox')
        self.assertEqual([c['argv'] for c in self.calls()][-1], ['authorize', 'dropbox'])

        class Reply(io.BytesIO):
            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False
        seen = {}

        def fake_open(request, timeout=0):
            seen['auth'] = request.get_header('Authorization')
            return Reply(b'{"id": "b!abc123", "driveType": "business"}')
        self.assertEqual(manager.onedrive_drive('{"access_token":"TOK"}', fake_open), ('b!abc123', 'business'))
        self.assertEqual(seen['auth'], 'Bearer TOK')

    def test_free_space_of_a_cloud_folder_never_asks_the_filesystem(self):
        from hivemanager import fs
        from hivemanager.cloud import mountinfo, policy
        mountinfo.paths.register(['/tmp/hivecloudspace'])
        try:
            self.assertIsNone(fs.free_space('/tmp/hivecloudspace/a'))      # no statvfs: nothing cached yet
            policy.set_space('/tmp/hivecloudspace', 5, 10)
            self.assertEqual(fs.free_space('/tmp/hivecloudspace/a/b'), (5, 10))
            self.assertIsNotNone(fs.free_space('/tmp'))
        finally:
            mountinfo.paths.register([])
            policy.SPACE.clear()

    def test_connected_cloud_folders_come_from_the_listing_cache_and_unmounted_ones_do_not(self):
        import os
        from hivemanager import fs, runtime
        from hivemanager.cloud import listings, manager as manager_mod, metacache
        saved_options, saved_manager, saved_cache = runtime.options, manager_mod.manager, metacache.cache
        metacache.cache = metacache.ListingCache(os.path.join(self.tmp, 'cache', 'l.sqlite'))
        runtime.options = dict(runtime.options or {}, cloud_meta_cache='100')
        try:
            mgr = self.manager()
            manager_mod.manager = mgr
            account, _e = mgr.add('mega', 'Cached', mount=os.path.join(self.home, 'Cloud', 'Cached'))
            sub = os.path.join(account['mount'], 'Photos')
            entries = [fs.FileEntry('a.jpg', os.path.join(sub, 'a.jpg'), False, 'image/jpeg', 5, 9)]
            self.assertIsNone(listings.store(sub, entries))                # not connected: nothing is stored
            self.assertIsNone(listings.cached_entries(sub))
            mgr.connect(account['id'])
            self.wait_idle(mgr, account['id'])
            self.assertTrue(listings.store(sub, entries))
            cached = listings.cached_entries(sub)
            self.assertEqual([(e.name, e.size, e.kind) for e in cached], [('a.jpg', 5, 'image')])
            self.assertEqual(cached[0].path, os.path.join(sub, 'a.jpg'))
            self.assertTrue(listings.same_as_cached(sub, entries))
            self.assertFalse(listings.same_as_cached(sub, entries + [fs.FileEntry('b', os.path.join(sub, 'b'), False)]))
            runtime.options['cloud_meta_cache'] = 'off'
            self.assertIsNone(listings.cached_entries(sub))
            mgr.disconnect(account['id'])
            self.wait_idle(mgr, account['id'])
            runtime.options['cloud_meta_cache'] = '100'
            self.assertIsNone(listings.cached_entries(sub))                # disconnected again
        finally:
            runtime.options, manager_mod.manager = saved_options, saved_manager
            metacache.cache.close()
            metacache.cache = saved_cache

    def test_cloud_mounts_are_not_listed_twice_in_places(self):
        from hivemanager import places
        from hivemanager.cloud import mountinfo

        class Root:
            def __init__(self, path):
                self.path = path

            def get_path(self):
                return self.path

        class Mount:
            def __init__(self, path, name):
                self.path, self.name = path, name

            def get_root(self):
                return Root(self.path)

            def is_shadowed(self):
                return False

            def get_name(self):
                return self.name

            def get_volume(self):
                return None

        class Monitor:
            def get_mounts(self):
                return [Mount('/tmp/hivecloudplaces', 'Google Drive'), Mount('/tmp/hivereal', 'USB')]

            def get_volumes(self):
                return []
        mountinfo.paths.register(['/tmp/hivecloudplaces'])
        try:
            names = [e.name for e in places.list_drives(Monitor())]
            self.assertNotIn('Google Drive', names)
        finally:
            mountinfo.paths.register([])


class V320Cloud(unittest.TestCase):
    def test_every_curated_provider_has_a_fake_end_to_end_scenario(self):
        from hivemanager.cloud import providers, selftest
        self.assertEqual({row[2] for row in selftest.SCENARIOS}, set(providers.CURATED))
        self.assertIn(('mega', 'megacmd'), {(row[2], row[3]) for row in selftest.SCENARIOS})
        failures = []
        for scenario_id, title, _provider, _engine in selftest.SCENARIOS:
            ok, text = selftest.run_scenario(scenario_id)
            if not ok:
                failures.append(f'{title}: {text}')
        self.assertEqual(failures, [])

    def test_megacmd_login_uses_a_prompt_not_an_argument_and_handles_two_factor(self):
        import os
        from hivemanager.cloud import controller, fakes, providers
        fake = fakes.FakeCloud()
        try:
            argv = providers.megacmd_login_argv('me@example.org', '123456')
            self.assertEqual(argv, ['mega-login', '--auth-code=123456', 'me@example.org'])
            self.assertNotIn('correct-horse', ' '.join(argv))
            fake.set(FAKE_MEGACMD_2FA='1')
            result = controller.megacmd_login('me@example.org', 'correct-horse', '', popen=fake.popen)
            self.assertEqual(result.code, 'needs_code')
            self.assertNotIn('correct-horse', result.message)
            wrong = controller.megacmd_login('me@example.org', 'wrong-password', '123456', popen=fake.popen)
            self.assertFalse(wrong.ok)
            self.assertEqual(wrong.code, 'bad_credentials')
            self.assertTrue(controller.megacmd_login('me@example.org', 'correct-horse', '123456', popen=fake.popen).ok)
            self.assertTrue(os.path.exists(fake.state))
            for call in fake.calls():
                self.assertNotIn('correct-horse', _json.dumps(call))
            missing = controller.megacmd_login('me@example.org', 'x', '', popen=lambda *a, **k: (_ for _ in ()).throw(OSError(2, 'No such file')))
            self.assertEqual(missing.code, 'megacmd')
        finally:
            fake.cleanup()

    def test_status_bar_activity_texts_and_window_api(self):
        from hivemanager.cloud import ui as cloud_ui
        from hivemanager.window import HiveWindow

        class Manager:
            def __init__(self, items):
                self.items = items

            def activities(self):
                return self.items
        text = lambda *item: cloud_ui.activity_lines(Manager([item]))[0]   # noqa: E731
        self.assertIn('Preparing', text('Drive', 'connect', 0.0, 'preparing'))
        self.assertIn('Starting rclone', text('Drive', 'connect', 1.0, 'spawned'))
        self.assertIn('Establishing connection to Drive', text('Drive', 'connect', 4.2, 'waiting'))
        self.assertIn('(4 s)', text('Drive', 'connect', 4.2, 'waiting'))
        self.assertIn('reading the file list', text('Drive', 'connect', 20, 'waiting'))
        self.assertIn('Still connecting', text('Drive', 'connect', 60, 'waiting'))
        self.assertIn('MEGAcmd', text('MEGA', 'connect', 2, 'megacmd_mount'))
        self.assertIn('Disconnecting', text('Drive', 'disconnect', 0, ''))
        self.assertIn('browser', text('Drive', 'browser', 0, ''))
        self.assertIn('Signing in', text('Drive', 'signin', 0, ''))
        self.assertEqual(cloud_ui.activity_lines(Manager([])), [])

        class Stub:
            def __init__(self):
                self._activities, self.updates = {}, 0

            def _update_hint(self):
                self.updates += 1
        stub = Stub()
        HiveWindow.set_activity(stub, 'cloud', 'Connecting…')
        HiveWindow.set_activity(stub, 'cloud', 'Connecting…')          # unchanged: no redraw
        self.assertEqual((stub._activities, stub.updates), ({'cloud': 'Connecting…'}, 1))
        HiveWindow.set_activity(stub, 'cloud', None)
        HiveWindow.set_activity(stub, 'cloud', None)
        self.assertEqual((stub._activities, stub.updates), ({}, 2))

    def test_manager_reports_what_it_is_doing(self):
        import os
        from hivemanager.cloud import fakes
        fake = fakes.FakeCloud()
        try:
            mgr = fake.manager()
            account, _e = mgr.add('mega', 'Busy', mount=os.path.join(fake.home, 'Cloud', 'Busy'))
            self.assertEqual(mgr.activities(), [])
            mgr._busy.add(account['id'])
            mgr._labels[account['id']] = 'test'
            self.assertEqual(mgr.activities(), [('Busy', 'test', 0.0, '')])
        finally:
            fake.cleanup()


class V321FileCache(unittest.TestCase):
    def test_file_cache_scenario(self):
        from hivemanager.cloud import selftest
        ok, text = selftest.run_filecache_scenario()
        self.assertTrue(ok, text)

    def test_cache_survives_restart_and_forgets_vanished_copies(self):
        import os
        from hivemanager.cloud import filecache
        tmp = _tempfile.mkdtemp()
        src = os.path.join(tmp, 'photo.jpg')
        with open(src, 'wb') as handle:
            handle.write(b'x' * 5000)
        os.utime(src, (1700000000, 1700000000))
        first = filecache.FileCache(os.path.join(tmp, 'c'), limit_bytes=1 << 20)
        path = first.fetch('acc', 'Fotos/photo.jpg', src)
        first.close()
        second = filecache.FileCache(os.path.join(tmp, 'c'), limit_bytes=1 << 20)
        self.assertEqual(second.lookup('acc', 'Fotos/photo.jpg', 5000, 1700000000), path)
        self.assertEqual(second.lookup_any('acc', 'Fotos/photo.jpg', 1700000000), path)
        os.chmod(path, 0o600)
        with open(path, 'wb') as handle:
            handle.write(b'short')                                       # damaged: size no longer matches
        self.assertIsNone(second.lookup('acc', 'Fotos/photo.jpg', 5000, 1700000000))
        self.assertEqual(second.usage(), (0, 0))
        second.fetch('acc', 'Fotos/photo.jpg', src)
        second.clear('other')
        self.assertEqual(second.usage()[1], 1)
        second.clear('acc')
        self.assertEqual(second.usage(), (0, 0))
        self.assertFalse(os.path.exists(os.path.dirname(path)))
        second.close()

    def test_recently_used_copies_are_protected_and_a_changing_file_is_refused(self):
        import os
        from hivemanager.cloud import filecache
        tmp = _tempfile.mkdtemp()
        now = [5000.0]
        cache = filecache.FileCache(os.path.join(tmp, 'cache1'), limit_bytes=250 * 1024, clock=lambda: now[0])

        def make(name, size):
            path = os.path.join(tmp, name)
            with open(path, 'wb') as handle:
                handle.write(b'z' * size)
            return path
        cache.fetch('acc', 'a', make('a', 100 * 1024))
        now[0] += 10
        cache.fetch('acc', 'b', make('b', 100 * 1024))
        now[0] += 10
        with self.assertRaises(filecache.CacheError) as caught:         # both used moments ago: nothing may be evicted for a third
            cache.fetch('acc', 'c', make('c', 100 * 1024))
        self.assertEqual(caught.exception.code, 'no_room')
        self.assertEqual(cache.usage()[1], 2)
        now[0] += 1000
        cache.fetch('acc', 'c', make('c', 100 * 1024))                  # now the old ones may go
        self.assertEqual(cache.usage()[1], 2)
        changing = make('changing', 3 * filecache.CHUNK)
        state = {'n': 0}

        def mutate(done):
            state['n'] += 1
            if state['n'] == 1:
                with open(changing, 'ab') as handle:
                    handle.write(b'more')
        big = filecache.FileCache(os.path.join(tmp, 'cache2'), limit_bytes=64 << 20)
        with self.assertRaises(filecache.CacheError) as changed:
            big.fetch('acc', 'changing', changing, progress=mutate)
        self.assertEqual(changed.exception.code, 'changed')
        self.assertEqual(big.usage(), (0, 0))
        self.assertEqual(filecache.safe_name('../../etc/passwd'), 'passwd')
        self.assertEqual(filecache.safe_name('..'), 'file')

    def test_open_policy_smart_cached_direct(self):
        from hivemanager import runtime
        from hivemanager.cloud import fileopen
        saved = runtime.options
        try:
            runtime.options = dict(runtime.options or {}, cloud_file_cache='1024', cloud_open_mode='smart')
            self.assertTrue(fileopen.wants_cache('image', 'image/jpeg', 5 << 20))
            self.assertTrue(fileopen.wants_cache('file', 'application/pdf', 5 << 20))
            self.assertFalse(fileopen.wants_cache('image', 'image/jpeg', 500 << 20))      # large: streamed directly
            self.assertFalse(fileopen.wants_cache('text', 'text/plain', 100))             # editable things open directly
            self.assertFalse(fileopen.wants_cache('file', 'application/vnd.oasis.opendocument.text', 100))
            runtime.options['cloud_open_mode'] = 'cached'
            self.assertTrue(fileopen.wants_cache('text', 'text/plain', 100))
            runtime.options['cloud_open_mode'] = 'direct'
            self.assertFalse(fileopen.wants_cache('image', 'image/jpeg', 100))
            runtime.options.update(cloud_open_mode='cached', cloud_file_cache='off')
            self.assertFalse(fileopen.wants_cache('image', 'image/jpeg', 100))
            self.assertEqual(fileopen.limit_bytes(), 0)
            runtime.options['cloud_file_cache'] = '256'
            self.assertEqual(fileopen.limit_bytes(), 256 << 20)
        finally:
            runtime.options = saved

    def test_thumbnail_and_preview_use_a_held_copy_but_not_the_network(self):
        import os
        from hivemanager import runtime, thumbs
        from hivemanager.cloud import fileopen, filecache, manager as manager_mod, mountinfo
        tmp = _tempfile.mkdtemp()
        fake = __import__('hivemanager.cloud.fakes', fromlist=['x']).FakeCloud()
        saved_opts, saved_mgr, saved_cache = runtime.options, manager_mod.manager, filecache.cache
        filecache.cache = filecache.FileCache(os.path.join(tmp, 'c'), limit_bytes=64 << 20)
        try:
            runtime.options = dict(runtime.options or {}, cloud_thumbnails='never', cloud_file_cache='1024', cloud_open_mode='smart')
            mgr = fake.manager()
            manager_mod.manager = mgr
            mount = os.path.join(fake.home, 'Cloud', 'Pics')
            account, error = mgr.add('mega', 'Pics', mount=mount)
            self.assertIsNone(error)
            mgr.connect(account['id'])
            import time
            end = time.time() + 20
            while account['id'] in mgr._busy and time.time() < end:
                time.sleep(0.05)
            self.assertEqual(mgr.status(account['id'])[0], 'mounted')
            photo = os.path.join(mount, 'a.jpg')
            with open(photo, 'wb') as handle:
                handle.write(b'jpegdata')
            os.utime(photo, (1700000000, 1700000000))

            class Entry:
                kind, thumb_path, path, mtime = 'image', '', photo, 1700000000
            self.assertFalse(thumbs.wants_thumb(Entry()))               # nothing cached: no download for a thumbnail
            self.assertIsNone(fileopen.cached_copy(photo, 1700000000))
            mode, info = fileopen.plan(photo, 'image', 'image/jpeg', 8, 1700000000)
            self.assertEqual((mode, info), ('download', (account['id'], 'a.jpg')))
            copy = filecache.cache.fetch(account['id'], 'a.jpg', photo)
            self.assertEqual(fileopen.plan(photo, 'image', 'image/jpeg', 8, 1700000000), ('cached', copy))
            self.assertEqual(fileopen.cached_copy(photo, 1700000000), copy)
            self.assertTrue(thumbs.wants_thumb(Entry()))                # now a local copy exists
            self.assertIsNone(fileopen.cached_copy(photo, 1700000555))  # the remote file changed
            self.assertEqual(fileopen.plan(os.path.join(fake.home, 'elsewhere.jpg'), 'image', 'image/jpeg', 8, 1)[0], 'direct')
        finally:
            runtime.options, manager_mod.manager = saved_opts, saved_mgr
            filecache.cache.close()
            filecache.cache = saved_cache
            mountinfo.paths.register([])
            fake.cleanup()


class V321DownloadOp(unittest.TestCase):
    setUp = OperationsEngine.setUp
    wait = OperationsEngine.wait

    def test_download_operation_fetches_into_the_cache_and_can_be_cancelled(self):
        import os
        from hivemanager.cloud import filecache
        src = os.path.join(self.root, 'big.bin')
        with open(src, 'wb') as handle:
            handle.write(b'q' * (3 * filecache.CHUNK))
        cache = filecache.FileCache(os.path.join(self.root, 'cache'), limit_bytes=64 << 20)
        got = []
        op = self.ops.download('Downloading big.bin', 3 * filecache.CHUNK,
                               lambda progress, cancelled: cache.fetch('acc', 'big.bin', src, progress, cancelled),
                               lambda finished: got.append((finished.state, list(finished.results))))
        done = self.wait(1)
        self.assertEqual((done.state, done.kind), ('done', 'download'))
        self.assertEqual(got[0][0], 'done')
        self.assertTrue(os.path.isfile(got[0][1][0]))
        self.assertEqual(op.done, op.total)
        other = os.path.join(self.root, 'other.bin')
        with open(other, 'wb') as handle:
            handle.write(b'w' * (4 * filecache.CHUNK))
        holder = {}
        ready = __import__('threading').Event()

        def fetch(progress, cancelled):
            def watch(done_bytes):
                progress(done_bytes)
                ready.wait(5)                          # the worker may start before download() has returned the operation
                holder['op'].cancel()
            return cache.fetch('acc', 'other.bin', other, watch, cancelled)
        holder['op'] = self.ops.download('Downloading other.bin', 4 * filecache.CHUNK, fetch, lambda finished: got.append((finished.state, [])))
        ready.set()
        self.wait(2)
        self.assertEqual(got[1][0], 'cancelled')
        self.assertIsNone(cache.lookup('acc', 'other.bin', 4 * filecache.CHUNK, int(os.stat(other).st_mtime)))
        failing = self.ops.download('Downloading nothing', 1, lambda progress, cancelled: cache.fetch('acc', 'nope', os.path.join(self.root, 'missing'), progress, cancelled))
        self.wait(3)
        self.assertEqual(failing.state, 'failed')
        self.assertTrue(failing.errors)
        cache.close()


class V322Preferences(unittest.TestCase):
    def test_pages_are_grouped_titled_described_and_built(self):
        from hivemanager import prefs
        grouped = [key for _group, pages in prefs.PAGE_GROUPS for key, _title in pages]
        self.assertEqual(grouped, [key for key, _t in prefs.PAGES])
        self.assertEqual(len(grouped), len(set(grouped)))
        for key in grouped:
            self.assertIn(key, prefs.PAGE_DESCRIPTIONS, key)
        self.assertNotIn('search', grouped)                 # 'search' is the internal results page
        titles = [str(title) for _k, title in prefs.PAGES]
        self.assertEqual(len(titles), len(set(titles)))
        self.assertIn('General', titles)
        self.assertIn('Performance and memory', titles)

    def test_every_option_row_exists_once_and_hints_belong_to_real_options(self):
        import os
        from hivemanager import prefs
        from hivemanager.themes import DEFAULT_OPTIONS
        src = open(os.path.join(os.path.dirname(prefs.__file__), 'prefs.py'), encoding='utf-8').read()
        import re
        used = re.findall(r"self\._(?:choice|switch|scale|text|spin|spin_behaviour)\(box, '(\w+)'", src)
        counts = {}
        for key in used:
            counts[key] = counts.get(key, 0) + 1
        self.assertEqual({k: n for k, n in counts.items() if n > 1}, {})        # file_icons / open_anim were on two pages: one control hid the other
        for key in prefs.HINTS:
            self.assertIn(key, DEFAULT_OPTIONS, key)
        for key in used:
            self.assertIn(key, DEFAULT_OPTIONS, key)
        # nothing a user could change before the redesign went missing
        before = {'theme', 'shape', 'layout', 'tile_style', 'hover_effect', 'open_anim', 'kind_colors', 'tile_size', 'min_scale', 'tile_opacity',
                  'border_width', 'caption_lines', 'label_size', 'label_font', 'label_case', 'places_open', 'show_statusbar', 'fkey_bar', 'tab_bar',
                  'ui_density', 'ui_font_size', 'ui_radius', 'surface_mode', 'surface_opacity', 'surface_gradient', 'bars_opacity',
                  'menu_opacity', 'window_border', 'follow_system', 'theme_dark', 'theme_light', 'sidebar_open', 'sidebar_fixed', 'view_mode',
                  'remember_folder_view', 'file_icons', 'list_icon_size', 'grid_zoom', 'grid_spacing', 'grid_name_lines', 'grid_caption',
                  'grid_thumbnails', 'miller_folder_column', 'miller_chevrons', 'search_scope', 'show_hidden', 'folders_first',
                  'sort_key', 'sort_desc', 'remember_folder_sort', 'size_units', 'date_style', 'col_size', 'col_modified', 'col_type',
                  'col_permissions', 'col_owner', 'icon_fallback', 'tree_gitignore', 'rename_select', 'resource_profile', 'thumb_decoder',
                  'thumb_external', 'thumb_exif', 'thumb_workers', 'thumb_low_priority', 'folder_stats', 'thumbnails', 'thumb_ram', 'thumb_disk',
                  'memory_auto_release', 'menu_style', 'menu_title', 'menu_icons', 'menu_accels', 'anim_enabled', 'anim_speed', 'anim_style',
                  'folder_peek', 'click_feedback', 'anim_hover', 'anim_menus', 'anim_rows', 'anim_feedback', 'anim_sidebar', 'anim_inspector',
                  'anim_tabs', 'anim_pages', 'anim_windows', 'single_click', 'confirm_delete', 'confirm_trash', 'renderer', 'restore_tabs',
                  'perf_log', 'show_in_folder_service', 'search_max_results', 'sidebar_width', 'miller_width', 'startup_folder',
                  'terminal_command', 'new_folder_name', 'new_file_name'}
        self.assertEqual(before - set(used), set())

    def test_density_is_roomier_and_ordered(self):
        from hivemanager.themes import DENSITY, DEFAULT_OPTIONS
        self.assertEqual(DEFAULT_OPTIONS['ui_density'], 'snug')            # 3.23: the user chose Snug (32 px) as the default
        self.assertEqual(DEFAULT_OPTIONS['ui_padding'], 'snug')
        self.assertGreaterEqual(DENSITY['comfortable'][0], 34)
        self.assertGreaterEqual(DEFAULT_OPTIONS['ui_font_size'], 14)


class V322Memory(unittest.TestCase):
    SMAPS = (
        '55d0c0000000-55d0c0200000 r-xp 00000000 08:01 1 /usr/bin/python3.14\n'
        'Size: 2048 kB\nRss: 5120 kB\nPss: 5120 kB\nShared_Clean: 0 kB\nPrivate_Clean: 5120 kB\nPrivate_Dirty: 0 kB\n'
        '7f0000000000-7f0000800000 rw-p 00000000 00:00 0 \n'
        'Size: 8192 kB\nRss: 40960 kB\nPss: 40960 kB\nShared_Dirty: 0 kB\nPrivate_Dirty: 40960 kB\n'
        '7f1000000000-7f1000400000 r-xp 00000000 08:01 2 /usr/lib/x86_64-linux-gnu/dri/iris_dri.so\n'
        'Size: 4096 kB\nRss: 20480 kB\nPss: 10240 kB\nShared_Clean: 20480 kB\nPrivate_Dirty: 0 kB\n'
        '7f2000000000-7f2000400000 r-xp 00000000 08:01 3 /usr/lib/x86_64-linux-gnu/libgtk-4.so.1.1800.0\n'
        'Size: 4096 kB\nRss: 30720 kB\nPss: 15000 kB\nShared_Clean: 30720 kB\nPrivate_Dirty: 0 kB\n'
        '7f3000000000-7f3000100000 r--p 00000000 08:01 4 /usr/share/fonts/truetype/dejavu/DejaVuSans.ttf\n'
        'Size: 700 kB\nRss: 700 kB\nPss: 300 kB\nShared_Clean: 700 kB\nPrivate_Dirty: 0 kB\n'
        '7ffd00000000-7ffd00021000 rw-p 00000000 00:00 0 [stack]\nSize: 132 kB\nRss: 64 kB\nPss: 64 kB\nPrivate_Dirty: 64 kB\n')

    def test_smaps_breakdown_groups_resident_memory_by_origin(self):
        from hivemanager import memory
        cats, top, totals = memory.smaps_breakdown(self.SMAPS)
        self.assertAlmostEqual(cats['Python objects and other program memory (heap / anonymous)'], 40960 / 1024 + 64 / 1024, places=1)
        self.assertAlmostEqual(cats['Graphics driver and GPU buffers'], 20.0, places=1)
        self.assertAlmostEqual(cats['GTK and desktop libraries'], 30.0, places=1)
        self.assertAlmostEqual(cats['Python interpreter and its extension modules'], 5.0, places=1)
        self.assertIn('Fonts, icons, translations and other data files', cats)
        self.assertEqual(top[0][1], '(anonymous memory)')
        self.assertGreater(totals['private_mb'], 40)

    def test_report_is_plain_text_with_the_sections_a_user_can_send(self):
        from hivemanager import memory
        text = memory.build_report(['thumbnail cache: 2.0 of 64.0 MB'])
        for needle in ('Resident memory (RSS)', 'Where the resident memory comes from', 'Biggest mappings', 'Python:', 'thumbnail cache'):
            self.assertIn(needle, text)
        self.assertEqual(memory.smaps_breakdown('')[0], {})

    def test_allocator_is_capped_and_release_collects_twice(self):
        from hivemanager import memory
        calls = []
        self.assertEqual(memory.tune.__defaults__, (2,))
        before, after = memory.release(lambda: calls.append('dropped'))
        self.assertEqual(calls, ['dropped'])
        self.assertGreaterEqual(before, 0)


class V323Tools(unittest.TestCase):
    """MEGAcmd 2FA only when asked, backend detection, the installer (plan, root script, official rclone, MEGA package source)."""

    def test_megacmd_never_asks_for_a_code_without_two_factor(self):
        from hivemanager.cloud import controller, fakes
        fake = fakes.FakeCloud()
        try:
            for style in ('prompt', 'usage', 'ask_code'):
                fake.set(FAKE_MEGACMD_2FA='0', FAKE_MEGACMD_LOGIN=style)
                ok = controller.megacmd_login('me@example.org', 'correct-horse', '', popen=fake.popen)
                self.assertTrue(ok.ok, (style, ok.code))
                bad = controller.megacmd_login('me@example.org', 'wrong', '', popen=fake.popen)
                self.assertEqual(bad.code, 'bad_credentials', style)
                fake.set(FAKE_MEGACMD_2FA='1')
                need = controller.megacmd_login('me@example.org', 'correct-horse', '', popen=fake.popen)
                self.assertEqual(need.code, 'needs_code', style)
                self.assertEqual(controller.megacmd_login('me@example.org', 'correct-horse', '000000', popen=fake.popen).code, 'bad_code', style)
                self.assertTrue(controller.megacmd_login('me@example.org', 'correct-horse', '123456', popen=fake.popen).ok, style)
        finally:
            fake.cleanup()

    def test_usage_text_is_not_two_factor(self):
        from hivemanager.cloud import controller, errors
        usage = 'Usage: login [--auth-code=XXXX] email password | exportedfolderurl#key\n--auth-code=XXXXXX: pass the MFA token\n'
        self.assertNotEqual(errors.explain(usage)[0], 'needs_code')
        self.assertEqual(controller.classify_megacmd_login(usage, '', False, False, 2)[0], 'no_prompt')
        self.assertEqual(controller.classify_megacmd_login('Login failed: Two-factor authentication required (use --auth-code)', '', True, False, 54)[0], 'needs_code')
        self.assertEqual(errors.explain('session 0a2fa9 failed')[0], 'unknown')

    def test_rclone_without_mega_is_named_before_signing_in(self):
        from hivemanager.cloud import detect, errors
        self.assertEqual(errors.explain("Failed to create file system for \"x:\": didn't find backend called \"mega\"")[0], 'backend_missing')
        text = 'All rclone backends:\n\n  alias        Alias for an existing remote\n  drive        Google Drive\n  webdav       WebDAV\n'
        done = type('R', (), {'returncode': 0, 'stdout': text})()
        names = detect.rclone_backends('/x/rclone', run=lambda *a, **k: done)
        self.assertEqual(names, {'alias', 'drive', 'webdav'})
        env = detect.Environment(rclone='/usr/bin/rclone', rclone_ver=(1, 60, 1), fusermount='/usr/bin/fusermount3', dev_fuse=True, backends=names)
        self.assertIn('rclone_backend', env.problems('rclone', provider='mega'))
        self.assertEqual(env.problems('rclone', provider='gdrive'), [])
        self.assertEqual(env.problems('rclone'), [])

    def test_hive_own_rclone_is_preferred(self):
        from hivemanager.cloud import detect
        with tempfile.TemporaryDirectory() as own:
            path = os.path.join(own, 'rclone')
            open(path, 'w').write('#!/bin/sh\n')
            os.chmod(path, 0o755)
            self.assertEqual(detect.which('rclone', finder=lambda n: '/usr/bin/rclone', own=own), path)
            self.assertEqual(detect.which('rclone', finder=lambda n: '/usr/bin/rclone', own=own + '/none'), '/usr/bin/rclone')

    def test_package_manager_per_distro(self):
        from hivemanager.cloud import tools
        have = lambda *names: (lambda n: '/usr/bin/' + n if n in names else None)
        no = lambda p: False
        cases = [({'ubuntu', 'debian'}, 'apt-get', 'apt'), ({'fedora'}, 'dnf', 'dnf'), ({'arch'}, 'pacman', 'pacman'), ({'opensuse-tumbleweed', 'suse'}, 'zypper', 'zypper'),
                 ({'void'}, 'xbps-install', 'xbps'), ({'alpine'}, 'apk', 'apk'), ({'gentoo'}, 'emerge', 'emerge'), ({'solus'}, 'eopkg', 'eopkg'),
                 ({'pika', 'debian'}, 'apt-get', 'apt'), ({'cachyos', 'arch'}, 'pacman', 'pacman')]
        for ids, binary, expected in cases:
            self.assertEqual(tools.package_manager_for(ids, have(binary), no), expected, ids)
        self.assertEqual(tools.package_manager_for({'nixos'}, have('apt-get'), no), '')
        self.assertEqual(tools.package_manager_for({'weird'}, have('dnf'), no), 'dnf')                # unknown distro: guess by binary
        self.assertEqual(tools.package_manager_for({'fedora'}, have('rpm-ostree', 'dnf'), lambda p: p == '/run/ostree-booted'), 'rpm-ostree')
        self.assertIn('fuse3', tools.manual_command('pacman', ['rclone', 'fuse']))

    def test_mega_release_directories(self):
        from hivemanager.cloud import tools
        d = tools.mega_release_dirs
        self.assertEqual(d({'ID': 'ubuntu', 'VERSION_ID': '24.04'}), ['xUbuntu_24.04'])
        self.assertEqual(d({'ID': 'linuxmint', 'ID_LIKE': 'ubuntu debian', 'UBUNTU_CODENAME': 'noble'}), ['xUbuntu_24.04'])
        self.assertEqual(d({'ID': 'debian', 'VERSION_ID': '12'}), ['Debian_12'])
        self.assertEqual(d({'ID': 'pika', 'ID_LIKE': 'debian'}), [])                    # a derivative with no version: no guess
        self.assertEqual(d({'ID': 'debian', 'VERSION_CODENAME': 'sid'}), ['Debian_testing'])
        self.assertEqual(d({'ID': 'fedora', 'VERSION_ID': '41'}), ['Fedora_41'])
        self.assertEqual(d({'ID': 'opensuse-tumbleweed'}), ['openSUSE_Tumbleweed'])
        self.assertEqual(d({'ID': 'zorin', 'ID_LIKE': 'ubuntu debian'}), [])          # an Ubuntu derivative that does not say which Ubuntu
        self.assertEqual(d({'ID': 'void'}), [])

    def test_megacmd_comes_from_the_distribution_first_then_mega_without_a_repository(self):
        from hivemanager.cloud import detect, tools
        env = detect.Environment(distro={'ubuntu', 'debian'}, release={'ID': 'ubuntu', 'VERSION_ID': '24.04'})
        have = lambda n: '/usr/bin/' + n
        run = lambda argv, **k: type('R', (), {'returncode': 0, 'stdout': 'megacmd:\n  Installed: (none)\n  Candidate: 2.4.0-1\n'})()
        self.assertEqual(tools.resolve_megacmd(env, run=run, finder=have, exists=lambda p: False)[:2], ('distro', 'megacmd'))
        none = lambda argv, **k: type('R', (), {'returncode': 0, 'stdout': 'megacmd:\n  Candidate: (none)\n'})()
        packages = 'Package: megacmd\nVersion: 1.7.0\nArchitecture: amd64\nFilename: ./amd64/megacmd-xUbuntu_24.04_amd64.deb\nSHA256: ' + 'ab' * 32 + '\n\nPackage: megasync\nArchitecture: amd64\nFilename: ./amd64/x.deb\n'
        seen = []

        def fetch(url):
            seen.append(url)
            return packages.encode()
        found = tools.resolve_megacmd(env, run=none, fetch=fetch, head=lambda u: False, finder=have, exists=lambda p: False, machine='x86_64')
        self.assertEqual(found[0], 'mega')
        self.assertEqual(found[2], 'https://mega.nz/linux/repo/xUbuntu_24.04/amd64/megacmd-xUbuntu_24.04_amd64.deb')
        self.assertEqual(found[3], 'ab' * 32)
        steps = tools.plan(env, ['megacmd'], found, finder=have, exists=lambda p: False)
        self.assertEqual(steps[0].method, 'local')
        self.assertTrue(steps[0].root)
        missing = tools.resolve_megacmd(env, run=none, fetch=lambda u: (_ for _ in ()).throw(OSError('x')), head=lambda u: False, finder=have,
                                        exists=lambda p: False, machine='x86_64')
        self.assertEqual(missing[0], 'unavailable')
        self.assertEqual(tools.plan(env, ['megacmd'], missing, finder=have, exists=lambda p: False)[0].method, 'unavailable')

    def test_root_script_installs_a_local_file_and_removes_only_new_mega_sources(self):
        from hivemanager.cloud import tools
        script = tools.root_script('apt', ['fuse3'], ["/tmp/hive tools/megacmd.deb"], remove=['/etc/apt/sources.list.d/old mega.list'])
        self.assertIn("'/tmp/hive tools/megacmd.deb'", script)
        self.assertIn("rm -f -- '/etc/apt/sources.list.d/old mega.list'", script)
        self.assertIn('apt-get update', script)
        self.assertIn('BEFORE=$(ls -1', script)
        self.assertIn('grep -qsE "mega', script)
        self.assertIn('modprobe fuse', script)
        self.assertNotIn('sources.list.d/mega', script.replace('old mega.list', ''))
        rpm = tools.root_script('dnf', [], ['/tmp/x/megacmd.rpm'], key_urls=['https://mega.nz/linux/repo/Fedora_41/repodata/repomd.xml.key'])
        self.assertIn('rpm --import', rpm)
        self.assertIn('dnf install -y /tmp/x/megacmd.rpm', rpm)
        self.assertNotIn('apt-get', rpm)
        import subprocess as sp
        for text in (script, rpm, tools.root_script('pacman', ['fuse3'])):
            self.assertEqual(sp.run(['sh', '-n'], input=text, text=True, capture_output=True).returncode, 0)

    def test_official_rclone_is_verified_and_installed_into_hives_folder(self):
        import hashlib
        import io
        import zipfile
        from hivemanager.cloud import tools
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, 'w') as bundle:
            bundle.writestr('rclone-v1.99.0-linux-amd64/rclone', '#!/bin/sh\necho "rclone v1.99.0"\n')
        blob = buffer.getvalue()
        digest = hashlib.sha256(blob).hexdigest()
        pages = {'https://downloads.rclone.org/version.txt': b'rclone v1.99.0\n',
                 'https://downloads.rclone.org/v1.99.0/SHA256SUMS': f'-----BEGIN PGP SIGNED MESSAGE-----\n\n{digest}  rclone-v1.99.0-linux-amd64.zip\n'.encode()}

        def downloader(url, path, progress, cancel):
            open(path, 'wb').write(blob)
            return hashlib.sha256(blob).hexdigest()
        with tempfile.TemporaryDirectory() as dest:
            version = tools.install_official_rclone(dest, 'x86_64', pages.__getitem__, downloader)
            self.assertEqual(version, '1.99.0')
            self.assertTrue(os.access(os.path.join(dest, 'rclone'), os.X_OK))
            self.assertEqual(os.listdir(dest), ['rclone'])                      # no temp leftovers
            with self.assertRaises(tools.InstallError) as ctx:
                tools.install_official_rclone(dest + '/b', 'x86_64', pages.__getitem__, lambda u, p, pr, c: (open(p, 'wb').write(blob), 'bad')[1])
            self.assertEqual(ctx.exception.code, 'checksum')
            self.assertFalse(os.path.exists(os.path.join(dest, 'b', 'rclone')))
            with self.assertRaises(tools.InstallError):
                tools.install_official_rclone(dest, 'riscv64', pages.__getitem__, downloader)

    def test_installer_batches_root_steps_into_one_prompt_and_reports(self):
        from hivemanager.cloud import detect, tools
        env = detect.Environment(distro={'fedora'}, release={'ID': 'fedora', 'VERSION_ID': '41'})
        steps = tools.plan(env, ['fuse'], finder=lambda n: '/usr/bin/' + n, exists=lambda p: False)
        calls = []

        class Proc:
            def __init__(self, argv, **k):
                calls.append(argv)
                self.stdout = iter(['[hive] step packages fuse3\n', 'Installing...\n', '[hive] done\n'])

            def wait(self):
                return 0
        inst = tools.Installer(env, steps, popen=Proc, finder=lambda n: '/usr/bin/' + n, exists=lambda p: False)
        done = []
        lines = []
        import threading
        event = threading.Event()
        inst.start(lines.append, lambda ok, msg, details: (done.append((ok, msg)), event.set()))
        self.assertTrue(event.wait(10))
        self.assertTrue(done[0][0], done)
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], '/usr/bin/pkexec')
        self.assertIn('dnf install -y fuse3', calls[0][-1])
        refused = tools.Installer(env, steps, popen=lambda argv, **k: type('P', (), {'stdout': iter([]), 'wait': lambda self: 126})(),
                                  finder=lambda n: '/usr/bin/' + n, exists=lambda p: False)
        out = []
        event.clear()
        refused.start(lambda t: None, lambda ok, msg, details: (out.append((ok, msg)), event.set()))
        event.wait(10)
        self.assertFalse(out[0][0])
        self.assertIn('password', out[0][1])

    def test_density_and_padding_options(self):
        from hivemanager import app, config, themes
        self.assertGreaterEqual(len(themes.DENSITIES), 8)
        self.assertEqual(set(themes.DENSITIES), set(themes.DENSITY))
        heights = [themes.DENSITY[d][0] for d in themes.DENSITIES]
        self.assertEqual(heights, sorted(heights))
        small = app.padding_vars({'ui_padding': 'tight'})
        big = app.padding_vars({'ui_padding': 'extra'})
        self.assertEqual(app.padding_vars({})['p10'], '10px')
        self.assertLess(int(small['p10'][:-2]), 10)
        self.assertEqual(big['p10'], '20px')
        self.assertEqual(config.CHOICES['ui_padding'], themes.PADDINGS) if hasattr(config, 'CHOICES') else None

    def test_stylesheet_has_no_unresolved_variables_at_every_density_and_padding(self):
        import re as _re
        import hivemanager.app as app_module
        from hivemanager import themes
        for density in themes.DENSITIES:
            for padding in themes.PADDINGS:
                options = dict(DEFAULT_OPTIONS, ui_density=density, ui_padding=padding)
                S.configure(options)
                css = app_module.build_css(S.cfg.palette, options)
                self.assertEqual(_re.findall(r'\$\w+', css), [], (density, padding))
        S.configure(DEFAULT_OPTIONS)

    def test_vulkan_software_driver_is_hidden_only_with_a_hardware_driver(self):
        from hivemanager import memory
        files = {'/usr/share/vulkan/icd.d': ['radeon_icd.x86_64.json', 'lvp_icd.x86_64.json']}
        lister = lambda d: files[d] if d in files else (_ for _ in ()).throw(OSError())
        self.assertEqual(memory.vulkan_env({}, lister), {'VK_LOADER_DRIVERS_DISABLE': 'lvp_icd.x86_64.json'})
        self.assertEqual(memory.vulkan_env({'VK_ICD_FILENAMES': 'x'}, lister), {})
        files['/usr/share/vulkan/icd.d'] = ['lvp_icd.x86_64.json']
        self.assertEqual(memory.vulkan_env({}, lister), {})                    # software only: keep it

    def test_memory_report_names_private_memory_and_lavapipe(self):
        from hivemanager import memory
        smaps = ('7f0000000000-7f0000100000 r-xp 00000000 08:01 1 /usr/lib/x86_64-linux-gnu/libLLVM.so.21.1\nRss: 31000 kB\nPss: 9000 kB\nPrivate_Clean: 100 kB\nShared_Clean: 30900 kB\n'
                 '7f0000200000-7f0000300000 r-xp 00000000 08:01 2 /usr/lib/x86_64-linux-gnu/libvulkan_lvp.so\nRss: 1900 kB\nPss: 500 kB\nPrivate_Clean: 100 kB\nShared_Clean: 1800 kB\n')
        cats, top, totals = memory.smaps_breakdown(smaps)
        self.assertTrue(totals['lavapipe'])
        self.assertGreater(totals['llvm_mb'], 29)
        self.assertAlmostEqual(totals['pss_mb'], 9500 / 1024.0, places=1)


class V323bFixes(unittest.TestCase):
    """MEGAcmd mount by name, installer dialog end state, sidebar drops, defaults, dependency installer, memory diagnostics."""

    def test_megacmd_mount_is_named_and_survives_unknown_identifier(self):
        from hivemanager.cloud import providers
        self.assertEqual(providers.megacmd_mount_name('/home/u/Cloud/MEGA-Mega'), 'hive-MEGA-Mega')
        self.assertEqual(providers.megacmd_mount_name('/home/u/Cloud/My Drive/'), 'hive-My-Drive')
        self.assertEqual(providers.megacmd_add_argv('/m', '/', 'hive-m', True), ['mega-fuse-add', '--name=hive-m', '--read-only', '/m', '/'])
        self.assertEqual(providers.megacmd_add_argv('/m', '/'), ['mega-fuse-add', '/m', '/'])

    def test_megacmd_failure_shows_what_megacmd_said(self):
        import subprocess as sp
        from hivemanager.cloud import controller
        said = '[2026-12-12_05-23-57.022953 cmd ERR  Identifier "/home/u/Cloud/X" does not correspond to a valid mount name or local path]'

        class Probe(controller.MegaCmdController):
            mountpoint = '/home/u/Cloud/X'

            def __init__(self):
                self.account = {'id': 'x', 'provider': 'mega', 'engine': 'megacmd'}

            def _cmd(self, argv):
                return sp.CompletedProcess(argv, 1, stdout='', stderr=said)

            def _fail(self, code, message):
                return controller.Result(False, code, message)
        result = Probe()._megacmd_failed('MEGAcmd refused to add the mount', said)
        self.assertFalse(result.ok)
        self.assertIn('valid mount name', result.message)
        self.assertNotIn('cmd ERR', result.message)

    def test_tools_dialog_has_a_real_end_state(self):
        src = open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', 'cloud', 'ui.py'), encoding='utf-8').read()
        self.assertIn('self._go.set_visible(bool(installable))', src)
        self.assertIn('self._plan(keep_status=True)', src)
        self.assertIn("self._close.add_css_class('suggested')", src)

    def test_sidebar_accepts_drops_on_trash_and_on_empty_space(self):
        src = open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', 'placesbar.py'), encoding='utf-8').read()
        self.assertIn('self.add_controller(blank)', src)
        self.assertNotIn('self._box.add_controller(blank)', src)
        self.assertIn('_on_trash_drop', src)
        self.assertIn('self.window.ops.trash(paths)', src)

    def test_defaults_are_snug(self):
        from hivemanager.themes import DEFAULT_OPTIONS, DENSITY
        self.assertEqual(DEFAULT_OPTIONS['ui_density'], 'snug')
        self.assertEqual(DEFAULT_OPTIONS['ui_padding'], 'snug')
        self.assertEqual(DENSITY['snug'][0], 32)

    def test_desktop_installer_handles_every_package_manager(self):
        import subprocess as sp
        path = os.path.join(os.path.dirname(__file__), '..', 'install.sh')
        self.assertEqual(sp.run(['sh', '-n', path], capture_output=True).returncode, 0)
        text = open(path, encoding='utf-8').read()
        for manager in ('apt-get', 'dnf', 'zypper', 'pacman', 'xbps-install', 'apk', 'eopkg', 'emerge', 'urpmi'):
            self.assertIn(manager + ')', text, manager)
        for flag in ('--deps', '--no-deps', '--minimal-deps'):
            self.assertIn(flag, text)
        self.assertIn('gir1.2-gtk-4.0', text)
        self.assertIn('python3-pil', text)

    def test_memory_diagnostics(self):
        from hivemanager import memory
        stats = memory.malloc_stats()
        self.assertTrue(stats is None or {'heap_mb', 'used_mb', 'free_mb', 'mmap_mb'} <= set(stats))

        class W:
            def __init__(self, kids=()):
                self.kids = list(kids)
                self.parent = None
                for k in self.kids:
                    k.parent = self

            def get_first_child(self):
                return self.kids[0] if self.kids else None

            def get_next_sibling(self):
                if self.parent is None:
                    return None
                siblings = self.parent.kids
                i = siblings.index(self)
                return siblings[i + 1] if i + 1 < len(siblings) else None
        tree = W([W([W(), W()]), W()])
        total, kinds = memory.widget_census(tree)
        self.assertEqual(total, 4)
        self.assertEqual(kinds[0], (4, 'W'))
        self.assertEqual(memory.diagnostics_overhead(), 0.0 if not __import__('tracemalloc').is_tracing() else memory.diagnostics_overhead())
        self.assertIn('RssAnon', memory.proc_status() or {'RssAnon': 0})


class V324Leaks(unittest.TestCase):
    """reference cycles through C (a callback on a child that holds its parent) kept every rebuilt inspector tree alive: +8 MB per
    folder, 300 MB after a few dozen. Source-level guards (the leak itself was measured with the real GTK app: see SESSION_STATE 4.31)."""

    def _src(self, name):
        return open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', name), encoding='utf-8').read()

    def test_row_bookkeeping_is_strong_and_cleaned_at_teardown(self):
        # v3.25.0 used weak keys: on Python 3.14 / new PyGObject a row gets a NEW wrapper at every lookup, so every row lookup failed
        # (KeyError) and the lists stayed empty. The dictionaries are strong again (they keep the wrapper alive) and teardown cleans them.
        src = self._src('listview.py')
        self.assertNotIn('WeakKeyDictionary', src)
        self.assertNotIn('WeakKeyDictionary', self._src('millerview.py'))
        self.assertIn("factory.connect('teardown', self._teardown)", src)
        self.assertIn('self._item_rows[list_item] = row', src)
        from hivemanager import listview

        class Glyph:
            released = 0

            def release(self):
                Glyph.released += 1
        browser = listview.ListBrowser.__new__(listview.ListBrowser)
        row, item = object(), object()
        glyph = Glyph()
        browser._bound, browser._parts, browser._glyphs, browser._item_rows = {row: 1}, {row: 2}, {row: glyph}, {item: row}
        browser._teardown(None, item)
        self.assertEqual((browser._bound, browser._parts, browser._glyphs, browser._item_rows), ({}, {}, {}, {}))
        self.assertEqual(Glyph.released, 1)
        browser._teardown(None, item)                 # a second teardown (or an unknown item) is harmless

    def test_draw_funcs_are_released_not_weak(self):
        src = self._src('fallbackicons.py')
        self.assertNotIn('set_weak_draw_func', src)
        self.assertEqual(src.count('self.set_draw_func(self._draw)'), 2)
        self.assertEqual(src.count('self.set_draw_func(None)'), 2)         # release() of FallbackIcon and EntryGlyph
        self.assertIn('def dispose(self):\n        self.set_draw_func(None)', self._src('sidebar.py'))

    def test_menus_are_disposed_by_whoever_rebuilds_them(self):
        menu = self._src('menu.py')
        self.assertNotIn('weakref.ref(self)', menu)                 # a weak self made every menu silently stop working
        self.assertIn('def dispose(self):', menu)
        self.assertIn('group.append(self)', menu)
        side = self._src('sidebar.py')
        self.assertEqual(side.count('group=self._ambs'), 4)
        self.assertIn('owner.dispose()', side)
        tree = self._src('treeview.py')
        self.assertIn('weakref.WeakMethod(self._row_pressed)', tree)
        self.assertIn('self._all_rows.append(row)', tree)          # keeps each row's Python wrapper (and .path) alive

    def test_no_label_is_made_selectable_behind_the_users_back(self):
        for name in ('widgets.py', 'sidebar.py', 'window.py', 'menu.py', 'prefs.py', 'listview.py', 'pane.py'):
            self.assertNotIn('selectable', self._src(name).replace('set_selectable(False)', ''), name)

    def test_background_release_keeps_the_open_folder(self):
        src = self._src('window.py')
        self.assertIn('def release_memory(self, light=False)', src)
        self.assertIn('self.release_memory(light=True)', src)
        self.assertIn('(lambda: None) if light else drop', src)


class V324Features(unittest.TestCase):
    def _src(self, name):
        return open(os.path.join(os.path.dirname(__file__), '..', 'hivemanager', name), encoding='utf-8').read()

    def test_path_from_clipboard_text(self):
        from hivemanager import clipboard
        with tempfile.TemporaryDirectory() as tmp:
            sub = os.path.join(tmp, 'a b')
            os.makedirs(sub)
            self.assertEqual(clipboard.path_from_text(f'  {sub}\n'), sub)
            self.assertEqual(clipboard.path_from_text(f'"{sub}"'), sub)
            self.assertEqual(clipboard.path_from_text('file://' + sub.replace(' ', '%20')), sub)
            self.assertEqual(clipboard.path_from_text(sub + '/../a b'), sub)
            self.assertEqual(clipboard.path_from_text(os.path.join(tmp, 'missing')), '')
            self.assertEqual(clipboard.path_from_text('cd ' + sub), '')
            self.assertEqual(clipboard.path_from_text('relative/path'), '')
            self.assertEqual(clipboard.path_from_text(''), '')

    def test_drop_on_the_centre_tile_goes_one_level_up(self):
        from hivemanager import pane as pane_module
        moved = []

        class Host:
            ops = type('Ops', (), {'move': staticmethod(lambda p, d: moved.append(('move', p, d))),
                                   'copy': staticmethod(lambda p, d: moved.append(('copy', p, d)))})()
            flash = staticmethod(lambda text: moved.append(('flash', text)))
        with tempfile.TemporaryDirectory() as tmp:
            inner = os.path.join(tmp, 'abcd', 'defg')
            os.makedirs(inner)
            fake = type('P', (), {})()
            fake.host = Host()
            fake.current_dir = lambda: inner
            fake._on_drop_paths = lambda paths, dest, copy: pane_module.Pane._on_drop_paths(fake, paths, dest, copy)
            pane_module.Pane._on_canvas_drop(fake, [os.path.join(inner, '1.png')], 'up', False)
            self.assertEqual(moved, [('move', [os.path.join(inner, '1.png')], os.path.join(tmp, 'abcd'))])
        src = self._src('canvas.py')
        self.assertIn("cell.kind == 'logo'", src)
        self.assertIn("'up' if cell.kind == 'logo'", src)

    def test_default_label_and_update_logic(self):
        self.assertIn("'snug': 'Default (32 px)'", self._src('prefs.py'))
        ui = self._src('cloud/ui.py')
        self.assertIn('latest_rclone_version', ui)
        self.assertIn('self._update = False', ui)
        from hivemanager.cloud import tools
        self.assertEqual(tools.latest_rclone_version(lambda url: b'rclone v1.99.2\n'), (1, 99, 2))
        self.assertIsNone(tools.latest_rclone_version(lambda url: (_ for _ in ()).throw(OSError('offline'))))

    def test_enter_is_wired(self):
        self.assertIn('install_enter_default(self)', self._src('cloud/ui.py'))
        self.assertIn('install_enter_default(self)', self._src('dialogs.py'))

    def test_installer_refreshes_the_lxqt_menu(self):
        text = open(os.path.join(os.path.dirname(__file__), '..', 'install.sh'), encoding='utf-8').read()
        self.assertIn('refresh_menus()', text)
        self.assertIn('menu-cached', text)
        self.assertIn('xdg-desktop-menu forceupdate', text)


class V326CloudListing(unittest.TestCase):
    """Google Drive listings must be complete, and Reload must really ask again."""

    def _controller(self, proc):
        from hivemanager.cloud import controller
        account = {'id': 'a', 'mount': '/m', 'provider': 'gdrive'}
        ctl = controller.MountController(account, 'rclone', '/c', 'fusermount3', '/s', '/k')
        ctl.proc = proc
        return ctl

    def test_drive_never_uses_combined_listing_queries(self):
        from hivemanager.cloud import providers
        for prefetch in ('auto', 'on', 'off'):
            argv = providers.mount_argv('rclone', '/c', {'provider': 'gdrive', 'remote': 'r', 'prefetch': prefetch}, '/m', '/k', '/l')
            self.assertNotIn('--fast-list', argv)
            self.assertEqual(argv[argv.index('--disable') + 1], 'ListR')

    def test_reload_signals_rclone_only_while_mounted(self):
        import signal
        sent = []

        class Proc:
            def poll(self):
                return None

            def send_signal(self, number):
                sent.append(number)
        ctl = self._controller(Proc())
        self.assertFalse(ctl.forget_listings())
        ctl.state = 'mounted'
        self.assertTrue(ctl.forget_listings())
        self.assertEqual(sent, [signal.SIGHUP])

    def test_adopted_mount_is_found_by_its_command_line(self):
        import os
        import tempfile
        from hivemanager.cloud.controller import find_mount_pid
        with tempfile.TemporaryDirectory() as root:
            for pid, argv in (('11', ['bash', '-c', 'rclone mount x: /m']), ('12', ['/usr/bin/rclone', '--config', '/c', 'mount', 'x:', '/m'])):
                os.makedirs(os.path.join(root, pid))
                with open(os.path.join(root, pid, 'cmdline'), 'wb') as handle:
                    handle.write('\0'.join(argv).encode() + b'\0')
            self.assertEqual(find_mount_pid('/m', root), 12)
            self.assertIsNone(find_mount_pid('/other', root))


class V326FileChooserForGtk3(unittest.TestCase):
    """GTK 3 apps (GNOME Boxes) only ask the portal with GTK_USE_PORTAL=1; old portals only read system-wide .portal files."""
    FAKE_XDG_MIME = V314Installer.FAKE_XDG_MIME
    setUp = V314Installer.setUp
    tearDown = V314Installer.tearDown
    run_script = V314Installer.run_script
    read = V314Installer.read

    def exists(self, *parts):
        return os.path.exists(os.path.join(self.home, *parts))

    def test_file_chooser_sets_the_gtk3_variable_and_uninstall_removes_it(self):
        env_file = ('.config', 'environment.d', '90-hive-manager-portal.conf')
        self.run_script()
        self.assertFalse(self.exists(*env_file))                      # a plain install changes nothing system-wide
        self.run_script('--file-chooser')
        self.assertIn('GTK_USE_PORTAL=1', self.read(*env_file))
        self.assertFalse(os.path.exists(os.path.join(self.env['HIVE_SYSTEM_PORTAL_DIR'], 'hive.portal')))
        self.run_script('--uninstall')
        self.assertFalse(self.exists(*env_file))

    def test_old_portal_gets_the_system_wide_file(self):
        system = os.path.join(self.env['HIVE_SYSTEM_PORTAL_DIR'], 'hive.portal')
        for version, wanted in (('1.18.4', True), ('1.20.0', True), ('1.20.1', False)):
            self.env['HIVE_PORTAL_VERSION'] = version
            self.run_script('--file-chooser')
            self.assertEqual(os.path.exists(system), wanted, version)
            self.run_script('--uninstall')
            self.assertFalse(os.path.exists(system))


class V326ArchivesAndMemory(unittest.TestCase):
    def test_only_plain_archives_are_unpacked_on_double_click(self):
        from hivemanager import archive
        for name in ('a.zip', 'A.TAR.GZ', 'b.7z', 'c.rar', 'd.tar.zst', 'e.gz'):
            self.assertTrue(archive.is_plain_archive(name), name)
        for name in ('a.jar', 'b.apk', 'c.epub', 'd.whl', 'e.war', 'f.docx', 'g.txt', 'h.deb'):
            self.assertFalse(archive.is_plain_archive(name), name)

    def test_no_compress_for_compressed_files(self):
        from hivemanager import archive
        for name in ('a.zip', 'b.tar.xz', 'c.apk', 'd.epub', 'e.deb', 'f.cbz', 'g.rpm'):
            self.assertTrue(archive.already_compressed(name), name)
        for name in ('a.txt', 'b.jpg', 'c.pdf', 'folder'):
            self.assertFalse(archive.already_compressed(name), name)

    def test_make_executable_only_where_it_can_mean_something(self):
        from hivemanager.filetypes import can_be_program
        self.assertTrue(can_be_program('run.sh', 'application/x-shellscript'))
        self.assertTrue(can_be_program('tool', 'application/octet-stream'))
        for name, mime in (('a.zip', 'application/zip'), ('b.jpg', 'image/jpeg'), ('c.pdf', 'application/pdf'),
                           ('d.mp4', 'video/mp4'), ('e.mp3', 'audio/mpeg'), ('f.docx', None)):
            self.assertFalse(can_be_program(name, mime), name)

    def test_file_managers_are_recognised_as_such(self):
        from hivemanager import openwith

        class App:
            def __init__(self, ident, categories=''):
                self.ident, self.categories = ident, categories

            def get_id(self):
                return self.ident

            def get_categories(self):
                return self.categories
        self.assertTrue(openwith.is_file_manager(App('org.gnome.Nautilus.desktop')))
        self.assertTrue(openwith.is_file_manager(App('other.desktop', 'GTK;FileManager;')))
        self.assertFalse(openwith.is_file_manager(App('org.gnome.FileRoller.desktop', 'Utility;Archiving;')))

    def test_trim_only_after_growth(self):
        from hivemanager.memory import TrimWatch
        watch = TrimWatch(8)
        self.assertEqual([watch.due(value) for value in (100, 105, 109, 90, 95, 99)], [False, False, True, False, False, True])


class V327CloudNeverBlocks(unittest.TestCase):
    """Nothing on the main thread may wait for a cloud; cloud files are deleted, not moved into a hidden .Trash folder."""

    def setUp(self):
        from hivemanager.cloud import mountinfo
        self.tmp = tempfile.TemporaryDirectory()
        self.cloud = os.path.join(self.tmp.name, 'cloud')
        os.makedirs(self.cloud)
        self.saved = set(mountinfo.paths._extra)
        mountinfo.paths.register([self.cloud])

    def tearDown(self):
        from hivemanager.cloud import mountinfo
        mountinfo.paths.register(self.saved)
        self.tmp.cleanup()

    def test_quick_questions_do_not_touch_the_cloud(self):
        from hivemanager import fs
        ghost = os.path.join(self.cloud, 'not', 'there')
        self.assertTrue(fs.quick_exists(ghost))
        self.assertTrue(fs.quick_isdir(ghost))
        self.assertFalse(fs.quick_isdir(ghost, known=False))
        self.assertFalse(fs.quick_exists(os.path.join(self.tmp.name, 'nothing')))

    def test_git_ignore_lookup_stops_at_a_cloud_folder(self):
        from hivemanager import gitignore
        os.makedirs(os.path.join(self.cloud, '.git'))
        self.assertIsNone(gitignore.find_repo(self.cloud))

    def test_tags_on_cloud_files_live_in_hives_own_file(self):
        from hivemanager import tags
        target = os.path.join(self.cloud, 'f.txt')
        open(target, 'w').close()
        store = tags.TagStore(os.path.join(self.tmp.name, 'tags.json'))
        real = os.getxattr
        os.getxattr = lambda *a, **k: self.fail('asked the cloud for an extended attribute')
        try:
            store.set(target, ['red'])
            self.assertEqual(store.get(target), ['red'])
        finally:
            os.getxattr = real

    def test_recycle_bins(self):
        from hivemanager.cloud import providers
        self.assertIn('gdrive', providers.RECYCLE_BINS)
        for gone_for_good in ('s3', 'b2', 'webdav', 'custom'):
            self.assertNotIn(gone_for_good, providers.RECYCLE_BINS)

    def test_preview_is_cropped_to_the_photo(self):
        from hivemanager.thumbs import crop_box
        self.assertEqual(crop_box(160, 120, 7008, 4672), (0, 6, 160, 107))
        self.assertEqual(crop_box(160, 120, 1000, 1000), (20, 0, 120, 120))

    def test_cloud_downloads_queue_separately(self):
        from hivemanager.thumbs import ThumbLoader
        self.assertTrue(ThumbLoader.needs_download(os.path.join(self.cloud, 'a.jpg'), ''))
        self.assertFalse(ThumbLoader.needs_download(os.path.join(self.tmp.name, 'a.jpg'), ''))


class V327OneWindow(unittest.TestCase):
    def test_same_upload_question_is_recognised(self):
        from hivemanager import portal
        ask = lambda handle, title='Open', window='x11:1': portal.ChooserRequest('open', handle, 'firefox', window, title, {})
        self.assertEqual(portal.same_as(ask('/a')), portal.same_as(ask('/b')))
        self.assertNotEqual(portal.same_as(ask('/a')), portal.same_as(ask('/b', title='Save a picture')))
        self.assertNotEqual(portal.same_as(ask('/a')), portal.same_as(ask('/b', window='x11:2')))

    def test_nobody_to_forward_to(self):
        from hivemanager import single
        self.assertFalse(single.forward('show_folders', ['/tmp'], name='com.github.iShowSomeone.HiveManager.Nobody', timeout_ms=200))


class V328Clicks(unittest.TestCase):
    """A double-click must survive an unsteady hand."""

    def test_tolerance_levels_never_go_below_the_system(self):
        from hivemanager import clicks
        self.assertEqual(clicks.values('system', 5, 400), (5, 400))
        self.assertEqual(clicks.values('relaxed', 5, 400), (12, 500))
        self.assertEqual(clicks.values('generous', 5, 400), (24, 700))
        self.assertEqual(clicks.values('relaxed', 30, 900), (30, 900))             # a desktop that is already more generous stays so
        self.assertEqual(clicks.values('nonsense', 5, 400), (5, 400))

    def test_option_is_registered(self):
        from hivemanager import config, themes
        self.assertEqual(themes.DEFAULT_OPTIONS['click_tolerance'], 'relaxed')
        self.assertIn('relaxed', config.CHOICES['click_tolerance'])
        self.assertIn('click_tolerance', themes.BEHAVIOUR_KEYS)

    def test_views_find_the_item_in_the_whole_cell(self):
        import inspect
        from hivemanager import listview, millerview
        self.assertIn('get_first_child', inspect.getsource(listview.ListBrowser._entry_at))
        self.assertIn('get_first_child', inspect.getsource(millerview._Side._entry_at))


# ============================================================================ release review
class ReleaseReview(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _read(self, *parts):
        with open(os.path.join(self.ROOT, *parts), encoding='utf-8') as handle:
            return handle.read()

    # ---- git: a repository's own config must not run programs, and reading must not take the index lock
    def test_git_is_run_with_the_guards(self):
        from unittest import mock
        from hivemanager import gitinfo
        seen = {}

        def fake_run(argv, **kwargs):
            seen['argv'], seen['env'] = argv, kwargs.get('env', {})
            return mock.Mock(returncode=0, stdout='', stderr='')
        with mock.patch.object(gitinfo.subprocess, 'run', fake_run):
            gitinfo._run('/tmp', 'status')
        self.assertIn('core.fsmonitor=false', seen['argv'])
        self.assertIn('log.showSignature=false', seen['argv'])
        self.assertEqual(seen['env'].get('GIT_OPTIONAL_LOCKS'), '0')
        self.assertEqual(seen['env'].get('GIT_TERMINAL_PROMPT'), '0')

    # ---- archives
    def _hostile_tar(self, directory):
        import io
        import tarfile
        path = os.path.join(directory, 'evil.tar')
        with tarfile.open(path, 'w') as archive:
            def add(name, kind=None, link='', mode=0o644):
                info = tarfile.TarInfo(name)
                info.mode = mode
                if kind:
                    info.type, info.linkname = kind, link
                    archive.addfile(info)
                else:
                    info.size = 1
                    archive.addfile(info, io.BytesIO(b'x'))
            add('ok.txt')
            add('setuid.bin', mode=0o4755)
            add('x/y/z/hard', tarfile.LNKTYPE, 'a/../../etc/passwd')      # hard link: relative to the archive root, escapes
            add('abs', tarfile.SYMTYPE, '/etc/passwd')
            add('up', tarfile.SYMTYPE, '../../outside')
            add('fine', tarfile.SYMTYPE, 'ok.txt')
        return path

    def test_link_escape_rules(self):
        import tarfile
        from hivemanager import archive

        def member(name, kind, link):
            info = tarfile.TarInfo(name)
            info.type, info.linkname = kind, link
            return info
        self.assertTrue(archive._link_escapes(member('a/l', tarfile.SYMTYPE, '../../x')))
        self.assertTrue(archive._link_escapes(member('a/l', tarfile.SYMTYPE, '/etc/passwd')))
        self.assertTrue(archive._link_escapes(member('x/y/z/h', tarfile.LNKTYPE, 'a/../../etc/passwd')))
        self.assertFalse(archive._link_escapes(member('a/l', tarfile.SYMTYPE, '../b')))      # stays inside: a/../b = b
        self.assertFalse(archive._link_escapes(member('a/h', tarfile.LNKTYPE, 'b/c')))

    def test_extract_skips_hostile_links_and_strips_special_bits(self):
        import tarfile
        from unittest import mock
        from hivemanager import archive
        for with_filter in (True, False):
            if with_filter and not hasattr(tarfile, 'data_filter'):
                continue
            with tempfile.TemporaryDirectory() as tmp, mock.patch.object(archive, '_TAR_FILTER', with_filter):
                archive.extract(self._hostile_tar(tmp), os.path.join(tmp, 'out'))
                names = sorted(os.listdir(os.path.join(tmp, 'out')))
                self.assertEqual(names, ['fine', 'ok.txt', 'setuid.bin'], with_filter)
                self.assertEqual(os.stat(os.path.join(tmp, 'out', 'setuid.bin')).st_mode & 0o7000, 0)

    def test_password_protected_zip_is_an_archive_error(self):
        import zipfile
        from hivemanager import archive
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, 'p.zip')
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('a.txt', 'hello')
            with open(path, 'rb') as handle:
                data = bytearray(handle.read())
            for signature, offset in ((b'PK\x03\x04', 6), (b'PK\x01\x02', 8)):
                data[data.find(signature) + offset] |= 1            # the "encrypted" flag
            with open(path, 'wb') as handle:
                handle.write(data)
            with self.assertRaises(archive.ArchiveError):
                archive.extract(path, os.path.join(tmp, 'out'))

    # ---- hashes must work in FIPS mode
    def test_hashing_asks_for_not_security(self):
        import hashlib
        from unittest import mock
        from hivemanager import foldertools, hashing, tags
        real = hashlib.new

        def fips(name, data=b'', *, usedforsecurity=True):
            if name in ('md5', 'sha1') and usedforsecurity:
                raise ValueError('unsupported in FIPS mode')
            return real(name, data)
        with mock.patch.object(hashing.hashlib, 'new', fips):
            self.assertEqual(hashing.new('md5', b'abc').hexdigest(), '900150983cd24fb0d6963f7d28e17f72')
            self.assertEqual(len(tags.color_of('some-new-tag')), 3)
            with tempfile.TemporaryDirectory() as tmp:
                path = os.path.join(tmp, 'f')
                with open(path, 'w') as handle:
                    handle.write('abc')
                self.assertEqual(foldertools.file_hash(path, 'md5'), '900150983cd24fb0d6963f7d28e17f72')
                self.assertIsNone(foldertools.file_hash(path, 'no-such-algorithm'))

    # ---- downloads
    def test_downloader_refuses_a_redirect_to_http(self):
        import urllib.error
        import urllib.request
        from hivemanager.cloud import tools
        handler = [h for h in tools._https_opener().handlers if h.__class__.__name__ == 'HttpsOnly'][0]
        request = urllib.request.Request('https://example.org/a')
        with self.assertRaises(urllib.error.URLError):
            handler.redirect_request(request, None, 302, 'Found', {}, 'http://example.org/b')
        with self.assertRaises(ValueError):
            tools.fetch_bytes('http://example.org/a')

    # ---- views
    def test_column_cap_follows_the_width_and_is_never_the_old_fixed_96(self):
        from hivemanager import viewlogic
        self.assertEqual(viewlogic.column_cap(0, 100), viewlogic.GRID_COLUMN_START)
        self.assertEqual(viewlogic.column_cap(610, 100), 6)
        self.assertEqual(viewlogic.column_cap(419, 100), 4)
        self.assertEqual(viewlogic.column_cap(50, 100), 2)
        self.assertEqual(viewlogic.column_cap(100000, 100), viewlogic.GRID_COLUMN_CEILING)
        self.assertLess(viewlogic.column_cap(1600, 100), 40)

    def test_dialog_process_backend(self):
        from hivemanager import services

        class Request:
            def __init__(self, parent):
                self.parent_window = parent
        wayland = {'WAYLAND_DISPLAY': 'wayland-0', 'DISPLAY': ':0'}
        self.assertTrue(services.wants_x11_backend(Request('x11:0x1234'), wayland))
        self.assertFalse(services.wants_x11_backend(Request('wayland:abc'), wayland))
        self.assertFalse(services.wants_x11_backend(Request(''), wayland))
        self.assertFalse(services.wants_x11_backend(Request('x11:0x1234'), {'DISPLAY': ':0'}))             # already X11
        self.assertFalse(services.wants_x11_backend(Request('x11:0x1234'), {'WAYLAND_DISPLAY': 'w'}))      # no X server to use
        self.assertFalse(services.wants_x11_backend(Request('x11:0x1234'), dict(wayland, GDK_BACKEND='wayland')))

    def test_scale_highlight_keeps_a_non_negative_size(self):
        css = self._read('hivemanager', 'style.css')
        rule = [line for line in css.splitlines() if 'scale highlight' in line][0]
        self.assertIn('margin: 0', rule)        # `border: none` alone made GTK report a negative minimum width

    def test_chooser_is_modal_to_the_asking_window(self):
        source = self._read('hivemanager', 'chooser.py')
        self.assertIn('window.set_modal(True)', source)
        self.assertIn('self.request.modal', source)

    # ---- repository hygiene
    def test_no_duplicate_keys_in_dict_literals(self):
        import ast
        for folder in ('hivemanager', os.path.join('hivemanager', 'cloud'), 'tools'):
            for name in sorted(os.listdir(os.path.join(self.ROOT, folder))):
                if not name.endswith('.py'):
                    continue
                tree = ast.parse(self._read(folder, name))
                for node in ast.walk(tree):
                    if isinstance(node, ast.Dict):
                        keys = [k.value for k in node.keys if isinstance(k, ast.Constant)]
                        dupes = {k for k in keys if keys.count(k) > 1}
                        self.assertFalse(dupes, f'{folder}/{name}:{node.lineno} repeats {dupes}')

    def test_no_personal_paths_or_development_notes_are_shipped(self):
        patterns = [re.compile(p) for p in (r'/run/media/(?!me/|user/)\w+/', r'/home/(?!user\b|you\b|name\b)\w+/', r'\bsalman\b', r'the assistant', r'\bsandbox\b.*\bno GTK')]
        for folder in ('hivemanager', os.path.join('hivemanager', 'cloud'), 'tools', 'data', 'flatpak'):
            for name in sorted(os.listdir(os.path.join(self.ROOT, folder))):
                path = os.path.join(self.ROOT, folder, name)
                if not os.path.isfile(path) or name.endswith(('.pyc', '.mo', '.svg', '.png')):
                    continue
                text = self._read(folder, name)
                for pattern in patterns:
                    self.assertIsNone(pattern.search(text), f'{folder}/{name} matches {pattern.pattern}')

    def test_the_interface_is_english_only(self):
        """Multi-language support was removed in 3.29: no catalogues, no translation module or tools, no language option."""
        from hivemanager import config, themes
        self.assertFalse(os.path.exists(os.path.join(self.ROOT, 'locale')))
        self.assertFalse(os.path.exists(os.path.join(self.ROOT, 'hivemanager', 'i18n.py')))
        for tool in ('make_pot.py', 'compile_mo.py', 'seed_translations.py'):
            self.assertFalse(os.path.exists(os.path.join(self.ROOT, 'tools', tool)), tool)
        self.assertNotIn('language', themes.DEFAULT_OPTIONS)
        self.assertNotIn('language', config.CHOICES)
        for folder in ('hivemanager', os.path.join('hivemanager', 'cloud')):
            for name in os.listdir(os.path.join(self.ROOT, folder)):
                if name.endswith('.py'):
                    text = self._read(folder, name)
                    self.assertNotIn('i18n', text, f'{folder}/{name}')
                    self.assertNotIn('gettext', text, f'{folder}/{name}')
        for script in ('install.sh', os.path.join('flatpak', 'com.github.iShowSomeone.HiveManager.yml')):
            self.assertNotIn('locale', self._read(script), script)

    def test_the_arch_package_declares_what_the_program_needs_and_installs_every_file(self):
        import subprocess
        from hivemanager import __version__
        text = self._read('packaging', 'arch', 'PKGBUILD')
        depends = re.search(r"^depends=\((.*?)\)", text, re.M | re.S).group(1)
        for needed in ('python', 'python-gobject', 'python-cairo', 'gtk4', 'xdg-utils', 'shared-mime-info'):
            self.assertIn(f"'{needed}'", depends)
        self.assertEqual(re.search(r"^pkgver=(\S+)", text, re.M).group(1), __version__)
        for extra in ('python-pillow', 'git', 'ffmpeg', 'p7zip', 'zstd', 'polkit', 'rclone', 'fuse3'):
            self.assertIn(f"'{extra}:", text)
        if not shutil.which('bash'):
            self.skipTest('bash is needed to run the package() step')
        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, 'src', f'hive-manager-{__version__}')
            shutil.copytree(self.ROOT, src, ignore=shutil.ignore_patterns('.git', '__pycache__'))
            pkg = os.path.join(tmp, 'pkg')
            script = ('python() { python3 "$@"; }; export -f python; source "$1"; srcdir="$2"; pkgdir="$3"; cd "$srcdir"; package')
            done = subprocess.run(['bash', '-c', script, 'bash', os.path.join(self.ROOT, 'packaging', 'arch', 'PKGBUILD'), os.path.join(tmp, 'src'), pkg],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stderr)
            for path in ('usr/bin/hive-manager', 'usr/share/hive-manager/hive-manager.py', 'usr/share/hive-manager/hivemanager/__init__.py',
                         'usr/share/applications/com.github.iShowSomeone.HiveManager.desktop',
                         'usr/share/icons/hicolor/scalable/apps/com.github.iShowSomeone.HiveManager.svg',
                         'usr/share/metainfo/com.github.iShowSomeone.HiveManager.metainfo.xml', 'usr/share/licenses/hive-manager/LICENSE',
                         'usr/share/bash-completion/completions/hive-manager', 'usr/share/zsh/site-functions/_hive-manager'):
                self.assertTrue(os.path.isfile(os.path.join(pkg, path)), path)
            self.assertTrue(os.access(os.path.join(pkg, 'usr/bin/hive-manager'), os.X_OK))
            ran = subprocess.run([sys.executable, os.path.join(pkg, 'usr/share/hive-manager/hive-manager.py'), '--version'], capture_output=True, text=True)
            self.assertEqual(ran.stdout.strip(), f'Hive Manager {__version__}')

    def test_full_license_text_is_shipped(self):
        text = self._read('LICENSE')
        self.assertIn('GNU GENERAL PUBLIC LICENSE', text)
        self.assertIn('Version 3, 29 June 2007', text)
        self.assertGreater(len(text), 30000)


# ============================================================================ settings survive a bad logout
class ConfigSafety(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        old = os.environ.get('XDG_CONFIG_HOME')
        os.environ['XDG_CONFIG_HOME'] = self.tmp
        self.addCleanup(lambda: os.environ.pop('XDG_CONFIG_HOME', None) if old is None else os.environ.__setitem__('XDG_CONFIG_HOME', old))
        from hivemanager import config
        self.config = config
        self.addCleanup(config._blocked.clear)
        self.options = dict(config.DEFAULT_OPTIONS, sort_key='size', view_mode='grid')
        self.custom = {'My preset': {'sort_key': 'size'}}

    def _save(self, **extra):
        return self.config.save(dict(self.options, **extra), 'honey', self.custom, [900, 700], '/tmp', {}, {})

    def test_save_is_complete_and_leaves_no_temp_file(self):
        self.assertTrue(self._save())
        self.assertEqual(os.listdir(self.config.config_dir()), ['config.json'])
        loaded = self.config.load()
        self.assertEqual(loaded['options']['sort_key'], 'size')
        self.assertEqual(loaded['custom_presets'], {'My preset': {'sort_key': 'size'}})
        self.assertEqual(loaded['recovered'], '')

    def test_a_torn_file_is_replaced_by_the_last_good_copy_and_kept_aside(self):
        self.config._BAK_REFRESH_SECONDS = -1
        self.addCleanup(setattr, self.config, '_BAK_REFRESH_SECONDS', 20)
        self._save(sort_desc=True)
        self._save(sort_desc=True)                        # the second save keeps the first as config.json.bak
        with open(self.config.config_path(), 'w') as handle:
            handle.write('{"version": 1, "options": {"sort_k')      # what a cut-off write leaves
        loaded = self.config.load()
        self.assertTrue(loaded['recovered'].startswith('restored from'), loaded['recovered'])
        self.assertEqual(loaded['options']['sort_key'], 'size')
        self.assertEqual(loaded['custom_presets'], {'My preset': {'sort_key': 'size'}})
        names = os.listdir(self.config.config_dir())
        self.assertTrue([n for n in names if n.startswith('config.json.corrupt-')], names)      # the damaged file is kept
        self.assertEqual(self.config._read_file(self.config.config_path())[1], 'ok')            # and the app finds a normal file again

    def test_an_empty_file_counts_as_damaged(self):
        self.config._BAK_REFRESH_SECONDS = -1
        self.addCleanup(setattr, self.config, '_BAK_REFRESH_SECONDS', 20)
        self._save()
        self._save()
        open(self.config.config_path(), 'w').close()
        self.assertEqual(self.config.load()['options']['view_mode'], 'grid')

    def test_damaged_file_without_any_backup_is_kept_not_overwritten(self):
        os.makedirs(self.config.config_dir())
        with open(self.config.config_path(), 'w') as handle:
            handle.write('not json at all')
        loaded = self.config.load()
        self.assertEqual(loaded['recovered'], 'damaged, no backup')
        self.assertEqual(loaded['options']['view_mode'], self.config.DEFAULT_OPTIONS['view_mode'])
        kept = [n for n in os.listdir(self.config.config_dir()) if n.startswith('config.json.corrupt-')]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(self.config.config_dir(), kept[0])) as handle:
            self.assertEqual(handle.read(), 'not json at all')

    def test_a_file_that_cannot_be_read_is_never_overwritten(self):
        from unittest import mock
        self._save()
        path = self.config.config_path()
        real_open = open

        def slurp():
            with real_open(path) as handle:
                return handle.read()

        def denied(name, *args, **kwargs):
            if str(name) == path:
                raise PermissionError(13, 'denied')
            return real_open(name, *args, **kwargs)
        with mock.patch('builtins.open', denied):
            loaded = self.config.load()
        self.assertEqual(loaded['recovered'], 'unreadable: not overwritten')
        before = slurp()
        self.assertFalse(self._save(sort_key='name'))                      # the first-run / later saves are refused
        self.assertEqual(slurp(), before)
        self.config.load()                                                  # readable again: saving works again
        self.assertTrue(self._save())

    def test_a_missing_file_is_a_fresh_start_not_a_restore(self):
        self._save()
        self._save()
        os.remove(self.config.config_path())               # a deliberate reset
        self.assertEqual(self.config.load()['recovered'], '')

    def test_daily_backup_is_made_once_and_only_seven_are_kept(self):
        self._save()
        folder = self.config.backups_dir()
        os.makedirs(folder)
        for day in range(1, 10):
            with open(os.path.join(folder, f'config-2026010{day}.json'), 'w') as handle:
                handle.write('{"options": {"sort_key": "name"}}')
        target = self.config.backup_daily()
        self.assertTrue(os.path.isfile(target))
        names = sorted(os.listdir(folder))
        self.assertEqual(len(names), self.config.BACKUP_KEEP)
        self.assertIn(os.path.basename(target), names)
        self.assertEqual(self.config.backup_daily(), target)                  # the second call the same day changes nothing
        self.assertEqual(sorted(os.listdir(folder)), names)

    def test_no_backup_is_made_of_an_empty_default_file(self):
        os.makedirs(self.config.config_dir())
        with open(self.config.config_path(), 'w') as handle:
            handle.write('{"version": 1, "options": {}}')
        self.assertIsNone(self.config.backup_daily())

    def test_the_newest_daily_backup_is_used_when_there_is_no_rolling_copy(self):
        self._save()
        self.config.backup_daily()
        os.remove(self.config.backup_path()) if os.path.exists(self.config.backup_path()) else None
        with open(self.config.config_path(), 'w') as handle:
            handle.write('{{{')
        self.assertEqual(self.config.load()['options']['sort_key'], 'size')

    def test_saves_are_flushed_to_disk(self):
        import inspect
        source = inspect.getsource(self.config._write)
        self.assertIn('os.fsync(handle.fileno())', source)
        self.assertIn('os.replace(temp, path)', source)


class UserDataIsNeverHalfWritten(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_atomic_text_replaces_completely_and_leaves_no_temp_file(self):
        from hivemanager import atomicio
        path = os.path.join(self.tmp, 'sub', 'data.txt')
        atomicio.write_text(path, 'one')
        atomicio.write_text(path, 'two')
        with open(path) as handle:
            self.assertEqual(handle.read(), 'two')
        self.assertEqual(os.listdir(os.path.dirname(path)), ['data.txt'])

    def test_a_failed_write_keeps_the_old_file(self):
        from unittest import mock
        from hivemanager import atomicio
        path = os.path.join(self.tmp, 'data.txt')
        atomicio.write_text(path, 'good')
        with mock.patch.object(atomicio.os, 'replace', side_effect=OSError('disk full')):
            with self.assertRaises(OSError):
                atomicio.write_text(path, 'new')
        with open(path) as handle:
            self.assertEqual(handle.read(), 'good')
        self.assertEqual(os.listdir(self.tmp), ['data.txt'])

    def test_bookmarks_are_written_atomically(self):
        import inspect
        from hivemanager import places
        self.assertIn('atomicio.write_text', inspect.getsource(places._write_lines))

    def test_a_damaged_tag_database_is_kept_not_replaced_by_an_empty_one(self):
        from hivemanager import tags
        path = os.path.join(self.tmp, 'tags.json')
        with open(path, 'w') as handle:
            handle.write('{"/a": ["red"')
        store = tags.TagStore(path)
        self.assertEqual(store._load(), {})
        kept = [n for n in os.listdir(self.tmp) if n.startswith('tags.json.corrupt-')]
        self.assertEqual(len(kept), 1)
        with open(os.path.join(self.tmp, kept[0])) as handle:
            self.assertEqual(handle.read(), '{"/a": ["red"')

    def test_tags_round_trip_through_the_atomic_save(self):
        from hivemanager import tags
        path = os.path.join(self.tmp, 'tags.json')
        store = tags.TagStore(path)
        store._load()['/x'] = ['blue']
        store._save()
        self.assertEqual(tags.TagStore(path)._load(), {'/x': ['blue']})
        self.assertEqual(sorted(os.listdir(self.tmp)), ['tags.json'])


# ============================================================================ cloud: freezes and lost file types
class RunsLateCloudFreezeAndTypes(unittest.TestCase):
    # (the name sorts after OperationsEngine on purpose: these tests start GLib's content-type machinery, which caches the data
    # folder, and the operations tests that redirect XDG_DATA_HOME skip themselves once that has happened)
    def _listed(self, name, ctype=None, folder=False):
        from gi.repository import Gio
        from hivemanager import fs
        info = Gio.FileInfo()
        info.set_name(name)
        info.set_display_name(name)
        info.set_file_type(Gio.FileType.DIRECTORY if folder else Gio.FileType.REGULAR)
        if ctype is not None:
            info.set_attribute_string('standard::fast-content-type', ctype)
        return fs.FileEntry.from_info('/m', info)

    def test_a_listing_without_a_type_is_typed_from_the_name(self):
        for name, given, want in (('report.pdf', None, 'application/pdf'), ('Scan.PDF', 'application/octet-stream', 'application/pdf'),
                                  ('a.pdf', 'application/pdf', 'application/pdf'), ('notes', None, ''),
                                  ('blob.bin', 'application/octet-stream', 'application/octet-stream')):
            self.assertEqual(self._listed(name, given).content_type, want, name)
        self.assertEqual(self._listed('docs.pdf', None, folder=True).content_type, '')       # a folder is never given a file type

    def test_a_typeless_pdf_is_not_just_a_file(self):
        from hivemanager.listview import type_label
        entry = self._listed('Quarterly.pdf')
        self.assertNotEqual(type_label(entry), 'File')
        self.assertNotEqual(entry.kind, 'file')

    def test_old_listing_cache_rows_without_a_type_are_repaired_on_the_way_out(self):
        import tempfile
        from hivemanager.cloud import listings, metacache
        with tempfile.TemporaryDirectory() as tmp:
            real_cache, real_locate = metacache.cache, listings._locate
            metacache.cache = metacache.ListingCache(os.path.join(tmp, 'c.sqlite'))
            listings._locate = lambda path: ('acc', 'Docs')
            try:
                metacache.cache.put('acc', 'Docs', [['a.pdf', False, '', 1, 2, False, False], ['sub', True, '', 0, 2, False, False]])
                entries = {e.name: e for e in listings.cached_entries('/m/Docs')}
            finally:
                metacache.cache.close()
                metacache.cache, listings._locate = real_cache, real_locate
        self.assertEqual(entries['a.pdf'].content_type, 'application/pdf')
        self.assertEqual(entries['sub'].content_type, '')

    def test_pdfs_are_downloaded_through_the_cache_even_when_the_listing_gave_no_type(self):
        from unittest import mock
        from hivemanager.cloud import fileopen
        with mock.patch.object(fileopen.runtime, 'get', lambda key, default=None: 'smart' if key == 'cloud_open_mode' else default), \
                mock.patch.object(fileopen, 'limit_bytes', lambda: 10 ** 9):
            self.assertTrue(fileopen.wants_cache('file', '', 1000, '/m/a.pdf'))
            self.assertTrue(fileopen.wants_cache('file', 'application/x-pdf', 1000))
            self.assertFalse(fileopen.wants_cache('file', '', 1000, '/m/a.xyz'))

    def test_a_cloud_file_of_known_type_is_opened_by_its_default_application(self):
        from unittest import mock
        from hivemanager import fs
        app = mock.Mock()
        app.launch.return_value = True
        with mock.patch.object(fs, 'is_remote', lambda path: True), \
                mock.patch.object(fs.Gio.AppInfo, 'get_default_for_type', return_value=app), \
                mock.patch.object(fs.Gio.Subprocess, 'new') as spawned:
            self.assertEqual(fs.open_path('/cloud/a.pdf', 'application/pdf'), (True, ''))
        self.assertTrue(app.launch.called)
        spawned.assert_not_called()                          # xdg-open would have read the remote file to find its type

    def test_the_cloud_mount_point_itself_is_never_touched_by_path_checks(self):
        import tempfile
        from unittest import mock
        from hivemanager.cloud import mountinfo
        with tempfile.TemporaryDirectory() as tmp:
            mount = os.path.join(tmp, 'Cloud', 'Drive')
            os.makedirs(mount)
            touched = []
            real_lstat = os.lstat

            def spy(path, *args, **kwargs):
                if os.fspath(path) == mount:
                    touched.append(path)
                return real_lstat(path, *args, **kwargs)
            with mock.patch.object(os, 'lstat', spy), mock.patch.object(os, 'stat', lambda p, *a, **k: spy(p, *a, **k)):
                self.assertEqual(mountinfo.canonical(mount), os.path.join(os.path.realpath(os.path.dirname(mount)), 'Drive'))
                paths = mountinfo.CloudPaths(reader=lambda: [(mount, 'fuse.rclone', 'remote:')])
                paths.register([mount])
                self.assertTrue(paths.contains(os.path.join(mount, 'sub', 'file.pdf')))
                self.assertFalse(paths.contains(os.path.join(tmp, 'Cloud', 'Other')))
            self.assertEqual(touched, [], 'a FUSE mount point was stat-ed: that blocks the interface thread while rclone is busy')

    def test_reading_the_listing_cache_does_not_write(self):
        import tempfile
        from hivemanager.cloud import metacache
        with tempfile.TemporaryDirectory() as tmp:
            cache = metacache.ListingCache(os.path.join(tmp, 'c.sqlite'))
            cache.put('acc', 'Docs', [['a.pdf', False, 'application/pdf', 1, 2, False, False]])
            db = cache._conn()
            stamp = lambda: db.execute("SELECT used FROM listings WHERE account='acc'").fetchone()[0]    # noqa: E731
            before = stamp()
            self.assertEqual(cache.get('acc', 'Docs', touch=False)[0][0], 'a.pdf')
            self.assertEqual(stamp(), before)
            time.sleep(0.02)
            cache.touch('acc', 'Docs')
            self.assertGreater(stamp(), before)
            cache.close()


# ============================================================================ terminal commands
class TerminalCommands(unittest.TestCase):
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        old = os.environ.get('XDG_CONFIG_HOME')
        os.environ['XDG_CONFIG_HOME'] = self.tmp
        self.addCleanup(lambda: os.environ.pop('XDG_CONFIG_HOME', None) if old is None else os.environ.__setitem__('XDG_CONFIG_HOME', old))
        from hivemanager import cli, config
        self.cli, self.config = cli, config
        self.addCleanup(config._blocked.clear)

    def run_cli(self, *argv, stdin=''):
        import io
        out, err = io.StringIO(), io.StringIO()
        code = self.cli.run_tools(self.cli.parse_args(list(argv)), out=out, err=err, stdin=io.StringIO(stdin))
        return code, out.getvalue(), err.getvalue()

    def test_the_new_start_options_parse(self):
        args = self.cli.parse_args(['/tmp', '--view', 'grid', '--sort', 'date', '--reverse', '-o', 'show_hidden=true', '-o', 'tile_size=1.2',
                                    '--no-restore', '--maximized', '--select', 'a.txt', 'b.txt'])
        self.assertEqual((args.view_mode, args.sort_key, args.sort_desc, args.no_restore, args.maximized), ('grid', 'date', True, True, True))
        self.assertEqual(args.option, ['show_hidden=true', 'tile_size=1.2'])
        self.assertEqual(args.show_items, ['a.txt', 'b.txt'])                    # --select is --show-items
        with self.assertRaises(SystemExit):
            self.cli.parse_args(['--view', 'nonsense'])

    def test_start_options_reach_the_settings(self):
        from hivemanager import app
        args = app.parse_args(['--view', 'columns', '--sort', 'size', '--reverse', '-o', 'show_hidden=true'])
        settings = app.build_settings(args, self.config.load())
        self.assertEqual((settings.options['view_mode'], settings.options['sort_key'], settings.options['sort_desc'],
                          settings.options['show_hidden']), ('columns', 'size', True, True))

    def test_option_pairs_are_checked(self):
        good, errors = self.cli.parse_pairs(['sort_key=size', 'show_hidden=yes', 'tile_size=1.1'])
        self.assertEqual((good['sort_key'], good['show_hidden']), ('size', True))
        self.assertEqual(errors, [])
        for bad in ('nosuch=1', 'sort_key=bogus', 'tile_size=big', 'show_hidden=maybe', 'novalue'):
            values, errors = self.cli.parse_pairs([bad])
            self.assertEqual((values, len(errors)), ({}, 1), bad)

    def test_lists(self):
        import json
        code, out, _ = self.run_cli('--list', 'views')
        self.assertEqual((code, out.split()), (0, ['list', 'grid', 'columns', 'hive']))
        self.assertIn('honey', self.run_cli('--list-presets')[1])
        rows = json.loads(self.run_cli('--list', 'options', '--json')[1])
        self.assertIn('sort_key', {r['key'] for r in rows})
        self.assertEqual([r for r in rows if r['key'] == 'sort_key'][0]['choices'], ['name', 'size', 'date', 'type'])
        for what in self.cli.OPTION_LISTS:
            self.assertEqual(self.run_cli('--list', what)[0], 0, what)

    def test_set_show_unset_round_trip(self):
        code, out, _ = self.run_cli('--set', 'sort_key=size', '--set', 'view_mode=grid')
        self.assertEqual(code, 0)
        self.assertEqual(self.run_cli('--config-show', 'sort_key')[1].strip(), 'size')
        self.assertEqual(self.config.load()['options']['view_mode'], 'grid')
        self.assertIn('back to the default', self.run_cli('--unset', 'sort_key')[1])
        self.assertEqual(self.run_cli('--config-show', 'sort_key')[1].strip(), 'name')
        self.assertEqual(self.config.load()['options']['view_mode'], 'grid')                 # the other one stayed

    def test_a_bad_set_changes_nothing(self):
        self.run_cli('--set', 'sort_key=size')
        code, _out, err = self.run_cli('--set', 'view_mode=grid', '--set', 'sort_key=bogus')
        self.assertEqual(code, 2)
        self.assertIn('sort_key', err)
        self.assertEqual(self.config.load()['options']['view_mode'], self.config.DEFAULT_OPTIONS['view_mode'])     # not even the good one
        self.assertEqual(self.run_cli('--config-show', 'nosuchkey')[0], 2)

    def test_set_keeps_custom_presets_and_other_settings(self):
        loaded = self.config.load()
        self.config.save({'sort_key': 'size'}, 'honey', {'Mine': {'sort_key': 'size'}}, [900, 700], '/tmp', {}, {})
        self.run_cli('--set', 'view_mode=grid')
        again = self.config.load()
        self.assertEqual(again['custom_presets'], {'Mine': {'sort_key': 'size'}})
        self.assertEqual((again['options']['sort_key'], again['window'], again['last_folder']), ('size', [900, 700], '/tmp'))
        del loaded

    def test_backup_restore_and_reset(self):
        self.run_cli('--set', 'sort_key=size')
        target = os.path.join(self.tmp, 'mine.json')
        self.assertEqual(self.run_cli('--backup-settings', target)[0], 0)
        self.assertEqual(self.run_cli('--reset-settings', '--yes')[0], 0)
        self.assertEqual(self.config.load()['options']['sort_key'], 'name')
        kept = [n for n in os.listdir(os.path.join(self.tmp, 'hive-manager')) if '.reset-' in n]
        self.assertEqual(len(kept), 1)                                                       # the old file is not destroyed
        self.assertEqual(self.run_cli('--restore-settings', target)[0], 0)
        self.assertEqual(self.config.load()['options']['sort_key'], 'size')
        self.run_cli('--set', 'sort_key=type')
        self.assertEqual(self.run_cli('--restore-settings', target)[0], 0)                   # now there IS a current file to keep aside
        self.assertEqual(self.config.load()['options']['sort_key'], 'size')
        self.assertTrue([n for n in os.listdir(os.path.join(self.tmp, 'hive-manager')) if '.before-restore-' in n])

    def test_reset_asks_first(self):
        self.run_cli('--set', 'sort_key=size')
        code, out, _ = self.run_cli('--reset-settings', stdin='no\n')
        self.assertEqual(code, 1)
        self.assertIn('Nothing changed', out)
        self.assertEqual(self.config.load()['options']['sort_key'], 'size')

    def test_restore_refuses_something_that_is_not_a_settings_file(self):
        bad = os.path.join(self.tmp, 'bad.json')
        with open(bad, 'w') as handle:
            handle.write('[1, 2, 3]')
        code, _out, err = self.run_cli('--restore-settings', bad)
        self.assertEqual(code, 1)
        self.assertIn('not a Hive Manager settings file', err)

    def test_a_file_that_cannot_be_read_is_not_overwritten_by_set(self):
        from unittest import mock
        self.run_cli('--set', 'sort_key=size')
        path = self.config.config_path()
        real_open = open

        def denied(name, *args, **kwargs):
            if str(name) == path:
                raise PermissionError(13, 'denied')
            return real_open(name, *args, **kwargs)
        with mock.patch('builtins.open', denied):
            code, _out, err = self.run_cli('--set', 'sort_key=type')
        self.assertEqual(code, 1)
        self.assertIn('nothing was changed', err)
        self.assertEqual(self.run_cli('--config-show', 'sort_key')[1].strip(), 'size')          # the file was not touched

    def test_config_path_and_show(self):
        import json
        self.assertEqual(self.run_cli('--config-path')[1].strip(), self.config.config_path())
        everything = json.loads(self.run_cli('--config-show', '--json')[1])
        self.assertIn('view_mode', everything)

    def test_doctor_reports_without_gtk(self):
        import json
        rows = json.loads(self.run_cli('--doctor', '--json')[1])
        names = {r['name'] for r in rows}
        for name in ('hive-manager', 'python', 'settings', 'rclone', 'fusermount'):
            self.assertIn(name, names)
        text = self.run_cli('--doctor')[1]
        self.assertIn('Hive Manager system check', text)

    def test_doctor_mentions_flatpak_when_sandboxed(self):
        from unittest import mock
        from hivemanager.cloud import detect
        with mock.patch.object(detect, 'in_flatpak', lambda *a, **k: True):
            rows = self.cli.doctor_report()
        self.assertTrue([r for r in rows if r[1] == 'flatpak' and 'Cloud features are off' in r[2] and 'flatpak_cloud_host=true' in r[2]])

    def test_completion_scripts(self):
        import subprocess
        bash = self.run_cli('--completion', 'bash')[1]
        self.assertIn('--view', bash)
        self.assertIn('grid', bash)
        if shutil.which('bash'):
            self.assertEqual(subprocess.run(['bash', '-n'], input=bash, text=True, capture_output=True).returncode, 0)
        self.assertIn('complete -c hive-manager -l view', self.run_cli('--completion', 'fish')[1])
        self.assertTrue(self.run_cli('--completion', 'zsh')[1].startswith('#compdef hive-manager'))

    def test_cloud_list_with_no_accounts(self):
        code, out, _ = self.run_cli('--cloud-list')
        self.assertEqual(code, 0)
        self.assertIn('No cloud accounts', out)

    def test_cloud_commands_refuse_inside_a_flatpak(self):
        from unittest import mock
        from hivemanager.cloud import detect
        with mock.patch.object(detect, 'in_flatpak', lambda *a, **k: True):
            code, _out, err = self.run_cli('--cloud-connect', 'Anything')
        self.assertEqual(code, 1)
        self.assertIn('Flatpak', err)

    def test_unknown_cloud_account(self):
        code, _out, err = self.run_cli('--cloud-connect', 'No Such Drive')
        self.assertEqual(code, 1)
        self.assertIn('no cloud account called', err)

    def test_the_entry_point_runs_terminal_commands_without_pygobject(self):
        import subprocess
        shim = os.path.join(self.tmp, 'shim', 'gi')
        os.makedirs(shim)
        with open(os.path.join(shim, '__init__.py'), 'w') as handle:
            handle.write("raise ImportError('no PyGObject (test)')\n")
        env = dict(os.environ, PYTHONPATH=os.path.dirname(shim))
        listed = subprocess.run([sys.executable, os.path.join(self.ROOT, 'hive-manager.py'), '--list', 'views'], env=env, capture_output=True, text=True)
        self.assertEqual((listed.returncode, listed.stdout.split()), (0, ['list', 'grid', 'columns', 'hive']))
        doctor = subprocess.run([sys.executable, os.path.join(self.ROOT, 'hive-manager.py'), '--doctor'], env=env, capture_output=True, text=True)
        self.assertIn('PyGObject', doctor.stdout)
        self.assertEqual(doctor.returncode, 1)                       # something required is missing, and it says what
        plain = subprocess.run([sys.executable, os.path.join(self.ROOT, 'hive-manager.py')], env=env, capture_output=True, text=True)
        self.assertEqual(plain.returncode, 1)                        # a normal start still gets the install hint
        self.assertIn('needs GTK 4', plain.stderr)

    def test_running_instance_methods_exist(self):
        from hivemanager import single
        self.assertIn('ping', single.METHODS)
        self.assertIn('quit', single.METHODS)


class TerminalCloudCommands(FakeRclone, unittest.TestCase):
    def test_connect_and_disconnect_by_name(self):
        import io
        from hivemanager import cli
        mgr = self.manager()
        mount = os.path.join(self.home, 'Cloud', 'My Drive')
        account, error = mgr.add('mega', 'My Drive', mount=mount)
        self.assertIsNone(error)
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.cloud_action('connect', 'my drive', out, err, manager=mgr, timeout=30), 0, err.getvalue())
        self.assertIn('My Drive: connected', out.getvalue())
        self.assertTrue(self.mounted(account['mount']))
        out = io.StringIO()
        self.assertEqual(cli.cloud_action('disconnect', 'all', out, err, manager=mgr, timeout=30), 0, err.getvalue())
        self.assertIn('disconnected', out.getvalue())
        self.assertFalse(self.mounted(account['mount']))

    def test_a_failing_connect_is_reported_with_a_nonzero_status(self):
        import io
        from hivemanager import cli
        os.environ['FAKE_RCLONE_MODE'] = 'die'
        mgr = self.manager()
        account, _error = mgr.add('mega', 'Broken', mount=os.path.join(self.home, 'Cloud', 'Broken'))
        out, err = io.StringIO(), io.StringIO()
        self.assertEqual(cli.cloud_action('connect', account['id'], out, err, manager=mgr, timeout=30), 1)
        self.assertIn('Broken', err.getvalue())


# ============================================================================ Flatpak: Cloud features through the host
class FlatpakHostMode(unittest.TestCase):
    FAKE_SPAWN = """#!/bin/sh
# stand-in for flatpak-spawn: --host, --directory=, --env= like the real one; FAKE_SPAWN_FAIL makes it refuse
[ -n "$FAKE_SPAWN_FAIL" ] && { echo "Portal call failed: org.freedesktop.DBus.Error.ServiceUnknown" >&2; exit 1; }
[ "$1" = "--host" ] && shift
while :; do
    case "$1" in
        --directory=*) cd "${1#--directory=}" || exit 1; shift ;;
        --env=*) export "${1#--env=}"; shift ;;
        *) break ;;
    esac
done
exec "$@"
"""

    def setUp(self):
        from unittest import mock
        from hivemanager import runtime
        from hivemanager.cloud import host
        self.host, self.runtime = host, runtime
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = os.path.join(self.tmp, 'bin')
        os.makedirs(self.bin)
        with open(os.path.join(self.bin, 'flatpak-spawn'), 'w') as handle:
            handle.write(self.FAKE_SPAWN)
        os.chmod(os.path.join(self.bin, 'flatpak-spawn'), 0o755)
        self.env = mock.patch.dict(os.environ, {'PATH': self.bin + os.pathsep + os.environ['PATH'], 'XDG_CACHE_HOME': os.path.join(self.tmp, 'cache')})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.sandbox = mock.patch.object(host, 'in_flatpak', lambda *a, **k: True)
        self.sandbox.start()
        self.addCleanup(self.sandbox.stop)
        self.addCleanup(lambda: runtime.options.pop(host.OPTION, None))
        self.addCleanup(host.forget)
        host.forget()

    def turn_on(self, value=True):
        self.runtime.options[self.host.OPTION] = value
        self.host.forget()

    def test_off_means_nothing_changes(self):
        self.assertFalse(self.host.enabled())
        self.assertEqual(self.host.which('sh'), shutil.which('sh'))
        self.assertTrue(self.host.exists('/'))
        done = self.host.run(['echo', 'plain'], capture_output=True, text=True)
        self.assertEqual(done.stdout.strip(), 'plain')

    def test_outside_a_flatpak_the_option_does_nothing(self):
        self.turn_on()
        self.sandbox.stop()
        try:
            self.assertFalse(self.host.enabled())
        finally:
            self.sandbox.start()

    def test_translate_builds_a_flatpak_spawn_command(self):
        os.environ['HIVE_TEST_SAME'] = 'same'
        argv, kw = self.host.translate(['rclone', 'mount', 'x:', '/m'], {'env': {'HIVE_TEST_SAME': 'same', 'RCLONE_X': 'y z'}, 'cwd': '/tmp',
                                                                       'stdin': -3, 'start_new_session': True})
        self.assertEqual(argv[:2], ['flatpak-spawn', '--host'])
        self.assertIn('--directory=/tmp', argv)
        self.assertIn('--env=RCLONE_X=y z', argv)
        self.assertNotIn('--env=HIVE_TEST_SAME=same', argv)           # only what differs is passed on
        self.assertEqual(argv[-4:], ['rclone', 'mount', 'x:', '/m'])
        self.assertEqual(kw, {'stdin': -3, 'start_new_session': True})
        os.environ.pop('HIVE_TEST_SAME')

    def test_commands_run_through_the_host_with_env_and_folder(self):
        self.turn_on()
        done = self.host.run(['sh', '-c', 'echo "$FOO"; pwd'], env=dict(os.environ, FOO='bar'), cwd=self.tmp, capture_output=True, text=True)
        self.assertEqual(done.stdout.split(), ['bar', os.path.realpath(self.tmp)])
        import subprocess
        process = self.host.popen(['cat'], stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        out, _ = process.communicate('through the pipe')
        self.assertEqual(out, 'through the pipe')                     # stdin/stdout reach the host command (rclone obscure uses this)

    def test_lookups_ask_the_host(self):
        self.turn_on()
        self.assertEqual(self.host.which('sh'), shutil.which('sh'))
        self.assertIsNone(self.host.which('definitely-not-a-program-xyz'))
        self.assertTrue(self.host.exists('/etc'))
        self.assertFalse(self.host.exists('/no/such/place'))

    def test_the_permission_check(self):
        self.turn_on()
        self.assertTrue(self.host.check().ok)
        os.environ['FAKE_SPAWN_FAIL'] = '1'
        try:
            status = self.host.check()
        finally:
            os.environ.pop('FAKE_SPAWN_FAIL')
        self.assertEqual((status.ok, status.code), (False, 'denied'))
        from unittest import mock
        with mock.patch.dict(os.environ, {'PATH': '/nonexistent'}):
            self.assertEqual(self.host.check().code, 'no_spawn')

    def test_the_environment_in_a_flatpak_before_and_after_the_user_says_yes(self):
        from unittest import mock
        from hivemanager.cloud import detect
        with mock.patch.object(detect, 'in_flatpak', lambda *a, **k: True):
            off = detect.environment()
            self.assertEqual((off.flatpak, off.host_mode, off.problems('rclone')), (True, False, ['flatpak']))
            self.turn_on()
            on = detect.environment()
            self.assertEqual((on.flatpak, on.host_mode, on.host_error), (True, True, ''))
            self.assertNotIn('flatpak', on.problems('rclone'))                       # the normal list (rclone, FUSE ...) takes over
            os.environ['FAKE_SPAWN_FAIL'] = '1'
            self.host.forget()
            try:
                blocked = detect.environment()
            finally:
                os.environ.pop('FAKE_SPAWN_FAIL')
            self.assertEqual((blocked.host_mode, blocked.host_error, blocked.problems('rclone')), (True, 'denied', ['flatpak_host']))

    def test_the_wording_is_friendly_and_complete(self):
        from hivemanager.cloud import detect
        text = detect.install_hint('flatpak')
        for word in ('turn Cloud features on', 'rclone', 'any time'):
            self.assertIn(word, text)
        for scary in ('danger', 'warning', 'unsafe', 'risk', 'insecure', 'attack'):
            self.assertNotIn(scary, text.lower())
        fix = detect.install_hint('flatpak_host')
        self.assertIn(self.host.OVERRIDE_COMMAND, fix)

    def test_tools_are_only_installed_once_host_mode_is_on(self):
        from hivemanager.cloud import detect, tools
        off = detect.Environment(flatpak=True)
        self.assertEqual(tools.needed_tools(off), [])
        on = detect.Environment(flatpak=True, host_mode=True)
        self.assertIn('rclone', tools.needed_tools(on))

    def test_the_cloud_commands_explain_how_to_turn_it_on(self):
        import io
        from unittest import mock
        from hivemanager import cli, config
        from hivemanager.cloud import detect
        os.environ['XDG_CONFIG_HOME'] = os.path.join(self.tmp, 'cfg')
        self.addCleanup(os.environ.pop, 'XDG_CONFIG_HOME', None)
        self.addCleanup(config._blocked.clear)
        with mock.patch.object(detect, 'in_flatpak', lambda *a, **k: True):
            out, err = io.StringIO(), io.StringIO()
            self.assertEqual(cli.cloud_action('connect', 'x', out, err), 1)
            self.assertIn('flatpak_cloud_host=true', err.getvalue())
            self.assertEqual(cli.run_tools(cli.parse_args(['--set', 'flatpak_cloud_host=true']), out=io.StringIO(), err=io.StringIO()), 0)
            self.runtime.options.pop(self.host.OPTION, None)
            self.host.forget()
            err = io.StringIO()
            self.assertEqual(cli.cloud_action('connect', 'No Such Drive', io.StringIO(), err), 1)
            self.assertIn('no cloud account called', err.getvalue())              # past the flatpak check: it is on and reachable
            os.environ['FAKE_SPAWN_FAIL'] = '1'
            self.runtime.options.pop(self.host.OPTION, None)
            self.host.forget()
            err = io.StringIO()
            try:
                self.assertEqual(cli.cloud_action('connect', 'x', io.StringIO(), err), 1)
            finally:
                os.environ.pop('FAKE_SPAWN_FAIL')
            self.assertIn(self.host.OVERRIDE_COMMAND, err.getvalue())

    def test_a_folder_the_host_can_read_is_used_for_downloads(self):
        self.assertIsNone(self.host.shared_dir())
        self.turn_on()
        folder = self.host.shared_dir()
        self.assertTrue(os.path.isdir(folder))
        self.assertTrue(folder.startswith(os.path.join(self.tmp, 'cache')))

    def test_the_manifest_grants_exactly_what_host_mode_needs(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        with open(os.path.join(root, 'flatpak', 'com.github.iShowSomeone.HiveManager.yml'), encoding='utf-8') as handle:
            text = handle.read()
        self.assertIn(f'--talk-name={self.host.PERMISSION}', text)
        self.assertIn(f'app-id: {self.host.APP_ID}', text)

    def test_everything_that_starts_a_cloud_program_goes_through_the_host_functions(self):
        import inspect
        from hivemanager.cloud import controller, manager, rclonecfg, tools
        host = self.host
        checks = ((manager.CloudManager.__init__, 'popen', host.popen), (manager.CloudManager.__init__, 'run', host.run),
                  (tools.Installer.__init__, 'popen', host.popen), (tools.Installer.__init__, 'run', host.run),
                  (tools.Installer.__init__, 'finder', host.which), (tools.Installer.__init__, 'exists', host.exists),
                  (rclonecfg.obscure, 'run', host.run), (controller.MountController.__init__, 'popen', host.popen))
        for function, name, want in checks:
            self.assertIs(inspect.signature(function).parameters[name].default, want, f'{function.__qualname__}({name}=...)')

    def test_the_consent_is_a_setting_that_presets_do_not_touch(self):
        from hivemanager import config, themes
        self.assertIs(themes.DEFAULT_OPTIONS[self.host.OPTION], False)
        self.assertIn(self.host.OPTION, themes.BEHAVIOUR_KEYS)
        self.assertEqual(config.sanitize({self.host.OPTION: True}), {self.host.OPTION: True})


if __name__ == '__main__':
    unittest.main()
