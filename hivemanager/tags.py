# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Colour tags. Stored as the freedesktop / Dolphin extended attribute `user.xdg.tags` (comma separated) when the filesystem
# supports user xattrs, so other file managers see them; otherwise in ~/.config/hive-manager/tags.json (keyed by path).

import colorsys
import json
import os
import time

from . import atomicio, hashing
from .cloud import mountinfo
from .config import config_dir

XATTR = 'user.xdg.tags'
STANDARD = [('red', 'Red', (0.93, 0.36, 0.36)), ('orange', 'Orange', (0.96, 0.62, 0.25)), ('yellow', 'Yellow', (0.95, 0.82, 0.30)),
            ('green', 'Green', (0.40, 0.78, 0.46)), ('blue', 'Blue', (0.36, 0.58, 0.95)), ('purple', 'Purple', (0.67, 0.50, 0.92)),
            ('gray', 'Gray', (0.62, 0.64, 0.70))]
_COLORS = {key: rgb for key, _label, rgb in STANDARD}


def color_of(tag):
    """RGB of a tag: standard names have fixed colours, other tags get a stable colour from their name."""
    key = tag.strip().lower()
    if key in _COLORS:
        return _COLORS[key]
    hue = int(hashing.new('md5', key.encode()).hexdigest()[:4], 16) / 0xFFFF
    return colorsys.hsv_to_rgb(hue, 0.55, 0.92)


def clean(tags):
    seen, out = set(), []
    for tag in tags:
        tag = tag.strip().replace(',', ' ')
        if tag and tag.lower() not in seen:
            seen.add(tag.lower())
            out.append(tag)
    return out


class TagStore:
    def __init__(self, db_path=None):
        self._db_path = db_path or os.path.join(config_dir(), 'tags.json')
        self._db = None

    # ---- fallback database
    def _load(self):
        if self._db is None:
            self._db = {}
            try:
                with open(self._db_path, encoding='utf-8') as handle:
                    data = json.load(handle)
                self._db = {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, list)}
            except FileNotFoundError:
                pass
            except (ValueError, AttributeError):
                # damaged file: keep it aside, otherwise the next save would replace the user's tags with an empty database
                try:
                    os.replace(self._db_path, f'{self._db_path}.corrupt-{time.strftime("%Y%m%d-%H%M%S")}')
                except OSError:
                    pass
            except OSError:
                self._read_failed = True            # exists but unreadable: never overwritten (see _save)
        return self._db

    def _save(self):
        if getattr(self, '_read_failed', False):
            return
        try:
            atomicio.write_text(self._db_path, json.dumps(self._db, indent=1, ensure_ascii=False))
        except OSError:
            pass

    # ---- API
    def get(self, path):
        if mountinfo.is_cloud_path(path):                     # no xattrs there, and asking is a network round trip
            return clean(self._load().get(path, []))
        try:
            raw = os.getxattr(path, XATTR, follow_symlinks=False)
            return clean(raw.decode('utf-8', 'replace').split(','))
        except (OSError, AttributeError):
            pass
        return clean(self._load().get(path, []))

    def set(self, path, tags):
        tags = clean(tags)
        try:
            if mountinfo.is_cloud_path(path):
                raise OSError('cloud: kept in tags.json')
            if tags:
                os.setxattr(path, XATTR, ','.join(tags).encode('utf-8'), follow_symlinks=False)
            else:
                try:
                    os.removexattr(path, XATTR, follow_symlinks=False)
                except OSError:
                    pass
            self._load().pop(path, None)
            self._save()
            return
        except (OSError, AttributeError):
            pass
        db = self._load()
        if tags:
            db[path] = tags
        else:
            db.pop(path, None)
        self._save()

    def toggle(self, paths, tag):
        """Add `tag` to all `paths`, or remove it from all if every one already has it. Returns True when added."""
        have = [any(t.lower() == tag.lower() for t in self.get(p)) for p in paths]
        add = not all(have)
        for path in paths:
            current = [t for t in self.get(path) if t.lower() != tag.lower()]
            self.set(path, current + [tag] if add else current)
        return add

    def load_many(self, paths):
        """{path: [tags]} for the paths that have any (safe to call from a worker thread)."""
        out = {}
        for path in paths:
            tags = self.get(path)
            if tags:
                out[path] = tags
        return out

    def rename(self, old, new):
        db = self._load()
        if old in db:
            db[new] = db.pop(old)
            self._save()
