#!/usr/bin/env python3
"""demiArch settings MCP server (#700). Started by "demiarch mcp".

Speaks MCP over stdio only. x It does not open a network port.
"""
import argparse
import json
import os
import sys
import threading

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)

import settings_adapters as adapters  # noqa: E402
import mcp_system  # noqa: E402

DEFAULT_LIMIT = 20
MAX_LIMIT = 100


def text_result(payload):
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


class SettingsTools:
    def __init__(self):
        self.adapters = adapters.Writer()
        self.registry = self.adapters.registry

    def settings(self, include_advanced=False):
        out = []
        for entry in self.registry.index:
            if entry["kind"] == "page":
                continue
            if entry["advanced"] and not include_advanced:
                continue
            out.append(entry)
        return out

    def short(self, entry, snap, detail=False):
        value = self.adapters.live_value(entry, snap)
        item = {
            "key": entry["id"],
            "value": value,
            "type": self.adapters.entry_type(entry, value),
        }
        if detail:
            item.update({
                "label": entry["label"],
                "description": entry["description"],
                "page": entry["page"],
                "category": self.registry.category_of(entry["page"]),
                "advanced": bool(entry["advanced"]),
                "kind": entry["kind"],
            })
            if entry["kind"] == "hyprland":
                info = snap.get("hypr", {}).get(entry["key"])
                if info is not None:
                    item["default"] = info["default"]
                    item["modified"] = info["modified"]
        return item

    def page_bounds(self, limit, offset, cursor):
        if cursor not in (None, ""):
            try:
                offset = int(cursor)
            except (TypeError, ValueError):
                raise ValueError("cursor must be an offset returned by a previous call")
        try:
            limit = int(limit)
            offset = int(offset or 0)
        except (TypeError, ValueError):
            raise ValueError("limit and offset must be integers")
        if limit < 1:
            limit = 1
        limit = min(limit, MAX_LIMIT)
        if offset < 0:
            offset = 0
        return limit, offset

    def page(self, entries, limit, offset, detail):
        chunk = entries[offset:offset + limit]
        snap = self.adapters.snapshot(chunk)
        result = {
            "settings": [self.short(entry, snap, detail) for entry in chunk],
            "total": len(entries),
        }
        nxt = offset + len(chunk)
        result["next"] = str(nxt) if nxt < len(entries) else None
        return result

    def list_categories(self, detail=False):
        cats = self.registry.categories()
        if not detail:
            return {"categories": [
                {"category": c["category"], "pages": [p["page"] for p in c["pages"]]}
                for c in cats
            ]}
        return {"categories": cats}

    def list_settings(self, category=None, page=None, include_advanced=False,
                      limit=DEFAULT_LIMIT, offset=0, cursor=None, detail=False):
        limit, offset = self.page_bounds(limit, offset, cursor)
        entries = []
        for entry in self.settings(include_advanced):
            if page and entry["page"] != page:
                continue
            if category and self.registry.category_of(entry["page"]).casefold() != category.casefold():
                continue
            entries.append(entry)
        return self.page(entries, limit, offset, detail)

    def search_settings(self, query, limit=DEFAULT_LIMIT, offset=0, cursor=None,
                        include_advanced=False, detail=False):
        if not query or not str(query).strip():
            raise ValueError("query is required")
        limit, offset = self.page_bounds(limit, offset, cursor)
        found = self.registry.search.search(self.registry.index, query)
        entries = [
            entry for entry in found
            if entry["kind"] != "page" and (include_advanced or not entry["advanced"])
        ]
        return self.page(entries, limit, offset, detail)

    def get_setting(self, key, detail=False):
        entry = self.registry.resolve(key)
        if entry is None or entry["kind"] == "page":
            return {"error": f"unknown setting: {key}"}
        snap = self.adapters.snapshot([entry])
        return self.short(entry, snap, detail)


_bugreport = None
_bugreport_lock = threading.Lock()


def load_bugreport():
    import importlib.util

    global _bugreport
    with _bugreport_lock:
        if _bugreport is None:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec = importlib.util.spec_from_file_location(
                    "demiarch_mcp_bugreport", os.path.join(HERE, "assistant_bugreport.py"))
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                _bugreport = module
            finally:
                sys.dont_write_bytecode = previous
        return _bugreport


def load_diagnostics():
    import importlib.util

    bugreport = load_bugreport()
    with _bugreport_lock:
        module = getattr(bugreport, "_diagnostics", None)
        if module is None:
            previous = sys.dont_write_bytecode
            sys.dont_write_bytecode = True
            try:
                spec = importlib.util.spec_from_file_location(
                    "demiarch_mcp_diagnostics", os.path.join(HERE, "mcp_diagnostics.py"))
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                bugreport._diagnostics = module
            finally:
                sys.dont_write_bytecode = previous
        return bugreport, module


def build_server(allow_writes=False):
    from typing import Any
    from mcp.server import MCPServer
    from pydantic import StrictBool, StrictInt, StrictStr

    tools = SettingsTools()
    server = MCPServer(
        name="demiarch-settings",
        instructions=(
            "Read and change demiArch settings. Changes are logged and can be reverted with undo. "
            if allow_writes is True else
            "Read demiArch settings. This server is read-only. "
        ) + "Results are short unless detail is true.",
    )

    @server.tool(name="list_categories", description="List Settings categories and pages.")
    def list_categories(detail: bool = False) -> str:
        return text_result(tools.list_categories(detail))

    @server.tool(
        name="list_settings",
        description="List settings. Pages by default; pass next back as cursor.",
    )
    def list_settings(
        category: str | None = None,
        page: str | None = None,
        include_advanced: bool = False,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        cursor: str | None = None,
        detail: bool = False,
    ) -> str:
        try:
            return text_result(tools.list_settings(
                category, page, include_advanced, limit, offset, cursor, detail))
        except ValueError as err:
            return text_result({"error": str(err)})

    @server.tool(name="search_settings", description="Search settings with the Settings search index.")
    def search_settings(
        query: str,
        limit: int = DEFAULT_LIMIT,
        offset: int = 0,
        cursor: str | None = None,
        include_advanced: bool = False,
        detail: bool = False,
    ) -> str:
        try:
            return text_result(tools.search_settings(
                query, limit, offset, cursor, include_advanced, detail))
        except ValueError as err:
            return text_result({"error": str(err)})

    @server.tool(name="get_setting", description="Read one setting by Hyprland key or page/setting id.")
    def get_setting(key: str, detail: bool = False) -> str:
        return text_result(tools.get_setting(key, detail))

    from mcp.types import ToolAnnotations

    annotations = ToolAnnotations(
        read_only_hint=True, destructive_hint=False, idempotent_hint=True, open_world_hint=False)

    def system_read(name):
        return text_result(mcp_system.SystemReader().call(name))

    @server.tool(
        name="get_system_info", annotations=annotations,
        description="Read demiArch, kernel and Hyprland versions, graphics, displays, locale and "
                    "installed components. Personal identifiers are removed.")
    def get_system_info() -> str:
        return system_read("get_system_info")

    @server.tool(
        name="get_displays", annotations=annotations,
        description="Read the display layout: resolution, refresh rate, scale, position and rotation.")
    def get_displays() -> str:
        return system_read("get_displays")

    @server.tool(
        name="get_wallpaper_theme", annotations=annotations,
        description="Read the wallpaper rotation mode, color scheme and generated theme colors.")
    def get_wallpaper_theme() -> str:
        return system_read("get_wallpaper_theme")

    @server.tool(
        name="get_sound", annotations=annotations,
        description="Read the number of sound inputs and outputs and the default volume and mute state.")
    def get_sound() -> str:
        return system_read("get_sound")

    @server.tool(
        name="get_network", annotations=annotations,
        description="Read network connection status. Network names and addresses are not returned.")
    def get_network() -> str:
        return system_read("get_network")
    # Available in both modes: this writes only a local draft, never a system setting.
    @server.tool(
        name="draft_bug_report",
        description="Save a redacted bug report draft after approval by the user at this "
                    "computer. steps is an ordered list; each step is numbered in the draft. "
                    "Nothing is submitted: the user reviews and submits the draft.",
    )
    def draft_bug_report(
        description: StrictStr,
        steps: list[StrictStr],
        expected: StrictStr,
        detail: StrictBool = False,
    ) -> str:
        if adapters.has_control_characters([description, steps, expected]):
            return text_result({
                "error": "input must not contain control characters (below U+0020 or U+007F)"})
        try:
            bugreport = load_bugreport()
            core = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
            return text_result(bugreport.create_draft(
                core, description, steps, expected, detail=detail))
        except Exception as err:
            # Avoid exposing filesystem paths or personal data in unexpected errors.
            if isinstance(err, UnicodeError):
                return text_result({"error": "Could not create the bug report draft."})
            if isinstance(err, ValueError) or type(err).__name__ == "ReportError":
                return text_result({"error": str(err)[:300]})
            return text_result({"error": "Could not create the bug report draft."})

    def diagnostic_call(method, **kwargs):
        if adapters.has_control_characters(list(kwargs.values())):
            return text_result({
                "error": "input must not contain control characters (below U+0020 or U+007F)"})
        try:
            bugreport, diagnostics = load_diagnostics()
            core = os.path.normpath(os.path.join(HERE, "..", "..", ".."))
            reader = diagnostics.Reader(bugreport, core)
            return text_result(getattr(reader, method)(**kwargs))
        except Exception as err:
            if not isinstance(err, UnicodeError) and (
                    isinstance(err, ValueError) or type(err).__name__ == "ReportError"):
                message = str(err)[:600]
                try:
                    bugreport = load_bugreport()
                    message = bugreport.mcp_redact.Redactor()(bugreport.Redactor()(message))
                except Exception:
                    message = "Could not read diagnostics or logs."
                return text_result({"error": message})
            return text_result({"error": "Could not read diagnostics or logs."})

    @server.tool(
        name="run_diagnostics",
        description="Read redacted diagnostics: all, hyprland-config, failed-services "
                    "(system and user), disk, or video-decode. Default 10 lines per check; "
                    "maximum 50.",
    )
    def run_diagnostics(check: StrictStr = "all", lines: StrictInt = 10) -> str:
        return diagnostic_call("run_diagnostics", check=check, lines=lines)

    @server.tool(
        name="read_logs",
        description="Read redacted logs after local approval. source: demiarch, hyprland, "
                    "bar, bar-state, pipewire, wireplumber, networkmanager, bluetooth, or "
                    "settings-audit. For demiarch, unit may select demiarch-ollama.service, "
                    "demiarch-auto-update.service, demiarch-auto-update.timer, "
                    "demiarch-browser-color.service, or demiarch-browser-color.path. "
                    "Default 20 lines; maximum 200.",
    )
    def read_logs(
        source: StrictStr, lines: StrictInt = 20, unit: StrictStr | None = None
    ) -> str:
        return diagnostic_call("read_logs", source=source, lines=lines, unit=unit)

    if allow_writes is not True:
        return server

    @server.tool(
        name="set_setting",
        description="Change one setting. Applies by default; preview=true validates without writing. "
                    "Changes are logged. Use undo with the returned write_id to restore the old value.",
    )
    def set_setting(
        key: str,
        value: str | bool | int | float | list[float] | dict[str, object],
        preview: StrictBool = False,
        allow_advanced: StrictBool = False,
        detail: StrictBool = False,
        expect: Any = None,
    ) -> str:
        try:
            options = {} if expect is None else {"expect": expect}
            return text_result(tools.adapters.set_setting(
                key, value, preview, allow_advanced, detail, **options))
        except (ValueError, OSError) as err:
            return text_result({"error": str(err)})

    @server.tool(
        name="undo",
        description="Restore the old value of a logged change. Without write_id, undo the most recent "
                    "change that has not been undone. Refuses if the setting has changed since.",
    )
    def undo(write_id: str | None = None) -> str:
        try:
            return text_result(tools.adapters.undo(write_id))
        except (ValueError, OSError) as err:
            return text_result({"error": str(err)})

    return server


def main(argv=None):
    parser = argparse.ArgumentParser(
        prog="demiarch mcp",
        description="Serve demiArch settings over stdio. Read-only by default.",
        allow_abbrev=False,
    )
    parser.add_argument(
        "--allow-writes", action="store_true",
        help="also allow logged, reversible changes with set_setting and undo")
    args = parser.parse_args(argv)
    try:
        server = build_server(allow_writes=args.allow_writes)
    except ImportError:
        print("demiarch mcp: the python-mcp package is not installed", file=sys.stderr)
        return 1
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
