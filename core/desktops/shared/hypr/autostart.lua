-- Autostart: session variables, then what starts once the session is up.

hl.env("XDG_CURRENT_DESKTOP", "Hyprland")
hl.env("XDG_SESSION_DESKTOP", "Hyprland")
hl.env("XDG_SESSION_TYPE", "wayland")
hl.env("GDK_BACKEND", "wayland,x11")
hl.env("QT_QPA_PLATFORM", "wayland;xcb")
hl.env("ELECTRON_OZONE_PLATFORM_HINT", "auto")
hl.env("XDG_MENU_PREFIX", "gnome-")
-- Global app menu (#16): appmenu-gtk-module hands a GTK 2/3 app's menu bar to
-- com.canonical.AppMenu.Registrar (appmenu.py), but only where the desktop supports it: on
-- X11, or on a Wayland compositor that exposes GNOME's gtk_shell1 or KDE's
-- org_kde_kwin_appmenu. Hyprland exposes neither, so on Hyprland this only reaches GTK 2/3
-- apps running under XWayland. Native Wayland GTK 3, GTK 4 and libadwaita apps do not export
-- a global menu here; the top left pill then shows dA and the active window title.
hl.env("GTK_MODULES", "appmenu-gtk-module")

local home = os.getenv("HOME") or ""

-- Desktop right-click beside windows (#548): an unmodified right-click on visible empty
-- desktop that Hyprland still counts as a window (the layout slot beside a single tiled
-- window, the border grab area in the outer gaps) opens the desktop menu at the pointer.
-- Bound when the config loads, so it is set again on every reload.
pcall(require, "desktop-context-menu-trigger")

hl.on("hyprland.start", function()
  -- The loading screen first, so the login is never a bare desktop being built. It ends when
  -- the desktop is up, on a key or click, or after 15 seconds (loading.sh, off to disable).
  hl.exec_cmd(home .. "/.config/hypr/loading.sh start")
  hl.exec_cmd("systemctl --user import-environment WAYLAND_DISPLAY XDG_CURRENT_DESKTOP HYPRLAND_INSTANCE_SIGNATURE")
  -- XWayland DPI from the monitor scale, so Steam and other XWayland apps scale (#110, xdpi.sh).
  hl.exec_cmd(home .. "/.config/hypr/xdpi.sh")
  -- Re-apply saved per-hardware-set monitor profiles on hotplug (#289, displays.py).
  hl.exec_cmd(home .. "/.config/hypr/display.sh hotplug watch")
  -- Sound. The sockets are also enabled for the account; this covers the first login.
  hl.exec_cmd("systemctl --user start pipewire.socket pipewire-pulse.socket wireplumber.service")
  -- Sound outputs (#605): restore the saved output or prefer HDMI when analog has nothing
  -- connected, then follow card changes (HDMI standby or input change) for the session.
  hl.exec_cmd(home .. "/.config/hypr/sound.sh watch")
  -- Dark GTK programs.
  hl.exec_cmd("gsettings set org.gnome.desktop.interface color-scheme prefer-dark")
  hl.exec_cmd("gsettings set org.gnome.desktop.interface gtk-theme Adwaita-dark")
  -- GTK programs use the same cursor as Hyprland (see visuals.lua).
  -- Cursor theme chosen in Settings -> Cursor (#516). apply writes the saved theme and size to
  -- gsettings, or Adwaita 24 by default, so separate Adwaita defaults here could race with it.
  hl.exec_cmd(home .. "/.config/hypr/cursor.sh apply")
  -- Optional cursor trails (#568): off by default, and stopped under Reduced Effects.
  do
    local cfg = os.getenv("XDG_CONFIG_HOME")
    if cfg == nil or cfg:sub(1, 1) ~= "/" then cfg = home .. "/.config" end
    local function enabled(name)
      local f = io.open(cfg .. "/demiarch/" .. name, "r")
      if f == nil then return false end
      local text = f:read("*a")
      f:close()
      return type(text) == "string" and text:match('"enabled"%s*:%s*true') ~= nil
    end
    if enabled("cursor-trails.json") and not enabled("reduced-effects.json") then
      local root = os.getenv("DEMIARCH_ROOT")
      local candidates = {}
      if root ~= nil and root:sub(1, 1) == "/" then
        candidates[#candidates + 1] = root .. "/desktops/shared/hypr/cursor_trails_daemon.py"
      end
      candidates[#candidates + 1] = home .. "/.config/hypr/cursor_trails_daemon.py"
      candidates[#candidates + 1] = "/usr/local/lib/demiarch/desktops/shared/hypr/cursor_trails_daemon.py"
      local started = false
      for _, path in ipairs(candidates) do
        local f = io.open(path, "r")
        if f ~= nil then
          f:close()
          local quote = string.char(39)
          local escaped = quote .. (path:gsub(quote, function() return quote .. string.char(92) .. quote .. quote end)) .. quote
          hl.exec_cmd("python3 -B " .. escaped)
          started = true
          break
        end
      end
      if not started then
        hl.exec_cmd("demiarch cursor-trails daemon")
      end
    end
  end
  hl.exec_cmd("hyprpolkitagent")
  -- swaync with the saved notification position (#287, notifications.sh).
  hl.exec_cmd(home .. "/.config/hypr/notifications.sh start")
  -- Config errors as swaync notifications: checks once now and after every reload (#186).
  hl.exec_cmd(home .. "/.config/hypr/config-errors.sh watch")
  -- Move notifications clear of a panel open in their corner (#384, notification-clearance.py).
  hl.exec_cmd("python3 " .. home .. "/.config/hypr/notification-clearance.py watch")
  -- Desktop right-click menu (#502): a transparent BOTTOM layer catcher per monitor opens
  -- Wallpaper, Displays, Settings and Advanced on a right-click on empty desktop space.
  hl.exec_cmd("python3 " .. home .. "/.config/hypr/desktop-context-menu.py daemon")
  -- Global app menu registrar and Hyprland watcher, before the bar reads its menu slots.
  hl.exec_cmd(home .. "/.config/waybar/appmenu.py daemon")
  hl.exec_cmd(home .. "/.config/hypr/bar.sh start")
  -- Pre-warm the resident app launcher daemon, so the first open of the drawer is instant
  -- (launcher.sh --daemon; does nothing when the daemon is already running).
  hl.exec_cmd(home .. "/.config/hypr/launcher.sh --daemon")
  -- Pre-warm the resident native GTK menu daemon, so the first open of the Power, Settings
  -- and submenu menus is instant (demiarch_menu.py daemon; exits quietly when already running).
  hl.exec_cmd("python3 " .. home .. "/.config/hypr/demiarch_menu.py daemon")
  hl.exec_cmd("nm-applet --indicator")
  hl.exec_cmd(home .. "/.config/hypr/screensaver.sh idle")
  -- Wallpaper and its colors (matugen), then the plugins: loads the ones built for this Hyprland,
  -- skips and notifies about stale ones, never builds and never waits.
  hl.exec_cmd(home .. "/.config/hypr/wallpaper.sh start")
  -- First login after a fresh install: finish the icon theme and the Hyprland plugins, then load
  -- the plugins. Later logins only load the plugins (first-login.sh, #144).
  hl.exec_cmd(home .. "/.config/hypr/first-login.sh start")
  -- User startup apps, each on the workspace chosen in Startup settings (demiArch #162).
  hl.exec_cmd(home .. "/.config/hypr/startup.sh apply --login")
end)
