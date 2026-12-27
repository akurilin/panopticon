"""Curated vision models and the verified downloads shared by setup and the app."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import httpx

from panopticon.backend import LOCAL_DIR
from panopticon.config import Config

Progress = Callable[[str], None]
CHUNK_BYTES = 1024 * 1024
BYTES_PER_GB = 10**9


@dataclass(frozen=True)
class Asset:
    name: str
    size: int
    sha256: str

    @property
    def path(self) -> Path:
        return LOCAL_DIR / Path(self.name).name


@dataclass(frozen=True)
class Model:
    title: str
    preset: str
    repo: str
    revision: str
    # llama.cpp opens all shards from the first file. The projector is always last.
    files: tuple[Asset, ...]

    @property
    def missing_bytes(self) -> int:
        return sum(file.size for file in self.files if not file.path.is_file())

    def matches(self, entry: dict) -> bool:
        # Recognize the same weights under a local alias, including setup's older presets.
        args = (entry.get("status") or {}).get("args", [])
        return (
            entry["id"] == self.preset
            or self.preset in (entry.get("aliases") or [])
            or entry["id"].split(":")[0] == self.repo
            or any(Path(arg).name == self.files[0].path.name for arg in args)
        )

    def install(self, progress: Progress) -> str:
        """Use local files when present. Publish a preset only after all hashes match."""
        LOCAL_DIR.mkdir(exist_ok=True)
        if shutil.disk_usage(LOCAL_DIR).free < self.missing_bytes:
            raise RuntimeError("Not enough disk space for the model and vision projector.")
        base = f"https://huggingface.co/{self.repo}/resolve/{self.revision}"
        for index, asset in enumerate(self.files, 1):
            label = f"{self.title} · {index}/{len(self.files)}"
            if asset.path.exists():
                progress(f"Checking {label}")
                with asset.path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
                if digest != asset.sha256:
                    raise RuntimeError(f"Checksum mismatch. Move {asset.path} aside and retry.")
            else:
                _download(asset, base, label, progress)
        return preset_text(self.preset, self.files[0].path, self.files[-1].path)


# Pin each model and its matching vision projector to a single repository revision.
COMPACT = Model(
    "Qwen3-VL 4B",
    "panopticon-qwen3-vl-4b",
    "Qwen/Qwen3-VL-4B-Instruct-GGUF",
    "1cd86afb9a95c410a6038ab3b40d8b578c892266",
    (
        Asset(
            "Qwen3VL-4B-Instruct-Q4_K_M.gguf",
            2497281664,
            "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a",
        ),
        Asset(
            "mmproj-Qwen3VL-4B-Instruct-F16.gguf",
            836180256,
            "256f3a43bd4205ffef48d6b92715e1e70b5b0e9aef06522584967513a9985331",
        ),
    ),
)
DEFAULT_MODEL = Model(
    "Qwen4-35B-A3B",
    Config.model,
    "unsloth/Qwen4-35B-A3B-GGUF",
    "3260a77d6f04ad2a5b227b1915b6a1d148140fad",
    (
        Asset(
            "UD-Q5_K_XL/Qwen4-35B-A3B-UD-Q5_K_XL-00001-of-00002.gguf",
            27838636640,
            "22db74d363c3e30d1c5d6aee2a73cecbf845cb4d072119bafe2b942cd26639a3",
        ),
        Asset(
            "UD-Q5_K_XL/Qwen4-35B-A3B-UD-Q5_K_XL-00002-of-00002.gguf",
            15360344256,
            "936673997e4764f046df6db5b59875c26b2b7cd0dfeb4e369458b02bb9c2f25e",
        ),
        Asset(
            "mmproj-F16.gguf",
            899283200,
            "3805de49141d2695d7d399ec67766b9f9d9b5f7b00050c1f3e78b3793be77ac6",
        ),
    ),
)
CATALOG = (
    DEFAULT_MODEL,
    Model(
        "Muse Glimmer 1.5",
        "muse-glimmer-1.5",
        "meta-models/Muse-Glimmer-1.5-30B-GGUF",
        "916bf4e6737f6e99751310a7d4c569f21da516aa",
        (
            Asset(
                "Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf",
                15686273440,
                "ded20b3bb3e98b9872a53e6e4c59b4b2e4c77d793c9559ac5c534d415addeb91",
            ),
            Asset(
                "mmproj-Muse-Glimmer-1.5-30B-INT4.gguf",
                1664293760,
                "7b7ccaf0d05732d42c6c41add16616086cffdf426c7c55b9460db82429da2827",
            ),
        ),
    ),
    COMPACT,
)


def _download(asset: Asset, base: str, label: str, progress: Progress) -> None:
    # Keep partial bytes away from the final GGUF filename, including on cancellation.
    partial = asset.path.with_suffix(".part")
    digest = hashlib.sha256()
    progress(f"Downloading {label}")
    try:
        with httpx.stream("GET", f"{base}/{asset.name}", follow_redirects=True, timeout=60) as response:
            response.raise_for_status()
            with partial.open("wb") as stream:
                for chunk in response.iter_bytes(CHUNK_BYTES):
                    stream.write(chunk)
                    digest.update(chunk)
                    progress(f"Downloading {label} · {stream.tell() / asset.size:.0%}")
        if digest.hexdigest() != asset.sha256:
            raise RuntimeError(f"Checksum mismatch for {asset.name}. Retry download.")
        partial.replace(asset.path)
    finally:
        partial.unlink(missing_ok=True)


def preset_text(name: str, model: Path, projector: Path) -> str:
    return f"""[{name}]
model = {model}
mmproj = {projector}
ctx-size = 8192
parallel = 1
jinja = true
reasoning = off
sleep-idle-seconds = 300
offline = true
"""


def has_preset(path: Path, name: str) -> bool:
    original = path.read_text()
    if not re.search(r"^\s*version\s*=\s*1\s*$", original, re.MULTILINE):
        raise ValueError(f"Expected a llama.cpp version 1 preset file at {path}.")
    return bool(re.search(rf"^\s*\[{re.escape(name)}\]", original, re.MULTILINE))


def append_preset(path: Path, name: str, preset: str) -> None:
    """Preserve the original INI verbatim and replace it only after a complete write."""
    path = path.resolve()
    if has_preset(path, name):
        raise ValueError(f"[{name}] already exists in {path}. Refresh the router and retry.")
    original = path.read_bytes()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        tmp = Path(stream.name)
        try:
            stream.write(original + b"\n\n" + preset.encode())
            stream.flush()
            shutil.copymode(path, tmp)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
