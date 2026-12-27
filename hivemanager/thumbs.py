# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Thumbnails for the tiles. Order of preference: the thumbnail GIO says already exists and is valid (standard
# freedesktop cache, made by other file managers / thumbnailers), otherwise generate one for images with GdkPixbuf and store
# it in the same cache (so other apps benefit too). Loading and scaling happen in a background thread; the result reaches
# the UI as a cairo surface on the main loop. A bounded in-memory cache avoids reloading while scrolling.

import io
import os
import queue
import threading
import time
from collections import OrderedDict
from urllib.parse import quote

from gi.repository import GLib

from . import exifthumb, externalthumbs, hashing, resources, runtime
from .cloud import mountinfo
from .cloud import policy as _cloud_policy
from .log import log_warn
from .perflog import perf

MAX_SOURCE_BYTES = 40 * 1024 * 1024
THUMB_SIZE = 128
MEMORY_ENTRIES = 1500
MEMORY_BYTES = 96 * 1024 * 1024        # the cache is limited by size, not only by count
WORKERS = max(2, min(4, (os.cpu_count() or 4) // 4))      # decoding releases the GIL: several photos at once (and overlapped disk waits)
REMOTE_WORKERS = 2                     # thumbnails that must DOWNLOAD from a cloud: more at once starves every other request on the mount
TRIM_EVERY = 150                       # give freed memory back to the system after this many decodes


def cache_dir():
    base = os.environ.get('XDG_CACHE_HOME') or os.path.join(os.path.expanduser('~'), '.cache')
    return os.path.join(base, 'thumbnails')


def thumb_path_for(path, size='normal'):
    """Path of the freedesktop thumbnail for a file (MD5 of its file:// URI)."""
    uri = 'file://' + quote(path, safe='/')
    return os.path.join(cache_dir(), size, hashing.new('md5', uri.encode()).hexdigest() + '.png')


def orient(pixbuf, orientation, GdkPixbuf):
    """Apply an EXIF orientation (1..8) to a pixbuf that has none of its own."""
    rotation = GdkPixbuf.PixbufRotation
    if orientation == 2:
        return pixbuf.flip(True)
    if orientation == 3:
        return pixbuf.rotate_simple(rotation.UPSIDEDOWN)
    if orientation == 4:
        return pixbuf.flip(False)
    if orientation == 5:
        return pixbuf.flip(True).rotate_simple(rotation.COUNTERCLOCKWISE)
    if orientation == 6:
        return pixbuf.rotate_simple(rotation.CLOCKWISE)
    if orientation == 7:
        return pixbuf.flip(True).rotate_simple(rotation.CLOCKWISE)
    if orientation == 8:
        return pixbuf.rotate_simple(rotation.COUNTERCLOCKWISE)
    return pixbuf


_exif_logged = 0


def crop_box(width, height, real_width, real_height):
    """(x, y, w, h): the centred part of a preview that has the photo's proportions (cameras pad 3:2 photos into a 4:3 preview)."""
    wanted = real_width / real_height
    if width / height > wanted:
        cut = max(1, round(height * wanted))
        return (width - cut) // 2, 0, cut, height
    cut = max(1, round(width / wanted))
    return 0, (height - cut) // 2, width, cut


def exif_pixbuf_why(path, GdkPixbuf, crop=False):
    """(pixbuf or None, reason). reason is 'ok' or one of: not_jpeg, unreadable, no_exif, bad_tiff, no_ifd1, no_thumb_tag,
    thumb_truncated, thumb_not_jpeg, loader_error, info_missing, too_small, aspect, error."""
    if not path.lower().endswith(('.jpg', '.jpeg', '.jpe')):
        return None, 'not_jpeg'
    found, reason = exifthumb.inspect_file(path)
    if found is None:
        return None, reason
    data, orientation = found
    # Decide from the JPEG headers BEFORE touching GdkPixbuf: on systems whose pixbuf loaders run out of process (glycin) every
    # PixbufLoader / get_file_info call costs hundreds of ms (i3-8100 log: 790 ms wasted per photo, every one then rejected).
    small = exifthumb.jpeg_size(data)
    real = exifthumb.jpeg_size_file(path)
    cut = None
    if small and real:
        if max(small) < 96:
            return None, 'too_small'
        if not exifthumb.aspect_matches(small, real):
            if not crop:
                _note_exif_miss(path, f'preview {small[0]}x{small[1]} vs photo {real[0]}x{real[1]}')
                return None, 'aspect'
            cut = crop_box(small[0], small[1], real[0], real[1])     # cloud photo: a cropped preview beats a 20 MB download
    try:
        loader = GdkPixbuf.PixbufLoader()
        loader.write(data)
        loader.close()
        pixbuf = loader.get_pixbuf()
    except Exception:
        return None, 'loader_error'
    try:
        if pixbuf is None:
            return None, 'loader_error'
        width, height = pixbuf.get_width(), pixbuf.get_height()
        if not (small and real):                              # headers unreadable: fall back to asking GdkPixbuf
            info = GdkPixbuf.Pixbuf.get_file_info(path)
            if not info or not info[0]:
                return None, 'info_missing'
            if max(width, height) < 96:
                return None, 'too_small'
            if not exifthumb.aspect_matches((width, height), (info[1], info[2])):
                _note_exif_miss(path, f'preview {width}x{height} vs photo {info[1]}x{info[2]}')
                return None, 'aspect'
        if cut is not None:
            pixbuf = pixbuf.new_subpixbuf(*cut)
            width, height = cut[2], cut[3]
        longest = max(width, height)
        if longest > THUMB_SIZE:
            scale = THUMB_SIZE / longest
            pixbuf = pixbuf.scale_simple(max(1, round(width * scale)), max(1, round(height * scale)), GdkPixbuf.InterpType.BILINEAR)
        return orient(pixbuf, orientation, GdkPixbuf), 'ok'
    except Exception:
        return None, 'error'


def _note_exif_miss(path, detail):
    """Write the first few details of a rejected preview into the performance log (no cost when it is off)."""
    global _exif_logged
    if perf.enabled and _exif_logged < 6:
        _exif_logged += 1
        perf.event(f'exif_reject {os.path.basename(path)}: {detail}')


def exif_pixbuf(path, GdkPixbuf):
    """The photo's own embedded preview as a THUMB_SIZE pixbuf (reads ~100 KB instead of the whole 15-20 MB file), or None
    when the file is not a JPEG with a usable, matching preview."""
    return exif_pixbuf_why(path, GdkPixbuf)[0]


def pixbuf_facts():
    """Facts for the performance-log header: which GdkPixbuf is in use and which image loaders it has (glycin-based builds
    decode out of process, which the process CPU numbers cannot see)."""
    facts = {}
    try:
        import gi
        gi.require_version('GdkPixbuf', '2.0')
        from gi.repository import GdkPixbuf
        facts['gdk_pixbuf'] = GdkPixbuf.PIXBUF_VERSION
        facts['pixbuf_formats'] = ','.join(sorted(f.get_name() for f in GdkPixbuf.Pixbuf.get_formats()))
    except Exception as exc:
        facts['gdk_pixbuf'] = f'unavailable ({exc!r})'
    facts['thumb_workers'] = worker_count()
    try:
        import PIL
        facts['pillow'] = f'{PIL.__version__} (JPEG thumbnails use its scaled decoder)' if runtime.get('thumb_decoder', 'auto') == 'auto' else f'{PIL.__version__} (not used: thumb_decoder=gdkpixbuf)'
    except Exception:
        facts['pillow'] = 'not installed (JPEG thumbnails go through GdkPixbuf)'
    facts['resources'] = resources.describe(runtime.options)
    return facts


def worker_count():
    """Decoder threads: the `thumb_workers` option, or automatic (by CPU count, 2..4)."""
    value = runtime.get('thumb_workers', 'auto')
    try:
        return max(1, min(16, int(value)))
    except (TypeError, ValueError):
        return max(1, min(WORKERS, resources.plan(runtime.options)['workers']))


def _lower_priority():
    """Thumbnail threads run at nice 5 so the main thread and the compositor keep their frames (Linux: nice is per thread)."""
    if not runtime.get('thumb_low_priority', True):
        return
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), 5)
    except (AttributeError, OSError):
        pass


_PILLOW = None
_PIL_TRANSPOSE = {2: 'FLIP_LEFT_RIGHT', 3: 'ROTATE_180', 4: 'FLIP_TOP_BOTTOM', 5: 'TRANSPOSE', 6: 'ROTATE_270', 7: 'TRANSVERSE', 8: 'ROTATE_90'}


def wants_thumb(entry):
    """Should a thumbnail be requested for this entry? Images and anything the system already made a thumbnail for, plus PDFs / videos
    when the option `thumb_external` allows an installed tool to make one."""
    if not runtime.get('thumbnails', True):
        return False                                   # Preferences > Performance > thumbnails off: icons only
    if entry.path and _cloud_policy.thumbnail_mode(entry.path) == 'never':
        # a cloud mount: a thumbnail would download the whole file (cloud_thumbnails) - unless Hive already holds a copy of it
        from .cloud import fileopen
        return fileopen.cached_copy(entry.path, getattr(entry, 'mtime', 0)) is not None
    if entry.kind == 'image' or entry.thumb_path:
        return True
    return bool(entry.path) and externalthumbs.enabled_for(entry.path, runtime.get('thumb_external', 'off'))


def pillow_module():
    """PIL.Image when Pillow is installed (optional), else None. Cached."""
    global _PILLOW
    if _PILLOW is None:
        try:
            from PIL import Image
            _PILLOW = Image
        except Exception:
            _PILLOW = False
    return _PILLOW or None


def pillow_available():
    return pillow_module() is not None


def use_pillow(path):
    """Pillow decodes JPEG with libjpeg's DCT scaling (a 24 MP photo at 1/8 size) in-process: no helper process, 10x less CPU."""
    return (path.lower().endswith(('.jpg', '.jpeg', '.jpe')) and runtime.get('thumb_decoder', 'auto') == 'auto'
            and pillow_available())


def pillow_png(path, mtime, uri_path=None):
    """PNG bytes (with the freedesktop Thumb:: chunks) of a JPEG thumbnail decoded by Pillow's scaled decoder, or None."""
    Image = pillow_module()
    if Image is None:
        return None
    try:
        from PIL import PngImagePlugin
        with Image.open(path) as image:
            image.draft('RGB', (THUMB_SIZE * 2, THUMB_SIZE * 2))      # libjpeg scales by 1/2, 1/4 or 1/8 while decoding
            orientation = image.getexif().get(0x0112, 1)
            image = image.convert('RGB')
            image.thumbnail((THUMB_SIZE, THUMB_SIZE), Image.BILINEAR)
            name = _PIL_TRANSPOSE.get(orientation)
            if name:
                transpose = getattr(Image, 'Transpose', Image)
                image = image.transpose(getattr(transpose, name))
            info = PngImagePlugin.PngInfo()
            info.add_text('Thumb::URI', 'file://' + quote(uri_path or path, safe='/'))
            info.add_text('Thumb::MTime', str(int(mtime)))
            out = io.BytesIO()
            image.save(out, 'PNG', pnginfo=info)
            return out.getvalue()
    except Exception as exc:
        log_warn(f'pillow thumbnail failed for {path}: {exc!r}')
        return None


class ThumbLoader:
    def __init__(self, on_ready):
        """on_ready(path, mtime, surface_or_None) is called on the main loop."""
        self._on_ready = on_ready
        self._jobs = queue.LifoQueue()      # newest request first: what is on screen NOW matters most
        self._pending = set()
        self._failed = set()
        self._cache = OrderedDict()
        self._sizes = {}
        self._bytes = 0
        self._threads = []
        self._remote_jobs = queue.LifoQueue()      # cloud files that have to be downloaded: their own few threads (REMOTE_WORKERS)
        self._remote_threads = []
        self._decoded = 0
        self._lock = threading.Lock()
        self._budget = MEMORY_BYTES
        self._budget_checked = 0.0

    def cached(self, path, mtime):
        key = (path, mtime)
        surface = self._cache.get(key)
        if surface is not None:
            self._cache.move_to_end(key)
        return surface

    def failed(self, path, mtime):
        return (path, mtime) in self._failed

    def request(self, path, mtime, thumb_path=''):
        if not runtime.get('thumbnails', True):
            return
        key = (path, mtime)
        with self._lock:
            if key in self._pending or key in self._failed or key in self._cache:
                return
            self._pending.add(key)
        self._jobs.put((path, mtime, thumb_path))
        self._ensure_workers()

    def _ensure_workers(self, remote=False):
        with self._lock:
            threads = [t for t in (self._remote_threads if remote else self._threads) if t.is_alive()]
            jobs = self._remote_jobs if remote else self._jobs
            wanted = min(REMOTE_WORKERS if remote else worker_count(), max(1, jobs.qsize()))
            while len(threads) < wanted:
                thread = threading.Thread(target=self._run, args=(remote,), daemon=True)
                threads.append(thread)
                thread.start()
            if remote:
                self._remote_threads = threads
            else:
                self._threads = threads

    def drop_pending(self, keep_dirs):
        """Forget queued thumbnails whose folder is not in `keep_dirs` (the folders now on screen): leaving a folder used to leave its
        whole backlog running, competing with the thumbnails the user is actually looking at."""
        dropped = 0
        for jobs in (self._jobs, self._remote_jobs):
            kept = []
            while True:
                try:
                    job = jobs.get_nowait()
                except queue.Empty:
                    break
                if os.path.dirname(job[0]) in keep_dirs:
                    kept.append(job)
                else:
                    dropped += 1
                    with self._lock:
                        self._pending.discard((job[0], job[1]))
            for job in reversed(kept):                  # LIFO: put them back in their old order
                jobs.put(job)
        if dropped:
            perf.count('thumbs_dropped', dropped)
        return dropped

    @staticmethod
    def needs_download(path, thumb_path):
        """A cloud file without a thumbnail on this disk yet: making one reads from the network."""
        if not mountinfo.is_cloud_path(path):
            return False
        existing = (thumb_path or thumb_path_for(path)) if runtime.get('thumb_disk', 'full') != 'off' else ''
        return not (existing and os.path.exists(existing))

    def budget(self):
        """Byte budget of the in-memory cache: the resource profile's size, a quarter of it while the machine is short of memory
        (re-read at most every 2 s). Re-reading a thumbnail from the disk cache costs ~1 ms, so a small cache is cheap."""
        now = time.monotonic()
        if now - self._budget_checked > 2.0:
            self._budget_checked = now
            self._budget = min(MEMORY_BYTES, resources.cache_budget_bytes(runtime.options))
            self._budget = min(self._budget, resources.thumb_ram_limit(runtime.get('thumb_ram', 'profile')) or self._budget)
        return self._budget

    def enforce_budget(self):
        """Evict (oldest first) until the cache fits the CURRENT budget. Eviction used to run only when a new thumbnail arrived, so
        after choosing a smaller `thumb_ram` / profile the cache kept its old size until something new was decoded."""
        self._budget_checked = 0.0
        limit = self.budget()
        while self._cache and (len(self._cache) > MEMORY_ENTRIES or self._bytes > limit):
            old, _surface = self._cache.popitem(last=False)
            self._bytes -= self._sizes.pop(old, 0)
        return self._bytes

    def usage(self):
        """(MB held, entries, MB limit) for Preferences > Performance."""
        return self._bytes / (1024 * 1024), len(self._cache), self.budget() / (1024 * 1024)

    def clear(self):
        self._cache.clear()
        self._sizes.clear()
        self._bytes = 0
        self._failed.clear()
        self._budget_checked = 0.0
        from . import memory
        memory.schedule_trim(resources.plan(runtime.options)['trim_ms'])    # give the freed thumbnails back to the system

    def _run(self, remote=False):
        _lower_priority()
        jobs = self._remote_jobs if remote else self._jobs
        while True:
            try:
                path, mtime, thumb_path = jobs.get(timeout=3)
            except queue.Empty:
                from . import memory
                if memory.trim():
                    perf.count('memory_trims')
                return
            if not remote and self.needs_download(path, thumb_path):     # hand it over: local thumbnails never wait behind a download
                self._remote_jobs.put((path, mtime, thumb_path))
                self._ensure_workers(remote=True)
                continue
            surface = None
            began = time.perf_counter()
            perf.metric('thumb_queue_depth', self._jobs.qsize())
            try:
                data = self._load_png_bytes(path, mtime, thumb_path)
                if data:
                    import cairo
                    surface = cairo.ImageSurface.create_from_png(io.BytesIO(data))
            except Exception as exc:
                log_warn(f'thumbnail failed for {path}: {exc!r}')
            perf.record('thumb_load', (time.perf_counter() - began) * 1000.0, {'ok': surface is not None})
            self._decoded += 1
            if self._decoded % TRIM_EVERY == 0:
                from . import memory
                memory.trim()
            GLib.idle_add(self._deliver, path, mtime, surface)

    def _deliver(self, path, mtime, surface):
        key = (path, mtime)
        self._pending.discard(key)
        if surface is None:
            self._failed.add(key)
        else:
            size = surface.get_width() * surface.get_height() * 4
            self._cache[key] = surface
            self._sizes[key] = size
            self._bytes += size
            while self._cache and (len(self._cache) > MEMORY_ENTRIES or self._bytes > self.budget()):
                old, _surface = self._cache.popitem(last=False)
                self._bytes -= self._sizes.pop(old, 0)
        self._on_ready(path, mtime, surface)
        return GLib.SOURCE_REMOVE

    def gauges(self):
        """Numbers for the performance log's 5-second sample (see perflog.add_probe)."""
        return {'thumb_cache_mb': self._bytes / (1024 * 1024), 'thumb_cache_n': len(self._cache), 'thumb_pending': len(self._pending)}

    @staticmethod
    def _load_png_bytes(path, mtime, thumb_path):
        with perf.span('thumb_read'):                          # looking for an existing cached thumbnail, then the source size
            existing = (thumb_path or thumb_path_for(path)) if runtime.get('thumb_disk', 'full') != 'off' else ''
            if existing and os.path.exists(existing):
                with open(existing, 'rb') as handle:
                    return handle.read()
            source = path
            if _cloud_policy.thumbnail_mode(path) != 'always':
                from .cloud import fileopen
                source = fileopen.cached_copy(path, mtime)         # Hive's own file cache: a local copy, no network
                if source is None:
                    return None                        # never read the remote file just for a picture
            too_big = os.path.getsize(source) > MAX_SOURCE_BYTES
        if too_big:
            return None
        import gi
        gi.require_version('GdkPixbuf', '2.0')
        from gi.repository import GdkPixbuf
        if externalthumbs.enabled_for(source, runtime.get('thumb_external', 'off')):
            with perf.span('thumb_external'):
                png = externalthumbs.make_png(source, THUMB_SIZE)
            if png:
                perf.count('thumbs_external')
                return ThumbLoader._store(path, externalthumbs.add_text_chunks(
                    png, {'Thumb::URI': 'file://' + quote(path, safe='/'), 'Thumb::MTime': str(int(mtime))}))
            return None
        pixbuf = None
        if runtime.get('thumb_exif', True):
            with perf.span('thumb_exif'):
                pixbuf, reason = exif_pixbuf_why(source, GdkPixbuf, crop=mountinfo.is_cloud_path(path))
            perf.count('exif_' + reason)                       # exif_ok, exif_no_ifd1, exif_aspect ... : why the fast path did or did not fire
        if pixbuf is not None:
            perf.count('thumbs_from_exif')
        else:
            if use_pillow(source):
                with perf.span('thumb_decode_pillow'):
                    png = pillow_png(source, mtime, uri_path=path)
                if png:
                    perf.count('thumbs_pillow')
                    return ThumbLoader._store(path, png)
            perf.count('thumbs_full_decode')
            with perf.span('thumb_decode'):
                pixbuf = GdkPixbuf.Pixbuf.new_from_file_at_scale(source, THUMB_SIZE, THUMB_SIZE, True)
                if pixbuf is None:
                    return None
                pixbuf = pixbuf.apply_embedded_orientation() or pixbuf
        uri = 'file://' + quote(path, safe='/')
        with perf.span('thumb_encode'):
            ok, png = pixbuf.save_to_bufferv('png', ['tEXt::Thumb::URI', 'tEXt::Thumb::MTime'], [uri, str(int(mtime))])
        if not ok:
            return None
        return ThumbLoader._store(path, png)

    @staticmethod
    def _store(path, png):
        with perf.span('thumb_store'):
            if runtime.get('thumb_disk', 'full') != 'full':
                return bytes(png)                      # disk cache read-only / off: never write
            try:  # share it with other apps: ~/.cache/thumbnails/normal/<md5>.png
                target = thumb_path_for(path)
                os.makedirs(os.path.dirname(target), mode=0o700, exist_ok=True)
                temp = target + '.tmp'
                with open(temp, 'wb') as handle:
                    handle.write(png)
                os.replace(temp, target)
            except OSError:
                pass
        return bytes(png)
