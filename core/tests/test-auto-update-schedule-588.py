#!/usr/bin/env python3
"""#588: automatic update schedules. Private filesystem, mocked systemd and updates."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

here = Path(__file__).resolve().parent
repo = here.parent


def write_executable(path, text):
    path.write_text(text)
    path.chmod(0o755)


if len(sys.argv) == 1:
    base = ["bwrap", "--unshare-user", "--uid", "0", "--gid", "0", "--ro-bind", "/", "/"]
    if not shutil.which("bwrap") or subprocess.run(
        base + ["true"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ).returncode:
        print("  SKIP  automatic update schedules (bwrap user namespaces are unavailable)")
        sys.exit(0)
    with tempfile.TemporaryDirectory(prefix="demiarch-schedule-") as tmp:
        w = Path(tmp)
        for d in ("etc/demiarch", "etc/systemd/system", "varlib", "run", "stubs",
                  "toolbox/tools", "original-etc", "home"):
            (w / d).mkdir(parents=True)
        for p in Path("/etc").iterdir():
            if p.name not in ("demiarch", "systemd"):
                (w / "etc" / p.name).symlink_to(w / "original-etc" / p.name)
        for p in Path("/etc/systemd").iterdir():
            if p.name != "system":
                (w / "etc/systemd" / p.name).symlink_to(w / "original-etc/systemd" / p.name)
        for name in ("bin", "lib", "VERSION"):
            src, dst = repo / name, w / "toolbox" / name
            if src.is_dir():
                shutil.copytree(src, dst, symlinks=True)
            else:
                shutil.copy2(src, dst)
        shutil.copy2(repo / "tools/auto-update", w / "toolbox/tools/auto-update")

        mock = r"""#!/usr/bin/env python3
import os, shutil, sys
from pathlib import Path
w = Path(os.environ["WORK"])
name = Path(sys.argv[0]).name
args = sys.argv[1:]
timer = Path("/etc/systemd/system/demiarch-auto-update.timer")
def log(file, value):
    with open(w / file, "a") as f:
        f.write(value + "\n")
if name == "sudo":
    log("sudo-calls", " ".join(args))
    sys.exit(1)
if name == "update":
    log("update-calls", " ".join(args))
    sys.exit(0)
log("systemctl-calls", " ".join(args))
action = args[0]
fail = w / "fail"
if fail.exists() and fail.read_text() == action:
    fail.unlink()
    sys.exit(1)
if action == "show-environment":
    pass
elif action == "is-enabled":
    enabled = (w / "enabled").exists()
    print("enabled" if enabled else "disabled")
    sys.exit(0 if enabled else 1)
elif action == "show":
    if "NextElapseUSecRealtime" in args:
        print(os.environ.get("NEXT_RUN", "Wed 2030-01-02 03:30:00 PST"))
    else:
        sys.exit(1)
elif action == "stop":
    (w / "active").unlink(missing_ok=True)
elif action == "daemon-reload":
    if timer.exists():
        shutil.copyfile(timer, w / "loaded-timer")
    else:
        (w / "loaded-timer").unlink(missing_ok=True)
elif action == "enable":
    (w / "enabled").touch()
    if "--now" in args:
        (w / "active").touch()
        shutil.copyfile(w / "loaded-timer", w / "active-timer")
elif action == "restart":
    stamp = Path("/var/lib/systemd/timers/stamp-demiarch-auto-update.timer")
    log("restart-stamps", str(stamp.stat().st_mtime_ns if stamp.exists() else "missing"))
    shutil.copyfile(w / "loaded-timer", w / "active-timer")
    (w / "active").touch()
elif action == "disable":
    for file in ("enabled", "active", "active-timer"):
        (w / file).unlink(missing_ok=True)
else:
    sys.exit(1)
"""
        write_executable(w / "stubs/systemctl", mock)
        write_executable(w / "stubs/sudo", mock)
        write_executable(w / "toolbox/tools/update", mock)
        cmd = base + [
            "--bind", tmp, tmp,
            "--ro-bind", "/etc", str(w / "original-etc"),
            "--bind", str(w / "etc"), "/etc",
            "--bind", str(w / "varlib"), "/var/lib",
            "--bind", str(w / "run"), "/run",
            "--dev", "/dev", "--proc", "/proc",
            sys.executable, str(Path(__file__).resolve()), "--inside", tmp,
        ]
        sys.exit(subprocess.run(cmd).returncode)

w = Path(sys.argv[2])
# Refuse to run unless every system directory is the private test directory.
for actual, expected in (
    ("/etc", "etc"), ("/etc/systemd/system", "etc/systemd/system"),
    ("/var/lib", "varlib"), ("/run", "run"),
):
    if os.geteuid() != 0 or not os.path.samefile(actual, w / expected):
        sys.exit("private test namespace is not available")

env = dict(os.environ)
for key in (
    "DEMIARCH_DESTDIR", "DEMIARCH_STATE_FILE", "DEMIARCH_AUTO_UPDATE_LAST_FILE",
    "DEMIARCH_AUTO_UPDATE_LOCK", "DEMIARCH_UPDATE_LOCK", "DEMIARCH_ROOT",
):
    env.pop(key, None)
env.update(
    WORK=str(w), PATH=str(w / "stubs") + ":" + env.get("PATH", ""),
    HOME=str(w / "home"), NO_COLOR="1", DEMIARCH_TOOLBOX_DIR=str(w / "toolbox"),
    DEMIARCH_PACMAN_LOCK=str(w / "pacman.lck"),
)
state = Path("/etc/demiarch/state.conf")
timer = Path("/etc/systemd/system/demiarch-auto-update.timer")
service = Path("/etc/systemd/system/demiarch-auto-update.service")
stamp = Path("/var/lib/systemd/timers/stamp-demiarch-auto-update.timer")
passed = failed = 0


def cli(*args, ok=True, alias=False):
    prefix = ["update", "auto"] if alias else ["auto-update"]
    update = w / "toolbox/tools/update"
    saved_update = update.read_bytes()
    if alias:
        shutil.copyfile(repo / "tools/update", update)
    try:
        res = subprocess.run(
            [str(w / "toolbox/bin/demiarch"), *prefix, *args],
            env=env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=20,
        )
    finally:
        if alias:
            update.write_bytes(saved_update)
    if ok:
        assert res.returncode == 0, (args, res.returncode, res.stdout, res.stderr)
    else:
        assert res.returncode != 0, (args, res.stdout, res.stderr)
    return res.stdout + res.stderr


def check(name, fn):
    global passed, failed
    try:
        fn()
    except (AssertionError, OSError, ValueError, subprocess.SubprocessError) as exc:
        failed += 1
        print("  FAIL ", name, "\n", exc)
    else:
        passed += 1
        print("  OK   ", name)


def fresh():
    for d in ("/etc/demiarch", "/etc/systemd/system", "/var/lib/demiarch", "/var/lib/systemd", "/run"):
        p = Path(d)
        if not p.exists():
            continue
        for child in p.iterdir():
            if child.is_dir() and not child.is_symlink():
                shutil.rmtree(child)
            else:
                child.unlink()
    for name in ("enabled", "active", "active-timer", "loaded-timer", "fail"):
        (w / name).unlink(missing_ok=True)
    for name in ("systemctl-calls", "update-calls", "sudo-calls"):
        (w / name).write_text("")


def mutations():
    return [
        line for line in (w / "systemctl-calls").read_text().splitlines()
        if not line.startswith(("show-environment", "is-enabled", "show "))
    ]


def snapshot():
    result = {}
    for d in ("/etc/demiarch", "/etc/systemd/system", "/var/lib"):
        for p in Path(d).rglob("*"):
            if p.is_file():
                result[str(p)] = p.read_bytes()
    for name in ("enabled", "active", "active-timer", "loaded-timer"):
        p = w / name
        if p.exists():
            result[name] = p.read_bytes()
    return result


def status():
    return json.loads(cli("status", "--json"))


def expect_timer(calendar, delay):
    text = (w / "active-timer").read_text()
    assert "OnCalendar=" + calendar + "\n" in text, text
    assert "RandomizedDelaySec=" + delay + "\n" in text, text
    assert "Persistent=true" in text.splitlines(), text
    assert timer.read_text() == text
    assert (w / "enabled").exists() and (w / "active").exists()


def unchanged(before):
    assert snapshot() == before
    assert mutations() == [], mutations()


def clear():
    (w / "systemctl-calls").write_text("")


fresh()
default_timer = None


def default_read():
    assert "Schedule: default" in cli("schedule")
    s = status()
    assert s["schedule"] == "default" and s["auto_update"] == "off", s
    assert not state.exists() and not timer.exists()
    assert mutations() == []


def default_enable():
    global default_timer
    cli("enable")
    expect_timer("daily", "1h")
    default_timer = timer.read_bytes()


def daily():
    clear()
    cli("schedule", "daily", "03:30")
    expect_timer("*-*-* 03:30:00", "0")
    assert mutations() == [
        "stop demiarch-auto-update.timer",
        "daemon-reload", "enable demiarch-auto-update.timer",
        "restart demiarch-auto-update.timer",
    ], mutations()
    assert 'DEMIARCH_AUTO_UPDATE_SCHEDULE="daily 03:30"' in state.read_text()
    assert status()["schedule"] == "daily 03:30"
    assert status()["last"].endswith("schedule set to daily 03:30")


def weekly():
    cli("schedule", "weekly", "Sunday", "22:15", alias=True)
    expect_timer("Sun *-*-* 22:15:00", "0")
    assert "Schedule: weekly sun 22:15" in cli("schedule")
    cli("schedule", "weekly")
    expect_timer("Mon *-*-* 00:00:00", "0")
    cli("schedule", "weekly", "sun", "22:15")


def dry_run():
    before = snapshot()
    clear()
    assert "Would set automatic update schedule to daily 06:00" in cli(
        "schedule", "daily", "06:00", "--dry-run")
    cli("schedule", "off", "--dry-run")
    unchanged(before)


def invalid():
    before = snapshot()
    clear()
    cases = [
        ("monthly",), ("",), ("daily", ""), ("daily", "24:00"),
        ("daily", "12:60"), ("daily", "3:30"), ("daily", "03:30", "extra"),
        ("daily", "03:30" + chr(10) + "OnCalendar=hourly"), ("weekly", ""),
        ("weekly", "funday"), ("weekly", "mon", "99:00"),
        ("weekly", "mon", "02:00", "extra"), ("off", "extra"),
        ("default", "extra"), ("status", "extra"),
    ]
    for case in cases:
        cli("schedule", *case, ok=False)
        unchanged(before)


def failure():
    before = snapshot()
    (w / "fail").write_text("restart")
    cli("schedule", "daily", "04:00", ok=False)
    assert snapshot() == before, "failed change did not restore the previous timer"


def off():
    cli("schedule", "off")
    s = status()
    assert s["auto_update"] == "off" and s["timer"] == "disabled", s
    assert not (w / "active").exists()
    assert s["schedule"] == "weekly sun 22:15"
    cli("run")
    assert (w / "update-calls").read_text() == ""


def while_off():
    clear()
    out = cli("schedule", "daily", "18:45")
    assert "Automatic updates are off. Turn them on with: demiarch auto-update enable" in out.splitlines()
    assert status()["auto_update"] == "off"
    assert mutations() == []
    cli("enable")
    expect_timer("*-*-* 18:45:00", "0")
    cli("run")
    assert (w / "update-calls").read_text().splitlines() == ["--yes"]


def restore():
    cli("schedule", "default")
    assert timer.read_bytes() == default_timer
    expect_timer("daily", "1h")


legacy_timer = """[Unit]
Description=demiArch automatic updates (daily, only while turned on)

[Timer]
OnCalendar=daily
RandomizedDelaySec=1h
Persistent=true

[Install]
WantedBy=timers.target
"""


def legacy_on():
    assert default_timer == legacy_timer.encode()
    fresh()
    state.write_text('DEMIARCH_AUTO_UPDATE="on"' + chr(10) + 'DEMIARCH_CHANNEL="staging"' + chr(10))
    timer.write_text(legacy_timer)
    service.write_text("existing service")
    for name in ("enabled", "active"):
        (w / name).touch()
    for name in ("loaded-timer", "active-timer"):
        (w / name).write_text(legacy_timer)
    before = snapshot()
    clear()
    assert "Schedule: default" in cli("schedule")
    assert status()["schedule"] == "default"
    unchanged(before)
    cli("run")
    assert state.read_bytes() == before[str(state)]
    assert timer.read_bytes() == before[str(timer)]
    assert (w / "active-timer").read_bytes() == before["active-timer"]
    assert service.read_bytes() == before[str(service)]
    assert mutations() == []
    cli("schedule", "daily", "21:00")
    assert 'DEMIARCH_CHANNEL="staging"' in state.read_text()
    assert service.read_text() == "existing service"
    expect_timer("*-*-* 21:00:00", "0")


def legacy_off():
    fresh()
    state.write_text('DEMIARCH_CHANNEL="main"' + chr(10))
    before = snapshot()
    clear()
    cli("schedule")
    cli("status")
    cli("run")
    unchanged(before)
    cli("enable")
    assert "DEMIARCH_AUTO_UPDATE_SCHEDULE" not in state.read_text()
    expect_timer("daily", "1h")


def off_notice():
    fresh()
    notice = "Automatic updates are off. Turn them on with: demiarch auto-update enable"
    for args in (("daily", "03:30"), ("weekly", "sun", "22:00"), ("default",)):
        for suffix in (("--dry-run",), ()):
            clear()
            out = cli("schedule", *args, *suffix)
            lines = [line for line in out.splitlines() if "off" in line.lower()]
            assert lines == [notice], out
            assert cli("get").strip() == "off"
            assert not (w / "enabled").exists() and not (w / "active").exists()
            assert mutations() == []
    assert (w / "update-calls").read_text() == ""

    cli("enable")
    out = cli("schedule", "daily", "03:30")
    assert notice not in out, out
    assert cli("get").strip() == "on"


def schedule_shows_enabled():
    fresh()
    for expected in ("off", "on", "off"):
        if expected == "on":
            cli("enable")
        elif (w / "enabled").exists():
            cli("disable")
        before = snapshot()
        clear()
        lines = cli("schedule").splitlines()
        assert "Schedule: default" in lines, lines
        assert "Auto-update: " + expected in lines, lines
        assert json.loads(cli("schedule", "--json"))["auto_update"] == expected
        unchanged(before)


check("default schedule is daily and automatic updates start off", default_read)
check("default timer keeps the daily random delay and persistent setting", default_enable)
check("changing to a daily time reloads and restarts the timer", daily)
check("weekly schedule supports a chosen day and the update auto alias", weekly)
check("dry run changes neither settings nor timer", dry_run)
check("invalid schedules are rejected without changes", invalid)
check("a failed systemd change restores the previous schedule", failure)
check("turning off stops the timer and prevents automatic updates", off)
check("a saved schedule stays off until enabled and survives re-enabling", while_off)
check("restoring the default restores the original timer", restore)
check("existing enabled install keeps its timer until the schedule changes", legacy_on)
check("existing install without automatic updates stays off and enables daily", legacy_off)
check("setting a schedule while off prints the enable command without enabling", off_notice)
check("schedule status shows whether automatic updates are on or off", schedule_shows_enabled)

def stamp_state():
    if not stamp.exists():
        return None
    st = stamp.stat()
    return st.st_mtime_ns, st.st_ino, stamp.read_bytes()


def set_old_stamp():
    stamp.parent.mkdir(parents=True, exist_ok=True)
    stamp.touch()
    old = (int(time.time()) - 2 * 86400) * 10**9
    os.utime(stamp, ns=(old, old))
    return old


def reschedule_stamp():
    for existing in (True, False):
        fresh()
        cli("enable")
        old = 0
        if existing:
            old = set_old_stamp()
        for args in (("daily", "00:00"), ("weekly", "sun", "00:00"), ("default",)):
            if existing:
                old = set_old_stamp()
            elif stamp.exists():
                stamp.unlink()
            (w / "restart-stamps").write_text("")
            clear()
            before = time.time_ns()
            cli("schedule", *args)
            after = time.time_ns()
            current = stamp.stat().st_mtime_ns
            assert old < current and before - 10**9 <= current <= after, (old, before, current, after)
            assert (w / "restart-stamps").read_text().splitlines() == [str(current)]
            assert mutations() == [
                "stop demiarch-auto-update.timer",
                "daemon-reload",
                "enable demiarch-auto-update.timer",
                "restart demiarch-auto-update.timer",
            ], mutations()
            assert "Persistent=true" in timer.read_text().splitlines()
            assert (w / "update-calls").read_text() == ""


def reschedule_off_keeps_stamp():
    fresh()
    for existing in (False, True):
        if existing:
            cli("enable")
            cli("disable")
            set_old_stamp()
        before = stamp_state()
        clear()
        for args in (("daily", "01:00"), ("weekly", "tue", "02:00"), ("default",)):
            cli("schedule", *args)
            assert stamp_state() == before
        assert mutations() == []


def reschedule_dry_run():
    for enabled in (False, True):
        fresh()
        if enabled:
            cli("enable")
        for existing in (False, True):
            if existing:
                set_old_stamp()
            elif stamp.exists():
                stamp.unlink()
            before, before_stamp = snapshot(), stamp_state()
            clear()
            out = cli("schedule", "daily", "06:00", "--dry-run")
            unchanged(before)
            assert stamp_state() == before_stamp
            if enabled:
                assert str(stamp) in out and "Would" in out, out
            else:
                assert str(stamp) not in out, out
            assert len([l for l in out.splitlines() if l.startswith("Next run: ")]) == 1, out


def next_run_printed():
    fresh()
    assert "Next run: none" in cli("schedule").splitlines()
    assert "Next run: none" in cli("schedule", "daily", "03:30").splitlines()
    cli("enable")
    expected = "Next run: Fri 2030-01-04 22:15:00 PST"
    env["NEXT_RUN"] = expected.removeprefix("Next run: ")
    try:
        clear()
        for args in (("schedule", "weekly", "fri", "22:15"), ("schedule",)):
            out = cli(*args)
            assert [l for l in out.splitlines() if l.startswith("Next run: ")] == [expected], out
        assert "show -p NextElapseUSecRealtime --value demiarch-auto-update.timer" in (
            w / "systemctl-calls").read_text().splitlines()
    finally:
        env.pop("NEXT_RUN", None)
    out = cli("schedule", "daily", "06:00", "--dry-run")
    runs = [l for l in out.splitlines() if l.startswith("Next run: ")]
    assert len(runs) == 1 and "06:00:00" in runs[0], out


check("disabled automatic updates leave the timer stamp unchanged", reschedule_off_keeps_stamp)
check("dry-run rescheduling reports the stamp change without applying it", reschedule_dry_run)
check("schedule prints the next run time", next_run_printed)

check("rescheduling updates the timer stamp before restarting", reschedule_stamp)

def no_sudo():
    assert (w / "sudo-calls").read_text() == ""


check("no sudo was requested", no_sudo)

print()
print("Passed: {}, Failed: {}".format(passed, failed))
sys.exit(1 if failed else 0)
