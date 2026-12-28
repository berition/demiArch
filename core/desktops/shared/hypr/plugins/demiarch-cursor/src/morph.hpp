#pragma once

#include "shapes.hpp"

#include <string_view>

namespace demiarch::cursor {

// How built-in shapes move between each other (#551).
enum class MorphStyle {
    Parametric, // ring-based shapes deform continuously as one connected shape
    Blend,      // linear blend of the two distance fields
};

// "parametric" or "blend"; anything else falls back to Parametric.
MorphStyle parse_morph_style(std::string_view name);
const char* morph_style_name(MorphStyle style);

struct MorphFrame {
    ShapeKind from           = ShapeKind::Default;
    ShapeKind to             = ShapeKind::Default;
    float     raw_progress   = 1.0f; // [0, 1]
    float     eased_progress = 1.0f; // [0, 1]
    float     scale_pulse    = 1.0f; // subtle tactile pulse during morph, 1.0 at endpoints
    float     spin_phase_rad = 0.0f; // continuous phase for Wait/Progress
    bool      animating      = false;
    bool      custom_surface = false;
    MorphStyle style         = MorphStyle::Parametric;
};

// Smooth ease-out cubic curve in [0, 1].
float ease_out_cubic(float t);

class MorphController {
  public:
    explicit MorphController(double duration_ms = 330.0);

    void set_duration_ms(double duration_ms);
    double duration_ms() const { return m_duration_ms; }

    void set_style(MorphStyle style) { m_style = style; }
    MorphStyle style() const { return m_style; }

    // Request transition to a named Wayland/XCursor shape.
    // Also clears custom_surface fallback state.
    void set_shape_name(std::string_view name, double now_ms);
    void set_shape(ShapeKind kind, double now_ms);

    // Notify when an app provides (true) or clears (false) a custom bitmap cursor surface.
    void set_custom_surface(bool active);
    bool is_custom_surface() const { return m_custom_surface; }

    ShapeKind target_shape() const { return m_to; }

    // Evaluate the current morph frame at timestamp now_ms.
    MorphFrame sample(double now_ms);

  private:
    double    m_duration_ms    = 330.0;
    MorphStyle m_style         = MorphStyle::Parametric;
    ShapeKind m_from           = ShapeKind::Default;
    ShapeKind m_to             = ShapeKind::Default;
    double    m_start_ms       = 0.0;
    double    m_spin_origin_ms = 0.0;
    bool      m_morphing       = false;
    bool      m_custom_surface = false;
    bool      m_initialized    = false;
};

} // namespace demiarch::cursor
