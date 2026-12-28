#pragma once

#include "morph.hpp"
#include "pack.hpp"
#include "palette.hpp"

#include <cstdint>
#include <vector>

namespace demiarch::cursor {

enum class PixelFormat {
    // Premultiplied BGRA in memory (DRM_FORMAT_ARGB8888 on little-endian; used by Hyprland CCursorBuffer)
    PremulBGRA8888,
    // Straight (non-premultiplied) RGBA8888 (convenient for PNG previews and inspection)
    StraightRGBA8888,
};

struct RasterImage {
    int                  width     = 0;
    int                  height    = 0;
    float                hotspot_x = 0.0f; // in pixel coordinates
    float                hotspot_y = 0.0f; // in pixel coordinates
    PixelFormat          format    = PixelFormat::PremulBGRA8888;
    std::vector<uint8_t> pixels;
};

// Signed distance of a morph frame in normalized cursor space, before the scale pulse.
// outline_w is the outline width in the same space; it sets where the Pointer dot starts growing.
float eval_morph_sdf(const MorphFrame& frame, float x, float y, float outline_w = 0.12f);

// True when this in-progress frame is drawn with the parametric morph (#551).
// Blend style, non-ring shapes, and pack overrides of either shape use the SDF blend.
bool uses_parametric_morph(const MorphFrame& frame, const CursorPack* pack = nullptr);

// Render a morph frame into a square cursor buffer of size round(logical_size * scale).
RasterImage rasterize_cursor(const MorphFrame& frame,
                             const Palette&    palette,
                             int               logical_size,
                             float             scale  = 1.0f,
                             PixelFormat       format = PixelFormat::PremulBGRA8888,
                             const CursorPack* pack   = nullptr);

} // namespace demiarch::cursor
