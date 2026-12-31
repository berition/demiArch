# Advanced installer virtual machine tests

This test installs demiArch in a QEMU virtual machine and checks that other disks,
partitions and boot entries remain unchanged. It uses disk image files only and
refuses paths under `/dev`.

## Run a test

Use a demiArch ISO. A full installation needs an internet connection for packages.

```sh
core/tests/run-vm-install-advanced.sh --iso demiarch.iso --scenario dualboot
```

To check only that the live ISO boots and finds the disks, add `--smoke`:

```sh
core/tests/run-vm-install-advanced.sh --iso demiarch.iso --scenario multi-nvme --smoke
```

| Scenario | Disks and installation |
| --- | --- |
| `multi` | Root on the first disk, new `/home` on the second; the second disk's data and the entire third disk must stay unchanged |
| `multi-nvme` | The same as `multi`, with the second disk attached as NVMe |
| `blank` | Install onto a completely blank first disk, which gets a new GPT; the other disks must stay unchanged |
| `dualboot` | Install into free space beside an existing EFI system partition and a simulated Windows boot entry |
| `dualboot-shared` | Install into free space while sharing a 1 GiB Windows-style ESP; existing ESP files must stay unchanged; demiArch is added first and the existing boot entries keep their order |
| `dualboot-format-root` | The same layout, but format the existing Linux partition as the new root |

Options:

- `--workdir DIR`: keep logs in DIR. Run scenarios one at a time; the same directory can be reused.
- `--keep`: keep the disk images after the test. Delete them before starting another scenario.
- `--replace-kept`: replace kept disk images left in `--workdir`. Without it, a run
  in a directory that still holds kept disk images is refused.
- `--dry-run`: check the required tools and show the steps without creating images.
- `--status --workdir DIR`: show the current or final state of a run.

```sh
core/tests/run-vm-install-advanced.sh --status --workdir /tmp/demiarch-advanced
```

## Results and logs

The command exits with a nonzero status if any check fails. `run.log` contains the
results, and `serial-*.log` contains the console of each boot. The generated test
password is replaced with `[redacted]` in the logs, status and other test metadata.
After QEMU stops, every run deletes `control/install.sh` and all `control/command-*.sh`
scripts, including when `--keep` is used or the run fails or is interrupted. Disk images,
extracted boot files and firmware variables are deleted after the run unless
`--keep` is given. Images are sparse, but an installation still writes several
gigabytes; allow at least 5 GiB of free space.

## Requirements and configuration

Install Python 3, QEMU (`qemu-system-x86_64`), OVMF, util-linux (`sfdisk`),
`sgdisk`, dosfstools (`mkfs.fat`) and e2fsprogs (`mkfs.ext4`, `debugfs`).
When `mkfs.ntfs` is missing, the simulated Windows data partition contains small
regions of random data instead.

- `DEMIARCH_VM_TOOLS_ROOT`: a directory containing tools, or an extracted Linux
  distribution root with its own libraries. Tools found there are used before PATH.
- `DEMIARCH_OVMF_CODE`, `DEMIARCH_OVMF_VARS`: UEFI firmware files, if not in a
  standard location.
- `DEMIARCH_VM_ACCEL`: `tcg` (default) or `kvm`.
- `DEMIARCH_VM_INSTALL_TIMEOUT`: installation timeout in seconds, default 3600.

```sh
DEMIARCH_VM_TOOLS_ROOT=/path/to/extracted-root \
  core/tests/run-vm-install-advanced.sh --iso demiarch.iso --scenario multi \
  --workdir /tmp/demiarch-advanced
```

## How it works

`images.py` builds the disks and records checksums, partition tables, EFI files and
firmware boot entries in the work directory. `fat32.py` reads and writes FAT32
filesystems inside those images. `driver.py` controls each boot through the serial
console. The driver answers only the typed confirmation prompts expected for the
disks in the plan.

After installation, the driver finds the guest disks by serial number and adds a
serial console and a test-only root password to the installed test system. The
system then boots again without the ISO, and the driver runs `efibootmgr -v`.
