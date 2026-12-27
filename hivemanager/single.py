# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# One window for "open this folder" requests. A browser's "Show in folder" started a NEW Hive Manager process (and window) on every
# click, because the app runs one process per window. Now the first running window owns a session-bus name; later requests are handed to
# it (it switches to the tab that shows the folder, or adds one) and it comes to the front. The same small interface lets the file
# chooser backend bring an already open Open / Save dialog forward instead of opening a second one.
#
# Gio / GLib only: the GTK-free service processes use it too.

from .log import log_info, log_warn

NAME = 'com.github.iShowSomeone.HiveManager.Window'
PATH = '/com/github/iShowSomeone/HiveManager/Window'
INTERFACE = 'com.github.iShowSomeone.HiveManager.Window'
XML = f"""
<node>
  <interface name="{INTERFACE}">
    <method name="Show">
      <arg type="s" name="method" direction="in"/><arg type="as" name="paths" direction="in"/><arg type="s" name="token" direction="in"/>
      <arg type="b" name="handled" direction="out"/>
    </method>
  </interface>
</node>
"""
METHODS = ('show_folders', 'show_items', 'show_properties', 'present', 'ping', 'quit')


def chooser_name(pid):
    return f'{NAME}.Chooser{int(pid)}'


def serve(handler, name=NAME):
    """Own `name` and answer Show(): handler(method, paths, token) -> True when handled. Whoever asks first owns the name; later
    windows queue for it and take over when the owner quits. -> an owner id, or None without a session bus."""
    try:
        from gi.repository import Gio, GLib
        node = Gio.DBusNodeInfo.new_for_xml(XML)

        def method_call(connection, sender, path, interface, method, parameters, invocation):
            what, paths, token = parameters.unpack()
            handled = False
            if what in METHODS:
                try:
                    handled = bool(handler(what, list(paths), token))
                except Exception as exc:
                    log_warn(f'{what} from another process: {exc!r}')
            invocation.return_value(GLib.Variant('(b)', (handled,)))

        def bus_acquired(connection, _name):
            try:
                connection.register_object(PATH, node.interfaces[0], method_call, None, None)
            except GLib.Error as error:
                log_warn(f'cannot export {INTERFACE}: {error.message}')

        return Gio.bus_own_name(Gio.BusType.SESSION, name, Gio.BusNameOwnerFlags.NONE, bus_acquired, None, None)
    except Exception as exc:
        log_warn(f'single window service: {exc!r}')
        return None


def forward(method, paths, token='', name=NAME, timeout_ms=3000):
    """Ask the window that owns `name` to do it. False when there is none (then the caller opens its own)."""
    try:
        from gi.repository import Gio, GLib
        bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
        answer = bus.call_sync(name, PATH, INTERFACE, 'Show', GLib.Variant('(sass)', (method, list(paths), token or '')),
                               GLib.VariantType('(b)'), Gio.DBusCallFlags.NO_AUTO_START, timeout_ms, None)
        handled = bool(answer.unpack()[0])
        if handled:
            log_info(f'{method}: handed to the Hive Manager window that is already open')
        return handled
    except Exception:
        return False
