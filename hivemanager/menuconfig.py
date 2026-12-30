# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Menu customisation: which entries the right-click menu and the main menu show, and how (full / compact with a "More…"
# row / minimal). Entries are recognised by their label, so the menu builders stay as they are. Everything here is pure logic (no GTK).


SEP = ('', None, 'sep')

# id -> labels and, for a few, a label prefix
ITEM_LABELS = {
    'open': ['Open'], 'open_with': ['Open With…'], 'open_new_tab': ['Open in New Tab'], 'open_new_window': ['Open in New Window'],
    'open_admin': ['Open as Administrator', 'Open This Folder as Administrator'],
    'cut': ['Cut'], 'copy': ['Copy'], 'paste': ['Paste'], 'paste_into': ['Paste Into Folder'],
    'other_pane': ['Copy to Other Pane', 'Move to Other Pane'], 'copy_move_to': ['Copy to…', 'Move to…'], 'duplicate': ['Duplicate'],
    'rename': ['Rename…', 'Batch Rename…'], 'trash': ['Move to Trash', 'Delete from Cloud…'],
    'extract': ['Extract Here'], 'compress': ['Compress…'], 'link': ['Create Link'],
    'new_folder': ['New Folder'], 'new_file': ['New File'],
    'select_all': ['Select All'], 'select_pattern': ['Select by Pattern…'], 'toggle_hidden': ['Hide Hidden Files', 'Show Hidden Files'],
    'bookmark': ['Add Bookmark', 'Remove Bookmark', 'Bookmark This Folder'], 'terminal': ['Open Terminal Here'],
    'copy_path': ['Copy Path'], 'copy_name': ['Copy Name'], 'executable': ['Make Executable', 'Remove Execute Permission'],
    'show_in_folder': ['Show in Folder'], 'properties': ['Properties'],
}
ITEM_PREFIXES = {'open_with': ['Open with ']}

MAIN_LABELS = {
    'new_tab': ['New Tab'], 'new_window': ['New Window'], 'split': ['Split View', 'Close Split View'],
    'inspector': ['Hide Inspector', 'Show Inspector'], 'places_bar': ['Hide Places Sidebar', 'Show Places Sidebar'],
    'new_folder': ['New Folder'], 'new_file': ['New File'], 'paste': ['Paste'], 'redo': ['Redo'],
    'select_all': ['Select All'], 'open_with': ['Open With…'], 'select_pattern': ['Select by Pattern…'],
    'search_subfolders': ['Search Subfolders'], 'terminal': ['Open Terminal Here'], 'bookmark': ['Bookmark This Folder'],
    'edit_bookmarks': ['Edit Bookmarks…'], 'recent': ['Recent'], 'trash_view': ['Trash'], 'places_view': ['Places'],
    'connect_server': ['Connect to Server…'], 'custom_actions': ['Custom Actions…'], 'preferences': ['Preferences…'],
    'plugins': ['Plugins…'],
    'shortcuts': ['Keyboard Shortcuts'], 'frame_meter': ['Frame-Time Meter'],
}
MAIN_PREFIXES = {'undo': ['Undo']}
PROTECTED = {'main': {'preferences'}, 'item': set(), 'toolbar': set()}          # the main menu must always lead to Preferences

# Preferences layout: (group title, [(id, English label shown in Preferences)])
ITEM_GROUPS = [
    ('Open', [('open', 'Open'), ('open_with', 'Open with…'), ('open_new_tab', 'Open in New Tab'), ('open_new_window', 'Open in New Window'),
              ('open_admin', 'Open as Administrator')]),
    ('Edit', [('cut', 'Cut'), ('copy', 'Copy'), ('paste', 'Paste'), ('paste_into', 'Paste Into Folder'), ('duplicate', 'Duplicate'),
              ('rename', 'Rename'), ('trash', 'Move to Trash'), ('other_pane', 'Copy / Move to Other Pane'), ('copy_move_to', 'Copy / Move to…')]),
    ('Create', [('new_folder', 'New Folder'), ('new_file', 'New File'), ('templates', 'New from template')]),
    ('Archives and links', [('extract', 'Extract Here'), ('compress', 'Compress…'), ('link', 'Create Link')]),
    ('Organise', [('tags', 'Tag colours'), ('bookmark', 'Bookmark'), ('select_all', 'Select All'), ('select_pattern', 'Select by Pattern…'),
                  ('toggle_hidden', 'Show / Hide Hidden Files')]),
    ('Tools', [('terminal', 'Open Terminal Here'), ('custom_actions', 'Your custom actions'), ('scripts', 'Scripts'), ('copy_path', 'Copy Path'),
               ('copy_name', 'Copy Name'), ('executable', 'Make Executable'), ('show_in_folder', 'Show in Folder')]),
    ('Information', [('properties', 'Properties')]),
]
MAIN_GROUPS = [
    ('Windows and panels', [('new_tab', 'New Tab'), ('new_window', 'New Window'), ('split', 'Split View'), ('inspector', 'Inspector'),
                            ('places_bar', 'Places sidebar')]),
    ('Create and edit', [('new_folder', 'New Folder'), ('new_file', 'New File'), ('paste', 'Paste'), ('undo', 'Undo'), ('redo', 'Redo')]),
    ('Selection and tools', [('select_all', 'Select All'), ('open_with', 'Open With…'), ('select_pattern', 'Select by Pattern…'),
                             ('search_subfolders', 'Search Subfolders'), ('terminal', 'Open Terminal Here'), ('bookmark', 'Bookmark This Folder')]),
    ('Places', [('edit_bookmarks', 'Edit Bookmarks…'), ('recent', 'Recent'), ('trash_view', 'Trash'), ('places_view', 'Places'),
                ('connect_server', 'Connect to Server…')]),
    ('Application', [('custom_actions', 'Custom Actions…'), ('preferences', 'Preferences…'), ('plugins', 'Plugins…'), ('shortcuts', 'Keyboard Shortcuts'),
                     ('frame_meter', 'Frame-Time Meter')]),
]

# The compact style keeps these on the first level; everything else sits behind "More…" (minimal drops it)
CORE = {'open', 'cut', 'copy', 'paste', 'paste_into', 'rename', 'trash', 'properties', 'new_folder', 'new_file', 'select_all'}

STYLES = ['full', 'compact', 'minimal']

# The main menu used to repeat what the window already offers (header buttons, Places sidebar, right-click menu, shortcuts).
# These stay available (Preferences > Menus puts any of them back) but are hidden by default.
SLIM_MAIN_HIDDEN = ('inspector', 'places_bar', 'recent', 'trash_view', 'places_view', 'connect_server', 'new_folder', 'new_file', 'paste',
                    'undo', 'redo', 'select_all', 'select_pattern', 'open_with', 'terminal', 'bookmark', 'frame_meter')


TOOLBAR_ITEMS = [('view_switch', 'List / Honeycomb switch'), ('split', 'Split view button'), ('inspector', 'Inspector button'),
                 ('view_menu', 'View menu (sort and filter)')]


def key_for(scope):
    return {'main': 'main_menu_hidden', 'toolbar': 'toolbar_hidden'}.get(scope, 'menu_hidden')


def parse(text):
    return {part.strip() for part in str(text or '').split(',') if part.strip()}


def serialize(ids):
    return ','.join(sorted(ids))


def hidden_ids(options, scope='item'):
    return parse(options.get(key_for(scope), '')) - PROTECTED[scope]


def is_hidden(options, item_id, scope='item'):
    return item_id in hidden_ids(options, scope)


def set_hidden(options, item_id, hidden, scope='item'):
    """Update the option text in place. Protected entries can never be hidden."""
    ids = parse(options.get(key_for(scope), ''))
    if hidden and item_id not in PROTECTED[scope]:
        ids.add(item_id)
    else:
        ids.discard(item_id)
    options[key_for(scope)] = serialize(ids)


def _tables(scope):
    labels, prefixes = (MAIN_LABELS, MAIN_PREFIXES) if scope == 'main' else (ITEM_LABELS, ITEM_PREFIXES)
    exact = {}
    for item_id, names in labels.items():
        for name in names:
            exact[name] = item_id
    prefix = []
    for item_id, names in prefixes.items():
        for name in names:
            prefix.append((name, item_id))
    return exact, prefix


def classify(label, style, scope, tables=None):
    """The id of a menu entry (None when it is not one of the known entries, e.g. a user's custom action)."""
    if style == 'widget':
        return 'tags' if scope == 'item' else None
    if not isinstance(label, str):
        return None
    exact, prefix = tables or _tables(scope)
    if label in exact:
        return exact[label]
    for start, item_id in prefix:
        if label.startswith(start):
            return item_id
    return None


def tidy(actions):
    """No leading, trailing or doubled separators."""
    result = []
    for action in actions:
        if action[2] == 'sep':
            if not result or result[-1][2] == 'sep':
                continue
        result.append(action)
    while result and result[-1][2] == 'sep':
        result.pop()
    return result


def apply(actions, options, scope='item'):
    """(shown, extra): `actions` with the hidden entries removed; for the compact style the non-core entries move to `extra`
    (shown behind a "More…" row), for minimal they are dropped. The main menu only hides."""
    hidden = hidden_ids(options, scope)
    style = options.get('menu_style', 'full') if scope == 'item' else 'full'
    tables = _tables(scope)
    shown, extra = [], []
    for action in actions:
        label, _callback, kind = action
        if kind == 'sep':
            shown.append(action)
            extra.append(action)                 # dividers keep their place in both lists (tidy() drops the surplus)
            continue
        item_id = classify(label, kind, scope, tables)
        if item_id in hidden:
            continue
        if style != 'full' and item_id not in CORE:
            extra.append(action)
        else:
            shown.append(action)
    shown = tidy(shown)
    extra = tidy(extra)
    if style == 'compact' and extra:
        return shown, extra
    return shown, []


def merged(shown, extra):
    """What "More…" expands to: the first level, a divider, the rest."""
    return tidy(list(shown) + [SEP] + list(extra))
