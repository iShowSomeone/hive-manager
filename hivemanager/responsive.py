# Fitting the window into the width it is really given (a tiling compositor such as Hyprland may give any width). Pure functions, so
# that they can be tested without a display.

WINDOW_MIN = (360, 300)          # the smallest size the window asks for
NAME_MIN = 180                   # list view: keep at least this much for the file name
NAME_CHROME = 56                 # icon and row padding in front of the name
COLUMN_EXTRA = 26                # margins and spacing around a column's cell
PANE_MIN = 340                   # a pane narrower than this is too narrow to show a sidebar beside it
PANE_COMFORT = 440               # the inspector gives up width before panes get narrower than this
INSPECTOR_MIN = 280


def fit_columns(width, wanted, sort_key=None):
    """The columns that still leave room for the name. `wanted` is [(key, cell width)] in order of importance; the column the list
    is sorted by is the most important."""
    room = width - NAME_CHROME - NAME_MIN
    shown = set()
    for key, size in sorted(wanted, key=lambda item: item[0] != sort_key):
        if size + COLUMN_EXTRA > room:
            break
        room -= size + COLUMN_EXTRA
        shown.add(key)
    return shown


def plan_sides(width, panes, places_width, inspector_width):
    """(show the places sidebar, inspector width or 0 to hide it) for a window `width` wide with `panes` panes."""
    places = width - places_width >= PANE_MIN * panes
    room = width - (places_width if places else 0)
    if room - PANE_MIN * panes < INSPECTOR_MIN:
        return places, 0
    spare = room - PANE_COMFORT * panes
    return places, int(max(INSPECTOR_MIN, min(inspector_width, spare)))


def wrap_lines(sizes, width, spacing):
    """Indices of `sizes` [(width, height)] grouped into lines no wider than `width` (a line always holds at least one)."""
    lines, used = [], 0
    for index, (size, _height) in enumerate(sizes):
        if lines and used + spacing + size <= width:
            lines[-1].append(index)
            used += spacing + size
        else:
            lines.append([index])
            used = size
    return lines
