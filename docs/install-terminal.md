# Install demiArch from a terminal

For installing demiArch when there is no desktop: a terminal-only Linux
machine, an SSH session, or an existing Arch Linux live ISO.

> **This always erases every disk you choose, completely.** demiArch does not
> dual-boot, does not keep or reuse old partitions, and does not install next
> to another system. Back up anything you want to keep first. The installer
> shows the disks it will wipe and waits for you to type `erase`.

You need a UEFI computer, a network connection, and one or more whole disks
you are willing to erase.

- **[Option A](#option-a--flash-the-netinstall-usb-stick-from-a-terminal)** —
  download and flash the demiArch netinstall ISO from any Linux terminal.
  You need a USB stick (everything on it is erased).
- **[Option B](#option-b--install-from-an-official-arch-linux-iso)** — run the
  installer from an official Arch Linux ISO you already have or can download
  from archlinux.org. No demiArch stick needed.

## Option A — Flash the netinstall USB stick from a terminal

These steps run on any Linux machine with `curl`. They work the same over SSH.

### 1. Download the ISO and its checksum

```
curl -fLO https://github.com/berition/demiArch/releases/download/iso-latest/demiarch-netinstall-x86_64.iso
curl -fLO https://github.com/berition/demiArch/releases/download/iso-latest/demiarch-netinstall-x86_64.iso.sha256
```

The ISO is about 1.3 GB. These file names stay the same when the ISO is
rebuilt. If a download fails with a 404, look up the current file names on the
[`iso-latest` release](https://github.com/berition/demiArch/releases/tag/iso-latest)
and use those instead.

Without `curl`, `wget` works too: replace `curl -fLO` with `wget`.

### 2. Check the download

```
sha256sum -c demiarch-netinstall-x86_64.iso.sha256
```

A good download prints:

```
demiarch-netinstall-x86_64.iso: OK
```

If it says `FAILED`, delete both files and download them again. Do not flash
an image that failed the check.

The ISO is also covered by a GitHub build provenance
attestation, made by the *Build ISO* workflow. With the GitHub CLI installed,
this checks that the image was built by that workflow:

```
gh attestation verify demiarch-netinstall-x86_64.iso --repo berition/demiArch
```

### 3. Find the USB stick

Writing the image erases the whole stick, so make sure you pick the right
device.

List the disks **before** plugging in the stick:

```
lsblk -d -o NAME,SIZE,MODEL,TRAN
```

Plug the stick in and list again:

```
lsblk -d -o NAME,SIZE,MODEL,TRAN
```

The new line is the stick. It usually shows `TRAN` as `usb`, and its `SIZE`
and `MODEL` match the stick. Its name is the whole disk, for example `sdb`
or `sdc`. In the steps below, `/dev/sdX` means that device (for example
`/dev/sdb`).

- Use the whole disk, `/dev/sdX`, **never a partition** such as `/dev/sdX1`.
- If you are not sure which device is the stick, stop and check again.

Unmount any partitions of the stick that were mounted automatically:

```
lsblk -o NAME,MOUNTPOINTS /dev/sdX
sudo umount /dev/sdX*
```

`umount` saying a partition is not mounted is fine.

### 4. Write the image

```
sudo dd if=demiarch-netinstall-x86_64.iso of=/dev/sdX bs=4M status=progress conv=fsync && sync
```

Wait until the command finishes and the prompt comes back before removing
the stick.

### 5. Boot and install

1. Plug the stick into the computer you want to install on and boot it in
   **UEFI mode** from the stick (usually a boot menu key such as F12, F11,
   Esc, or F2 at power-on).
2. Pick **demiArch Installer** in the boot menu. The guided installer starts
   by itself; there is no shell and no command to type.
3. Follow the pages:
   - **Connect.** If there is no internet, a Wi-Fi list appears (including a
     hidden network, or "I plugged in a cable"). The only thing to type is a
     Wi-Fi password, when you need one.
   - **Get ready.** It sets the clock from the network and refreshes Arch's
     signing keys.
   - **Install.** It downloads the newest installer and opens the guided
     installer: a username, a hostname, which disks to use, and which desktop
     you want. A review page comes last. Nothing is erased until you type
     `erase`.
4. When it finishes, reboot and remove the stick. The first boot opens the
   login screen and starts the desktop you chose.

The desktop choices are described in the
[README](../README.md#desktop-choices).

To install staging or an older release instead of the latest stable
release, pick **Advanced: choose a version** on the welcome page. It offers
**Stable (main)**, **Staging**, recent release tags, and a typed tag. From a
rescue shell, `demiarch-live --channel staging` or
`demiarch-live --version vX.Y.Z` does the same.

## Option B — Install from an official Arch Linux ISO

The demiArch installer also runs from the official
[Arch Linux ISO](https://archlinux.org/download/). It refuses to do a real
install anywhere else.

1. Boot the official Arch ISO in UEFI mode.
2. Connect to the network. With a cable, this usually happens by itself. For
   Wi-Fi, use `iwctl`:

   ```
   iwctl station wlan0 scan
   iwctl station wlan0 get-networks
   iwctl --passphrase 'your password' station wlan0 connect 'your network'
   ```

   If the wireless device is not called `wlan0`, `iwctl device list` shows
   its name.
3. Optional: see what the installer would do. A dry run changes nothing:

   ```
   curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
     | bash -s -- --dry-run
   ```

4. Install:

   ```
   curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh | bash
   ```

   The bootstrap downloads one pinned release of demiArch, checks its
   SHA-256, and starts the same guided installer as the netinstall stick.
   Nothing is erased until you type `erase`.

   Without `--channel`, `--version` or `--choose`, the installer asks
   whether to install stable (the latest release), staging, or a specific
   release tag. To choose beforehand:

   ```
   curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
     | bash -s -- --channel staging
   curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
     | bash -s -- --version v0.1.23
   ```

## Preview an Advanced disk layout

The Advanced disk planner previews an installation into **unallocated space**
while keeping existing partitions. Use `--dry-run` to preview the layout without
writing anything. **Without `--dry-run`, Advanced mode installs demiArch** into
free space on an existing GPT disk. Back up important data first. The normal
installer remains the default.

To preview and then install a root partition with a new dedicated 1 GiB EFI
system partition:

```sh
sudo bash core/install.sh --advanced --dry-run --plan disk.plan
sudo bash core/install.sh --advanced --plan disk.plan
```

You can also omit `--plan` to choose the layout interactively. The installer
shows the plan and asks you to type each affected disk's name before writing.
If other systems are found, it also asks you to type `understood`. It refuses
`--yes` and other attempts to skip confirmation. Right before writing, it reads
the disks again and stops if anything changed since the review.

For now, actual installations refuse a separate `/home` partition, swap
partitions, and blank disks. Dry runs can still preview those layouts and
explain why they cannot be installed. This installer mode has not yet been
tested with a live installation.

From a copy of the repository on the Arch ISO, start the interactive preview:

```
sudo bash core/install.sh --advanced --dry-run
```

The preview lists your disks, partitions, and warnings about other operating
systems. Choose **Install alongside using free space**, which suggests the
largest suitable free region, or **Choose partitions manually** to pick free
regions yourself. Then choose the root size and, if you want, a separate
`/home` and swap partition. Review every change before exiting. **Back to
editing** lets you change your choices. Selecting existing partitions is not
available yet. Add `--plain` to answer one question at a time without the
full-screen pages; this is also the fallback when those pages are unavailable.

To describe the layout yourself, you can instead create a file named `disk.plan`:

```sh
cat > disk.plan <<'EOF'
# Mount point  Disk       Size
/              /dev/sda   rest
EOF
sudo bash core/install.sh --advanced --dry-run --plan disk.plan
```

Use `lsblk` to find your disk names. The preview lists every disk and shows
what would be created, formatted, mounted, and left untouched, followed by
warnings and the planned commands. Run it as root, because reading partition
tables requires root access.

### Advanced plan details

- The file is plain data. Blank lines and lines beginning with `#` are ignored.
  Each entry has a mount point, a whole disk (or a `/dev/disk/by-*` alias), and
  a size in `MiB` or `GiB`, or `rest`.
- `/` is required and must be at least 20,000,000,000 bytes. A new 1 GiB EFI
  system partition at `/boot` is added automatically on the same disk.
  Optional new `/home` and `swap` partitions must each be at least 1 GiB.
- An optional fourth field, such as `start=4194304`, chooses the starting
  sector. Otherwise the planner uses the largest free region that fits the
  requested partitions. New partitions are aligned to 1 MiB.
- Example with another internal disk:

  ```text
  /      /dev/nvme0n1  rest
  /home  /dev/sda      40GiB
  swap   /dev/sda      4GiB
  ```

- The preview requires 64-bit UEFI and internal GPT disks, or a completely
  empty disk for a new GPT. It refuses mounted or otherwise busy disks, USB
  and removable disks, read-only disks, and the live installer media.
- Selecting existing partitions, reusing an EFI system partition, and
  encryption are not available in this preview.
- A valid preview exits with 0; an invalid plan exits with a nonzero status.
  An actual installation always requires the typed confirmation described above,
  and refuses `--yes`.

### Recover after an interrupted Advanced install

Before offering to **reuse** or **remove** partitions left by an earlier Advanced
install, the installer mounts them read-only and checks what is on them. It stops
and lists the partitions if they look like a finished install:

- any of the partitions contains a completion marker; or
- the EFI system partition contains bootloader files, such as EFI binaries,
  limine.conf, or loader entries; or
- the root contains /etc/os-release (or /usr/lib/os-release) and the matching
  EFI system partition no longer has its unfinished-install label.

This also protects installations made before completion markers were added.
Installing the base system writes /etc/os-release before the bootloader is
installed. Therefore, if there is no completion marker and no bootloader, and the
EFI system partition still has the same unfinished-install label, the partitions
are offered for recovery. Kernel and initramfs files alone do not mean that the
installation finished. If a partition cannot be checked, it is not offered.

After a successful fresh or reused install, the installer writes and synchronizes
the completion markers, removes the recovery records from the EFI system partition
and /run, and only then gives the partitions their final names, such as
demiArch root.

### Manual loop-device test

With root privileges and a kernel that supports GPT partitions on loop devices,
run the Advanced executor against a temporary 40 GiB sparse image:

```sh
sudo bash core/tests/test-advanced-exec-loop-562.sh
```

This test checks that an existing partition is preserved byte for byte and that
only the planned EFI system partition and root partition are added. It skips
when root or loop devices are unavailable.

## If something goes wrong

See [If something goes wrong](../README.md#if-something-goes-wrong) for
install logs and rescue shells.
