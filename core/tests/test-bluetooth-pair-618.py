#!/usr/bin/env python3
"""Regression test for demiArch #618: Pair must not trust a device that is not paired."""
import importlib.util
import json
import os
import stat
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BT = os.path.join(ROOT, "core", "desktops", "shared", "hypr", "bluetooth.py")
spec = importlib.util.spec_from_file_location("bluetooth_app", BT)
bt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(bt)

ADDR = "11:22:33:44:55:66"

MOCK = r'''
import json, os, sys
state = os.environ["BT_STATE"]
log = os.environ["BT_LOG"]
mode = os.environ.get("BT_MODE", "ok")
args = sys.argv[1:]

def record(entry):
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(entry) + "\n")

def paired():
    return os.path.exists(os.path.join(state, "paired"))

if args[:1] == ["info"]:
    record(["info"])
    print("Device " + args[1])
    print("\tPaired: " + ("yes" if paired() else "no"))
    print("\tBonded: " + ("yes" if paired() else "no"))
    print("\tTrusted: " + ("yes" if os.path.exists(os.path.join(state, "trusted")) else "no"))
    print("\tConnected: " + ("yes" if os.path.exists(os.path.join(state, "connected")) else "no"))
    sys.exit(0)
if args[:1] == ["trust"]:
    record(["trust", paired()])
    open(os.path.join(state, "trusted"), "w").close()
    sys.exit(0)
if args[:1] == ["connect"]:
    record(["connect", paired()])
    if mode == "connect-fails":
        print("Failed to connect: org.bluez.Error.Failed")
        sys.exit(1)
    open(os.path.join(state, "connected"), "w").close()
    sys.exit(0)
if args[:1] == ["pair"]:
    # One-shot pair: exits 0 without pairing, like a session with no agent.
    record(["oneshot-pair"])
    sys.exit(0)
if args[:1] == ["--agent"]:
    record(["session", args[1], sys.stdin.isatty()])
    print("Agent registered", flush=True)
    for line in sys.stdin:
        cmd = line.strip()
        record(["stdin", cmd])
        if cmd.startswith("pair "):
            print("Attempting to pair with " + cmd.split()[1], flush=True)
            if mode in ("ok", "connect-fails"):
                open(os.path.join(state, "paired"), "w").close()
                print("Pairing successful", flush=True)
            elif mode == "pin" and args[1] == "KeyboardDisplay":
                print("[agent] Enter PIN code:", flush=True)
            elif mode == "pin":
                print("[agent] Enter passkey (number in 0-999999):", flush=True)
                print("Failed to pair: org.bluez.Error.AuthenticationCanceled", flush=True)
            else:
                print("Failed to pair: org.bluez.Error.AuthenticationFailed", flush=True)
        elif mode == "pin" and cmd == "0000":
            open(os.path.join(state, "paired"), "w").close()
            print("Pairing successful", flush=True)
        elif cmd == "quit":
            break
    record(["stdin-closed"])
    sys.exit(0)
record(["other", args])
sys.exit(0)
'''


class PairTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = os.path.join(self.tmp.name, "state")
        os.mkdir(self.state)
        self.log = os.path.join(self.tmp.name, "log.jsonl")
        self.mock = os.path.join(self.tmp.name, "bluetoothctl")
        with open(self.mock, "w", encoding="utf-8") as fh:
            fh.write("#!/usr/bin/env python3\n" + MOCK)
        os.chmod(self.mock, os.stat(self.mock).st_mode | stat.S_IEXEC)
        os.environ["BT_STATE"] = self.state
        os.environ["BT_LOG"] = self.log

    def tearDown(self):
        self.tmp.cleanup()

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def test_failed_pair_is_not_trusted(self):
        os.environ["BT_MODE"] = "fail"
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertFalse(res["ok"])
        self.assertIn("Failed to pair", res["error"])
        kinds = [c[0] for c in self.calls()]
        self.assertNotIn("trust", kinds)
        self.assertNotIn("connect", kinds)
        self.assertNotIn("oneshot-pair", kinds)
        self.assertFalse(os.path.exists(os.path.join(self.state, "trusted")))

    def test_success_uses_agent_session_then_trusts_and_connects(self):
        os.environ["BT_MODE"] = "ok"
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertTrue(res["ok"], res)
        calls = self.calls()
        sessions = [c for c in calls if c[0] == "session"]
        self.assertEqual(len(sessions), 1)
        self.assertEqual(sessions[0][1], "auto")
        self.assertIn(["stdin", "pair " + ADDR], calls)
        self.assertLess(
            calls.index(["stdin", "default-agent"]),
            calls.index(["stdin", "pair " + ADDR]),
        )
        trust = [c for c in calls if c[0] == "trust"]
        connect = [c for c in calls if c[0] == "connect"]
        self.assertEqual(trust, [["trust", True]])
        self.assertEqual(connect, [["connect", True]])
        self.assertLess(calls.index(trust[0]), calls.index(connect[0]))
        # stdin stayed open until the session was told to quit.
        self.assertIn(["stdin", "quit"], calls)

    def test_connect_failure_after_pairing_is_reported(self):
        os.environ["BT_MODE"] = "connect-fails"
        res = bt.pair_device(ADDR, ctl=self.mock)
        self.assertFalse(res["ok"])
        self.assertIn("could not connect", res["error"])
        self.assertEqual([c for c in self.calls() if c[0] == "trust"], [["trust", True]])

    def test_pin_retry_pairs_with_keyboard_agent(self):
        os.environ["BT_MODE"] = "pin"
        first = bt.pair_device(ADDR, ctl=self.mock)
        self.assertFalse(first["ok"])
        self.assertTrue(first["needs_pin"], first)
        self.assertNotIn("trust", [c[0] for c in self.calls()])
        second = bt.pair_device(ADDR, pin="0000", ctl=self.mock)
        self.assertTrue(second["ok"], second)
        sessions = [c for c in self.calls() if c[0] == "session"]
        self.assertEqual([s[1] for s in sessions], ["auto", "KeyboardDisplay"])
        self.assertIn(["stdin", "0000"], self.calls())
        self.assertEqual([c for c in self.calls() if c[0] == "trust"], [["trust", True]])

    def test_invalid_address_does_nothing(self):
        os.environ["BT_MODE"] = "ok"
        res = bt.pair_device("nope\ntrust", ctl=self.mock)
        self.assertFalse(res["ok"])
        self.assertEqual(self.calls(), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
