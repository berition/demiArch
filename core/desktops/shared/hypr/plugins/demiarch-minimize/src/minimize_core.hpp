#pragma once

#include <cstdint>
#include <format>
#include <optional>
#include <string>

namespace demiarch::minimize {

// Whether a window backend's state request should be forwarded as a minimize request.
// Only mapped native Wayland windows are forwarded: X11 (XWayland) clients, games in
// particular, can iconify themselves without the user asking.
constexpr bool shouldForwardMinimizeRequest(bool isWayland, bool isMapped, bool requestedMinimized) {
    return isWayland && isMapped && requestedMinimized;
}

// Same decision for the optional field of a state request; requests that do not mention
// minimized (fullscreen or maximize changes) are ignored.
constexpr bool shouldForwardMinimizeRequest(bool isWayland, bool isMapped, std::optional<bool> requestedMinimized) {
    return shouldForwardMinimizeRequest(isWayland, isMapped, requestedMinimized.value_or(false));
}

// Payload of the "minimized" IPC event: the window address in hex, then the state.
inline std::string minimizedEventData(std::uintptr_t address, bool minimized) {
    return std::format("{:x},{}", address, minimized ? 1 : 0);
}

} // namespace demiarch::minimize
