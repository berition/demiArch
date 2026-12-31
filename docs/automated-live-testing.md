# Automated tests and live smoke tests

Two scripts cover the offline suites and a live Hyprland desktop:

- `core/tests/run-all.sh` runs the offline test suites and standalone tests.
- `core/tests/live-smoke.sh` checks a running Hyprland session.

## Offline: `run-all.sh`

```
core/tests/run-all.sh
core/tests/run-all.sh --list
core/tests/run-all.sh --filter desktop
core/tests/run-all.sh --filter 'test-*-bar*'
```

It runs every `core/tests/run-*-tests.sh` suite, then every standalone
`core/tests/test-*.sh` and `core/tests/test-*.py` that no suite runs.
A standalone test that a suite already runs is not run again.
`test-displays-app-289.py` is run by `test-display.sh` inside
`run-desktop-tests.sh`, so it is not listed separately.

Left out of this offline run:

- `core/tests/live-smoke.sh` needs a live Hyprland session or VM.
- `core/tests/run-vm-install.sh` is a slow QEMU install and needs the network.
- `core/tests/check-hyprland-config.sh` needs Hyprland installed.
- `core/tests/check-aur-live.sh` needs the internet.

| Option | Meaning |
| --- | --- |
| `--list` | Print the registered entry names, one per line, and exit 0. |
| `--filter PATTERN` | Run only entries whose name matches PATTERN. |
| `-h`, `--help` | Show usage. |

PATTERN is a substring of the entry name. When it contains `*`, `?` or `[`,
it is a glob matched against the whole name.

Each entry prints one line, `PASS name SECONDS` or `FAIL name SECONDS`.
A failure also prints the last lines of that entry's log and the log path.
The last line is `Passed: X, Failed: Y, Total: Z`.
The exit code is 0 when every entry passed, and 1 when any failed or when
`--filter` matches nothing.

Logs go to a new temporary directory, or to `DEMIARCH_RUN_ALL_LOG_DIR` when set.

## Live desktop: `live-smoke.sh`

Run it inside a Hyprland session: a normal login, a QEMU VM running demiArch
(`core/tests/run-vm-install.sh` installs one), or Hyprland started headless:

```
WLR_BACKENDS=headless Hyprland
# in that session, or with its WAYLAND_DISPLAY and HYPRLAND_INSTANCE_SIGNATURE:
core/tests/live-smoke.sh
```

The checks are read-only. They call status and dry-run commands, open no menus,
and do not change user config. The scripts under test are the installed copies
in `~/.config/hypr` when that folder holds all of them, otherwise the checkout's
`core/desktops/shared/hypr`. `DEMIARCH_HYPR_DIR` overrides that choice.

| Check | What it runs |
| --- | --- |
| `session` | `hyprctl -j monitors` in a Hyprland session |
| `scripts` | Component scripts, `bash`, `python3` and `jq` are present |
| `bar-status` | `bar.sh status --json`; fails when demiarch-bar is not running |
| `bar-geometry` | `bar.sh geometry --json` |
| `launcher` | `launcher.sh running` (exit 0 or 1 both mean it works) |
| `settings-menu` | `settings.sh --dry-run --json`, `settings.sh status --json` |
| `power-menu` | `power.sh --dry-run --json`, `power.sh status --json` |
| `windows` | `windows.sh status`, `windows.sh --dry-run --json` |
| `notifications` | `notifications.sh status`, `notifications.sh --dry-run --json` |
| `startup` | `startup.sh status`, `startup.sh apply --dry-run` |
| `updater` | `demiarch-updater.py --dry-run --json` |
| `loading` | The login readiness conditions `loading.sh` waits for |
| `screenshot` | `grim` screenshot of the desktop |

`loading.sh` has no status command, so `loading` reads the same conditions
itself: the wallpaper (`swaybg` or `mpvpaper`), the bar and `swaync`, the tray
(`StatusNotifierWatcher`), and the Hyprland plugins when they were built.
It does not start the loading screen.

| Option | Meaning |
| --- | --- |
| `--dry-run` | Print the planned checks and verify the scripts exist. Needs no compositor and changes nothing. |
| `--screenshots-dir DIR` | Where screenshots go. Default: a timestamped directory under `${XDG_STATE_HOME:-$HOME/.local/state}/demiarch/live-smoke/`. |
| `--no-screenshots` | Do not take screenshots. |
| `--filter PATTERN` | Run only checks whose name matches PATTERN (substring, or glob). |
| `--json` | Print one JSON object with every result and the counts. |
| `-h`, `--help` | Show usage. |

Each check prints `PASS name: detail`, `FAIL name: detail` or `SKIP name: detail`,
then `Passed: X, Failed: Y, Skipped: Z, Total: N`.
The exit code is 0 when no check failed, and 1 otherwise. SKIP is not a failure.
The screenshot is skipped when `grim` is missing, when `WAYLAND_DISPLAY` is unset,
with `--no-screenshots`, and with `--dry-run`.

`core/tests/test-test-runners.sh` checks both scripts and is part of `run-all.sh`.

## Bar panel opening times

In a running desktop session, close any open bar panel and run:

```bash
python3 core/tests/live-panel-timing.py
```

This opens Power, Calendar and Sound ten times each and prints the median time
for each opening stage, including the point where the panel reaches 90% opacity.
The Power menu is dismissed without selecting an action. After updating the
files, restart the resident menu daemon so that it loads the new code.
Use `--dry-run` to list the commands, or `status` to show the previous results.
Results are saved in the `demiarch/panel-timing` directory under
`XDG_STATE_HOME` (default `~/.local/state`).

To record the same stages manually, set `DEMIARCH_PANEL_TIMING=1`. Each stage is
written as one JSON line to `$XDG_RUNTIME_DIR/timing-frames.jsonl`.
