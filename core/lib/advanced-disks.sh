# shellcheck shell=bash
# Advanced disk planning (#562). This module only reads disks and prints a plan.
# The stock Arch ISO has no jq or Python, so JSON and GPT data are read with awk.

adv_die() {
  if (( ${AX_WROTE:-0} )); then
    ax_fail "$*"
  fi
  printf 'error: %s. Nothing on your drives was changed.\n' "$*" >&2
  exit 1
}

adv_json_program() {
  cat <<'ADV_JSON'
# Flatten JSON into NUL-separated (path, type, value) records.
BEGIN {
  s = ""
}
{ s = s $0 "\n" }
function fail(msg) {
  print "invalid JSON: " msg > "/dev/stderr"
  exit 1
}
function ws(    c) {
  while (pos <= len) {
    c = substr(s, pos, 1)
    if (c != " " && c != "\t" && c != "\r" && c != "\n") break
    pos++
  }
}
function expect(c) {
  ws()
  if (substr(s, pos, 1) != c) fail("expected " c " at byte " pos)
  pos++
}
function hexval(h,    i, n, k) {
  n = 0
  h = tolower(h)
  for (i = 1; i <= length(h); i++) {
    k = index("0123456789abcdef", substr(h, i, 1))
    if (!k) fail("bad escape")
    n = n * 16 + k - 1
  }
  return n
}
function utf8(n) {
  if (n < 32 || (n >= 127 && n < 160)) return "?"
  if (n < 128) return chars[n]
  if (n < 2048) return chars[192 + int(n / 64)] chars[128 + n % 64]
  if (n < 65536) return chars[224 + int(n / 4096)] chars[128 + int(n / 64) % 64] chars[128 + n % 64]
  return chars[240 + int(n / 262144)] chars[128 + int(n / 262144) % 64] chars[128 + int(n / 64) % 64] chars[128 + n % 64]
}
function string(    out, c, e, rest, p, n, lo) {
  expect("\"")
  out = ""
  while (pos <= len) {
    c = substr(s, pos, 1)
    if (c == "\"") { pos++; return out }
    if (c == "\\") {
      pos++
      e = substr(s, pos, 1)
      pos++
      if (e == "\"" || e == "\\" || e == "/") out = out e
      else if (e == "b" || e == "f" || e == "n" || e == "r" || e == "t") out = out "?"
      else if (e == "u") {
        n = hexval(substr(s, pos, 4)); pos += 4
        if (n >= 55296 && n <= 56319) {
          if (substr(s, pos, 2) != "\\u") fail("bad surrogate")
          pos += 2
          lo = hexval(substr(s, pos, 4)); pos += 4
          if (lo < 56320 || lo > 57343) fail("bad surrogate")
          n = 65536 + (n - 55296) * 1024 + lo - 56320
        } else if (n >= 56320 && n <= 57343) fail("bad surrogate")
        out = out utf8(n)
      } else fail("bad escape")
      continue
    }
    rest = substr(s, pos)
    p = 1
    if (match(rest, /["\\]/)) p = RSTART
    else p = length(rest) + 1
    out = out substr(s, pos, p - 1)
    pos += p - 1
  }
  fail("unterminated string")
}
function emit(path, type, value) {
  printf "%s%c%s%c%s%c", path, 0, type, 0, value, 0
}
function value(path, depth,    c, endc, key, child, i, lit, rest, seen) {
  if (depth > 64) fail("nesting too deep")
  ws()
  c = substr(s, pos, 1)
  if (c == "{") {
    pos++
    emit(path, "object", "")
    ws()
    if (substr(s, pos, 1) == "}") { pos++; return }
    while (1) {
      key = string()
      if (key !~ /^[A-Za-z0-9_:-]+$/) fail("unexpected object key")
      child = path "." key
      if (child in seen) fail("duplicate key " key)
      seen[child] = 1
      expect(":")
      value(child, depth + 1)
      ws()
      c = substr(s, pos, 1); pos++
      if (c == "}") return
      if (c != ",") fail("expected comma or }")
    }
  } else if (c == "[") {
    pos++
    emit(path, "array", "")
    ws()
    if (substr(s, pos, 1) == "]") { pos++; return }
    i = 0
    while (1) {
      value(path "[" i "]", depth + 1)
      i++
      ws()
      c = substr(s, pos, 1); pos++
      if (c == "]") return
      if (c != ",") fail("expected comma or ]")
    }
  } else if (c == "\"") {
    lit = string()
    emit(path, "string", lit)
  } else {
    rest = substr(s, pos)
    if (!match(rest, /^[^][ \t\r\n,{}]+/)) fail("expected value")
    lit = substr(rest, 1, RLENGTH)
    pos += RLENGTH
    if (lit == "null") emit(path, "null", "")
    else if (lit == "true" || lit == "false") emit(path, "boolean", lit)
    else if (lit ~ /^-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?$/) emit(path, "number", lit)
    else fail("bad value")
  }
}
END {
  for (i = 0; i < 256; i++) chars[i] = sprintf("%c", i)
  gsub(/[\001-\011\013-\037\177]/, "?", s)
  len = length(s)
  pos = 1
  value("", 0)
  ws()
  if (pos <= len) fail("trailing data")
  emit("!end", "end", "")
}
ADV_JSON
}

adv_gpt_program() {
  cat <<'ADV_GPT'
# Read-only verification of the protective MBR and both GPT copies.
BEGIN {
  for (i = 0; i < 256; i++) {
    c = i
    for (j = 0; j < 8; j++) {
      if (and(c, 1)) c = xor(rshift(c, 1), 3988292384)
      else c = rshift(c, 1)
    }
    tab[i] = c
  }
  mode = ENVIRON["ADV_GPT_MODE"]
  ss = ENVIRON["ADV_SS"] + 0
  total = ENVIRON["ADV_TOTAL"] + 0
}
/^#/ { section = substr($0, 2); next }
{
  for (i = 1; i <= NF; i++) {
    if (section == "MBR") m[mn++] = $i + 0
    else if (section == "P") p[pn++] = $i + 0
    else if (section == "B") b[bn++] = $i + 0
    else if (section == "PE") pe[pen++] = $i + 0
    else if (section == "BE") be[ben++] = $i + 0
  }
}
function fail(msg) { print msg > "/dev/stderr"; failed = 1; exit 1 }
function le(a, off, n,    i, v, mul) {
  v = 0; mul = 1
  for (i = 0; i < n; i++) { v += a[off + i] * mul; mul *= 256 }
  if (v > 9007199254740991) fail("GPT contains an out-of-range value")
  return v
}
function crc(a, n, header,    c, i, x) {
  c = 4294967295
  for (i = 0; i < n; i++) {
    x = a[i]
    if (header && i >= 16 && i < 20) x = 0
    c = xor(rshift(c, 8), tab[and(xor(c, x), 255)])
  }
  return xor(c, 4294967295)
}
function hx(n) {
  return substr("0123456789ABCDEF", int(n / 16) + 1, 1) substr("0123456789ABCDEF", n % 16 + 1, 1)
}
function guid(a, off,    order, k, n, out, idx) {
  split("3 2 1 0 5 4 7 6 8 9 10 11 12 13 14 15", order, " ")
  out = ""
  for (k = 1; k <= 16; k++) {
    if (k == 5 || k == 7 || k == 9 || k == 11) out = out "-"
    idx = order[k]
    out = out hx(a[off + idx])
  }
  return out
}
function header(a, n, current, which,    sig, k, hs) {
  if (n != 512) fail("could not read the " which " GPT header")
  sig = ""
  for (k = 0; k < 8; k++) sig = sig sprintf("%c", a[k])
  if (sig != "EFI PART") fail("the " which " GPT header is missing or corrupt")
  hs = le(a, 12, 4)
  if (hs < 92 || hs > 512) fail("invalid " which " GPT header size")
  if (crc(a, hs, 1) != le(a, 16, 4)) fail("the " which " GPT header checksum is invalid")
  if (le(a, 24, 8) != current) fail("the " which " GPT header has an unexpected location")
}
function num(n) { return sprintf("%.0f", n) }
END {
  if (failed) exit 1
  if (mode == "headers") {
    if (mn != 512) fail("could not read the protective MBR")
    if (m[510] != 85 || m[511] != 170 || m[446 + 4] != 238)
      fail("missing protective MBR; refusing an inconsistent partition table")
    for (k = 462; k < 510; k++)
      if (m[k] != 0) fail("hybrid MBR/GPT partition table is not supported")
    header(p, pn, 1, "primary")
    header(b, bn, total - 1, "backup")
    if (le(p, 32, 8) != total - 1 || le(b, 32, 8) != 1)
      fail("GPT copies do not point to each other or the disk size changed")
    for (k = 40; k < 72; k++)
      if (p[k] != b[k]) fail("GPT copies disagree")
    for (k = 80; k < 92; k++)
      if (p[k] != b[k]) fail("GPT copies disagree")
    first = le(p, 40, 8); last = le(p, 48, 8)
    count = le(p, 80, 4); esize = le(p, 84, 4)
    pl = le(p, 72, 8); bl = le(b, 72, 8)
    if (count < 1 || esize < 128 || esize > 4096 || and(esize, esize - 1) != 0 || count * esize > 1048576)
      fail("unsupported GPT partition entry table")
    sectors = int((count * esize + ss - 1) / ss)
    if (pl < 2 || pl + sectors > first || last >= bl || bl + sectors > total - 1 || first > last || last >= total - 1)
      fail("GPT boundaries are inconsistent")
    print "first\t" num(first)
    print "last\t" num(last)
    print "entries\t" num(count)
    print "esize\t" num(esize)
    print "pl\t" num(pl)
    print "bl\t" num(bl)
    print "crc\t" num(le(p, 88, 4))
    print "id\t" guid(p, 56)
  } else if (mode == "entries") {
    count = ENVIRON["ADV_COUNT"] + 0
    esize = ENVIRON["ADV_ESIZE"] + 0
    first = ENVIRON["ADV_FIRST"] + 0
    last = ENVIRON["ADV_LAST"] + 0
    if (pen != count * esize || ben != count * esize) fail("could not read GPT partition entries")
    if (crc(pe, pen, 0) != ENVIRON["ADV_CRC"] + 0) fail("GPT partition entry checksum is invalid")
    for (k = 0; k < pen; k++)
      if (pe[k] != be[k]) fail("GPT copies of the partition entries disagree")
    for (k = 0; k < count; k++) {
      off = k * esize
      used = 0
      for (j = 0; j < 16; j++) if (pe[off + j] != 0) used = 1
      if (!used) continue
      st = le(pe, off + 32, 8); en = le(pe, off + 40, 8)
      if (st < first || en > last || en < st) fail("GPT partition " (k + 1) " is outside the usable disk")
      print "part\t" (k + 1) "\t" num(st) "\t" num(en - st + 1) "\t" guid(pe, off) "\t" guid(pe, off + 16)
    }
  } else fail("unknown GPT check")
}
ADV_GPT
}
# All state below belongs to the Advanced subshell.
declare -A AD_J AD_JT AD_DEV AD_B AD_REQ AD_TGT AD_DISK AD_PART AD_PLAN

adv_is_uint() { [[ $1 =~ ^(0|[1-9][0-9]{0,15})$ ]]; }

adv_uint() {
  adv_is_uint "$1" || adv_die "invalid or missing number for $2"
  return 0
}

adv_load_json() {
  local source=$1 description=$2 key type value ended=0
  AD_J=() AD_JT=()
  while IFS= read -r -d '' key; do
    IFS= read -r -d '' type || adv_die "could not parse $description"
    IFS= read -r -d '' value || adv_die "could not parse $description"
    if [[ $key == '!end' ]]; then ended=1; break; fi
    [[ -n $key ]] || continue
    AD_J[$key]=$value
    AD_JT[$key]=$type
  done < <(printf '%s\n' "$source" | LC_ALL=C gawk "$(adv_json_program)")
  (( ended )) || adv_die "could not parse $description"
}

# adv_run runs a read-only probe and captures both output streams.
adv_run() {
  AD_RC=0
  AD_OUT=$(LC_ALL=C "$@" 2>&1) || AD_RC=$?
}

adv_file() {
  if [[ -n $AD_ROOT ]]; then printf '%s%s' "$AD_ROOT" "$1"
  else printf '%s' "$1"; fi
}

adv_clean() {
  local value=$1
  value=${value//[[:cntrl:]]/?}
  printf '%s' "$value"
}

adv_partname() {
  if [[ $1 == *[0-9] ]]; then printf '%sp%s' "$1" "$2"
  else printf '%s%s' "$1" "$2"; fi
}

adv_lower() { printf '%s' "${1,,}"; }
adv_upper() { printf '%s' "${1^^}"; }

adv_align_up() {
  local n=$1 a=$2
  AD_N=$(( ((n + a - 1) / a) * a ))
}
adv_align_down() { AD_N=$(( ($1 / $2) * $2 )); }

# Resolve /dev/disk/by-* aliases without requiring real devices in a test sysroot.
adv_resolve() {
  local given=$1 resolved
  [[ $given == /dev/* && $given != *'/../'* && $given != */.. && $given != *'/./'* ]] \
    || adv_die "$given is not a device path under /dev"
  if [[ -n ${AD_DEV["$given.owner"]:-} ]]; then
    AD_RESOLVED=$given
    return 0
  fi
  if [[ -n $AD_ROOT ]]; then
    resolved=$(readlink -f -- "$AD_ROOT$given" 2>/dev/null || true)
    if [[ $resolved == "$AD_ROOT"/dev/* ]]; then resolved=${resolved#"$AD_ROOT"}
    else resolved=$given; fi
  else
    resolved=$(readlink -f -- "$given" 2>/dev/null || true)
  fi
  [[ -n $resolved && -n ${AD_DEV["$resolved.owner"]:-} ]] \
    || adv_die "device not found: $given"
  AD_RESOLVED=$resolved
}

adv_read_plan() {
  local file=$1 line mount dev size extra rest lineno=0 n bytes
  local -a fields
  [[ -f $file && -r $file ]] || adv_die "cannot read plan file: $file"
  (( $(wc -c < "$file") <= 16384 )) || adv_die "plan file is too large"
  AD_MOUNTS=()
  while IFS= read -r line || [[ -n $line ]]; do
    lineno=$((lineno + 1))
    tline=${line//$'\t'/}
    [[ $tline != *[[:cntrl:]]* ]] || adv_die "plan line $lineno contains a control character"
    read -r -a fields <<< "$line"
    (( ${#fields[@]} )) || continue
    [[ ${fields[0]} == \#* ]] && continue
    (( ${#fields[@]} == 3 || ${#fields[@]} == 4 )) \
      || adv_die "plan line $lineno: expected <mount point> <disk> <size> [start=<sector>]"
    mount=${fields[0]} dev=${fields[1]} size=${fields[2]} extra=${fields[3]:-}
    case $mount in
      /|/boot|/home|swap) ;;
      *) adv_die "plan line $lineno: unsupported mount point $mount (use /, /boot, /home or swap)" ;;
    esac
    [[ -z ${AD_REQ["$mount.disk"]:-} ]] || adv_die "duplicate assignment or mount point: $mount"
    [[ $dev =~ ^/dev/[A-Za-z0-9_./:+-]+$ ]] || adv_die "plan line $lineno: invalid device $dev"
    if [[ $size == share && $mount != /boot ]]; then
      adv_die "plan line $lineno: share is only available for /boot; use /boot <partition> share"
    fi
    if [[ $size == format || $size == keep || $size == share ]]; then
      (( ${#fields[@]} == 3 )) \
        || adv_die "plan line $lineno: an existing partition takes no additional options; use <mount point> <partition> <format|keep>"
      case $mount:$size in
        /:format|/home:format|/home:keep|swap:format|swap:keep) ;;
        /:keep) adv_die "plan line $lineno: root (/) must use format; it cannot be kept" ;;
        /boot:share) ;;
        /boot:*) adv_die "plan line $lineno: reusing an EFI system partition is not available; Advanced mode creates a new EFI system partition" ;;
      esac
      AD_REQ["$mount.disk"]=$dev
      AD_REQ["$mount.bytes"]=existing
      AD_REQ["$mount.start"]=''
      AD_REQ["$mount.action"]=$size
      AD_REQ["$mount.original"]=$dev
      continue
    fi
    bytes=$size
    if [[ $size != rest ]]; then
      if [[ $size =~ ^([1-9][0-9]{0,8})(MiB|GiB)$ ]]; then
        n=${BASH_REMATCH[1]}
        if [[ ${BASH_REMATCH[2]} == GiB ]]; then bytes=$((n * 1073741824))
        else bytes=$((n * 1048576)); fi
      else
        adv_die "plan line $lineno: size must be rest, a whole number of MiB, or a whole number of GiB"
      fi
    fi
    AD_REQ["$mount.disk"]=$dev
    AD_REQ["$mount.bytes"]=$bytes
    AD_REQ["$mount.start"]=''
    if (( ${#fields[@]} == 4 )); then
      [[ $extra == start=* ]] || adv_die "plan line $lineno: unknown option $extra"
      rest=${extra#start=}
      adv_uint "$rest" "start sector on plan line $lineno"
      AD_REQ["$mount.start"]=$rest
    fi
  done < "$file"

  [[ -n ${AD_REQ["/.disk"]:-} ]] || adv_die "the plan needs exactly one root (/)"
  if [[ -z ${AD_REQ["/boot.disk"]:-} ]]; then
    AD_REQ["/boot.disk"]=${AD_REQ["/.disk"]}
    AD_REQ["/boot.bytes"]=1073741824
    AD_REQ["/boot.start"]=''
    if [[ -n ${AD_REQ["/.action"]:-} ]]; then AD_REQ["/boot.auto"]=1; fi
  fi
  [[ ${AD_REQ["/boot.action"]:-} == share || ${AD_REQ["/boot.bytes"]} == 1073741824 ]] \
    || adv_die "the new EFI system partition must be 1GiB"
  AD_MOUNTS=(/boot / /home swap)
  for mount in / /home swap; do
    [[ -n ${AD_REQ["$mount.disk"]:-} ]] || continue
    bytes=${AD_REQ["$mount.bytes"]}
    [[ $bytes != rest && $bytes != existing ]] || continue
    if [[ $mount == / ]]; then
      (( bytes >= 20000000000 )) || adv_die "root (/) must be at least 20000000000 bytes"
    else
      (( bytes >= 1073741824 )) || adv_die "$mount must be at least 1 GiB"
    fi
  done
}

# Resolve a plan entry to the whole disk that contains it.
adv_request_device() {
  local m=$1 part owner
  if [[ $m == /boot && ${AD_REQ["/boot.auto"]:-} == 1 ]]; then
    adv_resolve "${AD_REQ["/.original"]}"
    part=$AD_RESOLVED
    [[ ${AD_DEV["$part.type"]:-} == part ]] \
      || adv_die "$part is not a partition; / with format needs an existing partition such as /dev/sda2"
    AD_RESOLVED=${AD_DEV["$part.owner"]}
    return 0
  fi
  if [[ -z ${AD_REQ["$m.action"]:-} ]]; then
    adv_resolve "${AD_REQ["$m.disk"]}"
    return 0
  fi
  adv_resolve "${AD_REQ["$m.original"]}"
  part=$AD_RESOLVED
  [[ ${AD_DEV["$part.type"]:-} == part ]] \
    || adv_die "$part is not a partition; $m with ${AD_REQ["$m.action"]} needs an existing partition such as /dev/sda2"
  owner=${AD_DEV["$part.owner"]}
  [[ ${AD_DEV["$part.parent"]} == "$owner" ]] \
    || adv_die "$part is on the wrong disk: it is not directly on $owner"
  if [[ -n ${AD_REQ["$m.partition"]:-} && ${AD_REQ["$m.partition"]} != "$part" ]] \
     || { [[ -n ${AD_REQ["$m.parent"]:-} && ${AD_REQ["$m.parent"]} != "$owner" ]]; }; then
    adv_die "${AD_REQ["$m.original"]} now refers to a different partition or disk"
  fi
  AD_REQ["$m.partition"]=$part
  AD_REQ["$m.parent"]=$owner
  AD_RESOLVED=$owner
}

# Check an existing ESP for sharing without mounting it.
# On failure, prints one reason code and returns 1. On success, AD_SHARED_FREE holds
# the free bytes when the function is called directly.
ad_check_shared_esp() {
  local dev=${1:-} file type info line key entry free='' count=0 has_efi=0
  local version='' fstype=''
  AD_SHARED_REASON="ok"
  AD_SHARED_FREE=''
  [[ -n $dev ]] || AD_SHARED_REASON="invalid-device"
  file=$dev
  if [[ -n ${AD_ROOT:-} && $dev == /dev/* ]]; then file="$AD_ROOT$dev"; fi

  if [[ $AD_SHARED_REASON == ok ]]; then
    if ! type=$(LC_ALL=C lsblk -no PARTTYPE "$dev" 2>/dev/null); then
      AD_SHARED_REASON="partition-type-check-failed"
    else
      type=${type//[[:space:]]/}
      [[ ${type,,} == c12a7328-f81f-11d2-ba4b-00a0c93ec93b ]] || AD_SHARED_REASON="not-esp"
    fi
  fi
  if [[ $AD_SHARED_REASON == ok ]]; then
    if ! info=$(LC_ALL=C blkid -p -o export "$file" 2>/dev/null); then
      AD_SHARED_REASON="filesystem-check-failed"
    else
      while IFS= read -r line; do
        key=${line%%=*}
        case $key in
          VERSION) version=${line#*=} ;;
          TYPE) fstype=${line#*=} ;;
        esac
      done <<< "$info"
      [[ $version == FAT32 && $fstype == vfat ]] || AD_SHARED_REASON=not-fat32
    fi
  fi
  if [[ $AD_SHARED_REASON == ok ]]; then
    if ! info=$(MTOOLS_SKIP_CHECK=1 LC_ALL=C mdir -i "$file" ::/ 2>/dev/null); then
      AD_SHARED_REASON="free-space-check-failed"
    else
      while IFS= read -r line; do
        if [[ $line == *' bytes free'* ]]; then
          line=${line%% bytes free*}
          free=${line//[[:space:],]/}
          count=$((count + 1))
        fi
      done <<< "$info"
      if (( count != 1 )) || [[ ! $free =~ ^[0-9]{1,16}$ ]]; then
        AD_SHARED_REASON="free-space-check-failed"
      else
        AD_SHARED_FREE=$((10#$free))
        (( AD_SHARED_FREE >= 536870912 )) || AD_SHARED_REASON="insufficient-space"
      fi
    fi
  fi
  if [[ $AD_SHARED_REASON == ok ]]; then
    if info=$(MTOOLS_SKIP_CHECK=1 LC_ALL=C mdir -b -a -i "$file" ::/EFI 2>/dev/null); then
      while IFS= read -r line; do
        entry=${line%/}
        entry=${entry##*/}
        [[ ${entry,,} != demiarch ]] || AD_SHARED_REASON="demiarch-exists"
      done <<< "$info"
    else
      # An ESP without an EFI directory is usable if its root can be read.
      if info=$(MTOOLS_SKIP_CHECK=1 LC_ALL=C mdir -b -a -i "$file" ::/ 2>/dev/null); then
        while IFS= read -r line; do
          entry=${line%/}
          entry=${entry##*/}
          [[ ${entry,,} != efi ]] || has_efi=1
        done <<< "$info"
        (( ! has_efi )) || AD_SHARED_REASON="efi-directory-check-failed"
      else
        AD_SHARED_REASON="efi-directory-check-failed"
      fi
    fi
  fi
  if [[ $AD_SHARED_REASON != ok ]]; then
    printf '%s\n' "$AD_SHARED_REASON"
    return 1
  fi
  return 0
}

# Shared refusal for Windows filesystems, used by the planner and the UI.
adv_check_windows_fs() {
  local part=$1 fs
  shift
  AD_WINDOWS_ERROR=''
  for fs in "$@"; do
    case ${fs,,} in
      ntfs|ntfs3|bitlocker)
        AD_WINDOWS_ERROR="$part contains $fs and is read-only here. Choose another partition."
        return 1 ;;
    esac
  done
  return 0
}

# Read the current signature of a selected partition and refuse Windows filesystems.
adv_check_windows_target() {
  local part=$1
  AD_WINDOWS_ERROR='' AD_SIG=''
  if ! adv_blkid "$part"; then
    AD_WINDOWS_ERROR="cannot check the filesystem of $part: $AD_B_ERROR"
    return 1
  fi
  if (( AD_B_FOUND )); then AD_SIG=$AD_OUT; fi
  adv_check_windows_fs "$part" "${AD_B[TYPE]:-}" "${AD_DEV["$part.fstype"]:-}" \
    "${AD_DEV["$part.fs"]:-}" "${AD_DEV["$part.bt"]:-}"
}

# Partitions that Advanced mode must never format or reuse.
adv_protected() {
  local dev=$1 type fs
  AD_PROTECTED=''
  for type in "${AD_DEV["$dev.parttype"]:-}" "${AD_PART["$dev.type"]:-}"; do
    case ${type^^} in
      C12A7328-F81F-11D2-BA4B-00A0C93EC93B) AD_PROTECTED="EFI system partition" ;;
      E3C9E316-0B5C-4DB8-817D-F92DF00215AE|DE94BBA4-06D1-4D40-A16A-BFD50179D6AC)
        AD_PROTECTED="Microsoft reserved or Windows recovery partition" ;;
      21686148-6449-6E6F-744E-656564454649) AD_PROTECTED="BIOS boot partition" ;;
    esac
  done
  for fs in "${AD_DEV["$dev.fstype"]:-}" "${AD_DEV["$dev.fs"]:-}" "${AD_DEV["$dev.bt"]:-}"; do
    case ${fs,,} in
      bitlocker|crypto_luks|lvm2_member|linux_raid_member)
        AD_PROTECTED="contains $fs" ;;
    esac
  done
  if [[ -n ${AD_DEV["$dev.pt"]:-} ]]; then
    AD_PROTECTED="contains another partition table"
  fi
  return 0
}

# The current filesystem signature, read directly rather than from cached device data.
adv_signature() {
  adv_blkid "$1" || adv_die "cannot check the filesystem signature of $1: $AD_B_ERROR"
  AD_SIG=''
  if (( AD_B_FOUND )); then AD_SIG=$AD_OUT; fi
  return 0
}

adv_record_existing() {
  local m=$1 disk=$2 part=${AD_REQ["$1.partition"]} action=${AD_REQ["$1.action"]}
  local other num start end size fs uuid
  [[ ${AD_DEV["$part.owner"]:-} == "$disk" && ${AD_DEV["$part.parent"]:-} == "$disk" \
     && -n ${AD_PART["$part.start"]:-} && " ${AD_DISK["$disk.parts"]:-} " == *" $part "* ]] \
    || adv_die "$part is on the wrong disk: it is not a partition on $disk"
  num=${AD_PART["$part.number"]}
  [[ $part == "$(adv_partname "$disk" "$num")" ]] \
    || adv_die "$part is on the wrong disk: its name does not belong to $disk"
  [[ -z ${AD_DEV["$part.partn"]:-} || ${AD_DEV["$part.partn"]} == "$num" ]] \
    || adv_die "$part has an inconsistent partition number"
  for other in "${AD_MOUNTS[@]}"; do
    [[ $other != "$m" && -n ${AD_REQ["$other.action"]:-} ]] || continue
    [[ ${AD_REQ["$other.partition"]:-} != "$part" ]] \
      || adv_die "$part is selected more than once ($other and $m)"
  done
  [[ -z ${AD_DEV["$part.busy"]:-} ]] \
    || adv_die "$part ${AD_DEV["$part.busy"]}; unmount or deactivate it before installing"
  [[ -z ${AD_DEV["$part.probeerror"]:-} ]] || adv_die "${AD_DEV["$part.probeerror"]}"
  adv_protected "$part"
  if [[ $m == /boot && $action == share ]]; then
    local shared_fs
    if ! ad_check_shared_esp "$part" >/dev/null; then
      adv_die "cannot share $part: ${AD_SHARED_REASON:-shared-esp-check-failed}"
    fi
    [[ ${AD_PART["$part.type"]^^} == C12A7328-F81F-11D2-BA4B-00A0C93EC93B ]] \
      || adv_die "cannot share $part: not-esp"
    [[ -z ${AD_DEV["$part.pt"]:-} ]] || adv_die "refusing to use $part (contains another partition table)"
    for shared_fs in "${AD_DEV["$part.fstype"]:-}" "${AD_DEV["$part.fs"]:-}" "${AD_DEV["$part.bt"]:-}"; do
      case ${shared_fs,,} in
        bitlocker|crypto_luks|lvm2_member|linux_raid_member)
          adv_die "refusing to use $part (contains $shared_fs)" ;;
      esac
    done
    AD_PLAN["$m.shared_free"]=$AD_SHARED_FREE
  else
    [[ -z $AD_PROTECTED ]] || adv_die "refusing to use $part ($AD_PROTECTED)"
  fi
  adv_check_windows_fs "$part" "${AD_DEV["$part.fstype"]:-}" "${AD_DEV["$part.fs"]:-}" \
    "${AD_DEV["$part.bt"]:-}" || adv_die "$AD_WINDOWS_ERROR"
  [[ -n ${AD_DEV["$part.partuuid"]:-} && ${AD_DEV["$part.partuuid"]} != 00000000-0000-0000-0000-000000000000 ]] \
    || adv_die "$part has no partition UUID"

  start=${AD_PART["$part.start"]}; end=${AD_PART["$part.end"]}
  size=$(( (end - start) * AD_DISK["$disk.ss"] ))
  if [[ $m == / ]]; then
    (( size >= 20000000000 )) \
      || adv_die "root (/) on $part is $size bytes; root (/) must be at least 20000000000 bytes"
  fi

  adv_check_windows_target "$part" || adv_die "$AD_WINDOWS_ERROR"
  fs=${AD_B[TYPE]:-}
  uuid=${AD_B[UUID]:-}
  if [[ -n ${AD_B[PTTYPE]:-} ]]; then
    adv_die "refusing to use $part (contains another partition table)"
  fi
  case ${fs,,} in
    bitlocker|crypto_luks|lvm2_member|linux_raid_member)
      adv_die "refusing to use $part (contains $fs)" ;;
  esac
  if [[ -n ${AD_DEV["$part.fstype"]:-} && ${AD_DEV["$part.fstype"]} != "$fs" ]]; then
    adv_die "inconsistent filesystem information on $part; refresh the disk information and try again"
  fi
  if [[ -n ${AD_DEV["$part.uuid"]:-} && ${AD_DEV["$part.uuid"],,} != "${uuid,,}" ]]; then
    adv_die "inconsistent filesystem UUID on $part; refresh the disk information and try again"
  fi

  AD_PLAN["$m.disk"]=$disk
  AD_PLAN["$m.start"]=$start
  AD_PLAN["$m.end"]=$end
  AD_PLAN["$m.number"]=$num
  AD_PLAN["$m.part"]=$part
  AD_PLAN["$m.type"]=${AD_PART["$part.type"]}
  AD_PLAN["$m.name"]=${AD_DEV["$part.partlabel"]:-}
  AD_PLAN["$m.action"]=$action
  AD_PLAN["$m.partuuid"]=${AD_DEV["$part.partuuid"]^^}
  AD_PLAN["$m.fsuuid"]=$uuid
  AD_PLAN["$m.signature"]=$AD_SIG

  if [[ $action == share ]]; then
    [[ $m == /boot && $fs == vfat && ${AD_B[VERSION]:-} == FAT32 ]] || adv_die "cannot share $part: not-fat32"
    AD_PLAN["$m.fs"]=FAT32
  elif [[ $action == keep ]]; then
    if [[ $m == /home ]]; then
      case $fs in
        ext4|btrfs|xfs) ;;
        *) adv_die "cannot keep $part as /home: ${fs:-no filesystem detected} is not a supported filesystem (use ext4, btrfs or xfs, or choose format)" ;;
      esac
    elif [[ $m == swap ]]; then
      [[ $fs == swap ]] || adv_die "cannot keep $part as swap: ${fs:-no filesystem detected} is not an existing swap filesystem"
    else
      adv_die "$m cannot be kept"
    fi
    [[ $uuid =~ ^[A-Za-z0-9-]+$ ]] || adv_die "cannot keep $part: it has no usable filesystem UUID"
    AD_PLAN["$m.fs"]=$fs
  elif [[ $m == swap ]]; then
    AD_PLAN["$m.fs"]=swap
  else
    AD_PLAN["$m.fs"]=Btrfs
  fi
}

# Action planned for an existing device: format, keep, or empty when not touched.
adv_existing_action() {
  local dev=$1 m
  AD_ACTION='' AD_ACTION_MOUNT=''
  for m in "${AD_MOUNTS[@]}"; do
    if [[ -n ${AD_PLAN["$m.action"]:-} && ${AD_PLAN["$m.part"]:-} == "$dev" ]]; then
      AD_ACTION=${AD_PLAN["$m.action"]}
      AD_ACTION_MOUNT=$m
      return 0
    fi
  done
  return 0
}

adv_has_partitions() {
  local dev
  for dev in "${AD_DEVICES[@]}"; do
    [[ ${AD_DEV["$dev.owner"]} == "$1" && ${AD_DEV["$dev.type"]} == part ]] && return 0
  done
  return 1
}

# Description used before erasing an existing partition.
adv_erase_summary() {
  local dev=$1 b=${AD_DEV["$1.size"]} fs=${AD_DEV["$1.fs"]} label=${AD_DEV["$1.fslabel"]} out
  out="$dev ($(printf '%d.%d GiB' $((b / 1073741824)) $(( (b % 1073741824) * 10 / 1073741824 ))), "
  out+="$(adv_clean "${fs:-no filesystem detected}")"
  [[ -z $label ]] || out+=", label '$(adv_clean "$label")'"
  printf '%s) WILL BE ERASED' "$out"
}

adv_sysdir() {
  local name=$1 owner dir
  dir=$AD_ROOT/sys/block/$name
  owner=${AD_DEV["/dev/$name.owner"]:-}
  if [[ -d $AD_ROOT/sys/class/block/$name ]]; then
    AD_DIR=$AD_ROOT/sys/class/block/$name
  elif [[ -d $dir ]]; then
    AD_DIR=$dir
  elif [[ -n $owner && -d $AD_ROOT/sys/block/${owner#/dev/}/$name ]]; then
    AD_DIR=$AD_ROOT/sys/block/${owner#/dev/}/$name
  else
    AD_DIR=''
  fi
}

adv_sysread() {
  local name=$1 field=$2 value=''
  adv_sysdir "$name"
  if [[ -n $AD_DIR && -r $AD_DIR/$field ]]; then
    IFS= read -r value < "$AD_DIR/$field" || true
  fi
  AD_VALUE=$value
}

adv_busy() {
  local dev=$1 reason=$2 owner
  owner=${AD_DEV["$dev.owner"]:-}
  [[ -n $owner ]] || return 0
  if [[ -z ${AD_DISK["$owner.busy"]:-} ]]; then
    AD_DISK["$owner.busy"]="$dev $reason"
  fi
  if [[ -z ${AD_DEV["$dev.busy"]:-} ]]; then
    AD_DEV["$dev.busy"]=$reason
  fi
}

# Walk the lsblk tree. Descendants inherit the whole disk that contains them.
adv_walk_lsblk() {
  local base=$1 owner=$2 parent=$3
  local path name type field i=0 mount child
  path=${AD_J["$base.path"]:-}
  name=${AD_J["$base.name"]:-}
  type=${AD_J["$base.type"]:-}
  if [[ -z $path && -n $name ]]; then path=/dev/$name; fi
  [[ -n $path ]] || adv_die "lsblk returned a device without a name"
  if [[ -z $owner && ( $type == disk || ( $type == loop && $path =~ ^/dev/loop[0-9]+$ && ${DEMIARCH_ADVANCED_TEST:-} == demiarch-advanced-loop-or-mock-test ) ) ]]; then
    [[ $path =~ ^/dev/[A-Za-z0-9_-]+$ ]] || adv_die "lsblk returned an unexpected disk path"
    owner=$path
    if [[ -z ${AD_DISK["$owner.seen"]:-} ]]; then
      AD_DISKS+=("$owner")
      AD_DISK["$owner.seen"]=1
    fi
  fi
  if [[ -n $parent && $type != part && -n $owner ]]; then
    adv_busy "$parent" "is used by $type device $path"
  fi
  if [[ -n $owner ]]; then
    if [[ -n ${AD_DEV["$path.owner"]:-} && ${AD_DEV["$path.owner"]} != "$owner" ]]; then
      # A stacked device can span several disks. Mark both as in use.
      adv_busy "$owner" "shares $type device $path"
      adv_busy "${AD_DEV["$path.owner"]}" "shares $type device $path"
    elif [[ -z ${AD_DEV["$path.owner"]:-} ]]; then
      AD_DEVICES+=("$path")
      AD_DEV["$path.owner"]=$owner
      AD_DEV["$path.parent"]=$parent
      for field in name kname type size log-sec maj:min model serial tran ro rm pttype ptuuid parttype partuuid partn partlabel start fstype uuid label; do
        AD_DEV["$path.$field"]=${AD_J["$base.$field"]:-}
      done
      [[ -n ${AD_DEV["$path.kname"]} ]] || AD_DEV["$path.kname"]=${path#/dev/}
    fi
    child=${AD_JT["$base.mountpoints"]:-}
    if [[ $child == array ]]; then
      while [[ -n ${AD_JT["$base.mountpoints[$i]"]:-} ]]; do
        mount=${AD_J["$base.mountpoints[$i]"]:-}
        if [[ -n $mount ]]; then
          if [[ $mount == '[SWAP]' ]]; then adv_busy "$path" "is active swap"
          else adv_busy "$path" "is mounted at $mount"; fi
          if [[ $mount == /run/archiso || $mount == /run/archiso/* ]]; then
            AD_LIVE["$owner"]=1
          fi
        fi
        i=$((i + 1))
      done
    fi
  fi
  if [[ -n ${AD_JT["$base.children"]:-} ]]; then
    [[ ${AD_JT["$base.children"]} == array ]] || adv_die "lsblk returned invalid children"
    i=0
    while [[ -n ${AD_JT["$base.children[$i]"]:-} ]]; do
      adv_walk_lsblk "$base.children[$i]" "$owner" "$path"
      i=$((i + 1))
    done
  fi
}

adv_unescape() {
  local value=$1
  value=${value//\\040/ }
  value=${value//\\011/ }
  value=${value//\\012/ }
  value=${value//\\134/\\}
  AD_UNESCAPED=$value
}

# Find every top-level disk associated with a mount or swap source.
adv_find_devices() {
  local source=$1 majmin=$2 dev resolved='' candidate
  AD_FOUND=()
  if [[ $source == /dev/* ]]; then
    if [[ -n ${AD_DEV["$source.owner"]:-} ]]; then
      resolved=$source
    elif [[ -z $AD_ROOT ]]; then
      resolved=$(readlink -f -- "$source" 2>/dev/null || true)
    else
      resolved=$(readlink -f -- "$AD_ROOT$source" 2>/dev/null || true)
      resolved=${resolved#"$AD_ROOT"}
    fi
    # Btrfs can report a subvolume suffix only in some tools; exact paths are usual.
  fi
  for dev in "${AD_DEVICES[@]}"; do
    candidate=0
    [[ -z $resolved || $dev != "$resolved" ]] || candidate=1
    [[ -z $majmin || ${AD_DEV["$dev.maj:min"]} != "$majmin" ]] || candidate=1
    if (( candidate )); then AD_FOUND+=("$dev"); fi
  done
}

# Follow loop devices and other hidden layers back to physical disks for live media.
adv_live_source() {
  local source=$1 majmin=$2 depth=${3:-0} dev name slave
  (( depth < 8 )) || return 0
  adv_find_devices "$source" "$majmin"
  for dev in "${AD_FOUND[@]}"; do
    AD_LIVE["${AD_DEV["$dev.owner"]}"]=1
  done
  [[ $source == /dev/* ]] || return 0
  name=${source#/dev/}
  [[ $name =~ ^[A-Za-z0-9_-]+$ ]] || return 0
  # Optical installation media cannot be an internal installation target.
  if [[ $name == sr[0-9]* ]]; then
    AD_LIVE["$source"]=1
  fi
  while IFS= read -r slave; do
    [[ -n $slave ]] || continue
    adv_live_source "/dev/${slave##*/}" '' $((depth + 1))
  done < <(find "$AD_ROOT/sys/block/$name/slaves" -mindepth 1 -maxdepth 1 2>/dev/null || true)
}

adv_scan_usage() {
  local dev name holder line majmin source mountpoint rest fstype target
  local -a fields
  local mounts=$AD_ROOT/proc/self/mountinfo swaps=$AD_ROOT/proc/swaps
  [[ -r $mounts ]] || adv_die "cannot read mount information"
  [[ -r $swaps ]] || adv_die "cannot read swap information"

  for dev in "${AD_DEVICES[@]}"; do
    name=${AD_DEV["$dev.kname"]}
    adv_sysdir "$name"
    if [[ -n $AD_DIR ]]; then
      while IFS= read -r holder; do
        [[ -n $holder ]] || continue
        adv_busy "$dev" "is held by /dev/${holder##*/}"
      done < <(find "$AD_DIR/holders" -mindepth 1 -maxdepth 1 2>/dev/null || true)
    fi
  done

  while IFS= read -r line || [[ -n $line ]]; do
    [[ -n $line ]] || continue
    read -r -a fields <<< "$line"
    (( ${#fields[@]} >= 10 )) || adv_die "invalid mount information"
    majmin=${fields[2]}
    mountpoint=${fields[4]}
    local i foundsep=0
    source='' fstype=''
    for ((i=6; i<${#fields[@]}; i++)); do
      if [[ ${fields[i]} == - ]]; then
        fstype=${fields[i+1]:-}
        source=${fields[i+2]:-}
        foundsep=1
        break
      fi
    done
    (( foundsep )) || adv_die "invalid mount information"
    adv_unescape "$source"; source=$AD_UNESCAPED
    adv_unescape "$mountpoint"; mountpoint=$AD_UNESCAPED
    if [[ $mountpoint == /mnt || $mountpoint == /mnt/* ]]; then
      AD_MNT_BUSY=$mountpoint
    fi
    adv_find_devices "$source" "$majmin"
    for dev in "${AD_FOUND[@]}"; do
      adv_busy "$dev" "is mounted at $mountpoint"
    done
    if [[ $mountpoint == /run/archiso || $mountpoint == /run/archiso/* ]]; then
      adv_live_source "$source" "$majmin"
    fi
  done < "$mounts"

  local first=1
  while IFS= read -r line || [[ -n $line ]]; do
    if (( first )); then first=0; continue; fi
    [[ -n $line ]] || continue
    read -r source rest <<< "$line"
    adv_unescape "$source"; source=$AD_UNESCAPED
    adv_find_devices "$source" ''
    for dev in "${AD_FOUND[@]}"; do adv_busy "$dev" "is active swap"; done

    # Swap files are also a use of the filesystem containing them.
    if [[ $source != /dev/* && -e $AD_ROOT$source ]]; then
      local swapdev
      swapdev=$(stat -c '%d' -- "$AD_ROOT$source" 2>/dev/null || true)
      if adv_is_uint "$swapdev"; then
        # Linux major/minor encoding from the kernel's dev_t.
        local major minor
        major=$(( ((swapdev >> 8) & 4095) | ((swapdev >> 32) & 4294963200) ))
        minor=$(( (swapdev & 255) | ((swapdev >> 12) & 4294967040) ))
        adv_find_devices '' "$major:$minor"
        for dev in "${AD_FOUND[@]}"; do adv_busy "$dev" "contains the active swap file $source"; done
      fi
    fi
  done < "$swaps"

  if [[ -d $AD_ROOT/run/archiso && ${#AD_LIVE[@]} -eq 0 ]]; then
    adv_die "cannot identify the live installer media"
  fi
}

adv_blkid() {
  local dev=$1 line key value
  shift
  AD_B=()
  adv_run blkid -p -o export "$@" "$dev"
  if (( AD_RC == 2 )) && [[ -z $AD_OUT ]]; then
    AD_B_FOUND=0
    return 0
  fi
  if (( AD_RC != 0 )); then
    AD_B_ERROR=${AD_OUT:-blkid exited with status $AD_RC}
    return 1
  fi
  AD_B_FOUND=1
  while IFS= read -r line; do
    [[ $line == *=* ]] || { AD_B_ERROR="unexpected blkid output for $dev"; return 1; }
    key=${line%%=*}
    value=${line#*=}
    AD_B["$key"]=$value
  done <<< "$AD_OUT"
  return 0
}

adv_scan_signatures() {
  local dev type uuid file
  for dev in "${AD_DEVICES[@]}"; do
    type=${AD_DEV["$dev.type"]}
    AD_DEV["$dev.fs"]=${AD_DEV["$dev.fstype"]}
    AD_DEV["$dev.fsuuid"]=${AD_DEV["$dev.uuid"]}
    AD_DEV["$dev.fslabel"]=${AD_DEV["$dev.label"]}
    AD_DEV["$dev.probeerror"]=''
    case $type in
      disk|part|crypt|lvm|raid*|md*|mpath|dm*) ;;
      *) continue ;;
    esac
    file=$(adv_file "$dev")
    if [[ ! -r $file ]]; then
      AD_DEV["$dev.probeerror"]="cannot read $dev (run as root)"
      continue
    fi
    if adv_blkid "$dev"; then
      if (( AD_B_FOUND )); then
        AD_DEV["$dev.pt"]=${AD_B[PTTYPE]:-}
        AD_DEV["$dev.ptid"]=${AD_B[PTUUID]:-}
        AD_DEV["$dev.bt"]=${AD_B[TYPE]:-}
        AD_DEV["$dev.bu"]=${AD_B[UUID]:-}
        [[ -z ${AD_B[TYPE]:-} ]] || AD_DEV["$dev.fs"]=${AD_B[TYPE]}
        [[ -z ${AD_B[UUID]:-} ]] || AD_DEV["$dev.fsuuid"]=${AD_B[UUID]}
        [[ -z ${AD_B[LABEL]:-} ]] || AD_DEV["$dev.fslabel"]=${AD_B[LABEL]}
        AD_DEV["$dev.signature"]=1
      else
        AD_DEV["$dev.signature"]=0
      fi
    else
      AD_DEV["$dev.probeerror"]=$AD_B_ERROR
    fi
  done

  # Refuse any repeated filesystem UUID: UUID= mounts and boot arguments must be unambiguous.
  declare -A seen=()
  for dev in "${AD_DEVICES[@]}"; do
    uuid=${AD_DEV["$dev.fsuuid"]}
    [[ -n $uuid ]] || continue
    uuid=${uuid,,}
    if [[ -n ${seen["$uuid"]:-} ]]; then
      adv_die "duplicate filesystem UUID $uuid on ${seen["$uuid"]} and $dev"
    fi
    seen["$uuid"]=$dev
    # If lsblk and blkid disagree, do not ignore the cached identifier either.
    local cached=${AD_DEV["$dev.uuid"]}
    if [[ -n $cached && ${cached,,} != "$uuid" ]]; then
      adv_die "inconsistent filesystem UUID on $dev; refresh the disk information and try again"
    fi
  done
}

# Read raw bytes with od, which only reads.
adv_dump() {
  od -An -v -tu1 -j "$2" -N "$3" "$1"
}

adv_check_target() {
  local disk=$1 name=${1#/dev/} dev path file
  [[ -z ${AD_LIVE["$disk"]:-} ]] || adv_die "$disk is the live installer media"
  case $name in
    mmcblk*boot*|mmcblk*rpmb) adv_die "$disk is not an eligible internal disk" ;;
    nvme*n*|sd*|vd*|xvd*|hd*|mmcblk*) ;;
    *) adv_die "$disk is not an eligible internal disk" ;;
  esac
  [[ -z ${AD_DISK["$disk.busy"]:-} ]] || adv_die "$disk is in use: ${AD_DISK["$disk.busy"]}"
  path=$(readlink -f "$AD_ROOT/sys/block/$name" 2>/dev/null || true)
  if [[ ${AD_DEV["$disk.tran"]} == usb || $path == */usb* ]]; then
    adv_die "$disk is a USB drive; choose an internal disk"
  fi
  case ${AD_DEV["$disk.rm"]} in
    false|0) ;;
    true|1) adv_die "$disk is a removable drive; choose an internal disk" ;;
    *) adv_die "cannot determine whether $disk is removable" ;;
  esac
  adv_sysread "$name" removable
  [[ $AD_VALUE != 1 ]] || adv_die "$disk is a removable drive; choose an internal disk"

  for dev in "${AD_DEVICES[@]}"; do
    [[ ${AD_DEV["$dev.owner"]} == "$disk" ]] || continue
    case ${AD_DEV["$dev.ro"]} in
      false|0) ;;
      true|1) adv_die "$dev is read-only" ;;
      *) adv_die "cannot determine whether $dev is read-only" ;;
    esac
    adv_sysread "${AD_DEV["$dev.kname"]}" ro
    [[ $AD_VALUE != 1 ]] || adv_die "$dev is read-only"
    [[ -z ${AD_DEV["$dev.probeerror"]} ]] || adv_die "${AD_DEV["$dev.probeerror"]}"
    case ${AD_DEV["$dev.type"]} in
      disk|part) ;;
      *) adv_die "$disk is in use by ${AD_DEV["$dev.type"]} device $dev" ;;
    esac
  done

  file=$(adv_file "$disk")
  if [[ -z $AD_ROOT ]]; then
    [[ -b $file ]] || adv_die "$disk is not a block device"
  fi
  [[ -z ${AD_DEV["$disk.fs"]} && -z ${AD_DEV["$disk.bt"]:-} ]] \
    || adv_die "$disk contains ${AD_DEV["$disk.fs"]:-${AD_DEV["$disk.bt"]}} directly on the whole disk"

  local size ss syssize
  size=${AD_DEV["$disk.size"]}
  ss=${AD_DEV["$disk.log-sec"]}
  adv_uint "$size" "size of $disk"
  [[ $ss == 512 || $ss == 4096 ]] || adv_die "$disk has an unsupported logical sector size: $ss"
  (( size > 2 * 1048576 && size % ss == 0 )) || adv_die "$disk is too small or has an invalid size"
  adv_sysread "$name" size
  syssize=$AD_VALUE
  if [[ -n $syssize ]]; then
    adv_uint "$syssize" "sysfs size of $disk"
    (( syssize * 512 == size )) || adv_die "inconsistent size reported for $disk"
  fi
  AD_DISK["$disk.ss"]=$ss
  AD_DISK["$disk.total"]=$((size / ss))
  AD_DISK["$disk.align"]=$((1048576 / ss))
}

adv_read_table() {
  local disk=$1 file size ss total key value output
  local -A g=() raw=()
  local dev node suffix num st len i base label
  file=$(adv_file "$disk")
  size=${AD_DEV["$disk.size"]}
  ss=${AD_DISK["$disk.ss"]}
  total=${AD_DISK["$disk.total"]}
  AD_DISK["$disk.parts"]=''

  adv_run sfdisk --json "$disk"
  if (( AD_RC != 0 )); then
    [[ $AD_RC == 1 && $AD_OUT == "sfdisk: $disk: does not contain a recognized partition table" ]] \
      || adv_die "cannot read the partition table of $disk: $AD_OUT"
    adv_check_blank "$disk"
    return 0
  fi
  adv_load_json "$AD_OUT" "the partition table of $disk"
  base=.partitiontable
  label=${AD_J["$base.label"]:-}
  [[ $label == gpt ]] || adv_die "$disk does not have a GPT partition table (found ${label:-none}); MBR and other layouts are not supported"
  [[ ${AD_J["$base.device"]:-} == "$disk" && ${AD_J["$base.unit"]:-} == sectors ]] \
    || adv_die "sfdisk returned inconsistent information for $disk"
  [[ ${AD_J["$base.sectorsize"]:-} == "$ss" ]] || adv_die "inconsistent sector size for $disk"

  output=$(
    {
      echo '#MBR'; adv_dump "$file" 0 512 || exit 1
      echo '#P'; adv_dump "$file" "$ss" 512 || exit 1
      echo '#B'; adv_dump "$file" "$((size - ss))" 512 || exit 1
    } | ADV_GPT_MODE=headers ADV_SS=$ss ADV_TOTAL=$total gawk "$AD_GPT_PROGRAM" 2>&1
  ) || adv_die "$disk: $output"
  while IFS=$'\t' read -r key value; do g["$key"]=$value; done <<< "$output"

  local bytes=$((g[entries] * g[esize]))
  output=$(
    {
      echo '#PE'; adv_dump "$file" "$((g[pl] * ss))" "$bytes" || exit 1
      echo '#BE'; adv_dump "$file" "$((g[bl] * ss))" "$bytes" || exit 1
    } | ADV_GPT_MODE=entries ADV_COUNT=${g[entries]} ADV_ESIZE=${g[esize]} \
        ADV_FIRST=${g[first]} ADV_LAST=${g[last]} ADV_CRC=${g[crc]} gawk "$AD_GPT_PROGRAM" 2>&1
  ) || adv_die "$disk: $output"

  local typ puuid pstart psize
  while IFS=$'\t' read -r key num pstart psize typ puuid; do
    [[ -n $key ]] || continue
    raw["$num"]="$pstart $psize $typ $puuid"
  done <<< "$output"

  local id=${AD_J["$base.id"]:-}
  [[ ${id^^} == "${g[id]}" ]] || adv_die "inconsistent GPT identifier on $disk"
  [[ ${AD_DEV["$disk.pt"]:-} == gpt ]] || adv_die "blkid does not confirm a GPT partition table on $disk"
  [[ -n ${AD_DEV["$disk.ptid"]:-} && ${AD_DEV["$disk.ptid"]^^} == "${g[id]}" ]] \
    || adv_die "blkid reports an inconsistent GPT identifier on $disk"
  [[ ${AD_DEV["$disk.pttype"]} == gpt ]] || adv_die "lsblk does not confirm a GPT partition table on $disk"
  if [[ -n ${AD_DEV["$disk.ptuuid"]} ]]; then
    [[ ${AD_DEV["$disk.ptuuid"]^^} == "${g[id]}" ]] || adv_die "lsblk reports an inconsistent GPT identifier on $disk"
  fi

  local first=${AD_J["$base.firstlba"]:-} last=${AD_J["$base.lastlba"]:-}
  adv_uint "$first" "first usable sector of $disk"
  adv_uint "$last" "last usable sector of $disk"
  (( first >= g[first] && last == g[last] && first <= last )) \
    || adv_die "inconsistent usable sectors on $disk"

  local -A seen=()
  i=0
  if [[ -n ${AD_JT["$base.partitions"]:-} ]]; then
    [[ ${AD_JT["$base.partitions"]} == array ]] || adv_die "invalid partition list on $disk"
    while [[ -n ${AD_JT["$base.partitions[$i]"]:-} ]]; do
      local b="$base.partitions[$i]"
      node=${AD_J["$b.node"]:-}
      case $disk in
        *[0-9]) [[ $node == "${disk}p"* ]] || adv_die "unexpected partition name $node on $disk"; suffix=${node#"${disk}p"} ;;
        *) [[ $node == "$disk"* ]] || adv_die "unexpected partition name $node on $disk"; suffix=${node#"$disk"} ;;
      esac
      if ! adv_is_uint "$suffix" || (( suffix < 1 || suffix > g[entries] )); then
          adv_die "unexpected partition name $node on $disk"
      fi
      [[ -z ${seen["$suffix"]:-} ]] || adv_die "duplicate partition entry $node"
      seen["$suffix"]=1
      st=${AD_J["$b.start"]:-}; len=${AD_J["$b.size"]:-}
      typ=${AD_J["$b.type"]:-}; puuid=${AD_J["$b.uuid"]:-}
      adv_uint "$st" "start of $node"; adv_uint "$len" "size of $node"
      (( len > 0 && st >= g[first] && st + len - 1 <= last )) \
        || adv_die "$node is outside the usable area of $disk"
      [[ ${raw["$suffix"]:-} == "$st $len ${typ^^} ${puuid^^}" ]] \
        || adv_die "sfdisk and GPT disagree about $node"
      [[ ${AD_DEV["$node.owner"]:-} == "$disk" && ${AD_DEV["$node.type"]:-} == part ]] \
        || adv_die "$node is in the GPT but not reported by lsblk"
      adv_uint "${AD_DEV["$node.start"]}" "lsblk start of $node"
      adv_uint "${AD_DEV["$node.size"]}" "lsblk size of $node"
      (( AD_DEV["$node.start"] * 512 == st * ss && AD_DEV["$node.size"] == len * ss )) \
        || adv_die "lsblk and GPT disagree about the location of $node"
      [[ ${AD_DEV["$node.parttype"]^^} == "${typ^^}" && ${AD_DEV["$node.partuuid"]^^} == "${puuid^^}" ]] \
        || adv_die "lsblk and GPT disagree about the identifiers of $node"

      AD_PART["$node.start"]=$st
      AD_PART["$node.end"]=$((st + len))
      AD_PART["$node.number"]=$suffix
      AD_PART["$node.type"]=${typ^^}
      AD_DISK["$disk.parts"]+="$node "
      AD_TGT["$disk.entry.$suffix"]=1
      i=$((i + 1))
    done
  fi
  for key in "${!raw[@]}"; do
    [[ -n ${seen["$key"]:-} ]] || adv_die "sfdisk omitted GPT partition $key on $disk"
  done
  for dev in "${AD_DEVICES[@]}"; do
    if [[ ${AD_DEV["$dev.owner"]} == "$disk" && ${AD_DEV["$dev.type"]} == part ]]; then
      [[ -n ${AD_PART["$dev.start"]:-} ]] || adv_die "lsblk reports an unexpected partition $dev on $disk"
    fi
  done

  AD_DISK["$disk.blank"]=0
  AD_DISK["$disk.first"]=$first
  AD_DISK["$disk.last"]=$last
  AD_DISK["$disk.entries"]=${g[entries]}
  AD_DISK["$disk.gpt"]=${g[id]}

  adv_free_regions "$disk" initial
}

adv_check_blank() {
  local disk=$1 file size ss total dev nonzero
  file=$(adv_file "$disk")
  size=${AD_DEV["$disk.size"]}; ss=${AD_DISK["$disk.ss"]}; total=${AD_DISK["$disk.total"]}
  [[ ${AD_DEV["$disk.signature"]:-} == 0 && -z ${AD_DEV["$disk.pttype"]} ]] \
    || adv_die "$disk has existing contents but no readable GPT partition table"
  for dev in "${AD_DEVICES[@]}"; do
    [[ $dev == "$disk" || ${AD_DEV["$dev.owner"]} != "$disk" ]] \
      || adv_die "$disk has existing devices but no readable GPT partition table"
  done
  # blkid can miss a surviving backup GPT. Require the metadata areas to be zero.
  nonzero=$(
    { adv_dump "$file" 0 1048576 || exit 1
      adv_dump "$file" "$((size - 1048576))" 1048576 || exit 1
    } | awk '{ for (i=1;i<=NF;i++) { n++; if ($i != 0) bad=1 } }
       END { if (bad || n != 2097152) print "yes"; else print "no" }'
  ) || adv_die "cannot read $disk"
  [[ $nonzero == no ]] || adv_die "$disk is not completely empty and has no valid GPT partition table"

  local gpt_sectors=$((16384 / ss))
  AD_DISK["$disk.blank"]=1
  AD_DISK["$disk.first"]=$((1048576 / ss))
  AD_DISK["$disk.last"]=$((total - 1 - gpt_sectors - 1))
  AD_DISK["$disk.entries"]=128
  AD_DISK["$disk.gpt"]=''
}

# Compute unallocated sectors. Intervals are [start, end).
adv_free_regions() {
  local disk=$1 mode=$2 p m start end cursor limit previous_end=0
  local -a intervals=()
  for p in ${AD_DISK["$disk.parts"]:-}; do
    intervals+=("${AD_PART["$p.start"]} ${AD_PART["$p.end"]}")
  done
  if [[ $mode != initial ]]; then
    for m in "${AD_MOUNTS[@]}"; do
      [[ ${AD_PLAN["$m.disk"]:-} == "$disk" ]] || continue
      [[ -z ${AD_PLAN["$m.action"]:-} ]] || continue
      # A reused leftover is already counted as the existing partition it is.
      [[ -z ${AD_PLAN["$m.reuse"]:-} ]] || continue
      intervals+=("${AD_PLAN["$m.start"]} ${AD_PLAN["$m.end"]}")
    done
  fi
  cursor=${AD_DISK["$disk.first"]}
  limit=$((AD_DISK["$disk.last"] + 1))
  AD_FREE_START=() AD_FREE_END=()
  while read -r start end; do
    [[ -n $start ]] || continue
    (( start >= previous_end )) || adv_die "partitions overlap on $disk"
    if (( cursor < start )); then
      AD_FREE_START+=("$cursor"); AD_FREE_END+=("$start")
    fi
    (( end <= cursor )) || cursor=$end
    previous_end=$end
  done < <(
    if (( ${#intervals[@]} )); then printf '%s\n' "${intervals[@]}" | sort -n; fi
  )
  if (( cursor < limit )); then
    AD_FREE_START+=("$cursor"); AD_FREE_END+=("$limit")
  fi
}

adv_minimum() {
  case $1 in
    /) AD_MIN=20000000000 ;;
    *) AD_MIN=1073741824 ;;
  esac
}

adv_record() {
  local m=$1 disk=$2 start=$3 end=$4 ss=${AD_DISK["$2.ss"]} align=${AD_DISK["$2.align"]}
  local size=$(( (end - start) * ss ))
  (( start % align == 0 && end > start )) || adv_die "$m on $disk is not aligned to 1 MiB"
  adv_minimum "$m"
  (( size >= AD_MIN )) || adv_die "$m on $disk would be $size bytes; minimum is $AD_MIN bytes"
  AD_PLAN["$m.disk"]=$disk
  AD_PLAN["$m.start"]=$start
  AD_PLAN["$m.end"]=$end
  case $m in
    /boot)
      AD_PLAN["$m.type"]=C12A7328-F81F-11D2-BA4B-00A0C93EC93B
      AD_PLAN["$m.name"]='demiArch ESP'
      AD_PLAN["$m.fs"]=FAT32 ;;
    swap)
      AD_PLAN["$m.type"]=0657FD6D-A4AB-43C4-84E5-0933C84B4F4F
      AD_PLAN["$m.name"]='demiArch swap'
      AD_PLAN["$m.fs"]=swap ;;
    *)
      AD_PLAN["$m.type"]=0FC63DAF-8483-4772-8E79-3D69D8477DE4
      if [[ $m == / ]]; then AD_PLAN["$m.name"]='demiArch root'
      else AD_PLAN["$m.name"]='demiArch home'; fi
      AD_PLAN["$m.fs"]=Btrfs ;;
  esac
}

# True when a mount point is planned onto a reused leftover, which is never allocated
# from free space. Dry runs never reuse, and the executor is not loaded there.
ax_reuse_skip() {
  declare -F ax_is_reused >/dev/null || return 1
  ax_is_reused "$1"
}

adv_allocate() {
  local disk=$1 ss=${AD_DISK["$1.ss"]} align=${AD_DISK["$1.align"]}
  local m i start end bytes rest_count=0 found cursor region=-1 capacity best=-1
  local -a group=()
  local rest='' needed=0

  for m in "${AD_MOUNTS[@]}"; do
    [[ ${AD_REQ["$m.disk"]:-} == "$disk" && -n ${AD_REQ["$m.action"]:-} ]] || continue
    adv_record_existing "$m" "$disk"
  done

  # Explicit starting sectors are placed first.
  for m in "${AD_MOUNTS[@]}"; do
    [[ ${AD_REQ["$m.disk"]:-} == "$disk" ]] || continue
    [[ -z ${AD_REQ["$m.action"]:-} ]] || continue
    ax_reuse_skip "$m" && continue
    bytes=${AD_REQ["$m.bytes"]}
    if [[ $bytes == rest ]]; then rest_count=$((rest_count + 1)); fi
    start=${AD_REQ["$m.start"]}
    if [[ -z $start ]]; then
      if [[ $bytes == rest ]]; then rest=$m; else group+=("$m"); fi
      continue
    fi
    (( start % align == 0 )) || adv_die "start sector $start for $m on $disk is not aligned to 1 MiB"
    adv_free_regions "$disk" current
    found=0
    for ((i=0; i<${#AD_FREE_START[@]}; i++)); do
      if (( start >= AD_FREE_START[i] && start < AD_FREE_END[i] )); then
        if [[ $bytes == rest ]]; then
          adv_align_down "${AD_FREE_END[i]}" "$align"; end=$AD_N
        else
          end=$((start + bytes / ss))
        fi
        (( end <= AD_FREE_END[i] )) \
          || adv_die "$m on $disk does not fit in one unallocated region at sector $start"
        adv_record "$m" "$disk" "$start" "$end"
        found=1
        break
      fi
    done
    (( found )) || adv_die "$m on $disk overlaps a partition or is outside the usable area at sector $start"
  done
  (( rest_count <= 1 )) || adv_die "only one partition on $disk can use rest"

  [[ -z $rest ]] || group+=("$rest")
  # Reused leftovers are existing partitions; when every grouped mount reuses one,
  # nothing is placed in free space.
  local fresh=0
  for m in "${group[@]}"; do
    ax_reuse_skip "$m" || fresh=1
  done
  if (( ${#group[@]} && fresh )); then
    for m in "${group[@]}"; do
      ax_reuse_skip "$m" && continue
      bytes=${AD_REQ["$m.bytes"]}
      if [[ $bytes == rest ]]; then
        adv_minimum "$m"
        adv_align_up "$AD_MIN" 1048576
        needed=$((needed + AD_N / ss))
      else
        needed=$((needed + bytes / ss))
      fi
    done
    adv_free_regions "$disk" current
    for ((i=0; i<${#AD_FREE_START[@]}; i++)); do
      adv_align_up "${AD_FREE_START[i]}" "$align"; start=$AD_N
      adv_align_down "${AD_FREE_END[i]}" "$align"; end=$AD_N
      capacity=$((end - start))
      if (( capacity >= needed && capacity > best )); then
        best=$capacity; region=$i
      fi
    done
    (( region >= 0 )) || adv_die "not enough unallocated space in one free region on $disk for ${group[*]} (need at least $((needed * ss)) bytes)"
    adv_align_up "${AD_FREE_START[region]}" "$align"; cursor=$AD_N
    for m in "${group[@]}"; do
      ax_reuse_skip "$m" && continue
      bytes=${AD_REQ["$m.bytes"]}
      if [[ $bytes == rest ]]; then
        adv_align_down "${AD_FREE_END[region]}" "$align"; end=$AD_N
      else
        end=$((cursor + bytes / ss))
      fi
      adv_record "$m" "$disk" "$cursor" "$end"
      cursor=$end
    done
  fi

  local number=1 entries=${AD_DISK["$disk.entries"]} part
  for m in "${AD_MOUNTS[@]}"; do
    [[ ${AD_PLAN["$m.disk"]:-} == "$disk" ]] || continue
    [[ -z ${AD_PLAN["$m.action"]:-} ]] || continue
    # Reused leftovers keep their own partition number and device.
    ax_reuse_skip "$m" && continue
    while (( number <= entries )) && [[ -n ${AD_TGT["$disk.entry.$number"]:-} ]]; do
      number=$((number + 1))
    done
    (( number <= entries )) || adv_die "$disk has no free GPT partition entry"
    AD_TGT["$disk.entry.$number"]=1
    part=$(adv_partname "$disk" "$number")
    [[ -z ${AD_DEV["$part.owner"]:-} ]] || adv_die "$part already exists"
    AD_PLAN["$m.number"]=$number
    AD_PLAN["$m.part"]=$part

    # Never overwrite signatures left behind in unallocated space.
    start=${AD_PLAN["$m.start"]}; end=${AD_PLAN["$m.end"]}
    if ! adv_blkid "$disk" --offset "$((start * ss))" --size "$(((end - start) * ss))"; then
      adv_die "cannot check the planned space for $part: $AD_B_ERROR"
    fi
    if (( AD_B_FOUND )); then
      adv_die "unallocated space planned for $part contains an existing signature (${AD_B[TYPE]:-${AD_B[PTTYPE]:-unknown}}); choose another location"
    fi
  done

  # Final overlap check against every existing and planned partition.
  adv_free_regions "$disk" current
}

adv_describe() {
  local dev=$1 fs=${AD_DEV["$1.fs"]} label=${AD_DEV["$1.fslabel"]} out
  out=${fs:-no filesystem detected}
  [[ -z $label ]] || out+=", label $(adv_clean "$label")"
  if [[ -n ${AD_DEV["$dev.partlabel"]} ]]; then
    out+=", partition name $(adv_clean "${AD_DEV["$dev.partlabel"]}")"
  fi
  printf '%s' "$out"
}


# Description used in previews of existing partitions, always naming the label.
adv_describe_existing() {
  local dev=$1 fs=${AD_DEV["$1.fs"]} label=${AD_DEV["$1.fslabel"]} out
  out=${fs:-no filesystem detected}
  if [[ -n $label ]]; then out+=", label $(adv_clean "$label")"
  else out+=", no label"; fi
  if [[ -n ${AD_DEV["$dev.partlabel"]} ]]; then
    out+=", partition name $(adv_clean "${AD_DEV["$dev.partlabel"]}")"
  fi
  printf '%s' "$out"
}

adv_warnings() {
  local dev fs pt
  local -a warnings=()
  local windows=0 bitlocker=0

  for dev in "${AD_DEVICES[@]}"; do
    fs=${AD_DEV["$dev.fs"],,}
    pt=${AD_DEV["$dev.parttype"]^^}
    case $fs in
      ntfs|ntfs3)
        windows=1
        warnings+=("$dev contains NTFS (possibly Windows) and will remain untouched.") ;;
      bitlocker)
        windows=1; bitlocker=1
        warnings+=("$dev contains BitLocker and will remain untouched.") ;;
      ext2|ext3|ext4|btrfs|xfs|f2fs|zfs_member)
        warnings+=("$dev contains $fs (possibly another Linux system) and will remain untouched.") ;;
      crypto_luks|lvm2_member|linux_raid_member)
        warnings+=("$dev contains $fs and will remain untouched.") ;;
    esac
    case $pt in
      E3C9E316-0B5C-4DB8-817D-F92DF00215AE|DE94BBA4-06D1-4D40-A16A-BFD50179D6AC)
        windows=1
        warnings+=("$dev is a Microsoft reserved or Windows recovery partition and will remain untouched.") ;;
      C12A7328-F81F-11D2-BA4B-00A0C93EC93B)
        if [[ $fs == vfat ]] && command -v mdir >/dev/null 2>&1; then
          if MTOOLS_SKIP_CHECK=1 mdir -i "$(adv_file "$dev")" ::/EFI/Microsoft >/dev/null 2>&1; then
            windows=1
            warnings+=("$dev contains Windows boot files and will remain untouched.")
          fi
        fi ;;
    esac
    if [[ -n ${AD_DEV["$dev.probeerror"]} ]]; then
      warnings+=("Could not inspect $dev: $(adv_clean "${AD_DEV["$dev.probeerror"]}").")
    fi
  done
  local wi wm
  for ((wi=0; wi<${#warnings[@]}; wi++)); do
    wm=${warnings[$wi]%% *}
    adv_existing_action "$wm"
    case $AD_ACTION in
      format)
        warnings[wi]=${warnings[$wi]//will remain untouched/will be formatted ($AD_ACTION_MOUNT)} ;;
      keep)
        warnings[wi]=${warnings[$wi]//will remain untouched/will be kept and reused ($AD_ACTION_MOUNT)} ;;
      share)
        warnings[wi]=${warnings[$wi]//will remain untouched/will be shared without formatting ($AD_ACTION_MOUNT)} ;;
    esac
  done
  (( ! bitlocker )) || warnings+=("Changing boot settings can trigger BitLocker recovery. Save your BitLocker recovery key first.")
  (( ! windows )) || warnings+=("Turn off Windows Fast Startup or hibernation yourself before installing.")

  echo "Warnings:"
  if (( ${#warnings[@]} )); then
    for dev in "${warnings[@]}"; do echo "  - $dev"; done
  else
    echo "  none"
  fi
}

# Refuse shared ESP installation until the executor can preserve existing boot files.
adv_refuse_shared_exec() {
  if [[ ${AD_REQ["/boot.action"]:-} == share || ${AD_PLAN["/boot.action"]:-} == share ]]; then
    adv_die "installing to a shared ESP is not supported yet; use --dry-run to check this plan, or omit share to create a new EFI system partition"
  fi
}

# Layouts that this version can preview but cannot install yet.
adv_unsupported() {
  local disk
  if [[ ${AD_REQ["/boot.action"]:-} == share ]]; then
    echo "installing to a shared ESP is not supported yet; use --dry-run to check this plan, or omit share to create a new EFI system partition"
  fi
  for disk in "${AD_TARGETS[@]}"; do
    if [[ ${AD_DISK["$disk.blank"]:-0} == 1 ]]; then
      printf '%s has no partition table; Advanced mode cannot install onto a blank disk yet and only adds partitions to an existing GPT\n' "$disk"
    fi
  done
  return 0
}

adv_review() {
  local disk dev m i ss start end size script model serial fs pt
  local -a warnings=()
  local windows=0 bitlocker=0

  if [[ -n ${dry:-} ]]; then
    echo "Advanced disk plan (dry run)"
  else
    echo "Advanced disk plan"
  fi
  echo
  for disk in "${AD_DISKS[@]}"; do
    model=$(adv_clean "${AD_DEV["$disk.model"]}")
    serial=$(adv_clean "${AD_DEV["$disk.serial"]}")
    printf 'Disk %s — %s, serial %s, %s bytes\n' "$disk" "${model:-unknown model}" "${serial:-unknown}" "${AD_DEV["$disk.size"]}"
    ss=${AD_DEV["$disk.log-sec"]}
    if ! adv_is_uint "$ss" || (( ss == 0 )); then ss=512; fi

    echo "  Create:"
    if [[ ${AD_DISK["$disk.blank"]:-0} == 1 ]]; then
      echo "    new GPT partition table on $disk"
    fi
    for m in "${AD_MOUNTS[@]}"; do
      [[ ${AD_PLAN["$m.disk"]:-} == "$disk" ]] || continue
      [[ -z ${AD_PLAN["$m.action"]:-} ]] || continue
      start=${AD_PLAN["$m.start"]}; end=${AD_PLAN["$m.end"]}
      printf '    %s: partition %s, sectors %s-%s (%s-byte sectors), %s bytes, GPT type %s\n' \
        "${AD_PLAN["$m.part"]}" "${AD_PLAN["$m.number"]}" "$start" "$((end - 1))" "$ss" \
        "$(((end - start) * ss))" "${AD_PLAN["$m.type"]}"
    done

    echo "  Format:"
    for m in "${AD_MOUNTS[@]}"; do
      [[ ${AD_PLAN["$m.disk"]:-} == "$disk" ]] || continue
      case ${AD_PLAN["$m.action"]:-} in
        keep|share) ;;
        format)
          printf '    %s -> %s\n' "$(adv_erase_summary "${AD_PLAN["$m.part"]}")" "${AD_PLAN["$m.fs"]}" ;;
        *)
          printf '    %s: current contents: unallocated space -> %s\n' "${AD_PLAN["$m.part"]}" "${AD_PLAN["$m.fs"]}" ;;
      esac
    done

    if adv_has_partitions "$disk"; then
      echo "  Existing partitions:"
      for dev in "${AD_DEVICES[@]}"; do
        [[ ${AD_DEV["$dev.owner"]} == "$disk" && ${AD_DEV["$dev.type"]} == part ]] || continue
        adv_existing_action "$dev"
        case $AD_ACTION in
          format)
            printf '    %s: format (erases) -> %s (%s), %s bytes, %s\n' "$dev" "$AD_ACTION_MOUNT" \
              "${AD_PLAN["$AD_ACTION_MOUNT.fs"]}" "${AD_DEV["$dev.size"]}" "$(adv_describe_existing "$dev")" ;;
          keep)
            printf '    %s: keep (not formatted) -> %s (UUID=%s), %s bytes, %s\n' "$dev" "$AD_ACTION_MOUNT" \
              "${AD_PLAN["$AD_ACTION_MOUNT.fsuuid"]}" "${AD_DEV["$dev.size"]}" "$(adv_describe_existing "$dev")" ;;
          share)
            printf '    %s: shared ESP (not formatted) -> /boot, %s bytes, %s\n' "$dev" \
              "${AD_DEV["$dev.size"]}" "$(adv_describe_existing "$dev")" ;;
          *)
            printf '    %s: not touched, %s bytes, %s\n' "$dev" "${AD_DEV["$dev.size"]}" "$(adv_describe_existing "$dev")" ;;
        esac
      done
    fi

    echo "  Mount:"
    if [[ ${AD_PLAN["/.disk"]} == "$disk" ]]; then
      echo "    ${AD_PLAN["/.part"]} -> / (@, noatime,compress=zstd)"
      if [[ -z ${AD_PLAN["/home.part"]:-} ]]; then
        echo "    ${AD_PLAN["/.part"]} -> /home (@home, noatime,compress=zstd)"
      fi
      echo "    ${AD_PLAN["/.part"]} -> /var/log (@log, noatime,compress=zstd)"
      echo "    ${AD_PLAN["/.part"]} -> /var/cache/pacman/pkg (@pkg, noatime,compress=zstd)"
      echo "    ${AD_PLAN["/.part"]} -> /.snapshots (@snapshots, noatime,compress=zstd)"
      echo "    ${AD_PLAN["/boot.part"]} -> /boot (FAT32, defaults)"
    fi
    if [[ ${AD_PLAN["/home.disk"]:-} == "$disk" ]]; then
      if [[ ${AD_PLAN["/home.action"]:-} == keep ]]; then
        echo "    ${AD_PLAN["/home.part"]} -> /home (${AD_PLAN["/home.fs"]}, keep existing data)"
      else
        echo "    ${AD_PLAN["/home.part"]} -> /home (Btrfs, defaults)"
      fi
    fi
    if [[ ${AD_PLAN["swap.disk"]:-} == "$disk" ]]; then
      echo "    swap: ${AD_PLAN["swap.part"]} (in addition to zram)"
    fi

    echo "  Untouched:"
    if [[ -z ${AD_DISK["$disk.target"]:-} ]]; then
      echo "    entire disk: $(adv_describe "$disk")"
    fi
    for dev in "${AD_DEVICES[@]}"; do
      [[ ${AD_DEV["$dev.owner"]} == "$disk" && $dev != "$disk" ]] || continue
      adv_existing_action "$dev"
      [[ -z $AD_ACTION ]] || continue
      if [[ ${AD_DEV["$dev.type"]} == part ]]; then
        printf '    %s: %s bytes, partition type %s, %s\n' "$dev" \
          "${AD_DEV["$dev.size"]}" "${AD_DEV["$dev.parttype"]:-unknown}" "$(adv_describe "$dev")"
      else
        printf '    %s: %s, %s\n' "$dev" "${AD_DEV["$dev.type"]}" "$(adv_describe "$dev")"
      fi
    done
    if [[ -n ${AD_DISK["$disk.target"]:-} ]]; then
      adv_free_regions "$disk" current
      for ((i=0; i<${#AD_FREE_START[@]}; i++)); do
        printf '    free space: sectors %s-%s\n' "${AD_FREE_START[i]}" "$((AD_FREE_END[i] - 1))"
      done
    fi
    if [[ -n ${AD_DISK["$disk.busy"]:-} ]]; then
      printf '    in use: %s\n' "$(adv_clean "${AD_DISK["$disk.busy"]}")"
    fi
    echo
  done

  if [[ ${AD_PLAN["/boot.action"]:-} == share ]]; then
    echo "shared ESP: ${AD_PLAN["/boot.part"]}"
    echo "  passed: GPT partition type is EFI system partition"
    echo "  passed: filesystem is FAT32"
    echo "  passed: at least 512 MiB free (${AD_PLAN["/boot.shared_free"]} bytes free)"
    echo "  passed: EFI/demiarch does not exist (checked without regard to letter case)"
    echo
  fi
  echo "Firmware boot entry:"
  printf '  Add Arch Linux Limine Boot Loader for %s, partition %s, as the firmware default.\n' \
    "${AD_PLAN["/boot.disk"]}" "${AD_PLAN["/boot.number"]}"
  echo "  Existing firmware boot entries are kept."
  echo
  adv_warnings
  echo
  echo "Disk commands, in order:"
  for disk in "${AD_TARGETS[@]}"; do
    script=''
    local options='--append '
    if [[ ${AD_DISK["$disk.blank"]} == 1 ]]; then
      script='label: gpt\n'
      options=''
    fi
    local added=0
    for m in "${AD_MOUNTS[@]}"; do
      [[ ${AD_PLAN["$m.disk"]:-} == "$disk" ]] || continue
      [[ -z ${AD_PLAN["$m.action"]:-} ]] || continue
      added=1
      size=$((AD_PLAN["$m.end"] - AD_PLAN["$m.start"]))
      script+="${AD_PLAN["$m.number"]} : start=${AD_PLAN["$m.start"]}, size=$size, type=${AD_PLAN["$m.type"]}, name=\"${AD_PLAN["$m.name"]}\"\\n"
    done
    (( added )) || [[ ${AD_DISK["$disk.blank"]} == 1 ]] || continue
    printf "  printf '%s' | sfdisk %s--wipe never --wipe-partitions never %s\n" "$script" "$options" "$disk"
  done
  local root=${AD_PLAN["/.part"]} boot=${AD_PLAN["/boot.part"]}
  echo "  udevadm settle"
  if [[ ${AD_PLAN["/boot.action"]:-} != share ]]; then echo "  mkfs.fat -F 32 $boot"; fi
  echo "  mkfs.btrfs -L demiarch $root"
  if [[ -n ${AD_PLAN["/home.part"]:-} && ${AD_PLAN["/home.action"]:-} != keep ]]; then
    echo "  mkfs.btrfs -L demiarch-home ${AD_PLAN["/home.part"]}"
  fi
  if [[ -n ${AD_PLAN["swap.part"]:-} && ${AD_PLAN["swap.action"]:-} != keep ]]; then
    echo "  mkswap -L demiarch-swap ${AD_PLAN["swap.part"]}"
  fi
  echo "  udevadm settle"
  echo "  mount $root /mnt"
  for m in @ @home @log @pkg @snapshots; do
    if [[ $m == @home && -n ${AD_PLAN["/home.part"]:-} ]]; then continue; fi
    echo "  btrfs subvolume create /mnt/$m"
  done
  echo "  umount /mnt"
  echo "  mount -o noatime,compress=zstd,subvol=@ $root /mnt"
  if [[ -n ${AD_PLAN["/home.part"]:-} ]]; then
    if [[ ${AD_PLAN["/home.action"]:-} == keep ]]; then
      echo "  mount --mkdir -t ${AD_PLAN["/home.fs"]} -o noatime ${AD_PLAN["/home.part"]} /mnt/home"
    else
      echo "  mount --mkdir -t btrfs -o defaults ${AD_PLAN["/home.part"]} /mnt/home"
    fi
  else
    echo "  mount --mkdir -o noatime,compress=zstd,subvol=@home $root /mnt/home"
  fi
  echo "  mount --mkdir -o noatime,compress=zstd,subvol=@log $root /mnt/var/log"
  echo "  mount --mkdir -o noatime,compress=zstd,subvol=@pkg $root /mnt/var/cache/pacman/pkg"
  echo "  mount --mkdir -o noatime,compress=zstd,subvol=@snapshots $root /mnt/.snapshots"
  echo "  mount --mkdir $boot /mnt/boot"
  if [[ -n ${AD_PLAN["swap.part"]:-} ]]; then
    echo "  add UUID entry for ${AD_PLAN["swap.part"]} to /mnt/etc/fstab as swap (enabled at next boot)"
  fi
  printf "  efibootmgr --create --disk %s --part %s --label 'Arch Linux Limine Boot Loader' --loader '%s' --unicode\n" \
    "${AD_PLAN["/boot.disk"]}" "${AD_PLAN["/boot.number"]}" '\EFI\arch-limine\BOOTX64.EFI'
  echo
  local unsupported
  unsupported=$(adv_unsupported)
  if [[ -n $unsupported ]]; then
    echo "This plan cannot be installed by the current version:"
    printf '%s\n' "$unsupported" | sed 's/^/  - /'
    echo
  fi
  if [[ -n ${dry:-} ]]; then
    echo "Dry run: nothing was changed."
  else
    echo "Nothing has been written yet. The next steps ask for your typed confirmation."
  fi
}

advanced_disk_main() (
  set -euo pipefail
  local dry='' plan='' m dev i tool bits plain=''
  for ((i=1; i<=$#; i++)); do
    case ${!i} in
      -n|--dry-run) dry=1 ;;
    esac
  done

  if [[ -n ${DEMIARCH_DRY_RUN:-} && ${DEMIARCH_DRY_RUN} != 0 ]]; then dry=1; fi

  while (( $# )); do
    case $1 in
      --advanced|-n|--dry-run) ;;
      -y|--yes) AD_YES_SEEN=1 ;;
      -p|--plain|--no-tui) plain=1 ;;
      --plan)
        (( $# >= 2 )) && [[ -n $2 ]] || adv_die "--plan needs a file"
        [[ -z $plan ]] || adv_die "--plan was given more than once"
        plan=$2; shift ;;
      --plan=*)
        [[ -n ${1#--plan=} ]] || adv_die "--plan needs a file"
        [[ -z $plan ]] || adv_die "--plan was given more than once"
        plan=${1#--plan=} ;;
      *) adv_die "unsupported option for Advanced mode: $1" ;;
    esac
    shift
  done

  AD_ROOT=${DEMIARCH_SYSROOT:-}
  [[ $AD_ROOT != / ]] || AD_ROOT=''
  export LC_ALL=C
  set -f
  declare -gA AD_LIVE=()
  AD_DISKS=() AD_DEVICES=() AD_TARGETS=()
  AD_MNT_BUSY=''

  for tool in lsblk blkid sfdisk gawk od readlink; do
    command -v "$tool" >/dev/null 2>&1 || adv_die "$tool is required for Advanced mode"
  done

  local efi=$AD_ROOT/sys/firmware/efi
  [[ -d $efi ]] || adv_die "Advanced mode requires 64-bit UEFI; this computer started in BIOS mode"
  bits=''
  if [[ -r $efi/fw_platform_size ]]; then
    IFS= read -r bits < "$efi/fw_platform_size" || true
  fi
  [[ $bits == 64 ]] || adv_die "Advanced mode requires 64-bit UEFI"

  if [[ -n $plan ]]; then
    adv_read_plan "$plan"
  else
    local ui="${BASH_SOURCE[0]%/*}/advanced-disks-ui.sh"
    [[ -r $ui ]] || adv_die "$ui is missing. Run core/install.sh from a full copy of the demiArch repo"
    # shellcheck source=core/lib/advanced-disks-ui.sh
    source "$ui"
    AD_MOUNTS=()
  fi
  adv_run lsblk -J -b -o NAME,PATH,KNAME,TYPE,SIZE,LOG-SEC,MAJ:MIN,MODEL,SERIAL,TRAN,RO,RM,PTTYPE,PTUUID,PARTTYPE,PARTUUID,PARTN,PARTLABEL,START,FSTYPE,UUID,LABEL,MOUNTPOINTS
  (( AD_RC == 0 )) || adv_die "cannot list block devices: $AD_OUT"
  adv_load_json "$AD_OUT" "lsblk output"
  [[ ${AD_JT[.blockdevices]:-} == array ]] || adv_die "lsblk returned no block device list"
  i=0
  while [[ -n ${AD_JT[".blockdevices[$i]"]:-} ]]; do
    adv_walk_lsblk ".blockdevices[$i]" '' ''
    i=$((i + 1))
  done

  for m in "${AD_MOUNTS[@]}"; do
    [[ -n ${AD_REQ["$m.disk"]:-} ]] || continue
    adv_request_device "$m"
    dev=$AD_RESOLVED
    if [[ -n ${AD_REQ["$m.action"]:-} || ${AD_REQ["$m.auto"]:-} == 1 ]]; then
      : # Resolved to the parent disk of the selected partition.
    elif [[ ${AD_DEV["$dev.type"]} != disk ]]; then
      case ${AD_DEV["$dev.parttype"]^^} in
        C12A7328-F81F-11D2-BA4B-00A0C93EC93B) adv_die "refusing to format EFI system partition $dev" ;;
        E3C9E316-0B5C-4DB8-817D-F92DF00215AE) adv_die "refusing to format Microsoft reserved partition $dev" ;;
        DE94BBA4-06D1-4D40-A16A-BFD50179D6AC) adv_die "refusing to format Windows recovery partition $dev" ;;
      esac
      case ${AD_DEV["$dev.fstype"]} in
        BitLocker|crypto_LUKS|LVM2_member|linux_raid_member)
          adv_die "refusing to format $dev, which contains ${AD_DEV["$dev.fstype"]}" ;;
      esac
      adv_die "$dev is not a whole disk; use the whole disk for a new partition, or write <mount point> $dev format or keep to use this partition"
    fi
    AD_REQ["$m.disk"]=$dev
    if [[ -z ${AD_DISK["$dev.target"]:-} ]]; then
      AD_DISK["$dev.target"]=1
      AD_TARGETS+=("$dev")
    fi
  done
  if [[ -n $plan ]]; then
    [[ ${AD_REQ["/boot.disk"]} == "${AD_REQ["/.disk"]}" ]] \
      || adv_die "the new EFI system partition must be on the same disk as root (/)"
  fi

  adv_scan_usage
  [[ -z $AD_MNT_BUSY ]] || adv_die "$AD_MNT_BUSY is already mounted; unmount it before planning an installation"
  AD_GPT_PROGRAM=$(adv_gpt_program)
  for dev in "${AD_TARGETS[@]}"; do
    [[ -z ${AD_LIVE["$dev"]:-} ]] || adv_die "$dev is the live installer media"
  done
  adv_scan_signatures
  if [[ -z $dry ]]; then
    local exec_lib="${BASH_SOURCE[0]%/*}/advanced-disks-exec.sh"
    [[ -r $exec_lib ]] || adv_die "$exec_lib is missing. Run core/install.sh from a full copy of the demiArch repo"
    # shellcheck source=core/lib/advanced-disks-exec.sh
    source "$exec_lib"
  fi
  if [[ -z $plan ]]; then
    local ui_rc=0
    adv_ui_main "$plain" "$dry"
    ui_rc=$?
    if [[ -n $dry || $ui_rc -ne 0 ]]; then return "$ui_rc"; fi
    plan=$AUI_PLAN_FILE
    adv_read_plan "$plan"
    for m in "${AD_MOUNTS[@]}"; do
      [[ -n ${AD_REQ["$m.disk"]:-} ]] || continue
      adv_request_device "$m"
      AD_REQ["$m.disk"]=$AD_RESOLVED
      if [[ -z ${AD_DISK["$AD_RESOLVED.target"]:-} ]]; then
        AD_DISK["$AD_RESOLVED.target"]=1
        AD_TARGETS+=("$AD_RESOLVED")
      fi
    done
  fi
  for dev in "${AD_TARGETS[@]}"; do
    if [[ -z $dry ]] && ax_is_loop "$dev"; then
      ax_check_target_exec "$dev"
    else
      adv_check_target "$dev"
    fi
    adv_read_table "$dev"
    if [[ -z $dry && ${AD_DISK["$dev.blank"]:-0} == 1 ]]; then
      adv_die "$dev has no partition table; Advanced mode cannot install onto a blank disk yet and only adds partitions to an existing GPT"
    fi
  done
  if [[ -z $dry && ${AD_REQ["/boot.action"]:-} != share ]]; then
    ax_handle_leftovers
  fi
  if [[ -z $dry && ${AD_REQ["/boot.action"]:-} != share ]]; then
    # Plan reused leftovers as existing partitions before allocating anything.
    ax_bind_reuse
  fi
  for dev in "${AD_TARGETS[@]}"; do
    adv_allocate "$dev"
  done
  if [[ -z $dry ]]; then
    local unsupported
    unsupported=$(adv_unsupported)
    [[ -z $unsupported ]] || adv_die "$unsupported"
  fi
  adv_review
  [[ -n $dry ]] && return 0
  adv_refuse_shared_exec
  adv_execute "$(cd "${BASH_SOURCE[0]%/*}/../.." && pwd)"
)
