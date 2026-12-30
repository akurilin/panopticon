#!/bin/zsh
# @raycast.schemaVersion 1
# @raycast.title Quit Panopticon
# @raycast.mode compact
# @raycast.packageName Panopticon
# @raycast.icon ../panopticon/assets/app_icon_128.png
# @raycast.description Close the menu bar app and preserve the current watching mode.

cd "${0:A:h:h}" || exit 1
exec .venv/bin/python -m panopticon.control quit
