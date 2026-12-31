# Custom demiarch-cursor packs

## Quick start

### What is a cursor pack?

A **cursor pack** is a folder of cursor pictures that changes how your mouse
pointer looks. demiArch draws the pointer with its own built-in shapes, which
smoothly change from one shape into the next and take on the colors of your
desktop. A cursor pack swaps some or all of those shapes for pictures you
choose.

You only need to provide the pictures you want to change. Any cursor you leave
out keeps the built-in demiArch look.

### Two ways to change your pointer

**Settings -> Cursor** offers two kinds of custom looks:

| | demiArch cursor packs | Standard cursor themes |
| --- | --- | --- |
| What you provide | One still PNG picture for each cursor shape | A ready-made cursor theme (Xcursor or Hyprcursor) |
| Changing shape | Smoothly morphs from one shape into the next | Switches straight to the new shape |
| Colors | Follows your desktop colors, which come from your wallpaper (simple one-color pictures are recolored; full-color pictures keep their own colors) | Keeps the theme's own colors |
| Moving pictures | No looping animation for a single shape | Can play looping animated cursors |

Choose a cursor pack if you want your own shapes with smooth morphing and
colors that match your desktop. Choose a standard cursor theme if you want
looping animated cursors. The technical details are in
[Cursor packs and standard cursor themes](#cursor-packs-and-standard-cursor-themes).

### Use a cursor pack you downloaded

1. Open **Settings** with the `dA` button in the top-left corner, then
   open **Cursor**. You can also run `~/.config/hypr/cursor.sh` in a terminal.
2. Make sure **Use demiarch-cursor** is switched on. Packs only show while
   demiarch-cursor draws the pointer.
3. Scroll to the **demiarch-cursor packs** card.
4. If the pack came as a downloaded file (a compressed archive such as a
   `.zip`), click **Import pack archive...** and pick the file. If it came as
   a folder, click **Import pack folder...** and pick the folder.
5. The pack appears in the list. Click its name to use it. Your pointer
   changes right away.

Importing only adds the pack to the list. It does not switch to it, so
remember step 5.

You can also copy a pack folder straight into
`~/.config/demiarch/cursors/`. It shows up in the list the next time the
Cursor window refreshes.

### Make your own cursor pack

1. **Draw your cursors.** Make one PNG picture for each cursor you want to
   change. A PNG is a common picture format that every image editor can save.
   Square pictures work best, for example 64 x 64 or 128 x 128 pixels. Leave
   the area around the cursor see-through (transparent) if your editor can do
   that; otherwise draw a dark cursor on a light background.
2. **Name each picture after the cursor it replaces.** For example,
   `default.png` is the normal arrow, `pointer.png` is the hand shown over
   links, and `text.png` is the text cursor. The full list of names is in
   [Cursor states](#cursor-states).
3. **Put the pictures in one folder.** Give the folder a simple name, such as
   `my-pack`, using only letters, numbers, dots, dashes, and underscores.
4. **Add the folder.** In **Settings -> Cursor**, on the
   **demiarch-cursor packs** card, click **Import pack folder...** and pick
   your folder.
5. **Use it.** Click your pack's name in the list.

You do not need to draw every cursor. Any cursor you skip keeps the built-in
demiArch shape.

To fine-tune a pack, for example to choose where a cursor clicks or to keep a
picture's own colors, see [`cursor.json`](#cursorjson).

### Switch back or remove a pack

- **Switch back to the built-in look:** on the **demiarch-cursor packs** card,
  click **Built-in shapes**.
- **Switch to another pack:** click that pack's name.
- **Remove a pack:** click **Remove** next to it. If that pack was in use, the
  built-in shapes come back automatically.

### If something does not work

- **The pack shows "invalid" and cannot be picked.** One of its pictures or
  its settings file has a problem. Run
  `~/.config/hypr/cursor.sh pack validate PACK-NAME` in a terminal to see
  why. See [Troubleshooting](#troubleshooting).
- **Nothing changed after importing.** Importing does not select the pack.
  Click its name in the list.
- **The pack list has no effect.** Check that **Use demiarch-cursor** is on.

### Why some apps show a different pointer

Most windows on the desktop use the pointer that demiArch draws, so a new
cursor pack shows up there right away. Some apps draw the pointer
themselves instead. Steam, some web browsers and other apps built with web
technology, apps installed as Flatpaks, and many games can do this.

These apps look up a standard cursor theme when they start, and they do not
read cursor packs. So they can show a pointer that looks different from
your pack, and an app that was already open can keep showing the pointer it
loaded when it started.

The simple fix:

- **Close the app completely and open it again.** This is usually enough.
- **If it still shows the old pointer, log out and log back in.** Some
  cursor settings are only read when you log in.
- **Many games draw their own pointer inside the game.** Restarting will
  not make those games use your cursor pack or the system cursor.

The technical details are in
[Apps that draw their own pointer](#apps-that-draw-their-own-pointer).

---

## Technical Reference

### Overview

demiarch-cursor draws the pointer from built-in shapes that morph into each
other and follow the desktop colors. A cursor pack replaces some or all of
those shapes with PNG images. Each image is converted to a signed distance
field (SDF) when the pack loads, so custom shapes still morph and, in mask
mode, still take the theme colors.

Packs live in `~/.config/demiarch/cursors/<pack-name>/` (or
`$XDG_CONFIG_HOME/demiarch/cursors/<pack-name>/` when `XDG_CONFIG_HOME` is
set). Install, check, and select them with `cursor.sh pack ...` or from
**Settings -> Cursor**.

### Cursor packs and standard cursor themes

| | demiarch-cursor packs | Xcursor / Hyprcursor themes |
| --- | --- | --- |
| Source | One static PNG per cursor state in a pack folder | A theme folder with `cursors/` (Xcursor) or `hyprcursors/` (Hyprcursor) |
| When it is shown | While **Use demiarch-cursor** (`plugin:demiarch_cursor:enabled`) is on | When demiarch-cursor is off, and by apps that draw their own cursors |
| Transitions | Morphs between states over the morph duration; pack shapes always use the linear SDF blend | No shape morphing |
| Colors | Mask shapes are recolored from the matugen palette; full-color shapes keep their pixels | The theme's own pixels |
| Animation | No per-state frame animation. The `wait` state spins its image continuously, as the built-in `wait` shape does | Looping animated cursors are supported by the theme formats on Hyprland |
| Settings card | **demiarch-cursor packs** | **Cursor theme** and **Import cursor theme** |

The generated `demiarch` Xcursor theme (`cursor.sh generate`, written to
`~/.local/share/icons/demiarch`) is built from the built-in demiarch-cursor
shapes and the matugen palette. It does not include pack images, so apps that
draw their own cursor from the Xcursor theme show the built-in shapes.

### Pack layout

A pack is one folder. The folder name is the pack name unless you pass
`--name`.

```text
my-pack/
  cursor.json        optional metadata
  default.png
  pointer.png
  text.png
  resize-ns.png      or ns-resize.png
  resize-ew.png      or ew-resize.png
  resize-nwse.png    or nwse-resize.png
  resize-nesw.png    or nesw-resize.png
  move.png
  grab.png
  grabbing.png
  crosshair.png
  not-allowed.png
  wait.png
```

A pack needs at least one usable state image. Any state without an image uses
the built-in demiarch-cursor shape for that state.

The same folder can be packed as an archive. Supported formats are
`.tar.gz`, `.tgz`, `.tar.xz`, `.txz`, `.tar.bz2`, `.tbz2`, `.tbz`,
`.tar.zst`, `.tzst`, `.tar`, and `.zip`. `.tar.zst` and `.tzst` need
`zstd`. The pack files may be at the archive root or inside a folder (nested
folders are searched up to four levels). An archive that contains more than
one pack is refused; install each pack separately. When the pack files are at
the archive root, the pack name comes from the archive file name without its
suffix.

#### Pack names

A pack name starts with a letter or digit, is at most 64 characters, and uses
only letters, digits, `.`, `_`, and `-`. `builtin` is reserved for the built-in
shapes.

#### Images

| Rule | Value |
| --- | --- |
| Format | PNG only |
| Size | 8 to 512 pixels on each side |
| File size | at most 8 MB per image |
| Shape | must not be fully transparent or fully filled |
| Links | images and the pack folder must be regular files and folders, not symlinks |

Square images are simplest. A non-square image is centered on a square canvas
whose side is the longer side.

How the shape is read:

- If the PNG has an alpha channel that is not fully opaque, the alpha channel
  is the shape. Transparent pixels are outside the cursor.
- If the PNG has no usable alpha, dark pixels on a light background form the
  shape.

SVG and other formats are not read directly. Export them to PNG first.

#### Cursor states

| State | File | Alternate file |
| --- | --- | --- |
| `default` | `default.png` | |
| `pointer` | `pointer.png` | |
| `text` | `text.png` | |
| `resize-ns` | `resize-ns.png` | `ns-resize.png` |
| `resize-ew` | `resize-ew.png` | `ew-resize.png` |
| `resize-nwse` | `resize-nwse.png` | `nwse-resize.png` |
| `resize-nesw` | `resize-nesw.png` | `nesw-resize.png` |
| `move` | `move.png` | |
| `grab` | `grab.png` | |
| `grabbing` | `grabbing.png` | |
| `crosshair` | `crosshair.png` | |
| `not-allowed` | `not-allowed.png` | |
| `wait` | `wait.png` | |

PNG files that do not name a state are ignored, with a warning. To use a file
with another name, such as `hand.png`, map it in `cursor.json`.

Cursor names that apps request are mapped to these states. For example,
`left_ptr` and `arrow` use `default`, `hand2` and `pointing_hand` use
`pointer`, `xterm` and `ibeam` use `text`, `fleur` uses `move`,
`watch` and `progress` use `wait`, and `no-drop` and `forbidden` use
`not-allowed`.

### `cursor.json`

`cursor.json` is optional and must be a JSON object of at most 64 KB.

```json
{
  "name": "My pack",
  "color_mode": "auto",
  "hotspot": [0.1, 0.1],
  "scale": 1.0,
  "states": {
    "default": { "hotspot": { "x": 4, "y": 2, "unit": "px" } },
    "pointer": "hand.png",
    "text": { "image": "ibeam.png", "color_mode": "mask", "scale": 0.9 },
    "wait": { "color_mode": "color" }
  }
}
```

| Key | Meaning |
| --- | --- |
| `name` | Display name. Optional string. The folder name is still the pack name used by commands. |
| `color_mode` | Default color mode for every state: `auto`, `mask`, or `color`. |
| `hotspot` | Default hotspot for every state. |
| `scale` | Default scale for every state, from `0.25` to `2`. `1` is the normal size. |
| `states` | Per-state overrides, keyed by state name. |

A state entry is either a PNG file name inside the pack, or an object with any
of `image`, `color_mode`, `hotspot`, and `scale`. A per-state value overrides
the pack default. Resize states also accept the alternate key, for example
`ns-resize` for `resize-ns`. An image name must be a `.png` file directly
inside the pack, start with a letter or digit, and use only letters, digits,
`.`, `_`, and `-`.

Validation (`cursor.sh pack validate` and install) treats unknown keys and
unknown state names as warnings and ignores them. It rejects invalid JSON, a
non-string `name`, an unknown `color_mode`, a hotspot outside its range, a
scale outside `0.25`-`2`, or a state that names a missing image, and marks the
pack invalid.

The plugin loader is more lenient with a pack that was copied into place by
hand: an invalid value inside one state entry skips that state with a warning,
so that state uses the built-in shape. An invalid top-level `color_mode`,
`hotspot`, `scale`, or `states`, or invalid JSON, makes the plugin skip the
whole pack and use the built-in shapes.

#### Hotspots

The hotspot is the point that clicks. It defaults to the center of the image.

- `[x, y]`: normalized, each value from `0` to `1`. `[0, 0]` is the top-left
  corner and `[1, 1]` is the bottom-right corner of the square canvas.
- `{ "x": ..., "y": ..., "unit": "normalized" }`: the same normalized range.
- `{ "x": ..., "y": ..., "unit": "px" }`: pixels from the top-left of that
  state's image.

During a morph, the hotspot moves smoothly from the old state's hotspot to the
new state's hotspot.

#### Scale

`scale` changes the size of the image inside the cursor canvas, from `0.25`
(a quarter size) to `2` (double size). The overall cursor size is still set by
the demiarch-cursor **Size** setting.

#### Color modes and theming

| `color_mode` | Behavior |
| --- | --- |
| `auto` | Default. Full-color art keeps its own colors. A monochrome image is treated as a mask and recolored from the desktop palette. An image counts as full-color when any drawn pixel's color channels differ by more than 24. |
| `mask` (also `mono`, `theme`) | Always recolor the shape from the desktop palette, even if the image has colors. |
| `color` (also `full`, `original`) | Always keep the image's own colors. |

Mask shapes use the distance field, so they morph into the next shape and
follow palette changes. Full-color shapes keep their pixels and blend during a
morph. Full-color shapes are drawn without the themed outline.

### Morphing with custom packs

demiarch-cursor has two morph styles for the built-in shapes, set by
**Morph style** in **Settings -> Cursor** or `cursor.sh set morph-style
parametric|blend`:

- `parametric` (default) deforms the built-in ring shapes continuously, so
  they stay in one piece.
- `blend` uses the linear SDF blend `da + (db - da) * t`.

Custom pack shapes always use the linear SDF blend, whichever morph style is
selected. When a morph starts or ends on a state that the pack provides, the
transition blends the two distance fields linearly. The parametric morph is
only used when both states of the transition use built-in shapes. The same
applies to the built-in `default` <-> `pointer` transition, which grows a
center dot: if the pack replaces `default` or `pointer`, that transition also
uses the linear blend. States the pack leaves out still use their built-in
shapes, so a transition between two built-in states keeps the selected morph
style.

The `wait` image of a pack spins continuously, like the built-in `wait`
shape. Packs do not play frame-by-frame animation.

### Fallback

- A state the pack leaves out uses the built-in shape.
- A state whose image is broken is skipped, and that state uses the built-in
  shape.
- If the selected pack is missing or cannot be loaded, demiarch-cursor uses the
  built-in shapes.
- Removing the active pack, or selecting `builtin`, returns to the built-in
  shapes.

The plugin checks the pack folder, `cursor.json`, and its images for changes
and reloads the pack when they change, so editing a pack in place takes effect
without logging out.

### Command-line interface

Commands are available through `~/.config/hypr/cursor.sh`:

```text
cursor.sh pack status [--json]                 active pack, installed packs, paths, last action
cursor.sh pack list [--json]                   installed packs
cursor.sh pack validate [NAME|PATH] [--json]   check an installed pack, a folder, or an archive
cursor.sh pack install PATH [--name NAME] [--replace] [--dry-run] [--json]
cursor.sh pack select NAME|builtin [--dry-run] [--json]
cursor.sh pack remove NAME [--dry-run] [--json]
cursor.sh pack log [--json]                    last pack action
```

`cursor.sh pack --help` prints this list. `packs` is accepted for `pack`,
`import` for `install`, `use` for `select`, and `uninstall` for `remove`.
`cursor.sh pack select` also accepts `none` and `default-shapes` for
`builtin`.

Output is one short line per pack or action, plus a line for each warning.
`--json` prints the same result as JSON. `--dry-run` reports what install,
select, or remove would do and changes nothing. A failed command exits with
status 1 and prints the reason.

Examples:

```bash
# See the active pack and every installed pack
cursor.sh pack status

# Check a folder or an archive before installing it
cursor.sh pack validate ./my-pack
cursor.sh pack validate ./my-pack.tar.gz

# Preview an install, then install
cursor.sh pack install ./my-pack --dry-run
cursor.sh pack install ./my-pack
cursor.sh pack install ./downloads/my-pack.zip --name my-pack

# Replace a pack that is already installed
cursor.sh pack install ./my-pack --replace

# Select a pack, or go back to the built-in shapes
cursor.sh pack select my-pack
cursor.sh pack select builtin

# Remove a pack. If it was active, the built-in shapes are restored.
cursor.sh pack remove my-pack

# Last pack action
cursor.sh pack log
```

Installing a pack does not select it. Run `cursor.sh pack select NAME`
afterwards.

The selected pack is stored as `plugin:demiarch_cursor:pack` in
`~/.config/demiarch/hyprland-settings.json`. Changing other cursor settings,
such as `cursor.sh set size 40`, leaves that selection in place. The generated
`~/.config/demiarch/hyprland-settings.lua` sets `plugin.demiarch_cursor.pack`.
Selecting a pack saves the setting and reloads Hyprland. The last pack action
is recorded in `~/.local/state/demiarch/cursor-packs.log` (or under
`$XDG_STATE_HOME`), which keeps the last 20 actions.

### Settings

Open **Settings → Cursor** from the `dA` button or run `cursor.sh`. The
**demiarch-cursor packs** card lists **Built-in shapes** and every installed
pack. Choose a pack to use it. **Import pack archive...** and
**Import pack folder...** install a pack with the same checks as
`cursor.sh pack install`, and do not select it. Each installed pack shows how
many states it provides, and has a **Remove** button. An invalid installed
pack is shown as invalid and cannot be selected.

Packs are only drawn while **Use demiarch-cursor** is on. When it is off, the
selected **Cursor theme** is used instead.

### Safety checks

Install and validation refuse:

- a symlinked source, pack folder, manifest, or image
- an archive member whose path leaves the pack (`..`, an absolute path, or a
  Windows drive path)
- an archive that unpacks to more than 100 MB, has more than 5000 entries, or
  has a member larger than 32 MB
- a symlink that points outside the pack
- a pack name that is a path or `builtin`
- a manifest image name that is not a `.png` file inside the pack
- a symlinked `~/.config`, `~/.config/demiarch`, or packs folder

### Apps that draw their own pointer

demiarch-cursor draws the pointer for windows that ask the compositor for a
cursor shape. Some apps load a cursor theme themselves and draw the pointer
on their own. Those apps use an Xcursor theme, not demiarch-cursor packs.

#### Steam and other XWayland apps

Steam's interface and other apps that run through XWayland read an Xcursor
theme when they start. They look for it through:

- the `XCURSOR_THEME` and `XCURSOR_SIZE` environment variables
- `~/.icons/default/index.theme`, whose `Inherits` line names the default
  theme
- the theme's cursor files in `~/.local/share/icons/<theme>/cursors/`,
  `~/.icons/<theme>/cursors/`, or a system icon folder such as
  `/usr/share/icons/<theme>/cursors/`

They do not load demiarch-cursor PNG packs. They also cannot load a
Hyprcursor-only theme, which stores its files in `hyprcursors/` instead of
`cursors/`.

Which theme they get depends on the cursor settings:

- While **Use demiarch-cursor** is on and no cursor theme has been chosen,
  demiArch points these apps at the generated `demiarch` Xcursor theme in
  `~/.local/share/icons/demiarch`, when that theme is installed. It is built
  from the built-in demiarch-cursor shapes and the matugen palette, and it
  does not include pack images, so these apps show the built-in shapes even
  while a pack is selected.
- A cursor theme chosen in **Settings -> Cursor** is used instead.
- When demiarch-cursor is off and no theme was chosen, the theme is
  `Adwaita`.

Cursor settings writes the theme and size for apps in several places:

| Location | What is written |
| --- | --- |
| `~/.config/environment.d/90-demiarch-cursor.conf` | `XCURSOR_THEME`, `HYPRCURSOR_THEME`, `XCURSOR_SIZE`, `HYPRCURSOR_SIZE` |
| GTK 3 and GTK 4 `settings.ini` | `gtk-cursor-theme-name`, `gtk-cursor-theme-size` |
| `~/.icons/default/index.theme` | `Inherits=<theme>` |
| gsettings `org.gnome.desktop.interface` | `cursor-theme`, `cursor-size` |

Hyprland itself sets `XCURSOR_THEME`, `HYPRCURSOR_THEME`,
`XCURSOR_SIZE`, and `HYPRCURSOR_SIZE` for the programs it starts, from
`visuals.lua` and the generated `hyprland-settings.lua`.

An app that is already running keeps the cursor it loaded when it started.
Restart the app to load the current theme. `environment.d` is read when the
user session starts, so log out and back in when a program was started with
the environment from login.

#### Electron, Chromium, and Qt apps

Electron and Chromium apps, and Qt apps, read the cursor theme and size from
`XCURSOR_THEME` and `XCURSOR_SIZE`, and from the GTK cursor settings, when
they start. They keep that choice for as long as they run. Restart the app
after changing the cursor theme or size. If the app was started with the
environment from login, log out and back in so it starts with the updated
values from `environment.d`.

Like XWayland apps, they do not use cursor pack PNGs.

#### Flatpak apps

A Flatpak app runs in a sandbox. To use a cursor theme installed for the
user, it needs read access to the folders where user themes are stored:
`~/.local/share/icons` (the `xdg-data/icons` folder) and `~/.icons`. If
the sandbox cannot read those folders, the app can only use a theme that is
available inside the sandbox, which can look like a default pointer.
demiArch does not change Flatpak permissions. After giving a Flatpak app
read access to those folders, restart the app.

#### Games and custom pointers

Some games and apps draw the pointer themselves as part of their own
picture, instead of asking the system for a cursor. Those pointers ignore
the system cursor theme, Hyprcursor themes, and demiarch-cursor packs.
Restarting the app or logging in again does not change a pointer that the
game draws itself.

### Troubleshooting

| Symptom | Cause and fix |
| --- | --- |
| A pack is listed as invalid | Run `cursor.sh pack validate NAME` and read the errors. Common causes are a non-PNG image, an image outside 8-512 pixels, a fully transparent or fully filled image, or a `cursor.json` error. |
| A picture is ignored | Its file name does not match a state. Rename it to a state name, or map it in `cursor.json` under `states`. |
| One cursor still shows the built-in shape | The pack has no image for that state, or that state's image was skipped. `cursor.sh pack status` and `cursor.sh pack validate NAME` show which states a pack provides. |
| `pack already installed` | Use `cursor.sh pack install PATH --replace`, or remove the old pack first. |
| The pack is installed but the pointer did not change | Installing does not select a pack. Select it in **Settings -> Cursor** or with `cursor.sh pack select NAME`. |
| Selecting a pack has no visible effect | **Use demiarch-cursor** is off. Turn it on. |
| `source contains more than one pack` | The archive or folder holds several packs. Install each pack folder separately. |
| Steam or another app still shows the old or default pointer | The app draws its own cursor from the Xcursor theme and does not use cursor packs, or it was started before the change. Restart the app, then log out and back in if it still shows the old pointer. See [Apps that draw their own pointer](#apps-that-draw-their-own-pointer). A Flatpak app may be unable to read `~/.local/share/icons` or `~/.icons`. A game that draws its own pointer will not use the system cursor. |


## Cursor trails

Cursor trails are an optional effect that follows the pointer. They are off by default
and do not change your pointer itself. All trails can appear on every monitor
and let clicks pass through to the windows below. The default is a ribbon.

### Use the Cursor settings page

1. Open **Settings → Input → Cursor** and scroll to **Cursor trails**.
2. Choose a **Cursor trail preset**. Your own presets appear in the same list.
3. Move the sliders to change the size, the number of particles or the length of the
   trail, and how long it takes to fade.
4. Check the preview at the bottom of the card. Turn on **Use cursor trails** to see
   the trail behind your pointer.

Choices save automatically. The preview works even while trails are off. If trails
are on but paused, the card explains why. Changes made with the commands below also
appear on this page.

When your trail settings differ from the defaults, including when trails are turned
on, the card shows **Modified**. Press **Reset** to restore the default ribbon and
turn trails off.

To turn trails on and off from a terminal, run:

```bash
demiarch cursor-trails on
demiarch cursor-trails status
demiarch cursor-trails off
```

To choose another trail, run one of these commands:

```bash
demiarch cursor-trails set particles
demiarch cursor-trails set ribbon
demiarch cursor-trails set tether
```

Once enabled, trails also start when you log in. Changes to the preset, settings and
desktop colors apply immediately.

### Look at the built-in trails

Run these commands in a terminal:

```bash
demiarch cursor-trails status
demiarch cursor-trails list
demiarch cursor-trails show particles
demiarch cursor-trails preview ribbon
```

- `particles` leaves small fading dots or shapes behind the pointer.
- `ribbon` leaves a smooth line that narrows and fades toward its end. The built-in
  `ribbon` is 9 pixels wide at the pointer, up to 360 pixels long, and fades after
  330 milliseconds.
- `tether` draws a springy line from the pointer to points that follow behind it.

`preview` prints a short description of a sample movement. Add `--json` to any of these
commands to get the same information in JSON format. These commands only read files.

The ID of a preset is its file name without `.json`. If a built-in preset and one of
yours have the same ID, use `builtin:particles` or `user:particles`. Plain
`particles` works only when there is one preset with that ID.

### Save your cursor trail choices

Choose a preset and adjust it:

```bash
demiarch cursor-trails set particles
demiarch cursor-trails config size 5
demiarch cursor-trails config amount 10
demiarch cursor-trails config fade 700
demiarch cursor-trails status
```

Choosing a preset does not enable trails. Use `demiarch cursor-trails on` to start
trails, or `demiarch cursor-trails off` to stop them.

Add `--dry-run` to any command that changes settings or presets to see what it would do
without saving anything:

```bash
demiarch cursor-trails set tether --dry-run
```

The result also says whether the background process would need to start or stop
(`daemon=start`, `daemon=stop` or `daemon=none`). A dry run never starts or stops it.

| Command | What it does |
| --- | --- |
| `config size VALUE` | Sets the ribbon width or the size of particles and tether points, from 1 to 32 |
| `config amount VALUE` | Sets particle density (1-100), or ribbon or tether length (10-500) |
| `config fade VALUE` | Sets how long the trail lasts, from 100 to 2000 milliseconds |
| `config fps VALUE` | Sets the frame-rate limit, from 1 to 60; the default is 30 |
| `reset` | Restores default settings and turns trails off; keeps your own presets |
| `log` | Shows the last 20 saved actions, oldest first |

These adjustments apply on top of the selected preset without changing the preset
itself. Use `config size default` to remove an adjustment. Choosing another preset keeps
adjustments that fit it and removes any that do not. `show` and `preview` describe the
preset itself, without these adjustments.

Settings are saved in `$XDG_CONFIG_HOME/demiarch/cursor-trails.json` when
`XDG_CONFIG_HOME` is an absolute path, and otherwise in
`~/.config/demiarch/cursor-trails.json`. For example:

```json
{
  "version": 1,
  "enabled": false,
  "preset": "builtin:particles",
  "fps": 30,
  "overrides": {"size": 5, "amount": 10, "fade": 700}
}
```

Each successful change is recorded in the last-action log,
`~/.local/state/demiarch/cursor-trails.log`. If `XDG_STATE_HOME` is an absolute path,
the log is `$XDG_STATE_HOME/demiarch/cursor-trails.log`. Only the last 20 actions are
kept. The log does not record pointer positions. Dry runs and rejected commands do not
write to it. All commands accept `--json`.

Apps connected through ~demiarch mcp~ can read these settings by name, such as
`cursor/trails-enabled`, `cursor/trails-preset`, `cursor/trails-size`,
`cursor/trails-amount` and `cursor/trails-fade`. Changing them requires
`demiarch mcp --allow-writes`. Each change is logged, and `undo` restores all of the
cursor trail settings from before that change.

### Make your own trail preset

The easiest way is to copy a built-in preset and change the copy:

```bash
demiarch cursor-trails import tether --name my-trail
demiarch cursor-trails edit my-trail name "My Chain"
demiarch cursor-trails edit my-trail tether.points 8
demiarch cursor-trails set user:my-trail
```

`import` copies a preset or a JSON file, including its PNG sprite if it has one.
`--name` sets the new preset's ID. Importing never replaces an existing preset.
Built-in presets cannot be edited or removed. To remove one of your presets, run
`demiarch cursor-trails remove user:my-trail`. If it was selected, the default
`builtin:ribbon` is selected instead. Images in your preset folder are kept because
another preset may use them.

To remove a sprite from one of your presets, use
`demiarch cursor-trails edit my-trail tether.sprite null`.

You can also create a preset file by hand:

1. Create a folder and save a copy of a built-in preset to start from:

   ```bash
   mkdir -p ~/.local/share/demiarch/cursor-trails
   demiarch cursor-trails show tether --json > ~/my-trail.json
   ```

2. Open the copied file in a text editor and change it. For example:

   ```json
   {
     "version": 1,
     "name": "My Dots",
     "mode": "particles",
     "colors": "theme",
     "size": 3,
     "opacity": 0.45,
     "lifetime_ms": 500,
     "particles": {
       "shape": "dot",
       "density": 6,
       "drift": [0, -8],
       "gravity": 12
     }
   }
   ```

3. Check the file:

   ```bash
   demiarch cursor-trails validate ~/my-trail.json
   demiarch cursor-trails validate my-trail
   ```

   The second command works after you move the file into your preset folder.

4. Import the file with `demiarch cursor-trails import ~/my-trail.json`, or move it into
   `~/.local/share/demiarch/cursor-trails/`, then run
   `demiarch cursor-trails list`.

If you set `XDG_DATA_HOME` to an absolute path, your presets are in
`$XDG_DATA_HOME/demiarch/cursor-trails/`. Presets are data only. A preset with a mistake
is listed as `invalid`, along with the reason, and does not affect the other presets.

### Cursor trail preset fields

Only `version`, `name` and `mode` are required. Omitted optional fields use their
defaults. Sizes are in logical pixels. Preset files can be up to 16 KiB, and unknown
fields are rejected. The table lists the values used for omitted fields; the built-in
ribbon sets its own values, described above.

| Field | Values | Default |
| --- | --- | --- |
| `version` | `1` | Required |
| `name` | Display name, 1-64 characters | Required |
| `mode` | `particles`, `ribbon` or `tether` | Required |
| `colors` | `"theme"` to follow the desktop theme, or a list of 1-8 colors such as `["#A0B0C0"]` | `"theme"` |
| `size` | Diameter of particles and tether points, 1-32 | `3` |
| `opacity` | 0.05-1 | `0.45` |
| `lifetime_ms` | 100-2000 milliseconds | `500` |
| `particles`, `ribbon`, `tether` | Options for the chosen mode only; see below | Mode defaults |

| Mode | Option | Values | Default |
| --- | --- | --- | --- |
| `particles` | `shape` | `dot`, `star`, `spark`, `ember` | `dot` |
| `particles` | `density` | Particles for every 100 pixels of movement, 1-100; at most 120 particles exist at once | `6` |
| `particles` | `drift` | `[x, y]` speed in pixels per second, each -500 to 500 | `[0, -8]` |
| `particles` | `gravity` | Vertical acceleration in pixels per second squared, -1000 to 1000 | `12` |
| `ribbon` | `length` | Maximum length, 10-500 | `90` |
| `ribbon` | `start_width` | Width at the pointer, 1-32 | `5` |
| `ribbon` | `taper` | 0 keeps the same width; 1 narrows to a point | `1` |
| `tether` | `points` | Number of points behind the pointer, 1-32 | `5` |
| `tether` | `length` | Total length, 10-500 | `75` |
| `tether` | `slack` | 0 follows closely; 1 lets the chain lag before moving | `0.4` |
| `tether` | `bounce` | 0 settles quickly; 1 is springier | `0.1` |
| `particles`, `tether` | `sprite` | Optional PNG image in the preset folder, such as `"images/dot.png"` | Built-in shape |

A sprite must be a relative path and stay inside the folder containing the preset.
Links to images outside that folder are rejected. The image can be up to 512 by 512
pixels and 1 MiB.

### Use your own image

1. Copy a PNG image into your preset folder. A transparent image usually works best:

   ```bash
   mkdir -p ~/.local/share/demiarch/cursor-trails/images
   cp ~/Pictures/my-image.png ~/.local/share/demiarch/cursor-trails/images/my-image.png
   ```

2. Create a particle trail that uses the image:

   ```bash
   demiarch cursor-trails import particles --name my-images
   demiarch cursor-trails edit my-images particles.sprite images/my-image.png
   demiarch cursor-trails set user:my-images
   demiarch cursor-trails on
   ```

For a tether, use `tether.sprite` in the same way. The image keeps its own colors and
transparency and is drawn at the trail's `size`, up to 32 logical pixels. It is
loaded once and loaded again if the preset or the image changes.

If the image is missing, damaged or too large, the trail shows dots instead. To find
the problem, run:

```bash
demiarch cursor-trails log
demiarch cursor-trails validate my-images
```

Put a corrected image in the same place, or remove the image setting with
`demiarch cursor-trails edit my-images particles.sprite null`.

### Ribbon and tether examples

The following ribbon and tether options can replace the `mode` and `particles`
fields in the example above:

```json
"mode": "ribbon",
"ribbon": {"length": 90, "start_width": 5, "taper": 1}
```

```json
"mode": "tether",
"tether": {"points": 5, "length": 75, "slack": 0.4, "bounce": 0.1}
```

### Cursor trail status

`demiarch cursor-trails status` reads `~/.config/demiarch/cursor-trails.json`, or
`$XDG_CONFIG_HOME/demiarch/cursor-trails.json`, if that file exists. Without it, trails
are off, the preset is `builtin:ribbon`, and the frame-rate limit is 30. If a selected
preset is missing or invalid, status reports the problem and uses a built-in preset.
The last recorded action comes from `~/.local/state/demiarch/cursor-trails.log`, or
`$XDG_STATE_HOME/demiarch/cursor-trails.log`.

### When cursor trails pause

Every trail disappears when it finishes fading. They also pause automatically when the
focused window is fullscreen or a game, when the pointer's monitor shows a fullscreen
window, and when the pointer is over a game, including a windowed game. They resume
when that condition ends.

Turning on **Reduced Effects / Low-Power** stops the background process without
changing your saved choice:

```bash
demiarch reduced-effects on
demiarch reduced-effects off
```

Trails draw at up to 30 frames per second by default. You can set up to 60 with
`demiarch cursor-trails config fps 60`. On battery, the limit is 20. There are at most
120 particles, 128 ribbon points or 32 tether points. No trail lasts more than
2 seconds after the pointer stops. If the background process uses
too much processor time, it lowers its frame rate and, if needed, pauses. To try again
after such a pause, run `demiarch cursor-trails on`.

The `daemon` field in `status` says whether the background process is running.
With `--json`, `daemon` also contains its process ID. The `reason` field is one of:

| Reason | Meaning |
| --- | --- |
| `disabled` | Trails are off |
| `idle` | Trails are on and the pointer is still |
| `active` | A trail is visible |
| `fullscreen`, `game` | Paused for a fullscreen window or a game |
| `reduced-effects` | Reduced Effects / Low-Power is on |
| `cpu-limit` | Paused because the trail used too much processor time |
| `ipc-error` | Waiting for the desktop to respond |
| `stopped` | Trails are enabled, but the background process is stopped; run `demiarch cursor-trails on` |
| `no-session` | The choice is saved and applies when you log in to the desktop |
