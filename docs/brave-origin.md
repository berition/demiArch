# Brave Origin defaults

demiArch starts Brave Origin with its own settings for tabs, bookmarks, startup and new tabs.
All of them are ordinary browser settings. To change one, open Brave Origin's settings
(`brave://settings`). demiArch does not change your fonts.

## Default settings

- **Tabs:** tabs appear vertically on the right, in a collapsed sidebar that expands when you
  point at it. Each window remembers whether its sidebar is expanded. Tabs have no close
  buttons, the toolbar has no button to show or hide the sidebar, and tabs are not grouped
  into a tree. With vertical tabs, the window title bar does not show the page title.
- **Bookmarks:** the bookmarks button and the bookmarks bar are hidden. If you show the
  bookmarks bar, it includes tab groups.
- **Toolbar and window:** the Labs button is pinned to the toolbar, the Home button is
  hidden, and Brave uses the system window frame.
- **Startup:** Brave opens a new tab when it starts, instead of restoring the previous session.
- **New tabs:** if you set a custom page under Appearance in Brave Origin, a new tab opens
  that page. If you haven't, it opens Brave Origin's own new tab page.
- **Known limit:** every account's themed new tab page uses the same local port, so when two
  people are logged in at once, only the first person's new tab server can start.

## What happens after an update

Installing Brave Origin and running `demiarch update` or `demiarch rebuild` apply the
current defaults. A setting you haven't changed gets the new default. A setting you changed
stays the way you set it, even if you changed it back to Brave Origin's original setting.

The first time demiArch applies a default, it changes that setting only if it is unset or
still Brave Origin's own default.

Two settings, the hidden Home button and opening a new tab at startup, are recommended
policies in `/etc/brave/policies/recommended/demiarch.json`. These are defaults too: you can
change them in Brave Origin, and Brave keeps your choice.

A new profile gets these settings from `/opt/brave-origin-bin/initial_preferences`, and
existing profiles are updated directly in
`~/.config/BraveSoftware/Brave-Origin/Default/Preferences`. A setting that demiArch stops
shipping is left as it is.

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
