# Brave Origin defaults

demiArch starts Brave Origin with a few settings of its own. For example, tabs are shown
vertically on the right, and tabs have no close buttons. You can change any of these in
Brave Origin's settings.

## What happens after an update

Installing Brave Origin and running `demiarch update` or `demiarch rebuild` apply the
current defaults. A setting you haven't changed gets the new default. A setting you changed
stays the way you set it.

Some settings are recommended policies in `/etc/brave/policies/recommended/demiarch.json`.
You can still override these in Brave Origin. A new profile gets the other settings from
`/opt/brave-origin-bin/initial_preferences`, and existing profiles are updated directly.

Close Brave Origin before applying defaults, because it saves its settings when it closes.
If it was open during an update, close it and run `demiarch brave apply`. The next update
also tries again.

## Check or apply the defaults

```sh
demiarch brave status          # show which defaults are applied and which you changed
demiarch brave status --json   # the same, as JSON
demiarch brave apply --dry-run # show what would change, without changing anything
demiarch brave apply           # apply defaults to settings you haven't changed
```

The last merge is recorded in one line in `~/.local/state/demiarch/brave-defaults.log`.
`~/.local/state/demiarch/brave-defaults.json` remembers the defaults from the last merge,
so demiArch can tell which settings you changed.
