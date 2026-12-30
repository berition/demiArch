-- ──────────────────────────────────────────────────────────────────────────────────────────────
-- Bluetooth: start a Bluetooth audio output that has no saved volume at a safe level
-- (follow-up to #637).
--
-- With AVRCP absolute volume, a Bluetooth headset can report its own volume when it connects.
-- On a first connect after pairing there is no saved route volume yet, and a headset that
-- reports the maximum (127/127) leaves the output at 100%. This script watches Bluetooth
-- cards (bluez_card.*) for a short window after an output route becomes active. If the route
-- has no saved volume in WirePlumber's default-routes state and the output is at 100%, it sets
-- the output to DEMIARCH_BT_FIRST_CONNECT_VOLUME (50% on the cubic scale that wpctl shows) and
-- saves that as the route volume, so later connects restore it.
--
-- Routes with a saved volume are never changed, and neither are wired or other non-Bluetooth
-- devices, input routes, or anything outside the window. Hardware volume (the headset's own
-- volume buttons) stays enabled.
--
-- demiArch links this script to ~/.local/share/wireplumber/scripts/ and loads it with
-- 80-demiarch-bt-connect-volume.conf in ~/.config/wireplumber/wireplumber.conf.d/.
-- ──────────────────────────────────────────────────────────────────────────────────────────────

-- The one place that sets the first-connect volume, in percent on the cubic scale.
DEMIARCH_BT_FIRST_CONNECT_VOLUME = 50
-- How long after an output route becomes active the check applies, in seconds.
DEMIARCH_BT_FIRST_CONNECT_WINDOW = 3

local M = {}
M.volume_percent = DEMIARCH_BT_FIRST_CONNECT_VOLUME
M.window_seconds = DEMIARCH_BT_FIRST_CONNECT_WINDOW

-- Linear channel volume for a cubic-scale percentage (wpctl shows the cube root).
function M.linear_volume (percent)
  local cubic = percent / 100
  return cubic * cubic * cubic
end

function M.is_bluetooth_card (name)
  return type (name) == "string" and name:sub (1, 11) == "bluez_card."
end

function M.route_key (device_name, route_name)
  return device_name .. ":output:" .. route_name
end

-- Highest channel volume, or nil when there is none.
function M.max_volume (volumes)
  if type (volumes) ~= "table" or #volumes == 0 then
    return nil
  end
  local top = nil
  for i = 1, #volumes do
    local v = tonumber (volumes[i])
    if v and (top == nil or v > top) then
      top = v
    end
  end
  return top
end

-- Decide what to do with one active output route.
--   route: { device_name, route_name, direction, channel_volumes }
--   stored: the saved channelVolumes for this route, or nil when none is saved
--   window_start: time the route became active, or nil when it is not tracked
--   now: current time in seconds
-- Returns "set" when the safe volume should be applied, otherwise "ignore", plus a reason.
function M.decide (route, stored, window_start, now)
  if not M.is_bluetooth_card (route.device_name) then
    return "ignore", "not a Bluetooth card"
  end
  if route.direction ~= "Output" then
    return "ignore", "not an output route"
  end
  if M.max_volume (stored) ~= nil then
    return "ignore", "route volume already saved"
  end
  if window_start == nil or now - window_start > M.window_seconds then
    return "ignore", "outside the connect window"
  end
  local current = M.max_volume (route.channel_volumes)
  if current == nil or current < 0.999 then
    return "ignore", "output is not at 100%"
  end
  return "set", "no saved volume and output at 100% after connect"
end

-- ── WirePlumber hooks (only when loaded by WirePlumber) ──
if type (SimpleEventHook) ~= "nil" then
  local cutils = require ("common-utils")
  local log = Log.open_topic ("s-demiarch-bt-volume")

  local state = nil
  -- active_since[device_name][route_name] = time the output route became active
  local active_since = {}
  -- was_active[device_name][route_name] = true while the route is active
  local was_active = {}

  local function now_seconds ()
    return os.time ()
  end

  local function stored_volumes (device_name, route_name)
    -- Until the state is open, treat the route as saved so nothing is changed.
    if not state then
      return { 1.0 }
    end
    local value = state:load ()[M.route_key (device_name, route_name)]
    if not value then
      return nil
    end
    local ok, parsed = pcall (function () return Json.Raw (value):parse () end)
    -- A saved entry counts even when its volume cannot be read.
    if not ok or type (parsed) ~= "table" or M.max_volume (parsed.channelVolumes) == nil then
      return { 1.0 }
    end
    return parsed.channelVolumes
  end

  local function apply_safe_volume (device, route)
    local target = M.linear_volume (M.volume_percent)
    local channels = #route.channel_volumes
    local list = { "Spa:Float" }
    for i = 1, channels do
      list[#list + 1] = target
    end
    local volumes = Pod.Array (list)
    local param = Pod.Object {
      "Spa:Pod:Object:Param:Route", "Route",
      index = route.index,
      device = route.device,
      props = Pod.Object {
        "Spa:Pod:Object:Param:Props", "Route",
        channelVolumes = volumes,
      },
      save = true,
    }
    device:set_param ("Route", param)
  end

  local function handle_device (device)
    local device_name = device.properties["device.name"]
    if not M.is_bluetooth_card (device_name) then
      return
    end
    local now = now_seconds ()
    local seen = {}
    local pending = {}

    for p in device:iterate_params ("Route") do
      local route = cutils.parseParam (p, "Route")
      if route and route.direction == "Output" and route.name then
        seen[route.name] = true
        local since = active_since[device_name] or {}
        active_since[device_name] = since
        local active = was_active[device_name] or {}
        was_active[device_name] = active
        if not active[route.name] then
          active[route.name] = true
          since[route.name] = now
        end
        route.device_name = device_name
        route.route_name = route.name
        local rprops = route.props and route.props.properties or nil
        route.channel_volumes = rprops and rprops.channelVolumes or nil
        local action, why = M.decide (route, stored_volumes (device_name, route.name),
            since[route.name], now)
        if action == "set" then
          table.insert (pending, route)
          log:info (device, string.format ("%s: %s, setting %d%%", route.name, why,
              M.volume_percent))
        end
      end
    end

    -- Forget routes that are no longer active, so the next connect opens a new window.
    if was_active[device_name] then
      for name in pairs (was_active[device_name]) do
        if not seen[name] then
          was_active[device_name][name] = nil
          active_since[device_name][name] = nil
        end
      end
    end

    for _, route in ipairs (pending) do
      apply_safe_volume (device, route)
    end
  end

  SimpleEventHook {
    name = "demiarch/bt-first-connect-volume",
    after = { "device/store-or-restore-routes" },
    interests = {
      EventInterest {
        Constraint { "event.type", "=", "device-params-changed" },
        Constraint { "event.subject.param-id", "=", "Route" },
        Constraint { "device.name", "#", "bluez_card.*" },
      },
    },
    execute = function (event)
      local device = event:get_subject ()
      local ok, err = pcall (handle_device, device)
      if not ok then
        log:warning ("Bluetooth first-connect volume check failed: " .. tostring (err))
      end
    end,
  }:register ()

  SimpleEventHook {
    name = "demiarch/bt-first-connect-volume-removed",
    interests = {
      EventInterest {
        Constraint { "event.type", "=", "device-removed" },
      },
    },
    execute = function (event)
      local device = event:get_subject ()
      local device_name = device.properties["device.name"]
      if device_name then
        active_since[device_name] = nil
        was_active[device_name] = nil
      end
    end,
  }:register ()

  state = State ("default-routes")
  state:activate (Features.ALL, function (_, e)
    if e then
      log:warning ("failed to open default-routes state: " .. tostring (e))
      state = nil
    end
  end)
end

return M
