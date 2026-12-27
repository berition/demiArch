#include "rasterizer.hpp"
#include "scaling.hpp"

#include "shapes.hpp"

#include <algorithm>
#include <cmath>

namespace demiarch::cursor {

namespace {

float smoothstep(float edge0, float edge1, float x) {
    if (edge0 == edge1) return (x < edge0) ? 0.0f : 1.0f;
    float t = std::clamp((x - edge0) / (edge1 - edge0), 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

uint8_t to_u8(float v) {
    return static_cast<uint8_t>(std::clamp(std::lround(v * 255.0f), 0L, 255L));
}

} // namespace

float eval_morph_sdf(const MorphFrame& frame, float x, float y, float outline_w) {
    const float t = std::clamp(frame.eased_progress, 0.0f, 1.0f);
    if (frame.from == frame.to || t >= 1.0f)
        return eval_shape_sdf(frame.to, x, y, frame.spin_phase_rad);
    if (t <= 0.0f)
        return eval_shape_sdf(frame.from, x, y, frame.spin_phase_rad);

    if (is_default_pointer_pair(frame.from, frame.to)) {
        // Grow the dot out of the center instead of blending distance fields,
        // which would hold the dot back until late in the transition.
        const float amount = frame.to == ShapeKind::Pointer ? t : 1.0f - t;
        // Start below the reach of the outline and shadow so nothing pops in,
        // cross that hidden range quickly, then grow the dot over the rest.
        const float hidden = -2.6f * outline_w;
        const float visible = -outline_w;
        constexpr float lead = 0.15f;
        const float radius = amount < lead
            ? hidden + (visible - hidden) * (amount / lead)
            : visible + (kPointerDotRadius - visible) * ((amount - lead) / (1.0f - lead));
        return eval_ring_with_dot_sdf(x, y, radius);
    }

    const float da = eval_shape_sdf(frame.from, x, y, frame.spin_phase_rad);
    const float db = eval_shape_sdf(frame.to, x, y, frame.spin_phase_rad);
    return da + (db - da) * t;
}


// SDF of one shape: the pack's converted image when the pack provides that state,
// otherwise the built-in shape.
float shape_sdf(const CursorPack* pack, ShapeKind kind, float x, float y, float spin) {
    if (pack) {
        if (const PackShape* s = pack->shape(kind))
            return sample_pack_sdf(*s, x, y, shape_is_continuous(kind) ? spin : 0.0f);
    }
    return eval_shape_sdf(kind, x, y, spin);
}

float morph_sdf(const MorphFrame& frame, float x, float y, float outline_w, const CursorPack* pack) {
    const bool custom = pack && (pack->shape(frame.from) || pack->shape(frame.to));
    if (!custom)
        return eval_morph_sdf(frame, x, y, outline_w);
    const float t = std::clamp(frame.eased_progress, 0.0f, 1.0f);
    if (frame.from == frame.to || t >= 1.0f)
        return shape_sdf(pack, frame.to, x, y, frame.spin_phase_rad);
    if (t <= 0.0f)
        return shape_sdf(pack, frame.from, x, y, frame.spin_phase_rad);
    const float da = shape_sdf(pack, frame.from, x, y, frame.spin_phase_rad);
    const float db = shape_sdf(pack, frame.to, x, y, frame.spin_phase_rad);
    return da + (db - da) * t;
}

Vec2 hotspot_for(const CursorPack* pack, ShapeKind kind, const ShapeStyle& style) {
    if (pack) {
        if (const PackShape* s = pack->shape(kind))
            return s->hotspot;
    }
    return style.hotspot;
}

RasterImage rasterize_cursor(const MorphFrame& frame,
                             const Palette&    palette,
                             int               logical_size,
                             float             scale,
                             PixelFormat       format,
                             const CursorPack* pack) {
    const CursorMetrics metrics = compute_cursor_metrics(logical_size, scale);
    const int px_size = metrics.pixel_size;
    scale = metrics.buffer_scale;

    const ShapeStyle style_a = style_for_shape(frame.from, palette);
    const ShapeStyle style_b = style_for_shape(frame.to, palette);
    const float t = std::clamp(frame.eased_progress, 0.0f, 1.0f);

    const Rgba fill_c = lerp_rgba(style_a.fill, style_b.fill, t);
    const Rgba outline_c = lerp_rgba(style_a.outline, style_b.outline, t);

    const Vec2 hs_a = hotspot_for(pack, frame.from, style_a);
    const Vec2 hs_b = hotspot_for(pack, frame.to, style_b);
    const float hx = hs_a.x + (hs_b.x - hs_a.x) * t;
    const float hy = hs_a.y + (hs_b.y - hs_a.y) * t;

    RasterImage img{};
    img.width = px_size;
    img.height = px_size;
    img.hotspot_x = hx * static_cast<float>(px_size);
    img.hotspot_y = hy * static_cast<float>(px_size);
    img.format = format;
    img.pixels.assign(static_cast<size_t>(px_size) * static_cast<size_t>(px_size) * 4, 0);

    // Normalized coordinate step per pixel; canvas covers [-1, 1] x [-1, 1].
    const float inv_half = 2.0f / static_cast<float>(px_size);
    const float aa = inv_half * 0.85f;
    // Crisp ~1.45 logical-pixel outline, scaled cleanly with HiDPI.
    const float outline_w = std::max(inv_half * 1.45f * scale, 0.075f);
    const float shadow_blur = inv_half * 2.2f * scale;
    const float shadow_dy = inv_half * 1.1f * scale;
    const float inv_pulse = (frame.scale_pulse > 0.1f) ? (1.0f / frame.scale_pulse) : 1.0f;

    const float fr = static_cast<float>(fill_c.r) / 255.0f;
    const float fg = static_cast<float>(fill_c.g) / 255.0f;
    const float fb = static_cast<float>(fill_c.b) / 255.0f;

    const float or_ = static_cast<float>(outline_c.r) / 255.0f;
    const float og = static_cast<float>(outline_c.g) / 255.0f;
    const float ob = static_cast<float>(outline_c.b) / 255.0f;

    auto eval_morphed = [&](float nx, float ny) -> float {
        return morph_sdf(frame, nx * inv_pulse, ny * inv_pulse, outline_w, pack);
    };

    const PackShape* color_a = pack ? pack->shape(frame.from) : nullptr;
    const PackShape* color_b = pack ? pack->shape(frame.to) : nullptr;
    const bool use_a_color = color_a && color_a->color_mode;
    const bool use_b_color = color_b && color_b->color_mode;
    const bool any_color = use_a_color || use_b_color;

    for (int py = 0; py < px_size; ++py) {
        const float ny = (static_cast<float>(py) + 0.5f) * inv_half - 1.0f;
        for (int px = 0; px < px_size; ++px) {
            const float nx = (static_cast<float>(px) + 0.5f) * inv_half - 1.0f;

            const float d = eval_morphed(nx, ny);
            const float d_shadow = eval_morphed(nx, ny - shadow_dy);

            // Soft drop shadow beneath the outlined silhouette
            const float shadow_a = 0.28f * (1.0f - smoothstep(outline_w * 0.5f, outline_w + shadow_blur, d_shadow));

            // Outline + fill coverage (premultiplied compositing order: shadow -> outline -> fill)
            const float outline_cov = 1.0f - smoothstep(outline_w - aa, outline_w + aa, d);
            const float fill_cov = 1.0f - smoothstep(-aa, aa, d);

            if (any_color) {
                // Full-color art: the morphed silhouette shows the image colors.
                const float body = 1.0f - smoothstep(-aa, aa, d);
                const float shadow_c = 0.28f * (1.0f - smoothstep(0.0f, shadow_blur, d_shadow));
                float cr = fr, cg = fg, cb = fb;
                auto sample_side = [&](const PackShape* shape, bool is_color, ShapeKind kind, float px_n, float py_n, float& r, float& g, float& b) {
                    if (is_color && shape) {
                        float c[4];
                        sample_pack_color(*shape, px_n, py_n, shape_is_continuous(kind) ? frame.spin_phase_rad : 0.0f, c);
                        r = c[0] / 255.0f;
                        g = c[1] / 255.0f;
                        b = c[2] / 255.0f;
                    } else {
                        const ShapeStyle st = style_for_shape(kind, palette);
                        r = static_cast<float>(st.fill.r) / 255.0f;
                        g = static_cast<float>(st.fill.g) / 255.0f;
                        b = static_cast<float>(st.fill.b) / 255.0f;
                    }
                };
                const float sx = nx * inv_pulse;
                const float sy = ny * inv_pulse;
                float ar, ag, ab, br, bg, bb;
                sample_side(color_a, use_a_color, frame.from, sx, sy, ar, ag, ab);
                sample_side(color_b, use_b_color, frame.to, sx, sy, br, bg, bb);
                cr = ar + (br - ar) * t;
                cg = ag + (bg - ag) * t;
                cb = ab + (bb - ab) * t;
                float out_r = 0.0f, out_g = 0.0f, out_b = 0.0f;
                float out_a = shadow_c;
                if (body > 0.0f) {
                    const float inv = 1.0f - body;
                    out_r = cr * body + out_r * inv;
                    out_g = cg * body + out_g * inv;
                    out_b = cb * body + out_b * inv;
                    out_a = body + out_a * inv;
                }
                const size_t idx = (static_cast<size_t>(py) * static_cast<size_t>(px_size) + static_cast<size_t>(px)) * 4;
                if (format == PixelFormat::PremulBGRA8888) {
                    img.pixels[idx + 0] = to_u8(out_b);
                    img.pixels[idx + 1] = to_u8(out_g);
                    img.pixels[idx + 2] = to_u8(out_r);
                    img.pixels[idx + 3] = to_u8(out_a);
                } else if (out_a > 1e-5f) {
                    img.pixels[idx + 0] = to_u8(out_r / out_a);
                    img.pixels[idx + 1] = to_u8(out_g / out_a);
                    img.pixels[idx + 2] = to_u8(out_b / out_a);
                    img.pixels[idx + 3] = to_u8(out_a);
                }
                continue;
            }

            // Start with shadow (pure black, premultiplied)
            float out_r = 0.0f;
            float out_g = 0.0f;
            float out_b = 0.0f;
            float out_a = shadow_a;

            // Composite outline over shadow
            if (outline_cov > 0.0f) {
                const float inv_o = 1.0f - outline_cov;
                out_r = or_ * outline_cov + out_r * inv_o;
                out_g = og * outline_cov + out_g * inv_o;
                out_b = ob * outline_cov + out_b * inv_o;
                out_a = outline_cov + out_a * inv_o;
            }

            // Composite fill over outline
            if (fill_cov > 0.0f) {
                const float inv_f = 1.0f - fill_cov;
                out_r = fr * fill_cov + out_r * inv_f;
                out_g = fg * fill_cov + out_g * inv_f;
                out_b = fb * fill_cov + out_b * inv_f;
                out_a = fill_cov + out_a * inv_f;
            }

            const size_t idx = (static_cast<size_t>(py) * static_cast<size_t>(px_size) + static_cast<size_t>(px)) * 4;
            if (format == PixelFormat::PremulBGRA8888) {
                img.pixels[idx + 0] = to_u8(out_b);
                img.pixels[idx + 1] = to_u8(out_g);
                img.pixels[idx + 2] = to_u8(out_r);
                img.pixels[idx + 3] = to_u8(out_a);
            } else {
                if (out_a > 1e-5f) {
                    img.pixels[idx + 0] = to_u8(out_r / out_a);
                    img.pixels[idx + 1] = to_u8(out_g / out_a);
                    img.pixels[idx + 2] = to_u8(out_b / out_a);
                    img.pixels[idx + 3] = to_u8(out_a);
                }
            }
        }
    }

    return img;
}

} // namespace demiarch::cursor
