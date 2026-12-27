# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Deep search: looks through a folder AND every subfolder (names, optionally file contents) in a worker thread and streams the matches to
# the UI in batches, with progress. The rules (what matches, filters, content test) are plain functions so they are unit-tested.
#
# Query syntax: several words = ALL of them must appear in the name ("report 2026"); `*` and `?` make it a wildcard pattern matched
# against the whole name ("*.png", "IMG_20??*"); the case is ignored unless "Match case" is on. With "Search inside files" a file also
# matches when its TEXT contains the whole query (binary files and files over 2 MB are skipped).

import fnmatch
import os
import threading
import time

from gi.repository import GLib

from . import runtime
from .fs import classify, entry_from_path

MAX_RESULTS = 10000
MAX_DIRS = 400000                 # a runaway guard, far beyond any real tree
BATCH = 60
PROGRESS_EVERY = 0.2              # seconds between progress reports
CONTENT_MAX_BYTES = 2 * 1024 * 1024
SNIPPET = 90
SKIP_TREES = ('/proc', '/sys', '/dev', '/run', '/snap')          # virtual or enormous: searching them helps nobody

KINDS = ('any', 'folder', 'text', 'image', 'audio', 'video', 'archive', 'file')
MODIFIED = ('any', 'today', 'week', 'month', 'year')
SIZES = ('any', 'small', 'medium', 'large', 'huge')
SIZE_RANGES = {'any': (0, None), 'small': (0, 1 << 20), 'medium': (1 << 20, 100 << 20), 'large': (100 << 20, 1 << 30), 'huge': (1 << 30, None)}
MODIFIED_SECONDS = {'today': 86400, 'week': 7 * 86400, 'month': 30 * 86400, 'year': 365 * 86400}


class SearchSpec:
    """Everything that decides what a search finds. Treat as immutable: build a new one when anything changes."""

    def __init__(self, query='', contents=False, match_case=False, kind='any', modified='any', size='any', show_hidden=False):
        self.query = (query or '').strip()
        self.contents = bool(contents)
        self.match_case = bool(match_case)
        self.kind = kind if kind in KINDS else 'any'
        self.modified = modified if modified in MODIFIED else 'any'
        self.size = size if size in SIZES else 'any'
        self.show_hidden = bool(show_hidden)

    def key(self):
        return (self.query, self.contents, self.match_case, self.kind, self.modified, self.size, self.show_hidden)

    def __eq__(self, other):
        return isinstance(other, SearchSpec) and self.key() == other.key()

    def __hash__(self):
        return hash(self.key())

    def has_filters(self):
        return self.kind != 'any' or self.modified != 'any' or self.size != 'any'

    def is_empty(self):
        """Nothing to look for: no words and no filter (a filter alone - e.g. 'all images' - is a valid search)."""
        return not self.query and not self.has_filters()

    def terms(self):
        text = self.query if self.match_case else self.query.casefold()
        return text.split()

    def is_pattern(self):
        return any(ch in self.query for ch in '*?')

    def needs_stat(self):
        return self.modified != 'any' or self.size != 'any'


def name_matches(name, spec):
    """Does a file NAME satisfy the words / wildcard of `spec`? (No query: every name does.)"""
    if not spec.query:
        return True
    if spec.is_pattern():
        pattern = spec.query if spec.match_case else spec.query.casefold()
        return fnmatch.fnmatchcase(name if spec.match_case else name.casefold(), pattern)
    subject = name if spec.match_case else name.casefold()
    return all(term in subject for term in spec.terms())


def kind_matches(spec, name, is_dir):
    if spec.kind == 'any':
        return True
    return classify('', name, is_dir) == spec.kind


def stat_matches(spec, is_dir, size, mtime, now=None):
    """The size / date filters. A size filter never matches folders (they have no size)."""
    if spec.modified != 'any':
        cutoff = (now if now is not None else time.time()) - MODIFIED_SECONDS[spec.modified]
        if mtime < cutoff:
            return False
    if spec.size != 'any':
        if is_dir:
            return False
        low, high = SIZE_RANGES[spec.size]
        if size < low or (high is not None and size >= high):
            return False
    return True


def looks_binary(chunk):
    return b'\0' in chunk[:4096]


def content_match(path, spec):
    """(line number, snippet) of the first line of the file that contains the whole query, or None. Binary and large files are skipped."""
    needle = spec.query if spec.match_case else spec.query.casefold()
    if not needle:
        return None
    try:
        with open(path, 'rb') as handle:
            head = handle.read(4096)
            if looks_binary(head):
                return None
            data = head + handle.read(CONTENT_MAX_BYTES - len(head))
    except OSError:
        return None
    text = data.decode('utf-8', errors='ignore')
    haystack = text if spec.match_case else text.casefold()
    index = haystack.find(needle)
    if index < 0:
        return None
    line_no = text.count('\n', 0, index) + 1
    start = text.rfind('\n', 0, index) + 1
    end = text.find('\n', index)
    line = text[start:end if end >= 0 else len(text)].strip()
    return line_no, (line[:SNIPPET] + '…') if len(line) > SNIPPET else line


def describe(spec):
    """Short text of the active filters for the status line, e.g. 'Images · past 7 days'."""
    labels = {'folder': 'Folders', 'text': 'Documents', 'image': 'Images', 'audio': 'Audio', 'video': 'Video', 'archive': 'Archives', 'file': 'Other files'}
    when = {'today': 'today', 'week': 'past 7 days', 'month': 'past 30 days', 'year': 'past year'}
    sizes = {'small': '< 1 MB', 'medium': '1–100 MB', 'large': '100 MB–1 GB', 'huge': '> 1 GB'}
    parts = [labels[spec.kind]] if spec.kind in labels else []
    if spec.modified in when:
        parts.append(when[spec.modified])
    if spec.size in sizes:
        parts.append(sizes[spec.size])
    return ' · '.join(parts)


def test_entry(name, is_dir, spec, path=None, stat=None, now=None):
    """(matches?, note) for one directory entry. `stat` is a callable returning an os.stat_result (only called when a size / date filter is
    set). A file that fails the name test still matches when `spec.contents` is on and its text holds the query; `note` then says where."""
    if not kind_matches(spec, name, is_dir):
        return False, ''
    note = ''
    if not name_matches(name, spec):
        if not (spec.contents and spec.query and not is_dir and not spec.is_pattern() and path):
            return False, ''
        hit = content_match(path, spec)
        if hit is None:
            return False, ''
        note = f'L{hit[0]}: {hit[1]}'
    if spec.needs_stat():
        try:
            info = stat()
        except OSError:
            return False, ''
        if not stat_matches(spec, is_dir, info.st_size, info.st_mtime, now):
            return False, ''
    return True, note


class DeepSearch:
    """start() cancels the previous search. on_batch(entries), on_progress(folders, found) and on_done(total, truncated, folders) run on
    the main loop."""

    def __init__(self):
        self._token = None

    def cancel(self):
        if self._token is not None:
            self._token['stop'] = True
            self._token = None

    def running(self):
        return self._token is not None and not self._token.get('done')

    def start(self, root, spec, on_batch, on_done, on_progress=None):
        self.cancel()
        token = {'stop': False, 'done': False}
        self._token = token
        threading.Thread(target=self._run, args=(root, spec, token, on_batch, on_done, on_progress), daemon=True).start()

    def _run(self, root, spec, token, on_batch, on_done, on_progress):
        pending, total, folders = [], 0, 0
        try:
            limit = max(1, int(runtime.get('search_max_results', MAX_RESULTS)))
        except (TypeError, ValueError):
            limit = MAX_RESULTS
        truncated = False
        from .cloud import policy as cloud_policy
        flat = cloud_policy.search_is_flat(root)          # a cloud folder: do not walk the remote tree
        stack = [root]
        seen = set()
        last_report = 0.0
        now = time.time()
        while stack and not token['stop']:
            directory = stack.pop()
            try:
                real = os.path.realpath(directory)
                if real in seen or real in SKIP_TREES:
                    continue
                seen.add(real)
                with os.scandir(directory) as it:
                    children = list(it)
            except OSError:
                continue
            folders += 1
            if folders >= MAX_DIRS:
                truncated = True
                break
            children.sort(key=lambda c: c.name.casefold(), reverse=True)           # the stack pops the LAST item first: A-Z order
            for child in children:
                if token['stop']:
                    break
                if child.name.startswith('.') and not spec.show_hidden:
                    continue
                try:
                    is_dir = child.is_dir(follow_symlinks=False)
                except OSError:
                    continue
                matched, note = test_entry(child.name, is_dir, spec, child.path, lambda c=child: c.stat(follow_symlinks=False), now)
                if matched:
                    relative = os.path.relpath(os.path.dirname(child.path), root)
                    where = '' if relative == '.' else relative
                    pending.append(entry_from_path(child.path, subtitle=where + ('  ·  ' if where and note else '') + note))
                    total += 1
                    if len(pending) >= BATCH:
                        self._push(token, on_batch, pending)
                        pending = []
                    if total >= limit:
                        truncated = True
                        stack.clear()
                        break
                if is_dir and not flat:
                    stack.append(child.path)
            moment = time.monotonic()
            if on_progress is not None and moment - last_report >= PROGRESS_EVERY:
                last_report = moment
                GLib.idle_add(lambda f=folders, t=total: (None if token['stop'] else on_progress(f, t)) or GLib.SOURCE_REMOVE)
        if pending:
            self._push(token, on_batch, pending)

        def finish():
            token['done'] = True
            if not token['stop']:
                on_done(total, truncated, folders)
            return GLib.SOURCE_REMOVE
        GLib.idle_add(finish)

    @staticmethod
    def _push(token, on_batch, batch):
        GLib.idle_add(lambda b=list(batch): (None if token['stop'] else on_batch(b)) or GLib.SOURCE_REMOVE)
