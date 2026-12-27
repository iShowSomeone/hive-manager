# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A PERMANENT cache of cloud folder LISTINGS (names, sizes, dates; never file contents): ~/.cache/hive-manager/cloud-listings.sqlite.
# Why: listing a cloud folder is a network round trip (300-650 ms in the perf log, sometimes 10-35 s), and rclone's own folder cache lives
# in memory only (gone at every unmount). With this cache a folder opens at once from disk, also after a restart, and the real listing
# is fetched in the background and replaces it ("stale-while-revalidate"). The size limit is chosen by the user (Preferences > Cloud);
# the oldest-used folders are dropped first. The file holds file NAMES, so it is private (mode 0600, folder 0700).
# GTK-free; thread-safe.

import json
import os
import sqlite3
import threading
import time
import zlib

LIMITS_MB = ('off', '25', '100', '500', '2000')


def default_path():
    base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    return os.path.join(base, 'hive-manager', 'cloud-listings.sqlite')


class ListingCache:
    def __init__(self, path=None, limit_bytes=100 * 1024 * 1024):
        self.path = path or default_path()
        self.limit = limit_bytes
        self._lock = threading.RLock()
        self._db = None
        self._broken = False

    # ------------------------------------------------------------------ storage
    def _conn(self):
        if self._db is not None:
            return self._db
        if self._broken:
            return None
        try:
            folder = os.path.dirname(self.path)
            os.makedirs(folder, mode=0o700, exist_ok=True)
            fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o600)
            os.close(fd)
            os.chmod(self.path, 0o600)
            db = sqlite3.connect(self.path, check_same_thread=False, timeout=5.0)
            db.execute('PRAGMA synchronous=OFF')                 # a cache: losing the last write is harmless
            db.execute('PRAGMA journal_mode=WAL')
            db.execute('CREATE TABLE IF NOT EXISTS listings (account TEXT NOT NULL, rel TEXT NOT NULL, fetched REAL, used REAL, '
                       'bytes INTEGER, blob BLOB, PRIMARY KEY (account, rel))')
            db.execute('CREATE INDEX IF NOT EXISTS listings_used ON listings (used)')
            db.commit()
            self._db = db
        except (OSError, sqlite3.Error):
            self._broken = True                                  # no cache is better than no folder
            return None
        return self._db

    def close(self):
        with self._lock:
            if self._db is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
            self._db = None

    # ------------------------------------------------------------------ API
    def get(self, account, rel, touch=True):
        """-> list of rows [name, is_dir, content_type, size, mtime, hidden, symlink] or None. `touch=False` is a pure read (no write
        transaction): the interface thread uses it and stamps the folder as used later, from a worker (see touch())."""
        with self._lock:
            db = self._conn()
            if db is None:
                return None
            try:
                row = db.execute('SELECT blob FROM listings WHERE account=? AND rel=?', (account, rel)).fetchone()
                if row is None:
                    return None
                rows = json.loads(zlib.decompress(row[0]).decode('utf-8'))
                if touch:
                    db.execute('UPDATE listings SET used=? WHERE account=? AND rel=?', (time.time(), account, rel))
                    db.commit()
                return rows if isinstance(rows, list) else None
            except (sqlite3.Error, zlib.error, ValueError):
                return None

    def touch(self, account, rel):
        """Mark a folder as just used (the oldest-used folders are dropped first when the cache is full)."""
        with self._lock:
            db = self._conn()
            if db is None:
                return
            try:
                db.execute('UPDATE listings SET used=? WHERE account=? AND rel=?', (time.time(), account, rel))
                db.commit()
            except sqlite3.Error:
                pass

    def put(self, account, rel, rows):
        if self.limit <= 0:
            return
        blob = zlib.compress(json.dumps(rows, separators=(',', ':'), ensure_ascii=False).encode('utf-8'), 6)
        size = len(blob) + len(account) + len(rel) + 80
        if size > self.limit // 4:
            return                                               # one giant folder must not evict everything else
        with self._lock:
            db = self._conn()
            if db is None:
                return
            try:
                now = time.time()
                db.execute('INSERT OR REPLACE INTO listings (account, rel, fetched, used, bytes, blob) VALUES (?,?,?,?,?,?)',
                           (account, rel, now, now, size, blob))
                db.commit()
                self._trim(db)
            except sqlite3.Error:
                pass

    def _trim(self, db):
        total = db.execute('SELECT COALESCE(SUM(bytes),0) FROM listings').fetchone()[0]
        if total <= self.limit:
            return
        target = int(self.limit * 0.9)                           # leave headroom so the next put does not trim again
        for rowid_account, rel, size in db.execute('SELECT account, rel, bytes FROM listings ORDER BY used ASC').fetchall():
            if total <= target:
                break
            db.execute('DELETE FROM listings WHERE account=? AND rel=?', (rowid_account, rel))
            total -= size
        db.commit()

    def set_limit(self, limit_bytes):
        with self._lock:
            self.limit = max(0, int(limit_bytes))
            db = self._conn()
            if db is None:
                return
            if self.limit == 0:
                self.clear()
            else:
                self._trim(db)

    def usage(self):
        """-> (bytes used, folders stored)."""
        with self._lock:
            db = self._conn()
            if db is None:
                return 0, 0
            try:
                total, count = db.execute('SELECT COALESCE(SUM(bytes),0), COUNT(*) FROM listings').fetchone()
                return int(total), int(count)
            except sqlite3.Error:
                return 0, 0

    def clear(self, account=None):
        with self._lock:
            db = self._conn()
            if db is None:
                return
            try:
                if account is None:
                    db.execute('DELETE FROM listings')
                else:
                    db.execute('DELETE FROM listings WHERE account=?', (account,))
                db.commit()
                db.execute('VACUUM')
            except sqlite3.Error:
                pass


cache = ListingCache()
