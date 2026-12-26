#include "morph.hpp"
#include "palette.hpp"
#include "rasterizer.hpp"
#include "shapes.hpp"

#include <chrono>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <thread>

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

} // namespace

int main() {
    test_hex_parsing();
    test_palette_parsing_and_reload();
    test_name_normalization();
    test_morph_state_machine();
    test_rasterizer();

    std::cout << "\n" << g_passed << " passed, " << g_failed << " failed\n";
    return g_failed == 0 ? 0 : 1;
}
