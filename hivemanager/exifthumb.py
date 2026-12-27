# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The small preview that cameras and phones store INSIDE a JPEG (EXIF "IFD1" thumbnail, usually 160x120). Reading it needs only the
# first few kilobytes of the file, so a thumbnail of a 20 MB photo takes about a millisecond instead of reading and decoding the
# whole file (the performance log showed 0.5-1.8 s per photo). Pure Python, no GTK: parse(head_bytes) -> (jpeg_bytes, orientation).

import struct

HEAD_BYTES = 128 * 1024          # EXIF is always near the start; the thumbnail is normally < 20 KB
TAG_ORIENTATION = 0x0112
TAG_COMPRESSION = 0x0103
TAG_THUMB_OFFSET = 0x0201
TAG_THUMB_LENGTH = 0x0202


def _read_ifd(tiff, offset, endian):
    """{tag: value} of the SHORT / LONG entries of one IFD, and the offset of the next IFD (0 = none)."""
    if offset < 8 or offset + 2 > len(tiff):
        return {}, 0
    (count,) = struct.unpack_from(endian + 'H', tiff, offset)
    entries = {}
    position = offset + 2
    for _ in range(min(count, 256)):
        if position + 12 > len(tiff):
            return entries, 0
        tag, kind, number = struct.unpack_from(endian + 'HHI', tiff, position)
        if number == 1 and kind == 3:                    # SHORT
            (entries[tag],) = struct.unpack_from(endian + 'H', tiff, position + 8)
        elif number == 1 and kind == 4:                  # LONG
            (entries[tag],) = struct.unpack_from(endian + 'I', tiff, position + 8)
        position += 12
    if position + 4 > len(tiff):
        return entries, 0
    (following,) = struct.unpack_from(endian + 'I', tiff, position)
    return entries, following


def inspect_tiff(tiff):
    """((embedded JPEG bytes, orientation), reason): reason is 'ok' or why there is no usable preview."""
    if len(tiff) < 8 or tiff[:2] not in (b'II', b'MM'):
        return None, 'bad_tiff'
    endian = '<' if tiff[:2] == b'II' else '>'
    (magic, first) = struct.unpack_from(endian + 'HI', tiff, 2)
    if magic != 42:
        return None, 'bad_tiff'
    ifd0, second = _read_ifd(tiff, first, endian)
    orientation = ifd0.get(TAG_ORIENTATION, 1)
    if orientation not in range(1, 9):
        orientation = 1
    if not second:
        return None, 'no_ifd1'                           # typical of Lightroom / Photoshop / gallery exports: the preview was stripped
    ifd1, _ = _read_ifd(tiff, second, endian)
    offset, length = ifd1.get(TAG_THUMB_OFFSET), ifd1.get(TAG_THUMB_LENGTH)
    if ifd1.get(TAG_COMPRESSION, 6) != 6 or not offset or not length:
        return None, 'no_thumb_tag'
    jpeg = bytes(tiff[offset:offset + length])
    if len(jpeg) != length:
        return None, 'thumb_truncated'                   # the preview reaches past the bytes we read (HEAD_BYTES)
    if jpeg[:2] != b'\xff\xd8':
        return None, 'thumb_not_jpeg'
    return (jpeg, orientation), 'ok'


def inspect(head):
    """(result, reason) for the first bytes of a JPEG. reason: ok, not_jpeg, no_exif, bad_tiff, no_ifd1, no_thumb_tag,
    thumb_truncated, thumb_not_jpeg. The thumbnail code counts these so a fast path that never fires can be diagnosed."""
    if head[:2] != b'\xff\xd8':
        return None, 'not_jpeg'
    position = 2
    while position + 4 <= len(head):
        if head[position] != 0xFF:
            return None, 'no_exif'
        marker = head[position + 1]
        if marker in (0xD9, 0xDA):                       # end of image / start of scan: no EXIF before the picture data
            return None, 'no_exif'
        if marker == 0xFF:                               # padding
            position += 1
            continue
        (size,) = struct.unpack_from('>H', head, position + 2)
        if marker == 0xE1 and head[position + 4:position + 10] == b'Exif\x00\x00':
            return inspect_tiff(head[position + 10:position + 2 + size])
        position += 2 + size
    return None, 'no_exif'


def parse(head):
    """(embedded JPEG bytes, orientation) from the first bytes of a JPEG file, or None when there is none."""
    return inspect(head)[0]


def read(path):
    """parse() of a file on disk; None for anything unreadable."""
    return inspect_file(path)[0]


def inspect_file(path):
    """(result, reason) for a file on disk; reason 'unreadable' when it cannot be opened."""
    try:
        with open(path, 'rb') as handle:
            return inspect(handle.read(HEAD_BYTES))
    except OSError:
        return None, 'unreadable'


_SOF = frozenset(range(0xC0, 0xD0)) - {0xC4, 0xC8, 0xCC}


def jpeg_size(data):
    """(width, height) from the first SOFn marker of JPEG bytes, or None. Pure Python: microseconds, no image library."""
    if data[:2] != b'\xff\xd8':
        return None
    position = 2
    while position + 4 <= len(data):
        if data[position] != 0xFF:
            return None
        marker = data[position + 1]
        if marker == 0xFF:
            position += 1
            continue
        if marker in _SOF:
            if position + 9 > len(data):
                return None
            height, width = struct.unpack_from('>HH', data, position + 5)
            return (width, height) if width and height else None
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            position += 2
            continue
        if marker in (0xD9, 0xDA):
            return None
        (size,) = struct.unpack_from('>H', data, position + 2)
        position += 2 + size
    return None


def jpeg_size_file(path):
    """(width, height) of a JPEG on disk by hopping over its marker segments (a handful of tiny reads; no decoding, no GdkPixbuf).
    The performance logs showed GdkPixbuf.get_file_info() costing hundreds of milliseconds on systems whose pixbuf loaders run
    out of process (glycin), for something this function answers in microseconds."""
    try:
        with open(path, 'rb') as handle:
            if handle.read(2) != b'\xff\xd8':
                return None
            for _ in range(96):
                head = handle.read(4)
                if len(head) < 4:
                    return None
                while head[0] != 0xFF or head[1] == 0xFF:        # padding / garbage before the next marker
                    more = handle.read(1)
                    if not more:
                        return None
                    head = head[1:] + more
                marker = head[1]
                if marker in _SOF:
                    rest = handle.read(5)
                    if len(rest) < 5:
                        return None
                    height, width = struct.unpack('>HH', rest[1:5])
                    return (width, height) if width and height else None
                if marker in (0xD9, 0xDA):
                    return None
                if marker == 0xD8 or 0xD0 <= marker <= 0xD7 or marker == 0x01:
                    handle.seek(-2, 1)
                    continue
                (size,) = struct.unpack('>H', head[2:4])
                handle.seek(size - 2, 1)
    except (OSError, struct.error):
        return None
    return None


def aspect_matches(thumb_size, real_size, tolerance=0.03):
    """An edited photo can keep its OLD embedded preview; only trust it when the proportions agree with the real picture."""
    (tw, th), (rw, rh) = thumb_size, real_size
    if not (tw and th and rw and rh):
        return False
    return abs(tw / th - rw / rh) / (rw / rh) <= tolerance
