#pragma once

#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>
#include <string_view>

namespace demiarch::cursor {

struct Rgba {
    uint8_t r = 0;
    uint8_t g = 0;
    uint8_t b = 0;
    uint8_t a = 255;

    bool operator==(const Rgba&) const = default;
};

struct Palette {
    Rgba primary    = {0xb6, 0xc4, 0xff, 0xff};
    Rgba on_primary = {0x1e, 0x2d, 0x61, 0xff};
    Rgba surface    = {0x12, 0x13, 0x18, 0xff};
    Rgba on_surface = {0xe3, 0xe1, 0xe9, 0xff};
    Rgba tertiary   = {0xe3, 0xba, 0xda, 0xff};
    Rgba error      = {0xff, 0xb4, 0xab, 0xff};
    Rgba outline    = {0x90, 0x90, 0x9a, 0xff};

    bool operator==(const Palette&) const = default;
};

// Parse #RGB, #RRGGBB, or #RRGGBBAA hex color strings.
std::optional<Rgba> parse_hex_color(std::string_view text);

// Parse matugen palette text in either:
//   - waybar CSS format: '@define-color primary #b6c4ff;'
//   - matugen _base.conf format: '#b6c4ff = primary'
// Missing keys retain values from 'fallback'.
Palette parse_palette_text(std::string_view content, const Palette& fallback = {});

// Relative luminance in [0, 1] per sRGB WCAG formula.
float relative_luminance(Rgba c);

// Pick a contrasting outline color for 'fill' from the palette.
Rgba contrasting_outline(Rgba fill, const Palette& palette);

// Linearly interpolate two RGBA colors.
Rgba lerp_rgba(Rgba a, Rgba b, float t);

class PaletteLoader {
  public:
    explicit PaletteLoader(std::string override_path = "");

    void set_override_path(std::string path);

    // Check file mtime and reload if changed (or if force == true).
    // Returns true if palette contents changed.
    bool refresh(bool force = false);

    const Palette& palette() const { return m_palette; }
    const std::string& resolved_path() const { return m_resolved_path; }

  private:
    std::string resolve_path() const;

    std::string                                    m_override_path;
    std::string                                    m_resolved_path;
    std::optional<std::filesystem::file_time_type> m_last_mtime;
    Palette                                        m_palette{};
};

} // namespace demiarch::cursor
