#!/usr/bin/env python3
"""Write a synthetic sysfs tree of monitors with EDIDs, for run-hardware-tests.sh.

Usage: edid-fixtures.py ROOT
Each monitor is ROOT/sys/class/drm/card0-<connector>/ with status, modes and maybe edid.
The EDIDs are made up for the tests, not copied from real monitors.
"""
import os
import sys


def dtd(w, h, hz, mw, mh):
    # Reduced blanking keeps the pixel clock inside the 16-bit EDID field.
    hb, vb = 80, 30
    pix = round((w + hb) * (h + vb) * hz / 10000)
    assert pix < 65536, (w, h, hz, pix)
    b = bytearray(18)
    b[0] = pix & 255
    b[1] = pix >> 8
    b[2] = w & 255
    b[3] = hb & 255
    b[4] = ((w >> 8) << 4) | (hb >> 8)
    b[5] = h & 255
    b[6] = vb & 255
    b[7] = ((h >> 8) << 4) | (vb >> 8)
    b[8], b[9], b[10] = 48, 32, 0x33
    b[12] = mw & 255
    b[13] = mh & 255
    b[14] = ((mw >> 8) << 4) | (mh >> 8)
    return b


def edid(pref, size=(0, 0), base_dtds=(), cea_dtds=(), vics=()):
    b = bytearray(128)
    b[0:8] = bytes([0, 255, 255, 255, 255, 255, 255, 0])
    b[18], b[19] = 1, 4
    b[21], b[22] = size[0] // 10, size[1] // 10
    for i in range(38, 54):
        b[i] = 1
    w, h, hz = pref
    # A detailed timing holds at most 4095 pixels per side; wider screens list none.
    if w <= 4095 and h <= 4095:
        b[54:72] = dtd(w, h, hz, *size)
    for i, t in enumerate(base_dtds[:3]):
        b[72 + 18 * i:90 + 18 * i] = dtd(*t, *size)
    if cea_dtds or vics:
        c = bytearray(128)
        c[0], c[1] = 2, 3
        p = 4
        if vics:
            c[p] = 0x40 | len(vics)
            for i, v in enumerate(vics):
                c[p + 1 + i] = v
            p += 1 + len(vics)
        c[2] = p
        for t in cea_dtds:
            c[p:p + 18] = dtd(*t, *size)
            p += 18
        b[126] = 1
        b += c
    return bytes(b)


# connector: (kernel modes, edid bytes or None)
MONITORS = {
    # Refresh rate
    "DP-1": (["3840x2160", "1920x1080"],
             edid((3840, 2160, 60), (700, 390), vics=[16, 97, 118])),
    "DP-2": (["2560x1440"], edid((2560, 1440, 60), (600, 340), cea_dtds=[(2560, 1440, 165)])),
    "HDMI-A-1": (["1920x1080"], edid((1920, 1080, 60), (530, 300), base_dtds=[(1920, 1080, 240)])),
    "DP-3": (["1920x1080"], edid((1920, 1080, 60), (530, 300))),
    "DP-4": (["2560x1440"], edid((2560, 1440, 119.88), (600, 340))),
    "DP-5": (["2560x1440"], None),
    "DP-6": (["1920x1080"], bytes(range(64))),
    "DP-7": (["3840x2160"], edid((3840, 2160, 60), (600, 340), base_dtds=[(1920, 1080, 240)])),
    "DP-8": ([], edid((3440, 1440, 100), (800, 335))),
    # Scale
    "HDMI-A-2": (["1920x1080"], edid((1920, 1080, 60), (530, 300))),
    "HDMI-A-3": (["2560x1440"], edid((2560, 1440, 60), (600, 340))),
    "DP-9": (["3440x1440"], edid((3440, 1440, 60), (800, 335))),
    "DP-10": (["5120x1440"], edid((5120, 1440, 60), (1190, 340))),
    "DP-11": (["3840x2160"], edid((3840, 2160, 60), (600, 340))),
    "DP-12": (["3840x2160"], edid((3840, 2160, 60), (700, 390))),
    "HDMI-A-4": (["3840x2160"], edid((3840, 2160, 60), (1210, 680))),
    "DP-13": (["3840x2160"], edid((3840, 2160, 60), (0, 0))),
    "HDMI-A-5": (["3840x2160"], edid((3840, 2160, 60), (160, 90))),
    "HDMI-A-6": (["3840x2160"], edid((3840, 2160, 60), (1600, 900))),
    "DP-14": (["3840x2160"], edid((3840, 2160, 60), (390, 700))),
    "DP-15": (["1920x1080"], edid((1920, 1080, 60), (0, 0))),
    "DP-16": (["5120x2880"], edid((5120, 2880, 60), (600, 340))),
    "eDP-1": (["1920x1080"], edid((1920, 1080, 60), (340, 190))),
    "eDP-2": (["2560x1600"], edid((2560, 1600, 120), (340, 210))),
    "eDP-3": (["2880x1800"], edid((2880, 1800, 90), (300, 190))),
    "eDP-4": (["3840x2160"], edid((3840, 2160, 60), (340, 190))),
    "eDP-5": (["2560x1600"], None),
    "eDP-6": (["2256x1504"], None),
}


def main():
    root = sys.argv[1]
    for name, (modes, data) in MONITORS.items():
        folder = os.path.join(root, "sys", "class", "drm", "card0-" + name)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "status"), "w") as f:
            f.write("connected\n")
        with open(os.path.join(folder, "modes"), "w") as f:
            f.write("".join(m + "\n" for m in modes))
        if data is not None:
            with open(os.path.join(folder, "edid"), "wb") as f:
                f.write(data)


if __name__ == "__main__":
    main()
