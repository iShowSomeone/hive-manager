# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# .gitignore awareness for the folder tree: which entries would git ignore? Pure Python (no git needed). Supports comments,
# negation (!), directory-only rules (trailing /), anchored rules (leading or inner /), *, ?, [...], ** and backslash escapes;
# reads every .gitignore from the repository root down to the folder plus .git/info/exclude. The last matching rule wins and
# an ignored folder ignores everything inside it, like git.

import os
import re

from .cloud import mountinfo

_CACHE = {}


def _translate(pattern):
    """Regex source of one gitignore glob (without the anchoring prefix)."""
    out = []
    i, n = 0, len(pattern)
    while i < n:
        c = pattern[i]
        if c == '\\' and i + 1 < n:
            out.append(re.escape(pattern[i + 1]))
            i += 2
            continue
        if c == '*':
            if pattern[i:i + 2] == '**':
                j = i + 2
                if pattern[i - 1:i] in ('', '/') and pattern[j:j + 1] == '/':
                    out.append('(?:.*/)?')                  # "**/" = any number of directories (also none)
                    i = j + 1
                    continue
                out.append('.*')
                i = j
                continue
            out.append('[^/]*')
        elif c == '?':
            out.append('[^/]')
        elif c == '[':
            j = pattern.find(']', i + 2)
            if j == -1:
                out.append(re.escape(c))
            else:
                body = pattern[i + 1:j]
                if body[:1] == '!':
                    body = '^' + body[1:]
                out.append('[' + body.replace('\\', '\\\\') + ']')
                i = j
        else:
            out.append(re.escape(c))
        i += 1
    return ''.join(out)


class Rule:
    __slots__ = ('regex', 'negate', 'dir_only')

    def __init__(self, line):
        line = line.rstrip('\n').rstrip('\r')
        if not line.strip() or line.startswith('#'):
            raise ValueError('blank')
        while line.endswith(' ') and not line.endswith('\\ '):
            line = line[:-1]
        self.negate = line.startswith('!')
        if self.negate:
            line = line[1:]
        elif line.startswith('\\!') or line.startswith('\\#'):
            line = line[1:]
        self.dir_only = line.endswith('/')
        line = line.rstrip('/')
        if not line:
            raise ValueError('empty')
        anchored = '/' in line
        line = line.lstrip('/')
        body = _translate(line)
        self.regex = re.compile(('^' if anchored else '^(?:.*/)?') + body + '$')

    def matches(self, rel, is_dir):
        return (is_dir or not self.dir_only) and self.regex.match(rel) is not None


def parse(text):
    rules = []
    for line in text.splitlines():
        try:
            rules.append(Rule(line))
        except (ValueError, re.error):
            continue
    return rules


class Matcher:
    """Rules of one repository, each tied to the folder of its .gitignore."""

    def __init__(self, root):
        self.root = root
        self.sets = []            # [(base dir, [Rule])] in precedence order (later wins)

    def add(self, base, rules):
        if rules:
            self.sets.append((base, rules))

    def _decide(self, full, is_dir):
        verdict = False
        for base, rules in self.sets:
            if full != base and not full.startswith(base.rstrip('/') + '/'):
                continue
            rel = full[len(base):].lstrip('/')
            if not rel:
                continue
            for rule in rules:
                if rule.matches(rel, is_dir):
                    verdict = not rule.negate
        return verdict

    def ignored(self, full, is_dir=False):
        """True when git would ignore `full` (or when one of its parent folders inside the repository is ignored)."""
        if full == self.root or not full.startswith(self.root.rstrip('/') + '/'):
            return False
        parts = full[len(self.root):].strip('/').split('/')
        current = self.root
        for index, part in enumerate(parts):
            current = os.path.join(current, part)
            last = index == len(parts) - 1
            if self._decide(current, is_dir if last else True):
                return True
        return False


def find_repo(path):
    """The nearest folder at or above `path` that contains a .git entry, or None."""
    if mountinfo.is_cloud_path(path):                       # walking up a cloud mount is one round trip per level
        return None
    current = os.path.abspath(path)
    while True:
        if os.path.exists(os.path.join(current, '.git')):
            return current
        parent = os.path.dirname(current)
        if parent == current:
            return None
        current = parent


def _read(path):
    try:
        with open(path, encoding='utf-8', errors='replace') as handle:
            return handle.read(262144)
    except OSError:
        return ''


def for_folder(path):
    """A Matcher for the repository containing `path` (None outside a repository). Rules of the .gitignore files between the
    repository root and `path` are loaded; the result is cached until one of those files changes."""
    root = find_repo(path)
    if root is None:
        return None
    chain = [root]
    relative = os.path.relpath(os.path.abspath(path), root)
    if relative != '.':
        current = root
        for part in relative.split(os.sep):
            current = os.path.join(current, part)
            chain.append(current)
    files = [os.path.join(root, '.git', 'info', 'exclude')] + [os.path.join(d, '.gitignore') for d in chain]
    stamp = []
    for item in files:
        try:
            stamp.append((item, os.stat(item).st_mtime_ns))
        except OSError:
            stamp.append((item, 0))
    key = (root, os.path.abspath(path))
    cached = _CACHE.get(key)
    if cached and cached[0] == stamp:
        return cached[1]
    matcher = Matcher(root)
    matcher.add(root, parse(_read(files[0])))
    for directory in chain:
        matcher.add(directory, parse(_read(os.path.join(directory, '.gitignore'))))
    if len(_CACHE) > 32:
        _CACHE.clear()
    _CACHE[key] = (stamp, matcher)
    return matcher
