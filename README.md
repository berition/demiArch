# demiArch

**A semi-declarative Arch Linux + Hyprland desktop: Nix-like reproducibility
without leaving Arch.**

Flash a USB stick once, answer a few plain questions, and get a complete
Arch Linux system with a polished Hyprland desktop. From then on, one
command, `demiarch update`, brings demiArch, the system packages, and every
desktop setting back in line with the current release.

<p align="center">
  <a href="https://psyberition.dev/dA/wiki/"><b>📖 Wiki &amp; documentation</b></a> ·
  <a href="https://github.com/berition/demiArch/releases"><b>📦 Releases</b></a> ·
  <a href="https://github.com/berition/demiArch/releases/tag/iso-latest"><b>💿 Download the ISO</b></a> ·
  <a href="#install"><b>🚀 Install</b></a>
</p>

[![License: 0BSD](https://img.shields.io/badge/license-0BSD-blue.svg)](LICENSE)
[![Latest release](https://img.shields.io/github/v/release/berition/demiArch?sort=semver)](https://github.com/berition/demiArch/releases/latest)
[![ISO build](https://img.shields.io/github/actions/workflow/status/berition/demiArch/build-iso.yml?branch=main&label=ISO%20build)](https://github.com/berition/demiArch/actions/workflows/build-iso.yml)

<p align="center">
  <img src="docs/images/desktop.webp" alt="Bare demiArch desktop with the default dA wallpaper and the native GTK3 demiarch-bar" width="100%">
</p>

> **This always erases every disk you choose, completely.** demiArch does not
> dual-boot, does not keep or reuse old partitions, and does not install next
> to another system. Back up anything you want to keep first. A real install
> only starts from the installer ISO (or the official Arch ISO), shows the
> disks it will wipe, and waits for you to type `erase`. If an install stops
> partway, running it again starts over and wipes those disks again after a
> new confirmation.

demiArch is early. Read the review page — or a `--dry-run` plan on your own
machine — before you confirm.

## Why demiArch

- **Reproducible, the Arch way.** The desktop is described by the demiArch
  release itself: packages, services, and config files. `demiarch rebuild`
  makes the machine match that release again, so settings you changed by
  hand go back to what the release ships (your file is backed up first),
  and a missing default app comes back. You still get plain Arch underneath:
  pacman, the AUR, and your own files.
- **One command to stay current.** `demiarch update` fetches the latest
  release, upgrades the system, rebuilds the desktop, and tells you in plain
  words whether to reboot.
- **Hardware picked for you.** CPU microcode and graphics drivers (NVIDIA,
  AMD, or Intel, including laptops with two GPUs) are chosen from the
  hardware that is detected.
- **A desktop that looks finished.** Floating `demiarch-bar` pills, native GTK3
  settings apps, and colors generated from your wallpaper.

## What's in v0.1.24 'Paratus'

### One desktop, two modes: Floating and Tiling

Floating (floating windows, title bars, Alt+Tab, mouse-driven) and Tiling
(windows side by side, keyboard-driven) are two modes of one desktop. Switch
instantly with **`Super+Alt+M`**, the Floating / Tiling button in the bottom
right panel, or `demiarch mode toggle`. The installer offers Hyprland, which
starts the desktop in Floating, or Minimal, and the mode can still be
switched after login. Your choice is kept across logins. Both modes
share the same panels, in-place window minimize and restore from the
taskbar, and the global app menu of the focused app in the top panel.

<p align="center">
  <img src="docs/images/tiling.webp" alt="demiArch in Tiling mode: GNOME Files beside Ghostty running fastfetch" width="100%">
</p>

<em>Tiling mode, with Files and Ghostty side by side.</em>

<p align="center">
  <img src="docs/images/steam.webp" alt="demiArch in Floating mode with the Steam Library open" width="100%">
</p>

<em>Floating mode, with the Steam Library.</em>

### Six floating `demiarch-bar` pills, plus per-workspace taskbar pills

Two transparent bars carry six floating pills, each anchored flush to a
screen edge:

| | Left | Center | Right |
| --- | --- | --- | --- |
| **Top** | `dA` Settings Hub button, window title, global app menu | Clock | Power |
| **Bottom** | Apps | Workspaces, each in its own pill | Tray, status, Floating / Tiling button |

Each workspace gets its own outer pill holding its open windows as cards.
An empty workspace shows its number card instead, and the active workspace
pops up above the others. The cards inside a pill share grouped corners, so
they read as one piece.

<p align="center">
  <img src="docs/images/power.webp" alt="The demiArch Power menu: Lock, Log out, Restart, Shut down, and Sleep" width="425">
</p>

<em>The Power menu: Lock, Log out, Restart, Shut down, and Sleep.</em>

### Settings without a terminal

- **`dA` Settings Hub** — click the `dA` button in the top left to open a
  searchable list of every built-in settings app. The same apps also show
  up in the app launcher.
- **Displays** — a native Python + GTK3 multi-monitor window with a
  drag-and-drop 2D arrangement canvas (edge snapping, alignment guides, and
  on-screen **Identify** overlays), per-monitor enable/disable, resolution,
  refresh rate, integer and fractional scaling, rotation, extended or mirrored
  mode, adaptive sync (VRR), bit depth / HDR, primary monitor selection,
  a "Keep changes / Revert" countdown timer, saved per-hardware-set hotplug
  profiles, and a scriptable CLI (`display.sh status`, `set`, `profiles`,
  `--dry-run`). See [Displays](docs/displays.md).
- **Bar (`demiarch-bar`)** — native GTK3 + `gtk-layer-shell` six-pill desktop bar with spatial
  taskbar ordering, drag-and-drop workspace moves, optional Windows-style auto-hide (off by
  default), and CLI (`bar.sh status`, `auto-hide`, `set`, `reload`, `geometry`, `--dry-run`).
  See [demiarch-bar](docs/demiarch-bar.md).
- **Wallpaper Manager** — a native Python + GTK3 thumbnail gallery: preview
  or set any wallpaper, choose which ones rotate, and import new ones.
  Pictures and videos (`.mp4`, `.mov`, `.webm`, `.mkv`, played by
  `mpvpaper`) both work, and [matugen](https://github.com/InioX/matugen)
  recolors the desktop to match. **Add Wallpaper** imports files, and
  pictures or videos dropped onto the window are imported the same way.
  A **motionbgs.com** button opens that site in the default browser.
- **Network Manager** — a native Python + GTK3 window for Wi-Fi, wired
  connections, VPNs, and saved profiles. From the network pill it opens as a
  bottom-right corner panel; from the Settings Hub or the app launcher it
  stays a floating window.
- **Sound** — a native Python + GTK3 window for volume, mute, and the
  default speakers, headphones and microphone, replacing `pavucontrol`.
  The sound pill opens it in the bottom-right corner.
- **Bluetooth** — a native Python + GTK3 window to turn Bluetooth on or
  off and to pair, connect or forget devices, replacing `bluetui`. The
  Bluetooth pill opens it in the bottom-right corner.
- **Startup** — a native Python + GTK3 window for the apps that launch when
  the Hyprland session starts, which workspace the session starts on
  (workspace 3 by default), and how many workspaces are displayed by default
  (5 by default). Each startup item can be turned on or off, and can open on
  a chosen workspace (1 to 10, or the current workspace). The window has two
  parts: **Startup apps**, which picks from the installed applications
  (`.desktop` entries, like the app launcher, so the launch command and its
  flags come from the entry), and **Startup commands**, which keeps raw
  command entries that can be added, edited, turned on or off, and removed.
  Items saved before the split stay Startup commands. The same settings are
  on the command line:
  `~/.config/hypr/startup.sh status`,
  `startup.sh list`,
  `startup.sh add NAME COMMAND [WORKSPACE]`,
  `startup.sh apps`,
  `startup.sh add-app DESKTOP-ID [WORKSPACE]`,
  `startup.sh edit ID NAME COMMAND`,
  `startup.sh items`,
  `startup.sh remove ID`,
  `startup.sh enable ID`,
  `startup.sh disable ID`,
  `startup.sh workspace ID N|current`,
  `startup.sh wait-on-login ID on|off`,
  `startup.sh start-workspace [N]`,
  `startup.sh workspace-count [N]`,
  `startup.sh apply` (and `startup.sh apply --dry-run` to print the plan
  without launching),
  `startup.sh last`,
  `startup.sh reset`,
  and `startup.sh settings` for the window.
  Settings live in `~/.config/demiarch/startup.json`. The last action is
  `~/.local/state/demiarch/startup-last`. Session pieces such as the bar
  and wallpaper still start from `autostart.lua`.
  Each Startup app card has a **Wait on login** toggle, on by default: the
  login loading screen waits until that app has a window. Startup commands
  are not waited for.
- **Windows** — a native GTK3 menu with two settings, **Title bars** and
  **Focus on hover**. Each can apply to `floating`, `tiling`, `both`, or
  `never`. Title bars default to Floating, and focus on hover defaults to
  Tiling. On the command line: `~/.config/hypr/windows.sh status`,
  `windows.sh get [title-bars|focus-on-hover]`, and
  `windows.sh set SETTING VALUE` (`--dry-run` only prints the change).
- **Notifications** — a native GTK3 menu that chooses where swaync shows
  notification popups: `bottom-right` (the default), `top-right`,
  `bottom-left`, `top-left`, `top-center`, or `bottom-center`. On the
  command line: `~/.config/hypr/notifications.sh status`,
  `notifications.sh get`, and `notifications.sh set POSITION`.
- **Update** — a native GTK3 updater window (`demiarch-updater.py`, started
  by `updater.sh`). The Settings Hub opens it centered; the bar's update
  badge opens it anchored next to the tray.

<p align="center">
  <img src="docs/images/updater.webp" alt="The demiArch Updater showing the update channel, build drift, ALA snapshot pin, and vetted AUR status" width="100%">
</p>

<em>The demiArch Updater, with the channel, build drift, ALA snapshot pin, and vetted AUR status.</em>

### Login loading screen

At every login, one animated loading screen (`loading.py`, started by
`loading.sh`) shows the `dA` mark and a loading indicator in the wallpaper
colors while the desktop comes up. It ends when the desktop is ready, on
Esc, any key or a click, or after 15 seconds. It also waits for the enabled
Startup apps that have **Wait on login** on. On the first login after a
fresh install, the same screen stays up while the first-login setup builds
the icon theme and the Hyprland plugins, and its status text changes in
place. `loading.sh off` turns it off, and `loading.sh on` turns it back on.

### Menus, icons, and polish

- **Corner-anchored GTK3 menus.** The app launcher (`app-launcher.py`,
  `launcher.sh`) and the menus (`demiarch_menu.py`) are native GTK3. Menus
  opened from a bar button (Apps, Settings, Power) sit flush in the true
  screen corner over the bar, with only the inner corner rounded.
  Keyboard-launched menus stay centered. The
  selected row is filled with the matugen accent gradient, from `primary`
  to `tertiary`, with dark text, so it is easy to spot.

- **Wallpaper-driven colors.** matugen generates the palette from the
  current wallpaper for Hyprland, the bar, the GTK3 menus, SwayNC, Ghostty,
  and more.
  `Super+Alt+B` goes to the next wallpaper, `Super+Alt+C` takes colors from
  what is on the screen.

<p align="center">
  <img src="docs/images/btop.webp" alt="Full-screen btop system monitor themed with matugen colors from the wallpaper" width="100%">
</p>

<em>Full-screen `btop`, themed from the wallpaper.</em>

- **`Papirus-Dark` icons** for GTK 3/4 apps and gsettings.
- **Maple Mono NF**, in its cursive (italic) face across the desktop UI,
  upright in terminals.
- **SwayNC notifications** at the bottom right of the screen by default,
  or in another corner chosen in **Notifications**.
- **`fastfetch` with the `dA` logo**, shown in a diagonal gradient of your
  wallpaper colors. The logo comes in a 9-line and an 8-line version, picked
  to line up with the info rows on your machine.

## Install

The usual way is the netinstall USB stick. It boots straight into the guided
installer, so there is no shell and no command to type. The stick does not
carry a copy of demiArch itself. Each time it boots, it downloads the latest
verified release, so a stick you flashed months ago still installs what is
current.

You need a UEFI computer, a network connection, and one or more whole disks
you are willing to erase.

1. Download the ISO and its `.sha256` file from the
   [`iso-latest` release](https://github.com/berition/demiArch/releases/tag/iso-latest).
2. Check the image with `sha256sum -c` and that `.sha256` file.
3. Write it to a USB stick with a tool that writes the image as is
   (balenaEtcher, Rufus in DD mode, or `dd`). This erases the stick.
4. Boot the computer from the stick in UEFI mode and pick **demiArch
   Installer**.
5. Follow the pages:
   - **Connect.** If there is no internet, a Wi-Fi list appears (including a
     hidden network, or "I plugged in a cable"). The only thing to type is a
     Wi-Fi password, when you need one.
   - **Get ready.** It sets the clock from the network and refreshes Arch's
     signing keys, which is what keeps an old stick working.
   - **Install.** It downloads the newest installer and opens the guided
     installer: a username, a hostname, which disks to use, and which desktop
     you want. A review page comes last. Nothing is erased until you type
     `erase`.

The first boot opens the login screen and starts the desktop you chose.

To do this from a terminal only, with no desktop, see
[Install from a terminal](docs/install-terminal.md). To try demiArch in a
virtual machine first, see
[Try demiArch in a virtual machine](docs/vm.md). More guides are in the
[documentation index](docs/README.md) and the
[wiki](https://psyberition.dev/dA/wiki/).

From the official Arch ISO, the bootstrap works too (see
[Install from the official Arch ISO](#install-from-the-official-arch-iso)):

```
curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh | bash
```

### Desktop choices

Floating and Tiling are two modes of one desktop. Both use the same six
floating panels: along the top, the dA settings button and the window
title on the left, the clock in the middle and power on the right; along
the bottom, Apps on the left, workspaces 1 to 5 with each workspace's open
windows in the middle, and the tray and status on the right, with a
Floating / Tiling button. The installer offers Hyprland, which starts the desktop
in Floating, or Minimal. The mode can still be switched at any time after
login with that button, `demiarch mode` or Super+Alt+M. The choice is kept
across logins.

The installer offers two options:

- **Hyprland** (the default) — the demiArch desktop, starting in Floating.
  The mode can be switched to Tiling at any time after you log in.
- **Minimal** — the base system only, with a text login.

The desktop includes the Ghostty terminal, the Brave Origin browser, the Grok Bot
app, a file manager, a launcher, a lock screen, and notifications. The desktop takes its colors
from your wallpaper: put pictures in `~/Pictures/wallpapers` and press
Super+Alt+B for the next one, and the borders, terminal, bar, notifications,
launcher, and browser toolbar recolor to match. With no wallpapers yet, the
demiArch default wallpaper is shown and the colors come from it.
Super+Alt+C takes the colors from what is on the screen instead.

Grok Bot opens with Super+G (it does not start at login). It is built
on your computer from the official Linux download (the `grok-bot-bin`
package, from the files in `core/packages/grok-bot/`, with a tray icon), and
`demiarch update` keeps it current. See "Grok Bot" below for how that works.

Left alone, the computer shows the animated dAh logo after five minutes
(like Omarchy's screensaver; any key ends it). Nothing else happens on
its own: locking is manual (Super+Shift+L, Super+Alt+L, or the power menu).

Nothing opens a window at login. A few Hyprland plugins (a moving cursor, a
focus slide, an extra border, and optional title bars (defaulting to Floating mode, configurable in Settings -> Windows -> Title bars as floating, tiling, both, or never) with
minimize, maximize, and close) are built by `demiarch update` or `demiarch
converge` as your own account, with no password. Without them everything
still works; you can build them any time with `~/.config/hypr/plugins.sh build`.

### Default apps you can turn off

The installer's "Which apps should come with the desktop?" page (right after
the desktop choice) lists these apps. Brave Origin, Files (GNOME Files), btop
and Neovim are ticked by default; Grok Bot, Spotify, Vesktop (Discord) and
Steam are listed but unticked, so nothing you have to log in to is installed
unless you choose it. Press Space to tick or untick any of them. An install
that does not use the pages (unattended, `--plain`, or `--yes`) uses the same
defaults when `DEMIARCH_SKIP_APPS` is not set.

- **Brave Origin** (browser, Super+W). Vimium, Enhancer for YouTube and Dark
  Reader are added to it by a browser policy.
- **Grok Bot** (Super+G).
- **GNOME Files** (nautilus, file manager, Super+D).
- **btop** (system monitor), in the wallpaper colors. The launcher opens it
  through Ghostty, and btop reloads its theme when the colors change.
- **Neovim**, with the berition config (lazy.nvim, base16 colors from the
  wallpaper). It is copied to `~/.config/nvim` only when you have none; the first
  start fetches the plugins.
- **Spotify** (`spotify-launcher`), themed by Spicetify in the wallpaper colors.
  Spicetify is pinned per demiArch release with its own update check off; the
  theme goes on from Spotify's second start (the first one downloads Spotify).
- **Vesktop** (Discord), with berition's midnight-discord theme in the
  wallpaper colors, from the vetted `vesktop-bin`.
- **Steam**, with the 32-bit graphics libraries for this computer's GPU, plus
  Millennium and berition's Material-Theme skin in the wallpaper colors. Both
  are pinned per demiArch release (SHA-256 checked) with Millennium's own
  updater off, so `demiarch update` only moves them to what a newer stable
  release pins. Millennium can hook Steam only after Steam's first
  self-update, so the theme is there from Steam's second start.

Everything else the desktop needs (terminal, launcher, bar, notifications,
lock screen, and so on) is always installed. The apps you turned off are
remembered in `/etc/demiarch/state.conf` (`DEMIARCH_SKIP_APPS`), so
`demiarch update` does not bring them back. To leave apps out without the
pages, set `DEMIARCH_SKIP_APPS` to the apps to leave out (for example
`DEMIARCH_SKIP_APPS=nautilus`); every app you don't name is installed then.
Set it empty (`DEMIARCH_SKIP_APPS=`) to install all of them.

## After install

To keep the machine current:

```
demiarch update
```

`demiarch` is on your path. Run it with no arguments for a menu, or call a
tool by name. It follows your update channel: `main` (the latest stable
release, the default) or `staging` (the staging branch). Switch with
`demiarch channel set staging` or `demiarch channel set main`, or from the
`dA` Settings Hub under **Update channel**. To follow another branch for one
run only, without changing the saved channel, use
`demiarch update --choose-branch`: it lists the repository's branches and
follows the one you pick. It needs a terminal.

It updates demiArch itself, upgrades system packages (pacman lists the
changes and asks first), refreshes your desktop settings, and then says in
plain words whether you should reboot — for example after a new kernel or
graphics driver. It asks for your sudo password. Add `--yes` only when you
want pacman to upgrade without asking. `--dry-run` prints the plan and
changes nothing.

To add software later, use `demiarch install` (a name can be a demiArch
module, or an ordinary package). `demiarch help` lists the tools.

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

---

## Under the hood

The sections below are for the official Arch ISO bootstrap, the toolbox,
and for building or testing demiArch itself.

## Install from the official Arch ISO

Boot the official Arch ISO in UEFI mode, with a network connection, and run
the bootstrap. It is a short downloader: it fetches one pinned release
tarball of this repository, checks it against the SHA-256 written in the
script, unpacks it, and runs `core/install.sh` with the same options. A
real install is refused anywhere but the Arch ISO. Read the script before
piping it to bash if you like.

Dry run first (this changes nothing, and is the only mode that also runs
outside the ISO):

```
curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
  | bash -s -- --dry-run
```

Then install:

```
curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh | bash
```

To install from the `staging` channel (and have `demiarch update` follow
`staging` afterward), install a specific release tag, or choose interactively
before downloading:

```
curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
  | bash -s -- --channel staging
curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
  | bash -s -- --version v0.1.22
curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
  | bash -s -- --choose
```

`DEMIARCH_CHANNEL` and `DEMIARCH_VERSION` do the same as `--channel` and
`--version`.

Without any of these flags, the plain one-liner asks inside the installer
wizard, right after the welcome page, whether to install stable (the latest
release), staging, or a specific release tag. If you pick something other
than what is running, the installer downloads it and continues from there.
Passing `--channel`, `--version` or `--choose` skips that page.

The dry run reads this machine and prints the drives it would erase, the
partitions, the filesystem, the packages, the desktop, and the hardware
file, then stops before the `erase` question.

From a checkout of the repository, run the installer directly:

```
bash core/install.sh --dry-run
bash core/install.sh            # guided installer
bash core/install.sh --plain    # classic text questions (also --no-tui)
```

`core/install.sh --help` lists every option and environment variable.
Unattended installs can preset answers; the same variables work through the
bootstrap, which passes its environment on. The ones used most often:

- `DEMIARCH_DISKS` — space-separated whole disks; the first also holds `/boot`
- `DEMIARCH_LAYOUT` — `single` (default), `raid0`, or `raid1` when there
  are several disks
- `DEMIARCH_PROFILE` — `hyprland` or `floating` (default) for the demiArch
  desktop starting in Floating, `tiling` to start it in Tiling (`standard` is
  the old name of Floating and `native` the old name of Tiling; both still
  work), or `minimal` or `none` for the base system
  only
- `DEMIARCH_YES=yes` — skip the typed `erase` confirmation (this wipes disks)
- `DEMIARCH_LIB32_DRIVERS=no` — leave out 32-bit graphics drivers and
  multilib
- `DEMIARCH_TIMEZONE`, `DEMIARCH_LOCALE`, `DEMIARCH_KEYMAP`,
  `DEMIARCH_HOSTNAME`, `DEMIARCH_USER`, `DEMIARCH_PASSWORD`

How a release is tagged and pinned in the bootstrap is in
[RELEASING.md](RELEASING.md). Test-only overrides
(`DEMIARCH_TARBALL_URL`, `DEMIARCH_TARBALL_SHA256`,
`DEMIARCH_ALLOW_UNVERIFIED`) are documented at the top of `install.sh` and
are not needed for a normal install.

## The toolbox

On an installed system, the toolbox lives in `/usr/local/lib/demiarch`,
with `demiarch` linked from `/usr/local/bin`. The installer records the
machine in `/etc/demiarch/state.conf`: the desktop, the account, the
repository and ref to follow, and the version. Optional personal overrides
go in `/etc/demiarch/local.conf` (`LIB32_DRIVERS="no"` leaves out the
32-bit graphics drivers).

Built tools:

- `demiarch update` — fetch a newer toolbox from GitHub (`main` by default;
  `--ref` or `DEMIARCH_REF` in the state file to follow something else),
  replace `/usr/local/lib/demiarch` as a whole (the previous copy is kept
  as `/usr/local/lib/demiarch.previous`; `/etc/demiarch` is never touched),
  take a snapper snapshot when snapper has a root config, run
  `pacman -Syu`, run `demiarch rebuild`, and say whether to reboot.
  `--sync-only` updates only demiArch; `--no-pacman` skips the system
  upgrade. A git checkout of the repo is fast-forwarded instead of
  replaced.
- `demiarch rebuild` — make this machine match the release that is installed,
  with no download of demiArch. It runs the whole of `demiarch converge`:
  installs any default app from your saved choices (`DEMIARCH_SKIP_APPS`; an
  install from before an app existed gets it unless you turned it off) that is
  missing, puts every file demiArch manages back as the release has it (a file
  you changed is moved to a backup folder first), and runs matugen again on the
  current wallpaper so every app's colors are regenerated. `--dry-run`,
  `--skip-packages` and `--skip-configs` work as in converge. So `demiarch
  update` is "fetch the latest release, upgrade the system, then rebuild".
  `demiarch update rebuild` does the same thing, with the rebuild asked for
  by name.
- `demiarch snapshot` — show the pinned Arch Linux Archive snapshot, mirror mode, and
  package pin list (`core/SNAPSHOT` and `core/packages/pins.list`). Official repositories
  (`core`, `extra`, `multilib`) are pinned in `/etc/pacman.conf` to `/etc/pacman.d/demiarch-snapshot`
  and `demiarch update` moves between snapshots with `pacman -Syuu` (downgrading
  automatically when a pin moves back). Vetted AUR packages are pinned by version and AUR
  git commit in `core/packages/pins.list`; `grok-bot` is explicitly marked `live` (always
  latest), and newly added packages stay `live` until pinned. Use `demiarch snapshot live`
  to switch to live Arch mirrors, and `demiarch snapshot pin` to return to the release's
  tested snapshot. Both accept `--dry-run`.
- `demiarch converge` — make this machine match its toolbox. It installs
  any new packages the desktop's modules list (official, plus vetted
  AUR), enables services, relinks desktop config, and rewrites the system files demiArch
  owns (the login screen, the session). Files that already match are left
  alone, so a second run changes nothing. A file that differs, such as one
  edited by hand, is moved to `~/.local/state/demiarch/backups/<time>/` or
  `/var/lib/demiarch/backups/<time>/` before it is replaced. The hardware
  layer `~/.config/hypr/hardware.lua` is kept. `--profile`, `--user`,
  `--skip-packages`, and `--skip-configs` are available. Executable hooks
  in `core/converge.d/` run last, for machine-wide settings.
  `--list` lists those modules in the order they run, and changes nothing.
  `--only MODULE[,MODULE...]` runs only the named modules, with no packages,
  desktop config, or saved state; `--skip MODULE[,MODULE...]` runs everything
  except the named modules. A module can be named as `20-snapshot.sh`,
  `20-snapshot`, or `snapshot`. An unknown or ambiguous name stops the run
  before anything changes. `demiarch rebuild` and `demiarch update` take the
  same three options; `demiarch update --list` only lists the modules.
- `demiarch install` — install modules from `core/packages/`, or a plain
  package when no module exists. Official packages first; the AUR only
  when a name is not in the official repositories, and only after you
  confirm (`--yes` never builds from the AUR; `--yes-aur` does). The one
  exception is the short list of vetted AUR packages (below).
  `--profile` installs a desktop. `--list` and `--dry-run` are available.
  It refuses to run on the live ISO, where installed packages would be
  lost on reboot.
- `demiarch hardware` — detect the machine and print a summary. `--write`
  writes `hardware.conf` (`/etc/demiarch/hardware.conf` as root on an
  installed system, otherwise `./hardware.conf`). `--dry-run` shows the
  file and where it would go.

A machine installed before `state.conf` existed is worked out from the
account's `~/.config/hypr` links, and converge writes the file. If
`demiarch update` still says it is not built yet, run it once from a
download of this repository:

```
curl -fsSL https://github.com/berition/demiArch/archive/refs/heads/main.tar.gz \
  | tar -xz -C /tmp && sudo /tmp/demiArch-main/core/bin/demiarch update
```

Not built yet (each tool exists and says so): `demiarch setup`,
`demiarch drift`, and `demiarch rollback`. The base install is still done
by `core/install.sh`, not by `demiarch setup`. There is no disk encryption
yet.

## Design

The installer follows the Arch Wiki installation guide for a UEFI machine:

- one or more whole disks joined into a single btrfs volume, with
  snapshot-ready subvolumes and a 1 GiB EFI system partition at `/boot` on
  the first disk
- zram swap and the Limine bootloader
- processor microcode and graphics drivers chosen from detected hardware,
  saved as `/etc/demiarch/hardware.conf`

Desktop sessions are Hyprland, configured in Lua (the current compositor
reads Lua only). The entry file `~/.config/hypr/hyprland.lua` loads
hardware, visuals, input, binds, the profile's mode, window rules, plugin
settings, and autostart. The hardware layer is generated on the machine and is not
committed. Shared window rules cover games, Steam popups, file pickers,
polkit prompts, and picture-in-picture. The login screen is ly, a TUI
greeter on tty2.

Colors come from matugen. `~/.config/hypr/wallpaper.sh` picks a wallpaper
from `~/Pictures/wallpapers`, falls back to the default in
`core/desktops/shared/wallpapers/` (linked to
`~/.config/hypr/wallpapers/demiarch-default.jpg`, so your own folder is
never touched), or takes a picture of the screen, and the templates in
`core/desktops/shared/matugen/` write Hyprland, Ghostty, the bar, swaync, GTK,
and hyprtoolkit colors. The Brave Origin toolbar color is a machine policy
in `/etc/brave/policies/managed/color.json`, which an account cannot write.
matugen writes the color to `~/.local/state/demiarch/brave-color`, and a
root path unit (`demiarch-browser-color.path`) reads it as that account,
accepts only six hex digits, and writes the policy as root (0644, in root
0755 folders). No sudo rule is involved.

Hyprland plugins (dynamic cursors, hyprfocus, borders-plus-plus, and
hyprbars in Floating mode) are built on the machine by demiArch
itself, not by hyprpm, and not as root, so they never ask for a password.
`core/desktops/shared/hypr/plugins.manifest` lists each plugin with the
exact commit of its repository and the Hyprland version it was checked
against. `plugins.sh` fetches that commit, runs `make` as you against the
headers of the `hyprland` package, and keeps the result in
`~/.local/share/demiarch/plugins` with a stamp (the plugin's commit,
Hyprland's commit and ABI hash, the versions of the header packages).
`demiarch update` rebuilds a plugin when any of those changes. At login a
plugin is loaded (`hyprctl plugin load`) only if its stamp matches the Hyprland
that is running; otherwise it is skipped with a notification and the desktop
starts without it. Login never builds anything. Their settings in
`plugins.lua` and the floating `mode.lua` only apply when the plugin is loaded,
so a machine without them has a working desktop. `plugins.sh verify` builds
every plugin in the manifest (for a release check), `plugins.sh check` only
checks the manifest's format, and `~/.local/state/demiarch/plugins-skip` (a
file) turns the plugins off. On a machine that used hyprpm, `demiarch update`
removes hyprpm's cache in `/var/cache/hyprpm/<you>` when it holds only the two
repositories demiArch added (otherwise it names the ones to disable) and
leaves the `hyprpm` package installed.

### Grok Bot

Grok Bot is a default app on both desktops. Nothing from the AUR and no
binary is stored in this repository; `core/packages/grok-bot/` holds only the
packaging recipe (a PKGBUILD for `grok-bot-bin`, a launcher, a tray helper and
`extract-asar.py`, shared under the 0BSD license in that folder). On install,
`demiarch converge` and `demiarch update` run `demiarch-grok-bot-update`, which:

1. reads Cursor's release feed over HTTPS and accepts it only if the version
   is digits and dots, the commit is 40 hex digits, and the `.deb` address is
   exactly `https://downloads.cursor.com/grokbot/stable/<commit>/linux/x64/grok-bot_<version>_amd64.deb`;
2. does nothing when the installed `grok-bot-bin` is that version or newer;
3. downloads the official `.deb` into `~/.cache/demiarch/grok-bot-bin`,
   writes its version, commit and SHA-256 into a copy of the PKGBUILD, and
   runs `makepkg` as your account, never as root;
4. installs it with `pacman -U`, which asks first (sudo asks for your
   password; there is no passwordless sudo rule).

The checksum is taken from the download itself, so what protects it is the
fixed HTTPS address on Cursor's own host, not a published checksum. If
anything fails (no network, an odd feed, a failed build), demiArch prints a
warning and carries on; the next `demiarch update` tries again. Run it by
hand with `demiarch grok-bot` (`--build-only`, `--force`).

The package ships an AppArmor profile (`/etc/apparmor.d/grok-bot`), used only
when AppArmor is on, which Arch does not do by default. It marks
`chrome-sandbox` setuid root only when the kernel has no user namespaces (for
example `linux-hardened`); on the stock kernel it is not setuid. It also
installs `/usr/bin/grok-bot` (with `sand` as a link) and a tray icon.

A hand-copied `~/.local/bin/update-grok-bot` is replaced by a link to the
demiArch updater (same options; the old file goes to
`~/.local/state/demiarch/backups/`). The package name is the same
(`grok-bot-bin`), so pacman sees one package and an install that is already
current is left alone. The old build folder `~/.local/src/grok-bot-bin` is no
longer used and can be deleted.

### The AUR, on purpose

The AUR is a big part of what makes Arch useful, so demiArch uses it, but
deliberately. Packages from the official repositories come first. A few AUR
packages someone has read are listed in `core/packages/aur-vetted.list`
with their maintainer and the reason they were trusted; today that is only
`brave-origin-bin`, which Brave maintains and which repackages Brave's
official release. Vetted packages build without a question, but only while
the AUR still names the vetted maintainer; if it changes, demiArch asks
like for any other AUR package. `demiarch update` rebuilds vetted packages
when the AUR has a newer version, since `pacman -Syu` never touches AUR
packages. Anything else from the AUR is always asked about first.

Package modules live in `core/packages/` as small `key=value` files
(repository or AUR packages, services, links, setup). `demiarch install`
uses a module when one exists, and only then falls back to pacman or the
AUR. Desktop profiles live in `core/desktops/<name>/` (`floating` and
`tiling`; `none` has no folder). Shared session files are in
`core/desktops/shared/`.

## Hardware detection

`core/lib/hardware.sh` reads `/sys` and `/proc` (plus installed kernels,
`/boot/limine.conf`, and `local.conf`). It needs no root and works the same
on the ISO and on an installed system. `lspci` and `lsblk` add detail when
they are present.

It records chassis, CPU and microcode, every GPU and which one shows the
boot screen, hybrid laptops, firmware mode, drives, memory, network,
input devices, and connected monitors (best effort). Virtual machines get
no microcode or firmware, and Hyprland is told to draw in software.

Driver policy, in short: Mesa is always installed when a GPU is present;
vendor Vulkan and media packages follow the GPUs found; NVIDIA cards that
the current official open driver supports get that driver (and PRIME
offload on a hybrid laptop); older NVIDIA cards that Arch no longer
supports are flagged and noted for a manual AUR driver, and run on nouveau
until then. 32-bit graphics libraries from the multilib repository are on
by default, for Steam and Wine. The exact package lists are decided in
`core/lib/hardware.sh` and will change when Arch's drivers do.

## Building the netinstall ISO

The published stick is rebuilt on request and every quarter, so its kernel
and firmware stay current. demiArch releases do not need a new ISO: each
boot downloads `install.sh` from `main`, which pins and verifies the
current release.

On the welcome page, *Advanced: choose a version* offers **Stable (main)**,
**Staging**, recent release tags, or a typed tag (also
`demiarch-live --list-versions`, `demiarch-live --channel main|staging`, and
`demiarch-live --version <tag>`). A chosen channel or tag is passed on to
`install.sh` as `--channel` or `--version`, so the installer does not ask
again.
A release's `install.sh` is the one published with its tag, and it pins
the release before it (see [RELEASING.md](RELEASING.md)), so the screen
after the download says which release will be installed. Options after `--`
go to the installer unchanged (`demiarch-live -- --dry-run`). Add
`demiarch.shell` to the kernel command line (press `e` on the boot menu
entry) for a plain shell on tty1 instead of the installer. Live-system
details go to `/tmp/demiarch-live.log`.

`iso/build.sh` layers a small overlay (`iso/overlay/`) onto Arch's own
`releng` archiso profile, so the kernel, firmware, boot modes, and package
list are whatever Arch ships on the day you build:

```
sudo pacman -S archiso squashfs-tools libisoburn mtools dosfstools edk2-ovmf
sudo iso/build.sh --out ~/iso --work /var/tmp/demiarch-iso
# writes demiarch-netinstall-<date>-x86_64.iso and a .sha256 file next to it
iso/build.sh --check-only      # no root or archiso: checks the overlay and scripts
```

[`.github/workflows/build-iso.yml`](.github/workflows/build-iso.yml)
builds that image on a free runner inside the official `archlinux`
container and uploads the ISO and checksum as an artifact. Run it from the
Actions tab with *publish_release* ticked to replace the files on the
rolling `iso-latest` release. The published files always use the same names,
`demiarch-netinstall-x86_64.iso` and `demiarch-netinstall-x86_64.iso.sha256`,
so the download links do not change when the image is rebuilt. Dated ISO and
checksum files left on that release by an earlier publish are removed.
Changes under `iso/` run only the quick checks.

## Development

The quick tests run from a checkout, need no root, and never touch a disk:

```
core/tests/run-*-tests.sh
shellcheck -x install.sh core/install.sh core/bin/demiarch core/lib/*.sh \
  core/tools/* core/tests/*.sh core/desktops/shared/hypr/*.sh \
  core/packages/grok-bot/demiarch-grok-bot-update \
  iso/build.sh iso/profiledef.sh iso/overlay/airootfs/usr/local/bin/demiarch-live
```

The install-plan and bootstrap tests check language names against
`/etc/locale.gen`, so they expect an Arch system (or one with that file).
`run-bootstrap-tests.sh` packs the working tree into a local tarball and
points the bootstrap at it with the test-only variables in `install.sh`.

Fixtures under `core/tests/fixtures/` are synthetic example machines, not
dumps of real hardware; see that folder's README.

Two checks are separate from the quick run:

- `core/tests/check-hyprland-config.sh` asks Hyprland itself whether each
  desktop's Lua loads (`Hyprland --verify-config`). It needs a machine with
  Hyprland installed.
- `core/tests/run-vm-install.sh` downloads the current Arch ISO if needed,
  boots it under QEMU with UEFI, does an unattended install onto a blank
  virtual disk, then boots the result. It needs qemu, edk2-ovmf, and a
  network. See the top of the script for its settings.

```
install.sh            bootstrap: downloads a pinned release, runs core/install.sh
LICENSE               0BSD
CONTRIBUTING.md
RELEASING.md          how a release is tagged and pinned in the bootstrap
core/
  install.sh          base installer (needs the rest of core/)
  VERSION             toolbox version
  bin/                demiarch, the command users run
  lib/                shared helpers (hardware, packages, desktop, state, wizard)
  tools/              one script per tool
  packages/           one .conf module per optional package
  desktops/           floating/, tiling/, and shared/
  converge.d/         hooks run at the end of demiarch converge
  tests/              quick tests, an optional VM install, and fixtures
iso/
  build.sh            builds the netinstall ISO from Arch's releng profile
  profiledef.sh       demiArch branding added to releng's profile
  overlay/            files added to the live system
.github/workflows/build-iso.yml
```

Per-machine files are generated on the machine and are not committed.
`.gitignore` ignores a stray `hardware.conf` or `local.conf` at the repo
root.

Please run the quick tests and ShellCheck before opening a change. See
[CONTRIBUTING.md](CONTRIBUTING.md).

## License

[0BSD](LICENSE)
