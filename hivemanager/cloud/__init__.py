# SPDX-FileCopyrightText: 2026 iShowSomeone
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Cloud accounts (Google Drive, MEGA) as ordinary folders. Hive Manager does not talk to any cloud API itself: it drives `rclone`
# (primary engine, both providers) or MEGAcmd (fallback for MEGA) and shows the mounted folder in the Places sidebar.
# House rules: everything except ui.py is pure Python without GTK and is tested without a display or a network.
