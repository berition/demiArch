#include <hyprland/src/Compositor.hpp>
#include <hyprland/src/config/ConfigManager.hpp>
#include <hyprland/src/config/values/types/BoolValue.hpp>
#include <hyprland/src/config/values/types/IntValue.hpp>
#include <hyprland/src/config/values/types/StringValue.hpp>
#include <hyprland/src/debug/log/Logger.hpp>
#include <hyprland/src/event/EventBus.hpp>
#include <hyprland/src/helpers/memory/Memory.hpp>
#include <hyprland/src/helpers/time/Time.hpp>
#include <hyprland/src/managers/eventLoop/EventLoopManager.hpp>
#include <hyprland/src/output/Monitor.hpp>
#include <hyprland/src/plugins/HookSystem.hpp>
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/pointer/PointerManager.hpp>
#include <hyprland/src/pointer/cursor/CursorManager.hpp>
#include <hyprland/src/render/Renderer.hpp>
#include <hyprland/src/state/MonitorState.hpp>

#include <algorithm>
#include <bit>
#include <chrono>
#include <cmath>
#include <dlfcn.h>
#include <format>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

#include "morph.hpp"
#include "pack.hpp"
#include "palette.hpp"
#include "rasterizer.hpp"
#include "scaling.hpp"

namespace {

using namespace demiarch::cursor;

HANDLE g_handle = nullptr;

struct PluginConfig {
    SP<Config::Values::CBoolValue>   enabled;
    SP<Config::Values::CIntValue>    size;
    SP<Config::Values::CIntValue>    morph_ms;
    SP<Config::Values::CStringValue> morph_style;
    SP<Config::Values::CIntValue>    fps;
    SP<Config::Values::CStringValue> palette_file;
    SP<Config::Values::CStringValue> pack;
};

struct PluginState {
    PluginConfig         cfg;
    PaletteLoader        palette_loader;
    MorphController      morph;
    SP<CEventLoopTimer>  timer;
    CHyprSignalListener  config_reloaded_listener;
    SP<CEventLoopTimer>  scale_timer;
    std::vector<CHyprSignalListener> display_listeners;
    CursorMetricsTracker metrics;
    bool                 in_hook = false;
    CursorPack           pack;
    bool                 pack_loaded = false;
    std::string          pack_name;
    std::int64_t         pack_stamp_seen = 0;
    bool                 pack_failed = false;
};

std::unique_ptr<PluginState> g_state;

// Shape tracking goes through the renderer entry points, not CCursorManager::setCursorFromName /
// setCursorSurface. Hyprland refuses a second hook on a function that is already hooked, and
// hypr-dynamic-cursors hooks both CCursorManager functions, so hooking them made this plugin fail
// to load whenever dynamic-cursors loaded first (and would make dynamic-cursors fail if this
// plugin loaded first). Every client, cursor-shape-protocol and override request reaches
// CCursorManager through IHyprRenderer::setCursorFromName / setCursorSurface.
using OrigRendererSetCursorFromName = void (*)(void*, const std::string&, bool);
using OrigRendererSetCursorSurface  = void (*)(void*, SP<Desktop::View::CWLSurface>, int, int, bool);

// CCursorManager replaces the displayed buffer without going through the renderer when the theme
// is reloaded (updateTheme restores m_lastCursorName, and dynamic-cursors hooks updateTheme) and
// when an animated theme cursor advances. Re-apply the themed cursor after those.
using OrigSetCursorBuffer    = void (*)(void*, SP<Pointer::Cursor::CCursorBuffer>, const Vector2D&, const float&);
using OrigPublishHyprcursor  = void (*)(void*);

CFunctionHook* g_renderer_set_cursor_from_name_hook = nullptr;
CFunctionHook* g_renderer_set_cursor_surface_hook   = nullptr;
CFunctionHook* g_set_cursor_buffer_hook             = nullptr;
CFunctionHook* g_publish_hyprcursor_hook            = nullptr;

// publishHyprcursor() is private, so its address comes from the dynamic symbol table.
constexpr const char* PUBLISH_HYPRCURSOR_SYMBOL = "_ZN7Pointer6Cursor14CCursorManager17publishHyprcursorEv";

double steady_now_ms() {
    const auto now = Time::steadyNow().time_since_epoch();
    return std::chrono::duration<double, std::milli>(now).count();
}

template <typename T>
void* pmf_address(T pmf) {
    struct PMF {
        uintptr_t ptr;
        ptrdiff_t adj;
    };
    static_assert(std::is_member_function_pointer_v<T>, "must be member function pointer");
    static_assert(sizeof(T) == sizeof(PMF), "expected Itanium member function pointer layout");
    const auto rep = std::bit_cast<PMF>(pmf);
    if (rep.ptr & 0x01)
        throw std::runtime_error("unexpected virtual function pointer");
    return reinterpret_cast<void*>(rep.ptr);
}

CFunctionHook* install_hook(void* target, void* handler, const char* label) {
    Dl_info info = {};
    if (!dladdr(target, &info))
        throw std::runtime_error(std::format("missing symbol for {}", label));

    auto* hk = HyprlandAPI::createFunctionHook(g_handle, target, handler);
    if (!hk || !hk->hook())
        throw std::runtime_error(std::format("failed to hook {}", label));
    return hk;
}

// Config::Values::CIntValue::value() returns Config::INTEGER (int64_t), which is
// long on LP64 and long long on LLP64, so the int literal bounds cannot be
// deduced together with it. Convert the bounds to the value's own type, then
// narrow the clamped result to int.
template <typename T>
int clamp_config_int(T value, int lo, int hi) {
    return static_cast<int>(std::clamp(value, static_cast<T>(lo), static_cast<T>(hi)));
}

void sync_config_values() {
    if (!g_state)
        return;
    g_state->morph.set_duration_ms(static_cast<double>(clamp_config_int(g_state->cfg.morph_ms->value(), 0, 1000)));
    g_state->morph.set_style(parse_morph_style(g_state->cfg.morph_style->value()));
    g_state->palette_loader.set_override_path(g_state->cfg.palette_file->value());
}

// Size the cursor for the display under the pointer.
CursorMetrics current_cursor_metrics(Pointer::Cursor::CCursorManager* mgr) {
    std::vector<float> connected;
    float active = 0.0f;
    if (State::monitorState()) {
        for (const auto& m : State::monitorState()->monitors()) {
            if (m)
                connected.push_back(m->m_scale);
        }
        if (Pointer::mgr()) {
            if (const auto m = State::monitorState()->query().vec(Pointer::mgr()->position()).run())
                active = m->m_scale;
        }
    }

    const int configured = clamp_config_int(g_state->cfg.size->value(), 0, kMaxLogicalSize);
    const int compositor = compositor_cursor_size(mgr->getScaledSize(), connected);
    return compute_cursor_metrics(resolve_logical_size(configured, compositor), select_display_scale(active, connected));
}


// Load the selected custom pack (#519), reloading when the selection or the pack files change.
void refresh_pack() {
    if (!g_state || !g_state->cfg.pack)
        return;
    const std::string name = g_state->cfg.pack->value();
    if (name.empty() || name == "builtin") {
        if (g_state->pack_loaded || !g_state->pack_name.empty()) {
            g_state->pack = CursorPack{};
            g_state->pack_loaded = false;
            g_state->pack_name.clear();
            g_state->pack_failed = false;
        }
        return;
    }
    const std::int64_t stamp = pack_stamp(pack_directory_for(name));
    if (name == g_state->pack_name && stamp == g_state->pack_stamp_seen && (g_state->pack_loaded || g_state->pack_failed))
        return;
    g_state->pack_name = name;
    g_state->pack_stamp_seen = stamp;
    CursorPack loaded;
    std::string error;
    if (load_cursor_pack(name, loaded, error)) {
        for (const auto& w : loaded.warnings)
            Log::logger->log(Log::WARN, std::format("[demiarch-cursor] pack {}: {}", name, w));
        g_state->pack = std::move(loaded);
        g_state->pack_loaded = true;
        g_state->pack_failed = false;
    } else {
        Log::logger->log(Log::WARN, std::format("[demiarch-cursor] pack {} not used: {}; using built-in shapes", name, error));
        g_state->pack = CursorPack{};
        g_state->pack_loaded = false;
        g_state->pack_failed = true;
    }
}

void push_current_frame(Pointer::Cursor::CCursorManager* mgr, bool force_palette = false) {
    if (!g_state || !mgr || !g_state->cfg.enabled->value())
        return;
    if (g_state->morph.is_custom_surface()) {
        if (g_state->timer)
            g_state->timer->updateTimeout(std::nullopt);
        return;
    }

    sync_config_values();
    refresh_pack();
    g_state->palette_loader.refresh(force_palette);

    const double now_ms = steady_now_ms();
    const MorphFrame frame = g_state->morph.sample(now_ms);
    if (frame.custom_surface) {
        if (g_state->timer)
            g_state->timer->updateTimeout(std::nullopt);
        return;
    }

    const CursorMetrics metrics = current_cursor_metrics(mgr);
    g_state->metrics.update(metrics);
    const RasterImage img = rasterize_cursor(frame, g_state->palette_loader.palette(), metrics.logical_size, metrics.display_scale, PixelFormat::PremulBGRA8888,
                                    g_state->pack_loaded ? &g_state->pack : nullptr);

    const Vector2D px_size{static_cast<double>(img.width), static_cast<double>(img.height)};
    const Vector2D px_hotspot{static_cast<double>(img.hotspot_x), static_cast<double>(img.hotspot_y)};
    const Vec2 hs = logical_hotspot(img.hotspot_x, img.hotspot_y, metrics);
    const Vector2D hotspot{static_cast<double>(hs.x), static_cast<double>(hs.y)};

    auto buf = makeShared<Pointer::Cursor::CCursorBuffer>(img.pixels.data(), px_size, px_hotspot);
    mgr->setCursorBuffer(buf, hotspot, metrics.buffer_scale);

    if (g_state->timer) {
        if (frame.animating) {
            const int fps = clamp_config_int(g_state->cfg.fps->value(), 15, 240);
            const int delay_ms = std::max(4, 1000 / fps);
            g_state->timer->updateTimeout(std::chrono::milliseconds(delay_ms));
        } else {
            g_state->timer->updateTimeout(std::nullopt);
        }
    }
}

void on_morph_timer(SP<CEventLoopTimer>, void*) {
    if (!g_state || !Pointer::Cursor::mgr())
        return;
    push_current_frame(Pointer::Cursor::mgr().get(), false);
}

bool cursor_hidden() {
    return g_pHyprRenderer && !g_pHyprRenderer->shouldRenderCursor();
}

// Re-render when the display scale under the pointer or the cursor size changed.
void on_scale_timer(SP<CEventLoopTimer>, void*) {
    if (!g_state || g_state->in_hook || !Pointer::Cursor::mgr() || !g_state->cfg.enabled->value())
        return;
    if (g_state->morph.is_custom_surface() || cursor_hidden())
        return;

    auto* mgr = Pointer::Cursor::mgr().get();
    if (g_state->metrics.valid() && current_cursor_metrics(mgr) == g_state->metrics.current())
        return;

    g_state->in_hook = true;
    push_current_frame(mgr, false);
    g_state->in_hook = false;
}

// Deferred so CCursorManager has applied the new layout or cursor size first.
void schedule_scale_check() {
    if (g_state && g_state->scale_timer)
        g_state->scale_timer->updateTimeout(std::chrono::milliseconds(1));
}

void on_pointer_moved(const Vector2D& pos) {
    if (!g_state || !g_state->metrics.valid() || !State::monitorState())
        return;
    const auto& monitors = State::monitorState()->monitors();
    if (monitors.size() < 2)
        return;
    const auto m = State::monitorState()->query().vec(pos).run();
    if (m && sanitize_display_scale(m->m_scale) != g_state->metrics.current().display_scale)
        schedule_scale_check();
}

void hk_renderer_set_cursor_from_name(void* thisptr, const std::string& name, bool force) {
    // Call original first so CCursorManager and hypr-dynamic-cursors stay in sync
    // (e.g. dynamic-cursors shape rules such as tilting over text).
    reinterpret_cast<OrigRendererSetCursorFromName>(g_renderer_set_cursor_from_name_hook->m_original)(thisptr, name, force);

    if (!g_state || g_state->in_hook || !g_state->cfg.enabled->value())
        return;

    // A hidden cursor is left alone; unhiding sets it again with force = true.
    if (cursor_hidden() || !Pointer::Cursor::mgr())
        return;

    g_state->in_hook = true;
    g_state->morph.set_shape_name(name, steady_now_ms());
    push_current_frame(Pointer::Cursor::mgr().get(), false);
    g_state->in_hook = false;
}

void hk_renderer_set_cursor_surface(void* thisptr, SP<Desktop::View::CWLSurface> surf, int hotspot_x, int hotspot_y, bool force) {
    if (g_state) {
        const bool has_custom = surf && surf->resource();
        g_state->morph.set_custom_surface(has_custom);
        if (g_state->timer)
            g_state->timer->updateTimeout(std::nullopt);
    }

    reinterpret_cast<OrigRendererSetCursorSurface>(g_renderer_set_cursor_surface_hook->m_original)(thisptr, surf, hotspot_x, hotspot_y, force);
}

// Puts the themed cursor back after CCursorManager displayed a theme buffer of its own.
void reapply_after_theme_buffer(void* thisptr) {
    if (!g_state || g_state->in_hook || !g_state->cfg.enabled->value())
        return;
    if (g_state->morph.is_custom_surface() || cursor_hidden())
        return;

    g_state->in_hook = true;
    push_current_frame(static_cast<Pointer::Cursor::CCursorManager*>(thisptr), false);
    g_state->in_hook = false;
}

void hk_set_cursor_buffer(void* thisptr, SP<Pointer::Cursor::CCursorBuffer> buf, const Vector2D& hotspot, const float& scale) {
    reinterpret_cast<OrigSetCursorBuffer>(g_set_cursor_buffer_hook->m_original)(thisptr, buf, hotspot, scale);
    reapply_after_theme_buffer(thisptr);
}

void hk_publish_hyprcursor(void* thisptr) {
    reinterpret_cast<OrigPublishHyprcursor>(g_publish_hyprcursor_hook->m_original)(thisptr);
    reapply_after_theme_buffer(thisptr);
}

void remove_hooks() {
    for (auto** hk : {&g_renderer_set_cursor_from_name_hook, &g_renderer_set_cursor_surface_hook, &g_set_cursor_buffer_hook, &g_publish_hyprcursor_hook}) {
        if (!*hk)
            continue;
        (*hk)->unhook();
        HyprlandAPI::removeFunctionHook(g_handle, *hk);
        *hk = nullptr;
    }
}

} // namespace

// Do NOT change this function.
APICALL EXPORT std::string PLUGIN_API_VERSION() {
    return HYPRLAND_API_VERSION;
}

APICALL EXPORT PLUGIN_DESCRIPTION_INFO PLUGIN_INIT(HANDLE handle) {
    g_handle = handle;

    const std::string compositor_hash = __hyprland_api_get_hash();
    const std::string client_hash     = __hyprland_api_get_client_hash();
    if (compositor_hash != client_hash) {
        HyprlandAPI::addNotification(
            g_handle,
            "[demiarch-cursor] Version mismatch between built headers and running Hyprland",
            CHyprColor{1.0, 0.2, 0.2, 1.0},
            5000);
        throw std::runtime_error("[demiarch-cursor] Version mismatch");
    }

    g_state = std::make_unique<PluginState>();

    g_state->cfg.enabled = makeShared<Config::Values::CBoolValue>(
        "plugin:demiarch_cursor:enabled", "Enable matugen morphing cursor", true);
    g_state->cfg.size = makeShared<Config::Values::CIntValue>(
        "plugin:demiarch_cursor:size", "Logical cursor size in pixels (0 follows Hyprland's cursor size)", 0,
        Config::Values::SIntValueOptions{.min = 0, .max = 128});
    g_state->cfg.morph_ms = makeShared<Config::Values::CIntValue>(
        "plugin:demiarch_cursor:morph_ms", "Shape morph duration in milliseconds (0 disables morphing)", 330,
        Config::Values::SIntValueOptions{.min = 0, .max = 1000});
    g_state->cfg.morph_style = makeShared<Config::Values::CStringValue>(
        "plugin:demiarch_cursor:morph_style", "Shape morph style: parametric or blend", std::string{"parametric"});
    g_state->cfg.fps = makeShared<Config::Values::CIntValue>(
        "plugin:demiarch_cursor:fps", "Morph animation frame rate", 60,
        Config::Values::SIntValueOptions{.min = 15, .max = 240});
    g_state->cfg.palette_file = makeShared<Config::Values::CStringValue>(
        "plugin:demiarch_cursor:palette_file", "Optional matugen palette file override", std::string{""});
    g_state->cfg.pack = makeShared<Config::Values::CStringValue>(
        "plugin:demiarch_cursor:pack", "Custom cursor pack in ~/.config/demiarch/cursors (empty or builtin = built-in shapes)", std::string{""});

    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.enabled);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.size);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.morph_ms);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.morph_style);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.fps);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.palette_file);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.pack);

    HyprlandAPI::reloadConfig();
    sync_config_values();
    g_state->palette_loader.refresh(true);

    g_state->timer = makeShared<CEventLoopTimer>(std::nullopt, on_morph_timer, nullptr);
    g_state->scale_timer = makeShared<CEventLoopTimer>(std::nullopt, on_scale_timer, nullptr);
    if (g_pEventLoopManager) {
        g_pEventLoopManager->addTimer(g_state->timer);
        g_pEventLoopManager->addTimer(g_state->scale_timer);
    }

    try {
        g_renderer_set_cursor_from_name_hook = install_hook(
            pmf_address(&Render::IHyprRenderer::setCursorFromName),
            reinterpret_cast<void*>(&hk_renderer_set_cursor_from_name),
            "IHyprRenderer::setCursorFromName");
        g_renderer_set_cursor_surface_hook = install_hook(
            pmf_address(&Render::IHyprRenderer::setCursorSurface),
            reinterpret_cast<void*>(&hk_renderer_set_cursor_surface),
            "IHyprRenderer::setCursorSurface");
        g_set_cursor_buffer_hook = install_hook(
            pmf_address(&Pointer::Cursor::CCursorManager::setCursorBuffer),
            reinterpret_cast<void*>(&hk_set_cursor_buffer),
            "CCursorManager::setCursorBuffer");

        void* publish = dlsym(RTLD_DEFAULT, PUBLISH_HYPRCURSOR_SYMBOL);
        if (!publish)
            throw std::runtime_error("missing symbol for CCursorManager::publishHyprcursor");
        g_publish_hyprcursor_hook = install_hook(publish, reinterpret_cast<void*>(&hk_publish_hyprcursor), "CCursorManager::publishHyprcursor");
    } catch (const std::exception& e) {
        if (g_state->timer && g_pEventLoopManager)
            g_pEventLoopManager->removeTimer(g_state->timer);
        if (g_state->scale_timer && g_pEventLoopManager)
            g_pEventLoopManager->removeTimer(g_state->scale_timer);
        remove_hooks();
        g_state.reset();
        HyprlandAPI::addNotification(
            g_handle,
            std::format("[demiarch-cursor] Failed to hook cursor manager: {}", e.what()),
            CHyprColor{1.0, 0.2, 0.2, 1.0},
            5000);
        throw;
    }

    // Re-read matugen palette whenever Hyprland reloads config (matugen post_hook runs hyprctl reload).
    g_state->config_reloaded_listener = Event::bus()->m_events.config.reloaded.listen([] {
        if (!g_state || !Pointer::Cursor::mgr())
            return;
        push_current_frame(Pointer::Cursor::mgr().get(), true);
    });

    // Follow display scale changes and moves between displays with different scales.
    auto& events = Event::bus()->m_events;
    g_state->display_listeners.push_back(events.monitor.layoutChanged.listen([] { schedule_scale_check(); }));
    g_state->display_listeners.push_back(events.monitor.added.listen([](PHLMONITOR) { schedule_scale_check(); }));
    g_state->display_listeners.push_back(events.monitor.removed.listen([](PHLMONITOR) { schedule_scale_check(); }));
    g_state->display_listeners.push_back(events.monitor.focused.listen([](PHLMONITOR) { schedule_scale_check(); }));
    g_state->display_listeners.push_back(events.config.props_refreshed.listen([](const bool) { schedule_scale_check(); }));
    g_state->display_listeners.push_back(events.input.mouse.move.listen([](Vector2D pos, Event::SCallbackInfo&) { on_pointer_moved(pos); }));

    g_state->morph.set_shape(ShapeKind::Default, steady_now_ms());
    if (Pointer::Cursor::mgr())
        push_current_frame(Pointer::Cursor::mgr().get(), true);

    return {"demiarch-cursor", "Matugen-themed morphing cursor for Hyprland", "demiArch", "0.1"};
}

APICALL EXPORT void PLUGIN_EXIT() {
    remove_hooks();
    if (g_state) {
        g_state->config_reloaded_listener.reset();
        g_state->display_listeners.clear();
        if (g_state->scale_timer && g_pEventLoopManager) {
            g_state->scale_timer->updateTimeout(std::nullopt);
            g_pEventLoopManager->removeTimer(g_state->scale_timer);
            g_state->scale_timer.reset();
        }
        if (g_state->timer && g_pEventLoopManager) {
            g_state->timer->updateTimeout(std::nullopt);
            g_pEventLoopManager->removeTimer(g_state->timer);
            g_state->timer.reset();
        }
        g_state.reset();
    }
}
