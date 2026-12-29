# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# File-type classification (folder, image, text, audio, video, archive, generic file) and the tile colour of each kind.
# Pure Python: classifies from the MIME type GIO reports, with a file-extension fallback for systems whose shared-mime-info
# database is incomplete.

import mimetypes
import os

KINDS = ('folder', 'image', 'text', 'audio', 'video', 'archive', 'file')

KIND_LABELS = {
    'folder': 'Folder', 'image': 'Image', 'text': 'Text / document', 'audio': 'Audio',
    'video': 'Video', 'archive': 'Archive', 'file': 'File',
    'home': 'Home folder', 'place': 'Place', 'bookmark': 'Bookmark', 'drive': 'Drive', 'trash': 'Trash', 'network': 'Network location',
}
PLACE_KINDS = ('home', 'place', 'bookmark', 'drive', 'trash', 'network')
# FileEntry.special values that are virtual items (not real files): they cannot be copied, renamed, dragged, trashed ...
PLACE_SPECIALS = ('place', 'bookmark', 'drive', 'netbookmark', 'connect', 'admin')

# Fixed hues (0..1 RGB) for every kind but folders, which use the theme accent so they always read as "the hive's own".
KIND_COLORS = {
    'image': (0.91, 0.47, 0.66),
    'text': (0.45, 0.66, 0.98),
    'audio': (0.70, 0.55, 0.95),
    'video': (0.96, 0.45, 0.40),
    'archive': (0.36, 0.78, 0.62),
    'file': (0.62, 0.66, 0.74),
    'drive': (0.42, 0.74, 0.92),
    'trash': (0.86, 0.50, 0.50),
    'network': (0.56, 0.62, 0.96),
}

_ARCHIVE_MIMES = {
    'application/zip', 'application/x-zip-compressed', 'application/gzip', 'application/x-gzip', 'application/x-tar',
    'application/x-compressed-tar', 'application/x-bzip', 'application/x-bzip2', 'application/x-bzip-compressed-tar',
    'application/x-bzip2-compressed-tar', 'application/x-xz', 'application/x-xz-compressed-tar', 'application/x-lzma',
    'application/x-lzma-compressed-tar', 'application/zstd', 'application/x-zstd', 'application/x-zstd-compressed-tar',
    'application/x-7z-compressed', 'application/x-rar', 'application/vnd.rar', 'application/x-rar-compressed',
    'application/x-cpio', 'application/x-lz4', 'application/x-lzip', 'application/x-lzop', 'application/x-compress',
    'application/java-archive', 'application/x-java-archive', 'application/x-deb', 'application/vnd.debian.binary-package',
    'application/x-rpm', 'application/x-archive', 'application/x-cd-image', 'application/x-iso9660-image',
    'application/vnd.android.package-archive', 'application/x-apple-diskimage', 'application/x-stuffit',
    'application/x-ms-dos-executable-archive', 'application/x-lrzip', 'application/x-tarz', 'application/x-cabinet',
    'application/vnd.ms-cab-compressed', 'application/x-source-rpm', 'application/x-xar', 'application/x-zstd-compressed-tar',
}

_TEXT_MIMES = {
    'application/pdf', 'application/x-pdf', 'application/postscript', 'application/rtf', 'application/json', 'application/xml',
    'application/x-yaml', 'application/yaml', 'application/toml', 'application/x-shellscript', 'application/javascript',
    'application/x-javascript', 'application/x-php', 'application/x-perl', 'application/x-ruby', 'application/x-python',
    'application/x-python-code', 'application/sql', 'application/x-sql', 'application/x-desktop', 'application/x-subrip',
    'application/msword', 'application/vnd.ms-excel', 'application/vnd.ms-powerpoint', 'application/epub+zip',
    'application/x-tex', 'application/x-latex', 'application/x-troff-man', 'application/ld+json', 'application/x-ipynb+json',
    'application/vnd.oasis.opendocument.text', 'application/vnd.oasis.opendocument.spreadsheet',
    'application/vnd.oasis.opendocument.presentation', 'application/x-markdown', 'application/x-csh', 'application/x-awk',
    'application/x-fictionbook+xml', 'application/x-mobipocket-ebook', 'application/vnd.amazon.ebook',
}

_IMAGE_EXT = {'png', 'jpg', 'jpeg', 'jpe', 'gif', 'webp', 'bmp', 'svg', 'svgz', 'tif', 'tiff', 'ico', 'heic', 'heif', 'avif',
              'jxl', 'xcf', 'psd', 'raw', 'cr2', 'nef', 'arw', 'dng', 'kra', 'ora'}
_TEXT_EXT = {'txt', 'md', 'markdown', 'rst', 'log', 'csv', 'tsv', 'json', 'xml', 'yaml', 'yml', 'toml', 'ini', 'cfg', 'conf',
             'py', 'js', 'mjs', 'ts', 'jsx', 'tsx', 'c', 'h', 'cpp', 'hpp', 'cc', 'rs', 'go', 'java', 'kt', 'rb', 'php', 'sh',
             'bash', 'zsh', 'fish', 'css', 'scss', 'html', 'htm', 'sql', 'lua', 'pl', 'tex', 'bib', 'desktop', 'service',
             'pdf', 'doc', 'docx', 'odt', 'rtf', 'xls', 'xlsx', 'ods', 'ppt', 'pptx', 'odp', 'epub', 'nix', 'diff', 'patch'}
_AUDIO_EXT = {'mp3', 'flac', 'ogg', 'oga', 'opus', 'wav', 'm4a', 'aac', 'wma', 'aiff', 'aif', 'mid', 'midi', 'ape', 'mka', 'wv'}
_VIDEO_EXT = {'mp4', 'mkv', 'webm', 'avi', 'mov', 'wmv', 'flv', 'm4v', 'mpg', 'mpeg', 'ogv', '3gp', 'ts', 'm2ts', 'vob'}
_ARCHIVE_EXT = {'zip', 'tar', 'gz', 'tgz', 'bz2', 'tbz', 'tbz2', 'xz', 'txz', 'zst', 'lz', 'lz4', '7z', 'rar', 'cpio', 'deb',
                'rpm', 'iso', 'jar', 'war', 'apk', 'cab', 'dmg', 'z', 'lzma', 'whl', 'egg', 'appimage', 'flatpak', 'snap'}


_DOCUMENT_EXT = ('.txt', '.md', '.csv', '.log', '.pdf', '.epub', '.doc', '.docx', '.odt', '.rtf', '.xls', '.xlsx', '.ods', '.ppt', '.pptx', '.odp')


def can_be_program(name, content_type):
    """Would "Make Executable" mean anything? Not for pictures, music, videos, archives and office documents / PDFs."""
    if name.lower().endswith(_DOCUMENT_EXT):
        return False
    return classify(content_type, name, False) not in ('image', 'audio', 'video', 'archive')


def classify(content_type, name, is_dir):
    """The kind of an entry: one of KINDS."""
    if is_dir:
        return 'folder'
    mime = (content_type or '').lower()
    if mime.startswith('image/'):
        return 'image'
    if mime.startswith('audio/'):
        return 'audio'
    if mime.startswith('video/'):
        return 'video'
    if mime in _ARCHIVE_MIMES:
        return 'archive'
    if mime.startswith('text/') or mime in _TEXT_MIMES:
        return 'text'
    ext = os.path.splitext(name)[1].lstrip('.').lower()
    if ext:
        # .ts is both TypeScript and MPEG transport stream; trust the MIME type when it was specific
        if ext == 'ts' and mime:
            return 'video' if mime.startswith('video/') else 'text'
        for kind, group in (('image', _IMAGE_EXT), ('audio', _AUDIO_EXT), ('archive', _ARCHIVE_EXT),
                            ('video', _VIDEO_EXT), ('text', _TEXT_EXT)):
            if ext in group:
                return kind
    return 'file'


# ---- finer glyphs: the honeycomb draws these; colours, filters and sorting keep using the 7 base kinds
_GLYPH_EXT = {
    'pdf': 'pdf', 'ps': 'pdf', 'doc': 'doc', 'docx': 'doc', 'odt': 'doc', 'rtf': 'doc',
    'xls': 'sheet', 'xlsx': 'sheet', 'ods': 'sheet', 'csv': 'sheet', 'tsv': 'sheet',
    'ppt': 'slides', 'pptx': 'slides', 'odp': 'slides', 'epub': 'ebook', 'mobi': 'ebook', 'azw3': 'ebook', 'fb2': 'ebook',
    'py': 'code', 'js': 'code', 'mjs': 'code', 'ts': 'code', 'jsx': 'code', 'tsx': 'code', 'c': 'code', 'h': 'code', 'cpp': 'code',
    'hpp': 'code', 'cc': 'code', 'rs': 'code', 'go': 'code', 'java': 'code', 'kt': 'code', 'rb': 'code', 'php': 'code', 'lua': 'code',
    'pl': 'code', 'css': 'code', 'scss': 'code', 'html': 'web', 'htm': 'web', 'xml': 'code', 'tex': 'code', 'nix': 'code',
    'diff': 'code', 'patch': 'code',
    'md': 'markdown', 'markdown': 'markdown', 'log': 'log', 'pem': 'key', 'key': 'key', 'crt': 'key', 'cer': 'key', 'gpg': 'key',
    'asc': 'key', 'pgp': 'key', 'p12': 'key', 'pfx': 'key', 'kdbx': 'key', 'pub': 'key', 'ics': 'calendar', 'vcf': 'contact',
    'svg': 'vector', 'svgz': 'vector', 'ai': 'vector', 'eps': 'vector', 'stl': 'model3d', 'obj': 'model3d', 'fbx': 'model3d',
    'blend': 'model3d', 'glb': 'model3d', 'gltf': 'model3d', '3ds': 'model3d', 'torrent': 'torrent', 'srt': 'subtitle',
    'vtt': 'subtitle', 'ass': 'subtitle', 'url': 'web', 'webloc': 'web',
    'ipynb': 'notebook', 'psd': 'design', 'xcf': 'design', 'kra': 'design', 'fig': 'design', 'sketch': 'design', 'afdesign': 'design',
    'm3u': 'playlist', 'm3u8': 'playlist', 'pls': 'playlist', 'xspf': 'playlist', 'bak': 'backup', 'old': 'backup', 'orig': 'backup',
    'tmp': 'backup', 'swp': 'backup', 'so': 'library', 'dll': 'library', 'a': 'library', 'o': 'library', 'dylib': 'library',
    'dwg': 'cad', 'dxf': 'cad', 'step': 'cad', 'stp': 'cad', 'cr2': 'raw', 'nef': 'raw', 'dng': 'raw', 'arw': 'raw', 'orf': 'raw',
    'rw2': 'raw', 'age': 'encrypted', 'enc': 'encrypted', 'crypt': 'encrypted', 'gif': 'animation', 'apng': 'animation',
    'json': 'config', 'yaml': 'config', 'yml': 'config', 'toml': 'config', 'ini': 'config', 'cfg': 'config', 'conf': 'config',
    'desktop': 'launcher', 'service': 'config',
    'sql': 'db', 'db': 'db', 'sqlite': 'db', 'sqlite3': 'db',
    'ttf': 'font', 'otf': 'font', 'woff': 'font', 'woff2': 'font',
    'deb': 'package', 'rpm': 'package', 'apk': 'package', 'appimage': 'package', 'flatpak': 'package', 'snap': 'package',
    'whl': 'package', 'jar': 'package',
    'iso': 'disk', 'img': 'disk', 'dmg': 'disk',
    'sh': 'exec', 'bash': 'exec', 'zsh': 'exec', 'fish': 'exec', 'run': 'exec', 'bin': 'exec', 'exe': 'exec', 'msi': 'exec',
}
_GLYPH_MIME = {'application/pdf': 'pdf', 'application/x-pdf': 'pdf', 'application/x-executable': 'exec',
               'application/x-sharedlib': 'exec', 'application/x-shellscript': 'exec', 'application/epub+zip': 'ebook',
               'application/x-sqlite3': 'db', 'application/vnd.sqlite3': 'db'}
_GLYPH_FOLDER = {'documents': 'folder-docs', 'docs': 'folder-docs', 'music': 'folder-music', 'pictures': 'folder-pics',
                 'photos': 'folder-pics', 'videos': 'folder-video', 'movies': 'folder-video', 'downloads': 'folder-dl',
                 'desktop': 'folder-desktop', '.git': 'folder-git', 'templates': 'folder-docs', 'src': 'folder-code',
                 'projects': 'folder-code', 'code': 'folder-code', 'dev': 'folder-code', 'public': 'folder-share', '.config': 'folder-config',
                 'config': 'folder-config', '.ssh': 'folder-lock', '.gnupg': 'folder-lock', 'dropbox': 'folder-cloud',
                 'nextcloud': 'folder-cloud', 'onedrive': 'folder-cloud', 'google drive': 'folder-cloud'}
_GLYPH_NAME = {'dockerfile': 'container', 'containerfile': 'container', 'docker-compose.yml': 'container', 'docker-compose.yaml': 'container',
               'compose.yaml': 'container', 'compose.yml': 'container', 'makefile': 'code', 'cmakelists.txt': 'code',
               'readme': 'doc', 'license': 'doc', 'copying': 'doc', 'changelog': 'doc', 'authors': 'doc',
               '.gitignore': 'config', '.gitattributes': 'config', '.editorconfig': 'config', '.env': 'key', '.bashrc': 'config',
               '.profile': 'config', '.zshrc': 'config'}
BASE_KIND = {
    'notebook': 'text', 'design': 'image', 'playlist': 'text', 'backup': 'file', 'library': 'file', 'launcher': 'file', 'cad': 'file',
    'raw': 'image', 'encrypted': 'file', 'animation': 'image', 'container': 'file',
    'pdf': 'text', 'doc': 'text', 'sheet': 'text', 'slides': 'text', 'ebook': 'text', 'code': 'text', 'config': 'text',
    'db': 'file', 'font': 'file', 'package': 'archive', 'disk': 'archive', 'exec': 'file',
    'folder-docs': 'folder', 'folder-music': 'folder', 'folder-pics': 'folder', 'folder-video': 'folder',
    'folder-dl': 'folder', 'folder-desktop': 'folder', 'folder-git': 'folder', 'folder-code': 'folder', 'folder-share': 'folder',
    'folder-config': 'folder', 'folder-lock': 'folder', 'folder-cloud': 'folder',
    'markdown': 'text', 'log': 'text', 'calendar': 'text', 'contact': 'text', 'subtitle': 'text', 'web': 'text', 'key': 'file',
    'model3d': 'file', 'torrent': 'file', 'vector': 'image',
}

# Glyphs with their own mapping. Labelled badges come from icons.LABELLED (kept here as data so this module stays Cairo-free).
_LABELLED_BASE = {
    'py': 'text', 'js': 'text', 'ts': 'text', 'c': 'text', 'cpp': 'text', 'rs': 'text', 'go': 'text', 'java': 'text', 'rb': 'text',
    'php': 'text', 'css': 'text', 'json': 'text', 'yaml': 'text', 'xml': 'text', 'kt': 'text', 'cs': 'text', 'swift': 'text',
    'lua': 'text', 'sql': 'text', 'tex': 'text', 'csv': 'text', 'txt': 'text', 'toml': 'text', 'ini': 'text',
    'zip': 'archive', 'tar': 'archive', 'gz': 'archive', '7z': 'archive', 'rar': 'archive', 'xz': 'archive',
    'deb': 'archive', 'rpm': 'archive', 'apk': 'archive', 'exe': 'file', 'jar': 'archive',
    'mp3': 'audio', 'flac': 'audio', 'wav': 'audio', 'ogg': 'audio', 'mp4': 'video', 'mkv': 'video', 'webm': 'video',
    'png': 'image', 'jpg': 'image', 'webp': 'image', 'ico': 'image',
}
BASE_KIND.update(_LABELLED_BASE)
BASE_KIND.update({'terminal': 'file', 'diff': 'text', 'make': 'file', 'vmdisk': 'archive', 'vault': 'file', 'geo': 'text',
                  'email': 'text', 'dataset': 'file', 'neural': 'file', 'rom': 'file',
                  'folder-games': 'folder', 'folder-books': 'folder', 'folder-backup': 'folder', 'folder-mail': 'folder',
                  'folder-apps': 'folder'})


def _ext_group(glyph, *exts):
    for ext in exts:
        _GLYPH_EXT[ext] = glyph


for _glyph, _exts in {
    'py': ('py', 'pyw', 'pyi'), 'js': ('js', 'mjs', 'cjs', 'jsx'), 'ts': ('ts', 'tsx'), 'c': ('c', 'h'),
    'cpp': ('cpp', 'cc', 'cxx', 'hpp', 'hh'), 'rs': ('rs',), 'go': ('go',), 'java': ('java',), 'rb': ('rb',), 'php': ('php',),
    'css': ('css', 'scss', 'sass', 'less'), 'json': ('json', 'jsonc', 'json5'), 'yaml': ('yaml', 'yml'), 'xml': ('xml', 'xsl', 'xsd'),
    'kt': ('kt', 'kts'), 'cs': ('cs',), 'swift': ('swift',), 'lua': ('lua',), 'sql': ('sql',), 'tex': ('tex', 'bib', 'sty'),
    'csv': ('csv', 'tsv'), 'txt': ('txt', 'text'), 'toml': ('toml',), 'ini': ('ini',),
    'zip': ('zip', 'zipx'), 'tar': ('tar',), 'gz': ('gz', 'tgz', 'bz2', 'tbz', 'tbz2', 'zst', 'lz', 'lz4'), '7z': ('7z',),
    'rar': ('rar',), 'xz': ('xz', 'txz', 'lzma'),
    'deb': ('deb',), 'rpm': ('rpm',), 'apk': ('apk',), 'exe': ('exe', 'msi'), 'jar': ('jar', 'war'),
    'mp3': ('mp3',), 'flac': ('flac',), 'wav': ('wav', 'aiff', 'aif'), 'ogg': ('ogg', 'oga', 'opus'),
    'mp4': ('mp4', 'm4v', 'mov'), 'mkv': ('mkv',), 'webm': ('webm',),
    'png': ('png', 'apng'), 'jpg': ('jpg', 'jpeg', 'jpe'), 'webp': ('webp',), 'ico': ('ico', 'icns'),
    'terminal': ('sh', 'bash', 'zsh', 'fish', 'bat', 'cmd', 'ps1'), 'diff': ('diff', 'patch'), 'make': ('mk', 'cmake', 'ninja'),
    'vmdisk': ('vmdk', 'qcow2', 'vdi', 'vhd', 'vhdx', 'ova'), 'vault': ('kdbx', 'kdb'), 'geo': ('gpx', 'kml', 'kmz', 'geojson'),
    'email': ('eml', 'msg', 'mbox'), 'dataset': ('parquet', 'npy', 'npz', 'h5', 'hdf5', 'feather', 'arrow'),
    'neural': ('onnx', 'pt', 'pth', 'safetensors', 'gguf', 'ckpt', 'tflite'),
    'rom': ('nes', 'sfc', 'smc', 'gba', 'gb', 'gbc', 'nds', 'n64', 'z64', 'rom'),
}.items():
    _ext_group(_glyph, *_exts)
# .gif keeps the 'animation' glyph; .ts stays ambiguous (video MIME handled in _glyph_of)
_GLYPH_FOLDER.update({'games': 'folder-games', 'steam': 'folder-games', 'books': 'folder-books', 'ebooks': 'folder-books',
                      'backup': 'folder-backup', 'backups': 'folder-backup', 'mail': 'folder-mail', 'applications': 'folder-apps',
                      'apps': 'folder-apps', 'bin': 'folder-apps'})
_GLYPH_NAME.update({'makefile': 'make', 'cmakelists.txt': 'make', 'gnumakefile': 'make'})

# Tile colours that identify a language / format at a glance (0..1 RGB); anything not listed uses its base kind's colour.
GLYPH_COLORS = {
    'py': (0.35, 0.60, 0.88), 'js': (0.96, 0.84, 0.30), 'ts': (0.30, 0.56, 0.86), 'c': (0.45, 0.60, 0.90), 'cpp': (0.34, 0.48, 0.84),
    'rs': (0.93, 0.52, 0.30), 'go': (0.30, 0.78, 0.85), 'java': (0.90, 0.45, 0.30), 'rb': (0.88, 0.30, 0.35), 'php': (0.55, 0.58, 0.85),
    'css': (0.35, 0.55, 0.95), 'json': (0.80, 0.78, 0.40), 'yaml': (0.85, 0.45, 0.55), 'xml': (0.95, 0.65, 0.30),
    'kt': (0.65, 0.50, 0.95), 'cs': (0.55, 0.45, 0.85), 'swift': (0.97, 0.50, 0.30), 'lua': (0.35, 0.45, 0.85),
    'sql': (0.45, 0.70, 0.85), 'tex': (0.45, 0.75, 0.55), 'terminal': (0.45, 0.82, 0.50), 'neural': (0.95, 0.60, 0.80),
    'geo': (0.40, 0.80, 0.60), 'email': (0.55, 0.75, 0.95), 'rom': (0.85, 0.45, 0.45), 'vault': (0.90, 0.75, 0.35),
    'dataset': (0.45, 0.75, 0.90), 'exe': (0.55, 0.68, 0.88), 'jar': (0.90, 0.55, 0.35), 'deb': (0.85, 0.40, 0.50),
    'rpm': (0.85, 0.45, 0.40), 'apk': (0.50, 0.80, 0.50),
}
FOLDER_GLYPHS = tuple(g for g in BASE_KIND if g.startswith('folder-'))


def glyph_of(entry):
    """The icon key the honeycomb draws for an entry (a base kind or a finer glyph; '+link' marks a symbolic link)."""
    glyph = _glyph_of(entry)
    return glyph + '+link' if entry.symlink and not entry.special else glyph


def _glyph_of(entry):
    if entry.special:
        if entry.special in ('place', 'bookmark') and entry.name.lower() in _GLYPH_FOLDER and entry.kind in ('place', 'bookmark'):
            return _GLYPH_FOLDER[entry.name.lower()]
        return entry.kind
    if entry.is_dir:
        return _GLYPH_FOLDER.get(entry.name.lower(), 'folder')
    mime = (entry.content_type or '').lower()
    if mime in _GLYPH_MIME:
        return _GLYPH_MIME[mime]
    by_name = _GLYPH_NAME.get(entry.name.lower())
    if by_name:
        return by_name
    ext = os.path.splitext(entry.name)[1].lstrip('.').lower()
    if ext == 'ts' and mime.startswith('video/'):
        return entry.kind
    if not ext and mime:                                    # a cloud file called "Physics [EV]": go by its type
        ext = (mimetypes.guess_extension(mime) or '').lstrip('.')
    return _GLYPH_EXT.get(ext, entry.kind)


def kind_color(kind, accent):
    """Tile colour of a kind (0..1 RGB); folders take the theme accent."""
    kind = kind.partition('+')[0]
    if kind in GLYPH_COLORS:
        return GLYPH_COLORS[kind]
    kind = BASE_KIND.get(kind, kind)
    if kind in ('folder', 'home', 'place', 'bookmark'):
        return tuple(accent)
    return KIND_COLORS.get(kind, KIND_COLORS['file'])
