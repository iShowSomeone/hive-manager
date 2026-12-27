# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The live options for code that has no window at hand (formatters, menu builders). The Window points `options` at the
# same dict the settings use, and that dict is only ever updated in place, so this always reflects Preferences.

options = {}


def get(key, default=None):
    return options.get(key, default)
