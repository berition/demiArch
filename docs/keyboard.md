# Keyboard and Num Lock

Num Lock is on by default on the login screen and in both Floating and Tiling desktop
modes, so the numeric keypad types numbers. You can still press the Num Lock key to
switch the keypad between numbers and navigation.

To stop turning Num Lock on when your desktop starts, open **Settings → Keyboard & Mouse** and
turn off **Start with Num Lock on**. Turning this setting on enables Num Lock right away.
Turning it off does not switch off Num Lock immediately: press the Num Lock key, or log
out and back in. The switch controls only your desktop account. It saves
`input:numlock_by_default`.

To stop turning Num Lock on at the login screen, open **Settings → Login Screen** and turn
off **Start with Num Lock on**. Press **Apply**, enter your password, and press **Confirm**. This setting
applies to the login screen for everyone using this computer, the next time that screen
starts, and is independent of the Keyboard setting. Resetting Login Screen settings to
defaults turns Num Lock back on there.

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

## Login screen settings

Open **Settings → Login Screen** to change the login screen. The preview updates as you
change settings, but nothing is saved until you apply the changes.

1. Change the settings you want.
2. Press **Apply**. The button turns into a password field. Enter your password and press
   **Confirm**, or press **Cancel** to keep the changes without saving.
3. The page shows **Applying…** and then **Applied**. If the password is wrong, enter it
   again. If saving fails, the page shows why and keeps your changes.

Press **Discard** before saving to go back to the saved settings.

## Login screen preview

You can save a picture of your current login screen to see how its colors and animations
look. This command only creates an image; it does not change your login screen settings and
does not need `sudo`.

```bash
~/.config/hypr/ly-settings.sh preview --png login-screen.png
~/.config/hypr/ly-settings.sh preview --png login-screen.png --frame 20 --size 1000x660
~/.config/hypr/ly-settings.sh preview --png login-screen.png --config ./config.ini --highlight border
```

All of these options are optional apart from `--png`:

- `--png OUT` sets where to save the image.
- `--frame N` advances the animation by N frames first. The default is 0.
- `--config PATH` uses another ly config file instead of your current one.
- `--size WxH` sets the image size in pixels. Without it, the image is 1920x1072.
- `--cells COLSxROWS` sets the console size the picture is laid out for. The default is
  240x67, a 1920x1080 screen with the 8x16 console font. The picture is then scaled to
  the image size, so its proportions match a real login screen.
- `--highlight REGION` marks one part of the screen: `box`, `border`, `hints`,
  `background`, `animation` or `clock`. It draws a dashed outline without changing the colors inside that part.

The picture uses a fixed time so that the same settings always produce the same image.
For `dur_file`, the preview shows a still frame with a note.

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

The login screen setting is `numlock = true` in `/etc/ly/config.ini`. From the command line:

```bash
~/.config/hypr/ly-settings.sh get numlock
sudo ~/.config/hypr/ly-settings.sh set numlock false
sudo ~/.config/hypr/ly-settings.sh set numlock true
```

The saved login screen choice is kept as `numlock = false` or `numlock = true` in
`/etc/ly/config.ini.demiarch-overrides`. `demiarch update` runs converge, which installs both
managed defaults and keeps saved desktop choices and saved Login Screen settings. Older
saved Login Screen settings that do not contain `numlock` keep their other choices and get
the new default, `numlock = true`.
