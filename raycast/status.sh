#!/bin/zsh
# @raycast.schemaVersion 1
# @raycast.title Panopticon Status
# @raycast.mode compact
# @raycast.packageName Panopticon
# @raycast.icon ../panopticon/assets/app_icon_128.png
# @raycast.description Show whether Panopticon is watching, snoozed, stopped or closed.

cd "${0:A:h:h}" || exit 1
exec .venv/bin/python -m panopticon.control status
