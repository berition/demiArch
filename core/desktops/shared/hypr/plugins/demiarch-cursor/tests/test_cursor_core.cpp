#include "morph.hpp"
#include "pack.hpp"
#include "parametric.hpp"
#include "palette.hpp"
#include "rasterizer.hpp"
#include "scaling.hpp"
#include "shapes.hpp"

#include <algorithm>
#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <thread>
#include <utility>
#include <vector>

using namespace demiarch::cursor;

namespace {

int g_passed = 0;
int g_failed = 0;

void check(bool cond, const char* name) {
    if (cond) {
        std::cout << "ok   " << name << "\n";
        ++g_passed;
    } else {
        std::cout << "FAIL " << name << "\n";
        ++g_failed;
    }
}

bool near(float a, float b, float eps = 1e-4f) {
    return std::abs(a - b) <= eps;
}

void test_hex_parsing() {
    auto c6 = parse_hex_color("#b6c4ff;");
    check(c6.has_value() && c6->r == 0xb6 && c6->g == 0xc4 && c6->b == 0xff && c6->a == 0xff,
          "parse_hex_color: 6-digit with trailing semicolon");

    auto c3 = parse_hex_color(" #0f8 ");
    check(c3.has_value() && c3->r == 0x00 && c3->g == 0xff && c3->b == 0x88 && c3->a == 0xff,
          "parse_hex_color: 3-digit shorthand");

    auto c8 = parse_hex_color("#12345680");
    check(c8.has_value() && c8->r == 0x12 && c8->g == 0x34 && c8->b == 0x56 && c8->a == 0x80,
          "parse_hex_color: 8-digit RGBA");

    check(!parse_hex_color("not-a-color").has_value() && !parse_hex_color("#12345").has_value(),
          "parse_hex_color: rejects malformed strings");
}

void test_palette_parsing_and_reload() {
    const std::string waybar_css = R"(
/* Wallpaper colors for the bar, written by matugen. */
@define-color surface #101218;
@define-color text #f0eef5;
@define-color primary #89b4fa;
@define-color tertiary #f5c2e7;
@define-color urgent #f38ba8;
@define-color on_primary #1e1e2e;
@define-color muted #7f849c;
)";
    Palette p = parse_palette_text(waybar_css);
    check(p.primary == Rgba{0x89, 0xb4, 0xfa, 0xff} &&
          p.surface == Rgba{0x10, 0x12, 0x18, 0xff} &&
          p.on_surface == Rgba{0xf0, 0xee, 0xf5, 0xff} &&
          p.tertiary == Rgba{0xf5, 0xc2, 0xe7, 0xff} &&
          p.error == Rgba{0xf3, 0x8b, 0xa8, 0xff} &&
          p.on_primary == Rgba{0x1e, 0x1e, 0x2e, 0xff} &&
          p.outline == Rgba{0x7f, 0x84, 0x9c, 0xff},
          "parse_palette_text: waybar colors.css format");

    const std::string base_conf = R"(
  #a6e3a1 = primary
  #11111b = surface   # background
  #cdd6f4 = on_surface
  #fab387 = tertiary
  #eba0ac = error
)";
    Palette p2 = parse_palette_text(base_conf);
    check(p2.primary == Rgba{0xa6, 0xe3, 0xa1, 0xff} &&
          p2.surface == Rgba{0x11, 0x11, 0x1b, 0xff} &&
          p2.tertiary == Rgba{0xfa, 0xb3, 0x87, 0xff} &&
          p2.error == Rgba{0xeb, 0xa0, 0xac, 0xff},
          "parse_palette_text: matugen _base.conf format");

    // Light palette contrast check: outline must remain legible against bright fill.
    Palette light{};
    light.primary = Rgba{0xf4, 0xf4, 0xf8, 0xff};
    light.surface = Rgba{0xf8, 0xf8, 0xfc, 0xff};
    Rgba out = contrasting_outline(light.primary, light);
    check(relative_luminance(out) < 0.1f, "contrasting_outline: picks dark outline on bright surface");

    // PaletteLoader mtime reload check
    const auto tmp = std::filesystem::temp_directory_path() / "demiarch-cursor-test-palette.css";
    {
        std::ofstream f(tmp);
        f << "@define-color primary #ff00aa;\n@define-color surface #08090c;\n";
    }
    PaletteLoader loader(tmp.string());
    check(loader.refresh(false) && loader.palette().primary == Rgba{0xff, 0x00, 0xaa, 0xff},
          "PaletteLoader: initial load from file");
    check(!loader.refresh(false), "PaletteLoader: no-op when mtime unchanged");

    // Bump mtime and update color
    {
        std::ofstream f(tmp);
        f << "@define-color primary #00ddaa;\n@define-color surface #08090c;\n";
    }
    auto mt = std::filesystem::last_write_time(tmp);
    std::filesystem::last_write_time(tmp, mt + std::chrono::seconds(2));
    check(loader.refresh(false) && loader.palette().primary == Rgba{0x00, 0xdd, 0xaa, 0xff},
          "PaletteLoader: reloads automatically on mtime change");
    std::filesystem::remove(tmp);
}

void test_name_normalization() {
    check(normalize_cursor_name("default") == ShapeKind::Default &&
          normalize_cursor_name("left_ptr") == ShapeKind::Default &&
          normalize_cursor_name("arrow") == ShapeKind::Default &&
          normalize_cursor_name("unknown_cursor_xyz") == ShapeKind::Default,
          "normalize_cursor_name: default & unknown fallback");

    check(normalize_cursor_name("text") == ShapeKind::Text &&
          normalize_cursor_name("xterm") == ShapeKind::Text &&
          normalize_cursor_name("IBeam") == ShapeKind::Text,
          "normalize_cursor_name: text/xterm/IBeam aliases");

    check(normalize_cursor_name("pointer") == ShapeKind::Pointer &&
          normalize_cursor_name("hand2") == ShapeKind::Pointer &&
          normalize_cursor_name("pointing_hand") == ShapeKind::Pointer,
          "normalize_cursor_name: pointer/hand aliases");

    check(normalize_cursor_name("ew-resize") == ShapeKind::ResizeEW &&
          normalize_cursor_name("col_resize") == ShapeKind::ResizeEW &&
          normalize_cursor_name("sb_h_double_arrow") == ShapeKind::ResizeEW &&
          normalize_cursor_name("ns-resize") == ShapeKind::ResizeNS &&
          normalize_cursor_name("row-resize") == ShapeKind::ResizeNS &&
          normalize_cursor_name("nesw-resize") == ShapeKind::ResizeNESW &&
          normalize_cursor_name("nwse-resize") == ShapeKind::ResizeNWSE &&
          normalize_cursor_name("all-scroll") == ShapeKind::Move &&
          normalize_cursor_name("fleur") == ShapeKind::Move,
          "normalize_cursor_name: resize & move aliases");

    check(normalize_cursor_name("grab") == ShapeKind::Grab &&
          normalize_cursor_name("openhand") == ShapeKind::Grab &&
          normalize_cursor_name("grabbing") == ShapeKind::Grabbing &&
          normalize_cursor_name("closedhand") == ShapeKind::Grabbing &&
          normalize_cursor_name("crosshair") == ShapeKind::Crosshair &&
          normalize_cursor_name("not-allowed") == ShapeKind::NotAllowed &&
          normalize_cursor_name("no-drop") == ShapeKind::NotAllowed &&
          normalize_cursor_name("wait") == ShapeKind::Wait &&
          normalize_cursor_name("progress") == ShapeKind::Wait,
          "normalize_cursor_name: grab/crosshair/not-allowed/wait aliases");
}

void test_morph_state_machine() {
    MorphController mc(160.0);
    mc.set_shape_name("left_ptr", 1000.0);
    MorphFrame f0 = mc.sample(1000.0);
    check(f0.from == ShapeKind::Default && f0.to == ShapeKind::Default && !f0.animating && near(f0.eased_progress, 1.0f),
          "MorphController: initial shape settles immediately");

    mc.set_shape_name("text", 1000.0);
    MorphFrame fa = mc.sample(1000.0);
    MorphFrame fb = mc.sample(1080.0);
    MorphFrame fc = mc.sample(1160.0);
    check(fa.from == ShapeKind::Default && fa.to == ShapeKind::Text && fa.animating && near(fa.raw_progress, 0.0f) && near(fa.eased_progress, 0.0f),
          "MorphController: starts at t=0");
    check(fb.animating && fb.raw_progress > 0.49f && fb.raw_progress < 0.51f && fb.eased_progress > fb.raw_progress && fb.scale_pulse > 1.0f,
          "MorphController: ease-out midpoint & subtle scale pulse");
    check(!fc.animating && near(fc.raw_progress, 1.0f) && near(fc.eased_progress, 1.0f) && near(fc.scale_pulse, 1.0f),
          "MorphController: settles cleanly at duration");

    // Zero-duration instant snap
    mc.set_duration_ms(0.0);
    mc.set_shape_name("pointer", 2000.0);
    MorphFrame fsnap = mc.sample(2000.0);
    check(!fsnap.animating && fsnap.from == ShapeKind::Pointer && fsnap.to == ShapeKind::Pointer && near(fsnap.eased_progress, 1.0f),
          "MorphController: duration=0 snaps immediately");

    // Continuous spin for Wait
    mc.set_duration_ms(160.0);
    mc.set_shape_name("wait", 3000.0);
    MorphFrame fw1 = mc.sample(3200.0);
    MorphFrame fw2 = mc.sample(3400.0);
    check(fw1.animating && fw2.animating && fw2.spin_phase_rad > fw1.spin_phase_rad,
          "MorphController: Wait stays animating with advancing spin phase");

    // Custom bitmap cursor surface fallback
    mc.set_custom_surface(true);
    MorphFrame fcust = mc.sample(3500.0);
    check(fcust.custom_surface && !fcust.animating && mc.is_custom_surface(),
          "MorphController: custom surface suspends morph cursor");

    mc.set_shape_name("default", 3600.0);
    MorphFrame fres = mc.sample(3600.0);
    check(!fres.custom_surface && !mc.is_custom_surface() && fres.to == ShapeKind::Default,
          "MorphController: named shape resumes from custom surface");
}

void test_rasterizer() {
    Palette pal{};
    MorphFrame f{};
    f.from = ShapeKind::Default;
    f.to = ShapeKind::Text;
    f.raw_progress = 0.5f;
    f.eased_progress = ease_out_cubic(0.5f);
    f.scale_pulse = 1.055f;

    RasterImage img1x = rasterize_cursor(f, pal, 24, 1.0f, PixelFormat::PremulBGRA8888);
    RasterImage img2x = rasterize_cursor(f, pal, 24, 2.0f, PixelFormat::PremulBGRA8888);

    check(img1x.width == 24 && img1x.height == 24 && img1x.pixels.size() == 24u * 24u * 4u,
          "rasterize_cursor: 1x buffer dimensions");
    check(img2x.width == 48 && img2x.height == 48 && near(img2x.hotspot_x, 24.0f) && near(img2x.hotspot_y, 24.0f),
          "rasterize_cursor: 2x HiDPI dimensions & centered hotspot");

    int opaque_pixels = 0;
    bool premul_valid = true;
    for (size_t i = 0; i < img2x.pixels.size(); i += 4) {
        uint8_t b = img2x.pixels[i + 0];
        uint8_t g = img2x.pixels[i + 1];
        uint8_t r = img2x.pixels[i + 2];
        uint8_t a = img2x.pixels[i + 3];
        if (a > 200) ++opaque_pixels;
        if (b > a || g > a || r > a) premul_valid = false;
    }
    check(opaque_pixels > 80 && premul_valid,
          "rasterize_cursor: non-empty alpha & valid premultiplied BGRA8888 invariant");

    // Verify every ShapeKind renders a non-empty centered image
    const ShapeKind all_shapes[] = {
        ShapeKind::Default, ShapeKind::Text, ShapeKind::Pointer,
        ShapeKind::ResizeEW, ShapeKind::ResizeNS, ShapeKind::ResizeNESW, ShapeKind::ResizeNWSE,
        ShapeKind::Move, ShapeKind::Grab, ShapeKind::Grabbing,
        ShapeKind::Crosshair, ShapeKind::NotAllowed, ShapeKind::Wait,
    };
    bool all_non_empty = true;
    for (ShapeKind sk : all_shapes) {
        MorphFrame sf{};
        sf.from = sk;
        sf.to = sk;
        sf.raw_progress = 1.0f;
        sf.eased_progress = 1.0f;
        RasterImage r = rasterize_cursor(sf, pal, 32, 1.0f, PixelFormat::StraightRGBA8888);
        int solid = 0;
        for (size_t i = 3; i < r.pixels.size(); i += 4) {
            if (r.pixels[i] > 200) ++solid;
        }
        if (solid < 25) all_non_empty = false;
    }
    check(all_non_empty, "rasterize_cursor: all 13 shapes render visible solid silhouettes");
}

MorphFrame settled(ShapeKind k) {
    MorphFrame f{};
    f.from = k;
    f.to = k;
    return f;
}

MorphFrame between(ShapeKind a, ShapeKind b, float t) {
    MorphFrame f{};
    f.from = a;
    f.to = b;
    f.raw_progress = t;
    f.eased_progress = t;
    return f;
}

MorphFrame blend_between(ShapeKind a, ShapeKind b, float t) {
    MorphFrame f = between(a, b, t);
    f.style = MorphStyle::Blend;
    return f;
}

Rgba pixel_at(const RasterImage& img, int x, int y) {
    const size_t i = (static_cast<size_t>(y) * static_cast<size_t>(img.width) + static_cast<size_t>(x)) * 4;
    return Rgba{img.pixels[i], img.pixels[i + 1], img.pixels[i + 2], img.pixels[i + 3]};
}

void test_display_scaling() {
    struct Case { float scale; int px; };
    for (const Case c : {Case{1.0f, 24}, Case{1.25f, 30}, Case{1.5f, 36}, Case{2.0f, 48}}) {
        const CursorMetrics m = compute_cursor_metrics(24, c.scale);
        const RasterImage img = rasterize_cursor(settled(ShapeKind::Default), Palette{}, m.logical_size, m.display_scale);
        const Vec2 hs = logical_hotspot(img.hotspot_x, img.hotspot_y, m);
        const std::string tag = "scaling " + std::to_string(c.scale) + "x: ";
        check(m.pixel_size == c.px && img.width == c.px && img.height == c.px, (tag + "buffer pixel size").c_str());
        check(near(static_cast<float>(img.width) / m.buffer_scale, 24.0f), (tag + "logical size preserved").c_str());
        check(near(img.hotspot_x, static_cast<float>(c.px) / 2.0f) && near(hs.x, 12.0f) && near(hs.y, 12.0f),
              (tag + "hotspot in buffer and logical pixels").c_str());
    }

    // A size that rounds to a whole pixel still maps back to the exact logical size.
    const CursorMetrics odd = compute_cursor_metrics(25, 1.25f);
    check(odd.pixel_size == 31 && near(static_cast<float>(odd.pixel_size) / odd.buffer_scale, 25.0f),
          "scaling: rounded buffer keeps exact logical size");
    const Vec2 odd_hs = logical_hotspot(15.5f, 15.5f, odd);
    check(near(odd_hs.x, 12.5f) && near(odd_hs.y, 12.5f), "scaling: rounded buffer hotspot stays centered");

    check(near(select_display_scale(1.5f, {1.0f, 1.5f, 2.0f}), 1.5f), "scaling: uses the display under the pointer");
    check(near(select_display_scale(0.0f, {1.0f, 2.0f}), 2.0f), "scaling: falls back to the highest display scale");
    check(near(select_display_scale(0.0f, {}), 1.0f), "scaling: 1x with no displays");
    check(near(sanitize_display_scale(8.0f), kMaxDisplayScale) && near(sanitize_display_scale(-1.0f), 1.0f),
          "scaling: clamps out-of-range scales");

    check(compositor_cursor_size(36.0f, {1.0f, 1.5f}) == 24 && compositor_cursor_size(64.0f, {2.0f}) == 32 &&
          compositor_cursor_size(24.0f, {0.8f}) == 24 && compositor_cursor_size(0.0f, {}) == 32,
          "scaling: recovers Hyprland's cursor size");
    check(resolve_logical_size(0, 32) == 32 && resolve_logical_size(20, 32) == 20 &&
          resolve_logical_size(4, 32) == kMinLogicalSize && resolve_logical_size(500, 32) == kMaxLogicalSize,
          "scaling: explicit size wins");
    check(kDefaultLogicalSize == 32 && resolve_logical_size(0, 24) == 32 && resolve_logical_size(0, 0) == 32 &&
          resolve_logical_size(-1, 24) == 32,
          "scaling: size 0 uses the larger 32 px default while Hyprland's cursor size is 24 (#512)");
    check(resolve_logical_size(0, 40) == 40 && resolve_logical_size(0, 16) == 16 && resolve_logical_size(0, 28) == 28,
          "scaling: size 0 follows a changed Hyprland cursor size");
    check(resolve_logical_size(24, 24) == 24 && resolve_logical_size(20, 24) == 20 && resolve_logical_size(48, 24) == 48,
          "scaling: explicit size > 0 overrides the larger default");

    // Auto size (size = 0) on the shipped Hyprland cursor size, including 3840x2160 at 1.5x.
    const int auto_logical = resolve_logical_size(0, compositor_cursor_size(24.0f * 1.5f, {1.0f, 1.5f}));
    struct AutoCase { float scale; int px; };
    bool auto_ok = auto_logical == 32;
    for (const AutoCase c : {AutoCase{1.0f, 32}, AutoCase{1.5f, 48}, AutoCase{2.0f, 64}}) {
        const CursorMetrics m = compute_cursor_metrics(auto_logical, c.scale);
        const RasterImage img = rasterize_cursor(settled(ShapeKind::Default), Palette{}, m.logical_size, m.display_scale);
        auto_ok = auto_ok && m.pixel_size == c.px && img.width == c.px && img.height == c.px &&
                  near(img.hotspot_x, static_cast<float>(c.px) / 2.0f);
    }
    check(auto_ok, "scaling: size 0 renders 32 px at 1x, 48 px at 1.5x (4K), and 64 px at 2x");

    CursorMetricsTracker tracker;
    check(!tracker.valid() && tracker.update(compute_cursor_metrics(24, 1.0f)), "scaling: first metrics recorded");
    check(!tracker.update(compute_cursor_metrics(24, 1.0f)), "scaling: unchanged display does not re-render");
    check(tracker.update(compute_cursor_metrics(24, 1.5f)) && tracker.current().pixel_size == 36,
          "scaling: live display scale change re-renders");
    check(tracker.update(compute_cursor_metrics(32, 1.5f)) && tracker.current().pixel_size == 48,
          "scaling: live cursor size change re-renders");
}

void test_default_and_pointer() {
    Palette pal{};
    const ShapeStyle def = style_for_shape(ShapeKind::Default, pal);
    const ShapeStyle ptr = style_for_shape(ShapeKind::Pointer, pal);
    check(def.fill == pal.primary && ptr.fill == pal.tertiary && def.outline == ptr.outline,
          "default/pointer: primary vs tertiary fill with a shared outline");

    Palette mixed{};
    mixed.surface = Rgba{0xf8, 0xf8, 0xfc, 0xff};
    mixed.primary = Rgba{0x20, 0x30, 0x80, 0xff};
    mixed.tertiary = Rgba{0xe0, 0xe0, 0xf0, 0xff};
    check(style_for_shape(ShapeKind::Default, mixed).outline == style_for_shape(ShapeKind::Pointer, mixed).outline,
          "default/pointer: outline never flips between the two");

    bool same_ring = true;
    for (int i = 0; i < 64; ++i) {
        const float a = static_cast<float>(i) * 6.2831853f / 64.0f;
        for (float r : {0.36f, 0.46f, 0.55f, 0.7f}) {
            const float x = std::cos(a) * r, y = std::sin(a) * r;
            if (!near(eval_shape_sdf(ShapeKind::Default, x, y), eval_shape_sdf(ShapeKind::Pointer, x, y)))
                same_ring = false;
        }
    }
    check(same_ring, "default/pointer: identical ring outline");
    check(eval_shape_sdf(ShapeKind::Default, 0.0f, 0.0f) > 0.3f && eval_shape_sdf(ShapeKind::Pointer, 0.0f, 0.0f) < 0.0f,
          "default/pointer: center dot only on pointer");

    const RasterImage di = rasterize_cursor(settled(ShapeKind::Default), pal, 64, 1.0f, PixelFormat::StraightRGBA8888);
    const RasterImage pi = rasterize_cursor(settled(ShapeKind::Pointer), pal, 64, 1.0f, PixelFormat::StraightRGBA8888);
    const int ring_x = 32 + static_cast<int>(0.46f * 32.0f);
    check(pixel_at(di, 32, 32).a == 0 && pixel_at(pi, 32, 32) == pal.tertiary, "default/pointer: rendered center");
    check(pixel_at(di, ring_x, 32) == pal.primary && pixel_at(pi, ring_x, 32) == pal.primary,
          "default/pointer: pointer ring keeps the default primary color (#540)");

    bool alpha_match = true;
    for (int y = 0; y < 64; ++y)
        for (int x = 0; x < 64; ++x) {
            const float nx = (static_cast<float>(x) + 0.5f) / 32.0f - 1.0f;
            const float ny = (static_cast<float>(y) + 0.5f) / 32.0f - 1.0f;
            if (std::hypot(nx, ny) > 0.4f && pixel_at(di, x, y).a != pixel_at(pi, x, y).a)
                alpha_match = false;
        }
    check(alpha_match, "default/pointer: rendered silhouettes match");

    MorphController mc(160.0);
    mc.set_shape(ShapeKind::Default, 0.0);
    mc.set_shape(ShapeKind::Pointer, 0.0);
    const MorphFrame mid = mc.sample(80.0);
    check(mid.animating && near(mid.scale_pulse, 1.0f), "default/pointer: transition keeps the ring still");

    float prev = 1e9f;
    bool grows = true, ring_fixed = true;
    for (int i = 1; i < 20; ++i) {
        const float t = static_cast<float>(i) / 20.0f;
        const MorphFrame f = between(ShapeKind::Default, ShapeKind::Pointer, t);
        const float d = eval_morph_sdf(f, 0.0f, 0.0f);
        if (d >= prev) grows = false;
        prev = d;
        if (!near(eval_morph_sdf(f, 0.46f, 0.0f), eval_shape_sdf(ShapeKind::Default, 0.46f, 0.0f)))
            ring_fixed = false;
        const MorphFrame back = between(ShapeKind::Pointer, ShapeKind::Default, 1.0f - t);
        if (!near(eval_morph_sdf(back, 0.0f, 0.0f), d, 1e-3f)) grows = false;
    }
    check(grows && ring_fixed, "default/pointer: dot grows smoothly inside a fixed ring");
    check(eval_morph_sdf(between(ShapeKind::Default, ShapeKind::Pointer, 0.6f), 0.0f, 0.0f) < 0.0f,
          "default/pointer: dot is visible mid-transition");

    const RasterImage start = rasterize_cursor(between(ShapeKind::Default, ShapeKind::Pointer, 0.001f), pal, 64, 1.0f, PixelFormat::StraightRGBA8888);
    check(pixel_at(start, 32, 32).a == 0, "default/pointer: no dot pops in at the start");
    const RasterImage half = rasterize_cursor(between(ShapeKind::Default, ShapeKind::Pointer, 0.5f), pal, 64, 1.0f, PixelFormat::StraightRGBA8888);
    check(pixel_at(half, ring_x, 32) == pal.primary, "default/pointer: ring stays primary through the transition (#540)");
}

bool close_rgba(Rgba a, Rgba b, int tol = 2) {
    return std::abs(int(a.r) - int(b.r)) <= tol && std::abs(int(a.g) - int(b.g)) <= tol &&
           std::abs(int(a.b) - int(b.b)) <= tol && std::abs(int(a.a) - int(b.a)) <= tol;
}

Rgba ring_pixel(const RasterImage& img) {
    const int c = img.width / 2;
    return pixel_at(img, c + static_cast<int>(std::lround(0.46f * static_cast<float>(c))), c);
}

Rgba center_pixel(const RasterImage& img) {
    return pixel_at(img, img.width / 2, img.height / 2);
}

float pixel_radius(const RasterImage& img, int x, int y) {
    const float half = static_cast<float>(img.width) / 2.0f;
    const float nx = (static_cast<float>(x) + 0.5f) / half - 1.0f;
    const float ny = (static_cast<float>(y) + 0.5f) / half - 1.0f;
    return std::hypot(nx, ny);
}

float smoothstep_t(float e0, float e1, float x) {
    const float t = std::clamp((x - e0) / (e1 - e0), 0.0f, 1.0f);
    return t * t * (3.0f - 2.0f * t);
}

// Dot weight used by the rasterizer: 1 on the center dot, 0 on the outer ring.
float dot_weight_at(float r) {
    return 1.0f - smoothstep_t(0.235f, 0.297f, r);
}

int channel_diff(Rgba a, Rgba b) {
    return std::max({std::abs(int(a.r) - int(b.r)), std::abs(int(a.g) - int(b.g)), std::abs(int(a.b) - int(b.b))});
}

// True when c lies on the segment from 'outline' to 'fill' (fill antialiased over its outline),
// or is the fill itself.
bool on_fill_outline_segment(Rgba c, Rgba fill, Rgba outline, int tol = 4) {
    if (channel_diff(c, fill) <= tol) return true;
    const float fx = float(fill.r) - float(outline.r);
    const float fy = float(fill.g) - float(outline.g);
    const float fz = float(fill.b) - float(outline.b);
    const float denom = fx * fx + fy * fy + fz * fz;
    if (denom < 1.0f) return channel_diff(c, outline) <= tol;
    float a = ((float(c.r) - float(outline.r)) * fx + (float(c.g) - float(outline.g)) * fy +
               (float(c.b) - float(outline.b)) * fz) / denom;
    a = std::clamp(a, 0.0f, 1.0f);
    const Rgba proj{
        static_cast<uint8_t>(std::lround(float(outline.r) + fx * a)),
        static_cast<uint8_t>(std::lround(float(outline.g) + fy * a)),
        static_cast<uint8_t>(std::lround(float(outline.b) + fz * a)),
        255,
    };
    return channel_diff(c, proj) <= tol;
}

void test_pointer_two_tone() {
    const auto render = [](const MorphFrame& f, const Palette& pal, int size = 64) {
        return rasterize_cursor(f, pal, size, 1.0f, PixelFormat::StraightRGBA8888);
    };

    Palette pal{};
    const RasterImage pi = render(settled(ShapeKind::Pointer), pal);
    check(close_rgba(ring_pixel(pi), pal.primary) && close_rgba(center_pixel(pi), pal.tertiary),
          "two-tone pointer: settled ring is primary and center dot is tertiary (#540)");

    // Light theme where tertiary needs a different outline than primary.
    Palette mixed{};
    mixed.surface = Rgba{0xf8, 0xf8, 0xfc, 0xff};
    mixed.primary = Rgba{0x20, 0x30, 0x80, 0xff};
    mixed.tertiary = Rgba{0xe0, 0xe0, 0xf0, 0xff};
    const RasterImage mi = render(settled(ShapeKind::Pointer), mixed);
    const Rgba ring_outline = style_for_shape(ShapeKind::Default, mixed).outline;
    const Rgba dot_outline = contrasting_outline(mixed.tertiary, mixed);
    const Rgba dot_edge = pixel_at(mi, 38, 32);  // radius ~0.20, just outside the dot
    const Rgba ring_edge = pixel_at(mi, 50, 32); // radius ~0.58, just outside the ring
    check(ring_outline != dot_outline && close_rgba(dot_edge, dot_outline, 3) && close_rgba(ring_edge, ring_outline, 3),
          "two-tone pointer: dot and ring outlines each contrast with their own fill (#540)");
    check(close_rgba(ring_pixel(mi), mixed.primary) && close_rgba(center_pixel(mi), mixed.tertiary),
          "two-tone pointer: light theme keeps primary ring and tertiary dot (#540)");

    // Sample by how far the dot has grown: 0.5 and 0.75 of the way from Default to Pointer.
    bool dp_ok = true;
    const Rgba pal_outline = style_for_shape(ShapeKind::Default, pal).outline;
    for (float amount : {0.5f, 0.75f}) {
        for (const MorphFrame& f : {between(ShapeKind::Default, ShapeKind::Pointer, amount),
                                   between(ShapeKind::Pointer, ShapeKind::Default, 1.0f - amount)}) {
            const RasterImage img = render(f, pal);
            if (!close_rgba(ring_pixel(img), pal.primary)) dp_ok = false;
            // The dot is small at amount 0.5, so its center is antialiased over its outline;
            // every opaque pixel near the center must still lie between tertiary and that outline.
            int seen = 0;
            for (int y = 0; y < img.height; ++y)
                for (int x = 0; x < img.width; ++x) {
                    const Rgba c = pixel_at(img, x, y);
                    if (pixel_radius(img, x, y) > 0.03f || c.a != 255) continue;
                    ++seen;
                    if (!on_fill_outline_segment(c, pal.tertiary, pal_outline)) dp_ok = false;
                }
            if (seen == 0) dp_ok = false;
            if (amount >= 0.75f && !close_rgba(center_pixel(img), pal.tertiary)) dp_ok = false;
        }
    }
    check(dp_ok, "two-tone pointer: Default <-> Pointer keeps a primary ring and a tertiary dot mid-morph (#540)");

    bool other_ok = true;
    int checked = 0;
    for (ShapeKind other : {ShapeKind::Text, ShapeKind::ResizeNS, ShapeKind::Grab, ShapeKind::NotAllowed}) {
        const ShapeStyle os = style_for_shape(other, pal);
        const Rgba of = os.fill;
        for (float t : {0.25f, 0.5f, 0.75f}) {
            for (const auto& ends : {std::pair{ShapeKind::Pointer, other}, std::pair{other, ShapeKind::Pointer}}) {
                const RasterImage img = render(blend_between(ends.first, ends.second, t), pal);
                const bool from_ptr = ends.first == ShapeKind::Pointer;
                const Rgba ring_want = from_ptr ? lerp_rgba(pal.primary, of, t) : lerp_rgba(of, pal.primary, t);
                const Rgba dot_want = from_ptr ? lerp_rgba(pal.tertiary, of, t) : lerp_rgba(of, pal.tertiary, t);
                const Rgba ring_ol = lerp_rgba(style_for_shape(ShapeKind::Pointer, pal).outline, os.outline, from_ptr ? t : 1.0f - t);
                const Rgba dot_ol = lerp_rgba(contrasting_outline(pal.tertiary, pal), os.outline, from_ptr ? t : 1.0f - t);
                for (int y = 0; y < img.height; ++y)
                    for (int x = 0; x < img.width; ++x) {
                        const Rgba c = pixel_at(img, x, y);
                        if (c.a != 255) continue;
                        const float w = dot_weight_at(pixel_radius(img, x, y));
                        const Rgba fill = lerp_rgba(ring_want, dot_want, w);
                        const Rgba outline = lerp_rgba(ring_ol, dot_ol, w);
                        ++checked;
                        // Opaque pixels are fill, outline, or fill antialiased over outline.
                        if (!on_fill_outline_segment(c, fill, outline, 5) && channel_diff(c, outline) > 5)
                            other_ok = false;
                    }
            }
        }
        const RasterImage base = render(settled(other), pal);
        if (render(between(ShapeKind::Pointer, other, 1.0f), pal).pixels != base.pixels) other_ok = false;
        if (render(between(other, ShapeKind::Pointer, 0.0f), pal).pixels != base.pixels) other_ok = false;
    }
    check(other_ok && checked > 0,
          "two-tone pointer: Pointer <-> other shapes blend ring and dot colors cleanly (#540)");
}

enum class Ink { Clear, Outline, Fill };

Ink ink_at(const RasterImage& img, int x, int y) {
    if (x < 0 || y < 0 || x >= img.width || y >= img.height) return Ink::Clear;
    const Rgba p = pixel_at(img, x, y);
    if (p.a < 128) return Ink::Clear;
    const int lum = (static_cast<int>(p.r) + static_cast<int>(p.g) + static_cast<int>(p.b)) / 3;
    return lum < 80 ? Ink::Outline : Ink::Fill;
}

// Ink at a normalized point of a settled shape rendered at 128 px.
Ink ink_norm(ShapeKind k, float nx, float ny, int size = 128) {
    const RasterImage img = rasterize_cursor(settled(k), Palette{}, size, 1.0f, PixelFormat::StraightRGBA8888);
    const int x = static_cast<int>(std::lround((nx + 1.0f) * 0.5f * static_cast<float>(img.width) - 0.5f));
    const int y = static_cast<int>(std::lround((ny + 1.0f) * 0.5f * static_cast<float>(img.height) - 0.5f));
    return ink_at(img, x, y);
}

// Largest |coordinate| of any pixel with visible alpha (body, outline, or shadow) for a frame.
float visible_box_extent(const MorphFrame& f, int logical, float scale) {
    const RasterImage img = rasterize_cursor(f, Palette{}, logical, scale, PixelFormat::StraightRGBA8888);
    float ext = 0.0f;
    for (int y = 0; y < img.height; ++y)
        for (int x = 0; x < img.width; ++x) {
            if (pixel_at(img, x, y).a < 8) continue;
            const float nx = (static_cast<float>(x) + 0.5f) * 2.0f / static_cast<float>(img.width) - 1.0f;
            const float ny = (static_cast<float>(y) + 0.5f) * 2.0f / static_cast<float>(img.height) - 1.0f;
            ext = std::max(ext, std::max(std::abs(nx), std::abs(ny)));
        }
    return ext;
}

// The body and its dark outline (alpha > 128) stay off the buffer edge, and only a faint
// tail of the drop shadow (alpha <= 72) may reach the edge at an explicit size of 24.
bool border_clear(const MorphFrame& f, int logical, float scale) {
    const RasterImage img = rasterize_cursor(f, Palette{}, logical, scale, PixelFormat::StraightRGBA8888);
    auto ok = [&](int x, int y) {
        const uint8_t a = pixel_at(img, x, y).a;
        return a <= 72;
    };
    for (int i = 0; i < img.width; ++i) {
        if (!ok(i, 0) || !ok(i, img.height - 1) || !ok(0, i) || !ok(img.width - 1, i)) return false;
    }
    for (int y = 0; y < img.height; ++y)
        for (int x = 0; x < img.width; ++x)
            if (pixel_at(img, x, y).a > 128 && (x == 0 || y == 0 || x == img.width - 1 || y == img.height - 1))
                return false;
    return true;
}

// Body extent (SDF <= 0) along a unit direction from the center.
float body_extent(ShapeKind k, float ux, float uy) {
    float e = 0.0f;
    for (int i = 0; i <= 4000; ++i) {
        const float s = static_cast<float>(i) / 4000.0f * 1.2f;
        if (eval_shape_sdf(k, ux * s, uy * s) <= 0.0f) e = s;
    }
    return e;
}

// Zero crossings of the SDF along a ray from the center (band edges).
std::vector<float> ray_crossings(ShapeKind k, float ux, float uy) {
    std::vector<float> out;
    float prev = eval_shape_sdf(k, 0.0f, 0.0f);
    for (int i = 1; i <= 6000; ++i) {
        const float s = static_cast<float>(i) / 6000.0f * 1.2f;
        const float d = eval_shape_sdf(k, ux * s, uy * s);
        if ((prev > 0.0f) != (d > 0.0f)) out.push_back(s);
        prev = d;
    }
    return out;
}

// Outermost point (SDF <= 0) of shape k along the line through 'origin' in unit direction (ux, uy).
float outer_hit(ShapeKind k, float ox, float oy, float ux, float uy) {
    float e = 0.0f;
    for (int i = 0; i <= 6000; ++i) {
        const float s = static_cast<float>(i) / 6000.0f * 1.6f;
        if (eval_shape_sdf(k, ox + ux * s, oy + uy * s) <= 0.0f) e = s;
    }
    return e;
}

// Half-width of the body across the long axis, at distance 'along' from the center.
float half_width_at(ShapeKind k, float ux, float uy, float along) {
    return outer_hit(k, ux * along, uy * along, -uy, ux);
}

void test_resize_vesica() {
    struct Case { ShapeKind k; float angle; const char* name; };
    const Case cases[] = {
        {ShapeKind::ResizeNS, 1.5707963f, "ns"},
        {ShapeKind::ResizeEW, 0.0f, "ew"},
        {ShapeKind::ResizeNWSE, 0.7853982f, "nwse"},
        {ShapeKind::ResizeNESW, -0.7853982f, "nesw"},
    };
    // Outer vesica: half-height 0.72, half-width 0.72 / 2.2. Its arcs are circles of radius
    // outer_r centered at +/-center_d on the short axis; the cutout arcs share those centers.
    constexpr float outer_h = 0.72f;
    constexpr float outer_w = outer_h / 2.2f;
    constexpr float outer_r = (outer_h * outer_h / outer_w + outer_w) / 2.0f;
    constexpr float center_d = outer_r - outer_w;
    constexpr float band = 2.0f * 0.088f;
    constexpr float inner_r = outer_r - band;

    for (const Case& c : cases) {
        const std::string tag = std::string("resize ") + c.name + ": ";
        const float ux = std::cos(c.angle), uy = std::sin(c.angle);   // long axis
        const float vx = -uy, vy = ux;                               // short axis
        const float len = body_extent(c.k, ux, uy);
        const float wid = body_extent(c.k, vx, vy);
        const float ratio = len / wid;
        check(near(len, outer_h, 0.005f) && near(wid, outer_w, 0.005f) && ratio > 2.1f && ratio < 2.3f,
              (tag + "tall hollow vesica, aspect ~1:2.2").c_str());
        check(eval_shape_sdf(c.k, 0.0f, 0.0f) > 0.1f && ink_norm(c.k, 0.0f, 0.0f) == Ink::Clear,
              (tag + "hollow center").c_str());

        // Rounded tips: just below each tip the outer half-width follows a circular cap of
        // radius tip_r (it grows like a square root), so the end is visibly rounded rather
        // than a sharp spike, while staying much narrower than the middle so the vesica taper remains.
        constexpr float outer_tip_r = 0.048f;
        constexpr float inner_tip_r = 0.022f;
        bool rounded = true, not_blunt = true;
        for (float sgn : {1.0f, -1.0f}) {
            const float tip = body_extent(c.k, sgn * ux, sgn * uy);
            // Close to the tip so both samples stay on the outer_tip_r circular cap.
            for (float s : {0.008f, 0.016f}) {
                const float hw = half_width_at(c.k, sgn * ux, sgn * uy, sgn * (tip - s));
                const float circle = std::sqrt(std::max(2.0f * outer_tip_r * s - s * s, 0.0f));
                if (!near(hw, circle, 0.006f)) rounded = false;
                // A sharp point would be near 0.009 at s = 0.008.
                if (!(hw > 0.018f)) rounded = false;
            }
            const float hw_cap = half_width_at(c.k, sgn * ux, sgn * uy, sgn * (tip - 0.04f));
            if (!(hw_cap < wid * 0.45f)) not_blunt = false;
        }
        check(rounded, (tag + "smoothly rounded tips at both ends").c_str());
        check(not_blunt, (tag + "rounded tips still taper well below the middle width").c_str());

        // Curved sides with no flat parallel middle: away from the rounded caps the outer edge
        // lies on the offset vesica's circular arc and narrows steadily toward each tip.
        constexpr float base_h = outer_h - outer_tip_r;
        constexpr float base_w = outer_w - outer_tip_r;
        constexpr float base_r = (base_h * base_h / base_w + base_w) / 2.0f;
        constexpr float base_d = base_r - base_w;
        constexpr float side_r = base_r + outer_tip_r;
        bool on_arc = true, narrowing = true;
        float prev_hw = 1e9f;
        for (int i = 0; i <= 12; ++i) {
            const float along = base_h * 0.85f * static_cast<float>(i) / 12.0f;
            const float hw = half_width_at(c.k, ux, uy, along);
            // Point on the outer edge, relative to the base arc center at -base_d on the short axis.
            const float px = vx * (hw + base_d), py = vy * (hw + base_d);
            const float qx = ux * along, qy = uy * along;
            if (!near(std::hypot(px + qx, py + qy), side_r, 0.004f)) on_arc = false;
            if (i > 0 && hw > prev_hw + 0.001f) narrowing = false;
            prev_hw = hw;
        }
        const float hw_mid = half_width_at(c.k, ux, uy, 0.0f);
        const float hw_quarter = half_width_at(c.k, ux, uy, outer_h * 0.3f);
        check(on_arc, (tag + "sides follow the offset vesica's circular arcs").c_str());
        check(narrowing && hw_quarter < hw_mid - 0.015f,
              (tag + "sides curve continuously with no flat parallel middle").c_str());

        // Band thickness at the middle of each side matches the base ring.
        const auto side_hits = ray_crossings(c.k, vx, vy);
        check(side_hits.size() == 2 && near(side_hits[1] - side_hits[0], band, 0.006f),
              (tag + "middle band thickness matching the base ring").c_str());

        // Hollow cutout is a vesica whose tips are rounded by the smaller inner tip radius.
        // Sample close to the tip so both samples stay on the inner_tip_r circular cap.
        const auto axis_hits = ray_crossings(c.k, ux, uy);
        const float inner_tip = axis_hits.size() == 2 ? axis_hits[0] : 0.0f;
        const float expected_inner_tip = std::sqrt(inner_r * inner_r - center_d * center_d);
        bool hole_rounded = axis_hits.size() == 2 && near(inner_tip, expected_inner_tip, 0.005f);
        for (float s_tip : {0.006f, 0.012f}) {
            const float along = inner_tip - s_tip;
            float e = 0.0f;
            for (int i = 0; i <= 4000; ++i) {
                const float s = static_cast<float>(i) / 4000.0f * 0.5f;
                if (eval_shape_sdf(c.k, ux * along + vx * s, uy * along + vy * s) > 0.0f) e = s;
                else break;
            }
            const float circle = std::sqrt(std::max(2.0f * inner_tip_r * s_tip - s_tip * s_tip, 0.0f));
            // A sharp cutout tip would be near 0.004 at s_tip = 0.006.
            if (!near(e, circle, 0.004f) || !(e > 0.010f)) hole_rounded = false;
        }
        check(hole_rounded, (tag + "hollow cutout is a vesica with rounded tips").c_str());

        // Rendered: dark outer outline, colored band, dark inner outline, hollow middle, on both axes.
        auto runs_along = [&](float dx, float dy) {
            std::vector<Ink> runs;
            for (int i = 0; i <= 240; ++i) {
                const float s = static_cast<float>(i) / 240.0f;
                const Ink v = ink_norm(c.k, dx * s, dy * s);
                if (runs.empty() || runs.back() != v) runs.push_back(v);
            }
            return runs;
        };
        auto expect_ring_runs = [](const std::vector<Ink>& runs) {
            return runs.size() == 5 && runs[0] == Ink::Clear && runs[1] == Ink::Outline && runs[2] == Ink::Fill &&
                   runs[3] == Ink::Outline && runs[4] == Ink::Clear;
        };
        check(expect_ring_runs(runs_along(vx, vy)) && expect_ring_runs(runs_along(-vx, -vy)) &&
              expect_ring_runs(runs_along(ux, uy)) && expect_ring_runs(runs_along(-ux, -uy)),
              (tag + "dark outer and inner outlines around the colored band").c_str());

        // Same vesica rotated: compare against the vertical vesica rotated into this orientation.
        bool rotated_same = true;
        for (int i = 0; i <= 40; ++i)
            for (int j = 0; j <= 40; ++j) {
                const float x = -1.0f + 2.0f * static_cast<float>(i) / 40.0f;
                const float y = -1.0f + 2.0f * static_cast<float>(j) / 40.0f;
                const float along = x * ux + y * uy;
                const float across = x * vx + y * vy;
                if (!near(eval_shape_sdf(c.k, x, y), eval_shape_sdf(ShapeKind::ResizeNS, across, along), 1e-4f))
                    rotated_same = false;
            }
        check(rotated_same, (tag + "is the vertical vesica rotated onto its axis").c_str());

        bool symmetric = true;
        for (int i = 0; i <= 20; ++i)
            for (int j = 0; j <= 20; ++j) {
                const float x = static_cast<float>(i) / 20.0f, y = static_cast<float>(j) / 20.0f;
                const float d = eval_shape_sdf(c.k, x, y);
                if (!near(d, eval_shape_sdf(c.k, -x, -y), 1e-4f)) symmetric = false;
            }
        check(symmetric, (tag + "point symmetric").c_str());
    }

    // 90-degree relationship between vertical and horizontal, and between the diagonals.
    bool ew_rot = true, diag_rot = true;
    for (int i = 0; i <= 30; ++i)
        for (int j = 0; j <= 30; ++j) {
            const float x = -1.0f + 2.0f * static_cast<float>(i) / 30.0f;
            const float y = -1.0f + 2.0f * static_cast<float>(j) / 30.0f;
            if (!near(eval_shape_sdf(ShapeKind::ResizeEW, x, y), eval_shape_sdf(ShapeKind::ResizeNS, -y, x), 1e-4f))
                ew_rot = false;
            // NESW is NWSE mirrored across the x axis
            if (!near(eval_shape_sdf(ShapeKind::ResizeNESW, x, y), eval_shape_sdf(ShapeKind::ResizeNWSE, x, -y), 1e-4f))
                diag_rot = false;
        }
    check(ew_rot, "resize ew: vertical vesica rotated 90 degrees");
    check(diag_rot, "resize diagonals: +45 and -45 degree vesicas mirror each other");
}

void test_text_line() {
    const ShapeKind k = ShapeKind::Text;
    constexpr float half_w = 0.088f;  // base ring band half-width
    constexpr float half_h = 0.58f;
    check(eval_shape_sdf(k, 0.0f, 0.0f) < 0.0f && ink_norm(k, 0.0f, 0.0f) == Ink::Fill,
          "text: solid line, not hollow");

    const float top = body_extent(k, 0.0f, -1.0f);
    const float bottom = body_extent(k, 0.0f, 1.0f);
    const float wid = body_extent(k, 1.0f, 0.0f);
    check(near(top, half_h, 0.005f) && near(bottom, half_h, 0.005f) && near(wid, half_w, 0.003f) &&
          top / wid > 6.0f,
          "text: slim vertical line, width matches the ring band");

    // Height (#537): equal to or just taller than the default ring's outer edge, well under the old 0.72.
    const float ring_outer = body_extent(ShapeKind::Default, 0.0f, -1.0f);
    check(near(ring_outer, 0.548f, 0.005f) && top >= ring_outer - 0.003f && top <= ring_outer * 1.10f &&
              top < 0.72f * 0.9f,
          "text: height is just taller than the default ring and well under the old 0.72");

    // Straight stem: the width is constant along the straight part, with no flare.
    const float stem_a = half_h - half_w;
    bool straight = true;
    for (int i = -10; i <= 10; ++i) {
        const float y = stem_a * static_cast<float>(i) / 10.0f;
        if (!near(half_width_at(k, 0.0f, 1.0f, y), half_w, 0.003f)) straight = false;
    }
    check(straight, "text: straight sides with no flare");

    // No notch: the center of each end reaches as far as any point beside it.
    bool no_notch = true;
    for (float sgn : {-1.0f, 1.0f}) {
        for (int i = 0; i <= 40; ++i) {
            const float x = half_w * static_cast<float>(i) / 40.0f;
            float e = 0.0f;
            for (int j = 0; j <= 2000; ++j) {
                const float s = static_cast<float>(j) / 2000.0f * 1.2f;
                if (eval_shape_sdf(k, x, sgn * s) <= 0.0f) e = s;
            }
            if (e > top + 0.003f) no_notch = false;
        }
    }
    check(no_notch, "text: no notch at the top or bottom ends");

    // Rounded tips: near a rounded end the half-width grows like a semicircle (fast, as a square root).
    bool rounded = true;
    for (float sgn : {-1.0f, 1.0f}) {
        const float hw = half_width_at(k, 0.0f, 1.0f, sgn * (top - 0.015f));
        const float circle = std::sqrt(std::max(half_w * half_w - (half_w - 0.015f) * (half_w - 0.015f), 0.0f));
        if (!(near(hw, circle, 0.004f) && hw > 0.035f && hw < half_w)) rounded = false;
    }
    check(rounded, "text: rounded tips");

    bool symmetric = true;
    for (int i = 0; i <= 20; ++i)
        for (int j = 0; j <= 20; ++j) {
            const float x = static_cast<float>(i) / 20.0f, y = static_cast<float>(j) / 20.0f;
            const float d = eval_shape_sdf(k, x, y);
            if (!near(d, eval_shape_sdf(k, -x, y), 1e-3f) || !near(d, eval_shape_sdf(k, x, -y), 1e-3f))
                symmetric = false;
        }
    check(symmetric, "text: symmetric on both axes");

    // Dark outer outline around the solid fill at the middle.
    std::vector<Ink> runs;
    for (int i = 0; i <= 240; ++i) {
        const Ink v = ink_norm(k, static_cast<float>(i) / 240.0f, 0.0f);
        if (runs.empty() || runs.back() != v) runs.push_back(v);
    }
    check(runs.size() == 3 && runs[0] == Ink::Fill && runs[1] == Ink::Outline && runs[2] == Ink::Clear,
          "text: dark outer outline around the solid body");
    const Vec2 hs = style_for_shape(k, Palette{}).hotspot;
    check(near(hs.x, 0.5f) && near(hs.y, 0.5f), "text: centered hotspot");
}

void test_move_lobed_ring() {
    const ShapeKind k = ShapeKind::Move;
    constexpr float q = 0.70710678f;
    check(eval_shape_sdf(k, 0.0f, 0.0f) > 0.1f && ink_norm(k, 0.0f, 0.0f) == Ink::Clear, "move: hollow center");

    const float card = body_extent(k, 1.0f, 0.0f);
    const float diag = body_extent(k, q, q);
    check(card > 0.58f && card > diag + 0.1f, "move: N/S/E/W lobes reach further than the diagonal pinches");
    check(diag < body_extent(ShapeKind::Default, q, q) - 0.04f && near(card, body_extent(ShapeKind::Default, 1.0f, 0.0f), 0.1f),
          "move: base ring pinched inward at the diagonals");

    bool four_fold = true, mirror = true;
    for (int i = 0; i <= 30; ++i)
        for (int j = 0; j <= 30; ++j) {
            const float x = -1.0f + 2.0f * static_cast<float>(i) / 30.0f;
            const float y = -1.0f + 2.0f * static_cast<float>(j) / 30.0f;
            const float d = eval_shape_sdf(k, x, y);
            if (!near(d, eval_shape_sdf(k, -y, x), 1e-4f)) four_fold = false;
            if (!near(d, eval_shape_sdf(k, y, x), 1e-4f) || !near(d, eval_shape_sdf(k, -x, y), 1e-4f)) mirror = false;
        }
    check(four_fold && mirror, "move: 4-fold rotational symmetry");

    bool lobes_equal = near(card, body_extent(k, -1.0f, 0.0f), 1e-3f) && near(card, body_extent(k, 0.0f, 1.0f), 1e-3f) &&
                       near(card, body_extent(k, 0.0f, -1.0f), 1e-3f);
    check(lobes_equal, "move: four equal lobes");

    for (const auto& dir : {Vec2{1.0f, 0.0f}, Vec2{q, q}, Vec2{0.0f, 1.0f}}) {
        std::vector<Ink> runs;
        for (int i = 0; i <= 240; ++i) {
            const float s = static_cast<float>(i) / 240.0f;
            const Ink v = ink_norm(k, dir.x * s, dir.y * s);
            if (runs.empty() || runs.back() != v) runs.push_back(v);
        }
        const bool ok = runs.size() == 5 && runs[0] == Ink::Clear && runs[1] == Ink::Outline && runs[2] == Ink::Fill &&
                        runs[3] == Ink::Outline && runs[4] == Ink::Clear;
        check(ok, dir.x == q ? "move: dark outer and inner outlines on a diagonal pinch"
                             : "move: dark outer and inner outlines on a lobe");
    }
}

void test_shape_bounds_and_morphs() {
    const ShapeKind shapes[] = {ShapeKind::Default, ShapeKind::Pointer, ShapeKind::ResizeNS, ShapeKind::ResizeEW,
                                ShapeKind::ResizeNWSE, ShapeKind::ResizeNESW, ShapeKind::Text, ShapeKind::Move};
    bool inside = true, finite = true, visible = true;
    for (ShapeKind k : shapes) {
        for (const auto& m : {Vec2{32.0f, 1.0f}, Vec2{32.0f, 1.5f}, Vec2{32.0f, 2.0f}, Vec2{24.0f, 1.0f}}) {
            const int logical = static_cast<int>(m.x);
            if (!border_clear(settled(k), logical, m.y)) inside = false;
            MorphFrame pulsed = settled(k);
            pulsed.scale_pulse = 1.055f;
            if (!border_clear(pulsed, logical, m.y)) inside = false;
        }
        if (visible_box_extent(settled(k), 64, 1.0f) > 0.9f) inside = false;
    }
    check(inside, "bounds: default, pointer, resize, text, and move stay inside the buffer with margin");

    for (ShapeKind b : shapes) {
        for (ShapeKind a : {ShapeKind::Default, ShapeKind::Pointer}) {
            for (int i = 0; i <= 20; ++i) {
                const float t = static_cast<float>(i) / 20.0f;
                MorphFrame f = between(a, b, t);
                f.scale_pulse = 1.0f + 0.055f * std::sin(3.14159265f * t);
                int solid = 0;
                for (int y = 0; y < 64; ++y)
                    for (int x = 0; x < 64; ++x) {
                        const float nx = (static_cast<float>(x) + 0.5f) / 32.0f - 1.0f;
                        const float ny = (static_cast<float>(y) + 0.5f) / 32.0f - 1.0f;
                        const float d = eval_morph_sdf(f, nx, ny);
                        if (!std::isfinite(d)) finite = false;
                    }
                const RasterImage img = rasterize_cursor(f, Palette{}, 32, 1.5f, PixelFormat::StraightRGBA8888);
                for (size_t p = 3; p < img.pixels.size(); p += 4)
                    if (img.pixels[p] > 200) ++solid;
                if (solid < 20) visible = false;
                if (!border_clear(f, 32, 1.5f)) inside = false;
            }
        }
    }
    check(finite, "morph: no NaN or inf while morphing to the new shapes");
    check(visible, "morph: shapes stay visible throughout morphs from default and pointer");
    check(inside, "morph: intermediate frames stay inside the buffer");
}

void test_new_shape_morphs() {
    Palette pal{};
    bool ok = true;
    for (ShapeKind a : {ShapeKind::Default, ShapeKind::Text, ShapeKind::ResizeEW, ShapeKind::Move}) {
        for (ShapeKind b : {ShapeKind::Text, ShapeKind::Pointer, ShapeKind::ResizeNESW, ShapeKind::Grab}) {
            if (a == b) continue;
            for (float t : {0.25f, 0.5f, 0.75f}) {
                const RasterImage img = rasterize_cursor(between(a, b, t), pal, 32, 1.0f, PixelFormat::StraightRGBA8888);
                int solid = 0;
                for (size_t i = 3; i < img.pixels.size(); i += 4)
                    if (img.pixels[i] > 200) ++solid;
                if (solid < 20) ok = false;
            }
        }
    }
    check(ok, "morph: new shapes stay visible mid-transition");
}

// #529: during morphs the outline and drop shadow must hug the visible morphed
// silhouette instead of smearing across empty space.
void test_morph_outline_shadow_tight() {
    const Palette pal{};
    const ShapeKind shapes[] = {ShapeKind::Default, ShapeKind::Text,     ShapeKind::Pointer,  ShapeKind::ResizeNS,
                                ShapeKind::ResizeEW, ShapeKind::Move,   ShapeKind::Grab,     ShapeKind::Crosshair,
                                ShapeKind::NotAllowed};
    struct Size { int logical; float scale; };
    const Size sizes[] = {{48, 1.0f}, {32, 1.5f}, {32, 2.0f}};

    bool tight = true;
    bool dot_clean = true;
    int  checked = 0;
    for (const Size sz : sizes) {
        const int px_size = compute_cursor_metrics(sz.logical, sz.scale).pixel_size;
        const float inv_half = 2.0f / static_cast<float>(px_size);
        const float aa = inv_half * 0.85f;
        const float outline_w = std::max(inv_half * 1.45f * sz.scale, 0.075f);
        const float shadow_blur = inv_half * 2.2f * sz.scale;
        const float shadow_dy = inv_half * 1.1f * sz.scale;
        // Farthest reach of outline or shadow from the fill, in pixels, plus margin for
        // anti-aliasing, the pixel grid, and the distance estimate.
        const float reach_px = (outline_w + shadow_blur + shadow_dy) / inv_half + 2.5f;

        for (ShapeKind a : shapes) {
            for (ShapeKind b : shapes) {
                if (a == b) continue;
                for (float t : {0.1f, 0.2f, 0.3f, 0.4f, 0.5f, 0.6f, 0.7f, 0.8f, 0.9f}) {
                    const MorphFrame f = between(a, b, t);
                    const RasterImage img = rasterize_cursor(f, pal, sz.logical, sz.scale, PixelFormat::StraightRGBA8888);
                    // Fill mask from the raw morphed field (fill coverage starts below +aa).
                    std::vector<std::pair<int, int>> fill;
                    std::vector<float> raw(static_cast<size_t>(px_size) * static_cast<size_t>(px_size));
                    for (int y = 0; y < px_size; ++y) {
                        for (int x = 0; x < px_size; ++x) {
                            const float nx = (static_cast<float>(x) + 0.5f) * inv_half - 1.0f;
                            const float ny = (static_cast<float>(y) + 0.5f) * inv_half - 1.0f;
                            const float d = eval_morph_sdf(f, nx, ny, outline_w);
                            raw[static_cast<size_t>(y) * static_cast<size_t>(px_size) + static_cast<size_t>(x)] = d;
                            if (d < aa) fill.emplace_back(x, y);
                        }
                    }
                    ++checked;
                    for (int y = 0; y < px_size; ++y) {
                        for (int x = 0; x < px_size; ++x) {
                            const float d = raw[static_cast<size_t>(y) * static_cast<size_t>(px_size) + static_cast<size_t>(x)];
                            if (d < aa) continue;
                            float best = 1e9f;
                            for (const auto& [fx, fy] : fill)
                                best = std::min(best, std::hypot(static_cast<float>(fx - x), static_cast<float>(fy - y)));
                            if (best <= reach_px) continue;
                            // Far from every filled pixel: nothing may be drawn here.
                            if (pixel_at(img, x, y).a > 6) tight = false;
                        }
                    }

                    if (is_default_pointer_pair(a, b)) {
                        // Before the dot has any fill, the center stays clear.
                        const float dc = eval_morph_sdf(f, 0.0f, 0.0f, outline_w);
                        if (dc >= aa && pixel_at(img, px_size / 2, px_size / 2).a > 6) dot_clean = false;
                        if (dc >= aa && pixel_at(img, px_size / 2 - 1, px_size / 2).a > 6) dot_clean = false;
                    }
                }
            }
        }
    }
    check(checked > 0 && tight, "morph smear: outline and shadow stay within reach of the visible fill mid-morph (#529)");
    check(dot_clean, "morph smear: no dark dot smudge before the Default/Pointer dot fill appears (#529)");

    // Once the dot has fill, it carries its own outline.
    bool dot_outlined = true;
    for (float t : {0.5f, 0.6f}) {
        const RasterImage img = rasterize_cursor(between(ShapeKind::Default, ShapeKind::Pointer, t), pal, 64, 1.0f,
                                                 PixelFormat::StraightRGBA8888);
        bool dark_near_center = false;
        for (int y = 28; y < 36; ++y)
            for (int x = 28; x < 36; ++x) {
                const Rgba p = pixel_at(img, x, y);
                if (p.a > 200 && (static_cast<int>(p.r) + p.g + p.b) / 3 < 80) dark_near_center = true;
            }
        if (!dark_near_center) dot_outlined = false;
    }
    check(dot_outlined, "morph smear: the visible Default/Pointer dot keeps a dark outline (#529)");

    // Settled endpoints keep their outline and drop shadow.
    bool endpoints = true;
    for (ShapeKind k : shapes) {
        for (const MorphFrame& f : {settled(k), between(ShapeKind::Default, k, 0.0f), between(k, ShapeKind::Pointer, 1.0f)}) {
            const RasterImage img = rasterize_cursor(f, pal, 64, 1.0f, PixelFormat::StraightRGBA8888);
            int outline = 0, shadow = 0;
            for (int y = 0; y < img.height; ++y)
                for (int x = 0; x < img.width; ++x) {
                    const Rgba p = pixel_at(img, x, y);
                    const int lum = (static_cast<int>(p.r) + p.g + p.b) / 3;
                    if (p.a > 200 && lum < 80) ++outline;
                    if (p.a > 4 && p.a < 80 && lum < 40) ++shadow;
                }
            if (outline < 20 || shadow < 10) endpoints = false;
        }
        // A frame that starts or ends a morph at rest renders exactly like the settled shape.
        const RasterImage base = rasterize_cursor(settled(k), pal, 48, 1.5f, PixelFormat::StraightRGBA8888);
        MorphFrame start = between(k, ShapeKind::Text, 0.0f);
        MorphFrame end = between(ShapeKind::Text, k, 1.0f);
        if (k == ShapeKind::Text) {
            start = between(k, ShapeKind::Grab, 0.0f);
            end = between(ShapeKind::Grab, k, 1.0f);
        }
        if (rasterize_cursor(start, pal, 48, 1.5f, PixelFormat::StraightRGBA8888).pixels != base.pixels) endpoints = false;
        if (rasterize_cursor(end, pal, 48, 1.5f, PixelFormat::StraightRGBA8888).pixels != base.pixels) endpoints = false;
    }
    check(endpoints, "morph smear: settled endpoints keep their outline and shadow and render unchanged (#529)");
}

void test_morph_perf_thin_outlines() {
    // #542: the morph silhouette distance uses one sample per pixel. Thin morphed
    // features can cross a pixel without covering its center, so pixels whose
    // center is just outside the fill but whose area contains it are seeded too.
    // Those thin outlines must stay dark instead of disappearing.
    const Palette pal{};
    auto dark_outline = [](const RasterImage& img, int x, int y) {
        const Rgba p = pixel_at(img, x, y);
        return p.a > 150 && (static_cast<int>(p.r) + p.g + p.b) / 3 < 80;
    };
    bool thin = true;
    for (const MorphFrame& f : {blend_between(ShapeKind::Grab, ShapeKind::ResizeNS, 0.35f),
                               blend_between(ShapeKind::ResizeNS, ShapeKind::Grab, 0.65f)}) {
        const RasterImage img = rasterize_cursor(f, pal, 48, 2.0f, PixelFormat::StraightRGBA8888);
        // Thin side outlines beside the left and right lobes.
        if (!dark_outline(img, 24, 36) || !dark_outline(img, 71, 36)) thin = false;
    }
    for (const MorphFrame& f : {blend_between(ShapeKind::Grab, ShapeKind::ResizeEW, 0.35f),
                               blend_between(ShapeKind::ResizeEW, ShapeKind::Grab, 0.65f)}) {
        const RasterImage img = rasterize_cursor(f, pal, 48, 2.0f, PixelFormat::StraightRGBA8888);
        // Thin outlines along the top of the morphed shape.
        if (!dark_outline(img, 37, 23) || !dark_outline(img, 59, 23)) thin = false;
    }
    check(thin, "morph perf: thin Grab <-> resize outlines stay dark mid-morph at one sample per pixel (#542)");

    // The gap between the side lobes has no visible fill mid-morph in Grab <-> ResizeEW,
    // so nothing may be drawn there even though the blended field is small.
    bool gap_clear = true;
    {
        const RasterImage img = rasterize_cursor(blend_between(ShapeKind::Grab, ShapeKind::ResizeEW, 0.5f), pal, 48, 2.0f,
                                                 PixelFormat::StraightRGBA8888);
        for (int y = 44; y < 52; ++y)
            for (int x = 44; x < 52; ++x)
                if (pixel_at(img, x, y).a > 6) gap_clear = false;
    }
    check(gap_clear, "morph perf: no outline or shadow smear in the empty gap mid-morph (#542, #529)");

    // Default <-> Pointer takes the exact ring/dot path and keeps its invariants:
    // no dot smudge before the dot fill appears, a primary ring, and a tertiary dot.
    bool dp = true;
    const float aa96 = (2.0f / 96.0f) * 0.85f;
    const float outline96 = std::max((2.0f / 96.0f) * 1.45f * 2.0f, 0.075f);
    for (float t : {0.05f, 0.1f, 0.15f}) {
        for (const MorphFrame& f : {between(ShapeKind::Default, ShapeKind::Pointer, t),
                                   between(ShapeKind::Pointer, ShapeKind::Default, 1.0f - t)}) {
            const RasterImage img = rasterize_cursor(f, pal, 48, 2.0f, PixelFormat::StraightRGBA8888);
            if (eval_morph_sdf(f, 0.0f, 0.0f, outline96) >= aa96 && pixel_at(img, 48, 48).a > 6) dp = false;
        }
    }
    for (float t : {0.5f, 0.75f, 1.0f}) {
        const RasterImage img = rasterize_cursor(between(ShapeKind::Default, ShapeKind::Pointer, t), pal, 64, 1.0f,
                                                 PixelFormat::StraightRGBA8888);
        if (!close_rgba(ring_pixel(img), pal.primary, 6)) dp = false;
        if (t >= 0.75f && !close_rgba(center_pixel(img), pal.tertiary, 6)) dp = false;
    }
    check(dp, "morph perf: Default <-> Pointer fast path keeps anti-smear and two-tone Pointer colors (#542, #529, #540)");
}

// #551: parametric morph style (default) deforms ring shapes as one connected shape;
// blend keeps the linear distance-field blend.
struct FillComponents {
    int body = 0; // connected fill pieces that are not a center core/dot
    int core = 0; // connected fill pieces lying wholly near the center
};

FillComponents fill_components(const MorphFrame& f, int n = 192) {
    const float outline_w = 0.075f;
    std::vector<char> inside(static_cast<size_t>(n) * static_cast<size_t>(n), 0);
    const float step = 2.0f / static_cast<float>(n);
    for (int y = 0; y < n; ++y) {
        for (int x = 0; x < n; ++x) {
            const float nx = (static_cast<float>(x) + 0.5f) * step - 1.0f;
            const float ny = (static_cast<float>(y) + 0.5f) * step - 1.0f;
            inside[static_cast<size_t>(y) * static_cast<size_t>(n) + static_cast<size_t>(x)] =
                eval_morph_sdf(f, nx, ny, outline_w) < 0.0f ? 1 : 0;
        }
    }
    FillComponents out;
    std::vector<char> seen(inside.size(), 0);
    std::vector<int> stack;
    for (int start = 0; start < n * n; ++start) {
        if (!inside[static_cast<size_t>(start)] || seen[static_cast<size_t>(start)]) continue;
        stack.assign(1, start);
        seen[static_cast<size_t>(start)] = 1;
        int count = 0;
        bool central = true;
        while (!stack.empty()) {
            const int i = stack.back();
            stack.pop_back();
            ++count;
            const int x = i % n, y = i / n;
            const float nx = (static_cast<float>(x) + 0.5f) * step - 1.0f;
            const float ny = (static_cast<float>(y) + 0.5f) * step - 1.0f;
            if (std::hypot(nx, ny) > 0.34f) central = false;
            for (int dy = -1; dy <= 1; ++dy) {
                for (int dx = -1; dx <= 1; ++dx) {
                    const int xx = x + dx, yy = y + dy;
                    if (xx < 0 || yy < 0 || xx >= n || yy >= n) continue;
                    const size_t j = static_cast<size_t>(yy) * static_cast<size_t>(n) + static_cast<size_t>(xx);
                    if (inside[j] && !seen[j]) {
                        seen[j] = 1;
                        stack.push_back(static_cast<int>(j));
                    }
                }
            }
        }
        if (count < 4) continue;
        if (central) ++out.core;
        else ++out.body;
    }
    return out;
}

void test_parametric_morph_style() {
    const Palette pal{};
    MorphController mc;
    check(mc.style() == MorphStyle::Parametric, "morph style: parametric is the default (#551)");
    check(parse_morph_style("blend") == MorphStyle::Blend && parse_morph_style("parametric") == MorphStyle::Parametric
              && parse_morph_style("") == MorphStyle::Parametric && parse_morph_style("other") == MorphStyle::Parametric,
          "morph style: 'blend' selects the SDF blend, anything else is parametric (#551)");
    check(std::string(morph_style_name(MorphStyle::Blend)) == "blend"
              && std::string(morph_style_name(MorphStyle::Parametric)) == "parametric",
          "morph style: names round-trip (#551)");
    mc.set_style(MorphStyle::Blend);
    mc.set_shape_name("default", 0.0);
    mc.set_shape_name("text", 10.0);
    check(mc.sample(100.0).style == MorphStyle::Blend, "morph style: sampled frames carry the selected style (#551)");
    mc.set_style(MorphStyle::Parametric);
    check(mc.sample(100.0).style == MorphStyle::Parametric, "morph style: switching back to parametric reaches frames (#551)");

    struct Pair { ShapeKind a, b; const char* name; };
    const Pair ring_pairs[] = {
        {ShapeKind::Default, ShapeKind::Text, "Default -> Text"},
        {ShapeKind::Default, ShapeKind::ResizeNS, "Default -> ResizeNS"},
        {ShapeKind::Default, ShapeKind::ResizeEW, "Default -> ResizeEW"},
        {ShapeKind::Default, ShapeKind::ResizeNESW, "Default -> ResizeNESW"},
        {ShapeKind::Default, ShapeKind::Grab, "Default -> Grab"},
        {ShapeKind::Default, ShapeKind::Move, "Default -> Move"},
        {ShapeKind::Pointer, ShapeKind::Text, "Pointer -> Text"},
        {ShapeKind::Pointer, ShapeKind::ResizeNS, "Pointer -> ResizeNS"},
    };

    // Both modes agree exactly with the settled shapes at the endpoints.
    bool endpoints = true;
    for (const Pair& p : ring_pairs) {
        for (MorphStyle style : {MorphStyle::Parametric, MorphStyle::Blend}) {
            for (const auto& ends : {std::pair{p.a, p.b}, std::pair{p.b, p.a}}) {
                MorphFrame start = between(ends.first, ends.second, 0.0f);
                MorphFrame end = between(ends.first, ends.second, 1.0f);
                start.style = end.style = style;
                const auto a = rasterize_cursor(start, pal, 48, 1.5f, PixelFormat::StraightRGBA8888).pixels;
                const auto b = rasterize_cursor(end, pal, 48, 1.5f, PixelFormat::StraightRGBA8888).pixels;
                if (a != rasterize_cursor(settled(ends.first), pal, 48, 1.5f, PixelFormat::StraightRGBA8888).pixels) endpoints = false;
                if (b != rasterize_cursor(settled(ends.second), pal, 48, 1.5f, PixelFormat::StraightRGBA8888).pixels) endpoints = false;
            }
        }
    }
    check(endpoints, "morph style: both modes render the settled shapes exactly at t = 0 and t = 1 (#551)");

    // Parametric: the ring body stays one connected piece mid-morph (a center dot or
    // Grab core may sit separately inside it).
    bool connected = true;
    bool selected = true;
    std::string broken;
    for (const Pair& p : ring_pairs) {
        for (const auto& ends : {std::pair{p.a, p.b}, std::pair{p.b, p.a}}) {
            for (float t : {0.25f, 0.5f, 0.75f}) {
                const MorphFrame f = between(ends.first, ends.second, t);
                if (!uses_parametric_morph(f)) selected = false;
                const FillComponents c = fill_components(f);
                if (c.body != 1) {
                    connected = false;
                    broken += std::string(" ") + p.name + "@" + std::to_string(t);
                }
            }
        }
    }
    check(selected, "morph style: ring-shape pairs use the parametric morph by default (#551)");
    if (!connected) std::cout << "     split ring body:" << broken << "\n";
    check(connected, "morph style: parametric ring body stays one connected piece at t = 0.25, 0.5, 0.75 (#551)");

    // The SDF blend still breaks Default -> Text into separate pieces, so the two modes differ.
    bool blend_splits = false;
    bool differs = false;
    for (float t : {0.25f, 0.5f, 0.75f}) {
        if (fill_components(blend_between(ShapeKind::Default, ShapeKind::Text, t)).body > 1) blend_splits = true;
        const auto a = rasterize_cursor(between(ShapeKind::Default, ShapeKind::Text, t), pal, 64, 1.0f, PixelFormat::StraightRGBA8888).pixels;
        const auto b = rasterize_cursor(blend_between(ShapeKind::Default, ShapeKind::Text, t), pal, 64, 1.0f, PixelFormat::StraightRGBA8888).pixels;
        if (a != b) differs = true;
    }
    check(blend_splits && differs, "morph style: blend keeps the linear SDF blend, which splits Default -> Text (#551)");

    // Blend mode never takes the parametric path.
    bool blend_plain = true;
    for (const Pair& p : ring_pairs)
        if (uses_parametric_morph(blend_between(p.a, p.b, 0.5f))) blend_plain = false;
    check(blend_plain, "morph style: blend mode uses the SDF blend for every pair (#551)");

    // Non-ring shapes fall back to the SDF blend even in parametric mode.
    bool fallback = true;
    for (ShapeKind other : {ShapeKind::Crosshair, ShapeKind::NotAllowed, ShapeKind::Wait}) {
        for (ShapeKind ring : {ShapeKind::Default, ShapeKind::Text, ShapeKind::Pointer, ShapeKind::Grab}) {
            for (const auto& ends : {std::pair{ring, other}, std::pair{other, ring}}) {
                for (float t : {0.25f, 0.5f, 0.75f}) {
                    const MorphFrame f = between(ends.first, ends.second, t);
                    if (uses_parametric_morph(f) || is_parametric_pair(ends.first, ends.second)) fallback = false;
                    MorphFrame b = f;
                    b.style = MorphStyle::Blend;
                    if (rasterize_cursor(f, pal, 48, 1.5f, PixelFormat::StraightRGBA8888).pixels
                        != rasterize_cursor(b, pal, 48, 1.5f, PixelFormat::StraightRGBA8888).pixels) fallback = false;
                }
            }
        }
    }
    check(fallback, "morph style: Crosshair, NotAllowed and Wait fall back to the SDF blend (#551)");

    // A custom pack that overrides either shape falls back to the SDF blend.
    {
        CursorPack pack;
        PackShape disc;
        disc.grid = 64;
        disc.width = disc.height = 64;
        disc.sdf.resize(64 * 64);
        for (int y = 0; y < 64; ++y)
            for (int x = 0; x < 64; ++x) {
                const float nx = (static_cast<float>(x) + 0.5f) / 32.0f - 1.0f;
                const float ny = (static_cast<float>(y) + 0.5f) / 32.0f - 1.0f;
                disc.sdf[static_cast<size_t>(y) * 64 + static_cast<size_t>(x)] = std::hypot(nx, ny) - 0.6f;
            }
        pack.shapes[static_cast<size_t>(ShapeKind::Text)] = disc;
        bool pack_fallback = pack.shape(ShapeKind::Text) != nullptr && pack.shape(ShapeKind::Default) == nullptr;
        for (const auto& ends : {std::pair{ShapeKind::Default, ShapeKind::Text}, std::pair{ShapeKind::Text, ShapeKind::Default},
                                 std::pair{ShapeKind::Text, ShapeKind::ResizeNS}}) {
            for (float t : {0.25f, 0.5f, 0.75f}) {
                const MorphFrame f = between(ends.first, ends.second, t);
                if (uses_parametric_morph(f, &pack)) pack_fallback = false;
                MorphFrame b = f;
                b.style = MorphStyle::Blend;
                const auto a = rasterize_cursor(f, pal, 48, 1.5f, PixelFormat::StraightRGBA8888, &pack).pixels;
                const auto c = rasterize_cursor(b, pal, 48, 1.5f, PixelFormat::StraightRGBA8888, &pack).pixels;
                if (a != c) pack_fallback = false;
            }
        }
        // Pairs the pack leaves built-in still use the parametric morph.
        if (!uses_parametric_morph(between(ShapeKind::Default, ShapeKind::ResizeNS, 0.5f), &pack)) pack_fallback = false;
        check(pack_fallback, "morph style: custom-pack shapes fall back to the SDF blend (#551)");
    }

    // #529 smear check across parametric pairs, including mixed families and Grabbing.
    const ShapeKind shapes[] = {ShapeKind::Default, ShapeKind::Text, ShapeKind::Pointer, ShapeKind::ResizeNS,
                                ShapeKind::ResizeEW, ShapeKind::ResizeNESW, ShapeKind::ResizeNWSE, ShapeKind::Move,
                                ShapeKind::Grab, ShapeKind::Grabbing};
    struct Size { int logical; float scale; };
    const Size sizes[] = {{48, 1.0f}, {32, 2.0f}};
    bool tight = true;
    int checked = 0;
    for (const Size sz : sizes) {
        const int px_size = compute_cursor_metrics(sz.logical, sz.scale).pixel_size;
        const float inv_half = 2.0f / static_cast<float>(px_size);
        const float aa = inv_half * 0.85f;
        const float outline_w = std::max(inv_half * 1.45f * sz.scale, 0.075f);
        const float shadow_blur = inv_half * 2.2f * sz.scale;
        const float shadow_dy = inv_half * 1.1f * sz.scale;
        const float reach_px = (outline_w + shadow_blur + shadow_dy) / inv_half + 2.5f;
        for (ShapeKind a : shapes) {
            for (ShapeKind b : shapes) {
                if (a == b) continue;
                for (float t : {0.1f, 0.25f, 0.4f, 0.5f, 0.6f, 0.75f, 0.9f}) {
                    const MorphFrame f = between(a, b, t);
                    const RasterImage img = rasterize_cursor(f, pal, sz.logical, sz.scale, PixelFormat::StraightRGBA8888);
                    std::vector<std::pair<int, int>> fill;
                    std::vector<float> raw(static_cast<size_t>(px_size) * static_cast<size_t>(px_size));
                    for (int y = 0; y < px_size; ++y) {
                        for (int x = 0; x < px_size; ++x) {
                            const float nx = (static_cast<float>(x) + 0.5f) * inv_half - 1.0f;
                            const float ny = (static_cast<float>(y) + 0.5f) * inv_half - 1.0f;
                            const float d = eval_morph_sdf(f, nx, ny, outline_w);
                            raw[static_cast<size_t>(y) * static_cast<size_t>(px_size) + static_cast<size_t>(x)] = d;
                            if (d < aa) fill.emplace_back(x, y);
                        }
                    }
                    ++checked;
                    for (int y = 0; y < px_size; ++y) {
                        for (int x = 0; x < px_size; ++x) {
                            if (raw[static_cast<size_t>(y) * static_cast<size_t>(px_size) + static_cast<size_t>(x)] < aa) continue;
                            float best = 1e9f;
                            for (const auto& [fx, fy] : fill)
                                best = std::min(best, std::hypot(static_cast<float>(fx - x), static_cast<float>(fy - y)));
                            if (best <= reach_px) continue;
                            if (pixel_at(img, x, y).a > 6) tight = false;
                        }
                    }
                }
            }
        }
    }
    check(checked > 0 && tight, "morph style: parametric pairs, mixed families included, keep outline and shadow tight (#551, #529)");
}

void test_default_morph_duration() {
    // #503: the default shape morph duration is 330 ms.
    MorphController mc;
    check(mc.duration_ms() == 330.0, "morph: default duration is 330 ms (#503)");
    MorphController explicit_duration(160.0);
    check(explicit_duration.duration_ms() == 160.0, "morph: an explicit duration is kept");
    mc.set_duration_ms(0.0);
    check(mc.duration_ms() == 0.0, "morph: duration 0 (morphing disabled) is kept");
}

} // namespace

int main() {
    test_hex_parsing();
    test_palette_parsing_and_reload();
    test_name_normalization();
    test_morph_state_machine();
    test_rasterizer();
    test_display_scaling();
    test_default_and_pointer();
    test_pointer_two_tone();
    test_resize_vesica();
    test_text_line();
    test_move_lobed_ring();
    test_shape_bounds_and_morphs();
    test_new_shape_morphs();
    test_default_morph_duration();
    test_morph_outline_shadow_tight();
    test_morph_perf_thin_outlines();
    test_parametric_morph_style();

    std::cout << "\n" << g_passed << " passed, " << g_failed << " failed\n";
    return g_failed == 0 ? 0 : 1;
}
