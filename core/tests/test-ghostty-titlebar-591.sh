#!/usr/bin/env bash
# Regression tests for #591: Ghostty windows (including btop and org.demiarch.float) must get
# a hyprbars title bar in Floating mode while CSD apps keep a single title bar and screensaver
# Ghostty windows stay barless.
#
#   core/tests/test-ghostty-titlebar-591.sh
set -uo pipefail

here=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
repo=$(cd "$here/.." && pwd)
hypr=$repo/desktops/shared/hypr
patch=$hypr/patches/hyprbars-hide-on-csd.patch
fixture=$here/fixtures/hyprbars-2e03a09
common=$hypr/mode-common.lua
screensaver=$hypr/screensaver.sh
ghostty_conf=$repo/desktops/shared/ghostty/demiarch.conf

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
ok()   { printf 'ok   %s\n' "$1"; passed=$((passed + 1)); }
fail() { printf 'FAIL %s\n' "$1"; failed=$((failed + 1)); }
check() { local name=$1; shift; if "$@"; then ok "$name"; else fail "$name"; fi; }

# ── 1. Patch applies cleanly to the pinned hyprbars fixture and checks ServerDecorationKDE ──
patched_src=$work/patched
mkdir -p "$patched_src/hyprbars"
cp "$fixture"/* "$patched_src/hyprbars/"
git -C "$patched_src" init -q
git -C "$patched_src" config user.name test
git -C "$patched_src" config user.email test@example.com
git -C "$patched_src" add .
git -C "$patched_src" commit -q -m base

patch_applies_cleanly() {
  git -C "$patched_src" apply "$patch"
}
check "hyprbars-hide-on-csd.patch applies cleanly to pinned hyprbars fixture" patch_applies_cleanly

decorations_patch_applies_cleanly() {
  git -C "$patched_src" apply "$hypr/patches/hyprbars-report-decorations.patch" \
    && grep -q 'HyprlandAPI::registerHyprCtlCommand' "$patched_src/hyprbars/main.cpp" \
    && grep -q 'name = "hyprbars-decorations"' "$patched_src/hyprbars/main.cpp"
}
check "hyprbars-report-decorations.patch applies cleanly after hyprbars-hide-on-csd.patch" decorations_patch_applies_cleanly

patch_includes_kde_server_deco() {
  grep -q '#include <hyprland/src/protocols/ServerDecorationKDE.hpp>' "$patched_src/hyprbars/barDeco.cpp" \
    && grep -q 'PROTO::serverDecorationKDE' "$patched_src/hyprbars/barDeco.cpp" \
    && grep -q 'ORG_KDE_KWIN_SERVER_DECORATION_MANAGER_MODE_SERVER' "$patched_src/hyprbars/barDeco.cpp"
}
check "patched barDeco.cpp includes and checks PROTO::serverDecorationKDE" patch_includes_kde_server_deco

# ── 2. Compile and run the exact patched CHyprBar::appDrawsOwnDecorations() against stubs ───
run_cpp_logic_tests() {
  command -v g++ >/dev/null || return 1
  python3 - "$patched_src/hyprbars/barDeco.cpp" "$work/app_draws_test.cpp" <<'PY'
import re, sys
src = open(sys.argv[1]).read()
m = re.search(r"bool CHyprBar::appDrawsOwnDecorations\(\) \{.*?\n\}", src, re.S)
assert m, "appDrawsOwnDecorations() not found in patched barDeco.cpp"
fn_body = m.group(0)
g = re.search(r"bool CHyprBar::clientIsGhostty\(\) \{.*?\n\}", src, re.S)
ghostty_fn = g.group(0) if g else ""

harness = r'''
#include <cassert>
#include <cstdint>
#include <expected>
#include <filesystem>
#include <memory>
#include <string>
#include <sys/types.h>
#include <unordered_map>
#include <vector>

template <typename T> using SP = std::shared_ptr<T>;
template <typename T> using WP = std::weak_ptr<T>;
template <typename T> using UP = std::unique_ptr<T>;
template <typename T, typename U> constexpr T sc(U v) { return static_cast<T>(v); }

// Stand-in for Hyprland's binaryNameForPid: pid 100 is Ghostty, pid 200 another program.
inline int g_lookups = 0;
inline std::expected<std::string, std::string> binaryNameForPid(pid_t pid) {
    g_lookups++;
    if (pid == 100) return std::string("/usr/bin/ghostty");
    if (pid == 200) return std::string("/usr/bin/python3");
    return std::unexpected("canonical failed");
}

struct wl_resource {};

enum SurfaceRole { SURFACE_ROLE_NONE = 0, SURFACE_ROLE_XDG_SHELL = 1 };
enum zxdgToplevelDecorationV1Mode {
    ZXDG_TOPLEVEL_DECORATION_V1_MODE_CLIENT_SIDE = 1,
    ZXDG_TOPLEVEL_DECORATION_V1_MODE_SERVER_SIDE = 2,
};
enum orgKdeKwinServerDecorationManagerMode {
    ORG_KDE_KWIN_SERVER_DECORATION_MANAGER_MODE_NONE   = 0,
    ORG_KDE_KWIN_SERVER_DECORATION_MANAGER_MODE_CLIENT = 1,
    ORG_KDE_KWIN_SERVER_DECORATION_MANAGER_MODE_SERVER = 2,
};

struct CResource {
    wl_resource raw;
    wl_resource* resource() { return &raw; }
};
struct CXDGToplevelResource { SP<CResource> m_resource; };
struct CXDGSurfaceResource { WP<CXDGToplevelResource> m_toplevel; };
struct ISurfaceRole {
    virtual ~ISurfaceRole() = default;
    virtual SurfaceRole role() const = 0;
};
struct CXDGSurfaceRole : ISurfaceRole {
    WP<CXDGSurfaceResource> m_xdgSurface;
    SurfaceRole role() const override { return SURFACE_ROLE_XDG_SHELL; }
};
struct CWLSurfaceResource { SP<ISurfaceRole> m_role; };

struct Traits { bool suggestsNoBorder = false; };
struct WindowBackend {
    bool x11 = false;
    pid_t clientPid = 200;
    Traits t;
    SP<CWLSurfaceResource> surf;
    bool isX11() const { return x11; }
    pid_t pid() const { return clientPid; }
    Traits traits() const { return t; }
    SP<CWLSurfaceResource> surface() const { return surf; }
};
struct CWindow {
    WindowBackend b;
    WindowBackend& backend() { return b; }
};

struct CXDGDecoration {
    uint32_t mostRecentlyRequested = 0;
};
struct CXDGDecorationProtocol {
    std::unordered_map<wl_resource*, UP<CXDGDecoration>> m_decorations;
};

struct CServerDecorationKDE {
    SP<CWLSurfaceResource> m_surf;
    uint32_t m_mostRecentlyRequested = 0;
};
struct CServerDecorationKDEProtocol {
    std::vector<UP<CServerDecorationKDE>> m_decos;
};

namespace PROTO {
    inline UP<CXDGDecorationProtocol> xdgDecoration;
    inline UP<CServerDecorationKDEProtocol> serverDecorationKDE;
}

struct CHyprBar {
    WP<CWindow> m_pWindow;
    bool m_bClientChecked   = false;
    bool m_bClientIsGhostty = false;
    bool appDrawsOwnDecorations();
    bool clientIsGhostty();
};
''' + "\n" + ghostty_fn + "\n" + fn_body + r'''

struct WaylandFixture {
    SP<CWindow> win = std::make_shared<CWindow>();
    SP<CWLSurfaceResource> surf = std::make_shared<CWLSurfaceResource>();
    SP<CXDGSurfaceRole> role = std::make_shared<CXDGSurfaceRole>();
    SP<CXDGSurfaceResource> xdg = std::make_shared<CXDGSurfaceResource>();
    SP<CXDGToplevelResource> toplevel = std::make_shared<CXDGToplevelResource>();
    SP<CResource> res = std::make_shared<CResource>();

    explicit WaylandFixture(pid_t pid = 200) {
        toplevel->m_resource = res;
        xdg->m_toplevel = toplevel;
        role->m_xdgSurface = xdg;
        surf->m_role = role;
        win->b.surf = surf;
        win->b.clientPid = pid;
    }

    void kde(uint32_t mode) {
        auto d = std::make_unique<CServerDecorationKDE>();
        d->m_surf = surf;
        d->m_mostRecentlyRequested = mode;
        PROTO::serverDecorationKDE->m_decos.push_back(std::move(d));
    }
};

constexpr uint32_t KDE_NONE   = ORG_KDE_KWIN_SERVER_DECORATION_MANAGER_MODE_NONE;
constexpr uint32_t KDE_CLIENT = ORG_KDE_KWIN_SERVER_DECORATION_MANAGER_MODE_CLIENT;
constexpr uint32_t KDE_SERVER = ORG_KDE_KWIN_SERVER_DECORATION_MANAGER_MODE_SERVER;

int main() {
    PROTO::xdgDecoration = std::make_unique<CXDGDecorationProtocol>();
    PROTO::serverDecorationKDE = std::make_unique<CServerDecorationKDEProtocol>();

    // 1. Ghostty (normal terminal, btop, org.demiarch.float): KDE SERVER -> show hyprbars
    {
        WaylandFixture f{100};
        f.kde(KDE_SERVER);
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == false);
    }

    // 2. Ghostty with GTK's own decoration object first (CLIENT) and Ghostty's second (SERVER):
    //    the first match must not hide the bar
    {
        WaylandFixture f{100};
        f.kde(KDE_CLIENT);
        f.kde(KDE_SERVER);
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == false);
    }

    // 3. Same two objects in the other order
    {
        WaylandFixture f{100};
        f.kde(KDE_SERVER);
        f.kde(KDE_CLIENT);
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == false);
    }

    // 4. Ghostty screensaver (--window-decoration=none): Ghostty NONE, GTK CLIENT -> hide
    {
        WaylandFixture f{100};
        f.kde(KDE_CLIENT);
        f.kde(KDE_NONE);
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == true);
    }

    // 5. Ghostty with window-decoration = client: Ghostty CLIENT, GTK CLIENT -> hide
    {
        WaylandFixture f{100};
        f.kde(KDE_CLIENT);
        f.kde(KDE_CLIENT);
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == true);
    }

    // 6. Non-Ghostty GTK client (e.g. set_decorated(False) window) requesting KDE SERVER -> hide
    {
        WaylandFixture f{200};
        f.kde(KDE_SERVER);
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == true);
    }

    // 7. Non-Ghostty client whose executable cannot be read -> hide
    {
        WaylandFixture f{300};
        f.kde(KDE_SERVER);
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == true);
    }

    // 8. Regular GTK CSD app (neither xdg-decoration nor KDE decoration) -> hide
    {
        WaylandFixture f;
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == true);
    }

    // 9. Chromium/Electron (xdg-decoration CLIENT_SIDE) -> hide
    {
        WaylandFixture f;
        auto d = std::make_unique<CXDGDecoration>();
        d->mostRecentlyRequested = ZXDG_TOPLEVEL_DECORATION_V1_MODE_CLIENT_SIDE;
        PROTO::xdgDecoration->m_decorations[f.res->resource()] = std::move(d);
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == true);
    }

    // 10. Qt/SDL SSD app (xdg-decoration SERVER_SIDE) -> show
    {
        WaylandFixture f;
        auto d = std::make_unique<CXDGDecoration>();
        d->mostRecentlyRequested = ZXDG_TOPLEVEL_DECORATION_V1_MODE_SERVER_SIDE;
        PROTO::xdgDecoration->m_decorations[f.res->resource()] = std::move(d);
        CHyprBar bar{f.win};
        assert(bar.appDrawsOwnDecorations() == false);
    }

    // 11. X11 normal window (e.g. Steam) -> show
    {
        auto win = std::make_shared<CWindow>();
        win->b.x11 = true;
        CHyprBar bar{win};
        assert(bar.appDrawsOwnDecorations() == false);
    }

    // 12. X11 borderless popup/menu -> hide
    {
        auto win = std::make_shared<CWindow>();
        win->b.x11 = true;
        win->b.t.suggestsNoBorder = true;
        CHyprBar bar{win};
        assert(bar.appDrawsOwnDecorations() == true);
    }

    // 13. The client executable is looked up once per bar, not on every call
    {
        WaylandFixture f{100};
        f.kde(KDE_SERVER);
        CHyprBar bar{f.win};
        // Earlier cases leave xdg-decoration entries whose resources are gone; a reused
        // address would answer before the Ghostty check.
        PROTO::xdgDecoration->m_decorations.clear();
        const int before = g_lookups;
        for (int i = 0; i < 5; i++)
            assert(bar.appDrawsOwnDecorations() == false);
        assert(g_lookups - before == 1);
    }

    return 0;
}
'''
open(sys.argv[2], "w").write(harness)
PY
  g++ -std=c++23 -Wall -Wextra -Werror "$work/app_draws_test.cpp" -o "$work/app_draws_test" \
    && "$work/app_draws_test"
}
check "compiled appDrawsOwnDecorations() handles Ghostty, duplicate KDE objects, non-Ghostty GTK SERVER, xdg-decoration, and X11" run_cpp_logic_tests

# ── 3. Screensaver stays barless (both --window-decoration=none and hyprbars:no_bar rule) ───
screensaver_flags_barless() {
  local bin=$work/bin mock=$work/mock home=$work/ss-home
  mkdir -p "$bin" "$mock" "$home/.config/hypr" "$home/.local/state/demiarch"
  ln -s "$hypr/screensaver.txt" "$home/.config/hypr/screensaver.txt"
  ln -s "$hypr/screensaver-small.txt" "$home/.config/hypr/screensaver-small.txt"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin/tte"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin/ghostty"
  printf '#!/usr/bin/env bash\nexit 1\n' > "$bin/pgrep"
  printf '#!/usr/bin/env bash\nexit 0\n' > "$bin/pkill"
  cat > "$bin/hyprctl" <<'MOCK'
#!/usr/bin/env bash
printf 'hyprctl %s\n' "$*" >> "$MOCK/hyprctl"
case "$*" in
  "monitors -j") printf '[{"name":"DP-1","focused":true}]' ;;
  "activewindow -j") printf '{"class":"other"}' ;;
esac
MOCK
  chmod +x "$bin/"*
  local cmd
  for cmd in start preview; do
    : > "$mock/hyprctl"
    MOCK=$mock HOME=$home XDG_CONFIG_HOME=$home/.config XDG_STATE_HOME=$home/.local/state \
      PATH=$bin:$PATH bash "$screensaver" "$cmd" >/dev/null 2>&1
    grep -qE 'ghostty --class=org\.demiarch\.screensaver .*--window-decoration=none .* -e ' "$mock/hyprctl" || return 1
  done
}
check "screensaver.sh launches Ghostty with --window-decoration=none on start and preview" screensaver_flags_barless

mode_common_screensaver_no_bar() {
  local home=$work/lua-home
  mkdir -p "$home/.local/state/demiarch" "$home/.config/demiarch"
  printf 'floating\n' > "$home/.local/state/demiarch/desktop-mode"
  printf 'floating\n' > "$home/.config/demiarch/hyprbars"
  HOME=$home XDG_CONFIG_HOME=$home/.config XDG_STATE_HOME=$home/.local/state lua - "$common" <<'LUA'
local common = arg[1]
local rules = {}
local function noop() end
hl = {
  get_config = function(k) if k == "plugin.hyprbars.bar_height" then return 28 end return nil end,
  config = noop,
  bind = noop,
  on = noop,
  exec_cmd = noop,
  window_rule = function(r) rules[r.name or ""] = r end,
  layer_rule = noop,
  workspace = noop,
  workspace_rule = noop,
  plugin = { hyprbars = { add_button = noop } },
  dsp = setmetatable({}, {
    __index = function()
      return setmetatable({}, { __index = function() return noop end, __call = noop })
    end,
  }),
}
assert(loadfile(common))()
local r = rules["floating-no-bar-screensaver"]
assert(r ~= nil, "missing floating-no-bar-screensaver rule")
assert(r["hyprbars:no_bar"] == true, "screensaver rule must set hyprbars:no_bar = true")
assert(r.match and r.match.class == "^(org.demiarch.screensaver|demiarch-screensaver)$", "unexpected screensaver class match")
LUA
}
check "mode-common.lua hides hyprbars on screensaver windows when hyprbars is enabled" mode_common_screensaver_no_bar

ghostty_conf_keeps_decorations() {
  ! grep -qE '^[[:space:]]*window-decoration[[:space:]]*=[[:space:]]*(none|client|false)' "$ghostty_conf"
}
check "toolbox Ghostty config does not override window-decoration to none/client/false" ghostty_conf_keeps_decorations

echo
echo "$passed passed, $failed failed"
(( failed == 0 ))
