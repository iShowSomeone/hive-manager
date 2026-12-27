# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# File operations: copy, move, trash, delete, restore, new folder / file, with progress, cancel, conflict questions and an
# undo / redo history. Each operation runs in a worker thread using synchronous GIO / os calls (so a huge copy never blocks
# the UI); everything the UI sees is delivered on the GLib main loop. Operations run one at a time, in order.
#
# Undo vocabulary (steps), every step has an inverse:
#   ('move', a, b)  <->  ('move', b, a)        ('copy', b)  ->  ('trash', b)
#   ('trash', p)    <->  ('untrash', p)        ('mkdir', p) <->  ('rmdir', p)       ('mkfile', p) -> ('trash', p)

import errno
import os
import shutil
import threading
import time

from gi.repository import Gio, GLib

from . import archive as archive_tools
from . import trashbin
from .fs import is_remote, unique_name
from .log import log_error
from .perflog import perf

REPLACE, SKIP, KEEP, CANCEL = 'replace', 'skip', 'keep', 'cancel'


class OpCancelled(Exception):
    pass


def _default_name(key, fallback):
    """The name new folders / files start with (Preferences > Files); never empty, never a path."""
    from . import runtime
    text = str(runtime.get(key, '') or '').strip().replace('/', '-')
    return text or fallback


def numbered_name(directory, base):
    """'New Folder', 'New Folder 2', ... the first free name."""
    candidate = base
    counter = 2
    while os.path.lexists(os.path.join(directory, candidate)):
        stem, ext = os.path.splitext(base)
        candidate = f'{stem} {counter}{ext}'
        counter += 1
    return candidate


def walk_size(path):
    """(bytes, item_count) of a file or a whole tree, not following symlinks."""
    try:
        info = os.lstat(path)
    except OSError:
        return 0, 0
    if not os.path.isdir(path) or os.path.islink(path):
        return info.st_size, 1
    total, count = 0, 1
    stack = [path]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for child in it:
                    try:
                        if child.is_dir(follow_symlinks=False):
                            stack.append(child.path)
                            count += 1
                        else:
                            total += child.stat(follow_symlinks=False).st_size
                            count += 1
                    except OSError:
                        pass
        except OSError:
            pass
    return total, count


def inverse(step):
    kind = step[0]
    if kind == 'move':
        return ('move', step[2], step[1])
    if kind in ('copy', 'mkfile'):
        return ('trash', step[1])
    if kind == 'trash':
        return ('untrash', step[1])
    if kind == 'untrash':
        return ('trash', step[1])
    if kind == 'mkdir':
        return ('rmdir', step[1])
    if kind == 'rmdir':
        return ('mkdir', step[1])
    raise ValueError(kind)


class Operation:
    def __init__(self, kind, label):
        self.kind = kind
        self.label = label
        self.cancellable = Gio.Cancellable()
        self.total = 1
        self.done = 0
        self.state = 'queued'     # queued -> running -> done | failed | cancelled
        self.errors = []
        self.steps = []           # undo steps recorded while running
        self.results = []         # paths created / moved to (for selecting them afterwards)
        self.policy = None        # a remembered conflict answer ("apply to all")
        self.message = ''

    @property
    def fraction(self):
        return min(1.0, self.done / self.total) if self.total else 0.0

    def cancel(self):
        self.cancellable.cancel()

    @property
    def cancelled(self):
        return self.cancellable.is_cancelled()


class OpsManager:
    def __init__(self, ask_conflict, on_change, on_finished):
        """
        ask_conflict(src, dst, is_dir, respond): show a question, then call respond(choice, apply_all).
        on_change(op): progress / state changed (main loop). on_finished(op): an operation ended (main loop).
        """
        self._ask_conflict = ask_conflict
        self._on_change = on_change
        self._on_finished = on_finished
        self.ops = []
        self._queue = []
        self._running = None
        self._undo = []
        self._redo = []
        self._last_push = 0.0

    # ------------------------------------------------------------------ public API
    @property
    def active(self):
        return [op for op in self.ops if op.state in ('queued', 'running')]

    def can_undo(self):
        return bool(self._undo)

    def can_redo(self):
        return bool(self._redo)

    def undo_label(self):
        return self._undo[-1][0] if self._undo else ''

    def copy(self, sources, destination):
        return self._submit(Operation('copy', f'Copying {self._what(sources)}'), lambda op: self._do_transfer(op, sources, destination, False))

    def download(self, label, total, fetch, after=None):
        """A cancellable download into Hive's own file cache (shown in the same progress bar as copying). fetch(progress, cancelled) -> the
        local path (raises cloud.filecache.CacheError); after(op) runs on the main loop when it ended (op.results[0] is the copy)."""
        from .cloud import filecache
        op = Operation('download', label)
        op.total = max(1, int(total))

        def work(op):
            try:
                op.results = [fetch(lambda done: self._progress(op, absolute=done), lambda: op.cancelled)]
            except filecache.CacheError as exc:
                if exc.code == 'cancelled':
                    raise OpCancelled()
                op.errors.append(exc.message)
        return self._submit(op, work, after)

    def move(self, sources, destination):
        return self._submit(Operation('move', f'Moving {self._what(sources)}'), lambda op: self._do_transfer(op, sources, destination, True))

    def trash(self, paths):
        remote = bool(paths) and all(is_remote(p) for p in paths)
        label = f'Deleting {self._what(paths)}' if remote else f'Moving {self._what(paths)} to the Trash'
        return self._submit(Operation('trash', label), lambda op: self._do_trash(op, paths))

    def delete(self, paths):
        return self._submit(Operation('delete', f'Deleting {self._what(paths)}'), lambda op: self._do_delete(op, paths))

    def restore(self, names):
        """Restore trashed items by their name inside Trash/files."""
        return self._submit(Operation('restore', f'Restoring {len(names)} item(s)'), lambda op: self._do_restore(op, names))

    def new_folder(self, directory, name=None):
        return self._submit(Operation('mkdir', 'Creating a folder'), lambda op: self._do_create(op, directory, name or _default_name('new_folder_name', 'New Folder'), True))

    def new_file(self, directory, name=None):
        return self._submit(Operation('mkfile', 'Creating a file'), lambda op: self._do_create(op, directory, name or _default_name('new_file_name', 'New File'), False))

    def rename(self, path, new_path):
        """Record a rename that the UI already performed (so Ctrl+Z can undo it)."""
        self._undo.append((f'Rename “{os.path.basename(path)}”', [('move', path, new_path)]))
        self._redo.clear()

    def compress(self, paths, destination, key):
        return self._submit(Operation('compress', f'Compressing {self._what(paths)}'), lambda op: self._do_compress(op, paths, destination, key))

    def extract(self, archive_path, parent=None):
        return self._submit(Operation('extract', f'Extracting “{os.path.basename(archive_path)}”'),
                            lambda op: self._do_extract(op, archive_path, parent or os.path.dirname(archive_path)))

    def batch_rename(self, moves):
        """moves: ordered [(old_path, new_path)] (see batchrename.plan_moves)."""
        return self._submit(Operation('batchrename', f'Renaming {len(moves)} items'), lambda op: self._do_batch_rename(op, moves))

    def link(self, paths):
        return self._submit(Operation('link', f'Creating {self._what(paths)} link'), lambda op: self._do_link(op, paths))

    def undo(self):
        if not self._undo:
            return None
        label, steps = self._undo.pop()
        op = Operation('undo', f'Undoing: {label}')
        op.undo_record = (label, steps)
        return self._submit(op, lambda o: self._run_steps(o, [inverse(s) for s in reversed(steps)], record=False), after=lambda o: self._after_undo(o, label, steps))

    def redo(self):
        if not self._redo:
            return None
        label, steps = self._redo.pop()
        op = Operation('redo', f'Redoing: {label}')
        return self._submit(op, lambda o: self._run_steps(o, [inverse(inverse(s)) for s in steps], record=False), after=lambda o: self._after_redo(o, label, steps))

    # ------------------------------------------------------------------ queue
    @staticmethod
    def _what(items):
        return f'“{os.path.basename(items[0].rstrip("/"))}”' if len(items) == 1 else f'{len(items)} items'

    def _submit(self, op, work, after=None):
        op.work = work
        op.after = after
        self.ops.append(op)
        self._queue.append(op)
        self._pump()
        GLib.idle_add(self._notify, op)
        return op

    def _notify(self, op):
        self._on_change(op)
        return GLib.SOURCE_REMOVE

    def _pump(self):
        if self._running is not None or not self._queue:
            return
        op = self._queue.pop(0)
        if op.cancelled:
            op.state = 'cancelled'
            self._finish(op)
            return
        self._running = op
        op.state = 'running'
        threading.Thread(target=self._worker, args=(op,), daemon=True).start()

    def _worker(self, op):
        began = time.perf_counter()
        try:
            op.work(op)
            op.state = 'cancelled' if op.cancelled else ('failed' if op.errors and not op.results and not op.steps else 'done')
        except OpCancelled:
            op.state = 'cancelled'
        except Exception as exc:  # never let a worker die silently
            log_error(f'operation failed: {exc!r}')
            op.errors.append(str(exc))
            op.state = 'failed'
        op.done = op.total
        perf.record('op_' + str(op.kind), (time.perf_counter() - began) * 1000.0, {'items': op.total, 'state': op.state})
        GLib.idle_add(self._worker_done, op)

    def _worker_done(self, op):
        if op.state == 'done' and op.steps and op.kind not in ('undo', 'redo'):
            self._undo.append((op.label, list(op.steps)))
            del self._undo[:-100]
            self._redo.clear()
        if op.after:
            op.after(op)
        self._finish(op)
        return GLib.SOURCE_REMOVE

    def _after_undo(self, op, label, steps):
        if op.state == 'done' and not op.errors:
            self._redo.append((label, steps))
        elif op.errors:
            self._undo.append((label, steps))  # keep it so the user can retry after fixing the cause

    def _after_redo(self, op, label, steps):
        if op.state == 'done' and not op.errors:
            self._undo.append((label, steps))
        elif op.errors:
            self._redo.append((label, steps))

    def _finish(self, op):
        self._running = None
        self._on_change(op)
        self._on_finished(op)
        if len(self.ops) > 30:
            self.ops = [o for o in self.ops if o.state in ('queued', 'running')] + self.ops[-5:]
        self._pump()

    def _progress(self, op, amount=0, absolute=None):
        if absolute is not None:
            op.done = absolute
        else:
            op.done += amount
        now = time.monotonic()
        if now - self._last_push > 0.1:
            self._last_push = now
            GLib.idle_add(self._notify, op)

    def _check(self, op):
        if op.cancelled:
            raise OpCancelled()

    # ------------------------------------------------------------------ conflicts
    def _ask(self, op, src, dst, is_dir):
        if op.policy:
            return op.policy
        box = {}
        event = threading.Event()

        def respond(choice, apply_all):
            box['choice'] = choice
            box['all'] = apply_all
            event.set()

        def show():
            try:
                self._ask_conflict(src, dst, is_dir, respond)
            except Exception as exc:
                log_error(f'conflict dialog failed: {exc!r}')
                respond(CANCEL, False)
            return GLib.SOURCE_REMOVE

        GLib.idle_add(show)
        while not event.wait(0.1):
            if op.cancelled:
                return CANCEL
        if box['all'] and box['choice'] != CANCEL:
            op.policy = box['choice']
        return box['choice']

    def _resolve_target(self, op, src, dst):
        """Decide what to do when `dst` exists. -> (final_dst or None to skip, replacing: bool)."""
        if not os.path.lexists(dst):
            return dst, False
        if os.path.abspath(src) == os.path.abspath(dst):
            if op.kind == 'copy':
                return os.path.join(os.path.dirname(dst), unique_name(os.path.dirname(dst), os.path.basename(dst))), False
            return None, False
        choice = self._ask(op, src, dst, os.path.isdir(src) and not os.path.islink(src))
        if choice == CANCEL:
            raise OpCancelled()
        if choice == SKIP:
            return None, False
        if choice == KEEP:
            return os.path.join(os.path.dirname(dst), unique_name(os.path.dirname(dst), os.path.basename(dst))), False
        return dst, True

    # ------------------------------------------------------------------ copy / move
    def _do_transfer(self, op, sources, destination, move):
        sources = [s for s in sources if os.path.lexists(s)]
        op.total = 1
        for path in sources:
            size, count = walk_size(path)
            op.total += size + count
        if not os.path.isdir(destination):
            op.errors.append(f'“{destination}” is not a folder')
            return
        for src in sources:
            self._check(op)
            name = os.path.basename(src.rstrip('/'))
            if os.path.isdir(src) and not os.path.islink(src):
                real_src, real_dst = os.path.realpath(src), os.path.realpath(destination)
                if real_dst == real_src or real_dst.startswith(real_src + os.sep):
                    op.errors.append(f'Can’t {"move" if move else "copy"} “{name}” into itself')
                    continue
            target, replacing = self._resolve_target(op, src, os.path.join(destination, name))
            if target is None:
                self._progress(op, walk_size(src)[0] + 1)
                continue
            try:
                if move:
                    self._move_item(op, src, target, replacing)
                    op.steps.append(('move', src, target))
                else:
                    self._copy_item(op, src, target, replacing)
                    op.steps.append(('copy', target))
                op.results.append(target)
            except OpCancelled:
                raise
            except (OSError, GLib.Error) as exc:
                op.errors.append(f'“{name}”: {getattr(exc, "message", None) or exc}')

    def _copy_item(self, op, src, dst, replacing):
        self._check(op)
        if os.path.isdir(src) and not os.path.islink(src):
            os.makedirs(dst, exist_ok=True)
            for child in sorted(os.listdir(src)):
                self._check(op)
                child_src = os.path.join(src, child)
                child_dst, child_replacing = self._resolve_target(op, child_src, os.path.join(dst, child))
                if child_dst is None:
                    self._progress(op, walk_size(child_src)[0] + 1)
                    continue
                try:
                    self._copy_item(op, child_src, child_dst, child_replacing)
                except (OSError, GLib.Error) as exc:
                    op.errors.append(f'“{child}”: {getattr(exc, "message", None) or exc}')
            try:
                shutil.copystat(src, dst)
            except OSError:
                pass
            self._progress(op, 1)
            return
        flags = Gio.FileCopyFlags.ALL_METADATA | Gio.FileCopyFlags.NOFOLLOW_SYMLINKS
        if replacing:
            flags |= Gio.FileCopyFlags.OVERWRITE
        base = op.done
        size = os.lstat(src).st_size

        def on_progress(current, total, _data=None):
            self._progress(op, absolute=base + current)

        try:
            Gio.File.new_for_path(src).copy(Gio.File.new_for_path(dst), flags, op.cancellable, on_progress, None)
        except GLib.Error as exc:
            if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                try:
                    os.remove(dst)
                except OSError:
                    pass
                raise OpCancelled()
            raise
        self._progress(op, absolute=base + size + 1)

    def _move_item(self, op, src, dst, replacing):
        self._check(op)
        merging = replacing and os.path.isdir(dst) and not os.path.islink(dst) and os.path.isdir(src) and not os.path.islink(src)
        if not merging:
            try:
                if replacing:
                    os.replace(src, dst)
                else:
                    os.rename(src, dst)
                self._progress(op, walk_size(dst)[0] + 1)
                return
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
        # different filesystem, or merging into an existing folder: copy then delete the source
        self._copy_item(op, src, dst, replacing)
        self._check(op)
        if op.errors:
            return  # something failed to copy: keep the source so nothing is lost
        self._remove_tree(src)

    @staticmethod
    def _remove_tree(path):
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)

    # ------------------------------------------------------------------ trash / delete / restore / create
    def _do_trash(self, op, paths):
        op.total = max(1, len(paths))
        for path in paths:
            self._check(op)
            try:
                if is_remote(path):
                    # No Trash folder on a cloud mount (it made a hidden .Trash-1000 that keeps using your quota): delete, and the
                    # provider's own bin takes it where there is one (providers.RECYCLE_BINS). Nothing to undo locally.
                    self._delete_tree(op, path)
                else:
                    Gio.File.new_for_path(path).trash(op.cancellable)
                    op.steps.append(('trash', path))
            except OSError as exc:
                op.errors.append(f'“{os.path.basename(path)}”: {exc.strerror or exc}')
            except GLib.Error as exc:
                if exc.matches(Gio.io_error_quark(), Gio.IOErrorEnum.CANCELLED):
                    raise OpCancelled()
                op.errors.append(f'“{os.path.basename(path)}”: {exc.message}')
            self._progress(op, 1)

    def _do_delete(self, op, paths):
        op.total = 1 + sum(walk_size(p)[1] for p in paths)
        for path in paths:
            self._check(op)
            try:
                self._delete_tree(op, path)
                op.results.append(path)
            except OSError as exc:
                op.errors.append(f'“{os.path.basename(path)}”: {exc.strerror or exc}')

    def _delete_tree(self, op, path):
        if os.path.isdir(path) and not os.path.islink(path):
            for child in os.listdir(path):
                self._check(op)
                self._delete_tree(op, os.path.join(path, child))
            os.rmdir(path)
        else:
            os.remove(path)
        self._progress(op, 1)

    def _do_restore(self, op, names):
        op.total = max(1, len(names))
        for name in names:
            self._check(op)
            original, _ = trashbin.read_info(name)
            ok, result = trashbin.restore(name)
            if ok:
                op.results.append(result)
                op.steps.append(('untrash', result))   # undoing a restore trashes it again
            else:
                op.errors.append(f'“{os.path.basename(original or name)}”: {result}')
            self._progress(op, 1)

    def _do_create(self, op, directory, base, is_dir):
        op.total = 1
        path = os.path.join(directory, numbered_name(directory, base))
        try:
            if is_dir:
                os.mkdir(path)
            else:
                with open(path, 'x'):
                    pass
        except OSError as exc:
            op.errors.append(exc.strerror or str(exc))
            return
        op.steps.append(('mkdir' if is_dir else 'mkfile', path))
        op.results.append(path)

    # ------------------------------------------------------------------ archives / batch rename / links
    def _do_compress(self, op, paths, destination, key):
        paths = [p for p in paths if os.path.lexists(p)]
        op.total = max(1, len(archive_tools._members(paths)))
        if os.path.lexists(destination):
            destination = os.path.join(os.path.dirname(destination), unique_name(os.path.dirname(destination), os.path.basename(destination)))
        try:
            archive_tools.create(paths, destination, key, lambda n: self._progress(op, n), lambda: op.cancelled)
        except archive_tools.ArchiveError as exc:
            if op.cancelled:
                raise OpCancelled()
            op.errors.append(str(exc))
            return
        op.steps.append(('copy', destination))
        op.results.append(destination)

    def _do_extract(self, op, archive_path, parent):
        kind = archive_tools.detect(archive_path)
        op.total = max(1, archive_tools.count_members(archive_path, kind or ''))
        target = os.path.join(parent, unique_name(parent, archive_tools.archive_stem(archive_path)))
        try:
            archive_tools.extract(archive_path, target, kind, lambda n: self._progress(op, n), lambda: op.cancelled)
        except archive_tools.ArchiveError as exc:
            shutil.rmtree(target, ignore_errors=True)
            if op.cancelled:
                raise OpCancelled()
            op.errors.append(str(exc))
            return
        except BaseException:
            shutil.rmtree(target, ignore_errors=True)       # whatever else went wrong: no half-extracted folder is left behind
            raise
        op.steps.append(('copy', target))
        op.results.append(target)

    def _do_batch_rename(self, op, moves):
        op.total = max(1, len(moves))
        for old, new in moves:
            self._check(op)
            error = self.apply_step(('move', old, new))
            if error:
                op.errors.append(f'“{os.path.basename(old)}”: {error}')
                break
            op.steps.append(('move', old, new))
            self._progress(op, 1)
        # temporary names (see batchrename.plan_moves) never reach the results
        finals = {new for _old, new in moves}
        op.results.extend(p for p in finals if os.path.exists(p) and not os.path.basename(p).startswith('.hive-rename-'))

    def _do_link(self, op, paths):
        op.total = max(1, len(paths))
        for path in paths:
            self._check(op)
            directory = os.path.dirname(path.rstrip('/'))
            name = unique_name(directory, f'Link to {os.path.basename(path.rstrip("/"))}')
            target = os.path.join(directory, name)
            try:
                os.symlink(path, target)
                op.steps.append(('mkfile', target))
                op.results.append(target)
            except OSError as exc:
                op.errors.append(f'“{os.path.basename(path)}”: {exc.strerror or exc}')
            self._progress(op, 1)

    # ------------------------------------------------------------------ undo / redo steps
    def _run_steps(self, op, steps, record):
        op.total = max(1, len(steps))
        for step in steps:
            self._check(op)
            error = self.apply_step(step)
            if error:
                op.errors.append(error)
            else:
                path = step[-1] if step[0] == 'move' else step[1]
                op.results.append(path)
            self._progress(op, 1)

    @staticmethod
    def apply_step(step):
        """Execute one step synchronously. -> error message or None."""
        kind = step[0]
        try:
            if kind == 'move':
                if os.path.lexists(step[2]):
                    return f'“{os.path.basename(step[2])}” already exists'
                os.makedirs(os.path.dirname(step[2]), exist_ok=True)
                try:
                    os.rename(step[1], step[2])
                except OSError as exc:
                    if exc.errno != errno.EXDEV:
                        raise
                    shutil.move(step[1], step[2])
            elif kind == 'trash':
                if not is_remote(step[1]):
                    Gio.File.new_for_path(step[1]).trash(None)
                elif os.path.isdir(step[1]):                  # undo of a copy made on a cloud mount
                    shutil.rmtree(step[1])
                else:
                    os.remove(step[1])
            elif kind == 'untrash':
                name = trashbin.find_trashed(step[1])
                if name is None:
                    return f'“{os.path.basename(step[1])}” is no longer in the Trash'
                ok, result = trashbin.restore(name)
                if not ok:
                    return result
            elif kind == 'mkdir':
                os.mkdir(step[1])
            elif kind == 'rmdir':
                os.rmdir(step[1])
            else:
                return f'unknown step {kind}'
        except (OSError, GLib.Error) as exc:
            return getattr(exc, 'message', None) or exc.strerror or str(exc)
        return None
