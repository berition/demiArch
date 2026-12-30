#!/usr/bin/env python3
"""Date and time format for the bar clock and the calendar popup (demiArch #663).

Shared by demiarch-bar.py, calendar-panel.py, the Date & Time page of the Settings window
and "demiarch clock". Settings live in ~/.config/demiarch/clock.json:

  hour         auto | 12 | 24          auto: the bar stays 24 hour, the calendar follows the locale
  seconds      auto | on | off         auto: on, as the bar has always shown seconds
  date_style   auto | locale | long | day_first | month_first | iso
                                       auto: the bar keeps today's long English ordinal date
  custom_date  strftime string for the bar's date card, "" for none
  custom_time  strftime string for the bar's time card, "" for none

"auto" everywhere is exactly the output before #663, so an update changes nobody's bar.
Invalid stored values fall back to auto. Custom strings are only ever passed to
datetime.strftime, never to a shell, and are checked against a directive whitelist.
"""
import datetime
import importlib.machinery
import importlib.util
import json
import os
import re
import signal
import sys
import tempfile

HERE = os.path.dirname(os.path.realpath(__file__))

KEYS = ("hour", "seconds", "date_style", "custom_date", "custom_time")
CHOICES = {
    "hour": ("auto", "12", "24"),
    "seconds": ("auto", "on", "off"),
    "date_style": ("auto", "locale", "long", "day_first", "month_first", "iso"),
}
DEFAULTS = {
    "hour": "auto",
    "seconds": "auto",
    "date_style": "auto",
    "custom_date": "",
    "custom_time": "",
}
CUSTOM_KEYS = ("custom_date", "custom_time")
MAX_CUSTOM_LENGTH = 64

WEEKDAYS_EN = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS_EN = ("", "January", "February", "March", "April", "May", "June", "July",
             "August", "September", "October", "November", "December")
WEEKDAYS_SHORT_EN = ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun")
MONTHS_SHORT_EN = ("", "Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct",
                   "Nov", "Dec")

# strftime directives a custom string may use. %n and %t are left out (they add line breaks
# and tabs), as are the glibc extensions that print in the locale's digits or script.
ALLOWED_DIRECTIVES = set("aAbBcCdDeFhHIjklmMpPrRsSuUVwWxXyYzZG%")
ALLOWED_FLAGS = set("-_0^#")

# Qt / QML date tokens that have no leading %, so strftime would print them literally.
# Whole tokens only, so ordinary words such as "Summer" or "Japan" are allowed.
QT_WORDS = re.compile(
    r"(?<![^\W\d_])(yyyy|yy|MMMM|MMM|dddd|ddd|dd|MM|HH|hh|mm|ss|zzz|AP|ap)(?![^\W\d_])"
)
QT_LETTERS = re.compile(r"(?<![A-Za-z])[HhmsdM](?![A-Za-z])")


class FormatError(ValueError):
    """A custom format string that cannot be used."""


def config_home():
    return os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")


def clock_config_path():
    return os.path.join(config_home(), "demiarch", "clock.json")


def ordinal_day(day):
    """Day number with its English ordinal suffix (1st, 2nd, 3rd, 11th, 21st, ...)."""
    d = int(day)
    if 11 <= (d % 100) <= 13:
        suffix = "th"
    else:
        suffix = {1: "st", 2: "nd", 3: "rd"}.get(d % 10, "th")
    return f"{d}{suffix}"


def validate_custom(text):
    """Return the cleaned custom format, or raise FormatError. "" means no custom format."""
    if text is None:
        return ""
    if not isinstance(text, str):
        raise FormatError("the format must be text")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in text):
        raise FormatError("the format cannot contain control characters or line breaks")
    value = text.strip()
    if len(value) > MAX_CUSTOM_LENGTH:
        raise FormatError(f"the format can be at most {MAX_CUSTOM_LENGTH} characters")
    literal = []
    i = 0
    while i < len(value):
        ch = value[i]
        if ch != "%":
            literal.append(ch)
            i += 1
            continue
        j = i + 1
        while j < len(value) and value[j] in ALLOWED_FLAGS:
            j += 1
        if j >= len(value):
            raise FormatError("the format ends with a lone %")
        if value[j] not in ALLOWED_DIRECTIVES:
            raise FormatError(f"%{value[j]} is not a supported strftime directive")
        literal.append(" ")
        i = j + 1
    plain = "".join(literal)
    found = QT_WORDS.search(plain)
    if not found and "%" not in value:
        found = QT_LETTERS.search(plain)
    if found:
        raise FormatError(
            f"'{found.group(0)}' looks like a Qt format token; use strftime, e.g. %H:%M")
    return value


def normalize(raw):
    """A clean settings dict: unknown keys dropped, invalid values replaced by defaults."""
    out = dict(DEFAULTS)
    if not isinstance(raw, dict):
        return out
    for key in KEYS:
        if key not in raw:
            continue
        value = raw[key]
        if key in CHOICES:
            if isinstance(value, int) and not isinstance(value, bool):
                value = str(value)
            if isinstance(value, str) and value.strip().lower() in CHOICES[key]:
                out[key] = value.strip().lower()
        else:
            try:
                out[key] = validate_custom(value)
            except FormatError:
                out[key] = ""
    return out


def parse_value(key, value):
    """Validate a value the user sets for KEY, raising ValueError with a readable reason."""
    if key not in KEYS:
        raise ValueError(f"unknown clock format key '{key}' (keys: {', '.join(KEYS)})")
    if key in CHOICES:
        text = str(value).strip().lower()
        if key == "seconds":
            text = {"true": "on", "false": "off", "yes": "on", "no": "off"}.get(text, text)
        if text not in CHOICES[key]:
            raise ValueError(f"{key} must be one of: {', '.join(CHOICES[key])}")
        return text
    return validate_custom("" if value is None else str(value))


def load_settings(path=None):
    target = path or clock_config_path()
    try:
        # A symlink is not followed: settings are only read from a regular file.
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC)
    except OSError:
        return dict(DEFAULTS)
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (OSError, ValueError):
        return dict(DEFAULTS)
    return normalize(raw)


def save_settings(settings, path=None):
    target = path or clock_config_path()
    clean = normalize(settings)
    parent = os.path.dirname(target)
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".clock-", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(json.dumps(clean, indent=2, sort_keys=True) + "\n")
        os.chmod(tmp, 0o644)
        os.replace(tmp, target)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return clean


def reset_settings(path=None):
    target = path or clock_config_path()
    try:
        os.unlink(target)
    except FileNotFoundError:
        pass


def reload_bar():
    """Ask the running bar to reload (SIGUSR2), as bar.sh reload does. True if delivered."""
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
    try:
        with open(os.path.join(runtime, "demiarch-bar", "pid"), encoding="utf-8") as fh:
            pid = int(fh.read().strip())
        if pid <= 1:
            return False
        os.kill(pid, 0)
        os.kill(pid, signal.SIGUSR2)
        return True
    except (OSError, ValueError):
        return False


# ── Locale (#49) ─────────────────────────────────────────────────────────────────────────

_calendar = None


def _calendar_panel():
    """calendar-panel.py holds the #49 locale model; load it once, without GTK."""
    global _calendar
    if _calendar is None:
        loader = importlib.machinery.SourceFileLoader(
            "demiarch_calendar_panel_locale", os.path.join(HERE, "calendar-panel.py"))
        spec = importlib.util.spec_from_loader(loader.name, loader)
        mod = importlib.util.module_from_spec(spec)
        loader.exec_module(mod)
        _calendar = mod
    return _calendar


def locale_formats():
    """(date_order, hour_12) from the #49 locale model."""
    try:
        model = _calendar_panel().locale_model()
        return model["date_order"], bool(model["hour_12"])
    except Exception:
        return "day", False


# ── Formatting ───────────────────────────────────────────────────────────────────────────

def seconds_on(settings):
    return settings.get("seconds", "auto") != "off"


def bar_hour_12(settings, locale=None):
    hour = settings.get("hour", "auto")
    if hour == "12":
        return True
    if hour == "24":
        return False
    return False  # auto: 24 hour, as before #663


def _long_date(dt):
    return (f"{WEEKDAYS_EN[dt.weekday()]}, {MONTHS_EN[dt.month]} "
            f"{ordinal_day(dt.day)}, {dt.year}")


def _short_date(dt, order):
    wd = WEEKDAYS_SHORT_EN[dt.weekday()]
    mon = MONTHS_SHORT_EN[dt.month]
    if order == "month":
        return f"{wd}, {mon} {dt.day}, {dt.year}"
    if order == "iso":
        return f"{wd} {dt.year}-{dt.month:02d}-{dt.day:02d}"
    return f"{wd} {dt.day} {mon} {dt.year}"


def _time(dt, hour_12, seconds):
    if hour_12:
        text = dt.strftime("%I:%M:%S %p" if seconds else "%I:%M %p")
        return text.lstrip("0")
    return dt.strftime("%H:%M:%S" if seconds else "%H:%M")


def _custom(dt, fmt):
    try:
        return dt.strftime(fmt)
    except (ValueError, TypeError):
        return None


def format_bar_cards(dt, settings=None, locale=None):
    """(date_text, time_text) for the bar's two clock cards."""
    s = load_settings() if settings is None else normalize(settings)
    style = s["date_style"]
    if style in ("auto", "long"):
        date_text = _long_date(dt)
    elif style == "locale":
        order = (locale or locale_formats)()[0]
        date_text = _short_date(dt, order)
    else:
        date_text = _short_date(dt, {"day_first": "day", "month_first": "month", "iso": "iso"}[style])
    if s["custom_date"]:
        custom = _custom(dt, s["custom_date"])
        if custom is not None:
            date_text = custom

    hour_12 = bar_hour_12(s)
    time_text = _time(dt, hour_12, seconds_on(s))
    if s["custom_time"]:
        custom = _custom(dt, s["custom_time"])
        if custom is not None:
            time_text = custom
    return date_text, time_text


def calendar_overrides(settings=None):
    """(hour_12 or None, date_order or None) the calendar popup takes from the settings.

    None means keep the locale's own value. Custom strings and seconds are ignored.
    """
    s = load_settings() if settings is None else normalize(settings)
    hour_12 = {"12": True, "24": False}.get(s["hour"])
    order = {"day_first": "day", "month_first": "month", "iso": "iso"}.get(s["date_style"])
    return hour_12, order


def cli(argv):
    args = list(argv)
    as_json = "--json" in args
    args = [a for a in args if a != "--json"]
    cmd = args[0] if args else "get"
    if cmd == "get" and len(args) <= 1:
        s = load_settings()
        if as_json:
            print(json.dumps(s, indent=2, sort_keys=True))
        else:
            for key in KEYS:
                print(f"{key}: {s[key]}")
        return 0
    if cmd == "set" and len(args) == 3:
        try:
            value = parse_value(args[1], args[2])
        except (ValueError, FormatError) as err:
            print(f"clock: {err}", file=sys.stderr)
            return 2
        s = load_settings()
        s[args[1]] = value
        save_settings(s)
        reloaded = reload_bar()
        print(f"set {args[1]} = {value}" + (" (reloaded)" if reloaded else ""))
        return 0
    if cmd == "reset" and len(args) == 1:
        reset_settings()
        reloaded = reload_bar()
        print("reset to defaults" + (" (reloaded)" if reloaded else ""))
        return 0
    print("usage: demiarch clock format get [--json] | set KEY VALUE | reset", file=sys.stderr)
    return 2


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "cli":
        sys.exit(cli(sys.argv[2:]))
    print("clock_format.py is a helper; use demiarch clock format", file=sys.stderr)
    sys.exit(1)
