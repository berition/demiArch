#!/usr/bin/env python3
# Check every WirePlumber API reference in the Bluetooth first-connect script against the
# WirePlumber 0.5.21 Lua API (modules/module-lua-scripting/api). Methods are checked per
# receiver: other WirePlumber objects have activate(), but State in 0.5.x does not.
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "core/desktops/shared/wireplumber/scripts/demiarch-bt-connect-volume.lua"

METHODS = {
    "state": {"clear", "save", "save_after_timeout", "load"},
    "event": {"get_properties", "get_source", "get_subject", "stop_processing",
              "set_data", "get_data"},
    "hook": {"register", "remove"},
    "device": {"enum_params", "iterate_params", "set_param", "get_property"},
    "json": {"get_data", "get_size", "to_string", "is_null", "is_boolean", "is_int",
             "is_float", "is_string", "is_array", "is_object", "parse", "merge"},
    "log": {"warning", "notice", "info", "debug", "trace"},
}
STRING_RECEIVERS = {
    "name": {"sub", "match", "gsub", "lower", "find", "format"},
    "set_path": {"match"},
}
NAMESPACES = {
    "Log": {"open_topic", "warning", "notice", "info", "debug", "trace"},
    "Json": {"Raw", "Object", "Array", "Null"},
    "Pod": {"Object", "Array"},
    "Settings": {"get", "get_boolean", "get_int", "get_float", "get_string",
                 "get_array", "get_object", "subscribe"},
    "Core": {"timeout_add", "idle_add", "sync"},
    "cutils": {"parseParam"},
    "os": {"clock", "difftime", "time", "date", "getenv"},
    "string": {"format", "sub", "match", "lower"},
    "table": {"insert", "remove", "concat", "sort"},
    "math": set(),
    "M": {"volume_percent", "window_seconds", "linear_volume", "is_bluetooth_card",
          "route_key", "max_volume", "decide"},
}
GLOBALS = {
    "assert", "error", "ipairs", "next", "pairs", "tonumber", "pcall", "select",
    "print", "tostring", "type", "xpcall", "require",
    "State", "SimpleEventHook", "EventInterest", "Constraint",
    "DEMIARCH_BT_FIRST_CONNECT_VOLUME", "DEMIARCH_BT_FIRST_CONNECT_WINDOW",
}
# Fields and table keys read or constructed by the script.
FIELDS = {
    "name", "direction", "device", "index", "props", "properties", "channelVolumes",
    "channel_volumes", "device_name", "route_name", "save", "available", "after",
    "interests", "execute", "route", "key",
}
KEYWORDS = {
    "and", "break", "do", "else", "elseif", "end", "false", "for", "function", "goto",
    "if", "in", "local", "nil", "not", "or", "repeat", "return", "then", "true",
    "until", "while", "_",
}
TOKEN = re.compile(
    r'(?P<space>\s+)|(?P<lcomment>--\[(?P<eq>=*)\[[\s\S]*?\](?P=eq)\])'
    r'|(?P<comment>--[^\n]*)|(?P<lstring>\[(?P<eq2>=*)\[[\s\S]*?\](?P=eq2)\])'
    r'|(?P<string>"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\')'
    r'|(?P<number>\d+(?:\.\d+)?)|(?P<id>[A-Za-z_]\w*)|(?P<op>::|\.\.\.?|==|~=|<=|>=|.)'
)


def tokens(source):
    result = []
    for m in TOKEN.finditer(source):
        kind = m.lastgroup
        if kind in ("space", "lcomment", "comment"):
            continue
        result.append((kind, m.group(), source.count("\n", 0, m.start()) + 1))
    return result


def check(source):
    ts = tokens(source)
    errors = []
    locals_ = set()

    def fail(token, message):
        errors.append(f"line {token[2]}: {message}")

    # Collect declared local variables, parameters and loop variables.
    for i, (_, value, _) in enumerate(ts):
        if value == "local" and i + 1 < len(ts):
            j = i + 1
            if ts[j][1] == "function":
                j += 1
            while j < len(ts) and ts[j][0] == "id":
                locals_.add(ts[j][1])
                if j + 1 < len(ts) and ts[j + 1][1] == ",":
                    j += 2
                else:
                    break
        elif value == "function":
            j = i + 1
            while j < len(ts) and ts[j][1] != "(":
                j += 1
            j += 1
            while j < len(ts) and ts[j][1] != ")":
                if ts[j][0] == "id":
                    locals_.add(ts[j][1])
                j += 1
        elif value == "for":
            j = i + 1
            while j < len(ts) and ts[j][1] not in ("=", "in"):
                if ts[j][0] == "id":
                    locals_.add(ts[j][1])
                j += 1

    def val(i):
        return ts[i][1] if 0 <= i < len(ts) else ""

    for i, token in enumerate(ts):
        kind, value, _ = token
        if value in (":",):
            receiver = val(i - 1)
            method = val(i + 1)
            receiver_kind = ts[i - 1][0] if i else ""
            if receiver_kind != "id" or val(i - 2) in (".", ":", "]"):
                fail(token, f"unchecked method receiver before :{method}")
                continue
            allowed = METHODS.get(receiver, STRING_RECEIVERS.get(receiver, set()))
            if method not in allowed:
                fail(token, f"{receiver}:{method} is not an allowed WirePlumber 0.5 method")
            continue
        if kind != "id":
            continue
        prev, nxt = val(i - 1), val(i + 1)
        if prev in (":", "."):
            continue
        if value in NAMESPACES:
            if nxt == ".":
                member = val(i + 2)
                if member not in NAMESPACES[value]:
                    fail(token, f"{value}.{member} is not an allowed WirePlumber 0.5 API member")
            elif value != "M" and prev != "local":
                fail(token, f"unchecked use of {value}")
            continue
        if nxt == ".":
            member = val(i + 2)
            if member not in FIELDS:
                fail(token, f"{value}.{member} is not an allowed field")
        if value in KEYWORDS or value in GLOBALS or value in locals_:
            continue
        if value in FIELDS:
            # Table constructor key: { name = ... }
            if nxt == "=" and prev in ("{", ",", ""):
                continue
        fail(token, f"unknown identifier {value}")
    return errors


def main():
    source = SCRIPT.read_text()
    errors = check(source)
    # Make sure the checker itself rejects the original crash and other unknown APIs.
    regressions = [
        'local state = State ("default-routes")\nstate:activate (Features.ALL, nil)',
        'local state = State ("default-routes")\nlocal f = state\nf:load ()',
        'StateMetadata ("default-routes")',
        'local j = Json.Missing ("{}")',
        'local hook = SimpleEventHook {}\nhook:unregister ()',
        'Core.missing_function ()',
    ]
    for sample in regressions:
        if not check(sample):
            errors.append("API checker did not reject: " + sample.replace("\n", "; "))
    if errors:
        print("\n".join("    " + e for e in errors))
        return 1
    print("  PASS  WirePlumber 0.5 API surface")
    return 0


if __name__ == "__main__":
    sys.exit(main())
