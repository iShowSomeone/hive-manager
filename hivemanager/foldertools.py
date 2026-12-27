# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Pure helpers behind the inspector sidebar: a threaded folder scan (size, type composition, largest / newest files), the
# lazy children listing used by the tree, the copyable tree text (ASCII / Markdown / JSON / paths) and the "copy path as ..."
# formats. No GTK imports.

import json
import os
import shlex
from urllib.parse import quote

from .filetypes import classify
from .lens import natural_key

JUNK_NAMES = frozenset({'.git', '.hg', '.svn', 'node_modules', '__pycache__', '.venv', 'venv', '.mypy_cache', '.pytest_cache',
                        '.cache', '.gradle', '.idea', '.next', '.tox', '.DS_Store', 'target', 'dist', 'build', '.terraform'})
README_NAMES = ('README.md', 'README.markdown', 'README.rst', 'README.txt', 'README', 'readme.md', 'Readme.md', 'readme.txt')


def format_size(size):
    """1536 -> '1.5 kB' (decimal, like GLib.format_size) or '1.5 KiB' (binary) following Preferences > size units."""
    from . import runtime
    binary = runtime.get('size_units', 'decimal') == 'binary'
    base = 1024.0 if binary else 1000.0
    units = ('B', 'KiB', 'MiB', 'GiB', 'TiB') if binary else ('B', 'kB', 'MB', 'GB', 'TB')
    value = float(size)
    for unit in units:
        if value < base or unit == units[-1]:
            return f'{int(value)} B' if unit == 'B' else f'{value:.1f} {unit}'
        value /= base


def list_children(path, show_hidden=True, limit=3000):
    """[(name, is_dir, size, mtime, is_symlink)] of a folder: folders first, natural name order. ([], error) on failure."""
    items = []
    try:
        with os.scandir(path) as scan:
            for child in scan:
                if len(items) >= limit:
                    break
                if child.name.startswith('.') and not show_hidden:
                    continue
                try:
                    link = child.is_symlink()
                    is_dir = child.is_dir()
                    info = child.stat(follow_symlinks=False)
                    items.append((child.name, is_dir, 0 if is_dir else info.st_size, int(info.st_mtime), link))
                except OSError:
                    items.append((child.name, False, 0, 0, False))
    except OSError as exc:
        return [], exc.strerror or str(exc)
    items.sort(key=lambda i: (not i[1], natural_key(i[0])))
    return items, ''


def scan_tree(path, stop=lambda: False, max_items=60000, top=5):
    """
    Walk `path` (never following symlinks). -> {'size', 'files', 'folders', 'by_kind': {kind: [count, bytes]},
    'largest': [(size, path)], 'newest': [(mtime, path)], 'truncated'}.
    """
    by_kind = {}
    largest = []
    newest = []
    files = folders = size = 0
    truncated = False
    stack = [path]
    while stack and not stop():
        current = stack.pop()
        try:
            with os.scandir(current) as scan:
                children = list(scan)
        except OSError:
            continue
        for child in children:
            if files + folders >= max_items:
                truncated = True
                stack.clear()
                break
            try:
                if child.is_dir(follow_symlinks=False):
                    folders += 1
                    stack.append(child.path)
                    entry = by_kind.setdefault('folder', [0, 0])
                    entry[0] += 1
                    continue
                info = child.stat(follow_symlinks=False)
            except OSError:
                continue
            files += 1
            size += info.st_size
            kind = classify('', child.name, False)
            entry = by_kind.setdefault(kind, [0, 0])
            entry[0] += 1
            entry[1] += info.st_size
            largest.append((info.st_size, child.path))
            newest.append((int(info.st_mtime), child.path))
            if len(largest) > top * 40:
                largest = sorted(largest, reverse=True)[:top]
                newest = sorted(newest, reverse=True)[:top]
    return {'size': size, 'files': files, 'folders': folders, 'by_kind': by_kind,
            'largest': sorted(largest, reverse=True)[:top], 'newest': sorted(newest, reverse=True)[:top], 'truncated': truncated}


# ---------------------------------------------------------------- the copyable tree
def _walk(path, depth, hidden, skip_junk, budget, level=0):
    """Nested nodes {'name', 'dir', 'size', 'children'} down to `depth` levels; budget = [remaining node count]."""
    nodes = []
    if level >= depth:
        return nodes
    children, _error = list_children(path, hidden)
    for name, is_dir, size, _mtime, link in children:
        if skip_junk and name in JUNK_NAMES:
            continue
        if budget[0] <= 0:
            budget.append('truncated')
            break
        budget[0] -= 1
        node = {'name': name, 'dir': is_dir and not link, 'size': size, 'children': []}
        if node['dir']:
            node['children'] = _walk(os.path.join(path, name), depth, hidden, skip_junk, budget, level + 1)
        nodes.append(node)
    return nodes


def _render(nodes, fmt, sizes, prefix=''):
    lines = []
    for index, node in enumerate(nodes):
        last = index == len(nodes) - 1
        label = node['name'] + ('/' if node['dir'] else '')
        if sizes and not node['dir']:
            label += f' ({format_size(node["size"])})'
        if fmt == 'markdown':
            lines.append(f'{prefix}- {"**" + label + "**" if node["dir"] else label}')
            lines += _render(node['children'], fmt, sizes, prefix + '  ')
        else:
            lines.append(f'{prefix}{"└── " if last else "├── "}{label}')
            lines += _render(node['children'], fmt, sizes, prefix + ('    ' if last else '│   '))
    return lines


def _paths(nodes, base=''):
    out = []
    for node in nodes:
        rel = os.path.join(base, node['name']) if base else node['name']
        out.append(rel + ('/' if node['dir'] else ''))
        out += _paths(node['children'], rel)
    return out


def _json(nodes):
    return [{'name': n['name'], 'type': 'directory' if n['dir'] else 'file', **({} if n['dir'] else {'size': n['size']}),
             **({'children': _json(n['children'])} if n['dir'] else {})} for n in nodes]


def tree_text(root, fmt='ascii', depth=4, hidden=False, skip_junk=True, sizes=False, max_nodes=5000):
    """-> (text, node_count, truncated). `root` may be a folder (its contents are the tree) or a file."""
    budget = [max_nodes]
    name = os.path.basename(root.rstrip('/')) or root
    if os.path.isdir(root):
        nodes = _walk(root, depth, hidden, skip_junk, budget)
    else:
        nodes = [{'name': name, 'dir': False, 'size': os.path.getsize(root) if os.path.exists(root) else 0, 'children': []}]
        name = os.path.dirname(root)
    truncated = len(budget) > 1
    count = max_nodes - max(budget[0], 0)
    if fmt == 'json':
        text = json.dumps({'name': name, 'type': 'directory', 'children': _json(nodes)}, indent=2, ensure_ascii=False)
    elif fmt == 'paths':
        text = '\n'.join(_paths(nodes))
    elif fmt == 'markdown':
        text = f'- **{name}/**\n' + '\n'.join(_render(nodes, 'markdown', sizes, '  '))
    else:
        text = f'{name}/\n' + '\n'.join(_render(nodes, 'ascii', sizes))
    if truncated:
        text += '\n… (truncated)'
    return text.rstrip('\n'), count, truncated


def selection_tree(paths, fmt='ascii', depth=3, hidden=False, skip_junk=True, sizes=False):
    """A tree text for several selected items (each folder expanded)."""
    if fmt == 'paths':
        out = []
        for path in paths:
            if os.path.isdir(path):
                text, _n, _t = tree_text(path, 'paths', depth, hidden, skip_junk)
                out.append(os.path.basename(path) + '/')
                out += [os.path.join(os.path.basename(path), line) for line in text.splitlines() if line and not line.startswith('…')]
            else:
                out.append(os.path.basename(path))
        return '\n'.join(out)
    nodes = []
    budget = [5000]
    for path in paths:
        is_dir = os.path.isdir(path) and not os.path.islink(path)
        try:
            size = 0 if is_dir else os.path.getsize(path)
        except OSError:
            size = 0
        nodes.append({'name': os.path.basename(path), 'dir': is_dir, 'size': size,
                      'children': _walk(path, depth, hidden, skip_junk, budget, 0) if is_dir else []})
    if fmt == 'json':
        return json.dumps(_json(nodes), indent=2, ensure_ascii=False)
    return '\n'.join(_render(nodes, 'markdown' if fmt == 'markdown' else 'ascii', sizes))


def path_formats(path, home):
    """[(label, text)] ways to copy a path."""
    name = os.path.basename(path.rstrip('/')) or path
    shown = '~' + path[len(home):] if home and (path == home or path.startswith(home + os.sep)) else path
    return [('Full path', path), ('Home-relative path (~)', shown), ('Name only', name), ('Parent folder', os.path.dirname(path) or '/'),
            ('file:// URI', 'file://' + quote(path, safe='/')), ('Shell-quoted', shlex.quote(path)),
            ('Markdown link', f'[{name}](file://{quote(path, safe="/")})')]


def find_readme(folder):
    for name in README_NAMES:
        path = os.path.join(folder, name)
        if os.path.isfile(path):
            return path
    return None


def read_head(path, max_lines=40, max_bytes=8192):
    """First lines of a text file, or None if it looks binary."""
    try:
        with open(path, 'rb') as handle:
            data = handle.read(max_bytes)
    except OSError:
        return None
    if b'\0' in data:
        return None
    text = data.decode('utf-8', 'replace')
    return '\n'.join(text.splitlines()[:max_lines])


def text_stats(path, limit=2 * 1024 * 1024):
    """(lines, words, encoding) of a small text file, or None."""
    try:
        if os.path.getsize(path) > limit:
            return None
        with open(path, 'rb') as handle:
            data = handle.read()
    except OSError:
        return None
    if b'\0' in data:
        return None
    try:
        text, encoding = data.decode('utf-8'), 'UTF-8'
    except UnicodeDecodeError:
        text, encoding = data.decode('latin-1'), 'unknown (not UTF-8)'
    return text.count('\n') + (0 if text.endswith('\n') or not text else 1), len(text.split()), encoding


def file_hash(path, algorithm='sha256', stop=lambda: False):
    from . import hashing
    try:
        digest = hashing.new(algorithm)
    except ValueError:                                  # an algorithm this system does not provide
        return None
    try:
        with open(path, 'rb') as handle:
            while not stop():
                block = handle.read(1 << 20)
                if not block:
                    return digest.hexdigest()
                digest.update(block)
    except OSError:
        return None
    return None
