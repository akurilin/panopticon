from __future__ import annotations

import argparse
import json
import sys
import time
from contextlib import ExitStack

from panopticon.backend import local_router
from panopticon.capture import capture_raw_screens, encode_capture
from panopticon.config import Config
from panopticon.judge import JudgeError, judge_snapshot
from panopticon.notify import send_cli_notification
from panopticon.policy import decide_notification
from panopticon.server import RouterClient, RouterState


def _run_once(config: Config, notify: bool) -> int:
    router = RouterClient(config)
    rstatus = router.status()
    if rstatus.state in (RouterState.OFFLINE, RouterState.MISSING):
        print(
            f"Local llama-server router at {config.server_url} is not ready: {rstatus.detail}",
            file=sys.stderr,
        )
        return 1

    raw = capture_raw_screens()
    if raw is None:
        print(
            "Screen capture failed. Grant Screen Recording permission in "
            "System Settings -> Privacy & Security -> Screen & System Audio Recording.",
            file=sys.stderr,
        )
        return 1

    encoded_images, encode_ms = encode_capture(
        raw,
        primary_max_dim=config.image_max_width,
        secondary_max_dim=config.secondary_image_max_width,
        jpeg_quality=config.jpeg_quality,
    )

    try:
        judgment = judge_snapshot(
            raw=raw,
            encoded_images=encoded_images,
            config=config,
            recent_observations=[],
        )
    except JudgeError as exc:
        print(f"Judgment failed: {exc}", file=sys.stderr)
        return 1

    # One-shot checks share the watcher's overrides and confidence threshold.
    decision = decide_notification(
        judgment, config.min_confidence, config.notify_cooldown_seconds, None, time.monotonic()
    )
    print(
        json.dumps(
            {
                "frontmost_app": raw.frontmost_app,
                "window_title": raw.window_title,
                "browser_url": raw.browser_url,
                "displays_captured": f"{len(raw.images)}/{raw.expected_displays}",
                "focused_display": raw.focused_display,
                "is_dictating": judgment.is_dictating,
                "waiting_on_active_work": judgment.waiting_on_active_work,
                "raw_status": judgment.raw_status,
                "audio_context": judgment.audio_context.value,
                "status": decision.verdict.value,
                "confidence": judgment.confidence,
                "activity": judgment.activity,
                "notification": decision.notification_message,
                "timings_ms": {
                    "capture": round(raw.capture_ms),
                    "encode": round(encode_ms),
                    "inference": round(judgment.infer_ms),
                },
                "tokens": {
                    "prompt": judgment.prompt_tokens,
                    "completion": judgment.completion_tokens,
                    "cached": judgment.cached_tokens,
                },
            },
            indent=2,
        )
    )
    if notify and decision.should_notify:
        send_cli_notification(
            message=decision.notification_message,
            title="Panopticon",
            subtitle="Focus check",
            sound=config.notification_sound or None,
        )
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(description="Panopticon local macOS focus watcher")
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single screen check in the terminal and print the JSON judgment.",
    )
    parser.add_argument(
        "--notify",
        action="store_true",
        help="With --once, also fire a macOS notification if distracted.",
    )
    parser.add_argument(
        "--set-context",
        type=str,
        default=None,
        help="Persist a new general context/goal to config.json and exit.",
    )
    args = parser.parse_args()

    try:
        config, mtime = Config.load_with_mtime()
    except Exception as exc:
        print(f"Invalid config.json ({Config.config_path()}): {exc}", file=sys.stderr)
        if not args.once and args.set_context is None:
            send_cli_notification(
                message=f"Could not load config.json: {exc}",
                title="Panopticon",
                subtitle="Config error",
                sound="Basso",
            )
        sys.exit(1)

    if args.set_context is not None:
        config.context = args.set_context.strip()
        config.save()
        print(f"Saved context to {config.config_path()}:\n{config.context}")
        return

    with ExitStack() as services:
        services.enter_context(local_router(config, wait=args.once))
        if args.once:
            sys.exit(_run_once(config, notify=args.notify))

        import rumps

        from panopticon.app import PanopticonApp

        # Cocoa can terminate the process without returning from the event loop.
        rumps.events.before_quit.register(services.close)
        PanopticonApp(config, config_mtime=mtime).run()


if __name__ == "__main__":
    main()
