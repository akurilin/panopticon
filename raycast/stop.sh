#!/bin/zsh
# @raycast.schemaVersion 1
# @raycast.title Stop Panopticon
# @raycast.mode compact
# @raycast.packageName Panopticon
# @raycast.icon ../panopticon/assets/app_icon_128.png
# @raycast.description Stop watching until you start again. Keep the menu bar app open.

cd "${0:A:h:h}" || exit 1
exec .venv/bin/python -m panopticon.control stop
