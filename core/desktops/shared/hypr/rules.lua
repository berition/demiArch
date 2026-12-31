-- Rules: out-of-the-box defaults so games and everyday apps just work. Loaded after
-- mode.lua, so these win over the desktop's general floating or tiling rules.

-- ── Games ─────────────────────────────────────────────────────────────────────────────────
-- The screen never locks while something is fullscreen (a film, a game).
hl.window_rule({ name = "fullscreen-awake", match = { class = ".*" }, idle_inhibit = "fullscreen" })

-- Steam/Proton games are steam_app_<id>; gamescope and Minecraft too. Tag them, then treat
-- every game the same: may tear (see allow_tearing in visuals.lua), never see-through,
-- no blur, shadow, rounding, dimming or animation, and the screen stays awake.
hl.window_rule({
  name = "tag-games",
  match = { class = "^(steam_app_.*|gamescope|Minecraft.*|minecraft-launcher)$" },
  tag = "+game",
})
hl.window_rule({ name = "tag-game-content", match = { content = "game" }, tag = "+game" })
-- Proton uses steam_proton when SteamAppId is absent.
hl.window_rule({ name = "tag-proton-games", match = { class = "^steam_proton$" }, tag = "+game" })
hl.window_rule({
  name = "games",
  match = { tag = "game" },
  -- Games open floating in every desktop mode (#601); fullscreen still works.
  float = true,
  content = "game",
  immediate = true,
  opaque = true,
  no_blur = true,
  no_shadow = true,
  no_dim = true,
  no_anim = true,
  rounding = 0,
  idle_inhibit = "always",
})

-- Other Proton and Wine games (#601). Wine itself also runs ordinary Windows apps, so an
-- .exe window is a game only when its process was launched by a game launcher, by Proton,
-- or from a game library directory. This runs once the window is in the layout.
do
  local excluded = {
    steam = true, steamwebhelper = true, ["steam.exe"] = true, ["steamwebhelper.exe"] = true,
    ["com.valvesoftware.steam"] = true,
    ["winecfg.exe"] = true, ["regedit.exe"] = true, ["explorer.exe"] = true,
    ["taskmgr.exe"] = true, ["control.exe"] = true, ["uninstaller.exe"] = true,
  }

  local relevant = {
    STEAM_COMPAT_DATA_PATH = true, UMU_ID = true, LUTRIS_GAME_UUID = true,
    HEROIC_APP_NAME = true, SteamAppId = true, SteamGameId = true, STEAM_COMPAT_APP_ID = true,
  }

  local function read_file(path)
    local f = io.open(path, "rb")
    if f == nil then return "" end
    local data = f:read("*a")
    f:close()
    return data or ""
  end

  local function is_tagged(w, name)
    for _, tag in ipairs(w.tags or {}) do
      if tag == name or tag == name .. "*" then return true end
    end
    return false
  end

  local function known_game(class)
    return class:match("^steam_app_.*$") ~= nil or class == "gamescope" or class == "steam_proton"
      or class:match("^Minecraft.*$") ~= nil or class == "minecraft-launcher"
  end

  local function wine_game(w, class, initial)
    local lower_class, lower_initial = class:lower(), initial:lower()
    if excluded[lower_class] or excluded[lower_initial] then return false end
    -- Only Windows app windows are inspected; other windows need no process reads.
    if not (lower_class:match("%.exe$") or lower_initial:match("%.exe$")) then return false end
    local pid = w.pid
    if type(pid) ~= "number" or pid <= 0 or pid % 1 ~= 0 then return false end
    local base = "/proc/" .. string.format("%d", pid)
    local cmdline = read_file(base .. "/cmdline")
    local exe = nil
    local args = 0
    for arg in cmdline:gmatch("([^%z]+)") do
      args = args + 1
      local lower = arg:lower()
      if args == 1 and lower:match("%.exe$") then
        exe = lower
        break
      elseif args == 1 then
        local name = lower:match("([^/]+)$") or lower
        if not (name == "wine" or name == "wine64" or name == "wine-preloader"
            or name == "wine64-preloader") then
          break
        end
      elseif lower:match("%.exe$") then
        exe = lower
        break
      end
      if args >= 2 then break end
    end

    local env = {}
    for entry in read_file(base .. "/environ"):gmatch("([^%z]+)") do
      local key, value = entry:match("^([^=]+)=(.*)$")
      if key ~= nil and relevant[key] and value ~= "" then env[key] = value end
    end
    if env.STEAM_COMPAT_DATA_PATH or env.UMU_ID or env.LUTRIS_GAME_UUID or env.HEROIC_APP_NAME then
      return true
    end
    for _, key in ipairs({ "SteamAppId", "SteamGameId", "STEAM_COMPAT_APP_ID" }) do
      local id = env[key]
      if id ~= nil and id:match("^[1-9]%d*$") then return true end
    end

    -- Standalone Wine games installed in a common game library.
    if exe ~= nil then
      local path = exe:gsub("\\", "/")
      for _, dir in ipairs({ "/games/", "/gog games/", "/steamapps/common/", "/epic games/",
          "/gog galaxy/games/" }) do
        if path:find(dir, 1, true) then return true end
      end
    end
    return false
  end

  local function detect(w, float_it, check_known)
    if w == nil or w.address == nil then return end
    if is_tagged(w, "game") then return end
    local class = tostring(w.class or "")
    local initial = tostring(w.initial_class or "")
    local game = wine_game(w, class, initial)
    if not game and check_known then
      game = known_game(class) or w.content_type == "game"
    end
    if not game then return end
    local address = tostring(w.address)
    if address:sub(1, 2) ~= "0x" then address = "0x" .. address end
    if not address:match("^0x%x+$") then return end
    local selector = "address:" .. address
    hl.dispatch(hl.dsp.window.tag({ window = selector, tag = "+game" }))
    if float_it and not w.floating then
      hl.dispatch(hl.dsp.window.float({ action = "enable", window = selector }))
    end
  end

  -- A detection error leaves the window as it is and does not disturb other windows.
  local function safe_detect(w, float_it, check_known)
    pcall(detect, w, float_it, check_known)
  end

  if type(hl.on) == "function" then
    hl.on("window.open", function(w) safe_detect(w, true, false) end)
    -- Some games change their class after mapping. Only a newly recognised game is floated,
    -- so a game the user has tiled stays tiled.
    hl.on("window.class", function(w) safe_detect(w, true, true) end)
    -- After an update or reload, tag games that are already open without undoing a user's
    -- choice to tile one.
    hl.on("config.reloaded", function()
      if type(hl.get_windows) ~= "function" then return end
      local ok, windows = pcall(hl.get_windows)
      if not ok or type(windows) ~= "table" then return end
      for _, w in ipairs(windows) do
        safe_detect(w, false, false)
      end
    end)
  end
end

-- Anything fullscreen (games, videos): full opacity, square, plain, and no idle lock.
hl.window_rule({
  name = "fullscreen-plain",
  match = { fullscreen = true },
  opaque = true,
  no_blur = true,
  no_shadow = true,
  no_dim = true,
  rounding = 0,
  border_size = 0,
})

-- ── Steam ─────────────────────────────────────────────────────────────────────────────────
-- Friends, settings and other small Steam windows float in the middle.
hl.window_rule({
  name = "steam-popups",
  match = {
    class = "^steam$",
    title = "^(Friends List|Steam Settings|Settings|Properties.*|Screenshot Manager|"
      .. "Steam - News.*|Game Servers|Players|Add Non-Steam Game|Product Activation|"
      .. "Steam Guard.*|Special Offers|Sign in to Steam|Launching.*)$",
  },
  float = true,
  center = true,
})
-- Steam's menus are untitled windows: keep them focused so they don't vanish.
hl.window_rule({
  name = "steam-menus",
  match = { class = "^steam$", title = "^$" },
  stay_focused = true,
  min_size = { 1, 1 },
  tag = "+no-place",
})
-- Menus: the floating desktop centres titled windows, and windowpos.py puts windows back where
-- the app was closed. Untitled windows are skipped by both. If another app's menu does have a
-- title and still jumps to the middle or to the app's remembered spot, tag it "no-place" like
-- steam-menus above (windowpos.py leaves "no-place" windows where the app put them):
--   hl.window_rule({ name = "myapp-menus", match = { class = "^myapp$", title = "^Menu.*$" }, tag = "+no-place" })

-- ── Terminal ──────────────────────────────────────────────────────────────────────────────
-- The floating desktop remembers each app's size (persistent_size, the "floating-size" rule
-- in mode.lua). A terminal keeps a huge size if it was ever maximised or stretched, so
-- Ghostty (and kitty, on installs that still have it) starts at its own default size every
-- time instead. This only turns remembered sizes off; the floating desktop still floats and
-- centres it. The tiling desktop is unchanged: the terminal still tiles.
hl.window_rule({
  name = "terminal-fresh-size",
  match = { class = "^(com.mitchellh.ghostty|kitty)$" },
  persistent_size = false,
})

-- The screensaver: a fullscreen Ghostty per screen, started by hypridle (screensaver.sh).
-- demiarch-screensaver is the kitty class older installs used. It always floats, in Tiling
-- mode too, so it never takes a tile slot: opening and closing it leaves the tiled windows
-- underneath where they are instead of reflowing them (#379). A floating window is drawn
-- above the tiled ones, and fullscreen still covers the whole screen.
hl.window_rule({
  name = "screensaver",
  match = { class = "^(org.demiarch.screensaver|demiarch-screensaver)$" },
  float = true,
  fullscreen = true,
  idle_inhibit = "none",
})

-- Grok Bot lives on workspace 3 and opens there without pulling you away from what you are doing.
hl.window_rule({
  name = "grok-bot-workspace",
  match = { class = "^(grok-bot)$" },
  workspace = "3 silent",
})

-- ── Dialogs ───────────────────────────────────────────────────────────────────────────────
-- Tagged "dialog" so the floating desktop's window placement (windowpos.py) leaves them where
-- they are centred.
hl.window_rule({ name = "dialogs-float", match = { modal = true }, float = true, center = true, tag = "+dialog" })
-- File pickers (GTK portal and in-app), with a comfortable size.
hl.window_rule({
  name = "file-pickers",
  match = { class = "^(xdg-desktop-portal-gtk|org.freedesktop.impl.portal.*)$" },
  float = true,
  center = true,
  size = { "monitor_w*0.55", "monitor_h*0.6" },
})
hl.window_rule({
  name = "file-picker-titles",
  match = { title = "^(Open File|Open Files|Save File|Save As|Open Folder|Select a File|"
    .. "Choose Files|File Upload|Open|Save|Select Folder.*)$" },
  float = true,
  center = true,
})
-- Password prompts stay on top and keep the keyboard.
hl.window_rule({
  name = "password-prompts",
  match = { class = "^(hyprpolkitagent|org.hyprland.polkitagent|.*polkit.*|pinentry-.*|gcr-prompter|demiarch-updater-askpass)$" },
  float = true,
  center = true,
  pin = true,
  stay_focused = true,
  dim_around = true,
})
-- Small control windows float: sound, network, Bluetooth, the key list.
-- Tagged "no-place" so windowpos.py leaves them centred instead of cascading or reusing a spot.
hl.window_rule({
  name = "utilities-float",
  match = { class = "^(org.pulseaudio.pavucontrol|nm-connection-editor|org.demiarch.float|demiarch-float|"
    .. "org.gnome.Calculator|xdg-desktop-portal-hyprland)$" },
  float = true,
  center = true,
  tag = "+no-place",
})
-- Other utilities keep their compact size. demiArch settings windows choose their own size
-- before mapping (demiarch_gtk.py), so Hyprland centres the final size on the first frame.
hl.window_rule({
  name = "utilities-size",
  match = { class = "^(org.pulseaudio.pavucontrol|nm-connection-editor|"
    .. "org.gnome.Calculator|xdg-desktop-portal-hyprland)$" },
  size = { "monitor_w*0.45", "monitor_h*0.55" },
})
-- The Displays "Keep these display settings?" popup is a GTK3 dialog in the Displays process,
-- so its class is org.demiarch.float and GTK3 does not mark it modal (no xdg_dialog_v1).
-- Match it by title after that rule and keep it at its own compact size, floating and centred.
hl.window_rule({
  name = "displays-confirm-popup",
  match = { class = "^(org.demiarch.float|demiarch-float)$", title = "^Keep these display settings[?]$" },
  float = true,
  center = true,
  size = { 420, 160 },
  tag = "+no-place",
})
-- Native GTK3 updater window: floats centered cleanly without cascading.
hl.window_rule({
  name = "demiarch-updater",
  match = { class = "^demiarch-updater$" },
  float = true,
  center = true,
  tag = "+no-place",
})
-- Bar corner popups (Sound, Bluetooth, Network) are normal floating windows (#536).
-- Their class is org.demiarch.panel.<anchor>. Each opens 8px inside its corner (or centred
-- on its edge), pinned on every workspace, at its own size: the floating desktop's
-- "floating-size" rule would otherwise stretch it. Tagged "no-place" so windowpos.py does
-- not move it. Afterwards it is an ordinary window and can be dragged. No move rule:
-- FloatingPopupPlacer places the popup 8px + border inside the work area, clear of the
-- bars. A static move would put it 8px from the monitor edge, flush with the bottom bar
-- after new_float_force_onscreen, and the first-map spot is what it was seen snapping
-- back to. Without the placer it opens where Hyprland puts a new floating window.
hl.window_rule({
  name = "bar-corner-panel-southeast",
  match = { class = "^org[.]demiarch[.]panel([.]southeast)?$" },
  float = true,
  pin = true,
  size = { "window_w", "window_h" },
  persistent_size = false,
  border_size = 0,
  no_shadow = true,
  no_blur = true,
  no_anim = true,
  no_wobble = true,
  tag = "+no-place",
})

hl.window_rule({
  name = "bar-corner-panel-southwest",
  match = { class = "^org[.]demiarch[.]panel[.]southwest$" },
  float = true,
  pin = true,
  size = { "window_w", "window_h" },
  persistent_size = false,
  border_size = 0,
  no_shadow = true,
  no_blur = true,
  no_anim = true,
  no_wobble = true,
  tag = "+no-place",
})

hl.window_rule({
  name = "bar-corner-panel-northeast",
  match = { class = "^org[.]demiarch[.]panel[.]northeast$" },
  float = true,
  pin = true,
  size = { "window_w", "window_h" },
  persistent_size = false,
  border_size = 0,
  no_shadow = true,
  no_blur = true,
  no_anim = true,
  no_wobble = true,
  tag = "+no-place",
})

hl.window_rule({
  name = "bar-corner-panel-northwest",
  match = { class = "^org[.]demiarch[.]panel[.]northwest$" },
  float = true,
  pin = true,
  size = { "window_w", "window_h" },
  persistent_size = false,
  border_size = 0,
  no_shadow = true,
  no_blur = true,
  no_anim = true,
  no_wobble = true,
  tag = "+no-place",
})

hl.window_rule({
  name = "bar-corner-panel-south",
  match = { class = "^org[.]demiarch[.]panel[.]south$" },
  float = true,
  pin = true,
  size = { "window_w", "window_h" },
  persistent_size = false,
  border_size = 0,
  no_shadow = true,
  no_blur = true,
  no_anim = true,
  no_wobble = true,
  tag = "+no-place",
})

hl.window_rule({
  name = "bar-corner-panel-north",
  match = { class = "^org[.]demiarch[.]panel[.]north$" },
  float = true,
  pin = true,
  size = { "window_w", "window_h" },
  persistent_size = false,
  border_size = 0,
  no_shadow = true,
  no_blur = true,
  no_anim = true,
  no_wobble = true,
  tag = "+no-place",
})

hl.window_rule({
  name = "bar-corner-panel-east",
  match = { class = "^org[.]demiarch[.]panel[.]east$" },
  float = true,
  pin = true,
  size = { "window_w", "window_h" },
  persistent_size = false,
  border_size = 0,
  no_shadow = true,
  no_blur = true,
  no_anim = true,
  no_wobble = true,
  tag = "+no-place",
})

hl.window_rule({
  name = "bar-corner-panel-west",
  match = { class = "^org[.]demiarch[.]panel[.]west$" },
  float = true,
  pin = true,
  size = { "window_w", "window_h" },
  persistent_size = false,
  border_size = 0,
  no_shadow = true,
  no_blur = true,
  no_anim = true,
  no_wobble = true,
  tag = "+no-place",
})

-- The calendar popup opens under the clock, centred at the top below the 44px bar (#536).
hl.window_rule({
  name = "bar-calendar-popup",
  match = { class = "^org[.]demiarch[.]panel[.]calendar$" },
  float = true,
  pin = true,
  size = { "window_w", "window_h" },
  persistent_size = false,
  move = { "monitor_w/2-window_w/2", "48" },
  border_size = 0,
  no_shadow = true,
  no_blur = true,
  no_anim = true,
  no_wobble = true,
  tag = "+no-place",
})


-- ── Picture-in-Picture ────────────────────────────────────────────────────────────────────
-- Floats in the bottom-right corner, on every workspace, keeping its shape.
hl.window_rule({
  name = "picture-in-picture",
  match = { title = "^(Picture-in-Picture|Picture in picture|Picture in Picture)$" },
  float = true,
  pin = true,
  keep_aspect_ratio = true,
  no_initial_focus = true,
  size = { "monitor_w*0.25", "monitor_h*0.25" },
  move = { "monitor_w-window_w-24", "monitor_h-window_h-72" },
  opacity = "1.0 override 1.0 override",
})

-- ── Xwayland ──────────────────────────────────────────────────────────────────────────────
-- Invisible Xwayland drag helpers must never take focus.
hl.window_rule({
  name = "xwayland-drags",
  match = { class = "^$", title = "^$", xwayland = true, float = true, fullscreen = false, pin = false },
  no_focus = true,
})

-- ── Layers (bar, launcher, notifications) ─────────────────────────────────────────────────
hl.layer_rule({ name = "bar-panel-backdrop-dim", match = { namespace = "^demiarch-bar-panel-backdrop$" }, dim_around = true, blur = true })
hl.layer_rule({ name = "menu-backdrop-dim", match = { namespace = "^demiarch-menu-backdrop$" }, dim_around = true, blur = true })
-- Corner popup and calendar dim fade in GTK together with their popup (#697).
hl.layer_rule({
  name = "popup-backdrop-fade",
  match = { namespace = "^demiarch-floating-popup-backdrop$" },
  no_anim = true,
})
-- Tray and menu backdrops retain the compositor fade.
hl.layer_rule({
  name = "tray-menu-backdrop-fade",
  match = { namespace = "^demiarch-(tray-menu|menu)-backdrop$" },
  animation = "fade",
})
hl.layer_rule({ name = "menu-blur", match = { namespace = "^demiarch-menu$" }, blur = true, ignore_alpha = 0.3 })
-- Desktop right-click menu (#502): blur behind the menu only. The backdrop is fully
-- transparent and gets no rule.
--
-- The catcher (#555): demiarch-bar sits on BOTTOM too, and Hyprland stacks surfaces of one
-- layer in map order, so a catcher mapped after the bar (a daemon restart, as in
-- demiarch update) covered the bar strips and swallowed clicks on the bar. arrangeLayers
-- stable-sorts each layer by the order rule, highest first, and draws and hit-tests from
-- the bottom of that list up, so a higher order puts the catcher below every BOTTOM surface
-- with the default order 0, whatever the map order. The catcher keeps exclusive zone -1 and
-- stays on BOTTOM, so it still covers the whole monitor, including the bar strips' gaps
-- between pills and the strips while auto-hide reserves no space.
hl.layer_rule({
  name = "desktop-menu-catcher-below-bar",
  match = { namespace = "^demiarch-desktop-menu-catcher$" },
  order = 1,
})
hl.layer_rule({ name = "desktop-menu-blur", match = { namespace = "^demiarch-desktop-menu$" }, blur = true, ignore_alpha = 0.3 })
hl.layer_rule({ name = "app-launcher-blur", match = { namespace = "^demiarch-app-launcher$" }, blur = true, ignore_alpha = 0.3 })
hl.layer_rule({ name = "updater-blur", match = { namespace = "^demiarch-updater$" }, blur = true, ignore_alpha = 0.3 })
-- The bar opens and closes with a fade (layersIn/layersOut in visuals.lua). Naming the style on
-- the bar's own rule keeps it a fade if the shared layer style ever changes, so a restart
-- ("bar.sh restart", which demiarch update runs) fades the old bars out and the new ones in (#273).
hl.layer_rule({ name = "bar-blur", match = { namespace = "^(demiarch-bar(-top|-bottom)?|waybar)$" }, blur = true, ignore_alpha = 0.3, animation = "fade" })
hl.layer_rule({ name = "display-identify-overlay", match = { namespace = "^demiarch-display-identify$" }, blur = true, ignore_alpha = 0.2 })
hl.layer_rule({ name = "magic-lamp-overlay", match = { namespace = "^demiarch-magic-lamp$" }, no_anim = true, blur = false })
hl.layer_rule({
  name = "notifications-blur",
  match = { namespace = "^swaync-(control-center|notification-window)$" },
  blur = true,
  ignore_alpha = 0.3,
})

-- ── Wobbly windows ────────────────────────────────────────────────────────────────────────
-- Wobble is on (visuals.lua), but tiled windows don't wobble; only floating ones do.
hl.window_rule({ match = { float = false }, no_wobble = true })

