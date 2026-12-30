from __future__ import annotations

import subprocess

import AppKit
import Foundation
import objc
from PyObjCTools import AppHelper
import rumps

from panopticon import control, speech
from panopticon.analytics import AnalyticsWindow
from panopticon.camera import PERMISSION_HINT, camera_devices, request_access
from panopticon.config import Config
from panopticon.control import Command
from panopticon.diagnostics import LOG_PATH
from panopticon.history import HEARTBEAT_SECONDS
from panopticon.model_menu import ModelMenu
from panopticon.policy import SNOOZE_MINUTES, UserMode, derive_presentation
from panopticon.toast import ASSETS_DIR, ToastManager
from panopticon.watcher import FocusWatcher

_CAMERA_TITLE = "Watch Camera"
_MIC_TITLE = f"Listen to Microphone · {speech.WINDOW_SECONDS}s"


def _icon_path(variant: str) -> str | None:
    # rumps opens one file at 20 points. Give AppKit the full Retina artwork.
    path = ASSETS_DIR / f"eye_{variant}@2x.png"
    return str(path) if path.exists() else None


def _truncate(text: str, limit: int = 58) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= limit else clean[: limit - 1] + "…"


class _InputMenu:
    """Keep a checkmark on the selected device across reconnects."""

    def __init__(self, label, select):
        self.label = label
        self.select = select
        self.menu = rumps.MenuItem(label)
        self.automatic = rumps.MenuItem("Automatic", callback=lambda _: self.choose(None))
        self.missing = rumps.MenuItem(f"Selected {label.lower()} disconnected")
        self.missing.state = True
        self.menu.update([self.automatic, self.missing])
        self.rows: dict[str, rumps.MenuItem] = {}
        self.selected = None

    def choose(self, uid):
        if uid != self.selected:
            self.select(uid)

    def refresh(self, selected, devices, automatic=None):
        self.selected = selected
        names = {uid: str(device.localizedName()) for uid, device in devices.items()}
        automatic = automatic or next(iter(names.values()), "No device connected")
        self.automatic.title = f"Automatic · {automatic}"
        self.automatic.state = selected is None
        self.missing.hidden = selected is None or selected in names
        current = automatic if selected is None else names.get(selected, "Disconnected")
        self.menu.title = f"{self.label}: {current}"
        for uid, name in names.items():
            if uid not in self.rows:
                item = rumps.MenuItem(name, callback=lambda _, key=uid: self.choose(key))
                self.rows[uid] = item
                self.menu[uid] = item
            self.rows[uid].title = name
        for uid, item in self.rows.items():
            item.hidden = uid not in names
            item.state = uid == selected


class _MenuBarApplication(AppKit.NSApplication):
    def activateIgnoringOtherApps_(self, flag: bool) -> None:
        # rumps.App.run requests focus before the event loop, even with open -g.
        # Allow activation once running so user-opened windows still come forward.
        if self.isRunning():
            objc.super(_MenuBarApplication, self).activateIgnoringOtherApps_(flag)


class _SystemPowerObserver(Foundation.NSObject):
    """Receives native macOS screen lock/unlock and display/system sleep/wake notifications."""

    def initWithWatcher_(self, watcher: FocusWatcher):
        self = objc.super(_SystemPowerObserver, self).init()
        if self is None:
            return None
        self._watcher = watcher
        return self

    def screenLocked_(self, _notif) -> None:
        self._watcher.set_screen_locked(True)

    def screenUnlocked_(self, _notif) -> None:
        self._watcher.set_screen_locked(False)

    def screensSlept_(self, _notif) -> None:
        self._watcher.set_displays_asleep(True)

    def screensWoke_(self, _notif) -> None:
        self._watcher.set_displays_asleep(False)


class PanopticonApp(rumps.App):
    """macOS menu bar interface for Panopticon."""

    def __init__(self, config: Config, config_mtime: float) -> None:
        # The first sharedApplication call determines the process-wide Cocoa class.
        _MenuBarApplication.sharedApplication()
        initial_variant = "loading"
        initial_icon = _icon_path(initial_variant)
        super().__init__(
            "Panopticon",
            title=None if initial_icon else "👁",
            icon=initial_icon,
            template=False,
            quit_button=None,
        )
        self._current_variant = initial_variant
        self.config = config
        self.watcher = FocusWatcher(
            config=config,
            config_mtime=config_mtime,
            notify_cb=self._dispatch_toast,
        )
        self.toasts = ToastManager(on_snooze=self.watcher.snooze)

        self.status_item = rumps.MenuItem("Status: Starting...")
        self.status_item.set_callback(None)

        self.context_preview_item = rumps.MenuItem(f"Goal: {_truncate(self.config.context, 48)}")
        self.context_preview_item.set_callback(None)

        self.models = ModelMenu(self.watcher)
        self.analytics = None

        self.timing_item = rumps.MenuItem("Last check: waiting...")
        self.timing_item.set_callback(None)

        self.start_item = rumps.MenuItem("Start Watching", callback=self._start_watching)
        self.stop_item = rumps.MenuItem("Stop Watching", callback=self._stop_watching)
        self.snooze_item = rumps.MenuItem(f"Snooze {SNOOZE_MINUTES} Minutes", callback=self._snooze)
        self.check_now_item = rumps.MenuItem("Check Now", callback=self._check_now)
        self.orwell_menu = rumps.MenuItem("Orwell Mode")
        self.orwell_item = rumps.MenuItem(_CAMERA_TITLE, callback=self._toggle_orwell)
        self.mic_item = rumps.MenuItem(_MIC_TITLE, callback=self._toggle_microphone)
        self.cameras = _InputMenu("Camera", self.watcher.select_camera)
        self.microphones = _InputMenu("Microphone", self.watcher.select_microphone)
        self.orwell_menu.update([
            self.orwell_item, self.mic_item, None, self.cameras.menu, self.microphones.menu,
        ])
        self.set_context_item = rumps.MenuItem(
            "Set Current Context / Goal…", callback=self._edit_context
        )
        self.test_notify_item = rumps.MenuItem("Test Notification", callback=self._test_notification)
        self.open_logs_item = rumps.MenuItem("Show Log in Finder", callback=self._open_logs)
        self.open_config_item = rumps.MenuItem("Open config.json", callback=self._open_config)
        self.quit_item = rumps.MenuItem("Quit Panopticon", callback=self._quit)

        self.menu = [
            self.status_item,
            self.context_preview_item,
            self.models.menu,
            self.timing_item,
            None,
            rumps.MenuItem("View Analytics…", callback=self._open_analytics),
            self.set_context_item,
            self.orwell_menu,
            self.check_now_item,
            self.start_item,
            self.stop_item,
            self.snooze_item,
            None,
            self.test_notify_item,
            self.open_logs_item,
            self.open_config_item,
            None,
            self.quit_item,
        ]

        self._power_observer = _SystemPowerObserver.alloc().initWithWatcher_(self.watcher)
        self._register_power_observers()
        self._control_port = control.listen(self._control)

        rumps.events.before_quit.register(self._cleanup)
        # Show the restored mode immediately and announce only active monitoring.
        self._refresh_ui(None)
        self.watcher.start()
        snap = self.watcher.snapshot()
        if snap.mode == UserMode.RUNNING:
            message = f"Checking your screens every {self.config.interval_seconds}s."
            if snap.orwell_mode:
                message += " Orwell Mode uses camera snapshots to spot phone use."
            if snap.microphone_enabled:
                message += " Microphone transcription is enabled."
            self._dispatch_toast(
                message,
                "Panopticon",
                "Active",
                "info",
                sound=None,
                duration=4.0,
            )

    def _dispatch_toast(
        self,
        message: str,
        title: str = "Panopticon",
        subtitle: str = "Focus check",
        style: str = "alert",
        sound: str | None = "__default__",
        duration: float = 8.0,
    ) -> None:
        """Thread-safe dispatch to AppKit main thread via AppHelper.callAfter (no polling timer)."""
        resolved_sound = (
            self.watcher.current_notification_sound() if sound == "__default__" else sound
        )
        AppHelper.callAfter(
            self.toasts.show,
            message=message,
            title=title,
            subtitle=subtitle,
            style=style,
            sound=resolved_sound,
            duration=duration,
        )

    # The worker sleeps while locked. Keep a checkpoint even during those breaks.
    @rumps.timer(HEARTBEAT_SECONDS)
    def _checkpoint_history(self, _sender) -> None:
        self.watcher.checkpoint_history()

    @rumps.timer(1)
    def _refresh_ui(self, _sender) -> None:
        snap = self.watcher.snapshot()
        variant, status_line, server_line = derive_presentation(snap)

        if variant != self._current_variant:
            icon = _icon_path(variant)
            if icon:
                self.icon = icon
            self._current_variant = variant

        title = "Mic" if snap.listening_device else (None if self.icon else "👁")
        if self.title != title:
            self.title = title

        self.status_item.title = f"Status: {_truncate(status_line, 56)}"
        self.context_preview_item.title = f"Goal: {_truncate(self.watcher.current_context(), 48)}"
        self.models.tick(_truncate(server_line, 56), snap.mode == UserMode.RUNNING)
        if snap.last_timing_summary:
            self.timing_item.title = (
                f"Last check: {snap.last_inference_time} ({snap.last_timing_summary})"
            )
        else:
            self.timing_item.title = "Last check: waiting..."
        # A snooze can end early or become an indefinite stop.
        self.start_item.hidden = snap.mode == UserMode.RUNNING
        self.start_item.title = "Resume Watching" if snap.mode == UserMode.SNOOZED else "Start Watching"
        self.stop_item.hidden = snap.mode == UserMode.STOPPED
        self.snooze_item.hidden = snap.mode != UserMode.RUNNING
        self.orwell_menu.state = snap.orwell_mode or snap.microphone_enabled
        self.orwell_item.state = snap.orwell_mode
        self.orwell_item.title = "Camera unavailable" if snap.camera_unavailable else _CAMERA_TITLE
        self.mic_item.state = snap.microphone_enabled
        self.mic_item.title = "Microphone or speech unavailable" if snap.microphone_issue else _MIC_TITLE
        self.cameras.refresh(snap.camera_id, camera_devices())
        self.microphones.refresh(
            snap.microphone_id, speech.microphones(),
            snap.listening_device if snap.listening_device and not snap.microphone_id else "System Default",
        )

    def _toggle_microphone(self, _sender) -> None:
        if self.watcher.snapshot().microphone_enabled:
            self.watcher.set_microphone_enabled(False)
            self._refresh_ui(None)
            return
        self.mic_item.set_callback(None)
        speech.request_access(self._microphone_permission)

    def _microphone_permission(self, error: str) -> None:
        self.mic_item.set_callback(self._toggle_microphone)
        if error:
            self._dispatch_toast(error, subtitle="Microphone is off", style="info")
        else:
            self.watcher.set_microphone_enabled(True)
        self._refresh_ui(None)

    def _toggle_orwell(self, _sender) -> None:
        if self.watcher.snapshot().orwell_mode:
            self.watcher.set_orwell_mode(False)
            self._refresh_ui(None)
            return

        self.orwell_item.set_callback(None)
        request_access(self._camera_permission)

    def _camera_permission(self, granted: bool) -> None:
        self.orwell_item.set_callback(self._toggle_orwell)
        if granted:
            self.watcher.set_orwell_mode(True)
        else:
            self._dispatch_toast(PERMISSION_HINT, subtitle="Camera is off", style="info")
        self._refresh_ui(None)

    def _edit_context(self, _sender) -> None:
        AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
        win = rumps.Window(
            message=(
                "What are you working on? Coding, office work, learning and research "
                "already count as productive.\n\n"
                "Doomscrolling on your phone or caught up in a side conversation? "
                "Orwell Mode offers optional camera and microphone checks."
            ),
            title="Panopticon — Current Context / Goal",
            default_text=self.watcher.current_context(),
            ok="Save",
            cancel="Cancel",
            dimensions=(440, 120),
        )
        response = win.run()
        if response.clicked and response.text.strip():
            self.watcher.update_context(response.text.strip())
            self.context_preview_item.title = f"Goal: {_truncate(self.watcher.current_context(), 48)}"

    def _control(self, command: Command) -> str:
        # Match the visible menu actions, including a no-op Start while running.
        snap = self.watcher.snapshot()
        if command == Command.START and snap.mode != UserMode.RUNNING:
            self._start_watching(None)
        elif command == Command.STOP and snap.mode != UserMode.STOPPED:
            self._stop_watching(None)
        elif command == Command.PAUSE and snap.mode == UserMode.RUNNING:
            self._snooze(None)
        elif command == Command.CHECK:
            self._check_now(None)
            return "Panopticon check requested."
        elif command == Command.ANALYTICS:
            self._open_analytics(None)
            return "Opening Panopticon Analytics."
        elif command == Command.QUIT:
            # Let the run loop send the reply before terminating.
            AppHelper.callAfter(self._quit, None)
            return "Quitting Panopticon."

        snap = self.watcher.snapshot()
        if snap.mode != UserMode.RUNNING or snap.monitoring_unavailable:
            return f"Panopticon · {derive_presentation(snap)[1]}"
        return "Panopticon is watching."

    def _start_watching(self, _sender) -> None:
        self.watcher.set_watching(True)
        self._refresh_ui(None)

    def _stop_watching(self, _sender) -> None:
        self.watcher.set_watching(False)
        self._refresh_ui(None)

    def _check_now(self, _sender) -> None:
        self.watcher.trigger_now()

    def _snooze(self, _sender) -> None:
        self.watcher.snooze()
        self._refresh_ui(None)

    def _test_notification(self, _sender) -> None:
        self._dispatch_toast(
            "The feed can wait. Close the tab and get back to your task.",
            "Panopticon",
            "Focus check",
            "alert",
        )

    def _open_logs(self, _sender) -> None:
        subprocess.Popen(["open", "-R", str(LOG_PATH)])

    def _open_analytics(self, _sender) -> None:
        if self.analytics is None:
            self.analytics = AnalyticsWindow.alloc().initWithHistory_(self.watcher.history)
        self.analytics.show()

    def _open_config(self, _sender) -> None:
        subprocess.Popen(["open", str(Config.config_path())])

    def _register_power_observers(self) -> None:
        dnc = Foundation.NSDistributedNotificationCenter.defaultCenter()
        dnc.addObserver_selector_name_object_(
            self._power_observer, "screenLocked:", "com.apple.screenIsLocked", None
        )
        dnc.addObserver_selector_name_object_(
            self._power_observer, "screenUnlocked:", "com.apple.screenIsUnlocked", None
        )

        wnc = AppKit.NSWorkspace.sharedWorkspace().notificationCenter()
        for name, sel in (
            (AppKit.NSWorkspaceScreensDidSleepNotification, "screensSlept:"),
            (AppKit.NSWorkspaceScreensDidWakeNotification, "screensWoke:"),
            (AppKit.NSWorkspaceWillSleepNotification, "screensSlept:"),
            (AppKit.NSWorkspaceDidWakeNotification, "screensWoke:"),
        ):
            wnc.addObserver_selector_name_object_(self._power_observer, sel, name, None)

    def _cleanup(self) -> None:
        control.close(self._control_port)
        try:
            Foundation.NSDistributedNotificationCenter.defaultCenter().removeObserver_(
                self._power_observer
            )
            AppKit.NSWorkspace.sharedWorkspace().notificationCenter().removeObserver_(
                self._power_observer
            )
        except Exception:
            pass
        self.toasts.dismiss()
        self.watcher.stop()

    def _quit(self, _sender) -> None:
        self._cleanup()
        rumps.quit_application()
