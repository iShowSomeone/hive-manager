# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Hive Manager as the system's file chooser (an xdg-desktop-portal backend).
#
# When a browser, Discord, Telegram ... shows "Upload a file" / "Save as", it asks the portal service, which asks a backend. By
# default the backend is GNOME's / KDE's / GTK's own chooser (the plain grey list in the screenshot that started this feature). This module
# implements the backend interface org.freedesktop.impl.portal.FileChooser so the honeycomb can answer instead:
#
#   python3 hive-manager.py --portal-backend       (started by D-Bus activation; exits by itself after a quiet while)
#
# It is OPT-IN: install.sh --file-chooser installs the .portal file, the D-Bus activation file and the user-level
# portal configuration; --uninstall removes them again and the system chooser is back. If Hive Manager cannot answer, the portal
# falls back to the next backend listed in the configuration (the desktop's own).
#
# Everything that can be tested without a bus is a plain function here (parse_request, Filter, results_for); the GDBus glue at the
# bottom only moves data.

import os
from urllib.parse import quote

from .log import log_error, log_info, log_warn

BUS_NAME = 'org.freedesktop.impl.portal.desktop.hive'
OBJECT_PATH = '/org/freedesktop/portal/desktop'
INTERFACE = 'org.freedesktop.impl.portal.FileChooser'
REQUEST_INTERFACE = 'org.freedesktop.impl.portal.Request'
RESPONSE_OK, RESPONSE_CANCELLED, RESPONSE_OTHER = 0, 1, 2
IDLE_EXIT_SECONDS = 120

XML = """
<node>
  <interface name="org.freedesktop.impl.portal.FileChooser">
    <method name="OpenFile">
      <arg type="o" name="handle" direction="in"/><arg type="s" name="app_id" direction="in"/>
      <arg type="s" name="parent_window" direction="in"/><arg type="s" name="title" direction="in"/>
      <arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="response" direction="out"/><arg type="a{sv}" name="results" direction="out"/>
    </method>
    <method name="SaveFile">
      <arg type="o" name="handle" direction="in"/><arg type="s" name="app_id" direction="in"/>
      <arg type="s" name="parent_window" direction="in"/><arg type="s" name="title" direction="in"/>
      <arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="response" direction="out"/><arg type="a{sv}" name="results" direction="out"/>
    </method>
    <method name="SaveFiles">
      <arg type="o" name="handle" direction="in"/><arg type="s" name="app_id" direction="in"/>
      <arg type="s" name="parent_window" direction="in"/><arg type="s" name="title" direction="in"/>
      <arg type="a{sv}" name="options" direction="in"/>
      <arg type="u" name="response" direction="out"/><arg type="a{sv}" name="results" direction="out"/>
    </method>
    <property name="version" type="u" access="read"/>
  </interface>
</node>
"""
REQUEST_XML = """
<node>
  <interface name="org.freedesktop.impl.portal.Request">
    <method name="Close"/>
  </interface>
</node>
"""

KIND_OF_METHOD = {'OpenFile': 'open', 'SaveFile': 'save', 'SaveFiles': 'save_files'}


# ============================================================================ pure helpers (tested without a bus)
def bytes_to_path(value):
    """The portal sends paths as byte arrays ('ay', usually NUL-terminated). Returns a str or ''."""
    if value is None:
        return ''
    if isinstance(value, str):
        return value
    try:
        raw = bytes(value)
    except (TypeError, ValueError):
        return ''
    return raw.split(b'\0', 1)[0].decode('utf-8', 'surrogateescape').encode('utf-8', 'replace').decode('utf-8', 'replace')


def path_to_uri(path):
    """file:// URI of an absolute path, percent-encoded."""
    return 'file://' + quote(os.path.abspath(path), safe='/')


class Filter:
    """One file-type filter of the dialog: a name and (kind, pattern) rules; kind 0 = glob ('*.png'), 1 = MIME type ('image/png')."""

    def __init__(self, name, rules):
        self.name = str(name)
        self.rules = [(int(k), str(p)) for k, p in rules]

    @classmethod
    def from_variant_value(cls, value):
        """From the unpacked a(sa(us)) element: (name, [(kind, pattern), ...])."""
        name, rules = value
        return cls(name, rules)

    def to_value(self):
        return (self.name, [(k, p) for k, p in self.rules])

    def matches(self, name, content_type=''):
        """True when a file called `name` (with MIME type `content_type`, if known) passes. A filter without rules passes everything."""
        if not self.rules:
            return True
        import fnmatch
        lower = name.lower()
        mime = (content_type or '').lower()
        for kind, pattern in self.rules:
            pattern = pattern.lower()
            if kind == 0 and fnmatch.fnmatchcase(lower, pattern):
                return True
            if kind == 1 and mime and (mime == pattern or fnmatch.fnmatchcase(mime, pattern)):
                return True
        return False


class ChooserRequest:
    """What an application asked for, in plain Python."""

    def __init__(self, kind, handle='', app_id='', parent_window='', title='', options=None):
        options = dict(options or {})
        self.kind = kind                                   # open | save | save_files
        self.handle = handle
        self.app_id = app_id
        self.parent_window = parent_window
        self.title = title or {'open': 'Open', 'save': 'Save', 'save_files': 'Save'}[kind]
        self.accept_label = str(options.get('accept_label', '') or '').replace('_', '')
        self.multiple = bool(options.get('multiple', False))
        self.directory = bool(options.get('directory', False))
        self.modal = bool(options.get('modal', True))
        self.filters = []
        for item in options.get('filters', []) or []:
            try:
                self.filters.append(Filter.from_variant_value(item))
            except (TypeError, ValueError):
                continue
        current = options.get('current_filter')
        self.current_filter = None
        if current:
            try:
                self.current_filter = Filter.from_variant_value(current)
            except (TypeError, ValueError):
                self.current_filter = None
        self.activation_token = str(options.get('activation_token', '') or '')
        self.choices = []                                  # a(ssa(ss)s): extra drop-downs / check boxes the application wants answered
        for item in options.get('choices', []) or []:
            try:
                cid, label, opts, initial = item
                self.choices.append((str(cid), str(label), [(str(a), str(b)) for a, b in opts], str(initial)))
            except (TypeError, ValueError):
                continue
        self.current_name = str(options.get('current_name', '') or '')
        self.current_folder = bytes_to_path(options.get('current_folder'))
        self.current_file = bytes_to_path(options.get('current_file'))
        self.files = [bytes_to_path(f) for f in (options.get('files') or [])]
        self.files = [os.path.basename(f) for f in self.files if f]

    def to_dict(self):
        """Plain JSON-able form: the GTK-free backend hands it to the dialog process (see services.py)."""
        return {'kind': self.kind, 'handle': self.handle, 'app_id': self.app_id, 'parent_window': self.parent_window, 'title': self.title,
                'accept_label': self.accept_label, 'multiple': self.multiple, 'directory': self.directory, 'modal': self.modal,
                'filters': [f.to_value() for f in self.filters],
                'current_filter': self.current_filter.to_value() if self.current_filter is not None else None,
                'activation_token': self.activation_token, 'choices': [[c, l, [list(o) for o in opts], i] for c, l, opts, i in self.choices],
                'current_name': self.current_name, 'current_folder': self.current_folder, 'current_file': self.current_file, 'files': list(self.files)}

    @classmethod
    def from_dict(cls, data):
        """Inverse of to_dict(); unknown / missing keys fall back to defaults, so a half-written request never raises."""
        data = dict(data or {})
        kind = data.get('kind') if data.get('kind') in ('open', 'save', 'save_files') else 'open'
        options = {'accept_label': data.get('accept_label', ''), 'multiple': data.get('multiple', False), 'directory': data.get('directory', False),
                   'modal': data.get('modal', True), 'filters': data.get('filters') or [], 'current_filter': data.get('current_filter'),
                   'current_name': data.get('current_name', ''), 'activation_token': data.get('activation_token', ''),
                   'choices': data.get('choices') or []}
        request = cls(kind, data.get('handle', ''), data.get('app_id', ''), data.get('parent_window', ''), data.get('title', ''), options)
        request.accept_label = str(data.get('accept_label', '') or '')
        request.current_folder = str(data.get('current_folder', '') or '')
        request.current_file = str(data.get('current_file', '') or '')
        request.files = [str(f) for f in (data.get('files') or [])]
        return request

    def start_folder(self, home):
        """The folder the dialog opens in: the one asked for, else the folder of the current file, else `home`."""
        for candidate in (self.current_folder, os.path.dirname(self.current_file) if self.current_file else ''):
            if candidate and os.path.isdir(candidate):
                return candidate
        return home

    def suggested_name(self):
        if self.current_name:
            return self.current_name
        if self.current_file:
            return os.path.basename(self.current_file)
        return ''

    def initial_filter_index(self):
        """Index into `filters` of the filter to start with (0 when none was named)."""
        if self.current_filter is not None:
            for index, flt in enumerate(self.filters):
                if flt.name == self.current_filter.name and flt.rules == self.current_filter.rules:
                    return index
        return 0

    def accept_text(self):
        if self.accept_label:
            return self.accept_label
        return {'open': 'Open', 'save': 'Save', 'save_files': 'Save'}[self.kind]


def same_as(request):
    """Two calls with the same key are the same question asked twice (a button clicked again)."""
    return (request.app_id, request.parent_window, request.kind, request.title, request.multiple, request.directory,
            request.current_name, tuple(f.name for f in request.filters))


def describe_options(options):
    """One line for the log: which option keys an application sent (never file names), so an odd request can be diagnosed."""
    try:
        return ', '.join(f'{key}={type(value).__name__}' for key, value in sorted(dict(options).items()))
    except Exception:
        return '?'


def parse_request(method, handle, app_id, parent_window, title, options):
    """Method name + the unpacked arguments of a portal call -> ChooserRequest."""
    return ChooserRequest(KIND_OF_METHOD[method], handle, app_id, parent_window, title, options)


def results_for(request, paths, filter_index=None):
    """The portal's result dictionary as plain Python: {'uris': [...], 'writable': bool, 'current_filter': (name, rules)?}."""
    results = {'uris': [path_to_uri(p) for p in paths], 'writable': True}
    if request.filters and filter_index is not None and 0 <= filter_index < len(request.filters):
        results['current_filter'] = request.filters[filter_index].to_value()
    if request.choices:                                    # we show no extra controls, so every choice keeps the value the application proposed
        results['choices'] = [(cid, default_choice(opts, initial)) for cid, _label, opts, initial in request.choices]
    return results


def default_choice(options, initial):
    """The answer for a choice we do not show: its proposed value, else the first option, else 'false' (a check box)."""
    if initial:
        return initial
    return options[0][0] if options else 'false'


# ============================================================================ D-Bus glue
class PortalBackend:
    """Owns the bus name and turns portal calls into chooser windows. `open_chooser(request, finish) -> closer`: show the dialog,
    call finish(response, results) exactly once, and give back an object whose cancel() closes the dialog."""

    def __init__(self, open_chooser, on_idle=None):
        self._open_chooser = open_chooser
        self._on_idle = on_idle
        self._active = {}
        self._same = {}            # same_as(request) -> closer: one dialog per question, however often it is asked
        self._owner = 0
        self._idle_for = 0
        self._node = None
        self._request_node = None

    def register(self):
        from gi.repository import Gio, GLib
        self._node = Gio.DBusNodeInfo.new_for_xml(XML)
        self._request_node = Gio.DBusNodeInfo.new_for_xml(REQUEST_XML)

        def bus_acquired(connection, name):
            try:
                connection.register_object(OBJECT_PATH, self._node.interfaces[0], self._method_call, self._get_property, None)
                log_info(f'file chooser portal backend ready on {name}')
            except GLib.Error as error:
                log_error(f'cannot export {INTERFACE}: {error.message}')

        def lost(connection, name):
            log_warn(f'{BUS_NAME} is owned by another program or the bus is gone')
            if self._on_idle:
                self._on_idle()

        self._owner = Gio.bus_own_name(Gio.BusType.SESSION, BUS_NAME, Gio.BusNameOwnerFlags.DO_NOT_QUEUE, bus_acquired, None, lost)
        GLib.timeout_add_seconds(30, self._idle_check)
        return self._owner

    def _get_property(self, connection, sender, path, interface, name):
        from gi.repository import GLib
        if name == 'version':
            return GLib.Variant('u', 3)
        return None

    def _idle_check(self):
        if self._active:
            self._idle_for = 0
        else:
            self._idle_for += 30
            if self._idle_for >= IDLE_EXIT_SECONDS and self._on_idle:
                self._on_idle()
                return False
        return True

    def _method_call(self, connection, sender, path, interface, method, parameters, invocation):
        from gi.repository import GLib
        if method not in KIND_OF_METHOD:
            invocation.return_dbus_error('org.freedesktop.DBus.Error.UnknownMethod', f'unknown method {method}')
            return
        try:
            handle, app_id, parent_window, title, options = parameters.unpack()
            request = parse_request(method, handle, app_id, parent_window, title, options)
            log_info('%s from %s (window %s): %s' % (method, app_id or '?', parent_window or '-', describe_options(options)))
        except Exception as exc:
            log_error('bad %s request: %r (parameters: %s)' % (method, exc, describe_options(None)))
            invocation.return_value(GLib.Variant('(ua{sv})', (RESPONSE_OTHER, {})))
            return
        state = {'done': False, 'registration': 0}

        def finish(response, results=None):
            if state['done']:
                return
            state['done'] = True
            self._active.pop(handle, None)
            if state['registration']:
                try:
                    connection.unregister_object(state['registration'])
                except Exception:
                    pass
            invocation.return_value(GLib.Variant('(ua{sv})', (int(response), self._variants(results or {}))))

        try:
            key = same_as(request)
            closer = self._same.get(key)
            if closer is not None and getattr(closer, 'alive', False):
                closer.adopt(finish, request.activation_token)
                log_info(f'{method}: the same dialog is already open, bringing it forward')
            else:
                closer = self._open_chooser(request, finish)
                self._same[key] = closer
        except Exception as exc:
            log_error(f'could not open the chooser: {exc!r}')
            finish(RESPONSE_OTHER)
            return
        self._active[handle] = closer

        def request_call(conn, snd, req_path, req_iface, req_method, req_params, req_invocation):
            if req_method == 'Close':
                try:
                    closer.cancel()
                finally:
                    finish(RESPONSE_CANCELLED)
            req_invocation.return_value(None)
        try:
            state['registration'] = connection.register_object(handle, self._request_node.interfaces[0], request_call, None, None)
        except GLib.Error as error:
            log_warn(f'cannot export request object {handle}: {error.message}')

    @staticmethod
    def _variants(results):
        """Plain result dict -> {str: GLib.Variant} for the a{sv} reply."""
        from gi.repository import GLib
        out = {}
        if 'uris' in results:
            out['uris'] = GLib.Variant('as', list(results['uris']))
        if 'writable' in results:
            out['writable'] = GLib.Variant('b', bool(results['writable']))
        if results.get('choices'):
            out['choices'] = GLib.Variant('a(ss)', [(str(a), str(b)) for a, b in results['choices']])
        if 'current_filter' in results:
            name, rules = results['current_filter']
            out['current_filter'] = GLib.Variant('(sa(us))', (name, [(int(k), p) for k, p in rules]))
        return out
