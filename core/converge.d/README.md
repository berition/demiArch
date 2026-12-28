# converge.d

`demiarch converge` runs every executable `*.sh` file here, in name order, after the
packages and the desktop config are in place. Use it for machine-wide settings that every
demiArch install should get and that do not belong to one package module, for example
hardening (`20-hardening.sh`).

Each script:

- runs as root, with `DEMIARCH_ROOT`, `DEMIARCH_PROFILE` and `DEMIARCH_USER` set;
- must change nothing and only say what it would do when `DEMIARCH_DRY_RUN` is set;
- must be safe to run again and again: check first, change only what differs;
- may source `"$DEMIARCH_ROOT/lib/common.sh"` and `"$DEMIARCH_ROOT/lib/packages.sh"`, and
  should put system files in place with `managed_file` or `managed_text`, which back up a
  file that differs before replacing it.

A script that fails is reported and converge carries on with the rest.

`demiarch converge --list` lists the modules. `demiarch converge --only MODULE` runs only
the named modules, and `--skip MODULE` leaves them out (demiArch #352). The same options
work on `demiarch rebuild` and `demiarch update`.
