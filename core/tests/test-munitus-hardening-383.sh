#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Regression tests for Munitus hardening issue #383:
#   1. Wi-Fi passphrases never passed on argv (iwctl 0600 profile + nmcli 0600 passwd-file)
#   2. DEMIARCH_PASSWORD unset immediately after chpasswd
#   3. demiarch-live clock fallback: prefers NTP, tries verified HTTPS first, checks plausibility
#   4. Timezone validation rejects .., leading /, traversal, bad chars
#   5. Non-wizard --dry-run skips ipapi.co lookup
#   6. Safe 0700 UID-owned fallback when XDG_RUNTIME_DIR is unset (11 hypr scripts)
#   7. GitHub Actions + archlinux container digest pinned in build-iso.yml
#   8. Grok Bot updater avoids TOFU when pinned/feed SHA-256 exists + extract-asar.py hardening
#   9. /etc/demiarch/local.conf parsed as plain text, never sourced
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail
unset DEMIARCH_LIB32_DRIVERS DEMIARCH_LOCAL_CONF DEMIARCH_DRY_RUN DEMIARCH_GROK_BOT_SHA256

tests_dir=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
core_dir=$(cd "$tests_dir/.." && pwd)
repo_dir=$(cd "$core_dir/.." && pwd)
hypr_dir=$core_dir/desktops/shared/hypr
live_bin=$repo_dir/iso/overlay/airootfs/usr/local/bin/demiarch-live

work=$(mktemp -d)
runtime_fallback="/tmp/demiarch-runtime-$(id -u)"
had_runtime_fallback=0
if [[ -e $runtime_fallback || -L $runtime_fallback ]]; then
  had_runtime_fallback=1
fi
cleanup() {
  rm -rf "$work"
  if (( ! had_runtime_fallback )); then
    rm -rf "$runtime_fallback"
  fi
}
trap cleanup EXIT

passed=0
failed=0
check() {
  local name=$1; shift
  if "$@"; then
    echo "ok   $name"
    passed=$(( passed + 1 ))
  else
    echo "FAIL $name"
    failed=$(( failed + 1 ))
  fi
}

# ── 1. Wi-Fi passphrases off argv ─────────────────────────────────────────────────────────────
t_iwctl_profile_no_argv() {
  local iwd_dir=$work/iwd-test calls=$work/iwctl-test.calls hex_file
  rm -rf "$iwd_dir" "$calls"
  (
    # shellcheck source=core/lib/wizard.sh
    source "$core_dir/lib/wizard.sh"
    export DEMIARCH_IWD_STATE_DIR=$iwd_dir
    iwctl() { printf '%s\n' "$*" >> "$calls"; return 0; }
    wiz_iwctl_connect wlan0 "Cafe+Net!" ' lead\pass' 1
  ) || return 1
  hex_file=$iwd_dir/=$(printf '%s' 'Cafe+Net!' | LC_ALL=C od -An -v -tx1 | tr -d ' \n').psk
  ! grep -qF -- '--passphrase' "$calls" \
    && ! grep -qF -- 'lead' "$calls" \
    && grep -qxF 'station wlan0 connect-hidden Cafe+Net!' "$calls" \
    && [[ -f $hex_file ]] \
    && [[ $(stat -c '%a' "$hex_file") == 600 ]] \
    && grep -qxF 'Passphrase=\slead\\pass' "$hex_file" \
    && grep -qxF 'Hidden=true' "$hex_file"
}

t_no_iwctl_passphrase_in_repo() {
  ! grep -rnE 'iwctl[^\n]*--passphrase' \
    "$core_dir/install.sh" "$core_dir/lib/wizard.sh" "$live_bin"
}

# ── 2. DEMIARCH_PASSWORD unset after chpasswd ─────────────────────────────────────────────────
t_password_unset_after_chpasswd() {
  python3 - "$core_dir/install.sh" <<'PY'
import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text()
m = re.search(r"arch-chroot /mnt chpasswd[^\n]*\n([^\n]+)", text)
assert m, "chpasswd call not found"
assert "unset DEMIARCH_PASSWORD" in m.group(1), f"expected unset DEMIARCH_PASSWORD, got {m.group(1)!r}"
PY
}

# ── 3. demiarch-live clock fallback ───────────────────────────────────────────────────────────
t_clock_prefers_verified_https_and_bounds_skew() {
  local recent_date old_date curl_calls=$work/clock-curl.calls date_calls=$work/clock-date.calls
  recent_date=$(LC_ALL=C date -u '+%a, %d %b %Y %H:%M:%S GMT')
  old_date='Mon, 01 Jan 2020 00:00:00 GMT'

  # 3a: Verified HTTPS succeeds without -k
  rm -f "$curl_calls" "$date_calls"
  (
    export DEMIARCH_LIVE_LOG=$work/clock1.log
    # shellcheck source=iso/overlay/airootfs/usr/local/bin/demiarch-live
    source "$live_bin"
    sleep() { :; }
    timedatectl() { [[ $* == *show* ]] && echo no; return 0; }
    curl() {
      printf '%s\n' "$*" >> "$curl_calls"
      printf 'HTTP/2 200\r\nDate: %s\r\n\r\n' "$recent_date"
    }
    date() { if [[ $1 == -u && ${2:-} == -s ]]; then echo "$*" > "$date_calls"; else command date "$@"; fi; }
    live_clock_sync
  ) || return 1
  [[ $(wc -l < "$curl_calls") == 1 ]] \
    && ! grep -qE '(^| )-k( |$)' "$curl_calls" \
    && grep -qxF -- "-u -s $recent_date" "$date_calls" || return 1

  # 3b: Excessive skew is refused even when HTTP Date returns
  rm -f "$curl_calls" "$date_calls"
  if (
    export DEMIARCH_LIVE_LOG=$work/clock2.log
    # shellcheck source=iso/overlay/airootfs/usr/local/bin/demiarch-live
    source "$live_bin"
    sleep() { :; }
    timedatectl() { [[ $* == *show* ]] && echo no; return 0; }
    curl() { printf 'HTTP/2 200\r\nDate: %s\r\n\r\n' "$old_date"; }
    date() { if [[ $1 == -u && ${2:-} == -s ]]; then echo "$*" > "$date_calls"; else command date "$@"; fi; }
    live_clock_sync
  ); then
    return 1
  fi
  [[ ! -e $date_calls ]]
}

# ── 4. Timezone validation ────────────────────────────────────────────────────────────────────
t_timezone_validation() {
  (
    # shellcheck source=core/lib/wizard.sh
    source "$core_dir/lib/wizard.sh"
    timedatectl() { return 1; }
    wiz_valid_timezone "UTC" || exit 1
    wiz_valid_timezone "America/Los_Angeles" || exit 1
    wiz_valid_timezone "Etc/GMT+8" || exit 1
    ! wiz_valid_timezone "" || exit 1
    ! wiz_valid_timezone ".." || exit 1
    ! wiz_valid_timezone "." || exit 1
    ! wiz_valid_timezone "/etc/passwd" || exit 1
    ! wiz_valid_timezone "../../etc/passwd" || exit 1
    ! wiz_valid_timezone "America/../../etc/passwd" || exit 1
    ! wiz_valid_timezone "America//Los_Angeles" || exit 1
    ! wiz_valid_timezone "America/Los_Angeles/" || exit 1
    ! wiz_valid_timezone "America/Los_Angeles;id" || exit 1
  )
}

# ── 5. Non-wizard dry run skips ipapi.co ──────────────────────────────────────────────────────
t_non_wizard_dry_run_skips_ipapi() {
  python3 - "$core_dir/install.sh" <<'PY'
import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text()
m = re.search(r"if \[\[ -z \$\{DEMIARCH_TIMEZONE:-\} \]\]; then(.*?)\nfi", text, re.S)
assert m, "DEMIARCH_TIMEZONE block not found"
block = m.group(1)
assert "if [[ -n $DRY_RUN ]]; then" in block, "dry-run guard missing around ipapi.co"
assert "wiz_valid_timezone" in block, "wiz_valid_timezone check missing on timezone_guess"
assert 'wiz_valid_timezone "$DEMIARCH_TIMEZONE"' in text, "chroot timezone guard missing"
PY
}

# ── 6. Safe fallback when XDG_RUNTIME_DIR is unset ────────────────────────────────────────────
t_runtime_dir_python_safe_and_rejects_unsafe() {
  python3 - "$hypr_dir" "$runtime_fallback" "$work" <<'PY'
import importlib.util, os, shutil, stat, sys
from pathlib import Path

hypr = Path(sys.argv[1])
fb = Path(sys.argv[2])
work = Path(sys.argv[3])

def load_mod(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

mods = [
    ("app_launcher", hypr / "app-launcher.py", lambda m: m.runtime_dir()),
    ("demiarch_menu", hypr / "demiarch_menu.py", lambda m: m._secure_runtime_dir()),
    ("demiarch_updater", hypr / "demiarch-updater.py", lambda m: m.runtime_dir()),
    ("calendar_panel", hypr / "calendar-panel.py", lambda m: m.runtime_dir()),
]
loaded = [(name, load_mod(name, p), fn) for name, p, fn in mods]

gtk_src = (hypr / "demiarch_gtk.py").read_text()
assert "def secure_runtime_dir(" in gtk_src
assert 'or "/tmp"' not in gtk_src

saved_xdg = os.environ.pop("XDG_RUNTIME_DIR", None)
try:
    if fb.is_symlink() or fb.exists():
        if fb.is_symlink() or fb.is_file():
            fb.unlink()
        else:
            shutil.rmtree(fb)
    for name, mod, fn in loaded:
        res = fn(mod)
        assert res == str(fb), f"{name}: got {res}"
        st = os.lstat(fb)
        assert stat.S_ISDIR(st.st_mode) and st.st_uid == os.getuid() and (st.st_mode & 0o777) == 0o700

    os.chmod(fb, 0o755)
    for name, mod, fn in loaded:
        try:
            fn(mod)
            raise AssertionError(f"{name}: accepted mode 0755")
        except RuntimeError:
            pass

    shutil.rmtree(fb)
    target = work / "symlink-target"
    target.mkdir(mode=0o700)
    os.symlink(target, fb)
    for name, mod, fn in loaded:
        try:
            fn(mod)
            raise AssertionError(f"{name}: accepted symlink")
        except RuntimeError:
            pass
finally:
    if fb.is_symlink() or fb.is_file():
        fb.unlink()
    elif fb.exists():
        shutil.rmtree(fb)
    if saved_xdg is not None:
        os.environ["XDG_RUNTIME_DIR"] = saved_xdg
PY
}

t_runtime_dir_shell_safe_and_rejects_unsafe() {
  local sh_file got
  for sh_file in launcher.sh first-login.sh bar.sh bar-panel.sh loading.sh config-errors.sh; do
    ! grep -qE 'XDG_RUNTIME_DIR:-/tmp' "$hypr_dir/$sh_file" || return 1
    grep -q '_demiarch_runtime_dir' "$hypr_dir/$sh_file" || return 1
  done

  rm -rf "$runtime_fallback"
  got=$(env -u XDG_RUNTIME_DIR bash -c 'source "$1"; bar_panel_pidfile' _ "$hypr_dir/bar-panel.sh") || return 1
  [[ $got == "$runtime_fallback/demiarch-bar-panel.$(id -u)" ]] || return 1
  [[ $(stat -c '%a' "$runtime_fallback") == 700 ]] || return 1

  chmod 755 "$runtime_fallback"
  if env -u XDG_RUNTIME_DIR bash -c 'source "$1"; bar_panel_pidfile' _ "$hypr_dir/bar-panel.sh" 2>/dev/null; then
    return 1
  fi

  rm -rf "$runtime_fallback"
  mkdir -m 700 -- "$work/sh-sym-target"
  ln -s "$work/sh-sym-target" "$runtime_fallback"
  if env -u XDG_RUNTIME_DIR bash -c 'source "$1"; bar_panel_pidfile' _ "$hypr_dir/bar-panel.sh" 2>/dev/null; then
    return 1
  fi
  rm -f "$runtime_fallback"
  return 0
}

# ── 7. Pinned GitHub Actions & container image digest ─────────────────────────────────────────
t_workflow_pinned() {
  python3 - "$repo_dir/.github/workflows/build-iso.yml" <<'PY'
import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text()
uses = re.findall(r"^\s*(?:-\s+)?uses:\s*([^\s#]+)", text, flags=re.M)
assert uses, "no uses: lines found"
for u in uses:
    assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", u), f"unpinned action: {u}"
images = re.findall(r"^\s*image:\s*([^\s#]+)", text, flags=re.M)
assert images, "no image: lines found"
for img in images:
    assert re.search(r"@sha256:[0-9a-f]{64}$", img), f"unpinned container image: {img}"
PY
}

# ── 8. Grok Bot updater + extract-asar.py hardening ───────────────────────────────────────────
t_grok_bot_known_sha_and_extract_asar() {
  python3 - "$core_dir/packages/grok-bot/extract-asar.py" "$work" <<'PY'
import importlib.util, json, os, struct, sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("extract_asar", sys.argv[1])
ea = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ea)
work = Path(sys.argv[2]) / "asar-test"
work.mkdir(parents=True, exist_ok=True)

def make_asar(path: Path, header: dict, payload: bytes = b"") -> None:
    hdr = json.dumps(header, separators=(",", ":")).encode()
    body = struct.pack("<I", len(hdr)) + hdr
    body += b"\x00" * ((4 - (len(body) % 4)) % 4)
    pickle = struct.pack("<I", len(body)) + body
    prefix = struct.pack("<II", 4, len(pickle))
    path.write_bytes(prefix + pickle + payload)

good = work / "good.asar"
pkg = b'{"name":"demo","main":"index.js"}\n'
make_asar(good, {"files": {"package.json": {"size": len(pkg), "offset": "0"}}}, pkg)
out_good = work / "out-good"
ea.extract(good, out_good)
assert (out_good / "package.json").read_bytes() == pkg

tray = work / "linux-tray.cjs"
tray.write_text("module.exports = {};\n")
unpacked = work / "good.unpacked"
unpacked.mkdir()
(unpacked / "helper.txt").write_text("ok\n")
ea.inject_tray(good, unpacked, tray)
out_inj = work / "out-inj"
ea.extract(good, out_inj)
assert json.loads((out_inj / "package.json").read_text())["main"] == "dist/electron-main/linux-tray.cjs"
assert (out_inj / "dist" / "electron-main" / "linux-tray.cjs").read_text() == "module.exports = {};\n"
assert (out_inj / "helper.txt").read_text() == "ok\n"
srcdir = work / "srcdir"
srcdir.mkdir()
tray_link = srcdir / "linux-tray.cjs"
os.symlink(tray, tray_link)
ea.inject_tray(good, unpacked, tray_link)

bad_names = ["", ".", "..", "/etc/passwd", "a/b", "a\\b", "bad\x00name"]
for i, bad in enumerate(bad_names):
    p = work / f"bad-{i}.asar"
    make_asar(p, {"files": {bad: {"size": 1, "offset": "0"}}}, b"x")
    try:
        ea.extract(p, work / f"bad-out-{i}")
        raise AssertionError(f"accepted bad entry name: {bad!r}")
    except ValueError:
        pass

sym_asar = work / "sym.asar"
make_asar(sym_asar, {"files": {"evil": {"link": "/etc/passwd"}}})
try:
    ea.extract(sym_asar, work / "sym-out")
    raise AssertionError("accepted symlink entry in asar")
except ValueError:
    pass

bad_unpacked = work / "bad.unpacked"
bad_unpacked.mkdir()
os.symlink("/etc/passwd", bad_unpacked / "leak")
try:
    ea.inject_tray(good, bad_unpacked, tray)
    raise AssertionError("accepted symlink in unpacked_dir")
except ValueError:
    pass
PY

  local pinned other
  pinned=$(bash -c '
    eval "$(awk "/^pkgbuild_known_sha\(\)/,/^}/" "$1")"
    pkgbuild_known_sha "$2" 1.6.0 ac942b3e91e8891c45b496c5a401c5be5ca37abd
  ' _ "$core_dir/packages/grok-bot/demiarch-grok-bot-update" "$core_dir/packages/grok-bot/PKGBUILD") || return 1
  [[ $pinned == 578f07267c0f071ba19cf031b2cfeb3bb3ce88b4bd3843415b0cb4040c2152d8 ]] || return 1

  other=$(bash -c '
    eval "$(awk "/^pkgbuild_known_sha\(\)/,/^}/" "$1")"
    pkgbuild_known_sha "$2" 9.9.9 0000000000000000000000000000000000000000
  ' _ "$core_dir/packages/grok-bot/demiarch-grok-bot-update" "$core_dir/packages/grok-bot/PKGBUILD") || return 1
  [[ -z $other ]]
}

# ── 9. /etc/demiarch/local.conf parsed as text, never sourced ─────────────────────────────────
t_local_conf_parsed_as_text_never_sourced() {
  local conf=$work/local.conf marker=$work/pwned val
  cat > "$conf" <<EOF
# comment
LIB32_DRIVERS="no"
QUOTED_SINGLE='hello world'
PLAIN=yes # inline comment
export EXPORTED="ok"
INJECT=\$(touch "$marker")
;\$(touch "$marker")
EOF
  (
    # shellcheck source=core/lib/hardware.sh
    source "$core_dir/lib/hardware.sh"
    export DEMIARCH_LOCAL_CONF=$conf
    [[ $(hardware_local_setting LIB32_DRIVERS) == no ]] || exit 1
    [[ $(hardware_local_setting QUOTED_SINGLE) == "hello world" ]] || exit 1
    [[ $(hardware_local_setting PLAIN) == yes ]] || exit 1
    [[ $(hardware_local_setting EXPORTED) == ok ]] || exit 1
    val=$(hardware_local_setting INJECT)
    [[ $val == "\$(touch \"$marker\")" ]] || exit 1
  ) || return 1
  [[ ! -e $marker ]]
}

# ── Review follow-ups: dead-RTC clock, WPA3 key-mgmt, half-made profile, vendored pin ─────────
t_clock_accepts_dead_rtc_and_rejects_out_of_bounds() {
  local recent_date ancient_date future_date date_calls=$work/clock-date.calls stamp=$work/iso-build bad
  recent_date=$(LC_ALL=C date -u '+%a, %d %b %Y %H:%M:%S GMT')
  ancient_date='Thu, 01 Jan 1970 00:00:00 GMT'
  future_date='Sun, 01 Jan 2040 00:00:00 GMT'
  printf '%s\n' "$(date -u -d '2026-12-01 00:00:00 UTC' +%s)" > "$stamp"

  # Dead RTC: the local clock reads 1970, the HTTP Date is current. The correction is accepted.
  rm -f "$date_calls"
  (
    export DEMIARCH_LIVE_LOG=$work/clock3.log LIVE_CLOCK_BUILD_FILE=$stamp
    # shellcheck source=iso/overlay/airootfs/usr/local/bin/demiarch-live
    source "$live_bin"
    sleep() { :; }
    timedatectl() { [[ $* == *show* ]] && echo no; return 0; }
    curl() { printf 'HTTP/2 200\r\nDate: %s\r\n\r\n' "$recent_date"; }
    date() {
      if [[ $1 == -u && ${2:-} == -s ]]; then echo "$*" > "$date_calls"; return 0; fi
      if [[ $1 == +%s && $# == 1 ]]; then echo 0; return 0; fi
      command date "$@"
    }
    live_clock_sync
  ) || return 1
  grep -qxF -- "-u -s $recent_date" "$date_calls" || return 1

  # A Date before the ISO build, and one more than ten years after it, are refused.
  for bad in "$ancient_date" "$future_date" 'Mon, 01 Jan 2020 00:00:00 GMT'; do
    rm -f "$date_calls"
    if (
      export DEMIARCH_LIVE_LOG=$work/clock4.log LIVE_CLOCK_BUILD_FILE=$stamp
      # shellcheck source=iso/overlay/airootfs/usr/local/bin/demiarch-live
      source "$live_bin"
      sleep() { :; }
      timedatectl() { [[ $* == *show* ]] && echo no; return 0; }
      curl() { printf 'HTTP/2 200\r\nDate: %s\r\n\r\n' "$bad"; }
      date() { if [[ $1 == -u && ${2:-} == -s ]]; then echo "$*" > "$date_calls"; else command date "$@"; fi; }
      live_clock_sync
    ); then
      return 1
    fi
    [[ ! -e $date_calls ]] || return 1
  done

  # Without a recorded build time the fixed 2026-01-01 floor still accepts a current Date.
  rm -f "$date_calls"
  (
    export DEMIARCH_LIVE_LOG=$work/clock5.log LIVE_CLOCK_BUILD_FILE=$work/missing-iso-build
    # shellcheck source=iso/overlay/airootfs/usr/local/bin/demiarch-live
    source "$live_bin"
    sleep() { :; }
    timedatectl() { [[ $* == *show* ]] && echo no; return 0; }
    curl() { printf 'HTTP/2 200\r\nDate: %s\r\n\r\n' "$recent_date"; }
    date() { if [[ $1 == -u && ${2:-} == -s ]]; then echo "$*" > "$date_calls"; else command date "$@"; fi; }
    live_clock_sync
  ) || return 1
  grep -qxF -- "-u -s $recent_date" "$date_calls"
}

t_wifi_key_mgmt_and_profile_cleanup() {
  PYTHONDONTWRITEBYTECODE=1 python3 - "$hypr_dir/network-manager.py" "$work" <<'PY'
import importlib.util, json, os, sys, tempfile

spec = importlib.util.spec_from_file_location("network_manager", sys.argv[1])
nm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nm)
work = sys.argv[2]

assert nm.wifi_key_mgmt("WPA3") == "sae"
assert nm.wifi_key_mgmt("SAE") == "sae"
assert nm.wifi_key_mgmt("WPA2") == "wpa-psk"
assert nm.wifi_key_mgmt("WPA1 WPA2") == "wpa-psk"
assert nm.wifi_key_mgmt("WPA2 WPA3") == "wpa-psk"
assert nm.wifi_key_mgmt("WPA2/WPA3") == "wpa-psk"
assert nm.wifi_key_mgmt("") == "wpa-psk"
assert nm.wifi_key_mgmt(None) == "wpa-psk"

log = os.path.join(work, "nmcli-km.jsonl")
mock = os.path.join(work, "nmcli-km")
with open(mock, "w", encoding="utf-8") as fh:
    fh.write("#!/usr/bin/env python3\nimport json, sys\n"
             "open(%r, 'a').write(json.dumps(sys.argv[1:]) + '\\n')\n" % log)
os.chmod(mock, 0o755)

def calls():
    if not os.path.exists(log):
        return []
    with open(log, encoding="utf-8") as fh:
        return [json.loads(line) for line in fh]

def key_mgmt(security):
    open(log, "w").close()
    res = nm.connect_wifi("Net", password="secret", nmcli=mock, security=security)
    assert res["ok"], res
    add = [c for c in calls() if c[:2] == ["connection", "add"]]
    assert len(add) == 1, add
    return add[0][add[0].index("wifi-sec.key-mgmt") + 1]

assert key_mgmt("WPA3") == "sae"
assert key_mgmt("WPA2") == "wpa-psk"
assert key_mgmt("WPA2 WPA3") == "wpa-psk"

# An exception while writing the password file still deletes the half-created profile
# and removes the temporary password file.
open(log, "w").close()
real_fdopen = nm.os.fdopen
created = []
real_mkstemp = tempfile.mkstemp

def tracking_mkstemp(*a, **k):
    fd, path = real_mkstemp(*a, **k)
    created.append(path)
    return fd, path

def boom(*a, **k):
    raise OSError("disk full")

nm.tempfile.mkstemp = tracking_mkstemp
nm.os.fdopen = boom
try:
    nm.connect_wifi("Net", password="secret", nmcli=mock, security="WPA3")
    raise AssertionError("expected the password-file write to raise")
except OSError:
    pass
finally:
    nm.os.fdopen = real_fdopen
    nm.tempfile.mkstemp = real_mkstemp

recorded = calls()
adds = [c for c in recorded if c[:2] == ["connection", "add"]]
deletes = [c for c in recorded if c[:2] == ["connection", "delete"]]
assert len(adds) == 1, recorded
assert len(deletes) == 1, recorded
name = adds[0][adds[0].index("con-name") + 1]
assert deletes[0] == ["connection", "delete", "id", name], deletes
assert created and not os.path.exists(created[0]), created
PY
}

t_grok_bot_vendored_pin_beats_feed_hash() {
  local stub=$work/gbpin-stub home=$work/gbpin-home commit=ac942b3e91e8891c45b496c5a401c5be5ca37abd
  local other=0123456789abcdef0123456789abcdef01234567 deb_sha feed rc
  mkdir -p "$stub" "$home"
  deb_sha=$(printf debdata | sha256sum | cut -d' ' -f1)
  cat > "$stub/curl" <<'STUB'
#!/usr/bin/env bash
for a in "$@"; do [[ $a == *api2.cursor.sh* ]] && { cat "$GB_FEED"; exit 0; }; done
while (( $# )); do [[ $1 == --output ]] && { printf debdata > "$2"; exit 0; }; shift; done
exit 1
STUB
  printf '#!/usr/bin/env bash\nexit 0\n' > "$stub/bsdtar"
  cat > "$stub/makepkg" <<'STUB'
#!/usr/bin/env bash
v=$(sed -n 's/^pkgver=//p' PKGBUILD); r=$(sed -n 's/^pkgrel=//p' PKGBUILD)
pkg=$PWD/grok-bot-bin-$v-$r-x86_64.pkg.tar.zst
case $1 in --packagelist) echo "$pkg" ;; *) : > "$pkg" ;; esac
STUB
  cat > "$stub/pacman" <<'STUB'
#!/usr/bin/env bash
case $1 in -Q) exit 1 ;; -U) exit 0 ;; esac
STUB
  # shellcheck disable=SC2016
  printf '#!/usr/bin/env bash\nexec "$@"\n' > "$stub/sudo"
  # shellcheck disable=SC2016
  printf '#!/usr/bin/env bash\n[[ $1 == "$2" ]] && echo 0 || { [[ $(printf "%%s\\n%%s\\n" "$1" "$2" | sort -V | head -n1) == "$1" ]] && echo -1 || echo 1; }\n' > "$stub/vercmp"
  chmod +x "$stub"/*

  run_gb() {
    HOME=$home USER=$(id -un) PATH=$stub:$PATH GB_FEED=$1 \
      bash "$core_dir/packages/grok-bot/demiarch-grok-bot-update" --build-only > "$work/gbpin.out" 2>&1
  }

  # Matching vendored pin (1.6.0 + its commit) and a different feed hash: the pin wins,
  # so a download that matches only the feed hash is rejected.
  feed=$work/gbpin-match.json
  printf '{"debUrl":"https://downloads.cursor.com/grokbot/stable/%s/linux/x64/grok-bot_1.6.0_amd64.deb","version":"1.6.0","commitSha":"%s","sha256":"%s"}' \
    "$commit" "$commit" "$deb_sha" > "$feed"
  rc=0; run_gb "$feed" || rc=$?
  (( rc != 0 )) || return 1
  grep -q 'checksum mismatch' "$work/gbpin.out" || return 1
  grep -q '578f07267c0f071ba19cf031b2cfeb3bb3ce88b4bd3843415b0cb4040c2152d8' "$work/gbpin.out" || return 1

  # A version the vendored PKGBUILD does not pin falls back to the feed hash.
  feed=$work/gbpin-other.json
  printf '{"debUrl":"https://downloads.cursor.com/grokbot/stable/%s/linux/x64/grok-bot_9.8.7_amd64.deb","version":"9.8.7","commitSha":"%s","sha256":"%s"}' \
    "$other" "$other" "$deb_sha" > "$feed"
  run_gb "$feed" || { cat "$work/gbpin.out"; return 1; }

  # ...and that feed hash is enforced: a different feed hash rejects the same download.
  printf '{"debUrl":"https://downloads.cursor.com/grokbot/stable/%s/linux/x64/grok-bot_9.8.7_amd64.deb","version":"9.8.7","commitSha":"%s","sha256":"%s"}' \
    "$other" "$other" "0000000000000000000000000000000000000000000000000000000000000000" > "$feed"
  rc=0; run_gb "$feed" || rc=$?
  (( rc != 0 )) || return 1
  grep -q 'checksum mismatch' "$work/gbpin.out"
}

check "iwctl writes 0600 profile and keeps passphrase off argv" t_iwctl_profile_no_argv
check "no --passphrase remains in install.sh, wizard.sh, or demiarch-live" t_no_iwctl_passphrase_in_repo
check "install.sh unsets DEMIARCH_PASSWORD immediately after chpasswd" t_password_unset_after_chpasswd
check "demiarch-live prefers verified HTTPS and bounds HTTP Date clock skew" t_clock_prefers_verified_https_and_bounds_skew
check "demiarch-live accepts a current Date with a dead RTC and rejects out-of-bounds Dates" t_clock_accepts_dead_rtc_and_rejects_out_of_bounds
check "Wi-Fi uses sae for WPA3-only and deletes a half-made profile if the password file fails" t_wifi_key_mgmt_and_profile_cleanup
check "Grok Bot vendored pin wins over a different feed hash; other versions use the feed hash" t_grok_bot_vendored_pin_beats_feed_hash
check "wiz_valid_timezone accepts valid IANA zones and rejects traversal/invalid input" t_timezone_validation
check "install.sh skips ipapi.co on non-wizard dry run and validates timezone before chroot" t_non_wizard_dry_run_skips_ipapi
check "Python runtime_dir fallback uses UID-owned 0700 dir and rejects unsafe mode/symlinks" t_runtime_dir_python_safe_and_rejects_unsafe
check "Shell runtime_dir fallback uses UID-owned 0700 dir and rejects unsafe mode/symlinks" t_runtime_dir_shell_safe_and_rejects_unsafe
check "build-iso.yml pins all GitHub Actions SHAs and archlinux container digest" t_workflow_pinned
check "Grok Bot updater checks known-good PKGBUILD SHA-256 and extract-asar.py rejects traversal/symlinks" t_grok_bot_known_sha_and_extract_asar
check "hardware_local_setting parses local.conf as plain text and never executes shell code" t_local_conf_parsed_as_text_never_sourced

echo ""
echo "Summary: $passed passed, $failed failed"
(( failed == 0 ))
