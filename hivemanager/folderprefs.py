# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Per-folder memory (pure): the sort order a folder was last shown with, plus the tabs of the last session. Small, capped and
# sanitised so a hand-edited config can never break start-up.

from collections import OrderedDict

from .themes import SORT_KEYS

MAX_FOLDERS = 400
MAX_TABS = 24
VIEW_CHOICES = ('list', 'grid', 'columns', 'hive')


class FolderPrefs:
    def __init__(self, data=None):
        self._data = OrderedDict()
        if isinstance(data, dict):
            for path, value in data.items():
                if not (isinstance(path, str) and isinstance(value, dict)):
                    continue
                clean = {}
                if value.get('sort_key') in SORT_KEYS:
                    clean = {'sort_key': value['sort_key'], 'sort_desc': bool(value.get('sort_desc', False))}
                if value.get('view_mode') in VIEW_CHOICES:
                    clean['view_mode'] = value['view_mode']
                if clean:
                    self._data[path] = clean
        while len(self._data) > MAX_FOLDERS:
            self._data.popitem(last=False)

    def __len__(self):
        return len(self._data)

    def __contains__(self, path):
        return path in self._data

    def sort_for(self, path, default):
        """(sort_key, sort_desc) remembered for `path`, else `default` (a (key, desc) pair)."""
        found = self._data.get(path)
        return (found['sort_key'], found['sort_desc']) if found and 'sort_key' in found else default

    def view_for(self, path, default):
        found = self._data.get(path)
        return found['view_mode'] if found and 'view_mode' in found else default

    def set_view(self, path, mode):
        if not path or mode not in VIEW_CHOICES:
            return
        entry = self._data.pop(path, {})
        entry['view_mode'] = mode
        self._data[path] = entry
        while len(self._data) > MAX_FOLDERS:
            self._data.popitem(last=False)

    def set_sort(self, path, key, desc):
        if not path or key not in SORT_KEYS:
            return
        entry = self._data.pop(path, {})
        entry.update({'sort_key': key, 'sort_desc': bool(desc)})
        self._data[path] = entry                                             # most recently used goes last
        while len(self._data) > MAX_FOLDERS:
            self._data.popitem(last=False)

    def forget(self, path):
        return self._data.pop(path, None) is not None

    def to_dict(self):
        return {path: dict(value) for path, value in self._data.items()}


def clean_session(data):
    """-> {'tabs': [location, ...], 'active': int}; anything malformed gives an empty session."""
    if not isinstance(data, dict):
        return {'tabs': [], 'active': 0}
    tabs = [t for t in (data.get('tabs') if isinstance(data.get('tabs'), list) else []) if isinstance(t, str) and t][:MAX_TABS]
    active = data.get('active')
    active = active if isinstance(active, int) and not isinstance(active, bool) and 0 <= active < len(tabs) else 0
    return {'tabs': tabs, 'active': active}
