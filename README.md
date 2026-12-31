# demiArch

**A polished Arch Linux + Hyprland desktop: install it from a USB stick,
make it yours from Settings, and keep it current with one command.**

Flash a USB stick once, answer a few plain questions, and get a complete
Arch Linux system with a finished Hyprland desktop: Floating and Tiling
modes you can switch on the fly, a native GTK3 bar and settings apps, and
colors drawn from your wallpaper. From then on, `demiarch update` brings
demiArch, the system packages, and every desktop setting back in line with
the current release.

<p align="center">
  <a href="https://github.com/berition/demiArch/releases/tag/iso-latest"><b>💿 Download the ISO</b></a> ·
  <a href="#install"><b>🚀 Install</b></a> ·
  <a href="https://psyberition.dev/dA/wiki/"><b>📖 Wiki &amp; documentation</b></a> ·
  <a href="https://github.com/berition/demiArch/releases"><b>📦 Releases</b></a>
</p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-0BSD-blue.svg" alt="License: 0BSD"></a>
  <a href="https://github.com/berition/demiArch/releases/latest"><img src="https://img.shields.io/github/v/release/berition/demiArch?sort=semver" alt="Latest release"></a>
  <a href="https://github.com/berition/demiArch/actions/workflows/build-iso.yml"><img src="https://img.shields.io/github/actions/workflow/status/berition/demiArch/build-iso.yml?branch=main&label=ISO%20build" alt="ISO build status"></a>
</p>

<p align="center">
  <img src="docs/images/desktop.webp" alt="The bare demiArch desktop with the default dA wallpaper and the native GTK3 demiarch-bar pills" width="100%">
</p>

<em>A fresh demiArch desktop: the default <code>dA</code> wallpaper and the floating <code>demiarch-bar</code> pills.</em>

## Why demiArch

- **A desktop that looks finished on day one.** Floating bar pills, native
  GTK3 settings apps, and a color palette generated from your wallpaper.
- **Floating or Tiling, your call.** One desktop, two modes, switched
  instantly and remembered across logins.
- **Settings without a terminal.** Displays, wallpapers, network, sound,
  Bluetooth, startup apps, and updates all have their own windows.
- **Updates you can trust.** System packages come from a tested Arch Linux
  Archive snapshot, and AUR packages are vetted before they build.
- **Hardware picked for you.** CPU microcode and graphics drivers (NVIDIA,
  AMD, or Intel, including laptops with two GPUs) are chosen from the
  hardware that is detected.
- **Reproducible, the Arch way.** `demiarch rebuild` makes the machine
  match the release again, with plain Arch underneath: pacman, the AUR,
  and your own files.

## Install

> **This always erases every disk you choose, completely.** demiArch does not
> dual-boot, does not keep or reuse old partitions, and does not install next
> to another system. Back up anything you want to keep first. A real install
> only starts from the installer ISO (or the official Arch ISO), shows the
> disks it will wipe, and waits for you to type `erase`. If an install stops
> partway, running it again starts over and wipes those disks again after a
> new confirmation.

demiArch is early. Read the review page — or a `--dry-run` plan on your own
machine — before you confirm.

The usual way is the netinstall USB stick. It boots straight into the guided
installer, so there is no shell and no command to type. The stick downloads the
newest release's `install.sh` bootstrap and checks its SHA-256 before running it.
If that fails, it checks and uses the installer stored on the stick. The bootstrap
then downloads the checksum-verified demiArch release.

You need a UEFI computer, a network connection, and one or more whole disks
you are willing to erase.

1. Download the ISO and its `.sha256` file from the
   [`iso-latest` release](https://github.com/berition/demiArch/releases/tag/iso-latest).
2. Check the image with `sha256sum -c` and that `.sha256` file (you can
   also verify the GitHub build provenance attestation with
   `gh attestation verify <iso> -R berition/demiArch`).
3. Write it to a USB stick with a tool that writes the image as is
   (balenaEtcher, Rufus in DD mode, or `dd`). This erases the stick.
4. Boot the computer from the stick in UEFI mode and pick **demiArch
   Installer**.
5. Follow the pages: connect to the network, let it set the clock and
   refresh Arch's signing keys, then answer the guided installer (a
   username, a hostname, which disks to use, which desktop and apps you
   want). A review page comes last. Nothing is erased until you type
   `erase`.

The first boot opens the login screen and starts the desktop you chose.

From the official Arch ISO, boot in UEFI mode, connect to the network, and
run the bootstrap instead:

```
curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh | bash
```

More ways to install: [from a terminal only](docs/install-terminal.md),
[from the official Arch ISO](#install-from-the-official-arch-iso), or
[in a virtual machine](docs/vm.md) first.

### Desktop choices

- **Hyprland** (the default) — the demiArch desktop, starting in Floating.
  Switch to Tiling any time after you log in.
- **Minimal** — the base system only, with a text login.

The **Which apps should come with the desktop?** page lets you tick what
you want. Brave Origin, Files (GNOME Files), btop, and Neovim are on by
default; Grok Bot, Spotify, Vesktop (Discord), and Steam are offered but
off, so nothing you have to log in to is installed unless you choose it.
Apps you leave out stay out: `demiarch update` does not bring them back.

## Features

### One desktop, two modes: Floating and Tiling

Floating windows with title bars and mouse-driven controls, or windows
tiled side by side and driven from the keyboard. Switch instantly with
**`Super+Alt+M`**, the Floating / Tiling button in the bottom-right panel,
or `demiarch mode toggle`. Your choice is kept across logins.

Both modes share the same keys, the same panels, familiar window controls
(title bar floating toggle, minimize, maximize, and close), in-place minimize and restore
from the taskbar with a funnel animation, and the global app menu of the
focused app in the top panel. `Super+/` shows every key.

<p align="center">
  <img src="docs/images/tiling.webp" alt="demiArch in Tiling mode: GNOME Files beside Ghostty running fastfetch" width="100%">
</p>

<em>Tiling mode, with Files and Ghostty side by side.</em>

<p align="center">
  <img src="docs/images/steam.webp" alt="demiArch in Floating mode with the Steam Library open" width="100%">
</p>

<em>Floating mode, with the Steam Library and the global app menu showing Steam.</em>

### A native GTK3 bar, Settings, and Power menu

The native GTK3 `demiarch-bar` draws six floating pills anchored to the
screen edges: the `dA` Settings button, window title, and global app
menu at the top left, the clock at the top center, Power at the top right,
Apps at the bottom left, one taskbar pill per workspace in the middle, and
the tray, status, and mode button at the bottom right. Each workspace pill
holds its open windows as cards, and the active workspace pops up. The bar
can auto-hide, and `Super+Shift+B` hides or shows it.

Click the `dA` button or press `Super+Ctrl+Space` in either Floating or
Tiling mode to open **Settings**, one window with a sidebar of categories.
The search field at the top of the sidebar finds settings on every page.
Less frequently used settings are in the **Advanced** section of their page.
The app launcher (`Super+Space`) has one **Settings** entry alongside your programs.
Sound, Network and Bluetooth also open as corner popups from their bar buttons.
Menus opened from a bar button sit flush in
their screen corner, with the selected row filled in your wallpaper accent.

While a bar or tray popup is open, its monitor is dimmed with a shade derived from the
wallpaper colors. The default is on, at an opacity of `0.20`. Change **Dim behind popups**
and **Popup dim strength** in Settings → Bar, or use the command line:

```sh
~/.config/hypr/bar.sh get popup_dim
~/.config/hypr/bar.sh set popup_dim off             # on or off
~/.config/hypr/bar.sh get popup_dim_opacity
~/.config/hypr/bar.sh set popup_dim_opacity 0.25    # 0 to 1
```

These values are stored in `~/.config/demiarch/bar.json` and apply to the next popup.
Clicking outside still dismisses the popup when dimming is off.

All bar, tray and corner panels share `CornerPanelWindow` and `FloatingPopupPlacer` in
`core/desktops/shared/hypr/demiarch_gtk.py`, matched by the single `bar-corner-panel`
rule in `rules.lua` (`org.demiarch.panel.<anchor>`) for unified placement, blur, open/close
fade, outside-click/cursor-leave dismissal, and panel switching. To add a new panel (such as
the local assistant anchored bottom-center), pass `anchor="bottom-center"` (normalized to
`"south"` -> `org.demiarch.panel.south`) to `CornerPanelWindow`.

The app launcher has a sort button to the right of its search
field. It lists items alphabetically (the default), by most used, or by most recent.
The launcher remembers its choice. Typing in the app launcher puts the best
match first. Settings pages keep a fixed order.

In the sort list, use the arrow keys to move between choices and Enter to apply one.
Escape closes the list and returns to the search field.

<p align="center">
  <img src="docs/images/power.webp" alt="The demiArch Power menu: Lock, Log out, Restart, Shut down, and Sleep" width="425">
</p>

<em>The Power menu (`Super+Escape`): Lock, Log out, Restart, Shut down, and Sleep.</em>

### Colors from your wallpaper

[matugen](https://github.com/InioX/matugen) builds a palette from the
current wallpaper and applies it across the desktop: Hyprland, the bar, the
GTK3 menus and settings windows, notifications, Ghostty, btop, and more.
Press `Super+Alt+B` for the next wallpaper in `~/Pictures/Wallpapers`, or
`Super+Alt+C` to take colors from what is on the screen. With no wallpapers
of your own, the default `dA` wallpaper is shown and the colors come from
it.

The **Color Scheme** dropdown in Wallpaper Manager chooses how matugen builds
these colors. **Expressive** is the default, including on a fresh install.
The first update with this change switches an existing install to Expressive
once. If you choose another scheme afterwards, that choice stays, and
**Modified** appears next to the dropdown; press **Reset** to go back to
Expressive.

The **Wallpaper Manager** is a thumbnail gallery for pictures and videos (`mpvpaper`
plays videos): preview or set any wallpaper, choose which ones rotate, and import new
ones by dropping them onto the window; **Add Wallpaper** opens the library in Files so
files can be dragged in. The top bar has a global **On / Custom / Off** control: On
rotates every wallpaper, Custom rotates only the ones switched on, and Off shows the
default `dA` wallpaper. Subfolders of `~/Pictures/Wallpapers` show up as folders;
create, rename, and delete them in the window, and use **Move** to put a wallpaper in a
folder, or drag a wallpaper onto a folder. A search bar filters wallpapers by name, and
Ctrl+Click or Shift+Click selects several wallpapers to switch them in or out of
rotation, move them to a folder, or delete them together. `wallpaper-manager.sh mode`,
`status`, `folders`, and `move` do the same from a terminal.

<p align="center">
  <img src="docs/images/btop.webp" alt="Full-screen btop system monitor themed with matugen colors from the wallpaper" width="100%">
</p>

<em>Full-screen `btop`, themed from the wallpaper.</em>

The rest of the look matches: `Papirus-Dark` icons, Maple Mono NF in its
cursive face across the desktop UI, notifications in the corner you choose,
a `fastfetch` `dA` logo in a gradient of your wallpaper colors, and an
animated `dA` logo screensaver after five minutes idle (locking stays
manual).

#### Themed new-tab page

Brave Origin can show a full-screen gradient that follows your wallpaper colors as its
homepage and on every new tab. demiArch serves this page only on your own computer, at
`http://127.0.0.1:8741/`. Extensions such as Vimium can run on this local address; they
cannot run on Brave's built-in new-tab page, and they need an extra permission to run on a
`file://` page. The page is on by default.

- To turn it off, go to **Settings → Apps** and switch off **Themed new-tab page** in the
  Brave Origin card, or run `demiarch newtab off`. Turn it back on there or with
  `demiarch newtab on`. Brave Origin uses recommended defaults, so a homepage you chose
  yourself in Brave still wins.
- To use your own homepage, open Brave Origin's settings by entering `brave://settings`
  in the address bar and search for **homepage**. Enter the address you want. Your choice
  takes priority over demiArch's recommended homepage.
- `demiarch newtab status` shows the current state and the last action.
  `demiarch newtab off --dry-run` shows what would change without changing anything.

The user unit `demiarch-newtab.socket` listens only on `127.0.0.1:8741` and starts
`demiarch-newtab.service` when the page is requested. The server returns only the page and
its colors from `~/.local/share/demiarch/newtab/`. matugen writes those colors whenever
your theme changes; open the page again to see them.

When the page is on, `/etc/brave/policies/recommended/demiarch-newtab.json` sets Brave's
recommended homepage. Turning it off removes only that file. If Brave's new tabs are set to
show the homepage and no homepage is set, or the homepage is Brave's new-tab page, Brave
opens its own new-tab page. If you set your own homepage, new tabs open that page instead.
See Brave's source:
[new_tab_shows_options.cc](https://github.com/brave/brave-core/blob/828ac2792efa2fc3e93236674629f5d499be9a7e/browser/new_tab/new_tab_shows_options.cc#L25-L43)
and
[new_tab_shows_navigation_throttle.cc](https://github.com/brave/brave-core/blob/828ac2792efa2fc3e93236674629f5d499be9a7e/browser/new_tab/new_tab_shows_navigation_throttle.cc#L39-L54).

### Safe, snapshot-pinned updates

System packages are pinned to a tested Arch Linux Archive snapshot
(`2026-12-22` in this release), so an update brings the package set the
release was checked with, not whatever landed upstream that morning.
Vetted AUR packages are pinned by version and commit, and anything else
from the AUR is always asked about first.

The built-in **demiArch Updater** shows the channel, how far the build has
drifted, the snapshot pin, and pending vetted AUR updates before you apply
anything, asks for your password inside the window, and tells you when to
log out or reboot. The disk is Btrfs with a separate snapshots subvolume,
and snapper and snap-pac are installed.

<p align="center">
  <img src="docs/images/updater.webp" alt="The demiArch Updater showing the update channel, build drift, ALA snapshot pin, and vetted AUR status" width="100%">
</p>

<em>The demiArch Updater: channel, build drift, ALA snapshot pin, and vetted AUR status.</em>

### Ready for gaming and everyday use

- **Games.** Steam is one tick away in the installer, and the 32-bit
  graphics libraries for your GPU are on by default for Steam and Wine.
  Window rules cover games, Steam popups, and picture-in-picture.
- **Everyday apps.** Ghostty, Brave Origin, Files, a launcher, a lock
  screen, and notifications come with the desktop.
- **Hardware.** Drivers, microcode, and hybrid-laptop graphics are set up
  from detection. Virtual machines are detected too.
- **Clean defaults.** Nothing opens a window at login, and an animated
  login loading screen covers startup until the desktop is ready.

## After install

To keep the machine current:

```
demiarch update
```

It follows your update channel: `main` (the latest stable release, the
default) or `staging`. Switch with `demiarch channel set staging` or
`demiarch channel set main`, or with the
**Update channel** dropdown in the demiArch Updater. It updates demiArch
itself, upgrades system packages (pacman
lists the changes and asks first), refreshes your desktop settings, and
says in plain words whether you should reboot. `--dry-run` prints the plan
and changes nothing.

Automatic updates are off by default. Turn them on with `demiarch auto-update
enable` (or `demiarch update auto enable`), off with `demiarch auto-update
disable`, and see the setting with `demiarch auto-update status`. When on, a
daily system timer runs `demiarch update --yes` in the background. The Updates
page in Settings has the same switch.

Choose when automatic updates run with `demiarch auto-update schedule`. For
example, `demiarch auto-update schedule daily 03:30` runs them every day at
03:30 local time. See [Automatic updates](docs/automatic-updates.md).

`demiarch` is on your path. Run it with no arguments for a menu, or call a
tool by name; `demiarch help` lists the tools. To add software later, use
`demiarch install`.

### Apps manager

The **Apps** page in Settings lists demiArch's optional apps
(Brave Origin, Grok Bot, Files, btop, Neovim, Spotify, Vesktop and Steam).
Each one is **Not installed**, **User managed** (installed, but demiArch
leaves it alone) or **Installed** (managed by demiArch). **Install** adds a
missing app with demiArch's setup and theming. The **dA managed** switch
takes over an app you installed yourself, or releases one without
uninstalling it, so `demiarch converge` and `demiarch update` stop touching
it.

The same choices are on the command line:

```
demiarch apps                     every optional app and its state (same as status)
demiarch apps status [--json]     every optional app and its state, in one read
demiarch apps last [--json]       the last change the Apps manager made
demiarch apps install spotify     install Spotify and let demiArch manage it
demiarch apps manage btop         let demiArch manage btop, which is already installed
demiarch apps unmanage nvim       release Neovim from demiArch; it stays installed
demiarch apps install steam --dry-run   print the plan and change nothing
```

`--dry-run` works with `install`, `manage` and `unmanage`. A change asks for
the sudo password once, because it is saved in `/etc/demiarch/local.conf`;
`status` and `last` need no root.

Which apps demiArch manages is the `SKIP_APPS` line in
`/etc/demiarch/local.conf`: the apps left out or released, separated by
spaces. While `local.conf` has no `SKIP_APPS` line, the choice made in the
installer counts. The first change writes the line and keeps every other
line in the file. You can also edit it yourself:

```
# /etc/demiarch/local.conf
SKIP_APPS="spotify vesktop steam"   # demiArch leaves these three alone
```

Other examples: `SKIP_APPS="nvim"` makes only Neovim user managed, and
`SKIP_APPS=""` lets demiArch manage every optional app. Names are
`brave-origin`, `grok-bot`, `nautilus`, `btop`, `nvim`, `spotify`,
`vesktop` and `steam`.

## If something goes wrong

During install, everything printed is also saved in
`/tmp/demiarch-install.log` on the live system. If the installer fails, it
offers to send a **scrubbed** copy of that log (passwords and Wi-Fi
passphrases are stripped first) and gives you a short link to share. That
step is optional. If you decline, nothing is uploaded and the log stays on
the computer.

If the installer closes or fails, a menu offers to start it again, open a
rescue shell, reboot, or power off. tty2 and tty3 (Ctrl+Alt+F2, F3) are
ordinary root rescue shells; `demiarch-install` in any of those shells
starts the installer again.

On an installed system, `demiarch update --dry-run` prints the plan and
changes nothing.

## Docs & Wiki

The full reference lives in the [demiArch wiki](https://psyberition.dev/dA/wiki/):
keybinds, CLI commands, troubleshooting, and how demiArch is put together.

- [Documentation index](docs/README.md)
- [Install from a terminal](docs/install-terminal.md)
- [Try demiArch in a virtual machine](docs/vm.md)
- [Displays](docs/displays.md)
- [demiarch-bar](docs/demiarch-bar.md)
- [Magic-Lamp minimize animation](docs/magic-lamp.md)

---

## Under the hood

The sections below are short pointers for the official Arch ISO bootstrap
and for building or testing demiArch itself.

## Install from the official Arch ISO

Boot the official Arch ISO in UEFI mode, with a network connection. The
bootstrap downloads one pinned release, checks its SHA-256, and runs the
same guided installer as the netinstall stick. A real install is refused
anywhere but the Arch ISO.

```
curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
  | bash -s -- --dry-run
curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh | bash
```

The dry run changes nothing. Channel and version flags, unattended
installs, and the full walkthrough are in
[Install from a terminal](docs/install-terminal.md#option-b--install-from-an-official-arch-linux-iso).
How a release is tagged and pinned is in [RELEASING.md](RELEASING.md).

## Building the netinstall ISO

`iso/build.sh` layers a small overlay onto Arch's own `releng` archiso
profile and bundles `install.sh` with its SHA-256 in
`/usr/local/share/demiarch`. See [`iso/build.sh`](iso/build.sh) and
[the ISO workflow](.github/workflows/build-iso.yml). The published stick is
rebuilt on request and every quarter, and the workflow attests the ISO with
keyless GitHub build provenance.

## Development

The quick tests run from a checkout, need no root, and never touch a disk:

```
core/tests/run-*-tests.sh
```

See [Automated tests and live smoke tests](docs/automated-live-testing.md)
and [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[0BSD](LICENSE)
