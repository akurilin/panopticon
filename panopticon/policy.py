from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from urllib.parse import urlsplit

from panopticon.capture import FocusContext
from panopticon.judge import Judgment
from panopticon.server import RouterState

SNOOZE_MINUTES = 5
_X_HOSTS = {"x.com", "twitter.com"}
_REDDIT_HOSTS = {"reddit.com", "old.reddit.com"}
_X_PUBLIC_PATH = re.compile(r"/(?:home|\w+/status/\d+)")
_REDDIT_PUBLIC_PATH = re.compile(r"/(?:r/\w+(?:/comments/\w+(?:/[^/]+)?)?)?")


def _public_feed(url: str) -> str | None:
    """Only recognized public listings and posts can carry a reminder across a URL change."""
    if not url.startswith(("https://", "http://")):
        return None
    page = urlsplit(url)
    host = (page.hostname or "").removeprefix("www.")
    path = page.path.rstrip("/") or "/"
    if host in _X_HOSTS and _X_PUBLIC_PATH.fullmatch(path):
        return "X"
    if host in _REDDIT_HOSTS and _REDDIT_PUBLIC_PATH.fullmatch(path):
        return "Reddit"
    return None


def continued_feed(previous: FocusContext | None, captured: FocusContext, current: FocusContext) -> str | None:
    # Two distracted checks must agree on the feed, and the destination must
    # still be public in that window. A switch to DMs always drops the nudge.
    if previous is None:
        return None
    if not (previous.app == captured.app == current.app):
        return None
    if not (previous.window_id == captured.window_id == current.window_id):
        return None
    feed = _public_feed(captured.browser_url)
    if feed and feed == _public_feed(previous.browser_url) == _public_feed(current.browser_url):
        return feed
    return None


class UserMode(str, Enum):
    RUNNING = "running"
    STOPPED = "paused"  # Preserve the on-disk key for saved settings and history.
    SNOOZED = "snoozed"


class Verdict(str, Enum):
    NONE = "none"
    PRODUCTIVE = "productive"
    DISTRACTED = "distracted"
    UNCERTAIN = "uncertain"


@dataclass(frozen=True)
class WatcherState:
    """Orthogonal state snapshot — user mode, router state, transient health, and last verdict never collide."""

    mode: UserMode = UserMode.RUNNING
    orwell_mode: bool = False
    camera_id: str | None = None
    camera_unavailable: bool = False
    microphone_enabled: bool = False
    microphone_id: str | None = None
    listening_device: str = ""
    microphone_issue: bool = False
    snooze_remaining_min: int = 0
    router_state: RouterState = RouterState.IDLE_READY
    router_detail: str = "Checking local router..."
    screen_inactive: bool = False
    screen_inactive_reason: str = ""
    is_idle: bool = False
    idle_seconds: int = 0
    error_message: str = ""
    verdict: Verdict = Verdict.NONE
    waiting_on_active_work: bool = False
    activity: str = "Starting up..."
    last_inference_time: str = "never"
    last_timing_summary: str = ""

    @property
    def monitoring_unavailable(self) -> bool:
        return (
            self.is_idle or self.screen_inactive or bool(self.error_message)
            or self.router_state not in (RouterState.READY, RouterState.IDLE_READY)
        )


@dataclass(frozen=True)
class NotificationDecision:
    verdict: Verdict
    should_notify: bool
    notification_message: str
    new_last_notify_mono: float | None


def decide_notification(
    judgment: Judgment,
    min_confidence: float,
    cooldown_seconds: float,
    last_notify_mono: float | None,
    now_mono: float,
    force: bool = False,
) -> NotificationDecision:
    """Pure policy separating model judgment from cooldown & notification decisions."""
    # A possible wait stays silent, but only a confident one earns focus credit.
    if judgment.waiting_on_active_work:
        return NotificationDecision(
            verdict=Verdict.PRODUCTIVE if judgment.confidence >= min_confidence else Verdict.UNCERTAIN,
            should_notify=False,
            notification_message="",
            new_last_notify_mono=last_notify_mono,
        )

    if judgment.status == "distracted" and judgment.confidence >= min_confidence:
        cooldown_elapsed = (
            last_notify_mono is None or (now_mono - last_notify_mono) >= cooldown_seconds
        )
        should_notify = force or cooldown_elapsed
        return NotificationDecision(
            verdict=Verdict.DISTRACTED,
            should_notify=should_notify,
            notification_message=judgment.notification,
            new_last_notify_mono=now_mono if should_notify else last_notify_mono,
        )

    if judgment.status == "productive" and judgment.confidence >= min_confidence:
        # Credible return to productive work clears the distraction cooldown immediately.
        return NotificationDecision(
            verdict=Verdict.PRODUCTIVE,
            should_notify=False,
            notification_message="",
            new_last_notify_mono=None,
        )

    # Low-confidence distraction, low-confidence productive, or explicit "uncertain":
    # stay silent and preserve the existing cooldown so borderline checks cannot reset it.
    return NotificationDecision(
        verdict=Verdict.UNCERTAIN,
        should_notify=False,
        notification_message="",
        new_last_notify_mono=last_notify_mono,
    )


def derive_presentation(state: WatcherState) -> tuple[str, str, str]:
    """Derive (icon_variant, status_line, server_line) cleanly from orthogonal state."""
    time_suffix = f" ({state.last_inference_time})" if state.last_inference_time != "never" else ""

    if state.mode == UserMode.STOPPED:
        return "stopped", "Stopped", state.router_detail

    if state.mode == UserMode.SNOOZED:
        mins = max(1, state.snooze_remaining_min)
        return "snoozed", f"Snoozed ({mins}m left)", state.router_detail

    if state.screen_inactive:
        return "inactive", state.screen_inactive_reason or "Screen locked / asleep", state.router_detail

    if state.router_state == RouterState.OFFLINE:
        return "error", "Router offline", state.router_detail

    if state.router_state == RouterState.MISSING:
        return "error", state.router_detail, state.router_detail

    if state.router_state == RouterState.LOADING:
        return "loading", state.router_detail, state.router_detail

    if state.router_state == RouterState.BUSY:
        return "default", f"Deferred — {state.router_detail}", state.router_detail

    if state.error_message:
        return "error", f"Error: {state.error_message}", state.router_detail

    if state.is_idle:
        return "default", f"Idle ({state.idle_seconds}s)", state.router_detail

    if state.verdict == Verdict.DISTRACTED:
        return "alert", f"Distracted: {state.activity}{time_suffix}", state.router_detail

    if state.verdict == Verdict.UNCERTAIN:
        return "default", f"Uncertain: {state.activity}{time_suffix}", state.router_detail

    if state.verdict == Verdict.PRODUCTIVE:
        return "default", f"{state.activity}{time_suffix}", state.router_detail

    return "loading", state.activity, state.router_detail
