# Keyboard and Num Lock

Num Lock is on by default on the login screen and in both Floating and Tiling desktop
modes, so the numeric keypad types numbers. You can still press the Num Lock key to
switch the keypad between numbers and navigation.

To stop turning Num Lock on when your desktop starts, open **Settings → Keyboard** and
turn off **Start with Num Lock on**. Turning this setting on enables Num Lock right away.
Turning it off does not switch off Num Lock immediately: press the Num Lock key, or log
out and back in. The switch controls only your desktop account. The login screen always
starts with Num Lock on. This setting is the same one shown as **Numlock By Default** in
**Settings → Advanced**.

**Reset to defaults** in Keyboard settings turns the desktop Num Lock default back on and
also resets the other keyboard, mouse, and touchpad settings in that window.

## Command line

```bash
~/.config/hypr/keyboard.sh numlock               # show the current setting
~/.config/hypr/keyboard.sh numlock --json        # the same, as JSON
~/.config/hypr/keyboard.sh numlock off --dry-run # try the change without saving
~/.config/hypr/keyboard.sh numlock off           # do not enable Num Lock at desktop start
~/.config/hypr/keyboard.sh numlock on            # enable Num Lock at desktop start
~/.config/hypr/keyboard.sh numlock default       # remove the saved choice
```

## Configuration and updates

`~/.config/hypr/input.lua` sets `input.numlock_by_default = true`. A saved choice is stored
as `input:numlock_by_default` in `~/.config/demiarch/hyprland-settings.json` (or the same
path under `XDG_CONFIG_HOME`), for example:

```json
{
  "input:numlock_by_default": false
}
```

The generated `hyprland-settings.lua` beside it is loaded after the default input settings.
Hyprland applies a changed Num Lock setting to connected keyboards when its configuration
is reloaded.

The login screen setting is `numlock = true` in `/etc/ly/config.ini`. `demiarch update`
installs both managed defaults and keeps saved desktop choices and saved Login Screen
settings.
