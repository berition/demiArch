#include "morph.hpp"

#include <algorithm>
#include <cmath>

namespace demiarch::cursor {

namespace {
constexpr float kPi = 3.14159265358979323846f;
constexpr double kSpinPeriodMs = 900.0;
} // namespace

float ease_out_cubic(float t) {
    t = std::clamp(t, 0.0f, 1.0f);
    float inv = 1.0f - t;
    return 1.0f - inv * inv * inv;
}

MorphStyle parse_morph_style(std::string_view name) {
    return name == "blend" ? MorphStyle::Blend : MorphStyle::Parametric;
}

const char* morph_style_name(MorphStyle style) {
    return style == MorphStyle::Blend ? "blend" : "parametric";
}

MorphController::MorphController(double duration_ms)
    : m_duration_ms(std::max(0.0, duration_ms)) {}

void MorphController::set_duration_ms(double duration_ms) {
    m_duration_ms = std::max(0.0, duration_ms);
}

void MorphController::set_shape_name(std::string_view name, double now_ms) {
    set_shape(normalize_cursor_name(name), now_ms);
}

void MorphController::set_shape(ShapeKind kind, double now_ms) {
    const bool returning_from_custom = m_custom_surface;
    m_custom_surface = false;

    if (!m_initialized) {
        m_from = kind;
        m_to = kind;
        m_start_ms = now_ms;
        m_spin_origin_ms = now_ms;
        m_morphing = false;
        m_initialized = true;
        return;
    }

    if (kind == m_to && !returning_from_custom)
        return;

    if (m_duration_ms <= 0.0 || returning_from_custom) {
        m_from = kind;
        m_to = kind;
        m_start_ms = now_ms;
        if (shape_is_continuous(kind))
            m_spin_origin_ms = now_ms;
        m_morphing = false;
        return;
    }

    // If a morph is already in flight, pick the closer endpoint so rapid hovers feel crisp.
    if (m_morphing) {
        double elapsed = std::max(0.0, now_ms - m_start_ms);
        float p = static_cast<float>(std::clamp(elapsed / m_duration_ms, 0.0, 1.0));
        m_from = (p >= 0.5f) ? m_to : m_from;
    } else {
        m_from = m_to;
    }

    m_to = kind;
    m_start_ms = now_ms;
    if (shape_is_continuous(kind))
        m_spin_origin_ms = now_ms;
    m_morphing = (m_from != m_to);
}

void MorphController::set_custom_surface(bool active) {
    m_custom_surface = active;
    if (active)
        m_morphing = false;
}

MorphFrame MorphController::sample(double now_ms) {
    MorphFrame frame{};
    frame.from = m_from;
    frame.to = m_to;
    frame.custom_surface = m_custom_surface;
    frame.style = m_style;

    if (m_custom_surface) {
        frame.raw_progress = 1.0f;
        frame.eased_progress = 1.0f;
        frame.scale_pulse = 1.0f;
        frame.animating = false;
        return frame;
    }

    if (!m_morphing || m_duration_ms <= 0.0) {
        frame.raw_progress = 1.0f;
        frame.eased_progress = 1.0f;
        frame.scale_pulse = 1.0f;
    } else {
        double elapsed = std::max(0.0, now_ms - m_start_ms);
        float raw = static_cast<float>(std::clamp(elapsed / m_duration_ms, 0.0, 1.0));
        frame.raw_progress = raw;
        frame.eased_progress = ease_out_cubic(raw);
        // Default and Pointer share one outline, so only the color and dot change.
        frame.scale_pulse = is_default_pointer_pair(m_from, m_to) ? 1.0f : 1.0f + 0.055f * std::sin(kPi * raw);
        if (raw >= 1.0f) {
            m_from = m_to;
            m_morphing = false;
            frame.from = m_to;
            frame.scale_pulse = 1.0f;
        }
    }

    const bool continuous = shape_is_continuous(m_to) || shape_is_continuous(m_from);
    if (continuous) {
        double spin_elapsed = std::max(0.0, now_ms - m_spin_origin_ms);
        double turns = std::fmod(spin_elapsed / kSpinPeriodMs, 1.0);
        frame.spin_phase_rad = static_cast<float>(turns * 2.0 * kPi);
    }

    frame.animating = m_morphing || shape_is_continuous(m_to);
    return frame;
}

} // namespace demiarch::cursor
