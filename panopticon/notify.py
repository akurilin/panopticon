from __future__ import annotations

import subprocess


def _escape_applescript(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def send_cli_notification(
    message: str,
    title: str = "Panopticon",
    subtitle: str = "Focus check",
    sound: str | None = "Glass",
) -> None:
    """Fallback notification for headless `--once --notify` CLI runs."""
    parts = [
        f'display notification "{_escape_applescript(message)}"',
        f'with title "{_escape_applescript(title)}"',
    ]
    if subtitle:
        parts.append(f'subtitle "{_escape_applescript(subtitle)}"')
    if sound:
        parts.append(f'sound name "{_escape_applescript(sound)}"')

    try:
        subprocess.run(
            ["osascript", "-e", " ".join(parts)],
            capture_output=True,
            timeout=5,
        )
    except Exception:
        pass
