#include "palette.hpp"

#include <algorithm>
#include <cctype>
#include <cmath>
#include <cstdlib>
#include <fstream>
#include <sstream>

namespace demiarch::cursor {

namespace {

std::string_view trim(std::string_view s) {
    while (!s.empty() && std::isspace(static_cast<unsigned char>(s.front())))
        s.remove_prefix(1);
    while (!s.empty() && std::isspace(static_cast<unsigned char>(s.back())))
        s.remove_suffix(1);
    return s;
}

int hex_digit(char c) {
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return 10 + (c - 'a');
    if (c >= 'A' && c <= 'F') return 10 + (c - 'A');
    return -1;
}

void apply_key(Palette& p, std::string_view key, Rgba color) {
    if (key == "primary") {
        p.primary = color;
    } else if (key == "on_primary") {
        p.on_primary = color;
    } else if (key == "surface" || key == "background") {
        p.surface = color;
    } else if (key == "on_surface" || key == "text" || key == "on_background") {
        p.on_surface = color;
    } else if (key == "tertiary") {
        p.tertiary = color;
    } else if (key == "error" || key == "urgent") {
        p.error = color;
    } else if (key == "outline" || key == "muted") {
        p.outline = color;
    }
}

float srgb_to_linear(uint8_t channel) {
    float c = static_cast<float>(channel) / 255.0f;
    return (c <= 0.04045f) ? (c / 12.92f) : std::pow((c + 0.055f) / 1.055f, 2.4f);
}

} // namespace

std::optional<Rgba> parse_hex_color(std::string_view text) {
    text = trim(text);
    if (!text.empty() && text.back() == ';')
        text.remove_suffix(1);
    text = trim(text);
    if (text.empty() || text.front() != '#')
        return std::nullopt;
    text.remove_prefix(1);

    auto byte_at = [&](size_t i) -> int {
        int hi = hex_digit(text[i]);
        int lo = hex_digit(text[i + 1]);
        if (hi < 0 || lo < 0) return -1;
        return (hi << 4) | lo;
    };

    if (text.size() == 3) {
        int r = hex_digit(text[0]);
        int g = hex_digit(text[1]);
        int b = hex_digit(text[2]);
        if (r < 0 || g < 0 || b < 0) return std::nullopt;
        return Rgba{static_cast<uint8_t>(r * 17), static_cast<uint8_t>(g * 17), static_cast<uint8_t>(b * 17), 255};
    }

    if (text.size() == 6 || text.size() == 8) {
        int r = byte_at(0);
        int g = byte_at(2);
        int b = byte_at(4);
        int a = (text.size() == 8) ? byte_at(6) : 255;
        if (r < 0 || g < 0 || b < 0 || a < 0) return std::nullopt;
        return Rgba{static_cast<uint8_t>(r), static_cast<uint8_t>(g), static_cast<uint8_t>(b), static_cast<uint8_t>(a)};
    }

    return std::nullopt;
}

Palette parse_palette_text(std::string_view content, const Palette& fallback) {
    Palette out = fallback;

    size_t pos = 0;
    while (pos < content.size()) {
        size_t end = content.find('\n', pos);
        if (end == std::string_view::npos) end = content.size();
        std::string_view line = trim(content.substr(pos, end - pos));
        pos = end + 1;

        if (line.empty()) continue;

        // Format 1: @define-color <name> <#hex>;
        constexpr std::string_view kDefine = "@define-color";
        if (line.size() > kDefine.size() && line.substr(0, kDefine.size()) == kDefine &&
            std::isspace(static_cast<unsigned char>(line[kDefine.size()]))) {
            std::string_view rest = trim(line.substr(kDefine.size()));
            size_t sp = 0;
            while (sp < rest.size() && !std::isspace(static_cast<unsigned char>(rest[sp]))) ++sp;
            if (sp == 0 || sp >= rest.size()) continue;
            std::string_view key = rest.substr(0, sp);
            std::string_view val = trim(rest.substr(sp));
            if (auto c = parse_hex_color(val)) {
                apply_key(out, key, *c);
            }
            continue;
        }

        // Format 2: #hex = name  (# optional trailing comment)
        if (line.front() == '#') {
            size_t eq = line.find('=');
            if (eq == std::string_view::npos) continue;
            std::string_view hex_part = trim(line.substr(0, eq));
            std::string_view rhs = trim(line.substr(eq + 1));
            size_t comment = rhs.find('#');
            if (comment != std::string_view::npos)
                rhs = trim(rhs.substr(0, comment));
            if (auto c = parse_hex_color(hex_part)) {
                apply_key(out, rhs, *c);
            }
        }
    }

    return out;
}

float relative_luminance(Rgba c) {
    return 0.2126f * srgb_to_linear(c.r) + 0.7152f * srgb_to_linear(c.g) + 0.0722f * srgb_to_linear(c.b);
}

Rgba contrasting_outline(Rgba fill, const Palette& palette) {
    const float fill_lum = relative_luminance(fill);
    const float surf_lum = relative_luminance(palette.surface);
    const float dark_contrast = (std::max(fill_lum, surf_lum) + 0.05f) / (std::min(fill_lum, surf_lum) + 0.05f);
    if (dark_contrast >= 3.2f)
        return palette.surface;

    // Fallback to strong dark or light outline for guaranteed legibility on both light & dark themes.
    return (fill_lum >= 0.35f) ? Rgba{0x10, 0x11, 0x16, 0xff} : Rgba{0xf2, 0xf2, 0xf7, 0xff};
}

Rgba lerp_rgba(Rgba a, Rgba b, float t) {
    t = std::clamp(t, 0.0f, 1.0f);
    auto mix = [t](uint8_t x, uint8_t y) -> uint8_t {
        float v = static_cast<float>(x) + (static_cast<float>(y) - static_cast<float>(x)) * t;
        return static_cast<uint8_t>(std::clamp(std::lround(v), 0L, 255L));
    };
    return Rgba{mix(a.r, b.r), mix(a.g, b.g), mix(a.b, b.b), mix(a.a, b.a)};
}

PaletteLoader::PaletteLoader(std::string override_path) : m_override_path(std::move(override_path)) {}

void PaletteLoader::set_override_path(std::string path) {
    if (m_override_path != path) {
        m_override_path = std::move(path);
        m_last_mtime.reset();
        m_resolved_path.clear();
    }
}

std::string PaletteLoader::resolve_path() const {
    auto expand_tilde = [](const std::string& p) -> std::string {
        if (!p.empty() && p[0] == '~') {
            if (const char* home = std::getenv("HOME"))
                return std::string(home) + p.substr(1);
        }
        return p;
    };

    if (!m_override_path.empty())
        return expand_tilde(m_override_path);

    const char* xdg = std::getenv("XDG_CONFIG_HOME");
    const char* home = std::getenv("HOME");
    std::string cfg;
    if (xdg && *xdg)
        cfg = xdg;
    else if (home && *home)
        cfg = std::string(home) + "/.config";
    else
        return "";

    std::error_code ec;
    const std::string waybar_css = cfg + "/waybar/colors.css";
    if (std::filesystem::is_regular_file(waybar_css, ec))
        return waybar_css;

    const std::string matugen_base = cfg + "/matugen/_base.conf";
    if (std::filesystem::is_regular_file(matugen_base, ec))
        return matugen_base;

    return waybar_css;
}

bool PaletteLoader::refresh(bool force) {
    const std::string path = resolve_path();
    if (path.empty())
        return false;

    std::error_code ec;
    if (!std::filesystem::is_regular_file(path, ec)) {
        if (!m_resolved_path.empty()) {
            m_resolved_path.clear();
            m_last_mtime.reset();
            Palette def{};
            if (m_palette != def) {
                m_palette = def;
                return true;
            }
        }
        return false;
    }

    auto mtime = std::filesystem::last_write_time(path, ec);
    if (ec)
        return false;

    if (!force && path == m_resolved_path && m_last_mtime && *m_last_mtime == mtime)
        return false;

    std::ifstream in(path);
    if (!in)
        return false;

    std::ostringstream ss;
    ss << in.rdbuf();

    Palette next = parse_palette_text(ss.str(), Palette{});
    const bool changed = (next != m_palette) || (path != m_resolved_path);
    m_palette = next;
    m_resolved_path = path;
    m_last_mtime = mtime;
    return changed;
}

} // namespace demiarch::cursor
