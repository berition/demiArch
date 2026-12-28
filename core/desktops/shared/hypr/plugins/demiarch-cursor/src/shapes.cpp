#include "shapes.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <string>

namespace demiarch::cursor {

namespace {

constexpr float kPi = 3.14159265358979323846f;

float sd_circle(float x, float y, float r) {
    return std::hypot(x, y) - r;
}

float sd_ring(float x, float y, float r, float half_w) {
    return std::abs(std::hypot(x, y) - r) - half_w;
}

float sd_box(float x, float y, float bx, float by) {
    float dx = std::abs(x) - bx;
    float dy = std::abs(y) - by;
    float out = std::hypot(std::max(dx, 0.0f), std::max(dy, 0.0f));
    float in = std::min(std::max(dx, dy), 0.0f);
    return out + in;
}

float sd_rounded_box(float x, float y, float bx, float by, float r) {
    return sd_box(x, y, bx - r, by - r) - r;
}

float sd_segment(float px, float py, float ax, float ay, float bx, float by) {
    float pax = px - ax, pay = py - ay;
    float bax = bx - ax, bay = by - ay;
    float denom = bax * bax + bay * bay;
    float h = (denom > 1e-8f) ? std::clamp((pax * bax + pay * bay) / denom, 0.0f, 1.0f) : 0.0f;
    return std::hypot(pax - bax * h, pay - bay * h);
}

float sd_capsule(float px, float py, float ax, float ay, float bx, float by, float r) {
    return sd_segment(px, py, ax, ay, bx, by) - r;
}

float smin(float a, float b, float k) {
    if (k <= 0.0f) return std::min(a, b);
    float h = std::max(k - std::abs(a - b), 0.0f) / k;
    return std::min(a, b) - h * h * k * 0.25f;
}

constexpr float kRingRadius = 0.46f;
constexpr float kRingHalfWidth = 0.088f;

float sd_pointer_ring(float x, float y) {
    return sd_ring(x, y, kRingRadius, kRingHalfWidth);
}

// Open rounded circular arc centered at origin, sweeping [-half_angle, +half_angle] around center_angle.
float sd_arc(float x, float y, float radius, float half_w, float center_angle, float half_angle) {
    float c = std::cos(-center_angle);
    float s = std::sin(-center_angle);
    float rx = x * c - y * s;
    float ry = std::abs(x * s + y * c);

    float ang = std::atan2(ry, rx);
    if (ang <= half_angle) {
        return std::abs(std::hypot(rx, ry) - radius) - half_w;
    }
    float ex = radius * std::cos(half_angle);
    float ey = radius * std::sin(half_angle);
    return std::hypot(rx - ex, ry - ey) - half_w;
}


// Vertical capsule (stadium) centered at the origin: segment half-length a, radius r.
float sd_capsule_v(float x, float y, float a, float r) {
    const float dy = y - std::clamp(y, -a, a);
    return std::hypot(x, dy) - r;
}

// Signed distance to a vertical vesica piscis (lens) centered at the origin:
// the intersection of two circles of radius r whose centers sit at (-d, 0) and (d, 0).
// The boundary is two circular arcs that meet at crisp pointed tips at (0, +/-sqrt(r*r - d*d)).
float sd_vesica_v(float x, float y, float r, float d) {
    x = std::abs(x);
    y = std::abs(y);
    const float b = std::sqrt(std::max(r * r - d * d, 0.0f));
    return ((y - b) * d > x * b) ? std::hypot(x, y - b) : std::hypot(x + d, y) - r;
}

// Hollow vertical vesica ring with smoothly rounded tips (#526).
// Both the outer silhouette and the hollow cutout are outward offsets of a smaller vesica.
// Offsetting a vesica outward turns each sharp tip into a circular cap of the offset radius
// and turns each side arc into a concentric arc of radius increased by the same amount, so
// the ring keeps its tapered mirrored-waterdrop outline. The base vesicas are shrunk by
// their offset in half-height and half-width so the offset ring keeps the original length
// (0.72), width, and hollow size. At the middle of each side the band keeps the base ring's
// thickness. The outer tip radius is small (about a seventh of the half-width) so the taper
// stays unmistakable, and the narrower hollow uses a proportionally smaller tip radius so
// the band stays balanced toward the ends.
constexpr float kVesicaOuterTipRadius = 0.048f;
constexpr float kVesicaInnerTipRadius = 0.022f;

float sd_vesica_ring_v(float x, float y) {
    constexpr float band = 2.0f * kRingHalfWidth;
    constexpr float outer_half_h = 0.72f;
    constexpr float outer_half_w = outer_half_h / 2.2f;
    constexpr float outer_tip_r = kVesicaOuterTipRadius;
    constexpr float inner_tip_r = kVesicaInnerTipRadius;

    // Base outer vesica, shrunk by outer_tip_r so the offset restores the original extents.
    constexpr float base_h = outer_half_h - outer_tip_r;
    constexpr float base_w = outer_half_w - outer_tip_r;
    constexpr float base_r = (base_h * base_h / base_w + base_w) / 2.0f;
    constexpr float base_d = base_r - base_w;

    // Original cutout: arcs concentric with the unrounded outer vesica, one band narrower.
    constexpr float outer_r = (outer_half_h * outer_half_h / outer_half_w + outer_half_w) / 2.0f;
    constexpr float center_d = outer_r - outer_half_w;
    constexpr float inner_r = outer_r - band;
    const float inner_half_h = std::sqrt(std::max(inner_r * inner_r - center_d * center_d, 0.0f));
    constexpr float inner_half_w = outer_half_w - band;

    // Base cutout vesica, shrunk by inner_tip_r so its offset restores the original hollow size.
    const float hole_h = inner_half_h - inner_tip_r;
    constexpr float hole_w = inner_half_w - inner_tip_r;
    const float hole_r = (hole_h * hole_h / hole_w + hole_w) / 2.0f;
    const float hole_d = hole_r - hole_w;

    const float outer = sd_vesica_v(x, y, base_r, base_d) - outer_tip_r;
    const float hole = sd_vesica_v(x, y, hole_r, hole_d) - inner_tip_r;
    return std::max(outer, -hole);
}

// Solid slim vertical line with rounded tips: a thin vertical capsule whose width
// matches the base ring's band.
float sd_text_line(float x, float y) {
    constexpr float r = kRingHalfWidth;
    // Total half-height, including the rounded tip: just taller than the default ring's
    // outer edge (kRingRadius + kRingHalfWidth = 0.548).
    constexpr float half_h = 0.58f;
    constexpr float a = half_h - r;
    return sd_capsule_v(x, y, a, r);
}

// Four-lobed ring: the base ring pinched inward at the four diagonal corners.
float sd_lobed_ring(float x, float y) {
    constexpr float radius = kRingRadius;
    constexpr float lobe   = 0.085f;
    const float rho = std::hypot(x, y);
    if (rho < 1e-6f) return (radius - lobe) - kRingHalfWidth;
    const float c2 = (x * x - y * y) / (rho * rho);
    const float c4 = 2.0f * c2 * c2 - 1.0f;
    return std::abs(rho - (radius + lobe * c4)) - kRingHalfWidth;
}

std::string canonical_key(std::string_view name) {
    std::string out;
    out.reserve(name.size());
    for (char ch : name) {
        if (ch == '_' || ch == ' ')
            out.push_back('-');
        else
            out.push_back(static_cast<char>(std::tolower(static_cast<unsigned char>(ch))));
    }
    return out;
}

} // namespace

ShapeKind normalize_cursor_name(std::string_view name) {
    if (name.empty())
        return ShapeKind::Default;

    const std::string key = canonical_key(name);

    // Default / arrow
    if (key == "default" || key == "left-ptr" || key == "arrow" || key == "top-left-arrow" ||
        key == "right-ptr" || key == "context-menu" || key == "help" || key == "alias" ||
        key == "copy" || key == "cell")
        return ShapeKind::Default;

    // Text / I-beam
    if (key == "text" || key == "xterm" || key == "ibeam" || key == "i-beam" || key == "vertical-text")
        return ShapeKind::Text;

    // Pointer / link
    if (key == "pointer" || key == "hand" || key == "hand1" || key == "hand2" || key == "pointing-hand")
        return ShapeKind::Pointer;

    // Horizontal resize
    if (key == "ew-resize" || key == "col-resize" || key == "e-resize" || key == "w-resize" ||
        key == "sb-h-double-arrow" || key == "h-double-arrow" || key == "size-hor" || key == "split-h" ||
        key == "left-side" || key == "right-side")
        return ShapeKind::ResizeEW;

    // Vertical resize
    if (key == "ns-resize" || key == "row-resize" || key == "n-resize" || key == "s-resize" ||
        key == "sb-v-double-arrow" || key == "v-double-arrow" || key == "size-ver" || key == "split-v" ||
        key == "top-side" || key == "bottom-side")
        return ShapeKind::ResizeNS;

    // Diagonal NE-SW resize
    if (key == "nesw-resize" || key == "ne-resize" || key == "sw-resize" || key == "bd-double-arrow" ||
        key == "size-bdiag" || key == "top-right-corner" || key == "bottom-left-corner")
        return ShapeKind::ResizeNESW;

    // Diagonal NW-SE resize
    if (key == "nwse-resize" || key == "nw-resize" || key == "se-resize" || key == "fd-double-arrow" ||
        key == "size-fdiag" || key == "top-left-corner" || key == "bottom-right-corner")
        return ShapeKind::ResizeNWSE;

    // Move / 4-way scroll
    if (key == "move" || key == "all-scroll" || key == "fleur" || key == "size-all")
        return ShapeKind::Move;

    // Grab / open hand
    if (key == "grab" || key == "openhand" || key == "open-hand")
        return ShapeKind::Grab;

    // Grabbing / closed hand / drag-and-drop
    if (key == "grabbing" || key == "closedhand" || key == "closed-hand" ||
        key == "dnd-move" || key == "dnd-copy" || key == "dnd-link" || key == "dnd-none" || key == "dnd-ask")
        return ShapeKind::Grabbing;

    // Crosshair
    if (key == "crosshair" || key == "cross" || key == "tcross" || key == "plus")
        return ShapeKind::Crosshair;

    // Not allowed / forbidden
    if (key == "not-allowed" || key == "no-drop" || key == "crossed-circle" || key == "forbidden" || key == "circle")
        return ShapeKind::NotAllowed;

    // Wait / progress
    if (key == "wait" || key == "watch" || key == "progress" || key == "left-ptr-watch" || key == "half-busy")
        return ShapeKind::Wait;

    return ShapeKind::Default;
}

const char* shape_name(ShapeKind kind) {
    switch (kind) {
        case ShapeKind::Default:    return "default";
        case ShapeKind::Text:       return "text";
        case ShapeKind::Pointer:    return "pointer";
        case ShapeKind::ResizeEW:   return "ew-resize";
        case ShapeKind::ResizeNS:   return "ns-resize";
        case ShapeKind::ResizeNESW: return "nesw-resize";
        case ShapeKind::ResizeNWSE: return "nwse-resize";
        case ShapeKind::Move:       return "move";
        case ShapeKind::Grab:       return "grab";
        case ShapeKind::Grabbing:   return "grabbing";
        case ShapeKind::Crosshair:  return "crosshair";
        case ShapeKind::NotAllowed: return "not-allowed";
        case ShapeKind::Wait:       return "wait";
    }
    return "default";
}

bool shape_is_continuous(ShapeKind kind) {
    return kind == ShapeKind::Wait;
}

ShapeStyle style_for_shape(ShapeKind kind, const Palette& palette) {
    Rgba fill = palette.primary;
    switch (kind) {
        case ShapeKind::Default:
            fill = palette.primary;
            break;
        case ShapeKind::Text:
            fill = lerp_rgba(palette.on_surface, palette.primary, 0.45f);
            break;
        case ShapeKind::Pointer:
        case ShapeKind::Grab:
        case ShapeKind::Grabbing:
            fill = palette.tertiary;
            break;
        case ShapeKind::NotAllowed:
            fill = palette.error;
            break;
        case ShapeKind::Wait:
            fill = lerp_rgba(palette.primary, palette.tertiary, 0.35f);
            break;
        case ShapeKind::ResizeEW:
        case ShapeKind::ResizeNS:
        case ShapeKind::ResizeNESW:
        case ShapeKind::ResizeNWSE:
        case ShapeKind::Move:
        case ShapeKind::Crosshair:
            fill = palette.primary;
            break;
    }

    // Pointer keeps Default's outline so switching between them never flips the outline.
    const Rgba outline = contrasting_outline(kind == ShapeKind::Pointer ? palette.primary : fill, palette);

    return ShapeStyle{
        .fill = fill,
        .outline = outline,
        .hotspot = Vec2{0.5f, 0.5f},
    };
}

bool is_default_pointer_pair(ShapeKind a, ShapeKind b) {
    return (a == ShapeKind::Default && b == ShapeKind::Pointer) ||
           (a == ShapeKind::Pointer && b == ShapeKind::Default);
}

float eval_ring_with_dot_sdf(float x, float y, float dot_radius) {
    return std::min(sd_pointer_ring(x, y), sd_circle(x, y, dot_radius));
}

float eval_shape_sdf(ShapeKind kind, float x, float y, float spin_phase_rad) {
    switch (kind) {
        case ShapeKind::Default:
            // Same ring as Pointer, without the center dot
            return sd_pointer_ring(x, y);

        case ShapeKind::Text:
            return sd_text_line(x, y);

        case ShapeKind::Pointer:
            // Interactive target ring + tactile accent core dot
            return eval_ring_with_dot_sdf(x, y, kPointerDotRadius);

        case ShapeKind::ResizeEW:
            return sd_vesica_ring_v(y, x);

        case ShapeKind::ResizeNS:
            return sd_vesica_ring_v(x, y);

        case ShapeKind::ResizeNESW: {
            constexpr float inv_sqrt2 = 0.70710678f;
            float rx = (x - y) * inv_sqrt2;
            float ry = (x + y) * inv_sqrt2;
            return sd_vesica_ring_v(ry, rx);
        }

        case ShapeKind::ResizeNWSE: {
            constexpr float inv_sqrt2 = 0.70710678f;
            float rx = (x + y) * inv_sqrt2;
            float ry = (-x + y) * inv_sqrt2;
            return sd_vesica_ring_v(ry, rx);
        }

        case ShapeKind::Move: {
            // Four-way: the base ring pinched inward at the four diagonal corners
            return sd_lobed_ring(x, y);
        }

        case ShapeKind::Grab: {
            // Open tactile rounded-square frame + inner grip core (stays luminous throughout morphs)
            float outer = sd_rounded_box(x, y, 0.46f, 0.46f, 0.17f);
            float frame = std::abs(outer) - 0.082f;
            float core = sd_rounded_box(x, y, 0.14f, 0.14f, 0.05f);
            return std::min(frame, core);
        }

        case ShapeKind::Grabbing: {
            // Compact pinched squircle (morphs cleanly by contracting inward from Grab)
            return sd_rounded_box(x, y, 0.30f, 0.30f, 0.13f);
        }

        case ShapeKind::Crosshair: {
            float ax = std::abs(x);
            float ay = std::abs(y);
            float h_arm = sd_capsule(ax, y, 0.20f, 0.0f, 0.62f, 0.0f, 0.062f);
            float v_arm = sd_capsule(x, ay, 0.0f, 0.20f, 0.0f, 0.62f, 0.062f);
            float dot = sd_circle(x, y, 0.085f);
            return std::min({h_arm, v_arm, dot});
        }

        case ShapeKind::NotAllowed: {
            float ring = sd_ring(x, y, 0.48f, 0.082f);
            float slash = sd_capsule(x, y, -0.34f, -0.34f, 0.34f, 0.34f, 0.075f);
            return smin(ring, slash, 0.03f);
        }

        case ShapeKind::Wait: {
            // Smooth spinning 230-degree arc + subtle center anchor dot
            float arc = sd_arc(x, y, 0.46f, 0.085f, spin_phase_rad, kPi * 0.64f);
            float dot = sd_circle(x, y, 0.12f);
            return std::min(arc, dot);
        }
    }

    return sd_pointer_ring(x, y);
}

} // namespace demiarch::cursor
