# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Compress / extract. zip, tar, tar.gz, tar.xz, tar.bz2 and single-file .gz / .xz / .bz2 use Python's standard library (no
# external tools, with path-traversal protection on extraction); 7z, rar and tar.zst use whichever system tool is installed
# (7z / 7za / 7zz, unrar, zstd + tar). Runs inside an operation's worker thread: progress(amount) and stop() callbacks.

import bz2
import gzip
import lzma
import os
import shutil
import subprocess
import tarfile
import zipfile
import zlib

FORMATS = [('zip', '.zip', 'Zip'), ('tar.gz', '.tar.gz', 'Tar + gzip'), ('tar.xz', '.tar.xz', 'Tar + xz (smaller)'),
           ('tar.bz2', '.tar.bz2', 'Tar + bzip2'), ('tar.zst', '.tar.zst', 'Tar + zstd'), ('7z', '.7z', '7-Zip')]
_EXT_ORDER = ['.tar.gz', '.tgz', '.tar.xz', '.txz', '.tar.bz2', '.tbz2', '.tbz', '.tar.zst', '.tzst', '.tar', '.zip', '.7z', '.rar',
              '.gz', '.xz', '.bz2', '.zst', '.jar', '.war', '.apk', '.whl', '.epub']


# zip-based formats that are programs or documents of their own: they open in their application, not as an archive
_NOT_JUST_ARCHIVES = ('.jar', '.war', '.apk', '.whl', '.epub')
# already compressed, but Hive cannot unpack them: compressing them again is pointless all the same
_ALSO_COMPRESSED = ('.deb', '.rpm', '.cbz', '.cbr', '.cb7', '.cab', '.lz', '.lz4', '.lzma', '.xpi', '.crx')


class ArchiveError(Exception):
    pass


def seven_zip():
    for exe in ('7zz', '7z', '7za', '7zr'):
        found = shutil.which(exe)
        if found:
            return found
    return None


def available_formats():
    """[(key, extension, label)] this machine can create."""
    have = []
    for key, ext, label in FORMATS:
        if key == '7z' and not seven_zip():
            continue
        if key == 'tar.zst' and not (shutil.which('zstd') and shutil.which('tar')):
            continue
        have.append((key, ext, label))
    return have


def detect(path):
    """Archive kind of a file ('zip', 'tar', 'tar.gz', ... '7z', 'rar', 'gz', 'xz', 'bz2', 'zst') or None."""
    name = path.lower()
    for ext in _EXT_ORDER:
        if name.endswith(ext):
            kind = {'.tgz': 'tar.gz', '.txz': 'tar.xz', '.tbz2': 'tar.bz2', '.tbz': 'tar.bz2', '.tzst': 'tar.zst',
                    '.jar': 'zip', '.war': 'zip', '.apk': 'zip', '.whl': 'zip', '.epub': 'zip'}.get(ext, ext.lstrip('.'))
            return kind
    return None


def is_plain_archive(path):
    """An archive that is nothing but an archive (double-click = unpack it)."""
    return detect(path) is not None and not path.lower().endswith(_NOT_JUST_ARCHIVES)


def already_compressed(path):
    """Is offering "Compress..." for this one file pointless?"""
    return detect(path) is not None or path.lower().endswith(_ALSO_COMPRESSED)


def archive_stem(path):
    """'/x/a.tar.gz' -> 'a'."""
    name = os.path.basename(path)
    lower = name.lower()
    for ext in _EXT_ORDER:
        if lower.endswith(ext):
            return name[:-len(ext)] or name
    return os.path.splitext(name)[0] or name


def _members(paths):
    """[(absolute path, archive name)] for files, symlinks and empty folders, with each selected item as a top-level name."""
    out = []
    for root in paths:
        base = os.path.dirname(root.rstrip('/'))
        if os.path.isdir(root) and not os.path.islink(root):
            out.append((root, os.path.relpath(root, base)))
            for current, dirs, files in os.walk(root):
                dirs.sort()
                for name in sorted(dirs + files):
                    full = os.path.join(current, name)
                    out.append((full, os.path.relpath(full, base)))
        else:
            out.append((root, os.path.relpath(root, base)))
    return out


def create(paths, destination, key, progress=lambda n: None, stop=lambda: False):
    """Create `destination` from `paths`. Returns nothing; raises ArchiveError. The partial file is removed on failure / cancel."""
    members = _members(paths)
    try:
        if key == 'zip':
            with zipfile.ZipFile(destination, 'w', zipfile.ZIP_DEFLATED, allowZip64=True) as archive:
                for full, name in members:
                    if stop():
                        raise ArchiveError('cancelled')
                    if os.path.isdir(full) and not os.path.islink(full):
                        archive.write(full, name + '/')
                    elif os.path.islink(full) and os.path.isdir(full):
                        pass
                    else:
                        archive.write(full, name)
                    progress(1)
        elif key in ('tar.gz', 'tar.xz', 'tar.bz2', 'tar'):
            mode = {'tar.gz': 'w:gz', 'tar.xz': 'w:xz', 'tar.bz2': 'w:bz2', 'tar': 'w'}[key]
            with tarfile.open(destination, mode) as archive:
                for full, name in members:
                    if stop():
                        raise ArchiveError('cancelled')
                    archive.add(full, arcname=name, recursive=False)
                    progress(1)
        elif key == 'tar.zst':
            _external(['tar', '--zstd', '-C', os.path.dirname(paths[0].rstrip('/')) or '/', '-cf', destination, '--']
                      + [os.path.relpath(p, os.path.dirname(p.rstrip('/'))) for p in paths], stop)
            progress(len(members))
        elif key == '7z':
            tool = seven_zip()
            if not tool:
                raise ArchiveError('7-Zip is not installed')
            _external([tool, 'a', '-y', '--', destination] + [os.path.relpath(p, os.path.dirname(p.rstrip('/'))) for p in paths], stop,
                      cwd=os.path.dirname(paths[0].rstrip('/')) or '/')
            progress(len(members))
        else:
            raise ArchiveError(f'unknown format {key}')
    except BaseException:
        try:
            os.remove(destination)
        except OSError:
            pass
        raise


def _external(argv, stop, cwd=None):
    try:
        proc = subprocess.Popen(argv, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    except OSError as exc:
        raise ArchiveError(f'cannot run {argv[0]}: {exc.strerror or exc}')
    while True:
        try:
            _out, err = proc.communicate(timeout=0.2)
            break
        except subprocess.TimeoutExpired:
            if stop():
                proc.kill()
                proc.wait()
                raise ArchiveError('cancelled')
    if proc.returncode != 0:
        raise ArchiveError((err or '').strip().splitlines()[-1] if err and err.strip() else f'{argv[0]} failed ({proc.returncode})')


def _safe(destination, name):
    """Resolve `name` below `destination` or raise (zip-slip protection)."""
    target = os.path.realpath(os.path.join(destination, name))
    root = os.path.realpath(destination)
    if target != root and not target.startswith(root + os.sep):
        raise ArchiveError(f'unsafe path in archive: {name}')
    return target


# Python 3.12 (and the security releases of 3.8-3.11) ship tarfile's extraction filters. With one, `filter='data'` refuses every
# unsafe member itself; without one, _link_escapes() and the mode stripping below are all that stands between an archive and
# the rest of the disk. The capability is tested once: catching TypeError around the call would also hide an unrelated
# TypeError and quietly extract WITHOUT the filter.
_TAR_FILTER = hasattr(tarfile, 'data_filter')


def _link_escapes(member):
    """True when a tar symlink or hard link points outside the extraction folder. A symlink target is relative to the folder of
    the link; a hard link target is relative to the root of the archive."""
    target = member.linkname
    if target.startswith('/'):
        return True
    base = os.path.dirname(member.name) if member.issym() else ''
    resolved = os.path.normpath(os.path.join(base, target))
    return resolved == '..' or resolved.startswith('..' + os.sep)


def count_members(path, kind):
    """A cheap estimate of the number of entries (for the progress bar)."""
    try:
        if kind == 'zip':
            with zipfile.ZipFile(path) as archive:
                return len(archive.namelist())
        if kind.startswith('tar'):
            if kind in ('tar', 'tar.gz', 'tar.xz', 'tar.bz2'):
                with tarfile.open(path) as archive:
                    return sum(1 for _ in archive)
    except (OSError, zipfile.BadZipFile, tarfile.TarError, EOFError, lzma.LZMAError):
        pass
    return 1


def extract(path, destination, kind=None, progress=lambda n: None, stop=lambda: False):
    """Extract into `destination` (created). Raises ArchiveError. Returns the list of top-level names created."""
    path = os.path.abspath(path)           # never begins with "-": 7z / unrar / tar would take such a name for an option
    kind = kind or detect(path)
    if kind is None:
        raise ArchiveError('this does not look like an archive')
    fresh = not os.path.isdir(destination) or not os.listdir(destination)
    os.makedirs(destination, exist_ok=True)
    tops = set()
    try:
        if kind == 'zip':
            with zipfile.ZipFile(path) as archive:
                for info in archive.infolist():
                    if stop():
                        raise ArchiveError('cancelled')
                    target = _safe(destination, info.filename)
                    tops.add(info.filename.split('/')[0])
                    if info.is_dir() or info.filename.endswith('/'):
                        os.makedirs(target, exist_ok=True)
                    else:
                        os.makedirs(os.path.dirname(target), exist_ok=True)
                        with archive.open(info) as source, open(target, 'wb') as sink:
                            shutil.copyfileobj(source, sink)
                        mode = info.external_attr >> 16
                        if mode:
                            os.chmod(target, mode & 0o777 or 0o644)
                    progress(1)
        elif kind in ('tar', 'tar.gz', 'tar.xz', 'tar.bz2'):
            with tarfile.open(path) as archive:
                for member in archive:
                    if stop():
                        raise ArchiveError('cancelled')
                    _safe(destination, member.name)
                    if (member.issym() or member.islnk()) and _link_escapes(member):
                        continue   # links pointing outside the archive are skipped
                    if member.isdev():
                        continue
                    tops.add(member.name.split('/')[0])
                    if _TAR_FILTER:
                        archive.extract(member, destination, filter='data')
                    else:
                        member.mode &= 0o777        # no setuid / setgid / sticky bits from an archive
                        archive.extract(member, destination)
                    progress(1)
        elif kind in ('gz', 'xz', 'bz2'):
            opener = {'gz': gzip.open, 'xz': lzma.open, 'bz2': bz2.open}[kind]
            name = os.path.basename(path)[:-(len(kind) + 1)] or 'extracted'
            with opener(path, 'rb') as source, open(os.path.join(destination, name), 'wb') as sink:
                shutil.copyfileobj(source, sink)
            tops.add(name)
            progress(1)
        elif kind == 'tar.zst':
            _external(['tar', '--zstd', '-xf', path, '-C', destination], stop)
            tops.update(os.listdir(destination))
        elif kind in ('7z', 'rar', 'zst'):
            tool = seven_zip() if kind in ('7z', 'rar') else None
            if kind == 'rar' and shutil.which('unrar'):
                _external(['unrar', 'x', '-y', path, destination + os.sep], stop)
            elif kind == 'zst' and shutil.which('zstd'):
                name = os.path.basename(path)[:-4] or 'extracted'
                _external(['zstd', '-d', '-q', '-f', path, '-o', os.path.join(destination, name)], stop)
            elif tool:
                _external([tool, 'x', '-y', f'-o{destination}', path], stop)
            else:
                raise ArchiveError(f'no tool to open .{kind} files is installed (7-Zip' + (' or unrar' if kind == 'rar' else '') + ')')
            tops.update(os.listdir(destination))
            progress(1)
        else:
            raise ArchiveError(f'unsupported archive type: {kind}')
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, lzma.LZMAError, OSError, gzip.BadGzipFile, zlib.error,
            RuntimeError, NotImplementedError, ValueError) as exc:   # the last three: password-protected or unsupported zip members
        raise ArchiveError(str(exc) or exc.__class__.__name__)
    if fresh and flatten_single_root(destination):
        return sorted(os.listdir(destination))
    return sorted(tops)


def flatten_single_root(destination):
    """hive.zip that already contains one folder `hive/` was extracted into `hive/` and so ended up as `hive/hive/...`. When the new
    folder holds exactly ONE entry and it is a folder, move that folder's contents up and drop the empty wrapper, so the result is
    `hive/<contents>`. (An archive with several top-level items, or a single file, keeps the wrapper folder.) True when it flattened."""
    try:
        names = os.listdir(destination)
        if len(names) != 1:
            return False
        inner = os.path.join(destination, names[0])
        if os.path.islink(inner) or not os.path.isdir(inner):
            return False
        holder = os.path.join(destination, f'.hive-flatten-{os.getpid()}')
        os.rename(inner, holder)                               # out of the way first: a child may carry the same name as the wrapper
        for child in os.listdir(holder):
            os.rename(os.path.join(holder, child), os.path.join(destination, child))
        os.rmdir(holder)
        return True
    except OSError:
        return False
