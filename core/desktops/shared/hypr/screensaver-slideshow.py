#!/usr/bin/env python3
"""Display-only wallpaper slideshow inside the screensaver's Ghostty windows (#599).

screensaver.sh runs this in the background and keeps watching for the input that ends
the screensaver. Exit status 3 means there is no image to show, so the usual animated
logo takes over.
"""
import base64
import ctypes
import fcntl
import os
import shutil
import signal
import struct
import subprocess
import sys
import termios
import time
import zlib

INTERVAL = 10
NO_IMAGES = 3
MAX_SIDE = 2560


def load_images(wallpaper):
    try:
        result = subprocess.run(
            ["bash", wallpaper, "rotation-images"],
            stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=True,
        )
    except (OSError, subprocess.SubprocessError):
        return []
    images = []
    seen = set()
    for item in result.stdout.split(b"\0"):
        if not item:
            continue
        path = os.fsdecode(item)
        if path not in seen:
            seen.add(path)
            images.append(path)
    return images


def terminal_size(fd):
    """Rows, columns, pixel width and pixel height of the terminal."""
    rows = cols = width = height = 0
    try:
        rows, cols, width, height = struct.unpack(
            "HHHH", fcntl.ioctl(fd, termios.TIOCGWINSZ, b"\0" * 8))
    except OSError:
        size = shutil.get_terminal_size((80, 24))
        cols, rows = size.columns, size.lines
    rows = rows or 24
    cols = cols or 80
    if not width or not height:
        width, height = cols * 10, rows * 20
    return rows, cols, width, height


def render(path, size):
    """Fit the whole image on a black canvas, preserving its aspect ratio."""
    _, _, width, height = size
    scale = min(1.0, MAX_SIDE / max(width, height))
    width = max(1, round(width * scale))
    height = max(1, round(height * scale))
    filters = (
        f"[0:v]scale={width}:{height}:force_original_aspect_ratio=decrease:"
        f"force_divisible_by=1,format=rgba[img];"
        f"color=black:s={width}x{height},format=rgba[bg];"
        f"[bg][img]overlay=(W-w)/2:(H-h)/2:shortest=1,format=rgb24"
    )
    result = subprocess.run(
        ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error",
         "-threads", "1", "-i", "file:" + os.path.abspath(path),
         "-filter_complex_threads", "1", "-filter_complex", filters,
         "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "pipe:1"],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
        timeout=10, check=True,
    )
    if len(result.stdout) != width * height * 3:
        raise ValueError("image could not be decoded")
    return width, height, zlib.compress(result.stdout, 1)


class Slideshow:
    def __init__(self, wallpaper):
        self.wallpaper = wallpaper
        self.pending = []
        self.current = None

    def next(self, size):
        images = load_images(self.wallpaper)
        allowed = set(images)
        self.pending = [p for p in self.pending if p in allowed]
        if not self.pending:
            self.pending = list(images)
        tried = set()
        while images:
            if not self.pending:
                self.pending = [p for p in images if p not in tried]
                if not self.pending:
                    break
            path = self.pending.pop(0)
            if path in tried:
                continue
            tried.add(path)
            try:
                frame = render(path, size)
            except (OSError, subprocess.SubprocessError, ValueError):
                continue
            self.current = path
            return frame
        return None


def write_all(fd, data):
    view = memoryview(data)
    while view:
        written = os.write(fd, view)
        view = view[written:]


def escape(control, payload=b""):
    return b"\x1b_G" + control.encode("ascii") + (b";" + payload if payload else b"") + b"\x1b\\"


class Display:
    def __init__(self, fd):
        self.fd = fd
        self.image_id = 0

    def show(self, frame, size):
        width, height, data = frame
        rows, cols, _, _ = size
        new_id = 2 if self.image_id == 1 else 1
        payload = base64.b64encode(data)
        chunks = [payload[i:i + 4096] for i in range(0, len(payload), 4096)]
        self.write_position()
        for index, chunk in enumerate(chunks):
            more = 1 if index + 1 < len(chunks) else 0
            # q=2 suppresses terminal replies, which the screensaver would read as keys.
            if index == 0:
                control = (f"a=T,f=24,o=z,s={width},v={height},i={new_id},"
                           f"c={cols},r={rows},C=1,q=2,m={more}")
            else:
                control = f"q=2,m={more}"
            write_all(self.fd, escape(control, chunk))
        if self.image_id:
            write_all(self.fd, escape(f"a=d,d=I,i={self.image_id},q=2"))
        self.image_id = new_id

    def write_position(self):
        write_all(self.fd, b"\x1b[H")

    def clear(self):
        if self.image_id:
            write_all(self.fd, escape(f"a=d,d=I,i={self.image_id},q=2"))
            self.image_id = 0


def play(wallpaper, fd=1, interval=INTERVAL):
    slideshow = Slideshow(wallpaper)
    display = Display(fd)
    # The screensaver window may still be becoming fullscreen when it starts.
    time.sleep(0.3)
    try:
        while True:
            size = terminal_size(fd)
            frame = slideshow.next(size)
            if frame is None:
                return NO_IMAGES
            display.show(frame, size)
            deadline = time.monotonic() + interval
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    break
                time.sleep(min(0.25, remaining))
                new_size = terminal_size(fd)
                if new_size != size:
                    size = new_size
                    try:
                        frame = render(slideshow.current, size)
                    except (OSError, subprocess.SubprocessError, ValueError):
                        break
                    display.show(frame, size)
    finally:
        try:
            display.clear()
        except OSError:
            pass


def terminate(_signum, _frame):
    raise SystemExit(0)


def main(argv):
    if len(argv) != 2:
        print("usage: screensaver-slideshow.py WALLPAPER_SCRIPT", file=sys.stderr)
        return 2
    parent = os.getppid()
    for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(sig, terminate)
    try:
        # Do not leave the slideshow running if its screensaver process ends.
        ctypes.CDLL(None).prctl(1, signal.SIGTERM, 0, 0, 0)
    except (AttributeError, OSError):
        pass
    if os.getppid() != parent:
        return 0
    try:
        return play(argv[1])
    except BrokenPipeError:
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
