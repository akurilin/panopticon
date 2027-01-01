from __future__ import annotations

import json
import math
import re
import time
from dataclasses import dataclass, replace
from http import HTTPStatus

import httpx

from panopticon.capture import RawScreenCapture, encode_dictation_detail
from panopticon.config import Config
from panopticon.diagnostics import save_check
from panopticon.prompts import (
    AudioContext,
    DICTATION_REMINDER,
    PHONE_REMINDER,
    SOCIAL_ACTIVITY,
    SPEECH_LABELS,
    SPEECH_REMINDER,
    build_request,
    fallback_reminder,
)
from panopticon.speech import Transcript

_MIN_CONVERSATION_SECONDS = 10
_JSON_BLOCK_RE = re.compile(r"\{.*\}", re.DOTALL)
_VALID_STATUSES = {"productive", "distracted", "uncertain"}


@dataclass(frozen=True)
class Judgment:
    status: str  # "productive" | "distracted" | "uncertain"
    confidence: float
    activity: str
    notification: str
    waiting_on_active_work: bool = False
    is_dictating: bool = False
    raw_status: str = ""
    audio_context: AudioContext = AudioContext.NONE
    is_messaging: bool = False
    is_whiteboarding: bool = False
    is_office_work: bool = False
    is_using_phone: bool = False
    off_topic_conversation: bool = False
    infer_ms: float = 0.0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    reasoning_chars: int = 0
    finish_reason: str = ""


class JudgeError(RuntimeError):
    """Raised when the local model server returns an HTTP error or malformed judgment."""


def _parse_json_content(raw: str) -> dict:
    text = raw.strip()
    if not text:
        raise JudgeError("Empty model response content")
    try:
        parsed = json.loads(text)
    except json.JSONDecodeError:
        match = _JSON_BLOCK_RE.search(text)
        if not match:
            raise JudgeError(f"Model returned non-JSON content: {text[:160]!r}")
        parsed = json.loads(match.group(0))
    if not isinstance(parsed, dict):
        raise JudgeError(f"Expected JSON object, got {type(parsed).__name__}")
    return parsed


def _validate_judgment_dict(parsed: dict, fallback_app: str) -> Judgment:
    status = parsed.get("status")
    if not isinstance(status, str) or status.strip().lower() not in _VALID_STATUSES:
        raise JudgeError(f"Invalid status field: {status!r}")
    status = status.strip().lower()

    try:
        audio = AudioContext(parsed.get("audio_context", AudioContext.NONE))
    except ValueError as exc:
        raise JudgeError(f"Invalid audio_context field: {parsed['audio_context']!r}") from exc

    is_dictating = parsed.get("is_dictating", False)
    if not isinstance(is_dictating, bool):
        raise JudgeError(f"Invalid is_dictating field: {is_dictating!r}")

    is_messaging = parsed.get("is_messaging", False)
    if not isinstance(is_messaging, bool):
        raise JudgeError(f"Invalid is_messaging field: {is_messaging!r}")

    is_whiteboarding = parsed.get("is_whiteboarding", False)
    if not isinstance(is_whiteboarding, bool):
        raise JudgeError(f"Invalid is_whiteboarding field: {is_whiteboarding!r}")

    is_office_work = parsed.get("is_office_work", False)
    if not isinstance(is_office_work, bool):
        raise JudgeError(f"Invalid is_office_work field: {is_office_work!r}")

    raw_waiting = parsed.get("waiting_on_active_work", False)
    if not isinstance(raw_waiting, bool):
        raise JudgeError(f"Invalid waiting_on_active_work field: {raw_waiting!r}")

    raw_conf = parsed.get("confidence")
    if isinstance(raw_conf, bool) or not isinstance(raw_conf, (int, float)):
        raise JudgeError(f"Invalid confidence field: {raw_conf!r}")
    confidence = float(raw_conf)
    if not math.isfinite(confidence) or not (0.0 <= confidence <= 1.0):
        raise JudgeError(f"Out-of-range or non-finite confidence: {confidence!r}")

    raw_activity = parsed.get("activity")
    if not isinstance(raw_activity, str):
        raise JudgeError(f"Invalid activity field: {raw_activity!r}")
    activity = raw_activity.strip() or f"Using {fallback_app}"

    raw_notify = parsed.get("notification", "")
    if not isinstance(raw_notify, str):
        raise JudgeError(f"Invalid notification field: {raw_notify!r}")

    # Audio alone is neutral. Mixed audio never changes the independent verdict.
    raw_status = status
    if is_dictating or is_messaging or is_whiteboarding or is_office_work:
        status = "productive"
    elif audio == AudioContext.AUDIO_ONLY and not raw_waiting:
        status = "uncertain"
        activity = "Audio"

    if is_messaging:
        activity = SOCIAL_ACTIVITY
    elif is_dictating:
        activity = "Dictating"

    notification = ""
    if status == "distracted":
        notification = raw_notify.strip() or fallback_reminder(activity)

    return Judgment(
        status=status,
        confidence=confidence,
        activity=activity,
        notification=notification,
        waiting_on_active_work=raw_waiting and not is_dictating,
        is_dictating=is_dictating,
        raw_status=raw_status,
        audio_context=audio,
        is_messaging=is_messaging,
        is_whiteboarding=is_whiteboarding,
        is_office_work=is_office_work,
    )


def judge_snapshot(
    raw: RawScreenCapture,
    encoded_images: list[tuple[int, str]],
    config: Config,
    recent_observations: list[str],
    client: httpx.Client | None = None,
    *,
    autoload: bool = True,
    display_diffs: dict[int, float] | None = None,
    save_images: bool = True,
    camera_image: str | None = None,
    transcript: Transcript | None = None,
) -> Judgment:
    """Send encoded screenshot(s) + goal to local llama-server and strictly validate the JSON result."""
    # Archive only display images, before adding private camera and speech inputs.
    detail = encode_dictation_detail(raw, config.jpeg_quality)
    if save_images:
        save_check(encoded_images, detail)
    payload = build_request(
        raw, encoded_images, config, recent_observations, detail=detail,
        display_diffs=display_diffs, camera_image=camera_image, transcript=transcript,
    )

    url = f"{config.server_url.rstrip('/')}/v1/chat/completions"
    if not autoload:
        url += "?autoload=false"

    owns_client = client is None
    http_client = client or httpx.Client(timeout=90.0, trust_env=False)
    t0 = time.monotonic()
    try:
        resp = http_client.post(url, json=payload)
        if resp.status_code >= HTTPStatus.BAD_REQUEST:
            body_preview = "Focus check failed" if camera_image or transcript else resp.text[:300].replace("\n", " ")
            raise JudgeError(f"HTTP {resp.status_code} from {url}: {body_preview}")
        data = resp.json()
    finally:
        if owns_client:
            http_client.close()
    infer_ms = (time.monotonic() - t0) * 1000.0

    choice = data["choices"][0]
    finish_reason = str(choice.get("finish_reason") or "")
    msg = choice.get("message") or {}
    raw_content = msg.get("content") or ""
    reasoning_chars = len(msg.get("reasoning_content") or "")

    try:
        parsed = _parse_json_content(raw_content)
        if transcript:
            if parsed.get("activity") not in SPEECH_LABELS:
                parsed["activity"] = "Uncertain"
            parsed["notification"] = ""
        judgment = _validate_judgment_dict(parsed, raw.frontmost_app)
        # Dictation protects the screen verdict. Only independent evidence from
        # this check can override it. Preserve active waits even during dictation.
        phone_confidence = parsed.get("phone_confidence")
        speech_confidence = parsed.get("speech_confidence")
        if (
            camera_image and parsed.get("is_using_phone") is True
            and type(phone_confidence) in (float, int)
            and config.min_confidence <= phone_confidence <= 1.0
        ):
            judgment = replace(
                judgment, is_using_phone=True, status="distracted", confidence=phone_confidence,
                activity="Using phone", notification=PHONE_REMINDER, waiting_on_active_work=False,
            )
        elif (
            transcript and transcript.spoken_seconds >= _MIN_CONVERSATION_SECONDS
            and not parsed.get("waiting_on_active_work")
            and parsed.get("off_topic_conversation") is True
            and type(speech_confidence) in (float, int)
            and config.min_confidence <= speech_confidence <= 1.0
        ):
            judgment = replace(
                judgment, off_topic_conversation=True, status="distracted", confidence=speech_confidence,
                activity="Off-topic dictation" if judgment.is_dictating else "Off-topic conversation",
                notification=DICTATION_REMINDER if judgment.is_dictating else SPEECH_REMINDER,
            )
    except (JudgeError, ValueError) as exc:
        if transcript:
            raise JudgeError("Invalid response to speech check") from None
        raise JudgeError(f"{exc} (finish_reason={finish_reason!r})") from exc

    usage = data.get("usage") or {}
    cached_tokens = int((usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0))

    return replace(
        judgment,
        infer_ms=infer_ms,
        prompt_tokens=int(usage.get("prompt_tokens", 0)),
        completion_tokens=int(usage.get("completion_tokens", 0)),
        cached_tokens=cached_tokens,
        reasoning_chars=reasoning_chars,
        finish_reason=finish_reason,
    )
