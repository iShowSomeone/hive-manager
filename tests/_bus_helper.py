# Runs INSIDE `dbus-run-session` (see V3131Services in test_hive.py): talks to the two Hive Manager services the way the desktop does and
# prints one JSON object with what it saw. No GTK anywhere.
import json
import os
import time

from gi.repository import Gio, GLib

bus = Gio.bus_get_sync(Gio.BusType.SESSION, None)
out = {}


def call(dest, path, iface, method, args, reply_type=None, timeout=15000):
    began = time.time()
    result = bus.call_sync(dest, path, iface, method, args, GLib.VariantType(reply_type) if reply_type else None, Gio.DBusCallFlags.NONE, timeout, None)
    return result, time.time() - began


FM = 'org.freedesktop.FileManager1'
result, took = call(FM, '/org/freedesktop/FileManager1', FM, 'ShowItems', GLib.Variant('(ass)', (['file:///tmp/a%20b.txt'], '')))
out['show_items_seconds'] = took
time.sleep(0.6)

PORTAL = 'org.freedesktop.impl.portal.desktop.hive'
result, took = call(PORTAL, '/org/freedesktop/portal/desktop', 'org.freedesktop.DBus.Properties', 'Get',
                    GLib.Variant('(ss)', ('org.freedesktop.impl.portal.FileChooser', 'version')))
out['portal_version'] = result.unpack()[0]
out['portal_seconds'] = took

opts = {'multiple': GLib.Variant('b', True), 'filters': GLib.Variant('a(sa(us))', [('Images', [(0, '*.png')])])}
result, took = call(PORTAL, '/org/freedesktop/portal/desktop', 'org.freedesktop.impl.portal.FileChooser', 'OpenFile',
                    GLib.Variant('(osssa{sv})', ('/org/freedesktop/portal/desktop/request/x/1', 'app', '', 'Upload', opts)), '(ua{sv})')
response, results = result.unpack()
out['open_response'] = response
out['open_uris'] = results.get('uris')
out['open_filter'] = results.get('current_filter')

# a dialog that stays open, closed by the application through the Request object: answers "cancelled" and the process goes away
os.environ['E2E_HOLD'] = '1'
handle = '/org/freedesktop/portal/desktop/request/x/2'
state = {}


def done(connection, res):
    try:
        state['reply'] = connection.call_finish(res).unpack()
    except GLib.Error as error:
        state['error'] = error.message


loop = GLib.MainLoop()
bus.call(PORTAL, '/org/freedesktop/portal/desktop', 'org.freedesktop.impl.portal.FileChooser', 'SaveFile',
         GLib.Variant('(osssa{sv})', (handle, 'app', '', 'Save', {'current_name': GLib.Variant('s', 'x.zip')})),
         GLib.VariantType('(ua{sv})'), Gio.DBusCallFlags.NONE, 15000, None, lambda c, r: (done(c, r), loop.quit()))
GLib.timeout_add(700, lambda: (bus.call(PORTAL, handle, 'org.freedesktop.impl.portal.Request', 'Close', None, None, Gio.DBusCallFlags.NONE, 5000, None, None), GLib.SOURCE_REMOVE)[1])
GLib.timeout_add(8000, loop.quit)
began = time.time()
loop.run()
out['hold_reply'] = state.get('reply', state.get('error'))
out['hold_seconds'] = time.time() - began
print(json.dumps(out))
