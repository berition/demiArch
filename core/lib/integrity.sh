# shellcheck shell=bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# integrity.sh: one checksum check for demiArch release tarballs (#381).
#
# core/install.sh and core/tools/update source this file. The install.sh bootstrap at the repo
# root runs before any copy of the repository is unpacked, so it carries the same functions
# between the "integrity: begin" and "integrity: end" markers; core/tests/
# test-munitus-integrity-381.sh fails when the two copies drift apart.
#
# Rules:
#   * A release tag (vX.Y.Z) is verified. The expected SHA-256 is the caller's explicit sum,
#     else the sum pinned in install.sh when the tag is the pinned release, else the checksum
#     file published with that release (Demiarch-X.Y.Z.tar.gz.sha256). A missing checksum
#     file, a failed download, a bad format or a mismatch stops the install or update.
#   * A branch (staging, a feature branch, a commit) has no published checksum. It is refused
#     unless the caller passed a SHA-256 or opted in with --allow-unverified or
#     DEMIARCH_ALLOW_UNVERIFIED=1.
# ──────────────────────────────────────────────────────────────────────────────────────────────

# integrity: begin
# integrity_is_sha256 SUM: true when SUM is 64 hexadecimal digits.
integrity_is_sha256() { [[ $1 =~ ^[0-9a-fA-F]{64}$ ]]; }

# integrity_is_release_tag REF: true for a release tag such as v0.1.24.
integrity_is_release_tag() { [[ $1 =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]]; }

# integrity_unverified_allowed: true when unverified branch builds were opted in.
integrity_unverified_allowed() { [[ ${DEMIARCH_ALLOW_UNVERIFIED:-} == 1 ]]; }

# integrity_release_checksum_url REPO_URL TAG: where TAG's published checksum file is.
integrity_release_checksum_url() {
  local repo=${1%/} tag=$2
  [[ $repo == /* ]] && repo=file://$repo
  printf '%s/releases/download/%s/Demiarch-%s.tar.gz.sha256\n' "$repo" "$tag" "${tag#v}"
}

# integrity_fetch_release_sha256 REPO_URL TAG: print the SHA-256 published with TAG.
# Returns 1 when the file cannot be downloaded, 2 when it is not one valid sha256sum line.
integrity_fetch_release_sha256() {
  local url text sum
  url=$(integrity_release_checksum_url "$1" "$2")
  text=$(curl -fsSL --proto '=https,file' --retry 3 --max-time 60 "$url" 2>/dev/null) || return 1
  sum=${text%%[[:space:]]*}
  integrity_is_sha256 "$sum" || return 2
  printf '%s\n' "${sum,,}"
}

# integrity_check_file FILE EXPECTED: 0 match, 1 mismatch, 2 EXPECTED is not a SHA-256.
integrity_check_file() {
  local actual
  integrity_is_sha256 "$2" || return 2
  actual=$(sha256sum "$1" | cut -d' ' -f1)
  [[ ${2,,} == "$actual" ]]
}
# integrity: end
