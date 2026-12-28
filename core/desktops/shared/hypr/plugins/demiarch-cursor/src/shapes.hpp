#pragma once

#include "palette.hpp"

#include <string_view>

namespace demiarch::cursor {

enum class ShapeKind {
    Default,
    Text,
    Pointer,
    ResizeEW,
    ResizeNS,
    ResizeNESW,
    ResizeNWSE,
    Move,
    Grab,
    Grabbing,
    Crosshair,
    NotAllowed,
    Wait,
};

struct Vec2 {
    float x = 0.0f;
    float y = 0.0f;
};

struct ShapeStyle {
    Rgba fill;
    Rgba outline;
    Vec2 hotspot; // normalized in [0, 1]
};

// Normalize Wayland wp_cursor_shape_v1 names and legacy XCursor names to ShapeKind.
ShapeKind normalize_cursor_name(std::string_view name);

// Canonical name for logging and diagnostics.
const char* shape_name(ShapeKind kind);

// Does this shape animate continuously (e.g. Wait/Progress spinner)?
bool shape_is_continuous(ShapeKind kind);

// Palette-derived fill, outline, and normalized hotspot for a shape.
ShapeStyle style_for_shape(ShapeKind kind, const Palette& palette);

// Signed distance field in normalized cursor space [-1, 1] x [-1, 1].
// Negative values are inside the cursor body, 0 is the boundary, positive is outside.
float eval_shape_sdf(ShapeKind kind, float x, float y, float spin_phase_rad = 0.0f);

// Radius of the Pointer shape's center dot in normalized cursor space.
constexpr float kPointerDotRadius = 0.16f;

// True for the Default <-> Pointer pair, which shares one outline.
bool is_default_pointer_pair(ShapeKind a, ShapeKind b);

// The shared Default/Pointer ring plus a center dot of the given radius.
// A negative radius keeps the dot hidden until it grows past the outline width.
float eval_ring_with_dot_sdf(float x, float y, float dot_radius);

} // namespace demiarch::cursor
