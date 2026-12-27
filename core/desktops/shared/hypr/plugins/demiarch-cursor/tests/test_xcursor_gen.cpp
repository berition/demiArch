// Tests for demiarch-cursor-gen (#517): the Xcursor binary format of the generated
// demiarch theme, its sizes, hotspots, pixels, index.theme, alias symlinks, palette
// colors, and the symlink-safety checks.


#include "morph.hpp"
#include "palette.hpp"
#include "rasterizer.hpp"
#include "shapes.hpp"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>
#include <system_error>
#include <vector>

#include <fcntl.h>
#include <sys/wait.h>
#include <unistd.h>

namespace fs = std::filesystem;
using namespace demiarch::cursor;
#include <cstdlib>
#include <iterator>
#include <iostream>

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

std::vector<uint8_t> read_file(const fs::path& p) {
    std::ifstream in(p, std::ios::binary);
    return std::vector<uint8_t>((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());
}

uint32_t u32(const std::vector<uint8_t>& d, size_t off) {
    if (off + 4 > d.size()) return 0xffffffffu;
    return static_cast<uint32_t>(d[off]) | (static_cast<uint32_t>(d[off + 1]) << 8) |
           (static_cast<uint32_t>(d[off + 2]) << 16) | (static_cast<uint32_t>(d[off + 3]) << 24);
}

std::string g_gen = "out/demiarch-cursor-gen";

std::string read_text(const fs::path& p) {
    auto d = read_file(p);
    return std::string(d.begin(), d.end());
}

bool is_link(const fs::path& p) {
    std::error_code ec;
    return fs::is_symlink(fs::symlink_status(p, ec));
}

int run_gen(std::vector<std::string> args) {
    pid_t pid = ::fork();
    if (pid == 0) {
        std::vector<char*> argv;
        argv.push_back(g_gen.data());
        for (auto& a : args) argv.push_back(a.data());
        argv.push_back(nullptr);
        int nullfd = ::open("/dev/null", O_WRONLY);
        if (nullfd >= 0) {
            ::dup2(nullfd, 1);
            ::dup2(nullfd, 2);
        }
        ::execv(g_gen.c_str(), argv.data());
        ::_exit(127);
    }
    int status = 0;
    ::waitpid(pid, &status, 0);
    return WIFEXITED(status) && WEXITSTATUS(status) == 0 ? 0 : 1;
}



fs::path make_tmp() {
    std::string templ = (fs::temp_directory_path() / "demiarch-xcursor-test-XXXXXX").string();
    std::vector<char> buf(templ.begin(), templ.end());
    buf.push_back('\0');
    if (::mkdtemp(buf.data()) == nullptr) {
        std::cerr << "mkdtemp failed\n";
        std::exit(2);
    }
    return fs::path(buf.data());
}

void write_text(const fs::path& p, const std::string& text) {
    std::ofstream out(p);
    out << text;
}

const char* kShapes[] = {"default", "text",     "pointer", "ew-resize",  "ns-resize",
                         "nesw-resize", "nwse-resize", "move", "grab",    "grabbing",
                         "crosshair", "not-allowed", "wait"};

struct AliasCheck {
    const char* alias;
    const char* target;
};

const AliasCheck kAliasChecks[] = {
    {"left_ptr", "default"},            {"arrow", "default"},
    {"hand2", "pointer"},               {"xterm", "text"},
    {"sb_v_double_arrow", "ns-resize"}, {"sb_h_double_arrow", "ew-resize"},
    {"nwse-resize", "nwse-resize"},     {"nesw-resize", "nesw-resize"},
    {"fleur", "move"},                  {"watch", "wait"},
    {"left_ptr_watch", "wait"},         {"crossed_circle", "not-allowed"},
    {"top_left_corner", "nwse-resize"}, {"bottom_left_corner", "nesw-resize"},
    {"size_all", "move"},               {"pirate", nullptr},
};

} // namespace

int main() {
    fs::path tmp = make_tmp();
    fs::path theme = tmp / "icons" / "demiarch";
    fs::path css = tmp / "colors.css";
    write_text(css,
               "@define-color surface #101820;\n"
               "@define-color text #e0e0f0;\n"
               "@define-color muted #808090;\n"
               "@define-color primary #ff8040;\n"
               "@define-color tertiary #40ff80;\n"
               "@define-color urgent #ff4040;\n"
               "@define-color on_primary #201000;\n");

    int rc = run_gen({"--output", theme.string(), "--palette", css.string()});
    check(rc == 0, "generate: exits 0");

    // index.theme
    std::string index = [&] {
        auto d = read_file(theme / "index.theme");
        return std::string(d.begin(), d.end());
    }();
    check(index.find("[Icon Theme]") != std::string::npos, "index.theme: has [Icon Theme]");
    check(index.find("Name=demiarch") != std::string::npos, "index.theme: Name=demiarch");
    check(index.find("Inherits=Adwaita") != std::string::npos, "index.theme: Inherits=Adwaita");

    // Shape files and format
    bool all_shapes = true;
    for (const char* s : kShapes)
        if (!fs::is_regular_file(theme / "cursors" / s) || is_link(theme / "cursors" / s)) all_shapes = false;
    check(all_shapes, "theme: one regular Xcursor file per demiarch-cursor shape");

    bool header_ok = true, toc_ok = true, chunks_ok = true, sizes_ok = true, hot_ok = true;
    bool premul_ok = true, content_ok = true, pixels_match = true;
    Palette pal = parse_palette_text(read_text(css));
    for (const char* s : kShapes) {
        auto d = read_file(theme / "cursors" / s);
        if (d.size() < 16 || std::string(d.begin(), d.begin() + 4) != "Xcur" || u32(d, 4) != 16 ||
            u32(d, 8) != 0x10000 || u32(d, 12) != 4)
            header_ok = false;
        const uint32_t want_sizes[] = {24, 32, 48, 64};
        uint32_t expect_pos = 16 + 12 * 4;
        for (uint32_t i = 0; i < 4; ++i) {
            size_t toc = 16 + 12 * i;
            uint32_t type = u32(d, toc), sub = u32(d, toc + 4), pos = u32(d, toc + 8);
            if (type != 0xfffd0002) toc_ok = false;
            if (sub != want_sizes[i]) sizes_ok = false;
            if (pos != expect_pos || pos + 36 > d.size()) {
                chunks_ok = false;
                break;
            }
            uint32_t hlen = u32(d, pos), ctype = u32(d, pos + 4), csub = u32(d, pos + 8);
            uint32_t cver = u32(d, pos + 12), w = u32(d, pos + 16), h = u32(d, pos + 20);
            uint32_t xhot = u32(d, pos + 24), yhot = u32(d, pos + 28), delay = u32(d, pos + 32);
            if (hlen != 36 || ctype != 0xfffd0002 || csub != sub || cver != 1 || delay != 0) chunks_ok = false;
            if (w != want_sizes[i] || h != want_sizes[i]) sizes_ok = false;
            if (xhot != w / 2 || yhot != h / 2) hot_ok = false;
            if (pos + 36 + w * h * 4 > d.size()) {
                chunks_ok = false;
                break;
            }
            size_t visible = 0;
            for (uint32_t p = 0; p < w * h; ++p) {
                size_t o = pos + 36 + 4 * p;
                uint8_t b = d[o], g = d[o + 1], r = d[o + 2], a = d[o + 3];
                if (b > a || g > a || r > a) premul_ok = false;
                if (a > 0) ++visible;
            }
            if (visible == 0) content_ok = false;

            MorphFrame frame{};
            frame.from = frame.to = normalize_cursor_name(s);
            RasterImage img = rasterize_cursor(frame, pal, static_cast<int>(w), 1.0f, PixelFormat::PremulBGRA8888);
            if (img.pixels.size() != w * h * 4 ||
                !std::equal(img.pixels.begin(), img.pixels.end(), d.begin() + static_cast<long>(pos + 36)))
                pixels_match = false;
            expect_pos = pos + 36 + w * h * 4;
        }
        if (expect_pos != d.size()) chunks_ok = false;
    }
    check(header_ok, "format: 'Xcur' magic, header 16, version 0x10000, 4 TOC entries");
    check(toc_ok, "format: TOC entries are image chunks (0xfffd0002)");
    check(sizes_ok, "format: nominal sizes 24, 32, 48, 64 and matching image dimensions");
    check(chunks_ok, "format: image chunk headers (36, version 1, delay 0), offsets packed to end of file");
    check(hot_ok, "format: hotspots are centered");
    check(premul_ok, "format: pixels are premultiplied ARGB (no channel above alpha)");
    check(content_ok, "format: every image has visible pixels");
    check(pixels_match, "pixels: every image equals demiarch-cursor's own rasterizer output");

    // Default shape uses the palette primary (#ff8040 -> BGRA 40 80 ff)
    {
        auto d = read_file(theme / "cursors" / "default");
        uint32_t pos = u32(d, 24);
        bool found = false;
        for (size_t o = pos + 36; o + 4 <= d.size(); o += 4)
            if (d[o] == 0x40 && d[o + 1] == 0x80 && d[o + 2] == 0xff && d[o + 3] == 0xff) found = true;
        check(found, "palette: --palette colors.css primary color appears in the default cursor");
    }

    // Aliases
    for (const auto& a : kAliasChecks) {
        fs::path p = theme / "cursors" / a.alias;
        if (a.target == nullptr) {
            check(!fs::exists(p) && !is_link(p), std::string("alias: unknown name not written: ") + a.alias);
            continue;
        }
        bool ok = false;
        if (std::strcmp(a.alias, a.target) == 0) {
            ok = fs::is_regular_file(p) && !is_link(p);
        } else if (is_link(p)) {
            ok = fs::read_symlink(p) == a.target && fs::is_regular_file(p);
        }
        check(ok, std::string("alias: ") + a.alias + " -> " + a.target);
    }
    bool alias_map_ok = true, links_contained = true;
    for (const auto& entry : fs::directory_iterator(theme / "cursors")) {
        if (!is_link(entry.path())) continue;
        std::string target = fs::read_symlink(entry.path()).string();
        if (target.find('/') != std::string::npos || !fs::is_regular_file(entry.path())) links_contained = false;
        ShapeKind want = normalize_cursor_name(target);
        if (normalize_cursor_name(entry.path().filename().string()) != want) alias_map_ok = false;
    }
    check(links_contained, "alias: every symlink is relative, stays in cursors/, and resolves");
    check(alias_map_ok, "alias: every symlink maps to the same shape as demiarch-cursor's name lookup");

    // Regeneration replaces the theme and leaves no staging folders
    write_text(theme / "stale-marker", "x");
    rc = run_gen({"--output", theme.string(), "--palette", css.string()});
    size_t leftovers = 0;
    for (const auto& entry : fs::directory_iterator(tmp / "icons"))
        if (entry.path().filename().string().rfind(".demiarch-cursor-", 0) == 0) ++leftovers;
    check(rc == 0 && !fs::exists(theme / "stale-marker") && leftovers == 0,
          "regenerate: replaces the theme folder and leaves no temporary folders");

    // Custom sizes
    fs::path small = tmp / "small";
    rc = run_gen({"--output", small.string(), "--palette", css.string(), "--sizes", "16,24"});
    auto sd = read_file(small / "cursors" / "default");
    check(rc == 0 && u32(sd, 12) == 2 && u32(sd, 20) == 16 && u32(sd, 32) == 24, "--sizes: writes the requested sizes");
    check(run_gen({"--output", small.string(), "--sizes", "4"}) != 0, "--sizes: rejects an out-of-range size");
    check(run_gen({"--bogus"}) != 0, "cli: rejects an unknown argument");

    // Palette: matugen _base.conf format gives the same theme as waybar colors.css
    fs::path base = tmp / "_base.conf";
    write_text(base,
               "  #101820 = surface\n  #e0e0f0 = on_surface\n  #808090 = outline\n"
               "  #ff8040 = primary\n  #40ff80 = tertiary\n  #ff4040 = error\n  #201000 = on_primary\n");
    fs::path from_base = tmp / "from-base";
    rc = run_gen({"--output", from_base.string(), "--palette", base.string()});
    check(rc == 0 && read_file(from_base / "cursors" / "pointer") == read_file(theme / "cursors" / "pointer"),
          "palette: _base.conf format renders the same pixels as waybar colors.css");

    // Symlink safety
    fs::path outside = tmp / "outside";
    fs::create_directories(outside);
    write_text(outside / "keep", "keep");

    fs::path link_out = tmp / "link-theme";
    fs::create_directory_symlink(outside, link_out);
    rc = run_gen({"--output", link_out.string(), "--palette", css.string()});
    check(rc != 0 && is_link(link_out) && fs::exists(outside / "keep") && !fs::exists(outside / "index.theme"),
          "safety: refuses an output folder that is a symlink");

    fs::path real_parent = tmp / "real-parent";
    fs::create_directories(real_parent / "icons");
    fs::path link_parent = tmp / "link-parent";
    fs::create_directory_symlink(real_parent, link_parent);
    rc = run_gen({"--output", (link_parent / "icons" / "demiarch").string(), "--palette", css.string()});
    check(rc != 0 && !fs::exists(real_parent / "icons" / "demiarch"),
          "safety: refuses a symlinked parent folder");

    // A symlinked folder between the output and $HOME is refused; one above $HOME is not checked.
    fs::path home = tmp / "home";
    fs::create_directories(home);
    fs::create_directories(tmp / "elsewhere" / "share" / "icons");
    fs::create_directory_symlink(tmp / "elsewhere", home / ".local");
    const char* old_home = std::getenv("HOME");
    std::string saved_home = old_home ? old_home : "";
    ::setenv("HOME", home.c_str(), 1);
    rc = run_gen({"--output", (home / ".local" / "share" / "icons" / "demiarch").string(), "--palette", css.string()});
    check(rc != 0 && !fs::exists(tmp / "elsewhere" / "share" / "icons" / "demiarch"),
          "safety: refuses a symlinked ~/.local between the theme and $HOME");
    if (!saved_home.empty()) ::setenv("HOME", saved_home.c_str(), 1);

    fs::path cursors_link_theme = tmp / "cl" / "demiarch";
    fs::create_directories(cursors_link_theme);
    fs::create_directory_symlink(outside, cursors_link_theme / "cursors");
    rc = run_gen({"--output", cursors_link_theme.string(), "--palette", css.string()});
    check(rc != 0 && is_link(cursors_link_theme / "cursors") && !fs::exists(outside / "default"),
          "safety: refuses an existing theme whose cursors folder is a symlink");

    std::error_code ec;
    fs::remove_all(tmp, ec);
    std::cout << "\n" << g_passed << " passed, " << g_failed << " failed\n";
    return g_failed == 0 ? 0 : 1;
}
