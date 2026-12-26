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
`demiarch hardware` shows the result on a line such as
`Virtual  yes, a kvm virtual machine`.

In a VM, demiArch:

- skips processor microcode and `linux-firmware`, because the host provides
  them;
- **turns on software rendering for Hyprland when the VM has no NVIDIA, AMD,
  or Intel GPU.** A virtual display adapter (VirtIO, VMware SVGA, VirtualBox
  VMSVGA) counts as no real GPU, so this applies to a normal VM setup. It
  writes these two lines to `/etc/demiarch/session.env`, which the login
  screen reads before it starts Hyprland:

  ```
  LIBGL_ALWAYS_SOFTWARE=1
  WLR_NO_HARDWARE_CURSORS=1
  ```

  The same settings are also written to the hardware layer
  `~/.config/hypr/hardware.lua`, under the comment
  `-- Virtual machine: draw with the software renderer.`

Software rendering draws every frame on the CPU. The desktop works, but
animations, blur, and moving windows are slower than with a GPU. This is the
main reason a VM feels less smooth than bare metal.

These lines are written even when the hypervisor offers 3D acceleration
(VirGL, VMware or VirtualBox 3D), so turning on 3D acceleration in the
hypervisor alone does not make Hyprland use it. `/etc/demiarch/session.env`
is generated again whenever the Hyprland setup runs, including during
`demiarch update` and `demiarch converge`, so editing it by hand does not
last. There is no demiArch setting to switch this off. A VM with a real
NVIDIA, AMD, or Intel GPU passed through to it is treated as real graphics
and does not get software rendering.

## Hypervisors and graphics

### QEMU/KVM with virt-manager

This is the setup with the fewest surprises on a Linux host.

- Firmware: **UEFI**, using OVMF.
- Chipset: Q35.
- Video: **VirtIO** video.
- Display: **SPICE**. If you want to try 3D acceleration, turn on
  **3D acceleration** on the VirtIO video device and **OpenGL** on the SPICE
  display, and use a local SPICE viewer. See the software rendering note
  above: demiArch still starts Hyprland with `LIBGL_ALWAYS_SOFTWARE=1` in a
  VM without a passed-through GPU.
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
  uses 2). 4 cores makes the desktop noticeably smoother, especially while
  Hyprland draws in software. Turn on hardware virtualization (KVM, or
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

This lasts until Hyprland reloads its config or you log in again. demiArch
has no settings page for blur or animations, and no user config file that
loads after `visuals.lua`. The shared Hyprland files in `~/.config/hypr`
are links into the demiArch checkout, and `demiarch converge` puts a file
that was changed by hand back to the shipped version (the old copy goes to
`~/.local/state/demiarch/backups/`).

The Magic-Lamp minimize animation is off by default, so it needs no change.

### Display resolution and scaling

The VM window size decides the guest's resolution. Change resolution,
refresh rate, and scaling in **Displays** (from the `dA` Settings Hub or the
app launcher), or with `~/.config/hypr/display.sh`. Choices are saved in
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

- Animations, blur, window movement, and resizing, because Hyprland uses the
  real GPU instead of software rendering.
- Video playback and games.
- Multi-monitor setups, high refresh rates, and fractional scaling on real
  displays.

A VM is a good way to see how demiArch installs and how the desktop is laid
out. Judge graphics performance on real hardware.
