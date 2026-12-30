#!/bin/zsh
# @raycast.schemaVersion 1
# @raycast.title Pause Panopticon for 5 Minutes
# @raycast.mode compact
# @raycast.packageName Panopticon
# @raycast.icon ../panopticon/assets/app_icon_128.png
# @raycast.description Snooze automatic checks and Orwell Mode inputs for five minutes.

cd "${0:A:h:h}" || exit 1
exec .venv/bin/python -m panopticon.control pause
