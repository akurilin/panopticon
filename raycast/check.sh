#!/bin/zsh
# @raycast.schemaVersion 1
# @raycast.title Panopticon Check Now
# @raycast.mode compact
# @raycast.packageName Panopticon
# @raycast.icon ../panopticon/assets/app_icon_128.png
# @raycast.description Request one focus check without changing your watching mode.

cd "${0:A:h:h}" || exit 1
exec .venv/bin/python -m panopticon.control check
