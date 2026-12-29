from __future__ import annotations

import base64
import ctypes
import io
import os
import re
import subprocess
import tempfile
import time
from dataclasses import dataclass, field
from functools import cache

from PIL import Image

_CG_ON_SCREEN_ONLY = 1
_CG_EXCLUDE_DESKTOP_ELEMENTS = 1 << 4
_CG_NULL_WINDOW_ID = 0
_CG_NORMAL_WINDOW_LAYER = 0
_MAX_DISPLAYS = 16
WindowBounds = tuple[float, float, float, float]
FocusKey = tuple[str, int, str]

_PREVENT_DISPLAY_SLEEP_RE = re.compile(r"PreventUserIdleDisplaySleep\s+(\d+)")
# Keep a small recording pill readable even on a 6K desktop with the Dock visible.
_DICTATION_WIDTH = 640
_DICTATION_HEIGHT = 256
_FINGERPRINT_SIZE = (32, 32)
_CHROMIUM_BROWSERS = {
    "Brave Browser",
    "Google Chrome",
    "Google Chrome Canary",
    "Arc",
    "Microsoft Edge",
    "Chromium",
    "Vivaldi",
}


class _CGRect(ctypes.Structure):
    class _CGPoint(ctypes.Structure):
        _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]

    class _CGSize(ctypes.Structure):
        _fields_ = [("width", ctypes.c_double), ("height", ctypes.c_double)]

    _fields_ = [("origin", _CGPoint), ("size", _CGSize)]


def _load_coregraphics() -> ctypes.CDLL | None:
    try:
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGEventSourceSecondsSinceLastEventType.argtypes = [ctypes.c_int32, ctypes.c_uint32]
        cg.CGEventSourceSecondsSinceLastEventType.restype = ctypes.c_double
        cg.CGDisplayBounds.argtypes = [ctypes.c_uint32]
        cg.CGDisplayBounds.restype = _CGRect
        cg.CGDisplayIsAsleep.argtypes = [ctypes.c_uint32]
        cg.CGDisplayIsAsleep.restype = ctypes.c_uint32
        return cg
    except Exception:
        return None


_CG = _load_coregraphics()


@dataclass(frozen=True)
class FocusContext:
    app: str
    window_title: str = ""
    browser_url: str = ""
    browser_title: str = ""
    window_id: int = _CG_NULL_WINDOW_ID
    window_bounds: WindowBounds | None = None

    @property
    def key(self) -> FocusKey:
        # Only use the title when no URL identifies a tab or conversation.
        location = self.browser_url.split("#", 1)[0] if self.browser_url else self.window_title
        return self.app, self.window_id, location


@dataclass
class Fingerprints:
    screens: dict[int, bytes] = field(default_factory=dict)
    bottom_centers: dict[int, bytes] = field(default_factory=dict)

    def bottom_changed(self, previous: Fingerprints, threshold: float) -> bool:
        diffs = per_display_diffs(previous.bottom_centers, self.bottom_centers)
        return any(diff >= threshold for diff in diffs.values())


@dataclass
class RawScreenCapture:
    images: list[tuple[int, Image.Image]]       # (1-indexed display_num, RGB PIL image)
    fingerprints: Fingerprints
    frontmost_app: str
    window_title: str
    browser_url: str
    browser_title: str
    focused_display: int                        # 1-indexed display containing most of the front window
    expected_displays: int
    capture_ms: float


def are_all_displays_asleep() -> bool:
    """Return True if no displays are active or every active display is asleep."""
    if _CG is None:
        return False
    try:
        displays = (ctypes.c_uint32 * _MAX_DISPLAYS)()
        count = ctypes.c_uint32(0)
        err = _CG.CGGetActiveDisplayList(_MAX_DISPLAYS, displays, ctypes.byref(count))
        if err != 0:
            return False
        if count.value == 0:
            return True
        return all(_CG.CGDisplayIsAsleep(displays[i]) != 0 for i in range(int(count.value)))
    except Exception:
        return False


def get_idle_seconds() -> float:
    """Return seconds since the last keyboard/mouse event via CoreGraphics (zero subprocesses)."""
    if _CG is not None:
        try:
            # kCGEventSourceStateCombinedSessionState = 0, kCGAnyInputEventType = ~0 (0xFFFFFFFF)
            secs = float(_CG.CGEventSourceSecondsSinceLastEventType(0, 0xFFFFFFFF))
            if secs >= 0.0:
                return secs
        except Exception:
            pass
    return 0.0


def has_display_sleep_assertion() -> bool:
    """Return True if an app (e.g. YouTube/video player) is preventing display sleep."""
    try:
        out = subprocess.check_output(
            ["pmset", "-g", "assertions"],
            text=True,
            timeout=2,
            stderr=subprocess.DEVNULL,
        )
        match = _PREVENT_DISPLAY_SLEEP_RE.search(out)
        return bool(match and int(match.group(1)) > 0)
    except Exception:
        return False


def get_active_browser_tab(app_name: str) -> tuple[str, str]:
    """Return (url, tab_title) if app_name is a supported macOS browser, else ('', '')."""
    if app_name in _CHROMIUM_BROWSERS:
        script = (
            f'tell application "{app_name}"\n'
            "  if (count of windows) > 0 then\n"
            '    return (URL of active tab of front window) & "|||" & (title of active tab of front window)\n'
            "  end if\n"
            '  return ""\n'
            "end tell"
        )
    elif app_name == "Safari":
        script = (
            'tell application "Safari"\n'
            "  if (count of windows) > 0 then\n"
            '    return (URL of current tab of front window) & "|||" & (name of current tab of front window)\n'
            "  end if\n"
            '  return ""\n'
            "end tell"
        )
    else:
        return "", ""

    try:
        out = subprocess.check_output(
            ["osascript", "-e", script],
            text=True,
            timeout=1.5,
            stderr=subprocess.DEVNULL,
        ).strip()
        if "|||" in out:
            url, title = out.split("|||", 1)
            return url.strip(), title.strip()
    except Exception:
        pass
    return "", ""


@cache
def _window_list_function():
    # Bridge CoreGraphics' retained CFArray through the existing PyObjC runtime.
    import objc
    from Foundation import NSBundle

    bundle = NSBundle.bundleWithPath_("/System/Library/Frameworks/CoreGraphics.framework")
    functions = {}
    name = "CGWindowListCopyWindowInfo"
    objc.loadBundleFunctions(bundle, functions, [
        (name, b"@II", "", {"retval": {"already_retained": True}}),
    ])
    return functions[name]


def _front_window(pid: int) -> tuple[int, str, WindowBounds | None]:
    # Windows arrive front to back. Skip menu bars, overlays and desktop items.
    options = _CG_ON_SCREEN_ONLY | _CG_EXCLUDE_DESKTOP_ELEMENTS
    for window in _window_list_function()(options, _CG_NULL_WINDOW_ID) or ():
        if window.get("kCGWindowOwnerPID") != pid or window.get("kCGWindowLayer") != _CG_NORMAL_WINDOW_LAYER:
            continue
        rect = window["kCGWindowBounds"]
        if rect["Width"] > 0 and rect["Height"] > 0:
            bounds = (rect["X"], rect["Y"], rect["Width"], rect["Height"])
            return int(window["kCGWindowNumber"]), str(window.get("kCGWindowName") or ""), bounds
    return _CG_NULL_WINDOW_ID, "", None


def get_focus_context() -> FocusContext:
    """Read the front app, window and active browser tab without activating them."""
    app_name = "Unknown"
    window_id, title, bounds = _CG_NULL_WINDOW_ID, "", None
    try:
        import AppKit

        front = AppKit.NSWorkspace.sharedWorkspace().frontmostApplication()
        if front is not None and front.localizedName():
            app_name = str(front.localizedName())
            window_id, title, bounds = _front_window(front.processIdentifier())
    except Exception:
        # Keep browser metadata and fall back to the cursor if geometry is unavailable.
        pass

    browser_url, browser_title = get_active_browser_tab(app_name)
    return FocusContext(
        app=app_name,
        window_title=browser_title or title,
        browser_url=browser_url,
        browser_title=browser_title,
        window_id=window_id,
        window_bounds=bounds,
    )


def _overlap_area(window: WindowBounds, display: _CGRect) -> float:
    x, y, width, height = window
    left, top = display.origin.x, display.origin.y
    overlap_x = min(x + width, left + display.size.width) - max(x, left)
    overlap_y = min(y + height, top + display.size.height) - max(y, top)
    return max(0, overlap_x) * max(0, overlap_y)


def _active_displays_and_focused(window: WindowBounds | None) -> tuple[int, int]:
    """Prefer the front window when keyboard focus and the mouse are on different displays."""
    if _CG is None:
        return 1, 1
    try:
        displays = (ctypes.c_uint32 * _MAX_DISPLAYS)()
        count = ctypes.c_uint32(0)
        err = _CG.CGGetActiveDisplayList(_MAX_DISPLAYS, displays, ctypes.byref(count))
        if err != 0 or count.value < 1:
            return 1, 1

        n = int(count.value)
        if window is not None:
            areas = [_overlap_area(window, _CG.CGDisplayBounds(displays[i])) for i in range(n)]
            if max(areas) > 0:
                return n, areas.index(max(areas)) + 1

        focused = 1
        try:
            import AppKit

            # Convert Cocoa bottom-left mouse coords to Quartz top-left display coords
            mouse = AppKit.NSEvent.mouseLocation()
            primary_h = float(_CG.CGDisplayBounds(displays[0]).size.height)
            qx, qy = float(mouse.x), primary_h - float(mouse.y)
            for i in range(n):
                rect = _CG.CGDisplayBounds(displays[i])
                if (
                    rect.origin.x <= qx <= rect.origin.x + rect.size.width
                    and rect.origin.y <= qy <= rect.origin.y + rect.size.height
                ):
                    focused = i + 1
                    break
        except Exception:
            pass
        return n, focused
    except Exception:
        return 1, 1


def _capture_display_image(display_index: int) -> Image.Image | None:
    """Silently capture a single display (1-indexed) and delete the temp file immediately."""
    fd, tmp_path = tempfile.mkstemp(prefix="panopticon_", suffix=".jpg")
    os.close(fd)
    try:
        res = subprocess.run(
            ["screencapture", "-x", "-D", str(display_index), "-t", "jpg", tmp_path],
            capture_output=True,
            timeout=5,
        )
        if res.returncode != 0 or not os.path.exists(tmp_path) or os.path.getsize(tmp_path) == 0:
            return None
        with Image.open(tmp_path) as img:
            return img.convert("RGB")
    except Exception:
        return None
    finally:
        try:
            os.remove(tmp_path)
        except OSError:
            pass


def capture_raw_screens(focus: FocusContext | None = None) -> RawScreenCapture | None:
    """Capture all displays and compute per-display 32x32 fingerprints before any JPEG re-encoding."""
    t0 = time.monotonic()
    ctx = focus if focus is not None else get_focus_context()
    expected, focused = _active_displays_and_focused(ctx.window_bounds)

    images: list[tuple[int, Image.Image]] = []
    fingerprints = Fingerprints()

    for idx in range(1, expected + 1):
        img = _capture_display_image(idx)
        if img is None:
            continue
        images.append((idx, img))
        # A small overlay barely changes the whole screen. Compare its region separately.
        gray = img.convert("L")
        fingerprints.screens[idx] = gray.resize(_FINGERPRINT_SIZE, Image.Resampling.BILINEAR).tobytes()
        region = dictation_region(gray)
        fingerprints.bottom_centers[idx] = region.resize(_FINGERPRINT_SIZE, Image.Resampling.BILINEAR).tobytes()

    # A secondary screen alone cannot establish the foreground activity.
    if focused not in fingerprints.screens:
        return None

    return RawScreenCapture(
        images=images,
        fingerprints=fingerprints,
        frontmost_app=ctx.app,
        window_title=ctx.window_title,
        browser_url=ctx.browser_url,
        browser_title=ctx.browser_title,
        focused_display=focused,
        expected_displays=expected,
        capture_ms=(time.monotonic() - t0) * 1000.0,
    )


def dictation_region(image: Image.Image) -> Image.Image:
    """Take the bottom center before the full display is downscaled."""
    width = min(image.width, _DICTATION_WIDTH)
    left = (image.width - width) // 2
    return image.crop((left, max(0, image.height - _DICTATION_HEIGHT), left + width, image.height))


def _jpeg_base64(image: Image.Image, quality: int) -> str:
    buf = io.BytesIO()
    image.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode("ascii")


def encode_dictation_detail(raw: RawScreenCapture, quality: int) -> str:
    # Stack the same area from each display so the widget can follow the user.
    regions = [dictation_region(image) for _, image in raw.images]
    detail = Image.new("RGB", (max(r.width for r in regions), sum(r.height for r in regions)))
    top = 0
    for region in regions:
        detail.paste(region, (0, top))
        top += region.height
    return _jpeg_base64(detail, quality)


def encode_capture(
    raw: RawScreenCapture,
    primary_max_dim: int = 1280,
    secondary_max_dim: int = 768,
    jpeg_quality: int = 75,
) -> tuple[list[tuple[int, str]], float]:
    """Resize and JPEG/base64-encode captured displays, returning (images, encode_ms)."""
    t0 = time.monotonic()
    encoded: list[tuple[int, str]] = []

    for disp_idx, img in raw.images:
        max_dim = primary_max_dim if disp_idx == raw.focused_display else secondary_max_dim
        work = img.copy()
        if work.width > max_dim or work.height > max_dim:
            work.thumbnail((max_dim, max_dim), Image.Resampling.LANCZOS)
        encoded.append((disp_idx, _jpeg_base64(work, jpeg_quality)))

    return encoded, (time.monotonic() - t0) * 1000.0


def per_display_diffs(
    prev: dict[int, bytes] | None, curr: dict[int, bytes]
) -> dict[int, float]:
    """Return {display_num: mean_abs_diff (0-255)} for every currently captured display."""
    if prev is None or set(prev.keys()) != set(curr.keys()) or not curr:
        return {idx: 255.0 for idx in curr}
    diffs: dict[int, float] = {}
    for disp_idx, curr_bytes in curr.items():
        prev_bytes = prev[disp_idx]
        if len(prev_bytes) != len(curr_bytes) or not curr_bytes:
            diffs[disp_idx] = 255.0
        else:
            diffs[disp_idx] = sum(abs(a - b) for a, b in zip(prev_bytes, curr_bytes)) / len(
                curr_bytes
            )
    return diffs
