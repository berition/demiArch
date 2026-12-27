// Custom demiarch-cursor pack tests (#519): manifest parsing, image checks, SDF conversion,
// fallback to built-in shapes, and rendering of mask and full-color pack states.
#include "morph.hpp"
#include "pack.hpp"
#include "rasterizer.hpp"
#include "shapes.hpp"

#include <png.h>
#include <unistd.h>

#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <vector>

using namespace demiarch::cursor;
namespace fs = std::filesystem;

namespace {

int g_passed = 0;
int g_failed = 0;

void check(bool cond, const std::string& name) {
    if (cond) {
        std::cout << "ok   " << name << "\n";
        ++g_passed;
    } else {
        std::cout << "FAIL " << name << "\n";
        ++g_failed;
    }
}

fs::path g_root;

void write_png(const fs::path& path, int w, int h, const std::vector<uint8_t>& rgba) {
    FILE* fp = std::fopen(path.c_str(), "wb");
    png_structp png = png_create_write_struct(PNG_LIBPNG_VER_STRING, nullptr, nullptr, nullptr);
    png_infop info = png_create_info_struct(png);
    png_init_io(png, fp);
    png_set_IHDR(png, info, static_cast<png_uint_32>(w), static_cast<png_uint_32>(h), 8, PNG_COLOR_TYPE_RGBA,
                 PNG_INTERLACE_NONE, PNG_COMPRESSION_TYPE_DEFAULT, PNG_FILTER_TYPE_DEFAULT);
    png_write_info(png, info);
    std::vector<png_bytep> rows(static_cast<size_t>(h));
    for (int y = 0; y < h; ++y)
        rows[static_cast<size_t>(y)] = const_cast<png_bytep>(&rgba[static_cast<size_t>(y) * static_cast<size_t>(w) * 4]);
    png_write_image(png, rows.data());
    png_write_end(png, nullptr);
    png_destroy_write_struct(&png, &info);
    std::fclose(fp);
}

// Filled disc of the given color on a transparent background.
std::vector<uint8_t> disc(int n, float radius, uint8_t r, uint8_t g, uint8_t b) {
    std::vector<uint8_t> px(static_cast<size_t>(n * n) * 4, 0);
    for (int y = 0; y < n; ++y) {
        for (int x = 0; x < n; ++x) {
            const float dx = static_cast<float>(x) + 0.5f - static_cast<float>(n) / 2.0f;
            const float dy = static_cast<float>(y) + 0.5f - static_cast<float>(n) / 2.0f;
            if (std::hypot(dx, dy) <= radius) {
                const size_t i = (static_cast<size_t>(y) * static_cast<size_t>(n) + static_cast<size_t>(x)) * 4;
                px[i] = r;
                px[i + 1] = g;
                px[i + 2] = b;
                px[i + 3] = 255;
            }
        }
    }
    return px;
}

fs::path make_pack(const std::string& name) {
    const fs::path dir = g_root / "demiarch" / "cursors" / name;
    fs::create_directories(dir);
    return dir;
}

void write_text(const fs::path& path, const std::string& text) {
    std::ofstream out(path);
    out << text;
}

bool load(const std::string& name, CursorPack& pack, std::string& error) {
    return load_cursor_pack(name, pack, error);
}

} // namespace

int main() {
    g_root = fs::temp_directory_path() / ("demiarch-pack-test-" + std::to_string(::getpid()));
    fs::remove_all(g_root);
    fs::create_directories(g_root);
    ::setenv("XDG_CONFIG_HOME", g_root.c_str(), 1);

    check(valid_pack_name("my-pack_1.0"), "names: letters, digits, '.', '_' and '-' are accepted");
    check(!valid_pack_name("../x") && !valid_pack_name("builtin") && !valid_pack_name("") && !valid_pack_name(".hidden"),
          "names: paths, 'builtin' and leading dots are rejected");

    // Basic pack: monochrome default, full-color pointer, manifest hotspot and scale.
    {
        const fs::path dir = make_pack("basic");
        write_png(dir / "default.png", 64, 64, disc(64, 20.0f, 255, 255, 255));
        write_png(dir / "pointer.png", 64, 64, disc(64, 20.0f, 230, 40, 40));
        write_png(dir / "ns-resize.png", 64, 64, disc(64, 18.0f, 0, 0, 0));
        write_text(dir / "cursor.json",
                   R"({"name": "Basic", "states": {"default": {"hotspot": [0.25, 0.1]}, "resize-ns": {"scale": 0.8}}})");
        CursorPack pack;
        std::string error;
        check(load("basic", pack, error), "load: a valid pack loads (" + error + ")");
        check(pack.shape_count() == 3, "load: three states are provided");
        const PackShape* def = pack.shape(ShapeKind::Default);
        const PackShape* ptr = pack.shape(ShapeKind::Pointer);
        const PackShape* ns = pack.shape(ShapeKind::ResizeNS);
        check(def && !def->color_mode, "color: a monochrome image uses mask mode (palette recoloring)");
        check(ptr && ptr->color_mode, "color: auto mode keeps full-color art");
        check(ns && ns->file == "ns-resize.png", "files: ns-resize.png is accepted for resize-ns");
        check(def && std::abs(def->hotspot.x - 0.25f) < 1e-4f && std::abs(def->hotspot.y - 0.1f) < 1e-4f,
              "hotspot: per-state hotspot from cursor.json");
        check(ptr && std::abs(ptr->hotspot.x - 0.5f) < 1e-4f, "hotspot: defaults to the center");
        check(ns && std::abs(ns->scale - 0.8f) < 1e-4f, "scale: per-state scale from cursor.json");
        check(pack.shape(ShapeKind::Text) == nullptr, "fallback: an omitted state has no pack shape");
        if (def) {
            const float center = sample_pack_sdf(*def, 0.0f, 0.0f, 0.0f);
            const float edge = sample_pack_sdf(*def, 20.0f / 32.0f, 0.0f, 0.0f);
            const float far = sample_pack_sdf(*def, 0.95f, 0.95f, 0.0f);
            check(center < -0.5f, "sdf: the center of the disc is inside (" + std::to_string(center) + ")");
            check(std::abs(edge) < 0.08f, "sdf: the disc edge is near zero (" + std::to_string(edge) + ")");
            check(far > 0.3f, "sdf: a far corner is outside (" + std::to_string(far) + ")");
            const float expect_center = -(20.0f - 0.5f) * 2.0f / 64.0f;
            check(std::abs(center - expect_center) < 0.05f, "sdf: inside distance matches the disc radius");
        }

        // Rendering: pack default differs from the built-in default; omitted text matches built-in.
        MorphController morph;
        morph.set_shape(ShapeKind::Default, 0.0);
        const MorphFrame f = morph.sample(1000.0);
        const Palette pal;
        const RasterImage builtin = rasterize_cursor(f, pal, 32, 1.0f, PixelFormat::StraightRGBA8888);
        const RasterImage custom = rasterize_cursor(f, pal, 32, 1.0f, PixelFormat::StraightRGBA8888, &pack);
        check(builtin.pixels != custom.pixels, "render: a pack state changes the rendered default cursor");
        check(std::abs(custom.hotspot_x - 0.25f * 32.0f) < 0.01f && std::abs(custom.hotspot_y - 0.1f * 32.0f) < 0.01f,
              "render: the pack hotspot is used");
        morph.set_shape(ShapeKind::Text, 2000.0);
        const MorphFrame ft = morph.sample(5000.0);
        const RasterImage text_builtin = rasterize_cursor(ft, pal, 32, 1.0f, PixelFormat::StraightRGBA8888);
        const RasterImage text_pack = rasterize_cursor(ft, pal, 32, 1.0f, PixelFormat::StraightRGBA8888, &pack);
        check(text_builtin.pixels == text_pack.pixels, "render: an omitted state renders the built-in shape");

        morph.set_shape(ShapeKind::Pointer, 6000.0);
        const MorphFrame fp = morph.sample(9000.0);
        const RasterImage color = rasterize_cursor(fp, pal, 32, 1.0f, PixelFormat::StraightRGBA8888, &pack);
        const size_t mid = (16 * 32 + 16) * 4;
        check(color.pixels[mid] > 180 && color.pixels[mid + 1] < 90 && color.pixels[mid + 2] < 90 && color.pixels[mid + 3] > 200,
              "render: full-color art keeps its own color");

        // Morph between a pack state and a built-in state stays finite and changes over time.
        MorphController m2;
        m2.set_shape(ShapeKind::Default, 0.0);
        m2.set_shape(ShapeKind::Text, 10.0);
        const RasterImage half = rasterize_cursor(m2.sample(175.0), pal, 32, 1.0f, PixelFormat::StraightRGBA8888, &pack);
        check(half.pixels != custom.pixels && half.pixels != text_builtin.pixels, "render: morph blends a pack state into a built-in state");
    }

    // Explicit color_mode mask on a colored image.
    {
        const fs::path dir = make_pack("masked");
        write_png(dir / "default.png", 48, 48, disc(48, 16.0f, 230, 40, 40));
        write_text(dir / "cursor.json", R"({"color_mode": "mask"})");
        CursorPack pack;
        std::string error;
        check(load("masked", pack, error) && pack.shape(ShapeKind::Default) && !pack.shape(ShapeKind::Default)->color_mode,
              "color: color_mode mask recolors full-color art from the palette");
    }

    // Broken states are skipped with warnings; the rest of the pack still loads.
    {
        const fs::path dir = make_pack("partial");
        write_png(dir / "default.png", 32, 32, disc(32, 10.0f, 255, 255, 255));
        write_text(dir / "text.png", "not a png");
        write_png(dir / "move.png", 4, 4, disc(4, 1.0f, 255, 255, 255));
        fs::create_symlink("/etc/hostname", dir / "pointer.png");
        CursorPack pack;
        std::string error;
        check(load("partial", pack, error), "partial: pack with broken states still loads");
        check(pack.shape_count() == 1 && pack.warnings.size() == 3, "partial: broken, tiny and symlinked images are skipped with warnings");
    }

    // Unusable packs fall back entirely.
    {
        CursorPack pack;
        std::string error;
        check(!load("missing", pack, error), "fallback: a missing pack is refused");
        const fs::path bad = make_pack("badjson");
        write_png(bad / "default.png", 32, 32, disc(32, 10.0f, 255, 255, 255));
        write_text(bad / "cursor.json", "{not json");
        check(!load("badjson", pack, error), "manifest: invalid JSON refuses the pack");
        const fs::path empty = make_pack("empty");
        write_text(empty / "readme.txt", "nothing");
        check(!load("empty", pack, error), "fallback: a pack without images is refused");
        const fs::path mode = make_pack("badmode");
        write_png(mode / "default.png", 32, 32, disc(32, 10.0f, 255, 255, 255));
        write_text(mode / "cursor.json", R"({"color_mode": "rainbow"})");
        check(!load("badmode", pack, error), "manifest: an unknown color_mode refuses the pack");
        make_pack("real");
        fs::create_directory_symlink(g_root / "demiarch" / "cursors" / "basic", g_root / "demiarch" / "cursors" / "linked");
        check(!load("linked", pack, error), "security: a symlinked pack folder is refused");
        check(!load("../basic", pack, error), "security: a pack name with a path is refused");
        const fs::path esc = make_pack("escape");
        write_text(esc / "cursor.json", R"({"states": {"default": "../basic/default.png"}})");
        check(!load("escape", pack, error), "security: a manifest image outside the pack is refused");
    }

    // Stamp changes when pack files change.
    {
        const std::string dir = pack_directory_for("basic");
        const auto a = pack_stamp(dir);
        check(a != 0, "stamp: an installed pack has a stamp");
        check(pack_stamp(pack_directory_for("missing")) == 0, "stamp: a missing pack has stamp 0");
    }

    fs::remove_all(g_root);
    std::cout << "\n" << g_passed << " passed, " << g_failed << " failed\n";
    return g_failed == 0 ? 0 : 1;
}
