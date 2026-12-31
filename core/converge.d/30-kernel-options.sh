#!/usr/bin/env bash
# Kernel options for this computer's hardware (kernel_cmdline_extra in lib/hardware.sh), added to
# every Limine entry's cmdline in /boot/limine.conf when one is missing: iommu=pt on AMD
# processors. Only whole options are added, never removed or changed, so an option of your own
# stays. The old file is backed up first; the change applies at the next boot.
set -euo pipefail
source "$DEMIARCH_ROOT/lib/common.sh"
source "$DEMIARCH_ROOT/lib/packages.sh"

conf=${DEMIARCH_DESTDIR:-}/boot/limine.conf
if [[ -e ${DEMIARCH_DESTDIR:-}/etc/demiarch/shared-esp ]]; then
  boot=${DEMIARCH_DESTDIR:-}/boot
  conf=$boot/EFI/demiarch/limine.conf
  if [[ -L $boot/EFI || -L $boot/EFI/demiarch || -L $conf ]]; then
    warn "the shared EFI configuration is a symbolic link, so it is left alone"
    exit 0
  fi
fi
[[ -f $conf ]] || { echo "no $conf, so no kernel options to check"; exit 0; }
hardware_ensure
extra=$(kernel_cmdline_extra)
[[ -n $extra ]] || exit 0

new=$(mktemp); trap 'rm -f "$new"' EXIT
cp "$conf" "$new"
for option in $extra; do
  # Each cmdline: line without this exact option gets it at the end.
  awk -v opt="$option" '
    /^[[:space:]]*cmdline:/ {
      n = split($0, w, /[[:space:]]+/); has = 0
      for (i = 1; i <= n; i++) if (w[i] == opt) has = 1
      if (!has) $0 = $0 " " opt
    }
    { print }' "$new" > "$new.x" && mv "$new.x" "$new"
done
if managed_same "$new" "$conf"; then exit 0; fi
managed_file "$new" "$conf" 644
[[ -n ${DEMIARCH_DRY_RUN:-} ]] || echo "kernel options${extra} are in $conf from the next boot"
