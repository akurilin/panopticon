"""Main-thread menu for a single background discovery or model change."""

from __future__ import annotations

import logging
import threading

import AppKit
import httpx
import rumps
from PyObjCTools import AppHelper

from panopticon.catalog import BYTES_PER_GB, CATALOG, DEFAULT_MODEL, Model
from panopticon.models import Router, discover, switch_model
from panopticon.server import supports_vision
from panopticon.watcher import FocusWatcher

logger = logging.getLogger("panopticon")


class ModelMenu:
    def __init__(self, watcher: FocusWatcher) -> None:
        self.watcher = watcher
        self.router: Router | None = None
        self.menu = rumps.MenuItem("Model")
        self.status = rumps.MenuItem("Router")
        self.custom = rumps.MenuItem("Current model")
        self.rows = {model: rumps.MenuItem(model.title) for model in CATALOG}
        self.refresh = rumps.MenuItem("Refresh Models")
        self.cancel = rumps.MenuItem("Cancel Download", callback=self._cancel)
        self.menu.update(
            [self.status, None, self.custom, *self.rows.values(), None, self.cancel, self.refresh]
        )
        self.cancel.hidden = True
        self._cancelled = threading.Event()
        self._busy = False
        self._downloading = False
        self.progress = ""
        self._start()

    def _render(self) -> None:
        cfg = self.watcher.config
        current = cfg.model
        router = self.router
        if router and router.url == cfg.server_url.rstrip("/"):
            current = router.canonical(current)
        title = current
        self.custom.hidden = False
        self.custom.title = f"Current · {current}"
        self.custom.state = True
        for model, row in self.rows.items():
            row.hidden = router is None
            if not router:
                continue
            entry = router.find(model, current)
            enabled = not self._busy
            selected = bool(
                entry and entry["id"] == current and router.url == cfg.server_url.rstrip("/")
            )
            if selected:
                self.custom.hidden = True
                title = model.title
            if entry:
                label = "Default" if model == DEFAULT_MODEL else "Installed"
                if not supports_vision(entry):
                    label = "No vision projector"
                    enabled = False
            elif router.preset:
                size = model.missing_bytes
                label = f"Download {size / BYTES_PER_GB:.1f} GB…" if size else "Register…"
            else:
                label = "Needs a preset file"
                enabled = False
            row.title = f"{model.title}  ·  {label}"
            row.state = selected
            row.set_callback((lambda _, choice=model: self._choose(choice)) if enabled else None)
        self.menu.title = f"Model: {title}"
        self.refresh.set_callback(None if self._busy else self._start)
        self._selection = cfg.server_url, cfg.model

    def tick(self, detail: str, watching: bool) -> None:
        cfg = self.watcher.config
        if self._busy:
            self.cancel.hidden = not self._downloading or self._cancelled.is_set()
            self.status.title = self.progress
            self.menu.title = self.progress
        elif self._selection != (cfg.server_url, cfg.model):
            self._start()
        elif self.router:
            self.status.title = (
                self.router.url
                if (self.router.url != cfg.server_url.rstrip("/") or not watching)
                else detail
            )

    def _choose(self, model: Model) -> None:
        if self._busy or not self.router:
            return
        cfg = self.watcher.config
        router = self.router
        install = not router.find(model, cfg.model)
        different = router.url != cfg.server_url.rstrip("/")
        size = model.missing_bytes if install else 0
        if install or different:
            message = f"Use {router.url} for local screen checks?"
            if install:
                if size:
                    message += (
                        f"\n\nDownload {size / BYTES_PER_GB:.1f} GB from Hugging Face ({model.repo})."
                    )
                message += (
                    f"\n\nAdd [{model.preset}] to {router.preset} and refresh the router. "
                    "This also applies any pending changes to other presets."
                )
            AppKit.NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
            if not rumps.alert(
                f"Use {model.title}?",
                message,
                ok="Download & Switch" if size else "Switch",
                cancel=True,
            ):
                return
        self._start(model=model)

    def _cancel(self, _sender) -> None:
        if self._downloading:
            self._cancelled.set()
        self.cancel.hidden = True

    def _progress(self, text: str, *, downloading: bool = False) -> None:
        self._downloading = downloading
        if self._cancelled.is_set():
            raise InterruptedError("Download cancelled.")
        self.progress = text

    def _start(self, _sender=None, *, model: Model | None = None) -> None:
        if self._busy:
            return
        self._busy = True
        self._cancelled.clear()
        self.progress = f"Preparing {model.title}…" if model else "Finding llama.cpp…"
        self._render()
        self.status.title = self.progress
        threading.Thread(target=self._run, args=(model,), name="panopticon-model", daemon=True).start()

    def _run(self, model: Model | None) -> None:
        # Progress is sampled by the existing UI timer. Only completion needs a callback.
        error = ""
        router = None
        try:
            if model and self.router:
                switch_model(
                    self.router,
                    model,
                    self.watcher,
                    self._progress,
                    lambda text: self._progress(text, downloading=True),
                )
        except InterruptedError:
            pass
        except Exception as exc:
            logger.warning(
                "event=model_switch_failed model=%s error=%s",
                model.title if model else "",
                type(exc).__name__,
            )
            error = (
                str(exc)
                if not isinstance(exc, httpx.HTTPError)
                else "Connection failed. Check the router or download and retry."
            )
        try:
            router = discover(self.watcher.config.server_url)
            status = router.url
        except Exception as exc:
            status = str(exc)[:80]
        AppHelper.callAfter(self._finished, router, status, error)

    def _finished(self, router: Router | None, status: str, error: str) -> None:
        self.router = router
        self._busy = False
        self._downloading = False
        self.cancel.hidden = True
        self._render()
        self.status.title = status
        if error:
            rumps.alert("Model change failed", error, ok="OK")
