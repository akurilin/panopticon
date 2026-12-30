"""Local request/reply channel for the menu bar app and Raycast scripts."""

import argparse
import subprocess
import time
from enum import IntEnum
from hashlib import sha256

import CoreFoundation as cf
import objc

from panopticon.config import PROJECT_ROOT

# Keep separate checkouts independent and the macOS port name short.
_PORT_NAME = "local.panopticon.control." + sha256(bytes(PROJECT_ROOT)).hexdigest()
_LAUNCH_TIMEOUT = 10
_LAUNCH_POLL_SECONDS = 0.1
_REPLY_TIMEOUT = 3


class Command(IntEnum):
    START = 1
    PAUSE = 2
    STOP = 3
    STATUS = 4
    CHECK = 5
    QUIT = 6
    ANALYTICS = 7


# Keep the native callback alive for the lifetime of the app.
@objc.callbackFor(cf.CFMessagePortCreateLocal)
def _receive(_port, message_id, _data, handle):
    try:
        command = Command(message_id)
    except ValueError:
        return None
    return handle(command).encode()


def listen(handle):
    # Deliver commands on the same main run loop as menu clicks.
    port, _ = cf.CFMessagePortCreateLocal(None, _PORT_NAME, _receive, handle, None)
    if port is not None:
        source = cf.CFMessagePortCreateRunLoopSource(None, port, 0)
        cf.CFRunLoopAddSource(cf.CFRunLoopGetMain(), source, cf.kCFRunLoopCommonModes)
    return port


def close(port):
    if port is not None:
        cf.CFMessagePortInvalidate(port)


def send(command: Command) -> str:
    port = cf.CFMessagePortCreateRemote(None, _PORT_NAME)
    if port is None and command in (Command.START, Command.ANALYTICS):
        # Wait for the menu, then send the original command so Analytics preserves the mode.
        app = PROJECT_ROOT / "Panopticon.app"
        if not app.exists():
            raise SystemExit("Run ./setup to build Panopticon.app first.")
        if subprocess.run(["/usr/bin/open", "-g", app]).returncode:
            raise SystemExit("Could not launch Panopticon.app.")
        deadline = time.monotonic() + _LAUNCH_TIMEOUT
        while port is None and time.monotonic() < deadline:
            time.sleep(_LAUNCH_POLL_SECONDS)
            port = cf.CFMessagePortCreateRemote(None, _PORT_NAME)

    if port is None:
        if command == Command.STATUS:
            return "Panopticon is closed or unavailable."
        raise SystemExit("Cannot reach Panopticon. Start or relaunch the app.")

    result, reply = cf.CFMessagePortSendRequest(
        port, command, None, _REPLY_TIMEOUT, _REPLY_TIMEOUT, cf.kCFRunLoopDefaultMode, None
    )
    if result != cf.kCFMessagePortSuccess or not reply:
        raise SystemExit("Panopticon did not confirm the command. Check its status.")
    return bytes(reply).decode()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=[cmd.name.lower() for cmd in Command])
    print(send(Command[parser.parse_args().command.upper()]))
