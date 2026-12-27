# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Thumbnails for formats GdkPixbuf cannot read, made by small command-line tools when they are installed:
#   PDF    pdftoppm (poppler-utils)             first page
#   video  ffmpegthumbnailer, else ffmpeg       a frame a few seconds in
# Everything runs at low priority with a time limit and never raises. Option `thumb_external`: off (default; no extra CPU), pdf,
# pdf_video. The inspector's PDF preview uses pdf_page() regardless of that option (one page, only for the selected file).

import os
import shutil
import struct
import subprocess
import tempfile
import zlib

PDF_EXT = ('.pdf',)
VIDEO_EXT = ('.mp4', '.mkv', '.webm', '.avi', '.mov', '.m4v', '.wmv', '.flv', '.mpg', '.mpeg', '.ogv', '.3gp')
TIMEOUT = 8


def tool(name):
    return shutil.which(name)


def video_tool():
    for name in ('ffmpegthumbnailer', 'ffmpeg'):
        found = tool(name)
        if found:
            return name, found
    return None


def kind_of(path):
    lower = path.lower()
    if lower.endswith(PDF_EXT):
        return 'pdf'
    if lower.endswith(VIDEO_EXT):
        return 'video'
    return None


def enabled_for(path, mode):
    """True when `mode` (the thumb_external option) wants a thumbnail of this file made by an external tool that is installed."""
    kind = kind_of(path)
    if kind == 'pdf':
        return mode in ('pdf', 'pdf_video') and tool('pdftoppm') is not None
    if kind == 'video':
        return mode == 'pdf_video' and video_tool() is not None
    return False


def _run(argv):
    nice = tool('nice')
    command = ([nice, '-n', '10'] if nice else []) + argv
    try:
        done = subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=TIMEOUT, check=False)
        return done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def pdf_page(path, size=128, page=1):
    """PNG bytes of one PDF page scaled to `size` pixels on its longest side, or None (no pdftoppm, encrypted, broken ...)."""
    exe = tool('pdftoppm')
    if exe is None:
        return None
    with tempfile.TemporaryDirectory(prefix='hive-pdf-') as folder:
        prefix = os.path.join(folder, 'page')
        if not _run([exe, '-png', '-singlefile', '-f', str(page), '-l', str(page), '-scale-to', str(int(size)), path, prefix]):
            return None
        try:
            with open(prefix + '.png', 'rb') as handle:
                return handle.read()
        except OSError:
            return None


def video_frame(path, size=128):
    """PNG bytes of a video frame, or None."""
    found = video_tool()
    if found is None:
        return None
    name, exe = found
    with tempfile.TemporaryDirectory(prefix='hive-video-') as folder:
        target = os.path.join(folder, 'frame.png')
        if name == 'ffmpegthumbnailer':
            argv = [exe, '-i', path, '-o', target, '-s', str(int(size)), '-q', '8']
        else:
            argv = [exe, '-v', 'error', '-ss', '3', '-i', path, '-frames:v', '1', '-vf', f'scale={int(size)}:-2', '-y', target]
        if not _run(argv) and name == 'ffmpeg':
            argv[argv.index('3')] = '0'                       # a clip shorter than 3 s: take the first frame
            _run(argv)
        try:
            with open(target, 'rb') as handle:
                return handle.read()
        except OSError:
            return None


def make_png(path, size=128):
    kind = kind_of(path)
    if kind == 'pdf':
        return pdf_page(path, size)
    if kind == 'video':
        return video_frame(path, size)
    return None


def add_text_chunks(png, texts):
    """Insert tEXt chunks (the freedesktop Thumb::URI / Thumb::MTime keys) right after the IHDR of PNG bytes; returns the new bytes."""
    if png[:8] != b'\x89PNG\r\n\x1a\n' or len(png) < 33:
        return png
    chunks = b''
    for key, value in texts.items():
        data = key.encode('latin-1', 'replace') + b'\0' + str(value).encode('latin-1', 'replace')
        chunks += struct.pack('>I', len(data)) + b'tEXt' + data + struct.pack('>I', zlib.crc32(b'tEXt' + data) & 0xFFFFFFFF)
    (ihdr_len,) = struct.unpack('>I', png[8:12])
    end = 8 + 12 + ihdr_len
    return png[:end] + chunks + png[end:]
