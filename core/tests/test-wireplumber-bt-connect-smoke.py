#!/usr/bin/env python3
# Real headless PipeWire + WirePlumber smoke test for the Bluetooth first-connect script.
# Uses an isolated HOME and runtime directory. Skipped when WirePlumber or PipeWire is absent.
#   1. the shipped script and loader start, register both hooks and serve a virtual audio sink;
#   2. copies with a syntax error or an unprotected nil call do not stop WirePlumber or audio;
#   3. an instrumented copy runs the hook bodies with the real WirePlumber State, Json and Pod APIs.
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
WP = ROOT / "core/desktops/shared/wireplumber"
SCRIPT = WP / "scripts/demiarch-bt-connect-volume.lua"
LOADER = WP / "80-demiarch-bt-connect-volume.conf"

passed = failed = skipped = 0


def wait_for(predicate, timeout=8.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.1)
    return bool(predicate())


class Session:
    def __init__(self, content):
        self.content = content
        self.procs = []

    def __enter__(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="dawt-", dir="/tmp"))
        try:
            home = self.tmp / "h"
            run = self.tmp / "r"
            self.conf_dir = home / ".config/wireplumber/wireplumber.conf.d"
            scripts = home / ".local/share/wireplumber/scripts"
            state = home / ".local/state/wireplumber"
            for d in (run, self.conf_dir, scripts, state):
                d.mkdir(parents=True, exist_ok=True)
            run.chmod(0o700)
            shutil.copy(LOADER, self.conf_dir / LOADER.name)
            (scripts / SCRIPT.name).write_text(self.content)
            (state / "default-routes").write_text(
                '[default-routes]\n'
                'bluez_card.test_saved:output:headset-output={"channelVolumes":[0.042875,0.042875]}\n'
            )
            (self.conf_dir / "99-test-headless.conf").write_text(
                "wireplumber.profiles = {\n  main = {\n"
                "    monitor.alsa = disabled\n"
                "    monitor.alsa-midi = disabled\n"
                "    monitor.bluez = disabled\n"
                "    monitor.bluez-midi = disabled\n"
                "    monitor.v4l2 = disabled\n"
                "    monitor.libcamera = disabled\n"
                "    support.reserve-device = disabled\n"
                "  }\n}\n"
            )
            self.env = {
                k: v for k, v in os.environ.items()
                if not k.startswith(("PIPEWIRE_", "WIREPLUMBER_", "PULSE_", "XDG_", "DBUS_"))
            }
            self.env.update({
                "HOME": str(home),
                "XDG_RUNTIME_DIR": str(run),
                "XDG_CONFIG_HOME": str(home / ".config"),
                "XDG_CONFIG_DIRS": "/etc/xdg",
                "XDG_DATA_HOME": str(home / ".local/share"),
                "XDG_DATA_DIRS": "/usr/local/share:/usr/share",
                "XDG_STATE_HOME": str(home / ".local/state"),
                "XDG_CACHE_HOME": str(home / ".cache"),
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={run}/no-session-bus",
                "DBUS_SYSTEM_BUS_ADDRESS": f"unix:path={run}/no-system-bus",
                "WIREPLUMBER_DEBUG": "N",
                "WIREPLUMBER_DEBUG_COLOR": "false",
            })
            if shutil.which("dbus-daemon"):
                bus = self.start("dbus-daemon", ["--session", "--nofork", "--print-address=1",
                                                 f"--address=unix:path={run}/bus"])
                bus_log = self.tmp / "dbus-daemon.log"
                if wait_for(lambda: bus_log.read_text(errors="replace").startswith("unix:")
                            or bus.poll() is not None, 3):
                    address = bus_log.read_text(errors="replace").splitlines()
                    if address and address[0].startswith("unix:"):
                        self.env["DBUS_SESSION_BUS_ADDRESS"] = address[0]
            self.pw = self.start("pipewire")
            if not wait_for(lambda: (run / "pipewire-0").exists() or self.pw.poll() is not None):
                raise AssertionError("PipeWire did not create its socket")
            assert self.pw.poll() is None, "PipeWire exited during startup"
            self.wp = self.start("wireplumber")
            node = subprocess.Popen(
                ["pw-cli", "-m", "create-node", "adapter",
                 "{ factory.name=support.null-audio-sink node.name=demiarch-smoke-sink "
                 "node.description=demiarch-smoke-sink media.class=Audio/Sink "
                 "audio.position=[FL FR] }"],
                env=self.env, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                start_new_session=True,
            )
            self.procs.append(node)
            return self
        except BaseException:
            self.print_logs()
            self.close()
            raise

    def start(self, name, args=()):
        with open(self.tmp / f"{name}.log", "w") as log:
            p = subprocess.Popen([name, *args], env=self.env, stdin=subprocess.DEVNULL,
                                 stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.procs.append(p)
        return p

    def log(self):
        text = (self.tmp / "wireplumber.log").read_text(errors="replace")
        return re.sub(r"\x1b\[[0-9;]*m", "", text)

    def cmd(self, *args):
        return subprocess.run(args, env=self.env, stdin=subprocess.DEVNULL,
                              text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=5)

    def audio(self):
        def ready():
            if self.wp.poll() is not None:
                return True
            status = self.cmd("wpctl", "status")
            if status.returncode != 0:
                return False
            return "WirePlumber" in status.stdout and "demiarch-smoke-sink" in status.stdout
        wait_for(ready)
        assert self.pw.poll() is None, "PipeWire exited"
        assert self.wp.poll() is None, f"WirePlumber exited with {self.wp.returncode}"
        status = self.cmd("wpctl", "status")
        assert status.returncode == 0, status.stderr
        assert "WirePlumber" in status.stdout, status.stdout
        assert "demiarch-smoke-sink" in status.stdout, status.stdout
        # The virtual sink must be managed by WirePlumber, not merely listed by PipeWire.
        dump = self.cmd("pw-dump")
        assert dump.returncode == 0, dump.stderr
        nodes = [o for o in json.loads(dump.stdout)
                 if ((o.get("info") or {}).get("props") or {}).get("node.name") == "demiarch-smoke-sink"]
        assert nodes, "virtual sink missing from pw-dump"
        node_id = str(nodes[0]["id"])
        vol = self.cmd("wpctl", "get-volume", node_id)
        assert vol.returncode == 0, vol.stderr

    def print_logs(self):
        for name in ("pipewire", "wireplumber"):
            p = self.tmp / f"{name}.log"
            if p.exists():
                print(f"    --- {name} log ---")
                for line in p.read_text(errors="replace").splitlines()[-80:]:
                    print("    " + line)

    def close(self):
        for p in reversed(self.procs):
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        for p in reversed(self.procs):
            try:
                p.wait(timeout=2)
            except subprocess.TimeoutExpired:
                try:
                    os.killpg(p.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                p.wait()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def __exit__(self, typ, value, tb):
        try:
            if typ is not None:
                self.print_logs()
        finally:
            self.close()


LUA_ERROR = re.compile(
    r"stack traceback|attempt to (?:call|index|perform)|Lua runtime error|"
    r"Bluetooth first-connect volume.*(?:failed|disabled)|failed to load"
)

PREFIX = r'''
local test_hooks = {}
local original_hook = SimpleEventHook
local SimpleEventHook = function (spec)
  test_hooks[spec.name] = spec
  return original_hook(spec)
end
'''

# Appended to a temporary copy. Devices and routes are simulated; State, Json, Pod and Pod
# parsing are the real WirePlumber implementations.
SUFFIX = r'''
Core.timeout_add (200, function ()
  local ok, err = pcall (function ()
    local parser = require ("common-utils")
    local writes = 0
    local function make_device (name, serial)
      local d = {
        properties = {
          ["device.name"] = name,
          ["object.serial"] = serial,
        },
      }
      function d:iterate_params (id)
        assert (id == "Route")
        local pod = Pod.Object {
          "Spa:Pod:Object:Param:Route", "Route",
          index = 0, device = 0, direction = "Output", name = "headset-output",
          props = Pod.Object {
            "Spa:Pod:Object:Param:Props", "Route",
            channelVolumes = Pod.Array ({ "Spa:Float", 1.0, 1.0 }),
          },
          save = true,
        }
        local done = false
        return function ()
          if not done then
            done = true
            return pod
          end
        end
      end
      function d:set_param (id, param)
        local route = parser.parseParam (param, id)
        assert (route and route.index == 0 and route.device == 0)
        assert (route.save == true, "route was not saved")
        local vols = route.props.properties.channelVolumes
        assert (#vols == 2 and math.abs (vols[1] - 0.125) < 0.0001
                and math.abs (vols[2] - 0.125) < 0.0001, "wrong route volume")
        writes = writes + 1
      end
      return d
    end

    local main = test_hooks["demiarch/bt-first-connect-volume"].execute
    local removed = test_hooks["demiarch/bt-first-connect-volume-removed"].execute
    local function fire (d)
      main { get_subject = function () return d end }
    end

    local fresh = make_device ("bluez_card.test_fresh", "101")
    fire (fresh)
    assert (writes == 1, "first connection did not set the safe volume: " .. writes)
    fire (fresh)
    assert (writes == 1, "the volume was set more than once")
    fire (make_device ("bluez_card.test_saved", "102"))
    fire (make_device ("alsa_card.test", "103"))
    assert (writes == 1, "saved or non-Bluetooth route was changed")
    removed { get_properties = function () return { ["object.serial"] = "101" } end }

    local broken = make_device ("bluez_card.test_error", "104")
    function broken:iterate_params () error ("simulated route error") end
    fire (broken)
    removed { get_properties = function () error ("simulated removal error") end }
  end)
  if ok then
    Log.notice ("demiarch-smoke: hook bodies passed")
  else
    Log.warning ("demiarch-smoke: hook bodies failed: " .. tostring (err))
  end
  return false
end)
'''


def good(source):
    with Session(source) as s:
        s.audio()
        log = s.log()
        assert "registered demiarch/bt-first-connect-volume" in log, "hook did not register"
        assert not LUA_ERROR.search(log), "Lua or loading error in WirePlumber log"
        time.sleep(0.5)
        assert s.wp.poll() is None, "WirePlumber did not stay up"


def broken(source, expected):
    with Session(source) as s:
        s.audio()
        assert wait_for(lambda: expected in s.log(), 3), f"missing failure message: {expected}"
        assert "optional component 'custom.demiarch-bt-connect-volume" in s.log(), "WirePlumber did not report an optional failure"
        time.sleep(0.5)
        s.audio()
        assert "registered demiarch/bt-first-connect-volume" not in s.log()


def instrumented(source):
    marker = "\nreturn M\n"
    assert marker in source, "script return marker missing"
    content = PREFIX + source.replace(marker, "\n" + SUFFIX + marker, 1)
    with Session(content) as s:
        s.audio()
        assert wait_for(lambda: "demiarch-smoke: hook bodies" in s.log(), 5)
        log = s.log()
        assert "demiarch-smoke: hook bodies passed" in log, "hook body test failed"
        assert "check failed: " in log and "simulated route error" in log
        assert "cleanup failed: " in log and "simulated removal error" in log
        assert s.wp.poll() is None


def run(name, fn):
    global passed, failed
    try:
        fn()
    except Exception as e:
        failed += 1
        print(f"  FAIL  {name}: {e}")
    else:
        passed += 1
        print(f"  PASS  {name}")


def main():
    global skipped
    missing = [c for c in ("wireplumber", "pipewire", "pw-cli", "pw-dump", "wpctl")
               if not shutil.which(c)]
    if missing:
        skipped = 5
        print("  SKIP  real WirePlumber smoke test (not installed: " + ", ".join(missing) + ")")
    else:
        version = subprocess.run(["wireplumber", "--version"], text=True,
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=5)
        print("    " + "; ".join(version.stdout.strip().splitlines()))
        source = SCRIPT.read_text()
        run("real WirePlumber: script loads, hooks register, wpctl sees managed audio",
            lambda: good(source))
        run("real WirePlumber: syntax error in the script leaves audio running",
            lambda: broken("this is not valid lua !!!\n" + source, "optional component"))
        run("real WirePlumber: unprotected load error leaves audio running",
            lambda: broken('State ("default-routes"):activate ()\n' + source,
                           "attempt to call a nil value"))
        run("real WirePlumber: hook bodies and error guards with simulated devices",
            lambda: instrumented(source))

        # Runtime initialization errors are also caught inside the shipped script.
        def caught():
            content = source.replace('local state_table = state:load ()',
                                     'local state_table = state:activate ()', 1)
            assert content != source
            with Session(content) as s:
                s.audio()
                assert "Bluetooth first-connect volume disabled:" in s.log()
                time.sleep(0.5)
                s.audio()
        run("real WirePlumber: caught initialization error warns and leaves audio running", caught)

    print(f"  {passed} passed, {failed} failed, {skipped} skipped")
    return 1 if failed else 0


if __name__ == "__main__":
    def terminate(signum, frame):
        raise SystemExit(128 + signum)
    signal.signal(signal.SIGTERM, terminate)
    sys.exit(main())
