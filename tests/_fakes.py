# SPDX-License-Identifier: GPL-3.0-or-later
# Test doubles. The fake `cairo` is STRICT: it only has the methods real pycairo has, so a misspelled call in the drawing
# code raises AttributeError instead of passing silently. The fake Gtk/Gdk only exists so the canvas logic can be imported
# and exercised on machines without GTK4 (it cannot validate real GTK API use).

import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)


# ----------------------------------------------------------------------------- cairo
class _Recorder:
    def __init__(self):
        self.calls = []


def _method(name):
    def call(self, *args, **kwargs):
        self.calls.append((name, args))
        if name == 'text_extents':
            return (0.0, -8.0, 40.0, 10.0, 40.0, 0.0)
        return None
    call.__name__ = name
    return call


_CONTEXT_METHODS = (
    'new_path new_sub_path move_to line_to rel_line_to curve_to arc arc_negative close_path rectangle fill fill_preserve '
    'stroke stroke_preserve clip clip_preserve reset_clip save restore set_source_rgba set_source_rgb set_source '
    'set_source_surface set_line_width set_line_join set_line_cap set_dash set_fill_rule set_antialias set_operator '
    'translate scale rotate paint paint_with_alpha mask select_font_face set_font_size show_text text_extents set_font_options'
).split()


class Context(_Recorder):
    def __init__(self, target):
        super().__init__()
        self.target = target


for _name in _CONTEXT_METHODS:
    setattr(Context, _name, _method(_name))


class FontOptions(_Recorder):
    def set_antialias(self, value):
        self.calls.append(('set_antialias', (value,)))

    def set_hint_metrics(self, value):
        self.calls.append(('set_hint_metrics', (value,)))


class ImageSurface:
    def __init__(self, fmt, width, height):
        self.size = (width, height)
        self.scale = (1, 1)

    def set_device_scale(self, sx, sy):
        self.scale = (sx, sy)

    def get_width(self):
        return self.size[0]

    def get_height(self):
        return self.size[1]

    def flush(self):
        pass

    def get_stride(self):
        return self.size[0] * 4

    def get_data(self):
        return bytes(self.size[0] * self.size[1] * 4)


class _Gradient:
    def __init__(self, *args):
        self.args = args
        self.stops = []

    def add_color_stop_rgba(self, offset, r, g, b, a):
        assert 0 <= offset <= 1, f'gradient offset out of range: {offset}'
        self.stops.append((offset, r, g, b, a))


class LinearGradient(_Gradient):
    def __init__(self, x0, y0, x1, y1):
        super().__init__(x0, y0, x1, y1)


class RadialGradient(_Gradient):
    def __init__(self, cx0, cy0, r0, cx1, cy1, r1):
        super().__init__(cx0, cy0, r0, cx1, cy1, r1)


def install_cairo():
    module = types.ModuleType('cairo')
    module.Context = Context
    module.ImageSurface = ImageSurface
    module.FontOptions = FontOptions
    module.LinearGradient = LinearGradient
    module.RadialGradient = RadialGradient
    for const in ('FORMAT_ARGB32', 'LINE_CAP_ROUND', 'LINE_CAP_BUTT', 'LINE_CAP_SQUARE', 'LINE_JOIN_ROUND', 'LINE_JOIN_MITER',
                  'FILL_RULE_EVEN_ODD', 'ANTIALIAS_NONE', 'ANTIALIAS_DEFAULT', 'ANTIALIAS_GRAY', 'HINT_METRICS_ON', 'FONT_SLANT_NORMAL', 'FONT_WEIGHT_NORMAL',
                  'FONT_WEIGHT_BOLD'):
        setattr(module, const, const)
    sys.modules['cairo'] = module
    return module


# ----------------------------------------------------------------------------- Gtk / Gdk / Pango
class _Meta(type):
    def __getattr__(cls, name):
        if name.startswith('__'):
            raise AttributeError(name)
        value = _make(name)
        setattr(cls, name, value)
        return value


class FakeWidget(metaclass=_Meta):
    width = 1000
    height = 700

    def __init__(self, *args, **kwargs):
        self._ticks = []

    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        return lambda *a, **k: None

    def get_width(self):
        return self.width

    def get_height(self):
        return self.height

    def get_scale_factor(self):
        return 1

    def add_tick_callback(self, fn):
        self._ticks.append(fn)
        return len(self._ticks)

    @classmethod
    def new(cls, *args, **kwargs):
        return cls()


def _make(name):
    return _Meta(name, (FakeWidget,), {})


class _Namespace(types.ModuleType):
    def __getattr__(self, name):
        if name.startswith('__'):
            raise AttributeError(name)
        value = _make(name)
        setattr(self, name, value)
        return value


_KEYS = {}


def _key(name):
    if len(name) == 1:
        return ord(name)
    return _KEYS.setdefault(name, 0x20000 + len(_KEYS))


class _GdkNamespace(_Namespace):
    class ModifierType:
        SHIFT_MASK = 1
        CONTROL_MASK = 4
        ALT_MASK = 8

    def __getattr__(self, name):
        if name.startswith('KEY_'):
            return _key(name[4:])
        return super().__getattr__(name)

    @staticmethod
    def keyval_to_lower(keyval):
        return keyval + 32 if 65 <= keyval <= 90 else keyval

    @staticmethod
    def keyval_to_unicode(keyval):
        return keyval if keyval < 0x20000 else 0


def install_gtk():
    import gi
    for module_name in ('Gtk', 'Pango', 'PangoCairo'):
        pass
    real_require = gi.require_version

    def require_version(namespace, version):
        if namespace in ('Gtk', 'Gdk', 'Pango', 'PangoCairo'):
            return None
        return real_require(namespace, version)

    gi.require_version = require_version
    import gi.repository as repository
    from gi.repository import GLib, Gio  # real ones, available without GTK
    fakes = {'Gtk': _Namespace('Gtk'), 'Gdk': _GdkNamespace('Gdk'), 'Pango': _Namespace('Pango'), 'PangoCairo': _Namespace('PangoCairo')}
    fakes['Pango'].SCALE = 1024
    for name, module in fakes.items():
        sys.modules[f'gi.repository.{name}'] = module
        setattr(repository, name, module)
    return fakes
