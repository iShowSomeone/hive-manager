# Hive Manager plugins (API 1)

- [Using plugins](#using-plugins)
- [Quick start: your first plugin](#quick-start-your-first-plugin)
- [plugin.json reference](#pluginjson-reference)
- [For authors](#for-authors): the three runtimes, `ctx` and `api`
- [Recipes](#recipes)
- [Testing and debugging](#testing-and-debugging)
- [Publishing](#publishing)
- [Troubleshooting](#troubleshooting)

## Using plugins

Open **Preferences > Plugins** (first entry, also "Plugins…" in the three-bar menu).

| Tab | What it does |
|---|---|
| Installed | Switch on or off, open on double-click, install missing dependencies, remove |
| Discover | Official plugins from GitHub: Install or Update |
| Add | Install from a GitHub address, `.zip` or folder |

1. Install. A new or updated plugin is always **off**.
2. Switch it on. If it needs distribution packages, Hive Manager lists them and asks before installing.
3. Right-click a file > **Open in …**, or switch on **Open on double-click**.

A plugin can do anything your user account can; it is not sandboxed. Plugins never update by themselves.
They are off in the administrator window. `hive-manager --no-plugins` starts without them.

Installed plugins are in `~/.local/share/hive-manager-plugins/`, their data in `~/.local/share/hive-manager-plugin-data/`.
Removing a plugin keeps its data.

## Quick start: your first plugin

```sh
mkdir -p ~/plugin-dev/hello && cd ~/plugin-dev/hello
cat > plugin.json <<'END'
{"api": 1, "id": "hello", "name": "Hello", "version": "0.1.0",
 "description": "Says hello", "entry": "main.py", "opens": {"extensions": ["txt"]}}
END
cat > main.py <<'END'
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk

def create(ctx):
    return Gtk.Label(label=f'Hello! You opened {ctx.files}')
END
HIVE_PLUGIN_PATH=~/plugin-dev hive-manager
```

Close other Hive Manager windows first, so the new environment variable is used. Then switch **Hello** on and
right-click a `.txt` file.

## plugin.json reference

| Key | Required | Meaning |
|---|---|---|
| `api` | yes | `1` |
| `id` | yes | 2 to 41 of a-z, 0-9, `-`; unique; also the installed folder name |
| `name` | yes | shown to users |
| `version` | yes | `1.2.3`; Discover offers Update when it rises |
| `description`, `author`, `license` | no (the official list needs a description) | shown or for reference |
| `homepage` | no | `https://` address; adds a Website button |
| `min_app` | no | oldest Hive Manager that works, such as `1.1.1` |
| `runtime` | no | `window` (default), `command`, `extension` |
| `entry` | window, extension | `.py` file in the plugin folder (default `main.py`) |
| `command` | command | the program and its arguments |
| `opens.extensions` | no | file name endings it opens |
| `requires.commands` / `requires.modules` | no | programs / Python modules that must exist |
| `deps` | no | packages per distribution family |

## For authors

A plugin is a folder with `plugin.json`. Publish it as a GitHub repository (with `plugin.json` at the top, or in a
folder whose address users paste, such as `https://github.com/you/repo/tree/main/my-plugin`).

```json
{
  "api": 1,
  "id": "hello-text",
  "name": "Hello Text",
  "version": "1.0.0",
  "description": "Shows a text file",
  "author": "you",
  "license": "GPL-3.0-or-later",
  "min_app": "1.1.1",
  "runtime": "window",
  "entry": "main.py",
  "opens": {"extensions": ["txt", "log"]},
  "requires": {"commands": [], "modules": []}
}
```

`deps` (optional) lists the distribution packages the plugin needs, per family:

```json
"deps": {
  "debian": ["python3-pil"],
  "arch": ["python-pillow"],
  "fedora": ["python3-pillow"],
  "suse": ["python3-Pillow"]
}
```

`debian` covers Ubuntu, Mint and other apt systems, `arch` covers pacman, `fedora` covers dnf and rpm-ostree, `suse` covers zypper.
Hive Manager checks them when the plugin is installed, switched on or used, lists the missing ones, and installs them
after the user agrees (with a password prompt). Plain package names only, 30 at most: no options, paths, addresses,
package files or AUR-only packages. Keep `requires` for programs or modules that must exist on every distribution.

`requires.modules` are Python modules, `requires.commands` are programs.

### runtime "window" (recommended)
Runs in its own process, so a crash or leak cannot hurt the file manager.

```python
import gi
gi.require_version('Gtk', '4.0')
from gi.repository import Gtk


def create(ctx):
    view = Gtk.TextView(editable=False, monospace=True)
    if ctx.files:
        with open(ctx.files[0], encoding='utf-8', errors='replace') as handle:
            view.get_buffer().set_text(handle.read(1_000_000))
    return Gtk.ScrolledWindow(child=view)
```

`ctx`: `files`, `folder`, `plugin_dir`, `data_dir`, `window`, `set_title(text)`, `add_header_button(label, tooltip, callback)`,
`add_shortcut('<Control>s', callback)`, `set_close_guard(has_unsaved)`, `confirm(title, body, yes_label, callback)`,
`notify(text)`, `get_setting(key, default)`, `set_setting(key, value)`, `copy_text(text)`.

### runtime "command"
Any language. Replace `entry` with `"command": "myviewer %F"` (`%f` first file, `%F` all files, `%d` folder,
`%n` first name). No shell is used.

### runtime "extension"
Runs inside Hive Manager and can change its behaviour. Define any of these in the entry file:

| Function | When | Return |
|---|---|---|
| `activate(api)` | loaded | |
| `deactivate(api)` | switched off | |
| `context_actions(api, paths, folder)` | right-click menu | `[(label, callback)]`, at most 5 |
| `main_actions(api)` | three-bar menu | `[(label, callback)]`, at most 5 |
| `on_activate(api, path)` | a file is opened by double-click / Enter | `True` if you handled it |
| `on_folder_changed(api, path)` | a folder was opened | |

`api`: `notify(text, error=False)`, `current_folder()`, `selected_paths()`, `navigate(path)`, `refresh()`,
`copy_text(text)`, `add_css(css)`, `get_setting`, `set_setting`, `data_dir`, `plugin_dir`.

Extension hooks run on the interface thread: return quickly and do slow work in a thread (hand results back with
`GLib.idle_add`, without using `api` from the thread). A hook that raises switches the plugin off.

### Rules
- Use only `ctx` / `api`. Other `hivemanager` modules may change in any release.
- Never overwrite without asking. Write to a temporary file, then rename.
- Do not read huge files on the interface thread.

### Testing
`HIVE_PLUGIN_PATH=/path/to/folder-that-holds-your-plugin python3 hive-manager.py`

### Licence
Official plugins are GPL-3.0-or-later. Python plugins are loaded together with GPL code, so check that your licence
is compatible (this is not legal advice).


## Recipes

**Slow work without freezing the window**

```python
import threading
from gi.repository import GLib

def load():
    result = expensive()                  # no GTK calls in this thread
    GLib.idle_add(show, result)           # back on the interface thread
threading.Thread(target=load, daemon=True).start()
```

**Do not lose unsaved work**

```python
ctx.set_close_guard(lambda: buffer.get_modified())     # asks "Discard?" on close
```

**Save without damaging the original on failure**

```python
import os, tempfile
handle, temp = tempfile.mkstemp(dir=os.path.dirname(path))
with os.fdopen(handle, 'w', encoding='utf-8') as out:
    out.write(text)
os.chmod(temp, os.stat(path).st_mode & 0o777)
os.replace(temp, path)
```

**Next / previous file:** `ctx.files` holds the selected files; `ctx.folder` is the folder on screen.

**Your own module:** put `helpers.py` next to `main.py` and `import helpers` (window plugins only; in an extension,
load it with `importlib` from `api.plugin_dir` so names cannot clash).

## Testing and debugging

- `HIVE_PLUGIN_PATH=/folder/that/contains/plugins` loads plugins from your working folder (several, separated by `:`).
- Window and command plugins start fresh on every open: edit the file and open again.
- Extensions are loaded once: switch off and on after editing.
- Output, including tracebacks: `~/.local/share/hive-manager-plugin-data/<id>/last-run.log` (window, command).
  Run `hive-manager` from a terminal to see extension errors.
- The reason a plugin cannot load is shown on its card.

## Publishing

**Your own repository:** put `plugin.json` at the top (or in a sub-folder) and give people the address,
for example `https://github.com/you/my-plugin` or `https://github.com/you/repo/tree/main/my-plugin`.
Branch names with `/` are not supported. The download must stay under 30 MB.

**The official repository** (`hive-manager-plugins`): one folder per plugin, then `python3 tools/build_index.py`.
See that repository's README.

## Troubleshooting

| Problem | Fix |
|---|---|
| "No plugin.json found there" | The address points at the wrong folder |
| Plugin does not appear | Check the card for errors; `id`, `name`, `version`, `api` are required |
| No "Open in …" entry | Switch the plugin on; its `opens.extensions` must match the file |
| Dependency install fails | Run the shown package name in your package manager; refresh its lists |
| Discover says it cannot load | No network, or `index.json` is not yet on the `main` branch |
| Hive Manager misbehaves | `hive-manager --no-plugins`, then switch the plugin off |
