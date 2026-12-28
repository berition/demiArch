// demiarch-cursor-gen (#517): write the static "demiarch" Xcursor theme from the
// demiarch-cursor shapes (shapes.cpp), rasterizer (rasterizer.cpp) and matugen palette
// (palette.cpp), so XWayland and legacy apps that submit their own cursor surfaces match
// the live demiarch-cursor pointer. Built without Hyprland headers.
//
//   demiarch-cursor-gen [--output DIR] [--palette FILE] [--sizes LIST]
//
// DIR defaults to $XDG_DATA_HOME/icons/demiarch (~/.local/share/icons/demiarch).

#include "morph.hpp"
#include "palette.hpp"
#include "rasterizer.hpp"
#include "shapes.hpp"

#include <cerrno>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <system_error>
#include <vector>

#include <fcntl.h>
#include <sys/stat.h>
#include <unistd.h>

namespace fs = std::filesystem;
using namespace demiarch::cursor;

namespace {

constexpr uint32_t kXcursorMagic = 0x72756358; // "Xcur"
constexpr uint32_t kXcursorHeader = 16;
constexpr uint32_t kXcursorVersion = 0x00010000;
constexpr uint32_t kChunkImage = 0xfffd0002;
constexpr uint32_t kImageHeader = 36;
constexpr uint32_t kImageVersion = 1;

const int kDefaultSizes[] = {24, 32, 48, 64};

struct Alias {
    const char* name;
    ShapeKind   kind;
};

// Every Xcursor file is named by its shape; the other names are relative symlinks.
const Alias kAliases[] = {
    {"left_ptr", ShapeKind::Default},
    {"arrow", ShapeKind::Default},
    {"top_left_arrow", ShapeKind::Default},
    {"right_ptr", ShapeKind::Default},
    {"context-menu", ShapeKind::Default},
    {"help", ShapeKind::Default},
    {"question_arrow", ShapeKind::Default},
    {"alias", ShapeKind::Default},
    {"copy", ShapeKind::Default},
    {"cell", ShapeKind::Default},
    {"xterm", ShapeKind::Text},
    {"ibeam", ShapeKind::Text},
    {"i-beam", ShapeKind::Text},
    {"vertical-text", ShapeKind::Text},
    {"hand", ShapeKind::Pointer},
    {"hand1", ShapeKind::Pointer},
    {"hand2", ShapeKind::Pointer},
    {"pointing_hand", ShapeKind::Pointer},
    {"pointing-hand", ShapeKind::Pointer},
    {"ew-resize", ShapeKind::ResizeEW},
    {"col-resize", ShapeKind::ResizeEW},
    {"e-resize", ShapeKind::ResizeEW},
    {"w-resize", ShapeKind::ResizeEW},
    {"sb_h_double_arrow", ShapeKind::ResizeEW},
    {"h_double_arrow", ShapeKind::ResizeEW},
    {"size_hor", ShapeKind::ResizeEW},
    {"split_h", ShapeKind::ResizeEW},
    {"left_side", ShapeKind::ResizeEW},
    {"right_side", ShapeKind::ResizeEW},
    {"ns-resize", ShapeKind::ResizeNS},
    {"row-resize", ShapeKind::ResizeNS},
    {"n-resize", ShapeKind::ResizeNS},
    {"s-resize", ShapeKind::ResizeNS},
    {"sb_v_double_arrow", ShapeKind::ResizeNS},
    {"v_double_arrow", ShapeKind::ResizeNS},
    {"size_ver", ShapeKind::ResizeNS},
    {"split_v", ShapeKind::ResizeNS},
    {"top_side", ShapeKind::ResizeNS},
    {"bottom_side", ShapeKind::ResizeNS},
    {"nesw-resize", ShapeKind::ResizeNESW},
    {"ne-resize", ShapeKind::ResizeNESW},
    {"sw-resize", ShapeKind::ResizeNESW},
    {"bd_double_arrow", ShapeKind::ResizeNESW},
    {"size_bdiag", ShapeKind::ResizeNESW},
    {"top_right_corner", ShapeKind::ResizeNESW},
    {"bottom_left_corner", ShapeKind::ResizeNESW},
    {"nwse-resize", ShapeKind::ResizeNWSE},
    {"nw-resize", ShapeKind::ResizeNWSE},
    {"se-resize", ShapeKind::ResizeNWSE},
    {"fd_double_arrow", ShapeKind::ResizeNWSE},
    {"size_fdiag", ShapeKind::ResizeNWSE},
    {"top_left_corner", ShapeKind::ResizeNWSE},
    {"bottom_right_corner", ShapeKind::ResizeNWSE},
    {"all-scroll", ShapeKind::Move},
    {"fleur", ShapeKind::Move},
    {"size_all", ShapeKind::Move},
    {"openhand", ShapeKind::Grab},
    {"open-hand", ShapeKind::Grab},
    {"closedhand", ShapeKind::Grabbing},
    {"closed-hand", ShapeKind::Grabbing},
    {"dnd-move", ShapeKind::Grabbing},
    {"dnd-copy", ShapeKind::Grabbing},
    {"dnd-link", ShapeKind::Grabbing},
    {"dnd-none", ShapeKind::Grabbing},
    {"dnd-ask", ShapeKind::Grabbing},
    {"cross", ShapeKind::Crosshair},
    {"tcross", ShapeKind::Crosshair},
    {"plus", ShapeKind::Crosshair},
    {"no-drop", ShapeKind::NotAllowed},
    {"crossed_circle", ShapeKind::NotAllowed},
    {"crossed-circle", ShapeKind::NotAllowed},
    {"forbidden", ShapeKind::NotAllowed},
    {"circle", ShapeKind::NotAllowed},
    {"watch", ShapeKind::Wait},
    {"progress", ShapeKind::Wait},
    {"left_ptr_watch", ShapeKind::Wait},
    {"half-busy", ShapeKind::Wait},
};

const ShapeKind kKinds[] = {
    ShapeKind::Default,   ShapeKind::Text,    ShapeKind::Pointer,    ShapeKind::ResizeEW,
    ShapeKind::ResizeNS,  ShapeKind::ResizeNESW, ShapeKind::ResizeNWSE, ShapeKind::Move,
    ShapeKind::Grab,      ShapeKind::Grabbing, ShapeKind::Crosshair, ShapeKind::NotAllowed,
    ShapeKind::Wait,
};

struct Failure {
    std::string message;
};

[[noreturn]] void fail(const std::string& message) {
    throw Failure{message};
}

void put32(std::vector<uint8_t>& out, uint32_t v) {
    out.push_back(static_cast<uint8_t>(v & 0xff));
    out.push_back(static_cast<uint8_t>((v >> 8) & 0xff));
    out.push_back(static_cast<uint8_t>((v >> 16) & 0xff));
    out.push_back(static_cast<uint8_t>((v >> 24) & 0xff));
}

// One Xcursor file holding one image chunk per nominal size.
std::vector<uint8_t> encode_xcursor(ShapeKind kind, const Palette& palette, const std::vector<int>& sizes) {
    std::vector<RasterImage> images;
    for (int size : sizes) {
        MorphFrame frame{};
        frame.from = kind;
        frame.to = kind;
        frame.raw_progress = 1.0f;
        frame.eased_progress = 1.0f;
        frame.scale_pulse = 1.0f;
        frame.spin_phase_rad = 0.0f;
        images.push_back(rasterize_cursor(frame, palette, size, 1.0f, PixelFormat::PremulBGRA8888));
    }

    std::vector<uint8_t> out;
    const uint32_t ntoc = static_cast<uint32_t>(images.size());
    put32(out, kXcursorMagic);
    put32(out, kXcursorHeader);
    put32(out, kXcursorVersion);
    put32(out, ntoc);

    uint32_t position = kXcursorHeader + 12 * ntoc;
    for (size_t i = 0; i < images.size(); ++i) {
        put32(out, kChunkImage);
        put32(out, static_cast<uint32_t>(sizes[i]));
        put32(out, position);
        position += kImageHeader + static_cast<uint32_t>(images[i].pixels.size());
    }

    for (size_t i = 0; i < images.size(); ++i) {
        const RasterImage& img = images[i];
        auto hot = [](float v, int limit) -> uint32_t {
            long r = std::lround(static_cast<double>(v));
            if (r < 0) r = 0;
            if (r > limit - 1) r = limit - 1;
            return static_cast<uint32_t>(r);
        };
        put32(out, kImageHeader);
        put32(out, kChunkImage);
        put32(out, static_cast<uint32_t>(sizes[i]));
        put32(out, kImageVersion);
        put32(out, static_cast<uint32_t>(img.width));
        put32(out, static_cast<uint32_t>(img.height));
        put32(out, hot(img.hotspot_x, img.width));
        put32(out, hot(img.hotspot_y, img.height));
        put32(out, 0); // delay: static image
        // Premultiplied BGRA in memory is the Xcursor ARGB pixel on little-endian.
        out.insert(out.end(), img.pixels.begin(), img.pixels.end());
    }
    return out;
}

bool is_link(const fs::path& p) {
    std::error_code ec;
    return fs::is_symlink(fs::symlink_status(p, ec));
}

// Refuse PATH if it or any folder above it is a symlink. Like cursor-settings.py, the walk
// stops at $HOME when PATH is under $HOME (and otherwise goes up to the root).
void check_no_symlink_components(const fs::path& path) {
    fs::path home;
    if (const char* h = std::getenv("HOME"); h && *h && h[0] == '/')
        home = fs::path(h).lexically_normal();
    fs::path probe = fs::absolute(path).lexically_normal();
    const std::string probe_s = probe.string();
    const std::string home_s = home.string();
    const bool under_home = !home.empty() &&
        (probe == home || (probe_s.size() > home_s.size() && probe_s.compare(0, home_s.size(), home_s) == 0 &&
                           (home_s == "/" || probe_s[home_s.size()] == '/')));
    while (true) {
        if (is_link(probe))
            fail("refusing symlinked folder: " + probe.string());
        if (under_home && probe == home)
            break;
        fs::path parent = probe.parent_path();
        if (parent == probe)
            break;
        probe = parent;
    }
}

void write_file(const fs::path& path, const std::vector<uint8_t>& data) {
    int fd = ::open(path.c_str(), O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0644);
    if (fd < 0)
        fail("could not create " + path.string() + ": " + std::strerror(errno));
    size_t done = 0;
    while (done < data.size()) {
        ssize_t n = ::write(fd, data.data() + done, data.size() - done);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0) {
            ::close(fd);
            fail("could not write " + path.string());
        }
        done += static_cast<size_t>(n);
    }
    if (::close(fd) != 0)
        fail("could not finish " + path.string());
}

std::vector<int> parse_sizes(const std::string& text) {
    std::vector<int> sizes;
    std::stringstream ss(text);
    std::string item;
    while (std::getline(ss, item, ',')) {
        if (item.empty())
            fail("empty size in --sizes");
        char* end = nullptr;
        long v = std::strtol(item.c_str(), &end, 10);
        if (end == item.c_str() || *end != '\0' || v < 8 || v > 256)
            fail("invalid cursor size: " + item);
        sizes.push_back(static_cast<int>(v));
    }
    if (sizes.empty())
        fail("no cursor sizes");
    return sizes;
}

std::string default_output() {
    const char* xdg = std::getenv("XDG_DATA_HOME");
    if (xdg && *xdg && xdg[0] == '/')
        return std::string(xdg) + "/icons/demiarch";
    const char* home = std::getenv("HOME");
    if (!home || !*home)
        fail("HOME is not set");
    return std::string(home) + "/.local/share/icons/demiarch";
}

std::string make_temp_dir(const fs::path& parent, const std::string& prefix) {
    std::string templ = (parent / (prefix + "XXXXXX")).string();
    std::vector<char> buf(templ.begin(), templ.end());
    buf.push_back('\0');
    if (::mkdtemp(buf.data()) == nullptr)
        fail("could not create a temporary folder in " + parent.string() + ": " + std::strerror(errno));
    return std::string(buf.data());
}

void generate(const fs::path& output, const std::string& palette_path, const std::vector<int>& sizes) {
    fs::path dest = fs::absolute(output).lexically_normal();
    if (dest.filename().empty() || dest == dest.root_path())
        fail("invalid output folder: " + dest.string());
    fs::path parent = dest.parent_path();

    check_no_symlink_components(parent);
    if (is_link(dest))
        fail("refusing to replace a symlink: " + dest.string());
    std::error_code ec;
    if (fs::exists(dest, ec) && !fs::is_directory(dest, ec))
        fail("not a folder: " + dest.string());
    // An existing theme folder must not itself contain a symlinked cursors folder.
    if (is_link(dest / "cursors"))
        fail("refusing symlinked folder: " + (dest / "cursors").string());

    fs::create_directories(parent, ec);
    if (ec)
        fail("could not create " + parent.string() + ": " + ec.message());
    check_no_symlink_components(parent);

    PaletteLoader loader(palette_path);
    loader.refresh(true);
    const Palette& palette = loader.palette();

    fs::path stage = make_temp_dir(parent, ".demiarch-cursor-gen.");
    fs::path hold;
    try {
        fs::permissions(stage, fs::perms::owner_all | fs::perms::group_read | fs::perms::group_exec |
                                   fs::perms::others_read | fs::perms::others_exec);
        fs::path cursors = stage / "cursors";
        fs::create_directory(cursors);

        for (ShapeKind kind : kKinds) {
            std::vector<uint8_t> data = encode_xcursor(kind, palette, sizes);
            write_file(cursors / shape_name(kind), data);
        }
        for (const Alias& alias : kAliases) {
            const char* target = shape_name(alias.kind);
            if (std::strcmp(alias.name, target) == 0)
                continue;
            if (::symlink(target, (cursors / alias.name).c_str()) != 0)
                fail(std::string("could not create symlink ") + alias.name + ": " + std::strerror(errno));
        }

        const std::string index =
            "[Icon Theme]\n"
            "Name=demiarch\n"
            "Comment=demiArch cursor theme, generated from the current matugen palette\n"
            "Inherits=Adwaita\n";
        write_file(stage / "index.theme", std::vector<uint8_t>(index.begin(), index.end()));

        bool moved_old = false;
        if (fs::exists(dest, ec) || is_link(dest)) {
            hold = make_temp_dir(parent, ".demiarch-cursor-old.");
            fs::rename(dest, fs::path(hold) / "old");
            moved_old = true;
        }
        try {
            fs::rename(stage, dest);
        } catch (...) {
            if (moved_old)
                fs::rename(fs::path(hold) / "old", dest);
            throw;
        }
        stage.clear();
        if (moved_old)
            fs::remove_all(hold);
    } catch (...) {
        if (!stage.empty())
            fs::remove_all(stage, ec);
        if (!hold.empty() && fs::exists(hold, ec))
            fs::remove_all(hold, ec);
        throw;
    }
}

void usage() {
    std::cout << "usage: demiarch-cursor-gen [--output DIR] [--palette FILE] [--sizes LIST]\n"
                 "\n"
                 "Writes the demiarch Xcursor theme (default ~/.local/share/icons/demiarch)\n"
                 "from the demiarch-cursor shapes and the current matugen palette.\n";
}

} // namespace

#ifndef DEMIARCH_CURSOR_GEN_NO_MAIN
int main(int argc, char** argv) {
    std::string output;
    std::string palette;
    std::vector<int> sizes(std::begin(kDefaultSizes), std::end(kDefaultSizes));
    try {
        for (int i = 1; i < argc; ++i) {
            std::string arg = argv[i];
            auto value = [&](const char* name) -> std::string {
                if (i + 1 >= argc)
                    fail(std::string(name) + " needs a value");
                return argv[++i];
            };
            if (arg == "-h" || arg == "--help") {
                usage();
                return 0;
            } else if (arg == "--output") {
                output = value("--output");
            } else if (arg == "--palette") {
                palette = value("--palette");
            } else if (arg == "--sizes") {
                sizes = parse_sizes(value("--sizes"));
            } else {
                fail("unknown argument: " + arg);
            }
        }
        if (output.empty())
            output = default_output();
        generate(output, palette, sizes);
    } catch (const Failure& f) {
        std::cerr << "demiarch-cursor-gen: " << f.message << "\n";
        return 1;
    } catch (const std::exception& e) {
        std::cerr << "demiarch-cursor-gen: " << e.what() << "\n";
        return 1;
    }
    std::cout << "wrote the demiarch cursor theme to " << fs::absolute(output).lexically_normal().string() << "\n";
    return 0;
}
#endif
