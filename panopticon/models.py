"""Discover a local llama.cpp router and switch a curated vision preset."""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path

import httpx
from PIL import Image

from panopticon.backend import STARTUP_TIMEOUT, router_preset, server_processes
from panopticon.capture import Fingerprints, RawScreenCapture, encode_capture
from panopticon.catalog import Model, Progress, append_preset, has_preset
from panopticon.config import Config
from panopticon.judge import judge_snapshot
from panopticon.server import list_models, supports_vision
from panopticon.watcher import FocusWatcher

PROBE_TIMEOUT = 3
POLL_SECONDS = 0.5
LOAD_PATH = "/models/load"
RESIDENT = {"loading", "loaded", "sleeping"}
logger = logging.getLogger("panopticon")


def _state(entry: dict) -> str:
    return entry.get("status", {}).get("value", "unloaded")


def _matches(entry: dict, name: str) -> bool:
    return name == entry["id"] or name in (entry.get("aliases") or [])


@dataclass
class Router:
    url: str
    entries: list[dict]
    preset: Path | None

    def find(self, model: Model, current: str) -> dict | None:
        # Prefer the user's selection, then the dedicated preset over a duplicate cache entry.
        matches = [entry for entry in self.entries if model.matches(entry)]
        return max(
            matches, key=lambda e: (_matches(e, current), _matches(e, model.preset)), default=None
        )

    def canonical(self, name: str) -> str:
        return next((e["id"] for e in self.entries if _matches(e, name)), name)


def discover(url: str) -> Router:
    """Probe only loopback llama.cpp listeners. A different server requires explicit selection."""
    servers = server_processes()
    url = url.rstrip("/")
    try:
        props = httpx.get(f"{url}/props", timeout=PROBE_TIMEOUT, trust_env=False)
    except httpx.ConnectError:
        if len(servers) != 1:
            raise RuntimeError("Start your local llama.cpp router, then refresh models.")
        url = next(iter(servers))
        props = httpx.get(f"{url}/props", timeout=PROBE_TIMEOUT, trust_env=False)
    if not props.is_success or props.json().get("role") != "router":
        raise RuntimeError("Switching requires llama.cpp in router mode.")
    with httpx.Client(base_url=url, trust_env=False) as client:
        entries = list_models(client)
    path = router_preset(url, servers)
    if (
        not path
        or not path.is_file()
        or not os.access(path, os.W_OK)
        or not os.access(path.parent, os.W_OK)
    ):
        path = None
    return Router(url, entries, path)


def _check_busy(entries: list[dict], previous: str, target: str) -> None:
    for entry in entries:
        if entry["id"] not in (previous, target) and _state(entry) in {"loading", "loaded"}:
            raise RuntimeError(f"Router busy with {entry['id']}. Retry when it is idle.")


def _load(client: httpx.Client, name: str, previous: str, progress: Progress) -> None:
    # Let llama.cpp select an idle victim. An explicit unload could interrupt another client.
    deadline = time.monotonic() + STARTUP_TIMEOUT
    requested = False
    progress(f"Loading {name}…")
    while time.monotonic() < deadline:
        entries = list_models(client)
        _check_busy(entries, previous, name)
        entry = next((m for m in entries if m["id"] == name), None)
        if not entry or not supports_vision(entry):
            raise RuntimeError(f"{name} is missing or has no vision projector. Refresh models.")
        state = _state(entry)
        if state in {"loaded", "sleeping"}:
            return  # The validation request wakes a sleeping model.
        if state == "unloaded":
            if requested:
                raise RuntimeError(f"{name} could not load. Check llama-server logs.")
            response = client.post(LOAD_PATH, json={"model": name}, timeout=STARTUP_TIMEOUT)
            if not response.is_success:
                raise RuntimeError("Router busy or unable to load this model. Retry when idle.")
            requested = True
        elif state == "loading":
            requested = True
        else:
            raise RuntimeError(f"{name} is {state}. Refresh models and retry.")
        time.sleep(POLL_SECONDS)
    raise RuntimeError(f"Timed out loading {name}.")


def _validate(client: httpx.Client, name: str, url: str) -> None:
    # Exercise the real vision + structured response path without sending a screen or personal goal.
    sample = RawScreenCapture(
        images=[(1, Image.new("RGB", (256, 256), "navy"))],
        fingerprints=Fingerprints(),
        frontmost_app="Preview",
        window_title="Color sample",
        browser_url="",
        browser_title="",
        focused_display=1,
        expected_displays=1,
        capture_ms=0,
    )
    config = Config(server_url=url, model=name, context="Reviewing a color sample.")
    images, _ = encode_capture(sample)
    judge_snapshot(sample, images, config, [], client=client, autoload=False, save_images=False)


def switch_model(
    router: Router,
    model: Model,
    watcher: FocusWatcher,
    progress: Progress,
    download_progress: Progress | None = None,
) -> None:
    """Download first. Only hold screen checks while the router is actually switching."""
    original = Config.load()
    same_server = router.url == original.server_url.rstrip("/")
    previous = router.canonical(original.model) if same_server else ""
    entry = router.find(model, original.model)
    name = entry["id"] if entry else model.preset
    path = router.preset
    preset = None
    if not entry:
        if not path or has_preset(path, name):
            raise RuntimeError("Preset unavailable. Check the router INI and refresh models.")
        preset = model.install(download_progress or progress)

    progress("Finishing current check…")
    with (
        watcher.switching_model(),
        httpx.Client(base_url=router.url, timeout=STARTUP_TIMEOUT, trust_env=False) as client,
    ):
        if preset and path:
            _check_busy(list_models(client), previous, name)
            if router_preset(router.url, server_processes()) != path:
                raise RuntimeError("The router changed. Refresh models and retry.")
            progress("Registering preset…")
            append_preset(path, name, preset)
            try:
                refreshed = list_models(client, reload=True)
            except (httpx.HTTPError, ValueError):
                refreshed = []
            if not any(m["id"] == name for m in refreshed):
                raise RuntimeError("Preset saved. Restart llama.cpp and refresh models to use it.")
        try:
            _load(client, name, previous, progress)
            progress("Checking vision and JSON…")
            _validate(client, name, router.url)
            watcher.save_model(original, router.url, name)
        except Exception:
            # The watcher defers to resident models. Recover once if our rejected model blocks it.
            if previous and previous != name:
                _recover(client, previous, name)
            raise


def _recover(client: httpx.Client, previous: str, rejected: str) -> None:
    try:
        entries = list_models(client)
        resident = [m["id"] for m in entries if _state(m) in RESIDENT]
        if resident == [rejected] and any(m["id"] == previous for m in entries):
            client.post(LOAD_PATH, json={"model": previous}).raise_for_status()
    except (httpx.HTTPError, ValueError):
        logger.warning("event=model_restore_failed model=%s", previous, exc_info=True)
        raise RuntimeError(
            "Could not restore the previous model. Select it again when the router is idle."
        ) from None
