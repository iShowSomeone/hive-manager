# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Hive Manager's OWN file cache for cloud files: whole copies of files, in ~/.cache/hive-manager/cloud-files/, with a size limit the
# user chooses (Preferences > Cloud). It is independent of rclone's VFS cache (which only buffers what applications read and write
# through the mounted folder and is managed by rclone): this one is filled by Hive on purpose (when you open a file, with a progress
# bar you can cancel), is predictable (a copy is used only if the remote file still has the same size and modification time), and is
# also used for thumbnails and previews of files you already opened, without touching the network.
#
# Rules: one copy per cloud file; least-recently-used copies are removed when the limit is reached (a copy used in the last two
# minutes is kept while anything older can go); a file bigger than the limit is never cached; files are stored read-only (0400) in
# private folders (0700): they are readable copies, not an editing location. GTK-free; thread-safe.

import os
import re
import shutil
import sqlite3
import threading
import time

from .. import hashing

CHUNK = 1024 * 1024
GRACE_SECONDS = 120                     # a copy used this recently is not evicted while older copies exist
LIMITS_MB = ('off', '256', '1024', '5120', '20480', '51200')


class CacheError(Exception):
    """code: off | too_big | no_room | cancelled | changed | io | missing"""

    def __init__(self, code, message=''):
        super().__init__(message or code)
        self.code, self.message = code, message or code


def default_root():
    base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    return os.path.join(base, 'hive-manager', 'cloud-files')


def safe_name(name):
    cleaned = re.sub(r'[\x00-\x1f/\\]', '_', os.path.basename(str(name or '')).strip())
    return cleaned if cleaned not in ('', '.', '..') else 'file'


def _entry_id(account, rel):
    return hashing.new('sha1', f'{account}\0{rel}'.encode('utf-8', 'surrogateescape')).hexdigest()[:20]


class FileCache:
    def __init__(self, root=None, limit_bytes=1024 ** 3, clock=time.time):
        self.root = root or default_root()
        self.limit = limit_bytes
        self._clock = clock
        self._lock = threading.RLock()
        self._db = None
        self._broken = False
        self._reserved = 0
        self._index = None               # (account, rel) -> (size, mtime, path)

    # ------------------------------------------------------------------ storage
    def _files(self):
        return os.path.join(self.root, 'files')

    def _conn(self):
        if self._db is not None:
            return self._db
        if self._broken:
            return None
        try:
            os.makedirs(self._files(), mode=0o700, exist_ok=True)
            os.chmod(self.root, 0o700)
            path = os.path.join(self.root, 'index.sqlite')
            fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
            os.close(fd)
            db = sqlite3.connect(path, check_same_thread=False, timeout=5.0)
            db.execute('PRAGMA synchronous=OFF')
            db.execute('CREATE TABLE IF NOT EXISTS files (account TEXT NOT NULL, rel TEXT NOT NULL, id TEXT, name TEXT, size INTEGER, '
                       'mtime INTEGER, bytes INTEGER, fetched REAL, used REAL, PRIMARY KEY (account, rel))')
            db.commit()
            self._db = db
            self._purge_partials()
        except (OSError, sqlite3.Error):
            self._broken = True
            return None
        return self._db

    def _purge_partials(self):
        """A crash can leave `.part-*` files: remove them (they belong to no entry)."""
        try:
            for folder in os.listdir(self._files()):
                full = os.path.join(self._files(), folder)
                if os.path.isdir(full):
                    for name in os.listdir(full):
                        if name.startswith('.part-'):
                            os.unlink(os.path.join(full, name))
        except OSError:
            pass

    def close(self):
        with self._lock:
            if self._db is not None:
                try:
                    self._db.close()
                except sqlite3.Error:
                    pass
            self._db = None
            self._index = None

    def _path_of(self, entry_id, name):
        return os.path.join(self._files(), entry_id, name)

    def _load_index(self, db):
        if self._index is None:
            self._index = {}
            for account, rel, entry_id, name, size, mtime in db.execute('SELECT account, rel, id, name, size, mtime FROM files'):
                self._index[(account, rel)] = (size, mtime, self._path_of(entry_id, name))
        return self._index

    # ------------------------------------------------------------------ lookups (cheap: in memory)
    def lookup(self, account, rel, size, mtime, touch=True):
        """The path of a valid cached copy (same size and modification time as the remote file now), or None."""
        with self._lock:
            db = self._conn()
            if db is None:
                return None
            found = self._load_index(db).get((account, rel))
            if not found or found[0] != size or found[1] != int(mtime):
                return None
            if not os.path.isfile(found[2]) or os.path.getsize(found[2]) != size:
                self._forget(db, account, rel)                       # the copy vanished or was damaged
                return None
            if touch:
                db.execute('UPDATE files SET used=? WHERE account=? AND rel=?', (self._clock(), account, rel))
                db.commit()
            return found[2]

    def lookup_any(self, account, rel, mtime):
        """For thumbnails and previews, where only the modification time is at hand: the copy when its mtime matches."""
        with self._lock:
            db = self._conn()
            if db is None:
                return None
            found = self._load_index(db).get((account, rel))
            if not found or found[1] != int(mtime) or not os.path.isfile(found[2]):
                return None
            return found[2]

    # ------------------------------------------------------------------ fetch
    def fetch(self, account, rel, source, progress=None, cancelled=None):
        """Make sure a valid copy of `source` (a file in the mounted cloud folder) exists. -> its path. Blocking: run it in a worker.
        progress(bytes_done) is called now and then; cancelled() -> True aborts (CacheError 'cancelled', nothing is kept)."""
        if self.limit <= 0:
            raise CacheError('off', 'The file cache is switched off.')
        try:
            stat = os.stat(source)
        except OSError as exc:
            raise CacheError('missing', exc.strerror or str(exc))
        size, mtime = stat.st_size, int(stat.st_mtime)
        with self._lock:
            hit = self.lookup(account, rel, size, mtime)
        if hit:
            if progress:
                progress(size)
            return hit
        if size > self.limit:
            raise CacheError('too_big', 'This file is bigger than the file cache limit.')
        name = safe_name(os.path.basename(rel) or source)
        entry_id = _entry_id(account, rel)
        folder = os.path.join(self._files(), entry_id)
        with self._lock:
            db = self._conn()
            if db is None:
                raise CacheError('io', 'The file cache is not available.')
            if not self._make_room(db, size, keep=(account, rel)):
                raise CacheError('no_room', 'Not enough room in the file cache (recently used files are kept).')
            self._reserved += size
        part = os.path.join(folder, f'.part-{os.getpid()}-{threading.get_ident()}')
        try:
            os.makedirs(folder, mode=0o700, exist_ok=True)
            copied = 0
            with open(source, 'rb') as src, open(part, 'wb') as dst:
                while True:
                    if cancelled and cancelled():
                        raise CacheError('cancelled', 'Cancelled.')
                    block = src.read(CHUNK)
                    if not block:
                        break
                    dst.write(block)
                    copied += len(block)
                    if progress:
                        progress(copied)
                dst.flush()
                os.fsync(dst.fileno())
            after = os.stat(source)
            if copied != size or after.st_size != size or int(after.st_mtime) != mtime:
                raise CacheError('changed', 'The file changed while it was being downloaded. Try again.')
            final = os.path.join(folder, name)
            os.chmod(part, 0o400)
            with self._lock:
                for old in os.listdir(folder):                        # an older version of the same file
                    if old != os.path.basename(part):
                        try:
                            os.chmod(os.path.join(folder, old), 0o600)
                            os.unlink(os.path.join(folder, old))
                        except OSError:
                            pass
                os.replace(part, final)
                now = self._clock()
                db = self._conn()
                db.execute('INSERT OR REPLACE INTO files (account, rel, id, name, size, mtime, bytes, fetched, used) VALUES (?,?,?,?,?,?,?,?,?)',
                           (account, rel, entry_id, name, size, mtime, size, now, now))
                db.commit()
                self._load_index(db)[(account, rel)] = (size, mtime, final)
            return final
        except CacheError:
            self._discard(part)
            raise
        except OSError as exc:
            self._discard(part)
            raise CacheError('io', exc.strerror or str(exc))
        finally:
            with self._lock:
                self._reserved = max(0, self._reserved - size)

    @staticmethod
    def _discard(part):
        try:
            os.unlink(part)
        except OSError:
            pass

    # ------------------------------------------------------------------ limit / eviction
    def _total(self, db):
        return int(db.execute('SELECT COALESCE(SUM(bytes),0) FROM files').fetchone()[0])

    def _make_room(self, db, needed, keep=None):
        """Evict least-recently-used copies until `needed` more bytes fit. A copy used within GRACE_SECONDS goes last, and only when
        nothing older is left. -> False when it still does not fit."""
        used = self._total(db) + self._reserved
        if used + needed <= self.limit:
            return True
        now = self._clock()
        rows = db.execute('SELECT account, rel, bytes, used FROM files ORDER BY used ASC').fetchall()
        old = [r for r in rows if now - r[3] > GRACE_SECONDS and (r[0], r[1]) != keep]
        for account, rel, size, _used in old:
            if used + needed <= self.limit:
                break
            self._forget(db, account, rel)
            used -= size
        return used + needed <= self.limit

    def _forget(self, db, account, rel):
        row = db.execute('SELECT id FROM files WHERE account=? AND rel=?', (account, rel)).fetchone()
        db.execute('DELETE FROM files WHERE account=? AND rel=?', (account, rel))
        db.commit()
        if self._index is not None:
            self._index.pop((account, rel), None)
        if row:
            self._rmtree(os.path.join(self._files(), row[0]))

    @staticmethod
    def _rmtree(folder):
        try:
            for name in os.listdir(folder):
                try:
                    os.chmod(os.path.join(folder, name), 0o600)
                except OSError:
                    pass
            shutil.rmtree(folder, ignore_errors=True)
        except OSError:
            pass

    def set_limit(self, limit_bytes):
        with self._lock:
            self.limit = max(0, int(limit_bytes))
            db = self._conn()
            if db is None:
                return
            if self.limit == 0:
                self.clear()
            else:
                self._make_room(db, 0)

    # ------------------------------------------------------------------ housekeeping
    def usage(self):
        """-> (bytes used, files stored)."""
        with self._lock:
            db = self._conn()
            if db is None:
                return 0, 0
            return self._total(db), int(db.execute('SELECT COUNT(*) FROM files').fetchone()[0])

    def clear(self, account=None):
        with self._lock:
            db = self._conn()
            if db is None:
                return
            query, args = ('SELECT account, rel FROM files', ()) if account is None else ('SELECT account, rel FROM files WHERE account=?', (account,))
            for acc, rel in db.execute(query, args).fetchall():
                self._forget(db, acc, rel)

    def remove(self, account, rel):
        with self._lock:
            db = self._conn()
            if db is not None:
                self._forget(db, account, rel)


cache = FileCache()
