# Changelog

## 1.1.1 (2026-12-30)

### Added
- Plugins: viewers and editors in their own windows, external programs, and extensions that change how Hive Manager behaves.
- Preferences > Plugins: switch on, remove, install from a folder, .zip or GitHub address, and browse the official list.
- Preferences > About, with Check for Updates (runs only when you press it).
- Plugins can list distribution packages ("deps" in plugin.json); Hive Manager asks, then installs them.
- "Plugins…" in the main menu, "Open in <plugin>" in the right-click menu, optional double-click opening.
- `--no-plugins` starts in safe mode.
- Guide for users and plugin authors: docs/PLUGINS.md.

### Changed
- The Flatpak build and the unused Flatpak host helper were removed.

## 1.0.2 (2026-12-29)

### Fixed
- The window was cut off when a tiling desktop such as Hyprland gave it less than 900 pixels. It now fits narrow windows: toolbar
  buttons, the places sidebar and the inspector fold away as needed and come back when there is room.
- In split view file names were squeezed to a few letters. List columns are now hidden when a pane is narrow.
- The inspector was pushed off the edge of the window in split view.
- Grid and list view: dragging a file often drew a selection box instead. Now a drag that starts on a file's tile or row moves the
  file, and one that starts on a gap or empty space selects, as in Windows.
- Files now highlight while the selection box is being drawn, and the list scrolls when the box reaches its edge.
- Cloud files without a file ending (common on Google Drive) showed no type. The provider is now asked for it.
- A slow or very large folder now opens at once with "Loading…" instead of leaving the window on the old folder.
- A folder could open scrolled to its middle.
- "Open in Terminal" could open the folder of an earlier terminal (Ptyxis ignores the requested folder when it has no window open).
- Cloud files could show as "Empty document" or "File" instead of their real type.

## 1.0.1 (2026-12-27)

First public release.

- Four views: list, grid, columns and honeycomb.
- Tabs, split view, inspector, places sidebar and bookmarks.
- Search this folder or every subfolder, including text inside files, with filters for type, date and size.
- Copy, move, trash, undo and redo, batch rename, archives and colour tags.
- Themes, colours, animations and menus you can customise in Preferences.
- Optional cloud accounts (Google Drive, MEGA and others) through rclone.
- Optional file chooser and "Show in folder" service for other applications.
- Terminal commands (`hive-manager --help`) with bash and fish tab completion.
- One installer (`install.sh`), and an Arch PKGBUILD.
- English only. Licensed under GPL-3.0-or-later.
