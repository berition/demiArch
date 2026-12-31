#!/bin/sh
# demiArch login background (#140).
# With animation = none, ly 1.4.1 clears the screen to the terminal default color, and the
# Linux console maps dark colors such as 0x002a1d55 to black. Change the palette of ly's own
# virtual console so that the cleared screen and the login box show the configured bg.

# Keep running the startup script that ly's start_cmd ran before.
original=/etc/ly/startup.sh
if [ -x "$original" ]; then
  "$original" || :
fi

config=/etc/ly/config.ini
[ "$#" -eq 0 ] || config=$1
/usr/bin/python3 -I - "$config" >/dev/null 2>&1 <<'PY' || :
import fcntl
import os
import re
import sys

# Gets the color palette of a Linux virtual console; other terminals reject this ioctl.
GIO_CMAP = 0x4B70


def main():
    animation, bg = "none", "0x00000000"
    with open(sys.argv[1], encoding="utf-8", errors="replace") as fh:
        for line in fh:
            line = line.strip()
            if line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            if key.strip() == "animation":
                animation = value.strip()
            elif key.strip() == "bg":
                bg = value.strip()

    match = re.fullmatch(r"0[xX]([0-9a-fA-F]{1,8})", bg)
    if animation != "none" or not match:
        return
    value = int(match.group(1), 16)
    if not value & 0xFFFFFF or value & 0x20000000:
        return
    r, g, b = (value >> 16) & 255, (value >> 8) & 255, value & 255
    rgb = "%02x%02x%02x" % (r, g, b)
    # The palette escape uses ANSI order: red = 1, green = 2, blue = 4.
    slot = (1 if r >= 128 else 0) | (2 if g >= 128 else 0) | (4 if b >= 128 else 0)
    data = chr(27) + "]P0" + rgb
    if slot:
        data += (chr(27) + "]P%x%s") % (slot, rgb)

    fd = os.open("/dev/tty", os.O_WRONLY | os.O_NOCTTY | os.O_NONBLOCK | os.O_CLOEXEC)
    try:
        fcntl.ioctl(fd, GIO_CMAP, bytes(48))
        os.write(fd, data.encode("ascii"))
    finally:
        os.close(fd)


try:
    main()
except BaseException:
    pass
PY
exit 0
