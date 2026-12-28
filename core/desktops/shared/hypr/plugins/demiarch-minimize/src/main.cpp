#include <hyprland/src/config/values/types/BoolValue.hpp>
#include <hyprland/src/desktop/state/WindowState.hpp>
#include <hyprland/src/desktop/view/window/Window.hpp>
#include <hyprland/src/desktop/view/window/WindowBackend.hpp>
#include <hyprland/src/event/EventBus.hpp>
#include <hyprland/src/helpers/memory/Memory.hpp>
#include <hyprland/src/ipc/s2/S2.hpp>
#include <hyprland/src/plugins/PluginAPI.hpp>

#include <cstdint>
#include <memory>
#include <stdexcept>
#include <string>
#include <unordered_map>

#include "minimize_core.hpp"

// Hyprland 0.57.2 drops the minimized field of a client's state request, so an app's own
// minimize button (xdg_toplevel.set_minimized) does nothing. This plugin listens to the
// public IWindowBackend::m_events.stateRequest signal of each window and forwards that
// request as the window.minimize event. It installs no function hooks.

namespace {

using namespace demiarch::minimize;
using Desktop::View::CWindow;
using Desktop::View::eBackendType;
using Desktop::View::SBackendStateRequest;

HANDLE g_handle = nullptr;

struct PluginState {
    SP<Config::Values::CBoolValue>                           enabled;
    CHyprSignalListener                                      create_listener;
    CHyprSignalListener                                      open_listener;
    CHyprSignalListener                                      destroy_listener;
    std::unordered_map<const CWindow*, CHyprSignalListener> window_listeners;
};

std::unique_ptr<PluginState> g_state;

void on_state_request(const PHLWINDOWREF& ref, const SBackendStateRequest& request) {
    if (!g_state || !request.minimized.has_value() || !g_state->enabled->value())
        return;
    PHLWINDOW w = ref.lock();
    if (!w)
        return;

    const bool is_wayland = w->backend().type() == eBackendType::WINDOW_BACKEND_WAYLAND;
    if (!shouldForwardMinimizeRequest(is_wayland, w->mapped(), request.minimized))
        return;

    if (IPC::Socket2::sock()) {
        IPC::Socket2::sock()->postEvent({
            .event = "minimized",
            .data  = minimizedEventData(reinterpret_cast<std::uintptr_t>(w.get()), true),
        });
    }
    Event::bus()->m_events.window.minimize.emit(w, true);
}

void attach_window(const PHLWINDOW& w) {
    if (!g_state || !w || g_state->window_listeners.contains(w.get()))
        return;
    PHLWINDOWREF ref = w;
    g_state->window_listeners.emplace(w.get(), w->backend().m_events.stateRequest.listen([ref](const SBackendStateRequest& request) {
        on_state_request(ref, request);
    }));
}

void detach_window(const PHLWINDOWREF& w) {
    if (g_state)
        g_state->window_listeners.erase(w.get());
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
            "[demiarch-minimize] Version mismatch between built headers and running Hyprland",
            CHyprColor{1.0, 0.2, 0.2, 1.0},
            5000);
        throw std::runtime_error("[demiarch-minimize] Version mismatch");
    }

    g_state          = std::make_unique<PluginState>();
    g_state->enabled = makeShared<Config::Values::CBoolValue>(
        "plugin:demiarch_minimize:enabled", "Forward Wayland apps' own minimize requests", true);
    HyprlandAPI::addConfigValueV2(g_handle, g_state->enabled);
    HyprlandAPI::reloadConfig();

    auto& events               = Event::bus()->m_events.window;
    g_state->create_listener   = events.create.listen([](PHLWINDOW w) { attach_window(w); });
    g_state->open_listener     = events.open.listen([](PHLWINDOW w) { attach_window(w); });
    g_state->destroy_listener  = events.destroy.listen([](PHLWINDOWREF w) { detach_window(w); });

    if (Desktop::windowState()) {
        for (const auto& w : Desktop::windowState()->windows())
            attach_window(w);
    }

    return {"demiarch-minimize", "Forwards Wayland apps' own minimize requests", "demiArch", "0.1"};
}

APICALL EXPORT void PLUGIN_EXIT() {
    if (g_state) {
        g_state->create_listener.reset();
        g_state->open_listener.reset();
        g_state->destroy_listener.reset();
        g_state->window_listeners.clear();
        g_state.reset();
    }
}
