#!/usr/bin/env python3
"""Calendar and clock panel opened by clicking the Waybar clock (demiArch #123).

A native GTK3 panel on the shared demiarch_gtk.py helper. It opens under the clock in the
same card style as the bar menus, follows the user's locale for date order, 12/24 hour time
and the first day of the week (the same locale the clock uses, #49), and recolors live when
matugen writes new wallpaper colors (#120). It is a normal floating window (class
org.demiarch.panel.calendar) that Hyprland places under the clock at the top centre (#536),
with Hyprland's own border, rounding, shadow and wobble. It closes when it loses focus, on
Esc, or when the clock is clicked again.

  calendar-panel.py              toggle the panel (Waybar clock on-click)
  calendar-panel.py --dump       print the locale model and this month as JSON (tests)
  calendar-panel.py --dump --now 2026-12-24T15:04:00 --month 2026-12
"""
import calendar
import ctypes
import datetime
import fcntl
import json
import locale
import os
import signal
import stat
import subprocess
import sys
import tempfile
import time


def preload_gtk_layer_shell():
    """Load libgtk-layer-shell before GTK / libwayland-client (see demiarch_gtk.py).

    Done at import, before run_panel imports demiarch_gtk and Gtk, so the clock panel
    is a layer-shell overlay even if the shared helper is imported later.
    """
    for name in ("libgtk-layer-shell.so.0", "libgtk-layer-shell.so"):
        try:
            ctypes.CDLL(name, mode=ctypes.RTLD_GLOBAL)
            return True
        except OSError:
            continue
    return False


LAYER_SHELL_PRELOADED = preload_gtk_layer_shell()

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

BAR_HEIGHT = 44
PANEL_GAP = 8  # same gap as the corner panels (PANEL_CORNER_GAP)
PANEL_WIDTH = 308
APP_CLASS = "org.demiarch.panel.calendar"
DEFAULT_DATE_ORDER = "day"  # shipped clock is day-first when no locale is set (#49)
DEFAULT_HOUR_12 = False
DEFAULT_FIRST_WEEKDAY = 2  # Monday: day-first locales; C/POSIX have no user locale


def _secure_runtime_dir(environ=None):
    """Return XDG_RUNTIME_DIR, or a user-private 0700 fallback directory in /tmp."""
    env = os.environ if environ is None else environ
    xdg = env.get("XDG_RUNTIME_DIR")
    if xdg:
        return xdg
    uid = os.getuid()
    fallback = f"/tmp/demiarch-runtime-{uid}"
    try:
        os.mkdir(fallback, 0o700)
    except FileExistsError:
        pass
    st = os.lstat(fallback)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != uid or (st.st_mode & 0o777) != 0o700:
        raise RuntimeError(
            f"unsafe runtime fallback directory {fallback!r}: "
            f"expected directory owned by uid {uid} with mode 0700"
        )
    return fallback


def runtime_dir():
    return _secure_runtime_dir()


def state_dir():
    path = os.path.join(runtime_dir(), "demiarch-calendar")
    os.makedirs(path, exist_ok=True)
    return path


def locale_conf_path():
    return os.environ.get("DEMIARCH_LOCALE_CONF") or "/etc/locale.conf"


def conf_value(key, path=None):
    path = path or locale_conf_path()
    try:
        with open(path, encoding="utf-8") as handle:
            lines = handle.readlines()
    except OSError:
        return ""
    value = ""
    prefix = key + "="
    for raw in lines:
        stripped = raw.lstrip()
        if stripped.startswith("#") or not stripped.startswith(prefix):
            continue
        value = stripped.split("=", 1)[1].rstrip("\r\n")
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
    return value


def clock_locale():
    """The locale glibc uses for dates, same order as clock-locale.sh (#49)."""
    value = os.environ.get("LC_ALL") or ""
    if not value:
        value = os.environ.get("LC_TIME") or ""
    if not value:
        value = os.environ.get("LANG") or ""
    if not value:
        value = conf_value("LC_ALL") or conf_value("LC_TIME") or conf_value("LANG")
    return value


def locale_generated(name):
    want = name.lower().replace("-", "")
    try:
        out = subprocess.run(["locale", "-a"], capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return False
    for have in out.stdout.splitlines():
        if have.lower().replace("-", "") == want:
            return True
    return False


def is_c_locale(name):
    if not name:
        return True
    upper = name.upper()
    return upper in ("C", "POSIX") or upper.startswith("C.") or upper.startswith("C_") or upper.startswith("POSIX.")


def locale_keyword(loc, keyword):
    env = dict(os.environ, LC_ALL=loc)
    try:
        out = subprocess.run(
            ["locale", keyword], env=env, capture_output=True, text=True, timeout=2)
    except (OSError, subprocess.SubprocessError):
        return ""
    return (out.stdout or "").strip()


def first_of(fmt, tokens):
    best = None
    for token in tokens:
        pos = fmt.find(token)
        if pos < 0:
            continue
        if best is None or pos < best:
            best = pos
    return best


def _try_set_time_locale(loc):
    """Set LC_TIME directly in-process without spawning 'locale -a'. Returns True on success."""
    if not loc or is_c_locale(loc):
        return False
    for candidate in (loc, loc.replace("UTF-8", "utf8"), loc.replace("utf8", "UTF-8")):
        try:
            locale.setlocale(locale.LC_TIME, candidate)
            return True
        except locale.Error:
            continue
    return False


def apply_time_locale(loc):
    if _try_set_time_locale(loc):
        return
    try:
        locale.setlocale(locale.LC_TIME, "C")
    except locale.Error:
        pass


def _nl_langinfo_fmt(attr, loc, keyword):
    """Read d_fmt / t_fmt in-process via locale.nl_langinfo, falling back to 'locale <kw>'."""
    code = getattr(locale, attr, None)
    if code is not None:
        try:
            val = locale.nl_langinfo(code)
            if val:
                return val
        except (AttributeError, locale.Error):
            pass
    return locale_keyword(loc, keyword)


def locale_model(loc=None):
    """Date order, 12/24 hour time and first weekday for the resolved locale."""
    loc = clock_locale() if loc is None else loc
    model = {
        "locale": loc,
        "date_order": DEFAULT_DATE_ORDER,
        "hour_12": DEFAULT_HOUR_12,
        "first_weekday": DEFAULT_FIRST_WEEKDAY,
        "month_first": False,
    }
    if is_c_locale(loc) or not _try_set_time_locale(loc):
        apply_time_locale("C")
        model["weekdays"] = weekday_labels(model["first_weekday"])
        return model
    d_fmt = _nl_langinfo_fmt("D_FMT", loc, "d_fmt")
    t_fmt = _nl_langinfo_fmt("T_FMT", loc, "t_fmt")
    month = first_of(d_fmt, ("%m", "%b", "%B", "%h"))
    day = first_of(d_fmt, ("%d", "%e"))
    if month is not None and day is not None and month < day:
        model["date_order"] = "month"
        model["month_first"] = True
    if any(token in t_fmt for token in ("%r", "%I", "%l")):
        model["hour_12"] = True
    raw = locale_keyword(loc, "first_weekday")
    if raw.isdigit() and 1 <= int(raw) <= 7:
        model["first_weekday"] = int(raw)
    model["weekdays"] = weekday_labels(model["first_weekday"])
    return model


def weekday_labels(first_weekday):
    """Abbreviated weekday names starting at first_weekday (glibc: 1 = Sunday)."""
    # locale.DAY_1 / ABDAY_1 is Sunday in glibc.
    names = []
    for i in range(7):
        try:
            names.append(locale.nl_langinfo(getattr(locale, "ABDAY_%d" % (i + 1))))
        except (AttributeError, locale.Error):
            names.append(calendar.day_abbr[(i + 6) % 7])
    start = (int(first_weekday) - 1) % 7
    return names[start:] + names[:start]


def python_firstweekday(glibc_first):
    """calendar.Calendar firstweekday: 0 = Monday. glibc first_weekday: 1 = Sunday."""
    return (int(glibc_first) + 5) % 7


def format_time(when, hour_12):
    if hour_12:
        return when.strftime("%I:%M %p").lstrip("0")
    return when.strftime("%H:%M")


def format_date(when, date_order):
    if date_order == "iso":
        return when.strftime("%a %Y-%m-%d")
    if date_order == "month":
        return when.strftime("%a, %b %d, %Y")
    return when.strftime("%a %d %b %Y")


def format_month(when):
    return when.strftime("%B %Y")


def month_grid(year, month, first_weekday):
    """Six weeks of days covering YEAR-MONTH, each cell {day, month, year, in_month}."""
    cal = calendar.Calendar(firstweekday=python_firstweekday(first_weekday))
    weeks = []
    for week in cal.monthdatescalendar(year, month):
        weeks.append([
            {"day": d.day, "month": d.month, "year": d.year, "in_month": d.month == month}
            for d in week
        ])
    while len(weeks) < 6:
        last = datetime.date(weeks[-1][-1]["year"], weeks[-1][-1]["month"], weeks[-1][-1]["day"])
        extra = []
        for i in range(1, 8):
            d = last + datetime.timedelta(days=i)
            extra.append({"day": d.day, "month": d.month, "year": d.year, "in_month": False})
        weeks.append(extra)
    return weeks[:6]


def parse_now(text):
    if not text:
        return datetime.datetime.now()
    for fmt in ("%Y-%m-%dT%H:%M:%S", "%Y-%m-%dT%H:%M", "%Y-%m-%d"):
        try:
            return datetime.datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise ValueError("not a date: %s" % text)


def apply_clock_settings(model):
    """Share the Date & Time hour and date order (#663). Custom strings and seconds are
    ignored, and the first weekday stays the locale's."""
    try:
        import clock_format
        hour_12, order = clock_format.calendar_overrides()
    except Exception:
        return model
    if hour_12 is not None:
        model["hour_12"] = hour_12
    if order is not None:
        model["date_order"] = order
        model["month_first"] = order == "month"
    return model


def dump_model(now=None, month=None):
    now = now or datetime.datetime.now()
    model = apply_clock_settings(locale_model())
    year, mon = now.year, now.month
    if month:
        year, mon = [int(part) for part in month.split("-")[:2]]
    model.update({
        "time": format_time(now, model["hour_12"]),
        "date": format_date(now, model["date_order"]),
        "month_label": format_month(datetime.datetime(year, mon, 1)),
        "year": year,
        "month": mon,
        "today": {"year": now.year, "month": now.month, "day": now.day},
        "grid": month_grid(year, mon, model["first_weekday"]),
    })
    return model


# ── Single-instance toggle ────────────────────────────────────────────────────────────────
def panel_is_alive(pid):
    try:
        pid = int(pid)
        if pid <= 0 or pid == os.getpid():
            return False
        os.kill(pid, 0)
    except (TypeError, ValueError, ProcessLookupError, PermissionError):
        return False
    try:
        with open("/proc/%d/cmdline" % pid, "rb") as handle:
            args = handle.read().split(b"\0")
    except OSError:
        return False
    return any(a.endswith(b"calendar-panel.py") for a in args)


def read_pid(path):
    try:
        with open(path, encoding="utf-8") as handle:
            return int(handle.read().split()[0])
    except (OSError, ValueError, IndexError):
        return None


def terminate_panel(pid, timeout=1.0):
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and panel_is_alive(pid):
        time.sleep(0.02)


FOCUS_CLOSE_TOGGLE_WINDOW_MS = 1500


def record_focus_close(directory, now_ms=None):
    """Record a focus-out close timestamp so a clock re-click toggles instead of reopening."""
    if not directory:
        return
    ts = int(time.time() * 1000) if now_ms is None else int(now_ms)
    try:
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "panel.closed")
        fd, tmp = tempfile.mkstemp(dir=directory, prefix=".panel.closed.")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write("%d\n" % ts)
            os.replace(tmp, path)
        except Exception:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        pass


def _recent_focus_close(directory, now_ms=None):
    path = os.path.join(directory, "panel.closed")
    try:
        with open(path, encoding="utf-8") as handle:
            closed_ms = int(handle.read().strip())
    except (OSError, ValueError):
        return False
    now = int(time.time() * 1000) if now_ms is None else int(now_ms)
    if 0 <= (now - closed_ms) < FOCUS_CLOSE_TOGGLE_WINDOW_MS:
        try:
            os.unlink(path)
        except OSError:
            pass
        return True
    return False


def claim_panel(directory, now_ms=None):
    """Register this process as the open panel. Returns "open" or "toggle".

    A live panel is closed and this click opens nothing, so the clock button toggles.
    If the panel closed from focus-out just moments before on the same clock click,
    treat it as a toggle too instead of reopening immediately.
    """
    os.makedirs(directory, exist_ok=True)
    pid_path = os.path.join(directory, "panel.pid")
    with open(os.path.join(directory, "panel.lock"), "w", encoding="utf-8") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        existing = read_pid(pid_path)
        if existing and panel_is_alive(existing):
            # Signal the open panel and drop the pid, but do not wait here.
            # release_panel() takes this same lock on exit, so waiting while
            # holding it deadlocks until the terminate timeout and leaves the
            # calendar mapped after the second bar click.
            try:
                os.kill(existing, signal.SIGTERM)
            except OSError:
                pass
            try:
                os.unlink(pid_path)
            except OSError:
                pass
            return "toggle"
        if _recent_focus_close(directory, now_ms=now_ms):
            return "toggle"
        with open(pid_path, "w", encoding="utf-8") as handle:
            handle.write("%d\n" % os.getpid())
        return "open"


def is_panel_owner(directory):
    """Return True while this process still owns panel.pid (not toggled off during startup)."""
    pid_path = os.path.join(directory, "panel.pid")
    try:
        with open(os.path.join(directory, "panel.lock"), "w", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            return read_pid(pid_path) == os.getpid()
    except OSError:
        return False


def release_panel(directory):
    pid_path = os.path.join(directory, "panel.pid")
    try:
        with open(os.path.join(directory, "panel.lock"), "w", encoding="utf-8") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if read_pid(pid_path) == os.getpid():
                os.unlink(pid_path)
    except OSError:
        pass


class CalendarPanel:
    def __init__(self, dg, Gtk, GLib, Gdk, now=None, state_directory=None):
        self.dg, self.Gtk, self.GLib, self.Gdk = dg, Gtk, GLib, Gdk
        self._state_directory = state_directory
        self._placement_guard_until = 0.0
        self.now = now or datetime.datetime.now()
        self.model = apply_clock_settings(locale_model())
        self.view = datetime.date(self.now.year, self.now.month, 1)
        self.selected = datetime.date(self.now.year, self.now.month, self.now.day)
        self.win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.win.set_title("Calendar")
        self.win.set_decorated(False)
        if hasattr(dg, "_enable_rgba_visual"):
            dg._enable_rgba_visual(self.win)
        dg.style(self.win, "demiarch-calendar-window")

        self.panel = Gtk.EventBox()
        self.panel.set_visible_window(False)
        self.panel.connect("button-press-event", lambda *_a: True)
        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        pad_px = (
            dg.popup_outer_pad()
            if hasattr(dg, "popup_outer_pad")
            else int(round(dg.tooltip_border_settings().get("border_size", 3)))
        )
        card.set_size_request(PANEL_WIDTH + 2 * max(0, pad_px), -1)
        dg.style(card, "demiarch-calendar")
        self.panel.add(card)

        self.time_label = Gtk.Label()
        dg.style(self.time_label, "time")
        self.date_label = Gtk.Label()
        dg.style(self.date_label, "date")
        card.pack_start(self.time_label, False, False, 0)
        card.pack_start(self.date_label, False, False, 0)

        nav = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        prev_btn = Gtk.Button(label="‹")
        next_btn = Gtk.Button(label="›")
        dg.style(prev_btn, "nav")
        dg.style(next_btn, "nav")
        prev_btn.connect("clicked", lambda *_a: self.shift_month(-1))
        next_btn.connect("clicked", lambda *_a: self.shift_month(1))
        self.month_label = Gtk.Label()
        dg.style(self.month_label, "month")
        nav.pack_start(prev_btn, False, False, 0)
        nav.pack_start(self.month_label, True, True, 0)
        nav.pack_start(next_btn, False, False, 0)
        card.pack_start(nav, False, False, 4)

        self.week_row = Gtk.Grid()
        self.week_row.set_column_homogeneous(True)
        self.week_row.set_column_spacing(2)
        card.pack_start(self.week_row, False, False, 0)

        self.day_grid = Gtk.Grid()
        self.day_grid.set_column_homogeneous(True)
        self.day_grid.set_row_spacing(2)
        self.day_grid.set_column_spacing(2)
        card.pack_start(self.day_grid, False, False, 0)

        self.win.add(self.panel)
        self.win.connect("destroy", self._on_destroy)
        self.win.connect("delete-event", self._on_delete_event)
        self._close_fading = False
        self._pointer_inside = False
        self._pointer_entered = False
        self._leave_close_source = None
        self.win.add_events(
            Gdk.EventMask.ENTER_NOTIFY_MASK | Gdk.EventMask.LEAVE_NOTIFY_MASK
        )
        self.win.connect("enter-notify-event", self._on_pointer_enter)
        self.win.connect("leave-notify-event", self._on_pointer_leave)
        self.win.connect("key-press-event", self.on_key)
        self.win.connect("focus-out-event", self._on_focus_out)
        self._placer = None
        self._backdrop = None
        if hasattr(dg, "FloatingPopupPlacer"):
            self._placer = dg.FloatingPopupPlacer(
                self.win, "calendar", APP_CLASS,
                calendar_top_gap=PANEL_GAP,
                on_guard=self._guard_placement,
            )
        self.refresh()
        GLib.timeout_add_seconds(1, self.tick)

    def tick(self):
        self.now = datetime.datetime.now()
        today = datetime.date(self.now.year, self.now.month, self.now.day)
        self.time_label.set_text(format_time(self.now, self.model["hour_12"]))
        if today != getattr(self, "_shown_today", None):
            self._shown_today = today
            self.date_label.set_text(format_date(self.now, self.model["date_order"]))
            if self.view.year == today.year and self.view.month == today.month:
                self.refresh_days()
        return True

    def refresh(self):
        self.time_label.set_text(format_time(self.now, self.model["hour_12"]))
        self.date_label.set_text(format_date(self.now, self.model["date_order"]))
        self._shown_today = datetime.date(self.now.year, self.now.month, self.now.day)
        for child in list(self.week_row.get_children()):
            self.week_row.remove(child)
        for i, name in enumerate(self.model["weekdays"]):
            label = self.Gtk.Label(label=name)
            self.dg.style(label, "weekday")
            self.week_row.attach(label, i, 0, 1, 1)
        self.week_row.show_all()
        self.refresh_days()

    def refresh_days(self):
        for child in list(self.day_grid.get_children()):
            self.day_grid.remove(child)
        shown = datetime.datetime(self.view.year, self.view.month, 1)
        self.month_label.set_text(format_month(shown))
        today = datetime.date(self.now.year, self.now.month, self.now.day)
        grid = month_grid(self.view.year, self.view.month, self.model["first_weekday"])
        for r, week in enumerate(grid):
            for c, cell in enumerate(week):
                button = self.Gtk.Button(label=str(cell["day"]))
                date = datetime.date(cell["year"], cell["month"], cell["day"])
                if not cell["in_month"]:
                    self.dg.style(button, "other-month")
                if date == today:
                    self.dg.style(button, "today")
                if date == self.selected:
                    self.dg.style(button, "selected")
                button.connect("clicked", self.on_day, date)
                self.day_grid.attach(button, c, r, 1, 1)
        self.day_grid.show_all()

    def shift_month(self, delta):
        month = self.view.month - 1 + delta
        year = self.view.year + month // 12
        month = month % 12 + 1
        self.view = datetime.date(year, month, 1)
        self.refresh_days()

    def on_day(self, _button, date):
        self.selected = date
        if date.month != self.view.month or date.year != self.view.year:
            self.view = datetime.date(date.year, date.month, 1)
        self.refresh_days()

    def on_key(self, _widget, event):
        if event.keyval == self.Gdk.KEY_Escape:
            self.win.close()
            return True
        return False

    def _guard_placement(self):
        guard = getattr(self.dg, "PANEL_PLACEMENT_GUARD_SEC", 0.35)
        self._placement_guard_until = time.monotonic() + guard
        self.GLib.timeout_add(int(guard * 1000) + 20, self._close_if_still_unfocused)

    def _cancel_leave_close(self):
        src = getattr(self, "_leave_close_source", None)
        if src is not None:
            try:
                self.GLib.source_remove(src)
            except Exception:
                pass
            self._leave_close_source = None

    def _on_pointer_enter(self, _widget, event):
        if getattr(event, "detail", None) == self.Gdk.NotifyType.INFERIOR:
            return False
        self._pointer_inside = True
        self._pointer_entered = True
        self._cancel_leave_close()
        return False

    def _on_pointer_leave(self, _widget, event):
        if getattr(event, "detail", None) == self.Gdk.NotifyType.INFERIOR:
            return False
        self._pointer_inside = False
        if not self._pointer_entered or time.monotonic() < self._placement_guard_until:
            return False
        self._cancel_leave_close()
        delay = getattr(self.dg, "PANEL_LEAVE_CLOSE_MS", 350)
        self._leave_close_source = self.GLib.timeout_add(delay, self._close_if_pointer_left)
        return False

    def _close_if_pointer_left(self):
        self._leave_close_source = None
        if self._pointer_inside or time.monotonic() < self._placement_guard_until:
            return False
        if not self.win.get_mapped():
            return False
        if self._state_directory:
            record_focus_close(self._state_directory)
        self.win.close()
        return False

    def _on_focus_out(self, *_args):
        if time.monotonic() < self._placement_guard_until:
            return False
        # A click elsewhere moves focus away, which closes the panel like a click outside.
        delay = getattr(self.dg, "PANEL_FOCUS_OUT_MS", 160)
        self.GLib.timeout_add(delay, self._close_if_still_unfocused)
        return False

    def _close_if_still_unfocused(self):
        if time.monotonic() < self._placement_guard_until:
            return False
        if not self.win.get_mapped():
            return False
        if not self.win.has_toplevel_focus():
            if self._state_directory:
                record_focus_close(self._state_directory)
            self.win.close()
        return False

    def _on_delete_event(self, *_args):
        """Fade out briefly, then destroy. Skip the fade if the card was never revealed."""
        if getattr(self, "_close_fading", False):
            return True
        fade = getattr(self.dg, "popup_close_should_fade", None)
        start = getattr(self.dg, "start_popup_close_animation", None)
        if fade is None or start is None or not fade(self.win, self._placer):
            return False
        self._close_fading = True
        self.win._popup_fading_out = True

        def _finish():
            self._close_fading = False
            self.win._popup_fading_out = False
            try:
                self.win.destroy()
            except Exception:
                pass

        start(self.win, _finish)
        return True

    def _on_destroy(self, *_args):
        self._cancel_leave_close()
        if hasattr(self.dg, "clear_panel_pid"):
            self.dg.clear_panel_pid("calendar")
        anim = getattr(self.win, "_popup_opacity_anim", None)
        if anim is not None:
            anim.stop()
        if self._placer is not None:
            self._placer.stop()
        if self._backdrop is not None:
            self._backdrop.destroy()
            self._backdrop = None
        if self.Gtk.main_level() > 0:
            self.Gtk.main_quit()

    def show(self):
        hidden = (
            self._placer is not None
            and getattr(self._placer, "_active", False) is True
            and getattr(self._placer, "_hidden_for_placement", False) is True
        )
        if hidden:
            # Pre-map the dim backdrop at opacity 0 before the card maps so both
            # Wayland surfaces are configured and reveal in the same frame (#691).
            CalendarPanel._show_backdrop(self, hidden=True)
            self._placer.add_reveal_callback(lambda: CalendarPanel._reveal_backdrop(self))
        self.win.show_all()
        if self._placer is not None and getattr(self._placer, "_hidden_for_placement", False):
            self._placer._last_trigger = "show"
            self._placer.schedule(initial=True)
        if not hidden:
            CalendarPanel._show_backdrop(self, hidden=False)

    def _show_backdrop(self, hidden=False):
        if self._placer is not None and getattr(self._placer, "_active", True) is False:
            return
        if self._backdrop is None and hasattr(self.dg, "_PanelBackdrop"):
            if isinstance(self, CalendarPanel):
                self._backdrop = self.dg._PanelBackdrop(
                    self._outside_click, floating=True, placer=self._placer, owner=self.win,
                )
            else:
                self._backdrop = self.dg._PanelBackdrop(self._outside_click, floating=True)
        if self._backdrop is not None:
            self._backdrop.show(hidden=hidden)

    def _reveal_backdrop(self):
        if self._backdrop is not None:
            self._backdrop.reveal()

    def _outside_click(self):
        self.win.close()

    def shutdown(self):
        """Stop placement and immediately unmap/destroy the window and backdrop."""
        self._close_fading = False
        anim = getattr(self.win, "_popup_opacity_anim", None) if self.win is not None else None
        if anim is not None:
            anim.stop()
        if self._placer is not None:
            self._placer.stop()
        if self._backdrop is not None:
            try:
                self._backdrop.destroy()
            except Exception:
                pass
            self._backdrop = None
        if self.win is not None:
            try:
                self.win.hide()
            except Exception:
                pass
            try:
                self.win.destroy()
            except Exception:
                pass
        try:
            self.Gdk.flush()
        except Exception:
            pass


def run_panel():
    # Claim/toggle BEFORE importing GTK3 so a second bar click does not miss the
    # FOCUS_CLOSE_TOGGLE_WINDOW_MS window while Python loads gi/Gtk (#536, #689).
    directory = state_dir()
    if claim_panel(directory) == "toggle":
        return 0
    panel = None
    try:
        try:
            import demiarch_gtk as dg
            import gi
            gi.require_version("Gtk", "3.0")
            gi.require_version("Gdk", "3.0")
            from gi.repository import Gdk, GLib, Gtk
        except (ImportError, ValueError) as err:
            sys.stderr.write("calendar-panel.py: GTK3 is not available (%s)\n" % err)
            return 1
        # A second click during GTK imports already cancelled this startup.
        if not is_panel_owner(directory):
            return 0
        if hasattr(dg, "close_other_bar_panel"):
            dg.close_other_bar_panel("calendar")
        if hasattr(dg, "write_panel_pid"):
            dg.write_panel_pid("calendar")
        dg.init(APP_CLASS)
        panel = CalendarPanel(dg, Gtk, GLib, Gdk, state_directory=directory)
        if hasattr(dg, "track_panel_clearance"):
            # The card sits at the top centre, just below the top bar (#384, #536).
            dg.track_panel_clearance(
                panel.win, "north", offset=(0, BAR_HEIGHT + PANEL_GAP))
        cancelled = False

        def _on_shutdown():
            nonlocal cancelled
            delayed = getattr(dg, "POPUP_SHUTDOWN_DEFERRED", None)
            fade = getattr(dg, "popup_signal_fade", None)
            if (panel is not None and delayed is not None and fade is not None
                    and Gtk.main_level() > 0 and fade(panel.win, panel._placer)):
                dg.arm_popup_signal_fallback()
                try:
                    if not getattr(panel, "_close_fading", False):
                        # Gtk.Window.close() queues the request; start the fade synchronously.
                        panel._on_delete_event()
                    if getattr(panel, "_close_fading", False):
                        return delayed
                except Exception:
                    pass
            cancelled = True
            if panel is not None:
                # Cancel immediately: no fade, and the surface is gone before returning.
                panel.shutdown()

        # SIGTERM exits promptly even when the main thread is blocked (#561).
        dg.install_shutdown_signals(on_shutdown=_on_shutdown)
        if cancelled or not is_panel_owner(directory):
            panel.shutdown()
            return 0
        panel.show()
        if cancelled or not is_panel_owner(directory):
            panel.shutdown()
            return 0
        Gtk.main()
        return 0
    finally:
        if panel is not None:
            panel.shutdown()
        release_panel(directory)


def main(argv=None):
    args = sys.argv[1:] if argv is None else list(argv)
    if "--dump" in args:
        now = None
        month = None
        if "--now" in args:
            now = parse_now(args[args.index("--now") + 1])
        if "--month" in args:
            month = args[args.index("--month") + 1]
        json.dump(dump_model(now=now, month=month), sys.stdout, indent=2)
        sys.stdout.write("\n")
        return 0
    if args and args[0] in ("-h", "--help"):
        sys.stdout.write(__doc__)
        return 0
    return run_panel()


if __name__ == "__main__":
    sys.exit(main())
