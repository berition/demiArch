#!/usr/bin/env python3
"""Settings MCP server, read-only tools (#700)."""
import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import tempfile

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HYPR = os.path.join(ROOT, "core", "desktops", "shared", "hypr")
CLI = os.path.join(ROOT, "core", "bin", "demiarch")

passed = 0
failed = 0


def check(name, ok, detail=""):
    global passed, failed
    if ok:
        passed += 1
        print(f"ok  {name}")
    else:
        failed += 1
        print(f"FAIL  {name}  {detail}")


def load(name, filename):
    loader = importlib.machinery.SourceFileLoader(name, os.path.join(HYPR, filename))
    spec = importlib.util.spec_from_loader(name, loader)
    mod = importlib.util.module_from_spec(spec)
    loader.exec_module(mod)
    return mod


class Client:
    def __init__(self, env, *args):
        self.proc = subprocess.Popen(
            ["bash", CLI, "mcp", *args],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, env=env)
        self.next_id = 1

    def send(self, obj):
        self.proc.stdin.write(json.dumps(obj) + "\n")
        self.proc.stdin.flush()

    def recv(self):
        line = self.proc.stdout.readline()
        if not line:
            err = self.proc.stderr.read()
            raise RuntimeError(f"server closed stdout: {err}")
        return json.loads(line)

    def initialize(self):
        self.send({
            "jsonrpc": "2.0", "id": self.next_id, "method": "initialize",
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "demiarch-test", "version": "0"},
            },
        })
        self.next_id += 1
        msg = self.recv()
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        return msg

    def tools(self):
        self.send({"jsonrpc": "2.0", "id": self.next_id, "method": "tools/list"})
        self.next_id += 1
        return self.recv()

    def call(self, name, arguments):
        self.send({
            "jsonrpc": "2.0", "id": self.next_id, "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        })
        self.next_id += 1
        msg = self.recv()
        text = msg["result"]["content"][0]["text"]
        return json.loads(text)

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait(timeout=5)


def main():
    try:
        import mcp
    except ImportError:
        print("skip python-mcp not found; settings MCP stdio checks skipped")
        return 0
    mcp_root = os.path.dirname(os.path.dirname(os.path.abspath(mcp.__file__)))

    home = tempfile.mkdtemp(prefix="demiarch-mcp-")
    env = os.environ.copy()
    env["HOME"] = home
    env["XDG_CONFIG_HOME"] = os.path.join(home, ".config")
    env["XDG_STATE_HOME"] = os.path.join(home, ".local", "state")
    env["XDG_CACHE_HOME"] = os.path.join(home, ".cache")
    env["PYTHONPATH"] = mcp_root + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    os.makedirs(env["XDG_CONFIG_HOME"], exist_ok=True)
    os.makedirs(env["XDG_STATE_HOME"], exist_ok=True)

    sw = load("sw_mcp", "settings-window.py")
    search = load("search_mcp", "settings_search.py")
    index = search.build_index(sw)

    client = Client(env)
    try:
        init = client.initialize()
        check("initialize names the settings server",
              init.get("result", {}).get("serverInfo", {}).get("name") == "demiarch-settings",
              init)
        listed = client.tools()
        names = [tool["name"] for tool in listed["result"]["tools"]]
        check("stdio lists the read tools",
              {"list_categories", "list_settings", "search_settings", "get_setting"} <= set(names),
              names)

        check("default server lists only read tools",
              names == ["list_categories", "list_settings", "search_settings", "get_setting",
               "get_system_info", "get_displays", "get_wallpaper_theme", "get_sound",
               "get_network", "draft_bug_report",
               "run_diagnostics", "read_logs"],
              names)
        for tool, arguments in (
                ("set_setting", {"key": "bar/bar_height", "value": 46}),
                ("set_setting", {"key": "bar/bar_height", "value": 46, "preview": True}),
                ("undo", {})):
            client.send({"jsonrpc": "2.0", "id": client.next_id, "method": "tools/call",
                         "params": {"name": tool, "arguments": arguments}})
            client.next_id += 1
            reply = client.recv()
            check(f"default server refuses {tool} {arguments}",
                  "error" in reply or reply.get("result", {}).get("isError") is True, reply)
        check("refused write leaves the setting unchanged",
              client.call("get_setting", {"key": "bar/bar_height"}).get("value") == 44)
        check("read-only server does not write the audit log",
              not os.path.exists(os.path.join(env["XDG_STATE_HOME"], "demiarch", "settings-mcp.log")))

        cats = client.call("list_categories", {})
        pages = [page for cat in cats["categories"] for page in cat["pages"]]
        check("list_categories returns the Settings pages", "bar" in pages and "windows" in pages, cats)

        listed_settings = client.call("list_settings", {"page": "bar", "limit": 3})
        check("list_settings pages and returns a next marker",
              len(listed_settings["settings"]) == 3 and listed_settings.get("next") == "3",
              listed_settings)
        check("short results have key, value and type only",
              all(set(item) == {"key", "value", "type"} for item in listed_settings["settings"]),
              listed_settings)
        nxt = client.call("list_settings", {"page": "bar", "limit": 3, "cursor": listed_settings["next"]})
        check("cursor continues the page",
              nxt["settings"] and nxt["settings"][0]["key"] != listed_settings["settings"][0]["key"],
              nxt)

        detail = client.call("get_setting", {"key": "bar/bar_height", "detail": True})
        check("detail adds the description",
              detail.get("key") == "bar/bar_height" and "description" in detail and detail.get("value") == 44,
              detail)
        short = client.call("get_setting", {"key": "bar/bar_height"})
        check("get_setting is short by default", set(short) == {"key", "value", "type"}, short)

        gaps = client.call("get_setting", {"key": "general:gaps_in"})
        check("get_setting reads a Hyprland key",
              gaps.get("value") is not None and "error" not in gaps, gaps)
        rounding = client.call("get_setting", {"key": "decoration:rounding_power", "detail": True})
        check("get_setting reads a Hyprland index entry",
              rounding.get("key") == "decoration:rounding_power" and rounding.get("kind") == "hyprland"
              and rounding.get("value") is not None, rounding)

        unknown = client.call("get_setting", {"key": "no/such-setting"})
        check("unknown key is reported", "error" in unknown, unknown)

        query = "rounding"
        expected = [
            entry["id"] for entry in search.search(index, query)
            if entry["kind"] != "page" and not entry["advanced"]
        ]
        found = client.call("search_settings", {"query": query, "limit": 100})
        got = [item["key"] for item in found["settings"]]
        check("search_settings matches the part 6 ranking", got == expected[:len(got)], (got, expected))
    finally:
        client.close()

    help_text = subprocess.run(
        ["bash", CLI, "--help"], capture_output=True, text=True, env=env, check=False).stdout
    check("demiarch --help lists mcp", "demiarch mcp" in help_text, help_text)
    check("demiarch --help mentions the write opt-in", "--allow-writes" in help_text, help_text)
    mcp_help = subprocess.run(
        ["bash", CLI, "mcp", "--help"], capture_output=True, text=True, env=env, check=False)
    check("demiarch mcp --help explains read-only and write modes",
          mcp_help.returncode == 0 and "read-only" in mcp_help.stdout
          and "--allow-writes" in mcp_help.stdout, mcp_help.stdout + mcp_help.stderr)
    for args in (["--unknown"], ["--allow-writes", "extra"]):
        bad = subprocess.run(
            ["bash", CLI, "mcp", *args], capture_output=True, text=True, env=env,
            stdin=subprocess.DEVNULL, check=False, timeout=10)
        check(f"demiarch mcp rejects {args}", bad.returncode == 2, bad.stderr)

    print(f"Passed: {passed}, Failed: {failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
