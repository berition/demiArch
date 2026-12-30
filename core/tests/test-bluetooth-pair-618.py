#!/usr/bin/env python3
"""Regression test for demiArch #618: Pair must not trust a device that is not paired."""
import importlib.util
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BT = os.path.join(ROOT, "core", "desktops", "shared", "hypr", "bluetooth.py")
spec = importlib.util.spec_from_file_location("bluetooth_app", BT)
bt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bt)

ADDR = "11:22:33:44:55:66"

MOCK = r'''
import json, os, sys, threading, time
state = os.environ["BT_STATE"]
log = os.environ["BT_LOG"]
mode = os.environ.get("BT_MODE", "ok")
args = sys.argv[1:]
lock = threading.Lock()

def record(entry):
    with lock:
        with open(log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")

def has(name):
    return os.path.exists(os.path.join(state, name))

def mark(name):
    open(os.path.join(state, name), "w").close()

def emit(text):
    sys.stdout.write(text)
    sys.stdout.flush()

def prompt(text="[Earbuds]> "):
    emit("\x1b[0;94m" + text + "\x1b[0m")

def finish_pairing():
    # pairable-off: the kernel does not ask to store the key, so nothing is bonded.
    # not-bonded: Paired shows yes, but no key was stored.
    if mode in ("pairable-off", "pairable-off-stuck") and not has("pairable"):
        pass
    elif mode in ("not-bonded", "late-bond"):
        mark("paired")
    else:
        mark("paired")
        mark("bonded")
    if mode == "no-completion":
        return
    def complete():
        time.sleep(0.4)
        mark("complete")
        emit("Pairing successful\n")
    threading.Thread(target=complete, daemon=True).start()

if args[:1] == ["remove"]:
    record(["remove", args[1]])
    was_known = any(has(name) for name in ("paired", "bonded", "trusted", "connected"))
    for name in ("paired", "bonded", "trusted", "connected"):
        path = os.path.join(state, name)
        if os.path.exists(path):
            os.remove(path)
    mark("removed")
    if not was_known:
        print("Device " + args[1] + " not available")
    sys.exit(0)
if args[:1] == ["info"]:
    record(["info"])
    if mode == "late-bond" and has("closed"):
        closed = float(open(os.path.join(state, "closed")).read())
        if time.time() - closed >= 0.6:
            mark("bonded")
    print("Device " + args[1])
    for label, name in (("Paired", "paired"), ("Bonded", "bonded"),
                        ("Trusted", "trusted"), ("Connected", "connected")):
        print("\t" + label + ": " + ("yes" if has(name) else "no"))
    sys.exit(0)
if args[:1] == ["trust"]:
    record(["trust", has("bonded"), has("complete")])
    mark("trusted")
    sys.exit(0)
if args[:1] == ["connect"]:
    record(["connect", has("paired")])
    print("Attempting to connect to " + args[1])
    if mode in ("connect-fails", "connect-fails-but-connected"):
        if mode == "connect-fails-but-connected":
            mark("connected")
        emit("\x1b[0;91mFailed to connect: org.bluez.Error.Failed "
             "br-connection-page-timeout\x1b[0m\n")
        sys.exit(1)
    if mode == "connect-unavailable":
        print("Device " + args[1] + " not available")
        sys.exit(1)
    mark("connected")
    print("Connection successful")
    sys.exit(0)
if args[:1] == ["pair"]:
    # One-shot pair: exits 0 without pairing, like a session with no agent.
    record(["oneshot-pair"])
    sys.exit(0)
if args[:1] == ["--agent"]:
    record(["session", args[1], sys.stdin.isatty()])
    prompt("[bluetoothctl]> ")
    emit("Agent registered\n")
    pending = False
    for line in sys.stdin:
        cmd = line.strip()
        record(["stdin", cmd])
        if pending:
            pending = False
            prompt()
            if cmd == "0000":
                finish_pairing()
            else:
                emit("Failed to pair: org.bluez.Error.AuthenticationFailed\n")
        elif cmd == "pairable on" and mode != "pairable-off-stuck":
            mark("pairable")
            prompt("[bluetoothctl]> ")
            emit("Changing pairable on succeeded\n")
        elif cmd.startswith("pair "):
            addr = cmd.split()[1]
            if has("paired"):
                emit("Device " + addr + " is already paired, connecting instead, "
                     "remove it first to pair it again\n")
                emit("Connection successful\n")
                continue
            if mode == "not-bonded" and has("removed"):
                mark("paired")
                mark("bonded")
                mark("complete")
                emit("Pairing successful\n")
                continue
            if mode == "partial-failure":
                mark("connected")
                emit("Failed to pair: org.bluez.Error.AuthenticationFailed\n")
                continue
            if mode == "unavailable":
                prompt("[bluetoothctl]> ")
                emit("Device " + addr + " not available\n")
                continue
            if mode == "no-controller":
                prompt("[bluetoothctl]> ")
                emit("No default controller available\n")
                continue
            emit("Attempting to pair with " + addr + "\n")
            if mode in ("ok", "connect-fails", "connect-fails-but-connected", "no-completion",
                        "pairable-off", "pairable-off-stuck",
                        "not-bonded", "late-bond"):
                emit("Request confirmation\n")
                emit("Confirm passkey 123456 (auto)")
                finish_pairing()
            elif mode in ("pin", "passkey"):
                pending = True
                if mode == "pin":
                    emit("Request PIN code\n")
                    agent_prompt = "[agent] Enter PIN code: "
                else:
                    emit("Request passkey\n")
                    agent_prompt = "[agent] Enter passkey (number in 0-999999): "
                emit("\x01\x1b[1;93m\x02" + agent_prompt + "\x01\x1b[0m\x02")
            elif mode == "display":
                emit("\x1b[0;91m[agent]\x1b[0m Passkey: "
                     "\x1b[1;90m\x1b[1;97m123456\x1b[0m\n")
                emit("\x1b[0;91m[agent]\x1b[0m PIN code: 0000\n")
                prompt()
                emit("Failed to pair: org.bluez.Error.AuthenticationFailed\n")
            elif mode == "confirm":
                emit("Request confirmation\n")
                emit("Confirm passkey 123456 (auto)")
                emit("Failed to pair: org.bluez.Error.AuthenticationFailed\n")
            else:
                prompt()
                emit("Failed to pair: org.bluez.Error.AuthenticationFailed\n")
        elif cmd == "quit":
            break
    record(["stdin-closed", has("complete")])
    with open(os.path.join(state, "closed"), "w") as fh:
        fh.write(str(time.time()))
    sys.stdout.flush()
    os._exit(0)
record(["other", args])
sys.exit(0)
'''


class PairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.state = os.path.join(self.tmp.name, "state")
        os.mkdir(self.state)
        self.log = os.path.join(self.tmp.name, "log.jsonl")
        self.mock = os.path.join(self.tmp.name, "bluetoothctl")
        with open(self.mock, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env python3\n" + MOCK)
        os.chmod(self.mock, os.stat(self.mock).st_mode | stat.S_IEXEC)
        env = mock.patch.dict(os.environ, {
            "BT_STATE": self.state, "BT_LOG": self.log, "BT_MODE": "ok",
        })
        env.start()
        self.addCleanup(env.stop)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def reset_state(self):
        for name in os.listdir(self.state):
            os.remove(os.path.join(self.state, name))
        if os.path.exists(self.log):
            os.remove(self.log)

    def assert_not_trusted(self):
        kinds = [c[0] for c in self.calls()]
        self.assertNotIn("trust", kinds)
        self.assertNotIn("connect", kinds)
        self.assertFalse(os.path.exists(os.path.join(self.state, "trusted")))

    def test_failed_pair_is_not_trusted(self):
        os.environ["BT_MODE"] = "fail"
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertEqual(res, {
            "ok": False,
            "error": "Failed to pair: org.bluez.Error.AuthenticationFailed",
            "needs_pin": False,
        })
        self.assert_not_trusted()
        self.assertNotIn("oneshot-pair", [c[0] for c in self.calls()])

    def test_success_uses_agent_session_then_trusts_and_connects(self):
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertTrue(res["ok"], res)
        calls = self.calls()
        self.assertEqual([c[1] for c in calls if c[0] == "session"], ["auto"])
        self.assertIn(["stdin", "pair " + ADDR], calls)
        self.assertLess(
            calls.index(["stdin", "default-agent"]),
            calls.index(["stdin", "pair " + ADDR]),
        )
        self.assertIn(["stdin", "quit"], calls)
        self.assertIn(["stdin-closed", True], calls)
        self.assertIn(["trust", True, True], calls)
        self.assertIn(["connect", True], calls)
        self.assertLess(calls.index(["trust", True, True]), calls.index(["connect", True]))
        self.assertLess(
            calls.index(["stdin", "pairable on"]),
            calls.index(["stdin", "pair " + ADDR]),
        )

    def test_wait_for_pairing_success_is_bounded(self):
        os.environ["BT_MODE"] = "no-completion"
        start = time.monotonic()
        with mock.patch.object(bt, "PAIR_COMPLETE_TIMEOUT", 0.3):
            res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertTrue(res["ok"], res)
        self.assertLess(time.monotonic() - start, 4)
        self.assertIn(["stdin-closed", False], self.calls())

    def test_connect_failure_after_pairing_is_reported(self):
        os.environ["BT_MODE"] = "connect-fails"
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertFalse(res["ok"])
        self.assertEqual(
            res["error"],
            "Paired, but could not connect: Failed to connect: "
            "org.bluez.Error.Failed br-connection-page-timeout",
        )
        self.assertIn(["trust", True, True], self.calls())
        os.environ["BT_MODE"] = "connect-unavailable"
        self.assertEqual(
            bt.connect_device(ADDR, ctl=self.mock),
            {"ok": False, "error": f"Device {ADDR} not available"},
        )

    def test_connect_failure_is_success_when_info_shows_connected(self):
        os.environ["BT_MODE"] = "connect-fails-but-connected"
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertEqual(res, {"ok": True, "error": None, "needs_pin": False})

    def test_pin_and_passkey_requests_prompt_immediately_and_retry(self):
        for mode in ("pin", "passkey"):
            with self.subTest(mode=mode):
                self.reset_state()
                os.environ["BT_MODE"] = mode
                start = time.monotonic()
                first = bt.pair_device(ADDR, ctl=self.mock)
                self.assertLess(time.monotonic() - start, 3)
                self.assertFalse(first["ok"])
                self.assertTrue(first["needs_pin"], first)
                self.assert_not_trusted()
                self.assertNotIn(["stdin", "quit"], self.calls())

                second = bt.pair_device(ADDR, pin="0000", ctl=self.mock)
                self.assertTrue(second["ok"], second)
                sessions = [c[1] for c in self.calls() if c[0] == "session"]
                self.assertEqual(sessions, ["auto", "auto"])
                self.assertIn(["stdin", "0000"], self.calls())
                self.assertIn(["trust", True, True], self.calls())

    def test_wrong_pin_does_not_prompt_again(self):
        os.environ["BT_MODE"] = "passkey"
        res = bt.pair_device(ADDR, pin="9999", ctl=self.mock)
        self.assertFalse(res["ok"])
        self.assertFalse(res["needs_pin"], res)
        self.assertEqual(
            res["error"], "Failed to pair: org.bluez.Error.AuthenticationFailed"
        )
        self.assert_not_trusted()

    def test_confirmation_and_displayed_codes_do_not_request_pin(self):
        for mode in ("confirm", "display"):
            with self.subTest(mode=mode):
                self.reset_state()
                os.environ["BT_MODE"] = mode
                res = bt.pair_device(ADDR, ctl=self.mock)
                self.assertEqual(res, {
                    "ok": False,
                    "error": "Failed to pair: org.bluez.Error.AuthenticationFailed",
                    "needs_pin": False,
                })
                self.assert_not_trusted()

    def test_unavailable_device_and_controller_stop_early(self):
        for mode, error in (
            ("unavailable", f"Device {ADDR} not available"),
            ("no-controller", "No default controller available"),
        ):
            with self.subTest(mode=mode):
                self.reset_state()
                os.environ["BT_MODE"] = mode
                start = time.monotonic()
                res = bt.pair_device(ADDR, ctl=self.mock)
                self.assertLess(time.monotonic() - start, 3)
                self.assertEqual(res, {"ok": False, "error": error, "needs_pin": False})
                self.assert_not_trusted()

    def test_pairable_off_adapter_is_made_pairable_and_bonded(self):
        os.environ["BT_MODE"] = "pairable-off"
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertEqual(res, {"ok": True, "error": None, "needs_pin": False})
        calls = self.calls()
        self.assertLess(
            calls.index(["stdin", "pairable on"]),
            calls.index(["stdin", "pair " + ADDR]),
        )
        self.assertTrue(os.path.exists(os.path.join(self.state, "bonded")))
        self.assertIn(["trust", True, True], calls)

    def test_pairing_successful_without_bond_is_an_error(self):
        for mode in ("not-bonded", "pairable-off-stuck"):
            with self.subTest(mode=mode):
                self.reset_state()
                os.environ["BT_MODE"] = mode
                start = time.monotonic()
                res = bt.pair_device(ADDR, ctl=self.mock)
                self.assertLess(time.monotonic() - start, 10)
                self.assertFalse(res["ok"], res)
                self.assertFalse(res["needs_pin"], res)
                self.assertIn("Bonded: no", res["error"])
                self.assert_not_trusted()

    def test_bonded_arriving_late_is_success(self):
        os.environ["BT_MODE"] = "late-bond"
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertEqual(res, {"ok": True, "error": None, "needs_pin": False})
        calls = self.calls()
        self.assertIn(["trust", True, True], calls)
        self.assertNotIn(["remove", ADDR], calls)

    def test_bonded_never_arriving_fails_and_removes_device_for_retry(self):
        os.environ["BT_MODE"] = "not-bonded"
        start = time.monotonic()
        res = bt.pair_device(ADDR, ctl=self.mock)
        elapsed = time.monotonic() - start
        self.assertGreaterEqual(elapsed, bt.BOND_SETTLE_TIMEOUT)
        self.assertLess(elapsed, 8)
        self.assertEqual(res, {
            "ok": False,
            "error": (
                "Pairing finished, but the link key was not stored "
                "(Bonded: no), so the device would be forgotten later."
            ),
            "needs_pin": False,
        })
        self.assert_not_trusted()
        calls = self.calls()
        self.assertIn(["remove", ADDR], calls)
        self.assertLess(calls.index(["stdin-closed", True]), calls.index(["remove", ADDR]))

        second = bt.pair_device(ADDR, ctl=self.mock)
        self.assertEqual(second, {"ok": True, "error": None, "needs_pin": False})
        calls = self.calls()
        self.assertEqual(calls.count(["stdin", "pair " + ADDR]), 2)
        self.assertEqual(calls.count(["remove", ADDR]), 1)

    def test_other_failure_leaving_partial_device_removes_it(self):
        os.environ["BT_MODE"] = "partial-failure"
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertEqual(res, {
            "ok": False,
            "error": "Failed to pair: org.bluez.Error.AuthenticationFailed",
            "needs_pin": False,
        })
        self.assertIn(["remove", ADDR], self.calls())
        self.assert_not_trusted()

    def test_plain_failure_and_pin_prompt_keep_device_for_retry(self):
        for mode in ("fail", "pin"):
            with self.subTest(mode=mode):
                self.reset_state()
                os.environ["BT_MODE"] = mode
                res = bt.pair_device(ADDR, ctl=self.mock)
                self.assertFalse(res["ok"])
                self.assertNotIn(["remove", ADDR], self.calls())

    def test_invalid_address_does_nothing(self):
        res = bt.pair_device("nope\ntrust", ctl=self.mock)
        self.assertFalse(res["ok"])
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
