# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# A small pool of background workers for short jobs started from the interface (folder item counts, tag loading, the inspector, the
# places bar, the folder tree, ...).
#
# Why not `threading.Thread(...).start()` each time: in Python, Thread.start() BLOCKS until the new thread has run its first lines,
# and that needs the GIL, which the busy worker threads (listing, thumbnails, counting) hand over only every few milliseconds.
# With several workers running, each start made the interface wait 20-200 ms: the small freezes when a folder opened. Putting a
# job on a queue never waits. The workers are started once, early (warm()), while nothing else is busy.

import queue
import threading

from .log import log_error

START = 8                 # workers started up front
MAX = 32                  # upper limit when every worker is busy with something slow (a hung network folder, a huge walk)

_queue = queue.SimpleQueue()
_lock = threading.Lock()
_state = {'workers': 0, 'idle': 0}


def _loop():
    while True:
        with _lock:
            _state['idle'] += 1
        job = _queue.get()
        with _lock:
            _state['idle'] -= 1
        function, args = job
        try:
            function(*args)
        except Exception as exc:          # a failing job must not end its worker
            log_error(f'background job {getattr(function, "__name__", function)!r} failed: {exc!r}')


def _spawn():
    with _lock:
        if _state['workers'] >= MAX:
            return
        _state['workers'] += 1
    threading.Thread(target=_loop, daemon=True, name='hive-worker').start()


def warm(count=START):
    """Start the workers now (at application start-up, before anything keeps the GIL busy)."""
    while _state['workers'] < count:
        _spawn()


def submit(function, *args):
    """Run function(*args) on a worker thread soon. Never blocks the caller (except in the rare case that every worker is busy: then
    one more worker is started so the job does not wait behind a slow one)."""
    if _state['workers'] == 0:
        warm()
    _queue.put((function, args))
    with _lock:
        idle = _state['idle']
    if _queue.qsize() > idle:
        _spawn()
