# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Multi-selection logic (pure): works on any ordered list of hashable items.


def range_between(order, anchor, target):
    """Items from `anchor` to `target` inclusive, in list order. Missing anchor -> just the target."""
    if target not in order:
        return []
    if anchor not in order:
        return [target]
    a, b = order.index(anchor), order.index(target)
    low, high = min(a, b), max(a, b)
    return order[low:high + 1]


def click(selected, order, anchor, item, ctrl=False, shift=False):
    """
    Apply a click on `item`. Returns (new_selected_list, new_anchor).
    plain: only item; ctrl: toggle item; shift: range from the anchor (ctrl+shift adds the range).
    """
    selected = list(selected)
    if shift:
        span = range_between(order, anchor, item)
        if ctrl:
            return selected + [i for i in span if i not in selected], anchor or item
        return span, anchor or item
    if ctrl:
        if item in selected:
            selected.remove(item)
        else:
            selected.append(item)
        return selected, item
    return [item], item


def invert(selected, order):
    chosen = set(selected)
    return [item for item in order if item not in chosen]
