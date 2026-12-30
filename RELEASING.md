# Releasing

The `install.sh` bootstrap at the repo root installs one pinned release:
the GitHub tag archive

    https://github.com/berition/demiArch/archive/refs/tags/<tag>.tar.gz

checked against the SHA-256 written in `install.sh` (`release_tag` and
`pinned_tarball_sha256` near the top of `main`). The checksum of a tag
archive can only be known after the tag exists, so a release takes two
commits on `main`: the tagged one, then one that pins its checksum.

## Why the checksum lives in the script

The checksum is embedded in `install.sh` on `main` rather than fetched
from a release asset next to the tarball:

- The script and the tarball come from different places (the `main`
  branch and the tag), so a moved tag or a swapped archive is caught. A
  `.sha256` downloaded from the same release would change along with it.
- The bootstrap needs nothing else to exist: the pinned release is checked
  against the checksum in the script. Each release still needs its `.sha256` asset for `demiarch update`
  (see step 5 below).
- With no checksum pinned, the bootstrap refuses to install.

GitHub generates tag archives on request. It keeps their bytes stable for
tags, but if that ever changes the bootstrap fails safely with a checksum
mismatch. The fix is then to attach a tarball made with `git archive` to
the release, point the download in `install.sh` at that asset, and pin its
checksum instead.

## Tested snapshot gate

Every release pins a tested Arch Linux Archive (ALA) snapshot date in `core/SNAPSHOT` and
tested AUR package versions (and AUR git commits) in `core/packages/pins.list` (issue #3).

- **Cadence:** bump the snapshot every **2 weeks** even without other demiArch changes,
  plus **out-of-cycle patch releases** for urgent security fixes (watch the
  [Arch Linux security tracker](https://security.archlinux.org/) for packages demiArch
  installs).
- **Pinning rules:** `grok-bot` stays explicitly `live` in `core/packages/pins.list`;
  newly added packages stay `live` until a tested version is pinned.

Before tagging a release:

1. Pick a candidate date (normally the latest complete snapshot under
   `https://archive.archlinux.org/repos/last/`) and verify that
   `https://archive.archlinux.org/repos/YYYY/MM/DD/core/os/x86_64/core.db` exists.
2. Write `YYYY-MM-DD` to `core/SNAPSHOT`, update pinned AUR versions and commits in
   `core/packages/pins.list` (keeping `grok-bot` as `live`), and commit.
3. Test the snapshot: run a VM install from the ISO (`core/tests/run-vm-install.sh`) and
   an update of a VM on the previous release's snapshot with `demiarch update`. Boot both
   desktops and run `core/desktops/shared/hypr/plugins.sh verify` against the snapshot's
   Hyprland.
4. If anything fails, pick another date or fix demiArch and re-test. Never ship a release
   on an untested snapshot date.
5. Record the snapshot date and key versions (Hyprland, kernel, Mesa, NVIDIA) in the
   release notes.

## Steps

1. Make sure the quick tests and ShellCheck pass (see the README).
   On an Arch machine (or container) that has the current `hyprland` package, also run
   `core/desktops/shared/hypr/plugins.sh verify`: it builds every plugin listed in
   `core/desktops/shared/hypr/plugins.manifest` at its pinned commit and fails if one does
   not build, or if the installed Hyprland is not the version the manifest says it was checked
   against. A release does not ship until it passes; to update a plugin, change its commit (and the
   `hyprland` line) in the manifest, run it again, and commit the manifest.
2. Tag the release commit on `main` and push the tag. Never move or reuse
   a tag once it is pushed:

       git tag -a v0.1.0 -m "demiArch 0.1.0"
       git push origin v0.1.0

3. Download the tag archive and take its checksum:

       curl -fsSL -o Demiarch-0.1.0.tar.gz \
         https://github.com/berition/demiArch/archive/refs/tags/v0.1.0.tar.gz
       sha256sum Demiarch-0.1.0.tar.gz

4. In `install.sh` on `main`, set `release_tag` to the tag and
   `pinned_tarball_sha256` to that checksum. Commit and push.
5. Create the GitHub release for the tag and attach the `sha256sum` output
   as `Demiarch-0.1.0.tar.gz.sha256`. This file is required: `demiarch update`
   checks every release tag against the checksum file published with that
   release, and stops without changing anything when the file is missing.
   The `install.sh` bootstrap does not use it for the pinned release, which
   it checks against the checksum pinned in the script, but it does use the
   published file when it installs a different release tag.

   Also attach the pinned `install.sh` from `main` (after step 4) and its
   checksum, as `install.sh` and `install.sh.sha256`:

       grep -q '^  local -r release_tag=v0.1.0$' install.sh &&
         sha256sum install.sh > install.sh.sha256 &&
         sha256sum --check install.sh.sha256 &&
         gh release upload v0.1.0 install.sh install.sh.sha256 --repo berition/demiArch

   The USB stick needs both files to install the newest release. Use the
   `install.sh` from after step 4: the copy inside the tagged commit still pins
   the previous release. Add these files before announcing the release; without
   them, the stick uses the installer it was built with.
6. Check the published bootstrap from the Arch ISO or an Arch machine (a dry run works
   outside the ISO and changes nothing):

       curl -fsSL https://raw.githubusercontent.com/berition/demiArch/main/install.sh \
         | bash -s -- --dry-run

## The netinstall ISO

The USB stick downloads the newest stable release's `install.sh` and checks it
against the `install.sh.sha256` attached to that release. The stick also carries
`install.sh` and its SHA-256 (staged by `iso/build.sh`). It checks and uses that
copy if the download or verification fails, and when someone chooses a specific
version. Rebuild the ISO
to refresh the fallback release, to refresh Arch itself (kernel, firmware,
Wi-Fi drivers), or to change `iso/`. The *Build ISO* workflow does that on
demand and every quarter, and *publish_release* replaces the files on the
rolling `iso-latest` release. `demiarch-live` ignores that release when it
lists versions, because its tag is not `v<number>`.
