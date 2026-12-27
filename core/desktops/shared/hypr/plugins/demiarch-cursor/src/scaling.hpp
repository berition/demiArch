#pragma once

#include "shapes.hpp"

#include <vector>

namespace demiarch::cursor {

constexpr int   kMinLogicalSize = 12;
constexpr int   kMaxLogicalSize = 128;
constexpr int   kDefaultLogicalSize = 32;
// Hyprland's own default cursor size, which demiArch also ships (HYPRCURSOR_SIZE).
constexpr int   kHyprlandDefaultCursorSize = 24;
constexpr float kMinDisplayScale = 0.5f;
constexpr float kMaxDisplayScale = 4.0f;

// Cursor buffer geometry for one display scale.
// Hyprland shows a cursor buffer at logical size = buffer pixels / buffer_scale,
// and expects the hotspot in logical pixels.
struct CursorMetrics {
    int   logical_size  = kDefaultLogicalSize;
    int   pixel_size    = kDefaultLogicalSize;
    float display_scale = 1.0f; // scale of the display the buffer is rendered for
    float buffer_scale  = 1.0f; // pixel_size / logical_size

    bool operator==(const CursorMetrics&) const = default;
};

// Clamp a display scale to the supported range; invalid values fall back to 1.
float sanitize_display_scale(float scale);

// Scale of the display under the pointer, or the highest connected display scale
// when that display is unknown, or 1 when no display is connected.
float select_display_scale(float active_scale, const std::vector<float>& connected_scales);

// Recover Hyprland's configured cursor size from CCursorManager::getScaledSize(),
// which is that size times the highest connected display scale (at least 1).
int compositor_cursor_size(float scaled_size, const std::vector<float>& connected_scales);

// configured > 0 is used as is. configured <= 0 (auto) uses the larger default logical
// size while the compositor cursor size is Hyprland's default (or unknown), and follows
// the compositor cursor size once that has been changed from its default.
int resolve_logical_size(int configured, int compositor_size);

CursorMetrics compute_cursor_metrics(int logical_size, float display_scale);

// Convert a hotspot in buffer pixels to the logical hotspot Hyprland expects.
Vec2 logical_hotspot(float pixel_x, float pixel_y, const CursorMetrics& metrics);

// Remembers the metrics of the buffer on screen so live display changes only
// re-render when the geometry actually changed.
class CursorMetricsTracker {
  public:
    // Returns true when metrics differ from the last recorded ones, and records them.
    bool update(const CursorMetrics& metrics);
    const CursorMetrics& current() const { return m_current; }
    bool valid() const { return m_valid; }

  private:
    CursorMetrics m_current{};
    bool          m_valid = false;
};

} // namespace demiarch::cursor
