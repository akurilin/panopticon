"""Keep diagnostics directly in macOS temporary storage, independent of analytics."""

from __future__ import annotations

import base64
import logging
import re
import tempfile
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile

TEMP_DIR = Path(tempfile.gettempdir())
LOG_PATH = TEMP_DIR / "panopticon.log"
ROUTER_LOG_PATH = TEMP_DIR / "panopticon-llama-server.log"
_CHECK_PREFIX = "panopticon-check-"
_CHECK_NAME = re.compile(_CHECK_PREFIX + r"\d{8}-\d{6}-\d{6}\.zip")
_SCREENSHOT_LIMIT_BYTES = 10**9
logger = logging.getLogger("panopticon")


def _trim_screenshots() -> None:
    # Count existing checks across launches without a separate index or cleanup timer.
    used = 0
    checks = (p for p in TEMP_DIR.iterdir() if _CHECK_NAME.fullmatch(p.name))
    for path in sorted(checks, reverse=True):
        used += path.stat().st_size
        if used > _SCREENSHOT_LIMIT_BYTES:
            path.unlink()


def save_check(displays: list[tuple[int, str]], detail: str) -> None:
    # JPEGs are already compressed. Bundle the exact model inputs for one verdict.
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    path = TEMP_DIR / f"{_CHECK_PREFIX}{stamp}.zip"
    try:
        with ZipFile(path, "x") as archive:
            for display, image in displays:
                archive.writestr(f"display-{display}.jpg", base64.b64decode(image))
            archive.writestr("dictation.jpg", base64.b64decode(detail))
        _trim_screenshots()
        logger.info("event=check_images file=%s", path.name)
    except OSError as exc:
        # Missing diagnostics should never interrupt a focus check.
        logger.warning("event=check_images_failed error=%s", exc)
