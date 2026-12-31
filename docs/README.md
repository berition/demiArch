# demiArch documentation

Guides for installing and using demiArch. The [README](../README.md) is the
overview; these pages go into more detail where a guide needs it.

## Install

- [Install from a terminal](install-terminal.md) — download, check, and flash
  the netinstall USB stick with nothing but a terminal, or install straight
  from an official Arch Linux ISO.
- [Install from the netinstall USB stick](../README.md#install) — the usual
  way, with the guided installer.
- [Install from the official Arch ISO](../README.md#install-from-the-official-arch-iso) —
  the bootstrap command and its options.
- [Try demiArch in a virtual machine](vm.md) — VM settings for a smooth
  Hyprland desktop, what demiArch does inside a VM, and what to expect
  compared with bare metal.

## After install

- [Magic-Lamp Minimize Animation](magic-lamp.md) — funnel minimize/restore animation into taskbar pills, settings, and CLI reference.
- [Custom demiarch-cursor packs](cursor-packs.md) — pack layout, `cursor.json`, and `cursor.sh pack` commands.
- [Keyboard and Num Lock](keyboard.md) — Num Lock defaults for the desktop
  and login screen, settings, and command-line reference.
- [Displays](displays.md) — multi-monitor arrangement, settings, hotplug
  profiles, and CLI reference.
- [demiarch-bar](demiarch-bar.md) — the native GTK3 desktop bar: layout,
  settings, and CLI reference.
- [Brave Origin defaults](brave-origin.md) — which browser settings demiArch ships and how to change them.
- [Automatic updates](automatic-updates.md) — turn background updates on or off
  and choose when they run.
- [Keeping the system current](../README.md#after-install) — `demiarch update`
  and the other `demiarch` tools.
- [If something goes wrong](../README.md#if-something-goes-wrong) — install
  logs, rescue shells, and starting the installer again.

## Development

- [Building the netinstall ISO](../README.md#building-the-netinstall-iso)
- [Quick tests and ShellCheck](../README.md#development)
- [Automated tests and live smoke tests](automated-live-testing.md) — `run-all.sh` for the
  offline suites, and `live-smoke.sh` for a live Hyprland session or VM.
- [Contributing](../CONTRIBUTING.md)
- [Releasing](../RELEASING.md)
