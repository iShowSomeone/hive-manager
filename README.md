# Hive Manager

A GTK 4 file manager for Linux with four views, including a **honeycomb of tiles under a fisheye lens** that reuses the look and
drawing code of [Hive Launcher](https://ishowsomeone.github.io/). It runs on any desktop or window manager that can run GTK 4
(GNOME, KDE Plasma, Xfce, Cinnamon, MATE, Sway, Hyprland and others), on Wayland and X11.

**Contents:** [Features](#features) · [Install](#install) · [Using it](#using-it) · [Cloud storage](#cloud-storage) ·
[Plugins](#plugins) · [Updates](#updates) · [Customising](#customising) · [Command line](#command-line) · [Troubleshooting](#troubleshooting) · [Development](#development)

<table>
  <tr>
    <td align="center" width="50%">
      <img width="1375" height="788" alt="List view" src="https://github.com/user-attachments/assets/a97459a0-3030-47b3-abcd-225856db960d" /><br />
      <sub>Honeycomb view</sub>
    </td>
    <td align="center" width="50%">
      <img width="1375" height="788" alt="Grid view" src="https://github.com/user-attachments/assets/0c08c2ed-ec2b-4ce7-b9f2-f2407ad32421" /><br />
      <sub>List view</sub>
    </td>
  </tr>
  <tr>
    <td align="center" width="50%">
      <img width="1375" height="788" alt="Columns view" src="https://github.com/user-attachments/assets/10f6f025-47f8-448c-bc33-6417ee68fce4" /><br />
      <sub>Grid view</sub>
    </td>
    <td align="center" width="50%">
      <img width="1375" height="788" alt="Honeycomb view" src="https://github.com/user-attachments/assets/08c831c4-ee6b-4cbf-9edd-6481547be06e" /><br />
      <sub>Column view</sub>
    </td>
  </tr>
</table>

<p align="center">
  <img width="1007" height="742" alt="Preferences menu" src="https://github.com/user-attachments/assets/23cf6ed2-bbbf-4b91-a6fa-9170c16fe17c" /><br />
  <sub>Preferences menu</sub>
</p>

<p align="center">
  <img width="1390" height="784" alt="Cloud storage support" src="https://github.com/user-attachments/assets/7ceca4ca-a4af-486c-9304-adaded0dcfb4" /><br />
  <sub>Cloud storage support</sub>
</p>

<p align="center">
  <img width="994" height="759" alt="image" src="https://github.com/user-attachments/assets/81369d35-cddb-4a00-baeb-0e90427549e9" /><br />
  <sub>Plugins</sub>
</p>



## Features

- List (default), grid, columns and honeycomb views; tabs and split view.
- Search this folder or every subfolder, including text inside files.
- An inspector with previews, a folder tree, git information, checksums and tags.
- Copy, move, trash, undo and redo, batch rename, compress and extract.
- Optional cloud accounts (Google Drive, OneDrive, Dropbox, MEGA and more).
- Plugins for viewers, editors and new behaviour, from the official list or any GitHub repository.
- Themes, presets, colours, animations and configurable menus. English only.

## Install

Hive Manager needs Python 3.8+, GTK 4.6+, PyGObject 3.42+, pycairo and `xdg-utils`. Pick one of the two ways below.

### From source (recommended, all features)

```
git clone https://github.com/iShowSomeone/hive-manager.git
cd hive-manager
sh install.sh
```

No `git`? Download the source ZIP from the repository page, unzip it, open a terminal in that folder and run `sh install.sh`.

This installs for your user only, adds a menu entry and a `hive-manager` command, and offers to install any missing system
packages with your distribution's package manager. Use `sh install.sh`, not `./install.sh`: downloaded files may not be executable.
If `hive-manager` is not found in a terminal, add `~/.local/bin` to your `PATH`.

To update, run `git pull && sh install.sh` in that folder (or download the new ZIP and run `sh install.sh`). Your settings are kept. To remove it, run
`sh install.sh --uninstall`.

To try it without installing, run `python3 hive-manager.py`. There is no build step.

### Arch Linux (PKGBUILD)

> **AUR package: coming soon.** Hive Manager is not on the AUR yet, because new AUR account registration is currently closed.
> It will be published after registration reopens. Until then, build it from this repository as shown below.

The recipe is in `packaging/arch/PKGBUILD`. It downloads the source of the matching release tag (`v<version>`), so it works once
that release is published and `url=` in the file points to the repository. Then, on an up-to-date Arch system with `base-devel`:

```
cd packaging/arch
makepkg -si
```

pacman installs the required packages (`python`, `python-gobject`, `python-cairo`, `gtk4`, `xdg-utils`, `shared-mime-info`).
It lists the optional ones after installation; install those you want. The package does not include `install.sh`, so for the
system integrations see [Desktop integration](#desktop-integration). Remove it with `sudo pacman -R hive-manager`.

### Required packages, if you install them yourself

| Distro | Command |
|---|---|
| Debian / Ubuntu / Mint | `sudo apt install python3 python3-gi python3-gi-cairo gir1.2-gtk-4.0 xdg-utils` |
| Fedora | `sudo dnf install python3 python3-gobject python3-cairo gtk4 xdg-utils` |
| Arch / Manjaro | `sudo pacman -S python python-gobject python-cairo gtk4 xdg-utils` |
| openSUSE | `sudo zypper install python3 python3-gobject python3-gobject-cairo typelib-1_0-Gtk-4_0 xdg-utils` |
| Alpine | `sudo apk add python3 py3-gobject3 py3-cairo gtk4.0 xdg-utils` |

Optional, each adds a feature: Pillow (faster photo thumbnails), `git`, `ffmpeg`, `p7zip`, `unrar`, `zstd`, `polkit`
(administrator mode), `gvfs` (network places and drives), `rclone` and `fuse3` (cloud storage).

### Desktop integration

While it runs, `sh install.sh` asks about each of these. All are off unless you answer yes:

- make Hive Manager your default file manager;
- list it under "Open with" for folders;
- use it as the Open / Upload / Save dialog of other apps;
- let other apps' "Show in folder" open it.

To change your choices, run `sh install.sh` again: features that are on are offered again, and answering no turns them off.
Log out and in once after turning on the file dialog. With older versions of `xdg-desktop-portal`, it asks for your password
to copy one file to `/usr/share`.

With the Arch package, you can make Hive Manager the default file manager with:

```
xdg-mime default com.github.iShowSomeone.HiveManager.desktop inode/directory
```

For scripts and unattended installs, see `sh install.sh --help`.

## Using it

### Views (`Alt+1` to `Alt+4`, or the buttons in the top bar)

| View | What it is |
|---|---|
| **List** | Name, size, modified, type (and optionally permissions / owner) with sortable, resizable columns. |
| **Grid** | The icon grid Nautilus calls "Grid": a big picture with its name under it, as many columns as fit. `Ctrl` + mouse wheel, `Ctrl +` / `Ctrl -` or Preferences change the icon size (small … huge). Arrow keys move over rows **and** columns; `Shift` extends, `Ctrl` + arrows moves the outline only. |
| **Columns** | Miller columns (macOS Finder, ranger): one column per folder on the way here; to the right of the current column the selected folder's contents (a file's details are in the inspector). `Right` enters the selected folder and selects its first item, `Left` goes to the parent, clicking an item in any column opens that column's folder. Column width: Preferences or drag a column border. |
| **Honeycomb** | The fisheye lattice of tiles. |

The view you pick in the top bar is the view of EVERY folder and pane (Preferences → Views → *Remember the view of each folder* changes that). All four share selection, drag and drop, the context menu, type-to-search, tags, thumbnails and the
inspector.

### Keys and mouse

| Action | How |
|---|---|
| Select | click; `Ctrl`+click toggles, `Shift`+click selects a range, drag on empty space draws a rubber band (`Shift`+drag in the honeycomb), `Ctrl+A` / `Ctrl+I` select all / invert |
| Open a folder or file | **double-click** or `Enter` (single-click is an option in Preferences) |
| Go up / back / forward | `Backspace`, `Alt+Up` / `Alt+Left`, `Alt+Right` (or mouse buttons 8 / 9), the toolbar, or the centre tile |
| Places (folders, bookmarks, drives, network, Trash) | `Alt+Home` or the ⌂ button |
| Type a path | `Ctrl+L` (`~`, relative paths, `file://`, `trash://`) |
| Search this folder / subfolders | just type / `Ctrl+F` then type |
| **Tabs** | `Ctrl+T` new, `Ctrl+W` close, `Ctrl+Tab` / `Ctrl+Shift+Tab` switch, `Ctrl+1…9`, middle-click a folder to open it in a new tab |
| **Split view** | `F3` on / off, `F6` switch pane, `F7` copy / `F8` move to the other pane (drag and drop between panes works too) |
| Copy / cut / paste | `Ctrl+C` / `Ctrl+X` / `Ctrl+V` (works with Nautilus, Dolphin, Thunar ...) |
| Open a path you copied as text | `Ctrl+Shift+V` (or `Ctrl+V` when no files are on the clipboard); a file path opens its folder with the file selected |
| Drag and drop | drag tiles onto a folder tile or a breadcrumb; drop in from / out to other apps |
| New folder, rename | `Ctrl+Shift+N`, `F2` (several selected items open **Batch rename**: find / replace, regex, prefix / suffix, case, numbering, extension, live preview) |
| Trash / delete forever / undo | `Delete` / `Shift+Delete` / `Ctrl+Z`, `Ctrl+Shift+Z` |
| **Compress / Extract** | right-click: zip, tar.gz, tar.xz, tar.bz2 (and tar.zst / 7z when the tools exist); Extract Here for archives. Double-clicking an archive unpacks it next to itself unless an archive app is your default for it (Preferences → Files and sorting) |
| **Create link** | right-click → Create Link (a symbolic link next to the original) |
| **Tags** | the coloured dots in the right-click menu or the inspector (also free-form tags); dots show on tiles; filter in the View menu |
| **Custom actions** | ☰ → Custom Actions… (see below) |
| **Network** | Places → *Connect to Server…* (`smb://`, `sftp://`, `ftp://`, `dav://`, `nfs://`), remembered servers appear in Places |
| Open with, terminal, copy path, bookmark | right-click menu (`F4` terminal here, `Ctrl+Shift+C` copy path, `Ctrl+D` bookmark) |
| Quick preview | `Space` on a tile |
| Sort / filter / hidden files | **View** menu, `Ctrl+H` |
| Preferences | `Ctrl+,` (live preview, presets) · all shortcuts: `F1` |

A double-click may be 12 px and 0.5 s apart by default; change it under Preferences → General.

### Search (`Ctrl+F`)

Choose **This folder** (filters as you type) or **All subfolders** (searches every level and streams results in).

* Several words must all appear in the name (`report 2026`); `*` and `?` are wildcards matched against the whole name (`*.png`, `IMG_20??.*`).
* **Filters**: type (folders, documents, images, audio, video, archives, other), modified (24 h / 7 / 30 days / year), size (small … huge),
  *Search inside text files* (finds files whose text contains the words and shows the matching line), *Match case*. A filter alone is a
  search ("all images from the past week").
* Results are normal items: open, rename, drag, copy, "Show in Folder"; right-click empty space for batch actions on all results.
* Preferences → Search picks the default scope. Backspace or `Esc` leaves the search.

### Inspector (`F9`)

- **Folder:** a GitHub-style **tree** (expand in place, click a file to reveal it, double-click a folder to open it) that you can
  **copy** as text, Markdown, JSON or a path list; what the folder is made of (stacked bar by file type); largest and newest files;
  **git** branch, ahead / behind, change counts and last commit; a **README** preview; tags; details.
- **File:** a large image preview or the first lines of a text file; image size, line / word counts, media info; **SHA-256 / SHA-1 / MD5**
  on demand (copied to the clipboard); **copy the path** as full path, `~` path, `file://` URI, shell-quoted or a Markdown link; open with ...
- **Several items:** totals and composition, copy the list or the tree of the selection, compress, batch rename, tags.
- **Places / Trash:** free space, mount / unmount / eject, restore, empty.

### Archives

An archive is extracted into a folder named after it. If it already holds a single top-level folder, it is not wrapped a second
time. What double-clicking an archive does is set under Preferences → Files and sorting.

## Cloud storage

Cloud accounts appear as folders in the Places sidebar. Add them under Preferences → Cloud storage. Supported: Google Drive,
Microsoft OneDrive, Dropbox, Box, MEGA, Nextcloud / ownCloud / WebDAV, S3-compatible storage, Backblaze B2 and existing rclone
remotes. They need `rclone` and FUSE 3 (MEGA can use MEGAcmd instead); the **Install missing tools** button can install them.

- Deleting on Google Drive, OneDrive, Dropbox or Box moves the item to the provider's trash. Elsewhere it is permanent, and Hive
  Manager asks first.

## Plugins

Plugins add viewers, editors, external tools and menu actions. Open **Preferences → Plugins** (the first entry, also
**Plugins…** in the ☰ menu).

| Tab | What it does |
|---|---|
| **Installed** | switch plugins on or off, open files with them on double-click, install missing dependencies, remove |
| **Discover** | install or update official plugins from [hive-manager-plugins](https://github.com/iShowSomeone/hive-manager-plugins) |
| **Add** | install from a GitHub address, a folder or a `.zip` file |

- A new or updated plugin is **off** until you switch it on. Then right-click a file → **Open in …**.
- If a plugin needs system packages, Hive Manager lists them, asks you, and installs them with your distribution's package
  manager (it asks for your password).
- Plugins open in their own window or run an external program. **Extensions** run inside Hive Manager and can change what it
  does, so they ask for confirmation first.
- **A plugin is not sandboxed:** it can do anything your user account can. Only use plugins from people you trust.
- Plugins are stored in `~/.local/share/hive-manager-plugins`. Uninstalling Hive Manager does not delete them.
- They are off in administrator mode. If one causes trouble, close Hive Manager and start it with `hive-manager --no-plugins`.

To write your own, see the [plugin guide](docs/PLUGINS.md).

## Updates

**Preferences → About → Check for Updates** compares your version with the latest GitHub release. It contacts GitHub only
when you press the button and installs nothing: update as described under [Install](#install). The About page also links to the
release notes and issue tracker, and copies your system details for bug reports.

## Customising

Open Preferences with `Ctrl+,`. Presets: **Honey Hive** (default), **Neon Nights**, **Holographic**, **Glass Circles**, **Blueprint**, **Terminal**, **Flat & Minimal**. You can save your own look, and export or back up all settings.
File and folder icons are drawn by Hive Manager by default; Preferences → Files and sorting → *Icon style* switches to your system
icon theme. Settings are stored in `~/.config/hive-manager/config.json`.

### Custom actions

`☰ → Custom Actions…` creates and opens `~/.config/hive-manager/actions.json`:

```json
[{"name": "Open in VS Code", "command": "code %F", "requires": "code", "when": "any"},
 {"name": "Compare with Meld", "command": "meld %F", "requires": "meld", "min": 2, "max": 2},
 {"name": "Run script", "command": "python3 %f", "when": "files", "patterns": ["*.py"], "terminal": true, "max": 1}]
```

`%f` first path · `%F` all selected paths (separate arguments) · `%d` current folder · `%n` first name · `%%` a percent sign.
`when`: `any` / `files` / `folders`; `patterns`: file-name globs; `min` / `max`: how many items; `requires`: a program that must exist.
Commands are split like a shell would but **never run through a shell**, so file names cannot inject commands.

## Command line

`hive-manager` (or `python3 hive-manager.py`) opens a window, or, with one of the commands below, prints something or changes a
setting and exits. The commands need **no GTK and no display** (so `--doctor` also works when the program cannot start).

```
hive-manager [PATH]                       open a folder (the open window is reused; --new-window forces a new one)
hive-manager ~/Pictures --view grid --sort date --reverse       choose the view (list, grid, columns, hive) and the sorting
hive-manager --select ~/Documents/report.pdf                    show the file in its folder, selected (-s style; also --show-items)
hive-manager --show-folders A B | --show-properties A B         several folders / the Properties window
hive-manager -o show_hidden=true -o tile_size=1.2               any option for THIS run only (nothing is saved)
hive-manager --preset neon --theme gruvbox --shape hexagon      look options for this run (see --help)
hive-manager --no-restore | --maximized | --fullscreen          how the window starts
hive-manager --no-plugins                 safe mode: start without any plugin

hive-manager --list WHAT                  presets, themes, shapes, layouts, views, sort-keys, renderers, styles, hovers, patterns,
                                          open-animations, border-styles, border-modes, options   (add --json for scripts)
hive-manager --config-path                where the settings file is
hive-manager --config-show [KEY]          the effective settings (all, or one)
hive-manager --set view_mode=grid --set sort_key=size           change settings for good (checked; nothing changes on an error)
hive-manager --unset sort_key             back to the default
hive-manager --backup-settings [FILE]     copy the settings (default: a dated file in the current folder)
hive-manager --restore-settings FILE      use those settings (the current ones are kept aside)
hive-manager --reset-settings [--yes]     forget all settings and presets (the old file is kept aside; asks first)

hive-manager --doctor [--json]            check Python, GTK, helper programs, settings, cloud tools, whether a window is open
hive-manager --is-running                 exit status 0 when a window is open, 1 when not
hive-manager --quit                       close the running Hive Manager
hive-manager --cloud-list                 your cloud accounts and whether they are connected
hive-manager --cloud-connect NAME         connect an account (the mount stays up; a window opened later uses it)
hive-manager --cloud-disconnect NAME|all  disconnect
hive-manager --completion bash|zsh|fish   print a tab-completion script (install.sh installs bash and fish for you)
hive-manager --version | --help
```

If Hive Manager is open, `--set`, `--restore-settings` and `--reset-settings` tell you so: the open program keeps its own copy of
the settings and saves it again, so close it first (or change the setting in Preferences).

## Troubleshooting

- **No menu entry:** it is created by `sh install.sh`, not by running `python3 hive-manager.py`. On a Live ISO nothing survives
  a reboot, so run the installer once per session.
- **Something does not start or is missing:** run `hive-manager --doctor`, or `sh install.sh --doctor` for the installation.
- **A plugin misbehaves:** start with `hive-manager --no-plugins`, then switch it off. Its card shows the last error, and
  its output is in `~/.local/share/hive-manager-plugin-data/<plugin>/last-run.log`.
- **Slow or broken behaviour:** `python3 hive-manager.py --selftest --no-save` tests every feature and prints PASS / FAIL;
  `--bench` measures frame times. Preferences has a performance log. Include the output in your bug report.

## Development

```
python3 -m unittest discover -s tests -v
```

The tests need `python3-gi` but no display. Set `HIVE_TESTS_FAKE_GTK=1` to use the built-in GTK stand-ins even when GTK is installed.

| Path | What is in it |
|---|---|
| `hive-manager.py` | entry point |
| `hivemanager/` | the program: `window.py`, `pane.py`, the views, the inspector, file operations, settings |
| `hivemanager/cloud/` | cloud accounts and the tool installer |
| `hivemanager/plugins/` | plugin loading, installing, dependencies and the plugin window host |
| `docs/PLUGINS.md` | guide for plugin users and authors |
| `tests/`, `tools/` | tests and developer helpers |
| `packaging/arch/`, `data/` | packaging files and icons |
| `install.sh` | the installer |

## Licence

GPL-3.0-or-later, like Hive Launcher (this project ports its drawing and layout code).
