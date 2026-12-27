#!/usr/bin/env bash
# Tests for the fastfetch module: PSY's Dec 12 fastfetch config with the dA logo, psy-gradient,
# the bash and nushell integration, and the matugen _base.conf palette. Offline; uses the real
# fastfetch or nushell when they are installed (FASTFETCH_BIN / NU_BIN point at other copies).
set -uo pipefail

here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/.." && pwd)
shared=$repo/desktops/shared
ff_dir=$shared/fastfetch
gradient=$repo/packages/fastfetch/psy-gradient
bash_snippet=$shared/demiarch/fastfetch.sh
nu_snippet=$shared/nushell/demiarch.nu
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1; shift
  if "$@"; then printf 'ok   %s\n' "$name"; passed=$(( passed + 1 ))
  else printf 'FAIL %s\n' "$name"; failed=$(( failed + 1 )); fi
}

find_bin() { # NAME ENV_VALUE CANDIDATE...
  local name=$1 given=$2 c
  shift 2
  if [[ -n $given ]]; then [[ -x $given ]] && { printf '%s' "$given"; return 0; }; return 1; fi
  if c=$(command -v "$name" 2>/dev/null); then printf '%s' "$c"; return 0; fi
  for c in "$@"; do [[ -x $c ]] && { printf '%s' "$c"; return 0; }; done
  return 1
}
FF=$(find_bin fastfetch "${FASTFETCH_BIN:-}" /tmp/fftools/fastfetch /workspace/ff-extract-work/bin/fastfetch-linux-amd64/usr/bin/fastfetch) || FF=""
NU=$(find_bin nu "${NU_BIN:-}" /tmp/fftools/nu /workspace/ff-extract-work/bin/nu-0.117.0-x86_64-unknown-linux-gnu/nu) || NU=""

# jsonc_to_json FILE: print FILE as plain JSON (// and /* */ comments outside strings and
# trailing commas removed), failing when the result does not parse.
jsonc_to_json() {
  python3 - "$1" <<'PY'
import json, sys
s = open(sys.argv[1], encoding="utf-8").read()
out, i, instr = [], 0, False
while i < len(s):
    c = s[i]
    if instr:
        out.append(c)
        if c == "\\":
            out.append(s[i + 1]); i += 2; continue
        if c == '"': instr = False
    elif c == '"':
        instr = True; out.append(c)
    elif s.startswith("//", i):
        while i < len(s) and s[i] != "\n": i += 1
        continue
    elif s.startswith("/*", i):
        i = s.index("*/", i) + 2; continue
    else:
        out.append(c)
    i += 1
t, res, instr, i = "".join(out), [], False, 0
while i < len(t):
    c = t[i]
    if instr:
        res.append(c)
        if c == "\\":
            res.append(t[i + 1]); i += 2; continue
        if c == '"': instr = False
    elif c == '"':
        instr = True; res.append(c)
    elif c == ",":
        j = i + 1
        while j < len(t) and t[j].isspace(): j += 1
        if j < len(t) and t[j] in "}]": i += 1; continue
        res.append(c)
    else:
        res.append(c)
    i += 1
json.loads("".join(res))
print("".join(res))
PY
}

config_valid_jsonc() {
  jsonc_to_json "$ff_dir/config.jsonc" > "$work/config.json" || return 1
  python3 -m json.tool "$work/config.json" >/dev/null || return 1
  python3 - "$work/config.json" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
assert c["logo"]["type"] == "file" and c["logo"]["source"] == "~/.config/fastfetch/logo.ascii"
types = [m["type"] for m in c["modules"]]
assert types == ["separator", "cpu", "gpu", "host", "separator", "wm", "kernel", "os", "separator"], types
PY
}
check "config.jsonc is valid JSONC and has the Dec 12 logo and modules" config_valid_jsonc

config_not_personal() {
  ! grep -qiE 'berition|psyberition|/home/[a-z]' "$ff_dir/config.jsonc" "$ff_dir/logo.ascii"
}
check "config.jsonc and logo.ascii hold no hardcoded personal or local machine values" config_not_personal

logo_exists() { [[ -s $ff_dir/logo.ascii ]] && ! grep -q $'\t' "$ff_dir/logo.ascii"; }
check "logo.ascii exists, is not empty, and has no tabs" logo_exists

# A fake home with the shipped config in place, so fastfetch reads the shipped files.
mkdir -p "$work/home/.config/fastfetch" "$work/home/.config/matugen" "$work/home/.config/hypr/matugen" "$work/bin"
cp "$ff_dir/config.jsonc" "$ff_dir/logo.ascii" "$ff_dir/logo-short.ascii" "$ff_dir/logo-7.ascii" "$ff_dir/top-detect.jsonc" "$ff_dir/height-detect.jsonc" "$work/home/.config/fastfetch/"
[[ -n $FF ]] && ln -s "$FF" "$work/bin/fastfetch"
strip_ansi() { sed 's/\x1b\[[0-9;?]*[A-Za-z]//g'; }
# Debian's fastfetch 2.40 prints the logo first, then moves the cursor back up (ESC[nA) and
# to the info column (ESC[nG / ESC[nC) to draw the info beside it. Replay those moves onto a
# character grid so each output line holds the logo and the info side by side, as a terminal
# shows them. Output without cursor moves passes through unchanged.
lay_out() {
  python3 -c '
import re, sys, unicodedata
text = sys.stdin.read()
tokens = re.split(r"(\x1b\[[0-9;?]*[A-Za-z])", text)
grid, row, col = {}, 0, 0
def width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in "WF" else 1
for t in tokens:
    m = re.fullmatch(r"\x1b\[([0-9;?]*)([A-Za-z])", t)
    if m:
        n = int(m.group(1)) if m.group(1).isdigit() else 1
        c = m.group(2)
        if c == "A": row = max(0, row - n)
        elif c == "B": row += n
        elif c == "C": col += n
        elif c == "D": col = max(0, col - n)
        elif c == "G": col = max(0, n - 1)
        continue
    for ch in t:
        if ch == "\n":
            row += 1; col = 0
        elif ch == "\r":
            col = 0
        else:
            grid.setdefault(row, {})[col] = ch
            col += width(ch)
for r in range(max(grid, default=-1) + 1):
    cells = grid.get(r, {})
    line = ""
    for c in range(max(cells, default=-1) + 1):
        line += cells.get(c, "")
    sys.stdout.write(line.rstrip() + "\n")
'
}

logo_renders() {
  local out line
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped the render)"; return 0; }
  out=$(HOME=$work/home XDG_CONFIG_HOME=$work/home/.config "$FF" --pipe false 2>&1) || return 1
  ! grep -qiE 'error|not found|failed' <<< "$out" || return 1
  out=$(strip_ansi <<< "$out")
  # Every logo line is there, beside the info.
  while IFS= read -r line; do
    line=${line%"${line##*[! ]}"}
    [[ -z ${line// /} ]] && continue
    grep -qF -- "$line" <<< "$out" || { echo "     logo line missing: $line"; return 1; }
  done < "$ff_dir/logo.ascii"
  grep -qE 'Linux' <<< "$out"
}
check "logo.ascii renders cleanly with fastfetch beside the info" logo_renders

gradient_syntax() { bash -n "$gradient" && shellcheck -S warning "$gradient"; }
check "psy-gradient passes bash -n and shellcheck -S warning" gradient_syntax

sample() { printf 'abc def\n\033[12Cghi\n'; }
run_gradient() { HOME=$work/home XDG_CONFIG_HOME=$work/home/.config bash "$gradient" "$@"; }

gradient_base_conf() {
  local out
  printf '  #112233 = on_tertiary\n  #445566 = on_tertiary_container\n' > "$work/home/.config/matugen/_base.conf"
  printf '  m_on_tertiary = "rgba(aabbccff)"\n  m_on_tertiary_container = "rgba(ddeeffff)"\n' > "$work/home/.config/hypr/matugen/hyprland.lua"
  out=$(sample | run_gradient) || return 1
  grep -q $'\033\\[38;2;17;34;51m' <<< "$out" || return 1   # _base.conf wins over hyprland.lua
  ! grep -q $'\033\\[38;2;170;187;204m' <<< "$out" || return 1
  grep -q $'\033\\[12C' <<< "$out" || return 1              # cursor moves pass through
  strip_ansi <<< "$out" | grep -qx 'abc def'
}
check "psy-gradient reads the palette from matugen _base.conf first" gradient_base_conf

gradient_hyprland_lua() {
  local out
  rm -f "$work/home/.config/matugen/_base.conf"
  out=$(sample | run_gradient) || return 1
  grep -q $'\033\\[38;2;170;187;204m' <<< "$out" || return 1
  ! grep -q $'\033\\[38;2;193;193;255m' <<< "$out"
}
check "psy-gradient falls back to the Hyprland matugen colors without _base.conf" gradient_hyprland_lua

gradient_builtin() {
  local out
  rm -f "$work/home/.config/hypr/matugen/hyprland.lua"
  out=$(sample | run_gradient) || return 1
  grep -q $'\033\\[38;2;193;193;255m' <<< "$out" || return 1  # built-in on_tertiary #c1c1ff
  out=$(sample | run_gradient '#ff0080,#00c0ff') || return 1
  grep -q $'\033\\[38;2;255;0;128m' <<< "$out" || return 1
  out=$(sample | run_gradient nosuchcolor 2>&1) && return 1
  grep -q "unknown color 'nosuchcolor'" <<< "$out"
}
check "psy-gradient falls back to the built-in palette, takes hex stops, rejects unknown names" gradient_builtin

fastfetch_through_gradient() {
  local out
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
  out=$(HOME=$work/home XDG_CONFIG_HOME=$work/home/.config PATH=$work/bin:$PATH \
    bash -c 'fastfetch | head -n -1 | bash "$1"' _ "$gradient") || return 1
  grep -q $'\033\\[38;2;' <<< "$out"
}
check "fastfetch | head -n -1 | psy-gradient colors the real fastfetch output" fastfetch_through_gradient

bash_integration_syntax() { bash -n "$bash_snippet" && shellcheck -S warning "$bash_snippet"; }
check "bash integration fastfetch.sh passes bash -n and shellcheck -S warning" bash_integration_syntax

nu_integration_syntax() {
  local res
  [[ -n $NU ]] || { echo "     (nushell not installed; skipped)"; return 0; }
  res=$("$NU" -c "nu-check '$nu_snippet'" 2>&1)
  [[ $res == true ]] || { echo "     $res"; return 1; }
}
check "nushell integration demiarch.nu passes nu-check" nu_integration_syntax

banner="printf '\\e[?7l'"
integration_same_banner() {
  grep -qF 'alias clear = do { clear; _demiarch_fastfetch_banner }' "$nu_snippet" || return 1
  grep -qF 'fastfetch | head -n -1 | psy-gradient' "$nu_snippet" || return 1
  grep -qF "$banner" "$bash_snippet" || return 1
  grep -q 'is-terminal --stdin' "$nu_snippet" && grep -q -- '-t 0 && -t 1' "$bash_snippet"
}
check "bash and nushell use the clear alias and banner, only on an interactive terminal" integration_same_banner

mkdir -p "$work/home/.local/bin" "$work/home/.config/demiarch"
ln -sf "$gradient" "$work/home/.local/bin/psy-gradient"
cp "$bash_snippet" "$work/home/.config/demiarch/fastfetch.sh"
info_lines() { grep -c 'GNU/Linux' <<< "$1"; }

bash_integration_runs() {
  local out
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
  printf '%s\n' '[[ -r ~/.config/demiarch/fastfetch.sh ]] && . ~/.config/demiarch/fastfetch.sh' > "$work/home/.bashrc"
  command -v script >/dev/null || return 0
  out=$(printf 'clear\nexit\n' | HOME=$work/home PATH=$work/bin:/usr/bin:/bin script -qec "bash -i" /dev/null | strip_ansi)
  [[ $(info_lines "$out") == 2 ]] || { echo "     banner count $(info_lines "$out")"; return 1; }
  out=$(HOME=$work/home PATH=$work/bin:/usr/bin:/bin bash -c '. ~/.config/demiarch/fastfetch.sh; echo quiet' 2>&1)
  [[ $out == quiet ]] || return 1
  # A login shell reads it through ~/.bashrc, as setup wires it.
  printf '%s\n' '[[ -r ~/.config/demiarch/fastfetch.sh ]] && . ~/.config/demiarch/fastfetch.sh' > "$work/home/.bashrc"
  # A login shell resets PATH from /etc/profile, so keep the test fastfetch reachable.
  printf '%s\n' 'PATH="$HOME/../bin:$PATH"' '[[ -r ~/.bashrc ]] && . ~/.bashrc' > "$work/home/.bash_profile"
  command -v script >/dev/null || return 0
  out=$(printf 'exit\n' | HOME=$work/home PATH=$work/bin:/usr/bin:/bin script -qec "bash -l -i" /dev/null | strip_ansi)
  [[ $(info_lines "$out") == 1 ]] || { echo "     login shell banner count $(info_lines "$out")"; return 1; }
}
check "bash shows the banner on interactive start and on clear, not in scripts, and in a login shell" bash_integration_runs

nu_integration_runs() {
  local out
  [[ -n $NU && -n $FF ]] || { echo "     (nushell or fastfetch not installed; skipped)"; return 0; }
  mkdir -p "$work/home/.config/nushell"
  cp "$nu_snippet" "$work/home/.config/nushell/demiarch.nu"
  printf 'source demiarch.nu\n' > "$work/home/.config/nushell/config.nu"
  command -v script >/dev/null || return 0
  out=$(printf 'clear\nexit\n' | HOME=$work/home PATH=$work/bin:/usr/bin:/bin script -qec "$NU -i" /dev/null | strip_ansi)
  (( $(info_lines "$out") >= 1 ))
}
check "nushell shows the banner through config.nu and the clear alias" nu_integration_runs

# Run desktop_fastfetch_setup twice in a fake home, with nushell off PATH unless asked.
run_setup_twice() { # HOME [with-nu]
  (
    export HOME=$1
    # shellcheck source=core/lib/common.sh
    source "$repo/lib/common.sh"
    # shellcheck source=core/lib/desktop.sh
    source "$repo/lib/desktop.sh"
    # shellcheck source=core/lib/apps.sh
    source "$repo/lib/apps.sh"
    h=$1
    config_home() { printf '%s' "$h"; }
    if [[ ${2:-} != with-nu ]]; then
      mkdir -p "$work/nonu"
      PATH=$work/nonu:/usr/bin:/bin
      command -v nu >/dev/null && exit 3
    fi
    desktop_fastfetch_setup >/dev/null && desktop_fastfetch_setup >/dev/null
  )
}

setup_wires_bash() {
  local h=$work/setup-home login="" f
  mkdir -p "$h"
  printf 'alias ll="ls -l"' > "$h/.bashrc"
  run_setup_twice "$h" || return 1
  grep -q '^alias ll="ls -l"$' "$h/.bashrc" || return 1
  [[ $(grep -c 'demiarch/fastfetch\.sh' "$h/.bashrc") == 1 ]] || return 1
  for f in .bash_profile .bash_login .profile; do [[ -e $h/$f ]] && { login=$h/$f; break; }; done
  [[ -n $login ]] || return 1
  [[ $(grep -cE '(\.|source)[[:space:]]+.*\.bashrc' "$login") == 1 ]] || return 1
  [[ ! -e $h/.config/nushell/config.nu ]]
}
check "setup adds the bashrc and login lines once, keeps your lines, leaves nushell alone without nu" setup_wires_bash

setup_wires_nushell() {
  local h=$work/setup-nu
  mkdir -p "$h/.config/nushell"
  printf '# mine\n' > "$h/.config/nushell/config.nu"
  run_setup_twice "$h" || return 1
  grep -q '^# mine$' "$h/.config/nushell/config.nu" &&
    [[ $(grep -c 'source demiarch.nu' "$h/.config/nushell/config.nu") == 1 ]]
}
check "setup adds 'source demiarch.nu' once to an existing nushell config.nu" setup_wires_nushell

setup_dry_run_changes_nothing() {
  local h=$work/setup-dry
  mkdir -p "$h"
  printf 'x\n' > "$h/.bashrc"
  (
    export HOME=$h DEMIARCH_DRY_RUN=1
    # shellcheck source=core/lib/common.sh
    source "$repo/lib/common.sh"
    # shellcheck source=core/lib/desktop.sh
    source "$repo/lib/desktop.sh"
    # shellcheck source=core/lib/apps.sh
    source "$repo/lib/apps.sh"
    config_home() { printf '%s' "$h"; }
    desktop_fastfetch_setup >/dev/null
  ) || return 1
  [[ $(cat "$h/.bashrc") == x && ! -e $h/.bash_profile && ! -e $h/.profile ]]
}
check "setup in a dry run changes no shell files" setup_dry_run_changes_nothing

profiles_and_links() {
  local d links pair
  for d in floating tiling; do
    grep -qE '^modules="(.* )?fastfetch( .*)?"$' "$repo/desktops/$d/profile.conf" || return 1
  done
  links=$(sed -n 's/^links="\(.*\)"$/\1/p' "$repo/packages/fastfetch.conf")
  for pair in $links; do [[ -f $repo/${pair%%:*} ]] || return 1; done
  [[ $links == *"desktops/shared/demiarch/fastfetch.sh:~/.config/demiarch/fastfetch.sh"* ]] || return 1
  [[ $links == *"desktops/shared/nushell/demiarch.nu:~/.config/nushell/demiarch.nu"* ]] || return 1
  [[ $(sed -n 's/^repo="\(.*\)"$/\1/p' "$repo/packages/fastfetch.conf") == "fastfetch gawk" ]] || return 1
  # Ghostty keeps the account's own shell.
  ! grep -qE '^[[:space:]]*command[[:space:]]*=' "$shared/ghostty/demiarch.conf"
}
check "fastfetch is in the floating and tiling profiles, links exist, Ghostty sets no command" profiles_and_links

matugen_base() {
  grep -q 'desktops/shared/matugen/templates/_base.conf:~/.config/matugen/templates/_base.conf' "$repo/packages/matugen.conf" || return 1
  python3 - "$shared/matugen/config.toml" <<'PY' || return 1
import sys, tomllib
c = tomllib.load(open(sys.argv[1], "rb"))
t = c["templates"]["base"]
assert t["input_path"] == "./templates/_base.conf", t
assert t["output_path"] == "~/.config/matugen/_base.conf", t
PY
  grep -q '{{colors.on_tertiary.default.hex}} = on_tertiary' "$shared/matugen/templates/_base.conf" &&
    grep -q '{{colors.on_tertiary_container.default.hex}} = on_tertiary_container' "$shared/matugen/templates/_base.conf"
}
check "matugen links the _base.conf template and writes ~/.config/matugen/_base.conf" matugen_base

# ── Dual-height dA logo ──────────────────────────────────────────────────────────────────────
connectors_on() { # FILE ROW...: the ─ connector lines sit exactly on these rows
  local file=$1 got want
  shift
  got=$(grep -n '─' "$file" | cut -d: -f1 | tr '\n' ' ')
  want="$* "
  [[ $got == "$want" ]] || { echo "     $file: connectors on rows [$got], want [$want]"; return 1; }
}

dual_logos_shipped() {
  [[ $(wc -l < "$ff_dir/logo.ascii") == 9 && $(wc -l < "$ff_dir/logo-short.ascii") == 8 ]] || return 1
  connectors_on "$ff_dir/logo.ascii" 1 5 9 && connectors_on "$ff_dir/logo-short.ascii" 1 4 8 || return 1
  ! grep -q $'\t' "$ff_dir/logo-short.ascii" || return 1
  ! grep -qiE 'berition|psyberition|/home/[a-z]' "$ff_dir/logo-short.ascii" "$ff_dir/top-detect.jsonc" || return 1
  # The short logo is the full one without its tip row.
  diff <(sed -n '1p;3,9p' "$ff_dir/logo.ascii") "$ff_dir/logo-short.ascii" >/dev/null || {
    echo "     short logo differs from the full one beyond the tip row"; return 1; }
  jsonc_to_json "$ff_dir/config.jsonc" > "$work/config.json" || return 1
  python3 - "$ff_dir/top-detect.jsonc" "$work/config.json" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
assert c["modules"] == [{"type": "cpu"}, {"type": "gpu", "hideType": "integrated"}, {"type": "host"}], c
cfg = json.load(open(sys.argv[2]))
i = cfg["modules"].index({"type": "cpu"})
assert cfg["modules"][i:i + 3] == c["modules"], cfg["modules"]
PY
}
check "logo.ascii (9 lines, ─ on rows 1/5/9) and logo-short.ascii (8 lines, ─ on rows 1/4/8) are shipped" dual_logos_shipped

dual_logos_linked() {
  local links
  links=$(sed -n 's/^links="\(.*\)"$/\1/p' "$repo/packages/fastfetch.conf")
  [[ $links == *"desktops/shared/fastfetch/logo-short.ascii:~/.config/fastfetch/logo-short.ascii"* ]] &&
    [[ $links == *"desktops/shared/fastfetch/top-detect.jsonc:~/.config/fastfetch/top-detect.jsonc"* ]]
}
check "logo-short.ascii and top-detect.jsonc are linked into ~/.config/fastfetch" dual_logos_linked

# #237: the 7-line logo is the issue's art, which is logo-short.ascii without its base row, so
# its ─ connectors sit on rows 1/4/7 and meet the separators of a 7-line info block.
seven_logo_shipped() {
  [[ -s $ff_dir/logo-7.ascii && $(wc -l < "$ff_dir/logo-7.ascii") == 7 ]] || return 1
  connectors_on "$ff_dir/logo-7.ascii" 1 4 7 || return 1
  ! grep -q $'\t' "$ff_dir/logo-7.ascii" || return 1
  ! grep -qiE 'berition|psyberition|/home/[a-z]' "$ff_dir/logo-7.ascii" "$ff_dir/height-detect.jsonc" || return 1
  diff <(sed '7d' "$ff_dir/logo-short.ascii") "$ff_dir/logo-7.ascii" >/dev/null || {
    echo "     logo-7.ascii differs from logo-short.ascii beyond the base row"; return 1; }
  local want
  want=$(cat <<'EOF'
 ────────────────────────
              /  \       
             /    \      
      ______/  /\  \ ────
     /  ___   ____  \    
    /  /__/  /    \  \   
 ────────────────────────
EOF
)
  [[ $(cat "$ff_dir/logo-7.ascii") == "$want" ]] || {
    echo "     logo-7.ascii is not the #237 art"; diff <(printf '%s\n' "$want") "$ff_dir/logo-7.ascii"; return 1; }
  jsonc_to_json "$ff_dir/config.jsonc" > "$work/config.json" || return 1
  python3 - "$ff_dir/height-detect.jsonc" "$work/config.json" <<'PY'
import json, sys
c = json.load(open(sys.argv[1]))
assert c["logo"] == {"type": "none"}, c
cfg = json.load(open(sys.argv[2]))
assert c["modules"] == cfg["modules"], (c["modules"], cfg["modules"])
PY
}
check "logo-7.ascii (7 lines, ─ on rows 1/4/7, the #237 art) and height-detect.jsonc are shipped" seven_logo_shipped

seven_logo_linked() {
  local links
  links=$(sed -n 's/^links="\(.*\)"$/\1/p' "$repo/packages/fastfetch.conf")
  [[ $links == *"desktops/shared/fastfetch/logo-7.ascii:~/.config/fastfetch/logo-7.ascii"* ]] &&
    [[ $links == *"desktops/shared/fastfetch/height-detect.jsonc:~/.config/fastfetch/height-detect.jsonc"* ]]
}
check "logo-7.ascii and height-detect.jsonc are linked into ~/.config/fastfetch" seven_logo_linked

# Mock fastfetch: the top-section query answers with a fixed number of rows, as a machine
# with that many of CPU, GPU and Host would; any other call goes to the real fastfetch and
# logs its arguments, so the test sees which logo the banner asked for. mock-3rows is a
# desktop with CPU, discrete GPU and Host; mock-2rows-nogpu an integrated-only machine;
# mock-2rows-nohost a container or VM without a Host row (like this box).
mkdir -p "$work/mock-3rows" "$work/mock-2rows-nogpu" "$work/mock-2rows-nohost" "$work/nopath"
mock_ff() { # DIR ROW...
  local dir=$1; shift
  {
    printf '#!/usr/bin/env bash\nfor a in "$@"; do\n  if [[ $a == *height-detect.jsonc ]]; then\n'
    printf '    for ((i = 0; i < ${MOCK_HEIGHT:-8}; i++)); do printf "mock info row %%s\\n" "$i"; done\n    exit 0\n  fi\n'
    printf '  if [[ $a == *top-detect.jsonc ]]; then\n'
    printf '    printf "%%s\\n"'
    printf ' "%s"' "$@"
    printf '\n    exit 0\n  fi\ndone\nprintf "%%s\\n" "$*" >> "$MOCK_LOG"\nexec "$REAL_FF" "$@"\n'
  } > "$dir/fastfetch"
  chmod +x "$dir/fastfetch"
}
mock_ff "$work/mock-3rows" 'CPU: Mock CPU (8) @ 3.00 GHz' 'GPU: Mock Discrete' 'Host: Mock Board'
mock_ff "$work/mock-2rows-nogpu" 'CPU: Mock CPU (8) @ 3.00 GHz' 'Host: Mock Laptop'
mock_ff "$work/mock-2rows-nohost" 'CPU: Mock CPU (8) @ 2.40 GHz' 'GPU: Mesa llvmpipe'
export REAL_FF=$FF MOCK_LOG=$work/mock.log

shows_logo() { # TEXT LOGOFILE: TEXT has every non-blank line of LOGOFILE
  local text=$1 file=$2 row
  while IFS= read -r row; do
    row=${row%"${row##*[! ]}"}
    grep -qF -- "$row" <<< "$text" || { echo "     logo line missing: $row"; return 1; }
  done < "$file"
}
full_tip=$(sed -n 2p "$ff_dir/logo.ascii"); full_tip=${full_tip%"${full_tip##*[! ]}"}

bash_banner() { # PATH_PREFIX
  : > "$MOCK_LOG"
  HOME=$work/home XDG_CONFIG_HOME=$work/home/.config PATH=$1:$work/bin:$PATH \
    bash -ic '. ~/.config/demiarch/fastfetch.sh; _demiarch_fastfetch_banner' 2>/dev/null | lay_out | strip_ansi
}
nu_banner() { # PATH_PREFIX
  : > "$MOCK_LOG"
  HOME=$work/home XDG_CONFIG_HOME=$work/home/.config PATH=$1:$work/bin:$PATH \
    "$NU" -c "source '$nu_snippet'; _demiarch_fastfetch_banner" 2>/dev/null | lay_out | strip_ansi
}

# separators_line_up TEXT: the rows holding the logo's ─ connectors are exactly the rows
# holding the info column's ─ separator lines.
separators_line_up() {
  python3 -c '
import sys
logo, info = [], []
for n, r in enumerate(sys.stdin.read().split("\n"), 1):
    if not r.strip():
        continue
    cut = 25  # both logos are 25 columns wide
    if "─" in r[:cut]: logo.append(n)
    if "─" in r[cut:]: info.append(n)
if logo != info or len(info) != 3:
    sys.exit("     connectors on rows %s, separators on rows %s" % (logo, info))
' <<< "$1"
}

real_top_rows() {
  HOME=$work/home "$FF" -c "$ff_dir/top-detect.jsonc" | grep -c '[^[:space:]]'
}
real_info_rows() {
  HOME=$work/home "$FF" -c "$ff_dir/height-detect.jsonc" | grep -c '[^[:space:]]'
}
real_matches() { # OUT
  if (( $(real_info_rows) == 7 )); then
    shows_logo "$1" "$ff_dir/logo-7.ascii" || return 1
  elif (( $(real_top_rows) >= 3 )); then
    shows_logo "$1" "$ff_dir/logo.ascii" || return 1
  else
    shows_logo "$1" "$ff_dir/logo-short.ascii" && ! grep -qF -- "$full_tip" <<< "$1" || return 1
  fi
  separators_line_up "$1"
}

bash_real_rows() {
  local out
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
  out=$(bash_banner "$work/nopath" | strip_ansi) || return 1
  real_matches "$out"
}
check "bash: the real fastfetch on this machine gets the logo whose ─ rows meet the separators" bash_real_rows

nu_real_rows() {
  local out
  [[ -n $FF && -n $NU ]] || { echo "     (fastfetch or nushell not installed; skipped)"; return 0; }
  out=$(nu_banner "$work/nopath" | strip_ansi) || return 1
  real_matches "$out"
}
check "nushell: the real fastfetch on this machine gets the logo whose ─ rows meet the separators" nu_real_rows

chose_short() { # OUT
  grep -qxF -- "--logo $work/home/.config/fastfetch/logo-short.ascii" "$MOCK_LOG" || { echo "     logo args: $(cat "$MOCK_LOG")"; return 1; }
  shows_logo "$1" "$ff_dir/logo-short.ascii" && ! grep -qF -- "$full_tip" <<< "$1"
}
chose_full() { # OUT
  ! grep -q -- '--logo' "$MOCK_LOG" || { echo "     logo args: $(cat "$MOCK_LOG")"; return 1; }
  shows_logo "$1" "$ff_dir/logo.ascii"
}

for_shell() { # bash|nu MOCK CHECK
  local out
  if [[ $1 == bash ]]; then
    [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
    out=$(bash_banner "$2") || return 1
  else
    [[ -n $FF && -n $NU ]] || { echo "     (fastfetch or nushell not installed; skipped)"; return 0; }
    out=$(nu_banner "$2") || return 1
  fi
  $3 "$out"
}
check "bash: CPU + discrete GPU + Host (mocked, 3 top rows) keeps the default logo.ascii" \
  for_shell bash "$work/mock-3rows" chose_full
check "nushell: CPU + discrete GPU + Host (mocked, 3 top rows) keeps the default logo.ascii" \
  for_shell nu "$work/mock-3rows" chose_full
check "bash: no discrete GPU row (mocked, 2 top rows) selects logo-short.ascii" \
  for_shell bash "$work/mock-2rows-nogpu" chose_short
check "nushell: no discrete GPU row (mocked, 2 top rows) selects logo-short.ascii" \
  for_shell nu "$work/mock-2rows-nogpu" chose_short
check "bash: no Host row (mocked, 2 top rows) selects logo-short.ascii" \
  for_shell bash "$work/mock-2rows-nohost" chose_short
check "nushell: no Host row (mocked, 2 top rows) selects logo-short.ascii" \
  for_shell nu "$work/mock-2rows-nohost" chose_short

# A simulated 9-row machine: the shipped config with a Host stand-in (a custom line) in the
# Host slot, rendered with the full logo.
alignment_simulated_full() {
  local out
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
  python3 - "$ff_dir/config.jsonc" "$work/config9.jsonc" <<'PY'
import sys
s = open(sys.argv[1]).read()
key = '{ "type": "host" },'
assert key in s
s = s.replace(key, '{ "type": "custom", "format": "Mock Board" },')
open(sys.argv[2], "w").write(s)
PY
  out=$(HOME=$work/home "$FF" -c "$work/config9.jsonc" --logo "$ff_dir/logo.ascii" --pipe false | lay_out | strip_ansi) || return 1
  printf '%s\n' "$out" > "$work/render-9.txt"
  [[ $(grep -c . <<< "$out") == 9 ]] || { echo "     $(grep -c . <<< "$out") rows"; return 1; }
  separators_line_up "$out"
}
check "logo.ascii's ─ rows 1/5/9 meet the separators of a 9-row output (Host stand-in)" alignment_simulated_full

alignment_real_short() {
  local out
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
  out=$(HOME=$work/home XDG_CONFIG_HOME=$work/home/.config "$FF" --logo "$ff_dir/logo-short.ascii" --pipe false | lay_out | strip_ansi) || return 1
  printf '%s\n' "$out" > "$work/render-8.txt"
  separators_line_up "$out"
}
check "logo-short.ascii's ─ rows 1/4/8 meet the separators of this machine's output" alignment_real_short

short_missing_falls_back() {
  local out b=0
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
  mv "$work/home/.config/fastfetch/logo-short.ascii" "$work/logo-short.bak"
  out=$(bash_banner "$work/mock-2rows-nogpu")
  chose_full "$out" || b=1
  if [[ -n $NU ]]; then
    out=$(nu_banner "$work/mock-2rows-nogpu")
    chose_full "$out" || b=1
  fi
  mv "$work/logo-short.bak" "$work/home/.config/fastfetch/logo-short.ascii"
  return $b
}
check "without logo-short.ascii, bash and nushell fall back to the default logo.ascii" short_missing_falls_back

bare_fastfetch_default() {
  local out
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
  out=$(HOME=$work/home XDG_CONFIG_HOME=$work/home/.config "$FF" --pipe false | strip_ansi) || return 1
  shows_logo "$out" "$ff_dir/logo.ascii"
}
check "bare fastfetch keeps config.jsonc's default logo.ascii" bare_fastfetch_default

# #237: a 7-line info block (a TTY shell without a graphical session or WM) gets logo-7.ascii;
# 8- and 9-line blocks keep the logo the top-section rows picked before.
chose_seven() { # OUT
  grep -qxF -- "--logo $work/home/.config/fastfetch/logo-7.ascii" "$MOCK_LOG" || { echo "     logo args: $(cat "$MOCK_LOG")"; return 1; }
  shows_logo "$1" "$ff_dir/logo-7.ascii"
}
for_shell_height() { # bash|nu MOCK HEIGHT CHECK
  local out
  if [[ $1 == bash ]]; then
    [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
    out=$(MOCK_HEIGHT=$3 bash_banner "$2") || return 1
  else
    [[ -n $FF && -n $NU ]] || { echo "     (fastfetch or nushell not installed; skipped)"; return 0; }
    out=$(MOCK_HEIGHT=$3 nu_banner "$2") || return 1
  fi
  $4 "$out"
}
for sh in bash nu; do
  check "$sh: a 7-line info block with 2 top rows (mocked TTY) selects logo-7.ascii" \
    for_shell_height "$sh" "$work/mock-2rows-nohost" 7 chose_seven
  check "$sh: a 7-line info block with no discrete GPU row (mocked) selects logo-7.ascii" \
    for_shell_height "$sh" "$work/mock-2rows-nogpu" 7 chose_seven
  check "$sh: a 7-line info block with 3 top rows (mocked) selects logo-7.ascii" \
    for_shell_height "$sh" "$work/mock-3rows" 7 chose_seven
  check "$sh: an 8-line info block with 2 top rows (mocked) still selects logo-short.ascii" \
    for_shell_height "$sh" "$work/mock-2rows-nohost" 8 chose_short
  check "$sh: a 9-line info block with 3 top rows (mocked) still keeps the default logo.ascii" \
    for_shell_height "$sh" "$work/mock-3rows" 9 chose_full
  check "$sh: a 6-line info block with 2 top rows (mocked) keeps logo-short.ascii" \
    for_shell_height "$sh" "$work/mock-2rows-nohost" 6 chose_short
done

# The real fastfetch with no graphical session (DISPLAY and WAYLAND_DISPLAY unset), as on a TTY.
tty_banner() { # bash|nu
  : > "$MOCK_LOG"
  if [[ $1 == bash ]]; then
    HOME=$work/home XDG_CONFIG_HOME=$work/home/.config PATH=$work/bin:$PATH \
      env -u DISPLAY -u WAYLAND_DISPLAY bash -ic '. ~/.config/demiarch/fastfetch.sh; _demiarch_fastfetch_banner' 2>/dev/null | lay_out | strip_ansi
  else
    HOME=$work/home XDG_CONFIG_HOME=$work/home/.config PATH=$work/bin:$PATH \
      env -u DISPLAY -u WAYLAND_DISPLAY "$NU" -c "source '$nu_snippet'; _demiarch_fastfetch_banner" 2>/dev/null | lay_out | strip_ansi
  fi
}
tty_real_seven() { # bash|nu
  local out info
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
  [[ $1 == nu && -z $NU ]] && { echo "     (nushell not installed; skipped)"; return 0; }
  info=$(HOME=$work/home XDG_CONFIG_HOME=$work/home/.config env -u DISPLAY -u WAYLAND_DISPLAY "$FF" --logo none --pipe false | strip_ansi) || return 1
  [[ $(grep -c '[^[:space:]]' <<< "$info") == 7 ]] || {
    echo "     (this machine's info block without a graphical session is not 7 lines; skipped)"; return 0; }
  out=$(tty_banner "$1") || return 1
  printf '%s\n' "$out" > "$work/render-7-$1.txt"
  # logo-7.ascii's lines are all in logo-short.ascii, so also rule out the short logo's base row.
  base=$(sed -n 7p "$ff_dir/logo-short.ascii"); base=${base%"${base##*[! ]}"}
  shows_logo "$out" "$ff_dir/logo-7.ascii" || return 1
  ! grep -qF -- "$base" <<< "$out" || { echo "     the 8-line logo-short.ascii base row is shown"; return 1; }
  separators_line_up "$out"
}
check "bash: the real fastfetch on a TTY (no graphical session, 7-line info block) gets logo-7.ascii, ─ rows aligned" \
  tty_real_seven bash
check "nushell: the real fastfetch on a TTY (no graphical session, 7-line info block) gets logo-7.ascii, ─ rows aligned" \
  tty_real_seven nu

# Without logo-7.ascii, a 7-line info block falls back to the logo the top rows picked before.
seven_missing_falls_back() {
  local out b=0
  [[ -n $FF ]] || { echo "     (fastfetch not installed; skipped)"; return 0; }
  mv "$work/home/.config/fastfetch/logo-7.ascii" "$work/logo-7.bak"
  out=$(MOCK_HEIGHT=7 bash_banner "$work/mock-2rows-nohost")
  chose_short "$out" || b=1
  if [[ -n $NU ]]; then
    out=$(MOCK_HEIGHT=7 nu_banner "$work/mock-2rows-nohost")
    chose_short "$out" || b=1
  fi
  mv "$work/logo-7.bak" "$work/home/.config/fastfetch/logo-7.ascii"
  return $b
}
check "without logo-7.ascii, a 7-line info block falls back to logo-short.ascii" seven_missing_falls_back

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
