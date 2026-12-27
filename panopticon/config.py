from __future__ import annotations

import json
import os
import tempfile
from dataclasses import asdict, dataclass
from pathlib import Path
from urllib.parse import urlparse

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config.json"
DEFAULT_LOG_DIR = PROJECT_ROOT / "logs"

DEFAULT_CONTEXT = (
    "Help me stay focused on software engineering and everyday work. "
    "Coding, code review, debugging, email, team communication, office tasks, "
    "planning, learning and research are productive. Nudge me when I'm scrolling "
    "social feeds, browsing unrelated news or gossip, watching entertainment, "
    "or otherwise clearly drifting off task. Judge what I'm doing, not the site. "
    "A tutorial or a discussion that helps solve a problem is fine. "
    "If the purpose is unclear, give me the benefit of the doubt."
)

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}


@dataclass
class Config:
    context: str = DEFAULT_CONTEXT
    server_url: str = "http://127.0.0.1:8080"
    model: str = "panopticon-qwen4"
    fast_poll_seconds: int = 3
    interval_seconds: int = 30
    steady_productive_seconds: int = 120
    steady_distracted_seconds: int = 60
    idle_threshold_seconds: int = 60
    notify_cooldown_seconds: int = 60
    min_confidence: float = 0.75
    image_max_width: int = 1280
    secondary_image_max_width: int = 768
    jpeg_quality: int = 75
    diff_threshold: float = 10.0
    secondary_diff_threshold: float = 5.0
    notification_sound: str = "Glass"

    def __post_init__(self) -> None:
        self.validate()

    def validate(self) -> None:
        if not isinstance(self.context, str):
            raise ValueError("context must be a string")
        if not isinstance(self.model, str) or not self.model.strip():
            raise ValueError("model must be a non-empty string")

        parsed = urlparse(self.server_url)
        if parsed.scheme not in ("http", "https") or (parsed.hostname or "").lower() not in _LOOPBACK_HOSTS:
            raise ValueError(
                f"server_url must target loopback (127.0.0.1, localhost, or ::1), got {self.server_url!r}"
            )

        if not isinstance(self.fast_poll_seconds, (int, float)) or self.fast_poll_seconds < 1:
            raise ValueError("fast_poll_seconds must be >= 1")
        self.fast_poll_seconds = int(self.fast_poll_seconds)

        if not isinstance(self.interval_seconds, (int, float)) or self.interval_seconds < 2:
            raise ValueError("interval_seconds must be >= 2")
        self.interval_seconds = int(self.interval_seconds)

        if not isinstance(self.steady_productive_seconds, (int, float)) or self.steady_productive_seconds < 10:
            raise ValueError("steady_productive_seconds must be >= 10")
        self.steady_productive_seconds = int(self.steady_productive_seconds)

        if not isinstance(self.steady_distracted_seconds, (int, float)) or self.steady_distracted_seconds < 5:
            raise ValueError("steady_distracted_seconds must be >= 5")
        self.steady_distracted_seconds = int(self.steady_distracted_seconds)

        if not isinstance(self.idle_threshold_seconds, (int, float)) or self.idle_threshold_seconds < 5:
            raise ValueError("idle_threshold_seconds must be >= 5")
        self.idle_threshold_seconds = int(self.idle_threshold_seconds)

        if not isinstance(self.notify_cooldown_seconds, (int, float)) or self.notify_cooldown_seconds < 0:
            raise ValueError("notify_cooldown_seconds must be >= 0")
        self.notify_cooldown_seconds = int(self.notify_cooldown_seconds)

        if not isinstance(self.min_confidence, (int, float)) or not (0.0 < float(self.min_confidence) <= 1.0):
            raise ValueError("min_confidence must be in (0.0, 1.0]")
        self.min_confidence = float(self.min_confidence)

        for field_name in ("image_max_width", "secondary_image_max_width"):
            val = getattr(self, field_name)
            if not isinstance(val, int) or val < 256:
                raise ValueError(f"{field_name} must be an integer >= 256")

        if not isinstance(self.jpeg_quality, int) or not (10 <= self.jpeg_quality <= 95):
            raise ValueError("jpeg_quality must be an integer in [10, 95]")

        if not isinstance(self.diff_threshold, (int, float)) or self.diff_threshold < 0:
            raise ValueError("diff_threshold must be >= 0")
        self.diff_threshold = float(self.diff_threshold)

        if not isinstance(self.secondary_diff_threshold, (int, float)) or self.secondary_diff_threshold < 0:
            raise ValueError("secondary_diff_threshold must be >= 0")
        self.secondary_diff_threshold = float(self.secondary_diff_threshold)

    @classmethod
    def config_path(cls) -> Path:
        env_path = os.environ.get("PANOPTICON_CONFIG")
        return Path(env_path).expanduser() if env_path else DEFAULT_CONFIG_PATH

    @classmethod
    def load(cls, path: Path | None = None) -> Config:
        target = path or cls.config_path()
        if not target.exists():
            cfg = cls()
            cfg.save(target)
            return cfg
        raw = json.loads(target.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise ValueError(f"{target} must contain a JSON object")
        valid_fields = set(cls.__dataclass_fields__.keys())
        filtered = {k: v for k, v in raw.items() if k in valid_fields}
        return cls(**filtered)

    @classmethod
    def load_with_mtime(cls, path: Path | None = None) -> tuple[Config, float]:
        target = path or cls.config_path()
        cfg = cls.load(target)
        mtime = target.stat().st_mtime if target.exists() else 0.0
        return cfg, mtime

    def save(self, path: Path | None = None) -> float:
        """Atomically persist config using a unique temp file and return the new mtime."""
        self.validate()
        target = path or self.config_path()
        save_json(target, asdict(self))
        return target.stat().st_mtime


def save_json(target: Path, data: dict) -> None:
    """Replace settings or watcher state only after the complete file is written."""
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{target.name}_", suffix=".tmp", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(data, indent=2) + "\n")
        os.replace(tmp_name, target)
    except Exception:
        Path(tmp_name).unlink(missing_ok=True)
        raise
