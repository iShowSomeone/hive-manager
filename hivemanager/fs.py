# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# All file-system work, on GLib / GIO (no GTK imports): async directory listing, directory monitoring, rename, trash,
# open with xdg-open, path parsing and the data behind the Properties window. Callbacks run on the GLib main loop.

import os
import time
import shutil
import stat as statmod

from gi.repository import Gio, GLib

from .filetypes import classify
from .lens import natural_key
from .log import log_warn
from .perflog import perf

LIST_ATTRS = ','.join([
    'standard::name', 'standard::display-name', 'standard::type', 'standard::fast-content-type',
    'standard::is-hidden', 'standard::is-symlink', 'standard::size', 'time::modified',
    'thumbnail::path', 'thumbnail::is-valid',
])
CHUNK = 256
MONITOR_DEBOUNCE_MS = 180


def _is_cancelled(error):
    return error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED)


_GENERIC_TYPES = ('', 'application/octet-stream')
# what a listing says about a file it sees as 0 bytes long. Cloud mounts report that for files whose size they do not know yet
# (online documents, for one), so report.pdf showed as "Empty document"
_EMPTY_TYPE = 'application/x-zerosize'


def type_from_name(name):
    """The content type a file NAME implies ('application/pdf' for report.pdf), or '' when the name says nothing. No file access."""
    guessed, uncertain = Gio.content_type_guess(name, None)
    # GIO calls a guess "uncertain" when two types share an extension (.doc, .py, .ogg): it is still the best answer for a name
    if not guessed or guessed in _GENERIC_TYPES or guessed == _EMPTY_TYPE or (uncertain and not os.path.splitext(name)[1]):
        return ''
    return guessed


def listed_type(name, given, file_type=None):
    """The content type for a listed file. A folder listing can come back without a useful one (a cloud mount that did not answer in
    time or reports 0 bytes, an old copy in the permanent listing cache): the NAME still tells what a file is, and without it a PDF
    shows as "File" and nothing opens it."""
    given = given or ''
    if (given in _GENERIC_TYPES or given == _EMPTY_TYPE) and file_type != Gio.FileType.DIRECTORY:
        return type_from_name(name) or given
    return given


class FileEntry:
    __slots__ = ('name', 'name_cf', 'path', 'is_dir', 'kind', 'size', 'mtime', 'hidden', 'symlink', 'content_type',
                 'special', 'orig', 'subtitle', 'thumb_path', 'ref')

    def __init__(self, name, path, is_dir, content_type='', size=0, mtime=0, hidden=False, symlink=False, kind=None,
                 special=None, orig=None, subtitle='', thumb_path=''):
        self.name = name
        self.name_cf = name.casefold()
        self.path = path
        self.is_dir = is_dir
        self.content_type = content_type
        self.kind = kind or classify(content_type, name, is_dir)
        self.special = special      # None for ordinary files; 'place' / 'drive' / 'bookmark' / 'trashed' for virtual items
        self.orig = orig            # original path of a trashed item
        self.subtitle = subtitle    # second line in menus / the footer (e.g. the folder of a search result)
        self.thumb_path = thumb_path
        self.ref = None             # backing object for drives (Gio.Volume / Gio.Mount)
        self.size = size
        self.mtime = mtime
        self.hidden = hidden
        self.symlink = symlink

    @classmethod
    def from_info(cls, directory, info):
        raw_name = info.get_name()
        display = info.get_display_name() or raw_name
        return cls(
            name=display,
            path=os.path.join(directory, raw_name),
            is_dir=info.get_file_type() == Gio.FileType.DIRECTORY,
            content_type=listed_type(display, info.get_attribute_string('standard::fast-content-type'), info.get_file_type()),
            size=info.get_size(),
            mtime=info.get_attribute_uint64('time::modified'),
            hidden=bool(info.get_is_hidden()) or raw_name.startswith('.'),
            symlink=bool(info.get_is_symlink()),
            thumb_path=(info.get_attribute_byte_string('thumbnail::path') or '') if info.get_attribute_boolean('thumbnail::is-valid') else '',
        )


def sort_entries(entries):
    """Folders first, then natural case-insensitive name order (the default; see sorting.py for the user's choice)."""
    return sorted(entries, key=lambda e: (not e.is_dir, natural_key(e.name)))


def entry_from_path(path, name=None, subtitle=''):
    """A FileEntry built with os.stat (for search results and anything not produced by the async lister)."""
    base = os.path.basename(path.rstrip('/')) or '/'
    try:
        info = os.stat(path)
        is_dir = statmod.S_ISDIR(info.st_mode)
        size, mtime = info.st_size, int(info.st_mtime)
    except OSError:
        is_dir, size, mtime = False, 0, 0
    ctype = '' if is_dir else (Gio.content_type_guess(base, None)[0] or '')
    return FileEntry(name or base, path, is_dir, ctype, size, mtime, base.startswith('.'), os.path.islink(path), subtitle=subtitle)


# ---- questions that must NEVER wait for a cloud
# A stat() inside a cloud mount waits for the network. Made on the main thread it froze the whole window while rclone was busy (user
# report 2026-12-14). Anything that runs on the main thread asks through these: for a cloud path they trust the listing.
def is_remote(path):
    from .cloud import mountinfo
    return bool(path) and mountinfo.is_cloud_path(path)


def quick_exists(path):
    return True if is_remote(path) else os.path.exists(path)


def quick_lexists(path):
    return True if is_remote(path) else os.path.lexists(path)


def quick_isdir(path, known=True):
    """isdir() for local paths; for a cloud path `known` (what the listing said, or what the caller expects)."""
    return known if is_remote(path) else os.path.isdir(path)


def free_space(path):
    """(free_bytes, total_bytes) of the filesystem holding `path`, or None. A cloud mount never goes through statvfs (a network call
    on the main thread): its numbers come from the cloud manager's cache."""
    from .cloud import mountinfo, policy
    if mountinfo.is_cloud_path(path):
        return policy.cached_space(path)
    try:
        stats = os.statvfs(path)
        return stats.f_bavail * stats.f_frsize, stats.f_blocks * stats.f_frsize
    except OSError:
        return None


def unique_name(directory, name):
    """'name', or 'stem (copy).ext', 'stem (copy 2).ext' ... the first one that does not exist in `directory`."""
    if not os.path.lexists(os.path.join(directory, name)):
        return name
    stem, ext = os.path.splitext(name)
    if stem.endswith('.tar') or (ext and name.endswith(('.tar.gz', '.tar.xz', '.tar.bz2', '.tar.zst'))):
        stem, tail = name.split('.tar', 1)
        ext = '.tar' + tail
    counter = 1
    while True:
        label = ' (copy)' if counter == 1 else f' (copy {counter})'
        candidate = f'{stem}{label}{ext}'
        if not os.path.lexists(os.path.join(directory, candidate)):
            return candidate
        counter += 1


class DirLister:
    """Streams a directory off the main thread's critical path (async GIO in chunks); a new list() cancels the old one."""

    def __init__(self):
        self._cancellable = None

    def cancel(self):
        if self._cancellable is not None:
            self._cancellable.cancel()
            self._cancellable = None

    def list(self, path, on_done, on_error):
        self.cancel()
        cancellable = Gio.Cancellable()
        self._cancellable = cancellable
        state = {'path': path, 'entries': [], 'on_done': on_done, 'on_error': on_error, 'cancellable': cancellable, 'began': time.perf_counter(), 'build': 0.0}
        Gio.File.new_for_path(path).enumerate_children_async(
            LIST_ATTRS, Gio.FileQueryInfoFlags.NONE, GLib.PRIORITY_DEFAULT, cancellable, self._on_enumerated, state)

    def _fail(self, state, error):
        if _is_cancelled(error):
            return
        state['on_error'](error.message)

    def _on_enumerated(self, source, result, state):
        try:
            enumerator = source.enumerate_children_finish(result)
        except GLib.Error as error:
            self._fail(state, error)
            return
        enumerator.next_files_async(CHUNK, GLib.PRIORITY_DEFAULT, state['cancellable'], self._on_chunk, state)

    def _on_chunk(self, enumerator, result, state):
        try:
            infos = enumerator.next_files_finish(result)
        except GLib.Error as error:
            self._fail(state, error)
            return
        if infos:
            built = time.perf_counter()
            for info in infos:
                try:
                    state['entries'].append(FileEntry.from_info(state['path'], info))
                except Exception as exc:  # a single odd file must never break the listing
                    log_warn(f'skipping entry in {state["path"]}: {exc}')
            state['build'] += time.perf_counter() - built
            enumerator.next_files_async(CHUNK, GLib.PRIORITY_DEFAULT, state['cancellable'], self._on_chunk, state)
            return
        try:
            enumerator.close(None)
        except GLib.Error:
            pass
        if state['cancellable'] is self._cancellable:
            self._cancellable = None
        finished = time.perf_counter()
        hide_listed(state['path'], state['entries'])
        ordered = sort_entries(state['entries'])
        if perf.enabled:             # where does a cold listing go? list_dir_enum = waiting for GIO, _build = FileEntry objects, _post = .hidden + sort
            total = (finished - state['began']) * 1000.0
            build = state['build'] * 1000.0
            perf.record('list_dir', (time.perf_counter() - state['began']) * 1000.0, {'n': len(state['entries']), 'path': state['path']})
            perf.record('list_dir_enum', max(0.0, total - build), {'n': len(state['entries'])})
            perf.record('list_dir_build', build, {'n': len(state['entries'])})
            perf.record('list_dir_post', (time.perf_counter() - finished) * 1000.0, {'n': len(state['entries'])})
        state['on_done'](ordered)


def read_hidden_names(folder):
    """Names listed in the folder's `.hidden` file (Nautilus / GTK convention): one file name per line."""
    try:
        with open(os.path.join(folder, '.hidden'), encoding='utf-8', errors='replace') as handle:
            return {line.strip() for line in handle.read(65536).splitlines() if line.strip()}
    except OSError:
        return set()


def hide_listed(folder, entries):
    from .cloud import mountinfo
    names = set() if mountinfo.is_cloud_path(folder) else read_hidden_names(folder)      # no extra remote lookup per folder
    if names:
        for entry in entries:
            if entry.name in names:
                entry.hidden = True


def count_items(path, include_hidden=False, cap=5000):
    """(number of entries, capped?) for a folder, or (-1, False) when it cannot be read (or lives in a cloud mount: no remote listing
    just to print "12 items")."""
    from .cloud import policy
    if policy.skip_folder_scan(path):
        return -1, False
    count = 0
    try:
        hidden = set() if include_hidden else read_hidden_names(path)
        with os.scandir(path) as scan:
            for item in scan:
                if not include_hidden and (item.name.startswith('.') or item.name in hidden):
                    continue
                count += 1
                if count >= cap:
                    return count, True
    except OSError:
        return -1, False
    return count, False


class DirMonitor:
    """Watches one directory; calls `callback()` (debounced) when something in it changes."""

    def __init__(self):
        self._monitor = None
        self._handler = 0
        self._timer = 0
        self._callback = None

    def start(self, path, callback):
        self.stop()
        self._callback = callback
        try:
            self._monitor = Gio.File.new_for_path(path).monitor_directory(Gio.FileMonitorFlags.NONE, None)
            self._handler = self._monitor.connect('changed', self._on_changed)
        except GLib.Error as error:
            log_warn(f'cannot watch {path}: {error.message}')
            self._monitor = None

    def stop(self):
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._monitor is not None:
            if self._handler:
                self._monitor.disconnect(self._handler)
            self._monitor.cancel()
        self._monitor = None
        self._handler = 0
        self._callback = None

    def _on_changed(self, monitor, file, other, event):
        if self._timer:
            GLib.source_remove(self._timer)
        self._timer = GLib.timeout_add(MONITOR_DEBOUNCE_MS, self._fire)

    def _fire(self):
        self._timer = 0
        if self._callback:
            self._callback()
        return GLib.SOURCE_REMOVE


# ============================================================================ paths
def home_dir():
    return os.path.expanduser('~') or '/'


def resolve_input(text, base):
    """
    Parse what the user typed into the path bar. Returns ('dir' | 'file', path) or (None, error message).
    Understands ~, relative paths (to `base`) and file:// URIs.
    """
    typed = (text or '').strip()
    if not typed:
        return None, 'Type a path first'
    if typed.startswith('file://'):
        typed = Gio.File.new_for_uri(typed).get_path() or typed
    typed = os.path.expanduser(typed)
    if not os.path.isabs(typed):
        typed = os.path.join(base, typed)
    typed = os.path.normpath(typed)
    if os.path.isdir(typed):
        return 'dir', typed
    if os.path.exists(typed):
        return 'file', typed
    return None, f'“{typed}” does not exist'


def breadcrumbs(path):
    """[(label, path), ...] from the root down to `path`."""
    path = os.path.normpath(path) or '/'
    crumbs = [('/', '/')]
    current = ''
    for part in [p for p in path.split('/') if p]:
        current = current + '/' + part
        crumbs.append((part, current))
    return crumbs


# ============================================================================ actions
def open_path(path, content_type=''):
    """Open a file with xdg-open (any desktop). Returns (ok, error message). For a file in a cloud mount whose type is known the
    default application of that type is started directly: xdg-open would first read the remote file to find out what it is."""
    if content_type and is_remote(path):
        try:
            app = Gio.AppInfo.get_default_for_type(content_type, False)
            if app is not None and app.launch([Gio.File.new_for_path(path)], None):
                return True, ''
        except GLib.Error:
            pass
    exe = shutil.which('xdg-open')
    if exe:
        try:
            proc = Gio.Subprocess.new(
                [exe, path], Gio.SubprocessFlags.STDOUT_SILENCE | Gio.SubprocessFlags.STDERR_SILENCE)
            proc.wait_async(None, lambda p, r: None)  # reap the child so it never lingers as a zombie
            return True, ''
        except GLib.Error as error:
            return False, f'xdg-open failed: {error.message}'
    try:
        Gio.AppInfo.launch_default_for_uri(Gio.File.new_for_path(path).get_uri(), None)
        return True, ''
    except GLib.Error as error:
        return False, f'xdg-open is not installed and the fallback failed: {error.message}'


def validate_name(name):
    if not name or not name.strip():
        return 'The name cannot be empty'
    if name in ('.', '..') or '/' in name or '\0' in name:
        return 'That name is not allowed'
    if len(name.encode('utf-8')) > 255:
        return 'That name is too long'
    return ''


def rename(path, new_name, callback):
    """Rename within the same folder. callback(ok, new_path_or_error_message)."""
    problem = validate_name(new_name)
    if problem:
        callback(False, problem)
        return
    new_name = new_name.strip()
    if new_name == os.path.basename(path):
        callback(True, path)
        return

    def done(source, result):
        try:
            renamed = source.set_display_name_finish(result)
            callback(True, renamed.get_path() or os.path.join(os.path.dirname(path), new_name))
        except GLib.Error as error:
            if error.matches(Gio.io_error_quark(), Gio.IOErrorEnum.EXISTS):
                callback(False, f'“{new_name}” already exists here')
            else:
                callback(False, error.message)

    Gio.File.new_for_path(path).set_display_name_async(new_name, GLib.PRIORITY_DEFAULT, None, done)


def trash(path, callback):
    """Move to the trash. callback(ok, error message)."""
    def done(source, result):
        try:
            source.trash_finish(result)
            callback(True, '')
        except GLib.Error as error:
            callback(False, error.message)

    Gio.File.new_for_path(path).trash_async(GLib.PRIORITY_DEFAULT, None, done)


# ============================================================================ properties
def format_mode(mode):
    return statmod.filemode(mode)


def describe(path, on_info, on_count=None):
    """
    Details for the Properties window. on_info(dict | None, error) is called once; for folders on_count(n) follows
    with the number of items. The dict maps labels to display strings (insertion order is the display order).
    """
    attrs = ('standard::*,time::modified,time::access,time::created,unix::mode,owner::user,owner::group')
    gfile = Gio.File.new_for_path(path)

    def got_info(source, result):
        try:
            info = source.query_info_finish(result)
        except GLib.Error as error:
            on_info(None, error.message)
            return
        is_dir = info.get_file_type() == Gio.FileType.DIRECTORY
        ctype = info.get_attribute_string('standard::content-type') or info.get_attribute_string('standard::fast-content-type') or ''
        details = {}
        details['Name'] = info.get_display_name() or os.path.basename(path)
        details['Type'] = (Gio.content_type_get_description(ctype) if ctype else 'Unknown') + (f'  ({ctype})' if ctype else '')
        if info.get_is_symlink():
            target = info.get_symlink_target()
            details['Link to'] = target or '?'
        details['Location'] = os.path.dirname(path) or '/'
        if not is_dir:
            size = info.get_size()
            from .foldertools import format_size
            details['Size'] = f'{format_size(size)}  ({size:,} bytes)'
        else:
            details['Contains'] = 'Counting…'
        for label, key in (('Modified', 'time::modified'), ('Accessed', 'time::access'), ('Created', 'time::created')):
            if info.has_attribute(key):
                when = GLib.DateTime.new_from_unix_local(info.get_attribute_uint64(key))
                if when is not None:
                    details[label] = when.format('%x %X')
        if info.has_attribute('unix::mode'):
            mode = info.get_attribute_uint32('unix::mode')
            details['Permissions'] = f'{format_mode(mode)}  ({mode & 0o7777:04o})'
        owner = info.get_attribute_string('owner::user')
        group = info.get_attribute_string('owner::group')
        if owner or group:
            details['Owner'] = f'{owner or "?"} : {group or "?"}'
        on_info(details, '')
        if is_dir and on_count:
            _count_children(path, on_count)

    gfile.query_info_async(attrs, Gio.FileQueryInfoFlags.NONE, GLib.PRIORITY_DEFAULT, None, got_info)


def _count_children(path, on_count):
    state = {'n': 0}

    def chunk(enumerator, result):
        try:
            infos = enumerator.next_files_finish(result)
        except GLib.Error:
            on_count(None)
            return
        if infos:
            state['n'] += len(infos)
            enumerator.next_files_async(512, GLib.PRIORITY_DEFAULT, None, chunk)
        else:
            on_count(state['n'])

    def opened(source, result):
        try:
            enumerator = source.enumerate_children_finish(result)
        except GLib.Error:
            on_count(None)
            return
        enumerator.next_files_async(512, GLib.PRIORITY_DEFAULT, None, chunk)

    Gio.File.new_for_path(path).enumerate_children_async(
        'standard::name', Gio.FileQueryInfoFlags.NOFOLLOW_SYMLINKS, GLib.PRIORITY_DEFAULT, None, opened)
