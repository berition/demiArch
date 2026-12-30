# Try demiArch in a virtual machine

For trying demiArch in a virtual machine before installing it on real
hardware. It covers the virtual machine settings that matter for a smooth
Hyprland desktop, what demiArch does on its own inside a VM, and what to
expect compared with bare metal.

## Before you start

- **Use 64-bit UEFI firmware.** The installer stops on a VM that started in
  BIOS mode ("this computer started in the old BIOS mode, which isn't
  supported yet"), and 32-bit UEFI is not supported either. In QEMU/KVM this
  means OVMF firmware.
- **Give the VM a disk of at least 20 GB.** The installer only offers drives
  of at least 20 GB, and it hides USB and removable drives. A VirtIO disk
  (shown as `/dev/vdX`), SATA, or NVMe disk works.
- **A network connection is required.** The installer downloads demiArch
  while it runs.
- As on real hardware, the install erases every disk you choose. See
  [Install from a terminal](install-terminal.md) or the
  [README](../README.md#install) for the install steps.

## What demiArch does in a virtual machine

demiArch detects virtual machines with `systemd-detect-virt --vm`.
`demiarch hardware` shows the result on a `Virtual` line, such as
`yes, a kvm virtual machine`.

In a VM, demiArch:

- skips processor microcode and `linux-firmware`, because the host provides
  them;
- **uses software cursors in a VM that has no NVIDIA, AMD, or Intel GPU.**
  Hardware cursors are often broken on virtual display adapters. It writes
  `WLR_NO_HARDWARE_CURSORS=1` to `/etc/demiarch/session.env`, which the
  login screen reads before it starts Hyprland, and the same setting to the
  hardware layer `~/.config/hypr/hardware.lua`.
- **checks whether the virtual display adapter has 3D acceleration, and
  turns on software rendering only when it does not.** A VirtIO GPU counts
  as accelerated when it negotiated VirGL (`virtio-gpu` with 3D). A VMware
  SVGA adapter, including VirtualBox VMSVGA, counts as accelerated when its
  driver reports 3D. Other virtual adapters (VirtIO GPU without VirGL, QXL,
  Bochs, Cirrus, the simple framebuffer, VirtualBox VBoxVGA) and a missing
  render node count as no 3D acceleration.

When 3D acceleration is not clearly available, demiArch also writes
`LIBGL_ALWAYS_SOFTWARE=1` to `/etc/demiarch/session.env` and to
`~/.config/hypr/hardware.lua`, under the comment
`-- Virtual machine: draw with the software renderer.` When the virtual GPU
has 3D acceleration, that line is left out, and the hardware layer uses the
comment `-- Virtual machine: the virtual GPU has 3D acceleration.`

Software rendering draws every frame on the CPU. The desktop works, but
animations, blur, and moving windows are slower than with a GPU. With 3D
acceleration, Hyprland can use the virtual GPU instead.

`/etc/demiarch/session.env` is generated again whenever the Hyprland setup
runs, including during `demiarch update` and `demiarch converge`, so editing
it by hand does not last. An existing `hardware.lua` is left in place, except
that the software renderer lines are removed from it when they no longer
apply. There is no demiArch setting to switch this by hand. A VM with a real
NVIDIA, AMD, or Intel GPU passed through to it is treated as real graphics
and does not get the virtual machine settings.

## Hypervisors and graphics

### QEMU/KVM with virt-manager

This is the setup with the fewest surprises on a Linux host.

- Firmware: **UEFI**, using OVMF.
- Chipset: Q35.
- Video: **VirtIO** video.
- Display: **SPICE**. If you want to try 3D acceleration, turn on
  **3D acceleration** on the VirtIO video device and **OpenGL** on the SPICE
  display, and use a local SPICE viewer. When the guest sees VirGL,
  demiArch leaves `LIBGL_ALWAYS_SOFTWARE` unset so Hyprland can use it.
- Disk: **VirtIO**.
- Network: **virtio** (`virtio-net`).
- CPU: **host-passthrough**, so the guest sees the host CPU's features.

The repository's own VM install test (`core/tests/run-vm-install.sh`) boots
QEMU the same way: Q35 with KVM, UEFI through OVMF, a VirtIO disk, a
`virtio-net` network device, and VirtIO video.

### VMware Workstation or Player

- Firmware: **UEFI** (VM settings, Options, Advanced, firmware type).
- Display: turn on **Accelerate 3D graphics**.
- Give the VM several CPU cores and enough memory (see below).

### VirtualBox

- Firmware: turn on **Enable EFI** in the VM's System settings. Without it
  the VM starts in BIOS mode and the installer refuses to continue.
- Graphics controller: **VMSVGA**, with **3D acceleration** turned on.
- VirtualBox's Wayland support is weaker than QEMU/KVM or VMware, so expect
  a slower desktop and more display glitches. It is fine for a quick look.

## Resources and virtual hardware

- **CPU:** 2 cores is enough to install and log in (the repository's VM test
  uses 2). 4 cores gives more headroom, especially while Hyprland draws in
  software. Turn on hardware virtualization (KVM, or
  VT-x/AMD-V in the hypervisor) so the VM does not run emulated.
- **Memory:** 4 GB or more. Leave enough memory for the host as well.
- **Disk:** at least 20 GB, as a VirtIO, SATA, or NVMe disk, not USB.
- **Firmware:** 64-bit UEFI.

## Inside demiArch

### Check whether software rendering is on

```
demiarch hardware
grep LIBGL_ALWAYS_SOFTWARE /etc/demiarch/session.env
```

If the second command prints `LIBGL_ALWAYS_SOFTWARE=1`, Hyprland is drawing
in software.

### Turn off blur and animations while drawing in software

Blur, shadows, and animations cost the most when every frame is drawn on the
CPU. demiArch turns them on by default in `~/.config/hypr/visuals.lua`.
For the current session, turn them off with:

```
hyprctl eval 'hl.config({ decoration = { blur = { enabled = false }, shadow = { enabled = false } }, animations = { enabled = false } })'
```

This lasts until Hyprland reloads its config or you log in again.

To keep them off, use **Advanced** in the `dA` Settings Hub, which lists
every Hyprland setting, including `decoration:blur:enabled`,
`decoration:shadow:enabled`, and `animations:enabled`. The same changes can
be made with `~/.config/hypr/hyprland-settings.sh set KEY VALUE`. Advanced
saves the choices in `~/.config/demiarch/hyprland-settings.json` and writes
`~/.config/demiarch/hyprland-settings.lua`. `~/.config/hypr/user-settings.lua`
loads that file after the managed Hyprland layers, so these choices win over
`visuals.lua` and survive updates.

The shared Hyprland files in `~/.config/hypr` are links into the demiArch
checkout, and `demiarch converge` puts a file that was changed by hand back
to the shipped version (the old copy goes to
`~/.local/state/demiarch/backups/`).

The Magic-Lamp minimize animation is on by default again after v0.1.24. If it
stutters when the desktop is drawn in software, turn it off with
`DEMIARCH_MAGIC_LAMP=0` or `~/.config/hypr/magic-lamp.py disable`; windows then
minimize and restore without the funnel. See
[Magic-Lamp Minimize Animation](magic-lamp.md).

### Display resolution and scaling

The VM window size decides the guest's resolution. Change resolution,
refresh rate, and scaling in **Displays** (from the `dA` Settings Hub, also
opened with `Super+Ctrl+Space`), or with `~/.config/hypr/display.sh`. Choices are saved in
`~/.config/hypr/display.lua`, which updates leave alone. See
[Displays](displays.md).

### Clipboard and guest tools

demiArch installs `wl-clipboard`, which handles copy and paste inside the
guest. It does not install hypervisor guest tools such as `spice-vdagent`,
`qemu-guest-agent`, `open-vm-tools`, or VirtualBox Guest Additions. A shared
clipboard with the host, and automatic window resizing in some hypervisors,
need those tools; install them with `demiarch install` if you want them.

## What to expect

**Works well in a VM**

- Installing from the netinstall ISO or the official Arch ISO, in UEFI mode.
- Logging in and using the desktop, the `dA` Settings Hub, settings apps,
  the terminal, file manager, and browser.
- Updates, snapshots, and the `demiarch` tools.

**Noticeably smoother on bare metal**

- Animations, blur, window movement, and resizing. A real GPU is smoother
  than a virtual GPU, and much smoother than software rendering.
- Video playback and games.
- Multi-monitor setups, high refresh rates, and fractional scaling on real
  displays.

A VM is a good way to see how demiArch installs and how the desktop is laid
out. Judge graphics performance on real hardware.
