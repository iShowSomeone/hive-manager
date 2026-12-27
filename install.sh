#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Hive Manager installer: ONE script that installs, checks and removes everything. Per user, no root needed.
#
#   sh install.sh                      install Hive Manager: checks (and offers to install) what it needs, copies the program to
#                                      ~/.local/share/hive-manager, adds the application-menu entry, the icon and a "hive-manager"
#                                      command (~/.local/bin), and picks the performance profile that suits this computer (once)
#   sh install.sh --uninstall          remove everything this script ever installed and restore the old settings
#                                      (your settings are kept; add --purge to delete them too, --yes to skip the question)
#   sh install.sh --doctor             only check the current state (also shows your default file manager)
#
# Optional integrations: the installer ASKS you about each one while it runs. Every one is off unless you answer yes, a feature that is
# already on is offered again (answering no turns it off), and --uninstall reverses all of them:
#   - make Hive Manager your default folder opener (the previous setting is remembered and restored)
#   - list it in other apps' "Open with" for folders
#   - use it as the Open / Upload / Save dialog of other apps (xdg-desktop-portal; the desktop's chooser stays as the fallback)
#   - let other apps' "Show in folder" start it (a user D-Bus service that SHADOWS Nautilus/Dolphin/Thunar)
# No questions are asked when there is no terminal to answer from, or with --yes. For unattended installs the features can be named:
#   --default  --open-with  --file-chooser  --show-in-folder   (and --refresh rewrites the two services that are already installed)
#
# Options:
#   --prefix DIR       put the program files in DIR/share/hive-manager and the command in DIR/bin (default: ~/.local)
#   --profile NAME     performance profile to store on the first install: light, balanced, full or auto (default: detected from
#                      this computer's RAM and cores). An existing choice in the settings is never changed.
#   --in-place         do not copy: run Hive Manager from THIS folder (for developers; moving the folder breaks the entry)
#   --deps             only install the programs Hive Manager needs (see below), then stop
#   --no-deps          do not look for / install missing programs
#   --minimal-deps     install only what is REQUIRED to start (GTK 4, PyGObject, pycairo), not the optional extras
#   --version          print the version in this folder
#   -h, --help         this text
#
# A plain run first checks the programs Hive Manager needs and installs what is missing with your distribution's package manager
#  (apt, dnf, zypper, pacman, xbps, apk, eopkg, emerge, urpmi), asking for your password once (sudo / pkexec). Nothing is installed when
#  everything is there already. REQUIRED: Python 3.8+, PyGObject, pycairo, GTK 4 typelibs, xdg-utils. OPTIONAL (each unlocks a feature, a
#  missing one is skipped, never an error): Pillow (photo thumbnails), git, ffmpeg (video info), zstd, 7-Zip, polkit (administrator mode,
#  installing cloud tools), fuse3 + gvfs (cloud folders, network, drives). Works in a Live session too (it installs into the running
#  session only).
#
# Notes
#  - Files uploaded through a web page lose their "executable" bit: always start this script as  sh install.sh
#  - The copy is made in a temporary folder and swapped in at the end, so an interrupted update never leaves a half-installed program.
#  - The two D-Bus services (--show-in-folder, --file-chooser) start a small program WITHOUT GTK that answers at once and opens the real
#    window in another process.
#  - The icon is referenced by its absolute path (a fresh ~/.local/share/icons is not noticed by some desktops until the next log-in).
#  - mimeapps.list is read and edited only inside [Default Applications]; "previous default: none" is remembered too, so --uninstall
#    returns to the SYSTEM default instead of pinning today's one.
#  - --file-chooser writes a user portal configuration derived from the one that is in effect, keeps the desktop's own chooser as the
#    fallback if Hive Manager cannot answer, and --uninstall puts the old configuration back.
#  - The performance profile is written with Hive Manager's own settings code: a damaged settings file is kept aside, a file that
#    cannot be read is left alone (this script never overwrites your settings).
set -e

here="$(cd "$(dirname "$0")" && pwd)"

# ---------------------------------------------------------------------------------------------------- options (read first: --prefix decides the paths)
action=install; prefix=""; profile=""; in_place=""; purge=""; assume_yes=""
want_default=""; want_service=""; want_mime=""; want_portal=""; want_refresh=""; deps_mode=full; deps_only=""
[ -n "${HIVE_NO_DEPS:-}" ] && deps_mode=none      # same as --no-deps (set by the tests and by packagers)
need_value() { [ "$2" -ge 2 ] || { echo "$1 needs a value (try --help)" >&2; exit 2; }; }
while [ $# -gt 0 ]; do
    case "$1" in
        --doctor) action=doctor ;;
        --uninstall) action=uninstall ;;
        --purge) purge=yes ;;
        -y|--yes) assume_yes=yes ;;
        --prefix) need_value "$1" $#; prefix="$2"; shift ;;
        --prefix=*) prefix="${1#--prefix=}" ;;
        --profile) need_value "$1" $#; profile="$2"; shift ;;
        --profile=*) profile="${1#--profile=}" ;;
        --in-place) in_place=yes ;;
        --default) want_default=yes; want_mime=yes ;;
        --open-with) want_mime=yes ;;
        --file-chooser) want_portal=yes ;;
        --show-in-folder) want_service=yes ;;
        --refresh) want_refresh=yes ;;
        --deps) deps_only=yes ;;
        --no-deps) deps_mode=none ;;
        --minimal-deps) deps_mode=minimal ;;
        --version) sed -n "s/^__version__ = ['\"]\(.*\)['\"].*/Hive Manager \1/p" "$here/hivemanager/__init__.py" | head -n 1; exit 0 ;;
        -h|--help) awk 'NR == 1 { next } /^# SPDX/ { next } /^#/ { sub(/^# ?/, ""); print; next } { exit }' "$0"; exit 0 ;;
        *) echo "unknown option: $1  (try --help)" >&2; exit 2 ;;
    esac
    shift
done
case "$profile" in ""|auto|light|balanced|full) ;; *) echo "--profile must be light, balanced, full or auto" >&2; exit 2 ;; esac

# ---------------------------------------------------------------------------------------------------- where everything goes
data="${XDG_DATA_HOME:-$HOME/.local/share}"
config="${XDG_CONFIG_HOME:-$HOME/.config}"
state="${XDG_STATE_HOME:-$HOME/.local/state}/hive-manager"
if [ -n "$prefix" ]; then app_dir="$prefix/share/hive-manager"; bin_dir="$prefix/bin"; else app_dir="$data/hive-manager"; bin_dir="$HOME/.local/bin"; fi
launcher="$bin_dir/hive-manager"
bash_completion="$data/bash-completion/completions/hive-manager"
fish_completion="$config/fish/completions/hive-manager.fish"
apps="$data/applications"
icons="$data/icons/hicolor/scalable/apps"
services="$data/dbus-1/services"
id=com.github.iShowSomeone.HiveManager
icon="$icons/$id.svg"
desktop="$apps/$id.desktop"
service="$services/org.freedesktop.FileManager1.service"
prev="$state/previous-folder-handler"
mimeapps="$config/mimeapps.list"
portal_name=org.freedesktop.impl.portal.desktop.hive
portal_file="$data/xdg-desktop-portal/portals/hive.portal"
portal_service="$services/$portal_name.service"
portal_conf_dir="$config/xdg-desktop-portal"
portal_marker="# generated by Hive Manager (install.sh --file-chooser); removed by --uninstall"
env_file="$config/environment.d/90-hive-manager-portal.conf"
system_portal="${HIVE_SYSTEM_PORTAL_DIR:-/usr/share/xdg-desktop-portal/portals}/hive.portal"
app="$app_dir"; [ -n "$in_place" ] && app="$here"      # where the running program lives (every launcher and service points there)

if [ -z "$HOME" ] || [ ! -d "$HOME" ]; then echo "HOME is not set to a folder: nothing to install into." >&2; exit 1; fi
if [ ! -f "$here/hive-manager.py" ] || [ ! -d "$here/hivemanager" ]; then echo "Cannot find hive-manager.py and hivemanager/ next to this script: run it from the unpacked Hive Manager folder." >&2; exit 1; fi

# ---------------------------------------------------------------------------------------------------- helpers
# questions are asked only in a real terminal, and not with --yes or when a feature was named on the command line
# (HIVE_ASK=1 lets the tests answer through a pipe)
interactive=""
if [ -z "$assume_yes" ] && { [ -t 0 ] || [ -n "${HIVE_ASK:-}" ]; }; then interactive=yes; fi
ask() {      # ask "question" y|n  -> status 0 for yes; Enter or end of input takes the default
    if [ "$2" = y ]; then hint="[Y/n]"; else hint="[y/N]"; fi
    while :; do
        printf '%s %s ' "$1" "$hint"
        read -r answer || answer=""
        case "${answer:-$2}" in
            [Yy]|[Yy][Ee][Ss]) return 0 ;;
            [Nn]|[Nn][Oo]) return 1 ;;
            *) echo "  Please type y or n." ;;
        esac
    done
}

# ---------------------------------------------------------------------------------------------------- programs Hive Manager needs
os_id() { [ -r /etc/os-release ] && . /etc/os-release 2>/dev/null; printf '%s %s' "${ID:-}" "${ID_LIKE:-}"; }

# the package manager of this system (ostree systems are immutable: rpm-ostree is only mentioned, never run)
pkg_manager() {
    ids="$(os_id)"
    for want in apt-get dnf zypper pacman xbps-install apk eopkg emerge urpmi; do
        case "$want" in
            apt-get) pat="debian ubuntu mint pop pika raspbian neon devuan kali zorin elementary mx deepin" ;;
            dnf) pat="fedora rhel centos rocky almalinux nobara" ;;
            zypper) pat="suse opensuse sles" ;;
            pacman) pat="arch manjaro endeavouros cachyos garuda artix steamos" ;;
            xbps-install) pat="void" ;;
            apk) pat="alpine postmarketos" ;;
            eopkg) pat="solus" ;;
            emerge) pat="gentoo funtoo" ;;
            urpmi) pat="mageia" ;;
        esac
        for id in $ids; do
            for name in $pat; do
                if [ "$id" = "$name" ] && command -v "$want" >/dev/null 2>&1; then echo "$want"; return 0; fi
            done
        done
    done
    for want in apt-get dnf zypper pacman xbps-install apk eopkg emerge urpmi; do   # unknown distribution: use whatever is here
        if command -v "$want" >/dev/null 2>&1; then echo "$want"; return 0; fi
    done
    return 1
}

# package names: required (one command, must succeed) and optional (one at a time, failures are fine)
required_packages() {
    case "$1" in
        apt-get) echo "python3 python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-gdkpixbuf-2.0 gir1.2-pango-1.0 gir1.2-graphene-1.0 xdg-utils" ;;
        dnf) echo "python3 python3-gobject python3-cairo gtk4 gdk-pixbuf2 pango graphene xdg-utils" ;;
        zypper) echo "python3 python3-gobject python3-gobject-cairo python3-cairo typelib-1_0-Gtk-4_0 typelib-1_0-Gdk-4_0 typelib-1_0-GdkPixbuf-2_0 typelib-1_0-Pango-1_0 typelib-1_0-Graphene-1_0 xdg-utils" ;;
        pacman) echo "python python-gobject python-cairo gtk4 gdk-pixbuf2 pango graphene xdg-utils" ;;
        xbps-install) echo "python3 python3-gobject python3-cairo gtk4 gdk-pixbuf pango graphene xdg-utils" ;;
        apk) echo "python3 py3-gobject3 py3-cairo gtk4.0 gdk-pixbuf pango graphene xdg-utils" ;;
        eopkg) echo "python3 python3-gobject python3-cairo libgtk-4 xdg-utils" ;;
        emerge) echo "dev-lang/python dev-python/pygobject dev-python/pycairo gui-libs/gtk x11-misc/xdg-utils" ;;
        urpmi) echo "python3 python3-gobject3 python3-cairo gtk4 xdg-utils" ;;
    esac
}
optional_packages() {
    case "$1" in
        apt-get) echo "python3-pil git ffmpeg zstd 7zip p7zip-full polkitd pkexec policykit-1 fuse3 gvfs gvfs-backends gvfs-fuse shared-mime-info librsvg2-common" ;;
        dnf) echo "python3-pillow git ffmpeg-free zstd p7zip p7zip-plugins polkit fuse3 gvfs gvfs-fuse gvfs-smb shared-mime-info" ;;
        zypper) echo "python3-Pillow git ffmpeg zstd 7zip p7zip-full polkit fuse3 gvfs gvfs-fuse shared-mime-info" ;;
        pacman) echo "python-pillow git ffmpeg zstd p7zip polkit fuse3 gvfs gvfs-smb shared-mime-info" ;;
        xbps-install) echo "python3-Pillow git ffmpeg zstd p7zip polkit fuse3 gvfs shared-mime-info" ;;
        apk) echo "py3-pillow git ffmpeg zstd 7zip polkit fuse3 gvfs shared-mime-info" ;;
        eopkg) echo "python3-pillow git ffmpeg zstd p7zip polkit fuse3 gvfs" ;;
        emerge) echo "dev-python/pillow dev-vcs/git media-video/ffmpeg app-arch/zstd app-arch/p7zip sys-auth/polkit sys-fs/fuse:3 gnome-base/gvfs" ;;
        urpmi) echo "python3-pillow git ffmpeg zstd p7zip polkit fuse3 gvfs" ;;
    esac
}

# how to run something as root: root itself, sudo, pkexec; otherwise print the command (returns 1)
as_root() {
    if [ "$(id -u 2>/dev/null)" = "0" ]; then "$@"
    elif command -v sudo >/dev/null 2>&1; then sudo "$@"
    elif command -v pkexec >/dev/null 2>&1; then pkexec "$@"
    else return 127; fi
}

# 0 when this python can import everything required (and which optional pieces are missing is only reported)
python_has_gtk() {
    "$1" - <<'PY' >/dev/null 2>&1
import gi
gi.require_version('Gtk', '4.0'); gi.require_version('Gdk', '4.0'); gi.require_version('Pango', '1.0')
from gi.repository import Gtk, Gdk, Pango, GLib, Gio
import cairo
PY
}
missing_optional() {
    list=""
    "$1" -c 'import PIL' >/dev/null 2>&1 || list="$list Pillow(photo-thumbnails)"
    for tool in git ffprobe zstd; do command -v "$tool" >/dev/null 2>&1 || list="$list $tool"; done
    command -v 7z >/dev/null 2>&1 || command -v 7zz >/dev/null 2>&1 || command -v 7za >/dev/null 2>&1 || list="$list 7-zip"
    command -v pkexec >/dev/null 2>&1 || list="$list polkit(pkexec)"
    command -v fusermount3 >/dev/null 2>&1 || command -v fusermount >/dev/null 2>&1 || list="$list fuse3"
    command -v gio >/dev/null 2>&1 || list="$list gvfs"
    printf '%s' "$list"
}

install_deps() {
    mode="$1"                                           # full / minimal
    py=""
    for candidate in /usr/bin/python3 "$(command -v python3 2>/dev/null)"; do
        [ -n "$candidate" ] && [ -x "$candidate" ] && py="$candidate" && break
    done
    need_required=yes; need_optional=""
    if [ -n "$py" ] && python_has_gtk "$py"; then need_required=""; fi
    [ "$mode" = full ] && [ -n "$py" ] && need_optional="$(missing_optional "$py")"
    [ "$mode" = full ] && [ -z "$py" ] && need_optional=" everything"
    if [ -z "$need_required" ] && [ -z "$need_optional" ]; then
        echo "Programs: everything Hive Manager needs is already installed."
        return 0
    fi
    [ -n "$need_required" ] && echo "Programs: GTK 4 / PyGObject / pycairo for Python are missing (required)."
    [ -n "$need_optional" ] && echo "Programs: optional pieces missing:$need_optional"
    if [ -n "$need_optional" ] && [ -n "$interactive" ] && ! ask "Install the optional programs too?" y; then
        need_optional=""; mode=minimal
        [ -z "$need_required" ] && return 0
    fi
    if [ -e /run/ostree-booted ]; then
        echo "This is an image-based system (rpm-ostree): install the packages with  rpm-ostree install  or in a toolbox, then run this again."
        [ -n "$need_required" ] && return 1 || return 0
    fi
    manager="$(pkg_manager)" || { echo "No known package manager found: install these yourself: Python 3, PyGObject, pycairo, GTK 4 (typelibs), xdg-utils." >&2; [ -n "$need_required" ] && return 1 || return 0; }
    req="$(required_packages "$manager")"
    opt=""; [ "$mode" = full ] && opt="$(optional_packages "$manager")"
    case "$manager" in
        apt-get) refresh="apt-get update"; inst="apt-get install -y --no-install-recommends"; one="apt-get install -y --no-install-recommends" ;;
        dnf) refresh=""; inst="dnf install -y"; one="dnf install -y" ;;
        zypper) refresh=""; inst="zypper --non-interactive install --no-recommends"; one="$inst" ;;
        pacman) refresh=""; inst="pacman -S --needed --noconfirm"; one="$inst" ;;
        xbps-install) refresh=""; inst="xbps-install -Sy"; one="$inst" ;;
        apk) refresh=""; inst="apk add"; one="$inst" ;;
        eopkg) refresh=""; inst="eopkg install -y"; one="$inst" ;;
        emerge) refresh=""; inst="emerge --ask=n --noreplace"; one="$inst" ;;
        urpmi) refresh=""; inst="urpmi --auto"; one="$inst" ;;
    esac
    echo "Installing with $manager (asks for your password once)..."
    # ONE elevated shell does everything: one password prompt, optional packages one by one so a missing name cannot stop the rest
    script="export DEBIAN_FRONTEND=noninteractive LC_ALL=C; "
    [ -n "$refresh" ] && script="$script $refresh || echo 'package list refresh failed, trying anyway'; "
    if [ -n "$need_required" ]; then script="$script $inst $req || exit 10; "; fi
    for pkg in $opt; do script="$script $one $pkg >/dev/null 2>&1 && echo \"  installed $pkg\" || true; "; done
    if as_root /bin/sh -c "$script"; then
        echo "Programs installed."
    else
        status=$?
        if [ "$status" = 127 ]; then
            echo "No sudo / pkexec here. Run this as root:  $inst $req" >&2
        else
            echo "The package manager reported an error (exit $status). Required packages:  $inst $req" >&2
        fi
        [ -n "$need_required" ] && return 1
    fi
    return 0
}

current_handler() { command -v xdg-mime >/dev/null 2>&1 && xdg-mime query default inode/directory 2>/dev/null || true; }

# the folder opener the USER configured: first entry of inode/directory inside [Default Applications] (empty when none)
explicit_handler() {
    [ -f "$mimeapps" ] || return 0
    awk -F= '/^\[/ { sec = $0 } sec == "[Default Applications]" && $1 == "inode/directory" { split($2, a, ";"); print a[1]; exit }' "$mimeapps"
}
explicit_ours() { [ "$(explicit_handler)" = "$id.desktop" ]; }

remove_explicit() {
    [ -f "$mimeapps" ] || return 0
    tmp="$mimeapps.hive-tmp"
    awk '/^\[/ { sec = $0 } !(sec == "[Default Applications]" && index($0, "inode/directory=") == 1) { print }' "$mimeapps" > "$tmp"
    cat "$tmp" > "$mimeapps"; rm -f "$tmp"
}

# Menus that read ~/.local/share/applications only through a cache. LXQt (libmenu-cache) puts an inotify watch on that folder when the
# session starts; on a fresh system / Live session the folder does NOT exist yet, so a launcher written there later is never noticed until
# the next login (user report 2026-12-12: Debian Live + LXQt, the entry never appeared). Dropping the cache daemon makes the panel read it again.
refresh_menus() {
    touch "$apps" 2>/dev/null || true
    command -v xdg-desktop-menu >/dev/null 2>&1 && xdg-desktop-menu forceupdate >/dev/null 2>&1 || true
    case ":${XDG_CURRENT_DESKTOP:-}:${DESKTOP_SESSION:-}:" in
        *[Ll][Xx][Qq][Tt]*)
            command -v pkill >/dev/null 2>&1 && pkill -x menu-cached >/dev/null 2>&1 || true
            command -v menu-cache-ctl >/dev/null 2>&1 && menu-cache-ctl reload >/dev/null 2>&1 || true
            echo "  LXQt: menu cache refreshed. If Hive Manager is still missing from the menu, press Alt+F2 and type  Hive Manager , or log out and in once." ;;
    esac
}

refresh_caches() {
    refresh_menus
    command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$apps" >/dev/null 2>&1 || true
    [ -f "$data/icons/hicolor/index.theme" ] && command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$data/icons/hicolor" >/dev/null 2>&1 || true
}

# a service / portal file is ours when it starts Hive Manager (never delete somebody else's)
is_ours() { [ -f "$1" ] && grep -q "hive-manager.py" "$1"; }
version_of() { sed -n "s/^__version__ = ['\"]\\(.*\\)['\"].*/\\1/p" "$1/hivemanager/__init__.py" 2>/dev/null | head -n 1; }
service_is_ours() { is_ours "$service"; }
portal_service_is_ours() { is_ours "$portal_service"; }

# an interpreter that can really import GTK 4: /usr/bin/python3 first (system PyGObject), then whatever python3 the shell finds
pick_python() {
    for candidate in /usr/bin/python3 "$(command -v python3 2>/dev/null)"; do
        [ -n "$candidate" ] && [ -x "$candidate" ] || continue
        if "$candidate" -c "import gi; gi.require_version('Gtk', '4.0')" >/dev/null 2>&1; then printf '%s\n' "$candidate"; return 0; fi
    done
    return 1
}

restart_portal() {
    if command -v systemctl >/dev/null 2>&1 && systemctl --user restart xdg-desktop-portal.service >/dev/null 2>&1; then
        echo "Restarted the desktop portal service."
    else
        echo "Log out and in once so the desktop portal reads the new configuration."
    fi
}

# the desktop names the portal looks for (XDG_CURRENT_DESKTOP "ubuntu:GNOME" -> ubuntu gnome), lower case
desktop_names() { printf '%s' "${XDG_CURRENT_DESKTOP:-}" | tr 'A-Z:' 'a-z\n'; }

portal_dirs() {
    printf '%s\n' "$portal_conf_dir" /etc/xdg-desktop-portal
    printf '%s\n' "${XDG_DATA_DIRS:-/usr/local/share:/usr/share}" | tr ':' '\n' | while read -r d; do [ -n "$d" ] && printf '%s\n' "$d/xdg-desktop-portal"; done
}

# the portals.conf that is in effect for this desktop (same search order as xdg-desktop-portal): prints its path, or nothing
effective_portal_conf() {
    for name in $(desktop_names); do
        for dir in $(portal_dirs); do
            [ -f "$dir/$name-portals.conf" ] && { printf '%s\n' "$dir/$name-portals.conf"; return 0; }
        done
    done
    for dir in $(portal_dirs); do
        [ -f "$dir/portals.conf" ] && { printf '%s\n' "$dir/portals.conf"; return 0; }
    done
    return 0
}

# value of a key inside [preferred] of a portals.conf
portal_pref() { awk -F= -v k="$2" '/^\[/ { sec = $0 } sec == "[preferred]" && $1 == k { print $2; exit }' "$1"; }

# write $2 (the user portals.conf) from $1 (the conf in effect, may be empty) with FileChooser=hive;<fallback>
build_portal_conf() {
    src="$1"; out="$2"
    fallback=""
    if [ -n "$src" ]; then
        fallback="$(portal_pref "$src" org.freedesktop.impl.portal.FileChooser)"
        [ -n "$fallback" ] || fallback="$(portal_pref "$src" default)"
    fi
    case "$fallback" in ''|'*') fallback="gtk;gnome;kde;" ;; esac
    fallback="$(printf '%s' "$fallback" | sed 's/^hive;//')"
    line="org.freedesktop.impl.portal.FileChooser=hive;$fallback"
    {
        printf '%s\n' "$portal_marker"
        if [ -n "$src" ] && [ -f "$src" ]; then
            awk -v line="$line" '
                /^# generated by Hive Manager/ { next }
                /^\[/ { if (insec && !done) { print line; done = 1 } insec = ($0 == "[preferred]"); if (insec) haspref = 1; print; next }
                insec && index($0, "org.freedesktop.impl.portal.FileChooser=") == 1 { if (!done) { print line; done = 1 } next }
                { print }
                END { if (insec && !done) { print line; done = 1 } if (!haspref) { print ""; print "[preferred]"; print line } }
            ' "$src"
        else
            printf '[preferred]\ndefault=*\n%s\n' "$line"
        fi
    } > "$out"
}

doctor() {
    echo "Hive Manager installation check"
    if [ -f "$app_dir/hive-manager.py" ]; then echo "  ok      program files  $app_dir  (version $(version_of "$app_dir"))"
    else echo "  info    no installed copy at $app_dir (run: sh install.sh; or --in-place to run from this folder)"; fi
    if [ -f "$launcher" ]; then
        echo "  ok      launcher       $launcher"
        case ":$PATH:" in *":$bin_dir:"*) ;; *) echo "  info    $bin_dir is not in your PATH: add it to start \"hive-manager\" from a terminal" ;; esac
    else echo "  info    no terminal launcher at $launcher"; fi
    [ -f "$desktop" ] && echo "  ok      desktop file   $desktop" || echo "  info    no desktop file at $desktop (run: sh install.sh)"
    [ -f "$icon" ] && echo "  ok      icon file      $icon" || echo "  info    no icon file at $icon"
    if [ -f "$desktop" ]; then
        grep -q "^Icon=/" "$desktop" && echo "  ok      Icon= is an absolute path (no icon-theme cache involved)" || echo "  WARN    Icon= is a theme name: the dock needs a log-out/log-in to see a new icon directory"
        grep -q "^StartupWMClass=$id" "$desktop" && echo "  ok      StartupWMClass matches the application id" || echo "  WARN    StartupWMClass missing or different"
        grep "^Exec=" "$desktop" | sed 's/^/  info    /'
        command -v desktop-file-validate >/dev/null 2>&1 && { desktop-file-validate "$desktop" && echo "  ok      desktop-file-validate"; } || true
    fi
    if python="$(pick_python)"; then echo "  ok      $python can import GTK 4"; else echo "  WARN    no python3 can import GTK 4 (install python3-gi and gir1.2-gtk-4.0, see README)"; fi
    command -v xdg-mime >/dev/null 2>&1 || echo "  WARN    xdg-mime is missing (xdg-utils): --default cannot work"
    handler="$(current_handler)"
    echo "  info    default folder opener: ${handler:-unknown}"
    if [ -f "$desktop" ] && grep -q "^MimeType=" "$desktop"; then echo "  info    registered for folders (\"Open with\" lists it)"; else echo "  ok      not registered for folders: it cannot become the default by accident"; fi
    if explicit_ours; then echo "  note    Hive Manager is set as your default folder opener (undo: sh install.sh --uninstall)"
    elif [ "$handler" = "$id.desktop" ]; then echo "  WARN    Hive Manager is the effective default only because nothing else is configured; set your file manager with: xdg-mime default <file-manager>.desktop inode/directory"; fi
    if service_is_ours; then
        echo "  WARN    \"Show in folder\" service installed: other apps open Hive Manager instead of your file manager ($service)"
        echo "          remove it with: sh install.sh --uninstall"
        if grep -q -- "--file-manager-service" "$service"; then echo "  ok      the service answers without starting GTK (fast)"
        else echo "  WARN    old-style service: it starts the whole GTK program and can stall xdg-desktop-portal for ~25 s. Fix: sh install.sh --refresh"; fi
    elif [ -f "$service" ]; then
        echo "  info    another program installed $service (not ours, left alone)"
    else
        echo "  ok      no user-level FileManager1 service: \"Show in folder\" still goes to your normal file manager"
    fi
    if [ -f "$portal_file" ] && portal_service_is_ours; then
        conf="$(effective_portal_conf)"
        echo "  note    Hive Manager is installed as the file chooser portal backend"
        [ -n "$conf" ] && echo "          portal configuration in effect: $conf  (FileChooser=$(portal_pref "$conf" org.freedesktop.impl.portal.FileChooser))"
        echo "          undo: sh install.sh --uninstall"
        echo "  info    xdg-desktop-portal $(portal_version)"
        if needs_system_portal_file && [ ! -f "$system_portal" ]; then
            echo "  WARN    this version ignores ~/.local/share portal files: run  sh install.sh --refresh"; fi
        if [ "${GTK_USE_PORTAL:-}" = 1 ]; then echo "  ok      GTK_USE_PORTAL=1: GTK 3 apps (Boxes, GIMP 2 ...) use the portal"
        elif [ -f "$env_file" ]; then echo "  WARN    GTK_USE_PORTAL is not active in this session yet: log out and in once"
        else echo "  WARN    GTK 3 apps (Boxes, GIMP 2 ...) will not ask the portal: run  sh install.sh --refresh"; fi
        if grep -q -- "--portal-backend" "$portal_service" && { [ -f "$app_dir/hivemanager/services.py" ] || [ -f "$here/hivemanager/services.py" ]; }; then echo "  ok      the backend answers without starting GTK (fast)"
        else echo "  WARN    old-style backend: it can deadlock with xdg-desktop-portal at log-in. Fix: sh install.sh --refresh"; fi
        if command -v gdbus >/dev/null 2>&1 && command -v timeout >/dev/null 2>&1 && [ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ]; then
            began=$(date +%s)
            if timeout 8 gdbus call --session --dest "$portal_name" --object-path /org/freedesktop/portal/desktop --method org.freedesktop.DBus.Properties.Get org.freedesktop.impl.portal.FileChooser version >/dev/null 2>&1; then
                took=$(( $(date +%s) - began ))
                [ "$took" -le 1 ] && echo "  ok      the backend started and answered within about a second" || echo "  WARN    the backend needed $took s to answer: something blocks it (send this output)"
            else echo "  WARN    the backend did not answer within 8 s (run: HIVE_MANAGER_DEBUG=1 python3 hive-manager.py --portal-backend)"; fi
        fi
    else
        echo "  ok      the desktop's own file chooser is used for other apps' Open / Save dialogs"
    fi
    echo "  info    XDG_SESSION_TYPE=${XDG_SESSION_TYPE:-?}  XDG_CURRENT_DESKTOP=${XDG_CURRENT_DESKTOP:-?}"
    echo "  If the dock still shows a generic icon: close ALL Hive Manager windows, run  update-desktop-database $apps ,"
    echo "  then log out and in once (some desktops, GNOME Shell among them, read launchers only when the session starts)."
}

# turning one integration off (used by --uninstall and by answering "no" to a feature that is on)
remove_default() {
    # an explicit "default folder opener" that points at us
    if explicit_ours; then
        old=""; [ -f "$prev" ] && old="$(cat "$prev")"
        if [ -n "$old" ] && [ "$old" != "-" ] && [ "$old" != "$id.desktop" ]; then
            xdg-mime default "$old" inode/directory && echo "Default folder opener restored to $old."
        else
            remove_explicit && echo "Removed Hive Manager as the explicit default folder opener (your system default applies again)."
        fi
    fi
    rm -f "$prev"
}

remove_service() {
    if service_is_ours; then rm -f "$service" && echo "Removed the \"Show in folder\" service."; fi
}

remove_file_chooser() {
    changed_portal=""
    # the file chooser portal backend
    if portal_service_is_ours; then rm -f "$portal_service"; changed_portal=yes; fi
    if [ -f "$portal_file" ] && grep -q "$portal_name" "$portal_file"; then rm -f "$portal_file"; changed_portal=yes; fi
    for gen in "$portal_conf_dir"/*-portals.conf "$portal_conf_dir"/portals.conf; do
        [ -f "$gen" ] || continue
        if head -n 1 "$gen" | grep -q "^# generated by Hive Manager"; then
            base="$(basename "$gen")"
            if [ -f "$state/portals-backup-$base" ]; then cat "$state/portals-backup-$base" > "$gen"; echo "Restored your portal configuration $base."
            else rm -f "$gen"; echo "Removed the portal configuration Hive Manager had generated ($base)."; fi
            changed_portal=yes
        fi
    done
    rm -f "$state"/portals-backup-* 2>/dev/null || true
    remove_env_file
    remove_system_portal_file
    if [ -n "$changed_portal" ]; then stop_old_backend; echo "Removed the file chooser portal backend: the desktop's own chooser is back."; restart_portal; fi
}

uninstall() {
    remove_default
    remove_service
    remove_file_chooser
    rm -f "$desktop" "$icon"
    if [ -f "$app_dir/hive-manager.py" ] && [ -d "$app_dir/hivemanager" ]; then rm -rf "$app_dir" && echo "Removed the program files ($app_dir)."; fi
    if is_ours "$launcher"; then rm -f "$launcher" && echo "Removed the terminal launcher ($launcher)."; fi
    for file in "$bash_completion" "$fish_completion"; do
        [ -f "$file" ] && grep -q "hive-manager" "$file" && rm -f "$file"
    done
    refresh_caches
    rmdir "$state" 2>/dev/null || true
    if [ -n "$purge" ]; then purge_user_data; else echo "Uninstalled Hive Manager. Your settings (~/.config/hive-manager) were kept: add --purge to delete them too."; fi
}

# --purge: the user's own data (settings, custom presets, tag database, caches). Only on request, and only after a typed yes.
purge_user_data() {
    cfg="$config/hive-manager"; cache="${XDG_CACHE_HOME:-$HOME/.cache}/hive-manager"; st="${XDG_STATE_HOME:-$HOME/.local/state}/hive-manager"
    echo "This deletes your Hive Manager settings, presets, tags and caches:"
    echo "  $cfg"; echo "  $cache"; echo "  $st"
    if [ -z "$assume_yes" ]; then
        printf 'Type yes to delete them: '
        read -r answer || answer=""
        [ "$answer" = yes ] || { echo "Kept."; return 0; }
    fi
    rm -rf "$cfg" "$cache" "$st"
    echo "Deleted."
}

write_portal_files() {
    mkdir -p "$data/xdg-desktop-portal/portals" "$services"
    cat > "$portal_file" <<PORTAL
[portal]
DBusName=$portal_name
Interfaces=org.freedesktop.impl.portal.FileChooser;
UseIn=gnome;kde;xfce;lxqt;mate;cinnamon;budgie;pantheon;ubuntu;
PORTAL
    printf '[D-BUS Service]\nName=%s\nExec=%s --portal-backend\n' "$portal_name" "$exec_line" > "$portal_service"
}

write_fm_service() {
    mkdir -p "$services"
    printf '[D-BUS Service]\nName=org.freedesktop.FileManager1\nExec=%s --file-manager-service\n' "$exec_line" > "$service"
}

# ---- what makes OTHER APPS ask the portal at all
# GTK 4.18+ does by default. GTK 3 programs (Boxes, GIMP 2, ...) only do when GTK_USE_PORTAL=1 is in their environment, so without
# it they keep building GTK's own dialog inside their own process, whatever the portal configuration says.
old_gtk4() {
    py="$(pick_python)" || return 1
    "$py" -c "import gi,sys; gi.require_version('Gtk','4.0'); from gi.repository import Gtk; sys.exit(0 if (Gtk.get_major_version(), Gtk.get_minor_version()) < (4, 18) else 1)" >/dev/null 2>&1
}
write_env_file() {
    mkdir -p "$(dirname "$env_file")"
    { printf '%s\n' "$portal_marker"; echo "GTK_USE_PORTAL=1"
      if old_gtk4 && [ -z "${GDK_DEBUG:-}" ]; then echo "GDK_DEBUG=portals"; fi
    } > "$env_file"
    # the running session: programs started through D-Bus / systemd see it at once, programs started by the desktop after the next log-in
    if [ -z "${HIVE_NO_SESSION_ENV:-}" ]; then
        command -v systemctl >/dev/null 2>&1 && systemctl --user set-environment GTK_USE_PORTAL=1 >/dev/null 2>&1 || true
        [ -n "${DBUS_SESSION_BUS_ADDRESS:-}" ] && command -v dbus-update-activation-environment >/dev/null 2>&1 && \
            dbus-update-activation-environment --systemd GTK_USE_PORTAL=1 >/dev/null 2>&1 || true
    fi
}
remove_env_file() {
    [ -f "$env_file" ] && head -n 1 "$env_file" | grep -q "^# generated by Hive Manager" || return 0
    rm -f "$env_file"
    if [ -z "${HIVE_NO_SESSION_ENV:-}" ] && command -v systemctl >/dev/null 2>&1; then
        systemctl --user unset-environment GTK_USE_PORTAL >/dev/null 2>&1 || true
    fi
}

# xdg-desktop-portal before 1.20.1 reads .portal files ONLY from the system folder: a file in ~/.local/share is silently ignored
portal_version() {
    if [ -n "${HIVE_PORTAL_VERSION:-}" ]; then echo "$HIVE_PORTAL_VERSION"; return 0; fi
    for bin in /usr/libexec/xdg-desktop-portal /usr/lib/xdg-desktop-portal /usr/lib/*/xdg-desktop-portal; do
        [ -f "$bin" ] && [ -x "$bin" ] || continue
        "$bin" --version 2>/dev/null | awk '{ print $NF; exit }'
        return 0
    done
    return 0
}
needs_system_portal_file() {
    v="$(portal_version)"
    [ -n "$v" ] || return 1
    printf '%s' "$v" | awk -F. '{ exit !($1 < 1 || ($1 == 1 && ($2 < 20 || ($2 == 20 && $3 < 1)))) }'
}
install_system_portal_file() {
    needs_system_portal_file || return 0
    echo "  Your xdg-desktop-portal ($(portal_version)) only reads system-wide portal files: copying hive.portal there (asks for your password)."
    if mkdir -p "$(dirname "$system_portal")" 2>/dev/null && cp "$portal_file" "$system_portal" 2>/dev/null && chmod 644 "$system_portal" \
        || as_root /bin/sh -c 'mkdir -p "$(dirname "$2")" && cp "$1" "$2" && chmod 644 "$2"' sh "$portal_file" "$system_portal"; then
        echo "  copied to $system_portal"
    else
        echo "  WARNING: could not copy it. Until it is there other apps keep the desktop's chooser:  sudo cp '$portal_file' '$system_portal'" >&2
    fi
}
remove_system_portal_file() {
    [ -f "$system_portal" ] && grep -q "$portal_name" "$system_portal" || return 0
    rm -f "$system_portal" 2>/dev/null || as_root rm -f "$system_portal" || echo "  Please remove it yourself:  sudo rm '$system_portal'" >&2
}

# stop a still-running OLD (GTK-based) backend of ours so the next request starts the current one
stop_old_backend() { command -v pkill >/dev/null 2>&1 && pkill -u "$(id -u)" -f "hive-manager.py --portal-backend" >/dev/null 2>&1 || true; }

install_file_chooser() {
    mkdir -p "$portal_conf_dir" "$state"
    write_portal_files
    first="$(desktop_names | head -n 1)"
    if [ -n "$first" ]; then target="$portal_conf_dir/$first-portals.conf"; else target="$portal_conf_dir/portals.conf"; fi
    src="$(effective_portal_conf)"
    # keep the user's own file once, so --uninstall can put it back (our generated ones are recognised by their first line)
    if [ -f "$target" ] && ! head -n 1 "$target" | grep -q "^# generated by Hive Manager"; then
        [ -f "$state/portals-backup-$(basename "$target")" ] || cp "$target" "$state/portals-backup-$(basename "$target")"
        src="$target"
    fi
    build_portal_conf "$src" "$target.hive-tmp"
    mv "$target.hive-tmp" "$target"
    echo "Hive Manager is now the file chooser for other apps' Open / Upload / Save dialogs (the desktop's chooser stays as the fallback)."
    echo "  portal configuration: $target  ($(portal_pref "$target" org.freedesktop.impl.portal.FileChooser))"
    install_system_portal_file
    write_env_file
    echo "  $env_file: GTK 3 apps (Boxes, GIMP 2 ...) now ask the portal too."
    echo "  LOG OUT AND IN ONCE: apps started by the desktop only see this after a new log-in."
    restart_portal
}

# ---------------------------------------------------------------------------------------------------- the program itself
# Copy the program to app_dir: built in a temporary folder next to it and swapped in at the end (an interrupted run leaves the old
# installation intact).
install_program() {
    if [ -d "$app_dir" ] && [ "$(cd "$app_dir" && pwd)" = "$here" ]; then return 0; fi      # installing from the installed copy itself
    mkdir -p "$(dirname "$app_dir")"
    stage="$app_dir.new.$$"; old="$app_dir.old.$$"
    rm -rf "$stage"; mkdir -p "$stage"
    cp -r "$here/hivemanager" "$here/hive-manager.py" "$stage/"
    for extra in LICENSE README.md CHANGELOG.md; do [ -f "$here/$extra" ] && cp "$here/$extra" "$stage/"; done
    find "$stage" -name __pycache__ -prune -exec rm -rf {} + 2>/dev/null || true
    if [ ! -f "$stage/hive-manager.py" ] || [ ! -f "$stage/hivemanager/__init__.py" ]; then
        rm -rf "$stage"; echo "Copying the program files failed (disk full?). Nothing was changed." >&2; return 1
    fi
    [ -e "$app_dir" ] && mv "$app_dir" "$old"
    if mv "$stage" "$app_dir"; then rm -rf "$old"
    else rm -rf "$stage"; [ -e "$old" ] && mv "$old" "$app_dir"; echo "Could not put the new program files in place. The previous installation was restored." >&2; return 1; fi
}

# The "hive-manager" command (paths are quoted for the shell: \ " ` $ need a backslash inside double quotes).
write_launcher() {
    mkdir -p "$bin_dir"
    printf '#!/bin/sh\nexec "%s" "%s" "$@"\n' "$qp" "$q" > "$launcher.hive-tmp"
    chmod 755 "$launcher.hive-tmp"
    mv "$launcher.hive-tmp" "$launcher"
}

# Tab completion for the command (generated by the program itself, so it always matches the installed version). bash and fish pick
# their user folders up by themselves; zsh needs a folder in your fpath you choose: `hive-manager --completion zsh` prints it.
write_completions() {
    for pair in "bash:$bash_completion" "fish:$fish_completion"; do
        shell="${pair%%:*}"; file="${pair#*:}"
        mkdir -p "$(dirname "$file")"
        if "$python" "$app/hive-manager.py" --completion "$shell" > "$file.hive-tmp" 2>/dev/null && [ -s "$file.hive-tmp" ]; then mv "$file.hive-tmp" "$file"
        else rm -f "$file.hive-tmp"; fi
    done
}

# The performance profile (RAM and CPU cores), stored once. Written with Hive Manager's own settings code so a damaged settings file
# is kept aside and an unreadable one is never overwritten.
store_profile() {
    HIVE_PROFILE="$profile" "$python" - "$app" <<'PY'
import os, sys
sys.path.insert(0, sys.argv[1])
try:
    from hivemanager import config, resources
except Exception as exc:
    print('skipped (' + exc.__class__.__name__ + ')')
    raise SystemExit(0)
loaded = config.load()
saved = loaded['saved_options']
if 'resource_profile' in saved:
    print('kept ' + str(saved['resource_profile']))
    raise SystemExit(0)
profile = os.environ.get('HIVE_PROFILE') or resources.detect()
if profile not in ('auto', 'light', 'balanced', 'full'):
    profile = 'balanced'
options = dict(saved)
options['resource_profile'] = profile
done = config.save(options, loaded['preset'], loaded['custom_presets'], loaded['window'], loaded['last_folder'],
                   loaded['folder_prefs'], loaded['session'])
print(('chosen ' + profile) if done else 'left alone (the settings file could not be read, so it was not touched)')
PY
}

# ---------------------------------------------------------------------------------------------------- dispatch
case "$action" in
    doctor) doctor; exit 0 ;;
    uninstall) uninstall; exit 0 ;;
esac

if [ "$(id -u 2>/dev/null)" = "0" ]; then echo "Note: running as root installs into root's home, not your own. Run this as your normal user."; fi

# ---------------------------------------------------------------------------------------------------- programs Hive Manager needs
if [ "$deps_mode" != none ] || [ -n "$deps_only" ]; then
    [ "$deps_mode" = none ] && deps_mode=full
    install_deps "$deps_mode" || { echo "Required programs are missing: Hive Manager is still installed, but it will not start until they are." >&2; deps_failed=yes; }
    [ -n "$deps_only" ] && { [ -z "$deps_failed" ] && exit 0 || exit 1; }
fi

# ---------------------------------------------------------------------------------------------------- install
command -v python3 >/dev/null 2>&1 || { echo "python3 is required (install it with your package manager and run this again)." >&2; exit 1; }
python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 8) else 1)' || { echo "Python 3.8 or newer is required (found $(python3 -V 2>&1))." >&2; exit 1; }
if python="$(pick_python)"; then :; else
    python="$(command -v python3 || echo python3)"
    echo "Warning: no python3 here can import GTK 4 (install python3-gi and gir1.2-gtk-4.0). Everything is installed anyway."
fi

old_default="$(explicit_handler)"
if [ -z "$in_place" ]; then
    echo "Copying the program to $app_dir ..."
    install_program || exit 1
fi
# ---------------------------------------------------------------------------------------------------- optional features
if [ -n "$interactive" ] && [ -z "$want_default$want_mime$want_portal$want_service$want_refresh" ]; then
    echo
    echo "Optional features. Press Enter to keep the choice in capitals."
    on=n; explicit_ours && on=y
    if ask "Make Hive Manager your default file manager (it opens folders)?" "$on"; then want_default=yes; want_mime=yes
    elif [ "$on" = y ]; then remove_default; old_default="$(explicit_handler)"; fi
    if [ -z "$want_default" ]; then
        on=n; [ -f "$desktop" ] && grep -q '^MimeType=' "$desktop" && on=y
        if ask "Show Hive Manager under \"Open with\" for folders?" "$on"; then want_mime=yes; fi
    fi
    on=n; portal_service_is_ours && on=y
    if ask "Use Hive Manager as the Open / Save dialog of other apps (browsers, chat apps)?" "$on"; then
        if [ "$on" = y ]; then want_refresh=yes; else want_portal=yes; fi
    elif [ "$on" = y ]; then remove_file_chooser; fi
    on=n; service_is_ours && on=y
    if ask "Let other apps' \"Show in folder\" open Hive Manager instead of your current file manager?" "$on"; then
        if [ "$on" = y ]; then want_refresh=yes; else want_service=yes; fi
    elif [ "$on" = y ]; then remove_service; fi
    echo
fi

# the Exec value. Inside double quotes \ " ` $ need a backslash; the .desktop string layer then needs every backslash doubled and
# % written as %%. Values go through the environment so no sed/awk replacement can misread characters such as & | \ in a path.
q=$(printf '%s' "$app/hive-manager.py" | sed -e 's/[\\"`$]/\\&/g')
qp=$(printf '%s' "$python" | sed -e 's/[\\"`$]/\\&/g')
exec_line="\"$qp\" \"$q\""
desktop_exec=$(printf '%s' "$exec_line" | sed -e 's/\\/\\\\/g' -e 's/%/%%/g')

created=""
[ -d "$data/icons" ] || created="yes"
mkdir -p "$apps" "$icons" "$state"
write_launcher
write_completions
cp "$here/data/icons/hicolor/scalable/apps/$id.svg" "$icon"
EXEC_VALUE="$desktop_exec" ICON_VALUE="$icon" awk '
function repl(s, tok, val,   i) { while ((i = index(s, tok)) > 0) s = substr(s, 1, i - 1) val substr(s, i + length(tok)); return s }
{ print repl(repl($0, "@EXEC@", ENVIRON["EXEC_VALUE"]), "@ICON@", ENVIRON["ICON_VALUE"]) }
' "$here/data/hive-manager.desktop.in" | { if [ -n "$want_mime" ]; then cat; else grep -v '^MimeType='; fi; } > "$desktop.hive-tmp"
mv "$desktop.hive-tmp" "$desktop"
chmod 644 "$desktop"

profile_result="$(store_profile 2>/dev/null || echo 'skipped')"

if [ -n "$want_service" ]; then
    if [ -f "$service" ] && ! service_is_ours; then
        echo "Skipped: $service already exists and is not ours."
    else
        write_fm_service
        echo "Installed the \"Show in folder\" service: browsers / chat apps will now open Hive Manager. Undo: sh install.sh --uninstall"
    fi
fi
refresh_caches

if [ -n "$want_default" ]; then
    # remember what the user had configured (nothing = "-"), once, and never overwrite it with ourselves
    if [ "$old_default" != "$id.desktop" ]; then printf '%s\n' "${old_default:--}" > "$prev"; fi
    if command -v xdg-mime >/dev/null 2>&1; then
        xdg-mime default "$id.desktop" inode/directory && echo "Hive Manager is now your default folder opener (was: ${old_default:-not set explicitly}). Undo: sh install.sh --uninstall"
    else
        echo "xdg-mime is not installed (package xdg-utils): the default could not be changed."
    fi
fi

if [ -n "$want_portal" ]; then install_file_chooser; fi

if [ -n "$want_refresh" ]; then
    if service_is_ours; then write_fm_service; echo "Updated the \"Show in folder\" service to the current format."; fi
    if portal_service_is_ours && [ -z "$want_portal" ]; then
        write_portal_files; stop_old_backend
        install_system_portal_file
        write_env_file
        echo "Other GTK 3 apps now ask the portal too (GTK_USE_PORTAL=1, in $env_file): log out and in once."
        echo "Updated the file chooser backend to the current format."
        restart_portal
    fi
    if ! service_is_ours && ! portal_service_is_ours; then echo "Nothing to refresh: neither the \"Show in folder\" service nor the file chooser backend is installed."; fi
fi


echo
echo "Hive Manager $(version_of "$app") is installed."
echo "  program     $app"
echo "  menu entry  look for \"Hive Manager\" in your application menu"
echo "  command     $launcher   (tab completion for bash and fish installed; see: hive-manager --help)"
echo "  profile     ${profile_result:-skipped}   (change it later: Preferences > Performance > Resource profile)"
if [ -n "$want_default$want_service$want_mime$want_portal$want_refresh" ]; then
    echo "Only what you asked for was changed system-wide (see the lines above)."
else
    echo "Your default file manager was NOT changed (run sh install.sh again to turn on optional features)."
fi
case ":$PATH:" in *":$bin_dir:"*) ;; *) echo "Note: $bin_dir is not in your PATH: add it to start Hive Manager by typing  hive-manager  in a terminal." ;; esac
if [ -n "$created" ]; then echo "Note: $data/icons did not exist before. The launcher uses the icon's full path so the dock logo should work; if it does not, log out and in once."; fi
echo "Check the install any time:  sh install.sh --doctor      Remove it:  sh install.sh --uninstall"
