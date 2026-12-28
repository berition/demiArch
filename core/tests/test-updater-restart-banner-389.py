#!/usr/bin/env python3
"""Updater RESTART REQUIRED banner width (demiArch #389).

The boxed RESTART REQUIRED / LOG OUT AND BACK IN REQUIRED banners at the end of
demiarch update used a top and bottom border two characters shorter than the lines
between them, and a fixed width that ran past narrow terminals, so the right-hand #
border wrapped onto the next line. This checks that core/tools/update's banner()
draws borders that line up, never prints a line wider than the terminal, wraps the
text inside the box, and that the GTK updater still reads the reasons from banners
drawn at every width. Also checks a real terminal size through a pseudo-terminal.

No root, no network, no Hyprland session.
"""
import fcntl
import importlib.util
import os
import pty
import re
import struct
import subprocess
import sys
import tempfile
import termios

here = os.path.dirname(os.path.abspath(__file__))
core = os.path.dirname(here)
update = os.path.join(core, "tools", "update")
updater_py = os.path.join(core, "desktops", "shared", "hypr", "demiarch-updater.py")

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")

passed = 0
failed = 0


def ok(name):
    global passed
    passed += 1
    print(f"  OK    {name}")


def bad(name, detail=""):
    global failed
    failed += 1
    print(f"  FAIL  {name}")
    if detail:
        print("        " + detail.replace("\n", "\n        "))


def check(name, cond, detail=""):
    if cond:
        ok(name)
    else:
        bad(name, detail)


work = tempfile.mkdtemp(prefix="banner389-")
lib = os.path.join(work, "update-lib")
with open(update, encoding="utf-8") as fh:
    src = fh.read().rstrip("\n").split("\n")
# Drop the final 'main "$@"' so the functions can be sourced.
assert src[-1].strip() == 'main "$@"', src[-1]
with open(lib, "w", encoding="utf-8") as fh:
    fh.write("\n".join(src[:-1]) + "\n")

spec = importlib.util.spec_from_file_location("demiarch_updater", updater_py)
upd = importlib.util.module_from_spec(spec)
spec.loader.exec_module(upd)

RESTART_LINES = [
    "RESTART REQUIRED",
    "",
    "A reboot is needed so the system does not keep running",
    "mismatched versions:",
    "  - the running kernel (6.12.1-arch1-1) is no longer installed; a restart starts the new one",
    "  - graphics driver nvidia-utils 570.1-1 -> 575.1-1",
    "",
    "Restart when you are ready: Super+Escape, then Restart.",
]
RESTART_REASONS = [
    "the running kernel (6.12.1-arch1-1) is no longer installed; a restart starts the new one",
    "graphics driver nvidia-utils 570.1-1 -> 575.1-1",
]
RELOG_LINES = [
    "LOG OUT AND BACK IN REQUIRED",
    "",
    "  - Hyprland's plugin ABI changed; this session still runs the old one, so updated plugins wait for the next login",
    "  - the demiArch bar is still running the code from before this update",
    "",
    "Log out when you are ready: Super+Escape, then Log out.",
]
RELOG_REASONS = [
    "Hyprland's plugin ABI changed; this session still runs the old one, so updated plugins wait for the next login",
    "the demiArch bar is still running the code from before this update",
]


def render(kind, lines, columns=None, pty_cols=None):
    env = dict(os.environ, DEMIARCH_ROOT=core)
    env.pop("COLUMNS", None)
    if columns is not None:
        env["COLUMNS"] = str(columns)
    script = 'source "$1"; shift; kind=$1; shift; banner "$kind" "$@"'
    args = ["bash", "-c", script, "_", lib, kind] + lines
    if pty_cols is None:
        res = subprocess.run(args, env=env, capture_output=True, text=True)
        return res.stdout, res.returncode, res.stderr
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 40, pty_cols, 0, 0))
    proc = subprocess.Popen(args, env=env, stdin=slave, stdout=slave, stderr=slave,
                            close_fds=True, start_new_session=True)
    os.close(slave)
    out = b""
    while True:
        try:
            data = os.read(master, 4096)
        except OSError:
            break
        if not data:
            break
        out += data
    os.close(master)
    rc = proc.wait()
    return out.decode("utf-8", "replace").replace("\r", ""), rc, ""


def banner_lines(out):
    lines = [ANSI_RE.sub("", ln) for ln in out.split("\n")]
    while lines and lines[0] == "":
        lines.pop(0)
    while lines and lines[-1] == "":
        lines.pop()
    return lines


def words(lines):
    return " ".join(lines).split()


def check_box(label, out, limit, content):
    lines = banner_lines(out)
    if len(lines) < 3:
        bad(label, f"too few lines:\n{out}")
        return
    boxed = set(lines[0]) == {"#"}
    if boxed:
        width = len(lines[0])
        check(f"{label}: top and bottom borders have the same length",
              lines[-1] == lines[0], "\n".join(lines))
        mids = lines[1:-1]
        check(f"{label}: every line between the borders has the border length and # at both ends",
              all(len(ln) == width and ln.startswith("#") and ln.endswith("#") for ln in mids),
              "\n".join(lines))
    else:
        check(f"{label}: without a box no line draws a # border",
              not any(ln.startswith("#") for ln in lines), "\n".join(lines))
    if limit is not None and boxed:
        too_wide = [ln for ln in lines if len(ln) > limit]
        check(f"{label}: no line is wider than {limit} columns", not too_wide, "\n".join(lines))
    elif limit is not None:
        # Without a box the title is kept on one line even when it is wider than the terminal.
        too_wide = [ln for ln in lines[1:] if len(ln) > limit]
        check(f"{label}: no line below the title is wider than {limit} columns", not too_wide,
              "\n".join(lines))
    # Words stay intact unless a single word is longer than the room inside the box.
    got = words(lines[1:-1] if boxed else lines)
    got = [w for w in got if set(w) != {"#"}]
    want = words(content)
    if limit is None or limit >= 30:
        check(f"{label}: the text is intact", got == want, f"got {got}\nwant {want}")
    else:
        joined_got = "".join(got).replace("#", "")
        check(f"{label}: the text is intact (words may be broken)",
              joined_got == "".join(want), f"got {got}\nwant {want}")


try:
    # Piped output without COLUMNS (the GTK updater reads a pipe): natural width, aligned borders.
    out, rc, err = render("restart", RESTART_LINES)
    check("piped, COLUMNS unset: banner renders", rc == 0 and "RESTART REQUIRED" in out, err)
    natural = banner_lines(out)
    natural_width = len(natural[0])
    longest = max(len(ln) for ln in RESTART_LINES)
    check("piped, COLUMNS unset: box is as wide as the longest line plus borders and padding",
          natural_width == longest + 6, f"width {natural_width}, longest line {longest}")
    check_box("piped, COLUMNS unset", out, None, RESTART_LINES)

    for cols in (40, 50, 55, 60, 72, 80, 120, 200):
        out, rc, err = render("restart", RESTART_LINES, columns=cols)
        check_box(f"COLUMNS={cols}", out, cols, RESTART_LINES)
        lines = banner_lines(out)
        if cols >= natural_width:
            check(f"COLUMNS={cols}: a wider terminal keeps the natural width",
                  len(lines[0]) == natural_width, "\n".join(lines))
        else:
            check(f"COLUMNS={cols}: a narrower terminal gets a box of exactly {cols} columns",
                  len(lines[0]) == cols, "\n".join(lines))
        notices = upd.parse_post_update_notices(out)
        check(f"COLUMNS={cols}: the GTK updater reads the restart banner and its reasons",
              notices["needs_reboot"] and not notices["needs_logout"]
              and notices["reboot_reasons"] == RESTART_REASONS,
              repr(notices))

    for cols in ("abc", "", "0", "-5", "12x", " "):
        out, rc, err = render("restart", RESTART_LINES, columns=cols)
        check(f"COLUMNS={cols!r} is ignored when piped: natural width, exit 0",
              rc == 0 and banner_lines(out) == natural, err + out)

    # Very narrow terminals: the title still fits with less padding, or the box is dropped.
    for cols in (22, 20, 18):
        out, rc, err = render("restart", RESTART_LINES, columns=cols)
        check_box(f"COLUMNS={cols}", out, cols, RESTART_LINES)
        notices = upd.parse_post_update_notices(out)
        check(f"COLUMNS={cols}: the GTK updater still sees the restart banner",
              notices["needs_reboot"], repr(notices) + "\n" + out)
    for cols in (12, 8):
        out, rc, err = render("restart", RESTART_LINES, columns=cols)
        lines = banner_lines(out)
        check(f"COLUMNS={cols}: too narrow for a box, printed without borders, exit 0",
              rc == 0 and not any(ln.startswith("#") for ln in lines), err + out)
        check(f"COLUMNS={cols}: the title stays on one line",
              lines and lines[0] == "RESTART REQUIRED", out)
        check_box(f"COLUMNS={cols}", out, cols, RESTART_LINES)
        notices = upd.parse_post_update_notices(out)
        check(f"COLUMNS={cols}: the GTK updater still sees the restart banner",
              notices["needs_reboot"], repr(notices) + "\n" + out)

    # The log out banner uses the same box.
    out, rc, err = render("relog", RELOG_LINES)
    relog_natural = banner_lines(out)
    check("log out banner, piped: borders line up",
          relog_natural[0] == relog_natural[-1]
          and all(len(ln) == len(relog_natural[0]) for ln in relog_natural), "\n".join(relog_natural))
    for cols in (40, 60, 80, 120):
        out, rc, err = render("relog", RELOG_LINES, columns=cols)
        check_box(f"log out banner, COLUMNS={cols}", out, cols, RELOG_LINES)
        notices = upd.parse_post_update_notices(out)
        check(f"log out banner, COLUMNS={cols}: the GTK updater reads it and its reasons",
              notices["needs_logout"] and not notices["needs_reboot"]
              and notices["relog_reasons"] == RELOG_REASONS,
              repr(notices))

    # A real terminal: the size comes from the terminal when COLUMNS is unset.
    for cols in (50, 64, 100):
        out, rc, err = render("restart", RESTART_LINES, pty_cols=cols)
        check_box(f"terminal {cols} columns, COLUMNS unset", out, cols, RESTART_LINES)
        lines = banner_lines(out)
        want = min(cols, natural_width)
        check(f"terminal {cols} columns: box width is {want}", len(lines[0]) == want, "\n".join(lines))
    out, rc, err = render("restart", RESTART_LINES, columns="abc", pty_cols=50)
    check_box("terminal 50 columns, COLUMNS=abc ignored", out, 50, RESTART_LINES)
    check("terminal 50 columns, COLUMNS=abc ignored: box width is 50",
          len(banner_lines(out)[0]) == 50, out)
    out, rc, err = render("restart", RESTART_LINES, columns="45", pty_cols=100)
    check("terminal 100 columns, COLUMNS=45: COLUMNS wins, box width is 45",
          len(banner_lines(out)[0]) == 45, out)
finally:
    import shutil
    shutil.rmtree(work, ignore_errors=True)
    for root, dirs, _files in os.walk(core):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)

print(f"Passed: {passed}, Failed: {failed}")
sys.exit(1 if failed else 0)
