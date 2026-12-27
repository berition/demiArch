#include "scaling.hpp"

#include <algorithm>
#include <cmath>

namespace demiarch::cursor {

namespace {
bool valid_scale(float s) {
    return std::isfinite(s) && s > 0.0f;
}
} // namespace

float sanitize_display_scale(float scale) {
    if (!valid_scale(scale))
        return 1.0f;
    return std::clamp(scale, kMinDisplayScale, kMaxDisplayScale);
}

float select_display_scale(float active_scale, const std::vector<float>& connected_scales) {
    if (valid_scale(active_scale))
        return sanitize_display_scale(active_scale);
    float highest = 0.0f;
    for (float s : connected_scales) {
        if (valid_scale(s))
            highest = std::max(highest, s);
    }
    return sanitize_display_scale(highest);
}

int compositor_cursor_size(float scaled_size, const std::vector<float>& connected_scales) {
    if (!std::isfinite(scaled_size) || scaled_size <= 0.0f)
        return kDefaultLogicalSize;
    float highest = 1.0f;
    for (float s : connected_scales) {
        if (valid_scale(s))
            highest = std::max(highest, s);
    }
    return std::clamp(static_cast<int>(std::lround(scaled_size / highest)), kMinLogicalSize, kMaxLogicalSize);
}

int resolve_logical_size(int configured, int compositor_size) {
    if (configured > 0)
        return std::clamp(configured, kMinLogicalSize, kMaxLogicalSize);
    const bool compositor_default = compositor_size <= 0 || compositor_size == kHyprlandDefaultCursorSize;
    const int size = compositor_default ? kDefaultLogicalSize : compositor_size;
    return std::clamp(size, kMinLogicalSize, kMaxLogicalSize);
}

CursorMetrics compute_cursor_metrics(int logical_size, float display_scale) {
    CursorMetrics m{};
    m.logical_size  = std::clamp(logical_size, kMinLogicalSize, kMaxLogicalSize);
    m.display_scale = sanitize_display_scale(display_scale);
    m.pixel_size    = std::max(1, static_cast<int>(std::lround(static_cast<float>(m.logical_size) * m.display_scale)));
    m.buffer_scale  = static_cast<float>(m.pixel_size) / static_cast<float>(m.logical_size);
    return m;
}

Vec2 logical_hotspot(float pixel_x, float pixel_y, const CursorMetrics& metrics) {
    const float s = metrics.buffer_scale > 0.0f ? metrics.buffer_scale : 1.0f;
    return Vec2{pixel_x / s, pixel_y / s};
}

bool CursorMetricsTracker::update(const CursorMetrics& metrics) {
    if (m_valid && metrics == m_current)
        return false;
    m_current = metrics;
    m_valid = true;
    return true;
}

} // namespace demiarch::cursor
