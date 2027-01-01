from __future__ import annotations

import json
import logging
import math
import sys
import threading
import time
from collections import deque
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime
from logging.handlers import RotatingFileHandler
from typing import Callable

import httpx
import objc

from panopticon.capture import (
    Fingerprints,
    FocusContext,
    FocusKey,
    RawScreenCapture,
    are_all_displays_asleep,
    capture_raw_screens,
    encode_capture,
    get_focus_context,
    get_idle_seconds,
    has_display_sleep_assertion,
    per_display_diffs,
)
from panopticon.config import Config, save_json
from panopticon.diagnostics import LOG_PATH
from panopticon.history import History
from panopticon.judge import JudgeError, Judgment, judge_snapshot
from panopticon.policy import SNOOZE_MINUTES, UserMode, Verdict, WatcherState, continued_feed, decide_notification
from panopticon.prompts import HISTORY_LIMIT, continued_feed_reminder
from panopticon.server import RouterClient, RouterState
from panopticon.speech import Microphone, Transcript

NotifyCallback = Callable[[str, str, str, str], None]  # (message, title, subtitle, style)

_ERROR_BACKOFF_SECONDS = 30.0
_ASSERTION_CACHE_SECONDS = 30.0
_PRODUCTIVE_CACHE_TTL_SECONDS = 120.0
_STATIC_SCREEN_DIFF = 2.0
_SECONDS_PER_MINUTE = 60
_WAITING_FOR_CHECK = "Waiting for check…"


def _format_diffs(diffs: dict[int, float]) -> str:
    return "{" + ", ".join(f"{k}:{v:.1f}" for k, v in sorted(diffs.items())) + "}"


def _setup_logger() -> logging.Logger:
    logger = logging.getLogger("panopticon")
    if not logger.handlers:
        logger.setLevel(logging.INFO)
        fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
        file_handler = RotatingFileHandler(
            LOG_PATH,
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(fmt)
        logger.addHandler(file_handler)
        if sys.stderr.isatty():
            stream_handler = logging.StreamHandler(sys.stderr)
            stream_handler.setFormatter(fmt)
            logger.addHandler(stream_handler)
    return logger


class FocusWatcher:
    """Background loop with generation-guarded state transitions and router residency awareness."""

    def __init__(
        self,
        config: Config,
        config_mtime: float,
        notify_cb: NotifyCallback,
    ) -> None:
        self.config = config
        self._config_mtime = config_mtime
        self._notify_cb = notify_cb
        self.logger = _setup_logger()

        self._lock = threading.Lock()
        self._check_lock = threading.Lock()
        self._state = WatcherState()
        self._generation: int = 0
        self._state_path = Config.config_path().with_suffix(".state.json")
        self._snooze_until = 0.0
        self._force_check: bool = False
        self._needs_eval_reset: bool = False
        self._screen_locked: bool = False
        self._displays_asleep: bool = False
        self._microphone: Microphone | None = None
        self._mic_retry_at = 0.0

        self._stop_event = threading.Event()
        self._wake_event = threading.Event()
        self._thread: threading.Thread | None = None

        # Evaluation state — strictly owned by the worker thread
        self._recent_observations: deque[str] = deque(maxlen=HISTORY_LIMIT)
        self._last_fingerprints: Fingerprints | None = None
        self._last_focus: FocusContext | None = None
        self._prev_poll_key: FocusKey | None = None
        self._last_judgment: Judgment | None = None
        self._last_capture_mono: float = 0.0
        self._last_inference_mono: float = 0.0
        self._last_notify_mono: float | None = None
        self._error_backoff_until_mono: float = 0.0
        self._last_assertion_mono: float = 0.0
        self._last_assertion_active: bool = False
        self._productive_cache: dict[FocusKey, tuple[float, Fingerprints, Judgment]] = {}
        self._last_logged_router_state: RouterState | None = None
        self._was_idle: bool = False
        self._consecutive_errors: int = 0
        self._blind_notified: bool = False
        self.history = History()
        self._restore_mode()
        self.history.record(self._state)

    def start(self) -> None:
        if self._thread is not None and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="panopticon-watcher", daemon=True
        )
        self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._generation += 1
            self._stop_microphone_locked()
            self.history.close()
        self._stop_event.set()
        self._wake_event.set()

    def _restore_mode(self) -> None:
        # Restore before the worker can capture a screen. Only user controls persist.
        orwell_mode = False
        camera_id = None
        microphone_enabled = False
        microphone_id = None
        try:
            saved = json.loads(self._state_path.read_text(encoding="utf-8"))
            mode = UserMode(saved["mode"])
            if mode == UserMode.SNOOZED:
                until = float(saved["snooze_until"])
                if not math.isfinite(until):
                    raise ValueError("Invalid snooze deadline")
                self._snooze_until = until
            for key in ("camera_id", "microphone_id"):
                if key in saved and (not isinstance(saved[key], str) or not saved[key]):
                    raise ValueError(f"Invalid saved {key}")
            camera_id = saved.get("camera_id")
            microphone_id = saved.get("microphone_id")
            microphone_enabled = saved.get("microphone_enabled") is True
            orwell_mode = saved.get("orwell_mode") is True
        except FileNotFoundError:
            return
        except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
            # An unreadable setting should never silently enable screen capture.
            self.logger.warning("event=mode_restore_failed err=%s", exc)
            mode = UserMode.STOPPED
        with self._lock:
            self._state = replace(
                self._state, mode=mode, orwell_mode=orwell_mode, camera_id=camera_id,
                microphone_enabled=microphone_enabled, microphone_id=microphone_id,
            )
            self._refresh_snooze_locked()
        self.logger.info("event=mode_restored mode=%s", self._state.mode.value)

    def _set_mode_locked(
        self, mode: UserMode, until: float = 0.0, *, observed_at: float | None = None,
    ) -> None:
        self._generation += 1
        self._force_check = False
        self._snooze_until = until
        self._set_state_locked(
            mode=mode, verdict=Verdict.NONE, activity=_WAITING_FOR_CHECK, observed_at=observed_at,
        )
        self._save_mode_locked()
        self.logger.info("event=mode_change mode=%s", mode.value)

    def _save_mode_locked(self) -> bool:
        state = self._state
        saved: dict[str, str | bool | float] = {"mode": state.mode.value}
        for key in ("orwell_mode", "camera_id", "microphone_enabled", "microphone_id"):
            if value := getattr(state, key):
                saved[key] = value
        if state.mode == UserMode.SNOOZED:
            saved["snooze_until"] = self._snooze_until
        try:
            if saved == {"mode": UserMode.RUNNING.value}:
                self._state_path.unlink(missing_ok=True)
            else:
                save_json(self._state_path, saved)
            return True
        except OSError as exc:
            self.logger.warning("event=mode_save_failed err=%s", exc)
            return False

    def set_orwell_mode(self, enabled: bool) -> None:
        self._update_inputs(orwell_mode=enabled, camera_unavailable=False)
        self.logger.info("event=orwell_mode enabled=%s", enabled)

    def select_camera(self, camera_id: str | None) -> None:
        self._update_inputs(camera_id=camera_id, camera_unavailable=False)

    def set_microphone_enabled(self, enabled: bool) -> None:
        self._update_inputs(microphone_enabled=enabled, microphone_issue=False)

    def select_microphone(self, device_id: str | None) -> None:
        self._update_inputs(microphone_id=device_id, microphone_issue=False)

    def _update_inputs(self, **changes) -> None:
        with self._lock:
            # A preference for an inactive input doesn't invalidate screen checks.
            if "microphone_id" in changes or "microphone_enabled" in changes:
                self._mic_retry_at = 0.0
                active = self._state.microphone_enabled or changes.get("microphone_enabled", False)
            else:
                active = self._state.orwell_mode or changes.get("orwell_mode", False)
            if active:
                self._generation += 1
                self._needs_eval_reset = True
                changes.update(verdict=Verdict.NONE, activity=_WAITING_FOR_CHECK)
            self._set_state_locked(**changes)
            saved = self._save_mode_locked()
        if active:
            self._wake_event.set()
        if not saved:
            self._notify_cb(
                "Couldn’t save the input setting. Check Orwell Mode after restarting.",
                "Panopticon", "Orwell Mode", "info",
            )

    def _refresh_snooze_locked(self) -> float:
        # A wall-clock deadline survives reboot and includes time spent asleep.
        if self._state.mode != UserMode.SNOOZED:
            return 0.0
        remaining = self._snooze_until - time.time()
        if remaining <= 0:
            self._set_mode_locked(UserMode.RUNNING, observed_at=self._snooze_until)
            return 0.0
        return remaining

    def snapshot(self) -> WatcherState:
        with self._lock:
            remaining = self._refresh_snooze_locked()
            if remaining:
                minutes = math.ceil(remaining / _SECONDS_PER_MINUTE)
                return replace(self._state, snooze_remaining_min=minutes)
            return self._state

    def checkpoint_history(self) -> None:
        with self._lock:
            self.history.checkpoint()

    def current_context(self) -> str:
        with self._lock:
            return self.config.context

    @contextmanager
    def switching_model(self):
        # Drain any in-flight check before changing router residency. Keep the user's mode.
        with self._lock:
            self._generation += 1
            self._set_state_locked(verdict=Verdict.NONE, activity=_WAITING_FOR_CHECK)
        try:
            with self._check_lock:
                if self._stop_event.is_set():
                    raise RuntimeError("Panopticon is quitting.")
                yield
        finally:
            self._wake_event.set()

    def save_model(self, original: Config, url: str, name: str) -> None:
        # Merge only the verified selection into the latest settings, preserving goal edits.
        with self._lock:
            latest = Config.load()
            if (latest.server_url, latest.model) != (original.server_url, original.model):
                raise RuntimeError("Model settings changed. Refresh models and retry.")
            selected = replace(latest, server_url=url, model=name)
            self._config_mtime = selected.save()
            self.config = selected
            self._needs_eval_reset = True
            self._set_state_locked(
                verdict=Verdict.NONE, activity="Model ready", error_message="",
                router_state=RouterState.READY, router_detail=f"Ready ({name})",
                last_inference_time="never", last_timing_summary="",
            )
        self.logger.info("event=model_selected model=%s", name)

    def current_notification_sound(self) -> str | None:
        with self._lock:
            return self.config.notification_sound or None

    def set_watching(self, enabled: bool) -> None:
        with self._lock:
            self._set_mode_locked(UserMode.RUNNING if enabled else UserMode.STOPPED)
        self._wake_event.set()

    def snooze(self, minutes: int = SNOOZE_MINUTES) -> None:
        with self._lock:
            if self._state.mode == UserMode.STOPPED:
                return
            self._set_mode_locked(UserMode.SNOOZED, time.time() + minutes * _SECONDS_PER_MINUTE)
        self.logger.info("event=snooze minutes=%d", minutes)

    def update_context(self, new_context: str) -> None:
        cleaned = new_context.strip()
        if not cleaned:
            return
        with self._lock:
            try:
                latest = Config.load()
            except (OSError, ValueError):
                latest = replace(self.config)
            latest.context = cleaned
            self._config_mtime = latest.save()
            self.config = latest
            self._generation += 1
            self._needs_eval_reset = True
            was_running = self._state.mode == UserMode.RUNNING
            self._set_state_locked(verdict=Verdict.NONE, activity="Goal updated")
        self.logger.info("event=goal_updated context=%r", cleaned)
        if was_running:
            self._wake_event.set()

    def trigger_now(self) -> None:
        with self._lock:
            self._force_check = True
        self._wake_event.set()

    def set_screen_locked(self, locked: bool) -> None:
        with self._lock:
            if self._screen_locked == locked:
                return
            self._screen_locked = locked
            self._screen_changed_locked()
        self.logger.info("event=%s", "screen_locked" if locked else "screen_unlocked")

    def set_displays_asleep(self, asleep: bool) -> None:
        with self._lock:
            if self._displays_asleep == asleep:
                return
            self._displays_asleep = asleep
            self._screen_changed_locked()
        self.logger.info("event=%s", "displays_asleep" if asleep else "displays_awake")

    def _screen_changed_locked(self) -> None:
        # Close an expired snooze before ending the sleep interval.
        self._refresh_snooze_locked()
        reason = "Screen locked" if self._screen_locked else "Displays asleep" if self._displays_asleep else ""
        self._set_state_locked(screen_inactive=bool(reason), screen_inactive_reason=reason)
        if reason:
            self._generation += 1
        else:
            self._wake_event.set()

    def _set_state_locked(self, *, observed_at: float | None = None, **changes) -> None:
        # Publish menu and history together. A gap ends the previous verdict.
        state = replace(self._state, **changes)
        # Release the input immediately, even when the worker is waiting on Qwen.
        if self._microphone and (
            not state.microphone_enabled or state.mode != UserMode.RUNNING
            or state.screen_inactive or state.microphone_id != self._state.microphone_id
        ):
            self._stop_microphone_locked()
            state = replace(state, listening_device="")
        if state.monitoring_unavailable and state.verdict != Verdict.NONE:
            state = replace(state, verdict=Verdict.NONE, activity=_WAITING_FOR_CHECK)
        self._state = state
        self.history.record(state, observed_at=observed_at)

    def _stop_microphone_locked(self) -> None:
        if self._microphone:
            self._microphone.stop()
            self._microphone = None

    # --- Worker-only helpers ---

    def _reset_eval_session(self) -> None:
        self._recent_observations.clear()
        self._productive_cache.clear()
        self._last_fingerprints = None
        self._last_focus = None
        self._prev_poll_key = None
        self._last_judgment = None
        self._last_capture_mono = 0.0
        self._last_inference_mono = 0.0
        self._last_notify_mono = None
        self._error_backoff_until_mono = 0.0

    def _update_state(self, *, gen: int | None = None, **changes) -> bool:
        with self._lock:
            if self._stop_event.is_set() or (gen is not None and gen != self._generation):
                return False
            self._set_state_locked(**changes)
            return True

    def _maybe_reload_config(self) -> Config:
        path = Config.config_path()
        try:
            mtime = path.stat().st_mtime if path.exists() else 0.0
            with self._lock:
                current_mtime = self._config_mtime
                current_cfg = self.config
            if mtime > current_mtime:
                reloaded, new_mtime = Config.load_with_mtime(path)
                goal_changed = reloaded.context != current_cfg.context
                model_changed = (reloaded.server_url, reloaded.model) != (
                    current_cfg.server_url, current_cfg.model
                )
                with self._lock:
                    self.config = reloaded
                    self._config_mtime = new_mtime
                    if goal_changed or model_changed:
                        self._generation += 1
                        self._needs_eval_reset = True
                        self._set_state_locked(verdict=Verdict.NONE, activity=_WAITING_FOR_CHECK)
                self.logger.info("event=config_reloaded goal_changed=%s", goal_changed)
                return reloaded
            return current_cfg
        except Exception as exc:
            self.logger.warning("event=config_reload_failed err=%s", exc)
            with self._lock:
                return self.config

    def _generation_is_current(self, expected_gen: int) -> bool:
        with self._lock:
            return not self._stop_event.is_set() and self._generation == expected_gen

    def _is_idle_without_video(self, cfg: Config, now_mono: float) -> tuple[bool, float]:
        idle_s = get_idle_seconds()
        if idle_s <= cfg.idle_threshold_seconds:
            return False, idle_s
        # Cache pmset assertion check for 30s while idle so we don't spawn pmset every 3s
        if (now_mono - self._last_assertion_mono) >= _ASSERTION_CACHE_SECONDS:
            self._last_assertion_active = has_display_sleep_assertion()
            self._last_assertion_mono = now_mono
        return (not self._last_assertion_active), idle_s

    def _enter_idle(self, idle_s: float) -> None:
        if not self._was_idle:
            self._was_idle = True
            self.logger.info("event=idle_enter idle_s=%.1f", idle_s)
        self._update_state(is_idle=True, idle_seconds=int(idle_s))

    def _exit_idle(self) -> None:
        if self._was_idle:
            self._was_idle = False
            self.logger.info("event=idle_exit")
        self._update_state(is_idle=False, idle_seconds=0)

    def _record_error(self, message: str) -> None:
        self._consecutive_errors += 1
        self._error_backoff_until_mono = time.monotonic() + _ERROR_BACKOFF_SECONDS
        short = message.strip().splitlines()[0][:80] if message else "Unknown error"
        self._update_state(error_message=short)
        if self._consecutive_errors >= 3 and not self._blind_notified:
            self._blind_notified = True
            self._notify_cb(
                f"Panopticon hit {self._consecutive_errors} consecutive errors: {short}",
                "Panopticon",
                "Monitoring issue",
                "info",
            )

    def _clear_error(self) -> None:
        self._consecutive_errors = 0
        self._blind_notified = False
        self._error_backoff_until_mono = 0.0
        self._update_state(error_message="")

    def _run_loop(self) -> None:
        http = httpx.Client(timeout=90.0, trust_env=False)
        try:
            while not self._stop_event.is_set():
                tick_start = time.monotonic()
                try:
                    with self._check_lock, objc.autorelease_pool():
                        self._tick(http)
                except Exception as exc:
                    self.logger.exception("event=tick_exception")
                    self._record_error(str(exc))

                with self._lock:
                    fast_poll = max(1, int(self.config.fast_poll_seconds))
                    locked = self._screen_locked
                    asleep = self._displays_asleep

                # Zero polling while locked (blocks until screenIsUnlocked); gentle 60s self-heal if only asleep
                if locked:
                    self._wake_event.wait()
                elif asleep:
                    self._wake_event.wait(timeout=60.0)
                else:
                    elapsed = time.monotonic() - tick_start
                    wait_s = max(1.0, fast_poll - elapsed)
                    self._wake_event.wait(timeout=wait_s)
                self._wake_event.clear()
        finally:
            http.close()

    def _tick(self, http: httpx.Client) -> None:
        cfg = self._maybe_reload_config()
        now_mono = time.monotonic()

        with self._lock:
            if self._needs_eval_reset:
                self._needs_eval_reset = False
                self._reset_eval_session()

            self._refresh_snooze_locked()
            mode = self._state.mode
            use_camera = self._state.orwell_mode and mode == UserMode.RUNNING
            use_mic = self._state.microphone_enabled and mode == UserMode.RUNNING
            camera_id = self._state.camera_id
            force = self._force_check
            gen = self._generation

        if mode != UserMode.RUNNING and not force:
            return

        # 0. Screen lock / display sleep guard (never capture, call pmset, or hit router while locked/asleep)
        with self._lock:
            locked = self._screen_locked
            asleep = self._displays_asleep
            already_inactive = self._state.screen_inactive
        if locked or asleep or are_all_displays_asleep():
            reason = "Screen locked" if locked else "Displays asleep"
            if not already_inactive:
                self.logger.info("event=screen_inactive reason=%r", reason)
            self._update_state(screen_inactive=True, screen_inactive_reason=reason)
            return
        if already_inactive:
            self._update_state(screen_inactive=False, screen_inactive_reason="")

        microphone = self._ensure_microphone(gen) if use_mic else None
        orwell = use_camera or microphone is not None
        if not force and now_mono < self._error_backoff_until_mono:
            return

        # 1. Phone use and conversations can leave every display idle.
        # Keep checking on the slower screen schedule while the user is idle.
        visual_poll_due = now_mono - self._last_capture_mono >= cfg.interval_seconds
        last = self._last_judgment
        was_dictating = last and last.is_dictating
        is_idle = False
        if not force:
            is_idle, idle_s = self._is_idle_without_video(cfg, now_mono)
        if is_idle and not was_dictating:
            if not (orwell and last and (last.is_using_phone or last.off_topic_conversation)):
                self._enter_idle(idle_s)
            if not orwell or not visual_poll_due:
                return
        else:
            self._exit_idle()

        # 2. Check whether any trigger is due.
        due = self._check_triggers(cfg, now_mono, force, http, gen, visual_poll_due, orwell)
        if due is None:
            return
        focus, raw, trigger_reason, diffs, observed_at = due

        # 3. Run local VLM inference
        camera_image = self._camera_snapshot(gen, camera_id) if use_camera else None
        transcript = None
        if microphone and self._generation_is_current(gen):
            try:
                transcript = microphone.transcribe()
                self.logger.info("event=speech_check speech_detected=%s", bool(transcript))
            except Exception as exc:
                self._microphone_failed(gen, exc)
        if is_idle and not camera_image and not transcript and not was_dictating:
            self._last_judgment = None
            self._enter_idle(idle_s)
            return
        judgment, encode_ms = self._run_judgment(cfg, raw, http, gen, diffs, camera_image, transcript)
        if judgment is None:
            return
        if is_idle:
            # A parked app alone cannot establish activity while the user is away.
            if not (judgment.is_dictating or judgment.is_using_phone or judgment.off_topic_conversation):
                self._last_judgment = None
                self._enter_idle(idle_s)
                return
            self._exit_idle()

        # 4. Commit verdict, telemetry, productive cache, and notifications
        self._commit_judgment(cfg, focus, raw, judgment, encode_ms, trigger_reason, _format_diffs(diffs),
                              force, gen, observed_at)

    def _check_triggers(
        self,
        cfg: Config,
        now_mono: float,
        force: bool,
        http: httpx.Client,
        gen: int,
        visual_poll_due: bool,
        orwell: bool,
    ) -> tuple[FocusContext, RawScreenCapture, str, dict[int, float], float] | None:
        focus = get_focus_context()
        focus_changed = self._last_focus is not None and focus.key != self._last_focus.key
        settled = focus.key == self._prev_poll_key

        # Debounce focus changes without skipping a scheduled screen observation.
        if not settled and not force and not visual_poll_due and self._last_judgment is not None:
            if focus_changed:
                self.logger.info("event=focus_settling app=%r url=%r", focus.app, focus.browser_url[:80])
            self._prev_poll_key = focus.key
            return None
        self._prev_poll_key = focus.key

        with self._lock:
            no_prior = self._last_judgment is None or self._state.verdict == Verdict.NONE
        # A finished agent may only lose a few pixels. Recheck waiting on the
        # shorter schedule even if the display fingerprints stay unchanged.
        last = self._last_judgment
        waiting = last is not None and last.waiting_on_active_work
        recheck_soon = waiting or (last is not None and last.status == "distracted")
        steady_limit = cfg.steady_distracted_seconds if recheck_soon else cfg.steady_productive_seconds
        steady_due = (now_mono - self._last_inference_mono) >= steady_limit

        if not (force or no_prior or focus_changed or visual_poll_due or steady_due):
            return None

        # Router residency check (background ticks defer if another model is loaded)
        rstatus = RouterClient(cfg).status(client=http)
        if rstatus.state != self._last_logged_router_state:
            self._last_logged_router_state = rstatus.state
            self.logger.info(
                "event=router_state state=%s model=%r loaded=%r detail=%r",
                rstatus.state.value,
                cfg.model,
                list(rstatus.loaded_models),
                rstatus.detail,
            )
        self._update_state(router_state=rstatus.state, router_detail=rstatus.detail)

        if rstatus.state in (RouterState.OFFLINE, RouterState.MISSING, RouterState.LOADING):
            return None
        if rstatus.state == RouterState.BUSY and not force:
            return None

        if force:
            with self._lock:
                self._force_check = False

        if not self._generation_is_current(gen):
            return None

        # Capture raw screens + per-display 32x32 fingerprints before any JPEG encoding
        observed_at = time.time()
        raw = capture_raw_screens(focus=focus)
        self._last_capture_mono = time.monotonic()
        if raw is None:
            self.logger.warning("event=capture_failed reason=no_image")
            self._record_error("Screen capture failed (check Screen Recording permission)")
            return None

        if not self._generation_is_current(gen):
            return None

        previous = self._last_fingerprints
        diffs = per_display_diffs(previous.screens if previous else None, raw.fingerprints.screens)

        # Per-focus productive cache: switching back to a recently verified productive app/tab
        # with unchanged pixels reuses the verdict at 0% GPU.
        if not force and not orwell and focus_changed and focus.key in self._productive_cache:
            cached_mono, cached_fps, cached_judgment = self._productive_cache[focus.key]
            if (now_mono - cached_mono) < _PRODUCTIVE_CACHE_TTL_SECONDS:
                cache_diffs = per_display_diffs(cached_fps.screens, raw.fingerprints.screens)
                bottom_changed = raw.fingerprints.bottom_changed(cached_fps, cfg.secondary_diff_threshold)
                still_matches = not bottom_changed and all(
                    dval < (cfg.diff_threshold if d == raw.focused_display else cfg.secondary_diff_threshold)
                    for d, dval in cache_diffs.items()
                )
                if still_matches:
                    self.logger.info(
                        "event=focus_cache_hit app=%r url=%r age=%.0fs diffs=%s activity=%r",
                        raw.frontmost_app,
                        raw.browser_url[:80],
                        now_mono - cached_mono,
                        _format_diffs(cache_diffs),
                        cached_judgment.activity,
                    )
                    self._clear_error()
                    self._last_fingerprints = raw.fingerprints
                    self._last_focus = focus
                    self._last_judgment = cached_judgment
                    self._last_notify_mono = None
                    self._update_state(
                        gen=gen, observed_at=observed_at, verdict=Verdict.PRODUCTIVE,
                        activity=cached_judgment.activity, waiting_on_active_work=False,
                    )
                    return None

        is_confident_productive = (
            last is not None and not waiting
            and last.status == "productive" and last.confidence >= cfg.min_confidence
        )
        visual_jump = any(
            dval >= (
                cfg.diff_threshold
                if (focus.browser_url and is_confident_productive and disp_idx == raw.focused_display)
                else cfg.secondary_diff_threshold
            )
            for disp_idx, dval in diffs.items()
        )
        max_diff = max(diffs.values()) if diffs else 255.0

        # Don't re-judge a completely static productive screen just because steady_due elapsed
        steady_effective = steady_due and (not is_confident_productive or max_diff >= _STATIC_SCREEN_DIFF)

        trigger_reason = (
            "force" if force
            else "initial" if no_prior
            else "orwell" if orwell and visual_poll_due
            else "focus_change" if focus_changed
            else "visual_jump" if visual_jump
            else "dictation_recheck" if last and last.is_dictating
            else "waiting_recheck" if waiting and steady_due
            else "bottom_change" if previous and raw.fingerprints.bottom_changed(previous, cfg.secondary_diff_threshold)
            else "steady_due" if steady_effective
            else "none"
        )

        if trigger_reason == "none":
            self.logger.info(
                "event=visual_skip app=%r url=%r disp=%d/%d(%d) diffs=%s cap=%.0fms",
                raw.frontmost_app,
                raw.browser_url[:80],
                len(raw.images),
                raw.expected_displays,
                raw.focused_display,
                _format_diffs(diffs),
                raw.capture_ms,
            )
            self._clear_error()
            return None

        return focus, raw, trigger_reason, diffs, observed_at

    def _ensure_microphone(self, gen: int) -> Microphone | None:
        # Start on the worker before it begins polling for the next check.
        try:
            with self._lock:
                if gen != self._generation or time.monotonic() < self._mic_retry_at:
                    return None
                if self._microphone is None:
                    self._microphone = Microphone(self._state.microphone_id)
                    self._microphone.start()
                    self._set_state_locked(listening_device=self._microphone.device_name, microphone_issue=False)
                elif not self._microphone.running:
                    raise RuntimeError("Microphone stopped.")
                return self._microphone
        except Exception as exc:
            self._microphone_failed(gen, exc)
            return None

    def _microphone_failed(self, gen: int, error: Exception) -> None:
        with self._lock:
            if gen != self._generation:
                return
            first_failure = not self._state.microphone_issue
            self._stop_microphone_locked()
            self._mic_retry_at = time.monotonic() + _ERROR_BACKOFF_SECONDS
            self._set_state_locked(listening_device="", microphone_issue=True)
        self.logger.warning("event=microphone_unavailable error=%s", type(error).__name__)
        if first_failure:
            message = str(error) if isinstance(error, PermissionError) else "Check your microphone and on-device speech availability."
            self._notify_cb(message, "Panopticon", "Speech checks paused", "info")

    def _camera_snapshot(self, gen: int, camera_id: str | None) -> str | None:
        # A disconnected or blocked camera must not stop normal screen checks.
        try:
            from panopticon.camera import capture_camera

            if not self._generation_is_current(gen):
                return None
            image = capture_camera(camera_id)
        except Exception as exc:
            if not self.snapshot().camera_unavailable and self._update_state(
                gen=gen, camera_unavailable=True
            ):
                self.logger.warning("event=camera_unavailable err=%s", exc)
                message = str(exc) if isinstance(exc, PermissionError) else "Camera unavailable."
                self._notify_cb(
                    f"{message} Screen checks will continue.", "Panopticon", "Orwell Mode", "info",
                )
            return None
        self._update_state(gen=gen, camera_unavailable=False)
        return image

    def _run_judgment(
        self,
        cfg: Config,
        raw: RawScreenCapture,
        http: httpx.Client,
        gen: int,
        diffs: dict[int, float],
        camera_image: str | None,
        transcript: Transcript | None,
    ) -> tuple[Judgment | None, float]:
        encoded_images, encode_ms = encode_capture(
            raw,
            primary_max_dim=cfg.image_max_width,
            secondary_max_dim=cfg.secondary_image_max_width,
            jpeg_quality=cfg.jpeg_quality,
        )
        if not self._generation_is_current(gen):
            return None, encode_ms

        # The first capture or a changed monitor layout has no comparable prior image.
        previous = self._last_fingerprints
        comparable = previous is not None and previous.screens.keys() == raw.fingerprints.screens.keys()
        try:
            judgment = judge_snapshot(
                raw=raw,
                encoded_images=encoded_images,
                config=cfg,
                recent_observations=list(self._recent_observations),
                display_diffs=diffs if comparable else None,
                client=http,
                camera_image=camera_image,
                transcript=transcript,
            )
        except JudgeError as exc:
            self.logger.error("event=judge_error model=%r err=%s", cfg.model, exc)
            self._record_error(str(exc))
            return None, encode_ms

        if not self._generation_is_current(gen):
            self.logger.info("event=stale_discarded reason=generation_changed")
            return None, encode_ms

        return judgment, encode_ms

    def _commit_judgment(
        self,
        cfg: Config,
        focus: FocusContext,
        raw: RawScreenCapture,
        judgment: Judgment,
        encode_ms: float,
        trigger_reason: str,
        diffs_str: str,
        force: bool,
        gen: int,
        observed_at: float,
    ) -> None:
        emit_mono = time.monotonic()
        # With a rolling microphone buffer, measure the interval from capture.
        # Adding inference time to every interval would leave gaps in the audio.
        if not self._microphone:
            self._last_capture_mono = emit_mono
        self._clear_error()
        with self._lock:
            previous_distraction = self._last_focus if self._state.verdict == Verdict.DISTRACTED else None
        self._last_fingerprints = raw.fingerprints
        self._last_focus = focus
        self._last_judgment = judgment
        self._last_inference_mono = emit_mono
        if not (judgment.is_using_phone or judgment.off_topic_conversation):
            self._recent_observations.append(judgment.activity)

        decision = decide_notification(
            judgment=judgment,
            min_confidence=cfg.min_confidence,
            cooldown_seconds=cfg.notify_cooldown_seconds,
            last_notify_mono=self._last_notify_mono,
            now_mono=emit_mono,
            force=force,
        )
        if not self._update_state(
            gen=gen, observed_at=observed_at, verdict=decision.verdict,
            activity=judgment.activity, waiting_on_active_work=judgment.waiting_on_active_work,
            last_inference_time=datetime.now().strftime("%H:%M:%S"),
            last_timing_summary=f"{judgment.infer_ms / 1000.0:.1f}s · {len(raw.images)} disp",
        ):
            return

        # Transient recording and waiting indicators must still be present on return.
        transient = judgment.waiting_on_active_work or judgment.is_dictating
        # Without a URL the same window may contain a different tab or conversation.
        if focus.browser_url and decision.verdict == Verdict.PRODUCTIVE and not transient:
            self._productive_cache[focus.key] = (emit_mono, raw.fingerprints, judgment)
            if len(self._productive_cache) > 12:
                oldest_key = min(self._productive_cache, key=lambda k: self._productive_cache[k][0])
                self._productive_cache.pop(oldest_key, None)
        else:
            self._productive_cache.pop(focus.key, None)

        self.logger.info(
            "event=judgment status=%s->%s waiting=%s dictating=%s conf=%.2f app=%r url=%r disp=%d/%d(%d) "
            "raw_status=%s audio=%s messaging=%s whiteboarding=%s office=%s "
            "model=%s trigger=%s diffs=%s cap=%.0fms enc=%.0fms inf=%.0fms "
            "tok=%d/%d(cached=%d,reas=%d) finish=%s activity=%r",
            judgment.status,
            decision.verdict.value,
            judgment.waiting_on_active_work,
            judgment.is_dictating,
            judgment.confidence,
            raw.frontmost_app,
            raw.browser_url[:80],
            len(raw.images),
            raw.expected_displays,
            raw.focused_display,
            judgment.raw_status,
            judgment.audio_context.value,
            judgment.is_messaging,
            judgment.is_whiteboarding,
            judgment.is_office_work,
            cfg.model,
            trigger_reason,
            diffs_str,
            raw.capture_ms,
            encode_ms,
            judgment.infer_ms,
            judgment.prompt_tokens,
            judgment.completion_tokens,
            judgment.cached_tokens,
            judgment.reasoning_chars,
            judgment.finish_reason or "?",
            judgment.activity,
        )

        if not decision.should_notify:
            self._last_notify_mono = decision.new_last_notify_mono
            return

        message = decision.notification_message
        now_focus = get_focus_context()
        if now_focus.key != focus.key and now_focus.app not in ("Unknown", "Panopticon"):
            # Camera and speech reminders are unrelated to the visible feed.
            feed = None if judgment.is_using_phone or judgment.off_topic_conversation else continued_feed(
                previous_distraction, focus, now_focus
            )
            if not feed:
                self.logger.info(
                    "event=toast_suppressed from=%r to=%r",
                    (focus.app, focus.browser_url), (now_focus.app, now_focus.browser_url),
                )
                return
            # The post has changed since capture. Avoid calling out stale content.
            self.logger.info("event=feed_continued feed=%s", feed)
            message = continued_feed_reminder(feed)

        self._last_notify_mono = emit_mono
        with self._lock:
            self.history.reminder()
        self.logger.info(
            "event=toast_fired app=%r url=%r msg=%r",
            raw.frontmost_app, raw.browser_url[:80], message,
        )
        self._notify_cb(message, "Panopticon", "Focus check", "alert")
