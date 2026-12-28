-- Wallpaper colors for Hyprland, written by matugen. visuals.lua reads this file; every
-- color of the scheme is a global named m_<color>, for visuals.lua.
  m_image = "{{image}}"
<* for name, value in colors *>
  m_{{name}} = "rgba({{value.default.hex_stripped}}ff)"
<* endfor *>
