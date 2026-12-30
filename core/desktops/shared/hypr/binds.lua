-- Key bindings both desktops share. mode.lua adds the ones that differ.
-- The Windows key is Super. Super+/ lists every key in a window.

local home = os.getenv("HOME") or ""
local hypr = home .. "/.config/hypr/"
local term = "ghostty"
-- The browser, terminal and file manager chosen in the installer (#596) open through
-- app-open.sh. A category without a saved choice keeps its original command.
-- Shared with mode-common.lua, which binds the file manager key.
function demiarch_chosen_app(category, default, suffix)
  suffix = suffix or ""
  local file = io.open(home .. "/.local/state/demiarch/app-choices", "r")
  if file then
    local ok, content = pcall(file.read, file, "*a")
    file:close()
    local choice = nil
    if ok and content then
      for line in content:gmatch("[^\r\n]+") do
        local key, value = line:match("^([^=]+)=(.*)$")
        if key == category then choice = value end
      end
    end
    local defaults = { browser = "brave-origin", terminal = "ghostty", files = "nautilus" }
    if choice ~= nil and choice ~= "" and choice ~= defaults[category] then
      return hypr .. "app-open.sh --keybind " .. category .. suffix
    end
  end
  return default .. suffix
end

-- Apps (the default keys, mapped to the apps demiArch installs)
hl.bind("SUPER + SPACE", hl.dsp.exec_cmd(hypr .. "launcher.sh"))
hl.bind("SUPER + CTRL + SPACE", hl.dsp.exec_cmd(hypr .. "settings.sh"))
-- Optional local AI assistant (#610): bound only when it is turned on.
do
  local config = os.getenv("XDG_CONFIG_HOME")
  if config == nil or config == "" then config = home .. "/.config" end
  local f = io.open(config .. "/demiarch/local-assistant", "r")
  if f then
    f:close()
    -- Start the assistant from the same toolbox as this file, without another config link.
    local command = [[python3 -B "$(dirname -- "$(readlink -f -- "$HOME/.config/hypr/binds.lua")")/assistant.py"]]
    hl.bind("SUPER + SHIFT + SPACE", hl.dsp.exec_cmd(command))
  end
end
hl.bind("SUPER + T", hl.dsp.exec_cmd(demiarch_chosen_app("terminal", term)))
hl.bind("SUPER + Return", hl.dsp.exec_cmd(demiarch_chosen_app("terminal", term)))
hl.bind("SUPER + W", hl.dsp.exec_cmd(demiarch_chosen_app("browser", "brave-origin --new-window")))
-- Super+A cycles the audio output devices; Super+Alt+A opens the Sound panel (#385).
hl.bind("SUPER + A", hl.dsp.exec_cmd(hypr .. "sound.sh cycle-output"))
hl.bind("SUPER + ALT + A", hl.dsp.exec_cmd(hypr .. "sound.sh"))
hl.bind("SUPER + N", hl.dsp.exec_cmd("swaync-client -t -sw"))
hl.bind("SUPER + B", hl.dsp.exec_cmd(demiarch_chosen_app("browser", "brave-origin --new-window")))
hl.bind("SUPER + SHIFT + B", hl.dsp.exec_cmd(hypr .. "bar.sh toggle"))
hl.bind("SUPER + G", hl.dsp.exec_cmd("grok-bot"))
hl.bind("SUPER + slash", hl.dsp.exec_cmd(demiarch_chosen_app("terminal", term, " --class=org.demiarch.float -e less " .. hypr .. "cheatsheet.txt")))
hl.bind("SUPER + Escape", hl.dsp.exec_cmd(hypr .. "power.sh"))

-- Windows
hl.bind("SUPER + Q", hl.dsp.window.close())
hl.bind("ALT + F4", hl.dsp.window.close())
hl.bind("SUPER + F", hl.dsp.window.fullscreen({ action = "toggle" }))
hl.bind("SUPER + mouse:272", hl.dsp.window.drag(), { mouse = true })
hl.bind("SUPER + mouse:273", hl.dsp.window.resize(), { mouse = true })

-- Workspaces: Super+1..0 switch. Super+Shift+number (or Super+F1..F10) moves
-- the window there.
for i = 1, 10 do
  local key = i % 10
  hl.bind("SUPER + " .. key, hl.dsp.focus({ workspace = i }))
  hl.bind("SUPER + SHIFT + " .. key, hl.dsp.window.move({ workspace = i }))
  hl.bind("SUPER + F" .. i, hl.dsp.window.move({ workspace = i }))
end

-- Screenshots: drag to choose an area. Saved to Pictures/Screenshots and copied.
hl.bind("Print", hl.dsp.exec_cmd(hypr .. "screenshot.sh"))
hl.bind("SUPER + SHIFT + S", hl.dsp.exec_cmd(hypr .. "screenshot.sh"))
hl.bind("SUPER + ALT + S", hl.dsp.exec_cmd(hypr .. "screenshot.sh"))

-- Wallpaper (Super+Alt+B): the next one from ~/Pictures/Wallpapers, and the
-- desktop recolors to match. Super+Alt+C takes the colors from what is on the screen.
hl.bind("SUPER + ALT + B", hl.dsp.exec_cmd(hypr .. "wallpaper.sh next"))
hl.bind("SUPER + ALT + C", hl.dsp.exec_cmd(hypr .. "wallpaper.sh screen"))

-- Sound, brightness and media keys work even on the lock screen.
local held = { locked = true, repeating = true }
hl.bind("XF86AudioRaiseVolume", hl.dsp.exec_cmd("wpctl set-volume -l 1 @DEFAULT_AUDIO_SINK@ 5%+"), held)
hl.bind("XF86AudioLowerVolume", hl.dsp.exec_cmd("wpctl set-volume @DEFAULT_AUDIO_SINK@ 5%-"), held)
hl.bind("XF86AudioMute", hl.dsp.exec_cmd("wpctl set-mute @DEFAULT_AUDIO_SINK@ toggle"), { locked = true })
hl.bind("XF86AudioMicMute", hl.dsp.exec_cmd("wpctl set-mute @DEFAULT_AUDIO_SOURCE@ toggle"), { locked = true })
hl.bind("XF86MonBrightnessUp", hl.dsp.exec_cmd("brightnessctl set 5%+"), held)
hl.bind("XF86MonBrightnessDown", hl.dsp.exec_cmd("brightnessctl set 5%-"), held)
hl.bind("XF86AudioNext", hl.dsp.exec_cmd("playerctl next"), { locked = true })
hl.bind("XF86AudioPrev", hl.dsp.exec_cmd("playerctl previous"), { locked = true })
hl.bind("XF86AudioPlay", hl.dsp.exec_cmd("playerctl play-pause"), { locked = true })
hl.bind("XF86AudioPause", hl.dsp.exec_cmd("playerctl play-pause"), { locked = true })

-- Cursor zoom: Super + scroll wheel zooms around the pointer. The pointer slows
-- down as it zooms in, so it stays as easy to aim, and is back to normal (input.lua's
-- sensitivity 0) at no zoom.
local function zoom(factor)
  local now = hl.get_config("cursor.zoom_factor") or 1.0
  local level = math.max(1.0, math.min(now * factor, 10.0))
  local sensitivity = level <= 1.001 and 0.0 or math.max((1.0 / level) - 1.0, -0.95)
  hl.config({ cursor = { zoom_factor = level }, input = { sensitivity = sensitivity } })
end
hl.bind("SUPER + mouse_up", function() zoom(1.1) end, { description = "Zoom in" })
hl.bind("SUPER + mouse_down", function() zoom(0.9) end, { description = "Zoom out" })
