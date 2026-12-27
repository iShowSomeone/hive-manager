# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Diagnostics you can run on your own machine and paste back:
#   python3 hive-manager.py --bench [SECONDS] [FOLDER]   frame times for the GPU and the cairo renderer while panning
#   python3 hive-manager.py --selftest [FOLDER]          drives the app through its features and prints PASS / FAIL per step
# Both exit by themselves and never write your config file.

import math
import os
import time
import statistics
import sys
import tempfile

from gi.repository import Gdk, GLib



def _stats(samples):
    if not samples:
        return None
    frame = sorted(s[2] for s in samples)
    draw = [s[1] for s in samples]
    tick = [s[0] for s in samples]
    p95 = frame[min(len(frame) - 1, int(len(frame) * 0.95))]
    return {'frames': len(samples), 'fps': 1000.0 / statistics.mean(frame), 'frame_avg': statistics.mean(frame), 'frame_p95': p95,
            'frame_max': frame[-1], 'draw_avg': statistics.mean(draw), 'tick_avg': statistics.mean(tick)}


def run_bench(app, window, seconds):
    seconds = seconds or 5.0
    window.set_view_mode('hive')
    canvas = window.canvas
    results = {}
    phases = ['gpu', 'cairo']
    sys.stdout.write(f'Hive Manager {window.get_title()} benchmark: {seconds:g} s per renderer, {canvas.count()} tiles in '
                     f'{window.location}\n')

    def start_phase(index):
        if index >= len(phases):
            return finish()
        name = phases[index]
        canvas.set_renderer(name)
        canvas.samples = []
        state = {'t': 0.0}

        def step():
            state['t'] += 0.016
            radius = canvas._max_pan * 0.5
            canvas._pan_t = [math.cos(state['t'] * 1.3) * radius, math.sin(state['t'] * 1.7) * radius]
            canvas._wake()
            if state['t'] >= seconds:
                results[name + (' (fell back to cairo)' if canvas.renderer_name != name else '')] = _stats(canvas.samples)
                canvas.samples = None
                start_phase(index + 1)
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE

        GLib.timeout_add(16, step)

    def finish():
        for name, st in results.items():
            if st is None:
                sys.stdout.write(f'{name:>10}: no frames were drawn (is the window visible?)\n')
                continue
            sys.stdout.write(f'{name:>10}: {st["fps"]:5.1f} fps  frame avg {st["frame_avg"]:5.1f} ms  p95 {st["frame_p95"]:5.1f} ms  '
                             f'max {st["frame_max"]:5.1f} ms  | draw {st["draw_avg"]:4.1f} ms  tick {st["tick_avg"]:4.1f} ms  ({st["frames"]} frames)\n')
        sys.stdout.flush()
        app.quit()

    start_phase(0)


def _check_modal_on_x11(app):
    """On an X11 display: a chooser opened for a foreign window becomes its transient AND modal (the Open dialog of other toolkits).
    Nothing to check on Wayland (the compositor decides there) or without Xlib."""
    import ctypes
    import ctypes.util
    from . import portal
    from .chooser import GdkX11
    name = ctypes.util.find_library('X11')
    from gi.repository import Gdk
    if not name or GdkX11 is None or not isinstance(Gdk.Display.get_default(), GdkX11.X11Display):
        return
    xlib = ctypes.CDLL(name)
    xlib.XOpenDisplay.restype = ctypes.c_void_p
    xlib.XOpenDisplay.argtypes = [ctypes.c_char_p]
    xlib.XDefaultRootWindow.restype = ctypes.c_ulong
    xlib.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
    xlib.XCreateSimpleWindow.restype = ctypes.c_ulong
    xlib.XCreateSimpleWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong] + [ctypes.c_int] * 2 + [ctypes.c_uint] * 3 + [ctypes.c_ulong] * 2
    xlib.XGetTransientForHint.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong)]
    xlib.XDestroyWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    xlib.XCloseDisplay.argtypes = [ctypes.c_void_p]
    display = xlib.XOpenDisplay(None)
    foreign = xlib.XCreateSimpleWindow(display, xlib.XDefaultRootWindow(display), 0, 0, 200, 100, 0, 0, 0)
    try:
        request = portal.parse_request('OpenFile', '/selftest2', 'selftest', 'x11:0x%x' % foreign, 'Selftest modal', {})
        session = app.open_chooser(request, lambda response, results: None)
        win = session.window
        win.realize()
        parent = ctypes.c_ulong(0)
        found = xlib.XGetTransientForHint(display, int(win.get_surface().get_xid()), ctypes.byref(parent))
        assert found and parent.value == foreign, 'the chooser is not a transient of the window that asked'
        assert win.get_modal(), 'the chooser is not modal to the window that asked'
        session.cancel()
    finally:
        xlib.XDestroyWindow(display, foreign)
        xlib.XCloseDisplay(display)


def run_selftest(app, window):
    """
    Drive the app through its features and print PASS / FAIL per step. A step may return (ready, check): the runner waits
    (up to 6 s) until ready() is true and then calls check(); one failing step never hides the others.
    """
    if not __debug__:            # the steps check themselves with `assert`; python -O removes those and every step would "pass"
        sys.stdout.write('selftest: refusing to run under python -O (assertions are disabled, so nothing would be checked)\n')
        app.quit()
        return
    report = []
    work = tempfile.mkdtemp(prefix='hive-selftest-')
    for name in ('alpha.txt', 'beta.png', 'gamma.mp3', 'delta.txt'):
        with open(os.path.join(work, name), 'w') as handle:
            handle.write('x' * 100)
    os.mkdir(os.path.join(work, 'folder'))
    with open(os.path.join(work, 'folder', 'inner.txt'), 'w') as handle:
        handle.write('hello\n' * 5)
    steps = []
    pane = lambda: window.active   # noqa: E731
    canvas = lambda: window.active.canvas   # noqa: E731

    def step(label):
        def decorate(fn):
            steps.append((label, fn))
            return fn
        return decorate

    def entry(name):
        return next(e for e in pane()._view_entries() if e.name == name)

    @step('open a temp folder')
    def _():
        pane().navigate(work)
        return (lambda: pane().location == work and canvas().count() == 5, lambda: None)

    @step('list view is showing the files')
    def _():
        window.set_view_mode('list')
        return (lambda: canvas().renderer_name == 'list' and canvas().count() >= 4, lambda: None)

    @step('list view lists every file')
    def _():
        assert canvas().renderer_name == 'list', canvas().renderer_name
        assert len(canvas().shown_entries()) >= 4

    @step('grid view shows a tile per file')
    def _():
        window.set_view_mode('grid')
        return (lambda: canvas().renderer_name == 'grid' and canvas().count() == 5 and len(canvas()._bound) >= 4, lambda: None)

    @step('grid view: drawn Hive icons by default')
    def _():
        view = canvas()
        assert view.options.get('file_icons', 'hive') == 'hive'
        assert all(glyph.get_visible() for tile, glyph in view._glyphs.items() if tile in view._bound), 'a tile is not using the drawn icon'

    @step('grid view: arrow keys move over rows and columns')
    def _():
        from .viewlogic import grid_move
        view = canvas()
        view.clear_selection()
        view.on_key(Gdk.KEY_Right, 0)
        view.on_key(Gdk.KEY_Right, 0)
        shown = view.shown_entries()
        assert view.selected_entries() == [shown[1]], [e.name for e in view.selected_entries()]
        columns = view.columns()
        view.on_key(Gdk.KEY_Down, 0)
        want = grid_move(1, 'down', columns, len(shown))
        assert view.selected_entries() == [shown[want]], (columns, want, [e.name for e in view.selected_entries()])
        view.on_key(Gdk.KEY_Left, 0)
        assert view.selected_entries(), 'Left lost the selection'

    @step('grid view: a file drag starts on the tile, a rubber band in the empty part of the cell')
    def _():
        view = canvas()
        view.clear_selection()
        row = next(t for t in view._bound if t.get_mapped())
        entry = view._bound[row].entry
        found, cell = row.get_parent().compute_bounds(view.view)
        found, tile = row.compute_bounds(view.view)
        centre = (tile.get_x() + tile.get_width() / 2, tile.get_y() + tile.get_height() / 2)
        assert view._drag_entry_at(*centre) is entry, 'a press on the tile must start a file drag'
        far = view.DRAG_SLACK + 6
        spare = cell.get_width() - tile.get_width()
        if spare > 2 * far + 4:                      # the cell is wider than the tile: its empty edge is rubber-band territory
            edge = (cell.get_x() + 3, tile.get_y() + tile.get_height() / 2)
            assert view._entry_at(*edge) is entry, 'a click there still belongs to the item'
            assert view._drag_entry_at(*edge) is None, 'a press in the empty part of the cell must not grab the file'
            view._select_entries([entry])
            assert view._drag_entry_at(*edge) is entry, 'an already selected item can be dragged from anywhere in its cell'
            view.clear_selection()

    @step('grid view: zoom changes the tile size')
    def _():
        from . import viewlogic
        view = canvas()
        before = view.metrics()
        view.zoom_by(1)
        after = view.metrics()
        assert after[0] > before[0] or before[0] == viewlogic.GRID_ICON_PX['huge'], (before, after)
        view.set_zoom('medium')

    @step('columns view shows the way here as columns')
    def _():
        window.set_view_mode('columns')
        from .viewlogic import miller_chain
        want = len(miller_chain(work)) - 1
        return (lambda: canvas().renderer_name == 'columns' and canvas().count() == 5 and len(canvas()._sides) == want
                and all(side.entries for side in canvas()._sides), lambda: None)

    @step('columns view: a selected folder opens its column')
    def _():
        canvas().select_paths([os.path.join(work, 'folder')])
        return (lambda: canvas()._tail_side is not None and [e.name for e in canvas()._tail_side.entries] == ['inner.txt'], lambda: None)

    @step('columns view: a selected file adds no column (the inspector shows it)')
    def _():
        canvas().select_paths([os.path.join(work, 'alpha.txt')])
        return (lambda: canvas()._tail_side is None and canvas().tail_box.get_first_child() is None, lambda: None)

    @step('columns view: Right enters the folder, Left comes back')
    def _():
        canvas().select_paths([os.path.join(work, 'folder')])
        canvas().on_key(Gdk.KEY_Right, 0)
        inner = os.path.join(work, 'folder')
        return (lambda: pane().location == inner and [e.name for e in canvas().selected_entries()] == ['inner.txt'], lambda: None)

    @step('columns view: Left goes back to the parent')
    def _():
        canvas().on_key(Gdk.KEY_Left, 0)
        return (lambda: pane().location == work and canvas().count() == 5, lambda: None)

    @step('deep search: the bar finds a file in a subfolder')
    def _():
        pane().open_search(deep=True)
        canvas().set_query('inner')
        return (lambda: pane().deep and pane().search_bar.is_open() and any(e.name == 'inner.txt' for e in canvas().shown_entries()), lambda: None)

    @step('deep search: filters narrow the results')
    def _():
        pane().set_search_option(kind='image')
        canvas().set_query('')
        return (lambda: pane().deep and not any(e.name == 'inner.txt' for e in canvas().shown_entries()), lambda: None)

    @step('deep search: Esc closes the bar and restores the folder')
    def _():
        pane().close_search()
        return (lambda: not pane().deep and not pane().search_bar.is_open() and canvas().count() == 5, lambda: None)

    @step('switch to the honeycomb view')
    def _():
        window.set_view_mode('hive')
        return (lambda: canvas().renderer_name != 'list' and canvas().count() == 5, lambda: None)

    @step('renderer is working')
    def _():
        assert canvas().renderer_name in ('gpu', 'cairo')
        report.append(('info', f'renderer in use: {canvas().renderer_name}' + (f' (GPU failed: {canvas().fallback_reason})' if canvas().fallback_reason else '')))

    @step('type-to-search filters')
    def _():
        canvas().on_key(ord('a'), 0)
        canvas().on_key(ord('l'), 0)
        assert canvas().query == 'al', canvas().query
        assert len(canvas().shown_entries()) == 1, len(canvas().shown_entries())
        canvas().set_query('')

    @step('inspector: folder (current location)')
    def _():
        window.inspector.update(pane(), now=True)
        assert window.inspector._body.get_first_child() is not None

    @step('inspector: a file')
    def _():
        canvas().select_paths([entry('alpha.txt').path])
        window.inspector.update(pane(), now=True)
        assert window.inspector._body.get_first_child() is not None

    @step('inspector: a folder with tree')
    def _():
        canvas().select_paths([entry('folder').path])
        window.inspector.update(pane(), now=True)
        assert window.inspector._tree is not None

    @step('inspector: several items')
    def _():
        canvas().select_all()
        window.inspector.update(pane(), now=True)

    @step('copy tree text for the folder')
    def _():
        window.inspector._tree.expand_all(1)
        text = window.inspector._tree.visible_text('ascii')
        assert 'inner.txt' in text, text

    @step('select all / copy / paste (keep both)')
    def _():
        canvas().select_all()
        window.ops._ask_conflict = lambda src, dst, is_dir, respond: respond('keep', True)
        pane().copy_selection(False)
        pane().paste()
        return (lambda: not window.ops.active and any('(copy)' in e.name for e in canvas().shown_entries()), lambda: None)

    @step('new folder, then undo')
    def _():
        pane().new_item(True)
        return (lambda: os.path.isdir(os.path.join(work, 'New Folder')) and window.ops.can_undo() and not window.ops.active, window.undo)

    @step('compress then extract')
    def _():
        window.ops.compress([os.path.join(work, 'folder')], os.path.join(work, 'folder.zip'), 'zip')
        return (lambda: os.path.exists(os.path.join(work, 'folder.zip')) and not window.ops.active,
                lambda: window.ops.extract(os.path.join(work, 'folder.zip')))

    @step('extracted folder exists')
    def _():
        return (lambda: os.path.isfile(os.path.join(work, 'folder (copy)', 'inner.txt')) and not os.path.exists(os.path.join(work, 'folder (copy)', 'folder'))
                and not window.ops.active, lambda: None)

    @step('batch rename (preview + apply)')
    def _():
        from . import batchrename
        names = ['alpha.txt', 'delta.txt']
        new, problems = batchrename.compute(names, batchrename.Rules(prefix='x_'), os.listdir(work))
        assert not problems and new == ['x_alpha.txt', 'x_delta.txt'], (new, problems)
        window.ops.batch_rename(batchrename.plan_moves(work, names, new))
        return (lambda: os.path.exists(os.path.join(work, 'x_alpha.txt')) and not window.ops.active, lambda: None)

    @step('tags toggle and show')
    def _():
        path = os.path.join(work, 'x_alpha.txt')
        window.tag_store.toggle([path], 'red')
        window.tags_changed([path])
        return (lambda: pane()._tags_map.get(path) == ['red'], lambda: None)

    @step('places view (with network entries)')
    def _():
        from .places import PLACES_LOCATION
        pane().navigate(PLACES_LOCATION)
        return (lambda: pane().kind == 'places' and canvas().count() >= 3, lambda: None)

    @step('inspector: a place')
    def _():
        canvas().select_paths([pane().raw_entries()[0].path])
        window.inspector.update(pane(), now=True)

    @step('trash view')
    def _():
        from .places import TRASH_LOCATION
        pane().navigate(TRASH_LOCATION)
        return (lambda: pane().kind == 'trash', lambda: window.inspector.update(pane(), now=True))

    @step('back to the folder')
    def _():
        pane().navigate(work)
        return (lambda: pane().kind == 'dir' and pane().location == work, lambda: None)

    @step('context menus build')
    def _():
        e = entry('beta.png')
        actions = pane().context_actions(e, [e])
        assert any(a[0] == 'Compress…' for a in actions)
        assert pane().context_actions(None, [])

    @step('tabs: open, switch, close')
    def _():
        window.add_tab(work)
        assert len(window.tabs) == 2
        window.cycle_tab(1)
        window.close_tab(window.tabs[1])
        assert len(window.tabs) == 1

    @step('fallback icons paint on a real surface')
    def _():
        # Every drawn fallback must put pixels on a REAL cairo surface (the unit tests only see a fake one), and the
        # report says which of the app's icons THIS system's icon theme is missing (those are the ones the drawings replace)
        import cairo
        from . import fallbackicons as F
        blank = []
        for key in F.GLYPHS:
            surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, 32, 32)
            F.draw_glyph(cairo.Context(surface), key, 32, (1.0, 1.0, 1.0, 1.0))
            surface.flush()
            if not any(bytes(surface.get_data())):
                blank.append(key)
        assert not blank, 'glyphs that paint nothing: ' + ', '.join(blank)
        names = F.all_icon_names()
        lacking = [n for n in names if not F.theme_has(n)]
        print(f'[selftest] icon theme has {len(names) - len(lacking)} of {len(names)} icons the app uses; '
              f'{len(lacking)} would be drawn instead' + (': ' + ', '.join(lacking[:12]) if lacking else ''))
        assert isinstance(F.icon('no-such-icon-symbolic', 16), F.FallbackIcon) or F.mode() == 'never'

    @step('resource plan, F-key bar and optional tools')
    def _():
        # what this machine gets (profile / cache / workers), that the F-key bar really toggles, and which optional helpers exist
        from . import externalthumbs, resources, thumbs
        print('[selftest] ' + resources.describe(window.options))
        print(f'[selftest] pillow={thumbs.pillow_available()} pdftoppm={externalthumbs.tool("pdftoppm") is not None} '
              f'video_tool={(externalthumbs.video_tool() or ("none",))[0]} thumb_workers={thumbs.worker_count()}')
        before = window.options.get('fkey_bar', False)
        window.options['fkey_bar'] = True
        window.apply_behaviour('fkey_bar')
        assert window.fbar.get_visible(), 'F-key bar did not appear'
        window.options['fkey_bar'] = False
        window.apply_behaviour('fkey_bar')
        assert not window.fbar.get_visible(), 'F-key bar did not hide'
        window.options['fkey_bar'] = before
        window.apply_behaviour('fkey_bar')

    @step('file chooser mode builds, filters and cancels')
    def _():
        # the window as another application's Open dialog (the portal backend uses exactly this path)
        from . import portal
        answers = []
        request = portal.parse_request('OpenFile', '/selftest', 'selftest', '', 'Selftest chooser', {'multiple': True, 'filters': [('Images', [(0, '*.png')]), ('All', [])]})
        session = app.open_chooser(request, lambda response, results: answers.append(response))
        chooser_window = session.window
        assert chooser_window is not None and chooser_window.chooser_bar is not None, 'no chooser bar'
        assert chooser_window.get_title() == 'Selftest chooser', chooser_window.get_title()
        session.set_filter_index(1)
        session.cancel()
        assert answers == [portal.RESPONSE_CANCELLED], answers
        _check_modal_on_x11(app)
        print(f'[selftest] captions: text scale {getattr(window.canvas, "text_scale", "n/a")} (GTK scale factor {window.get_scale_factor()})')

    @step('split view on and off')
    def _():
        window.toggle_split()
        assert len(window.active_tab.panes) == 2
        window.switch_pane()
        window.toggle_split()
        assert len(window.active_tab.panes) == 1

    @step('inspector closes')
    def _():
        if window.inspector.get_visible():
            window.toggle_sidebar()
        return (lambda: not window.inspector.get_visible() and not window._sidebar_anim, lambda: None)

    @step('inspector opens and stays open')
    def _():
        # the slide animation used to trip the "dragged shut -> collapse" rule, so the inspector closed again at once.
        # Runs with the user's real animation settings; waits for the slide AND half a second more before judging.
        window.toggle_sidebar()
        polls = {'n': 0}

        def settled():
            if window._sidebar_anim:
                return False
            polls['n'] += 1
            return polls['n'] >= 5

        def check():
            width, position = window.body.get_width(), window.body.get_position()
            assert window.inspector.get_visible(), 'the inspector closed itself again'
            assert window.inspector.get_opacity() > 0.95, f'inspector opacity {window.inspector.get_opacity():.2f}'
            assert width < 400 or width - position >= 150, f'inspector too narrow (body {width}, divider {position})'
        return (settled, check)

    @step('sidebar toggles')
    def _():
        window.toggle_sidebar()
        window.toggle_sidebar()

    @step('properties window opens')
    def _():
        pane().show_properties([entry('beta.png')])

    @step('preferences opens; every preset applies')
    def _():
        from .presets import PRESETS
        window.show_preferences()
        for pid in PRESETS:
            window.apply_preset(pid)
        window.apply_preset('honey')
        window.app.apply_look_all()

    @step('switch renderer both ways')
    def _():
        canvas().set_renderer('cairo')
        canvas().set_renderer('gpu')

    @step('back to the list view; column header sorts')
    def _():
        window.set_view_mode('list')
        window.sort_by('size')
        assert window.active.sort_spec()[0] == 'size'
        window.sort_by('size')
        assert window.active.sort_spec()[1] is True
        window.sort_by('name')
        assert window.active.sort_spec()[1] is False

    @step('places sidebar toggles')
    def _():
        window.toggle_places()
        window.toggle_places()

    @step('custom colours and interface options apply')
    def _():
        for key, value in (('accent_color', '#ff8800'), ('text_color', '#eeeeee'), ('surface_color', '#222233'),
                           ('backdrop_color', '#101018'), ('ui_radius', 4), ('ui_font_size', 15), ('ui_density', 'spacious')):
            window.options[key] = value
        window.apply_look()
        window.app.apply_look_all()
        for key in ('accent_color', 'text_color', 'surface_color', 'backdrop_color'):
            window.options[key] = ''
        window.options.update(ui_radius=10, ui_font_size=13, ui_density='comfortable')
        window.apply_look()
        window.app.apply_look_all()

    @step('per-element colours, gradient surface and window outline apply')
    def _():
        window.options.update(sidebar_color='#442244', toolbar_color='#224422', status_color='#222244', list_color='#101010', inspector_color='#333322',
                              menu_color='#223333', selection_color='#ff00aa', hover_color='#00aaff', line_color='#ff0000', muted_color='#aaaaaa',
                              surface_mode='gradient', surface_gradient='diagonal', menu_opacity=0.8, bars_opacity=0.9, window_border='accent')
        window.apply_look()
        window.app.apply_look_all()
        for mode in ('glass', 'theme', 'solid'):
            window.options['surface_mode'] = mode
            window.apply_look()
        for key in ('sidebar_color', 'toolbar_color', 'status_color', 'list_color', 'inspector_color', 'menu_color', 'selection_color',
                    'hover_color', 'line_color', 'muted_color'):
            window.options[key] = ''
        window.options.update(surface_mode='solid', menu_opacity=1.0, bars_opacity=1.0, window_border='none')
        window.apply_look()
        window.app.apply_look_all()

    @step('every row of a long list gets the entrance animation')
    def _():
        big = os.path.join(work, 'many')
        os.makedirs(big, exist_ok=True)
        for number in range(60):
            open(os.path.join(big, 'f%02d.txt' % number), 'w').close()
        window.set_view_mode('list')
        pane().navigate(big)

        def ready():
            return pane().location == big and canvas().count() == 60 and len(canvas()._bound) >= 5

        def check():
            from . import animations as A
            tall = [row for row in canvas()._bound if row.get_height() > 0]
            assert tall, 'no rows were bound'
            assert A.intro_step(55) == A.ROW_MAX - 1 and A.intro_step(0) == 0
            pane().navigate(work)
        return (ready, check)

    @step('hive captions keep their size while a tile is hovered')
    def _():
        window.set_view_mode('hive')
        return (lambda: canvas().renderer_name != 'list' and canvas().count() >= 4, lambda: None)

    @step('hive caption size ignores the hover zoom')
    def _():
        view = canvas()
        cell = next((c for c in view._cells if c.kind == 'tile' and getattr(c, 'ltot', 0) > 0), None)
        assert cell is not None, 'no laid-out cell'
        before, tile_before = cell.ltot, cell.stot
        cell.thover = 1.0
        now = int(time.monotonic() * 1e6)
        for frame in range(1, 40):
            view._tick(now + frame * 16_667)
        assert cell.stot > tile_before * 1.03, (tile_before, cell.stot)       # the tile zoomed ...
        assert abs(cell.ltot - before) < 0.02, (before, cell.ltot)             # ... the caption did not
        cell.thover = 0.0

        window.set_view_mode('list')

    @step('recent files view opens')
    def _():
        from .places import RECENT_LOCATION
        pane().navigate(RECENT_LOCATION)
        return (lambda: pane().kind == 'recent', lambda: pane().navigate(work))

    @step('back in the folder; duplicate works')
    def _():
        return (lambda: pane().kind == 'dir' and pane().location == work and canvas().count() >= 5, lambda: None)

    @step('duplicate a file')
    def _():
        victim = next(e for e in pane()._view_entries() if not e.is_dir and '(copy)' not in e.name)
        pane().duplicate([victim])
        return (lambda: not window.ops.active and any('(copy)' in e.name for e in pane()._view_entries()), lambda: None)

    @step('deep search finds nested file')
    def _():
        os.makedirs(os.path.join(work, 'folder', 'deep'), exist_ok=True)
        with open(os.path.join(work, 'folder', 'deep', 'needle.txt'), 'w'):
            pass
        pane().toggle_deep()
        canvas().set_query('needle')
        return (lambda: any(e.name == 'needle.txt' for e in pane()._deep_results), lambda: pane()._leave_deep(True))

    def cloud_step(scenario_id, title):
        @step(f'cloud provider (fake rclone/MEGAcmd): {title}: add, sign in, connect, disconnect, remove')
        def _():
            import threading
            from .cloud import selftest as cloud_selftest
            box = {}
            threading.Thread(target=lambda: box.update(result=cloud_selftest.run_scenario(scenario_id)), daemon=True).start()

            def check():
                ok, text = box['result']
                assert ok, text
            return (lambda: 'result' in box, check)

    @step('Hive file cache (fake): fetch, hit, change detection, eviction, limit, cancel, off')
    def _():
        import threading
        from .cloud import selftest as cloud_selftest
        box = {}
        threading.Thread(target=lambda: box.update(result=cloud_selftest.run_filecache_scenario()), daemon=True).start()

        def check():
            ok, text = box['result']
            assert ok, text
        return (lambda: 'result' in box, check)

    from .cloud import selftest as _cloud_selftest
    for _sid, _title, _provider, _engine in _cloud_selftest.SCENARIOS:
        cloud_step(_sid, _title)

    def run(index=0):
        if index >= len(steps):
            return finish()
        label, fn = steps[index]
        try:
            outcome = fn()
        except Exception as exc:  # report and keep going
            report.append(('FAIL', f'{label}: {exc!r}'))
            GLib.timeout_add(300, lambda: (run(index + 1), GLib.SOURCE_REMOVE)[1])
            return
        if outcome is None:
            report.append(('PASS', label))
            GLib.timeout_add(350, lambda: (run(index + 1), GLib.SOURCE_REMOVE)[1])
            return
        ready, check = outcome
        state = {'waited': 0}

        def poll():
            try:
                done = ready()
            except Exception as exc:
                report.append(('FAIL', f'{label}: {exc!r}'))
                GLib.timeout_add(300, lambda: (run(index + 1), GLib.SOURCE_REMOVE)[1])
                return GLib.SOURCE_REMOVE
            state['waited'] += 0.1
            if done or state['waited'] > 6:
                try:
                    if not done:
                        raise AssertionError('timed out waiting')
                    check()
                    report.append(('PASS', label))
                except Exception as exc:
                    report.append(('FAIL', f'{label}: {exc!r}'))
                GLib.timeout_add(300, lambda: (run(index + 1), GLib.SOURCE_REMOVE)[1])
                return GLib.SOURCE_REMOVE
            return GLib.SOURCE_CONTINUE
        GLib.timeout_add(100, poll)

    def finish():
        failed = 0
        for status, label in report:
            sys.stdout.write(f'{status:5} {label}\n')
            failed += status == 'FAIL'
        sys.stdout.write(f'\n{len([r for r in report if r[0] == "PASS"])} passed, {failed} failed\n')
        sys.stdout.flush()
        import shutil
        shutil.rmtree(work, ignore_errors=True)
        app.quit()
        if failed:
            sys.exit(1)

    run()
