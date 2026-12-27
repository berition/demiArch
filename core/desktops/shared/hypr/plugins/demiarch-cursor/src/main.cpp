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
#include <hyprland/src/plugins/HookSystem.hpp>
#include <hyprland/src/plugins/PluginAPI.hpp>
#include <hyprland/src/pointer/PointerManager.hpp>
#include <hyprland/src/pointer/cursor/CursorManager.hpp>

#include <algorithm>
#include <bit>
#include <chrono>
#include <cmath>
#include <dlfcn.h>
#include <format>
#include <memory>
#include <stdexcept>
#include <string>

#include "morph.hpp"
#include "palette.hpp"
#include "rasterizer.hpp"

namespace {

using namespace demiarch::cursor;

HANDLE g_handle = nullptr;

struct PluginConfig {
    SP<Config::Values::CBoolValue>   enabled;
    SP<Config::Values::CIntValue>    size;
    SP<Config::Values::CIntValue>    morph_ms;
    SP<Config::Values::CIntValue>    fps;
    SP<Config::Values::CStringValue> palette_file;
};

struct PluginState {
    PluginConfig         cfg;
    PaletteLoader        palette_loader;
    MorphController      morph;
    SP<CEventLoopTimer>  timer;
    CHyprSignalListener  config_reloaded_listener;
    bool                 in_hook = false;
};

std::unique_ptr<PluginState> g_state;

using OrigSetCursorFromName = void (*)(void*, const std::string&);
using OrigSetCursorSurface  = void (*)(void*, SP<Desktop::View::CWLSurface>, const Vector2D&);

CFunctionHook* g_set_cursor_from_name_hook = nullptr;
CFunctionHook* g_set_cursor_surface_hook   = nullptr;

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
    g_state->palette_loader.set_override_path(g_state->cfg.palette_file->value());
}

float cursor_scale_for(Pointer::Cursor::CCursorManager* mgr, int logical_size) {
    if (!mgr || logical_size <= 0)
        return 1.0f;
    const float scaled = mgr->getScaledSize();
    if (scaled <= 0.0f)
        return 1.0f;
    return std::clamp(std::ceil(scaled / static_cast<float>(logical_size)), 1.0f, 4.0f);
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
    g_state->palette_loader.refresh(force_palette);

    const double now_ms = steady_now_ms();
    const MorphFrame frame = g_state->morph.sample(now_ms);
    if (frame.custom_surface) {
        if (g_state->timer)
            g_state->timer->updateTimeout(std::nullopt);
        return;
    }

    const int logical_size = clamp_config_int(g_state->cfg.size->value(), 12, 128);
    const float scale = cursor_scale_for(mgr, logical_size);
    const RasterImage img = rasterize_cursor(frame, g_state->palette_loader.palette(), logical_size, scale, PixelFormat::PremulBGRA8888);

    const Vector2D px_size{static_cast<double>(img.width), static_cast<double>(img.height)};
    const Vector2D px_hotspot{static_cast<double>(img.hotspot_x), static_cast<double>(img.hotspot_y)};
    const Vector2D logical_hotspot{px_hotspot.x / static_cast<double>(scale), px_hotspot.y / static_cast<double>(scale)};

    auto buf = makeShared<Pointer::Cursor::CCursorBuffer>(img.pixels.data(), px_size, px_hotspot);
    mgr->setCursorBuffer(buf, logical_hotspot, scale);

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

void hk_set_cursor_from_name(void* thisptr, const std::string& name) {
    // Call original first so CCursorManager and hypr-dynamic-cursors stay in sync
    // (e.g. dynamic-cursors shape rules such as tilting over text).
    reinterpret_cast<OrigSetCursorFromName>(g_set_cursor_from_name_hook->m_original)(thisptr, name);

    if (!g_state || g_state->in_hook || !g_state->cfg.enabled->value())
        return;

    g_state->in_hook = true;
    g_state->morph.set_shape_name(name, steady_now_ms());
    push_current_frame(static_cast<Pointer::Cursor::CCursorManager*>(thisptr), false);
    g_state->in_hook = false;
}

void hk_set_cursor_surface(void* thisptr, SP<Desktop::View::CWLSurface> surf, const Vector2D& hotspot) {
    if (g_state) {
        const bool has_custom = surf && surf->resource();
        g_state->morph.set_custom_surface(has_custom);
        if (g_state->timer)
            g_state->timer->updateTimeout(std::nullopt);
    }

    reinterpret_cast<OrigSetCursorSurface>(g_set_cursor_surface_hook->m_original)(thisptr, surf, hotspot);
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
        "plugin:demiarch_cursor:size", "Logical cursor size in pixels", 24,
        Config::Values::SIntValueOptions{.min = 12, .max = 128});
    g_state->cfg.morph_ms = makeShared<Config::Values::CIntValue>(
        "plugin:demiarch_cursor:morph_ms", "Shape morph duration in milliseconds (0 disables morphing)", 160,
        Config::Values::SIntValueOptions{.min = 0, .max = 1000});
    g_state->cfg.fps = makeShared<Config::Values::CIntValue>(
        "plugin:demiarch_cursor:fps", "Morph animation frame rate", 60,
        Config::Values::SIntValueOptions{.min = 15, .max = 240});
    g_state->cfg.palette_file = makeShared<Config::Values::CStringValue>(
        "plugin:demiarch_cursor:palette_file", "Optional matugen palette file override", std::string{""});

    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.enabled);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.size);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.morph_ms);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.fps);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->cfg.palette_file);

    HyprlandAPI::reloadConfig();
    sync_config_values();
    g_state->palette_loader.refresh(true);

    g_state->timer = makeShared<CEventLoopTimer>(std::nullopt, on_morph_timer, nullptr);
    if (g_pEventLoopManager)
        g_pEventLoopManager->addTimer(g_state->timer);

    try {
        g_set_cursor_from_name_hook = install_hook(
            pmf_address(&Pointer::Cursor::CCursorManager::setCursorFromName),
            reinterpret_cast<void*>(&hk_set_cursor_from_name),
            "CCursorManager::setCursorFromName");
        g_set_cursor_surface_hook = install_hook(
            pmf_address(&Pointer::Cursor::CCursorManager::setCursorSurface),
            reinterpret_cast<void*>(&hk_set_cursor_surface),
            "CCursorManager::setCursorSurface");
    } catch (const std::exception& e) {
        if (g_state->timer && g_pEventLoopManager)
            g_pEventLoopManager->removeTimer(g_state->timer);
        if (g_set_cursor_from_name_hook) {
            g_set_cursor_from_name_hook->unhook();
            HyprlandAPI::removeFunctionHook(g_handle, g_set_cursor_from_name_hook);
            g_set_cursor_from_name_hook = nullptr;
        }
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

    g_state->morph.set_shape(ShapeKind::Default, steady_now_ms());
    if (Pointer::Cursor::mgr())
        push_current_frame(Pointer::Cursor::mgr().get(), true);

    return {"demiarch-cursor", "Matugen-themed morphing cursor for Hyprland", "demiArch", "0.1"};
}

APICALL EXPORT void PLUGIN_EXIT() {
    if (g_set_cursor_from_name_hook) {
        g_set_cursor_from_name_hook->unhook();
        HyprlandAPI::removeFunctionHook(g_handle, g_set_cursor_from_name_hook);
        g_set_cursor_from_name_hook = nullptr;
    }
    if (g_set_cursor_surface_hook) {
        g_set_cursor_surface_hook->unhook();
        HyprlandAPI::removeFunctionHook(g_handle, g_set_cursor_surface_hook);
        g_set_cursor_surface_hook = nullptr;
    }
    if (g_state) {
        g_state->config_reloaded_listener.reset();
        if (g_state->timer && g_pEventLoopManager) {
            g_state->timer->updateTimeout(std::nullopt);
            g_pEventLoopManager->removeTimer(g_state->timer);
            g_state->timer.reset();
        }
        g_state.reset();
    }
}
