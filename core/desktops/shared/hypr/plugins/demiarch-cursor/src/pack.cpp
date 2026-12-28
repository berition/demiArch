#include "pack.hpp"

#include <png.h>

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <map>
#include <sstream>
#include <sys/stat.h>

namespace demiarch::cursor {

namespace {

// ─────────────────────────────────────────────────────────────── small JSON ──
struct Json {
    enum class Type { Null, Bool, Number, String, Array, Object } type = Type::Null;
    bool        boolean = false;
    double      number  = 0.0;
    std::string string;
    std::vector<Json> array;
    std::map<std::string, Json> object;
};

class JsonParser {
  public:
    explicit JsonParser(std::string_view text) : m_text(text) {}

    bool parse(Json& out, std::string& error) {
        skip();
        if (!value(out, 0)) {
            error = m_error;
            return false;
        }
        skip();
        if (m_pos != m_text.size()) {
            error = "unexpected text after the JSON value";
            return false;
        }
        return true;
    }

  private:
    void skip() {
        while (m_pos < m_text.size() && (m_text[m_pos] == ' ' || m_text[m_pos] == '\n' || m_text[m_pos] == '\r' || m_text[m_pos] == '\t'))
            ++m_pos;
    }

    bool fail(const char* msg) {
        if (m_error.empty())
            m_error = std::string(msg) + " at byte " + std::to_string(m_pos);
        return false;
    }

    bool literal(std::string_view lit) {
        if (m_text.substr(m_pos, lit.size()) != lit)
            return false;
        m_pos += lit.size();
        return true;
    }

    bool value(Json& out, int depth) {
        if (depth > 16)
            return fail("JSON is nested too deeply");
        if (m_pos >= m_text.size())
            return fail("unexpected end of JSON");
        const char c = m_text[m_pos];
        if (c == '{') {
            ++m_pos;
            out.type = Json::Type::Object;
            skip();
            if (m_pos < m_text.size() && m_text[m_pos] == '}') {
                ++m_pos;
                return true;
            }
            while (true) {
                skip();
                Json key;
                if (m_pos >= m_text.size() || m_text[m_pos] != '"' || !string(key.string))
                    return fail("expected an object key");
                skip();
                if (m_pos >= m_text.size() || m_text[m_pos] != ':')
                    return fail("expected ':'");
                ++m_pos;
                skip();
                Json v;
                if (!value(v, depth + 1))
                    return false;
                out.object[key.string] = std::move(v);
                skip();
                if (m_pos < m_text.size() && m_text[m_pos] == ',') {
                    ++m_pos;
                    continue;
                }
                if (m_pos < m_text.size() && m_text[m_pos] == '}') {
                    ++m_pos;
                    return true;
                }
                return fail("expected ',' or '}'");
            }
        }
        if (c == '[') {
            ++m_pos;
            out.type = Json::Type::Array;
            skip();
            if (m_pos < m_text.size() && m_text[m_pos] == ']') {
                ++m_pos;
                return true;
            }
            while (true) {
                skip();
                Json v;
                if (!value(v, depth + 1))
                    return false;
                out.array.push_back(std::move(v));
                skip();
                if (m_pos < m_text.size() && m_text[m_pos] == ',') {
                    ++m_pos;
                    continue;
                }
                if (m_pos < m_text.size() && m_text[m_pos] == ']') {
                    ++m_pos;
                    return true;
                }
                return fail("expected ',' or ']'");
            }
        }
        if (c == '"') {
            out.type = Json::Type::String;
            return string(out.string);
        }
        if (literal("true")) {
            out.type = Json::Type::Bool;
            out.boolean = true;
            return true;
        }
        if (literal("false")) {
            out.type = Json::Type::Bool;
            out.boolean = false;
            return true;
        }
        if (literal("null")) {
            out.type = Json::Type::Null;
            return true;
        }
        const size_t start = m_pos;
        if (m_pos < m_text.size() && m_text[m_pos] == '-')
            ++m_pos;
        while (m_pos < m_text.size() && (std::isdigit(static_cast<unsigned char>(m_text[m_pos])) || m_text[m_pos] == '.' ||
                                         m_text[m_pos] == 'e' || m_text[m_pos] == 'E' || m_text[m_pos] == '+' || m_text[m_pos] == '-'))
            ++m_pos;
        if (m_pos == start)
            return fail("unexpected character");
        try {
            size_t used = 0;
            const std::string num(m_text.substr(start, m_pos - start));
            out.number = std::stod(num, &used);
            if (used != num.size() || !std::isfinite(out.number))
                return fail("invalid number");
        } catch (...) {
            return fail("invalid number");
        }
        out.type = Json::Type::Number;
        return true;
    }

    bool string(std::string& out) {
        ++m_pos; // opening quote
        out.clear();
        while (m_pos < m_text.size()) {
            const unsigned char c = static_cast<unsigned char>(m_text[m_pos++]);
            if (c == '"')
                return true;
            if (c < 0x20)
                return fail("control character in string");
            if (c != '\\') {
                out.push_back(static_cast<char>(c));
                continue;
            }
            if (m_pos >= m_text.size())
                return fail("unterminated escape");
            const char e = m_text[m_pos++];
            switch (e) {
                case '"': out.push_back('"'); break;
                case '\\': out.push_back('\\'); break;
                case '/': out.push_back('/'); break;
                case 'b': out.push_back('\b'); break;
                case 'f': out.push_back('\f'); break;
                case 'n': out.push_back('\n'); break;
                case 'r': out.push_back('\r'); break;
                case 't': out.push_back('\t'); break;
                case 'u': {
                    if (m_pos + 4 > m_text.size())
                        return fail("bad \\u escape");
                    unsigned code = 0;
                    for (int i = 0; i < 4; ++i) {
                        const char h = m_text[m_pos++];
                        code <<= 4;
                        if (h >= '0' && h <= '9') code |= static_cast<unsigned>(h - '0');
                        else if (h >= 'a' && h <= 'f') code |= static_cast<unsigned>(h - 'a' + 10);
                        else if (h >= 'A' && h <= 'F') code |= static_cast<unsigned>(h - 'A' + 10);
                        else return fail("bad \\u escape");
                    }
                    // UTF-8 encode (BMP only; surrogate pairs are kept as the replacement char).
                    if (code >= 0xD800 && code <= 0xDFFF)
                        code = 0xFFFD;
                    if (code < 0x80) {
                        out.push_back(static_cast<char>(code));
                    } else if (code < 0x800) {
                        out.push_back(static_cast<char>(0xC0 | (code >> 6)));
                        out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
                    } else {
                        out.push_back(static_cast<char>(0xE0 | (code >> 12)));
                        out.push_back(static_cast<char>(0x80 | ((code >> 6) & 0x3F)));
                        out.push_back(static_cast<char>(0x80 | (code & 0x3F)));
                    }
                    break;
                }
                default: return fail("bad escape");
            }
        }
        return fail("unterminated string");
    }

    std::string_view m_text;
    size_t           m_pos = 0;
    std::string      m_error;
};

// ───────────────────────────────────────────────────────────────── files ──
bool lstat_mode(const std::string& path, mode_t& mode, uintmax_t& size) {
    struct stat st {};
    if (::lstat(path.c_str(), &st) != 0)
        return false;
    mode = st.st_mode;
    size = static_cast<uintmax_t>(st.st_size);
    return true;
}

// Read a regular file without following a symlink.
bool read_regular_file(const std::string& path, uintmax_t max_bytes, std::string& out, std::string& error) {
    mode_t    mode = 0;
    uintmax_t size = 0;
    if (!lstat_mode(path, mode, size)) {
        error = "missing";
        return false;
    }
    if (S_ISLNK(mode)) {
        error = "is a symlink";
        return false;
    }
    if (!S_ISREG(mode)) {
        error = "is not a regular file";
        return false;
    }
    if (size > max_bytes) {
        error = "is too large";
        return false;
    }
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        error = "cannot be read";
        return false;
    }
    std::ostringstream ss;
    ss << in.rdbuf();
    out = ss.str();
    return true;
}

struct Image {
    int width  = 0;
    int height = 0;
    bool has_alpha = false;
    std::vector<uint8_t> rgba; // straight RGBA
};

bool decode_png(const std::string& bytes, Image& img, std::string& error) {
    png_image image;
    std::memset(&image, 0, sizeof image);
    image.version = PNG_IMAGE_VERSION;
    if (!png_image_begin_read_from_memory(&image, bytes.data(), bytes.size())) {
        error = std::string("not a readable PNG (") + image.message + ")";
        return false;
    }
    if (image.width < 1 || image.height < 1 || image.width > static_cast<png_uint_32>(kPackMaxImageSide) ||
        image.height > static_cast<png_uint_32>(kPackMaxImageSide) || image.width < static_cast<png_uint_32>(kPackMinImageSide) ||
        image.height < static_cast<png_uint_32>(kPackMinImageSide)) {
        error = "image must be " + std::to_string(kPackMinImageSide) + "-" + std::to_string(kPackMaxImageSide) + " pixels on each side";
        png_image_free(&image);
        return false;
    }
    img.has_alpha = (image.format & PNG_FORMAT_FLAG_ALPHA) != 0;
    image.format = PNG_FORMAT_RGBA;
    img.width = static_cast<int>(image.width);
    img.height = static_cast<int>(image.height);
    img.rgba.assign(static_cast<size_t>(img.width) * static_cast<size_t>(img.height) * 4, 0);
    if (!png_image_finish_read(&image, nullptr, img.rgba.data(), 0, nullptr)) {
        error = std::string("PNG decode failed (") + image.message + ")";
        png_image_free(&image);
        return false;
    }
    png_image_free(&image);
    return true;
}

// ─────────────────────────────────────────────────────── distance transform ──
// Felzenszwalb & Huttenlocher 1D squared distance transform.
void dt1d(const std::vector<float>& f, std::vector<float>& d, int n, std::vector<int>& v, std::vector<float>& z) {
    constexpr float kInf = 1e20f;
    int k = 0;
    v[0] = 0;
    z[0] = -kInf;
    z[1] = kInf;
    for (int q = 1; q < n; ++q) {
        float s = 0.0f;
        while (true) {
            const int   p  = v[static_cast<size_t>(k)];
            const float fq = f[static_cast<size_t>(q)];
            const float fp = f[static_cast<size_t>(p)];
            // Two sites at +INF would give INF - INF = NaN; their parabolas meet at the midpoint.
            if (fq >= kInf && fp >= kInf)
                s = static_cast<float>(q + p) / 2.0f;
            else
                s = ((fq + static_cast<float>(q * q)) - (fp + static_cast<float>(p * p))) / (2.0f * static_cast<float>(q - p));
            if (k > 0 && s <= z[static_cast<size_t>(k)]) {
                --k;
                continue;
            }
            break;
        }
        ++k;
        v[static_cast<size_t>(k)] = q;
        z[static_cast<size_t>(k)] = s;
        z[static_cast<size_t>(k + 1)] = kInf;
    }
    k = 0;
    for (int q = 0; q < n; ++q) {
        while (z[static_cast<size_t>(k + 1)] < static_cast<float>(q))
            ++k;
        const int   p  = v[static_cast<size_t>(k)];
        const float dq = static_cast<float>(q - p);
        d[static_cast<size_t>(q)] = dq * dq + f[static_cast<size_t>(p)];
    }
}

// Squared Euclidean distance from every pixel to the nearest pixel where site[i] is true.
std::vector<float> squared_distance_to(const std::vector<uint8_t>& site, int n) {
    constexpr float kInf = 1e20f;
    std::vector<float> grid(static_cast<size_t>(n * n));
    for (size_t i = 0; i < grid.size(); ++i)
        grid[i] = site[i] ? 0.0f : kInf;
    std::vector<float> f(static_cast<size_t>(n)), d(static_cast<size_t>(n)), z(static_cast<size_t>(n + 1));
    std::vector<int>   v(static_cast<size_t>(n));
    for (int x = 0; x < n; ++x) {
        for (int y = 0; y < n; ++y)
            f[static_cast<size_t>(y)] = grid[static_cast<size_t>(y * n + x)];
        dt1d(f, d, n, v, z);
        for (int y = 0; y < n; ++y)
            grid[static_cast<size_t>(y * n + x)] = d[static_cast<size_t>(y)];
    }
    for (int y = 0; y < n; ++y) {
        for (int x = 0; x < n; ++x)
            f[static_cast<size_t>(x)] = grid[static_cast<size_t>(y * n + x)];
        dt1d(f, d, n, v, z);
        for (int x = 0; x < n; ++x)
            grid[static_cast<size_t>(y * n + x)] = d[static_cast<size_t>(x)];
    }
    return grid;
}

struct StateSpec {
    ShapeKind   kind;
    const char* file;    // canonical file name
    const char* alt;     // accepted alternate file name (built-in shape name), or ""
    const char* key;     // canonical cursor.json state key
};

constexpr StateSpec kStates[] = {
    {ShapeKind::Default, "default.png", "", "default"},
    {ShapeKind::Pointer, "pointer.png", "", "pointer"},
    {ShapeKind::Text, "text.png", "", "text"},
    {ShapeKind::ResizeNS, "resize-ns.png", "ns-resize.png", "resize-ns"},
    {ShapeKind::ResizeEW, "resize-ew.png", "ew-resize.png", "resize-ew"},
    {ShapeKind::ResizeNWSE, "resize-nwse.png", "nwse-resize.png", "resize-nwse"},
    {ShapeKind::ResizeNESW, "resize-nesw.png", "nesw-resize.png", "resize-nesw"},
    {ShapeKind::Move, "move.png", "", "move"},
    {ShapeKind::Grab, "grab.png", "", "grab"},
    {ShapeKind::Grabbing, "grabbing.png", "", "grabbing"},
    {ShapeKind::Crosshair, "crosshair.png", "", "crosshair"},
    {ShapeKind::NotAllowed, "not-allowed.png", "", "not-allowed"},
    {ShapeKind::Wait, "wait.png", "", "wait"},
};

bool parse_color_mode(const Json& v, ColorMode& out) {
    if (v.type != Json::Type::String)
        return false;
    if (v.string == "auto") out = ColorMode::Auto;
    else if (v.string == "mask" || v.string == "mono" || v.string == "theme") out = ColorMode::Mask;
    else if (v.string == "color" || v.string == "full" || v.string == "original") out = ColorMode::Color;
    else return false;
    return true;
}

struct Hotspot {
    double x = 0.0;
    double y = 0.0;
    bool   pixels = false;
};

// [x, y] normalized, or {"x": .., "y": .., "unit": "normalized"|"px"}.
bool parse_hotspot(const Json& v, Hotspot& out) {
    if (v.type == Json::Type::Array && v.array.size() == 2 && v.array[0].type == Json::Type::Number && v.array[1].type == Json::Type::Number) {
        out.x = v.array[0].number;
        out.y = v.array[1].number;
        out.pixels = false;
        return true;
    }
    if (v.type == Json::Type::Object) {
        const auto ix = v.object.find("x");
        const auto iy = v.object.find("y");
        if (ix == v.object.end() || iy == v.object.end() || ix->second.type != Json::Type::Number || iy->second.type != Json::Type::Number)
            return false;
        out.x = ix->second.number;
        out.y = iy->second.number;
        const auto unit = v.object.find("unit");
        if (unit != v.object.end()) {
            if (unit->second.type != Json::Type::String)
                return false;
            if (unit->second.string == "px") out.pixels = true;
            else if (unit->second.string == "normalized") out.pixels = false;
            else return false;
        }
        return true;
    }
    return false;
}

bool safe_image_name(const std::string& name) {
    if (name.empty() || name.size() > 128 || name[0] == '.')
        return false;
    for (const char c : name) {
        const bool ok = (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9') || c == '.' || c == '_' || c == '-';
        if (!ok)
            return false;
    }
    return name.size() > 4 && name.substr(name.size() - 4) == ".png";
}

bool build_shape(const Image& img, ColorMode mode, const std::optional<Hotspot>& hotspot, float scale, PackShape& out, std::string& error) {
    const int n = std::max(img.width, img.height);
    const int off_x = (n - img.width) / 2;
    const int off_y = (n - img.height) / 2;
    const size_t cells = static_cast<size_t>(n) * static_cast<size_t>(n);

    std::vector<float>   coverage(cells, 0.0f);
    std::vector<uint8_t> rgba(cells * 4, 0);
    bool any_alpha_variation = false;
    for (int y = 0; y < img.height; ++y) {
        for (int x = 0; x < img.width; ++x) {
            const size_t src = (static_cast<size_t>(y) * static_cast<size_t>(img.width) + static_cast<size_t>(x)) * 4;
            const size_t dst = static_cast<size_t>(y + off_y) * static_cast<size_t>(n) + static_cast<size_t>(x + off_x);
            const uint8_t a = img.rgba[src + 3];
            if (a != 255)
                any_alpha_variation = true;
            for (int c = 0; c < 4; ++c)
                rgba[dst * 4 + static_cast<size_t>(c)] = img.rgba[src + static_cast<size_t>(c)];
            coverage[dst] = static_cast<float>(a) / 255.0f;
        }
    }
    const bool use_alpha = img.has_alpha && any_alpha_variation;
    if (!use_alpha) {
        // No usable alpha: dark pixels on a light background form the shape.
        for (size_t i = 0; i < cells; ++i) {
            const bool padded = rgba[i * 4 + 3] == 0;
            if (padded) {
                coverage[i] = 0.0f;
                continue;
            }
            const float lum = (0.2126f * static_cast<float>(rgba[i * 4]) + 0.7152f * static_cast<float>(rgba[i * 4 + 1]) +
                               0.0722f * static_cast<float>(rgba[i * 4 + 2])) / 255.0f;
            coverage[i] = 1.0f - lum;
            rgba[i * 4 + 3] = static_cast<uint8_t>(std::lround(coverage[i] * 255.0f));
        }
    }

    std::vector<uint8_t> inside(cells), outside(cells);
    size_t inside_count = 0;
    for (size_t i = 0; i < cells; ++i) {
        inside[i] = coverage[i] >= 0.5f ? 1 : 0;
        outside[i] = inside[i] ? 0 : 1;
        inside_count += inside[i];
    }
    if (inside_count == 0 || inside_count == cells) {
        error = "image has no visible shape (it is fully transparent or fully filled)";
        return false;
    }

    const std::vector<float> to_outside = squared_distance_to(outside, n);
    const std::vector<float> to_inside = squared_distance_to(inside, n);
    out.sdf.assign(cells, 0.0f);
    const float unit = 2.0f / static_cast<float>(n); // one pixel in normalized cursor space
    for (size_t i = 0; i < cells; ++i) {
        float d = inside[i] ? -(std::sqrt(to_outside[i]) - 0.5f) : (std::sqrt(to_inside[i]) - 0.5f);
        // Sub-pixel correction from anti-aliased coverage at the edge.
        if (std::abs(d) < 1.0f)
            d = 0.5f - coverage[i];
        out.sdf[i] = d * unit;
    }

    bool color = false;
    if (mode == ColorMode::Color) {
        color = true;
    } else if (mode == ColorMode::Auto) {
        for (size_t i = 0; i < cells && !color; ++i) {
            if (coverage[i] < 0.5f)
                continue;
            const int r = rgba[i * 4], g = rgba[i * 4 + 1], b = rgba[i * 4 + 2];
            if (std::max({r, g, b}) - std::min({r, g, b}) > 24)
                color = true;
        }
    }

    out.grid = n;
    out.width = img.width;
    out.height = img.height;
    out.rgba = std::move(rgba);
    out.color_mode = color;
    out.scale = scale;
    out.hotspot = Vec2{0.5f, 0.5f};
    if (hotspot) {
        double hx = hotspot->x;
        double hy = hotspot->y;
        if (hotspot->pixels) {
            hx = (hx + off_x + 0.0) / n;
            hy = (hy + off_y + 0.0) / n;
        }
        out.hotspot = Vec2{static_cast<float>(std::clamp(hx, 0.0, 1.0)), static_cast<float>(std::clamp(hy, 0.0, 1.0))};
    }
    return true;
}

void transform_coords(const PackShape& s, float x, float y, float spin, float& gx, float& gy) {
    if (spin != 0.0f) {
        const float c = std::cos(-spin);
        const float sn = std::sin(-spin);
        const float rx = x * c - y * sn;
        const float ry = x * sn + y * c;
        x = rx;
        y = ry;
    }
    const float scale = s.scale > 0.01f ? s.scale : 1.0f;
    x /= scale;
    y /= scale;
    // normalized [-1, 1] -> grid pixel centers
    gx = (x + 1.0f) * 0.5f * static_cast<float>(s.grid) - 0.5f;
    gy = (y + 1.0f) * 0.5f * static_cast<float>(s.grid) - 0.5f;
}

} // namespace

const PackShape* CursorPack::shape(ShapeKind kind) const {
    const auto& s = shapes[static_cast<size_t>(kind)];
    return s ? &*s : nullptr;
}

int CursorPack::shape_count() const {
    int count = 0;
    for (const auto& s : shapes)
        count += s ? 1 : 0;
    return count;
}

bool valid_pack_name(std::string_view name) {
    if (name.empty() || name.size() > 64 || name == "builtin")
        return false;
    const auto alnum = [](char c) { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') || (c >= '0' && c <= '9'); };
    if (!alnum(name[0]))
        return false;
    for (const char c : name) {
        if (!alnum(c) && c != '.' && c != '_' && c != '-')
            return false;
    }
    return true;
}

std::string pack_directory_for(std::string_view name) {
    std::string cfg;
    if (const char* xdg = std::getenv("XDG_CONFIG_HOME"); xdg && *xdg)
        cfg = xdg;
    else if (const char* home = std::getenv("HOME"); home && *home)
        cfg = std::string(home) + "/.config";
    else
        return "";
    return cfg + "/demiarch/cursors/" + std::string(name);
}

std::int64_t pack_stamp(std::string_view directory) {
    namespace fs = std::filesystem;
    std::error_code ec;
    std::int64_t stamp = 0;
    const fs::path dir{std::string(directory)};
    const auto add = [&](const fs::path& p) {
        std::error_code e;
        const auto t = fs::last_write_time(p, e);
        if (!e)
            stamp ^= static_cast<std::int64_t>(t.time_since_epoch().count()) + 0x9e3779b97f4a7c15LL + (stamp << 6) + (stamp >> 2);
    };
    if (!fs::is_directory(dir, ec))
        return 0;
    add(dir);
    for (fs::directory_iterator it(dir, ec), end; !ec && it != end; it.increment(ec))
        add(it->path());
    return stamp == 0 ? 1 : stamp;
}

bool load_cursor_pack(std::string_view name, CursorPack& out, std::string& error) {
    out = CursorPack{};
    if (!valid_pack_name(name)) {
        error = "invalid pack name";
        return false;
    }
    const std::string dir = pack_directory_for(name);
    if (dir.empty()) {
        error = "no config directory";
        return false;
    }
    mode_t    mode = 0;
    uintmax_t size = 0;
    if (!lstat_mode(dir, mode, size)) {
        error = "pack is not installed";
        return false;
    }
    if (S_ISLNK(mode) || !S_ISDIR(mode)) {
        error = "pack folder is a symlink or not a folder";
        return false;
    }
    out.name = std::string(name);
    out.directory = dir;

    Json manifest;
    bool have_manifest = false;
    const std::string manifest_path = dir + "/cursor.json";
    mode_t mmode = 0;
    uintmax_t msize = 0;
    if (lstat_mode(manifest_path, mmode, msize)) {
        std::string text, ferr;
        if (!read_regular_file(manifest_path, kPackMaxManifestBytes, text, ferr)) {
            error = "cursor.json " + ferr;
            return false;
        }
        std::string jerr;
        if (!JsonParser(text).parse(manifest, jerr) || manifest.type != Json::Type::Object) {
            error = "cursor.json is not a JSON object: " + (jerr.empty() ? std::string("wrong top-level type") : jerr);
            return false;
        }
        have_manifest = true;
    }

    ColorMode pack_mode = ColorMode::Auto;
    std::optional<Hotspot> pack_hotspot;
    float pack_scale = 1.0f;
    const Json* states = nullptr;
    if (have_manifest) {
        if (const auto it = manifest.object.find("color_mode"); it != manifest.object.end() && !parse_color_mode(it->second, pack_mode)) {
            error = "cursor.json: color_mode must be auto, mask, or color";
            return false;
        }
        if (const auto it = manifest.object.find("hotspot"); it != manifest.object.end()) {
            Hotspot h;
            if (!parse_hotspot(it->second, h)) {
                error = "cursor.json: hotspot must be [x, y] or {x, y, unit}";
                return false;
            }
            pack_hotspot = h;
        }
        if (const auto it = manifest.object.find("scale"); it != manifest.object.end()) {
            if (it->second.type != Json::Type::Number || it->second.number < 0.25 || it->second.number > 2.0) {
                error = "cursor.json: scale must be a number from 0.25 to 2";
                return false;
            }
            pack_scale = static_cast<float>(it->second.number);
        }
        if (const auto it = manifest.object.find("states"); it != manifest.object.end()) {
            if (it->second.type != Json::Type::Object) {
                error = "cursor.json: states must be an object";
                return false;
            }
            states = &it->second;
        }
    }

    for (const StateSpec& spec : kStates) {
        const Json* entry = nullptr;
        if (states) {
            auto it = states->object.find(spec.key);
            if (it == states->object.end() && spec.alt[0] != '\0')
                it = states->object.find(shape_name(spec.kind));
            if (it != states->object.end())
                entry = &it->second;
        }
        std::string file;
        ColorMode mode = pack_mode;
        std::optional<Hotspot> hotspot = pack_hotspot;
        float scale = pack_scale;
        if (entry) {
            if (entry->type == Json::Type::String) {
                file = entry->string;
            } else if (entry->type == Json::Type::Object) {
                if (const auto it = entry->object.find("image"); it != entry->object.end()) {
                    if (it->second.type != Json::Type::String) {
                        out.warnings.push_back(std::string(spec.key) + ": image must be a file name");
                        continue;
                    }
                    file = it->second.string;
                }
                if (const auto it = entry->object.find("color_mode"); it != entry->object.end() && !parse_color_mode(it->second, mode)) {
                    out.warnings.push_back(std::string(spec.key) + ": unknown color_mode");
                    continue;
                }
                if (const auto it = entry->object.find("hotspot"); it != entry->object.end()) {
                    Hotspot h;
                    if (!parse_hotspot(it->second, h)) {
                        out.warnings.push_back(std::string(spec.key) + ": invalid hotspot");
                        continue;
                    }
                    hotspot = h;
                }
                if (const auto it = entry->object.find("scale"); it != entry->object.end()) {
                    if (it->second.type != Json::Type::Number || it->second.number < 0.25 || it->second.number > 2.0) {
                        out.warnings.push_back(std::string(spec.key) + ": scale must be 0.25-2");
                        continue;
                    }
                    scale = static_cast<float>(it->second.number);
                }
            } else {
                out.warnings.push_back(std::string(spec.key) + ": state must be a file name or an object");
                continue;
            }
        }
        if (file.empty()) {
            mode_t fmode = 0;
            uintmax_t fsize = 0;
            file = spec.file;
            if (!lstat_mode(dir + "/" + file, fmode, fsize) && spec.alt[0] != '\0')
                file = spec.alt;
            if (!lstat_mode(dir + "/" + file, fmode, fsize))
                continue; // omitted state: built-in shape
        } else if (!safe_image_name(file)) {
            out.warnings.push_back(std::string(spec.key) + ": image must be a .png file name inside the pack");
            continue;
        }

        std::string bytes, ferr;
        if (!read_regular_file(dir + "/" + file, kPackMaxImageBytes, bytes, ferr)) {
            out.warnings.push_back(std::string(spec.key) + ": " + file + " " + ferr);
            continue;
        }
        Image img;
        if (!decode_png(bytes, img, ferr)) {
            out.warnings.push_back(std::string(spec.key) + ": " + file + ": " + ferr);
            continue;
        }
        PackShape shape;
        if (!build_shape(img, mode, hotspot, scale, shape, ferr)) {
            out.warnings.push_back(std::string(spec.key) + ": " + file + ": " + ferr);
            continue;
        }
        shape.file = file;
        out.shapes[static_cast<size_t>(spec.kind)] = std::move(shape);
    }

    if (out.shape_count() == 0) {
        error = "pack has no usable cursor images";
        return false;
    }
    return true;
}

float sample_pack_sdf(const PackShape& s, float x, float y, float spin_phase_rad) {
    float gx = 0.0f, gy = 0.0f;
    transform_coords(s, x, y, spin_phase_rad, gx, gy);
    const int n = s.grid;
    const float scale = s.scale > 0.01f ? s.scale : 1.0f;
    // Outside the grid, extend with the distance to the grid edge plus the edge value.
    const float cx = std::clamp(gx, 0.0f, static_cast<float>(n - 1));
    const float cy = std::clamp(gy, 0.0f, static_cast<float>(n - 1));
    const int   x0 = static_cast<int>(std::floor(cx));
    const int   y0 = static_cast<int>(std::floor(cy));
    const int   x1 = std::min(x0 + 1, n - 1);
    const int   y1 = std::min(y0 + 1, n - 1);
    const float tx = cx - static_cast<float>(x0);
    const float ty = cy - static_cast<float>(y0);
    const auto  at = [&](int px, int py) { return s.sdf[static_cast<size_t>(py) * static_cast<size_t>(n) + static_cast<size_t>(px)]; };
    const float top = at(x0, y0) + (at(x1, y0) - at(x0, y0)) * tx;
    const float bot = at(x0, y1) + (at(x1, y1) - at(x0, y1)) * tx;
    float d = top + (bot - top) * ty;
    const float dx = gx - cx;
    const float dy = gy - cy;
    if (dx != 0.0f || dy != 0.0f)
        d = std::max(d, 0.0f) + std::hypot(dx, dy) * (2.0f / static_cast<float>(n));
    return d * scale;
}

void sample_pack_color(const PackShape& s, float x, float y, float spin_phase_rad, float out_rgba[4]) {
    float gx = 0.0f, gy = 0.0f;
    transform_coords(s, x, y, spin_phase_rad, gx, gy);
    const int n = s.grid;
    out_rgba[0] = out_rgba[1] = out_rgba[2] = out_rgba[3] = 0.0f;
    if (gx < -1.0f || gy < -1.0f || gx > static_cast<float>(n) || gy > static_cast<float>(n))
        return;
    const float cx = std::clamp(gx, 0.0f, static_cast<float>(n - 1));
    const float cy = std::clamp(gy, 0.0f, static_cast<float>(n - 1));
    const int   x0 = static_cast<int>(std::floor(cx));
    const int   y0 = static_cast<int>(std::floor(cy));
    const int   x1 = std::min(x0 + 1, n - 1);
    const int   y1 = std::min(y0 + 1, n - 1);
    const float tx = cx - static_cast<float>(x0);
    const float ty = cy - static_cast<float>(y0);
    for (int c = 0; c < 4; ++c) {
        const auto at = [&](int px, int py) {
            return static_cast<float>(s.rgba[(static_cast<size_t>(py) * static_cast<size_t>(n) + static_cast<size_t>(px)) * 4 + static_cast<size_t>(c)]);
        };
        const float top = at(x0, y0) + (at(x1, y0) - at(x0, y0)) * tx;
        const float bot = at(x0, y1) + (at(x1, y1) - at(x0, y1)) * tx;
        out_rgba[c] = top + (bot - top) * ty;
    }
}

} // namespace demiarch::cursor
