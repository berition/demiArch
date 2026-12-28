#include "parametric.hpp"

#include <algorithm>
#include <cmath>

namespace demiarch::cursor {

namespace {

constexpr float kPi = 3.14159265358979323846f;
constexpr float kRingRadius = 0.46f;
constexpr float kRingHalfWidth = 0.088f;
constexpr float kBand = 2.0f * kRingHalfWidth;
constexpr float kOuterR = kRingRadius + kRingHalfWidth;
constexpr float kInnerR = kRingRadius - kRingHalfWidth;
constexpr float kTextHalfH = 0.58f;
constexpr float kVesicaH = 0.72f;
constexpr float kVesicaW = kVesicaH / 2.2f;
constexpr float kLobe = 0.085f;

float len(float x, float y) { return std::sqrt(x * x + y * y); }
float mix(float a, float b, float t) { return a + (b - a) * t; }

float sd_rbox(float x, float y, float hw, float hh, float r) {
    const float dx = std::abs(x) - (hw - r);
    const float dy = std::abs(y) - (hh - r);
    const float ox = std::max(dx, 0.0f), oy = std::max(dy, 0.0f);
    return len(ox, oy) + std::min(std::max(dx, dy), 0.0f) - r;
}

float sd_lens(float x, float y, const RingContour& c) {
    x = std::abs(x);
    y = std::abs(y);
    const float b = std::sqrt(std::max(c.lr * c.lr - c.ld * c.ld, 0.0f));
    const float d = ((y - b) * c.ld > x * b) ? len(x, y - b) : len(x + c.ld, y) - c.lr;
    return d - c.r;
}

RingContour box(float hw, float hh, float r) {
    RingContour c;
    c.kind = ContourKind::Box;
    c.hw = hw;
    c.hh = hh;
    c.r = std::clamp(r, 0.0f, std::max(0.0f, std::min(hw, hh)));
    return c;
}

RingContour lens(float hw, float hh, float tip) {
    RingContour c;
    c.kind = ContourKind::Lens;
    c.hw = hw;
    c.hh = std::max(hh, hw);
    c.r = std::clamp(tip, 0.0f, std::max(0.0f, hw * 0.95f));
    const float bw = std::max(c.hw - c.r, 1e-5f);
    const float bh = std::max(c.hh - c.r, bw);
    c.lr = (bh * bh / bw + bw) / 2.0f;
    c.ld = c.lr - bw;
    return c;
}

// Lobed contour whose axis extent is hw/hh. With hw == hh this is the Move contour.
RingContour lobed(float hw, float hh, float lobe) {
    RingContour c;
    c.kind = ContourKind::Lobe;
    c.hw = hw;
    c.hh = hh;
    c.lobe = lobe;
    return c;
}

float vesica_inner_h() {
    constexpr float outer_r = (kVesicaH * kVesicaH / kVesicaW + kVesicaW) / 2.0f;
    constexpr float center_d = outer_r - kVesicaW;
    constexpr float inner_r = outer_r - kBand;
    return std::sqrt(std::max(inner_r * inner_r - center_d * center_d, 0.0f));
}

struct Desc {
    bool        circle = true;
    bool        elongated = false;
    float       angle = 0.0f;
    RingContour outer;
    RingContour inner;
    bool        solid = false;
    float       core = 0.0f;
    float       core_round = 0.0f;
};

Desc describe(ShapeKind k) {
    Desc d;
    d.outer = box(kOuterR, kOuterR, kOuterR);
    d.inner = box(kInnerR, kInnerR, kInnerR);
    switch (k) {
        case ShapeKind::Pointer:
            d.core = kPointerDotRadius;
            d.core_round = kPointerDotRadius;
            break;
        case ShapeKind::Text:
            d.circle = false;
            d.elongated = true;
            d.outer = box(kRingHalfWidth, kTextHalfH, kRingHalfWidth);
            d.inner = box(0.0f, kTextHalfH - kBand, 0.0f);
            d.solid = true;
            break;
        case ShapeKind::ResizeEW:
        case ShapeKind::ResizeNS:
        case ShapeKind::ResizeNESW:
        case ShapeKind::ResizeNWSE:
            d.circle = false;
            d.elongated = true;
            d.angle = k == ShapeKind::ResizeEW ? kPi * 0.5f
                    : k == ShapeKind::ResizeNESW ? kPi * 0.25f
                    : k == ShapeKind::ResizeNWSE ? -kPi * 0.25f : 0.0f;
            d.outer = lens(kVesicaW, kVesicaH, 0.048f);
            d.inner = lens(kVesicaW - kBand, vesica_inner_h(), 0.022f);
            break;
        case ShapeKind::Move:
            d.circle = false;
            d.outer = lobed(kOuterR + kLobe, kOuterR + kLobe, kLobe);
            d.inner = lobed(kInnerR + kLobe, kInnerR + kLobe, kLobe);
            break;
        case ShapeKind::Grab:
            d.circle = false;
            d.outer = box(0.46f + 0.082f, 0.46f + 0.082f, 0.17f + 0.082f);
            d.inner = box(0.46f - 0.082f, 0.46f - 0.082f, 0.17f - 0.082f);
            d.core = 0.14f;
            d.core_round = 0.05f;
            break;
        case ShapeKind::Grabbing:
            d.circle = false;
            d.outer = box(0.30f, 0.30f, 0.13f);
            d.inner = box(0.0f, 0.0f, 0.0f);
            d.solid = true;
            break;
        default:
            break;
    }
    return d;
}

float contour_sdf(const RingContour& c, float wx, float wy) {
    const float x = wx * c.ca + wy * c.sa;
    const float y = -wx * c.sa + wy * c.ca;
    switch (c.kind) {
        case ContourKind::Box:
            return sd_rbox(x, y, c.hw, c.hh, c.r);
        case ContourKind::Lens:
            return sd_lens(x, y, c);
        case ContourKind::Lobe: {
            // Lobes stay on the world axes. The contour is stretched to (hw, hh).
            const float wr = len(wx, wy);
            float c4 = -1.0f;
            if (wr > 1e-6f) {
                const float c2 = (wx * wx - wy * wy) / (wr * wr);
                c4 = 2.0f * c2 * c2 - 1.0f;
            }
            const float sx = c.hw, sy = c.hh;
            const float base = std::min(sx, sy);
            const float ux = x / sx, uy = y / sy;
            const float rho = len(ux, uy);
            const float edge = 1.0f + (c.lobe / base) * (c4 - 1.0f);
            if (sx == sy || rho < 1e-6f) return (rho - edge) * base;
            // Scale back along this ray, corrected toward the ellipse normal.
            const float gx = ux / sx, gy = uy / sy;
            const float g = len(gx, gy) / rho;
            return (rho - edge) / g;
        }
    }
    return 1.0f;
}

// Reshape a contour of the given kind to new extents, keeping its character.
RingContour reshape(const RingContour& src, float hw, float hh) {
    const float smin_src = std::max(std::min(src.hw, src.hh), 1e-5f);
    const float smin_dst = std::min(hw, hh);
    switch (src.kind) {
        case ContourKind::Box:
            return box(hw, hh, src.r / smin_src * smin_dst);
        case ContourKind::Lens:
            return lens(hw, hh, src.r / smin_src * smin_dst);
        case ContourKind::Lobe:
            return lobed(hw, hh, src.lobe / smin_src * smin_dst);
    }
    return src;
}

float grow(float amount, float target, float outline_w) {
    const float hidden = -2.6f * outline_w;
    const float visible = -outline_w;
    constexpr float lead = 0.15f;
    return amount < lead
        ? hidden + (visible - hidden) * (amount / lead)
        : visible + (target - visible) * ((amount - lead) / (1.0f - lead));
}

} // namespace

bool is_parametric_shape(ShapeKind kind) {
    switch (kind) {
        case ShapeKind::Default:
        case ShapeKind::Text:
        case ShapeKind::Pointer:
        case ShapeKind::ResizeEW:
        case ShapeKind::ResizeNS:
        case ShapeKind::ResizeNESW:
        case ShapeKind::ResizeNWSE:
        case ShapeKind::Move:
        case ShapeKind::Grab:
        case ShapeKind::Grabbing:
            return true;
        default:
            return false;
    }
}

bool is_parametric_pair(ShapeKind a, ShapeKind b) {
    return a != b && is_parametric_shape(a) && is_parametric_shape(b) && !is_default_pointer_pair(a, b);
}

ParametricMorph make_parametric_morph(ShapeKind from, ShapeKind to, float t, float outline_w) {
    t = std::clamp(t, 0.0f, 1.0f);
    const Desc a = describe(from);
    const Desc b = describe(to);
    ParametricMorph m;

    auto orient = [](RingContour c, float ang) {
        c.ca = std::cos(ang);
        c.sa = std::sin(ang);
        return c;
    };

    const ContourKind ka = a.outer.kind, kb = b.outer.kind;
    const bool same = a.circle || b.circle || ka == kb;
    const ContourKind fam = a.circle ? kb : ka;

    float angle = 0.0f;
    if (a.elongated && b.elongated) {
        float diff = b.angle - a.angle;
        while (diff > kPi * 0.5f) diff -= kPi;
        while (diff < -kPi * 0.5f) diff += kPi;
        angle = a.angle + diff * t;
    } else if (a.elongated) {
        angle = a.angle;
    } else if (b.elongated) {
        angle = b.angle;
    }

    const float ohw = mix(a.outer.hw, b.outer.hw, t), ohh = mix(a.outer.hh, b.outer.hh, t);
    float ihw = mix(a.inner.hw, b.inner.hw, t), ihh = mix(a.inner.hh, b.inner.hh, t);

    if (same && fam == ContourKind::Box) {
        m.outer_a = orient(box(ohw, ohh, mix(a.outer.r, b.outer.r, t)), angle);
        m.inner_a = orient(box(ihw, ihh, mix(a.inner.r, b.inner.r, t)), angle);
    } else if (same && fam == ContourKind::Lens) {
        const float ao = a.circle ? b.outer.r : a.outer.r, bo = b.circle ? a.outer.r : b.outer.r;
        const float ai = a.circle ? b.inner.r : a.inner.r, bi = b.circle ? a.inner.r : b.inner.r;
        m.outer_a = orient(lens(ohw, ohh, mix(ao, bo, t)), angle);
        m.inner_a = orient(lens(ihw, ihh, mix(ai, bi, t)), angle);
    } else if (same && fam == ContourKind::Lobe) {
        const float l = mix(a.outer.lobe, b.outer.lobe, t);
        m.outer_a = lobed(kOuterR + l, kOuterR + l, l);
        m.inner_a = lobed(kInnerR + l, kInnerR + l, l);
        ihw = ihh = kInnerR;
    } else {
        // Different families: both contours take the same extents, and the
        // character of the outline crossfades between the two families.
        m.mixed = true;
        m.mix_w = t;
        const RingContour& ia = a.solid ? b.inner : a.inner;
        const RingContour& ib = b.solid ? a.inner : b.inner;
        if (a.solid || b.solid) {
            const Desc& h = a.solid ? b : a;
            const float open = a.solid ? t : 1.0f - t;
            ihw = ohw * (h.inner.hw / h.outer.hw) * open;
            ihh = ohh * (h.inner.hh / h.outer.hh) * open;
        }
        // An axis-aligned box keeps its world orientation near its own endpoint.
        auto side_angle = [&](const Desc& d, float weight) {
            if (d.elongated || d.outer.kind != ContourKind::Box || angle == 0.0f) return angle;
            // Fold the shared angle into the box's 90-degree symmetry.
            float rel = angle;
            while (rel > kPi * 0.25f) rel -= kPi * 0.5f;
            while (rel < -kPi * 0.25f) rel += kPi * 0.5f;
            return angle - rel * weight;
        };
        const float ang_a = side_angle(a, 1.0f - t);
        const float ang_b = side_angle(b, t);
        m.outer_a = orient(reshape(a.outer, ohw, ohh), ang_a);
        m.outer_b = orient(reshape(b.outer, ohw, ohh), ang_b);
        if (ihw > 1e-4f && ihh > 1e-4f) {
            m.inner_a = orient(reshape(ia, ihw, ihh), ang_a);
            m.inner_b = orient(reshape(ib, ihw, ihh), ang_b);
        }
    }
    m.has_inner = ihw > 1e-4f && ihh > 1e-4f;

    if (a.core > 0.0f && b.core > 0.0f) {
        m.core_size = mix(a.core, b.core, t);
        m.core_round = mix(a.core_round, b.core_round, t);
    } else if (a.core > 0.0f || b.core > 0.0f) {
        const Desc& c = a.core > 0.0f ? a : b;
        const float amount = a.core > 0.0f ? 1.0f - t : t;
        m.core_size = grow(amount, c.core, outline_w);
        m.core_round = c.core_round * std::max(m.core_size, 0.0f) / c.core;
    }
    return m;
}

float parametric_body_sdf(const ParametricMorph& m, float x, float y) {
    float o = contour_sdf(m.outer_a, x, y);
    if (m.mixed) o = mix(o, contour_sdf(m.outer_b, x, y), m.mix_w);
    if (!m.has_inner) return o;
    float in = contour_sdf(m.inner_a, x, y);
    if (m.mixed) in = mix(in, contour_sdf(m.inner_b, x, y), m.mix_w);
    return std::max(o, -in);
}

float parametric_core_sdf(const ParametricMorph& m, float x, float y) {
    if (m.core_size <= 0.0f) return len(x, y) - m.core_size;
    return sd_rbox(x, y, m.core_size, m.core_size, m.core_round);
}

float parametric_sdf(const ParametricMorph& m, float x, float y, bool visible_only) {
    const float body = parametric_body_sdf(m, x, y);
    if (visible_only && m.core_size <= 0.0f) return body;
    return std::min(body, parametric_core_sdf(m, x, y));
}

} // namespace demiarch::cursor
