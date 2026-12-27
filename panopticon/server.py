from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from http import HTTPStatus

import httpx

from panopticon.config import Config


def list_models(client: httpx.Client, *, reload: bool = False) -> list[dict]:
    response = client.get("/models?reload=1" if reload else "/v1/models", timeout=10)
    response.raise_for_status()
    payload = response.json()
    models = payload.get("data") if isinstance(payload, dict) else None
    if not isinstance(models, list) or any(
        not isinstance(m, dict) or not m.get("id") or m.get("owned_by") != "llamacpp" for m in models
    ):
        raise ValueError("This endpoint does not advertise llama.cpp models.")
    return models


def supports_vision(model: dict, *, explicit: bool = False) -> bool:
    # Older builds expose only the projector argument or require an explicit ID.
    inputs = (model.get("architecture") or {}).get("input_modalities")
    if inputs:
        return "image" in inputs
    return explicit or "--mmproj" in (model.get("status") or {}).get("args", [])


class RouterState(str, Enum):
    READY = "ready"            # target model is loaded (or non-router server healthy)
    IDLE_READY = "idle_ready"  # router online, no model currently loaded (safe to autoload)
    LOADING = "loading"        # target model is currently loading
    BUSY = "busy"              # another model is loaded/loading on the shared router
    MISSING = "missing"        # configured model not present in router /v1/models
    OFFLINE = "offline"        # server unreachable


@dataclass(frozen=True)
class RouterStatus:
    state: RouterState
    loaded_models: tuple[str, ...] = field(default_factory=tuple)
    detail: str = ""


class RouterClient:
    """Inspects local llama-server router residency so Panopticon never evicts active models."""

    def __init__(self, config: Config) -> None:
        self.config = config

    def status(self, client: httpx.Client | None = None) -> RouterStatus:
        base = self.config.server_url.rstrip("/")
        target = self.config.model

        owns = client is None
        http = client or httpx.Client(timeout=2.5, trust_env=False)
        try:
            resp = http.get(f"{base}/v1/models", timeout=2.5)
            if resp.status_code == HTTPStatus.SERVICE_UNAVAILABLE:
                return RouterStatus(RouterState.LOADING, detail="Model loading...")
            if resp.status_code != HTTPStatus.OK:
                return RouterStatus(RouterState.OFFLINE, detail=f"Router HTTP {resp.status_code}")

            payload = resp.json()
            models = payload.get("data", [])
            if not isinstance(models, list):
                return RouterStatus(RouterState.READY, detail=f"Ready ({target})")

            # Detect router-mode entries (which include per-model `status.value`)
            has_router_status = any(isinstance(m.get("status"), dict) for m in models)
            if not has_router_status:
                # Single-model llama-server without router mode
                return RouterStatus(RouterState.READY, loaded_models=(target,), detail=f"Ready ({target})")

            target_state: str | None = None
            loaded_others: list[str] = []
            loading_others: list[str] = []

            for m in models:
                mid = str(m.get("id", ""))
                aliases = [str(a) for a in (m.get("aliases") or [])]
                st = str((m.get("status") or {}).get("value", "unloaded")).lower()
                is_target = mid == target or target in aliases
                if is_target:
                    target_state = st
                elif st == "loaded":
                    loaded_others.append(mid)
                elif st == "loading":
                    loading_others.append(mid)

            if target_state is None:
                return RouterStatus(
                    RouterState.MISSING,
                    loaded_models=tuple(loaded_others),
                    detail=f"Model '{target}' not found on router",
                )

            if target_state == "loaded":
                return RouterStatus(
                    RouterState.READY,
                    loaded_models=(target, *loaded_others),
                    detail=f"Loaded ({target})",
                )

            if target_state == "loading":
                return RouterStatus(
                    RouterState.LOADING,
                    loaded_models=tuple(loaded_others),
                    detail=f"Loading {target}...",
                )

            # Target is unloaded: check if another model occupies the router
            active_others = loaded_others + loading_others
            if active_others:
                other = active_others[0]
                return RouterStatus(
                    RouterState.BUSY,
                    loaded_models=tuple(active_others),
                    detail=f"Deferred ({other} active on router)",
                )

            return RouterStatus(
                RouterState.IDLE_READY,
                detail=f"Ready to autoload ({target})",
            )
        except Exception:
            return RouterStatus(
                RouterState.OFFLINE,
                detail=f"Offline ({self.config.server_url})",
            )
        finally:
            if owns:
                http.close()
