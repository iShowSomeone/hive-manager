# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Keeping the process small. glibc hands every thread its own malloc arena and keeps freed memory around; after browsing a
# folder of big photos the performance log showed the resident size going 190 MB -> 583 MB although the thumbnail cache was
# only ~30 MB. tune() caps the number of arenas (call once, early) and trim() gives freed memory back to the system.

import os
import ctypes

_M_TRIM_THRESHOLD = -1
_M_MMAP_THRESHOLD = -3
_M_ARENA_MAX = -8
_trim_source = 0
_libc = None


def _lib():
    global _libc
    if _libc is None:
        try:
            _libc = ctypes.CDLL('libc.so.6')
        except OSError:
            _libc = False
    return _libc or None


def tune(max_arenas=2):
    """Limit glibc malloc arenas (threads share them instead of each growing its own) and fix the mmap / trim thresholds.
    glibc normally RAISES its mmap threshold after a big buffer is freed (up to 32 MB), so later big buffers (decoded
    photos, tile textures) land in the ordinary heap and fragment it; with explicit thresholds they are mmap()ed and handed
    back at once. Harmless where unavailable."""
    lib = _lib()
    if lib is None:
        return False
    try:
        ok = bool(lib.mallopt(_M_ARENA_MAX, int(max_arenas)))
        lib.mallopt(_M_MMAP_THRESHOLD, 64 * 1024)      # was 256 KB: sprites / label surfaces (50-250 KB) now go straight back to the OS
        lib.mallopt(_M_TRIM_THRESHOLD, 256 * 1024)
        return ok
    except (AttributeError, OSError):
        return False


def trim():
    """Return freed heap memory to the OS (glibc malloc_trim). Returns True when something was released."""
    lib = _lib()
    if lib is None:
        return False
    try:
        return bool(lib.malloc_trim(0))
    except (AttributeError, OSError):
        return False


class TrimWatch:
    """Decides when another trim is worth it: only after the process grew by `step_mb` since the lowest point seen. (The heap's own
    "free" figure cannot be used: it does not go down when the pages are returned.)"""

    def __init__(self, step_mb=8.0):
        self.step_mb = step_mb
        self.mark = None

    def due(self, anon_mb):
        if self.mark is None or anon_mb < self.mark:
            self.mark = anon_mb
            return False
        return anon_mb - self.mark >= self.step_mb


_watch_source = 0


def start_trim_watch(enabled=lambda: True, seconds=30):
    """While the app is in use too (the older release only ran 20 s after it went to the background): now and then hand freed heap
    pages back. One timer for the whole process."""
    global _watch_source
    from gi.repository import GLib
    if _watch_source:
        return False
    watch = TrimWatch()

    def tick():
        anon = proc_status().get('RssAnon')
        if anon and enabled() and watch.due(anon):
            trim()
            watch.mark = proc_status().get('RssAnon', anon)
        return True
    _watch_source = GLib.timeout_add_seconds(seconds, tick)
    return True


def schedule_trim(delay_ms=2000):
    """Trim once, `delay_ms` after the LAST call (debounced): used after a big folder was left or the caches were emptied, so
    the memory the previous folder used goes back to the system without trimming on every change."""
    global _trim_source
    try:
        from gi.repository import GLib
    except ImportError:
        return False
    if _trim_source:
        GLib.source_remove(_trim_source)

    def run():
        global _trim_source
        _trim_source = 0
        trim()
        try:
            from .perflog import perf
            perf.count('memory_trims')
        except Exception:
            pass
        return False
    _trim_source = GLib.timeout_add(max(100, int(delay_ms)), run)
    return True


def rss_mb():
    """Resident memory of this process in MB (0.0 when /proc is not available)."""
    try:
        with open('/proc/self/statm') as handle:
            pages = int(handle.read().split()[1])
        return pages * (os.sysconf('SC_PAGE_SIZE') / (1024.0 * 1024.0))
    except (OSError, ValueError, IndexError, AttributeError):
        return 0.0


# ---------------------------------------------------------------------------------------------- where does the memory go?
_GPU_HINTS = ('/dri/', 'mesa', 'nvidia', 'vulkan', 'libgl', 'libegl', 'amdgpu', 'libllvm', 'gallium', 'libdrm', 'radeon', 'nouveau',
              'i915', 'libva', 'libgbm', 'zink', 'virtio', '/dev/dri', 'libglapi', 'libxcb-dri')
_GTK_HINTS = ('libgtk', 'libgdk', 'libgsk', 'libgio', 'libglib', 'libgobject', 'libpango', 'libcairo', 'libgdk_pixbuf', 'libharfbuzz',
              'libfreetype', 'libfontconfig', 'libadwaita', 'libgraphene', 'libwayland', 'libx11', 'libxcb', 'libepoxy', 'libicu',
              'libjpeg', 'libpng', 'libtiff', 'libwebp', 'librsvg', 'libxml2', 'libsqlite', 'libssl', 'libcrypto', 'libstdc++')
_DATA_HINTS = ('.ttf', '.otf', '.ttc', '.cache', '.mo', '.gresource', '/icons/', '/fonts/', '/locale/', '.typelib', '.dat', '.db',
               'icon-theme', '/share/')


def _category(path, perms):
    low = path.lower()
    if not path or path in ('[heap]',) or path.startswith('[anon') or path in ('[stack]', '[vdso]', '[vvar]', '[vsyscall]'):
        return 'Python objects and other program memory (heap / anonymous)'
    if any(h in low for h in _GPU_HINTS):
        return 'Graphics driver and GPU buffers'
    if 'python' in low and (low.endswith('.so') or '.so.' in low or 'lib-dynload' in low or '/bin/' in low):
        return 'Python interpreter and its extension modules'
    if any(h in low for h in _DATA_HINTS):
        return 'Fonts, icons, translations and other data files'
    if any(h in low for h in _GTK_HINTS):
        return 'GTK and desktop libraries'
    if '.so' in low:
        return 'Other shared libraries'
    return 'Other'


def smaps_breakdown(text=None):
    """Resident memory of this process by origin, from /proc/self/smaps -> (categories {name: MB}, top mappings [(MB, name)], totals)
    or None when /proc is not readable. Shared library pages are counted fully (Rss), as `top` does."""
    if text is None:
        try:
            with open('/proc/self/smaps', encoding='utf-8', errors='replace') as handle:
                text = handle.read()
        except OSError:
            return None
    lines = text.splitlines()
    categories, mappings = {}, {}
    current, perms = '', ''
    private = shared = pss = 0
    for line in lines:
        head = line.split(None, 5)
        if len(head) >= 5 and '-' in head[0] and len(head[1]) == 4 and ':' not in head[0]:
            current = head[5].strip() if len(head) > 5 else ''
            perms = head[1]
            continue
        if line.startswith('Rss:'):
            kb = int(line.split()[1])
            name = _category(current, perms)
            categories[name] = categories.get(name, 0) + kb
            key = current or '(anonymous memory)'
            mappings[key] = mappings.get(key, 0) + kb
        elif line.startswith('Pss:'):
            pss += int(line.split()[1])
        elif line.startswith('Private_Dirty:') or line.startswith('Private_Clean:'):
            private += int(line.split()[1])
        elif line.startswith('Shared_Dirty:') or line.startswith('Shared_Clean:'):
            shared += int(line.split()[1])
    cats = {name: kb / 1024.0 for name, kb in categories.items()}
    top = sorted(((kb / 1024.0, name) for name, kb in mappings.items()), reverse=True)[:12]
    return cats, top, {'private_mb': private / 1024.0, 'shared_mb': shared / 1024.0, 'pss_mb': pss / 1024.0,
                       'lavapipe': any('vulkan_lvp' in name for name in mappings), 'llvm_mb': sum(kb for n, kb in mappings.items() if 'libLLVM' in n) / 1024.0}


VULKAN_ICD_DIRS = ('/etc/vulkan/icd.d', '/usr/local/share/vulkan/icd.d', '/usr/share/vulkan/icd.d')
_SOFTWARE_ICD = ('lvp', 'lavapipe', 'swiftshader', 'cpu')


def vulkan_env(environ=None, lister=None, icd_dirs=VULKAN_ICD_DIRS):
    """Environment additions that keep the Vulkan loader from loading lavapipe (the CPU-only driver; it pulls in libLLVM, ~30 MB resident)
    when a real GPU driver is installed. {} when the user set their own Vulkan variables, no hardware driver exists, or nothing to hide.
    The report of 2026-12-11 (RADV machine) showed libLLVM 31 MB + libvulkan_lvp 2 MB resident although RADV does not need them."""
    environ = os.environ if environ is None else environ
    if any(environ.get(k) for k in ('VK_DRIVER_FILES', 'VK_ICD_FILENAMES', 'VK_ADD_DRIVER_FILES', 'VK_LOADER_DRIVERS_DISABLE', 'VK_LOADER_DRIVERS_SELECT')):
        return {}
    lister = lister or os.listdir
    hardware, software = [], []
    for folder in icd_dirs:
        try:
            names = lister(folder)
        except OSError:
            continue
        for name in names:
            if name.endswith('.json'):
                (software if any(tag in name.lower() for tag in _SOFTWARE_ICD) else hardware).append(name)
    if not hardware or not software:
        return {}
    return {'VK_LOADER_DRIVERS_DISABLE': ','.join(sorted(set(software)))}


def python_objects(limit=10):
    """(live objects, pymalloc blocks, [(count, type name)]): what the Python side holds. Costs a moment: call on request only."""
    import gc
    import sys
    from collections import Counter
    objects = gc.get_objects()
    counts = Counter(type(o).__name__ for o in objects)
    blocks = sys.getallocatedblocks() if hasattr(sys, 'getallocatedblocks') else 0
    return len(objects), blocks, [(n, name) for name, n in counts.most_common(limit)]


def build_report(app_lines=()):
    """A plain-text memory report for the user to read or send: totals, origin of the resident memory, biggest mappings, Python objects."""
    out = [f'Resident memory (RSS): {rss_mb():.0f} MB']
    breakdown = smaps_breakdown()
    if breakdown is None:
        out.append('(/proc/self/smaps is not readable on this system: no breakdown)')
    else:
        cats, top, totals = breakdown
        out.append('')
        out.append('Where the resident memory comes from:')
        for name, mb in sorted(cats.items(), key=lambda kv: -kv[1]):
            out.append(f'  {mb:7.1f} MB  {name}')
        out.append(f'  (private to this process {totals["private_mb"]:.0f} MB, shared with other processes {totals["shared_mb"]:.0f} MB)')
        out.append(f'  Compare apps by PRIVATE memory ({totals["private_mb"]:.0f} MB) or PSS ({totals.get("pss_mb", 0):.0f} MB): that is what GNOME System Monitor '
                   f'and a fair Nautilus comparison use. RSS also counts shared library pages other programs use too.')
        if totals.get('lavapipe'):
            out.append(f'  The CPU-only Vulkan driver (lavapipe) is loaded; libLLVM is {totals.get("llvm_mb", 0):.0f} MB of the RSS. '
                       f'Preferences > Performance > "Skip the software Vulkan driver" hides it (restart).')
        out.append('')
        out.append('Biggest mappings:')
        for mb, name in top:
            out.append(f'  {mb:7.1f} MB  {name}')
    status = proc_status()
    if status:
        out.append('')
        out.append('Resident split by the kernel: ' + ', '.join(f'{key} {value:.0f} MB' for key, value in status.items()) +
                   '  (RssAnon = memory this program allocated, RssFile = libraries and files, RssShmem = shared buffers)')
    stats = malloc_stats()
    if stats:
        out.append(f'C heap (glibc): {stats["heap_mb"]:.0f} MB obtained, {stats["used_mb"]:.0f} MB in use, {stats["free_mb"]:.0f} MB free inside the heap, '
                   f'{stats["mmap_mb"]:.0f} MB in separate blocks')
        if stats['free_mb'] > 25:                # glibc keeps counting pages it has already returned, so this is not a loss by itself
            out.append('  "Free inside the heap" is mostly address space: those pages are returned to the system (every 30 s when there is '
                       'something to return) but glibc still counts them.')
    overhead = diagnostics_overhead()
    if overhead > 1:
        out.append(f'DIAGNOSTICS ARE ON: tracemalloc ("memory trace") itself uses {overhead:.0f} MB of this process. Turn off "Track Python memory for the report" '
                   f'(Preferences > Performance) and take the report again for the real size. The performance log also adds a sampling thread.')
    try:
        count, blocks, kinds = python_objects()
        out.append('')
        out.append(f'Python: {count:,} live objects, {blocks:,} allocated memory blocks')
        out.append('  most numerous: ' + ', '.join(f'{name} {n:,}' for n, name in kinds))
    except Exception as exc:
        out.append(f'Python objects: not available ({exc!r})')
    try:
        import tracemalloc
        if tracemalloc.is_tracing():
            out.append('')
            out.append('Python allocations by source line (tracemalloc):')
            for stat in tracemalloc.take_snapshot().statistics('lineno')[:12]:
                out.append(f'  {stat.size / 1048576:6.2f} MB  {stat.traceback[0].filename.split("/")[-1]}:{stat.traceback[0].lineno}')
    except Exception:
        pass
    if app_lines:
        out.append('')
        out.append('Hive Manager caches:')
        out.extend('  ' + line for line in app_lines)
    return '\n'.join(out)


def malloc_stats():
    """glibc's own numbers (mallinfo2): {'heap_mb': memory obtained for the heap, 'used_mb': in use, 'free_mb': free but still held (malloc_trim
    can return it), 'mmap_mb': big blocks}. None when unavailable. Tells apart "the program holds 150 MB" from "the allocator keeps 150 MB"."""
    lib = _lib()
    if lib is None:
        return None
    try:
        import ctypes

        class Info(ctypes.Structure):
            _fields_ = [(name, ctypes.c_size_t) for name in ('arena', 'ordblks', 'smblks', 'hblks', 'hblkhd', 'usmblks', 'fsmblks', 'uordblks',
                                                              'fordblks', 'keepcost')]
        lib.mallinfo2.restype = Info
        info = lib.mallinfo2()
        mb = 1048576.0
        return {'heap_mb': info.arena / mb, 'used_mb': info.uordblks / mb, 'free_mb': info.fordblks / mb, 'mmap_mb': info.hblkhd / mb}
    except (AttributeError, OSError):
        return None


def proc_status():
    """{'RssAnon': MB, 'RssFile': MB, 'RssShmem': MB, 'VmRSS': MB} from /proc/self/status."""
    found = {}
    try:
        with open('/proc/self/status') as handle:
            for line in handle:
                key, _sep, rest = line.partition(':')
                if key in ('RssAnon', 'RssFile', 'RssShmem', 'VmRSS'):
                    found[key] = int(rest.split()[0]) / 1024.0
    except (OSError, ValueError, IndexError):
        pass
    return found


def widget_census(root, limit=400000):
    """(total widgets below `root`, [(count, type name)] most numerous first). Duck-typed (get_first_child / get_next_sibling): a widget
    count that grows with every folder visited is a leak, and the types say which view leaks."""
    counts = {}
    total = 0
    stack = [root]
    while stack and total < limit:
        widget = stack.pop()
        try:
            child = widget.get_first_child()
        except Exception:
            continue
        while child is not None:
            total += 1
            name = type(child).__name__
            counts[name] = counts.get(name, 0) + 1
            stack.append(child)
            try:
                child = child.get_next_sibling()
            except Exception:
                break
    return total, sorted(((n, name) for name, n in counts.items()), reverse=True)[:8]


def wrapper_census(limit=8):
    """Live Python wrappers of GObjects (Gtk.Label, Gdk.Texture, Gtk.GestureClick...) by type; GObject/closure cycles that are not collected
    show up here as counts that keep growing."""
    import gc
    counts = {}
    for obj in gc.get_objects():
        module = getattr(type(obj), '__module__', '') or ''
        if module.startswith('gi.repository') or module.startswith('gi.overrides'):
            name = type(obj).__name__
            counts[name] = counts.get(name, 0) + 1
    return sorted(((n, name) for name, n in counts.items()), reverse=True)[:limit]


def diagnostics_overhead():
    """MB that the diagnostics themselves add (tracemalloc keeps a traceback for EVERY allocation): the report must not blame the program."""
    try:
        import tracemalloc
        if tracemalloc.is_tracing():
            return tracemalloc.get_tracemalloc_memory() / 1048576.0
    except Exception:
        pass
    return 0.0


def release(drop_caches):
    """Give memory back NOW: call `drop_caches()` (the window's thumbnail / sprite / off-screen tile caches), collect garbage and return
    freed heap pages to the system. -> (MB before, MB after)."""
    import gc
    before = rss_mb()
    try:
        drop_caches()
    except Exception:
        pass
    gc.collect()
    gc.collect()                       # objects freed by the first pass may free more (cycles through destroyed widgets)
    trim()
    return before, rss_mb()
