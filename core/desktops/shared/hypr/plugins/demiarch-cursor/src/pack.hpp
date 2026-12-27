#pragma once

#include "shapes.hpp"

#include <array>
#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <vector>

namespace demiarch::cursor {

constexpr int kShapeCount = 13;

// Limits shared with the pack CLI (cursor.sh pack).
constexpr int       kPackMinImageSide = 8;
constexpr int       kPackMaxImageSide = 512;
constexpr uintmax_t kPackMaxImageBytes = 8u * 1024u * 1024u;
constexpr uintmax_t kPackMaxManifestBytes = 64u * 1024u;

enum class ColorMode {
    Auto,  // mask when the drawn pixels are monochrome, color otherwise
    Mask,  // alpha (or darkness) becomes an SDF, recolored from the matugen palette
    Color, // keep the image's own colors
};

// One custom cursor state from a pack.
struct PackShape {
    int   grid   = 0; // SDF grid side (square canvas the image was fitted into)
    int   width  = 0; // source image size
    int   height = 0;
    std::vector<float>   sdf;  // grid*grid signed distances in normalized cursor space
    std::vector<uint8_t> rgba; // grid*grid*4 straight RGBA on the same grid (color mode)
    bool  color_mode = false;
    Vec2  hotspot{0.5f, 0.5f}; // normalized in [0, 1] over the square canvas
    float scale = 1.0f;        // content scale inside the canvas
    std::string file;
};

// A loaded custom pack. States the pack does not provide stay empty and use built-in shapes.
class CursorPack {
  public:
    std::string name;
    std::string directory;
    std::array<std::optional<PackShape>, kShapeCount> shapes;
    std::vector<std::string> warnings;

    const PackShape* shape(ShapeKind kind) const;
    int shape_count() const;
};

// Pack folder for NAME: $XDG_CONFIG_HOME/demiarch/cursors/NAME (or ~/.config/...).
std::string pack_directory_for(std::string_view name);

// Valid pack names: 1-64 chars of [A-Za-z0-9._-], starting with a letter or digit, not "builtin".
bool valid_pack_name(std::string_view name);

// Load pack NAME. Returns false (and fills error) when the pack is missing or unusable;
// individual broken states are skipped with a warning so the built-in shape is used.
bool load_cursor_pack(std::string_view name, CursorPack& out, std::string& error);

// Newest modification time across the pack folder, cursor.json and its images (0 when missing).
std::int64_t pack_stamp(std::string_view directory);

// Sample a pack shape's SDF at normalized cursor-space coordinates, rotated by spin for
// continuously animated shapes and scaled by the shape's scale.
float sample_pack_sdf(const PackShape& shape, float x, float y, float spin_phase_rad);

// Sample a color-mode shape's straight RGBA (0-255 floats) at the same coordinates.
void sample_pack_color(const PackShape& shape, float x, float y, float spin_phase_rad, float out_rgba[4]);

} // namespace demiarch::cursor
