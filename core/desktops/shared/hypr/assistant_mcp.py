#!/usr/bin/env python3
"""Read-only stdio client for the bundled settings MCP server (#610).

The assistant starts `core/tools/mcp` (the same server as `demiarch mcp`) on the
first settings read, and stops it when the window closes. It does not import
settings_adapters. If python-mcp is missing or the server fails, callers get
Unavailable and the rest of the assistant keeps working.
"""
import json
import os
import select
import signal
import subprocess
import threading
import time
from pathlib import Path

READ_TOOLS = ("list_categories", "list_settings", "search_settings", "get_setting")
WRITE_TOOL = "set_setting"
UNAVAILABLE = "Settings tools are unavailable."
MISSING_PACKAGE = (
    "I can't change settings yet because a helper isn't installed. "
    "Open Apps → Local AI assistant and press Install."
)
SERVER_CRASH = "I can't change settings right now because the settings helper stopped."
MISSING_TEXT = "python-mcp package is not installed"


def helper_missing():
    """True when the python-mcp package the settings server imports is absent."""
    import importlib
    import importlib.util
    importlib.invalidate_caches()
    try:
        return importlib.util.find_spec("mcp") is None
    except (ImportError, ValueError):
        return True


MAX_RESULT = 4000
INIT_TIMEOUT = 5.0
CALL_TIMEOUT = 15.0
WRITE_TIMEOUT = 90.0
TIMEOUT = "The settings service did not respond in time."


def restricted_setting(text):
    try:
        data = json.loads(text)
    except ValueError:
        return json.dumps({"error": "The setting could not be read."})
    if not isinstance(data, dict):
        return json.dumps({"error": "The setting could not be read."})
    if "error" in data:
        return json.dumps({"error": data["error"]}, ensure_ascii=False)
    if data.get("advanced") is not False:
        return json.dumps({"error": "Advanced settings are not available to the assistant."})
    short = {k: data[k] for k in ("key", "value", "type") if k in data}
    return json.dumps(short, ensure_ascii=False)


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


class ClientLock:
    # Release streams left behind if the window closed during a worker's request.
    def __init__(self, client):
        self.client = client
        self.inner = threading.RLock()
        self.state = threading.Lock()
        self.depth = 0

    def acquire(self, blocking=True):
        acquired = self.inner.acquire(blocking)
        if acquired:
            self.depth += 1
        return acquired

    def release(self):
        if self.depth > 1:
            self.depth -= 1
            self.inner.release()
            return
        try:
            if self.client.closed and self.client.proc is not None:
                self.client._stop_process()
        finally:
            with self.state:
                # close() either sees this lock released, or this worker sees closed.
                pending = self.client.closed and self.client.proc is not None
                if not pending:
                    self.depth -= 1
                    self.inner.release()
        if pending:
            self.release()

    def __enter__(self):
        self.acquire()
        return self

    def __exit__(self, *args):
        self.release()


class Client:
    def __init__(self, core):
        self.core = Path(core)
        self.proc = None
        self.lock = ClientLock(self)
        self.next_id = 1
        self.listed = None
        self.failed = None
        self.reason = None
        self.used_unavailable = False
        self.closed = False
        self._deadline = None
        self._buffer = b""
        self._buffer_proc = None

    def command(self):
        return ["bash", str(self.core / "tools" / "mcp"), "--allow-writes"]

    def _wait_for(self, proc, writing=False):
        stream = proc.stdin if writing else proc.stdout
        while True:
            if self.closed:
                raise Unavailable(UNAVAILABLE)
            deadline = self._deadline
            remaining = deadline - time.monotonic() if deadline is not None else CALL_TIMEOUT
            if remaining <= 0:
                raise Unavailable(TIMEOUT)
            read = [] if writing else [stream.fileno()]
            write = [stream.fileno()] if writing else []
            ready_r, ready_w, _ = select.select(read, write, [], remaining)
            if ready_r or ready_w:
                return

    def _send(self, obj):
        proc = self.proc
        if proc is None or proc.stdin is None or self.closed:
            raise Unavailable(UNAVAILABLE)
        try:
            data = (json.dumps(obj) + "\n").encode("utf-8")
            fd = proc.stdin.fileno()
            os.set_blocking(fd, False)
            previous = self._deadline
            if previous is None:
                self._deadline = time.monotonic() + CALL_TIMEOUT
            try:
                while data:
                    self._wait_for(proc, writing=True)
                    try:
                        written = os.write(fd, data)
                    except BlockingIOError:
                        continue
                    data = data[written:]
            finally:
                self._deadline = previous
        except (BrokenPipeError, OSError, ValueError) as exc:
            raise Unavailable(UNAVAILABLE) from exc

    def _recv(self):
        proc = self.proc
        if proc is None or proc.stdout is None:
            raise Unavailable(UNAVAILABLE)
        if self._buffer_proc is not proc:
            self._buffer_proc = proc
            self._buffer = b""
        try:
            while b"\n" not in self._buffer:
                self._wait_for(proc)
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    raise Unavailable(UNAVAILABLE)
                self._buffer += chunk
                if len(self._buffer) > 4 * 1024 * 1024:
                    raise Unavailable(UNAVAILABLE)
        except (OSError, ValueError) as exc:
            raise Unavailable(UNAVAILABLE) from exc
        line, self._buffer = self._buffer.split(b"\n", 1)
        try:
            reply = json.loads(line.decode("utf-8", errors="replace"))
        except ValueError as exc:
            raise Unavailable(UNAVAILABLE) from exc
        if not isinstance(reply, dict):
            raise Unavailable(UNAVAILABLE)
        return reply

    def _request(self, method, params=None):
        ident = self.next_id
        self.next_id += 1
        message = {"jsonrpc": "2.0", "id": ident, "method": method}
        if params is not None:
            message["params"] = params
        timeout = INIT_TIMEOUT if method in ("initialize", "tools/list") else CALL_TIMEOUT
        if method == "tools/call" and (params or {}).get("name") == "set_setting":
            # Settings backends may spend up to 60 seconds applying a change.
            timeout = max(timeout, WRITE_TIMEOUT)
        self._deadline = time.monotonic() + timeout
        try:
            self._send(message)
            while True:
                reply = self._recv()
                if reply.get("id") == ident:
                    if "error" in reply:
                        raise Unavailable(UNAVAILABLE)
                    return reply.get("result") or {}
        finally:
            self._deadline = None

    def start(self):
        with self.lock:
            if self.closed:
                raise Unavailable(UNAVAILABLE)
            if self.proc is not None and self.proc.poll() is None and self.listed is not None:
                return
            if self.failed:
                if self.reason == "missing" and not helper_missing():
                    self.failed = None
                    self.reason = None
                else:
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
                self.reason = "missing" if helper_missing() else "crash"
                raise Unavailable(UNAVAILABLE) from exc
            try:
                if self.closed:
                    raise Unavailable(UNAVAILABLE)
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
                timed_out = isinstance(exc, Unavailable) and str(exc) == TIMEOUT
                self.failed = TIMEOUT if timed_out else UNAVAILABLE
                self.reason = "timeout" if timed_out else self._classify_failure(self.proc)
                self._stop_process()
                if timed_out:
                    raise Unavailable(TIMEOUT) from exc
                if isinstance(exc, Unavailable):
                    raise
                raise Unavailable(UNAVAILABLE) from exc

    def _classify_failure(self, proc):
        text = ""
        try:
            if proc is not None and proc.stderr is not None and not self.closed:
                try:
                    proc.wait(timeout=0.2)
                except subprocess.TimeoutExpired:
                    pass
                # Non-blocking: a child process may still hold the pipe open.
                fd = proc.stderr.fileno()
                os.set_blocking(fd, False)
                try:
                    data = os.read(fd, 65536)
                except BlockingIOError:
                    data = b""
                finally:
                    os.set_blocking(fd, True)
                text = data.decode("utf-8", errors="replace")
        except (OSError, ValueError):
            text = ""
        if MISSING_TEXT in text or helper_missing():
            return "missing"
        return "crash"

    def unavailable_message(self):
        if self.reason == "missing" or (self.reason is None and helper_missing()):
            return MISSING_PACKAGE
        return SERVER_CRASH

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
            except Unavailable as exc:
                if str(exc) != TIMEOUT:
                    self.failed = UNAVAILABLE
                    self.reason = "crash"
                else:
                    self.reason = "timeout"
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

    def apply_setting(self, key, value, expect=None):
        args = {"key": key, "value": value, "preview": False, "allow_advanced": False}
        if expect is not None:
            args["expect"] = expect
        return self._json(self.call_raw(WRITE_TOOL, args))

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
        if name == "get_setting":
            args["detail"] = True
        if name in ("list_settings", "search_settings"):
            limit = args.get("limit", 8)
            if not isinstance(limit, int) or isinstance(limit, bool) or limit < 1:
                limit = 8
            args["limit"] = min(limit, 8)
        with self.lock:
            self.start()
            try:
                result = self._request("tools/call", {"name": name, "arguments": args})
            except Unavailable as exc:
                # A timed-out server is stopped. A later, separate request may start a new one.
                if str(exc) != TIMEOUT:
                    self.failed = UNAVAILABLE
                    self.reason = "crash"
                else:
                    self.reason = "timeout"
                self._stop_process()
                raise
        content = result.get("content") if isinstance(result, dict) else None
        text = ""
        if isinstance(content, list) and content and isinstance(content[0], dict):
            text = str(content[0].get("text") or "")
        if name == "get_setting":
            text = restricted_setting(text)
        if len(text) > MAX_RESULT:
            text = text[:MAX_RESULT] + "…"
        return text

    @staticmethod
    def _terminate(proc):
        """Terminate the server's process group and reap the server."""
        def send(sig):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                pass
            except PermissionError:
                try:
                    proc.send_signal(sig)
                except ProcessLookupError:
                    pass

        if proc.poll() is None:
            send(signal.SIGTERM)
            try:
                proc.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                send(signal.SIGKILL)
        try:
            proc.wait(timeout=1)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait()

    def _stop_process(self):
        proc = self.proc
        self.proc = None
        self.listed = None
        if proc is None:
            return
        self._terminate(proc)
        for stream in (proc.stdin, proc.stdout, proc.stderr):
            try:
                if stream is not None:
                    stream.close()
            except OSError:
                pass

    def close(self):
        # The GTK thread must not wait for a worker blocked on the settings server.
        with self.lock.state:
            self.closed = True
            proc = self.proc
        if proc is not None:
            self._terminate(proc)
        # If a worker owns the lock, it sees the closed pipe and releases the process itself.
        if self.lock.acquire(blocking=False):
            try:
                if self.proc is proc:
                    self._stop_process()
            finally:
                self.lock.release()
