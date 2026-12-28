#include "morph.hpp"
#include "palette.hpp"
#include "rasterizer.hpp"
#include "shapes.hpp"

#include <cmath>
#include <cstdio>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

using namespace demiarch::cursor;

int main(int argc, char** argv) {
    if (argc < 2) {
        std::cerr << "usage: render_preview <out_dir>\n";
        return 1;
    }
    const std::string out_dir = argv[1];

    // Representative matugen dark palette (matches demiArch waybar colors.css)
    const Palette pal = parse_palette_text(R"(
@define-color surface #121318;
@define-color container #1e1f25;
@define-color text #e3e1e9;
@define-color muted #90909a;
@define-color primary #b6c4ff;
@define-color tertiary #e3bada;
@define-color urgent #ffb4ab;
@define-color on_primary #1e2d61;
@define-color on_tertiary #43273f;
)");

    struct Transition {
        const char* label;
        ShapeKind   from;
        ShapeKind   to;
    };
    const Transition transitions[] = {
        {"default_to_text",        ShapeKind::Default, ShapeKind::Text},
        {"default_to_pointer",     ShapeKind::Default, ShapeKind::Pointer},
        {"default_to_ew_resize",   ShapeKind::Default, ShapeKind::ResizeEW},
        {"default_to_grab",        ShapeKind::Default, ShapeKind::Grab},
        {"default_to_not_allowed", ShapeKind::Default, ShapeKind::NotAllowed},
        {"default_to_wait",        ShapeKind::Default, ShapeKind::Wait},
    };
    const float ts[] = {0.0f, 0.25f, 0.5f, 0.75f, 1.0f};

    constexpr float kPi = 3.14159265358979323846f;
    for (const auto& tr : transitions) {
        for (int ti = 0; ti < 5; ++ti) {
            MorphFrame f{};
            f.from = tr.from;
            f.to = tr.to;
            f.raw_progress = ts[ti];
            f.eased_progress = ease_out_cubic(ts[ti]);
            f.scale_pulse = 1.0f + 0.055f * std::sin(kPi * ts[ti]);
            f.spin_phase_rad = ts[ti] * 1.6f * kPi;

            // Render at 48px (24px logical @ 2x HiDPI) so every detail is crystal clear
            RasterImage img = rasterize_cursor(f, pal, 24, 2.0f, PixelFormat::StraightRGBA8888);
            std::string path = out_dir + "/" + tr.label + "_" + std::to_string(ti) + ".rgba";
            std::ofstream out(path, std::ios::binary);
            out.write(reinterpret_cast<const char*>(img.pixels.data()), static_cast<std::streamsize>(img.pixels.size()));
        }
    }
    std::cout << "rendered 30 cursor frames (48x48 RGBA)\n";
    return 0;
}
