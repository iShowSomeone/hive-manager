# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Batch rename rules (pure): find / replace (plain or regex), prefix / suffix, case, numbering, new extension. compute() returns
# the new names plus a list of problems so the dialog can preview and refuse conflicting results.

import os
import re

CASES = ['keep', 'lower', 'UPPER', 'Title Case', 'Sentence case']


class Rules:
    def __init__(self, find='', replace='', regex=False, prefix='', suffix='', case='keep', number=False, number_start=1,
                 number_width=2, number_position='suffix', number_sep='_', extension=None, keep_extension=True):
        self.find, self.replace, self.regex = find, replace, regex
        self.prefix, self.suffix, self.case = prefix, suffix, case
        self.number, self.number_start, self.number_width = number, number_start, number_width
        self.number_position, self.number_sep = number_position, number_sep
        self.extension = extension            # None = keep, '' = remove, 'jpg' = replace
        self.keep_extension = keep_extension  # False: the extension takes part in find / replace / case like the rest of the name


def split_name(name, keep_extension=True):
    if not keep_extension or name.startswith('.') and name.count('.') == 1:
        return name, ''
    stem, ext = os.path.splitext(name)
    if name.lower().endswith(('.tar.gz', '.tar.xz', '.tar.bz2', '.tar.zst')):
        stem, tail = name.rsplit('.tar', 1)
        ext = '.tar' + tail
    return stem, ext


def _apply_case(text, case):
    if case == 'lower':
        return text.lower()
    if case == 'UPPER':
        return text.upper()
    if case == 'Title Case':
        return text.title()
    if case == 'Sentence case':
        return text[:1].upper() + text[1:].lower()
    return text


def new_name(name, index, rules):
    stem, ext = split_name(name, rules.keep_extension)
    if rules.find:
        if rules.regex:
            stem = re.sub(rules.find, rules.replace, stem)
        else:
            stem = stem.replace(rules.find, rules.replace)
    stem = _apply_case(stem, rules.case)
    stem = rules.prefix + stem + rules.suffix
    if rules.number:
        number = str(rules.number_start + index).zfill(rules.number_width)
        stem = number + rules.number_sep + stem if rules.number_position == 'prefix' else stem + rules.number_sep + number
    if rules.extension is not None:
        ext = ('.' + rules.extension.lstrip('.')) if rules.extension else ''
    return stem + ext


def compute(names, rules, existing=()):
    """
    -> (new_names, problems). problems is a list of (index, message) for empty / invalid / duplicate names and for names that
    collide with files in the folder that are not part of the batch (`existing`).
    """
    results, problems = [], []
    try:
        for index, name in enumerate(names):
            results.append(new_name(name, index, rules))
    except re.error as exc:
        return list(names), [(0, f'Invalid pattern: {exc}')]
    outside = set(existing) - set(names)
    seen = {}
    for index, new in enumerate(results):
        if not new.strip() or new in ('.', '..') or '/' in new or '\0' in new:
            problems.append((index, 'Invalid name'))
        elif len(new.encode('utf-8')) > 255:
            problems.append((index, 'Name too long'))
        elif new in seen:
            problems.append((index, f'Same name as item {seen[new] + 1}'))
        elif new in outside:
            problems.append((index, 'Already exists in the folder'))
        seen.setdefault(new, index)
    return results, problems


def plan_moves(directory, names, new_names):
    """
    Ordered [(old_path, new_path)] steps that can be executed one after another even when names swap or chain (a -> b, b -> a):
    items whose target is also a source are first moved to a unique temporary name.
    """
    sources = set(names)
    steps, finals = [], []
    for old, new in zip(names, new_names):
        if old == new:
            continue
        if new in sources:
            temp = f'.hive-rename-{abs(hash((old, new))) % 10**8}-{len(steps)}'
            steps.append((os.path.join(directory, old), os.path.join(directory, temp)))
            finals.append((os.path.join(directory, temp), os.path.join(directory, new)))
        else:
            steps.append((os.path.join(directory, old), os.path.join(directory, new)))
    return steps + finals
