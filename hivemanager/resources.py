# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Resource management: how much memory / how many threads the app may use on THIS machine. Pure Python (reads /proc only).
#
# Evidence (performance logs from a Ryzen 7 5700G / 16 GB and an i3-8100 / 8 GB): browsing a 1,600-photo folder pushed the
# resident size from ~170-210 MB to 320-540 MB, of which ~100-130 MB stayed after leaving the folder. The big items were the
# per-tile composed thumbnails + their GPU texture copies (every tile that had EVER been on screen kept ~200 KB) and a 96 MB
# in-memory thumbnail cache, although re-reading a thumbnail from the freedesktop disk cache costs ~1 ms. So memory is now
# bounded by a PROFILE chosen from the machine (or by the user) and tiles that scrolled out of view give their pixels back.
#
#   profile   chosen automatically when            thumbnail cache   decode workers   tiles keeping pixels off-screen
#   light     <= 4 GB RAM or <= 2 CPUs               16 MB             1                0 (released as soon as idle)
#   balanced  <= 8 GB RAM or <= 4 CPUs               32 MB             2                60
#   full      anything bigger                        64 MB             3                150

import os

PROFILES = ('auto', 'light', 'balanced', 'full')

# sprite_mb: the honeycomb's tile-sprite cache (kind x hover step x selected x hue; ~100-200 KB each, it used to be unbounded and grew while
# browsing folders of many file types); gc_freeze: move start-up objects out of the cyclic collector's way.
PLANS = {
    'light': {'cache_mb': 16, 'workers': 1, 'keep_tiles': 0, 'list_textures': 120, 'trim_ms': 1200, 'sprite_mb': 10},
    'balanced': {'cache_mb': 32, 'workers': 2, 'keep_tiles': 60, 'list_textures': 240, 'trim_ms': 2000, 'sprite_mb': 24},
    'full': {'cache_mb': 64, 'workers': 3, 'keep_tiles': 150, 'list_textures': 400, 'trim_ms': 3000, 'sprite_mb': 48},
}
LOW_AVAILABLE_FRACTION = 0.12      # below this share of RAM still available the caches shrink
LOW_AVAILABLE_MB = 700


def read_meminfo():
    """{'total_mb', 'available_mb'} from /proc/meminfo; zeros where unavailable."""
    total = available = 0.0
    try:
        with open('/proc/meminfo') as handle:
            for line in handle:
                if line.startswith('MemTotal:'):
                    total = int(line.split()[1]) / 1024.0
                elif line.startswith('MemAvailable:'):
                    available = int(line.split()[1]) / 1024.0
                if total and available:
                    break
    except (OSError, ValueError, IndexError):
        pass
    return {'total_mb': total, 'available_mb': available}


def cpu_count():
    try:
        return len(os.sched_getaffinity(0))          # respects taskset / cgroup CPU limits better than os.cpu_count()
    except (AttributeError, OSError):
        return os.cpu_count() or 2


def auto_profile(total_mb, cpus):
    """The profile 'auto' stands for. Unknown memory (0) is treated as a mid-range machine."""
    if total_mb and total_mb <= 4400 or cpus <= 2:
        return 'light'
    if total_mb and total_mb <= 8800 or cpus <= 4:
        return 'balanced'
    return 'full'


def resolve(profile, total_mb=None, cpus=None):
    """'auto' / 'light' / 'balanced' / 'full' -> one of the three concrete profiles."""
    if profile in PLANS:
        return profile
    if total_mb is None:
        total_mb = read_meminfo()['total_mb']
    return auto_profile(total_mb, cpus if cpus is not None else cpu_count())


_cache = {}


def plan(options=None, fresh=False):
    """The concrete limits for the current options: dict with profile, cache_mb, workers, keep_tiles, list_textures, trim_ms."""
    profile = (options or {}).get('resource_profile', 'auto')
    key = profile
    if not fresh and key in _cache:
        return dict(_cache[key])
    chosen = resolve(profile)
    result = dict(PLANS[chosen], profile=chosen)
    _cache[key] = result
    return dict(result)


def under_pressure(info=None):
    """True when the machine is short of memory right now (the caches then shrink to a quarter)."""
    info = info or read_meminfo()
    total, available = info['total_mb'], info['available_mb']
    if not total:
        return False
    return available < LOW_AVAILABLE_MB or available < total * LOW_AVAILABLE_FRACTION


def cache_budget_bytes(options=None, info=None):
    """Byte budget of the in-memory thumbnail cache now: the profile's size, a quarter of it under memory pressure."""
    megabytes = plan(options)['cache_mb']
    if under_pressure(info):
        megabytes = max(4, megabytes // 4)
    return int(megabytes * 1024 * 1024)


def describe(options=None):
    """One line for the performance log header / Preferences."""
    info = read_meminfo()
    current = plan(options)
    return (f"profile={current['profile']} (setting={(options or {}).get('resource_profile', 'auto')}) ram={info['total_mb']:.0f}MB "
            f"cpus={cpu_count()} cache={current['cache_mb']}MB workers={current['workers']} keep_tiles={current['keep_tiles']}")


THUMB_RAM_LIMITS = {'profile': 0, 'small': 6, 'minimal': 2}      # MB; 0 = whatever the profile says


def thumb_ram_limit(choice):
    """Byte limit the user's `thumb_ram` choice puts on the in-memory thumbnail cache (0 = no extra limit)."""
    return int(THUMB_RAM_LIMITS.get(choice, 0) * 1024 * 1024)


def detect(total_mb=None, cpus=None):
    """The concrete profile suited to THIS machine ('light' / 'balanced' / 'full'); used once, at install or first start."""
    return resolve('auto', total_mb, cpus)


def first_run_profile(saved_options, total_mb=None, cpus=None):
    """What the first start should store: the detected profile when the saved settings have no `resource_profile` yet, else None.
    Called with the options exactly as they are in the settings FILE (not the defaults-filled ones), so an installer's choice or the
    user's own choice (even 'auto') is never overwritten and nothing changes from one launch to the next."""
    if isinstance(saved_options, dict) and 'resource_profile' in saved_options:
        return None
    return detect(total_mb, cpus)


if __name__ == '__main__':          # python3 -m hivemanager.resources  -> the profile for this machine (used by install.sh)
    print(detect())
