#!/usr/bin/env python3
"""demiArch settings MCP server (#700). Started by "demiarch mcp".

Speaks MCP over stdio only. x It does not open a network port.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
sys.path.insert(0, HERE)

import settings_adapters as adapters  # noqa: E402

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


def build_server():
    from typing import Any
    from mcp.server import MCPServer
    from pydantic import StrictBool

    tools = SettingsTools()
    server = MCPServer(
        name="demiarch-settings",
        instructions="Read and change demiArch settings. Results are short unless detail is true.",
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

    @server.tool(
        name="set_setting",
        description="Change one setting. Applies by default; preview=true validates without writing. "
                    "The result includes the set_setting call that restores the old value.",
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

    return server


def main():
    try:
        server = build_server()
    except ImportError:
        print("demiarch mcp: the python-mcp package is not installed", file=sys.stderr)
        return 1
    server.run(transport="stdio")
    return 0


if __name__ == "__main__":
    sys.exit(main())
