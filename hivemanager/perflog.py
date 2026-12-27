# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Performance log (Preferences > Advanced > Performance log). While it is on, the app records how long the important things
# take (listing a folder, sorting, building the list / honeycomb, restyling, drawing frames, thumbnails, menus ...), how long
# the main loop was blocked, and CPU / memory over time. Everything goes to one text file the user can send for analysis:
#
#     ~/.local/state/hive-manager/perf.log        (rotated at 4 MB, one old copy kept as perf.log.1)
#
# When it is OFF every hook is a single attribute check: `perf.span()` hands back a shared do-nothing context manager.
# Pure Python (GLib is only touched inside start_runtime_probes), so the whole thing is unit-testable.

import os
import platform
import sys
import threading
import time

IMPORTED = time.perf_counter()     # ~ process start: 'startup_to_first_map' is measured from here
MAX_BYTES = 4 * 1024 * 1024
SLOW_SPAN_MS = 25.0          # a span slower than this also gets its own line in the log
STALL_MS = 60.0              # the main loop was blocked longer than this -> a 'stall' line
MAX_SAMPLES = 400            # kept per span name for percentiles (reservoir)
FRAME_BUCKETS = (8.4, 16.7, 25.0, 33.4, 50.0, 100.0)    # ms


def log_path():
    base = os.environ.get('XDG_STATE_HOME') or os.path.join(os.path.expanduser('~'), '.local', 'state')
    return os.path.join(base, 'hive-manager', 'perf.log')


class _NullSpan:
    __slots__ = ()

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def note(self, **_data):
        pass


_NULL = _NullSpan()


class _Span:
    __slots__ = ('log', 'name', 'data', 'start')

    def __init__(self, log, name, data):
        self.log, self.name, self.data = log, name, data
        self.start = 0.0

    def note(self, **data):
        self.data.update(data)

    def __enter__(self):
        self.start = time.perf_counter()
        self.log._stack.append(self.name)
        return self

    def __exit__(self, *_args):
        elapsed = (time.perf_counter() - self.start) * 1000.0
        stack = self.log._stack
        if stack:
            stack.pop()
        self.log.record(self.name, elapsed, self.data)
        return False


class Stat:
    """Running statistics of one measurement: count, total, max and a bounded sample for percentiles."""
    __slots__ = ('count', 'total', 'peak', 'samples', 'slow', '_seen')

    def __init__(self):
        self.count = 0
        self.total = 0.0
        self.peak = 0.0
        self.slow = 0
        self.samples = []
        self._seen = 0

    def add(self, value):
        self.count += 1
        self.total += value
        if value > self.peak:
            self.peak = value
        self._seen += 1
        if len(self.samples) < MAX_SAMPLES:
            self.samples.append(value)
        else:                                    # cheap deterministic reservoir: overwrite round-robin
            self.samples[self._seen % MAX_SAMPLES] = value

    def percentile(self, fraction):
        if not self.samples:
            return 0.0
        ordered = sorted(self.samples)
        return ordered[min(len(ordered) - 1, int(len(ordered) * fraction))]


class PerfLog:
    def __init__(self):
        self.enabled = False
        self.path = log_path()
        self._lock = threading.Lock()
        self._stats = {}
        self._counters = {}
        self._frames = {}
        self._pending = []
        self._stack = []
        self._started = time.time()
        self._t0 = time.perf_counter()
        self._header_written = False
        self.last_cpu = (0.0, 0.0)
        self.beat = time.perf_counter()      # last time the main loop answered our 50 ms timer
        self._hot = {}                       # innermost app frame -> samples taken while the main loop was blocked
        self._last = {}                      # metric name -> latest value (for the plain-language digest)
        self._probes = []                    # callables -> {metric name: number}, read at every 5 s sample (memory held by caches ...)

    # ------------------------------------------------------------------ switching
    def set_enabled(self, on, info=None):
        on = bool(on)
        if on == self.enabled:
            return
        self.enabled = on
        if on:
            self._started = time.time()
            self._t0 = time.perf_counter()
            self._write_header(info or {})
        else:
            self.flush(summary=True)

    # ------------------------------------------------------------------ recording
    def span(self, name, **data):
        return _Span(self, name, data) if self.enabled else _NULL

    def record(self, name, millis, data=None):
        if not self.enabled:
            return
        with self._lock:
            stat = self._stats.get(name)
            if stat is None:
                stat = self._stats[name] = Stat()
            stat.add(millis)
            slow = millis >= SLOW_SPAN_MS
            if slow:
                stat.slow += 1
                extra = ' '.join(f'{k}={v}' for k, v in (data or {}).items())
                self._pending.append(f'{self._stamp()} slow {name} {millis:.1f}ms {extra}'.rstrip())

    def metric(self, name, value):
        """A sampled number (memory, queue depth, loop lag): statistics only, never a 'slow' line in the log."""
        if not self.enabled:
            return
        with self._lock:
            stat = self._stats.get(name)
            if stat is None:
                stat = self._stats[name] = Stat()
            stat.add(value)
            self._last[name] = value

    def count(self, name, amount=1):
        if self.enabled:
            with self._lock:
                self._counters[name] = self._counters.get(name, 0) + amount

    def frame(self, kind, millis):
        """One drawn frame (or one animation tick): frame-time histogram per kind."""
        if not self.enabled:
            return
        with self._lock:
            entry = self._frames.get(kind)
            if entry is None:
                entry = self._frames[kind] = {'n': 0, 'total': 0.0, 'max': 0.0, 'buckets': [0] * (len(FRAME_BUCKETS) + 1)}
            entry['n'] += 1
            entry['total'] += millis
            entry['max'] = max(entry['max'], millis)
            index = 0
            while index < len(FRAME_BUCKETS) and millis > FRAME_BUCKETS[index]:
                index += 1
            entry['buckets'][index] += 1

    def stall(self, millis):
        """The main loop was blocked for `millis`; name what was running (innermost open span) if we know."""
        if not self.enabled or millis < STALL_MS:
            return
        what = self._stack[-1] if self._stack else '?'
        self.record('loop_stall', millis, {'during': what})
        self.count('loop_stalls')

    def stall_sample(self, frames, new_stall):
        """One stack of the BLOCKED main thread (innermost first): [(file, line, function)]. The first sample of each stall is
        written out in full, every sample also counts towards the 'stall hot spots' table."""
        if not self.enabled or not frames:
            return

        def short(path):
            parts = path.replace('\\', '/').split('/')
            return '/'.join(parts[-2:]) if 'site-packages' in path or 'dist-packages' in path or 'gi' in parts else parts[-1]
        text = ' < '.join(f'{short(f)}:{fn}:{ln}' for f, ln, fn in frames[:9])
        own = next((f'{short(f)}:{fn}:{ln}' for f, ln, fn in frames if 'hivemanager' in f.replace('\\', '/')), None)
        key = own or f'{short(frames[0][0])}:{frames[0][2]}'
        with self._lock:
            self._hot[key] = self._hot.get(key, 0) + 1
            if new_stall:
                self._pending.append(f'{self._stamp()} STALL STACK (blocked main loop, innermost first): {text}')

    def event(self, text):
        if self.enabled:
            with self._lock:
                self._pending.append(f'{self._stamp()} {text}')

    def still_blocked(self, seconds, frames):
        """Called from the watchdog thread during a long freeze: write the stack to disk NOW."""
        text = ' < '.join(f'{os.path.basename(name)}:{line} {function}' for name, line, function in frames[:14])
        with self._lock:
            self._pending.append(f'{self._stamp()} STILL BLOCKED after {seconds:.0f} s: {text}')
        self.flush()

    def add_probe(self, function):
        """Register a callable returning {name: number}; its numbers join every 5-second sample (e.g. thumbnail cache size)."""
        if function not in self._probes:
            self._probes.append(function)

    def sample(self, rss_mb, cpu_percent, threads, fds, extra=None):
        if not self.enabled:
            return
        self.metric('rss_mb', rss_mb)
        self.metric('cpu_percent', cpu_percent)
        text = f'sample rss={rss_mb:.0f}MB cpu={cpu_percent:.0f}% threads={threads} fds={fds}'
        values = dict(extra or {})
        for probe in list(self._probes):
            try:
                values.update(probe() or {})
            except Exception:
                pass
        for name, value in values.items():
            self.metric(name, value)
            text += f' {name}={value:.1f}' if isinstance(value, float) else f' {name}={value}'
        self.event(text)

    # ------------------------------------------------------------------ output
    def _stamp(self):
        return f'[{time.perf_counter() - self._t0:9.3f}s #{os.getpid()}]'

    def _write_header(self, info):
        lines = ['=' * 78, f'Hive Manager performance log, started {time.strftime("%Y-%m-%d %H:%M:%S")}',
                 f'python {platform.python_version()} on {platform.platform()}, {os.cpu_count()} CPUs, pid {os.getpid()}']
        for key, value in info.items():
            lines.append(f'{key}: {value}')
        lines.append('=' * 78)
        self._append(lines)

    def _append(self, lines):
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            if os.path.exists(self.path) and os.path.getsize(self.path) > MAX_BYTES:
                os.replace(self.path, self.path + '.1')
            with open(self.path, 'a', encoding='utf-8') as handle:
                handle.write('\n'.join(lines) + '\n')
        except OSError:
            pass

    def flush(self, summary=False):
        with self._lock:
            lines, self._pending = self._pending, []
        if summary and (self._stats or self._frames or self._counters):
            lines += ['', f'--- summary at {self._stamp()} ---'] + self.report_lines() + ['']
        if lines:
            self._append(lines)

    def report_lines(self):
        with self._lock:
            stats = sorted(self._stats.items(), key=lambda kv: -kv[1].total)
            frames = dict(self._frames)
            counters = dict(self._counters)
        lines = [f'{"name":<26}{"n":>7}{"avg ms":>9}{"p95":>9}{"max":>9}{"total ms":>11}{"slow":>6}']
        for name, stat in stats:
            avg = stat.total / stat.count if stat.count else 0.0
            lines.append(f'{name:<26}{stat.count:>7}{avg:>9.2f}{stat.percentile(0.95):>9.2f}{stat.peak:>9.1f}{stat.total:>11.0f}{stat.slow:>6}')
        if frames:
            labels = ['<=' + str(b) for b in FRAME_BUCKETS] + ['>' + str(FRAME_BUCKETS[-1])]
            lines.append('')
            lines.append('frames (ms buckets: ' + ' '.join(labels) + ')')
            for kind, entry in frames.items():
                n = max(1, entry['n'])
                lines.append(f'  {kind}: n={entry["n"]} avg={entry["total"] / n:.2f}ms max={entry["max"]:.1f}ms buckets={entry["buckets"]}')
        if counters:
            lines.append('')
            lines.append('counters: ' + ', '.join(f'{k}={v}' for k, v in sorted(counters.items())))
        with self._lock:
            hot = sorted(self._hot.items(), key=lambda kv: -kv[1])[:12]
        if hot:
            lines.append('')
            lines.append('stall hot spots (samples taken while the main loop was blocked; each is ~80 ms):')
            lines += [f'  {count:>4}  {where}' for where, count in hot]
        return lines

    def digest(self):
        """A few plain-language lines about how the session went (smoothness, memory, CPU, thumbnails), for the Preferences summary."""
        with self._lock:
            stats = dict(self._stats)
            frames = dict(self._frames)
            counters = dict(self._counters)
            last = dict(self._last)
        lines = []
        frame = frames.get('hive_frame_interval')
        if frame and frame['n'] >= 30:
            fast = sum(frame['buckets'][:3]) / frame['n']                      # <= 25 ms
            lines.append(f'Smoothness: {fast * 100:.0f}% of {frame["n"]} honeycomb frames arrived within 25 ms (worst {frame["max"]:.0f} ms).')
        rss = stats.get('rss_mb')
        if rss and rss.count:
            lines.append(f'Memory: now {last.get("rss_mb", 0):.0f} MB, peak {rss.peak:.0f} MB, average {rss.total / rss.count:.0f} MB.')
        cpu = stats.get('cpu_percent')
        if cpu and cpu.count:
            lines.append(f'CPU of this app: average {cpu.total / cpu.count:.0f}% of one core, peak {cpu.peak:.0f}%.')
        system = stats.get('system_cpu_percent')
        if system and system.count:
            lines.append(f'Whole computer CPU: average {system.total / system.count:.0f}%, peak {system.peak:.0f}%.')
        cache = stats.get('thumb_cache_mb')
        if cache and cache.count:
            lines.append(f'Thumbnail cache: now {last.get("thumb_cache_mb", 0):.0f} MB, peak {cache.peak:.0f} MB.')
        made = {k: counters.get(k, 0) for k in ('thumbs_pillow', 'thumbs_from_exif', 'thumbs_full_decode', 'thumbs_external')}
        if any(made.values()):
            lines.append('Thumbnails made: ' + ', '.join(f'{v} by {k[7:].replace("_", " ")}' for k, v in made.items() if v) + '.')
        load = stats.get('thumb_load')
        if load and load.count:
            lines.append(f'Thumbnail loads: {load.count}, slowest {load.peak:.0f} ms.')
        released = counters.get('tiles_released')
        if released:
            lines.append(f'Memory given back: {released} off-screen tiles released their pixels; {counters.get("memory_trims", 0)} memory trims.')
        stall = stats.get('loop_stall')
        lines.append(f'Window freezes over 150 ms: {stall.count if stall else 0}.')
        return lines

    def report(self):
        """The text a user can paste: header facts + the summary table."""
        head = [f'Hive Manager performance report ({time.strftime("%Y-%m-%d %H:%M:%S")})',
                f'python {platform.python_version()}, {platform.platform()}, {os.cpu_count()} CPUs',
                f'log file: {self.path}', '']
        return '\n'.join(head + self.report_lines())

    def clear(self):
        with self._lock:
            self._stats.clear()
            self._counters.clear()
            self._frames.clear()
            self._hot.clear()
            self._pending = []
        for path in (self.path, self.path + '.1'):
            try:
                os.remove(path)
            except OSError:
                pass
        self._t0 = time.perf_counter()
        if self.enabled:
            self._write_header({})


perf = PerfLog()


# ---------------------------------------------------------------------------- system probes (Linux /proc)
def read_proc_stats():
    """-> (rss_mb, cpu_seconds, threads, open_fds) of this process; zeros where /proc is unavailable."""
    rss = cpu = 0.0
    threads = fds = 0
    try:
        with open('/proc/self/statm') as handle:
            rss = int(handle.read().split()[1]) * os.sysconf('SC_PAGE_SIZE') / (1024 * 1024)
        with open('/proc/self/stat') as handle:
            fields = handle.read().rsplit(')', 1)[1].split()
            ticks = os.sysconf('SC_CLK_TCK')
            cpu = (int(fields[11]) + int(fields[12])) / ticks
            threads = int(fields[17])
        fds = len(os.listdir('/proc/self/fd'))
    except (OSError, ValueError, IndexError):
        pass
    return rss, cpu, threads, fds


def read_system_cpu():
    """(busy jiffies, total jiffies) of the whole machine from /proc/stat, or None. Process CPU cannot see out-of-process decoders."""
    try:
        with open('/proc/stat') as handle:
            fields = [int(v) for v in handle.readline().split()[1:9]]
        idle = fields[3] + fields[4]
        return sum(fields) - idle, sum(fields)
    except (OSError, ValueError, IndexError):
        return None


def read_pressure():
    """{'psi_cpu': avg10, 'psi_io': avg10, 'psi_mem': avg10}: percent of the last 10 s some task was stalled (Linux PSI), {} when absent."""
    out = {}
    for name in ('cpu', 'io', 'memory'):
        try:
            with open(f'/proc/pressure/{name}') as handle:
                for line in handle:
                    if line.startswith('some '):
                        for part in line.split():
                            if part.startswith('avg10='):
                                out['psi_' + ('mem' if name == 'memory' else name)] = float(part[6:])
        except (OSError, ValueError):
            pass
    return out


def start_runtime_probes(glib):
    """Install the event-loop stall detector and the 5-second sampler / 3-second flusher (call once, from the main thread)."""
    state = {'expected': time.perf_counter() + 0.05, 'cpu': 0.0, 'wall': time.perf_counter()}

    def lag():
        now = time.perf_counter()
        perf.beat = now
        if perf.enabled:
            late = (now - state['expected']) * 1000.0
            if late > 0:
                perf.metric('loop_lag', late)
                perf.stall(late)
        state['expected'] = now + 0.05
        return True

    def sample():
        if perf.enabled:
            rss, cpu, threads, fds = read_proc_stats()
            now = time.perf_counter()
            elapsed = max(0.001, now - state['wall'])
            percent = (cpu - state['cpu']) / elapsed * 100.0 if state['cpu'] else 0.0
            state['cpu'], state['wall'] = cpu, now
            extra = {}
            system = read_system_cpu()
            if system and state.get('sys'):
                busy, total = system[0] - state['sys'][0], system[1] - state['sys'][1]
                if total > 0:
                    extra['system_cpu_percent'] = round(busy * 100.0 / total, 1)
            state['sys'] = system
            extra.update(read_pressure())
            perf.sample(rss, percent, threads, fds, extra)
        return True

    def flush():
        if perf.enabled:
            perf.flush(summary=False)
        return True
    main_ident = threading.get_ident()
    watcher = _STATE.get('watcher')

    def watch():
        """Watchdog thread: when the main loop has not answered for 100 ms, record WHERE the main thread is stuck."""
        stalled = False
        written = 0.0
        while True:
            time.sleep(0.04 if perf.enabled else 0.5)     # while the log is off the watchdog costs ~2 wakeups per second
            if not perf.enabled:
                stalled = False
                continue
            late = time.perf_counter() - perf.beat
            if late < 0.10:
                stalled, written = False, 0.0
                continue
            frame = sys._current_frames().get(main_ident)
            frames = []
            while frame is not None and len(frames) < 14:
                code = frame.f_code
                frames.append((code.co_filename, frame.f_lineno, code.co_name))
                frame = frame.f_back
            perf.stall_sample(frames, not stalled)
            stalled = True
            # The log is normally written by a timer on the main loop, so a freeze that never ended left NOTHING behind (user's log,
            # 2026-12-14: it just stops). After 2 s the watchdog writes itself, and again now and then while the freeze lasts.
            if late >= 2.0 and late >= written + 5.0:
                written = late
                perf.still_blocked(late, frames)
    if watcher is None or not watcher.is_alive():
        watcher = threading.Thread(target=watch, daemon=True, name='hive-stall-watch')
        _STATE['watcher'] = watcher
        watcher.start()
    stop_runtime_probes(glib)
    _STATE['sources'] = [glib.timeout_add(50, lag), glib.timeout_add_seconds(5, sample), glib.timeout_add_seconds(3, flush),
                         glib.timeout_add_seconds(30, lambda: (perf.flush(summary=True) if perf.enabled else None, True)[1])]


_STATE = {}


def stop_runtime_probes(glib):
    """Remove the log's timers (50 ms loop-lag probe, 5 s sampler, flushers). They used to keep firing 20 times a second after the
    log was switched off."""
    for source in _STATE.pop('sources', []):
        try:
            glib.source_remove(source)
        except Exception:
            pass


def timed(name):
    """Decorator form of perf.span(name)."""
    def wrap(function):
        def inner(*args, **kwargs):
            if not perf.enabled:
                return function(*args, **kwargs)
            with perf.span(name):
                return function(*args, **kwargs)
        inner.__name__ = function.__name__
        inner.__doc__ = function.__doc__
        return inner
    return wrap


def system_info(options, extra=None):
    """Facts that explain a log: desktop, session, renderer, versions and the settings that cost time."""
    info = {'version': extra.get('version', '?') if extra else '?'}
    for key in ('XDG_CURRENT_DESKTOP', 'XDG_SESSION_TYPE', 'GSK_RENDERER', 'GDK_BACKEND', 'LANG', 'GTK_THEME'):
        if os.environ.get(key):
            info[key] = os.environ[key]
    if extra:
        info.update({k: v for k, v in extra.items() if k != 'version'})
    keys = ('renderer', 'view_mode', 'layout', 'shape', 'tile_style', 'tile_size', 'sheen', 'shadow', 'vignette', 'pattern', 'label_glow',
            'hover_effect', 'show_empty', 'surface_mode', 'anim_enabled', 'anim_speed', 'anim_rows', 'anim_pages', 'anim_hover',
            'folder_peek', 'ui_density', 'show_hidden', 'sort_key', 'theme')
    info['settings'] = ', '.join(f'{k}={options.get(k)}' for k in keys if k in options)
    return info


# ---------------------------------------------------------------------------- startup profile (HIVE_MANAGER_PROFILE=1)
_profile = None


def begin_startup_profile():
    """cProfile the start-up until the first window is mapped (env HIVE_MANAGER_PROFILE=1). Slows start-up while active."""
    global _profile
    if os.environ.get('HIVE_MANAGER_PROFILE') and _profile is None:
        import cProfile
        _profile = cProfile.Profile()
        _profile.enable()


def end_startup_profile():
    global _profile
    if _profile is None:
        return
    import io
    import pstats
    _profile.disable()
    out = io.StringIO()
    for order in ('cumulative', 'tottime'):
        out.write(f'--- startup profile, sorted by {order} ---\n')
        pstats.Stats(_profile, stream=out).strip_dirs().sort_stats(order).print_stats(32)
    _profile = None
    perf._append(['', out.getvalue()])
