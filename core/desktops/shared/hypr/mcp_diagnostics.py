"""Read-only, bounded and redacted diagnostics and logs for the MCP server."""
import json
import os
import threading
from pathlib import Path

import mcp_redact

DEFAULT_LOG_LINES = 20
MAX_LOG_LINES = 200
DEFAULT_DIAGNOSTIC_LINES = 10
MAX_DIAGNOSTIC_LINES = 50
MAX_LINE_CHARS = 300
MAX_RESULT_CHARS = 8000

UNITS = {
    "demiarch-ollama.service": "--user-unit=demiarch-ollama.service",
    "demiarch-auto-update.service": "--unit=demiarch-auto-update.service",
    "demiarch-auto-update.timer": "--unit=demiarch-auto-update.timer",
    "demiarch-browser-color.service": "--unit=demiarch-browser-color.service",
    "demiarch-browser-color.path": "--unit=demiarch-browser-color.path",
}

JOURNAL_SOURCES = {
    "hyprland": ("_COMM=Hyprland",),
    "pipewire": ("--user-unit=pipewire.service", "--user-unit=pipewire-pulse.service"),
    "wireplumber": ("--user-unit=wireplumber.service",),
    "networkmanager": ("--unit=NetworkManager.service",),
    "bluetooth": ("--unit=bluetooth.service",),
}
LOG_SOURCES = ("demiarch", "hyprland", "bar", "bar-state", "pipewire", "wireplumber",
               "networkmanager", "bluetooth", "settings-audit")
DIAGNOSTICS = {
    "hyprland-config": ("hyprland-configerrors",),
    "failed-services": ("failed-system", "failed-user"),
    "disk": ("disk",),
    "video-decode": ("video-decode",),
}


class Reader:
    def __init__(self, br, core, runner=None, redactor=None, approve=None, system_root="/"):
        self.br = br
        self.core = Path(core)
        self.runner = runner if runner is not None else br.Runner(threading.Event())
        self.redactor = redactor
        self.approve = approve
        self.system_root = system_root
        self.personal = None

    def prepare(self, notes, discover_names=False):
        if self.redactor is None:
            self.redactor = self.br.Redactor(self.system_root)
        if discover_names:
            self.br.Session(self.core, self.redactor, self.runner).discover_names(
                self.redactor, notes)

    def fail_reason(self, code, err):
        if code == 127:
            return "Required command is unavailable."
        if code == 124:
            return "Command timed out."
        lines = err.strip().splitlines()
        return lines[-1] if lines else f"Command failed with exit code {code}."

    def command_text(self, argv):
        code, out, err = self.runner.run(list(argv))
        notes = []
        if code != 0:
            return None, [self.fail_reason(code, err)]
        if err.strip() and self.br.JOURNAL_NOTICE.search(err):
            notes.append("Log may be incomplete: " + " ".join(err.split()))
        return out, notes

    def file_text(self, path, lines):
        try:
            return self.br.tail_file(path, lines=lines, nofollow=True), None
        except FileNotFoundError:
            return None, "Log file was not found."
        except OSError:
            return None, "Log file could not be read."

    def clean(self, text):
        return self.redactor(text or "")

    def bounded(self, text, count, head=False):
        clean = self.clean(text)
        # Remove control characters inherited from log content.
        clean = "".join(ch for ch in clean if ch in "\n\t" or (
            ord(ch) >= 32 and not 127 <= ord(ch) <= 159))
        lines = clean.splitlines()
        truncated = len(lines) > count
        lines = lines[:count] if head else lines[-count:]
        result = {
            "available": True,
            "lines": [line if len(line) <= MAX_LINE_CHARS else line[:MAX_LINE_CHARS - 1] + "…"
                      for line in lines],
        }
        if truncated or any(len(line) > MAX_LINE_CHARS for line in lines):
            result["truncated"] = True
        return result

    def bar_logs(self, source, count):
        home = Path.home()
        state = Path(os.environ.get("XDG_STATE_HOME") or home / ".local" / "state")
        persistent = state / "demiarch" / "bar.log"
        if source == "bar-state":
            return self.file_text(persistent, count)
        runtime = os.environ.get("XDG_RUNTIME_DIR", "")
        base = Path(runtime) if runtime else Path(f"/tmp/demiarch-runtime-{os.getuid()}")
        text, error = self.file_text(base / "demiarch-bar" / "bar.log", count)
        if text is not None:
            return text, None
        fallback, fallback_error = self.file_text(persistent, count)
        if fallback is not None:
            return fallback, None
        if error != "Log file was not found.":
            return None, error
        return None, fallback_error

    def read_logs(self, source, lines=DEFAULT_LOG_LINES, unit=None):
        validate(source, unit)
        count, capped = bound(lines, MAX_LOG_LINES)
        if source not in LOG_SOURCES:
            raise ValueError("Unknown log source. Allowed sources: " + ", ".join(LOG_SOURCES))
        if unit is not None:
            if source != "demiarch":
                raise ValueError("unit is only supported for the demiarch log source")
            if unit not in UNITS:
                raise ValueError("Unknown unit. Allowed units: " + ", ".join(UNITS))

        br = self.br
        if not br._DRAFT_LOCK.acquire(blocking=False):
            raise br.ReportError("Another request is waiting for approval or collecting logs.")
        try:
            approve = self.approve or (lambda: br.request_local_approval(logs=True))
            if approve() is not True:
                raise br.ReportError("Local approval was denied. No logs were returned.")

            notes = []
            self.prepare(notes, discover_names=True)
            text = None
            if source == "demiarch":
                filters = [UNITS[unit]] if unit is not None else list(UNITS.values())
                text, errors = self.command_text(journal(br, count, filters))
            elif source == "hyprland":
                text, denied = br.Session(self.core, self.redactor, self.runner).hyprland_log()
                errors = []
                if text is None:
                    text, errors = self.command_text(
                        journal(br, count, JOURNAL_SOURCES["hyprland"]))
                    if denied:
                        notes.append("Could not read the Hyprland log file: " + denied)
            elif source in ("bar", "bar-state"):
                text, error = self.bar_logs(source, MAX_LOG_LINES)
                errors = [error] if error else []
            elif source == "settings-audit":
                state = br.save_directory().parent
                text, error = self.file_text(state / "settings-mcp.log", MAX_LOG_LINES)
                errors = [error] if error else []
            else:
                text, errors = self.command_text(journal(br, count, JOURNAL_SOURCES[source]))

            if text is None:
                result = {"available": False, "reason": errors[0] if errors else "Unavailable."}
            else:
                self.redactor.learn(text, source)
                for note in notes + errors:
                    self.redactor.learn(note)
                if source == "settings-audit":
                    text = self.audit_text(text)
                result = self.bounded(text, count)
                notes.extend(errors)
            result = {"source": source, **result}
            if unit is not None:
                result["unit"] = unit
            if notes and self.redactor is not None:
                result["notes"] = notes[:3]
            if capped:
                result["limit"] = MAX_LOG_LINES
                result["truncated"] = True
            return self.finish(result)
        finally:
            br._DRAFT_LOCK.release()

    def audit_text(self, text):
        output = []
        for line in text.splitlines():
            try:
                value = json.loads(line)
            except ValueError:
                output.append(line)
                continue
            shared = mcp_redact.Redactor(self.system_root, home=Path.home())
            output.append(json.dumps(shared(value), ensure_ascii=False,
                                     separators=(",", ":")))
        return "\n".join(output)

    def run_diagnostics(self, check="all", lines=DEFAULT_DIAGNOSTIC_LINES):
        validate(check)
        count, capped = bound(lines, MAX_DIAGNOSTIC_LINES)
        if check != "all" and check not in DIAGNOSTICS:
            raise ValueError("Unknown diagnostic. Allowed checks: all, "
                             + ", ".join(DIAGNOSTICS))
        br = self.br
        notes = []
        self.prepare(notes)
        selected = ([name for group in DIAGNOSTICS.values() for name in group]
                    if check == "all" else list(DIAGNOSTICS[check]))
        checks = {}
        for name in selected:
            if name in br.DIAGNOSTIC_COMMANDS:
                text, errors = self.command_text(br.DIAGNOSTIC_COMMANDS[name])
                checks[name] = (self.bounded(text, count, head=True) if text is not None
                                else {"available": False, "reason": errors[0]})
            elif name == "disk":
                paths = ["/"]
                if str(Path.home()) != "/":
                    paths.append(str(Path.home()))
                text, errors = self.command_text(["df", "-Pk", "--", *paths])
                checks[name] = (self.bounded(text, count, head=True) if text is not None
                                else {"available": False, "reason": errors[0]})
            elif name == "video-decode":
                script = self.core / "tools" / "video-decode"
                if not script.is_file():
                    checks[name] = {"available": False,
                                    "reason": "Video decode check is unavailable."}
                    continue
                code, out, err = self.runner.run(["bash", str(script), "--json"])
                try:
                    data = json.loads(out) if code in (0, 1) else None
                except ValueError:
                    data = None
                if isinstance(data, dict):
                    shared = mcp_redact.Redactor(self.system_root, home=Path.home())
                    data = shared(data)
                    gpus = data.get("gpus")
                    clipped = False
                    if isinstance(gpus, list) and len(gpus) > count:
                        data["gpus"] = gpus[:count]
                        clipped = True
                    checks[name] = {"available": True, "video": data}
                    if clipped:
                        checks[name]["truncated"] = True
                else:
                    checks[name] = {"available": False, "reason": self.fail_reason(code, err)}
        result = {"checks": checks}
        if capped:
            result["limit"] = MAX_DIAGNOSTIC_LINES
            result["truncated"] = True
        return self.finish(result)

    def finish(self, value):
        # Learn identifiers across the whole result before redacting each part.
        def learn(item):
            if isinstance(item, dict):
                for child in item.values():
                    learn(child)
            elif isinstance(item, list):
                for child in item:
                    learn(child)
            elif isinstance(item, str):
                self.redactor.learn(item)

        learn(value)

        def scrub(item):
            if isinstance(item, dict):
                return {self.clean(str(key)): scrub(child) for key, child in item.items()}
            if isinstance(item, list):
                return [scrub(child) for child in item]
            if isinstance(item, str):
                text = self.clean(item)
                return text if len(text) <= MAX_LINE_CHARS else text[:MAX_LINE_CHARS - 1] + "…"
            return item

        shared = mcp_redact.Redactor(self.system_root, home=Path.home())
        for known, kind in self.redactor.known.items():
            if kind == "HOME":
                shared.add_home(known)
            else:
                shared.add(known, kind)

        # Discover labeled values in the combined result, then redact everything.
        def combine(item):
            if isinstance(item, dict):
                return "\n".join(combine(child) for child in item.values())
            if isinstance(item, list):
                return "\n".join(combine(child) for child in item)
            return item if isinstance(item, str) else ""

        scrubbed = scrub(value)
        for known, kind in self.redactor.known.items():
            if kind != "HOME":
                shared.add(known, kind)
        shared.text(combine(scrubbed))
        result = shared(scrubbed)

        def all_lists(item):
            found = []
            if isinstance(item, dict):
                for child in item.values():
                    found.extend(all_lists(child))
            elif isinstance(item, list):
                found.append(item)
                for child in item:
                    found.extend(all_lists(child))
            return found

        while len(json.dumps(result, ensure_ascii=False,
                             separators=(",", ":"))) > MAX_RESULT_CHARS:
            candidates = [items for items in all_lists(result) if items]
            if not candidates:
                return {"error": "The diagnostic result is too large."}
            largest = max(
                candidates, key=lambda items: len(json.dumps(items, ensure_ascii=False)))
            # Logs keep their newest lines; diagnostic lists keep their first entries.
            if "source" in result and largest is result.get("lines"):
                largest.pop(0)
            else:
                largest.pop()
            result["truncated"] = True
        return result


def validate(*values):
    for value in values:
        if value is None:
            continue
        if not isinstance(value, str):
            raise ValueError("source, unit and check must be text")
        if any(ord(ch) < 0x20 or 0x7F <= ord(ch) <= 0x9F or 0xD800 <= ord(ch) <= 0xDFFF
               for ch in value):
            raise ValueError("input must not contain control characters")


def bound(lines, maximum):
    if not isinstance(lines, int) or isinstance(lines, bool) or lines < 1:
        raise ValueError("lines must be a positive integer")
    return min(lines, maximum), lines > maximum


def journal(br, count, filters):
    # Read the existing bounded window so multiline secrets are redacted before slicing.
    return br.journal(*filters)
