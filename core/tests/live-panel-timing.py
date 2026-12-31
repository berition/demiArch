#!/usr/bin/env python3
"""Measure how quickly the bar panels open in a running desktop session.

  core/tests/live-panel-timing.py                 open Power, Calendar and Sound 10 times each
  core/tests/live-panel-timing.py --dry-run       show the commands without opening panels
  core/tests/live-panel-timing.py --runs 3 --panels sound
  core/tests/live-panel-timing.py status          show the saved results of the last run

Close any open bar panel before starting. The Power menu is only dismissed; no
action is ever selected. Times are milliseconds from launching the panel.
opacity_90 is the first animation step at which the panel sets 90% opacity.
The running session must use this version; a resident menu daemon also needs to
be restarted after updating the files.
"""
import argparse
import json
import os
from pathlib import Path
import shlex
import signal
import statistics
import subprocess
import sys
import tempfile
import time

HERE = Path(__file__).resolve().parent
PANELS = ("power", "calendar", "sound")
STAGES = (
    "process_start", "gtk_init", "realize", "map", "size_allocate",
    "first_frame_tick", "placement_start", "initial_candidates",
    "placement_confirmed", "first_visible_frame", "opacity_90", "fade_done",
    "settle_check",
)


def runtime_dir():
    return Path(os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/demiarch-runtime-{os.getuid()}")


def default_output():
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(base) / "demiarch" / "panel-timing"


def panel_dir(value):
    if value:
        return Path(value).expanduser().resolve()
    local = HERE.parent / "desktops" / "shared" / "hypr"
    if (local / "demiarch_gtk.py").exists():
        return local
    return Path("/usr/local/lib/demiarch/desktops/shared/hypr")


def commands(directory):
    return {
        "power": ["bash", str(directory / "power.sh"), "--anchor", "northeast"],
        "calendar": [sys.executable, str(directory / "calendar-panel.py")],
        "sound": ["bash", str(directory / "sound.sh"), "--anchor", "southeast"],
    }


def read_events(path):
    events = []
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if isinstance(event, dict):
                    events.append(event)
    except OSError:
        pass
    return events


def alive(pid):
    try:
        with open(f"/proc/{pid}/stat", encoding="utf-8") as fh:
            return fh.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return False


def current_panel():
    try:
        fields = (runtime_dir() / f"demiarch-bar-panel.{os.getuid()}").read_text().split()
        if len(fields) >= 2 and alive(int(fields[1])):
            return " ".join(fields[:2])
    except (OSError, ValueError):
        pass
    try:
        active = runtime_dir() / f"demiarch-menu-{os.getuid()}" / "active.json"
        data = json.loads(active.read_text())
        if data and alive(int(data.get("pid", 0))):
            return str(data.get("menu_id") or "menu")
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    return None


def close_panel(name, proc, directory):
    if name == "power":
        try:
            subprocess.run(
                [sys.executable, str(directory / "demiarch_menu.py"), "close", "--menu-id", "power"],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=3, check=False,
            )
        except subprocess.TimeoutExpired:
            pass
    elif proc.poll() is None:
        proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=3)
    except subprocess.TimeoutExpired:
        if proc.poll() is None:
            proc.send_signal(signal.SIGTERM)
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                # Only stop the process group created for this trial.
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
    deadline = time.monotonic() + 2
    while current_panel() and time.monotonic() < deadline:
        time.sleep(0.05)
    # Sound and Calendar suppress an immediate reopen after losing focus.
    time.sleep(0.45)


def summarize(trials):
    summary = {}
    for name in PANELS:
        rows = [t for t in trials if t["panel"] == name]
        if not rows:
            continue
        values = {}

        def add(key, value):
            if isinstance(value, (int, float)):
                values.setdefault(key, []).append(value)

        completed = 0
        for trial in rows:
            events = trial["events"]
            first = {}
            for event in events:
                first.setdefault(event.get("stage"), event)
            if "opacity_90" in first and "fade_done" in first:
                completed += 1
                for stage in STAGES:
                    if stage in first:
                        add(stage, round(first[stage]["t_mono_ms"] - trial["launch_ms"], 2))
                confirmed = first.get("placement_confirmed", {})
                add("placement_socket_ms", confirmed.get("socket_ms"))
                add("placement_socket_calls", confirmed.get("socket_calls"))
                slide = first.get("defer_slide", {})
                add("defer_slide_count", slide.get("count", 0))
                add("defer_slide_ms", slide.get("total_ms", 0.0))
        summary[name] = {
            "completed": completed,
            "runs": len(rows),
            "medians": {key: round(statistics.median(vals), 2) for key, vals in values.items()},
        }
    return summary


def print_summary(summary):
    names = list(summary)
    widths = [max(10, len(n)) for n in names]
    print(f"{'median (ms)':<25}" + "".join(f"{n:>{w}}" for n, w in zip(names, widths)))
    print(f"{'completed runs':<25}" + "".join(
        f"{str(summary[n]['completed']) + '/' + str(summary[n]['runs']):>{w}}"
        for n, w in zip(names, widths)))
    keys = list(STAGES) + [
        "placement_socket_ms", "placement_socket_calls", "defer_slide_count", "defer_slide_ms",
    ]
    for key in keys:
        if not any(key in summary[n]["medians"] for n in names):
            continue
        cells = []
        for n, w in zip(names, widths):
            value = summary[n]["medians"].get(key)
            if value is None:
                cell = "-"
            elif key.endswith(("_count", "_calls")):
                cell = f"{value:g}"
            else:
                cell = f"{value:.1f}"
            cells.append(f"{cell:>{w}}")
        print(f"{key:<25}" + "".join(cells))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", nargs="?", choices=("run", "status"), default="run")
    parser.add_argument("--runs", type=int, default=10, help="openings per panel (default: 10)")
    parser.add_argument("--panels", default=",".join(PANELS), help="comma-separated panels: power,calendar,sound")
    parser.add_argument("--panel-dir", help="directory containing the panel launchers")
    parser.add_argument("--output", type=Path, help="directory for the JSON logs of this run")
    parser.add_argument("--timeout", type=float, default=5.0, help="seconds to wait for each panel")
    parser.add_argument("--dry-run", action="store_true", help="print the launch commands and exit")
    args = parser.parse_args(argv)

    if args.action == "status":
        path = (args.output or default_output()) / "summary.json"
        try:
            print_summary(json.loads(path.read_text()))
        except (OSError, ValueError):
            print(f"no saved results in {path}", file=sys.stderr)
            return 1
        return 0

    selected = [p.strip() for p in args.panels.split(",") if p.strip()]
    if args.runs < 1 or not selected or any(p not in PANELS for p in selected):
        parser.error("use --runs 1 or more and panels from power, calendar, sound")
    selected = list(dict.fromkeys(selected))
    directory = panel_dir(args.panel_dir)
    cmds = commands(directory)
    if args.dry_run:
        for name in selected:
            print(f"{args.runs} x {shlex.join(cmds[name])}")
        return 0

    if not (os.environ.get("WAYLAND_DISPLAY") or os.environ.get("DISPLAY")):
        print("no desktop session: WAYLAND_DISPLAY and DISPLAY are unset", file=sys.stderr)
        return 1
    for name in selected:
        if not Path(cmds[name][1]).is_file():
            print(f"panel launcher not found: {cmds[name][1]}", file=sys.stderr)
            return 1
    existing = current_panel()
    if existing:
        print(f"close the open panel first ({existing})", file=sys.stderr)
        return 1

    output = (args.output or default_output()).expanduser().resolve()
    output.mkdir(parents=True, exist_ok=True)
    log_path = output / "timing-frames.jsonl"
    log_path.write_text("")
    os.chmod(log_path, 0o600)
    trials = []
    interrupted = False
    with tempfile.TemporaryFile(mode="w+") as errors:
        try:
            for trial_no in range(1, args.runs + 1):
                for name in selected:
                    trace_id = f"{os.getpid()}-{name}-{trial_no}-{time.monotonic_ns()}"
                    env = os.environ.copy()
                    env.update(
                        DEMIARCH_PANEL_TIMING="1",
                        DEMIARCH_PANEL_TIMING_ID=trace_id,
                        DEMIARCH_PANEL_TIMING_FILE=str(log_path),
                    )
                    launch = time.monotonic() * 1000.0
                    proc = subprocess.Popen(
                        cmds[name], env=env, stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL, stderr=errors, start_new_session=True,
                    )
                    events = []
                    try:
                        deadline = time.monotonic() + args.timeout
                        settled_until = None
                        while time.monotonic() < deadline:
                            events = [e for e in read_events(log_path) if e.get("trace") == trace_id]
                            stages = {e.get("stage") for e in events}
                            if "fade_done" in stages:
                                if settled_until is None:
                                    settled_until = time.monotonic() + 0.6
                                if "settle_check" in stages or time.monotonic() >= settled_until:
                                    break
                            if proc.poll() is not None and "map" not in stages:
                                break
                            time.sleep(0.02)
                    finally:
                        close_panel(name, proc, directory)
                    events = [e for e in read_events(log_path) if e.get("trace") == trace_id]
                    trials.append({"panel": name, "trial": trial_no, "launch_ms": launch, "events": events})
                    ok = {"opacity_90", "fade_done"}.issubset({e.get("stage") for e in events})
                    print(f"{name} {trial_no}/{args.runs}: {'ok' if ok else 'missing timing data'}", flush=True)
                    if current_panel():
                        raise RuntimeError("a panel is still open; stopping")
        except KeyboardInterrupt:
            interrupted = True
        except (OSError, RuntimeError) as exc:
            print(str(exc), file=sys.stderr)
            interrupted = True
        summary = summarize(trials)
        (output / "summary.json").write_text(json.dumps(summary, indent=2) + "\n")
        print()
        print_summary(summary)
        print(f"logs: {log_path}")
        failed = interrupted or any(v["completed"] != v["runs"] for v in summary.values())
        if failed:
            errors.seek(0)
            tail = errors.read().splitlines()[-12:]
            if tail:
                print("\nlast panel errors:", file=sys.stderr)
                print("\n".join(tail), file=sys.stderr)
        return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
