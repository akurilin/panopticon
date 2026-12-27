"""Run a local router only for installations that opted in during setup."""

from __future__ import annotations

import re
import socket
import subprocess
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

from panopticon.config import Config, DEFAULT_LOG_DIR, PROJECT_ROOT

LOCAL_DIR = PROJECT_ROOT / ".llama"
PRESET = LOCAL_DIR / "models.ini"
SERVER = LOCAL_DIR / "llama-server"
LOCAL_MODEL = "panopticon"
STARTUP_TIMEOUT = 90
PROBE_INTERVAL = 0.25


def server_processes() -> dict[str, str]:
    # A router also runs llama-server children on ephemeral ports. Only offer parents.
    result = subprocess.run(
        ["/usr/sbin/lsof", "-nP", "-a", "-c", "llama-ser", "-iTCP", "-sTCP:LISTEN", "-FpRn"],
        capture_output=True,
        text=True,
    )
    parents = {}
    addresses = {}
    for line in result.stdout.splitlines():
        if line.startswith("p"):
            pid = line[1:]
        elif line.startswith("R"):
            parents[pid] = line[1:]
        elif match := re.fullmatch(r"n(127\.0\.0\.1|\[::1\]|\*):([0-9]+)", line):
            host = "127.0.0.1" if match[1] == "*" else match[1]
            addresses[pid] = f"http://{host}:{match[2]}"
    return {url: pid for pid, url in addresses.items() if parents.get(pid) not in parents}


def router_preset(url: str, servers: dict[str, str]) -> Path | None:
    """Only offer installation for the actual listening process and an absolute INI."""
    pid = servers.get(url.replace("://localhost:", "://127.0.0.1:"))
    if not pid:
        return None
    command = subprocess.run(
        ["/bin/ps", "-ww", "-p", pid, "-o", "command="], capture_output=True, text=True
    ).stdout.strip()
    match = re.search(r" --models-preset[ =](/.+?)(?= -|$)", command)
    return Path(match[1]).resolve() if match else None


def listening() -> bool:
    address = urlparse(Config.server_url)
    try:
        with socket.create_connection((address.hostname, address.port), timeout=1):
            return True
    except ConnectionRefusedError:
        return False


@contextmanager
def local_router(config: Config, *, wait: bool):
    # Shared servers always own their lifecycle, including while loading or busy.
    if (
        not SERVER.is_file()
        or config.server_url != Config.server_url
        or not PRESET.is_file()
        or listening()
    ):
        yield
        return

    address = urlparse(config.server_url)
    DEFAULT_LOG_DIR.mkdir(exist_ok=True)
    log = DEFAULT_LOG_DIR / "llama-server.log"
    with log.open("w") as output:
        process = subprocess.Popen(
            [
                str(SERVER),
                "--host",
                address.hostname,
                "--port",
                str(address.port),
                "--models-preset",
                str(PRESET),
                "--models-max",
                "1",
                "--models-autoload",
                "--offline",
                "--no-webui",
            ],
            stdout=output,
            stderr=subprocess.STDOUT,
        )
    try:
        # The menu bar already polls while loading. Only block command-line callers.
        if wait:
            deadline = time.monotonic() + STARTUP_TIMEOUT
            while not listening():
                if process.poll() is not None or time.monotonic() >= deadline:
                    raise RuntimeError(f"Could not start llama-server. See {log}")
                time.sleep(PROBE_INTERVAL)
        yield
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait()
