#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────────────────────
# Tests for the native GTK3 Network Manager (network-manager.py + network-manager.sh, #50):
# nmcli parsing, command building, mocked execution, Ethernet-only desktop handling, and
# Waybar / Settings Hub / Hyprland / profile wiring. Runs headless with no GTK or NM daemon.
# ──────────────────────────────────────────────────────────────────────────────────────────────
set -uo pipefail

here=$(dirname "$(readlink -f "$0")")
repo=$(dirname "$here")
shared=$repo/desktops/shared
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

passed=0 failed=0
check() {
  local name=$1 cmd=$2
  if eval "$cmd"; then
    printf '  PASS  %s\n' "$name"; passed=$((passed + 1))
  else
    printf '  FAIL  %s\n' "$name"; failed=$((failed + 1))
  fi
}

# ────────────────────────────────────────────────────── 1. Python unit tests (mocked nmcli) ──
run_python_tests() {
  PYTHONDONTWRITEBYTECODE=1 python3 - "$shared/hypr/network-manager.py" "$work" <<'PY'
import importlib.util
import json
import os
import stat
import sys
import unittest

nm_path = sys.argv[1]
work = sys.argv[2]

spec = importlib.util.spec_from_file_location("network_manager", nm_path)
nm = importlib.util.module_from_spec(spec)
spec.loader.exec_module(nm)


def make_mock_nmcli(name, script_body):
    path = os.path.join(work, name)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("#!/usr/bin/env python3\n" + script_body)
    os.chmod(path, os.stat(path).st_mode | stat.S_IEXEC)
    return path


class TestNmcliParsing(unittest.TestCase):
    def test_split_nmcli_line_escapes(self):
        self.assertEqual(
            nm.split_nmcli_line(r"*:Cafe\:5G\\Guest:82:WPA2:▂▄▆█:AA\:BB\:CC\:DD\:EE\:FF:5180 MHz"),
            ["*", r"Cafe:5G\Guest", "82", "WPA2", "▂▄▆█", "AA:BB:CC:DD:EE:FF", "5180 MHz"],
        )
        self.assertEqual(
            nm.split_nmcli_line(r" : :0:--::11\:22:2412 MHz"),
            [" ", " ", "0", "--", "", "11:22", "2412 MHz"],
        )

    def test_parse_wifi_list_escaped_hidden_and_dedup(self):
        raw = "\n".join([
            r" :Office\:Main:45:WPA2:▂▄__:AA\:01:5180 MHz",
            r"*:Office\:Main:78:WPA2:▂▄▆_:AA\:02:5180 MHz",
            r" :Cafe\\Guest:91:--:▂▄▆█:BB\:01:2437 MHz",
            r" :Cafe\\Guest:60:--:▂▄▆_:BB\:02:2437 MHz",
            r" ::55:WPA3:▂▄▆_:CC\:01:5200 MHz",
            r" :HomeNet:70:WPA2:▂▄▆_:DD\:01:5180 MHz",
        ])
        nets = nm.parse_wifi_list(raw, saved_wifi_names={"HomeNet", "Office:Main"})
        # Sorted: active first (Office:Main), then saved (HomeNet), then unsaved by signal (Cafe\Guest), then hidden
        self.assertEqual([n["ssid"] for n in nets], ["Office:Main", "HomeNet", r"Cafe\Guest", ""])
        self.assertTrue(nets[0]["in_use"])
        self.assertEqual(nets[0]["signal"], 78)
        self.assertTrue(nets[0]["secured"])
        self.assertTrue(nets[0]["saved"])

        self.assertFalse(nets[2]["secured"])
        self.assertEqual(nets[2]["signal"], 91)

        self.assertTrue(nets[3]["hidden"])
        self.assertEqual(nets[3]["display_name"], "<Hidden network>")
        self.assertTrue(nets[3]["secured"])

    def test_parse_device_status_and_show(self):
        status_out = "\n".join([
            "enp5s0:ethernet:connected:Wired connection 1",
            "wg0:wireguard:connected:Work VPN",
            "lo:loopback:connected (externally):lo",
        ])
        devs = nm.parse_device_status(status_out)
        self.assertEqual(len(devs), 3)
        self.assertEqual(devs[0]["device"], "enp5s0")
        self.assertEqual(devs[1]["type"], "wireguard")

        show_out = "\n".join([
            "GENERAL.DEVICE:enp5s0",
            "GENERAL.TYPE:ethernet",
            "GENERAL.STATE:100 (connected)",
            "GENERAL.CONNECTION:Wired connection 1",
            r"GENERAL.HWADDR:AA\:BB\:CC\:DD\:EE\:FF",
            "WIRED-PROPERTIES.SPEED:2500 Mb/s",
            "IP4.ADDRESS[1]:192.168.1.42/24",
            "IP4.GATEWAY:192.168.1.1",
            "IP4.DNS[1]:1.1.1.1",
            "IP4.DNS[2]:9.9.9.9",
            r"IP6.ADDRESS[1]:2001\:db8\:\:42/64",
            r"IP6.GATEWAY:fe80\:\:1",
            "",
            "GENERAL.DEVICE:wg0",
            "GENERAL.TYPE:wireguard",
            "GENERAL.STATE:100 (connected)",
            "GENERAL.CONNECTION:Work VPN",
            "IP4.ADDRESS[1]:10.8.0.2/32",
        ])
        details = nm.parse_device_show(show_out)
        eth = details["enp5s0"]
        self.assertEqual(eth["ipv4"], ["192.168.1.42/24"])
        self.assertEqual(eth["gateway4"], "192.168.1.1")
        self.assertEqual(eth["dns4"], ["1.1.1.1", "9.9.9.9"])
        self.assertEqual(eth["ipv6"], ["2001:db8::42/64"])
        self.assertEqual(eth["speed"], "2500 Mb/s")
        self.assertEqual(details["wg0"]["ipv4"], ["10.8.0.2/32"])

    def test_parse_connections(self):
        conn_out = "\n".join([
            "Wired connection 1:uuid-eth:802-3-ethernet:enp5s0:yes:yes",
            "Work VPN:uuid-vpn:wireguard:wg0:yes:no",
            "Corp OpenVPN:uuid-ovpn:vpn::no:no",
            r"Home\:WiFi:uuid-wifi:802-11-wireless::no:yes",
            "lo:uuid-lo:loopback:lo:yes:no",
        ])
        profs = nm.parse_connections(conn_out)
        # loopback excluded
        self.assertEqual(len(profs), 4)
        by_uuid = {p["uuid"]: p for p in profs}
        self.assertTrue(by_uuid["uuid-eth"]["is_ethernet"] and by_uuid["uuid-eth"]["active"])
        self.assertTrue(by_uuid["uuid-vpn"]["is_vpn"] and by_uuid["uuid-vpn"]["active"])
        self.assertTrue(by_uuid["uuid-ovpn"]["is_vpn"] and not by_uuid["uuid-ovpn"]["active"])
        self.assertEqual(by_uuid["uuid-wifi"]["name"], "Home:WiFi")
        self.assertTrue(by_uuid["uuid-wifi"]["is_wifi"] and by_uuid["uuid-wifi"]["autoconnect"])


class TestMockedNmcliStateAndActions(unittest.TestCase):
    def test_ethernet_only_desktop_state(self):
        mock = make_mock_nmcli(
            "nmcli-eth-only",
            """
import sys
args = sys.argv[1:]
if "general" in args:
    print("running")
elif "device" in args and "status" in args:
    print("enp5s0:ethernet:connected:Wired connection 1")
    print("lo:loopback:connected (externally):lo")
elif "radio" in args and "wifi" in args:
    print("disabled")
elif "device" in args and "show" in args:
    print("GENERAL.DEVICE:enp5s0")
    print("GENERAL.TYPE:ethernet")
    print("GENERAL.STATE:100 (connected)")
    print("GENERAL.CONNECTION:Wired connection 1")
    print("WIRED-PROPERTIES.SPEED:1000 Mb/s")
    print("IP4.ADDRESS[1]:10.0.0.15/24")
    print("IP4.GATEWAY:10.0.0.1")
    print("IP4.DNS[1]:1.1.1.1")
elif "connection" in args and "show" in args:
    print("Wired connection 1:u-eth:802-3-ethernet:enp5s0:yes:yes")
    print("Mullvad WG:u-wg:wireguard::no:no")
""",
        )
        state = nm.collect_state(nmcli=mock)
        self.assertTrue(state["nm_available"])
        self.assertFalse(state["has_wifi"])
        self.assertFalse(state["wifi_enabled"])
        self.assertEqual(state["wifi_networks"], [])
        self.assertEqual(len(state["active_connections"]), 1)
        self.assertEqual(state["active_connections"][0]["device"], "enp5s0")
        self.assertEqual(state["active_connections"][0]["ipv4"], ["10.0.0.15/24"])
        self.assertEqual(state["active_connections"][0]["speed"], "1000 Mb/s")
        self.assertEqual(len(state["vpn_profiles"]), 1)
        self.assertEqual(state["vpn_profiles"][0]["name"], "Mullvad WG")

    def test_wifi_and_vpn_state(self):
        mock = make_mock_nmcli(
            "nmcli-wifi",
            """
import sys
args = sys.argv[1:]
if "general" in args:
    print("running")
elif "device" in args and "status" in args:
    print("wlan0:wifi:connected:Studio\\:5G")
    print("wg0:wireguard:connected:HomeVPN")
elif "radio" in args and "wifi" in args:
    print("enabled")
elif "device" in args and "show" in args:
    print("GENERAL.DEVICE:wlan0")
    print("GENERAL.TYPE:wifi")
    print("GENERAL.CONNECTION:Studio\\:5G")
    print("IP4.ADDRESS[1]:192.168.50.10/24")
    print("IP4.GATEWAY:192.168.50.1")
    print("IP4.DNS[1]:9.9.9.9")
elif "connection" in args and "show" in args:
    print("Studio\\:5G:u-wifi:802-11-wireless:wlan0:yes:yes")
    print("HomeVPN:u-vpn:wireguard:wg0:yes:no")
elif "wifi" in args and "list" in args:
    print("*:Studio\\:5G:84:WPA2:▂▄▆█:AA\\:BB:5180 MHz")
    print(" :CoffeeShop:52:--:▂▄__:CC\\:DD:2412 MHz")
""",
        )
        state = nm.collect_state(nmcli=mock)
        self.assertTrue(state["nm_available"])
        self.assertTrue(state["has_wifi"])
        self.assertTrue(state["wifi_enabled"])
        self.assertEqual(len(state["wifi_networks"]), 2)
        self.assertEqual(state["wifi_networks"][0]["ssid"], "Studio:5G")
        self.assertEqual(state["active_connections"][0]["signal"], 84)
        self.assertEqual(len(state["vpn_profiles"]), 1)
        self.assertTrue(state["vpn_profiles"][0]["active"])

    def test_nm_unavailable(self):
        state = nm.collect_state(nmcli=os.path.join(work, "does-not-exist-nmcli"))
        self.assertFalse(state["nm_available"])
        self.assertIn("not installed", state["error"])

    def test_command_builders_and_execution(self):
        log_path = os.path.join(work, "nmcli-calls.jsonl")
        pw_log_path = os.path.join(work, "nmcli-pwfiles.jsonl")
        mock = make_mock_nmcli(
            "nmcli-recorder",
            f"""
import json, os, stat, sys
args = sys.argv[1:]
with open({log_path!r}, "a", encoding="utf-8") as fh:
    fh.write(json.dumps(args) + "\\n")
if "passwd-file" in args:
    pf = args[args.index("passwd-file") + 1]
    mode = stat.S_IMODE(os.stat(pf).st_mode)
    content = open(pf, encoding="utf-8").read()
    with open({pw_log_path!r}, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({{"path": pf, "mode": mode, "content": content}}) + "\\n")
    if "badpass" in content:
        sys.stderr.write("Error: Connection activation failed: Secrets were required, but not provided (badpass)\\n")
        sys.exit(4)
""",
        )
        self.assertTrue(nm.set_wifi_radio(True, nmcli=mock)["ok"])
        self.assertTrue(nm.set_wifi_radio(False, nmcli=mock)["ok"])
        self.assertTrue(nm.rescan_wifi(nmcli=mock)["ok"])
        self.assertTrue(nm.connect_wifi("OpenNet", nmcli=mock)["ok"])
        self.assertTrue(nm.connect_wifi("Sec;Net$(id)", password="s3cr3t!$(whoami)", hidden=True, nmcli=mock)["ok"])
        self.assertTrue(nm.disconnect_device("wlan0", nmcli=mock)["ok"])
        self.assertTrue(nm.connection_up("u-vpn", nmcli=mock)["ok"])
        self.assertTrue(nm.connection_down("u-vpn", nmcli=mock)["ok"])
        self.assertTrue(nm.connection_delete("u-old", nmcli=mock)["ok"])
        self.assertTrue(nm.set_autoconnect("u-wifi", False, nmcli=mock)["ok"])

        fail = nm.connect_wifi("CorpWiFi", password="badpass", nmcli=mock)
        self.assertFalse(fail["ok"])
        self.assertTrue(fail["needs_password"])
        self.assertNotIn("badpass", fail["error"])

        with open(log_path, encoding="utf-8") as fh:
            calls = [json.loads(line) for line in fh]
        with open(pw_log_path, encoding="utf-8") as fh:
            pw_records = [json.loads(line) for line in fh]

        self.assertEqual(calls[0], ["radio", "wifi", "on"])
        self.assertEqual(calls[1], ["radio", "wifi", "off"])
        self.assertEqual(calls[2], ["device", "wifi", "rescan"])
        self.assertEqual(calls[3], ["device", "wifi", "connect", "OpenNet"])
        self.assertEqual(calls[4][:4], ["connection", "add", "type", "wifi"])
        self.assertIn("Sec;Net$(id)", calls[4])
        self.assertIn("802-11-wireless.hidden", calls[4])
        self.assertEqual(calls[5][:3], ["connection", "up", "id"])
        self.assertIn("passwd-file", calls[5])
        for c in calls:
            self.assertNotIn("s3cr3t!$(whoami)", c)
            self.assertNotIn("badpass", c)
            self.assertNotIn("password", c)
        self.assertEqual(len(pw_records), 2)
        self.assertEqual(pw_records[0]["mode"], 0o600)
        self.assertEqual(pw_records[0]["content"], "802-11-wireless-security.psk:s3cr3t!$(whoami)\n")
        self.assertFalse(os.path.exists(pw_records[0]["path"]))
        self.assertEqual(pw_records[1]["mode"], 0o600)
        self.assertFalse(os.path.exists(pw_records[1]["path"]))
        self.assertEqual(calls[6], ["device", "disconnect", "wlan0"])
        self.assertEqual(calls[7], ["connection", "up", "uuid", "u-vpn"])
        self.assertEqual(calls[8], ["connection", "down", "uuid", "u-vpn"])
        self.assertEqual(calls[9], ["connection", "delete", "uuid", "u-old"])
        self.assertEqual(calls[10], ["connection", "modify", "uuid", "u-wifi", "connection.autoconnect", "no"])
        self.assertEqual(calls[-1][:3], ["connection", "delete", "id"])

suite = unittest.defaultTestLoader.loadTestsFromModule(sys.modules[__name__])
result = unittest.TextTestRunner(verbosity=0).run(suite)
sys.exit(0 if result.wasSuccessful() else 1)
PY
}
check "nmcli backend: parsing, Ethernet-only desktop, Wi-Fi/VPN state, command builders & secret redaction" \
  run_python_tests

# ────────────────────────────────────────────────────── 2. CLI --dump via network-manager.sh ──
check_cli_dump() {
  local bin=$work/cli-bin
  mkdir -p "$bin"
  cat > "$bin/nmcli" <<'MOCK'
#!/usr/bin/env bash
case "$*" in
  *general*) echo "running" ;;
  *"device status"*) echo "enp5s0:ethernet:connected:Wired connection 1" ;;
  *"radio wifi"*) echo "disabled" ;;
  *"device show"*)
    printf 'GENERAL.DEVICE:enp5s0\nGENERAL.TYPE:ethernet\nGENERAL.CONNECTION:Wired connection 1\nIP4.ADDRESS[1]:192.168.1.9/24\n'
    ;;
  *"connection show"*) echo "Wired connection 1:u-1:802-3-ethernet:enp5s0:yes:yes" ;;
esac
MOCK
  chmod +x "$bin/nmcli"
  local out
  out=$(PATH=$bin:$PATH PYTHONDONTWRITEBYTECODE=1 bash "$shared/hypr/network-manager.sh" --dump) || return 1
  python3 -c 'import json, sys; d=json.loads(sys.stdin.read()); assert d["nm_available"] and not d["has_wifi"] and d["active_connections"][0]["ipv4"] == ["192.168.1.9/24"]' <<< "$out"
}
check "wrapper: network-manager.sh --dump runs network-manager.py and outputs valid state JSON" \
  check_cli_dump

# ────────────────────────────────────────────────────── 3. Desktop & Hyprland wiring ──
check "bar: the network button opens ~/.config/hypr/network-manager.sh --anchor southeast (not nmtui)" \
  'bar=$shared/hypr/demiarch-bar.py
python3 - "$bar" <<'\''PY'\''
import sys
src = open(sys.argv[1], encoding="utf-8").read()
i = src.index("os.path.join(config_home(), \"hypr\", \"network-manager.sh\"),")
assert "\"southeast\"" in src[i:i + 120], src[i:i + 120]
PY
! grep -q "nmtui" "$bar"'

check "settings-apps: demiarch-network-manager.desktop is valid and wired to network-manager.sh" \
  'desktop-file-validate "$shared/settings-apps/demiarch-network-manager.desktop" && grep -q "^X-demiArch-Action=network-manager.sh$" "$shared/settings-apps/demiarch-network-manager.desktop"'

check "profiles: network-manager.sh, network-manager.py, and demiarch_gtk.py linked in both floating and tiling" \
  'for d in floating tiling; do
    grep -q "shared/hypr/network-manager.sh:hypr/network-manager.sh" "$repo/desktops/$d/profile.conf" || exit 1
    grep -q "shared/hypr/network-manager.py:hypr/network-manager.py" "$repo/desktops/$d/profile.conf" || exit 1
    grep -q "shared/hypr/demiarch_gtk.py:hypr/demiarch_gtk.py" "$repo/desktops/$d/profile.conf" || exit 1
  done'

check "hyprland & gtk3: uses demiarch_gtk (org.demiarch.float) and rules.lua floats/centers it" \
  'grep -q "import demiarch_gtk" "$shared/hypr/network-manager.py" && grep -q "org.demiarch.float" "$shared/hypr/demiarch_gtk.py" && grep -q "org.demiarch.float" "$shared/hypr/rules.lua"'

check "bar panel: --anchor southeast opens a corner panel and password/edit steps hold it open" \
  'grep -q -- "--anchor southeast" "$shared/hypr/network-manager.py" && grep -q "set_hold_open" "$shared/hypr/network-manager.py" && grep -q "CornerPanelWindow" "$shared/hypr/demiarch_gtk.py" && grep -q "bar-panel.sh" "$shared/hypr/network-manager.sh"'

check "syntax & lint: python3 compiles cleanly and shellcheck passes with zero warnings" \
  'python3 -c "import py_compile, sys; py_compile.compile(sys.argv[1], cfile=sys.argv[2], doraise=True)" "$shared/hypr/network-manager.py" "$work/nm.pyc" && shellcheck -S warning "$shared/hypr/network-manager.sh" "$here/test-network-manager.sh"'

printf '\n%d passed, %d failed\n' "$passed" "$failed"
(( failed == 0 ))
