# Automatic updates

Automatic updates install system and demiArch updates in the background. They
are off unless you turn them on.

See when they run:

```sh
demiarch auto-update schedule
```

Run them every day at 03:30, or every Sunday at 22:00:

```sh
demiarch auto-update schedule daily 03:30
demiarch auto-update schedule weekly sun 22:00
```

Changing the schedule prints the next run time and does not start an update right away.
Choosing a time does not turn automatic updates on. If they are off, the command
prints `Automatic updates are off. Turn them on with: demiarch auto-update enable`.
`demiarch auto-update schedule` shows both the saved schedule and whether automatic
updates are on. Turn them on or off with:

```sh
demiarch auto-update enable
demiarch auto-update schedule off
```

Turning them off remembers your schedule for the next time you turn them on.
To restore the original schedule, use:

```sh
demiarch auto-update schedule default
```

Add `--dry-run` to see what a change would do without applying it:

```sh
demiarch auto-update schedule weekly mon --dry-run
```

Existing installations keep their current on/off setting and schedule after
updating, until you change them. Manual updates with `demiarch update` still
work when automatic updates are off.

## Commands

| Command | Result |
| --- | --- |
| `demiarch auto-update schedule` | Show the schedule, on/off state, calendar, and last action |
| `demiarch auto-update schedule --json` | Show automatic update status as JSON |
| `demiarch auto-update schedule default` | Run daily at midnight, plus a random delay of up to one hour |
| `demiarch auto-update schedule daily [HH:MM]` | Run every day at the given time; without a time, use the default |
| `demiarch auto-update schedule weekly [DAY [HH:MM]]` | Run once a week; defaults to Monday at 00:00 |
| `demiarch auto-update schedule off` | Turn off automatic updates, like `demiarch auto-update disable` |

Times use the computer's local time and the 24-hour clock. Days are `mon`,
`tue`, `wed`, `thu`, `fri`, `sat`, and `sun`, or their full English names.
The same commands work under `demiarch update auto`.

## Technical details

The schedule is saved as `DEMIARCH_AUTO_UPDATE_SCHEDULE` in
`/etc/demiarch/state.conf`. Changing it requires administrator permission.
Showing it does not.

```sh
DEMIARCH_AUTO_UPDATE="on"
DEMIARCH_AUTO_UPDATE_SCHEDULE="weekly sun 22:00"
```

The possible saved values are `default`, `daily HH:MM`, and
`weekly DAY HH:MM`. A missing or unrecognized value uses the default daily
schedule. Installing an update does not rewrite an existing timer to add a
schedule.

The existing `demiarch-auto-update.timer` runs the update. Custom times have no
random delay. If the computer is off during a scheduled run, the persistent
timer runs the missed update after it starts. Changing an enabled schedule resets
the timer stamp before restarting it, so the change itself does not trigger that
catch-up behavior. The service still checks that
automatic updates are on and skips the run if another update is busy.
`demiarch auto-update last` shows the last recorded action.

```sh
systemctl list-timers demiarch-auto-update.timer
```
