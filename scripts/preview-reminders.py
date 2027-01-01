"""Compare Panopticon's notification instructions, examples and actual reminders."""

import argparse
from dataclasses import replace

from panopticon import prompts


def show(label: str, message: str) -> None:
    words = len(message.split())
    flag = " over limit" if words > prompts.NOTIFICATION_MAX_WORDS else ""
    print(f"{label:<16} {words:>2} words{flag}   {message}")


def preview_model() -> None:
    """Run the normal judgment path using only the README image and sample goals."""
    from PIL import Image

    from panopticon.capture import Fingerprints, RawScreenCapture, encode_capture
    from panopticon.config import Config, PROJECT_ROOT
    from panopticon.judge import judge_snapshot
    from panopticon.server import RouterClient, RouterState

    config = Config.load()
    router = RouterClient(config).status()
    if router.state not in (RouterState.READY, RouterState.IDLE_READY):
        raise SystemExit(router.detail)

    with Image.open(PROJECT_ROOT / "docs/panopticon-demo.png") as demo:
        sample = RawScreenCapture(
            images=[(1, demo.convert("RGB"))], fingerprints=Fingerprints(),
            frontmost_app="Safari", window_title="Home / X", browser_url="https://x.com/home",
            browser_title="Home / X", focused_display=1, expected_displays=1, capture_ms=0,
        )
    images, _ = encode_capture(sample, config.image_max_width, jpeg_quality=config.jpeg_quality)
    print(f"\nREADME screenshot · {config.model}")
    for goal in ("Fix a compiler error.", "Write the quarterly budget."):
        print(goal, flush=True)
        result = judge_snapshot(sample, images, replace(config, context=goal), [], save_images=False)
        show(result.status, result.notification)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Also send the README screenshot to the local model.")
    args = parser.parse_args()

    print(prompts.NOTIFICATION_STYLE)
    print()
    for example in prompts.NOTIFICATION_EXAMPLES:
        show("Prompt example", example)
    print()
    show("Phone", prompts.PHONE_REMINDER)
    show("Conversation", prompts.SPEECH_REMINDER)
    show("Dictation", prompts.DICTATION_REMINDER)
    show("Continued feed", prompts.continued_feed_reminder("Reddit"))
    show("Fallback", prompts.fallback_reminder("Social feed"))
    if args.live:
        preview_model()
