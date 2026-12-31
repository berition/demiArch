#!/usr/bin/env python3
"""Read-only stdio client for the bundled settings MCP server (#610).

The assistant starts `core/tools/mcp` (the same server as `demiarch mcp`) on the
first settings read, and stops it when the window closes. It does not import
settings_adapters. If python-mcp is missing or the server fails, callers get
Unavailable and the rest of the assistant keeps working.
"""
import json
import os
import subprocess
import threading
from pathlib import Path

READ_TOOLS = ("list_categories", "list_settings", "search_settings", "get_setting")
WRITE_TOOL = "set_setting"
UNAVAILABLE = "Settings tools are unavailable."
MAX_RESULT = 4000


class Unavailable(Exception):
    pass


def ollama_schema(tool):
    """Translate one MCP tool description into an Ollama tool schema."""
    schema = tool.get("inputSchema") or {"type": "object", "properties": {}}
    if not isinstance(schema, dict):
        schema = {"type": "object", "properties": {}}
    schema = json.loads(json.dumps(schema))
    props = schema.get("properties")
    if isinstance(props, dict):
        # Keep results short and non-Advanced. The model cannot ask for detail.
        props.pop("detail", None)
        props.pop("include_advanced", None)
        if isinstance(schema.get("required"), list):
            schema["required"] = [name for name in schema["required"] if name in props]
    schema.setdefault("type", "object")
    schema["additionalProperties"] = False
    return {
        "type": "function",
        "function": {
            "name": tool["name"],
            "description": tool.get("description") or tool["name"],
            "parameters": schema,
        },
    }


class Client:
    def __init__(self, core):
        self.core = Path(core)
        self.proc = None
        self.lock = threading.RLock()
        self.next_id = 1
        self.listed = None
        self.failed = None
        self.closed = False

    def command(self):
        return ["bash", str(self.core / "tools" / "mcp")]

    def _send(self, obj):
        if self.proc is None or self.proc.stdin is None:
            raise Unavailable(UNAVAILABLE)
        try:
            self.proc.stdin.write(json.dumps(obj) + "\n")
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise Unavailable(UNAVAILABLE) from exc

    def _recv(self):
        if self.proc is None or self.proc.stdout is None:
            raise Unavailable(UNAVAILABLE)
        line = self.proc.stdout.readline()
        if not line:
            raise Unavailable(UNAVAILABLE)
        try:
            return json.loads(line)
        except ValueError as exc:
            raise Unavailable(UNAVAILABLE) from exc

    def _request(self, method, params=None):
        ident = self.next_id
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": ident, "method": method}
        if params is not None:
            message["params"] = params
        self._send(message)
        while True:
            reply = self._recv()
            if reply.get("id") == ident:
                if "error" in reply:
                    raise Unavailable(UNAVAILABLE)
                return reply.get("result") or {}

    def start(self):
        with self.lock:
            if self.closed:
                raise Unavailable(UNAVAILABLE)
            if self.proc is not None and self.proc.poll() is None and self.listed is not None:
                return
            if self.failed:
                raise Unavailable(self.failed)
            self._stop_process()
            env = os.environ.copy()
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            try:
                self.proc = subprocess.Popen(
                    self.command(),
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    text=True,
                    env=env,
                    start_new_session=True,
                )
            except OSError as exc:
                self.failed = UNAVAILABLE
                raise Unavailable(UNAVAILABLE) from exc
            try:
                self._request("initialize", {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "demiarch-assistant", "version": "0"},
                })
                self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
                listed = self._request("tools/list", {})
                tools = listed.get("tools")
                if not isinstance(tools, list):
                    raise Unavailable(UNAVAILABLE)
                self.listed = [tool for tool in tools if isinstance(tool, dict) and tool.get("name")]
            except Exception as exc:
                self._stop_process()
                self.failed = UNAVAILABLE
                if isinstance(exc, Unavailable):
                    raise
                raise Unavailable(UNAVAILABLE) from exc

    def schemas(self):
        """Ollama schemas for the read-only settings tools, or an empty list."""
        try:
            self.start()
        except Unavailable:
            return []
        out = []
        for tool in self.listed or []:
            if tool.get("name") in READ_TOOLS:
                out.append(ollama_schema(tool))
        return out

    def available(self):
        try:
            self.start()
            return True
        except Unavailable:
            return False

    def call_raw(self, name, arguments):
        with self.lock:
            self.start()
            try:
                result = self._request("tools/call", {"name": name, "arguments": arguments})
            except Unavailable:
                self.failed = UNAVAILABLE
                self._stop_process()
                raise
        content = result.get("content") if isinstance(result, dict) else None
        text = ""
        if isinstance(content, list) and content and isinstance(content[0], dict):
            text = str(content[0].get("text") or "")
        if len(text) > MAX_RESULT:
            text = text[:MAX_RESULT] + "…"
        return text

    def preview_setting(self, key, value):
        return self._json(self.call_raw(WRITE_TOOL, {
            "key": key, "value": value, "preview": True, "allow_advanced": False, "detail": True,
        }))

    def apply_setting(self, key, value):
        return self._json(self.call_raw(WRITE_TOOL, {
            "key": key, "value": value, "preview": False, "allow_advanced": False,
        }))

    def read_setting(self, key):
        return self._json(self.call_raw("get_setting", {"key": key}))

    @staticmethod
    def _json(text):
        try:
            data = json.loads(text)
        except ValueError as exc:
            raise Unavailable(UNAVAILABLE) from exc
        if not isinstance(data, dict):
            raise Unavailable(UNAVAILABLE)
        return data

    def call(self, name, arguments):
        if name not in READ_TOOLS:
            raise Unavailable("That settings tool is not available.")
        if arguments is None:
            arguments = {}
        if not isinstance(arguments, dict):
            raise Unavailable("Tool arguments must be an object.")
        args = dict(arguments)
        args.pop("detail", None)
        if name in ("list_settings", "search_settings"):
            args["include_advanced"] = False
        else:
            args.pop("include_advanced", None)
        if name in ("list_settings", "search_settings"):
            limit = args.get("limit", 8)
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                limit = 8
            args["limit"] = min(limit, 8)
        with self.lock:
            self.start()
            try:
                result = self._request("tools/call", {"name": name, "arguments": args})
            except Unavailable:
                self.failed = UNAVAILABLE
                self._stop_process()
                raise
        content = result.get("content") if isinstance(result, dict) else None
        text = ""
        if isinstance(content, list) and content and isinstance(content[0], dict):
            text = str(content[0].get("text") or "")
        if len(text) > MAX_RESULT:
            text = text[:MAX_RESULT] + "…"
        return text

    def _stop_process(self):
        proc = self.proc
        self.proc = None
        self.listed = None
        if proc is None:
            return
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass
        if proc.poll() is None:
            try:
                proc.terminate()
                proc.wait(timeout=3)
            except Exception:
                try:
                    proc.kill()
                    proc.wait(timeout=2)
                except Exception:
                    pass

    def close(self):
        with self.lock:
            self.closed = True
            self._stop_process()
