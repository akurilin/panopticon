"""Build Panopticon and connect it to a local, image-capable llama.cpp model."""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

import httpx

from panopticon.backend import (
    LOCAL_DIR,
    LOCAL_MODEL,
    PRESET,
    SERVER,
    listening,
    local_router,
    server_processes,
)
from panopticon.catalog import (
    BYTES_PER_GB,
    COMPACT,
    DEFAULT_MODEL,
    append_preset,
    has_preset,
    preset_text,
)
from panopticon.config import Config
from panopticon.server import list_models, supports_vision

DISCOVERY_TIMEOUT = 5
PRESET_HELP = "To add vision to an existing router, run ./setup --preset-file /path/to/models.ini."


def confirm(question: str) -> None:
    if not sys.stdin.isatty() or input(f"{question} [y/N] ").lower() not in ("y", "yes"):
        raise SystemExit("Setup cancelled.")


def select_model(url: str, requested: str | None) -> str:
    # Read metadata only. A test completion could evict someone else's active model.
    with httpx.Client(base_url=url, timeout=DISCOVERY_TIMEOUT, trust_env=False) as client:
        models = list_models(client)

    choices = []
    for model in models:
        name = model["id"]
        matches = requested == name or requested in (model.get("aliases") or [])
        if requested and not matches:
            continue
        if supports_vision(model, explicit=bool(requested)):
            choices.append(name)

    if not choices:
        ids = ", ".join(m["id"] for m in models) or "none"
        raise SystemExit(
            f"No matching vision model at {url}. Available IDs: {ids}.\n"
            "For older servers without modality metadata, specify --model ID.\n" + PRESET_HELP
        )
    if Config.model in choices:
        return Config.model
    for entry in models:
        if entry["id"] in choices and DEFAULT_MODEL.matches(entry):
            return entry["id"]
    for preferred in (LOCAL_MODEL, COMPACT.preset):
        if preferred in choices:
            return preferred
    if len(choices) == 1:
        return choices[0]
    print("Available vision models:")
    for index, name in enumerate(choices, 1):
        print(f"  {index}. {name}")
    if sys.stdin.isatty():
        value = input("Choose a model number: ")
        if value.isdecimal() and 1 <= int(value) <= len(choices):
            return choices[int(value) - 1]
    raise SystemExit("Rerun ./setup --model ID to choose a vision model.")


def make_preset(args: argparse.Namespace) -> str:
    if args.gguf:
        model, projector = args.gguf.resolve(), args.mmproj.resolve()
        for path in (model, projector):
            if not path.is_file():
                raise SystemExit(f"File not found: {path}")
        return preset_text(LOCAL_MODEL, model, projector)
    choice = COMPACT if args.compact else DEFAULT_MODEL
    if choice.missing_bytes:
        if not args.compact:
            print("Qwen4 is the default. For a smaller download, rerun with --compact (3.3 GB).")
        size = choice.missing_bytes / BYTES_PER_GB
        confirm(f"Download {choice.title} and its vision projector ({size:.1f} GB) from Hugging Face?")
    result = choice.install(lambda status: print(status, end="\r", flush=True))
    print()
    return result


def extend_router(path: Path, args: argparse.Namespace) -> None:
    name = LOCAL_MODEL if args.gguf else (COMPACT if args.compact else DEFAULT_MODEL).preset
    if has_preset(path, name):
        print(f"[{name}] already exists in {path}. Left it unchanged.")
        return
    preset = make_preset(args)
    print(preset)
    confirm(f"Append this preset to {path}?")
    append_preset(path, name, preset)
    print("Restart your router when convenient, then run ./setup again.")


def prepare_local(args: argparse.Namespace) -> None:
    if PRESET.exists() and SERVER.is_file():
        print(f"Reusing the app-managed router in {LOCAL_DIR}")
        return
    confirm("No running llama-server found. Let Panopticon start a local router while open?")
    binary = shutil.which("llama-server")
    if not binary and shutil.which("brew"):
        confirm("Install llama.cpp with Homebrew?")
        subprocess.run(["brew", "install", "llama.cpp"], check=True)
        binary = shutil.which("llama-server")
    if not binary:
        raise SystemExit("Install llama.cpp, put llama-server on PATH and rerun ./setup.")
    LOCAL_DIR.mkdir(exist_ok=True)
    if not PRESET.exists():
        preset = make_preset(args)
        PRESET.write_text("version = 1\n\n" + preset)
    if SERVER.is_symlink():
        SERVER.unlink()
    SERVER.symlink_to(Path(binary).absolute())
    print(f"Panopticon will run {binary} using {PRESET}")


def configure_backend(config: Config, existing: bool, args: argparse.Namespace) -> None:
    # Respect saved and explicitly selected endpoints, even when temporarily offline.
    use_default = config.server_url == Config.server_url
    offline = use_default and not listening()
    if offline and not existing and not args.server_url:
        servers = list(server_processes())
        if len(servers) > 1:
            raise SystemExit("Choose a server with --server-url from " + ", ".join(servers))
        if servers:
            config.server_url = servers[0]
            offline = False

    if offline:
        managed = SERVER.is_file() and PRESET.exists()
        if (existing and not managed) or args.server_url or args.model:
            raise SystemExit(
                f"Start your existing llama-server at {config.server_url} and rerun ./setup."
            )
        prepare_local(args)
        # Check the actual installed binary and preset before saving the configuration.
        with local_router(config, wait=True):
            requested = config.model if existing else args.model
            if not existing and args.compact:
                requested = COMPACT.preset
            elif not existing and args.gguf:
                requested = LOCAL_MODEL
            config.model = select_model(config.server_url, requested)
        return

    if args.gguf:
        raise SystemExit(f"Using {config.server_url}. {PRESET_HELP}")
    requested = COMPACT.preset if args.compact else args.model
    model = select_model(config.server_url.rstrip("/"), config.model if existing else requested)
    print(f"Reusing {model} at {config.server_url}", flush=True)
    if not existing:
        config.model = model


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server-url", help="Existing loopback llama-server URL")
    parser.add_argument("--model", help="Existing vision model ID or alias")
    parser.add_argument("--compact", action="store_true", help="Use Qwen3-VL 4B for a new preset")
    parser.add_argument("--preset-file", type=Path, help="Add a preset to this router INI and exit")
    parser.add_argument("--gguf", type=Path, help="Local vision model GGUF for a new preset")
    parser.add_argument("--mmproj", type=Path, help="Matching vision projector GGUF")
    args = parser.parse_args()
    if args.compact and (args.gguf or args.model):
        parser.error("Choose one of --compact, --gguf or --model.")
    if bool(args.gguf) != bool(args.mmproj):
        parser.error("Supply --gguf and --mmproj together.")
    if args.preset_file:
        if args.server_url or args.model:
            parser.error("--preset-file is a separate step. Omit --server-url and --model.")
        extend_router(args.preset_file, args)
        return

    path = Config.config_path()
    existing = path.exists()
    config = Config.load(path) if existing else Config(server_url=args.server_url or Config.server_url)
    if existing and (
        (args.server_url and args.server_url != config.server_url)
        or (args.model and args.model != config.model)
    ):
        raise SystemExit(f"Keeping your settings. Edit {path} to change the server or model.")

    configure_backend(config, existing, args)
    subprocess.run([sys.executable, "scripts/build-app.py"], check=True)
    if existing:
        print(f"Kept {path} unchanged.")
    else:
        config.save(path)
        print(f"Saved {path}.")
    print("Run open Panopticon.app and allow Screen Recording in System Settings.")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, httpx.HTTPError, subprocess.CalledProcessError) as exc:
        sys.exit(f"Setup failed: {exc}")
