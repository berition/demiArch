#!/usr/bin/env python3
# ExecCondition for swaync.service: exit 0 when any Hyprland instance accepts a connection.
# The user manager can outlive a logout and still hold an old HYPRLAND_INSTANCE_SIGNATURE,
# so every instance is checked. Exit 1 skips starting swaync without marking it as failed.
import glob
import os
import socket
import sys


def alive(path):
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(0.2)
            sock.connect(path)
        return True
    except OSError:
        return False


def main():
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if not runtime:
        return 0
    base = glob.escape(runtime)
    for name in (".socket.sock", ".socket2.sock"):
        for path in glob.glob(os.path.join(base, "hypr", "*", name)):
            if alive(path):
                return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
