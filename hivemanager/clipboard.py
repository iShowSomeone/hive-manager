# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# File clipboard that interoperates with other file managers. We publish the formats Nautilus / Nemo / Thunar / Dolphin use
# (x-special/gnome-copied-files, text/uri-list, application/x-kde-cutselection) and read the same back. The encode / parse
# functions are pure; the Gdk parts are imported lazily so the module works without GTK.

import os
from urllib.parse import quote, unquote, urlparse

GNOME_MIME = 'x-special/gnome-copied-files'
URI_MIME = 'text/uri-list'
KDE_CUT_MIME = 'application/x-kde-cutselection'


def path_to_uri(path):
    return 'file://' + quote(path, safe='/')


def uri_to_path(uri):
    parsed = urlparse(uri.strip())
    if parsed.scheme != 'file':
        return None
    return unquote(parsed.path)


def encode(action, paths):
    """-> {mime: bytes} for the clipboard. action is 'copy' or 'cut'."""
    uris = [path_to_uri(p) for p in paths]
    return {
        GNOME_MIME: (f'{"cut" if action == "cut" else "copy"}\n' + '\n'.join(uris)).encode(),
        URI_MIME: ('\r\n'.join(uris) + '\r\n').encode(),
        KDE_CUT_MIME: b'1' if action == 'cut' else b'0',
        'text/plain;charset=utf-8': '\n'.join(paths).encode(),
    }


def parse(mime, data):
    """Parse clipboard bytes of `mime` -> (action, [paths]); action 'copy' unless the format says 'cut'."""
    text = data.decode('utf-8', 'replace') if isinstance(data, (bytes, bytearray)) else str(data)
    lines = [line.strip() for line in text.replace('\r', '').split('\n') if line.strip()]
    action = 'copy'
    if mime == GNOME_MIME and lines and lines[0] in ('copy', 'cut'):
        action = lines[0]
        lines = lines[1:]
    paths = []
    for line in lines:
        if line.startswith('#'):
            continue
        path = uri_to_path(line) if '://' in line else (line if os.path.isabs(line) else None)
        if path:
            paths.append(path)
    return action, paths


def set_files(display_clipboard, action, paths):
    """Put files on the Gdk clipboard (all the formats above plus a Gdk.FileList for GTK apps)."""
    from gi.repository import GLib, Gdk, Gio, GObject
    providers = []
    for mime, payload in encode(action, paths).items():
        providers.append(Gdk.ContentProvider.new_for_bytes(mime, GLib.Bytes.new(payload)))
    try:
        files = Gdk.FileList.new_from_list([Gio.File.new_for_path(p) for p in paths])
        value = GObject.Value(Gdk.FileList.__gtype__, files)
        providers.insert(0, Gdk.ContentProvider.new_for_value(value))
    except Exception:  # an old binding without FileList support still gets the byte formats
        pass
    display_clipboard.set_content(Gdk.ContentProvider.new_union(providers))


def read_files(display_clipboard, callback):
    """Async read; callback(action, [paths]) (empty list when nothing usable is on the clipboard)."""
    from gi.repository import GLib

    def got_stream(clipboard, result):
        try:
            stream, mime = clipboard.read_finish(result)
        except GLib.Error:
            callback('copy', [])
            return

        def got_bytes(source, res):
            try:
                data = source.read_bytes_finish(res).get_data()
            except GLib.Error:
                callback('copy', [])
                return
            action, paths = parse(mime, data)
            callback(action, paths)

        stream.read_bytes_async(1 << 20, GLib.PRIORITY_DEFAULT, None, got_bytes)

    formats = display_clipboard.get_formats()
    wanted = [m for m in (GNOME_MIME, URI_MIME) if formats.contain_mime_type(m)]
    if not wanted:
        callback('copy', [])
        return
    display_clipboard.read_async(wanted, GLib.PRIORITY_DEFAULT, None, got_stream)


def read_text(display_clipboard, callback):
    """Async read of plain text from the clipboard; callback(text) ('' when there is none)."""
    from gi.repository import GLib

    def done(clipboard, result):
        try:
            text = clipboard.read_text_finish(result)
        except GLib.Error:
            text = ''
        callback(text or '')
    try:
        display_clipboard.read_text_async(None, done)
    except Exception:
        callback('')


def path_from_text(text):
    """Copied text -> an existing absolute path, or ''. Accepts a plain path, ~/path, "quoted path", file:///uri and a trailing newline;
    only the first line counts (a copied `cd` command or a list of lines is not a path)."""
    import os
    from urllib.parse import unquote, urlparse
    line = (text or '').strip().splitlines()[0].strip() if (text or '').strip() else ''
    line = line.strip('\'"`')
    if not line:
        return ''
    if line.startswith('file://'):
        line = unquote(urlparse(line).path)
    line = os.path.expanduser(line)
    if not os.path.isabs(line):
        return ''
    return os.path.normpath(line) if os.path.exists(line) else ''
