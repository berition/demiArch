# Custom demiarch-cursor packs

demiarch-cursor draws the pointer from built-in shapes that morph into each
other and follow the desktop colors. A **cursor pack** replaces some or all of
those shapes with your own PNG images. Each image is converted to a signed
distance field when the pack loads, so custom shapes still morph smoothly and
still take the theme colors.

Packs live in `~/.config/demiarch/cursors/<pack-name>/`. Install, check, and
select them with `cursor.sh pack ...` or from **Settings -> Cursor**.

## Pack layout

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

The same folder can be packed as a `.tar.gz`, `.tar.xz`, `.tar.bz2`, `.tar.zst`,
or `.zip` archive. The archive may contain the pack files at its root or inside
one folder. An archive that contains more than one pack is refused; install
each pack separately.

### Pack names

A pack name starts with a letter or digit, is at most 64 characters, and uses
only letters, digits, `.`, `_`, and `-`. `builtin` is reserved for the built-in
shapes.

### Images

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

### Cursor states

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

PNG files that do not name a state are ignored, with a warning.

## `cursor.json`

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
`ns-resize` for `resize-ns`.

Unknown keys and unknown state names are ignored with a warning. Invalid JSON,
an unknown `color_mode`, a hotspot outside its range, a scale outside
`0.25`-`2`, or a state that names a missing image makes the pack invalid.

### Hotspots

The hotspot is the point that clicks. It defaults to the center of the image.

- `[x, y]`: normalized, each value from `0` to `1`. `[0, 0]` is the top-left
  corner and `[1, 1]` is the bottom-right corner.
- `{ "x": ..., "y": ..., "unit": "normalized" }`: the same normalized range.
- `{ "x": ..., "y": ..., "unit": "px" }`: pixels from the top-left of that
  state's image.

### Color modes and theming

| `color_mode` | Behavior |
| --- | --- |
| `auto` | Default. Full-color art keeps its own colors. A monochrome image is treated as a mask and recolored from the desktop palette. |
| `mask` (also `mono`, `theme`) | Always recolor the shape from the desktop palette, even if the image has colors. |
| `color` (also `full`, `original`) | Always keep the image's own colors. |

Mask shapes use the distance field, so they morph into the next shape and
follow palette changes. Full-color shapes keep their pixels and blend during a
morph.

## Fallback

- A state the pack leaves out uses the built-in shape.
- A state whose image is broken is skipped, and that state uses the built-in
  shape.
- If the selected pack is missing or cannot be loaded, demiarch-cursor uses the
  built-in shapes.
- Removing the active pack, or selecting `builtin`, returns to the built-in
  shapes.

## Command-line interface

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

The selected pack is stored as `plugin:demiarch_cursor:pack` in
`~/.config/demiarch/hyprland-settings.json`. Changing other cursor settings,
such as `cursor.sh set size 40`, leaves that selection in place. The generated
`~/.config/demiarch/hyprland-settings.lua` sets `plugin.demiarch_cursor.pack`.
The last pack action is recorded in
`~/.local/state/demiarch/cursor-packs.log`.

## Settings

Open **Cursor** from the `dA` Settings Hub or run `cursor.sh`. The
**demiarch-cursor packs** card lists **Built-in shapes** and every installed
pack. Choose a pack to use it. **Import pack archive...** and
**Import pack folder...** install a pack with the same checks as
`cursor.sh pack install`. An invalid installed pack is shown as invalid and
cannot be selected.

## Safety checks

Install and validation refuse:

- a symlinked source, pack folder, manifest, or image
- an archive member whose path leaves the pack (`..` or an absolute path)
- a symlink that points outside the pack
- a pack name that is a path or `builtin`
- a manifest image name that is not a `.png` file inside the pack
