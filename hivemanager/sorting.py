# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Sorting and kind filtering of directory entries (pure functions).

from .filetypes import KIND_LABELS
from .lens import natural_key

KIND_FILTERS = [('all', 'All'), ('folder', 'Folders'), ('image', 'Images'), ('text', 'Documents'), ('audio', 'Audio'),
                ('video', 'Video'), ('archive', 'Archives'), ('file', 'Other')]


def sort_entries(entries, key='name', descending=False, folders_first=True):
    """Return a new sorted list. Ties always fall back to the natural name order so the result is stable.
    Each name's natural key is computed once (decorated sort) instead of once per pass."""
    from . import perflog
    with perflog.perf.span('sort_entries', n=len(entries)):
        pairs = [(natural_key(e.name), e) for e in entries]
        pairs.sort(key=_first)
        if key == 'size':
            pairs.sort(key=lambda p: p[1].size, reverse=descending)
        elif key == 'date':
            pairs.sort(key=lambda p: p[1].mtime, reverse=descending)
        elif key == 'type':
            pairs.sort(key=lambda p: (KIND_LABELS.get(p[1].kind, p[1].kind), (p[1].name.rsplit('.', 1)[-1].casefold() if '.' in p[1].name else '')),
                       reverse=descending)
        elif descending:
            pairs.sort(key=_first, reverse=True)
        if folders_first:
            pairs.sort(key=lambda p: not p[1].is_dir)       # stable: keeps the order chosen above inside each group
        return [entry for _key, entry in pairs]


def _first(pair):
    return pair[0]


def filter_kind(entries, kind):
    if kind == 'all':
        return list(entries)
    return [e for e in entries if e.kind == kind]
