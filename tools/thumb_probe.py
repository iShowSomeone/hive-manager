#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Why are thumbnails of big JPEGs slow, and which fix would help? Run this ONCE on the slow folder and paste the output:
#   python3 tools/thumb_probe.py "/path/to/a/folder/of/big/photos" [n=20]
# No GUI, no files are written. For the first n JPEGs it prints, per file, whether the EXIF preview exists and is usable, and
# the time of: a cold read of the whole file, GdkPixbuf new_from_file_at_scale, a PixbufLoader with a size hint (DCT-scaled
# decode) and Pillow draft() (if Pillow is installed). The summary names the cheapest method and whether decoding is done by
# out-of-process helpers (glycin).
import os
import statistics
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import gi  # noqa: E402
gi.require_version('GdkPixbuf', '2.0')
from gi.repository import GdkPixbuf  # noqa: E402

from hivemanager import exifthumb  # noqa: E402

SIZE = 128


def jpegs(folder, count):
    names = sorted(n for n in os.listdir(folder) if n.lower().endswith(('.jpg', '.jpeg', '.jpe')))
    return [os.path.join(folder, n) for n in names[:count]]


def cold_read(path):
    """Read the whole file after asking the kernel to forget it (posix_fadvise); returns milliseconds."""
    fd = os.open(path, os.O_RDONLY)
    try:
        try:
            os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        except (AttributeError, OSError):
            pass
        began = time.perf_counter()
        while os.read(fd, 1 << 20):
            pass
        return (time.perf_counter() - began) * 1000.0
    finally:
        os.close(fd)


def time_call(function):
    began = time.perf_counter()
    try:
        function()
        return (time.perf_counter() - began) * 1000.0
    except Exception as exc:
        return f'error {exc!r}'


def scaled_loader(path):
    loader = GdkPixbuf.PixbufLoader()

    def prepared(_loader, width, height):
        scale = min(SIZE / max(width, height), 1.0)
        _loader.set_size(max(1, int(width * scale)), max(1, int(height * scale)))
    loader.connect('size-prepared', prepared)
    with open(path, 'rb') as handle:
        while True:
            chunk = handle.read(65536)
            if not chunk:
                break
            loader.write(chunk)
    loader.close()
    return loader.get_pixbuf()


def pillow_draft(path):
    from PIL import Image
    with Image.open(path) as image:
        image.draft('RGB', (SIZE * 2, SIZE * 2))
        image.thumbnail((SIZE, SIZE))
        image.load()


def helper_processes():
    found = set()
    try:
        for pid in os.listdir('/proc'):
            if pid.isdigit():
                try:
                    with open(f'/proc/{pid}/cmdline', 'rb') as handle:
                        text = handle.read().replace(b'\0', b' ').decode('utf-8', 'replace')
                except OSError:
                    continue
                if 'glycin' in text.lower():
                    found.add(text.split()[0] if text.split() else '?')
    except OSError:
        pass
    return sorted(found)


def main():
    if len(sys.argv) < 2 or not os.path.isdir(sys.argv[1]):
        print(__doc__)
        return 2
    folder = sys.argv[1]
    count = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    files = jpegs(folder, count)
    print(f'GdkPixbuf {GdkPixbuf.PIXBUF_VERSION}; formats: ' + ','.join(sorted(f.get_name() for f in GdkPixbuf.Pixbuf.get_formats())))
    try:
        import PIL
        print(f'Pillow {PIL.__version__} available')
    except ImportError:
        print('Pillow not installed (the draft() column is skipped)')
    print(f'{len(files)} JPEG files in {folder}\n')
    print(f'{"file":<26}{"MB":>6}  {"exif":<14}{"exif ms":>8}{"cold read":>10}{"at_scale":>10}{"loader":>8}{"pillow":>8}')
    reasons, columns = {}, {'exif': [], 'read': [], 'scale': [], 'loader': [], 'pillow': []}
    for path in files:
        mb = os.path.getsize(path) / 1048576
        began = time.perf_counter()
        found, reason = exifthumb.inspect_file(path)
        exif_ms = (time.perf_counter() - began) * 1000.0
        verdict = reason
        if found is not None:
            data, orientation = found
            try:
                loader = GdkPixbuf.PixbufLoader()
                loader.write(data)
                loader.close()
                small = loader.get_pixbuf()
                info = GdkPixbuf.Pixbuf.get_file_info(path)
                if small is None or not info or not info[0]:
                    verdict = 'loader_error'
                elif max(small.get_width(), small.get_height()) < 96:
                    verdict = f'too_small {small.get_width()}x{small.get_height()}'
                elif not exifthumb.aspect_matches((small.get_width(), small.get_height()), (info[1], info[2])):
                    verdict = f'aspect {small.get_width()}x{small.get_height()} vs {info[1]}x{info[2]}'
                else:
                    verdict = f'ok {small.get_width()}x{small.get_height()}'
            except Exception as exc:
                verdict = f'error {exc!r}'
        reasons[verdict.split()[0]] = reasons.get(verdict.split()[0], 0) + 1
        read = cold_read(path)
        scale = time_call(lambda p=path: GdkPixbuf.Pixbuf.new_from_file_at_scale(p, SIZE, SIZE, True))
        loader_ms = time_call(lambda p=path: scaled_loader(p))
        try:
            pillow = time_call(lambda p=path: pillow_draft(p))
        except Exception:
            pillow = 'n/a'
        for key, value in (('exif', exif_ms), ('read', read), ('scale', scale), ('loader', loader_ms), ('pillow', pillow)):
            if isinstance(value, float):
                columns[key].append(value)

        def cell(v, width):
            return f'{v:>{width}.1f}' if isinstance(v, float) else f'{str(v)[:width - 1]:>{width}}'
        print(f'{os.path.basename(path)[:25]:<26}{mb:>6.1f}  {verdict[:13]:<14}{cell(exif_ms, 8)}{cell(read, 10)}{cell(scale, 10)}{cell(loader_ms, 8)}{cell(pillow, 8)}')
    print('\nSUMMARY (median ms per file)')
    for key, label in (('exif', 'read EXIF preview (first 128 KB)'), ('read', 'cold read of the whole file'),
                       ('scale', 'Pixbuf.new_from_file_at_scale'), ('loader', 'PixbufLoader + set_size (DCT-scaled)'),
                       ('pillow', 'Pillow draft()')):
        values = columns[key]
        print(f'  {label:<40}' + (f'{statistics.median(values):8.1f}   (max {max(values):.1f})' if values else '     n/a'))
    print('EXIF verdicts: ' + ', '.join(f'{k}={v}' for k, v in sorted(reasons.items())))
    helpers = helper_processes()
    print('glycin helper processes seen: ' + (', '.join(helpers) if helpers else 'none'))
    if columns['read'] and columns['scale']:
        read, scale = statistics.median(columns['read']), statistics.median(columns['scale'])
        print('\nREADING THE RESULT')
        if reasons.get('ok', 0) >= 0.8 * max(1, len(files)):
            print('  most photos have a usable EXIF preview: the app should already be fast; look at the app log instead.')
        elif read >= 0.7 * scale:
            print('  storage dominates (cold read is most of the decode time): fewer workers on this disk / prefetch, EXIF cannot help.')
        elif columns['loader'] and statistics.median(columns['loader']) < 0.6 * scale:
            print('  scaled PixbufLoader is much cheaper than new_from_file_at_scale: switch the thumbnail decoder to it.')
        elif columns['pillow'] and statistics.median(columns['pillow']) < 0.6 * scale:
            print('  Pillow draft() is much cheaper: use it as the optional fast decoder.')
        else:
            print('  decoding itself dominates and no cheaper method was found here (check glycin helpers above).')
    return 0


if __name__ == '__main__':
    sys.exit(main())
