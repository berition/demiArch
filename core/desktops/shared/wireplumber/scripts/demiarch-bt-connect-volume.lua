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
  local registered = {}

  local function register (spec)
    local hook = SimpleEventHook (spec)
    hook:register ()
    table.insert (registered, hook)
  end

  local loaded, load_err = pcall (function ()
    local cutils = require ("common-utils")
    local log = Log.open_topic ("s-demiarch-bt-volume")

    -- WirePlumber 0.5 State objects are ready to use; read them like device/state-routes.lua.
    local state = State ("default-routes")
    local state_table = state:load ()
    -- active[object.serial][route name] = time the output route became active
    local active = {}
    -- Route volumes seen in this session. The stock script writes them to disk after a delay.
    local remembered = {}
    assert (state_table ~= nil, "could not load default-routes state")

    local function now_seconds ()
      return os.time ()
    end

    local function stored_at (key)
      local value = state_table [key]
      if value then
        local ok, volumes = pcall (function ()
          local json = Json.Raw (value)
          if json and json:is_object () then
            local props = json:parse ()
            return props.channelVolumes
          end
          return nil
        end)
        -- A saved entry counts even when its volume cannot be read.
        if not ok or M.max_volume (volumes) == nil then
          return { 1.0 }
        end
        return volumes
      end
      return remembered [key]
    end

    local function stored_volumes (keys)
      for _, key in ipairs (keys) do
        local volumes = stored_at (key)
        if volumes then
          return volumes
        end
      end
      return nil
    end

    local function apply_safe_volume (device, route)
      local target = M.linear_volume (M.volume_percent)
      local channel_volumes = {}
      for _ = 1, #route.channel_volumes do
        table.insert (channel_volumes, target)
      end
      table.insert (channel_volumes, 1, "Spa:Float")

      -- Same Route param as device/apply-routes.lua; save = true makes the stock
      -- device/store-or-restore-routes hook persist it, as with a volume change from the mixer.
      local param = Pod.Object {
        "Spa:Pod:Object:Param:Route", "Route",
        index = route.index,
        device = route.device,
        props = Pod.Object {
          "Spa:Pod:Object:Param:Props", "Route",
          channelVolumes = Pod.Array (channel_volumes),
        },
        save = true,
      }
      device:set_param ("Route", param)
      return target
    end

    local function handle_device (device)
      if not device then
        return
      end
      local device_properties = device.properties
      if not device_properties then
        return
      end
      local device_name = device_properties ["device.name"]
      if not M.is_bluetooth_card (device_name) then
        return
      end
      local device_id = device_properties ["object.serial"]
      if not device_id then
        return
      end
      local set_path = device_properties ["api.bluez5.set"]
      local asha_set = set_path and set_path:match ("^/asha/(%d+)$")
      local now = now_seconds ()
      local seen = {}
      local pending = {}
      local routes = active [device_id] or {}
      active [device_id] = routes

      -- Reload to see volumes the stock script has persisted since the previous event.
      state_table = state:load ()

      for p in device:iterate_params ("Route") do
        local route = cutils.parseParam (p, "Route")
        if route and route.direction == "Output" and route.name then
          seen [route.name] = true
          local newly_active = routes [route.name] == nil
          if newly_active then
            routes [route.name] = now
          end
          route.device_name = device_name
          route.route_name = route.name
          local rprops = route.props and route.props.properties or nil
          route.channel_volumes = rprops and rprops.channelVolumes or nil

          local key = M.route_key (device_name, route.name)
          local keys = { key }
          if asha_set then
            local asha_key = "bluez_set.asha_" .. asha_set .. ":output:" .. route.name
            table.insert (keys, 1, asha_key)
            key = asha_key
          end

          local action, why = M.decide (route, stored_volumes (keys),
              routes [route.name], now)
          if action == "set" then
            table.insert (pending, { route = route, key = key })
            log:info (device, string.format ("%s: %s, setting %d%%", route.name, why,
                M.volume_percent))
          elseif not newly_active and route.available ~= "no" and route.save and
              rprops and M.max_volume (rprops.channelVolumes) ~= nil then
            -- The stock hook saves these properties after a delay; remember them until then.
            remembered [key] = rprops.channelVolumes
          end
        end
      end

      -- Forget routes that are no longer active, so the next connect opens a new window.
      for name in pairs (routes) do
        if not seen [name] then
          routes [name] = nil
        end
      end

      for _, item in ipairs (pending) do
        local target = apply_safe_volume (device, item.route)
        local volumes = {}
        for _ = 1, #item.route.channel_volumes do
          table.insert (volumes, target)
        end
        remembered [item.key] = volumes
      end
    end

    local function guarded (name, fn)
      return function (event)
        local ok, err = pcall (fn, event)
        if not ok then
          log:warning ("Bluetooth first-connect volume " .. name .. " failed: " ..
              tostring (err))
        end
      end
    end

    register {
      name = "demiarch/bt-first-connect-volume",
      after = { "device/store-or-restore-routes" },
      interests = {
        EventInterest {
          Constraint { "event.type", "=", "device-params-changed" },
          Constraint { "event.subject.param-id", "=", "Route" },
          Constraint { "device.name", "#", "bluez_card.*" },
        },
      },
      execute = guarded ("check", function (event)
        handle_device (event:get_subject ())
      end),
    }

    register {
      name = "demiarch/bt-first-connect-volume-removed",
      interests = {
        EventInterest {
          Constraint { "event.type", "=", "device-removed" },
        },
      },
      execute = guarded ("cleanup", function (event)
        -- As in lib/device-info-cache.lua: the removed device may already be destroyed.
        local props = event:get_properties ()
        local device_id = props ["object.serial"]
        if device_id then
          active [device_id] = nil
        end
      end),
    }

    log:notice ("registered demiarch/bt-first-connect-volume")
  end)

  if not loaded then
    for _, hook in ipairs (registered) do
      pcall (function () hook:remove () end)
    end
    Log.warning ("Bluetooth first-connect volume disabled: " .. tostring (load_err))
  end
end

return M
