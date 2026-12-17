# shellcheck shell=bash disable=SC2034
# ──────────────────────────────────────────────────────────────────────────────────────────────
# demiArch branding for the archiso profile. iso/build.sh copies Arch's own releng profile and
# appends this file to its profiledef.sh, so these assignments win and everything else
# (kernel, firmware, boot modes, compression) follows whatever releng ships that day.
# ──────────────────────────────────────────────────────────────────────────────────────────────
iso_name="demiarch-netinstall"
iso_label="DEMIARCH_$(date --date="@${SOURCE_DATE_EPOCH:-$(date +%s)}" +%Y%m)"
iso_publisher="demiArch <https://github.com/berition/demiArch>"
iso_application="demiArch universal netinstall"

file_permissions+=(
  ["/usr/local/bin/demiarch-live"]="0:0:755"
  ["/root/.zprofile"]="0:0:644"
)
