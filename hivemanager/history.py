# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Back / forward navigation history (pure).


class History:
    def __init__(self, limit=200):
        self._items = []
        self._index = -1
        self._limit = limit

    @property
    def current(self):
        return self._items[self._index] if 0 <= self._index < len(self._items) else None

    def push(self, location):
        """Visit a new location: drops the forward part; a repeat of the current location is ignored."""
        if self.current == location:
            return
        del self._items[self._index + 1:]
        self._items.append(location)
        if len(self._items) > self._limit:
            del self._items[0]
        self._index = len(self._items) - 1

    def can_back(self):
        return self._index > 0

    def can_forward(self):
        return 0 <= self._index < len(self._items) - 1

    def back(self):
        if not self.can_back():
            return None
        self._index -= 1
        return self._items[self._index]

    def forward(self):
        if not self.can_forward():
            return None
        self._index += 1
        return self._items[self._index]
