#pragma once

#include "morph.hpp"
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

// Render a morph frame into a square cursor buffer of size round(logical_size * scale).
RasterImage rasterize_cursor(const MorphFrame& frame,
                             const Palette&    palette,
                             int               logical_size,
                             float             scale  = 1.0f,
                             PixelFormat       format = PixelFormat::PremulBGRA8888);

} // namespace demiarch::cursor
