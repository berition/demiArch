#include "minimize_core.hpp"

#include <iostream>
#include <optional>

using namespace demiarch::minimize;

namespace {

int g_passed = 0;
int g_failed = 0;

void check(bool cond, const char* name) {
    if (cond) {
        std::cout << "ok   " << name << "\n";
        ++g_passed;
    } else {
        std::cout << "FAIL " << name << "\n";
        ++g_failed;
    }
}

void test_forwarding() {
    check(shouldForwardMinimizeRequest(true, true, true), "mapped Wayland window asking to minimize is forwarded");
    check(!shouldForwardMinimizeRequest(false, true, true), "XWayland window asking to minimize is ignored");
    check(!shouldForwardMinimizeRequest(true, false, true), "unmapped Wayland window is ignored");
    check(!shouldForwardMinimizeRequest(false, false, true), "unmapped XWayland window is ignored");
    check(!shouldForwardMinimizeRequest(true, true, false), "request to un-minimize is ignored");
    check(shouldForwardMinimizeRequest(true, true, std::optional<bool>{true}), "optional minimized=true is forwarded");
    check(!shouldForwardMinimizeRequest(true, true, std::optional<bool>{false}), "optional minimized=false is ignored");
    check(!shouldForwardMinimizeRequest(true, true, std::optional<bool>{}), "state request without minimized is ignored");
}

void test_event_data() {
    check(minimizedEventData(0x55aa10, true) == "55aa10,1", "minimized event data is hex address and 1");
    check(minimizedEventData(0xabc, false) == "abc,0", "minimized event data uses 0 when not minimized");
}

} // namespace

int main() {
    test_forwarding();
    test_event_data();

    std::cout << "\n" << g_passed << " passed, " << g_failed << " failed\n";
    return g_failed == 0 ? 0 : 1;
}
