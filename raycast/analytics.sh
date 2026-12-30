#!/bin/zsh
# @raycast.schemaVersion 1
# @raycast.title Panopticon Analytics
# @raycast.mode silent
# @raycast.packageName Panopticon
# @raycast.icon ../panopticon/assets/app_icon_128.png
# @raycast.description Open your focus history without changing your watching mode.

cd "${0:A:h:h}" || exit 1
exec .venv/bin/python -m panopticon.control analytics
